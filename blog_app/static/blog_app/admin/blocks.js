(() => {
    const groupSelector = '#blocks-group';
    const blockSelector = '.inline-related:not(.empty-form)';
    const imageFields = ['image', 'caption', 'alt_text', 'decorative'];

    function updateFields(block) {
        const kind = block.querySelector('[name$="-kind"]')?.value;
        if (kind === undefined) return;

        for (const field of ['text', ...imageFields]) {
            const row = block.querySelector(`.form-row.field-${field}`);
            if (!row) continue;
            const hasValue = Array.from(row.querySelectorAll('input, textarea')).some((input) =>
                input.type === 'checkbox' ? input.checked : input.value.trim() !== ''
            );
            const relevant = kind && (kind === 'image' ? field !== 'text' : field === 'text');
            row.hidden = !(relevant || hasValue || row.querySelector('a, .errorlist'));
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        const group = document.querySelector(groupSelector);
        if (!group) return;

        group.querySelectorAll(blockSelector).forEach(updateFields);
        group.addEventListener('change', (event) => {
            const block = event.target.closest(blockSelector);
            if (block) updateFields(block);
        });

        group.addEventListener('formset:added', (event) => {
            const block = event.target;
            const position = block.querySelector('[name$="-position"]');
            if (!position) return;
            const occupied = new Set(Array.from(group.querySelectorAll(blockSelector), (row) =>
                Number(row.querySelector('[name$="-position"]')?.value)
            ));
            const max = Number(position.max);
            for (let next = 1; next <= max; next += 1) {
                if (!occupied.has(next)) {
                    position.value = next;
                    break;
                }
            }
            updateFields(block);
        });
    });
})();
