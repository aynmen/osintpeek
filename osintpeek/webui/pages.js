// The pages: one form per feature, and what they show at once.
'use strict';

// Entities and what can be done with them (the "transforms")
const TYPES = {person: "Person", username: "Username", account: "Account", email: "E-mail", domain: "Domain", address: "IP address", network: "Network"};
const typeName = k => ({person: T("Person"), username: T("Username"), account: T("Account"), email: T("E-mail"), domain: T("Domain"), address: T("IP address"), network: T("Network")})[k] || k;
const edgeName = k => ({owns: T("owns"), used_on: T("used on"), mentions: T("mentions"), links_to: T("links to"), name_server: T("name server"), mail_server: T("mail server"), has_subdomain: T("subdomain of"), resolves_to: T("resolves to"), part_of: T("part of"), leads_to: T("leads to")})[k] || k;
const plain = n => n.type === 'person' ? n.label.replace(/ #\d+$/, '') : n.type === 'account' ? n.label.slice(n.label.lastIndexOf(': ') + 2) : n.label;
function transforms(n) {
  const list = [];
  if (n.type === 'username' || n.type === 'account' && !n.label.includes(' (number): ')) list.push(['username', T("Find accounts with this username"), () => show('username', {usernames: plain(n)}, true)]);
  if (n.type === 'username' || n.type === 'email') list.push(['chain', T("Follow the trail from here"), () => show('chain', {usernames: plain(n)}, true)]);
  if (n.type === 'person' && plain(n) !== '?') list.push(['person', T("Search for this name"), () => show('name', {name: plain(n)}, true)]);
  if (n.type === 'email') list.push(['email', T("Search for this address"), () => checkMail(plain(n))]);
  if (['username', 'person', 'email'].includes(n.type) && plain(n) !== '?') list.push(['search', T("Web searches"), () => show('links', {text: plain(n)}, true)]);
  if (n.type === 'domain') list.push(['domain', T("Find subdomains"), () => show('subdomains', {domain: plain(n)}, true)], ['dns', T("Show its DNS records"), () => show('dns', {domain: plain(n)}, true)], ['pulse', T("Live check…"), () => show('probe', {domain: plain(n)})]);
  const url = n.url || (n.type === 'domain' ? 'https://' + n.label : '');
  if (n.type === 'account' && /^https?:/.test(url)) list.push(['page', T("Read this profile page"), () => show('profile', {url}, true)]);
  if (/^https?:\/\//.test(url)) list.unshift(['open', T("Open the page"), () => window.open(url, '_blank', 'noopener,noreferrer')]);
  return list;
}

// Pages: one per feature
const TEXT = (name, label, more = {}) => ({kind: 'text', name, label, ...more});
const CHECK = (name, label, more = {}) => ({kind: 'check', name, label, ...more});
const DEPTH = () => [['quick', T("Quick"), T("Quick: well-known sites, 1 to 2 minutes")], ['normal', T("Normal"), T("Normal: thousands of sites, about 6 minutes")], ['full', T("Full"), T("Full: every small forum, much longer")], ['widest', T("Widest"), T("Widest: also the smallest servers and wikis, the slowest of all")]];
const depth = () => ({kind: 'seg', name: 'depth', label: T("How widely to search"), options: DEPTH()});
function segments(options, value, choose) {
  return h('div', {class: 'seg'}, options.map(([k, l, tip]) => h('button', {type: 'button', title: tip, 'data-value': k, 'aria-pressed': k === value, onclick: () => choose(k)}, l)));
}
const filters = () => [{kind: 'select', name: 'category', label: T("Only this kind of site"), options: [['', T("all")], ...S.categories.map(c => [c, T(c)])]}, TEXT('country', T("Only sites of these countries"), {ltr: true, hint: 'fr,de,sa / !ru'}), TEXT('keywords', T("Mark pages that contain these words"), {hint: T("Separate several with commas.")})];
const SMART = () => CHECK('smart', T("Also try likely variations: separators, digits, other spellings, Arabic and Latin script (slower)"));
const YEAR = () => TEXT('year', T("A year that may stand in the username, for the variations"), {ltr: true, hint: '1990'});
const blocked = () => [CHECK('browser', T("Recheck blocked sites with a browser (slower)"), {needs: 'browser'}), CHECK('by_hand', T("Show me the pages that ask for a check, so that I can complete it"))];
const hidden = () => [CHECK('tor', T("Also ask .onion sites (Tor must be running)")), CHECK('i2p', T("Also ask .i2p sites (I2P must be running)"))];
const NUMBERS = [['steam', 'Steam'], ['vk', 'VK'], ['ok', 'OK.ru'], ['github', 'GitHub'], ['stackoverflow', 'Stack Overflow'], ['osu', 'osu!'], ['deezer', 'Deezer'], ['bilibili', 'Bilibili'], ['blogger', 'Blogger'], ['yelp', 'Yelp'], ['yandex', 'Yandex Reviews'], ['orcid', 'ORCID']];
const extras = () => [CHECK('archive', T("Look up how old the profiles are (Internet Archive)")), CHECK('screenshots', T("Take screenshots of confirmed profiles"), {needs: 'browser'})];
const PAGES = () => [
  [T("People"), [
    {id: 'username', icon: 'username', name: T("Username"), help: T("Finds the accounts that use a username."), button: T("Search"),
      fields: [TEXT('usernames', T("Username"), {hint: T("Separate several with spaces."), ltr: true}), SMART(), depth()],
      more: [YEAR(), CHECK('variants', T("Also try john_doe, john.doe, johndoe")), CHECK('deep', T("Also search other usernames that two profiles link to")), CHECK('compare_photos', T("Link accounts that use the same picture"), {needs: 'pictures'}), ...blocked(), CHECK('strict', T("Only confirmed accounts")), CHECK('no_branch', T("Do not follow links on profiles")), ...extras(), ...hidden(), ...filters(), TEXT('only', T("Only these sites"), {ltr: true}), TEXT('exclude', T("Skip these sites"), {ltr: true})]},
    {id: 'number', icon: 'number', name: T("Account number"), help: T("Finds the account behind a number such as a Steam ID, and the username that belongs to it. Numbers stay the same when somebody changes the name."), button: T("Search"),
      fields: [{kind: 'select', name: 'id_type', label: T("The number belongs to"), options: [['', T("Choose")], ...NUMBERS]}, TEXT('usernames', T("Account number"), {hint: T("Separate several with spaces."), ltr: true})],
      more: [...blocked(), ...extras()]},
    {id: 'list', icon: 'list', name: T("List of usernames"), help: T("Searches for every username of a list and shows the result of each one."), button: T("Search for all"),
      fields: [{kind: 'lines', name: 'usernames', label: T("Usernames, one per line")}, depth()],
      more: [CHECK('strict', T("Only confirmed accounts")), CHECK('variants', T("Also try john_doe, john.doe, johndoe")), CHECK('no_branch', T("Do not follow links on profiles")), ...blocked(), CHECK('compare_photos', T("Link accounts that use the same picture"), {needs: 'pictures'}), TEXT('only', T("Only these sites"), {ltr: true}), ...filters()]},
    {id: 'name', icon: 'person', name: T("Full name"), help: T("Finds profiles that show the whole name, in the language in which you write it. Many people share a name, so check every result."), button: T("Search"),
      fields: [TEXT('name', T("Full name")), CHECK('name_only', T("Do not guess usernames from the name")), SMART(), depth()],
      more: [YEAR(), CHECK('compare_photos', T("Link accounts that use the same picture"), {needs: 'pictures'}), ...blocked(), CHECK('strict', T("Only confirmed accounts")), ...extras(), ...filters()]},
    {id: 'chain', icon: 'chain', name: T("Follow the trail"), help: T("Starts with an e-mail address or a username and follows the addresses and accounts that the profiles state. Every step is shown with its reason."), button: T("Search"),
      fields: [TEXT('usernames', T("E-mail address or username"), {ltr: true, hint: T("Separate several with spaces.")}), {kind: 'select', name: 'steps', label: T("How many steps"), options: [['2', T("2 steps")], ['1', T("1 step: the closest only")], ['3', T("3 steps: more, but less certain")]]}, depth()], more: [CHECK('compare_photos', T("Link accounts that use the same picture"), {needs: 'pictures'}), ...extras(), ...filters(), TEXT('only', T("Only these sites"), {ltr: true})]},
    {id: 'person', icon: 'bell', name: T("Watch a person"), help: T("Repeats a username search and reports new and deleted accounts, new names, links and pictures, also as a desktop notification. It runs while this program is open, and its results are saved."), button: T("Start watching"),
      fields: [TEXT('usernames', T("Username"), {hint: T("Separate several with spaces."), ltr: true}), {kind: 'number', name: 'hours', label: T("Hours between checks"), value: 24, min: 1, max: 720}, depth()], more: [TEXT('only', T("Only these sites"), {ltr: true})]},
    {id: 'photos', icon: 'image', name: T("Profile pictures"), page: photosPage},
    {id: 'email', icon: 'email', name: T("E-mail"), page: emailPage},
    {id: 'phone', icon: 'phone', name: T("Phone number"), page: phonePage},
  ]],
  [T("More about people"), [
    {id: 'ideas', icon: 'bulb', name: T("Username ideas"), help: T("Joins two to four words in every usual way, such as janedoe and doe_jane, and searches all of them."), button: T("Search"),
      fields: [TEXT('usernames', T("Words"), {hint: T("Separate several with spaces."), ltr: true}), depth()], more: [CHECK('strict', T("Only confirmed accounts")), ...extras(), ...filters()]},
    {id: 'profile', icon: 'page', name: T("Read a profile"), page: profilePage},
    {id: 'links', icon: 'search', name: T("Web searches"), page: linksPage},
    {id: 'document', icon: 'file', name: T("Document"), page: documentPage},
    {id: 'breach', icon: 'leak', name: T("My address in leaks"), page: breachPage},
  ]],
  [T("Domains"), [
    {id: 'subdomains', icon: 'domain', name: T("Subdomains"), help: T("Collects subdomains, registration and networks from public records. The domain itself is not contacted."), button: T("Search"),
      fields: [TEXT('domain', T("Domain"), {ltr: true, hint: 'example.com'}), TEXT('username', T("Look for this username in the names (optional)"), {ltr: true}), {kind: 'saved', name: 'people', label: T("Link with a saved search (optional)"), only: 'people'}]},
    {id: 'dns', icon: 'dns', name: T("DNS records"), page: dnsPage},
    {id: 'probe', icon: 'pulse', name: T("Live check"), help: T("Visits the start page of every subdomain: status, title, software, open login pages, takeover hints."), button: T("Start the check"),
      fields: [TEXT('domain', T("Domain"), {ltr: true, hint: 'example.com'}), TEXT('scope', T("Only these hosts (optional)"), {ltr: true}), CHECK('screenshots', T("Take screenshots"), {needs: 'browser'}), CHECK('authorized', T("I own this domain or have permission to test it"))]},
    {id: 'watch', icon: 'clock', name: T("Watch a domain"), help: T("Repeats the subdomain search and lists what changed. It runs while this program is open, and its results are saved."), button: T("Start watching"),
      fields: [TEXT('domain', T("Domain"), {ltr: true, hint: 'example.com'}), {kind: 'number', name: 'hours', label: T("Hours between checks"), value: 24, min: 1, max: 720}]},
  ]],
  [T("Results"), [
    {id: 'saved', icon: 'folder', name: T("Saved scans"), page: savedPage},
    {id: 'map', icon: 'map', name: T("Map of places"), page: mapPage},
    {id: 'evidence', icon: 'shield', name: T("Evidence"), page: evidencePage},
    {id: 'ai', icon: 'pen', name: T("AI summary"), page: aiPage},
    {id: 'compare', icon: 'compare', name: T("Compare scans"), page: comparePage},
    {id: 'share', icon: 'share', name: T("Copy for sharing"), page: sharePage},
  ]],
  [T("Settings"), [
    {id: 'sites', icon: 'list', name: T("Site list"), page: sitesPage},
    {id: 'sources', icon: 'plug', name: T("Sources"), page: sourcesPage},
    {id: 'network', icon: 'gear', name: T("Network"), page: networkPage},
    {id: 'program', icon: 'shield', name: T("Program"), page: programPage},
    {id: 'assistant', icon: 'robot', name: T("AI programs"), page: assistantPage},
  ]],
];
let current = 'home', drafts = {};
const pages = () => PAGES().flatMap(g => g[1]);

// What the window shows: home, tool (one page), split (a form beside the results) or results
function mode(name) {
  document.body.dataset.mode = name; document.body.classList.remove('nav');
  const at = name === 'results' ? 'results' : current;
  for (const b of document.querySelectorAll('#features button[data-page]')) {
    b.setAttribute('aria-current', b.dataset.page === at);
    if (b.dataset.page === at) for (let d = b.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
  }
}
function show(id, values, start) {
  document.body.classList.remove('wide');
  current = id; drafts[id] = {...drafts[id], ...values};
  if (id === 'home') { mode('home'); drawHome(); return; }
  const page = pages().find(p => p.id === id), box = $('#panel');
  const beside = id === 'map' || !page.page && innerWidth > 1000 && (Object.keys(scans).length || graph.nodes.size);
  if (id !== 'map') { graph.select([]); details(); }
  mode(beside ? 'split' : 'tool');
  box.replaceChildren(h('h2', {}, page.name)); box.scrollTop = 0;
  if (page.page) act(page.page)(box, start);
  else form(box, page, start);
}
// The same rules as read_names() on the other side.
function readNames(text) {
  const names = new Map(), bad = []; let count = 0;
  for (const line of text.split(/\r?\n/)) {
    if (line.trim().startsWith('#')) continue;
    for (const word of line.split(/[\s,;،؛]+/)) {
      const name = word.normalize('NFKC').replace(/^@/, ''); if (!name) continue;
      if (name.length > 100 || /^-|\//.test(name)) { bad.push(word); continue; }
      count++; const key = name.toLowerCase(); if (!names.has(key)) names.set(key, name);
    }
  }
  return {names: [...names.values()], bad, twice: count - names.size};
}
async function listText(file) {
  if (file.size > 1e6) throw Object.assign(new Error(T("This file is too large")), {known: true});
  const data = new Uint8Array(await file.arrayBuffer()), start = data[0] << 8 | data[1];
  if (start === 0xfffe || start === 0xfeff) return new TextDecoder(start === 0xfffe ? 'utf-16le' : 'utf-16be').decode(data);
  try { return new TextDecoder('utf-8', {fatal: true}).decode(data); } catch { return new TextDecoder('windows-1256').decode(data); }
}
function listField(f, values) {
  const info = h('div', {class: 'small', role: 'status'}), file = h('input', {type: 'file', accept: '.txt,.csv,text/plain', hidden: true});
  const area = h('textarea', {class: 'names', dir: 'ltr', spellcheck: false, autocomplete: 'off', placeholder: 'jane_doe\njohn.smith\nalice'});
  const count = () => {
    const r = readNames(area.value), sites = S.depths[values.depth || 'quick'];
    info.replaceChildren(...[r.names.length ? h('b', {}, T("Usernames: {n} · Checks: about {m}", {n: big(r.names.length), m: big(r.names.length * sites)})) : '',
      r.twice ? h('div', {class: 'muted'}, T("Repeated, searched once: {n}", {n: r.twice})) : '',
      r.bad.length ? h('div', {class: 'warn'}, T("Left out, because these cannot be usernames: {names}", {names: r.bad.slice(0, 5).map(b => ltr(b.slice(0, 40))).join(', ') + (r.bad.length > 5 ? ` +${r.bad.length - 5}` : '')})) : '',
      r.names.length > 100 ? h('div', {class: 'muted'}, T("A long list takes a while, and some sites may stop answering. You can stop at any time and keep what was found.")) : ''].filter(Boolean));
  };
  const put = text => { area.value = values[f.name] = text; count(); };
  const take = act(async chosen => { if (chosen) put((area.value.trim() ? area.value.trimEnd() + '\n' : '') + (await listText(chosen)).trim()); });
  area.value = values[f.name] || '';
  area.addEventListener('input', () => { values[f.name] = area.value; count(); });
  area.addEventListener('dragover', e => { if (e.dataTransfer.types.includes('Files')) e.preventDefault(); });
  area.addEventListener('drop', e => { if (e.dataTransfer.files.length) { e.preventDefault(); take(e.dataTransfer.files[0]); } });
  file.addEventListener('change', () => { take(file.files[0]).then(() => { file.value = ''; }); });
  setTimeout(() => { count(); area.closest('form')?.addEventListener('change', count); });
  return h('div', {}, h('label', {class: 'field'}, h('span', {}, f.label), area), h('div', {class: 'row'},
    h('button', {type: 'button', onclick: () => file.click()}, T("Choose a text file…")), h('button', {type: 'button', onclick: () => put('')}, T("Clear")), file),
    h('p', {class: 'muted small'}, T("You can also drop a file on the box. Lines that start with # are ignored.")), info);
}
function field(f, values) {
  const set = v => { values[f.name] = v; };
  if (f.kind === 'lines') return listField(f, values);
  if (f.kind === 'seg') {
    const box = h('div', {class: 'field', role: 'group', 'aria-label': f.label}), draw = () => { const now = values[f.name] || f.options[0][0]; box.replaceChildren(h('b', {}, f.label), segments(f.options, now, k => { set(k); draw(); box.querySelector(`[data-value=${k}]`).focus(); box.dispatchEvent(new Event('change', {bubbles: true})); }), h('div', {class: 'muted small'}, f.options.find(o => o[0] === now)[2])); };
    draw(); return box;
  }
  if (f.kind === 'check') {
    const off = f.needs && !S[f.needs];
    return h('label', {class: 'check'}, h('input', {type: 'checkbox', checked: !off && values[f.name] === true, disabled: off, onchange: e => set(e.target.checked)}),
      h('span', {}, f.label, off && h('button', {type: 'button', class: 'link small', onclick: e => { e.preventDefault(); show('program'); }}, T("Install it first"))));
  }
  let input;
  if (f.kind === 'select') input = h('select', {onchange: e => set(e.target.value)}, f.options.map(([v, l]) => h('option', {value: v, selected: values[f.name] === v}, l)));
  else if (f.kind === 'saved') input = h('select', {onchange: e => set(e.target.value)}, h('option', {value: ''}, '—'),
    S.saved.filter(s => !f.only || s.kind === f.only).map(s => h('option', {value: s.folder, selected: values[f.name] === s.folder}, `${s.title} · ${s.date}`)));
  else {
    if (f.kind === 'number' && values[f.name] === undefined) values[f.name] = f.value;
    input = h('input', {type: f.kind === 'number' ? 'number' : 'text', value: values[f.name] ?? '', min: f.min, max: f.max, dir: f.ltr ? 'ltr' : 'auto', placeholder: f.hint && f.ltr && /^\S+$/.test(f.hint) ? f.hint : '', autocomplete: 'off', spellcheck: false, oninput: e => set(e.target.value)});
  }
  return h('label', {class: 'field'}, h('span', {}, f.label), input, f.hint && !/^\S+$/.test(f.hint) && h('span', {class: 'muted small'}, f.hint));
}
function form(box, page, start) {
  const values = drafts[page.id] = drafts[page.id] || {};
  const run = act(async () => {
    const button = el.querySelector('.go'); button.disabled = true;
    try {
      const job = await api('run', {feature: page.id, params: values});
      if (page.id === 'probe') { values.authorized = false; show('probe'); }
      follow(job.id); mode('results'); if (document.body.dataset.tab !== 'graph') tab('cards'); await poll();
    } finally { button.disabled = false; }
  });
  const el = h('form', {noValidate: true, onsubmit: e => { e.preventDefault(); run(); }}, h('p', {class: 'muted'}, page.help), page.fields.map(f => field(f, values)),
    page.more && h('details', {class: 'more', open: page.more.some(f => values[f.name])}, h('summary', {}, T("More options")), page.more.map(f => field(f, values))),
    h('button', {class: 'primary go', type: 'submit'}, page.button));
  box.append(el);
  if (start) run(); else el.querySelector('input, textarea')?.focus();
}

async function checkMail(text) {
  show('email', {addresses: text});
  await act(runMail)();
}
// Asks every public source for one address and draws each answer as soon as it is there
async function ownerOf(address, out) {
  const r = {found: [], empty: [], failed: {}, picture: '', waiting: []};
  const draw = () => { if (out.isConnected) drawOwner(r, out); };
  try { r.waiting = (await api('owner', {address, list: true})).sources; } catch (x) { out.replaceChildren(h('p', {}, x.message)); return; }
  const all = [...r.waiting], forums = all.filter(s => s.startsWith('Forum: ')), queue = all.filter(s => !forums.includes(s)).map(s => [s]);
  while (forums.length) queue.push(forums.splice(0, 8)); // they are quick, so eight are asked in one request
  r.total = all.length; draw();
  const work = async () => {
    for (let sources; (sources = queue.shift()) && out.isConnected;) {
      try {
        const one = await api('owner', {address, sources});
        r.found.push(...one.found); r.empty.push(...one.empty); Object.assign(r.failed, one.failed); r.picture = r.picture || one.picture;
        if (one.found.length) graph.put(one.graph);
      } catch (x) { for (const s of sources) r.failed[s] = x.message; }
      r.waiting = r.waiting.filter(s => !sources.includes(s)); r.found.sort((a, b) => all.indexOf(a.source) - all.indexOf(b.source)); draw();
    }
  };
  await Promise.all([work(), work(), work(), work(), work()]); // a browser opens six connections; one stays free for the rest of the page
  const id = 'email:' + address.toLowerCase(); if (out.isConnected && graph.nodes.has(id)) graph.focus(id);
}
function drawOwner(r, out) {
  const failed = Object.entries(r.failed), total = r.total, done = total - r.waiting.length;
  const names = r.found.flatMap(f => f.names.map(n => [n, f.source])), accounts = r.found.flatMap(f => f.accounts), pages = r.found.flatMap(f => f.mentions.map(m => [m, f.source]));
  const once = (list, key) => [...new Map(list.map(x => [key(x), x])).values()];
  out.replaceChildren(...[r.picture && h('img', {class: 'face', src: `/preview/owner/${r.picture}`, alt: T("Profile picture")}),
    r.waiting.length > 0 && h('div', {role: 'status'}, h('b', {}, T("Searching: {n} of {m} sources have answered", {n: done, m: total})), h('progress', {max: total, value: done, style: 'width:100%'}), h('p', {class: 'muted small'}, `${T("Still waiting for")}: ${r.waiting.slice(0, 6).join(', ')}${r.waiting.length > 6 ? ' …' : ''}`)),
    (r.found.length > 0 || !r.waiting.length) && h('p', {class: r.waiting.length ? 'part' : 'sum'}, h('b', {}, r.found.length ? T("Found in {n} of {m} sources", {n: r.found.length, m: total}) : T("Searched {n} sources. None of them shows this address publicly.", {n: total - failed.length}))),
    names.length && h('h3', {}, T("Names")), ...once(names, n => n[0].toLowerCase()).map(([n, source]) => h('div', {class: 'row'}, h('b', {class: 'any', dir: 'auto'}, n), h('span', {class: 'muted small'}, source), h('button', {onclick: () => show('name', {name: n}, true)}, T("Search for this name")))),
    accounts.length && h('h3', {}, T("Accounts")), ...once(accounts, a => a.url.toLowerCase()).map(a => h('div', {}, web(a.url, `${a.site}: ${a.username}`))),
    ...r.found.filter(f => Object.keys(f.facts).length).map(f => pairs(f.facts)),
    pages.length && h('h3', {}, T("Pages that contain the address")), ...once(pages, p => p[0].url).map(([m, source]) => h('div', {class: 'small'}, web(m.url, m.title), ' ', h('span', {class: 'muted'}, source))),
    !r.waiting.length && r.empty.length && h('details', {class: 'muted small'}, h('summary', {}, `${T("Searched without a match")}: ${r.empty.length}`), h('p', {class: 'any'}, r.empty.join(', '))),
    !r.waiting.length && failed.length && h('p', {class: 'muted small'}, `${T("Gave no answer")}: ${failed.map(([k, v]) => `${k} (${v})`).join(', ')}`)].filter(Boolean));
}
const linkList = groups => groups.map(g => h('div', {class: 'item'}, h('b', {}, g.topic), h('div', {class: 'row'}, Object.entries(g.links).map(([n, u]) => web(u, n)))));
function phonePage(box, start) {
  askPage(box, start, 'phone', T("Reads country, type and first carrier from the number itself. Nobody is asked about it, and its owner cannot be found this way."), [TEXT('number', T("Phone number"), {ltr: true, hint: '+966501234567'}), TEXT('country', T("Country code, if the number has none (optional)"), {ltr: true, hint: 'SA'})], T("Read the number"), r => [
    h('h3', {dir: 'ltr'}, r.forms[1] || r.forms[0]), !r.valid && h('p', {}, '⚠ ' + T("No such number can exist.")), pairs(r.facts), h('h3', {}, T("Web searches")), ...linkList(r.links)]);
}
function linksPage(box, start) {
  askPage(box, start, 'links', T("Prepares searches for a username, name, e-mail or number. They open in your web browser, and nothing is sent before you click."), TEXT('text', T("Search for")), T("Prepare the searches"), r => linkList(r.links));
  box.append(dorkForm());
}
// Search templates: chosen, changed, and saved under a name
function dorkForm() {
  const values = drafts.dorks = drafts.dorks || {template: S.dorks[0].template}, out = h('div', {class: 'dorks'}), el = h('div');
  const make = act(async () => {
    out.replaceChildren();
    const r = await api('dorks', {...values, text: drafts.links?.text || ''});
    out.replaceChildren(h('div', {class: 'item'}, h('code', {class: 'any', dir: 'ltr'}, r.query), h('div', {class: 'row'}, Object.entries(r.links).map(([n, u]) => web(u, n)), h('button', {type: 'button', onclick: act(() => copy(r.query))}, T("Copy")))));
  });
  const store = act(async template => {
    S.dorks = (await api('dork_save', {name: values.name, template})).dorks;
    if (!template) { values.name = ''; values.template = S.dorks[0].template; }
    toast(template ? T("Saved") : T("Deleted")); draw();
  });
  const draw = () => {
    const own = S.dorks.find(d => d.own && d.name === values.name);
    const pick = h('select', {onchange: e => { const d = S.dorks[+e.target.value]; if (!d) return; values.template = d.template; values.name = d.own ? d.name : ''; out.replaceChildren(); draw(); }},
      !S.dorks.some(d => d.template === values.template) && h('option', {value: '', selected: true}, T("changed by you")), S.dorks.map((d, i) => h('option', {value: i, selected: d.template === values.template}, d.own ? `★ ${d.name}` : d.name)));
    el.replaceChildren(h('form', {onsubmit: e => { e.preventDefault(); make(); }}, h('h3', {}, T("Search templates")), h('p', {class: 'muted'}, T("Joins the text above with a platform, a city, a domain or a kind of file. You can change the template; empty fields are left out.")),
      h('label', {class: 'field'}, h('span', {}, T("Template")), pick), field(TEXT('template', T("Search, with its fields in braces"), {ltr: true}), values),
      field(TEXT('platform', T("Platform"), {ltr: true, hint: 'instagram.com'}), values), field(TEXT('city', T("City")), values), field(TEXT('domain', T("Domain"), {ltr: true, hint: 'example.com'}), values),
      field({kind: 'select', name: 'filetype', label: T("Kind of file"), options: [['', T("all")], ...['pdf', 'docx', 'xlsx', 'pptx', 'txt', 'csv'].map(k => [k, k])]}, values),
      h('button', {class: 'primary go', type: 'submit'}, T("Prepare this search"))), out,
      h('details', {class: 'more'}, h('summary', {}, T("Save this template")), field(TEXT('name', T("Name")), values), h('div', {class: 'row'}, h('button', {type: 'button', onclick: () => store(values.template)}, T("Save")), own && h('button', {type: 'button', class: 'danger', onclick: () => store('')}, T("Delete")))));
  };
  draw(); return el;
}
// Leads from profiles. Nothing is searched before somebody clicks.
function leadRow(l) {
  const go = {account: [T("Find accounts with this username"), () => show('username', {usernames: l.value}, true)], username: [T("Find accounts with this username"), () => show('username', {usernames: l.value}, true)],
    link: [T("Read this page"), () => show('profile', {url: l.url}, true)], phrase: [T("Search the web for these words"), () => show('links', {text: l.value}, true)]}[l.kind];
  const kind = {account: T("Account"), username: T("Username"), link: T("Link"), phrase: T("Phrase")}[l.kind];
  return h('div', {class: 'lead'}, h('span', {class: 'muted small'}, kind), h('div', {class: 'grow any'}, l.url ? web(l.url, l.kind === 'account' ? `${l.site}: ${l.value}` : l.value) : h('bdi', {}, l.kind === 'username' ? '@' + l.value : l.value), l.sources && h('div', {class: 'muted small'}, l.sources.slice(0, 4).join(', ') + (l.sources.length > 4 ? ` +${l.sources.length - 4}` : ''))),
    h('button', {type: 'button', title: go[0], 'aria-label': `${go[0]}: ${l.value}`, onclick: go[1]}, icon('search')));
}
async function runMail() {
  const box = $('#mailout'); box.replaceChildren(h('p', {class: 'muted'}, T("Checking")));
  let found;
  try { found = await api('email', drafts.email); } catch (e) { box.replaceChildren(); throw e; }
  const nodes = [], edges = [], waiting = [];
  box.replaceChildren(...found.map(m => {
    let leaks = '';
    const answer = h('div'), id = 'email:' + m.address.toLowerCase(), host = m.address.split('@').pop().toLowerCase();
    if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(m.address)) { nodes.push({id, type: 'email', label: m.address, note: m.status}, {id: 'domain:' + host, type: 'domain', label: host}); edges.push({source: id, target: 'domain:' + host, type: 'part_of', weight: 100}); waiting.push([m.address, answer]); leaks = leakBox(m.address); }
    return h('div', {class: 'item'}, h('b', {class: 'any', dir: 'ltr'}, m.address), h('div', {}, m.status), m.detail && h('div', {class: 'muted'}, m.detail), leaks, answer);
  }));
  if (nodes.length) graph.put({nodes, edges});
  for (const [address, out] of waiting) if (out.isConnected) await ownerOf(address, out); // one after the other, for the sake of the sources
}
// Pages that ask one question and draw the answer at once
function askPage(box, start, id, text, inputs, label, answer) {
  const values = drafts[id] = drafts[id] || {}, out = h('div'), button = h('button', {class: 'primary go'}, label);
  const run = act(async () => {
    button.disabled = true; out.replaceChildren(h('p', {class: 'muted'}, T("Loading…")));
    try { const r = await api(id, values); out.replaceChildren(...answer(r).filter(Boolean)); if (r.graph) graph.put(r.graph); if (r.id && graph.nodes.has(r.id)) graph.focus(r.id); }
    catch (e) { out.replaceChildren(); throw e; } finally { button.disabled = false; }
  });
  box.append(h('form', {onsubmit: e => { e.preventDefault(); run(); }}, h('p', {class: 'muted'}, text), [inputs].flat().map(f => field(f, values)), button), out);
  if (start) run();
}
const pairs = o => h('dl', {}, Object.entries(o).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {dir: 'auto'}, v)]));
const web = (url, text = url) => /^https?:\/\//.test(url) ? h('a', {href: url, target: '_blank', rel: 'noopener noreferrer', class: 'any', dir: 'auto'}, text) : h('span', {class: 'any'}, text);
function profilePage(box, start) {
  askPage(box, start, 'profile', T("Reads one public page: what it says about its owner and which other accounts it links to."), TEXT('url', T("Address of the profile"), {ltr: true, hint: 'https://github.com/octocat'}), T("Read the page"), r => [
    h('h3', {dir: 'auto'}, `${r.site}: ${r.username}`), r.title && h('p', {class: 'small muted', dir: 'auto'}, r.title), pairs(r.facts),
    r.accounts.length && h('h3', {}, T("Accounts it links to")), ...r.accounts.map(a => h('div', {class: 'item'}, web(a.url, `${a.site}: ${a.username}`))),
    r.links.length && h('h3', {}, T("Other links")), ...r.links.map(l => h('div', {class: 'small'}, web(l)))]);
}
const recordList = records => Object.entries(records).filter(([, v]) => v.length).flatMap(([k, v]) => [h('h3', {}, k), ...v.map(x => h('div', {class: 'small any', dir: 'ltr'}, x))]);
function dnsPage(box, start) {
  askPage(box, start, 'dns', T("Shows mail servers, name servers and other public records, and whether others could forge mail from this domain."), TEXT('domain', T("Domain"), {ltr: true, hint: 'example.com'}), T("Look up"), r => [
    ...r.advice.map(a => h('div', {class: 'item'}, '⚠ ' + a)), ...recordList(r.records)]);
}
function emailPage(box) {
  const values = drafts.email = drafts.email || {};
  box.append(h('form', {onsubmit: act(async e => { e.preventDefault(); await runMail(); })},
    h('p', {class: 'muted'}, T("Searches public sources for the whole address and shows here where it appears. Nobody is told, and registrations with other services are not tested.")),
    field(TEXT('addresses', T("E-mail addresses"), {ltr: true, hint: T("Separate several with spaces.")}), values), h('button', {class: 'primary go'}, T("Search"))), h('div', {id: 'mailout'}));
}
// Pictures appear while the search runs. They stay in memory until "Download" is pressed.
const shots = new Map(); // job/account: address of a picture in memory, or '' if there is none
async function photosPage(box) {
  const people = jobs.filter(j => j.people && j.scan);
  box.append(h('p', {class: 'muted'}, T("Pictures of the accounts that a search found. They are only shown here; nothing is saved until you download. Some may be a site's logo. Platforms for children are left out.")));
  if (!people.length) { box.append(h('p', {}, T("Search for a username first, or open a saved scan."))); photosPage.update = () => show('photos'); return; }
  const values = drafts.photos = drafts.photos || {}, newest = people.at(-1).id;
  if (values.newest !== newest || !people.some(j => j.id === values.job)) Object.assign(values, {newest, job: newest});
  const out = h('div', {class: 'pics'}), note = h('p', {class: 'muted', role: 'status'}), rest = h('div'), screens = h('div', {class: 'pics'});
  const cards = new Map(), queue = []; let busy = 0, loaded = 0, turn = 0, all = [];
  const save = h('button', {class: 'primary go', onclick: act(async () => {
    save.disabled = true; note.textContent = T("Downloading…");
    try { const r = await api('photos', {job: values.job}); note.textContent = T("Downloaded: {n} of {m}", {n: r.files.length, m: r.found}); }
    catch (x) { note.textContent = ''; throw x; } finally { save.disabled = false; }
  })}, T("Download the pictures"));
  const tell = () => {
    const job = jobs.find(j => j.id === values.job), waiting = busy + queue.length, shown = [...cards.values()].filter(c => !c.hidden).length, none = all.filter(a => !cards.has(a.key) || cards.get(a.key).dataset.none);
    note.textContent = waiting ? T("Loading pictures: {n}", {n: waiting}) : job?.status === 'running' && !job.waiting ? T("The search is still running. New pictures appear by themselves.") : shown ? T("Pictures: {n}", {n: shown}) : T("No pictures were found for these accounts.");
    save.hidden = !shown || job?.status === 'running' && !job.waiting;
    rest.replaceChildren(...(waiting || !none.length ? [] : [h('details', {open: !shown}, h('summary', {}, T("Accounts without a picture: {n}", {n: none.length})), none.map(a => h('div', {class: 'small'}, web(a.url, `${a.site}: ${a.username}`))))]));
  };
  const next = async () => {
    if (busy >= 4 || !queue.length) return; // more would keep the page itself waiting
    const [a, job, mine] = queue.shift(), name = `${job}/${a.key}`; busy++;
    try { if (!shots.get(name)) { const r = await fetch(`/preview/${name}`); shots.set(name, r.status === 200 ? URL.createObjectURL(await r.blob()) : ''); } } catch { /* offline: the page says so */ }
    busy--;
    if (mine === turn && box.isConnected) {
      const card = cards.get(a.key), url = shots.get(name);
      if (url) card.replaceChildren(h('button', {title: T("Enlarge"), onclick: () => enlarge(a, url, name)}, h('img', {src: url, alt: `${a.site}: ${a.username}`, onerror: () => { card.hidden = true; card.dataset.none = 1; tell(); }})), ...caption(a));
      else { card.hidden = true; card.dataset.none = 1; }
      tell();
      next();
    }
  };
  const caption = a => [h('b', {class: 'cut'}, a.site), h('div', {class: 'cut', dir: 'auto'}, a.username), h('div', {class: 'muted'}, a.status)];
  const view = async () => {
    const job = values.job, mine = turn, list = await api('previews', undefined, {job}), files = await api('pictures', undefined, {job});
    if (mine !== turn || !box.isConnected) return;
    all = list;
    for (const a of all) if (a.picture && !cards.has(a.key)) { const card = h('div', {class: 'pic', title: `${a.site}: ${a.username}`}, h('div', {class: 'wait'}), ...caption(a)); cards.set(a.key, card); queue.push([a, job, mine]); }
    out.replaceChildren(...all.map(a => cards.get(a.key)).filter(Boolean));
    screens.replaceChildren(...files.filter(f => f.startsWith('screenshots/')).map(f => {
      const url = `/files/${job}/${f.split('/').map(encodeURIComponent).join('/')}`, name = f.split('/')[1].replace(/\.\w+$/, '').replaceAll('_', ' ');
      return h('a', {href: url, target: '_blank', title: name}, h('img', {src: url, alt: name, loading: 'lazy'}), h('div', {class: 'cut'}, name));
    }));
    tell(); for (let i = 0; i < 4; i++) next();
  };
  const pick = field({kind: 'select', name: 'job', label: T("Scan"), options: people.map(j => [j.id, j.title])}, values);
  pick.addEventListener('change', act(async () => { turn++; cards.clear(); queue.length = 0; out.replaceChildren(); copies.draw(); await view(); }));
  const copies = copiesPart(box, () => values.job); box.append(pick, note, out, save, rest, screens, copies);
  photosPage.update = act(async id => { if (!box.isConnected) return; if (+id > +values.newest && jobs.some(j => j.id === id && j.people)) show('photos'); else if (id === values.job) await view(); });
  await view();
}
// Other places with the same picture. Only for confirmed accounts, and only after a click.
const hunts = new Map(); // of a scan: its pictures with their copies, kept while the program is open
const HUNT_LIMIT = 40;
function copiesPart(box, jobOf) {
  const line = h('p', {class: 'muted', role: 'status'}), list = h('div', {class: 'copies'}), part = h('section', {class: 'hunt'});
  const start = h('button', {class: 'primary', onclick: act(() => hunt(jobOf()))}, icon('search'), T("Search for these pictures")), stop = h('button', {onclick: () => { const x = hunts.get(jobOf()); if (x) x.stop = true; stop.disabled = true; }}, T("Stop"));
  part.append(h('h3', {}, T("Where else do these pictures appear?")), h('p', {class: 'muted small'}, T("Searches for the profile pictures and the latest public pictures of confirmed accounts. The pictures are sent to Yandex. Only copies of the same picture are listed, not other photos of a person. Somebody else may use the picture too.")), h('div', {class: 'row'}, start, stop), line, list);
  const draw = () => {
    const x = hunts.get(jobOf()); start.hidden = Boolean(x?.running); stop.hidden = !x?.running; if (!x?.running) stop.disabled = false;
    line.textContent = x ? x.text : ''; if (!x) { list.replaceChildren(); return; }
    const found = x.pictures.filter(p => p.copies?.length), empty = x.pictures.filter(p => p.copies && !p.copies.length).length, failed = x.pictures.filter(p => p.failed).length;
    list.replaceChildren(...found.map(copyCard), empty ? h('p', {class: 'muted small'}, T("Pictures without a copy elsewhere: {n}", {n: empty})) : '', failed ? h('p', {class: 'muted small'}, T("Pictures that could not be searched: {n}", {n: failed})) : '');
  };
  part.draw = () => { if (box.isConnected) draw(); };
  hunt.draw = part.draw; draw(); return part;
}
hunt.draw = () => {}; // until the page is open
function copyCard(p) {
  const item = c => h('div', {class: 'item'}, h('div', {}, web(c.url, c.title || c.site), ' ', h('span', {class: 'muted small'}, h('bdi', {}, c.site))),
    c.account && h('div', {class: 'row'}, h('span', {class: `tag ${c.account.known ? 'confirmed' : c.account.level || 'review'}`}, T("Account")), h('bdi', {dir: 'ltr'}, `${c.account.site}: ${c.account.username}`), c.account.known ? h('span', {class: 'muted small'}, T("already in this search")) : h('button', {onclick: () => { $('#dialog').close(); show('username', {usernames: c.account.username}, true); }}, T("Find accounts with this username"))));
  const few = p.copies.slice(0, 5), more = p.copies.slice(5);
  return h('div', {class: 'copy'}, h('img', {src: `/preview/copies/${p.key}`, alt: p.name}), h('div', {class: 'grow'}, h('div', {}, web(p.page, p.name), ' ', h('span', {class: 'muted small'}, p.post ? T("from a post") : T("profile picture"))), h('b', {}, T("Pages with this picture: {n}", {n: p.copies.length})), ...few.map(item), more.length ? h('details', {}, h('summary', {}, T("more: {n}", {n: more.length})), more.map(item)) : ''));
}
async function hunt(job) {
  if (!job || hunts.get(job)?.running) return;
  const x = {pictures: [], running: true, stop: false, text: T("Collecting the pictures…")}, tell = text => { x.text = text; hunt.draw(); };
  hunts.set(job, x); hunt.draw();
  try {
    const {accounts} = await api('account_pictures', {job, list: true});
    if (!accounts.length) { x.running = false; return tell(T("This search has no confirmed account with a picture.")); }
    const steps = [...accounts.map(a => [a, false]), ...accounts.filter(a => a.posts).map(a => [a, true])]; let at = 0;
    for (const [a, posts] of steps) { // the profile pictures of all first
      if (x.stop || x.pictures.length >= HUNT_LIMIT) break;
      tell(`${T("Collecting the pictures…")} ${++at}/${steps.length} · ${a.name}`);
      try { const r = await api('account_pictures', {job, key: a.key, posts}); x.pictures.push(...r.pictures.map(p => ({...p, name: a.name, post: posts}))); } catch (e) { if (e.message === 'offline') throw e; x.problem = e.message; }
    }
    x.pictures.length = Math.min(x.pictures.length, HUNT_LIMIT); let done = 0;
    const queue = [...x.pictures]; let refused = '';
    const work = async () => { for (let p; !x.stop && !refused && (p = queue.shift());) {
      tell(T("Searching for picture {n} of {m}", {n: ++done, m: x.pictures.length}));
      try { const r = await api('picture_copies', {job, key: p.key}); if (r.refused) { refused = r.refused; break; } p.copies = r.copies; hunt.draw(); } catch (e) { if (e.message === 'offline') throw e; p.failed = e.message; x.problem = e.message; }
    } };
    await Promise.all([work(), work()]); // two at a time: quick enough, and no burden for the engine
    const searched = x.pictures.filter(p => p.copies).length, hits = x.pictures.reduce((n, p) => n + (p.copies?.length || 0), 0), fresh = new Set(x.pictures.flatMap(p => p.copies || []).filter(c => c.account && !c.account.known).map(c => `${c.account.site} ${c.account.username}`.toLowerCase())).size;
    x.running = false;
    tell(!searched ? refused ? refused : x.stop ? T("Stopped.") : x.problem || T("No pictures were found for these accounts.") : [x.stop ? T("Stopped.") : '', T("Pictures searched: {n}. Pages with a copy: {m}. New accounts: {k}", {n: searched, m: hits, k: fresh}), refused].filter(Boolean).join(' '));
  } catch (e) { x.running = false; tell(e.message === 'offline' ? '' : e.message); throw e; }
}
function enlarge(a, url, name) {
  const d = $('#dialog'); d.onclose = null;
  const job = name.split('/')[0], line = h('p', {class: 'muted small', role: 'status'}, a.search ? T("The search sends this picture to Yandex.") : ''), found = h('div', {class: 'some copies'});
  const search = a.search && h('button', {class: 'primary', onclick: act(async () => { // this picture only
    search.disabled = true; found.replaceChildren(); line.textContent = T("Searching for picture {n} of {m}", {n: 1, m: 1});
    try {
      const [p] = (await api('account_pictures', {job, key: a.key, one: true})).pictures, r = await api('picture_copies', {job, key: p.key});
      line.textContent = r.refused || (r.copies.length ? '' : T("No copy of this picture was found elsewhere."));
      if (r.copies?.length) found.replaceChildren(copyCard({...p, name: `${a.site}: ${a.username}`, copies: r.copies}));
    } catch (e) { line.textContent = e.message === 'offline' ? '' : e.message; if (!e.known) throw e; } finally { search.disabled = false; }
  })}, icon('search'), T("Search for this picture"));
  d.replaceChildren(h('h2', {dir: 'auto'}, `${a.site}: ${a.username}`), h('img', {class: 'large', src: url, alt: ''}), h('p', {}, web(a.url)), line, found, h('div', {class: 'row'}, search || '',
    h('button', {class: 'primary', onclick: act(async () => { const blob = await (await fetch(`/preview/${name}`)).blob(); await download(`${a.site}_${a.username}`.replace(/[^\p{L}\p{N}.-]+/gu, '_') + '.' + blob.type.split('/')[1].replace('jpeg', 'jpg'), blob); })}, T("Download this picture")),
    h('button', {onclick: () => d.close()}, T("Close"))));
  d.showModal();
}
function documentPage(box) {
  const values = drafts.document = drafts.document || {}, out = h('div'), file = h('input', {type: 'file', accept: '.pdf,.docx,.xlsx,.pptx,.docm,.xlsm,.pptm,.odt,.ods,.odp'}), button = h('button', {class: 'primary go'}, T("Read the document"));
  box.append(h('form', {onsubmit: act(async e => {
    e.preventDefault(); button.disabled = true; out.replaceChildren(h('p', {class: 'muted'}, T("Loading…")));
    try {
      const chosen = file.files[0]; if (chosen?.size > 30e6) throw Object.assign(new Error(T("This file is too large")), {known: true});
      const data = chosen && await new Promise((done, no) => { const r = new FileReader(); r.onload = () => done(r.result.slice(r.result.indexOf(',') + 1)); r.onerror = no; r.readAsDataURL(chosen); });
      const r = await api('document', data ? {data} : {url: values.url});
      out.replaceChildren(...Object.keys(r.facts).length ? [pairs(r.facts), ...r.people.map(p => h('div', {class: 'row'}, h('button', {class: 'any', onclick: () => /\s/.test(p) ? show('name', {name: p}, true) : show('username', {usernames: p}, true)}, `${T("Search for this name")}: ${p}`)))] : [h('p', {}, T("The document says nothing about itself."))]);
    } catch (x) { out.replaceChildren(); throw x; } finally { button.disabled = false; }
  })}, h('p', {class: 'muted'}, T("Reads author, software and dates that a PDF, Word, Excel, PowerPoint or OpenDocument file carries. The file stays on this computer.")),
    h('label', {class: 'field'}, h('span', {}, T("File")), file), field(TEXT('url', T("Or its web address"), {ltr: true, hint: 'https://example.com/report.pdf'}), values), button), out);
}
const leakList = found => [h('h3', {}, T("Known leaks with this address: {n}", {n: found.length})), found.length ? h('p', {}, T("Change the password on these sites, and wherever you used the same one.")) : h('p', {}, T("The address is in no known leak.")),
  ...found.map(b => h('div', {class: 'item'}, h('b', {dir: 'auto'}, b.name), h('div', {class: 'muted small'}, [b.date, b.domain, b.unverified && T("not verified")].filter(Boolean).join(' · ')), b.data.length > 0 && h('div', {class: 'small', dir: 'auto'}, b.data.join(', ')), b.about && h('details', {class: 'small'}, h('summary', {}, T("Details")), h('p', {dir: 'auto'}, b.about))))];
// Part of an answer about an address. The button is the confirmation that the address belongs to the user.
function leakBox(address) {
  const out = h('div', {class: 'leaks'}), ask = h('button', {type: 'button', class: 'primary go', onclick: act(async () => {
    ask.disabled = true; out.replaceChildren(h('p', {class: 'muted', role: 'status'}, T("Loading…")));
    try { out.replaceChildren(...leakList((await api('breach', {address, mine: true})).found)); ask.hidden = true; }
    catch (x) { out.replaceChildren(); throw x; } finally { ask.disabled = false; }
  })}, T("This address is mine: search the known data leaks"));
  return h('div', {}, ask, h('p', {class: 'muted small'}, T("Shows the sites from which the address leaked, without passwords. XposedOrNot and LeakCheck receive the address.")), out);
}
function breachPage(box) {
  const values = drafts.breach = drafts.breach || {}, out = h('div'), key = h('input', {type: 'password', autocomplete: 'off', dir: 'ltr'});
  box.append(h('form', {onsubmit: act(async e => {
    e.preventDefault(); out.replaceChildren(h('p', {class: 'muted'}, T("Loading…")));
    try {
      const r = await api('breach', {...values, key: key.value});
      out.replaceChildren(...leakList(r.found));
    } catch (x) { out.replaceChildren(); throw x; }
  })}, h('p', {class: 'muted'}, T("Shows the sites from which the address leaked, without passwords. XposedOrNot and LeakCheck receive the address.")), field(TEXT('address', T("Your e-mail address"), {ltr: true}), values),
    h('label', {class: 'field'}, h('span', {}, T("Key for Have I Been Pwned (optional)")), key, h('span', {class: 'muted small'}, T("With a key only this service is asked. The key is used for this request and not stored."), ' ', web('https://haveibeenpwned.com/API/Key'))),
    field(CHECK('mine', T("This address is mine")), values), h('button', {class: 'primary go'}, T("Check"))), out);
}
const peopleScans = () => jobs.filter(j => j.people && j.scan);
function mapPage(box) {
  tab('map'); drawMapList(box);
}
function drawMapList(box) {
  const data = scans[table], map = data?.map, title = h('h2', {}, T("Map of places"));
  box.replaceChildren(title, h('p', {class: 'muted'}, T("Shows the places that profiles state, not where somebody is. No map service is asked.")), map?.places.length ? h('p', {}, T("Click a place to see its accounts around it.")) : '', scanPick() || '',
    !data ? h('p', {}, T("Search for a username first, or open a saved scan.")) : !map?.places.length ? h('p', {}, T("No profile states a place.")) : '',
    ...(map?.places || []).map((p, i) => h('div', {class: 'item' + (places?.chosen === i ? ' on' : '')}, h('button', {class: 'link', onclick: () => { places.choose(i, true); drawMapList(box); }}, h('b', {}, p.name)), ...p.accounts.map(a => h('div', {class: 'small'}, web(a.url, `${a.site}: ${a.username}`), h('div', {class: 'muted', dir: 'auto'}, a.text))))),
    map?.unknown.length ? h('details', {}, h('summary', {}, `${T("Not recognised as a place")} (${map.unknown.length})`), map.unknown.map(a => h('div', {class: 'small'}, web(a.url, `${a.site}: ${a.username}`), h('div', {class: 'muted', dir: 'auto'}, a.text)))) : '');
}
let places = null, drawn = '';
function drawMap() {
  const box = $('#mapview'); if (box.hidden) return;
  if (!places) {
    places = new PlaceMap(box, i => { if (current !== 'map') show('map'); else drawMapList($('#panel')); if (i !== null) $('#panel .item.on')?.scrollIntoView({block: 'nearest'}); },
      a => faceUrl(table, a.id).catch(() => ''));
    box.append(h('div', {class: 'maptools'}, [['plus', T("Zoom in"), () => places.zoom(1.5)], ['minus', T("Zoom out"), () => places.zoom(0.67)], ['fit', T("Show everything"), () => places.fit()]].map(([i, l, f]) => h('button', {title: l, 'aria-label': l, onclick: f}, icon(i)))), h('p', {class: 'mapnote', hidden: true}));
  }
  const list = scans[table]?.map?.places || [], mark = S.language + table + JSON.stringify(list), note = box.querySelector('.mapnote');
  note.hidden = list.length > 0; note.textContent = scans[table] ? T("No profile states a place.") : T("No results yet");
  if (mark !== drawn) { drawn = mark; places.show(list, T("Map of places"), table); if (current === 'map') drawMapList($('#panel')); }
}
async function evidencePage(box) {
  S.saved = await api('saved');
  const values = drafts.evidence = drafts.evidence || {}, out = h('div'), saved = S.saved.filter(s => s.kind === 'people');
  if (!saved.some(s => s.folder === values.folder)) values.folder = saved[0]?.folder;
  if (values.screenshots === undefined) values.screenshots = S.browser;
  const list = async () => {
    if (!values.folder) { out.replaceChildren(); return; }
    const {captures} = await api('evidence', undefined, {folder: values.folder});
    out.replaceChildren(...captures.map(c => h('div', {class: 'item'}, h('b', {dir: 'ltr'}, c.name.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)Z$/, '$1-$2-$3 $4:$5:$6 UTC')),
      h('div', {class: c.problems.length ? 'bad' : 'good'}, c.problems.length ? '⚠ ' + T("changed since the capture") : '✓ ' + T("unchanged, files: {n}", {n: c.files})), ...c.problems.slice(0, 20).map(p => h('div', {class: 'small any'}, `${p.file}: ${p.problem}`)),
      h('div', {class: 'small muted'}, T("Seal")), h('code', {class: 'any small', dir: 'ltr'}, c.seal), h('div', {class: 'row'}, h('button', {onclick: act(() => copy(c.seal))}, T("Copy"))))), captures.length ? h('p', {class: 'muted small'}, T("Send this seal to yourself or somebody you trust now. It later proves that the folder was not changed after this moment.")) : h('p', {class: 'muted'}, T("Nothing has been captured for this scan yet.")));
  };
  box.append(h('p', {class: 'muted'}, T("Saves the pages of confirmed accounts, their pictures and screenshots, with times and checksums, inside the folder of a saved scan.")));
  if (!saved.length) { box.append(h('p', {}, T("Nothing is saved yet. Press Save next to a finished scan."))); return; }
  const pick = h('select', {onchange: act(async e => { values.folder = e.target.value; await list(); })}, saved.map(s => h('option', {value: s.folder, selected: s.folder === values.folder}, `${s.title} · ${s.date}`)));
  box.append(h('label', {class: 'field'}, h('span', {}, T("Scan")), pick), field(CHECK('screenshots', T("Take screenshots"), {needs: 'browser'}), values),
    h('button', {class: 'primary go', onclick: act(async () => { const j = await api('capture', {folder: values.folder, screenshots: values.screenshots}); follow(j.id); await poll(); })}, T("Capture now")), h('button', {class: 'go', onclick: act(async () => { await list(); toast(T("Checked again")); })}, T("Check the captures")), out);
  await list();
}
async function aiPage(box) {
  const values = drafts.ai = drafts.ai || {}, out = h('div'), people = peopleScans(), models = h('select', {'aria-label': T("Model"), onchange: e => { values.model = e.target.value; }}), state = h('p', {class: 'muted small any'});
  box.append(h('p', {class: 'muted'}, T("A language model on this computer writes a short summary of a search. Nothing is sent to the internet: only addresses on this computer are accepted.")));
  if (!people.length) { box.append(h('p', {}, T("Search for a username first, or open a saved scan."))); return; }
  if (!people.some(j => j.id === values.job)) values.job = people.at(-1).id;
  const look = act(async () => {
    models.replaceChildren(); go.disabled = true; state.textContent = '';
    try { const r = await api('models', {server: values.server}); if (!r.models.includes(values.model)) values.model = r.models[0]; models.replaceChildren(...r.models.map(m => h('option', {value: m, selected: m === values.model}, m))); go.disabled = !r.models.length; if (!r.models.length) state.textContent = T("No model is installed. With Ollama, for example: {command}", {command: 'ollama pull qwen3:8b'}); }
    catch (e) { if (!e.known) throw e; state.textContent = e.message; }
  });
  const go = h('button', {class: 'primary go', disabled: true, onclick: act(async () => {
    go.disabled = true; out.replaceChildren(h('p', {class: 'muted'}, T("The model is writing. This can take minutes.")));
    try { const r = await api('summary', values); out.replaceChildren(h('div', {class: 'item written', dir: 'auto'}, r.text), h('p', {class: 'small'}, '⚠ ' + T("Written by an AI model. It can be wrong: check it against the accounts.")), h('button', {onclick: act(() => copy(r.text))}, T("Copy"))); }
    catch (x) { out.replaceChildren(); throw x; } finally { go.disabled = false; }
  })}, T("Write the summary"));
  box.append(field({kind: 'select', name: 'job', label: T("Scan"), options: people.map(j => [j.id, j.title])}, values), field(TEXT('server', T("Address of the model"), {ltr: true, hint: 'http://127.0.0.1:11434'}), values),
    h('button', {onclick: look}, T("Find the models")), h('label', {class: 'field'}, h('span', {}, T("Model")), models), state, go, out);
  await look();
}
async function assistantPage(box) {
  const {config} = await api('assistant');
  box.append(h('p', {class: 'muted'}, T("AI programs such as Claude Desktop can use OsintPeek themselves (Model Context Protocol). They can search, read profiles and read your saved scans, but change nothing.")),
    h('p', {class: 'item'}, '⚠ ' + T("What they look up goes to the AI model that they use, usually on the internet.")), h('p', {}, T("Add this to the settings of the AI program:")), h('pre', {class: 'code', dir: 'ltr', tabIndex: 0}, config), h('button', {class: 'primary go', onclick: act(() => copy(config))}, T("Copy")));
}
async function openSaved(folder) {
  const j = await api('open', {folder}); delete seen[j.id]; graph.era = 0; again = j.id; follow(j.id); mode('results');
  if (document.body.dataset.tab !== 'graph') tab('cards');
  await poll();
}
async function removeSaved(list) { // asks first; true when something was deleted
  const one = list.length === 1;
  if (!list.length || !await choose(one ? T("Delete this scan?") : T("Delete {n} saved searches?", {n: list.length}), one ? h('p', {class: 'any'}, T("“{name}” will be deleted permanently, including its pictures.", {name: list[0].title}))
    : h('div', {}, h('p', {}, T("They will be deleted permanently, including their pictures:")), h('ul', {class: 'some'}, list.map(s => h('li', {class: 'any'}, h('bdi', {}, s.title), ' ', h('bdi', {class: 'muted small', dir: 'ltr'}, s.date))))), [[true, T("Delete"), 'danger']], T("Cancel"))) return false;
  try { for (const s of list) S.saved = (await api('delete', {folder: s.folder})).saved; } finally { await poll(); }
  toast(T("Deleted")); return true;
}
async function savedPage(box) {
  S.saved = await api('saved');
  box.append(h('p', {class: 'muted any'}, T("Folder: {path}", {path: ltr(S.results)})));
  if (!S.saved.length) box.append(h('p', {}, T("Nothing is saved yet. Press Save next to a finished scan.")));
  const chosen = new Set(), ticks = [], several = h('button', {class: 'danger', onclick: act(() => away(S.saved.filter(s => chosen.has(s.folder))))}), all = h('input', {type: 'checkbox', onchange: () => { for (const [s, tick] of ticks) { tick.checked = all.checked; all.checked ? chosen.add(s.folder) : chosen.delete(s.folder); } count(); }});
  const away = async list => { try { if (await removeSaved(list)) show('saved'); } catch (e) { show('saved'); throw e; } };
  const count = () => { several.disabled = !chosen.size; several.textContent = chosen.size ? T("Delete selected ({n})", {n: chosen.size}) : T("Delete selected"); all.checked = chosen.size === S.saved.length; all.indeterminate = chosen.size > 0 && !all.checked; };
  if (S.saved.length > 1) { box.append(h('div', {class: 'manysaved'}, h('label', {}, all, T("Select all")), several)); count(); }
  for (const s of S.saved) {
    const tick = h('input', {type: 'checkbox', 'aria-label': T("Select {name}", {name: s.title}), onchange: () => { tick.checked ? chosen.add(s.folder) : chosen.delete(s.folder); count(); }});
    ticks.push([s, tick]);
    box.append(h('div', {class: 'item'}, h('div', {class: 'savedname'}, S.saved.length > 1 && tick, h('b', {class: 'any', dir: 'auto'}, s.title)),
    h('div', {class: 'muted small'}, `${s.kind === 'domain' ? T("Domain") : T("People")} · ${s.date}`), h('div', {class: 'row'},
      h('button', {class: 'primary', onclick: act(() => openSaved(s.folder))}, T("Open")),
      h('button', {title: T("Checks again what could not be checked, and finds changes"), onclick: act(async () => { const j = await api('resume', {folder: s.folder}); follow(j.id); await poll(); })}, T("Check again")),
      h('button', {class: 'danger', onclick: act(() => away([s]))}, T("Delete")))));
  }
}
async function comparePage(box) {
  S.saved = await api('saved');
  const values = drafts.compare = drafts.compare || {}, out = h('div');
  box.append(h('p', {class: 'muted'}, T("Shows what changed between two saved scans of the same target.")),
    field({kind: 'saved', name: 'old', label: T("Older scan")}, values), field({kind: 'saved', name: 'new', label: T("Newer scan")}, values),
    h('button', {class: 'primary go', onclick: act(async () => {
      out.replaceChildren(); const r = await api('diff', values);
      out.replaceChildren(h('h3', {}, T("Changes") + ': ' + r.changes.length), changeList(r.changes), r.unknown ? h('p', {class: 'muted'}, T("Could not be compared (blocked in one of the scans): {n}", {n: r.unknown})) : '');
    })}, T("Compare")), out);
}
const changeList = list => h('div', {}, list.map(c => h('div', {class: 'item any'}, h('b', {dir: 'auto'}, c.target), h('div', {}, c.change), h('div', {class: 'muted small', dir: 'auto'}, [c.old, c.new].filter(Boolean).join(' → ')))));
const FORMAT = () => ({json: 'JSON', csv: 'CSV', html: T("Web page"), graph: T("Graph (JSON)"), xlsx: 'Excel', md: 'Markdown', txt: T("List of links"), ndjson: 'NDJSON', neo4j: 'Neo4j', graphml: 'GraphML (Gephi)', pdf: 'PDF'});
async function sharePage(box) {
  S.saved = await api('saved');
  const values = drafts.share = {redact: true, formats: ['json', 'csv', 'html', 'graph'], ...drafts.share}, out = h('p', {class: 'any'});
  box.append(h('p', {class: 'muted'}, T("Writes the reports of a saved scan to a new folder, without the raw data.")), field({kind: 'saved', name: 'folder', label: T("Scan")}, values),
    field(CHECK('redact', T("Remove e-mails, phone numbers, places, work details and pictures")), values),
    h('fieldset', {}, h('legend', {}, T("File formats")), S.formats.map(f => h('label', {class: 'check'}, h('input', {type: 'checkbox', checked: values.formats.includes(f), disabled: f === 'pdf' && !S.browser, onchange: e => { values.formats = S.formats.filter(x => x === f ? e.target.checked : values.formats.includes(x)); }}), FORMAT()[f] || f))),
    h('p', {class: 'muted small'}, T("Usernames, names and links stay, so read the copy before you share it.")),
    h('button', {class: 'primary go', onclick: act(async () => { if (!values.formats.length) { toast(T("Choose a file format")); return; } out.textContent = T("Loading…"); let r; try { r = await api('export', values); } catch (e) { out.textContent = ''; throw e; } out.textContent = T("Saved") + ': ' + ltr(r.path); })}, T("Make the copy")), out);
}
async function programPage(box) {
  const wait = h('p', {class: 'muted'}, T("Testing…")); box.append(h('p', {class: 'muted'}, `OsintPeek ${S.version}`), wait);
  const {parts, removable} = await api('program'); wait.remove();
  const missing = parts.filter(p => !p.works && p.id !== 'window').map(p => p.id), busy = jobs.some(j => j.feature === 'setup' && j.status === 'running');
  box.append(...parts.map(p => h('div', {class: 'item'}, h('b', {class: p.works ? 'good' : 'bad'}, p.works ? '✓ ' : '✗ '), p.name, ' ', h('span', {class: 'muted small'}, p.works ? T("works") : T("missing")))));
  if (missing.length) box.append(h('button', {class: 'primary go', disabled: busy, onclick: act(async () => { const j = await api('run', {feature: 'setup', params: {parts: missing}}); follow(j.id); await poll(); show('program'); })}, busy ? T("Installing…") : T("Install what is missing")));
  if (removable) box.append(h('h3', {}, T("Remove OsintPeek")), h('p', {class: 'muted'}, T("The program and its downloads are deleted. Your saved searches stay.")), h('button', {class: 'danger', onclick: act(async () => {
    if (!await ask(T("Remove OsintPeek from this computer?"), T("Searches that you have not saved are lost."), T("Remove"), true)) return;
    closed = true; await api('remove', {});
  })}, T("Remove")));
}
async function sitesPage(box) {
  const out = h('div'), info = h('p', {class: 'muted'}, T("Loading…"));
  let turn = 0;
  const view = async q => {
    const mine = ++turn, r = await api('sites', undefined, {q});
    if (mine !== turn) return;
    info.textContent = T("Quick: {quick} sites. Normal: {normal}. Full: {full}. Widest: {widest}.", r.depths);
    out.replaceChildren(h('p', {class: 'small muted'}, T("Matches: {n}", {n: r.count})), ...r.sites.slice(0, 80).map(s => h('div', {class: 'item'}, h('b', {}, s.name), ' ', h('span', {class: 'tag'}, s.category), ' ', h('span', {class: 'muted small'}, s.countries.join(' ')), h('div', {class: 'muted small any', dir: 'ltr'}, s.url), h('button', {class: 'link small', onclick: act(async e => { const at = e.target, name = await prompt(T("Also look up this username (optional)"), '', false, T("Test")); if (name === null) return; at.disabled = true; at.textContent = T("Testing"); try { at.replaceWith(explained(await api('explain', {site: s.name, username: name}))); } catch (x) { at.disabled = false; at.textContent = T("Test this site"); throw x; } })}, T("Test this site")))));
  };
  const explained = r => h('div', {class: 'small'}, h('p', {class: r.good ? 'good' : 'bad'}, r.advice), r.tests.map(x => h('div', {}, h('b', {dir: 'auto'}, x.username), ' ', h('span', {class: 'tag ' + x.code}, x.status), h('div', {class: 'muted'}, x.why))), pairs(r.rule));
  const maintain = (feature, label) => h('button', {onclick: act(async () => { const j = await api('run', {feature}); follow(j.id); await poll(); })}, label);
  if (S.list_age > 60) box.append(h('p', {class: 'item'}, T("The site list is {n} days old. Update it for better results.", {n: S.list_age})));
  box.append(info, h('div', {class: 'row'}, maintain('sites_update', T("Update the site list")), maintain('sites_check', T("Test the built-in sites"))),
    h('label', {class: 'check'}, h('input', {type: 'checkbox', checked: S.site_care, onchange: act(async e => { const on = e.target.checked; try { await api('care', {on}); S.site_care = on; } catch (x) { e.target.checked = !on; throw x; } })}), h('span', {}, T("Look after the list by itself: once a day, while the program is open, test 300 sites, drop those that fail and bring back those that work again"))), S.last_check ? h('p', {class: 'muted small'}, T("Last test: {date}", {date: new Date(S.last_check * 1000).toLocaleDateString(S.language)})) : '',
    h('label', {class: 'field'}, h('span', {}, T("Find a site")), h('input', {type: 'search', oninput: e => { clearTimeout(view.wait); view.wait = setTimeout(act(() => view(e.target.value)), 250); }})), out);
  await view('');
}
function sourcesPage(box) {
  box.append(h('p', {class: 'muted'}, T("Outside services that are asked for information. Switch off the ones you do not want.")));
  let kind = '';
  for (const s of S.sources) {
    if (s.kind !== kind) box.append(h('h3', {}, kind = s.kind));
    box.append(h('label', {class: 'check'}, h('input', {type: 'checkbox', checked: s.on, onchange: act(async e => {
      const on = e.target.checked;
      try { await api('source', {name: s.name, on}); s.on = on; } catch (x) { e.target.checked = !on; throw x; }
    })}), h('span', {}, s.name)));
  }
}
function networkPage(box) {
  const values = {concurrency: S.speed.concurrency, rate: S.speed.rate};
  box.append(h('form', {noValidate: true, onsubmit: act(async e => {
    e.preventDefault(); const r = await api('network', values); S.proxies = r.proxies; S.speed = {concurrency: values.concurrency, rate: values.rate}; toast(T("Settings applied")); show('network');
  })}, h('p', {class: 'muted'}, T("Applies until the program is closed. High values lead to more blocked sites.")),
    field({kind: 'number', name: 'concurrency', label: T("Requests at once"), min: 1, max: 200}, values), field({kind: 'number', name: 'rate', label: T("Requests per second to one site"), min: 1, max: 20}, values),
    h('label', {class: 'field'}, h('span', {}, T("Proxies, one per line")), h('textarea', {dir: 'ltr', placeholder: 'socks5://127.0.0.1:9050', spellcheck: false, oninput: e => { values.proxies = e.target.value; }}), h('span', {class: 'muted small'}, S.proxies ? T("Proxies in use: {n}. Leave empty to keep them.", {n: S.proxies}) : T("None in use. They are not written to the settings."))),
    h('button', {class: 'primary go'}, T("Apply")), S.proxies ? h('button', {type: 'button', class: 'go', onclick: act(async () => { S.proxies = (await api('network', {...values, proxies: ''})).proxies; show('network'); })}, T("Stop using proxies")) : ''));
}

