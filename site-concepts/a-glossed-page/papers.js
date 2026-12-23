// The app's own papers, and the alphabets a scribe writes in the margins.
// Both are the live site's (site/site.js), which takes them from
// appearance_page.py, pane.py and scribal_field.py.
(() => {
  'use strict';
  const root = document.documentElement, still = matchMedia('(prefers-reduced-motion: reduce)');
  const system = matchMedia('(prefers-color-scheme: dark)');

  // ── papers ──
  const PAPERS = [
    ['Paper', '#f7f4ee', '#2b2620'], ['White', '#fbfbfb', null], ['Sepia', '#f8f1e3', null], ['Green', '#dce8d0', null],
    ['Slate', '#1e1e1e', '#e8e0d4'], ['Charcoal', '#2a2622', null], ['Black', '#000000', null],
  ];
  const rgbOf = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
  const hexOf = a => '#' + a.map(v => Math.round(v * 255).toString(16).padStart(2, '0')).join('');
  const isDark = h => { const [r, g, b] = rgbOf(h); return 0.299 * r + 0.587 * g + 0.114 * b < 0.5; };
  function rgbToHls(r, g, b) {
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
    if (mx === mn) return [0, l, 0];
    const d = mx - mn, s = l <= 0.5 ? d / (mx + mn) : d / (2 - mx - mn);
    const h = mx === r ? (g - b) / d : mx === g ? 2 + (b - r) / d : 4 + (r - g) / d;
    return [((h / 6) % 1 + 1) % 1, l, s];
  }
  function hlsToRgb(h, l, s) {
    if (s === 0) return [l, l, l];
    const m2 = l <= 0.5 ? l * (1 + s) : l + s - l * s, m1 = 2 * l - m2;
    const v = hue => {
      hue = ((hue % 1) + 1) % 1;
      if (hue < 1 / 6) return m1 + (m2 - m1) * hue * 6;
      if (hue < 0.5) return m2;
      if (hue < 2 / 3) return m1 + (m2 - m1) * (2 / 3 - hue) * 6;
      return m1;
    };
    return [v(h + 1 / 3), v(h), v(h - 1 / 3)];
  }
  function autoInk(paper) {
    if (isDark(paper)) return '#e8e0d4';
    const [h, , s] = rgbToHls(...rgbOf(paper));
    if (s < 0.06) return '#1a1a1a';
    return hexOf(hlsToRgb(h, 0.16, Math.min(s, 0.55)));
  }

  // ── the margins ──
  // The twenty-two Hebrew letters in order, line after line, every fourth
  // line Greek; every eleventh Hebrew letter in Paleo-Hebrew and about one
  // glyph in a hundred in Imperial Aramaic, both drawn as paths. In ORDER, so
  // nothing spells anything. Kept to the margins, fading out before the
  // column, at one perceived weight on whatever paper is chosen.
  const SIZE = 17, LEAD = 44, TRACK = 1.62, GREEK_EVERY = 4, FADE = 110, MIN_BAND = 26;
  const FINALS = [0x05da, 0x05dd, 0x05df, 0x05e3, 0x05e5];
  const ALEF = [], ALPHA = [];
  for (let c = 0x05d0; c <= 0x05ea; c++) if (!FINALS.includes(c)) ALEF.push(String.fromCharCode(c));
  for (let c = 0x03b1; c <= 0x03c9; c++) if (c !== 0x03c2) ALPHA.push(String.fromCharCode(c));
  const lin = c => c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  const lum = ([r, g, b]) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  const lstar = y => y > 0.008856 ? 116 * Math.cbrt(y) - 16 : 903.3 * y;
  // The alpha at which ink over paper sits `weight` L* off the paper: a flat
  // alpha reads heavier on dark papers than on light ones.
  function alphaFor(paper, ink, weight = 3.4, cap = 0.16) {
    const base = lstar(lum(paper));
    let lo = 0, hi = cap;
    for (let i = 0; i < 60; i++) {
      const m = (lo + hi) / 2, mix = paper.map((p, k) => p * (1 - m) + ink[k] * m);
      if (Math.abs(lstar(lum(mix)) - base) < weight) lo = m; else hi = m;
    }
    return lo;
  }
  function seeded(seed) {
    return () => {
      seed = seed + 0x6D2B79F5 | 0;
      let r = Math.imul(seed ^ seed >>> 15, 1 | seed);
      r = r + Math.imul(r ^ r >>> 7, 61 | r) ^ r;
      return ((r ^ r >>> 14) >>> 0) / 4294967296;
    };
  }
  const PALEO = [   // ayin, taw, mem, lamed, aleph, shin, bet, qof
    (c, x, y, s) => { c.arc(x, y, 3.4 * s, 0, 2 * Math.PI); },
    (c, x, y, s) => { c.moveTo(x - 3.2 * s, y - 3.2 * s); c.lineTo(x + 3.2 * s, y + 3.2 * s); c.moveTo(x + 3.2 * s, y - 3.2 * s); c.lineTo(x - 3.2 * s, y + 3.2 * s); },
    (c, x, y, s) => { c.moveTo(x - 4 * s, y - 3 * s); [-2, 0, 2, 4].forEach((dx, i) => c.lineTo(x + dx * s, y + (i % 2 === 0 ? 3 : -3) * s)); },
    (c, x, y, s) => { c.moveTo(x + 1.4 * s, y - 4.4 * s); c.lineTo(x - 0.6 * s, y + 2.2 * s); c.bezierCurveTo(x - 1.2 * s, y + 4.4 * s, x - 3.4 * s, y + 4.6 * s, x - 3.8 * s, y + 2.6 * s); },
    (c, x, y, s) => { c.moveTo(x - 4.2 * s, y - 3.4 * s); c.lineTo(x + s, y - 0.6 * s); c.moveTo(x - 4.2 * s, y + s); c.lineTo(x + s, y - 0.6 * s); c.moveTo(x - 1.4 * s, y - 2 * s); c.lineTo(x + 3 * s, y + 4 * s); },
    (c, x, y, s) => { c.moveTo(x - 3.6 * s, y - 3 * s); c.lineTo(x - 1.8 * s, y + 3 * s); c.lineTo(x, y - 3 * s); c.lineTo(x + 1.8 * s, y + 3 * s); c.lineTo(x + 3.6 * s, y - 3 * s); },
    (c, x, y, s) => { c.moveTo(x + 2.6 * s, y - 3.4 * s); c.lineTo(x - 2 * s, y - 3.4 * s); c.bezierCurveTo(x - 3.6 * s, y - 3.4 * s, x - 3.6 * s, y - 0.2 * s, x - 2 * s, y - 0.2 * s); c.lineTo(x + 1.2 * s, y - 0.2 * s); c.lineTo(x - 3 * s, y + 3.8 * s); },
    (c, x, y, s) => { c.arc(x, y - 1.4 * s, 2.2 * s, 0, 2 * Math.PI); c.moveTo(x, y + 0.8 * s); c.lineTo(x, y + 4.4 * s); },
  ];
  const ARAM = [    // aleph, dalet
    (c, x, y, s) => { c.moveTo(x + 3.2 * s, y - 4 * s); c.bezierCurveTo(x - 1.6 * s, y - 2.4 * s, x - 3.2 * s, y + 0.8 * s, x - 1.6 * s, y + 4 * s); c.moveTo(x + 0.6 * s, y - 3.2 * s); c.lineTo(x + 3.4 * s, y + 4 * s); },
    (c, x, y, s) => { c.moveTo(x - 3 * s, y - 3.2 * s); c.bezierCurveTo(x + 2 * s, y - 3.6 * s, x + 2.6 * s, y - 0.6 * s, x - 0.4 * s, y + 0.6 * s); c.lineTo(x - 1.2 * s, y + 4.2 * s); },
  ];
  const field = document.getElementById('field'), column = document.querySelector('main > .wrap');
  let lettersReady = false;
  let glyphs = [], fieldW = 0, fieldH = 0, inkRGB = [0, 0, 0], goldRGB = [0, 0, 0];
  function layoutField() {
    glyphs = [];
    // On a narrow screen there are no margins, and no canvas is kept for them.
    if (getComputedStyle(field).display === 'none') return;
    const ctx = field.getContext('2d');
    // A pixel budget, as the app's own sheet has: the letters are faint, and a
    // 2x canvas over a large window would hold tens of megabytes for them.
    const w = innerWidth, h = innerHeight;
    const dpr = Math.min(devicePixelRatio || 1, 2, Math.sqrt(12e6 / (w * h)));
    field.width = Math.round(w * dpr); field.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    fieldW = w; fieldH = h; glyphs = [];
    const edge = column.getBoundingClientRect().left;
    const fade = Math.min(FADE, edge * 0.55), band = edge - fade;
    if (!lettersReady || band < MIN_BAND) return;
    const cs = getComputedStyle(root);
    const paper = rgbOf(cs.getPropertyValue('--paper').trim()), ink = rgbOf(cs.getPropertyValue('--ink').trim());
    const gold = rgbOf(cs.getPropertyValue('--gold').trim());
    if (paper.some(isNaN) || ink.some(isNaN)) return;
    inkRGB = ink.map(v => Math.round(v * 255)); goldRGB = gold.some(isNaN) ? inkRGB : gold.map(v => Math.round(v * 255));
    const weightAt = x => {
      const d = Math.min(x, w - x);
      return d <= band ? 1 : d >= band + fade ? 0 : (band + fade - d) / fade;
    };
    // The site sets the letters 20% further off the paper than the app's
    // 3.4 L*, and on light papers, where they faded most, a third more again
    // and 10% on top of that (5.97 L*). Each cap rises with its weight.
    const boost = lum(paper) > 0.5 ? 1.2 * 1.33 * 1.1 : 1.2;
    const alpha = alphaFor(paper, ink, 3.4 * boost, 0.16 * boost), rand = seeded(119), adv = SIZE * TRACK;
    let y = LEAD / 2, row = 0, n = 0;
    while (y < h + LEAD) {
      const greek = row % GREEK_EVERY === GREEK_EVERY - 1, seq = greek ? ALPHA : ALEF;
      // Each line starts a little further along, so the rows never stack.
      let x = -((row * 0.41 * adv) % adv), i = 0;
      while (x < w + adv) {
        n++;
        const wt = weightAt(x);
        if (wt > 0) {
          const a = alpha * wt * (greek ? 0.82 : 1);
          if (n % 97 === 0) glyphs.push({ x, y, row, wt, a: a * 0.92, path: ARAM[Math.floor(rand() * 2)] });
          else if (!greek && n % 11 === 0) glyphs.push({ x, y, row, wt, a: a * 0.8, path: PALEO[i % PALEO.length] });
          else glyphs.push({ x, y, row, wt, a, ch: seq[i % seq.length], greek });
        }
        x += adv; i++;
      }
      y += LEAD; row++;
    }
  }
  const lit = { write: 1, lx: 0, ly: 0, mx: 0, my: 0, lamp: 0, lampTo: 0, glint: null };
  const LAMP = 120;
  function paintField() {
    const ctx = field.getContext('2d'), s = SIZE / 9;
    ctx.clearRect(0, 0, fieldW, fieldH);
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.lineWidth = 0.9;
    const rows = Math.ceil(fieldH / LEAD) + 1;
    let font = '';
    glyphs.forEach((g, gi) => {
      // The scribe: line after line, top to bottom.
      let k = 1;
      if (lit.write < 1) { const t = lit.write * (rows * 0.55 + 6) - g.row * 0.55; k = Math.max(0, Math.min(1, t / 6)); if (!k) return; }
      // The lamp, and the gilt: both draw a letter toward gold.
      let warm = 0;
      if (lit.lamp > 0.005) { const d = Math.hypot(g.x - lit.lx, g.y - lit.ly); if (d < LAMP) warm = lit.lamp * Math.pow(1 - d / LAMP, 2); }
      if (lit.glint && lit.glint.i === gi) warm = Math.max(warm, lit.glint.v);
      const c = warm ? inkRGB.map((v, j) => Math.round(v + (goldRGB[j] - v) * Math.min(1, warm * 1.1))) : inkRGB;
      const rgba = `rgba(${c.join(',')},${Math.min(0.55, g.a * k * (1 + warm * 4))})`;
      if (g.path) { ctx.strokeStyle = rgba; ctx.beginPath(); g.path(ctx, g.x, g.y, s); ctx.stroke(); return; }
      const f = `${SIZE}px ${g.greek ? '"Greek S", "Noto Serif"' : '"Hebrew S", "Noto Serif Hebrew"'}, serif`;
      if (f !== font) { ctx.font = f; font = f; }
      ctx.fillStyle = rgba; ctx.fillText(g.ch, g.x, g.y);
    });
  }
  function drawField() { layoutField(); paintField(); drawStrip(); }

  // Where the margins are too narrow for the field, one line of it runs
  // across the top of the footer.
  const strip = document.getElementById('strip'), colophon = strip;
  let stripWrite = 1, stripT0 = 0, stripRaf = 0;
  function drawStrip() {
    if (!colophon || !lettersReady || !strip.clientWidth) return;
    const w = strip.clientWidth, h = strip.clientHeight, dpr = Math.min(devicePixelRatio || 1, 2);
    strip.width = Math.round(w * dpr); strip.height = Math.round(h * dpr);
    const ctx = strip.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
    const cs = getComputedStyle(root), paper = rgbOf(cs.getPropertyValue('--paper').trim()), ink = rgbOf(cs.getPropertyValue('--ink').trim());
    if (paper.some(isNaN) || ink.some(isNaN)) return;
    const boost = lum(paper) > 0.5 ? 1.2 * 1.33 * 1.1 : 1.2, a = alphaFor(paper, ink, 3.4 * boost, 0.16 * boost);
    const rgb = ink.map(v => Math.round(v * 255)).join(','), adv = SIZE * TRACK, n = Math.floor(w / adv);
    const off = (w - (n - 1) * adv) / 2;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    [[ALEF, `${SIZE}px "Hebrew S", "Noto Serif Hebrew", serif`, h * 0.32, true], [ALPHA, `${SIZE}px "Greek S", "Noto Serif", serif`, h * 0.74, false]].forEach(([seq, font, y, rtl], line) => {
      ctx.font = font;
      for (let i = 0; i < n; i++) {
        const order = i / n, k = Math.max(0, Math.min(1, (stripWrite * 1.35 - order) / 0.35));
        if (!k) continue;
        const x = rtl ? w - off - i * adv : off + i * adv;
        ctx.fillStyle = `rgba(${rgb},${a * k * (line ? 0.82 : 1) * 1.6})`;
        ctx.fillText(seq[i % seq.length], x, y);
      }
    });
  }
  function stripTick(now) {
    stripWrite = Math.min(1, (now - stripT0) / 1800); drawStrip();
    stripRaf = stripWrite < 1 ? requestAnimationFrame(stripTick) : 0;
  }
  if (colophon && 'IntersectionObserver' in window) {
    const io = new IntersectionObserver(es => {
      if (!es.some(e => e.isIntersecting)) return;
      io.disconnect();
      let first = false;
      try { first = !sessionStorage.getItem('scriptura-strip'); sessionStorage.setItem('scriptura-strip', '1'); } catch (e) { /* no storage */ }
      if (first && !still.matches && lettersReady) { stripWrite = 0; stripT0 = performance.now(); stripRaf = requestAnimationFrame(stripTick); }
      else drawStrip();
    }, { threshold: 0.6 });
    io.observe(strip);
  }

  // One loop serves the scribe, the lamp and the gilt, and stops when
  // nothing is moving.
  const moving = () => !still.matches;
  let raf = 0, writeT0 = 0;
  function tick(now) {
    raf = 0;
    if (lit.write < 1) lit.write = Math.min(1, (now - writeT0) / 2200);
    lit.lamp += (lit.lampTo - lit.lamp) * 0.12;
    lit.lx += (lit.mx - lit.lx) * 0.25; lit.ly += (lit.my - lit.ly) * 0.25;
    if (lit.glint) {
      const t = (now - lit.glint.t0) / 2400;
      lit.glint.v = t < 0.3 ? Math.sin(t / 0.3 * Math.PI / 2) * 0.9 : t < 1 ? Math.cos((t - 0.3) / 0.7 * Math.PI / 2) * 0.9 : 0;
      if (t >= 1) lit.glint = null;
    }
    paintField();
    if (lit.write < 1 || Math.abs(lit.lampTo - lit.lamp) > 0.005 || (lit.lamp > 0.005 && Math.hypot(lit.mx - lit.lx, lit.my - lit.ly) > 0.5) || lit.glint) wake();
  }
  const wake = () => { if (!raf) raf = requestAnimationFrame(tick); };
  // The lamp: only a mouse, only in the margins.
  addEventListener('pointermove', e => {
    if (e.pointerType !== 'mouse' || !moving() || !glyphs.length) return;
    const edge = column.getBoundingClientRect().left;
    const inMargin = e.clientX < edge || e.clientX > fieldW - edge;
    if (lit.lamp < 0.01 && inMargin) { lit.lx = e.clientX; lit.ly = e.clientY; }
    lit.mx = e.clientX; lit.my = e.clientY; lit.lampTo = inMargin ? 1 : 0;
    wake();
  }, { passive: true });
  document.addEventListener('pointerleave', () => { lit.lampTo = 0; wake(); });
  // The gilt: one letter in the margins, rarely, faintly. Never while the
  // tab is hidden, never with reduced motion.
  (function glintLater() {
    setTimeout(() => {
      if (moving() && document.visibilityState === 'visible' && glyphs.length && !lit.glint) {
        const pool = glyphs.map((g, i) => [g, i]).filter(([g]) => g.wt > 0.7 && !g.path);
        if (pool.length) { lit.glint = { i: pool[Math.floor(Math.random() * pool.length)][1], t0: performance.now(), v: 0 }; wake(); }
      }
      glintLater();
    }, 6000 + Math.random() * 6000);
  })();
  function firstPaint() {
    lettersReady = true; layoutField();
    let first = false;
    try { first = !sessionStorage.getItem('scriptura-scribe'); sessionStorage.setItem('scriptura-scribe', '1'); } catch (e) { /* no storage */ }
    if (first && moving() && glyphs.length) { lit.write = 0; writeT0 = performance.now() + 250; wake(); }
    else paintField();
    drawStrip();
  }
  let resizing = 0;
  addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(drawField, 120); });
  Promise.all([document.fonts.load(`${SIZE}px "Hebrew S"`, 'אב'), document.fonts.load(`${SIZE}px "Greek S"`, 'αβ')])
    .catch(() => {}).then(firstPaint);

  // ── choosing a paper ──
  let chosen = null;
  try { chosen = (JSON.parse(localStorage.getItem('scriptura-paper')) || {}).name || null; } catch (e) { /* no storage */ }
  // A chosen paper crossfades in, and the phone's bar takes its colour.
  // With room to move, the new paper spreads from the chip like ink.
  let turn = 0;
  function choosePaper(name, chip) {
    if (!document.startViewTransition) { applyPaper(name); return; }
    const ink = chip && !still.matches;
    root.classList.toggle('ink', !!ink);
    const mine = ++turn, t = document.startViewTransition(() => applyPaper(name));
    t.ready.catch(() => { /* another paper was chosen before this one spread */ });
    if (ink) {
      const b = chip.getBoundingClientRect(), x = b.left + b.width / 2, y = b.top + b.height / 2;
      const r = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
      t.ready.then(() => root.animate(
        { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
        { duration: 520, easing: 'cubic-bezier(0.23, 1, 0.32, 1)', pseudoElement: '::view-transition-new(root)' })).catch(() => {});
    }
    t.finished.finally(() => { if (mine === turn) root.classList.remove('ink'); });
  }
  const chips = document.getElementById('papers');
  function applyPaper(name) {
    const p = PAPERS.find(x => x[0] === name);
    ['--paper', '--ink', '--gold', '--blue', '--shade', 'color-scheme'].forEach(k => root.style.removeProperty(k));
    let vars = null;
    if (p) {
      const dark = isDark(p[1]);
      vars = { '--paper': p[1], '--ink': p[2] || autoInk(p[1]), '--gold': dark ? '#d0ac5c' : '#a5822b',
               '--blue': dark ? '#81d0ff' : '#0461be', '--shade': dark ? '0 0 0' : '43 38 32', 'color-scheme': dark ? 'dark' : 'light' };
      for (const k in vars) root.style.setProperty(k, vars[k]);
    }
    chosen = p ? name : null;
    try {
      if (chosen) localStorage.setItem('scriptura-paper', JSON.stringify({ name: chosen, vars }));
      else localStorage.removeItem('scriptura-paper');
    } catch (e) { /* no storage */ }
    chips.querySelectorAll('.chip').forEach(c => c.setAttribute('aria-pressed', c.dataset.p === (chosen || 'Auto')));
    follow();
  }
  // The pictures of the app and the margins follow whatever paper is showing.
  function follow() {
    const dark = isDark(getComputedStyle(root).getPropertyValue('--paper').trim());
    document.querySelectorAll('img[data-app]').forEach(i => {
      const src = `shared/img/app-${i.dataset.app}${dark ? '-dark' : ''}.webp`;
      if (i.dataset.src) i.dataset.src = src; else i.src = src;
    });
    drawField();
    document.dispatchEvent(new Event('paper'));
  }
  for (const [name, bg, ink] of [['Auto'], ...PAPERS]) {
    const b = document.createElement('button'), t = document.createElement('span');
    b.type = 'button'; b.className = 'chip'; b.dataset.p = name;
    t.textContent = name; b.append(t);
    if (bg) { b.style.background = bg; b.style.color = ink || autoInk(bg); } else { b.title = 'Follow the system'; }
    b.addEventListener('click', () => choosePaper(name, b));
    chips.append(b);
  }
  const btn = document.getElementById('paperbtn');
  const show = on => { chips.hidden = !on; btn.setAttribute('aria-expanded', on); };
  btn.addEventListener('click', () => show(chips.hidden));
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !chips.hidden) { show(false); btn.focus(); } });
  document.addEventListener('click', e => { if (!chips.contains(e.target) && !btn.contains(e.target)) show(false); });
  // The header takes its own paper once the page moves beneath it.
  const top = document.querySelector('.top'), under = () => top.classList.toggle('down', scrollY > 6);
  addEventListener('scroll', under, { passive: true });
  under();
  system.addEventListener('change', follow);
  new MutationObserver(follow).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
  applyPaper(chosen);
})();
