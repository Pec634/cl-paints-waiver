package com.clpaints.pos;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

/** Android controls scheduling and battery/network constraints. No service kept alive. */
public final class WidgetDeviceJob extends JobService {
    private static final int ID=47117;
    private JobParameters active;
    static void schedule(Context c){
        JobScheduler jobs=c.getSystemService(JobScheduler.class);
        if(jobs==null||!WidgetDeviceStore.enabled(c)||!StaffCountdownWidget.enabled(c))return;
        if(jobs.getPendingJob(ID)!=null)return;
        jobs.schedule(new JobInfo.Builder(ID,new ComponentName(c,WidgetDeviceJob.class))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPeriodic(15*60_000L)
            .setBackoffCriteria(15*60_000L,JobInfo.BACKOFF_POLICY_EXPONENTIAL).setPersisted(true).build());
    }
    static void cancel(Context c){JobScheduler jobs=c.getSystemService(JobScheduler.class);if(jobs!=null)jobs.cancel(ID);}
    @Override public boolean onStartJob(JobParameters p){
        if(!WidgetDeviceStore.enabled(this)||!StaffCountdownWidget.enabled(this)){cancel(this);return false;}
        active=p;
        StaffWidgetSync.refreshDevice(this,()->{if(active==p){active=null;jobFinished(p,false);}});
        return true;
    }
    @Override public boolean onStopJob(JobParameters p){if(active==p)active=null;return WidgetDeviceStore.enabled(this);}
}
