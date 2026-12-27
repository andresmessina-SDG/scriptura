"""The reader's bookmarks, newest first.

A bookmark is a place, with a name if the reader gave it one. The place is
either a chapter or verse, in the app's own (King James) numbering, or a page
of something that is not a Bible: `module` and `key`, where the key is what
that page answers to (a book's entry, a dictionary's heading, a day).
"""
import json
import logging
import os
from typing import Any, Callable, TypedDict

import paths


class Bookmark(TypedDict, total=False):
    book: str
    chapter: int
    verse: int | None
    module: str
    key: str
    label: str      # the reference in English, or the page's title
    name: str       # the reader's own, when there is one


_FILE: str = paths.bookmarks_path()
_log = logging.getLogger('scriptura.bookmarks')
_load_failed: bool = False  # Flipped if an existing file failed to parse; the
                            # window reads this once at startup for a toast.
# The UI registers a handler so a failed save (disk full, bad permissions)
# becomes a visible toast instead of a bookmark that silently vanishes on
# the next launch — see annotations.py for the same pattern.
_on_save_error: Callable[[], None] | None = None


def set_save_error_handler(handler: Callable[[], None]) -> None:
    global _on_save_error
    _on_save_error = handler


def load_failed() -> bool:
    _load()  # ensure load was attempted before we read the flag
    return _load_failed


def _clean(entry: Any) -> Bookmark | None:
    """A stored entry as a bookmark that can be opened, or None: a file
    edited by hand held a chapter as text, and failed when pressed."""
    if not isinstance(entry, dict):
        return None
    out: Bookmark
    if isinstance(entry.get('module'), str) and isinstance(entry.get('key'), str):
        if not entry['module'] or not entry['key']:
            return None
        out = {'module': entry['module'], 'key': entry['key'],
               'label': str(entry.get('label') or entry['key'])}
    else:
        book, chapter = entry.get('book'), entry.get('chapter')
        verse = entry.get('verse')
        if (not isinstance(book, str) or not book
                or type(chapter) is not int or chapter < 1):
            return None
        out = place(book, chapter,
                    verse if type(verse) is int and verse > 0 else None)
    name = entry.get('name')
    if isinstance(name, str) and name.strip():
        out['name'] = name.strip()
    return out


def _load() -> list[Bookmark]:
    global _load_failed
    if not os.path.exists(_FILE):
        return []
    try:
        with open(_FILE, encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError('bookmarks.json is not an array')
        paths.unread.discard(_FILE)
        return [bm for bm in map(_clean, data) if bm is not None]
    except OSError:
        if not _load_failed:
            _log.exception('load failed, using defaults')
            _load_failed = True
        paths.unread.add(_FILE)
        return []
    except paths.UNPARSEABLE:
        if not _load_failed:
            _log.exception('load failed, using defaults')
            _load_failed = True
            paths.quarantine_unreadable(_FILE)
        return []


def _save(data: list[Bookmark]) -> bool:
    """Write the store, reporting whether it reached disk.
    Atomic write — see annotations.py for the rationale."""
    tmp = _FILE + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        paths.set_aside_unread(_FILE)
        os.replace(tmp, _FILE)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        _log.exception('save failed')
        if _on_save_error is not None:
            try:
                _on_save_error()
            except Exception:
                _log.exception('save-error handler raised')
        return False
    return True


def get_all() -> list[Bookmark]:
    return _load()


def place(book: str, chapter: int, verse: int | None = None) -> Bookmark:
    """A chapter or a verse, as an entry."""
    return {'book': book, 'chapter': chapter, 'verse': verse,
            'label': f'{book} {chapter}' + (f':{verse}' if verse else '')}


def page(module: str, key: str, title: str) -> Bookmark:
    """A page of a book, dictionary or other resource, as an entry."""
    return {'module': module, 'key': key, 'label': title}


def where(bm: Bookmark) -> tuple[Any, ...]:
    """What makes two bookmarks the same place, whatever they are called."""
    if 'module' in bm:
        return bm['module'], bm['key']
    return bm['book'], bm['chapter'], bm.get('verse') or None


def find(bm: Bookmark) -> int | None:
    """Where in the list this place is saved, or None."""
    at = where(bm)
    return next((i for i, e in enumerate(_load()) if where(e) == at), None)


def verses_in(book: str, chapter: int) -> list[int]:
    """The verses of a chapter that are bookmarked."""
    return [e['verse'] or 0 for e in _load()
            if e.get('book') == book and e['chapter'] == chapter
            and e.get('verse')]


def holds(bm: Bookmark) -> bool:
    """Whether the page this place is on has a bookmark: any in its chapter,
    or the page itself."""
    if 'module' in bm:
        return find(bm) is not None
    return any(where(e)[:2] == where(bm)[:2] for e in _load()
               if 'module' not in e)


def add_place(bm: Bookmark) -> bool:
    """Save a place at the top of the list. False when it was there already,
    or when it did not reach the disk."""
    data = _load()
    if any(where(e) == where(bm) for e in data):
        return False
    data.insert(0, bm)
    return _save(data)


def add(book: str, chapter: int, verse: int | None = None) -> bool:
    return add_place(place(book, chapter, verse))


def rename(index: int, name: str) -> bool:
    """Give a bookmark a name, or take it away with an empty one."""
    data = _load()
    if not 0 <= index < len(data):
        return False
    name = ' '.join(name.split())
    if name == data[index].get('name', ''):
        return True
    data[index].pop('name', None)
    if name:
        data[index]['name'] = name
    return _save(data)


def move(index: int, to: Bookmark) -> bool:
    """Put a bookmark at another place, keeping its name and its position in
    the list, as a ribbon moves on through a printed Bible."""
    data = _load()
    if not 0 <= index < len(data) or any(where(e) == where(to) for e in data):
        return False
    moved: Bookmark = {**to}
    if data[index].get('name'):
        moved['name'] = data[index]['name']
    data[index] = moved
    return _save(data)


def remove(index: int) -> Bookmark | None:
    """Delete the bookmark at `index`; returns it so the caller can offer
    an undo (see restore), or None if the index was stale or the disk
    refused."""
    data = _load()
    if 0 <= index < len(data):
        bm = data.pop(index)
        return bm if _save(data) else None
    return None


def restore(index: int, bm: Bookmark) -> None:
    """Reinsert a bookmark removed by remove() at its old position — the
    undo half. The index is clamped in case the list changed meanwhile, and
    a place saved again since is left as it is."""
    data = _load()
    if any(where(e) == where(bm) for e in data):
        return
    data.insert(min(max(index, 0), len(data)), bm)
    _save(data)


def export_raw() -> list[Bookmark]:
    """The whole list, for study-data backup. Treat as read-only."""
    return _load()


def replace_all(data: list[Bookmark]) -> bool:
    """Swap in a whole list (study-data restore); same entry filtering
    as _load. Returns whether the new list reached disk."""
    return _save([bm for bm in map(_clean, data) if bm is not None])
