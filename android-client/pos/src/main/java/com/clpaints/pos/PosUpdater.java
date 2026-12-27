package com.clpaints.pos;

import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.webkit.CookieManager;
import android.widget.Toast;
import androidx.core.content.FileProvider;
import java.io.*;
import java.net.URL;
import java.security.MessageDigest;
import java.util.concurrent.Executors;
import java.util.concurrent.ExecutorService;
import java.util.function.BooleanSupplier;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** A foreground-only updater. It never launches an installer while the user
 * is working in the till or away from the authenticated dashboard. */
final class PosUpdater {
    private final MainActivity activity;
    private final BooleanSupplier safe;
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private boolean busy,closed;
    private long lastCheck,notifiedVersion;
    PosUpdater(MainActivity activity,BooleanSupplier safe){this.activity=activity;this.safe=safe;}
    private static final class Release {
        final long code,bytes;
        final String name,sha,cert;
        Release(JSONObject j)throws Exception{code=j.getLong("version_code");bytes=j.getLong("size");name=j.getString("version_name");sha=j.getString("sha256");cert=j.getString("certificate_sha256");}
    }
    private boolean ready(){return !closed && !activity.isFinishing() && safe.getAsBoolean();}
    private boolean stable(){return PosUpdatePolicy.PACKAGE.equals(activity.getPackageName()) && !BuildConfig.DEBUG;}
    private void message(String text){Toast.makeText(activity,text,Toast.LENGTH_LONG).show();}
    private int flags(){return Build.VERSION.SDK_INT>=28 ? PackageManager.GET_SIGNING_CERTIFICATES:PackageManager.GET_SIGNATURES;}
    private long code(PackageInfo p){return Build.VERSION.SDK_INT>=28?p.getLongVersionCode():p.versionCode;}
    private String signer(PackageInfo p)throws Exception{
        if(p==null)return null;
        Signature[] certs=Build.VERSION.SDK_INT>=28?(p.signingInfo==null?null:p.signingInfo.getApkContentsSigners()):p.signatures;
        if(certs==null||certs.length!=1)return null;
        return PosUpdatePolicy.hex(MessageDigest.getInstance("SHA-256").digest(certs[0].toByteArray()));
    }
    private HttpsURLConnection connect(String url,String accept)throws Exception{
        // Only callers' fixed URLs are permitted; never follow signed-in redirects.
        if(!url.startsWith(PosUpdatePolicy.ORIGIN))throw new IOException();
        String cookie=CookieManager.getInstance().getCookie(url);if(cookie==null||cookie.isEmpty())throw new IOException();
        HttpsURLConnection c=(HttpsURLConnection)new URL(url).openConnection();
        c.setInstanceFollowRedirects(false);c.setConnectTimeout(7000);c.setReadTimeout(15000);c.setUseCaches(false);
        c.setRequestProperty("Accept",accept);c.setRequestProperty("Cookie",cookie);c.setRequestProperty("Accept-Encoding","identity");
        return c;
    }
    private Release lookup()throws Exception{
        HttpsURLConnection c=connect(PosUpdatePolicy.ORIGIN+"manifest","application/json");
        try {
            if(c.getResponseCode()!=200 || c.getContentType()==null || !c.getContentType().startsWith("application/json"))throw new IOException();
            ByteArrayOutputStream out=new ByteArrayOutputStream();
            try(InputStream in=c.getInputStream()){byte[] buf=new byte[1024];int n;while((n=in.read(buf))!=-1){if(out.size()+n>4096)throw new IOException();out.write(buf,0,n);}}
            JSONObject j=new JSONObject(out.toString("UTF-8"));
            if(!j.optBoolean("available",true))return null;
            Release r=new Release(j);
            PackageInfo installed=activity.getPackageManager().getPackageInfo(activity.getPackageName(),flags());
            if(r.code<=code(installed))return null;
            if(!PosUpdatePolicy.valid(j.getString("package"),r.code,r.name,r.bytes,r.sha,r.cert,code(installed),signer(installed)))throw new IOException();
            return r;
        } finally{c.disconnect();}
    }
    void check(boolean manual){
        if(!stable()){if(manual)message("Preview app cannot receive signed production updates. Install the staff release first.");return;}
        if(!ready()){if(manual)message("Finish the sale or sign-in, then open Staff home or Dashboard to check for updates.");return;}
        if(busy){if(manual)message("Checking or downloading an update already.");return;}
        long now=android.os.SystemClock.elapsedRealtime();
        if(!manual&&lastCheck!=0&&now-lastCheck<3600000L)return;
        lastCheck=now;busy=true;
        worker.execute(()->{
            Release result=null;boolean error=false;
            try{result=lookup();}catch(Exception e){error=true;}
            final Release r=result;final boolean failed=error;
            activity.runOnUiThread(()->{busy=false;if(!ready())return;
                if(failed){if(manual)message("Update check unavailable or release signature does not match.");return;}
                if(r==null){if(manual)message("No signed update available.");return;}
                if(manual||notifiedVersion!=r.code){notifiedVersion=r.code;
                    new AlertDialog.Builder(activity).setTitle("CL Paints POS update available")
                        .setMessage("Version "+r.name+" is available. Finish any event work before updating. Download now?")
                        .setNegativeButton("Later",null).setPositiveButton("Download",(d,w)->download(r)).show();
                }
            });
        });
    }
    private void download(Release r){
        if(!ready()||busy)return;
        if(!activity.getPackageManager().canRequestPackageInstalls()){
            new AlertDialog.Builder(activity).setTitle("Allow app installation")
                .setMessage("Android may require you to allow CL Paints POS to install apps. You can choose in Android Settings, then return and check for updates again.")
                .setNegativeButton("Cancel",null).setPositiveButton("Open settings",(d,w)->{
                    if(ready())try{activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,Uri.parse("package:"+activity.getPackageName())));}catch(Exception e){message("Open Android's app installation settings manually.");}
                }).show();
            return;
        }
        busy=true;message("Downloading signed POS update…");
        worker.execute(()->{
            File apk=null;
            try{
                File dir=new File(activity.getCacheDir(),"pos-update");if(!dir.isDirectory()&&!dir.mkdirs())throw new IOException();
                File[] old=dir.listFiles();
                if(old!=null)for(File file:old)if(file.getName().startsWith("release-")&&file.getName().endsWith(".apk")
                    &&System.currentTimeMillis()-file.lastModified()>86400000L)file.delete();
                File tmp=File.createTempFile("release-", ".apk",dir);
                try{
                    HttpsURLConnection c=connect(PosUpdatePolicy.apkUrl(r.code),"application/vnd.android.package-archive");
                    MessageDigest hash=MessageDigest.getInstance("SHA-256");long total=0;long started=android.os.SystemClock.elapsedRealtime();
                    try{
                        if(c.getResponseCode()!=200||!"application/vnd.android.package-archive".equals(c.getContentType())||c.getContentLengthLong()!=r.bytes)throw new IOException();
                        try(InputStream in=c.getInputStream();OutputStream out=new FileOutputStream(tmp)){
                            byte[] buf=new byte[32768];int n;
                            while((n=in.read(buf))!=-1){total+=n;if(total>r.bytes||android.os.SystemClock.elapsedRealtime()-started>300000L)throw new IOException();hash.update(buf,0,n);out.write(buf,0,n);}
                        }
                    }finally{c.disconnect();}
                    if(total!=r.bytes||!r.sha.equals(PosUpdatePolicy.hex(hash.digest())))throw new IOException();
                    PackageManager pm=activity.getPackageManager();
                    PackageInfo candidate=pm.getPackageArchiveInfo(tmp.getAbsolutePath(),flags());
                    PackageInfo installed=pm.getPackageInfo(activity.getPackageName(),flags());
                    if(candidate==null||!activity.getPackageName().equals(candidate.packageName)||code(candidate)!=r.code||code(installed)>=r.code
                        ||!r.name.equals(candidate.versionName)||!r.cert.equals(signer(candidate))||!r.cert.equals(signer(installed)))throw new IOException();
                    apk=tmp;
                }finally{if(apk==null)tmp.delete();}
            }catch(Exception e){/* Fail closed; never pass unverified data to installer. */}
            final File verified=apk;
            activity.runOnUiThread(()->{busy=false;
                if(!ready()){if(verified!=null)verified.delete();return;}
                if(verified==null){message("Download could not be verified. Nothing installed.");return;}
                AlertDialog dialog=new AlertDialog.Builder(activity).setTitle("Verified update ready")
                    .setMessage("Android will ask you to confirm installation. CL Paints POS will close when updated.")
                    .setNegativeButton("Later",(d,w)->verified.delete())
                    .setPositiveButton("Install",(d,w)->{
                        if(!ready()||!activity.getPackageManager().canRequestPackageInstalls()){verified.delete();return;}
                        try{Uri uri=FileProvider.getUriForFile(activity,activity.getPackageName()+".updates",verified);
                            Intent install=new Intent(Intent.ACTION_VIEW).setDataAndType(uri,"application/vnd.android.package-archive").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                            activity.startActivity(install);
                        }catch(Exception e){verified.delete();message("Android could not open the installer.");}
                    }).create();
                dialog.setOnCancelListener(d->verified.delete());dialog.show();
            });
        });
    }
    void close(){closed=true;worker.shutdownNow();}
}
