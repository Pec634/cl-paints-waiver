package com.clpaints.pos;

import java.security.MessageDigest;
import java.util.Locale;

final class PosUpdatePolicy {
    static final String PACKAGE="com.clpaints.pos";
    static final String ORIGIN="https://my.clpaints.com/admin/pos/app-update/";
    static final long MAX_BYTES=200L*1024*1024;
    static boolean safeScreen(String url) {
        return "https://my.clpaints.com/admin/dashboard".equals(url) || "https://my.clpaints.com/admin/staff".equals(url);
    }
    static boolean valid(String pkg,long code,String name,long bytes,String sha,String cert,long installed,String signer) {
        return PACKAGE.equals(pkg) && code>installed && code<=2100000000
            && name!=null && name.matches("[0-9]+(\\.[0-9]+){1,3}")
            && bytes>0 && bytes<=MAX_BYTES && digest(sha) && digest(cert) && digest(signer) && cert.equals(signer);
    }
    static boolean digest(String value){return value!=null && value.matches("[a-f0-9]{64}");}
    static String apkUrl(long code){if(code<=0||code>2100000000)throw new IllegalArgumentException();return ORIGIN+"apk/"+code;}
    static String hex(byte[] bytes){StringBuilder b=new StringBuilder();for(byte v:bytes)b.append(String.format(Locale.ROOT,"%02x",v&255));return b.toString();}
}
