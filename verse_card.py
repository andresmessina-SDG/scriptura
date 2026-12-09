"""A verse as an image: type on the app's own paper, and nothing else.

The one place this app could cheapen itself, so the rules are the house law
taken literally — no photographs, no gradients, no sunsets, no script faces,
no accent colour of its own. The one colour is the reading view's gold on
the first letter; the words of Christ stay in ink, so every card is one ink
and one gold. The card is the reading surface, framed. What makes it look
like Scriptura rather than like every other Bible app is that it is set in the
same bundled serif the app reads with, on the same paper.

Drawn with cairo and Pango rather than by snapshotting a widget. That was a
measurement, not a preference: this path needs no display server at all, so a
card renders the same on a machine with no compositor, in a test, or from a
headless build. The widget path needs a window that has actually been mapped,
and offscreen surfaces in this codebase have already proved unreliable for
dialogs and popovers. A cairo surface is also genuinely CAIRO, which sidesteps
the GPU glyph-clip the app works around elsewhere.

Rendered from DATA — the verse text and an appearance — never from the live
reading pane, so exporting a card can never disturb the scroll invariant.
"""
from __future__ import annotations

import io
import os

import cairo
import gi
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Pango, PangoCairo

from i18n import N_

#: The papers a card may be cast on: the app's own light tones. A reader in
#: night mode still gets a warm card — a black square is a poor thing to send
#: someone — but the one nearest their own paper is what opens.
CARD_PAPERS: list[tuple[str, str]] = [
    (N_('Paper'), '#f7f4ee'),
    (N_('White'), '#fbfbfb'),
    (N_('Sepia'), '#f8f1e3'),
    (N_('Green'), '#dce8d0'),
]

#: Shapes offered, in the order they are offered. Wide is here by Andres's
#: call (2026-07-26) against the research doc's lean, and it is the one that
#: needed its own tuning — see `_metrics`.
SHAPES: dict[str, tuple[int, int]] = {
    'square': (1080, 1080),
    'portrait': (1080, 1350),
    'wide': (1920, 1080),
}

#: The reading serif and the label sans — the app's two voices, and the
#: clutter threshold is three.
#: A family LIST, not one family: Pango falls through it per-glyph, and
#: Newsreader carries no Cyrillic — a bare 'Newsreader' sends Russian to
#: whatever fontconfig picks, which here is a SANS face. Noto Serif comes
#: second because it is BUNDLED and covers Cyrillic: every Russian glyph
#: lands there, on every machine, instead of on whichever serif the machine
#: happens to own — Georgia here, DejaVu Serif on a host without it, three
#: different Russian faces for three readers. The rest are Latin stand-ins
#: for a run with no bundled fonts. The chain matches data/style.css so the
#: card and the page set in the same serif.
SERIF = 'Newsreader, Noto Serif, Source Serif 4, Charter, Georgia, serif'
SANS = 'Roboto'

#: The share of the card's height the verse may fill.
VERSE_SHARE = 0.52

#: The smallest verse size worth sending, as a share of the card's short
#: side. Most cards are read on a phone at about 400px wide, where 32px of a
#: 1080px card is 12px: below that a passage is a grey block, not a quotation.
READABLE = 0.03


def _rgb(hex_colour: str) -> tuple[float, float, float]:
    h = hex_colour.lstrip('#')
    if len(h) != 6:
        raise ValueError(f'expected 6 hex digits, got {hex_colour!r}')
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore


def nearest_paper(surface: str | None) -> str:
    """The card paper closest to the reader's own.

    A dark reading paper gets the default warm one rather than a nearest.
    Measured, because the obvious implementation is wrong: by plain RGB
    distance the slate #1e1e1e comes out closest to the GREEN paper, that
    being merely the darkest of the four, and a night reader would have got a
    green card for no reason they could name. There is no near neighbour to a
    dark paper in a set of light ones, and pretending otherwise picks by an
    accident of arithmetic.
    """
    if not surface:
        return CARD_PAPERS[0][1]
    try:
        want = _rgb(surface)
    except (ValueError, IndexError):
        return CARD_PAPERS[0][1]
    from pane import is_dark_paper          # lazy: pane is heavy
    if is_dark_paper(surface):
        return CARD_PAPERS[0][1]
    return min((p for _name, p in CARD_PAPERS),
               key=lambda p: sum((a - b) ** 2 for a, b in zip(_rgb(p), want)))


def _metrics(width: int, height: int) -> tuple[int, int]:
    """Margin and text-column width for a shape.

    Both keyed to the SHORTER side, so a 16:9 card does not get a margin
    proportional to its width and a text box squashed between two voids. The
    column is capped as well: a line of type running the whole width of a
    wide card is a line nobody can read back to the start of.
    """
    margin = int(min(width, height) * 0.11)
    return margin, min(width - margin * 2, int(width * 0.66)
                       if width > height else width - margin * 2)


def _layout(ctx, text, family, px, width, *, align=Pango.Alignment.CENTER,
            tracking=0, markup=False, weight=None):
    layout = PangoCairo.create_layout(ctx)
    desc = Pango.FontDescription()
    desc.set_family(family)
    desc.set_absolute_size(px * Pango.SCALE)
    if weight is not None:
        desc.set_weight(weight)
    layout.set_font_description(desc)
    layout.set_width(width * Pango.SCALE)
    layout.set_alignment(align)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    if tracking:
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_letter_spacing_new(int(tracking) * Pango.SCALE))
        layout.set_attributes(attrs)
    if markup:
        layout.set_markup(text, -1)
    else:
        layout.set_text(text, -1)
    return layout


def _fit(ctx, text, width, max_height, start, floor=16):
    """The largest size at which the verse still fits its box.

    The card is a fixed export size, so the type answers to the text rather
    than the other way round: a long passage simply sets smaller. Searching
    rather than solving, because Pango's wrapping is what decides the height
    and it is cheaper to ask it than to model it. The search halves the
    range: stepping down 2px at a time took 25 layouts of Psalm 119, about
    500ms on the main thread when copied, where halving takes six.

    There is a floor, and past it the type stops shrinking. The sheet cuts a
    passage at whole verses well before it (see `shown_count`), so the floor
    is a last guard for one verse too long to fit. Text that reaches the floor
    and still does not fit is ellipsized rather than
    allowed to overflow: the layout is centred on the card, so text taller
    than the box ran off BOTH edges and was silently clipped mid-word (a
    60-verse selection set 1080px of type into a 1080px card; a whole Psalm
    119 set 3168px). An ellipsis at least says there is more.
    """
    start = max(start, floor)
    layout = _layout(ctx, text, SERIF, start, width, markup=True)
    if layout.get_pixel_size().height <= max_height:
        return layout
    desc = layout.get_font_description().copy()

    def fits(px):
        desc.set_absolute_size(px * Pango.SCALE)
        layout.set_font_description(desc)
        return layout.get_pixel_size().height <= max_height

    if start == floor or not fits(floor):
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_height(int(max_height) * Pango.SCALE)
        return layout
    low, high = floor, start             # low fits, high does not
    while high - low > 1:
        mid = (low + high) // 2
        if fits(mid):
            low = mid
        else:
            high = mid
    desc.set_absolute_size(low * Pango.SCALE)
    layout.set_font_description(desc)
    return layout


def _balanced(layout, width):
    """The narrowest width that keeps the layout's line count.

    Centred type shows a lone last word far more than a page does (John 3:16
    ended on "Son." by itself). Narrowing the box until one more line would
    appear evens the lines out without changing the size or the height.
    """
    lines = layout.get_line_count()
    if lines < 2 or layout.is_ellipsized():
        return width
    low, high = width // 2, width         # high keeps the count
    while high - low > 4:
        mid = (low + high) // 2
        layout.set_width(mid * Pango.SCALE)
        if layout.get_line_count() == lines:
            high = mid
        else:
            low = mid
    layout.set_width(high * Pango.SCALE)
    return high


def _extras(ctx, width, height, heading, original):
    """The label above the verse and the original-language line below it.

    (heading layout, original layout, height they take from the verse's
    box), either layout None when absent. The label is the structural voice,
    sans and quiet, as the kicker over a title in Scripture in Stone; the
    original is read, so it is serif, smaller and quieter than the verse.
    """
    short = min(width, height)
    _margin, column = _metrics(width, height)
    used = 0
    head = orig = None
    if heading:
        px = int(short * 0.026)
        head = _layout(ctx, heading, SANS, px, column, tracking=px * 0.04,
                       weight=Pango.Weight.SEMIBOLD)
        used += head.get_pixel_size().height + _label_gap(height)
    if original:
        orig = _layout(ctx, original, SERIF, int(short * 0.036), column)
        used += orig.get_pixel_size().height + _label_gap(height)
    return head, orig, used


def _label_gap(height):
    return int(height * 0.03)


def shown_count(texts: list[str], shape: str = 'square',
                heading: str | None = None,
                original: str | None = None) -> int:
    """How many of `texts`, from the first, fit a card at a readable size.

    A passage that only fits by shrinking past `READABLE` is cut at a whole
    verse instead, so the card can cite exactly the words it carries. Before
    this the type shrank to 16px and then ended in an ellipsis, under a
    citation that still claimed the whole passage. At least one: a single
    verse too long to fit is still the reader's choice of verse.
    """
    if not texts:
        return 0
    width, height = SHAPES.get(shape, SHAPES['square'])
    _margin, column = _metrics(width, height)
    px = int(min(width, height) * READABLE)
    ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24, 1, 1))
    room = height * VERSE_SHARE - _extras(ctx, width, height, heading,
                                          original)[2]

    layout = _layout(ctx, '', SERIF, px, column, markup=True)

    def fits(n):
        layout.set_markup(' '.join(texts[:n]).strip(), -1)
        return layout.get_pixel_size().height <= room

    if fits(len(texts)):
        return len(texts)
    low, high = 1, len(texts)            # high does not fit
    while high - low > 1:
        mid = (low + high) // 2
        if fits(mid):
            low = mid
        else:
            high = mid
    return low


def render(path: str, **card) -> str:
    """Draw the card (see `_draw` for its fields) and write it to `path`
    as a PNG atomically."""
    surface = _draw(**card)
    tmp = path + '.tmp'
    try:
        surface.write_to_png(tmp)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def render_bytes(**card) -> bytes:
    """The same card as PNG bytes, for the clipboard — no file involved.

    A card is more often pasted than filed, and going through the disk to do
    it would leave a stray PNG behind for every paste.
    """
    buffer = io.BytesIO()
    _draw(**card).write_to_png(buffer)
    return buffer.getvalue()


def draw(**card) -> cairo.ImageSurface:
    """The full-size card as a surface, for the sheet's preview to scale.

    Drawn full size and scaled down rather than drawn small: set small, the
    type search lands on other sizes and other line breaks, and the preview
    stops being the card that is sent.
    """
    return _draw(**card)


def _draw(*, text: str, reference: str, translation: str,
          paper: str, ink: str, shape: str = 'square',
          wordmark: bool = False, heading: str | None = None,
          original: str | None = None) -> cairo.ImageSurface:
    """The card itself. `text` is Pango markup: escape plain text first.

    `reference` and `translation` are both shown, always: the translation is
    the attribution, and a card outlives the app it left. `heading` is the
    section's title, set above; `original` the Greek or Hebrew, set below.
    """
    width, height = SHAPES.get(shape, SHAPES['square'])
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*_rgb(paper))
    ctx.paint()

    margin, column = _metrics(width, height)
    left = (width - column) // 2
    head, orig, used = _extras(ctx, width, height, heading, original)
    verse = _fit(ctx, text, column, height * VERSE_SHARE - used,
                 int(min(width, height) * 0.062))
    verse_w = _balanced(verse, column)
    # Sized for the phone a card is mostly read on, not for the 1080px file:
    # at 400px wide this is 11px, where the old 23px at 55% ink was 8px grey.
    ref_px = int(min(width, height) * 0.028)
    ref = _layout(ctx, f'{reference}  ·  {translation}', SANS, ref_px, column,
                  tracking=ref_px * 0.08)

    verse_h = verse.get_pixel_size().height
    gap = int(height * 0.055)
    y = int((height - (verse_h + used + gap + ref.get_pixel_size().height)) / 2)

    ink_rgb = _rgb(ink)

    def show(layout, alpha, x=left):
        ctx.save()
        ctx.set_source_rgba(*ink_rgb, alpha)
        ctx.move_to(x, y)
        PangoCairo.show_layout(ctx, layout)
        ctx.restore()
        return layout.get_pixel_size().height

    # Hierarchy: the verse is loudest, the citation quiet, the mark quietest.
    # The card's ink throughout, less of it for quieter voices; the gold
    # comes only from the verse's own markup.
    if head is not None:
        y += show(head, 0.62) + _label_gap(height)
    y += show(verse, 1.0, left + (column - verse_w) / 2)
    if orig is not None:
        y += _label_gap(height)
        y += show(orig, 0.72)
    y += gap
    show(ref, 0.7)

    if wordmark:
        mark_px = int(min(width, height) * 0.018)
        mark = _layout(ctx, 'SCRIPTURA', SANS, mark_px, column,
                       tracking=mark_px * 0.30)
        ctx.save()
        ctx.set_source_rgba(*ink_rgb, 0.45)
        ctx.move_to(left, height - margin - mark.get_pixel_size().height)
        PangoCairo.show_layout(ctx, mark)
        ctx.restore()

    return surface
