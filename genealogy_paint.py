"""genealogy_paint.py — a genealogy plate, painted with Cairo and Pango.

The screen and the printed page both come through `paint`, so what prints is
what was on the screen. No widget here and no display needed: a tool or a test
can measure and paint with the same type the app does.
"""

from __future__ import annotations

import cairo
import gi
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Pango, PangoCairo  # noqa: E402

import genealogy_bridge as gb                # noqa: E402
import genealogy_layout as gl                # noqa: E402
from genealogy_svg import PALETTE            # noqa: E402
from i18n import _                           # noqa: E402
from page_markup import curl_quotes          # noqa: E402

SANS = 'Adwaita Sans, Inter, sans-serif'
#: A family LIST, and it has to start where the rest of the app starts.
#: Newsreader carries no Cyrillic, so a bare 'Newsreader' would send every
#: Russian name to whatever fontconfig picks for an unknown family. Noto Serif
#: is second because it ships with the app and covers Cyrillic. Same chain as
#: verse_card, passage_print and data/style.css, guarded by
#: tests/test_verse_card.py.
SERIF = 'Newsreader, Noto Serif, Source Serif 4, Charter, Georgia, serif'

_WEIGHT = {'normal': Pango.Weight.NORMAL, 'medium': Pango.Weight.MEDIUM,
           'semibold': Pango.Weight.SEMIBOLD, 'bold': Pango.Weight.BOLD}
_fonts: dict[gl.Face, Pango.FontDescription] = {}
_widths: dict[tuple[str, gl.Face], float] = {}
_context: Pango.Context | None = None


def _exact(context: Pango.Context) -> None:
    """Letters at their true widths. Fitted to whole pixels, a line painted
    small came out wider than it was measured, and ran past the paper."""
    context.set_round_glyph_positions(False)
    options = cairo.FontOptions()
    options.set_hint_metrics(cairo.HINT_METRICS_OFF)
    options.set_hint_style(cairo.HINT_STYLE_NONE)
    PangoCairo.context_set_font_options(context, options)


def _layout(text: str, face: gl.Face, cr=None) -> Pango.Layout:
    """Type at an absolute pixel size, whatever the desktop's text scaling.

    The plate is planned in pixels and painted through one scale, which
    carries the text scaling with everything else. Taking it from the font
    resolution instead grew the letters inside rows that stayed put."""
    global _context
    if cr is not None:
        lay = PangoCairo.create_layout(cr)
        _exact(lay.get_context())
    else:
        if _context is None:
            _context = PangoCairo.FontMap.get_default().create_context()
            _exact(_context)
        lay = Pango.Layout.new(_context)
    fd = _fonts.get(face)
    if fd is None:
        fd = Pango.FontDescription.from_string(SERIF if face.serif else SANS)
        fd.set_absolute_size(face.size * Pango.SCALE)
        fd.set_weight(_WEIGHT[face.weight])
        if face.italic:
            fd.set_style(Pango.Style.ITALIC)
        # Newsreader draws small type wider. Left to follow the painted size,
        # a scaled chart had other widths than the ones it was planned with.
        fd.set_variations('opsz=%g' % face.size)
        _fonts[face] = fd
    lay.set_font_description(fd)
    lay.set_text(curl_quotes(text), -1)
    return lay


def measure(text: str, face: gl.Face) -> float:
    """The layout's `Measure`. Cached: one rebuild asks for each word of a
    wrapped note, and a window drag rebuilds at every step."""
    key = (text, face)
    got = _widths.get(key)
    if got is None:
        got = _widths[key] = _layout(text, face).get_size().width / Pango.SCALE
    return got


def rgb(role: str, dark: bool) -> tuple[float, float, float]:
    h = PALETTE[role][1 if dark else 0]
    return (int(h[1:3], 16) / 255, int(h[3:5], 16) / 255,
            int(h[5:7], 16) / 255)


def rounded(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -1.5708, 0)
    cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
    cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    cr.arc(x + r, y + r, r, 3.1416, 4.7124)
    cr.close_path()


def _text(cr, p: gl.Prim, x: float, baseline: float, anchor: str) -> None:
    lay = _layout(p.text, p.face, cr)
    w = lay.get_size().width / Pango.SCALE
    x -= {'start': 0, 'middle': w / 2, 'end': w}[anchor]
    cr.move_to(x, baseline - lay.get_baseline() / Pango.SCALE)
    PangoCairo.show_layout(cr, lay)


def _hatch(cr, p: gl.Prim) -> None:
    """Enoch's bar. He does not die, and a bar that ended like the others
    would say he did."""
    cr.save()
    rounded(cr, p.x, p.y, p.w, p.h, p.r)
    cr.clip()
    cr.set_line_width(3)
    x = p.x - p.h
    while x < p.x + p.w + p.h:
        cr.move_to(x, p.y + p.h)
        cr.line_to(x + p.h, p.y)
        cr.stroke()
        x += 6
    cr.restore()


def paint(cr, plate: gl.Plate, dark: bool,
          paper: tuple[float, float, float] | None = None) -> None:
    """Draw the plate with its corner at 0,0. A hollow dot is cut through to
    the page under it, or filled with `paper` where there is no cutting: a
    printer lays ink down and cannot take it up."""
    cr.set_line_cap(1)          # cairo.LINE_CAP_ROUND
    cr.set_line_join(1)         # cairo.LINE_JOIN_ROUND
    for p in plate.prims:
        r, g, b = rgb(p.role, dark)
        cr.set_source_rgb(r, g, b)
        if p.kind in ('line', 'curve'):
            cr.set_line_width(p.w)
            cr.set_dash(list(p.dash))
            cr.move_to(*p.points[0])
            if p.kind == 'curve':
                (ax, ay), (bx, by), (x, y) = p.points[1:]
                cr.curve_to(ax, ay, bx, by, x, y)
            else:
                for pt in p.points[1:]:
                    cr.line_to(*pt)
            cr.stroke()
            cr.set_dash([])
        elif p.kind == 'dot':
            cr.new_sub_path()
            cr.arc(p.x, p.y, p.r, 0, 6.2832)
            if p.w:
                if paper:
                    cr.set_source_rgb(*paper)
                    cr.fill_preserve()
                else:
                    cr.save()
                    cr.set_operator(0)          # cairo.OPERATOR_CLEAR
                    cr.fill_preserve()
                    cr.restore()
                cr.set_source_rgb(r, g, b)
                cr.set_line_width(p.w)
                cr.stroke()
            else:
                cr.fill()
        elif p.kind == 'text':
            _text(cr, p, p.x, p.y, p.anchor)
        elif p.role == 'hatch-life':
            _hatch(cr, p)
        else:
            rounded(cr, p.x, p.y, p.w, p.h, p.r)
            if p.role == 'life':
                cr.set_source_rgba(r, g, b, 0.55)
            if p.role in ('life-open', 'chip-off'):
                cr.set_line_width(1.2)
                cr.stroke()
            else:
                cr.fill()
            if p.kind == 'chip':
                cr.set_source_rgb(*(rgb('paper', dark) if p.role == 'chip-on'
                                    else (r, g, b)))
                _text(cr, p, p.x + p.w / 2, p.y + p.h / 2 + p.face.size * 0.36,
                      'middle')


def paint_sheet(cr, cid: str, tradition: str, width: float,
                height: float) -> None:
    """One chart on one sheet of paper: its name, the text it draws, and the
    drawing in whichever shape fills the sheet best."""
    head = 58.0
    plates = [gl.build(cid, measure, w, tradition) for w in
              (380.0, 560.0, 760.0, 1000.0)]

    def fit(p: gl.Plate) -> float:
        return min(width / p.width, (height - head) / p.height, 1.0)

    plate = max(plates, key=fit)
    c = gb.chart(cid)
    white = (1.0, 1.0, 1.0)
    if c is not None:
        cr.set_source_rgb(*rgb('ink', False))
        _text(cr, gl.Prim('text', text=_(c['title']), face=gl.LEAD), 0, 18,
              'start')
        cr.set_source_rgb(*rgb('dim', False))
        _text(cr, gl.Prim('text', text=gb.passages(c), face=gl.REF), 0, 36,
              'start')
    # A button for the other text is no use on paper.
    plate.prims = [p for p in plate.prims if p.role != 'chip-off']
    cr.translate(0, head)
    cr.scale(fit(plate), fit(plate))
    paint(cr, plate, False, white)
