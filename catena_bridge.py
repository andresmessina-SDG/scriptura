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

from bisect import bisect_left
import gzip
import logging
import os
import shutil
import sqlite3
import threading
import zlib
from typing import Callable, TypedDict

import paths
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
            'download/catena-pack-v4/catena.db.gz')
LATEST_BUILT = '2026-09-22'

# Mirrors the build script's sentinel for "date unknown".
_UNKNOWN_YEAR = 9999

# The names a Spanish or Russian reader knows each author by, built by
# tools/build_author_names.py into data/author_names/{lang}.tsv: English
# name → that language's. An author missing there keeps the English.
_AUTHOR_NAMES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 'data', 'author_names')
_author_names: dict[str, dict[str, str]] = {}
_author_names_lock = threading.Lock()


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
    author: str
    author_suffix: str | None
    year: int | None
    era: str
    category: str
    source_title: str | None
    source_url: str | None
    wiki_url: str | None
    text: str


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
    _conn_local.has_category = None   # recomputed lazily for this connection
    _conn_local.installed = None      # recomputed lazily for this connection
    return conn


def _has_category(conn: sqlite3.Connection) -> bool:
    """Whether the installed pack carries the schema-2 `category` column,
    cached for the life of this thread-local connection."""
    cached = getattr(_conn_local, 'has_category', None)
    if cached is not None:
        return bool(cached)
    try:
        cols = {r[1] for r in conn.execute('PRAGMA table_info(quotes)')}
    except sqlite3.Error:
        cols = set()
    has = 'category' in cols
    _conn_local.has_category = has
    return has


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


def lookup(book: str, chapter: int, verse: int) -> list[CatenaEntry]:
    """Commentary entries on a verse, oldest first (unknown dates last)."""
    conn = _db()
    if conn is None:
        return []
    key = _encode(chapter, verse)
    # `category` arrives with schema 2; an older installed pack lacks the
    # column, so fall back to selecting a NULL for it until the user updates.
    cat_col = 'category' if _has_category(conn) else 'NULL AS category'
    try:
        rows = conn.execute(
            f'SELECT author, author_suffix, year, era, {cat_col}, source_title, '
            'source_url, wiki_url, text FROM quotes '
            'WHERE book = ? AND loc_start <= ? AND loc_end >= ? '
            'ORDER BY (year IS NULL OR year = ?), year, author',
            (book, key, key, _UNKNOWN_YEAR)).fetchall()
    except sqlite3.Error:
        _log.exception('catena lookup failed for %s %s:%s', book, chapter, verse)
        return []
    return [
        CatenaEntry(
            author=r[0], author_suffix=r[1], year=r[2], era=r[3],
            category=r[4] or '', source_title=r[5], source_url=r[6],
            wiki_url=r[7], text=r[8])
        for r in rows
    ]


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
    cat_col = 'category' if _has_category(conn) else 'NULL AS category'
    try:
        rows = conn.execute(
            f'SELECT loc_start, loc_end, author, author_suffix, year, era, '
            f'{cat_col}, source_title, source_url, wiki_url, text FROM quotes '
            'WHERE book = ? AND loc_start <= ? AND loc_end >= ? '
            'ORDER BY (year IS NULL OR year = ?), year, author',
            (book, hi, lo, _UNKNOWN_YEAR)).fetchall()
    except sqlite3.Error:
        _log.exception('catena batch lookup failed for %s %s', book, chapter)
        return []
    buckets: dict[int, list[CatenaEntry]] = {}
    for r in rows:
        start_k, end_k = r[0], r[1]
        entry = CatenaEntry(
            author=r[2], author_suffix=r[3], year=r[4], era=r[5],
            category=r[6] or '', source_title=r[7], source_url=r[8],
            wiki_url=r[9], text=r[10])
        i = bisect_left(keys, start_k)
        while i < len(keys) and keys[i] <= end_k:
            buckets.setdefault(unique_sorted[i], []).append(entry)
            i += 1
    return [(v, buckets[v]) for v in verses if v in buckets]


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
