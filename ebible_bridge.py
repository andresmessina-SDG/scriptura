"""
ebible_bridge.py — eBible.org translation download, USFM parsing, SQLite storage.
Exposes the same load_chapter() shape as sword_bridge for transparent pane integration.
"""

import logging
import re
import csv
import io
import os
import sqlite3
import threading
from collections.abc import Callable
from typing import Any, TypeGuard
import zipfile

import paths
import search_query
import transfer
import verse_numbering
from _version import USER_AGENT

_log = logging.getLogger('scriptura.ebible')

# Database and catalog now live under XDG dirs. paths.* migrates the
# legacy in-tree copies on first call.
_DB  = paths.ebible_db_path()
_CAT = paths.ebible_catalog_path()

CATALOG_URL = 'https://ebible.org/Scriptures/translations.csv'
_USFM_URL   = 'https://ebible.org/Scriptures/{id}_usfm.zip'

PREFIX = 'eBible: '

# What the importer produced, stamped on each translation at download time.
# 1 = anything imported before the USFM parser kept Strong's numbers and split
#     markup out of the searchable text. Those rows were never stamped, so a
#     NULL reads as 1.
# 2 = Strong's numbers and split markup.
# 3 = the current parser: paragraph marks and heading codes no longer leak
#     into the text, and every heading is kept, in its place.
# Bump this whenever a parser change means an already-installed translation
# would gain something by being downloaded again — that is the whole point of
# the stamp: it is what lets the Module Manager offer Update only where an
# update would do something.
IMPORT_VERSION = 3

# ── USFM book-code → canonical name ──────────────────────────────────────────

_BOOK = {
    'GEN':'Genesis','EXO':'Exodus','LEV':'Leviticus','NUM':'Numbers',
    'DEU':'Deuteronomy','JOS':'Joshua','JDG':'Judges','RUT':'Ruth',
    '1SA':'1 Samuel','2SA':'2 Samuel','1KI':'1 Kings','2KI':'2 Kings',
    '1CH':'1 Chronicles','2CH':'2 Chronicles','EZR':'Ezra','NEH':'Nehemiah',
    'EST':'Esther','JOB':'Job','PSA':'Psalms','PRO':'Proverbs',
    'ECC':'Ecclesiastes','SNG':'Song of Solomon','ISA':'Isaiah',
    'JER':'Jeremiah','LAM':'Lamentations','EZK':'Ezekiel','DAN':'Daniel',
    'HOS':'Hosea','JOL':'Joel','AMO':'Amos','OBA':'Obadiah',
    'JON':'Jonah','MIC':'Micah','NAM':'Nahum','HAB':'Habakkuk',
    'ZEP':'Zephaniah','HAG':'Haggai','ZEC':'Zechariah','MAL':'Malachi',
    'MAT':'Matthew','MRK':'Mark','LUK':'Luke','JHN':'John',
    'ACT':'Acts','ROM':'Romans','1CO':'1 Corinthians','2CO':'2 Corinthians',
    'GAL':'Galatians','EPH':'Ephesians','PHP':'Philippians','COL':'Colossians',
    '1TH':'1 Thessalonians','2TH':'2 Thessalonians','1TI':'1 Timothy',
    '2TI':'2 Timothy','TIT':'Titus','PHM':'Philemon','HEB':'Hebrews',
    'JAS':'James','1PE':'1 Peter','2PE':'2 Peter','1JN':'1 John',
    '2JN':'2 John','3JN':'3 John','JUD':'Jude','REV':'Revelation',
    # alternate codes found in some eBible distributions
    'JOE':'Joel','EZE':'Ezekiel','NAH':'Nahum','ZEF':'Zephaniah',
    'SONG':'Song of Solomon',
}

# ── SQLite helpers ────────────────────────────────────────────────────────────

_conn_local = threading.local()


def _db() -> sqlite3.Connection:
    """Return a thread-local SQLite connection. Schema initialisation
    runs once per thread on first use; subsequent calls return the cached
    connection.

    Previously this opened a fresh connection on every call (with
    PRAGMA + CREATE TABLE IF NOT EXISTS + COMMIT each time), which became
    significant overhead on hot paths like load_chapter and the module
    picker's per-keystroke language probe. Threads are bounded (the main
    GLib loop + a handful of short-lived fetch threads), and SQLite
    connections aren't safe to share across threads without external
    locking — so thread-local storage is the simplest correct shape."""
    conn: sqlite3.Connection | None = getattr(_conn_local, 'conn', None)
    if conn is not None and getattr(_conn_local, 'path', None) == _DB:
        return conn
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    conn = sqlite3.connect(_DB)
    ver = conn.execute('PRAGMA user_version').fetchone()[0]
    if ver >= 5:
        _conn_local.conn = conn
        _conn_local.path = _DB
        return conn
    # WAL mode lets concurrent readers continue while a writer (translation
    # download) is in progress; default rollback mode would raise
    # "database is locked" on read during a long INSERT batch.
    try:
        conn.execute('PRAGMA journal_mode=WAL')
    except sqlite3.Error:
        pass
    conn.execute('''CREATE TABLE IF NOT EXISTS verses (
        translation TEXT, book TEXT, chapter INTEGER, verse INTEGER, text TEXT,
        markup TEXT,
        PRIMARY KEY (translation, book, chapter, verse))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS translations (
        id TEXT PRIMARY KEY, title TEXT, language TEXT, lang_code TEXT,
        copyright TEXT, license TEXT,
        source_date TEXT, import_version INTEGER)''')
    # Translator footnotes (\f…\f* in the USFM source). n is the 1-based
    # per-verse index matching the <note swordFootnote="n"/> anchor left in
    # the verse text — the same anchor shape SWORD's footnote filters emit,
    # so the pane's marker pipeline serves both backends. Translations
    # imported before this table existed have no rows here (and no anchors
    # in their text); a re-download re-imports with notes.
    conn.execute('''CREATE TABLE IF NOT EXISTS notes (
        translation TEXT, book TEXT, chapter INTEGER, verse INTEGER,
        n INTEGER, type TEXT, body TEXT,
        PRIMARY KEY (translation, book, chapter, verse, n))''')
    # Full-text search index over verse text (shared FTS5 grammar with the
    # SWORD backend — see search_query). External-content: the index points
    # at `verses` instead of duplicating the text. unicode61 tokenization
    # gives word-boundary matching (no more substring over-match) and folds
    # case + diacritics, so searches match across Greek/Hebrew pointing.
    conn.execute('''CREATE VIRTUAL TABLE IF NOT EXISTS verses_fts USING fts5(
        text, content='verses', content_rowid='rowid', tokenize='unicode61')''')
    # Triggers keep the index in lock-step with `verses`, so every
    # download/removal path maintains it automatically.
    conn.execute('''CREATE TRIGGER IF NOT EXISTS verses_ai AFTER INSERT ON verses BEGIN
        INSERT INTO verses_fts(rowid, text) VALUES (new.rowid, new.text);
    END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS verses_ad AFTER DELETE ON verses BEGIN
        INSERT INTO verses_fts(verses_fts, rowid, text) VALUES('delete', old.rowid, old.text);
    END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS verses_au AFTER UPDATE ON verses BEGIN
        INSERT INTO verses_fts(verses_fts, rowid, text) VALUES('delete', old.rowid, old.text);
        INSERT INTO verses_fts(rowid, text) VALUES (new.rowid, new.text);
    END''')
    # Schema version stamp. v1 = base tables; v2 = FTS index added; v3 =
    # notes table (created above — no data migration, old imports just have
    # no rows); v4 = `markup` column split out of `text`; v5 = the
    # `source_date` / `import_version` stamps on translations. When the layout
    # changes, bump this and add the migration steps in an `if ver < N`
    # block so existing user DBs upgrade in place.
    if ver < 1:
        conn.execute('PRAGMA user_version = 1')
    if ver < 2:
        # Backfill the FTS index for verses that existed before it was added.
        conn.execute("INSERT INTO verses_fts(verses_fts) VALUES('rebuild')")
        conn.execute('PRAGMA user_version = 2')
    if ver < 3:
        conn.execute('PRAGMA user_version = 3')
    if ver < 4:
        # `text` is what the FTS index reads, so it holds the plain reading
        # text and `markup` holds the tagged form. They were one column, which
        # meant every tag name was a searchable word: `who` matched all 5,001
        # red-letter verses through `<q who="Jesus">`. Rows imported before
        # this keep their markup in `text` and leave `markup` NULL — they read
        # correctly (COALESCE below) and their index stays as polluted as it
        # already was, until a re-download rewrites them.
        # A database created fresh already has the column from CREATE TABLE
        # above but still stamps 0, so this asks the table rather than the
        # version — the two disagree exactly once, on first run.
        cols = {r[1] for r in conn.execute('PRAGMA table_info(verses)')}
        if 'markup' not in cols:
            conn.execute('ALTER TABLE verses ADD COLUMN markup TEXT')
        conn.execute('PRAGMA user_version = 4')
    if ver < 5:
        # Two stamps recording what a translation was imported from and by.
        # Existing rows leave both NULL, which reads as "imported by an older
        # parser, from an unknown upstream date" — true, and exactly the state
        # update_reason() reports as stale. Same first-run disagreement as v4:
        # a fresh DB already has the columns from CREATE TABLE but stamps 0.
        cols = {r[1] for r in conn.execute('PRAGMA table_info(translations)')}
        if 'source_date' not in cols:
            conn.execute('ALTER TABLE translations ADD COLUMN source_date TEXT')
        if 'import_version' not in cols:
            conn.execute(
                'ALTER TABLE translations ADD COLUMN import_version INTEGER')
        conn.execute('PRAGMA user_version = 5')
    conn.commit()
    _conn_local.conn = conn
    _conn_local.path = _DB
    return conn

# ── Public API ────────────────────────────────────────────────────────────────

def is_ebible_module(name: object) -> TypeGuard[str]:
    return isinstance(name, str) and name.startswith(PREFIX)

def _tid(module_name: str) -> str:
    """Module key → DB translation id. The key embeds the id directly
    (PREFIX + id), so this just strips the prefix."""
    return module_name[len(PREFIX):]

def installed_translations() -> list[Any]:
    """Returns [(id, title, language, lang_code, copyright, license)]."""
    try:
        conn = _db()
        rows = conn.execute(
            'SELECT id, title, language, lang_code, copyright, license '
            'FROM translations ORDER BY title').fetchall()
        return rows
    except Exception:
        _log.exception('could not list the installed translations')
        return []

def module_names() -> list[str]:
    """Module keys for the pane dropdown: PREFIX + the stable
    translationId (the DB primary key), not the display title — two
    catalog rows can share a title, but ids are unique. The friendly
    title is resolved for display by display_name()."""
    return [f'{PREFIX}{r[0]}' for r in installed_translations()]


def display_name(module_name: str) -> str:
    """Friendly title for an eBible module key (PREFIX + id). When another
    installed translation shares the title, the id is appended so the two
    aren't indistinguishable in the dropdown. Falls back to the id if the
    translation isn't in the DB (e.g. read error)."""
    tid = module_name[len(PREFIX):]
    try:
        conn = _db()
        row = conn.execute(
            'SELECT title FROM translations WHERE id=?', (tid,)).fetchone()
        if not row or not row[0]:
            return tid
        title = row[0]
        shared = conn.execute(
            'SELECT COUNT(*) FROM translations WHERE title=?', (title,)
        ).fetchone()[0]
        return f'{title} ({tid})' if shared > 1 else title
    except Exception:
        _log.exception('no title for %s', tid)
        return tid


def module_language(module_name: str) -> str:
    """Return the 2-letter language code for an eBible module, or ''."""
    try:
        tid = module_name[len(PREFIX):]
        conn = _db()
        row = conn.execute(
            'SELECT lang_code FROM translations WHERE id=?', (tid,)
        ).fetchone()
        return (row[0] or '').strip().lower() if row else ''
    except Exception:
        _log.exception('no language for %s', module_name)
        return ''


def module_info(module_name: str) -> dict[str, str]:
    """Same shape as sword_bridge.module_info(): description / version /
    copyright / license / about / language / type — eBible only has a
    subset, the rest come back as ''."""
    info = {'name': module_name, 'description': '', 'version': '',
            'copyright': '', 'license': '', 'about': '', 'language': '',
            'type': 'eBible translation'}
    try:
        tid = module_name[len(PREFIX):]
        conn = _db()
        row = conn.execute(
            'SELECT title, language, lang_code, copyright, license '
            'FROM translations WHERE id=?', (tid,)
        ).fetchone()
        if row:
            # The title; row[1] is the language's own name ('Latine').
            info['description'] = row[0] or ''
            info['language']    = (row[2] or '').strip().lower()
            info['copyright']   = row[3] or ''
            info['license']     = row[4] or ''
    except Exception:
        _log.exception('no details for %s', module_name)
    return info

def installed_ids() -> set[str]:
    try:
        conn = _db()
        rows = conn.execute('SELECT id FROM translations').fetchall()
        return {r[0] for r in rows}
    except Exception:
        _log.exception('could not list the installed ids')
        return set()

_RE_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def source_date(entry: dict[str, Any]) -> str:
    """The catalogue's publication date for one translation, as an ISO
    string, or ''. UpdateDate is when eBible.org last rebuilt the download;
    sourceDate (when the translators last revised it) stands in when the
    first is missing. Anything not plain YYYY-MM-DD is dropped rather than
    compared — the file is a third party's CSV, and a date that cannot be
    ordered is worse than no date."""
    for key in ('UpdateDate', 'sourceDate'):
        value = (entry.get(key) or '').strip()
        if _RE_ISO_DATE.match(value):
            return value
    return ''


def import_stamps() -> dict[str, tuple[str, int]]:
    """{tid: (source_date, import_version)} for every installed translation.
    One query, because the Module Manager asks about every row at once."""
    try:
        conn = _db()
        rows = conn.execute(
            'SELECT id, source_date, import_version FROM translations'
        ).fetchall()
        return {r[0]: (r[1] or '', r[2] or 1) for r in rows}
    except Exception:
        _log.exception('could not read the import stamps')
        return {}


def update_reason(stamp: tuple[str, int] | None,
                  entry: dict[str, Any]) -> str | None:
    """Why an installed translation would gain from being downloaded again:
    'parser', 'source', or None when it is current.

    'parser' comes first because a copy imported by an older parser is behind
    whatever the catalogue says, and its own source date was never recorded —
    there is nothing to compare. Downloading fixes both at once."""
    if not stamp:
        return None
    installed_date, version = stamp
    if (version or 1) < IMPORT_VERSION:
        return 'parser'
    catalog_date = source_date(entry or {})
    if catalog_date and installed_date and catalog_date > installed_date:
        return 'source'
    return None


# ── Versification ────────────────────────────────────────────────────────────
# App-space references are KJV-shaped (GUIDANCE invariant 3). eBible ships
# whole versifications that are not: the Clementine Vulgate and the Russian
# Synodal both merge Hebrew Psalms 9 and 10 into one psalm, so every psalm
# from there to 147 sits one number behind, and app-space Psalm 23 rendered
# the text of Hebrew Psalm 24. Unlike a SWORD module, an eBible download
# carries no Versification field to read — the catalogue has no such column —
# so the system is inferred from the imported text itself.
#
# The fingerprint is the verse count of every chapter. Two versifications
# that number the same text differently disagree about where chapters end,
# and SWORD publishes its own tables to compare against: the Vulgate's
# Psalm 9 runs to 39 verses where the KJV's stops at 20. Measured over the
# five installed translations the split is unambiguous — the three KJV texts
# match KJV exactly, latVUC fits Vulg at 0.994 against 0.842 for its nearest
# non-Synodal rival, russyn fits Synodal at 0.998.
#
# Detection costs one grouped query and a KJV table walk (~12 ms), and only
# builds the other sixteen tables when a translation fails to be KJV. It is
# memoised per process rather than stored: no schema change, no migration,
# and a re-import cannot leave a stale answer behind.

#: Candidate systems in preference order. KJV leads so that a text matching
#: several equally well — NRSV is identical across the 66 books, and a
#: New-Testament-only translation matches nearly everything — stays app-keyed.
_V11N_CANDIDATES = ('KJV', 'Synodal', 'Vulg', 'SynodalProt', 'Catholic',
                    'Catholic2', 'German', 'LXX', 'Leningrad', 'Luther',
                    'MT', 'NRSV', 'NRSVA', 'Orthodox', 'Segond', 'Calvin',
                    'DarbyFr')

#: How far a rival must beat KJV before its numbering is adopted. The real
#: cases clear this by 0.14; a translation that merely drops a disputed verse
#: or two does not, and keeps today's behaviour.
_V11N_MARGIN = 0.02

_v11n_cache: dict[str, str | None] = {}  # tid → versification name | None
_verse_max_cache: dict[str, dict[tuple[str, int], int]] = {}  # versification name → {(book, chapter): max verse}
_v11n_lock = threading.Lock()
_v11n_gen = 0


def _canonical_books() -> Any:
    """The canonical book names, in canonical order, without duplicates —
    _BOOK maps several USFM codes onto some of them."""
    seen = []
    for name in _BOOK.values():
        if name not in seen:
            seen.append(name)
    return seen


def _verse_max_profile(v11n: str) -> dict[tuple[str, int], int]:
    """{(book, chapter): last verse number} for one versification system.
    Books the system does not hold are absent rather than guessed at."""
    with _v11n_lock:
        cached = _verse_max_cache.get(v11n)
    if cached is not None:
        return cached
    import Sword
    import sword_bridge
    out = {}
    with sword_bridge._lock:
        for book in _canonical_books():
            try:
                vk = Sword.VerseKey()
                vk.setVersificationSystem(v11n)
                vk.setText(f'{book} 1:1')
                if sword_bridge._book_name(vk).lower() != book.lower():
                    continue
                for ch in range(1, vk.getChapterMax() + 1):
                    vk.setChapter(ch)
                    out[(book, ch)] = vk.getVerseMax()
            except Exception:
                _log.exception('no verse counts for %s in %s', book, v11n)
                continue
    with _v11n_lock:
        _verse_max_cache[v11n] = out
    return out


def _chapter_ends(tid: str) -> dict[tuple[str, int], int]:
    """{(book, chapter): last verse number} as actually imported."""
    try:
        conn = _db()
        return {(b, ch): mx for b, ch, mx in conn.execute(
            'SELECT book, chapter, MAX(verse) FROM verses '
            'WHERE translation=? GROUP BY book, chapter', (tid,))}
    except Exception:
        _log.exception('no chapter ends for %s', tid)
        return {}


def _fit(observed: dict[tuple[str, int], int], v11n: str) -> float | None:
    """What fraction of this translation's chapters end where `v11n` says
    they should, or None when the two share no chapter."""
    table = _verse_max_profile(v11n)
    shared = [k for k in observed if k in table]
    if not shared:
        return None
    return sum(1 for k in shared if observed[k] == table[k]) / len(shared)


def _detect_v11n(tid: str) -> str | None:
    """The versification `tid` was numbered in, or None for app-keyed."""
    observed = _chapter_ends(tid)
    if not observed:
        return None
    if all(observed.get(chapter) == end for chapter, end
           in verse_numbering.TELLING_ENDS.items()):
        return verse_numbering.REINA_VALERA
    kjv = _fit(observed, 'KJV')
    if kjv is None or kjv == 1.0:
        return None
    best, score = None, kjv
    for name in _V11N_CANDIDATES[1:]:
        fit = _fit(observed, name)
        if fit is not None and fit > score:
            best, score = name, fit
    if best is None or score - kjv < _V11N_MARGIN:
        return None
    _log.info('%s numbered in %s (fit %.3f, KJV %.3f)', tid, best, score, kjv)
    return best


def module_v11n(module_name: str) -> str | None:
    """The versification an eBible module is numbered in, or None when it
    matches the app space. Same contract as sword_bridge._module_v11n,
    which delegates here so that one mapping layer serves both backends."""
    tid = _tid(module_name)
    with _v11n_lock:
        if tid in _v11n_cache:
            return _v11n_cache[tid]
        gen = _v11n_gen
    try:
        detected = _detect_v11n(tid)
    except Exception:
        _log.exception('versification detection failed for %s', tid)
        detected = None
    with _v11n_lock:
        if gen == _v11n_gen:
            _v11n_cache[tid] = detected
    return detected


def _forget_v11n(tid: str | None=None) -> None:
    """Drop cached detections — one translation's, or all of them. A
    re-import can change the numbering under us."""
    global _v11n_gen
    with _v11n_lock:
        _v11n_gen += 1
        if tid is None:
            _v11n_cache.clear()
        else:
            _v11n_cache.pop(tid, None)


def _module_ref(module_name: str, book: str, chapter: int) -> tuple[str, int]:
    """App-space (book, chapter) → the (book, chapter) this module files
    that text under. The lazy import is sword_bridge's own: the mapping
    tables belong to the SWORD engine, and only a mapped module pays for
    reaching them."""
    if module_v11n(module_name) is None:
        return book, chapter
    import sword_bridge
    return sword_bridge.mapped_chapter(module_name, book, chapter) \
        or (book, chapter)


def _chapter_rows(module_name: str, book: str, chapter: int,
                  rows_for: Callable[[str, int], list[Any]]) -> list[Any]:
    """Rows for an app chapter, keyed as the pane addresses them.

    `rows_for(m_book, m_chapter)` fetches one module chapter's rows, verse
    first. Most chapters are one module chapter read whole; the few that a
    merge or split redraws are picked line by line from sword_bridge's table,
    for the reason given there."""
    m_book, m_chapter = _module_ref(module_name, book, chapter)
    # Even 9 → 9 needs its line table: the module's Psalm 9 also holds
    # app Psalm 10. An unchanged chapter number does not mean identical text.
    import sword_bridge
    lines = sword_bridge.chapter_lines(module_name, book, chapter)
    if lines is None:
        return rows_for(m_book, m_chapter)
    by_ref: dict[Any, Any] = {}
    for m_ch in sorted({ln[2] for ln in lines}):
        for row in rows_for(m_book, m_ch):
            by_ref.setdefault((m_ch, row[0]), []).append(row[1:])
    return [(key, *rest) for key, _b, m_ch, m_v in lines
            for rest in by_ref.get((m_ch, m_v), ())]


def load_chapter(module_name: str, book: str,
                 chapter: int) -> list[tuple[int, str]]:
    """Returns [(verse_num, html_text)] — same shape as sword_bridge.load_chapter().

    `book`/`chapter` arrive in app space; a Vulgate or Synodal translation
    files the same text one psalm back, so the reference is mapped before
    the query. Verse numbers inside the chapter stay the module's own, as
    they do for a mapped SWORD module — a Vulgate psalter shows its printed
    numbering, and the pane translates at the tag level.

    The titles a verse opens on are left out: see chapter_headings."""
    import sword_bridge
    return [(v, sword_bridge.lift_titles(html)[0].lstrip())
            for v, html in _stored_chapter(module_name, book, chapter)]


def chapter_headings(module_name: str, book: str,
                     chapter: int) -> dict[int, list[str]]:
    """{verse: [heading, …]} — same shape as sword_bridge.chapter_headings."""
    import sword_bridge
    return _titles_above(module_name, book, chapter,
                         sword_bridge._titles_from_raw)


def chapter_titles(module_name: str, book: str,
                   chapter: int) -> dict[int, list[str]]:
    """{verse: [title, …]} — psalm titles and the letters of Psalm 119, same
    shape as sword_bridge.chapter_titles."""
    import sword_bridge
    return _titles_above(module_name, book, chapter,
                         sword_bridge._scripture_titles_from_raw)


def module_marks_sections(module_name: str) -> bool:
    """Whether this translation has section headings, asked of the chapters
    sword_bridge asks: three quick queries, so nothing is kept."""
    import sword_bridge
    return any(chapter_headings(module_name, book, chapter)
               for book, chapter in sword_bridge._SECTION_PROBE)


def _titles_above(module_name: str, book: str, chapter: int,
                  parse: Callable[[str], list[str]]) -> dict[int, list[str]]:
    import sword_bridge
    found = {v: parse(sword_bridge.lift_titles(html)[1])
             for v, html in _stored_chapter(module_name, book, chapter)}
    return {v: titles for v, titles in found.items() if titles}


def _stored_chapter(module_name: str, book: str,
                    chapter: int) -> list[tuple[int, str]]:
    tid = _tid(module_name)
    try:
        conn = _db()
        return _chapter_rows(module_name, book, chapter, lambda b, ch: list(
            conn.execute(
                'SELECT verse, COALESCE(markup, text) FROM verses '
                'WHERE translation=? AND book=? AND chapter=? ORDER BY verse',
                (tid, b, ch)).fetchall()))
    except Exception:
        _log.exception('%s %s failed to load from %s', book, chapter, module_name)
        return []

def stored_text(module_name: str, book: str, chapter: int) -> str:
    """A chapter's markup as stored, in the translation's own numbering."""
    try:
        return ' '.join(markup for (markup,) in _db().execute(
            'SELECT COALESCE(markup, text) FROM verses '
            'WHERE translation=? AND book=? AND chapter=? ORDER BY verse',
            (_tid(module_name), book, chapter)))
    except Exception:
        _log.exception('%s %s failed to load from %s', book, chapter, module_name)
        return ''


def chapter_footnotes(module_name: str, book: str,
                      chapter: int) -> dict[int, list[Any]]:
    """{verse: [(marker_index, type, body_html), …]} — same shape as
    sword_bridge.chapter_footnotes. marker_index is the string matching
    the swordFootnote="N" anchor in the stored verse text.

    Mapped the same way as load_chapter, or the notes would belong to a
    different chapter than the text they annotate."""
    tid = _tid(module_name)
    try:
        conn = _db()
        rows = _chapter_rows(module_name, book, chapter, lambda b, ch: list(
            conn.execute(
                'SELECT verse, n, type, body FROM notes '
                'WHERE translation=? AND book=? AND chapter=? '
                'ORDER BY verse, n', (tid, b, ch)).fetchall()))
    except Exception:
        _log.exception('footnotes of %s %s failed in %s', book, chapter, module_name)
        return {}
    out: dict[Any, Any] = {}
    for v, n, t, body in rows:
        out.setdefault(v, []).append((str(n), t, body))
    return out


def module_has_footnotes(module_name: str) -> bool:
    """True if any stored note exists for this translation. Translations
    imported before notes were kept return False until re-downloaded."""
    try:
        conn = _db()
        return conn.execute(
            'SELECT 1 FROM notes WHERE translation=? LIMIT 1',
            (_tid(module_name),)).fetchone() is not None
    except Exception:
        _log.exception('footnote probe failed for %s', module_name)
        return False


def search_module(module_name: str, query: str, case_sensitive: bool=False,
                  **_kwargs: Any) -> list[tuple[str, int, int, str]]:
    """Full-text verse search via the FTS5 index, using the shared query
    grammar (phrase / AND / OR / exclude / prefix — see search_query).

    FTS5 (unicode61) tokenization is word-boundary and case/diacritic
    insensitive, so 'art' no longer matches 'heart' and a query matches across
    Greek/Hebrew pointing. case_sensitive=True post-filters the matched text
    for the original-case terms. Returns [(book, ch, v, text)], with a
    truncation sentinel row when the result set is capped.

    Stored rows carry the translation's own numbering; the refs handed back
    are app-space, matching what the SWORD index stores and what the result
    list, the pane and the cross-reference panel all speak. Mapping happens
    here rather than in the index so that a translation whose versification
    is only recognised later needs no rebuild."""
    match = search_query.build_match(query)
    if match is None:
        return []
    tid = _tid(module_name)
    try:
        conn = _db()
        rows = conn.execute(
            'SELECT v.book, v.chapter, v.verse, v.text FROM verses v '
            'WHERE v.translation=? AND v.rowid IN '
            '(SELECT rowid FROM verses_fts WHERE verses_fts MATCH ?) '
            'ORDER BY v.rowid', (tid, match)).fetchall()
        result = list(rows)
        if module_v11n(module_name) is not None:
            import sword_bridge
            result = [(*sword_bridge.module_ref_to_app(
                module_name, b, ch, v), text) for b, ch, v, text in result]
        if case_sensitive:
            result = [r for r in result
                      if search_query.case_matches(query, r[3])]
        if len(result) > 5000:
            result = result[:5000]
            result.append(('', 0, 0,
                'Showing first 5000 results — try a more specific search.'))
        return result
    except Exception:
        _log.exception('search failed')
        return []

def catalog_entries() -> list[dict[str, str]]:
    """Return cached eBible catalog as list of dicts, or []."""
    if not os.path.exists(_CAT):
        return []
    try:
        with open(_CAT, newline='', encoding='utf-8-sig') as f:
            return list(csv.DictReader(f))
    except Exception:
        _log.exception('could not read the eBible catalogue')
        return []

class TooFewVerses(RuntimeError):
    """A download parsed to no verses, or to under half of the installed
    copy's. Nothing on disk was changed."""

    def __init__(self, tid: str, got: int, had: int) -> None:
        super().__init__(f'{tid}: parsed {got} verses, {had} installed')
        self.tid, self.got, self.had = tid, got, had


# These are synchronous — always call from a background thread.

def download_catalog_sync() -> None:
    """Download and cache the eBible catalog CSV. Raises on failure."""
    # Lazy: pulls in http/ssl/email (~40 ms) — only needed for downloads.
    import urllib.request
    req = urllib.request.Request(CATALOG_URL, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read()
    # Write through a tmp + os.replace so a killed download can't leave a
    # truncated catalog that catalog_entries() would then parse partially.
    tmp = _CAT + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, _CAT)

def download_translation_sync(tid: str, entry: dict[str, Any],
                              on_status: Callable[..., Any] | None=None) -> None:
    """Download, parse, and store one translation. Raises on failure."""
    import urllib.request
    if on_status:
        on_status('download')
    url = _USFM_URL.format(id=tid)
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = transfer.read(r)

    if on_status:
        on_status('parse')
    verses = {}
    notes = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if re.search(r'\.(usfm|sfm)$', name, re.IGNORECASE):
                with z.open(name) as f:
                    content = f.read().decode('utf-8', errors='replace')
                file_verses, file_notes = _parse_usfm(content)
                verses.update(file_verses)
                notes.update(file_notes)

    conn = _db()
    had = conn.execute('SELECT COUNT(*) FROM verses WHERE translation=?',
                       (tid,)).fetchone()[0]
    # The old rows are deleted before the new ones go in, so a download that
    # parses to nothing, or to a fraction of the copy it replaces (eBible
    # changing its zip layout would do either), would leave an empty Bible
    # where a whole one stood. Refuse it, and keep what is there.
    if not verses or len(verses) < had // 2:
        raise TooFewVerses(tid, len(verses), had)

    if on_status:
        on_status('save')
    title     = (entry.get('shortTitle') or entry.get('translationId') or tid).strip()
    language  = (entry.get('languageName') or '').strip()
    lang_code = (entry.get('languageCode') or '').strip()
    copyright_= (entry.get('copyrightStatement') or '').strip()
    license_  = (entry.get('licenseType') or '').strip()
    src_date  = source_date(entry)

    # The download lane reuses this connection. Roll back on any failure,
    # or its next successful job would commit this partial replacement too.
    with conn:
        conn.execute('DELETE FROM verses      WHERE translation=?', (tid,))
        conn.execute('DELETE FROM notes       WHERE translation=?', (tid,))
        conn.execute('DELETE FROM translations WHERE id=?',         (tid,))
        conn.executemany(
            'INSERT OR REPLACE INTO verses '
            '(translation, book, chapter, verse, text, markup) '
            'VALUES (?,?,?,?,?,?)', _verse_rows(tid, verses))
        conn.executemany(
            'INSERT OR REPLACE INTO notes VALUES (?,?,?,?,?,?,?)',
            [(tid, b, c, v, n, t, body)
             for (b, c, v), lst in notes.items() if b
             for n, t, body in lst])
        # Named columns, not positional: the stamps were added after this table
        # shipped, and a bare VALUES (?,?,?,?,?,?) silently breaks on the next one.
        conn.execute(
            'INSERT OR REPLACE INTO translations '
            '(id, title, language, lang_code, copyright, license, '
            ' source_date, import_version) VALUES (?,?,?,?,?,?,?,?)',
            (tid, title, language, lang_code, copyright_, license_,
             src_date, IMPORT_VERSION))
    _forget_v11n(tid)

def remove_translation(tid: str) -> None:
    conn = _db()
    with conn:
        conn.execute('DELETE FROM verses      WHERE translation=?', (tid,))
        conn.execute('DELETE FROM notes       WHERE translation=?', (tid,))
        conn.execute('DELETE FROM translations WHERE id=?',         (tid,))
    _forget_v11n(tid)


def remove_module(module_name: str) -> None:
    """Remove an eBible translation by its pane module key (PREFIX + id)."""
    remove_translation(_tid(module_name))

# ── USFM parser ───────────────────────────────────────────────────────────────

# Block-level notes (span multiple lines). \f footnotes are captured into
# note bodies (see _parse_usfm); the rest are stripped: \x cross-references
# are a separate system out of scope here, \fe endnotes and \esb sidebars
# have no reading-pane surface.
_RE_FN  = re.compile(r'\\f\b(.*?)\\f\*',  re.DOTALL)
_RE_XR  = re.compile(r'\\x\b.*?\\x\*',   re.DOTALL)
_RE_EN  = re.compile(r'\\fe\b.*?\\fe\*',  re.DOTALL)
_RE_SB  = re.compile(r'\\esb\b.*?\\esbe\b', re.DOTALL)
# Placeholder a captured footnote leaves in the text until verse assembly
# renumbers it per verse and swaps in the <note swordFootnote="n"/> anchor.
_RE_NOTE_PH = re.compile(r'\[\[EBN_(\d+)\]\]')

# Line-start marker patterns
_RE_BOOK    = re.compile(r'^\\id\s+([A-Z1-9]{3})',   re.IGNORECASE)
_RE_CHAPTER = re.compile(r'^\\c\s+(\d+)')
_RE_VERSE   = re.compile(r'^\\v\s+(\d+)(?:-\d+)?\s*(.*)')
# Headings, and what stands on a line of its own above a verse: a speaker
# (\sp), a psalm's title (\d), a letter of Psalm 119 (\qa).
_RE_HEADING = re.compile(r'^\\(s\d?|ms\d?|sp|d|qa)\s+(.*)')
_TITLE_TYPES = {'d': ' type="psalm"', 'qa': ' type="acrostic"'}
# The \b matters: without it \pmo reads as \p and leaves "mo" in the text.
_RE_POETRY  = re.compile(r'^\\(q[cmr]?\d?|b)\b\s*(.*)')
_RE_PARA    = re.compile(r'^\\(?:p|m|pi\d?|mi|nb|ph\d?|pr|li\d?|pc|po)\b\s*(.*)')
_RE_CHAR    = re.compile(r'^\\(\+?[a-z]+\d*)\s')
# Markers to skip entirely (metadata, titles, references)
_RE_SKIP    = re.compile(
    r'^\\(?:ide|rem|sts|h|toc\d?|cl|mt\d?|mte\d?|imt\d?|imte?\d?'
    r'|periph|r|mr|sr|rq|va|vp|ca|cd|cp)\b')


_TAG_RE = re.compile(r'<[^>]+>')
_TITLE_RE = re.compile(r'<title[^>]*>.*?</title>', re.DOTALL)


def _plain_text(markup: str) -> str:
    """Marked-up verse → the reading text alone, for the search index.

    The index is external-content over `verses.text`, so whatever sits in
    that column is what a reader can match — tag names included. Stripping
    them here is what keeps `who`, `lemma` and `strong` from behaving as
    words that appear in thousands of verses. Headings are not the text.
    """
    return _TAG_RE.sub('', _TITLE_RE.sub('', markup)).strip()


def _verse_rows(tid: str, verses: Any) -> list[Any]:
    """Parsed verses → the rows stored for one translation.

    Which column a verse lands in is the whole point of the split, and it
    sat inline in a network-bound import where no test could reach it, so
    it lives here instead: `text` always plain, `markup` only when the
    verse actually carries any.
    """
    rows = []
    for (book, chapter, verse), markup in verses.items():
        if not book:
            continue
        plain = _plain_text(markup)
        rows.append((tid, book, chapter, verse, plain,
                     markup if markup != plain else None))
    return rows


_STRONG_ATTR_RE = re.compile(r'strong\s*=\s*"([^"]*)"', re.IGNORECASE)
_STRONG_NUM_RE = re.compile(r'[GHgh]\d+')


def _word_tag(m: re.Match[str]) -> str:
    r"""One \w…\w* word → `<w lemma="strong:…">word</w>`, or the bare word.

    eBible writes the number zero-padded and comma-joined when one rendered
    word stands for two originals (`\w nada|strong="G3761,G1520"\w*`); SWORD
    writes `lemma="strong:G3761 strong:G1520"` unpadded, and that is the form
    pane._extract_segments splits and the lexicon keys on. Normalising here
    rather than at lookup keeps every consumer — word tagging, the hover
    underline, the lexicon panel — on the single existing convention.

    A word carrying no strong attribute keeps only its text: an empty tag
    would give the lexicon nothing to look up and still cost a segment.
    """
    word, _, attrs = m.group(1).partition('|')
    nums = []
    for value in _STRONG_ATTR_RE.findall(attrs):
        for part in value.split(','):
            part = part.strip()
            if _STRONG_NUM_RE.fullmatch(part):
                # G0746 → G746. SWORD does not zero-pad, so a padded number
                # would miss every lexicon entry while looking well-formed.
                nums.append(part[0].upper() + (part[1:].lstrip('0') or '0'))
    if not nums:
        return word
    lemma = ' '.join(f'strong:{n}' for n in nums)
    return f'<w lemma="{lemma}">{word}</w>'


def _apply_char(text: str) -> str:
    """
    Convert USFM inline character markers to SWORD-compatible HTML understood
    by page_markup._html_to_markup():
      \\wj...\\wj*   → <q who="Jesus">...</q>      (red letter)
      \\add...\\add* → <transChange type="added">   (italic translator addition)
      \\em/\\it      → <i>...</i>
      \\title        → <title>...</title>            (bold heading)
      everything else → plain text (markers stripped)
    """
    # Nested character markers carry a '+' right after the backslash
    # (\+wj ... \+wj*). Drop the '+' so the rules below — which match the
    # plain \wj form — handle nested markers too instead of leaking raw tags.
    text = re.sub(r'\\\+', r'\\', text)
    # Alternate / published verse-number spans
    text = re.sub(r'\\(?:va|vp|ca)\s.*?\\(?:va|vp|ca)\*', '', text, flags=re.DOTALL)
    # Words of Jesus → red letter
    text = re.sub(r'\\wj\s(.*?)\\wj\*',
                  r'<q who="Jesus">\1</q>', text, flags=re.DOTALL)
    # Translator additions → italic
    text = re.sub(r'\\add\s(.*?)\\add\*',
                  r'<transChange type="added">\1</transChange>', text, flags=re.DOTALL)
    # Emphasis / italic / bold-italic
    text = re.sub(r'\\(?:em|it|bdit)\s(.*?)\\(?:em|it|bdit)\*',
                  r'<i>\1</i>', text, flags=re.DOTALL)
    # Bold — strip markers, keep text (pane doesn't style inline bold, text survives)
    text = re.sub(r'\\bd\s(.*?)\\bd\*', r'\1', text, flags=re.DOTALL)
    # Divine name, small caps, keyword, ordinal, superscript — keep text
    text = re.sub(r'\\(?:nd|sc|k|ord|sup|fk|fl|fr|ft|fq|fqa)\s(.*?)\\(?:nd|sc|k|ord|sup|fk|fl|fr|ft|fq|fqa)\*',
                  r'\1', text, flags=re.DOTALL)
    # Strong's word attributes → the <w> shape pane._extract_segments reads.
    text = re.sub(r'\\w\s(.*?)\\w\*', _word_tag, text, flags=re.DOTALL)
    # Quoted book / proper name markup
    text = re.sub(r'\\(?:pn|png|addpn|qt)\s(.*?)\\(?:pn|png|addpn|qt)\*',
                  r'\1', text, flags=re.DOTALL)
    # Remove any remaining opening character markers (\marker<space>)
    text = re.sub(r'\\[a-zA-Z]+\d*\+?\s', '', text)
    # Remove any remaining closing markers (\marker*)
    text = re.sub(r'\\[a-zA-Z]+\d*\+?\*', '', text)
    # Clean whitespace: collapse runs but preserve intentional newlines (poetry)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'[ \t]*\n[ \t]*', '\n', text)
    return text.strip()


def _note_body(inner: str) -> str:
    """One \\f…\\f* note's internals → body HTML in the dialect
    _apply_char emits (page_markup._html_to_markup renders it in the peek):
    \\fr origin reference → bold, quoted/keyword text (\\fq \\fqa \\fk
    \\fl) → italic, \\ft and untagged text → plain. Footnote content
    markers are usually unpaired — each runs to the next marker — so
    this walks marker/text tokens instead of matching pairs."""
    inner = re.sub(r'\\\+', r'\\', inner)          # nested \+marker forms
    inner = re.sub(r'^\s*[^\s\\]\s+', '', inner)   # the caller ('+' = auto)
    out = []
    style = 'ft'
    for tok in re.split(r'(\\[a-z]+\d*\*?)', inner):
        if tok.startswith('\\'):
            style = 'ft' if tok.endswith('*') else tok[1:]
            continue
        text = tok.strip()
        if not text:
            continue
        if style == 'fr':
            out.append(f'<hi type="bold">{text}</hi>')
        elif style in ('fq', 'fqa', 'fk', 'fl'):
            out.append(f'<i>{text}</i>')
        else:
            out.append(text)
    return ' '.join(out)


def _parse_usfm(content: str) -> Any:
    """
    Parse one USFM file into a pair:
      {(book, chapter, verse): html_text},
      {(book, chapter, verse): [(n, type, body_html), …]}   (footnotes)

    Output html_text is compatible with page_markup._html_to_markup():
      • Red-letter words in <q who="Jesus">…</q>
      • Translator additions in <transChange type="added">…</transChange>
      • Section / psalm headings in <title>…</title> before the words they head
      • Poetry lines indented with em-spaces and separated by newlines
      • Footnotes become <note swordFootnote="n"/> anchors (bodies in the
        second dict); cross-references and metadata fully stripped
    """
    # Strip the note types we don't keep, then capture \f footnotes into
    # per-file bodies, leaving a placeholder that verse assembly (flush)
    # renumbers per verse. Strips run first so a footnote inside a
    # stripped sidebar vanishes with it.
    for pat in (_RE_XR, _RE_EN, _RE_SB):
        content = pat.sub('', content)
    bodies = []

    def _stash(m: re.Match[str]) -> str:
        body = _note_body(m.group(1))
        if not body:
            return ''
        bodies.append(body)
        return f'[[EBN_{len(bodies) - 1}]]'

    content = _RE_FN.sub(_stash, content)

    verses: dict[Any, Any] = {}
    notes: dict[Any, Any] = {}
    book    = None
    chapter = None
    vnum    = None
    parts: list[str] = []       # text segments for the current verse
    heads: list[str] = []     # headings waiting for the words they head
    pre: list[str] = []       # text after \c but before the first \v

    def flush() -> None:
        if book and chapter is not None and vnum is not None and parts:
            raw = ' '.join(parts)
            raw = re.sub(r'[ \t]+',       ' ',  raw)   # collapse inline spaces
            raw = re.sub(r'[ \t]*\n[ \t]*', '\n', raw) # clean around newlines
            raw = _apply_char(raw)
            vnotes = []

            def _anchor(m: re.Match[str]) -> str:
                vnotes.append((len(vnotes) + 1, '', bodies[int(m.group(1))]))
                return f'<note swordFootnote="{len(vnotes)}"/>'

            raw = _RE_NOTE_PH.sub(_anchor, raw)
            if raw:
                verses[(book, chapter, vnum)] = raw
                if vnotes:
                    notes[(book, chapter, vnum)] = vnotes
        parts.clear()

    def add(text: str) -> None:
        """Words that go on with the verse, or stand before the first one."""
        if vnum is None:
            pre.append(text)
            return
        parts.extend(heads)
        heads.clear()
        parts.append(text)

    def close_book() -> None:
        if vnum is not None:
            parts.extend(heads)       # the last verse has none after it
        heads.clear()
        flush()

    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue

        # ── Book identifier ───────────────────────────────────────────────────
        m = _RE_BOOK.match(line)
        if m:
            close_book()
            book    = _BOOK.get(m.group(1).upper())
            chapter = vnum = None
            pre.clear()
            continue

        # ── Chapter ───────────────────────────────────────────────────────────
        m = _RE_CHAPTER.match(line)
        if m:
            flush()
            vnum    = None
            chapter = int(m.group(1))
            pre.clear()
            continue

        # ── Section / psalm / descriptive heading ─────────────────────────────
        m = _RE_HEADING.match(line)
        if m:
            # A footnote in a heading has no verse to attach to, so it is
            # dropped. A psalm's title keeps its markup: it is Scripture.
            kind = _TITLE_TYPES.get(m.group(1), '')
            txt = _apply_char(_RE_NOTE_PH.sub('', m.group(2)))
            if not kind:
                txt = _TAG_RE.sub('', txt)
            if txt:
                heads.append(f'<title{kind}>{txt}</title>')
            continue

        # ── Metadata / reference lines to skip entirely ───────────────────────
        if _RE_SKIP.match(line):
            continue

        # ── Verse ─────────────────────────────────────────────────────────────
        m = _RE_VERSE.match(line)
        if m:
            rest = m.group(2).strip()
            if int(m.group(1)) == vnum:   # the number again, further on in
                add(rest)                 # the verse (Job 41:3 in the ERV)
                continue
            flush()
            vnum = int(m.group(1))
            parts.extend(heads)
            heads.clear()
            if pre:
                parts.extend(pre)
                pre.clear()
            if rest:
                parts.append(rest)
            continue

        # ── Poetry lines ──────────────────────────────────────────────────────
        m = _RE_POETRY.match(line)
        if m and (vnum is not None or chapter is not None):
            marker = m.group(1)
            rest   = m.group(2).strip()
            if marker == 'b':                       # stanza break
                (parts if vnum is not None else pre).append('\n')
            elif rest:
                level  = int(marker[-1]) if marker[-1:].isdigit() else 1
                indent = ' ' * level           # em-space per indent level
                add(f'\n{indent}{rest}')
            continue

        # ── Paragraph markers (may carry text after them) ─────────────────────
        m = _RE_PARA.match(line)
        if m:
            rest = m.group(1).strip()
            if rest and chapter is not None:
                add(rest)
            continue

        # ── Unknown marker: try to salvage any text content ───────────────────
        # A marker that closes on its line (\nd … \nd*) is part of the words,
        # and _apply_char reads it.
        m = _RE_CHAR.match(line)
        if line.startswith('\\') and not (m and f'\\{m.group(1)}*' in line):
            line = re.sub(r'^\\[a-zA-Z]+\d*\s*', '', line).strip()

        # ── Plain continuation text ───────────────────────────────────────────
        if line and chapter is not None:
            add(line)

    close_book()
    return verses, notes
