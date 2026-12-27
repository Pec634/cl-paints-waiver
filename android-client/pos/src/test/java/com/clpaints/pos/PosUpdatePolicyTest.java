package com.clpaints.pos;
import org.junit.Test;
import static org.junit.Assert.*;

public class PosUpdatePolicyTest {
    @Test public void onlyProductionLaterMatchingSignedRelease(){
        String digest="a".repeat(64),wrong="b".repeat(64);
        assertTrue(PosUpdatePolicy.valid("com.clpaints.pos",11,"0.3.8",1024,digest,digest,10,digest));
        assertFalse(PosUpdatePolicy.valid("com.clpaints.pos.preview",11,"0.3.8",1024,digest,digest,10,digest));
        assertFalse(PosUpdatePolicy.valid("com.clpaints.pos",10,"0.3.7",1024,digest,digest,10,digest));
        assertFalse(PosUpdatePolicy.valid("com.clpaints.pos",11,"0.3.8",1024,digest,wrong,10,digest));
        assertFalse(PosUpdatePolicy.valid("com.clpaints.pos",11,"0.3.8",0,digest,digest,10,digest));
        assertFalse(PosUpdatePolicy.valid("com.clpaints.pos",11,"0.3.8",PosUpdatePolicy.MAX_BYTES+1,digest,digest,10,digest));
        assertFalse(PosUpdatePolicy.valid("com.clpaints.pos",11,"0.3.8",1024,"invalid",digest,10,digest));
    }
    @Test public void safeHomeOnlyAndFixedOrigin(){
        assertTrue(PosUpdatePolicy.safeScreen("https://my.clpaints.com/admin/dashboard"));
        assertTrue(PosUpdatePolicy.safeScreen("https://my.clpaints.com/admin/staff"));
        assertFalse(PosUpdatePolicy.safeScreen("https://my.clpaints.com/admin/pos"));
        assertFalse(PosUpdatePolicy.safeScreen("https://my.clpaints.com/admin/pos/sales/1/start"));
        assertFalse(PosUpdatePolicy.safeScreen("https://my.clpaints.com/admin/login"));
        assertFalse(PosUpdatePolicy.safeScreen("https://bad.test/admin/staff"));
        assertEquals("https://my.clpaints.com/admin/pos/app-update/apk/11",PosUpdatePolicy.apkUrl(11));
    }
}
