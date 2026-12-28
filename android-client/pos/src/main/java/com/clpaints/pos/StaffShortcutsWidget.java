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

    @Override public void onUpdate(Context context, AppWidgetManager manager,int[] ids){
        int[] slots={R.id.widget_shortcut_0,R.id.widget_shortcut_1,R.id.widget_shortcut_2,R.id.widget_shortcut_3};
        for(int id:ids){
            java.util.List<String> order=WidgetPreferences.order(context,id);
            boolean grid=WidgetLayout.grid(WidgetPreferences.width(context,manager,id),WidgetPreferences.height(context,manager,id),order.size());
            RemoteViews views=new RemoteViews(context.getPackageName(),grid?R.layout.staff_shortcuts_grid:R.layout.staff_shortcuts_widget);
            views.setOnClickPendingIntent(R.id.widget_settings,WidgetSettingsActivity.open(context,id));
            for(int n=0;n<slots.length;n++){
                if(n>=order.size()){views.setViewVisibility(slots[n],android.view.View.GONE);continue;}
                String route=order.get(n);int k=java.util.Arrays.asList(WidgetPreferences.ROUTES).indexOf(route);
                views.setViewVisibility(slots[n],android.view.View.VISIBLE);
                views.setTextViewText(slots[n],grid?WidgetPreferences.LABELS[k]:WidgetPreferences.SHORT[k]);
                views.setOnClickPendingIntent(slots[n],open(context,route,820+k));
            }
            manager.updateAppWidget(id,views);
        }
    }
    @Override public void onAppWidgetOptionsChanged(Context c,AppWidgetManager m,int id,android.os.Bundle options){onUpdate(c,m,new int[]{id});}
    @Override public void onDeleted(Context c,int[] ids){for(int id:ids)WidgetPreferences.clear(c,id);}
}
