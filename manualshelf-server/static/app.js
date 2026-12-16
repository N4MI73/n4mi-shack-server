'use strict';
const $ = id => document.getElementById(id);

// Build elements from plain values: text from the catalog never becomes HTML.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (k in node) node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter(c => c != null && c !== ''));
  return node;
}

const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* storage blocked */ } },
};

// ── State: filters live in the address, so Back from a manual restores them ──
const url = new URLSearchParams(location.search);
const state = {
  q: url.get('q') || '', view: url.get('view') || 'all', category: url.get('category') || '',
  make: url.get('make') || '', tag: url.get('tag') || '',
  sort: store.get('ms-sort') || 'title', layout: store.get('ms-layout') || 'grid',
};
let all = [];        // every manual, for the sidebar counts
let found = null;    // search results, or null when not searching
let editing = null;

function saveState() {
  const p = new URLSearchParams();
  for (const k of ['q', 'category', 'make', 'tag']) if (state[k]) p.set(k, state[k]);
  if (state.view !== 'all') p.set('view', state.view);
  history.replaceState(null, '', p.size ? '?' + p : location.pathname);
  store.set('ms-sort', state.sort);
  store.set('ms-layout', state.layout);
}

async function api(path, options) {
  const r = await fetch(path, options);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Server error ${r.status}`);
  return data;
}
const send = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

let toastTimer;
function toast(text) {
  $('toast').textContent = text;
  $('toast').classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('toast').classList.remove('show'), 3500);
}

// ── Loading ──────────────────────────────────────────────
let request = 0;
async function load() {
  const mine = ++request, q = state.q.trim();
  try {
    const [list, hits] = await Promise.all([
      api('/api/manuals'), q ? api('/api/manuals?q=' + encodeURIComponent(q)) : null]);
    if (mine !== request) return;         // a newer search has replaced this one
    all = list; found = hits;
    render();
  } catch (e) {
    if (mine === request) showNotice(`Can't reach the server. ${e.message}`);
  }
}

function showNotice(text) { $('notice').textContent = text; $('notice').hidden = !text; }

async function loadStatus() {
  try {
    const s = await api('/api/status');
    const parts = [];
    if (s.message && !s.library_ok) parts.push(s.message + '. Tags and details are safe.');
    if (s.waiting) parts.push(`${s.waiting} file${s.waiting > 1 ? 's are' : ' is'} still copying.`);
    for (const p of s.problems) parts.push(`${p.file}: ${p.reason.toLowerCase()}.`);
    showNotice(s.last_scan ? parts.join(' ') : 'Reading the manuals for the first time…');
    return s;
  } catch { showNotice("Can't reach the server."); return null; }
}

// ── Drawing ──────────────────────────────────────────────
const tagsOf = m => m.tags.split(',').map(t => t.trim()).filter(Boolean);
const size = b => b < 1048576 ? Math.round(b / 1024) + ' KB' : (b / 1048576).toFixed(1) + ' MB';
const unique = values => [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b));

function visible() {
  let list = (found || all).filter(m =>
    (state.view !== 'fav' || m.favorite) && (state.view !== 'recent' || m.last_opened) &&
    (!state.category || m.category === state.category) && (!state.make || m.make === state.make) &&
    (!state.tag || tagsOf(m).includes(state.tag)));
  const sort = state.view === 'recent' ? 'recent' : state.sort;
  const by = {
    title: (a, b) => a.title.localeCompare(b.title, undefined, { numeric: true }),
    recent: (a, b) => b.last_opened.localeCompare(a.last_opened),
    opens: (a, b) => b.open_count - a.open_count,
    added: (a, b) => b.added_at.localeCompare(a.added_at),
  };
  list.sort((a, b) => (found ? b.in_details - a.in_details : 0) || by[sort](a, b) || by.title(a, b));
  return list;
}

function filterButton(label, count, pressed, onclick) {
  return el('button', { type: 'button', 'aria-pressed': String(pressed), onclick }, label,
    count == null ? null : el('span', {}, String(count)));
}
function change(patch) { Object.assign(state, patch); saveState(); render(); }

function render() {
  const clear = { category: '', tag: '', make: '' };
  $('views').replaceChildren(
    filterButton('All manuals', all.length, state.view === 'all' && !state.category && !state.tag, () => change({ view: 'all', ...clear })),
    filterButton('Favorites', all.filter(m => m.favorite).length, state.view === 'fav', () => change({ view: 'fav', ...clear })),
    filterButton('Recently opened', all.filter(m => m.last_opened).length, state.view === 'recent', () => change({ view: 'recent', ...clear })));
  $('categories').replaceChildren(...unique(all.map(m => m.category)).map(c =>
    filterButton(c, all.filter(m => m.category === c).length, state.category === c,
      () => change({ view: 'all', category: state.category === c ? '' : c }))));
  $('tags').replaceChildren(...unique(all.flatMap(tagsOf)).map(t =>
    filterButton(t, null, state.tag === t, () => change({ tag: state.tag === t ? '' : t }))));

  const makes = unique(all.map(m => m.make));
  $('make').replaceChildren(new Option('All makes', ''), ...makes.map(m => new Option(m, m)));
  $('make').value = makes.includes(state.make) ? state.make : '';
  $('sort').value = state.sort;
  $('layout').textContent = state.layout === 'grid' ? 'List' : 'Covers';

  const list = visible();
  $('count').textContent = list.length + (list.length === 1 ? ' manual' : ' manuals');
  if (list.length) {
    $('results').replaceChildren(el('div', { className: state.layout === 'list' ? 'list' : 'grid' }, ...list.map(item)));
  } else {
    const [head, text] = !all.length
      ? ['No manuals yet', 'Copy PDFs into the Manuals folder. They appear here within a few minutes, or choose Scan now.']
      : state.q ? ['No matches', 'Try fewer words, or clear the filters.'] : ['Nothing here', 'Choose All manuals to see everything.'];
    $('results').replaceChildren(el('div', { className: 'empty' }, el('h3', {}, head), el('p', {}, text)));
  }
}

function item(m) {
  // A search that only matched inside the manual opens it at the first match.
  const first = m.pages && m.pages.length && !m.in_details ? `?page=${m.pages[0]}` : '';
  const href = `/read/${m.id}${first}`;
  const cover = m.cover ? el('img', { src: m.cover, alt: '', loading: 'lazy' }) : el('div', { className: 'none' }, 'PDF');
  const pages = m.page_hits ? el('div', { className: 'pages' }, 'Page',
    ...m.pages.map(p => el('a', { href: `/read/${m.id}?page=${p}`, 'aria-label': `Open at page ${p}` }, String(p))),
    m.page_hits > m.pages.length ? `+${m.page_hits - m.pages.length} more` : null) : null;
  const star = el('button', {
    type: 'button', className: 'star', 'aria-pressed': String(m.favorite), 'aria-label': `Favorite ${m.title}`,
    onclick: () => update(m, { favorite: !m.favorite }),
  }, m.favorite ? '★' : '☆');
  return el('article', { className: 'item' },
    el('a', { className: 'cover', href, tabIndex: -1, 'aria-hidden': 'true' }, cover),
    el('div', { className: 'info' },
      el('a', { className: 'title', href }, m.title),
      el('div', { className: 'meta' }, [m.make, m.model].filter(Boolean).join(' '),
        m.make || m.model ? el('br') : null, `${m.page_count} pp · ${size(m.file_size)}`),
      m.description ? el('div', { className: 'desc' }, m.description) : null, pages),
    el('div', { className: 'foot' }, star,
      el('button', { type: 'button', 'aria-label': `Edit ${m.title}`, onclick: () => edit(m) }, 'Edit')));
}

// ── Changes ──────────────────────────────────────────────
async function update(m, changes) {
  try {
    const saved = await api(`/api/manuals/${m.id}`, send('PATCH', changes));
    for (const list of [all, found || []]) {
      const i = list.findIndex(x => x.id === m.id);
      if (i >= 0) list[i] = { ...list[i], ...saved };
    }
    render();
    return true;
  } catch (e) { toast(`Not saved. ${e.message}`); return false; }
}

function edit(m) {
  editing = m;
  const f = $('editForm').elements;
  for (const k of ['title', 'make', 'model', 'category', 'tags', 'description']) f[k].value = m[k];
  $('editFile').textContent = `${m.rel_path} · opened ${m.open_count} time${m.open_count === 1 ? '' : 's'}`;
  $('download').href = `/pdf/${m.id}/manual.pdf?download=1`;
  $('makeList').replaceChildren(...unique(all.map(x => x.make)).map(v => new Option(v)));
  $('categoryList').replaceChildren(...unique(all.map(x => x.category)).map(v => new Option(v)));
  $('editor').showModal();
}
$('cancel').onclick = () => $('editor').close();
$('editForm').onsubmit = async e => {
  e.preventDefault();                       // stay open if the save fails
  const changes = Object.fromEntries(new FormData(e.target));
  if (await update(editing, changes)) { $('editor').close(); toast('Saved'); }
};

// ── Controls ─────────────────────────────────────────────
let searchTimer;
$('search').value = state.q;
$('search').oninput = e => {
  state.q = e.target.value;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { saveState(); load(); }, 250);
};
$('make').onchange = e => change({ make: e.target.value });
$('sort').onchange = e => change({ sort: e.target.value });
$('layout').onclick = () => change({ layout: state.layout === 'grid' ? 'list' : 'grid' });

function themeLabel() { $('theme').textContent = document.documentElement.dataset.theme === 'light' ? 'Dark' : 'Light'; }
$('theme').onclick = () => {
  const light = document.documentElement.dataset.theme !== 'light';
  if (light) document.documentElement.dataset.theme = 'light'; else delete document.documentElement.dataset.theme;
  store.set('ms-theme', light ? 'light' : 'dark');
  themeLabel();
};

$('scan').onclick = async () => {
  $('scan').disabled = true; $('scan').textContent = 'Scanning…';
  const before = new Set(all.map(m => m.id));
  try {
    await api('/api/scan', send('POST', {}));
    await load();
    const s = await loadStatus();
    const added = all.filter(m => !before.has(m.id)).length;
    toast(added ? `${added} new manual${added > 1 ? 's' : ''}` : s && s.waiting ? 'Still copying. Will check again shortly.' : 'No new manuals');
  } catch (e) { toast(`Scan failed. ${e.message}`); }
  $('scan').disabled = false; $('scan').textContent = 'Scan now';
};

// Keep going while the first scan runs; otherwise refresh when the page is shown again.
async function poll() {
  const s = await loadStatus();
  if (!s || s.scanning || s.waiting || !s.last_scan) { if (s) await load(); setTimeout(poll, 4000); }
}
addEventListener('pageshow', e => { if (e.persisted) { load(); poll(); } });

themeLabel();
load();
poll();
