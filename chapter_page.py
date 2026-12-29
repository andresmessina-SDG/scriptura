"""A chapter worked out as a page, before anything is drawn.

`bible_page` and `commentary_page` turn a chapter's verses into a list of
`Block`s: what goes above each verse, its number, its markup, and where its
drop cap, footnote markers and poetry lines fall. No widget, no buffer and no
settings: the pane says how the page should look and inserts what comes back.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from gi.repository import GLib

import commentary_text
from i18n import _, book_label
from inks import theme_ink
from page_markup import (
    _DROPCAP_SPAN, _NOTE_ANCHOR_RE, _PARA_END_RE, _PARA_OPEN_RE,
    _RE_LB, _RE_TAG_STRIP, _dropcap_index, _dropcap_split, _fn_label, _html_to_markup,
    _numeral_features, _poetry_tokens, _renders_inline_title,
    _resolve_poetry_markup, _script_fonts, _smallcap_divine_literals,
    _substitute_footnote_markers)

Verses = Sequence[tuple[int, Any]]
#: {verse: [(footnote number, type, body), ...]}
Notes = Mapping[int, Iterable[tuple[str, Any, Any]]]


class Look(NamedTuple):
    """The reader's settings that change what a page's markup says."""
    dark: bool
    smallcaps: bool
    headings: bool
    oldstyle: bool


@dataclass(slots=True)
class Block:
    """One verse, or the section of a commentary that covers several.

    Everything a per-verse mark has ever needed is here, so a new mark is an
    entry in the pane's `_VERSE_DECORATIONS` rather than another branch in
    its insertion loop.
    """
    start_v: int
    end_v: int
    html: str
    is_commentary: bool = False

    # Above the block, outside its verse range.
    seam: str = ''                          # a split psalm's next chapter
    headings: Sequence[str] = ()
    titles: Sequence[str] = ()              # psalm superscriptions, acrostics
    opens_paragraph: bool = False
    inline_title: bool = False              # the markup carries a heading

    label: str = ''                         # the verse number, or "Verses 1–5"
    markup: str = ''
    plain: str = ''                         # if Pango will not take the markup
    note: commentary_text.Page | None = None

    cap_index: int | None = None
    fn_markers: list[tuple[int, str, str]] = field(default_factory=list)
    vnotes: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    poetry_lines: dict[int, int] = field(default_factory=dict)

    # What else is known about the verse. Set by the pane, which asks the
    # stores and the reference tables.
    anno: dict[str, Any] = field(default_factory=dict)
    has_artifact: bool = False
    has_lineage: bool = False
    has_creed: bool = False
    harmony_sids: Sequence[Any] = ()

    # Set as the block is inserted. `start_mark` spans the whole block
    # (heading excluded, deliberately); `text_mark` starts at the verse text,
    # after the number. Both are left gravity, so text inserted by an earlier
    # decoration does not drag them.
    start_mark: Any = None
    text_mark: Any = None


def is_empty(verses: Verses) -> bool:
    """Whether the module has no words for this chapter: SBLGNT in Psalms
    returns every verse, all of them empty.

    KJVA marks material printed elsewhere with a bare '…' — every verse of
    Additions to Esther 1-9 is one, because those additions are set inside
    Esther. Stripping it here is what keeps the reader from meeting a chapter
    heading over a single ellipsis. Individual '…' verses inside a real
    chapter (Additions to Esther 10) are untouched; only a chapter that is
    nothing else counts as empty."""
    return not any(
        re.sub(r'<[^>]+>', '', str(h)).strip(' \t\r\n…') for _v, h in verses)


def chapter_heading(book: str, chapter: int, look: Look) -> str:
    """The muted "Mark 14" that sits above verse 1 and scrolls with it."""
    # Single trailing newline (not two): line_spacing 1.6 already gives
    # ample separation, and a blank line here left an oversized top gap.
    return (f'<span size="x-large" weight="bold" '
            f'foreground="{theme_ink(look.dark)["_ink_heading"]}" '
            f'letter_spacing="600"'
            f' font_features="{_numeral_features(look.oldstyle)}">'
            f'{GLib.markup_escape_text(f"{book_label(book)} {chapter}")}'
            '</span>\n')


def _vnotes(notes: Notes, verse: int) -> dict[str, tuple[Any, Any]]:
    return {n: (kind, body) for n, kind, body in notes.get(verse) or ()}


def bible_page(verses: Verses, look: Look, notes: Notes,
               headings: Mapping[int, Sequence[str]],
               titles: Mapping[int, Sequence[str]],
               numerals: Mapping[int, int],
               seams: Mapping[int, str]) -> list[Block]:
    """`numerals` gives the number to print where it is not the verse's key;
    `seams` the heading where a split psalm goes on into its next chapter."""
    blocks: list[Block] = []
    # Footnote marker letters run a, b, c… through the whole chapter
    # (print-Bible style), not restarting per verse.
    letter = 0
    # Poetry-line carry across the verse loop: OSIS lines cross verse
    # boundaries (a verse can leave its last line open; the next
    # verse's text continues it). See _resolve_poetry_markup.
    poetry = {'open': None, 'at_ls': True}
    prev_html = ''   # the verse before, to see a paragraph close on it

    for verse, source in verses:
        html = str(source)
        b = Block(verse, verse, html,
                  seam=seams.get(verse, ''),
                  headings=headings.get(verse, ()),
                  titles=titles.get(verse, ()),
                  inline_title=_renders_inline_title(html),
                  label=f' {numerals.get(verse, verse)} ',
                  vnotes=_vnotes(notes, verse))
        b.opens_paragraph = bool(blocks) and bool(
            _PARA_OPEN_RE.match(html) or _PARA_END_RE.search(prev_html))
        prev_html = html

        tokens = _poetry_tokens(html)
        if b.vnotes:
            tokens = _NOTE_ANCHOR_RE.sub(
                lambda m: f'[[FN_{m.group(1)}]]', tokens)
        markup = _html_to_markup(tokens, look.dark,
                                 divine_smallcaps=look.smallcaps,
                                 show_headings=look.headings)
        if look.smallcaps:
            markup = _smallcap_divine_literals(markup)
        markup, b.poetry_lines = _resolve_poetry_markup(markup, poetry)
        cap_at = None
        if verse == 1:
            split = _dropcap_split(markup)
            if split:
                before, cap, after = split
                markup = f'{before}{_DROPCAP_SPAN}{cap}</span>{after}'
                cap_at = len(before)   # markup offset for now
        if b.vnotes:
            markup, b.fn_markers, letter = _substitute_footnote_markers(
                markup, b.vnotes, look.dark, letter)
        if cap_at is not None:
            b.cap_index = _dropcap_index(markup, cap_at)
        b.markup = markup + ('' if markup.endswith('\n') else ' ')
        b.plain = _RE_TAG_STRIP.sub('', _RE_LB.sub(' ', html)).strip() + ' '
        blocks.append(b)
    return blocks


def group_commentary_verses(verses: Verses) -> list[tuple[int, int, str]]:
    """(start_v, end_v, html) tuples coalescing consecutive
    verses that share identical commentary text. Section-based
    modules (MHC, MHCC) return the same multi-KB block for every
    verse in a section; deduping turns 36 repeats into 2–4 sections
    with range headers like 'Verses 1-10'."""
    groups: list[tuple[int, int, str]] = []
    for v, html in verses:
        s = str(html)
        if groups and s == groups[-1][2]:
            groups[-1] = (groups[-1][0], v, s)
        else:
            groups.append((v, v, s))
    return groups


def commentary_page(verses: Verses, look: Look, notes: Notes, lang: str,
                    place: tuple[str, int] | None = None) -> list[Block]:
    blocks: list[Block] = []
    inks = theme_ink(look.dark)
    letter = 0

    for start_v, end_v, html in group_commentary_verses(verses):
        if not re.search(r'[^\W\d_]', _RE_TAG_STRIP.sub('', html)):
            continue             # nothing said: TSK leaves the bare number
        vnotes = _vnotes(notes, start_v)

        def marker(n: str, vnotes: dict[str, Any] = vnotes) -> str:
            nonlocal letter
            if n not in vnotes:
                return ''
            letter += 1
            return str(_fn_label(letter - 1))

        note = commentary_text.typeset(html, lang, look.headings, place)
        # Clarke and MHCC print their own "Verses 1-10"; its numbers
        # win over ours, so the heading is said once and translated.
        first, last = note.verses or (start_v, end_v)
        page = commentary_text.paint(note.runs, inks, _script_fonts, marker)
        blocks.append(Block(
            start_v, end_v, html, is_commentary=True,
            inline_title=_renders_inline_title(html),
            label=(_('Verse {v}').format(v=first) if first == last
                   else _('Verses {first}–{last}').format(
                       first=first, last=last)),
            markup=page.markup, plain=page.text, note=page, vnotes=vnotes))
    return blocks
