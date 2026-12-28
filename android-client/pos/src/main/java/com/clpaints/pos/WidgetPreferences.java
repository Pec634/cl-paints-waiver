package com.clpaints.pos;

import android.content.Context;
import android.content.SharedPreferences;
import android.appwidget.AppWidgetManager;
import android.os.Bundle;
import java.util.ArrayList;
import java.util.List;

final class WidgetPreferences {
    static final String[] ROUTES = {"till","waiver","event_day","staff_home","checklists","incident"};
    static final String[] LABELS = {"Open till","Find waiver","Event day","Staff home","Checklists","Report incident"};
    static final String[] SHORT = {"Till","Waiver","Event day","Staff","Checks","Incident"};
    static final String[] FIELDS = {"event_kind","date","checklists","directions","refresh","sync"};
    static final String[] FIELD_LABELS = {"Event type","Date and time","Checklist totals","Event & directions button","Refresh button","Last sync time"};
    static SharedPreferences prefs(Context c) { return c.getSharedPreferences("staff_widget_layout", Context.MODE_PRIVATE); }
    static boolean show(Context c,int id,String field) { return prefs(c).getBoolean(id+":"+field,true); }
    static List<String> order(Context c,int id) {
        return WidgetLayout.order(prefs(c).getString(id+":order",String.join(",",ROUTES)));
    }
    static void clear(Context c,int id) {
        SharedPreferences.Editor e=prefs(c).edit().remove(id+":order").remove(id+":module");
        for(String field:FIELDS)e.remove(id+":"+field);
        e.apply();
    }
    static boolean portrait(Context c){return c.getResources().getConfiguration().orientation!=android.content.res.Configuration.ORIENTATION_LANDSCAPE;}
    static int height(Context c,AppWidgetManager m,int id) {
        Bundle o=m.getAppWidgetOptions(id);int min=o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT,200);
        return WidgetLayout.displayHeight(min,o.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT,min),portrait(c));
    }
    static int width(Context c,AppWidgetManager m,int id) {
        Bundle o=m.getAppWidgetOptions(id);int min=o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH,250);
        return WidgetLayout.displayWidth(min,o.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH,min),portrait(c));
    }
}
