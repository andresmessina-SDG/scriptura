"""hymnal_window.py — the Hymnal: find a hymn by name, then read it.

Two pages in one window. The first is a search field over the list of every
hymn, drawn thirty at a time ("Show 30 more" below), filtered as the reader
types by title or first line. The second is the hymn, set as a leaf of a
printed hymnal on the reader's own paper and in the reader's own serif: the
title centred, who wrote the words at the left and the tune at the right,
the opening of the melody on a staff, the stanzas in as many columns as the
window holds, and one quiet line at the foot with the verses it rests on
(links that open the Bible). M turns the stanzas to the whole melody, with
the first stanza under its notes, and back.

A hymn whose words are still under copyright carries its notice at the foot
of the page, as its terms require; every other hymn says it is public
domain and which book it is from.
"""

from __future__ import annotations

import functools
import math
import re

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Gdk', '4.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, Gdk, GLib, Gtk, Pango, PangoCairo
import cairo

import engraving
import hymnal
from a11y import set_accessible_label
from gtk_utils import clear_children
from i18n import C_, _, book_label, ngettext

#: Rows drawn at a time.
PAGE = 30

#: The stand's sizes, in points: never smaller than sings comfortably from
#: a stand, never larger than leaves the title the largest thing on the leaf
#: (a lone verse at 30 pt dwarfed it).
MIN_PT, MAX_PT = 14.0, 22.0

#: At most this many columns: more and a stanza's lines get too short to
#: find the next one by eye.
MAX_COLUMNS = 4

# The page's measures, in pixels, as data/style.css sets them.
_SIDE = 32          # .hymn-page padding left and right
_TOP = 4            # .hymn-page padding top
_WORDS_TOP = 22     # .hymn-words margin-top
_BOTTOM = 12        # breathing room under the last line

# And the words' measures, in pixels per point of type at 96 dpi, so that the
# page keeps its proportions at every size (one em of the words is 4/3).
# Large Text raises the dpi: _dots() turns these, and the plan's room, to
# the screen's pixels.
_GAP = 2.0          # between columns
_STANZA_GAP = 1.1   # between stanzas, at the least
_STANZA_GAP_MAX = 1.7
_TIE = 0.25         # columns this near in height are the same height
_HANG = 2.0         # a stanza's number and the space after it (1.5em)

# A staff space in pixels at 96 dpi: the opening's, and the whole melody's,
# as large as puts all of it in view, or at the least turned in pages.
_OPENING_SPACE = 7.0
_MIN_SPACE, _MAX_SPACE = 7.0, 14.0
_SYSTEM_GAP = 1.6   # between two staves, in staff spaces, at the least
_SYSTEM_GAP_MAX = 4.0
_HEAD_WIDE = 920    # the width of what stands under the title

#: The words' line pitch in ems, whatever the face (see _leading).
_PITCH = 1.42


def _dots() -> float:
    """The screen's pixels for one at 96 dpi: 1, or more with Large Text."""
    settings = Gtk.Settings.get_default()
    dpi = settings.get_property('gtk-xft-dpi') if settings is not None else -1
    return dpi / 1024 / 96 if dpi > 0 else 1.0


def _font(family: str, pixels: float) -> Pango.FontDescription:
    """A CSS font-family list as Pango has it, at `pixels` to the em."""
    font = Pango.FontDescription()
    # Pango takes the space after a comma for part of the next name
    font.set_family(','.join(f.strip(" '\"") for f in family.split(',')))
    font.set_absolute_size(pixels * Pango.SCALE)
    return font


def plan(heights: list[float], widths: list[float], width: float,
         height: float, again: float = 0.0) -> tuple[int, float, list[list[list[int]]]]:
    """How to set a hymn on the stand: (columns, size in points, pages), a
    page being its columns, a column its stanzas by index.

    `heights` and `widths` are each stanza's height and widest line, in
    pixels per point of type. Each column count is tried with its stanzas
    shared out so the tallest column is as short as can be (stanzas read
    down one column, then the next, and are never split); a column is as
    wide as its widest line, and the size is the largest at which the
    columns fit the width with every line unbroken and the tallest fits the
    height. The largest size wins; within a point of it, the fewest columns.
    That is one page.

    A hymn that fits no way at MIN_PT is set at MIN_PT in the most columns
    that keep its lines whole, and turned in pages of whole stanzas, with
    the refrain (`again` high) on every page after the first stanza there.
    """
    n = len(heights)
    options = []
    for cols in range(1, min(MAX_COLUMNS, n) + 1):
        parts = _partition([h + _STANZA_GAP for h in heights], cols)
        wide = sum(max(widths[i] for i in p) for p in parts) + (len(parts) - 1) * _GAP
        tall = max(sum(heights[i] for i in p) + (len(p) - 1) * _STANZA_GAP
                   for p in parts)
        size = min(width / max(1e-6, wide), height / max(1e-6, tall), MAX_PT)
        options.append((size, cols, parts))
    fits = [o for o in options if o[0] >= MIN_PT]
    if fits:
        top = max(o[0] for o in fits)
        size, cols, parts = min((o for o in fits if o[0] >= top - 1.0),
                                key=lambda o: o[1])
        return cols, size, [parts]
    # On pages every column is the width of the hymn's widest line, so that
    # no column moves from page to page.
    cols = 1
    if n:
        room = (width / MIN_PT + _GAP) / (max(widths) + _GAP)
        cols = max(1, min(MAX_COLUMNS, n, int(room)))
    return cols, MIN_PT, _pages(heights, cols, MIN_PT, height, again)


def _pages(heights: list[float], cols: int, size: float, height: float,
           again: float = 0.0) -> list[list[list[int]]]:
    """Whole stanzas, in order, down each column and then onto the next
    page, as many as fit the height at `size`. The refrain, `again` high,
    follows the first stanza of each page but the first page's (which has
    it). A stanza taller than the page has one to itself (and scrolls)."""
    pages: list[list[list[int]]] = [[[]]]
    used = 0.0
    for i, h in enumerate(heights):
        tall = h * size
        if pages[-1][-1]:
            tall += _STANZA_GAP * size
        if pages[-1][-1] and used + tall > height:
            if len(pages[-1]) < cols:
                pages[-1].append([])
            else:
                pages.append([[]])
            used, tall = 0.0, h * size
            if again and len(pages) > 1 and len(pages[-1]) == 1:
                tall += (again + _STANZA_GAP) * size
        pages[-1][-1].append(i)
        used += tall
    return pages


def _labels(widget: Gtk.Widget):
    """Every label inside `widget`."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            yield child
        else:
            yield from _labels(child)
        child = child.get_next_sibling()


def _partition(heights: list[float], cols: int) -> list[list[int]]:
    """Share stanzas, in order, among `cols` columns so the tallest is as
    short as it can be."""
    n = len(heights)
    cost = list(heights)
    pre: list[float] = [0.0]
    for c in cost:
        pre.append(pre[-1] + c)
    INF = float('inf')
    best: list[list[float]] = [[INF] * (n + 1) for _ in range(cols + 1)]
    cut = [[0] * (n + 1) for _ in range(cols + 1)]
    best[0][0] = 0
    for k in range(1, cols + 1):
        for j in range(1, n + 1):
            for i in range(k - 1, j):
                v = max(best[k - 1][i], pre[j] - pre[i])
                # On a tie the later cut: the first column the longer. A
                # pixel or so between stanzas of as many lines is a tie.
                if v <= best[k][j] + _TIE:
                    best[k][j], cut[k][j] = min(v, best[k][j]), i
    parts, j = [], n
    for k in range(cols, 0, -1):
        i = cut[k][j]
        parts.append(list(range(i, j)))
        j = i
    return [p for p in reversed(parts) if p]


#: Keys that turn to the next page and the one before: the keyboard's, and
#: what a page-turner pedal sends (most send Page Down / Page Up or the
#: arrows).
_NEXT_KEYS = frozenset({Gdk.KEY_space, Gdk.KEY_Page_Down, Gdk.KEY_Right,
                        Gdk.KEY_Down, Gdk.KEY_KP_Page_Down})
_PREV_KEYS = frozenset({Gdk.KEY_BackSpace, Gdk.KEY_Page_Up, Gdk.KEY_Left,
                        Gdk.KEY_Up, Gdk.KEY_KP_Page_Up})


class _Staff(Gtk.DrawingArea):
    """Systems of a melody, one under another, in the page's own ink."""

    def __init__(self, systems: list[engraving.System], space: float, family: str,
                 gap: float = _SYSTEM_GAP):
        super().__init__(halign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.IMG)
        self._systems, self._space, self._family, self._gap = systems, space, family, gap
        self.add_css_class('hymn-staff')
        wide = max((s.width for s in systems), default=0.0)
        self.set_content_width(math.ceil((wide + 1) * space))
        self.set_content_height(math.ceil(_tall(systems, gap) * space))
        self.set_draw_func(self._draw)
        set_accessible_label(self, _('Melody'))

    def _draw(self, _area, cr, _width, _height):
        color = self.get_color()
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        font = _font(self._family, engraving.WORD_EM * self._space)
        y = 0.0
        for s in self._systems:
            y -= s.top
            cr.save()
            cr.scale(self._space, self._space)
            cr.translate(0.5, y)

            def word(text: str, x: float, baseline: float) -> None:
                cr.save()
                cr.translate(x, baseline)
                cr.scale(1 / self._space, 1 / self._space)
                layout = _word_layout(cr, font, text)
                cr.move_to(0, -layout.get_baseline() / Pango.SCALE)
                PangoCairo.show_layout(cr, layout)
                cr.restore()
            s.draw(cr, word)
            cr.restore()
            y += s.bottom + self._gap


def _tall(systems: list[engraving.System], gap: float = _SYSTEM_GAP) -> float:
    """The height of systems one under another, in staff spaces."""
    return sum(s.bottom - s.top for s in systems) + gap * (len(systems) - 1)


def _word_layout(cr: cairo.Context, font: Pango.FontDescription, text: str) -> Pango.Layout:
    layout = PangoCairo.create_layout(cr)
    # as wide at every size, so that the notes' spacing holds
    layout.get_context().set_round_glyph_positions(False)
    layout.set_font_description(font)
    layout.set_text(text, -1)
    return layout


@functools.lru_cache(maxsize=4)
def _word_measure(family: str) -> engraving.Measure:
    """How wide a word is in this face, in staff spaces."""
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
    font = _font(family, 100)

    @functools.cache
    def measure(text: str) -> float:
        wide = _word_layout(cr, font, text).get_size()[0] / Pango.SCALE
        return float(wide / 100 * engraving.WORD_EM)
    return measure


class _Stand(Gtk.ScrolledWindow):
    """The hymn's scroller, which asks for a new fit when its size changes
    (after the layout pass: a fit changes what is inside it)."""

    def __init__(self, on_resize):
        super().__init__(vexpand=True)
        self._on_resize = on_resize
        self._size = (0, 0)

    def do_size_allocate(self, width, height, baseline):
        Gtk.ScrolledWindow.do_size_allocate(self, width, height, baseline)
        if (width, height) != self._size:
            self._size = (width, height)
            # ahead of the frames: an idle's own priority waits out the slide
            # that brings the page in, and the words would jump after it
            GLib.idle_add(self._resized, priority=GLib.PRIORITY_DEFAULT)

    def _resized(self):
        self._on_resize()
        return GLib.SOURCE_REMOVE


class HymnalWindow(Adw.Window):
    def __init__(self, on_navigate, appearance=None, **kwargs):
        super().__init__(**kwargs)
        #: (book, chapter, verse) → the reader goes there.
        self._on_navigate = on_navigate
        #: A callable returning the reading pane's paper, ink and serif
        #: (BiblePane.reading_appearance), so a hymn reads like Scripture.
        self._appearance = appearance
        self._results: list[dict] = []
        self._narrow = False
        self._shown = 0
        self._query = ''
        self._hymn: dict | None = None
        self._look: dict | None = None
        #: each stanza's height and its widest line, per point of type
        self._measured: tuple[list[float], list[float]] | None = None
        #: the stand's last choice (columns, size, pages) and the room it was for
        self._planned: tuple[int, float, list[list[list[int]]], float, float] | None = None
        self._room_h = 0.0
        self._pages: list[list[list[int]]] = []
        self._page = 0
        #: the hymn's melody, whether its page is shown, and how it is set
        self._melody: dict | None = None
        self._music = False
        self._systems: list[engraving.System] = []
        self._space = _MIN_SPACE
        self.set_title(_('Hymnal'))
        self.set_default_size(900, 760)
        # A hymn is sung from here, so it gets the screen: in a window of 900
        # a third of them needed a second page, in a whole screen few do.
        self.maximize()

        self._css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect('close-request', self._on_close_request)

        self._toasts = Adw.ToastOverlay()
        self._nav = Adw.NavigationView()
        self._toasts.set_child(self._nav)
        self.set_content(self._toasts)
        self._nav.add(self._build_list_page())
        self.set_size_request(360, 300)
        small = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 760px'))
        small.connect('apply', lambda _b: self._set_narrow(True))
        small.connect('unapply', lambda _b: self._set_narrow(False))
        self.add_breakpoint(small)

        # Capture phase: a page-turner pedal's key must turn the page even
        # when a header button has focus (an arrow would move the focus).
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

        self._apply_appearance()
        # The paper follows the desktop between light and dark, as the
        # reader's does.
        self._dark_handler = Adw.StyleManager.get_default().connect(
            'notify::dark', lambda *_a: self._apply_appearance())
        # and the words are fitted again when Large Text is turned on or off
        self._dpi_handler = Gtk.Settings.get_default().connect(
            'notify::gtk-xft-dpi', lambda *_a: self._apply_appearance())
        self._refilter()

    # ── The list ─────────────────────────────────────────────────────────

    def _build_list_page(self) -> Adw.NavigationPage:
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text(_('Search by title or first line'))
        self._search.set_hexpand(True)
        # The list answers each keystroke: there are only a few thousand
        # titles, so there is nothing to wait for.
        self._search.set_search_delay(0)
        set_accessible_label(self._search, _('Search hymns'))
        self._search.connect('search-changed', self._on_search_changed)
        self._search.connect('activate', self._on_search_activate)
        self._search.connect('stop-search', self._on_stop_search)
        down = Gtk.EventControllerKey()
        down.connect('key-pressed', self._on_search_key)
        self._search.add_controller(down)

        self._count = Gtk.Label(xalign=0)
        self._count.add_css_class('hymnal-count')

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        head.add_css_class('hymnal-head')
        head.append(self._search)
        head.append(self._count)

        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.set_activate_on_single_click(True)
        self._list.add_css_class('hymnal-list')
        self._list.connect('row-activated', self._on_row_activated)
        set_accessible_label(self._list, _('Hymns'))

        self._empty = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._empty.add_css_class('hymnal-empty')
        self._empty.set_visible(False)

        self._more = Gtk.Button()
        self._more.add_css_class('pill')
        self._more.set_halign(Gtk.Align.CENTER)
        self._more.connect('clicked', lambda _b: self._show_more())
        self._shown_label = Gtk.Label()
        self._shown_label.add_css_class('hymnal-count')
        self._more_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._more_box.add_css_class('hymnal-more-box')
        self._more_box.append(self._more)
        self._more_box.append(self._shown_label)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self._list)
        body.append(self._empty)
        body.append(self._more_box)
        clamp = Adw.Clamp(maximum_size=1080, tightening_threshold=900, child=body)
        self._scroller = Gtk.ScrolledWindow(vexpand=True, child=clamp)
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(Adw.Clamp(maximum_size=1080, tightening_threshold=900, child=head))
        page.append(self._scroller)
        view.set_content(page)
        # Typing anywhere on the list page goes to the search.
        self._search.set_key_capture_widget(view)
        return Adw.NavigationPage(title=_('Hymnal'), tag='list', child=view)

    def _on_search_changed(self, entry):
        self._query = entry.get_text()
        self._refilter()

    def _refilter(self):
        self._results = hymnal.search(self._query)
        self._shown = 0
        clear_children(self._list)
        self._show_more()
        n = len(self._results)
        if hymnal.fold(self._query):
            self._count.set_label(ngettext('{n} hymn found', '{n} hymns found', n)
                                  .format(n=n))
        else:
            self._count.set_label(ngettext('{n} hymn', '{n} hymns', n).format(n=n))
        self._empty.set_visible(n == 0)
        if n == 0:
            self._empty.set_label(_('No hymn has “{query}” in its title or first line.')
                                  .format(query=self._query.strip()))
        self._scroller.get_vadjustment().set_value(0)

    def _show_more(self):
        start = self._shown
        # Asked from the button: focus goes on to the first new row, and
        # must be noted now, before the button can hide itself.
        from_button = self._more.has_focus()
        self._shown = min(len(self._results), start + PAGE)
        for h in self._results[start:self._shown]:
            self._list.append(self._row(h))
        left = len(self._results) - self._shown
        self._more_box.set_visible(left > 0)
        if left > 0:
            n = min(PAGE, left)
            self._more.set_label(ngettext('Show {n} more', 'Show {n} more', n).format(n=n))
            self._shown_label.set_label(_('Showing {shown} of {total}').format(
                shown=self._shown, total=len(self._results)))
        if start and from_button:
            row = self._list.get_row_at_index(start)
            if row is not None:
                row.grab_focus()

    def _row(self, h: dict) -> Gtk.ListBoxRow:
        """One line: the title, then who wrote it and its tune (or book) in
        columns of their own. Where the first line is what matched, it is
        under the title, to show why the hymn is there."""
        title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        title.set_markup(_marked(h['title'], self._query))
        title.add_css_class('hymnal-row-title')
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        head.append(title)
        if self._query and hymnal.match_span(h['title'], self._query) is None \
                and hymnal.match_span(h.get('first', ''), self._query):
            first = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
            first.set_markup(_marked(h['first'], self._query))
            first.add_css_class('hymnal-row-first')
            head.append(first)
        who, where = _meta(h)
        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        row_box.append(head)
        for text, chars in ((who, 30), (where, 26)):
            cell = Gtk.Label(label=text, xalign=0, width_chars=chars, max_width_chars=chars,
                             ellipsize=Pango.EllipsizeMode.END, visible=not self._narrow)
            cell.add_css_class('hymnal-row-meta')
            cell.set_tooltip_text(text)
            row_box.append(cell)
        row = Gtk.ListBoxRow(child=row_box)
        row.add_css_class('hymnal-row')
        row.hymn_id = h['id']
        set_accessible_label(row, ', '.join(x for x in (h['title'], who, where) if x))
        return row

    def _set_narrow(self, narrow: bool) -> None:
        """In a narrow window a row is its title alone."""
        self._narrow = narrow
        for lab in _labels(self._list):
            if lab.has_css_class('hymnal-row-meta'):
                lab.set_visible(not narrow)

    def _on_row_activated(self, _list, row):
        h = hymnal.by_id(getattr(row, 'hymn_id', ''))
        if h is not None:
            self.open_hymn(h)

    def _on_search_activate(self, _entry):
        if self._results:
            self.open_hymn(self._results[0])

    def _on_stop_search(self, entry):
        if entry.get_text():
            entry.set_text('')
        else:
            self.close()

    def _on_search_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Down:
            row = self._list.get_row_at_index(0)
            if row is not None:
                row.grab_focus()
                return True
        return False

    # ── A hymn ───────────────────────────────────────────────────────────
    #
    # The page is a music stand, not a page to read down: a hymn is sung
    # from it with the hands busy, so the whole hymn should be in view at
    # once. Each time a hymn opens, and whenever the window changes size,
    # the words are measured and set in as many columns (one to four) and
    # at the largest size that shows every line unbroken with nothing to
    # scroll. Only a hymn too long for the window at the smallest size
    # turns in pages. The verses and the rights line stay in view at the foot.

    def open_hymn(self, h: dict) -> None:
        self._hymn = h
        self._apply_appearance()
        view = Adw.ToolbarView()
        # The whole window is the leaf: the bar is the same paper, and where
        # its title would be it has the running head a hymnal prints at the
        # top of a page (the title itself is on the leaf).
        view.add_css_class('hymn-sheet')
        bar = Adw.HeaderBar()
        running = Gtk.Label(label=_running_head(h), ellipsize=Pango.EllipsizeMode.END)
        running.add_css_class('hymn-kicker')
        bar.set_title_widget(running)
        # Pages, for a hymn too long for one screen: these buttons, or Space,
        # Page Down and the arrows, which a page-turner pedal sends.
        self._turns = Gtk.Box(spacing=6)
        self._where = Gtk.Label()
        self._where.add_css_class('hymn-where')
        self._prev = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._prev.add_css_class('flat')
        self._prev.set_tooltip_text(_('Previous page'))
        set_accessible_label(self._prev, _('Previous page'))
        self._prev.connect('clicked', lambda _b: self.turn(-1))
        self._next = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        self._next.add_css_class('flat')
        self._next.set_tooltip_text(_('Next page'))
        set_accessible_label(self._next, _('Next page'))
        self._next.connect('clicked', lambda _b: self.turn(1))
        for part in (self._prev, self._where, self._next):
            self._turns.append(part)
        self._turns.set_visible(False)
        bar.pack_end(self._turns)
        copy = Gtk.Button(icon_name='scriptura-edit-copy-symbolic')
        copy.set_tooltip_text(_('Copy the words'))
        set_accessible_label(copy, _('Copy the words'))
        copy.connect('clicked', lambda _b: self._copy(h))
        bar.pack_end(copy)
        self._melody = hymnal.melody(h)
        self._music = False
        self._music_button = Gtk.ToggleButton(icon_name='scriptura-audio-x-generic-symbolic')
        self._music_button.set_tooltip_text(_('Melody') + ' (M)')
        set_accessible_label(self._music_button, _('Melody'))
        self._music_button.set_visible(self._melody is not None)
        self._music_button.connect('toggled', lambda b: self._show_music(b.get_active()))
        bar.pack_end(self._music_button)
        view.add_top_bar(bar)

        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sheet.add_css_class('hymn-page')
        self._sheet_parts(sheet, h)
        self._stand = _Stand(self._fit)
        self._stand.set_child(sheet)
        # EXTERNAL: the columns' width is not a floor under the window's, so
        # the window can be made narrower and the words refitted to it.
        self._stand.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
        self._foot = self._foot_line(h)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self._stand)
        body.append(self._foot)
        view.set_content(body)
        page = Adw.NavigationPage(title=h['title'], tag='hymn', child=view)
        if self._nav.get_visible_page() is not None and \
                self._nav.get_visible_page().get_tag() == 'hymn':
            self._nav.replace([self._nav.find_page('list'), page])
        else:
            self._nav.push(page)

    def _sheet_parts(self, sheet: Gtk.Box, h: dict) -> None:
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        centre = Gtk.Justification.CENTER
        title = Gtk.Label(label=h['title'], wrap=True, justify=centre)
        title.add_css_class('hymn-title')
        head.append(title)
        subject = _subject(h)
        if subject:
            s = Gtk.Label(label=subject, wrap=True, justify=centre)
            s.add_css_class('hymn-subject')
            head.append(s)
        words, tune = _credits(h)
        credits = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=32,
                          homogeneous=True)
        credits.add_css_class('hymn-credits')
        if words:
            w = Gtk.Label(label='\n'.join(words), wrap=True, valign=Gtk.Align.START)
            set_accessible_label(w, _('Words: {who}').format(who=' '.join(words)))
            if tune:
                w.set_xalign(0)
            else:
                w.set_justify(centre)
            credits.append(w)
        if tune:
            t = Gtk.Label(label='\n'.join(tune), wrap=True, valign=Gtk.Align.START,
                          xalign=1, justify=Gtk.Justification.RIGHT)
            if h.get('tune'):
                t.set_attributes(_small_caps(0, len(h['tune'].encode())))
                set_accessible_label(t, _('Tune: {tune}').format(tune=', '.join(tune)))
            credits.append(t)
        # under the title, not out at the edges of a wide screen
        head.append(Adw.Clamp(maximum_size=_HEAD_WIDE, child=credits))
        # Under them the opening of the tune, set for the leaf's width when
        # that is known (_opening), or a printer's leaf where there is none.
        self._crown: Gtk.Widget | None = None
        if self._melody is None:
            self._crown = Gtk.Label(label='❦')
            self._crown.add_css_class('hymn-ornament')
            self._crown.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
            head.append(self._crown)
        self._crown_wide = 0.0
        sheet.append(head)
        self._head = head

        self._words = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                              halign=Gtk.Align.CENTER)
        self._words.add_css_class('hymn-words')
        sheet.append(self._words)
        self._blocks = _stanza_blocks(h)
        self._again = _refrain_block(h['refrain']) if h.get('refrain') else None
        self._measured = None
        self._planned = None
        self._pages = [[list(range(len(self._blocks)))]]
        self._page = 0
        self._lay_out(1, self._pages[0])

    def _foot_line(self, h: dict) -> Gtk.Widget:
        """The verses a hymn rests on and whose words they are, in one quiet
        line that stays in view. A copyright notice, which must be shown
        whole, has its own line."""
        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if h.get('notice')
                       else Gtk.Orientation.HORIZONTAL, spacing=4 if h.get('notice') else 32)
        foot.add_css_class('hymn-foot')
        refs = h.get('refs') or []
        if refs:
            links = []
            for i, ref in enumerate(refs):
                text = GLib.markup_escape_text(_ref_text(ref).replace(' ', '\u00a0'))
                tip = GLib.markup_escape_text(
                    _('Open {ref} in the reader').format(ref=_ref_text(ref)))
                links.append(f'<a href="{i}" title="{tip}">{text}</a>')
            verses = Gtk.Label(wrap=True, xalign=0, hexpand=True, valign=Gtk.Align.START,
                               natural_wrap_mode=Gtk.NaturalWrapMode.NONE)
            # held to the verse before it, so that no line begins with a dot
            verses.set_markup('\u00a0\u00a0·  '.join(links))
            verses.add_css_class('hymn-verses')
            verses.connect('activate-link', self._on_verse_link, refs)
            foot.append(verses)
        rights = Gtk.Label(label=_rights(h), wrap=True, valign=Gtk.Align.START,
                           natural_wrap_mode=Gtk.NaturalWrapMode.NONE)
        if refs and not h.get('notice'):
            rights.set_xalign(1)
            rights.set_justify(Gtk.Justification.RIGHT)
        else:
            rights.set_xalign(0)
        rights.add_css_class('hymn-rights')
        rights.set_selectable(True)
        rights.set_can_focus(False)
        foot.append(rights)
        return foot

    def _lay_out(self, columns: int, parts: list[list[int]]) -> None:
        """Set one page, its columns side by side in the middle of the leaf.
        A short last page keeps the others' columns, so none moves."""
        size = self._size_now()
        clear_children(self._words)
        if self._music:
            systems = [self._systems[i] for i in parts[0]]
            spare = self._room_h * _dots() / self._space - _tall(systems)
            gap = min(_SYSTEM_GAP_MAX, _SYSTEM_GAP + max(0.0, spare) / max(1, len(systems) - 1))
            staff = _Staff(systems, self._space, self._family(), gap)
            self._words.set_spacing(0)
            self._words.set_margin_end(0)
            self._words.append(staff)
            return
        gutter = round(_GAP * size * _dots())
        self._words.set_spacing(gutter)
        several = len(self._pages) > 1
        wide = 0
        if several and self._measured:
            wide = math.ceil(max(self._measured[1]) * size * _dots())
        total = (columns - 1) * gutter
        room = self._stand.get_width() - 2 * _SIDE \
            if getattr(self, '_stand', None) is not None else 0
        gap = round(_STANZA_GAP * size * _dots())
        if self._measured and not several:
            gap = self._open_up(parts, size)
        first = bool((self._hymn or {}).get('refrain_first'))
        for c in range(columns):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=gap)
            part = parts[c] if c < len(parts) else []
            for i in part:
                widget = self._blocks[i]
                if widget.get_parent() is not None:
                    widget.unparent()
                again = self._again if self._page and c == 0 and i == part[0] else None
                if again is not None and again.get_parent() is not None:
                    again.unparent()
                if again is not None and first:
                    col.append(again)
                col.append(widget)
                # Sung after every stanza, so it is on every page: a singer
                # must not have to turn back for it.
                if again is not None and not first:
                    col.append(again)
            if self._measured and part and not wide:
                colw = math.ceil(max(self._measured[1][i] for i in part) * size * _dots())
            else:
                colw = wide
            # no wider than the leaf: a line too long for it at MIN_PT wraps
            colw = min(colw, max(0, room))
            if colw:
                col.set_size_request(colw, -1)
            total += colw
            self._words.append(col)
        # The numbers hang in the margin: where there is room, balance them
        # so it is the words that are centred.
        self._words.set_margin_end(
            max(0, min(round(_HANG * size * _dots()), room - total)))

    def _open_up(self, parts: list[list[int]], size: float) -> int:
        """The space between stanzas when a whole hymn is on the leaf: what
        height the words leave over goes there, up to a limit."""
        heights = self._measured[0] if self._measured else []
        most = _STANZA_GAP_MAX * size
        for part in parts:
            if len(part) > 1:
                spare = self._room_h - sum(heights[i] for i in part) * size
                most = min(most, spare / (len(part) - 1))
        return int(max(_STANZA_GAP * size, most) * _dots())

    def turn(self, step: int) -> bool:
        """To the next page (1) or the one before (-1); False if there is
        none that way."""
        pages = getattr(self, '_pages', None) or []
        to = self._page + step
        if not 0 <= to < len(pages):
            return False
        self._show_page(to)
        return True

    def _show_page(self, index: int) -> None:
        self._page = index
        columns = self._planned[0] if self._planned else 1
        self._lay_out(columns, self._pages[index])
        many = len(self._pages) > 1
        self._turns.set_visible(many)
        self._prev.set_sensitive(index > 0)
        self._next.set_sensitive(index < len(self._pages) - 1)
        self._where.set_label(_('Page {n} of {total}').format(
            n=index + 1, total=len(self._pages)) if many else '')
        self._stand.get_vadjustment().set_value(0)

    def _fit(self) -> None:
        """Choose columns and size for the window as it now is."""
        h = self._hymn
        stand = getattr(self, '_stand', None)
        if h is None or stand is None or stand.get_root() is None:
            return
        width, height = stand.get_width(), stand.get_height()
        if width <= 0 or height <= 0:
            return
        if self._measured is None:
            self._measured = self._measure(self._size_now())
        dots = _dots()
        room_w = (width - 2 * _SIDE - MAX_COLUMNS) / dots   # less rounding up

        def room() -> float:
            head = self._head.measure(Gtk.Orientation.VERTICAL, width - 2 * _SIDE)[1]
            return float((height - _TOP - head - _WORDS_TOP - _BOTTOM) / dots)
        self._set_crown(width - 2 * _SIDE)
        room_h = room()
        if self._music:
            columns, pages = 1, self._plan_music(room_w, room_h)
            size = self._space
        else:
            columns, size, pages = self._plan_exactly(room_w, room_h)
            if self._crown is not None and (
                    len(pages) > 1 or max(self._measured[0], default=0) * size > room_h):
                # Not where it would make a hymn turn pages: the words come
                # first.
                self._crown.set_visible(False)
                self._measured = self._measure(self._size_now())
                room_h = room()
                columns, size, pages = self._plan_exactly(room_w, room_h)
        self._room_h = room_h
        if (columns, round(size, 1), pages, room_w, room_h) == self._planned:
            return
        # keep the stanza the singer is on in view across a new fit
        first = self._pages[self._page][0][0] if getattr(self, '_pages', None) \
            and self._pages[self._page] and self._pages[self._page][0] else 0
        self._planned = (columns, round(size, 1), pages, room_w, room_h)
        self._pages = pages
        if not self._music:
            self._size = size
            self._write_css()
        at = next((i for i, pg in enumerate(pages)
                   if any(first in col for col in pg)), 0)
        self._show_page(at)

    def _set_crown(self, width: float) -> None:
        """Put the opening of the melody under the credits, set for a leaf
        `width` pixels wide. Not on the melody's own page."""
        if self._melody is not None and width != self._crown_wide:
            self._crown_wide = width
            if self._crown is not None:
                self._head.remove(self._crown)
                self._crown = None
            space = _OPENING_SPACE * _dots()
            opening = engraving.opening(self._melody, min(width, _HEAD_WIDE * _dots()) / space - 1,
                                        _word_measure(self._family()))
            if opening is not None:
                self._crown = _Staff([opening], space, self._family())
                self._head.append(self._crown)
        if self._crown is not None:
            self._crown.set_visible(not self._music)

    def _plan_music(self, room_w: float, room_h: float) -> list[list[list[int]]]:
        """Set the whole melody as large as shows all of it, and its pages
        (of one column of systems, as plan() has stanzas)."""
        assert self._melody is not None
        measure = _word_measure(self._family())
        low, high = int(_MIN_SPACE * 2), int(_MAX_SPACE * 2)      # in half pixels
        best: tuple[float, list[engraving.System]] | None = None
        while low <= high:
            half = (low + high + 1) // 2
            space = half / 2
            found = engraving.systems(self._melody, room_w / space - 1, measure)
            if _tall(found) * space <= room_h and \
                    max(s.width for s in found) * space <= room_w:
                best, low = (space, found), half + 1
            else:
                high = half - 1
        if best is None:
            best = _MIN_SPACE, engraving.systems(self._melody, room_w / _MIN_SPACE - 1, measure)
        space, self._systems = best
        self._space = space * _dots()
        pages: list[list[list[int]]] = [[[]]]
        for i in range(len(self._systems)):
            page = pages[-1][0]
            if page and _tall([self._systems[j] for j in [*page, i]]) * space > room_h:
                pages.append([[]])
            pages[-1][0].append(i)
        return pages

    def _show_music(self, on: bool) -> None:
        """Turn the page to the whole melody, or back to the stanzas."""
        if self._melody is None or on == self._music:
            return
        self._music = on
        self._music_button.set_active(on)
        self._planned = None
        self._pages, self._page = [[[0]]], 0
        self._fit()

    def _family(self) -> str:
        return str((self._look or {}).get('family') or 'serif')

    def _plan_exactly(self, room_w: float, room_h: float
                      ) -> tuple[int, float, list[list[list[int]]]]:
        """plan(), at a size its lines were really measured at: glyphs are
        rounded to pixels, so a line's width does not scale evenly and one
        measured at another size could break. Each round keeps the wider of
        what it has seen, so the size only comes down."""
        assert self._measured is not None
        heights, widths = self._measured
        again = self._refrain_height(MIN_PT)
        for _round in range(6):
            columns, size, pages = plan(heights, widths, room_w, room_h, again)
            # a tenth of a point down, as the stylesheet writes it
            size = max(MIN_PT, int(size * 10 + 1e-6) / 10)
            tall, wide = self._measure(size)
            if all(a <= b + 1e-6 for a, b in zip(tall + wide, heights + widths)):
                break
            heights = [max(a, b) for a, b in zip(tall, heights)]
            widths = [max(a, b) for a, b in zip(wide, widths)]
        self._measured = heights, widths
        if max(widths, default=0) * MIN_PT > room_w:
            # The leaf is narrower than a line: the page has the lines it
            # wraps to as well, or a stanza would run off its foot.
            pages = _pages([h + more for h, more in zip(heights, self._wrapped(room_w))],
                           columns, size, room_h,
                           again and again + self._wrapped(room_w, [self._again])[0])
        return columns, size, pages

    def _measure(self, size: float) -> tuple[list[float], list[float]]:
        """Each stanza's height and its widest line, in pixels per point at
        96 dpi, as it is drawn at `size`.

        From the type, not the widgets: a stanza on a page not shown is
        outside the window, where it has none of its style, and one whose
        style has just changed keeps the old until the next frame."""
        heights, widths = [], []
        for widget, lines in self._lines(size):
            heights.append(self._height(widget, lines, size))
            widths.append(max((layout.get_pixel_size()[0] / _dots() / size * 1.005 + aside
                               for layout, aside in lines), default=0.0))
        return heights, widths

    def _height(self, widget: Gtk.Widget, lines: list, size: float) -> float:
        """A block's height per point, from its lines as _lines() has them."""
        tall = sum(layout.get_pixel_size()[1] for layout, _aside in lines)
        labels = list(_labels(widget))
        # in ems of the words, as style.css: a heading's size and leading,
        # and .hymn-refrain's margin-top
        more = 0.9 * sum(lab.has_css_class('hymn-pause') for lab in labels)
        if any(lab.has_css_class('hymn-refrain-line') for lab in labels):
            more += 0.6
        return float((tall / _dots() / size + more * 96 / 72) * 1.01)

    def _refrain_height(self, size: float) -> float:
        """The refrain's height per point where a page has it again; 0 if
        the hymn has none."""
        if self._again is None:
            return 0.0
        widget, lines = next(iter(self._lines(size, [self._again])))
        return self._height(widget, lines, size)

    def _lines(self, size: float, blocks: list[Gtk.Widget] | None = None):
        """Every stanza with its lines, each as (layout, aside): the line as
        it is drawn at `size`, and what stands to its left in pixels per
        point."""
        family = self._family()
        font = _font(family, size * 96 / 72 * _dots())
        italic = font.copy()
        italic.set_style(Pango.Style.ITALIC)
        leading = Pango.attr_line_height_new(self._leading(family))
        for widget in self._blocks if blocks is None else blocks:
            lines = []
            for lab in _labels(widget):
                refrain = lab.has_css_class('hymn-refrain-line')
                if not (refrain or lab.has_css_class('hymn-line')):
                    continue
                layout = self.create_pango_layout(lab.get_label())
                layout.set_font_description(italic if refrain else font)
                attrs = lab.get_attributes()
                attrs = attrs.copy() if attrs is not None else Pango.AttrList()
                attrs.insert(leading.copy())
                layout.set_attributes(attrs)
                indent = 1.2 if lab.has_css_class('hymn-indent') else \
                    2.4 if lab.has_css_class('hymn-indent2') else 0
                lines.append((layout, _HANG + indent * 96 / 72))
            yield widget, lines

    def _wrapped(self, room_w: float,
                 blocks: list[Gtk.Widget] | None = None) -> list[float]:
        """What each stanza's height gains, per point, from lines that wrap
        in `room_w` at MIN_PT."""
        out = []
        for _widget, lines in self._lines(MIN_PT, blocks):
            more = 0
            for layout, aside in lines:
                layout.set_width(int((room_w - aside * MIN_PT) * _dots() * Pango.SCALE))
                layout.set_wrap(Pango.WrapMode.WORD)
                more += layout.get_line_count() - 1
            out.append(more * _PITCH * 96 / 72 * 1.05)
        return out

    def _size_now(self) -> float:
        return float(getattr(self, '_size', None)
                     or (self._look or {}).get('font_size') or 15)

    def _on_verse_link(self, _label, uri, refs):
        self._on_ref(refs[int(uri)])
        return True

    def _on_ref(self, ref):
        self._on_navigate(ref['book'], ref['chapter'], max(1, ref['verse']))
        # The reader is behind this window; say where it went.
        self._toasts.add_toast(Adw.Toast(
            title=_('Opened {ref} in the reader').format(ref=_ref_text(ref)), timeout=3))

    def _copy(self, h: dict) -> None:
        self.get_clipboard().set(hymnal.plain_text(h))
        self._toasts.add_toast(Adw.Toast(title=_('Copied'), timeout=2))

    # ── Paper and keys ───────────────────────────────────────────────────

    def _apply_appearance(self) -> None:
        if self._appearance is None:
            return
        try:
            self._look = self._appearance()
        except Exception:      # the reader's pane is gone: keep the theme's
            return
        self._write_css()
        if getattr(self, '_stand', None) is not None:
            self._measured = None
            self._planned = None
            self._crown_wide = 0.0
            GLib.idle_add(self._refit)

    def _refit(self):
        self._fit()
        return GLib.SOURCE_REMOVE

    def _write_css(self) -> None:
        a = self._look
        if not a:
            return
        size = getattr(self, '_size', None) or a.get('font_size') or 15
        self._css.load_from_data((
            '.hymn-sheet {{ background-color: {surface}; color: {ink}; }}'
            '.hymn-kicker, .hymn-title, .hymn-subject, .hymn-credits, .hymn-words, '
            '.hymnal-row-title, .hymnal-row-first {{ font-family: {family}; }}'
            '.hymn-words {{ font-size: {size:.1f}pt; line-height: {leading:.3f}; }}'
            .format(surface=a['surface'], ink=a['ink'], family=a['family'],
                    size=size, leading=self._leading(a['family']))).encode())

    def _leading(self, family: str) -> float:
        """The CSS line-height that sets the words at _PITCH ems in this
        face. GTK multiplies the face's own line height, which runs from
        1.1em to 1.4em, so one number cannot serve every face."""
        font = _font(family, 100)
        natural = self.get_pango_context().get_metrics(font, None).get_height()
        return max(1.0, _PITCH * 100 * Pango.SCALE / natural) if natural else 1.0

    def _on_key(self, _ctl, keyval, _code, state):
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        shift = state & Gdk.ModifierType.SHIFT_MASK
        page = self._nav.get_visible_page()
        on_hymn = page is not None and page.get_tag() == 'hymn'
        if ctrl and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            if on_hymn:
                self._nav.pop()
            self._search.grab_focus()
            return True
        if not on_hymn:
            if keyval == Gdk.KEY_Escape and not self._in_search():
                self.close()
                return True
            return False                # the list and its search have the keys
        if keyval == Gdk.KEY_Escape:
            if self._music:
                self._show_music(False)
            else:
                self._nav.pop()
            return True
        if ctrl or state & Gdk.ModifierType.ALT_MASK:
            return False
        if keyval in (Gdk.KEY_m, Gdk.KEY_M):
            self._show_music(not self._music)
            return True
        if keyval in _NEXT_KEYS and not (keyval == Gdk.KEY_space and shift):
            self.turn(1)
            return True
        if keyval in _PREV_KEYS or (keyval == Gdk.KEY_space and shift):
            self.turn(-1)
            return True
        if keyval == Gdk.KEY_Home:
            if getattr(self, '_pages', None):
                self._show_page(0)
            return True
        return False

    def _in_search(self) -> bool:
        focus = self.get_focus()
        return focus is not None and (focus == self._search or focus.is_ancestor(self._search))

    def _on_close_request(self, _w):
        Adw.StyleManager.get_default().disconnect(self._dark_handler)
        Gtk.Settings.get_default().disconnect(self._dpi_handler)
        Gtk.StyleContext.remove_provider_for_display(
            Gdk.Display.get_default(), self._css)
        return False


# ── Pieces ──────────────────────────────────────────────────────────────────

def _marked(text: str, query: str) -> str:
    """`text` as Pango markup with the stretch that matches the search bold."""
    span = hymnal.match_span(text, query)
    if span is None:
        return str(GLib.markup_escape_text(text))
    a, b = span
    esc = GLib.markup_escape_text
    return f'{esc(text[:a])}<b>{esc(text[a:b])}</b>{esc(text[b:])}'


def _meta(h: dict) -> tuple[str, str]:
    """What tells one hymn from another in the list: who wrote it and who
    translated it, and its tune ("Ein Feste Burg (Isorhythmic)" is not the
    rhythmic "A Mighty Fortress" below it). Watts's and Olney's, which have
    no tune, name their book."""
    who = ', '.join(x for x in (h.get('author', ''), h.get('year', '')) if x)
    who = who[:1].upper() + who[1:]
    if h.get('translator'):
        who += '  ·  ' + _('tr. {name}').format(name=h['translator'])
    if h['book'] == 'openhymnal':
        where = h.get('tune') or _(hymnal.BOOK_NAMES['openhymnal'])
    elif h['book'] == 'watts' and h.get('label'):
        where = _('Watts, {where}').format(where=h['label'].split(' · ')[-1])
    else:
        where = _(hymnal.BOOK_NAMES.get(h['book'], ''))
    return who, where


def _credits(h: dict) -> tuple[list[str], list[str]]:
    """What a hymnal prints under the title, as lines: who wrote the words
    and who translated them, at the left; the tune and its metre, then who
    wrote the tune (or, for a book without tunes, where in it the hymn
    stands), at the right."""
    # The full credit when the book gives one ("… Translated by John Mason
    # Neale, 1862"); the list shows the name and year only.
    words = h.get('credit') or ', '.join(
        x for x in (h.get('author', ''), h.get('year', '')) if x)
    words = words[:1].upper() + words[1:]
    left = re.split(r'(?<=[.,;])\s+(?=(?:Translat|Paraphras|Adapted|Refrain)\w*\b)', words)
    if len(left) > 2:
        left = [words]                 # a verse by verse account: one paragraph
    left = [re.sub(r'\balt$', 'alt.', x.rstrip('.,; ')) for x in left if x]
    metre = hymnal.metre_text(h.get('metre', ''))
    where = h.get('label', '').split(' · ')
    if h['book'] == 'olney' and len(where) == 3:
        del where[1]                   # its section is the running head
    right = [_SEP.join(x for x in (h.get('tune', ''), *where, metre) if x)]
    if h.get('tune_by'):
        by = h['tune_by']
        right.append(by[:1].upper() + by[1:])
    return left, [x for x in right if x]


#: Between the parts of a credit, held to the part before it.
_SEP = '\u00a0\u00a0·  '


def _running_head(h: dict) -> str:
    """What stands at the top of the leaf: the hymn's topic, the section of
    Olney it is in, or its book."""
    topic = h.get('topic', '')
    where = h.get('label', '').split(' · ')
    if topic.isupper():
        small = {'And', 'Of', 'The'}
        words = [w if not i or w not in small else w.lower()
                 for i, w in enumerate(topic.title().replace("'S", '’s').split())]
        topic = ' '.join(words)
    if not topic and h['book'] == 'olney' and len(where) == 3:
        topic = where[1]
    return topic or _(hymnal.BOOK_NAMES.get(h['book'], ''))


def _rights(h: dict) -> str:
    if h.get('notice'):
        return str(h['notice'])
    return _('Public domain. From {source}.').format(
        source=h.get('source') or _(hymnal.BOOK_NAMES.get(h['book'], '')))


def _subject(h: dict) -> str:
    """The hymn's subject without the editor's note some of Watts's carry in
    brackets, or the metre a few begin with: a note of a thousand letters
    would take the stand from the words."""
    text = re.sub(r'\[[^\]]*(\]\.?|$)', '', h.get('subject') or '')
    text = re.sub(r'^[\d,]+\.\s*', '', text)
    return ' '.join(text.split())


def _ref_text(ref: dict) -> str:
    book, tail = hymnal.ref_parts(ref)
    return f'{book_label(book)} {tail}'


def _opening(line: str) -> Pango.AttrList | None:
    """A hymn's first word in small capitals, and the next one too when the
    first is a single letter ("O come", "A mighty")."""
    m = re.match(r'\W*(\w\s+)?\w[\w’\']*', line)
    if m is None:
        return None
    return _small_caps(0, len(line[:m.end()].encode()))


def _small_caps(start: int, end: int) -> Pango.AttrList:
    attrs = Pango.AttrList()
    for attr in (Pango.attr_variant_new(Pango.Variant.SMALL_CAPS),
                 Pango.attr_letter_spacing_new(int(0.5 * Pango.SCALE))):
        attr.start_index, attr.end_index = start, end
        attrs.insert(attr)
    return attrs


def _refrain_block(refrain: list[str]) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.add_css_class('hymn-refrain')
    label = Gtk.Label(label=_('Refrain').upper(), xalign=0)
    label.add_css_class('hymn-pause')
    box.append(label)
    for line in refrain:
        lab = Gtk.Label(label=line, xalign=0, wrap=True)
        lab.add_css_class('hymn-refrain-line')
        box.append(lab)
    return box


def _stanza_blocks(h: dict) -> list[Gtk.Widget]:
    """Each stanza as a widget: its number hung in the margin, its lines
    (set in as hymnal.indents has them), the refrain after the first (before
    it, where it is sung first), a "Pause" where Watts marks one. A single stanza has no number."""
    pauses = set(h.get('pauses', []))
    insets = hymnal.indents(h)
    out = []
    for i, stanza in enumerate(h['stanzas']):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('hymn-stanza')
        if i == 0 and h.get('refrain') and h.get('refrain_first'):
            before = _refrain_block(h['refrain'])
            before.add_css_class('hymn-refrain-before')
            box.append(before)
        if i in pauses and i:
            # Watts's mark for where a long psalm may stop
            p = Gtk.Label(label=C_('hymn', 'Pause').upper(), xalign=0)
            p.add_css_class('hymn-pause')
            box.append(p)
        # The number stands on the first line's baseline, so the two share a
        # row; the lines under it are set in by the number's width (style.css).
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.add_css_class('hymn-first')
        num = Gtk.Label(label=str(i + 1) if len(h['stanzas']) > 1 else '', xalign=1,
                        valign=Gtk.Align.BASELINE_FILL)
        num.add_css_class('hymn-num')
        row.append(num)
        box.append(row)
        for j, line in enumerate(stanza):
            indent = insets[i][j]
            lab = Gtk.Label(label=line.strip(), xalign=0, wrap=True)
            lab.add_css_class('hymn-line')
            if i == 0 and j == 0:
                lab.set_attributes(_opening(line.strip()))
            if indent:
                lab.add_css_class('hymn-indent' if indent == 1 else 'hymn-indent2')
            if j == 0:
                lab.set_valign(Gtk.Align.BASELINE_FILL)
                lab.set_hexpand(True)
                row.append(lab)
            else:
                box.append(lab)
        if i == 0 and h.get('refrain') and not h.get('refrain_first'):
            box.append(_refrain_block(h['refrain']))
        out.append(box)
    return out

