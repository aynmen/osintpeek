'use strict';
/* The graph canvas: layout, drawing and mouse/keyboard handling. It knows nothing
   about scans; app.js gives it nodes and edges and listens to its events. */

const ICONS = { // 24x24 outlines
  person: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 20c1-4 4-6 8-6s7 2 8 6',
  username: 'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Zm0 0v1.5a2.5 2.5 0 0 0 5 0V12a9 9 0 1 0-3.5 7.1',
  account: 'M4 5h16v14H4ZM9 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM6 16c.5-2 1.500-2.500 3-2.500s2.500.500 3 2.500M15 10h3M15 14h3',
  domain: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18',
  email: 'M3 6h18v12H3ZM3 7l9 6 9-6',
  address: 'M4 4h16v6H4ZM4 14h16v6H4ZM7 7h.01M7 17h.01',
  number: 'M9 4 7 20M17 4l-2 16M4 9h16M3 15h16',
  network: 'M9 3h6v5H9ZM3 16h6v5H3ZM15 16h6v5h-6ZM12 8v4M6 16v-4h12v4',
};
const RADIUS = {person: 22, username: 20, domain: 17, email: 15, account: 14, address: 11, network: 14};

class GraphView {
  constructor(canvas, on) {
    this.canvas = canvas; this.on = on; this.ctx = canvas.getContext('2d');
    this.nodes = new Map(); this.edges = new Map(); this.hiddenTypes = new Set();
    this.removed = new Map(); this.era = 0; this.past = []; this.future = []; this.minScore = 0;
    this.scans = new Map(); this.only = null; // the elements of each search, and the one that is shown
    this.selected = new Set(); this.view = {x: 0, y: 0, k: 1}; this.heat = 0; this.layout = 'organic';
    this.paths = Object.fromEntries(Object.entries(ICONS).map(([k, d]) => [k, new Path2D(d)]));
    new ResizeObserver(() => this.resize()).observe(canvas);
    matchMedia('(prefers-color-scheme:dark)').addEventListener('change', () => this.recolour());
    this.listen(); this.resize();
  }

  // Data
  // Scans call this again and again while they run, so what the user removed stays away.
  // A search that began after the removal (`era` counts them) may bring it back.
  add(data, near, era = Infinity) {
    const start = this.nodes.size, gone = key => this.removed.has(key) && (era > this.removed.get(key) ? !this.removed.delete(key) : true);
    for (const n of data.nodes) {
      if (gone(n.id)) continue;
      const old = this.nodes.get(n.id);
      if (old) { Object.assign(old, n); continue; }
      const link = data.edges.find(e => (e.source === n.id && this.nodes.has(e.target)) || (e.target === n.id && this.nodes.has(e.source)));
      const by = near || (link && this.nodes.get(link.source === n.id ? link.target : link.source));
      const a = Math.random() * 7, r = 60 + Math.random() * 80;
      this.nodes.set(n.id, {...n, x: (by ? by.x : 0) + Math.cos(a) * r, y: (by ? by.y : 0) + Math.sin(a) * r, vx: 0, vy: 0});
    }
    for (const e of data.edges) {
      if (!this.nodes.has(e.source) || !this.nodes.has(e.target)) continue;
      const key = this.key(e), old = this.edges.get(key);
      if (!gone(key) && (!old || old.weight < e.weight)) this.edges.set(key, e);
    }
    this.index();
    if (this.nodes.size !== start) this.arrange(start === 0);
    else this.draw();
  }
  load(data) { // a graph file; its elements keep their places
    const fresh = data.nodes.filter(n => !this.nodes.has(n.id)), placed = fresh.length && fresh.every(n => Number.isFinite(n.x) && Number.isFinite(n.y));
    this.put(data);
    if (!placed) return;
    this.heat = 0; const x = this.nodes.size > fresh.length ? Math.max(...[...this.nodes.values()].filter(n => !fresh.some(f => f.id === n.id)).map(n => n.x)) + 200 - Math.min(...fresh.map(n => n.x)) : 0;
    for (const f of fresh) Object.assign(this.nodes.get(f.id), {x: f.x + x, y: f.y});
    this.fit();
  }
  key(e) { return [e.source, e.target, e.type, e.label || ''].join('\n'); }
  index() {
    this.links = new Map([...this.nodes.keys()].map(id => [id, new Set()]));
    for (const e of this.edges.values()) { this.links.get(e.source).add(e.target); this.links.get(e.target).add(e.source); }
    this.groups = []; const seen = new Set(); // parts that no edge connects
    for (const id of this.nodes.keys()) {
      if (seen.has(id)) continue;
      const group = [], todo = [id]; seen.add(id);
      while (todo.length) { const i = todo.pop(); group.push(this.nodes.get(i)); for (const m of this.links.get(i)) if (!seen.has(m)) { seen.add(m); todo.push(m); } }
      this.groups.push(group);
    }
  }

  // Changes by the user, each of which can be undone
  change(op) { op.redo(); this.past.push(op); if (this.past.length > 200) this.past.shift(); this.future = []; this.changed(); }
  undo() { const op = this.past.pop(); if (op) { op.undo(); this.future.push(op); this.changed(); } }
  redo() { const op = this.future.pop(); if (op) { op.redo(); this.past.push(op); this.changed(); } }
  changed() { for (const id of this.selected) if (!this.nodes.has(id)) this.selected.delete(id); this.index(); this.draw(); this.on.change(); }
  remove(ids) {
    const gone = new Set(ids), nodes = [...gone].map(i => this.nodes.get(i)).filter(Boolean);
    const edges = [...this.edges].filter(([, e]) => gone.has(e.source) || gone.has(e.target));
    if (!nodes.length) return;
    this.change({
      redo: () => { for (const n of nodes) { this.nodes.delete(n.id); this.removed.set(n.id, this.era); } for (const [k] of edges) this.edges.delete(k); },
      undo: () => { for (const n of nodes) { this.nodes.set(n.id, n); this.removed.delete(n.id); } for (const [k, e] of edges) if (this.nodes.has(e.source) && this.nodes.has(e.target)) this.edges.set(k, e); },
    });
  }
  put(data, near) {
    const fresh = new Set(data.nodes.filter(n => !this.nodes.has(n.id)).map(n => n.id)), edges = new Map(data.edges.map(e => [this.key(e), this.edges.get(this.key(e))]));
    const gone = [...fresh, ...edges.keys()].filter(k => this.removed.has(k)).map(k => [k, this.removed.get(k)]);
    const old = data.nodes.filter(n => !fresh.has(n.id)).map(n => [this.nodes.get(n.id), {...this.nodes.get(n.id)}]);
    let made; // the same objects come back on redo, because later steps refer to them
    this.change({
      redo: () => { if (made) { for (const n of made) this.nodes.set(n.id, n); } this.add(data, near); made = [...fresh].map(i => this.nodes.get(i)); },
      undo: () => {
        for (const [k, e] of edges) e ? this.edges.set(k, e) : this.edges.delete(k);
        for (const i of fresh) this.nodes.delete(i);
        for (const [n, was] of old) { const {x, y, vx, vy} = n; for (const k of Object.keys(n)) delete n[k]; Object.assign(n, was, {x, y, vx, vy}); }
        for (const [k, era] of gone) this.removed.set(k, era);
        for (const [k, e] of this.edges) if (!this.nodes.has(e.source) || !this.nodes.has(e.target)) this.edges.delete(k);
      },
    });
  }
  unlink(e) { const k = this.key(e); this.change({redo: () => { this.edges.delete(k); this.removed.set(k, this.era); }, undo: () => { this.removed.delete(k); if (this.nodes.has(e.source) && this.nodes.has(e.target)) this.edges.set(k, e); }}); }
  edit(ids, patch) {
    const nodes = ids.map(i => this.nodes.get(i)).filter(Boolean), old = nodes.map(n => Object.fromEntries(Object.keys(patch).map(k => [k, n[k]])));
    this.change({redo: () => nodes.forEach(n => Object.assign(n, patch)), undo: () => nodes.forEach((n, i) => Object.assign(n, old[i]))});
  }
  path(a, b) { // fewest links between two elements
    const from = new Map([[a, null]]), todo = [a];
    for (let i = 0; i < todo.length && !from.has(b); i++) for (const m of this.links.get(todo[i])) if (!from.has(m) && this.shown(this.nodes.get(m))) { from.set(m, todo[i]); todo.push(m); }
    const out = []; if (from.has(b)) for (let i = b; i !== null; i = from.get(i)) out.push(i);
    return out;
  }
  save() {
    const tidy = ({vx, vy, ...n}) => ({...n, x: Math.round(n.x), y: Math.round(n.y)}); // without the speed
    return {osintpeek: 1, nodes: [...this.nodes.values()].map(tidy), edges: [...this.edges.values()]};
  }
  radius(n) { return (RADIUS[n.type] || 14) + Math.min(10, Math.sqrt(this.links.get(n.id)?.size || 0) * 0.9); }
  inScope(n) { return !this.only || this.scans.get(this.only).has(n.id) || ![...this.scans.values()].some(s => s.has(n.id)); }
  shown(n) { return this.inScope(n) && !this.hiddenTypes.has(n.type) && !(this.hideDead && n.state === 'not resolved')
    && !(this.minScore && n.type === 'account' && n.score !== undefined && n.score < this.minScore); }

  // Layout
  arrange(fit) {
    if (fit) this.touched = false;
    this.fitSoon = !this.touched;
    if (this.layout === 'organic') { this.heat = Math.max(this.heat, fit ? 1 : 0.6); this.run(); return; }
    this.heat = 0; this.layout === 'circle' ? this.circle() : this.tree();
    this.fit();
  }
  levels() { // breadth-first from the best connected node of every component
    const left = new Set([...this.nodes.values()].filter(n => this.shown(n)).map(n => n.id)), out = [];
    while (left.size) {
      const root = [...left].sort((a, b) => this.links.get(b).size - this.links.get(a).size)[0];
      left.delete(root); const levels = [[root]];
      for (let level = levels[0]; level.length;) {
        const next = [];
        for (const id of level) for (const m of this.links.get(id)) if (left.delete(m)) next.push(m);
        if (next.length) levels.push(next);
        level = next;
      }
      out.push(levels);
    }
    return out;
  }
  circle() {
    this.pack(this.levels().map(levels => {
      let r = 0; const put = [];
      const rings = levels.flatMap(l => { // a crowded level gets several rings
        const out = []; let i = 0;
        for (let room = Math.max(12, Math.ceil(Math.sqrt(l.length) * 2.2)); i < l.length; room += 10) { out.push(l.slice(i, i + room)); i += room; }
        return out;
      });
      rings.forEach((l, i) => {
        r = i ? Math.max(r + 105, l.length * 66 / (2 * Math.PI)) : 0;
        l.forEach((id, j) => { const a = j / l.length * 2 * Math.PI; put.push([id, Math.cos(a) * r, Math.sin(a) * r]); });
      });
      return put;
    }));
  }
  tree() {
    this.pack(this.levels().map(levels => {
      const wide = Math.max(5, Math.ceil(Math.sqrt(levels.flat().length) * 1.1)), put = []; let y = 0;
      for (const l of levels) {
        for (let i = 0; i < l.length; i += wide) {
          const row = l.slice(i, i + wide); row.forEach((id, j) => put.push([id, (j - (row.length - 1) / 2) * 150, y])); y += 80;
        }
        y += 35;
      }
      return put;
    }));
  }
  pack(parts) { // puts the unconnected parts next to each other, in lines like text
    const boxes = parts.map(put => {
      const xs = put.map(p => p[1]), ys = put.map(p => p[2]), x = Math.min(...xs), y = Math.min(...ys);
      return {put, x, y, w: Math.max(...xs) - x + 170, h: Math.max(...ys) - y + 110};
    }).sort((a, b) => b.h - a.h);
    const line = Math.max(boxes[0]?.w || 0, Math.sqrt(boxes.reduce((s, b) => s + b.w * b.h, 0)) * 1.3); let x = 0, y = 0, high = 0;
    for (const b of boxes) {
      if (x && x + b.w > line) { x = 0; y += high; high = 0; }
      for (const [id, px, py] of b.put) { const n = this.nodes.get(id); n.x = x + px - b.x; n.y = y + py - b.y; }
      x += b.w; high = Math.max(high, b.h);
    }
  }
  run() {
    if (this.running) return;
    this.running = true;
    const step = () => {
      const steps = this.nodes.size > 500 ? 1 : 3;
      for (let i = 0; i < steps; i++) this.tick();
      if (this.fitSoon) this.fit(true);
      this.draw();
      if (this.heat > 0.02) requestAnimationFrame(step);
      else { this.running = false; this.heat = 0; this.fitSoon = false; }
    };
    requestAnimationFrame(step);
  }
  tick() {
    const nodes = [...this.nodes.values()].filter(n => this.shown(n)), cell = 230, grid = new Map(), h = this.heat;
    for (const n of nodes) {
      const k = Math.floor(n.x / cell) + ',' + Math.floor(n.y / cell);
      grid.has(k) ? grid.get(k).push(n) : grid.set(k, [n]);
    }
    for (const n of nodes) { // only near neighbours push, which keeps thousands of nodes fluid
      const cx = Math.floor(n.x / cell), cy = Math.floor(n.y / cell);
      for (let i = cx - 1; i <= cx + 1; i++) for (let j = cy - 1; j <= cy + 1; j++) for (const m of grid.get(i + ',' + j) || []) {
        if (m === n) continue;
        const dx = n.x - m.x || Math.random() - 0.5, dy = n.y - m.y || Math.random() - 0.5, d2 = Math.max(dx * dx + dy * dy, 60);
        if (d2 < cell * cell) { const f = (RADIUS[n.type] > 16 && RADIUS[m.type] > 16 ? 30000 : 9000) * h / d2 / Math.sqrt(d2); n.vx += dx * f; n.vy += dy * f; }
      }
    }
    const parts = this.groups.map(g => g.filter(n => this.shown(n))).filter(g => g.length).map(g => {
      let x = 0, y = 0, r = 0;
      for (const n of g) { x += n.x / g.length; y += n.y / g.length; }
      for (const n of g) { r += ((n.x - x) ** 2 + (n.y - y) ** 2) / g.length; n.vx += (x - n.x) * 0.006 * h; n.vy += (y - n.y) * 0.006 * h; }
      return {g, x, y, r: Math.sqrt(r) * 1.6 + 60, mx: -x * 0.01 * h, my: -y * 0.01 * h};
    });
    if (parts.length < 200) for (const a of parts) for (const b of parts) { // separate scans stay side by side
      if (a === b) continue;
      const dx = a.x - b.x || Math.random() - 0.5, dy = a.y - b.y || Math.random() - 0.5, d = Math.hypot(dx, dy), over = a.r + b.r - d;
      if (over > 0) { const f = over * 0.12 * b.g.length / (a.g.length + b.g.length) / d; a.mx += dx * f; a.my += dy * f; }
    }
    for (const p of parts) for (const n of p.g) if (n !== this.dragged) { n.x += p.mx; n.y += p.my; }
    for (const e of this.edges.values()) {
      const a = this.nodes.get(e.source), b = this.nodes.get(e.target);
      if (!this.shown(a) || !this.shown(b)) continue;
      const many = Math.max(this.links.get(a.id).size, this.links.get(b.id).size), length = 85 + Math.sqrt(many) * 17;
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, f = (d - length) / d * 0.09 * h;
      const wa = this.links.get(b.id).size / (this.links.get(a.id).size + this.links.get(b.id).size);
      a.vx += dx * f * wa * 2; a.vy += dy * f * wa * 2; b.vx -= dx * f * (1 - wa) * 2; b.vy -= dy * f * (1 - wa) * 2;
    }
    for (const n of nodes) {
      const v = Math.hypot(n.vx, n.vy), c = v > 40 ? 40 / v : 1;
      if (n !== this.dragged) { n.x += n.vx * c; n.y += n.vy * c; }
      n.vx *= 0.62; n.vy *= 0.62;
    }
    this.heat *= 0.988;
  }

  // View
  resize() {
    const r = this.canvas.getBoundingClientRect(), d = devicePixelRatio || 1;
    if (!r.width) return;
    this.width = r.width; this.height = r.height; this.canvas.width = r.width * d; this.canvas.height = r.height * d;
    if (this.touched || !this.nodes.size) this.draw(); else this.fit();
  }
  fit(soft) {
    const nodes = [...this.nodes.values()].filter(n => this.shown(n));
    if (!nodes.length || !this.width) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of nodes) { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y); y1 = Math.max(y1, n.y); }
    const left = this.canvas.closest('[dir=rtl]') ? -25 : 25, k = Math.min(1.3, (this.width - 160) / (x1 - x0 + 60), (this.height - 130) / (y1 - y0 + 60)), v = this.view, s = soft ? 0.15 : 1;
    v.k += (k - v.k) * s; v.x += (this.width / 2 + left - (x0 + x1) / 2 * k - v.x) * s; v.y += (this.height / 2 - 15 - (y0 + y1) / 2 * k - v.y) * s;
    if (!soft) { this.touched = false; this.draw(); }
  }
  zoom(f, x = this.width / 2, y = this.height / 2) {
    const v = this.view, k = Math.min(4, Math.max(0.04, v.k * f));
    v.x = x - (x - v.x) * k / v.k; v.y = y - (y - v.y) * k / v.k; v.k = k; this.fitSoon = false; this.touched = true; this.draw();
  }
  focus(id) {
    const n = this.nodes.get(id);
    if (!n) return;
    this.hiddenTypes.delete(n.type);
    if (!this.width) { this.select([id]); return; } // not on the screen yet: it is fitted when it appears
    this.view.k = Math.max(this.view.k, 0.9);
    this.view.x = this.width / 2 - n.x * this.view.k; this.view.y = this.height / 2 - n.y * this.view.k;
    this.fitSoon = false; this.touched = true; this.select([id]);
  }
  select(ids) { this.selected = new Set(ids); this.draw(); this.on.select([...this.selected].map(i => this.nodes.get(i)).filter(Boolean)); }

  recolour() { this.colours = null; this.draw(); }
  palette() {
    if (!this.colours) {
      const s = getComputedStyle(document.documentElement);
      this.colours = Object.fromEntries(['flag1', 'flag2', 'flag3', 'flag4', 'bg', 'grid', 'text', 'muted', 'edge', 'raised', 'accent', ...Object.keys(ICONS)].map(k => [k, s.getPropertyValue('--' + k).trim()]));
    }
    return this.colours;
  }
  draw() {
    if (this.queued) return;
    this.queued = true;
    requestAnimationFrame(() => { this.queued = false; this.paint(this.ctx, this.width, this.height, this.view, devicePixelRatio || 1); this.map(); });
  }
  map() { // the overview in the corner
    const c = this.mini?.getContext('2d'), nodes = [...this.nodes.values()].filter(n => this.shown(n)), p = this.palette();
    if (!c) return;
    this.mini.hidden = nodes.length < 12; if (this.mini.hidden) return;
    const w = this.mini.width, h = this.mini.height, v = this.view;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const n of nodes) { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y); y1 = Math.max(y1, n.y); }
    const k = Math.min(w / (x1 - x0 + 120), h / (y1 - y0 + 120)), ox = w / 2 - (x0 + x1) / 2 * k, oy = h / 2 - (y0 + y1) / 2 * k;
    this.mapping = {k, ox, oy}; c.fillStyle = p.raised; c.fillRect(0, 0, w, h);
    for (const n of nodes) { c.fillStyle = p[n.type] || p.muted; c.fillRect(n.x * k + ox - 1.5, n.y * k + oy - 1.5, 3, 3); }
    c.strokeStyle = p.accent; c.lineWidth = 1.5; c.strokeRect(-v.x / v.k * k + ox, -v.y / v.k * k + oy, this.width / v.k * k, this.height / v.k * k);
  }
  paint(c, w, h, v, d) {
    const p = this.palette();
    c.setTransform(d, 0, 0, d, 0, 0); c.fillStyle = p.bg; c.fillRect(0, 0, w, h);
    const gap = 40 * v.k;
    if (gap > 14) {
      c.strokeStyle = p.grid; c.lineWidth = 1; c.beginPath();
      for (let x = v.x % gap; x < w; x += gap) { c.moveTo(x, 0); c.lineTo(x, h); }
      for (let y = v.y % gap; y < h; y += gap) { c.moveTo(0, y); c.lineTo(w, y); }
      c.stroke();
    }
    c.translate(v.x, v.y); c.scale(v.k, v.k);
    const near = new Set(this.selected);
    for (const id of this.selected) for (const m of this.links.get(id) || []) near.add(m);
    const faded = this.selected.size > 0;
    for (const e of this.edges.values()) {
      const a = this.nodes.get(e.source), b = this.nodes.get(e.target);
      if (!this.shown(a) || !this.shown(b)) continue;
      const lit = this.selected.has(a.id) || this.selected.has(b.id);
      c.globalAlpha = faded && !lit ? 0.18 : 0.85; c.strokeStyle = lit ? p.accent : p.edge; c.lineWidth = (0.7 + e.weight / 60) / Math.max(1, v.k * 0.8);
      const dx = b.x - a.x, dy = b.y - a.y, l = Math.hypot(dx, dy) || 1, r = this.radius(b) + 4, x = b.x - dx / l * r, y = b.y - dy / l * r;
      c.beginPath(); c.moveTo(a.x, a.y); c.lineTo(x, y);
      if (v.k > 0.35) { c.lineTo(x - (dx * 7 - dy * 3.5) / l, y - (dy * 7 + dx * 3.5) / l); c.moveTo(x, y); c.lineTo(x - (dx * 7 + dy * 3.5) / l, y - (dy * 7 - dx * 3.5) / l); }
      c.stroke();
      if (lit && v.k > 0.7 && this.selected.size === 1) {
        c.globalAlpha = 1; c.font = '10.5px system-ui'; c.textAlign = 'center'; const text = e.label || this.on.edge(e.type), m = c.measureText(text).width;
        c.fillStyle = p.bg; c.fillRect((a.x + b.x) / 2 - m / 2 - 3, (a.y + b.y) / 2 - 8, m + 6, 14); c.fillStyle = p.muted; c.fillText(text, (a.x + b.x) / 2, (a.y + b.y) / 2 + 3);
      }
    }
    const labels = [];
    for (const n of this.nodes.values()) {
      if (!this.shown(n)) continue;
      const r = this.radius(n), on = this.selected.has(n.id), sx = n.x * v.k + v.x, sy = n.y * v.k + v.y;
      if (sx < -90 || sy < -60 || sx > w + 90 || sy > h + 60) continue;
      c.globalAlpha = faded && !near.has(n.id) ? 0.38 : n.state === 'not resolved' ? 0.5 : 1;
      if (on || n === this.hover) { c.beginPath(); c.arc(n.x, n.y, r + 5, 0, 7); c.strokeStyle = p.accent; c.lineWidth = on ? 3 : 1.5; c.stroke(); }
      c.beginPath(); c.arc(n.x, n.y, r, 0, 7); c.fillStyle = p.raised; c.fill(); c.lineWidth = 2; c.strokeStyle = p[n.type] || p.muted; c.stroke();
      if (n.flag) { c.beginPath(); c.arc(n.x, n.y, r + 3.5, 0, 7); c.strokeStyle = p['flag' + n.flag]; c.lineWidth = 4; c.stroke(); c.lineWidth = 2; c.strokeStyle = p[n.type] || p.muted; }
      if (n.comment && v.k > 0.3) { c.beginPath(); c.arc(n.x + r * 0.75, n.y - r * 0.75, 5, 0, 7); c.fillStyle = p.accent; c.fill(); }
      if (v.k > 0.3) {
        const s = r * 1.15 / 24; c.save(); c.translate(n.x - 12 * s, n.y - 12 * s); c.scale(s, s); c.lineWidth = 2; c.lineCap = c.lineJoin = 'round';
        if (this.paths[n.type]) c.stroke(this.paths[n.type]); c.restore();
      }
      labels.push([n, r, on || n === this.hover, c.globalAlpha]);
    }
    // The most connected elements get their label first; one that would cover another waits for zooming in.
    const taken = [], weight = l => (l[2] ? 1e6 : 0) + (l[3] === 1 ? 1e4 : 0) + this.links.get(l[0].id).size;
    for (const [n, r, on, alpha] of labels.sort((a, b) => weight(b) - weight(a))) {
      const big = r > 17; c.globalAlpha = alpha;
      {
        const size = Math.max(big ? 13 : 11.5, (big || on ? 11.5 : 10) / v.k);
        c.font = `${big ? 600 : 400} ${size}px system-ui`; c.textAlign = 'center'; c.direction = 'ltr';
        const text = n.label.length > 30 && !on ? n.label.slice(0, 29) + '…' : n.label;
        const w2 = c.measureText(text).width / 2, y = n.y + r, box = [n.x - w2, y, n.x + w2, y + size + 5];
        if (!on && taken.some(b => b[0] < box[2] && b[2] > box[0] && b[1] < box[3] && b[3] > box[1])) continue;
        taken.push(box); c.lineWidth = 3.5 * size / 11.5; c.strokeStyle = p.bg; c.lineJoin = 'round'; c.strokeText(text, n.x, n.y + r + size + 3); c.fillStyle = p.text; c.fillText(text, n.x, n.y + r + size + 3);
      }
    }
    c.globalAlpha = 1;
    if (this.box) { c.setTransform(d, 0, 0, d, 0, 0); const b = this.box; c.strokeStyle = p.accent; c.lineWidth = 1; c.setLineDash([4, 3]); c.strokeRect(b.x0, b.y0, b.x1 - b.x0, b.y1 - b.y0); c.setLineDash([]); }
  }
  picture() { // the whole graph, not just the visible part
    const nodes = [...this.nodes.values()].filter(n => this.shown(n)), xs = nodes.map(n => n.x), ys = nodes.map(n => n.y);
    if (!nodes.length) return null; // everything is hidden
    const x0 = Math.min(...xs) - 90, y0 = Math.min(...ys) - 60, w = Math.max(...xs) + 90 - x0, h = Math.max(...ys) + 70 - y0;
    const d = Math.min(2, 8000 / Math.max(w, h)), c = document.createElement('canvas'); c.width = w * d; c.height = h * d;
    const old = this.selected; this.selected = new Set(); this.paint(c.getContext('2d'), w, h, {x: -x0, y: -y0, k: 1}, d); this.selected = old;
    return new Promise(done => c.toBlob(done));
  }

  // Input
  at(e) { const r = this.canvas.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; }
  world(q) { return {x: (q.x - this.view.x) / this.view.k, y: (q.y - this.view.y) / this.view.k}; }
  hit(q) {
    const w = this.world(q); let best = null, near = Infinity;
    for (const n of this.nodes.values()) {
      const d = Math.hypot(n.x - w.x, n.y - w.y) - this.radius(n);
      if (this.shown(n) && d < Math.max(4, 6 / this.view.k) && d < near) { best = n; near = d; }
    }
    return best;
  }
  attachMap(mini) {
    this.mini = mini;
    const go = e => {
      if (!e.buttons || !this.mapping) return;
      const r = mini.getBoundingClientRect(), m = this.mapping, x = ((e.clientX - r.left) * mini.width / r.width - m.ox) / m.k, y = ((e.clientY - r.top) * mini.height / r.height - m.oy) / m.k;
      this.view.x = this.width / 2 - x * this.view.k; this.view.y = this.height / 2 - y * this.view.k; this.fitSoon = false; this.touched = true; this.draw();
    };
    mini.addEventListener('pointerdown', e => { mini.setPointerCapture(e.pointerId); go(e); }); mini.addEventListener('pointermove', go);
  }
  listen() {
    const c = this.canvas;
    c.addEventListener('pointerdown', e => {
      if (e.button > 1) return;
      const q = this.at(e), n = this.hit(q); this.press = {...q, n, moved: false, box: e.shiftKey && !n};
      c.setPointerCapture(e.pointerId);
    });
    c.addEventListener('pointermove', e => {
      const q = this.at(e), s = this.press;
      if (!s) { const n = this.hit(q); if (n !== this.hover) { this.hover = n; c.style.cursor = this.pick ? 'crosshair' : n ? 'pointer' : 'grab'; this.draw(); } return; }
      const dx = q.x - s.x, dy = q.y - s.y;
      if (!s.moved && Math.hypot(dx, dy) < 4) return;
      s.moved = true; this.fitSoon = false; this.touched = true;
      if (s.box) { this.box = {x0: s.x, y0: s.y, x1: q.x, y1: q.y}; this.draw(); return; }
      if (s.n) {
        this.dragged = s.n; const group = this.selected.has(s.n.id) ? [...this.selected].map(i => this.nodes.get(i)) : [s.n];
        for (const n of group) { n.x += dx / this.view.k; n.y += dy / this.view.k; }
      } else { this.view.x += dx; this.view.y += dy; }
      s.x = q.x; s.y = q.y; this.draw();
    });
    const end = e => {
      const s = this.press; this.press = this.dragged = null;
      if (!s) return;
      if (this.box) {
        const a = this.world({x: Math.min(this.box.x0, this.box.x1), y: Math.min(this.box.y0, this.box.y1)}), b = this.world({x: Math.max(this.box.x0, this.box.x1), y: Math.max(this.box.y0, this.box.y1)});
        this.box = null; this.select([...this.nodes.values()].filter(n => this.shown(n) && n.x > a.x && n.x < b.x && n.y > a.y && n.y < b.y).map(n => n.id));
      } else if (!s.moved && e.type === 'pointerup') {
        if (this.pick) { const f = this.pick; this.pick = null; c.style.cursor = ''; f(s.n); }
        else if (!s.n) this.select([]);
        else if (e.ctrlKey || e.shiftKey || e.metaKey) { const t = new Set(this.selected); t.has(s.n.id) ? t.delete(s.n.id) : t.add(s.n.id); this.select(t); }
        else this.select([s.n.id]);
      }
    };
    c.addEventListener('pointerup', end); c.addEventListener('pointercancel', end);
    c.addEventListener('dblclick', e => { const n = this.hit(this.at(e)); if (n) this.on.open(n); });
    c.addEventListener('contextmenu', e => {
      e.preventDefault(); const n = this.hit(this.at(e));
      if (n && !this.selected.has(n.id)) this.select([n.id]);
      this.on.menu(n, e.clientX, e.clientY);
    });
    c.addEventListener('wheel', e => { e.preventDefault(); const q = this.at(e); this.zoom(Math.exp(-Math.max(-60, Math.min(60, e.deltaY)) * 0.004), q.x, q.y); }, {passive: false});
    c.addEventListener('keydown', e => {
      const step = 60, move = {ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step]}[e.key];
      if (move) { this.fitSoon = false; this.touched = true; this.view.x += move[0]; this.view.y += move[1]; this.draw(); }
      else if (e.key === '+' || e.key === '=') this.zoom(1.25);
      else if (e.key === '-') this.zoom(0.8);
      else if (e.key === '0') this.fit();
      else if (e.key === 'Escape') { if (this.pick) { const f = this.pick; this.pick = null; f(null); } else this.select([]); }
      else if (e.key === 'Delete' && this.selected.size) this.remove([...this.selected]);
      else if (e.key.toLowerCase() === 'z' && (e.ctrlKey || e.metaKey)) e.shiftKey ? this.redo() : this.undo();
      else if (e.key.toLowerCase() === 'y' && (e.ctrlKey || e.metaKey)) this.redo();
      else if (e.key === 'a' && (e.ctrlKey || e.metaKey)) this.select([...this.nodes.values()].filter(n => this.shown(n)).map(n => n.id));
      else return;
      e.preventDefault();
    });
  }
}
