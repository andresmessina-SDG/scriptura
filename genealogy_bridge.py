"""genealogy_bridge.py — the bundled "Book of Generations" module.

A curated table of biblical descent, shipped *inside* the app the way the
archaeology gallery is (not a download-on-demand pack). Every edge carries the
verse it comes from, so any line the app draws can be checked against the text
the reader has open.

Three things read this module:

  * `genealogy_reader` — the standalone pane, a document of drawn charts.
  * `genealogy_layout` — turns a chart id into geometry, for both the live
    widget and the static SVG plates (`tools/gen_genealogy.py`).
  * `pane` — `marker_verses()` for the per-verse markers, and
    `fragment_for()` for the compact answer inside the double-click peek.

**On translation.** Everything a reader sees here is a msgid. Person names go
through a `person` gettext context, because several are also book names (Ruth,
Judges) and one word cannot be both without the two translations fighting.
Verse references are rebuilt from a canonical English book name at display
time via `i18n.book_label`, which is the app's existing dual-role key — so
citations localise for free and the stored key never moves.

The msgids live in a TOML file, which xgettext cannot read. `tools/
gen_genealogy_strings.py` mirrors them into `genealogy_strings.py` (which IS
in POTFILES.in); `tests/test_genealogy_i18n.py` fails when the two drift.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tomllib
from typing import TypedDict

from i18n import _, book_label, C_, current_language, N_

_log = logging.getLogger('scriptura.genealogy')

#: Internal key; the display name is curated and translated.
MODULE_KEY = 'BookOfGenerations'
DISPLAY_NAME = N_('The Book of Generations')

_HERE = os.path.dirname(os.path.abspath(__file__))
# Co-located with the python modules in dev and in the meson install tree,
# same arrangement as archaeology_bridge and styles.py.
_DATA_DIR = os.path.join(_HERE, 'data', 'genealogy')
_DOC_FILE = os.path.join(_DATA_DIR, 'genealogy.toml')
_DEFAULT_DOC_FILE = _DOC_FILE
_MARKERS_FILE = os.path.join(_DATA_DIR, 'markers.json')
_NAMES_FILE = os.path.join(_DATA_DIR, 'names.json')

#: Edge kinds, and what each means for a drawing.
#:
#:   son       — "A begat B", drawn solid.
#:   descends  — B descends from A with generations left out by the writer.
#:               Drawn dashed, and NEVER expandable: the names are not in this
#:               list. `omits` counts them, `cross` cites who does name them.
#:   born_of   — Matthew's own break of his grammar at Matt 1:16.
#:   husband   — a marriage, not a descent. Drawn sideways, never down.
#:   supposed  — Luke 3:23's "as was supposed". Drawn with the qualifier.
#:   house     — "of the sons of" (1 Chr 24:3): a house, with no verse for the
#:               names between. Drawn dotted.
#:   of_god    — Luke 3:38's last step. A claim, not a link; drawn as a
#:               terminus so it cannot read as one more father.
KIND_LABELS = {
    'son': N_('son of'),
    'descends': N_('descended from'),
    'born_of': N_('born of'),
    'husband': N_('husband of'),
    'supposed': N_('son, as was supposed, of'),
    'house': N_('of the sons of'),
    'of_god': N_('of God'),
}


class Ref(TypedDict):
    book: str
    chapter: int
    verse: int


class Person(TypedDict):
    id: str
    name: str          # msgid, canonical English surface form
    meaning: str
    note: str
    also: list[str]    # other surface forms the same person is called
    written: dict[str, str]   # book → the form the King James writes there
    reads: str         # what the oldest copies have, where they differ


class Edge(TypedDict):
    parent: str
    child: str
    ref: Ref
    kind: str
    omits: int
    cross: str
    mother: str
    note: str


class Marriage(TypedDict):
    a: str
    b: str
    ref: Ref


class Reading(TypedDict):
    chart: str
    question: str      # readings with one question stand together under it
    title: str
    body: str
    attribution: str
    caveat: str


class Lifespan(TypedDict):
    chart: str
    person: str
    tradition: str
    begat: int         # age when the next in line was born
    total: int         # years lived
    ref: Ref
    death_ref: Ref


class Column(TypedDict):
    root: str
    leaf: str
    book: str          # the book, or books, whose verses it walks
    head: str
    sub: str
    clay: bool         # `sub` says something is missing: painted clay


class Node(TypedDict):
    person: str
    x: float           # where on a plate 860 wide
    row: int
    caption: str
    line: bool         # on the line to Jesus: painted gold


class Mark(TypedDict):
    person: str
    chart: str
    text: str


class Chart(TypedDict):
    id: str
    structure: str     # columns | tree | outline | household | lifespan |
                       # witnesses | map
    title: str
    subtitle: str
    intro: str         # two lines at most, above the chart
    more: str          # the rest, below it
    passage: str
    passage_b: str
    page: bool         # False: drawn on another chart's page
    beside: str        # the chart that shares this one's plate
    with_: list[str]   # charts drawn below it on the same page
    root: str
    book: str
    columns: list[Column]
    roots: list[str]
    line: list[str]
    nodes: list[Node]
    marks: list[Mark]
    numbered: bool
    claim: int         # how many names the writer says a column has
    flag: list[str]    # people to paint clay, and
    flag_text: str     # what to say of them
    axis: str          # lifespan: 'adam' or 'flood'
    left: str
    right: str


class Document(TypedDict):
    title: str
    subtitle: str
    body: str
    people: dict[str, Person]
    edges: list[Edge]
    marriages: list[Marriage]
    charts: list[Chart]
    readings: list[Reading]
    lifespans: list[Lifespan]


_doc: Document | None = None

#: `Genesis 5:3` / `1 Chronicles 3:11-12` → book, chapter, verse. The book name
#: keeps its English spelling as the key (window.BOOKS is the canonical list);
#: only `ref_label` translates it.
_REF_RE = re.compile(r'^(.+?)\s+(\d+):(\d+)(?:[-–]\d+)?$')


def parse_ref(text: str) -> Ref | None:
    m = _REF_RE.match(text.strip())
    if not m:
        _log.warning('unparsable reference %r', text)
        return None
    return {'book': m.group(1), 'chapter': int(m.group(2)),
            'verse': int(m.group(3))}


def ref_label(ref: Ref) -> str:
    """`Genesis 5:3` in the reader's language.

    Only the book name is translated; the numerals are the same everywhere the
    app runs, and `book_label` is the same dual-role key the rest of the app
    already localises through."""
    return '%s %d:%d' % (book_label(ref['book']), ref['chapter'], ref['verse'])


_CROSS_LABEL_RE = re.compile(r'^(.+?)(\s+\d.*)$')
_PASSAGE_BOOK_RE = re.compile(r'^(.+?)\s+\d+')


def cross_label(text: str) -> str:
    """`1 Chronicles 3:11–12` in the reader's language, range and all.

    `ref_label` speaks a parsed `Ref`, which holds one verse, so putting a
    cross-citation through it silently dropped the second half of every range
    — and putting the raw string on the chart left "1 Chronicles" in English
    beside a chip that said "Mateo". Only the book name is translated; the
    rest is the curator's own text, including whichever dash they typed.
    """
    m = _CROSS_LABEL_RE.match(text.strip())
    if not m:
        return book_label(text.strip())
    return book_label(m.group(1)) + m.group(2)


def is_genealogy_module(name: str) -> bool:
    return name == MODULE_KEY


def module_names() -> list[str]:
    """The bundled module key, if its data file is present."""
    return [MODULE_KEY] if os.path.exists(_DOC_FILE) else []


def display_name(name: str = '') -> str:
    return _(DISPLAY_NAME)


def person_name(pid: str) -> str:
    """The reader's-language name for a person.

    A `person` context, because several of these are also book names — Ruth
    the woman and Ruth the book need different words in Spanish
    (`Rut` either way) but not in every language, and one msgid could not
    carry both roles safely."""
    p = document()['people'].get(pid)
    return C_('person', p['name']) if p else pid


def written_as(pid: str, book: str) -> str:
    """The form this book writes, when it is not the name shown: `Ezekias`
    for Hezekiah in Matthew. Empty in a language whose Bible writes one form
    in both places, as the Russian one does."""
    p = document()['people'].get(pid)
    form = p['written'].get(book, '') if p else ''
    if not form:
        return ''
    form = C_('person', form)
    return '' if _fold(form) == _fold(person_name(pid)) else form


def kind_label(kind: str) -> str:
    return _(KIND_LABELS.get(kind, KIND_LABELS['son']))


def document() -> Document:
    """The parsed table, cached after first load."""
    global _doc
    if _doc is not None:
        return _doc

    with open(_DOC_FILE, 'rb') as f:
        raw = tomllib.load(f)

    people: dict[str, Person] = {}
    for p in raw.get('person', []):
        people[p['id']] = {
            'id': p['id'], 'name': p['name'],
            'meaning': p.get('meaning', ''), 'note': p.get('note', ''),
            'also': list(p.get('also', [])),
            'written': dict(p.get('written', {})),
            'reads': p.get('reads', ''),
        }

    edges: list[Edge] = []
    for e in raw.get('edge', []):
        ref = parse_ref(e['ref'])
        if ref is None:
            continue
        for end in ('parent', 'child'):
            if e[end] not in people:
                _log.warning('edge %s references unknown person %r',
                             e['ref'], e[end])
        edges.append({
            'parent': e['parent'], 'child': e['child'], 'ref': ref,
            'kind': e.get('kind', 'son'), 'omits': int(e.get('omits', 0)),
            'cross': e.get('cross', ''), 'mother': e.get('mother', ''),
            'note': e.get('note', ''),
        })

    marriages: list[Marriage] = []
    for m in raw.get('marriage', []):
        ref = parse_ref(m['ref'])
        if ref is not None:
            marriages.append({'a': m['a'], 'b': m['b'], 'ref': ref})

    charts: list[Chart] = [{
        'id': c['id'], 'structure': c['structure'], 'title': c['title'],
        'subtitle': c.get('subtitle', ''), 'intro': c.get('intro', ''),
        'more': c.get('more', ''),
        'passage': c.get('passage', ''), 'passage_b': c.get('passage_b', ''),
        'page': c.get('page', True), 'beside': c.get('beside', ''),
        'with_': list(c.get('with', [])),
        'root': c.get('root', ''), 'book': c.get('book', ''),
        'columns': [{
            'root': k['root'], 'leaf': k['leaf'], 'book': k['book'],
            'head': k.get('head', ''), 'sub': k.get('sub', ''),
            'clay': k.get('clay', False),
        } for k in c.get('columns', [])],
        'roots': list(c.get('roots', [])), 'line': list(c.get('line', [])),
        'nodes': [{
            'person': n['person'], 'x': float(n['x']), 'row': n.get('row', 0),
            'caption': n.get('caption', ''), 'line': n.get('line', False),
        } for n in c.get('nodes', [])],
        'marks': [{'person': k['person'], 'chart': k['chart'],
                   'text': k['text']} for k in c.get('marks', [])],
        'numbered': c.get('numbered', False), 'claim': c.get('claim', 0),
        'flag': list(c.get('flag', [])), 'flag_text': c.get('flag_text', ''),
        'axis': c.get('axis', 'adam'),
        'left': c.get('left', ''), 'right': c.get('right', ''),
    } for c in raw.get('chart', [])]

    readings: list[Reading] = [{
        'chart': r['chart'], 'question': r['question'], 'title': r['title'],
        'body': r['body'], 'attribution': r['attribution'],
        'caveat': r['caveat'],
    } for r in raw.get('reading', [])]

    lifespans: list[Lifespan] = []
    for ls in raw.get('lifespan', []):
        ref, death = parse_ref(ls['ref']), parse_ref(ls['death_ref'])
        if ref is None or death is None:
            continue
        lifespans.append({
            'chart': ls['chart'], 'person': ls['person'],
            'tradition': ls['tradition'], 'begat': ls['begat'],
            'total': ls['total'], 'ref': ref, 'death_ref': death,
        })

    meta = raw.get('meta', {})
    _doc = {
        'title': meta.get('title', DISPLAY_NAME),
        'subtitle': meta.get('subtitle', ''),
        'body': meta.get('body', '').strip(),
        'people': people, 'edges': edges, 'marriages': marriages,
        'charts': charts,
        'readings': readings, 'lifespans': lifespans,
    }
    return _doc


# ── indexes ────────────────────────────────────────────────────────────────

_by_parent: dict[str, list[Edge]] | None = None
_by_child: dict[str, list[Edge]] | None = None
_by_surface: dict[str, list[tuple[str, str]]] | None = None
_verse_index: dict[tuple[str, int, int], list[str]] | None = None


def _build_indexes() -> None:
    global _by_parent, _by_child, _by_surface, _verse_index
    doc = document()
    parents: dict[str, list[Edge]] = {}
    children: dict[str, list[Edge]] = {}
    verses: dict[tuple[str, int, int], list[str]] = {}
    for e in doc['edges']:
        parents.setdefault(e['parent'], []).append(e)
        children.setdefault(e['child'], []).append(e)
        key = (e['ref']['book'], e['ref']['chapter'], e['ref']['verse'])
        named = verses.setdefault(key, [])
        # A verse names both ends of the edge it states, plus any mother the
        # verse attaches ("Salmon begat Booz of Rachab" names three people).
        for pid in (e['parent'], e['child'], e['mother']):
            if pid and pid not in named:
                named.append(pid)

    # Surface form → the people who bear it, folded for lookup, each with the
    # English form it stands for. In the reader's language as well as
    # English: a Spanish reader presses «José». Deliberately many-to-many:
    # "Jacob" is the patriarch AND the father of Joseph in Matt 1:15, and
    # `resolve` settles which on the verse.
    surface: dict[str, list[tuple[str, str]]] = {}
    for pid, p in doc['people'].items():
        for form in [p['name'], *p['also'], *p['written'].values()]:
            for said in (form, C_('person', form)):
                bucket = surface.setdefault(_fold(said), [])
                if all(pid != b for b, _f in bucket):
                    bucket.append((pid, _fold(form)))

    _by_parent, _by_child, _by_surface, _verse_index = \
        parents, children, surface, verses


def _fold(word: str) -> str:
    """Lookup key for a surface name: case- and accent-insensitive.

    Spanish writes `Judá` and `JUDÁ`, and the Spanish dictionary build already
    paid for a split accent that lost 826 occurrences of exactly this word —
    so the fold is NFD-based rather than a lowercase() that leaves the accent
    attached to whichever codepoint the source happened to use."""
    import unicodedata
    n = unicodedata.normalize('NFD', word.strip().lower())
    return ''.join(c for c in n if not unicodedata.combining(c))


def parents_of(pid: str) -> list[Edge]:
    if _by_child is None:
        _build_indexes()
    assert _by_child is not None
    return [e for e in _by_child.get(pid, []) if e['kind'] != 'husband']


def children_of(pid: str) -> list[Edge]:
    if _by_parent is None:
        _build_indexes()
    assert _by_parent is not None
    return [e for e in _by_parent.get(pid, []) if e['kind'] != 'husband']


def births_named(pid: str) -> list[Edge]:
    """Edges where this person is the mother.

    A mother is not the parent or the child of any edge — she is a field on
    one — so `parents_of` and `children_of` both answer nothing for Leah,
    Thamar or the wife of Uriah, and a click on her name had nowhere to go.
    The verse that names her is the verse of the birth she is named in.
    """
    if _by_child is None:
        _build_indexes()
    return [e for e in document()['edges'] if e['mother'] == pid]


_markers_cache: dict[tuple[str, int], frozenset[int]] | None = None


def _markers() -> dict[tuple[str, int], frozenset[int]] | None:
    """Lightweight `(book, chapter) → verses` table for startup badge checks,
    so the first Bible chapter does not parse the full genealogy TOML."""
    global _markers_cache
    if _markers_cache is not None:
        return _markers_cache
    if _DOC_FILE != _DEFAULT_DOC_FILE or not os.path.isfile(_MARKERS_FILE):
        return None
    try:
        with open(_MARKERS_FILE, encoding='utf-8') as f:
            raw = json.load(f)
        out: dict[tuple[str, int], frozenset[int]] = {}
        for k, vs in raw.items():
            book, ch = k.rsplit('/', 1)
            out[(book, int(ch))] = frozenset(vs)
        _markers_cache = out
        return _markers_cache
    except (OSError, ValueError):
        return None


def verses_with_people(book: str, chapter: int) -> set[int]:
    """Verse numbers in this chapter that the curated table draws a line from.

    Mirrors `archaeology_bridge.verses_with_artifacts` exactly, so the pane's
    marker pipeline treats the two the same way. Per the design note: the
    marker goes on the VERSE, never on each name — in Genesis 5 or Matthew 1
    a mark per name marks every line, which is noise."""
    if _verse_index is None:
        fast = _markers()
        if fast is not None:
            return set(fast.get((book, chapter), ()))
        _build_indexes()
    assert _verse_index is not None
    return {v for (b, c, v) in _verse_index if b == book and c == chapter}


#: More markers than this in one chapter and they stop being a cue. An
#: absolute cap, not a share of the chapter: Genesis 5 puts a reference in ten
#: of its thirty-two verses, which is only 31% and still one mark every third
#: line. What makes a marker read as a marker is that it is rare on the page,
#: not that it is rare relative to the chapter's length.
_MARKER_MAX = 3


def marker_verses(book: str, chapter: int) -> set[int]:
    """Which verses actually get a marker drawn beside them.

    In most of the Bible a genealogy reference is rare and a small mark beside
    the verse reads as a quiet cue, exactly like the artifact marker. In a
    genealogy chapter it is the opposite: Matthew 1 would carry fifteen of
    them and Genesis 5 ten, one on nearly every line, which marks nothing.

    So a dense chapter gets a single marker on its first qualifying verse —
    one chapter-level way in, rather than a mark per name. This is the same
    conclusion the design reached for the names themselves."""
    hits = verses_with_people(book, chapter)
    if len(hits) > _MARKER_MAX:
        return {min(hits)}
    return hits


_named: dict[str, str | dict[str, str]] | None = None


def _names() -> dict[str, str | dict[str, str]]:
    """Which verses name which person, from `tools/gen_genealogy_names.py`."""
    global _named
    if _named is None:
        with open(_NAMES_FILE, encoding='utf-8') as f:
            _named = json.load(f)
    return _named


def _verses(pid: str, form: str, book: str, chapter: int) -> set[int]:
    """The verses of this chapter that name this person by this form."""
    entry = _names().get(pid, '')
    if isinstance(entry, dict):
        entry = entry.get(form, entry.get('', ''))
    out: set[int] = set()
    for part in entry.split('; '):
        if not part.startswith(book + ' '):
            continue
        for run in part[len(book) + 1:].split():
            c, vs = run.split(':')
            if int(c) == chapter:
                lo, _dash, hi = vs.partition('-')
                out.update(range(int(lo), int(hi or lo) + 1))
    return out


def _cited(pid: str, book: str, chapter: int) -> set[int]:
    """The verses of this chapter our own table cites for this person."""
    doc = document()
    out = {e['ref']['verse'] for e in doc['edges']
           if pid in (e['parent'], e['child'], e['mother'])
           and (e['ref']['book'], e['ref']['chapter']) == (book, chapter)}
    return out | {m['ref']['verse'] for m in doc['marriages']
                  if pid in (m['a'], m['b'])
                  and (m['ref']['book'], m['ref']['chapter'])
                  == (book, chapter)}


def _declined(word: str) -> list[tuple[str, str]]:
    """People whose Russian name this word declines: «Давида» for «Давид».

    Loose on purpose, and safe because `resolve` then asks for a person the
    verse names: «Давидов» in Luke 3:31 can only be David."""
    out = []
    for form, people in (_by_surface or {}).items():
        stem = form.rstrip('аеиоуыьэюя') if len(form) > 2 else form
        if stem and word.startswith(stem) and len(word) - len(stem) <= 3 \
                and not form.isascii():
            out += people
    return out


def _sounded(word: str) -> str:
    """A Spanish name by its sound: the Reina-Valera of 1909 writes Henoch,
    Japhet, Ezechîas and Hesrón for Enoc, Jafet, Ezequías and Hezrón."""
    for old, new in (('ph', 'f'), ('ch', 'c'), ('qu', 'c'), ('h', ''),
                     ('z', 's')):
        word = word.replace(old, new)
    return re.sub(r'(.)\1', r'\1', word)


def _alike(word: str) -> list[tuple[str, str]]:
    """People whose Spanish name sounds as this one does. As loose as
    `_declined`, and as safe."""
    sound = _sounded(word)
    return [who for form, people in (_by_surface or {}).items()
            if _sounded(form) == sound for who in people]


def resolve(surface: str, book: str = '', chapter: int = 0,
            verse: int = 0) -> list[str]:
    """Who is meant by this word here, and nobody when that is not certain.

    One name covers many people, so the verse decides: only a person this
    verse is known to name comes back. The Judas of John 13 is not in this
    table, and the answer there is silence, not Judah. With no verse to go
    by, the chapter decides if it names one such person; with no book at all
    every bearer of the name comes back."""
    if _by_surface is None:
        _build_indexes()
    assert _by_surface is not None
    word = _fold(surface)
    bearers = _by_surface.get(word, [])
    if not book:
        return [pid for pid, _form in bearers]

    def _here(people: list[tuple[str, str]]) -> list[str]:
        found = []
        for pid, form in people:
            verses = _cited(pid, book, chapter)
            # A name we draw from this verse needs no second witness, unless
            # the word is also a people or a land there.
            verses |= _verses(pid, form, book, chapter)
            if book == 'Psalms' and 0 in verses:
                # A psalm's title, which many Bibles print inside verse 1.
                verses.add(1)
            if (verse in verses if verse else verses) and pid not in found:
                found.append(pid)
        return found

    hits = _here(bearers)
    if not hits and not word.isascii():
        hits = _here(_declined(word))
    elif not hits and surface[:1].isupper() and current_language() == 'es':
        hits = _here(_alike(word))
    return hits if verse or len(hits) == 1 else []


# ── the double-click peek fragment ─────────────────────────────────────────

class Row(TypedDict):
    label: str
    people: list[tuple[str, str, Ref]]     # (id, name, the verse for it)


class Fragment(TypedDict):
    id: str
    name: str
    meaning: str
    note: str
    reads: str
    rows: list[Row]
    ambiguous: list[tuple[str, str]]       # other people with this name
    chart: str                             # chart id to open in full


def family(pid: str, book: str = '') -> list[Row]:
    """Father, mother, wife or husband, children: each with a verse.

    One entry per PERSON, not per edge: Boaz is Salmon's son in Ruth 4,
    Matthew 1 and Luke 3. The verse kept is the reader's own book's where
    there is one. Two fathers stay two (Joseph has Jacob in Matthew and Heli
    in Luke), and a father whose grandson the writer calls his son gives way
    to the verse that names the man between."""
    doc = document()
    fathers: dict[str, Ref] = {}
    mothers: dict[str, Ref] = {}
    supposed: dict[str, Ref] = {}
    house: dict[str, Ref] = {}
    spouses: dict[str, Ref] = {}
    children: dict[str, Ref] = {}

    def _add(to: dict[str, Ref], who: str, ref: Ref) -> None:
        if who and (who not in to or (ref['book'] == book
                                      and to[who]['book'] != book)):
            to[who] = ref

    def _jumps(e: Edge) -> bool:
        return e['kind'] == 'descends' and any(
            o['kind'] == 'son' for o in parents_of(e['child']))

    for e in parents_of(pid):
        # "Adam, which was the son of God" is a claim the chart draws as one,
        # not a family link.
        if e['kind'] == 'of_god' or _jumps(e):
            continue
        _add({'born_of': mothers, 'supposed': supposed,
              'house': house}.get(e['kind'], fathers), e['parent'], e['ref'])
        _add(mothers, e['mother'], e['ref'])
    births = [*children_of(pid), *births_named(pid)]
    first: dict[str, Ref] = {}
    for e in births:
        first.setdefault(e['child'], e['ref'])
    if len({r['book'] for r in first.values()}) == 1:
        # In the order the book tells it: Cain, Abel, Seth.
        births.sort(key=lambda e: (first[e['child']]['chapter'],
                                   first[e['child']]['verse']))
    for e in births:
        if e['kind'] not in ('of_god', 'supposed', 'house') and not _jumps(e):
            _add(children, e['child'], e['ref'])
    for m in doc['marriages']:
        if pid in (m['a'], m['b']):
            _add(spouses, m['b'] if pid == m['a'] else m['a'], m['ref'])

    return [{'label': label,
             'people': [(p, person_name(p), r) for p, r in who.items()]}
            for label, who in ((_('Father'), fathers), (_('Mother'), mothers),
                               (_('Son, as was supposed, of'), supposed),
                               (_('Of the sons of'), house),
                               (_('Married'), spouses),
                               (_('Children'), children)) if who]


def fragment(pid: str, book: str = '', chapter: int = 0) -> Fragment | None:
    """Everything the panel and the card say of one person. Someone with no
    family here (God) has none to show."""
    p = document()['people'].get(pid)
    rows = family(pid, book) if p else []
    if p is None or not rows:
        return None
    return {
        'id': pid, 'name': person_name(pid),
        'meaning': _(p['meaning']) if p['meaning'] else '',
        'note': _(p['note']) if p['note'] else '',
        'reads': _(p['reads']) if p['reads'] else '',
        'rows': rows, 'ambiguous': [],
        'chart': chart_containing(pid, book, chapter),
    }


def fragment_for(surface: str, book: str = '', chapter: int = 0,
                 verse: int = 0) -> Fragment | None:
    """The compact answer for the double-click peek: who this person's
    parents and children were, answered in place.

    Deliberately text, not a drawing. The peek is a 260–360px popover with the
    body capped between 140 and 320px; a chart does not fit in that and would
    change the popover's natural height, which is what keeps the arrow from
    flipping to the wrong edge of the word."""
    hits = resolve(surface, book, chapter, verse)
    found = fragment(hits[0], book, chapter) if hits else None
    if found is not None:
        found['ambiguous'] = [(o, person_name(o)) for o in hits[1:]]
    return found


_chart_edges: dict[str, list[Edge]] = {}


def chart_edges(cid: str) -> list[Edge]:
    """Every line this chart draws."""
    if cid in _chart_edges:
        return _chart_edges[cid]
    c = chart(cid)
    out: list[Edge] = []
    if c is None:
        return out
    if c['structure'] == 'columns':
        for col in column_rows(c):
            out += [e for _pid, e in col if e is not None]
        first = column_rows(c)[0]
        if first[0][1] is None and len(first) > 1 and first[1][1]:
            out.append(first[1][1])
    elif c['structure'] == 'tree':
        drawn = {n['person'] for n in c['nodes']}
        seen = set()
        # Matthew and Luke name some of these fathers too; the chart cites
        # the book it draws.
        for e in sorted(document()['edges'],
                        key=lambda e: e['ref']['book'] not in c['passage']):
            if e['parent'] in drawn and e['child'] in drawn \
                    and e['kind'] in ('son', 'born_of') \
                    and (e['parent'], e['child']) not in seen:
                seen.add((e['parent'], e['child']))
                out.append(e)
    elif c['structure'] == 'outline':
        todo = list(c['roots'])
        while todo:
            pid = todo.pop(0)
            for e in children_of(pid):
                if e['ref']['book'] == 'Genesis' \
                        and e['ref']['chapter'] == passage_chapter(c) \
                        and e['child'] not in {x['child'] for x in out}:
                    out.append(e)
                    todo.append(e['child'])
    elif c['structure'] == 'household':
        out = [e for e in children_of(c['root'])
               if e['ref']['book'] == c['book'] and e['mother']
               and passage_chapter(c) == e['ref']['chapter']]
    elif c['structure'] == 'witnesses':
        out = [*chart_edges(c['left']), *chart_edges(c['right'])]
    _chart_edges[cid] = out
    return out


def chart_people(cid: str) -> set[str]:
    """Everyone actually drawn on this chart.

    Membership, not book-matching: a chart offered on the strength of a
    shared book name sends the reader to a drawing their person does not
    appear in."""
    c = chart(cid)
    if c is None:
        return set()
    who = {n['person'] for n in c['nodes']} | set(c['roots'])
    if c['structure'] == 'lifespan':
        who |= {ls['person'] for ls in document()['lifespans']
                if ls['chart'] == cid}
    for e in chart_edges(cid):
        who |= {e['parent'], e['child']}
        if e['mother'] and c['structure'] != 'tree':
            who.add(e['mother'])
    return who


def chart_containing(pid: str, book: str = '', chapter: int = 0) -> str:
    """The chart that best shows this person.

    The reader's own chapter wins, then the reader's book: Boaz stands in
    Ruth 4, Matthew 1 and Luke 3, and a reader who double-clicked him in
    Matthew means Matthew. Empty when nothing draws them."""
    best, best_rank = '', (-1, -1)
    for c in document()['charts']:
        if c['structure'] in ('lifespan', 'witnesses') \
                or pid not in chart_people(c['id']):
            continue
        refs = [e['ref'] for e in chart_edges(c['id'])
                if pid in (e['parent'], e['child'], e['mother'])]
        rank = (sum((r['book'], r['chapter']) == (book, chapter)
                    for r in refs), sum(r['book'] == book for r in refs))
        if rank > best_rank:
            best, best_rank = c['id'], rank
    return best


def chart_for(book: str, chapter: int, verse: int = 0) -> str:
    """The chart that draws this chapter, or '' when none does: the one that
    cites the verse, then the one that cites the chapter most."""
    best, best_rank = '', (0, 0)
    for c in document()['charts']:
        verses = [e['ref']['verse'] for e in chart_edges(c['id'])
                  if (e['ref']['book'], e['ref']['chapter'])
                  == (book, chapter)]
        rank = (int(verse in verses), len(verses))
        if rank > best_rank:
            best, best_rank = c['id'], rank
    return best


# ── charts ─────────────────────────────────────────────────────────────────

def charts() -> list[Chart]:
    return document()['charts']


def chart(cid: str) -> Chart | None:
    for c in document()['charts']:
        if c['id'] == cid:
            return c
    return None


def host_of(cid: str) -> str:
    """The chart whose page draws this one: itself, for most."""
    c = chart(cid)
    if c is None or c['page']:
        return cid
    return next((h['id'] for h in document()['charts']
                 if cid == h['beside'] or cid in h['with_']), cid)


def column_rows(c: Chart) -> list[list[tuple[str, Edge | None]]]:
    """Each column of a chart as `(person, the line that reaches them)`.

    A column that carries on from the last one opens with the line between
    them; the first person of all has none."""
    out: list[list[tuple[str, Edge | None]]] = []
    last = ''
    for col in c['columns']:
        books = [b.strip() for b in col['book'].split(',')]
        into = next((e for e in parents_of(col['root'])
                     if e['parent'] == last and e['ref']['book'] in books),
                    None)
        out.append([(col['root'], into)]
                   + [(e['child'], e)
                      for e in chain(col['root'], col['leaf'], *books)])
        last = col['leaf']
    return out


def readings_for(cid: str) -> list[Reading]:
    return [r for r in document()['readings'] if r['chart'] == cid]


def passages(c: Chart) -> str:
    """The text a chart draws, as its heading says it: both, for the chart
    that sets two lists side by side."""
    return ' · '.join(_(p) for p in (c['passage'], c['passage_b']) if p)


def passage_book(chart_id_or_ref: str) -> str:
    """The canonical English book name a chart's passage names.

    `Matthew 1:1–17` → `Matthew`; `Genesis 5` → `Genesis`. Charts cite a
    range, and only the book half is needed to keep a walk inside one
    witness."""
    text = chart_id_or_ref.split('–')[0].split('-')[0].strip()
    m = _PASSAGE_BOOK_RE.match(text)
    return m.group(1) if m else text


def passage_chapter(c: Chart) -> int:
    """The first chapter a chart's passage names."""
    m = re.search(r'\s(\d+)', c['passage'])
    return int(m.group(1)) if m else 0


def chain(root: str, leaf: str, *books: str) -> list[Edge]:
    """The edges from `root` to `leaf`, in reading order.

    `books` pins the walk to one witness and is what the charts pass. Without
    it a walk from Abraham finds BOTH Matthew's forty steps and Luke's
    fifty-six, and returns whichever it tried first — which is how this
    function first answered a request for Matthew's genealogy with Luke's.

    Every edge kind is walkable, including the ones that are not begettings:
    Matthew's own line ends `Jacob → Joseph → (husband of) Mary → (of whom
    was born) Jesus`, and a walker that only followed "begat" would stop one
    short of the person the genealogy exists to reach. The kinds come back on
    the edges so the drawing can tell them apart."""
    if _by_parent is None:
        _build_indexes()
    assert _by_parent is not None

    def out(pid: str) -> list[Edge]:
        es = _by_parent.get(pid, []) if _by_parent else []
        if books:
            es = [e for e in es if e['ref']['book'] in books]
        # Descent before marriage, so a lateral step is only ever taken when
        # it is the only way on.
        return sorted(es, key=lambda e: e['kind'] == 'husband')

    # Depth-first with an explicit stack: the graph is small and a genealogy
    # can fork (Noah has three sons; only one continues the line).
    stack: list[tuple[str, list[Edge], set[str]]] = [(root, [], {root})]
    while stack:
        cur, path, seen = stack.pop()
        if cur == leaf:
            return path
        for e in reversed(out(cur)):
            if e['child'] in seen:
                continue
            stack.append((e['child'], path + [e], seen | {e['child']}))
    return []


def lifespans(cid: str, tradition: str = 'mt') -> list[Lifespan]:
    return [ls for ls in document()['lifespans']
            if ls['chart'] == cid and ls['tradition'] == tradition]


def traditions() -> list[tuple[str, str]]:
    """`(key, label)` for the two texts whose numbers the app can cite: the
    Hebrew it ships, and Brenton's English of the Greek."""
    return [('mt', _('Masoretic Text')), ('lxx', _('Septuagint'))]


def info() -> dict[str, str]:
    """Metadata for the module picker's info page."""
    doc = document()
    return {
        'description': _('The genealogies of Scripture, drawn: who descends '
                         'from whom, what the names mean, and a route back '
                         'to the passage each line comes from.'),
        'type': _('{people} people, {charts} charts').format(
            people=len(doc['people']),
            charts=sum(1 for c in doc['charts'])),
        'license': _('Curated from the biblical text; public domain. Which '
                     'verse names which person: STEPBible / Tyndale House '
                     'Cambridge, CC BY 4.0'),
        'about': _('Every line carries the verse it is drawn from. Where a '
                   'genealogy leaves generations out, the gap is drawn as a '
                   'gap; where two writers disagree, both are shown and '
                   'neither is silently corrected.'),
    }
