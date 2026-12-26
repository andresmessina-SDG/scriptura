"""The SWORD catalogue and what is installed from it: refreshing, installing,
removing, importing a .zip, updates and cipher keys.

Reading an installed module is sword_bridge.py.
"""

import functools
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from typing import Any

import module_search
import sword_bridge
import transfer


# InstallMgr shadow dirs are named with a 14-digit timestamp (e.g.
# 20081216195754); both the newest-dir lookup and the prune below match on it.
_TS_DIR_RE = re.compile(r'^\d{14}$')
# A catalogue being written carries this until it is whole, so one the app
# was closed on is never read as the newest.
_PART = '.part'


def _shadow_path() -> str | None:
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


def _parse_conf_lines(raw_lines: Iterable[str]) -> dict[str, Any]:
    """Parse SWORD .conf line strings (no file I/O) → dict of fields.

    Accepts raw lines from a file or from zip bytes; folds `\\`
    continuations the same way SWORD does.
    """
    info: dict[str, Any] = {}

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
                info[k] = sword_bridge._conf_text(v)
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


def _parse_conf(path: str) -> dict[str, Any]:
    """Return dict of name/description/type from a SWORD .conf file."""
    try:
        # utf-8-sig strips a leading BOM that would otherwise break the
        # `[Module]` header detection on the first line.
        with open(path, encoding='utf-8-sig', errors='replace') as f:
            raw_lines = f.readlines()
    except OSError:
        return {}
    return _parse_conf_lines(raw_lines)


def installed_module_metadata(name: str) -> dict[str, Any] | None:
    """Catalogue-shaped metadata from the installed module's own conf.

    Keep sideloaded books, and books missing from a stale catalogue, visible
    with their collection and source attribution even while offline.
    """
    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule(name)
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
_CATALOGUE_INDEX_FILE = 'catalogue.json'
_CATALOGUE_INDEX_SCHEMA = 1


def _catalogue_entry(info: dict[str, Any]) -> dict[str, Any] | None:
    """Turn parsed `.conf` fields into one catalogue entry dict."""
    name = info.get('name')
    if not name:
        return None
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

    return {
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
    }


def _save_catalogue_index(shadow_dir: str,
                          entries: list[dict[str, Any]]) -> None:
    """Persist the parsed catalogue as one JSON file beside `mods.d/` so
    future sessions skip re-parsing ~500 individual `.conf` files."""
    mods_d = os.path.join(shadow_dir, 'mods.d')
    try:
        mtime_ns = os.stat(mods_d).st_mtime_ns
    except OSError:
        return
    serial = [{**m, 'features': sorted(m.get('features', ()))} for m in entries]
    dst = os.path.join(shadow_dir, _CATALOGUE_INDEX_FILE)
    tmp = dst + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump({
                'schema': _CATALOGUE_INDEX_SCHEMA,
                'mods_d_mtime_ns': mtime_ns,
                'modules': serial,
            }, fh, separators=(',', ':'), ensure_ascii=False)
        os.replace(tmp, dst)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _load_catalogue_index(shadow_dir: str) -> list[dict[str, Any]] | None:
    """Load the pre-parsed catalogue index when `mods.d/` is unchanged."""
    idx = os.path.join(shadow_dir, _CATALOGUE_INDEX_FILE)
    mods_d = os.path.join(shadow_dir, 'mods.d')
    try:
        mtime_ns = os.stat(mods_d).st_mtime_ns
        with open(idx, encoding='utf-8') as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return None
    if (not isinstance(raw, dict)
            or raw.get('schema') != _CATALOGUE_INDEX_SCHEMA
            or raw.get('mods_d_mtime_ns') != mtime_ns
            or not isinstance(raw.get('modules'), list)):
        return None
    out = []
    for m in raw['modules']:
        if not isinstance(m, dict) or not m.get('name'):
            return None
        out.append({**m, 'features': set(m.get('features', ()))})
    return out


def list_available_modules() -> list[dict[str, Any]]:
    """Read available modules from the local shadow catalogue (cached in
    memory and in a single `catalogue.json` index beside `mods.d/`)."""
    global _catalog_cache
    path = _shadow_path()
    if not path:
        raise FileNotFoundError('No module list cached yet — click Refresh first.')
    with sword_bridge._lock:
        cached = _catalog_cache
    if cached is not None and cached[0] == path:
        installed = set(sword_bridge.module_names())
        return [{**m, 'installed': m['name'] in installed}
                for m in cached[1]]
    installed = set(sword_bridge.module_names())
    result = _load_catalogue_index(path)
    if result is None:
        mods_d = os.path.join(path, 'mods.d')
        result = []
        for filename in os.listdir(mods_d):
            if not filename.endswith('.conf'):
                continue
            entry = _catalogue_entry(_parse_conf(os.path.join(mods_d, filename)))
            if entry is not None:
                result.append(entry)
        result.sort(key=lambda m: m['name'].lower())
        _save_catalogue_index(path, result)
    with sword_bridge._lock:
        _catalog_cache = (path, result)
    return [{**m, 'installed': m['name'] in installed} for m in result]


def catalog_timestamp() -> datetime | None:
    """When the cached CrossWire catalogue was downloaded, or None.

    The catalogue lives in a 14-digit timestamp-named shadow dir (see
    `_shadow_path`), so the directory name is the download time."""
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


def _reachable(host: str, port: int, timeout: float=5) -> bool:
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


def _fetch_mirror(path: str, timeout: float) -> bytes:
    """Download `path` from Scriptura's mirror of the redistributable subset."""
    import urllib.error
    import urllib.request

    sword_bridge._sword_log.info('CrossWire unreachable — falling back to mirror')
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


def _fetch_scriptura(name: str, timeout: float) -> bytes:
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


def _mirror_manifest(fresh: bool=False) -> dict[str, Any]:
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
            sword_bridge._sword_log.info('mirror manifest unreadable: %s', exc)
            return {}
    return _manifest


def _catalogue_version(name: str) -> str:
    """The version the cached catalogue gives `name`, or ''."""
    shadow = _shadow_path()
    if not shadow:
        return ''
    conf = os.path.join(shadow, 'mods.d', f'{name.lower()}.conf')
    return str(_parse_conf(conf).get('version', ''))


def _module_zip_ok(name: str, blob: bytes, tier: str) -> bool:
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


def _catalogue_ok(blob: bytes, tier: str) -> bool:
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


def _fetch_crosswire(path: str, timeout: float,
                     check: Callable[..., bool] | None=None) -> bytes:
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
            sword_bridge._sword_log.info('CrossWire HTTPS failed (%s) — trying FTP',
                            exc.reason)
    else:
        sword_bridge._sword_log.info('CrossWire web server not answering — using FTP')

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
            sword_bridge._sword_log.warning('%s over FTP does not match the mirror\'s '
                               'checksum — using the mirror', path)
        except (urllib.error.URLError, OSError) as exc:
            sword_bridge._sword_log.info('CrossWire FTP failed (%s) — trying mirror', exc)
    else:
        sword_bridge._sword_log.info('CrossWire FTP not answering — trying mirror')

    blob = _fetch_mirror(path, timeout)
    if check is not None and not check(blob, 'mirror'):
        raise transfer.Damaged(f'{os.path.basename(path)} from the mirror '
                               'does not match its checksum')
    return blob


def refresh_source() -> None:
    """Download the CrossWire module catalogues and store in a new shadow dir.

    Every source's confs land in one mods.d, because that is what the rest of
    the app reads and a module's source is not something a reader should have
    to think about. Only the released repository is required: a second one
    that cannot be reached leaves the refresh with a slightly shorter list
    rather than failing it, since losing LBLA is not a reason to lose the
    other four hundred modules.
    """
    data = _fetch_crosswire(f'{_RELEASED_SOURCE}/mods.d.tar.gz', 60,
                            check=_catalogue_ok)

    ts = datetime.now().strftime('%Y%m%d%H%M%S')
    base = os.path.expanduser('~/.sword/InstallMgr')
    part = os.path.join(base, ts + _PART)
    mods_d = os.path.join(part, 'mods.d')
    os.makedirs(mods_d, exist_ok=True)

    entries_by_file: dict[str, dict[str, Any]] = {}
    _extract_catalogue(data, mods_d, entries_by_file=entries_by_file)
    sources = {}
    for source in _CATALOGUE_SOURCES[1:]:
        try:
            blob = _fetch_crosswire(f'{source}/mods.d.tar.gz', 60)
            # Unpacking is inside the guard too: a truncated or corrupt
            # archive is exactly as survivable as a failed download, and
            # leaving it outside would fail the whole refresh after the
            # released catalogue had already landed.
            for name in _extract_catalogue(blob, mods_d, skip_existing=True,
                                           entries_by_file=entries_by_file):
                sources[name] = source
        except Exception as exc:            # network, HTTP, or a bad archive
            sword_bridge._sword_log.warning('Could not read the %s catalogue: %s',
                               source, exc)

    # Ours last, and guarded the same way: a reader whose network reached
    # CrossWire but not GitHub keeps the four hundred modules they just
    # catalogued rather than losing the refresh over our own handful.
    try:
        blob = _fetch_scriptura('mods.d.tar.gz', 60)
        for name in _extract_catalogue(blob, mods_d, skip_existing=True,
                                       entries_by_file=entries_by_file):
            sources[name] = _SCRIPTURA_SOURCE
    except Exception as exc:
        sword_bridge._sword_log.warning('Could not read the Scriptura catalogue: %s', exc)

    entries = sorted(entries_by_file.values(), key=lambda m: m['name'].lower())
    _save_catalogue_index(part, entries)
    with open(os.path.join(part, _SOURCES_FILE), 'w', encoding='utf-8') as fh:
        json.dump(sources, fh)
    os.rename(part, os.path.join(base, ts))

    # Prune superseded shadow dirs — every refresh creates a fresh
    # timestamp dir and _shadow_path only ever reads the newest, so old
    # ones would otherwise accumulate a few MB of .conf trees forever. The
    # same goes for one left unfinished.
    for d in os.listdir(base):
        if d != ts and _TS_DIR_RE.match(d.removesuffix(_PART)):
            shutil.rmtree(os.path.join(base, d), ignore_errors=True)


def _extract_catalogue(
        data: bytes, mods_d: str, skip_existing: bool = False,
        entries_by_file: dict[str, dict[str, Any]] | None = None) -> list[str]:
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
            fname = os.path.basename(member.name)
            if not fname or fname in ('.', '..'):
                continue
            target = os.path.join(mods_d, fname)
            if skip_existing and os.path.exists(target):
                continue
            fobj = tar.extractfile(member)
            if fobj is None:
                continue
            raw_bytes = fobj.read()
            with open(target, 'wb') as out:
                out.write(raw_bytes)
            info = _parse_conf_lines(
                raw_bytes.decode('utf-8-sig', errors='replace').splitlines())
            name = info.get('name')
            if name:
                written.append(name)
                if entries_by_file is not None:
                    entry = _catalogue_entry(info)
                    if entry is not None:
                        entries_by_file[fname] = entry
    return written


def catalogue_has(module_name: str) -> bool:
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


def _module_source(module_name: str) -> str | None:
    """Which repository a catalogued module came from, or None for the
    released one (whose modules are the ordinary zip install)."""
    path = _shadow_path()
    if not path:
        return None
    try:
        with open(os.path.join(path, _SOURCES_FILE), encoding='utf-8') as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return None
        source = data.get(module_name)
        return source if isinstance(source, str) else None
    except (OSError, ValueError):
        # No file, or an unreadable one: every module is from the released
        # repository. That is the state every shadow dir written before this
        # existed is in, and the right answer for all of them.
        return None


def install_module(module_name: str) -> None:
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


def _extract_module_zip(data: bytes) -> None:
    """Install every module in a downloaded module zip into ~/.sword/."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        _install_zip(zf)


# Dictionary and general-book drivers read DataPath as a file prefix
# (`…/easton/easton` names easton.dat, easton.idx…), not as a directory.
_PREFIX_DRIVERS = frozenset(
    {'RawLD', 'RawLD4', 'zLD', 'OldzLD', 'RawGenBook', 'zGenBook'})


def _module_files(info: dict[str, Any]) -> tuple[str, str | None]:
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


def _owns(dir_rel: str, path: str) -> bool:
    """Whether `path`, relative to ~/.sword, lies in a module's directory."""
    return bool(dir_rel) and path.startswith(dir_rel + '/')


def _dir_shared(dir_rel: str, module_name: str) -> bool:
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


def _zip_path(member: zipfile.ZipInfo) -> str:
    """A zip member's name relative to the archive root (no leading `./`)."""
    name: str = member.filename
    while name.startswith('./'):
        name = name[2:]
    return name


def _drop_index(module_name: str) -> None:
    """Delete a module's search index, so the next search rebuilds it from
    the text now on disk. An index outlives an update otherwise: its schema
    version is all _index_is_valid checks, and it would go on finding the
    words the old version had."""
    try:
        os.remove(module_search._get_index_path(module_name))
    except FileNotFoundError:
        pass
    except OSError:
        sword_bridge._sword_log.warning('could not delete the search index of %s',
                           module_name)


def _new_staging() -> str:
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


def _swap_data(staging: str, name: str, dir_rel: str,
               prefix: str | None) -> None:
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


def _commit(staging: str, modules: Any, loose: bool=False) -> None:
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


def _install_zip(zf: zipfile.ZipFile, names: Iterable[str] | None=None,
                 cipher_keys: dict[str, str] | None=None) -> None:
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
    sword_bridge._reset()


_HREF_RE = re.compile(r'href="([^"?/][^"]*)"', re.I)


def _list_remote_dir(path: str, timeout: float=60) -> list[str]:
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


def _install_raw_module(module_name: str, source: str) -> None:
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
    sword_bridge._reset()


def _module_data_dir(info: dict[str, Any]) -> str:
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


def remove_module(module_name: str) -> None:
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
    sword_bridge._reset()


# ── Module sideload (import from local .zip) ───────────────────────────────────

def _category_from_info(info: dict[str, Any]) -> str:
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


def _zip_conf_members(infos: Any) -> Iterator[Any]:
    """Yield ZipInfo entries that are SWORD module confs (mods.d/*.conf)."""
    for i in infos:
        if i.is_dir():
            continue
        if 'mods.d' in i.filename.split('/') and i.filename.lower().endswith('.conf'):
            yield i


def cmp_version(a: str, b: str) -> int:
    """Compare two SWORD version strings. Returns -1, 0, or 1.

    Compares dotted numeric components (1.10 > 1.9); falls back to a
    plain string compare when a component isn't numeric.
    """
    def parts(v: str) -> list[Any]:
        out = []
        for chunk in str(v).split('.'):
            out.append((0, int(chunk)) if chunk.isdigit() else (1, chunk))
        return out
    pa, pb = parts(a), parts(b)
    if pa == pb:
        return 0
    return -1 if pa < pb else 1


def installed_version(module_name: str) -> str:
    """Return the Version= of an installed module, or '' if unknown."""
    conf = os.path.join(_SWORD_PATH, 'mods.d', f'{module_name.lower()}.conf')
    if not os.path.exists(conf):
        return ''
    return str(_parse_conf(conf).get('version', ''))


def newest_history(mod: Any) -> str:
    """What the catalogue's version of `mod` changed, in its makers' words:
    its own version's History line, else the newest one; '' with none."""
    history: dict[str, str] = mod.get('history') or {}
    if not history:
        return ''
    version = mod.get('version', '')
    if version in history:
        return history[version]
    newest = max(history, key=functools.cmp_to_key(cmp_version))
    return history[newest]


def available_updates() -> list[Any]:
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


def can_remove_module(module_name: str) -> bool:
    """True if the module lives in the user's ~/.sword and can be deleted.

    System modules (in /usr/share/sword) are read-only — `remove_module`
    refuses them — so the UI shouldn't offer removal for those.
    """
    return os.path.exists(
        os.path.join(_SWORD_PATH, 'mods.d', f'{module_name.lower()}.conf'))


def is_encrypted_module(module_name: str) -> bool:
    """True if the installed module's conf declares a CipherKey line.

    Used to gate the wrong-cipher-key detection so non-encrypted modules
    (and valid non-Latin scripts) are never flagged.
    """
    for base in (_SWORD_PATH, '/usr/share/sword'):
        conf = os.path.join(base, 'mods.d', f'{module_name.lower()}.conf')
        if os.path.exists(conf):
            return 'cipherkey' in _parse_conf(conf)
    return False


def inspect_module_zip(zip_bytes: bytes) -> list[dict[str, Any]]:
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

    installed = {n.lower() for n in sword_bridge.module_names()}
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


def _safe_extract(zf: zipfile.ZipFile, member: zipfile.ZipInfo, dest: str) -> None:
    """Extract one zip member under dest, refusing paths that escape it."""
    target = os.path.realpath(os.path.join(dest, member.filename))
    root = os.path.realpath(dest)
    if target != root and not target.startswith(root + os.sep):
        raise BadModule(f'Unsafe path in zip: {member.filename}')
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with zf.open(member) as src, open(target, 'wb') as out:
        shutil.copyfileobj(src, out)


def _write_cipher_key(module_name: str, key: str) -> None:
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


def install_module_from_zip(zip_bytes: bytes, names: Iterable[str],
                            cipher_keys: dict[str, str] | None=None) -> None:
    """Extract the named modules from an in-memory SWORD zip into ~/.sword.

    `names` selects which detected modules to install (a multi-module zip
    may carry more than the user wants). `cipher_keys` is an optional
    {name: key} map written into each installed conf after extraction.
    Validation happens before any file is written, so a bad zip leaves no
    partial state.
    """
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        _install_zip(zf, set(names), cipher_keys)


def set_cipher_key(module_name: str, key: str) -> None:
    """Set/replace the CipherKey of an already-installed module, then reset
    caches so the next chapter load decrypts with the new key."""
    _write_cipher_key(module_name, key)
    sword_bridge._reset()
