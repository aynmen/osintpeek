// What is shown of scans: jobs, cards, table, summary, details and menus.
'use strict';

// Jobs: list, progress, log
let again = null;             // a scan that the user opened once more
let jobs = [], watched = null, lines = 0, seen = {}, scans = {};
const STATE = () => ({running: T("running"), done: T("finished"), stopped: T("stopped"), failed: T("failed")});
function follow(id) { watched = id; lines = 0; $('#log')?.replaceChildren(); }
function forget(id) { // a scan that was closed or deleted leaves every view
  for (const [k, url] of shots) if (k.startsWith(id + '/')) { if (url) URL.revokeObjectURL(url); shots.delete(k); }
  delete scans[id]; delete seen[id]; graph.scans.delete(id); if (table === id) table = null;
  if (watched === id) follow(jobs.at(-1)?.id || null);
}
async function poll() {
  clearTimeout(poll.timer);
  const asked = watched, turn = poll.turn = (poll.turn || 0) + 1;
  try {
    const r = await api('state', undefined, {log: asked || '', from: lines});
    if (turn !== poll.turn) return;
    const before = Object.fromEntries(jobs.map(j => [j.id, j]));
    jobs = r.jobs; const gone = Object.keys(before).filter(id => !jobs.some(j => j.id === id)); gone.forEach(forget);
    if (r.log?.length && asked === watched) {
      lines += r.log.length; const log = $('#log'), low = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
      log.append(r.log.join('\n') + '\n'); if (low) log.scrollTop = log.scrollHeight;
    }
    drawJobs(); if (gone.length) drawTable(); else if (!scans[watched]) drawCards();
    for (const j of jobs) {
      const mark = `${j.found} ${j.status} ${j.changes} ${j.waiting}`;
      if (j.scan && seen[j.id] !== mark) { seen[j.id] = mark; await load(j.id); if (current === 'photos') photosPage.update?.(j.id); }
      if (before[j.id] && j.changes > before[j.id].changes) toast(T("{name}: {n} changes", {name: j.title, n: j.changes - before[j.id].changes}));
      if (before[j.id]?.status === 'running' && j.status !== 'running') {
        toast(`${j.title}: ${STATE()[j.status]}`);
        if (j.feature === 'sites_update') { const fresh = await api('init'); S.list_age = fresh.list_age; S.categories = fresh.categories; S.depths = fresh.depths; }
        if (j.feature === 'setup') { const fresh = await api('init'); S.browser = fresh.browser; S.pictures = fresh.pictures; if (current === 'program') show('program'); }
        if (current === 'sites' && j.feature.startsWith('sites_')) show('sites');
        if (current === 'saved' || current === 'evidence' && j.feature === 'evidence') show(current);
        if (j.feature === 'sites_care') S.last_check = Date.now() / 1000;
      }
    }
  } catch (e) { if (e.message !== 'offline') console.error(e); }
  if (!closed && turn === poll.turn) poll.timer = setTimeout(poll, watched !== asked ? 0 : jobs.some(j => j.status === 'running') ? 1200 : 20000);
}
async function load(id) {
  const data = scans[id] = await api('data', undefined, {job: id});
  graph.hideDead = data.kind === 'domain' ? $('#dead')?.getAttribute('aria-pressed') !== 'true' : graph.hideDead;
  if (id === watched) table = id;
  samePeople(data.graph); graph.scans.set(id, new Set(data.graph.nodes.map(n => n.id))); scopeGraph(); graph.add(data.graph, null, again === id ? Infinity : +id);
  graph.era = Math.max(...jobs.map(j => +j.id), 0); if (again === id) again = null;
  if (!graph.width || $('#stage').offsetParent === null || $('#graphview').hidden) graph.stale = true;
  refresh();
  if (data.left_out && load.told !== id) { load.told = id; toast(T("Only in the table and the report, because there are too many: {n}", {n: data.left_out})); }
}
// The graph shows the search that is looked at, or all of them. What the user added is always there.
function scopeGraph() {
  const only = !scopeGraph.all && graph.scans.size > 1 && graph.scans.has(table) ? table : null;
  if (graph.only === only) return false;
  graph.only = only; return true;
}
function samePeople(data) { // someone who owns an account that is already owned in the graph is no second person
  const owners = {};
  for (const e of graph.edges.values()) if (e.type === 'owns') owners[e.target] = e.source;
  for (const n of data.nodes.filter(n => n.type === 'person')) {
    const old = data.edges.filter(e => e.source === n.id && e.type === 'owns').map(e => owners[e.target]).find(Boolean);
    if (!old || old === n.id) continue;
    for (const e of data.edges) { if (e.source === n.id) e.source = old; if (e.target === n.id) e.target = old; }
    n.id = old;
  }
}
const minutes = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
const rows = new Map(); // id: {mark, el, bar, info}
function jobRow(j) {
  const mark = JSON.stringify([j.title, j.status, j.saved, j.scan, j.report, j.waiting, S.language]), old = rows.get(j.id);
  const text = [j.stage && j.status === 'running' && !j.waiting ? j.stage : '', j.total && j.status === 'running' && !j.waiting ? T("{n} of {m} checked", {n: big(j.done), m: big(j.total)}) : '', j.scan ? T("found: {n}", {n: big(j.found)}) : '', j.changes ? T("changes: {n}", {n: j.changes}) : '', j.seconds ? minutes(j.seconds) : '', j.saved ? T("saved") : ''].filter(Boolean).join(' · ');
  let row = old;
  if (old?.mark !== mark) {
    const info = h('span', {class: 'info'}), bar = h('i'), working = j.status === 'running' && !j.waiting;
    row = {mark, info, bar, el: h('div', {class: 'job'},
    h('button', {class: 'link name cut', title: j.title, onclick: act(async () => { follow(j.id); if (j.scan) { table = j.id; mode('results'); } await poll(); drawTable(); })}, h('bdi', {}, j.title)),
    h('span', {class: 'state'}, h('span', {class: 'tag ' + j.status}, j.waiting ? T("watching") : STATE()[j.status]), info), h('div', {class: 'acts'},
    j.status === 'running' && h('button', {onclick: act(async () => { await api('stop', {job: j.id}); toast(T("Stopping. The results so far are kept.")); })}, T("Stop")),
    j.status !== 'running' && j.scan && !j.saved && h('button', {class: 'primary', onclick: act(async () => { const r = await api('save', {job: j.id}); toast(T("Saved") + ': ' + ltr(r.path)); await poll(); if (current === 'saved') show('saved'); })}, T("Save")),
    j.report && h('button', {onclick: () => window.open(`/files/${j.id}/report.html`, '_blank', 'noopener')}, T("Report")),
    j.status !== 'running' && j.scan && h('button', {'aria-haspopup': 'menu', onclick: e => { const r = e.target.getBoundingClientRect(); formats(j, r.left, r.top); }}, T("Download…")),
    j.status !== 'running' && h('button', {title: T("Remove from this list"), 'aria-label': T("Remove from this list"), onclick: act(async () => {
      if (j.scan && !j.saved && !await ask(T("Discard this scan?"), T("It has not been saved."), T("Discard"), true)) return;
      await api('close', {job: j.id}); await poll();
    })}, '×')),
    working && h('div', {class: 'line' + (j.total ? '' : ' open')}, bar))};
    if (old) bar.style.width = old.bar.style.width;
    rows.set(j.id, row);
  }
  row.info.textContent = text; row.el.classList.toggle('on', j.id === watched && jobs.length > 1);
  if (j.total) requestAnimationFrame(() => { row.bar.style.width = Math.max(1, j.done / j.total * 100) + '%'; });
  return row.el;
}
// Puts the elements in this order and leaves those alone that are already in place.
function arrange(box, list) {
  list.forEach((el, i) => { if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null); });
  while (box.children.length > list.length) box.lastChild.remove();
}
const roomy = matchMedia('(min-width:1001px)'); roomy.addEventListener('change', () => { if (S) drawJobs(); });
function drawJobs() {
  // The search on the screen stands in the header, others in a list below it
  const now = jobs.find(j => j.id === watched), first = !roomy.matches || !$('#topjob') ? null : now && !scans[now.id] ? now : jobs.find(j => j.id === table) || now || jobs.at(-1), rest = jobs.filter(j => j !== first);
  rest.reverse(); const few = drawJobs.all ? rest : rest.filter((j, i) => i < 2 || j.status === 'running'), more = drawJobs.more = drawJobs.more || h('button', {class: 'link morejobs', onclick: () => { drawJobs.all = !drawJobs.all; drawJobs(); }});
  more.textContent = drawJobs.all ? T("Show fewer searches") : T("Show all searches ({n})", {n: rest.length}); $('#jobs').classList.toggle('all', !!drawJobs.all);
  arrange($('#jobs'), [...few.map(jobRow), ...rest.length > 2 && (drawJobs.all || few.length < rest.length) ? [more] : []]); if ($('#topjob')) arrange($('#topjob'), first ? [jobRow(first)] : []);
  for (const id of rows.keys()) if (!jobs.some(j => j.id === id)) rows.delete(id);
  $('#log').hidden = !watched || !drawJobs.log; $('#output').hidden = !rest.length && $('#log').hidden;
  $('#logswitch').hidden = !watched; $('#logswitch').setAttribute('aria-pressed', !!drawJobs.log);
}

// One file of a scan, made when it is asked for
function formats(j, x, y) {
  openMenu(T("Download as"), S.formats.filter(f => f !== 'pdf' || S.browser).map(f => ['save', FORMAT()[f] || f, act(async () => {
    toast(T("Loading…")); const {file} = await api('report', {job: j.id, format: f}), reply = await fetch(`/files/${j.id}/${file}`);
    if (!reply.ok) throw Object.assign(new Error(T("The file could not be made")), {known: true});
    await download(`osintpeek-${j.title.replace(/[^\p{L}\p{N}.-]+/gu, '_').slice(0, 60)}-${file}`, await reply.blob()); $('#toast').hidden = true;
  })]), x, y);
}

// Numbers about one scan
const scanPick = () => { const ids = Object.keys(scans); return ids.length > 1 && h('select', {'aria-label': T("Scan"), onchange: e => { table = e.target.value; drawTable(); drawJobs(); }}, ids.map(i => h('option', {value: i, selected: i === table}, jobs.find(j => j.id === i)?.title || i))); };
function drawSummary() {
  const box = $('#summaryview'), data = scans[table];
  if (box.hidden) return;
  if (!data) { box.replaceChildren(h('p', {class: 'muted'}, T("No results yet"))); return; }
  const tiles = list => h('div', {class: 'tiles'}, list.map(([l, n]) => h('div', {class: 'tile'}, h('b', {}, n), h('span', {class: 'muted'}, l))));
  const card = (title, ...body) => h('div', {class: 'item'}, h('h3', {}, title), ...body);
  const bars = list => { const top = Math.max(...list.map(c => c.count)); return list.slice(0, 14).map(c => h('button', {class: 'bar', title: `${c.name}: ${c.count}`, onclick: () => { tab('table'); filterTable(c.name); }}, h('span', {class: 'cut'}, c.name), h('span', {}, h('i', {}, '')), h('span', {}, c.count))).map((b, i) => { b.querySelector('i').style.width = list[i].count / top * 100 + '%'; return b; }); };
  const head = h('div', {class: 'row'}, scanPick() || '');
  if (data.kind === 'domain') {
    box.replaceChildren(head, tiles([[T("Subdomains"), data.rows.length], ...data.states.slice(0, 5).map(s => [s.name, s.count])]), h('div', {class: 'cards'},
      Object.keys(data.registration).length ? card(T("Registration"), pairs(data.registration)) : '',
      Object.values(data.records).some(v => v.length) ? card(T("DNS records"), ...data.advice.map(a => h('p', {}, '⚠ ' + a)), ...recordList(data.records)) : '',
      data.leaks.length ? card(T("Known leaks of this site"), ...data.leaks.map(x => h('div', {class: 'any'}, h('b', {}, x.date), ' ', web(x.url, x.name), h('div', {class: 'muted small', dir: 'ltr'}, `${big(x.accounts)} · ${x.data.slice(0, 6).join(', ')}`)))) : '',
      data.technologies.length ? card(T("Technologies"), ...bars(data.technologies)) : '', data.changes.length ? card(T("Changes"), changeList(data.changes.slice(0, 30))) : ''));
    return;
  }
  const o = data.overview;
  if (data.problem) head.append(h('p', {class: 'bad'}, '⚠ ' + data.problem));
  box.replaceChildren(head, tiles([[T("confirmed"), o.confirmed], [T("probable"), o.probable], [T("review"), o.review]]), h('p', {class: 'muted small'}, T("A matching username does not prove that accounts belong to the same person.")), h('div', {class: 'cards'},
    data.usernames.length ? nameCard(data, card) : '',
    data.facts.length ? card(T("What the linked profiles say"), ...data.facts.map(f => h('div', {}, h('b', {}, f.name), ...f.values.map(v => h('div', {class: 'any', dir: 'auto'}, v.value, ' ', h('span', {class: 'muted small'}, v.sites.join(', '))))))) : '',
    o.categories.length ? card(T("Kinds of sites"), ...bars(o.categories)) : '',
    o.timeline.length ? card(T("Timeline"), h('ul', {class: 'when'}, o.timeline.map(d => h('li', {}, h('b', {}, d.date), `${d.event} · `, web(d.url, `${d.site}: ${d.username}`))))) : '',
    data.changes.length ? card(T("Changes"), changeList(data.changes.slice(0, 30))) : '',
    data.trail.length ? card(T("How one thing led to another"), ...data.trail.map(s => h('div', {class: 'any'}, h('bdi', {}, s.from), S.language === 'ar' ? ' ← ' : ' → ', h('b', {}, h('bdi', {}, s.to)), h('div', {class: 'muted small'}, s.why + (s.source ? ` (${s.source})` : ''))))) : '',
    data.posts.length ? card(T("Recent public posts"), ...data.posts.map(f => h('div', {}, h('b', {}, web(f.url, `${f.site}: ${f.username}`)), h('ul', {class: 'when'}, f.posts.map(p => h('li', {}, h('b', {}, p.date), h('span', {dir: 'auto'}, web(p.url, p.text)))))))) : '',
    data.companies.some(f => f.items.length) ? card(T("Companies under this name"), h('p', {class: 'muted small'}, T("Somebody else may have the same name, so check each entry.")), ...data.companies.flatMap(f => f.items.slice(0, 12).map(i => h('div', {class: 'any'}, web(i.url, i.company), h('div', {class: 'muted small'}, [i.person, i.role, i.place, i.current === false && T("former"), f.source].filter(Boolean).join(' · ')))))) : '',
    data.leads.length ? card(T("Leads from the profiles"), h('p', {class: 'muted small'}, T("A profile may name friends or employers, so check each lead.")), ...data.leads.slice(0, 20).map(leadRow)) : '',
    data.owners.length ? card(T("Published under the addresses"), ...data.owners.map(w => h('div', {}, h('b', {dir: 'ltr'}, w.address), h('span', {class: 'muted small'}, ` ${w.source}`), w.names.length ? h('div', {dir: 'auto'}, w.names.join(', ')) : '', pairs(w.facts), w.accounts.map(a => h('div', {class: 'small'}, web(a.url, `${a.site}: ${a.username}`))), (w.mentions || []).map(m => h('div', {class: 'small'}, web(m.url, m.title)))))) : '',
    o.activity.length ? card(T("Size and activity"), h('div', {class: 'scroll'}, h('table', {class: 'plain'}, h('thead', {}, h('tr', {}, [T("Account"), T("followers"), T("posts"), T("last active")].map(x => h('th', {}, x)))), h('tbody', {}, o.activity.slice(0, 25).map(a => h('tr', {}, h('td', {}, web(a.url, `${a.site}: ${a.username}`)), h('td', {}, big(a.followers)), h('td', {}, big(a.posts)), h('td', {}, a['last active'] || ''))))))) : '',
    data.map.places.length ? card(T("Places"), ...data.map.places.slice(0, 8).map(p => h('div', {}, p.name, ' ', h('span', {class: 'muted small'}, p.accounts.map(a => a.site).join(', ')))), h('button', {onclick: () => show('map')}, T("Show on the map"))) : '',
    data.packages.some(p => p.items.length) ? card(T("Public packages under this username"), ...data.packages.filter(p => p.items.length).map(p => h('p', {class: 'any'}, h('b', {}, `${p.source} (${p.items.length}): `), ...p.items.slice(0, 12).flatMap(i => [web(i.url, i.name), ' '])))) : ''));
}

function nameCard(data, card) {
  const has = u => u.confirmed > 0, some = data.usernames.filter(has), none = data.usernames.filter(u => !has(u)), text = list => list.map(u => u.username).join('\n');
  return card(T("Username by username"), h('p', {}, T("Usernames with confirmed accounts: {n} of {m}", {n: some.length, m: data.usernames.length})),
    h('div', {class: 'scroll names'}, h('table', {class: 'plain'}, h('thead', {}, h('tr', {}, [T("Username"), T("confirmed"), T("probable"), T("review"), T("no answer")].map(x => h('th', {}, x)))),
      h('tbody', {}, data.usernames.map(u => h('tr', {}, h('td', {}, h('button', {class: 'link', dir: 'ltr', onclick: () => { tab('table'); filterTable(u.username); }}, u.username)), ...['confirmed', 'probable', 'review', 'refused'].map(k => h('td', {}, u[k] ? big(u[k]) : '–'))))))),
    h('div', {class: 'row'}, some.length > 0 && h('button', {onclick: act(() => copy(text(some)))}, T("Copy those with confirmed accounts")), none.length > 0 && h('button', {onclick: act(() => copy(text(none)))}, T("Copy the others"))),
    h('p', {class: 'muted small'}, T("“No answer” counts the sites that refused the check, so an account may still exist there.")));
}
const big = n => n === undefined ? '' : (+n).toLocaleString('en');
// The accounts of one scan as cards
const shown = new Map(), look = {}; // id of an account: its card; the filter of the cards
function pick(r) { // not everything in a long list is drawn in the graph
  if (graph.nodes.has(r.id)) { graph.focus(r.id); return; }
  graph.select([]); details([{id: r.id, type: r.site ? 'account' : 'domain', label: r.name, url: r.url}]); pick.alone = r.id;
}
const blank = (name, title, text, ...more) => h('div', {class: 'blank'}, name === 'wait' ? h('div', {class: 'spin'}) : icon(name), h('h2', {}, title), h('p', {class: 'muted'}, text), ...more);
const hue = text => 'h' + [...text].reduce((n, c) => (n * 31 + c.codePointAt(0)) % 9973, 7) % 6;
function cardOf(r) {
  const mark = JSON.stringify([table, r.status, r.note, r.about, r.details, r.keywords, S.language]), old = shown.get(r.id);
  if (old?.mark === mark) return old.el;
  const facts = (r.facts || []).filter(f => f[1] !== r.about).slice(0, 2), face = h('span', {class: `avatar ${hue(r.site || r.name)}`, 'aria-hidden': 'true'}, r.site ? [...r.site][0].toUpperCase() : icon('domain'));
  const el = h('article', {class: 'acc', tabIndex: 0, onclick: e => { if (!e.target.closest('a')) pick(r); }, onkeydown: e => { if (e.key === 'Enter' && e.target === el) pick(r); }},
    h('div', {class: 'head'}, face, h('div', {class: 'grow'}, h('b', {class: 'cut', title: r.site || r.name}, h('bdi', {}, r.site || r.name)), r.site && h('div', {class: 'muted small cut'}, h('bdi', {dir: 'ltr'}, r.username)))),
    r.about && h('div', {class: 'about'}, h('bdi', {}, r.about)), facts.length > 0 && h('div', {class: 'small muted'}, facts.map(([k, v]) => h('div', {class: 'fact', title: v}, h('span', {}, `${k}:`), h('bdi', {}, v)))),
    r.note && h('div', {class: 'small note'}, '⚠ ' + r.note),
    r.keywords?.length > 0 && h('div', {class: 'row'}, r.keywords.map(k => h('span', {class: 'tag confirmed'}, k))),
    h('div', {class: 'foot'}, h('span', {class: 'tag ' + r.code.replaceAll(' ', '-')}, r.status), /^https?:/.test(r.url) && h('a', {class: 'small', href: r.url, target: '_blank', rel: 'noopener noreferrer'}, T("Open the page"))));
  shown.set(r.id, {mark, el, face, r}); return el;
}
function drawCards() {
  const box = $('#cardsview'); if (box.hidden) return;
  const data = scans[table], job = jobs.find(j => j.id === table), busy = job?.status === 'running' && !job.waiting;
  const next = jobs.find(j => j.id === watched && !scans[j.id] && (j.people || ['subdomains', 'probe', 'watch'].includes(j.feature)));
  if (next) { // the new search has nothing to show yet, or could not start
    drawCards.of = null;
    box.replaceChildren(next.status === 'running' ? blank('wait', T("Searching…"), T("Accounts appear here as soon as they are found.")) : blank('help', T("The search did not work"), $('#log').textContent.trim().split('\n').at(-1) || STATE()[next.status], h('button', {class: 'primary', onclick: () => show(pages().some(p => p.id === current) ? current : 'home')}, T("Back to the search"))));
    return;
  }
  if (!data) {
    drawCards.of = null;
    box.replaceChildren(jobs.some(j => j.status === 'running') ? blank('wait', T("Searching…"), T("Accounts appear here as soon as they are found.")) : blank('search', T("No results yet"), T("Start a search, or open one that you saved."), h('button', {class: 'primary', onclick: () => show('home')}, T("New search"))));
    return;
  }
  if (drawCards.of !== table + S.language) { // the filter keeps the keyboard focus while results arrive
    drawCards.of = table + S.language; Object.assign(look, {text: '', level: '', kind: '', name: '', limit: 60}); shown.clear();
    const again = () => { look.limit = 60; drawCards(); };
    drawCards.parts = {head: h('div'), chips: h('div', {class: 'chips'}), kind: h('select', {'aria-label': T("Kinds of sites"), onchange: e => { look.kind = e.target.value; again(); }}), name: h('select', {'aria-label': T("Username"), onchange: e => { look.name = e.target.value; again(); }}), grid: h('div', {class: 'accounts'}), rest: h('div'),
      input: h('input', {type: 'search', placeholder: T("Filter the results"), 'aria-label': T("Filter the results"), oninput: e => { look.text = e.target.value.toLowerCase(); again(); }})};
    const q = drawCards.parts; box.replaceChildren(q.head, h('div', {class: 'finder'}, q.chips, q.name, q.kind, q.input), q.grid, q.rest);
  }
  const q = drawCards.parts, levels = new Map(), option = (list, value, all) => [h('option', {value: ''}, all), ...list.map(x => h('option', {value: x, selected: x === value}, x))];
  for (const r of data.rows) { const l = levels.get(r.code) || {name: r.status, n: 0}; l.n++; levels.set(r.code, l); }
  q.head.replaceChildren(h('div', {class: 'row'}, scanPick() || ''), h('div', {class: 'muted'}, data.kind === 'domain' ? T("Subdomains: {n}", {n: big(data.rows.length)}) : T("Accounts: {n}. The same username does not prove the same person.", {n: big(data.rows.length)})));
  if (data.problem) q.head.append(h('p', {class: 'item bad'}, '⚠ ' + data.problem, ' ', h('button', {onclick: () => show('network')}, T("Network"))));
  if (data.wildcard) q.head.append(h('p', {class: 'muted small'}, '⚠ ' + T("This domain answers for every name, also for made-up ones (wildcard DNS). These names prove nothing by themselves: {n}", {n: big(data.wildcard)})));
  if (data.map?.places.length) q.head.append(h('button', {class: 'where', onclick: () => show('map')}, icon('map'), `${T("Places in the profiles")}: ${data.map.places.slice(0, 4).map(p => p.name).join(S.language === 'ar' ? '، ' : ', ')}${data.map.places.length > 4 ? ' …' : ''} · ${T("Show on the map")}`));
  q.chips.replaceChildren(...[['', {name: T("all"), n: data.rows.length}], ...levels].map(([k, l]) => h('button', {'aria-pressed': look.level === k, onclick: () => { look.level = k; look.limit = 60; drawCards(); }}, `${l.name} ${big(l.n)}`)));
  const kinds = [...new Set(data.rows.map(r => r.category).filter(Boolean))].sort(), names = data.usernames?.length > 1 ? data.usernames.map(u => u.username) : [];
  if (q.kind.length !== kinds.length + 1) q.kind.replaceChildren(...option(kinds, look.kind, T("All kinds of sites")));
  if (q.name.length !== names.length + 1) q.name.replaceChildren(...option(names, look.name, T("All usernames")));
  q.kind.hidden = kinds.length < 2; q.name.hidden = !names.length;
  const list = data.rows.filter(r => (!look.level || r.code === look.level) && (!look.kind || r.category === look.kind) && (!look.name || r.username.toLowerCase() === look.name.toLowerCase())
    && (!look.text || [r.name, r.about, r.status, r.category || '', ...(r.keywords || []), ...Object.values(r.details)].join(' ').toLowerCase().includes(look.text)));
  arrange(q.grid, list.slice(0, look.limit).map(cardOf));
  for (const id of graph.selected) shown.get(id)?.el.classList.add('on');
  q.rest.replaceChildren(...list.length > look.limit ? [h('button', {class: 'go morebar', onclick: () => { look.limit += 120; drawCards(); }}, T("Show more ({n})", {n: big(list.length - look.limit)}))]
    : list.length ? [] : [busy && !data.rows.length ? blank('wait', T("Searching…"), T("Accounts appear here as soon as they are found.")) : blank('search', T("Nothing found"), data.rows.length ? T("No result matches this filter.") : T("Try another spelling, or a wider search."))]);
  if (data.noise?.length) q.rest.append(h('details', {class: 'more noise', open: look.noise, ontoggle: e => { look.noise = e.target.open; }}, h('summary', {}, T("Filtered out as noise: {n}", {n: big(data.noise.length)})),
    h('p', {class: 'muted small'}, T("Parked domains, empty pages, login forms, “not found” pages, and in a search by name the guessed usernames whose page does not show the whole name.")), data.noise.map(x => h('div', {class: 'small'}, web(x.url, x.name), h('span', {class: 'muted'}, ` · ${x.why}`)))));
  if (data.unanswered?.length) q.rest.append(h('details', {class: 'more', open: !!look.hand, ontoggle: e => { look.hand = e.target.open; }}, h('summary', {}, `${T("Open these by hand (they need a browser or a login)")}: ${big(data.unanswered.filter(x => !x.said).length)}`),
    h('p', {class: 'muted small'}, T("These well-known sites did not say whether the account exists. It may exist all the same."), ' ', T("Open the link in your browser, then say what you saw.")), data.unanswered.map(x => h('div', {class: 'small byhand'}, web(x.url, x.name), h('span', {class: 'muted'}, ` · ${x.why}`), ...[[true, 'yes', T("The account exists")], [false, 'no', T("There is no account")]].map(([exists, said, text]) => h('button', {'aria-pressed': x.said === said, onclick: act(async () => { const id = table; await api('mark', {job: id, account: x.key, exists}); await load(id); })}, text))))));
  if (data.kind === 'people') act(faces)(table);
}
// Pictures for the visible cards. They stay in memory, like those of the page "Profile pictures".
function faceKeys(job) {
  const mark = `${job} ${scans[job]?.rows.length}`;
  if (faceKeys.mark !== mark) { faceKeys.mark = mark; faceKeys.list = api('previews', undefined, {job}).then(list => new Map(list.filter(a => a.picture).map(a => [a.id, a.key])), e => { faceKeys.mark = ''; throw e; }); }
  return faceKeys.list;
}
const asked = new Map(); // pictures on their way
async function faceUrl(job, id) { // the address of an account's picture in memory, or ''
  const key = (await faceKeys(job)).get(id), name = `${job}/${key}`; if (!key) return '';
  if (shots.has(name)) return shots.get(name);
  if (!asked.has(name)) asked.set(name, fetch(`/preview/${name}`).then(async r => { const url = r.status === 200 ? URL.createObjectURL(await r.blob()) : ''; shots.set(name, url); return url; }).finally(() => asked.delete(name)));
  return asked.get(name);
}
async function faces(job) {
  const keys = await faceKeys(job), wanted = [...shown.entries()].filter(([id, c]) => c.el.isConnected && !c.asked && keys.has(id));
  for (const [, c] of wanted) c.asked = true;
  const one = async () => {
    for (let next = wanted.shift(); next; next = wanted.shift()) {
      const [id, c] = next, letter = [...c.face.childNodes]; let url;
      try { url = await faceUrl(job, id); } catch { return; }
      if (url) c.face.replaceChildren(h('img', {src: url, alt: '', onerror: () => c.face.replaceChildren(...letter)}));
    }
  };
  await Promise.all([one(), one(), one()]);
}

// Start page: one box for everything
const ENDS = 'com|net|org|io|dev|app|info|edu|gov|me|co|ai|tv|xyz|online|site|store|tech|sa|ae|eg|iq|jo|kw|qa|bh|om|ye|sy|lb|ps|ma|dz|tn|ly|sd|tr|ir|de|fr|es|it|nl|be|ch|at|uk|ie|us|ca|mx|br|ar|ru|ua|pl|cz|se|no|fi|dk|pt|gr|in|cn|jp|kr|au|nz|za|eu';
// Only the numbers that cannot be anything else
const numberKind = text => /^(7656119\d{10}|STEAM_[0-5]:[01]:\d+|\[U:1:\d+\])$/i.test(text) ? 'steam' : /^(https?:\/\/orcid\.org\/)?\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/i.test(text) ? 'orcid' : '';
function guess(text) {
  text = text.trim();
  if (numberKind(text)) return 'number';
  if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(text)) return 'email';
  if (/^https?:\/\/[^/]+\/./i.test(text)) return 'profile';
  if (/^\+?[\d\s().-]{7,}$/.test(text) && text.replace(/\D/g, '').length >= 7) return 'phone';
  if (new RegExp(`^(https?://)?([a-z0-9-]+\\.)+(${ENDS})/?$`, 'i').test(text)) return 'subdomains';
  return /[^\s,،]\s+[^\s,،]/.test(text) && !/[,،]/.test(text) ? 'name' : 'username';
}
function drawHome() {
  const values = drafts.home = {text: '', depth: 'quick', ...drafts.home}, pills = h('div', {class: 'pills', role: 'group', 'aria-label': T("What are you looking for?")}), what = h('p', {class: 'what'}), seg = h('div', {role: 'group', 'aria-label': T("How widely to search")});
  const KINDS = [['username', 'username', T("Username"), T("Finds the accounts that use this username.")], ['number', 'number', T("Account number"), T("Finds the account behind a number such as a Steam ID.")], ['name', 'person', T("Full name"), T("Finds profiles that show this name.")], ['email', 'email', T("E-mail"), T("Searches for the whole address: accounts, names and pages that show exactly it.")],
    ['phone', 'phone', T("Phone number"), T("Shows the country and the kind of number, without asking anybody.")], ['subdomains', 'domain', T("Domain"), T("Finds subdomains and registration in public records.")], ['profile', 'page', T("Profile page"), T("Reads one page and the accounts it links to.")]];
  const kind = () => values.kind || guess(values.text);
  const draw = () => {
    pills.replaceChildren(...KINDS.map(([k, i, l]) => h('button', {type: 'button', 'aria-pressed': k === kind(), onclick: () => { values.kind = k; draw(); input.focus(); }}, icon(i), l)));
    what.textContent = KINDS.find(x => x[0] === kind())[3];
    seg.hidden = !['username', 'name'].includes(kind());
    seg.replaceChildren(segments(DEPTH(), values.depth, k => { values.depth = k; draw(); seg.querySelector(`[data-value=${k}]`).focus(); }), h('div', {class: 'muted small'}, DEPTH().find(o => o[0] === values.depth)[2]));
  };
  const input = h('input', {id: 'ask', type: 'text', value: values.text, dir: 'auto', autocomplete: 'off', spellcheck: false, maxLength: 2000, placeholder: T("Username, name, e-mail, number or domain"), 'aria-label': T("What are you looking for?"), oninput: e => { values.text = e.target.value; values.kind = null; draw(); }});
  const start = e => {
    e.preventDefault(); const text = values.text.trim(), k = kind(); if (!text) { input.focus(); return; }
    values.text = ''; values.kind = null;
    if (k === 'email') { checkMail(text); return; }
    if (k === 'number') { const type = numberKind(text); show(k, {usernames: text, ...(type && {id_type: type})}, !!type); return; }
    show(k, {username: {usernames: text, depth: values.depth}, name: {name: text, depth: values.depth}, phone: {number: text}, subdomains: {domain: text}, profile: {url: text}}[k], true);
  };
  const tile = (id, i, title, text) => h('button', {onclick: () => show(id)}, h('span', {class: 'badge'}, icon(i)), h('span', {}, h('b', {}, title), h('span', {class: 'muted small'}, text)));
  const recent = h('div', {class: 'tilesgrid'}), list = () => recent.replaceChildren(...S.saved.slice(0, 6).map(s => h('div', {class: 'savedtile'}, h('button', {onclick: act(() => openSaved(s.folder))}, h('span', {class: 'badge'}, icon(s.kind === 'domain' ? 'domain' : 'person')), h('span', {}, h('b', {class: 'cut', dir: 'auto'}, s.title), h('span', {class: 'muted small'}, h('bdi', {dir: 'ltr'}, s.date)))),
    h('button', {class: 'bin danger', title: T("Delete"), 'aria-label': T("Delete {name}", {name: s.title}), onclick: act(async () => { try { await removeSaved([s]); } finally { last.hidden = !S.saved.length; list(); } })}, icon('trash')))));
  const last = h('div', {hidden: !S.saved.length}, h('div', {class: 'headrow'}, h('h2', {}, T("Your saved searches")), h('button', {class: 'link', onclick: () => show('saved')}, T("Manage all"))), recent);
  list(); draw();
  $('#home').replaceChildren(h('div', {}, h('h1', {}, T("Who are you looking for?")), h('p', {class: 'lead'}, T("Write what you know. The kind is recognised by itself.")),
    h('form', {class: 'ask', onsubmit: start}, icon('search'), input, h('button', {class: 'primary', type: 'submit'}, T("Search"))), pills, what, seg,
    h('h2', {}, T("Or choose a task")), h('div', {class: 'tilesgrid'}, tile('list', 'list', T("List of usernames"), T("Search for many names from a text file")), tile('person', 'bell', T("Watch a person"), T("Be told when something changes")), tile('photos', 'image', T("Profile pictures"), T("See the pictures of the accounts found")),
      tile('document', 'file', T("Document"), T("Who wrote this file, and when?")), tile('evidence', 'shield', T("Evidence"), T("Keep proof of pages before they change")), tile('map', 'map', T("Map of places"), T("Places that the profiles state"))), last));
  input.focus();
  act(async () => { const now = await api('saved'); if (JSON.stringify(now) === JSON.stringify(S.saved)) return; S.saved = now; last.hidden = !now.length; list(); })();
}

// Table of one scan
const filterTable = text => { const input = $('#tableview input'); if (input) { input.value = text; input.dispatchEvent(new Event('input')); } };
let table = null, sorting = ['', 1];
function drawTable() {
  const box = $('#tableview'), ids = Object.keys(scans);
  if (!scans[table]) table = ids.at(-1) || null;
  if (scopeGraph()) { if ($('#graphview').hidden) graph.stale = true; else graph.arrange(true); refresh(); return; }
  drawCards(); drawSummary(); drawMap();
  if (box.hidden) return;
  const data = scans[table];
  if (!data) { box.replaceChildren(h('p', {class: 'muted'}, h('span', {class: 'filterbar'}, T("No results yet")))); return; }
  const old = box.querySelector('input')?.value || '', tbody = h('tbody'), columns = [['status', T("Result")], ['score', data.kind === 'domain' ? 'HTTP' : T("Score")], ['name', data.kind === 'domain' ? T("Subdomain") : T("Account")], ['about', T("Details")], ['why', data.kind === 'domain' ? T("Sources") : T("Evidence")]];
  const fill = () => {
    more.textContent = '';
    const q = input.value.toLowerCase(), [key, way] = sorting;
    let rows = data.rows.filter(r => !q || [r.status, r.name, r.about, r.why, r.category || '', ...(r.keywords || []), ...Object.values(r.details)].join(' ').toLowerCase().includes(q));
    if (key) rows = rows.sort((a, b) => way * (typeof a[key] === 'number' ? a[key] - b[key] : a[key].localeCompare(b[key])));
    if (rows.length > 1000) more.textContent = T("Showing the first 1000 of {n}. Use the filter to find others.", {n: rows.length});
    tbody.replaceChildren(...rows.slice(0, 1000).map(r => h('tr', {class: graph.selected.has(r.id) ? 'on' : '', tabIndex: 0, onkeydown: e => { if (e.key === 'Enter') pick(r); }, onclick: () => pick(r), ondblclick: () => { tab('graph'); graph.focus(r.id); }},
      h('td', {}, h('span', {class: 'tag ' + r.code.replaceAll(' ', '-')}, r.status)), h('td', {}, r.score || ''), h('td', {class: 'any', dir: 'auto'}, r.name), h('td', {class: 'any', dir: 'auto'}, r.about, ...(r.keywords || []).map(k => h('span', {class: 'tag confirmed'}, k))), h('td', {class: 'muted small'}, r.why))));
  };
  const more = h('p', {class: 'muted filterbar'}), input = h('input', {type: 'search', value: old, placeholder: T("Filter"), 'aria-label': T("Filter"), oninput: fill});
  box.replaceChildren(h('div', {class: 'filterbar'}, scanPick(), input,
    h('span', {class: 'muted small'}, Object.entries(data.counts).map(([k, n]) => `${k}: ${n}`).join(' · '))),
    h('table', {}, h('thead', {}, h('tr', {}, columns.map(([k, l]) => h('th', {}, h('button', {onclick: () => { sorting = [k, sorting[0] === k ? -sorting[1] : 1]; fill(); }}, l))))), tbody), more,
    data.groups?.length ? h('div', {class: 'filterbar'}, h('div', {}, data.groups.map(g => h('details', {}, h('summary', {}, `${T("Same owner")}: ${g.accounts} · ${g.level} (${g.score}/100)`), h('ul', {}, g.evidence.map(e => h('li', {class: 'any', dir: 'auto'}, e))))))) : '',
    data.changes.length ? h('div', {class: 'filterbar'}, h('div', {class: 'grow'}, h('h3', {}, T("Changes")), changeList(data.changes))) : '');
  fill();
}
function markTab() { // the line under the open tab slides to it
  const on = $('#tabs [aria-selected=true]'), mark = $('#tabs .mark'); if (!on || !mark || !on.offsetWidth) return;
  mark.style.width = on.offsetWidth + 'px'; mark.style.transform = `translateX(${on.offsetLeft}px)`;
}
new ResizeObserver(markTab).observe($('#tabs'));
function tab(name, stay) { // stay: only prepares the view, without leaving the current page
  document.body.dataset.tab = name;
  if (!stay && ['home', 'tool'].includes(document.body.dataset.mode)) mode('results');
  for (const b of document.querySelectorAll('#tabs [role=tab]')) b.setAttribute('aria-selected', b.dataset.tab === name);
  for (const v of ['cards', 'graph', 'table', 'summary', 'map']) $(`#${v}view`).hidden = name !== v;
  markTab();
  if (name === 'graph') graph.resize(); else drawTable();
}


// Details of the selection
function details(nodes = []) {
  const box = $('#details');
  document.body.classList.toggle('picked', nodes.length > 0);
  for (const el of document.querySelectorAll('.acc.on')) el.classList.remove('on');
  if (!nodes.length) { box.replaceChildren(); return; }
  for (const n of nodes) shown.get(n.id)?.el.classList.add('on');
  const close = h('button', {class: 'close', title: T("Close"), 'aria-label': T("Close"), onclick: () => { graph.select([]); details(); }}, '×');
  if (nodes.length > 1) {
    box.replaceChildren(close, h('h2', {}, T("Selected: {n}", {n: nodes.length})), h('div', {class: 'actions'}, manyTransforms(nodes).map(([i, l, f]) => h('button', {onclick: f}, icon(i), l)), h('button', {onclick: () => copy(nodes.map(n => n.url || plain(n)).join('\n'))}, icon('copy'), T("Copy")), h('button', {class: 'danger', onclick: () => graph.remove(nodes.map(n => n.id))}, icon('trash'), T("Remove from the graph"))),
      ...nodes.slice(0, 60).map(n => link(n)));
    return;
  }
  const n = nodes[0], rows = Object.values(scans).map(s => s.rows.find(r => r.id === n.id)).filter(Boolean), r = rows.at(-1);
  const near = [...graph.edges.values()].filter(e => e.source === n.id || e.target === n.id);
  box.replaceChildren(close, h('div', {class: 'row'}, h('span', {class: `t-icon t-${n.type}`}, icon(n.type)), h('span', {class: 'muted'}, typeName(n.type))), h('h2', {class: 'any'}, h('bdi', {}, n.label)),
    r ? h('div', {class: 'row'}, h('span', {class: 'tag ' + r.code.replaceAll(' ', '-')}, r.status), r.score ? h('span', {class: 'muted'}, n.type === 'account' ? `${r.score}/100` : `HTTP ${r.score}`) : '') : '',
    n.note ? h('p', {}, n.note) : '', n.comment ? h('p', {class: 'item any', dir: 'auto'}, n.comment) : '', r?.keywords?.length ? h('p', {}, r.keywords.map(k => h('span', {class: 'tag confirmed'}, k))) : '', r?.archive ? h('p', {}, web(r.archive, T("archived copy"))) : '', n.url ? h('p', {class: 'small any', dir: 'ltr'}, n.url) : '',
    h('div', {class: 'actions'}, transforms(n).map(([i, l, f]) => h('button', {onclick: f}, icon(i), l)), h('button', {onclick: () => writeNote([n.id])}, icon('note'), T("Write a note")), h('button', {onclick: () => copy(plain(n))}, icon('copy'), T("Copy")), h('button', {class: 'danger', onclick: () => graph.remove([n.id])}, icon('trash'), T("Remove from the graph"))),
    r ? h('dl', {}, Object.entries(r.details).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {dir: 'auto'}, v)])) : '',
    r?.leads?.length ? h('h3', {}, T("Leads from this profile")) : '', ...(r?.leads || []).map(leadRow),
    r?.why ? h('h3', {}, n.type === 'domain' ? T("Sources") : T("Evidence")) : '', r?.why ? h('p', {class: 'small muted'}, r.why) : '',
    near.length ? h('h3', {}, `${T("Links")} (${near.length})`) : '', ...near.sort((a, b) => b.weight - a.weight).slice(0, 80).map(e => h('div', {class: 'row'}, link(graph.nodes.get(e.source === n.id ? e.target : e.source), `${e.label || edgeName(e.type)} · ${e.weight}`), h('button', {class: 'link', title: T("Remove this link"), 'aria-label': T("Remove this link"), onclick: () => graph.unlink(e)}, '×'))));
}
// The same search for several selected elements
function manyTransforms(nodes) {
  const names = [...new Set(nodes.filter(n => n.type === 'username' || n.type === 'account').map(plain))].filter(x => !/\s/.test(x)), mails = nodes.filter(n => n.type === 'email').map(plain), out = [];
  if (names.length) out.push(['username', T("Find accounts with these usernames: {n}", {n: names.length}), () => show('username', {usernames: names.join(' ')})]);
  if (mails.length) out.push(['email', T("Check these addresses: {n}", {n: mails.length}), () => checkMail(mails.join(' '))]);
  return out;
}
const link = (n, note) => h('button', {class: 'link cut grow', title: n.label, onclick: () => graph.focus(n.id)}, h('span', {class: `dot t-${n.type}`}), ' ', h('bdi', {}, n.label), note && h('span', {class: 'muted small'}, ' ' + note));
async function copy(text) { await navigator.clipboard.writeText(text); toast(T("Copied")); }

function closeMenu() { $('#menu').hidden = true; }
function openMenu(title, items, x, y, extra) {
  const box = $('#menu');
  box.replaceChildren(title ? h('div', {class: 'title cut', dir: 'auto'}, title) : '', ...items.map(([i, l, f]) => h('button', {role: 'menuitem', onclick: () => { closeMenu(); f(); }}, icon(i), l)), extra || '');
  box.hidden = false;
  box.style.left = Math.max(4, Math.min(x, innerWidth - box.offsetWidth - 6)) + 'px'; box.style.top = Math.max(4, Math.min(y, innerHeight - box.offsetHeight - 6)) + 'px';
  box.querySelector('button').focus();
}
function pickOne(text) { // the next click on an element answers
  tab('graph'); const hint = $('#hint'); hint.textContent = text; hint.hidden = false; $('#canvas').focus(); $('#canvas').style.cursor = 'crosshair';
  graph.pick?.(null);
  return new Promise(done => { graph.pick = n => { hint.hidden = true; $('#canvas').style.cursor = ''; done(n); }; });
}
async function findPath(id) {
  const other = await pickOne(T("Click the other element. Esc cancels."));
  if (!other || !graph.nodes.has(id)) return;
  const ids = graph.path(id, other.id); if (ids.length) graph.select(ids); else toast(T("No connection found"));
}
async function linkTo(id) {
  const other = await pickOne(T("Click the other element. Esc cancels."));
  if (!other || other.id === id || !graph.nodes.has(id)) return;
  const label = await prompt(T("Name of the link"), ''); if (label === null) return;
  graph.put({nodes: [], edges: [{source: id, target: other.id, type: 'manual', label: label || T("linked by hand"), weight: 100}]});
}
async function writeNote(ids) {
  const text = await prompt(T("Note"), graph.nodes.get(ids[0])?.comment || '', true); if (text !== null) graph.edit(ids, {comment: text});
}
function prompt(title, value, long, yes = T("Save")) { // null: cancelled
  const d = $('#dialog'), input = h(long ? 'textarea' : 'input', {value, maxLength: 2000, dir: 'auto', 'aria-label': title});
  return new Promise(done => {
    d.replaceChildren(h('form', {onsubmit: e => { e.preventDefault(); done(input.value.trim()); d.close(); }}, h('h2', {}, title), h('p', {}, input), h('div', {class: 'row'}, h('button', {class: 'primary'}, yes), h('button', {type: 'button', onclick: () => d.close()}, T("Cancel")))));
    d.onclose = () => done(null); d.showModal(); input.focus();
  });
}
function menu(n, x, y) {
  const item = (...a) => a;
  if (n) {
    const ids = [...graph.selected], one = ids.length === 1;
    const swatches = h('div', {class: 'swatches'}, [0, 1, 2, 3, 4].map(f => h('button', {class: 'f' + f, title: f ? T("Mark with this colour") : T("No mark"), 'aria-label': f ? `${T("Mark with this colour")} ${f}` : T("No mark"), onclick: () => { closeMenu(); graph.edit(ids, {flag: f}); }}, f ? '' : '×')));
    openMenu(one ? n.label : T("Selected: {n}", {n: ids.length}), [...(one ? transforms(n) : manyTransforms(ids.map(i => graph.nodes.get(i)))),
      item('note', T("Write a note"), act(() => writeNote(ids))), ...(one ? [item('link', T("Link to…"), act(() => linkTo(n.id))), item('path', T("Find the path to…"), act(() => findPath(n.id)))] : []),
      item('eye', T("Select its neighbours"), () => graph.select(new Set(ids.flatMap(i => [i, ...graph.links.get(i)])))), item('copy', T("Copy"), act(() => copy(ids.map(i => plain(graph.nodes.get(i))).join('\n')))), item('trash', T("Remove from the graph"), () => graph.remove(ids))], x, y, swatches);
  } else openMenu('', [...['username', 'person', 'domain', 'email'].map(k => item(k, T("Add: {type}", {type: typeName(k)}), () => addEntity(k, x, y))), item('fit', T("Show everything"), () => graph.fit())], x, y);
}
function addEntity(type, x, y) {
  const d = $('#dialog'), input = h('input', {type: 'text', required: true, maxLength: 200, dir: 'auto', 'aria-label': typeName(type)});
  d.onclose = null;
  d.replaceChildren(h('form', {onsubmit: e => {
    e.preventDefault(); const label = ['domain', 'email'].includes(type) ? input.value.trim().toLowerCase() : input.value.trim(); if (!label) return;
    d.close(); tab('graph');
    const id = `${type}:${label.toLowerCase()}`, spot = x === undefined ? {x: graph.width / 2, y: graph.height / 2} : graph.at({clientX: x, clientY: y}), first = !graph.nodes.size;
    if (first) { graph.view = {x: graph.width / 2, y: graph.height / 2, k: 1}; }
    graph.put({nodes: [{id, type, label}], edges: []}, first ? {x: 0, y: 0} : graph.world(spot)); graph.select([id]);
  }}, h('h2', {}, T("Add: {type}", {type: typeName(type)})), h('p', {}, input), h('div', {class: 'row'}, h('button', {class: 'primary'}, T("Add")), h('button', {type: 'button', onclick: () => d.close()}, T("Cancel")))));
  d.showModal(); input.focus();
}

function refresh() {
  const count = {}, inside = [...graph.nodes.values()].filter(n => graph.inScope(n));
  for (const n of inside) count[n.type] = (count[n.type] || 0) + 1;
  const dead = inside.filter(n => n.state === 'not resolved').length;
  const which = graph.scans.size > 1 && h('label', {}, h('select', {class: 'which', 'aria-label': T("Scan"), onchange: e => { scopeGraph.all = !e.target.value; if (e.target.value) table = e.target.value; scopeGraph(); graph.arrange(true); refresh(); drawJobs(); }},
    h('option', {value: '', selected: !graph.only}, T("All searches")), [...graph.scans.keys()].map(i => h('option', {value: i, selected: graph.only === i}, jobs.find(j => j.id === i)?.title || i))));
  $('#legend').replaceChildren(...which ? [which] : [], ...Object.keys(TYPES).filter(k => count[k]).map(k => h('button', {'aria-pressed': !graph.hiddenTypes.has(k), title: T("Show or hide"), onclick: () => { graph.hiddenTypes.has(k) ? graph.hiddenTypes.delete(k) : graph.hiddenTypes.add(k); refresh(); graph.arrange(); }}, h('span', {class: `dot t-${k}`}), `${typeName(k)} ${count[k]}`)),
    dead ? h('button', {id: 'dead', 'aria-pressed': !graph.hideDead, onclick: () => { graph.hideDead = !graph.hideDead; refresh(); graph.arrange(true); }}, `${T("without DNS")} ${dead}`) : '',
    count.account ? h('label', {}, T("Accounts:"), h('select', {onchange: e => { graph.minScore = +e.target.value; graph.arrange(true); }}, [[0, T("all")], [45, T("probable or better")], [70, T("confirmed only")]].map(([v, l]) => h('option', {value: v, selected: graph.minScore === v}, l)))) : '');
  $('#empty').hidden = graph.nodes.size > 0;
  if (!graph.selected.size) { if (!pick.alone) details(); } else details([...graph.selected].map(i => graph.nodes.get(i)).filter(Boolean));
  drawTable();
}
async function download(name, blob) { const a = h('a', {href: URL.createObjectURL(blob), download: name}); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000); }

