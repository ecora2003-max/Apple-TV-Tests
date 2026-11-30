package android.view.accessibility;
import android.graphics.Rect;
import java.util.*;
public class AccessibilityNodeInfo {
    public static final int FOCUS_INPUT=1;
    public int id=9;
    public String pkg="com.apple.android.music";
    public boolean focus,shown=true,enabled=true,focusable=true,fresh=true;
    public AccessibilityNodeInfo direct;
    public List<AccessibilityNodeInfo> child=new ArrayList<>();
    public boolean risky,clickable,longClickable,scrollable,editable,checkable;
    public String kind="android.view.View";
    public String resource="";
    public String getViewIdResourceName() {
        return resource;
    }
    public CharSequence getClassName() {
        return kind;
    }
    public boolean isClickable() {
        return clickable;
    }
    public boolean isLongClickable() {
        return longClickable;
    }
    public boolean isScrollable() {
        return scrollable;
    }
    public boolean isEditable() {
        return editable;
    }
    public boolean isPassword() {
        return risky;
    }
    public boolean isCheckable() {
        return checkable;
    }
    public static class RangeInfo {
    }
    public RangeInfo range;
    public RangeInfo getRangeInfo() {
        return range;
    }
    public static class AccessibilityAction {
        public static final AccessibilityAction ACTION_PASTE=new AccessibilityAction(),ACTION_SET_TEXT=new AccessibilityAction(),ACTION_SET_PROGRESS=new AccessibilityAction(),ACTION_ACCESSIBILITY_FOCUS=new AccessibilityAction(),ACTION_CLEAR_ACCESSIBILITY_FOCUS=new AccessibilityAction(),ACTION_SHOW_ON_SCREEN=new AccessibilityAction();
    }
    public List<AccessibilityAction> actions=new ArrayList<>();
    public List<AccessibilityAction> getActionList() {
        return actions;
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
    public void getBoundsInScreen(Rect bounds) {
        bounds.right = 24;
        bounds.bottom = 16;
    }
}
