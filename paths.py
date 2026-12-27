"""Single source of truth for where user-mutable state lives.

User data is partitioned across the three XDG base directories so a
Flatpak install (which mounts the app dir read-only at /app) and a
clean uninstall both behave correctly:

  - **config** (`$XDG_CONFIG_HOME/bible-reader/`) — preferences and
    durable user lists: settings.json, bookmarks.json, reading_plans.json.
  - **data**   (`$XDG_DATA_HOME/bible-reader/`)   — content the user
    accumulates over time: annotations.json, the eBible SQLite
    database, downloaded open-data files (cross-refs, topics, Dodson).
  - **cache**  (`$XDG_CACHE_HOME/bible-reader/`)  — regenerable state:
    search history, downloaded eBible catalog index.

Each public helper migrates the legacy in-tree file on first call so
existing users don't lose their work when they upgrade from a version
that wrote alongside the source code. The migration is a one-shot
`shutil.move` — if the XDG location already exists we skip; if the
legacy file is gone we skip.
"""

import logging
import os
import shutil
import time

from gi.repository import GLib

_APP_NAME = 'bible-reader'
_log = logging.getLogger('scriptura.paths')

# Legacy paths — where state used to live, alongside the source code.
_LEGACY_DIR = os.path.dirname(os.path.abspath(__file__))


# ── Base directories ─────────────────────────────────────────────────────────

def config_dir() -> str:
    p = os.path.join(GLib.get_user_config_dir(), _APP_NAME)
    os.makedirs(p, exist_ok=True)
    return p


def data_dir() -> str:
    p = os.path.join(GLib.get_user_data_dir(), _APP_NAME)
    os.makedirs(p, exist_ok=True)
    return p


def backups_dir() -> str:
    """The daily copies of the reader's study data, beside the stores they
    copy. Kept on this device only."""
    p = os.path.join(data_dir(), 'backups')
    os.makedirs(p, exist_ok=True)
    return p


def cache_dir() -> str:
    p = os.path.join(GLib.get_user_cache_dir(), _APP_NAME)
    os.makedirs(p, exist_ok=True)
    return p


# ── Quarantine for files we can't parse ──────────────────────────────────────

#: What "the bytes are there but they aren't our data" looks like, for the
#: five stores to catch in step. `json.JSONDecodeError` and a bad encoding are
#: both `ValueError`; a store that finds valid JSON of the wrong shape raises
#: one itself. `RecursionError` is the odd one and the reason this is a name
#: rather than a literal: deeply nested JSON raises it from the C scanner, it
#: is neither a `ValueError` nor an `OSError`, and left uncaught it turns a
#: file we would have quarantined into a crash on startup.
UNPARSEABLE = (ValueError, RecursionError)


#: Files whose last read failed for an OSError, and so may still hold good
#: data that nobody here has seen.
unread: set[str] = set()


def set_aside_unread(path: str) -> None:
    """Called before a store writes: keep a file we could not read.

    A failed read (a permission, a busy disk) leaves the file alone and the
    store starts empty. The first write would then replace a list the reader
    still has. Move the file aside first; if it will not move, refuse the
    write, which the store reports as a failed save.
    """
    if path not in unread:
        return
    if os.path.exists(path) and quarantine_unreadable(path, '.unread') is None:
        raise OSError(f'could not set aside unread {path}')
    unread.discard(path)


def quarantine_unreadable(path: str, suffix: str = '.corrupt') -> str | None:
    """Move a file whose contents we couldn't parse out of the way.

    Every store here loads into a cache, falls back to an empty one when
    the parse fails, and later writes that cache back over the file — so
    without this the first save after a corrupt read destroys the only
    copy of the user's data. The startup toast already promises the file
    is preserved; this is what keeps that promise.

    Only for unparseable *contents*. A read that failed for an OSError
    (permissions, a busy disk) must leave the file alone — the bytes may
    be perfectly good — until the store writes; see set_aside_unread.
    Best-effort: returns the new path, or None if
    nothing moved. A failure here must never stop the app starting.
    """
    if not os.path.exists(path):
        return None
    dest = path + suffix
    if os.path.exists(dest):  # a second corruption; don't clobber the first
        # The timestamp alone is not enough: it has one-second resolution,
        # so a third corruption in the same second landed on the second
        # one's name and os.replace overwrote it without a word. Counting
        # up from there is what actually keeps the promise above.
        stem = f'{dest}.{int(time.time())}'
        dest = stem
        n = 2
        while os.path.exists(dest) and n < 1000:
            dest = f'{stem}-{n}'
            n += 1
    try:
        os.replace(path, dest)
    except OSError:
        _log.exception('could not set aside unreadable %s', path)
        return None
    _log.warning('unreadable %s set aside as %s', path, dest)
    return dest


# ── Per-file path resolution with one-shot legacy migration ──────────────────

def _migrated_file(target_dir: str, filename: str, legacy_subdir: str = '') -> str:
    """Return the path `target_dir/filename`. If that doesn't exist
    yet but a file at `_LEGACY_DIR/legacy_subdir/filename` does, move
    the legacy file into place first. Idempotent."""
    target = os.path.join(target_dir, filename)
    if os.path.exists(target):
        return target
    legacy = os.path.join(_LEGACY_DIR, legacy_subdir, filename) \
        if legacy_subdir else os.path.join(_LEGACY_DIR, filename)
    if os.path.exists(legacy):
        try:
            shutil.move(legacy, target)
            _log.info('migrated %s -> %s', legacy, target)
        except Exception:
            _log.exception('could not migrate %s', legacy)
    return target


# Config (preferences + durable user lists)
def settings_path() -> str:
    return _migrated_file(config_dir(), 'settings.json')


def bookmarks_path() -> str:
    return _migrated_file(config_dir(), 'bookmarks.json')


def reading_plans_path() -> str:
    return _migrated_file(config_dir(), 'reading_plans.json')


def module_positions_path() -> str:
    """Per-module scroll/entry-path memory shared across both panes.
    Lives in config since it's a small durable user-state file (not
    derivable, not cache)."""
    return _migrated_file(config_dir(), 'module_positions.json')


# Data (user content + downloaded reference databases)
def annotations_path() -> str:
    return _migrated_file(data_dir(), 'annotations.json')


def journal_path() -> str:
    """The journal's entries. Data, not config, and beside annotations for
    the same reason: both are the reader's own writing, not a preference."""
    return _migrated_file(data_dir(), 'journal.json')


def sermons_path() -> str:
    """Sermon manuscripts. Data, not config, beside the journal and the
    annotations: all three are the reader's own writing."""
    return _migrated_file(data_dir(), 'sermons.json')


def orders_path() -> str:
    """Orders of service. Data, for the reader puts them together by hand."""
    return _migrated_file(data_dir(), 'orders.json')


def order_pictures_dir() -> str:
    """The reader's own pictures, copied here when an order shows them."""
    p = os.path.join(data_dir(), 'order-pictures')
    os.makedirs(p, exist_ok=True)
    return p


def ebible_db_path() -> str:
    """eBible SQLite database. SQLite manages db-shm / db-wal sidecars
    relative to this path; migrate them alongside the main file so any
    uncommitted WAL state isn't stranded at the legacy location."""
    target = _migrated_file(data_dir(), 'ebible.db')
    # Carry sidecars over if the main DB just moved. Best-effort —
    # SQLite would re-create them on first open at the new location
    # anyway, but moving them preserves any uncheckpointed writes.
    for suffix in ('-shm', '-wal'):
        side_legacy = os.path.join(_LEGACY_DIR, f'ebible.db{suffix}')
        side_target = target + suffix
        if os.path.exists(side_legacy) and not os.path.exists(side_target):
            try:
                shutil.move(side_legacy, side_target)
            except Exception:
                _log.exception('could not migrate %s', side_legacy)
    return target


def catena_db_path() -> str:
    """Historical Commentaries (catena) SQLite pack, downloaded on demand
    from Module Manager. A brand-new file — no legacy location to migrate."""
    return os.path.join(data_dir(), 'catena.db')


def imagery_dir() -> str:
    """Directory holding the downloaded Bible Imagery pack — the
    `imagery.sqlite` catalog plus an `images/` tree. Brand-new; no legacy
    location to migrate."""
    d = os.path.join(data_dir(), 'imagery')
    os.makedirs(d, exist_ok=True)
    return d


def imagery_db_path() -> str:
    """The imagery catalog SQLite, inside the imagery pack directory."""
    return os.path.join(imagery_dir(), 'imagery.sqlite')


def open_data_dir() -> str:
    """Directory for downloaded reference files (OpenBible cross-refs,
    OpenBible topics, Dodson Greek lexicon). Migrates each file
    individually out of the legacy `data/` subdirectory."""
    d = os.path.join(data_dir(), 'open_data')
    os.makedirs(d, exist_ok=True)
    for fname in ('cross_references.txt', 'topic-scores.txt', 'dodson.csv'):
        target = os.path.join(d, fname)
        if os.path.exists(target):
            continue
        legacy = os.path.join(_LEGACY_DIR, 'data', fname)
        if os.path.exists(legacy):
            try:
                shutil.move(legacy, target)
                _log.info('migrated %s -> %s', legacy, target)
            except Exception:
                _log.exception('could not migrate %s', legacy)
    return d


# Cache (regenerable / downloadable state)
def search_history_path() -> str:
    return _migrated_file(cache_dir(), 'search_history.json')


def ebible_catalog_path() -> str:
    """The downloadable eBible.org translation catalog index. Cacheable
    — re-fetched on demand from inside Module Manager."""
    return _migrated_file(cache_dir(), 'ebible_catalog.csv')
