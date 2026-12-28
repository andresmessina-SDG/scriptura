"""catena_search.py — the search over every voice in Voices of the Church.

By words, by writer, or both; what is found stands in the order of the Bible.
The search runs off the main thread (catena_bridge.search takes a third of a
second over the whole pack), and the texts of a page of results are read as
that page is shown.
"""

import html
import re
from collections.abc import Callable

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib, Pango

import a11y
import catena_bridge
import menu_rows
import tasks
from a11y import set_accessible_label
from gtk_utils import clear_children
from i18n import _, ngettext, book_label
from page_markup import curl_quotes

#: Results shown at a time.
_PAGE = 60
#: How much of a quotation a result shows, before and after what was found.
_BEFORE, _AFTER = 60, 150


def snippet(text: str, words: list[str]) -> str:
    """Pango markup: the text around the first of `words` it holds, with each
    of them in bold."""
    text = curl_quotes(' '.join(html.unescape(text).split()))
    # Where they stand together, or by the longest, which says the most.
    pattern = re.compile('|'.join(
        catena_bridge.begins_word(w) for w in words), re.I) if words else None
    first = next((m for w in (' '.join(words), *sorted(
        words, key=len, reverse=True)) if (m := re.search(
            catena_bridge.begins_word(w), text, re.I))), None) if words else None
    start = max(0, first.start() - _BEFORE) if first else 0
    if start:
        start = text.find(' ', start) + 1
    end = min(len(text), max(start, first.end() if first else 0) + _AFTER)
    out, at = ['…' if start else ''], start
    for m in pattern.finditer(text, start, end) if pattern else ():
        out.append(f'{GLib.markup_escape_text(text[at:m.start()])}'
                   f'<b>{GLib.markup_escape_text(m[0])}</b>')
        at = m.end()
    out.append(GLib.markup_escape_text(text[at:end]))
    return ''.join(out) + ('…' if end < len(text) else '')


class VoiceSearch:
    """`on_open(book, (chapter, verse), id)` goes to a quotation; `on_close()`
    puts the search away."""

    def __init__(self, on_open: Callable, on_close: Callable):
        self._on_open, self._on_close = on_open, on_close
        self._author: str | None = None
        self._book: str | None = None
        self._ids: list[int] = []
        self._shown = 0
        self._words: list[str] = []
        self._rows: dict[Gtk.ListBoxRow, tuple] = {}
        self._pack = catena_bridge.generation()
        self._writers: list[tuple[str, str, int]] = []
        self._key = f'voices-search:{id(self)}'
        self._build()

    def _build(self):
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top.add_css_class('catena-search-head')
        self._entry = Gtk.SearchEntry(
            placeholder_text=_('Words, or a phrase in quotation marks'),
            search_delay=300)
        set_accessible_label(self._entry, _('Search the voices'))
        self._entry.connect('search-changed', lambda _e: self._run())
        self._entry.connect('activate', lambda _e: self._run())
        self._entry.connect('stop-search', lambda _e: self._on_close())
        top.append(self._entry)
        scope = Adw.WrapBox(child_spacing=6, line_spacing=2)
        self._author_btn = Gtk.MenuButton(always_show_arrow=True)
        self._author_btn.add_css_class('flat')
        self._author_btn.add_css_class('catena-filter')
        menu_rows.fill_on_open(self._author_btn, menu_rows.menu_popover(),
                               self._author_menu)
        scope.append(self._author_btn)
        # Set when the reader comes from a writer's card, and pressed to
        # widen the search to the whole Bible again.
        self._book_btn = Gtk.Button()
        self._book_btn.add_css_class('flat')
        self._book_btn.add_css_class('catena-filter')
        self._book_btn.connect('clicked', self._on_book_off)
        scope.append(self._book_btn)
        self._status = Gtk.Label(xalign=0, valign=Gtk.Align.CENTER)
        self._status.add_css_class('catena-search-status')
        scope.append(self._status)
        top.append(scope)
        self.widget.append(self._clamp(top))

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class('catena-results')
        set_accessible_label(self._list, _('Voices found'))
        self._list.connect('row-activated', self._on_row)
        self._scroll = Gtk.ScrolledWindow(
            vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._scroll.set_child(self._clamp(self._list))
        self.widget.append(self._scroll)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key)
        self.widget.add_controller(keys)
        self._sync_scope()

    @staticmethod
    def _clamp(child):
        clamp = Adw.Clamp(maximum_size=680, tightening_threshold=578)
        clamp.set_child(child)
        return clamp

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self._on_close()
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    # ── what to look for ─────────────────────────────────────────────────

    def open(self):
        """Shown, with whatever was last looked for."""
        self._entry.grab_focus()

    def refresh(self):
        """Look again where the pack is a new one: its ids are its own."""
        if self._pack != catena_bridge.generation():
            self._pack = catena_bridge.generation()
            self._run()

    def set_scope(self, author: str | None, book: str | None):
        """Every quotation of a writer on a book, before any word is typed."""
        self._author, self._book = author, book
        self._entry.set_text('')
        self._sync_scope()
        self._run()

    def _sync_scope(self):
        self._author_btn.set_label(
            self._name(self._author) if self._author else _('All writers'))
        self._book_btn.set_visible(self._book is not None)
        if self._book:
            self._book_btn.set_label(
                _('On {book}').format(book=book_label(self._book)) + '  ×')
            label = _('Search the whole Bible')
            self._book_btn.set_tooltip_text(label)
            set_accessible_label(self._book_btn, label)

    @staticmethod
    def _name(author):
        from catena_reader import _author_name
        return _author_name(author)

    def _on_book_off(self, _btn):
        self._book = None
        self._sync_scope()
        self._run()
        self._entry.grab_focus()

    def _author_menu(self) -> Gtk.Widget:
        """Every writer, and a field to find one by."""
        rows = sorted(((self._name(a), a, n)
                       for a, n in catena_bridge.writers()),
                      key=lambda r: r[0].casefold())
        box = menu_rows.menu_page()
        find = Gtk.SearchEntry(placeholder_text=_('Find a writer'))
        set_accessible_label(find, _('Find a writer'))
        box.append(find)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        buttons = []

        def add(author, label, match):
            row = menu_rows.menu_row(None, label,
                                     checked=author == self._author, radio=True)

            def pick(btn):
                btn.get_ancestor(Gtk.Popover).popdown()
                self._author = author
                self._sync_scope()
                self._run()
            row.connect('clicked', pick)
            page.append(row)
            buttons.append((row, match))

        add(None, _('All writers'), '')
        for name, author, n in rows:
            add(author, f'{name} · {n}', f'{name} {author}'.casefold())

        def narrow(_e):
            typed = find.get_text().strip().casefold()
            for row, match in buttons:
                row.set_visible(typed in match)

        def first(_e):
            for row, _match in buttons:
                if row.get_visible():
                    row.emit('clicked')
                    return
        find.connect('search-changed', narrow)
        find.connect('activate', first)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            width_request=300, min_content_height=320,
            max_content_height=320)
        scroll.set_child(page)
        box.append(scroll)
        return box

    # ── looking ──────────────────────────────────────────────────────────

    def _run(self):
        query = self._entry.get_text().strip()
        words = catena_bridge.words_of(query)
        if len(query) < 2:
            words = []
        author, book = self._author, self._book
        if not words and not author:
            tasks.cancel(self._key)
            self._show([], [])
            self._status.set_text('')
            return
        tasks.submit(self._key,
                     lambda _t: catena_bridge.search(
                         ' '.join(f'"{w}"' for w in words), author, book),
                     lambda ids: self._show(ids, words),
                     on_error=lambda _e: self._show([], words))

    def _show(self, ids, words):
        self._ids, self._words, self._shown = ids, words, 0
        self._rows.clear()
        clear_children(self._list)
        n = len(ids)
        a11y.status(self._status, ngettext(
            '{n} quotation', '{n} quotations', n).format(n=n) if n
            else _('No voices found'))
        self._add_page()
        self._scroll.get_vadjustment().set_value(0)

    def _add_page(self):
        from catena_reader import _date, _passage, _work
        page = self._ids[self._shown:self._shown + _PAGE]
        for book, e in catena_bridge.fetch(page):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            head = Gtk.Label(xalign=0, wrap=True)
            esc = GLib.markup_escape_text
            quiet = ' · '.join(b for b in (_date(e), _work(e)[0]) if b)
            head.set_markup(
                f'<b>{esc(book_label(book))} {_passage(e)}</b>  '
                f'{esc(self._name(e["author"]))}'
                f'<span alpha="74%"> · {esc(quiet)}</span>')
            box.append(head)
            body = Gtk.Label(xalign=0, wrap=True, lines=3,
                             ellipsize=Pango.EllipsizeMode.END)
            body.add_css_class('catena-result')
            body.set_markup(snippet(e['text'], self._words))
            box.append(body)
            row = Gtk.ListBoxRow(child=box)
            self._rows[row] = (book, catena_bridge.place_of(e['start']),
                               e['id'])
            self._list.append(row)
        self._shown += len(page)
        left = len(self._ids) - self._shown
        if left > 0:
            more = Gtk.ListBoxRow(child=Gtk.Label(
                label=_('Show more'), xalign=0))
            more.add_css_class('catena-results-more')
            self._list.append(more)

    def _on_row(self, _list, row):
        found = self._rows.get(row)
        if found:
            self._on_open(*found)
            return
        at = row.get_index()
        self._list.remove(row)
        self._add_page()
        self._list.get_row_at_index(at).grab_focus()
