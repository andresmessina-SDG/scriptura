"""catena_bridge.py — read access to the Historical Commentaries pack.

The pack is a single SQLite file (built by tools/build_catena_pack.py,
downloaded on demand from Module Manager) with one denormalised `quotes`
table keyed by verse, plus a `pack_meta` key/value table. Unlike
ebible_bridge there is exactly one "module" here, so a single module key
stands in for it rather than a prefix scheme.

Verse keys are encoded as `chapter * 1_000_000 + verse`; a verse's
commentary is every row whose [loc_start, loc_end] span contains it, so
passage-level entries (e.g. the John 7:53-8:11 pericope) surface on each
verse they cover.
"""

from bisect import bisect_left, bisect_right
import functools
import gzip
import logging
import os
import re
import shutil
import sqlite3
import threading
import zlib
from typing import Callable, TypedDict

import paths
import sword_bridge
import transfer
from i18n import _

_log = logging.getLogger('scriptura.catena')

# The single pane-picker module name this bridge contributes.
MODULE_KEY = 'Historical Commentaries'

# The downloadable pack, a gzipped SQLite on this repo's GitHub Releases.
# When a rebuilt pack is published, bump BOTH of these: PACK_URL to the new
# release asset, and LATEST_BUILT to that pack's pack_meta 'built' date, so an
# installed-but-older pack surfaces an "update available" nudge (update_available).
PACK_URL = ('https://github.com/andresmessina-SDG/scriptura/releases/'
            'download/catena-pack-v5/catena.db.gz')
LATEST_BUILT = '2026-12-28'

# Mirrors the build script's sentinel for "date unknown".
_UNKNOWN_YEAR = 9999

# The names a Spanish or Russian reader knows each author by, built by
# tools/build_author_names.py into data/author_names/{lang}.tsv: English
# name → that language's. An author missing there keeps the English.
_AUTHOR_NAMES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 'data', 'author_names')
_author_names: dict[str, dict[str, str]] = {}
_author_names_lock = threading.Lock()


@functools.lru_cache(maxsize=1)
def _deaths() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        with open(os.path.join(_AUTHOR_NAMES_DIR, 'died.tsv'),
                  encoding='utf-8') as f:
            for line in f:
                if not line.startswith('#'):
                    name, year = line.rstrip('\n').split('\t')
                    out[name] = int(year)
    except OSError:
        pass
    return out


def died(name: str) -> int | None:
    """The year `name` died, where that is confirmed. The pack's own year is
    mostly this and sometimes only about when he wrote, and does not say
    which; tools/build_author_names.py checks it."""
    return _deaths().get(name)


def author_name(name: str, lang: str) -> str:
    """`name` as a reader of `lang` knows it, or unchanged."""
    table = _author_names.get(lang)
    if table is None:
        loaded: dict[str, str] = {}
        try:
            with open(os.path.join(_AUTHOR_NAMES_DIR, f'{lang}.tsv'),
                      encoding='utf-8') as f:
                for line in f:
                    cols = line.rstrip('\n').split('\t')
                    if not line.startswith('#') and len(cols) == 2:
                        loaded[cols[0]] = cols[1]
        except OSError:
            pass
        with _author_names_lock:
            table = _author_names.setdefault(lang, loaded)
    return table.get(name, name)


class CatenaEntry(TypedDict):
    id: int
    #: The passage the quotation is about: verse keys, as `encode` makes them.
    start: int
    end: int
    author: str
    author_suffix: str | None
    year: int | None
    category: str
    source_title: str | None
    source_url: str | None
    wiki_url: str | None
    text: str
    #: What its source says of the English: 0 nothing amiss, or one of these.
    translation: int


#: No translator named, on a page that says the translation is new.
NEW_TRANSLATION = 1
#: Translated or revised by machine, by the page's own account.
MACHINE_TRANSLATION = 2


# ── connection (thread-local, read-only) ───────────────────────────────────────

# The pack is read-only at runtime (only built offline / removed wholesale),
# so each thread keeps its own read connection. _generation is bumped by
# install/remove so cached connections to a replaced or deleted file are
# reopened rather than reused.
_conn_local = threading.local()
_generation = 0
_gen_lock = threading.Lock()


def _db() -> sqlite3.Connection | None:
    """Thread-local read-only connection, or None when no pack is installed."""
    path = paths.catena_db_path()
    if not os.path.exists(path):
        return None
    with _gen_lock:
        gen = _generation
    conn: sqlite3.Connection | None = getattr(_conn_local, 'conn', None)
    if conn is not None and getattr(_conn_local, 'gen', -1) == gen:
        return conn
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    try:
        uri_path = path.replace('%', '%25').replace('?', '%3F').replace('#', '%23')
        conn = sqlite3.connect(f'file:{uri_path}?mode=ro', uri=True)
    except sqlite3.Error:
        _log.exception('could not open catena pack at %s', path)
        return None
    _conn_local.conn = conn
    _conn_local.gen = gen
    _conn_local.columns = None        # recomputed lazily for this connection
    _conn_local.installed = None      # recomputed lazily for this connection
    return conn


def _columns(conn: sqlite3.Connection) -> str:
    """The SELECT list `_entry` reads. `category` came with schema 2 and
    `translation` with schema 3; an older pack goes without until the reader
    updates it. Cached for the life of this thread-local connection."""
    cached = getattr(_conn_local, 'columns', None)
    if cached is None:
        have = {r[1] for r in conn.execute('PRAGMA table_info(quotes)')}
        cached = ', '.join(
            ['rowid', 'loc_start', 'loc_end', 'author', 'author_suffix',
             'year', 'category' if 'category' in have else "''",
             'source_title', 'source_url', 'wiki_url', 'text',
             'translation' if 'translation' in have else '0'])
        _conn_local.columns = cached
    return str(cached)


def _entry(r: tuple) -> CatenaEntry:
    return CatenaEntry(
        id=r[0], start=r[1], end=r[2], author=r[3], author_suffix=r[4],
        year=r[5], category=r[6] or '', source_title=r[7], source_url=r[8],
        wiki_url=r[9], text=r[10], translation=r[11])


def _reset() -> None:
    """Invalidate cached connections (call after install / remove)."""
    global _generation
    with _gen_lock:
        _generation += 1


# ── public API ──────────────────────────────────────────────────────────────

def is_catena_module(name: str) -> bool:
    return name == MODULE_KEY


def display_name(name: str) -> str:
    # Curated feature name shown in the UI. MODULE_KEY ('Historical
    # Commentaries') remains the on-disk identity used everywhere else.
    return _('Voices of the Church')


def is_installed() -> bool:
    conn = _db()
    if conn is None:
        return False
    cached = getattr(_conn_local, 'installed', None)
    if cached is not None:
        return bool(cached)
    try:
        present = conn.execute('SELECT 1 FROM quotes LIMIT 1').fetchone() is not None
    except sqlite3.Error:
        present = False
    _conn_local.installed = present
    return present


def module_names() -> list[str]:
    """The pane-picker module key, present only when a pack is installed."""
    return [MODULE_KEY] if is_installed() else []


def pack_info() -> dict[str, str]:
    """pack_meta as a flat dict (version, build date, quote count, …)."""
    conn = _db()
    if conn is None:
        return {}
    try:
        return dict(conn.execute('SELECT key, value FROM pack_meta').fetchall())
    except sqlite3.Error:
        return {}


def update_available() -> bool:
    """True when an installed pack predates the one the app now ships against
    (compares pack_meta 'built', an ISO date that sorts lexicographically).
    False when nothing is installed — the row offers a Download then."""
    built = pack_info().get('built', '')
    return bool(built) and built < LATEST_BUILT


def _encode(chapter: int, verse: int) -> int:
    return chapter * 1_000_000 + verse


def place_of(key: int) -> tuple[int, int]:
    """(chapter, verse) of an entry's `start` or `end`."""
    return divmod(key, 1_000_000)


def generation() -> int:
    """Goes up when the pack is replaced or removed."""
    return _generation


def lookup(book: str, chapter: int, verse: int) -> list[CatenaEntry]:
    """Commentary entries on a verse, oldest first (unknown dates last)."""
    conn = _db()
    if conn is None:
        return []
    key = _encode(chapter, verse)
    try:
        rows = conn.execute(
            f'SELECT {_columns(conn)} FROM quotes '
            'WHERE book = ? AND loc_start <= ? AND loc_end >= ? '
            'ORDER BY (year IS NULL OR year = ?), year, author',
            (book, key, key, _UNKNOWN_YEAR)).fetchall()
    except sqlite3.Error:
        _log.exception('catena lookup failed for %s %s:%s', book, chapter, verse)
        return []
    return [_entry(r) for r in rows]


_lookup_one = lookup


def lookup_verses(book: str, chapter: int,
                  verses: list[int]) -> list[tuple[int, list[CatenaEntry]]]:
    """Commentary entries for every verse in `verses`, in one SQLite query.

    Returns `(verse, entries)` pairs in `verses` order (skipping verses with no
    commentary), preserving the exact chronological sort of `lookup()`.
    """
    if not verses:
        return []
    conn = _db()
    if conn is None:
        return []
    unique_sorted = sorted(set(verses))
    keys = [_encode(chapter, v) for v in unique_sorted]
    lo, hi = keys[0], keys[-1]
    try:
        rows = conn.execute(
            f'SELECT {_columns(conn)} FROM quotes '
            'WHERE book = ? AND loc_start <= ? AND loc_end >= ? '
            'ORDER BY (year IS NULL OR year = ?), year, author',
            (book, hi, lo, _UNKNOWN_YEAR)).fetchall()
    except sqlite3.Error:
        _log.exception('catena batch lookup failed for %s %s', book, chapter)
        return []
    buckets: dict[int, list[CatenaEntry]] = {}
    for r in rows:
        entry = _entry(r)
        i = bisect_left(keys, entry['start'])
        while i < len(keys) and keys[i] <= entry['end']:
            buckets.setdefault(unique_sorted[i], []).append(entry)
            i += 1
    return [(v, buckets[v]) for v in verses if v in buckets]


@functools.lru_cache(maxsize=4)
def _voiced(book: str, _pack: int) -> list[int]:
    """Every verse of `book` that some quotation is about, in order."""
    conn = _db()
    if conn is None:
        return []
    try:
        spans = conn.execute(
            'SELECT DISTINCT loc_start, loc_end FROM quotes WHERE book = ?',
            (book,)).fetchall()
    except sqlite3.Error:
        _log.exception('catena verses of %s failed', book)
        return []
    known = book in sword_bridge._ALL_BOOKS
    last = functools.lru_cache(None)(
        lambda ch: sword_bridge.verse_count(book, ch))
    chapters = sword_bridge.chapter_count(book) if known else 0
    out: set[int] = set()
    for start, end in spans:
        (ch, v), (end_ch, end_v) = place_of(start), place_of(end)
        for c in range(ch, end_ch + 1):
            # Outside the 66 no table here says where a chapter ends, so a
            # quotation on two chapters counts for the verses it names.
            to = end_v if c == end_ch else last(c) if known else v
            if known:
                to = min(to, last(c) if c <= chapters else 0)
            out.update(_encode(c, n) for n in range(v if c == ch else 1, to + 1))
    return sorted(out)


def neighbours(book: str, chapter: int, verse: int
               ) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """The nearest verses with voices before and after this one, in `book`."""
    verses = _voiced(book, _generation)
    key = _encode(chapter, verse)
    before, after = bisect_left(verses, key), bisect_right(verses, key)
    return (place_of(verses[before - 1]) if before else None,
            place_of(verses[after]) if after < len(verses) else None)


# ── search ──────────────────────────────────────────────────────────────────

def writers() -> list[tuple[str, int]]:
    """(author, how many quotations), by name."""
    conn = _db()
    if conn is None:
        return []
    return conn.execute('SELECT author, COUNT(*) FROM quotes '
                        'GROUP BY author ORDER BY author').fetchall()


def count_of(author: str, book: str) -> int:
    """How many quotations of `author` are about `book`."""
    conn = _db()
    if conn is None:
        return 0
    return int(conn.execute(
        'SELECT COUNT(*) FROM quotes WHERE book = ? AND author = ?',
        (book, author)).fetchone()[0])


def words_of(query: str) -> list[str]:
    """What a query looks for: each word, or a phrase in quotation marks. A
    lone letter begins some word of nearly every quotation, and says nothing."""
    out = []
    for i, part in enumerate(
            query.replace('“', '"').replace('”', '"').split('"')):
        out += [' '.join(part.split())] if i % 2 else part.split()
    return [w for w in out if len(w) > 1]


def begins_word(word: str) -> str:
    """A pattern for `word`, or a phrase, where a word begins: whichever
    apostrophe, and over the end of a line."""
    lead = r'\b' if word[:1].isalnum() else ''
    return lead + r'\s+'.join(re.sub("['’]", "['’]", re.escape(w))
                              for w in word.split())


def search(query: str, author: str | None = None,
           book: str | None = None) -> list[int]:
    """The ids of the quotations that hold every word of `query`, or a word
    that begins so, in any order; in the order of the Bible."""
    conn = _db()
    if conn is None:
        return []
    where, args = [], []
    # LIKE is quick and finds "beloved" for "love"; what it finds is few, and
    # is read again for the beginnings of words.
    conn.create_function('REGEXP', 2, lambda pattern, text: bool(
        re.search(pattern, text, re.I)), deterministic=True)
    for word in words_of(query):
        begins = begins_word(word)
        # Upstream has both straight and curled apostrophes: either will do.
        for mark in ('\\', '%', '_'):
            word = word.replace(mark, '\\' + mark)
        for mark in "'’":
            word = word.replace(mark, '_')
        word = word.replace(' ', '%')
        where.append("text LIKE ? ESCAPE '\\'")
        args.append(f'%{word}%')
        where.append('text REGEXP ?')
        args.append(begins)
    for column, value in (('author', author), ('book', book)):
        if value:
            where.append(f'{column} = ?')
            args.append(value)
    if not where:
        return []
    order = {b: i for i, b in enumerate(
        sword_bridge._ALL_BOOKS + sword_bridge.DEUTEROCANON)}
    rows = conn.execute('SELECT rowid, book, loc_start FROM quotes WHERE '
                        + ' AND '.join(where), args).fetchall()
    rows.sort(key=lambda r: (order.get(r[1], len(order)), r[2]))
    return [r[0] for r in rows]


def fetch(ids: list[int]) -> list[tuple[str, CatenaEntry]]:
    """(book, entry) of each id, in the order given."""
    conn = _db()
    if conn is None or not ids:
        return []
    rows = conn.execute(
        f'SELECT book, {_columns(conn)} FROM quotes WHERE rowid IN '
        f'({",".join("?" * len(ids))})', ids).fetchall()
    found = {r[1]: (r[0], _entry(r[1:])) for r in rows}
    return [found[i] for i in ids if i in found]


def download_and_install(on_progress: Callable[[int, int], None] | None = None,
                         url: str | None = None) -> None:
    """Download the gzipped pack, decompress it into place, and reset.

    Synchronous — call from a background thread. `on_progress(done, total)`
    reports downloaded bytes (total is 0 if the server sends no length).
    A download stopped part-way (cancelled, cut off, the app quit) resumes
    from where it stopped; see transfer.fetch_resumable. Decompresses
    through a temp file and renames atomically, so no half-written pack is
    ever in service.
    """
    url = url or PACK_URL
    dest = paths.catena_db_path()
    tmp_gz = dest + '.gz.part'
    tmp_db = dest + '.part'
    size = transfer.probe(url)
    # The database unpacks to about four times the download.
    transfer.fetch_resumable([(url, size)], tmp_gz, on_progress,
                             extra=size * 5)
    # Checked against the sums published beside it before anything is
    # unpacked; a pack that fails them is thrown away, not resumed.
    sums = transfer.published_sums(url)
    if sums:
        try:
            transfer.check_sums(tmp_gz, [(url, size)], sums)
        except transfer.Damaged:
            transfer.discard(tmp_gz)
            raise
    try:
        with gzip.open(tmp_gz, 'rb') as gz, open(tmp_db, 'wb') as out:
            shutil.copyfileobj(gz, out)
        os.replace(tmp_db, dest)
    except (gzip.BadGzipFile, EOFError, zlib.error):
        # Damaged, and resuming would only add to the damage: start again.
        transfer.discard(tmp_gz)
        raise
    finally:
        if os.path.exists(tmp_db):
            os.remove(tmp_db)
    transfer.discard(tmp_gz)
    _reset()


def partial_download() -> tuple[int, int] | None:
    """(bytes so far, total) of a pack download stopped part-way, or None."""
    return transfer.partial(paths.catena_db_path() + '.gz.part')


def discard_partial() -> None:
    transfer.discard(paths.catena_db_path() + '.gz.part')


def remove_pack() -> None:
    """Delete the installed pack and invalidate cached connections."""
    path = paths.catena_db_path()
    for p in (path, path + '-wal', path + '-shm'):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            _log.exception('could not remove %s', p)
    _reset()
