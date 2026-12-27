package com.clpaints.pos;
import android.app.Activity;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.widget.*;
import java.util.ArrayList;
import java.util.List;

public final class WidgetSettingsActivity extends Activity {
    private int id;
    private boolean countdown,module;
    private String moduleType="readiness";
    private LinearLayout body;
    private final List<String> order=new ArrayList<>();
    private final List<CheckBox> fields=new ArrayList<>();
    static PendingIntent open(Context c,int id) {
        Intent i=new Intent(c,WidgetSettingsActivity.class).putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID,id);
        return PendingIntent.getActivity(c,id,i,PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        id=getIntent().getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID,AppWidgetManager.INVALID_APPWIDGET_ID);
        AppWidgetManager manager=AppWidgetManager.getInstance(this);
        android.appwidget.AppWidgetProviderInfo info=manager.getAppWidgetInfo(id);
        if(info==null){finish();return;}
        countdown=info.provider.equals(new ComponentName(this,StaffCountdownWidget.class));
        module=info.provider.equals(new ComponentName(this,StaffModuleWidget.class));
        moduleType=StaffModuleWidget.type(this,id);
        if(!countdown&&!module&&!info.provider.equals(new ComponentName(this,StaffShortcutsWidget.class))){finish();return;}
        ScrollView scroll=new ScrollView(this);body=new LinearLayout(this);body.setOrientation(LinearLayout.VERTICAL);
        int pad=(int)(16*getResources().getDisplayMetrics().density);body.setPadding(pad,pad,pad,pad);
        scroll.addView(body);setContentView(scroll);
        order.addAll(WidgetPreferences.order(this,id));draw();
    }
    private void draw(){
        body.removeAllViews();fields.clear();
        TextView heading=new TextView(this);heading.setText(module?"Staff module settings":countdown?"Countdown widget settings":"Staff shortcuts settings");
        heading.setTextSize(23);body.addView(heading);
        TextView tip=new TextView(this);tip.setText(module?"Choose one module for this widget. Add another instance for more modules. Private details require sign-in.":countdown?"Choose information for this widget. Resize on your home screen to show more. Essential timer and sign-in status stay visible. On a compact widget, tap the timer for event details when directions are enabled.":"Choose shortcuts and use the arrows to change their order. Changes apply only to this widget.");
        body.addView(tip);
        if(module){
            RadioGroup group=new RadioGroup(this);
            for(int n=0;n<StaffModulePolicy.TYPES.length;n++){RadioButton b=new RadioButton(this);b.setId(n+1);b.setText(StaffModulePolicy.LABELS[n]);group.addView(b);if(StaffModulePolicy.TYPES[n].equals(moduleType))group.check(n+1);}
            group.setOnCheckedChangeListener((g,checked)->{if(checked>0&&checked<=StaffModulePolicy.TYPES.length)moduleType=StaffModulePolicy.TYPES[checked-1];});body.addView(group);
        }else if(countdown){
            for(int n=0;n<WidgetPreferences.FIELDS.length;n++){
                CheckBox box=new CheckBox(this);box.setText(WidgetPreferences.FIELD_LABELS[n]);box.setChecked(WidgetPreferences.show(this,id,WidgetPreferences.FIELDS[n]));body.addView(box);fields.add(box);
            }
        }else{
            for(String route:new ArrayList<>(order)){
                int n=java.util.Arrays.asList(WidgetPreferences.ROUTES).indexOf(route);
                LinearLayout row=new LinearLayout(this);row.setOrientation(LinearLayout.HORIZONTAL);
                CheckBox box=new CheckBox(this);box.setChecked(true);box.setText(WidgetPreferences.LABELS[n]);
                row.addView(box,new LinearLayout.LayoutParams(0,-2,1));
                box.setOnCheckedChangeListener((b,on)->{if(!on&&order.size()>1){order.remove(route);draw();}else if(!on)box.setChecked(true);});
                Button up=new Button(this);up.setText("↑");up.setContentDescription("Move "+ WidgetPreferences.LABELS[n]+" up");
                up.setOnClickListener(v->{int pos=order.indexOf(route);if(pos>0){java.util.Collections.swap(order,pos,pos-1);draw();}});row.addView(up);
                Button down=new Button(this);down.setText("↓");down.setContentDescription("Move "+ WidgetPreferences.LABELS[n]+" down");
                down.setOnClickListener(v->{int pos=order.indexOf(route);if(pos+1<order.size()){java.util.Collections.swap(order,pos,pos+1);draw();}});row.addView(down);body.addView(row);
            }
            for(int n=0;n<WidgetPreferences.ROUTES.length;n++){final String route=WidgetPreferences.ROUTES[n];if(order.contains(route))continue;CheckBox box=new CheckBox(this);box.setText(WidgetPreferences.LABELS[n]);body.addView(box);box.setOnCheckedChangeListener((b,on)->{if(on){if(order.size()<4){order.add(route);draw();}else{box.setChecked(false);Toast.makeText(this,"Choose up to four shortcuts.",Toast.LENGTH_SHORT).show();}}});}
        }
        Button save=new Button(this);save.setText("Save widget");body.addView(save);save.setOnClickListener(v->{
            if(module){WidgetPreferences.prefs(this).edit().putString(id+":module",moduleType).apply();StaffCountdownWidget.render(this);}
            else if(countdown){android.content.SharedPreferences.Editor e=WidgetPreferences.prefs(this).edit();for(int n=0;n<fields.size();n++)e.putBoolean(id+":"+WidgetPreferences.FIELDS[n],fields.get(n).isChecked());e.apply();StaffCountdownWidget.render(this);}
            else {WidgetPreferences.prefs(this).edit().putString(id+":order",String.join(",",order)).apply();new StaffShortcutsWidget().onUpdate(this,AppWidgetManager.getInstance(this),new int[]{id});}
            finish();
        });
        Button cancel=new Button(this);cancel.setText("Cancel");body.addView(cancel);cancel.setOnClickListener(v->finish());
    }
}
