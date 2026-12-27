import functools
import html as html_mod
import logging
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from typing import Any
import Sword

import verse_numbering

_sword_log = logging.getLogger('scriptura.sword')

#: (book, chapter, verse)
Ref = tuple[str, int, int]
#: One drawn line of a merged or split chapter: its key, then its own Ref.
Line = tuple[int, str, int, int]
#: A chapter as [(verse, html)].
Verses = list[tuple[int, str]]
#: (marker number, OSIS type, body)
Footnote = tuple[str, str, str]
#: (module, book, chapter)
ChapterKey = tuple[str, str, int]

_mgr = None
# RLock allows reentry: callers like load_chapter hold _lock and then call mgr().
_lock = threading.RLock()

_warm_thread = None


def start_warm() -> None:
    """Retained as a no-op for caller compatibility.

    Earlier builds spawned a thread running `Sword.VerseKey().setText(...)`
    expecting C++ init to overlap `_build_ui`. Measured empirically on
    python3-sword (SWIG): both `SWMgr()` and the first `VerseKey` hold the
    Python GIL for ~95-105 ms uninterrupted, so a background warm-up thread
    actually stalled the main thread before `_build_ui` and then `SWMgr()`
    paid an extra ~13 ms afterward. Letting the first real `SWMgr()` call
    initialize directly is faster and avoids lock contention."""
    return


def wait_warm() -> None:
    if _warm_thread is not None:
        _warm_thread.join()


# Chapter render cache. OrderedDict + cap = LRU eviction so a long reading
# session that touches the whole canon doesn't grow memory unboundedly.
# 200 chapters × ~50 KB ≈ 10 MB worst case; comfortably above any normal
# session's working set.
_CHAPTER_CACHE_CAP = 200
_cache: OrderedDict[ChapterKey, Verses] = OrderedDict()
# Footnotes for the same chapters: {verse: [(marker_index, type, body)]}.
# Filled by the same render pass and evicted in lockstep with _cache
# (every insert goes through _cache_chapter, which writes both).
_notes_cache: OrderedDict[ChapterKey, dict[int, list[Footnote]]] = OrderedDict()
# Section headings for the same chapters: {verse: [heading_html, ...]}.
# SWORD moves preverse titles out of the rendered text into entry
# attributes (see _collect_preverse), so they ride the same render pass
# and evict in lockstep, exactly like the footnotes above.
_headings_cache: OrderedDict[ChapterKey, dict[int, list[str]]] = OrderedDict()
# Psalm superscriptions and acrostic letters for the same chapters:
# {verse: [title_osis, ...]}. The same preverse blobs as the headings, kept
# apart because they are Scripture, not editorial divisions.
_titles_cache: OrderedDict[ChapterKey, dict[int, list[str]]] = OrderedDict()


def _touch_chapter_cache(key: ChapterKey) -> None:
    """Move `key` to MRU across all four chapter caches in lockstep.
    Caller holds _lock."""
    for store in (_cache, _notes_cache, _headings_cache, _titles_cache):
        if key in store:
            store.move_to_end(key)


def _cache_chapter(key: ChapterKey, value: Verses, notes: Any, headings: Any,
                   titles: Any) -> None:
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

_STRIP_TAG_RE = re.compile(r'<[^>]+>')


class _NullSWMgr:
    """Stand-in when Sword.SWMgr() fails — keeps the app usable so module
    manager and settings still work; all module lookups return empty."""
    def getModule(self, *_args: Any, **_kwargs: Any) -> None:
        return None
    def getModules(self) -> dict[str, Any]:
        return {}


_null_mgr = _NullSWMgr()


def mgr() -> Any:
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
            # Off, SWORD strips the parsing from each word. The King James
            # and MorphGNT carry their own.
            _mgr.setGlobalOption('Morphological Tags', 'On')
        return _mgr


# Modules that keep their own session caches add them here, so a changed
# library drops everything at once and this file need not know who they are.
_session_caches: list[Any] = []
_after_reset: list[Callable[[], None]] = []


def _reset() -> None:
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
        _book_maps.clear()
        _line_maps.clear()
        _reina_valera.clear()
        _module_dc.clear()
        for cache in _session_caches:
            cache.clear()
    for hook in _after_reset:
        hook()


# Per-SWMgr metadata caches — keyed by object identity of the current mgr()
# so tests that monkeypatch `mgr` automatically see fresh answers, while normal
# runtime calls avoid crossing SWIG 160+ times across startup scans.
_meta_mgr: Any = None
_module_names_cache: list[str] = []
_module_type_cache: dict[str | None, str | None] = {}
_module_devot_cache: dict[str, bool] = {}
_module_has_dc: dict[str | None, bool] = {}


def _sync_meta_mgr() -> Any:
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


def module_names() -> list[str]:
    with _lock:
        m = _sync_meta_mgr()
        if not _module_names_cache:
            _module_names_cache.extend(sorted(str(k) for k in m.getModules().keys()))
        return list(_module_names_cache)


def has_any_module() -> bool:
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


def module_language(module_name: str | None) -> str:
    """Return the 2/3-letter language code for a module ('en', 'grc',
    'heb', …) or '' if the module/config can't be read."""
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            if mod is None:
                return ''
            return str(mod.getConfigEntry('Lang') or '').strip().lower()
        except Exception:
            _sword_log.exception('no language for %s', module_name)
            return ''


def module_data_path(module_name: str) -> str:
    """The folder an installed module's data files sit in, or ''.

    Locked, because the dictionary peek asks from its worker thread."""
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            if mod is None:
                return ''
            return str(mod.getConfigEntry('AbsoluteDataPath') or '')
        except Exception:
            _sword_log.exception('no data path for %s', module_name)
            return ''


def _conf_text(value: Any) -> str:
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


def _conf_plain(text: str) -> str:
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


def module_info(module_name: str) -> dict[str, str]:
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
            _sword_log.exception('no details for %s', module_name)
    return info


def _set_system(vk: Any, v11n: str) -> None:
    """Give a key its numbering. Ours has the King James's books, chapters
    and slots; verse_numbering says where its verses fall."""
    vk.setVersificationSystem(
        'KJV' if v11n == verse_numbering.REINA_VALERA else v11n)


_NUMBERED_BOOK_RE = re.compile(r'^(I{1,3}) ')


def _book_name(vk: Any) -> str:
    """The app's name for the book a key stands in. SWORD writes 'I Samuel'
    and 'Revelation of John'; compared as they came, no numbered book was
    ever mapped from one system to another."""
    name = _NUMBERED_BOOK_RE.sub(lambda m: f'{len(m[1])} ', str(vk.getBookName()))
    return 'Revelation' if name == 'Revelation of John' else name


def _verse_key(module_name: str | None=None) -> Any:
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
                    _set_system(vk, v11n)
            except Exception:
                _sword_log.exception('versification not set for %s', module_name)
                pass  # unknown system → fall back to default
    return vk


def chapter_count(book: str, module_name: str | None=None) -> int:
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
        return int(vk.getChapterMax())
    except Exception:
        # Bad book name (typo, deuterocanon outside KJV v11n) — return 1 so
        # callers don't crash. The whole nav/search/index chain depends on this.
        _sword_log.exception('chapter count of %s failed in %s', book, module_name)
        return 1


def verse_count(book: str, chapter: int, module_name: str | None=None) -> int:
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
        return int(vk.getVerseMax())
    except Exception:
        _sword_log.exception('verse count of %s %s failed in %s',
                             book, chapter, module_name)
        return 1


@functools.lru_cache(maxsize=2048)
def widest_counts(book: str, chapter: int) -> tuple[int, int | None]:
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
    chapters = 0
    verses: int | None = None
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


def verse_count_in(module_name: str | None, book: str, chapter: int) -> int:
    """verse_count for a book that may be outside the 66 — see
    chapter_count_in for why the module has to be named."""
    return verse_count(book, chapter,
                       None if book in _ALL_BOOKS else module_name)


# The Fourfold Gospel keeps the codes of the program it was typed for: a
# reference is #Mr 14:3| or \\#Mr 14:3\, a Greek word \~hggike\~.
_CODED_REF_RE = re.compile(
    r'\\*# ?((?:[1-3]?[A-Za-z]+ )?\d+:\d[^#|\\<\n]*)(?:[|\\]|(?=<))')
_CODED_GREEK_RE = re.compile(r'\\~([^~\\\n]+)\\~')
# Bold and italic in GBF, an older markup than the other modules': a capital
# opens and a small letter closes. Darby's notes have the italic too.
_GBF_STYLES = {'<FB>': '<b>', '<Fb>': '</b>', '<FI>': '<i>', '<Fi>': '</i>'}


def codes_to_tags(html: str) -> str:
    """The Fourfold Gospel's own codes as the tags other modules use."""
    if '<F' in html:
        for code, tag in _GBF_STYLES.items():
            html = html.replace(code, tag)
    if '#' in html:
        html = _CODED_REF_RE.sub(r'<scripRef>\1</scripRef>', html)
    if '\\~' in html:
        html = _CODED_GREEK_RE.sub(r'<i>\1</i>', html)
    return html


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
    text = html_mod.unescape(
        re.sub(r'<[^>]+>', ' ', codes_to_tags(str(html or ''))))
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

#: (module, book) → {app chapter: (module's book, chapter)}, None if the same
_book_maps: dict[tuple[str, str], dict[int, tuple[str, int]] | None] = {}


def _module_v11n(module_name: str | None) -> str | None:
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
        _sword_log.exception('eBible versification failed for %s', module_name)
    with _lock:
        try:
            mod = mgr().getModule(module_name)
            v11n = str(mod.getConfigEntry('Versification') or '') if mod else ''
            if v11n not in ('', 'KJV', 'KJVA'):
                return v11n
            return (verse_numbering.REINA_VALERA
                    if mod and _numbered_as_reina_valera(module_name, mod)
                    else None)
        except Exception:
            _sword_log.exception('no versification for %s', module_name)
            return None


#: {module: whether it follows the old Reina-Valera's numbering}
_reina_valera: dict[str, bool] = {}


def _numbered_as_reina_valera(module_name: str | None, mod: Any) -> bool:
    """CrossWire files the 1909 text in the King James's slots by number, so
    its .conf says KJV and seven chapters end on empty verses."""
    name = str(module_name)
    if name not in _reina_valera:
        def holds(book: str, chapter: int, verse: int) -> bool:
            vk = Sword.VerseKey()
            vk.setText(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            return bool(re.sub(r'<[^>]+>', '', str(mod.getRawEntry())).strip())
        _reina_valera[name] = (
            str(mod.getConfigEntry('Lang') or '').startswith('es')
            and str(mod.getType()) == 'Biblical Texts'
            and all(holds(b, c, end) and not holds(b, c, end + 1)
                    for (b, c), end in verse_numbering.TELLING_ENDS.items()))
    return _reina_valera[name]


def _map_ref(book: str, chapter: int, verse: int, to_v11n: str) -> Ref | None:
    """One app-space (KJV) reference → (book, chapter, verse) in
    `to_v11n`, or None. Guards against VerseKey's silent clamping of
    unparseable input by round-tripping the source key first, and against
    an answer in another book: a system without the verse gives Genesis."""
    if book == 'Revelation':
        # Asked for 13:1 in Segond, Calvin or DarbyFr, SWORD reads past the
        # end of its list of books and ends the whole program. No system
        # parts from the KJV here by more than that verse.
        return None
    try:
        src = Sword.VerseKey()
        src.setText(f'{book} {chapter}:{verse}')
        if (_book_name(src).lower() != book.lower()
                or src.getChapter() != chapter or src.getVerse() != verse):
            return None
        own = verse_numbering.from_kjv(to_v11n, (book, chapter, verse))
        if own:
            return own
        dst = Sword.VerseKey()
        _set_system(dst, to_v11n)
        dst.positionFrom(src)
        name = _book_name(dst)
        if name.lower() != book.lower():
            return None
        return name, dst.getChapter(), dst.getVerse()
    except Exception:
        _sword_log.exception('%s %s:%s not mapped to %s', book, chapter, verse, to_v11n)
        return None


def _compute_book_map(book: str,
                      v11n: str) -> dict[int, tuple[str, int]] | None:
    """{app_chapter: (module_book, module_chapter)} anchoring every KJV
    chapter of `book` by its first verse, or None when any chapter fails
    to map or the whole map is the identity (no tables → nothing to do)."""
    src = Sword.VerseKey()
    src.setText(f'{book} 1:1')
    if _book_name(src).lower() != book.lower():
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
    return None if identity and not _verses_move(book, v11n) else out


def _verses_move(book: str, v11n: str) -> bool:
    """Whether a verse of the book has another number in this system, though
    every chapter opens in its own. Asked only of the systems checked verse
    by verse: SWORD's tables for some others are part empty."""
    if v11n not in verse_numbering.CHECKED or book == 'Romans':
        # The Synodal prints the doxology of Romans 16:25-27 at the end of
        # chapter 14, and it is read there.
        return False
    return any(_map_ref(book, ch, v, v11n) != (book, ch, v)
               for ch in range(1, chapter_count(book) + 1)
               for v in range(1, verse_count(book, ch) + 1))


def _chapter_map(module_name: str,
                 book: str) -> dict[int, tuple[str, int]] | None:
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
            _sword_log.exception('no chapter map for %s in %s', book, module_name)
            _book_maps[key] = None
    return _book_maps[key]


def mapped_chapter(module_name: str, book: str,
                   chapter: int) -> tuple[str, int] | None:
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

#: The lines of a chapter that merges or splits, None if it does neither.
_line_maps: dict[ChapterKey, list[Line] | None] = {}


def _v11n_verse_max(v11n: str | None, book: str, chapter: int) -> int:
    end = verse_numbering.chapter_end(v11n, book, chapter)
    if end:
        return end
    vk = Sword.VerseKey()
    if v11n:
        _set_system(vk, v11n)
    vk.setText(f'{book} {chapter}:1')
    return int(vk.getVerseMax())


def _compute_chapter_lines(v11n: str, book: str, chapter: int,
                           anchor: tuple[str, int]) -> list[Line] | None:
    """The line table for one mapped chapter, or None when it is exactly the
    anchor chapter, keyed as printed — true of all but a handful."""
    m_book, anchor_ch = anchor
    chapters = {anchor_ch}
    for v in range(1, _v11n_verse_max(None, book, chapter) + 1):
        ref = _map_ref(book, chapter, v, v11n)
        if ref is not None and ref[0] == m_book:
            chapters.add(ref[1])
    if v11n in verse_numbering.CHECKED:
        # The half of a verse that opens the next chapter: Hebrew 1 Samuel
        # 21:1 ends the King James's 20:42.
        following = max(chapters) + 1
        first = verse_numbering.to_kjv(v11n, (m_book, following, 1))
        if first is not None and first[1] == chapter:
            chapters.add(following)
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
    if not lines or (lines == whole_anchor and not
                     verse_numbering.chapter_end(v11n, m_book, anchor_ch)):
        return None
    return lines


def chapter_lines(module_name: str, book: str,
                  chapter: int) -> list[Line] | None:
    """[(key, module_book, module_chapter, module_verse)] in reading order
    for an app chapter that a merge or split redraws, or None for every
    chapter the anchor already shows whole (all unmapped ones included)."""
    mapped = mapped_chapter(module_name, book, chapter)
    if mapped is None:
        return None
    key = (module_name, book, chapter)
    if key not in _line_maps:
        try:
            v11n = _module_v11n(module_name)
            assert v11n is not None     # a mapped chapter has one
            _line_maps[key] = _compute_chapter_lines(
                v11n, book, chapter, mapped)
        except Exception:
            _sword_log.exception('no line map for %s %s in %s',
                                 book, chapter, module_name)
            _line_maps[key] = None
    return _line_maps[key]


def _line_ref(module_name: str, book: str, chapter: int,
              key: int) -> Ref | None:
    """A rendered line's key → its (book, chapter, verse) in the module's own
    numbering, or None when the chapter is unmapped."""
    lines = chapter_lines(module_name, book, chapter)
    if lines is not None:
        return next((ln[1:] for ln in lines if ln[0] == key), None)
    mapped = mapped_chapter(module_name, book, chapter)
    return (*mapped, key) if mapped else None


def printed_verse(module_name: str, book: str, chapter: int, key: int) -> int:
    """The numeral the module prints for a rendered line: its key, except on
    the lines a split carries over from the next module chapter."""
    ref = _line_ref(module_name, book, chapter, key)
    return ref[2] if ref is not None else key


def rendered_verse_ref(module_name: str, book: str, chapter: int,
                       key: int) -> Ref:
    """A rendered line's key → its full reference in the module's numbering.

    Split chapters can continue their internal keys across a chapter seam;
    captions and presentation must print the actual chapter and verse there.
    """
    return _line_ref(module_name, book, chapter, key) or (book, chapter, key)


def module_chapter_breaks(module_name: str, book: str,
                          chapter: int) -> dict[int, int]:
    """{key: module chapter} for each line where a second module chapter
    begins mid-page — the pane marks the seam there."""
    lines = chapter_lines(module_name, book, chapter) or []
    return {key: m_ch for i, (key, _b, m_ch, _v) in enumerate(lines)
            if i and m_ch != lines[i - 1][2]}


def _map_ref_reverse(v11n: str, book: str, chapter: int,
                     verse: int) -> Ref | None:
    """One module-space reference → app-space (KJV), or None. The
    mirror of _map_ref, with the same clamping guard on the source. The
    additions to Daniel come back as Genesis, which chapter_lines reads as
    "not in this chapter"."""
    if book == 'Revelation':
        return None
    try:
        src = Sword.VerseKey()
        _set_system(src, v11n)
        src.setText(f'{book} {chapter}:{verse}')
        if (_book_name(src).lower() != book.lower()
                or src.getChapter() != chapter or src.getVerse() != verse):
            return None
        own = verse_numbering.to_kjv(v11n, (book, chapter, verse))
        if own:
            return own
        dst = Sword.VerseKey()
        dst.positionFrom(src)
        return _book_name(dst), dst.getChapter(), dst.getVerse()
    except Exception:
        _sword_log.exception('%s %s:%s not mapped from %s', book, chapter, verse, v11n)
        return None


def map_verse_to_app(module_name: str, book: str, chapter: int,
                     verse: int) -> int:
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


def module_ref_to_app(module_name: str, book: str, chapter: int,
                      verse: int) -> Ref:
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
    if ref is None or ref[0].lower() != book.lower():
        return book, chapter, verse
    return ref


def vulgate_ref_to_app(book: str, chapter: int, verse: int) -> Ref:
    """A reference as the Vulgate numbers it (the Roman missal's) → app-space.
    The additions to Daniel 3 come back as another book: no app verse."""
    ref = _map_ref_reverse('Vulg', book, chapter, verse)
    return ref if ref is not None else (book, chapter, verse)


def app_refs(module_name: str, book: str, chapter: int,
             verse: int) -> list[Ref]:
    """Every app-space verse a module's verse holds: the Reina-Valera's Job
    39:30 is the King James's 39:27 to 40:5."""
    ref = (book, chapter, verse)
    return [module_ref_to_app(module_name, *ref),
            *verse_numbering.also_within(_module_v11n(module_name), ref)]


def module_ref(module_name: str, book: str, chapter: int, verse: int) -> Ref:
    """An app-space (KJV) reference in the module's own numbering, unchanged
    when the two agree or the tables cannot place it."""
    v11n = _module_v11n(module_name)
    ref = _map_ref(book, chapter, verse, v11n) if v11n else None
    return ref if ref is not None else (book, chapter, verse)


def map_target_verse(module_name: str, book: str, chapter: int,
                     verse: int) -> int:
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


def _log_unread(module_name: str, book: str, chapter: int, error: str) -> None:
    """One line for a chapter, however many of its verses failed."""
    _sword_log.warning('verses of %s %s unread in %s: %s',
                       book, chapter, module_name, error)


#: The text SWORD drops from a verse for a tag the module set wrong. LBLA opens
#: a note over the last sentence of Leviticus 13:56, 1 Kings 10:20 and Song of
#: Solomon 3:7 and never closes it. GerMenge closes 116 psalm titles in the
#: middle of verse 1 or 2.
_LOST_TEXT = {
    'LBLA': re.compile(r'<note\b[^>]*>((?:(?!</?note\b).)*)$', re.DOTALL),
    'GerMenge': re.compile(
        r'(?:^|subType="x-preverse" eID="[^"]*"/>)'
        r'(?:(?!<title\b).)*?</title>(.*)$', re.DOTALL),
}


#: A quotation mark that stands only in a tag: the ESV has no other. SWORD
#: hands the tag on, and stripping it took the mark away.
_QUOTE_MARK_RE = re.compile(r'<q\b[^>]*\bmarker="([^"<>]+)"[^>]*/>')


def _verse_html(mod: Any, module_name: str) -> str:
    """The verse `mod` stands on, with what _LOST_TEXT finds put back and its
    quotation marks as text."""
    fault = _LOST_TEXT.get(module_name)
    lost = fault.search(str(mod.getRawEntry())) if fault else None
    html = _QUOTE_MARK_RE.sub(r'\1', str(mod.renderText()))
    return html + _NOTE_RE.sub('', lost.group(1)) if lost else html


def _load_chapter_for_index(module_name: str, book: str,
                            chapter: int) -> Verses:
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
                    _set_system(vk, v11n)
                except Exception:
                    _sword_log.exception('unknown versification %r in %s',
                                         v11n, module_name)
            vk.setText(f'{book} {chapter}:1')
            verse_max = vk.getVerseMax()
        except Exception:
            _sword_log.exception('%s %s not found in %s', book, chapter, module_name)
            return []
        results = []
        if lines is None:
            lines = [(v, book, chapter, v) for v in range(1, verse_max + 1)]
        has_raw = hasattr(mod, 'getRawEntry')
        src_type = (mod.getConfigEntry('SourceType') or '').strip().upper()
        # Most SWORD Bibles are unencrypted OSIS/GBF/Plain where stripping
        # notes/tags from getRawEntry() produces the same searchable text as
        # renderText() ~6x faster. Any verse carrying preverse headings,
        # textual variants, GBF footnote markers, or nested/unclosed notes
        # falls back to _verse_html() so SWORD's own filters handle it, and so
        # does a Hebrew Bible with chant marks: the page leaves them out, and
        # in the index they would part a word where they stand.
        fast_raw = (has_raw
                    and src_type in ('OSIS', 'PLAIN', 'GBF', '')
                    and module_name not in _LOST_TEXT
                    and mod.getConfigEntry('CipherKey') is None
                    and not any(str(v) == 'UTF8Cantillation'
                                for v in mod.getConfigMap().values()))
        failed = ''
        for v, _m_book, m_ch, m_v in lines:
            try:
                if m_ch != vk.getChapter():
                    vk.setText(f'{book} {m_ch}:1')
                vk.setVerse(m_v)
                mod.setKey(vk)
                if fast_raw:
                    raw = str(mod.getRawEntry())
                    if not raw:
                        results.append((v, ''))
                        continue
                    if ('x-preverse' not in raw and 'x-variant' not in raw
                            and '<RF' not in raw and '<Rx' not in raw):
                        if '<note' in raw:
                            if _MILESTONE_NOTE_RE.search(raw):
                                results.append((v, _verse_html(mod, module_name)))
                            else:
                                cleaned = _NOTE_RE.sub('', raw)
                                if '<note' in cleaned or '</note>' in cleaned:
                                    results.append((v, _verse_html(mod, module_name)))
                                else:
                                    results.append((v, cleaned))
                        else:
                            results.append((v, raw))
                        continue
                    results.append((v, _verse_html(mod, module_name)))
                    if 'x-preverse' in raw:
                        before = _collect_entry_attrs(mod)[3]
                        if before:
                            _give_back(results, {}, _TITLE_RE.sub('', before))
                else:
                    results.append((v, _verse_html(mod, module_name)))
                    if has_raw and 'x-preverse' in str(mod.getRawEntry()):
                        before = _collect_entry_attrs(mod)[3]
                        if before:
                            _give_back(results, {}, _TITLE_RE.sub('', before))
            except Exception as e:
                failed = repr(e)       # not e: its traceback holds SWORD objects
                continue
        if failed:
            _log_unread(module_name, book, chapter, failed)
        return results


def load_chapter(module_name: str, book: str, chapter: int) -> Verses:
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
                    _set_system(vk, v11n)
                except Exception:
                    _sword_log.exception('unknown versification %r in %s',
                                         v11n, module_name)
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
        failed = ''
        is_bible = str(mod.getType()) == 'Biblical Texts'
        carried = ''        # titles the verse before ends on
        for v, _m_book, m_ch, m_v in lines:
            try:
                if m_ch != vk.getChapter():
                    vk.setText(f'{book} {m_ch}:1')
                vk.setVerse(m_v)
                mod.setKey(vk)
                results.append((v, _verse_html(mod, module_name)))
            except Exception as e:
                failed = repr(e)
                continue
            v_notes, v_heads, v_titles, before = _collect_entry_attrs(mod)
            if is_bible:
                above, late = carried, ''
                if v_heads or v_titles:
                    own, late = _stray_titles(str(mod.getRawEntry()))
                    if own or late:
                        v_heads = _titles_from_raw(own)
                html, first, last = lift_titles(results[-1][1])
                results[-1] = (v, html)
                above, carried = above + first, last + late
                if above:
                    v_heads = _titles_from_raw(above) + v_heads
                    v_titles = _scripture_titles_from_raw(above) + v_titles
            if v_notes:
                notes[v] = v_notes
            if v_heads:
                headings[v] = v_heads
            if v_titles:
                titles[v] = v_titles
            if before:
                _give_back(results, notes, before)
        if carried:                     # no verse follows: they stay here
            results[-1] = (results[-1][0], f'{results[-1][1]} {carried}')

        if failed:
            _log_unread(module_name, book, chapter, failed)
        _cache_chapter(key, results, notes, headings, titles)
        return results


_DEFAULT_LOAD_CHAPTER = load_chapter


def _give_back(results: Verses, notes: dict[int, list[Footnote]],
               text: str) -> None:
    """Put the last line's `text` from _verse_text_from_raw on the end of the
    line before it, with its footnotes. A page's first line has none before
    it and keeps the words itself."""
    v, html = results[-1]
    if len(results) == 1:
        results[-1] = (v, f'{text} {html}')
        return
    before, before_html = results[-2]
    moved = set(_NOTE_ANCHOR_RE.findall(text))
    own = notes.get(v, [])
    taken = notes.get(before, [])
    top = max((int(n[0]) for n in taken if n[0].isdigit()), default=0)
    text = _NOTE_ANCHOR_RE.sub(lambda m: str(top + int(m.group())), text)
    results[-2] = (before, f'{before_html} {text}')
    if moved:
        notes[before] = taken + [(str(top + int(n)), kind, body)
                                 for n, kind, body in own if n in moved]
        notes[v] = [n for n in own if n[0] not in moved]


def _collect_entry_attrs(
        mod: Any) -> tuple[list[Footnote], list[str], list[str], str]:
    """Collect footnotes, section headings, scripture titles and the text
    that belongs to the verse before, in a single walk of
    `mod.getEntryAttributesMap()`, avoiding four SWIG map traversals
    per verse."""
    v_notes = []
    v_heads = []
    v_titles = []
    v_before = ''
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
                        before = _verse_text_from_raw(raw)
                        if before:
                            v_before += before
                        else:
                            v_heads.extend(_titles_from_raw(raw))
                        v_titles.extend(_scripture_titles_from_raw(raw))
    except Exception:
        _sword_log.exception('entry attribute read failed')
    if len(v_notes) > 1:
        v_notes.sort(key=lambda t: int(t[0]) if t[0].isdigit() else 0)
    return v_notes, v_heads, v_titles, v_before


def _collect_footnotes(mod: Any) -> list[Footnote]:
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


def chapter_footnotes(module_name: str, book: str,
                      chapter: int) -> dict[int, list[Footnote]]:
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
_NOTE_RE = re.compile(r'<note\b[^>]*>.*?</note>', re.DOTALL)
_MILESTONE_NOTE_RE = re.compile(r'<note\b[^>]*/>')
_NOTE_ANCHOR_RE = re.compile(r'(?<=swordFootnote=")\d+')


def _titles_from_raw(raw: str) -> list[str]:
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


def _scripture_titles_from_raw(raw: str) -> list[str]:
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


def _verse_text_from_raw(raw: str) -> str:
    """A preverse blob that holds text of the verse before it, or ''.

    Some modules break a verse across a list line or a section heading and
    file its last words here, before the next verse: BSB in 66 places
    (Numbers 1:32, "From the sons of Ephraim…"), LBLA and NBLA in four. The
    headings among those words stay with them. What follows a scripture
    title belongs to it (see _scripture_titles_from_raw)."""
    matches = list(_TITLE_RE.finditer(raw))
    ends = [m.start() for m in matches[1:]] + [len(raw)]
    out = raw[:matches[0].start()] if matches else raw
    for m, end in zip(matches, ends):
        kind = _TITLE_TYPE_RE.search(m.group(1))
        if not kind or kind.group(1).lower() not in _SCRIPTURE_TITLE_TYPES:
            out += raw[m.start():end]
    plain = _STRIP_TAG_RE.sub('', _NOTE_RE.sub('', _TITLE_RE.sub('', out)))
    if not re.search(r'\w', plain):
        return ''
    return re.sub(r'(?<=</title>)\s+', '', out.strip())


def lift_titles(html: str) -> tuple[str, str, str]:
    """A Bible verse without the titles it opens or closes on, then those
    titles. The first belong above the verse and its number; the last head
    the verse that follows. One in the middle of a verse stays there."""
    if '<title' not in html:
        return html, '', ''
    first = last = ''
    while (m := _TITLE_RE.search(html)) and _is_bare(html[:m.start()]):
        first += m.group()
        html = html[:m.start()] + html[m.end():]
    for m in reversed(list(_TITLE_RE.finditer(html))):
        if not _is_bare(html[m.end():]):
            break
        last = m.group() + last
        html = html[:m.start()] + html[m.end():]
    return html, first, last


def _is_bare(html: str) -> bool:
    return not _STRIP_TAG_RE.sub('', html).strip()


_PREVERSE_RE = re.compile(
    r'<div\b(?=[^>]*x-preverse)[^>]*\bsID=.*?'
    r'<div\b(?=[^>]*x-preverse)[^>]*\beID=[^>]*>', re.DOTALL)


def _stray_titles(raw: str) -> tuple[str, str]:
    """All the titles above a verse, and those after its last word, for an
    entry whose titles SWORD mixes up; ('', '') for any other.

    SWORD keeps one of the titles marked as standing before the verse when
    some are outside the block for them. LBLA and NBLA set the speakers of
    the Song of Solomon that way after the verse, and RusSynodalLIO a psalm's
    own title after its heading."""
    rest = _PREVERSE_RE.sub('', raw)
    own = late = ''
    for m in _TITLE_RE.finditer(rest):
        if 'x-preverse' not in m.group(1):
            continue
        if not _is_bare(rest[:m.start()]) and _is_bare(
                _TITLE_RE.sub('', rest[m.end():])):
            late += m.group()
        else:
            own += m.group()
    if own or late:
        own = _NOTE_RE.sub('', ''.join(_PREVERSE_RE.findall(raw)) + own)
    return own, late


def _collect_preverse(mod: Any,
                      parse: Callable[[str], list[str]]) -> list[str]:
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


def chapter_titles(module_name: str, book: str,
                   chapter: int) -> dict[int, list[str]]:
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


def chapter_headings(module_name: str, book: str,
                     chapter: int) -> dict[int, list[str]]:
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


def module_marks_sections(module_name: str) -> bool:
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
            _sword_log.exception('heading probe failed for %s', module_name)
            continue
    _marks_sections[module_name] = found
    return found


def module_type(module_name: str | None) -> str | None:
    """Return the SWORD type string for a module: 'Biblical Texts', 'Commentaries', etc."""
    with _lock:
        m = _sync_meta_mgr()
        if module_name in _module_type_cache:
            return _module_type_cache[module_name]
        mod = m.getModule(module_name)
        val = str(mod.getType()) if mod else None
        _module_type_cache[module_name] = val
        return val


def module_has_footnotes(module_name: str) -> bool:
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
            _sword_log.exception('footnote probe failed for %s', module_name)
            return False


def is_devotional_module(module_name: str) -> bool:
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


def installed_devotional_modules() -> list[str]:
    """Return names of installed Daily Devotional modules."""
    return [n for n in module_names() if is_devotional_module(n)]


def _walk_ended(err: Any) -> bool:
    """Whether a popError() result says the walk ran off the end.

    popError() answers with a character, not a flag: '\x00' is success. Every
    non-empty Python string is truthy, so a bare `if mod.popError()` is true
    when nothing at all went wrong — it ended the flat walk below on its
    first pass and left the module with no table of contents.
    """
    if isinstance(err, str):
        return bool(err) and err[0] != '\x00'
    return bool(err)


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


def _locale_files(lang: str) -> Iterator[str]:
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


def book_abbreviations(lang: str) -> dict[str, str]:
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


def parse_osis_ref(osis_ref: str) -> Ref | None:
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


def chapter_in_index(module_name: str, book: str, chapter: int) -> bool:
    """True if any verse in the chapter physically exists in the module's
    index, independent of whether it decrypts.

    Lets the wrong-cipher-key check tell two empty-render cases apart: a
    compressed encrypted module with a bad key fails to decompress and
    returns nothing even though the data is there (index says yes), versus
    a genuine coverage gap (index says no).
    """
    with _lock:
        mod = mgr().getModule(module_name)
        if mod is None or not module_has_book(module_name, book):
            return False
        mapped = mapped_chapter(module_name, book, chapter)
        if mapped:
            book, chapter = mapped
        try:
            vk = Sword.VerseKey()
            v11n = mod.getConfigEntry('Versification')
            if v11n:
                try:
                    _set_system(vk, v11n)
                except Exception:
                    _sword_log.exception('unknown versification %r in %s',
                                         v11n, module_name)
            vk.setText(f'{book} {chapter}:1')
            verse_max = vk.getVerseMax()
        except Exception:
            _sword_log.exception('%s %s not found in %s', book, chapter, module_name)
            return False
        failed = ''
        for v in range(1, verse_max + 1):
            try:
                vk.setVerse(v)
                if mod.hasEntry(vk):
                    return True
            except Exception as e:
                failed = repr(e)
                continue
        if failed:
            _log_unread(module_name, book, chapter, failed)
    return False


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

_module_dc: dict[str | None, tuple[str, ...]] = {}  # module_name → (books, ...) of deuterocanon it really holds


# Versifications that carry zero deuterocanonical books in SWORD — lets
# module_books() and has_any_deuterocanon() skip the 17-book VerseKey loop.
_NO_DC_V11N = frozenset({'', 'KJV', 'MT'})


def module_books(module_name: str | None) -> tuple[str, ...]:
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


def has_any_deuterocanon(module_name: str) -> bool:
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


def chapter_count_in(module_name: str | None, book: str) -> int:
    """chapter_count for a book that may be outside the 66.

    The app-space (KJV) key governs the 66 — that is the space every stored
    reference is in. An appendix book has no app-space count at all: ask the
    default key for Tobit and it answers with Revelation's 22 chapters, or,
    once chapter_count catches that, with 1. It has to be counted against the
    module that actually holds it."""
    return chapter_count(book, None if book in _ALL_BOOKS else module_name)


@functools.cache
def _v11n_has_book(v11n: str, book: str) -> bool:
    """Whether a versification numbers one of the 66 at all. The Hebrew two
    (Leningrad, MT) stop at the Old Testament, and a key set to them clamps:
    John 3 read back Genesis 3 under John's name."""
    with _lock:
        app, own = Sword.VerseKey(), Sword.VerseKey()
        _set_system(own, v11n)
        app.setText(f'{book} 1:1')
        own.setText(f'{book} 1:1')
        return str(own.getOSISBookName()) == str(app.getOSISBookName())


def module_has_book(module_name: str | None, book: str) -> bool:
    """True when `module_name` can answer for `book`: for the 66, whether its
    versification numbers the book; for the rest, whether it holds text."""
    if book in _ALL_BOOKS:
        v11n = _module_v11n(module_name) if module_name else None
        return v11n is None or _v11n_has_book(v11n, book)
    return book in module_books(module_name)


def tagged_chapters(module_name: str, book: str, strong_num: str) -> list[int]:
    """The app-space chapters of `book` in which the module tags a word with
    this Strong's number. Reads the stored text without rendering it: half a
    second for a whole testament, against ten to render one."""
    if not module_has_book(module_name, book):
        return []
    tag = re.compile(rf'{strong_num[0]}0*{strong_num[1:]}(?!\d)', re.IGNORECASE)
    holds: dict[tuple[str, int], bool] = {}
    out = []
    for chapter in range(1, chapter_count_in(module_name, book) + 1):
        lines = chapter_lines(module_name, book, chapter)
        places = ({(b, c) for _k, b, c, _v in lines} if lines else
                  {mapped_chapter(module_name, book, chapter) or (book, chapter)})
        for place in places:
            if place not in holds:
                holds[place] = bool(tag.search(_stored_text(module_name, *place)))
        if any(holds[place] for place in places):
            out.append(chapter)
    return out


def _stored_text(module_name: str, book: str, chapter: int) -> str:
    """A chapter as its source stores it, in the module's own numbering."""
    import ebible_bridge
    if ebible_bridge.is_ebible_module(module_name):
        return ebible_bridge.stored_text(module_name, book, chapter)
    with _lock:
        mod = mgr().getModule(module_name)
        if mod is None:
            return ''
        vk = _verse_key(module_name)
        vk.setText(f'{book} {chapter}:1')
        if vk.getChapter() != chapter:
            return ''
        text = []
        for verse in range(1, vk.getVerseMax() + 1):
            vk.setVerse(verse)
            mod.setKey(vk)
            text.append(str(mod.getRawEntry()))
        return ' '.join(text)
