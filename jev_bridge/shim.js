(() => {
  let promoted = 0, named = 0;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const inputs = document.querySelectorAll('input[type=radio],input[type=checkbox]');
  for (const input of inputs) {
    const r = input.getBoundingClientRect();
    const hidden = r.width < 4 || r.height < 4;
    let host = (input.labels && input.labels[0]) || input.closest('label');
    if (!host && input.id) {
      try { host = document.querySelector('label[for="' + CSS.escape(input.id) + '"]'); } catch (e) { host = null; }
    }
    if (!host) {
      let p = input.parentElement;
      while (p && p !== document.body) {
        const pr = p.getBoundingClientRect();
        if (pr.width >= 8 && pr.height >= 8 && clean(p.innerText).length) { host = p; break; }
        p = p.parentElement;
      }
    }
    const explicit = input.getAttribute('aria-label') || input.getAttribute('title') || '';
    const text = (explicit || (host ? clean(host.innerText) : '')).slice(0, 90);
    if (!explicit && text) {
      input.setAttribute('aria-label', text);
      named++;
    }
    const checked = input.checked ? 'true' : 'false';
    if (input.getAttribute('aria-checked') !== checked) input.setAttribute('aria-checked', checked);
    if (hidden && host) {
      const role = input.type === 'checkbox' ? 'checkbox' : 'radio';
      if (!host.getAttribute('role')) host.setAttribute('role', role);
      if (host.getAttribute('aria-checked') !== checked) host.setAttribute('aria-checked', checked);
      if (text && !host.getAttribute('aria-label')) host.setAttribute('aria-label', text);
      const key = input.id || input.name || '';
      if (host.getAttribute('data-jev-input') !== key) host.setAttribute('data-jev-input', key);
      promoted++;
    }
  }
  return {promoted, named};
})()
