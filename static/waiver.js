(() => {
    const app = document.getElementById('waiverApp');
    const template = document.getElementById('waiver-person-template');
    if (!app || !template) return;

    const steps = [...app.querySelectorAll('.step')];
    const choices = [...app.querySelectorAll('[data-count]')];
    const panels = document.getElementById('participantPanels');
    const dialog = document.getElementById('waiver-remove-people');
    const removalOptions = document.getElementById('waiver-remove-options');
    const confirmRemoval = dialog.querySelector('[data-confirm-removal]');
    const submitError = document.getElementById('waiver-submit-error');
    const detailsStep = panels.closest('.step');
    const participantNote = detailsStep.querySelector('.small-note');
    const liability = document.getElementById('liability');
    const adultFirst = document.getElementById('responsibleFirstName');
    const adultLast = document.getElementById('responsibleLastName');
    const adultEmail = document.getElementById('responsibleEmail');
    const authority = document.getElementById('responsibleAuthority');
    const accuracy = document.getElementById('responsibleAccuracy');
    const signature = document.getElementById('waiverSignature');
    let errorField;
    let submitting = false;
    let removalCandidates = [];
    let peopleToRemove = 0;

    function clearFieldError() {
        if (!errorField) return;
        errorField.removeAttribute('aria-invalid');
        errorField.removeAttribute('aria-describedby');
        document.getElementById('waiver-field-error')?.remove();
        errorField = undefined;
    }

    function showFieldError(field, message) {
        clearFieldError();
        const error = document.createElement('span');
        error.id = 'waiver-field-error';
        error.className = 'booking-admin-error waiver-field-error';
        error.setAttribute('role', 'alert');
        error.textContent = message;
        field.closest('label').after(error);
        field.setAttribute('aria-invalid', 'true');
        field.setAttribute('aria-describedby', error.id);
        errorField = field;
        field.focus();
        return false;
    }

    function showStep(step) {
        clearFieldError();
        steps.forEach((item) => item.classList.toggle('active', item === step));
        step.querySelector('h1').focus();
    }

    function updateParticipants() {
        const count = panels.children.length;
        Array.from(panels.children).forEach((row, index) => {
            row.querySelector('h2').textContent = 'Person ' + (index + 1);
        });
        choices.forEach((choice) => {
            const selected = Number(choice.dataset.count) === count;
            choice.classList.toggle('selected', selected);
            choice.setAttribute('aria-pressed', String(selected));
        });
        participantNote.textContent = count === 1
            ? 'Enter the details of the person being painted.'
            : 'Enter the details of all ' + count + ' people being painted.';
    }

    function changeCount(count) {
        const rows = [...panels.children];
        const difference = count - rows.length;
        if (!difference) return;
        clearFieldError();
        if (difference > 0) {
            for (let index = 0; index < difference; index++) {
                panels.append(template.content.cloneNode(true));
            }
            updateParticipants();
            return;
        }

        const blank = rows.filter(row => [...row.querySelectorAll('[data-field]')].every(field => !field.value.trim()));
        const numberToRemove = -difference;
        if (blank.length >= numberToRemove) {
            blank.slice(-numberToRemove).forEach((row) => row.remove());
            updateParticipants();
            return;
        }

        peopleToRemove = numberToRemove - blank.length;
        removalCandidates = rows.filter(row => !blank.includes(row));
        removalOptions.replaceChildren();
        removalCandidates.forEach((row, index) => {
            const label = document.createElement('label');
            label.className = 'check';
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.value = index;
            const name = [row.querySelector('[data-field="first_name"]').value, row.querySelector('[data-field="last_name"]').value].join(' ').trim();
            label.append(checkbox, name || row.querySelector('h2').textContent);
            removalOptions.append(label);
        });
        confirmRemoval.disabled = true;
        document.getElementById('waiver-remove-instructions').textContent = peopleToRemove === 1
            ? 'Select one person to remove.'
            : 'Select ' + peopleToRemove + ' people to remove.';
        dialog.showModal();
        confirmRemoval.onclick = () => {
            const selected = [...removalOptions.querySelectorAll(':checked')];
            if (selected.length !== peopleToRemove) return;
            blank.forEach((row) => row.remove());
            selected.forEach((checkbox) => removalCandidates[Number(checkbox.value)].remove());
            dialog.close();
            updateParticipants();
            choices.find(choice => Number(choice.dataset.count) === count)?.focus();
        };
    }

    function ageWarning(age) {
        if (age.value.trim() === '' || !Number.isInteger(age.valueAsNumber) || age.valueAsNumber < 0) return '';
        if (age.valueAsNumber < 2) return 'UNDER 2 — not eligible for face painting. Minimum age is 3.';
        if (age.valueAsNumber < 3) return 'UNDER 3 — not eligible for face painting. Minimum age is 3.';
        return '';
    }

    panels.addEventListener('input', event => {
        if (!event.target.matches('[data-field="age"]')) return;
        const warning = event.target.closest('.person-panel').querySelector('[data-age-warning]');
        const message = ageWarning(event.target);
        warning.textContent = message;
        warning.hidden = !message;
        if (message) event.target.setAttribute('aria-invalid', 'true');
        else if (errorField !== event.target) event.target.removeAttribute('aria-invalid');
    });

    panels.addEventListener('change', event => {
        if (!event.target.hasAttribute('data-allergy-choice')) return;
        const row = event.target.closest('.person-panel');
        const status = row.querySelector('[data-field="allergy_status"]');
        const value = event.target.checked ? event.target.dataset.allergyChoice : '';
        row.querySelectorAll('[data-allergy-choice]').forEach(choice => {
            choice.checked = choice.dataset.allergyChoice === value;
        });
        status.value = value;
        const recorded = ['yes','no'].includes(value);
        const details = row.querySelector('[data-field="allergy_details"]');
        row.querySelector('.waiver-allergy-details').hidden = value !== 'yes';
        details.required = value === 'yes';
        if (value !== 'yes') details.value = '';
        row.querySelector('.waiver-allergy-permission').hidden = !recorded;
        row.querySelector('[data-allergy-consent]').checked = false;
        clearFieldError();
    });

    function readParticipants() {
        return [...panels.children].map((row) => {
            const participant = Object.fromEntries([...row.querySelectorAll('[data-field]')].map(
                field => [field.dataset.field, field.value.trim()]
            ));
            participant.age = Number(participant.age);
            participant.allergy_consent = row.querySelector('[data-allergy-consent]').checked;
            return participant;
        });
    }

    function validateDetails() {
        for (const [index, row] of [...panels.children].entries()) {
            const number = index + 1;
            const first = row.querySelector('[data-field="first_name"]');
            const last = row.querySelector('[data-field="last_name"]');
            const age = row.querySelector('[data-field="age"]');
            const gender = row.querySelector('[data-field="gender"]');
            if (!first.value.trim()) return showFieldError(first, 'Enter the first name for person ' + number + '.');
            if (!last.value.trim()) return showFieldError(last, 'Enter the last name for person ' + number + '.');
            if (!Number.isInteger(age.valueAsNumber) || age.valueAsNumber < 3 || age.valueAsNumber > 120) {
                return showFieldError(age, ageWarning(age) || 'Enter a whole-number age from 3 to 120 for person ' + number + '.');
            }
            if (!gender.value) return showFieldError(gender, 'Select the gender for person ' + number + '.');
            const allergy = row.querySelector('[data-field="allergy_status"]');
            const permission = row.querySelector('[data-allergy-consent]');
            if (!allergy.value) return showFieldError(row.querySelector('[data-allergy-choice]'), 'Choose an allergy answer for person ' + number + '.');
            const details = row.querySelector('[data-field="allergy_details"]');
            if (allergy.value === 'yes' && !details.value.trim()) {
                return showFieldError(details, 'Enter the declared allergy for person ' + number + '.');
            }
            if (['yes','no'].includes(allergy.value) && !permission.checked) {
                return showFieldError(permission, 'Consent to record this answer. If you do not wish to record it online, speak to staff privately.');
            }
        }
        if (!adultFirst.value.trim()) return showFieldError(adultFirst, "Enter the responsible adult's first name.");
        if (!adultLast.value.trim()) return showFieldError(adultLast, "Enter the responsible adult's last name.");
        if (!adultEmail.value.trim() || !adultEmail.validity.valid) {
            return showFieldError(adultEmail, 'Enter a valid email address for the responsible adult.');
        }
        if (!authority.checked) return showFieldError(authority, 'Confirm you have authority to sign for the people listed.');
        if (!accuracy.checked) return showFieldError(accuracy, 'Confirm the information provided is accurate.');
        if (!signature.value.trim()) return showFieldError(signature, 'Type your full name to sign the waiver.');
        return true;
    }

    function showSummary(result, data) {
        const adult = [data.responsible_first_name, data.responsible_last_name].join(' ');
        const people = data.participants;
        const fields = {
            summaryReference: result.waiver_reference,
            summaryResponsibleAdult: adult,
            summaryEmail: data.responsible_email,
            summaryPeopleCount: String(people.length),
            summaryCompletedDate: result.signed_date,
            summaryExpiryDate: result.expiry_date
        };
        for (const [id, value] of Object.entries(fields)) {
            if (value) document.getElementById(id).textContent = value;
        }
        const summary = document.getElementById('summaryParticipants');
        const participantNames = document.getElementById('confirmationParticipants');
        summary.replaceChildren();
        participantNames.replaceChildren();
        people.forEach((person, index) => {
            const name = person.first_name + ' ' + person.last_name;
            const participant = name + ' · Age ' + person.age;
            const listItem = document.createElement('li');
            listItem.textContent = participant;
            participantNames.append(listItem);

            const row = document.createElement('div');
            row.className = 'summary-row';
            const label = document.createElement('span');
            label.textContent = 'Person ' + (index + 1);
            const detail = document.createElement('strong');
            detail.textContent = participant;
            row.append(label, detail);
            summary.append(row);
        });
    }

    function showSubmitError(message) {
        submitError.textContent = message;
        submitError.hidden = false;
        submitError.focus();
    }

    async function submitWaiver(button) {
        const fallback = 'We could not submit the waiver. Your answers are still here. Please try again.';
        const headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-CSRF-Token': app.dataset.csrfToken || ''
        };
        if (app.dataset.posWaiverToken) headers['X-Waiver-Token'] = app.dataset.posWaiverToken;
        const data = {
            responsible_first_name: adultFirst.value.trim(),
            responsible_last_name: adultLast.value.trim(),
            responsible_email: adultEmail.value.trim(),
            liability_acknowledged: liability.checked,
            responsible_authority: authority.checked,
            responsible_accuracy: accuracy.checked,
            signature_text: signature.value.trim(),
            marketing_consent: document.getElementById('marketingConsent').checked,
            participants: readParticipants()
        };
        submitError.hidden = true;
        submitting = true;
        button.disabled = true;
        button.setAttribute('aria-busy', 'true');
        try {
            const response = await fetch(app.dataset.submitUrl, {method: 'POST', headers, body: JSON.stringify(data)});
            const result = await response.json();
            if (!response.ok || !result.success) {
                showSubmitError(typeof result.error === 'string' ? result.error : fallback);
                return;
            }
            if (result.kiosk_redirect) {
                window.location.replace(result.kiosk_redirect);
                return;
            }
            showSummary(result, data);
            const returnLink = document.getElementById('posWaiverReturn');
            if (returnLink && result.legacy_waiver_reference) {
                const lookup = new URL(returnLink.href);
                lookup.searchParams.set('q', result.legacy_waiver_reference);
                returnLink.href = lookup;
            }
            const match = document.getElementById('waiver-allergy-match');
            const review = document.getElementById('waiver-allergy-review');
            // Never send the declared condition, name or ingredient list to the till parent.
            // Fall back to a review warning if a successful response omits its classification.
            const level = ['match','review','none'].includes(result.allergy_review) ? result.allergy_review :
                (data.participants.some(person => person.allergy_status !== 'no') ? 'review' : 'none');
            match.hidden = level !== 'match';
            review.hidden = level !== 'review';
            const alert = level === 'match' ? match : level === 'review' ? review : null;
            showStep(steps.at(-1));
            if (alert) alert.focus();
            if (app.hasAttribute('data-pos-waiver-embedded') && window.parent !== window) {
                const notifyTill = () => window.parent.postMessage({
                    type: 'pos-waiver-created',
                    waiverId: result.waiver_id,
                    reference: result.legacy_waiver_reference
                }, window.location.origin);
                if (alert) {
                    // The till normally closes the embedded form on this message.
                    // Leave the warning on screen until the user chooses to return.
                    const next = document.getElementById('posWaiverContinueAfterReview');
                    next.hidden = false;
                    next.addEventListener('click', () => { next.disabled = true; notifyTill(); }, {once: true});
                } else {
                    notifyTill();
                }
            }
        } catch {
            showSubmitError(fallback);
        } finally {
            submitting = false;
            button.disabled = false;
            button.removeAttribute('aria-busy');
        }
    }

    app.querySelector('[data-requires="liability"]').addEventListener('click', () => {
        if (!liability.checked) {
            showFieldError(liability, 'Confirm you have read the terms before continuing.');
            return;
        }
        showStep(detailsStep);
    });
    detailsStep.querySelector('.back').addEventListener('click', () => {
        if (!submitting) showStep(steps[0]);
    });
    detailsStep.querySelector('.next').addEventListener('click', (event) => {
        if (!submitting && validateDetails()) {
            clearFieldError();
            submitWaiver(event.currentTarget);
        }
    });
    app.addEventListener('input', (event) => {
        if (event.target === errorField) clearFieldError();
    });
    choices.forEach(choice => choice.addEventListener('click', () => changeCount(Number(choice.dataset.count))));
    removalOptions.addEventListener('change', () => {
        confirmRemoval.disabled = removalOptions.querySelectorAll(':checked').length !== peopleToRemove;
    });
    dialog.querySelector('[data-cancel-removal]').addEventListener('click', () => dialog.close());
    changeCount(1);
})();
