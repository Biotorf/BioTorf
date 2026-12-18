(() => {
  const root = document.documentElement;
  const preference = matchMedia('(prefers-color-scheme: dark)');
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const keys = {
    mode: ['biotorf.theme', 'system', 'light', 'dark'],
    accent: ['biotorf.theme.accent', 'green', 'violet', 'blue', 'amber', 'rose'],
    corners: ['biotorf.appearance.corners', 'rounded', 'soft', 'square'],
    density: ['biotorf.appearance.density', 'standard', 'compact', 'spacious'],
    text: ['biotorf.appearance.text', 'standard', 'large'],
    stripes: ['biotorf.appearance.stripes', 'standard', 'striped'],
    motion: ['biotorf.appearance.motion', 'system', 'reduced'],
  };
  const settings = {};
  function restore(name) {
    const [key, fallback, ...options] = keys[name];
    let stored;
    try { stored = localStorage.getItem(key); } catch { /* Storage is optional. */ }
    settings[name] = options.includes(stored) ? stored : fallback;
  }

  function apply() {
    Object.assign(root.dataset, settings);
    const theme = settings.mode === 'system' ? (preference.matches ? 'dark' : 'light') : settings.mode;
    root.dataset.theme = theme;
    root.style.colorScheme = theme;
    themeColor?.setAttribute('content', theme === 'dark' ? '#121317' : '#f1f6f2');
    window.dispatchEvent(new CustomEvent('biotorf:appearance-changed', { detail: { ...settings } }));
  }

  window.addEventListener('biotorf:set-appearance', ({ detail }) => {
    for (const [name, [key, ...options]] of Object.entries(keys)) {
      if (!options.includes(detail?.[name])) continue;
      settings[name] = detail[name];
      try { localStorage.setItem(key, settings[name]); } catch { /* Storage is optional. */ }
    }
    apply();
  });
  window.addEventListener('storage', ({ key }) => {
    for (const name of Object.keys(keys)) {
      if (key === null || key === keys[name][0]) restore(name);
    }
    apply();
  });
  preference.addEventListener('change', () => { if (settings.mode === 'system') apply(); });
  Object.keys(keys).forEach(restore);
  apply();
})();
