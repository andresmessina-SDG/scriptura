(() => {
  'use strict';
  const S = window.S, $ = id => document.getElementById(id);
  const el = (tag, props, ...kids) => {
    const n = Object.assign(document.createElement(tag), props);
    n.append(...kids);
    return n;
  };

  /* One tab stop for a set of things to choose; the arrows go between them. */
  function rove(box, sel) {
    const all = () => [...box.querySelectorAll(sel)];
    box.addEventListener('keydown', e => {
      const list = all(), i = list.indexOf(e.target);
      if (i < 0) return;
      const back = box.dir === 'rtl' ? 'ArrowRight' : 'ArrowLeft', on = box.dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight';
      const to = { [on]: i + 1, ArrowDown: i + 1, [back]: i - 1, ArrowUp: i - 1, Home: 0, End: list.length - 1 }[e.key];
      if (to !== undefined) {
        e.preventDefault();
        const next = list[Math.max(0, Math.min(list.length - 1, to))];
        list.forEach(x => { x.tabIndex = -1; });
        next.tabIndex = 0;
        next.focus();
      } else if (e.target.tagName !== 'BUTTON' && (e.key === 'Enter' || e.key === ' ')) {
        e.preventDefault();
        e.target.click();
      }
    });
    all().forEach((x, i) => { x.tabIndex = i ? -1 : 0; });
    box.addEventListener('click', e => {
      const hit = e.target.closest(sel);
      if (hit) all().forEach(x => { x.tabIndex = x === hit ? 0 : -1; });
    });
  }

  /* ── the glossed page ── */
  const text = $('text'), gloss = $('gloss'), voices = $('voices'), refs = $('refs');
  const narrow = matchMedia('(max-width: 66rem)');
  let verse = -1, word = null;

  text.textContent = '';
  S.left.forEach((tokens, v) => {
    const p = el('p', { className: 'verse' });
    const n = el('span', { className: 'n', textContent: v + 1 });
    n.setAttribute('role', 'button');
    n.setAttribute('aria-label', `Verse ${v + 1}, show its margins`);
    n.addEventListener('click', () => setVerse(v));
    if (v) p.append(n);
    tokens.forEach(([t, key], i) => {
      if (!key || !S.lex[key]) { p.append(t); return; }
      const w = el('span', { className: 'w' });
      if (!v && !i) {
        w.append(el('span', { className: 'cap' }, el('span', { textContent: t[0] })), t.slice(1));
        w.setAttribute('aria-label', t);
      } else w.textContent = t;
      w.setAttribute('role', 'button');
      w.addEventListener('click', () => {
        setWord(w, key, v);
        document.dispatchEvent(new CustomEvent('word', { detail: { word: w, key, verse: v } }));
      });
      w.dataset.key = key;
      p.append(w);
    });
    text.append(p);
  });
  rove(text, '.w, .n');

  function setWord(w, key, v) {
    if (word) { word.classList.remove('on'); word.removeAttribute('aria-current'); }
    word = w;
    w.classList.add('on');
    w.setAttribute('aria-current', 'true');
    const e = S.lex[key];
    gloss.replaceChildren(
      el('p', { className: 'g', lang: 'grc', textContent: e.g }),
      el('p', { className: 't', textContent: e.t }),
      el('p', { className: 'd', textContent: e.d }),
      el('h3', { textContent: 'In the King James' }),
      el('p', { className: 'd', textContent: e.u }),
      el('h3', { textContent: `Strong’s ${key.replace('G', 'Greek ')}` }));
    if (v !== verse) setVerse(v);
    place();
  }
  /* In a narrow window the Greek opens beneath the verse it belongs to. */
  function place() {
    if (narrow.matches) word.closest('.verse').after(gloss);
    else if (gloss.parentNode === text) text.before(gloss);
  }
  narrow.addEventListener('change', place);

  function setVerse(v) {
    verse = v;
    text.querySelectorAll('.verse').forEach((p, i) => p.classList.toggle('on', i === v));
    showVoice([2, 3, 2, 3, 1][v]);
    const list = S.xrefs[v];
    refs.replaceChildren(el('h3', { textContent: `Verse ${v + 1} in the rest of Scripture` }));
    if (list.length) refs.append(el('ul', {}, ...list.map(x => el('li', {}, el('b', { textContent: x.r }), ' ' + x.t))));
    else refs.append(el('p', { textContent: 'The list has none for this verse.' }));
  }
  function showVoice(i) {
    const all = S.voices[verse], q = all[i];
    voices.replaceChildren(
      el('h3', { textContent: `The church on verse ${verse + 1}` }),
      el('blockquote', { textContent: q.t }),
      el('p', { className: 'by' }, el('b', { textContent: q.a }), el('span', { textContent: q.s })),
      el('div', { className: 'others' }, ...all.map((o, k) => k === i ? '' : el('button', { type: 'button', onclick: () => {
        showVoice(k);
        voices.querySelector('.others button').focus({ preventScroll: true });
      } }, o.a, el('span', { textContent: o.y })))));
  }
  const first = [...text.querySelectorAll('.w')].find(w => w.dataset.key === 'G3056');
  setWord(first, 'G3056', 0);

  /* ── the translations ── */
  const bibles = ['YLT', 'KJV', 'BSB', 'BBE'].map(k => S.bibles.find(b => b.k === k));
  let ref = 0, base = 1;
  const norm = w => w.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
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
  const split = t => t.split(/(\s+|—)/).filter(Boolean);
  function hexapla() {
    const from = split(bibles[base].t[ref]).map(norm).filter(Boolean);
    let n = 0;
    $('hexapla').replaceChildren(...bibles.map((b, i) => {
      const parts = split(b.t[ref]), real = parts.filter(norm), odd = differs(from, real.map(norm));
      const p = el('p');
      let k = 0, run = null;
      parts.forEach(t => {
        const marked = norm(t) ? odd[k++] : null;
        if (marked) { if (!run) { p.append(run = el('mark')); run.style.setProperty('--i', n++); } run.append(t); }
        else if (marked === null && run && odd[k]) run.append(t);
        else { run = null; p.append(t); }
      });
      const name = el('button', { type: 'button', onclick: () => { base = i; hexapla(); $('hexapla').children[i].firstChild.focus({ preventScroll: true }); } },
        el('b', { textContent: b.n.replace(' (1769 Blayney text)', '').replace("'", '’') }), ' ', el('span', { textContent: i === base ? `${b.y}, the measure` : b.y }));
      name.setAttribute('aria-pressed', i === base);
      return el('div', { className: 'row' + (i === base ? ' base' : '') }, name, p);
    }));
    $('hx-refs').querySelectorAll('button').forEach((b, i) => b.setAttribute('aria-pressed', i === ref));
  }
  $('hx-refs').append(...S.refs.map((r, i) => el('button', { type: 'button', textContent: r, onclick: () => { ref = i; hexapla(); } })));
  hexapla();

  /* ── the originals ── */
  for (const [id, lang, start] of [['ot', 'hbo', 2], ['nt', 'grc', 4]]) {
    const box = $(id), say = $(id + '-p');
    const pick = i => {
      const [, said, gloss, n, p] = S[id][i];
      const t = said.toLowerCase().replace(/\./g, '').replace(/'/g, '’'), g = gloss.replace(/[[\],.]/g, '');
      box.querySelectorAll('button').forEach((b, k) => b.setAttribute('aria-pressed', k === i));
      say.replaceChildren(el('i', { textContent: t }), `, “${g}”. ${p}.`);
      if (n === 'H853') say.replaceChildren(el('i', { textContent: t }), '. Marks the object of the verb, and is not translated.');
    };
    box.append(...S[id].map(([s, , g], i) => el('button', { type: 'button', onclick: () => pick(i) },
      el('b', { textContent: s, lang }), el('span', { textContent: g.replace(/ ?\[object\]/, '') || '–' }))));
    rove(box, 'button');
    pick(start);
  }

  /* ── the tools: a margin index on a wide page, a fold-out list on a phone ── */
  const phone = matchMedia('(max-width: 48rem)'), tools = [...document.querySelectorAll('.tool')];
  const open = t => {
    tools.forEach(x => {
      const panel = $(x.getAttribute('aria-controls'));
      x.setAttribute('aria-expanded', x === t);
      panel.hidden = x !== t;
      // Its pictures are fetched when it is first opened.
      if (x === t) panel.querySelectorAll('img[data-src]').forEach(i => { i.src = i.dataset.src; delete i.dataset.src; });
    });
    document.dispatchEvent(new Event('tool'));
  };
  tools.forEach(t => t.addEventListener('click', () => {
    const was = t.getBoundingClientRect().top;
    // On a phone a tool folds away again; a wide page always shows one.
    open(phone.matches && t.getAttribute('aria-expanded') === 'true' ? null : t);
    scrollBy({ top: t.getBoundingClientRect().top - was, behavior: 'instant' });
  }));
  open(tools[0]);
  phone.addEventListener('change', () => { if (!tools.some(t => t.getAttribute('aria-expanded') === 'true')) open(tools[0]); });

  /* On a phone the church and the cross-references share one margin. */
  const page = document.querySelector('.page'), margins = [...document.querySelectorAll('.margins button')];
  margins.forEach(b => b.addEventListener('click', () => {
    margins.forEach(x => x.setAttribute('aria-pressed', x === b));
    page.dataset.margin = b.dataset.m;
  }));
  page.dataset.margin = 'voices';

  /* ── the hymn, and the command ── */
  document.querySelectorAll('[data-hymn]').forEach(d => { d.innerHTML = S.hymn[d.dataset.hymn]; });
  const copies = (id, from, text) => {
    const b = $(id), says = b.textContent;
    b.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(text);
        b.textContent = 'Copied';
      } catch {
        getSelection().selectAllChildren($(from));
        b.textContent = 'Selected, ready to copy';
      }
      setTimeout(() => { b.textContent = says; }, 2500);
    });
  };
  copies('copy', 'cmd', $('cmd').textContent.trim());
  copies('copysite', 'site', `https://${$('site').textContent}/`);
})();
