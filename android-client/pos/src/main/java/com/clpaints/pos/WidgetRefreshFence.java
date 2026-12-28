package com.clpaints.pos;

/** Generation-only guard. No storage, network or UI callbacks under its lock. */
final class WidgetRefreshFence {
    private volatile long generation=0;
    private long active=-1;

    synchronized void invalidate(){generation++;}
    synchronized long begin(){
        if(active==generation)return -1;
        active=generation;
        return active;
    }
    boolean current(long request){return generation==request;}
    synchronized boolean finish(long request){
        if(active==request)active=-1;
        return generation==request;
    }
}
