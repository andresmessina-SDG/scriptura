"""creeds.py — The Creeds, the bundled module.

The Apostles', Nicene, Chalcedonian and Athanasian Creeds, each line tied to the verses it
is drawn from. The data is built and checked by `tools/creeds/build_creeds.py`
into `data/creeds/creeds.json`; this module reads it for three callers:

  * `creeds_view` — the pane page (the creed as lines, threads to the Bible);
  * `pane` — `marker_verses()`, for the mark beside a verse whose words a
    creed uses;
  * `window` — `line_for_verse()`, to open the page at that line.

Each link has a kind: `w` the creed uses the verse's words, `t` the verse
teaches what the line says, `f` an Old Testament promise the line sees
fulfilled. References are KJV-numbered, as the reading view's are.

The creed text, notes and verses are English (the 1662 Prayer Book and the
KJV), with the Greek and Latin originals; the page's chrome is translated.
"""

from __future__ import annotations

import functools
import json
import logging
import os
from typing import cast

from i18n import C_, N_, _, ngettext

_log = logging.getLogger('scriptura.creeds')

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_FILE = os.path.join(_HERE, 'data', 'creeds', 'creeds.json')

#: The bundled "module" a pane opens to show The Creeds.
MODULE_KEY = 'TheCreeds'
DISPLAY_NAME = N_('The Creeds')

#: Tab order: Schaff's for the four, which is also the order of their councils
#: and of the Book of Concord's three.
CREED_IDS = ('apostles', 'nicene', 'chalcedon', 'athanasian')

#: How a creed numbers its lines: by article, or line by line.
UNITS = {'apostles': 'article', 'nicene': 'article', 'chalcedon': 'line',
         'athanasian': 'verse'}

TITLES = {
    'apostles': N_("The Apostles' Creed"),
    'nicene': N_('The Nicene Creed'),
    'chalcedon': N_('The Chalcedonian Creed'),
    'athanasian': N_('The Athanasian Creed'),
}

#: The reading view's mark, one whole sentence per creed so each language
#: can fit the creed's name to it.
SAID_IN = {
    'apostles': N_("In the Apostles' Creed: “{line}”"),
    'nicene': N_('In the Nicene Creed: “{line}”'),
    'chalcedon': N_('In the Chalcedonian Creed: “{line}”'),
    'athanasian': N_('In the Athanasian Creed: “{line}”'),
}

#: The section headings the data names, here so the catalogues carry them:
#: the page shows them through _().
SECTION_NAMES = (N_('God the Father'), N_('God the Son'),
                 N_('God the Holy Ghost'), N_('The faith'), N_('The Trinity'),
                 N_('Christ'), N_('One and the same Son'),
                 N_('Truly God and truly man'), N_('In two natures'),
                 N_('As the prophets declared'))

#: What the page prints: the creed's text, and the verses'.
_SOURCES = {
    'chalcedon': N_('English and Greek: Philip Schaff, 1877. Verses: King '
                    'James Version.'),
}
_SOURCE_1662 = N_('English: Book of Common Prayer, 1662. Verses: King James '
                  'Version.')

KIND_NAMES = {
    'w': N_('Same words'),
    't': N_('Same teaching'),
    'f': N_('Foretold'),
}


@functools.cache
def data() -> dict:
    try:
        with open(_DATA_FILE, encoding='utf-8') as f:
            return cast(dict, json.load(f))
    except (OSError, ValueError) as e:
        _log.warning('Creeds data unreadable: %s', e)
        return {}


@functools.cache
def _creeds_by_id() -> dict[str, dict]:
    return {c['id']: cast(dict, c) for c in data().get('creeds', [])}


def creed(creed_id: str) -> dict | None:
    return _creeds_by_id().get(creed_id)


def sources(creed_id: str) -> str:
    """Which English, and which Bible, the page shows."""
    return _(_SOURCES.get(creed_id, _SOURCE_1662))


def plain_text(creed_id: str, original: bool = False) -> str:
    """The whole creed for the clipboard, in English or in its own Greek or
    Latin: the title, then a line to a line, its parts set apart."""
    c = creed(creed_id) or {}
    parts = {n for n, _name in c.get('sections') or []}
    out = [_(TITLES.get(creed_id, '')).replace("'", '’')]
    for p in phrases(creed_id):
        if p['first'] and p['art'] in parts:
            out.append('')
        text = p.get('orig', '') if original else p['en'].strip()
        if text:
            out.append(text)
    return '\n'.join(out) + '\n'


def author_name(name: str) -> str:
    """Whom a verse is given to, in the reader's language. The names are the
    data's; the catalogues hold them apart from the books, and from the people
    in the genealogies, that share them (David had a son Daniel, whom the
    Russian Bible calls Далуиа)."""
    return {
        'Moses': C_('author', 'Moses'), 'David': C_('author', 'David'),
        'Solomon': C_('author', 'Solomon'), 'Nathan': C_('author', 'Nathan'),
        'Job': C_('author', 'Job'), 'Isaiah': C_('author', 'Isaiah'),
        'Jeremiah': C_('author', 'Jeremiah'),
        'Ezekiel': C_('author', 'Ezekiel'), 'Daniel': C_('author', 'Daniel'),
        'Hosea': C_('author', 'Hosea'), 'Joel': C_('author', 'Joel'),
        'Jonah': C_('author', 'Jonah'), 'Micah': C_('author', 'Micah'),
        'Matthew': C_('author', 'Matthew'), 'Mark': C_('author', 'Mark'),
        'Luke': C_('author', 'Luke'), 'John': C_('author', 'John'),
        'Paul': C_('author', 'Paul'), 'James': C_('author', 'James'),
        'Peter': C_('author', 'Peter'), 'Jude': C_('author', 'Jude'),
        'the writer of Hebrews': _('the writer of Hebrews'),
        'the Psalms': _('the Psalms'),
    }.get(name, name)


@functools.cache
def _phrases_cached(creed_id: str) -> tuple[dict, ...]:
    c = creed(creed_id)
    out = []
    for a in (c or {}).get('articles', []):
        for i, p in enumerate(a['phrases']):
            out.append({**p, 'art': a['n'], 'first': i == 0})
    return tuple(out)


def phrases(creed_id: str) -> list[dict]:
    """Every line of the creed in order; each carries its article number."""
    return list(_phrases_cached(creed_id))


@functools.cache
def book_spans() -> tuple[tuple[float, float, bool], ...]:
    """Ordered (start, end, is_nt) fractions for every Bible book on the strip."""
    d = data()
    spans = d.get('bookspan', {})
    out: list[tuple[float, float, bool]] = []
    for b, _off, _n in d.get('books', []):
        span = spans.get(b)
        if span is not None:
            out.append((float(span[0]), float(span[1]), bool(span[2])))
    return tuple(out)


def is_creeds_module(name: str) -> bool:
    return name == MODULE_KEY


def module_names() -> list[str]:
    """The bundled module key, if its data file is present."""
    return [MODULE_KEY] if os.path.exists(_DATA_FILE) else []


def display_name(name: str = '') -> str:
    return _(DISPLAY_NAME)


def info() -> dict[str, str]:
    """Metadata for the module picker's info page."""
    n = sum(len(p['links']) for c in data().get('creeds', [])
            for a in c['articles'] for p in a['phrases'])
    return {
        'description': _("The Apostles', Nicene, Chalcedonian and Athanasian "
                         'Creeds, each line drawn to the verses it comes from.'),
        'type': ngettext('{n} link to Scripture', '{n} links to Scripture',
                         n).format(n=n),
        'language': 'en',
    }


@functools.cache
def _same_words() -> dict[tuple[str, int], dict[int, list[tuple[str, str]]]]:
    """(book, chapter) → verse → [(creed id, line id)] for every verse whose
    words a creed uses. A range marks each verse in it."""
    out: dict[tuple[str, int], dict[int, list[tuple[str, str]]]] = {}
    for c in data().get('creeds', []):
        for a in c['articles']:
            for p in a['phrases']:
                for link in p['links']:
                    if link['kind'] != 'w':
                        continue
                    last = link['v']
                    tail = link['ref'].rsplit('-', 1)
                    if len(tail) == 2 and tail[1].isdigit():
                        last = int(tail[1])
                    for v in range(link['v'], last + 1):
                        lines = out.setdefault((link['book'], link['ch']),
                                               {}).setdefault(v, [])
                        if (c['id'], p['id']) not in lines:
                            lines.append((c['id'], p['id']))
    return out


def marker_verses(book: str, chapter: int) -> set[int]:
    """Verses in this chapter whose words a creed uses."""
    return set(_same_words().get((book, chapter), {}))


@functools.cache
def _phrase_texts() -> dict[tuple[str, str], str]:
    return {
        (c['id'], p['id']): p['en'].strip().rstrip(',;:.')
        for c in data().get('creeds', [])
        for a in c['articles']
        for p in a['phrases']
    }


def mark_tooltip(book: str, chapter: int, verse: int) -> str:
    """What the reading view's mark says: each creed that uses the verse's
    words, and the line, one creed to a line."""
    lines = _same_words().get((book, chapter), {}).get(verse, [])
    said = []
    for cid in CREED_IDS:
        pid = next((p for c, p in lines if c == cid), None)
        if pid is not None:
            said.append(_(SAID_IN[cid]).format(
                line=_phrase_texts().get((cid, pid), '')))
    return '\n'.join(said)


def line_for_verse(book: str, chapter: int, verse: int,
                   prefer: str | None = None) -> tuple[str, str] | None:
    """The creed line that uses this verse's words: in the creed `prefer`
    when it has one, else the first in tab order."""
    lines = _same_words().get((book, chapter), {}).get(verse, [])
    if not lines:
        return None
    for cid, pid in lines:
        if cid == prefer:
            return cid, pid
    return min(lines, key=lambda x: CREED_IDS.index(x[0]))
