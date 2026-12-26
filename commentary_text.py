"""A commentary note's markup, set as paragraphs.

Commentary modules hold long prose in OSIS or ThML: paragraphs, headings,
emphasis, tables, links. `typeset` reads one note into lines first and tidies
each line whole, so spacing that depends on both sides of a tag comes out
right: the space a module leaves between `<hi>Lord</hi>` and its full stop,
the one it leaves before a paragraph's first word, the blank lines that three
closing tags in a row would make.

Nothing here needs a display. The pane turns the result into its buffer.
"""

import functools
import html as _html
import re
from typing import Callable, NamedTuple

import crossref_sources
import sword_bridge

# Inline <title> kinds that are not section headings, mirroring the rule
# sword_bridge applies to the attribute-sourced ones: parallel-passage
# cross references and canonical Psalm superscriptions would both read as
# headings if rendered as one.
SKIP_TITLE_TYPES = frozenset({'parallel', 'psalm', 'acrostic', 'sub'})


class Run(NamedTuple):
    """Text in one style; `ref` is the passage a link opens, `note` the
    footnote whose marker stands here (its `text` is empty)."""
    text: str
    styles: tuple[str, ...] = ()
    ref: str = ''
    note: str = ''


class Note(NamedTuple):
    #: The verses the module's own "Verses 1-10" heading names, if it has one.
    verses: tuple[int, int] | None
    runs: list[Run]


_TAG = re.compile(r'(<[^>]+>)')
_TAG_NAME = re.compile(r'<(/?)\s*([\w:]+)')
_ATTR = re.compile(r'([\w:]+)="([^"]*)"')
_OWN_HEADER = re.compile(
    r'^\s*<hi\s[^>]*type="bold"[^>]*>\s*Verses?\s+(\d+)(?:[-–](\d+))?\s*</hi>')

_HEADINGS = frozenset({'title', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'})
_PARAGRAPH = frozenset({'div', 'p', 'lg', 'table', 'chapter', 'ul', 'ol'})
_LINE = frozenset({'br', 'lb', 'l', 'row', 'tr', 'li'})
_ANY_BREAK = re.compile(
    rf'<(?:{"|".join(sorted(_PARAGRAPH | _LINE | _HEADINGS))})\b', re.I)
_STYLED = frozenset({'hi', 'i', 'em', 'b', 'strong', 'catchword',
                     'transchange', 'q', 'font', 'reference'})
_HI = {'italic': 'i', 'bold': 'b', 'super': 'sup', 'small-caps': 'sc'}

_SPACES = re.compile(r'\s{2,}|[^\S\xa0 ]')
# A space on the wrong side of a mark. An ellipsis set as ". . ." keeps its
# spaces. French sets one before ; : ? ! on purpose, so there only the comma
# and full stop are closed up.
# (The patterns open on a character that must match, for speed: a chapter of
# Matthew Henry is 200,000 characters and this runs on the main thread.)
_STRAY = (r' (?:(?<=[(\[] )|(?=[)\]])'
          r'|(?<=[^\s.…] )(?!\.\s*\.)(?=[%s](?:[\s)\]”’"\'—]|$)))')
_STRAY_SPACE = re.compile(_STRAY % ',.;:?!')
_STRAY_SPACE_FR = re.compile(_STRAY % ',.')
# "put Him to death.2. But they said", "the remission of sins.And there".
_RUN_ON = re.compile(
    r'[.?!:;,](?:(?<=[a-z].)(?=\d+\. ?[A-Z])|(?<=[a-z]{2}[.?!])(?=[A-Z][a-z]))')
# Bytes that are not text: SWORD's stand-ins for bad UTF-8, control codes.
_JUNK = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]')
# Letters a module never converted from a DOS code page: the Dutch
# Kanttekeningen write Israël with one. Luther's two come from Windows, a
# quote mark and a dash; there they never follow a letter, where DOS has ô, ù.
_OLD_BYTE = re.compile('[\x80-\x9f]')
# A line of text wrapped at a fixed width, as typed: about 70 characters.
_WRAP_MIN, _WRAP_MAX = 66, 80


class _Line:
    """Runs up to the next break, tidied as one string."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._len = 0
        self._has_nonws = False
        self.text = ''
        self.marks: list[tuple[int, int, Run]] = []

    def add(self, run: Run) -> None:
        start = self._len
        t = run.text
        self._parts.append(t)
        self._len += len(t)
        if not self._has_nonws and t and not t.isspace():
            self._has_nonws = True
        self.marks.append((start, self._len, run))

    def _edit(self, edits: list[tuple[int, int]], repl: str) -> None:
        """Put `repl` over each span, carrying the runs' edges along."""
        if not edits:
            return
        text, done = self.text, 0
        pieces: list[str] = []
        for a, b in edits:
            pieces += (text[done:a], repl)
            done = b
        pieces.append(text[done:])
        self.text = ''.join(pieces)

        # Edges only ever rise through the line, so one walk serves them all.
        n, shift = 0, 0

        def moved(at: int) -> int:
            nonlocal n, shift
            while n < len(edits) and edits[n][1] <= at:
                shift += len(repl) - (edits[n][1] - edits[n][0])
                n += 1
            if n < len(edits) and edits[n][0] < at:
                return edits[n][0] + shift + len(repl)
            return at + shift

        self.marks = [(moved(a), moved(b), run) for a, b, run in self.marks]

    def tidy(self, stray: re.Pattern[str]) -> list[Run]:
        if not self._parts:
            return []
        self.text = ''.join(self._parts) if len(self._parts) > 1 else self._parts[0]
        # isprintable is false for every space but the plain one.
        if '  ' in self.text or not self.text.isprintable():
            self._edit([m.span() for m in _SPACES.finditer(self.text)], ' ')
        if ' ' in self.text:
            edits = [m.span() for m in stray.finditer(self.text)]
            if edits:
                self._edit(edits, '')
        run_on = [(m.end(), m.end()) for m in _RUN_ON.finditer(self.text)]
        if run_on:
            self._edit(run_on, ' ')
        lo = len(self.text) - len(self.text.lstrip())
        hi = len(self.text.rstrip())
        out: list[Run] = []
        for a, b, run in self.marks:
            piece = self.text[max(a, lo):min(b, hi)]
            if piece or run.note:
                out.append(run._replace(text=piece))
        return _trim_links(out)


def _trim_links(runs: list[Run]) -> list[Run]:
    """A link's underline covers the reference, not the space beside it. One
    link can be several runs (part of it italic); its inner spaces stay."""
    out: list[Run] = []
    for i, run in enumerate(runs):
        if not run.ref:
            out.append(run)
            continue
        core = run.text
        if i == 0 or runs[i - 1].ref != run.ref:
            core = core.lstrip()
        lead = run.text[:len(run.text) - len(core)]
        if i + 1 == len(runs) or runs[i + 1].ref != run.ref:
            core = core.rstrip()
        tail = run.text[len(lead) + len(core):]
        out += [Run(text, run.styles, ref) for text, ref in
                ((lead, ''), (core, run.ref), (tail, '')) if text]
    return out


def _style_of(name: str, attrs: dict[str, str]) -> str:
    kind = attrs.get('type', '')
    if name == 'hi':
        return _HI.get(kind, '')
    if name in ('i', 'em', 'catchword'):
        return 'i'
    if name in ('b', 'strong'):
        return 'b'
    if name == 'transchange':
        return 'i' if kind == 'added' else ''
    if name == 'q':
        return 'red' if attrs.get('who') == 'Jesus' else ''
    if name == 'font':
        return 'red' if attrs.get('color') == 'red' else ''
    if name == 'reference' and kind == 'annotateRef':
        return 'b'
    return ''


def _old_byte(m: re.Match[str]) -> str:
    before = m.string[max(m.start() - 1, 0):m.start()]
    windows = m.group() in '\x93\x97' and not before.isalpha()
    return m.group().encode('latin-1').decode('cp1252' if windows else 'cp437')


def _plain_breaks(source: str) -> str:
    """Plain text has no breaks but its newlines. One is a break unless the
    line was wrapped there: it is full, the next word would not have fitted,
    and the next line is not indented."""
    lines = source.split('\n')
    out = [lines[0]]
    for line, after in zip(lines, lines[1:]):
        width = len(_TAG.sub('', line).strip())
        after_text = _TAG.sub('', after)
        word = after_text.split(maxsplit=1)[:1]
        wrapped = (word and not after_text.startswith('  ')
                   and width <= _WRAP_MAX
                   and width + 1 + len(word[0]) > _WRAP_MIN)
        out += (' ' if wrapped else '<br/>', after)
    return ''.join(out)


_SUPER = re.compile(r'<hi\s[^>]*type="super"[^>]*>\s*(\d{1,3})\s*</hi>')
#: What follows a 1, 2 or 3 that belongs to a book's name: "1 Tim. ii. 5".
_NUMBERED_BOOK = (r'(?!Sam|Ki|Chr|Cor|Thes|Tim|Pet|Jo?h?n|Esd|Mac|[A-Z]\w?\.)')


@functools.lru_cache(maxsize=256)
def _raise_pattern(n: int) -> re.Pattern[str]:
    book = _NUMBERED_BOOK if n < 4 else ''
    return re.compile(rf'(?<=[ >]){n}(?= {book}[A-Z])')


def _raise_numbers(source: str) -> str:
    """Raise the verse numbers a module left plain among raised ones. Matthew
    Henry prints the passage before his notes, "<hi>5</hi> Jesus answered ...
    6 That which is born", and about one number in twenty has no tag."""
    raised = [(m.end(), int(m.group(1)), m.start())
              for m in _SUPER.finditer(source)]
    if not raised:
        return source
    # The passage runs on past its last raised number to the paragraph's end.
    last, n, _at = raised[-1]
    close = _ANY_BREAK.search(source, last)
    raised.append((0, n + 200, close.start() if close else last))
    at: list[tuple[int, int]] = []
    for (start, n, _at), (_end, after, stop) in zip(raised, raised[1:]):
        for n in range(n + 1, after):
            m = _raise_pattern(n).search(source, start, stop)
            if m is None:
                break
            at.append(m.span())
            start = m.end()
    for start, end in reversed(at):
        source = (f'{source[:start]}<hi type="super">{source[start:end]}</hi>'
                  f'{source[end:]}')
    return source


def typeset(source: str, lang: str = '', headings: bool = True,
            place: tuple[str, int] | None = None) -> Note:
    """Read one note, on a verse of `place` (book, chapter). Lines are joined
    by a newline and paragraphs by a blank line; the first run starts the text
    and the last one ends it."""
    source = str(source)
    if not source.isprintable():
        source = _OLD_BYTE.sub(_old_byte, _JUNK.sub('', source))
    verses = None
    own = _OWN_HEADER.match(source)
    if own:
        first = int(own.group(1))
        verses = (first, int(own.group(2) or first))
        source = source[own.end():]
    if not _ANY_BREAK.search(source):
        source = _plain_breaks(source)
    # After the breaks: the codes count in the width a line was wrapped at.
    source = sword_bridge.codes_to_tags(source)
    source = _raise_numbers(source)
    if place:
        source = crossref_sources.mend_links(source, place)

    stray = _STRAY_SPACE_FR if lang.startswith('fr') else _STRAY_SPACE
    runs: list[Run] = []
    line = _Line()
    # Open inline elements: (tag name, style, passage).
    open_: list[tuple[str, str, str]] = []
    gap = 0            # newlines owed before the next line
    title = ''         # the heading element being read
    after_title = False
    in_refs = False    # inside <scripRef>, which may print several

    def end_line(newlines: int) -> None:
        nonlocal line, gap, after_title
        done = line.tidy(stray)
        line = _Line()
        if done and not any(run.text for run in done) and runs:
            # A paragraph holding only a footnote's anchor: the marker goes
            # on the end of the one before it.
            runs.extend(done)
            gap = max(gap, newlines)
        elif done:
            if runs:
                runs.append(Run('\n' if after_title else '\n' * gap))
            runs.extend(done)
            after_title = bool(title)
            gap = newlines
        else:
            gap = max(gap, newlines)

    for part in _TAG.split(source):
        if not part:
            continue
        m = _TAG_NAME.match(part) if part[0] == '<' else None
        if m is None:
            if part[0] == '<' and part[-1] == '>':
                continue       # a comment or a declaration
            if title != 'skip':
                styles = tuple(dict.fromkeys(s for _n, s, _r in open_ if s))
                if title:
                    styles += ('title',)
                ref = next((r for _n, _s, r in reversed(open_) if r), '')
                text = _html.unescape(part)
                at = 0
                if in_refs:
                    for start, end, osis in crossref_sources.find_refs(
                            text, place):
                        line.add(Run(text[at:start], styles))
                        line.add(Run(text[start:end], styles, osis))
                        at = end
                line.add(Run(text[at:], styles, ref))
            continue
        closing, name = bool(m.group(1)), m.group(2).lower()
        attrs = dict(_ATTR.findall(part))
        if name in _HEADINGS:
            if closing:
                end_line(2)
                title = ''
            else:
                end_line(2)
                skip = (not headings
                        or attrs.get('type', '').lower() in SKIP_TITLE_TYPES)
                title = 'skip' if skip else name
        elif name in _PARAGRAPH:
            end_line(2)
        elif name in _LINE:
            # Two <br/> with nothing between them part paragraphs; a row that
            # closes and the next that opens are one break.
            blank = not line._has_nonws
            end_line(2 if blank and gap == 1 and name in ('br', 'lb') else 1)
        elif name in ('cell', 'td', 'th'):
            line.add(Run(' '))
        elif name == 'note' and not closing and 'swordFootnote' in attrs:
            line.add(Run('', note=attrs['swordFootnote']))
        elif name == 'scripref':
            in_refs = not closing and not part.endswith('/>')
        elif name in _STYLED and not part.endswith('/>'):
            if closing:
                for i in range(len(open_) - 1, -1, -1):
                    if open_[i][0] == name:
                        del open_[i]
                        break
            else:
                ref = (crossref_sources.link_target(attrs.get('osisRef', ''))
                       if name == 'reference' else '')
                open_.append((name, '' if ref else _style_of(name, attrs), ref))
    end_line(0)
    return Note(verses, runs)


class Page(NamedTuple):
    """A note ready for the buffer. Offsets count characters of `text`."""
    markup: str
    text: str
    refs: list[tuple[int, int, str]]          # start, end, passage
    notes: list[tuple[int, str, str]]         # start, footnote number, label


def _spans(inks: dict[str, str]) -> dict[str, tuple[str, str]]:
    muted = inks['_ink_muted']
    return {
        'i': ('<i>', '</i>'),
        'b': ('<b>', '</b>'),
        'sc': ('<span variant="small-caps">', '</span>'),
        'red': (f'<span foreground="{inks["_ink_redletter"]}">', '</span>'),
        'sup': (f'<span size="smaller" rise="4000" foreground="{muted}">',
                '</span>'),
        'title': ('<span size="90%" weight="bold" letter_spacing="800" '
                  f'foreground="{muted}">', '</span>'),
    }


def paint(runs: list[Run], inks: dict[str, str],
          fonts: Callable[[str], str],
          label: Callable[[str], str]) -> Page:
    """Pango markup for `runs`. `fonts` gives escaped text its Greek and
    Hebrew faces; `label` names a footnote's marker, '' for one with no body."""
    spans = _spans(inks)
    link = inks['_ink_link']
    markup: list[str] = []
    text: list[str] = []
    refs: list[tuple[int, int, str]] = []
    notes: list[tuple[int, str, str]] = []
    at = 0
    for run in runs:
        if run.note:
            shown = label(run.note)
            if not shown:
                continue
            notes.append((at, run.note, shown))
            markup.append(f'<span size="small" rise="3000" '
                          f'foreground="{link}">{shown}</span>')
        else:
            shown = run.text
            piece = fonts(_html.escape(shown, quote=False))
            for style in reversed(run.styles):
                before, after = spans[style]
                piece = f'{before}{piece}{after}'
            if run.ref:
                refs.append((at, at + len(shown), run.ref))
                piece = (f'<span foreground="{link}" underline="single">'
                         f'{piece}</span>')
            markup.append(piece)
        text.append(shown)
        at += len(shown)
    return Page(''.join(markup), ''.join(text), refs, notes)
