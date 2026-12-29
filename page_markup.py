"""A verse's source markup as Pango markup.

Pure functions over strings: tags to spans, footnote anchors to marker
letters, poetry lines, the drop cap, the divine name in small capitals.
Commentary notes have their own reader, commentary_text.py.
"""

import html as _html_mod
import re

from gi.repository import GLib

import commentary_text
from inks import theme_ink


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
# Synodal) or `type="paragraph"` (SBLGNT, Synodal LIO) or GBF's `<CM>`
# (Young's), so the NEXT verse opens one. A break inside a verse is already a
# blank line (_html_to_markup).
_PARA_OPEN_RE = re.compile(
    r'^\s*(?:<[^>]+>\s*)*?(?:<milestone\b[^>]*\btype="x-p"[^>]*/>|¶)')
_PARA_END_RE = re.compile(
    r'(?:<CM>|<div\b(?=[^>]*\beID=)(?=[^>]*\btype="(?:x-p|paragraph)")[^>]*/>'
    r'|<lb\s*/>\s*<lb\s*/>)'
    r'(?:\s*<[^>]+>)*\s*$')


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


_SKIP_INLINE_TITLE_TYPES = commentary_text.SKIP_TITLE_TYPES


_RE_RED_Q = re.compile(r'<q [^>]*who="Jesus"[^>]*>(.*?)</q>')
_RE_RED_FONT = re.compile(r'<font color="red">(.*?)</font>')
_RE_TRANS_ADDED = re.compile(r'<transChange type="added">(.*?)</transChange>')
_RE_ITALIC_I = re.compile(r'<i>(.*?)</i>')
# GBF, in Young's and the Russian RusVZh. Young's opens one in 1 John 5:7 and
# closes it in 5:8, so the ends of a verse count too. Spaces inside the tags
# move out, to join any beside them.
_RE_GBF_ITALIC = re.compile(
    r'(?:<FI>|^)(\s*)((?:(?!<FI>).)*?)(\s*)(?:<Fi>|$)', re.DOTALL)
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
#: The ESV's line break; two are its paragraph: "in Asia:<lb/><lb/>Grace to you".
_RE_LB = re.compile(r'<lb\b[^>]*>')
_RE_P_END = re.compile(r'</p\s*>', re.IGNORECASE)
_RE_LI_END = re.compile(r'</li\s*>', re.IGNORECASE)
_RE_BOLD_B = re.compile(r'<b>(.*?)</b>', re.DOTALL | re.IGNORECASE)
_RE_CCEL_FN = re.compile(r'(?<=\D)\d+(?: \d+){2,}\s+(?=<scripRef)')
_RE_SURROGATES = re.compile('[\ud800-\udfff]+')
_RE_TAG_STRIP = re.compile(r'<[^>]+>')
_RE_HORIZ_WS = re.compile(r'[^\S\n]{2,}')
_RE_MULTI_NL = re.compile(r'(?:[ \t]*\n){3,}')
_RE_MARKUP_SPLIT = re.compile(r'(<[^>]+>)')


def _real_letters(m):
    """The letters a run of raw bytes stands for: Smith's and the Treasury
    print their apostrophes and spaces in Windows-1252, and "Aaron's" lost
    its mark. Nothing for a byte no letter answers to."""
    raw = bytes(ord(c) & 0xff for c in m.group())
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('cp1252', 'ignore')


def _script_fonts(markup):
    """Force Greek and Hebrew into faces that cover their diacritics."""
    if markup.isascii():
        return markup
    markup = _GREEK_RUN.sub(
        lambda m: f'<span font_family="{_GREEK_FONT}">{m.group(0)}</span>',
        markup)
    return _HEBREW_RUN.sub(
        lambda m: f'<span font_family="{_HEBREW_FONT}">{m.group(0)}</span>',
        markup)


def scale_scripts(markup, scale):
    """Set the Greek and Hebrew in `markup` at `scale` of the text's size."""
    for family in (_GREEK_FONT, _HEBREW_FONT):
        markup = markup.replace(
            f'<span font_family="{family}">',
            f'<span font_family="{family}" size="{scale:.0%}">')
    return markup


def _html_to_markup(html, dark, strip=True, divine_smallcaps=False,
                    show_headings=True):
    # Ensure we are working with a string
    html = str(html)
    # Lone surrogates are the bytes of a module that is not UTF-8
    is_ascii = html.isascii()
    if not is_ascii:
        try:
            html.encode('utf-8')
        except UnicodeEncodeError:
            html = _RE_SURROGATES.sub(_real_letters, html)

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
        if '<FI>' in html or '<Fi>' in html:
            html = _RE_GBF_ITALIC.sub(r'\1[[I_S]]\2[[I_E]]\3', html)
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
                if kind in ('psalm', 'acrostic'):    # Scripture, no heading
                    return f'[[ST_S]]{m.group(2)}[[ST_E]]'
                if not show_headings or kind in _SKIP_INLINE_TITLE_TYPES:
                    return ''
                return f'[[B_S]]{m.group(2)}[[B_E]]'

            html = _RE_TITLE_INLINE.sub(_title_sub, html)
        if '<h' in html:
            html = _RE_H16.sub(r'[[B_S]]\1[[B_E]]', html)
        if '<div' in html:
            html = _RE_DIV_SELF.sub('\n\n', html)
        html = _RE_BR.sub('\n', html)
        if '<lb' in html:
            html = _RE_LB.sub('\n', html)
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
        if '[[ST_S]]' in html:
            html = html.replace(
                '[[ST_S]]', '\n\n<span style="italic" size="92%">'
            ).replace('[[ST_E]]', '</span>\n')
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

    if not is_ascii:
        html = _script_fonts(html)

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


_OPENS = r'(?:(?<=^)|(?<=[\s(\[{—–“‘-]))'
_ELIDED_RE = re.compile(rf"{_OPENS}'(?=\d|(?:tis|twas|twere|twill|twould|em)\b)",
                        re.IGNORECASE | re.MULTILINE)
_OPEN_DOUBLE_RE = re.compile(rf'{_OPENS}"(?=\S)', re.MULTILINE)
_OPEN_SINGLE_RE = re.compile(rf"{_OPENS}'(?=\S)", re.MULTILINE)
_CLOSE_DOUBLE_RE = re.compile(r'(?<=\S)"')
_CLOSE_SINGLE_RE = re.compile(r"(?<=\S)'")


def curl_quotes(text: str) -> str:
    """Straight quote marks as printed ones, for text on its way to the
    screen. A mark with a space on both sides could be either, so it stays."""
    if '"' not in text and "'" not in text:
        return text
    text = _ELIDED_RE.sub('’', text)
    # Twice round: in "'Come the outer mark opens first, then the inner.
    for _pass in range(2):
        text = _OPEN_DOUBLE_RE.sub('“', text)
        text = _OPEN_SINGLE_RE.sub('‘', text)
    text = _CLOSE_DOUBLE_RE.sub('”', text)
    return _CLOSE_SINGLE_RE.sub('’', text)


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


def _numeral_features(oldstyle):
    """The OpenType feature verse and chapter numerals are set with.

    Both states are explicit — some faces (Georgia) default to old-style
    figures, so OFF must request lining (lnum) rather than request nothing, or
    the toggle is invisible there. Faces lacking a feature ignore it.
    """
    return 'onum=1' if oldstyle else 'lnum=1'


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
