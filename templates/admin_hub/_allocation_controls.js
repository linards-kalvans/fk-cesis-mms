    const error = form.querySelector('[data-allocation-error]');
    const summary = form.querySelector('.allocation-summary');
    const currency = new Intl.NumberFormat('lv-LV', {style: 'currency', currency: 'EUR'});
    const available = cents(document.querySelector('[data-d5-remainder]').textContent);
    const lines = Array.from(form.querySelectorAll('[name=document]:enabled'), box => {
      const row = box.closest('tr');
      const amount = row.querySelector('[name=amount]');
      const limit = cents(row.querySelector('[data-d5-capacity]').dataset.d5Capacity);
      row.querySelector('.invoice-description').addEventListener('click', event => {
        if (event.target === event.currentTarget) box.click();
      });
      amount.addEventListener('input', () => {
        box.checked = cents(amount.value) > 0;
        validate(false);
      });
      box.addEventListener('change', () => {
        if (!box.checked) amount.value = '';
        validate(false);
        if (box.checked) amount.focus();
      });
      return {box, amount, limit};
    });

    function cents(value) {
      const match = /^(\d{1,9})(?:[.,](\d{1,2}))?$/.exec(value.trim());
      return match ? Number(match[1]) * 100 + Number((match[2] || '').padEnd(2, '0')) : NaN;
    }

    const remember = form.querySelector('[name=remember]');
    let previousSelection = '';
    let consentRequest = 0;
    function updateConsent() {
      const selected = lines.filter(line => line.box.checked);
      const selection = selected.map(line => line.box.value).join(',');
      if (selection === previousSelection) return;
      previousSelection = selection;
      const current = ++consentRequest;
      remember.checked = false;
      const hint = form.querySelector('[data-payer-selection]');
      hint.textContent = '';
      if (!selected.length) {
        remember.disabled = false;
        return;
      }
      remember.disabled = true;
      if (selected.some(line => line.box.closest('tr').hasAttribute('data-corrected'))) {
        hint.textContent = 'Koriģētam rēķinam maksātāju nevar atcerēties.';
        return;
      }
      // Resolve only selected children through the existing protected search.
      hint.textContent = 'Pārbauda izvēlētos rēķinus…';
      Promise.all(selected.map(async ({box}) => {
        const row = box.closest('tr');
        const name = row.querySelector('[data-suggested-member], [data-search-member]').textContent.trim();
        if (name) return name;
        const data = await invoiceMatches(row.querySelector('b').textContent.trim());
        if (!data.matches[box.value]) throw new Error();
        return data.matches[box.value];
      })).then(names => {
        if (current !== consentRequest) return;
        hint.textContent = [...new Set(names)].join(', ');
        remember.disabled = false;
      }).catch(() => {
        if (current === consentRequest) hint.textContent = 'Neizdevās pārbaudīt bērnu. Atjaunojiet lapu.';
      });
    }

    function validate(submitting) {
      if (remember) updateConsent();
      let total = 0;
      let firstError = '';
      for (const {box, amount, limit} of lines) {
        const value = amount.value.trim();
        const sum = value ? cents(value) : 0;
        let message = '';
        if (!Number.isFinite(sum)) {
          message = 'Ievadiet summu ar ne vairāk kā divām zīmēm aiz komata, piemēram, 25,50.';
        } else if (sum > limit) {
          message = 'Summa pārsniedz rēķina atlikumu.';
        } else if (box.checked && !sum && submitting) {
          message = 'Ievadiet summu vai noņemiet atzīmi.';
        } else if (box.checked && sum) {
          total += sum;
          if (total > available) message = 'Kopsumma pārsniedz nesadalīto atlikumu.';
        }
        amount.setCustomValidity(message);
        amount.setAttribute('aria-invalid', String(Boolean(message)));
        if (message && !firstError) firstError = amount.getAttribute('aria-label') + ' — ' + message;
      }
      if (submitting && !total && !firstError) firstError = 'Ievadiet summu vismaz vienam rēķinam.';
      summary.textContent = total && !firstError
        ? 'Sadalīt: ' + currency.format(total / 100) + ' · Paliks: ' + currency.format((available - total) / 100)
        : '';
      error.textContent = firstError;
      return !firstError;
    }

    form.addEventListener('keydown', event => {
      if (event.key === 'Enter' && event.target.name === 'amount') event.preventDefault();
    });
    form.addEventListener('submit', event => {
      if (!validate(true)) {
        event.preventDefault();
        form.reportValidity();
        error.scrollIntoView({block: 'nearest'});
      }
    });
    // Preserve the server's parallel document and amount lists in DOM order.
    form.addEventListener('formdata', event => {
      event.formData.delete('amount');
      for (const {box, amount} of lines) {
        if (box.checked) event.formData.append('amount', amount.value.trim());
      }
    });
