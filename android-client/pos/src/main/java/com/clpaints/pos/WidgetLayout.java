package com.clpaints.pos;
import java.util.ArrayList;
import java.util.List;
import java.util.Arrays;
/** Fixed allow-list, no arbitrary deep links or user data. */
final class WidgetLayout {
    static List<String> order(String raw) {
        List<String> result=new ArrayList<>();
        List<String> allowed=Arrays.asList("till","waiver","event_day","staff_home","checklists","incident");
        if(raw!=null)for(String item:raw.split(","))if(result.size()<4&&allowed.contains(item)&&!result.contains(item))result.add(item);
        if(result.isEmpty())result.add("till");
        return result;
    }
    static boolean compactModule(int width,int height){return width<225 || height<175;}
    static int displayHeight(int min,int max,boolean portrait){return portrait?Math.max(min,max):min;}
    static int displayWidth(int min,int max,boolean portrait){return portrait?min:Math.max(min,max);}
    static boolean expanded(int height){return height>=210;}
    static boolean checklistFits(int height,boolean date,boolean sync) {
        return height >= 126+(date?19:0)+(sync?16:0)+25;
    }
    static boolean directionsFit(int height,boolean date,boolean sync,boolean checks) {
        return height >= 126+(date?19:0)+(sync?16:0)+(checks?25:0)+51;
    }
    static boolean grid(int width,int height,int count){return count>2 && height>=170 && width<470;}
}
