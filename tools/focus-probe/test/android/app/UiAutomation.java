package android.app;
import android.view.accessibility.*;
import java.util.*;
public class UiAutomation {
    public boolean clearCache() {
        return true;
    }
    public AccessibilityNodeInfo root;
    public List<AccessibilityWindowInfo> wins=new ArrayList<>();
    public AccessibilityNodeInfo getRootInActiveWindow() {
        return root;
    }
    public List<AccessibilityWindowInfo> getWindows() {
        return wins;
    }
}
