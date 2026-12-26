package com.clpaints.pos;

import org.junit.Test;
import static org.junit.Assert.*;

public class PortalPolicyTest {
    @Test public void limitsPaymentLaunchToPreparedSales() {
        assertTrue(PortalPolicy.paymentPage("https://my.clpaints.com/admin/pos/sales/12/start"));
        assertFalse(PortalPolicy.paymentPage("https://evil.test/admin/pos/sales/12/start"));
        assertFalse(PortalPolicy.paymentPage("https://my.clpaints.com/client/"));
        assertFalse(PortalPolicy.paymentPage("https://my.clpaints.com/admin/pos/sales/12"));
        assertFalse(PortalPolicy.paymentPage("https://my.clpaints.com/admin/pos/sales/12/start?next=1"));
        assertFalse(PortalPolicy.paymentPage("https://my.clpaints.com/admin/pos/sales/12/start#receipt"));
    }
    @Test public void acceptsOnlyExactSecurePortalOrigins() {
        assertFalse(PortalPolicy.trusted(null));
        assertTrue(PortalPolicy.trusted(PortalPolicy.HOME));
        assertTrue(PortalPolicy.trusted("https://clpaints.com/client/bookings/4"));
        for (String url : new String[]{"http://my.clpaints.com/client/", "https://my.clpaints.com.evil.test/",
                "https://evil.test@my.clpaints.com/", "https://my.clpaints.com:8443/", "file:///etc/passwd",
                "javascript:alert(1)", "not a URL", "https://my.clpaints.com@evil.test/"}) {
            assertFalse(url, PortalPolicy.trusted(url));
        }
    }
    @Test public void tagsReaderReturnsAndKeepsLookupHintsInTheFragment() {
        String sale = "https://my.clpaints.com/admin/pos/sales/12";
        String result = sale + "?reader_return=1";
        assertEquals(result + "#sumup_transaction=ABC-123", PortalPolicy.paymentReturn(sale, "ABC-123"));
        assertEquals(result, PortalPolicy.paymentReturn(sale, null));
        assertEquals(result, PortalPolicy.paymentReturn(sale, "ABC&reader_return=0"));
        assertEquals(PortalPolicy.HOME, PortalPolicy.paymentReturn(sale + "/start", "ABC-123"));
        assertEquals(PortalPolicy.HOME, PortalPolicy.paymentReturn(sale + "?test=1", "ABC-123"));
        assertEquals(PortalPolicy.HOME, PortalPolicy.paymentReturn("https://evil.test/admin/pos/sales/12", "ABC-123"));
    }
    @Test public void onlyOpensExactPasskeyBrowserPagesAndReturnsToTillOrigin() {
        String query = "ticket=abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLM&code=abcdefghijklmnopqrstuvwxyz1234567890";
        assertTrue(PortalPolicy.browserAuthenticationPage("https://cl-paints-waiver.onrender.com/auth/app/browser?" + query.split("&")[0]));
        assertTrue(PortalPolicy.browserAuthenticationPage("https://my.clpaints.com/account/passkeys/owner?return_to_app=1&app_package=com.clpaints.pos.preview"));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://my.clpaints.com/account/passkeys/client?return_to_app=1&app_package=com.clpaints.pos.preview"));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://evil.test/auth/app/browser?" + query.split("&")[0]));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://my.clpaints.com/auth/app/browser?" + query));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://my.clpaints.com/auth/app/browser?" + query.split("&")[0] + "#x"));
        assertFalse(PortalPolicy.browserAuthenticationPage("https://my.clpaints.com/account/passkeys/staff?return_to_app=1&app_package=com.clpaints.client"));
        assertEquals("https://my.clpaints.com/auth/app/complete?" + query, PortalPolicy.passkeyReturn("clpaintspos://passkey?" + query));
        assertEquals("https://my.clpaints.com/admin/staff", PortalPolicy.passkeyReturn("clpaintspos://setup?role=staff"));
        assertEquals("https://my.clpaints.com/admin/dashboard", PortalPolicy.passkeyReturn("clpaintspos://setup?role=owner"));
        for (String value : new String[]{"clpaintsportal://passkey?"+query, "clpaintspos://sumup-callback?"+query, "clpaintspos://setup?role=client", "clpaintspos://passkey?ticket=short", "clpaintspos://passkey?"+query+"&next=https://evil.test", "clpaintspos://passkey?"+query+"#bad", "clpaintspos://user@passkey?"+query, "clpaintspos://passkey/path?"+query})
            assertNull(value, PortalPolicy.passkeyReturn(value));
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
