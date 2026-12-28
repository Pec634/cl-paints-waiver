package com.clpaints.pos;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Device-local encrypted read-only token. Keystore key is not exportable. */
final class WidgetDeviceStore {
    private static final String ALIAS="clpaints.widget.sync.v1";
    private static SharedPreferences prefs(Context c){return c.getSharedPreferences("staff_widget_device_encrypted",Context.MODE_PRIVATE);}
    static synchronized boolean enabled(Context c){return prefs(c).contains("token");}
    private static KeyStore keys()throws Exception{KeyStore ks=KeyStore.getInstance("AndroidKeyStore");ks.load(null);return ks;}
    static synchronized String token(Context c){
        try{
            String encrypted=prefs(c).getString("token",null);if(encrypted==null)return null;
            if(System.currentTimeMillis()>=prefs(c).getLong("expiry",0)){clear(c);return null;}
            SecretKey key=(SecretKey)keys().getKey(ALIAS,null);
            byte[] bytes=Base64.decode(encrypted,Base64.NO_WRAP);
            if(bytes.length<29||key==null)throw new IllegalStateException();
            Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE,key,new GCMParameterSpec(128,bytes,0,12));
            String token=new String(cipher.doFinal(bytes,12,bytes.length-12),StandardCharsets.US_ASCII);
            if(!token.matches("[A-Za-z0-9_-]{43}"))throw new IllegalStateException();
            return token;
        }catch(Exception e){clear(c);return null;}
    }
    static synchronized boolean save(Context c,String token,long expiry){
        if(token==null||!token.matches("[A-Za-z0-9_-]{43}")||expiry<=System.currentTimeMillis())return false;
        try{
            KeyStore ks=keys();SecretKey key=(SecretKey)ks.getKey(ALIAS,null);
            if(key==null){
                KeyGenerator gen=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");
                gen.init(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setRandomizedEncryptionRequired(true).build());
                key=gen.generateKey();
            }
            Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key);
            byte[] iv=cipher.getIV();if(iv.length!=12)throw new IllegalStateException();
            byte[] encrypted=cipher.doFinal(token.getBytes(StandardCharsets.US_ASCII));
            byte[] all=new byte[iv.length+encrypted.length];System.arraycopy(iv,0,all,0,iv.length);System.arraycopy(encrypted,0,all,iv.length,encrypted.length);
            return prefs(c).edit().putString("token",Base64.encodeToString(all,Base64.NO_WRAP)).putLong("expiry",expiry).commit();
        }catch(Exception e){clear(c);return false;}
    }
    static synchronized void clear(Context c){prefs(c).edit().clear().commit();try{keys().deleteEntry(ALIAS);}catch(Exception ignored){}}
}
