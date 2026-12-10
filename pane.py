import html as _html_mod
import colorsys
import functools
import re
from datetime import date as _date, timedelta
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Gsk', '4.0')
from gi.repository import Gtk, Adw, GLib, Gdk, Graphene, Pango
import audio_pill
import sword_bridge
import ebible_bridge
import archaeology_bridge
import genealogy_bridge
import creeds
import harmony
import content
import annotations
import motion
import settings
import styles
import tasks
import module_positions
import pane_content
from genbook_reader import GenbookReader
from gtk_utils import ProportionalPaned
from module_picker import ModulePicker


from audio_surfaces import DevotionalAudio, ReadingAudio
from pane_chrome import ChromeController
from reading_view import BibleTextView
from pane_peek import PeekController
from pane_scroll import ScrollKeeper
from pane_search import PaneSearch
from verse_cursor import VerseCursor
import a11y
from a11y import set_accessible_label
from i18n import _, book_label, format_date_heading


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

# The curated reading serif stack, expanded from the generic 'serif' default.
# Shared so presentation mode renders in the same face as the reading pane.
# Leads with the bundled 'Noto Serif' so the Scripture face is identical on
# every machine (the whole point of bundling) instead of resolving to whatever
# serif the host happens to have. Noto Serif is also fully polytonic, which
# tagged Greek (MorphGNT/SBLGNT) needs — and it keeps 'Georgia' from being
# reached, since Fedora binds Georgia to Gelasio, which renders polytonic varia
# as detached spacing graves (καὶ → και`). The rest are fallbacks only if the
# bundle is ever absent.
READING_SERIF_STACK = ("'Noto Serif', 'Source Serif 4', 'Charter', "
                       "'Iowan Old Style', 'Georgia', serif")

# Greek runs render in a guaranteed-polytonic serif regardless of the user's
# Latin reading face: Georgia and many text serifs lack the precomposed
# "…with varia/perispomeni" glyphs and show a detached spacing grave
# (καὶ → και`). Mirrors .interlinear-word's Greek stack. A run must BEGIN with
# a Greek letter, so a stray combining mark sitting on Latin is never captured.
_GREEK_FONT = 'Noto Serif, DejaVu Serif, Source Serif 4, serif'
# A Greek/Coptic (U+0370–03FF) or Greek Extended (U+1F00–1FFF) letter, then any
# run of the same plus combining diacritics (U+0300–036F) for decomposed text.
# (Escaped codepoints — combining marks are invisible/ambiguous as literals.)
_GREEK_RUN = re.compile(
    '[Ͱ-Ͽἀ-῿]'
    '[Ͱ-Ͽἀ-῿̀-ͯ]*')

# Hebrew has the identical exposure: a Latin reading face carries no niqqud or
# te'amim mark positioning, so a pointed WLC verse read under Georgia stacks its
# vowels beside the letter instead of beneath it. Mirrors .interlinear-word-heb.
_HEBREW_FONT = "Noto Serif Hebrew, SBL Hebrew, Ezra SIL, Taamey Frank CLM, serif"
# Written as escapes, not literals: Hebrew source characters reorder under the
# editor's bidi algorithm, which makes a literal range unreadable and easy to
# mis-edit. Start = a letter (U+05D0–05EA plus the wide/yiddish letters), so a
# stray mark on Latin is never captured; continue = letters, the full
# points/accents/punctuation block (U+0591–05C7), and Hebrew presentation forms.
_HEBREW_RUN = re.compile(
    '[\u05d0-\u05ea\u05ef-\u05f2\ufb1d-\ufb4f]'
    '[\u0591-\u05c7\u05d0-\u05ea\u05ef-\u05f4\ufb1d-\ufb4f]*')

# Logical highlight IDs (persisted in annotations.json) → softer rendered tints.
# Persisted values are unchanged so existing user data still reads correctly;
# only the on-screen color is muted.
# Rendered as *translucent, mid-luminance* bands (not opaque pastels): the
# band tints visibly while the reading text shows through legibly in both
# light and dark mode — no black-text foreground tag, which used to race the
# custom band paint and leave light-on-light highlights (see the band-only
# note on BibleTextView and _apply_anno_tags).
# Pointer wobble tolerated while a hover-preview dwell is armed. Wayland
# compositors hand raw sub-pixel deltas, so "the cursor stopped" must be
# a radius, not equality — movement inside it keeps the dwell; beyond it
# re-anchors and restarts (the two-threshold pattern from the auto-hide
# work).
_HOVER_JITTER_PX = 8


def _gloss_from_strong_entry(text):
    """Boil a raw lexicon entry down to hovercard size. Classic Strong's
    entries repeat their number (the caption already carries it) and end
    in a ':--' KJV usage list — reference-material noise at a glance; the
    definition proper sits before the delimiter. Richer lexicons
    (Abbott-Smith) lead with the lemma and have neither, so both trims
    are conditional; a word-boundary cap backstops everything."""
    plain = sword_bridge.plain_text(text)
    plain = re.sub(r'^\d+\s+', '', plain)
    head, sep, _usage = plain.partition(':--')
    if sep and len(head.strip()) >= 40:
        plain = head.strip().rstrip(';,') + '.'
    if len(plain) > 360:
        plain = plain[:360].rsplit(' ', 1)[0] + '…'
    return plain

_HIGHLIGHT_RENDER = {
    '#ffff00': 'rgba(226,196,48,0.40)',   # yellow
    '#90ee90': 'rgba(96,180,96,0.40)',    # green
    '#add8e6': 'rgba(74,150,208,0.42)',   # blue
    '#ffa500': 'rgba(234,134,40,0.42)',   # orange
}

# Dark-mode overrides. Orange-only: at full saturation it was the loudest of
# the four bands against a dark page (reads as a confident terracotta where the
# others whisper). Pulled toward amber (less red, a touch more green) with lower
# alpha so the four colors feel like one family. Light mode keeps the table
# above. Theme toggle re-renders the chapter (_on_theme_changed) → this is
# re-evaluated, so the band name stays in sync with the current theme.
_HIGHLIGHT_RENDER_DARK = {
    '#ffa500': 'rgba(214,150,54,0.34)',   # orange — muted amber for dark mode
}


def _render_highlight(color):
    if not color:
        return color
    if Adw.StyleManager.get_default().get_dark():
        dark = _HIGHLIGHT_RENDER_DARK.get(color)
        if dark is not None:
            return dark
    return _HIGHLIGHT_RENDER.get(color, color)


# A footnote filter leaves an empty <note swordFootnote="N" …/> anchor at
# each note's attachment point (the body lives elsewhere — see
# sword_bridge.chapter_footnotes / ebible_bridge.chapter_footnotes, both
# of which key their bodies to this N). Matched pre-markup so the anchor
# becomes a marker token instead of being silently stripped.
_NOTE_ANCHOR_RE = re.compile(
    r'<note\s[^>]*?swordFootnote="(\d+)"[^>]*?(?:/>|>\s*</note>)')
_FN_TOKEN_RE = re.compile(r'\[\[FN_(\d+)\]\]')

# Paragraph breaks come in two shapes. The KJV opens a paragraph with a
# milestone, `<milestone marker="¶" type="x-p"/>`, before any of the verse's
# words (all 2,970 of them, measured); the KJV2006 eBible text keeps a bare ¶
# there instead. Most other modules close a paragraph at the end of its last
# verse, `<div eID="…" type="x-p"/>` (ASV, BSB, LEB, Platense, Vulgate,
# Synodal) or `type="paragraph"` (SBLGNT, Synodal LIO), so the NEXT verse
# opens one. A break inside a verse is already a blank line (_html_to_markup).
_PARA_OPEN_RE = re.compile(
    r'^\s*(?:<[^>]+>\s*)*?(?:<milestone\b[^>]*\btype="x-p"[^>]*/>|¶)')
_PARA_END_RE = re.compile(
    r'<div\b(?=[^>]*\beID=)(?=[^>]*\btype="(?:x-p|paragraph)")[^>]*/>'
    r'(?:\s*<[^>]+>)*\s*$')

#: Publisher section headings carry this tag, newlines and all, and are always
#: rendered — the setting only flips its `invisible`, so showing or hiding them
#: restyles the chapter instead of rebuilding it. Covers the headings that
#: arrive as entry attributes (_insert_section_heading). Headings embedded in
#: the markup as <title>/<h1..6> go in through insert_markup with their blank
#: lines OUTSIDE the span, so they cannot be hidden by one tag; a chapter with
#: those falls back to a render. Not chapter-scoped: one shared style tag.
_HEADING_TAG = 'section_heading'

#: Marks a psalm superscription or Psalm 119 letter (_insert_scripture_title).
#: No style and never hidden: it names the row as a title, carrying no verse,
#: for anything that asks what sits at the reading top. Not chapter-scoped.
_TITLE_TAG = 'psalm_title'

#: Source markup that carries its own headings, which the tag above cannot
#: govern. Checked per verse so the toggle knows whether it may restyle.
_INLINE_TITLE_RE = re.compile(r'<title([^>]*)>|<h[1-6]\b[^>]*>', re.IGNORECASE)


def _renders_inline_title(html):
    """True when this verse's markup carries a heading _html_to_markup would
    actually draw. The skipped types (a psalm's superscription, an acrostic
    letter, a parallel-passage note) never become headings, so a chapter full
    of them can still be restyled rather than re-rendered."""
    for m in _INLINE_TITLE_RE.finditer(str(html)):
        attr = re.search(r'type="([^"]+)"', m.group(1) or '')
        kind = attr.group(1).lower() if attr else ''
        if kind not in _SKIP_INLINE_TITLE_TYPES:
            return True
    return False

#: Every footnote marker label carries this tag as well as its own
#: `fnote:{verse}:{n}`. Markers are now always rendered, and the setting only
#: flips this tag's `invisible` — so turning footnotes on or off restyles the
#: chapter instead of rebuilding it (see BiblePane.set_show_footnotes). Not in
#: _CHAPTER_SCOPED_TAG_PREFIXES: it is one shared style tag, not per-chapter
#: state, and it must survive the rebuild that clears those.
_FN_MARKER_TAG = 'fn_marker'


def _fn_label(idx):
    """0-based marker index → bijective base-26 label: a…z, aa, ab, …
    Every note in a chapter gets a unique label, print-Bible style."""
    label = ''
    idx += 1
    while idx:
        idx, r = divmod(idx - 1, 26)
        label = chr(ord('a') + r) + label
    return label


def _substitute_footnote_markers(markup, vnotes, dark, start_idx=0):
    """Replace [[FN_n]] tokens with superscript marker labels.

    Labels run continuously through the chapter (print-Bible style), so
    `start_idx` carries the counter across verses and the next index is
    returned. Returns (markup, [(plain_offset, n, label)], next_idx) —
    plain_offset is the marker's character offset within the inserted
    text, so the fnote: tag can be applied by offset arithmetic instead
    of a buffer search. Tokens whose n has no body in vnotes are dropped.
    Done on the final markup string (not by segmented insertion) so Pango
    spans that cross an anchor — e.g. red-letter text — stay correctly
    paired.

    Ordinary letters raised with `rise`, not Unicode superscript glyphs:
    the superscript block has no q (the old glyph set wrapped at 25 with
    q missing), while rise+size renders the full a…z, aa… sequence."""
    color = theme_ink(dark)['_ink_link']
    out = []
    markers = []
    pos = 0
    plain_off = 0
    idx = start_idx
    for m in _FN_TOKEN_RE.finditer(markup):
        chunk = markup[pos:m.start()]
        out.append(chunk)
        plain_off += len(_html_mod.unescape(re.sub(r'<[^>]+>', '', chunk)))
        pos = m.end()
        n = m.group(1)
        if n not in vnotes:
            continue
        label = _fn_label(idx)
        idx += 1
        # small + rise ≈ the old size="large" superscript glyphs' visual
        # weight and elevation; small keeps the click target fair.
        out.append(f'<span size="small" rise="3000" foreground="{color}">'
                   f'{label}</span>')
        markers.append((plain_off, n, label))
        plain_off += len(label)
    out.append(markup[pos:])
    return ''.join(out), markers, idx





# Inline <title> kinds that are not section headings, mirroring the rule
# sword_bridge applies to the attribute-sourced ones: parallel-passage
# cross references and canonical Psalm superscriptions would both read as
# headings if rendered as one.
_SKIP_INLINE_TITLE_TYPES = frozenset({'parallel', 'psalm', 'acrostic', 'sub'})


_RE_RED_Q = re.compile(r'<q [^>]*who="Jesus"[^>]*>(.*?)</q>')
_RE_RED_FONT = re.compile(r'<font color="red">(.*?)</font>')
_RE_TRANS_ADDED = re.compile(r'<transChange type="added">(.*?)</transChange>')
_RE_ITALIC_I = re.compile(r'<i>(.*?)</i>')
_RE_CATCHWORD = re.compile(r'<catchWord>(.*?)</catchWord>', re.DOTALL)
_RE_HI_ITALIC = re.compile(r'<hi\s[^>]*type="italic"[^>]*>(.*?)</hi>', re.DOTALL)
_RE_HI_BOLD = re.compile(r'<hi\s[^>]*type="bold"[^>]*>(.*?)</hi>', re.DOTALL)
_RE_REF_ANNOTATE = re.compile(
    r'<reference\s[^>]*type="annotateRef"[^>]*>(.*?)</reference>', re.DOTALL)
_RE_HI_SUPER = re.compile(r'<hi\s[^>]*type="super"[^>]*>(.*?)</hi>', re.DOTALL)
_RE_HI_SMALLCAPS = re.compile(
    r'<hi\s[^>]*type="small-caps"[^>]*>(.*?)</hi>', re.DOTALL)
_RE_DIVINE_NAME = re.compile(r'<divineName[^>]*>(.*?)</divineName>', re.DOTALL)
_RE_TITLE_TYPE = re.compile(r'type="([^"]+)"')
_RE_TITLE_INLINE = re.compile(r'<title([^>]*)>(.*?)</title>', re.DOTALL)
_RE_H16 = re.compile(r'<h[1-6]\b[^>]*>(.*?)</h[1-6]>')
_RE_DIV_SELF = re.compile(r'<div\s[^>]*/>')
_RE_BR = re.compile(r'<br\s*/?>', re.IGNORECASE)
_RE_P_END = re.compile(r'</p\s*>', re.IGNORECASE)
_RE_LI_END = re.compile(r'</li\s*>', re.IGNORECASE)
_RE_BOLD_B = re.compile(r'<b>(.*?)</b>', re.DOTALL | re.IGNORECASE)
_RE_CCEL_FN = re.compile(r'(?<=\D)\d+(?: \d+){2,}\s+(?=<scripRef)')
_RE_TAG_STRIP = re.compile(r'<[^>]+>')
_RE_HORIZ_WS = re.compile(r'[^\S\n]{2,}')
_RE_MULTI_NL = re.compile(r'(?:[ \t]*\n){3,}')
_RE_MARKUP_SPLIT = re.compile(r'(<[^>]+>)')
_RE_COMMENTARY_VERSE_HDR = re.compile(
    r'^\s*<hi\s[^>]*type="bold"[^>]*>\s*Verses?\s+\d+(?:[-–]\d+)?\s*</hi>')


def _html_to_markup(html, dark, strip=True, divine_smallcaps=False,
                    show_headings=True):
    # Ensure we are working with a string
    html = str(html)
    # Strip lone surrogates that SWORD produces from non-UTF-8 module data
    is_ascii = html.isascii()
    if not is_ascii:
        try:
            html.encode('utf-8')
        except UnicodeEncodeError:
            html = ''.join(c for c in html if not ('\ud800' <= c <= '\udfff'))

    # 1. Map SWORD/HTML tags to temporary markers to protect them from escaping
    if '<' in html:
        # Red letters (Jesus' words)
        if '<q ' in html:
            html = _RE_RED_Q.sub(r'[[RED_S]]\1[[RED_E]]', html)
        if '<font' in html:
            html = _RE_RED_FONT.sub(r'[[RED_S]]\1[[RED_E]]', html)

        # Italics (translator additions)
        if '<transChange' in html:
            html = _RE_TRANS_ADDED.sub(r'[[I_S]]\1[[I_E]]', html)
        if '<i>' in html:
            html = _RE_ITALIC_I.sub(r'[[I_S]]\1[[I_E]]', html)
        if '<catchWord>' in html:
            html = _RE_CATCHWORD.sub(r'[[I_S]]\1[[I_E]]', html)
        if '<hi' in html:
            html = _RE_HI_ITALIC.sub(r'[[I_S]]\1[[I_E]]', html)
            html = _RE_HI_BOLD.sub(r'[[INLINE_B_S]]\1[[INLINE_B_E]]', html)
            html = _RE_HI_SUPER.sub(r'[[SUP_S]]\1[[SUP_E]]', html)
            html = _RE_HI_SMALLCAPS.sub(r'[[DN_S]]\1[[DN_E]]', html)
        if '<reference' in html:
            html = _RE_REF_ANNOTATE.sub(r'[[INLINE_B_S]]\1[[INLINE_B_E]]', html)

        # Divine name (OSIS <divineName>, the LORD/GOD convention) → small caps.
        if divine_smallcaps and '<divineName' in html:
            html = _RE_DIVINE_NAME.sub(
                lambda m: '[[DN_S]]' + _normalize_divine(m.group(1)) + '[[DN_E]]',
                html)

        if '<title' in html:
            def _title_sub(m):
                attr = _RE_TITLE_TYPE.search(m.group(1) or '')
                kind = attr.group(1).lower() if attr else ''
                if not show_headings or kind in _SKIP_INLINE_TITLE_TYPES:
                    return ''
                return f'[[B_S]]{m.group(2)}[[B_E]]'

            html = _RE_TITLE_INLINE.sub(_title_sub, html)
        if '<h' in html:
            html = _RE_H16.sub(r'[[B_S]]\1[[B_E]]', html)
        if '<div' in html:
            html = _RE_DIV_SELF.sub('\n\n', html)
        html = _RE_BR.sub('\n', html)
        html = _RE_P_END.sub('\n\n', html)
        html = _RE_LI_END.sub('\n', html)
        html = _RE_BOLD_B.sub(r'[[INLINE_B_S]]\1[[INLINE_B_E]]', html)
        if '<scripRef' in html:
            html = _RE_CCEL_FN.sub(' ', html)

        # 2. Strip all other tags (like <w>, <p>, etc.) but keep content
        html = _RE_TAG_STRIP.sub('', html)

    # Decode HTML entities the source already escaped ("&amp;c." → "&c.")
    # before we Pango-escape below — otherwise the '&' is escaped a second
    # time and the literal "&amp;c." shows on screen.
    if '&' in html:
        html = _html_mod.unescape(html)

    # 3. Escape the raw text so characters like '&' and '<' don't break Pango
    html = GLib.markup_escape_text(html)

    # Collapse runs of horizontal whitespace to a single space.
    if '  ' in html or '\t' in html:
        html = _RE_HORIZ_WS.sub(' ', html)

    # 4. Swap markers back for real Pango Markup
    if '[[' in html:
        inks = theme_ink(dark)
        if '[[RED_S]]' in html:
            red = inks['_ink_redletter']
            html = html.replace('[[RED_S]]', f'<span foreground="{red}">').replace('[[RED_E]]', '</span>')
        if '[[I_S]]' in html:
            html = html.replace('[[I_S]]', '<i>').replace('[[I_E]]', '</i>')
        if '[[DN_S]]' in html:
            html = html.replace('[[DN_S]]', '<span variant="small-caps">').replace('[[DN_E]]', '</span>')
        if '[[B_S]]' in html:
            muted = inks['_ink_muted']
            html = html.replace(
                '[[B_S]]',
                '\n\n<span size="90%" weight="bold" letter_spacing="800" '
                f'foreground="{muted}">').replace('[[B_E]]', '</span>\n')
        if '[[INLINE_B_S]]' in html:
            html = html.replace('[[INLINE_B_S]]', '<b>').replace('[[INLINE_B_E]]', '</b>')
        if '[[SUP_S]]' in html:
            muted = inks['_ink_muted']
            html = html.replace(
                '[[SUP_S]]',
                '<span size="smaller" rise="4000" '
                f'foreground="{muted}">').replace('[[SUP_E]]', '</span>')

    # Clean up excess newlines
    if '\n' in html:
        html = _RE_MULTI_NL.sub('\n\n', html)

    # Force Greek and Hebrew into faces that cover their diacritics.
    if not is_ascii:
        html = _GREEK_RUN.sub(
            lambda m: f'<span font_family="{_GREEK_FONT}">{m.group(0)}</span>',
            html)
        html = _HEBREW_RUN.sub(
            lambda m: f'<span font_family="{_HEBREW_FONT}">{m.group(0)}</span>',
            html)

    return html.strip() if strip else html


def _normalize_divine(inner):
    """Case-normalize a <divineName> body for the small-caps span: an
    all-caps body ("LORD") would render full-size (small caps only maps
    lowercase), so lower everything after the first letter. Mixed-case
    bodies — the overwhelming majority — pass through untouched, as do
    the rare bodies carrying nested tags."""
    if '<' not in inner and len(inner) > 1 and inner.isupper():
        return inner[0] + inner[1:].lower()
    return inner


# The literal fallback for modules that print the divine name as literal
# capitals with no OSIS markup (BSB, Webster, the eBible KJV). Possessive
# forms ride inside the span (KJV prints "LORD'S" as part of the name).
_DIVINE_LITERAL_RE = re.compile(r"\b(LORD|GOD|JEHOVAH)(['’][Ss])?\b")
_DIVINE_TOKENS = frozenset({'LORD', 'GOD', 'JEHOVAH'})
_WORD_BEFORE_RE = re.compile(r"([A-Za-z][A-Za-z'’]*)[\s\"“”]*$")
_WORD_AFTER_RE = re.compile(r"^[\s,;:.!?'’\"“”]*([A-Za-z]+)")


def _is_caps_word(word):
    word = word.replace("'", '').replace('’', '')
    return len(word) >= 2 and word.isupper()


def scripture_title_markup(osis, dark, smallcaps=False):
    """A psalm superscription or Psalm 119 letter as Pango markup: italic at
    92%, with supplied words turned upright as printed KJVs set them. Shared
    by the reading view and presentation so the two cannot drift."""
    markup = _html_to_markup(osis, dark, divine_smallcaps=smallcaps)
    if smallcaps:
        markup = _smallcap_divine_literals(markup)
    markup = markup.replace('<i>', '<span style="normal">')
    markup = markup.replace('</i>', '</span>')
    # A line that opens on a Hebrew letter ("א ALEPH.") is laid out
    # right-to-left and drawn reversed against the far edge; the mark holds
    # it to the reading text's direction.
    mark = '\u200e' if _HEBREW_RUN.match(re.sub(r'<[^>]+>', '', markup)) else ''
    return f'{mark}<span style="italic" size="92%">{markup}</span>'


def _smallcap_divine_literals(markup):
    """Wrap literal all-caps divine names (LORD / GOD / JEHOVAH) in a
    small-caps span, skipping all-caps inscriptions ("HOLINESS TO THE
    LORD", "TO THE UNKNOWN GOD") — corpus-swept: a neighboring all-caps
    word marks an inscription, unless that neighbor is itself a divine
    name ("LORD GOD", "LORD JEHOVAH" are compound names, not context).
    Operates on the text runs of final Pango markup; tags pass through."""
    if 'LORD' not in markup and 'GOD' not in markup and 'JEHOVAH' not in markup:
        return markup
    parts = _RE_MARKUP_SPLIT.split(markup)
    for i, part in enumerate(parts):
        if not part or part.startswith('<'):
            continue

        def repl(m):
            name, poss = m.group(1), m.group(2) or ''
            wb = _WORD_BEFORE_RE.search(m.string[:m.start()])
            wa = _WORD_AFTER_RE.match(m.string[m.end():])
            for w in ((wb.group(1) if wb else None),
                      (wa.group(1) if wa else None)):
                if w and w.upper() not in _DIVINE_TOKENS and _is_caps_word(w):
                    return m.group(0)
            return (f'{name[0]}<span variant="small-caps">'
                    f'{name[1:].lower()}{poss.lower()}</span>')

        parts[i] = _DIVINE_LITERAL_RE.sub(repl, part)
    return ''.join(parts)


# Drop-cap ink: the illuminated-initial tradition is gold. A user custom
# colour (stored hex) wins; otherwise a scheme-aware antique gold —
# deeper on light paper, soft gold leaf on dark.
DROPCAP_GOLD_LIGHT = '#a5822b'
DROPCAP_GOLD_DARK = '#d0ac5c'


def _dropcap_split(markup):
    """Split a verse's markup around the first real letter, for the drop cap.

    Returns (before, letter, after) or None when there is no letter to
    enlarge. Three things have to be stepped over to find it:

    * markup tags — the red-letter span opens before the text;
    * opening punctuation — LEB and BSB both begin Matthew 6:1 with a
      quotation mark, and the old ASCII-letter regex simply gave up there,
      so those translations silently lost their drop cap;
    * character entities — `&quot;` contains letters, and capping its "q"
      would enlarge a piece of the escape rather than the verse.

    The letter test is `str.isalpha`, not `[A-Za-z]`: the old class matched
    Latin only. RusSynodalLIO appeared to work solely because its text
    happens to start with a Latin "C" homoglyph rather than a Cyrillic one —
    genuine Cyrillic, Greek or Hebrew got no cap.

    The fourth thing to step over is a footnote token. Modules that anchor a
    note at the very start of verse 1 — Straubinger does it in every chapter —
    put `[[FN_1]]` ahead of the first word, and capping the "F" inside it both
    loses the cap and splits the token so it can never become a marker: the
    reader sees a literal `[[FN_1]]` and the note behind it is unreachable.
    """
    i, n = 0, len(markup)
    while i < n:
        ch = markup[i]
        if markup.startswith('[[FN_', i):  # footnote token, not text
            j = markup.find(']]', i)
            if j < 0:
                return None
            i = j + 2
        elif ch == '<':                    # markup tag
            j = markup.find('>', i)
            if j < 0:
                return None
            i = j + 1
        elif ch == '&':                    # character entity
            j = markup.find(';', i)
            if j < 0 or j - i > 12:
                return None
            i = j + 1
        elif ch.isalpha():
            return markup[:i], ch, markup[i + 1:]
        else:
            i += 1                         # quote, bracket, space…
    return None


# The cap's size and weight, and nothing else. Its colour is applied as a tag
# over the same character (`BiblePane._apply_dropcap_tag`) rather than written
# in here: a colour baked into markup cannot be found again, and both the
# toggle and the custom-colour picker have to change it without a re-render.
_DROPCAP_SPAN = '<span size="200%" weight="bold">'


def _plain_len(markup):
    """How many characters `markup` contributes to the buffer.

    Tags contribute none, an entity exactly one, everything else itself. Used
    to turn the cap span's position in the markup into its offset in the text
    — the same markup-to-plain-offset move `_substitute_footnote_markers`
    makes for marker letters.
    """
    n = i = 0
    end = len(markup)
    while i < end:
        ch = markup[i]
        if ch == '<':
            j = markup.find('>', i)
            if j < 0:
                break
            i = j + 1
        elif ch == '&':
            j = markup.find(';', i)
            n += 1
            i = i + 1 if (j < 0 or j - i > 12) else j + 1
        else:
            n += 1
            i += 1
    return n


def _dropcap_index(markup, since):
    """Where the cap sits in the text `markup` will produce, or None.

    `since` is where the span was before the footnote markers went in. Markers
    can only push it further right, so searching from there both skips work and
    rules out an earlier accidental match. None when the span is not there at
    all — a lost cap is a cosmetic miss, not worth raising over.
    """
    at = markup.find(_DROPCAP_SPAN, since)
    return _plain_len(markup[:at]) if at >= 0 else None


def dropcap_color_hex(dark):
    """Effective drop-cap colour (shared with the Appearance swatch)."""
    custom = settings.get('dropcap_color')
    if custom:
        return str(custom)
    return DROPCAP_GOLD_DARK if dark else DROPCAP_GOLD_LIGHT


def _numeral_features(oldstyle):
    """The OpenType feature verse and chapter numerals are set with.

    Both states are explicit — some faces (Georgia) default to old-style
    figures, so OFF must request lining (lnum) rather than request nothing, or
    the toggle is invisible there. Faces lacking a feature ignore it.
    """
    return 'onum=1' if oldstyle else 'lnum=1'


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


# ── Per-verse decorations ────────────────────────────────────────────────────

class _VerseRender:
    """What one verse of the render loop produced, for the marks that follow it.

    The loop fills this in as it writes the verse; `_decorate_verse` then walks
    `_VERSE_DECORATIONS` over it. Everything a per-verse mark has ever needed
    is here, so a new mark is an entry in that tuple rather than another branch
    inside the loop — which is what the loop had become.

    `start_mark` spans the whole block (heading excluded, deliberately);
    `text_mark` starts at the verse text, after the number. Both are left
    gravity, so text inserted by an earlier decoration does not drag them.
    """

    __slots__ = ('start_v', 'end_v', 'html', 'is_commentary', 'anno',
                 'start_mark', 'text_mark', 'has_artifact', 'has_lineage',
                 'has_creed', 'harmony_sid', 'harmony_sids',
                 'cap_index', 'fn_markers', 'vnotes', 'poetry_lines')

    def __init__(self, start_v, end_v, html, is_commentary):
        self.start_v = start_v
        self.end_v = end_v
        self.html = html
        self.is_commentary = is_commentary
        self.anno = {}
        self.start_mark = None
        self.text_mark = None
        self.has_artifact = False
        self.has_lineage = False
        self.has_creed = False
        self.harmony_sid = None
        self.harmony_sids = ()
        # Filled in by the Bible branch only; a commentary produces none of
        # them, and the plain-text fallback resets them to exactly this.
        self.cap_index = None
        self.fn_markers = []
        self.vnotes = {}
        self.poetry_lines = {}


class _VerseDecoration:
    """One mark applied to a verse as it is rendered.

    Mirrors `reading_view._Decoration`, which does the same job for the marks
    the view PAINTS; this one is for the marks the render APPLIES. Both answer
    the same question — what is on this verse and what switches it on — and
    keeping one shape for both means a reader who has seen one has seen both.
    """

    __slots__ = ('name', 'apply', 'enabled')

    def __init__(self, name, apply, enabled=None):
        self.name = name
        self.apply = apply
        self.enabled = enabled

    def on(self, pane, r):
        return self.enabled is None or bool(self.enabled(pane, r))


#: Commentaries carry none of the verse-level marks but `vnum`: they render one
#: block per section, their own `Verse N` header stands in for the number, and
#: they take no user annotations — hence the `not r.is_commentary` on all but
#: one entry below.
#:
#: In application order, and the order is load-bearing twice over. The artifact
#: marker INSERTS a character, so it has to land before `vnum` measures the
#: block's end. And `strong_words` reads the text between `text_mark` and the
#: end, so it has to come after everything that adds to it.
_VERSE_DECORATIONS = (
    _VerseDecoration(
        'dropcap',
        lambda p, r: p._apply_dropcap_tag(r.text_mark, r.cap_index),
        lambda p, r: not r.is_commentary and r.cap_index is not None),
    _VerseDecoration(
        'footnotes',
        lambda p, r: p._apply_footnote_tags(
            r.start_v, r.fn_markers, r.vnotes, r.text_mark),
        lambda p, r: not r.is_commentary and bool(r.fn_markers)),
    _VerseDecoration(
        'poetry_lines',
        lambda p, r: p._apply_poetry_line_tags(r.text_mark, r.poetry_lines),
        lambda p, r: not r.is_commentary and bool(r.poetry_lines)),
    # Subtle 'related artifact' marker — a small clickable amphora icon beside
    # any verse a gallery artifact references. Rare (~34 verses Bible-wide), so
    # it reads as a quiet cue. An embedded icon (not a font glyph) so it always
    # renders — U+26B1 falls back to tofu in many reading fonts.
    _VerseDecoration(
        'artifact_marker',
        lambda p, r: p._insert_artifact_marker(r.start_v),
        lambda p, r: not r.is_commentary and r.has_artifact),
    # The same quiet cue for a verse the genealogy table draws a line from.
    # `marker_verses` has already thinned a genealogy chapter down to one
    # marker — without that, Matthew 1 carries fifteen of these.
    _VerseDecoration(
        'lineage_marker',
        lambda p, r: p._insert_lineage_marker(r.start_v),
        lambda p, r: not r.is_commentary and r.has_lineage),
    # And for a verse whose words a creed uses: opens The Creeds at that line.
    # Only the same-words verses carry it (about a hundred Bible-wide), not
    # every verse a creed line is tied to, so it stays a quiet cue.
    _VerseDecoration(
        'creed_marker',
        lambda p, r: p._insert_creed_marker(r.start_v),
        lambda p, r: (not r.is_commentary and r.has_creed
                      and p._show_creed_marks)),
    # Where a section of the Gospel harmony begins: the view paints the
    # fourfold sign beside it when the reader has the signs on, so the toggle
    # repaints rather than re-renders.
    _VerseDecoration(
        'harmony_sign',
        lambda p, r: p._apply_harmony_sign(r),
        lambda p, r: not r.is_commentary and r.harmony_sid is not None),
    # The verse anchor navigation resolves against. For a grouped commentary
    # section every verse in [start_v, end_v] points at the same block, so
    # navigating to any of them lands on this section. No enable condition:
    # this one is the reason a block is addressable at all.
    _VerseDecoration('vnum', lambda p, r: p._apply_vnum_tags(r)),
    # Highlight / underline / note indicator, applied in place so they can be
    # changed later without rebuilding the chapter (`_refresh_verse_annotation`).
    # Skipped for un-annotated verses: on a fresh buffer there is nothing to
    # clear, and the per-verse call was the chapter render's main scaling cost.
    _VerseDecoration(
        'annotations',
        lambda p, r: p._apply_anno_tags(r.start_v, r.anno, fresh=True),
        lambda p, r: not r.is_commentary and bool(r.anno)),
    _VerseDecoration(
        'strong_words',
        lambda p, r: p._tag_strong_words(
            p._buffer.get_iter_at_mark(r.text_mark),
            p._buffer.get_end_iter(), r.html),
        lambda p, r: (not r.is_commentary and p._lexicon_enabled
                      and p._on_word_click)),
)


# OSIS poetry-line milestones (<l sID/> … <l eID/>, ASV/BSB/LEB carry
# level="1..3", ESV marks the indented b-line type="x-indent") become
# [[PL*]] tokens before the generic tag strip — the same protection
# pattern as footnote anchors. <lg> stanza-group starts become a gap
# token; everything else about a group is implicit in its lines.
_POETRY_TOKEN_RE = re.compile(r'\[\[PL(?:S[123]|E|GS)\]\]')


_RE_POETRY_LEVEL = re.compile(r'level="(\d+)"')
_RE_POETRY_L_SELF = re.compile(r'<l(?=[\s/>])[^>]*/>')
_RE_POETRY_L_OPEN = re.compile(r'<l(?=[\s>])[^>]*(?<!/)>')
_RE_POETRY_L_CLOSE = re.compile(r'</l\s*>')
_RE_POETRY_LG_START = re.compile(r'<lg(?=[\s/>])[^>]*sID[^>]*/>')
_RE_POETRY_LG_OTHER = re.compile(r'<lg(?=[\s/>])[^>]*>|</lg\s*>')


def _poetry_tokens(html):
    if '<l' not in html and '</l' not in html:
        return html
    def l_token(m):
        tag = m.group(0)
        if 'eID' in tag:
            return '[[PLE]]'
        lm = _RE_POETRY_LEVEL.search(tag)
        if lm:
            level = min(max(int(lm.group(1)), 1), 3)
        elif 'x-indent' in tag:
            level = 2
        else:
            level = 1
        return f'[[PLS{level}]]'
    html = _RE_POETRY_L_SELF.sub(l_token, html)
    # Container form (<l>…</l>) for completeness; installed modules all
    # use milestones, but the OSIS schema allows both.
    html = _RE_POETRY_L_OPEN.sub(l_token, html)
    html = _RE_POETRY_L_CLOSE.sub('[[PLE]]', html)
    if '<lg' in html or '</lg' in html:
        html = _RE_POETRY_LG_START.sub('[[PLGS]]', html)
        html = _RE_POETRY_LG_OTHER.sub('', html)
    return html


def _resolve_poetry_markup(markup, state):
    """Resolve [[PL*]] tokens to newlines; return (markup, line_levels).

    line_levels maps a line index *within this verse's inserted text*
    (0 = the line the verse starts on) to its indent level. `state` is
    the chapter-render carry — poetry lines cross verse boundaries
    (ASV closes a line and opens the next across the verse break), so
    `open` (the level of a line left unclosed by the previous verse)
    and `at_ls` (whether the buffer sits at a fresh line, verse-number
    prefixes not counting as content) persist across the verse loop.
    """
    levels = {}
    if state['open'] is not None:
        levels[0] = state['open']
    if '[[PL' not in markup:
        # Prose verse: just keep the line-start carry honest.
        if markup:
            state['at_ls'] = markup.endswith('\n')
        return markup, levels
    out = []
    nl = 0
    pos = 0
    skip_ws = False

    def emit(seg):
        nonlocal nl, skip_ws
        if skip_ws:
            seg = seg.lstrip(' \t')
            if seg:
                skip_ws = False
        if not seg:
            return
        out.append(seg)
        nl += seg.count('\n')
        tail = re.sub(r'<[^>]+>', '', seg.rsplit('\n', 1)[-1])
        if tail.strip():
            state['at_ls'] = False
        elif '\n' in seg:
            state['at_ls'] = True

    for m in _POETRY_TOKEN_RE.finditer(markup):
        emit(markup[pos:m.start()])
        pos = m.end()
        tok = m.group(0)
        if tok == '[[PLE]]':
            out.append('\n')
            nl += 1
            state['open'] = None
            state['at_ls'] = True
            skip_ws = True
        elif tok == '[[PLGS]]':
            # Stanza gap: one blank line between groups, recorded as
            # level 0 so the render can shrink it to half a line.
            if not state['at_ls']:
                out.append('\n\n')
                levels[nl + 1] = 0
                nl += 2
                state['at_ls'] = True
            elif out:
                out.append('\n')
                levels[nl] = 0
                nl += 1
            skip_ws = True
        else:  # [[PLS<n>]]
            level = int(tok[5])
            if not state['at_ls']:
                out.append('\n')
                nl += 1
                state['at_ls'] = True
            levels[nl] = level
            state['open'] = level
            skip_ws = True
    emit(markup[pos:])
    return ''.join(out), levels


_W_TAG_RE = re.compile(r'<w\s([^>]*?)(?:/>|>(.*?)</w>)', re.DOTALL)
_STRONGS_ATTR_RE = re.compile(r'strong:([GH]\d+)', re.IGNORECASE)
_MORPH_ATTR_RE = re.compile(r'morph="([^"]+)"')


def _extract_segments(html):
    """Parse SWORD HTML into [(text_html, strong_nums_list, morph_or_None)] in order.

    A `<w>` tag may carry multiple Strong's numbers (e.g. KJV wraps "the
    synagogue" as one tag with strong:G3588 strong:G4864, because the
    Greek source is two words `τῇ συναγωγῇ`). We return them all; the
    word-tagging step pairs them with the English words inside the
    segment by position.

    The regex accepts both regular `<w …>text</w>` tags and self-closing
    `<w …/>` tags. KJV emits the self-closing form for Greek source
    words that have no English equivalent in the translation (e.g. the
    untranslated negation particle in 'Hath God cast away'). Without
    matching it explicitly, the engine would consume the opening `<w …/>`
    as if it were a regular tag opener and then match `</w>` from the
    NEXT tag — swallowing that tag's English text under the wrong
    Strong's number.

    The prefix match is case-insensitive because the modules disagree:
    SpaRV1909 writes `savlm="Strong:H7225"` on nearly every word and the
    lowercase `strong:` only inside its rare multi-number tags, so a
    case-sensitive match found 15 of 36 verses in John 3 and none at all
    in Genesis 1 — a fully tagged Bible whose word study was dead."""
    html = str(html)
    if '<w' not in html:
        return [(html, [], None)] if html else []
    segments = []
    pos = 0
    for m in _W_TAG_RE.finditer(html):
        if m.start() > pos:
            segments.append((html[pos:m.start()], [], None))
        content = m.group(2)
        if content is None:
            # Self-closing — Greek word with no English mapping; nothing
            # to tag in the rendered buffer.
            pos = m.end()
            continue
        attrs = m.group(1)
        strong_nums = [s.upper() for s in _STRONGS_ATTR_RE.findall(attrs)]
        mm = _MORPH_ATTR_RE.search(attrs)
        morph = mm.group(1) if mm else None
        segments.append((content, strong_nums, morph))
        pos = m.end()
    if pos < len(html):
        segments.append((html[pos:], [], None))
    return segments




#: Longest a rebuild's scroll hold may last (see _ReadingScrolledWindow.
#: hold_scroll). Generous against a slow render, short enough that a hold
#: which somehow never released cannot pin the scrollbar for a reader.
HOLD_SAFETY_MS = 2000


class _ReadingScrolledWindow(Gtk.ScrolledWindow):
    """ScrolledWindow that centers a capped-width text column by pushing
    symmetric left/right margins onto its TextView child. Keeps the
    scrollbar at the widget's outer right edge (no Adw.Clamp wrapper)."""

    __gtype_name__ = 'BibleReaderReadingScrolledWindow'

    def __init__(self, view, base_margin=26, **kwargs):
        super().__init__(**kwargs)
        self._view = view
        self._base = base_margin
        self._reading_width = 720
        # Set by BiblePane: called (during layout — receiver must defer
        # real work to idle) when the viewport height changes, e.g. the
        # lexicon paned opening or a window resize.
        self.on_height_change = None
        # Same contract, fired when the computed side margins change —
        # the poetry indent tags mirror the margin (a tag left-margin
        # REPLACES the view's, so it must track it).
        self.on_margins_change = None
        self._last_alloc_height = -1
        # Set by hold_scroll() for the length of a rebuild; see there.
        self._hold_value = None
        self._hold_handler = None
        self._faked_upper = None
        self._in_hold = False
        # Bumped by every hold and every release, so a safety timer can tell
        # whether the hold it was armed for is still the one running.
        self._hold_gen = 0

    def set_reading_width(self, px):
        self._reading_width = max(200, int(px))
        w = self.get_width()
        if w > 0:
            self._apply_margins(w)

    def set_base_margin(self, px):
        """Minimum side margin once the column is wider than the window — the
        floor of the centering. Tightened in ultra-narrow mode so the text
        reflows into the available width instead of clipping."""
        self._base = max(0, int(px))
        w = self.get_width()
        if w > 0:
            self._apply_margins(w)

    def do_size_allocate(self, width, height, baseline):
        # Margins first, then chain up. Setting them afterwards re-queued a
        # resize on the TextView with the parent's allocation already done,
        # and the overlay scrollbar's trough was then snapshotted with no
        # allocation of its own ("Trying to snapshot GtkGizmo ..." on every
        # resize). Applying them first lets one allocation pass do the work.
        self._apply_margins(width)
        Gtk.ScrolledWindow.do_size_allocate(self, width, height, baseline)
        self._reassert_held_scroll()
        if height != self._last_alloc_height:
            was_first = self._last_alloc_height < 0
            self._last_alloc_height = height
            if not was_first and self.on_height_change is not None:
                self.on_height_change()

    def hold_scroll(self):
        """Keep the reading position through a buffer rebuild.

        Emptying the buffer collapses the vadjustment's `upper` to GTK's
        estimate for the lines it has not validated yet (measured: 16245 ->
        688 on Psalms 119), and the chain-up above clamps `value` against it.
        The restore runs on an idle at DEFAULT_IDLE, which loses to
        GDK_PRIORITY_REDRAW — so the clamped value is what gets PAINTED, and
        the reader sees the chapter top for two or three frames before the
        position walks back.

        Held here rather than fixed at the source because GtkTextView offers
        no way to validate the lines early: get_iter_location, get_line_yrange,
        queue_draw and scroll_to_iter all read the btree's estimates and leave
        `upper` where it was (measured for the scroll matrix).
        """
        adj = self.get_vadjustment()
        if self._hold_value is None:
            # Rebuilds can arrive faster than they finish. Only the first of a
            # run captures: by the second, `value` is whatever the unfinished
            # first one left behind — a clamp, or the restore's overshoot — and
            # capturing that locks the run onto the wrong position.
            self._hold_value = adj.get_value() or None
        self._faked_upper = None
        if self._hold_value is None:
            return
        # The collapse does not wait for an allocation: GtkTextView revises
        # `upper` from its validation idle too, and those frames are painted
        # as well. Ride the adjustment's own signal instead of only the
        # layout pass.
        if self._hold_handler is None:
            self._hold_handler = adj.connect('changed', self._on_adj_changed)
        # A hold must never outlive its rebuild, whatever happens to the
        # restore. Nothing downstream is trusted to end it. The timer is
        # stamped with the hold it belongs to: an unstamped one expiring 2s
        # later tore down whichever hold happened to be running by then, which
        # is how a toggle could still paint the chapter top (measured: holds at
        # 5.882 and 6.082 killed the rebuilds that began at 7.827 and 8.050).
        self._hold_gen += 1
        GLib.timeout_add(HOLD_SAFETY_MS, self._expire_hold, self._hold_gen)

    def _expire_hold(self, gen):
        if gen == self._hold_gen:
            self._release_hold()
        return GLib.SOURCE_REMOVE

    def _on_adj_changed(self, _adj):
        if self._in_hold:
            return                      # our own set_upper coming back round
        self._in_hold = True
        try:
            self._reassert_held_scroll()
        finally:
            self._in_hold = False

    def release_scroll_hold(self):
        """End a hold because the rebuild's restore has run. That is the only
        honest end signal available — see _reassert_held_scroll for why the
        adjustment's height cannot serve as one."""
        self._release_hold()

    def _release_hold(self):
        self._hold_value = None
        self._faked_upper = None
        # Retire this hold's number so its safety timer, still pending, cannot
        # come back and release a hold taken after it.
        self._hold_gen += 1

        if self._hold_handler is not None:
            self.get_vadjustment().disconnect(self._hold_handler)
            self._hold_handler = None
        return GLib.SOURCE_REMOVE

    def _reassert_held_scroll(self):
        """Put the held position back, whatever moved it. Ends only when the
        rebuild's restore says so — never on the strength of a height, because
        `upper` reads tall both when GTK has finished revalidating and when it
        has not yet collapsed at all, and the two are indistinguishable from
        here (measured: released at upper=27462, painted the chapter top at
        upper=836 four frames later)."""
        if self._hold_value is None:
            return
        adj = self.get_vadjustment()
        page = adj.get_page_size()
        upper = adj.get_upper()
        # `_faked_upper` is our own height talking back — GTK has revised
        # nothing, so it is not evidence the document has grown.
        if upper != self._faked_upper and upper - page < self._hold_value:
            # Lie about the height for exactly as long as the estimate is
            # short, and by the smallest amount that clears the clamp. The
            # alternative is a value of nearly zero: the flicker.
            #
            # It is tempting to report the height the document came in with
            # instead, so the scrollbar thumb (sized page/upper) does not
            # twitch. Do not: holding `upper` above what GtkTextView has
            # actually laid out starves its incremental validation, and the
            # view paints a BLANK page for the length of the hold. Tried,
            # seen, reverted. The thumb is GTK's to move; the position is
            # ours to keep.
            self._faked_upper = self._hold_value + page
            adj.set_upper(self._faked_upper)
        # Pin unconditionally, including while `upper` is tall enough to carry
        # the position on its own. Nothing is clamping then, but GtkTextView
        # SCROLLS as it revalidates — holding a visible line steady against
        # corrected heights above it — and that walked the value 683px
        # (11464 -> 12147 at upper=12964) into a painted frame.
        if adj.get_value() != self._hold_value:
            adj.set_value(self._hold_value)

    def _apply_margins(self, avail):
        if avail <= 0:
            return
        side = max(self._base, (avail - self._reading_width) // 2)
        if self._view.get_left_margin() != side:
            self._view.set_left_margin(side)
            self._view.set_right_margin(side)
            if self.on_margins_change is not None:
                self.on_margins_change()


def _printable_ratio(text):
    """Fraction of characters that are printable (Unicode-aware).

    Valid scripts — Greek, Hebrew, CJK — are all printable, so this stays
    near 1.0 for real content; a wrong SWORD cipher key decrypts to
    control/replacement bytes and drives the ratio well down.
    """
    if not text:
        return 1.0
    ok = sum(1 for c in text if c.isprintable() or c in '\n\t ')
    return ok / len(text)


def _is_bad_cipher(all_empty, chapter_in_index, ratio):
    """Decide whether a render is a wrong-cipher-key symptom.

    Compressed modules with a bad key fail to decompress and come back
    empty (so we trust the index: data present == bad key, not a coverage
    gap); uncompressed modules decrypt to gibberish (low printable ratio).
    """
    if all_empty:
        return chapter_in_index
    return ratio < 0.6


#: How far the focus veil quiets the page outside the sense-unit being read
#: — the paper's own colour laid back over the text at this alpha. Chosen by
#: eye from rendered candidates; low enough that the quieted text stays
#: readable if the reader looks at it, which is the difference between a
#: focus aid and a blindfold.
FOCUS_DIM = 0.55


class BiblePane(Gtk.Box):
    # The auto-hide-on-scroll chrome band lives in ChromeController
    # (pane_chrome.py) — its reveal state, hysteresis thresholds, and the
    # strip animation that keeps the reading glyphs screen-fixed. This pane
    # owns the reading scroll/anchor machinery it collaborates with.

    # What the pane is showing, for code outside it. Read-only: the pane
    # moves them itself, through navigation and the render funnel, so a
    # caller that set one would leave the text and the chrome disagreeing.
    @property
    def book(self):
        return self._book

    @property
    def chapter(self):
        return self._chapter

    @property
    def module(self):
        return self._module

    @property
    def view(self):
        return self._view

    def _ensure_card_reader(self, key):
        """Build and attach a specialized card-mode reader on first use.

        Normal Bible/commentary launches never construct or import the eight
        card surfaces (catena, imagery, archaeology, genealogy, family tree,
        creeds, harmony, interlinear), saving ~55ms of widget trees plus their
        module imports."""
        reader = self._card_readers.get(key)
        if reader is not None:
            return reader
        if key == 'catena':
            from catena_reader import CatenaReader
            reader = CatenaReader(self)
        elif key == 'imagery':
            from imagery_reader import ImageryReader
            reader = ImageryReader(self)
        elif key == 'archaeology':
            from archaeology_reader import ArchaeologyReader
            reader = ArchaeologyReader(self)
        elif key == 'genealogy':
            from genealogy_reader import GenealogyReader
            reader = GenealogyReader(self)
        elif key == 'family':
            from family_tree import FamilyTree
            reader = FamilyTree(self)
        elif key == 'creeds':
            from creeds_view import CreedsPage
            reader = CreedsPage(self)
        elif key == 'harmony':
            from harmony_view import HarmonyPage
            reader = HarmonyPage(self)
        elif key == 'interlinear':
            from interlinear_view import InterlinearReader
            reader = InterlinearReader(self)
        else:
            raise KeyError(key)
        self._card_readers[key] = reader
        stack = getattr(self, '_content_stack', None)
        if stack is not None and stack.get_child_by_name(key) is None:
            stack.add_named(reader.widget, key)
        if hasattr(self, '_contents') and hasattr(self, '_font_size'):
            mode = self._contents.get(key)
            if mode is not None:
                mode.apply_font_size(self._font_size)
        return reader

    @property
    def _catena(self):
        return self._ensure_card_reader('catena')

    @_catena.setter
    def _catena(self, value):
        self._card_readers['catena'] = value

    @property
    def _imagery(self):
        return self._ensure_card_reader('imagery')

    @_imagery.setter
    def _imagery(self, value):
        self._card_readers['imagery'] = value

    @property
    def _archaeology(self):
        return self._ensure_card_reader('archaeology')

    @_archaeology.setter
    def _archaeology(self, value):
        self._card_readers['archaeology'] = value

    @property
    def _genealogy(self):
        return self._ensure_card_reader('genealogy')

    @_genealogy.setter
    def _genealogy(self, value):
        self._card_readers['genealogy'] = value

    @property
    def _family_tree(self):
        return self._ensure_card_reader('family')

    @_family_tree.setter
    def _family_tree(self, value):
        self._card_readers['family'] = value

    @property
    def _creeds(self):
        return self._ensure_card_reader('creeds')

    @_creeds.setter
    def _creeds(self, value):
        self._card_readers['creeds'] = value

    @property
    def _harmony(self):
        return self._ensure_card_reader('harmony')

    @_harmony.setter
    def _harmony(self, value):
        self._card_readers['harmony'] = value

    @property
    def _interlinear(self):
        return self._ensure_card_reader('interlinear')

    @_interlinear.setter
    def _interlinear(self, value):
        self._card_readers['interlinear'] = value

    @property
    def _lex_panel(self):
        if self._lex_panel_obj is None:
            from lexicon_panel import LexiconPanel
            on_ws, on_verse, on_search = self._lex_callbacks
            panel = LexiconPanel(
                on_word_study_navigate=on_ws,
                on_first_show=self._init_outer_paned_position,
                on_show_peek=self.show_anchored_peek,
                on_dismiss_peek=self._peek.dismiss_lexicon_peek,
                on_open_verse=on_verse,
                on_search_query=on_search,
            )
            gesture_close_search_lex = Gtk.GestureClick.new()
            gesture_close_search_lex.set_button(1)
            gesture_close_search_lex.connect('pressed', self._on_pane_click)
            panel.def_view.add_controller(gesture_close_search_lex)
            self._lex_panel_obj = panel
            if hasattr(self, '_lex_paned'):
                self._lex_paned.set_end_child(panel)
        return self._lex_panel_obj

    @_lex_panel.setter
    def _lex_panel(self, value):
        self._lex_panel_obj = value

    def __init__(self, module_name=None, on_word_click=None,
                 on_click_outside_search=None, on_verse_select=None,
                 on_word_study_navigate=None, on_toast=None,
                 on_font_size_request=None, on_cipher_error=None,
                 on_edit_cipher=None, on_modules_changed=None,
                 on_open_artifact=None, on_open_lineage=None,
                 on_open_creed=None, on_module_switched=None,
                 on_hint=None, on_open_verse=None, on_search_query=None,
                 pane_id=1, readable_names=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        # GROUP, not REGION — measured, not assumed. GTK4's AT-SPI backend
        # emits no landmark roles at all: REGION, MAIN, NAVIGATION and BANNER
        # every one of them arrives at AT-SPI as `filler`, a semantically
        # empty spacer. `gtk_test_accessible_has_role` passes for REGION
        # (GTK stores it faithfully), which is exactly why this needed
        # checking against a live AT-SPI tree rather than the GTK test API.
        # GROUP maps to `grouping`, a real container role, and the pane's
        # accessible name survives either way — so Orca says "Reading pane 1"
        # and now has an honest role to attach it to. Don't "upgrade" this
        # back to REGION; landmark navigation is not available here.
        a11y.set_role(self, Gtk.AccessibleRole.GROUP)
        set_accessible_label(
            self, _('Reading pane {n}').format(n=pane_id))
        self._on_word_click = on_word_click
        self._on_click_outside_search = on_click_outside_search
        self._on_verse_select = on_verse_select
        self._on_word_study_navigate = on_word_study_navigate
        self._on_open_artifact = on_open_artifact
        self._on_open_lineage = on_open_lineage
        self._on_open_creed = on_open_creed
        self._on_toast = on_toast
        # Set by the window: called when what `place_label` names changes.
        self.on_place_changed = None
        self._on_font_size_request = on_font_size_request
        self._on_cipher_error = on_cipher_error
        self._on_edit_cipher = on_edit_cipher
        self._on_modules_changed = on_modules_changed
        # Fires after this pane switches to a different module — the window
        # re-evaluates cross-pane state that depends on what's loaded
        # (currently the f* footnote toggle's sensitivity).
        self._on_module_switched = on_module_switched
        # Fired with a hint key the first time a discoverability context
        # occurs (see onboarding.HintController); the controller collapses
        # repeats, so the pane may call it freely.
        self._on_hint = on_hint
        # Used to namespace per-pane persisted state (e.g. genbook
        # bookmarks) so pane1 and pane2 don't trample each other.
        self._pane_id = pane_id
        self._lexicon_enabled = False
        # Translator-footnote markers (the † header toggle). Persisted,
        # unlike the lexicon: footnotes are reading content, not a lookup
        # mode, so a reader who wants them wants them every session.
        self._show_footnotes = bool(settings.get('show_footnotes'))
        # The Gospel harmony's signs in the margin (the header's reading
        # tools). Off until the reader turns them on.
        self._show_harmony = bool(settings.get('show_harmony'))
        # Section headings (Appearance ▸ Advanced). A reading convention —
        # publisher-supplied structure that SWORD hands over separately from
        # the verse text — so it defaults on, like small caps.
        self._show_headings = bool(settings.get('show_headings'))
        self._show_creed_marks = bool(settings.get('show_creed_marks'))
        self._mark_current_unit = bool(settings.get('mark_current_unit'))
        # Quiet the rest of the page while reading a unit. Shares the
        # `_cur_unit` tag with the margin rule above, so either, both or
        # neither can run.
        self._focus_unit = bool(settings.get('focus_current_unit'))
        # Verse the currently-marked sense-unit starts at, so a scroll that
        # stays inside one unit costs a comparison and no retagging.
        self._current_unit = None
        # A plan session's lit passage: (book, chapter, first, last), 0 for
        # the chapter's own end — see set_lit_passage.
        self._lit = None
        self._lit_end_offset = None
        self._lit_end_seen = False
        self._lit_check_queued = False
        self._on_lit_end = None
        self._on_lit_left = None
        # Advanced typography (Appearance ▸ Advanced): small-caps divine
        # name and old-style figures are reading conventions (on by
        # default); flush poetry and the tinted drop cap are opt-ins.
        self._smallcaps_divine = bool(settings.get('smallcaps_divine'))
        self._oldstyle_nums = bool(settings.get('oldstyle_numerals'))
        self._poetry_flush = bool(settings.get('poetry_flush'))
        self._colored_dropcap = bool(settings.get('colored_dropcap'))
        # Hover-to-preview (Appearance ▸ Advanced, off by default): dwell
        # state for the Strong's gloss hovercard — the candidate word, the
        # pointer anchor the jitter radius is measured from, the pending
        # dwell/grace timers, and the word range an open gloss belongs to.
        self._hover_preview = bool(settings.get('hover_preview'))
        self._hover_word = None          # (start_off, end_off, strong_num)
        self._hover_anchor = (0.0, 0.0)
        self._hover_timer = 0
        self._hover_grace_timer = 0
        self._hover_gloss_range = None
        # The clicked line, held for a moment so the bar and lexicon the click
        # opens below the text cannot cover it (_keep_click_in_view).
        self._keep_mark = None
        self._keep_timer = 0
        # A tap shows the header once the click has played out
        # (_on_pane_click).
        self._tap_reveal_timer = 0
        # The double-click dictionary, footnote and verse peeks (pane_peek.py).
        self._peek = PeekController(self)
        # Poetry-line paragraph tags, created on first poetry render;
        # their margin geometry follows the reading column (see
        # _sync_poetry_tags).
        self._poetry_tags = None
        # (verse, marker_index) → (type, body) for the rendered chapter;
        # the fnote: click handler reads the peek content from here.
        self._chapter_footnotes = {}
        self._rendered_inline_titles = False
        # {verse: [section heading, …]} for the rendered chapter. Declared
        # here, not only in _display: the re-theme path calls _display with
        # no headings argument, so the attribute has to exist before the
        # first fetch ever assigns one.
        self._rendered_headings = {}
        # {verse: [title_osis, …]}: psalm superscriptions and Psalm 119's
        # letters, kept for the re-theme path like the headings above.
        self._rendered_titles = {}
        # {key: printed numeral} for lines a split psalm carries over from the
        # module's next chapter; every other line prints its key.
        self._numerals = {}
        # Per-pane Ctrl+F search subsystem (widgets + state + highlight tag).
        # Constructed eagerly so the toolbar button and revealer can be
        # placed during _build_ui below.
        self._search = PaneSearch(self)
        # Keyboard access to the verse/word gestures (verse_cursor.py).
        self._cursor = VerseCursor(self)

        self._names = (list(readable_names) if readable_names is not None
                       else content.readable_module_names())
        if not self._names:
            raise RuntimeError('No SWORD modules installed.')

        self._module = module_name if module_name in self._names else self._names[0]
        # Generic Books rendering, TOC, prev/next/TOC widgets, and entry-
        # path persistence live in GenbookReader. build_toolbar() below
        # attaches the three toolbar widgets; set_module() loads the
        # last-read entry path.
        self._genbook = GenbookReader(self, _html_to_markup)
        # Specialized card-mode readers (catena, imagery, archaeology,
        # genealogy, family tree, creeds, harmony, interlinear) are built and
        # added to _content_stack lazily on first access — avoids importing
        # their modules and building 16 hidden widget trees at startup.
        self._card_readers: dict = {}
        self._lex_panel_obj = None
        self._lex_callbacks = (on_word_study_navigate, on_open_verse,
                               on_search_query)
        # Each content mode is a PaneContent strategy; _compute_module_flags
        # resolves the active one into self._content, so the render path calls
        # one object instead of branching on _is_<mode> at every dispatch site.
        # Card modes (own stack child) are registry-keyed; the text-view modes
        # depend on the finer flags and are picked during resolution.
        self._contents = pane_content.build(self)
        self._text_content = pane_content.build_text(self)
        self._compute_module_flags()
        self._genbook.set_module(self._module, self._is_genbook)
        self._book = 'Genesis'
        self._chapter = 1
        self._target_verse = None
        self._restore_top_verse = None
        self._render_pending = False
        # Pixel-exact reading locus captured before a content-mutating
        # re-render (footnote toggle, theme flip) — consumed by _display.
        # Coarser than _restore_top_verse's use (module switches), finer
        # restore: same verse, same character, same pixel.
        self._restore_anchor = None
        # The reading-anchor / generation / pin machinery (the "text never
        # moves" north star) and the scroll-intent tracking live on
        # ScrollKeeper; the auto-hiding toolbar band + its strip compensation
        # live on ChromeController. Both hold a back-reference to this pane and
        # touch its widgets at call time, so they can be built now (before the
        # widgets) — and created before _update_font_css, which marks a
        # programmatic scroll during construction. The pane keeps thin
        # delegates + forwarding _reading_anchor / _anchor_seq properties so
        # every render/navigation/signal call site is unchanged.
        self._scroll = ScrollKeeper(self)
        self._chrome = ChromeController(self)
        # Monotonic id of the newest chapter fetch; _display drops results
        # from superseded fetches (see _fetch_and_render).
        self._selected_verse = None
        self._devotional_date = _date.today()
        # Mirrors of the window's current location, kept updated even when
        # this pane is sync-locked — used to catch up on unlock.
        self._window_book = 'Genesis'
        self._window_chapter = 1
        self._window_target_verse = None

        # Pane toolbar: module selector
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        toolbar.add_css_class('pane-toolbar')
        # A Box of icon buttons reports as `generic`; naming it a toolbar
        # lets AT users move to it as one thing instead of stumbling into
        # a run of unattached buttons.
        a11y.set_role(toolbar, Gtk.AccessibleRole.TOOLBAR)
        set_accessible_label(toolbar, _('Pane controls'))
        self._toolbar = toolbar
        toolbar.set_margin_start(10)
        toolbar.set_margin_end(8)
        toolbar.set_margin_top(1)
        toolbar.set_margin_bottom(1)

        # Module picker — MenuButton + custom popover with search,
        # language-filter chips, and a per-module info view. Replaces the
        # plain Gtk.DropDown so users with many installed translations /
        # languages can narrow the list quickly.
        self._picker = ModulePicker(self)
        toolbar.append(self._picker.menu_button)

        toolbar.append(Gtk.Box(hexpand=True))

        self._sync_btn = Gtk.ToggleButton(icon_name='scriptura-changes-allow-symbolic')
        self._sync_btn.add_css_class('flat')
        self._sync_btn.add_css_class('pane-action')
        self._sync_btn.set_tooltip_text(_('Following navigation'))
        set_accessible_label(self._sync_btn, _('Follow navigation'))
        self._sync_btn.connect('notify::active', self._on_sync_toggled)
        toolbar.append(self._sync_btn)

        self._chapter_note_btn = Gtk.Button(icon_name='scriptura-document-edit-symbolic')
        self._chapter_note_btn.add_css_class('flat')
        self._chapter_note_btn.add_css_class('pane-action')
        self._chapter_note_btn.set_tooltip_text(_('Chapter note'))
        set_accessible_label(self._chapter_note_btn, _('Chapter note'))
        def _open_chapter_note(_b):
            import annotation_dialogs
            annotation_dialogs.show_chapter_note(self)
        self._chapter_note_btn.connect('clicked', _open_chapter_note)
        toolbar.append(self._chapter_note_btn)

        toolbar.append(self._search.build_button())

        self._copy_chapter_btn = Gtk.Button(icon_name='scriptura-edit-copy-symbolic')
        self._copy_chapter_btn.add_css_class('flat')
        self._copy_chapter_btn.add_css_class('pane-action')
        self._copy_chapter_btn.set_tooltip_text(_('Copy chapter'))
        set_accessible_label(self._copy_chapter_btn, _('Copy chapter'))
        self._copy_chapter_btn.connect('clicked', self._on_copy_chapter)
        toolbar.append(self._copy_chapter_btn)

        # The visible door to the study menu. Everything in that menu used to
        # be reachable one way only — by right-clicking a verse — and four of
        # its actions (export, the verse card, print, compare) existed nowhere
        # else in the app at all: a reader who never right-clicks could not
        # print a passage. A context menu is a shortcut, never the only path.
        # Same menu, same code, so the two doors can never say different
        # things.
        # Horizontal dots, not the header's vertical ⋮: at narrow widths the two
        # sit one above the other and must not read as the same menu.
        self._passage_btn = Gtk.Button(icon_name='scriptura-view-more-horizontal-symbolic')
        self._passage_btn.add_css_class('flat')
        self._passage_btn.add_css_class('pane-action')
        self._passage_btn.set_tooltip_text(_('Passage actions'))
        set_accessible_label(self._passage_btn, _('Passage actions'))
        self._passage_btn.connect('clicked', self._on_passage_actions)
        toolbar.append(self._passage_btn)

        # The chapter on screen, read aloud. Two sources feed this one
        # control: the Berean Standard Bible's own public-domain reading,
        # which covers every chapter of the canon, and Crossway's psalm
        # episodes, which cover the Psalms in any translation. One button,
        # because they answer the same request and a toolbar carrying two
        # play icons would ask the reader to tell them apart at a glance.
        # It lives with the other pane actions and appears only when there is
        # something behind it — a Bible pane has no strip of its own to
        # reveal, and adding one would be chrome every book had to carry.
        # The chapter read aloud, and the listening pill that governs it —
        # widgets, players and all — live on ReadingAudio (audio_surfaces.py).
        # It builds its headphones into this toolbar; the pane keeps only the
        # pill's placement, in the chrome overlay below.
        self._audio = ReadingAudio(self, toolbar)

        # Generic Books: prev / next sibling navigation + TOC popover.
        # Visible only when the pane's current module is type
        # "Generic Books". Verse-keyed chrome (lock/note/search/copy)
        # is hidden in this mode.
        self._genbook.build_toolbar(toolbar)

        # Date navigation row — shown only for Daily Devotional modules
        date_nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        date_nav.set_margin_start(8)
        date_nav.set_margin_end(8)
        date_nav.set_margin_bottom(4)
        prev_day_btn = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        prev_day_btn.add_css_class('flat')
        prev_day_btn.set_tooltip_text(_('Previous day'))
        set_accessible_label(prev_day_btn, _('Previous day'))
        prev_day_btn.connect('clicked', lambda _: self._go_devotional_day(-1))
        self._date_label = Gtk.Label(label='', xalign=0.5, hexpand=True)
        self._date_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._date_label.add_css_class('heading')
        next_day_btn = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        next_day_btn.add_css_class('flat')
        next_day_btn.set_tooltip_text(_('Next day'))
        set_accessible_label(next_day_btn, _('Next day'))
        next_day_btn.connect('clicked', lambda _: self._go_devotional_day(1))
        today_btn = Gtk.Button(label=_('Today'))
        today_btn.add_css_class('flat')
        today_btn.connect('clicked', lambda _: self._go_devotional_day(0, reset=True))
        date_nav.append(prev_day_btn)
        date_nav.append(self._date_label)
        date_nav.append(today_btn)
        date_nav.append(next_day_btn)
        date_nav.add_css_class('devotional-date-nav')
        self._date_nav = date_nav
        # The day's reading on the date row lives on DevotionalAudio
        # (audio_surfaces.py); it builds its own controls into this row.
        self._devot_audio = DevotionalAudio(self, date_nav)

        self._date_nav_revealer = Gtk.Revealer()
        self._date_nav_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._date_nav_revealer.set_transition_duration(motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._date_nav_revealer)
        date_nav_stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        date_nav_stack.append(date_nav)
        date_nav_stack.append(self._devot_audio.progress)
        self._date_nav = date_nav_stack
        self._date_nav_revealer.set_child(date_nav_stack)
        self._date_nav_revealer.set_reveal_child(False)
        # A collapsed SLIDE_DOWN Gtk.Revealer still reports its child's full
        # horizontal minimum width, pinning non-devotional panes at ~336px
        # after visiting a devotional. Hide it while fully collapsed.
        self._date_nav_revealer.set_visible(False)
        self._date_nav_revealer.connect(
            'notify::child-revealed',
            lambda r, _p: r.set_visible(r.get_reveal_child() or r.get_child_revealed()))
        # Inside the page, not in the chrome band: in the band it pushed a
        # devotional's page 40 px below the page beside it in the split.
        # Margins on the child, so a hidden bar takes no room at all.
        date_nav_stack.set_margin_top(8)
        date_nav_stack.set_margin_start(8)
        date_nav_stack.set_margin_end(8)

        # The pane toolbar auto-hides while reading (scroll down to get it
        # out of the way, scroll up / tap the text / focus a control to
        # bring it back) — see _on_reading_scroll below. SLIDE_UP retracts
        # it upward, sliding OVER the reading page: all pane chrome lives
        # in an overlay band above the text surface, so revealing or hiding
        # it never reallocates the viewport — the reading text is the fixed
        # point everything else moves around.
        self._toolbar_revealer = Gtk.Revealer()
        self._toolbar_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self._toolbar_revealer.set_transition_duration(motion.DURATION_EMPHASIZED)
        motion.follow_reduced_motion(self._toolbar_revealer)
        self._toolbar_revealer.set_child(toolbar)
        self._toolbar_revealer.set_reveal_child(True)
        # Keyboard focus must never strand the user on a hidden control: any
        # focus entering the toolbar (Tab, Ctrl+L → picker, etc.) reveals it.
        toolbar_focus = Gtk.EventControllerFocus.new()
        toolbar_focus.connect('enter', lambda _c: self._reveal_chrome())
        toolbar.add_controller(toolbar_focus)

        # The floating chrome band: toolbar + per-pane search bar, stacked over the top of the reading page
        # (composed into a Gtk.Overlay with the paned below). Opaque via
        # .pane-chrome-band so text scrolling beneath it is masked.
        self._chrome_band = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._chrome_band.add_css_class('pane-chrome-band')
        self._chrome_band.set_valign(Gtk.Align.START)
        self._chrome_band.append(self._toolbar_revealer)
        self._toolbar_separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        self._toolbar_separator.add_css_class('pane-toolbar-separator')
        self._chrome_band.append(self._toolbar_separator)

        # How far through the reading used to be a hairline under the toolbar,
        # inset to the reading card's corner radius. It has retired into the
        # pill: a progress line and a player are two answers to one question,
        # and the line only ever lived up here because there was nowhere else
        # to put it. The pill floats at the foot of the reading area — see
        # audio_pill.py, and the overlay assembly below.

        # Per-pane inline search bar (revealed below toolbar). All
        # widgets + state live inside PaneSearch — see pane_search.py.
        self._chrome_band.append(self._search.build_revealer())

        # Ensure the pane itself can be shrunk by the user without UI elements pushing it
        self.set_size_request(150, -1)

        # Native TextView
        self._view = BibleTextView()
        self._view.set_unit_rule(self._mark_current_unit)
        self._view.set_editable(False)
        self._view.set_cursor_visible(False)
        self._view.set_wrap_mode(Gtk.WrapMode.WORD)
        # Match the surrounding pane's background — the default libadwaita
        # theme paints `textview text` with @view_bg_color (a card-like
        # surface) which doesn't match the @window_bg_color of the
        # outer pane. Without this the text column reads as a lighter
        # rectangle inside a darker frame in dark mode, and as white-on-
        # cream in light mode. The .bible-view class flips both the
        # widget and its inner text area to transparent so they pick up
        # the pane's background instead.
        self._view.add_css_class('bible-view')
        self._view.set_left_margin(26)
        self._view.set_right_margin(26)
        self._view.set_top_margin(18)
        self._view.set_bottom_margin(18)
        self._view.set_pixels_below_lines(8)

        self._font_size    = settings.get('font_size')
        self._font_family  = settings.get('font_family')
        # Embedded 'related artifact' marker icons in the current chapter, kept
        # so they can be resized live when the reading font changes.
        self._artifact_markers = []
        self._line_spacing = settings.get('line_spacing')
        self._letter_spacing = settings.get('letter_spacing') or 0.0
        self._font_bold    = settings.get('font_bold')
        self._font_justify = settings.get('font_justify')
        self._text_color   = settings.get(f'text_color_{settings.get("color_scheme") or "default"}')
        self._bg_color     = valid_paper(
            settings.get(f'reading_bg_{settings.get("color_scheme") or "default"}'))
        self._evening_strength = 0.0   # night-light paper shift (window-fed)
        self._css_provider = Gtk.CssProvider()
        self._view.get_style_context().add_provider(
            self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._update_font_css()

        self._buffer = self._view.get_buffer()
        self._view.set_harmony(self._show_harmony)
        self._harmony_signs: list = []

        # The reading column is the app's main content, not a plain text box:
        # naming it DOCUMENT tells AT this is prose to be read, and gives the
        # per-verse state (_announce_verse_state) somewhere to hang. The find
        # bar's steppers are declared to act on it.
        a11y.set_role(self._view, Gtk.AccessibleRole.DOCUMENT)
        set_accessible_label(self._view, _('Reading view'))
        self._search.link_view(self._view)

        # Verse cursor keys. CAPTURE phase, and that is the whole point:
        # GtkTextView claims the arrow keys for its own cursor movement and
        # scrolling, so on the default BUBBLE phase ↑↓←→ never reached this
        # handler at all — the verse cursor and the word tier were dead in
        # the real app while [ and ], which the view does NOT claim, worked
        # fine. Real Orca found it; the unit tests could not, because they
        # call VerseCursor.on_key directly and never exercise the controller.
        #
        # Capturing is safe because the handler is strict about what it
        # owns: it returns False for every key it does not handle, and False
        # again at a chapter edge, so scrolling and every window shortcut
        # still fall through untouched.
        cursor_keys = Gtk.EventControllerKey.new()
        cursor_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        cursor_keys.connect('key-pressed', self._cursor.on_key)
        self._view.add_controller(cursor_keys)

        # Cap the reading column via dynamic left/right margins on the
        # TextView itself, not Adw.Clamp. TextView stays a direct Scrollable
        # child of ScrolledWindow (so scroll_to_iter() works for verse-flash
        # + cross-pane sync), and the vertical scrollbar sits at the pane's
        # outer edge rather than inside the column. _ReadingScrolledWindow
        # recomputes the margins on every size_allocate.
        # Pin the vertical scrollbar to always-visible so its gutter width
        # is reserved permanently. With AUTOMATIC policy the scrollbar can
        # flicker in/out when content height shifts (lexicon panel content
        # swap, cross-ref panel update, hover tag changes); under justified
        # wrapping that reflows the whole chapter, making a Strong's-word
        # click feel like it lands on a neighboring word.
        scrolled = _ReadingScrolledWindow(self._view, vexpand=True, hexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.ALWAYS)
        scrolled.set_child(self._view)
        scrolled.set_reading_width(int(settings.get('reading_width') or 540))
        scrolled.on_height_change = self._on_viewport_resized
        scrolled.on_margins_change = self._on_reading_margins_changed
        self._reading_scroll = scrolled

        # The reading-scroll handler and its intent tracking live on
        # ScrollKeeper (self._scroll); the value-changed signal is routed
        # there through the pane delegate.
        scrolled.get_vadjustment().connect('value-changed', self._on_reading_scroll)

        # User-intent scroll detection. value-changed alone can't tell the
        # reader's hand from layout churn: lazy validation keeps correcting
        # line-height estimates (and with them the adjustment) long after a
        # render, past any fixed ignore window. Only input says "the reader
        # moved": wheel/touchpad, scroll keys, or a scrollbar drag. Scroll
        # handling (in ScrollKeeper) treats value changes without recent input
        # as churn.
        wheel = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect('scroll', self._on_wheel_input)
        scrolled.add_controller(wheel)
        scroll_keys = Gtk.EventControllerKey.new()
        scroll_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll_keys.connect('key-pressed', self._on_scroll_key_input)
        scrolled.add_controller(scroll_keys)
        sb_drag = Gtk.GestureClick.new()
        sb_drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        sb_drag.connect('pressed', lambda *_a: self._scroll._on_scrollbar_pressed())
        sb_drag.connect('released', self._on_scrollbar_released)
        sb_drag.connect('cancel', self._on_scrollbar_released)
        scrolled.get_vscrollbar().add_controller(sb_drag)

        # Lexicon panel (hidden until a Strong's word is clicked).
        # Owns its own widgets, state, and navigation history; we just
        # compose it into the vertical Paned below the Bible text view.
        self._flash_timers = set()
        self._flash_anim = None   # the flash's fade-out, while it runs
        # _current_morph is a transient buffer: _on_left_click reads the
        # morph: tag at click time and stashes it here, so when window.py
        # later calls back via show_lexicon() we can pass it through to
        # LexiconPanel for the header decode. Cross-reference clicks
        # within the lex panel clear morph context on their own.
        self._current_morph = None
        # (chain, english_text) for the clicked word's source <w> tag.
        # Used by the lexicon header to display phrase context for
        # multi-Strong's / multi-word tags. Reset on every click and
        # on module change.
        self._current_phrase = (None, None)
        # Last verses/footnotes passed to _display, reused for re-theming
        # without IO.
        self._rendered_verses = None
        self._rendered_notes = {}

        # Content stack: the flowing reading view, or a lazily-attached card
        # view (catena, imagery, archaeology, genealogy, family, creeds,
        # harmony, interlinear). Both share the lexicon paned below.
        self._content_stack = Gtk.Stack()
        # Each child sizes to its own content, not to the widest sibling. A
        # homogeneous stack would pin the min-width-0 reading view to the
        # imagery/archaeology card widths (~280px), so the start child of the
        # non-shrinking lexicon paned could never narrow past that floor —
        # clipping genbook/devotional/archaeology text where Bibles reflow.
        self._content_stack.set_hhomogeneous(False)
        self._content_stack.add_named(scrolled, 'text')
        # Full-pane placeholder for "can't show content here" states
        # (unsupported module, wrong cipher key, passage not in this module).
        self._status_page = Adw.StatusPage()
        self._content_stack.add_named(self._status_page, 'status')
        init_child = self._content_child()
        if init_child in self._contents:
            self._ensure_card_reader(init_child)
        self._content_stack.set_visible_child_name(init_child)

        # Vertical paned: Bible text on top, lexicon panel on bottom (attached
        # lazily when the lexicon is first opened).
        # Styled as a soft "page" (rounded top, gentle surface, gutter margins)
        # so the two panes read as pages floating under the header band.
        self._lex_paned = ProportionalPaned(
            orientation=Gtk.Orientation.VERTICAL,
            fraction=0.72, min_fraction=0.2, max_fraction=0.9,
            vexpand=True, hexpand=True)
        self._lex_paned.add_css_class('reading-page')
        # Clip the scroll/lexicon to the page's rounded corners (square child
        # corners would otherwise poke past the 16px card edge).
        self._lex_paned.set_overflow(Gtk.Overflow.HIDDEN)
        # The devotional date bar heads the page, above the scroller: the
        # text view must stay the scroller's own child (see above).
        page_top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page_top.append(self._date_nav_revealer)
        page_top.append(self._content_stack)
        self._lex_paned.set_start_child(page_top)
        self._lex_paned.set_shrink_start_child(False)
        self._lex_paned.set_shrink_end_child(True)
        # The chrome band floats in a Gtk.Overlay, so its reveal/hide can
        # never move the text. Its steady height is reserved as a constant
        # top margin on the page card (_sync_view_top_margin), so the band
        # occupies its own strip above the card — visually identical to
        # the old in-flow layout when revealed.
        chrome_overlay = Gtk.Overlay(vexpand=True)
        chrome_overlay.set_child(self._lex_paned)
        chrome_overlay.add_overlay(self._chrome_band)
        # The listening pill floats in the same overlay, at the foot: it is
        # summoned, it persists while there is something to control, and it
        # never moves the text.
        chrome_overlay.add_overlay(self._audio.pill)
        self._chrome_overlay = chrome_overlay
        self.append(chrome_overlay)
        self._sync_view_top_margin()
        self._apply_reading_page_edge()

        # Enrich Ctrl+C / native copy: prepend the verse reference so
        # selections paste with citation context. Falls through to default
        # copy when nothing's selected or selection isn't anchored to a verse.
        self._view.connect('copy-clipboard', self._on_copy_clipboard)

        # Context Menu for Study Tools
        gesture = Gtk.GestureClick.new()
        gesture.set_button(3) # Right click
        # Set phase to CAPTURE so we get it before the TextView's internal menu handler
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect('pressed', self._on_right_click)
        self._view.add_controller(gesture)

        # Strong's word lookup on left click. We defer the actual lookup
        # to the 'released' signal: if it fires on 'pressed' and the
        # lexicon entry is in cache, the panel content swap reflows the
        # chapter before the user releases the mouse, and GTK's TextView
        # interprets press-at-A + release-at-B (same screen coords, but
        # the text under those coords moved) as a drag-select.
        self._pending_strong_click = None
        gesture_left = Gtk.GestureClick.new()
        gesture_left.set_button(1)
        gesture_left.connect('pressed', self._on_left_click)
        gesture_left.connect('released', self._on_left_release)
        self._view.add_controller(gesture_left)

        # Dictionary lookup on double-click — CAPTURE phase so n_press counts correctly
        # before the TextView's own selection gesture claims the event sequence
        gesture_dict = Gtk.GestureClick.new()
        gesture_dict.set_button(1)
        gesture_dict.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture_dict.connect('pressed', self._peek.on_dict_click)
        self._view.add_controller(gesture_dict)

        # Gesture to close search panel on click outside
        gesture_close_search_view = Gtk.GestureClick.new()
        gesture_close_search_view.set_button(1)
        gesture_close_search_view.connect('pressed', self._on_pane_click)
        self._view.add_controller(gesture_close_search_view)

        # Hover-only Strong's underline — apply a transient underline tag
        # to the word under the cursor, instead of a permanent underline
        # on every Strong's-tagged word in the chapter.
        self._strg_hover_range = None
        view_motion = Gtk.EventControllerMotion.new()
        view_motion.connect('motion', self._on_view_motion)
        view_motion.connect('leave', lambda _c: self._on_view_leave())
        self._view.add_controller(view_motion)

        # Ctrl+scroll over the reading area adjusts font size. Universal
        # text-reader / browser convention. Pinch zoom (touchpad) goes
        # through the same code path via GestureZoom below.
        zoom_scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL)
        zoom_scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        zoom_scroll.connect('scroll', self._on_zoom_scroll)
        self._view.add_controller(zoom_scroll)

        zoom_gesture = Gtk.GestureZoom.new()
        # GestureZoom reports scale=1.0 at the start of each new pinch;
        # reset our delta accumulator so a fresh gesture doesn't trigger
        # spurious zoom-out from its first scale-changed signal.
        zoom_gesture.connect(
            'begin', lambda *_: setattr(self, '_zoom_gesture_accum', 1.0))
        zoom_gesture.connect('scale-changed', self._on_zoom_gesture)
        self._view.add_controller(zoom_gesture)
        self._zoom_gesture_accum = 1.0

        # Re-render when system theme switches dark/light. Track the handler
        # IDs and disconnect on unrealize so a destroyed pane never leaks on
        # the process-wide StyleManager singleton.
        self._style_handlers = ()
        self._connect_style_manager()
        self.connect('realize', lambda _w: self._connect_style_manager())
        self.connect('unrealize', lambda _w: self._disconnect_style_manager())

        # Initial toolbar visibility based on what kind of module the
        # pane starts on. Without this, a session that ended on a
        # genbook or devotional re-opens with the verse-keyed chrome
        # (lock / chapter-note / search / copy) visible inappropriately.
        self._sync_chrome()

        if self._is_devotional:
            self._date_nav_revealer.set_visible(True)
            self._date_nav_revealer.set_reveal_child(True)
            self._sync_btn.set_active(True)
            GLib.idle_add(self._fetch_and_render_devotional)
        elif self._is_genbook:
            GLib.idle_add(self._genbook.fetch_and_render)
        elif (self._is_catena or self._is_imagery or self._is_archaeology
                or self._is_genealogy or self._is_family
                or self._is_creeds or self._is_harmony
                or self._is_interlinear):
            GLib.idle_add(self._fetch_and_render)

    def _on_pane_click(self, gesture, n_press, x, y):
        """Called when a pane or lexicon text view is clicked."""
        # A tap in the reading area brings the toolbar back (reading-app
        # convention). Reveal-only, not toggle: a tap should never hide chrome
        # mid-read (e.g. a Strong's-word click) — scrolling down does that.
        # Not at once: the header slides the page's top edge, and a peek the
        # same click opens would ride along with it. So wait until a
        # double-click can't be coming, and leave the header be if the click
        # opened a peek.
        if self._tap_reveal_timer:
            GLib.source_remove(self._tap_reveal_timer)
        self._tap_reveal_timer = GLib.timeout_add(
            self._click_settle_ms(), self._tap_reveal_fire)
        if self._on_click_outside_search:
            self._on_click_outside_search()

    def _on_reading_scroll(self, adj):
        self._scroll._on_reading_scroll(adj)
        self._peek.on_reading_scroll(adj.get_value())
        # Scroll-driven, so it follows the eye rather than the last click.
        # Cheap: a comparison unless the unit actually changed.
        self._update_current_unit()
        self._check_lit_end()

    def _click_settle_ms(self):
        """How long a click takes to play out: a double-click's window, or
        the panels it opens sliding in, whichever is longer."""
        return max(Gtk.Settings.get_default().get_property(
            'gtk-double-click-time'), motion.DURATION_STANDARD) + 50

    def _tap_reveal_fire(self):
        self._tap_reveal_timer = 0
        pop = self._peek.pop
        if pop is None or not pop.get_visible():
            self._reveal_chrome()
        return GLib.SOURCE_REMOVE

    def _set_chrome_revealed(self, reveal):
        self._chrome.set_revealed(reveal)

    def _animate_page_strip(self):
        self._chrome.animate_strip()

    def _on_viewport_resized(self):
        self._scroll._on_viewport_resized()

    def _schedule_anchor_capture(self, ms=250):
        self._scroll._schedule_anchor_capture(ms)

    def _on_wheel_input(self, controller, dx, dy):
        return self._scroll._on_wheel_input(controller, dx, dy)

    def _on_scroll_key_input(self, controller, keyval, keycode, state):
        return self._scroll._on_scroll_key_input(controller, keyval, keycode, state)

    def _on_scrollbar_released(self, *args):
        self._scroll._on_scrollbar_released(*args)

    def _mark_programmatic_scroll(self, ms=400):
        self._scroll._mark_programmatic_scroll(ms)

    def _sync_view_top_margin(self):
        self._chrome.sync_view_top_margin()

    def _reveal_chrome(self):
        self._chrome.reveal()

    def _on_copy_clipboard(self, view):
        """Intercept Ctrl+C (and any other path that emits copy-clipboard)
        to prepend the verse reference, so selections paste as
        'Book Ch:V[-V2] (Module)\\n<selected text>'. Falls through to the
        default copy when nothing's selected or the selection isn't
        anchored to any verse (e.g., in commentary headers / chapter title)."""
        bounds = self._buffer.get_selection_bounds()
        if not bounds:
            return
        start, end = bounds
        verses = self._verses_in_range(start, end)
        if not verses:
            return
        # Visible footnote letters are navigation, not part of a quotation.
        # Read around their tags without changing the buffer or its selection.
        # The divine name's small caps have no plain-text form, so a run set
        # in them is copied in capitals: LORD, as the page shows it, not the
        # "Lord" the buffer holds (see passage_export.quote_text).
        marker = self._buffer.get_tag_table().lookup(_FN_MARKER_TAG)
        pieces = []
        cursor = start.copy()
        while cursor.compare(end) < 0:
            stop = cursor.copy()
            if not stop.forward_to_tag_toggle(None) or stop.compare(end) > 0:
                stop = end.copy()
            if marker is None or not cursor.has_tag(marker):
                piece = self._buffer.get_text(cursor, stop, False)
                if self._smallcaps_divine and any(
                        tag.props.variant_set
                        and tag.props.variant == Pango.Variant.SMALL_CAPS
                        for tag in cursor.get_tags()):
                    piece = piece.upper()
                pieces.append(piece)
            cursor = stop
        text = ''.join(pieces).strip()
        if not text:
            return
        import passage_export
        ref = passage_export.rendered_reference(
            self._module, self._book, self._chapter, verses, localized=True)
        version = passage_export.version_label(self._module)
        enriched = f'{ref} ({version})\n{text}'
        view.get_clipboard().set(enriched)
        view.stop_emission_by_name('copy-clipboard')

    def _compute_module_flags(self):
        """Derive the module-mode flags from self._module. Called from
        __init__ and on every module change, so the two paths can't drift.

        catena and devotional modules aren't verse-keyed; Generic Books are
        tree-keyed (TOC + entries). The render path and the toolbar chrome
        (sync / chapter note / search / copy / date-nav) branch on these."""
        m = self._module
        # One source of truth for "which content source is this": the content
        # registry (content.py), instead of re-walking each bridge predicate
        # here. The registry's membership predicates are disjoint, so exactly
        # one key matches.
        tk = content.type_key(m)
        self._is_catena = tk == 'catena'
        self._is_imagery = tk == 'imagery'
        self._is_archaeology = tk == 'archaeology'
        self._is_genealogy = tk == 'genealogy'
        self._is_family = tk == 'family'
        self._is_creeds = tk == 'creeds'
        self._is_harmony = tk == 'harmony'
        self._is_interlinear = tk == 'interlinear'
        is_ebible = tk == 'ebible'
        if self._is_catena:
            self._module_type = 'Historical Commentaries'
        elif self._is_imagery:
            self._module_type = 'Bible Imagery'
        elif self._is_archaeology:
            self._module_type = 'Scripture in Stone'
        elif self._is_genealogy:
            self._module_type = 'The Book of Generations'
        elif self._is_family:
            self._module_type = 'The Bible Family Tree'
        elif self._is_creeds:
            self._module_type = 'The Creeds'
        elif self._is_harmony:
            self._module_type = 'The Harmony of the Gospels'
        elif self._is_interlinear:
            self._module_type = 'Interlinear'
        elif is_ebible:
            self._module_type = 'Biblical Texts'
        else:
            self._module_type = sword_bridge.module_type(m)
        self._is_devotional = (
            not self._is_catena and not self._is_imagery
            and not self._is_archaeology and not self._is_genealogy
            and not self._is_family and not self._is_creeds
            and not self._is_harmony and not self._is_interlinear
            and not is_ebible
            and sword_bridge.is_devotional_module(m))
        self._is_genbook = (
            not self._is_catena and not self._is_imagery
            and not self._is_archaeology and not self._is_genealogy
            and not self._is_family and not self._is_creeds
            and not self._is_harmony and not self._is_interlinear
            and not is_ebible
            and self._module_type == 'Generic Books')
        # The active content strategy. Card modes are registry-keyed; the
        # text-view modes are picked by the finer flags, in the same order
        # the render dispatch used to test them.
        card = self._contents.get(tk)
        if card is not None:
            self._content = card
        elif self._is_devotional:
            self._content = self._text_content['devotional']
        elif self._is_genbook:
            self._content = self._text_content['genbook']
        elif self._is_verse_navigable():
            self._content = self._text_content['bible']
        else:
            self._content = self._text_content['unsupported']

    def _content_child(self):
        """Which content-stack child the current module renders into."""
        return self._content.stack_child

    def _sync_chrome(self):
        """The toolbar for the module on screen, at start-up and on every
        module change. Chapter note, search, Copy chapter and the passage
        button only mean something on a verse-keyed chapter; the catena
        follows the Bible beside it, so it keeps the lock and nothing else;
        a devotional gets its date bar and a generic book its TOC."""
        keyed = self._is_verse_navigable()
        self._update_sync_visible()
        self._chapter_note_btn.set_visible(keyed)
        self._search.button.set_visible(keyed or self._is_genbook)
        self._search.sync_mode(self._is_genbook)
        self._copy_chapter_btn.set_visible(keyed)
        self._passage_btn.set_visible(keyed)
        self._genbook.update_visibility(self._is_genbook)

    def place_label(self):
        """What the header names while this pane is in view: None for a
        pane that follows the chapter, else the resource's own place, since
        its book and chapter are the last ones read, not what is on screen."""
        if (self._is_verse_navigable() or self._is_catena
                or self._is_imagery or self._is_interlinear):
            return None
        if self._is_devotional:
            return self._date_label.get_text()
        if self._is_genbook and self._genbook.entry:
            # The page's own title: the last segment, as GenbookReader shows it.
            segs = [s for s in self._genbook.entry.split('/') if s]
            if segs:
                return segs[-1].replace('_', ' ')
        if self._is_creeds:
            return _(creeds.TITLES.get(self._creeds.current_creed(), ''))
        if self._is_harmony:
            s = harmony.section(self._harmony.current_section() or '')
            if s:
                return s.get('heading', '')
        return sword_bridge.display_name(self._module)

    def _place_changed(self):
        if self.on_place_changed:
            self.on_place_changed()

    def _is_verse_navigable(self):
        """Verse-based navigation only makes sense for Bibles and commentaries.
        Lexicons, dictionaries, and generic books (e.g. Didache) don't have
        a book/chapter/verse key space — feeding them one would render
        unrelated content as though it matched the requested reference."""
        return (
            self._module_type in ('Biblical Texts', 'Commentaries')
            and not self._is_devotional
        )

    def load_reference(self, book, chapter):
        # Track the window's location even when sync is locked — so toggling
        # back to "Following" can catch up to where the rest of the app is.
        self._window_book = book
        self._window_chapter = chapter
        self._window_target_verse = None
        if self._sync_btn.get_active():
            return
        if self._is_family:
            self._family_tree.read.follow((book, chapter, 1))
            return
        if self._is_catena or self._is_imagery or self._is_interlinear:
            self._book = book
            self._chapter = chapter
            self._selected_verse = None  # no verse context yet → defaults to 1
            self._fetch_and_render()
            return
        if not self._is_verse_navigable():
            return
        self._book = book
        self._chapter = chapter
        self._fetch_and_render()

    def load_reference_at_verse(self, book, chapter, verse):
        self._window_book = book
        self._window_chapter = chapter
        self._window_target_verse = verse
        if self._sync_btn.get_active():
            return
        if self._is_family:
            self._family_tree.read.follow((book, chapter, verse or 1))
            return
        if self._is_catena or self._is_imagery or self._is_interlinear:
            self._book = book
            self._chapter = chapter
            self._selected_verse = verse
            self._fetch_and_render()
            return
        if not self._is_verse_navigable():
            return
        self._book = book
        self._chapter = chapter
        self._target_verse = verse
        self._fetch_and_render()

    def _update_font_css(self):
        weight = 'bold' if self._font_bold else 'normal'
        # Expand the generic 'serif' default into a curated reading stack;
        # respect any explicit family the user has chosen.
        if self._font_family == 'serif':
            family_decl = READING_SERIF_STACK
        else:
            family_decl = f"'{self._font_family}', serif"
        dark = Adw.StyleManager.get_default().get_dark()
        # Reading "paper" surface. Must stay OPAQUE so scrolling repaints a fill
        # (the scroll-trail fix). A user-chosen paper (preset or custom) wins;
        # otherwise a soft warm paper in light mode, and in dark mode the static
        # .bible-view @view_bg_color rule (surface=None, no override needed).
        if self._bg_color:
            surface = self._bg_color
        elif not dark:
            surface = '#f7f4ee'
        else:
            surface = None
        # Evening paper (opt-in, follows Night Light): warm/dim the resolved
        # surface. Display-time only — stored paper preferences are never
        # touched. The dark default (surface=None → @view_bg_color) blends
        # from its concrete Adwaita value so dark mode shifts too.
        if self._evening_strength > 0.0:
            import night_light
            surface = night_light.dusk_blend(
                surface or ('#1e1e1e' if dark else '#f7f4ee'),
                self._evening_strength)
        # Ink: an explicit user choice wins; otherwise auto-derive from the paper
        # (warm-light on dark papers, warm dark sharing the paper's hue on light).
        if self._text_color:
            ink = self._text_color
        else:
            ink = auto_reading_ink(surface or ('#1e1e1e' if dark else '#f7f4ee'))
        # The whole buffer reflows when this loads — adjustment churn from
        # it must not flip the auto-hiding toolbar.
        self._mark_programmatic_scroll()
        # Tracking in em, not px, so it holds its proportion when the reader
        # changes size — 0.06em is 0.06em at 10pt and at 20pt, where a px
        # value would be tight type at one end and loose at the other.
        # Omitted entirely at 0, so a reader who has not asked for tracking
        # gets the face exactly as its designer set it.
        tracking = (f"letter-spacing: {self._letter_spacing:.2f}em; "
                    if self._letter_spacing else '')
        css = (f"textview {{ font-family: {family_decl}; "
               f"font-size: {self._font_size}pt; "
               f"font-weight: {weight}; "
               f"line-height: {self._line_spacing}; "
               f"{tracking}"
               f"color: {ink}; }}")
        # Higher specificity than the static .bible-view rule, so when emitted
        # the chosen/derived surface wins.
        if surface:
            css += (" textview.bible-view, textview.bible-view text "
                    f"{{ background-color: {surface}; }}")
        self._css_provider.load_from_data(css.encode())
        styles.set_reading_size(self._font_size)
        # The muted ink and the link blue are worked out from this paper;
        # carry a new paper onto the spans already drawn. The first call
        # comes from __init__, before there is a buffer or anything drawn.
        buf = getattr(self, '_buffer', None)
        if buf is not None:
            table = buf.get_tag_table()
            for name, hexcol in self._paper_ink(dark).items():
                tag = table.lookup(name)
                if tag is not None:
                    tag.set_property('foreground', hexcol)
        # The pill is cast from the same paper and ink. Its own provider,
        # because this one is on the text view and would never reach a
        # sibling in the overlay.
        self._audio.pill.set_appearance(
            surface or ('#1e1e1e' if dark else '#f7f4ee'), ink)
        # The focus veil is the same paper, laid back over the text it quiets,
        # so it reads as unlit page rather than as a grey wash.
        self._view.set_focus_paper(
            surface or ('#1e1e1e' if dark else '#f7f4ee'),
            FOCUS_DIM if self._focus_unit else 0.0)
        # Resize the embedded artifact markers live with the reading font — no
        # re-render needed (the text reflows via the CSS above on its own).
        px = self._artifact_icon_px()
        for img in getattr(self, '_artifact_markers', ()):
            img.set_pixel_size(px)
        just = Gtk.Justification.FILL if self._font_justify else Gtk.Justification.LEFT
        self._view.set_justification(just)
        # Poetry hang/step distances are em-derived — track the font size.
        self._sync_poetry_tags()
        # Font size / line spacing changed the layout the highlight bands are
        # measured against — repaint them.
        self._view.queue_draw()

    def set_evening_strength(self, strength):
        """Evening-paper shift strength (0 = neutral). Tone-only: reloads
        the font CSS with a blended surface; no re-render, no scroll."""
        if strength == self._evening_strength:
            return
        self._evening_strength = strength
        self._update_font_css()

    def set_appearance(self, **kwargs):
        if 'font_size'    in kwargs: self._font_size    = kwargs['font_size']
        if 'font_family'  in kwargs: self._font_family  = kwargs['font_family']
        if 'line_spacing' in kwargs: self._line_spacing = kwargs['line_spacing']
        if 'letter_spacing' in kwargs: self._letter_spacing = kwargs['letter_spacing']
        if 'font_bold'    in kwargs: self._font_bold    = kwargs['font_bold']
        if 'font_justify' in kwargs: self._font_justify = kwargs['font_justify']
        if 'text_color'   in kwargs: self._text_color   = kwargs['text_color']
        if 'bg_color'     in kwargs: self._bg_color     = valid_paper(kwargs['bg_color'])
        self._update_font_css()
        if 'line_spacing' in kwargs:
            self._sync_dropcap_height()
        # The card-mode documents scale with the same reading font size;
        # only instantiated ones need updating now (lazily built ones apply
        # self._font_size on creation).
        for key, content_mode in self._contents.items():
            if key in self._card_readers:
                content_mode.apply_font_size(self._font_size)

    def set_font_size(self, size):
        self.set_appearance(font_size=size)

    def set_reading_width(self, px):
        self._reading_scroll.set_reading_width(int(px))

    def set_reading_margin(self, px):
        self._reading_scroll.set_base_margin(px)

    # ── Presentation-mode accessors ───────────────────────────────────────────
    def current_passage(self):
        """(book, chapter, translation, verses) for this pane's current chapter,
        or None when it isn't showing a navigable Bible/commentary chapter.
        `book` stays canonical English (the cross-chapter navigator and SWORD
        keys need it); `verses` is the same [(verse, source_html), …] the
        reading view drew, so presentation reuses the fetched text without
        re-hitting SWORD."""
        if not self._is_verse_navigable() or not self._rendered_verses:
            return None
        # Bibles only — a commentary returns the same multi-verse block for
        # every verse in a section, which would project as a wall of repeats.
        if self._module_type != 'Biblical Texts':
            return None
        # An out-of-coverage chapter (e.g. an NT-only module on an OT book) is
        # kept in _rendered_verses as empty entries; don't present a blank.
        if not any(re.sub(r'<[^>]+>', '', str(h)).strip()
                   for _v, h in self._rendered_verses):
            return None
        translation = sword_bridge.display_name(self._module)
        return self._book, self._chapter, translation, self._rendered_verses

    def current_verse(self):
        """The verse the reader is focused on (or None), so presentation can
        open on the page holding it rather than always at the chapter top."""
        return self._selected_verse

    def _paper_ink(self, dark):
        """theme_ink for the paper this pane shows: the muted ink and the
        link blue worked out from it, at 7:1 under high contrast."""
        look = self.reading_appearance(self._evening_strength)
        hc = Adw.StyleManager.get_default().get_high_contrast()
        ink = theme_ink(dark)
        paper, text = look['surface'], look['ink']
        # A stored colour can be junk (the stress harness writes ints); CSS
        # shrugs it off, the arithmetic here would not. Default paper, then.
        if not (_is_hex(paper) and _is_hex(text)):
            return ink
        ink.update(paper_inks(paper, text, dark,
                              HIGH_CONTRAST if hc else SMALL_TEXT_CONTRAST))
        return ink

    def reading_appearance(self, evening_strength=0.0):
        """The effective paper / ink / serif this pane reads with, so the
        presentation surface can mirror it (opaque bg — a fullscreen slide
        can't fall through to @view_bg_color the way the docked view does).
        `evening_strength` optionally applies the Night Light dusk blend
        (the Today page follows it; presentation deliberately doesn't) —
        auto ink then re-derives from the blended paper, matching
        _update_font_css."""
        dark = Adw.StyleManager.get_default().get_dark()
        if self._bg_color:
            surface = self._bg_color
        elif not dark:
            surface = '#f7f4ee'
        else:
            surface = '#1e1e1e'
        if evening_strength > 0.0:
            import night_light
            surface = night_light.dusk_blend(surface, evening_strength)
        ink = self._text_color or auto_reading_ink(surface)
        family = (READING_SERIF_STACK if self._font_family == 'serif'
                  else f"'{self._font_family}', serif")
        return {
            'surface': surface, 'ink': ink, 'family': family,
            'bold': self._font_bold, 'font_size': self._font_size,
        }

    def _on_copy_chapter(self, _btn):
        """Copy this pane's current chapter to clipboard as plain text:
        'Book Chapter\\n\\nN verse text\\nN verse text…'."""
        if not self._is_verse_navigable():
            if self._on_toast:
                self._on_toast(_('Copy chapter works on Bibles and commentaries only'))
            return
        book, chapter, module = self._book, self._chapter, self._module

        def fetch(_task):
            verses = content.load_chapter(module, book, chapter)
            lines = [f'{book_label(book)} {chapter}', '']
            for v_num, html in verses:
                plain = re.sub(r'<[^>]+>', '', str(html)).strip()
                if plain:
                    printed = sword_bridge.printed_verse(module, book,
                                                         chapter, v_num)
                    lines.append(f'{printed} {plain}')
            return '\n'.join(lines) + '\n'

        def failed(e):
            if self._on_toast:
                self._on_toast(_("Couldn't load chapter — {error}").format(error=e))

        tasks.submit(
            key=f'copy-chapter:{id(self)}',
            work=fetch,
            apply=lambda text: self._finish_copy_chapter(text, book, chapter),
            on_error=failed)

    def _finish_copy_chapter(self, text, book, chapter):
        self._view.get_clipboard().set(text)
        if self._on_toast:
            self._on_toast(_('Copied {ref}').format(ref=f'{book_label(book)} {chapter}'))
        return GLib.SOURCE_REMOVE

    #: True while this is the only pane on screen (single-pane view).
    _alone = False

    def set_alone(self, alone):
        self._alone = alone
        self._update_sync_visible()

    def _update_sync_visible(self):
        """The lock only means something beside another pane, so a pane on
        its own hides it — unless it is on, when hiding it would leave the
        pane ignoring navigation with no way to see why or undo it."""
        kind = (self._is_verse_navigable() or self._is_catena
                or self._is_imagery or self._is_interlinear)
        self._sync_btn.set_visible(
            kind and (not self._alone or self._sync_btn.get_active()))

    def _on_sync_toggled(self, btn, _param):
        locked = btn.get_active()
        btn.set_icon_name('scriptura-changes-prevent-symbolic' if locked else 'scriptura-changes-allow-symbolic')
        btn.set_tooltip_text(_('Locked — not following navigation') if locked
                             else _('Following navigation'))
        self._update_sync_visible()
        # When re-enabling "Following navigation", catch up to wherever the rest
        # of the app has navigated to since the lock was applied.
        if not locked and getattr(self, '_window_book', None):
            wb, wc = self._window_book, self._window_chapter
            if (self._book, self._chapter) != (wb, wc):
                self._book = wb
                self._chapter = wc
                self._target_verse = getattr(self, '_window_target_verse', None)
                self._fetch_and_render()

    def set_lexicon_enabled(self, enabled):
        if self._lexicon_enabled == enabled:
            return
        self._lexicon_enabled = enabled
        # No re-render: the toggle changes only which TextTags exist, never
        # the text itself — Strong's tags are applied over the finished
        # buffer (step 5 of _display). Tag/untag in place so the reading
        # position physically cannot move. Non-Bible content never carries
        # Strong's tags, so there is nothing to do for it at all.
        if (self._rendered_verses is None
                or self._module_type != 'Biblical Texts'):
            return
        if enabled:
            self._tag_strong_words_in_place()
        else:
            self._remove_strong_tags()

    def _tag_strong_words_in_place(self):
        """Apply Strong's/morph/phrase tags to the already-rendered chapter,
        verse by verse, using the source HTML kept in _rendered_verses."""
        if not self._on_word_click:
            return
        table = self._buffer.get_tag_table()
        for verse, html in self._rendered_verses:
            tag = table.lookup(f'vnum_{verse}')
            if tag is None:
                continue
            start = self._buffer.get_start_iter()
            if not start.has_tag(tag) and not start.forward_to_tag_toggle(tag):
                continue
            end = start.copy()
            end.forward_to_tag_toggle(tag)
            self._tag_strong_words(start, end, html)

    def _remove_strong_tags(self):
        """Drop all Strong's-related tags (and the hover underline) from the
        buffer — removing them from the tag table detaches them from the
        text and keeps the table from accumulating stale entries."""
        self._clear_strg_hover()
        table = self._buffer.get_tag_table()
        to_remove = []

        def _collect(tag, _user_data):
            name = tag.get_property('name') or ''
            if name.startswith(('strg:', 'morph:', 'phrase:')):
                to_remove.append(tag)

        table.foreach(_collect, None)
        for tag in to_remove:
            table.remove(tag)

    def _capture_scroll_anchor(self):
        return self._scroll._capture_scroll_anchor()

    def _apply_scroll_anchor(self, anchor):
        return self._scroll._apply_scroll_anchor(anchor)

    def _find_topmost_visible_verse(self):
        return self._scroll._find_topmost_visible_verse()

    def reading_verse(self):
        """The verse the reader is on, for the Back history: the selected
        verse while it is on screen, else the top one. None before a
        render."""
        top = self._scroll._find_topmost_visible_verse()
        sel = self._selected_verse
        if sel is None or top is None:
            return top
        bottom = self._scroll._verse_at_window_y(self._view.get_height() - 4)
        if top <= sel and (bottom is None or sel <= bottom):
            return sel
        return top

    def _resolve_present_verse(self, verse_num):
        return self._scroll._resolve_present_verse(verse_num)

    def _scroll_to_verse_silent(self, verse_num):
        return self._scroll._scroll_to_verse_silent(verse_num)

    # Forwarding to ScrollKeeper so the many render / navigation call sites
    # that read or clear the reading locus (and bump the render generation on
    # every buffer rebuild) are untouched by the extraction.
    @property
    def _reading_anchor(self):
        return self._scroll._reading_anchor

    @_reading_anchor.setter
    def _reading_anchor(self, value):
        self._scroll._reading_anchor = value

    @property
    def _anchor_seq(self):
        return self._scroll._anchor_seq

    @_anchor_seq.setter
    def _anchor_seq(self, value):
        self._scroll._anchor_seq = value

    # ── Per-pane search delegators (PaneSearch owns the real state) ──────

    @property
    def _pane_search_rev(self):
        """Window code (Ctrl+F / F3) reads this revealer's `get_reveal_child`
        to decide which surface owns the active search. Kept on the pane
        for compat; the real widget lives inside `self._search`."""
        return self._search.revealer

    @property
    def _pane_search_results(self):
        return self._search.results

    @property
    def _pending_search_highlight(self):
        return self._search.pending_highlight

    @_pending_search_highlight.setter
    def _pending_search_highlight(self, value):
        if value is None:
            self._search._pending_highlight = None
        else:
            q, case = value
            self._search.stash_pending_highlight(q, case)

    def step_pane_search_result(self, prev=False):
        return self._search.step(prev=prev)

    # Tags whose names start with these prefixes are chapter-scoped: a
    # fresh set is created on every render (vnum_N for verse anchors,
    # strg:GNNNN for Strong's words, morph:robinson:… for Greek
    # morphology, phrase:G1+G2 for multi-Strong's segments, devref:OSIS
    # for commentary references). Without explicit cleanup the tag table
    # grows unbounded across navigations — set_text('') removes content
    # but tags persist, and set_priority() then becomes O(N) in tag count.
    _CHAPTER_SCOPED_TAG_PREFIXES = ('vnum_', 'strg:', 'morph:', 'phrase:',
                                    'devref:', 'fnote:')

    def _clear_chapter_scoped_tags(self):
        # Every buffer rebuild passes through here — invalidate any
        # in-flight scroll-anchor corrections aimed at the old layout.
        self._anchor_seq += 1
        # The keyboard cursor holds buffer offsets and a cache of the vnum_
        # tags being removed just below, both of which describe the outgoing
        # buffer. Same seam, same reason.
        self._cursor.on_render()
        table = self._buffer.get_tag_table()
        to_remove = []

        def _collect(tag, _user_data):
            name = tag.get_property('name') or ''
            if name.startswith(self._CHAPTER_SCOPED_TAG_PREFIXES):
                to_remove.append(tag)

        table.foreach(_collect, None)
        for tag in to_remove:
            table.remove(tag)

    def _fetch_and_render(self):
        # An open peek points at words this render replaces, and a note
        # peek's Edit would write to whatever chapter comes next.
        self._peek.dismiss()
        self._rendered_verses = None
        self._clear_harmony_signs()
        # Only a chapter fetch sets it again; any other render (devotional,
        # card, book) supersedes one in flight whose apply is then dropped.
        self._render_pending = False
        self._audio.sync()
        # Chapter audio stops above on every render. The devotional player must
        # too when the pane is no longer a devotional — otherwise Spurgeon's
        # reading plays on after a switch to a Bible, its controls gone with
        # the date bar. A devotional render stops/re-offers it below, via
        # _fetch_and_render_devotional → the devotional surface's sync.
        if not self._is_devotional:
            self._devot_audio.stop()
        child = self._content_child()
        if isinstance(self._contents, dict) and child in self._contents:
            self._ensure_card_reader(child)
        self._content_stack.set_visible_child_name(child)
        # One dispatch: the active PaneContent renders itself. Card modes
        # render into their own stack child (verse-synced from the partnered
        # Bible); the text-view modes (Bible/commentary core, devotional,
        # generic book, unsupported placeholder) render into 'text'.
        self._content.render()

    def _render_bible_chapter(self):
        """Async-load the current verse-keyed chapter (Bible or commentary)
        and hand the verses + footnotes to _display."""
        book, chapter, module = self._book, self._chapter, self._module
        # Last-write-wins across overlapping fetches. The location guard in
        # _display can't catch two renders of the SAME chapter (e.g. rapid
        # footnote toggling faster than the fetch): the first consumed the
        # scroll restore, the late one found none and jumped to the chapter
        # start. Only the most recently requested render may display — the
        # runner's per-pane key carries that; a failed load keeps the
        # current text (details in the log).
        def fetch(_task):
            verses = content.load_chapter(module, book, chapter)
            if ebible_bridge.is_ebible_module(module):
                notes = ebible_bridge.chapter_footnotes(module, book, chapter)
                heads = {}
                titles = {}
            else:
                notes = sword_bridge.chapter_footnotes(module, book, chapter)
                heads = sword_bridge.chapter_headings(module, book, chapter)
                titles = sword_bridge.chapter_titles(module, book, chapter)
            return verses, notes, heads, titles

        # Read by the window, which holds the Today page's exit until the
        # chapter under it is in: a fade that runs through the render drops
        # every frame of it.
        self._render_pending = True
        task = tasks.submit(
            f'chapter:{id(self)}', fetch,
            lambda res: self._display(res[0], book, chapter, module,
                                      res[1], task, headings=res[2],
                                      titles=res[3]),
            on_error=lambda _exc: setattr(self, '_render_pending', False))

    def _show_status_page(self, icon, title, description, action=None):
        self._cancel_all_flashes()
        self._buffer.set_text('')
        self._clear_chapter_scoped_tags()
        self._status_page.set_icon_name(icon)
        self._status_page.set_title(title)
        self._status_page.set_description(description)
        self._status_page.set_child(self._status_action_button(action))
        self._content_stack.set_visible_child_name('status')

    def _status_action_button(self, action):
        """Optional centred pill button for a status page (or None) — turns a
        dead-end placeholder into something the user can act on."""
        if action is None:
            return None
        label, callback = action
        btn = Gtk.Button(label=label)
        btn.add_css_class('pill')
        btn.add_css_class('suggested-action')
        btn.set_halign(Gtk.Align.CENTER)
        btn.connect('clicked', lambda _b: callback())
        return btn

    def _display_unsupported_module(self):
        self._show_status_page(
            'scriptura-dialog-information-symbolic', self._module,
            _('This module isn’t organized by book and chapter, so it can’t be '
              'read in this pane. Pick a Bible or commentary to read here.'),
            action=(_('Choose another module'),
                    lambda: self._picker.menu_button.popup()))

    def _display_cipher_locked(self):
        """Shown when an encrypted module's content decrypts to gibberish —
        the cipher key is wrong or missing. Pairs with the window's
        'Edit Key' toast."""
        action = ((_('Edit Key'), lambda: self._on_edit_cipher(self._module))
                  if self._on_edit_cipher is not None else None)
        self._show_status_page(
            'scriptura-dialog-password-symbolic', self._module,
            _('This module’s content isn’t readable — the cipher key may be '
              'incorrect.'),
            action=action)

    def _display_empty_chapter(self, book, chapter):
        """Show a friendly hint when the current module has no content
        for the requested book/chapter — typically NT-only modules
        (SBLGNT, MorphGNT) navigated to an OT passage, or vice versa."""
        if book in sword_bridge.DEUTEROCANON:
            if sword_bridge.module_has_book(self._module, book):
                # The module carries the book but prints nothing here.
                # KJVA's Additions to Esther 1-9 are the case: single-verse
                # '…' placeholders, because that material is set inside
                # Esther itself.
                body = _('{module} has no text under this chapter.').format(
                    module=self._module)
            else:
                # Not a coverage gap. Saying the module "follows a canon of
                # 66 books" was worse than vague — it is false of Wycliffe,
                # which carries nine of these books and simply lacks this
                # one. Name the book, not the canon.
                body = _('%s isn’t in this translation.') % book_label(book)
        else:
            body = _('{module} doesn’t include this passage. Some modules cover '
                     'only the Old or New Testament — pick a Bible with full '
                     'coverage.').format(module=self._module)
        self._show_status_page(
            'scriptura-dialog-information-symbolic', f'{book_label(book)} {chapter}',
            body,
            action=(_('Choose another module'),
                    lambda: self._picker.menu_button.popup()))
        self._view.scroll_to_iter(self._buffer.get_start_iter(), 0.0, False, 0, 0)

    def _fetch_and_render_devotional(self):
        module = self._module
        date_obj = self._devotional_date
        self._date_label.set_text(format_date_heading(date_obj))
        self._place_changed()
        self._devot_audio.sync()

        tasks.submit(
            key=f'devotional:{id(self)}',
            work=lambda _t: sword_bridge.get_devotional_raw(module, date_obj),
            apply=lambda raw: self._display_devotional(raw, module, date_obj),
            on_error=lambda e: self._display_devotional(None, module, date_obj, e))

    def _display_devotional(self, raw, module, date_obj, error=None):
        if module != self._module or date_obj != self._devotional_date:
            return GLib.SOURCE_REMOVE
        dark = Adw.StyleManager.get_default().get_dark()
        self._cancel_all_flashes()
        self._buffer.set_text('')
        self._clear_chapter_scoped_tags()
        if raw:
            import devotional
            devotional.render_osis(self._buffer, raw, dark)
        else:
            text = (_("Couldn't read {module} — {error}").format(
                        module=module, error=error)
                    if error is not None else _('No entry found for this date.'))
            self._buffer.insert_markup(
                self._buffer.get_end_iter(),
                '<span foreground="gray">'
                + GLib.markup_escape_text(text)
                + '</span>', -1)
        self._view.get_vadjustment().set_value(0)
        return GLib.SOURCE_REMOVE

    def stop_audio(self):
        """Silence both spoken-reading players. Called when the pane is hidden
        (split collapsed, narrow-mode pane switch) so audio never plays on from
        a surface the reader can no longer see or reach the controls on."""
        self._audio.stop()
        self._devot_audio.stop()

    def set_show_audio(self, _active):
        """Re-evaluate both spoken-reading controls after the Advanced toggle.
        Each sync consults the setting and either offers or withdraws its
        control for the pane's current content, so re-running them is enough
        in both directions."""
        self._audio.sync()
        self._devot_audio.sync()

    def _go_devotional_day(self, delta, reset=False):
        if reset:
            self._devotional_date = _date.today()
        else:
            self._devotional_date += timedelta(days=delta)
        self._fetch_and_render_devotional()

    def _save_position_to_module_state(self):
        """Snapshot the pane's current position into module_positions.
        Called before any transition that would otherwise drop the
        current scroll (module change, app close)."""
        if not self._module:
            return
        if self._is_genbook:
            self._genbook.save_position()
        elif self._is_verse_navigable():
            v = self._find_topmost_visible_verse()
            if v:
                module_positions.remember_verse_position(
                    self._module, self._book, self._chapter, v)

    def _artifact_icon_px(self):
        # Match the reading font (pt) at text height; ×1.4 ≈ the glyph em-box.
        return max(14, int(self._font_size * 1.4))

    def _insert_artifact_marker(self, verse):
        """Embed a tiny clay amphora icon at the end of `verse`, linking to the
        Scripture-in-Stone gallery. A real widget (anchored in the text) rather
        than a font glyph, so it always renders and clicks directly."""
        self._buffer.insert(self._buffer.get_end_iter(), ' ')
        anchor = self._buffer.create_child_anchor(self._buffer.get_end_iter())
        img = Gtk.Image.new_from_icon_name('scriptura-artifact-symbolic')
        # Scale the icon to the current reading font so it sits at text height
        # (font_size is in pt; ×1.4 ≈ the glyph em-box in px).
        img.set_pixel_size(self._artifact_icon_px())
        self._artifact_markers.append(img)
        btn = Gtk.Button(child=img)
        btn.add_css_class('flat')
        btn.add_css_class('artifact-marker')
        # Keyboard/AT users need to reach the marker; an inline icon-only
        # control also needs an explicit accessible name (the tooltip isn't one).
        btn.set_can_focus(True)
        btn.set_valign(Gtk.Align.CENTER)
        title = archaeology_bridge.artifact_title(self._book, self._chapter, verse)
        btn.set_tooltip_text((title + '\n' if title else '')
                             + _('Open it in Scripture in Stone'))
        set_accessible_label(btn, title or _('Related artifact'))
        if self._on_open_artifact:
            btn.connect(
                'clicked',
                lambda *_a, v=verse: self._on_open_artifact(
                    self, self._book, self._chapter, v))
        self._view.add_child_at_anchor(btn, anchor)

    def _insert_lineage_marker(self, verse):
        """A small clickable mark beside a verse whose people the genealogy
        charts draw, opening The Book of Generations at that line. Same shape
        and same machinery as the artifact marker — an embedded icon rather
        than a font glyph, so it renders in every reading font."""
        self._buffer.insert(self._buffer.get_end_iter(), ' ')
        anchor = self._buffer.create_child_anchor(self._buffer.get_end_iter())
        img = Gtk.Image.new_from_icon_name('scriptura-genealogy-symbolic')
        img.set_pixel_size(self._artifact_icon_px())
        self._artifact_markers.append(img)
        btn = Gtk.Button(child=img)
        btn.add_css_class('flat')
        btn.add_css_class('artifact-marker')
        btn.set_can_focus(True)
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_tooltip_text(_('This line is drawn — open The Book of '
                               'Generations'))
        set_accessible_label(btn, _('Line of descent'))
        if self._on_open_lineage:
            btn.connect(
                'clicked',
                lambda *_a, v=verse: self._on_open_lineage(
                    self, self._book, self._chapter, v))
        self._view.add_child_at_anchor(btn, anchor)

    def _insert_creed_marker(self, verse):
        """A small clickable mark beside a verse whose words a creed uses,
        opening The Creeds at that line. The lineage marker's shape and
        machinery; clay, like the other marks that leave the Bible."""
        self._buffer.insert(self._buffer.get_end_iter(), ' ')
        anchor = self._buffer.create_child_anchor(self._buffer.get_end_iter())
        img = Gtk.Image.new_from_icon_name('scriptura-creeds-symbolic')
        img.set_pixel_size(self._artifact_icon_px())
        self._artifact_markers.append(img)
        btn = Gtk.Button(child=img)
        btn.add_css_class('flat')
        btn.add_css_class('artifact-marker')
        btn.set_can_focus(True)
        btn.set_valign(Gtk.Align.CENTER)
        said = creeds.mark_tooltip(self._book, self._chapter, verse)
        btn.set_tooltip_text(said + '\n' + _('Open it in The Creeds'))
        set_accessible_label(btn, said or _('Said in the creeds'))
        if self._on_open_creed:
            btn.connect(
                'clicked',
                lambda *_a, v=verse: self._on_open_creed(
                    self, self._book, self._chapter, v))
        self._view.add_child_at_anchor(btn, anchor)

    def _apply_harmony_sign(self, r):
        """Mark the verse number where a harmony section begins, and note
        the sign for the view to paint. The tag carries nothing visible; it
        wakes the view's paint pass."""
        table = self._buffer.get_tag_table()
        tag = table.lookup('_harmony_sign') or self._buffer.create_tag(
            '_harmony_sign')
        start = self._buffer.get_iter_at_mark(r.start_mark)
        self._buffer.apply_tag(tag, start,
                               self._buffer.get_iter_at_mark(r.text_mark))
        sids = r.harmony_sids or ((r.harmony_sid,) if r.harmony_sid else ())
        for sid in sids:
            self._harmony_signs.append((self._buffer.create_mark(None, start, True),
                                        sid, harmony.told(sid),
                                        self._harmony_here))

    def _clear_harmony_signs(self):
        """Forget the last chapter's signs. They keep marks of their own
        (the render deletes each verse's marks once the verse is decorated),
        and every render clears them: a devotional or a book written into
        the same view would otherwise wear a Gospel chapter's signs."""
        for mark, *_rest in self._harmony_signs:
            if not mark.get_deleted():
                self._buffer.delete_mark(mark)
        self._harmony_signs = []
        self._view.set_harmony_signs(self._harmony_signs)

    def set_show_creed_marks(self, enabled):
        """Show or hide the creeds marks beside verses. They are buttons
        in the text, so the chapter is rebuilt."""
        if self._show_creed_marks == bool(enabled):
            return
        self._show_creed_marks = bool(enabled)
        self._rerender_keeping_place()

    def set_show_harmony(self, enabled):
        """Show or hide the harmony's signs. Paint only, like the unit
        rule: nothing in the buffer changes."""
        self._show_harmony = bool(enabled)
        self._view.set_harmony(self._show_harmony)

    def _display(self, verses, book, chapter, module, notes=None, task=None,
                 headings=None, titles=None):
        if book != self._book or chapter != self._chapter or module != self._module:
            return GLib.SOURCE_REMOVE
        if task is not None and not task.is_current():
            return GLib.SOURCE_REMOVE  # superseded by a newer fetch
        self._render_pending = False
        if self._lit is not None:
            # Queued here, not at the end: an empty or cipher-locked chapter
            # returns early below, and the session must still hear that the
            # reader went there. Idle, so it runs on the finished page.
            GLib.idle_add(self._light_rendered, book, chapter)
        # The rebuild collapses and re-grows the adjustment; none of that
        # is the reader scrolling.
        self._mark_programmatic_scroll()
        self._rendered_verses = verses
        # A new render is a new buffer: the remembered unit refers to the old
        # one. Without this, moving to a chapter whose first unit starts at
        # the same verse hits the "unchanged" early-return and the mark is
        # never applied — and nearly every ESV/LEB chapter opens a unit at
        # verse 1.
        self._current_unit = None
        if headings is not None:
            # Kept so a re-theme render (which re-runs _display with no fetch)
            # doesn't drop the headings the way it would a bare parameter.
            self._rendered_headings = headings
        if titles is not None:
            self._rendered_titles = titles
        # The re-theming path re-calls _display without notes; reuse the
        # set from the original fetch.
        if notes is None:
            notes = self._rendered_notes or {}
        else:
            self._rendered_notes = notes

        dark = Adw.StyleManager.get_default().get_dark()
        annos = annotations.get_annotations(module, book, chapter)
        is_commentary = self._module_type == 'Commentaries'
        # Verses in this chapter that a Scripture-in-Stone artifact references,
        # so we can drop a subtle clickable marker beside them (Bibles only).
        art_verses = (set() if is_commentary
                      else archaeology_bridge.verses_with_artifacts(book, chapter))
        # Verses whose people the genealogy table draws a line from. The mark
        # goes on the VERSE, never on each name: in Genesis 5 or Matthew 1 a
        # mark per name marks every line on the page, which is noise.
        gen_verses = (set() if is_commentary
                      else genealogy_bridge.marker_verses(book, chapter))
        # Verses whose words a creed uses.
        creed_verses = (set() if is_commentary
                        else creeds.marker_verses(book, chapter))
        # Verses where a section of the Gospel harmony begins.
        harmony_starts = ({} if is_commentary
                          else harmony.section_starts_all(book, chapter))
        self._harmony_here = harmony.gospel_of(book)
        self._clear_harmony_signs()
        self._artifact_markers = []  # rebuilt below; old ones died with set_text('')

        self._cancel_all_flashes()
        # Before the buffer empties: hold the position the allocation's clamp
        # is about to take. Only where a restore is coming — a navigation
        # means to land somewhere else, and a hold would fight it.
        if (self._restore_anchor is not None
                or self._restore_top_verse is not None):
            self._reading_scroll.hold_scroll()
        self._buffer.set_text('')
        self._clear_chapter_scoped_tags()
        self._chapter_footnotes = {}
        # Whether this chapter carries headings _HEADING_TAG cannot govern.
        # Set below, per verse, from the source markup.
        self._rendered_inline_titles = False

        # Coverage check — every verse in `verses` may be empty if the
        # module doesn't include this book/chapter (e.g. SBLGNT is NT
        # only; navigating to Psalms returns the right verse_max but
        # all empty content). Show a friendly empty state instead of
        # rendering a chapter heading + bare verse numbers.
        # KJVA marks material printed elsewhere with a bare '…' — every
        # verse of Additions to Esther 1-9 is one, because those additions
        # are set inside Esther. Stripping it here is what keeps the reader
        # from meeting a chapter heading over a single ellipsis. Individual
        # '…' verses inside a real chapter (Additions to Esther 10) are
        # untouched; only a chapter that is nothing else counts as empty.
        all_empty = not any(
            re.sub(r'<[^>]+>', '', str(h)).strip(' \t\r\n…') for _, h in verses)

        # Wrong/missing cipher key on an encrypted module. Two shapes:
        # uncompressed modules decrypt to gibberish; compressed modules
        # fail to decompress and come back empty. The index tells the
        # empty case apart from a real coverage gap. Gated to encrypted
        # modules so valid non-Latin scripts are never flagged.
        if (self._on_cipher_error
                and not ebible_bridge.is_ebible_module(module)
                and sword_bridge.is_encrypted_module(module)):
            sample = ' '.join(re.sub(r'<[^>]+>', '', str(h)) for _, h in verses)
            in_index = (sword_bridge.chapter_in_index(module, book, chapter)
                        if all_empty else False)
            if _is_bad_cipher(all_empty, in_index, _printable_ratio(sample)):
                self._display_cipher_locked()
                self._on_cipher_error(module)
                # No restore will run on this path to end the hold for us.
                self._reading_scroll.release_scroll_hold()
                return GLib.SOURCE_REMOVE

        if all_empty:
            self._display_empty_chapter(book, chapter)
            self._reading_scroll.release_scroll_hold()
            return GLib.SOURCE_REMOVE

        # Verse numbers actually rendered this chapter, for nearest-preceding
        # nav fallback: a USFM verse bridge (\v 1-2) stores its text under the
        # start verse only, so a jump to an inner verse (2) should land on that
        # block rather than silently doing nothing.
        self._present_verses = sorted(v for v, _ in verses)

        # A split psalm (KJV 116 = Vulg 114 + 115) goes on into the module's
        # next chapter mid-page: those lines print its own numerals, from 1
        # again, under its number. See sword_bridge.chapter_lines.
        lines = sword_bridge.chapter_lines(module, book, chapter) or ()
        self._numerals = {key: m_v for key, _b, _c, m_v in lines if key != m_v}
        seams = sword_bridge.module_chapter_breaks(module, book, chapter)

        # Chapter heading — muted, sits above the first verse and scrolls with text.
        # Bibles only; commentaries emit their own per-verse headers, and
        # generic books / dictionaries don't have a Book Chapter reference
        # space so a heading there would just mislabel whatever happened
        # to be loaded last.
        if self._module_type == 'Biblical Texts':
            heading_color = theme_ink(dark)['_ink_heading']
            # Single trailing newline (not two): line_spacing 1.6 already gives
            # ample separation, and a blank line here left an oversized top gap.
            heading = (f'<span size="x-large" weight="bold" '
                       f'foreground="{heading_color}" letter_spacing="600"'
                       f'{self._numeral_ff()}>'
                       f'{GLib.markup_escape_text(f"{book_label(book)} {chapter}")}</span>\n')
            self._buffer.insert_markup(self._buffer.get_end_iter(), heading, -1)

        # For commentaries, group consecutive verses whose source HTML
        # is identical — section-based modules (MHC, MHCC) return the
        # same multi-thousand-character block for every verse in a
        # section, so naive verse-by-verse rendering produces a wall
        # of duplicate text. We render each unique block once and tag
        # the whole verse range to it for click/navigation.
        if is_commentary:
            iterable = self._group_commentary_verses(verses)
        else:
            iterable = ((v, v, html) for v, html in verses)

        # Footnote marker letters run a, b, c… through the whole chapter
        # (print-Bible style), not restarting per verse.
        fn_letter_idx = 0

        # Poetry-line carry across the verse loop: OSIS lines cross verse
        # boundaries (a verse can leave its last line open; the next
        # verse's text continues it). See _resolve_poetry_markup.
        poetry_state = {'open': None, 'at_ls': True}

        # False until a verse block has actually been written, so the first
        # section heading of a chapter doesn't stack a blank line on top of
        # the chapter heading's own trailing newline.
        wrote_a_block = False
        prev_html = ''   # the verse before, to see a paragraph close on it

        # Prepare reusable verse-number tags once per render so Bible verses
        # insert directly via insert_with_tags (avoiding per-verse XML parsing
        # and post-render tag adoption across the entire chapter).
        vnum_tags = None
        if not is_commentary:
            buf = self._buffer
            table = buf.get_tag_table()
            vstyle = table.lookup('_vnum_style')
            if vstyle is None:
                vstyle = buf.create_tag(
                    '_vnum_style', scale=1.0 / 1.2,
                    weight=600, rise=2500)
            ink_muted = table.lookup('_ink_muted')
            if ink_muted is None:
                ink_muted = buf.create_tag('_ink_muted')
            ink_muted.set_property('foreground', self._paper_ink(dark)['_ink_muted'])
            num_tag = table.lookup(self._NUMERAL_TAG)
            if num_tag is None:
                num_tag = buf.create_tag(self._NUMERAL_TAG)
            num_tag.set_property(
                'font-features', _numeral_features(self._oldstyle_nums))
            vnum_tags = (vstyle, ink_muted, num_tag)

        for start_v, end_v, html in iterable:
            html_str = str(html)
            # Commentary: skip verses with no meaningful content
            if is_commentary:
                plain = _RE_TAG_STRIP.sub('', html_str).strip()
                if len(plain) < 20:
                    continue

            # Section heading, where the module supplies one for this verse.
            # It opens the block it titles, so it is inserted before the verse
            # number — but ALSO before start_mark, deliberately: the vnum_ tag
            # spans start_mark→end, and a heading inside that range makes the
            # heading part of the verse. That put the current-verse indicator
            # on the heading's first characters, would paint a highlight band
            # across it, and threw _verse_ranges' offsets (vtext_start lands
            # len(str(v))+2 chars in, i.e. inside the heading text).
            # Commentaries are excluded: their own "Verse N" headers already
            # divide the text.
            # Always inserted, whatever the setting says: the headings-off
            # state is _HEADING_TAG's `invisible`, not their absence, so the
            # toggle need not re-render. Keeping them in the buffer also keeps
            # _verse_ranges' offsets identical between the two states.
            if not is_commentary:
                opens = wrote_a_block and (
                    _PARA_OPEN_RE.match(html_str)
                    or _PARA_END_RE.search(prev_html))
                heads_from = self._buffer.get_char_count()
                if start_v in seams:
                    self._insert_section_heading(
                        f'{book_label(book)} {seams[start_v]}',
                        wrote_a_block, hideable=False)
                for head in self._rendered_headings.get(start_v, ()):
                    self._insert_section_heading(head, wrote_a_block)
                for title in self._rendered_titles.get(start_v, ()):
                    self._insert_scripture_title(title, dark)
                if opens:
                    self._break_paragraph(heads_from)
                prev_html = html_str

            if _renders_inline_title(html_str):
                self._rendered_inline_titles = True

            start_mark = self._buffer.create_mark(None, self._buffer.get_end_iter(), True)
            r = _VerseRender(start_v, end_v, html, is_commentary)
            r.start_mark = start_mark
            r.anno = annos.get(str(start_v), {})
            r.has_artifact = start_v in art_verses
            r.has_lineage = start_v in gen_verses
            r.has_creed = start_v in creed_verses
            r.harmony_sids = harmony_starts.get(start_v, ())
            r.harmony_sid = r.harmony_sids[0] if r.harmony_sids else None

            # 1. Verse number — inline for Bibles, bold section header for commentaries
            if is_commentary:
                # Range label for grouped sections, single number otherwise
                range_label = (f'Verse {start_v}' if start_v == end_v
                               else f'Verses {start_v}-{end_v}')
                # Some modules (Clarke, MHCC) emit their own "Verse N"
                # or "Verses A-B" header inline via <hi type="bold">.
                # Skip our injected header in that case so the result
                # isn't doubled up.
                if not _RE_COMMENTARY_VERSE_HDR.match(html_str):
                    header = (f'\n<b>{range_label}</b>\n'
                              if self._buffer.get_char_count() > 0
                              else f'<b>{range_label}</b>\n')
                    self._buffer.insert_markup(self._buffer.get_end_iter(), header, -1)
                elif self._buffer.get_char_count() > 0:
                    # Source provides the header — but we still want a
                    # blank line of separation between commentary sections.
                    self._buffer.insert(self._buffer.get_end_iter(), '\n')
            else:
                self._buffer.insert_with_tags(
                    self._buffer.get_end_iter(),
                    f' {self._numerals.get(start_v, start_v)} ',
                    *vnum_tags)

            text_start_mark = self._buffer.create_mark(None, self._buffer.get_end_iter(), True)
            r.text_mark = text_start_mark

            # 2. Verse text
            if is_commentary:
                src_html = html_str
                vnotes = {}
                if notes.get(start_v):
                    vnotes = {n: (t, b) for n, t, b in notes[start_v]}
                    src_html = _NOTE_ANCHOR_RE.sub(
                        lambda m: f'[[FN_{m.group(1)}]]', src_html)
                fn_letter_idx = self._insert_commentary_body(
                    src_html, dark, start_v, vnotes, fn_letter_idx)
                self._buffer.insert(self._buffer.get_end_iter(), '\n')
            else:
                src_html = _poetry_tokens(html_str)
                vnotes = {}
                if notes.get(start_v):
                    vnotes = {n: (t, b) for n, t, b in notes[start_v]}
                    src_html = _NOTE_ANCHOR_RE.sub(
                        lambda m: f'[[FN_{m.group(1)}]]', src_html)
                v_text_markup = _html_to_markup(
                    src_html, dark,
                    divine_smallcaps=self._smallcaps_divine,
                    show_headings=self._show_headings)
                if self._smallcaps_divine:
                    v_text_markup = _smallcap_divine_literals(v_text_markup)
                v_text_markup, poetry_lines = _resolve_poetry_markup(
                    v_text_markup, poetry_state)
                cap_index = None
                if start_v == 1:
                    split = _dropcap_split(v_text_markup)
                    if split:
                        before, letter, after = split
                        v_text_markup = (
                            f'{before}{_DROPCAP_SPAN}{letter}</span>{after}')
                        cap_index = len(before)   # markup offset for now
                fn_markers = []
                if vnotes:
                    v_text_markup, fn_markers, fn_letter_idx = (
                        _substitute_footnote_markers(
                            v_text_markup, vnotes, dark, fn_letter_idx))
                if cap_index is not None:
                    cap_index = _dropcap_index(v_text_markup, cap_index)
                sep = '' if v_text_markup.endswith('\n') else ' '
                try:
                    self._buffer.insert_markup(self._buffer.get_end_iter(), v_text_markup + sep, -1)
                except Exception:
                    plain = _RE_TAG_STRIP.sub('', html_str).strip()
                    self._buffer.insert(self._buffer.get_end_iter(), plain + ' ')
                    fn_markers = []  # fallback text has no marker letters
                    poetry_lines = {}
                    cap_index = None  # the plain fallback carries no cap
                if '\n' in v_text_markup:
                    self._halve_blank_lines(text_start_mark)
                r.cap_index = cap_index
                r.fn_markers = fn_markers
                r.vnotes = vnotes
                r.poetry_lines = poetry_lines

            # 3. Every mark this verse wears, in one declarative pass.
            self._decorate_verse(r)

            self._buffer.delete_mark(start_mark)
            self._buffer.delete_mark(text_start_mark)
            wrote_a_block = True

        if self._target_verse is not None:
            # The target arrives in app-space (KJV) numbering; the rendered
            # verse numbers are the module's own. Translate where the module
            # is versification-mapped (no-op otherwise), then resolve to a
            # rendered verse up front so the indicator and the scroll agree
            # when the target is an inner verse of a bridge.
            v = sword_bridge.map_target_verse(
                self._module, self._book, self._chapter, self._target_verse)
            v = self._resolve_present_verse(v)
            self._target_verse = None
            self._restore_top_verse = None
            self._restore_anchor = None
            self._reading_anchor = None
            # A navigation that arrived mid-rebuild outranks the restore the
            # hold was taken for. Let it go now rather than fight the landing
            # until the safety timer expires.
            self._reading_scroll.release_scroll_hold()
            # Navigation to a specific verse — mark it as the active
            # verse so the current-verse indicator sits on it after
            # the scroll lands.
            self._selected_verse = v
            self._set_current_verse_indicator(v)
            GLib.idle_add(self._scroll_to_verse_unveiling, v)
        elif self._restore_anchor is not None:
            anchor = self._restore_anchor
            self._restore_anchor = None
            GLib.idle_add(self._restore_then_release,
                          self._apply_scroll_anchor, anchor)
        elif self._restore_top_verse is not None:
            v = self._restore_top_verse
            self._restore_top_verse = None
            GLib.idle_add(self._restore_then_release,
                          self._scroll_to_verse_silent, v)
        else:
            # Belt and braces: scroll_to_iter's pending scroll can be
            # dropped during a buffer swap (observed: navigation from a
            # deep scroll landed at the clamp, not the top — pre-existing
            # even before the anchor work). Position 0 needs no layout
            # validation, so set it directly as well.
            self._reading_scroll.get_vadjustment().set_value(0)
            self._view.scroll_to_iter(self._buffer.get_start_iter(), 0.0, False, 0, 0)
            # Fresh chapter render with no specific target — the
            # previous chapter's active verse is no longer applicable.
            self._selected_verse = None
            self._reading_anchor = None
            self._schedule_anchor_capture(400)
            # New chapter, top of page: starting context, chrome present.
            # (The scroll gate keys off real input, so the deadzone
            # can't reveal it for programmatic scrolls like this one.)
            # Snap the strip open WITHOUT scroll compensation — there is
            # no reading locus to preserve, and a compensated reveal
            # would land the fresh chapter 32px below its top.
            self._reveal_chrome()
            self._sync_view_top_margin()

        # If _selected_verse survived (e.g. user clicked verse 5 in this
        # chapter, then chapter re-rendered for an annotation save), the
        # indicator paint was wiped by set_text('') above — restore it.
        if self._selected_verse is not None:
            self._set_current_verse_indicator(self._selected_verse)

        self._update_chapter_note_indicator()
        # Give the theme-dependent spans and the numerals one owner apiece
        # before the overlay bumps below, which must stay at the top of the
        # table.
        self._adopt_theme_ink(dark)
        self._adopt_numerals(self._oldstyle_nums)
        self._raise_dropcap()
        self._search.apply_highlight()
        # Every verse's body-text spans (created by insert_markup during the
        # render loop) carry an ever-increasing tag priority, which can
        # out-rank the readable-text foreground applied earlier — leaving
        # highlighted text in its light body colour on the tint until a later
        # re-apply flips it dark. Re-assert the overlay foregrounds above all
        # body spans now that the whole chapter (and its tags) exists.
        self._bump_overlay_priorities()
        # A real chapter of Scripture is now on screen (not a commentary,
        # empty, or cipher-locked state — each of those returned earlier):
        # the right context to teach that verses are tappable.
        if self._on_hint and self._module_type == 'Biblical Texts':
            self._on_hint('first_render')
            if self._rendered_notes:
                self._on_hint('first_footnotes')
        # Mark the unit the fresh chapter opens on. The render cleared both
        # the tag and `_current_unit`, and until this the mark waited for a
        # scroll — so a reader who opened a chapter and read down it saw
        # nothing marked and nothing quieted. On an idle because the lines
        # have to be validated before a position can be read back. Applying
        # the tag cannot move the text: it carries no visual properties, and
        # the rule and the veil are both painted from it.
        if self._mark_current_unit or self._focus_unit:
            GLib.idle_add(self._update_current_unit)
        return GLib.SOURCE_REMOVE

    def _decorate_verse(self, r):
        """Apply every mark `r`'s verse wears, in `_VERSE_DECORATIONS` order.

        The render loop used to inline these as seven consecutive `if`s, so a
        new per-verse feature meant another branch in the middle of the loop —
        the one place in the file where an ordering mistake is hardest to see
        and most expensive to make.
        """
        for dec in _VERSE_DECORATIONS:
            if dec.on(self, r):
                dec.apply(self, r)

    def _apply_vnum_tags(self, r):
        """Tag the whole block with `vnum_N` for every verse it answers to."""
        buf = self._buffer
        table = buf.get_tag_table()
        start = buf.get_iter_at_mark(r.start_mark)
        end = buf.get_end_iter()
        for v in range(r.start_v, r.end_v + 1):
            name = f'vnum_{v}'
            tag = table.lookup(name) or buf.create_tag(name)
            buf.apply_tag(tag, start, end)

    #: Ascending precedence, and it mirrors how the markup nests: a footnote
    #: marker sits inside red-letter text. Later application wins, so the
    #: innermost span is adopted last. The drop cap is absent on purpose: its
    #: colour is never written into the markup (see `_DROPCAP_SPAN`), so it has
    #: nothing to adopt and `_raise_dropcap` handles its precedence instead.
    _INK_ORDER = ('_ink_heading', '_ink_redletter', '_ink_link', '_ink_muted')

    #: What `insert_markup` calls the tags it mints for a `foreground=` span.
    #: Adoption considers these and nothing else — see `_adopt_theme_ink`.
    _MARKUP_FG_PREFIX = 'foreground_rgba='

    def _adopt_theme_ink(self, dark):
        """Move the chapter's theme-coloured spans onto tags of our own.

        `insert_markup` names every span it creates after its own attributes
        (`foreground_rgba=rgb(141,130,120)`), so recolouring one in place would
        leave a lying name behind and the next render would mint a second tag
        for the new colour. Each theme-dependent colour is instead re-applied
        as a stable `_ink_*` tag over the same ranges and the parser's tag is
        dropped — which also stops the tag table growing a dead colour tag
        every time the theme flips.

        Matching is by colour, not by name: the same blue arrives from two
        render paths (footnote markers and commentary cross-references) and
        both want one owner. Only tags the markup parser minted are candidates,
        though — a colour is not proof of ownership. The lexicon hover carries
        that same blue by intent, and the drop-cap colour is whatever the
        reader picked in Appearance, so it can collide with any tag we style
        ourselves; matching on colour alone deleted `_strg_hover` on every
        render and would take `_note_marker` or the current-verse indicator
        with it the day someone chose their gold.
        """
        buf = self._buffer
        table = buf.get_tag_table()
        wanted = []
        for name, hexcol in theme_ink(dark).items():
            if name not in self._INK_ORDER:
                continue
            rgba = Gdk.RGBA()
            if rgba.parse(hexcol):
                wanted.append((name, rgba))

        found = {}

        def _collect(tag, _user_data=None):
            name = tag.get_property('name') or ''
            if not name.startswith(self._MARKUP_FG_PREFIX):
                return
            colour = tag.get_property('foreground-rgba')
            for ink_name, rgba in wanted:
                if colour.equal(rgba):
                    found.setdefault(ink_name, []).append(tag)
                    return

        table.foreach(_collect, None)

        for ink_name in self._INK_ORDER:
            tags = found.get(ink_name)
            if not tags:
                # A tag applied directly (e.g. `_ink_muted` on verse numbers)
                # still needs its priority raised above the chapter's body spans.
                ours = table.lookup(ink_name)
                if ours is not None:
                    ours.set_priority(table.get_size() - 1)
                continue
            ours = table.lookup(ink_name)
            if ours is None:
                ours = buf.create_tag(ink_name)
            ours.set_property('foreground', self._paper_ink(dark)[ink_name])
            for tag in tags:
                # Offsets, not iters: the table is mutated below and a
                # collected range has to survive that.
                for lo, hi in self._tag_ranges(tag):
                    buf.apply_tag(ours, buf.get_iter_at_offset(lo),
                                  buf.get_iter_at_offset(hi))
                table.remove(tag)
            # Above the body spans, for the same priority decay
            # _bump_overlay_priorities exists for.
            ours.set_priority(table.get_size() - 1)

    #: The figure style is one OpenType feature on the chapter heading and on
    #: every verse number. Same adoption as the colours, and for the same
    #: reason: insert_markup names the tag `font_features=onum=1`, after the
    #: value it holds.
    _NUMERAL_TAG = '_numerals'

    def _adopt_numerals(self, oldstyle):
        """Re-tag the numeral spans with `_NUMERAL_TAG` over the same ranges."""
        buf = self._buffer
        table = buf.get_tag_table()
        want = _numeral_features(oldstyle)
        victims = []

        def _collect(tag, _user_data=None):
            if tag.get_property('name') == self._NUMERAL_TAG:
                return
            if (tag.get_property('font-features-set')
                    and tag.get_property('font-features') == want):
                victims.append(tag)

        table.foreach(_collect, None)
        if not victims:
            return
        ours = table.lookup(self._NUMERAL_TAG)
        if ours is None:
            ours = buf.create_tag(self._NUMERAL_TAG)
        ours.set_property('font-features', want)
        for tag in victims:
            for lo, hi in self._tag_ranges(tag):
                buf.apply_tag(ours, buf.get_iter_at_offset(lo),
                              buf.get_iter_at_offset(hi))
            table.remove(tag)

    def _restyle_numerals(self):
        """Switch the figure style on the rendered chapter without rebuilding
        it. False when the tag has never been minted, so the caller can fall
        back to a render — note that is a weaker test than "this buffer has
        numerals": the tag is not chapter-scoped and outlives the chapter that
        adopted it. See `set_oldstyle_numerals` for why that is safe.

        No anchor work, and that was measured rather than assumed: swapping
        the figures moves the reading position 0px on the shipped serif, on
        Noto Serif and on Georgia — the face `_numeral_features` exists for,
        whose own default figures are old-style. The numerals sit in a
        space-padded span of their own, so the new metrics do not reflow the
        line. Re-asserting the anchor here made it worse, not safer: it
        applied a locus captured before the toggle and threw the reader
        2504px up Psalm 119.
        """
        tag = self._buffer.get_tag_table().lookup(self._NUMERAL_TAG)
        if tag is None:
            return False
        tag.set_property('font-features', _numeral_features(self._oldstyle_nums))
        return True

    #: The cap's ink. Same name the `theme_ink` table keys it under, so the
    #: theme flip already knows how to find it — but unlike the other three
    #: this tag is applied by the render rather than adopted from the markup,
    #: because the cap has to keep its size and weight while losing its colour.
    _DROPCAP_TAG = '_ink_dropcap'

    def _apply_dropcap_tag(self, text_start_mark, index):
        """Tag the drop-cap character, `index` characters into the verse text."""
        buf = self._buffer
        base = buf.get_iter_at_mark(text_start_mark).get_offset()
        table = buf.get_tag_table()
        tag = table.lookup(self._DROPCAP_TAG)
        if tag is None:
            tag = buf.create_tag(self._DROPCAP_TAG)
        self._sync_dropcap_ink(tag)
        self._sync_dropcap_height(tag)
        buf.apply_tag(tag, buf.get_iter_at_offset(base + index),
                      buf.get_iter_at_offset(base + index + 1))

    def _sync_dropcap_ink(self, tag=None):
        """Put the current drop-cap colour on the tag, or take it off.

        `foreground-set` is what carries the toggle: clearing it leaves the
        cap enlarged and bold, wearing the reading colour like any other
        letter, which is exactly the uncoloured state. False when there is no
        cap tag to change, so the caller can fall back to a render — the tag
        outlives its chapter, so that means "no cap has ever been rendered
        here", not "this chapter has none".
        """
        if tag is None:
            tag = self._buffer.get_tag_table().lookup(self._DROPCAP_TAG)
        if tag is None:
            return False
        if self._colored_dropcap:
            dark = Adw.StyleManager.get_default().get_dark()
            tag.set_property('foreground', dropcap_color_hex(dark))
        else:
            tag.set_property('foreground-set', False)
        return True

    def _sync_dropcap_height(self, tag=None):
        """Keep the cap's line on the same step as every other line.

        At its full line height the 200% letter made line one ~30% taller
        than the rest (45px against 34 at 1.5×). A line-height factor on the
        cap's run alone brings the step back to the body's; the letter keeps
        its size and still rises into the room below the chapter title,
        inside its paragraph's box, so no ink lands outside the redraw area
        (the ghost trail a negative `rise` once left). Tight spacing needs a
        smaller factor: measured, 1.0 holds the step from 1.4× up, 0.8 at 1.0×.
        """
        if tag is None:
            tag = self._buffer.get_tag_table().lookup(self._DROPCAP_TAG)
        if tag is not None:
            ls = float(self._line_spacing or 1.5)
            tag.set_property('line-height', min(1.0, 0.8 + (ls - 1.0) / 2))

    def _raise_dropcap(self):
        """Put the cap back on top of the body spans.

        The adoptions above re-prioritise `_ink_redletter`, and in a
        red-letter Bible the cap sits inside the Lord's words — so without
        this the gold would lose to the red on exactly the chapters where
        the illuminated initial matters most.
        """
        table = self._buffer.get_tag_table()
        tag = table.lookup(self._DROPCAP_TAG)
        if tag is not None:
            tag.set_priority(table.get_size() - 1)

    def _tag_ranges(self, tag):
        """(start, end) character offsets of every range `tag` covers."""
        buf = self._buffer
        out = []
        it = buf.get_start_iter()
        if not it.starts_tag(tag) and not it.forward_to_tag_toggle(tag):
            return out
        while True:
            start = it.get_offset()
            if not it.forward_to_tag_toggle(tag):
                out.append((start, buf.get_end_iter().get_offset()))
                return out
            out.append((start, it.get_offset()))
            if not it.forward_to_tag_toggle(tag):
                return out

    def _bump_overlay_priorities(self):
        """Pin the foreground-bearing overlay tags above the chapter's body-text
        spans so their colour wins from the first frame — the underline and the
        current-verse indicator. Highlights and the transient cues (search /
        flash) are band-only with no foreground, so they need no priority."""
        table = self._buffer.get_tag_table()
        for name in ('_ul_text', '_current_verse'):
            tag = table.lookup(name)
            if tag is not None:
                tag.set_priority(table.get_size() - 1)

    @staticmethod
    def _group_commentary_verses(verses):
        """Yield (start_v, end_v, html) tuples coalescing consecutive
        verses that share identical commentary text. Section-based
        modules (MHC, MHCC) return the same multi-KB block for every
        verse in a section; deduping turns 36 repeats into 2–4 sections
        with range headers like 'Verses 1-10'."""
        groups = []
        for v, html in verses:
            s = str(html)
            if groups and s == groups[-1][2]:
                start, _, h = groups[-1]
                groups[-1] = (start, v, h)
            else:
                groups.append((v, v, s))
        return groups

    _REF_PATTERN = re.compile(
        r'<reference\s[^>]*osisRef="([^"]+)"[^>]*>(.*?)</reference>',
        re.DOTALL)

    def _insert_commentary_body(self, html, dark, verse, vnotes, fn_idx):
        """Render a commentary verse, breaking on <reference> tags so
        each cross-reference becomes a clickable styled link carrying
        a devref: tag. The plain segments between references go through
        _html_to_markup so existing emphasis (<hi>, <i>, <q>, etc.)
        keeps working.

        Footnote [[FN_n]] tokens (pre-substituted by _display) become
        superscript markers here. Insertion is segmented, so marker
        offsets are taken against each segment's own start mark — a
        whole-verse base would drift across the styled reference
        insertions. Returns the chapter's next marker-letter index."""
        s = str(html)
        pos = 0

        def insert_plain(seg):
            nonlocal fn_idx
            # strip=False so a trailing space before the reference
            # ("Elijah, " + ref) isn't swallowed by .strip(), which
            # would render as "Elijah,Rom 11:1-5".
            markup = _html_to_markup(seg, dark, strip=False,
                                     show_headings=self._show_headings)
            if not markup:
                return
            fn_markers = []
            if vnotes:
                markup, fn_markers, fn_idx = _substitute_footnote_markers(
                    markup, vnotes, dark, fn_idx)
            seg_mark = self._buffer.create_mark(
                None, self._buffer.get_end_iter(), True)
            try:
                self._buffer.insert_markup(
                    self._buffer.get_end_iter(), markup, -1)
            except Exception:
                self._buffer.insert(
                    self._buffer.get_end_iter(),
                    _FN_TOKEN_RE.sub('', re.sub(r'<[^>]+>', '', seg)))
                fn_markers = []  # fallback text has no marker letters
            if fn_markers:
                self._apply_footnote_tags(verse, fn_markers, vnotes, seg_mark)
            self._buffer.delete_mark(seg_mark)

        for m in self._REF_PATTERN.finditer(s):
            if m.start() > pos:
                insert_plain(s[pos:m.start()])
            osis = m.group(1)
            # Tokens never belong inside a reference's link text; drop any
            # that land there so they can't render literally.
            ref_text = _FN_TOKEN_RE.sub(
                '', re.sub(r'<[^>]+>', '', m.group(2))).strip()
            if ref_text:
                self._insert_ref_segment(ref_text, osis, dark)
            pos = m.end()
        if pos < len(s):
            insert_plain(s[pos:])
        return fn_idx

    def _insert_ref_segment(self, text, osis, dark):
        """Insert one cross-reference: styled text + devref: tag over
        the same range, so _on_left_click's existing devref handler
        routes the click to _on_word_study_navigate → _go_to."""
        color = theme_ink(dark)['_ink_link']
        start_mark = self._buffer.create_mark(
            None, self._buffer.get_end_iter(), True)
        markup = (f'<span foreground="{color}" underline="single">'
                  f'{GLib.markup_escape_text(text)}</span>')
        try:
            self._buffer.insert_markup(
                self._buffer.get_end_iter(), markup, -1)
        except Exception:
            self._buffer.insert(self._buffer.get_end_iter(), text)
        start = self._buffer.get_iter_at_mark(start_mark)
        end = self._buffer.get_end_iter()
        tag_name = f'devref:{osis}'
        tag = self._buffer.get_tag_table().lookup(tag_name)
        if not tag:
            tag = self._buffer.create_tag(tag_name)
        self._buffer.apply_tag(tag, start, end)
        self._buffer.delete_mark(start_mark)

    def _heading_tag(self):
        """The shared section-heading tag, carrying the current visibility.
        Headings are rendered whatever the setting says; this decides whether
        they are drawn."""
        table = self._buffer.get_tag_table()
        tag = table.lookup(_HEADING_TAG)
        if tag is None:
            tag = self._buffer.create_tag(_HEADING_TAG)
        tag.set_property('invisible', not self._show_headings)
        return tag

    def _fn_marker_tag(self):
        """The shared marker tag, carrying the current visibility. Markers are
        rendered whatever the setting says; this is what decides whether they
        are drawn."""
        table = self._buffer.get_tag_table()
        tag = table.lookup(_FN_MARKER_TAG)
        if tag is None:
            tag = self._buffer.create_tag(_FN_MARKER_TAG)
        tag.set_property('invisible', not self._show_footnotes)
        return tag

    def _apply_footnote_tags(self, verse, markers, vnotes, text_start_mark):
        """Tag each marker label with fnote:{verse}:{n} (click → peek) and
        stash (type, body, label) for the handler. Offsets from
        _substitute_footnote_markers are relative to text_start_mark."""
        base = self._buffer.get_iter_at_mark(text_start_mark).get_offset()
        table = self._buffer.get_tag_table()
        shared = self._fn_marker_tag()
        for off, n, label in markers:
            name = f'fnote:{verse}:{n}'
            tag = table.lookup(name) or self._buffer.create_tag(name)
            s = self._buffer.get_iter_at_offset(base + off)
            e = self._buffer.get_iter_at_offset(base + off + len(label))
            self._buffer.apply_tag(tag, s, e)
            self._buffer.apply_tag(shared, s, e)
            ftype, body = vnotes[n]
            self._chapter_footnotes[(verse, n)] = (ftype, body, label)

    def _restore_then_release(self, restore, arg):
        """Place the reading position, then end the rebuild's scroll hold.

        Order matters: the hold has to outlive every frame up to and including
        this one, because GTK's collapse of `upper` can arrive after the
        painted frames the restore was scheduled behind."""
        restore(arg)
        self._reading_scroll.release_scroll_hold()
        self._scroll.unveil_unless_landing()
        return GLib.SOURCE_REMOVE

    def _rerender_keeping_place(self):
        """Re-render the current chapter, restoring the exact reading locus
        (pixel anchor; coarse verse fallback) — for toggles whose effect
        is baked into the rendered markup."""
        if not self._is_verse_navigable():
            return  # flag applies whenever a Bible next renders here
        self._restore_anchor = self._capture_scroll_anchor()
        if self._restore_anchor is None:
            self._restore_top_verse = self._find_topmost_visible_verse()
        self._fetch_and_render()

    def _insert_section_heading(self, text, lead_blank, hideable=True):
        """Insert a publisher section heading above the verse it titles.

        Same voice as the section titles _html_to_markup already styles —
        a quiet tracked kicker, smaller than the body — so a heading that
        arrives via the entry attributes and one embedded in the markup
        look identical.

        `lead_blank` is False for the first block of a chapter. The chapter
        heading above it already ends in a newline and deliberately carries
        no blank line of its own (see its comment: a blank line there "left
        an oversized top gap"); adding one here reopens exactly that gap.

        `hideable=False` keeps it through the headings toggle: the seam of a
        split psalm is the only thing saying why the numerals start again."""
        lead = '\n\n' if lead_blank else ''
        dark = Adw.StyleManager.get_default().get_dark()
        markup = (f'{lead}<span size="90%" weight="bold" letter_spacing="800" '
                  f'foreground="{theme_ink(dark)["_ink_muted"]}">'
                  f'{GLib.markup_escape_text(text)}</span>\n')
        start = self._buffer.get_end_iter().get_offset()
        self._buffer.insert_markup(self._buffer.get_end_iter(), markup, -1)
        if not hideable:
            return
        # The surrounding newlines are inside the tagged range on purpose:
        # hiding the words but leaving their blank line behind would open a
        # gap where the heading used to be.
        self._buffer.apply_tag(self._heading_tag(),
                               self._buffer.get_iter_at_offset(start),
                               self._buffer.get_end_iter())

    def _break_paragraph(self, heads_from):
        """End the running paragraph so the next verse opens a new one,
        half a line below (the stanza gap). The last verse left its
        separating space; drop it. A heading or a closed poetry line already
        ended the line, and then there is nothing to do — except that a
        heading the reader has hidden takes its newlines with it, so the
        first one (at `heads_from`, where the headings began) is kept out of
        the hidden range: the paragraph still starts a line."""
        if self._buffer.get_char_count() > heads_from:
            first = self._buffer.get_iter_at_offset(heads_from)
            if first.get_char() == '\n':
                after = first.copy()
                after.forward_char()
                self._buffer.remove_tag_by_name(_HEADING_TAG, first, after)
        end = self._buffer.get_end_iter()
        last = end.copy()
        if last.backward_char() and last.get_char() == ' ':
            self._buffer.delete(last, end)
            end = self._buffer.get_end_iter()
        last = end.copy()
        if last.backward_char() and last.get_char() == '\n':
            return
        self._buffer.insert(end, '\n\n')
        self._ensure_poetry_tags()
        end = self._buffer.get_end_iter()
        blank = end.copy()
        blank.backward_char()
        self._buffer.apply_tag(self._poetry_tags[0], blank, end)

    def _halve_blank_lines(self, from_mark):
        """Give each empty line from `from_mark` to the buffer's end the
        stanza gap: half a step, at any size or line spacing. The newline
        stays, so no offset moves."""
        self._ensure_poetry_tags()
        it = self._buffer.get_iter_at_mark(from_mark)
        if not it.starts_line():
            it.forward_line()
        while not it.is_end():
            nxt = it.copy()
            nxt.forward_line()
            if it.ends_line() and not nxt.is_end():
                self._buffer.apply_tag(self._poetry_tags[0], it, nxt)
            it = nxt

    def _insert_scripture_title(self, osis, dark):
        """Set a psalm superscription or Psalm 119 letter above its verse.

        Scripture, so never under the headings toggle and never a sense-unit
        start: italic at 92% in the body ink, on its own line, with supplied
        words turned upright as printed KJVs set them. Outside the verse's
        `vnum_` range, like a heading, so a highlight or the current-verse
        mark never spreads over it."""
        end = self._buffer.get_end_iter()
        lead = '' if end.starts_line() else '\n'
        start = end.get_offset()
        markup = scripture_title_markup(osis, dark, self._smallcaps_divine)
        self._buffer.insert_markup(end, f'{lead}{markup}\n', -1)
        tag = (self._buffer.get_tag_table().lookup(_TITLE_TAG)
               or self._buffer.create_tag(_TITLE_TAG))
        self._buffer.apply_tag(tag, self._buffer.get_iter_at_offset(start),
                               self._buffer.get_end_iter())

    def _unit_bounds(self, verse):
        """(first_verse, last_verse) of the sense-unit containing `verse`,
        or None. Units start where the module put a section heading, so
        they exist only where headings do."""
        heads = self._rendered_headings
        if not heads or not self._show_headings:
            return None
        rendered = sorted(v for v, _h in (self._rendered_verses or []))
        if not rendered:
            return None
        starts = sorted(v for v in heads if v in set(rendered))
        if not starts:
            return None
        opening = [v for v in starts if v <= verse]
        if not opening:
            # Before the first heading. That opening passage is a sense-unit
            # too — the epistolary greeting, the psalm's superscription — it
            # simply has no title of its own, and returning None here left
            # BOTH controls silent at the top of every chapter whose first
            # heading is not verse 1 (2 Peter 1 carries its first at verse 3
            # in the Synodal and the BSB). That is exactly where a reader
            # opens a chapter and looks, so the feature read as broken.
            preface = [v for v in rendered if v < starts[0]]
            return (rendered[0], preface[-1]) if preface else None
        first = opening[-1]
        later = [v for v in starts if v > first]
        last = (max(v for v in rendered if v < later[0]) if later
                else rendered[-1])
        return first, last

    def _update_current_unit(self):
        """Follow the reader with the viewport, not with the cursor.

        Driven by scroll position because that is the only source that
        answers "where am I?" while simply reading — a cursor- or
        click-driven mark shows where you last acted and then sits there.
        Retags only when the unit actually changes, so scrolling inside one
        unit does no buffer work."""
        if ((not self._mark_current_unit and not self._focus_unit)
                or self._module_type != 'Biblical Texts'):
            return
        top = (self._rendered_verses[-1][0] if self._at_chapter_foot()
               else self._find_topmost_visible_verse())
        if top is None:
            # The viewport top is on a heading or blank line, which carries
            # no vnum_ tag, and that answer covers several situations: the
            # top of a chapter, a heading sitting on the viewport's first
            # row, the gap between two units.
            #
            # This used to KEEP the unit it had, on the reasoning that a
            # heading between units is a moment in passing and re-marking
            # would flicker. That is defensible for a hairline in the margin
            # and wrong for anything that dims text: the kept unit scrolls
            # away, and then either nothing is quieted at all (the veil
            # cannot find its unit and fails open) or everything is (only a
            # sliver of the unit is left on screen, so the veil below it
            # covers the page). Both were measured off real screenshots.
            #
            # So look further down the page instead. The first verse the
            # viewport actually shows is the one the reader is entering —
            # under a heading at the top, that is the new unit, which is
            # exactly what should be marked.
            top = self._first_visible_verse()
        if top is None:
            rendered = sorted(v for v, _h in (self._rendered_verses or []))
            if not rendered or self._current_unit is not None:
                return
            top = rendered[0]
        bounds = self._unit_bounds(top)
        if bounds is None or bounds[0] == self._current_unit:
            return
        self._current_unit = bounds[0]
        self._apply_unit_tag(*bounds)

    def _first_visible_verse(self):
        """The first verse the viewport shows anywhere, not only on its top
        row.

        Walks down the visible height a line at a time until a `vnum_` tag
        answers. Only reached when the top row carries none — a heading, a
        paragraph gap, the chapter title — so the common path still costs one
        lookup. Deliberately NOT folded into ScrollKeeper's
        `_find_topmost_visible_verse`: that one feeds the reading anchor and
        the scroll invariant, and it means the verse at the top edge exactly.
        """
        view = self._view
        if not view.get_realized():
            return None
        x = max(40, view.get_left_margin() + 20)
        height = view.get_visible_rect().height
        step = max(12, int(self._line_height_hint()))
        y = 4
        while y < height:
            bx, by = view.window_to_buffer_coords(
                Gtk.TextWindowType.TEXT, x, y)
            ok, it = view.get_iter_at_location(bx, by)
            if ok:
                for tag in it.get_tags():
                    name = tag.get_property('name') or ''
                    if name.startswith('vnum_'):
                        try:
                            return int(name.split('_', 1)[1])
                        except (ValueError, IndexError):
                            pass
            y += step
        return None

    def _line_height_hint(self):
        """Roughly one line, for stepping down the viewport."""
        metrics = self._view.get_pango_context().get_metrics(None, None)
        return ((metrics.get_ascent() + metrics.get_descent())
                / Pango.SCALE) or 20

    def _at_chapter_foot(self):
        """Whether the reader has scrolled as far as the chapter goes.

        The topmost visible verse is the right reading of "where am I?"
        everywhere except here: at the foot of a chapter the scroll has run
        out, so a last unit shorter than the viewport can never reach the top
        and never becomes current — it just sits there quieted while the
        reader reads it, which is precisely backwards.

        Requires the chapter to actually scroll. A chapter that fits the
        viewport whole is at its foot from the moment it opens, and there the
        topmost verse is the honest answer.
        """
        if not self._rendered_verses:
            return False
        adj = self._reading_scroll.get_vadjustment()
        page = adj.get_page_size()
        if adj.get_upper() <= page:
            return False
        return adj.get_value() >= adj.get_upper() - page - 2.0

    def _apply_unit_tag(self, first, last):
        """Mark the unit's whole span with the tag BibleTextView draws the
        margin rule from."""
        buf = self._buffer
        table = buf.get_tag_table()
        tag = table.lookup('_cur_unit') or buf.create_tag('_cur_unit')
        buf.remove_tag(tag, buf.get_start_iter(), buf.get_end_iter())
        first_range = self._verse_ranges(first)
        last_range = self._verse_ranges(last)
        if not first_range or not last_range:
            return
        buf.apply_tag(tag, first_range[0], last_range[2])
        self._view.queue_draw()

    def _clear_unit_tag(self):
        buf = self._buffer
        tag = buf.get_tag_table().lookup('_cur_unit')
        if tag is not None:
            buf.remove_tag(tag, buf.get_start_iter(), buf.get_end_iter())
            self._view.queue_draw()
        self._current_unit = None

    # ── A plan session's lit passage ─────────────────────────────────────

    def take_foot_pill(self, pill):
        """Float a pill at this pane's foot, taking it from the other pane if
        it is there, and resting it over the listening pill while that one
        is up rather than on top of it."""
        parent = pill.get_parent()
        if parent is not self._chrome_overlay:
            if parent is not None:
                parent.remove_overlay(pill)
            self._chrome_overlay.add_overlay(pill)
        audio = self._audio.pill

        def stack(*_a):
            if pill.get_parent() is not self._chrome_overlay:
                return
            pill.foot = audio_pill.FOOT_MARGIN + (
                max(audio.get_height(), 48) + 8 if audio.get_visible() else 0)
            if pill.is_shown():
                pill.set_margin_bottom(pill.foot)
        if not getattr(self, '_stacks_foot_pill', False):
            self._stacks_foot_pill = True
            audio.connect('notify::visible', stack)
        stack()

    def set_lit_passage(self, lit, on_end=None, on_left=None):
        """Light a plan passage's verses and quiet the rest of the chapter, or
        with None stop.

        `lit` is (book, chapter, first, last) in app-space (KJV) numbering,
        0 for either end meaning the chapter's own. `on_end(seen)` hears when
        the last lit verse comes into view; `on_left(book, chapter)` hears
        when this pane renders a chapter the passage is not in — the reader
        has gone elsewhere.
        """
        self._lit = lit
        self._on_lit_end = on_end
        self._on_lit_left = on_left
        self._lit_end_offset = None
        self._lit_end_seen = False
        self._clear_lit_tag()
        if (lit is not None and not self._render_pending
                and (lit[0], lit[1]) == (self._book, self._chapter)):
            GLib.idle_add(self._light_rendered, self._book, self._chapter)

    def _light_rendered(self, book, chapter):
        lit = self._lit
        if lit is None or (book, chapter) != (self._book, self._chapter):
            return GLib.SOURCE_REMOVE
        if (lit[0], lit[1]) != (book, chapter):
            if self._on_lit_left is not None:
                self._on_lit_left(book, chapter)
            return GLib.SOURCE_REMOVE
        if self._module_type != 'Biblical Texts':
            return GLib.SOURCE_REMOVE
        rendered = sorted(v for v, _h in (self._rendered_verses or []))
        if not rendered:
            return GLib.SOURCE_REMOVE

        def present(v, default):
            if not v:
                return default
            return self._resolve_present_verse(sword_bridge.map_target_verse(
                self._module, book, chapter, v))
        first = present(lit[2], rendered[0])
        last = present(lit[3], rendered[-1])
        first_range = self._verse_ranges(first)
        last_range = self._verse_ranges(last)
        if not first_range or not last_range:
            return GLib.SOURCE_REMOVE
        if (first, last) != (rendered[0], rendered[-1]):
            # Only part of the chapter is read: light it. A whole chapter
            # has nothing to quiet.
            buf = self._buffer
            tag = (buf.get_tag_table().lookup('_plan_passage')
                   or buf.create_tag('_plan_passage'))
            buf.apply_tag(tag, first_range[0], last_range[2])
            self._view.set_passage_lit(True)
        self._lit_end_offset = last_range[2].get_offset()
        self._lit_end_seen = False
        self._check_lit_end()
        return GLib.SOURCE_REMOVE

    def _clear_lit_tag(self):
        tag = self._buffer.get_tag_table().lookup('_plan_passage')
        if tag is not None:
            self._buffer.remove_tag(tag, self._buffer.get_start_iter(),
                                    self._buffer.get_end_iter())
        self._view.set_passage_lit(False)

    def _check_lit_end(self):
        """Tell the session once the last lit verse has been in view. Once:
        the offer it brings stays up if the reader looks back a line."""
        if (self._lit_end_offset is None or self._lit_end_seen
                or self._on_lit_end is None or self._view._blank
                or not self._view.get_realized()):
            return
        wait = (self._scroll._ignore_scroll_until
                - GLib.get_monotonic_time()) // 1000
        if wait > 0 or self._scroll._landing is not None:
            # The app is still moving the page — a render, or the landing on
            # the passage — and where it stands meanwhile is not where the
            # reader reads: measured, a passage opened from deep in another
            # chapter was "seen" at the new chapter's foot before it landed.
            if not self._lit_check_queued:
                self._lit_check_queued = True
                GLib.timeout_add(max(50, wait + 50), self._check_lit_end_later)
            return
        it = self._buffer.get_iter_at_offset(self._lit_end_offset)
        loc = self._view.get_iter_location(it)
        vr = self._view.get_visible_rect()
        if loc.y + loc.height <= vr.y + vr.height or self._at_chapter_foot():
            self._lit_end_seen = True
            self._on_lit_end(True)

    def _check_lit_end_later(self):
        self._lit_check_queued = False
        self._check_lit_end()
        return GLib.SOURCE_REMOVE

    def marks_sections(self):
        """Whether the module this pane is showing supplies section headings
        at all — the data both sense-unit controls are built on.

        Asked of the module rather than of the chapter on screen: a chapter
        with no headings of its own is common in a module full of them, and a
        control that came and went as the reader paged would be worse than
        one that is honestly absent. eBible modules carry none by
        construction (the fetch hands back an empty map).
        """
        if self._module_type != 'Biblical Texts' or not self._module:
            return False
        if ebible_bridge.is_ebible_module(self._module):
            return False
        return sword_bridge.module_marks_sections(self._module)

    def set_mark_current_unit(self, enabled):
        if self._mark_current_unit == bool(enabled):
            return
        self._mark_current_unit = bool(enabled)
        self._view.set_unit_rule(self._mark_current_unit)
        if self._mark_current_unit:
            self._update_current_unit()
        elif not self._focus_unit:
            # The veil reads the same tag; only the last one out clears it.
            self._clear_unit_tag()
        else:
            self._view.queue_draw()

    def set_focus_current_unit(self, enabled):
        if self._focus_unit == bool(enabled):
            return
        self._focus_unit = bool(enabled)
        self._update_font_css()          # the veil's paper and strength
        if self._focus_unit:
            self._update_current_unit()
        elif not self._mark_current_unit:
            self._clear_unit_tag()

    def set_show_headings(self, enabled):
        if self._show_headings == bool(enabled):
            return
        self._show_headings = bool(enabled)
        # Attribute-only where it can be — see set_show_footnotes for why that
        # matters: a rebuild is what the reading position has to be held
        # through, and holding it is where the jumping comes from.
        if self._restyle_section_headings():
            return
        self._rerender_keeping_place()

    def _restyle_section_headings(self):
        """Show or hide the rendered chapter's section headings without
        rebuilding it. False when this chapter has headings the tag cannot
        govern — ones embedded in the source markup, whose blank lines sit
        outside the span insert_markup tagged — so the caller re-renders."""
        if self._rendered_inline_titles:
            return False
        if self._buffer.get_tag_table().lookup(_HEADING_TAG) is None:
            return False
        # Unlike the numerals and the footnote markers, this really does move
        # the text: every heading above the reading position is two blank lines
        # and a line of type, and hiding them pulls the page up by that much.
        # No rebuild means no restore comes for free, so re-apply the locus by
        # hand — captured BEFORE the flip, applied after the relayout.
        # Both probes, exactly as _rerender_keeping_place takes them: the pixel
        # anchor is not always available (the viewport top can fall in the
        # space between paragraphs, where get_iter_at_location finds nothing),
        # and without the coarse fallback the page simply keeps the jump.
        anchor = self._capture_scroll_anchor()
        top_verse = (self._find_topmost_visible_verse()
                     if anchor is None else None)
        self._heading_tag()              # carries the new visibility
        if anchor is not None:
            GLib.idle_add(self._apply_scroll_anchor, anchor)
        elif top_verse is not None:
            GLib.idle_add(self._scroll_to_verse_silent, top_verse)
        return True

    def set_show_footnotes(self, enabled):
        if self._show_footnotes == bool(enabled):
            return
        self._show_footnotes = bool(enabled)
        # Attribute-only: the markers are already in the buffer, so this is one
        # tag property, not a rebuild. That matters beyond speed — a rebuild
        # empties and refills the buffer, and the reading position has to be
        # held through GTK's re-estimation of the document height (see
        # _ReadingScrolledWindow.hold_scroll and the flicker it exists to
        # fight). Nothing is rebuilt here, so there is nothing to hold.
        if self._restyle_footnote_markers():
            return
        # Nothing adopted to restyle — a chapter rendered before the markers
        # existed, or a surface that never rendered one. Fall through to the
        # render, which is also what picks the flag up when a Bible next
        # appears here.
        self._rerender_keeping_place()

    def _restyle_footnote_markers(self):
        """Show or hide the rendered chapter's markers without rebuilding it.
        False when there is nothing tagged to flip, so the caller can fall back
        to a render."""
        if self._buffer.get_tag_table().lookup(_FN_MARKER_TAG) is None:
            return False
        self._fn_marker_tag()            # carries the new visibility
        return True

    def set_divine_smallcaps(self, enabled):
        if self._smallcaps_divine == bool(enabled):
            return
        self._smallcaps_divine = bool(enabled)
        self._rerender_keeping_place()

    def set_oldstyle_numerals(self, enabled):
        if self._oldstyle_nums == bool(enabled):
            return
        self._oldstyle_nums = bool(enabled)
        # Same text, one font feature. The fall-through covers a pane that has
        # never rendered a Bible — the tag is not chapter-scoped, so once one
        # has, it survives every later render and this path is taken from then
        # on. Which is right either way: `_numeral_ff` is written by the Bible
        # render and nothing else, so a devotional or genbook standing in the
        # pane has no numerals for the mutation to miss, and the render that
        # brings a Bible back reads the flag afresh.
        if not self._restyle_numerals():
            self._rerender_keeping_place()

    def set_colored_dropcap(self, enabled):
        if self._colored_dropcap == bool(enabled):
            return
        self._colored_dropcap = bool(enabled)
        # Same text, same cap, one foreground on or off. Same shape as the
        # numerals above, and the same caveat: the cap tag outlives the chapter
        # that made it, so the fall-through only ever fires on a pane no cap
        # has been rendered into. Harmless — the enlarged letter is written by
        # the Bible render alone, and a chapter whose verse 1 offered no letter
        # to enlarge would not gain one from a re-render either.
        if not self._sync_dropcap_ink():
            self._rerender_keeping_place()

    def set_poetry_flush(self, flush):
        if self._poetry_flush == bool(flush):
            return
        self._poetry_flush = bool(flush)
        # Pure paragraph-geometry change on the existing tags — the
        # already-rendered lines reflow in place, no re-render.
        self._sync_poetry_tags()

    def refresh_dropcap_color(self):
        """The stored drop-cap colour changed. Nothing to do while the cap is
        uncoloured — the toggle reads the colour fresh when it turns on."""
        if self._colored_dropcap and not self._sync_dropcap_ink():
            self._rerender_keeping_place()

    def _numeral_ff(self):
        """The markup attribute carrying `_numeral_features`."""
        return f' font_features="{_numeral_features(self._oldstyle_nums)}"'

    def _ensure_poetry_tags(self):
        if self._poetry_tags is None:
            self._poetry_tags = {
                lvl: self._buffer.create_tag(f'poetry_l{lvl}')
                for lvl in (1, 2, 3)}
            # Level 0 is the blank line between stanzas. A full blank line
            # made the break cost two steps (86px against 43 at 1.5×); half
            # the font and half the view's 8px below-lines is half a step,
            # at any line spacing. The newline stays in the buffer, so no
            # offset moves.
            self._poetry_tags[0] = self._buffer.create_tag(
                'poetry_gap', scale=0.5, pixels_below_lines=4)
            self._sync_poetry_tags()

    def _sync_poetry_tags(self):
        """Poetry-line paragraph geometry. Level 1 is indent-only (a
        negative indent hangs wrapped continuations one stop past the
        column edge, and the paragraph keeps the view's own margin).
        Levels 2/3 step in — which needs left-margin, and a tag
        left-margin REPLACES the view's dynamic centering margin
        (measured), so they track the current margin and re-sync when
        it, the font size, or the flush toggle changes."""
        if self._poetry_tags is None:
            return
        # Held to the Appearance slider's 8–26pt: a junk stored size reached
        # here as -1e18 and overflowed the int property (stress settings_junk_c).
        em = min(max(self._font_size, 8), 26) * 96.0 / 72.0
        hang = round(1.5 * em)
        step = 0 if self._poetry_flush else round(1.5 * em)
        side = self._view.get_left_margin()
        self._poetry_tags[1].props.indent = -hang
        for lvl in (2, 3):
            self._poetry_tags[lvl].props.left_margin = side + (lvl - 1) * step
            self._poetry_tags[lvl].props.indent = -hang

    def _on_reading_margins_changed(self):
        # Synchronous, and it has to be. _apply_margins runs BEFORE the
        # ScrolledWindow chains up, so mirroring the tags here puts them in
        # place before the TextView is laid out: the frame paints the indent
        # and the margin it mirrors together. Deferring cost exactly that —
        # measured over a split-drag storm, counting PAINTED frames where
        # the tag margin disagreed with the view's: 26 on an idle, 9 on a
        # tick callback (which, scheduled from inside the layout phase, has
        # already missed that frame's update phase), 0 here.
        if self._poetry_tags is None:
            return
        self._sync_poetry_tags()

    def _apply_poetry_line_tags(self, text_start_mark, levels):
        """Tag whole buffer lines (paragraphs) with the poetry indent
        tags. Keys are line indices relative to the verse's first line;
        a line continuing across a verse boundary is simply re-tagged
        from its own line start, so the paragraph attribute covers the
        verse-number prefix too."""
        self._ensure_poetry_tags()
        base = self._buffer.get_iter_at_mark(text_start_mark).get_line()
        for k, lvl in levels.items():
            ok, start = self._buffer.get_iter_at_line(base + k)
            if not ok:
                continue
            end = start.copy()
            end.forward_line()  # start of next line, or buffer end
            self._buffer.apply_tag(self._poetry_tags[lvl], start, end)

    def _scroll_to_verse(self, verse_num):
        self._mark_programmatic_scroll()
        self._reading_anchor = None  # a jump IS a new reading locus
        self._schedule_anchor_capture(400)  # …and worth holding, too
        verse_num = self._resolve_present_verse(verse_num)
        tag = self._buffer.get_tag_table().lookup(f'vnum_{verse_num}')
        if tag:
            it = self._buffer.get_start_iter()
            if not it.has_tag(tag):
                # The tag may exist in the table from an earlier chapter that
                # had more verses, even if it's unused in the current buffer.
                # forward_to_tag_toggle returns False AND moves the iter to
                # end_iter on miss — without this guard we'd scroll to the
                # buffer end and _flash_verse would bail, looking like a
                # successful scroll with no highlight.
                if not it.forward_to_tag_toggle(tag):
                    return GLib.SOURCE_REMOVE
            # Use scroll_to_mark, not scroll_to_iter — scroll_to_iter uses
            # currently-computed line heights, which are stale right after a
            # fresh chapter render. scroll_to_mark defers the scroll until
            # line validation completes.
            mark = self._buffer.create_mark(None, it, True)
            self._view.scroll_to_mark(mark, 0.1, True, 0.0, 0.2)
            self._scroll.land_jump(mark, 0.1, 0.2)
            self._buffer.delete_mark(mark)
            # Defer the flash by ~150ms so scroll has fully settled and the
            # verse is actually in the viewport. Applying the flash in the
            # same idle iteration as the scroll request leaves the tag at
            # the right buffer offset but on a region that's still off-screen
            # for verses deeper in long chapters (e.g. LEB Deut 6:16,
            # 1 Cor 10:9). A short delay is more reliable than chaining
            # idle_add because GTK4's line validation isn't synchronous.
            GLib.timeout_add(150, self._flash_verse_deferred, verse_num)
        return GLib.SOURCE_REMOVE

    def veil_opening(self):
        """Keep the text back until the chapter the window opens on has
        landed at its verse — only where a chapter render is coming to land
        it; anywhere else the veil would wait out its safety for nothing."""
        if self._is_verse_navigable() and not self._sync_btn.get_active():
            self._scroll.veil_until_landed()

    def _scroll_to_verse_unveiling(self, verse_num):
        """The render's jump to its target verse; the veil a window opening
        on that verse put up comes down with the landing, or now if none."""
        self._scroll_to_verse(verse_num)
        self._scroll.unveil_unless_landing()
        return GLib.SOURCE_REMOVE

    def _flash_verse_deferred(self, verse_num):
        self._flash_verse(verse_num)
        return GLib.SOURCE_REMOVE

    # ── Current-verse indicator ──────────────────────────────────────────
    # A persistent subtle cue on the active verse (last clicked or
    # navigated-to). Applied to the verse-number range only — sits on
    # the left edge of the verse, visually distinct from the 1 s flash
    # (yellow text background) and the user's annotation highlight
    # (multi-color verse-text background). Bounded tag — lives across
    # chapter renders, cleared and re-applied on selection changes.

    _CURRENT_VERSE_TAG_NAME = '_current_verse'

    def _ensure_current_verse_tag(self):
        table = self._buffer.get_tag_table()
        tag = table.lookup(self._CURRENT_VERSE_TAG_NAME)
        if tag is not None:
            return tag
        dark = Adw.StyleManager.get_default().get_dark()
        # Foreground-only styling avoids the rectangle-looks-like-
        # selection problem. Purple accent — distinct from the blue
        # _note_marker and from highlight backgrounds (yellow/green/
        # blue/orange), so a current verse with a note still reads
        # clearly. No size change — keeps line height stable when
        # toggling between verses.
        fg = '#d4a8ff' if dark else '#7a4dbf'
        return self._buffer.create_tag(
            self._CURRENT_VERSE_TAG_NAME,
            foreground=fg,
            weight=Pango.Weight.BOLD)

    def _set_current_verse_indicator(self, verse_num):
        """Apply the active-verse indicator to verse_num (or clear if
        None). Idempotent: prior placements are removed first so only
        one verse ever shows the cue at a time."""
        table = self._buffer.get_tag_table()
        tag = table.lookup(self._CURRENT_VERSE_TAG_NAME)
        if tag is not None:
            self._buffer.remove_tag(
                tag,
                self._buffer.get_start_iter(),
                self._buffer.get_end_iter())
        if not verse_num:
            return
        # Bibles only. Commentary sections render their verse anchor as
        # an injected "Verse N" / "Verses A-B" header, not as " N "; the
        # indicator's offset math would paint the first few letters of
        # the word "Verse" in accent color. The header itself already
        # marks the active section visually.
        if self._module_type != 'Biblical Texts':
            return
        ranges = self._verse_ranges(verse_num)
        if not ranges:
            return
        vnum_start, vtext_start, _ = ranges
        tag = self._ensure_current_verse_tag()
        # Bump priority so anonymous insert_markup tags from subsequent
        # annotation applies don't out-rank us.
        tag.set_priority(table.get_size() - 1)
        self._buffer.apply_tag(tag, vnum_start, vtext_start)

    def _verse_state_text(self, verse_num):
        """"Jonah 2:3, highlighted yellow, has note" — the reference plus
        whatever a sighted reader can see painted on the verse.

        The highlight band, the underline, and the note indicator are drawn
        by BibleTextView (pixels, no semantics), so this is the only way an
        AT user learns they are there."""
        parts = [f'{book_label(self._book)} {self._chapter}:{verse_num}']
        if self._module_type == 'Biblical Texts':
            annos = annotations.get_annotations(
                self._module, self._book, self._chapter)
            anno = (annos or {}).get(str(verse_num), {})
            if isinstance(anno, str):
                anno = {'highlight': anno}
            anno = anno or {}
            import annotation_dialogs
            color = annotation_dialogs.highlight_name(anno.get('highlight'))
            if color:
                parts.append(_('highlighted {color}').format(
                    color=color.lower()))
            elif anno.get('highlight'):
                parts.append(_('highlighted'))
            if anno.get('underline'):
                parts.append(_('underlined'))
            if anno.get('note'):
                parts.append(_('has note'))
            # Only when they are shown: the map is populated whether or not
            # the markers are drawn, and announcing a footnote a reader can
            # neither see nor reach is worse than silence.
            if self._show_footnotes:
                notes = self._chapter_footnotes
                if any(v == verse_num for v, _n in notes):
                    parts.append(_('has footnotes'))
        return ', '.join(parts)

    def _announce_verse_state(self, verse_num):
        """Speak the verse the reader just moved to, and its annotation
        state, without moving focus.

        The navigation flash and the current-verse indicator are painted
        cues; this is their AT equivalent. Also parked on the view as its
        accessible description, so the state is still discoverable after
        the announcement has passed."""
        if not verse_num or not self._is_verse_navigable():
            return
        text = self._verse_state_text(verse_num)
        a11y.set_accessible_description(self._view, text)
        a11y.announce(self._view, text)

    def _verse_ranges(self, verse_num):
        """Return (vnum_start, vtext_start, vtext_end) iters for verse_num
        in the current buffer, or None if the verse isn't applied here.

        The verse number span is rendered as " {N} " (leading space, digits,
        trailing space, N as printed) — so vtext_start is len(str(N))+2 chars past
        vnum_start. This lets highlight/underline tags target the verse
        text only, leaving the gray verse number untouched."""
        tag = self._buffer.get_tag_table().lookup(f'vnum_{verse_num}')
        if not tag:
            return None
        vnum_start = self._buffer.get_start_iter()
        if not vnum_start.has_tag(tag):
            if not vnum_start.forward_to_tag_toggle(tag):
                return None
        vtext_end = vnum_start.copy()
        vtext_end.forward_to_tag_toggle(tag)
        vtext_start = vnum_start.copy()
        vtext_start.forward_chars(
            len(str(self._numerals.get(verse_num, verse_num))) + 2)
        return vnum_start, vtext_start, vtext_end

    def _apply_anno_tags(self, verse_num, anno, fresh=False):
        """Idempotently apply highlight / underline / note-indicator tags
        for verse_num based on the given annotation dict. Clears any prior
        annotation tags first. Does not modify the buffer text — pure tag
        manipulation, so the scroll position is preserved.

        `fresh=True` (the full-render path) skips the clear pass: the
        buffer was just rebuilt, so no annotation tags are applied yet —
        and the clearing scan is the expensive part (a tag-table foreach
        per verse made big chapters quadratic; Psalm 119 spent ~125 ms
        of its render freeze there)."""
        # Annotations are a Bible-only feature. Commentary panes tag whole
        # sections under vnum_*, so the verse-number offset math would paint
        # the section header (e.g. the first letters of "Verses 1-7"). The
        # render path guards its own call (is_commentary); guard here too so
        # the _refresh_verse_annotation path can't leak onto non-Bible panes.
        if self._module_type != 'Biblical Texts':
            return
        ranges = self._verse_ranges(verse_num)
        if not ranges:
            return
        vnum_start, vtext_start, vtext_end = ranges
        table = self._buffer.get_tag_table()

        if not fresh:
            # Clear any previous annotation tags from the verse's ranges. The
            # highlight background can reach back over the verse number, so
            # clear from vnum_start (removing where a tag isn't applied is a
            # no-op).
            old_tags = []
            def _collect(t, _data):
                name = t.get_property('name') or ''
                if name.startswith('hl_') or name == '_ul_text':
                    old_tags.append(t)
            table.foreach(_collect, None)
            for t in old_tags:
                self._buffer.remove_tag(t, vnum_start, vtext_end)
            note_tag = table.lookup('_note_marker')
            if note_tag:
                self._buffer.remove_tag(note_tag, vnum_start, vtext_start)

        if isinstance(anno, str):
            anno = {'highlight': anno, 'underline': False, 'note': None}
        anno = anno or {}
        highlight = anno.get('highlight')

        # The highlight band is painted by BibleTextView (uniform height); a
        # change here means it must repaint.
        self._view.queue_draw()

        if not (highlight or anno.get('underline') or anno.get('note')):
            return

        def _bump(t):
            # Annotation tags created during chapter render get out-prioritized
            # by anonymous insert_markup tags created on later chapter renders
            # (same priority-decay we hit with flash). Bump to top each apply.
            t.set_priority(table.get_size() - 1)

        if highlight:
            rendered = _render_highlight(highlight)
            # Zero-visual marker tag: BibleTextView reads its range + color
            # (from the `hl_bg_<rgba>` name) and paints the translucent band
            # itself, spanning the verse number too so it's continuous. No text
            # foreground — the band's translucency keeps the reading text (and
            # the gray verse number) legible in both light and dark mode.
            bg_name = f'hl_bg_{rendered}'
            bg = table.lookup(bg_name)
            if not bg:
                bg = self._buffer.create_tag(bg_name)
            self._buffer.apply_tag(bg, vnum_start, vtext_end)

        if anno.get('underline'):
            ul = table.lookup('_ul_text')
            if not ul:
                # Zero-visual marker: BibleTextView paints a uniform line for
                # this range (a Pango underline dips/thickens under the drop cap).
                ul = self._buffer.create_tag('_ul_text')
            _bump(ul)
            self._buffer.apply_tag(ul, vtext_start, vtext_end)

        if anno.get('note'):
            nt = table.lookup('_note_marker')
            if not nt:
                nt = self._buffer.create_tag(
                    '_note_marker',
                    foreground='#5b8def',
                    weight=Pango.Weight.BOLD,
                )
            _bump(nt)
            self._buffer.apply_tag(nt, vnum_start, vtext_start)

    def _refresh_verse_annotation(self, verse_num):
        """Re-read this verse's stored annotation and re-apply the visual
        tags. Called by the in-place right-click handlers so the buffer
        text doesn't have to be rebuilt."""
        annos = annotations.get_annotations(
            self._module, self._book, self._chapter)
        v_anno = (annos or {}).get(str(verse_num), {})
        self._apply_anno_tags(verse_num, v_anno)
        # Annotating is a user action whose whole result is a painted band —
        # say what it did, or an AT user gets no confirmation at all.
        self._announce_verse_state(verse_num)

    def _flash_verse(self, verse_num):
        tag = self._buffer.get_tag_table().lookup(f'vnum_{verse_num}')
        if not tag:
            return

        # The flash is the "you arrived here" cue; announce its AT equivalent.
        self._announce_verse_state(verse_num)

        # Find the exact start of this verse's tag range
        start = self._buffer.get_start_iter()
        if not start.has_tag(tag):
            if not start.forward_to_tag_toggle(tag):
                return

        # Find the end: forward_to_tag_toggle from inside the tag skips
        # the toggle AT the current position and lands on the closing toggle
        end = start.copy()
        end.forward_to_tag_toggle(tag)

        flash_tag = self._buffer.get_tag_table().lookup('_flash')
        if not flash_tag:
            # Pure marker — no foreground. BibleTextView paints the translucent
            # band from this tag's range; the reading text keeps its own colour
            # so applying/removing the flash never desyncs the glyph colour from
            # the band (the bug that left text low-contrast during the flash and
            # dark after it).
            flash_tag = self._buffer.create_tag('_flash')

        # One "you are here" at a time: a new arrival takes the band off
        # the last, and a fade still running on it stops. Removing a tag
        # invalidates iterators, so the range is carried as offsets.
        start_offset, end_offset = start.get_offset(), end.get_offset()
        self._cancel_all_flashes()
        self._buffer.apply_tag(
            flash_tag, self._buffer.get_iter_at_offset(start_offset),
            self._buffer.get_iter_at_offset(end_offset))
        # On at once, since it is the answer to the jump; held; then faded
        # out rather than snapped off (MOTION_RESEARCH M2). The fade is paint
        # only, so it cannot move the text or the scroll anchor.
        self._view.set_flash_fade(1.0)
        # Force the textview to repaint — apply_tag alone sometimes fails to
        # invalidate the right screen region after a scroll, leaving the
        # tag applied at the correct buffer offset but the visible verse
        # rendered as if the tag isn't there.
        self._view.queue_draw()
        holder = [0]

        def _fade():
            self._flash_timers.discard(holder[0])
            anim = Adw.TimedAnimation.new(
                self._view, 1.0, 0.0, motion.DURATION_EMPHASIZED,
                Adw.CallbackAnimationTarget.new(self._view.set_flash_fade))
            anim.set_easing(motion.EASE_FADE)
            anim.connect('done', lambda _a: self._cancel_all_flashes())
            self._flash_anim = anim
            anim.play()

            # Stall-safety: a frame clock that never ticks (headless, a
            # hidden window) must not leave the band on the page.
            def _force_done():
                if self._flash_anim is anim:
                    anim.skip()
                return GLib.SOURCE_REMOVE

            GLib.timeout_add(motion.DURATION_EMPHASIZED + 500, _force_done)
            return GLib.SOURCE_REMOVE

        # Buffer-reset paths (chapter/module change) clear the flash via
        # _cancel_all_flashes() so stale offsets can't leak into new content.
        holder[0] = GLib.timeout_add(motion.FLASH_HOLD_MS, _fade)
        self._flash_timers.add(holder[0])

    def _cancel_all_flashes(self):
        for sid in list(self._flash_timers):
            try:
                GLib.source_remove(sid)
            except Exception:
                pass
        self._flash_timers.clear()
        anim, self._flash_anim = self._flash_anim, None
        if anim is not None:
            anim.pause()
        flash_tag = self._buffer.get_tag_table().lookup('_flash')
        if flash_tag:
            self._buffer.remove_tag(
                flash_tag,
                self._buffer.get_start_iter(),
                self._buffer.get_end_iter(),
            )
        self._view.set_flash_fade(1.0)


    def _tag_strong_words(self, start_iter, end_iter, raw_html):
        segments = _extract_segments(raw_html)
        if not any(s for _, s, _m in segments):
            return

        verse_text = self._buffer.get_text(start_iter, end_iter, False)
        start_offset = start_iter.get_offset()
        search_pos = 0

        for word_html, strong_nums, morph in segments:
            word_plain = _html_mod.unescape(re.sub(r'<[^>]+>', '', word_html))
            if not word_plain.strip():
                continue

            idx = verse_text.find(word_plain, search_pos)
            if idx == -1:
                stripped = word_plain.strip()
                idx = verse_text.find(stripped, search_pos)
                if idx == -1:
                    # Case-insensitive last resort: the small-caps divine
                    # name downcases the buffer text ("LORD" → "Lord" —
                    # the span only *draws* capitals), so the raw segment
                    # no longer matches exactly and the word would lose
                    # its Strong's tag. Case transforms preserve length,
                    # so the offsets stay exact.
                    idx = verse_text.lower().find(
                        stripped.lower(), search_pos)
                    if idx == -1:
                        continue
                word_plain = stripped

            if not strong_nums:
                search_pos = idx + len(word_plain)
                continue

            # Locate each English word inside the segment so we can apply
            # a separate Strong's tag per word. SWORD's KJV-style markup
            # uses one of three patterns:
            #   (a) one Strong's, one English word — simple
            #   (b) one Strong's, multiple English words — one Greek word
            #       translated as a phrase ("his own", "he went out");
            #       apply the same Strong's to every word
            #   (c) multiple Strong's, matching English words — one Greek
            #       word per English word in source order ("the synagogue"
            #       → G3588 G4864); pair by index
            # Before this split, (c) was applied as a single multi-word
            # range tagged with only the first Strong's, so clicking
            # "synagogue" returned G3588 ("the") — the user's bug report.
            word_offsets = [(wm.start(), wm.end() - wm.start())
                            for wm in re.finditer(r'\S+', word_plain)]
            if not word_offsets:
                search_pos = idx + len(word_plain)
                continue

            # When more Greek words collapse to fewer English words (e.g.
            # "τῶν χειρῶν" → "hands", tagged G3588 G5495), the Greek
            # definite article G3588 is grammatical filler — drop it so
            # the content word's Strong's reaches the English word
            # instead. Only do this when counts mismatch; matched-count
            # phrases like "the synagogue" (G3588 G4864 → "the synagogue")
            # legitimately pair article with article.
            effective_nums = strong_nums
            if len(strong_nums) > len(word_offsets):
                filtered = [s for s in strong_nums if s != 'G3588']
                if filtered:
                    effective_nums = filtered

            if len(effective_nums) == len(word_offsets):
                pairs = list(zip(effective_nums, word_offsets))
            elif len(effective_nums) == 1:
                pairs = [(effective_nums[0], wo) for wo in word_offsets]
            else:
                # Still mismatched (rare). Pair by index for as many as
                # we can; tag any remaining English words with the last
                # Strong's so clicking still triggers something sensible.
                pairs = list(zip(effective_nums, word_offsets))
                if len(word_offsets) > len(effective_nums):
                    last = effective_nums[-1]
                    pairs.extend((last, wo) for wo in word_offsets[len(effective_nums):])

            for strong_num, (local_off, local_len) in pairs:
                s = self._buffer.get_iter_at_offset(start_offset + idx + local_off)
                e = self._buffer.get_iter_at_offset(start_offset + idx + local_off + local_len)
                tag_name = f"strg:{strong_num}"
                tag = self._buffer.get_tag_table().lookup(tag_name)
                if not tag:
                    # No static underline — every Bible verse otherwise turns
                    # into a wall of underlines. Discoverability is provided
                    # by the on-hover underline applied dynamically by
                    # _on_view_motion.
                    tag = self._buffer.create_tag(tag_name)
                self._buffer.apply_tag(tag, s, e)
                if morph:
                    morph_tag_name = f"morph:{morph}"
                    mtag = self._buffer.get_tag_table().lookup(morph_tag_name)
                    if not mtag:
                        mtag = self._buffer.create_tag(morph_tag_name)
                    self._buffer.apply_tag(mtag, s, e)

            # Phrase tag — applied over the whole multi-word or multi-
            # Strong's segment so the click handler can surface phrase
            # context in the lexicon header. For idioms like "God forbid"
            # (G3361 + G1096) clicking "God" returns G3361 (per markup),
            # but the user benefits from seeing they clicked into a
            # phrase, not a literal one-to-one word lookup.
            if len(strong_nums) > 1 or len(word_offsets) > 1:
                phrase_tag_name = f'phrase:{"+".join(strong_nums)}'
                phrase_tag = self._buffer.get_tag_table().lookup(phrase_tag_name)
                if not phrase_tag:
                    phrase_tag = self._buffer.create_tag(phrase_tag_name)
                first_off, _ = word_offsets[0]
                last_off, last_len = word_offsets[-1]
                ps = self._buffer.get_iter_at_offset(start_offset + idx + first_off)
                pe = self._buffer.get_iter_at_offset(start_offset + idx + last_off + last_len)
                self._buffer.apply_tag(phrase_tag, ps, pe)

            search_pos = idx + len(word_plain)

    def _on_view_motion(self, controller, x, y):
        """Apply a transient hover-underline tag to the Strong's-tagged
        word under the cursor; clear when the cursor leaves any tagged
        word. Also feeds the hover-preview dwell tracker (Advanced,
        default off) — every exit path reports 'not on a word' so a
        pending dwell can't fire for a word the cursor already left."""
        # Over a harmony sign, the pointer says it can be clicked: the
        # sign is paint, so nothing else would.
        bx, by = self._view.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(x), int(y))
        on_sign = self._view.harmony_sign_at(bx, by) is not None
        if on_sign != getattr(self, '_on_sign', False):
            self._on_sign = on_sign
            if on_sign:
                self._cursor_off_sign = self._view.get_cursor()
                self._view.set_cursor_from_name('pointer')
            else:
                self._view.set_cursor(self._cursor_off_sign)
        if not self._lexicon_enabled:
            self._clear_strg_hover()
            self._hover_track(None, None, x, y)
            return
        bx, by = self._view.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(x), int(y))
        found, it = self._view.get_iter_at_location(bx, by)
        if not found:
            self._clear_strg_hover()
            self._hover_track(None, None, x, y)
            return
        # Last strg: tag wins, mirroring the click path — a fused tag
        # (e.g. 'the synagogue', G3588+G4864) must gloss the same entry
        # a click would open.
        strong = None
        for t in it.get_tags():
            name = t.get_property('name') or ''
            if name.startswith('strg:'):
                strong = name[5:]
        if strong is None:
            self._clear_strg_hover()
            self._hover_track(None, None, x, y)
            return
        # Find the word boundaries around `it` and apply the hover tag there.
        word_start = it.copy()
        word_end = it.copy()
        if not word_start.starts_word():
            word_start.backward_word_start()
        if not word_end.ends_word():
            word_end.forward_word_end()
        new_range = (word_start.get_offset(), word_end.get_offset())
        # Before the unchanged-range early-out: the dwell detector needs
        # every motion event to measure whether the cursor has stopped.
        self._hover_track(new_range, strong, x, y)
        if new_range == self._strg_hover_range:
            return
        self._clear_strg_hover()
        hover_tag = self._buffer.get_tag_table().lookup('_strg_hover')
        if not hover_tag:
            # Subtle: thin underline, slightly muted accent color. The
            # tag is created lazily so its priority lands above the
            # anonymous span tags created during chapter render.
            dark = Adw.StyleManager.get_default().get_dark()
            # Foreground only — the dotted underline is painted by
            # BibleTextView (Pango has no dotted underline), so the lexicon mark
            # reads distinctly from the solid annotation underline.
            hover_tag = self._buffer.create_tag(
                '_strg_hover',
                foreground=self._paper_ink(dark)['_ink_link'],
            )
        table = self._buffer.get_tag_table()
        hover_tag.set_priority(table.get_size() - 1)
        self._buffer.apply_tag(hover_tag, word_start, word_end)
        self._strg_hover_range = new_range

    def _clear_strg_hover(self):
        if self._strg_hover_range is None:
            return
        hover_tag = self._buffer.get_tag_table().lookup('_strg_hover')
        if hover_tag:
            s = self._buffer.get_iter_at_offset(self._strg_hover_range[0])
            e = self._buffer.get_iter_at_offset(self._strg_hover_range[1])
            self._buffer.remove_tag(hover_tag, s, e)
        self._strg_hover_range = None

    def _on_view_leave(self):
        """Cursor left the reading view — possibly into the hover gloss,
        whose own motion controller cancels the grace on entry."""
        self._clear_strg_hover()
        if self._hover_preview:
            self._hover_cancel_dwell()
            self._hover_arm_grace()

    # ── Hover-to-preview (Appearance ▸ Advanced, default off) ────────────

    def set_hover_preview(self, enabled):
        if self._hover_preview == bool(enabled):
            return
        self._hover_preview = bool(enabled)
        if not self._hover_preview:
            self._hover_cancel_dwell()
            self._hover_cancel_grace()
            if self._hover_gloss_range is not None:
                self.dismiss_dict_peek()

    def _hover_track(self, word_range, strong, x, y):
        """Dwell detector: intent is the cursor *stopping* on a Strong's
        word. Wobble inside the jitter radius keeps the dwell armed; real
        movement re-anchors and restarts it; leaving the word arms the
        dismissal grace instead of killing an open gloss outright, so the
        diagonal move onto the card survives."""
        if not self._hover_preview:
            return
        if word_range is None:
            self._hover_cancel_dwell()
            self._hover_arm_grace()
            return
        if self._hover_gloss_range == word_range:
            # Back over the word the open gloss belongs to — keep it.
            self._hover_cancel_grace()
            self._hover_cancel_dwell()
            return
        cur = self._hover_word
        if cur is None or (cur[0], cur[1]) != word_range:
            # New candidate word: anchor here and arm the dwell.
            self._hover_word = (word_range[0], word_range[1], strong)
            self._hover_anchor = (x, y)
            self._hover_restart_dwell()
        else:
            dx = x - self._hover_anchor[0]
            dy = y - self._hover_anchor[1]
            if dx * dx + dy * dy > _HOVER_JITTER_PX ** 2:
                # The cursor hasn't stopped — re-anchor, restart.
                self._hover_anchor = (x, y)
                self._hover_restart_dwell()
        if (self._hover_gloss_range is not None
                and word_range != self._hover_gloss_range):
            # Crossed straight onto another word: the old gloss still
            # dismisses on grace (a new one needs its own full dwell).
            self._hover_arm_grace()

    def _hover_restart_dwell(self):
        if self._hover_timer:
            GLib.source_remove(self._hover_timer)
        self._hover_timer = GLib.timeout_add(
            motion.HOVER_DWELL_MS, self._hover_dwell_fire)

    def _hover_cancel_dwell(self):
        if self._hover_timer:
            GLib.source_remove(self._hover_timer)
            self._hover_timer = 0
        self._hover_word = None

    def _hover_arm_grace(self):
        if self._hover_gloss_range is None or self._hover_grace_timer:
            return
        self._hover_grace_timer = GLib.timeout_add(
            motion.HOVER_GRACE_MS, self._hover_grace_fire)

    def _hover_cancel_grace(self):
        if self._hover_grace_timer:
            GLib.source_remove(self._hover_grace_timer)
            self._hover_grace_timer = 0

    def _hover_grace_fire(self):
        self._hover_grace_timer = 0
        if self._hover_gloss_range is not None:
            self.dismiss_dict_peek()
        return GLib.SOURCE_REMOVE

    def _hover_dwell_fire(self):
        self._hover_timer = 0
        word = self._hover_word
        if word is None or not self._hover_preview:
            return GLib.SOURCE_REMOVE
        if self._hover_gloss_range == (word[0], word[1]):
            # This word's gloss is already up. Reachable when movement
            # inside the word re-armed the dwell while the first fetch
            # was in flight — without this, the fire would re-show the
            # same card (popdown/popup blink) and re-fetch for nothing.
            return GLib.SOURCE_REMOVE
        pop = self._peek.pop
        if (pop is not None and pop.get_visible()
                and self._hover_gloss_range is None):
            # A click-opened peek (dictionary/footnote) is up — a hover
            # must never replace something the reader asked for.
            return GLib.SOURCE_REMOVE
        start_off, end_off, strong = word
        lex = (self._lex_panel_obj if hasattr(self, '_lex_panel_obj')
               else getattr(self, '_lex_panel', None))
        if lex is not None and lex.get_visible() and lex._current_strong == strong:
            # The lexicon below already shows this word in full.
            return GLib.SOURCE_REMOVE

        def apply(text):
            gloss = _gloss_from_strong_entry(text)
            cur = self._hover_word
            if (not gloss or cur is None
                    or (cur[0], cur[1]) != (start_off, end_off)):
                return  # nothing to glance at, or the cursor moved on
            self._show_hover_gloss(start_off, end_off, strong, gloss)

        # Same key as the click peeks: a click or newer lookup supersedes
        # the gloss fetch. A raised lookup shows nothing — a hovercard
        # either appears whole or not at all.
        tasks.submit(f'peek:{id(self)}',
                     lambda _t: sword_bridge.lookup_strong(strong),
                     apply, on_error=lambda _exc: None)
        return GLib.SOURCE_REMOVE

    def _show_hover_gloss(self, start_off, end_off, strong, text):
        """The hovercard: a compact plain-text gloss of the Strong's entry
        in the shared self-healing peek, anchored at the dwelled word — a
        glance, not a study; the full lexicon stays one click away."""
        start = self._buffer.get_iter_at_offset(start_off)
        end = self._buffer.get_iter_at_offset(end_off)
        r1 = self._view.get_iter_location(start)
        r2 = self._view.get_iter_location(end)
        wx1, wy1 = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r1.x, r1.y)
        wx2, _wy = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r2.x, r2.y)
        rect = Gdk.Rectangle()
        rect.x, rect.y = wx1, wy1
        rect.width = max(1, wx2 - wx1) if r2.y == r1.y else max(1, r1.width)
        rect.height = r1.height

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        cap = Gtk.Label(label=_('Strong’s {num}').format(num=strong),
                        xalign=0)
        cap.add_css_class('caption')
        cap.add_css_class('dim-label')
        body = Gtk.Label(label=text, xalign=0, wrap=True)
        body.set_max_width_chars(44)
        # A CAP is not a FLOOR. With only the cap set, a wrapping label's
        # minimum width is its longest word, so anchored near a window edge
        # the card collapsed to a column two words wide — "Christos {khris-
        # tos} from 5548;" down the screen. The dictionary peek has always
        # asked for a width; this asks for the same one, capped the same way
        # so a narrow window still fits it.
        _root = self.get_root()
        _win_w = _root.get_width() if _root is not None else 0
        box.set_size_request(
            320 if _win_w <= 0 else max(240, min(320, _win_w - 24)), -1)
        box.append(cap)
        box.append(body)
        # Under a Spanish or Russian interface, how that language's Bible
        # renders the word; the English entry above stays.
        import renderings
        rendered = renderings.line(strong)
        if rendered:
            native = Gtk.Label(label=rendered, xalign=0, wrap=True)
            native.set_max_width_chars(44)
            native.add_css_class('dim-label')
            box.append(native)
        for m in ('top', 'bottom', 'start', 'end'):
            getattr(box, f'set_margin_{m}')(12)
        # The corridor: pointer onto the card cancels the dismissal grace;
        # leaving the card re-arms it.
        mc = Gtk.EventControllerMotion()
        mc.connect('enter', lambda *_a: self._hover_cancel_grace())
        mc.connect('leave', lambda *_a: self._hover_arm_grace())
        box.add_controller(mc)
        # The card has nothing to press, but it covers text the reader may
        # be reaching for: a press closes it and lands on the text beneath,
        # or the click did nothing and the card left 0.3 s later.
        press = Gtk.GestureClick(button=0)
        press.connect('pressed', self._on_gloss_pressed, box)
        box.add_controller(press)

        self.show_anchored_peek(self._view, rect, box)
        self._hover_gloss_range = (start_off, end_off)

    def _keep_click_in_view(self, it):
        """Keep the clicked line above what the click opens below the text.

        The cross-reference bar takes 46px and the lexicon 184px off the
        bottom of the view, a third of it together, and a word clicked low
        on the page ended up behind them. Checked once both have opened and
        a double-click has had its time."""
        if self._keep_timer:
            GLib.source_remove(self._keep_timer)
        if self._keep_mark is not None and not self._keep_mark.get_deleted():
            self._buffer.delete_mark(self._keep_mark)
        self._keep_mark = self._buffer.create_mark(None, it, True)
        self._keep_timer = GLib.timeout_add(
            self._click_settle_ms(), self._keep_click_fire)

    def _keep_click_fire(self):
        self._keep_timer = 0
        mark, self._keep_mark = self._keep_mark, None
        if mark is None or mark.get_deleted():
            return GLib.SOURCE_REMOVE
        it = self._buffer.get_iter_at_mark(mark)
        self._buffer.delete_mark(mark)
        pop = self._peek.pop
        if (not self._view.get_mapped()
                or (pop is not None and pop.get_visible())):
            # A peek points at this line; moving the text would close it.
            return GLib.SOURCE_REMOVE
        loc = self._view.get_iter_location(it)
        _x, bottom = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, 0, loc.y + loc.height)
        room = self._view.get_height() - 12
        if bottom <= room:
            return GLib.SOURCE_REMOVE
        adj = self._view.get_vadjustment()
        target = min(adj.get_value() + bottom - room,
                     adj.get_upper() - adj.get_page_size())
        self._mark_programmatic_scroll(motion.DURATION_STANDARD + 200)
        # Step by the change in each frame, not to an absolute value: the
        # tap's header reveal may slide the page in the same moment, and
        # its own steps must add to these, not be overwritten.
        last = {'v': 0.0}

        def frame(value):
            adj.set_value(adj.get_value() + value - last['v'])
            last['v'] = value

        anim = Adw.TimedAnimation.new(
            self._view, 0.0, target - adj.get_value(),
            motion.DURATION_STANDARD, Adw.CallbackAnimationTarget.new(frame))
        anim.set_easing(motion.EASE_MOVE)
        anim.connect('done', lambda _a: self._schedule_anchor_capture())
        anim.play()
        return GLib.SOURCE_REMOVE

    def _verse_on_screen(self, verse_num):
        """Whether the verse's first line is wholly in view."""
        tag = self._buffer.get_tag_table().lookup(f'vnum_{verse_num}')
        it = self._buffer.get_start_iter()
        if tag is None or (not it.has_tag(tag)
                           and not it.forward_to_tag_toggle(tag)):
            return False
        loc = self._view.get_iter_location(it)
        _x, top = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, 0, loc.y)
        return 0 <= top and top + loc.height <= self._view.get_height()

    def _gloss_point(self, box, x, y):
        """A point on the hover card, in the reading view's coordinates."""
        ok, pt = box.compute_point(self._view, Graphene.Point().init(x, y))
        return (pt.x, pt.y) if ok else None

    def _on_gloss_pressed(self, gesture, _n_press, x, y, box):
        at = self._gloss_point(box, x, y)
        button = gesture.get_current_button()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        # Closing the card unmaps it, so its release never comes: the
        # click is played out whole here.
        self.dismiss_dict_peek()
        if at is None:
            return
        if button == Gdk.BUTTON_SECONDARY:
            self._on_right_click(gesture, 1, *at)
        elif button == Gdk.BUTTON_PRIMARY:
            self._on_left_click(gesture, 1, *at)
            self._on_left_release(gesture, 1, *at)

    def _on_zoom_scroll(self, controller, _dx, dy):
        """Ctrl+wheel = adjust font size. Without Ctrl, return False so
        the ScrolledWindow handles normal vertical scrolling unchanged."""
        if not self._on_font_size_request or dy == 0:
            return False
        event = controller.get_current_event()
        if event is None:
            return False
        if not (event.get_modifier_state() & Gdk.ModifierType.CONTROL_MASK):
            return False
        # Wheel up (dy < 0) = zoom in, wheel down (dy > 0) = zoom out —
        # matches browsers + every text reader.
        self._on_font_size_request(-0.5 if dy > 0 else 0.5)
        return True

    def _on_zoom_gesture(self, gesture, scale):
        """Touchpad pinch-to-zoom. The gesture reports cumulative scale
        from its 'begin' point — we convert deltas above a small threshold
        into discrete font-size steps so the gesture feels responsive
        without runaway zooming."""
        if not self._on_font_size_request:
            return
        ratio = scale / self._zoom_gesture_accum
        if ratio >= 1.15:
            self._on_font_size_request(0.5)
            self._zoom_gesture_accum = scale
        elif ratio <= 0.87:
            self._on_font_size_request(-0.5)
            self._zoom_gesture_accum = scale

    def _targets_at_iter(self, it):
        """What the reading text offers at `it`: the verse it belongs to and
        any lookup the position carries.

        Returns `(targets, it)` — the iter comes back because a footnote
        marker re-anchors it (see below). Shared by the click handler and the
        keyboard verse cursor, so the two can never disagree about what a
        position means."""
        targets = {'verse': None, 'strong': None, 'morph': None,
                   'devref': None, 'fnote': None, 'phrase_tag': None,
                   'note': False}
        for tag in it.get_tags():
            name = tag.get_property('name')
            if name == '_note_marker':
                # The verse number of a verse with a note, drawn bold blue.
                targets['note'] = True
            elif name and name.startswith('strg:'):
                targets['strong'] = name[5:]
            elif name and name.startswith('vnum_'):
                try:
                    targets['verse'] = int(name.split('_')[1])
                except (ValueError, IndexError):
                    pass
            elif name and name.startswith('morph:'):
                targets['morph'] = name[6:]
            elif name and name.startswith('devref:'):
                targets['devref'] = name[7:]
            elif name and name.startswith('fnote:'):
                targets['fnote'] = name[6:]
            elif name and name.startswith('phrase:'):
                targets['phrase_tag'] = tag
        if not self._show_footnotes:
            # The markers are still in the buffer when they are switched off,
            # merely not drawn — and the probe below deliberately looks one
            # character to each side, so a click on the letter beside a hidden
            # marker resolved to it and opened a note the reader had turned
            # off. Nothing invisible is a click target.
            targets['fnote'] = None
        elif targets['fnote'] is None:
            # A marker is a single narrow superscript glyph, and
            # get_iter_at_location resolves a click on its right half to
            # the NEXT character — so exact-iter tagging misses half the
            # glyph. Probe one char to each side and accept a marker there.
            for step in (-1, 1):
                p = it.copy()
                moved = p.backward_char() if step < 0 else p.forward_char()
                if not moved:
                    continue
                for tag in p.get_tags():
                    name = tag.get_property('name') or ''
                    if name.startswith('fnote:'):
                        targets['fnote'] = name[6:]
                        it = p  # anchor the peek on the marker itself
                        break
                if targets['fnote']:
                    break
        return targets, it

    def _on_left_click(self, gesture, n_press, x, y):
        # Stash press position so _on_left_release can distinguish a true
        # click (collapse phantom selection) from a drag-select (preserve).
        self._click_press_pos = (x, y)
        bx, by = self._view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        sids = self._view.harmony_sign_at(bx, by)
        if sids is not None:
            if n_press == 1:
                self._peek.show_harmony_peek(sids, bx, by)
            return
        found, it = self._view.get_iter_at_location(bx, by)
        if not found:
            return
        targets, it = self._targets_at_iter(it)
        verse_num = targets['verse']
        strong_num = targets['strong']
        morph = targets['morph']
        devref = targets['devref']
        fnote = targets['fnote']
        phrase_tag = targets['phrase_tag']
        if n_press > 1:
            return
        if devref:
            result = sword_bridge.parse_osis_ref(devref)
            if result and self._on_word_study_navigate:
                self._on_word_study_navigate(*result)
            return
        if fnote:
            # Peek only — no verse broadcast, so the other pane doesn't
            # re-render (and reflow) underneath the open popover.
            self._peek.show_footnote_peek(fnote, it)
            return
        if verse_num is not None:
            self._selected_verse = verse_num
            self._set_current_verse_indicator(verse_num)
            self._announce_verse_state(verse_num)
            # Resume keyboard stepping from wherever the pointer just landed.
            self._cursor.sync_to(verse_num)
            self._keep_click_in_view(it)
        if targets['note'] and verse_num is not None:
            # The reader's own note, read where it is. Reading it used to
            # take the menu and the editor. No broadcast, as for a footnote:
            # the other pane must not reflow under the open peek.
            self._peek.show_note_peek(verse_num, it)
            return
        if strong_num and self._on_word_click:
            # Resolve phrase context — the full English phrase text and
            # the full Strong's chain on the source <w> tag — so the
            # lexicon header can show that the click landed inside a
            # multi-word translation (idiomatic or otherwise).
            phrase_chain = None
            phrase_text = None
            if phrase_tag is not None:
                pname = phrase_tag.get_property('name') or ''
                if pname.startswith('phrase:'):
                    phrase_chain = pname[len('phrase:'):].split('+')
                    ps = it.copy()
                    pe = it.copy()
                    ps.backward_to_tag_toggle(phrase_tag)
                    pe.forward_to_tag_toggle(phrase_tag)
                    phrase_text = self._buffer.get_text(ps, pe, False).strip()
            # Stash for _on_left_release — see gesture setup comment.
            self._pending_strong_click = (strong_num, morph,
                                          phrase_chain, phrase_text)
        # Broadcast on every verse click, even when this pane's _selected_verse
        # already matches — it may match because the OTHER pane just broadcast
        # this same verse to us (select_verse writes _selected_verse on the
        # receiving pane). Suppressing the back-broadcast here meant pane2 → pane1
        # never re-highlighted after pane1 had previously broadcast to pane2.
        # No infinite-loop risk: select_verse() doesn't call _on_verse_select.
        if verse_num is not None and self._on_verse_select:
            self._on_verse_select(self, verse_num)

    def _on_left_release(self, gesture, n_press, x, y):
        pending = self._pending_strong_click
        self._pending_strong_click = None

        # Collapse phantom selection from a near-zero-movement click (the
        # legacy safety net for the lexicon-swap reflow case), but PRESERVE
        # selections that came from a genuine drag — otherwise drag-select
        # never sticks and Ctrl+C has nothing to copy.
        press_pos = getattr(self, '_click_press_pos', None)
        self._click_press_pos = None
        is_drag = False
        if press_pos is not None:
            is_drag = max(abs(x - press_pos[0]),
                          abs(y - press_pos[1])) > 4
        if not is_drag:
            bounds = self._buffer.get_selection_bounds()
            if bounds:
                self._buffer.place_cursor(bounds[0])

        if pending is None:
            return
        strong_num, morph, phrase_chain, phrase_text = pending
        self._current_morph = morph
        self._current_phrase = (phrase_chain, phrase_text)
        self._on_word_click(self, strong_num)

    def grab_content_focus(self) -> bool:
        """Put the keyboard on whatever this pane is SHOWING.

        `_view` is the Bible text view and it stays in the content stack when
        another reader is on top of it — visible, but not mapped. GTK grants
        `grab_focus` to such a widget, so "Focus left pane" landed the caret
        on something the reader cannot see: arrow keys moved through hidden
        text, and the genealogy chart — which is focusable and carries the
        chart's text equivalent for a screen reader — never got the focus at
        all. The same held for every reader that is not a Bible.
        """
        if self._view.get_mapped():
            return self._view.grab_focus()
        shown = self._content_stack.get_visible_child()
        if shown is None:
            return self._view.grab_focus()

        def first_focusable(w):
            if w.get_focusable() and w.get_mapped():
                return w
            child = w.get_first_child()
            while child is not None:
                got = first_focusable(child)
                if got is not None:
                    return got
                child = child.get_next_sibling()
            return None

        target = first_focusable(shown)
        return target.grab_focus() if target is not None else False

    # ── Peek delegators (pane_peek.py) ───────────────────────────────────

    def dismiss_dict_peek(self):
        """Close an open peek; True if one was open (the window's Escape)."""
        return self._peek.dismiss()

    def show_anchored_peek(self, anchor_widget, rect, content):
        self._peek.show_anchored(anchor_widget, rect, content)

    def attach_dict_to_label(self, label):
        """Double-click look-up on a card's label (commentary, caption)."""
        self._peek.attach_to_label(label)

    # ── Lexicon panel delegators ─────────────────────────────────────────

    def _lex_scan_module(self):
        """Module the lexicon panel's word-study scan reads. The interlinear
        pseudo-modules have no SWORD text (the scan would find 0 matches for
        every word), so they scan the tagged original-language source the
        morph lookups already rely on — MorphGNT for the Greek NT, OSHB for
        the Hebrew OT. Absent those, the pane's own module: the scan then
        reads the interlinear's own words (lexicon_panel._scan_chapter)."""
        if self._is_interlinear:
            import interlinear_data
            tagged = ('OSHB' if interlinear_data.is_hebrew(self._module)
                      else 'MorphGNT')
            if tagged in sword_bridge.module_names():
                return tagged
        return self._module

    def show_lexicon_loading(self, strong_num):
        """Reveal the lexicon panel with a spinner immediately when the
        user clicks a Strong's word. The actual content arrives later
        via show_lexicon(). Without this the panel is blank for several
        hundred ms on the first click of a session while SWORD warms up."""
        self._lex_panel.set_context(self._book, self._lex_scan_module())
        chain, text = getattr(self, '_current_phrase', (None, None))
        self._lex_panel.show_loading(strong_num,
                                     morph=self._current_morph,
                                     phrase_chain=chain,
                                     phrase_text=text)

    def show_lexicon(self, strong_num, text, morph=None, phrase=(None, None)):
        """Called from window.py on Bible-text word click. The window has
        already fetched the definition text asynchronously and passes the
        morph + phrase snapshot taken at click time — threaded through rather
        than re-read here, so a rapid second click can't swap them under us."""
        self._lex_panel.set_context(self._book, self._lex_scan_module())
        chain, ptext = phrase
        self._lex_panel.show(strong_num, text,
                             morph=morph,
                             phrase_chain=chain,
                             phrase_text=ptext)

    def _hide_lexicon(self):
        if self._lex_panel_obj is not None:
            self._lex_panel_obj.hide()

    def _init_outer_paned_position(self):
        """Called by LexiconPanel via the on_first_show callback — sets
        the vertical Paned's divider so the lex panel gets ~200px tall
        on first reveal, scaling proportionally on later window resizes."""
        h = self._lex_paned.get_allocated_height()
        if h > 200:
            avail = self._lex_paned._available(h)
            self._lex_paned.set_fraction(max(0.35, min(0.9, (avail - 200) / avail)))
        else:
            self._lex_paned.set_fraction(0.72)
        return GLib.SOURCE_REMOVE

    def _verses_in_range(self, start, end):
        seen = set()
        verses = []
        it = start.copy()
        while it.compare(end) <= 0:
            for tag in it.get_tags():
                name = tag.get_property('name') or ''
                if name.startswith('vnum_'):
                    try:
                        v = int(name.split('_')[1])
                    except (ValueError, IndexError):
                        continue
                    if v not in seen:
                        seen.add(v)
                        verses.append(v)
            if not it.forward_to_tag_toggle(None):
                break
        return sorted(verses)

    def _on_right_click(self, gesture, n_press, x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

        bx, by = self._view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        found, it = self._view.get_iter_at_location(bx, by)
        if not found:
            return

        if self._buffer.get_has_selection():
            start, end = self._buffer.get_selection_bounds()
            verses = self._verses_in_range(start, end)
        else:
            verses = []
            for tag in it.get_tags():
                name = tag.get_property('name') or ''
                if name.startswith('vnum_'):
                    try:
                        verses = [int(name.split('_')[1])]
                    except (ValueError, IndexError):
                        continue
                    break

        if not verses:
            return
        import annotation_dialogs
        annotation_dialogs.show_study_menu(self, verses, x, y)

    def current_verses(self):
        """The verses the reader is on, for a door that is not a right-click.

        The selection first — it is the one unambiguous statement of intent —
        then the keyboard verse cursor, then the verse the pane last landed
        on. Empty when the pane is showing something without numbered verses,
        which is the caller's cue to fall back to the whole chapter.
        """
        if not self._is_verse_navigable():
            return []
        if self._buffer.get_has_selection():
            start, end = self._buffer.get_selection_bounds()
            verses = self._verses_in_range(start, end)
            if verses:
                return verses
        for verse in (self._cursor.verse, self._selected_verse):
            if verse and self._verse_ranges(verse):
                return [verse]
        return []

    def _on_passage_actions(self, _btn):
        """The toolbar's ⋮ — the study menu, opened from the chrome.

        Anchored to the button rather than to a click point, and given the
        whole chapter's first verse when nothing is selected, so the menu
        always has something to be about.
        """
        verses = self.current_verses()
        if not verses:
            # `_rendered_verses` is (number, html) pairs, and a chapter can
            # open on a verse the buffer never tagged, so take the first one
            # this buffer can actually resolve.
            verses = next(
                ([v] for v, _html in (self._rendered_verses or [])
                 if self._verse_ranges(v)), [])
            if not verses:
                return
        import annotation_dialogs
        annotation_dialogs.build_study_menu(
            self, verses, 0, 0, anchor=self._passage_btn).popup()

    def _update_chapter_note_indicator(self):
        if annotations.get_chapter_note(self._module, self._book, self._chapter):
            self._chapter_note_btn.add_css_class('accent')
        else:
            self._chapter_note_btn.remove_css_class('accent')

    def _connect_style_manager(self):
        if self._style_handlers:
            return
        mgr = Adw.StyleManager.get_default()
        self._style_handlers = (
            mgr.connect('notify::dark', self._on_theme_changed),
            mgr.connect('notify::high-contrast', self._on_theme_changed),
        )

    def _disconnect_style_manager(self):
        if not self._style_handlers:
            return
        mgr = Adw.StyleManager.get_default()
        for hid in self._style_handlers:
            mgr.disconnect(hid)
        self._style_handlers = ()

    def _on_theme_changed(self, *_):
        # Bail if this pane has been detached from its window (e.g. a theme
        # change before unrealize) — avoids touching a destroyed buffer.
        if self.get_root() is None:
            return
        self._update_font_css()
        self._apply_reading_page_edge()
        # The indicator bakes its background at creation, and _ensure_current_
        # verse_tag hands back an existing tag without looking at its colour.
        # Drop it here rather than on the recolour path alone: a pane showing a
        # devotional still holds the tag from the Bible it showed before, and
        # would go back to that Bible wearing the other theme's purple.
        table = self._buffer.get_tag_table()
        cv = table.lookup(self._CURRENT_VERSE_TAG_NAME)
        if cv is not None:
            table.remove(cv)
        if self._is_verse_navigable() and self._rendered_verses is not None:
            # Same text, new colours: recolour it where it stands. Rebuilding
            # the chapter to change four values threw the reading position
            # away and then spent the whole anchor apparatus recovering it.
            self._recolour_for_theme()
        else:
            self._fetch_and_render()

    def _recolour_for_theme(self):
        """Repaint the chapter's theme-dependent colours without a re-render.

        Three kinds of colour live in the buffer, and only these three: the
        `_ink_*` spans the render adopted, which can simply be set; the tags
        whose NAME carries the colour (`hl_bg_<rgba>` and the current-verse
        indicator), which cannot be mutated and are re-applied instead; and
        the colours BibleTextView resolves at paint time, which need nothing
        but a redraw.
        """
        dark = Adw.StyleManager.get_default().get_dark()
        ink = self._paper_ink(dark)
        table = self._buffer.get_tag_table()
        for name, hexcol in ink.items():
            tag = table.lookup(name)
            if tag is not None:
                tag.set_property('foreground', hexcol)
        # The cap is the one entry in that table whose colour is conditional:
        # the loop above just set a foreground on it, which would light up a
        # cap the reader has turned off. This has the last word.
        self._sync_dropcap_ink()
        # Created lazily on first hover and outlives the render, so it is the
        # one span the adoption pass never sees.
        hover = table.lookup('_strg_hover')
        if hover is not None:
            hover.set_property('foreground', ink['_ink_link'])

        # The highlight band's colour is read back out of its tag name by the
        # view, and orange is muted in dark mode — so the band a reader put on
        # a verse has to be re-applied under the other theme's name.
        annos = annotations.get_annotations(
            self._module, self._book, self._chapter) or {}
        for verse, anno in annos.items():
            try:
                self._apply_anno_tags(int(verse), anno)
            except (TypeError, ValueError):
                continue

        # `_on_theme_changed` dropped the indicator tag; re-applying mints it
        # against the new theme.
        if self._selected_verse is not None:
            self._set_current_verse_indicator(self._selected_verse)
        self._view.queue_draw()

    def _apply_reading_page_edge(self):
        """Hairline card border in light mode only — in dark the pale border
        reads as a boxy outline on the already-recessed surface."""
        dark = Adw.StyleManager.get_default().get_dark()
        if dark:
            self._lex_paned.add_css_class('reading-page-flush')
        else:
            self._lex_paned.remove_css_class('reading-page-flush')

    def refresh_modules(self):
        # Invalidate the language cache — a module that was just installed
        # might not have been probed before; one that was uninstalled
        # shouldn't keep its entry around.
        self._picker.invalidate_lang_cache()
        new_names = content.readable_module_names()
        self._names = new_names
        if self._module not in self._names and self._names:
            # Module was uninstalled — fall back to the first available
            self._apply_module_change(self._names[0])
        else:
            # Same module is still around; just sync the label in case it
            # somehow drifted, and rebuild the picker contents on next open.
            self._picker.set_current_label(self._module)

    def _apply_module_change(self, new_module):
        """Carry out a module switch: rewire metadata, hide/show
        verse-navigation chrome, clear stale per-module state, re-render."""
        # Before changing modules, capture the OUTGOING module's
        # position into the shared module_positions store so the next
        # display of that module — even in the other pane — restores
        # to here.
        self._save_position_to_module_state()
        self._deferred_initial_load = False
        # The Line marks the Bible the reader came from as the one being read.
        self._came_from = self._module
        self._module = new_module
        self._picker.set_current_label(new_module)
        self._compute_module_flags()
        if self._is_family:
            # Before the verse the reader is on is cleared below.
            self._family_tree.read.start_here()
        # A pane showing a page with no verses (the Family Tree, a general
        # book) keeps the header's place, not its own: a Bible chosen next
        # opened at the pane's stale Genesis 1 while the header said Isaiah 1
        # (2026-09-26). It opens where the header is. A locked pane is
        # unlocked below, and catches up there the same way.
        follows = (self._is_verse_navigable() or self._is_catena
                   or self._is_imagery or self._is_interlinear)
        if (follows and not self._sync_btn.get_active()
                and self._window_book
                and (self._book, self._chapter)
                != (self._window_book, self._window_chapter)):
            self._book = self._window_book
            self._chapter = self._window_chapter
            self._target_verse = self._window_target_verse
        # Restore the new module's last-known position from the shared
        # module_positions store. Verse-keyed modules use _restore_top_verse
        # (consumed by _display); genbooks delegate to GenbookReader.
        self._genbook.set_module(new_module, self._is_genbook)
        if not self._is_genbook:
            v = module_positions.get_verse_position(
                new_module, self._book, self._chapter)
            if v:
                self._restore_top_verse = v
        is_devot = self._is_devotional
        if is_devot:
            self._date_nav_revealer.set_visible(True)
        self._date_nav_revealer.set_reveal_child(is_devot)
        if not is_devot and not self._date_nav_revealer.get_child_revealed():
            self._date_nav_revealer.set_visible(False)
        self._sync_view_top_margin()
        self._sync_chrome()
        self._search.button.set_active(False)
        if is_devot:
            self._devotional_date = _date.today()
            self._sync_btn.set_active(True)  # lock navigation silently
        elif self._sync_btn.get_active():
            # Switching FROM a devotional (or otherwise-locked) module TO a
            # Bible: auto-unlock so the pane follows window navigation again.
            # _on_sync_toggled's catch-up logic loads the window's current
            # book/chapter into this pane.
            self._sync_btn.set_active(False)
        # Clear stale per-module state — morph buffer, selected verse, and
        # the lexicon panel are all keyed to the previous module's content.
        self._current_morph = None
        self._current_phrase = (None, None)
        self._selected_verse = None
        if self._lex_panel_obj is not None:
            self._lex_panel_obj.clear_state()
        # Search results were keyed to the previous module — drop them
        # so F3 doesn't try to step through stale references.
        self._search.clear_state()
        # Same for the keyboard cursor: its verse and word offsets belong to
        # the outgoing module's buffer.
        self._cursor.clear()
        self._current_unit = None
        # Dismiss any dict peek since it's tied to a word in the previous
        # module's text. Reused popover — hide it, don't unparent.
        self._peek.dismiss()
        # A fresh module starts with its chrome shown (the new content may not
        # even drive the reading scroll — card views don't).
        self._reveal_chrome()
        self._fetch_and_render()
        self._place_changed()
        if self._on_module_switched:
            self._on_module_switched()

    def select_verse(self, verse_num):
        """Called by other panes broadcasting a verse selection."""
        self._content.on_verse(verse_num)

    def _broadcast_verse_to_text(self, verse_num):
        """Move the text view's selected-verse indicator to a broadcast verse,
        scrolling to it when it's on screen. Modes rendering into the text view
        without matching verse tags (devotionals, generic books) harmlessly
        find none."""
        # The broadcast speaks app-space; this pane's rendered verse
        # numbers are its module's own — translate before touching tags
        # (no-op for app-keyed modules).
        verse_num = sword_bridge.map_target_verse(
            self._module, self._book, self._chapter, verse_num)
        self._selected_verse = verse_num
        self._set_current_verse_indicator(verse_num)
        self._cursor.sync_to(verse_num)
        tag = self._buffer.get_tag_table().lookup(f'vnum_{verse_num}')
        if tag is None:
            return
        if self._verse_on_screen(verse_num):
            # Already in view: mark it where it is. Scrolling to put it
            # near the top moved this pane on every click in the other.
            GLib.timeout_add(150, self._flash_verse_deferred, verse_num)
        else:
            self._scroll_to_verse(verse_num)

    def force_navigate(self, book, chapter, verse):
        """Navigate to a reference regardless of the sync setting."""
        if not self._is_verse_navigable():
            return
        self._book = book
        self._chapter = chapter
        self._target_verse = verse
        self._fetch_and_render()
