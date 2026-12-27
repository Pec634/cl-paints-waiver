package com.clpaints.pos;
import org.junit.Test;
import static org.junit.Assert.*;
public class StaffModulePolicyTest {
    @Test public void compactSizeAndTextsRetainSafeMeaning(){
        assertTrue(WidgetLayout.compactModule(110,112));
        assertTrue(WidgetLayout.compactModule(180,150));
        assertTrue(WidgetLayout.compactModule(225,174));
        assertFalse(WidgetLayout.compactModule(250,176));
        long now=1800000000000L, elapsed=100000;
        StaffWidgetTimer timer=new StaffWidgetTimer("event",now,now+10000,now+3000,now+9000,elapsed,now,"event",true,1,2,true,new long[]{now+7200000});
        assertEquals("Checks",StaffModulePolicy.compactLabel("readiness"));
        assertEquals("Needs review",StaffModulePolicy.compactStatus("readiness",timer,true,elapsed));
        assertEquals("Managers only",StaffModulePolicy.compactStatus("performance",timer,true,elapsed));
        assertEquals("Sign in to POS",StaffModulePolicy.compactStatus("performance",timer,false,elapsed));
        assertTrue(StaffModulePolicy.compactStatus("upcoming",timer,true,elapsed).contains("See all"));
    }
    @Test public void onlyFixedModulesAndAnonymousDates(){
        long now=1800000000000L, elapsed=100000;
        assertEquals("readiness",StaffModulePolicy.type("https://bad.test"));
        assertEquals("https://my.clpaints.com/admin/pos/widget-workspace/performance",StaffWidgetPolicy.destination("module_performance"));
        assertNull(StaffWidgetPolicy.destination("module_performance?private=true"));
        StaffWidgetTimer timer=new StaffWidgetTimer("event",now,now+10000,now+3000,now+9000,elapsed,now,"event",true,1,2,true,new long[]{now+7200000,now+3600000});
        assertEquals(0xffffa1ae,StaffModulePolicy.colour("readiness",timer,true));
        assertEquals(0xffe7e0ff,StaffModulePolicy.colour("readiness",timer,false));
        assertTrue(StaffModulePolicy.status("upcoming",timer,true,elapsed).contains("in 1h"));
        assertEquals("Management access required",StaffModulePolicy.status("performance",timer,true,elapsed));
        assertEquals("Open POS to sign in / refresh",StaffModulePolicy.status("readiness",timer,false,elapsed));
        assertEquals(2,StaffModulePolicy.parseStarts(StaffModulePolicy.serializeStarts(timer.upcomingStarts)).length);
        assertEquals(0,StaffModulePolicy.parseStarts("bad").length);
    }
}
