// Adds a link back to the shelf to PDF.js's own toolbar.
(() => {
  const bar = document.getElementById('toolbarViewerLeft');
  if (!bar) return;
  const a = document.createElement('a');
  a.id = 'backToShelf';
  a.textContent = '‹ Shelf';
  a.title = 'Back to ManualShelf Server';
  // Return to the search or filter the manual was opened from. (Not
  // history.back(): the viewer adds its own steps as you move between pages.)
  a.href = '/';
  try {
    const from = new URL(document.referrer);
    if (from.origin === location.origin && from.pathname === '/') a.href = from.href;
  } catch { /* opened directly */ }
  bar.prepend(a);
})();
