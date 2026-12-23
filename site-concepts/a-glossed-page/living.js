// The page alive: one vine, one lamp, one pen.
//
// The vine grows. ornament.js holds every stroke with the moment it starts, so
// a stem runs out first, scrolls leave it as it passes, and leaves unfold last.
// The stem beside the text grows only as far as you have read, and its leaves
// stir when you scroll.
//
// The gold is lit. Each ornament is drawn as a flat shape, then shaded as
// raised leaf by WebGL: its surface is worked out from the blurred shape, and
// the lamp (the pointer, or the scroll) passes over it. One context serves
// every piece. Without a graphics card the same shapes are filled with plain gold.
//
// Verse 5 has its own answer: its light and its darkness.
//
// The pen writes. Choosing a word sends a light along the line and down the
// stem to its Greek, which is written as the light arrives.
//
// Nothing runs while nothing changes, and with reduced motion all of it is
// simply there.
(() => {
  'use strict';
  const O = window.ORNAMENT, root = document.documentElement;
  if (!root.classList.contains('alive')) return;
  if (!O) { root.classList.remove('alive'); return; }
  const still = matchMedia('(prefers-reduced-motion: reduce)'), phone = matchMedia('(max-width: 48rem)');
  const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
  const out = t => 1 - (1 - t) ** 3, inOut = t => t < .5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2;

  /* ── drawing a plant at a given age ── */
  const TREFOIL = new Path2D(['', '-'].map(k => {
    const n = v => k ? -v : v;
    return `M0 ${n(.55)}C1.2 ${n(.7)} 1 ${n(1.7)} 1.1 ${n(3)}C1.2 ${n(5.1)} 3.4 ${n(6.7)} 5.3 ${n(6.2)}C7.4 ${n(5.6)} 7.1 ${n(2.8)} 6.1 ${n(1.5)}L5 0L0 0Z`
      + `M3 ${n(1.7)}Q4.7 ${n(3.2)} 4.7 ${n(4.9)}Q3.6 ${n(3.6)} 3 ${n(1.7)}Z`;
  }).join('') + 'M4.2 0L5.9 1.5C7.3 3.1 9.4 2.9 10.6 1.6Q11.8 .7 12.8 0Q11.8 -.7 10.6 -1.6C9.4 -2.9 7.3 -3.1 5.9 -1.5ZM6.4 0Q8.4 .55 10.4 0Q8.4 -.55 6.4 0Z');

  // Work out once, for every stroke, its width and its normal at each point.
  function ready(item) {
    const p = item.at(-1), [w0, w1, swell] = item.slice(3, 6), n = p.length / 2 - 1, q = [];
    let far = 0;
    for (let i = 0; i <= n; i++) {
      const a = Math.max(0, i - 1) * 2, b = Math.min(n, i + 1) * 2, dx = p[b] - p[a], dy = p[b + 1] - p[a + 1], k = Math.hypot(dx, dy) || 1, t = i / n;
      if (i) far += Math.hypot(p[i * 2] - p[i * 2 - 2], p[i * 2 + 1] - p[i * 2 - 1]);
      q.push([p[i * 2], p[i * 2 + 1], -dy / k, dx / k, (w0 + (w1 - w0) * t + swell * Math.sin(Math.PI * t)) / 2, far]);
    }
    return q;
  }
  for (const s of Object.values(O)) if (s.i) s.i = s.i.map(d => ({ k: d[0], a: d[1], b: d[2], d, q: d[0] === 's' || d[0] === 'c' ? ready(d) : null }));

  function stroke(c, q, part) {
    const all = q.at(-1)[5], to = all * part, side = [], back = [];
    let i = 0;
    for (; i < q.length && q[i][5] <= to; i++) side.push(q[i]);
    if (i < q.length && i) {
      const a = q[i - 1], b = q[i], t = (to - a[5]) / (b[5] - a[5] || 1);
      side.push(a.map((v, j) => v + (b[j] - v) * t));
    }
    if (side.length < 2) return;
    // While it grows, the tip is a point.
    const ring = side.map(p => {
      const h = p[4] * (part < 1 ? clamp((to - p[5]) / 9 + .12) : 1);
      back.push([p[0] - p[2] * h, p[1] - p[3] * h]);
      return [p[0] + p[2] * h, p[1] + p[3] * h];
    }).concat(back.reverse());
    const n = ring.length, z = ring[n - 1];
    c.beginPath();
    c.moveTo((z[0] + ring[0][0]) / 2, (z[1] + ring[0][1]) / 2);
    for (let j = 0; j < n; j++) {
      const p = ring[j], m = ring[(j + 1) % n];
      c.quadraticCurveTo(p[0], p[1], (p[0] + m[0]) / 2, (p[1] + m[1]) / 2);
    }
    c.fill();
  }
  const dot = (c, x, y, r) => { c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); };

  function plant(c, shape, age, bend = 0) {
    for (const g of shape.at) {
      c.save(); c.transform(...g);
      for (const { k, a, b, d, q } of shape.i) {
        if (age <= a) continue;
        const t = clamp((age - a) / (b - a));
        if (k === 's') stroke(c, q, t);
        else if (k === 'b') dot(c, d[3], d[4], d[5] * out(t));
        else if (k === 'c') {
          c.save();
          if (bend) { const x = q[0][0], y = q[0][1]; c.translate(x, y); c.rotate(bend * Math.sign(q.at(-1)[0] - x)); c.translate(-x, -y); }
          stroke(c, q, out(t));
          if (t > .72) dot(c, d[6], d[7], d[8] * out((t - .72) / .28));
          c.restore();
        } else if (k === 't') {
          const e = out(t), s = d[6] * e;
          c.save(); c.translate(d[3], d[4]); c.rotate(d[5] + (1 - e) * .9 + bend * 1.4); c.scale(s, s * (.35 + .65 * e)); c.fill(TREFOIL, 'evenodd'); c.restore();
        } else {
          const r = d[5] * out(t);
          c.beginPath(); c.moveTo(d[3], d[4] - r); c.lineTo(d[3] + r, d[4]); c.lineTo(d[3], d[4] + r); c.lineTo(d[3] - r, d[4]); c.fill();
        }
      }
      c.restore();
    }
  }

  /* ── gilding ── */
  const VERT = `#version 300 es
    in vec2 p; out vec2 uv; void main() { uv = p; gl_Position = vec4(p * 2. - 1., 0., 1.); }`;
  const FRAG = `#version 300 es
    precision highp float;
    uniform sampler2D m; uniform vec2 size, lamp; uniform vec3 gold; uniform float dpr, lit, sweep, night, seed;
    in vec2 uv; out vec4 o;
    float hash(vec2 q) { q = fract(q * vec2(123.34, 456.21)); q += dot(q, q + 45.32); return fract(q.x * q.y); }
    float noise(vec2 q) { vec2 i = floor(q), f = fract(q); f = f * f * f * (f * (f * 6. - 15.) + 10.);
      return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y); }
    float fold(vec2 q) { return noise(q / 11.) + .4 * noise(mat2(.6, .8, -.8, .6) * q / 5.3 + 19.); }
    float high(vec2 u) { float l = log2(dpr); return .55 * textureLod(m, u, l).a + .3 * textureLod(m, u, l + 1.).a + .25 * textureLod(m, u, l + 2.).a; }
    void main() {
      vec2 u = vec2(uv.x, 1. - uv.y);
      float a = texture(m, u).a;
      if (a < .004) { o = vec4(0); return; }
      vec2 px = u * size, e = 1. / size;
      vec2 slope = vec2(high(u + vec2(e.x, 0)) - high(u - vec2(e.x, 0)), high(u + vec2(0, e.y)) - high(u - vec2(0, e.y)));
      // Leaf is never quite flat: it lies in soft folds, turned so that no grid shows.
      vec2 q = mat2(.8, .6, -.6, .8) * px + seed;
      float f = fold(q);
      vec2 crease = vec2(fold(q + vec2(1.6, 0)) - f, fold(q + vec2(0, 1.6)) - f);
      vec3 n = normalize(vec3(-slope * 1.9 + crease * .62, 1.));
      float day = dot(n, normalize(vec3(-.45, -.8, .9)));
      vec3 c = gold * (.74 + .36 * day);
      vec3 bright = mix(vec3(1., .93, .68), vec3(1., .95, .8), night);
      // The scroll carries a band of light slowly through each piece.
      float band = (px.x * .8 + px.y * .6 - sweep) / 95. + n.x * .9;
      c += bright * exp(-band * band) * (.10 + .30 * max(0., -n.y + n.x * .5 + .25));
      // The lamp.
      vec3 to = vec3(lamp - px, 62.);
      float near = 1. / (1. + dot(to.xy, to.xy) / 14000.);
      vec3 l = normalize(to), h = normalize(l + vec3(0, 0, 1));
      c += lit * near * (gold * .28 * max(0., dot(n, l)) + bright * .85 * pow(max(0., dot(n, h)), 26.));
      o = vec4(min(c, 1.) * a, a);
    }`;
  let gl = null, U = {}, tint = [.65, .51, .17], night = 0;
  const board = document.createElement('canvas');
  function studio() {
    const g = board.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: 'low-power', failIfMajorPerformanceCaveat: true });
    if (!g) return null;
    const p = g.createProgram();
    for (const [type, src] of [[g.VERTEX_SHADER, VERT], [g.FRAGMENT_SHADER, FRAG]]) {
      const s = g.createShader(type); g.shaderSource(s, src); g.compileShader(s); g.attachShader(p, s);
    }
    g.linkProgram(p);
    if (!g.getProgramParameter(p, g.LINK_STATUS)) return null;
    g.useProgram(p);
    g.bindBuffer(g.ARRAY_BUFFER, g.createBuffer());
    g.bufferData(g.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), g.STATIC_DRAW);
    const at = g.getAttribLocation(p, 'p');
    g.enableVertexAttribArray(at); g.vertexAttribPointer(at, 2, g.FLOAT, false, 0, 0);
    g.pixelStorei(g.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    for (const n of ['size', 'lamp', 'gold', 'dpr', 'lit', 'sweep', 'night', 'seed']) U[n] = g.getUniformLocation(p, n);
    return g;
  }
  try { gl = studio(); } catch { gl = null; }
  const plain = () => { gl = null; pieces.forEach(p => { p.tex = null; p.shape = true; }); wake(); };
  board.addEventListener('webglcontextlost', plain);

  /* ── the pieces ── */
  const sheet = document.createElement('canvas'), pen = sheet.getContext('2d');
  const pieces = [], lamp = { x: innerWidth * .3, y: 120, tx: 0, ty: 0, on: 0, to: 0 };
  const wind = { v: 0, x: 0 }, dusk = { el: document.createElement('div'), on: false, word: null };
  let last = scrollY, raf = 0, before = 0, slow = 0;

  const seen = new IntersectionObserver(list => list.forEach(e => {
    const p = e.target.piece;
    p.near = e.isIntersecting;
    if (p.near) { p.shape = true; if (e.intersectionRatio >= p.wait && p.born === null && !p.reader) p.born = performance.now() + p.delay; }
    wake();
  }), { threshold: [0, .3, .6] });
  const sized = new ResizeObserver(list => list.forEach(e => { e.target.piece.box = null; e.target.piece.shape = true; wake(); }));

  // `draw(c, w, h, age, bend)` sets the shape down in CSS pixels; `end` is its full age.
  function piece(host, cls, end, draw, { secs = 2.4, delay = 0, wait = .3, reader = false, first = false, deep = 1 } = {}) {
    const el = document.createElement('canvas');
    el.className = `gilt ${cls}`; el.setAttribute('aria-hidden', 'true');
    host[first ? 'prepend' : 'append'](el);
    const p = { deep, el, end, draw, secs, delay, wait, reader, c: el.getContext('2d'), age: 0, born: null, near: false, shape: true, box: null, tex: null, seed: pieces.length * 7.3 };
    if (still.matches) p.age = end(p);
    el.piece = p; pieces.push(p); seen.observe(el); sized.observe(el);
    return p;
  }
  const fit = (name, c, w, h, age, bend) => {
    const s = O[name], k = Math.min(w / s.w, h / s.h);
    c.translate((w - s.w * k) / 2, (h - s.h * k) / 2); c.scale(k, k); plant(c, s, age, bend);
  };
  const simple = (host, cls, name, opt) => piece(host, cls, () => O[name].end, (c, w, h, age) => fit(name, c, w, h, age), opt);

  function shade(p, at) {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    if (!p.box) { p.box = [p.el.clientWidth, p.el.clientHeight]; p.shape = true; }
    const [w, h] = p.box, W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (!W || !H || !gl && !p.shape) return;
    if (p.el.width !== W || p.el.height !== H) { p.el.width = W; p.el.height = H; }
    const rich = night ? 1 : p.deep;
    if (p.shape || !gl) {
      sheet.width = W; sheet.height = H;
      pen.scale(dpr, dpr); pen.fillStyle = '#fff';
      p.draw(pen, w, h, p.age, wind.x);
    }
    p.c.clearRect(0, 0, W, H);
    if (!gl) {
      const g = p.c.createLinearGradient(0, 0, W * .2, H), hex = k => `rgb(${tint.map(v => Math.round(255 * clamp(v * k * rich))).join(' ')})`;
      g.addColorStop(0, hex(1.14)); g.addColorStop(.45, hex(1)); g.addColorStop(1, hex(.88));
      p.c.globalCompositeOperation = 'source-over'; p.c.drawImage(sheet, 0, 0);
      p.c.globalCompositeOperation = 'source-in'; p.c.fillStyle = g; p.c.fillRect(0, 0, W, H);
      p.shape = false;
      return;
    }
    if (board.width < W || board.height < H) { board.width = Math.max(W, board.width); board.height = Math.max(H, board.height); }
    if (!p.tex) p.tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, p.tex);
    if (p.shape) {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, sheet);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      p.shape = false;
    }
    // Units in the shader are CSS pixels.
    gl.viewport(0, board.height - H, W, H);
    gl.uniform2f(U.size, w, h); gl.uniform2f(U.lamp, lamp.x - at.left, lamp.y - at.top);
    gl.uniform3f(U.gold, ...tint.map(v => v * rich)); gl.uniform1f(U.dpr, dpr); gl.uniform1f(U.lit, lamp.on); gl.uniform1f(U.night, night); gl.uniform1f(U.seed, p.seed);
    // The band crosses a piece as the piece crosses the window.
    const through = still.matches ? .3 : clamp((innerHeight - at.top) / (innerHeight + h));
    gl.uniform1f(U.sweep, -200 + (w + h + 400) * through);
    gl.clearColor(0, 0, 0, 0); gl.enable(gl.SCISSOR_TEST); gl.scissor(0, board.height - H, W, H); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    p.c.drawImage(board, 0, 0, W, H, 0, 0, W, H);
  }

  /* ── one clock, which stops when nothing moves ── */
  function tick(now) {
    raf = 0;
    const dt = Math.min(50, now - (before || now - 16)); before = now;
    let more = false;
    const y = scrollY, dy = y - last; last = y;
    if (!still.matches) {
      // The leaves lean against the scroll, and spring back.
      wind.v += (clamp(-dy * .0045, -.05, .05) - wind.x * .055 - wind.v * .13) * dt / 16;
      wind.x = clamp(wind.x + wind.v * dt / 16, -.32, .32);
      if (Math.abs(wind.x) + Math.abs(wind.v) > .002) more = true; else wind.x = wind.v = 0;
    }
    const ease = 1 - .86 ** (dt / 16);
    lamp.x += (lamp.tx - lamp.x) * ease; lamp.y += (lamp.ty - lamp.y) * ease; lamp.on += (lamp.to - lamp.on) * ease * .7;
    if (Math.abs(lamp.tx - lamp.x) + Math.abs(lamp.ty - lamp.y) > .4 || Math.abs(lamp.to - lamp.on) > .01) more = true;
    if (dusk.on) { dusk.el.style.setProperty('--x', `${lamp.x}px`); dusk.el.style.setProperty('--y', `${lamp.y}px`); if (!dusk.word.isConnected || outside(dusk.word)) lift(); }
    const began = performance.now();
    for (const p of pieces) {
      if (!p.near) continue;
      const at = p.el.getBoundingClientRect(), end = p.end(p);
      if (still.matches) { if (p.age !== end) { p.age = end; p.shape = true; } }
      else if (p.reader) {
        // It grows as far as has been read, and never shrinks.
        const goal = clamp((innerHeight * .8 - at.top) / (at.height || 1)) * end;
        if (goal > p.age + .3) { p.age = Math.min(goal, p.age + Math.max(1.1, (goal - p.age) * .045) * dt / 16); p.shape = true; more = true; }
      } else if (p.born !== null && p.age < end) {
        const t = clamp((now - p.born) / (p.secs * 1000));
        p.age = end * (p.secs > 1 ? inOut(.12 + t * .88) - inOut(.12) * (1 - t) : out(t)); if (t >= 1) p.age = end;
        p.shape = true; more = true;
      }
      if (p.reader && wind.x) p.shape = true;
      if (p.reader && p.calm !== wind.x) { p.calm = wind.x; p.shape = true; }
      shade(p, at);
    }
    // Where graphics are drawn in software the lamp would make scrolling
    // drag, so a run of slow frames puts it out, and the gold stays plain.
    slow = Math.max(0, slow + (performance.now() - began > 9 ? 1 : -1));
    if (gl && slow > 12) plain();
    if (more) wake(); else before = 0;
  }
  const wake = () => { if (!raf) raf = requestAnimationFrame(tick); };

  /* ── where the vine grows ── */
  const $ = s => document.querySelector(s);
  piece($('.headpiece'), 'fill', () => O[phone.matches ? 'headpiece-narrow' : 'headpiece'].end,
    (c, w, h, age) => fit(phone.matches ? 'headpiece-narrow' : 'headpiece', c, w, h, age), { secs: 3.4, delay: 150 });

  // The initial: its two vines, and the letter itself in thicker leaf, a deeper
  // gold on light papers so that it reads as a letter.
  const cap = $('.cap'), letter = cap.firstElementChild;
  piece(cap, 'fill', () => O.initial.end, (c, w, h, age) => {
    c.save(); c.globalAlpha = .6; c.translate(w * .04, h * .04); fit('initial', c, w * .92, h * .92, age); c.restore();
    const cs = getComputedStyle(letter), a = letter.getBoundingClientRect(), b = cap.getBoundingClientRect();
    c.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`; c.textAlign = 'center';
    const m = c.measureText(letter.textContent), up = m.fontBoundingBoxAscent, down = m.fontBoundingBoxDescent;
    c.fillText(letter.textContent, a.left - b.left + a.width / 2, a.top - b.top + (a.height - up - down) / 2 + up);
  }, { secs: 2.6, delay: 700, first: true, deep: .85 });

  // The stem: as many lengths of it as the text is tall, and the foot.
  const FOOT = 80, lengthsOf = h => { const n = Math.max(1, Math.round((h - FOOT) / O.bar.h)); return [n, (h - FOOT) / n / O.bar.h]; };
  piece($('#text'), 'stem', p => (p.box ? lengthsOf(p.box[1])[0] : 3) * O.bar.h + O.foot.end, (c, w, h, age, bend) => {
    const [n, k] = lengthsOf(h);
    for (let i = 0; i < n; i++) { c.save(); c.translate(0, i * O.bar.h * k); c.scale(1, k); plant(c, O.bar, age - i * O.bar.h, bend); c.restore(); }
    c.translate(0, h - FOOT); plant(c, O.foot, age - n * O.bar.h, bend);
  }, { reader: true, wait: 0 });

  document.querySelectorAll('.sprig').forEach(h => simple(h, 'sprout', 'sprig', { secs: 2.2, wait: .6 }));
  simple($('.soli'), 'tail', 'tailpiece', { secs: 2.6, wait: .6, first: true });

  // The S of the wordmark.
  const brand = $('.brand i'), mark = new Path2D(O.mark.d), [mx, my, mw, mh] = O.mark.box;
  piece(brand, 'fill', () => 1, (c, w, h) => {
    const k = Math.min(w / mw, h / mh);
    c.translate((w - mw * k) / 2, (h - mh * k) / 2); c.scale(k, k); c.translate(-mx, -my); c.fill(mark, 'evenodd');
  }, { secs: .01 });
  brand.classList.add('done');

  // The open tool's leaf: it lets go of one and grows out to the next.
  const tools = $('.tools'), leaf = simple(tools, 'tendril', 'tendril', { secs: .7, wait: 0 });
  function reach() {
    const t = tools.querySelector('.tool[aria-expanded="true"]');
    leaf.el.hidden = !t;
    if (!t) return;
    leaf.el.style.top = `${t.offsetTop + 6}px`; leaf.el.style.left = `${t.offsetLeft + t.offsetWidth - leaf.el.offsetWidth + 1}px`;
  }
  reach();
  sized.observe(tools); tools.piece = { set box(_) { reach(); }, shape: true };
  document.addEventListener('tool', () => { reach(); if (!still.matches) { leaf.age = 0; leaf.born = performance.now(); } wake(); });

  /* ── the lamp ── */
  if (matchMedia('(hover: hover)').matches) addEventListener('pointermove', e => {
    if (e.pointerType !== 'mouse' || still.matches) return;
    if (lamp.on < .02) { lamp.x = e.clientX; lamp.y = e.clientY; }
    lamp.tx = e.clientX; lamp.ty = e.clientY; lamp.to = 1; wake();
  }, { passive: true });
  root.addEventListener('pointerleave', () => { lamp.to = 0; wake(); });
  addEventListener('scroll', wake, { passive: true });
  still.addEventListener('change', wake);
  phone.addEventListener('change', () => { pieces.forEach(p => { p.box = null; if (p.born !== null) p.age = p.end(p); }); wake(); });

  // A new paper brings its own gold; it must be laid before the paper spreads.
  function regild() {
    const v = getComputedStyle(root).getPropertyValue('--gold').trim(), n = parseInt(v.slice(1), 16);
    if (/^#[\da-f]{6}$/i.test(v)) tint = [n >> 16, n >> 8 & 255, n & 255].map(x => x / 255);
    night = tint[0] > .72 ? 1 : 0;
    pieces.forEach(p => { if (!gl) p.shape = true; if (p.near) shade(p, p.el.getBoundingClientRect()); });
  }
  document.addEventListener('paper', regild);
  regild();
  // On paper it is all grown.
  addEventListener('beforeprint', () => pieces.forEach(p => { p.age = p.end(p); p.shape = true; shade(p, p.el.getBoundingClientRect()); }));
  document.fonts.ready.then(() => { pieces.forEach(p => { p.shape = true; }); wake(); });

  /* ── "And the light shineth in darkness" ──
     Choosing either word in verse 5 dims the page to a lamp, which follows the
     hand. Any other choice, a click anywhere, Escape, or reading on brings the
     day back. */
  const DUSK = ['G5457', 'G4653'];
  dusk.el.className = 'dusk'; dusk.el.setAttribute('aria-hidden', 'true');
  document.body.append(dusk.el);
  function outside(w) { const r = w.getBoundingClientRect(); return r.bottom < 0 || r.top > innerHeight; }
  function lift() { dusk.on = false; dusk.el.classList.remove('on'); root.classList.remove('lamplit'); }
  document.addEventListener('word', ({ detail: { word, key, verse } }) => {
    if (verse !== 4 || !DUSK.includes(key) || still.matches) return;
    const r = word.getBoundingClientRect();
    lamp.x = lamp.tx = r.left + r.width / 2; lamp.y = lamp.ty = r.top + r.height / 2; lamp.to = 1;
    dusk.word = word; dusk.on = true; dusk.el.classList.add('on'); root.classList.add('lamplit'); wake();
  });
  addEventListener('keydown', e => { if (e.key === 'Escape') lift(); });
  // First, before the choice itself is heard, so that the word may light it again.
  document.addEventListener('click', lift, true);
  still.addEventListener('change', lift);

  /* ── the light that runs from a word to its Greek ── */
  const page = $('.page'), gloss = $('#gloss'), NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg'), wide = matchMedia('(min-width: 66.01rem)');
  svg.setAttribute('class', 'thread'); svg.setAttribute('aria-hidden', 'true');
  page.append(svg);
  document.addEventListener('word', e => {
    if (still.matches) return;
    const g = gloss.querySelector('.g');
    let wait = 0;
    svg.replaceChildren();
    if (wide.matches) {
      const o = page.getBoundingClientRect(), a = e.detail.word.getClientRects()[0], b = g.getBoundingClientRect(), t = $('#text').getBoundingClientRect();
      const x0 = a.right - o.left, x1 = a.left - o.left, y0 = a.bottom - o.top - 1, xs = t.left - o.left + .5, pad = parseFloat(getComputedStyle(g).paddingBottom), y1 = b.bottom - pad - o.top + 1, xe = b.left + pad - o.left;
      const s = Math.sign(y1 - y0) || 1, r = Math.min(14, Math.abs(y1 - y0) / 2);
      const d = `M${x0} ${y0}H${x1}H${xs + r}Q${xs} ${y0} ${xs} ${y0 + s * r}V${y1 - s * r}Q${xs} ${y1} ${xs - r} ${y1}H${xe}`;
      const far = (x0 - xs) + Math.abs(y1 - y0) + (xs - xe), ms = clamp(far * .62, 320, 760);
      // A spark with a tail: each stroke is thinner, brighter and nearer the head.
      const spark = [];
      for (const [len, width, seen] of [[150, 1.2, .3], [70, 5.5, .1], [46, 3.2, .3], [30, 1.8, 1]]) {
        const p = document.createElementNS(NS, 'path');
        p.setAttribute('d', d); p.style.cssText = `stroke-width:${width};stroke-opacity:${seen};stroke-dasharray:${len} ${far + 400}`;
        svg.append(p); spark.push(p);
        p.animate({ strokeDashoffset: [len, len - far] }, { duration: ms, easing: 'cubic-bezier(.45,.05,.35,1)', fill: 'forwards' });
      }
      wait = ms * .7;
      setTimeout(() => spark.forEach(p => p.animate({ opacity: [1, 0] }, { duration: 180, fill: 'forwards' })), ms - 60);
    }
    g.style.setProperty('--wait', `${wait}ms`);
    gloss.classList.remove('written'); void gloss.offsetWidth; gloss.classList.add('written');
  });
  wake();
})();
