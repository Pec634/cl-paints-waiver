package com.clpaints.pos;
/** Safe fixed widget types and launcher status from anonymous cached data only. */
final class StaffModulePolicy {
    static final String[] TYPES={"readiness","rota","performance","upcoming","travel","alerts"};
    static final String[] LABELS={"Event readiness","Today's rota","Event performance","Upcoming bookings","Travel assistant","Staff alerts"};
    static String type(String value){for(String item:TYPES)if(item.equals(value))return item;return "readiness";}
    static String label(String value){return LABELS[java.util.Arrays.asList(TYPES).indexOf(type(value))];}
    static String compactLabel(String value){
        switch(type(value)){
            case "readiness":return "Checks";case "rota":return "Rota";case "performance":return "Sales";
            case "upcoming":return "Next";case "travel":return "Travel";default:return "Alerts";
        }
    }
    static String compactStatus(String value,StaffWidgetTimer timer,boolean valid,long elapsed){
        if(!valid)return "Sign in to POS";
        switch(type(value)){
            case "readiness":
                if(timer.checklistAttention)return "Needs review";
                if(timer.checklistsCompleted<0||timer.checklistsOutstanding<0)return "Open checks";
                return timer.checklistsCompleted+" done · "+timer.checklistsOutstanding+" left";
            case "upcoming":
                for(long start:timer.upcomingStarts){
                    if(start<=timer.now(elapsed))continue;
                    java.time.format.DateTimeFormatter fmt=java.time.format.DateTimeFormatter.ofPattern("d MMM HH:mm",java.util.Locale.UK).withZone(java.time.ZoneId.of("Europe/London"));
                    return fmt.format(java.time.Instant.ofEpochMilli(start))+"\nSee all";
                }
                return "No dates";
            case "rota":return "Open rota";
            case "performance":return "Managers only";
            case "travel":return "Open directions";
            default:return timer.checklistAttention?"Needs review":timer.checklistsOutstanding>=0?timer.checklistsOutstanding+" checks left":"Open alerts";
        }
    }
    static String action(String value){return "module_"+type(value);}
    static String status(String value, StaffWidgetTimer timer, boolean valid,long elapsed){
        if(!valid)return "Open POS to sign in / refresh";
        switch(type(value)){
            case "readiness": return timer.checklistAttention?"Checklist needs attention · "+timer.checklistsLabel():timer.detailsAvailable?timer.checklistsLabel()+" (tracked)":"No verified event checklist totals";
            case "upcoming": return upcoming(timer,elapsed);
            case "rota": return "Open your personal staff clock";
            case "performance": return "Management access required";
            case "travel": return "Check route & live ETA in Maps";
            case "alerts": return timer.checklistAttention?"Checklist needs attention":timer.detailsAvailable&&timer.checklistsOutstanding>=0
                ?timer.checklistsOutstanding+" outstanding checklists":"Open authorised staff alerts";
            default:return "Open staff workspace";
        }
    }
    static long[] safeUpcoming(long[] values,long server){
        if(values==null||values.length>3)return new long[0];
        java.util.ArrayList<Long> safe=new java.util.ArrayList<>();
        for(long value:values)if(value>server && value-server<=10L*365*24*60*60*1000)safe.add(value);
        return safe.stream().sorted().mapToLong(Long::longValue).toArray();
    }
    static String serializeStarts(long[] values){java.util.StringJoiner join=new java.util.StringJoiner(",");for(long v:values)join.add(Long.toString(v));return join.toString();}
    static long[] parseStarts(String raw){
        if(raw==null||raw.isEmpty()||raw.length()>64)return new long[0];
        String[] parts=raw.split(",");if(parts.length>3)return new long[0];
        long[] result=new long[parts.length];
        try{for(int i=0;i<parts.length;i++)result[i]=Long.parseLong(parts[i]);}catch(NumberFormatException e){return new long[0];}
        return result;
    }
    static String upcoming(StaffWidgetTimer timer,long elapsed){
        StringBuilder out=new StringBuilder();
        java.time.format.DateTimeFormatter fmt=java.time.format.DateTimeFormatter.ofPattern("EEE d MMM · HH:mm",java.util.Locale.UK).withZone(java.time.ZoneId.of("Europe/London"));
        for(long start:timer.upcomingStarts){
            long left=start-timer.now(elapsed);if(left<=0)continue;
            if(out.length()>0)out.append("\n");
            long hours=left/3600000L;
            out.append(fmt.format(java.time.Instant.ofEpochMilli(start))).append(" · ")
               .append(hours>=24?"in "+hours/24+"d":hours>0?"in "+hours+"h":"<1h");
        }
        return out.length()==0?"No verified upcoming dates":out.toString();
    }
    // Only countable checklist evidence, never general event safety clearance.
    static int colour(String value,StaffWidgetTimer timer,boolean valid){
        if(valid && ("readiness".equals(type(value))||"alerts".equals(type(value))) && timer.checklistAttention)return 0xffffa1ae;
        if(valid && "readiness".equals(type(value)) && timer.detailsAvailable && timer.checklistsOutstanding>=0){
            return timer.checklistsOutstanding==0?0xff83f5b4:0xffffd369;
        }
        return 0xffe7e0ff;
    }
}
