"""The slide: how words are cut into slides, sized and drawn.

A slide is drawn in units, 1,080 to its height, and scaled to wherever it is
shown. So the room's screen, the leader's small pictures of it and a test all
show the same lines, broken at the same words.

What is cut is a list of `Unit`s: a verse, a stanza, an article of a creed. A
slide takes as many whole units as fit. A unit too long for a slide by itself
is divided, at the end of a sentence where it can be. Nothing ever scrolls.
"""
from __future__ import annotations

import datetime
import functools
import html
import io
import logging
import re
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import cairo
import gi
gi.require_version('Gdk', '4.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gdk, GLib, Graphene, Gsk, Pango, PangoCairo

_log = logging.getLogger('scriptura.slides')

H = 1080.0
MARGIN = 120.0
_TOP = 84.0
_FOOT = 34.0            # the reference: twice what it was, to be read from
_FOOT_ROOM = 136.0      # the back; and the room at the bottom it takes
_NOTICE = 20.0
_GUTTER = 88.0
_LEAD = 1.3             # line to line, in ems
_SANS = "Adwaita Sans, sans-serif"

#: ground, ink, whether the ground is dark, and the colour of a short rule or
#: a quotation mark
LOOKS = {
    'paper': ('#f7f4ee', '#2c261c', False, '#a67c2e'),
    'night': ('#141210', '#f1ece1', True, '#c9a45c'),
    'plain': ('#ffffff', '#000000', False, '#8a8a8a'),
    'dusk': ('#172433', '#eef0ee', True, '#d2ae6d'),
    'olive': ('#232a1e', '#f0eee0', True, '#cdb26c'),
    'wine': ('#2e161a', '#f5e9e1', True, '#d8a878'),
}
#: What a picture behind words is darkened with.
_VEIL = '#0c0a08'
#: The level of a line that is only a space between groups.
GAP = -1
_LEAST, _MOST = 34.0, 220.0
STEP = 1.08


@dataclass(frozen=True)
class Style:
    """How the presentation is set: the leader's choices, and the shape of
    the screen as its width to a height of 1,080."""
    look: str = 'paper'
    family: str = 'Newsreader'
    bold: bool = False
    numbers: bool = True
    one_verse: bool = False
    second: bool = True         # show the second Bible of an item that has one
    step: int = 0               # larger or smaller than the size that fits
    width: float = 1920.0
    wait: str = ''              # a picture for the page with no words on it

    @property
    def paper(self) -> str:
        return LOOKS[self.look][0]

    @property
    def ink(self) -> str:
        return LOOKS[self.look][1]

    @property
    def dark(self) -> bool:
        return LOOKS[self.look][2]

    @property
    def accent(self) -> str:
        return LOOKS[self.look][3]


class Line(NamedTuple):
    """One line of verse, or a paragraph of prose. Level 0 is prose or a line
    at the edge that needs no hanging indent; 1 to 3 are poetry's."""
    markup: str
    level: int = 0


class Unit(NamedTuple):
    cols: tuple[tuple[Line, ...], ...]
    #: Whether a column's first line runs on from the unit before.
    joins: tuple[bool, ...] = (False,)
    #: For Scripture, the verses as each Bible numbers them.
    refs: tuple[tuple[tuple[str, int, int], ...], ...] = ()
    verse: int = 0              # and as the app does
    name: str = ''              # what the leader's window calls it
    number: int = 0             # a hymn's verse, as its book numbers it
    also: int = 0               # and the one beside it
    breaks: bool = False        # starts a slide


@dataclass
class Setting:
    """What an item asks of its slides beyond the leader's choices."""
    base: float                 # the size words start from
    most: float                 # and the most they grow to
    centred: bool = False
    whole_lines: bool = False   # do not grow until lines turn over
    notice: str = ''
    # The room for the words, where a layout makes it other than the slide's.
    left: float = MARGIN
    right: float = MARGIN
    top: float = _TOP
    bottom: float = _FOOT_ROOM
    edge: bool = False          # start at its left, however short the words
    high: bool = False          # and at its top
    even: bool = False          # no word alone on the last line
    over: bool = False          # one Bible over the other, not beside it
    rule: bool = False          # a line between columns, or beside one
    quoted: bool = False        # a large quotation mark beside the words
    foot: str = ''              # the reference: 'near' the words, or on 'top'
    apart: float = 0.0          # space between paragraphs, in ems


@dataclass
class Placed:
    layout: Pango.Layout
    x: float
    y: float
    alpha: float = 1.0
    accent: bool = False        # in the look's own colour


@dataclass
class Slide:
    units: list[Unit]
    size: float
    style: Style
    setting: Setting
    foot: tuple[str, ...] = ()
    label: str = ''
    left: float = MARGIN
    image: str = ''             # a picture's path
    caption: str = ''
    until: str = ''             # "10:30": counts down to it
    side: str = ''              # the picture is at the 'left' or the 'right',
                                # or fills the slide 'behind' the words
    shown: str = ''             # and which part of it: the 'top', …
    #: How dark a picture is made behind words: (how far down, how much).
    veil: tuple[tuple[float, float], ...] = ()
    heads: tuple[Placed, ...] = ()      # words with a place and size of their own
    rules: list[tuple[float, float, float, float]] = field(
        default_factory=list)
    accents: list[tuple[float, float, float, float]] = field(
        default_factory=list)   # rules in the look's own colour
    _placed: list[Placed] | None = field(default=None, repr=False)

    def placed(self) -> list[Placed]:
        if self._placed is None:
            self._placed = _place(self)
        return self._placed

    def words(self) -> str:
        """The slide as plain text, for a screen reader."""
        lines = [p.layout.get_text() for p in self.heads]
        lines += [plain(line.markup) for u in self.units for col in u.cols
                  for line in col if line.level != GAP]
        return '\n'.join([*lines, plain(self.caption), self.until,
                          *self.foot]).strip()


# ── Markup ───────────────────────────────────────────────────────────────────

_TOKEN_RE = re.compile(r'<[^>]+>|&[^;\s]+;|.', re.DOTALL)


def plain(markup: str) -> str:
    return html.unescape(re.sub(r'<[^>]+>', '', markup))


def cut_markup(markup: str, at: int) -> tuple[str, str]:
    """Part markup after `at` characters of its text. Spans open at the cut
    are closed before it and opened again after."""
    seen, pos = 0, 0
    stack: list[str] = []
    for m in _TOKEN_RE.finditer(markup):
        if seen >= at:
            break
        tok = m.group()
        if tok.startswith('</'):
            stack.pop()
        elif tok.startswith('<'):
            stack.append(tok)
        else:
            seen += 1
        pos = m.end()
    closing = ''.join(f'</{t[1:-1].split()[0]}>' for t in reversed(stack))
    return markup[:pos] + closing, ''.join(stack) + markup[pos:]


def markup_lines(markup: str) -> list[str]:
    """Markup parted at its line ends, every part whole markup itself."""
    out: list[str] = []
    while True:
        text = plain(markup)
        at = text.find('\n')
        if at < 0:
            return out + [markup]
        head, rest = cut_markup(markup, at)
        out.append(head)
        markup = cut_markup(rest, 1)[1]


# ── Layout ───────────────────────────────────────────────────────────────────

@functools.cache
def _context() -> Pango.Context:
    """One context for every screen: lines measured here break the same way
    wherever they are drawn."""
    ctx = PangoCairo.FontMap.get_default().create_context()
    options = cairo.FontOptions()
    options.set_hint_style(cairo.HINT_STYLE_NONE)
    options.set_hint_metrics(cairo.HINT_METRICS_OFF)
    PangoCairo.context_set_font_options(ctx, options)
    ctx.set_round_glyph_positions(False)
    return ctx


def _font(family: str, size: float, weight: int) -> Pango.FontDescription:
    desc = Pango.FontDescription()
    desc.set_family(f'{family}, Noto Serif, serif' if family != _SANS else family)
    desc.set_absolute_size(size * Pango.SCALE)
    desc.set_weight(weight)
    return desc


def _layout(markup: str, font: Pango.FontDescription, size: float,
            width: float, centred: bool = False, hang: float = 0.0
            ) -> Pango.Layout:
    layout = Pango.Layout.new(_context())
    layout.set_font_description(font)
    layout.set_width(int(width * Pango.SCALE))
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    if centred:
        layout.set_alignment(Pango.Alignment.CENTER)
    if hang:
        layout.set_indent(-int(hang * Pango.SCALE))
    layout.set_markup(markup, -1)
    layout.set_attributes(_even_lines(layout.get_attributes(), size))
    return layout


#: Spans set smaller than the words round them. Given the full line height
#: too, a verse number or a small capital pushed its line down.
_SMALLER = (Pango.AttrType.RISE, Pango.AttrType.VARIANT)
#: A heading this much larger than the words under it needs a taller line.
_LARGER = 1.3


def _even_lines(attrs: Pango.AttrList | None, size: float) -> Pango.AttrList:
    attrs = attrs or Pango.AttrList()
    spans, larger = [], []
    for attr in attrs.get_attributes():
        if attr.klass.type == Pango.AttrType.SCALE:
            by = attr.as_float().value
            if by > _LARGER:
                larger.append((attr.start_index, attr.end_index, by))
        small = attr.klass.type in _SMALLER
        spans.append((attr.start_index, attr.end_index, small))
    full = Pango.attr_line_height_new_absolute(int(size * _LEAD * Pango.SCALE))
    attrs.insert(full)
    for start, end, small in spans:
        if small:
            less = Pango.attr_line_height_new_absolute(
                int(size * 0.5 * Pango.SCALE))
            less.start_index, less.end_index = start, end
            attrs.change(less)
    for start, end, by in larger:
        more = Pango.attr_line_height_new_absolute(
            int(size * by * 1.15 * Pango.SCALE))
        more.start_index, more.end_index = start, end
        attrs.change(more)
    return attrs


def _flow(units: list[Unit], col: int) -> list[Line]:
    """A column's lines, prose verses run on into one paragraph."""
    out: list[Line] = []
    for unit in units:
        for i, line in enumerate(unit.cols[col]):
            if line.level == GAP and (not out or out[-1].level == GAP):
                continue            # a slide does not open on a space
            if (i == 0 and unit.joins[col] and out and out[-1].level != GAP):
                out[-1] = Line(f'{out[-1].markup} {line.markup}',
                               out[-1].level)
            else:
                out.append(line)
    while out and out[-1].level == GAP:
        out.pop()
    return out


class _Block(NamedTuple):
    placed: list[Placed]
    width: float
    height: float
    turned: bool                # a line was too long and turned over
    broken: bool                # and a word was, with no room for it whole


def _set(lines: list[Line], size: float, width: float, style: Style,
         centred: bool, apart: float = 0.0) -> _Block:
    font = _font(style.family, size,
                 Pango.Weight.BOLD if style.bold else Pango.Weight.MEDIUM)
    placed: list[Placed] = []
    y, widest, turned, broken = 0.0, 0.0, False, False
    for line in lines:
        if line.level == GAP:
            y += size * 0.6
            continue
        if placed:
            y += size * apart
        x = 0.0 if centred else max(0, line.level - 1) * size * 0.9
        hang = size * 1.8 if line.level and not centred else 0.0
        layout = _layout(line.markup, font, size, width - x, centred, hang)
        _ink, logical = layout.get_extents()
        placed.append(Placed(layout, x, y))
        widest = max(widest, x + (logical.x + logical.width) / Pango.SCALE
                     if not centred else logical.width / Pango.SCALE)
        y += logical.height / Pango.SCALE
        if layout.get_line_count() > 1:
            turned, broken = True, broken or _breaks_a_word(layout)
    return _Block(placed, widest, y, turned, broken)


class _Extent(NamedTuple):
    width: float
    height: float
    turned: bool
    broken: bool


@functools.lru_cache(maxsize=4096)
def _extent(lines: tuple[Line, ...], size: float, width: float, family: str,
            bold: bool, centred: bool, apart: float) -> _Extent:
    """What `_set` would make of lines, kept: finding a size and the cuts
    asks after the same lines many times."""
    b = _set(list(lines), size, width, Style(family=family, bold=bold),
             centred, apart)
    return _Extent(b.width, b.height, b.turned, b.broken)


def _breaks_a_word(layout: Pango.Layout) -> bool:
    text = layout.get_text().encode()
    for line in layout.get_lines_readonly()[1:]:
        before = text[:line.start_index].decode()[-1:]
        after = text[line.start_index:].decode()[:1]
        # Chinese and its neighbours break anywhere.
        if before.isalpha() and after.isalpha() and after < '\u2e80':
            return True
    return False


def _column_width(style: Style, setting: Setting, columns: int) -> float:
    room = style.width - setting.left - setting.right
    return room if columns == 1 or setting.over else (room - _GUTTER) / 2


#: One Bible over the other: the reference under each, and the space between.
_UNDER, _BETWEEN = 56.0, 60.0


def _body_height(setting: Setting) -> float:
    return (H - setting.top - setting.bottom - (32 if setting.notice else 0)
            - (2 * _UNDER + _BETWEEN if setting.over else 0))


def _measure(units: list[Unit], size: float, style: Style,
             setting: Setting) -> tuple[float, float, bool, bool]:
    """(width, height, whether a line turned over, and whether a word was
    broken) of units on one slide."""
    n = len(units[0].cols)
    width = _column_width(style, setting, n)

    def extent(some: list[Unit], c: int, centred: bool,
               apart: float) -> _Extent:
        return _extent(tuple(_flow(some, c)), size, width, style.family,
                       style.bold, centred, apart)
    if n == 1:
        return extent(units, 0, setting.centred, setting.apart)
    if setting.over:
        rows = [[extent(units, c, False, 0.0) for c in range(n)]]
        height = sum(c.height for c in rows[0])
    else:
        rows = [[extent([unit], c, False, setting.apart)
                 for c in range(n)] for unit in units]
        height = (sum(max(c.height for c in cells) for cells in rows)
                  + size * 0.35 * (len(rows) - 1))
    every = [c for cells in rows for c in cells]
    return (max(c.width for c in every), height,
            any(c.turned for c in every), any(c.broken for c in every))


# ── Cutting ──────────────────────────────────────────────────────────────────

_SENTENCE_RE = re.compile(r'[.!?;·][’”»"\')\]]*(?=\s)|[。！？；][」』”]*')
_CLAUSE_RE = re.compile(r'[,:—–][’”»"\')\]]*(?=\s)')
_WORD_RE = re.compile(r'\S(?=\s)')


def _head_that_fits(line: Line, room: float, size: float, width: float,
                    style: Style, centred: bool) -> tuple[Line, Line] | None:
    """Part one paragraph so its first part is no taller than `room`: at a
    sentence's end if that fills half the room, else a clause's, else a
    word's."""
    text = plain(line.markup)

    def fits(at: int) -> bool:
        head = Line(cut_markup(line.markup, at)[0], line.level)
        return _set([head], size, width, style, centred).height <= room

    lo, hi = 0, len(text)
    while lo < hi:                      # the most characters that fit
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if fits(mid) else (lo, mid - 1)
    for pattern in (_SENTENCE_RE, _CLAUSE_RE, _WORD_RE):
        ends = [m.end() for m in pattern.finditer(text) if m.end() <= lo]
        if ends and (ends[-1] >= lo * 0.5 or pattern is _WORD_RE):
            head, rest = cut_markup(line.markup, ends[-1])
            # the space at the cut goes with neither
            gap = len(text[ends[-1]:]) - len(text[ends[-1]:].lstrip())
            return (Line(head, line.level),
                    Line(cut_markup(rest, gap)[1] if gap else rest, line.level))
    if lo:                              # a script with no spaces
        head, rest = cut_markup(line.markup, lo)
        return Line(head, line.level), Line(rest, line.level)
    return None


def _divide(unit: Unit, size: float, style: Style,
            setting: Setting) -> tuple[Unit, Unit | None]:
    """Part a unit too tall for a slide: what fits on one, and the rest."""
    room = _body_height(setting) / (len(unit.cols) if setting.over else 1)
    width = _column_width(style, setting, len(unit.cols))
    heads, tails = [], []
    for col in unit.cols:
        head: list[Line] = []
        tail = list(col)
        while tail:
            if _set([*head, tail[0]], size, width, style, setting.centred,
                    setting.apart).height <= room:
                head.append(tail.pop(0))
                continue
            used = _set(head, size, width, style, setting.centred,
                        setting.apart).height + size * setting.apart
            # Under two lines of room is not worth dividing a line for.
            if not head or room - used >= 2.5 * size * _LEAD:
                parted = _head_that_fits(tail[0], room - used, size, width,
                                         style, setting.centred)
                if parted:
                    head.append(parted[0])
                    tail[0] = parted[1]
            break
        if tail and not head:           # one word taller than the slide
            head.append(tail.pop(0))
        heads.append(tuple(head))
        tails.append(tuple(tail))
    first = unit._replace(cols=tuple(heads))
    if not any(tails):
        return first, None
    return first, unit._replace(cols=tuple(tails), breaks=True,
                                joins=(False,) * len(tails))


def cut(units: list[Unit], size: float, style: Style,
        setting: Setting) -> list[list[Unit]]:
    """Units into slides at one size."""
    room = _body_height(setting)
    pages: list[list[Unit]] = []
    cur: list[Unit] = []
    queue = list(reversed(units))
    while queue:
        unit = queue.pop()
        if cur and (unit.breaks or _measure([*cur, unit], size, style,
                                            setting)[1] > room):
            pages.append(cur)
            cur = []
        if cur or _measure([unit], size, style, setting)[1] <= room:
            cur.append(unit)
            continue
        head, tail = _divide(unit, size, style, setting)
        cur = [head]
        if tail is not None:
            queue.append(tail)
    if cur:
        pages.append(cur)
    return pages


#: More slides than this and the room each has to spare is small: growing the
#: type to fill it is a long search for a point or two.
_FEW = 6


def _size_and_cut(units: list[Unit], style: Style, setting: Setting
                  ) -> tuple[float, list[list[Unit]]]:
    """One size for every slide of an item: the largest that needs no more
    slides than the starting size does."""
    pages = cut(units, setting.base, style, setting)
    size = setting.base
    if len(pages) <= _FEW or all(u.breaks for u in units):
        def good(at: float) -> list[list[Unit]] | None:
            again = cut(units, at, style, setting)
            if len(again) > len(pages):
                return None
            for page in again:
                _w, _h, turned, broken = _measure(page, at, style, setting)
                if broken or turned and setting.whole_lines:
                    return None
            return again
        lo, hi = int(setting.base), int(setting.most)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            again = good(mid)
            if again is None:
                hi = mid - 1
            else:
                lo, pages = mid, again
        size = float(lo)
    if style.step:
        size = max(_LEAST, min(_MOST, size * STEP ** style.step))
        pages = cut(units, size, style, setting)
    return size, pages


def make(units: list[Unit], style: Style, setting: Setting) -> list[Slide]:
    """The slides for units, all at one size and from one left edge."""
    if not units:
        return []
    if style.one_verse and units[0].refs:
        units = [u._replace(breaks=True) for u in units]
    size, pages = _size_and_cut(units, style, setting)
    widest = max(_measure(p, size, style, setting)[0] for p in pages)
    left = max(MARGIN, (style.width - widest) / 2)
    if len(units[0].cols) > 1 or setting.centred or setting.edge:
        left = setting.left
    return [Slide(units=p, size=size, style=style, setting=setting, left=left)
            for p in pages]


# ── Placing and drawing ──────────────────────────────────────────────────────

def _place(slide: Slide) -> list[Placed]:
    style, setting, size = slide.style, slide.setting, slide.size
    out = list(slide.heads)
    if not slide.units:
        return out + _feet(slide)
    columns = len(slide.units[0].cols)
    width = _column_width(style, setting, columns)
    height = _measure(slide.units, size, style, setting)[1]
    if setting.over and columns > 1:
        return out + _one_over_the_other(slide, width, height)
    near = _UNDER if setting.foot == 'near' and any(slide.foot) else 0.0
    y = top = setting.top + (0.0 if setting.high else max(
        0.0, (_body_height(setting) - height) / 2))
    if columns == 1:
        block = _set(_flow(slide.units, 0), size, width, style,
                     setting.centred, setting.apart)
        out += [_evened(p, slide.left, y, width, setting) for p in block.placed]
        if setting.rule:
            slide.accents.append((slide.left - 56, y + size * 0.12, 5,
                                  height - size * 0.2 + near))
        if setting.quoted:
            big = min(size, 130.0)      # or it would leave the slide
            mark = _layout('“', _font(style.family, big * 3.4,
                                      Pango.Weight.MEDIUM), big, 400)
            out.append(Placed(mark, slide.left - big * 1.9, y + big * 0.85,
                              accent=True))
    else:
        for unit in slide.units:
            cells = [_set(_flow([unit], c), size, width, style, False,
                          setting.apart) for c in range(columns)]
            for c, cell in enumerate(cells):
                x = setting.left + c * (width + _GUTTER)
                out += [_evened(p, x, y, width, setting)
                        for p in cell.placed]
            y += max(c.height for c in cells) + size * 0.35
        if setting.rule:
            slide.rules.append((setting.left + width + _GUTTER / 2 - 1,
                                top + size * 0.12, 2, height - size * 0.2))
    return out + _feet(slide, top + height + 14)


def _evened(p: Placed, left: float, top: float, width: float,
            setting: Setting) -> Placed:
    """A paragraph in its place; its lines of one length, if asked, and no
    word alone on the last of them in any case."""
    x = left + p.x
    count = p.layout.get_line_count()
    if setting.even and count > 1:
        full = p.layout.get_width() / Pango.SCALE
        lo, hi = int(full / 3), full
        while lo < hi:
            mid = (lo + hi) // 2
            p.layout.set_width(int(mid * Pango.SCALE))
            if p.layout.get_line_count() > count or _breaks_a_word(p.layout):
                lo = mid + 1
            else:
                hi = mid
        p.layout.set_width(int(hi * Pango.SCALE))
        if setting.centred:
            x += (width - hi) / 2
    elif count > 1:
        x += _give_the_last_word_company(p.layout, setting.centred)
    return Placed(p.layout, x, top + p.y)


def _give_the_last_word_company(layout: Pango.Layout, centred: bool) -> float:
    """Narrow a paragraph a little, if that brings a second word down to its
    last line and costs no line more. Returns how far that moves it."""
    text = layout.get_text().encode()
    full, count = layout.get_width(), layout.get_line_count()

    def alone() -> bool:
        last = layout.get_line_readonly(count - 1)
        return len(text[last.start_index:].split()) < 2
    if not alone():
        return 0.0
    for by in range(97, 69, -3):
        layout.set_width(full * by // 100)
        if layout.get_line_count() > count or _breaks_a_word(layout):
            break
        if not alone():
            return ((full - layout.get_width()) / 2 / Pango.SCALE
                    if centred else 0.0)
    layout.set_width(full)
    return 0.0


def _one_over_the_other(slide: Slide, width: float,
                        height: float) -> list[Placed]:
    """Two Bibles, each with its reference under it."""
    style, setting = slide.style, slide.setting
    out = []
    y = setting.top + max(0.0, (_body_height(setting) - height) / 2)
    for c in range(len(slide.units[0].cols)):
        block = _set(_flow(slide.units, c), slide.size, width, style, False)
        if c:
            slide.rules.append((setting.left, y + _BETWEEN / 2 - 4, width, 2))
            y += _BETWEEN
        out += [_evened(p, setting.left, y, width, setting)
                for p in block.placed]
        y += block.height
        out.append(_foot(slide.foot[c], setting.left, y + 6, width,
                         Pango.Alignment.LEFT))
        y += _UNDER
    return out


def _foot(text: str, x: float, y: float, width: float,
          align: Pango.Alignment, size: float = _FOOT) -> Placed:
    layout = _layout(html.escape(text), _font(_SANS, size, Pango.Weight.NORMAL),
                     size, width)
    layout.set_height(-1)
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_alignment(align)
    return Placed(layout, x, y, 0.72)


def _feet(slide: Slide, under: float = 0.0) -> list[Placed]:
    """The reference, the credit and a caption. `under` is where the words
    end, for a reference that stays by them."""
    out = []
    setting = slide.setting
    width = slide.style.width - setting.left - setting.right
    bottom = H - 48.0
    if slide.setting.notice:
        font = _font(_SANS, _NOTICE, Pango.Weight.NORMAL)
        note = _layout(html.escape(slide.setting.notice), font, _NOTICE,
                       width, centred=setting.centred or not slide.side)
        height = note.get_extents()[1].height / Pango.SCALE
        bottom = H - 24.0 - height
        out.append(Placed(note, setting.left, bottom, 0.72))
        bottom -= 6.0
    if slide.caption and not slide.until:
        cap = _layout(slide.caption, _font(slide.style.family, 44,
                                           Pango.Weight.MEDIUM), 44,
                      width, centred=True)
        cap.set_height(-1)
        cap.set_ellipsize(Pango.EllipsizeMode.END)
        out.append(Placed(cap, MARGIN, bottom - 2.5 * _FOOT - 34))
    feet = slide.foot
    middle = Pango.Alignment.CENTER if setting.centred or slide.image and (
        not slide.side) else Pango.Alignment.LEFT
    if setting.foot and any(feet):
        if setting.foot == 'near':
            out.append(_foot(feet[0], slide.left, under, width, middle,
                             38.0))
            return out
        named = _layout(html.escape(feet[0]), _font(
            slide.style.family, 60, Pango.Weight.BOLD), 60, width)
        named.set_height(-1)
        named.set_ellipsize(Pango.EllipsizeMode.END)
        out.append(Placed(named, setting.left, setting.top - 130))
        slide.rules.append((setting.left, setting.top - 36, width, 2))
        return out
    each = _column_width(slide.style, setting, max(1, len(feet)))
    for i, foot in enumerate(feet):
        if not foot:
            continue
        placed = _foot(foot, setting.left + i * (each + _GUTTER), 0,
                       each, middle if len(feet) > 1 or
                       middle == Pango.Alignment.CENTER
                       else Pango.Alignment.RIGHT)
        height = placed.layout.get_extents()[1].height / Pango.SCALE
        placed.y = bottom - height
        out.append(placed)
    return out


# ── Words with a place of their own ──────────────────────────────────────────

def fitted(markup: str, style: Style, width: float, tall: float, most: float,
           least: float = 40.0, centred: bool = False, bold: bool = False,
           alpha: float = 1.0) -> tuple[Placed, float] | None:
    """Words as large as a room lets them be, up to `most`, their place still
    to be given, and their height. None if they do not fit it."""
    start = min(most * STEP ** style.step, _MOST * 2)
    weight = (Pango.Weight.BOLD if bold or style.bold else Pango.Weight.MEDIUM)

    def at(size: float) -> tuple[Pango.Layout, float] | None:
        layout = _layout(markup, _font(style.family, size, weight), size,
                         width, centred)
        high = layout.get_extents()[1].height / Pango.SCALE
        return ((layout, high) if high <= tall and not _breaks_a_word(layout)
                else None)
    found = at(least)
    if found is None:
        return None
    lo, hi = least, max(least, start)
    while hi - lo > 2:                  # the largest that fits
        mid = (lo + hi) / 2
        larger = at(mid)
        if larger is None:
            hi = mid
        else:
            lo, found = mid, larger
    layout, high = found
    even = Setting(0, 0, centred=centred, even=True)
    return _evened(Placed(layout, 0, 0), 0, 0, width, even), high


def beside(wide: float, high: float, style: Style) -> float:
    """The width a picture at the side of a slide takes, edge and all. Never
    cropped: a tall one fills the height, a wide one stands free."""
    full = H * wide / high
    return full if full <= style.width / 2 else style.width * 0.46 + 60


# ── A countdown ──────────────────────────────────────────────────────────────

def time_left(until: str, now: datetime.datetime) -> str:
    """"4:59" to a time of day, and "0:00" once it has come. A time that went by
    less than four hours ago has come; one longer ago is tomorrow's."""
    hour, minute = map(int, until.split(':'))
    then = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    # Whole seconds, rounded up: 0:00 is not seen before the time.
    left = -int((now - then).total_seconds() // 1) % 86400
    if left > 20 * 3600:
        left = 0
    minutes, seconds = divmod(left, 60)
    hours, minutes = divmod(minutes, 60)
    return (f'{hours}:{minutes:02}:{seconds:02}' if hours
            else f'{minutes}:{seconds:02}')


def _count_down(slide: Slide, figures: str) -> list[Placed]:
    """The words, and the time left under them, each as large as it fits."""
    style, width = slide.style, slide.style.width - 2 * MARGIN
    step = STEP ** style.step

    def fitted(markup: str, size: float, tall: float) -> Pango.Layout:
        while True:
            made = _layout(markup, _font(style.family, size,
                                         Pango.Weight.MEDIUM), size, width,
                           centred=True)
            if size < 30 or made.get_extents()[1].height / Pango.SCALE <= tall:
                return made
            size *= 0.9
    out = []
    if slide.caption:
        words = fitted(slide.caption, 84 * step, H * 0.34)
        high = words.get_extents()[1].height / Pango.SCALE
        out.append(Placed(words, MARGIN, H * 0.42 - high))
    out.append(Placed(
        fitted(f'<span font_features="tnum=1,lnum=1">{figures}</span>',
               min(260 * step, 300), H * 0.42), MARGIN,
        H * (0.44 if slide.caption else 0.34)))
    return out


def _picture_place(slide: Slide, texture: Gdk.Texture
                   ) -> tuple[float, float, float, float]:
    """Where a picture goes: as large as the room over the words lets it."""
    if slide.side == 'behind':
        return _filling(slide, texture.get_width(), texture.get_height())
    if slide.side:
        return _at_the_side(slide, texture.get_width(), texture.get_height())
    foot = 40.0
    if any(slide.foot):
        foot = _FOOT_ROOM - 24
    if slide.caption:
        foot = _FOOT_ROOM + 56
    x, y, w, h = 60.0, 40.0, slide.style.width - 120.0, H - 40.0 - foot
    fit = min(w / texture.get_width(), h / texture.get_height())
    wide, high = texture.get_width() * fit, texture.get_height() * fit
    return x + (w - wide) / 2, y + (h - high) / 2, wide, high


def _at_the_side(slide: Slide, wide: float, high: float
                 ) -> tuple[float, float, float, float]:
    room = beside(wide, high, slide.style)
    full = room == H * wide / high
    w = room if full else room - 60
    h = w * high / wide
    x = 0.0 if full else 60.0
    if slide.side == 'right':
        x = slide.style.width - x - w
    return x, (H - h) / 2, w, h


_PARTS = {'top': 0.0, 'middle': 0.5, 'bottom': 1.0}


def small(path: str, wide: int, high: int) -> Any:
    """A picture made this small, to be measured; None for a damaged one."""
    from gi.repository import GdkPixbuf
    try:
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, wide, high, False)
    except GLib.Error:
        _log.warning('%s could not be read', path)
        return None


@functools.lru_cache(maxsize=32)
def _best_part(path: str, part: float) -> float:
    """How far down a picture to begin, to show only a `part` of its height:
    where the most is going on, sky and bare ground being plain. It counts
    for more in the upper half, as words may cover the foot. One that loses
    little is shown from its top, or somebody would lose their head."""
    if part > 0.6:
        return 0.0
    pix = small(path, 48, 96)
    if pix is None:
        return 0.0
    data, stride = pix.get_pixels(), pix.get_rowstride()
    step = pix.get_n_channels()
    grey = [[sum(data[y * stride + x * step + c] for c in range(3))
             for x in range(48)] for y in range(96)]
    busy = [sum(abs(row[x] - row[x + 1]) + abs(row[x] - under[x])
                for x in range(6, 42)) for row, under in zip(grey, grey[1:])]
    tall = max(2, round(96 * part))

    def seen(top: int) -> float:
        rows = busy[top:top + tall]
        half = len(rows) * 6 // 10
        return float(sum(rows[:half]) + 0.4 * sum(rows[half:])) \
            * (1.15 - 0.3 * top / 96)
    return max(range(96 - tall + 1), key=seen) / 96


def _filling(slide: Slide, wide: float, high: float
             ) -> tuple[float, float, float, float]:
    """The whole slide, the rest of the picture past its edges."""
    by = max(slide.style.width / wide, H / high)
    w, h = wide * by, high * by
    return ((slide.style.width - w) / 2,
            (H - h) * _PARTS[slide.shown] if slide.shown
            else -h * _best_part(slide.image, round(H / h, 3)), w, h)


@functools.lru_cache(maxsize=12)
def _texture(path: str) -> Gdk.Texture | None:
    try:
        return Gdk.Texture.new_from_filename(path)
    except GLib.Error:
        _log.exception('picture not drawn')
        return None


def _rgba(colour: str, alpha: float = 1.0) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(colour)
    c.alpha = alpha
    return c


def snapshot(slide: Slide | None, snap: Any, width: float, height: float,
             style: Style, blank: str = '') -> None:
    """Draw a slide into a space of any size. `blank` is 'black', or 'empty'
    for the page with no words on it."""
    ground = '#000000' if blank == 'black' else style.paper
    snap.append_color(_rgba(ground), Graphene.Rect().init(0, 0, width, height))
    if blank == 'empty' and style.wait:
        _draw_waiting(snap, width, height, style.wait)
    if slide is None or blank:
        return
    by = min(width / slide.style.width, height / H)
    snap.save()
    snap.translate(Graphene.Point().init(
        (width - slide.style.width * by) / 2, (height - H * by) / 2))
    snap.scale(by, by)
    if slide.side == 'behind':      # light words, though the page be light
        snap.append_color(_rgba(slide.style.paper), Graphene.Rect().init(
            0, 0, slide.style.width, H))
    texture = _texture(slide.image) if slide.image else None
    if texture is not None:
        whole = Graphene.Rect().init(0, 0, slide.style.width, H)
        snap.push_clip(whole)
        snap.append_scaled_texture(
            texture, Gsk.ScalingFilter.TRILINEAR,
            Graphene.Rect().init(*_picture_place(slide, texture)))
        if slide.veil:
            stops = []
            for down, dark in slide.veil:
                stop = Gsk.ColorStop()
                stop.offset, stop.color = down, _rgba(_VEIL, dark)
                stops.append(stop)
            snap.append_linear_gradient(
                whole, Graphene.Point().init(0, 0),
                Graphene.Point().init(0, H), stops)
        snap.pop()
    counting = (_count_down(slide, time_left(slide.until,
                                             datetime.datetime.now()))
                if slide.until else [])
    placed = [*slide.placed(), *counting]
    ink = slide.style.ink       # words on a picture have their own
    for x, y, w, h in slide.rules:
        snap.append_color(_rgba(ink, 0.25),
                          Graphene.Rect().init(x, y, w, h))
    for x, y, w, h in slide.accents:
        snap.append_color(_rgba(slide.style.accent),
                          Graphene.Rect().init(x, y, w, h))
    for p in placed:
        snap.save()
        snap.translate(Graphene.Point().init(p.x, p.y))
        snap.append_layout(p.layout, _rgba(
            slide.style.accent if p.accent else ink, p.alpha))
        snap.restore()
    snap.restore()


def _draw_waiting(snap: Any, width: float, height: float, path: str) -> None:
    """The church's own picture, whole. A small one is not blown up to fill
    the screen: a mark of 200 pixels would be a blur."""
    texture = _texture(path)
    if texture is None:
        return
    wide, high = texture.get_width(), texture.get_height()
    by = min(width / wide, height / high, 2 * height / H)
    snap.append_scaled_texture(
        texture, Gsk.ScalingFilter.TRILINEAR, Graphene.Rect().init(
            (width - wide * by) / 2, (height - high * by) / 2,
            wide * by, high * by))


def pdf(made: list[Slide]) -> bytes:
    """Slides as a file any computer can show, a page to each."""
    out = io.BytesIO()
    file = cairo.PDFSurface(out, 960, H / 2)
    # Kept until the file is finished: pycairo reaches for a picture's surface
    # as its JPEG is let go, and one already freed took the app down.
    held = []
    for slide in made:
        file.set_size(slide.style.width / 2, H / 2)
        page = cairo.Context(file)
        page.scale(0.5, 0.5)
        held.append(_paint(page, slide, slide.until))
        page.show_page()
    file.finish()
    return out.getvalue()


def png(slide: Slide, wide: int, figures: str = '') -> bytes:
    """A slide as a picture, `figures` being what a countdown says."""
    by = wide / slide.style.width
    made = cairo.ImageSurface(cairo.FORMAT_RGB24, wide, round(H * by))
    page = cairo.Context(made)
    page.scale(by, by)
    _paint(page, slide, figures)
    out = io.BytesIO()
    made.write_to_png(out)
    return out.getvalue()


def _paint(page: Any, slide: Slide, figures: str) -> cairo.Surface | None:
    """Paint a slide; returns its picture's surface, for `pdf` to keep."""
    ground, ink = _rgba(slide.style.paper), _rgba(slide.style.ink)
    page.set_source_rgb(ground.red, ground.green, ground.blue)
    page.paint()
    picture = _paint_picture(page, slide) if slide.image else None
    counting = _count_down(slide, figures) if slide.until else []
    placed = [*slide.placed(), *counting]
    accent = _rgba(slide.style.accent)
    for rules, c, alpha in ((slide.rules, ink, 0.25),
                            (slide.accents, accent, 1.0)):
        page.set_source_rgba(c.red, c.green, c.blue, alpha)
        for x, y, w, h in rules:
            page.rectangle(x, y, w, h)
            page.fill()
    for p in placed:
        page.move_to(p.x, p.y)
        c = accent if p.accent else ink
        page.set_source_rgba(c.red, c.green, c.blue, p.alpha)
        PangoCairo.show_layout(page, p.layout)
    return picture


def _paint_picture(page: Any, slide: Slide) -> cairo.Surface | None:
    texture = _texture(slide.image)
    if texture is None:
        return None
    data, stride = Gdk.TextureDownloader.new(texture).download_bytes()
    drawn = cairo.ImageSurface.create_for_data(
        bytearray(data.get_data()), cairo.FORMAT_ARGB32, texture.get_width(),
        texture.get_height(), stride)
    with open(slide.image, 'rb') as f:
        kept = f.read()
    if kept.startswith(b'\xff\xd8'):    # a JPEG goes in as it is, and small
        drawn.set_mime_data(cairo.MIME_TYPE_JPEG, kept)
    x, y, wide, high = _picture_place(slide, texture)
    page.save()
    page.rectangle(0, 0, slide.style.width, H)
    page.clip()
    page.save()
    page.translate(x, y)
    page.scale(wide / texture.get_width(), high / texture.get_height())
    page.set_source_surface(drawn, 0, 0)
    page.paint()
    page.restore()
    if slide.veil:
        veil, c = cairo.LinearGradient(0, 0, 0, H), _rgba(_VEIL)
        for down, dark in slide.veil:
            veil.add_color_stop_rgba(down, c.red, c.green, c.blue, dark)
        page.set_source(veil)
        page.paint()
    page.restore()
    return drawn
