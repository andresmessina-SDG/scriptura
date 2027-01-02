"""Generic Books (SWORD type "Generic Books"): their contents tree and entries.
"""

import re
from typing import Any

import Sword

import sword_bridge


# ── Generic Books ────────────────────────────────────────────────────────────
# Generic Books (SWORD type "Generic Books") are tree-keyed rather than
# verse-keyed. Examples: Didache, Westminster Confession, Apostolic
# Fathers, Book of Common Prayer, theological treatises. Their primary
# access pattern is "browse a table of contents, click an entry, read"
# — not chapter navigation. The bridge below exposes:
#   - is_genbook_module(name)
#   - list_genbook_entries(name) → [(path, label, depth), ...] in document order
#   - load_genbook_entry(name, path) → rendered HTML for that entry
#
# Cached per-module since walking the tree key on every popover open
# would be wasteful (the structure doesn't change at runtime).

_GENBOOK_TOC_CACHE: dict[str, list[tuple[str, str, int]]] = {}
sword_bridge._session_caches.append(_GENBOOK_TOC_CACHE)


def is_genbook_module(module_name: str) -> bool:
    """True for SWORD type 'Generic Books'."""
    return sword_bridge.module_type(module_name) == 'Generic Books'


def _genbook_tree_key(mod: Any) -> Any:
    """Try to get a TreeKey wrapper for a Generic Book module. The SWIG
    bindings vary across distros — getKey() may return a plain SWKey
    that's missing firstChild/nextSibling/parent. Try several known
    cast paths; return None if none work (caller falls back to a flat
    increment-based walk)."""
    # createKey() should return the right subtype for the module
    try:
        k = mod.createKey()
        if hasattr(k, 'firstChild'):
            return k
    except Exception:
        pass
    try:
        raw = mod.getKey()
    except Exception:
        return None
    if hasattr(raw, 'firstChild'):
        return raw
    # SWIG-generated static-cast helpers
    for caster_name in ('TreeKeyIdx_castTo', 'TreeKey_castTo'):
        caster = getattr(Sword, caster_name, None)
        if caster:
            try:
                tk = caster(raw)
                if hasattr(tk, 'firstChild'):
                    return tk
            except Exception:
                continue
    for cls_name in ('TreeKeyIdx', 'TreeKey'):
        cls = getattr(Sword, cls_name, None)
        if cls and hasattr(cls, 'castTo'):
            try:
                tk = cls.castTo(raw)
                if hasattr(tk, 'firstChild'):
                    return tk
            except Exception:
                continue
    return None


def list_genbook_entries(module_name: str,
                         max_entries: int=4000) -> list[tuple[str, str, int]]:
    """Walk the Generic Book's TreeKey in document order and return a flat
    list of (path, label, depth) tuples — path is the full TreeKey string
    (e.g. '/Chapter 1/Section 2'), label is the local name to show, depth
    is the indentation level for TOC rendering.

    Cached per module. Two strategies:
      1. If we can obtain a real TreeKey wrapper (firstChild/nextSibling/
         parent), do a proper depth-first walk — gives accurate depth.
      2. Otherwise fall back to mod.increment() in document order and
         derive depth from the path's '/' separator count. Loses fidelity
         on TreeKey conventions that don't reflect depth in the path but
         works for the common case (Didache, Westminster, etc.)."""
    if module_name in _GENBOOK_TOC_CACHE:
        return _GENBOOK_TOC_CACHE[module_name]

    entries: list[Any] = []
    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule(module_name)
        if mod is None:
            _GENBOOK_TOC_CACHE[module_name] = entries
            return entries

        # Helpers that adapt across binding variants. TreeKeyIdx's path
        # accessor is spelled `getKeyText` on some bindings and `getText`
        # on others (and short-name might be `getLocalName` or a missing
        # method entirely). Try each and fall back to str(key).
        def _path_of(k: Any) -> str:
            for name in ('getKeyText', 'getText', 'getShortText'):
                fn = getattr(k, name, None)
                if fn is None:
                    continue
                try:
                    v = fn()
                    if v is None:
                        continue
                    return str(v)
                except Exception:
                    continue
            try:
                return str(k)
            except Exception:
                return ''

        def _label_of(k: Any, path: str) -> str:
            fn = getattr(k, 'getLocalName', None)
            if fn:
                try:
                    v = fn()
                    if v:
                        return str(v)
                except Exception:
                    pass
            return path.rsplit('/', 1)[-1] or path

        tk = _genbook_tree_key(mod)
        if tk is not None:
            try:
                tk.root()

                def _depth() -> int:
                    fn = getattr(tk, 'getLevel', None)
                    if fn:
                        try:
                            return int(fn())
                        except Exception:
                            pass
                    return _path_of(tk).count('/')

                def _record() -> None:
                    path = _path_of(tk)
                    if not path or path == '/':
                        return
                    label = _label_of(tk, path)
                    entries.append((path, label, max(0, _depth() - 1)))

                if tk.firstChild():
                    while len(entries) < max_entries:
                        _record()
                        if tk.firstChild():
                            continue
                        while True:
                            if tk.nextSibling():
                                break
                            if not tk.parent():
                                _GENBOOK_TOC_CACHE[module_name] = entries
                                return entries
                            try:
                                if int(tk.getLevel()) <= 0:
                                    _GENBOOK_TOC_CACHE[module_name] = entries
                                    return entries
                            except Exception:
                                pass
            except Exception:
                sword_bridge._sword_log.exception('genbook tree walk failed for %s', module_name)
                entries = []

        if not entries:
            # Flat fallback: increment the module forward, collecting
            # paths as we go. Depth derived from '/' count in path.
            def _mod_path() -> str:
                for name in ('getKeyText', 'getKey'):
                    fn = getattr(mod, name, None)
                    if fn is None:
                        continue
                    try:
                        v = fn()
                        if v is None:
                            continue
                        # getKey() returns a key object; getKeyText
                        # returns a string. Stringify either way.
                        return str(v)
                    except Exception:
                        continue
                return ''

            try:
                try:
                    mod.setKeyText('/')
                except Exception:
                    pass
                seen = set()
                count = 0
                while count < max_entries:
                    try:
                        mod.increment()
                    except Exception:
                        sword_bridge._sword_log.exception(
                            'contents of %s cut short', module_name)
                        break
                    try:
                        if sword_bridge._walk_ended(mod.popError()):
                            break
                    except Exception:
                        pass
                    path = _mod_path()
                    if not path or path == '/':
                        count += 1
                        continue
                    if path in seen:
                        # increment looped or stalled; bail rather than
                        # spin forever
                        break
                    seen.add(path)
                    label = path.rsplit('/', 1)[-1] or path
                    depth = max(0, path.count('/') - 1)
                    entries.append((path, label, depth))
                    count += 1
            except Exception:
                sword_bridge._sword_log.exception('genbook flat walk failed for %s', module_name)

    _GENBOOK_TOC_CACHE[module_name] = entries
    return entries


#: Code that two books print as text: Calvin's closing tags, and a stray
#: mark in The Dolorous Passion (once in Calvin, with a reference repeated).
_STRAY_CODE = re.compile(
    r'(?:&amp;lt;|&lt;)/div\d?(?:&amp;gt;|&gt;)|(?:PS 32:1)?&amp;gt;')
#: A letter encoded twice: "GoÃ«rres" for "Goërres".
_TWICE_ENCODED = re.compile('\u00c3[\u0080-\u00bf]')


def _clean(rendered: str) -> str:
    if '&' in rendered:
        rendered = _STRAY_CODE.sub('', rendered)
    return _TWICE_ENCODED.sub(
        lambda m: m.group(0).encode('latin-1').decode('utf-8'), rendered)


def load_genbook_entry(module_name: str, path: str) -> str:
    """read_genbook_entry, or '' where the entry can't be read."""
    try:
        return read_genbook_entry(module_name, path)
    except Exception:
        sword_bridge._sword_log.exception('genbook load failed for %s %r', module_name, path)
        return ''


def read_genbook_entry(module_name: str, path: str) -> str:
    """Render the Generic Book entry at the given TreeKey path. Returns
    the rendered HTML string; raises where SWORD does. Uses setKeyText (which
    works on the base SWKey regardless of binding variant) instead of
    constructing a fresh TreeKey."""
    if not path:
        return ''
    with sword_bridge._lock:
        mod = sword_bridge.mgr().getModule(module_name)
        if mod is None:
            return ''
        mod.setKeyText(path)
        rendered = str(mod.renderText())
        # OSIS filters can move a book's notes into entry attributes,
        # leaving empty anchors in renderText. Read them before another
        # entry replaces the map, under the same SWORD lock.
        if '<note' in rendered:
            notes = {n: body for n, _kind, body in sword_bridge._collect_footnotes(mod)}
            def restore_note(match: re.Match[str]) -> str:
                if (match.group(2) or '').strip():
                    return match.group(0)
                key = re.search(r'swordFootnote="([^"]+)"', match.group(1))
                body = notes.get(key.group(1)) if key else None
                if not body:
                    return match.group(0)
                # The 1689 Confession escapes verse-list dots: 'Luke 16,29\\.31'.
                body = body.replace('\\.', '.')
                return '<note' + match.group(1).rstrip('/') + '>' + body + '</note>'
            # Lazy attributes: a greedy run would take a self-closing
            # note's slash and stretch to the next note's close.
            rendered = re.sub(r'<note\b([^>]*?)(?:/>|>(.*?)</note>)',
                              restore_note, rendered, flags=re.DOTALL)
        return _clean(rendered)
