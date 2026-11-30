package com.clpaints.client;

import java.net.URI;
import java.util.Set;

/** Keep authenticated pages on our exact HTTPS origins. */
final class PortalPolicy {
    static final String HOME = "https://cl-paints-waiver.onrender.com/client/";
    private static final Set<String> HOSTS = new java.util.HashSet<>(java.util.Arrays.asList(
        "cl-paints-waiver.onrender.com", "clpaints.com", "www.clpaints.com"));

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

    static boolean browserAuthenticationPage(String value) {
        if (!trusted(value)) return false;
        URI uri = URI.create(value);
        if (!"cl-paints-waiver.onrender.com".equalsIgnoreCase(uri.getHost())) return false;
        String path = uri.getPath();
        return "/auth/app/browser".equals(path) || (path != null && path.matches("/account/passkeys/(client|staff|owner)"));
    }

    static String passkeyReturn(String value) {
        try {
            URI uri = URI.create(value);
            if (trusted(value) && "cl-paints-waiver.onrender.com".equalsIgnoreCase(uri.getHost()) && "/auth/app/redirect".equals(uri.getPath()) && uri.getFragment() == null) {
                String query = uri.getRawQuery();
                if (query != null && query.matches("ticket=[A-Za-z0-9_-]{30,64}&code=[A-Za-z0-9_-]{30,64}")) {
                    return "https://cl-paints-waiver.onrender.com/auth/app/complete?" + query;
                }
                if (query != null && query.matches("setup=(client|staff|owner)&package=com\\.clpaints\\.client(\\.preview)?")) {
                    return setupDestination(query.substring(6,query.indexOf('&')));
                }
                return null;
            }
            if ("clpaintsportal".equals(uri.getScheme()) && "setup".equals(uri.getRawAuthority()) && (uri.getPath() == null || uri.getPath().isEmpty()) && uri.getFragment() == null && uri.getRawQuery() != null && uri.getRawQuery().matches("role=(client|staff|owner)")) {
                return setupDestination(uri.getRawQuery().substring(5));
            }
            if (!"clpaintsportal".equals(uri.getScheme()) || !"passkey".equals(uri.getRawAuthority())
                    || (uri.getPath() != null && !uri.getPath().isEmpty()) || uri.getFragment() != null
                    || uri.getRawQuery() == null || !uri.getRawQuery().matches("ticket=[A-Za-z0-9_-]{30,64}&code=[A-Za-z0-9_-]{30,64}")) return null;
            return "https://cl-paints-waiver.onrender.com/auth/app/complete?" + uri.getRawQuery();
        } catch (IllegalArgumentException error) { return null; }
    }
    private static String setupDestination(String role) {
        return "https://cl-paints-waiver.onrender.com" + ("owner".equals(role) ? "/admin/dashboard" : "staff".equals(role) ? "/admin/staff" : "/client/");
    }
}
