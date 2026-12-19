document.querySelectorAll('[data-copy-form-link]').forEach(button => {
    button.addEventListener('click', async () => {
        const result = button.closest('article').querySelector('[data-copy-result]');
        try {
            await navigator.clipboard.writeText(button.dataset.copyFormLink);
            result.textContent = 'Public link copied.';
        } catch {
            result.textContent = button.dataset.copyFormLink;
        }
    });
});

const discountForm = document.querySelector('[data-discount-rate]');
if (discountForm) {
    const preview = discountForm.querySelector('[data-discount-preview]');
    const rate = Number(discountForm.dataset.discountRate);
    const money = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});
    const render = () => {
        const {reduction, starts_at: start, ends_at: end} = discountForm.elements;
        const saving = reduction.valueAsNumber;
        if (!reduction.validity.valid) {
            preview.textContent = 'Enter a valid hourly saving to preview the rate.';
            return;
        }
        const lines = [`Discounted hourly rate ${money.format(rate - saving)}.`];
        if (start.value && end.value && end.value <= start.value) {
            lines.push('The offer must end after it starts.');
        } else if (start.value && end.value) {
            lines.push('Applies to requests submitted during the dates above, in UK time.');
            for (const {dataset: offer} of discountForm.querySelectorAll('[data-overlap-title]')) {
                if (offer.start >= end.value || offer.end <= start.value) continue;
                const otherSaving = Number(offer.saving);
                const result = saving > otherSaving ? 'this offer has the larger saving'
                    : saving < otherSaving ? 'the existing offer has the larger saving'
                    : 'both offers give the same hourly rate';
                lines.push(`Overlaps with ${offer.overlapTitle}. During the overlap, ${result}.`);
            }
        }
        preview.textContent = lines.join(' ');
    };
    discountForm.addEventListener('input', render);
    render();
}
