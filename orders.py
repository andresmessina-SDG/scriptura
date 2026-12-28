"""Orders of service: what a church will show on its screen, in order.

An order is a title and a list of items. An item says where its words are to
be found, not what they are: a passage in a Bible, a hymn by its number, a
creed. Only words of the reader's own are kept here whole. So an order takes
a few lines on the disk, and a hymn mended in the app is mended in every
order that sings it.

Songs of the reader's own are kept a second time, by name, so that next month's
order can find one when this month's has been deleted.

Verses are in **app space** (KJV numbering), as the sermons' anchors are.

A picture of the reader's own is copied into the app's folder, because the
file it came from may be on a memory stick by Sunday.
"""

import base64
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime
from typing import Any, Callable

import paths

ORDERS_FILE: str = paths.orders_path()
_log = logging.getLogger('scriptura.orders')

SCHEMA_VERSION = 1
#: Kinds that came later: a file with one is not for an older Scriptura, which
#: would leave them out and say nothing.
_NEWER = {'song', 'cue', 'countdown'}
FILE_VERSION = 2
#: What an order saved to a file says it is.
FILE_FORMAT = 'scriptura-order'

_TIME_RE = re.compile(r'([01]?\d|2[0-3]):[0-5]\d')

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


#: The layouts each kind of item can have besides its own. `slide_layouts`
#: says what they look like.
LAYOUTS = {
    'text': ('title', 'section', 'point', 'body', 'columns', 'number', 'quote'),
    'bible': ('left', 'centred', 'top', 'over', 'picture', 'point',
              'behind'),
    'hymn': ('pair',), 'song': ('pair',),
    'picture': ('left', 'right', 'behind')}
#: A point over a verse is a heading, and has a heading's room.
LONGEST_POINT = 200
#: What the leader said of an item, which stays when its words are changed.
SAID = ('note', 'sermon', 'skip', 'every', 'layout')
#: And what a passage has besides its words: a point, a picture.
WITH_IT = ('point', 'source', 'image', 'credit', 'shown')
#: Which part of a picture that fills the slide, where the leader chose it.
PARTS = ('top', 'middle', 'bottom')

#: The longest a slide stays before it moves on by itself, in seconds.
MOST_SECONDS = 600


def clean(raw: Any) -> Item | None:
    """One stored item, or None if it cannot be shown."""
    if not isinstance(raw, dict):
        return None
    item = _clean_kind(raw)
    if item is None:
        return None
    # What any item may have, kept only where it says something.
    if _str(raw.get('note')).strip():
        item['note'] = raw['note'].strip()
    if _str(raw.get('sermon')).strip():     # what is preached while it shows
        item['sermon'] = raw['sermon'].strip()
    if raw.get('skip') is True:
        item['skip'] = True
    every = raw.get('every')
    if type(every) is int and 0 < every <= MOST_SECONDS:
        item['every'] = every
    if raw.get('layout') in LAYOUTS.get(item['kind'], ()):
        item['layout'] = raw['layout']
    if item.get('layout') == 'behind' and raw.get('shown') in PARTS:
        item['shown'] = raw['shown']
    return item


def _clean_kind(raw: dict) -> Item | None:
    kind = raw.get('kind')
    if kind == 'bible':
        chapter = raw.get('chapter')
        if (not _str(raw.get('module')) or not _str(raw.get('book'))
                or type(chapter) is not int or chapter < 1):
            return None
        item = {'kind': kind, 'module': raw['module'],
                'second': _str(raw.get('second')), 'book': raw['book'],
                'chapter': chapter, 'one': bool(raw.get('one')),
                'verses': sorted(set(_ints(raw.get('verses'), 0)))}
        if _str(raw.get('point')).strip():
            item['point'] = raw['point'].strip()[:LONGEST_POINT]
        if _is_picture(raw):
            item.update(source=raw['source'], image=raw['image'],
                        credit=_str(raw.get('credit')))
        return item
    if kind == 'hymn' and _str(raw.get('hymn')):
        return {'kind': kind, 'hymn': raw['hymn'],
                'stanzas': _ints(raw.get('stanzas'), 0)}
    if kind == 'text' and (_str(raw.get('title')) or _str(raw.get('words'))):
        return {'kind': kind, 'title': _str(raw.get('title')),
                'words': _str(raw.get('words'))}
    if kind == 'song' and _str(raw.get('words')).strip():
        return {'kind': kind, **{k: _str(raw.get(k)) for k in
                                 ('title', 'words', 'order', 'credit')}}
    if kind == 'cue' and _str(raw.get('title')).strip():
        return {'kind': kind, 'title': raw['title']}
    if kind == 'countdown' and _TIME_RE.fullmatch(_str(raw.get('to'))):
        return {'kind': kind, 'to': raw['to'], 'words': _str(raw.get('words'))}
    if kind == 'creed' and _str(raw.get('creed')):
        return {'kind': kind, 'creed': raw['creed']}
    if kind == 'question' and type(raw.get('n')) is int:
        return {'kind': kind, 'n': raw['n']}
    if kind == 'collect' and _str(raw.get('key')):
        return {'kind': kind, 'key': raw['key'],
                'lang': _str(raw.get('lang')) or 'en'}
    if kind == 'picture' and _is_picture(raw):
        return {'kind': kind, 'source': raw['source'], 'image': raw['image'],
                **{k: _str(raw.get(k)) for k in ('title', 'caption', 'credit')}}
    return None


def _is_picture(raw: dict) -> bool:
    return (raw.get('source') in ('art', 'stone', 'file')
            and bool(_str(raw.get('image'))) and '..' not in raw['image']
            and not os.path.isabs(raw['image']))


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
    return {'version': SCHEMA_VERSION, 'orders': {}, 'songs': {}}


def _stores(data: dict) -> Store:
    return {name: data[name] if isinstance(data.get(name), dict) else {}
            for name in ('orders', 'songs')}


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
        ver = data.get('version')
        _cache = {'version': ver if type(ver) is int else SCHEMA_VERSION,
                  **_stores(data)}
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


# ── Songs of the reader's own ────────────────────────────────────────────────

def song_key(title: str) -> str:
    """What a song is kept under: its name, however it is typed."""
    return ' '.join(title.casefold().split())


def songs() -> list[Item]:
    """Every song kept, by name."""
    found = [i for i in map(clean, _load()['songs'].values())
             if i is not None and i['kind'] == 'song']
    return sorted(found, key=lambda i: song_key(i['title']))


def keep_song(item: Item, replace: bool = True) -> None:
    """Remember a song by its name, in place of the one that had it. What
    belongs to one service (its note, its order's place) is not the song's."""
    key = song_key(item['title'])
    data = _load()
    if not key or (key in data['songs'] and not replace):
        return
    data['songs'][key] = {k: item[k] for k in
                          ('kind', 'title', 'words', 'order', 'credit')}
    _save(data)


def forget_song(title: str) -> None:
    data = _load()
    if data['songs'].pop(song_key(title), None) is not None:
        _save(data)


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

def _pictures_in(items: list[Item]) -> dict[str, str]:
    """The reader's own pictures that some items show, as text for a file."""
    pictures: dict[str, str] = {}
    for item in items:
        if item.get('source') == 'file':
            try:
                with open(picture_path(item['image']), 'rb') as f:
                    pictures[item['image']] = base64.b64encode(
                        f.read()).decode('ascii')
            except OSError:
                _log.warning('picture %s is gone', item['image'])
    return pictures


def to_file(order: Order) -> dict[str, Any]:
    """An order to carry to another computer, its own pictures with it."""
    newer = any(i['kind'] in _NEWER or 'layout' in i for i in order['items'])
    return {'format': FILE_FORMAT, 'version': FILE_VERSION if newer else 1,
            'title': order['title'], 'items': order['items'],
            'pictures': _pictures_in(order['items'])}


def from_file(doc: Any) -> str:
    """Keep an order read from a file; returns its id. Raises ValueError for
    a file that is not one."""
    if not isinstance(doc, dict) or doc.get('format') != FILE_FORMAT:
        raise ValueError('not an order of service')
    if type(doc.get('version')) is not int or doc['version'] > FILE_VERSION:
        raise ValueError('made by a newer version of Scriptura')
    items = _items(doc.get('items'))
    pictures = doc.get('pictures')
    pictures = pictures if isinstance(pictures, dict) else {}
    for item in items:
        blob = pictures.get(item.get('image', ''))
        if item.get('source') == 'file' and isinstance(blob, str):
            ext = 'png' if item['image'].endswith('.png') else 'jpg'
            item['image'] = _keep(base64.b64decode(blob, validate=True), ext)
    for item in items:
        if item['kind'] == 'song':
            keep_song(item, replace=False)
    return create(_str(doc.get('title')), items)


# ── Backup ───────────────────────────────────────────────────────────────────

def export_raw() -> Store:
    """The whole store, for study-data backup. Treat as read-only."""
    return _load()


def export_pictures(wait: str) -> dict[str, str]:
    """The reader's own pictures in every order, and the one for the wait, for
    a backup that may go to another computer."""
    items = [item for order in _load()['orders'].values()
             for item in order['items']]
    if wait:
        items.append({'source': 'file', 'image': wait})
    return _pictures_in(items)


def restore_pictures(pictures: dict[str, str]) -> bool:
    """Keep the pictures of a backup. One is named for what is in it, so one
    that is here already is left alone."""
    kept = True
    for name, blob in pictures.items():
        try:
            _keep(base64.b64decode(blob, validate=True),
                  'png' if name.endswith('.png') else 'jpg')
        except (OSError, ValueError):
            _log.exception('a picture of the backup was not kept')
            kept = False
    return kept


def replace_all(data: Any) -> bool:
    kept = data if isinstance(data, dict) else {}
    if 'songs' not in kept:     # a backup from before songs says nothing of them
        kept = {**kept, 'songs': _load()['songs']}
    return _save({'version': SCHEMA_VERSION,
                  **_stores(kept)})
