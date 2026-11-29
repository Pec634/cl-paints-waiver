(() => {
  const dialog = document.getElementById('design-preview');
  if (!dialog) return;
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-preview-src]');
    if (!button) return;
    document.getElementById('design-preview-title').textContent = button.dataset.previewLabel;
    const image = document.getElementById('design-preview-image');
    image.src = button.dataset.previewSrc; image.alt = button.dataset.previewLabel;
    dialog.showModal();
  });
  document.getElementById('close-design-preview').addEventListener('click', () => dialog.close());
})();
