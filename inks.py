"""Paper and ink: the reading page's colours and the contrast they keep.

Pure functions over `#rrggbb` strings. The panes, presentation, the Today
page, exported cards and the Appearance page all ask here, so a paper wears
the same ink wherever it is drawn.
"""

import colorsys
import functools
import re

import settings


_PAPER_HEX = re.compile(r'^#[0-9a-fA-F]{6}$')


def valid_paper(value):
    """`value` when it is a `#rrggbb` colour, else None.

    Every paper the app writes is one. A settings.json edited by hand can
    hold anything, and `is_dark_paper` on "Paper" raised while the window
    was being built, so the app would not open until the file was fixed.
    Read the stored paper through this and a bad one means the default."""
    return value if isinstance(value, str) and _PAPER_HEX.match(value) else None


def is_dark_paper(paper_hex):
    """Whether a paper colour wants light ink on it.

    The paper decides, not the system scheme: a light paper theme under a
    dark desktop still needs dark ink, and the gold on the Today page has to
    choose the same way the ink does."""
    r = int(paper_hex[1:3], 16) / 255
    g = int(paper_hex[3:5], 16) / 255
    b = int(paper_hex[5:7], 16) / 255
    return 0.299 * r + 0.587 * g + 0.114 * b < 0.5


_HEX_RE = re.compile(r'#[0-9a-fA-F]{6}')


def _is_hex(value):
    return isinstance(value, str) and bool(_HEX_RE.fullmatch(value))


def _rel_luminance(hex_col):
    def lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_col[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(a, b):
    """WCAG contrast between two #rrggbb colours."""
    hi, lo = sorted((_rel_luminance(a), _rel_luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _mix(a, b, t):
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x + (y - x) * t):02x}' for x, y in zip(pa, pb))


#: Small text needs 4.5:1 (WCAG 1.4.3); 4.6 leaves room for rounding.
#: High contrast asks for the enhanced 7:1 (1.4.6).
SMALL_TEXT_CONTRAST = 4.6
HIGH_CONTRAST = 7.0


def _toward(start, goal, paper, target):
    """The first colour on the line from `start` to `goal` that reaches
    `target` contrast on `paper`, or `goal` if none short of it does."""
    for k in range(101):
        col = _mix(start, goal, k / 100)
        if contrast_ratio(col, paper) >= target:
            return col
    return goal


def paper_inks(paper, ink, dark, target=SMALL_TEXT_CONTRAST):
    muted, link = _paper_inks(paper, ink, dark, target)
    return {'_ink_muted': muted, '_ink_link': link}


@functools.lru_cache(maxsize=64)
def _paper_inks(paper, ink, dark, target):
    """The muted ink (verse numerals, section headings) and the link blue
    for a paper, each just dark (or light) enough for small text.

    They were fixed values, chosen once for the default paper: the grey sat
    at 3.6:1 on Paper and 3.1:1 on Green. The muted ink is now the reading
    ink faded toward the paper until it would drop below `target`, so it
    keeps the paper's hue; the blue moves toward the ink until it reaches
    it. A fixed colour that already did better is kept, so no paper loses
    contrast it had (the grey gives 5.3:1 on Black)."""
    muted = ink
    for k in range(101):
        col = _mix(ink, paper, k / 100)
        if contrast_ratio(col, paper) < target:
            break
        muted = col
    old_grey, old_link = '#808080', ('#7fa3c1' if dark else '#5a7fa3')
    link = _toward(old_link, ink, paper, target)
    if contrast_ratio(old_grey, paper) >= max(
            target, contrast_ratio(muted, paper)):
        muted = old_grey
    # Cached: theme_ink asks this several times a verse while a chapter
    # renders (0.4 ms a time, over half a second on Psalm 119).
    return muted, link


#: What a page drawn in the desktop's ink asks of the reader's paper. At 9:1
#: its small print, set at 72% of that ink, keeps about 4.5:1.
_PAGE_CONTRAST = 9.0


def takes_desktop_ink(paper, dark):
    """Whether the desktop's own text colour reads well on `paper`.

    The Creeds, Scripture in Stone, the lexicon and the reference tray write
    in that colour, not the paper's. Every preset passes under its own theme;
    a custom paper may not, nor one kept from the other theme."""
    # @window_fg_color: 80% near-black in light, white in dark.
    ink = '#ffffff' if dark else _mix(paper, '#000006', 0.8)
    return contrast_ratio(ink, paper) >= _PAGE_CONTRAST


def auto_reading_ink(paper_hex):
    """Derive a comfortable reading ink for a paper colour. Dark papers get a
    warm off-white; light papers get a warm dark ink that *shares the paper's
    hue* — near-black on neutral/white, warm brown on sepia, deep green on a
    green paper — so 'Default' ink stays harmonious on any paper, including a
    custom one. Mirrored in the Appearance chip previews."""
    r = int(paper_hex[1:3], 16) / 255
    g = int(paper_hex[3:5], 16) / 255
    b = int(paper_hex[5:7], 16) / 255
    if is_dark_paper(paper_hex):
        return '#e8e0d4'                       # dark paper → warm light ink
    h, _l, s = colorsys.rgb_to_hls(r, g, b)
    if s < 0.06:
        return '#1a1a1a'                       # neutral/white paper → near-black
    nr, ng, nb = colorsys.hls_to_rgb(h, 0.16, min(s, 0.55))
    return f'#{round(nr * 255):02x}{round(ng * 255):02x}{round(nb * 255):02x}'


# Drop-cap ink: the illuminated-initial tradition is gold. A user custom
# colour (stored hex) wins; otherwise a scheme-aware antique gold —
# deeper on light paper, soft gold leaf on dark.
DROPCAP_GOLD_LIGHT = '#a5822b'
DROPCAP_GOLD_DARK = '#d0ac5c'


def dropcap_color_hex(dark):
    """Effective drop-cap colour (shared with the Appearance swatch)."""
    custom = valid_paper(settings.get('dropcap_color'))
    if custom:
        return custom
    return DROPCAP_GOLD_DARK if dark else DROPCAP_GOLD_LIGHT


def theme_ink(dark):
    """Every foreground a rendered chapter bakes that depends on the theme.

    One table, keyed by the tag name the render adopts each colour into
    (`BiblePane._adopt_theme_ink`). A colour that is written straight into the
    markup and nowhere else cannot be found again after the fact, and the
    recolouring path would go quietly stale the day someone changed one of
    them — so the markup and the recolouring read the same entry.

    `_ink_link` is the blue shared by footnote markers, commentary
    cross-references and the lexicon hover; they are one colour by intent.
    `_ink_muted` is verse numerals and section headings.

    These are the colours for each theme's default paper, and the markup is
    written in them. A pane on another paper gives its adopted tags the
    colours `paper_inks` works out for that paper (`BiblePane._paper_ink`).
    """
    paper = '#1e1e1e' if dark else '#f7f4ee'
    derived = paper_inks(paper, auto_reading_ink(paper), dark)
    return {
        '_ink_heading':   '#8d8278' if dark else '#7a7066',
        '_ink_link':      derived['_ink_link'],
        '_ink_muted':     derived['_ink_muted'],
        '_ink_redletter': '#e07070' if dark else '#bb0000',
        '_ink_dropcap':   dropcap_color_hex(dark),
    }
