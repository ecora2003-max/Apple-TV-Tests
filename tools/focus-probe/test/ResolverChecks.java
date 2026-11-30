import android.app.*;
import android.view.accessibility.*;
import java.lang.reflect.*;
public class ResolverChecks {
    static int count;
    static void verify(UiAutomation ui,int reason,int method) throws Exception {
        verify(ui,reason,method,false);
    }
    static void verify(UiAutomation ui,int reason,int method,boolean calibration) throws Exception {
        Class<?> cls=Class.forName("tv.applemusic.checks.focus.FocusProbe");
        Method fn=cls.getDeclaredMethod("focus",UiAutomation.class,Boolean.TYPE);
        fn.setAccessible(true);
        Object result=fn.invoke(null,ui,calibration);
        Field code=result.getClass().getDeclaredField("reason"),kind=result.getClass().getDeclaredField("method");
        code.setAccessible(true);
        kind.setAccessible(true);
        if(code.getInt(result)!=reason||kind.getInt(result)!=method)throw new AssertionError("check "+count+" expected "+reason+"/"+method+" got "+code.getInt(result)+"/"+kind.getInt(result));
        count++;
    }
    static void risk(UiAutomation ui,int mask,int relation,int complete,int adjustable) throws Exception {
        Class<?> cls=Class.forName("tv.applemusic.checks.focus.FocusProbe");
        Method fn=cls.getDeclaredMethod("focus",UiAutomation.class);
        fn.setAccessible(true);
        Object result=fn.invoke(null,ui);
        Field risks=result.getClass().getDeclaredField("risks");
        risks.setAccessible(true);
        Object data=risks.get(result);
        int[] expected= {
            mask,relation,complete,adjustable
        }
        ;
        String[] fields= {
            "mask","relation","complete","adjustable"
        }
        ;
        for(int i=0;i<fields.length;i++) {
            Field value=data.getClass().getDeclaredField(fields[i]);
            value.setAccessible(true);
            if(value.getInt(data)!=expected[i])throw new AssertionError(fields[i]+" expected "+expected[i]+" got "+value.getInt(data));
        }
        count++;
    }

    static void region(UiAutomation ui,int expected) throws Exception {
        Class<?> cls=Class.forName("tv.applemusic.checks.focus.FocusProbe");
        Method fn=cls.getDeclaredMethod("focus",UiAutomation.class,Boolean.TYPE);
        fn.setAccessible(true);
        Object result=fn.invoke(null,ui,true);
        Field area=result.getClass().getDeclaredField("region");
        area.setAccessible(true);
        if(area.getInt(result)!=expected)throw new AssertionError("expected focus region "+expected);
        count++;
    }
    static void routeRole(UiAutomation ui,int mode,int expected) throws Exception {
        Class<?> cls=Class.forName("tv.applemusic.checks.focus.FocusProbe");
        Method focus=cls.getDeclaredMethod("focus",UiAutomation.class,Boolean.TYPE);
        focus.setAccessible(true);
        Object state=focus.invoke(null,ui,true);
        Method role=cls.getDeclaredMethod("routeRole",state.getClass(),Integer.TYPE);
        role.setAccessible(true);
        if(!role.invoke(null,state,mode).equals(expected))throw new AssertionError("expected route role "+expected);
        count++;
    }
    static void originSamples() throws Exception {
        final String prefix = "com.apple.android.music:id/";
        Class<?> probe = Class.forName("tv.applemusic.checks.focus.FocusProbe");
        Method sample = probe.getDeclaredMethod("sampleOrigin", UiAutomation.class);
        sample.setAccessible(true);
        AccessibilityNodeInfo root = new AccessibilityNodeInfo() {
            @Override public void getBoundsInScreen(android.graphics.Rect unused) {
                throw new AssertionError("focus-origin requested raw geometry");
            }
        };
        AccessibilityNodeInfo leaf = new AccessibilityNodeInfo();
        AccessibilityNodeInfo other = new AccessibilityNodeInfo();
        AccessibilityWindowInfo window = new AccessibilityWindowInfo();
        UiAutomation ui = new UiAutomation();
        root.child.add(leaf);
        root.child.add(other);
        ui.root = root;
        window.root = root;
        ui.wins.add(window);
        root.direct = leaf;
        leaf.focus = true;
        String[] hosts = {"tab_navigation_host", "nested_nav_host_container", "nested_nav_host_fragment"};
        other.resource = prefix + "top_nav_tabs"; // visible sibling must never win
        for (int i = 0; i < hosts.length; i++) {
            root.resource = prefix + hosts[(i + 1) % hosts.length];
            leaf.resource = prefix + hosts[i];
            originPair(sample, ui, i + 1, i + 1);
            root.resource = leaf.resource;
            leaf.resource = "";
            originPair(sample, ui, i + 4, i + 4);
        }
        leaf.resource = prefix + "top_nav_tabs";
        originPair(sample, ui, 7, 7);
        root.resource = prefix + "bottom_navigation";
        originPair(sample, ui, 0, 0);
        root.resource = prefix + "top_level_radio_page";
        leaf.resource = "";
        originPair(sample, ui, 8, 8);
        root.direct = null;
        originPair(sample, ui, 0, 0);
        root.direct = leaf;
        other.focus = true;
        originPair(sample, ui, 0, 0);
        other.focus = false;
        leaf.risky = true;
        originPair(sample, ui, 0, 0);
        leaf.risky = false;
        UiAutomation moving = new UiAutomation() {
            int reads;
            @Override public AccessibilityNodeInfo getRootInActiveWindow() {
                if (++reads == 3) { leaf.focus = false; other.focus = true; root.direct = other; }
                return root;
            }
        };
        moving.root = root;
        moving.wins.add(window);
        other.resource = leaf.resource;
        originPair(sample, moving, 8, 0); // same reported role, different native focused node
        UiAutomation replacing = new UiAutomation() {
            int reads;
            @Override public java.util.List<AccessibilityWindowInfo> getWindows() {
                window.id = ++reads == 6 ? 10 : 9;
                return wins;
            }
        };
        replacing.root = root;
        replacing.wins.add(window);
        rejectOrigin(sample, replacing);
        window.id = 9;
        ui.wins.add(window);
        rejectOrigin(sample, ui);
        ui.wins.remove(1);
        root.pkg = "other.package";
        rejectOrigin(sample, ui);
        UiAutomation stale = new UiAutomation() {
            @Override public boolean clearCache() { return false; }
        };
        root.pkg = "com.apple.android.music";
        stale.root = root;
        stale.wins.add(window);
        rejectOrigin(sample, stale);
    }

    static void originPair(Method sample, UiAutomation ui, int a, int b) throws Exception {
        int[] pair = (int[]) sample.invoke(null, ui);
        if (pair[0] != a || pair[1] != b) throw new AssertionError("incorrect passive focus pair");
        count++;
    }

    static void rejectOrigin(Method sample, UiAutomation ui) throws Exception {
        try {
            sample.invoke(null, ui);
            throw new AssertionError("accepted a different or ambiguous application window");
        } catch (InvocationTargetException expected) {
            if (!(expected.getCause() instanceof IllegalStateException)) throw expected;
            count++;
        }
    }

    public static void main(String[] unused) throws Exception {
        UiAutomation u=new UiAutomation();
        verify(u,7,0);
        AccessibilityNodeInfo root=new AccessibilityNodeInfo(), one=new AccessibilityNodeInfo(), two=new AccessibilityNodeInfo();
        u.root=root;
        root.child.add(one);
        root.child.add(two);
        verify(u,9,0);
        one.focus=true;
        verify(u,5,2);
        root.direct=one;
        verify(u,5,1);
        one.fresh=false;
        verify(u,10,0);
        one.fresh=true;
        one.focus=false;
        verify(u,9,0);
        one.focus=true;
        one.shown=false;
        verify(u,18,0);
        one.shown=true;
        one.enabled=false;
        verify(u,17,0);
        one.enabled=true;
        two.risky=true;
        verify(u,19,0);
        two.risky=false;
        root.direct=two;
        verify(u,15,0);
        root.direct=null;
        two.focus=true;
        verify(u,13,0);
        two.focus=false;
        two.id=11;
        verify(u,12,0);
        two.id=9;
        two.pkg="foreign";
        verify(u,12,0);
        two.pkg="com.apple.android.music";
        root.child.add(null);
        verify(u,14,0);
        root.child.remove(2);
        root.child.add(root);
        verify(u,14,0);
        root.child.remove(2);
        root.pkg="foreign";
        verify(u,8,0);
        root.pkg="com.apple.android.music";
        u.root=null;
        AccessibilityWindowInfo w=new AccessibilityWindowInfo();
        w.root=root;
        u.wins.add(w);
        verify(u,5,2);
        w.id=15;
        verify(u,12,0);
        w.id=9;
        u.wins.add(new AccessibilityWindowInfo());
        verify(u,16,0);
        u.wins.clear();
        u.root=root;
        two.kind="android.widget.ProgressBar";
        two.range=new AccessibilityNodeInfo.RangeInfo();
        two.focusable=false;
        risk(u,16,8,1,0);
        two.focusable=true;
        risk(u,128,8,1,0);
        two.focusable=false;
        two.actions.add(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_PROGRESS);
        risk(u,1024,8,1,1);
        two.enabled=false;
        risk(u,1024,8,1,0);
        two.enabled=true;
        two.kind="android.widget.SeekBar";
        risk(u,1056,8,1,1);
        two.actions.clear();
        two.range=null;
        two.kind="android.webkit.WebView";
        risk(u,4,8,1,0);
        two.kind="android.widget.Spinner";
        risk(u,64,8,1,0);
        two.kind="android.view.View";
        two.checkable=true;
        risk(u,8,8,1,0);
        two.checkable=false;
        two.editable=true;
        risk(u,2,8,1,0);
        two.editable=false;
        two.actions.add(AccessibilityNodeInfo.AccessibilityAction.ACTION_PASTE);
        two.actions.add(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT);
        risk(u,768,8,1,0);
        two.actions.clear();
        one.risky=true;
        risk(u,1,1,1,0);
        one.risky=false;
        root.risky=true;
        risk(u,1,2,1,0);
        root.risky=false;
        root.child.remove(two);
        one.child.add(two);
        two.risky=true;
        risk(u,1,4,1,0);
        two.child.add(null);
        risk(u,1,16,0,0);
        two.child.clear();
        two.risky=false;
        one.child.clear();
        root.child.add(two);
        verify(u,7,0,true);
        u.wins.add(w);
        w.root=root;
        two.kind="android.widget.SeekBar";
        two.actions.add(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_PROGRESS);
        two.focusable=true;
        verify(u,5,2,true);
        one.focus=false;
        two.focus=true;
        verify(u,19,2,true);
        one.focus=true;
        two.focus=false;
        root.child.remove(two);
        one.child.add(two);
        verify(u,19,2,true);
        one.child.clear();
        root.child.add(two);
        two.kind="android.webkit.WebView";
        two.actions.clear();
        verify(u,19,2,true);
        two.kind="android.widget.EditText";
        verify(u,19,2,true);
        two.kind="android.view.View";
        one.focus=false;
        verify(u,9,0,true);
        one.focus=true;
        w.type=2;
        verify(u,16,0,true);
        w.type=1;
        w.id=42;
        verify(u,12,0,true);
        w.id=9;
        one.resource="com.apple.android.music:id/top_nav_tabs";
        region(u,11);
        root.resource="com.apple.android.music:id/privacy_layout";
        region(u,7);
        root.resource="other.package:id/privacy_layout";
        region(u,11);
        root.resource="com.apple.android.music:id/bottom_navigation";
        region(u,0);
        one.resource="";
        region(u,1);
        root.resource="";
        root.direct=one;
        one.resource="com.apple.android.music:id/top_nav_tabs";
        routeRole(u,1,1);
        one.clickable=true;
        one.resource="com.apple.android.music:id/dummyView";
        routeRole(u,2,0);
        root.resource="com.apple.android.music:id/floating_search_bar";
        routeRole(u,2,2);
        routeRole(u,1,0);
        root.resource="com.apple.android.music:id/landing_search_recycler";
        one.resource="";
        root.child.remove(two);
        one.child.add(two);
        two.resource="com.apple.android.music:id/search_landing_tile_image";
        routeRole(u,2,3);
        two.shown=false;
        routeRole(u,2,0);
        routeRole(u,3,4);
        root.resource="com.apple.android.music:id/privacy_layout";
        routeRole(u,3,0);
        originSamples();
        System.out.println(count+" production resolver checks passed on host");
    }
}
