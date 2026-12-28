package com.clpaints.pos;
import android.appwidget.AppWidgetProvider;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.SystemClock;
import android.widget.RemoteViews;

/** Each instance can become one independent staff module. No personal or financial launcher data. */
public final class StaffModuleWidget extends AppWidgetProvider {
    static boolean enabled(Context c){return AppWidgetManager.getInstance(c).getAppWidgetIds(new ComponentName(c,StaffModuleWidget.class)).length>0;}
    static String type(Context c,int id){return StaffModulePolicy.type(WidgetPreferences.prefs(c).getString(id+":module","readiness"));}
    static void render(Context c){
        AppWidgetManager m=AppWidgetManager.getInstance(c);
        StaffWidgetTimer timer=StaffWidgetSync.read(c);
        boolean valid=timer!=null&&timer.valid(SystemClock.elapsedRealtime(),System.currentTimeMillis());
        for(int id:m.getAppWidgetIds(new ComponentName(c,StaffModuleWidget.class))){
            String type=type(c,id);
            boolean compact=WidgetLayout.compactModule(WidgetPreferences.width(c,m,id),WidgetPreferences.height(c,m,id));
            RemoteViews v=new RemoteViews(c.getPackageName(),compact?R.layout.staff_module_compact:R.layout.staff_module_widget);
            v.setTextViewText(R.id.module_title,(valid&&SystemClock.elapsedRealtime()-timer.receivedElapsed>20*60_000L?"Stale · ":"")+(compact?StaffModulePolicy.compactLabel(type):StaffModulePolicy.label(type)));
            v.setTextViewText(R.id.module_status,compact?StaffModulePolicy.compactStatus(type,timer,valid,SystemClock.elapsedRealtime()):StaffModulePolicy.status(type,timer,valid,SystemClock.elapsedRealtime()));
            v.setTextColor(R.id.module_status,StaffModulePolicy.colour(type,timer,valid));
            // Any route still goes through staff sign-in, grants and active-sale guard.
            v.setOnClickPendingIntent(compact?R.id.module_status:R.id.module_open,StaffShortcutsWidget.open(c,StaffModulePolicy.action(type),900+java.util.Arrays.asList(StaffModulePolicy.TYPES).indexOf(type)));
            v.setOnClickPendingIntent(R.id.widget_settings,WidgetSettingsActivity.open(c,id));
            m.updateAppWidget(id,v);
        }
    }
    @Override public void onUpdate(Context c,AppWidgetManager m,int[] ids){StaffCountdownWidget.render(c);WidgetDeviceJob.schedule(c);PendingResult result=goAsync();StaffWidgetSync.refresh(c,true,result::finish);}
    @Override public void onAppWidgetOptionsChanged(Context c,AppWidgetManager m,int id,android.os.Bundle options){render(c);}
    @Override public void onDeleted(Context c,int[] ids){for(int id:ids)WidgetPreferences.clear(c,id);}
    @Override public void onDisabled(Context c){if(!StaffCountdownWidget.enabled(c)){WidgetDeviceJob.cancel(c);StaffWidgetSync.clear(c);}}
}
