package com.clpaints.pos;
import org.junit.Test;
import static org.junit.Assert.*;
import java.util.Arrays;
public class WidgetLayoutTest {
    @Test public void orderOnlyAllowsUniqueFixedRoutes(){
        assertEquals(Arrays.asList("waiver","till"), WidgetLayout.order("waiver,https://invalid.test,till,waiver"));
        assertEquals(Arrays.asList("till"), WidgetLayout.order(""));
    }
    @Test public void orientationUsesActualLauncherBounds(){
        assertEquals(220,WidgetLayout.displayHeight(112,220,true));
        assertEquals(112,WidgetLayout.displayHeight(112,220,false));
        assertEquals(250,WidgetLayout.displayWidth(250,450,true));
        assertEquals(450,WidgetLayout.displayWidth(250,450,false));
        assertTrue(WidgetLayout.directionsFit(WidgetLayout.displayHeight(130,250,true),true,true,true));
    }
    @Test public void layoutUsesAvailableSize(){
        assertFalse(WidgetLayout.expanded(144));
        assertTrue(WidgetLayout.expanded(250));
        assertFalse(WidgetLayout.grid(250,116,4));
        assertTrue(WidgetLayout.grid(250,180,4));
        assertFalse(WidgetLayout.grid(500,180,4));
        assertFalse(WidgetLayout.grid(250,180,2));
        assertFalse(WidgetLayout.checklistFits(144,true,true));
        assertTrue(WidgetLayout.checklistFits(200,true,true));
        assertFalse(WidgetLayout.directionsFit(200,true,true,true));
        assertTrue(WidgetLayout.directionsFit(250,true,true,true));
        assertTrue(WidgetLayout.directionsFit(200,false,false,false));
    }
}
