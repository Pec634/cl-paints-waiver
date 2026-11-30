(() => {
  const decode = value => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), char => char.charCodeAt(0));
  const encode = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');

  document.querySelectorAll('[data-passkey-action]').forEach(button => {
    const appBrowser = /CLPaintsBrowserAuth\/1/.test(navigator.userAgent);
    if (button.dataset.passkeyReady) return;
    button.dataset.passkeyReady = 'true';
    const container = button.closest('[data-passkey-controls]');
    const status = container.querySelector('[data-passkey-status]');
    if (!appBrowser && (!window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials)) {
      status.textContent = 'Passkeys need a supported browser over HTTPS. Update your browser or Android System WebView, or use your usual sign-in.';
      return;
    }
    button.hidden = false;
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
    button.addEventListener('click', async () => {
      let stage = 'requesting options';
      container.querySelector('[data-passkey-error-details]')?.remove();
      button.disabled = true;
      status.textContent = 'Follow the prompt on your device.';
      try {
        if (appBrowser) {
          status.textContent = 'Opening secure browser sign-in…';
          if (button.dataset.operation === 'enrol') location.assign(button.dataset.browserSetup);
          else {
            const packageName = navigator.userAgent.match(/CLPaintsPackage\/([a-zA-Z0-9.]+)/)?.[1] || 'com.clpaints.client.preview';
            const {next} = await post(button.dataset.browserStart, {role:button.dataset.role, package:packageName});
            location.assign(next);
          }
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
        const {next} = await post(button.dataset.finish, {credential: data, name: container.querySelector('[name="passkey_name"]')?.value});
        location.assign(next);
      } catch (error) {
        status.textContent = error.name === 'NotAllowedError' ? 'No passkey was confirmed. Try again or use your usual sign-in.' :
          error.name === 'NotReadableError' || /credential manager/i.test(error.message || '') ? 'Android Credential Manager could not finish. Update Android System WebView and Google Play services, check that Google Password Manager is enabled, then try again. Your usual sign-in still works.' :
          error.name === 'InvalidStateError' ? 'This passkey is already registered. You can sign in with it.' :
          error.name === 'SecurityError' ? 'This passkey does not belong to this portal address. Use your usual sign-in and add a passkey here.' : error.message;
        let details = container.querySelector('[data-passkey-error-details]');
        if (!details) {
          details = document.createElement('details'); details.dataset.passkeyErrorDetails = '';
          const summary = document.createElement('summary'); summary.textContent = 'Error details';
          details.append(summary, document.createElement('p')); container.append(details);
        }
        // Never include credential IDs, challenges, public keys or account data.
        details.querySelector('p').textContent = `${error.name || 'Error'} while ${stage}. Portal: ${location.origin}`;
      } finally {
        button.disabled = false;
      }
    });
  });
})();
