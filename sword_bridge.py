import functools
import html as html_mod
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import threading
import time
import unicodedata
import zipfile
from collections import OrderedDict
from typing import Any
import Sword

import search_query
import transfer

_sword_log = logging.getLogger('scriptura.sword')
_search_log = logging.getLogger('scriptura.search')

# InstallMgr shadow dirs are named with a 14-digit timestamp (e.g.
# 20081216195754); both the newest-dir lookup and the prune below match on it.
_TS_DIR_RE = re.compile(r'^\d{14}$')

_mgr = None
# RLock allows reentry: callers like load_chapter hold _lock and then call mgr().
_lock = threading.RLock()

_warm_thread = None


def start_warm():
    """Retained as a no-op for caller compatibility.

    Earlier builds spawned a thread running `Sword.VerseKey().setText(...)`
    expecting C++ init to overlap `_build_ui`. Measured empirically on
    python3-sword (SWIG): both `SWMgr()` and the first `VerseKey` hold the
    Python GIL for ~95-105 ms uninterrupted, so a background warm-up thread
    actually stalled the main thread before `_build_ui` and then `SWMgr()`
    paid an extra ~13 ms afterward. Letting the first real `SWMgr()` call
    initialize directly is faster and avoids lock contention."""
    return


def wait_warm():
    if _warm_thread is not None:
        _warm_thread.join()


# Chapter render cache. OrderedDict + cap = LRU eviction so a long reading
# session that touches the whole canon doesn't grow memory unboundedly.
# 200 chapters × ~50 KB ≈ 10 MB worst case; comfortably above any normal
# session's working set.
_CHAPTER_CACHE_CAP = 200
_cache: OrderedDict[tuple, Any] = OrderedDict()
# Footnotes for the same chapters: {verse: [(marker_index, type, body)]}.
# Filled by the same render pass and evicted in lockstep with _cache
# (every insert goes through _cache_chapter, which writes both).
_notes_cache: OrderedDict[tuple, Any] = OrderedDict()
# Section headings for the same chapters: {verse: [heading_html, ...]}.
# SWORD moves preverse titles out of the rendered text into entry
# attributes (see _collect_preverse), so they ride the same render pass
# and evict in lockstep, exactly like the footnotes above.
_headings_cache: OrderedDict[tuple, Any] = OrderedDict()
# Psalm superscriptions and acrostic letters for the same chapters:
# {verse: [title_osis, ...]}. The same preverse blobs as the headings, kept
# apart because they are Scripture, not editorial divisions.
_titles_cache: OrderedDict[tuple, Any] = OrderedDict()
# Strong's lookup cache — same shape, smaller cap. A typical chapter
# references 30–50 unique Strong's numbers; 500 covers many chapters of
# recent activity before evicting.
_STRONGS_CACHE_CAP = 500
_strongs_cache: OrderedDict[str, Any] = OrderedDict()


def _touch_chapter_cache(key):
    """Move `key` to MRU across all four chapter caches in lockstep.
    Caller holds _lock."""
    for store in (_cache, _notes_cache, _headings_cache, _titles_cache):
        if key in store:
            store.move_to_end(key)


def _cache_chapter(key, value, notes, headings, titles):
    """Insert a chapter render + its footnotes, section headings and psalm
    titles with LRU eviction (the caches stay in lockstep). Caller holds
    _lock."""
    _cache[key] = value
    _cache.move_to_end(key)
    _notes_cache[key] = notes
    _notes_cache.move_to_end(key)
    _headings_cache[key] = headings
    _headings_cache.move_to_end(key)
    _titles_cache[key] = titles
    _titles_cache.move_to_end(key)
    while len(_cache) > _CHAPTER_CACHE_CAP:
        evicted_key, _ = _cache.popitem(last=False)
        _notes_cache.pop(evicted_key, None)
        _headings_cache.pop(evicted_key, None)
        _titles_cache.pop(evicted_key, None)


def _cache_strong(strong_num, value):
    """Insert a Strong's lookup with LRU eviction. Caller holds _lock."""
    _strongs_cache[strong_num] = value
    _strongs_cache.move_to_end(strong_num)
    if len(_strongs_cache) > _STRONGS_CACHE_CAP:
        _strongs_cache.popitem(last=False)

_indexing_threads: dict[str, threading.Thread] = {} # To keep track of indexing processes per module
# Separate lock for registering/starting indexers — never held during join().
# Keeping it distinct from _lock avoids deadlocks (indexer threads acquire _lock
# inside load_chapter; if we held _lock here, the indexer couldn't make progress).
_indexing_lock = threading.Lock()

FTS_INDEX_DIR = os.path.expanduser('~/.sword/fts5_indexes')
MAX_SEARCH_RESULTS = 5000  # cap result count so a common word can't flood the UI
# Bump when the index schema/tokenizer changes so stale indexes rebuild.
# v2: chapters of versification-mapped modules (Vulg/Synodal psalters…)
# are stored under app-space (KJV) numbers, matching how navigation
# addresses them since the cross-versification mapping landed.
# v3: VERSES of mapped chapters are reverse-mapped to app-space too, so
# every stored reference speaks the one navigation space (a hit's verse
# number previously targeted one verse off on mapped modules); merged
# chapters (KJV Ps 9+10 = Vulg 9) dedupe instead of double-indexing.
# v4: split chapters index their tail (KJV Ps 116:10-19 and 147:12-20 were in
# no index). Only a mapped module's text changed, so a v3 index of any other
# module stays valid and no one else pays for a rebuild.
# v5: the deuterocanon a module carries is indexed too (Tobit was readable
# and never found). Again only the modules that carry it rebuild.
_FTS_INDEX_VERSION = 5


def _get_index_path(module_name):
    # One SQLite/FTS5 file per module. Module names are filename-safe in
    # practice (KJVA, StrongsGreek…); guard against a stray separator anyway.
    safe = module_name.replace(os.sep, '_').replace('/', '_')
    return os.path.join(FTS_INDEX_DIR, safe + '.db')


def _index_is_valid(idx_path, module_name):
    """True if a built, current-version FTS5 index exists at idx_path."""
    if not os.path.exists(idx_path):
        return False
    try:
        conn = sqlite3.connect(idx_path)
        try:
            ver = conn.execute('PRAGMA user_version').fetchone()[0]
            conn.execute('SELECT 1 FROM verses LIMIT 1')  # table present?
        finally:
            conn.close()
    except Exception:
        return False
    # An older index stays valid wherever what the newer ones index is the
    # same: v4 changed only mapped psalters, v5 only the appendix books.
    if ver == _FTS_INDEX_VERSION:
        return True
    if ver not in (3, 4) or module_books(module_name):
        return False
    return ver == 4 or _module_v11n(module_name) is None

_STRIP_TAG_RE = re.compile(r'<[^>]+>')


def _build_module_index(module_name, on_progress=None):
    """Build a fresh FTS5 index for module_name into a per-module SQLite file.

    `on_progress(book_idx, total_books, book_name)` is invoked on the
    indexing thread once per book; the receiver should marshal to the
    main loop itself (via GLib.idle_add). Indexing a full Bible against
    SWORD typically takes 5-15s (dominated by SWORD's per-verse render);
    per-book ticks give the UI something concrete to display.

    Built into a sibling .tmp and atomically renamed, so a killed build
    leaves the previous index (or nothing) rather than a half-built file."""
    idx_path = _get_index_path(module_name)
    tmp_path = idx_path + '.tmp'

    conn = None
    try:
        os.makedirs(FTS_INDEX_DIR, exist_ok=True)
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        conn = sqlite3.connect(tmp_path)
        # Metadata columns UNINDEXED (stored, not searched); content indexed.
        # unicode61 gives word-boundary, case/diacritic-folded matching, shared
        # with the eBible backend via the search_query grammar.
        conn.execute("CREATE VIRTUAL TABLE verses USING fts5("
                     "book UNINDEXED, chapter UNINDEXED, verse UNINDEXED, "
                     "content, tokenize='unicode61')")
        conn.execute(f'PRAGMA user_version = {_FTS_INDEX_VERSION}')
        books = [*_ALL_BOOKS, *module_books(module_name)]
        total_books = len(books)
        v11n = _module_v11n(module_name)
        all_books_set = set(_ALL_BOOKS)
        use_fast = load_chapter is _DEFAULT_LOAD_CHAPTER
        for i, book in enumerate(books, start=1):
            if on_progress:
                try:
                    on_progress(i, total_books, book)
                except Exception:
                    pass
            # App-space iteration bounds: for versification-mapped books
            # chapter_count returns the KJV count and load_chapter
            # translates each chapter, so index rows carry the same
            # app-space numbers navigation uses. Unmapped books keep the
            # module's own count (a KJV-keyed count would under- or
            # over-iterate RusSynodal/Wycliffe). Verse numbers from a
            # mapped chapter are the module's own — reverse-map them so
            # the stored triple is app-space through and through; merged
            # chapters render twice, so identical reversed refs dedupe.
            book_rows = []
            seen_refs = set()
            n_chapters = (chapter_count(book, module_name)
                          if book in all_books_set
                          else chapter_count_in(module_name, book))
            for ch in range(1, n_chapters + 1):
                mapped = mapped_chapter(module_name, book, ch)
                verses = (_load_chapter_for_index(module_name, book, ch)
                          if use_fast else load_chapter(module_name, book, ch))
                for v_num, html in verses:
                    plain_text = _STRIP_TAG_RE.sub('', str(html))
                    ref = (book, ch, v_num)
                    line = (_line_ref(module_name, book, ch, v_num)
                            if mapped and v11n else None)
                    if line is not None:
                        rev = _map_ref_reverse(v11n, *line)
                        if rev is not None:
                            ref = rev
                    if mapped:
                        if ref in seen_refs:
                            continue
                        seen_refs.add(ref)
                    book_rows.append((*ref, plain_text))
            # Insert in canonical order so rowid order == verse order, which is
            # the result ordering the UI relies on (no relevance re-sort).
            if book_rows:
                conn.executemany(
                    'INSERT INTO verses(book, chapter, verse, content) '
                    'VALUES (?, ?, ?, ?)', book_rows)
        conn.commit()
        conn.close()
        conn = None
        os.replace(tmp_path, idx_path)
        return True
    except Exception:
        _search_log.exception('index build failed for %r', module_name)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False



class _NullSWMgr:
    """Stand-in when Sword.SWMgr() fails — keeps the app usable so module
    manager and settings still work; all module lookups return empty."""
    def getModule(self, *_args, **_kwargs):
        return None
    def getModules(self):
        return {}


_null_mgr = _NullSWMgr()


def mgr():
    global _mgr
    # Always acquire the lock — _reset() can null _mgr concurrently.
    # RLock allows callers already holding _lock to reenter safely.
    with _lock:
        if _mgr is None:
            try:
                _mgr = Sword.SWMgr()
            except Exception:
                # Bad/missing ~/.sword or malformed conf — don't crash the app.
                # Return a no-op stub so all `mgr().getModule(name)` callers
                # get None (which they already handle). Don't cache the stub —
                # we want to retry on next call after the user fixes their setup.
                _sword_log.exception('SWMgr init failed')
                return _null_mgr
            # Footnote bodies are moved into entry attributes at render
            # time by SWORD's footnote filters (read back by
            # chapter_footnotes); inline all that remains is an empty
            # <note swordFootnote="N"/> anchor, which the pane either
            # turns into a marker or strips. Without this option the
            # filters drop the notes entirely.
            _mgr.setGlobalOption('Footnotes', 'On')
            # Section headings ride the same mechanism: without this the
            # heading filters drop preverse titles instead of moving them
            # into the entry attributes _collect_preverse reads back.
            _mgr.setGlobalOption('Headings', 'On')
        return _mgr


def _reset():
    global _mgr, _meta_mgr
    with _lock:
        _mgr = None
        _meta_mgr = None
        _module_names_cache.clear()
        _module_type_cache.clear()
        _module_devot_cache.clear()
        _module_has_dc.clear()
        _cache.clear()
        _notes_cache.clear()
        _headings_cache.clear()
        _titles_cache.clear()
        _marks_sections.clear()
        _strongs_cache.clear()
        _book_maps.clear()
        _line_maps.clear()
        _module_dc.clear()
        _GENBOOK_TOC_CACHE.clear()
    with _indexing_lock:
        # Resetting module caches must not forget builders still using their
        # temporary databases, or a new search could start a second writer.
        for name, thread in list(_indexing_threads.items()):
            if not thread.is_alive():
                _indexing_threads.pop(name, None)


# Per-SWMgr metadata caches — keyed by object identity of the current mgr()
# so tests that monkeypatch `mgr` automatically see fresh answers, while normal
# runtime calls avoid crossing SWIG 160+ times across startup scans.
_meta_mgr: Any = None
_module_names_cache: list[str] = []
_module_type_cache: dict[str, str | None] = {}
_module_devot_cache: dict[str, bool] = {}
_module_has_dc: dict[str, bool] = {}


def _sync_meta_mgr():
    """Return current mgr() and clear metadata caches if mgr() changed.
    Caller holds _lock."""
    global _meta_mgr
    m = mgr()
    if m is not _meta_mgr:
        _meta_mgr = m
        _module_names_cache.clear()
        _module_type_cache.clear()
        _module_devot_cache.clear()
        _module_has_dc.clear()
    return m


def module_names():
    with _lock:
        m = _sync_meta_mgr()
        if not _module_names_cache:
            _module_names_cache.extend(sorted(str(k) for k in m.getModules().keys()))
        return list(_module_names_cache)


def has_any_module():
    """Cheap check: does the user appear to have any SWORD module
    installed? Reads the standard `mods.d/*.conf` locations directly —
    the per-user dir and the system-wide one (distro packages, or
    installmgr run as root, install to /usr/share/sword; SWMgr reads
    both). Used by the welcome-vs-main startup decision so we don't pay
    the first `SWMgr()` cost just to discover whether to show the
    welcome window. The first real SWORD call (a chapter render in
    `BiblePane`) does the authoritative SWMgr() init."""
    for mods_dir in (os.path.expanduser('~/.sword/mods.d'),
                     '/usr/share/sword/mods.d'):
        try:
            for name in os.listdir(mods_dir):
                if name.endswith('.conf'):
                    return True
        except OSError:
            continue
    return False


def module_language(module_name):
    """Return the 2/3-letter language code for a module ('en', 'grc',
    'heb', …) or '' if the module/config can't be read."""
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            if mod is None:
                return ''
            return str(mod.getConfigEntry('Lang') or '').strip().lower()
        except Exception:
            return ''


def module_data_path(module_name):
    """The folder an installed module's data files sit in, or ''.

    Locked, because the dictionary peek asks from its worker thread."""
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            if mod is None:
                return ''
            return str(mod.getConfigEntry('AbsoluteDataPath') or '')
        except Exception:
            return ''


def _conf_text(value):
    """A .conf value as clean text. A conf with no `Encoding=UTF-8` is
    Latin-1, and its high bytes reach Python as lone surrogates ('\\udca9'
    for ©), which GTK refuses outright: the ESV's About text made its info
    page raise instead of opening. Recover the bytes and read them as UTF-8
    when they are, Latin-1 when they are not."""
    text = str(value or '')
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        raw = text.encode('utf-8', 'surrogateescape')
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text = raw.decode('latin-1')
    return _conf_plain(text)


# The conf format's RTF subset, as CrossWire's catalogue uses it. \par is a
# paragraph even when a word follows with no space ('\parhttp://'); \pard
# resets formatting only where no letter follows ('\pardat.' is \par + 'dat.').
_CONF_PAR = re.compile(r'\\+par(?:d(?![A-Za-z]))? ?|\\n')
_CONF_CODE = re.compile(r'\\(?:qc|ql|qr) ?')
_CONF_BREAK = re.compile(r'<(?:br|/?p)\b[^<>@]*>', re.I)
_CONF_TAG = re.compile(r'</?(?:a|b|i|u|em|strong|span|font)\b[^<>@]*>', re.I)
_CONF_ESC_QUOTE = re.compile(r"\\(?=['\"])")
_CONF_TRAIL_BS = re.compile(r'\\(?:\s+|$)')
_CONF_NL_SPACE = re.compile(r'[ \t]*\n[ \t]*')
_CONF_MULTI_NL = re.compile(r'\n{3,}')
_CONF_MULTI_SPACE = re.compile(r'[ \t]{2,}')


def _conf_plain(text):
    """Conf formatting codes as plain text: paragraphs become newlines."""
    if '\\' not in text and '<' not in text:
        return text
    text = _CONF_PAR.sub('\n', text)
    text = _CONF_CODE.sub('', text)
    text = _CONF_ESC_QUOTE.sub('', text)
    text = _CONF_TRAIL_BS.sub(' ', text)
    text = _CONF_TAG.sub('', _CONF_BREAK.sub('\n', text))
    text = _CONF_NL_SPACE.sub('\n', text)
    text = _CONF_MULTI_NL.sub('\n\n', text)
    return _CONF_MULTI_SPACE.sub(' ', text).strip()


def module_info(module_name):
    """Return a dict of human-readable metadata for the Module Info popover.
    Missing fields come back as ''."""
    info = {'name': module_name, 'description': '', 'version': '',
            'copyright': '', 'license': '', 'about': '', 'language': '',
            'type': '', 'textsource': '', 'collection': ''}
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            if mod is None:
                return info
            info['description'] = _conf_text(mod.getConfigEntry('Description'))
            info['version']     = _conf_text(mod.getConfigEntry('Version'))
            info['copyright']   = _conf_text(mod.getConfigEntry('Copyright'))
            info['license']     = _conf_text(mod.getConfigEntry('DistributionLicense')
                                             or mod.getConfigEntry('License'))
            info['about']       = _conf_text(mod.getConfigEntry('About'))
            info['textsource']  = _conf_text(mod.getConfigEntry('TextSource'))
            info['collection']  = _conf_text(mod.getConfigEntry('Collection'))
            info['language']    = str(mod.getConfigEntry('Lang') or '').strip().lower()
            info['type']        = str(mod.getType() or '')
        except Exception:
            pass
    return info


def _verse_key(module_name=None):
    """A VerseKey, switched to module_name's versification when given.
    The default (KJV) key is right for window-level navigation, which is
    pinned to the 66-book Protestant canon; per-module work (indexing)
    must use the module's own system or chapter/verse maxima drift on
    modules like RusSynodal (Synodal) or Wycliffe (Vulg)."""
    vk = Sword.VerseKey()
    if module_name:
        with _lock:
            try:
                mod = mgr().getModule(module_name)
                v11n = mod.getConfigEntry('Versification') if mod else None
                # A name the manager does not hold is an eBible module (or a
                # typo). eBible carries no config entry to read; its
                # versification is inferred, and _module_v11n is where that
                # lives for both backends. Without this the verse grid for a
                # Synodal psalm was counted against the KJV — 31 buttons for a
                # chapter holding six verses. Asked only when `mod` is None, so
                # the SWORD path pays nothing.
                if mod is None:
                    v11n = _module_v11n(module_name)
                if v11n:
                    vk.setVersificationSystem(v11n)
            except Exception:
                pass  # unknown system → fall back to default
    return vk


def chapter_count(book, module_name=None):
    try:
        # A mapped book is addressed in app-space chapters everywhere
        # (load_chapter translates), so the app-space count governs.
        if module_name and _chapter_map(module_name, book):
            module_name = None
        vk = _verse_key(module_name)
        vk.setText(f'{book} 1:1')
        # A deuterocanonical book asked of a key that has never heard of it
        # clamps to the versification's last book, and would answer with
        # *that* book's chapter count — 22 chapters of Revelation for Tobit,
        # which has 14. Nothing but the OSIS name catches it.
        if book in _DC_OSIS and str(vk.getOSISRef()).split('.')[0] != _DC_OSIS[book]:
            return 1
        return vk.getChapterMax()
    except Exception:
        # Bad book name (typo, deuterocanon outside KJV v11n) — return 1 so
        # callers don't crash. The whole nav/search/index chain depends on this.
        return 1


def verse_count(book, chapter, module_name=None):
    try:
        if module_name:
            mapped = mapped_chapter(module_name, book, chapter)
            if mapped:
                book, chapter = mapped
        vk = _verse_key(module_name)
        vk.setText(f'{book} {chapter}:1')
        # Same clamp chapter_count guards against: without this the verse
        # grid for Tobit 5 is Revelation 5's, one verse per button.
        if book in _DC_OSIS and str(vk.getOSISRef()).split('.')[0] != _DC_OSIS[book]:
            return 1
        return vk.getVerseMax()
    except Exception:
        return 1


@functools.lru_cache(maxsize=2048)
def widest_counts(book, chapter):
    """(chapters, verses): the most chapters `book` has under any
    versification, and the most verses `chapter` has under any that holds
    it — None when none does.

    For asking whether a reference can exist at all. Not every Bible counts
    as the KJV does: Daniel 3 has 30 verses there and 100 in the Vulgate,
    Malachi three chapters or four, 3 John fourteen verses or fifteen.
    """
    vk = Sword.VerseKey()
    vk.setText(f'{book} 1:1')
    osis = str(vk.getOSISRef()).split('.')[0]
    chapters, verses = 0, None
    systems = Sword.VersificationMgr.getSystemVersificationMgr() \
        .getVersificationSystems()
    for system in systems:
        vk = Sword.VerseKey()
        vk.setVersificationSystem(
            system.c_str() if hasattr(system, 'c_str') else str(system))
        vk.setText(f'{book} 1:1')
        # A system without the book (the Hebrew ones have no John) clamps
        # to another, and would answer with that one's counts.
        if str(vk.getOSISRef()).split('.')[0] != osis:
            continue
        held = vk.getChapterMax()
        chapters = max(chapters, held)
        if chapter <= held:
            vk.setText(f'{book} {chapter}:1')
            verses = max(verses or 0, vk.getVerseMax())
    return chapters, verses


def verse_count_in(module_name, book, chapter):
    """verse_count for a book that may be outside the 66 — see
    chapter_count_in for why the module has to be named."""
    return verse_count(book, chapter,
                       None if book in _ALL_BOOKS else module_name)


def plain_text(html: object) -> str:
    """Rendered verse markup → the words alone.

    Tags become a space rather than nothing, because a Strong's-tagged
    module marks up individual words and joining them would run the text
    together — `<w>loved</w><w>the</w>` must not become `lovedthe`.

    That space then has to be taken back off in front of punctuation. KJVA
    puts its tags *between* the word and the comma, so a straight strip
    gives "For God so loved the world , that he gave" — and it did, on the
    Today epigraph, in the devotional pane and down every cross-reference,
    because three call sites each wrote the first half of this and only the
    exporter wrote the second.

    And off AFTER an opening mark, which is the same fault mirrored: the
    Berean puts its quotation mark outside the tagged word, `“<w>Flee</w>`,
    so the tag's space landed inside the quotation — "say to me: “ Flee like
    a bird". Guillemets are left alone: French sets them with a space by
    design.
    """
    # Decode after stripping tags: escaped angle brackets belong to the
    # text and must survive copying, card rendering and plain-text export.
    text = html_mod.unescape(re.sub(r'<[^>]+>', ' ', str(html or '')))
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\s+([,.;:!?’”)])', r'\1', text)
    return re.sub(r'([“‘(¿¡])\s+', r'\1', text).strip()


# ── Cross-versification mapping ──────────────────────────────────────────────
#
# App-space references — window navigation, pane-to-pane sync, bookmarks,
# TSK cross-refs, annotation keys — live in the default KJV-shaped
# book/chapter/verse space. A module keyed to another versification
# (Vulg, Synodal, LXX, …) numbers the same text differently, most
# famously the Greek/Latin psalter sitting one psalm behind the
# Hebrew/KJV numbering for most of the book; addressing such a module
# with app-space numbers lands on the wrong psalm. VerseKey.positionFrom
# applies the engine's av11n mapping tables between systems.
#
# Mapping is adopted per (module, book): each app chapter is anchored to
# the module chapter holding its FIRST verse. Where the systems merge
# chapters (KJV Ps 9+10 are one Vulgate psalm) two app chapters share a
# module chapter and both show the whole merged psalm — the right text
# unit either way. Where they split one (KJV Ps 116 spans Vulgate
# 114+115) the anchor renders the module chapter containing the opening
# verses; the split-off tail is only reachable through the neighbouring
# app chapter when the tables allow. Systems the engine has no mapping
# tables for come back as the identity and the book keeps today's
# module-space behavior wholesale. Verse numbers inside a mapped chapter
# stay the module's own (a Vulgate psalter shows its printed numbering,
# including title-verses — KJV Ps 9:1 is Vulgate Ps 9:2).

_book_maps: dict[tuple, Any] = {}  # (module_name, book) → {app_chapter: (m_book, m_chapter)} | None


def _module_v11n(module_name):
    """The module's versification system, or None when it matches the
    app space (KJV, or its KJVA superset — identical for the 66 books).

    eBible translations are asked their own way: an eBible download has no
    Versification field to read, so ebible_bridge infers one from the
    imported text. Answering for both backends here is what lets the rest
    of this section — the chapter maps, map_target_verse, map_verse_to_app
    and their callers in the pane and the window — serve an eBible module
    without knowing it is one. The import is lazy for the same reason as
    display_name's below: sword_bridge must load without it."""
    try:
        import ebible_bridge
        if ebible_bridge.is_ebible_module(module_name):
            return ebible_bridge.module_v11n(module_name)
    except Exception:
        # Falling through rather than returning: a broken eBible import
        # must not take the SWORD modules' versification down with it.
        pass
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            v11n = str(mod.getConfigEntry('Versification') or '') if mod else ''
            return v11n if v11n not in ('', 'KJV', 'KJVA') else None
        except Exception:
            return None


def _map_ref(book, chapter, verse, to_v11n):
    """One app-space (KJV) reference → (book, chapter, verse) in
    `to_v11n`, or None. Guards against VerseKey's silent clamping of
    unparseable input by round-tripping the source key first."""
    try:
        src = Sword.VerseKey()
        src.setText(f'{book} {chapter}:{verse}')
        if (str(src.getBookName()).lower() != book.lower()
                or src.getChapter() != chapter or src.getVerse() != verse):
            return None
        dst = Sword.VerseKey()
        dst.setVersificationSystem(to_v11n)
        dst.positionFrom(src)
        return str(dst.getBookName()), dst.getChapter(), dst.getVerse()
    except Exception:
        return None


def _compute_book_map(book, v11n):
    """{app_chapter: (module_book, module_chapter)} anchoring every KJV
    chapter of `book` by its first verse, or None when any chapter fails
    to map or the whole map is the identity (no tables → nothing to do)."""
    src = Sword.VerseKey()
    src.setText(f'{book} 1:1')
    if str(src.getBookName()).lower() != book.lower():
        return None
    out = {}
    identity = True
    for ch in range(1, src.getChapterMax() + 1):
        first = _map_ref(book, ch, 1, v11n)
        if first is None:
            return None
        out[ch] = first[:2]
        if first[:2] != (book, ch):
            identity = False
    return None if identity else out


def _chapter_map(module_name, book):
    """The (cached) per-book chapter map for a module, or None. Cached
    entries are dropped by _reset() alongside the chapter cache."""
    v11n = _module_v11n(module_name)
    if v11n is None:
        return None
    key = (module_name, book)
    if key not in _book_maps:
        try:
            _book_maps[key] = _compute_book_map(book, v11n)
        except Exception:
            _book_maps[key] = None
    return _book_maps[key]


def mapped_chapter(module_name, book, chapter):
    """App-space chapter → the module-v11n (book, chapter) holding that
    text, or None when the module is app-keyed or the book is unmapped."""
    m = _chapter_map(module_name, book)
    return m.get(chapter) if m else None


# Where the systems merge or split a chapter, the anchor alone shows the wrong
# text. KJV Ps 10 anchored to Vulg 9 showed all of Vulg 9, whose first 21
# lines are KJV Ps 9; KJV Ps 116 anchored to Vulg 114 showed only its first
# nine verses, and 116:10-19 (Vulg 115) was reachable from nowhere. Measured
# over SWORD's tables, Vulg and Synodal each have four such chapters: 9, 10,
# 114, 115 merged, 116 and 147 split.
#
# So those chapters are drawn line by line: every module line whose KJV
# reference falls in the app chapter, from as many module chapters as hold
# one. A line keeps its module verse as its key, which is what the pane, the
# marks and the verse cursor all address. Lines from a second module chapter
# would repeat those numbers (Vulg 115 starts again at 1), so they continue
# from the last key instead and print their own numeral: see printed_verse.

_line_maps: dict[tuple, Any] = {}  # (module_name, book, chapter) → [(key, m_book, m_ch, m_v)] | None


def _v11n_verse_max(v11n, book, chapter):
    vk = Sword.VerseKey()
    if v11n:
        vk.setVersificationSystem(v11n)
    vk.setText(f'{book} {chapter}:1')
    return vk.getVerseMax()


def _compute_chapter_lines(v11n, book, chapter, anchor):
    """The line table for one mapped chapter, or None when it is exactly the
    anchor chapter, keyed as printed — true of all but a handful."""
    m_book, anchor_ch = anchor
    chapters = {anchor_ch}
    for v in range(1, _v11n_verse_max(None, book, chapter) + 1):
        ref = _map_ref(book, chapter, v, v11n)
        if ref is not None and ref[0] == m_book:
            chapters.add(ref[1])
    lines: list[Any] = []
    for m_ch in sorted(chapters):
        for m_v in range(1, _v11n_verse_max(v11n, m_book, m_ch) + 1):
            rev = _map_ref_reverse(v11n, m_book, m_ch, m_v)
            ours = (m_ch == anchor_ch if rev is None
                    else rev[0].lower() == book.lower() and rev[1] == chapter)
            if not ours:
                continue
            if m_ch == anchor_ch:
                key = m_v
            else:
                key = lines[-1][0] + 1 if lines else m_v
            lines.append((key, m_book, m_ch, m_v))
    whole_anchor = [(v, m_book, anchor_ch, v) for v in
                    range(1, _v11n_verse_max(v11n, m_book, anchor_ch) + 1)]
    return None if lines == whole_anchor or not lines else lines


def chapter_lines(module_name, book, chapter):
    """[(key, module_book, module_chapter, module_verse)] in reading order
    for an app chapter that a merge or split redraws, or None for every
    chapter the anchor already shows whole (all unmapped ones included)."""
    mapped = mapped_chapter(module_name, book, chapter)
    if mapped is None:
        return None
    key = (module_name, book, chapter)
    if key not in _line_maps:
        try:
            _line_maps[key] = _compute_chapter_lines(
                _module_v11n(module_name), book, chapter, mapped)
        except Exception:
            _line_maps[key] = None
    return _line_maps[key]


def _line_ref(module_name, book, chapter, key):
    """A rendered line's key → its (book, chapter, verse) in the module's own
    numbering, or None when the chapter is unmapped."""
    lines = chapter_lines(module_name, book, chapter)
    if lines is not None:
        return next((ln[1:] for ln in lines if ln[0] == key), None)
    mapped = mapped_chapter(module_name, book, chapter)
    return (*mapped, key) if mapped else None


def printed_verse(module_name, book, chapter, key):
    """The numeral the module prints for a rendered line: its key, except on
    the lines a split carries over from the next module chapter."""
    ref = _line_ref(module_name, book, chapter, key)
    return ref[2] if ref is not None else key


def rendered_verse_ref(module_name, book, chapter, key):
    """A rendered line's key → its full reference in the module's numbering.

    Split chapters can continue their internal keys across a chapter seam;
    captions and presentation must print the actual chapter and verse there.
    """
    return _line_ref(module_name, book, chapter, key) or (book, chapter, key)


def module_chapter_breaks(module_name, book, chapter):
    """{key: module chapter} for each line where a second module chapter
    begins mid-page — the pane marks the seam there."""
    lines = chapter_lines(module_name, book, chapter) or []
    return {key: m_ch for i, (key, _b, m_ch, _v) in enumerate(lines)
            if i and m_ch != lines[i - 1][2]}


def _map_ref_reverse(v11n, book, chapter, verse):
    """One module-space reference → app-space (KJV), or None. The
    mirror of _map_ref, with the same clamping guard on the source."""
    try:
        src = Sword.VerseKey()
        src.setVersificationSystem(v11n)
        src.setText(f'{book} {chapter}:{verse}')
        if (str(src.getBookName()).lower() != book.lower()
                or src.getChapter() != chapter or src.getVerse() != verse):
            return None
        dst = Sword.VerseKey()
        dst.positionFrom(src)
        return str(dst.getBookName()), dst.getChapter(), dst.getVerse()
    except Exception:
        return None


def map_verse_to_app(module_name, book, chapter, verse):
    """A verse number as displayed in a mapped module's rendered chapter
    → the app-space (KJV) verse it holds; the inverse of
    map_target_verse. `book`/`chapter` are the pane's app-space
    position. Falls back to `verse` unchanged — including when the
    reverse lands in a different app chapter (merged psalms), where a
    cross-chapter broadcast would desync the panes."""
    if verse is None:
        return verse
    v11n = _module_v11n(module_name)
    if v11n is None:
        return verse
    line = _line_ref(module_name, book, chapter, verse)
    if line is None:
        return verse
    ref = _map_ref_reverse(v11n, *line)
    if ref is not None and ref[0].lower() == book.lower() \
            and ref[1] == chapter:
        return ref[2]
    return verse


def module_ref_to_app(module_name, book, chapter, verse):
    """A whole module-space reference → app-space (KJV), unchanged when the
    module is app-keyed or the tables cannot place it.

    map_verse_to_app answers a narrower question — it is given the pane's
    app-space chapter and translates one verse number inside it. This one
    is given nothing but the module's own numbering, which is what a search
    hit read straight out of an eBible translation carries."""
    v11n = _module_v11n(module_name)
    if v11n is None:
        return book, chapter, verse
    ref = _map_ref_reverse(v11n, book, chapter, verse)
    return ref if ref is not None else (book, chapter, verse)


def map_target_verse(module_name, book, chapter, verse):
    """App-space verse → the verse number to target inside the chapter a
    pane rendered for app-space (book, chapter). Falls back to `verse`
    whenever mapping doesn't apply cleanly."""
    if verse is None:
        return verse
    v11n = _module_v11n(module_name)
    if v11n is None:
        return verse
    mapped = mapped_chapter(module_name, book, chapter)
    if mapped is None:
        return verse
    ref = _map_ref(book, chapter, verse, v11n)
    lines = chapter_lines(module_name, book, chapter)
    if ref is not None and lines is not None:
        return next((ln[0] for ln in lines if ln[1:] == ref), verse)
    if ref is not None and ref[:2] == mapped:
        return ref[2]
    return verse


def _load_chapter_for_index(module_name, book, chapter):
    """Render one chapter's verse HTML without collecting entry attributes or
    evicting the reader's chapter cache — used by `_build_module_index`."""
    key = (module_name, book, chapter)
    with _lock:
        if key in _cache:
            return _cache[key]
        mod = mgr().getModule(module_name)
        if mod is None or not module_has_book(module_name, book):
            return []
        lines = chapter_lines(module_name, book, chapter)
        mapped = mapped_chapter(module_name, book, chapter)
        if mapped:
            book, chapter = mapped
        try:
            vk = Sword.VerseKey()
            v11n = mod.getConfigEntry('Versification')
            if v11n:
                try:
                    vk.setVersificationSystem(v11n)
                except Exception:
                    pass
            vk.setText(f'{book} {chapter}:1')
            verse_max = vk.getVerseMax()
        except Exception:
            return []
        results = []
        if lines is None:
            lines = [(v, book, chapter, v) for v in range(1, verse_max + 1)]
        for v, _m_book, m_ch, m_v in lines:
            try:
                if m_ch != vk.getChapter():
                    vk.setText(f'{book} {m_ch}:1')
                vk.setVerse(m_v)
                mod.setKey(vk)
                results.append((v, mod.renderText()))
            except Exception:
                continue
        return results


def load_verse(module_name, book, chapter, verse=1):
    """Render one verse from `module_name` without rendering the whole chapter.

    Used by Today's antiphon so startup does not pay to render all 176 verses
    of Psalm 119 just to quote verse 1. Returns HTML string or None when the
    module/book/verse is absent (or when the target verse has no text)."""
    target = verse if verse and verse >= 1 else 1
    key = (module_name, book, chapter)
    with _lock:
        if key in _cache:
            _touch_chapter_cache(key)
            rows = _cache[key]
            for v, html in rows:
                if v == target:
                    return str(html)
            if not verse:
                for v, html in rows:
                    if v >= 1:
                        return str(html)
                if rows:
                    return str(rows[0][1])
            return None

        mod = mgr().getModule(module_name)
        if mod is None or not module_has_book(module_name, book):
            return None

        lines = chapter_lines(module_name, book, chapter)
        mapped = mapped_chapter(module_name, book, chapter)
        m_book, m_ch, m_v = book, chapter, target
        if lines is not None:
            hit = next((row for row in lines if row[0] == target), None)
            if hit is None:
                return None
            _v, m_book, m_ch, m_v = hit
        elif mapped:
            m_book, m_ch = mapped

        try:
            vk = Sword.VerseKey()
            v11n = mod.getConfigEntry('Versification')
            if v11n:
                try:
                    vk.setVersificationSystem(v11n)
                except Exception:
                    pass
            vk.setText(f'{m_book} {m_ch}:1')
            if m_v > vk.getVerseMax():
                return None
            vk.setVerse(m_v)
            mod.setKey(vk)
            rendered = str(mod.renderText())
            return rendered if rendered else None
        except Exception:
            _sword_log.exception('load_verse failed for %s %s %s:%s',
                                 module_name, book, chapter, verse)
            return None


def load_chapter(module_name, book, chapter):
    key = (module_name, book, chapter)
    # Cache check inside the lock — _reset() can clear _cache concurrently,
    # which would race with a bare `if key in _cache` / `_cache[key]` read.
    with _lock:
        if key in _cache:
            _touch_chapter_cache(key)
            return _cache[key]

        mod = mgr().getModule(module_name)
        if mod is None:
            return []

        # A book this module has no answer for. Returning [] here rather
        # than letting VerseKey clamp is what stops a request for Tobit
        # reading back Revelation 1 (KJV), 2 Chronicles 1 (MT) or
        # Laodiceans 1 (Vulg) — silently, under the heading asked for.
        # Every reader of a chapter comes through here, so this one guard
        # covers the panes, search, export and presentation alike.
        if not module_has_book(module_name, book):
            return []

        # The caller addresses in app-space (KJV) numbers; translate into
        # the module's own numbering where a safe per-book map exists
        # (Greek/Latin psalter offset). The cache key above deliberately
        # stays app-space.
        lines = chapter_lines(module_name, book, chapter)
        mapped = mapped_chapter(module_name, book, chapter)
        if mapped:
            book, chapter = mapped

        try:
            vk = Sword.VerseKey()
            # Use the module's own versification, not the default KJV — modules
            # like RusSynodal (Synodal), MorphGNT (NRSV) or Wycliffe (Vulg)
            # have different verse counts (e.g. Synodal Psalms have an extra
            # verse), so a KJV key would truncate or overshoot the chapter.
            v11n = mod.getConfigEntry('Versification')
            if v11n:
                try:
                    vk.setVersificationSystem(v11n)
                except Exception:
                    pass  # unknown system → fall back to default
            vk.setText(f'{book} {chapter}:1')
            verse_max = vk.getVerseMax()
        except Exception:
            _sword_log.exception('load_chapter VerseKey failed for %s %s', book, chapter)
            return []

        results = []
        notes = {}
        headings = {}
        titles = {}
        if lines is None:
            lines = [(v, book, chapter, v) for v in range(1, verse_max + 1)]
        for v, _m_book, m_ch, m_v in lines:
            try:
                if m_ch != vk.getChapter():
                    vk.setText(f'{book} {m_ch}:1')
                vk.setVerse(m_v)
                mod.setKey(vk)
                results.append((v, mod.renderText()))
            except Exception:
                continue
            v_notes, v_heads, v_titles = _collect_entry_attrs(mod)
            if v_notes:
                notes[v] = v_notes
            if v_heads:
                headings[v] = v_heads
            if v_titles:
                titles[v] = v_titles

        _cache_chapter(key, results, notes, headings, titles)
        return results


_DEFAULT_LOAD_CHAPTER = load_chapter


def _collect_entry_attrs(mod):
    """Collect footnotes, section headings and scripture titles in a single
    walk of `mod.getEntryAttributesMap()`, avoiding three SWIG map traversals
    per verse."""
    v_notes = []
    v_heads = []
    v_titles = []
    try:
        ea = mod.getEntryAttributesMap()
        for k1 in ea.keys():
            s1 = str(k1)
            if s1 == 'Footnote':
                fmap = ea[k1]
                for k2 in fmap.keys():
                    note = fmap[k2]
                    fields = {str(k3): str(note[k3]) for k3 in note.keys()}
                    body = fields.get('body', '').strip()
                    if body:
                        v_notes.append((str(k2), fields.get('type', ''), body))
            elif s1 == 'Heading':
                hmap = ea[k1]
                for k2 in hmap.keys():
                    if str(k2) != 'Preverse':
                        continue
                    pmap = hmap[k2]
                    for k3 in pmap.keys():
                        raw = str(pmap[k3])       # copy out immediately
                        v_heads.extend(_titles_from_raw(raw))
                        v_titles.extend(_scripture_titles_from_raw(raw))
    except Exception:
        _sword_log.exception('entry attribute read failed')
    if len(v_notes) > 1:
        v_notes.sort(key=lambda t: int(t[0]) if t[0].isdigit() else 0)
    return v_notes, v_heads, v_titles


def _collect_footnotes(mod):
    """[(marker_index, type, body_html)] for the verse just rendered.

    Must run right after renderText(): the footnote filters move each
    note's body out of the text into the module's entry attributes, and
    the next setKey/render replaces the map. marker_index matches the
    swordFootnote="N" attribute on the inline anchor."""
    out = []
    try:
        ea = mod.getEntryAttributesMap()
        for k1 in ea.keys():
            if str(k1) != 'Footnote':
                continue
            fmap = ea[k1]
            for k2 in fmap.keys():
                note = fmap[k2]
                # AttributeValueMap has no .get(); walk the keys.
                fields = {str(k3): str(note[k3]) for k3 in note.keys()}
                body = fields.get('body', '').strip()
                if body:
                    out.append((str(k2), fields.get('type', ''), body))
    except Exception:
        _sword_log.exception('footnote attribute read failed')
    out.sort(key=lambda t: int(t[0]) if t[0].isdigit() else 0)
    return out


def chapter_footnotes(module_name, book, chapter):
    """{verse: [(marker_index, type, body_html), ...]} for a chapter.

    Populated by the same render pass as load_chapter — a cache hit here
    is free, a miss renders (and caches) the chapter."""
    key = (module_name, book, chapter)
    with _lock:
        if key in _notes_cache:
            _touch_chapter_cache(key)
            return _notes_cache[key]
    load_chapter(module_name, book, chapter)
    with _lock:
        return _notes_cache.get(key, {})


_TITLE_RE = re.compile(r'<title\b([^>]*)>(.*?)</title>', re.S | re.I)
_TITLE_TYPE_RE = re.compile(r'type="([^"]+)"')
_TITLE_WS_RE = re.compile(r'\s+')
_TITLE_EMPTY_RE = re.compile(r'<[^>]+>|\s')
# Titles SWORD hands back that are not pericope headings: BSB ships
# parallel-passage cross references as <title type="parallel">, and the
# canonical Psalm superscriptions are part of the text, not editorial
# section divisions. Both would read as headings if rendered as one.
_SKIP_TITLE_TYPES = frozenset({'parallel', 'psalm', 'acrostic', 'sub'})
# The skipped titles that are Scripture: a psalm's superscription and the
# Hebrew letter over each stanza of Psalm 119. _scripture_titles_from_raw
# reads these for the pane to set as text.
_SCRIPTURE_TITLE_TYPES = frozenset({'psalm', 'acrostic'})


def _titles_from_raw(raw):
    """Section heading strings from a preverse attribute blob.

    Split out from _collect_preverse so the parsing rules — which title
    types count as pericope headings, entity unescaping, whitespace
    collapse — are testable without a live SWORD module."""
    out = []
    for attrs, body in _TITLE_RE.findall(raw):
        found = _TITLE_TYPE_RE.search(attrs)
        kind = found.group(1).lower() if found else ''
        if kind in _SKIP_TITLE_TYPES:
            continue
        text = _STRIP_TAG_RE.sub('', body)
        text = html_mod.unescape(text)
        text = _TITLE_WS_RE.sub(' ', text).strip()
        if text:
            out.append(text)
    return out


def _scripture_titles_from_raw(raw):
    """Psalm superscriptions and acrostic letters from a preverse blob, as
    OSIS markup — the supplied-word and Hebrew tags are kept for the pane.

    A title runs on to the next title or the end of the blob: LEB sets the
    second half of a superscription ("When Nathan the prophet came to him…")
    as a poetry line after the title, still before verse 1."""
    out = []
    matches = list(_TITLE_RE.finditer(raw))
    for i, m in enumerate(matches):
        kind = _TITLE_TYPE_RE.search(m.group(1))
        if not kind or kind.group(1).lower() not in _SCRIPTURE_TITLE_TYPES:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
        body = (m.group(2) + raw[m.end():end]).strip()
        if _TITLE_EMPTY_RE.sub('', body):
            out.append(body)
    return out


def _collect_preverse(mod, parse):
    """What `parse` finds in the preverse titles of the verse just
    rendered, outermost first.

    Must run right after renderText(), like _collect_footnotes: SWORD's
    heading filters move preverse titles OUT of the rendered text and into
    the module's entry attributes, where the next setKey replaces them.
    This is why headings never appear in renderText() output even with
    Headings=On (GUIDANCE §3).

    Two PyGObject/SWIG traps are paid for here. The attribute maps must be
    indexed with the key objects yielded by .keys(), never an equal Python
    string — a str key silently misses and the read comes back empty. And
    each value must be copied to a Python str immediately; holding a
    reference into the nested map yields freed memory (garbage bytes).
    """
    out = []
    try:
        ea = mod.getEntryAttributesMap()
        for k1 in ea.keys():
            if str(k1) != 'Heading':
                continue
            hmap = ea[k1]
            for k2 in hmap.keys():
                if str(k2) != 'Preverse':
                    continue
                pmap = hmap[k2]
                for k3 in pmap.keys():
                    raw = str(pmap[k3])       # copy out immediately
                    out.extend(parse(raw))
    except Exception:
        _sword_log.exception('heading attribute read failed')
    return out


def chapter_titles(module_name, book, chapter):
    """{verse: [title_osis, ...]} for a chapter — the psalm superscriptions
    and acrostic letters that precede each verse. Same render pass and cache
    behaviour as chapter_headings."""
    key = (module_name, book, chapter)
    with _lock:
        if key in _titles_cache:
            _touch_chapter_cache(key)
            return _titles_cache[key]
    load_chapter(module_name, book, chapter)
    with _lock:
        return _titles_cache.get(key, {})


def chapter_headings(module_name, book, chapter):
    """{verse: [heading, ...]} for a chapter — the section titles that
    precede each verse.

    Populated by the same render pass as load_chapter, so a cache hit is
    free and a miss renders (and caches) the chapter."""
    key = (module_name, book, chapter)
    with _lock:
        if key in _headings_cache:
            _touch_chapter_cache(key)
            return _headings_cache[key]
    load_chapter(module_name, book, chapter)
    with _lock:
        return _headings_cache.get(key, {})


#: Chapters probed to decide whether a module marks its sections at all,
#: and the answers, cached for the session. Three chapters across both
#: testaments, each known to carry headings wherever a module supplies them —
#: a single probe would call LEB heading-less off Psalm 23, which has none.
_SECTION_PROBE = (('Mark', 4), ('John', 3), ('Genesis', 1))
_marks_sections: dict[str, bool] = {}


def module_marks_sections(module_name):
    """Whether this module supplies section headings anywhere.

    Measured, because the module's own declaration is worthless: RusSynodal
    and KJVA both list `GlobalOptionFilter=OSISHeadings` in their config and
    carry not one heading in the entire canon. The filter says the module may
    contain heading markup, not that anybody wrote any.

    Asked per module, not per chapter, on purpose — plenty of chapters that
    do have headings elsewhere have none of their own (Psalm 23 in LEB), and
    a control that came and went as the reader paged would be worse than one
    that is simply absent. Costs at most three chapter renders once per
    module (77 ms measured, worst case), then answers from the cache.
    """
    if module_name in _marks_sections:
        return _marks_sections[module_name]
    found = False
    for book, chapter in _SECTION_PROBE:
        try:
            if chapter_headings(module_name, book, chapter):
                found = True
                break
        except Exception:
            continue
    _marks_sections[module_name] = found
    return found


def module_type(module_name):
    """Return the SWORD type string for a module: 'Biblical Texts', 'Commentaries', etc."""
    with _lock:
        m = _sync_meta_mgr()
        if module_name in _module_type_cache:
            return _module_type_cache[module_name]
        mod = m.getModule(module_name)
        val = str(mod.getType()) if mod else None
        _module_type_cache[module_name] = val
        return val


def module_has_footnotes(module_name):
    """True if the module's conf declares a footnote filter
    (GlobalOptionFilter=OSISFootnotes / ThMLFootnotes / GBFFootnotes) —
    i.e. its markup can carry translator notes at all. getConfigEntry
    returns only the FIRST of a repeated conf key (SBLGNT's first
    GlobalOptionFilter is UTF8GreekAccents), so walk the full config
    multimap instead."""
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            if mod is None:
                return False
            return any(str(k) == 'GlobalOptionFilter' and 'Footnotes' in str(v)
                       for k, v in mod.getConfigMap().items())
        except Exception:
            return False


def is_devotional_module(module_name):
    """Return True if the module is a Daily Devotional (checks Category/Feature config)."""
    with _lock:
        m = _sync_meta_mgr()
        if module_name in _module_devot_cache:
            return _module_devot_cache[module_name]
        mod = m.getModule(module_name)
        if mod is None:
            _module_devot_cache[module_name] = False
            return False
        cat  = str(mod.getConfigEntry('Category') or '').strip()
        feat = str(mod.getConfigEntry('Feature')  or '').strip()
        val = cat == 'Daily Devotional' or feat == 'DailyDevotion'
        _module_devot_cache[module_name] = val
        return val


def installed_devotional_modules():
    """Return names of installed Daily Devotional modules."""
    return [n for n in module_names() if is_devotional_module(n)]


# Modules used internally by the app for lookups, not as user-facing
# reading material. Hidden from pane / search / compare dropdowns
# because they register as Biblical Texts but their primary purpose is
# morphology lookup via the lexicon panel (see lookup_morph_for_strong
# and lookup_morph_for_strong_heb).
INTERNAL_USE_MODULES = frozenset({
    'MorphGNT',  # Greek NT morphology
    'OSHB',      # Open Scriptures Hebrew Bible — Hebrew morphology
})


def is_internal_use(module_name):
    return module_name in INTERNAL_USE_MODULES


# Curated human-friendly labels for popular CrossWire modules. The
# SWORD `Name=` (e.g. "MHCC") is what the library uses internally; the
# labels below are what users see in module pickers, the search target
# dropdown, and the Compare Translations dialog. Modules not in this
# map fall back to their short name. The Module Manager intentionally
# keeps short names — users browsing the catalog match against
# CrossWire's own pages which use the canonical short names.
DISPLAY_NAMES = {
    # Bibles
    'KJV':           'King James Version',
    'KJVA':          'King James (with Apocrypha)',
    'ASV':           'American Standard Version',
    'WEB':           'World English Bible',
    'WEBA':          'World English Bible (with Apocrypha)',
    'LEB':           'Lexham English Bible',
    'NET':           'NET Bible',
    'YLT':           "Young's Literal Translation",
    'Darby':         'Darby Translation',
    'Geneva1599':    'Geneva Bible (1599)',
    'Bishops':       "Bishops' Bible (1568)",
    'BBE':           'Bible in Basic English',
    'DRC':           'Douay-Rheims (Challoner)',
    'Webster':       "Webster's Revision",
    'KJV2006':       'King James Version (2006)',
    'EMTV':          "English Majority Text",
    'BSB':           'Berean Standard Bible',
    'NHEB':          'New Heart English Bible',
    'MKJV':          'Modern King James Version',
    'LITV':          "Green's Literal Translation",
    'AKJV':          'American King James Version',
    'UKJV':          'Updated King James Version',
    'RNKJV':         'Restored Name King James Version',
    'KJVPCE':        'King James (Pure Cambridge Edition)',
    'RWebster':      'Revised Webster Version',
    'ACV':           'A Conservative Version',
    'ALT':           'Analytical-Literal Translation',
    'Jubilee2000':   'Jubilee Bible 2000',
    'ISV':           'International Standard Version',
    'GodsWord':      "God's Word Translation",
    'OEB':           'Open English Bible',
    'CPDV':          'Catholic Public Domain Version',
    'Common':        'Common Edition New Testament',
    'Weymouth':      'Weymouth New Testament',
    'Rotherham':     "Rotherham's Emphasized Bible",
    'Diaglott':      'Emphatic Diaglott',
    'Twenty':        'Twentieth Century New Testament',
    'Montgomery':    'Montgomery New Testament',
    'Tyndale':       'Tyndale New Testament (1526)',
    'Wycliffe':      'Wycliffe Bible (1395)',
    'Murdock':       'Murdock Peshitta New Testament',
    'Etheridge':     'Etheridge Peshitta New Testament',
    'JPS':           'Jewish Publication Society Tanakh (1917)',
    'Leeser':        'Leeser Tanakh (1853)',
    'Vulgate':       'Latin Vulgate',
    'VulgClementine': 'Clementine Vulgate',
    'Luther':        'Luther Bible (German)',
    'GerSch':        'Schlachter Bible (1951)',
    'GerElb1871':    'Elberfelder Bible (1871)',
    'ItaDio':        'Diodati Bible (1649)',
    'ItaRive':       'Riveduta Bible (1927)',
    'SpaRV1909':     'Reina-Valera (1909)',
    'RusSynodal':    'Russian Synodal Bible',
    'RusSynodalLIO': 'Russian Synodal Bible (Licht im Osten)',
    # Named here or the pane header reads "RusOpenBible" — a module id, not
    # a title. English, like every other entry in this table; NATIVE_NAMES
    # below answers the reader who is running the app in Russian.
    'RusOpenBible':  'Russian Open Bible',
    'RussianBibleWords': 'Russian Bible Dictionary',
    # Commentaries
    'MHC':           'Matthew Henry (Complete)',
    'MHCC':          'Matthew Henry (Concise)',
    'TSK':           'Treasury of Scripture Knowledge',
    'Clarke':        "Adam Clarke's Commentary",
    'Barnes':        "Barnes' Notes",
    'Wesley':        "Wesley's Notes",
    'JFB':           'Jamieson-Fausset-Brown',
    'Gill':          "Gill's Exposition",
    'Scofield':      'Scofield Reference Notes',
    'RWP':           "Robertson's Word Pictures",
    'Family':        'Family Bible Notes',
    'GerNeueBruns':  'Brunswick Commentary',
    'CalvinCommentaries': "Calvin's Commentaries",
    # Generic Books / Confessions
    'BaptistConfession1689': 'Baptist Confession of Faith (1689)',
    'Concord':              'Book of Concord',
    'DarkNightOfTheSoul':   'The Dark Night of the Soul',
    # Classics: Common Weal Press editions (tools/build_classics.py), named
    # as the press titles them.
    'CWPSimonMagus':        'The Anatomy of Simon Magus',
    'CWPAllOfGrace':        'All of Grace',
    'CWPGraceAbounding':    'Grace Abounding to the Chief of Sinners',
    'CWPPilgrim':           'The Pilgrim’s Progress',
    'CWPIndwellingSin':     'Indwelling Sin',
    'CWPTemptation':        'Of Temptation',
    'CWPDeathOfDeath':      'The Death of Death in the Death of Christ',
    'CWPMortification':     'The Mortification of Sin',
    'CWPSinners':           'Sinners in the Hands of an Angry God',
    'CWPGloriousFeast':     'The Glorious Feast of the Gospel',
    'CWPCrookInTheLot':     'The Crook in the Lot',
    'CWPPreciousRemedies':  'Precious Remedies Against Satan’s Devices',
    'CWPSecretKey':         'The Secret Key of Heaven',
    'CWPDivineCordial':     'A Divine Cordial',
    'CWPDomesticalDuties':  'Of Domestical Duties',
    'CWPChristianEconomy':  'Christian Economy',
    # Devotionals
    'SME':           'Spurgeon — Morning & Evening',
    'Spurgeon':      "Spurgeon's Morning & Evening",
    'Chambers':      'My Utmost for His Highest',
    'DailyTSK':      'Daily TSK',
    # Greek / Hebrew sources
    'TR':            'Textus Receptus',
    'SBLGNT':        'SBL Greek New Testament',
    'WHNU':          'Westcott-Hort / Nestle-Aland',
    'Byz':           'Byzantine Majority Text',
    'LXX':           'Septuagint',
    'ABP':           'Apostolic Bible Polyglot',
    'WLC':           'Westminster Leningrad Codex',
    'OSHB':          'Open Scriptures Hebrew Bible',
    'Aleppo':        'Aleppo Codex',
    'MorphGNT':      'Morphological Greek New Testament',
    'Tisch':         'Tischendorf Greek New Testament',
    'Nestle1904':    'Nestle Greek New Testament (1904)',
    'Antoniades':    'Antoniades Patriarchal Greek NT',
    'Elzevir':       'Elzevir Textus Receptus (1624)',
    # Lexicons + dictionaries
    'StrongsHebrew': "Strong's Hebrew Dictionary",
    'StrongsGreek':  "Strong's Greek Dictionary",
    'Easton':        "Easton's Bible Dictionary",
    'Smith':         "Smith's Bible Dictionary",
    'ISBE':          'ISBE Encyclopedia',
    'Nave':          "Nave's Topical Bible",
    'Webster1913':   "Webster's 1913 Dictionary",
    'Torrey':        "Torrey's New Topical Textbook",
    'Hitchcock':     "Hitchcock's Bible Names Dictionary",
}


#: What a module calls itself, for the reader running the app in that same
#: language. DISPLAY_NAMES is an English table by convention — "Luther Bible
#: (German)", "Reina-Valera (1909)" — which is right for an English reader
#: meeting a foreign text and wrong for the reader it was translated for: a
#: Russian split headed "Russian Open Bible | Russian Synodal Bible" names
#: two Russian Bibles in the one language the reader did not choose.
#:
#: The language is declared here rather than read from the module's `Lang`,
#: because `display_name` is called for every row of the module manager and
#: every pane header, and a SWORD config read per call is not free.
NATIVE_NAMES = {
    'RusOpenBible':      ('ru', 'Русский открытый перевод'),
    'RusSynodal':        ('ru', 'Синодальный перевод'),
    'RusSynodalLIO':     ('ru', 'Синодальный перевод (Licht im Osten)'),
    'RussianBibleWords': ('ru', 'Библейский словарь'),
}


def native_name(name):
    """The module's own-language title, or '' when it has none for the
    language in effect."""
    entry = NATIVE_NAMES.get(name)
    if not entry:
        return ''
    import i18n
    lang, native = entry
    return native if i18n.current_language() == lang else ''


def display_name(name):
    """Return the human-friendly label for any module key. SWORD modules
    map through the curated name table; eBible keys (PREFIX + id) are
    resolved to their title by ebible_bridge. The lazy import keeps this
    bridge otherwise independent of the eBible one."""
    if isinstance(name, str) and name.startswith('eBible: '):
        import ebible_bridge
        return ebible_bridge.display_name(name)
    # The feature packs carry curated names of their own. Lazy imports keep
    # this bridge independent of them, mirroring the eBible branch above.
    import catena_bridge
    if catena_bridge.is_catena_module(name):
        return catena_bridge.display_name(name)
    import imagery_bridge
    if imagery_bridge.is_imagery_module(name):
        return imagery_bridge.display_name(name)
    import archaeology_bridge
    if archaeology_bridge.is_archaeology_module(name):
        return archaeology_bridge.display_name(name)
    import interlinear_data
    if interlinear_data.is_interlinear_module(name):
        return interlinear_data.display_name(name)
    import genealogy_bridge
    if genealogy_bridge.is_genealogy_module(name):
        return genealogy_bridge.display_name(name)
    import bible_family
    if bible_family.is_family_module(name):
        return bible_family.display_name(name)
    import creeds
    if creeds.is_creeds_module(name):
        return creeds.display_name(name)
    import harmony
    if harmony.is_harmony_module(name):
        return harmony.display_name(name)
    return native_name(name) or DISPLAY_NAMES.get(name, name)


# ── Generic Books ────────────────────────────────────────────────────────────
# Generic Books (SWORD type "Generic Books") are tree-keyed rather than
# verse-keyed. Examples: Didache, Westminster Confession, Apostolic
# Fathers, Book of Common Prayer, theological treatises. Their primary
# access pattern is "browse a table of contents, click an entry, read"
# — not chapter navigation. The bridge below exposes:
#   - is_genbook_module(name)
#   - list_genbook_entries(name) → [(path, label, depth), ...] in document order
#   - load_genbook_entry(name, path) → rendered HTML for that entry
#
# Cached per-module since walking the tree key on every popover open
# would be wasteful (the structure doesn't change at runtime).

_GENBOOK_TOC_CACHE: dict[str, Any] = {}


def is_genbook_module(module_name):
    """True for SWORD type 'Generic Books'."""
    return module_type(module_name) == 'Generic Books'


def _genbook_tree_key(mod):
    """Try to get a TreeKey wrapper for a Generic Book module. The SWIG
    bindings vary across distros — getKey() may return a plain SWKey
    that's missing firstChild/nextSibling/parent. Try several known
    cast paths; return None if none work (caller falls back to a flat
    increment-based walk)."""
    # createKey() should return the right subtype for the module
    try:
        k = mod.createKey()
        if hasattr(k, 'firstChild'):
            return k
    except Exception:
        pass
    try:
        raw = mod.getKey()
    except Exception:
        return None
    if hasattr(raw, 'firstChild'):
        return raw
    # SWIG-generated static-cast helpers
    for caster_name in ('TreeKeyIdx_castTo', 'TreeKey_castTo'):
        caster = getattr(Sword, caster_name, None)
        if caster:
            try:
                tk = caster(raw)
                if hasattr(tk, 'firstChild'):
                    return tk
            except Exception:
                continue
    for cls_name in ('TreeKeyIdx', 'TreeKey'):
        cls = getattr(Sword, cls_name, None)
        if cls and hasattr(cls, 'castTo'):
            try:
                tk = cls.castTo(raw)
                if hasattr(tk, 'firstChild'):
                    return tk
            except Exception:
                continue
    return None


def _walk_ended(err):
    """Whether a popError() result says the walk ran off the end.

    popError() answers with a character, not a flag: '\x00' is success. Every
    non-empty Python string is truthy, so a bare `if mod.popError()` is true
    when nothing at all went wrong — it ended the flat walk below on its
    first pass and left the module with no table of contents.
    """
    if isinstance(err, str):
        return bool(err) and err[0] != '\x00'
    return bool(err)


def list_genbook_entries(module_name, max_entries=4000):
    """Walk the Generic Book's TreeKey in document order and return a flat
    list of (path, label, depth) tuples — path is the full TreeKey string
    (e.g. '/Chapter 1/Section 2'), label is the local name to show, depth
    is the indentation level for TOC rendering.

    Cached per module. Two strategies:
      1. If we can obtain a real TreeKey wrapper (firstChild/nextSibling/
         parent), do a proper depth-first walk — gives accurate depth.
      2. Otherwise fall back to mod.increment() in document order and
         derive depth from the path's '/' separator count. Loses fidelity
         on TreeKey conventions that don't reflect depth in the path but
         works for the common case (Didache, Westminster, etc.)."""
    if module_name in _GENBOOK_TOC_CACHE:
        return _GENBOOK_TOC_CACHE[module_name]

    entries: list[Any] = []
    with _lock:
        mod = mgr().getModule(module_name)
        if mod is None:
            _GENBOOK_TOC_CACHE[module_name] = entries
            return entries

        # Helpers that adapt across binding variants. TreeKeyIdx's path
        # accessor is spelled `getKeyText` on some bindings and `getText`
        # on others (and short-name might be `getLocalName` or a missing
        # method entirely). Try each and fall back to str(key).
        def _path_of(k):
            for name in ('getKeyText', 'getText', 'getShortText'):
                fn = getattr(k, name, None)
                if fn is None:
                    continue
                try:
                    v = fn()
                    if v is None:
                        continue
                    return str(v)
                except Exception:
                    continue
            try:
                return str(k)
            except Exception:
                return ''

        def _label_of(k, path):
            fn = getattr(k, 'getLocalName', None)
            if fn:
                try:
                    v = fn()
                    if v:
                        return str(v)
                except Exception:
                    pass
            return path.rsplit('/', 1)[-1] or path

        tk = _genbook_tree_key(mod)
        if tk is not None:
            try:
                tk.root()

                def _depth():
                    fn = getattr(tk, 'getLevel', None)
                    if fn:
                        try:
                            return int(fn())
                        except Exception:
                            pass
                    return _path_of(tk).count('/')

                def _record():
                    path = _path_of(tk)
                    if not path or path == '/':
                        return
                    label = _label_of(tk, path)
                    entries.append((path, label, max(0, _depth() - 1)))

                if tk.firstChild():
                    while len(entries) < max_entries:
                        _record()
                        if tk.firstChild():
                            continue
                        while True:
                            if tk.nextSibling():
                                break
                            if not tk.parent():
                                _GENBOOK_TOC_CACHE[module_name] = entries
                                return entries
                            try:
                                if int(tk.getLevel()) <= 0:
                                    _GENBOOK_TOC_CACHE[module_name] = entries
                                    return entries
                            except Exception:
                                pass
            except Exception:
                _sword_log.exception('genbook tree walk failed for %s', module_name)
                entries = []

        if not entries:
            # Flat fallback: increment the module forward, collecting
            # paths as we go. Depth derived from '/' count in path.
            def _mod_path():
                for name in ('getKeyText', 'getKey'):
                    fn = getattr(mod, name, None)
                    if fn is None:
                        continue
                    try:
                        v = fn()
                        if v is None:
                            continue
                        # getKey() returns a key object; getKeyText
                        # returns a string. Stringify either way.
                        return str(v)
                    except Exception:
                        continue
                return ''

            try:
                try:
                    mod.setKeyText('/')
                except Exception:
                    pass
                seen = set()
                count = 0
                while count < max_entries:
                    try:
                        mod.increment()
                    except Exception:
                        break
                    try:
                        if _walk_ended(mod.popError()):
                            break
                    except Exception:
                        pass
                    path = _mod_path()
                    if not path or path == '/':
                        count += 1
                        continue
                    if path in seen:
                        # increment looped or stalled; bail rather than
                        # spin forever
                        break
                    seen.add(path)
                    label = path.rsplit('/', 1)[-1] or path
                    depth = max(0, path.count('/') - 1)
                    entries.append((path, label, depth))
                    count += 1
            except Exception:
                _sword_log.exception('genbook flat walk failed for %s', module_name)

    _GENBOOK_TOC_CACHE[module_name] = entries
    return entries


def load_genbook_entry(module_name, path):
    """Render the Generic Book entry at the given TreeKey path. Returns
    the rendered HTML string, or '' on failure. Uses setKeyText (which
    works on the base SWKey regardless of binding variant) instead of
    constructing a fresh TreeKey."""
    if not path:
        return ''
    with _lock:
        mod = mgr().getModule(module_name)
        if mod is None:
            return ''
        try:
            mod.setKeyText(path)
            rendered = str(mod.renderText())
            # OSIS filters can move a book's notes into entry attributes,
            # leaving empty anchors in renderText. Read them before another
            # entry replaces the map, under the same SWORD lock.
            if '<note' in rendered:
                notes = {n: body for n, _kind, body in _collect_footnotes(mod)}
                def restore_note(match):
                    if (match.group(2) or '').strip():
                        return match.group(0)
                    key = re.search(r'swordFootnote="([^"]+)"', match.group(1))
                    body = notes.get(key.group(1)) if key else None
                    if not body:
                        return match.group(0)
                    # The 1689 Confession escapes verse-list dots: 'Luke 16,29\\.31'.
                    body = body.replace('\\.', '.')
                    return '<note' + match.group(1).rstrip('/') + '>' + body + '</note>'
                # Lazy attributes: a greedy run would take a self-closing
                # note's slash and stretch to the next note's close.
                rendered = re.sub(r'<note\b([^>]*?)(?:/>|>(.*?)</note>)',
                                  restore_note, rendered, flags=re.DOTALL)
            return rendered
        except Exception:
            _sword_log.exception('genbook load failed for %s %r', module_name, path)
            return ''


_OSIS_BOOKS = {
    'Gen': 'Genesis', 'Exod': 'Exodus', 'Lev': 'Leviticus', 'Num': 'Numbers',
    'Deut': 'Deuteronomy', 'Josh': 'Joshua', 'Judg': 'Judges', 'Ruth': 'Ruth',
    '1Sam': '1 Samuel', '2Sam': '2 Samuel', '1Kgs': '1 Kings', '2Kgs': '2 Kings',
    '1Chr': '1 Chronicles', '2Chr': '2 Chronicles', 'Ezra': 'Ezra', 'Neh': 'Nehemiah',
    'Esth': 'Esther', 'Job': 'Job', 'Ps': 'Psalms', 'Prov': 'Proverbs',
    'Eccl': 'Ecclesiastes', 'Song': 'Song of Solomon', 'Isa': 'Isaiah',
    'Jer': 'Jeremiah', 'Lam': 'Lamentations', 'Ezek': 'Ezekiel', 'Dan': 'Daniel',
    'Hos': 'Hosea', 'Joel': 'Joel', 'Amos': 'Amos', 'Obad': 'Obadiah',
    'Jonah': 'Jonah', 'Mic': 'Micah', 'Nah': 'Nahum', 'Hab': 'Habakkuk',
    'Zeph': 'Zephaniah', 'Hag': 'Haggai', 'Zech': 'Zechariah', 'Mal': 'Malachi',
    'Matt': 'Matthew', 'Mark': 'Mark', 'Luke': 'Luke', 'John': 'John',
    'Acts': 'Acts', 'Rom': 'Romans', '1Cor': '1 Corinthians', '2Cor': '2 Corinthians',
    'Gal': 'Galatians', 'Eph': 'Ephesians', 'Phil': 'Philippians', 'Col': 'Colossians',
    '1Thess': '1 Thessalonians', '2Thess': '2 Thessalonians', '1Tim': '1 Timothy',
    '2Tim': '2 Timothy', 'Titus': 'Titus', 'Phlm': 'Philemon', 'Heb': 'Hebrews',
    'Jas': 'James', '1Pet': '1 Peter', '2Pet': '2 Peter', '1John': '1 John',
    '2John': '2 John', '3John': '3 John', 'Jude': 'Jude', 'Rev': 'Revelation',
}


# ── Localized book abbreviations ─────────────────────────────────────────────
#
# SWORD ships a curated abbreviation table per language in its locale files:
# a `[Book Abbrevs]` section mapping an UPPERCASED spelling to an OSIS book
# id — «1 ИН.» → 1John, "GN" → Gen. That is the table the journal's reference
# parser needed and the repo did not have; the alternative was inventing
# abbreviations for two languages, which is a curation job nobody here is
# qualified to do from memory.
#
# Read from the .conf directly rather than through the SWORD API: the C++
# LocaleMgr resolves an abbreviation one at a time against whatever locale is
# current, and what the parser needs is the whole table for one language.

_LOCALE_DIRS = (
    os.path.join(os.environ.get('SWORD_PATH', ''), 'locales.d'),
    os.path.expanduser('~/.sword/locales.d'),
    '/app/share/sword/locales.d',          # the Flatpak's own copy
    '/usr/share/sword/locales.d',
)

_ABBREV_CACHE: dict[str, dict[str, str]] = {}


def _locale_files(lang):
    """The locale .conf files that might carry `lang`'s abbreviations.

    UTF-8 first: the legacy encodings ship the same table in cp1251 or
    koi8-r, and reading one of those as UTF-8 yields mojibake that would
    quietly become a spelling the parser then never matches.
    """
    names = (f'{lang}-utf8.conf', f'{lang}.conf',
             f'{lang}_{lang.upper()}-utf8.conf')
    for directory in _LOCALE_DIRS:
        if not directory or not os.path.isdir(directory):
            continue
        for name in names:
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                yield path


def book_abbreviations(lang):
    """{abbreviation: English book name} for `lang`, as SWORD curates it.

    Empty when the language has no locale file, which is the honest answer:
    the parser then recognises full names only, exactly as before.
    """
    if lang in _ABBREV_CACHE:
        return _ABBREV_CACHE[lang]
    found: dict[str, str] = {}
    for path in _locale_files(lang):
        section = ''
        try:
            with open(path, encoding='utf-8') as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith('['):
                        section = line
                        continue
                    if section != '[Book Abbrevs]' or '=' not in line:
                        continue
                    if line.startswith('#'):
                        continue
                    abbrev, _sep, osis = line.partition('=')
                    book = _OSIS_BOOKS.get(osis.strip())
                    if book and abbrev.strip():
                        found[abbrev.strip()] = book
        except (OSError, UnicodeDecodeError):
            # A locale in an encoding we did not expect, or a file we cannot
            # read: the parser is better off with full names than with
            # half a table of mojibake.
            _sword_log.debug('could not read sword locale %s', path,
                             exc_info=True)
            continue
        if found:
            break
    _ABBREV_CACHE[lang] = found
    return found


#: English month abbreviations, written out rather than read from strftime.
#: A devotional key is a MODULE key, not display text: `%b` follows LC_TIME,
#: so on a Spanish or Russian desktop the app was asking these modules for
#: "sep 2" and «сен 2» — keys no devotional was ever written with.
_MONTH_ABBR = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
               'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')

#: How a devotional key writes a date. Modules disagree, so every shape is
#: tried in turn — see `_devotional_key_is` for why the first hit is not
#: automatically the answer.
_DEVOTIONAL_KEY_RE = re.compile(
    r'^\s*(?:(\d{1,2})\s*[./-]\s*(\d{1,2})'
    r'|([A-Za-z]{3,9})\.?\s+(\d{1,2})'
    r'|(\d{1,2})\s+([A-Za-z]{3,9}))\s*$')


def _devotional_keys(date_obj):
    """The key shapes a devotional module might file `date_obj` under."""
    day = date_obj.day
    mon = _MONTH_ABBR[date_obj.month - 1]
    return [date_obj.strftime('%m.%d'),        # "09.02" — SME / OSIS style
            f'{mon} {day}', f'{mon}. {day}',   # "Sep 2", "Sep. 2"
            date_obj.strftime('%m/%d'),        # "09/02"
            f'{date_obj.month}/{day}']         # "9/2"


def _devotional_key_is(actual, date_obj):
    """Did SWORD land on the entry for `date_obj`?

    `setKeyText` does not fail on a key a module does not use — it snaps to
    some other entry and `getRawEntry` returns it, at full length. So the
    old "accept anything longer than 20 characters" took the FIRST format
    tried whatever it returned: ask SME for "Sep 2" and it hands back
    December 31, ask for "9/2" and it hands back January 1. The dictionary
    lookup has compared the key SWORD came back with since its own version
    of this bug; this is that check, for a key that may be written five
    ways.

    A key this cannot read at all returns True: an unrecognised shape is no
    evidence of a miss, and refusing it would silence a module that works.
    """
    m = _DEVOTIONAL_KEY_RE.match(str(actual or ''))
    if not m:
        return True
    if m.group(1):
        month, day = int(m.group(1)), int(m.group(2))
    else:
        name = (m.group(3) or m.group(6)).lower()[:3].capitalize()
        if name not in _MONTH_ABBR:
            return True
        month = _MONTH_ABBR.index(name) + 1
        day = int(m.group(4) or m.group(5))
    return (month, day) == (date_obj.month, date_obj.day)


def get_devotional_raw(module_name, date_obj=None):
    """Return raw OSIS XML for a devotional entry (uses getRawEntry). Returns '' if not found."""
    from datetime import date as _date
    if date_obj is None:
        date_obj = _date.today()
    fmts = _devotional_keys(date_obj)
    with _lock:
        # Fresh SWMgr per call: a failed setKeyText on one format corrupts the
        # module key state for subsequent attempts (same bug as lookup_dict_word).
        try:
            fresh_mgr = Sword.SWMgr()
        except Exception:
            _sword_log.exception('SWMgr init failed in get_devotional_raw')
            return ''
        mod = fresh_mgr.getModule(module_name)
        if mod is None:
            return ''
        for fmt in fmts:
            try:
                mod.setKeyText(fmt)
                # getRawEntry() unconditionally: it clears SWORD's error state
                # after a key the module does not hold, so the next format
                # still repositions (same reason as lookup_dict_entry).
                text = str(mod.getRawEntry()).strip()
                if len(text) > 20 and _devotional_key_is(mod.getKeyText(),
                                                         date_obj):
                    return text
            except Exception:
                pass
    return ''


def parse_osis_ref(osis_ref):
    """Parse 'Bible:Eph.1.3' or 'Eph.1.3' → ('Ephesians', 1, 3), or None
    on failure. Ranges like 'Rom.11.1-Rom.11.5' collapse to the start
    verse, which is enough for cross-pane navigation — the user can
    page forward from there."""
    ref = osis_ref.strip()
    if ref.startswith('Bible:'):
        ref = ref[6:]
    # Clip any range / list to the first reference. SWORD encodes
    # range endpoints with '-' and grouped references with space.
    for sep in ('-', ' ', ','):
        if sep in ref:
            ref = ref.split(sep, 1)[0]
            break
    parts = ref.split('.')
    if len(parts) < 3:
        return None
    book = _OSIS_BOOKS.get(parts[0])
    if not book:
        return None
    try:
        return (book, int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return None


def parse_devotional_refs(raw_osis):
    """Return (book, chapter, verse) from the first osisRef in raw_osis, or None."""
    m = re.search(r'<reference[^>]+osisRef="([^"]+)"', raw_osis)
    if not m:
        return None
    return parse_osis_ref(m.group(1))


_DICT_SKIP = frozenset([
    'strongshebrew', 'strongsgreek', 'morphgnt', 'oshb', 'tsk',
])


def installed_dict_modules():
    """Return [(name, description)] for installed dictionary/encyclopedia modules.

    Deliberately not filtered by language. This used to keep only `en`/`eng`,
    which hid a dictionary the reader had gone to the Module Manager and
    installed on purpose — every French, Russian and Spanish one, in an app
    that ships a Spanish interface. Filtering to the *reading* language would
    be no better: it would hide Easton's from a reader of the Spanish Bibles,
    who can still want the entry for "Abraham".

    A dictionary in the wrong language simply has no entry for the word and
    contributes no tab, so the peek stays clean without the filter doing it.
    """
    result = []
    with _lock:
        for name in module_names():
            if name.lower() in _DICT_SKIP:
                continue
            if is_devotional_module(name):
                continue
            mod = mgr().getModule(name)
            if mod is None:
                continue
            t = str(mod.getType() or '')
            if 'Lexicon' not in t and 'Dict' not in t:
                continue
            desc = str(mod.getConfigEntry('Description') or name)
            result.append((name, desc))
    return result


# Pronouns Spanish attaches to the end of a verb, longest first so `selo`
# is stripped whole rather than leaving a stray `se`.
_ENCLITICS = ('selos', 'selas', 'melos', 'melas', 'noslo', 'nosla',
              'telos', 'telas', 'oslos', 'oslas',
              'selo', 'sela', 'melo', 'mela', 'telo', 'tela',
              'nos', 'les', 'las', 'los', 'os',
              'se', 'le', 'la', 'lo', 'me', 'te')


def _strip_accents(word):
    return ''.join(c for c in unicodedata.normalize('NFD', word)
                   if unicodedata.category(c) != 'Mn')


def _spanish_variants(w):
    """De-accented and enclitic-stripped forms of a lowercased word.

    The `+ 'r'` forms are for infinitives: `amarte` strips to `amar`, but
    `salvarnos` strips to `salva`, whose entry is the noun — the verb the
    reader is looking at is `salvar`.
    """
    out = []
    plain = _strip_accents(w)
    if plain != w:
        out.append(plain)
    for clitic in _ENCLITICS:
        if w.endswith(clitic) and len(w) > len(clitic) + 2:
            stem = w[:-len(clitic)]
            bare = _strip_accents(stem)
            for cand in (stem, bare, stem + 'r', bare + 'r'):
                if cand not in out:
                    out.append(cand)
            break
    return out


def _dict_candidates(word, lang=None):
    """Return lookup key variants: exact case forms first, then de-inflected singular forms."""
    exact, extra = _dict_candidate_tiers(word, lang)
    return exact + extra


def _dict_candidate_tiers(word, lang=None):
    """The same variants, split into (exact, de-inflected).

    Callers that rank several dictionaries against each other need to know
    which tier answered: a module holding the word as written is a better
    answer than one reached by guessing a stem.

    `lang` is the dictionary's own language, and it decides which
    de-inflection rules can apply at all. Without it the English plural strip
    runs against a Spanish lexicon, where dropping the `s` from `pues` lands
    on `pue` — a real but unrelated Spanish word, so the reader gets a
    confident entry for something they did not click. The rules are only
    sound within the language that motivated them.
    """
    w = word.lower()
    exact = []
    seen = set()
    for v in [word, word.upper(), word.capitalize(), word.lower(), word.title()]:
        if v not in seen:
            exact.append(v)
            seen.add(v)

    stems = []
    if lang != 'es':                     # English de-inflection
        if w.endswith('ies') and len(w) > 4:
            stems.append(w[:-3] + 'y')   # prophecies → prophecy
        if w.endswith('ves') and len(w) > 4:
            stems.append(w[:-3] + 'f')   # loaves → loaf
        if w.endswith('es') and len(w) > 4:
            stems.append(w[:-2])         # churches → church
        if w.endswith('s') and len(w) > 3 and not w.endswith('ss'):
            stems.append(w[:-1])         # sins → sin
        if w.endswith('ing') and len(w) > 5:
            stems.append(w[:-3])         # praying → pray
            stems.append(w[:-3] + 'e')   # loving → love
        if w.endswith('ed') and len(w) > 4:
            stems.append(w[:-2])         # prayed → pray
            stems.append(w[:-1])         # loved → love

    extra = []
    for s in stems:
        for v in [s.capitalize(), s.upper(), s]:
            if v not in seen:
                extra.append(v)
                seen.add(v)

    # Spanish, appended last so an English lookup still hits on its second
    # variant and pays nothing for these. Two things in the Reina-Valera
    # 1909 put a word out of a modern dictionary's reach, and between them
    # they account for 226 of the 324 misses measured over 3,979 distinct
    # words of it:
    #
    #   * its orthography predates 1959 — `dió`, `destituídos`, `aquéllos`
    #     carry accents modern Spanish drops, and `carcel` lacks one it now
    #     takes. Comparing without accents covers both directions at once.
    #   * it attaches pronouns to the verb — `alegróse`, `afirmóla`,
    #     `alcancélos`. The stem is a real word; the clitic is not.
    if lang in (None, 'es'):
        for v in _spanish_variants(w):
            if v not in seen:
                extra.append(v)
                extra.append(v.upper())
                seen.add(v)
    return exact, extra


def lookup_dict_word(module_name, word):
    """Look up word in a SWORD dictionary module. Returns raw HTML or '' on miss."""
    return lookup_dict_entry(module_name, word)[0]


def lookup_dict_entry(module_name, word):
    """As `lookup_dict_word`, but returns (html, exact).

    `exact` is True when the module held the word as written (in some case),
    False when only a de-inflected or de-accented guess reached it. On a miss
    it is ('', False).
    """
    lang = module_language(module_name)
    exact_variants, _extra = _dict_candidate_tiers(word, lang)
    exact_keys = {v.lower() for v in exact_variants}
    with _lock:
        # Fresh SWMgr per call: a failed setKeyText corrupts the module's key
        # state and prevents subsequent lookups in the same module object.
        try:
            fresh_mgr = Sword.SWMgr()
        except Exception:
            _sword_log.exception('SWMgr init failed in lookup_dict_word')
            return '', False
        mod = fresh_mgr.getModule(module_name)
        if mod is None:
            return '', False
        for variant in _dict_candidates(word, lang):
            try:
                mod.setKeyText(variant)
                actual = str(mod.getKeyText()).strip()
                # getRawEntry() called unconditionally: it clears SWORD's internal
                # error state after a failed setKeyText, allowing subsequent variants
                # (e.g. 'CHRIST' after 'Christ' fails) to reposition correctly.
                text = str(mod.getRawEntry()).strip()
                if actual.lower() == variant.lower() and text:
                    return text, variant.lower() in exact_keys
            except Exception:
                pass
    return '', False


def load_devotional(module_name, date_obj=None):
    """Load a devotional entry for date_obj (today if None). Returns HTML string."""
    from datetime import date as _date
    if date_obj is None:
        date_obj = _date.today()
    fmts = _devotional_keys(date_obj)
    with _lock:
        # Fresh SWMgr per call: see get_devotional_raw for the same bug.
        try:
            fresh_mgr = Sword.SWMgr()
        except Exception:
            _sword_log.exception('SWMgr init failed in load_devotional')
            return ''
        mod = fresh_mgr.getModule(module_name)
        if mod is None:
            return ''
        for fmt in fmts:
            try:
                mod.setKeyText(fmt)
                text = str(mod.renderText()).strip()
                if len(text) > 20 and _devotional_key_is(mod.getKeyText(),
                                                         date_obj):
                    return text
            except Exception:
                pass
    return ''


# ── Module manager ────────────────────────────────────────────────────────────

def _shadow_path():
    """Find the locally cached CrossWire module list directory.

    SWORD stores the remote catalogue in a timestamp-named subdirectory
    of ~/.sword/InstallMgr/ (e.g. 20081216195754/) rather than the
    RemoteSources/CrossWire/ path used by older versions.
    """
    base = os.path.expanduser('~/.sword/InstallMgr')
    if not os.path.isdir(base):
        return None

    candidates = []
    for d in os.listdir(base):
        full = os.path.join(base, d)
        mods_d = os.path.join(full, 'mods.d')
        if os.path.isdir(mods_d) and _TS_DIR_RE.match(d):
            confs = [f for f in os.listdir(mods_d) if f.endswith('.conf')]
            if confs:
                candidates.append((d, full))

    if candidates:
        candidates.sort(reverse=True)  # most recent timestamp first
        return candidates[0][1]
    return None


_SWORD_PATH = os.path.expanduser('~/.sword')


def _parse_conf_lines(raw_lines):
    """Parse SWORD .conf line strings (no file I/O) → dict of fields.

    Accepts raw lines from a file or from zip bytes; folds `\\`
    continuations the same way SWORD does.
    """
    info = {}

    # SWORD .conf permits `\` at end of line for continuation — join them up.
    lines = []
    pending = ''
    for raw in raw_lines:
        s = raw.rstrip('\n').rstrip('\r')
        if s.endswith('\\'):
            pending += s[:-1]
            continue
        if pending:
            s = pending + s
            pending = ''
        lines.append(s)
    if pending:
        lines.append(pending)

    for line in lines:
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            info['name'] = line[1:-1]
        elif '=' in line:
            key, _, val = line.partition('=')
            k = key.strip().lower()
            v = val.strip()
            if k == 'description':
                info['description'] = v
            elif k == 'category':
                info['category'] = v
            elif k == 'lcsh':
                info['lcsh'] = v
            elif k == 'moddrv':
                info['moddrv'] = v
            elif k == 'datapath':
                info['datapath'] = v
            elif k == 'lang':
                info['lang'] = v
            elif k.startswith('history_'):
                # What each version changed, in its makers' words.
                info.setdefault('history', {})[k[len('history_'):]] = v
            elif k == 'version':
                info['version'] = v
            elif k in ('about', 'copyright', 'textsource'):
                # What the publisher says of the module, for its details.
                info[k] = _conf_text(v)
            elif k == 'distributionlicense':
                info['license'] = v
            elif k == 'installsize':
                info['size'] = v
            elif k == 'cipherkey':
                # Present-but-empty means the module is locked and needs a
                # key; we keep the value (possibly '') and use presence as
                # the "is encrypted" signal.
                info['cipherkey'] = v
            elif k == 'feature':
                info.setdefault('features', set()).add(v)
            elif k == 'collection':
                # Scriptura's own key, which SWORD ignores: the group a
                # module is offered in ("Classics").
                info['collection'] = v
    return info


def _parse_conf(path):
    """Return dict of name/description/type from a SWORD .conf file."""
    try:
        # utf-8-sig strips a leading BOM that would otherwise break the
        # `[Module]` header detection on the first line.
        with open(path, encoding='utf-8-sig', errors='replace') as f:
            raw_lines = f.readlines()
    except OSError:
        return {}
    return _parse_conf_lines(raw_lines)


def installed_module_metadata(name):
    """Catalogue-shaped metadata from the installed module's own conf.

    Keep sideloaded books, and books missing from a stale catalogue, visible
    with their collection and source attribution even while offline.
    """
    with _lock:
        mod = mgr().getModule(name)
        if mod is None:
            return None
        info = _parse_conf_lines(
            [f'[{name}]'] + [f'{k}={v}' for k, v in mod.getConfigMap().items()])
        return {
            **info, 'name': name, 'type': str(mod.getType()),
            'lang': info.get('lang', ''), 'features': info.get('features', set()),
            'locked': 'cipherkey' in info, 'installed': True,
        }


# Parsed catalogue cache: (shadow_path, [module dicts sans 'installed']).
# Each Refresh writes a brand-new timestamped shadow dir, so keying on the
# path self-invalidates; the volatile 'installed' flag is stamped fresh on
# every call. Parsing 425 .conf files costs ~190 ms — was paid on every
# Module Manager open.
_catalog_cache = None


def list_available_modules():
    """Read available modules by parsing .conf files from the local shadow
    (cached per shadow dir — see _catalog_cache above)."""
    global _catalog_cache
    path = _shadow_path()
    if not path:
        raise FileNotFoundError('No module list cached yet — click Refresh first.')
    with _lock:
        cached = _catalog_cache
    if cached is not None and cached[0] == path:
        installed = set(module_names())
        return [{**m, 'installed': m['name'] in installed}
                for m in cached[1]]
    mods_d = os.path.join(path, 'mods.d')
    installed = set(module_names())
    result = []
    for filename in os.listdir(mods_d):
        if not filename.endswith('.conf'):
            continue
        info = _parse_conf(os.path.join(mods_d, filename))
        name = info.get('name')
        if name:
            # Infer category if missing
            cat = info.get('category', '')
            lcsh = info.get('lcsh', '')
            drv = info.get('moddrv', '')

            if not cat:
                # The module *driver* is the authoritative signal — it
                # distinguishes texts / commentaries / dictionaries reliably,
                # whereas LCSH subject strings like "Bible--Dictionaries" trip
                # up a naive "Bible in lcsh" test (Easton, Nave, Torrey are
                # dictionaries/indexes, not Bibles). So classify by driver
                # first, then fall back to LCSH only when the driver is unknown.
                is_devotional = (
                    'DailyDevotion' in info.get('features', set())
                    or 'Devotional' in lcsh
                    or 'Daily Devotional' in info.get('description', ''))
                if drv in ('RawText', 'zText', 'OldzText', 'RawText4', 'zText4'):
                    cat = 'Biblical Texts'
                elif drv in ('RawCom', 'zCom', 'RawCom4', 'zCom4', 'RawFiles'):
                    cat = 'Commentaries'
                elif drv in ('RawLD', 'zLD', 'RawLD4', 'OldzLD'):
                    # The LD driver backs both dictionaries and the date-keyed
                    # daily devotionals — split them by the devotional signal.
                    cat = 'Daily Devotional' if is_devotional \
                        else 'Lexicons / Dictionaries'
                elif drv in ('RawGenBook', 'zGenBook'):
                    cat = 'Generic Books'
                elif 'Commentary' in lcsh:
                    cat = 'Commentaries'
                elif 'Lexicon' in lcsh or 'Dictionary' in lcsh:
                    cat = 'Lexicons / Dictionaries'
                elif is_devotional:
                    cat = 'Daily Devotional'
                elif 'Bible' in lcsh:
                    cat = 'Biblical Texts'
                else:
                    cat = 'Generic Books'

            # Standardize common spellings of the Bible-text category, without
            # catching "Bible Dictionary"-style categories.
            if cat in ('Bible', 'Bibles', 'Bible Texts', 'Biblical Text'):
                cat = 'Biblical Texts'

            result.append({
                'name': name,
                'description': info.get('description', ''),
                'type': cat,
                'lang': info.get('lang', ''),
                'features': info.get('features', set()),
                'license': info.get('license', ''),
                'size': info.get('size', ''),
                'version': info.get('version', ''),
                'history': info.get('history', {}),
                'locked': 'cipherkey' in info,
                'collection': info.get('collection', ''),
                'about': info.get('about', ''),
                'copyright': info.get('copyright', ''),
                'textsource': info.get('textsource', ''),
            })
    result.sort(key=lambda m: m['name'].lower())
    with _lock:
        _catalog_cache = (path, result)
    return [{**m, 'installed': m['name'] in installed} for m in result]


def catalog_timestamp():
    """When the cached CrossWire catalogue was downloaded, or None.

    The catalogue lives in a 14-digit timestamp-named shadow dir (see
    `_shadow_path`), so the directory name is the download time."""
    from datetime import datetime
    path = _shadow_path()
    if not path:
        return None
    try:
        return datetime.strptime(os.path.basename(path), '%Y%m%d%H%M%S')
    except ValueError:
        return None


# CrossWire serves one tree over both HTTPS and FTP, from the same host.
# The two daemons fail independently — in July 2026 the web server went
# down for a day while FTP stayed up — so a fetch that cannot reach HTTPS
# retries over FTP rather than failing the refresh or the install.
_CROSSWIRE_HTTPS = 'https://crosswire.org/ftpmirror/pub/sword'
_CROSSWIRE_FTP = 'ftp://ftp.crosswire.org/pub/sword'

# CrossWire serves several repositories out of that one tree. `raw` is the
# released one and supplies all but a handful of the app's modules. The
# Lockman Foundation's is the second one read here: it carries the NASB and,
# the reason it is read at all, the only two mainstream modern Spanish
# translations anyone is permitted to hand out — LBLA and NBLA. Every Spanish
# Bible in the released repository is a Reina-Valera descendant.
#
# The two differ in shape, not just in address. The released repository
# publishes each module as one zip under packages/rawzip/; Lockman's publishes
# no zips at all, only the mods.d/ and modules/ trees, so a module from it is
# installed file by file (see _install_raw_module).
_RELEASED_SOURCE = 'raw'
_LOCKMAN_SOURCE = 'lockmanraw'

# Ordered: the released repository wins a name collision, so a module that
# appears in both is installed the ordinary way.
_CATALOGUE_SOURCES = (_RELEASED_SOURCE, _LOCKMAN_SOURCE)

# Which modules came from a source other than the released one, written
# beside each refresh's confs. Without it an install has no way to know that
# a module needs the file-by-file path, and would fetch a zip that is not
# there.
_SOURCES_FILE = 'sources.json'

# Both of those daemons run on one machine, so neither survives the host
# itself going away — which is what happened for nine hours on 26 July
# 2026, and three times before that since March. This mirror is the last
# resort: an independent copy of the modules CrossWire's own licence terms
# allow anyone to redistribute, built by tools/build-sword-mirror.py.
#
# It is deliberately a subset. About a fifth of the CrossWire repository is
# licensed to CrossWire alone, so a fetch for one of those modules gets a
# 404 here and must fail with an explanation rather than a bare HTTP error.
# Release assets are a flat namespace, hence the basename mapping.
_MIRROR_BASE = ('https://github.com/andresmessina-SDG/scriptura-sword-mirror'
                '/releases/download/current')

# Modules Scriptura builds itself, served from its own release. The first is
# the Spanish dictionary: there is no Spanish Bible dictionary anywhere — all
# 168 that CrossWire and its friends distribute are English, French, Russian
# or Portuguese — and the app teaches double-clicking a word as one of its
# three launch hints, a gesture that for a reader of the Spanish Bibles did
# nothing at all.
#
# This is a repository in its own right, not a tier of the mirror: the mirror
# is a copy of somebody else's modules and answers a CrossWire outage, while
# these exist nowhere else and are the only copy there is. Mixing them would
# make "what the mirror holds" mean two different things.
_SCRIPTURA_SOURCE = 'scriptura'
_SCRIPTURA_BASE = ('https://github.com/andresmessina-SDG/scriptura'
                   '/releases/download/sword-modules')


class NotMirrored(RuntimeError):
    """CrossWire is unreachable and the module's licence keeps it off the
    mirror, so there is nowhere else to fetch it from."""


class NotInCatalogue(RuntimeError):
    """The cached module list has no conf for the module being installed."""


class BadModule(ValueError):
    """A zip or conf that is not a module this app will install: not a zip,
    no conf, or a path that would land outside ~/.sword."""


def _reachable(host, port, timeout=5):
    """Whether a TCP connection to host:port opens within `timeout`.

    Separates "the server is down" from "this download is slow", which
    urlopen cannot: its timeout covers the whole transfer, so a dead web
    server would otherwise burn the entire download budget — two minutes
    on an install — before the FTP retry even starts.
    """
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _fetch_mirror(path, timeout):
    """Download `path` from Scriptura's mirror of the redistributable subset."""
    import urllib.error
    import urllib.request

    _sword_log.info('CrossWire unreachable — falling back to mirror')
    url = f'{_MIRROR_BASE}/{os.path.basename(path)}'
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return transfer.read(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotMirrored(
                'CrossWire is unreachable, and this module is not in the '
                'backup mirror — its licence only permits CrossWire to '
                'distribute it. Please try again when CrossWire is back.'
            ) from exc
        raise


def _fetch_scriptura(name, timeout):
    """Download one file from Scriptura's own module release.

    No fallback tier: unlike a CrossWire module there is no second host that
    has this, so a failure here is a failure, and saying so beats retrying
    somewhere it was never published.
    """
    import urllib.request

    url = f'{_SCRIPTURA_BASE}/{name}'
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        blob = transfer.read(resp)
    # Checked against the sums published beside it, when there are some.
    want = (transfer.published_sums(url) or {}).get(name)
    if want and transfer.sha256_of(blob) != want:
        raise transfer.Damaged(f'{name} does not match its published '
                               'checksum')
    return blob


# The mirror's manifest: the SHA-256 of every module it holds and of the
# catalogue, fetched the first time a download needs checking.
_manifest = None


def _mirror_manifest(fresh=False):
    """{'modules': {name: entry}, 'catalogue': hex}, or {} when it cannot be
    read (then nothing can be checked, and nothing is refused for it).
    `fresh` reads it again: the mirror is rebuilt weekly, and a manifest
    kept from earlier in a long session would refuse the new copies."""
    global _manifest
    if _manifest is None or fresh:
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(f'{_MIRROR_BASE}/manifest.json',
                                        timeout=30) as resp:
                data = json.load(resp)
            _manifest = {'modules': {e['module']: e
                                     for e in data.get('modules', [])},
                         'catalogue': data.get('catalogue_sha256', '')}
        except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
            _sword_log.info('mirror manifest unreadable: %s', exc)
            return {}
    return _manifest


def _catalogue_version(name):
    """The version the cached catalogue gives `name`, or ''."""
    shadow = _shadow_path()
    if not shadow:
        return ''
    return _parse_conf(os.path.join(shadow, 'mods.d',
                                    f'{name.lower()}.conf')).get('version', '')


def _module_zip_ok(name, blob, tier):
    """Whether a module zip that came over `tier` ('ftp' or 'mirror')
    matches the mirror's manifest. The mirror's own copy must. CrossWire's
    FTP copy (plain text, open to change on the way) must when the manifest
    has the same version: CrossWire's zips are byte for byte the mirror's
    then (11 of 11 measured, 2026-09-26). A module the mirror does not hold
    (its licence forbids it) has nothing to be checked against."""
    digest = transfer.sha256_of(blob)
    for fresh in (False, True):
        entry = _mirror_manifest(fresh).get('modules', {}).get(name)
        if entry is None:
            return True
        if tier == 'ftp' and entry.get('version') != _catalogue_version(name):
            return True
        if digest == entry.get('sha256'):
            return True
    return False


def _catalogue_ok(blob, tier):
    """The mirror's copy of the released catalogue must match its
    manifest; CrossWire's changes whenever any module does, so it cannot be
    held to a weekly manifest."""
    if tier != 'mirror':
        return True
    digest = transfer.sha256_of(blob)
    for fresh in (False, True):
        want = _mirror_manifest(fresh).get('catalogue')
        if not want or digest == want:
            return True
    return False


def _fetch_crosswire(path, timeout, check=None):
    """Download `path`; CrossWire over HTTPS, then FTP, then our mirror.

    `check(blob, tier)` vets what came over FTP or from the mirror: an FTP
    copy that fails it is dropped for the mirror's; a mirror copy that fails
    it is refused. Over HTTPS the connection itself is checked."""
    # Lazy: pulls in http/ssl/email (~40 ms) — only needed for downloads.
    import urllib.error
    import urllib.request

    if _reachable('crosswire.org', 443):
        try:
            with urllib.request.urlopen(
                    f'{_CROSSWIRE_HTTPS}/{path}', timeout=timeout) as resp:
                return transfer.read(resp)
        except urllib.error.HTTPError:
            # The web server answered: a 404 means the file is genuinely
            # not there, and FTP would say the same. Report it as-is.
            raise
        except urllib.error.URLError as exc:
            _sword_log.info('CrossWire HTTPS failed (%s) — trying FTP',
                            exc.reason)
    else:
        _sword_log.info('CrossWire web server not answering — using FTP')

    # Probe FTP for the same reason HTTPS is probed: both daemons are on
    # one host, so when that host is gone this connect would otherwise sit
    # burning the caller's whole timeout before the mirror is ever tried.
    if _reachable('ftp.crosswire.org', 21):
        try:
            with urllib.request.urlopen(
                    f'{_CROSSWIRE_FTP}/{path}', timeout=timeout) as resp:
                blob = transfer.read(resp)
            if check is None or check(blob, 'ftp'):
                return blob
            _sword_log.warning('%s over FTP does not match the mirror\'s '
                               'checksum — using the mirror', path)
        except (urllib.error.URLError, OSError) as exc:
            _sword_log.info('CrossWire FTP failed (%s) — trying mirror', exc)
    else:
        _sword_log.info('CrossWire FTP not answering — trying mirror')

    blob = _fetch_mirror(path, timeout)
    if check is not None and not check(blob, 'mirror'):
        raise transfer.Damaged(f'{os.path.basename(path)} from the mirror '
                               'does not match its checksum')
    return blob


def refresh_source():
    """Download the CrossWire module catalogues and store in a new shadow dir.

    Every source's confs land in one mods.d, because that is what the rest of
    the app reads and a module's source is not something a reader should have
    to think about. Only the released repository is required: a second one
    that cannot be reached leaves the refresh with a slightly shorter list
    rather than failing it, since losing LBLA is not a reason to lose the
    other four hundred modules.
    """
    from datetime import datetime
    data = _fetch_crosswire(f'{_RELEASED_SOURCE}/mods.d.tar.gz', 60,
                            check=_catalogue_ok)

    ts = datetime.now().strftime('%Y%m%d%H%M%S')
    base = os.path.expanduser('~/.sword/InstallMgr')
    mods_d = os.path.join(base, ts, 'mods.d')
    os.makedirs(mods_d, exist_ok=True)

    _extract_catalogue(data, mods_d)
    sources = {}
    for source in _CATALOGUE_SOURCES[1:]:
        try:
            blob = _fetch_crosswire(f'{source}/mods.d.tar.gz', 60)
            # Unpacking is inside the guard too: a truncated or corrupt
            # archive is exactly as survivable as a failed download, and
            # leaving it outside would fail the whole refresh after the
            # released catalogue had already landed.
            for name in _extract_catalogue(blob, mods_d, skip_existing=True):
                sources[name] = source
        except Exception as exc:            # network, HTTP, or a bad archive
            _sword_log.warning('Could not read the %s catalogue: %s',
                               source, exc)

    # Ours last, and guarded the same way: a reader whose network reached
    # CrossWire but not GitHub keeps the four hundred modules they just
    # catalogued rather than losing the refresh over our own handful.
    try:
        blob = _fetch_scriptura('mods.d.tar.gz', 60)
        for name in _extract_catalogue(blob, mods_d, skip_existing=True):
            sources[name] = _SCRIPTURA_SOURCE
    except Exception as exc:
        _sword_log.warning('Could not read the Scriptura catalogue: %s', exc)

    sources_path = os.path.join(base, ts, _SOURCES_FILE)
    tmp_sources = sources_path + '.tmp'
    with open(tmp_sources, 'w', encoding='utf-8') as fh:
        json.dump(sources, fh)
    os.replace(tmp_sources, sources_path)

    # Prune superseded shadow dirs — every refresh creates a fresh
    # timestamp dir and _shadow_path only ever reads the newest, so old
    # ones would otherwise accumulate a few MB of .conf trees forever.
    for d in os.listdir(base):
        if d != ts and _TS_DIR_RE.match(d):
            shutil.rmtree(os.path.join(base, d), ignore_errors=True)


def _extract_catalogue(data, mods_d, skip_existing=False):
    """Unpack a repository's mods.d.tar.gz into `mods_d`.

    Returns the module names written. `skip_existing` leaves a conf already
    on disk alone, which is how the released repository wins a name
    collision — the alternative is a module listed from one repository and
    fetched from another.
    """
    written = []
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for member in tar.getmembers():
            # A regular file only: Python before 3.14 writes a link member
            # as a link, and a conf written later would follow it out.
            if not member.name.endswith('.conf') or not member.isfile():
                continue
            member.name = os.path.basename(member.name)
            target = os.path.join(mods_d, member.name)
            if skip_existing and os.path.exists(target):
                continue
            tar.extract(member, mods_d)
            name = _parse_conf(target).get('name')
            if name:
                written.append(name)
    return written


def catalogue_has(module_name):
    """Whether the cached module list knows this module at all.

    A profile's catalogue is a snapshot, and one taken before a module was
    published has no row for it. `install_module` then finds no source
    recorded, falls back to the released CrossWire repository — where a
    module Scriptura publishes itself has never been — and fails with a 404
    for something that exists and is installable. Every profile older than a
    new module is in that state, and nothing ages the catalogue out on its
    own, so the caller has to ask.
    """
    path = _shadow_path()
    if not path:
        return False
    mods_d = os.path.join(path, 'mods.d')
    if os.path.isfile(os.path.join(mods_d, f'{module_name.lower()}.conf')):
        return True
    # CrossWire names its confs in lower case, but nothing enforces it.
    try:
        wanted = f'{module_name.lower()}.conf'
        return any(f.lower() == wanted for f in os.listdir(mods_d))
    except OSError:
        return False


def _module_source(module_name):
    """Which repository a catalogued module came from, or None for the
    released one (whose modules are the ordinary zip install)."""
    path = _shadow_path()
    if not path:
        return None
    try:
        with open(os.path.join(path, _SOURCES_FILE), encoding='utf-8') as fh:
            return json.load(fh).get(module_name)
    except (OSError, ValueError):
        # No file, or an unreadable one: every module is from the released
        # repository. That is the state every shadow dir written before this
        # existed is in, and the right answer for all of them.
        return None


def install_module(module_name):
    """Download a module and install it into ~/.sword/."""
    source = _module_source(module_name)
    if source == _SCRIPTURA_SOURCE:
        _extract_module_zip(_fetch_scriptura(f'{module_name}.zip', 300))
        return
    if source is not None:
        _install_raw_module(module_name, source)
        return
    _extract_module_zip(_fetch_crosswire(
        f'packages/rawzip/{module_name}.zip', 120,
        check=lambda blob, tier: _module_zip_ok(module_name, blob, tier)))


def _extract_module_zip(data):
    """Install every module in a downloaded module zip into ~/.sword/."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        _install_zip(zf)


# Dictionary and general-book drivers read DataPath as a file prefix
# (`…/easton/easton` names easton.dat, easton.idx…), not as a directory.
_PREFIX_DRIVERS = frozenset(
    {'RawLD', 'RawLD4', 'zLD', 'OldzLD', 'RawGenBook', 'zGenBook'})


def _module_files(info):
    """(directory, prefix) holding a module's data, relative to ~/.sword.

    `prefix` is None for texts and commentaries, whose DataPath is the
    directory. For a dictionary or a general book it is the file-name stem.
    Either way the directory is the module's: dictionaries keep more there
    than their stem names (Strong's `strongs.doc`, FreDAW's `images/`). The
    stem matters only if another module shares the directory (see
    _dir_shared). Raises ValueError where _module_data_dir does."""
    rel = _module_data_dir(info)
    if not rel:
        return '', None
    if info.get('moddrv') in _PREFIX_DRIVERS:
        return os.path.dirname(rel), os.path.basename(rel)
    return rel, None


def _owns(dir_rel, path):
    """Whether `path`, relative to ~/.sword, lies in a module's directory."""
    return bool(dir_rel) and path.startswith(dir_rel + '/')


def _dir_shared(dir_rel, module_name):
    """Whether another installed module keeps its data in `dir_rel` too.

    Not something CrossWire does, but nothing forbids two dictionaries one
    directory, and deleting or swapping the whole directory would take the
    neighbour with it."""
    mods_d = os.path.join(_SWORD_PATH, 'mods.d')
    try:
        confs = [f for f in os.listdir(mods_d) if f.endswith('.conf')]
    except OSError:
        return False
    for f in confs:
        info = _parse_conf(os.path.join(mods_d, f))
        if info.get('name', '').lower() == module_name.lower():
            continue
        try:
            if _module_files(info)[0] == dir_rel:
                return True
        except ValueError:
            continue
    return False


def _zip_path(member):
    """A zip member's name relative to the archive root (no leading `./`)."""
    name = member.filename
    while name.startswith('./'):
        name = name[2:]
    return name


def _drop_index(module_name):
    """Delete a module's search index, so the next search rebuilds it from
    the text now on disk. An index outlives an update otherwise: its schema
    version is all _index_is_valid checks, and it would go on finding the
    words the old version had."""
    try:
        os.remove(_get_index_path(module_name))
    except FileNotFoundError:
        pass
    except OSError:
        _sword_log.warning('could not delete the search index of %s',
                           module_name)


def _new_staging():
    """A fresh staging directory inside ~/.sword, so moving out of it is a
    rename on the same file system.

    One more than an hour old is a leftover from a process killed
    mid-install, which nothing else would ever delete. A younger one may be
    another install's, still unpacking (the welcome screen installs on its
    own thread), and is left alone."""
    os.makedirs(_SWORD_PATH, exist_ok=True)
    stale = time.time() - 3600
    for entry in os.listdir(_SWORD_PATH):
        path = os.path.join(_SWORD_PATH, entry)
        try:
            old = entry.startswith('.install-') and \
                os.path.getmtime(path) < stale
        except OSError:
            continue
        if old:
            shutil.rmtree(path, ignore_errors=True)
    return tempfile.mkdtemp(prefix='.install-', dir=_SWORD_PATH)


def _swap_data(staging, name, dir_rel, prefix):
    """Move one module's staged data over its installed data."""
    src = os.path.join(staging, dir_rel)
    dst = os.path.join(_SWORD_PATH, dir_rel)
    if not os.path.isdir(src):
        return              # a conf-only zip: the data on disk stays
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if prefix is None or not _dir_shared(dir_rel, name):
        # Renames, not copies: the old directory steps aside, the new one
        # steps in, and only then is the old one deleted. Files the new
        # version dropped go with it.
        old = dst + '.old'
        shutil.rmtree(old, ignore_errors=True)
        if os.path.lexists(dst):
            os.rename(dst, old)
        os.rename(src, dst)
        shutil.rmtree(old, ignore_errors=True)
        return
    # A shared directory: only this module's stem files are swapped, the
    # neighbour's stay; anything else staged goes in with the loose files.
    new = {f for f in os.listdir(src) if f.startswith(prefix + '.')}
    os.makedirs(dst, exist_ok=True)
    for f in new:
        os.replace(os.path.join(src, f), os.path.join(dst, f))
    for f in os.listdir(dst):
        if f.startswith(prefix + '.') and f not in new:
            os.remove(os.path.join(dst, f))


def _commit(staging, modules, loose=False):
    """Move staged modules into ~/.sword: data first, each conf last.

    `modules` is [(name, conf_rel, dir_rel, prefix)]. SWORD sees a module
    once its conf is in mods.d, so by the time the conf lands every file it
    names is already in place. `loose` also moves any other staged file
    (a downloaded zip is installed whole, as it always was)."""
    for name, _conf, dir_rel, prefix in modules:
        if dir_rel:
            _swap_data(staging, name, dir_rel, prefix)
    if loose or any(prefix for *_rest, prefix in modules):
        for root, _dirs, files in os.walk(staging):
            for f in files:
                src = os.path.join(root, f)
                rel = os.path.relpath(src, staging)
                if rel.split(os.sep)[0] == 'mods.d':
                    continue
                dst = os.path.join(_SWORD_PATH, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.replace(src, dst)
    for name, conf_rel, _dir, _prefix in modules:
        dst = os.path.join(_SWORD_PATH, conf_rel)
        # A published conf carries an empty CipherKey=; the reader's key lives
        # only in the installed one. Replacing it lost the key, and an updated
        # locked module came back scrambled.
        key = _parse_conf(dst).get('cipherkey', '') \
            if os.path.exists(dst) else ''
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(os.path.join(staging, conf_rel), dst)
        if key and not _parse_conf(dst).get('cipherkey'):
            _write_cipher_key(name, key)
        _drop_index(name)


def _install_zip(zf, names=None, cipher_keys=None):
    """Install modules from an open module zip: whole, or not at all.

    Everything is extracted into a staging directory first, so a damaged
    archive or a disk that fills halfway leaves the installed module as it
    was. Every DataPath is checked before anything is written, so one bad
    conf refuses the whole zip.

    `names` None installs everything in the zip (the download path). A set
    installs only those modules' confs and data files, as a sideload picks
    from a multi-module zip. `cipher_keys` is an optional {name: key} map
    written into each installed conf.
    """
    infos = zf.infolist()
    modules = []
    for cm in _zip_conf_members(infos):
        info = _parse_conf_lines(
            zf.read(cm.filename).decode('utf-8-sig',
                                        errors='replace').splitlines())
        name = info.get('name')
        if not name or (names is not None and name not in names):
            continue
        # The name becomes a file name (mods.d/<name>.conf, its index), so
        # one with a separator in it could reach outside the library.
        if '/' in name or '\\' in name or name.startswith('.'):
            raise BadModule(f'Unsafe module name: {name}')
        dir_rel, prefix = _module_files(info)
        modules.append((name, _zip_path(cm), dir_rel, prefix))

    transfer.ensure_space(_SWORD_PATH, sum(
        i.file_size for i in infos if not i.is_dir()))
    staging = _new_staging()
    try:
        for member in infos:
            if member.is_dir():
                continue
            path = _zip_path(member)
            if names is None or any(
                    path == conf or _owns(d, path)
                    for _n, conf, d, _pre in modules):
                _safe_extract(zf, member, staging)
        _commit(staging, modules, loose=names is None)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    for name, key in (cipher_keys or {}).items():
        if key and any(name == m[0] for m in modules):
            _write_cipher_key(name, key)
    _reset()


_HREF_RE = re.compile(r'href="([^"?/][^"]*)"', re.I)


def _list_remote_dir(path, timeout=60):
    """Filenames in one directory of the CrossWire tree.

    A repository that publishes no zips has to be read a file at a time, and
    the only listing on offer is the web server's own index page. HTTPS only:
    the FTP daemon answers a directory with a different format entirely, and
    parsing that as HTML would yield an empty list, which reads as "the module
    has no files" rather than as the failure it is.

    Only plain filenames are returned — anything with a separator in it is
    dropped rather than sanitised, since a repository listing is not a place
    a path should ever need repairing.
    """
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(f'{_CROSSWIRE_HTTPS}/{path}/',
                                    timeout=timeout) as resp:
            page = resp.read().decode('utf-8', errors='replace')
    except (urllib.error.URLError, OSError) as exc:
        # The zip path answers an unreachable CrossWire with an explanation
        # and a mirror. There is no mirror for these modules — their licence
        # forbids one — so give the same explanation rather than letting a
        # socket error reach the reader as the whole story.
        raise NotMirrored(
            'CrossWire is unreachable, and this module has no backup mirror '
            '— its licence only permits CrossWire to distribute it. Please '
            'try again when CrossWire is back.') from exc
    entries = [n for n in _HREF_RE.findall(page) if n not in ('.', '..')]
    # Every module in this repository is a zText, whose data is six flat
    # files. A nested directory means a driver whose data this cannot fetch,
    # and quietly skipping it would install a module missing half of itself —
    # which reads on screen as a Bible with no text rather than as a failure.
    if any(n.endswith('/') for n in entries):
        raise RuntimeError(
            f'{path} has subdirectories; this installer only handles '
            'modules whose data is a flat directory.')
    return [n for n in entries if '/' not in n]


def _install_raw_module(module_name, source):
    """Install a module from a repository that publishes no zips.

    The conf is the one already fetched by the refresh, so the remote name of
    the file never has to be guessed; only the data files are listed and
    downloaded. Everything is pulled before anything is written, for the same
    reason the zip path holds the whole archive first: a fetch that dies
    halfway should leave no half-installed module behind.
    """
    shadow = _shadow_path()
    conf_src = os.path.join(shadow or '', 'mods.d',
                            f'{module_name.lower()}.conf')
    if not os.path.exists(conf_src):
        raise NotInCatalogue(
            f'{module_name} is not in the cached module list — '
            'click Refresh and try again.')

    info = _parse_conf(conf_src)
    data_dir, prefix = _module_files(info)   # raises if the path escapes
    if not data_dir:
        raise RuntimeError(f'{module_name} declares no DataPath.')

    names = _list_remote_dir(f'{source}/{data_dir}')
    if not names:
        raise RuntimeError(
            f'No files listed for {module_name} in the {source} repository.')
    blobs = [(n, _fetch_crosswire(f'{source}/{data_dir}/{n}', 120))
             for n in names]

    conf_rel = os.path.join('mods.d', f'{module_name.lower()}.conf')
    staging = _new_staging()
    try:
        target = os.path.join(staging, data_dir)
        os.makedirs(target, exist_ok=True)
        for name, blob in blobs:
            with open(os.path.join(target, name), 'wb') as fh:
                fh.write(blob)
        os.makedirs(os.path.join(staging, 'mods.d'), exist_ok=True)
        shutil.copyfile(conf_src, os.path.join(staging, conf_rel))
        _commit(staging, [(module_name, conf_rel, data_dir, prefix)])
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    _reset()


def _module_data_dir(info):
    """DataPath from a parsed .conf, relative to ~/.sword, or '' if unset.

    Raises ValueError when the path escapes the sword root. `DataPath` is
    written by whoever built the module, so on the sideload path it is
    attacker-controlled; it is joined onto _SWORD_PATH by three callers, one
    of which deletes the result. `lstrip('./')` is not a guard — it strips a
    character set, so it neutralises a *leading* `..` by accident while
    `modules/../../../x` passes straight through.
    """
    raw = info.get('datapath', '').strip().rstrip('/')
    if not raw:
        return ''
    root = os.path.realpath(_SWORD_PATH)
    full = os.path.realpath(os.path.join(root, raw))
    if full == root or not full.startswith(root + os.sep):
        raise BadModule(f'DataPath escapes the SWORD directory: {raw}')
    return os.path.relpath(full, root)


def remove_module(module_name):
    """Delete module conf and data files from ~/.sword/."""
    conf = os.path.join(_SWORD_PATH, 'mods.d', f'{module_name.lower()}.conf')
    if not os.path.exists(conf):
        # Check if it's a system-installed module we can't touch
        sys_conf = os.path.join('/usr/share/sword/mods.d', f'{module_name.lower()}.conf')
        if os.path.exists(sys_conf):
            raise RuntimeError(f'{module_name} is a system-installed module and cannot be removed here.')
        raise RuntimeError(f'Module conf not found: {conf}')
    info = _parse_conf(conf)
    dir_rel, prefix = _module_files(info)
    full = os.path.join(_SWORD_PATH, dir_rel)
    # A dictionary's or general book's DataPath is a file stem inside its
    # directory. Looking for a directory named by the whole DataPath found
    # none, and every data file stayed on disk after the module was removed.
    if dir_rel and os.path.isdir(full):
        if prefix is None or not _dir_shared(dir_rel, module_name):
            shutil.rmtree(full)
        else:
            for f in os.listdir(full):
                if f.startswith(prefix + '.'):
                    os.remove(os.path.join(full, f))
    os.remove(conf)

    _drop_index(module_name)
    _reset()


# ── Module sideload (import from local .zip) ───────────────────────────────────

def _category_from_info(info):
    """Friendly category label for a parsed .conf (preview display)."""
    cat = info.get('category', '')
    if cat:
        return 'Biblical Texts' if ('Bible' in cat and 'Texts' not in cat) else cat
    lcsh = info.get('lcsh', '')
    drv = info.get('moddrv', '')
    if 'Bible' in lcsh:
        return 'Commentaries' if 'Commentary' in lcsh else 'Biblical Texts'
    if 'Lexicon' in lcsh or 'Dictionary' in lcsh:
        return 'Lexicons / Dictionaries'
    if drv in ('RawText', 'zText', 'OldzText'):
        return 'Biblical Texts'
    if drv in ('RawCom', 'zCom'):
        return 'Commentaries'
    if drv in ('RawLD', 'RawLD4', 'zLD'):
        return 'Lexicons / Dictionaries'
    if 'Daily Devotional' in info.get('description', ''):
        return 'Daily Devotional'
    return 'Generic Books'


def _zip_conf_members(infos):
    """Yield ZipInfo entries that are SWORD module confs (mods.d/*.conf)."""
    for i in infos:
        if i.is_dir():
            continue
        if 'mods.d' in i.filename.split('/') and i.filename.lower().endswith('.conf'):
            yield i


def cmp_version(a, b):
    """Compare two SWORD version strings. Returns -1, 0, or 1.

    Compares dotted numeric components (1.10 > 1.9); falls back to a
    plain string compare when a component isn't numeric.
    """
    def parts(v):
        out = []
        for chunk in str(v).split('.'):
            out.append((0, int(chunk)) if chunk.isdigit() else (1, chunk))
        return out
    pa, pb = parts(a), parts(b)
    if pa == pb:
        return 0
    return -1 if pa < pb else 1


def installed_version(module_name):
    """Return the Version= of an installed module, or '' if unknown."""
    conf = os.path.join(_SWORD_PATH, 'mods.d', f'{module_name.lower()}.conf')
    if not os.path.exists(conf):
        return ''
    return _parse_conf(conf).get('version', '')


def newest_history(mod):
    """What the catalogue's version of `mod` changed, in its makers' words:
    its own version's History line, else the newest one; '' with none."""
    history = mod.get('history') or {}
    if not history:
        return ''
    version = mod.get('version', '')
    if version in history:
        return history[version]
    newest = max(history, key=functools.cmp_to_key(cmp_version))
    return history[newest]


def available_updates():
    """Installed modules whose catalogue Version is newer than the
    installed one: [(catalogue_entry, installed_version)]. Empty when no
    catalogue is cached — updates are a catalogue-derived notion."""
    try:
        catalogue = list_available_modules()
    except FileNotFoundError:
        return []
    out = []
    for m in catalogue:
        if not (m['installed'] and m.get('version')):
            continue
        cur = installed_version(m['name'])
        if cur and cmp_version(m['version'], cur) > 0:
            out.append((m, cur))
    return out


def can_remove_module(module_name):
    """True if the module lives in the user's ~/.sword and can be deleted.

    System modules (in /usr/share/sword) are read-only — `remove_module`
    refuses them — so the UI shouldn't offer removal for those.
    """
    return os.path.exists(
        os.path.join(_SWORD_PATH, 'mods.d', f'{module_name.lower()}.conf'))


def is_encrypted_module(module_name):
    """True if the installed module's conf declares a CipherKey line.

    Used to gate the wrong-cipher-key detection so non-encrypted modules
    (and valid non-Latin scripts) are never flagged.
    """
    for base in (_SWORD_PATH, '/usr/share/sword'):
        conf = os.path.join(base, 'mods.d', f'{module_name.lower()}.conf')
        if os.path.exists(conf):
            return 'cipherkey' in _parse_conf(conf)
    return False


def chapter_in_index(module_name, book, chapter):
    """True if any verse in the chapter physically exists in the module's
    index, independent of whether it decrypts.

    Lets the wrong-cipher-key check tell two empty-render cases apart: a
    compressed encrypted module with a bad key fails to decompress and
    returns nothing even though the data is there (index says yes), versus
    a genuine coverage gap (index says no).
    """
    with _lock:
        mod = mgr().getModule(module_name)
        if mod is None:
            return False
        mapped = mapped_chapter(module_name, book, chapter)
        if mapped:
            book, chapter = mapped
        try:
            vk = Sword.VerseKey()
            v11n = mod.getConfigEntry('Versification')
            if v11n:
                try:
                    vk.setVersificationSystem(v11n)
                except Exception:
                    pass
            vk.setText(f'{book} {chapter}:1')
            verse_max = vk.getVerseMax()
        except Exception:
            return False
        for v in range(1, verse_max + 1):
            try:
                vk.setVerse(v)
                if mod.hasEntry(vk):
                    return True
            except Exception:
                continue
    return False


def inspect_module_zip(zip_bytes):
    """Inspect a SWORD module .zip held in memory — no disk writes.

    Returns one dict per detected module:
      {name, description, type, lang, version, size, locked,
       installed, installed_version}
    Raises ValueError if the file is not a SWORD module zip.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise BadModule('That file is not a valid .zip archive.')

    installed = {n.lower() for n in module_names()}
    results = []
    with zf:
        infos = zf.infolist()
        conf_members = list(_zip_conf_members(infos))
        if not conf_members:
            raise BadModule(
                "This doesn't look like a SWORD module "
                '(no mods.d/*.conf inside).')
        for cm in conf_members:
            text = zf.read(cm.filename).decode('utf-8-sig', errors='replace')
            info = _parse_conf_lines(text.splitlines())
            name = info.get('name')
            if not name:
                continue
            try:
                dir_rel = _module_files(info)[0]
            except ValueError:
                # Still listed — dropping it silently would leave the user
                # with a file picker that appears to do nothing. Its size
                # reads 0 and install_module_from_zip refuses it by name.
                dir_rel = ''
            size = sum(i.file_size for i in infos
                       if not i.is_dir() and _owns(dir_rel, _zip_path(i)))
            is_installed = name.lower() in installed
            results.append({
                'name': name,
                'description': info.get('description', ''),
                'type': _category_from_info(info),
                'lang': info.get('lang', ''),
                'version': info.get('version', ''),
                'size': size,
                'locked': 'cipherkey' in info and not info.get('cipherkey'),
                'installed': is_installed,
                'installed_version': installed_version(name) if is_installed else None,
            })
    return results


def _safe_extract(zf, member, dest):
    """Extract one zip member under dest, refusing paths that escape it."""
    target = os.path.realpath(os.path.join(dest, member.filename))
    root = os.path.realpath(dest)
    if target != root and not target.startswith(root + os.sep):
        raise BadModule(f'Unsafe path in zip: {member.filename}')
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with zf.open(member) as src, open(target, 'wb') as out:
        shutil.copyfileobj(src, out)


def _write_cipher_key(module_name, key):
    """Write/replace the CipherKey= line in an installed module's conf."""
    conf = os.path.join(_SWORD_PATH, 'mods.d', f'{module_name.lower()}.conf')
    if not os.path.exists(conf):
        return
    with open(conf, encoding='utf-8-sig', errors='replace') as f:
        lines = f.readlines()
    out = []
    found = False
    for ln in lines:
        if ln.strip().lower().startswith('cipherkey'):
            out.append(f'CipherKey={key}\n')
            found = True
        else:
            out.append(ln)
    if not found:
        if out and not out[-1].endswith('\n'):
            out[-1] += '\n'
        out.append(f'CipherKey={key}\n')
    tmp = conf + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.writelines(out)
        os.replace(tmp, conf)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def install_module_from_zip(zip_bytes, names, cipher_keys=None):
    """Extract the named modules from an in-memory SWORD zip into ~/.sword.

    `names` selects which detected modules to install (a multi-module zip
    may carry more than the user wants). `cipher_keys` is an optional
    {name: key} map written into each installed conf after extraction.
    Validation happens before any file is written, so a bad zip leaves no
    partial state.
    """
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        _install_zip(zf, set(names), cipher_keys)


def set_cipher_key(module_name, key):
    """Set/replace the CipherKey of an already-installed module, then reset
    caches so the next chapter load decrypts with the new key."""
    _write_cipher_key(module_name, key)
    _reset()


_ALL_BOOKS = [
    'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy',
    'Joshua', 'Judges', 'Ruth', '1 Samuel', '2 Samuel',
    '1 Kings', '2 Kings', '1 Chronicles', '2 Chronicles',
    'Ezra', 'Nehemiah', 'Esther', 'Job', 'Psalms', 'Proverbs',
    'Ecclesiastes', 'Song of Solomon', 'Isaiah', 'Jeremiah',
    'Lamentations', 'Ezekiel', 'Daniel', 'Hosea', 'Joel', 'Amos',
    'Obadiah', 'Jonah', 'Micah', 'Nahum', 'Habakkuk', 'Zephaniah',
    'Haggai', 'Zechariah', 'Malachi',
    'Matthew', 'Mark', 'Luke', 'John', 'Acts', 'Romans',
    '1 Corinthians', '2 Corinthians', 'Galatians', 'Ephesians',
    'Philippians', 'Colossians', '1 Thessalonians', '2 Thessalonians',
    '1 Timothy', '2 Timothy', 'Titus', 'Philemon', 'Hebrews',
    'James', '1 Peter', '2 Peter', '1 John', '2 John', '3 John',
    'Jude', 'Revelation',
]


# ── Deuterocanon ─────────────────────────────────────────────────────────────
#
# The books outside the 66, kept out of _ALL_BOOKS because that list and its
# order are the app's reference space: bookmark keys, annotation keys and the
# search index are all built from it.
#
# Order follows the NRSV apocrypha. 'Laodiceans' is deliberately absent even
# though the Vulgate carries it: it is the *last* book of the Vulg
# versification, which is where every unknown name lands (see module_books),
# so its presence could never be told apart from a miss.
DEUTEROCANON = [
    'Tobit', 'Judith', 'Additions to Esther', 'Wisdom', 'Sirach', 'Baruch',
    'Epistle of Jeremiah', 'Prayer of Azariah', 'Susanna',
    'Bel and the Dragon', '1 Maccabees', '2 Maccabees', '1 Esdras',
    'Prayer of Manasseh', '3 Maccabees', '2 Esdras', '4 Maccabees',
]

# Book name → OSIS name. The OSIS form is the only stable identity a
# VerseKey hands back: getBookName() renders '1 Maccabees' as 'I Maccabees',
# so a name round-trip would call every Maccabees book missing.
_DC_OSIS = {
    'Tobit': 'Tob', 'Judith': 'Jdt', 'Additions to Esther': 'AddEsth',
    'Wisdom': 'Wis', 'Sirach': 'Sir', 'Baruch': 'Bar',
    'Epistle of Jeremiah': 'EpJer', 'Prayer of Azariah': 'PrAzar',
    'Susanna': 'Sus', 'Bel and the Dragon': 'Bel',
    '1 Maccabees': '1Macc', '2 Maccabees': '2Macc', '1 Esdras': '1Esd',
    'Prayer of Manasseh': 'PrMan', '3 Maccabees': '3Macc',
    '2 Esdras': '2Esd', '4 Maccabees': '4Macc',
}

_module_dc: dict[str, tuple[str, ...]] = {}  # module_name → (books, ...) of deuterocanon it really holds


# Versifications that carry zero deuterocanonical books in SWORD — lets
# module_books() and has_any_deuterocanon() skip the 17-book VerseKey loop.
_NO_DC_V11N = frozenset({'', 'KJV', 'MT'})


def module_books(module_name):
    """The deuterocanonical books `module_name` actually holds text for.

    Two separate things have to be true, and neither implies the other.

    A VerseKey *clamps* an unknown book to the last book of its
    versification instead of failing, so asking for Tobit reads Revelation 1
    under KJV, 2 Chronicles 1 under MT and Laodiceans 1 under Vulg — a name
    that resolves is no evidence the book exists. Comparing the OSIS name
    the key comes back with against _DC_OSIS catches that.

    And a versification knowing a book says nothing about the module:
    RusSynodalLIO's Synodal key addresses all twelve of them and the module
    answers every one with an empty string. hasEntry() is the module's own
    answer.
    """
    with _lock:
        cached = _module_dc.get(module_name)
        if cached is not None:
            return cached

        found = []
        try:
            # No such SWORD module (an eBible id, say) is a real answer — none —
            # and worth caching. A raised probe is not: caching it would make one
            # bad moment permanent for the session.
            mod = _sync_meta_mgr().getModule(module_name)
            if mod is not None:
                v11n = str(mod.getConfigEntry('Versification') or '').strip()
                if v11n not in _NO_DC_V11N:
                    vk = _verse_key(module_name)
                    for book in DEUTEROCANON:
                        vk.setText(f'{book} 1:1')
                        if str(vk.getOSISRef()).split('.')[0] != _DC_OSIS[book]:
                            continue  # clamped — this versification has no such book
                        if mod.hasEntry(vk):
                            found.append(book)
        except Exception:
            _sword_log.exception('module_books failed for %s', module_name)
            return ()

        result = tuple(found)
        _module_dc[module_name] = result
        _module_has_dc[module_name] = bool(result)
        return result


def has_any_deuterocanon(module_name):
    """True when `module_name` holds at least one deuterocanonical book.

    Short-circuits on the first hit (1 zText probe instead of 17) so startup's
    `nav_books()` check doesn't decompress every appendix book of KJVA."""
    with _lock:
        m = _sync_meta_mgr()
        cached_books = _module_dc.get(module_name)
        if cached_books is not None:
            return bool(cached_books)
        cached_flag = _module_has_dc.get(module_name)
        if cached_flag is not None:
            return cached_flag
        try:
            mod = m.getModule(module_name)
            if mod is None:
                _module_has_dc[module_name] = False
                return False
            v11n = str(mod.getConfigEntry('Versification') or '').strip()
            if v11n in _NO_DC_V11N:
                _module_has_dc[module_name] = False
                return False
            vk = _verse_key(module_name)
            for book in DEUTEROCANON:
                vk.setText(f'{book} 1:1')
                if str(vk.getOSISRef()).split('.')[0] != _DC_OSIS[book]:
                    continue
                if mod.hasEntry(vk):
                    _module_has_dc[module_name] = True
                    return True
        except Exception:
            _sword_log.exception('has_any_deuterocanon failed for %s', module_name)
            return False
        _module_has_dc[module_name] = False
        return False


def chapter_count_in(module_name, book):
    """chapter_count for a book that may be outside the 66.

    The app-space (KJV) key governs the 66 — that is the space every stored
    reference is in. An appendix book has no app-space count at all: ask the
    default key for Tobit and it answers with Revelation's 22 chapters, or,
    once chapter_count catches that, with 1. It has to be counted against the
    module that actually holds it."""
    return chapter_count(book, None if book in _ALL_BOOKS else module_name)


def module_has_book(module_name, book):
    """True when `module_name` can answer for `book`. The 66 are assumed
    present — every Bible module has them, and the reader who finds one
    missing has a broken module, not a canon question."""
    if book in _ALL_BOOKS:
        return True
    return book in module_books(module_name)





def search_module(module_name, query, on_indexing_start=None,
                  on_indexing_done=None, on_indexing_progress=None,
                  case_sensitive=False):
    """Search a module via its FTS5 index, using the shared query grammar
    (phrase / AND / OR / exclude / prefix — see search_query). Builds the
    index on first use (or after a schema-version bump). Returns
    [(book, chapter, verse, plain_text)], with a truncation sentinel row
    when capped.
    """
    match = search_query.build_match(query)
    if match is None:
        return []

    idx_path = _get_index_path(module_name)

    if not _index_is_valid(idx_path, module_name):
        # Publish only a started thread. Otherwise another search can see
        # is_alive() == False and launch a second writer on the same .tmp.
        def build():
            if on_indexing_start:
                on_indexing_start()
            _build_module_index(module_name, on_progress=on_indexing_progress)

        thread = None
        with _indexing_lock:
            existing = _indexing_threads.get(module_name)
            if existing is not None and existing.is_alive():
                thread = existing
            elif not _index_is_valid(idx_path, module_name):
                # A builder may have finished since the check above.
                thread = threading.Thread(
                    target=build,
                    daemon=True
                )
                _indexing_threads[module_name] = thread
                try:
                    thread.start()
                except Exception:
                    _indexing_threads.pop(module_name, None)
                    raise

        # Wait for the indexing thread to complete — lock released during join.
        if thread is not None:
            thread.join()

        with _indexing_lock:
            # Only remove if it's still our thread (a later search may have
            # spawned a fresh one after we noticed this one finished).
            if _indexing_threads.get(module_name) is thread:
                _indexing_threads.pop(module_name, None)

        if on_indexing_done:
            on_indexing_done()

        if not _index_is_valid(idx_path, module_name):
            return []

    # Perform search. chapter/verse are stored as FTS5 text columns, so CAST
    # them back to int — the navigation chain (chapter_count/clamp) does
    # integer comparisons. Count only matches in the requested case toward
    # the cap: unicode61's case-insensitive matches can crowd those out.
    try:
        conn = sqlite3.connect(idx_path)
        try:
            cursor = conn.execute(
                'SELECT book, CAST(chapter AS INTEGER), CAST(verse AS INTEGER), '
                'content FROM verses WHERE verses MATCH ? ORDER BY rowid',
                (match,))
            rows = []
            for row in cursor:
                if case_sensitive and not search_query.case_matches(query, row[3]):
                    continue
                rows.append(row)
                if len(rows) > MAX_SEARCH_RESULTS:
                    break
        finally:
            conn.close()
    except Exception:
        _search_log.exception('FTS5 search error')
        return []

    truncated = len(rows) > MAX_SEARCH_RESULTS
    formatted = [(b, c, v, content) for (b, c, v, content) in rows[:MAX_SEARCH_RESULTS]]
    if truncated:
        # Sentinel row the panel detects and replaces with its own translated
        # message, so this backend stays English-free.
        formatted.append(('', 0, 0, ''))
    return formatted


_CROSS_REF_ABBREVS = {
    # OT
    'ge': 'Genesis', 'gen': 'Genesis',
    'ex': 'Exodus', 'exo': 'Exodus', 'exod': 'Exodus',
    'le': 'Leviticus', 'lev': 'Leviticus',
    'nu': 'Numbers', 'num': 'Numbers',
    'de': 'Deuteronomy', 'deu': 'Deuteronomy', 'deut': 'Deuteronomy',
    'jos': 'Joshua', 'josh': 'Joshua',
    'jud': 'Judges', 'judg': 'Judges', 'jg': 'Judges',
    'ru': 'Ruth', 'rut': 'Ruth',
    '1sa': '1 Samuel', '1sam': '1 Samuel',
    '2sa': '2 Samuel', '2sam': '2 Samuel',
    '1ki': '1 Kings', '1kin': '1 Kings', '1kgs': '1 Kings',
    '2ki': '2 Kings', '2kin': '2 Kings', '2kgs': '2 Kings',
    '1ch': '1 Chronicles', '1chr': '1 Chronicles', '1chron': '1 Chronicles',
    '2ch': '2 Chronicles', '2chr': '2 Chronicles', '2chron': '2 Chronicles',
    'ezr': 'Ezra',
    'ne': 'Nehemiah', 'neh': 'Nehemiah',
    'es': 'Esther', 'est': 'Esther', 'esth': 'Esther',
    'job': 'Job',
    'ps': 'Psalms', 'psa': 'Psalms', 'pss': 'Psalms',
    'pr': 'Proverbs', 'pro': 'Proverbs', 'prov': 'Proverbs',
    'ec': 'Ecclesiastes', 'ecc': 'Ecclesiastes', 'eccl': 'Ecclesiastes',
    'so': 'Song of Solomon', 'sos': 'Song of Solomon', 'sg': 'Song of Solomon',
    'song': 'Song of Solomon', 'sol': 'Song of Solomon',
    'isa': 'Isaiah', 'is': 'Isaiah',
    'jer': 'Jeremiah',
    'la': 'Lamentations', 'lam': 'Lamentations',
    'eze': 'Ezekiel', 'ezek': 'Ezekiel',
    'da': 'Daniel', 'dan': 'Daniel',
    'ho': 'Hosea', 'hos': 'Hosea',
    'joe': 'Joel', 'jl': 'Joel',
    'am': 'Amos', 'amo': 'Amos',
    'ob': 'Obadiah', 'oba': 'Obadiah',
    'jon': 'Jonah',
    'mic': 'Micah',
    'na': 'Nahum', 'nah': 'Nahum',
    'hab': 'Habakkuk',
    'zep': 'Zephaniah', 'zeph': 'Zephaniah',
    'hag': 'Haggai',
    'zec': 'Zechariah', 'zech': 'Zechariah',
    'mal': 'Malachi',
    # NT
    'mt': 'Matthew', 'mat': 'Matthew', 'matt': 'Matthew',
    'mr': 'Mark', 'mar': 'Mark', 'mk': 'Mark',
    'lu': 'Luke', 'luk': 'Luke', 'lk': 'Luke',
    'joh': 'John', 'jn': 'John',
    'ac': 'Acts', 'act': 'Acts',
    'ro': 'Romans', 'rom': 'Romans',
    '1co': '1 Corinthians', '1cor': '1 Corinthians',
    '2co': '2 Corinthians', '2cor': '2 Corinthians',
    'ga': 'Galatians', 'gal': 'Galatians',
    'eph': 'Ephesians',
    'php': 'Philippians', 'phi': 'Philippians', 'phil': 'Philippians',
    'col': 'Colossians',
    '1th': '1 Thessalonians', '1the': '1 Thessalonians', '1thes': '1 Thessalonians',
    '2th': '2 Thessalonians', '2the': '2 Thessalonians', '2thes': '2 Thessalonians',
    '1ti': '1 Timothy', '1tim': '1 Timothy',
    '2ti': '2 Timothy', '2tim': '2 Timothy',
    'tit': 'Titus',
    'phm': 'Philemon', 'phlm': 'Philemon',
    'heb': 'Hebrews',
    'jas': 'James', 'jam': 'James',
    '1pe': '1 Peter', '1pet': '1 Peter',
    '2pe': '2 Peter', '2pet': '2 Peter',
    '1jo': '1 John', '1jn': '1 John',
    '2jo': '2 John', '2jn': '2 John',
    '3jo': '3 John', '3jn': '3 John',
    'jude': 'Jude',
    're': 'Revelation', 'rev': 'Revelation',
}


def _parse_cross_ref_text(text):
    """Parse TSK-style text (e.g. 'Ge 1:2; Ps 33:6; 136:5; 1Jn 5:7-8') into
    a list of (book, chapter, verse, label) tuples."""
    refs = []
    current_book = None
    current_chapter = None
    current_abbrev = None

    def _emit_tail(tail, book, chapter, abbrev, start_v):
        """Parse a reference tail for ranges ('-8'/'–8') and comma extras (', 5, 8')."""
        # Hyphen/en-dash range immediately after the main verse: '-8' → emit v+1..8
        range_m = re.match(r'^\s*[-–]\s*(\d+)', tail)
        if range_m:
            try:
                end_v = int(range_m.group(1))
                # Cap to prevent runaway emit on e.g. "Ps 119:1-176"
                for vv in range(start_v + 1, min(end_v + 1, start_v + 200)):
                    refs.append((book, chapter, vv, f'{abbrev} {chapter}:{vv}'))
            except ValueError:
                pass
            tail = tail[range_m.end():]
        # Additional verses: ", 5, 8" (the (?!:) lookahead avoids consuming chapter starts)
        for extra in re.findall(r',\s*(\d+)(?!:)', tail):
            refs.append((book, chapter, int(extra), f'{abbrev} {chapter}:{extra}'))

    for seg in re.split(r';', text):
        seg = seg.strip().strip('.')
        if not seg:
            continue

        # Full reference: "Ge 1:1", "1Co 3:16", "Song 1:1"
        m = re.match(r'^((?:\d\s*)?[A-Za-z]+\.?)\s+(\d+):(\d+)(.*)', seg)
        if m:
            raw = m.group(1).rstrip('.')
            key = raw.replace(' ', '').lower()
            book_full = _CROSS_REF_ABBREVS.get(key)
            if book_full:
                current_book = book_full
                current_chapter = int(m.group(2))
                current_abbrev = raw
                v = int(m.group(3))
                refs.append((book_full, current_chapter, v,
                             f'{raw} {current_chapter}:{v}'))
                _emit_tail(m.group(4), book_full, current_chapter, raw, v)
            continue

        if not current_book:
            continue

        # Same-book new chapter: "136:5"
        m2 = re.match(r'^(\d+):(\d+)(.*)', seg)
        if m2:
            current_chapter = int(m2.group(1))
            v = int(m2.group(2))
            refs.append((current_book, current_chapter, v,
                         f'{current_abbrev} {current_chapter}:{v}'))
            _emit_tail(m2.group(3), current_book, current_chapter, current_abbrev, v)
            continue

        # Bare verse numbers: same book and chapter
        for v_str in re.findall(r'\b(\d+)\b', seg):
            refs.append((current_book, current_chapter, int(v_str),
                         f'{current_abbrev} {current_chapter}:{v_str}'))

    return refs


# ── Thompson chain references ────────────────────────────────────────────────
#
# CrossWire's TCR module holds Thompson's 1934 chain topics: each entry a
# topic, each "(n) heading" inside it one chain, each chain an ordered run
# of verses. Thompson's Bible prints, beside a verse, the next verse of
# every chain it sits in; that is what the panel offers. The last verse of
# a chain points back to the first.

_thompson = None   # {(book, ch, v): [(next book, ch, v, label, short, full)]}
_thompson_lock = threading.Lock()

_SMALL_WORDS = {'of', 'the', 'and', 'in', 'to', 'a', 'an', 'for', 'on',
                'by', 'with', 'from', 'or', 'as', 'at', 'his', 'her',
                'concerning', 'against', 'about'}


def _thompson_topic(key):
    """'SUFFERINGS OF CHRIST' → 'Sufferings of Christ'. Words already in
    lower case ('REJECTION of God and truth') are left as they are."""
    words = key.strip().split()
    out = []
    for i, w in enumerate(words):
        if w.isupper():
            low = w.lower()
            w = low if (i and low in _SMALL_WORDS) else \
                '-'.join(p.capitalize() for p in low.split('-'))
        out.append(w)
    return ' '.join(out)


def _thompson_heading(text):
    """Bold heading text → a plain heading: '(3) "The Man of Sorrows"' →
    'The Man of Sorrows'. The numbering marks — (3), (a), (Q) — go."""
    text = plain_text(text)
    text = re.sub(r'^\s*\([0-9A-Za-z]{1,3}\)\s*', '', text)
    text = text.strip().strip('"“”').strip().rstrip(',.:;').strip()
    if text.isupper():
        text = _thompson_topic(text)
    return text


def _thompson_chains(key, raw):
    """[(short, full, [(book, ch, v, label), ...]), ...] for one TCR entry.

    Every bold line opens a new chain, its heading the bold text; a bare
    number in bold ('<b>(2)</b> Predicted by Himself') takes its heading
    from the words after it. A '--SEE' line points to other topics: what
    follows it, up to the next heading, is not part of any chain."""
    topic = _thompson_topic(key)
    chains = []
    heading, body, skipping, bare_number = '', '', False, False

    def flush():
        refs = _parse_cross_ref_text(
            '; '.join(re.findall(r'<scripRef>(.*?)</scripRef>', body)))
        if len(refs) < 2:
            return
        nonlocal heading
        if not heading and bare_number:
            # A bare "(n)" in bold: the heading is the words after it.
            lead = re.split(r'<br|<scripRef', body, maxsplit=1)[0]
            heading = _thompson_heading(re.split(r'\.\s+See\b', lead)[0])
        # A fragment — "General References to", "of God", "facts
        # concerning", "(Select Readings)" — reads as half a sentence on a
        # chip; the topic stands in, and the tooltip carries both.
        words = heading.split()
        fragment = (not words or words[0][0].islower()
                    or words[0].lower() == 'of'
                    or words[-1].lower() in _SMALL_WORDS
                    or heading.startswith('('))
        short = topic if fragment else heading
        full = f'{topic} — {heading}' if heading and heading != topic else topic
        chains.append((short, full, refs))

    for tok in re.split(r'(<b>.*?</b>)', raw):
        bold = re.fullmatch(r'<b>(.*?)</b>', tok, re.S)
        if not bold:
            if not skipping:
                body += tok
            continue
        if re.match(r'^\s*-*\s*SEE\b', plain_text(bold.group(1))):
            flush()
            heading, body, skipping, bare_number = '', '', True, False
            continue
        flush()
        heading, body, skipping = _thompson_heading(bold.group(1)), '', False
        bare_number = not heading
    if not skipping:
        flush()
    return chains


def _load_thompson(mod_name):
    global _thompson
    if _thompson is not None:
        return
    with _thompson_lock:
        if _thompson is not None:
            return
        entries: list[tuple[str, str]] = []
        with _lock:
            mod = mgr().getModule(mod_name)
            if mod is None:
                return
            mod.setPosition(Sword.SW_POSITION(1))
            # To the module's own end: a dictionary can file two entries
            # under one key, so a repeated key is not the end.
            while len(entries) < 10000:
                if _walk_ended(mod.popError()):
                    break
                entries.append((str(mod.getKeyText()), str(mod.getRawEntry())))
                mod.increment()
        index: dict[Any, Any] = {}
        for key, raw in entries:
            for short, full, refs in _thompson_chains(key, raw):
                # A run of adjacent verses ("Mr 15:29,30") is one link.
                units: list[list[Any]] = []
                for r in refs:
                    prev = units[-1][-1] if units else None
                    if prev and prev[:2] == r[:2] and r[2] == prev[2] + 1:
                        units[-1].append(r)
                    else:
                        units.append([r])
                if len(units) < 2:
                    continue
                for i, unit in enumerate(units):
                    nb, nc, nv, nlabel = units[(i + 1) % len(units)][0]
                    for b, c, v, _l in unit:
                        links = index.setdefault((b, c, v), [])
                        if not any(l[4] == short and l[:3] == (nb, nc, nv) for l in links):
                            links.append((nb, nc, nv, nlabel, short, full))
        _thompson = index


def _thompson_module():
    return next((m for m in module_names() if m.upper() == 'TCR'), None)


def _tsk_module():
    return next((m for m in module_names() if m.upper() == 'TSK'), None)


def get_thompson_links(book, chapter, verse):
    """[(book, ch, v, label, chain, chain_full), ...] or None without TCR."""
    mod_name = _thompson_module()
    if not mod_name or book not in _ALL_BOOKS:
        return None
    _load_thompson(mod_name)
    if _thompson is None:
        return None
    return list(_thompson.get((book, chapter, verse), []))


class Article(tuple):
    """A dictionary article on the cross-reference bar, in place of a
    verse: (module, key, nth, label). `nth` tells apart entries filed
    under the same key; `label` is "Easton's · Abigail"."""
    __slots__ = ()

    def __new__(cls, module, key, nth, label):
        return super().__new__(cls, (module, key, nth, label))

    module = property(lambda self: self[0])
    key = property(lambda self: self[1])
    nth = property(lambda self: self[2])
    label = property(lambda self: self[3])


_KEY_SMALL_WORDS = _SMALL_WORDS | {'ou', 'de', 'la', 'le', 'les', 'et',
                                   'des', 'du', 'en', 'y', 'el', 'los'}


def _article_title(key):
    """'ABIGAIL' → 'Abigail', 'ABEL, STONE OF' → 'Abel, Stone of'. A key
    already in mixed case is left as it is."""
    if not key.isupper():
        return key
    words = key.lower().split()
    return ' '.join(
        w if (i and w.strip(',.;') in _KEY_SMALL_WORDS)
        else '-'.join(re.sub(r'[^\W\d_]', lambda m: m.group(0).upper(), p, count=1)
                      for p in w.split('-'))
        for i, w in enumerate(words))


def dictionary_works(langs):
    """The dictionaries the bar's Dictionaries set draws on, best first."""
    import verse_articles
    return verse_articles.works(langs)


def dictionary_articles(book, chapter, verse, langs):
    """[Article, ...] for the entries citing a verse, in the dictionaries
    `dictionary_works(langs)` keeps."""
    import verse_articles
    from pane_peek import _short_dict_title
    descs = dict(installed_dict_modules())
    return [Article(m, k, n, f'{_short_dict_title(m, descs.get(m, m))} · '
                             f'{_article_title(k)}')
            for m, k, n in verse_articles.articles_for(book, chapter, verse, langs)]


# The sets the cross-reference panel can show, in the chooser's order.
CROSSREF_SETS = ('openbible', 'tsk', 'ubs', 'thompson', 'dictionaries')


def crossref_sets(langs=()):
    """The sets this install can show, in CROSSREF_SETS order. `langs`,
    the reader's languages best first, decide whether any dictionary
    counts."""
    import open_data
    have = {
        'openbible': open_data.has_cross_refs(),
        'tsk': _tsk_module() is not None,
        'ubs': open_data.has_parallels(),
        'thompson': _thompson_module() is not None,
        'dictionaries': bool(dictionary_works(langs)),
    }
    return [s for s in CROSSREF_SETS if have[s]]


def default_crossref_set(available):
    """OpenBible if downloaded, else TSK — the panel's choice before it
    had one — else the first set there is."""
    for s in ('openbible', 'tsk'):
        if s in available:
            return s
    return available[0] if available else None


def get_cross_refs_from(set_id, book, chapter, verse, langs=()):
    """The references one set gives for a verse, or None if it is missing."""
    if book not in _ALL_BOOKS:
        return None
    import open_data
    if set_id == 'openbible':
        return open_data.get_cross_refs(book, chapter, verse)
    if set_id == 'ubs':
        return open_data.get_parallels(book, chapter, verse)
    if set_id == 'thompson':
        return get_thompson_links(book, chapter, verse)
    if set_id == 'dictionaries':
        if not dictionary_works(langs):
            return None
        return dictionary_articles(book, chapter, verse, langs)
    if set_id == 'tsk':
        tsk_mod = _tsk_module()
        if not tsk_mod:
            return None
        with _lock:
            mod = mgr().getModule(tsk_mod)
            if mod is None:
                return None
            vk = Sword.VerseKey()
            vk.setText(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            raw = str(mod.renderText())
        return _parse_cross_ref_text(plain_text(raw))
    return None


def get_cross_refs(book, chapter, verse, set_id=None, langs=()):
    """Return [(book, chapter, verse, label), ...] from `set_id`; with no
    set, or one that is missing, OpenBible if downloaded, else TSK."""
    # Neither source indexes the books outside the 66, and both answer for
    # them anyway if asked: OpenBible's numeric verse id raises KeyError,
    # and TSK's VerseKey clamps Baruch 5:4 to Revelation and hands back
    # Revelation's cross-references under a Baruch label.
    if book not in _ALL_BOOKS:
        return None
    if set_id:
        refs = get_cross_refs_from(set_id, book, chapter, verse, langs)
        if refs is not None:
            return refs
    refs = get_cross_refs_from('openbible', book, chapter, verse)
    if refs is not None:
        return refs
    return get_cross_refs_from('tsk', book, chapter, verse)


_HEB_POS = {
    'A': 'Adjective', 'C': 'Conjunction', 'D': 'Adverb', 'N': 'Noun',
    'P': 'Pronoun', 'R': 'Preposition', 'S': 'Suffix', 'T': 'Particle', 'V': 'Verb',
}
_HEB_VERB_STEM = {
    'q': 'Qal', 'N': 'Niphal', 'p': 'Piel', 'P': 'Pual',
    'h': 'Hiphil', 'H': 'Hophal', 't': 'Hitpael', 'o': 'Polel',
    'O': 'Polal', 'r': 'Hithpolel', 'm': 'Poel', 'M': 'Poal',
    'k': 'Palel', 'K': 'Pulal', 'Q': 'Qal passive', 'l': 'Pilpel',
    'L': 'Polpal', 'f': 'Hithpalpel', 'D': 'Nithpael', 'j': 'Pealal',
    'i': 'Pilel', 'u': 'Hothpaal', 'c': 'Tiphil', 'v': 'Shaphel',
}
_HEB_VERB_ASPECT = {
    'p': 'Perfect', 'i': 'Imperfect', 'h': 'Cohortative', 'j': 'Jussive',
    'v': 'Vav-consecutive', 'w': 'Waw-consecutive',
    'r': 'Imperative', 'c': 'Infinitive Construct', 'a': 'Infinitive Absolute',
    's': 'Active Participle', 'S': 'Passive Participle',
}
_HEB_PERSON       = {'1': '1st Person', '2': '2nd Person', '3': '3rd Person'}
_HEB_GENDER       = {'m': 'Masculine', 'f': 'Feminine', 'c': 'Common', 'b': 'Both'}
_HEB_NUMBER       = {'s': 'Singular', 'p': 'Plural', 'd': 'Dual'}
_HEB_STATE        = {'a': 'Absolute', 'c': 'Construct', 'd': 'Determined'}
_HEB_NOUN_TYPE    = {'c': '', 'p': 'Proper'}
_HEB_ADJ_TYPE     = {'a': '', 'c': 'Cardinal', 'g': 'Gentilic', 'o': 'Ordinal'}
_HEB_PRON_TYPE    = {
    'd': 'Demonstrative', 'f': 'Reflexive', 'i': 'Interrogative',
    'p': 'Personal', 'r': 'Relative', 'x': 'Indefinite',
}
_HEB_PARTICLE_TYPE = {
    'a': 'Affirmation', 'd': 'Definite Article', 'e': 'Exhortation',
    'f': 'Negative', 'i': 'Interrogative', 'j': 'Interjection',
    'm': 'Demonstrative', 'n': 'Negative', 'o': 'Object Marker',
}


def _decode_one_heb(morph):
    code = morph
    for prefix in ('oshm:', 'WLC:'):
        if morph.startswith(prefix):
            code = morph[len(prefix):]
            break
    code = re.sub(r'^[HA][^/]*/', '', code)   # strip H/A + prefix letters + /
    if code and code[0] in 'HA' and '/' not in code:
        code = code[1:]                         # bare H/A with no slash (no prefix word)
    if not code:
        return None
    pos = code[0]
    rest = code[1:]
    pos_name = _HEB_POS.get(pos)
    if not pos_name:
        return None
    tokens = [pos_name]
    if pos == 'V':
        stem = rest[0:1]; aspect = rest[1:2]
        person = rest[2:3]; gender = rest[3:4]; number = rest[4:5]
        if stem:   tokens.append(_HEB_VERB_STEM.get(stem, stem))
        if aspect: tokens.append(_HEB_VERB_ASPECT.get(aspect, aspect))
        if person: tokens.append(_HEB_PERSON.get(person, ''))
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
    elif pos == 'N':
        idx = 0
        if rest and rest[0] in 'cp':
            ntype = _HEB_NOUN_TYPE.get(rest[0], '')
            if ntype: tokens.append(ntype)
            idx = 1
        gender = rest[idx:idx+1]; number = rest[idx+1:idx+2]; state = rest[idx+2:idx+3]
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
        if state:  tokens.append(_HEB_STATE.get(state, ''))
    elif pos == 'A':
        idx = 0
        if rest and rest[0] in 'acgo':
            atype = _HEB_ADJ_TYPE.get(rest[0], '')
            if atype: tokens.append(atype)
            idx = 1
        gender = rest[idx:idx+1]; number = rest[idx+1:idx+2]; state = rest[idx+2:idx+3]
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
        if state:  tokens.append(_HEB_STATE.get(state, ''))
    elif pos == 'P':
        idx = 0
        if rest and rest[0] in 'dfipqrx':
            tokens.append(_HEB_PRON_TYPE.get(rest[0], rest[0]))
            idx = 1
        person = rest[idx:idx+1]; gender = rest[idx+1:idx+2]; number = rest[idx+2:idx+3]
        if person: tokens.append(_HEB_PERSON.get(person, ''))
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
    elif pos == 'S':
        person = rest[0:1]; gender = rest[1:2]; number = rest[2:3]
        if person: tokens.append(_HEB_PERSON.get(person, ''))
        if gender: tokens.append(_HEB_GENDER.get(gender, ''))
        if number: tokens.append(_HEB_NUMBER.get(number, ''))
    elif pos == 'T':
        ttype = rest[0:1]
        if ttype: tokens.append(_HEB_PARTICLE_TYPE.get(ttype, ttype))
    elif pos == 'R':
        if rest and rest[0] == 'd':
            tokens.append('Definite Article')
    return ' · '.join(t for t in tokens if t) or None


def decode_hebrew_morph(morph):
    if not morph:
        return None
    parts = [_decode_one_heb(p) for p in morph.split()]
    parts = [p for p in parts if p]
    return ' + '.join(parts) or None


def lookup_morph_for_strong_heb(book, chapter, verse, strong_num):
    def _norm(s):
        return s[0].upper() + (s[1:].lstrip('0') or '0')
    with _lock:
        mod = mgr().getModule('OSHB')
        if not mod:
            return None
        try:
            vk = Sword.VerseKey(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            raw = str(mod.getRawEntry())
        except Exception:
            return None
    target = _norm(strong_num)
    for m in re.finditer(r'<w\s([^>]*)>', raw):
        attrs = m.group(1)
        lemma_m = re.search(r'lemma="([^"]*)"', attrs, re.IGNORECASE)
        if not lemma_m:
            continue
        strongs = re.findall(r'[Ss]trong:([GHgh]\d+)', lemma_m.group(1))
        normed = [_norm(s) for s in strongs]
        if target not in normed:
            continue
        morph_m = re.search(r'morph="([^"]*)"', attrs)
        if not morph_m:
            continue
        parts = morph_m.group(1).split()
        idx = normed.index(target)
        return parts[idx] if idx < len(parts) else (parts[0] if parts else None)
    return None


_ROB_POS = {
    'N': 'Noun', 'V': 'Verb', 'ADJ': 'Adjective', 'A': 'Adjective',
    'ADV': 'Adverb', 'CONJ': 'Conjunction', 'PREP': 'Preposition',
    'PRT': 'Particle', 'PRT-N': 'Negative Particle', 'INJ': 'Interjection',
    'COND': 'Conditional', 'T': 'Article', 'P': 'Personal Pronoun',
    'R': 'Relative Pronoun', 'C': 'Reciprocal Pronoun',
    'D': 'Demonstrative Pronoun', 'K': 'Correlative Pronoun',
    'I': 'Interrogative Pronoun', 'X': 'Indefinite Pronoun',
    'Q': 'Correlative/Interrogative Pronoun', 'F': 'Reflexive Pronoun',
    'S': 'Possessive Pronoun',
}
_ROB_TENSE = {
    'P': 'Present', 'I': 'Imperfect', 'F': 'Future', '2F': '2nd Future',
    'A': 'Aorist', '2A': '2nd Aorist', 'R': 'Perfect', '2R': '2nd Perfect',
    'L': 'Pluperfect', '2L': '2nd Pluperfect', 'FP': 'Future Perfect',
}
_ROB_VOICE = {
    'A': 'Active', 'M': 'Middle', 'P': 'Passive', 'D': 'Middle Deponent',
    'O': 'Passive Deponent', 'N': 'Middle/Passive Deponent', 'E': 'Middle or Passive',
}
_ROB_MOOD   = {'I': 'Indicative', 'S': 'Subjunctive', 'O': 'Optative',
               'M': 'Imperative', 'N': 'Infinitive', 'P': 'Participle'}
_ROB_CASE   = {'N': 'Nominative', 'G': 'Genitive', 'D': 'Dative',
               'A': 'Accusative', 'V': 'Vocative'}
_ROB_NUMBER = {'S': 'Singular', 'P': 'Plural'}
_ROB_GENDER = {'M': 'Masculine', 'F': 'Feminine', 'N': 'Neuter'}
_ROB_PERSON = {'1': '1st', '2': '2nd', '3': '3rd'}
# Caseless parts of speech: a trailing field is a qualifier suffix, never a
# case-number-gender triple (PRT-N = negative particle — not nominative,
# which particles cannot carry).
_ROB_INDECLINABLE = ('PRT', 'CONJ', 'PREP', 'ADV', 'INJ', 'COND',
                     'ARAM', 'HEB')
_ROB_SUFFIX = {'N': 'Negative', 'I': 'Interrogative', 'K': 'Crasis',
               'C': 'Comparative', 'S': 'Superlative', 'ATT': 'Attic form',
               'ABB': 'Abbreviated', 'HEB': 'Hebrew transliteration',
               'ARAM': 'Aramaic transliteration'}


def decode_robinson(morph):
    """Decode a robinson:XXX morph tag to a readable string, e.g. 'Verb · Aorist · Active · Indicative · 3rd Person · Singular'."""
    if not morph or 'robinson:' not in morph:
        return None
    code   = morph.split('robinson:')[-1].strip()
    parts  = code.split('-')
    pos_raw, fields = parts[0], parts[1:]

    tokens = [_ROB_POS.get(pos_raw, pos_raw)]

    if pos_raw == 'V' and fields:
        raw = fields[0]
        t_key = next((p for p in ('2A', '2F', '2R', '2L', 'FP') if raw.startswith(p)), None)
        if t_key:
            tail = raw[len(t_key):]
        else:
            t_key = raw[:1]
            tail  = raw[1:]
        v_key  = tail[:1]
        mo_key = tail[1:2]

        if t_key:  tokens.append(_ROB_TENSE.get(t_key, t_key))
        if v_key:  tokens.append(_ROB_VOICE.get(v_key, v_key))
        if mo_key: tokens.append(_ROB_MOOD.get(mo_key, mo_key))

        if len(fields) > 1:
            extra = fields[1]
            if mo_key == 'P' and len(extra) >= 3:
                tokens.append(_ROB_CASE.get(extra[0], extra[0]))
                tokens.append(_ROB_NUMBER.get(extra[1], extra[1]))
                tokens.append(_ROB_GENDER.get(extra[2], extra[2]))
            elif len(extra) >= 2:
                tokens.append(_ROB_PERSON.get(extra[0], extra[0]) + ' Person')
                tokens.append(_ROB_NUMBER.get(extra[1], extra[1]))
    elif pos_raw in _ROB_INDECLINABLE:
        for f in fields:
            tokens.append(_ROB_SUFFIX.get(f, f))
    elif fields:
        cng = fields[0]
        if len(cng) >= 1: tokens.append(_ROB_CASE.get(cng[0], cng[0]))
        if len(cng) >= 2: tokens.append(_ROB_NUMBER.get(cng[1], cng[1]))
        if len(cng) >= 3: tokens.append(_ROB_GENDER.get(cng[2], cng[2]))

    return ' · '.join(t for t in tokens if t) or None


def lookup_morph_for_strong(book, chapter, verse, strong_num):
    """Return the robinson:XXX morph string for a Strong's word in a verse via MorphGNT."""
    with _lock:
        mod = mgr().getModule('MorphGNT')
        if not mod:
            return None
        try:
            vk = Sword.VerseKey(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            raw = str(mod.getRawEntry())
        except Exception:
            return None
    target = strong_num.upper()
    for m in re.finditer(r'<w\s([^>]*)>', raw):
        attrs = m.group(1)
        # A single <w> tag can carry multiple Strong's (KJV-style markup
        # for collapsed Greek phrases — see _extract_segments). Use
        # findall + membership rather than search + ==, otherwise a
        # match for the SECOND Strong's would be silently missed.
        nums = [n.upper() for n in re.findall(r'strong:([GH]\d+)', attrs)]
        if target in nums:
            mm = re.search(r'morph="([^"]*)"', attrs)
            if mm:
                return mm.group(1)
    return None


def lookup_strong(strong_num):
    """Look up a Strong's definition. strong_num is like 'G3056' or 'H1234'."""
    if not strong_num or len(strong_num) < 2:
        return None

    with _lock:
        if strong_num in _strongs_cache:
            _strongs_cache.move_to_end(strong_num)  # mark as recently used
            return _strongs_cache[strong_num]

    # Greek preference order: Abbott-Smith (TBESG pack) when installed —
    # the scholarly manual lexicon — then Dodson, then Strong's 1890.
    # Both do their own file I/O; don't hold _lock for them.
    import open_data
    letter = strong_num[0].upper()
    if letter == 'G':
        import lexicon_data
        brief = lexicon_data.lookup_brief(strong_num)
        if brief:
            with _lock:
                _cache_strong(strong_num, brief)
            return brief
        dodson = open_data.lookup_dodson(strong_num)
        if dodson:
            with _lock:
                _cache_strong(strong_num, dodson)
            return dodson

    installed = module_names()
    mod_name = None
    if letter == 'G':
        mod_name = next((m for m in installed if 'Strongs' in m and 'Greek' in m), None)
    elif letter == 'H':
        mod_name = next((m for m in installed if 'Strongs' in m and 'Hebrew' in m), None)

    if not mod_name:
        return None

    with _lock:
        mod = mgr().getModule(mod_name)
        if mod is None:
            return None

        num_bare = strong_num[1:].lstrip('0') or '0'
        # Try multiple key formats: 03056, 3056, etc.
        for key in [num_bare.zfill(5), num_bare.zfill(4), num_bare]:
            try:
                mod.setKeyText(key)
                actual = str(mod.getKeyText())
                text = str(mod.getRawEntry()).strip()
            except Exception:
                continue
            if actual.lstrip('0') == num_bare and text:
                _cache_strong(strong_num, text)
                return text

        # Deliberately NOT caching misses. Previously this stored
        # None to skip future lookups, but it also blocked retries
        # after the user installed a Strong's module that didn't
        # exist when the first click happened. Cost of a re-lookup
        # is a single SWORD module probe (~5 ms) — small enough that
        # always-retrying is the right trade-off.
        return None
