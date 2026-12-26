"""archaeology_bridge.py — the bundled "Scripture in Stone" module.

A small, curated archaeology gallery shipped *inside* the app (unlike the
download-on-demand catena / imagery packs): a TOML document of artifacts in
biblical sequence, each mapped to the verse(s) it touches. Read as a document
in a pane; the reader turns the verse refs into links that drive the Bible
pane. See content.py for the dispatch wiring and archaeology_reader.py for the
view.
"""

from __future__ import annotations

import json
import logging
import os
import tomllib
from typing import TypedDict, cast

import i18n
from i18n import _, N_

_log = logging.getLogger('scriptura.archaeology')

# Single bundled module. The key is internal; the display name is curated.
MODULE_KEY = 'ScriptureInStone'
DISPLAY_NAME = N_('Scripture in Stone')

_HERE = os.path.dirname(os.path.abspath(__file__))
# Co-located with the python modules in both dev and the meson install
# (data/ ships to pkgdatadir alongside the code), same as styles.py.
_DATA_DIR = os.path.join(_HERE, 'data', 'archaeology')
_DOC_FILE = os.path.join(_DATA_DIR, 'scripture_in_stone.toml')
_DEFAULT_DOC_FILE = _DOC_FILE
_MARKERS_FILE = os.path.join(_DATA_DIR, 'markers.json')


class Ref(TypedDict):
    book: str
    chapter: int
    verse: int
    label: str
    #: A key of KIND_NAMES.
    kind: str
    #: The verse in the KJV (the KJVA for the Apocrypha).
    text: str
    apocrypha: bool


class Quote(TypedDict):
    text: str
    #: Our translation of it with its quotation marks, in a language that is
    #: not English; else ''.
    ours: str
    #: Where it stands; '' when the next quotation is from the same text.
    cite: str


class Detail(TypedDict):
    image: str
    source: str
    caption: str


class RelatedRef(TypedDict):
    image: str
    title: str


class Entry(TypedDict):
    image: str
    source: str
    title: str
    #: The title in two or three words, for the timeline.
    short: str
    place: str
    #: The find-place's name on the map, and the same untranslated; '' for an
    #: object found in many places, or none recorded.
    site: str
    site_key: str
    date: str
    #: The same date as curated, untranslated. `date` is prose a reader sees
    #: — «XIV век до н. э.» — and the timeline places an artifact by reading
    #: the era token out of it, which only the English has.
    date_key: str
    holding: str
    provenance: str
    credit: str
    fact: str
    quotes: list[Quote]
    notes: list[str]
    lat: float | None
    lon: float | None
    refs: list[Ref]
    details: list[Detail]
    related: list[RelatedRef]


class Chapter(TypedDict):
    id: str
    title: str
    dates: str
    #: The photograph that stands for the chapter on the front page.
    image: str
    intro: str
    entries: list[Entry]


class Term(TypedDict):
    term: str
    definition: str


class Reading(TypedDict):
    title: str
    note: str


class Document(TypedDict):
    title: str
    subtitle: str
    lead: str
    method: str
    chapters: list[Chapter]
    terms: list[Term]
    reading: list[Reading]
    #: What the Apocrypha is, quoted, for any plate that links to it.
    apocrypha: list[Quote]


_doc: Document | None = None
#: The language `_doc` was built in. Every string in it has been through
#: `_()` already, so a document cached under one language is wrong under
#: the next — and the header picker rebuilds the window inside one run.
_doc_lang: str | None = None


def is_archaeology_module(name: str) -> bool:
    return name == MODULE_KEY


def module_names() -> list[str]:
    """The bundled module key, if its data file is present."""
    return [MODULE_KEY] if os.path.exists(_DOC_FILE) else []


def display_name(name: str) -> str:
    return _(DISPLAY_NAME)


def image_path(filename: str) -> str:
    """Absolute path to a bundled artifact image."""
    return os.path.join(_DATA_DIR, 'images', filename)


def map_path(dark: bool) -> str:
    """The bundled map of the biblical world, drawn by tools/stone/build_map.py."""
    return os.path.join(_DATA_DIR, 'map', 'night.png' if dark else 'day.png')


def _t(text: str) -> str:
    """Translate a curated field, leaving an empty one empty.

    `_('')` returns the catalogue's own header — the whole PO metadata block —
    which is what a bare `_()` on an optional field would put on the page.
    Stripped first, because the mirror the translators work from is stripped:
    the gallery's opening body ends in a newline the TOML's own syntax adds,
    and an id off by that one character finds nothing.
    """
    s = text.strip()
    return _(s) if s else text


def _credit(text: str) -> str:
    """A photo credit, with the words of it that are ours translated.

    The attribution itself stands exactly as the licence asks. Not part of it
    are `photo`, which introduces the photographer, `public domain`, and what
    we did to the picture, which the licences ask us to say.
    """
    who, dot, licence = text.partition(' · ')
    if who.startswith('photo '):
        who = _('photo') + who.removeprefix('photo')
    who = who.replace('(photo ', f"({_('photo')} ")
    if licence == 'public domain':
        licence = _('public domain')
    for done in (N_('cropped'), N_('cut out')):
        if who.endswith(f', {done}'):
            who = who.removesuffix(done) + _(done)
    return who + dot + licence


#: The KJV's Apocrypha, which it prints between the Testaments.
APOCRYPHA = frozenset((
    '1 Esdras', '2 Esdras', 'Tobit', 'Judith', 'Additions to Esther', 'Wisdom',
    'Sirach', 'Baruch', 'Prayer of Azariah', 'Susanna', 'Bel and the Dragon',
    'Prayer of Manasseh', '1 Maccabees', '2 Maccabees'))

#: What each link is: the stone and the verse name the
#: same person, the same place, the same event, carry the same words, or show
#: the same custom. The plate says it beside the verse.
KIND_NAMES = {
    'person': N_('Same person'),
    'place': N_('Same place'),
    'event': N_('Same event'),
    'words': N_('Same words'),
    'custom': N_('Same custom'),
    'account': N_('Similar account'),
}


def _verses() -> dict[str, str]:
    """Each linked verse's KJV text, written by tools/stone/build_stone.py:
    for a reader whose own Bible does not have the verse."""
    try:
        with open(os.path.join(_DATA_DIR, 'verses.json'), encoding='utf-8') as f:
            return cast(dict[str, str], json.load(f))
    except (OSError, ValueError) as e:
        _log.warning('Scripture in Stone verses unreadable: %s', e)
        return {}


def _quotes(raw: list[dict]) -> list[Quote]:
    """The quotations, each in the English it was printed in, with our
    translation beside it. Those from one text are cited once, at the last.
    Latin stands as it was cut."""
    out: list[Quote] = []
    for i, q in enumerate(raw):
        ours = '' if q.get('latin') else _(q['text'])
        last = i + 1 == len(raw) or raw[i + 1]['cite'] != q['cite']
        out.append({'text': q['text'],
                    'ours': ours if ours != q['text'] else '',
                    'cite': _(q['cite']) if last else ''})
    return out


def document() -> Document:
    """The parsed gallery: intro + chapters (in declared order), each with its
    entries (in declared order). Cached after first load."""
    global _doc, _doc_lang
    lang = i18n.current_language()
    if _doc is not None and _doc_lang == lang:
        return _doc

    with open(_DOC_FILE, 'rb') as f:
        raw = tomllib.load(f)

    intro = raw.get('intro', {})
    verses = _verses()
    # Preserve declared chapter order; bucket entries into their chapter.
    chapters: list[Chapter] = [
        {'id': c['id'], 'title': _(c['title']), 'dates': _(c['dates']),
         'image': c['image'], 'intro': _t(c.get('intro', '')), 'entries': []}
        for c in raw.get('chapter', [])
    ]
    by_id = {c['id']: c for c in chapters}
    raw_related: dict[str, list[str]] = {}
    for e in raw.get('entry', []):
        chap = by_id.get(e['chapter'])
        if chap is None:
            _log.warning('entry %r references unknown chapter %r',
                         e.get('title'), e.get('chapter'))
            continue
        # The book stays English — it is the key the Bible pane is driven
        # with — and only the chip's label is localized, through the one
        # function that translates book names anywhere in the app. Written
        # out in full, the chips read "Joshua 10:1" under a Russian UI.
        refs: list[Ref] = [
            {'book': r['book'], 'chapter': r['chapter'], 'verse': r['verse'],
             'label': f'{i18n.book_label(r["book"])} '
                      f'{r["chapter"]}:{r["verse"]}',
             'kind': r.get('kind', ''),
             'text': verses.get(f'{r["book"]} {r["chapter"]}:{r["verse"]}', ''),
             'apocrypha': r['book'] in APOCRYPHA}
            for r in e.get('refs', [])
        ]
        # The attribution inside `credit` is not translated: the licences
        # these photographs carry ask us to reproduce it as given.
        chap['entries'].append({
            'image': e['image'], 'source': e.get('source', ''),
            'title': _(e['title']), 'short': _(e['short']),
            'place': _t(e.get('place', '')),
            'site': _t(e.get('site', '')), 'site_key': e.get('site', ''),
            'date': _t(e.get('date', '')), 'date_key': e.get('date', ''),
            'holding': _t(e.get('holding', '')),
            'provenance': _t(e.get('provenance', '')),
            'credit': _credit(e.get('credit', '')),
            # One line of fact, the sources' own words, and short notes.
            'fact': _t(e['fact']),
            'quotes': _quotes(e.get('quote', [])),
            'notes': [_t(n) for n in e.get('notes', [])],
            'lat': e.get('lat'), 'lon': e.get('lon'),
            'refs': refs, 'details': [], 'related': [],
        })
        raw_related[e['image']] = list(e.get('related', []))

    # Attach detail closeups to their parent entry (matched by image filename).
    by_image = {en['image']: en for c in chapters for en in c['entries']}
    for d in raw.get('detail', []):
        parent = by_image.get(d.get('parent', ''))
        if parent is None:
            _log.warning('detail references unknown parent %r', d.get('parent'))
            continue
        parent['details'].append({
            'image': d['image'], 'source': d.get('source', ''),
            'caption': _t(d.get('caption', '')),
        })

    # Resolve cross-links ("see also") to {image, title} once all entries exist.
    for image, others in raw_related.items():
        entry = by_image.get(image)
        if entry is None:
            continue
        for other in others:
            tgt = by_image.get(other)
            if tgt is not None:
                entry['related'].append({'image': other, 'title': tgt['title']})

    # A reading's `title` is a bibliography — "Amihai Mazar, Archaeology of
    # the Land of the Bible" is what a reader would type into a library
    # catalogue — so it stays as printed; the note under it is prose.
    _doc = {
        'title': _(intro.get('title', DISPLAY_NAME)),
        'subtitle': _t(intro.get('subtitle', '')),
        'lead': _t(intro.get('lead', '')),
        'method': _t(intro.get('method', '')),
        'chapters': chapters,
        'terms': [{'term': _(t['term']), 'definition': _(t['definition'])}
                  for t in raw.get('term', [])],
        'reading': [{'title': r['title'], 'note': _t(r.get('note', ''))}
                    for r in raw.get('reading', [])],
        'apocrypha': _quotes(raw.get('apocrypha', [])),
    }
    _doc_lang = lang
    return _doc


_verse_index: dict[tuple[str, int], dict[int, list[Entry]]] = {}
_index_doc: Document | None = None
_markers_cache: dict[tuple[str, int], frozenset[int]] | None = None


def _markers() -> dict[tuple[str, int], frozenset[int]] | None:
    """Lightweight `(book, chapter) → verses` table for startup badge checks,
    so the first Bible chapter does not parse the full TOML document."""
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


def _index() -> dict[tuple[str, int], dict[int, list[Entry]]]:
    """(book, chapter) → verse → the artifacts that bear on it, in gallery
    order. Rebuilt with the document, whose titles are in one language."""
    global _verse_index, _index_doc
    doc = document()
    if _index_doc is not doc:
        idx: dict[tuple[str, int], dict[int, list[Entry]]] = {}
        for chap in doc['chapters']:
            for entry in chap['entries']:
                for r in entry['refs']:
                    idx.setdefault((r['book'], r['chapter']), {}).setdefault(
                        r['verse'], []).append(entry)
        _verse_index, _index_doc = idx, doc
    return _verse_index


def artifacts(book: str, chapter: int, verse: int) -> list[Entry]:
    """The artifacts a verse's mark opens."""
    return _index().get((book, chapter), {}).get(verse, [])


def verses_with_artifacts(book: str, chapter: int) -> set[int]:
    """The verse numbers in this chapter that a gallery artifact references."""
    if _doc is None:
        fast = _markers()
        if fast is not None:
            return set(fast.get((book, chapter), ()))
    return set(_index().get((book, chapter), ()))


def artifact_for(book: str, chapter: int, verse: int | None = None) -> str:
    """The image of the artifact to open beside this place in the Bible: the
    verse's own, else the chapter's first; '' when it has none."""
    verses = _index().get((book, chapter))
    if not verses:
        return ''
    return verses[verse if verse in verses else min(verses)][0]['image']


def info() -> dict[str, str]:
    """Metadata for the module picker's info page."""
    doc = document()
    n = sum(len(c['entries']) for c in doc['chapters'])
    return {
        'description': _('Artifacts of the biblical world: inscriptions, '
                         'monuments, and objects that touch the people, places, '
                         'and events named in Scripture, in historical sequence.'),
        'type': _('{n} artifacts').format(n=n),
        'license': _('Ancient objects; each photograph’s license is named '
                     'under it'),
        'about': _('A curated, measured gallery: each artifact links to the '
                   'passage it attests. Forgeries and disputed objects are '
                   'excluded; genuine scholarly doubt is noted.'),
    }
