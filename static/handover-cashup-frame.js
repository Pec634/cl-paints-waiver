(() => {
  if (parent === window) return;
  let timer;
  const editedForms = new Set();
  const send = () => {
    clearTimeout(timer);
    timer=setTimeout(() => parent.postMessage({
      type: 'handover-cashup',
      height: Math.ceil(document.body.getBoundingClientRect().height),
      dirty: editedForms.size > 0
    }, location.origin), 100);
  };
  new ResizeObserver(send).observe(document.body);
  for (const form of document.querySelectorAll('form[data-warn-unsaved]')) {
    form.addEventListener('input', () => {
      editedForms.add(form);
      send();
    });
    form.addEventListener('submit', event => {
      if (event.defaultPrevented) return;
      editedForms.delete(form);
      send();
    });
  }
  send();
})();
