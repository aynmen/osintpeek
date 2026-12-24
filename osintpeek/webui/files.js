// Files that the graph is saved to and opened from.
'use strict';

// Files: the graph with notes and places, tables for other programs, lists of names
const xml = s => String(s).replace(/[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]/gu, '').replace(/[&<>"]/g, c => `&#${c.charCodeAt(0)};`);
const quote = s => { s = String(s ?? ''); return '"' + (/^[=+\-@\t\r]/.test(s) ? "'" : '') + s.replaceAll('"', '""') + '"'; }; // no formulas
function graphML() {
  const g = graph.save(), keys = ['label', 'type', 'url', 'score', 'comment'];
  return `<?xml version="1.0" encoding="UTF-8"?>\n<graphml xmlns="http://graphml.graphdrawing.org/xmlns">\n${keys.map(k => `<key id="${k}" for="node" attr.name="${k}" attr.type="string"/>`).join('')}<key id="relation" for="edge" attr.name="relation" attr.type="string"/><graph id="osintpeek" edgedefault="directed">\n`
    + g.nodes.map(n => `<node id="${xml(n.id)}">${keys.filter(k => n[k] !== undefined && n[k] !== '').map(k => `<data key="${k}">${xml(n[k])}</data>`).join('')}</node>\n`).join('') + g.edges.map(e => `<edge source="${xml(e.source)}" target="${xml(e.target)}"><data key="relation">${xml(e.label || e.type)}</data></edge>\n`).join('') + '</graph></graphml>\n';
}
function exportGraph(e) {
  const r = e.currentTarget.getBoundingClientRect(), file = (name, make) => act(async () => { await download(name, new Blob([make()])); });
  if (!graph.nodes.size) { toast(T("No results yet")); return; }
  openMenu(T("Save the graph"), [['camera', T("Picture (PNG)"), act(async () => { const picture = await graph.picture(); if (picture) await download('osintpeek.png', picture); else toast(T("Nothing found")); })], ['save', T("Graph file, to open here again"), file('osintpeek-graph.json', () => JSON.stringify(graph.save()))],
    ['save', 'GraphML (Gephi)', file('osintpeek.graphml', graphML)], ['save', 'CSV', file('osintpeek.csv', () => '\ufeff' + [['type', 'label', 'url', 'score', 'note'], ...graph.save().nodes.map(n => [n.type, n.label, n.url, n.score, n.comment])].map(x => x.map(quote).join(',')).join('\r\n'))]], r.right + 6, r.top);
}
function readGraph(data) { // nothing in a file is trusted
  if (!data || !Array.isArray(data.nodes) || !Array.isArray(data.edges)) return null;
  const text = (v, n) => typeof v === 'string' ? v.slice(0, n) : undefined, clean = o => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined));
  const nodes = data.nodes.slice(0, 20000).filter(n => n && typeof n.id === 'string' && typeof n.label === 'string' && Object.hasOwn(TYPES, n.type)).map(n => clean({id: n.id.slice(0, 400), type: n.type, label: n.label.slice(0, 400), url: /^https?:\/\//.test(n.url) ? text(n.url, 2000) : undefined,
    note: text(n.note, 2000), comment: text(n.comment, 2000), state: text(n.state, 60), flag: [1, 2, 3, 4].includes(n.flag) ? n.flag : undefined, ...Object.fromEntries(['x', 'y', 'score'].map(k => [k, Number.isFinite(n[k]) ? n[k] : undefined]))}));
  const ids = new Set(nodes.map(n => n.id));
  return {nodes, edges: data.edges.slice(0, 60000).filter(e => e && ids.has(e.source) && ids.has(e.target) && e.source !== e.target).map(e => clean({source: e.source, target: e.target, type: text(e.type, 40) || 'manual', label: text(e.label, 200), weight: Number.isFinite(e.weight) ? Math.max(0, Math.min(100, e.weight)) : 60}))};
}
function readList(text) {
  const nodes = new Map();
  for (const line of text.split(/\r?\n/).slice(0, 5000)) for (let part of line.trim().startsWith('#') ? [] : line.split(/[,;\t]/)) {
    part = part.trim().replace(/^["']+|["']+$/g, ''); if (!part || part.length > 200) continue;
    const type = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(part) ? 'email' : /^\d{1,3}(\.\d{1,3}){3}$/.test(part) ? 'address' : /^([a-z0-9-]+\.)+[a-z]{2,}$/i.test(part) ? 'domain' : /\s/.test(part) ? 'person' : 'username';
    const label = type === 'domain' || type === 'email' ? part.toLowerCase() : part.replace(/^@/, ''); nodes.set(`${type}:${label.toLowerCase()}`, {id: `${type}:${label.toLowerCase()}`, type, label});
  }
  return {nodes: [...nodes.values()], edges: []};
}
function openGraph() {
  const input = h('input', {type: 'file', accept: '.json,.txt,.csv', onchange: act(async () => {
    const file = input.files[0]; if (!file) return;
    if (file.size > 20e6) { toast(T("This file is too large")); return; }
    const text = (await file.text()).replace(/^\ufeff/, ''); let data;
    if (/^\s*[{[]/.test(text)) { try { data = readGraph(JSON.parse(text)); } catch { data = null; } } else data = readList(text);
    if (!data?.nodes.length) { toast(T("Nothing usable was found in this file")); return; }
    tab('graph'); graph.load(data); toast(T("Added: {n}", {n: data.nodes.length}));
  })});
  input.click();
}
function helpDialog() {
  const d = $('#dialog'), rows = [['Ctrl Z', T("Undo")], ['Ctrl Shift Z', T("Redo")], ['Ctrl A', T("Select everything")], ['Del', T("Remove from the graph")], ['+  −  0', T("Zoom, and show everything")], ['← ↑ → ↓', T("Move the view")], ['Shift + ' + T("drag"), T("Select an area")], ['Ctrl F', T("Find in the graph")], ['Esc', T("Clear the selection")], ['?', T("This help")]];
  d.onclose = null; d.replaceChildren(h('h2', {}, T("Keyboard and mouse")), h('dl', {}, rows.flatMap(([k, l]) => [h('dt', {}, h('kbd', {dir: 'ltr'}, k)), h('dd', {}, l)])), h('p', {class: 'muted'}, T("Right-click an element to search further from it.")), h('button', {onclick: () => d.close()}, T("Close"))); d.showModal();
}
