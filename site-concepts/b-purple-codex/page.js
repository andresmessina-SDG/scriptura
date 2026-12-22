(() => {
  'use strict';
  const S = window.S, $ = id => document.getElementById(id);
  const el = (tag, props, ...kids) => {
    const n = Object.assign(document.createElement(tag), props);
    n.append(...kids);
    return n;
  };

  /* Tabs: one stop for the Tab key, the arrows between them. */
  function tabs(list, panel, names, show) {
    const all = names.map((n, i) => el('button', { type: 'button', textContent: n, id: `${list.id}-${i}`, onclick: () => pick(i, true) }));
    const pick = (i, asked) => {
      all.forEach((b, k) => { b.setAttribute('aria-selected', k === i); b.tabIndex = k === i ? 0 : -1; });
      panel.setAttribute('aria-labelledby', all[i].id);
      if (list.scrollWidth > list.clientWidth) list.scrollTo({ left: all[i].offsetLeft - 40 });
      show(i, asked);
    };
    all.forEach(b => { b.setAttribute('role', 'tab'); b.setAttribute('aria-controls', panel.id); });
    list.append(...all);
    list.addEventListener('keydown', e => {
      const i = all.indexOf(e.target), n = all.length;
      const to = { ArrowRight: (i + 1) % n, ArrowLeft: (i + n - 1) % n, Home: 0, End: n - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      all[to].focus();
      pick(to, true);
    });
    pick(0, false);
  }

  /* ── John 1:1, taken deeper ── */
  const quote = (v, i, cut = 0) => {
    const q = S.voices[v][i];
    return el('div', {}, el('b', { textContent: q.a }), el('p', { textContent: q.t.slice(cut) }), el('p', { className: 'src', textContent: `${q.s}, ${q.y}` }));
  };
  const ways = [
    ['Read it', 'en', ['In the beginning', 'was the Word'], () => [
      el('p', { className: 'text' }, ...S.left.flatMap((v, i) => [el('sup', { textContent: i + 1 }), v.map(t => t[0]).join('') + ' '])),
      el('p', { className: 'cap', textContent: 'John 1:1–5, King James Version' })]],
    ['In Greek', 'grc', ['Εν αρχη ην', 'ο λογος'], () => {
      const say = el('p', { className: 'cap' }), box = el('div', { className: 'greek' });
      say.setAttribute('aria-live', 'polite');
      const pick = i => {
        const [, t, g, , p] = S.nt[i];
        [...box.children].forEach((b, k) => b.setAttribute('aria-pressed', k === i));
        say.replaceChildren(el('b', { textContent: t }), `, “${g.replace(/[[\],.]/g, '')}”. ${p}.`);
      };
      box.append(...S.nt.map(([s, , g], i) => el('button', { type: 'button', onclick: () => pick(i) }, el('b', { textContent: s, lang: 'grc' }), el('span', { textContent: g }))));
      pick(4);
      return [box, say];
    }],
    ['Across Scripture', 'en', ['In the beginning', 'God created'], () => [
      el('div', { className: 'cols' }, ...S.xrefs[0].map(x => el('p', {}, el('b', { textContent: x.r }), el('br'), x.t)))]],
    ['In the early church', 'en', ['This Word is not', 'a human word'], () => [
      el('div', { className: 'cols' }, quote(0, 2), quote(0, 1), quote(0, 0))]],
    ['In song', 'en', ['Blessed Jesus', 'at Thy Word'], () => [
      el('div', { className: 'tune' }, el('div', { className: 'w', innerHTML: S.hymn.wide }), el('div', { className: 'n', innerHTML: S.hymn.narrow })),
      el('p', { className: 'cap', textContent: 'Tobias Clausnitzer, 1663, translated by Catherine Winkworth, 1858. Tune by Johann Rudolph Ahle, 1664. In the Hymnal this hymn cites John 1:1–5.' })]],
  ];
  const gilt = $('gilt');
  tabs($('ways'), $('panel'), ways.map(w => w[0]), (i, asked) => {
    const [, lang, lines, make] = ways[i];
    gilt.lang = lang;
    gilt.replaceChildren(...lines.flatMap((l, k) => k ? [' ', el('span', { textContent: l })] : [el('span', { textContent: l })]));
    gilt.classList.remove('new');
    if (asked) { void gilt.offsetWidth; gilt.classList.add('new'); }
    $('panel').replaceChildren(...make());
  });

  /* ── the app ── */
  const views = [
    ['Greek and Hebrew', 'greek', 'Read any chapter with its Greek or Hebrew beside it, each word with its meaning and its grammar.', 'Scriptura with John 1 open and the Greek interlinear beside it.'],
    ['Compare Bibles', 'compare', 'Set two translations side by side and the words that differ are marked for you.', 'Psalm 23 in two translations, with the differences marked.'],
    ['Voices of the Church', 'voices', 'Hear what the church has said on the verse, from the fathers onward, each with its date and source.', 'John 1 with quotations from the church’s teachers beside it.'],
    ['Scripture in Art', 'art', 'See the passage as the masters painted it, beside the text they were painting.', 'Matthew 9 beside Caravaggio’s Calling of Saint Matthew.'],
    ['Sermons', 'sermon', 'Write beside the open text, bring in quotations with their sources, then preach from the screen with a clock or a countdown.', 'The sermon editor with a sermon on John 1.'],
    ['Family tree', 'family', 'Trace thirty-seven English Bibles from 1382 to today, and what each was revised from.', 'The family tree of English Bibles.'],
    ['Reading mode', 'night', 'Put everything away but the text. Seven papers, light and dark.', 'Reading mode: the text alone on a dark page.'],
  ];
  tabs($('views'), $('view'), views.map(v => v[0]), i => {
    const [, file, say, alt] = views[i];
    $('view-say').textContent = say;
    Object.assign($('view-img'), { src: `shared/img/app-${file}.webp`, alt });
  });

  /* ── from word for word to thought for thought ── */
  const split = t => t.split(/(\s+|—)/).filter(Boolean), norm = w => w.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
  /* Which of b's words are not in a, by the longest run of words they share. */
  function differs(a, b) {
    const L = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
    for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--)
      L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    const out = b.map(() => true);
    for (let i = 0, j = 0; i < a.length && j < b.length;) {
      if (a[i] === b[j]) { out[j] = false; i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) i++; else j++;
    }
    return out;
  }
  let ref = 0;
  const range = $('cmp'), kjv = S.bibles.find(b => b.k === 'KJV');
  function compare() {
    const b = S.bibles[+range.value], parts = split(b.t[ref]);
    const odd = differs(split(kjv.t[ref]).map(norm).filter(Boolean), parts.map(norm).filter(Boolean));
    const p = $('cmp-text');
    p.textContent = '';
    let k = 0, run = null;
    parts.forEach(t => {
      const marked = norm(t) ? odd[k++] : null;
      if (marked) { if (!run) p.append(run = el('mark')); run.append(t); }
      else if (marked === null && run && odd[k]) run.append(t);
      else { run = null; p.append(t); }
    });
    const name = b.n.replace(' (1769 Blayney text)', '').replace("'", '’');
    range.setAttribute('aria-valuetext', `${name}, ${b.y}`);
    $('cmp-name').replaceChildren(name, el('span', { textContent: b === kjv ? `${b.y}. The other seven are marked against this one.` : `${b.y}. Marked where it departs from the King James.` }));
    $('cmp-refs').querySelectorAll('button').forEach((x, i) => x.setAttribute('aria-pressed', i === ref));
  }
  $('cmp-refs').append(...S.refs.map((r, i) => el('button', { type: 'button', textContent: r, onclick: () => { ref = i; compare(); } })));
  range.addEventListener('input', compare);
  compare();

  /* ── the map of cross-references ── */
  const M = S.map, canvas = $('map'), read = $('map-read'), n = new Intl.NumberFormat('en');
  const raw = atob(M.arcs), arcs = [], start = [];
  for (let i = 0; i < raw.length; i += 5) {
    const u = k => raw.charCodeAt(i + k);
    arcs.push([u(0) | u(1) << 8, u(2) | u(3) << 8, u(4)]);
  }
  const TOTAL = M.chapters.reduce((s, c, i) => (start[i] = s, s + c), 0);
  const bookOf = ch => { let b = 0; while (b < 65 && start[b + 1] <= ch) b++; return b; };
  const ends = arcs.map(([a, b]) => [bookOf(a), bookOf(b)]);
  const weights = [[8, .1, .6], [12, .17, .7], [20, .27, .9], [40, .42, 1.1]];
  const level = w => weights.reduce((k, x, i) => w >= x[0] ? i : k, 0);
  let W = 0, H = 0, base = 0, book = 22;
  const xOf = ch => 8 + (ch + .5) / TOTAL * (W - 16);
  function draw() {
    if (W < 40) return;
    const c = canvas.getContext('2d'), d = Math.min(devicePixelRatio || 1, 2);
    c.setTransform(d, 0, 0, d, 0, 0);
    c.clearRect(0, 0, W, H);
    for (const lit of [false, true]) weights.forEach(([, a, lw], k) => {
      c.beginPath();
      arcs.forEach(([p, q, w], i) => {
        if (level(w) !== k || (ends[i][0] === book || ends[i][1] === book) !== lit) return;
        const x1 = xOf(p), x2 = xOf(q), r = (x2 - x1) / 2;
        c.moveTo(x2, base);
        c.arc((x1 + x2) / 2, base, r, 0, Math.PI, true);
      });
      c.strokeStyle = lit ? '#f6dc9f' : '#b98aa8';
      c.globalAlpha = lit ? Math.min(1, a * 2.2 + .12) : a;
      c.lineWidth = lit ? lw + .3 : lw;
      c.stroke();
    });
    const w = (W - 16) / TOTAL;
    for (let b = 0; b < 66; b++) {
      c.globalAlpha = b === book ? 1 : b % 2 ? .4 : .7;
      c.fillStyle = b === book ? '#f6dc9f' : '#b98aa8';
      c.fillRect(8 + start[b] * w, base + 5, M.chapters[b] * w - 1, b === book ? 14 : 8);
    }
    c.globalAlpha = 1;
  }
  function choose(b) {
    book = b;
    read.replaceChildren(el('b', { textContent: M.names[b] }), `: ${n.format(M.refs[b])} cross-references, with ${M.linked[b]} books`);
    canvas.setAttribute('aria-valuenow', b);
    canvas.setAttribute('aria-valuetext', read.textContent);
    draw();
  }
  function size() {
    const d = Math.min(devicePixelRatio || 1, 2);
    W = canvas.clientWidth;
    H = Math.round((W - 16) / 2 + 30);
    base = H - 26;
    canvas.style.height = H + 'px';
    canvas.width = Math.round(W * d);
    canvas.height = Math.round(H * d);
    draw();
  }
  const at = e => {
    const r = canvas.getBoundingClientRect(), ch = Math.floor((e.clientX - r.left - 8) / (W - 16) * TOTAL);
    const b = bookOf(Math.max(0, Math.min(TOTAL - 1, ch)));
    if (b !== book) choose(b);
  };
  canvas.addEventListener('pointermove', at);
  canvas.addEventListener('pointerdown', at);
  canvas.addEventListener('keydown', e => {
    const to = { ArrowRight: book + 1, ArrowUp: book + 1, ArrowLeft: book - 1, ArrowDown: book - 1, Home: 0, End: 65 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    choose(Math.max(0, Math.min(65, to)));
  });
  new ResizeObserver(() => { if (canvas.clientWidth !== W) size(); }).observe(canvas);
  size();
  choose(22);

  /* ── the shelf: title, author, breadth, height, cloth ── */
  const cloth = ['#4a1a2c', '#1f3350', '#24412f', '#5a3416', '#33203f'];
  $('shelf').append(...[
    ['The Mortification of Sin', 'Owen', 5, 23, 0], ['Of Temptation', 'Owen', 4, 23, 0], ['Indwelling Sin', 'Owen', 5, 23, 0], ['The Death of Death', 'Owen', 8, 25, 0],
    ['The Pilgrim’s Progress', 'Bunyan', 7, 24, 2], ['Grace Abounding', 'Bunyan', 4, 22, 2],
    ['Precious Remedies Against Satan’s Devices', 'Brooks', 7, 27, 1], ['The Secret Key of Heaven', 'Brooks', 5, 24, 1],
    ['A Divine Cordial', 'Watson', 4, 21, 3], ['The Glorious Feast of the Gospel', 'Sibbes', 5, 25, 4],
    ['The Crook in the Lot', 'Boston', 4, 22, 2], ['Christian Economy', 'Perkins', 4, 23, 3], ['Domestical Duties', 'Gouge', 9, 26, 1],
    ['Sinners in the Hands of an Angry God', 'Edwards', 4, 25, 0], ['All of Grace', 'Spurgeon', 4, 21, 4], ['The Anatomy of Simon Magus', 'Anonymous', 4, 23, 3],
  ].map(([t, a, w, h, c]) => {
    const li = el('li', {}, el('b', { textContent: t }), ' ', el('span', { textContent: a }));
    li.style.cssText = `--w:${w};--h:${h}rem;--c:${cloth[c]}`;
    return li;
  }));

  $('copy').addEventListener('click', async e => {
    const b = e.currentTarget;
    try {
      await navigator.clipboard.writeText($('cmd').textContent.trim());
      b.textContent = 'Copied';
    } catch {
      getSelection().selectAllChildren($('cmd'));
      b.textContent = 'Selected, ready to copy';
    }
    setTimeout(() => { b.textContent = 'Copy the command'; }, 2500);
  });
})();
