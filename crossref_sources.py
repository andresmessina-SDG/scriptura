"""Where a verse's cross-references come from: the Treasury of Scripture
Knowledge, Thompson's chains, and the dictionaries that cite it.
"""

import re
import threading
from collections.abc import Iterable, Sequence
from typing import Any

import Sword

import dictionary_lookup
import sword_bridge

_DEFAULT_MGR = sword_bridge.mgr


_CROSS_REF_ABBREVS = {
    # OT
    'ge': 'Genesis', 'gen': 'Genesis',
    'ex': 'Exodus', 'exo': 'Exodus', 'exod': 'Exodus',
    'le': 'Leviticus', 'lev': 'Leviticus',
    'nu': 'Numbers', 'num': 'Numbers',
    'de': 'Deuteronomy', 'deu': 'Deuteronomy', 'deut': 'Deuteronomy',
    'jos': 'Joshua', 'josh': 'Joshua',
    'jud': 'Judges', 'judg': 'Judges', 'jg': 'Judges',
    'ru': 'Ruth', 'rut': 'Ruth',
    '1sa': '1 Samuel', '1sam': '1 Samuel',
    '2sa': '2 Samuel', '2sam': '2 Samuel',
    '1ki': '1 Kings', '1kin': '1 Kings', '1kgs': '1 Kings',
    '2ki': '2 Kings', '2kin': '2 Kings', '2kgs': '2 Kings',
    '1ch': '1 Chronicles', '1chr': '1 Chronicles', '1chron': '1 Chronicles',
    '2ch': '2 Chronicles', '2chr': '2 Chronicles', '2chron': '2 Chronicles',
    'ezr': 'Ezra',
    'ne': 'Nehemiah', 'neh': 'Nehemiah',
    'es': 'Esther', 'est': 'Esther', 'esth': 'Esther',
    'job': 'Job',
    'ps': 'Psalms', 'psa': 'Psalms', 'pss': 'Psalms',
    'pr': 'Proverbs', 'pro': 'Proverbs', 'prov': 'Proverbs',
    'ec': 'Ecclesiastes', 'ecc': 'Ecclesiastes', 'eccl': 'Ecclesiastes',
    'so': 'Song of Solomon', 'sos': 'Song of Solomon', 'sg': 'Song of Solomon',
    'song': 'Song of Solomon', 'sol': 'Song of Solomon',
    'isa': 'Isaiah', 'is': 'Isaiah',
    'jer': 'Jeremiah',
    'la': 'Lamentations', 'lam': 'Lamentations',
    'eze': 'Ezekiel', 'ezek': 'Ezekiel',
    'da': 'Daniel', 'dan': 'Daniel',
    'ho': 'Hosea', 'hos': 'Hosea',
    'joe': 'Joel', 'jl': 'Joel',
    'am': 'Amos', 'amo': 'Amos',
    'ob': 'Obadiah', 'oba': 'Obadiah',
    'jon': 'Jonah',
    'mic': 'Micah',
    'na': 'Nahum', 'nah': 'Nahum',
    'hab': 'Habakkuk',
    'zep': 'Zephaniah', 'zeph': 'Zephaniah',
    'hag': 'Haggai',
    'zec': 'Zechariah', 'zech': 'Zechariah',
    'mal': 'Malachi',
    # NT
    'mt': 'Matthew', 'mat': 'Matthew', 'matt': 'Matthew',
    'mr': 'Mark', 'mar': 'Mark', 'mk': 'Mark',
    'lu': 'Luke', 'luk': 'Luke', 'lk': 'Luke',
    'joh': 'John', 'jn': 'John',
    'ac': 'Acts', 'act': 'Acts',
    'ro': 'Romans', 'rom': 'Romans',
    '1co': '1 Corinthians', '1cor': '1 Corinthians',
    '2co': '2 Corinthians', '2cor': '2 Corinthians',
    'ga': 'Galatians', 'gal': 'Galatians',
    'eph': 'Ephesians',
    'php': 'Philippians', 'phi': 'Philippians', 'phil': 'Philippians',
    'col': 'Colossians',
    '1th': '1 Thessalonians', '1the': '1 Thessalonians', '1thes': '1 Thessalonians',
    '2th': '2 Thessalonians', '2the': '2 Thessalonians', '2thes': '2 Thessalonians',
    '1ti': '1 Timothy', '1tim': '1 Timothy',
    '2ti': '2 Timothy', '2tim': '2 Timothy',
    'tit': 'Titus',
    'phm': 'Philemon', 'phlm': 'Philemon',
    'heb': 'Hebrews',
    'jas': 'James', 'jam': 'James',
    '1pe': '1 Peter', '1pet': '1 Peter',
    '2pe': '2 Peter', '2pet': '2 Peter',
    '1jo': '1 John', '1jn': '1 John',
    '2jo': '2 John', '2jn': '2 John',
    '3jo': '3 John', '3jn': '3 John',
    'jude': 'Jude',
    're': 'Revelation', 'rev': 'Revelation',
}


def _parse_cross_ref_text(text: str) -> list[Any]:
    """Parse TSK-style text (e.g. 'Ge 1:2; Ps 33:6; 136:5; 1Jn 5:7-8') into
    a list of (book, chapter, verse, label) tuples."""
    refs = []
    current_book = None
    current_chapter = 0
    current_abbrev = ''

    def _emit_tail(tail: str, book: str, chapter: int, abbrev: str,
                   start_v: int) -> None:
        """Parse a reference tail for ranges ('-8'/'–8') and comma extras (', 5, 8')."""
        # Hyphen/en-dash range immediately after the main verse: '-8' → emit v+1..8
        range_m = re.match(r'^\s*[-–]\s*(\d+)', tail)
        if range_m:
            try:
                end_v = int(range_m.group(1))
                # Cap to prevent runaway emit on e.g. "Ps 119:1-176"
                for vv in range(start_v + 1, min(end_v + 1, start_v + 200)):
                    refs.append((book, chapter, vv, f'{abbrev} {chapter}:{vv}'))
            except ValueError:
                pass
            tail = tail[range_m.end():]
        # Additional verses: ", 5, 8" (the (?!:) lookahead avoids consuming chapter starts)
        for extra in re.findall(r',\s*(\d+)(?!:)', tail):
            refs.append((book, chapter, int(extra), f'{abbrev} {chapter}:{extra}'))

    for seg in re.split(r';', text):
        seg = seg.strip().strip('.')
        if not seg:
            continue

        # Full reference: "Ge 1:1", "1Co 3:16", "Song 1:1"
        m = re.match(r'^((?:\d\s*)?[A-Za-z]+\.?)\s+(\d+):(\d+)(.*)', seg)
        if m:
            raw = m.group(1).rstrip('.')
            key = raw.replace(' ', '').lower()
            book_full = _CROSS_REF_ABBREVS.get(key)
            if book_full:
                current_book = book_full
                current_chapter = int(m.group(2))
                current_abbrev = raw
                v = int(m.group(3))
                refs.append((book_full, current_chapter, v,
                             f'{raw} {current_chapter}:{v}'))
                _emit_tail(m.group(4), book_full, current_chapter, raw, v)
            continue

        if not current_book:
            continue

        # Same-book new chapter: "136:5"
        m2 = re.match(r'^(\d+):(\d+)(.*)', seg)
        if m2:
            current_chapter = int(m2.group(1))
            v = int(m2.group(2))
            refs.append((current_book, current_chapter, v,
                         f'{current_abbrev} {current_chapter}:{v}'))
            _emit_tail(m2.group(3), current_book, current_chapter, current_abbrev, v)
            continue

        # Bare verse numbers: same book and chapter
        for v_str in re.findall(r'\b(\d+)\b', seg):
            refs.append((current_book, current_chapter, int(v_str),
                         f'{current_abbrev} {current_chapter}:{v_str}'))

    return refs


# One printed reference: a book, or none when it carries on in the last book
# named, then "4", "4:5", "4.5", "4:5-7" or "4:5,6,9". A number that opens a
# book's name ("5:7,8 1Pe 1:23") is not taken as a chapter or a verse.
_PRINTED_REF = re.compile(
    r'(?:((?:[1-3] ?)?[^\W\d_]+)\.?\s*)?(?<![\d:.])(\d+)(?![^\W_])'
    r'(?:[:.]\s?(\d+)(?:\s*[-–]\s*\d+(?:[:.]\d+)?'
    r'|\s*,\s*\d+(?![^\W_]|[:.]\d))*'
    r'|\s*[-–]\s*\d+(?![^\W_]|[:.]\d))?')
_FULL_NAMES = {book.replace(' ', '').lower(): book
               for book in sword_bridge._ALL_BOOKS}
# Short forms that only the commentaries print.
_COMMENTARY_ABBREVS = {
    'he': 'Hebrews', 'ti': 'Titus',
    '1joh': '1 John', '2joh': '2 John', '3joh': '3 John',
    'psalm': 'Psalms', 'jdg': 'Judges', 'jde': 'Jude', 'plm': 'Philemon',
    'zac': 'Zechariah',
}
_OSIS_OF = {book: osis for osis, book in sword_bridge._OSIS_BOOKS.items()}
_ONE_CHAPTER = frozenset({'Obadiah', 'Philemon', '2 John', '3 John', 'Jude'})


def _printed_book(name: str) -> str | None:
    key = name.replace(' ', '').lower()
    # Barnes doubles the last letter of some: 1Timm, Gall, Romm, Hoss.
    for k in (key, key[:-1] if key[-1:] == key[-2:-1] else ''):
        book = (_CROSS_REF_ABBREVS.get(k) or _COMMENTARY_ABBREVS.get(k)
                or _FULL_NAMES.get(k))
        if book:
            return book
    return None


def find_refs(text: str, place: tuple[str, int] | None = None,
              ) -> list[tuple[int, int, str]]:
    """Where `text` prints a reference: (start, end, OSIS reference). A range
    or a list of verses is one reference, to its first verse. `place` is the
    book and chapter `text` comments on: until it names another, "4:5" is in
    that book and "7" is a verse of that chapter."""
    out: list[tuple[int, int, str]] = []
    book, here = place if place and place[0] in _OSIS_OF else (None, 0)
    for m in _PRINTED_REF.finditer(text):
        name, chapter, verse = m.groups()
        if name:
            book, here = _printed_book(name), 0
        elif verse is not None:
            here = 0
        elif here and not text[m.end():].lstrip()[:1].isalpha():
            chapter, verse = str(here), chapter
        else:
            continue           # a lone number: nothing says what it counts
        if book is None:
            continue
        if verse is None:
            chapter, verse = (('1', chapter) if book in _ONE_CHAPTER
                              else (chapter, '1'))
        out.append((m.start(), m.end(), f'{_OSIS_OF[book]}.{chapter}.{verse}'))
    return out


# "Exo.20.8" (Clarke), "Scofield:2Sa 7:16", "Romans.10.2" (Luther) and
# "Bible:Deut.28": a link's target that is not quite an OSIS reference.
_LOOSE_TARGET = re.compile(
    r'(?:\w+:)?\s*([1-3]?\s?[^\W\d_]+)[.\s]+(\d+)(?:[.:](\d+))?')


def link_target(osis: str) -> str:
    """A module's own link target as an OSIS reference to one verse, or ''
    when it names no place in the 66 books."""
    if sword_bridge.parse_osis_ref(osis):
        return osis
    m = _LOOSE_TARGET.match(osis)
    if not m:
        return ''
    name, chapter, verse = m.groups()
    book = sword_bridge._OSIS_BOOKS.get(name) or _printed_book(name)
    return f'{_OSIS_OF[book]}.{chapter}.{verse or 1}' if book else ''


# Programs made the links in Matthew Henry and in Jamieson, Fausset and Brown,
# and misread some: "v. 11" in the notes on Proverbs 6 opened Psalm 6:11, the
# "2" of "1Co 10:1, 2" 2 Corinthians, and "in Dan. 30 And this thing"
# (1 Kings 12:29-30) a chapter of Daniel. The words of the page say which.
_LINK = re.compile(
    r'(<reference\b[^>]*?\bosisRef=")([^"]*)("[^>]*>)([^<]*)</reference>')
_VERSE_TEXT = re.compile(r'v\.\s*(\d+)')
_BARE_TEXT = re.compile(r'(\d+)(?:\s*[-,]\s*\d+)*,?$')
_ROMAN_TEXT = re.compile(
    r'(?:ch\.\s*|((?:[1-3]\s)?[A-Z][a-z]+)\.?\s+)?([ivxlc]+)\.(?:\s*(\d+))?')
# A number after a full stop opens a new point: "Mt 5:28. 2. She took".
_NEW_POINT = re.compile(r'\s*\.[\s.]*$')
_VERSE_AFTER = re.compile(r'[:.]\s*\d')
_NAME_THEN_VERSE = re.compile(r'([A-Z][a-z]+)\.\s+\d+$')
# Two forms the programs misread: "Joh 5:20f." (Robertson) opened
# some whole chapter, and in the Treasury of David "So" and "Es", the Song of
# Solomon and Esther, opened Zephaniah and Isaiah.
_ARABIC_TEXT = re.compile(
    r'((?:[1-3]\s?)?[A-Z][a-z]+)\.?\s+(\d+):\s*(\d+)(ff?\b)?')
_ROMAN = {'i': 1, 'v': 5, 'x': 10, 'l': 50, 'c': 100}


def _roman(text: str) -> int:
    values = [_ROMAN[c] for c in text]
    return sum(-v if v < after else v
               for v, after in zip(values, values[1:] + [0]))


def _exists(ref: sword_bridge.Ref) -> bool:
    book, chapter, verse = ref
    return (1 <= chapter <= sword_bridge.chapter_count(book)
            and 1 <= verse <= sword_bridge.verse_count(book, chapter))


def mend_links(source: str, place: tuple[str, int]) -> str:
    """A note on `place` (book, chapter) with each link that opens another
    passage than the one it prints put right, or taken out where the words
    are no reference."""
    if place[0] not in _OSIS_OF:
        return source
    links = [(m, sword_bridge.parse_osis_ref(link_target(m[2])))
             for m in _LINK.finditer(source)]
    # A note whose "v. 5" links mostly leave its chapter had the wrong one to
    # go by. In any other note the few that do mean to: "says James, v. 16".
    verses = [target[:2] for m, target in links
              if target and _VERSE_TEXT.match(m[4])]
    astray = 2 * verses.count(place) < len(verses)
    out: list[str] = []
    done = 0
    last: tuple[str, int] | None = None     # the chapter a lone number is in
    named: set[tuple[str, int]] = set()     # the chapters named so far
    for m, target in links:
        between = source[done:m.start()]
        out.append(between)
        done = m.end()
        text = m[4].strip()
        name = _NAME_THEN_VERSE.match(text)
        if (name and (name[1] in sword_bridge._ALL_BOOKS
                      or re.match(r'\s+[A-Z]', source[done:done + 9]))
                or last and text.isdigit() and _NEW_POINT.match(between)):
            out.append(m[4])
            last = None
            continue
        printed, bare = target, _BARE_TEXT.match(text)
        if target is None:
            pass
        elif verse := _VERSE_TEXT.match(text):
            # In "John v. 18" it is a numeral, and the module read it so.
            stays = not astray or target[:2] in named or target[1] == 5
            printed = (*(target[:2] if stays else place), int(verse[1]))
        elif bare:
            if last and between.strip() in (',', '.,'):
                printed = (*last, int(bare[1]))
            else:
                last = None
        elif (arabic := _ARABIC_TEXT.match(text)) and (
                arabic[4] or arabic[1] in ('So', 'Es')):
            book = _printed_book(arabic[1])
            if book:
                printed = (book, int(arabic[2]), int(arabic[3]))
        elif roman := _ROMAN_TEXT.match(text):
            book = _printed_book(roman[1]) if roman[1] else target[0]
            chapter = _roman(roman[2])
            if book and (roman[3] or (book, chapter) != target[:2]):
                printed = (book, chapter, int(roman[3] or 1))
                # Only the chapter differs: as often the module mends a
                # misprint ("Ps. xc. 7" for 95:7) as makes a mistake.
                if (printed[0], printed[2]) == (target[0], target[2]) \
                        and _exists(target):
                    printed = target
            named.add((printed or target)[:2])
        else:
            named.add(target[:2])
        if printed and printed != target and _exists(printed):
            target = printed
            osis = f'{_OSIS_OF[target[0]]}.{target[1]}.{target[2]}'
            out.append(f'{m[1]}{osis}{m[3]}{m[4]}</reference>')
        else:
            out.append(m[0])
        # "Pss 3, 7" goes on to another chapter, not to a verse; and a link on
        # "ch. iv. 2, xi. 2" leaves two chapters to choose from.
        alone = last if bare else len(_VERSE_AFTER.findall(text)) == 1
        last = target[:2] if target and alone else None
    out.append(source[done:])
    return ''.join(out)


# ── Thompson chain references ────────────────────────────────────────────────
#
# CrossWire's TCR module holds Thompson's 1934 chain topics: each entry a
# topic, each "(n) heading" inside it one chain, each chain an ordered run
# of verses. Thompson's Bible prints, beside a verse, the next verse of
# every chain it sits in; that is what the panel offers. The last verse of
# a chain points back to the first.

_thompson = None   # {(book, ch, v): [(next book, ch, v, label, short, full)]}
_thompson_lock = threading.Lock()

_SMALL_WORDS = {'of', 'the', 'and', 'in', 'to', 'a', 'an', 'for', 'on',
                'by', 'with', 'from', 'or', 'as', 'at', 'his', 'her',
                'concerning', 'against', 'about'}


def _thompson_topic(key: str) -> str:
    """'SUFFERINGS OF CHRIST' → 'Sufferings of Christ'. Words already in
    lower case ('REJECTION of God and truth') are left as they are."""
    words = key.strip().split()
    out = []
    for i, w in enumerate(words):
        if w.isupper():
            low = w.lower()
            w = low if (i and low in _SMALL_WORDS) else \
                '-'.join(p.capitalize() for p in low.split('-'))
        out.append(w)
    return ' '.join(out)


def _thompson_heading(text: str) -> str:
    """Bold heading text → a plain heading: '(3) "The Man of Sorrows"' →
    'The Man of Sorrows'. The numbering marks — (3), (a), (Q) — go."""
    text = sword_bridge.plain_text(text)
    text = re.sub(r'^\s*\([0-9A-Za-z]{1,3}\)\s*', '', text)
    text = text.strip().strip('"“”').strip().rstrip(',.:;').strip()
    if text.isupper():
        text = _thompson_topic(text)
    return text


def _thompson_chains(key: str, raw: str) -> list[Any]:
    """[(short, full, [(book, ch, v, label), ...]), ...] for one TCR entry.

    Every bold line opens a new chain, its heading the bold text; a bare
    number in bold ('<b>(2)</b> Predicted by Himself') takes its heading
    from the words after it. A '--SEE' line points to other topics: what
    follows it, up to the next heading, is not part of any chain."""
    topic = _thompson_topic(key)
    chains = []
    heading, body, skipping, bare_number = '', '', False, False

    def flush() -> None:
        refs = _parse_cross_ref_text(
            '; '.join(re.findall(r'<scripRef>(.*?)</scripRef>', body)))
        if len(refs) < 2:
            return
        nonlocal heading
        if not heading and bare_number:
            # A bare "(n)" in bold: the heading is the words after it.
            lead = re.split(r'<br|<scripRef', body, maxsplit=1)[0]
            heading = _thompson_heading(re.split(r'\.\s+See\b', lead)[0])
        # A fragment — "General References to", "of God", "facts
        # concerning", "(Select Readings)" — reads as half a sentence on a
        # chip; the topic stands in, and the tooltip carries both.
        words = heading.split()
        fragment = (not words or words[0][0].islower()
                    or words[0].lower() == 'of'
                    or words[-1].lower() in _SMALL_WORDS
                    or heading.startswith('('))
        short = topic if fragment else heading
        full = f'{topic} — {heading}' if heading and heading != topic else topic
        chains.append((short, full, refs))

    for tok in re.split(r'(<b>.*?</b>)', raw):
        bold = re.fullmatch(r'<b>(.*?)</b>', tok, re.S)
        if not bold:
            if not skipping:
                body += tok
            continue
        if re.match(r'^\s*-*\s*SEE\b', sword_bridge.plain_text(bold.group(1))):
            flush()
            heading, body, skipping, bare_number = '', '', True, False
            continue
        flush()
        heading, body, skipping = _thompson_heading(bold.group(1)), '', False
        bare_number = not heading
    if not skipping:
        flush()
    return chains


def _load_thompson(mod_name: str) -> None:
    global _thompson
    if _thompson is not None:
        return
    with _thompson_lock:
        if _thompson is not None:
            return
        entries: list[tuple[str, str]] = []
        with sword_bridge._lock:
            # A manager of its own when using real SWORD: walking a dictionary
            # to EOF leaves the module's key in an error state for later calls.
            if sword_bridge.mgr is _DEFAULT_MGR:
                try:
                    manager: Any = Sword.SWMgr()
                except Exception:
                    sword_bridge._sword_log.exception(
                        'SWMgr init failed in _load_thompson')
                    return
            else:
                manager = sword_bridge.mgr()
            mod = manager.getModule(mod_name)
            if mod is None:
                return
            mod.setPosition(Sword.SW_POSITION(1))
            # To the module's own end: a dictionary can file two entries
            # under one key, so a repeated key is not the end.
            while len(entries) < 10000:
                if sword_bridge._walk_ended(mod.popError()):
                    break
                entries.append((str(mod.getKeyText()), str(mod.getRawEntry())))
                mod.increment()
        index: dict[Any, Any] = {}
        for key, raw in entries:
            for short, full, refs in _thompson_chains(key, raw):
                # A run of adjacent verses ("Mr 15:29,30") is one link.
                units: list[list[Any]] = []
                for r in refs:
                    prev = units[-1][-1] if units else None
                    if prev and prev[:2] == r[:2] and r[2] == prev[2] + 1:
                        units[-1].append(r)
                    else:
                        units.append([r])
                if len(units) < 2:
                    continue
                for i, unit in enumerate(units):
                    nb, nc, nv, nlabel = units[(i + 1) % len(units)][0]
                    for b, c, v, _l in unit:
                        links = index.setdefault((b, c, v), [])
                        if not any(l[4] == short and l[:3] == (nb, nc, nv) for l in links):
                            links.append((nb, nc, nv, nlabel, short, full))
        _thompson = index


def _thompson_module() -> str | None:
    return next((m for m in sword_bridge.module_names() if m.upper() == 'TCR'), None)


def _tsk_module() -> str | None:
    return next((m for m in sword_bridge.module_names() if m.upper() == 'TSK'), None)


def get_thompson_links(book: str, chapter: int,
                       verse: int) -> list[Any] | None:
    """[(book, ch, v, label, chain, chain_full), ...] or None without TCR."""
    mod_name = _thompson_module()
    if not mod_name or book not in sword_bridge._ALL_BOOKS:
        return None
    _load_thompson(mod_name)
    if _thompson is None:
        return None
    return list(_thompson.get((book, chapter, verse), []))


class Article(tuple):
    """A dictionary article on the cross-reference bar, in place of a
    verse: (module, key, nth, label). `nth` tells apart entries filed
    under the same key; `label` is "Easton's · Abigail"."""
    __slots__ = ()

    def __new__(cls, module: str, key: str, nth: int, label: str) -> 'Article':
        return super().__new__(cls, (module, key, nth, label))

    module = property(lambda self: self[0])
    key = property(lambda self: self[1])
    nth = property(lambda self: self[2])
    label = property(lambda self: self[3])


_KEY_SMALL_WORDS = _SMALL_WORDS | {'ou', 'de', 'la', 'le', 'les', 'et',
                                   'des', 'du', 'en', 'y', 'el', 'los'}


def _article_title(key: str) -> str:
    """'ABIGAIL' → 'Abigail', 'ABEL, STONE OF' → 'Abel, Stone of'. A key
    already in mixed case is left as it is."""
    if not key.isupper():
        return key
    words = key.lower().split()
    return ' '.join(
        w if (i and w.strip(',.;') in _KEY_SMALL_WORDS)
        else '-'.join(re.sub(r'[^\W\d_]', lambda m: m.group(0).upper(), p, count=1)
                      for p in w.split('-'))
        for i, w in enumerate(words))


def dictionary_works(langs: Iterable[str]) -> Any:
    """The dictionaries the bar's Dictionaries set draws on, best first."""
    import verse_articles
    return verse_articles.works(langs)


def dictionary_articles(book: str, chapter: int, verse: int,
                        langs: Iterable[str]) -> list[Any]:
    """[Article, ...] for the entries citing a verse, in the dictionaries
    `dictionary_works(langs)` keeps."""
    import verse_articles
    from pane_peek import _short_dict_title
    descs = dict(dictionary_lookup.installed_dict_modules())
    return [Article(m, k, n, f'{_short_dict_title(m, descs.get(m, m))} · '
                             f'{_article_title(k)}')
            for m, k, n in verse_articles.articles_for(book, chapter, verse, langs)]


# The sets the cross-reference panel can show, in the chooser's order.
CROSSREF_SETS = ('openbible', 'tsk', 'ubs', 'thompson', 'dictionaries')


def crossref_sets(langs: Iterable[str]=()) -> list[str]:
    """The sets this install can show, in CROSSREF_SETS order. `langs`,
    the reader's languages best first, decide whether any dictionary
    counts."""
    import open_data
    have = {
        'openbible': open_data.has_cross_refs(),
        'tsk': _tsk_module() is not None,
        'ubs': open_data.has_parallels(),
        'thompson': _thompson_module() is not None,
        'dictionaries': bool(dictionary_works(langs)),
    }
    return [s for s in CROSSREF_SETS if have[s]]


def default_crossref_set(available: Sequence[str]) -> str | None:
    """OpenBible if downloaded, else TSK — the panel's choice before it
    had one — else the first set there is."""
    for s in ('openbible', 'tsk'):
        if s in available:
            return s
    return available[0] if available else None


def get_cross_refs_from(set_id: str, book: str, chapter: int, verse: int,
                        langs: Iterable[str]=()) -> list[Any] | None:
    """The references one set gives for a verse, or None if it is missing."""
    if book not in sword_bridge._ALL_BOOKS:
        return None
    import open_data
    if set_id == 'openbible':
        return open_data.get_cross_refs(book, chapter, verse)
    if set_id == 'ubs':
        return open_data.get_parallels(book, chapter, verse)
    if set_id == 'thompson':
        return get_thompson_links(book, chapter, verse)
    if set_id == 'dictionaries':
        if not dictionary_works(langs):
            return None
        return dictionary_articles(book, chapter, verse, langs)
    if set_id == 'tsk':
        tsk_mod = _tsk_module()
        if not tsk_mod:
            return None
        with sword_bridge._lock:
            mod = sword_bridge.mgr().getModule(tsk_mod)
            if mod is None:
                return None
            vk = Sword.VerseKey()
            vk.setText(f'{book} {chapter}:{verse}')
            mod.setKey(vk)
            raw = str(mod.renderText())
        return _parse_cross_ref_text(sword_bridge.plain_text(raw))
    return None


def get_cross_refs(book: str, chapter: int, verse: int,
                   set_id: str | None=None,
                   langs: Iterable[str]=()) -> list[Any] | None:
    """Return [(book, chapter, verse, label), ...] from `set_id`; with no
    set, or one that is missing, OpenBible if downloaded, else TSK."""
    # Neither source indexes the books outside the 66, and both answer for
    # them anyway if asked: OpenBible's numeric verse id raises KeyError,
    # and TSK's VerseKey clamps Baruch 5:4 to Revelation and hands back
    # Revelation's cross-references under a Baruch label.
    if book not in sword_bridge._ALL_BOOKS:
        return None
    if set_id:
        refs = get_cross_refs_from(set_id, book, chapter, verse, langs)
        if refs is not None:
            return refs
    refs = get_cross_refs_from('openbible', book, chapter, verse)
    if refs is not None:
        return refs
    return get_cross_refs_from('tsk', book, chapter, verse)
