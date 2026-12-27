"""Orders of service: what a church will show on its screen, in order.

An order is a title and a list of items. An item says where its words are to
be found, not what they are: a passage in a Bible, a hymn by its number, a
creed. Only words of the reader's own are kept here whole. So an order takes
a few lines on the disk, and a hymn mended in the app is mended in every
order that sings it.

Verses are in **app space** (KJV numbering), as the sermons' anchors are.

A picture of the reader's own is copied into the app's folder, because the
file it came from may be on a memory stick by Sunday.
"""

import base64
import hashlib
import json
import logging
import os
import uuid
from datetime import datetime
from typing import Any, Callable

import paths

ORDERS_FILE: str = paths.orders_path()
_log = logging.getLogger('scriptura.orders')

SCHEMA_VERSION = 1
#: What an order saved to a file says it is.
FILE_FORMAT = 'scriptura-order'

Item = dict[str, Any]
Order = dict[str, Any]
Store = dict[str, Any]

_cache: Store | None = None
_load_failed: bool = False
_on_save_error: Callable[[], None] | None = None
_save_error_reported = False


def set_save_error_handler(handler: Callable[[], None]) -> None:
    global _on_save_error
    _on_save_error = handler


def load_failed() -> bool:
    _load()
    return _load_failed


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ''


def _ints(value: Any, least: int) -> list[int]:
    if not isinstance(value, list):
        return []
    return [v for v in value if type(v) is int and v >= least]


def clean(raw: Any) -> Item | None:
    """One stored item, or None if it cannot be shown."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get('kind')
    if kind == 'bible':
        chapter = raw.get('chapter')
        if (not _str(raw.get('module')) or not _str(raw.get('book'))
                or type(chapter) is not int or chapter < 1):
            return None
        return {'kind': kind, 'module': raw['module'],
                'second': _str(raw.get('second')), 'book': raw['book'],
                'chapter': chapter, 'one': bool(raw.get('one')),
                'verses': sorted(set(_ints(raw.get('verses'), 0)))}
    if kind == 'hymn' and _str(raw.get('hymn')):
        return {'kind': kind, 'hymn': raw['hymn'],
                'stanzas': _ints(raw.get('stanzas'), 0)}
    if kind == 'text' and (_str(raw.get('title')) or _str(raw.get('words'))):
        return {'kind': kind, 'title': _str(raw.get('title')),
                'words': _str(raw.get('words'))}
    if kind == 'creed' and _str(raw.get('creed')):
        return {'kind': kind, 'creed': raw['creed']}
    if kind == 'question' and type(raw.get('n')) is int:
        return {'kind': kind, 'n': raw['n']}
    if kind == 'collect' and _str(raw.get('key')):
        return {'kind': kind, 'key': raw['key'],
                'lang': _str(raw.get('lang')) or 'en'}
    if (kind == 'picture' and raw.get('source') in ('art', 'stone', 'file')
            and _str(raw.get('image')) and '..' not in raw['image']
            and not os.path.isabs(raw['image'])):
        return {'kind': kind, 'source': raw['source'], 'image': raw['image'],
                **{k: _str(raw.get(k)) for k in ('title', 'caption', 'credit')}}
    return None


def _items(raw: Any) -> list[Item]:
    if not isinstance(raw, list):
        return []
    return [i for i in map(clean, raw) if i is not None]


def _order(order_id: str, raw: Any) -> Order | None:
    if not isinstance(raw, dict):
        return None
    return {'id': order_id, 'title': _str(raw.get('title')),
            'items': _items(raw.get('items')),
            'created': _str(raw.get('created')) or None,
            'modified': _str(raw.get('modified')) or None}


# ── Load / save ──────────────────────────────────────────────────────────────

def _empty() -> Store:
    return {'version': SCHEMA_VERSION, 'orders': {}}


def _load() -> Store:
    global _cache, _load_failed
    if _cache is not None:
        return _cache
    if not os.path.exists(ORDERS_FILE):
        _cache = _empty()
        return _cache
    try:
        with open(ORDERS_FILE, encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError('orders.json is not an object')
    except OSError:
        _log.exception('load failed, using defaults')
        _cache = _empty()
        _load_failed = True
        paths.unread.add(ORDERS_FILE)
    except paths.UNPARSEABLE:
        _log.exception('load failed, using defaults')
        _cache = _empty()
        _load_failed = True
        paths.quarantine_unreadable(ORDERS_FILE)
    else:
        stored = data.get('orders')
        ver = data.get('version')
        _cache = {'version': ver if type(ver) is int else SCHEMA_VERSION,
                  'orders': stored if isinstance(stored, dict) else {}}
    return _cache


def _save(data: Store) -> bool:
    """Write the store, reporting whether it reached disk. Atomic, as in
    sermons.py; the cache is updated either way."""
    global _cache, _save_error_reported
    _cache = data
    tmp = ORDERS_FILE + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        paths.set_aside_unread(ORDERS_FILE)
        os.replace(tmp, ORDERS_FILE)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        _log.exception('Failed to save')
        if _on_save_error is not None and not _save_error_reported:
            _save_error_reported = True
            try:
                _on_save_error()
            except Exception:
                _log.exception('save-error handler raised')
        return False
    _save_error_reported = False
    return True


# ── Reading ──────────────────────────────────────────────────────────────────

def get(order_id: str | None) -> Order | None:
    return _order(order_id or '', _load()['orders'].get(order_id))


def all_orders() -> list[Order]:
    """Every order, the one last worked on first."""
    found = [o for o in (_order(i, raw) for i, raw in
                         _load()['orders'].items()) if o is not None]
    return sorted(found, key=lambda o: (o['modified'] or '', o['created'] or ''),
                  reverse=True)


# ── Writing ──────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now().astimezone().isoformat()


def save(order_id: str, title: str, items: list[Item]) -> bool:
    data = _load()
    old = data['orders'].get(order_id)
    now = _now()
    data['orders'][order_id] = {
        'title': ' '.join(title.split()), 'items': _items(items),
        'created': (old.get('created') if isinstance(old, dict) else None) or now,
        'modified': now}
    return _save(data)


def create(title: str, items: list[Item] | None = None) -> str:
    order_id = uuid.uuid4().hex
    save(order_id, title, items or [])
    return order_id


def add(order_id: str, items: list[Item]) -> bool:
    """Put items at the end of an order."""
    order = get(order_id)
    return order is not None and save(order_id, order['title'],
                                      order['items'] + items)


def delete(order_id: str) -> Order | None:
    """Take an order away; returns it, for Undo."""
    order = get(order_id)
    if order is None:
        return None
    data = _load()
    del data['orders'][order_id]
    return order if _save(data) else None


def restore(order: Order) -> bool:
    data = _load()
    data['orders'][order['id']] = {k: v for k, v in order.items() if k != 'id'}
    return _save(data)


# ── Pictures of the reader's own ─────────────────────────────────────────────

#: The longest side kept. A photograph from a phone is far wider than any
#: projector, and drawing it takes the memory it is wide.
_LONGEST = 2560


def picture_path(name: str) -> str:
    return os.path.join(paths.order_pictures_dir(), os.path.basename(name))


def keep_picture(path: str) -> str:
    """Copy a picture into the app's folder and return its name there.
    Raises GLib.Error for a file that is not a picture."""
    from gi.repository import GdkPixbuf
    pix = GdkPixbuf.Pixbuf.new_from_file(path)
    pix = pix.apply_embedded_orientation() or pix
    longest = max(pix.get_width(), pix.get_height())
    if longest > _LONGEST:
        by = _LONGEST / longest
        pix = pix.scale_simple(max(1, round(pix.get_width() * by)),
                               max(1, round(pix.get_height() * by)),
                               GdkPixbuf.InterpType.BILINEAR) or pix
    if pix.get_has_alpha():
        _ok, blob = pix.save_to_bufferv('png', [], [])
        ext = 'png'
    else:
        _ok, blob = pix.save_to_bufferv('jpeg', ['quality'], ['90'])
        ext = 'jpg'
    return _keep(bytes(blob), ext)


def _keep(blob: bytes, ext: str) -> str:
    name = f'{hashlib.sha256(blob).hexdigest()[:20]}.{ext}'
    dest = picture_path(name)
    if not os.path.exists(dest):
        with open(dest + '.tmp', 'wb') as f:
            f.write(blob)
        os.replace(dest + '.tmp', dest)
    return name


# ── To and from a file ───────────────────────────────────────────────────────

def to_file(order: Order) -> dict[str, Any]:
    """An order to carry to another computer, its own pictures with it."""
    pictures = {}
    for item in order['items']:
        if item['kind'] == 'picture' and item['source'] == 'file':
            try:
                with open(picture_path(item['image']), 'rb') as f:
                    pictures[item['image']] = base64.b64encode(
                        f.read()).decode('ascii')
            except OSError:
                _log.warning('picture %s is gone', item['image'])
    return {'format': FILE_FORMAT, 'version': SCHEMA_VERSION,
            'title': order['title'], 'items': order['items'],
            'pictures': pictures}


def from_file(doc: Any) -> str:
    """Keep an order read from a file; returns its id. Raises ValueError for
    a file that is not one."""
    if not isinstance(doc, dict) or doc.get('format') != FILE_FORMAT:
        raise ValueError('not an order of service')
    if type(doc.get('version')) is not int or doc['version'] > SCHEMA_VERSION:
        raise ValueError('made by a newer version of Scriptura')
    items = _items(doc.get('items'))
    pictures = doc.get('pictures')
    pictures = pictures if isinstance(pictures, dict) else {}
    for item in items:
        blob = pictures.get(item.get('image', ''))
        if item.get('source') == 'file' and isinstance(blob, str):
            ext = 'png' if item['image'].endswith('.png') else 'jpg'
            item['image'] = _keep(base64.b64decode(blob, validate=True), ext)
    return create(_str(doc.get('title')), items)


# ── Backup ───────────────────────────────────────────────────────────────────

def export_raw() -> Store:
    """The whole store, for study-data backup. Treat as read-only."""
    return _load()


def replace_all(data: Any) -> bool:
    stored = data.get('orders') if isinstance(data, dict) else None
    return _save({'version': SCHEMA_VERSION,
                  'orders': stored if isinstance(stored, dict) else {}})
