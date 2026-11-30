package com.clpaints.client;

import org.junit.Test;
import static org.junit.Assert.*;

public class PortalPolicyTest {
    @Test public void authenticatesOnlyThroughThePortalAndStrictCallbacks() {
        assertTrue(PortalPolicy.browserAuthenticationPage("https://cl-paints-waiver.onrender.com/auth/app/browser?ticket=test"));
        assertTrue(PortalPolicy.browserAuthenticationPage("https://cl-paints-waiver.onrender.com/account/passkeys/owner"));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://clpaints.com/auth/app/browser"));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://evil.test/account/passkeys/owner"));
        String query = "ticket=abcdefghijklmnopqrstuvwxyzABCDE1234567890&code=ABCDEFGHIJKLMNOPQRSTUVWXYZabcde1234567890";
        assertEquals("https://cl-paints-waiver.onrender.com/auth/app/complete?"+query,PortalPolicy.passkeyReturn("clpaintsportal://passkey?"+query));
        assertEquals("https://cl-paints-waiver.onrender.com/auth/app/complete?"+query,PortalPolicy.passkeyReturn("https://cl-paints-waiver.onrender.com/auth/app/redirect?"+query));
        assertEquals("https://cl-paints-waiver.onrender.com/admin/dashboard",PortalPolicy.passkeyReturn("https://cl-paints-waiver.onrender.com/auth/app/redirect?setup=owner&package=com.clpaints.client.preview"));
        assertEquals("https://cl-paints-waiver.onrender.com/client/",PortalPolicy.passkeyReturn("clpaintsportal://setup?role=client"));
        assertNull(PortalPolicy.passkeyReturn("https://evil.test/auth/app/redirect?"+query));
        assertNull(PortalPolicy.passkeyReturn("https://cl-paints-waiver.onrender.com/auth/app/redirect?setup=owner&package=evil.app"));
        for (String value : new String[]{"https://evil.test/", "clpaintsportal://evil?"+query,"clpaintsportal://passkey?ticket=short", "clpaintsportal://passkey?"+query+"&next=https://evil.test", "clpaintsportal://passkey?"+query+"#bad", "clpaintsportal://user@passkey?"+query}) {
            assertNull(value,PortalPolicy.passkeyReturn(value));
        }
    }
    @Test public void acceptsOnlyExactSecurePortalOrigins() {
        assertFalse(PortalPolicy.trusted(null));
        assertTrue(PortalPolicy.trusted(PortalPolicy.HOME));
        assertTrue(PortalPolicy.trusted("https://clpaints.com/client/bookings/4"));
        for (String url : new String[]{"http://cl-paints-waiver.onrender.com/client/", "https://cl-paints-waiver.onrender.com.evil.test/",
                "https://evil.test@cl-paints-waiver.onrender.com/", "https://cl-paints-waiver.onrender.com:8443/", "file:///etc/passwd",
                "javascript:alert(1)", "not a URL", "https://cl-paints-waiver.onrender.com@evil.test/"}) {
            assertFalse(url, PortalPolicy.trusted(url));
        }
    }
    @Test public void blocksArbitraryExternalIntentSchemes() {
        assertFalse(PortalPolicy.external(null));
        assertTrue(PortalPolicy.external("https://checkout.example.com/"));
        assertTrue(PortalPolicy.external("mailto:info@clpaints.com"));
        assertFalse(PortalPolicy.external("intent://example/"));
        assertFalse(PortalPolicy.external("file:///private"));
        assertFalse(PortalPolicy.external("javascript:alert(1)"));
    }
}
