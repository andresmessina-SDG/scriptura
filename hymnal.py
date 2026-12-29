"""hymnal.py — the Hymnal's words, and finding a hymn by name.

Public-domain books. Five in English, built by
`tools/hymnal/build_hymnal.py` into `data/hymnal/hymnal.json`:

  * the Open Hymnal Project (words, tune and metre of hymns still sung);
  * Isaac Watts, The Psalms and Hymns (his Psalms of David and three books
    of hymns);
  * John Newton and William Cowper, Olney Hymns (1779);
  * the Evangelical Lutheran Hymn-Book (1927) and The Otterbein Hymnal
    (1892), what they have that the others have not; and six hymns more,
    each from the old book it names.

And in Spanish, built by `tools/hymnal/build_spanish.py` into
`hymnal-es.json` beside it: El Nuevo Himnario Evangélico (1914), and what
Juan B. Cabrera's Himnario of 1878 has that it has not. In Russian, built by
`build_russian.py` into `hymnal-ru.json`: Гусли, Ivan Prokhanov's book (1911).

A hymn is known by its title and, as often, by its first line ("Amazing
grace" is Olney's "Faith's Review and Expectation"), so `search` reads both.
`find` looks further: the season or subject, a passage, the tune, the words.
The English words are as the books print them; the Spanish have the accents
of today, the Russian today's spelling. The window's chrome is translated.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import unicodedata

from i18n import N_, _, book_label

_log = logging.getLogger('scriptura.hymnal')

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA_FILES = tuple(os.path.join(_HERE, 'data', 'hymnal', name)
                    for name in ('hymnal.json', 'hymnal-es.json', 'hymnal-ru.json'))

#: Each book's name as the list and the hymn page show it.
BOOK_NAMES = {
    'openhymnal': N_('Open Hymnal'),
    'watts': N_('Watts, Psalms and Hymns'),
    'olney': N_('Olney Hymns'),
    'lutheran': N_('Evangelical Lutheran Hymn-Book'),
    'otterbein': N_('Otterbein Hymnal'),
    'nuevo': N_('Nuevo Himnario Evangélico'),
    'cabrera': N_('Cabrera, Himnario'),
    'gusli': N_('Prokhanov, Gusli'),
}

#: What the Open Hymnal files its hymns under, and the other books' few more,
#: as the app shows them.
TOPICS = {
    'ADVENT': N_('Advent'), 'ANGELS': N_('Angels'), 'ASCENSION': N_('Ascension'),
    'BAPTISMAL LIFE': N_('Baptismal Life'), 'CATECHISM': N_('Catechism'),
    'CHILDREN': N_('Children and Youth'),
    'CHRISTIAN HOME': N_('Christian Home'), 'CHRISTIAN WARFARE': N_('Christian Warfare'),
    'CHRISTMAS': N_('Christmas'), 'CLOSING SONGS': N_('Closing Songs'),
    'COMMUNION OF SAINTS': N_('Communion of Saints'),
    'CONFESSION/ABSOLUTION': N_('Confession and Absolution'), 'CONFIRMATION': N_('Confirmation'),
    'CONSECRATION': N_('Consecration'), 'CROSS AND COMFORT': N_('Cross and Comfort'),
    'EASTER': N_('Easter'), 'END TIMES': N_('End Times'), 'EPIPHANY': N_('Epiphany'),
    'EVENING': N_('Evening'), 'FUNERAL': N_('Funeral'), 'GOOD FRIDAY': N_('Good Friday'),
    'GOOD THURSDAY': N_('Maundy Thursday'), 'HEAVEN': N_('Heaven'), 'INVITATION': N_('Invitation'),
    'JUSTIFICATION': N_('Justification'), 'LENT': N_('Lent'), 'LIFE': N_('Life'),
    "LORD'S SUPPER": N_('Lord’s Supper'), 'MARRIAGE': N_('Marriage'),
    'MISSIONS': N_('Missions'), 'MORNING': N_('Morning'),
    'NATIONAL PRAYER': N_('National Prayer'), 'NEW OBEDIENCE': N_('New Obedience'),
    'NEW YEAR': N_('New Year'), 'OPENING SONGS': N_('Opening Songs'),
    'PALM SUNDAY': N_('Palm Sunday'), 'PENTECOST': N_('Pentecost'), 'PRAISE': N_('Praise'),
    'PRAYER': N_('Prayer'), 'REDEEMER': N_('Redeemer'), 'REFORMATION': N_('Reformation'),
    'STEWARDSHIP': N_('Stewardship'), 'THANKSGIVING': N_('Thanksgiving'),
    'THE CHURCH': N_('The Church'), "THE LORD'S DAY": N_('The Lord’s Day'),
    'THE MINISTRY': N_('The Ministry'), 'TRANSFIGURATION': N_('Transfiguration'),
    'TRINITY': N_('Trinity'), 'TRUST': N_('Trust'), 'WORD OF GOD': N_('Word of God'),
}


_LEADING_ARTICLE_RE = re.compile(r'^(?:a|an|the) ')
_APOS_RE = re.compile(r"['’‘`]")
_NON_WORD_RE = re.compile(r'[^\w]+')


@functools.cache
def hymns() -> tuple[dict, ...]:
    """Every hymn, in the order the list shows them: by title, ignoring
    case, a leading quote or bracket, and "A", "An" or "The"; a title that
    begins with a number comes last. Empty if the data cannot be read."""
    items: list[dict] = []
    for path in _DATA_FILES:
        try:
            with open(path, encoding='utf-8') as f:
                items += json.load(f)['hymns']
        except (OSError, ValueError):
            _log.exception('could not read %s', path)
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


def language(h: dict) -> str:
    """The language of a hymn's words, as its code."""
    return str(h.get('lang', 'en'))


@functools.cache
def languages() -> tuple[str, ...]:
    """The languages there are hymns in, English first."""
    return tuple(sorted({language(h) for h in hymns()}, key=lambda c: (c != 'en', c)))


def book_name(h: dict) -> str:
    """The book a hymn is from, as the app shows it."""
    return str(_(BOOK_NAMES[h['book']]) if h['book'] in BOOK_NAMES else h.get('source', ''))


def topic_name(h: dict) -> str:
    """The season or subject a hymn stands under; Olney's is the section it
    is in, in the book's own words."""
    topic = h.get('topic', '')
    where = h.get('label', '').split(' · ')
    if not topic and h['book'] == 'olney' and len(where) == 3:
        return str(where[1])
    return str(_(TOPICS[topic]) if topic in TOPICS else topic)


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
    return _named(q) or _nearly_named(q)


def _named(q: str) -> list[dict]:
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
    ranked.sort(key=lambda r: (r[0], r[1]))
    return [h for _r, _i, h in ranked]


def _nearly_named(q: str) -> list[dict]:
    near = _near_names(q)
    return [h for h in hymns() if near & set(h['_by'].split())]


@functools.cache
def _texts() -> dict[str, str]:
    """Each hymn's words, folded, as one line."""
    # the marks most hymns have, taken out first: fold() is slow past ASCII
    plain = str.maketrans({'’': None, '‘': None, '“': ' ', '”': ' ', '—': ' '})
    return {h['id']: f" {fold.__wrapped__(' '.join(_lines(h)).translate(plain))} " for h in hymns()}


def _lines(h: dict) -> list[str]:
    return [line.strip() for part in (*h['stanzas'], h.get('refrain', [])) for line in part]


def find(query: str, place: tuple[str, int, list[int]] | None = None
         ) -> list[tuple[dict, str, str]]:
    """What the Hymnal's own search finds: first all that `search` does,
    then the hymns of a season or subject ("Christmas"), those that rest on
    `place` (the passage the query names, if it does: book, chapter,
    verses), those sung to a tune ("Nicaea"), those with the query in their
    words, and those with each of its words somewhere ("newton grace"). Each
    comes with why it was found: '' for its title, first line or author, or
    'topic', 'place', 'tune' or 'words', and the text that says so."""
    q = fold(query)
    out = [(h, '', '') for h in (_named(q) if q else hymns())]
    if len(q) < 3:
        return out or [(h, '', '') for h in _nearly_named(q)]
    seen = {h['id'] for h, _why, _text in out}
    *whole, last = q.split()
    q_sp, words = ' ' + q, [*(f' {w} ' for w in whole), ' ' + last]
    more: list[tuple[int, dict, str, str]] = []
    for h in hymns():
        if h['id'] in seen:
            continue
        topic, tune = topic_name(h), h.get('tune', '')
        ref = _rests_on(h, place)
        if q_sp in f' {fold(topic)} {fold(h.get("topic", ""))}':
            more.append((0, h, 'topic', topic))
        elif ref:
            more.append((1, h, 'place', ref))
        elif q_sp in ' ' + fold(tune):
            more.append((2, h, 'tune', tune))
        elif q_sp in _texts()[h['id']]:
            more.append((3, h, 'words', _line_with(h, q_sp)))
        elif len(words) > 1:
            named = f" {h['_title']} {h['_first']} {h['_by']} {fold(topic)} {fold(tune)} "
            left = [w for w in words if w not in named]
            if not left:
                more.append((4, h, '', ''))
            elif all(w in _texts()[h['id']] for w in left):
                more.append((5, h, 'words', _line_with(h, left[0])))
    more.sort(key=lambda m: m[0])
    out += [m[1:] for m in more]
    return out or [(h, '', '') for h in _nearly_named(q)]


def _rests_on(h: dict, place: tuple[str, int, list[int]] | None) -> str:
    """The hymn's reference that holds `place`, as text, or ''. It goes by
    the number the reference is shown with: the Psalm 23 of the Russian hymns
    is the 22nd, and that is what their reader asks for."""
    if place is None:
        return ''
    book, chapter, verses = place
    for ref in h.get('refs', ()):
        # "Rom 8:35–39"
        shown = [int(n) for n in re.findall(r'\d+', ref['label'].rsplit(' ', 1)[-1])]
        if (ref['book'], shown[0]) != (book, chapter):
            continue
        first, last = (shown[1], shown[-1]) if len(shown) > 1 else (0, 0)
        if not verses or not first or any(first <= v <= last for v in verses):
            return ref_text(ref)
    return ''


def _line_with(h: dict, words: str) -> str:
    """The line of the hymn that has `words`, or the two they run over."""
    lines = _lines(h)
    for some in (lines, [f'{a} {b}' for a, b in zip(lines, lines[1:])]):
        for line in some:
            if words in f' {fold(line)} ':
                return line
    return ''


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


def ref_text(ref: dict) -> str:
    """A hymn's reference in the reader's language; one psalm is a Psalm,
    not the book of them."""
    name = _('Psalm') if ref['book'] == 'Psalms' else book_label(ref['book'])
    return f"{name} {ref['label'].rsplit(' ', 1)[-1]}"


@functools.cache
def _melodies() -> dict:
    try:
        with open(os.path.join(_HERE, 'data', 'hymnal', 'melodies.json'), encoding='utf-8') as f:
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
    """How far each line of each stanza is set in, 0, 1 or 2. Olney and the
    two later hymnals print their own. The Open Hymnal and Watts print none, and there a line is set in to show
    the rhyme: every other line of a four where the alternate lines rhyme,
    none where they rhyme in couplets. All the stanzas of a hymn agree."""
    stanzas = h['stanzas']
    if h['book'] not in ('openhymnal', 'watts'):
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


def plain_text(h: dict, credit: str = '') -> str:
    """The hymn as plain text, for the clipboard: title, the words with a
    blank line between stanzas, the refrain once after the first (or before
    it, where it is sung first), `credit` (or the author and year), and the
    notice the hymn must carry when it has one."""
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
    byline = credit or ', '.join(x for x in (h.get('author', ''), h.get('year', '')) if x)
    if byline:
        out.append(byline)
    if h.get('notice'):
        out.append(h['notice'])
    return '\n'.join(out).strip() + '\n'
