// Runs before the page is drawn, so there is no flash of the wrong theme.
try {
  if (localStorage.getItem('ms-theme') === 'light') document.documentElement.dataset.theme = 'light';
} catch (e) { /* storage blocked: stay dark */ }
