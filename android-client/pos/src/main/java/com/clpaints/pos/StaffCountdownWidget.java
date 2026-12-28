package com.clpaints.pos;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.SystemClock;
import android.view.View;
import android.widget.RemoteViews;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.Locale;

/** No personal or payment details are ever written to launcher RemoteViews. */
public final class StaffCountdownWidget extends AppWidgetProvider {
    private static final String REFRESH = "com.clpaints.pos.REFRESH_WIDGET";
    private static final String BOUNDARY = "com.clpaints.pos.WIDGET_BOUNDARY";
    private static final ZoneId UK = ZoneId.of("Europe/London");
    private static final DateTimeFormatter HM = DateTimeFormatter.ofPattern("HH:mm", Locale.UK).withZone(UK);
    private static final DateTimeFormatter DAY = DateTimeFormatter.ofPattern("EEE d MMM", Locale.UK).withZone(UK);

    static boolean enabled(Context context) {
        return AppWidgetManager.getInstance(context).getAppWidgetIds(
            new ComponentName(context, StaffCountdownWidget.class)).length > 0 || StaffModuleWidget.enabled(context);
    }

    private static PendingIntent trigger(Context context, String action, int code) {
        return PendingIntent.getBroadcast(context, code, new Intent(context, StaffCountdownWidget.class).setAction(action),
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    @Override public void onReceive(Context context, Intent intent) {
        super.onReceive(context, intent);
        String action = intent.getAction();
        if (REFRESH.equals(action) || BOUNDARY.equals(action) || AppWidgetManager.ACTION_APPWIDGET_UPDATE.equals(action)) {
            if (!AppWidgetManager.ACTION_APPWIDGET_UPDATE.equals(action)) render(context);
            if(WidgetDeviceStore.enabled(context)){
                WidgetDeviceJob.schedule(context);
                if(BOUNDARY.equals(action))return; // local clock boundaries; Android schedules network work.
            }
            PendingResult result = goAsync();
            StaffWidgetSync.refresh(context, true, result::finish);
        }
    }

    @Override public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        render(context);
    }

    @Override public void onAppWidgetOptionsChanged(Context context,AppWidgetManager manager,int id,android.os.Bundle options){render(context);}
    @Override public void onDeleted(Context context,int[] ids){for(int id:ids)WidgetPreferences.clear(context,id);}

    @Override public void onDisabled(Context context) {
        if(!enabled(context)){WidgetDeviceJob.cancel(context);StaffWidgetSync.clear(context);}
    }

    static void cancelAlarm(Context context) {
        AlarmManager alarms = context.getSystemService(AlarmManager.class);
        if (alarms != null) alarms.cancel(trigger(context, BOUNDARY, 806));
    }

    static void render(Context context) {
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        int[] ids = manager.getAppWidgetIds(new ComponentName(context, StaffCountdownWidget.class));
        StaffModuleWidget.render(context);
        if (ids.length == 0) {
            if (!StaffModuleWidget.enabled(context)) { cancelAlarm(context); return; }
            StaffWidgetTimer snapshot=StaffWidgetSync.read(context);
            long elapsed=SystemClock.elapsedRealtime();
            if(snapshot==null||!snapshot.valid(elapsed,System.currentTimeMillis())){
                StaffWidgetSync.discardExpired(context);cancelAlarm(context);return;
            }
            AlarmManager alarms=context.getSystemService(AlarmManager.class);
            if(alarms!=null)alarms.set(AlarmManager.ELAPSED_REALTIME,Math.max(elapsed+1000,snapshot.nextUpdate(elapsed)),trigger(context,BOUNDARY,806));
            return;
        }
        for (int id : ids) {
        int height=WidgetPreferences.height(context,manager,id);
        boolean expanded=WidgetLayout.expanded(height);
        boolean showDate=WidgetPreferences.show(context,id,"date"), showSync=WidgetPreferences.show(context,id,"sync");
        boolean showChecks=WidgetPreferences.show(context,id,"checklists") && WidgetLayout.checklistFits(height,showDate,showSync);
        boolean showDirections=WidgetPreferences.show(context,id,"directions");
        boolean compactDirections=showDirections&&!WidgetLayout.directionsFit(height,showDate,showSync,showChecks);
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.staff_countdown_widget);
        views.setOnClickPendingIntent(R.id.widget_settings, WidgetSettingsActivity.open(context,id));
        views.setViewVisibility(R.id.widget_refresh, WidgetPreferences.show(context,id,"refresh") ? View.VISIBLE : View.GONE);
        views.setTextViewTextSize(R.id.widget_clock, android.util.TypedValue.COMPLEX_UNIT_SP, expanded ? 36 : 28);
        views.setOnClickPendingIntent(R.id.widget_countdown_root, StaffShortcutsWidget.open(context, "till", 805));
        views.setOnClickPendingIntent(R.id.widget_refresh, trigger(context, REFRESH, 807));
        views.setOnClickPendingIntent(R.id.widget_directions, StaffShortcutsWidget.open(context, "event_details", 808));
        views.setViewVisibility(R.id.widget_directions, View.GONE);
        views.setViewVisibility(R.id.widget_directions_compact, View.GONE);
        views.setTextViewText(R.id.widget_directions_compact, WidgetPreferences.width(context,manager,id)>=300?"Event & directions":"Directions");
        views.setOnClickPendingIntent(R.id.widget_directions_compact, StaffShortcutsWidget.open(context,"event_details",808));
        views.setViewVisibility(R.id.widget_checklists, View.GONE);
        long elapsed = SystemClock.elapsedRealtime();
        StaffWidgetTimer snapshot = StaffWidgetSync.read(context);
        views.setViewVisibility(R.id.widget_clock, View.GONE);
        views.setTextColor(R.id.widget_status, 0xffe7e0ff);
        if (snapshot == null || !snapshot.valid(elapsed, System.currentTimeMillis())) {
            // Nothing private remains on screen once the snapshot expires.
            StaffWidgetSync.discardExpired(context);
            views.setTextViewText(R.id.widget_status, "Open POS to sign in");
            views.setTextViewText(R.id.widget_event_time, "Tap to open the till");
            views.setTextViewText(R.id.widget_updated, WidgetDeviceStore.enabled(context)?"Waiting for widget sync":"Refresh when ready");
            if(showDirections&&WidgetDeviceStore.enabled(context))
                views.setViewVisibility(R.id.widget_directions_compact,View.VISIBLE);
            cancelAlarm(context);
        } else {
            String phase = snapshot.phase(elapsed);
            String status, detail = "", updated = (elapsed-snapshot.receivedElapsed>20*60_000L?"Stale · ":"Last sync ") + HM.format(Instant.ofEpochMilli(snapshot.server)) + " UK";
            long target = 0; boolean countdown = true; int color = 0xffe7e0ff;
            switch (phase) {
                case "upcoming":
                    status = "Starts in";
                    target = snapshot.start;
                    detail = dayLabel(snapshot, elapsed) + " · Starts " + HM.format(Instant.ofEpochMilli(target)) + " UK";
                    break;
                case "green":
                case "amber":
                    status = "Time left";
                    target = snapshot.finish;
                    color = "amber".equals(phase) ? 0xffffd369 : 0xff83f5b4;
                    detail = "Scheduled finish " + HM.format(Instant.ofEpochMilli(target)) + " UK";
                    break;
                case "over":
                    status = "Over time"; color = 0xffffa1ae;
                    target = snapshot.finish; countdown = false;
                    detail = "Scheduled finish " + HM.format(Instant.ofEpochMilli(target)) + " UK";
                    break;
                case "started":
                    status = "Event started"; detail = "Finish time not set";
                    break;
                case "choose":
                    status = "Multiple events"; detail = "Choose an event in the till";
                    break;
                case "no_time":
                    status = "Start time not set"; detail = "Open the till for event details";
                    break;
                default:
                    status = "No upcoming event"; detail = "Open the till for your schedule";
            }
            if ("event".equals(snapshot.state) || "no_time".equals(snapshot.state)) {
                if(WidgetPreferences.show(context,id,"event_kind"))status = snapshot.eventLabel() + " · " + status;
                if (snapshot.detailsAvailable) {
                    // Dedicated header directions action remains visible even if
                    // launcher under-reports its height; no invisible tap target.
                    views.setViewVisibility(R.id.widget_directions, showDirections&&!compactDirections ? View.VISIBLE : View.GONE);
                    views.setViewVisibility(R.id.widget_directions_compact, showDirections&&compactDirections ? View.VISIBLE : View.GONE);
                    views.setViewVisibility(R.id.widget_checklists, showChecks ? View.VISIBLE : View.GONE);
                    views.setTextViewText(R.id.widget_checklists, snapshot.checklistsLabel());
                    if (showDirections && compactDirections) {
                        // In a small placement the timer itself opens the authorized details.
                        views.setOnClickPendingIntent(R.id.widget_countdown_root, StaffShortcutsWidget.open(context,"event_details",808));
                    }
                }
            }
            views.setTextViewText(R.id.widget_status, status);
            views.setTextColor(R.id.widget_status, color);
            views.setTextViewText(R.id.widget_event_time, detail);
            views.setTextViewText(R.id.widget_updated, updated);
            if (target > 0) {
                views.setViewVisibility(R.id.widget_clock, View.VISIBLE);
                views.setTextColor(R.id.widget_clock, color == 0xffe7e0ff ? 0xffffffff : color);
                views.setChronometer(R.id.widget_clock, snapshot.clockBase(target), null, true);
                views.setChronometerCountDown(R.id.widget_clock, countdown);
            }
            // No exact-alarm permission. The OS can defer updates; the native
            // chronometer ticks from its last verified server time while visible.
            AlarmManager alarms = context.getSystemService(AlarmManager.class);
            if (alarms != null) alarms.set(AlarmManager.ELAPSED_REALTIME,
                Math.max(elapsed + 1000, snapshot.nextUpdate(elapsed)), trigger(context, BOUNDARY, 806));
        }
        if(snapshot!=null && snapshot.valid(elapsed,System.currentTimeMillis())){
            views.setViewVisibility(R.id.widget_event_time, showDate || !"event".equals(snapshot.state) ? View.VISIBLE : View.GONE);
            views.setViewVisibility(R.id.widget_updated, showSync || elapsed-snapshot.receivedElapsed>20*60_000L ? View.VISIBLE : View.GONE);
        }
        manager.updateAppWidget(id, views);
        }
    }

    private static String dayLabel(StaffWidgetTimer snapshot, long elapsed) {
        Instant start = Instant.ofEpochMilli(snapshot.start);
        Instant now = Instant.ofEpochMilli(snapshot.now(elapsed));
        return start.atZone(UK).toLocalDate().equals(now.atZone(UK).toLocalDate()) ? "Today" : DAY.format(start);
    }
}
