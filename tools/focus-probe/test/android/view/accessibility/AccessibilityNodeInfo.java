package android.view.accessibility;
import java.util.*;
public class AccessibilityNodeInfo {
    public static final int FOCUS_INPUT=1;
    public int id=9;
    public String pkg="com.apple.android.music";
    public boolean focus,shown=true,enabled=true,focusable=true,fresh=true;
    public AccessibilityNodeInfo direct;
    public List<AccessibilityNodeInfo> child=new ArrayList<>();
    public boolean risky;
    public CharSequence getClassName() {
        return "android.view.View";
    }
    public boolean isEditable() {
        return false;
    }
    public boolean isPassword() {
        return risky;
    }
    public boolean isCheckable() {
        return false;
    }
    public static class RangeInfo {
    }
    public RangeInfo getRangeInfo() {
        return null;
    }
    public static class AccessibilityAction {
        public static final AccessibilityAction ACTION_PASTE=new AccessibilityAction(),ACTION_SET_TEXT=new AccessibilityAction(),ACTION_SET_PROGRESS=new AccessibilityAction();
    }
    public List<AccessibilityAction> getActionList() {
        return new ArrayList<>();
    }
    public int getWindowId() {
        return id;
    }
    public CharSequence getPackageName() {
        return pkg;
    }
    public boolean isVisibleToUser() {
        return shown;
    }
    public boolean isEnabled() {
        return enabled;
    }
    public boolean isFocusable() {
        return focusable;
    }
    public boolean refresh() {
        return fresh;
    }
    public boolean isFocused() {
        return focus;
    }
    public AccessibilityNodeInfo findFocus(int f) {
        return direct;
    }
    public AccessibilityNodeInfo getChild(int i) {
        return child.get(i);
    }
    public int getChildCount() {
        return child.size();
    }
}
