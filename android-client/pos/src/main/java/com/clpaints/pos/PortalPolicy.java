package com.clpaints.pos;

import java.net.URI;
import java.util.Set;

/** Keep authenticated pages on our exact HTTPS origins. */
final class PortalPolicy {
    static final String HOME = "https://my.clpaints.com/admin/pos";
    private static final Set<String> HOSTS = new java.util.HashSet<>(java.util.Arrays.asList(
        "my.clpaints.com", "clpaints.com", "www.clpaints.com"));

    static boolean trusted(String value) {
        if (value == null) return false;
        try {
            URI uri = URI.create(value);
            return "https".equalsIgnoreCase(uri.getScheme()) && uri.getUserInfo() == null
                && (uri.getPort() == -1 || uri.getPort() == 443)
                && uri.getHost() != null && HOSTS.contains(uri.getHost().toLowerCase(java.util.Locale.ROOT));
        } catch (IllegalArgumentException error) { return false; }
    }

    static boolean external(String value) {
        if (value == null) return false;
        try {
            String scheme = URI.create(value).getScheme();
            return "https".equalsIgnoreCase(scheme) || "mailto".equalsIgnoreCase(scheme)
                || "tel".equalsIgnoreCase(scheme) || "geo".equalsIgnoreCase(scheme);
        } catch (IllegalArgumentException error) { return false; }
    }

    /** Only the fixed portal origins and exact browser handoff endpoints may open native auth. */
    static boolean browserAuthenticationPage(String value) {
        if (value == null) return false;
        try {
            URI uri = URI.create(value);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getUserInfo() != null
                    || (uri.getPort() != -1 && uri.getPort() != 443) || uri.getRawFragment() != null
                    || !("cl-paints-waiver.onrender.com".equalsIgnoreCase(uri.getHost()) || "my.clpaints.com".equalsIgnoreCase(uri.getHost()))) return false;
            String path = uri.getRawPath(), query = uri.getRawQuery();
            if ("/auth/app/browser".equals(path))
                return query != null && query.matches("ticket=[A-Za-z0-9_-]{30,64}");
            return path != null && path.matches("/account/passkeys/(staff|owner)")
                && query != null && query.matches("return_to_app=1&app_package=com\\.clpaints\\.pos(\\.preview)?");
        } catch (IllegalArgumentException error) { return false; }
    }

    /** Passkey callbacks are deliberately independent of the SumUp reader callback. */
    static String passkeyReturn(String value) {
        if (value == null) return null;
        try {
            URI uri = URI.create(value);
            if (!"clpaintspos".equals(uri.getScheme()) || uri.getRawFragment() != null
                    || (uri.getRawPath() != null && !uri.getRawPath().isEmpty())) return null;
            String query = uri.getRawQuery();
            if ("passkey".equals(uri.getRawAuthority()) && query != null
                    && query.matches("ticket=[A-Za-z0-9_-]{30,64}&code=[A-Za-z0-9_-]{30,64}")) {
                return "https://my.clpaints.com/auth/app/complete?" + query;
            }
            if ("setup".equals(uri.getRawAuthority()) && "role=owner".equals(query))
                return "https://my.clpaints.com/admin/dashboard";
            if ("setup".equals(uri.getRawAuthority()) && "role=staff".equals(query))
                return "https://my.clpaints.com/admin/staff";
        } catch (IllegalArgumentException ignored) { }
        return null;
    }

    static boolean paymentPage(String value) {
        if (!trusted(value)) return false;
        URI uri = URI.create(value);
        return uri.getRawQuery() == null && uri.getRawFragment() == null
            && uri.getRawPath().matches("/admin/pos/sales/[0-9]+/start");
    }

    static String paymentReturn(String sale, String transactionCode) {
        if (!trusted(sale)) return HOME;
        URI uri = URI.create(sale);
        if (uri.getRawQuery() != null || uri.getRawFragment() != null
                || !uri.getRawPath().matches("/admin/pos/sales/[0-9]+")) return HOME;
        String result = sale + "?reader_return=1";
        if (transactionCode != null && transactionCode.matches("[A-Za-z0-9_-]{1,100}")) {
            // The fragment carries a lookup hint to the page without putting it in the HTTP URL.
            result += "#sumup_transaction=" + transactionCode;
        }
        return result;
    }
}
