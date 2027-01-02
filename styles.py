"""Application stylesheet loader.

All static CSS for Scriptura lives in `data/style.css`. This module
loads it once at application startup. Per-pane dynamic CSS (font
family, size, line spacing, user-chosen text color) stays in pane.py
because it depends on runtime settings — see `BiblePane._update_font_css`.

`data/style-hc.css` rides alongside it, attached and detached as the desktop's
high-contrast setting changes.
"""

from __future__ import annotations

import functools
import logging
import os

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, Gdk, GObject, Gtk, Pango, PangoCairo

import inks
from i18n import current_language
from page_markup import READING_SERIF_STACK

_log = logging.getLogger('scriptura.styles')

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
_STYLE_PATH = os.path.join(_DATA, 'style.css')
_HC_PATH = os.path.join(_DATA, 'style-hc.css')

_loaded = False
_hc_provider: Gtk.CssProvider | None = None
_hc_attached = False


def load_app_css() -> None:
    """Load `data/style.css` into the default display's style provider list.
    Idempotent — only attaches the provider once per process. Safe to call
    before a Gdk.Display exists (no-op in that case)."""
    global _loaded
    if _loaded:
        return
    display = Gdk.Display.get_default()
    if display is None:
        # Called too early. The caller is main.py after Adw.Application
        # is constructed; if we somehow land here without a display, bail
        # rather than crash — startup will continue, just unstyled.
        _log.warning('no default display when loading CSS — skipping')
        return
    if not os.path.isfile(_STYLE_PATH):
        _log.error('stylesheet missing: %s', _STYLE_PATH)
        return
    provider = Gtk.CssProvider()
    _follow_reduced_motion(provider)
    provider.load_from_path(_STYLE_PATH)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _loaded = True
    _watch_high_contrast(display)


def _follow_reduced_motion(provider: Gtk.CssProvider) -> None:
    """Make `@media (prefers-reduced-motion: reduce)` in style.css live.

    GTK 4.22 answers that query from the PROVIDER's own
    `prefers-reduced-motion` property, which an application provider must
    set itself; the desktop's preference arrives on GtkSettings. Bound, the
    block follows the desktop switch while the app runs (measured)."""
    gtk_settings = Gtk.Settings.get_default()
    if (gtk_settings is None or provider.find_property(
            'prefers-reduced-motion') is None):
        return
    gtk_settings.bind_property(
        'gtk-interface-reduced-motion', provider, 'prefers-reduced-motion',
        GObject.BindingFlags.SYNC_CREATE)


def _watch_high_contrast(display: Gdk.Display) -> None:
    """Follow the desktop's high-contrast setting with `data/style-hc.css`.

    An app has to do this by hand. GTK 4.22 accepts
    `@media (prefers-contrast: more)` from an application provider without a
    parse error and then applies nothing inside it — measured at every provider
    priority — so the query that libadwaita's own stylesheet uses is not
    available to us."""
    global _hc_provider
    if not os.path.isfile(_HC_PATH):
        _log.error('high-contrast stylesheet missing: %s', _HC_PATH)
        return
    _hc_provider = Gtk.CssProvider()
    _hc_provider.load_from_path(_HC_PATH)
    manager = Adw.StyleManager.get_default()
    manager.connect('notify::high-contrast',
                    lambda *_args: _apply_high_contrast(display, manager))
    _apply_high_contrast(display, manager)


def _apply_high_contrast(display: Gdk.Display,
                         manager: Adw.StyleManager) -> None:
    global _hc_attached
    wanted = manager.get_high_contrast()
    if wanted == _hc_attached or _hc_provider is None:
        return
    if wanted:
        # One step above the base sheet: an hc rule then wins on provider
        # priority and does not have to out-specify what it corrects — which
        # matters, because .reading-page-flush is more specific than the
        # .reading-page edge the hc sheet puts back.
        Gtk.StyleContext.add_provider_for_display(
            display, _hc_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    else:
        Gtk.StyleContext.remove_provider_for_display(display, _hc_provider)
    _hc_attached = wanted



_reading_provider: Gtk.CssProvider | None = None
_reading_css = ''
_reading_key: tuple[float, str, float, float, str] | None = None
_pango_ctx: Pango.Context | None = None
_pango_layout: Pango.Layout | None = None

#: The reading size the surfaces below were drawn for before they followed
#: it (settings' default), so they look as before at that size.
_BASE_READING_PT = 12.5


def _ui_font_pt() -> float:
    gtk_settings = Gtk.Settings.get_default()
    name = gtk_settings.get_property('gtk-font-name') if gtk_settings else ''
    try:
        return float((name or '').rsplit(' ', 1)[1])
    except (IndexError, ValueError):
        return 11.0


def growth(reading_pt: float) -> float:
    """How much text the reader consults or writes, rather than reads, grows
    with the reading size: as the square root, so half again the size gives
    it a fifth more, and never below what it is at the default."""
    return float(max(1.0, reading_pt / _BASE_READING_PT) ** 0.5)


def glance_pt() -> float:
    """The size of a dictionary's article in a popover: .dict-article's."""
    return dict((sel, em) for sel, em, _unit in _CONSULTED)[
        '.dict-article'] * _ui_font_pt() * growth(
            _reading_key[0] if _reading_key else _BASE_READING_PT)


def chip_pt(reading_pt: float, ui_pt: float) -> float:
    """Cross-reference chip size for a reading size."""
    return ui_pt * growth(reading_pt)


#: The faces the app sets its own words in, as data/style.css names them.
HOUSE_SERIF = "'Newsreader', 'Noto Serif', serif"
VOICES_SERIF = "'EB Garamond', 'Newsreader', 'Noto Serif', serif"
GREEK_SERIF = "'Noto Serif', 'DejaVu Serif', serif"

#: The reader's own face, as the last pane to style itself gave it.
_reading_family = READING_SERIF_STACK


def _measure_face(family: str, pt: float, letter: str) -> tuple[float, float]:
    """Measure one face's small-letter height and natural line height in ems,
    reusing a single Pango context and layout across calls."""
    global _pango_ctx, _pango_layout
    if _pango_ctx is None or _pango_layout is None:
        _pango_ctx = PangoCairo.FontMap.get_default().create_context()
        _pango_ctx.set_round_glyph_positions(False)
        _pango_layout = Pango.Layout.new(_pango_ctx)
    font = Pango.FontDescription()
    font.set_family(family.replace("'", ''))
    # Measured large, so hinting does not round it, but cut for `pt`:
    # Newsreader's small letters are taller at small sizes.
    em = 1000 * Pango.SCALE
    font.set_absolute_size(em)
    font.set_variations(f'opsz={pt:g}')
    _pango_layout.set_font_description(font)
    _pango_layout.set_text(letter, -1)
    ink, _logical = _pango_layout.get_extents()
    return ink.height / em, _pango_ctx.get_metrics(font, None).get_height() / em


@functools.lru_cache(maxsize=64)
def _face_probe(family: str, letter: str) -> tuple[bool, tuple[float, float]]:
    """Whether `family` changes metrics across the app's optical-size range,
    and its baseline at 12pt. Most bundled/system serif faces have no `opsz`
    axis; caching that fact once avoids re-measuring them on every tick."""
    m8 = _measure_face(family, 8.0, letter)
    m26 = _measure_face(family, 26.0, letter)
    if m8 == m26:
        return False, m8
    return True, m8


@functools.lru_cache(maxsize=512)
def _face(family: str, pt: float, letter: str) -> tuple[float, float]:
    """A face's small-letter height and its natural line, both in ems."""
    varies, baseline = _face_probe(family, letter)
    if not varies:
        return baseline
    return _measure_face(family, pt, letter)


def _small_letter() -> str:
    """The letter faces are compared by. Newsreader has no Cyrillic, so its
    pages are in Noto Serif in Russian, and already match."""
    return '\u0445' if current_language() == 'ru' else 'x'


def match_pt(pt: float, face: str, to: str, letter: str = '') -> float:
    """The size at which `to` looks as large as `face` does at `pt`: the size
    that makes their small letters the same height."""
    letter = letter or _small_letter()
    height = pt * _face(face, round(pt, 1), letter)[0]
    to_varies, to_base = _face_probe(to, letter)
    if not to_varies:
        ems = to_base[0]
        return (height / ems) if (height and ems) else pt
    size = pt
    for _pass in range(3):      # the cut changes with the size it is set at
        ems = _face(to, round(size, 1), letter)[0]
        if not height or not ems:
            return pt
        size = height / ems
    return size


def _in_range(reading_pt: float) -> float:
    """A stored size, held to what the size control offers."""
    return min(max(float(reading_pt), 8.0), 26.0)


def prose_pt(reading_pt: float, letter: str = '') -> float:
    """The size of the app's own prose beside the reader's Bible. `letter`
    is 'x' for a text that is English in every language of the app."""
    return match_pt(_in_range(reading_pt), _reading_family, HOUSE_SERIF, letter)


def script_scale(reading_pt: float, face: str = '') -> float:
    """What Greek and Hebrew are scaled by to match the text around them,
    in the reader's face unless another is named."""
    pt = _in_range(reading_pt)
    return match_pt(pt, face or _reading_family, GREEK_SERIF, 'x') / pt


def writing_pt(em: float, reading_pt: float, family: str) -> float:
    """The size of the reader's own writing, in the face they write in: as
    large as the house serif at `em` of the interface size, and grown."""
    return match_pt(em * _ui_font_pt() * growth(_in_range(reading_pt)),
                    HOUSE_SERIF, family)


def reading_size_css(reading_pt: float, ui_pt: float,
                     leading: float = 1.5) -> str:
    """The sheet for text outside the reading view, in three kinds. The words
    of the Bible, to be read, take the reader's face, size and leading. What
    is consulted beside it grows by `growth`. Labels and controls follow the
    desktop and are not here."""
    pt = _in_range(reading_pt)
    face = _reading_family
    grown = growth(pt)
    # The note peeks widen with their text, so a line holds as many words
    # at 26pt as at the default. Never narrower than the default's 280px.
    width = round(280 * max(1.0, pt / _BASE_READING_PT))

    def beside(em: float) -> float:
        """Bible words set to be compared: the reader's face, as large as the
        house serif was at `em` of the interface size, and grown."""
        return match_pt(em * ui_pt * grown, HOUSE_SERIF, face)

    word = max(1.432 * ui_pt, pt * script_scale(pt))
    title = max(1.9 * ui_pt, prose_pt(pt) * 1.15)
    # 1.53 ems, as this list was set in the house serif.
    line = 1.53 / (_face(face, round(pt, 1), 'x')[1] or 1.36)
    rules = [
        f'.peek-reading {{ font-size: {pt:g}pt; }}',
        f'.peek-reading.peek-note {{ font-size: {prose_pt(pt):.1f}pt; }}',
        f'.peek-reading-box {{ min-width: {width}px; }}',
        '.crossref-bar button.xref-chip '
        f'{{ font-size: {chip_pt(pt, ui_pt):.1f}pt; }}',
        '.peek-reading:not(.peek-note), .harmony-text, .stone-verse, '
        '.creeds-verse, .compare-text, .family-read-verse, .journal-verse, '
        '.lex-verse '
        f'{{ font-family: {face}; }}',
        '.harmony-text, .stone-verse, .creeds-verse '
        f'{{ font-size: {pt:g}pt; line-height: {leading}; }}',
        f'.catena-quote {{ font-size: {match_pt(pt, face, VOICES_SERIF, "x"):.1f}pt; }}',
        f'.compare-text {{ font-size: {beside(1.1):.1f}pt; }}',
        f'.journal-verse {{ font-size: {beside(1.05):.1f}pt; }}',
        f'.family-read-verse {{ font-size: {max(beside(1.05), pt * 0.85):.1f}pt; '
        f'line-height: {line:.2f}; }}',
        f'.dict-page-text {{ font-size: {prose_pt(pt):.1f}pt; }}',
        f'.dict-page-title {{ font-size: {title:.1f}pt; }}',
        f'.creeds-title, .catena-title {{ font-size: {title:.1f}pt; }}',
        f'.interlinear-word {{ font-size: {word:.1f}pt; }}',
        f'.interlinear-word-heb {{ font-size: {word * 1.143:.1f}pt; }}',
        f'.interlinear-ketiv {{ font-size: {word * 0.81:.1f}pt; }}',
    ]
    rules += [f'{sel} {{ font-size: {size * grown:.3f}{unit}; }}'
              for sel, size, unit in _CONSULTED]
    return '\n'.join(rules)


#: What is consulted beside the text, at its size for the default reading
#: size. Each is also in data/style.css, which this sheet overrides.
_CONSULTED = (
    ('.definition', 1.0, 'em'),
    ('.dict-article', 1.12, 'em'),
    ('.lex-verse', 1.1, 'em'),
    ('.stone-small', 0.93, 'em'),
    ('.harmony-target', 1.05, 'em'),
    ('.harmony-quote', 1.0, 'em'),
    ('.creeds-phrase', 1.35, 'em'),
    ('.creeds-orig', 1.1, 'em'),
    ('.creeds-body', 1.05, 'em'),
    ('.creeds-orig-verse', 1.0, 'em'),
    ('.creeds-link-note', 1.0, 'em'),
    ('.creeds-old-word', 1.0, 'em'),
    ('.creeds-coined-note', 0.9, 'em'),
    ('.family-read-greek', 13.5, 'pt'),
    ('.family-read-hebrew', 15.75, 'pt'),
    ('.interlinear-strongs', 0.682, 'rem'),
    ('.interlinear-translit', 0.75, 'rem'),
    ('.interlinear-gloss', 0.818, 'rem'),
    ('.interlinear-editions', 0.648, 'rem'),
    ('.interlinear-reading', 0.75, 'rem'),
    ('.interlinear-parse', 0.648, 'rem'),
    ('.interlinear-vnum', 0.955, 'rem'),
    ('button.interlinear-absent', 0.818, 'rem'),
)


def set_reading_text(reading_pt: float, family: str, leading: float) -> None:
    """Carry the reader's size, face and leading to the text that is not
    under a pane's own provider: the resource pages, the peeks, the chips,
    the panels. `family` is a CSS font list."""
    global _reading_provider, _reading_family, _reading_css, _reading_key
    display = Gdk.Display.get_default()
    if display is None:
        return
    ui_pt = _ui_font_pt()
    key = (reading_pt, family, leading, ui_pt, current_language())
    if (key == _reading_key and _reading_provider is not None
            and _reading_family == family and _reading_css):
        return
    _reading_family = family
    css = reading_size_css(reading_pt, ui_pt, leading)
    _reading_key = key
    if css == _reading_css:
        return      # the other pane, or a change of ink
    if _reading_provider is None:
        _reading_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            display, _reading_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
    _reading_provider.load_from_string(css)
    _reading_css = css


_paper_provider: Gtk.CssProvider | None = None
_paper_css = ''


def set_reading_paper(paper: str | None, dark: bool) -> None:
    """Name the reader's paper `@reading_paper` for the pages that are not a
    text view, so they match the Bible beside them. None is the dark theme's
    own page. A paper the desktop's ink cannot be read on gives way to the
    default one."""
    global _paper_provider, _paper_css
    display = Gdk.Display.get_default()
    if display is None:
        return
    if paper is None or not inks.takes_desktop_ink(paper, dark):
        paper = '@view_bg_color' if dark else '#f7f4ee'
    css = f'@define-color reading_paper {paper};'
    if css == _paper_css:
        return
    if _paper_provider is None:
        _paper_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            display, _paper_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
    _paper_provider.load_from_string(css)
    _paper_css = css
