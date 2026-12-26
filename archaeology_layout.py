"""archaeology_layout.py — how Scripture in Stone's pages take their shape.

Three arrangements GTK's own boxes cannot make, each one that depends on the
width it is given: a photograph beside its title or above it, verses in two
columns or one, and names along a line of years without touching.
"""

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, Graphene, Gsk, Gtk

_H = Gtk.Orientation.HORIZONTAL


def _place(child, x, y, w, h):
    rect = Gdk.Rectangle()
    rect.x, rect.y, rect.width, rect.height = round(x), round(y), round(w), round(h)
    child.size_allocate(rect, -1)


def _height(child, width):
    return child.measure(Gtk.Orientation.VERTICAL, max(1, round(width)))[1]


def _baseline(child, width):
    """How far down `child`'s first line of words sits."""
    first = child.get_first_child() or child
    return first.measure(Gtk.Orientation.VERTICAL, max(1, round(width)))[3]


def _children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


class _ByWidth(Gtk.LayoutManager):
    """A layout whose height follows from its width."""

    #: The least width it can be squeezed to.
    MIN = 120

    def do_get_request_mode(self, _widget):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, widget, orientation, for_size):
        if orientation == _H:
            least = max([self.MIN, *(c.measure(_H, -1)[0]
                                     for c in _children(widget))])
            return least, max(least, self.NATURAL), -1, -1
        width = for_size if for_size > 0 else self.NATURAL
        height = round(self.arrange(widget, width))
        return height, height, -1, -1

    def do_allocate(self, widget, width, _height, _baseline):
        self.arrange(widget, width, _place)


class PhotoLayout(_ByWidth):
    """A photograph, in its own shape, and the words about it. A tall one
    stands beside them, as a museum's label does; a wide one, and any one on
    a narrow page, goes above."""
    __gtype_name__ = 'StonePhotoLayout'

    NATURAL = 680
    GAP, UNDER = 28, 16
    #: Wider than this for its height, and it goes above.
    BESIDE = 1.2
    #: The page's width below which every photograph goes above.
    NARROW = 480

    def __init__(self, ratio, pixels, tall=(300, 360, 0.45)):
        """`tall` is the most a photograph takes beside its words: its width,
        its height, and its share of the page."""
        super().__init__()
        self.ratio, self.pixels, self.tall = ratio, pixels, tall

    def size(self, width):
        """(photograph's width, height, whether it stands beside)."""
        if self.ratio <= self.BESIDE and width >= self.NARROW:
            most_w, most_h, share = self.tall
            w = min(float(most_w), most_h * self.ratio, width * share)
            return w, w / self.ratio, True
        most = 380 if self.ratio <= self.BESIDE else 524
        w = min(float(width), most * self.ratio, self.pixels)
        return w, w / self.ratio, False

    def arrange(self, widget, width, place=None):
        photo, words = _children(widget)
        w, h, beside = self.size(width)
        if beside:
            x, y = w + self.GAP, 0.0
        else:
            x, y = 0.0, h + self.UNDER
        tall = _height(words, width - x)
        if place:
            place(photo, 0, 0, w, h)
            place(words, x, y, width - x, tall)
        return max(h, y + tall)


class VerseLayout(_ByWidth):
    """References in a column, each with its verse at the right. The children
    come in pairs. Where the references are long or the page is narrow, each
    goes above its verse instead."""
    __gtype_name__ = 'StoneVerseLayout'

    NATURAL = 680
    COLUMN, GAP, ROW, UNDER = 132, 20, 16, 2
    NARROW = 420

    def arrange(self, widget, width, place=None):
        cells = list(_children(widget))
        pairs = list(zip(cells[::2], cells[1::2]))
        column = max([self.COLUMN, *(ref.measure(_H, -1)[1] for ref, _v in pairs)])
        beside = width >= self.NARROW and column <= width * 0.3
        y = 0.0
        for i, (ref, verse) in enumerate(pairs):
            y += self.ROW if i else 0
            if beside:
                x = column + self.GAP
                rh, vh = _height(ref, column), _height(verse, width - x)
                # The reference stands on the verse's first line.
                down = max(0, _baseline(verse, width - x) - _baseline(ref, column))
                if place:
                    place(ref, 0, y + down, column, rh)
                    place(verse, x, y, width - x, vh)
                y += max(down + rh, vh)
            else:
                rh, vh = _height(ref, width), _height(verse, width)
                if place:
                    place(ref, 0, y, width, rh)
                    place(verse, 0, y + rh + self.UNDER, width, vh)
                y += rh + self.UNDER + vh
        return y


class CardLayout(_ByWidth):
    """Cards of one width, three to a row, or two on a narrow page."""
    __gtype_name__ = 'StoneCardLayout'

    NATURAL = 680
    GAP, ROW = 16, 24
    NARROW = 480

    def arrange(self, widget, width, place=None):
        cards = list(_children(widget))
        n = 3 if width >= self.NARROW else 2
        w = (width - self.GAP * (n - 1)) / n
        y = 0.0
        for i in range(0, len(cards), n):
            row = cards[i:i + n]
            y += self.ROW if i else 0
            # The least height: a photograph would take its own shape's.
            tall = [c.measure(Gtk.Orientation.VERTICAL, round(w))[0] for c in row]
            if place:
                for k, card in enumerate(row):
                    place(card, k * (w + self.GAP), y, w, tall[k])
            y += max(tall)
        return y


#: The line of years, and the room at its two ends.
YEARS = (-1450, 150)
EDGE = 20


def x_of(year, width):
    lo, hi = YEARS
    return EDGE + (year - lo) / (hi - lo) * (width - 2 * EDGE)


class LaneLayout(_ByWidth):
    """Names along a line of years, each beginning at its own dot. One that
    would touch another drops to the next lane."""
    __gtype_name__ = 'StoneLaneLayout'

    NATURAL = 960
    MIN = 320
    #: From the edge of a name's button to the middle of its dot.
    DOT = 10

    def __init__(self, years):
        super().__init__()
        self.years = years
        self.dots = []

    def arrange(self, widget, width, place=None):
        lanes: list[list[tuple[float, float]]] = []
        dots = []
        lane_h = 0
        spots = []
        for year, name in zip(self.years, _children(widget)):
            w = name.measure(_H, -1)[1]
            lane_h = max(lane_h, _height(name, w))
            at = x_of(year, width)
            # Past the end of the line, the name goes before its dot.
            left = at - self.DOT if at - self.DOT + w <= width else at + self.DOT - w
            left = max(0.0, left)
            lane = next((i for i, taken in enumerate(lanes)
                         if all(left >= b or left + w <= a for a, b in taken)),
                        len(lanes))
            if lane == len(lanes):
                lanes.append([])
            lanes[lane].append((left, left + w))
            spots.append((name, left, lane, w))
            dots.append((at, lane))
        if place:
            for name, left, lane, w in spots:
                place(name, left, lane * lane_h, w, lane_h)
            self.dots = [(at, (lane + 0.5) * lane_h) for at, lane in dots]
        return len(lanes) * lane_h


def disc(snapshot, x, y, r, colour):
    """A filled circle."""
    rect = Gsk.RoundedRect()
    rect.init_from_rect(Graphene.Rect().init(x - r, y - r, 2 * r, 2 * r), r)
    snapshot.push_rounded_clip(rect)
    snapshot.append_color(colour, rect.bounds)
    snapshot.pop()
