"""hymnal_window.py — the Hymnal: find a hymn by name, then read it.

Two pages in one window, and one book: the reader's own paper, ink and serif,
and the drop cap's gold for what is counted by. The first is its index: a line
to search on, the alphabet, and every hymn by title, with its first line where
that differs, the first bars of its tune and who wrote it. The second is the
hymn, set as a leaf of a printed hymnal: the title, the first phrase of the
melody on a small staff, the stanzas in as many columns as the window holds,
and at the foot who wrote the words and the tune and the verses it rests on
(links that open the Bible). M turns the stanzas to the whole melody, with the
stanzas under its notes, and back.

A hymn whose words are still under copyright carries its notice at the foot
of the page, as its terms require; every other hymn says it is public
domain and which book it is from.
"""

from __future__ import annotations

import functools
import itertools
import math
import re

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Gdk', '4.0')
gi.require_version('Graphene', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango, PangoCairo
import cairo

import engraving
import hymnal
from a11y import set_accessible_label
from gtk_utils import clear_children
from i18n import C_, LANGUAGE_NAMES, _, current_language, ngettext

#: How wide the index stands.
INDEX_WIDE = 960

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

# A staff space in pixels at 96 dpi, whole ones so that the lines are sharp:
# the opening's, an index row's, and the whole melody's, whose words are no smaller than
# MIN_PT at the least of them.
_OPENING_SPACE = 7
_OPENING_WIDE = 620 # the opening's width, at the most
_INCIPIT_SPACE = 7  # an index row's, open to be read, and its length in them
_INCIPIT_LONG = 52
_WHO_CHARS = 19     # the author column's width, in letters
_MARK = 14          # the mark of a row with a tune, closed, in pixels
_MIN_SPACE, _MAX_SPACE = 9, 11
_MUSIC_WIDE = 1000  # the width of the staves, unless all of it needs more
_MAX_ROWS = 5       # stanzas under the notes: more and the eye loses its line
_VERSE_GAP = 18     # from the staves to the stanzas below them
_STAFF_INK = 0.6    # a staff's lines are fainter than its notes
_FOOT_WIDE = 820    # the foot's width, at the least
_FOOT_GAP = 48      # between its two sides
_FOOT_SPARE = 8     # a line as wide as its label can still break
_MUSIC_TITLE = 0.68 # the title's size over the melody, of its own
# What height a hymn leaves over: how much of it stands over the title and
# over the words (the rest stays below), and how many pixels at the most.
_OVER_TITLE, _OVER_WORDS = (0.3, 64), (0.16, 36)

#: The words' line pitch in ems, whatever the face (see _leading).
_PITCH = 1.42


def high_contrast() -> bool:
    return bool(Adw.StyleManager.get_default().get_high_contrast())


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

    A hymn that fits no way at MIN_PT is turned in pages of whole stanzas, as
    few as that size needs in the most columns that keep its lines whole, with
    the refrain (`again` high) on every page after the first. The stanzas are
    shared evenly among them, in the fewest columns within a point of the
    largest size they then can have.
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
    pages = _pages(heights, cols, MIN_PT, height, again)
    even = [x for c in range(1, cols + 1)
            if (x := _even(heights, widths, width, height, again, len(pages), c)) is not None]
    if even:
        top = max(size for _c, size, _p in even)
        return next(x for x in even if x[1] >= top - 1.0)
    return cols, MIN_PT, pages


def _even(heights: list[float], widths: list[float], width: float, height: float,
          again: float, count: int, cols: int) -> tuple[int, float, list[list[list[int]]]] | None:
    """The stanzas shared evenly among `count` pages of `cols` columns, at
    the largest size they fit; None if that is under MIN_PT."""
    bins = _partition([h + _STANZA_GAP for h in heights], min(len(heights), count * cols))
    pages = [bins[i:i + cols] for i in range(0, len(bins), cols)]
    if len(pages) != count:
        return None
    tall = max(_column(heights, col) + (again + _STANZA_GAP if again and p and not c else 0)
               for p, page in enumerate(pages) for c, col in enumerate(page))
    wide = max(widths) * cols + (cols - 1) * _GAP
    size = min(width / wide, height / tall, MAX_PT)
    return (cols, size, pages) if size >= MIN_PT else None


def _column(heights: list[float], col: list[int]) -> float:
    """How tall stanzas stand in a column, in pixels per point."""
    return sum(heights[i] for i in col) + (len(col) - 1) * _STANZA_GAP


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
    short as it can be, and then so that they are as even as they can be."""
    n = len(heights)
    pre: list[float] = [0.0]
    for c in heights:
        pre.append(pre[-1] + c)
    INF = float('inf')

    def share(cost, slack: float) -> tuple[float, list[list[int]]]:
        """Columns of the least cost; on a tie (within `slack`) the later
        cut: the first column the longer."""
        best: list[list[float]] = [[INF] * (n + 1) for _ in range(cols + 1)]
        cut = [[0] * (n + 1) for _ in range(cols + 1)]
        best[0][0] = 0.0
        for k in range(1, cols + 1):
            for j in range(1, n + 1):
                for i in range(k - 1, j):
                    v = cost(best[k - 1][i], pre[j] - pre[i])
                    if v < INF and v <= best[k][j] + slack:
                        best[k][j], cut[k][j] = min(v, best[k][j]), i
        parts, j = [], n
        for k in range(cols, 0, -1):
            i = cut[k][j]
            parts.append(list(range(i, j)))
            j = i
        return best[cols][n], [p for p in reversed(parts) if p]

    tallest, _parts = share(max, 0.0)
    # A pixel or so between stanzas of as many lines is a tie.
    room = tallest + _TIE
    return share(lambda done, h: done + h * h if h <= room else INF,
                 2 * _TIE * tallest)[1]


#: Keys that turn to the next page and the one before: the keyboard's, and
#: what a page-turner pedal sends (most send Page Down / Page Up or the
#: arrows).
_NEXT_KEYS = frozenset({Gdk.KEY_space, Gdk.KEY_Page_Down, Gdk.KEY_Right,
                        Gdk.KEY_Down, Gdk.KEY_KP_Page_Down})
_PREV_KEYS = frozenset({Gdk.KEY_BackSpace, Gdk.KEY_Page_Up, Gdk.KEY_Left,
                        Gdk.KEY_Up, Gdk.KEY_KP_Page_Up})


class _Staff(Gtk.DrawingArea):
    """Systems of a melody, one under another, in the page's own ink."""

    def __init__(self, systems: list[engraving.System], space: int, family: str,
                 room: float = 0.0, mark: Gdk.RGBA | None = None):
        super().__init__(halign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.IMG)
        self._systems, self._space, self._family = systems, space, family
        self._mark = mark           # the color of the stanzas' numbers
        self._at, tall = engraving.stack(systems, room)
        self.add_css_class('hymn-staff')
        wide = max((s.width for s in systems), default=0.0)
        self.set_content_width(math.ceil((wide + 1) * space))
        self.set_content_height(math.ceil(tall * space) + 1)
        self.set_draw_func(self._draw)
        set_accessible_label(self, _('Melody'))

    def _draw(self, _area, cr, _width, _height):
        color = self.get_color()
        space = self._space
        fonts = {kind: _font(self._family, engraving.WORD_EM * space * k)
                 for kind, k in (('word', 1.0), ('number', 0.75), ('label', 0.9))}
        fonts['label'].set_style(Pango.Style.ITALIC)
        # the staff's lines are a whole number of pixels, on whole pixels
        odd = max(1, round(0.12 * space)) % 2 / 2

        def word(text: str, x: float, baseline: float, kind: str) -> None:
            cr.save()
            cr.translate(x, baseline)
            cr.scale(1 / space, 1 / space)
            layout = _word_layout(cr, fonts[kind], text or _('Refrain'))
            # a stanza's number stands to the left of x
            left = -layout.get_size()[0] / Pango.SCALE if kind == 'number' else 0.0
            if kind == 'number' and self._mark is not None:
                cr.set_source_rgba(*self._mark)
            else:
                cr.set_source_rgba(color.red, color.green, color.blue,
                                   color.alpha * (1.0 if kind == 'word' else 0.65))
            cr.move_to(left, -layout.get_baseline() / Pango.SCALE)
            PangoCairo.show_layout(cr, layout)
            cr.restore()
        for s, y in zip(self._systems, self._at):
            cr.save()
            cr.translate(round(space / 2), round(y * space) + odd)
            cr.scale(space, space)
            cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
            s.draw(cr, word, space, _STAFF_INK)
            cr.restore()


class _Incipit(Gtk.Widget):
    """The first bars of a hymn's tune in an index row. Closed, a small note
    says the hymn has its tune; open, on the row the pointer or the keys are
    on, the bars stand there large enough to be read, the notes outside the
    staff drawn over its edges."""

    def __init__(self):
        super().__init__(valign=Gtk.Align.CENTER, halign=Gtk.Align.END,
                         accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.add_css_class('hymnal-incipit')
        self._hymn_id = ''
        #: whether the hymn has its tune, which the closed mark says; the
        #: bars themselves are engraved only when the row opens (4.7ms a
        #: tune, for 200 rows the list binds on every keystroke)
        self.has_tune = False
        self.open = False

    def set_hymn(self, h: dict) -> None:
        self._hymn_id = h['id']
        self.has_tune = hymnal.melody(h) is not None
        self.set_visible(self.has_tune)
        self.queue_resize()

    @property
    def _system(self) -> engraving.System | None:
        return _opening_bars(self._hymn_id) if self.has_tune else None

    def set_open(self, on: bool) -> None:
        if on != self.open:
            self.open = on
            self.add_css_class('open') if on else self.remove_css_class('open')
            self.queue_resize()

    def do_measure(self, orientation, _for_size):
        dots = _dots()
        mark = round(_MARK * math.sqrt(dots))
        if not self.open:
            return mark, mark, -1, -1
        space = _incipit_space(dots)
        if orientation == Gtk.Orientation.HORIZONTAL:
            # as many bars as the title leaves room for: none, the mark
            return mark, (_INCIPIT_LONG + 1) * space + 1, -1, -1
        pixels = 4 * space + 1
        return pixels, pixels, -1, -1

    def _bars_end(self) -> float:
        """Where the last whole bar that fits ends, in pixels; 0 if none."""
        system = self._system
        if system is None:
            return 0.0
        space = _incipit_space()
        room = self.get_width() - space // 2 - 1
        ends = [e.x + engraving._bar_width(e.text) for e in system.events if e.kind == 'bar'] \
            + [system.width]
        return max((x * space for x in ends if x * space <= room), default=0.0)

    def do_snapshot(self, snapshot):
        if not self.has_tune:
            return
        color = self.get_color()
        dots = _dots()
        end = self._bars_end() if self.open else 0.0
        if not end:
            # a quarter note, a sloped head and its stem, at the right
            size = round(_MARK * math.sqrt(dots))
            cr = snapshot.append_cairo(Graphene.Rect().init(0, 0, self.get_width(), self.get_height()))
            cr.translate(self.get_width() - size, (self.get_height() - size) // 2)
            cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
            cr.save()
            cr.translate(size * 0.4, size * 0.8)
            cr.rotate(-0.35)
            cr.scale(size * 0.24, size * 0.17)
            cr.arc(0, 0, 1, 0, 2 * math.pi)
            cr.restore()
            cr.fill()
            cr.set_line_width(max(1.0, size / 12))
            cr.move_to(size * 0.4 + size * 0.22, size * 0.76)
            cr.line_to(size * 0.4 + size * 0.22, size * 0.05)
            cr.stroke()
            return
        system = self._system
        if system is None:
            return
        space = _incipit_space(dots)
        over = 6 * space
        # whole bars, standing at the right, by the hand that wrote them
        left = self.get_width() - (end + space // 2 + 1)
        bounds = Graphene.Rect().init(left, -over, end + space // 2 + 1, self.get_height() + 2 * over)
        cr = snapshot.append_cairo(bounds)
        cr.rectangle(left, -over, end + space // 2 + 1, self.get_height() + 2 * over)
        cr.clip()
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.translate(left + space // 2, 0.5)
        cr.scale(space, space)
        system.draw(cr, lambda *_a: None, space, _STAFF_INK)


def _incipit_space(dots: float | None = None) -> int:
    """An index staff's space in whole pixels, so that its lines fall on
    pixels: larger with Large Text, but less than the words beside it, which
    a row is no taller for (9 at 1.5, 10 at 2)."""
    d = _dots() if dots is None else dots
    return max(_INCIPIT_SPACE, round(_INCIPIT_SPACE * math.sqrt(d)))


@functools.lru_cache(maxsize=512)
def _opening_bars(hymn_id: str) -> engraving.System | None:
    h = hymnal.by_id(hymn_id)
    melody = hymnal.melody(h) if h is not None else None
    return engraving.incipit(melody, _INCIPIT_LONG) if melody is not None else None


class _Entry(GObject.Object):
    """A hymn in the index's model."""

    def __init__(self, hymn: dict):
        super().__init__()
        self.hymn = hymn


class _Row(Gtk.Box):
    """A row of the index: the letter it begins hanging to the left, the
    title and the first line, the first bars of the tune, who wrote it."""

    def __init__(self):
        super().__init__()
        self.add_css_class('hymnal-row')
        self.at = -1        # its place in the list, while bound
        #: the title's line and the one under it, for either width
        self._wide = self._close = '', ''
        self.letter = Gtk.Label(xalign=0)
        self.letter.add_css_class('hymnal-letter')
        self.title = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class('hymnal-row-title')
        # in a narrow window who wrote it stands under the title
        self.under = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=False)
        self.under.add_css_class('hymnal-row-under')
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        names.append(self.title)
        names.append(self.under)
        self.incipit = _Incipit()
        self.who = Gtk.Label(xalign=1, width_chars=_WHO_CHARS, max_width_chars=_WHO_CHARS,
                             ellipsize=Pango.EllipsizeMode.END)
        self.who.add_css_class('hymnal-row-meta')
        for part in (self.letter, names, self.incipit, self.who):
            self.append(part)
        # the row the pointer or the keys are on opens its tune
        self._watched: Gtk.Widget | None = None
        self._watched_handler: int = 0
        self.connect('notify::parent', self._on_parent)

    def _on_parent(self, *_a) -> None:
        parent = self.get_parent()
        if parent is self._watched:
            return
        if self._watched is not None and self._watched_handler:
            self._watched.disconnect(self._watched_handler)
            self._watched_handler = 0
        self._watched = parent
        if parent is not None:
            self._watched_handler = parent.connect('state-flags-changed', self._on_state)

    def _on_state(self, row: Gtk.Widget, _old) -> None:
        on = bool(row.get_state_flags() & (Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.FOCUSED))
        if on == self.incipit.open:
            return
        self.title.set_size_request(-1, -1)
        if on:
            self._hold_title()
        self.incipit.set_open(on)

    def _hold_title(self) -> None:
        """The title keeps the room it has: the bars take what is left."""
        whole = self.title.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        # When rebound while already hovered/open, title's own width reflects
        # the previous hymn's hold; title + incipit together hold the row's
        # actual room, minus the note mark if this hymn has a tune.
        span = self.title.get_width() + self.incipit.get_width()
        if span:
            mark = round(_MARK * math.sqrt(_dots())) if self.incipit.get_visible() else 0
            avail = max(0, span - mark) if self.incipit.open else self.title.get_width()
            if avail:
                whole = min(whole, avail)
        self.title.set_size_request(whole, -1)

    def set_hymn(self, h: dict, letter: str, query: str, narrow: bool,
                 why: tuple[str, str] = ('', '')) -> None:
        self.letter.set_label(letter)
        meta = _meta(h)
        self.set_tooltip_text('\n'.join(x for x in (h['title'], h.get('first', ''), *meta) if x))
        who = _who(h, query)
        self.who.set_markup(who)
        # beside the title and, in a narrow window, under it
        self._wide = _index_line(h, query, meta, why), who
        self._close = self._wide
        if why[1]:
            title, _gap, said = self._wide[0].partition(_SAID)
            # that line is light already
            self._close = title, f"{who}<i>   {said.removesuffix('</span>')}"
        self.incipit.set_hymn(h)
        self.set_narrow(narrow)
        if self.incipit.open:
            # bound anew under the pointer (the list scrolled): this title's
            # room, not the last one's
            self.title.set_size_request(-1, -1)
            self._hold_title()

    def set_narrow(self, narrow: bool) -> None:
        """In a narrow window a row is its title and who wrote it, under it."""
        title, under = self._close if narrow else self._wide
        self.title.set_markup(title)
        self.under.set_markup(under)
        self.letter.set_valign(Gtk.Align.START if narrow else Gtk.Align.FILL)
        self.who.set_visible(not narrow)
        self.under.set_visible(narrow)
        self.incipit.set_visible(not narrow and self.incipit.has_tune)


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


class _Edge(Gtk.Button):
    """One side of a hymn that turns pages: the leaf's gilt edge, a line of
    gold for each page that lies that way, parted at the middle by the mark
    of a turn. The whole height of the side turns the page, so a hand
    reaching for it does not have to aim."""

    def __init__(self, step: int, gold, stand: Gtk.ScrolledWindow):
        super().__init__(width_request=_SIDE, focus_on_click=False,
                         halign=Gtk.Align.END if step > 0 else Gtk.Align.START)
        self.add_css_class('hymn-edge')
        self.add_css_class('next' if step > 0 else 'back')
        self.step = step
        self.leaves = 0
        self._gold = gold
        self._stand = stand
        # no tooltip: the side is too tall for one not to land on the music
        set_accessible_label(self, _('Next page') if step > 0 else _('Previous page'))
        self._area = Gtk.DrawingArea()
        self._area.set_draw_func(self._draw)
        self.set_child(self._area)
        self.connect('state-flags-changed', lambda *_a: self._area.queue_draw())
        # the wheel over an edge scrolls the page under it, as it would
        # without the edge (a stanza taller than the page scrolls)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect('scroll', self._on_wheel)
        self.add_controller(wheel)

    def _on_wheel(self, ctl, _dx: float, dy: float) -> bool:
        adj = self._stand.get_vadjustment()
        if adj.get_upper() - adj.get_page_size() <= 0:
            return False
        if ctl.get_unit() != Gdk.ScrollUnit.SURFACE:
            dy *= adj.get_page_size() ** (2 / 3)   # as GtkScrolledWindow does
        adj.set_value(adj.get_value() + dy)
        return True

    def set_leaves(self, n: int) -> None:
        self.leaves = n
        if not n:
            # hidden under the hand that turned to the last page, it must
            # not come back lit when the hand has gone
            self.unset_state_flags(Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.ACTIVE)
        self.set_visible(n > 0)
        self._area.queue_draw()

    def _draw(self, _area, cr, w: int, h: int) -> None:
        ink = self.get_color()
        gold = self._gold() or ink
        lit = bool(self.get_state_flags() & (Gtk.StateFlags.PRELIGHT
                                             | Gtk.StateFlags.FOCUS_VISIBLE))
        mid = h / 2
        # the edge stands beside the words, from the top of the leaf to its
        # foot, and parts for the mark
        top, bottom, part = 18.5, h - 18.5, 30
        out = w - 7.5 if self.step > 0 else 7.5
        cr.set_line_width(1)
        cr.set_source_rgba(gold.red, gold.green, gold.blue, 1 if lit else 0.75)
        for i in range(min(self.leaves, 5)):
            # each leaf a little shorter than the one over it, as an edge is
            x = out - 3 * i if self.step > 0 else out + 3 * i
            inset = 3 * i
            for a, b in ((top + inset, mid - part), (mid + part, bottom - inset)):
                if b > a:
                    cr.move_to(x, a)
                    cr.line_to(x, b)
        cr.stroke()
        # the mark: a tall, thin angle in the ink, pointing the way it turns
        cx, half, reach = w / 2 + (0.5 if self.step > 0 else -0.5), 16, 5.5
        if self.get_state_flags() & Gtk.StateFlags.ACTIVE:
            cx += 2 * self.step      # pressed: it gives the way it turns
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.9 if lit else 0.55)
        cr.set_line_width(1.5)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.move_to(cx - reach * self.step, mid - half)
        cr.line_to(cx + reach * self.step, mid)
        cr.line_to(cx - reach * self.step, mid + half)
        cr.stroke()


class _Stand(Gtk.ScrolledWindow):
    """The hymn's scroller, which asks for a new fit when its size changes
    (after the layout pass: a fit changes what is inside it)."""

    def __init__(self, on_resize):
        super().__init__(vexpand=True)
        self._on_resize = on_resize
        self._size = (0, 0)
        self._idle_id = 0

    def do_size_allocate(self, width, height, baseline):
        Gtk.ScrolledWindow.do_size_allocate(self, width, height, baseline)
        if (width, height) != self._size:
            self._size = (width, height)
            # ahead of the frames: an idle's own priority waits out the slide
            # that brings the page in, and the words would jump after it
            if not self._idle_id:
                self._idle_id = GLib.idle_add(self._resized, priority=GLib.PRIORITY_DEFAULT)

    def do_map(self):
        Gtk.ScrolledWindow.do_map(self)
        # A breakpoint transition unmaps and remaps without re-allocating
        # when the stand already received its new size before unmap.
        size = (self.get_width(), self.get_height())
        if size != self._size:
            self._size = size
            if not self._idle_id:
                self._idle_id = GLib.idle_add(self._resized, priority=GLib.PRIORITY_DEFAULT)

    def do_unmap(self):
        if self._idle_id:
            GLib.source_remove(self._idle_id)
            self._idle_id = 0
        self._size = (0, 0)
        Gtk.ScrolledWindow.do_unmap(self)

    def _resized(self):
        self._idle_id = 0
        self._on_resize()
        return GLib.SOURCE_REMOVE


class HymnalWindow(Adw.Window):
    def __init__(self, on_navigate, appearance=None, left: dict | None = None, **kwargs):
        super().__init__(**kwargs)
        #: Where the reader left the Hymnal, kept by the caller: the window
        #: opens there, and writes there as it closes.
        self._left: dict = left if left is not None else {}
        #: (book, chapter, verse) → the reader goes there.
        self._on_navigate = on_navigate
        #: A callable returning the reading pane's paper, ink and serif
        #: (BiblePane.reading_appearance), so a hymn reads like Scripture.
        self._appearance = appearance
        self._results: list[dict] = []
        self._narrow = False
        self._query = self._left.get('query', '')
        #: only the hymns with a melody
        self._tunes = bool(self._left.get('tunes'))
        #: the language of the hymns in the list
        self._lang: str = self._left.get('lang', current_language())
        if self._lang not in hymnal.languages():
            self._lang = 'en'
        #: why each hymn found was, where its row would not show it
        self._why: dict[str, tuple[str, str]] = {}
        self._rows: set[_Row] = set()
        self._hymn: dict | None = None
        self._look: dict | None = None
        self._size: float | None = None
        self._stand: _Stand | None = None
        self._refit_id = 0
        self._leading_cache: dict[tuple[str, float], float] = {}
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
        self._space: int = _MIN_SPACE
        #: the size of the stanzas that turn to pages of their own after it
        self._rest_size = MIN_PT
        self.set_title(_('Hymnal'))
        self.set_default_size(900, 760)
        # A hymn is sung from here, so it gets the screen: in a window of 900
        # a third of them needed a second page, in a whole screen few do.
        self.maximize()

        self._css = Gtk.CssProvider()
        self._css_attached = True
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect('close-request', self._on_close_request)
        self.connect('unrealize', lambda *_a: self._cleanup())

        self._toasts = Adw.ToastOverlay()
        self._nav = Adw.NavigationView()
        self._toasts.set_child(self._nav)
        self.set_content(self._toasts)
        self._nav.add(self._build_list_page())
        self.set_size_request(360, 300)
        small = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 760sp'))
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
        # and the gold gives way to the ink in high contrast
        self._contrast_handler = Adw.StyleManager.get_default().connect(
            'notify::high-contrast', lambda *_a: self._apply_appearance())
        # and the words are fitted again when Large Text is turned on or off
        self._dpi_handler = Gtk.Settings.get_default().connect(
            'notify::gtk-xft-dpi', lambda *_a: self._apply_appearance())
        self._refilter()
        self._return()

    # ── The list ─────────────────────────────────────────────────────────

    def _build_list_page(self) -> Adw.NavigationPage:
        view = Adw.ToolbarView()
        # the same paper, and the same running head, as a hymn's leaf
        view.add_css_class('hymn-sheet')
        bar = Adw.HeaderBar()
        self._list_kicker = Gtk.Label(label=_('Hymnal'))
        self._list_kicker.add_css_class('hymn-kicker')
        bar.set_title_widget(self._list_kicker)
        tongues = Gtk.Box(css_classes=['linked', 'hymn-switch'], valign=Gtk.Align.CENTER)
        self._language_buttons: dict[str, Gtk.ToggleButton] = {}
        for code in hymnal.languages():
            b = Gtk.ToggleButton(label=LANGUAGE_NAMES[code], active=code == self._lang,
                                 group=next(iter(self._language_buttons.values()), None))
            self._language_buttons[code] = b
            b.set_focus_on_click(False)
            b.connect('toggled', self._on_language, code)
            tongues.append(b)
        bar.pack_start(tongues)
        view.add_top_bar(bar)

        self._search = Gtk.SearchEntry(hexpand=True)
        self._search.set_placeholder_text(_('Title, words, author, season or passage'))
        self._search.set_text(self._query)
        self._search.add_css_class('hymnal-search')
        # A short delay lets rapid typing coalesce into one list pass while
        # still answering immediately on pause (zero delay rebuilt the view
        # synchronously on every keystroke).
        self._search.set_search_delay(80)
        set_accessible_label(self._search, _('Search hymns'))
        self._search.connect('search-changed', self._on_search_changed)
        self._search.connect('changed', self._on_typed)
        self._search.connect('activate', self._on_search_activate)
        self._search.connect('stop-search', self._on_stop_search)
        down = Gtk.EventControllerKey()
        down.connect('key-pressed', self._on_search_key)
        self._search.add_controller(down)
        self._count = Gtk.Label(xalign=1, ellipsize=Pango.EllipsizeMode.END)
        self._count.add_css_class('hymnal-count')
        every = Gtk.ToggleButton(label=_('All'), active=not self._tunes)
        tunes = Gtk.ToggleButton(label=_('With a tune'), group=every, active=self._tunes)
        tunes.connect('toggled', self._on_tunes)
        which = Gtk.Box(css_classes=['linked', 'hymn-switch'], valign=Gtk.Align.CENTER)
        for b in (every, tunes):
            b.set_focus_on_click(False)
            which.append(b)
        self._which = Gtk.Box(spacing=16)
        self._which.add_css_class('hymnal-which')
        self._tune_switch = which
        self._which.append(which)
        self._which.append(self._count)
        line = Gtk.Box(spacing=16)
        line.add_css_class('hymnal-search-line')
        line.append(self._search)
        line.append(self._which)
        self._search_line = line

        # where each letter's hymns begin in the list
        self._letter_at: dict[str, int] = {}
        self._letters = Gtk.Box(homogeneous=True)
        self._letters.add_css_class('hymnal-letters')
        self._letter_buttons: dict[str, Gtk.Button] = {}
        self._set_alphabet()

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        head.add_css_class('hymnal-head')
        head.append(line)
        head.append(self._letters)
        self._list_head = head

        self._model = Gio.ListStore(item_type=_Entry)
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._on_row_setup)
        factory.connect('bind', self._on_row_bind)
        factory.connect('teardown', self._on_row_teardown)
        self._list = Gtk.ListView(model=Gtk.NoSelection(model=self._model), factory=factory,
                                  single_click_activate=True)
        self._list.add_css_class('hymnal-list')
        self._list.connect('activate', lambda _l, i: self.open_hymn(self._results[i]))
        up = Gtk.EventControllerKey()
        up.connect('key-pressed', self._on_list_key)
        self._list.add_controller(up)
        set_accessible_label(self._list, _('Hymns'))

        self._empty = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER,
                                vexpand=True, valign=Gtk.Align.START)
        self._empty.add_css_class('hymnal-empty')

        self._scroller = Gtk.ScrolledWindow(vexpand=True, child=Adw.ClampScrollable(
            maximum_size=INDEX_WIDE, tightening_threshold=INDEX_WIDE, child=self._list))
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroller.get_vadjustment().connect('value-changed', lambda _a: self._mark_letter())

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(Adw.Clamp(maximum_size=INDEX_WIDE, tightening_threshold=INDEX_WIDE,
                              child=head))
        page.append(self._empty)
        page.append(self._scroller)
        view.set_content(page)
        # Typing anywhere on the list page goes to the search.
        self._search.set_key_capture_widget(view)
        return Adw.NavigationPage(title=_('Hymnal'), tag='list', child=view)

    def _on_search_changed(self, entry):
        # the field says it changed as the window opens, the text still
        # empty: the list it would bind again is the one just bound
        if entry.get_text() == self._query:
            return
        self._query = entry.get_text()
        self._refilter()

    def _on_typed(self, entry):
        # a key typed anywhere on the page writes in the search (its capture
        # widget) but leaves the focus where it was, and a space would then
        # press what has it
        if self.get_mapped() and entry.get_text() and not self._in_search():
            entry.grab_focus()
            entry.set_position(-1)

    def _on_tunes(self, button):
        self._tunes = button.get_active()
        self._refilter()

    def _set_alphabet(self) -> None:
        """The letters of the language of the hymns in the list."""
        clear_children(self._letters)
        self._letter_buttons.clear()
        for c in _ALPHABETS.get(self._lang, _LATIN):
            button = Gtk.Button(label=c)
            button.add_css_class('flat')
            set_accessible_label(button, _('Hymns under {letter}').format(letter=c))
            button.connect('clicked', lambda _b, c=c: self._go_to_letter(c))
            self._letters.append(button)
            self._letter_buttons[c] = button

    def _on_language(self, button, code):
        if button.get_active():
            self._lang = code
            self._set_alphabet()
            self._refilter()

    def _return(self) -> None:
        """Open where the reader left: the same hymn, or the same place in
        the list. The cursor is in the search, on what it says."""
        self._search.grab_focus()
        at = self._left.get('at', 0)
        if 0 < at < len(self._results):
            self._list.scroll_to(at, Gtk.ListScrollFlags.NONE, None)
        h = hymnal.by_id(self._left.get('hymn', ''))
        if h is not None:
            self.open_hymn(h)
            if self._stand is not None:
                self._stand.grab_focus()

    def _keep_place(self) -> None:
        page = self._nav.get_visible_page()
        on_hymn = page is not None and page.get_tag() == 'hymn'
        high = self._row_height()
        top = self._scroller.get_vadjustment().get_value()
        self._left.update(query=self._query, tunes=self._tunes, lang=self._lang,
                          at=round(top / high) if high else 0,
                          hymn=self._hymn['id'] if on_hymn and self._hymn else '')

    def _refilter(self):
        found = hymnal.find(self._query, self._passage(self._query))
        # what no hymn in this language has, one in another may
        found = [f for f in found if hymnal.language(f[0]) == self._lang] or found
        with_tunes = self._lang in _tuneful()
        self._tune_switch.set_visible(with_tunes)
        (self._which.remove_css_class if with_tunes else self._which.add_css_class)('plain')
        if self._tunes and with_tunes:
            found = [f for f in found if hymnal.melody(f[0]) is not None]
        self._results = [h for h, _kind, _said in found]
        self._why = {h['id']: (kind, said) for h, kind, said in found if said}
        if not self._searching():
            self._letter_at.clear()
            for i, h in enumerate(self._results):
                self._letter_at.setdefault(_initial(h), i)
            for c, button in self._letter_buttons.items():
                button.set_sensitive(c in self._letter_at)
        # entries made anew: the list keeps the row of one it has already as
        # it was bound, with the last search's marks and place
        self._model.splice(0, self._model.get_n_items(), [_Entry(h) for h in self._results])
        n = len(self._results)
        if self._searching():
            text = ngettext('{n} hymn found', '{n} hymns found', n)
        else:
            text = ngettext('{n} hymn', '{n} hymns', n)
        self._count.set_label(text.format(n=f'{n:,}'))
        self._show_letters()
        self._scroller.set_visible(n > 0)
        self._empty.set_visible(n == 0)
        if n == 0:
            self._empty.set_label(
                (_('No hymn with a tune has “{query}”.') if self._tunes and with_tunes
                 else _('No hymn has “{query}”.')).format(query=self._query.strip()))
        if n:
            self._list.scroll_to(0, Gtk.ListScrollFlags.NONE, None)
        self._scroller.get_vadjustment().set_value(0)
        self._mark_letter()

    @staticmethod
    def _passage(query: str) -> tuple[str, int, list[int]] | None:
        """The passage a search names ("Romans 8", "Psalm 23:1"), if it does."""
        if not re.search(r'\D\s*\d', query):
            return None
        import slide_items
        import window
        from overlays import match_book
        return slide_items.parse_reference(
            query, lambda said: match_book(said.lower().replace(' ', ''), window.BOOKS))

    def _searching(self) -> bool:
        return bool(hymnal.fold(self._query))

    def _show_letters(self) -> None:
        """The alphabet is for the whole list, where it is wide enough."""
        self._letters.set_visible(not self._searching() and not self._narrow)

    def _on_row_setup(self, _factory, item):
        row = _Row()
        self._rows.add(row)
        item.set_child(row)

    def _on_row_teardown(self, _factory, item):
        self._rows.discard(item.get_child())

    def _on_row_bind(self, _factory, item):
        h, i = item.get_item().hymn, item.get_position()
        letter = ''
        if not self._searching() and \
                (i == 0 or _initial(self._results[i - 1]) != _initial(h)):
            letter = _initial(h)
        item.get_child().at = i
        why = self._why.get(h['id'], ('', ''))
        item.get_child().set_hymn(h, letter, self._query, self._narrow, why)
        item.set_accessible_label(', '.join(x for x in (h['title'], why[1], *_meta(h)) if x))

    def _row_height(self) -> float:
        """The rows' height, which is one for all; 0 before there are any."""
        row = self._list.get_first_child()
        return float(row.get_height()) if row is not None else 0.0

    def _go_to_letter(self, c: str) -> None:
        at = self._letter_at[c]
        # the focus goes too, so that the arrows go on from there
        self._focus_row(at)
        self._scroller.get_vadjustment().set_value(at * self._row_height())

    def _focus_row(self, at: int) -> None:
        # FOCUS says which of the list's rows has the focus when the list has
        self._list.scroll_to(at, Gtk.ListScrollFlags.FOCUS, None)
        self._list.grab_focus()

    def _mark_letter(self) -> None:
        """Mark in the alphabet the letter the list is at."""
        high = self._row_height()
        if not self._results or self._searching():
            return
        adj = self._scroller.get_vadjustment()
        first = int((adj.get_value() + high / 2) / high) if high else 0
        now = _initial(self._results[min(first, len(self._results) - 1)])
        # the last letter's few hymns never come to the top
        if high and adj.get_value() and adj.get_value() + adj.get_page_size() >= adj.get_upper() - 1:
            now = max(self._letter_at)
        for c, button in self._letter_buttons.items():
            (button.add_css_class if c == now else button.remove_css_class)('now')

    def _set_narrow(self, narrow: bool) -> None:
        self._narrow = narrow
        self._show_letters()
        self._list_kicker.set_visible(not narrow)     # the languages take its room
        # the choice and the count go under the search, where there is no room beside it
        parent = self._which.get_parent()
        if parent is not None:
            parent.remove(self._which)
        (self._list_head if narrow else self._search_line).append(self._which)
        (self._which.add_css_class if narrow else self._which.remove_css_class)('under')
        for row in self._rows:
            row.set_narrow(narrow)

    def _on_search_activate(self, _entry):
        if self._results:
            self.open_hymn(self._results[0])

    def _on_stop_search(self, entry):
        if entry.get_text():
            entry.set_text('')
            entry.grab_focus()
        else:
            self.close()

    def _on_search_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Down:
            if self._results:
                self._focus_row(0)
                return True
        return False

    def _on_list_key(self, _ctl, keyval, _code, _state):
        """Up from the first row goes back to the search, as Down came."""
        if keyval not in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            return False
        focus = self.get_focus()
        # the list's own row widget holds the focus, and ours inside it
        row = focus if isinstance(focus, _Row) else \
            focus.get_first_child() if focus is not None else None
        if isinstance(row, _Row) and row.at == 0:
            self._search.grab_focus()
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
        self._stand = None
        self._size = None
        if self._refit_id:
            GLib.source_remove(self._refit_id)
            self._refit_id = 0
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
        self._running = running
        copy = Gtk.Button(icon_name='scriptura-edit-copy-symbolic')
        copy.set_tooltip_text(_('Copy the words'))
        set_accessible_label(copy, _('Copy the words'))
        copy.connect('clicked', lambda _b: self._copy(h))
        bar.pack_end(copy)
        show = Gtk.Button(icon_name='scriptura-order-add-symbolic')
        show.set_tooltip_text(_('Add to the order of service'))
        set_accessible_label(show, _('Add to the order of service'))
        show.connect('clicked', lambda _b: self._add_to_order(h))
        bar.pack_end(show)
        self._melody = hymnal.melody(h)
        self._music = False
        # the page shown, named: the words, or the melody with them under it
        self._words_button = Gtk.ToggleButton(label=_('Words'), active=True)
        self._music_button = Gtk.ToggleButton(label=_('Melody'), group=self._words_button)
        self._music_button.set_tooltip_text(_('Melody') + ' (M)')
        switch = Gtk.Box(css_classes=['linked', 'hymn-switch'],
                         visible=self._melody is not None)
        for b, on in ((self._words_button, False), (self._music_button, True)):
            b.set_focus_on_click(False)
            b.connect('toggled', self._on_switch, on)
            switch.append(b)
        self._switch = switch
        bar.pack_end(switch)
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
        # Pages, for a hymn too long for one screen: the leaf's edges, or
        # Space, Page Down and the arrows, which a page-turner pedal sends.
        leaf = Gtk.Overlay(child=body)
        self._edges = (_Edge(-1, self._gold, self._stand),
                       _Edge(1, self._gold, self._stand))
        for edge in self._edges:
            edge.set_visible(False)
            edge.connect('clicked', lambda e: self.turn(e.step))
            leaf.add_overlay(edge)
        view.set_content(leaf)
        page = Adw.NavigationPage(title=h['title'], tag='hymn', child=view)
        # the last one is still there while it slides away, and a second page
        # of its name would be refused
        last = self._nav.find_page('hymn')
        if last is not None:
            last.set_tag(None)
        if last is not None and self._nav.get_visible_page() is last:
            self._nav.replace([self._nav.find_page('list'), page])
        else:
            self._nav.push(page)

    def _sheet_parts(self, sheet: Gtk.Box, h: dict) -> None:
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        centre = Gtk.Justification.CENTER
        self._title = Gtk.Label(label=h['title'], wrap=True, justify=centre)
        self._title.add_css_class('hymn-title')
        head.append(self._title)
        subject = _subject(h)
        if subject:
            s = Gtk.Label(label=subject, wrap=True, justify=centre)
            s.add_css_class('hymn-subject')
            head.append(s)
        # Under it the first phrase of the tune (_set_crown).
        self._crown: Gtk.Widget | None = None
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
        """What a hymnal prints at the foot of a page, in view at all times:
        who wrote the words and the tune at the left; at the right the verses
        the hymn rests on, and whose words they are."""
        words, tune = _credits(h)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        if words:
            w = Gtk.Label(label=_in_one(words), wrap=True, xalign=0,
                          natural_wrap_mode=Gtk.NaturalWrapMode.NONE)
            if not _one_hand(h):
                set_accessible_label(w, _('Words: {who}').format(who=' '.join(words)))
            left.append(w)
        if tune:
            t = Gtk.Label(label='    '.join(tune), wrap=True, xalign=0,
                          natural_wrap_mode=Gtk.NaturalWrapMode.NONE)
            if h.get('tune') and tune[0].startswith(h['tune']):
                t.set_attributes(_small_caps(0, len(h['tune'].encode())))
                set_accessible_label(t, _('Tune: {tune}').format(tune=', '.join(tune)))
            left.append(t)
        self._foot_right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        # the verses' line, which ends with where a page ends on a hymn that
        # turns them ("1 / 2 →"): at the foot's right, under the last words,
        # and in a line the foot has, so that it takes no height of theirs
        line = Gtk.Box(spacing=_FOOT_GAP // 2)
        self._foot_line_box = line
        self._where = Gtk.Label(visible=False)
        self._where.add_css_class('hymn-where')
        refs = h.get('refs') or []
        if refs:
            links = []
            for i, ref in enumerate(refs):
                text = GLib.markup_escape_text(
                    hymnal.ref_text(ref).replace(' ', '\u00a0').replace('-', '-\u2060'))
                tip = GLib.markup_escape_text(
                    _('Open {ref} in the reader').format(ref=hymnal.ref_text(ref)))
                links.append(f'<a href="{i}" title="{tip}">{text}</a>')
            verses = Gtk.Label(wrap=True, natural_wrap_mode=Gtk.NaturalWrapMode.NONE)
            verses.set_markup('    '.join(links))
            verses.add_css_class('hymn-verses')
            verses.connect('activate-link', self._on_verse_link, refs)
            line.append(verses)
        # A copyright notice, which must be shown whole, has the width to
        # itself.
        line.append(self._where)
        self._foot_right.append(line)
        rights = Gtk.Label(label=_rights(h), wrap=True, selectable=True,
                           natural_wrap_mode=Gtk.NaturalWrapMode.NONE)
        rights.add_css_class('hymn-rights')
        rights.set_can_focus(False)
        sides = Gtk.Box(spacing=_FOOT_GAP)
        sides.append(left)
        sides.append(self._foot_right)
        self._foot_box = sides
        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        foot.add_css_class('hymn-foot')
        foot.append(sides)
        if h.get('notice'):
            rights.set_xalign(0)
            foot.append(rights)
        else:
            self._foot_right.append(rights)
        self._turn_foot(True)
        self._foot_clamp = Adw.Clamp(unit=Adw.LengthUnit.PX, child=foot)
        return self._foot_clamp

    def _turn_foot(self, across: bool) -> None:
        """Stand the foot's sides side by side, or one over the other."""
        self._foot_box.set_orientation(
            Gtk.Orientation.HORIZONTAL if across else Gtk.Orientation.VERTICAL)
        self._foot_box.set_spacing(_FOOT_GAP if across else 0)
        self._foot_line_box.set_halign(Gtk.Align.END if across else Gtk.Align.START)
        for lab in _labels(self._foot_right):
            lab.set_xalign(1 if across else 0)
            lab.set_justify(Gtk.Justification.RIGHT if across else Gtk.Justification.LEFT)

    def _lay_out(self, columns: int, parts: list[list[int]]) -> None:
        """Set one page, its columns side by side in the middle of the leaf.
        A short last page keeps the others' columns, so none moves."""
        size = self._size_now()
        clear_children(self._words)
        if self._music:
            self._words.set_spacing(0)
            self._words.set_margin_end(0)
            self._words.append(self._music_page(parts))
            return
        gutter = round(_GAP * size * (dots := _dots()))
        self._words.set_spacing(gutter)
        several = len(self._pages) > 1
        wide = 0
        if several and self._measured:
            wide = math.ceil(max(self._measured[1]) * size * dots)
        total = (columns - 1) * gutter
        room = self._stand.get_width() - 2 * _SIDE \
            if self._stand is not None else 0
        gap = round(_STANZA_GAP * size * dots)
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
                colw = math.ceil(max(self._measured[1][i] for i in part) * size * dots)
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
            max(0, min(round(_HANG * size * dots), room - total)))

    def _music_page(self, parts: list[list[int]]) -> Gtk.Widget:
        """A page of the melody: its systems (the first of `parts`), and the
        stanzas not under them in columns below."""
        assert self._stand is not None
        dots = _dots()
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.add_css_class('hymn-music')
        page.set_spacing(round(_VERSE_GAP * dots))
        heights, widths = self._measure(self._size_now())
        size = self._size_now() * dots
        columns = parts[1:]
        if self._again is not None and columns and not parts[0]:
            (high,), (across,) = self._measure(self._size_now(), [self._again])
            heights[columns[0][0]] += high + _STANZA_GAP
            widths[columns[0][0]] = max(widths[columns[0][0]], across)
        tall = max((_column(heights, c) for c in columns), default=0.0) * size
        gap = round(_STANZA_GAP * size)
        if parts[0]:
            room = self._room_h * dots - (tall + _VERSE_GAP * dots if columns else 0) - 1
            staff = _Staff([self._systems[i] for i in parts[0]], self._space,
                           self._family(), room / self._space, self._gold())
            page.append(staff)
            spare = room - staff.get_content_height()
        else:
            if self._again is None:
                gap = self._open_up(columns, self._size_now(), heights)
            spare = self._room_h * dots - max(
                sum(heights[i] for i in c) * size + (len(c) - 1) * gap for c in columns)
            if max(max(widths[i] for i in c) for c in columns) * size > \
                    self._stand.get_width() - 2 * _SIDE:
                spare = 0           # its lines are wrapped
        # what height a page leaves over stands in part over it, as on the leaf
        page.set_margin_top(int(max(0.0, min(spare * _OVER_TITLE[0], _OVER_TITLE[1] * dots))))
        if columns:
            verse = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, halign=Gtk.Align.CENTER,
                            spacing=round(_GAP * size))
            # the numbers hang to the left: where there is room it is the
            # words that are centred
            leaf = self._stand.get_width() - 2 * _SIDE
            wide = [min(leaf, math.ceil(max(widths[i] for i in c) * size)) for c in columns]
            spare = leaf - sum(wide) - (len(wide) - 1) * round(_GAP * size)
            verse.set_margin_end(max(0, min(round(_HANG * size), spare)))
            for part, across in zip(columns, wide):
                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=gap)
                col.set_size_request(across, -1)
                blocks = [self._blocks[i] for i in part]
                if self._again is not None and not parts[0] and part is columns[0]:
                    # sung after every stanza, so on every page
                    blocks.insert(0 if (self._hymn or {}).get('refrain_first') else 1, self._again)
                for block in blocks:
                    if block.get_parent() is not None:
                        block.unparent()
                    col.append(block)
                verse.append(col)
            page.append(verse)
        return page

    def _open_up(self, parts: list[list[int]], size: float,
                 heights: list[float] | None = None) -> int:
        """The space between stanzas when a whole hymn is on the leaf: what
        height the words leave over goes there, up to a limit."""
        if heights is None:
            heights = self._measured[0] if self._measured else []
        dots = _dots()
        if not heights:
            return int(_STANZA_GAP * size * dots)
        most = _STANZA_GAP_MAX * size
        for part in parts:
            if len(part) > 1:
                spare = self._room_h - sum(heights[i] for i in part) * size
                most = min(most, spare / (len(part) - 1))
        return int(max(_STANZA_GAP * size, most) * dots)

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
        assert self._stand is not None
        self._page = index
        columns = self._planned[0] if self._planned else 1
        if self._music:
            # stanzas with a page to themselves are as large as it lets them be
            size = self._verse_size(self._space) if self._pages[index][0] else self._rest_size
            if size != self._size_now():
                self._size = size
                self._write_css()
        self._lay_out(columns, self._pages[index])
        many = len(self._pages) > 1
        self._edges[0].set_leaves(index)
        self._edges[1].set_leaves(len(self._pages) - 1 - index)
        last = index == len(self._pages) - 1
        self._where.set_label(f'{index + 1} / {len(self._pages)}' + ('' if last else '  →')
                              if many else '')
        set_accessible_label(self._where, _('Page {n} of {total}').format(
            n=index + 1, total=len(self._pages)))
        # only where the foot has room for it in a line it has: else the
        # words would lose that height, and the arrows above still say
        self._where.set_visible(False)
        if many:
            wide = self._foot.get_width() or self._stand.get_width()
            tall = self._foot.measure(Gtk.Orientation.VERTICAL, wide)[1]
            self._where.set_visible(True)
            if self._foot.measure(Gtk.Orientation.VERTICAL, wide)[1] > tall:
                self._where.set_visible(False)
        self._stand.get_vadjustment().set_value(0)

    def _fit(self) -> None:
        """Choose columns and size for the window as it now is."""
        h = self._hymn
        stand = self._stand
        if h is None or stand is None or stand.get_root() is None:
            return
        width, height = stand.get_width(), stand.get_height()
        if width <= 0 or height <= 0:
            return
        dots = _dots()
        room_w = (width - 2 * _SIDE - MAX_COLUMNS) / dots   # less rounding up

        def room() -> float:
            head = self._head.measure(Gtk.Orientation.VERTICAL, width - 2 * _SIDE)[1] \
                - self._head.get_margin_top()
            return float((height - _TOP - head - _WORDS_TOP - _BOTTOM) / dots)
        leaf = float(width - 2 * _SIDE)
        # between the buttons of a narrow window it is a letter or two: none
        self._running.set_opacity(
            0 if self._narrow and self._running.get_layout().is_ellipsized() else 1)
        self._size_title()
        self._set_crown(min(leaf, _OPENING_WIDE * dots))
        room_h = room()
        if self._music:
            columns, pages = 1, self._plan_music(room_w, room_h)
            size = self._verse_size(self._space)
            self._set_foot(max(s.width for s in self._systems) * self._space, leaf)
        else:
            # Measure at one fixed size so a hymn is always set alike in the
            # same window, and reuse that measurement if the crown is hidden.
            max_measured = self._measure(MAX_PT)
            columns, size, pages = self._plan_exactly(room_w, room_h, initial=max_measured)
            # Not where the opening would make a hymn turn pages: the words
            # come first.
            if self._crown is not None and self._measured is not None and (
                    len(pages) > 1 or max(self._measured[0], default=0) * size > room_h):
                self._crown.set_visible(False)
                room_h = room()
                columns, size, pages = self._plan_exactly(room_w, room_h, initial=max_measured)
            self._set_foot(self._words_width(columns, size, pages), leaf, size)
        self._room_h = room_h
        if (columns, round(size, 1), pages, room_w, room_h) == self._planned:
            return
        # keep the stanza the singer is on in view across a new fit
        first = self._pages[self._page][0][0] if getattr(self, '_pages', None) \
            and self._pages[self._page] and self._pages[self._page][0] else 0
        self._planned = (columns, round(size, 1), pages, room_w, room_h)
        self._pages = pages
        self._size = size
        self._write_css()
        at = next((i for i, pg in enumerate(pages)
                   if any(first in col for col in pg)), 0)
        if self._music:
            at = min(self._page, len(pages) - 1)
        self._show_page(at)
        self._place(size, pages, room_w)

    def _place(self, size: float, pages: list[list[list[int]]], room_w: float) -> None:
        """What height the words leave over stands in part over them, and
        over the title: words at the top of an empty leaf look dropped. None
        where lines are wrapped, which are more than the measure has."""
        spare = 0.0
        if not self._music and self._measured and max(self._measured[1], default=0) * size <= room_w:
            heights = self._measured[0]
            tall = max((_column(heights, col) for page in pages for col in page), default=0.0) * size
            if len(pages) == 1:
                gap = self._open_up(pages[0], size) / _dots()
                tall = max((sum(heights[i] for i in col) * size + (len(col) - 1) * gap
                            for col in pages[0]), default=0.0)
            elif self._again is not None:
                tall += (self._refrain_height(size) + _STANZA_GAP) * size
            spare = max(0.0, self._room_h - tall)
        for part, (share, most) in ((self._head, _OVER_TITLE), (self._words, _OVER_WORDS)):
            part.set_margin_top(int(min(spare * share, most) * _dots()))

    def _size_title(self) -> None:
        """The title is smaller over the melody, which needs the height."""
        attrs = Pango.AttrList()
        if self._music:
            attrs.insert(Pango.attr_scale_new(_MUSIC_TITLE))
        self._title.set_attributes(attrs)

    def _words_width(self, columns: int, size: float, pages: list[list[list[int]]]) -> float:
        """How wide the words stand, in pixels, without the first column's
        numbers, as _lay_out() sets them."""
        assert self._measured is not None
        widths = self._measured[1]
        cols = [max(widths)] * columns if len(pages) > 1 else \
            [max(widths[i] for i in col) for col in pages[0] if col]
        return (sum(cols) + (len(cols) - 1) * _GAP - _HANG) * size * _dots()

    def _set_crown(self, width: float) -> None:
        """Put the opening of the melody under the credits, `width` pixels
        wide at the most. Not on the melody's own page."""
        if self._melody is not None and width != self._crown_wide:
            self._crown_wide = width
            if self._crown is not None:
                self._head.remove(self._crown)
                self._crown = None
            space = round(_OPENING_SPACE * _dots())
            opening = engraving.opening(self._melody, width / space - 1)
            if opening is not None:
                self._crown = _Staff([opening], space, self._family())
                self._head.append(self._crown)
        if self._crown is not None:
            self._crown.set_visible(not self._music)

    def _set_foot(self, width: float, leaf: float, size: float = 0.0) -> None:
        """Stand the foot at the edges of words `width` pixels wide, but no
        nearer than keeps its lines whole. `size` is the words' own."""
        # the words are centred without their numbers, where these have room
        hang = round(_HANG * size * _dots())
        aside = max(0, hang - max(0, int(leaf - width - hang)))
        foot = self._foot_clamp.get_child()
        # (a copyright notice, under them, may take two: as many whatever the
        # words do, for the foot's height is taken from theirs)
        if (self._hymn or {}).get('notice'):
            least = round(_MUSIC_WIDE * _dots())
            width = min(width, least)
        else:
            least = 0
        sides = sum(side.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                    for side in (self._foot_box.get_first_child(), self._foot_right))
        sides += _FOOT_GAP + _FOOT_SPARE
        across = sides <= leaf
        if not across:
            # over one another, unless side by side is fewer lines and these
            # are not a narrow window's
            tall = []
            for turned in (True, False):
                self._turn_foot(turned)
                tall.append(self._foot_box.measure(Gtk.Orientation.VERTICAL, int(leaf))[1])
            across = not self._narrow and tall[0] < tall[1]
        self._turn_foot(across)
        least = max(least, sides)
        # nor where that would break a line: the foot's height is the words'
        aside = min(aside, max(0, int(leaf - least)))
        foot.set_margin_start(aside)
        least += 2 * _SIDE + aside
        wide = round(max(width + 2 * _SIDE + aside, least, _FOOT_WIDE * _dots()))
        self._foot_clamp.set_maximum_size(wide)
        self._foot_clamp.set_tightening_threshold(wide)

    def _verse_size(self, space: int) -> float:
        """The points of type of the words under the notes."""
        return max(MIN_PT, int(engraving.WORD_EM * space / _dots() * 72 / 96 * 10 + 1e-6) / 10)

    def _plan_music(self, room_w: float, room_h: float) -> list[list[list[int]]]:
        """_plan_music_as(), with staves alike in how full they are where
        that turns no page more and takes nothing from their size."""
        assert self._melody is not None
        melody, measure = self._melody, _word_measure(self._family())

        # Share phrase tables between packed and even passes so even=True never
        # recomputes read(), phrases(), _split() or the O(n^2) fullness table.
        @functools.cache
        def prepared(space: int, rows: int | tuple[int, ...], width: float) -> engraving.Prepared:
            return engraving.prepare(melody, width / space - 1, measure, rows)

        packed = self._plan_music_as(room_w, room_h, False, prepared=prepared)
        kept = self._space, self._systems, self._rest_size
        # (only at the size the staves have: it is kept at no other)
        even = self._plan_music_as(room_w, room_h, True, self._space, prepared=prepared)
        if len(even) == len(packed) and self._space >= kept[0]:
            return even
        self._space, self._systems, self._rest_size = kept
        return packed

    def _plan_music_as(self, room_w: float, room_h: float, alike: bool,
                       space: int | None = None, prepared=None) -> list[list[list[int]]]:
        """Set the whole melody, and choose its pages: each its systems, then
        the columns of stanzas below them.

        As many stanzas as can be stand under the notes with the rest below,
        all in view; then the staves are as large as that leaves room for. A
        hymn too long for that turns its other stanzas in pages after the
        melody, and one whose melody alone is too long turns that."""
        assert self._melody is not None
        melody, measure, dots = self._melody, _word_measure(self._family()), _dots()
        wide, high = room_w * dots, room_h * dots
        low, top = round(_MIN_SPACE * dots), round(_MAX_SPACE * dots)
        if space is not None:
            low = top = space
        most = min(_MAX_ROWS, engraving.most_rows(melody))
        widths = [wide] if wide <= _MUSIC_WIDE * dots else [_MUSIC_WIDE * dots, wide]
        if prepared is None:
            @functools.cache
            def prepared(sp: int, rows: int | tuple[int, ...], w: float) -> engraving.Prepared:
                return engraving.prepare(melody, w / sp - 1, measure, rows)

        @functools.cache
        def laid(space: int, rows: int | tuple[int, ...], width: float) -> list[engraving.System]:
            return engraving.systems_from(prepared(space, rows, width),
                                          engraving.LEAD, even=alike)

        @functools.cache
        def systems(space: int, rows: int | tuple[int, ...], width: float,
                    lead: float) -> list[engraving.System]:
            # the breaks are the same at any leading: laid once
            found = laid(space, rows, width)
            return found if lead == engraving.LEAD else engraving.with_lead(found, lead)

        @functools.cache
        def measured(space: int) -> tuple[list[float], list[float]]:
            return self._measure(self._verse_size(space))

        def left(rows: int) -> list[int]:
            whole = engraving.shown(melody, rows)
            return [i for i in range(len(self._blocks)) if i + 1 not in whole]

        def columns(space: int, stanzas: list[int], room: float) -> list[list[int]] | None:
            """The stanzas in as few columns as fit, or None."""
            heights, wides = measured(space)
            size = self._verse_size(space) * dots
            for cols in range(1, min(MAX_COLUMNS, len(stanzas)) + 1):
                parts = [[stanzas[i] for i in p] for p in
                         _partition([heights[i] + _STANZA_GAP for i in stanzas], cols)]
                across = sum(max(wides[i] for i in p) for p in parts) + (len(parts) - 1) * _GAP
                down = max(sum(heights[i] for i in p) + (len(p) - 1) * _STANZA_GAP for p in parts)
                if across * size + MAX_COLUMNS <= wide and down * size <= room:
                    return parts
            return None

        def whole(space: int, rows: int, width: float, lead: float
                  ) -> tuple[list[engraving.System], list[list[int]]] | None:
            """All of it on one page, if it fits."""
            rest = left(rows)
            found = systems(space, rows, width, lead)
            tall = engraving.stack(found)[1] * space + 1
            if tall > high or max(s.width for s in found) * space > wide:
                return None
            parts = columns(space, rest, high - tall - _VERSE_GAP * dots) if rest else []
            return None if parts is None else (found, parts)

        # the stanzas' lines as far apart as they can be, then as they must
        leads = engraving.LEAD_MAX, engraving.LEAD
        under = engraving.sung(melody)
        if not any(t.startswith('#') for t in melody['notes'].split()):
            return self._plan_runs(under, most, high, wide, low, top, widths, leads,
                                   systems, whole, room_w, room_h)
        for rows in range(most, 0, -1):
            for width, lead in itertools.product(widths, leads):
                best = None
                for space in range(low, top + 1):
                    got = whole(space, rows, width, lead)
                    if got is None:
                        break
                    best = space, got
                if best is not None:
                    self._space, (self._systems, parts) = best
                    return [[list(range(len(self._systems))), *parts]]
        # the melody on its own page, and then the stanzas not under it
        for rows, space, width, lead in itertools.product(
                range(most, 0, -1), range(top, low - 1, -1), widths, leads):
            found = systems(space, rows, width, lead)
            if engraving.stack(found)[1] * space + 1 <= high \
                    and max(s.width for s in found) * space <= wide:
                break
        else:
            space, rows, found = low, 1, systems(low, 1, widths[-1], engraving.LEAD)
        self._space, self._systems = space, found
        pages: list[list[list[int]]] = [[[]]]
        for i in range(len(self._systems)):
            page = pages[-1][0]
            if page and engraving.stack([self._systems[j] for j in [*page, i]])[1] * space + 1 > high:
                pages.append([[]])
            pages[-1][0].append(i)
        rest = left(rows)
        if rest:
            _cols, self._rest_size, more = self._plan_exactly(room_w, room_h, rest)
            pages += [[[], *page] for page in more]
        return pages

    def _plan_runs(self, under, most, high, wide, low, top, widths, leads,
                   systems, whole, room_w, room_h) -> list[list[list[int]]]:
        """Every stanza the score or the build sets is sung from the notes:
        all under one staff with the rest below where that fits; else the
        melody again for each few, as many to a staff as a page holds
        whole, so that no stanza turns a page in the middle."""
        n = len(under)
        if n <= most:
            for width, lead in itertools.product(widths, leads):
                best = None
                for space in range(low, top + 1):
                    got = whole(space, n, width, lead)
                    if got is None:
                        break
                    best = space, got
                if best is not None:
                    self._space, (self._systems, parts) = best
                    return [[list(range(len(self._systems))), *parts]]
        found: list[list[engraving.System]] = []
        space = low
        for rows in range(min(most, n), 0, -1):
            groups = [tuple(under[i] for i in part) for part in _groups(n, rows)]
            best_fit: tuple[bool, int, int, list[list[engraving.System]]] | None = None
            for sp in range(top, low - 1, -1):
                if best_fit is not None and not best_fit[0]:
                    # Already fit all groups on one page at a larger space.
                    break
                for width in widths:
                    # Try LEAD_MAX first; widths are identical across leads, so
                    # an over-wide staff skips LEAD too.
                    got_max = [systems(sp, g, width, leads[0]) for g in groups]
                    if max(s.width for f in got_max for s in f) * sp > wide:
                        continue
                    for lead, got in ((leads[0], got_max),
                                      *((l, [systems(sp, g, width, l) for g in groups])
                                        for l in leads[1:])):
                        every = engraving.stack([s for f in got for s in f])[1] * sp + 1
                        if every <= high:
                            cand = (False, -sp, sp, got)
                            if best_fit is None or cand[:2] < best_fit[:2]:
                                best_fit = cand
                            break
                        if best_fit is not None and best_fit[1] <= -sp:
                            # Already have a paged fit at this or larger space;
                            # only a single-page fit can beat it.
                            continue
                        tall = max(engraving.stack(f)[1] for f in got) * sp + 1
                        if tall <= high:
                            best_fit = (True, -sp, sp, got)
                    if best_fit is not None and not best_fit[0]:
                        break
            if best_fit is not None:
                _apart, _neg, space, found = best_fit
                break
        else:
            # a melody too long for a page even with one stanza: its few
            # under the most notes, turned where a page is full
            space = low
            groups = [tuple(under[i] for i in part) for part in _groups(n, min(most, n))]
            found = [systems(low, g, widths[-1], engraving.LEAD) for g in groups]
        self._space = space
        self._systems = [s for f in found for s in f]
        pages: list[list[list[int]]] = [[[]]]

        def height(idx: list[int]) -> float:
            return engraving.stack([self._systems[j] for j in idx])[1] * space + 1
        at = 0
        for f in found:
            mine = list(range(at, at + len(f)))
            at += len(f)
            # a few begin a page unless the whole of them fit after the last
            if pages[-1][0] and height([*pages[-1][0], *mine]) > high:
                pages.append([[]])
            for i in mine:
                if pages[-1][0] and height([*pages[-1][0], i]) > high:
                    pages.append([[]])
                pages[-1][0].append(i)
        rest = [i for i in range(len(self._blocks)) if i + 1 not in under]
        if rest:
            _cols, self._rest_size, more = self._plan_exactly(room_w, room_h, rest)
            pages += [[[], *page] for page in more]
        return pages

    def _on_switch(self, button: Gtk.ToggleButton, on: bool) -> None:
        # grouped: the one turned on says which page
        if button.get_active():
            self._show_music(on)

    def _show_music(self, on: bool) -> None:
        """Turn the page to the whole melody, or back to the stanzas."""
        if self._melody is None or on == self._music:
            return
        self._music = on
        (self._music_button if on else self._words_button).set_active(True)
        self._planned = None
        self._pages, self._page = [[[0]]], 0
        # its button may have the focus the page began with: no ring on it
        if self.get_focus() in (self._music_button, self._words_button):
            self.set_focus(None)
        self._fit()

    def _family(self) -> str:
        return str((self._look or {}).get('family') or 'serif')

    def _plan_exactly(self, room_w: float, room_h: float, only: list[int] | None = None,
                      initial: tuple[list[float], list[float]] | None = None
                      ) -> tuple[int, float, list[list[list[int]]]]:
        """plan(), for all the stanzas or `only` some (pages after the
        melody's, which have the refrain from the first), at a size its lines were really measured at: glyphs are
        rounded to pixels, so a line's width does not scale evenly and one
        measured at another size could break. Each round keeps the wider of
        what it has seen, so the size only comes down."""
        which = list(range(len(self._blocks))) if only is None else only

        def measure(size: float) -> tuple[list[float], list[float]]:
            if only is None and initial is not None and size == MAX_PT:
                return list(initial[0]), list(initial[1])
            tall, wide = ([x[i] for i in which] for x in self._measure(size))
            if only is not None and self._again is not None:
                (high,), (across,) = self._measure(size, [self._again])
                tall[0] += high + _STANZA_GAP
                wide[0] = max(wide[0], across)
            return tall, wide
        heights, widths = measure(MAX_PT)
        again = self._refrain_height(MIN_PT)
        for _round in range(6):
            columns, size, pages = plan(heights, widths, room_w, room_h, again)
            # a tenth of a point down, as the stylesheet writes it
            size = max(MIN_PT, int(size * 10 + 1e-6) / 10)
            tall, wide = measure(size)
            if all(a <= b + 1e-6 for a, b in zip(tall + wide, heights + widths)):
                break
            heights = [max(a, b) for a, b in zip(tall, heights)]
            widths = [max(a, b) for a, b in zip(wide, widths)]
        if only is None:
            self._measured = heights, widths
        if max(widths, default=0) * MIN_PT > room_w:
            # The leaf is narrower than a line: the page has the lines it
            # wraps to as well, or a stanza would run off its foot.
            more = self._wrapped(room_w, [self._blocks[i] for i in which])
            again_wrap = self._wrapped(room_w, [self._again])[0] if self._again is not None else 0.0
            if only is not None and self._again is not None:
                more[0] += again_wrap
            pages = _pages([h + m for h, m in zip(heights, more)], columns, size, room_h,
                           again + again_wrap if again else 0.0)
        return columns, size, [[[which[i] for i in col] for col in page] for page in pages]

    def _measure(self, size: float, blocks: list[Gtk.Widget] | None = None
                 ) -> tuple[list[float], list[float]]:
        """Each stanza's height and its widest line, in pixels per point at
        96 dpi, as it is drawn at `size`.

        From the type, not the widgets: a stanza on a page not shown is
        outside the window, where it has none of its style, and one whose
        style has just changed keeps the old until the next frame."""
        dots = _dots()
        heights, widths = [], []
        for widget, lines in self._lines(size, blocks, dots):
            heights.append(self._height(widget, lines, size, dots))
            widths.append(max((layout.get_pixel_size()[0] / dots / size * 1.005 + aside
                               for layout, aside in lines), default=0.0))
        return heights, widths

    def _height(self, widget: Gtk.Widget, lines: list, size: float,
                dots: float | None = None) -> float:
        """A block's height per point, from its lines as _lines() has them."""
        d = _dots() if dots is None else dots
        tall = sum(layout.get_pixel_size()[1] for layout, _aside in lines)
        labels = list(_labels(widget))
        # in ems of the words, as style.css: a heading's size and leading,
        # and .hymn-refrain's margin-top
        more = 0.9 * sum(lab.has_css_class('hymn-pause') for lab in labels)
        if any(lab.has_css_class('hymn-refrain-line') for lab in labels):
            more += 0.6
        return float((tall / d / size + more * 96 / 72) * 1.01)

    def _refrain_height(self, size: float) -> float:
        """The refrain's height per point where a page has it again; 0 if
        the hymn has none."""
        if self._again is None:
            return 0.0
        dots = _dots()
        widget, lines = next(iter(self._lines(size, [self._again], dots)))
        return self._height(widget, lines, size, dots)

    def _lines(self, size: float, blocks: list[Gtk.Widget] | None = None,
               dots: float | None = None):
        """Every stanza with its lines, each as (layout, aside): the line as
        it is drawn at `size`, and what stands to its left in pixels per
        point."""
        d = _dots() if dots is None else dots
        family = self._family()
        font = _font(family, size * 96 / 72 * d)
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
        dots = _dots()
        out = []
        for _widget, lines in self._lines(MIN_PT, blocks, dots):
            more = 0
            for layout, aside in lines:
                layout.set_width(int((room_w - aside * MIN_PT) * dots * Pango.SCALE))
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
            title=_('Opened {ref} in the reader').format(ref=hymnal.ref_text(ref)), timeout=3))

    def _copy(self, h: dict) -> None:
        words, _tune = _credits(h)
        self.get_clipboard().set(hymnal.plain_text(h, _in_one(words) if words else ''))
        self._toasts.add_toast(Adw.Toast(title=_('Copied'), timeout=2))

    def _add_to_order(self, h: dict) -> None:
        reading = self.get_transient_for()
        if reading is not None:
            reading.add_to_order([{'kind': 'hymn', 'hymn': h['id'],
                                   'stanzas': []}], self._toasts.add_toast)

    # ── Paper and keys ───────────────────────────────────────────────────

    def follow_reader(self) -> None:
        """Take up the reader's paper, ink and type after a change there."""
        self._apply_appearance()

    def _apply_appearance(self) -> None:
        if self._appearance is None:
            return
        try:
            self._look = self._appearance()
        except Exception:      # the reader's pane is gone: keep the theme's
            return
        self._write_css()
        for row in getattr(self, '_rows', ()):
            row.incipit.queue_resize()
        if self._stand is not None:
            self._measured = None
            self._planned = None
            self._crown_wide = 0.0
            if not self._refit_id:
                self._refit_id = GLib.idle_add(self._refit)

    def _refit(self):
        self._refit_id = 0
        self._fit()
        return GLib.SOURCE_REMOVE

    def _write_css(self) -> None:
        a = self._look
        if not a:
            return
        size = self._size or a.get('font_size') or 15
        gold = self._gold()
        self._css.load_from_string(
            '.hymn-sheet {{ background-color: {surface}; color: {ink}; }}'
            '.hymn-kicker, .hymn-title, .hymn-subject, .hymn-words, .hymn-foot, .hymn-where, '
            '.hymnal-search, .hymnal-count, .hymnal-letters, .hymnal-row, .hymnal-empty '
            '{{ font-family: {family}; }}'
            '{gold}'
            '.hymn-words {{ font-size: {size:.1f}pt; line-height: {leading:.3f}; }}'
            .format(surface=a['surface'], ink=a['ink'], family=a['family'],
                    gold='' if gold is None else
                    '.hymn-num, .hymnal-letter, .hymnal-letters button.now {{ color: {0}; '
                    'opacity: 1; }}'.format(gold.to_string()),
                    size=size, leading=self._leading(a['family'])))

    def _gold(self) -> Gdk.RGBA | None:
        """The drop cap's gold, cast for the paper as Today's is; none in
        high contrast, where what it marks is the ink's."""
        if not self._look or high_contrast():
            return None
        from inks import DROPCAP_GOLD_DARK, DROPCAP_GOLD_LIGHT, is_dark_paper
        gold = Gdk.RGBA()
        gold.parse(DROPCAP_GOLD_DARK if is_dark_paper(self._look['surface'])
                   else DROPCAP_GOLD_LIGHT)
        return gold

    def _leading(self, family: str) -> float:
        """The CSS line-height that sets the words at _PITCH ems in this
        face. GTK multiplies the face's own line height, which runs from
        1.1em to 1.4em, so one number cannot serve every face."""
        key = (family, _dots())
        cached = self._leading_cache.get(key)
        if cached is not None:
            return cached
        font = _font(family, 100)
        natural = self.get_pango_context().get_metrics(font, None).get_height()
        val = max(1.0, _PITCH * 100 * Pango.SCALE / natural) if natural else 1.0
        self._leading_cache[key] = val
        return val

    def _can_scroll(self) -> bool:
        if self._stand is None:
            return False
        adj = self._stand.get_vadjustment()
        return bool(adj.get_upper() > adj.get_page_size() + 1)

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
                self._on_stop_search(self._search)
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
        if keyval == Gdk.KEY_space and not shift:
            focus = self.get_focus()
            if focus is not None and (
                    isinstance(focus, _Edge)
                    or (isinstance(focus, Gtk.Button)
                        and bool(focus.get_state_flags() & Gtk.StateFlags.FOCUS_VISIBLE))):
                return False
        if keyval in _NEXT_KEYS and not (keyval == Gdk.KEY_space and shift):
            if self.turn(1):
                return True
            return not self._can_scroll()
        if keyval in _PREV_KEYS or (keyval == Gdk.KEY_space and shift):
            if self.turn(-1):
                return True
            return not self._can_scroll()
        if keyval == Gdk.KEY_Home:
            if getattr(self, '_pages', None):
                self._show_page(0)
            return True
        if keyval == Gdk.KEY_End:
            if getattr(self, '_pages', None):
                self._show_page(len(self._pages) - 1)
            return True
        return False

    def _in_search(self) -> bool:
        focus = self.get_focus()
        return focus is not None and (focus == self._search or focus.is_ancestor(self._search))

    def _cleanup(self) -> None:
        if self._refit_id:
            GLib.source_remove(self._refit_id)
            self._refit_id = 0
        sm = Adw.StyleManager.get_default()
        if self._dark_handler:
            sm.disconnect(self._dark_handler)
            self._dark_handler = 0
        if self._contrast_handler:
            sm.disconnect(self._contrast_handler)
            self._contrast_handler = 0
        if self._dpi_handler:
            Gtk.Settings.get_default().disconnect(self._dpi_handler)
            self._dpi_handler = 0
        if self._css_attached:
            Gtk.StyleContext.remove_provider_for_display(
                Gdk.Display.get_default(), self._css)
            self._css_attached = False

    def destroy(self):
        self._cleanup()
        super().destroy()

    def _on_close_request(self, _w):
        self._keep_place()
        self._cleanup()
        return False


# ── Pieces ──────────────────────────────────────────────────────────────────

_LATIN = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
#: The letters the index has for a language of another alphabet; й and ё are
#: found under и and е (hymnal.fold), and no word begins with ъ, ы or ь.
_ALPHABETS = {'ru': 'АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЩЭЮЯ'}

_INITIAL_RE = re.compile(r'^(?:a|an|the) ')
_TRAIL_PUNCT_RE = re.compile(r'[,;:.]$')
_BY_ATTR_RE = re.compile(r'attr|attributed to St', re.IGNORECASE)
_BY_ST_RE = re.compile(r'\bSt\. ')
_BY_LEAD_ATTR_RE = re.compile(r'^attr\. ', re.IGNORECASE)
_BY_ED_RE = re.compile(r'\.(?= [A-Z][a-z]+ed )')
_BY_VERSE_RE = re.compile(r'(v\.|vs\b|verses?\b|stanzas?\b)', re.IGNORECASE)
_BY_NAMED_RE = re.compile(r'\b(?:Mrs\. )?[A-Z][a-z]+(?: [A-Z]\.)*(?: [A-Z][a-z]+)+')
_BY_SKIP_NAME_RE = re.compile(r'(Medieval|Translat|Paraphras)')
_BY_TRAD_RE = re.compile(r'(traditional)', re.IGNORECASE)
_BY_ANON_RE = re.compile(
    r'(anonymous|unknown|unclear|variously|v\.|vs\b|verses?\b|stanzas?\b)',
    re.IGNORECASE)
_BY_EXPANDED_RE = re.compile(r'^.*?\bexpanded by\s+', re.IGNORECASE)
_BY_SPLIT_RE = re.compile(r'[,;(]|\.\s(?=\s|These)')


def _marked(text: str, query: str, each: bool = False) -> str:
    """`text` as Pango markup with the stretch that matches the search bold;
    or, with `each`, the words of the search, the last of which may be the
    beginning of one."""
    esc = GLib.markup_escape_text
    if each and (words := hymnal.fold(query).split()):
        return ''.join(
            f'<b>{esc(part)}</b>' if (w := hymnal.fold(part)) in words or w.startswith(words[-1])
            else str(esc(part)) for part in re.split(r'([\w’\']+)', text))
    span = hymnal.match_span(text, query) if query else None
    if span is None:
        return str(esc(text))
    a, b = span
    return f'{esc(text[:a])}<b>{esc(text[a:b])}</b>{esc(text[b:])}'


def _meta(h: dict) -> tuple[str, str]:
    """What tells one hymn from another in the list: who wrote it and who
    translated it, and its tune ("Ein Feste Burg (Isorhythmic)" is not the
    rhythmic "A Mighty Fortress" below it). The others, whose tune is not
    here, name their book."""
    who = ', '.join(x for x in (h.get('author', ''), h.get('year', '')) if x)
    who = who[:1].upper() + who[1:]
    if h.get('translator'):
        who += '  ·  ' + _('tr. {name}').format(name=h['translator'])
    if h['book'] == 'openhymnal':
        where = h.get('tune') or hymnal.book_name(h)
    elif h['book'] == 'watts' and h.get('label'):
        where = _('Watts, {where}').format(where=h['label'].split(' · ')[-1])
    else:
        where = hymnal.book_name(h)
    return who, where


def _initial(h: dict) -> str:
    """The letter a hymn stands under in the index; # for a number."""
    folded = h.get('_title')
    if folded is None:
        folded = hymnal.fold(h['title'])
    first = _INITIAL_RE.sub('', folded)[:1]
    return first.upper() if first.isalpha() else '#'


#: Between a title and what follows it, in italic.
_SAID = '<span alpha="62%"><i>   '


def _index_line(h: dict, query: str, meta: tuple[str, str] | None = None,
                why: tuple[str, str] = ('', '')) -> str:
    """A hymn in the index, as markup: the title, then in italic its first
    line, unless that begins with the title or the title is what matched.
    A text the index holds twice says what tells the two apart: the Open
    Hymnal's copies their tunes where it has two ("Hamburg", "Duke
    Street"); a book's copy, where no first line shows, where it stands
    ("Watts, Psalm 90, part 1"). A hymn found by something else (hymnal.find)
    says by what, in the first line's place."""
    line = _marked(h['title'], query)
    kind, said = why
    if said:
        if kind == 'tune':
            head, tail = _('Tune: {name}').split('{name}', 1)
            said = f'{GLib.markup_escape_text(head)}{_marked(said, query)}{GLib.markup_escape_text(tail)}'
        elif kind == 'words' and hymnal.match_span(said, query) is None:
            line, said = _marked(h['title'], query, True), _marked(said, query, True)
        else:
            said = _marked(said, query)
        return f'{line}{_SAID}{said}</i></span>'
    books = _alike().get(h['id'], ())
    apart = GLib.markup_escape_text((_meta(h) if meta is None else meta)[1]) \
        if (h['book'] != 'openhymnal' and books) or books.count('openhymnal') > 1 else ''
    first = _TRAIL_PUNCT_RE.sub('', h.get('first', '')).lstrip('[')
    title_fold = str(h['_title']) if '_title' in h else hymnal.fold(h['title'])
    first_fold = str(h['_first']) if '_first' in h else hymnal.fold(first)
    if h['book'] == 'openhymnal' and apart \
            or first_fold.startswith(title_fold) \
            or (query and hymnal.fold(query) and hymnal.match_span(h['title'], query) is not None):
        return f'{line}{_SAID}{apart}</i></span>' if apart else line
    return f'{line}{_SAID}{_marked(first, query)}</i></span>' if first else line


def _short_name(name: str) -> str:
    """"Catherine Winkworth" as "C. Winkworth"; a "von" stays."""
    *given, last = name.split()
    return ' '.join([*(g if g[0].islower() else g[0] + '.' for g in given), last])


def _who(h: dict, query: str) -> str:
    """The author column as markup: who wrote the hymn, the searched name
    bold; or, where the search found the one who translated it, that one
    ("tr. C. Winkworth")."""
    shown = _by(h)
    if not query or not hymnal.fold(query) or hymnal.match_span(shown, query) is not None:
        return _marked(shown, query)
    name = re.sub(r'(?i)\s*\b(circa|c\.|alt\.?|and others)\b.*$', '',
                  h.get('translator') or '').strip()
    if not name or hymnal.match_span(name, query) is None \
            or hymnal.match_span(h['title'], query) is not None \
            or hymnal.match_span(h.get('first', ''), query) is not None:
        return _marked(shown, query)
    label = _('tr. {name}')
    if len(label.format(name=name)) > _WHO_CHARS:
        # the given names to their letters, unless the query matched a given
        # name (keep it so the match stays bold)
        short = _short_name(name)
        if hymnal.match_span(short, query) is not None:
            name = short
    head, tail = label.split('{name}', 1)
    esc = GLib.markup_escape_text
    return f'{esc(head)}{_marked(name, query)}{esc(tail)}'


@functools.lru_cache(maxsize=2048)
def _by_cached(author: str, credit: str, _lang: str) -> str:
    who = author
    if _BY_ATTR_RE.fullmatch(who):
        # the name is after the stop it was cut at
        who = _BY_ST_RE.sub('St\u00a0', credit)
        who = _BY_ED_RE.sub(',', _BY_LEAD_ATTR_RE.sub('', who))
    if not who or _BY_VERSE_RE.match(who):
        # verses by more than one: the one named ("v.1 ancient Latin.
        # v.2-3 Martin Luther")
        named = _BY_NAMED_RE.findall(credit or who)
        named = [n for n in named if not _BY_SKIP_NAME_RE.match(n)]
        if named:
            who = named[0]
    if _BY_TRAD_RE.match(who):
        return _('Traditional')
    if _BY_ANON_RE.match(who):
        return _('Anonymous')
    who = _BEFORE_NAME.sub('', who)
    who = _BY_EXPANDED_RE.sub('', who)
    who = _BY_SPLIT_RE.split(who)[0].strip()
    return who[:1].upper() + who[1:]


def _by(h: dict) -> str:
    """Who wrote a hymn, for the index; or, where its book names only the one
    who translated it, that one."""
    import i18n
    if h.get('translator') and not h.get('author'):
        label = _('tr. {name}')
        said = label.format(name=h['translator'])
        return said if len(said) <= _WHO_CHARS else label.format(name=_short_name(h['translator']))
    who = _by_cached(h.get('author', ''), h.get('credit', ''),
                     i18n.current_language())
    if hymnal.language(h) == 'ru' and len(who) > _WHO_CHARS:
        return _short_name(who)     # three names: the last would be cut off
    return who


#: What stands before an author's name in some credits.
_BEFORE_NAME = re.compile(
    r'^(Attr\w*\.?( to)?|(St|Stanzas?|Verses?)\b\.?\s*\d[\d\s,&-]*:?\s*(by)?|Verses by)\s+', re.IGNORECASE)


@functools.cache
def _tuneful() -> frozenset[str]:
    """The languages with a hymn whose melody is here."""
    return frozenset(hymnal.language(h) for h in hymnal.hymns() if hymnal.melody(h) is not None)


@functools.cache
def _alike() -> dict[str, tuple[str, ...]]:
    """The hymns another has the first line and author of ("Jesus Shall
    Reign" and Watts's "Jesus shall reign where'er the sun"), each with the
    books of all that share them."""
    found: dict[tuple, list[dict]] = {}
    for h in hymnal.hymns():
        if h['_first']:
            found.setdefault((h['_first'], h.get('author', '')), []).append(h)
    return {h['id']: tuple(x['book'] for x in group)
            for group in found.values() if len(group) > 1 for h in group}


def _in_one(lines: list[str]) -> str:
    """A credit's lines as one, for the foot."""
    rest = [x[:1].lower() + x[1:] if _CREDIT_WORD.match(x) else x for x in lines[1:]]
    return '; '.join([lines[0], *rest])


#: What a credit's later line begins with that is no name.
_CREDIT_WORD = re.compile(r'(Translat|Paraphras|Adapted|Refrain|Verses?|Stanzas?|Last verse)')


def _credits(h: dict) -> tuple[list[str], list[str]]:
    """What a hymnal prints of where a hymn comes from, as lines: who wrote
    the words and who translated them; then the tune and its metre, and who
    wrote the tune (or, for a book without tunes, where in it the hymn
    stands)."""
    # The full credit when the book gives one ("… Translated by John Mason
    # Neale, 1862"); the list shows the name and year only.
    words = h.get('credit') or ', '.join(
        x for x in (h.get('author', ''), h.get('year', '')) if x)
    words = words[:1].upper() + words[1:]
    left = [x for x in _CREDIT_LINES.split(words) if x]
    if len(left) > 2:
        # a verse by verse account: one paragraph
        left = [' '.join(x[:1].upper() + x[1:] if not i or left[i - 1].endswith('.') else x
                         for i, x in enumerate(left))]
    left = [re.sub(r'\balt$', 'alt.', x[:1].upper() + x[1:].rstrip('.,; ')) for x in left]
    if _one_hand(h):
        left = [_('Words and music: {who}').format(who=x) for x in left]
    metre = hymnal.metre_text(h.get('metre', ''))
    where = h.get('label', '').split(' · ')
    if h['book'] == 'olney' and len(where) == 3:
        del where[1]                   # its section is the running head
    tune = h.get('tune', '')
    if hymnal.fold(tune) == hymnal.fold(h['title']):
        tune = ''                      # named for the hymn it is under
    right = [_SEP.join(x for x in (tune, *where, metre) if x)]
    if h.get('tune_by') and not _one_hand(h):
        by = h['tune_by']
        right.append(by[:1].upper() + by[1:])
    return left, [x for x in right if x]


#: Where a credit's next line begins: a translator, or whose another verse is.
_CREDIT_LINES = re.compile(
    r'(?<=[.,;])\s+(?=(?:Translat|Paraphras|Adapted|Refrain)\w*\b)'
    r'|(?<=[.;])\s+(?=(?:[Vv]erses?|[Ss]tanzas?|last verse|translat(?:ed|or)|v\.)\b)')


def _one_hand(h: dict) -> bool:
    """Whether one credit is for both the words and the tune."""
    words = h.get('credit') or ', '.join(
        x for x in (h.get('author', ''), h.get('year', '')) if x)
    return bool(words) and words.rstrip('. ') == h.get('tune_by', '').rstrip('. ')


#: Between the parts of a credit, held to the part before it.
_SEP = '\u00a0\u00a0·  '


def _running_head(h: dict) -> str:
    """What stands at the top of the leaf: the hymn's topic, the section of
    Olney it is in, or its book."""
    return hymnal.topic_name(h) or hymnal.book_name(h)


def _rights(h: dict) -> str:
    if h.get('notice'):
        return str(h['notice'])
    text = str(_('Public domain. From {source}.').format(
        source=h.get('source') or hymnal.book_name(h)))
    if h['book'] == 'watts' and any('[' in line for st in h['stanzas'] for line in st):
        # his preface: "you may leave out those verses which are included
        # with crotchets"
        text = _('What is in [brackets] may be left out.') + ' ' + text
    return text


def _subject(h: dict) -> str:
    """The hymn's subject without the editor's note some of Watts's carry in
    brackets, or the metre a few begin with: a note of a thousand letters
    would take the stand from the words."""
    text = re.sub(r'\[[^\]]*(\]\.?|$)', '', h.get('subject') or '')
    text = re.sub(r'^[\d,]+\.\s*', '', text)
    return ' '.join(text.split())


def _opening(line: str) -> Pango.AttrList | None:
    """A hymn's first word in small capitals, and the next one too when the
    first has a letter or two ("O come", "My Father")."""
    m = re.match(r'\W*(\w{1,2}\s+)?\w[\w’\']*', line)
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


def _groups(n: int, most: int) -> list[range]:
    """n stanzas in as few runs of at most `most` as can be, as even as can
    be: 7 by 5 is 4 and 3."""
    count = -(-n // most)
    out, at = [], 0
    for k in range(count):
        size = n // count + (1 if k < n % count else 0)
        out.append(range(at, at + size))
        at += size
    return out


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
            text = line.strip()
            if j == 0 and text.startswith('[') and not indent:
                # hung, so that the line stands where the others do
                hung = Gtk.Label(label='[', xalign=1, valign=Gtk.Align.BASELINE_FILL)
                hung.add_css_class('hymn-bracket')
                row.append(hung)
                text = text[1:]
            lab = Gtk.Label(label=text, xalign=0, wrap=True)
            lab.add_css_class('hymn-line')
            if i == 0 and j == 0:
                lab.set_attributes(_opening(text))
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

