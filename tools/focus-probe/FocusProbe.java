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
        // A non-null direct signal must itself be valid; don't fall through a contradiction.
        if (direct != null) return verified(direct, window, 1);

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
            if (node.getWindowId() != window || !PACKAGE.contentEquals(value(node.getPackageName()))) {
                return missing(12);
            }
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
        return unique == null ? missing(9) : verified(unique, window, 2);
    }

    private static boolean safe(AccessibilityNodeInfo n) {
        return ordinary(n) && !n.isEditable() && !n.isPassword() && !n.isCheckable() && n.getRangeInfo() == null &&
            !n.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT) &&
            !n.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_PROGRESS);
    }

    private static void number(Bundle bundle, String key, long value) {
        bundle.putString(key, Long.toString(value));
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        int status = 1;
        int end = 0;
        int method = 0;
        int attempts = 0;
        int endReason = 0;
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
            long until = SystemClock.elapsedRealtime() + 1800;
            Found source;
            do {
                attempts++;
                source = focus(ui);
                if (source.node != null || source.reason == 8 || source.reason == 12 ||
                    source.reason == 13 || source.reason == 16 || attempts == 6 ||
                    SystemClock.elapsedRealtime() >= until) break;
                SystemClock.sleep(140);
            } while (true);
            AccessibilityNodeInfo first = source.node;
            method = source.method;
            status = first == null ? source.reason : !safe(first) ? 3 : !expected.equals(digest(first)) ? 4 : 5;
            if (status == 5) {
                for (int sample = 0; sample < 2; sample++) {
                    SystemClock.sleep(150);
                    Found observation = focus(ui);
                    AccessibilityNodeInfo current = observation.node;
                    if (current == null) {
                        status = observation.reason;
                        break;
                    }
                    if (!first.equals(current) || !safe(current) || !expected.equals(digest(current))) {
                        status = 6;
                        break;
                    }
                }
            }
            if (status == 5) {
                long from = SystemClock.elapsedRealtimeNanos();
                Bundle ready = new Bundle();
                number(ready, "ready", 1);
                sendStatus(1, ready);
                // Host sends at most one guarded direction while this observer stays connected.
                SystemClock.sleep(2200);
                long sampleTime = SystemClock.elapsedRealtimeNanos();
                Found afterSource = focus(ui);
                SystemClock.sleep(120);
                Found settledSource = focus(ui);
                AccessibilityNodeInfo after = afterSource.node;
                AccessibilityNodeInfo settled = settledSource.node;
                endReason = after == null ? afterSource.reason : settled == null ? settledSource.reason : 0;
                end = after == null || settled == null ? 3 :
                    first.getWindowId() != after.getWindowId() || !after.equals(settled) ? 4 :
                    first.equals(after) ? 1 : 2;
                number(result, "from_ns", from);
                number(result, "after_ns", sampleTime);
            }
        } catch (Exception unavailable) {
            status = 1;
        }
        number(result, "method", method);
        number(result, "attempts", attempts);
        number(result, "end_reason", endReason);
        number(result, "source", status);
        number(result, "end", end);
        finish(Activity.RESULT_OK, result);
    }
}
