package com.clpaints.pos;

import java.net.URI;

/** Only fixed, read-only destinations. Never accept a URL from a launcher. */
final class StaffWidgetPolicy {
    static final String EXTRA = "com.clpaints.pos.STAFF_WIDGET_ACTION";
    static final String ORIGIN = "https://my.clpaints.com";
    static final String SUMMARY = ORIGIN + "/admin/pos/widget-summary";

    static String destination(String action) {
        if (action == null) return null;
        switch (action) {
            case "till": return PortalPolicy.HOME;
            case "waiver": return PortalPolicy.HOME + "#pos-waiver-panel";
            case "event_day": return ORIGIN + "/admin/event-day";
            case "event_details": return ORIGIN + "/admin/pos/widget-event-details";
            case "module_readiness": return ORIGIN+"/admin/pos/widget-workspace/readiness";
            case "module_rota": return ORIGIN+"/admin/pos/widget-workspace/rota";
            case "module_performance": return ORIGIN+"/admin/pos/widget-workspace/performance";
            case "module_upcoming": return ORIGIN+"/admin/pos/widget-workspace/upcoming";
            case "module_travel": return ORIGIN+"/admin/pos/widget-workspace/travel";
            case "module_alerts": return ORIGIN+"/admin/pos/widget-workspace/alerts";
            case "checklists": return ORIGIN+"/admin/pos/widget-event-details";
            case "incident": return ORIGIN+"/admin/staff-reports/new/incident";
            case "staff_home": return ORIGIN + "/admin/dashboard"; // PIN staff redirect to their assigned workspace.
            default: return null;
        }
    }

    static boolean resetsSession(String value) {
        if (!PortalPolicy.trusted(value)) return false;
        String path = URI.create(value).getPath();
        return "/admin/logout".equals(path) || "/admin/login".equals(path)
            || "/admin/owner-login".equals(path) || "/admin/staff/login".equals(path)
            || "/admin/verify".equals(path)
            || "/admin/pos/staff/login".equals(path) || "/admin/pos/staff/logout".equals(path)
            || (path != null && path.startsWith("/admin/password-reset"));
    }

    static boolean canRefresh(String value) {
        if (!PortalPolicy.trusted(value) || resetsSession(value)) return false;
        String path = URI.create(value).getPath();
        return "/admin".equals(path) || (path != null && path.startsWith("/admin/"));
    }
}
