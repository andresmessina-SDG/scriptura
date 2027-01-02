"""What a general book's source marks, made ready for the page: where its
lines end, what its sections are called, and the places its references name.

Everything here was checked against the 54 general books CrossWire and the
Classics shelf offer. No GTK, so search and the page agree on it.
"""
import functools
import html as html_mod
import re

import crossref_sources
import genbooks
import module_labels
import sword_bridge

_TAG = re.compile(r'<[^>]+>')

# ── Lines ────────────────────────────────────────────────────────────────────

_LINE_END = re.compile(
    r'(?:<br\s*/?>\s*)?</(?:item|row|l)>(?:\s*<br\s*/?>)?', re.IGNORECASE)
_CELL_END = re.compile(r'</cell>', re.IGNORECASE)
_BLOCK_START = re.compile(r'<(?:list|table|lg)\b[^>]*(?<!/)>', re.IGNORECASE)
#: What already leaves the page at the start of a line.
_AT_LINE_START = re.compile(
    r'(?:^|</(?:p|title|h[1-6]|list|table|lg)>|<(?:p|div|item|list|lg)\b[^>]*>'
    r'|<br\s*/?>)\s*$', re.IGNORECASE)
_RAGGED = re.compile(r'(<br\s*/?>)((?:\s|</?(?!br\b)[^>]+>)+)', re.IGNORECASE)
_LIST_END = re.compile(r'</(?:list|table|lg)>(?!\s*</(?:item|p|list)>)',
                       re.IGNORECASE)


def set_lines(html: str) -> str:
    """List items, table rows and lines of verse each on a line of their own.
    The page converter knows only paragraphs and line breaks."""
    if '</item>' not in html and '</row>' not in html and '</l>' not in html:
        return html
    html = _CELL_END.sub(' ', html)
    html = _LINE_END.sub('<br/>', html)
    html = _BLOCK_START.sub(
        lambda m: m.group(0) if _AT_LINE_START.search(
            m.string[max(0, m.start() - 80):m.start()])
        else '<br/>' + m.group(0), html)
    html = _LIST_END.sub(lambda m: m.group(0) + '<br/>', html)
    # The source's own indenting would leave the left edge uneven.
    return _RAGGED.sub(
        lambda m: m.group(1) + ''.join(_TAG.findall(m.group(2))), html)


# ── References ───────────────────────────────────────────────────────────────

#: A reference as the books write it: OSIS, a slip for it in one book, and
#: the older ThML.
REFERENCE = re.compile(
    r'<(?P<tag>reference|ref|scripRef)\b(?P<attrs>[^>]*)(?<!/)>'
    r'(?P<shown>.*?)</(?P=tag)>', re.DOTALL)
_TARGET = re.compile(r'\b(?:osisRef|passage)="([^"]*)"')
_WORK = re.compile(r'([\w.]+):(.*)', re.DOTALL)
_ROMAN_BOOK = re.compile(r'(I{1,3})(?=\s+[A-Z])')
_ROMAN_CHAPTER = re.compile(r'(?<=\. )([ivxlc]+)\. (?=\d)')
#: Two short names one edition of The Pilgrim's Progress uses.
_SHORT = ((re.compile(r'^Dt (?=\d)'), 'Deut '), (re.compile(r'^SS (?=\d)'), 'Song '))

#: Books that number the Psalms as the Latin Bible does and do not say so.
#: The Summa does say so ("Bible.vul:").
_LATIN = frozenset({'Imitation', 'Passion'})
#: The Imitation prints Ps. 34:17 for "From my necessities, O Lord, deliver
#: me", which is 24:17 in the Latin.
_MISPRINTS = {('Imitation', 'Ps.34.17'): 'Ps.24.17'}


@functools.lru_cache(maxsize=4096)
def _bible_place(value: str, latin: bool) -> str:
    """One reference as `Book.chapter.verse` in the app's numbering, or ''
    where it names no verse of the 66 books."""
    osis = crossref_sources.link_target(value.split('-', 1)[0])
    ref = sword_bridge.parse_osis_ref(osis)
    if ref is None or ' ' in value and not crossref_sources._exists(ref):
        value = _ROMAN_BOOK.sub(lambda m: str(len(m.group(1))), value)
        value = _ROMAN_CHAPTER.sub(lambda m: f'{crossref_sources._roman(m.group(1))}:', value)
        for short, name in _SHORT:
            value = short.sub(name, value)
        found = crossref_sources.find_refs(value)
        ref = sword_bridge.parse_osis_ref(found[0][2] if found else '')
    if ref is None:
        return ''
    if latin:
        mapped = sword_bridge._map_ref_reverse('Vulg', *ref)
        if mapped and mapped[0] == ref[0]:
            ref = (mapped[0], mapped[1], max(1, mapped[2]))
    if not crossref_sources._exists(ref):
        return ''
    return f'{crossref_sources._OSIS_OF[ref[0]]}.{ref[1]}.{ref[2]}'


def _plain_key(path: str) -> str:
    return ' '.join(path.replace('_', ' ').lower().split())


def entry_index(entries: list[tuple[str, str, int]]) -> dict[str, str]:
    """{a path as a reference may spell it: the path}."""
    return {_plain_key(path): path for path, _label, _depth in entries}


def reference_target(match: re.Match[str], module: str,
                     entries: dict[str, str]) -> tuple[str, str] | None:
    """('devref', OSIS verse) for a place in the Bible, ('bookref', path) for
    one in this book, or None. Where several verses are named, the first."""
    found = _TARGET.search(match.group('attrs'))
    value = html_mod.unescape(
        found.group(1) if found else _TAG.sub('', match.group('shown'))).strip()
    osis = match.group('tag') != 'scripRef'
    latin = module in _LATIN
    place = value
    work = _WORK.fullmatch(value) if osis else None
    if work:
        place = work.group(2)
        if not work.group(1).startswith('Bible'):
            return _own_entry(place, entries)
        latin = latin or work.group(1) == 'Bible.vul'
    if osis:
        place = (place.split() or [''])[0]
    place = _MISPRINTS.get((module, place), place)
    verse = _bible_place(place, latin)
    if verse:
        return 'devref', verse
    return _own_entry(value, entries) if osis and not work else None


def _own_entry(name: str, entries: dict[str, str]) -> tuple[str, str] | None:
    """A section of the book itself, named by its path, with or without the
    book's own first step, and with dots or slashes between the steps."""
    name = name.rstrip('/')
    root = next(iter(entries), '').split('/')[1:2]
    for spelled in (name, name.replace('.', '/')):
        for lead in ('/', *(f'/{r}/' for r in root)):
            path = entries.get(_plain_key(lead + spelled))
            if path:
                return 'bookref', path
    return None


# ── Section titles ───────────────────────────────────────────────────────────

_NUMBER = r'(?:[IVXLCDM]+|\d+)'
#: A name that only counts: "Chapter I", "Poglavje 3", "XIV".
_COUNTS = re.compile(rf'(?:([^\W\d_]+)\s+)?{_NUMBER}\.?')
#: The Summa's: "FP", "FPI", "FP_Q1", "FP_Q1_A1".
_CODE = re.compile(r'[A-Z]{1,4}\d?(?:_Q\d+)?(?:_A\d+)?')
_ORDINAL = (r'(?:one|two|three|four|first|second|third|fourth|fifth|\w+th|'
            r'\w+[- ](?:first|second|third))')
#: The same said in words: "BOOK ONE", "The Twenty-first Chapter".
_COUNTS_IN_WORDS = re.compile(
    rf'(?:the\s+)?(?:{_ORDINAL}\s+(?:book|chapter|part)'
    rf'|(?:book|chapter|part)\s+(?:the\s+)?{_ORDINAL})\.?', re.IGNORECASE)
_LEADING_NODE = re.compile(
    r'\s*(?:<(?:milestone|div|lb|br)\b[^>]*>\s*)*'
    r'<(h[1-6]|title|p)\b([^>]*)>(.*?)</\1>', re.DOTALL | re.IGNORECASE)
_BOLD = r'(?:b|strong|hi\b[^>]*type="bold"[^>]*)'
_ALL_BOLD = re.compile(rf'\s*<{_BOLD}>(?:(?!</(?:b|strong|hi)>).)*'
                       r'</(?:b|strong|hi)>\s*', re.DOTALL)
_NOTE = re.compile(r'<note\b.*?(?:/>|</note>)|<hi\b[^>]*n="note"[^>]*>.*?</hi>',
                   re.DOTALL)
NOT_WORD = re.compile(r'[\W_]+')
#: A heading longer than this is a summary of the section, as in Jubilees,
#: and stays on the page.
_TITLE_MAX = 260


def _words(html: str) -> str:
    return ' '.join(html_mod.unescape(
        _TAG.sub('', _NOTE.sub('', html))).split())


def _same(a: str, b: str) -> bool:
    return NOT_WORD.sub('', a).lower() == NOT_WORD.sub('', b).lower()


def _notes_in(html: str) -> str:
    return ''.join(m.group(0) for m in _NOTE.finditer(html))


def leaf_of(path: str) -> str:
    return ' '.join(path.rsplit('/', 1)[-1].replace('_', ' ').split())


def is_bare(path: str) -> bool:
    """Whether a section's name is a number or a code and nothing more."""
    leaf = path.rsplit('/', 1)[-1]
    counted = _COUNTS.fullmatch(leaf_of(path))
    return bool(counted and not counted.group(1) or _CODE.fullmatch(leaf))


def _only_counts(path: str) -> bool:
    return bool(_COUNTS.fullmatch(leaf_of(path))) or is_bare(path)


def section_title(path: str, html: str) -> tuple[str, str]:
    """(the section's name, its text without the heading used for it, but
    with that heading's notes in front).

    A name that only counts gains the heading the page opens on: "Chapter I"
    becomes "Chapter I: Of the Holy Scripture". Only a heading before any
    prose is the section's own; one further down is a part of it."""
    leaf = leaf_of(path)
    if not _only_counts(path):
        # Some books print the section's name again as its first paragraph.
        m = _LEADING_NODE.match(html)
        if m and _same(_words(m.group(3)), leaf):
            return leaf, _notes_in(m.group(3)) + html[m.end():]
        return leaf, html
    over = _LEADING_NODE.match(html)
    own = over and _LEADING_NODE.match(html, over.end())
    if over and own and _ALL_BOLD.fullmatch(over.group(3)) \
            and not _same(_words(over.group(3)), leaf) \
            and _same(_words(own.group(3)), leaf):
        # Enoch sets a heading over a run of chapters before the chapter's own.
        return leaf, (html[:over.end()] + _notes_in(own.group(3))
                      + html[own.end():])
    said, used, in_words, notes = '', 0, '', ''
    same = ''
    counted = False
    pos = 0
    while True:
        m = _LEADING_NODE.match(html, pos)
        if m is None:
            break
        kind, attrs, inner = m.group(1).lower(), m.group(2), m.group(3)
        text = _words(inner)
        if kind == 'p':
            # Josephus prints "CHAPTER 1." and then the title in bold.
            bold = counted and not said and _ALL_BOLD.fullmatch(inner)
            if not bold and not _same(text, leaf):
                break
        if said and attrs != same:
            break
        if text and (_COUNTS.fullmatch(text) or _COUNTS_IN_WORDS.fullmatch(text)
                     or _same(text, leaf)):
            if said:
                break
            counted = True
            if len(text) > len(leaf):
                in_words = text
        elif text:
            if len(text) > _TITLE_MAX:
                break
            said = f'{said} {text}' if said else text
            same = attrs
        pos = used = m.end()
        notes += _notes_in(inner)
    rest = notes + html[used:]
    if not said:
        return (in_words if in_words and is_bare(path) else leaf), rest
    last = leaf.rsplit(' ', 1)[-1]
    if said.lower().startswith(leaf.lower()):
        return said, rest
    if not is_bare(path):
        return f'{leaf}: {said}', rest
    if _CODE.fullmatch(path.rsplit('/', 1)[-1]) and not _COUNTS.fullmatch(leaf):
        return (f'{last}: {said}' if last[-1:].isdigit() else said), rest
    return f'{leaf}. {said}', rest


_TITLES: dict[tuple[str, str], str] = {}
sword_bridge._session_caches.append(_TITLES)


def title_of(module: str, path: str) -> str:
    """The name to show for a section. Reads the section the first time where
    its path says only a number: off the main thread unless cached."""
    title = _TITLES.get((module, path))
    if title is None:
        if not _only_counts(path):
            return leaf_of(path)
        title = opened(module, path, genbooks.load_genbook_entry(module, path))[0]
    return title


def opened(module: str, path: str, html: str) -> tuple[str, str]:
    """section_title for a section just read, and its name remembered."""
    title, rest = section_title(path, html)
    _TITLES[module, path] = title
    return title, rest


def wants_titles(module: str, entries: list[tuple[str, str, int]]) -> bool:
    """Whether any section's name says only a number and its title has not
    been read yet."""
    return any((module, path) not in _TITLES and _only_counts(path)
               for path, _label, _depth in entries)


def cited(module: str, path: str) -> str:
    """A section as a quotation names it, after the book: its parts and its
    title, or the code alone where the book has one ("FP Q1 A1")."""
    steps = [f'/{"/".join(path.split("/")[1:n])}'
             for n in range(2, path.count('/') + 2)]
    if _CODE.fullmatch(steps[-1].rsplit('/', 1)[-1]) \
            and not _COUNTS.fullmatch(leaf_of(path)):
        return leaf_of(path)
    book = NOT_WORD.sub('', module_labels.display_name(module)).lower()
    names = [leaf_of(step) for step in steps[:-1]
             if NOT_WORD.sub('', leaf_of(step)).lower() not in book]
    title = known_title(module, path)
    names.append(title if len(title) <= 80 else leaf_of(path))
    return ', '.join(names)


def known_title(module: str, path: str) -> str:
    """title_of without reading: the bare name until it is known."""
    return _TITLES.get((module, path)) or leaf_of(path)
