// Colours, the program window, and the start. Loaded last.
'use strict';

// Colours. The program window (window.py) tells the colours of the device in DEVICE and calls
// `recolour` when they change. A web browser only knows whether the device is light or dark.
const rgb = c => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16));
const blend = (a, b, part) => { const x = rgb(a), y = rgb(b); return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * part).toString(16).padStart(2, '0')).join(''); };
const light = c => { const [r, g, b] = rgb(c).map(v => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (a, b) => { const x = light(a), y = light(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
const poles = back => contrast('#ffffff', back) > contrast('#000000', back) ? '#ffffff' : '#000000';
function readable(c, back, least) { // the same colour, moved only as far as reading needs
  for (let part = 0; part < 1; part += 0.05) { const now = blend(c, poles(back), part); if (contrast(now, back) >= least) return now; }
  return poles(back);
}
function deviceColours(d) {
  const [bg, surface] = light(d.window) < light(d.base) ? [d.window, d.base] : [d.base, d.window], dark = light(surface) < 0.18;
  const raised = dark ? blend(surface, '#ffffff', 0.05) : surface, text = readable(d.text, raised, 7), accent = readable(d.accent, raised, 4.5);
  return [dark, {bg, surface, raised, sunk: blend(bg, surface, 0.4), line: blend(surface, text, 0.17), text, muted: readable(blend(text, surface, 0.32), raised, 4.5), grid: blend(bg, text, 0.06), edge: blend(bg, text, 0.42),
    accent, cta: accent, 'cta-strong': blend(accent, poles(raised), 0.18), hover: blend(raised, text, 0.06), 'accent-strong': blend(accent, poles(raised), 0.18), 'on-accent': contrast(d.onAccent, accent) >= 4.5 ? d.onAccent : poles(accent), 'accent-soft': blend(surface, accent, 0.16)}];
}
let theme = null; // null: the same as the device
function setTheme(name) {
  theme = name === 'light' || name === 'dark' ? name : null;
  const root = document.documentElement, [dark, colours] = !theme && window.DEVICE ? deviceColours(window.DEVICE) : [null, {}];
  for (const k of [...root.style]) if (k.startsWith('--')) root.style.removeProperty(k);
  if (theme || dark !== null) root.dataset.theme = theme || (dark ? 'dark' : 'light'); else delete root.dataset.theme;
  for (const [k, v] of Object.entries(colours)) root.style.setProperty('--' + k, v);
  graph.recolour();
}
const recolour = device => { window.DEVICE = device; setTheme(theme); };
const THEMES = () => ({device: T("The same as the device"), light: T("Light"), dark: T("Dark")});
const deviceDark = () => window.DEVICE ? deviceColours(window.DEVICE)[0] : matchMedia('(prefers-color-scheme:dark)').matches;
const nextTheme = act(async () => { // the first press changes something that can be seen
  const order = deviceDark() ? ['device', 'light', 'dark'] : ['device', 'dark', 'light'], name = order[(order.indexOf(theme || 'device') + 1) % 3], says = T("Colours: {name}", {name: THEMES()[name]});
  setTheme(name); $('#top .theme').title = says; toast(says); await api('theme', {name});
});
// The program window (window.py) calls these three
const leave = act(async () => {
  if (leave.asking) return; // a second click on the window's close button
  leave.asking = true;
  try {
    jobs = (await api('state')).jobs;
    const open = jobs.filter(j => j.scan && !j.saved);
    if (open.length) {
      const answer = await choose(T("Save before closing?"), h('div', {}, h('p', {}, T("These searches are not saved:")), h('ul', {}, open.map(j => h('li', {dir: 'auto'}, j.title, ' ', h('span', {class: 'muted small'}, [T("found: {n}", {n: j.found}), j.status === 'running' && STATE().running].filter(Boolean).join(' · '))))), h('p', {class: 'muted small any'}, T("Folder: {path}", {path: ltr(S.results)}))),
        [['save', T("Save and exit"), 'primary'], ['drop', T("Exit without saving"), 'danger']], T("Cancel"));
      if (!answer) return;
      if (answer === 'save') await saveAll(open);
    }
  } finally { leave.asking = false; }
  closed = true; await api('quit', {}); ask(T("The program is closed"), T("Start OsintPeek again to continue. This page can be closed."), null);
});
async function saveAll(open) {
  toast(T("Saving…"));
  for (const j of open) if (j.status === 'running') await api('stop', {job: j.id});
  for (let i = 0; i < 80; i++) { // a stopped search still writes its reports
    const now = (await api('state')).jobs;
    if (!open.some(j => now.find(n => n.id === j.id)?.status === 'running')) break;
    await new Promise(done => setTimeout(done, 500));
  }
  for (const j of open) await api('save', {job: j.id}); // an error keeps the program open
}
const editWords = () => JSON.stringify([T("Cut"), T("Copy"), T("Paste"), T("Select all")]);
const kept = (name, done) => toast(done ? `${T("Saved")}: ${name}` : T("The file could not be saved"));
// Reloading the page keeps the graph as it was arranged
function remember() { try { sessionStorage.setItem('graph', JSON.stringify({session: S.session, graph: graph.save(), removed: [...graph.removed], era: graph.era, drafts, page: current, mode: document.body.dataset.mode, tab: document.body.dataset.tab})); } catch { /* too large */ } }
function recall() {
  try {
    const old = JSON.parse(sessionStorage.getItem('graph') || 'null'); if (!old || old.session !== S.session) return;
    drafts = old.drafts || {}; if (old.tab) tab(old.tab, true); if (old.page === 'home' || pages().some(p => p.id === old.page)) show(old.page); if (old.mode === 'results') mode('results'); if (!old.graph.nodes.length) return;
    graph.removed = new Map(old.removed); graph.era = old.era;
    for (const n of old.graph.nodes) graph.nodes.set(n.id, {...n, vx: 0, vy: 0}); for (const e of old.graph.edges) graph.edges.set(graph.key(e), e);
    graph.index(); graph.fit(); refresh();
  } catch { /* start with an empty graph */ }
}

function build() {
  document.documentElement.lang = S.language; document.documentElement.dir = S.language === 'ar' ? 'rtl' : 'ltr';
  $('#top').replaceChildren(h('button', {id: 'menubutton', class: 'icon', title: T("Menu"), 'aria-label': T("Menu"), onclick: () => document.body.classList.toggle('nav')}, icon('bars')), h('b', {}, 'OsintPeek'), h('bdi', {class: 'version', dir: 'ltr'}, 'v' + S.version), h('div', {id: 'topjob'}),
    h('input', {class: 'graphonly', type: 'search', placeholder: T("Find in the graph"), 'aria-label': T("Find in the graph"), onkeydown: e => {
      if (e.key !== 'Enter' || !e.target.value) return;
      const q = e.target.value.toLowerCase(), all = [...graph.nodes.values()].filter(n => n.label.toLowerCase().includes(q));
      if (!all.length) { toast(T("Nothing found")); return; }
      const at = all.findIndex(n => graph.selected.has(n.id)); tab('graph'); graph.focus(all[(at + 1) % all.length].id);
    }}),
    ...[['undo', T("Undo"), () => graph.undo()], ['redo', T("Redo"), () => graph.redo()], ['theme', T("Light or dark"), () => nextTheme()], ['help', T("Keyboard and mouse"), helpDialog]].map(([i, l, f]) => h('button', {class: 'icon' + (i === 'undo' || i === 'redo' ? ' graphonly' : i === 'theme' ? ' theme' : ''), title: i === 'theme' ? T("Colours: {name}", {name: THEMES()[theme || 'device']}) : l, 'aria-label': l, onclick: f}, icon(i))),
    h('select', {'aria-label': T("Language"), class: 'lang', onchange: act(async e => { S = await api('language', {code: e.target.value}); strings = S.strings; for (const j of jobs) delete seen[j.id]; build(); await poll(); })}, Object.entries(S.languages).map(([c, n]) => h('option', {value: c, selected: c === S.language}, n))),
    h('button', {onclick: () => leave()}, T("Exit")));
  const entry = p => h('button', {'data-page': p.id, title: p.name, onclick: () => { $('#toast').hidden = true; if (p.open) p.open(); else show(p.id); }}, icon(p.icon), h('span', {}, p.name));
  const [people, more, domains, results, settings] = PAGES(), group = ([title, list], open, ...inner) => h('details', {open}, h('summary', {}, title), list.map(entry), ...inner);
  $('#features').replaceChildren(h('button', {class: 'new', 'data-page': 'home', onclick: () => show('home')}, icon('plus'), h('span', {}, T("New search"))),
    entry({id: 'results', icon: 'grid', name: T("Current results"), open: () => mode('results')}), group(people, true, group(more, false)), group(results, true), group(domains, false), group(settings, false));
  $('#add').replaceChildren(...['username', 'person', 'domain', 'email'].map(k => h('button', {draggable: true, title: `${T("Add: {type}", {type: typeName(k)})}. ${T("Click, or drag onto the graph")}`, ondragstart: e => e.dataTransfer.setData('text/x-entity', k), onclick: () => addEntity(k)}, h('span', {class: `t-icon t-${k}`}, icon(k)), h('span', {}, typeName(k)))));
  $('#tabs').replaceChildren(...[['cards', T("Results")], ['summary', T("Summary")], ['graph', T("Graph")], ['map', T("Map")], ['table', T("Table")]].map(([k, l]) => h('button', {role: 'tab', 'data-tab': k, onclick: () => tab(k)}, l)), h('span', {class: 'grow'}), h('button', {id: 'logswitch', class: 'small', hidden: true, onclick: () => { drawJobs.log = !drawJobs.log; drawJobs(); }}, T("Technical log")), h('i', {class: 'mark'}));
  const tool = (i, l, f) => h('button', {title: l, 'aria-label': l, onclick: f}, icon(i)), layout = k => () => { graph.layout = k; graph.arrange(true); };
  $('#tools').replaceChildren(tool('plus', T("Zoom in"), () => graph.zoom(1.25)), tool('minus', T("Zoom out"), () => graph.zoom(0.8)), tool('fit', T("Show everything"), () => graph.fit()),
    tool('organic', T("Free layout"), layout('organic')), tool('circle', T("Circles"), layout('circle')), tool('tree', T("Rows"), layout('tree')),
    tool('wide', T("Larger graph"), () => document.body.classList.toggle('wide')),
    tool('save', T("Save the graph"), exportGraph), tool('folder', T("Open a graph file or a list of names"), openGraph),
    tool('trash', T("Clear the graph"), act(async () => { if (graph.nodes.size && await ask(T("Clear the graph?"), T("The scans themselves are kept."), T("Clear"))) { graph.remove([...graph.nodes.keys()]); } })));
  $('#empty').replaceChildren(h('h2', {}, T("Start with a username, a name or a domain")), h('p', {class: 'muted'}, T("Results appear here as a graph while the search runs. Right-click any element to search further from it.")));
  $('#output').replaceChildren(h('div', {id: 'jobs'}), h('pre', {id: 'log', dir: 'auto', hidden: true, tabIndex: 0}));
  rows.clear(); shown.clear(); drawCards.of = null;
  if (places) { places = null; drawn = ''; $('#mapview').replaceChildren(); }
  const was = document.body.dataset.mode; follow(watched); drawJobs(); tab(document.body.dataset.tab, true); show(current); if (was === 'results') mode(was); refresh();
}

const graph = new GraphView($('#canvas'), {select: n => { pick.alone = null; details(n); if (!$('#tableview').hidden) for (const tr of document.querySelectorAll('tbody tr.on')) tr.classList.remove('on'); }, change: () => refresh(), edge: edgeName, menu,
  open: n => { const a = transforms(n).find(x => x[0] === 'open') || transforms(n)[0]; if (a) a[2](); }});
graph.links = new Map(); graph.attachMap($('#mini')); setTheme(null);
// What arrived while the graph was out of sight is brought into view when it appears.
new ResizeObserver(() => { if (graph.stale && $('#graphview').offsetWidth) { graph.stale = false; graph.resize(); graph.fit(); } }).observe($('#graphview'));
addEventListener('pointerdown', e => { if (!e.target.closest('#menu')) closeMenu(); }, true);
addEventListener('keydown', e => {
  if ($('#menu').hidden) return;
  const items = [...$('#menu').querySelectorAll('button')], i = items.indexOf(document.activeElement);
  if (e.key === 'Escape') { closeMenu(); $('#canvas').focus(); }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus(); }
});
$('#graphview').addEventListener('dragover', e => e.preventDefault());
$('#graphview').addEventListener('drop', e => { e.preventDefault(); const k = e.dataTransfer.getData('text/x-entity'); if (k) addEntity(k, e.clientX, e.clientY); });
addEventListener('keydown', e => {
  if (e.target.closest?.('input, textarea, select, dialog')) return;
  if (e.key === '?') helpDialog();
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') { e.preventDefault(); if (document.body.dataset.tab === 'table') $('#tableview input')?.focus(); else if (document.body.dataset.tab === 'cards') $('.finder input')?.focus(); else $('#top input').focus(); }
});
$('#shade').addEventListener('click', () => document.body.classList.remove('nav'));
addEventListener('pagehide', () => { if (S && !closed) remember(); });
addEventListener('beforeunload', e => { if (!closed && jobs.some(j => j.status === 'running')) e.preventDefault(); });
act(async () => { S = await api('init'); strings = S.strings; setTheme(S.theme); build(); recall(); await poll(); })();
