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


_LEADING_ARTICLE_RE = re.compile(r'^(?:a|an|the) ')
_APOS_RE = re.compile(r"['’‘`]")
_NON_WORD_RE = re.compile(r'[^\w]+')


@functools.cache
def hymns() -> tuple[dict, ...]:
    """Every hymn, in the order the list shows them: by title, ignoring
    case, a leading quote or bracket, and "A", "An" or "The"; a title that
    begins with a number comes last. Empty if the data cannot be read."""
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
        # who wrote and who translated it, as the credit names them
        h['_by'] = fold(' '.join(x for x in (h.get('author'), h.get('translator'),
                                             h.get('credit')) if x))
    items.sort(key=lambda h: (h['_title'][:1].isdigit(),
                              _LEADING_ARTICLE_RE.sub('', h['_title']), h['id']))
    return tuple(items)


@functools.cache
def _by_id_map() -> dict[str, dict]:
    return {h['id']: h for h in hymns()}


def by_id(hymn_id: str) -> dict | None:
    return _by_id_map().get(hymn_id)


@functools.lru_cache(maxsize=8192)
def fold(text: str) -> str:
    """Lower case, accents and apostrophes gone, any other punctuation a
    space: "O'er" matches "oer", "Noël" matches "noel"."""
    if not text.isascii():
        text = unicodedata.normalize('NFKD', text.casefold())
        text = ''.join(c for c in text if not unicodedata.combining(c))
    else:
        text = text.lower()
    text = _APOS_RE.sub('', text)
    text = _NON_WORD_RE.sub(' ', text)
    return text.strip()


def search(query: str) -> list[dict]:
    """The hymns whose title, first line or author holds `query`, best
    first: a title that begins with it, then one with a word that begins
    with it, then any other title that holds it, then first lines the same
    way, then the names of those who wrote and translated them ("Watts").
    Within each group the list's own order holds. Where nothing holds it, a
    name a letter off ("Assissi"). An empty query is every hymn. A query's
    trailing punctuation is ignored ("found-")."""
    q = fold(query)
    if not q:
        return list(hymns())
    q_sp = ' ' + q
    ranked: list[tuple[int, int, dict]] = []
    for i, h in enumerate(hymns()):
        t = h['_title']
        if q in t:
            rank = 0 if t.startswith(q) else (1 if q_sp in t else 2)
            ranked.append((rank, i, h))
            continue
        f = h['_first']
        if q in f:
            rank = 0 if f.startswith(q) else (1 if q_sp in f else 2)
            ranked.append((rank + 3, i, h))
            continue
        b = h['_by']
        if q in b:
            # a name is a name, the first or the last ("Luther")
            rank = 1 if (b.startswith(q) or q_sp in b) else 2
            ranked.append((rank + 6, i, h))
    if not ranked:
        near = _near_names(q)
        ranked = [(0, i, h) for i, h in enumerate(hymns())
                  if near & set(h['_by'].split())]
    ranked.sort(key=lambda r: (r[0], r[1]))
    return [h for _r, _i, h in ranked]


_CREDIT_NAME_RE = re.compile(r"\b[A-Z][A-Za-z’'-]{3,}\b")
_CREDIT_STOP = frozenset({
    'adapted', 'after', 'altered', 'anonymous', 'arranged', 'author',
    'before', 'book', 'century', 'circa', 'composite', 'danish', 'english',
    'expanded', 'french', 'german', 'greek', 'italian', 'latin', 'medieval',
    'norwegian', 'original', 'paraphrased', 'remaining', 'stanza', 'stanzas',
    'swedish', 'traditional', 'translated', 'translation', 'translator',
    'unknown', 'verse', 'verses',
})


@functools.cache
def _names() -> frozenset[str]:
    """Every word of the names of those who wrote and translated a hymn."""
    words = {w for h in hymns() for x in (h.get('author'), h.get('translator')) if x
             for w in fold(x).split() if len(w) > 3}
    for h in hymns():
        credit = h.get('credit')
        if not credit:
            continue
        for token in _CREDIT_NAME_RE.findall(credit):
            w = fold(token)
            if len(w) > 3 and w not in _CREDIT_STOP:
                words.add(w)
    return frozenset(words)


def _near_names(q: str) -> set[str]:
    """The names a mistyped one may mean: one letter off, two in a long
    name."""
    if ' ' in q or len(q) < 5:
        return set()
    most = 2 if len(q) >= 9 else 1
    return {w for w in _names() if abs(len(w) - len(q)) <= most and _edits(w, q, most) <= most}


def _edits(a: str, b: str, most: int) -> int:
    """How many letters added, dropped or changed make `a` into `b`; more
    than `most` as soon as that is sure."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
        if min(row) > most:
            return most + 1
    return row[-1]


def match_span(text: str, query: str) -> tuple[int, int] | None:
    """Where `query` falls in `text` as shown, for the list to mark it: the
    first stretch of `text` that folds to the query. None if it does not."""
    q = fold(query)
    if not q:
        return None
    # Walk the shown text, folding as we go, and keep where each folded
    # character came from, collapsing runs of spaces in the same pass.
    folded: list[str] = []
    keep: list[int] = []
    last_space = False
    for i, ch in enumerate(text):
        o = ord(ch)
        if o < 128:
            if ch in "'`":
                continue
            if ch.isalnum() or ch == '_':
                folded.append(ch.lower())
                keep.append(i)
                last_space = False
            elif not last_space:
                folded.append(' ')
                keep.append(i)
                last_space = True
            continue
        f = fold(ch) if ch.strip() else ' '
        if not f and ch in "’‘":
            continue
        f = f or ' '
        for c in f:
            if c == ' ':
                if last_space:
                    continue
                last_space = True
            else:
                last_space = False
            folded.append(c)
            keep.append(i)
    flat = ''.join(folded)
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


@functools.cache
def _melodies() -> dict:
    try:
        with open(os.path.join(os.path.dirname(_DATA_FILE), 'melodies.json'), encoding='utf-8') as f:
            return dict(json.load(f)['melodies'])
    except (OSError, ValueError, KeyError):
        _log.exception('the melodies cannot be read')
        return {}


def melody(h: dict) -> dict | None:
    """A hymn's melody (engraving.py sets it), or None: Watts and Olney print
    no tunes, and three of Open Hymnal's are under copyright."""
    return _melodies().get(h['id'])


#: The metres a hymnal calls by name.
_NAMED_METRES = {'8 6 8 6': 'C.M.', '8 8 8 8': 'L.M.', '6 6 8 6': 'S.M.'}


def metre_text(metre: str) -> str:
    """A metre as a hymnal prints it: "7 6 7 6 7 6 7 6" is "7.6.7.6.D"
    (double), "8 6 8 6" is "C.M.", and a word after it stays."""
    m = re.match(r'^([\d ]+?)(?:\s+(\D.*))?$', metre.strip())
    if m is None:
        return re.sub(r'\.\s+(?=[A-Z]\.)', '.', metre)      # "C. M." → "C.M."
    feet, rest = m.group(1).split(), m.group(2) or ''
    half, double = len(feet) // 2, ''
    if len(feet) >= 8 and len(feet) % 2 == 0 and feet[:half] == feet[half:]:
        feet, double = feet[:half], 'D'
    name = _NAMED_METRES.get(' '.join(feet))
    text = name + double + ('.' if double else '') if name else \
        '.'.join(feet) + ('.' + double if double else '')
    return f'{text} {rest}'.strip()


def _rhyme(line: str) -> tuple[str, str] | None:
    """What a line rhymes on, roughly: its last word's last vowel sound and
    the consonants after it."""
    words = re.findall(r"[a-z]+", fold(line))
    if not words:
        return None
    w = words[-1]
    w = re.sub(r'gh(?=t?$)', '', w)                # night, high, though
    if len(w) > 3 and re.search(r'[aeiouy][^aeiouy]+e$', w):
        w = w[:-1]                                  # a silent e
    m = re.match(r'^(.*?)([aeiouy]+)([^aeiouy]*)$', w)
    if m is None:
        return None
    vowel, tail = m.group(2), m.group(3)
    if vowel in ('y', 'ie') and not tail:
        vowel = 'i' if not re.search('[aeiou]', m.group(1)) else 'e'
    vowel = {'ee': 'e', 'ea': 'e', 'ie': 'e', 'ei': 'e', 'ai': 'a', 'ay': 'a',
             'ey': 'a', 'oa': 'o', 'oe': 'o', 'ou': 'o', 'oo': 'u', 'ue': 'u',
             'eau': 'u', 'ui': 'u', 'y': 'i'}.get(vowel, vowel)
    tail = re.sub(r'(.)\1', r'\1', tail)            # bless, less
    tail = re.sub(r'^w$', '', tail)                 # know, go
    return vowel, {'s': 'z', 'ck': 'k', 'c': 'k', 'm': 'n'}.get(tail, tail)


def _rhymes(a: str, b: str) -> float:
    ra, rb = _rhyme(a), _rhyme(b)
    if ra is None or rb is None:
        return 0.0
    if ra == rb:
        return 1.0
    # an eye rhyme or a half rhyme ("love"/"move", "God"/"word")
    return 0.5 if ra[1] == rb[1] and ra[1] else 0.0


def indents(h: dict) -> list[list[int]]:
    """How far each line of each stanza is set in, 0, 1 or 2. Olney prints
    its own. The other books print none, and there a line is set in to show
    the rhyme: every other line of a four where the alternate lines rhyme,
    none where they rhyme in couplets. All the stanzas of a hymn agree."""
    stanzas = h['stanzas']
    if h['book'] == 'olney':
        return [[min(2, (len(l) - len(l.lstrip(' '))) // 2) for l in st] for st in stanzas]
    size = max(set(map(len, stanzas)), key=list(map(len, stanzas)).count)
    alike = [st for st in stanzas if len(st) == size]
    pattern = [0] * size
    for at in range(0, size - 3, 4):
        def score(i: int, j: int) -> float:
            return sum(_rhymes(st[at + i], st[at + j]) for st in alike) / len(alike)
        alternate = max(score(1, 3), (score(0, 2) + score(1, 3)) / 2)
        couplets = (score(0, 1) + score(2, 3)) / 2
        if alternate > couplets and alternate >= 0.4:
            pattern[at + 1] = pattern[at + 3] = 1
    return [pattern if len(st) == size else [0] * len(st) for st in stanzas]


def plain_text(h: dict) -> str:
    """The hymn as plain text, for the clipboard: title, the words with a
    blank line between stanzas, the refrain once after the first (or before
    it, where it is sung first), and the notice the hymn must carry when it
    has one."""
    out = [h['title'], '']
    refrain = ['   ' + line for line in h.get('refrain', [])]
    if refrain and h.get('refrain_first'):
        out += refrain + ['']
    for i, stanza in enumerate(h['stanzas']):
        out += [f'{i + 1}. ' + stanza[0].strip()] + \
            ['   ' + line.strip() for line in stanza[1:]]
        if i == 0 and refrain and not h.get('refrain_first'):
            out += [''] + refrain
        out.append('')
    byline = ', '.join(x for x in (h.get('author', ''), h.get('year', '')) if x)
    if byline:
        out.append(byline)
    if h.get('notice'):
        out.append(h['notice'])
    return '\n'.join(out).strip() + '\n'
