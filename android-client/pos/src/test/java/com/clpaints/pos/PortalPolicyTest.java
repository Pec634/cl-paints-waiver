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
    @Test public void blocksArbitraryExternalIntentSchemes() {
        assertFalse(PortalPolicy.external(null));
        assertTrue(PortalPolicy.external("https://checkout.example.com/"));
        assertTrue(PortalPolicy.external("mailto:info@clpaints.com"));
        assertFalse(PortalPolicy.external("intent://example/"));
        assertFalse(PortalPolicy.external("file:///private"));
        assertFalse(PortalPolicy.external("javascript:alert(1)"));
    }
}
