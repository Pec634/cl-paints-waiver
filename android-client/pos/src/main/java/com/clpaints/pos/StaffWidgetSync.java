package com.clpaints.pos;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.webkit.CookieManager;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;
import java.util.concurrent.ExecutorService;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Fetch only the fixed anonymous timing endpoint with the existing WebView
 * session. Never persist a cookie, password, PIN, identity or portal response. */
final class StaffWidgetSync {
    private static final String PREFS = "staff_widget_anonymous_timer";
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final WidgetRefreshFence FENCE=new WidgetRefreshFence();
    private static long lastAttempt;

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static long[] starts(org.json.JSONArray array){
        if(array==null||array.length()>3)return new long[0];
        long[] result=new long[array.length()];for(int i=0;i<result.length;i++)result[i]=array.optLong(i,0);
        return result;
    }

    static StaffWidgetTimer read(Context context) {
        SharedPreferences p = prefs(context);
        if (!p.contains("server")) return null;
        return new StaffWidgetTimer(p.getString("state", ""), p.getLong("server", 0), p.getLong("expiry", 0),
            p.getLong("start", 0), p.getLong("finish", 0), p.getLong("elapsed", 0), p.getLong("wall", 0),
            p.getString("event_kind", "event"), p.getBoolean("details_available", false),
            p.getInt("checklists_completed", -1), p.getInt("checklists_outstanding", -1), p.getBoolean("checklist_attention",false), StaffModulePolicy.parseStarts(p.getString("upcoming_starts","")));
    }

    static void discardExpired(Context context) {
        synchronized (StaffWidgetSync.class) {
            StaffWidgetTimer timer = read(context);
            if (timer != null && !timer.valid(SystemClock.elapsedRealtime(), System.currentTimeMillis())) {
                boolean blocked = prefs(context).getBoolean("session_blocked", false);
                prefs(context).edit().clear().putBoolean("session_blocked", blocked).putBoolean("identity_pending",prefs(context).getBoolean("identity_pending",false)).apply();
            }
        }
    }

    private static void write(Context context, StaffWidgetTimer timer) {
        prefs(context).edit().clear().putBoolean("identity_pending",prefs(context).getBoolean("identity_pending",false)).putString("state", timer.state).putLong("server", timer.server)
            .putLong("expiry", timer.expiry).putLong("start", timer.start).putLong("finish", timer.finish)
            .putLong("elapsed", timer.receivedElapsed).putLong("wall", timer.receivedWall)
            .putString("event_kind", timer.eventKind).putBoolean("details_available", timer.detailsAvailable)
            .putInt("checklists_completed", timer.checklistsCompleted)
            .putInt("checklists_outstanding", timer.checklistsOutstanding)
            .putBoolean("checklist_attention",timer.checklistAttention).putString("upcoming_starts",StaffModulePolicy.serializeStarts(timer.upcomingStarts)).apply();
    }

    /** Invoked before sign-out/login navigation and on the removal of the
     * final timer widget. The generation invalidates in-flight responses. */
    static void clear(Context context) {
        reset(context, prefs(context).getBoolean("session_blocked", false));
    }

    static void suspendSession(Context context) {
        reset(context,true);
        if(WidgetDeviceStore.enabled(context)){prefs(context).edit().putBoolean("identity_pending",true).apply();WidgetDeviceJob.schedule(context);refreshDevice(context,null);}
    }

    private static void reset(Context context, boolean blocked) {
        synchronized (StaffWidgetSync.class) {
            FENCE.invalidate();
            lastAttempt = 0;
            prefs(context).edit().clear().putBoolean("session_blocked", blocked).apply();
        }
        StaffCountdownWidget.render(context);
    }

    static void portalNavigationCompleted(Context context) {
        synchronized (StaffWidgetSync.class) {
            // Invalidate any older in-flight device response on a newly loaded
            // authenticated page, especially after a sign-in transition.
            if(WidgetDeviceStore.enabled(context)){
                FENCE.invalidate();lastAttempt=0;
                if(prefs(context).getBoolean("identity_pending",false))
                    prefs(context).edit().clear().apply();
            }
            prefs(context).edit().remove("session_blocked").remove("identity_pending").apply();
        }
        StaffCountdownWidget.render(context);
        WidgetDeviceJob.schedule(context);
        refresh(context, true, null);
    }

    static void refresh(Context raw,boolean force,Runnable finished){refresh(raw,force,false,finished);}
    static void refreshDevice(Context raw,Runnable finished){refresh(raw,true,true,finished);}
    private static void refresh(Context raw, boolean force, boolean deviceOnly,Runnable finished) {
        Context context = raw.getApplicationContext();
        final long requestedGeneration;
        synchronized (StaffWidgetSync.class) {
            // Only dispatch bookkeeping under the cache monitor. In particular
            // do not call the completion callback, CookieManager or HTTPS here.
            if (!StaffCountdownWidget.enabled(context) || (prefs(context).getBoolean("session_blocked", false) && !WidgetDeviceStore.enabled(context))
                || (deviceOnly&&!WidgetDeviceStore.enabled(context))
                || (!force && lastAttempt > 0 && SystemClock.elapsedRealtime() - lastAttempt < 20_000)) {
                requestedGeneration=-1;
            }else{
                requestedGeneration=FENCE.begin();
                if(requestedGeneration>=0)lastAttempt=SystemClock.elapsedRealtime();
            }
        }
        if(requestedGeneration<0){if(finished!=null)finished.run();return;}
        WORKER.execute(() -> {
            StaffWidgetTimer candidate = null;
            boolean invalidSession = false, invalidDevice=false;
            HttpsURLConnection connection = null;
            try {
                // The worker never takes the cache monitor for network I/O.
                // Recheck the generation before each request; completion below
                // fences results against sign-out, disable and account switches.
                if(!FENCE.current(requestedGeneration))return;
                boolean hadDevice=WidgetDeviceStore.enabled(context);
                String device=WidgetDeviceStore.token(context);
                String cookie=deviceOnly?null:CookieManager.getInstance().getCookie(StaffWidgetPolicy.SUMMARY);
                if(hadDevice&&device==null){invalidSession=true;invalidDevice=true;}
                if(device!=null&&!deviceOnly){
                    if(!FENCE.current(requestedGeneration))return;
                    int identity=WidgetDeviceAuthorisation.checkIdentity(device,cookie);
                    if(!FENCE.current(requestedGeneration))return;
                    if(identity==403||identity==409){invalidSession=true;invalidDevice=true;WidgetDeviceAuthorisation.revoke(device);}
                    else if(identity!=200&&identity!=401)throw new java.io.IOException();
                }
                if(!FENCE.current(requestedGeneration))return;
                if(!invalidSession){
                    if(device!=null){
                        // Device sync never attaches a portal session cookie.
                        connection=WidgetDeviceAuthorisation.connect(WidgetDeviceAuthorisation.SUMMARY,"GET",device,null,null);
                    }else if(cookie==null||cookie.isEmpty()){
                        invalidSession=true;
                    }else{
                        connection=WidgetDeviceAuthorisation.connect(StaffWidgetPolicy.SUMMARY,"GET",null,cookie,null);
                    }
                }
                if(connection!=null){
                    int status = connection.getResponseCode();
                    if (status == 401 || status == 403 || (status >= 300 && status < 400)) {
                        invalidSession = true; invalidDevice=device!=null;
                    } else if (status == 200 && connection.getContentType() != null
                        && connection.getContentType().startsWith("application/json")) {
                        long deadline = SystemClock.elapsedRealtime() + 4000;
                        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                        try (InputStream stream = connection.getInputStream()) {
                            byte[] buffer = new byte[1024];
                            int count;
                            while ((count = stream.read(buffer)) != -1) {
                                if (bytes.size() + count > 4096 || SystemClock.elapsedRealtime() > deadline)
                                    throw new IllegalStateException("Invalid timing response");
                                bytes.write(buffer, 0, count);
                            }
                        }
                        JSONObject body = new JSONObject(new String(bytes.toByteArray(), StandardCharsets.UTF_8));
                        long elapsed = SystemClock.elapsedRealtime(), wall = System.currentTimeMillis();
                        StaffWidgetTimer parsed = new StaffWidgetTimer(body.getString("state"), body.getLong("server_ms"),
                            body.getLong("valid_until_ms"), body.getLong("start_ms"), body.getLong("finish_ms"), elapsed, wall,
                            body.optString("event_kind", "event"), body.optBoolean("details_available", false),
                            body.optInt("checklists_completed", -1), body.optInt("checklists_outstanding", -1), body.optBoolean("checklist_attention",false), starts(body.optJSONArray("upcoming_starts")));
                        if (parsed.valid(elapsed, wall)) candidate = parsed;
                    }
                }
            } catch (Exception ignored) {
                // Network/server failures retain only unexpired anonymous timing
                // and its last verified sync time. No credentials in logs.
            } finally {
                if (connection != null) connection.disconnect();
                final boolean signedOut = invalidSession;
                final boolean revokeDevice=invalidDevice;
                final StaffWidgetTimer verified = candidate;
                MAIN.post(() -> {
                    try {
                        synchronized (StaffWidgetSync.class) {
                            if(!FENCE.finish(requestedGeneration))return;
                            if(revokeDevice){WidgetDeviceStore.clear(context);WidgetDeviceJob.cancel(context);}
                            if (signedOut) prefs(context).edit().clear().putBoolean("session_blocked", true).apply();
                            else if (verified != null && StaffCountdownWidget.enabled(context)) write(context, verified);
                        }
                        StaffCountdownWidget.render(context);
                    } finally {
                        if (finished != null) finished.run();
                    }
                });
            }
        });
    }
}
