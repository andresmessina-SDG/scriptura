"""Moving bytes: chunked reads that report progress and can be cancelled,
resumable downloads, and a free-space check before a big one.

GTK-free, so the backends can use it. The download queue (downloads.py)
binds a progress callback to the worker thread; the backends call `read`
or `fetch_resumable` and never need to know whether a queue is watching.
"""

import hashlib
import json
import logging
import os
import shutil
import threading
from typing import Any

_CHUNK = 64 * 1024
_local = threading.local()
_log = logging.getLogger('scriptura.transfer')


class Cancelled(BaseException):
    """The reader cancelled the download.

    A BaseException, not an Exception: several download loops report
    progress inside `try: … except Exception: pass`, so that a failing
    progress callback cannot fail a download. Cancelling has to get past
    those, and every cleanup in them is a `finally` or `except
    BaseException` already."""


class Damaged(ValueError):
    """A download that does not match the checksum published for it."""


class NoSpace(OSError):
    """Not enough free disk space for a download: `need` and `free` bytes."""

    def __init__(self, need, free):
        super().__init__(28, f'needs {need} bytes free, {free} free')
        self.need, self.free = need, free


def bind(progress):
    """Send this thread's `read` progress to `progress(done, total)`, or
    stop with None."""
    _local.progress = progress


def report(done, total):
    progress = getattr(_local, 'progress', None)
    if progress is not None:
        progress(done, total)


def _parse_content_length(headers):
    if not headers:
        return 0
    try:
        return max(0, int(headers.get('Content-Length') or 0))
    except (TypeError, ValueError):
        return 0


def read(resp: Any) -> bytes:
    """The whole body of `resp`, read in chunks so that the bound progress
    callback hears each one (and can cancel between them)."""
    total = _parse_content_length(getattr(resp, 'headers', None))
    parts, done = [], 0
    while True:
        chunk = resp.read(_CHUNK)
        if not chunk:
            break
        parts.append(chunk)
        done += len(chunk)
        report(done, total)
    return b''.join(parts)


def ensure_space(path, need):
    """Raise NoSpace unless the file system holding `path` has `need` bytes
    free. `path` may not exist yet; its nearest existing parent is asked."""
    probe = os.path.abspath(path)
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    free = shutil.disk_usage(probe or '/').free
    if need > free:
        raise NoSpace(need, free)


def probe(url, timeout=30):
    """The size a server reports for `url` (a HEAD request), or 0 when it
    does not say."""
    import urllib.request
    req = urllib.request.Request(url, method='HEAD')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return _parse_content_length(getattr(resp, 'headers', None))


def published_sums(url, timeout=30):
    """The SHA-256 sums published beside `url` as `<url>.sha256`, as
    {file name: hex}, or None when there are none or they cannot be read.

    The file is what `sha256sum` writes: one "<hex>  <name>" line per file,
    so a pack split into parts lists each part. A bare hash on its own line
    stands for `url` itself. A missing file is not a failure: a pack
    published before its sums were is installed unchecked, as before."""
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(url + '.sha256', timeout=timeout) as resp:
            text = resp.read(64 * 1024).decode('ascii', errors='replace')
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _log.info('no checksum for %s: %s', url, exc)
        return None
    sums = {}
    for line in text.splitlines():
        bits = line.split()
        if not bits:
            continue
        digest = bits[0].lower()
        if len(digest) != 64 or not all(c in '0123456789abcdef'
                                        for c in digest):
            continue
        name = bits[1].lstrip('*') if len(bits) > 1 else url
        sums[os.path.basename(name)] = digest
    return sums or None


def sha256_of(blob):
    return hashlib.sha256(blob).hexdigest()


def check_sums(path, parts, sums):
    """Check the downloaded file `path`, made of `parts` [(url, size)] in
    order, against `sums` from published_sums. Raises Damaged on a
    mismatch. A part the sums do not name is not checked."""
    if len(parts) == 1:
        spans = [(parts[0][0], os.path.getsize(path))]
    elif all(size for _url, size in parts):
        spans = parts
    else:
        _log.info('part sizes unknown: %s not checked', path)
        return
    with open(path, 'rb') as fh:
        for url, size in spans:
            digest = hashlib.sha256()
            left = size
            while left > 0:
                chunk = fh.read(min(_CHUNK * 16, left))
                if not chunk:
                    raise Damaged(f'{os.path.basename(url)} is short')
                digest.update(chunk)
                left -= len(chunk)
            want = sums.get(os.path.basename(url))
            if want and digest.hexdigest() != want:
                raise Damaged(f'{os.path.basename(url)} does not match its '
                              'published checksum')


def _meta_path(part):
    return part + '.json'


def partial(part: str) -> tuple[int, int] | None:
    """(bytes so far, total bytes) of a download stopped part-way into
    `part`, or None when there is none to resume."""
    try:
        with open(_meta_path(part), encoding='utf-8') as fh:
            meta = json.load(fh)
        have = os.path.getsize(part)
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    sizes = meta.get('sizes', [])
    if not isinstance(sizes, list) or not all(
            type(s) is int and s >= 0 for s in sizes):
        return None
    total = sum(sizes)
    if not have or not total or have >= total:
        return None
    return have, total


def discard(part):
    """Delete a stopped download and its note."""
    for p in (part, _meta_path(part)):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


def fetch_resumable(parts, part, on_progress=None, extra=0, timeout=120):
    """Download `parts`, [(url, size)] in order, concatenated into `part`.

    A stopped download of the same parts continues where it stopped: the
    parts already whole are skipped and the one cut off is asked for from
    its last byte. A note beside the file (`part.json`) records which
    parts it holds, so a newer pack at other addresses starts again rather
    than splicing two packs together. The file is left in place on failure
    or cancel; the caller discards it once it is installed.

    `extra` is the disk space the caller needs beyond the download itself
    (unpacking it, say); both are checked before a byte is fetched.
    """
    meta = {'urls': [u for u, _s in parts], 'sizes': [s for _u, s in parts]}
    have = 0
    try:
        with open(_meta_path(part), encoding='utf-8') as fh:
            if json.load(fh) == meta:
                have = os.path.getsize(part)
    except (OSError, ValueError):
        pass
    if not have:
        discard(part)
        os.makedirs(os.path.dirname(part) or '.', exist_ok=True)
        with open(_meta_path(part), 'w', encoding='utf-8') as fh:
            json.dump(meta, fh)
        open(part, 'wb').close()
    total = sum(meta['sizes'])
    ensure_space(part, max(total - have, 0) + extra)

    import urllib.request
    done = have
    offset = 0
    with open(part, 'r+b') as out:
        for url, size in parts:
            if size and have >= offset + size:
                offset += size
                continue
            start = max(have - offset, 0)
            req = urllib.request.Request(url)
            if start:
                req.add_header('Range', f'bytes={start}-')
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if start and getattr(resp, 'status', None) != 206:
                    start = 0         # the server sent the whole part again
                out.seek(offset + start)
                out.truncate()
                done = offset + start
                while True:
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(done, total)
            offset = out.tell()
            have = offset
