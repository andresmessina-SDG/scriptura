"""hymnal.py — the Hymnal's words, and finding a hymn by name.

Three public-domain books, built by `tools/hymnal/build_hymnal.py` into
`data/hymnal/hymnal.json`:

  * the Open Hymnal Project (words, tune and metre of hymns still sung);
  * Isaac Watts, The Psalms and Hymns (his Psalms of David and three books
    of hymns);
  * John Newton and William Cowper, Olney Hymns (1779).

A hymn is known by its title and, as often, by its first line ("Amazing
grace" is Olney's "Faith's Review and Expectation"), so `search` reads both.
The words are English as the books print them; the window's chrome is
translated.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import unicodedata

from i18n import N_

_log = logging.getLogger('scriptura.hymnal')

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_FILE = os.path.join(_HERE, 'data', 'hymnal', 'hymnal.json')

#: Each book's name as the list and the hymn page show it.
BOOK_NAMES = {
    'openhymnal': N_('Open Hymnal'),
    'watts': N_('Watts, Psalms and Hymns'),
    'olney': N_('Olney Hymns'),
}


@functools.cache
def hymns() -> tuple[dict, ...]:
    """Every hymn, in the order the list shows them: by title, ignoring a
    leading quote or bracket and case. Empty if the data cannot be read."""
    try:
        with open(_DATA_FILE, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        _log.exception('could not read %s', _DATA_FILE)
        return ()
    items = data.get('hymns', [])
    for h in items:
        h['_title'] = fold(h['title'])
        h['_first'] = fold(h.get('first', ''))
    items.sort(key=lambda h: (h['_title'].lstrip(' \'"[('), h['id']))
    return tuple(items)


@functools.cache
def by_id(hymn_id: str) -> dict | None:
    return next((h for h in hymns() if h['id'] == hymn_id), None)


def fold(text: str) -> str:
    """Lower case, accents and apostrophes gone, any other punctuation a
    space: "O'er" matches "oer", "Noël" matches "noel"."""
    text = unicodedata.normalize('NFKD', text.casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"['’‘`]", '', text)
    text = re.sub(r'[^\w]+', ' ', text)
    return text.strip()


def search(query: str) -> list[dict]:
    """The hymns whose title or first line holds `query`, best first: a
    title that begins with it, then one with a word that begins with it,
    then any other title that holds it, then first lines the same way.
    Within each group the list's own order holds. An empty query is
    every hymn. A query's trailing punctuation is ignored ("found-")."""
    q = fold(query)
    if not q:
        return list(hymns())
    ranked: list[tuple[int, int, dict]] = []
    for i, h in enumerate(hymns()):
        rank = _rank(h['_title'], q)
        if rank is None:
            rank = _rank(h['_first'], q)
            if rank is not None:
                rank += 3
        if rank is not None:
            ranked.append((rank, i, h))
    ranked.sort(key=lambda r: (r[0], r[1]))
    return [h for _r, _i, h in ranked]


def _rank(text: str, q: str) -> int | None:
    if text.startswith(q):
        return 0
    if (' ' + q) in (' ' + text):
        return 1
    if q in text:
        return 2
    return None


def match_span(text: str, query: str) -> tuple[int, int] | None:
    """Where `query` falls in `text` as shown, for the list to mark it: the
    first stretch of `text` that folds to the query. None if it does not."""
    q = fold(query)
    if not q:
        return None
    # Walk the shown text, folding as we go, and keep where each folded
    # character came from.
    folded, origin = [], []
    for i, ch in enumerate(text):
        f = fold(ch) if ch.strip() else ' '
        if not f and ch in "'’‘`":
            continue
        f = f or ' '
        for c in f:
            folded.append(c)
            origin.append(i)
    flat = re.sub(' +', ' ', ''.join(folded))
    # re-map after collapsing runs of spaces
    keep, last_space = [], False
    for c, o in zip(folded, origin):
        if c == ' ' and last_space:
            continue
        keep.append(o)
        last_space = c == ' '
    at = flat.find(q)
    if at < 0:
        return None
    start = keep[at]
    end = keep[at + len(q) - 1] + 1
    return start, end


def ref_parts(ref: dict) -> tuple[str, str]:
    """A reference's canonical book and the rest of its label: ('Isaiah',
    '41:10'), for the page to show the book in the reader's language."""
    return ref['book'], ref['label'].rsplit(' ', 1)[-1]


def plain_text(h: dict) -> str:
    """The hymn as plain text, for the clipboard: title, the words with a
    blank line between stanzas, the refrain once after the first, and the
    notice the hymn must carry when it has one."""
    out = [h['title'], '']
    for i, stanza in enumerate(h['stanzas']):
        out += [f'{i + 1}. ' + stanza[0].strip()] + \
            ['   ' + line.strip() for line in stanza[1:]]
        if i == 0 and h.get('refrain'):
            out += [''] + ['   ' + line for line in h['refrain']]
        out.append('')
    byline = ', '.join(x for x in (h.get('author', ''), h.get('year', '')) if x)
    if byline:
        out.append(byline)
    if h.get('notice'):
        out.append(h['notice'])
    return '\n'.join(out).strip() + '\n'
