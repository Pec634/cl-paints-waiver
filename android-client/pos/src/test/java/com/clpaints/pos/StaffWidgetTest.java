package com.clpaints.pos;

import org.junit.Test;
import static org.junit.Assert.*;

public class StaffWidgetTest {
    private static final long NOW = 1_800_000_000_000L, ELAPSED = 100_000L, M = 60_000L;

    @Test public void onlyFixedShortcutDestinationsAndSignoutClearing() {
        assertEquals(PortalPolicy.HOME, StaffWidgetPolicy.destination("till"));
        assertEquals(PortalPolicy.HOME + "#pos-waiver-panel", StaffWidgetPolicy.destination("waiver"));
        assertEquals("https://my.clpaints.com/admin/event-day", StaffWidgetPolicy.destination("event_day"));
        assertEquals("https://my.clpaints.com/admin/pos/widget-event-details", StaffWidgetPolicy.destination("event_details"));
        assertNull(StaffWidgetPolicy.destination("event_details?destination=private"));
        assertEquals("https://my.clpaints.com/admin/dashboard", StaffWidgetPolicy.destination("staff_home"));
        assertNull(StaffWidgetPolicy.destination("https://evil.test"));
        assertNull(StaffWidgetPolicy.destination("/admin/logout"));
        assertTrue(StaffWidgetPolicy.resetsSession("https://my.clpaints.com/admin/pos/staff/logout"));
        assertTrue(StaffWidgetPolicy.resetsSession("https://my.clpaints.com/admin/logout?next=home"));
        assertTrue(StaffWidgetPolicy.resetsSession("https://my.clpaints.com/admin/verify"));
        assertFalse(StaffWidgetPolicy.canRefresh("https://my.clpaints.com/admin/login"));
        assertFalse(StaffWidgetPolicy.canRefresh("https://evil.test/admin/pos"));
        assertTrue(StaffWidgetPolicy.canRefresh(PortalPolicy.HOME));
    }

    @Test public void timerColoursAtThresholdsAndPaidExtension() {
        StaffWidgetTimer s = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+21*M, ELAPSED, NOW);
        assertTrue(s.valid(ELAPSED, NOW));
        assertEquals("upcoming", s.phase(ELAPSED));
        assertEquals("green", s.phase(ELAPSED+M));
        assertEquals("green", s.phase(ELAPSED+6*M-1));
        assertEquals("amber", s.phase(ELAPSED+6*M));
        assertEquals("over", s.phase(ELAPSED+21*M));
        assertEquals(ELAPSED+M, s.nextUpdate(ELAPSED));
        assertEquals(ELAPSED+6*M, s.nextUpdate(ELAPSED+M));
        assertEquals(ELAPSED+21*M, s.clockBase(NOW+21*M));
        StaffWidgetTimer paid = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+51*M, ELAPSED, NOW);
        assertEquals("green", paid.phase(ELAPSED+22*M));
    }

    @Test public void eventKindLabelsCannotExposeFreeText() {
        StaffWidgetTimer s = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+21*M,
            ELAPSED, NOW, "private_booking", true);
        assertEquals("Private booking", s.eventLabel());
        assertTrue(s.detailsAvailable);
        StaffWidgetTimer unsafe = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+21*M,
            ELAPSED, NOW, "12 Private Street or Customer Name", false);
        assertEquals("Event", unsafe.eventLabel());
        assertEquals("event", unsafe.eventKind);
        assertFalse(unsafe.detailsAvailable);
    }

    @Test public void onlyAuthorizedNonemptyChecklistCountsAreDisplayed() {
        StaffWidgetTimer s = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+21*M,
            ELAPSED, NOW, "private_booking", true, 2, 1);
        assertEquals("2 completed · 1 outstanding", s.checklistsLabel());
        for (int[] pair : new int[][]{{-1,0},{0,-1},{0,0},{100001,1}}) {
            StaffWidgetTimer unknown = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+21*M,
                ELAPSED, NOW, "event", true, pair[0],pair[1]);
            assertEquals("Checklist status unavailable",unknown.checklistsLabel());
        }
        StaffWidgetTimer denied = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW+M, NOW+21*M,
            ELAPSED, NOW, "event", false, 2, 1);
        assertEquals("Checklist status unavailable",denied.checklistsLabel());
    }

    @Test public void expiredAndInvalidSnapshotsAreNotDisplayable() {
        StaffWidgetTimer s = new StaffWidgetTimer("event", NOW, NOW+30*M, NOW, NOW+10*M, ELAPSED, NOW);
        assertTrue(s.valid(ELAPSED+29*M, NOW+29*M));
        assertFalse(s.valid(ELAPSED+30*M, NOW+30*M));
        assertFalse(s.valid(ELAPSED-1, NOW));
        assertFalse(s.valid(ELAPSED, NOW+10*M));
        assertFalse(new StaffWidgetTimer("unknown", NOW, NOW+M, 0, 0, ELAPSED, NOW).valid(ELAPSED, NOW));
        assertFalse(new StaffWidgetTimer("event", NOW, NOW+M, NOW, NOW-1, ELAPSED, NOW).valid(ELAPSED, NOW));
        assertFalse(new StaffWidgetTimer("event", NOW, NOW+31*M, NOW, NOW+M, ELAPSED, NOW).valid(ELAPSED, NOW));
    }
}
