package tv.applemusic.checks.focus;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.graphics.Rect;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.util.HashMap;
import java.util.Map;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/** Read-only observer. It never invokes a UI action, injects an event or starts an Activity. */
public final class FocusProbe extends Instrumentation {
    private static final String PACKAGE = "com.apple.android.music";
    private static final int WIDE_TOP = 11;
    private String nonce;
    private String expected;
    private boolean focusOrigin;
    private boolean survey;
    private boolean calibration;
    private boolean rightOnly;
    private boolean endpoints;
    private int routeProbe;

    @Override public void onCreate(Bundle input) {
        super.onCreate(input);
        nonce = input.getString("nonce", "");
        expected = input.getString("expected", "");
        focusOrigin = "1".equals(input.getString("focus_origin", ""));
        survey = "1".equals(input.getString("survey", ""));
        String route = input.getString("route_probe", "");
        routeProbe = "1".equals(route) ? 1 : "2".equals(route) ? 2 : "3".equals(route) ? 3 : 0;
        String plan = input.getString("calibration", "");
        endpoints = "3".equals(plan);
        rightOnly = "2".equals(plan) || endpoints;
        calibration = "1".equals(plan) || rightOnly;
        start();
    }

    private static String value(CharSequence s) {
        return s == null ? "" : s.toString();
    }

    private String digest(AccessibilityNodeInfo n) throws Exception {
        MessageDigest hash = MessageDigest.getInstance("SHA-256");
        hash.update(nonce.getBytes(StandardCharsets.UTF_8));
        CharSequence[] fields = {n.getClassName(), n.getViewIdResourceName(), n.getText(), n.getContentDescription()};
        for (CharSequence field : fields) {
            byte[] bytes = value(field).getBytes(StandardCharsets.UTF_8);
            hash.update(ByteBuffer.allocate(4).putInt(bytes.length).array());
            hash.update(bytes);
        }
        StringBuilder out = new StringBuilder();
        for (byte b : hash.digest()) {
            out.append(Character.forDigit((b >>> 4) & 15, 16));
            out.append(Character.forDigit(b & 15, 16));
        }
        return out.toString();
    }

    private static boolean ordinary(AccessibilityNodeInfo n) {
        String cls = value(n.getClassName());
        return cls.equals("android.view.View") || cls.equals("android.view.ViewGroup") ||
               cls.equals("android.widget.FrameLayout") || cls.equals("android.widget.LinearLayout") ||
               cls.equals("android.widget.Button") || cls.equals("android.widget.TextView") ||
               cls.equals("android.widget.ImageView") || cls.equals("android.widget.ImageButton") ||
               cls.equals("android.widget.ScrollView") || cls.equals("android.widget.HorizontalScrollView") ||
               cls.equals("android.widget.ListView") || cls.equals("android.widget.GridView") ||
               cls.equals("androidx.recyclerview.widget.RecyclerView") ||
               cls.equals("androidx.compose.ui.platform.AndroidComposeView") ||
               cls.equals("androidx.compose.ui.platform.ComposeView");
    }

    // Status codes are literal diagnostics only. A changing/unavailable tree never grants input.
    private static final class Found {
        final AccessibilityNodeInfo node;
        final int reason;
        final int method;
        boolean complete;
        RiskSummary risks;
        Map<AccessibilityNodeInfo, Rect> bounds;
        Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents;
        int region;
        Found(AccessibilityNodeInfo node, int reason, int method) {
            this.node = node;
            this.reason = reason;
            this.method = method;
        }
    }

    private static Found missing(int reason) {
        return new Found(null, reason, 0);
    }

    private static Found verified(AccessibilityNodeInfo node, int window, int method) {
        if (!node.refresh()) return missing(10);
        if (window != node.getWindowId() || !PACKAGE.contentEquals(value(node.getPackageName()))) return missing(12);
        if (!node.isFocused()) return missing(11);
        if (!node.isEnabled() || !node.isFocusable()) return missing(17);
        if (!node.isVisibleToUser()) return missing(18);
        return new Found(node, 5, method);
    }

    private static final class RiskSummary {
        final HashSet<AccessibilityNodeInfo> nodes = new HashSet<>();
        int mask, enabled, focusable, clickable, adjustable, relation, complete;

        void record(AccessibilityNodeInfo n, int bits) {
            if (bits == 0 || !nodes.add(n)) return;
            mask |= bits;
            if (n.isEnabled()) {
                enabled++;
                if ((bits & 1024) != 0) adjustable++;
            }
            if (n.isFocusable()) focusable++;
            if (n.isClickable()) clickable++;
        }

        static boolean above(AccessibilityNodeInfo possibleParent, AccessibilityNodeInfo n,
                             Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
            for (int i = 0; i < 256 && n != null; i++) {
                n = parents.get(n);
                if (possibleParent.equals(n)) return true;
            }
            return false;
        }

        void relate(boolean full, AccessibilityNodeInfo focused,
                    Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
            complete = full ? 1 : 0;
            for (AccessibilityNodeInfo n : nodes) {
                relation |= !full || focused == null ? 16 : relationTo(n, focused, parents);
            }
        }

        int relationTo(AccessibilityNodeInfo n, AccessibilityNodeInfo focused,
                       Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
            return n.equals(focused) ? 1 : above(n, focused, parents) ? 2 :
                above(focused, n, parents) ? 4 : 8;
        }

        boolean blocks(AccessibilityNodeInfo focused, Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
            for (AccessibilityNodeInfo n : nodes) {
                int bits = hazardMask(n);
                // An editable or embedded web surface can own the whole app's key dispatch.
                if ((bits & (1 | 2 | 4 | 256 | 512)) != 0) return true;
                // A passive progress indicator cannot consume a direction. Active widgets
                // matter if they are the source or share its parent/child path.
                if (n.isVisibleToUser() && n.isEnabled() && (bits & ~16) != 0 &&
                        relationTo(n, focused, parents) != 8) return true;
            }
            return false;
        }

        Found reject(int fallback, boolean full, AccessibilityNodeInfo focused,
                     Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
            if (nodes.isEmpty()) {
                Found result = missing(fallback);
                result.complete = full;
                return result;
            }
            relate(full, focused, parents);
            Found result = missing(19);
            result.complete = full;
            result.risks = this;
            return result;
        }

        void write(Bundle packet, int phase) {
            number(packet, "risk_phase", phase);
            number(packet, "risk_mask", mask);
            number(packet, "risk_relation", relation);
            number(packet, "risk_complete", complete);
            number(packet, "risk_count", nodes.size());
            number(packet, "risk_enabled", enabled);
            number(packet, "risk_focusable", focusable);
            number(packet, "risk_clickable", clickable);
            number(packet, "risk_setprogress_enabled", adjustable);
        }
    }

    private static Found focus(UiAutomation ui) {
        return focus(ui, false);
    }

    private static Found focus(UiAutomation ui, boolean calibration) {
        return focus(ui, calibration, calibration);
    }

    private static Found focus(UiAutomation ui, boolean calibration, boolean collectBounds) {
        boolean fresh = ui.clearCache();
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (root == null || calibration) {
            // Calibrated directions require a uniquely active and focused application window.
            AccessibilityWindowInfo only = null;
            for (AccessibilityWindowInfo window : ui.getWindows()) {
                if (calibration && window.isFocused() &&
                        (!window.isActive() || window.getType() != AccessibilityWindowInfo.TYPE_APPLICATION)) {
                    return missing(16);
                }
                if (window.isActive() && window.isFocused() &&
                        window.getType() == AccessibilityWindowInfo.TYPE_APPLICATION) {
                    if (only != null) return missing(16);
                    only = window;
                }
            }
            if (only == null) return missing(7);
            if (root == null) root = only.getRoot();
            if (root == null) return missing(7);
            if (root.getWindowId() != only.getId()) return missing(12);
        }
        if (!PACKAGE.contentEquals(value(root.getPackageName()))) return missing(8);
        int window = root.getWindowId();
        AccessibilityNodeInfo direct = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);

        // Some accessibility providers expose a focused virtual node in the tree while their
        // root.findFocus() path returns null. Read the actual native flags, without using pixel
        // positions, label uniqueness, DFS order, or a screen-coordinate fallback.
        ArrayDeque<AccessibilityNodeInfo> pending = new ArrayDeque<>();
        HashSet<AccessibilityNodeInfo> seen = new HashSet<>();
        Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents = new HashMap<>();
        Map<AccessibilityNodeInfo, Rect> bounds = collectBounds ? new HashMap<>() : null;
        RiskSummary risks = new RiskSummary();
        pending.add(root);
        AccessibilityNodeInfo unique = null;
        while (!pending.isEmpty()) {
            AccessibilityNodeInfo node = pending.removeFirst();
            if (seen.size() >= 256 || !seen.add(node) || (!fresh && !node.refresh())) {
                return risks.reject(14, false, null, parents);
            }
            if (node.getWindowId() != window || !PACKAGE.contentEquals(value(node.getPackageName()))) {
                return risks.reject(12, false, null, parents);
            }
            risks.record(node, hazardMask(node));
            if (bounds != null && node.isVisibleToUser()) {
                Rect area = new Rect();
                node.getBoundsInScreen(area);
                bounds.put(node, area);
            }
            if (node.isFocused()) {
                if (unique != null) return risks.reject(13, false, null, parents);
                unique = node;
            }
            int children = node.getChildCount();
            if (children + pending.size() + seen.size() > 256) return risks.reject(14, false, null, parents);
            for (int i = 0; i < children; i++) {
                AccessibilityNodeInfo child = node.getChild(i);
                if (child == null) return risks.reject(14, false, null, parents);
                parents.put(child, node);
                pending.addLast(child);
            }
        }
        if (unique == null) return calibration ? missing(9) : risks.reject(9, true, null, parents);
        if (direct != null && !direct.equals(unique)) {
            return calibration ? missing(15) : risks.reject(15, true, null, parents);
        }
        Found checked = verified(unique, window, direct == null ? 2 : 1);
        if (calibration && checked.node == null) return checked;
        if (risks.mask != 0) {
            if (!calibration) {
                return risks.reject(19, true, checked.node, parents);
            }
            risks.relate(true, checked.node, parents);
            if (risks.blocks(checked.node, parents)) checked = new Found(checked.node, 19, checked.method);
            checked.risks = risks;
        }
        checked.complete = true;
        checked.bounds = bounds;
        checked.parents = parents;
        if (calibration) checked.region = focusRegion(checked.node, parents);
        return checked;
    }

    private static int focusRegion(AccessibilityNodeInfo node,
                                   Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
        int nearest = 0;
        boolean top = false, bottom = false;
        while (node != null) {
            String resource = value(node.getViewIdResourceName());
            int area = resourceRegion(resource);
            if (area == 7) return area;
            top |= area == WIDE_TOP;
            bottom |= area == 1;
            if (nearest == 0) nearest = area;
            node = parents.get(node);
        }
        if (top && bottom) return 0;
        return top ? WIDE_TOP : nearest;
    }

    private static int resourceRegion(String resource) {
        String prefix = PACKAGE + ":id/";
        if (!resource.startsWith(prefix)) return 0;
        switch (resource.substring(prefix.length())) {
            case "top_nav_tabs": return WIDE_TOP;
            case "bottom_navigation": case "bottom_navigation_tabs_frame":
            case "bottom_nav_view": case "bottom_navigation_root_flat":
            case "bottom_navigation_root_stacked": return 1;
            case "top_level_home_page": return 2;
            case "top_level_library_page": return 3;
            case "top_level_search_page": return 4;
            case "top_level_radio_page": return 5;
            case "mini_player": case "music_player": case "seek_bar_controls":
            case "player_sheet_container": return 6;
            case "privacy_layout": case "terms_textview": case "signin_buttons_container":
            case "welcome_container": case "offers_main": return 7;
            case "tab_navigation_host": case "nested_nav_host_container":
            case "nested_nav_host_fragment": return 8;
            case "dialogs_host": return 9;
            case "top_level_new_page": return 10;
            default: return 0;
        }
    }

    // The historical passive probe reports every bit. Calibration evaluates the focused
    // dispatch branch separately in RiskSummary.blocks.
    private static int hazardMask(AccessibilityNodeInfo n) {
        String cls = value(n.getClassName());
        String simple = cls.substring(cls.lastIndexOf('.') + 1);
        int mask = n.isPassword() ? 1 : 0;
        if (n.isEditable() || simple.equals("EditText") || simple.equals("AutoCompleteTextView") ||
                simple.equals("MultiAutoCompleteTextView")) mask |= 2;
        if (simple.equals("WebView")) mask |= 4;
        if (n.isCheckable() || simple.equals("Switch") || simple.equals("SwitchCompat") ||
                simple.equals("CheckBox") || simple.equals("RadioButton") || simple.equals("ToggleButton")) mask |= 8;
        if (simple.equals("SeekBar") || simple.equals("RatingBar")) mask |= 32;
        if (simple.equals("Spinner") || simple.equals("NumberPicker")) mask |= 64;
        boolean passiveActions = true;
        for (AccessibilityNodeInfo.AccessibilityAction action : n.getActionList()) {
            if (action.equals(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT)) mask |= 256;
            if (action.equals(AccessibilityNodeInfo.AccessibilityAction.ACTION_PASTE)) mask |= 512;
            if (action.equals(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_PROGRESS)) mask |= 1024;
            if (!(action.equals(AccessibilityNodeInfo.AccessibilityAction.ACTION_ACCESSIBILITY_FOCUS) ||
                  action.equals(AccessibilityNodeInfo.AccessibilityAction.ACTION_CLEAR_ACCESSIBILITY_FOCUS) ||
                  action.equals(AccessibilityNodeInfo.AccessibilityAction.ACTION_SHOW_ON_SCREEN))) passiveActions = false;
        }
        if (n.getRangeInfo() != null && (mask & (32 | 64 | 1024)) == 0) {
            boolean passive = cls.equals("android.widget.ProgressBar") && mask == 0 && passiveActions &&
                !n.isFocused() && !n.isFocusable() && !n.isClickable() && !n.isLongClickable() && !n.isScrollable();
            mask |= passive ? 16 : 128;
        }
        return mask;
    }

    private static void number(Bundle bundle, String key, long value) {
        bundle.putString(key, Long.toString(value));
    }

    private Found confirmed(UiAutomation ui, AccessibilityNodeInfo prior, Bundle packet) throws Exception {
        if (endpoints) return confirmedTopSource(ui, prior, packet);
        long until = SystemClock.elapsedRealtime() + 1800;
        Found first;
        int attempts = 0;
        do {
            attempts++;
            first = focus(ui, calibration);
            if (first.node != null || (first.reason != 7 && first.reason != 9 && first.reason != 14) ||
                attempts == 6 || SystemClock.elapsedRealtime() >= until) break;
            SystemClock.sleep(140);
        } while (true);
        number(packet, "attempts", attempts);
        number(packet, "method", first.method);
        if (first.node == null || first.reason != 5) return first;
        if (!ordinary(first.node)) return missing(3);
        if (!calibration && prior == null && !expected.equals(digest(first.node))) return missing(4);
        if (prior != null && !prior.equals(first.node)) return missing(6);
        for (int i = 0; i < 2; i++) {
            SystemClock.sleep(140);
            Found next = focus(ui, calibration);
            if (next.node == null || next.reason != 5) return next;
            if (!first.node.equals(next.node) || !ordinary(next.node) ||
                (!calibration && prior == null && !expected.equals(digest(next.node)))) return missing(6);
            first = next;
        }
        return first;
    }

    private static void bounds(Bundle packet, String prefix, Found state, AccessibilityNodeInfo node) {
        Rect area = state.bounds == null ? null : state.bounds.get(node);
        if (area == null) return;
        number(packet, prefix + "_left", area.left);
        number(packet, prefix + "_top", area.top);
        number(packet, prefix + "_right", area.right);
        number(packet, prefix + "_bottom", area.bottom);
    }

    private static boolean exactTop(Found candidate, int window) {
        return candidate.reason == 5 && candidate.node != null && candidate.method == 1 &&
            candidate.node.getWindowId() == window && candidate.region == WIDE_TOP && ordinary(candidate.node);
    }

    private static Found confirmedTopSource(UiAutomation ui, AccessibilityNodeInfo prior, Bundle packet) {
        Found previous = null, latest = null;
        int matches = 0, conflicts = 0;
        String conflictField = prior == null ? "source_conflicts" : "refresh_conflicts";
        for (int attempt = 1; attempt <= 6; attempt++) {
            if (attempt != 1) SystemClock.sleep(180);
            latest = focus(ui, true);
            number(packet, "attempts", attempt);
            number(packet, "method", latest.method);
            if (latest.reason == 15) conflicts++;
            number(packet, conflictField, conflicts);
            if (latest.node != null && latest.reason == 5) {
                if (!exactTop(latest, latest.node.getWindowId())) return latest;
                if (prior != null && !prior.equals(latest.node)) return missing(6);
                matches = previous != null && previous.node.equals(latest.node) ? matches + 1 : 1;
                previous = latest;
                if (matches == 3) return latest;
            } else if (latest.reason == 7 || latest.reason == 9 || latest.reason == 14 || latest.reason == 15 ||
                       latest.reason == 18) {
                matches = 0;
                previous = null;
            } else {
                return latest;
            }
        }
        return latest.reason == 5 ? missing(6) : latest;
    }

    private static void captureStatus(Instrumentation observer, int code) {
        Bundle capture = new Bundle();
        long now = SystemClock.elapsedRealtimeNanos();
        number(capture, "capture_ns", now);
        number(capture, "capture_deadline_ns", now + 7_500_000_000L);
        observer.sendStatus(code, capture);
        SystemClock.sleep(8000);
    }

    private static Found settledTop(UiAutomation ui, int window, Bundle packet) {
        Found previous = null, latest = null;
        int matches = 0, disagreements = 0, hidden = 0;
        for (int i = 0; i < 7; i++) {
            if (i != 0) SystemClock.sleep(180);
            latest = focus(ui, true);
            if (latest.reason == 15) disagreements++;
            if (latest.reason == 18) hidden++;
            if (exactTop(latest, window)) {
                matches = previous != null && previous.node.equals(latest.node) ? matches + 1 : 1;
                previous = latest;
                if (matches == 3) break;
            } else {
                previous = null;
                matches = 0;
            }
        }
        number(packet, "extended_conflicts", disagreements);
        number(packet, "extended_hidden", hidden);
        if (matches == 3) return latest;
        return latest.reason == 5 ? missing(6) : latest;
    }

    private UiAutomation observer() {
        UiAutomation ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
        AccessibilityServiceInfo settings = ui.getServiceInfo();
        settings.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS |
            AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS |
            AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
        ui.setServiceInfo(settings);
        return ui;
    }

    // The passive entry point produces only a final integer report. It has no status handshake.
    private void surveyWindow() {
        Bundle packet = new Bundle();
        try {
            UiAutomation ui = observer();
            int attempts = 0;
            Found state;
            do {
                attempts++;
                state = focus(ui);
                if (state.complete || (state.reason != 7 && state.reason != 14) || attempts == 3) break;
                SystemClock.sleep(140);
            } while (true);
            number(packet, "survey", 1);
            number(packet, "source", state.reason);
            number(packet, "attempts", attempts);
            number(packet, "method", state.method);
            number(packet, "complete", state.complete ? 1 : 0);
            if (state.risks != null) state.risks.write(packet, 0);
            finish(Activity.RESULT_OK, packet);
        } catch (RuntimeException unavailable) {
            finish(Activity.RESULT_CANCELED, new Bundle());
        }
    }

    // Only the identifiers of the three known region-8 hosts are distinguished.
    // 1..3: focused node itself; 4..6: nearest enclosing host in the verified branch.
    // 7: strict wide-top region; 8: other confirmed region; 0: unavailable.
    private static int originKind(Found state) {
        if (state.reason != 5 || state.method != 1 || !state.complete || state.region == 0 || state.region == 7) return 0;
        if (state.region == WIDE_TOP) return exactTop(state, state.node.getWindowId()) ? 7 : 0;
        if (state.region != 8) return 8;
        for (AccessibilityNodeInfo n = state.node; n != null; n = state.parents.get(n)) {
            int role;
            switch (value(n.getViewIdResourceName())) {
                case PACKAGE + ":id/tab_navigation_host": role = 1; break;
                case PACKAGE + ":id/nested_nav_host_container": role = 2; break;
                case PACKAGE + ":id/nested_nav_host_fragment": role = 3; break;
                default: continue;
            }
            return n.equals(state.node) ? role : role + 3;
        }
        return 0;
    }

    // An ambiguous, missing or foreign foreground window invalidates the whole pair.
    private static int originWindow(UiAutomation ui) {
        if (!ui.clearCache()) return -1;
        int id = -1;
        for (AccessibilityWindowInfo w : ui.getWindows()) {
            if (!w.isFocused()) continue;
            AccessibilityNodeInfo root = w.getRoot();
            if (id >= 0 || !w.isActive() || w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION ||
                w.getId() < 0 || root == null || root.getWindowId() != w.getId() ||
                !PACKAGE.equals(value(root.getPackageName()))) return -1;
            id = w.getId();
        }
        return id;
    }

    private static boolean belongsToWindow(Found state, int window) {
        return state.reason != 7 && state.reason != 8 && state.reason != 12 && state.reason != 16 &&
            (state.node == null || state.node.getWindowId() == window);
    }

    private static int settledKind(Found earlier, Found later) {
        int kind = originKind(later);
        return kind != 0 && kind == originKind(earlier) && later.node.equals(earlier.node) ? kind : 0;
    }

    private static int[] sampleOrigin(UiAutomation ui) {
        int window = originWindow(ui);
        if (window < 0) throw new IllegalStateException();
        Found first = focus(ui, true, false);
        if (!belongsToWindow(first, window) || originWindow(ui) != window) throw new IllegalStateException();
        int initial = originKind(first);
        for (int i = 0; i < 8; i++) {
            SystemClock.sleep(250);
            if (originWindow(ui) != window) throw new IllegalStateException();
        }
        Found before = focus(ui, true, false);
        if (!belongsToWindow(before, window) || originWindow(ui) != window) throw new IllegalStateException();
        SystemClock.sleep(180);
        Found after = focus(ui, true, false);
        if (!belongsToWindow(after, window) || originWindow(ui) != window) throw new IllegalStateException();
        return new int[] {initial, settledKind(before, after)};
    }

    private void observeFocusOrigin() {
        try {
            int[] roles = sampleOrigin(observer());
            Bundle packet = new Bundle();
            number(packet, "initial_origin", roles[0]);
            number(packet, "settled_origin", roles[1]);
            finish(Activity.RESULT_OK, packet);
        } catch (RuntimeException unavailable) {
            finish(Activity.RESULT_CANCELED, new Bundle());
        }
    }

    @Override public void onStart() {
        if (focusOrigin) {
            observeFocusOrigin();
            return;
        }
        if (routeProbe != 0) {
            probeRoute();
            return;
        }
        if (survey) {
            surveyWindow();
            return;
        }
        int phase = 0;
        try {
            if (!calibration && (!nonce.matches("[a-f0-9]{32}") || !expected.matches("[a-f0-9]{64}"))) {
                throw new IllegalArgumentException();
            }
            UiAutomation ui = observer();
            AccessibilityNodeInfo pairOrigin = null, previousAfter = null;
            int stages = rightOnly ? 1 : calibration ? 4 : 2;
            // One read-only connection preserves native node identity across successive observations.
            for (phase = 0; phase < stages; phase++) {
                Bundle packet = new Bundle();
                Found source = confirmed(ui, previousAfter, packet);
                number(packet, "source", source.reason);
                if (source.node == null || source.reason != 5) {
                    if (source.risks != null) source.risks.write(packet, 1 + phase * 2);
                    sendStatus(20 + phase, packet);
                    break;
                }
                if (calibration && source.region == 7) {
                    number(packet, "source", 19);
                    number(packet, "source_region", source.region);
                    sendStatus(20 + phase, packet);
                    break;
                }
                if (endpoints) {
                    number(packet, "source_region", source.region);
                    if (!exactTop(source, source.node.getWindowId())) {
                        number(packet, "source", 4);
                        sendStatus(20 + phase, packet);
                        break;
                    }
                    captureStatus(this, 30);
                    Found refreshed = confirmed(ui, source.node, packet);
                    if (!exactTop(refreshed, source.node.getWindowId())) {
                        number(packet, "source", refreshed.reason == 5 ? 4 : refreshed.reason);
                        sendStatus(20 + phase, packet);
                        break;
                    }
                    source = refreshed;
                }
                if (phase % 2 == 0) pairOrigin = source.node;
                if (calibration && source.risks != null) source.risks.write(packet, 1 + phase * 2);
                number(packet, "from_ns", SystemClock.elapsedRealtimeNanos());
                sendStatus(10 + phase, packet);
                SystemClock.sleep(2200);
                number(packet, "after_ns", SystemClock.elapsedRealtimeNanos());
                Found after;
                Found settled;
                if (endpoints) {
                    int window = source.node.getWindowId();
                    after = settledTop(ui, window, packet);
                    settled = after;
                    if (exactTop(after, window)) {
                        captureStatus(this, 40);
                        settled = focus(ui, true);
                        number(packet, "capture_closed_ns", SystemClock.elapsedRealtimeNanos());
                        if (settled.reason == 5 && !exactTop(settled, window)) settled = missing(6);
                    }
                } else {
                    after = focus(ui, calibration);
                    SystemClock.sleep(160);
                    settled = focus(ui, calibration);
                }
                int reason = after.reason != 5 ? after.reason : settled.reason != 5 ? settled.reason : 0;
                if (calibration && reason == 0 && (after.region == 7 || settled.region == 7)) reason = 19;
                int end = after.node == null || settled.node == null ? 3 :
                    source.node.getWindowId() != after.node.getWindowId() ||
                    !after.node.equals(settled.node) || (reason == 0 && !ordinary(settled.node)) ? 4 :
                    source.node.equals(after.node) ? 1 : 2;
                RiskSummary postRisks = after.risks != null ? after.risks : settled.risks;
                if (postRisks != null) postRisks.write(packet, 2 + phase * 2);
                number(packet, "end", end);
                number(packet, "end_reason", reason);
                number(packet, "returned", phase % 2 == 1 && end == 2 && pairOrigin.equals(settled.node) ? 1 : 0);
                if (calibration && (end == 1 || end == 2)) {
                    bounds(packet, "source_before", source, source.node);
                    bounds(packet, "source_after", settled, source.node);
                    bounds(packet, "target_before", source, settled.node);
                    bounds(packet, "target_after", settled, settled.node);
                }
                if (calibration) {
                    number(packet, "source_region", source.region);
                    number(packet, "target_region", settled.region);
                    number(packet, "hidden_samples", (after.reason == 18 ? 1 : 0) +
                           (settled != after && settled.reason == 18 ? 1 : 0));
                }
                sendStatus(20 + phase, packet);
                if (reason != 0 || (end != 2 && (!calibration || end != 1))) break;
                previousAfter = settled.node;
            }
            finish(Activity.RESULT_OK, new Bundle());
        } catch (RuntimeException unavailable) {
            Bundle failure = new Bundle();
            number(failure, "source", 1);
            sendStatus(20 + Math.min(phase, calibration ? 3 : 1), failure);
            finish(Activity.RESULT_CANCELED, new Bundle());
        } catch (Exception unavailable) {
            finish(Activity.RESULT_CANCELED, new Bundle());
        }
    }

    private static String resource(AccessibilityNodeInfo node) {
        String id = value(node.getViewIdResourceName());
        String prefix = PACKAGE + ":id/";
        return id.startsWith(prefix) ? id.substring(prefix.length()) : "";
    }

    private static boolean under(AccessibilityNodeInfo node, String id,
                                 Map<AccessibilityNodeInfo, AccessibilityNodeInfo> parents) {
        for (AccessibilityNodeInfo current = parents.get(node); current != null; current = parents.get(current)) {
            if (id.equals(resource(current))) return true;
        }
        return false;
    }

    private static int routeRole(Found state, int requested) {
        if (state.reason != 5 || state.node == null || state.method != 1 || !ordinary(state.node)) return 0;
        if (state.region == WIDE_TOP) return 1;
        if (requested == 3 && state.node.isClickable()) {
            return state.region == 0 || state.region == 8 || state.region == 10 ? 4 : 0;
        }
        if (requested != 2 || !state.node.isClickable()) return 0;
        if ("dummyView".equals(resource(state.node)) && under(state.node, "floating_search_bar", state.parents)) {
            return 2;
        }
        if (!under(state.node, "landing_search_recycler", state.parents)) return 0;
        for (AccessibilityNodeInfo child : state.bounds.keySet()) {
            String id = resource(child);
            if (("search_landing_tile_image".equals(id) || "search_landing_tile_title".equals(id))
                    && RiskSummary.above(state.node, child, state.parents)) return 3;
        }
        return 0;
    }

    private void probeRoute() {
        try {
            Bundle packet = new Bundle();
            UiAutomation ui = observer();
            Found previous = null;
            int matches = 0, priorRole = 0;
            for (int attempt = 1; attempt <= 6; attempt++) {
                if (attempt > 1) SystemClock.sleep(180);
                Found state = focus(ui, true);
                int role = routeRole(state, routeProbe);
                if (role == 0) {
                    previous = null;
                    matches = 0;
                    if (state.reason == 19) break;
                    continue;
                }
                matches = previous != null && role == priorRole && previous.node.equals(state.node) ? matches + 1 : 1;
                previous = state;
                priorRole = role;
                if (matches == 3) {
                    number(packet, "source", state.reason);
                    number(packet, "method", state.method);
                    number(packet, "attempts", attempt);
                    number(packet, "role", role);
                    number(packet, "clickable", state.node.isClickable() ? 1 : 0);
                    number(packet, "confirmed_ns", SystemClock.elapsedRealtimeNanos());
                    finish(Activity.RESULT_OK, packet);
                    return;
                }
            }
            finish(Activity.RESULT_CANCELED, packet);
        } catch (RuntimeException unavailable) {
            finish(Activity.RESULT_CANCELED, new Bundle());
        }
    }
}
