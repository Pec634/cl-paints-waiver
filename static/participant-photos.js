(() => {
  function initialize() {
    document.querySelectorAll('[data-participant-photo]').forEach(control => {
      if (control.dataset.initialized) return;
      control.dataset.initialized = 'true';
      const dialog = control.querySelector('dialog');
      const form = control.querySelector('[data-photo-form]');
      // The hidden field named "action" shadows HTMLFormElement.action in browsers.
      // Read the form's actual URL attribute instead of the named form control.
      const uploadUrl = form.getAttribute('action');
      const input = control.querySelector('[data-photo-input]');
      const limitMb = Number(input.dataset.photoLimitMb);
      const camera = control.querySelector('[data-photo-camera-input]');
      const preview = control.querySelector('[data-photo-preview]');
      const status = control.querySelector('[data-photo-status]');
      const save = control.querySelector('[data-photo-save]');
      const saveLabel = save.textContent;
      const opener = control.querySelector('[data-photo-open]');
      let previewUrl;
      let saving = false;
      let capturedFile;
      function clearPreview() {
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = null;
        preview.removeAttribute('src');
        preview.hidden = true;
      }
      function selected() {
        clearPreview();
        input.setCustomValidity('');
        input.required = !capturedFile;
        const file = capturedFile || input.files[0];
        if (!file) { status.textContent = ''; return; }
        if (file.size > limitMb * 1_000_000) {
          input.setCustomValidity(`Choose a photograph up to ${limitMb} MB.`);
          status.textContent = input.validationMessage;
          return;
        }
        previewUrl = URL.createObjectURL(file);
        preview.src = previewUrl;
        preview.hidden = false;
        status.textContent = `${file.name} selected. Review it, then save.`;
      }
      opener.addEventListener('click', () => {
        if (typeof dialog.showModal !== 'function') {
          location.href = control.querySelector('a').href + '?upload=1';
          return;
        }
        dialog.showModal();
      });
      control.querySelector('[data-photo-close]').addEventListener('click', () => { if (!saving) dialog.close(); });
      dialog.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
      dialog.addEventListener('close', () => {
        form.reset();
        capturedFile = undefined;
        input.required = true;
        clearPreview();
        input.setCustomValidity('');
        status.textContent = '';
        save.disabled = false;
        save.textContent = saveLabel;
        opener.focus();
      });
      control.querySelector('[data-photo-device]').addEventListener('click', () => input.click());
      control.querySelector('[data-photo-camera]').addEventListener('click', () => {
        camera.value = '';
        camera.click();
      });
      camera.addEventListener('change', () => {
        const photo = camera.files[0];
        if (!photo) return;
        try {
          const files = new DataTransfer();
          files.items.add(photo);
          input.files = files.files;
          capturedFile = undefined;
        } catch (_) {
          input.value = '';
          capturedFile = photo;
        }
        selected();
      });
      input.addEventListener('change', () => {
        capturedFile = undefined;
        selected();
      });
      preview.addEventListener('error', () => {
        preview.hidden = true;
        status.textContent = 'A preview is unavailable in this browser. You can still save the photograph.';
      });
      form.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving) return;
        saving = true;
        save.disabled = true;
        save.textContent = 'Saving photo…';
        status.textContent = 'Uploading your photograph. Please keep this page open.';
        let navigating = false;
        try {
          const body = new FormData(form);
          if (capturedFile) body.set('image', capturedFile, capturedFile.name);
          const response = await fetch(uploadUrl, {
            method: 'POST', body, headers: {Accept: 'application/json'}
          });
          if (response.redirected || response.status === 401) {
            status.textContent = 'Your session may have expired. Sign in again before retrying.';
            return;
          }
          if (response.status === 403) {
            status.textContent = 'This staff account does not have permission to upload participant photos. Check your Waivers, participants & photos permission.';
            return;
          }
          const result = response.headers.get('Content-Type')?.includes('application/json') ? await response.json() : {};
          if (response.ok && result.redirect_url) {
            location.assign(result.redirect_url);
            navigating = true;
          } else {
            status.textContent = result.error || (response.status === 413
              ? `Choose a photograph up to ${limitMb} MB.` : 'The photo could not be saved. Please try again.');
          }
        } catch (_) {
          status.textContent = 'The upload could not be confirmed. Check your connection and view photos before retrying.';
        } finally {
          if (!navigating) {
            saving = false;
            save.disabled = false;
            save.textContent = saveLabel;
          }
        }
      });
    });
    document.querySelectorAll('[data-photo-permission-request]').forEach(request => {
      const button = request.querySelector('[data-photo-copy-link]');
      if (!button.hidden) return;
      const link = request.querySelector('[data-photo-permission-link]');
      const status = request.querySelector('[data-photo-copy-status]');
      button.hidden = false;
      button.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(link.value);
          status.textContent = 'Permission link copied.';
        } catch (_) {
          link.focus();
          link.select();
          status.textContent = 'Copy the selected permission link.';
        }
      });
    });
  }
  initialize();
  document.addEventListener('participant-records-refreshed', initialize);
})();
