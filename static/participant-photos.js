(() => {
  function initialize() {
    document.querySelectorAll('[data-participant-photo]').forEach(control => {
      if (control.dataset.initialized) return;
      control.dataset.initialized = 'true';
      const dialog = control.querySelector('dialog');
      const form = control.querySelector('[data-photo-form]');
      const input = control.querySelector('[data-photo-input]');
      const limitMb = Number(input.dataset.photoLimitMb);
      const camera = control.querySelector('[data-photo-camera-input]');
      const preview = control.querySelector('[data-photo-preview]');
      const status = control.querySelector('[data-photo-status]');
      const save = control.querySelector('[data-photo-save]');
      const saveLabel = save.textContent;
      const opener = control.querySelector('[data-photo-open]');
      let previewUrl;
      function clearPreview() {
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = null;
        preview.removeAttribute('src');
        preview.hidden = true;
      }
      function selected() {
        clearPreview();
        input.setCustomValidity('');
        const file = input.files[0];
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
      control.querySelector('[data-photo-close]').addEventListener('click', () => dialog.close());
      dialog.addEventListener('close', () => {
        form.reset();
        clearPreview();
        input.setCustomValidity('');
        status.textContent = '';
        save.disabled = false;
        save.textContent = saveLabel;
        opener.focus();
      });
      control.querySelector('[data-photo-device]').addEventListener('click', () => input.click());
      control.querySelector('[data-photo-camera]').addEventListener('click', () => camera.click());
      camera.addEventListener('change', () => {
        if (!camera.files.length) return;
        try {
          const files = new DataTransfer();
          files.items.add(camera.files[0]);
          input.files = files.files;
          selected();
        } catch (_) {
          status.textContent = 'Please select your saved photo using Choose from device.';
        }
      });
      input.addEventListener('change', selected);
      preview.addEventListener('error', () => {
        preview.hidden = true;
        status.textContent = 'A preview is unavailable. Save to check the file, or choose a JPG, PNG or WebP photograph.';
      });
      form.addEventListener('submit', () => {
        save.disabled = true;
        save.textContent = 'Saving photo…';
        status.textContent = 'Uploading your photograph. Please keep this page open.';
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
