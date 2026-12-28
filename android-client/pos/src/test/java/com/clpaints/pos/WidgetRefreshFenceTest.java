package com.clpaints.pos;

import org.junit.Test;
import static org.junit.Assert.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.TimeUnit;

public class WidgetRefreshFenceTest {
    @Test public void staleCompletionCannotClearCurrentRequest(){
        WidgetRefreshFence fence=new WidgetRefreshFence();
        long old=fence.begin();
        assertEquals(-1,fence.begin());
        fence.invalidate();
        long fresh=fence.begin();
        assertFalse(fence.current(old));
        assertTrue(fence.current(fresh));
        assertFalse(fence.finish(old));
        assertEquals(-1,fence.begin());
        assertTrue(fence.finish(fresh));
        assertEquals(fresh,fence.begin());
    }
    @Test public void accountSwitchDoesNotWaitForBlockedWorker() throws Exception {
        WidgetRefreshFence fence=new WidgetRefreshFence();
        long old=fence.begin();
        CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        AtomicBoolean committed=new AtomicBoolean(true);
        Thread worker=new Thread(()->{
            entered.countDown();
            try{release.await(5,TimeUnit.SECONDS);}catch(InterruptedException e){Thread.currentThread().interrupt();}
            committed.set(fence.finish(old));
        });
        worker.start();
        try{
            assertTrue(entered.await(1,TimeUnit.SECONDS));
            fence.invalidate();
            long next=fence.begin();
            assertFalse(fence.current(old));
            assertTrue(fence.current(next));
            release.countDown();worker.join(1000);
            assertFalse(committed.get());
            assertEquals(-1,fence.begin());
            assertTrue(fence.finish(next));
        }finally{release.countDown();}
    }
}
