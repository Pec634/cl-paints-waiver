package com.clpaints.pos;

/** Pure timing logic based on a verified server clock and elapsed time. */
final class StaffWidgetTimer {
    static final long MINUTE = 60_000L;
    static final long SESSION_LIMIT = 30 * MINUTE;
    static final long REFRESH_INTERVAL = 10 * MINUTE;
    final String state, eventKind;
    final boolean detailsAvailable, checklistAttention;
    final long[] upcomingStarts;
    final int checklistsCompleted, checklistsOutstanding;
    final long server, expiry, start, finish, receivedElapsed, receivedWall;

    StaffWidgetTimer(String state, long server, long expiry, long start, long finish,
                     long receivedElapsed, long receivedWall) {
        this(state, server, expiry, start, finish, receivedElapsed, receivedWall, "event", false);
    }

    StaffWidgetTimer(String state, long server, long expiry, long start, long finish,
                     long receivedElapsed, long receivedWall, String eventKind, boolean detailsAvailable) {
        this(state, server, expiry, start, finish, receivedElapsed, receivedWall, eventKind, detailsAvailable, -1, -1);
    }

    StaffWidgetTimer(String state, long server, long expiry, long start, long finish,
                     long receivedElapsed, long receivedWall, String eventKind, boolean detailsAvailable,
                     int completed, int outstanding) {
        this(state,server,expiry,start,finish,receivedElapsed,receivedWall,eventKind,detailsAvailable,completed,outstanding,false,new long[0]);
    }

    StaffWidgetTimer(String state,long server,long expiry,long start,long finish,long receivedElapsed,long receivedWall,
                     String eventKind,boolean detailsAvailable,int completed,int outstanding,boolean attention,long[] upcoming) {
        this.checklistAttention=detailsAvailable&&attention;
        this.upcomingStarts=StaffModulePolicy.safeUpcoming(upcoming,server);
        boolean known = detailsAvailable && completed >= 0 && outstanding >= 0
            && completed <= 100000 && outstanding <= 100000 && completed + outstanding > 0;
        this.checklistsCompleted = known ? completed : -1;
        this.checklistsOutstanding = known ? outstanding : -1;
        this.eventKind = safeKind(eventKind); this.detailsAvailable = detailsAvailable;
        this.state = state; this.server = server; this.expiry = expiry; this.start = start; this.finish = finish;
        this.receivedElapsed = receivedElapsed; this.receivedWall = receivedWall;
    }

    String checklistsLabel() {
        if (checklistsCompleted < 0 || checklistsOutstanding < 0) return "Checklist status unavailable";
        return checklistsCompleted + " completed · " + checklistsOutstanding + " outstanding";
    }

    private static String safeKind(String value) {
        if ("private_booking".equals(value) || "public_booking".equals(value)
                || "public_event".equals(value) || "booking".equals(value)) return value;
        return "event";
    }

    String eventLabel() {
        switch (eventKind) {
            case "private_booking": return "Private booking";
            case "public_booking": return "Public booking";
            case "public_event": return "Public event";
            case "booking": return "Booking";
            default: return "Event";
        }
    }

    boolean valid(long elapsed, long wall) {
        long age = elapsed - receivedElapsed;
        return ("event".equals(state) || "none".equals(state) || "choose".equals(state) || "no_time".equals(state))
            && server > 0 && expiry > server && expiry - server <= SESSION_LIMIT
            && age >= 0 && age < expiry - server
            // Drop the snapshot after reboot or a large clock correction.
            && Math.abs((wall - receivedWall) - age) < 2 * MINUTE
            && (!"event".equals(state) || (start > 0 && (finish == 0 || finish > start)));
    }

    long now(long elapsed) { return server + elapsed - receivedElapsed; }
    long clockBase(long time) { return receivedElapsed + (time - server); }

    String phase(long elapsed) {
        if (!"event".equals(state)) return state;
        long now = now(elapsed);
        if (start > now) return "upcoming";
        if (finish == 0) return "started";
        if (finish <= now) return "over";
        return finish - now <= 15 * MINUTE ? "amber" : "green";
    }

    long nextUpdate(long elapsed) {
        long now = now(elapsed);
        long next = Math.min(expiry, now + REFRESH_INTERVAL);
        if ("event".equals(state)) {
            for (long time : new long[]{start, finish - 15 * MINUTE, finish}) {
                if (time > now) next = Math.min(next, time);
            }
        }
        return clockBase(next);
    }
}
