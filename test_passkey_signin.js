/* Run with node test_passkey_signin.js. The same checks can run in a V8 isolate. */
async function runPasskeySignInTests(source, decode = atob, encode = btoa) {
    const load = new Function('window', 'document', 'navigator', 'location', 'fetch', 'atob', 'btoa', source);
    const assert = (value, message) => { if (!value) throw new Error(message); };
    const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };

    function setup({autoPrompt = false, legacyApp = false, app = false, pos = false, cancel = false, secure = true, returnLink} = {}) {
        const calls = [];
        const alternative = {open: false};
        const status = {textContent: ''};
        const controls = {
            closest: () => ({querySelector: () => autoPrompt ? null : alternative}),
            querySelector: selector => selector === '[data-passkey-status]' ? status : null
        };
        const button = {
            hidden: true,
            disabled: false,
            dataset: {start: '/start', finish: '/finish', operation: 'signin', role: 'owner',
                browserStart: '/auth/app/begin', csrf: 'test-token'},
            closest: () => controls,
            hasAttribute: name => (autoPrompt && name === 'data-passkey-auto') || (pos && name === 'data-passkey-pos-browser'),
            addEventListener: (event, listener) => { if (event === 'click') button.click = listener; }
        };
        const listeners = {};
        const document = {
            visibilityState: autoPrompt ? 'hidden' : 'visible',
            querySelector: () => returnLink || null,
            querySelectorAll: () => returnLink ? [] : [button],
            addEventListener: (event, listener) => { listeners[event] = listener; },
            removeEventListener: event => { delete listeners[event]; }
        };
        const bytes = new Uint8Array([1, 2]).buffer;
        const navigator = {
            userAgent: legacyApp ? 'Android CLPaintsBrowserAuth/1' : app ? 'Android CLPaintsAndroid/0.3.3' : 'Android Chrome',
            credentials: {get: async ({publicKey}) => {
                calls.push('device');
                assert(publicKey.challenge instanceof Uint8Array, 'Challenge converted for WebAuthn');
                if (cancel) throw Object.assign(new Error('Cancelled'), {name: 'NotAllowedError'});
                return {id: 'AQI', rawId: bytes, type: 'public-key',
                    response: {clientDataJSON: bytes, authenticatorData: bytes, signature: bytes, userHandle: bytes}};
            }}
        };
        const location = {
            assign: url => calls.push(`navigate:${url}`),
            replace: url => calls.push(`replace:${url}`)
        };
        const fetch = async (url, options) => {
            calls.push(url);
            assert(options.headers['X-Passkey-CSRF'] === 'test-token', 'Ceremony sends the CSRF token');
            const result = url === '/start' ? {options: {challenge: 'AQI'}} :
                {next: url === '/finish' ? '/signed-in' : '/browser'};
            return {ok: true, json: async () => result};
        };
        load({isSecureContext: secure, PublicKeyCredential: function () {}}, document, navigator,
            location, fetch, decode, encode);
        const show = () => {
            document.visibilityState = 'visible';
            listeners.visibilitychange?.();
        };
        return {calls, alternative, status, button, show};
    }

    const web = setup();
    assert(!web.button.hidden && web.calls.length === 0, 'Regular web sign-in waits for one click');
    await web.button.click();
    assert(web.calls.join(' ') === '/start device /finish replace:/signed-in', 'One click prompts and signs in');

    const app = setup({app: true});
    await app.button.click();
    assert(app.calls.join(' ') === '/start device /finish replace:/signed-in', 'Android signs in on the current screen');
    const pos = setup({pos: true, secure: false});
    assert(!pos.button.hidden && pos.calls.length === 0, 'POS offers browser sign-in without needing WebView credentials');
    await pos.button.click();
    assert(pos.calls.join(' ') === '/auth/app/begin navigate:/browser', 'POS starts a secure browser ticket, not a WebView WebAuthn ceremony');
    assert(pos.alternative.open && !pos.button.disabled && pos.status.textContent.includes('cancel'), 'Cancellation leaves the POS alternative and retry accessible');
    const legacy = setup({legacyApp: true});
    assert(legacy.button.hidden && legacy.alternative.open && legacy.calls.length === 0, 'Old app builds show the alternative without opening a browser');

    const browser = setup({autoPrompt: true});
    assert(browser.button.hidden && browser.calls.length === 0, 'Secure tab waits until it is visible');
    browser.show();
    browser.show();
    await flush();
    assert(browser.calls.join(' ') === '/start device /finish replace:/signed-in', 'The secure tab prompts once without a second tap');

    const cancelled = setup({autoPrompt: true, cancel: true});
    cancelled.show();
    await flush();
    assert(!cancelled.button.hidden && !cancelled.button.disabled, 'Cancellation reveals a single retry');
    const cancelledWeb = setup({cancel: true});
    await cancelledWeb.button.click();
    assert(cancelledWeb.alternative.open, 'Cancellation opens the alternative sign-in on regular portal pages');

    const unsupported = setup({secure: false});
    assert(unsupported.button.hidden && unsupported.alternative.open, 'Unsupported browsers open the alternative sign-in');

    const appReturn = setup({returnLink: {dataset: {passkeyAppReturn: 'intent://passkey'}}});
    assert(appReturn.calls.join(' ') === 'replace:intent://passkey', 'Android Custom Tab attempts to return automatically');
}

if (typeof require === 'function' && require.main === module) {
    const fs = require('node:fs');
    const path = require('node:path');
    runPasskeySignInTests(fs.readFileSync(path.join(__dirname, 'static', 'portal-passkeys.js'), 'utf8'))
        .then(() => console.log('Passkey sign-in checks passed.'))
        .catch(error => { console.error(error); process.exitCode = 1; });
}
