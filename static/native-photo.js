(() => {
  const people = document.getElementById('photo-participants');
  if (!people) return;
  const add = document.getElementById('add-photo-person');
  const template = document.getElementById('photo-person-template');
  const form = people.closest('form');

  function updateRows() {
    const count = people.children.length;
    add.disabled = count >= 20;
    Array.from(people.children).forEach((person, index) => {
      const number = index + 1;
      person.querySelector('legend').textContent = 'Person ' + number;
      person.querySelector('textarea').required = count > 1;
      const remove = person.querySelector('[data-remove-photo-person]');
      remove.hidden = count === 1;
      remove.setAttribute('aria-label', 'Remove person ' + number);
    });
  }

  add.addEventListener('click', () => {
    if (add.disabled) return;
    const person = template.content.firstElementChild.cloneNode(true);
    people.appendChild(person);
    updateRows();
    person.querySelector('[name="participant_name"]').focus();
  });
  people.addEventListener('click', (event) => {
    const remove = event.target.closest('[data-remove-photo-person]');
    if (!remove || people.children.length <= 1) return;
    const row = remove.closest('fieldset');
    const next = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    updateRows();
    next.querySelector('[name="participant_name"]').focus();
  });
  form.addEventListener('submit', () => {
    document.getElementById('photo-participant-data').value = JSON.stringify(
      Array.from(people.children, person => ({
        name: person.querySelector('[name="participant_name"]').value.trim(),
        description: person.querySelector('[name="participant_description"]').value.trim(),
        consent: person.querySelector('[name="participant_consent"]').checked
      }))
    );
  });
  updateRows();
})();
