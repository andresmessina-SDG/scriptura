import json
import logging
import os
import shutil
from datetime import datetime
from typing import Any, Callable, TypedDict

import paths

ANNOTATIONS_FILE: str = paths.annotations_path()
_log = logging.getLogger('scriptura.annotations')

# The on-disk JSON is intentionally schemaless across versions —
# legacy data may have a bare highlight color string where a current
# file has a verse dict; chapter_note may be a string or a dict.
# We type the cache as dict[str, Any] for that reason; specific
# helpers narrow via isinstance() at the boundary.
ChapterData = dict[str, Any]
Annotations = dict[str, ChapterData]


class ChapterNoteData(TypedDict):
    note: str
    tags: list[str]


_cache: Annotations | None = None
_load_failed: bool = False  # Set if an existing file failed to parse; the
                            # window reads this once at startup to surface a toast.

# The UI registers a handler here so a failed save (disk full, bad
# permissions) becomes a visible toast. _save() updates the in-memory
# cache before writing, so without this the change would persist for the
# session and silently vanish on the next launch.
_on_save_error: Callable[[], None] | None = None
# Reported once per run of failures, not once per write. Autosave
# writes on a timer, so an unwritable store would otherwise stack a
# toast every time the reader paused typing. Cleared by the next
# write that succeeds, so a disk that frees up says so again.
_save_error_reported = False

# The open Annotations window, told of every save so its list follows marks
# made elsewhere. One slot: the app keeps one such window at a time.
_on_change: Callable[[], None] | None = None


def set_change_handler(handler: Callable[[], None] | None) -> None:
    global _on_change
    _on_change = handler


def set_save_error_handler(handler: Callable[[], None]) -> None:
    global _on_save_error, _save_error_reported
    _on_save_error = handler
    _save_error_reported = False


def load_failed() -> bool:
    _load()  # ensure load was attempted before we read the flag
    return _load_failed


# ── Keys and versification ───────────────────────────────────────────────────
#
# A mark belongs to a PLACE IN SCRIPTURE, not to the module that happened to be
# open when it was made. The store is keyed `book/chapter` and its verse numbers
# are app space (KJV), so a note written in the KJV is there in the RVR60 and in
# whatever Russian text is installed next year.
#
# The public functions still take `module` first. It is not part of the key: it
# is the LENS — and `None` is a caller that already speaks app space, such as
# the Annotations window writing back an entry it read out of this store. A module renders its own verse numbers, and on a Synodal or
# Vulgate psalter its verse 1 is the superscription, which is app-space verse 0.
# So every number crossing this boundary is translated — inward on write,
# outward on read — and callers go on speaking the numbers they can see.

def _chapter_key(book: str, chapter: int) -> str:
    return f"{book}/{chapter}"


def _sword() -> Any:
    """sword_bridge, or None. Imported lazily and defensively: this module
    is loaded by the backup and test paths, which must not drag libsword in,
    and a broken import must degrade to identity rather than lose a mark."""
    try:
        import sword_bridge
        return sword_bridge
    except ImportError:
        return None


def _content() -> Any:
    """content, or None. Lazy and defensive for the same reason as _sword():
    the backup and test paths load this module and must not drag the bridges
    in. It is content, not sword_bridge, because an eBible translation renders
    its own chapters — asking SWORD for one returns [] without raising, which
    is what silently flattened the map below to the identity."""
    try:
        import content
        return content
    except ImportError:
        return None


def _is_mapped(module: str | None, book: str, chapter: int) -> bool:
    """Whether this module numbers this chapter differently from app space.
    False for KJV/KJVA and every module without versification tables, which
    is most of them — the identity path costs one cached lookup."""
    if not module:
        return False
    sb = _sword()
    if sb is None:
        return False
    try:
        return sb.mapped_chapter(module, book, chapter) is not None
    except Exception:
        _log.exception('versification of %r unknown', module)
        return False


def _to_app(module: str | None, book: str, chapter: int,
            verse: int | None) -> int | None:
    """A verse number as the module renders it → the app-space verse."""
    if verse is None or not module:
        return verse
    sb = _sword()
    if sb is None:
        return verse
    try:
        mapped: int | None = sb.map_verse_to_app(module, book, chapter, verse)
    except Exception:
        _log.exception('%s %s:%s not mapped from %r', book, chapter, verse, module)
        return verse
    return mapped


# ── Sub-verse keys ───────────────────────────────────────────────────────────
#
# App space cannot always tell two of a module's lines apart. SWORD's own
# Vulg→KJV table sends both Vulg Ps 3:1 (the superscription) and 3:2 (the
# first line of the psalm) to KJV Ps 3:1, and the Synodal table does the same
# with its two-line psalm titles. A store keyed on the app verse alone
# therefore has one slot for two lines: the second mark landed on the first
# line, and a note written on one destroyed the note on the other.
#
# So a key is the app verse, plus an OSIS sub-verse letter for the second and
# later lines folded into it — `1`, `1!b`, `1!c`, the notation OSIS and USFM
# already use for exactly this. 128 verses in the Vulgate need one, 58 in the
# Synodal, none at all in a KJV-keyed module.
#
# A module that prints those lines as one still sees one mark: `get_annotations`
# folds the sub-keys it has no line for into the line that carries their app
# verse, merging losslessly. Marking that line writes the base key; CLEARING it
# clears the whole fold, because a reader can only be clearing what they were
# shown.

_SUB = '!'


def _base_verse(key: str) -> int | None:
    """The app verse a store key belongs to — `1!b` → 1 — or None if the key
    is not a verse key at all."""
    try:
        return int(key.split(_SUB, 1)[0])
    except ValueError:
        return None


def _store_key(app: int, nth: int) -> str:
    """The key for the `nth` module line folded into app verse `app`, counting
    from 0. Beyond `z` the index is spelt out, which no real table reaches —
    the worst case in any installed versification is two."""
    if nth == 0:
        return str(app)
    return (f'{app}{_SUB}{chr(ord("b") + nth - 1)}' if nth <= 25
            else f'{app}{_SUB}{nth}')


# {(module, book, chapter): ({module verse: store key}, {store key: module verse})}
_verse_map_cache: dict[tuple[str, str, int], tuple[dict[int, str], dict[str, int]]] = {}


def _verse_maps(module: str, book: str, chapter: int
                ) -> tuple[dict[int, str], dict[str, int]]:
    """({module verse: store key}, {store key: module verse}) for a mapped
    module, built by asking it which verses it renders and mapping each inward.

    Built by walking the module's own lines rather than mapping app space
    outward because app space cannot express every module verse: a Synodal
    psalter numbers the superscription, so its Psalm 3:1 is app verse 0, and a
    KJV VerseKey has no verse 0 to map back from. Walking the lines also gives
    the collision its answer — the second line to claim an app verse takes the
    next sub-key rather than overwriting the first.

    load_chapter is cached and the pane is about to call it anyway.
    """
    key = (module, book, chapter)
    cached = _verse_map_cache.get(key)
    if cached is not None:
        return cached
    inward: dict[int, str] = {}
    outward: dict[str, int] = {}
    sb, ct = _sword(), _content()
    if sb is not None and ct is not None:
        try:
            seen: dict[int, int] = {}
            for mverse, _html in ct.load_chapter(module, book, chapter):
                app = sb.map_verse_to_app(module, book, chapter, mverse)
                skey = _store_key(app, seen.get(app, 0))
                seen[app] = seen.get(app, 0) + 1
                inward[mverse] = skey
                outward[skey] = mverse
        except Exception:
            _log.exception('could not map %s %s %s', module, book, chapter)
            inward, outward = {}, {}
    _verse_map_cache[key] = (inward, outward)
    return inward, outward


def _write_key(module: str | None, book: str, chapter: int, verse: int) -> str:
    """The store key a mark on this module's `verse` is written to."""
    if not module or not _is_mapped(module, book, chapter):
        return str(_to_app(module, book, chapter, verse))
    inward, _outward = _verse_maps(module, book, chapter)
    return inward.get(verse) or str(_to_app(module, book, chapter, verse))


def _fold_keys(module: str | None, book: str, chapter: int,
               verse: int) -> list[str]:
    """Every store key shown on the line this module renders as `verse`.

    More than one only when the store holds a sub-key this module has no line
    of its own for — a mark a Vulgate reader made on the second half of a
    superscription, read in the KJV, which prints the two as one verse.
    """
    own = _write_key(module, book, chapter, verse)
    base = _base_verse(own)
    if base is None:
        return [own]
    outward = (_verse_maps(module, book, chapter)[1]
               if module and _is_mapped(module, book, chapter) else {})
    chap = _load().get(_chapter_key(book, chapter), {})
    extra = sorted(k for k in chap
                   if k != 'chapter_note' and k != own
                   and _base_verse(k) == base and k not in outward)
    return [own] + extra


def _to_module(module: str | None, book: str, chapter: int,
               verse: int | str | None) -> int | None:
    """A store key (or app verse) → the number this module renders for it."""
    if verse is None:
        return None
    if not module:
        return _base_verse(str(verse))
    inward, outward = _verse_maps(module, book, chapter)
    if str(verse) in outward:
        return outward[str(verse)]
    base = _base_verse(str(verse))
    if base is None:
        return None
    # A key this module has no line of its own for falls onto the line that
    # carries its app verse — the same fold get_annotations reads with.
    return outward.get(str(base), base)


def module_verse(module: str | None, book: str, chapter: int,
                 verse: int | str | None) -> int | None:
    """The number `module` renders for a store key.

    Public because callers outside this file hold store keys now — the window
    repainting a pane, the detail pane quoting the verse — and they must not
    reach for `sword_bridge.map_target_verse` to do it. That one maps through a
    KJV VerseKey, which has no verse 0, so a mark on a psalter's superscription
    comes back unchanged and lands on the wrong line. See _verse_maps.
    """
    return _to_module(module, book, chapter, verse)


def app_verse(module: str | None, book: str, chapter: int,
              verse: int | None) -> int | None:
    """The app-space verse for a number `module` is rendering — the twin of
    `module_verse`, and the door anything WRITING a reference goes through.

    A journal anchor is app space for the same reason a mark's key is: it
    belongs to a place in Scripture, not to whichever module was open. The
    save_* functions do this conversion themselves from a module verse, so
    only a caller building a reference by hand needs this.
    """
    return _to_app(module, book, chapter, verse)


# ── Timestamps ───────────────────────────────────────────────────────────────

def _now() -> str:
    """Local time, seconds precision, ISO 8601 with offset. Local rather than
    UTC because the only thing these are read for is a date shown to the
    reader, and a mark made at 11pm belongs to that evening."""
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _stamp(entry: dict[str, Any]) -> None:
    """Record when this annotation was first made and last touched.
    Entries written before this existed simply have neither."""
    now = _now()
    entry.setdefault('created', now)
    entry['modified'] = now


# ── Migration: module-keyed (v1) → reference-keyed (v2) ──────────────────────

def _merge_tags(a: list[str], b: list[str]) -> list[str]:
    out = [t for t in a if isinstance(t, str)]
    for t in b:
        if isinstance(t, str) and t not in out:
            out.append(t)
    return out


def _merge_entry(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Fold one verse's annotation into another's at the same reference.

    Only reachable when the reader marked the same verse in two modules. The
    rule is lossless: nothing the reader typed is dropped. Two different notes
    become two paragraphs rather than one of them winning silently.
    """
    merged = dict(old)
    if not merged.get('highlight') and new.get('highlight'):
        merged['highlight'] = new['highlight']
    merged['underline'] = bool(merged.get('underline')) or bool(new.get('underline'))
    a = (merged.get('note') or '').strip()
    b = (new.get('note') or '').strip()
    if a and b and a != b:
        merged['note'] = f'{a}\n\n{b}'
    elif b and not a:
        merged['note'] = b
    merged['tags'] = _merge_tags(merged.get('tags') or [], new.get('tags') or [])
    for field, pick in (('created', min), ('modified', max)):
        stamps = [s for s in (merged.get(field), new.get(field))
                  if isinstance(s, str) and s]
        if stamps:
            merged[field] = pick(stamps)
    return merged


def _merge_chapter_note(old: Any, new: Any) -> Any:
    a = _chapter_note_data(old)
    b = _chapter_note_data(new)
    if a is None:
        return new
    if b is None:
        return old
    at, bt = a['note'].strip(), b['note'].strip()
    note = f'{at}\n\n{bt}' if at and bt and at != bt else (at or bt)
    return {'note': note, 'tags': _merge_tags(a['tags'], b['tags'])}


def _migrate(data: Annotations) -> tuple[Annotations, bool]:
    """Rekey `module/book/chapter` → `book/chapter`, verses into app space.

    Idempotent: a store already in the new shape has no three-part keys and
    comes back untouched. Runs on load and on restore-from-backup, so an old
    backup file restored next year still lands in the new shape.
    """
    legacy = [k for k in data if k.count('/') == 2]
    if not legacy:
        return data, False

    out: Annotations = {k: v for k, v in data.items() if k.count('/') != 2}
    for key in legacy:
        verses = data[key]
        if not isinstance(verses, dict):
            continue
        module, book, chapter_str = key.split('/', 2)
        try:
            chapter = int(chapter_str)
        except ValueError:
            continue
        dest = out.setdefault(_chapter_key(book, chapter), {})
        for vkey, anno in verses.items():
            if vkey == 'chapter_note':
                dest['chapter_note'] = (
                    _merge_chapter_note(dest['chapter_note'], anno)
                    if 'chapter_note' in dest else anno)
                continue
            try:
                verse = int(vkey)
            except ValueError:
                continue
            if isinstance(anno, str):
                anno = {'highlight': anno}
            if not isinstance(anno, dict):
                continue
            app_key = _write_key(module, book, chapter, verse)
            dest[app_key] = (_merge_entry(dest[app_key], anno)
                             if app_key in dest else anno)
    return out, True


def _backup_v1() -> None:
    """Keep the module-keyed file beside the new one before the first
    migrated write. The migration is one-way and these are the reader's
    irreplaceable marks; a copy costs nothing."""
    bak = ANNOTATIONS_FILE + '.v1.bak'
    if os.path.exists(ANNOTATIONS_FILE) and not os.path.exists(bak):
        try:
            shutil.copy2(ANNOTATIONS_FILE, bak)
        except OSError:
            _log.exception('could not back up the pre-migration store')


def _load() -> Annotations:
    global _cache, _load_failed
    if _cache is not None:
        return _cache
    if not os.path.exists(ANNOTATIONS_FILE):
        _cache = {}
        return _cache
    try:
        with open(ANNOTATIONS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # Corrupted file producing a non-dict — start over rather than crash.
        if not isinstance(data, dict):
            raise ValueError('annotations.json is not an object')
        _cache = data
    except OSError:
        _log.exception('load failed, using defaults')
        _cache = {}
        _load_failed = True
        paths.unread.add(ANNOTATIONS_FILE)
    except paths.UNPARSEABLE:
        _log.exception('load failed, using defaults')
        _cache = {}
        _load_failed = True
        paths.quarantine_unreadable(ANNOTATIONS_FILE)
    else:
        migrated, changed = _migrate(_cache)
        if changed:
            _backup_v1()
            _save(migrated)
    return _cache


def _save(data: Annotations) -> bool:
    """Write the store, reporting whether it reached disk.

    The cache is updated either way — the running app must reflect what the
    user just did — so the return value is the only signal that the file
    behind it is stale.
    """
    global _cache, _save_error_reported
    _cache = data
    if _on_change is not None:
        try:
            _on_change()
        except Exception:
            _log.exception('change handler raised')
    # Atomic write: build the file beside the destination, fsync, then
    # os.replace (atomic on POSIX). A crash mid-write leaves the
    # original intact instead of truncating it to zero bytes —
    # annotations.json holds the user's irreplaceable highlights,
    # notes, and tags.
    tmp = ANNOTATIONS_FILE + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        paths.set_aside_unread(ANNOTATIONS_FILE)
        os.replace(tmp, ANNOTATIONS_FILE)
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


def _fold_into(out: ChapterData, key: str, anno: Any) -> None:
    """Add one mark to a rendered line, merging if the line already carries
    one. Reached only where two store keys share a line — see _fold_keys."""
    if key in out and isinstance(out[key], dict) and isinstance(anno, dict):
        out[key] = _merge_entry(out[key], anno)
    else:
        out.setdefault(key, anno)


def get_annotations(module: str, book: str, chapter: int) -> ChapterData:
    """This chapter's marks, keyed by the verse numbers `module` renders.

    The store speaks app space; the caller is about to index this with the
    numbers it read out of the module, so the translation happens here. A
    sub-verse key this module prints as part of another line folds into that
    line rather than disappearing — a KJV reader sees the mark a Vulgate
    reader made on the second half of a superscription.
    """
    chap = _load().get(_chapter_key(book, chapter), {})
    if not chap:
        return chap
    mapped = _is_mapped(module, book, chapter)
    if not mapped and not any(_SUB in k for k in chap):
        return chap                       # the common path: no lens, no folds
    out: ChapterData = {}
    for vkey, anno in chap.items():
        if vkey == 'chapter_note':
            out[vkey] = anno
            continue
        if _base_verse(vkey) is None:
            continue
        target = _to_module(module, book, chapter, vkey)
        if target is None:
            continue
        _fold_into(out, str(target), anno)
    return out


def _ensure_verse_dict(data: Annotations, key: str, vkey: str) -> None:
    if key not in data:
        data[key] = {}
    if vkey not in data[key] or not isinstance(data[key][vkey], dict):
        old_val = data[key].get(vkey)
        data[key][vkey] = {'highlight': old_val if isinstance(old_val, str) else None}


def _verse_slot(module: str | None, book: str, chapter: int,
                verse: int | str) -> tuple[Annotations, str, str]:
    """(store, chapter key, store key) ready to be written into.

    A caller with no module (the Annotations window, writing back a row it
    read out of this store) already holds the store key and passes it through.
    """
    data = _load()
    key = _chapter_key(book, chapter)
    vkey = (str(verse) if module is None
            else _write_key(module, book, chapter, int(verse)))
    _ensure_verse_dict(data, key, vkey)
    return data, key, vkey


def _clear_folded(data: Annotations, module: str | None, book: str,
                  chapter: int, verse: int | str, field: str,
                  empty: Any) -> None:
    """Clearing a line clears every mark shown on it.

    Only bites where this module prints two store keys as one line: the reader
    can only be clearing what they were shown, and leaving the sibling set
    would put the highlight straight back on the next render.
    """
    if module is None:
        return
    key = _chapter_key(book, chapter)
    for vkey in _fold_keys(module, book, chapter, int(verse))[1:]:
        slot = data.get(key, {}).get(vkey)
        if isinstance(slot, dict) and slot.get(field) not in (None, False):
            slot[field] = empty
            _stamp(slot)


def save_highlight(module: str | None, book: str, chapter: int,
                   verse: int | str, color: str | None) -> None:
    data, key, vkey = _verse_slot(module, book, chapter, verse)
    data[key][vkey]['highlight'] = color
    _stamp(data[key][vkey])
    if color is None:
        _clear_folded(data, module, book, chapter, verse, 'highlight', None)
    _save(data)


def save_underline(module: str | None, book: str, chapter: int,
                   verse: int | str, enabled: bool) -> None:
    data, key, vkey = _verse_slot(module, book, chapter, verse)
    data[key][vkey]['underline'] = enabled
    _stamp(data[key][vkey])
    if not enabled:
        _clear_folded(data, module, book, chapter, verse, 'underline', False)
    _save(data)


def save_note(module: str | None, book: str, chapter: int,
              verse: int | str, text: str | None) -> None:
    data, key, vkey = _verse_slot(module, book, chapter, verse)
    data[key][vkey]['note'] = text
    _stamp(data[key][vkey])
    _save(data)


def save_tags(module: str | None, book: str, chapter: int,
              verse: int | str, tags: list[str]) -> None:
    data, key, vkey = _verse_slot(module, book, chapter, verse)
    # Coerce to strings before stripping — defensive against None / non-string
    # entries that can sneak in from corrupt JSON or tests.
    data[key][vkey]['tags'] = [
        str(t).strip() for t in tags if t is not None and str(t).strip()
    ]
    _stamp(data[key][vkey])
    _save(data)


def save_note_and_tags(module: str | None, book: str, chapter: int,
                       verse: int | str, text: str | None,
                       tags: list[str]) -> None:
    """Write a verse's note and tags in a single atomic save."""
    data, key, vkey = _verse_slot(module, book, chapter, verse)
    slot = data[key][vkey]
    slot['note'] = text
    slot['tags'] = [
        str(t).strip() for t in tags if t is not None and str(t).strip()
    ]
    _stamp(slot)
    _save(data)


def get_all_tags() -> list[str]:
    tags: set[str] = set()
    for verses in _load().values():
        for anno in verses.values():
            if isinstance(anno, dict):
                tags.update(anno.get('tags', []))
    return sorted(tags)


def get_tag_counts() -> dict[str, int]:
    """Return {tag: count} across every verse annotation and chapter note."""
    counts: dict[str, int] = {}
    for verses in _load().values():
        for anno in verses.values():
            if not isinstance(anno, dict):
                continue
            for t in anno.get('tags', []) or []:
                if isinstance(t, str) and t.strip():
                    counts[t] = counts.get(t, 0) + 1
    return counts


def tag_spellings(counts: dict[str, int]) -> list[list[str]]:
    """The tags in `counts` as groups: "Faith" and "faith" are one tag. In
    each group the spelling most used comes first."""
    groups: dict[str, list[str]] = {}
    for tag in sorted(counts, key=lambda t: (-counts[t], t)):
        groups.setdefault(tag.casefold(), []).append(tag)
    return list(groups.values())


def rename_tag(old: str, new: str) -> None:
    """Rename tag `old` → `new` across every annotation. If `new` already
    sits on the same annotation as `old`, the result is deduped, so this
    doubles as a merge. No-op when either side is empty or the names match."""
    old = (old or '').strip()
    new = (new or '').strip()
    if not old or not new or old == new:
        return
    data = _load()
    changed = False
    for verses in data.values():
        for anno in verses.values():
            if not isinstance(anno, dict):
                continue
            tags = anno.get('tags')
            if not tags or old not in tags:
                continue
            seen: set[str] = set()
            out: list[str] = []
            for t in tags:
                if not isinstance(t, str):
                    continue
                replaced = new if t == old else t
                if replaced not in seen:
                    seen.add(replaced)
                    out.append(replaced)
            anno['tags'] = out
            changed = True
    if changed:
        _save(data)


def delete_tag(tag: str) -> None:
    """Remove `tag` from every annotation it appears on. Notes/highlights
    are untouched."""
    tag = (tag or '').strip()
    if not tag:
        return
    data = _load()
    changed = False
    for verses in data.values():
        for anno in verses.values():
            if not isinstance(anno, dict):
                continue
            tags = anno.get('tags')
            if not tags or tag not in tags:
                continue
            anno['tags'] = [t for t in tags if t != tag]
            changed = True
    if changed:
        _save(data)


def _chapter_note_data(raw: Any) -> ChapterNoteData | None:
    """Normalise chapter_note storage: string (old) or dict (new) → dict."""
    if isinstance(raw, str):
        return {'note': raw, 'tags': []}
    if isinstance(raw, dict):
        return {'note': raw.get('note', ''), 'tags': raw.get('tags', [])}
    return None


def get_chapter_note(module: str, book: str, chapter: int) -> str | None:
    raw = _load().get(_chapter_key(book, chapter), {}).get('chapter_note')
    d = _chapter_note_data(raw)
    return d['note'] if d and d['note'].strip() else None


def get_chapter_note_data(module: str, book: str, chapter: int) -> ChapterNoteData | None:
    raw = _load().get(_chapter_key(book, chapter), {}).get('chapter_note')
    return _chapter_note_data(raw)


def _write_chapter_note(book: str, chapter: int, note: str,
                        tags: list[str]) -> None:
    data = _load()
    key = _chapter_key(book, chapter)
    if key not in data:
        data[key] = {}
    if note.strip() or tags:
        entry: dict[str, Any] = {'note': note, 'tags': tags}
        existing = data[key].get('chapter_note')
        if isinstance(existing, dict):
            for field in ('created', 'modified'):
                if existing.get(field):
                    entry[field] = existing[field]
        _stamp(entry)
        data[key]['chapter_note'] = entry
    else:
        data[key].pop('chapter_note', None)
    _save(data)


def save_chapter_note(module: str | None, book: str, chapter: int, text: str) -> None:
    existing = _chapter_note_data(
        _load().get(_chapter_key(book, chapter), {}).get('chapter_note'))
    _write_chapter_note(book, chapter, text,
                        existing['tags'] if existing else [])


def save_chapter_note_tags(module: str | None, book: str, chapter: int, tags: list[str]) -> None:
    existing = _chapter_note_data(
        _load().get(_chapter_key(book, chapter), {}).get('chapter_note'))
    _write_chapter_note(book, chapter,
                        existing['note'] if existing else '', tags)


def save_chapter_note_and_tags(module: str | None, book: str, chapter: int,
                               text: str, tags: list[str]) -> None:
    """Write a chapter note and its tags in a single atomic save."""
    clean = [str(t).strip() for t in tags if t is not None and str(t).strip()]
    _write_chapter_note(book, chapter, text, clean)


def delete_annotation(module: str | None, book: str, chapter: int,
                      verse: int | str | None) -> Any:
    """Remove all annotation data for a verse. verse=None removes the chapter
    note. Returns the removed payload so the caller can offer an undo
    (see restore_annotation), or None if there was nothing to remove."""
    data = _load()
    key = _chapter_key(book, chapter)
    if key not in data:
        return None
    if verse is None:
        removed = data[key].pop('chapter_note', None)
    else:
        removed = data[key].pop(
            str(verse) if module is None
            else _write_key(module, book, chapter, int(verse)), None)
    if removed is not None:
        _save(data)
    return removed


def restore_annotation(module: str | None, book: str, chapter: int,
                       verse: int | str | None, payload: Any) -> None:
    """Reinstate a payload returned by delete_annotation — the undo half."""
    if payload is None:
        return
    data = _load()
    key = _chapter_key(book, chapter)
    vkey = ('chapter_note' if verse is None
            else str(verse) if module is None
            else _write_key(module, book, chapter, int(verse)))
    data.setdefault(key, {})[vkey] = payload
    _save(data)


def export_raw() -> Annotations:
    """The whole store in its on-disk shape, for study-data backup.
    Callers must treat the returned dict as read-only."""
    return _load()


def replace_all(data: Annotations) -> bool:
    """Swap in a whole store (study-data restore). Same light validation
    as _load: keep only chapter entries that are dicts. A backup written
    before the reference-keyed migration is migrated on the way in, so an
    old file restores into the shape the app now reads. Returns whether the
    new store reached disk."""
    clean = {str(k): v for k, v in data.items() if isinstance(v, dict)}
    migrated, _changed = _migrate(clean)
    return _save(migrated)
