"""Finding a dictionary's articles, and making their text ready to show.

A dictionary's headings are read from its own index file: SWORD's walk reads
every entry's text to list them (5 s for Webster's), the index alone takes
40 ms. They stand in byte order, so a word is found in a few probes and
nothing is kept in memory.

`find` answers a word the way a reader means it. "David's" is David, a
heading "EGYPT, EGYPTIAN" answers either name, "Pharisee" reaches
"PHARISEES", and a name that heads several articles gives them all: Smith's
has two under ADAM, the first of them a city.

`prepare` turns one article's markup into text whose references and "See"
notes can be pressed. No widgets here.
"""
from __future__ import annotations

import bisect
import glob
import logging
import mmap
import os
import re
import struct
import threading
from typing import Any, NamedTuple

import Sword

import crossref_sources
import dictionary_lookup
import sword_bridge
import word_links

_log = logging.getLogger(__name__)


# ── Headings, straight from the index file ──────────────────────────────────

class _Headings:
    """A dictionary's headings, in the order SWORD walks them. An index
    record is an offset into the .dat file and a length: 4 + 2 bytes in the
    rawLD form, 4 + 4 in the others."""

    def __init__(self, stem: str, step: int):
        self._step = step
        with open(stem + '.idx', 'rb') as f:
            self._idx = f.read()
        with open(stem + '.dat', 'rb') as f:
            self._dat = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)

    def __len__(self) -> int:
        return len(self._idx) // self._step

    def _bytes(self, i: int) -> bytes:
        at = struct.unpack_from('<I', self._idx, i * self._step)[0]
        end = self._dat.find(b'\n', at, at + 1000)
        return self._dat[at:end if end >= 0 else at].rstrip(b'\r\\')

    def __getitem__(self, i: int) -> str:
        return self._bytes(i).decode('utf-8', 'replace').strip()

    def at(self, text: str) -> int:
        """Where `text` stands, or would stand."""
        return bisect.bisect_left(range(len(self)), text.encode(),
                                  key=self._bytes)


#: name -> (the files read, headings, {name: headings that join it to others})
_open: dict[str, tuple[Any, _Headings, dict[str, list[str]]]] = {}
_lock = threading.Lock()
#: The largest Bible dictionary has 5,900 headings, Webster's 114,712 and
#: Wikcionario 1,006,382. The general ones join no names, and their "see …"
#: is about words: "Him: see Hem".
_GENERAL_FROM = 50_000
_JOIN_RE = re.compile(r', OR |, OU |,\s+| / | OR | OU ')
_NUMBER_RE = re.compile(r'\((\d+)\)$')
_PAREN_RE = re.compile(r'\s*\(([^()]*)\)\s*$')


def _joined(headings: _Headings, every: bool) -> dict[str, list[str]]:
    """The names a heading joins: "EGYPT, EGYPTIAN", "SINAI, OR SINA",
    "MIZPAH (MIZPEH)". Only where every part is one word, for the other
    commas turn a title round: "HUNDRED, TOWER OF THE". So do some of these
    ("MARK, JOHN"), so after a bare comma a second name must be a form of
    the first, unless `every`: Westphal's joins synonyms so."""
    out: dict[str, list[str]] = {}
    if len(headings) > _GENERAL_FROM:
        return out
    for i in range(len(headings)):
        key = headings[i]
        paren = _PAREN_RE.search(key)
        parts = _JOIN_RE.split(_PAREN_RE.sub('', key))
        if paren:
            parts += _JOIN_RE.split(re.sub(r'^(?:OR|OU) ', '', paren.group(1)))
        parts = [p.strip() for p in parts]
        if len(parts) < 2 or any(not p or ' ' in p for p in parts):
            continue
        same = every or paren or not re.search(r',(?! OR )', key)
        for p in parts:
            if (same or p == parts[0]
                    or any(p != q and p[:3] == q[:3] for q in parts)):
                kept = out.setdefault(p, [])
                if key not in kept:
                    kept.append(key)
    return out


def _headings(name: str) -> tuple[_Headings, dict[str, list[str]]] | None:
    folder = sword_bridge.module_data_path(name)
    stems = [p[:-4] for p in glob.glob(os.path.join(glob.escape(folder), '*.idx'))
             if os.path.exists(p[:-4] + '.dat')] if folder else []
    if len(stems) != 1:
        return None
    stem = stems[0]
    try:
        st = os.stat(stem + '.idx')
        sign = (stem, st.st_mtime_ns, st.st_size)
        with _lock:
            kept = _open.get(name)
            if kept is None or kept[0] != sign:
                raw = 'rawld' in folder.lower().split(os.sep) and \
                    not os.path.exists(stem + '.zdt')
                headings = _Headings(stem, 6 if raw else 8)
                kept = _open[name] = (sign, headings, _joined(
                    headings, sword_bridge.module_language(name) == 'fr'))
    except (OSError, ValueError):
        _log.exception('no headings read from %s', name)
        return None
    return kept[1], kept[2]


def headings(name: str) -> _Headings | None:
    """Every heading of a dictionary, in its own order, or None."""
    kept = _headings(name)
    return kept[0] if kept else None


def _same_name(kept, name: str) -> list[str]:
    """The headings filed under one name: itself, itself numbered or
    qualified ("ÉGYPTE (2)", "PHILIPPES (VILLE)"), then those joining it to
    other names."""
    table, joined = kept
    out: list[str] = []
    i = table.at(name)
    while i < len(table):
        key = table[i]
        if key != name and not (key.startswith(name + ' (')
                                and key.endswith(')')):
            break
        if key not in out:
            out.append(key)
        i += 1

    def order(key):
        number = _NUMBER_RE.search(key)
        return (0 if key == name else 1 if number else 2,
                int(number.group(1)) if number else 0)
    out.sort(key=order)
    # "EPHRAIM, MOUNT" is not wanted beside EPHRAIM; "EGYPT, EGYPTIAN" is
    # where Egypt is.
    return out or list(joined.get(name, ()))


def _titles(kept, name: str) -> list[str]:
    """The headings that turn a title round this name: "PAUL, THE APOSTLE",
    "ROMANS, EPISTLE TO THE". Tyndale's has Paul and Peter nowhere else."""
    table = kept[0]
    if len(table) > _GENERAL_FROM:
        return []
    i, out = table.at(name + ', '), []
    while i < len(table) and table[i].startswith(name + ', '):
        out.append(table[i])
        i += 1
    return list(dict.fromkeys(out))


def heading_for(name: str, text: str) -> str:
    """The heading a dictionary's own "see …" means, or ''."""
    kept = _headings(name)
    if kept is None:
        return ''
    text = ' '.join(text.split()).strip(' .;,').upper()
    for form in (text, re.sub(r'\s*\([^()]*\)', '', text)):
        found = _same_name(kept, form) if form else []
        if found:
            return found[0]
    return ''


# ── Entries ─────────────────────────────────────────────────────────────────

class Article(NamedTuple):
    module: str
    key: str
    nth: int            # which of those filed under the same heading
    raw: str
    via: str = ''       # the heading whose "see …" led here


def entries_under(name: str, key: str) -> list[str]:
    """The raw text of every entry filed under `key`, in order."""
    with sword_bridge._lock:
        # Fresh, as lookup_dict_entry does: a failed set spoils the
        # shared module's key for every later lookup.
        try:
            manager = Sword.SWMgr()   # held: the module dies with it
        except Exception:
            _log.exception('SWMgr init failed in entries_under for %s', name)
            return []
        mod = manager.getModule(name)
        if mod is None:
            return []
        # The key reads back empty until the entry has been read once, so
        # read first and check after; a key it does not hold lands on a
        # neighbour, which the check turns away.
        mod.setKeyText(key)
        mod.getRawEntry()
        want = key.strip()
        if str(mod.getKeyText()).strip() != want:
            return []
        # Under a repeated key the set lands on any one of them: step back
        # to the first, then forward.
        for _ in range(50):
            mod.decrement()
            if sword_bridge._walk_ended(mod.popError()):
                mod.setPosition(Sword.SW_POSITION(1))
                mod.getRawEntry()
                break
            mod.getRawEntry()
            if str(mod.getKeyText()).strip() != want:
                mod.increment()
                break
        out = []
        for _ in range(50):
            raw = str(mod.getRawEntry())
            if str(mod.getKeyText()).strip() != want:
                break
            out.append(raw)
            mod.increment()
            if sword_bridge._walk_ended(mod.popError()):
                break
        return out


def linked(name: str, ref: tuple[str, int, int], strongs,
           word: str) -> Found | None:
    """The article a dictionary's own word links name for this word in this
    verse, which no spelling can: see word_links."""
    key = word_links.key_for(name, *ref, strongs, word)
    found = at_heading(name, key) if key else []
    return Found(found, True) if found else None


def names(key: str) -> list[str]:
    """A heading, then the names it joins: "EGYPT, EGYPTIAN", "EGYPT"…"""
    parts = [p.strip() for p in _JOIN_RE.split(_PAREN_RE.sub('', key))]
    return list(dict.fromkeys(
        [key] + ([] if any(' ' in p for p in parts) else parts)))


def at_heading(name: str, key: str, place: tuple[str, int] | None=None,
               follow: bool=True) -> list[Article]:
    """The articles under one heading, in the order `find` gives them. One
    that only sends the reader on is followed to where it sends."""
    found = [Article(name, key, n, raw)
             for n, raw in enumerate(entries_under(name, key)) if raw.strip()]
    return _ordered(_followed(found), place) if follow else found


def _followed(articles: list[Article]) -> list[Article]:
    table = headings(articles[0].module) if articles else None
    if table is not None and len(table) > _GENERAL_FROM:
        return articles
    out: list[Article] = []
    seen = {(a.key, a.nth) for a in articles}
    for a in articles:
        said, target = _pointer(a)
        if target is None:
            out.append(a)
            continue
        if said:
            out.append(a)       # it has a word of its own to say as well
        for _hop in range(3):
            further = at_heading(a.module, target, follow=False)
            on = _pointer(further[0])[1] if len(further) == 1 else None
            if on is None or on in (target, a.key):
                break
            target = on
        new = [f._replace(via=a.key) for f in further
               if (f.key, f.nth) not in seen]
        if not further and not said:
            out.append(a)
        seen.update((f.key, f.nth) for f in new)
        out += new
    return out


_POINTER_WORDS = re.compile(
    r'\b(?:see|also|under|same|as|the|voir|et|and|aussi|v|or|ou)\b', re.I)
_POINTER_SAID_MAX = 60


def _pointer(a: Article) -> tuple[str, str | None]:
    """(what the entry says of its own, the one heading it sends to)."""
    if len(a.raw) > 700:
        return a.raw, None
    text, links = prepare(a)
    if len(links) != 1 or links[0][0] != 'entry' or links[0][1] == a.key:
        return text, None
    text = re.sub(f'{LINK_OPEN}.*?{LINK_CLOSE}', ' ', text, flags=re.S)
    text = _POINTER_WORDS.sub(' ', sword_bridge.plain_text(text))
    said = ' '.join(re.sub(r'[\W_]+', ' ', text).split())
    if len(said) > _POINTER_SAID_MAX:
        return said, None
    return said, links[0][1]


class Found(NamedTuple):
    articles: list[Article]
    exact: bool         # the word as written, not a guess at its stem


def _forms(word: str, lang: str) -> tuple[list[str], list[str]]:
    """The names to look for, upper case as the headings are: (as written,
    guessed)."""
    word = word.strip().replace('’', "'")
    exact = [word]
    if lang not in ('es', 'ru', 'fr') and "'" in word:
        # "David's", "Jesus'"
        exact.append(re.sub(r"'s?$", '', word, flags=re.I))
    base = exact[-1]
    extra = dictionary_lookup._dict_candidate_tiers(base, lang or None)[1]
    if lang in ('', 'en') and len(base) > 3 and base[-1:].lower() != 's':
        # A people is filed in the plural: PHARISEES, HITTITES.
        (exact if base[:1].isupper() else extra).append(base + 's')

    def names(forms):
        return list(dict.fromkeys(f.upper() for f in forms))
    exact = names(exact)
    return exact, [f for f in names(extra) if f not in exact]


def find(name: str, word: str,
         place: tuple[str, int] | None = None) -> Found | None:
    """Every article a dictionary files under `word`, or None. The one that
    cites `place`, the chapter being read, comes first, then the longest:
    a name shared by several people opens on the one the reader is likely to
    be reading of."""
    lang = sword_bridge.module_language(name)
    kept = _headings(name)
    if kept is None:
        raw, exact = dictionary_lookup.lookup_dict_entry(name, word)
        return Found([Article(name, word, 0, raw)], exact) if raw else None
    written, guessed = _forms(word, lang)
    titled = written if word[:1].isupper() else []
    old = (old_spanish_names(word) if lang == 'es' and word[:1].isupper()
           else [])
    for exact, forms, look in (
            (True, written, _same_name), (True, titled, _titles),
            (False, guessed, _same_name), (False, old, _same_name)):
        for form in forms:
            found = [Article(name, key, n, raw)
                     for key in look(kept, form.upper())
                     for n, raw in enumerate(entries_under(name, key))
                     if raw.strip()
                     and not (forms is old and _COMMON_WORD_RE.match(raw))]
            if found:
                return Found(_ordered(_followed(found), place), exact)
    return None


def _ordered(articles: list[Article],
             place: tuple[str, int] | None) -> list[Article]:
    if len(articles) < 2 or any(_NUMBER_RE.search(a.key) for a in articles):
        return articles         # the parts of one article, in their order
    import verse_articles
    cites = {a: bool(place) and any(
        (b, c) == place for b, c, _v in verse_articles.cited_verses(a.raw))
        for a in articles}
    return sorted(articles, key=lambda a: (not cites[a], -len(a.raw)))


# The Reina-Valera of 1909 spells names the old way: Ephraim, Sichêm,
# Mardochêo. Each rule is the spelling reform it names; the accents the
# modern form takes are tried in turn, and only a heading answers.
_OLD_SPANISH = (
    (r'ph', 'f'), (r'th', 't'), (r'ch(?=[eiéíêî])', 'qu'),
    (r'ch(?=[aouáóúâôûrl]|$)', 'c'), (r'([bcdfgmnpstz])\1', r'\1'),
    (r'^y(?=[^aeiou])', 'i'), (r'^z(?=[eiéíêî])', 'c'), (r'm$', 'n'),
)
#: An old name respelled can land on a common word: Uzzi on the gun, Thare on
#: a sauce. Wikcionario opens those with their part of speech.
_COMMON_WORD_RE = re.compile(r'\s*<b>(?!Sustantivo propio)')
_CIRCUMFLEX = str.maketrans('âêîôû', 'áéíóú')


def old_spanish_names(word: str) -> list[str]:
    old = word.lower().translate(_CIRCUMFLEX)
    forms = [old]
    for rule, new in _OLD_SPANISH:
        for form in list(forms):
            changed = re.sub(rule, new, form)
            if changed not in forms:
                forms.append(changed)
    out: list[str] = []
    for form in reversed(forms):        # the most changed first
        plain = dictionary_lookup._strip_accents(form)
        out += [form, plain]
        out += [plain[:i] + accented + plain[i + 1:]
                for i, c in enumerate(plain)
                if (accented := dict(zip('aeiou', 'áéíóú')).get(c))]
    return [f for f in dict.fromkeys(out) if f != word.lower()]


# ── Text ────────────────────────────────────────────────────────────────────

#: Around each link's words, in private-use characters: they pass through the
#: markup conversion, and the view takes them out as it tags the links.
LINK_OPEN, LINK_CLOSE = '\ue010', '\ue011'

#: ('ref', (book, chapter, verse)) in the app's numbering, or
#: ('entry', heading) in the same dictionary.
Link = tuple[str, Any]

#: Westphal's module prints this under each of its 5,536 articles.
_CREDIT_RE = re.compile(
    r'(?:<lb\s*/>|\s)*<hi rend="sub">\s*Source:\s*http://[^<]*</hi>')
_NO_PRONUNCIATION = re.compile(r'\s*<pron>\s*\(\s*\?\s*\)\s*</pron>')
_EMPTY_PAREN = re.compile(r'\s*\(\s*\)')
_EMPTY_TERM = re.compile(r'(?:,|\bSee)?\s*<term>\s*</term>')
_REND_RE = re.compile(
    r'<(\w+)\b[^>]*\brend="(italic|bold)"[^>]*>(.*?)</\1>', re.S)
_LB_RE = re.compile(r'<lb\s*/?>')
_LINE_START = re.compile(r'(<p\b[^>]*>|</p>|<br\s*/?>)\s+')
_LIST_RE = re.compile(r'<(/?)(ol|ul|li)\b[^>]*>', re.I)
_ITEM_PARA_RE = re.compile(r'(<li\b[^>]*>)\s*<p\b[^>]*>|</p>\s*(?=</li>)', re.I)
_TERM_RE = re.compile(r'<term>([^<]*[^\W\d_][^<]*)</term>')
_ENTRY_REF_RE = re.compile(
    r'<ref\b[^>]*?\btarget="(?:[^":]+:)?([^"]+)"[^>]*>(.*?)</ref>', re.S)
_GLOSS_RE = re.compile(
    r'<reference\b(?=[^>]*type="x-glosslink")[^>]*?osisRef="[^":]+:([^"]+)"'
    r'[^>]*>(.*?)</reference>', re.S)
_CODE_RE = re.compile(r'_(\d+)_')
_SEE_ITALIC_RE = re.compile(r'<i>\s*See(?: also)?\s*</i>([^<]*)')
_VOIR_RE = re.compile(r'\bVoir\s+([^.<>;()]{2,150})')


def _lists(raw: str) -> str:
    """Numbers and bullets for a list, each item on a line of its own.
    Smith's tells same-named people apart by them, in 775 articles, and
    they were dropped."""
    if '<li' not in raw.lower():
        return raw
    raw = _ITEM_PARA_RE.sub(r'\1', raw)
    count: list[int] = []

    def mark(m):
        close, tag = m.group(1), m.group(2).lower()
        if tag != 'li':
            if not close:
                count.append(0 if tag == 'ol' else -1)
            elif count:
                count.pop()
            return '' if not close else '<br/>'
        if close:
            return ''
        if count and count[-1] >= 0:
            count[-1] += 1
            return f'<br/>{count[-1]}. '
        return '<br/>• '
    return re.sub(r'(<br/>)\s*(?=<br/>)', '', _LIST_RE.sub(mark, raw))


def _clean(raw: str) -> str:
    raw = raw.replace('\ufffd', '')
    raw = _CREDIT_RE.sub('', raw)
    raw = _NO_PRONUNCIATION.sub('', raw)
    raw = _EMPTY_PAREN.sub('', _EMPTY_TERM.sub('', raw))
    raw = _LB_RE.sub('<br/>', raw)
    raw = _LINE_START.sub(r'\1', raw)
    raw = _REND_RE.sub(
        lambda m: '<{0}>{1}</{0}>'.format(m.group(2)[0], m.group(3)), raw)
    return _lists(raw)


def _title(key: str) -> str:
    return crossref_sources._article_title(key)


def _named(module: str, text: str, separators: str) -> list[tuple[int, int, str]]:
    """The headings a plain "See …" names, as spans of `text`: the longest
    reading of each part that is a heading, "Casluhim, Casluhites" before
    "Casluhim"."""
    out = []
    at = 0
    for part in re.split(f'([{separators}])', text):
        if part not in tuple(separators):
            pieces = [(0, part)] + [(m.start(), m.group())
                                    for m in re.finditer(r'[^,]+', part)]
            for begin, words in pieces:
                key = heading_for(module, words)
                if key:
                    start = at + begin + len(words) - len(words.lstrip())
                    out.append((start, start + len(words.strip(' .')), key))
                    if words == part:
                        break
        at += len(part)
    return out


def prepare(a: Article) -> tuple[str, list[Link]]:
    """An article's markup with its links marked, and what each one opens,
    in the order they stand."""
    import verse_articles
    raw = _clean(a.raw)
    marks: list[tuple[int, int, str, Link]] = []

    def entry(start, end, shown, key):
        if key and key != a.key:
            marks.append((start, end, shown, ('entry', key)))

    for m, refs in verse_articles.osis_refs(raw):
        if refs:
            marks.append((m.start(), m.end(), m.group(2), ('ref', refs[0])))
    for m in verse_articles._SCRIP_REF.finditer(raw):
        passage = verse_articles._PASSAGE.search(m.group(1))
        if passage or '<' in m.group(2):
            refs = crossref_sources._parse_cross_ref_text(
                passage.group(1) if passage
                else sword_bridge.plain_text(m.group(2)))
            if refs:
                marks.append((m.start(), m.end(), m.group(2),
                              ('ref', refs[0][:3])))
            continue
        for start, end, osis in crossref_sources.find_refs(m.group(2)):
            ref = sword_bridge.parse_osis_ref(osis)
            if ref:
                marks.append((m.start(2) + start, m.start(2) + end,
                              m.group(2)[start:end], ('ref', ref)))
    for m in _GLOSS_RE.finditer(raw):
        key = _CODE_RE.sub(lambda c: chr(int(c.group(1))), m.group(1))
        entry(m.start(), m.end(), m.group(2), heading_for(a.module, key))
    for m in _ENTRY_REF_RE.finditer(raw):
        if 'osisRef' not in m.group(0).split('>', 1)[0]:
            key = _CODE_RE.sub(lambda c: chr(int(c.group(1))), m.group(1))
            entry(m.start(), m.end(), _title(m.group(2)),
                  heading_for(a.module, key))
    for m in _TERM_RE.finditer(raw):
        entry(m.start(), m.end(), _title(m.group(1)),
              heading_for(a.module, m.group(1)))
    for pattern, separators in ((_SEE_ITALIC_RE, ';.'), (_VOIR_RE, ',')):
        for m in pattern.finditer(raw):
            for start, end, key in _named(a.module, m.group(1), separators):
                entry(m.start(1) + start, m.start(1) + end,
                      m.group(1)[start:end], key)
    out, links, at = [], [], 0
    for start, end, shown, link in sorted(marks, key=lambda x: (x[0], -x[1])):
        if start < at:
            continue
        out += [raw[at:start], LINK_OPEN, shown, LINK_CLOSE]
        links.append(link)
        at = end
    return ''.join(out) + raw[at:], links
