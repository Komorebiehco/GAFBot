(() => {
  'use strict';
  const key = 'gafbot.theme';
  const root = document.documentElement;
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const valid = value => value === 'light' || value === 'dark';
  const read = () => {
    try { const value = localStorage.getItem(key); return valid(value) ? value : null; }
    catch { return null; }
  };
  let preference = read();
  const apply = () => {
    const mode = preference || (system.matches ? 'dark' : 'light');
    root.dataset.theme = mode;
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      button.setAttribute('aria-pressed', String(mode === 'dark'));
      button.title = mode === 'dark' ? '切换到浅色模式' : '切换到深色模式';
    });
  };
  // Runs in the head before stylesheets, preventing an incorrect first paint.
  apply();
  document.addEventListener('click', event => {
    const button = event.target.closest?.('[data-theme-toggle]');
    if (!button || button.disabled) return;
    preference = root.dataset.theme === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(key, preference); } catch { /* Keep this tab usable when storage is blocked. */ }
    apply();
  });
  system.addEventListener('change', () => { if (!preference) apply(); });
  window.addEventListener('storage', event => {
    if (event.key !== key && event.key !== null) return;
    try { if (event.storageArea !== localStorage) return; } catch { return; }
    preference = valid(event.newValue) ? event.newValue : null;
    apply();
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) { preference = read(); apply(); }
  });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', apply, {once: true});
  else apply();
})();
