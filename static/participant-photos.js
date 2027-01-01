(() => {
  // Keep the server's 15 MB / bounded pixel checks. For large camera
  // originals, reduce to the same dimensions the private gallery stores,
  // on the device before any upload. No original is stored or sent.
  const localLimit = 60_000_000;
  const decodeLimit = 25_000_000;
  const storedDimension = 1600;
  async function prepareUpload(file, limitMb, preview) {
    if (!file) throw new Error('Choose a photograph or take one with your camera.');
    if (file.size > localLimit) throw new Error('This device image is too large to resize safely. Choose a photograph under 60 MB.');
    let image = preview;
    let url;
    try {
      if (!image || !image.complete || !image.naturalWidth) {
        url = URL.createObjectURL(file);
        image = new Image();
        image.src = url;
        try {
          if (typeof image.decode === 'function') await image.decode();
          else await new Promise((resolve, reject) => {
            if (image.complete) return image.naturalWidth ? resolve() : reject(new Error('Preview unavailable'));
            image.onload = resolve; image.onerror = reject;
          });
        } catch (_) {
          // Some Android WebViews cannot preview HEIF. The server supports
          // ordinary HEIF/HEIC directly within its safe decode limit.
          if (file.size <= limitMb * 1_000_000) return file;
          throw new Error('This image format cannot be resized on your device. Choose a JPG image or a smaller photo.');
        }
      }
      const width = image.naturalWidth, height = image.naturalHeight;
      if (!width || !height) return file;
      if (width * height <= decodeLimit && file.size <= limitMb * 1_000_000) return file;
      const scale = Math.min(1, storedDimension / Math.max(width, height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      try {
        const context = canvas.getContext('2d', {alpha:false});
        if (!context) throw new Error('Image resizing unavailable');
        context.fillStyle = '#fff';
        context.fillRect(0, 0, canvas.width, canvas.height);
        // Browser applies embedded orientation when drawing a decoded image;
        // the server still cleans metadata and normalizes JPEG on receipt.
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise((resolve, reject) => {
          canvas.toBlob(result => result ? resolve(result) : reject(new Error('Unable to encode image')), 'image/jpeg', 0.88);
        });
        if (blob.size > limitMb * 1_000_000) throw new Error('Unable to reduce photo size');
        return new File([blob], file.name.replace(/\.[^.]+$/, '') + '.jpg', {type:'image/jpeg'});
      } catch (_) {
        if (file.size <= limitMb * 1_000_000) return file; // bounded JPEG fallback on server
        throw new Error('This device could not resize the photograph. Try a smaller JPG image.');
      } finally {
        canvas.width = canvas.height = 1;
      }
    } finally {
      if (url) URL.revokeObjectURL(url);
    }
  }
  function uploadStatus(response, result, limitMb) {
    if (response.redirected || response.status === 401) return 'Your session may have expired. Sign in again before retrying.';
    if (response.status === 403) return 'This staff account does not have permission to upload participant photos. Check your Waivers, participants & photos permission.';
    return result.error || (response.status === 413 ? 'The resized photo exceeds the upload limit. Choose a smaller photograph.' : 'The photo could not be saved. Please try again.');
  }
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
        if (file.size > localLimit) {
          input.setCustomValidity('Choose a photograph under 60 MB.');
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
        status.textContent = 'Preparing your photograph and resizing if needed. Please keep this page open.';
        let navigating = false;
        try {
          const body = new FormData(form);
          const file = capturedFile || input.files[0];
          let prepared;
          try { prepared = await prepareUpload(file, limitMb, preview); }
          catch (error) { status.textContent = error.message; return; }
          body.set('image', prepared, prepared.name);
          status.textContent = 'Uploading your photograph. Please keep this page open.';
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
            status.textContent = uploadStatus(response, result, limitMb);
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
    document.querySelectorAll('[data-photo-standard]').forEach(form => {
      if (form.dataset.initialized) return;
      form.dataset.initialized = 'true';
      const input = form.querySelector('input[name=image]');
      const status = form.querySelector('[data-photo-status]');
      const save = form.querySelector('button[type=submit]');
      const limitMb = Number(input.dataset.photoLimitMb);
      const label = save.textContent;
      let saving = false;
      form.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving) return;
        saving = true; save.disabled = true; save.textContent = 'Saving photo…';
        status.textContent = 'Preparing your photograph and resizing if needed.';
        let navigating = false;
        try {
          const body = new FormData(form);
          let prepared;
          try { prepared = await prepareUpload(input.files[0], limitMb); }
          catch (error) { status.textContent = error.message; return; }
          body.set('image', prepared, prepared.name);
          status.textContent = 'Uploading your photograph. Please keep this page open.';
          const response = await fetch(form.getAttribute('action'), {method:'POST', body, headers:{Accept:'application/json'}});
          const result = response.headers.get('Content-Type')?.includes('application/json') ? await response.json() : {};
          if (response.ok && result.redirect_url) { location.assign(result.redirect_url); navigating = true; }
          else status.textContent = uploadStatus(response, result, limitMb);
        } catch (_) {
          status.textContent = 'The upload could not be confirmed. Check your connection and view photos before retrying.';
        } finally {
          if (!navigating) { saving = false; save.disabled = false; save.textContent = label; }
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
