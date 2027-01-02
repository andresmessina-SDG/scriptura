"""Word-wrap container for the interlinear surface.

GtkFlowBox is a grid: every child is allocated the column width of the
widest child, which wastes half the surface on whitespace, strands verse
numbers in phantom columns, gives them focusable FlowBoxChild chrome, and
shifts the whole grid horizontally while chunked builds stream in (each
wider arrival re-derives the columns). This container packs children like
words in a paragraph instead: natural widths, line by line, the words of a
line on one baseline however many lines hang under each. Appending children
can only ever add lines below — nothing already placed moves.

Height-for-width: the line breaking in measure and allocate shares one
helper so the two can never disagree. Hebrew mirrors x in that one helper.
"""
from bisect import bisect_right
from typing import Any, Callable, Optional

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, Gdk, GObject

_COL_GAP = 4
_ROW_GAP = 10


class WordFlow(Gtk.Widget):
    """Container of word cells appended in reading order.

    Child sizes are cached Python-side: GTK invalidates a label's measure
    cache after (re)allocation, so a naive layout pass re-runs Pango layout
    on every label of every cell — ~130 ms for the longest chapter, felt as
    resize jank. Word cells never change size except when the view toggles
    a line's visibility, which calls invalidate_sizes()."""

    def __init__(self):
        super().__init__()
        self._sizes = {}       # child -> (natural_w, natural_h, baseline)
        self._joined = set()   # children kept on the line of the next one
        self._breaks = set()   # children that start a new line
        self._allocated: Any = None    # the placements last allocated
        # Told when words have moved: a new width, or new sizes.
        self.on_layout: Optional[Callable[[], None]] = None
        # Asked which word the focus goes to when it comes from outside.
        self.on_focus: Optional[Callable[[], bool]] = None
        self._rtl = False
        self._widest = None    # cached widest visible child width
        self._layout_cache = None  # (width, rtl, placements, total_h, line_tops)

    def set_rtl(self, rtl):
        """Right-to-left packing (Hebrew): reading order still follows
        append order, lines fill from the right edge."""
        rtl = bool(rtl)
        if rtl != self._rtl:
            self._rtl = rtl
            self._layout_cache = None
            self.queue_allocate()

    def append(self, child, join_next=False, new_line=False):
        """`join_next` keeps `child` on the line of the one after it, as a
        verse number is with its verse; `new_line` starts a line with it."""
        if join_next:
            self._joined.add(child)
        if new_line:
            self._breaks.add(child)
        self._widest = None
        self._layout_cache = None
        child.set_parent(self)

    def remove_all(self):
        self._sizes.clear()
        self._joined.clear()
        self._breaks.clear()
        self._allocated = None
        self._widest = None
        self._layout_cache = None
        child = self.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            child.unparent()
            child = nxt

    def invalidate_sizes(self):
        """Call after anything that changes a cell's natural size (the
        view's line-visibility chips)."""
        self._sizes.clear()
        self._widest = None
        self._layout_cache = None
        self.queue_resize()

    def _child_size(self, child):
        size = self._sizes.get(child)
        if size is None:
            _min, height, _min_base, base = child.measure(
                Gtk.Orientation.VERTICAL, -1)
            size = (child.measure(Gtk.Orientation.HORIZONTAL, -1)[1],
                    height, base if base >= 0 else height)
            self._sizes[child] = size
        return size

    def _children(self):
        child = self.get_first_child()
        while child is not None:
            if child.get_visible():
                yield child
            child = child.get_next_sibling()

    def _break_lines(self, width):
        """[(child, x, y, w, h, line_y)] placements, total height, and
        child -> line_y map for a wrap width — cached across measure,
        allocate, and scroll-anchor polls until children or sizes change."""
        cached = self._layout_cache
        if cached is not None and cached[0] == width and cached[1] == self._rtl:
            return cached[2], cached[3], cached[4]
        placements = []
        line_tops = {}
        x = 0
        y = 0
        line: list[Any] = []    # [(child, x, w, h, base)] of the current line

        def flush():
            nonlocal x, y, line
            above = max(base for *_rest, base in line)
            below = max(h - base for *_rest, h, base in line)
            for child, cx, w, h, base in line:
                # RTL: mirror the whole line off the right edge — reading
                # order is append order either way.
                if self._rtl:
                    cx = width - cx - w
                placements.append((child, cx, y + above - base, w, h, y))
                line_tops[child] = y
            y += above + below + _ROW_GAP
            x = 0
            line = []

        children = list(self._children())
        for i, child in enumerate(children):
            w, h, base = self._child_size(child)
            need = w
            if child in self._joined and i + 1 < len(children):
                need += _COL_GAP + self._child_size(children[i + 1])[0]
            # A joined child never leaves the next one to start a line alone,
            # even where the two together are wider than the page.
            held = bool(line) and line[-1][0] in self._joined
            if line and (child in self._breaks
                         or (x + need > width and not held)):
                flush()
            line.append((child, x, w, h, base))
            x += w + _COL_GAP
        if line:
            flush()
        total_h = max(0, y - _ROW_GAP) if placements else 0
        self._layout_cache = (width, self._rtl, placements, total_h, line_tops)
        return placements, total_h, line_tops

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            # Minimum = widest single child (any narrower would clip it);
            # natural the same — inside the scroller the viewport hands us
            # its width and our height follows from it.
            if self._widest is None:
                widest = 0
                for child in self._children():
                    widest = max(widest, self._child_size(child)[0])
                self._widest = widest
            return (self._widest, self._widest, -1, -1)
        width = for_size if for_size > 0 else 600
        _placements, total_h, _tops = self._break_lines(width)
        return (total_h, total_h, -1, -1)

    def line_top(self, target):
        """Top edge (widget-local y) of the line `target` sits on, or None
        before this widget has a width. A verse-number label's own y is
        NOT its line's top — the tall word cells beside it reach higher,
        and a scroll anchored to the label clips them."""
        width = self.get_width()
        if width <= 0:
            return None
        return self._break_lines(width)[2].get(target)

    def do_focus(self, direction):
        if self.on_focus is not None and self.get_focus_child() is None:
            return self.on_focus()
        return Gtk.Widget.do_focus(self, direction)

    def line_at(self, y):
        """(first child of the line at `y`, that line's top), or None: what
        the reader is looking at, to be found again after the words move."""
        width = self.get_width()
        if width <= 0:
            return None
        placements = self._break_lines(width)[0]
        if not placements:
            return None
        i = max(0, bisect_right(placements, y, key=lambda p: p[5]) - 1)
        top = placements[i][5]
        while i > 0 and placements[i - 1][5] == top:
            i -= 1
        return placements[i][0], top

    def do_size_allocate(self, width, _height, _baseline):
        placements, _total, _tops = self._break_lines(width)
        rect = Gdk.Rectangle()
        for child, x, y, w, h, _line_y in placements:
            rect.x, rect.y, rect.width, rect.height = x, y, w, h
            child.size_allocate(rect, -1)
        if placements is not self._allocated:
            self._allocated = placements
            if self.on_layout is not None:
                self.on_layout()

    def do_dispose(self):
        self.remove_all()
        GObject.Object.do_dispose(self)
