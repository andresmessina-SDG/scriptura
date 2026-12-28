"""One-file backup and restore of the user's study data.

Bundles the five stores a reader accumulates by hand — annotations
(highlights, underlines, notes, tags), journal entries, sermon manuscripts,
bookmarks, and reading-plan progress — into a single JSON document the user
can keep anywhere. Settings and downloaded content are deliberately excluded:
preferences are device-local, and modules/packs are re-downloadable from
Module Manager.

Restore replaces the five stores wholesale. That is the honest
semantic for the primary use case (bringing your study life to a new
machine); merging two divergent annotation histories has no right
answer, so we don't pretend to do it. The window confirms with the
incoming counts before calling restore().

VERSION 2 added the journal, VERSION 3 the sermons, VERSION 4 bookmarks of
pages that are not in the Bible, VERSION 5 the orders of service, VERSION 6
the layouts of their slides and the reader's own pictures in them. Only a
backup the reader saves has the pictures: the daily copy stays on this device,
where they are already, and fourteen of each would be a waste. An older file
restores with that section empty, which is exactly right — it was written by a
Scriptura that had none. The bump is for the other direction: validate()
refuses a payload from a newer version, so an older Scriptura declines the
file rather than silently dropping the writing in it.

daily_copy() writes the same document once a day to a folder on this
device, and keeps the last DAILY_KEEP of them. It runs at launch, before the
reader touches anything, so a copy never holds a mistake made that day; and
once an hour after that, so an app left open across midnight still makes the
next day's copy. restore() writes one more copy to the same folder first —
of what it is about to replace, since the day's copy is from launch and the
words written since would otherwise go with the wrong file chosen.
"""

import contextlib
import datetime
import json
import logging
import os
from typing import Any

import paths
import settings

FORMAT = 'scriptura-study-data'
VERSION = 6
DAILY_KEEP = 14
_DAILY_PREFIX = 'scriptura-study-data-'

_log = logging.getLogger('scriptura.backup')


def collect(pictures: bool = False) -> dict[str, Any]:
    """The full backup document, ready for json.dump. With `pictures`, those
    of the reader's own that the orders of service show."""
    import annotations
    import bookmarks
    import journal
    import orders
    import reading_plans
    import sermons
    doc = {
        'format': FORMAT,
        'version': VERSION,
        'exported': datetime.date.today().isoformat(),
        'annotations': annotations.export_raw(),
        'journal': journal.export_raw(),
        'sermons': sermons.export_raw(),
        'bookmarks': bookmarks.export_raw(),
        'reading_plans': reading_plans.export_raw(),
        'orders': orders.export_raw(),
    }
    if pictures:
        wait = settings.get('present_wait')
        doc['present_wait'] = wait
        doc['pictures'] = orders.export_pictures(wait)
    return doc


def validate(payload: Any) -> dict[str, Any]:
    """Check that `payload` is a backup document this version can restore.
    Returns it typed; raises ValueError with a user-presentable reason."""
    if not isinstance(payload, dict) or payload.get('format') != FORMAT:
        raise ValueError('not a Scriptura study-data file')
    ver = payload.get('version')
    if type(ver) is not int or ver < 1 or ver > VERSION:
        raise ValueError('made by a newer version of Scriptura')
    for key, typ in (('annotations', dict), ('journal', dict),
                     ('sermons', dict), ('bookmarks', list),
                     ('reading_plans', dict), ('orders', dict),
                     ('pictures', dict), ('present_wait', str)):
        if not isinstance(payload.get(key, typ()), typ):
            raise ValueError('file is damaged')
    if not all(isinstance(blob, str)
               for blob in payload.get('pictures', {}).values()):
        raise ValueError('file is damaged')
    # The reading-plan inner shapes are consumed without further checks
    # (get_active does start_dates.get(...)), so a damaged section must be
    # rejected here rather than crash the plan UI after a restore.
    plans = payload.get('reading_plans', {})
    plan_id = plans.get('plan_id')
    starts = plans.get('start_dates', {})
    completed = plans.get('completed', {})
    if ((plan_id is not None and not isinstance(plan_id, str))
            or not isinstance(starts, dict)
            or not all(isinstance(k, str)
                       and (v is None or isinstance(v, str))
                       for k, v in starts.items())
            or not isinstance(completed, dict)
            or not all(isinstance(days, list)
                       and all(type(day) is int and day >= 0 for day in days)
                       for days in completed.values())):
        raise ValueError('file is damaged')
    for bm in payload.get('bookmarks', []):
        if (isinstance(bm, dict) and isinstance(bm.get('module'), str)
                and isinstance(bm.get('key'), str)):
            continue            # a page of a book or a dictionary
        if (not isinstance(bm, dict)
                or not isinstance(bm.get('book'), str)
                or type(bm.get('chapter')) is not int or bm['chapter'] < 1
                or (bm.get('verse') is not None
                    and (type(bm.get('verse')) is not int
                         or bm['verse'] < 0))):
            raise ValueError('file is damaged')
    return payload


def counts(payload: dict[str, Any]) -> dict[str, int]:
    """Entry counts for the restore confirmation dialog:
    verse annotations + chapter notes, journal entries, sermons, bookmarks,
    plan days marked read."""
    n_annotations = 0
    for chapter_data in payload.get('annotations', {}).values():
        if isinstance(chapter_data, dict):
            n_annotations += len(chapter_data)
    entries = payload.get('journal', {}).get('entries', {})
    n_journal = len(entries) if isinstance(entries, dict) else 0
    preached = payload.get('sermons', {}).get('sermons', {})
    n_sermons = len(preached) if isinstance(preached, dict) else 0
    shown = payload.get('orders', {}).get('orders', {})
    n_orders = len(shown) if isinstance(shown, dict) else 0
    n_days = 0
    completed = payload.get('reading_plans', {}).get('completed', {})
    if isinstance(completed, dict):
        n_days = sum(len(v) for v in completed.values() if isinstance(v, list))
    return {
        'annotations': n_annotations,
        'journal': n_journal,
        'sermons': n_sermons,
        'bookmarks': len(payload.get('bookmarks', [])),
        'plan_days': n_days,
        'orders': n_orders,
    }


def restore(payload: dict[str, Any]) -> list[str]:
    """Replace all the stores with the (validated) payload's contents.
    Missing sections are treated as empty — the file's state is the truth.

    Returns the keys of any sections that did not reach disk. A store whose
    write failed still holds the restored data in memory, so the app looks
    right until the next launch: the caller must not report success without
    checking this.

    A copy of the current stores goes to the backups folder first, so a
    wrong file is one more Restore… away from undone. A copy that cannot be
    written is logged and the restore goes ahead: the reader confirmed it.
    """
    import annotations
    import bookmarks
    import journal
    import orders
    import reading_plans
    import sermons
    safety_copy()
    pictures = orders.restore_pictures(payload.get('pictures', {}))
    if payload.get('present_wait') in payload.get('pictures', {}):
        settings.put('present_wait', payload['present_wait'])
    return [key for key, ok in (
        ('annotations', annotations.replace_all(payload.get('annotations', {}))),
        ('journal', journal.replace_all(payload.get('journal', {}))),
        ('sermons', sermons.replace_all(payload.get('sermons', {}))),
        ('bookmarks', bookmarks.replace_all(payload.get('bookmarks', []))),
        ('reading_plans', reading_plans.replace_all(payload.get('reading_plans', {}))),
        ('orders', orders.replace_all(payload.get('orders', {})) and pictures),
    ) if not ok]


def _daily_copies(folder: str) -> list[str]:
    """Daily copy file names, oldest first (ISO dates sort by name)."""
    return sorted(n for n in os.listdir(folder)
                  if n.startswith(_DAILY_PREFIX) and n.endswith('.json'))


def daily_copy(folder: str | None = None,
               today: datetime.date | None = None) -> str | None:
    """Write today's copy unless one exists, then drop all but the newest
    DAILY_KEEP. Returns the path written, or None. Never raises: a failed
    copy must not stop the app from opening."""
    try:
        folder = folder or paths.backups_dir()
        day = (today or datetime.date.today()).isoformat()
        dest = os.path.join(folder, f'{_DAILY_PREFIX}{day}.json')
        written = None
        if not os.path.exists(dest):
            doc = collect()
            doc['exported'] = day
            _write_copy(dest, doc)
            written = dest
        # Days the app was not opened make no copy, so this keeps the last
        # DAILY_KEEP days of use, not of the calendar.
        copies = _daily_copies(folder)
        for name in copies[:-DAILY_KEEP]:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                _log.warning('could not prune old backup %s', name)
        return written
    except Exception:
        _log.exception('daily copy failed')
        return None


def _write_copy(dest: str, doc: dict[str, Any]) -> None:
    """Write `doc` at `dest` atomically. A write that raises part-way
    takes its `.tmp` with it: a half-written copy is not a copy, and left
    there it sat in the folder the Restore dialog opens on, uncounted by
    the pruning."""
    tmp = dest + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except Exception:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def safety_copy(folder: str | None = None) -> str | None:
    """Write a copy of the stores as they stand, named for the moment and
    for why: `…-2026-09-17-143005-before-restore.json`. Sorts before the
    day's own copy, so the Daily Copies row still lands on that one, and is
    pruned with the rest. Never raises; returns the path, or None."""
    try:
        folder = folder or paths.backups_dir()
        now = datetime.datetime.now()
        stem = os.path.join(
            folder, f'{_DAILY_PREFIX}{now:%Y-%m-%d-%H%M%S}-before-restore')
        dest = f'{stem}.json'
        n = 2
        while os.path.exists(dest) and n < 1000:
            dest = f'{stem}-{n}.json'
            n += 1
        doc = collect()
        doc['exported'] = now.date().isoformat()
        _write_copy(dest, doc)
        return dest
    except Exception:
        _log.exception('safety copy failed')
        return None


def newest_daily_copy(folder: str | None = None) -> str | None:
    """The most recent daily copy, or None when there is none yet."""
    folder = folder or paths.backups_dir()
    if not os.path.isdir(folder):
        return None
    copies = _daily_copies(folder)
    return os.path.join(folder, copies[-1]) if copies else None
