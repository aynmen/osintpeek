'use strict';
/* The map of stated places: plain SVG from the coastlines in land.js. No map service is asked. */

class PlaceMap {
  constructor(box, pick) {
    this.ns = 'http://www.w3.org/2000/svg'; this.pick = pick; this.places = []; this.chosen = null;
    this.svg = this.make('svg', {role: 'img'}); this.whole = {x: 0, y: 0, w: 360, h: 150}; this.view = {...this.whole};
    const land = this.make('path', {class: 'land', d: LAND.filter(l => l.some((v, i) => i % 2 && v > -60)).map(l => { let d = ''; for (let i = 0; i < l.length; i += 2) d += (i ? 'L' : 'M') + (l[i] + 180) + ' ' + this.y(l[i + 1]); return d + 'Z'; }).join('')});
    this.dots = this.make('g'); this.svg.append(land, this.dots); box.append(this.svg);
    this.svg.addEventListener('wheel', e => { e.preventDefault(); this.zoom(e.deltaY < 0 ? 1.25 : 0.8, this.at(e)); }, {passive: false});
    let last = null, moved = 0;
    this.svg.addEventListener('pointerdown', e => { last = e; moved = 0; });
    this.svg.addEventListener('pointermove', e => {
      if (!last || !e.buttons) { last = null; return; }
      const k = this.scale(); this.view.x -= (e.clientX - last.clientX) / k; this.view.y -= (e.clientY - last.clientY) / k;
      moved += Math.abs(e.clientX - last.clientX) + Math.abs(e.clientY - last.clientY); last = e; this.look();
    });
    this.svg.addEventListener('click', e => { if (moved < 5) { const i = e.target.closest('[data-i]')?.dataset.i; this.choose(i === undefined ? null : +i); } });
    this.svg.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.dataset?.i) { e.preventDefault(); this.choose(+e.target.dataset.i); } });
    new ResizeObserver(() => this.look()).observe(this.svg);
  }
  make(tag, attributes = {}) { const el = document.createElementNS(this.ns, tag); for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, v); return el; }
  y(lat) { return Math.round((84 - Math.max(-62, Math.min(84, lat))) * 100) / 100; }
  scale() { const r = this.svg.getBoundingClientRect(); return Math.min(r.width / this.view.w, r.height / this.view.h) || 1; }
  at(e) { const r = this.svg.getBoundingClientRect(), k = this.scale(); return {x: this.view.x + this.view.w / 2 + (e.clientX - r.left - r.width / 2) / k, y: this.view.y + this.view.h / 2 + (e.clientY - r.top - r.height / 2) / k}; }
  zoom(by, spot) {
    const v = this.view, w = Math.max(6, Math.min(this.whole.w, v.w / by)), k = w / v.w, p = spot || {x: v.x + v.w / 2, y: v.y + v.h / 2};
    this.view = {x: p.x - (p.x - v.x) * k, y: p.y - (p.y - v.y) * k, w, h: v.h * k}; this.look();
  }
  look() {
    const v = this.view, far = this.whole;
    v.x = Math.max(far.x - v.w / 2, Math.min(far.x + far.w - v.w / 2, v.x)); v.y = Math.max(far.y - v.h / 2, Math.min(far.y + far.h - v.h / 2, v.y));
    this.svg.setAttribute('viewBox', `${v.x} ${v.y} ${v.w} ${v.h}`);
    const k = this.scale(); // the dots keep their size on the screen
    for (const g of this.dots.children) g.setAttribute('transform', `translate(${g.dataset.x} ${g.dataset.y}) scale(${1 / k})`);
  }
  show(places, label) {
    this.places = places; this.chosen = null; this.svg.setAttribute('aria-label', label);
    this.dots.replaceChildren(...places.map((p, i) => {
      const g = this.make('g', {'data-i': i, 'data-x': p.lon + 180, 'data-y': this.y(p.lat), class: 'place ' + p.kind, tabindex: 0, role: 'button', 'aria-label': `${p.name}: ${p.accounts.length}`}), title = this.make('title'), text = this.make('text', {y: -10 - Math.min(10, p.accounts.length * 1.5)});
      title.textContent = p.accounts.map(a => `${a.site}: ${a.username}`).join('\n'); text.textContent = p.accounts.length > 1 ? `${p.name} (${p.accounts.length})` : p.name;
      g.append(this.make('circle', {r: 6 + Math.min(10, p.accounts.length * 1.5)}), text, title); return g;
    }));
    this.fit();
  }
  fit() {
    if (!this.places.length) { this.view = {...this.whole}; return this.look(); }
    const xs = this.places.map(p => p.lon + 180), ys = this.places.map(p => this.y(p.lat)), w = Math.min(360, Math.max(50, (Math.max(...xs) - Math.min(...xs)) * 1.5)), h = Math.min(150, Math.max(26, (Math.max(...ys) - Math.min(...ys)) * 1.6));
    this.view = {x: (Math.max(...xs) + Math.min(...xs)) / 2 - w / 2, y: (Math.max(...ys) + Math.min(...ys)) / 2 - h / 2, w, h}; this.look();
  }
  choose(i, move) {
    this.chosen = i; for (const g of this.dots.children) g.classList.toggle('on', +g.dataset.i === i);
    if (i !== null && move) { const p = this.places[i]; this.view.x = p.lon + 180 - this.view.w / 2; this.view.y = this.y(p.lat) - this.view.h / 2; this.look(); }
    if (!move) this.pick(i);
  }
}
