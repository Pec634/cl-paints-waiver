package com.clpaints.pos;

import android.app.AlertDialog;
import android.content.Context;
import android.webkit.CookieManager;
import android.widget.Toast;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Native explicit opt-in; token never passed through page JS or URL. */
final class WidgetDeviceAuthorisation {
    static final String BASE="https://my.clpaints.com";
    static final String SUMMARY=BASE+"/widget-device/summary";
    static final String REVOKE=BASE+"/widget-device/revoke";
    private static final ExecutorService WORKER=Executors.newSingleThreadExecutor();

    static HttpsURLConnection connect(String url,String method,String token,String cookie,String csrf)throws Exception{
        HttpsURLConnection c=(HttpsURLConnection)new URL(url).openConnection();
        c.setInstanceFollowRedirects(false);c.setConnectTimeout(5000);c.setReadTimeout(5000);c.setUseCaches(false);
        c.setRequestMethod(method);c.setRequestProperty("Accept","application/json");c.setRequestProperty("Cache-Control","no-store");
        if(token!=null)c.setRequestProperty("Authorization","Bearer "+token);
        if(cookie!=null)c.setRequestProperty("Cookie",cookie);
        if(csrf!=null)c.setRequestProperty("X-Widget-CSRF",csrf);
        if("POST".equals(method)){c.setDoOutput(true);c.setRequestProperty("Content-Type","application/json");
            try(java.io.OutputStream out=c.getOutputStream()){out.write(new byte[]{'{','}'});}}
        return c;
    }
    private static JSONObject body(HttpsURLConnection c)throws Exception{
        if(c.getResponseCode()!=200||c.getContentType()==null||!c.getContentType().startsWith("application/json"))throw new IllegalStateException();
        try(InputStream in=c.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buf=new byte[1024];int n;while((n=in.read(buf))!=-1){if(out.size()+n>4096)throw new IllegalStateException();out.write(buf,0,n);}
            return new JSONObject(out.toString("UTF-8"));
        }
    }
    static void enable(MainActivity activity,java.util.function.BooleanSupplier safe){
        if(!safe.getAsBoolean()){Toast.makeText(activity,"Sign in and open Staff home or Dashboard first.",Toast.LENGTH_LONG).show();return;}
        new AlertDialog.Builder(activity).setTitle("Authorise background widgets?")
            .setMessage("This personal device may refresh anonymous event times and checklist totals for 30 days, even after signing out of the portal. Private details and actions always require sign-in. Do not enable on a shared device. You can disable or revoke it at any time.")
            .setNegativeButton("Cancel",null).setPositiveButton("Authorise",(d,w)->{
                if(!safe.getAsBoolean())return;
                final String cookie=CookieManager.getInstance().getCookie(BASE+"/admin/pos/widget-device/prepare");
                final String old=WidgetDeviceStore.token(activity);
                WORKER.execute(()->{
                    String token=null;long expiry=0;
                    HttpsURLConnection c=null;
                    try{
                        if(cookie==null||cookie.isEmpty())throw new IllegalStateException();
                        c=connect(BASE+"/admin/pos/widget-device/prepare","GET",null,cookie,null);
                        String csrf=body(c).getString("csrf");c.disconnect();
                        c=connect(BASE+"/admin/pos/widget-device/authorise","POST",old,cookie,csrf);
                        JSONObject result=body(c);token=result.getString("token");expiry=result.getLong("expires_ms");
                    }catch(Exception ignored){}finally{if(c!=null)c.disconnect();}
                    final String received=token;final long end=expiry;
                    activity.runOnUiThread(()->{
                        if(received==null){Toast.makeText(activity,"Device authorisation unavailable. Sign in and try again.",Toast.LENGTH_LONG).show();return;}
                        if(!safe.getAsBoolean()||!java.util.Objects.equals(cookie,CookieManager.getInstance().getCookie(BASE+"/admin/pos/widget-device/prepare"))||!WidgetDeviceStore.save(activity,received,end)){revoke(received);return;}
                        StaffWidgetSync.clear(activity);WidgetDeviceJob.schedule(activity);
                        StaffWidgetSync.refreshDevice(activity,null);
                        Toast.makeText(activity,"Background widgets authorised.",Toast.LENGTH_LONG).show();
                    });
                });
            }).show();
    }
    static void revoke(String token){
        if(token==null)return;
        WORKER.execute(()->{HttpsURLConnection c=null;try{c=connect(REVOKE,"POST",token,null,null);c.getResponseCode();}catch(Exception ignored){}finally{if(c!=null)c.disconnect();}});
    }
    static void disable(Context c){
        String token=WidgetDeviceStore.token(c);
        WidgetDeviceStore.clear(c);WidgetDeviceJob.cancel(c);StaffWidgetSync.clear(c);
        revoke(token);
    }
    /** If an authenticated account changes, server revokes the old device.
     * A normal expired/signed-out cookie does not revoke it. */
    static int checkIdentity(String token,String cookie)throws Exception{
        if(cookie==null||cookie.isEmpty())return 401;
        HttpsURLConnection c=connect(BASE+"/admin/pos/widget-device/identity","GET",token,cookie,null);
        try{return c.getResponseCode();}finally{c.disconnect();}
    }
}
