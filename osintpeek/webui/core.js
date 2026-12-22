'use strict';
/* What every part of the page uses: elements, dialogs, and the talk with the local server.
   Everything that comes from a scan is inserted as text, never as HTML. */

const $ = s => document.querySelector(s);
let S = null;                 // what /api/init said
let strings = {};
const T = (text, values = {}) => (strings[text] || text).replace(/\{(\w+)\}/g, (all, k) => k in values ? values[k] : all);

const ltr = text => '\u2066' + text + '\u2069'; // keeps a path readable inside Arabic

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || (v === false && !k.startsWith('aria-'))) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k in el && k !== 'list') el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...children.flat().filter(c => c !== null && c !== undefined && c !== false));
  return el;
}
const UI = {
  undo: 'M9 5 4 10l5 5M4 10h10a6 6 0 0 1 0 12h-3', redo: 'M15 5l5 5-5 5M20 10H10a6 6 0 0 0 0 12h3', theme: 'M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9Z', help: 'M9 9a3 3 0 1 1 4 3c-1 .5-1 1-1 2M12 18h.01M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z',
  phone: 'M7 3h10v18H7ZM11 18h2', bulb: 'M9 18h6M10 21h4M12 3a6 6 0 0 0-3.500 11c.5.5.5 1 .5 2h6c0-1 0-1.500.5-2A6 6 0 0 0 12 3Z', page: 'M6 3h9l4 4v14H6ZM9 11h7M9 15h7', dns: 'M4 5h16v5H4ZM4 14h16v5H4ZM7 7.500h.01M7 16.500h.01M11 7.500h6M11 16.500h6',
  save: 'M12 4v11M8 11l4 4 4-4M5 16v4h14v-4', note: 'M4 4h16v12H9l-5 4Z', link: 'M9 15 15 9M10 6l2-2a4 4 0 0 1 6 6l-2 2M14 18l-2 2a4 4 0 0 1-6-6l2-2', path: 'M5 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM19 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM7 17h6a4 4 0 0 0 0-8h-2a3 3 0 0 1 0-6h6',
  search: 'M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14ZM15 15l6 6', image: 'M3 4h18v16H3ZM3 16l5-5 5 5 3-3 5 5M15 9h.01',
  pulse: 'M3 12h4l3-8 4 16 3-8h4', clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 7v5l3 3', folder: 'M3 6h6l2 2h10v11H3Z',
  compare: 'M8 4v16M16 4v16M4 8h4M16 8h4M4 14h4M16 16h4', share: 'M12 15V4M8 8l4-4 4 4M5 13v7h14v-7',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01', plug: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0ZM12 17v4',
  gear: 'M4 7h10M18 7h2M4 17h2M10 17h10M16 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM8 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
  plus: 'M12 5v14M5 12h14', minus: 'M5 12h14', fit: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5', organic: 'M12 12 6 6M12 12l7-4M12 12l-4 7M12 12l6 6',
  circle: 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16ZM12 12h.01', tree: 'M12 4v5M5 20v-5h14v5M12 9v6', trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13',
  wide: 'M8 4H4v16h4M16 4h4v16h-4M9 12h6M9 12l2-2M9 12l2 2M15 12l-2-2M15 12l-2 2',
  chain: 'M4 7a2.500 2.500 0 1 0 5 0 2.500 2.500 0 0 0-5 0ZM15 12a2.500 2.500 0 1 0 5 0 2.500 2.500 0 0 0-5 0ZM4 18a2.500 2.500 0 1 0 5 0 2.500 2.500 0 0 0-5 0ZM9 8l6 3M15 13l-6 4', shield: 'M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6ZM9 12l2 2 4-4', map: 'M9 4 3 6v14l6-2 6 2 6-2V4l-6 2ZM9 4v14M15 6v14', bell: 'M6 17V11a6 6 0 0 1 12 0v6l2 2H4ZM10 21h4', leak: 'M7 11V8a5 5 0 0 1 10 0M5 11h14v10H5ZM12 15v2', robot: 'M5 8h14v11H5ZM12 4v4M9 13h.01M15 13h.01M9 16h6M2 12v3M22 12v3', pen: 'M4 20l1-5L16 4l4 4L9 19ZM14 6l4 4',
  file: 'M6 3h8l4 4v14H6ZM14 3v4h4M9 13h6M9 17h4', grid: 'M4 4h7v7H4ZM13 4h7v7h-7ZM4 13h7v7H4ZM13 13h7v7h-7Z', bars: 'M4 7h16M4 12h16M4 17h16',
  open: 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6', copy: 'M8 8h12v12H8ZM4 16V4h12', camera: 'M3 7h4l2-3h6l2 3h4v13H3ZM12 17a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z', eye: 'M2 12c3-5 6-7 10-7s7 2 10 7c-3 5-6 7-10 7s-7-2-10-7ZM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('class', 'i'); svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', ICONS[name] || UI[name] || UI.search); svg.append(path); return svg;
}
function toast(text) {
  const el = $('#toast'); el.textContent = text; el.hidden = false; clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, 5000);
}
async function api(name, body, query) {
  let reply;
  try {
    reply = body === undefined ? await fetch('/api/' + name + (query ? '?' + new URLSearchParams(query) : ''))
      : await fetch('/api/' + name, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-OsintPeek': '1'}, body: JSON.stringify(body)});
  } catch { offline(); throw new Error('offline'); }
  const data = await reply.json();
  if (!reply.ok) { const e = new Error(data.error); e.known = true; throw e; }
  return data;
}
// Runs a click handler and shows what went wrong instead of failing silently.
const act = f => async (...a) => { try { await f(...a); } catch (e) { if (e.message !== 'offline') toast(e.message); if (!e.known && e.message !== 'offline') console.error(e); } };
let closed = false;
function offline() {
  if (closed) return;
  closed = true;
  ask(T("The program is closed"), T("Start OsintPeek again to continue. This page can be closed."), null);
}
const ask = (title, text, yes, danger) => choose(title, h('p', {class: 'any'}, text), yes ? [[true, yes, danger ? 'danger' : 'primary']] : [], yes ? T("Cancel") : T("Close"));
function choose(title, body, answers, no) { // false: cancelled
  const d = $('#dialog');
  return new Promise(done => {
    d.replaceChildren(h('h2', {}, title), body, h('div', {class: 'row'}, answers.map(([value, label, kind]) => h('button', {class: kind, onclick: () => { d.onclose = null; d.close(); done(value); }}, label)), h('button', {onclick: () => d.close()}, no)));
    d.onclose = () => done(false); if (!d.open) d.showModal();
  });
}

