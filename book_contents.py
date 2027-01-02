"""A general book's contents, as a popover: the parts folded, the reader's
own open, and a filter above them for a name typed."""
from __future__ import annotations

from typing import Any, Callable

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GLib, Gtk, Pango

import a11y
import book_markup
from book_search import fold_quotes
from gtk_utils import clear_children
from i18n import _


#: A list this short is shown whole.
_SHORT = 40
#: Filter results drawn at once; typing more narrows them.
_MAX_FOUND = 200


def _plain(text: str) -> str:
    folded: str = fold_quotes(text)
    return folded.casefold()


class BookContents(Gtk.Box):
    """`opened(path)` is called with the section pressed."""

    def __init__(self, module: str, entries: list[tuple[str, str, int]],
                 here: str | None, width: int,
                 opened: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._module = module
        self._entries = entries
        self._here = here
        self._opened = opened
        #: The open entry's row, where the keyboard starts.
        self.here_row: Gtk.ListBoxRow | None = None
        paths = [path for path, _label, _depth in entries]
        #: Each section's part, or '' at the top.
        self._part = {}
        known = set(paths)
        for path in paths:
            above = path.rsplit('/', 1)[0]
            self._part[path] = above if above in known else ''
        self._parts = set(self._part.values()) - {''}
        self._folds = bool(self._parts) and len(entries) > _SHORT
        self._open = set() if self._folds else set(self._parts)
        path = here or ''
        while path in known:        # the reader's own part, and those round it
            self._open.add(path)
            path = self._part[path]

        self._filter = Gtk.SearchEntry(
            placeholder_text=_('Find a section…'),
            margin_start=8, margin_end=8, margin_top=8, margin_bottom=4)
        a11y.set_accessible_label(self._filter, _('Find a section'))
        self._filter.connect('search-changed', lambda _e: self._fill())
        self._filter.connect('activate', self._open_first)
        self._filter.connect('stop-search', lambda _e: self._close())
        self._filter.set_visible(len(entries) > 12)
        self.append(self._filter)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class('navigation-sidebar')
        # The list's own width keeps the popover at it beside a window's edge.
        self._list.set_size_request(width, -1)
        self._list.connect('row-activated', self._on_row)
        keys = Gtk.EventControllerKey(
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self._list.add_controller(keys)
        self._scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, max_content_height=480,
            propagate_natural_height=True, child=self._list)
        self._scroll.set_size_request(width, -1)
        self.append(self._scroll)
        self._fill()
        GLib.idle_add(self._scroll_to_here)

    # ── What is listed ───────────────────────────────────────────────────

    def _shown(self, path: str) -> bool:
        path = self._part[path]
        while path:
            if path not in self._open:
                return False
            path = self._part[path]
        return True

    def _fill(self) -> None:
        sought = _plain(' '.join(self._filter.get_text().split()))
        clear_children(self._list)
        self.here_row = None
        found = 0
        for path, _label, depth in self._entries:
            if sought:
                if sought not in _plain(
                        book_markup.known_title(self._module, path)):
                    continue
                found += 1
                if found > _MAX_FOUND:
                    break
            elif not self._shown(path):
                continue
            self._list.append(self._row(path, depth, bool(sought)))
        if self._list.get_first_child() is None:
            empty = Gtk.Label(
                label=_('No sections found.') if sought
                else _('No entries in this book.'), xalign=0, wrap=True,
                margin_start=12, margin_end=12, margin_top=10, margin_bottom=10)
            empty.add_css_class('dim-label')
            self._list.append(Gtk.ListBoxRow(
                child=empty, activatable=False, selectable=False))

    def _row(self, path: str, depth: int, found: bool) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row._path = path
        line = Gtk.Box()
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                        margin_start=12 + (0 if found else depth * 14),
                        margin_end=12, margin_top=4, margin_bottom=4)
        # Wrapped, not cut short, so a long name can be read whole.
        row._title = self._label(book_markup.known_title(self._module, path))
        words.append(row._title)
        if found and self._part[path]:
            where = self._label(
                book_markup.known_title(self._module, self._part[path]))
            where.add_css_class('caption')
            where.add_css_class('dim-label')
            words.append(where)
        line.append(words)
        if path == self._here:
            line.append(Gtk.Image(
                icon_name='scriptura-object-select-symbolic', margin_end=12))
            # SELECTED is a tristate: GTK reads it as an int.
            row.update_state([Gtk.AccessibleState.SELECTED], [1])
            self.here_row = row
        if self._folds and not found and path in self._parts:
            opened = path in self._open
            fold = Gtk.Button(
                icon_name='scriptura-pan-down-symbolic' if opened
                else 'scriptura-pan-end-symbolic',
                valign=Gtk.Align.CENTER, margin_end=4)
            fold.add_css_class('flat')
            a11y.set_accessible_label(
                fold, _('Hide its sections') if opened else _('Show its sections'))
            fold.set_tooltip_text(
                _('Hide its sections') if opened else _('Show its sections'))
            fold.connect('clicked', lambda _b: self._toggle(path))
            row.update_state([Gtk.AccessibleState.EXPANDED], [int(opened)])
            line.append(fold)
        row.set_child(line)
        return row

    @staticmethod
    def _label(text: str) -> Gtk.Label:
        return Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=38,
                         wrap_mode=Pango.WrapMode.WORD_CHAR)

    def refresh_titles(self) -> None:
        """The sections' own titles have been read: show them."""
        if self._filter.get_text().strip():
            self._fill()
            return
        row = self._list.get_first_child()
        while row is not None:
            if hasattr(row, '_path'):
                row._title.set_label(
                    book_markup.known_title(self._module, row._path))
            row = row.get_next_sibling()

    # ── Opening and folding ──────────────────────────────────────────────

    def _find(self, path: str) -> Gtk.ListBoxRow | None:
        row = self._list.get_first_child()
        while row is not None and getattr(row, '_path', None) != path:
            row = row.get_next_sibling()
        return row

    def _toggle(self, path: str) -> None:
        self._open ^= {path}
        at = self._scroll.get_vadjustment().get_value()
        self._fill()
        row = self._find(path)
        if row is not None:
            row.grab_focus()
        # The list was made again: hold it where it was.

        def hold() -> bool:
            self._scroll.get_vadjustment().set_value(at)
            return False
        GLib.idle_add(hold)

    def _on_key(self, _keys: Any, keyval: int, _code: int,
                _state: Gdk.ModifierType) -> bool:
        """Right shows a part's sections; Left hides them, or goes to the
        part the section is in."""
        row = self._list.get_focus_child()
        path = getattr(row, '_path', None)
        if path is None or not self._folds or self._filter.get_text().strip():
            return False
        opens = path in self._parts
        if keyval == Gdk.KEY_Right and opens and path not in self._open:
            self._toggle(path)
        elif keyval == Gdk.KEY_Left and opens and path in self._open:
            self._toggle(path)
        elif keyval == Gdk.KEY_Left and self._part[path]:
            part = self._find(self._part[path])
            if part is not None:
                part.grab_focus()
        else:
            return False
        return True

    def _open_first(self, _entry: Gtk.SearchEntry) -> None:
        row = self._list.get_first_child()
        if self._filter.get_text().strip() and hasattr(row, '_path'):
            self._on_row(self._list, row)

    def _on_row(self, _list: Gtk.ListBox, row: Any) -> None:
        if hasattr(row, '_path'):
            self._close()
            self._opened(row._path)

    def _close(self) -> None:
        popover = self.get_ancestor(Gtk.Popover)
        if popover is not None:
            popover.popdown()

    def _scroll_to_here(self) -> bool:
        """The open entry in the middle, once the popover has its size."""
        if self.here_row is not None:
            found, rect = self.here_row.compute_bounds(self._list)
            adj = self._scroll.get_vadjustment()
            if found:
                page = adj.get_page_size()
                middle = rect.get_y() - (page - rect.get_height()) / 2
                adj.set_value(max(0.0, min(middle, adj.get_upper() - page)))
        return False
