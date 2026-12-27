package com.clpaints.pos;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.widget.RemoteViews;

/** Shortcut labels only; permission checks and data remain inside the portal. */
public final class StaffShortcutsWidget extends AppWidgetProvider {
    static PendingIntent open(Context context, String destination, int requestCode) {
        Intent intent = new Intent(context, MainActivity.class)
            .setAction("com.clpaints.pos.OPEN_STAFF_WIDGET")
            .putExtra(StaffWidgetPolicy.EXTRA, destination)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(context, requestCode, intent,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    @Override public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.staff_shortcuts_widget);
        views.setOnClickPendingIntent(R.id.widget_till, open(context, "till", 801));
        views.setOnClickPendingIntent(R.id.widget_waiver, open(context, "waiver", 802));
        views.setOnClickPendingIntent(R.id.widget_event_day, open(context, "event_day", 803));
        views.setOnClickPendingIntent(R.id.widget_staff_home, open(context, "staff_home", 804));
        manager.updateAppWidget(ids, views);
    }
}
