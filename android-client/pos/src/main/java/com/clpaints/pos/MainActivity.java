package com.clpaints.pos;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.lifecycle.Lifecycle;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Bundle;
import android.os.Environment;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.SslErrorHandler;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;
import java.math.BigDecimal;
import com.sumup.merchant.reader.api.SumUpAPI;
import com.sumup.merchant.reader.api.SumUpLogin;
import com.sumup.merchant.reader.api.SumUpPayment;
import com.sumup.merchant.reader.models.SavedCardReaderDetailsResult;
import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

public class MainActivity extends ComponentActivity {
    private WebView web;
    private PosUpdater updater;
    private ProgressBar progress;
    private LinearLayout errorPanel;
    private TextView errorText;
    private ValueCallback<Uri[]> fileCallback;
    private String retryUrl = PortalPolicy.HOME;
    private boolean failed;
    private String lastBrowserAuthUrl;
    private Uri pendingPayment;
    private String pendingSale;
    private final androidx.activity.result.ActivityResultLauncher<Intent> authLauncher =
        androidx.browser.auth.AuthTabIntent.registerActivityResultLauncher(this, result -> {
            if (result.resultCode == androidx.browser.auth.AuthTabIntent.RESULT_OK && result.resultUri != null) {
                String destination = PortalPolicy.passkeyReturn(result.resultUri.toString());
                if (destination != null && pendingPayment == null) load(destination);
                else toast("Passkey sign-in not completed. Try again or use your usual sign-in.");
                lastBrowserAuthUrl = null;
            } else if ((result.resultCode == androidx.browser.auth.AuthTabIntent.RESULT_VERIFICATION_FAILED
                    || result.resultCode == androidx.browser.auth.AuthTabIntent.RESULT_VERIFICATION_TIMED_OUT)
                    && PortalPolicy.browserAuthenticationPage(lastBrowserAuthUrl)) {
                openBrowserFallback(lastBrowserAuthUrl);
            } else {
                lastBrowserAuthUrl = null;
                toast("Passkey sign-in not completed. Try again or use your usual sign-in.");
            }
        });
    private static final int PICK_FILE = 100;
    private static final int SUMUP_LOGIN = 201;
    private static final int SUMUP_CHECKOUT = 202;
    private static final int SUMUP_READER = 203;
    private static final int SUMUP_PAIR_FOR_PAYMENT = 204;
    private static final int PINK = Color.rgb(245, 47, 131);

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        updater = new PosUpdater(this, this::safeUpdateScreen);
        if (state != null) {
            String payment = state.getString("pendingPayment");
            pendingPayment = payment == null ? null : Uri.parse(payment);
            pendingSale = state.getString("pendingSale");
            lastBrowserAuthUrl = state.getString("lastBrowserAuthUrl");
        }
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(246, 249, 253));
        if (android.os.Build.VERSION.SDK_INT >= 30) {
          root.setOnApplyWindowInsetsListener((view, insets) -> {
            android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return insets;
          });
        } else {
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
                return insets;
            });
        }
        setContentView(root);
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() {
                if (errorPanel.getVisibility() == View.VISIBLE) load(PortalPolicy.HOME);
                else if (web.canGoBack()) web.goBack();
                else finish();
            }
        });

        LinearLayout header = new LinearLayout(this);
        header.setGravity(android.view.Gravity.CENTER_VERTICAL);
        TextView brand = new TextView(this);
        brand.setText("CL Paints POS"); brand.setTextColor(PINK); brand.setTextSize(22);
        brand.setPadding(dp(16), dp(12), dp(8), dp(12));
        header.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
        Button refresh = button("Refresh", v -> load(currentUrl()));
        header.addView(refresh);
        Button more = button("More", this::showMenu);
        header.addView(more);
        root.addView(header);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        root.addView(progress, new LinearLayout.LayoutParams(-1, dp(3)));

        errorPanel = new LinearLayout(this);
        errorPanel.setOrientation(LinearLayout.VERTICAL);
        errorPanel.setPadding(dp(24), dp(32), dp(24), dp(32));
        errorText = new TextView(this); errorText.setTextSize(18);
        errorPanel.addView(errorText);
        errorPanel.addView(button("Try again", v -> load(retryUrl)));
        errorPanel.addView(button("Email CL Paints", v -> external("mailto:info@clpaints.com")));
        root.addView(errorPanel, new LinearLayout.LayoutParams(-1, 0, 1));
        errorPanel.setVisibility(View.GONE);

        web = new WebView(this);
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setGeolocationEnabled(false);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setSupportMultipleWindows(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setUserAgentString(settings.getUserAgentString() + " CLPaintsPOSAndroid/" + BuildConfig.VERSION_NAME + " SumUpNative/2 CLPaintsPOSPasskeys/1 " + BuildConfig.APPLICATION_ID);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                String url = req.getUrl().toString();
                // Embedded HTTPS verification/payment frames are not top-level navigation.
                if (!req.isForMainFrame()) return !"https".equalsIgnoreCase(req.getUrl().getScheme());
                if (PortalPolicy.browserAuthenticationPage(url)) {
                    // The secure browser already has access to the original passkey RP.
                    // The WebView's cookie and one-use verifier never leave the app.
                    CookieManager.getInstance().flush();
                    launchBrowserAuth(url);
                    return true;
                }
                if ("sumupmerchant".equals(req.getUrl().getScheme())) {
                    String page = view.getUrl();
                    if (req.hasGesture() && PortalPolicy.paymentPage(page)) launchPayment(req.getUrl(), page);
                    return true;
                }
                if (PortalPolicy.trusted(url)) return false;
                if (req.isForMainFrame() && req.hasGesture()) external(url);
                else if (req.isForMainFrame()) {
                    // Redirects to a payment provider should open outside the signed-in WebView.
                    if (PortalPolicy.external(url)) external(url);
                }
                return true;
            }
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
                failed = false;
                progress.setVisibility(View.VISIBLE);
                if (PortalPolicy.trusted(url)) retryUrl = url;
                if (StaffWidgetPolicy.resetsSession(url)) StaffWidgetSync.suspendSession(MainActivity.this);
            }
            @Override public void onPageFinished(WebView view, String url) {
                progress.setVisibility(View.GONE);
                CookieManager.getInstance().flush();
                if (!failed) {
                    web.setVisibility(View.VISIBLE); errorPanel.setVisibility(View.GONE);
                    openPreparedPayment(view, url);
                    if (StaffWidgetPolicy.canRefresh(url)) StaffWidgetSync.portalNavigationCompleted(MainActivity.this);
                    if (updater != null) updater.check(false);
                }
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError error) {
                if (req.isForMainFrame()) showError("We couldn't connect. Check your internet connection, then try again.");
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest req, WebResourceResponse response) {
                if (req.isForMainFrame() && response.getStatusCode() >= 500)
                    showError("The client portal is temporarily unavailable. Please try again shortly.");
            }
            @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
                handler.cancel();
                showError("A secure connection couldn't be established. Please try again later.");
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onProgressChanged(WebView view, int value) { progress.setProgress(value); }
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                if (!PortalPolicy.trusted(view.getUrl())) { callback.onReceiveValue(null); return true; }
                fileCallback = callback;
                Intent intent = params.createIntent();
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                try { startActivityForResult(intent, PICK_FILE); }
                catch (ActivityNotFoundException error) {
                    fileCallback.onReceiveValue(null); fileCallback = null;
                    toast("No file picker is available on this phone.");
                }
                return true;
            }
        });
        web.setDownloadListener((url, userAgent, disposition, mimeType, length) -> download(url, userAgent, disposition, mimeType));

        LinearLayout tabs = new LinearLayout(this);
        for (String[] tab : new String[][]{{"Till / waivers", "/admin/pos"}, {"Admin", "/admin"}}) {
            Button item = button(tab[0], v -> load("https://my.clpaints.com" + tab[1]));
            item.setTextSize(12); item.setMinWidth(0); item.setMinimumWidth(0);
            tabs.addView(item, new LinearLayout.LayoutParams(0, dp(56), 1));
        }
        root.addView(tabs);
        // Restore cookies through WebView's cookie store, not through saved credentials.
        if (state == null || web.restoreState(state) == null) load(PortalPolicy.HOME);
        handlePasskeyReturn(getIntent());
        handlePaymentReturn(getIntent());
        handleStaffWidget(getIntent());
    }

    private void showMenu(View anchor) {
        PopupMenu menu = new PopupMenu(this, anchor);
        menu.getMenu().add("Till / waiver search").setOnMenuItemClickListener(item -> { load(PortalPolicy.HOME); return true; });
        menu.getMenu().add("SumUp card reader").setOnMenuItemClickListener(item -> {
            if (SumUpAPI.isLoggedIn()) SumUpAPI.openCardReaderPage(this, SUMUP_READER);
            else toast("Start a card payment to sign in to SumUp and connect your reader.");
            return true;
        });
        menu.getMenu().add("Sign out of SumUp").setOnMenuItemClickListener(item -> {
            SumUpAPI.logout(); toast("Signed out of SumUp. Your staff sign-in is unchanged."); return true;
        });
        menu.getMenu().add("Open in browser").setOnMenuItemClickListener(item -> { external(currentUrl()); return true; });
        menu.getMenu().add("Check for updates").setOnMenuItemClickListener(item -> { updater.check(true); return true; });
        menu.getMenu().add(WidgetDeviceStore.enabled(this)?"Disable background widgets":"Authorise background widgets").setOnMenuItemClickListener(item -> {
            if(WidgetDeviceStore.enabled(this))new android.app.AlertDialog.Builder(this).setTitle("Disable background widgets?")
                .setMessage("This clears anonymous widget data on this device and requests server revocation. If offline, revoke it in Manage widget devices when connected.")
                .setNegativeButton("Cancel",null).setPositiveButton("Disable",(d,w)->WidgetDeviceAuthorisation.disable(this)).show();
            else WidgetDeviceAuthorisation.enable(this,this::safeUpdateScreen);
            return true;
        });
        menu.getMenu().add("Manage widget devices").setOnMenuItemClickListener(item -> {
            if(safeUpdateScreen())load("https://my.clpaints.com/admin/pos/widget-devices");
            else toast("Finish payment or sign-in, then open Staff home or Dashboard.");
            return true;
        });
        menu.show();
    }
    private boolean safeUpdateScreen() {
        return web != null && !failed && progress != null && progress.getVisibility() != View.VISIBLE
            && pendingPayment == null && lastBrowserAuthUrl == null && PosUpdatePolicy.safeScreen(web.getUrl())
            && getLifecycle().getCurrentState().isAtLeast(Lifecycle.State.RESUMED);
    }
    private void download(String url, String agent, String disposition, String mime) {
        if (!PortalPolicy.trusted(url)) { toast("Open this document in your browser to download it."); return; }
        String name = URLUtil.guessFileName(url, disposition, mime).replaceAll("[^a-zA-Z0-9._-]", "_");
        DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
        String cookies = CookieManager.getInstance().getCookie(url);
        if (cookies != null) request.addRequestHeader("Cookie", cookies);
        request.addRequestHeader("User-Agent", agent);
        if (mime != null) request.setMimeType(mime);
        request.setTitle(name);
        request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
        // App-owned storage avoids asking for broad access to the client's files.
        request.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, System.currentTimeMillis() + "-" + name);
        try {
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            toast("Downloading. Open the download notification when it finishes.");
        } catch (RuntimeException error) { toast("This download couldn't be started. Please try again."); }
    }
    private void external(String url) {
        if (!PortalPolicy.external(url)) { toast("This link isn't supported in the app."); return; }
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)); }
        catch (ActivityNotFoundException error) { toast("No app is available to open this link."); }
    }
    private void openPreparedPayment(WebView view, String page) {
        if (!PortalPolicy.paymentPage(page) || !page.equals(view.getUrl())) return;
        // The top-level HTTPS response supplies the payment. No background deep link is needed.
        view.evaluateJavascript("(() => { if (location.href !== " + JSONObject.quote(page) + ") return null; "
                + "const link = document.querySelector('[data-reader-launch][data-native-auto]'); "
                + "if (!link) return null; link.removeAttribute('data-native-auto'); return link.getAttribute('href'); })()", result -> {
            if (result == null || failed || !page.equals(view.getUrl())
                    || !getLifecycle().getCurrentState().isAtLeast(Lifecycle.State.RESUMED)) return;
            try {
                Object value = new JSONTokener(result).nextValue();
                if (value instanceof String) launchPayment(Uri.parse((String) value), page);
            } catch (JSONException error) {
                readerNotice(page, "Could not open the card reader", "Tap Open card reader to try again.");
            }
        });
    }
    private void readerNotice(String page, String title, String detail) {
        if (!page.equals(web.getUrl())) return;
        web.evaluateJavascript("(() => { if (location.href !== " + JSONObject.quote(page) + ") return; "
            + "const state = document.getElementById('pos-payment-state'); if (!state) return; "
            + "state.querySelector('strong').textContent = " + JSONObject.quote(title) + "; "
            + "state.querySelector('p').textContent = " + JSONObject.quote(detail) + "; })()", null);
    }
    private void launchPayment(Uri uri, String page) {
        String reference = uri.isHierarchical() ? uri.getQueryParameter("foreign-tx-id") : null;
        if (reference == null || !reference.matches("POS-[A-Za-z0-9_-]{20,50}")
                || !"sumupmerchant".equals(uri.getScheme()) || !"pay".equals(uri.getHost()) || !"/1.0".equals(uri.getPath())
                || !"GBP".equals(uri.getQueryParameter("currency"))
                || !BuildConfig.APPLICATION_ID.equals(uri.getQueryParameter("app-id"))
                || !"clpaintspos://sumup-callback".equals(uri.getQueryParameter("callback"))
                || !ReaderPayment.validAmount(uri.getQueryParameter("total"))
                || uri.getQueryParameter("affiliate-key") == null
                || uri.getQueryParameter("affiliate-key").trim().isEmpty()
                || uri.getQueryParameter("merchant-code") == null
                || uri.getQueryParameter("merchant-code").trim().isEmpty()) {
            readerNotice(page, "Card reader setup needs attention", "The payment setup does not match this POS app. Ask a manager to check the SumUp configuration.");
            return;
        }
        if (pendingPayment != null) return;
        android.content.SharedPreferences prefs = getSharedPreferences("payments", MODE_PRIVATE);
        if (prefs.getBoolean(reference, false)) {
            readerNotice(page, "Card payment already opened", "Check this sale with SumUp before taking another payment.");
            return;
        }
        pendingSale = page.substring(0, page.length() - "/start".length());
        if (!prefs.edit().putString("lastSale", pendingSale).commit()) {
            readerNotice(page, "Could not save the payment reference", "Tap Open card reader to try again.");
            return;
        }
        pendingPayment = uri;
        if (!SumUpAPI.isLoggedIn()) {
            readerNotice(page, "Sign in to SumUp", "Sign in to connect the Solo Lite and start the payment.");
            SumUpAPI.openLoginActivity(this, SumUpLogin.builder(uri.getQueryParameter("affiliate-key")).build(), SUMUP_LOGIN);
        } else startReaderPayment(true);
    }
    private void startReaderPayment(boolean canPairReader) {
        if (pendingPayment == null) return;
        Uri uri = pendingPayment;
        String page = pendingSale + "/start";
        com.sumup.merchant.reader.models.Merchant merchant = SumUpAPI.getCurrentMerchant();
        if (merchant == null || !uri.getQueryParameter("merchant-code").equals(merchant.getMerchantCode())
                || merchant.getCurrency() != SumUpPayment.Currency.GBP) {
            pendingPayment = null;
            readerNotice(page, "Wrong SumUp account", "Use More > Sign out of SumUp, then open the card reader and sign in to the configured GBP merchant.");
            return;
        }
        String reference = uri.getQueryParameter("foreign-tx-id");
        android.content.SharedPreferences prefs = getSharedPreferences("payments", MODE_PRIVATE);
        if (prefs.getBoolean(reference, false)) {
            pendingPayment = null;
            readerNotice(page, "Card payment already opened", "Check this sale with SumUp before taking another payment.");
            return;
        }
        if (SumUpAPI.getSavedCardReaderDetails() instanceof SavedCardReaderDetailsResult.NoSavedReader) {
            if (canPairReader) {
                readerNotice(page, "Connect your Solo Lite", "Choose your reader in SumUp and return to the till when it is paired.");
                SumUpAPI.openCardReaderPage(this, SUMUP_PAIR_FOR_PAYMENT);
            } else {
                pendingPayment = null;
                readerNotice(page, "Card reader needs pairing", "Turn on Bluetooth, allow nearby-device permissions and tap Open card reader to try again.");
            }
            return;
        }
        SumUpPayment payment = SumUpPayment.builder()
            .total(new BigDecimal(uri.getQueryParameter("total")))
            .currency(SumUpPayment.Currency.GBP)
            .title(uri.getQueryParameter("title"))
            .foreignTransactionId(reference)
            .skipSuccessScreen()
            .configureRetryPolicy(2000, 60000, true)
            .build();
        // Persist the attempt before invoking checkout. An interruption must never auto-charge again.
        if (!prefs.edit().putBoolean(reference, true).commit()) {
            pendingPayment = null;
            readerNotice(page, "Could not save the payment attempt", "Tap Open card reader to try again.");
            return;
        }
        pendingPayment = null;
        readerNotice(page, "Opening card reader", "Follow the prompts in SumUp to connect the Solo Lite and take payment.");
        SumUpAPI.checkout(this, payment, SUMUP_CHECKOUT);
    }
    private void launchBrowserAuth(String url) {
        if (!PortalPolicy.browserAuthenticationPage(url) || pendingPayment != null) return;
        Uri uri = Uri.parse(url);
        // Management opens in a separate browser sign-in. It cannot reuse the till's
        // cookies; the user signs in and verifies enrollment there as usual.
        if (!"/auth/app/browser".equals(uri.getPath())) {
            openBrowserFallback(url);
            return;
        }
        lastBrowserAuthUrl = url;
        androidx.browser.auth.AuthTabIntent tab = new androidx.browser.auth.AuthTabIntent.Builder().build();
        preferChrome(tab.intent);
        try {
            tab.launch(authLauncher, uri.buildUpon().appendQueryParameter("callback", "scheme").build(), "clpaintspos");
        } catch (ActivityNotFoundException error) { openBrowserFallback(url); }
    }
    private void preferChrome(Intent intent) {
        try { getPackageManager().getPackageInfo("com.android.chrome", 0); intent.setPackage("com.android.chrome"); }
        catch (android.content.pm.PackageManager.NameNotFoundException ignored) { /* Use the user's browser. */ }
    }
    private void openBrowserFallback(String url) {
        if (!PortalPolicy.browserAuthenticationPage(url)) return;
        androidx.browser.customtabs.CustomTabsIntent tab = new androidx.browser.customtabs.CustomTabsIntent.Builder().setShowTitle(true).build();
        preferChrome(tab.intent);
        try { tab.launchUrl(this, Uri.parse(url)); }
        catch (ActivityNotFoundException error) { external(url); }
    }
    private void handlePasskeyReturn(Intent intent) {
        if (intent == null || intent.getData() == null) return;
        String destination = PortalPolicy.passkeyReturn(intent.getData().toString());
        if (destination != null) {
            intent.setData(null);
            lastBrowserAuthUrl = null;
            if (pendingPayment == null) load(destination);
        }
    }
    private void handlePaymentReturn(Intent intent) {
        Uri uri = intent == null ? null : intent.getData();
        if (uri != null && "clpaintspos".equals(uri.getScheme()) && "sumup-callback".equals(uri.getHost())) {
            returnFromPayment(null);
            toast("Checking the payment with SumUp.");
        }
    }
    private void returnFromPayment(String transactionCode) {
        String sale = getSharedPreferences("payments", MODE_PRIVATE).getString("lastSale", PortalPolicy.HOME);
        load(PortalPolicy.paymentReturn(sale, transactionCode));
    }
    private void handleStaffWidget(Intent intent) {
        if (intent == null || intent.getData() != null
                || !"com.clpaints.pos.OPEN_STAFF_WIDGET".equals(intent.getAction())) return;
        String destination = StaffWidgetPolicy.destination(intent.getStringExtra(StaffWidgetPolicy.EXTRA));
        intent.removeExtra(StaffWidgetPolicy.EXTRA); // A shortcut is a one-off navigation.
        if (destination == null) return;
        if (pendingPayment != null || lastBrowserAuthUrl != null || PortalPolicy.paymentPage(currentUrl())) {
            toast("Finish the current sign-in or payment before opening a shortcut.");
            return;
        }
        load(destination);
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent); setIntent(intent); handlePasskeyReturn(intent); handlePaymentReturn(intent);
        handleStaffWidget(intent);
    }
    private void load(String url) {
        if (!PortalPolicy.trusted(url)) return;
        failed = false; errorPanel.setVisibility(View.GONE); web.setVisibility(View.VISIBLE);
        web.loadUrl(url);
    }
    private String currentUrl() { return PortalPolicy.trusted(web.getUrl()) ? web.getUrl() : PortalPolicy.HOME; }
    private void showError(String message) {
        failed = true; progress.setVisibility(View.GONE); web.setVisibility(View.GONE);
        errorText.setText(message); errorPanel.setVisibility(View.VISIBLE);
    }
    private Button button(String title, View.OnClickListener action) {
        Button result = new Button(this); result.setText(title); result.setTextColor(PINK);
        result.setAllCaps(false); result.setOnClickListener(action); return result;
    }
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private void toast(String message) { Toast.makeText(this, message, Toast.LENGTH_LONG).show(); }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == SUMUP_LOGIN) {
            if (data != null && data.getIntExtra(SumUpAPI.Response.RESULT_CODE, -1)
                    == SumUpAPI.Response.ResultCode.SUCCESSFUL && SumUpAPI.isLoggedIn()) startReaderPayment(true);
            else {
                pendingPayment = null;
                readerNotice(pendingSale + "/start", "SumUp sign-in incomplete", "Tap Open card reader to try signing in again.");
            }
            return;
        }
        if (request == SUMUP_PAIR_FOR_PAYMENT) {
            startReaderPayment(false);
            return;
        }
        if (request == SUMUP_CHECKOUT) {
            pendingPayment = null;
            // The authenticated server verifies the SDK's transaction code against the saved sale.
            returnFromPayment(data == null ? null : data.getStringExtra(SumUpAPI.Response.TX_CODE));
            int code = data == null ? -1 : data.getIntExtra(SumUpAPI.Response.RESULT_CODE, -1);
            if (code == SumUpAPI.Response.ResultCode.ERROR_PERMISSION_DENIED
                    || code == SumUpAPI.Response.ResultCode.ERROR_CARD_READER_SETTINGS_OFF) {
                toast("Check Bluetooth and the POS app’s nearby-device permissions. The till is checking the sale with SumUp.");
            } else toast("Checking the card payment with SumUp.");
            return;
        }
        if (request == PICK_FILE && fileCallback != null) {
            Uri[] files = WebChromeClient.FileChooserParams.parseResult(result, data);
            if (files != null) {
                for (Uri file : files) {
                    if (file == null || !"content".equalsIgnoreCase(file.getScheme())) {
                        files = null;
                        toast("Please choose a file using your phone's file picker.");
                        break;
                    }
                }
            }
            fileCallback.onReceiveValue(files); fileCallback = null;
        }
    }
    @Override protected void onSaveInstanceState(Bundle state) {
        web.saveState(state);
        if (pendingPayment != null) state.putString("pendingPayment", pendingPayment.toString());
        state.putString("pendingSale", pendingSale);
        if (PortalPolicy.browserAuthenticationPage(lastBrowserAuthUrl)) state.putString("lastBrowserAuthUrl", lastBrowserAuthUrl);
        super.onSaveInstanceState(state);
    }
    @Override protected void onPause() { web.onPause(); CookieManager.getInstance().flush(); super.onPause(); }
    @Override protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
            if (updater != null) updater.check(false);
            if (StaffWidgetPolicy.canRefresh(web.getUrl())) StaffWidgetSync.refresh(this, false, null);
        }
    }
    @Override protected void onDestroy() {
        if (fileCallback != null) fileCallback.onReceiveValue(null);
        if (updater != null) updater.close();
        web.destroy(); super.onDestroy();
    }
}
