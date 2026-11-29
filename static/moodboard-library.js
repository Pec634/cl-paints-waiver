(() => {
  const library = document.querySelector('[data-moodboard-library]');
  if (!library || !window.fetch) return;

  const libraryFeedback = library.querySelector('[data-library-feedback]');
  const uploadInput = library.querySelector('input[name="images"]');
  const categories = [...library.querySelectorAll('[data-library-category]')];
  const pending = new WeakSet();

  const showMessages = (feedback, messages) => {
    feedback.replaceChildren(...messages.map(({category, message}) => {
      const line = document.createElement('p');
      line.textContent = message;
      if (category === 'error') line.className = 'booking-admin-error';
      return line;
    }));
  };

  const insertCard = (card, designType) => {
    const category = categories.find(section => section.dataset.libraryCategory === designType);
    const grid = category.querySelector('[data-library-grid]');
    if (card.parentElement === grid) return;
    const before = [...grid.querySelectorAll('[data-library-card]')].find(other =>
      card.dataset.createdAt > other.dataset.createdAt ||
      (card.dataset.createdAt === other.dataset.createdAt && Number(card.dataset.imageId) > Number(other.dataset.imageId))
    );
    grid.insertBefore(card, before || grid.querySelector('[data-library-category-empty]'));
  };

  const updateEmptyStates = () => {
    const empty = !library.querySelector('[data-library-card]');
    library.querySelector('[data-library-empty]').hidden = !empty;
    for (const category of categories) {
      category.hidden = empty;
      category.querySelector('[data-library-category-empty]').hidden = Boolean(category.querySelector('[data-library-card]'));
    }
  };

  const updateImage = (card, form, image) => {
    form.elements.title.value = image.title;
    form.elements.design_type.value = image.design_type;
    const preview = card.querySelector('[data-preview-src]');
    preview.dataset.previewLabel = image.title;
    preview.setAttribute('aria-label', 'Preview ' + image.title);
    preview.querySelector('img').alt = image.title;
    insertCard(card, image.design_type);
  };

  library.addEventListener('submit', async event => {
    const form = event.target;
    const action = form.dataset.libraryAction;
    if (!action || event.defaultPrevented) return;
    event.preventDefault();
    const card = form.closest('[data-library-card]');
    const scope = card || form;
    if (pending.has(scope)) return;

    const body = new FormData(form);
    const feedback = card?.querySelector('[data-library-feedback]') || libraryFeedback;
    const focused = scope.contains(document.activeElement) ? document.activeElement : null;
    const controls = [...scope.querySelectorAll('button:enabled, input:enabled, select:enabled')];
    const originalGrid = card?.parentElement;
    let restoreFocus = focused;

    pending.add(scope);
    scope.setAttribute('aria-busy', 'true');
    controls.forEach(control => { control.disabled = true; });
    const progress = {upload: 'Uploading images…', rename: 'Saving changes…', delete: 'Deleting image…'};
    showMessages(feedback, [{message: progress[action]}]);

    try {
      const response = await fetch(form.action, {method: 'POST', body, headers: {Accept: 'application/json'}});
      const result = await response.json().catch(() => null);
      if (!response.ok || !result?.success) {
        const message = result?.error || (response.status === 413
          ? 'This upload is too large. Select fewer images and try again.'
          : response.redirected ? 'Sign in again before making changes to the image library.'
          : 'The image library change could not be saved.');
        showMessages(feedback, [{category: 'error', message}]);
        return;
      }

      if (action === 'rename') {
        updateImage(card, form, result.image);
      } else if (action === 'delete') {
        const sibling = [card.nextElementSibling, card.previousElementSibling].find(other => other?.matches('[data-library-card]'));
        restoreFocus = focused && (sibling?.querySelector('[data-preview-src]:enabled') || uploadInput);
        card.remove();
      } else {
        const fragment = document.createElement('template');
        for (const image of result.cards) {
          fragment.innerHTML = image.html;
          insertCard(fragment.content.firstElementChild, image.design_type);
        }
        if (result.cards.length) uploadInput.value = '';
      }
      updateEmptyStates();
      showMessages(action === 'delete' ? libraryFeedback : feedback, result.messages);
    } catch {
      showMessages(feedback, [{category: 'error', message: 'The change could not be confirmed. Check your connection and try again.'}]);
    } finally {
      pending.delete(scope);
      controls.forEach(control => { control.disabled = false; });
      scope.removeAttribute('aria-busy');
      if (restoreFocus && (document.activeElement === document.body || scope.contains(document.activeElement))) {
        restoreFocus.focus({preventScroll: originalGrid === card?.parentElement});
      }
    }
  });
})();
