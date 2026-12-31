(() => {
  const valid = /^(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)$/;
  for (const field of document.currentScript.previousElementSibling.querySelectorAll('[data-founder-tokens]')) {
    let edit;
    function format(knownDigits = false) {
      const value = field.value;
      const digits = value.replaceAll('.', '');
      const integer = digits.replace(/^0+/, '');
      const ok = !value || ((knownDigits || valid.test(value)) && integer && digits.length <= 19 &&
        (integer.length < 19 || integer <= '9223372036854775807'));
      field.setCustomValidity(ok ? '' : (document.documentElement.lang.startsWith('en') ?
        'Enter a positive whole token count.' : 'Introduce una cantidad entera positiva de tokens.'));
      if (!value || digits.length > 19 || !(knownDigits || valid.test(value))) return;
      const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
      if (grouped === value) return;
      let remaining = value.slice(0, field.selectionStart).replaceAll('.', '').length;
      let caret = 0;
      while (remaining && caret < grouped.length) if (grouped[caret++] !== '.') remaining--;
      field.value = grouped;
      field.setSelectionRange(caret, caret);
    }
    format();
    field.addEventListener('beforeinput', event => {
      const start = field.selectionStart, end = field.selectionEnd;
      const value = field.value;
      const back = event.inputType === 'deleteContentBackward' && value[start - 1] === '.';
      const forward = event.inputType === 'deleteContentForward' && value[end] === '.';
      if (event.cancelable && start === end && (back || forward) && valid.test(value)) {
        event.preventDefault();
        field.setRangeText('', back ? start - 2 : start, back ? end : end + 2, 'start');
        edit = true;
        field.dispatchEvent(new Event('input', {bubbles: true}));
        return;
      }
      edit = valid.test(value) && (event.inputType.startsWith('delete') || /^[0-9]+$/.test(event.data ?? event.dataTransfer?.getData('text/plain') ?? ''));
    });
    field.addEventListener('input', () => {
      format(edit && /^[0-9.]+$/.test(field.value));
      edit = false;
    });
  }
})();
