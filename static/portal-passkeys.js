(() => {
  const decode = value => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), char => char.charCodeAt(0));
  const encode = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
  const appReturn = document.querySelector('[data-passkey-app-return]');
  if (appReturn && /\bAndroid\b/.test(navigator.userAgent)) {
    // Auth Tab returns before rendering this page. Attempt the return in older Custom Tabs too.
    location.replace(appReturn.dataset.passkeyAppReturn || appReturn.href);
  }

  document.querySelectorAll('[data-passkey-action]').forEach(button => {
    const legacyApp = /CLPaintsBrowserAuth\/1/.test(navigator.userAgent);
    if (button.dataset.passkeyReady) return;
    button.dataset.passkeyReady = 'true';
    const container = button.closest('[data-passkey-controls]');
    const status = container.querySelector('[data-passkey-status]');
    const alternative = container.closest('section')?.querySelector('[data-passkey-alternative]');
    const posBrowser = button.hasAttribute('data-passkey-pos-browser');
    const browserSetup = legacyApp && button.dataset.operation === 'enrol';
    const autoPrompt = button.hasAttribute('data-passkey-auto');
    if (!posBrowser && !browserSetup && (legacyApp || !window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials)) {
      if (alternative) alternative.open = true;
      status.textContent = legacyApp ? 'Update the CL Paints app to sign in with a passkey.' : 'Passkey sign-in is unavailable on this device.';
      return;
    }
    button.hidden = autoPrompt;
    async function post(url, body) {
      const response = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin', cache: 'no-store',
        headers: {'Content-Type': 'application/json', 'X-Passkey-CSRF': button.dataset.csrf},
        body: JSON.stringify(body)
      });
      const data = await response.json().catch(() => ({}));
      if (response.redirected || !response.ok) throw new Error(data.error || 'Passkey sign-in is unavailable. Use your usual sign-in and try again.');
      return data;
    }
    async function authenticate() {
      if (button.disabled) return;
      let stage = 'requesting options';
      container.querySelector('[data-passkey-error-details]')?.remove();
      button.disabled = true;
      status.textContent = 'Follow the prompt on your device.';
      try {
        if (browserSetup) {
          location.assign(button.dataset.browserSetup);
          return;
        }
        if (posBrowser) {
          const {next} = await post(button.dataset.browserStart, {role: button.dataset.role, screen: button.dataset.passkeyScreen});
          if (!next) throw new Error('Could not open secure passkey sign-in.');
          if (alternative) alternative.open = true;
          status.textContent = 'Complete the secure browser prompt, or use your usual sign-in if you cancel.';
          location.assign(next);
          return;
        }
        const {options} = await post(button.dataset.start, {});
        const enrol = button.dataset.operation === 'enrol';
        options.challenge = decode(options.challenge);
        if (enrol) options.user.id = decode(options.user.id);
        for (const descriptor of options.allowCredentials || options.excludeCredentials || []) descriptor.id = decode(descriptor.id);
        stage = enrol ? 'saving passkey on device' : 'reading passkey from device';
        const credential = await navigator.credentials[enrol ? 'create' : 'get']({publicKey: options});
        if (!credential) throw new Error('No passkey was selected.');
        const response = credential.response;
        const fields = enrol ? ['clientDataJSON', 'attestationObject'] :
            ['clientDataJSON', 'authenticatorData', 'signature', 'userHandle'];
        const data = {
          id: credential.id, rawId: encode(credential.rawId), type: credential.type,
          response: Object.fromEntries(fields.map(field => [field, response[field] ? encode(response[field]) : null]))
        };
        if (enrol && response.getTransports) data.response.transports = response.getTransports();
        stage = 'verifying with portal';
        const {next} = await post(button.dataset.finish, {credential: data, name: container.querySelector('[name="passkey_name"]')?.value, screen:button.dataset.passkeyScreen});
        if (!enrol) location.replace(next);
        else location.assign(next);
      } catch (error) {
        button.hidden = false;
        const noPasskey = ['AbortError', 'NotAllowedError'].includes(error.name);
        if (alternative) alternative.open = true;
        status.textContent = noPasskey ? 'No passkey was confirmed. Try again or use your usual sign-in.' :
          error.name === 'NotReadableError' || /credential manager/i.test(error.message || '') ? 'Android Credential Manager could not finish. Update Android System WebView and Google Play services, check that Google Password Manager is enabled, then try again. Your usual sign-in still works.' :
          error.name === 'InvalidStateError' ? 'This passkey is already registered. You can sign in with it.' :
          error.name === 'SecurityError' ? 'This passkey does not belong to this portal address. Use your usual sign-in and add a passkey here.' : error.message;
        if (!noPasskey) {
          const details = document.createElement('details'); details.dataset.passkeyErrorDetails = '';
          const summary = document.createElement('summary'); summary.textContent = 'Error details';
          details.append(summary, document.createElement('p')); container.append(details);
          details.querySelector('p').textContent = `${error.name || 'Error'} while ${stage}. Portal: ${location.origin}`;
        }
      } finally {
        button.disabled = false;
      }
    }

    button.addEventListener('click', authenticate);
    if (autoPrompt) {
      // The app already received a tap. Start one attempt when the secure tab is in view.
      function promptWhenVisible() {
        if (document.visibilityState !== 'visible') return;
        document.removeEventListener('visibilitychange', promptWhenVisible);
        authenticate();
      }
      document.addEventListener('visibilitychange', promptWhenVisible);
      promptWhenVisible();
    }
  });
})();
