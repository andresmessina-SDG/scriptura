"""imagery_bridge.py — read access to the Bible Imagery pack.

The pack is a directory (downloaded on demand from Module Manager and
extracted into `paths.imagery_dir()`) containing a single SQLite catalog
`imagery.sqlite` plus an `images/` tree. Mirrors `catena_bridge` for
connection management and `ebible_bridge` for the verse-query shape.

Two content families feed the pane's two tabs:

  * **Art** — illustrations/paintings/icons/glass, located by an encoded
    verse *range* so a plate spanning several verses (or chapters) surfaces
    on every verse it covers.
  * **Where** — maps (same range model) plus the *places* named in the
    exact verse (from the `places` / `place_verses` tables).

Verse range encoding mirrors catena: a location is `chapter * 1_000_000 +
verse`, and a row covers `[loc_start, loc_end]`. This single-key encoding
handles cross-chapter ranges correctly — separate chapter/verse columns
do not (Acts 13:1–14:28 would wrongly exclude 13:40). `passage_label`
carries the human-readable scope for display.
"""

import bisect
import gzip
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import threading
import zlib
from typing import Callable, TypedDict

import paths
import sword_bridge
import transfer
from i18n import _, N_, book_label, current_language

_log = logging.getLogger('scriptura.imagery')

# The single pane-picker module name this bridge contributes.
MODULE_KEY = 'Bible Imagery'

# The downloadable pack (tar.gz so stdlib `tarfile` handles it — no zstd
# dependency). Hosted on this repo's GitHub Releases.
#
# When a rebuilt pack is published, bump LATEST_BUILT to that pack's own
# pack_meta 'built' date — read out of the artifact, never from the calendar
# and never from the release page, whose timestamp is when the asset was last
# uploaded. PACK_URL is a fixed tag, so re-uploading the asset updates every
# installation in place with no code change; this date is then the only signal
# that a newer pack exists (update_available).
PACK_URL = ('https://github.com/andresmessina-SDG/scriptura/releases/'
            'download/imagery-pack-v1/imagery.tar.gz')
LATEST_BUILT = '2026-09-30'

# Illustration kinds shown in the "Art" tab; 'map' goes to "Where".
_ART_KINDS = ('illustration', 'painting', 'icon', 'glass')

# House-style-first ordering: the antique-cohesive engraving sorts first so a
# reader defaulting to one tradition lands on it; lower rank = shown first.
_TRADITION_RANK = {
    'engraving': 0,
    'old_master': 1,
    'byzantine_icon': 2,
    'illumination': 3,
    'stained_glass': 4,
    'watercolor': 5,
    'photo': 6,
    'cartography': 7,
}


class ImageryItem(TypedDict):
    kind: str
    tradition: str
    title: str
    caption: str | None
    passage_label: str | None
    path: str | None          # absolute path on disk, or None if missing
    source: str
    source_url: str | None
    license: str
    attribution: str | None
    artist: str | None
    year: int | None
    book: str
    chapter: int              # start of the verse range the item covers
    verse: int
    until: int                # its last verse, encoded


class Place(TypedDict):
    place_id: str
    ancient_name: str
    modern_name: str | None
    confidence: int | None
    path: str | None          # absolute photo path, or None
    caption: str | None       # 'aerial panorama of ruins at Tel …'
    credit: str | None        # photographer / author
    license: str | None       # human-readable, e.g. 'CC BY-SA 4.0'
    source_url: str | None    # Commons file page


# ── connection (thread-local, read-only) ───────────────────────────────────────

# The catalog is read-only at runtime (built offline / installed wholesale),
# so each thread keeps its own read connection. _generation is bumped by
# install/remove so cached connections to a replaced or deleted file reopen.
_conn_local = threading.local()
_generation = 0
_gen_lock = threading.Lock()
_lang_cache: dict[tuple[int, str], dict[str, tuple]] = {}
_catalog: list['ImageryItem'] | None = None


def _close_thread_conn() -> None:
    conn: sqlite3.Connection | None = getattr(_conn_local, 'conn', None)
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
        _conn_local.conn = None
        _conn_local.gen = -1


def _db() -> sqlite3.Connection | None:
    """Thread-local read-only connection, or None when no pack is installed."""
    path = paths.imagery_db_path()
    if not os.path.exists(path):
        _close_thread_conn()
        return None
    with _gen_lock:
        gen = _generation
    conn: sqlite3.Connection | None = getattr(_conn_local, 'conn', None)
    if conn is not None and getattr(_conn_local, 'gen', -1) == gen:
        return conn
    _close_thread_conn()
    try:
        uri_path = path.replace('%', '%25').replace('?', '%3F').replace('#', '%23')
        conn = sqlite3.connect(f'file:{uri_path}?mode=ro', uri=True)
    except sqlite3.Error:
        _log.exception('could not open imagery pack at %s', path)
        return None
    _conn_local.conn = conn
    _conn_local.gen = gen
    return conn


def _reset() -> None:
    """Invalidate cached connections (call after install / remove)."""
    global _generation, _catalog
    with _gen_lock:
        _generation += 1
        _lang_cache.clear()
        _catalog = None
    _close_thread_conn()


def _abs(rel: str | None) -> str | None:
    """Resolve a stored relative file path to an absolute one (None if absent)."""
    if not rel:
        return None
    return os.path.join(paths.imagery_dir(), rel)


# ── public predicate / metadata API ────────────────────────────────────────────

def is_imagery_module(name: str) -> bool:
    return name == MODULE_KEY


def display_name(name: str) -> str:
    # Curated feature name shown in the UI. MODULE_KEY ('Bible Imagery')
    # remains the on-disk identity used everywhere else.
    return _('Scripture in Art')


_PLACE_SUFFIX_RE = re.compile(r'\s+\d+$')


def place_display_name(name: str) -> str:
    """OpenBible disambiguates duplicate place names with a numeric suffix
    ('Antioch 2', 'Galilee 1'). Strip it for display — the place card's
    modern name / caption carries the real disambiguation. The stored
    `ancient_name` is left untouched everywhere it acts as data."""
    return _PLACE_SUFFIX_RE.sub('', name or '')


def is_installed() -> bool:
    conn = _db()
    if conn is None:
        return False
    try:
        return conn.execute('SELECT 1 FROM imagery LIMIT 1').fetchone() is not None
    except sqlite3.Error:
        return False


def module_names() -> list[str]:
    """The pane-picker module key, present only when a pack is installed."""
    return [MODULE_KEY] if is_installed() else []


def pack_info() -> dict[str, str]:
    """pack_meta as a flat dict (version, build date, counts, …)."""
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


# ── verse → content queries ─────────────────────────────────────────────────

def _item(row: sqlite3.Row | tuple) -> ImageryItem:
    # loc_start decodes back to the (chapter, verse) the item's range opens
    # on — the navigation target for the card's clickable passage label.
    loc = row[13] or 0
    return ImageryItem(
        kind=row[0], tradition=row[1], title=row[2],
        caption=_(row[3]) if row[3] else None,
        passage_label=row[4], path=_abs(row[5]), source=row[6],
        source_url=row[7], license=row[8], attribution=row[9],
        artist=row[10], year=row[11],
        book=row[12], chapter=loc // 1_000_000, verse=loc % 1_000_000,
        until=row[14] or 0)


_ITEM_COLS = ('kind, tradition, title, caption, passage_label, file_path, '
              'source, source_url, license, attribution, artist, year, '
              'book, loc_start, loc_end')
_ART_SQL = (f'SELECT {_ITEM_COLS} FROM imagery '
            f'WHERE book = ? AND kind IN ({",".join("?" for _ in _ART_KINDS)}) '
            f'AND loc_start <= ? AND loc_end >= ?')
_MAPS_SQL = (f'SELECT {_ITEM_COLS} FROM imagery '
             f"WHERE book = ? AND kind = 'map' "
             f'AND loc_start <= ? AND loc_end >= ? '
             f"ORDER BY (source <> 'generated_maps'), (year IS NULL), "
             f'year, title')


def _map_lang_overrides(conn: sqlite3.Connection, lang: str) -> dict[str, tuple]:
    with _gen_lock:
        gen = _generation
        cached = _lang_cache.get((gen, lang))
    if cached is not None:
        return cached
    try:
        local = {r[0]: r[1:] for r in conn.execute(
            'SELECT file_path, lang_path, source_url, license, attribution '
            'FROM imagery_lang WHERE lang = ?', (lang,))}
    except sqlite3.OperationalError:
        local = {}      # a pack built before the table existed
    with _gen_lock:
        if _generation == gen:
            _lang_cache[(gen, lang)] = local
    return local


def _kind_and_year(it: ImageryItem) -> tuple[int, int, str]:
    return (_TRADITION_RANK.get(it['tradition'], 99),
            it['year'] if it['year'] is not None else 99999, it['title'])


def art_for(book: str, chapter: int, verse: int) -> list[ImageryItem]:
    """Illustrations covering a verse: the ones of the shortest passage
    first, then the house tradition, then by year."""
    conn = _db()
    if conn is None:
        return []
    key = _encode(chapter, verse)
    try:
        rows = conn.execute(_ART_SQL, (book, *_ART_KINDS, key, key)).fetchall()
    except sqlite3.Error:
        _log.exception('imagery art lookup failed for %s %s:%s',
                       book, chapter, verse)
        return []
    items = [_item(r) for r in rows]
    items.sort(key=lambda it: (it['until'] - _encode(it['chapter'], it['verse']),
                               *_kind_and_year(it)))
    return items


def photos_for(book: str, chapter: int, verse: int) -> list[ImageryItem]:
    """Older photographs of a verse's places: those chosen for the verse
    itself first, then those of any place it names."""
    conn = _db()
    if conn is None:
        return []
    key = _encode(chapter, verse)
    here = 'book = ? AND loc_start <= ? AND loc_end >= ?'
    try:
        rows = conn.execute(
            f"SELECT {_ITEM_COLS} FROM imagery WHERE kind = 'photo' AND "
            f'(({here}) OR file_path IN (SELECT file_path FROM place_photos '
            f'JOIN place_verses USING (place_id) '
            f'WHERE book = ? AND chapter = ? AND verse = ?)) '
            f'ORDER BY ({here}) DESC, loc_start, title',
            (book, key, key, book, chapter, verse, book, key, key)).fetchall()
    except sqlite3.OperationalError:
        return []       # a pack built before the photographs came
    return [_item(r) for r in rows]


def maps_for(book: str, chapter: int, verse: int) -> list[ImageryItem]:
    """Maps whose passage range covers a verse.

    Our own generated maps (source 'generated_maps' — modern SVG, dual-era,
    vector-crisp) lead; the rest follow oldest-first (antique atlas plates
    before Wikimedia SVGs).
    """
    conn = _db()
    if conn is None:
        return []
    key = _encode(chapter, verse)
    try:
        rows = conn.execute(_MAPS_SQL, (book, key, key)).fetchall()
    except sqlite3.Error:
        _log.exception('imagery map lookup failed for %s %s:%s',
                       book, chapter, verse)
        return []
    if not rows:
        return []
    return _in_language(conn, rows)


def _in_language(conn: sqlite3.Connection, rows: list) -> list[ImageryItem]:
    items = [_item(r) for r in rows]
    # A map Commons also has in the reader's language shows that file, with
    # its own credit. One SVG with <switch systemLanguage> would not do: the
    # pane loads through glycin, whose loader never sees LANGUAGE.
    local = _map_lang_overrides(conn, current_language())
    if local:
        for item, row in zip(items, rows):
            if row[5] in local:
                path, url, lic, credit = local[row[5]]
                item['path'] = _abs(path)
                item['source_url'] = url
                item['license'] = lic
                item['attribution'] = credit
    return items


_BOOK_ORDER = {b: i for i, b in enumerate(
    [*sword_bridge._ALL_BOOKS, *sword_bridge.DEUTEROCANON])}


def _place_in_bible(it: ImageryItem) -> tuple[int, int]:
    return (_BOOK_ORDER.get(it['book'], 999), _encode(it['chapter'], it['verse']))


def catalog() -> list[ImageryItem]:
    """Every picture and map in the pack once, in the Bible's order."""
    global _catalog
    if _catalog is not None:
        return _catalog
    conn = _db()
    if conn is None:
        return []
    try:
        rows = conn.execute(f'SELECT {_ITEM_COLS} FROM imagery').fetchall()
    except sqlite3.Error:
        _log.exception('imagery catalog could not be read')
        return []
    items = sorted(_in_language(conn, rows),
                   key=lambda it: (*_place_in_bible(it), *_kind_and_year(it)))
    # A map of several passages has a row for each.
    _catalog = list({it['path']: it for it in reversed(items)}.values())[::-1]
    return _catalog


def _first_of_each_verse(items: list[ImageryItem]) -> list[ImageryItem]:
    return list({_place_in_bible(it): it for it in reversed(items)}.values())[::-1]


def art_in_chapter(book: str, chapter: int) -> list[ImageryItem]:
    """The chapter's pictures, one for each verse where any begins."""
    return _first_of_each_verse(
        [it for it in catalog() if it['kind'] in _ART_KINDS
         and it['book'] == book
         and it['chapter'] <= chapter <= it['until'] // 1_000_000])


def nearest_art(book: str, chapter: int) -> list[ImageryItem]:
    """The last picture before a chapter and the first after it."""
    art = _first_of_each_verse(
        [it for it in catalog() if it['kind'] in _ART_KINDS])
    at = bisect.bisect([_place_in_bible(it) for it in art],
                       (_BOOK_ORDER.get(book, 999), _encode(chapter, 0)))
    return art[max(0, at - 1):at + 1]


def passage_label(label: str) -> str:
    """A map's passage, in the reader's language: 'Exodus – Deuteronomy'."""
    if label == 'The Gospels':
        return _('The Gospels')
    return _BOOK_RE.sub(lambda m: book_label(m.group()), label)


_BOOK_RE = re.compile('|'.join(sorted(map(re.escape, _BOOK_ORDER),
                                      key=len, reverse=True)))

#: The commonest wordings of the places' captions, which are English.
_CAPTIONS = {
    'ruins at': N_('Ruins at {place}'),
    'recent ruins at': N_('Recent ruins at {place}'),
    'satellite view of the region around':
        N_('Satellite view of the region around {place}'),
    'panorama of': N_('Panorama of {place}'),
    'panorama of the': N_('Panorama of {place}'),
    'panorama of ruins at': N_('Panorama of the ruins at {place}'),
    'aerial panorama of': N_('{place} from the air'),
    'aerial panorama of ruins at': N_('The ruins at {place} from the air'),
    'historical panorama of': N_('Historical panorama of {place}'),
    'cityscape of': N_('View of {place}'),
    'aerial cityscape of': N_('{place} from the air'),
    'streetscape of': N_('Street in {place}'),
    'building at': N_('Building at {place}'),
    'artifact from': N_('Artifact from {place}'),
    'art from': N_('Art from {place}'),
    'Ishtar gate from': N_('The Ishtar Gate, from {place}'),
    'closeup of': N_('{place} up close'),
    'closeup of the': N_('{place} up close'),
    'gate at': N_('Gate at {place}'),
    'pool at': N_('Pool at {place}'),
    'well at': N_('Well at {place}'),
    'church at': N_('Church at {place}'),
    'castle at': N_('Castle at {place}'),
    'citadel of': N_('Citadel of {place}'),
    'beehive houses at': N_('Beehive houses at {place}'),
}


#: What the Holy Land photographs need said (`caption` in
#: tools/photo_plates.toml), here to be translated.
PHOTO_NOTES = (
    N_('Traditional site'),
    N_('One suggested site'),
    N_('Walls uncovered by excavation. Scholars differ on their date'),
    N_('The Nabataeans cut this front long after the time of the prophets'),
    N_('Ancient Shechem lay at Tell Balata, just east of the town'),
    N_('Lake Huleh, once taken for the waters of Merom'),
    N_('Abu Ghosh, the village below the ancient site'),
    N_('The ruins are of a synagogue built after the time of Jesus'),
    N_('Josephus names this as the place where John was put to death'),
    N_('A Jerusalem tomb of the first century, closed by a rolling stone'),
    N_('The pool known in 1900. The pool of the time of Jesus was found '
       'nearby in 2004'),
    N_('The fort is Ottoman, of the sixteenth century'),
)


def _caption(english: str | None, place: str, shown: str) -> str | None:
    """A place's caption in the reader's language where it is one of the
    common ones, else as it came. `shown` is what they call `place`."""
    if not english:
        return None
    if place and english.endswith(' ' + place):
        words = _CAPTIONS.get(english[:-len(place) - 1])
        if words:
            return _(words).format(place=shown)
    return english[0].upper() + english[1:]


# The place names a Spanish or Russian Bible prints, built by
# tools/build_place_names.py into data/place_names/{lang}.tsv:
# place id → (the Bible's name, the modern site's name), '' = keep English.
_PLACE_NAMES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'data', 'place_names')
_place_names: dict[str, dict[str, tuple[str, str]]] = {}


def _place_names_for(lang: str) -> dict[str, tuple[str, str]]:
    if lang not in _place_names:
        table: dict[str, tuple[str, str]] = {}
        try:
            with open(os.path.join(_PLACE_NAMES_DIR, f'{lang}.tsv'),
                      encoding='utf-8') as f:
                for line in f:
                    cols = line.rstrip('\n').split('\t')
                    if line.startswith('#') or len(cols) != 3:
                        continue
                    table[cols[0]] = (cols[1], cols[2])
        except OSError:
            pass
        _place_names[lang] = table
    return _place_names[lang]


def places_for(book: str, chapter: int, verse: int) -> list[Place]:
    """Places named in the exact verse, most-confident first, named as the
    reader's language names them where data/place_names has the name."""
    conn = _db()
    if conn is None:
        return []
    try:
        rows = conn.execute(
            'SELECT p.place_id, p.ancient_name, p.modern_name, p.confidence, '
            'p.photo_path, p.photo_caption, p.photo_credit, p.photo_license, '
            'p.photo_source_url FROM places p '
            'JOIN place_verses v ON v.place_id = p.place_id '
            'WHERE v.book = ? AND v.chapter = ? AND v.verse = ? '
            'ORDER BY (p.confidence IS NULL), p.confidence DESC, p.ancient_name',
            (book, chapter, verse)).fetchall()
    except sqlite3.Error:
        _log.exception('imagery place lookup failed for %s %s:%s',
                       book, chapter, verse)
        return []
    names = _place_names_for(current_language())
    out = []
    for r in rows:
        bible, modern = names.get(r[0], ('', ''))
        out.append(Place(place_id=r[0], ancient_name=bible or r[1],
                         modern_name=modern or r[2], confidence=r[3],
                         path=_abs(r[4]),
                         caption=_caption(r[5], r[2] or '', modern or r[2]),
                         credit=r[6],
                         license=r[7], source_url=r[8]))
    return out


# ── install / remove ─────────────────────────────────────────────────────────

def _safe_extract(tar: tarfile.TarFile, dest: str) -> None:
    """Extract guarding against path traversal (`../` escapes / absolute paths).

    The name check alone is not enough: a symlink member pointing outside
    `dest`, followed by a regular member written through it, has an innocent
    name at every step. `filter='data'` is what actually refuses that, and it
    is passed explicitly because the runtime we ship (Python 3.13) still
    defaults to `fully_trusted`.
    """
    dest_abs = os.path.realpath(dest)
    for member in tar.getmembers():
        target = os.path.realpath(os.path.join(dest, member.name))
        if target != dest_abs and not target.startswith(dest_abs + os.sep):
            raise ValueError(f'unsafe path in imagery archive: {member.name}')
    tar.extractall(dest, filter='data')


def _probe(url: str) -> int | None:
    """Return the byte size of `url` if it exists, or None on 404.

    Uses a one-byte ranged GET so it works on hosts that don't allow HEAD;
    the total comes from Content-Range (`bytes 0-0/<total>`) when the server
    honours the range, else from Content-Length. Any non-404 HTTP error is
    raised — a transient failure must abort, never look like 'no more parts'.
    """
    # Lazy: pulls in http/ssl/email (~40 ms) — only needed for downloads.
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={'Range': 'bytes=0-0'})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            cr = r.headers.get('Content-Range')
            if cr and '/' in cr:
                tail = cr.rsplit('/', 1)[1]
                if tail.isdigit():
                    return int(tail)
            return int(r.headers.get('Content-Length') or 0)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    except urllib.error.URLError as e:
        # A missing file:// path surfaces as URLError(FileNotFoundError) —
        # treat as 'not found'; real network failures still propagate.
        if isinstance(e.reason, FileNotFoundError):
            return None
        raise


def _resolve_parts(url: str) -> list[tuple[str, int]]:
    """Resolve the pack to an ordered list of (part_url, size).

    Packs too large for a single release asset (host caps vary, e.g. 100 MB)
    are split into `<url>.000`, `<url>.001`, … which the installer downloads
    in order and concatenates. A single `<url>` is used when no `.000` part
    exists, so small packs keep working unchanged. The part count is open —
    probing stops at the first 404 — so the pack can grow without code
    changes."""
    first = _probe(f'{url}.000')
    if first is None:
        size = _probe(url)
        if size is None:
            raise FileNotFoundError(f'imagery pack not found at {url}')
        return [(url, size)]
    parts = [(f'{url}.000', first)]
    i = 1
    while True:
        size = _probe(f'{url}.{i:03d}')
        if size is None:
            break
        parts.append((f'{url}.{i:03d}', size))
        i += 1
    return parts


def download_and_install(on_progress: Callable[[int, int], None] | None = None,
                         url: str | None = None) -> None:
    """Download the .tar.gz pack, extract it into place, and reset.

    Synchronous — call from a background thread. `on_progress(done, total)`
    reports downloaded bytes (total is 0 if sizes are unknown). Large packs
    are served as ordered `.000/.001/…` parts (see _resolve_parts); they are
    streamed in sequence into one archive, so concatenation is implicit.
    Extracts into a sibling staging dir then swaps it in, so an interrupted
    download never leaves a half-written pack in service. A download stopped
    part-way resumes from where it stopped.
    """
    url = url or PACK_URL
    dest_dir = paths.imagery_dir()
    staging = dest_dir + '.part'
    tmp_archive = _partial_path()
    shutil.rmtree(staging, ignore_errors=True)
    parts = _resolve_parts(url)
    total = sum(size for _, size in parts)
    # Unpacking needs about the archive's size again: photographs do not
    # compress. A stopped download resumes (transfer.fetch_resumable).
    transfer.fetch_resumable(parts, tmp_archive, on_progress, extra=total)
    # Checked against the sums published beside the pack (one line per
    # part) before anything is unpacked; a pack that fails them is thrown
    # away, not resumed.
    sums = transfer.published_sums(url)
    if sums:
        try:
            transfer.check_sums(tmp_archive, parts, sums)
        except transfer.Damaged:
            transfer.discard(tmp_archive)
            raise
    try:
        os.makedirs(staging, exist_ok=True)
        try:
            with tarfile.open(tmp_archive, mode='r:gz') as tar:
                _safe_extract(tar, staging)
        except (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile,
                ValueError):
            # Damaged or unsafe, and resuming would only add to it.
            transfer.discard(tmp_archive)
            raise
        backup = dest_dir + '.old'
        shutil.rmtree(backup, ignore_errors=True)
        had_dest = os.path.exists(dest_dir)
        if had_dest:
            os.replace(dest_dir, backup)
        try:
            os.replace(staging, dest_dir)
        except OSError:
            if had_dest and os.path.exists(backup) and not os.path.exists(dest_dir):
                os.replace(backup, dest_dir)
            raise
        if had_dest:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    transfer.discard(tmp_archive)
    _reset()


def _partial_path() -> str:
    return os.path.join(os.path.dirname(paths.imagery_dir()),
                        '.imagery.tar.gz.part')


def partial_download() -> tuple[int, int] | None:
    """(bytes so far, total) of a pack download stopped part-way, or None."""
    return transfer.partial(_partial_path())


def discard_partial() -> None:
    transfer.discard(_partial_path())


def remove_pack() -> None:
    """Delete the installed pack directory and invalidate cached connections."""
    try:
        shutil.rmtree(paths.imagery_dir(), ignore_errors=True)
    except OSError:
        _log.exception('could not remove imagery pack')
    _reset()
