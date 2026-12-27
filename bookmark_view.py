"""The bookmarks list: the popover from the header's ribbon.

Each bookmark is its place, or the name the reader gave it, over a second
line: the verse's first words in the Bible being read, or the book a page is
in. The pencil turns to a small page to name a bookmark, to move it to the
place being read, or to remove it. The store is `bookmarks.py`; the window
opens, saves and removes, so its keys and this list do the same thing.
"""
from __future__ import annotations

import datetime
from typing import Any

import gi
gi.require_version('Adw', '1')
gi.require_version('Gdk', '4.0')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gdk, Gtk, Pango

import bookmarks
import content
import creeds
import harmony
import module_labels
import motion
import pane_content
import passage_export
import settings
import sword_bridge
import tasks
from a11y import set_accessible_label
from gtk_utils import clear_children, free_when_closed
from hymnal import fold
from i18n import C_, _, book_label, month_name
from page_markup import curl_quotes

_WIDTH = 340
#: How tall the rows may stand, and how many it takes to want a search box.
_TALLEST = 380
_MANY = 10
#: Enough of a verse to fill a line and to search in.
_WORDS = 160


def label(bm: bookmarks.Bookmark) -> str:
    """The place, in the reader's language: "Romans 8:28", or the page's
    title. The stored label is what it was called when it was saved."""
    if 'module' not in bm:
        verse = bm.get('verse')
        return (f"{book_label(bm['book'])} {bm['chapter']}"
                + (f':{verse}' if verse else ''))
    module, key = bm['module'], bm['key']
    if module == creeds.MODULE_KEY and key in creeds.TITLES:
        return _(creeds.TITLES[key])
    if module == harmony.MODULE_KEY:
        section = harmony.section(key)
        if section:
            return str(curl_quotes(section.get('heading', '')))
    if _is_day(key):
        month, day = map(int, key.split('-'))
        return C_('day of the year', '{month} {day}').format(
            month=month_name(month), day=day)
    return bm.get('label') or key


def _is_day(key: str) -> bool:
    try:
        datetime.datetime.strptime(f'2024-{key}', '%Y-%m-%d')
    except ValueError:
        return False
    return len(key) == 5


def _source(bm: bookmarks.Bookmark) -> str:
    """What a page is in: the book, and the part of it."""
    name = module_labels.display_name(bm['module'])
    parts = [p.replace('_', ' ') for p in bm['key'].split('/')[:-1] if p]
    return ' · '.join([name, *parts])


def _in_order(items: list[tuple[int, bookmarks.Bookmark]]
              ) -> list[tuple[int, bookmarks.Bookmark]]:
    """As the Bible has them; then the pages, by book and title."""
    from window import BOOKS

    def at(item: tuple[int, bookmarks.Bookmark]) -> tuple[Any, ...]:
        bm = item[1]
        if 'module' in bm:
            return 2, _source(bm), label(bm)
        book = bm['book']
        known = book in BOOKS
        return (0 if known else 1, BOOKS.index(book) if known else 0, book,
                bm['chapter'], bm.get('verse') or 0)
    return sorted(items, key=at)


def first_words(module: str, bm: bookmarks.Bookmark) -> str:
    """How the verse begins, or the chapter's first one. Off the main
    thread: it reads the chapter."""
    book, chapter = bm['book'], bm['chapter']
    verse = sword_bridge.map_target_verse(module, book, chapter,
                                          bm.get('verse') or 1)
    words = passage_export.verse_text(module, book, chapter, [verse])
    return ' '.join(words.split())[:_WORDS]


class BookmarkList(Gtk.Popover):
    """The list, for `win`, the window it opens in."""

    def __init__(self, win: Any) -> None:
        super().__init__()
        self._win = win
        self._here: list[bookmarks.Bookmark] = win.places_here()
        self._words: dict[tuple[Any, ...], str] = {}
        self._subs: list[tuple[bookmarks.Bookmark, Gtk.Label]] = []
        self._editing: int | None = None
        self._name: Gtk.Entry | None = None
        self._query = ''

        self._stack = Gtk.Stack(
            vhomogeneous=False, transition_duration=motion.DURATION_SHORT,
            transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        motion.follow_reduced_motion(self._stack)
        self._list_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._list_page.set_size_request(_WIDTH, -1)
        self._edit_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._stack.add_named(self._list_page, 'list')
        self._stack.add_named(self._edit_page, 'edit')
        self.set_child(self._stack)
        # Some of the widgets it hangs on (a menu button, the toast overlay)
        # lay out no popover, so it kept the list's height over the page for
        # one bookmark.
        self._stack.connect('notify::visible-child',
                            lambda *_a: self.present())
        seat = win.get_display().get_default_seat()
        if seat and seat.get_capabilities() & Gdk.SeatCapabilities.TOUCH:
            # No pointer rests on a row there to bring its buttons out.
            self.add_css_class('bookmark-touch')
        keys = Gtk.EventControllerKey.new()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        self.connect('closed', self._on_closed)
        self._fill()
        free_when_closed(self)

    def open_at(self, anchor: Gtk.Widget) -> None:
        self.set_parent(anchor)
        self.popup()
        # Not the order button, which comes first in the box.
        start = self._add_rows.get_first_child() or self._rows.get_row_at_index(0)
        if start is not None:
            start.grab_focus()

    # ── the list ─────────────────────────────────────────────────────────

    def _fill(self) -> None:
        clear_children(self._list_page)
        self._subs = []
        saved = list(enumerate(bookmarks.get_all()))
        self._list_page.append(self._heading(len(saved)))
        self._add_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for bm in self._here:
            self._add_rows.append(self._add_row(bm))
        self._list_page.append(self._add_rows)
        self._rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        if not saved:
            hint = Gtk.Label(
                label=_('Press Ctrl+D to bookmark the verse or page you are '
                        'on.'), xalign=0, wrap=True, max_width_chars=1)
            hint.add_css_class('dim-label')
            hint.set_margin_start(16)
            hint.set_margin_end(16)
            hint.set_margin_top(6)
            hint.set_margin_bottom(10)
            self._list_page.append(hint)
            return

        # A search under way keeps its box when a removal leaves ten.
        many = len(saved) > _MANY or bool(self._query)
        if many:
            find = Gtk.SearchEntry(placeholder_text=_('Find a bookmark'))
            set_accessible_label(find, _('Find a bookmark'))
            find.set_text(self._query)
            find.set_margin_start(16)
            find.set_margin_end(16)
            find.set_margin_top(4)
            find.set_margin_bottom(4)
            find.connect('search-changed', self._on_find)
            find.connect('stop-search', lambda _e: self.popdown())
            self._list_page.append(find)
        self._rows.add_css_class('navigation-sidebar')
        nothing = Gtk.Label(label=_('No matches'))
        nothing.add_css_class('dim-label')
        self._rows.set_placeholder(nothing)
        if settings.get('bookmark_order') == 'bible':
            saved = _in_order(saved)
        for index, bm in saved:
            self._rows.append(self._row(index, bm))
        self._rows.set_filter_func(self._matches)
        self._rows.connect('row-activated', self._on_row)
        tallest = max(150, min(_TALLEST, self._win.get_height() - 260))
        scroll = Gtk.ScrolledWindow(
            child=self._rows, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, max_content_height=tallest,
            # One height while the search narrows the rows.
            min_content_height=tallest if many else -1)
        self._list_page.append(scroll)
        self._read_words([bm for _i, bm in saved])

    def _heading(self, count: int) -> Gtk.Widget:
        box = Gtk.Box()
        # 16, and 6 and 2 below: the heading, the Add row's mark and the
        # places start at one x, which is where a menu's rows start theirs.
        box.set_margin_start(16)
        box.set_margin_end(6)
        box.set_margin_top(6)
        box.set_margin_bottom(4)
        title = Gtk.Label(label=_('Bookmarks'), xalign=0, hexpand=True)
        title.add_css_class('heading')
        box.append(title)
        if count > 1:
            text = (_('Bible order')
                    if settings.get('bookmark_order') == 'bible'
                    else _('Newest first'))
            order = Gtk.Button(label=text)
            order.add_css_class('flat')
            order.add_css_class('caption')
            order.set_tooltip_text(_('Change the order'))
            order.connect('clicked', self._on_order)
            box.append(order)
        return box

    def _add_row(self, bm: bookmarks.Bookmark) -> Gtk.Button:
        saved = bookmarks.find(bm) is not None
        inside = Adw.ButtonContent(
            icon_name=('scriptura-bookmark-filled-symbolic' if saved
                       else 'scriptura-bookmark-new-symbolic'),
            label=(_('Remove {ref}') if saved else _('Add {ref}')).format(
                ref=label(bm)),
            halign=Gtk.Align.START, can_shrink=True)
        btn = Gtk.Button(child=inside)
        btn.add_css_class('flat')
        btn.add_css_class('bookmark-add')
        btn.set_margin_start(6)
        btn.set_margin_end(6)
        btn.connect('clicked', self._on_add, bm)
        return btn

    def _row(self, index: int, bm: bookmarks.Bookmark) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.add_css_class('bookmark-row')
        row._index, row._bookmark = index, bm
        box = Gtk.Box(spacing=2)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                       spacing=1)
        text.set_margin_start(2)
        text.set_margin_top(5)
        text.set_margin_bottom(5)
        first = Gtk.Label(label=bm.get('name') or label(bm), xalign=0,
                          ellipsize=Pango.EllipsizeMode.END,
                          max_width_chars=1, hexpand=True)
        text.append(first)
        # There from the start, so the row does not grow when the words come.
        second = Gtk.Label(label=self._second(bm) or ' ', xalign=0,
                           ellipsize=Pango.EllipsizeMode.END,
                           max_width_chars=1, hexpand=True)
        second.add_css_class('caption')
        second.add_css_class('dim-label')
        self._subs.append((bm, second))
        text.append(second)
        box.append(text)
        said = bm.get('name') or label(bm)
        for icon, tip, name, handler in (
                ('scriptura-document-edit-symbolic', _('Name or move'),
                 _('Name or move {ref}'), self._on_edit),
                ('scriptura-user-trash-symbolic', _('Remove bookmark'),
                 _('Remove {ref}'), self._on_remove)):
            btn = Gtk.Button(icon_name=icon, valign=Gtk.Align.CENTER)
            btn.add_css_class('flat')
            btn.add_css_class('bookmark-del')
            btn.set_tooltip_text(tip)
            set_accessible_label(btn, name.format(ref=said))
            btn.connect('clicked', handler, index)
            box.append(btn)
        row.set_child(box)
        return row

    def _second(self, bm: bookmarks.Bookmark) -> str:
        """The line under a bookmark: where it is, if a name stands over it,
        then the words or the book."""
        parts = [label(bm)] if bm.get('name') else []
        parts.append(_source(bm) if 'module' in bm
                     else self._words.get(bookmarks.where(bm), ''))
        return ' · '.join(p for p in parts if p)

    def _read_words(self, saved: list[bookmarks.Bookmark]) -> None:
        want = [bm for bm in saved if 'module' not in bm
                and bookmarks.where(bm) not in self._words]
        if not want:
            return
        modules = {book: self._reading(book)
                   for book in {bm['book'] for bm in want}}

        def work(task: tasks.Task) -> dict[tuple[Any, ...], str]:
            found: dict[tuple[Any, ...], str] = {}
            for bm in want:
                if not task.is_current():
                    break
                found[bookmarks.where(bm)] = first_words(modules[bm['book']],
                                                         bm)
            return found
        tasks.submit(f'bookmark-words:{id(self)}', work, self._show_words,
                     on_error=lambda _e: None)

    def _reading(self, book: str) -> str:
        """The Bible the words come from: the one on screen that has the
        book, before any other."""
        pane = self._win._pane_in_view()
        if (content.is_text_bible(pane.module)
                and sword_bridge.module_has_book(pane.module, book)):
            return str(pane.module)
        return pane_content.reading_module(pane, book)

    def _show_words(self, found: dict[tuple[Any, ...], str]) -> None:
        self._words.update(found)
        for bm, second in self._subs:
            second.set_label(self._second(bm) or ' ')
        self._rows.invalidate_filter()

    # ── what the rows do ─────────────────────────────────────────────────

    def _on_find(self, entry: Gtk.SearchEntry) -> None:
        self._query = entry.get_text()
        self._rows.invalidate_filter()

    def _matches(self, row: Gtk.ListBoxRow) -> bool:
        bm = row._bookmark
        said = fold(' '.join((bm.get('name', ''), label(bm),
                              self._second(bm))))
        return all(word in said for word in fold(self._query).split())

    def _on_order(self, _btn: Gtk.Button) -> None:
        bible = settings.get('bookmark_order') == 'bible'
        settings.put('bookmark_order', 'newest' if bible else 'bible')
        self._fill()
        self._rows.get_row_at_index(0).grab_focus()

    def _on_add(self, _btn: Gtk.Button, bm: bookmarks.Bookmark) -> None:
        """Save the place and close; or, on one saved already, remove it."""
        at = bookmarks.find(bm)
        if at is None:
            self.popdown()
            self._win.save_bookmark(bm)
        else:
            self._remove(at)

    def _on_row(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        self.popdown()
        self._win.open_bookmark(row._bookmark)

    def _on_remove(self, _btn: Gtk.Button, index: int) -> None:
        self._remove(index)

    def _at(self, index: int | None) -> int:
        """Which row holds the bookmark at `index` in the store."""
        at = 0
        while (row := self._rows.get_row_at_index(at)) is not None:
            if row._index == index:
                return at
            at += 1
        return 0

    def _remove(self, index: int) -> None:
        """Take one out and keep the list open, with the keyboard on the row
        that moved up into its place."""
        at = self._at(index)
        self._win.remove_bookmark(index)
        self._fill()
        self._stack.set_visible_child_name('list')
        # The next one the search shows, else the one before.
        rows: list[Gtk.ListBoxRow] = []
        while (row := self._rows.get_row_at_index(len(rows))) is not None:
            rows.append(row)
        near = next((r for r in rows[at:] + rows[:at][::-1]
                     if self._matches(r)), None)
        near = near or self._add_rows.get_first_child()
        if near is not None:
            near.grab_focus()

    def _on_key(self, _keys: Gtk.EventControllerKey, key: int, _code: int,
                state: Gdk.ModifierType) -> bool:
        if self._editing is not None:
            if key == Gdk.KEY_Escape:       # back to the list, name as it was
                index, self._editing = self._editing, None
                self._show_list(index)
                return True
            return False
        if (key in (Gdk.KEY_b, Gdk.KEY_B)
                and state & Gdk.ModifierType.CONTROL_MASK):
            self.popdown()      # the key that opened it
            return True
        focus = self.get_root().get_focus() if self.get_root() else None
        if (key in (Gdk.KEY_d, Gdk.KEY_D)
                and state & Gdk.ModifierType.CONTROL_MASK):
            self.popdown()      # as the empty list says
            self._win._bookmark_here()
            return True
        if key in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete) and isinstance(
                focus, Gtk.ListBoxRow):
            self._remove(focus._index)
            return True
        return False

    # ── one bookmark ─────────────────────────────────────────────────────

    def _on_edit(self, _btn: Gtk.Button, index: int) -> None:
        bm = bookmarks.get_all()[index]
        self._editing = index
        page = self._edit_page
        clear_children(page)

        def button(icon: str, text: str, handler: Any,
                   css: str = 'bookmark-act') -> Gtk.Button:
            inside = Adw.ButtonContent(icon_name=icon, label=text,
                                       halign=Gtk.Align.START, can_shrink=True)
            btn = Gtk.Button(child=inside)
            btn.add_css_class('flat')
            btn.add_css_class(css)
            btn.set_margin_start(6)
            btn.set_margin_end(6)
            btn.connect('clicked', handler)
            page.append(btn)
            return btn

        back = button('scriptura-go-previous-symbolic', label(bm),
                      lambda _b: self._save_name(), 'bookmark-back')
        back.set_margin_top(6)
        set_accessible_label(back, _('Back to the bookmarks'))
        self._name = Gtk.Entry(text=bm.get('name', ''),
                               placeholder_text=_('Name'))
        set_accessible_label(self._name, _('Name'))
        self._name.set_margin_start(16)
        self._name.set_margin_end(16)
        self._name.set_margin_top(8)
        self._name.set_margin_bottom(8)
        self._name.connect('activate', lambda _e: self._save_name())
        page.append(self._name)
        # The place read now, if this is not it and nothing marks it yet.
        here = self._here[0] if self._here else None
        if here is not None and bookmarks.find(here) is None:
            button('scriptura-user-bookmarks-symbolic',
                   _('Move to {ref}').format(ref=label(here)),
                   lambda _b: self._move(index, here))
        remove = button('scriptura-user-trash-symbolic', _('Remove bookmark'),
                        lambda _b: self._remove_edited(index))
        remove.set_margin_bottom(6)
        self._stack.set_visible_child_name('edit')
        self._name.grab_focus()

    def _keep_name(self) -> None:
        index, self._editing = self._editing, None
        if index is not None and self._name is not None:
            bookmarks.rename(index, self._name.get_text())

    def _save_name(self) -> None:
        index = self._editing
        self._keep_name()
        self._show_list(index)

    def _move(self, index: int, here: bookmarks.Bookmark) -> None:
        self._keep_name()
        if bookmarks.move(index, here):
            self._win.bookmarks_changed()
        self._show_list(index)

    def _remove_edited(self, index: int) -> None:
        self._editing = None
        self._remove(index)

    def _show_list(self, index: int | None) -> None:
        """Back to the list, with the keyboard on the bookmark left."""
        self._fill()
        self._stack.set_visible_child_name('list')
        self._rows.get_row_at_index(self._at(index)).grab_focus()

    def _on_closed(self, _pop: Gtk.Popover) -> None:
        self._keep_name()       # a click outside keeps what was typed
        tasks.cancel(f'bookmark-words:{id(self)}')
