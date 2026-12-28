"""The layouts an item of an order can have, and the slides each makes.

A layout is one word kept with the item. The item's own words stay as they
were written, so another layout can be tried on them and the first put back:
the first line is the title, the heading or the number, and the rest is what
goes with it. Words that do not fit a layout are shown without it.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, NamedTuple

import slides
from i18n import _
from slides import GAP, H, MARGIN, Line, Placed, Setting, Slide, Style, Unit

Item = dict[str, Any]

_WHO_RE = re.compile(r'^\s*(?:—|–|--)\s*(?=\S)')
_QUOTES = '“”"„«»'


class Layout(NamedTuple):
    key: str
    name: str


def of(item: Item) -> list[Layout]:
    """The layouts an item can have, the first the one it has unasked."""
    kind = item['kind']
    if kind == 'text':
        return [Layout('', _('Simple')), Layout('title', _('Title slide')),
                Layout('section', _('Section')),
                Layout('point', _('One point')),
                Layout('body', _('Heading and text')),
                Layout('columns', _('Two columns')),
                Layout('number', _('Large number')),
                Layout('quote', _('Quotation'))]
    if kind == 'bible':
        return [Layout('left', _('Left')), Layout('centred', _('Centred')),
                Layout('top', _('Reference first')),
                Layout('beside', _('Side by side')),
                Layout('over', _('One over the other')),
                Layout('picture', _('With a picture')),
                Layout('point', _('Point and verse'))]
    if kind in ('hymn', 'song'):
        return [Layout('', _('Centred')),
                Layout('pair', _('Two verses'))]
    if kind == 'picture':
        return [Layout('', _('Picture')), Layout('left', _('Picture left')),
                Layout('right', _('Picture right'))]
    return []


def now(item: Item) -> str:
    """The key of the layout an item has, as `of` lists them."""
    layout = str(item.get('layout', ''))
    if item['kind'] == 'bible' and not layout:
        return 'beside' if item['second'] else 'left'
    return layout


def two_bibles(item: Item) -> bool:
    """Whether an item shows its second Bible."""
    return bool(item['second']) and item.get('layout', '') in ('', 'over')


def given(item: Item, key: str) -> Item:
    """The item with a layout. A passage's two plain ones need no word: it is
    in two columns if it has a second Bible."""
    if item['kind'] == 'bible' and key == (
            'beside' if item['second'] else 'left'):
        key = ''
    out = {k: v for k, v in item.items() if k != 'layout'}
    return {**out, 'layout': key} if key else out


# ── Words of one's own ───────────────────────────────────────────────────────

def who_said(lines: list[str]) -> tuple[list[str], str]:
    """A quotation's lines, and the last one if it says whose they are."""
    if len(lines) > 1 and _WHO_RE.match(lines[-1]):
        return lines[:-1], _WHO_RE.sub('', lines[-1]).strip()
    return lines, ''


def halves(groups: list[list[str]]) -> tuple[str, list[str], list[str]]:
    """The heading and two columns: a blank line parts them, or else the
    lines are shared out."""
    head, *first = groups[0]
    if len(groups) > 1:
        return head, first, [line for g in groups[1:] for line in g]
    middle = (len(first) + 1) // 2
    return head, first[:middle], first[middle:]


def text(layout: str, groups: list[list[str]], style: Style) -> list[Slide]:
    """Slides for words of one's own; [] when they do not fit the layout."""
    if layout == 'columns':
        return _columns(*halves(groups), style)
    out: list[Slide] = []
    for lines in groups:
        made = _TEXT[layout](lines, style)
        if not made:
            return []
        out += made
    return out


def _marked(lines: list[str]) -> tuple[Line, ...]:
    from slide_items import _marked as mark
    return tuple(map(mark, lines))


def _head(line: str) -> str:
    """A first line, set large already: its own "# " says nothing more."""
    from slide_items import _HEADING_RE
    return _marked([_HEADING_RE.sub('', line.strip())])[0].markup


def _joined(lines: list[str]) -> str:
    return '\n'.join(line.markup for line in _marked(lines))


def _still(heads: list[Placed], style: Style, label: str) -> Slide:
    """A slide of words that all have their own place."""
    return Slide(units=[], size=0, style=style, setting=Setting(0, 0),
                 heads=tuple(heads), label=label)


def _at(placed: Placed, x: float, y: float, alpha: float = 1.0) -> Placed:
    return Placed(placed.layout, placed.x + x, placed.y + y, alpha)


def _stacked(big: float, small: float, gap: float, rule: bool
             ) -> Any:
    """A layout with a large line in the middle and smaller words under it."""
    def make(lines: list[str], style: Style) -> list[Slide]:
        room = style.width - 2 * MARGIN
        top = slides.fitted(_head(lines[0]), style, room, 520, big,
                            centred=True)
        rest = lines[1:]
        low = slides.fitted(_joined(rest), style, room - 160, 300, small,
                            centred=True) if rest else None
        if top is None or rest and low is None:
            return []
        high = top[1] + (gap + low[1] if low else 0)
        y = (H - high) / 2
        heads = [_at(top[0], MARGIN, y)]
        if low:
            heads.append(_at(low[0], MARGIN + 80, y + top[1] + gap, 0.8))
        slide = _still(heads, style, slides.plain(_head(lines[0])))
        if low and rule:
            slide.rules.append((style.width / 2 - 60, y + top[1] + gap / 2 - 1,
                                120, 3))
        return [slide]
    return make


def _section(lines: list[str], style: Style) -> list[Slide]:
    room = style.width - 2 * MARGIN
    top = slides.fitted(_head(lines[0]), style, room, 560, 170)
    rest = lines[1:]
    low = slides.fitted(_joined(rest), style, room, 200, 56) if rest else None
    if top is None or rest and low is None:
        return []
    y = H - 120 - top[1] - (16 + low[1] if low else 0)
    heads = [_at(top[0], MARGIN, y)]
    if low:
        heads.append(_at(low[0], MARGIN, y + top[1] + 16, 0.8))
    slide = _still(heads, style, slides.plain(_head(lines[0])))
    slide.rules.append((MARGIN, y - 40, 150, 4))
    return [slide]


def _point(lines: list[str], style: Style) -> list[Slide]:
    side = style.width * 0.1
    made = slides.make([Unit((_marked(lines),))], style, Setting(
        84, 150, centred=True, even=True, left=side, right=side, bottom=84))
    for s in made:
        s.label = slides.plain(_head(lines[0]))
    return made


def heading(markup: str, style: Style) -> tuple[Placed, float] | None:
    """A heading in its place, and where the words under it begin."""
    made = slides.fitted(markup, style, style.width - 2 * MARGIN, 280, 92,
                         bold=True)
    if made is None:
        return None
    return _at(made[0], MARGIN, 96), 96 + made[1] + 34


def _under(head: str, units: list[Unit], style: Style, setting: Setting
           ) -> list[Slide]:
    """Words under a heading, which every slide they take has."""
    set_ = heading(_head(head), style)
    if set_ is None:
        return []
    setting = replace(setting, top=set_[1], bottom=84, high=True, edge=True)
    made = slides.make(units, style, setting) or [
        Slide(units=[], size=0, style=style, setting=setting)]
    for s in made:
        s.heads, s.label = (set_[0],), slides.plain(_head(head))
    return made


def _body(lines: list[str], style: Style) -> list[Slide]:
    units = [Unit((_marked(lines[1:]),))] if lines[1:] else []
    return _under(lines[0], units, style, Setting(64, 88))


def _columns(head: str, one: list[str], two: list[str], style: Style
             ) -> list[Slide]:
    units = ([Unit((_marked(one), _marked(two)), joins=(False, False))]
             if one or two else [])
    return _under(head, units, style, Setting(56, 80, rule=True))


def _quote(lines: list[str], style: Style) -> list[Slide]:
    said, who = who_said(lines)
    # The large mark beside the words is their quotation mark.
    marked = [line.strip().strip(_QUOTES) if len(said) == 1 else line
              for line in said]
    made = slides.make([Unit((_marked(marked),))], style, Setting(
        64, 100, left=300, right=230, edge=True, even=True, quoted=True,
        foot='near'))
    for s in made:
        s.label = slides.plain(_marked(said)[0].markup)
        s.foot = (who,)
    return made


_TEXT = {
    'title': _stacked(150, 60, 76, True), 'section': _section,
    'point': _point, 'body': _body, 'number': _stacked(360, 72, 8, False),
    'quote': _quote,
}


# ── Passages ─────────────────────────────────────────────────────────────────

def passage(item: Item, style: Style, path: str, columns: int
            ) -> tuple[Setting, dict[str, Any]] | None:
    """How a passage is set, and what its slides have besides. None for the
    plain ways, and for a picture that is not to be had."""
    layout = item.get('layout', '')
    if layout == 'over' and columns > 1:
        return Setting(56, 88, over=True, edge=True, bottom=84), {}
    if layout == 'centred':
        side = style.width * 0.09
        return Setting(72, 108, centred=True, even=True, left=side,
                       right=side, foot='near'), {}
    if layout == 'top':
        return Setting(72, 108, edge=True, top=250, bottom=84,
                       foot='top'), {}
    if layout == 'point' and item.get('point'):
        head = heading(_head(item['point']), style)
        if head is not None:
            return Setting(62, 92, left=MARGIN + 56, edge=True, rule=True,
                           top=head[1], bottom=120, foot='near'), {
                               'heads': (head[0],)}
    if layout == 'picture':
        size = _size(path)
        if size:
            return _by_picture(size, 'left', style, item.get('credit', ''),
                               Setting(54, 92, foot='near')), {
                                   'image': path, 'side': 'left'}
    return None


def _size(path: str) -> tuple[int, int] | None:
    from gi.repository import GdkPixbuf
    kind, wide, high = GdkPixbuf.Pixbuf.get_file_info(path)
    return (wide, high) if kind is not None and wide and high else None


def _by_picture(size: tuple[int, int], side: str, style: Style, credit: str,
                setting: Setting) -> Setting:
    """The room for words that a picture at the side leaves."""
    taken = slides.beside(*size, style) + 90
    left, right = ((taken, 100.0) if side == 'left' else (MARGIN, taken))
    return replace(setting, left=left, right=right, edge=True, notice=credit)


# ── Pictures, hymns and songs ────────────────────────────────────────────────

def picture(item: Item, style: Style, path: str) -> list[Slide]:
    """A picture with its words beside it: a heading, and what follows."""
    size = _size(path)
    if size is None:
        return []
    lines = [x for x in (item['caption'] or item['title']).splitlines()
             if x.strip()]
    side = item['layout']
    setting = _by_picture(size, side, style, item['credit'],
                          Setting(54, 72, bottom=100))
    words: tuple[Line, ...] = ()
    if lines:
        words = (Line(f'<span size="150%" weight="bold">{_head(lines[0])}'
                      '</span>'),)
        if lines[1:]:
            words += (Line('', GAP), *_marked(lines[1:]))
    made = slides.make([Unit((words,))], style, setting) if words else [
        Slide(units=[], size=0, style=style, setting=setting)]
    for s in made:
        s.image, s.side = path, side
        s.label = slides.plain(_head(lines[0])) if lines else ''
    return made


def sung(units: list[Unit], style: Style, notice: str) -> list[Slide]:
    """Verses two to a slide, one under the other. Two long ones, which would
    not fit so, go side by side. One over has a slide to itself."""
    under, across = [], []
    for a, b in zip(units[::2], [*units[1::2], None]):
        if b is None:
            under.append(a)
            across.append(a)
            continue
        both = a._replace(
            name=a.name if a.name == b.name else f'{a.name} · {b.name}',
            also=b.number)
        under.append(both._replace(
            cols=((*a.cols[0], Line('', GAP), *b.cols[0]),)))
        across.append(both._replace(cols=(a.cols[0], b.cols[0]),
                                    joins=(False, False)))
    setting = Setting(50, 92, centred=True, whole_lines=True, notice=notice)
    made = slides.make(under, style, setting)
    if len(made) == len(under):
        return made
    return slides.make(across, style, replace(
        setting, base=44, most=72, left=80, right=80))
