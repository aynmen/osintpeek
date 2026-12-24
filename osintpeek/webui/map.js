'use strict';
/* The map of stated places: plain SVG from the coastlines in land.js. No map service is asked.
   A place shows the picture of an account; a click on it opens its accounts in a circle around it. */

class PlaceMap {
  constructor(box, pick, face) { // face: gives the address of an account's picture, or ''
    this.box = box; this.face = face; this.open = null;
    this.ns = 'http://www.w3.org/2000/svg'; this.pick = pick; this.places = []; this.chosen = null;
    this.svg = this.make('svg', {role: 'img'}); this.whole = {x: 0, y: 0, w: 360, h: 150}; this.view = {...this.whole};
    const land = this.make('path', {class: 'land', d: LAND.filter(l => l.some((v, i) => i % 2 && v > -60)).map(l => { let d = ''; for (let i = 0; i < l.length; i += 2) d += (i ? 'L' : 'M') + (l[i] + 180) + ' ' + this.y(l[i + 1]); return d + 'Z'; }).join('')});
    const cut = this.make('clipPath', {id: 'facecut'}); cut.append(this.make('circle', {r: 19}));
    this.dots = this.make('g'); this.svg.append(cut, land, this.dots); box.append(this.svg);
    box.addEventListener('keydown', e => { if (e.key !== 'Escape' || !this.open) return; if (this.card) this.shut(); else this.choose(null); });
    this.svg.addEventListener('wheel', e => { e.preventDefault(); this.zoom(e.deltaY < 0 ? 1.25 : 0.8, this.at(e)); }, {passive: false});
    let last = null, moved = 0;
    this.svg.addEventListener('pointerdown', e => { last = e; moved = 0; });
    this.svg.addEventListener('pointermove', e => {
      if (!last || !e.buttons) { last = null; return; }
      const k = this.scale(); this.view.x -= (e.clientX - last.clientX) / k; this.view.y -= (e.clientY - last.clientY) / k;
      this.unpeek(); moved += Math.abs(e.clientX - last.clientX) + Math.abs(e.clientY - last.clientY); last = e; this.look();
    });
    this.svg.addEventListener('click', e => { if (moved < 5) { const i = e.target.closest('[data-i]')?.dataset.i; this.choose(i === undefined ? null : +i); } });
    this.svg.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.dataset?.i) { e.preventDefault(); this.choose(+e.target.dataset.i); } });
    new ResizeObserver(() => { this.look(); if (this.open) this.bloom(true); }).observe(this.svg);
  }
  make(tag, attributes = {}) { const el = document.createElementNS(this.ns, tag); for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, v); return el; }
  y(lat) { return Math.round((84 - Math.max(-62, Math.min(84, lat))) * 100) / 100; }
  scale() { const r = this.svg.getBoundingClientRect(); return Math.min(r.width / this.view.w, r.height / this.view.h) || 1; }
  at(e) { const r = this.svg.getBoundingClientRect(), k = this.scale(); return {x: this.view.x + this.view.w / 2 + (e.clientX - r.left - r.width / 2) / k, y: this.view.y + this.view.h / 2 + (e.clientY - r.top - r.height / 2) / k}; }
  zoom(by, spot) {
    this.unpeek();
    const v = this.view, w = Math.max(6, Math.min(this.whole.w, v.w / by)), k = w / v.w, p = spot || {x: v.x + v.w / 2, y: v.y + v.h / 2};
    this.view = {x: p.x - (p.x - v.x) * k, y: p.y - (p.y - v.y) * k, w, h: v.h * k}; this.look();
  }
  look() {
    const v = this.view, far = this.whole;
    v.x = Math.max(far.x - v.w / 2, Math.min(far.x + far.w - v.w / 2, v.x)); v.y = Math.max(far.y - v.h / 2, Math.min(far.y + far.h - v.h / 2, v.y));
    this.svg.setAttribute('viewBox', `${v.x} ${v.y} ${v.w} ${v.h}`);
    const k = this.scale(); // the dots keep their size on the screen
    const all = [...this.dots.children], at = all.map(g => [g.dataset.x * k, g.dataset.y * k]), real = at.map(p => [...p]);
    for (let round = 0; round < 12 && all.length < 80; round++) for (let a = 0; a < at.length; a++) for (let b = a + 1; b < at.length; b++) { // places close together make room
      const dx = at[b][0] - at[a][0], dy = at[b][1] - at[a][1], d = Math.hypot(dx, dy); if (d >= 66) continue;
      const ux = d ? dx / d : 1, uy = d ? dy / d : 0, push = (66 - d) / 2, fixed = this.chosen;
      if (a !== fixed) { at[a][0] -= ux * push; at[a][1] -= uy * push; } if (b !== fixed) { at[b][0] += ux * push; at[b][1] += uy * push; }
    }
    all.forEach((g, i) => {
      g.setAttribute('transform', `translate(${at[i][0] / k} ${at[i][1] / k}) scale(${1 / k})`);
      const x = real[i][0] - at[i][0], y = real[i][1] - at[i][1], stem = g.querySelector('.stem'), spot = g.querySelector('.spot');
      stem.setAttribute('x2', x); stem.setAttribute('y2', y); spot.setAttribute('cx', x); spot.setAttribute('cy', y);
    });
    if (this.open) { const p = this.places[this.chosen], r = this.svg.getBoundingClientRect(); this.open.style.left = (p.lon + 180 - v.x - v.w / 2) * k + r.width / 2 + 'px'; this.open.style.top = (this.y(p.lat) - v.y - v.h / 2) * k + r.height / 2 + 'px'; }
  }
  show(places, label, scan) { // while a search runs, an open circle stays as it is
    const old = this.open && this.scan === scan ? this.places[this.chosen] : null, next = old ? places.findIndex(p => p.lat === old.lat && p.lon === old.lon) : -1;
    const same = next >= 0 && JSON.stringify(old) === JSON.stringify(places[next]);
    if (next < 0) this.close(); else if (!this.open.contains(document.querySelector('.petal:hover'))) this.unpeek();
    this.places = places; this.scan = scan; this.chosen = next < 0 ? null : next; this.svg.setAttribute('aria-label', label);
    this.dots.replaceChildren(...places.map((p, i) => {
      const first = p.accounts[0], names = [...new Set(p.accounts.map(a => a.username))];
      const g = this.make('g', {'data-i': i, 'data-x': p.lon + 180, 'data-y': this.y(p.lat), class: `place ${p.kind} ${hue(first.site)}` + (i === next ? ' on' : ''), tabindex: 0, role: 'button', 'aria-label': `${p.name}: ${p.accounts.length}`});
      const text = (name, y, value) => { const el = this.make('text', {class: name, y}); el.textContent = value; return el; };
      g.append(this.make('line', {class: 'stem'}), this.make('circle', {class: 'spot', r: 3}), this.make('circle', {class: 'disc', r: 21}), text('letter', 6, [...first.site][0].toUpperCase()),
        text('label', -27, p.accounts.length > 1 ? `${p.name} (${p.accounts.length})` : p.name), text('who', 35, names.slice(0, 2).join(S.language === 'ar' ? '، ' : ', ').slice(0, 40) + (names.length > 2 ? ` +${names.length - 2}` : '')));
      this.portrait(g, p.accounts);
      g.addEventListener('pointerenter', e => { if (e.pointerType !== 'touch' && !e.buttons && !this.open) this.peek(g.querySelector('.disc'), p.accounts, p.name); });
      g.addEventListener('pointerleave', () => this.unpeek()); return g;
    }));
    if (next < 0) this.fit(); else { this.look(); if (!same) this.bloom(true); }
  }
  async portrait(g, accounts) { // the first picture that the accounts of a place have
    for (const a of accounts.slice(0, 6)) {
      const url = await this.face(a); if (!url) continue;
      const img = this.make('image', {href: url, x: -19, y: -19, width: 38, height: 38, preserveAspectRatio: 'xMidYMid slice', 'clip-path': 'url(#facecut)'});
      img.addEventListener('error', () => img.remove()); g.querySelector('.letter').after(img); return;
    }
  }
  round(a) { // the picture of an account, or the first letter of the site
    const el = h('span', {class: `avatar round ${hue(a.site)}`, 'aria-hidden': 'true'}, [...a.site][0].toUpperCase());
    this.face(a).then(url => { if (url) { const letter = el.textContent; el.replaceChildren(h('img', {src: url, alt: '', onerror: () => el.replaceChildren(letter)})); } });
    return el;
  }
  peek(at, accounts, place) { // under the mouse: larger, with everything it says. The mouse passes through it, so moving away ends it.
    this.unpeek(); const a = accounts[0], one = accounts.length === 1, box = this.box.getBoundingClientRect(), spot = at.getBoundingClientRect();
    const el = this.peeked = h('div', {class: 'peek', 'aria-hidden': 'true'}, this.round(a), h('b', {}, h('bdi', {}, one ? a.name || a.username : `${place} (${accounts.length})`)),
      one ? [h('div', {class: 'muted small'}, h('bdi', {dir: 'ltr'}, `${a.site} · ${a.username}`)), h('div', {class: 'small'}, h('bdi', {}, a.text)), a.bio && h('p', {dir: 'auto'}, a.bio)]
        : [...accounts.slice(0, 5).map(x => h('div', {class: 'small one'}, h('bdi', {}, x.name || x.username), h('span', {class: 'muted'}, ' · ', h('bdi', {}, x.site)))), accounts.length > 5 && h('div', {class: 'muted small', dir: 'ltr'}, `+${accounts.length - 5}`)]);
    this.box.append(el);
    const x = spot.left + spot.width / 2 - box.left, y = spot.top + spot.height / 2 - box.top, w = el.offsetWidth, tall = el.offsetHeight;
    const left = Math.max(6, Math.min(box.width - w - 6, x - w / 2)), top = Math.max(6, Math.min(box.height - tall - 6, y - 58));
    el.style.left = left + 'px'; el.style.top = top + 'px'; el.style.transformOrigin = `${x - left}px ${y - top}px`; // it grows out of the picture
    el.getBoundingClientRect(); el.classList.add('on');
  }
  unpeek() { const el = this.peeked; if (!el) return; this.peeked = null; el.classList.remove('on'); setTimeout(() => el.remove(), 170); }
  close() { this.unpeek(); this.shut(); this.open?.remove(); this.open = null; this.svg.classList.remove('dim', 'low'); }
  shut() { this.card?.remove(); this.card = null; }
  bloom(quiet) { // the accounts of the chosen place in a circle around it, as many as fit
    const list = this.places[this.chosen].accounts, box = this.svg.getBoundingClientRect(); if (!box.width) return;
    const most = Math.min(box.width / 2 - 68, box.height / 2 - 66), needs = n => Math.max(142, n > 1 ? 76 / Math.sin(Math.PI / n) : 0), tight = most < needs(3);
    let room = tight ? 6 : 9; while (!tight && room > 3 && needs(room) > most) room--; // a low window gets an oval of pictures with names
    const size = list.length <= Math.min(room, 8) ? list.length : room - 1, from = this.from < list.length ? this.from : 0, now = list.slice(from, from + size), rest = list.length - now.length;
    const petals = now.map(a => h('button', {type: 'button', class: 'petal', 'aria-label': `${a.site}: ${a.username}`, onclick: () => this.tell(a), onpointerleave: () => this.unpeek(),
      onpointerenter: e => { if (e.pointerType !== 'touch' && !this.card) this.peek(e.currentTarget.querySelector('.avatar'), [a]); }}, this.round(a),
      h('b', {class: 'cut'}, h('bdi', {}, a.name || a.username)), h('span', {class: 'cut muted'}, h('bdi', {}, a.site)), a.bio && h('span', {class: 'bio'}, h('bdi', {}, a.bio))));
    if (rest) petals.push(h('button', {type: 'button', class: 'petal', 'aria-label': T("Show more ({n})", {n: rest}), onclick: () => { this.from = from + size; this.shut(); this.bloom(); this.open.querySelector('.petal')?.focus(); }}, h('span', {class: 'avatar round', dir: 'ltr'}, `+${rest}`)));
    const down = tight ? Math.max(60, box.height / 2 - 44) : needs(petals.length), across = tight ? Math.max(100, Math.min(box.width / 2 - 66, 250)) : down, ring = h('div', {class: 'ring' + (quiet ? ' quiet' : '') + (tight ? ' tight' : '')});
    petals.forEach((el, i) => {
      const turn = -Math.PI / 2 + i * 2 * Math.PI / petals.length, spoke = h('i', {class: 'spoke'});
      const x = across * Math.cos(turn), y = down * Math.sin(turn);
      spoke.style.width = Math.hypot(x, y) + 'px'; spoke.style.transform = `rotate(${Math.atan2(y, x)}rad)`; ring.append(spoke);
      el.style.setProperty('--x', x + 'px'); el.style.setProperty('--y', y + 'px'); el.style.animationDelay = i * 35 + 'ms';
    });
    ring.append(...petals); this.unpeek(); this.open?.remove(); this.open = ring; this.svg.after(ring); this.svg.classList.add('dim'); this.svg.classList.toggle('low', tight); this.look();
  }
  tell(a) { // everything about one account, over the circle
    this.unpeek(); this.shut(); const back = document.activeElement, close = h('button', {type: 'button', class: 'close', title: T("Close"), 'aria-label': T("Close"), onclick: () => { this.shut(); back?.focus(); }}, '×');
    this.card = h('div', {class: 'mapcard', role: 'dialog', 'aria-label': `${a.site}: ${a.username}`}, close, this.round(a), h('b', {}, h('bdi', {}, a.name || a.username)), h('div', {class: 'muted small'}, h('bdi', {dir: 'ltr'}, `${a.site} · ${a.username}`)),
      h('div', {class: 'small'}, h('bdi', {}, a.text)), a.bio && h('p', {dir: 'auto'}, a.bio), /^https?:/.test(a.url) && h('a', {href: a.url, target: '_blank', rel: 'noopener noreferrer'}, T("Open the page")));
    this.box.append(this.card); close.focus();
  }
  fit() {
    if (!this.places.length) { this.view = {...this.whole}; return this.look(); }
    const xs = this.places.map(p => p.lon + 180), ys = this.places.map(p => this.y(p.lat)), w = Math.min(360, Math.max(50, (Math.max(...xs) - Math.min(...xs)) * 1.5)), h = Math.min(150, Math.max(26, (Math.max(...ys) - Math.min(...ys)) * 1.6));
    this.view = {x: (Math.max(...xs) + Math.min(...xs)) / 2 - w / 2, y: (Math.max(...ys) + Math.min(...ys)) / 2 - h / 2, w, h}; this.look();
  }
  choose(i, move) {
    this.close(); this.chosen = i; this.from = 0; for (const g of this.dots.children) g.classList.toggle('on', +g.dataset.i === i);
    if (!move) this.pick(i); // may change the size of the map
    if (i === null) return this.look();
    const p = this.places[i]; this.view.x = p.lon + 180 - this.view.w / 2; this.view.y = this.y(p.lat) - this.view.h / 2 + (this.svg.getBoundingClientRect().height < 420 ? 8 : 31) / this.scale(); this.look(); this.bloom();
  }
}
