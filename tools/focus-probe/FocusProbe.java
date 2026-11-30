package tv.applemusic.checks.focus;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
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

    private static AccessibilityNodeInfo focus(UiAutomation ui) {
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (root == null || !PACKAGE.contentEquals(value(root.getPackageName()))) return null;
        AccessibilityNodeInfo n = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (n == null || !n.refresh() || !n.isFocused() || !n.isFocusable() || !n.isEnabled() ||
            !n.isVisibleToUser() || !PACKAGE.contentEquals(value(n.getPackageName())) ||
            root.getWindowId() != n.getWindowId()) return null;
        return n;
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
        try {
            if (!nonce.matches("[a-f0-9]{32}") || !expected.matches("[a-f0-9]{64}")) {
                throw new IllegalArgumentException();
            }
            UiAutomation ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
            AccessibilityServiceInfo settings = ui.getServiceInfo();
            settings.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
            ui.setServiceInfo(settings);
            AccessibilityNodeInfo first = focus(ui);
            status = first == null ? 2 : !safe(first) ? 3 : !expected.equals(digest(first)) ? 4 : 5;
            if (status == 5) {
                for (int sample = 0; sample < 2; sample++) {
                    SystemClock.sleep(150);
                    AccessibilityNodeInfo current = focus(ui);
                    if (current == null || !first.equals(current) || !safe(current) ||
                        !expected.equals(digest(current))) {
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
                AccessibilityNodeInfo after = focus(ui);
                SystemClock.sleep(120);
                AccessibilityNodeInfo settled = focus(ui);
                end = after == null || settled == null ? 3 :
                    first.getWindowId() != after.getWindowId() || !after.equals(settled) ? 4 :
                    first.equals(after) ? 1 : 2;
                number(result, "from_ns", from);
                number(result, "after_ns", sampleTime);
            }
        } catch (Exception unavailable) {
            status = 1;
        }
        number(result, "source", status);
        number(result, "end", end);
        finish(Activity.RESULT_OK, result);
    }
}
