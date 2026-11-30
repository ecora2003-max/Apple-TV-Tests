package tv.applemusic.checks.focus;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import java.util.ArrayDeque;
import java.util.HashSet;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/** Read-only observer. It never invokes a UI action, injects an event or starts an Activity. */
public final class FocusProbe extends Instrumentation {
    private static final String PACKAGE = "com.apple.android.music";
    private String nonce;
    private String expected;

    @Override public void onCreate(Bundle input) {
        super.onCreate(input);
        nonce = input.getString("nonce", "");
        expected = input.getString("expected", "");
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

    private static Found focus(UiAutomation ui) {
        boolean fresh = ui.clearCache();
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (root == null) {
            // Only the currently active AND focused application window may stand in for a delayed root.
            AccessibilityWindowInfo only = null;
            for (AccessibilityWindowInfo window : ui.getWindows()) {
                if (window.isActive() && window.isFocused() &&
                    window.getType() == AccessibilityWindowInfo.TYPE_APPLICATION) {
                    if (only != null) return missing(16);
                    only = window;
                }
            }
            if (only == null) return missing(7);
            root = only.getRoot();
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
        pending.add(root);
        AccessibilityNodeInfo unique = null;
        while (!pending.isEmpty()) {
            AccessibilityNodeInfo node = pending.removeFirst();
            if (seen.size() >= 256 || !seen.add(node)) return missing(14);
            if (!fresh && !node.refresh()) return missing(14);
            if (node.getWindowId() != window || !PACKAGE.contentEquals(value(node.getPackageName()))) {
                return missing(12);
            }
            if (hazard(node)) return missing(19);
            if (node.isFocused()) {
                if (unique != null) return missing(13);
                unique = node;
            }
            int children = node.getChildCount();
            if (children + pending.size() + seen.size() > 256) return missing(14);
            for (int i = 0; i < children; i++) {
                AccessibilityNodeInfo child = node.getChild(i);
                if (child == null) return missing(14);
                pending.addLast(child);
            }
        }
        if (unique == null) return missing(9);
        if (direct != null && !direct.equals(unique)) return missing(15);
        return verified(unique, window, direct == null ? 2 : 1);
    }

    private static boolean hazard(AccessibilityNodeInfo n) {
        String cls = value(n.getClassName());
        String simple = cls.substring(cls.lastIndexOf('.') + 1);
        return n.isPassword() || n.isEditable() || n.isCheckable() || n.getRangeInfo() != null ||
            simple.equals("WebView") || simple.equals("EditText") || simple.equals("AutoCompleteTextView") ||
            simple.equals("MultiAutoCompleteTextView") || simple.equals("SeekBar") || simple.equals("NumberPicker") ||
            simple.equals("RatingBar") || simple.equals("Spinner") || simple.equals("Switch") ||
            simple.equals("SwitchCompat") || simple.equals("CheckBox") || simple.equals("RadioButton") ||
            simple.equals("ToggleButton") ||
            n.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT) ||
            n.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_PASTE) ||
            n.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_PROGRESS);
    }

    private static void number(Bundle bundle, String key, long value) {
        bundle.putString(key, Long.toString(value));
    }

    private Found confirmed(UiAutomation ui, AccessibilityNodeInfo prior, Bundle packet) throws Exception {
        long until = SystemClock.elapsedRealtime() + 1800;
        Found first;
        int attempts = 0;
        do {
            attempts++;
            first = focus(ui);
            if (first.node != null || (first.reason != 7 && first.reason != 9 && first.reason != 14) ||
                attempts == 6 || SystemClock.elapsedRealtime() >= until) break;
            SystemClock.sleep(140);
        } while (true);
        number(packet, "attempts", attempts);
        number(packet, "method", first.method);
        if (first.node == null) return first;
        if (!ordinary(first.node)) return missing(3);
        if (prior == null && !expected.equals(digest(first.node))) return missing(4);
        if (prior != null && !prior.equals(first.node)) return missing(6);
        for (int i = 0; i < 2; i++) {
            SystemClock.sleep(140);
            Found next = focus(ui);
            if (next.node == null) return next;
            if (!first.node.equals(next.node) || !ordinary(next.node) ||
                (prior == null && !expected.equals(digest(next.node)))) return missing(6);
        }
        return first;
    }

    @Override public void onStart() {
        int phase = 0;
        try {
            if (!nonce.matches("[a-f0-9]{32}") || !expected.matches("[a-f0-9]{64}")) {
                throw new IllegalArgumentException();
            }
            UiAutomation ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
            AccessibilityServiceInfo settings = ui.getServiceInfo();
            settings.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS |
                AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS |
                AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
            ui.setServiceInfo(settings);
            AccessibilityNodeInfo original = null, previousAfter = null;
            // The exact same read-only connection and original native node survive the whole pair.
            for (phase = 0; phase < 2; phase++) {
                Bundle packet = new Bundle();
                Found source = confirmed(ui, previousAfter, packet);
                number(packet, "source", source.reason);
                if (source.node == null) {
                    sendStatus(20 + phase, packet);
                    break;
                }
                if (phase == 0) original = source.node;
                number(packet, "from_ns", SystemClock.elapsedRealtimeNanos());
                sendStatus(10 + phase, packet);
                SystemClock.sleep(2200);
                number(packet, "after_ns", SystemClock.elapsedRealtimeNanos());
                Found after = focus(ui);
                SystemClock.sleep(160);
                Found settled = focus(ui);
                int reason = after.node == null ? after.reason : settled.node == null ? settled.reason : 0;
                int end = reason != 0 ? 3 :
                    source.node.getWindowId() != after.node.getWindowId() ||
                    !after.node.equals(settled.node) || !ordinary(settled.node) ? 4 :
                    source.node.equals(after.node) ? 1 : 2;
                number(packet, "end", end);
                number(packet, "end_reason", reason);
                number(packet, "returned", phase == 1 && end == 2 && original.equals(settled.node) ? 1 : 0);
                sendStatus(20 + phase, packet);
                if (end != 2) break;
                previousAfter = settled.node;
            }
            finish(Activity.RESULT_OK, new Bundle());
        } catch (RuntimeException unavailable) {
            Bundle failure = new Bundle();
            number(failure, "source", 1);
            sendStatus(20 + Math.min(phase, 1), failure);
            finish(Activity.RESULT_CANCELED, new Bundle());
        } catch (Exception unavailable) {
            finish(Activity.RESULT_CANCELED, new Bundle());
        }
    }
}
