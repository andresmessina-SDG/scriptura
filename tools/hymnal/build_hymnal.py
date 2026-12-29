"""Build data/hymnal/hymnal.json from the five hymnbooks in src/.

    python3 tools/hymnal/fetch_sources.py     # once
    python3 tools/hymnal/build_hymnal.py      # writes the data, prints a report

The words are kept exactly as each book prints them; the build only finds
where the lines break and what each hymn's title, author, metre and texts are.

  * Open Hymnal: the words sit under the notes (ABC `w:` lines), syllable by
    syllable, with no line breaks. The metre in each hymn's footer
    ("11 11 11 11") says how many syllables each line has, so the stanza is
    cut there. Where the metre does not account for every syllable, the
    stanza is cut where the music's systems break instead, and the report
    lists the hymn. Stanzas printed after the music (`W:`) keep their own
    lines. A line sung once after every stanza is the refrain.
  * Watts: plain text, one heading per psalm or hymn, the metre and a short
    subject under it, a blank line between lines and two between stanzas.
  * Olney: Standard Ebooks' XHTML, one section per hymn and per stanza.
  * The Lutheran and Otterbein books, and six hymns more: see hymnbooks.py.
    A hymn the Hymnal has already is left out.

Each hymn becomes one record; see `_record` for its fields.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter

import hymnbooks

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'src')
ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(ROOT, 'data', 'hymnal', 'hymnal.json')

#: Abbreviations the three books use for books of the Bible, to the app's
#: English names (window.BOOKS). Anything not here is reported, not guessed.
BOOK_NAMES = {
    'gen': 'Genesis', 'genesis': 'Genesis', 'ex': 'Exodus', 'exod': 'Exodus',
    'exodus': 'Exodus', 'lev': 'Leviticus', 'leviticus': 'Leviticus',
    'num': 'Numbers', 'numb': 'Numbers', 'numbers': 'Numbers',
    'deut': 'Deuteronomy', 'dt': 'Deuteronomy', 'deuteronomy': 'Deuteronomy',
    'josh': 'Joshua', 'joshua': 'Joshua', 'judg': 'Judges', 'judges': 'Judges',
    'ruth': 'Ruth', '1sam': '1 Samuel', '2sam': '2 Samuel',
    '1samuel': '1 Samuel', '2samuel': '2 Samuel', '1kings': '1 Kings',
    '2kings': '2 Kings', '1kgs': '1 Kings', '2kgs': '2 Kings',
    '1chron': '1 Chronicles', '2chron': '2 Chronicles',
    '1chr': '1 Chronicles', '2chr': '2 Chronicles',
    '1chronicles': '1 Chronicles', '2chronicles': '2 Chronicles',
    'ezra': 'Ezra', 'neh': 'Nehemiah', 'nehemiah': 'Nehemiah',
    'esth': 'Esther', 'esther': 'Esther', 'job': 'Job',
    'ps': 'Psalms', 'psa': 'Psalms', 'psalm': 'Psalms', 'psalms': 'Psalms',
    'prov': 'Proverbs', 'pr': 'Proverbs', 'proverbs': 'Proverbs',
    'eccl': 'Ecclesiastes', 'eccles': 'Ecclesiastes', 'ecc': 'Ecclesiastes',
    'ecclesiastes': 'Ecclesiastes', 'song': 'Song of Solomon',
    'cant': 'Song of Solomon', 'canticles': 'Song of Solomon', 'sol': 'Song of Solomon',
    'isa': 'Isaiah', 'is': 'Isaiah', 'isaiah': 'Isaiah',
    'jer': 'Jeremiah', 'jeremiah': 'Jeremiah', 'lam': 'Lamentations',
    'lamentations': 'Lamentations', 'ezek': 'Ezekiel', 'ezekiel': 'Ezekiel',
    'dan': 'Daniel', 'daniel': 'Daniel', 'hos': 'Hosea', 'hosea': 'Hosea',
    'joel': 'Joel', 'amos': 'Amos', 'obad': 'Obadiah', 'jonah': 'Jonah',
    'mic': 'Micah', 'micah': 'Micah', 'nah': 'Nahum', 'hab': 'Habakkuk',
    'habakkuk': 'Habakkuk', 'zeph': 'Zephaniah', 'hag': 'Haggai',
    'zech': 'Zechariah', 'zechariah': 'Zechariah', 'mal': 'Malachi',
    'malachi': 'Malachi', 'mt': 'Matthew', 'matt': 'Matthew',
    'matthew': 'Matthew', 'mk': 'Mark', 'mark': 'Mark', 'lk': 'Luke',
    'luke': 'Luke', 'jn': 'John', 'joh': 'John', 'john': 'John',
    'acts': 'Acts', 'act': 'Acts', 'rom': 'Romans', 'romans': 'Romans',
    '1cor': '1 Corinthians', '2cor': '2 Corinthians',
    '1corinthians': '1 Corinthians', '2corinthians': '2 Corinthians',
    'gal': 'Galatians', 'galatians': 'Galatians', 'eph': 'Ephesians',
    'ephesians': 'Ephesians', 'phil': 'Philippians', 'philip': 'Philippians',
    'philippians': 'Philippians', 'col': 'Colossians',
    'colossians': 'Colossians', '1thess': '1 Thessalonians',
    '2thess': '2 Thessalonians', '1thes': '1 Thessalonians',
    '2thes': '2 Thessalonians', '1thessalonians': '1 Thessalonians',
    '2thessalonians': '2 Thessalonians', '1tim': '1 Timothy',
    '2tim': '2 Timothy', '1timothy': '1 Timothy', '2timothy': '2 Timothy',
    'tit': 'Titus', 'titus': 'Titus', 'philem': 'Philemon',
    'heb': 'Hebrews', 'hebrews': 'Hebrews', 'jas': 'James', 'james': 'James',
    '1pet': '1 Peter', '2pet': '2 Peter', '1peter': '1 Peter',
    '2peter': '2 Peter', '1jn': '1 John', '2jn': '2 John', '3jn': '3 John',
    '1john': '1 John', '2john': '2 John', '3john': '3 John',
    'jude': 'Jude', 'lv': 'Leviticus', 'ez': 'Ezekiel', 'so': 'Song of Solomon',
    '1pt': '1 Peter', '2pt': '2 Peter', '1th': '1 Thessalonians',
    '2th': '2 Thessalonians', '1jo': '1 John', '1co': '1 Corinthians',
    '2co': '2 Corinthians', 'ps.': 'Psalms', 'pss': 'Psalms', 'rev': 'Revelation', 'revelation': 'Revelation',
    'revelations': 'Revelation',
}

#: The short form a chip shows for each book.
SHORT = {
    'Genesis': 'Gen', 'Exodus': 'Exod', 'Leviticus': 'Lev', 'Numbers': 'Num',
    'Deuteronomy': 'Deut', 'Joshua': 'Josh', 'Judges': 'Judg', 'Ruth': 'Ruth',
    '1 Samuel': '1 Sam', '2 Samuel': '2 Sam', '1 Kings': '1 Kgs',
    '2 Kings': '2 Kgs', '1 Chronicles': '1 Chr', '2 Chronicles': '2 Chr',
    'Ezra': 'Ezra', 'Nehemiah': 'Neh', 'Esther': 'Esth', 'Job': 'Job',
    'Psalms': 'Ps', 'Proverbs': 'Prov', 'Ecclesiastes': 'Eccl',
    'Song of Solomon': 'Song', 'Isaiah': 'Isa', 'Jeremiah': 'Jer',
    'Lamentations': 'Lam', 'Ezekiel': 'Ezek', 'Daniel': 'Dan', 'Hosea': 'Hos',
    'Joel': 'Joel', 'Amos': 'Amos', 'Obadiah': 'Obad', 'Jonah': 'Jonah',
    'Micah': 'Mic', 'Nahum': 'Nah', 'Habakkuk': 'Hab', 'Zephaniah': 'Zeph',
    'Haggai': 'Hag', 'Zechariah': 'Zech', 'Malachi': 'Mal',
    'Matthew': 'Matt', 'Mark': 'Mark', 'Luke': 'Luke', 'John': 'John',
    'Acts': 'Acts', 'Romans': 'Rom', '1 Corinthians': '1 Cor',
    '2 Corinthians': '2 Cor', 'Galatians': 'Gal', 'Ephesians': 'Eph',
    'Philippians': 'Phil', 'Colossians': 'Col', '1 Thessalonians': '1 Thess',
    '2 Thessalonians': '2 Thess', '1 Timothy': '1 Tim', '2 Timothy': '2 Tim',
    'Titus': 'Titus', 'Philemon': 'Phlm', 'Hebrews': 'Heb', 'James': 'Jas',
    '1 Peter': '1 Pet', '2 Peter': '2 Pet', '1 John': '1 John',
    '2 John': '2 John', '3 John': '3 John', 'Jude': 'Jude',
    'Revelation': 'Rev',
}

REPORT: dict[str, list[str]] = {}


def note(kind: str, what: str) -> None:
    REPORT.setdefault(kind, []).append(what)


# ── References ──────────────────────────────────────────────────────────────

_REF_HEAD = re.compile(r'^\s*([123]\s*|I{1,3}\s+)?([A-Za-z]+)\.?\s*(.*)$')


def refs_from(text: str, where: str) -> list[dict]:
    """`2Tim 2:19, Heb 13:5, Is 41:10, 43:2-5` → one record per passage,
    each {label, book, chapter, verse}. A bare `43:2-5` keeps the book
    before it; a bare `17` after `Rom. 11:16` is another verse of that
    chapter, and runs on the passage before it when it follows from it
    ("Rom. 11:16,17" is Rom 11:16–17). The text stops at a sentence's end,
    so a date after the reference ("Exodus 17:9. Feb. 27, 1778") is not
    read as one."""
    out: list[dict] = []
    book = None
    last: dict | None = None
    for part in re.split(r'[;,]\s*|(?<=\d)\.\s+', text.strip().rstrip('.')):
        part = part.strip()
        if not part:
            continue
        m = _REF_HEAD.match(part)
        rest = part
        if m and m.group(2) and not part[0].isdigit() or (m and m.group(1) and m.group(2)):
            num = (m.group(1) or '').strip()
            num = {'I': '1', 'II': '2', 'III': '3'}.get(num, num)
            key = (num + m.group(2)).lower()
            if key not in BOOK_NAMES:
                note('unknown book', f'{where}: {part}')
                book, last = None, None
                continue
            book = BOOK_NAMES[key]
            rest = m.group(3)
        elif last is not None and re.fullmatch(r'\d+(?:\s*[-–]\s*\d+)?', part):
            # another verse, or verses, of the chapter just named
            vm = re.match(r'(\d+)(?:\s*[-–]\s*(\d+))?', part)
            v1, v2 = int(vm.group(1)), int(vm.group(2) or vm.group(1))
            if v1 == last['end'] + 1:
                last['end'] = v2
                last['label'] = f"{SHORT[last['book']]} {last['chapter']}:{last['verse']}–{v2}"
            else:
                last = {'label': f"{SHORT[last['book']]} {last['chapter']}:{v1}"
                        + (f'–{v2}' if v2 != v1 else ''),
                        'book': last['book'], 'chapter': last['chapter'],
                        'verse': v1, 'end': v2}
                out.append(last)
            continue
        if book is None:
            continue
        cv = re.match(r'^(\d+)(?:[:.](\d+)(?:\s*[-–]\s*(\d+))?)?', rest.strip())
        if not cv:
            if book == 'Psalms' or rest.strip() == '':
                note('no chapter', f'{where}: {part}')
            continue
        ch = int(cv.group(1))
        vs = int(cv.group(2)) if cv.group(2) else 0
        end = int(cv.group(3)) if cv.group(3) else vs
        label = f'{SHORT[book]} {ch}' + (f':{vs}' if vs else '') + \
            (f'–{end}' if end != vs else '')
        rec = {'label': label, 'book': book, 'chapter': ch, 'verse': vs, 'end': end}
        out.append(rec)
        last = rec if vs else None
    return out


def _checked(hymns: list[dict]) -> None:
    """Drop any reference the Bible does not have (the books carry a few
    misprints: "2 Tim. 4:68", "1 Thess 6:17"), using the app's own chapter
    and verse counts; each is reported. Skipped, with a warning, where the
    app's Bible library cannot be loaded."""
    try:
        sys.path.insert(0, ROOT)
        import sword_bridge
        sword_bridge.chapter_count('Genesis')
    except Exception as exc:       # noqa: BLE001 — any failure means no check
        print('warning: references not checked:', exc)
        return
    for h in hymns:
        keep = []
        for r in h.get('refs', []):
            ok = r['chapter'] <= sword_bridge.chapter_count(r['book'])
            last = sword_bridge.verse_count(r['book'], r['chapter']) if ok else 0
            ok = ok and r['verse'] <= last
            if ok and r.get('end', 0) > last:
                # a range that runs past the chapter's end stops at it
                note('reference range cut to the chapter', f"{h['id']}: {r['label']}")
                r['end'] = last
                r['label'] = f"{SHORT[r['book']]} {r['chapter']}:{r['verse']}" + \
                    (f'–{last}' if last != r['verse'] else '')
            if ok:
                keep.append(r)
            else:
                note('reference not in the Bible, dropped', f"{h['id']}: {r['label']}")
        if keep:
            h['refs'] = keep
        else:
            h.pop('refs', None)
    for h in hymns:
        for r in h.get('refs', []):
            r.pop('end', None)


# ── Open Hymnal ─────────────────────────────────────────────────────────────

#: The font switch that draws the book's Δ beside a doxology stanza.
_DELTA = re.compile(r'\$\dD\$\d~?\s*')


def _syllables(w: str) -> list[tuple[str, bool]]:
    """One `w:` line → [(syllable, joins_next)]. `-` ends a syllable inside a
    word; a space ends the word; `_` and `*` hold or skip a note and are not
    syllables; `~` keeps words together under one note; `|` only aligns."""
    w = re.sub(r'%.*$', '', w)
    w = _DELTA.sub('', w)
    w = w.replace('\\-', '\x00')
    out: list[tuple[str, bool]] = []
    for m in re.finditer(r'([^\s\-]+)(-?)', w):
        tok, hy = m.group(1), m.group(2) == '-'
        if tok in ('_', '*', '|') or set(tok) <= set('_*|'):
            continue
        tok = tok.replace('_', '').replace('*', '').replace('|', '')
        tok = tok.replace('~', ' ').replace('\x00', '-')
        if not tok:
            continue
        out.append((tok, hy))
    return out


def _trailing_skips(w: str) -> int:
    """How many notes at the end of a `w:` line are skipped (`*`)."""
    n = 0
    for tok in reversed(re.sub(r'%.*$', '', w).split()):
        if tok == '*':
            n += 1
        elif tok not in ('|', '_'):
            break
    return n


def _join(syls: list[tuple[str, bool]]) -> str:
    text = ''
    for tok, hy in syls:
        text += tok + ('' if hy else ' ')
    return re.sub(r'\s+', ' ', text).strip()


def _strip_number(syls: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    if syls:
        tok, hy = syls[0]
        # "1.", "2-18." or "1(alt)." (another first line for stanza 1)
        m = re.match(r'^\d+(?:-\d+|\(alt\))?[.,]\s*(.*)$', tok)
        if m:
            syls = [(m.group(1), hy)] + syls[1:] if m.group(1) else syls[1:]
    return syls


def _metre_counts(metre: str) -> tuple[list[int] | None, bool]:
    """'8 7 8 7 D' → ([8,7,8,7,8,7,8,7], False); '8 8 8 with Alleluias' →
    ([8,8,8], True): the second says lines of Alleluia may follow."""
    m = metre.strip()
    alleluia = bool(re.search(r'allel|hallel|gloria', m, re.I))
    double = bool(re.search(r'\bD\b|\bDouble\b', m))
    lead = re.match(r'^[\d\s.,]+', re.sub(r'\bD(ouble)?\b', '', m))
    if not lead or not re.search(r'\d', lead.group(0)):
        return None, alleluia
    counts = [int(x) for x in re.findall(r'\d+', lead.group(0))]
    return (counts * 2 if double else counts), alleluia


def _starts_line(tok: str) -> bool:
    """Whether a syllable can begin a line: the book capitalises each line's
    first word, so a capital (after any opening quote or bracket) can."""
    t = tok.lstrip('\'"‘“(¡¿[')
    return bool(t) and t[0].isupper()


def _ends_phrase(tok: str) -> bool:
    return tok.rstrip('\'"’”)]').endswith((',', ';', ':', '.', '!', '?', '—', '-'))


def _plans(n: int, counts: list[int], alleluia: bool) -> list[list[int]]:
    """The line plans worth trying for n syllables: the metre once or
    repeated, and with a last line of Alleluias where the metre says so."""
    total = sum(counts)
    out = []
    for reps in (1, 2, 3):
        plan = counts * reps
        if abs(n - total * reps) <= len(plan):
            out.append(plan)
        extra = n - total * reps
        if alleluia and 2 <= extra <= 8:
            out.append(plan + [extra])
    if alleluia:
        # "Jesus Christ is risen today, Alleluia!": one after every line
        for a in (4, 3):
            plan = [x for c in counts for x in (c, a)]
            if abs(n - sum(plan)) <= 2:
                out.append(plan)
    return out


def _cut_points(syls: list[tuple[str, bool]], plan: list[int]) -> list[int] | None:
    """Where to cut a stanza's syllables into the plan's lines, as indexes
    from 0 to len(syls).

    A line begins where a word begins. The cuts are chosen so each line's
    length is closest to the plan's (an extra or missing syllable is
    common: a pickup note, an elision); a cut after punctuation, or before a
    capital, is preferred. None when no choice comes within two syllables of
    every line."""
    n = len(syls)
    if not n or not plan:
        return None
    cand = [i for i in range(1, n) if not syls[i - 1][1]]
    L = len(plan)
    best: list[dict[int, tuple[float, int]]] = [dict() for _ in range(L + 1)]
    best[0][0] = (0.0, -1)
    for j in range(1, L + 1):
        ends = cand if j < L else [n]
        for e in ends:
            top: tuple[float, int] | None = None
            for st, (c0, _p) in best[j - 1].items():
                if st >= e:
                    continue
                d = abs((e - st) - plan[j - 1])
                if d > 2:
                    continue
                c = c0 + d
                if e < n:
                    c += (0 if _ends_phrase(syls[e - 1][0]) else 0.75) + \
                        (0 if _starts_line(syls[e][0]) else 0.5)
                if top is None or c < top[0]:
                    top = (c, st)
            if top is not None:
                best[j][e] = top
        if not best[j]:
            return None
    if n not in best[L]:
        return None
    cuts = [n]
    j, e = L, n
    while j > 0:
        e = best[j][e][1]
        cuts.append(e)
        j -= 1
    cuts.reverse()
    return cuts


def _cut(syls: list[tuple[str, bool]], counts: list[int] | None,
         alleluia: bool = False) -> list[int] | None:
    if not counts:
        return None
    for plan in _plans(len(syls), counts, alleluia):
        cuts = _cut_points(syls, plan)
        if cuts and not _torn(syls, cuts):
            return cuts
    return None


#: Words a line of verse does not end on when the next line runs on from it.
_RUN_ON = frozenset('a an and as at but by for from his her in is its my of on or '
                    'our that the their thee thy to was which who with your'.split())


def _torn(syls: list[tuple[str, bool]], cuts: list[int]) -> bool:
    """Whether the cuts tear a phrase: a line that ends on "and" or "the"
    with the next line running on in lower case. The metre the book states
    is then wrong for these words (it happens), and the caller cuts by
    sense instead."""
    for e in cuts[1:-1]:
        last = re.sub(r'[^\w]', '', syls[e - 1][0]).lower()
        if last in _RUN_ON and not _ends_phrase(syls[e - 1][0]) \
                and not _starts_line(syls[e][0]):
            return True
    return False


#: Words a line may have a capital for in its middle: not a line's start.
_HOLY = frozenset('I O Oh God Lord Christ Jesus Spirit Ghost Father Son King '
                  'Savior Saviour He His Him Thee Thou Thy Thine Lamb Word Name '
                  'Holy Israel Zion Heaven Heav Jerusalem Bethlehem Calvary'.split())


def _phrases(syls: list[tuple[str, bool]]) -> list[int]:
    """Cuts by sense when the metre cannot place them: after punctuation
    that ends a phrase, before a capital, keeping lines at least five
    syllables long."""
    cuts = [0]
    for i in range(1, len(syls)):
        if syls[i - 1][1] or i - cuts[-1] < 5:
            continue
        if len(syls) - i < 4 or not _starts_line(syls[i][0]):
            continue
        word = re.sub(r'[^\w]', '', syls[i][0])
        if _ends_phrase(syls[i - 1][0]) or (i - cuts[-1] >= 9 and word not in _HOLY):
            cuts.append(i)
    cuts.append(len(syls))
    return cuts


#: Words whose -ed is said: "sacred", not "helped".
_SAID_ED = frozenset('sacred wicked blessed naked hundred kindred beloved rugged '
                     'ragged crooked wretched learned'.split())


def _syllable_guess(word: str) -> int:
    """About how many syllables a printed word has: its vowel groups, less a
    silent final e or -ed. Close enough to place a cut within a line."""
    w = re.sub(r'[^a-zà-ÿ]', '', word.lower())
    if w in ('every', 'everyone'):
        return 2 if w == 'every' else 3     # sung "ev'ry"
    # a y before a vowel ends a syllable ("deny-ing", "pray-er"), as an i
    # does but in -tion, -sion, -cious, -gion ("Zi-on", "glo-ri-ous")
    parts = re.sub(r'(?<=.)y(?=[aeiou])', 'y|', w)
    parts = re.sub(r'(?<=[^tscxg\W])i(?=[aou])', 'i|', parts).replace('ae', 'a|e')
    n = len(re.findall(r'[aeiouyà-æè-ïò-öù-ü]+', parts))
    if n > 1 and w.endswith('e') and not w.endswith(('ee', 'ye')) \
            and not (w.endswith('le') and w[-3] not in 'aeiouy'):
        n -= 1
    elif n > 1 and w.endswith('ed') and not w.endswith(('ted', 'ded')) \
            and w not in _SAID_ED:
        n -= 1
    return max(1, n)


#: Words a line may end on though they open a phrase: "without thee".
_ENDS = frozenset('thee by before above below through so yet'.split())

#: Words a line may begin with in lower case: "around the glassy sea".
_OPENS = (_RUN_ON - {'thee'}) | frozenset(
    'around before beyond above below upon into through till while when where '
    'whom whose how nor so yet if though'.split())


def _recut(lines: list[str], plan: list[int]) -> list[str] | None:
    """A stanza printed after the music in long lines ("Casting down their
    golden crowns around the glassy sea"), cut into the plan's lines as the
    stanzas under the music are. A cut at the stanza's own line end, after
    punctuation, or before a capital is preferred. None when a line would
    miss its count by more than two syllables (one for a short line): the
    stanza then lacks a line the others sing, or is not in this metre."""
    words: list[str] = []
    ends: set[int] = set()
    sure: set[int] = set()
    for line in lines:
        words += line.split()
        ends.add(len(words))
    for e in ends:
        # an end mid-phrase ("Let Jacob then be | glad and sing") is the
        # page's, not the verse's
        if e == len(words) or _ends_phrase(words[e - 1]) and _starts_line(words[e]):
            sure.add(e)
    syl = [_syllable_guess(w) for w in words]
    n, L = len(words), len(plan)
    if abs(sum(syl) - sum(plan)) > max(2, L // 2):
        return None
    best: list[dict[int, tuple[float, int]]] = [dict() for _ in range(L + 1)]
    best[0][0] = (0.0, -1)
    for j in range(1, L + 1):
        for e in (range(1, n + 1) if j < L else [n]):
            top: tuple[float, int] | None = None
            for st, (c0, _p) in best[j - 1].items():
                if st >= e:
                    continue
                d = abs(sum(syl[st:e]) - plan[j - 1])
                if d > (1 if plan[j - 1] <= 4 else 2):
                    continue
                c = c0 + d + sum(1.0 if b in sure else 0.3 for b in ends if st < b < e)
                if e < n and e not in ends:
                    nxt = re.sub(r'[^\w]', '', words[e]).lower()
                    c += 0 if _starts_line(words[e]) else 0.2 if nxt in _OPENS else 0.5
                    if not _ends_phrase(words[e - 1]):
                        c += 0.75
                        if re.sub(r'[^\w]', '', words[e - 1]).lower() in _OPENS - _ENDS:
                            c += 1.5
                if top is None or c < top[0]:
                    top = (c, st)
            if top is not None:
                best[j][e] = top
    if n not in best[L]:
        return None
    cuts, e = [n], n
    for j in range(L, 0, -1):
        e = best[j][e][1]
        cuts.append(e)
    cuts.reverse()
    return [' '.join(words[a:b]) for a, b in zip(cuts, cuts[1:])]


def _even_stanzas(stanzas: list[list[str]], counts: list[int] | None) -> list[list[str]]:
    """Stanzas printed after the music cut as those under it are, so that
    every stanza of a hymn stands alike: as many lines as the first stanza
    has, or else as most stanzas have, where the metre gives that many."""
    if not counts or len(stanzas) < 2:
        return stanzas
    plan = None
    for target in (len(stanzas[0]), Counter(len(s) for s in stanzas).most_common(1)[0][0]):
        plan = next((counts * r for r in (1, 2, 3) if len(counts) * r == target), None)
        if plan is not None:
            break
    else:
        return stanzas
    out = []
    for s in stanzas:
        cut = _recut(s, plan) if len(s) < target else None
        out.append(cut or s)
    return out


def _lines(syls: list[tuple[str, bool]], cuts: list[int]) -> list[str]:
    return [_join(syls[a:b]) for a, b in zip(cuts, cuts[1:])]


def _w_groups(body: str) -> list[list[str]]:
    """The `w:` lines in order, grouped by the music line they sit under,
    keeping only the first voice that carries words."""
    groups: list[list[str]] = []
    voice = None
    first_voice = None
    cur: list[str] | None = None
    for line in body.splitlines():
        vm = re.match(r'\s*\[V:\s*([^\]\s]+)', line) or re.match(r'V:\s*(\S+)', line)
        if line.startswith('w:'):
            if first_voice is None:
                first_voice = voice
            if voice != first_voice:
                continue
            if cur is None:
                cur = []
                groups.append(cur)
            cur.append(line[2:].strip())
            continue
        if vm:
            voice = vm.group(1)
        if line.strip() and not line.startswith('%'):
            cur = None
    return groups


#: Metres the book misstates. Nicaea is 11.12.12.10 in every hymnal; the
#: book's 6.6.6.6.6.6.5.5 cuts "Lord God Almighty! All | Thy works".
_METRE_FIXES = {'Holy, Holy, Holy': '11 12 12 10'}


def _oh_meta(meta: str) -> dict:
    def get(pat):
        m = re.search(pat, meta, re.M)
        return m.group(1).strip() if m else ''
    footer = get(r'^%%footer\s+(.*)$')
    header = get(r'^%%header\s+"(.*)"')
    topic = [x.strip() for x in header.split('\t') if x.strip() and not x.strip().isdigit()]
    num = [x.strip() for x in header.split('\t') if x.strip().isdigit()]
    return {
        'metre': footer.split('\t')[-1].strip() if '\t' in footer else '',
        'topic': topic[0] if topic else '',
        'number': num[0] if num else '',
        'scripture': get(r'^%OHSCRIP\s+(.*)$').replace('\\n', ', '),
    }


def _person(text: str) -> tuple[str, str, str]:
    """'John Rippon, 1787.' → ('John Rippon', '1787', '').

    The first sentence names the writer and the year; anything after it
    (a translator, a composite) is the third part, the credit in full, for
    the hymn page. Empty when the name and year say everything."""
    text = text.strip().rstrip('.').strip()
    m = re.match(r'^Copyright\s+(?:©\s*)?(\d{4}),?\s*(.+)$', text)
    if m:
        return m.group(2).strip(), m.group(1), ''
    # a sentence ends at a full stop that is not an initial's ("Brian L.")
    first = re.split(r'(?<!\b[A-Z])\.\s+(?=[A-Z])|;\s+', text, maxsplit=1)[0]
    span = re.search(r'\((\d{3,4})\s*[-–]\s*(\d{3,4})\)', first)
    y = re.search(r'\b(1[0-9]{3}|20[0-9]{2}|[2-9][0-9]{2})\b', first)
    who = re.sub(r',?\s*(?:circa\s+|c\.\s*|d\.\s*)?\(?\b\d{3,4}\b.*$', '', first).strip(' ,')
    who = re.sub(r',?\s*\d{1,2}\s+[A-Z][a-z]{2,8}\.?$', '', who)   # "…, 12 Oct"
    year = f'{span.group(1)}–{span.group(2)}' if span else y.group(1) if y else ''
    credit = text if text not in (who, f'{who}, {year}') else ''
    return who, year, credit


#: Writers whose name `_person` cannot part from the credit around it.
_AUTHORS = {'Where He Leads Me': 'Edward William Blandy',
            'I Know Whom I Have Believed': 'Daniel Webster Whittle',
            'Let All Mortal Flesh Keep Silence': 'Liturgy of St James',
            'Hallelujah, Praise Jehovah, O My Soul': 'Psalm 146',
            "Lo, How A Rose E'er Blooming": 'Traditional German'}


def _title_case(t: str) -> str:
    """Open Hymnal capitalises every word ("How Firm A Foundation"); a hymn
    title is sentence-styled in most hymnals' indexes but its own caps here
    are the book's, so only the small words go back to lower case."""
    small = {'a', 'an', 'and', 'as', 'at', 'by', 'for', 'from', 'in', 'into',
             'of', 'on', 'o\'er', 'or', 'the', 'to', 'with', 'unto', 'upon'}
    words = t.split(' ')
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        if i and lw in small and not out[-1].endswith((':', '!', '?')):
            out.append(lw)
        else:
            out.append(w)
    return ' '.join(out)


#: Slips in the Open Hymnal's scores, and what they should have been.
_SCORE_SLIPS = {
    'Lk 24:50-35': 'Lk 24:50-53', 'MidWinter': 'Midwinter', 'We recieve Thee': 'We receive Thee',
    'to de * li- ver': 'to de- * li- ver', "Too see th'ap- roa- ching": "To see th'ap- proa- ching",
    'well- do- * * er. ': r'well\- do- * * er. ', 'is true- then this': r'is true\\- then this',
    'yeil- ding': 'yield- ing', 'far- off hymn': r'far\- off hymn', 'sa- ken,- We know': 'sa- ken, We know',
    'su- fice?': 'suf- fice?',
}


def scores() -> str:
    """The Open Hymnal's scores, without their slips."""
    with open(os.path.join(SRC, 'openhymnal.abc'), encoding='latin-1') as f:
        text = f.read()
    for was, now in _SCORE_SLIPS.items():
        if was not in text:
            sys.exit(f'not in the scores: {was}')
        text = text.replace(was, now)
    return text


def open_hymnal() -> list[dict]:
    text = scores()
    parts = re.split(r'\n(?=X:)', text)
    hymns = []
    meta_text = ''
    for part in parts:
        if not part.startswith('X:'):
            meta_text = part
            continue
        # A long hymn turns a page inside itself; the next hymn's page
        # header and footer follow the last page break.
        body, sep, tail = part.rpartition('%%newpage')
        if not sep:
            body, tail = part, ''
        meta = _oh_meta(meta_text)
        meta_text = tail
        title = re.search(r'^T:(.*)$', body, re.M).group(1).strip()
        credits = ' '.join(l[2:].strip() for l in body.splitlines() if l.startswith('C:'))
        where = f'Open Hymnal: {title}'
        meta['metre'] = _METRE_FIXES.get(title, meta['metre'])

        groups = _w_groups(body)
        full = max((len(g) for g in groups), default=0)
        # A refrain sung before the first stanza too stands before it in the
        # music: lines of one voice, then the stanzas' first numbered line.
        first_full = next((i for i, g in enumerate(groups) if len(g) == full), 0)
        opening: list[tuple[str, bool]] = []
        if full > 1 and first_full and re.match(r'\s*1\.', groups[first_full][0]):
            for g in groups[:first_full]:
                opening += _syllables(g[0])
            groups = groups[first_full:]
        counts = _metre_counts(meta['metre'])
        syl: list[list[tuple[str, bool]]] = [[] for _ in range(full)]
        refrain_syl: list[tuple[str, bool]] = []
        seen_full = False
        tail_groups = []
        refrain_head: list[tuple[str, bool]] = []
        partial_to: list[int] = []
        for gi, g in enumerate(groups):
            if len(g) == full:
                seen_full = True
                # A refrain can begin partway through a line of music: the
                # first stanza carries its words there and the others only
                # skip those notes ("*"). Those words start the refrain.
                last_full = all(len(x) < full for x in groups[gi + 1:]) \
                    and gi + 1 < len(groups)
                m = min((_trailing_skips(w) for w in g[1:]), default=0) \
                    if last_full else 0
                m = m if m >= 3 else 0      # a note or two is a melisma
                for k, w in enumerate(g):
                    s = _syllables(w)
                    if k == 0 and m and not _trailing_skips(w) and len(s) > m \
                            and _starts_line(s[-m][0]) and _ends_phrase(s[-m - 1][0]):
                        refrain_head += s[-m:]
                        s = s[:-m]
                    syl[k] += s
            elif len(g) < full and seen_full and all(len(x) < full for x in groups[gi:]) \
                    and not (len(g) > 1 and re.match(r'\s*\d+\.', g[0])) \
                    and not (len(g) > 1 and len(g) == len(partial_to)):
                tail_groups.append(g)
            else:
                # Shared words inside the stanza (one line: every stanza sings
                # it), or a part sung by some stanzas only. Such a part names
                # its stanzas ("2.~His bursting …"); a line without a number
                # goes to the stanza the line above it went to.
                if len(g) == 1:
                    for k in range(full):
                        syl[k] += _syllables(g[0])
                    continue
                nums = [re.match(r'\s*(\d+)\.', w) for w in g]
                if all(nums):
                    partial_to = [int(n.group(1)) - 1 for n in nums]
                elif len(partial_to) != len(g):
                    partial_to = list(range(len(g)))
                for w, k in zip(g, partial_to):
                    if 0 <= k < full:
                        syl[k] += _syllables(w)
        refrain_syl += refrain_head
        #: a stanza that ends its own way where the others sing the refrain
        #: ("5. Then evermore to be / Nearer to Thee!"), by stanza number
        endings: dict[int, list[tuple[str, bool]]] = {}
        for g in tail_groups:
            s = _syllables(g[0])
            refrain_syl += s
            for w in g[1:]:
                em = re.match(r'\s*(\d+)\.', w)
                if em:
                    endings.setdefault(int(em.group(1)), []).extend(
                        _strip_number(_syllables(w)))
        counts, alleluia = _metre_counts(meta['metre'])
        refrain: list[str] = []
        fell_back = False
        # A line under the music can hold two stanzas ("… Alleluia! 4. For
        # the Evangelists …"): part them at the number, and order the
        # stanzas by their numbers at the end.
        streams: list[tuple[int, list[tuple[str, bool]]]] = []
        for k in range(full):
            part: list[tuple[str, bool]] = []
            lead = re.match(r'^(\d+)\.', syl[k][0][0]) if syl[k] else None
            num = int(lead.group(1)) if lead else k + 1
            for i, sy in enumerate(syl[k]):
                m = re.match(r'^(\d+)\.', sy[0])
                if m and i and int(m.group(1)) != num:
                    streams.append((num, part))
                    part, num = [], int(m.group(1))
                elif m and i:
                    # the stanza's number again where its second half begins
                    sy = (_strip_number([sy]) or [('', False)])[0]
                part.append(sy)
            streams.append((num, part))
        numbered: list[tuple[int, list[str]]] = []
        for num, raw in streams:
            st = _strip_number(raw)
            if not st:
                continue
            # The refrain is sung after every stanza, so the metre counts it:
            # cut the stanza with the refrain after it, then part them.
            combo = st + refrain_syl
            # (and the one before it, where the book sings it first)
            cuts = _cut(opening + st, counts, alleluia) if opening else None
            if cuts and len(opening) in cuts:
                at = cuts.index(len(opening))
                refrain = _lines(opening, cuts[:at + 1])
                numbered.append((num, _lines(opening + st, cuts[at:])))
                continue
            cuts = _cut(combo, counts, alleluia)
            if cuts is None and refrain_syl:
                cuts = _cut(st, counts, alleluia)
                combo = st
            if cuts is None:
                fell_back = True
                combo = st + refrain_syl
                cuts = _phrases(combo)
            lines = _lines(combo, cuts)
            if combo is st or not refrain_syl:
                numbered.append((num, lines))
                continue
            # Part the stanza from the refrain at the syllable where the
            # refrain begins; a line that straddles it is split there, so
            # no word of either is lost.
            b = len(st)
            mine, theirs = [], []
            for x, y in zip(cuts, cuts[1:]):
                if y <= b:
                    mine.append(_join(combo[x:y]))
                elif x >= b:
                    theirs.append(_join(combo[x:y]))
                elif b - x <= 3 and _join(combo[x:y]).startswith(
                        _join(combo[x:b])) and (not refrain or refrain[0].startswith(
                            _join(combo[x:b]))):
                    # a pickup into the refrain ("It is | well with my soul"),
                    # the same words before every refrain
                    theirs.append(_join(combo[x:y]))
                else:
                    mine.append(_join(combo[x:b]))
                    theirs.append(_join(combo[b:y]))
            numbered.append((num, mine))
            if not refrain:
                refrain = theirs
        if refrain_syl and not refrain:
            refrain = _lines(refrain_syl, _phrases(refrain_syl))
        if opening and not refrain:
            # After the stanzas it is only named ("To Refrain"), or sung
            # again: the same words once are the refrain.
            refrain = _lines(opening, _cut(opening, counts, alleluia) or _phrases(opening))
        if fell_back:
            note('cut by sense', f'{where} [{meta["metre"] or "no metre"}]')
        for i, (n, ls) in enumerate(numbered):
            if n in endings:
                own = endings[n]
                numbered[i] = (n, ls + _lines(own, _phrases(own)))

        # stanzas printed after the music, each with its number
        block: list[str] = []
        num = len(numbered) + 1
        for line in body.splitlines() + ['W:']:
            if not line.startswith('W:'):
                continue
            w = _DELTA.sub('', line[2:].strip())
            if not w:
                if block:
                    numbered.append((num, block))
                    num += 1
                    block = []
                continue
            m = re.match(r'^(\d+)\.\s*', w)
            if m and not block:
                num = int(m.group(1))
            # one has a note's held syllable marked, with no note to hold
            block.append(' '.join((w[m.end():] if m else w).replace('_', '').split()))
        # A hymn set to two strains can have the refrain written out in some
        # stanzas and not in others: it is the refrain in all of them.
        for i, (n, ls) in enumerate(numbered):
            if refrain and len(ls) > len(refrain) and ls[-len(refrain):] == refrain:
                numbered[i] = (n, ls[:-len(refrain)])

        # order by number only where the numbers are the stanzas' own: a
        # score that sets two tunes numbers each part from 1 again
        nums = [n for n, _ls in numbered]
        if len(set(nums)) == len(nums):
            numbered.sort(key=lambda p: p[0])
        # the book's note where a stanza for the day goes ("2-18. Insert
        # appropriate verse") is not a stanza
        stanzas = [ls for _n, ls in numbered
                   if ls and not re.match(r'(?i)insert appropriate', ls[0])]
        even = _even_stanzas(stanzas, counts)
        if even != stanzas:
            note('recut to the metre', f'{where}: {[len(s) for s in stanzas]}')
            stanzas = even

        # "Music and Setting: 'Binghamton' …" credits the tune as "Music:" does;
        # two hymns label the words "Text:" rather than "Words:".
        pre = re.split(r'\bcopyright:', credits, flags=re.I)[0]
        words = re.search(r'(?:Words|Text):\s*(.*?)(?=\s+(?:(?:Music|Music and Setting|Setting|Tune):|Music \')|$)',
                          pre, re.I)
        music = re.search(r"Music(?: and Setting)?(?::| (?='))\s*(.*?)(?=\s+Setting:|$)",
                          pre, re.I)
        rights = credits.split('copyright:', 1)[1].strip() if 'copyright:' in credits else ''
        author, year, credit = _person(words.group(1)) if words else ('', '', '')
        credit = re.sub(r'\bby\s+by\b', 'by', credit)
        if title in _AUTHORS:
            author, credit = _AUTHORS[title], credit or words.group(1).strip().rstrip('.')
        tr = re.search(r'\b(?:[Tt]ranslation|[Tt]ranslated|[Tt]r\.)\s*(?:by\s+)?(?:composite\s+(?:of\s+)?)?'
                       r'([A-Z][^,;(\d]*?)\s*(?:[,;(]|\d|$)', credit)
        translator = tr.group(1).strip().rstrip('.').strip() if tr else ''
        if translator.lower().startswith(('circa', 'c ')):
            translator = ''
        if author.lower().startswith(('verse', 'stanza')):
            author = re.sub(r'^(verses?|stanzas?)\s+[\d\-, ]+,?\s*', '', author)
        tune, tune_by = '', ''
        if music:
            mt = music.group(1).strip()
            tm = re.match(r"^'([^']+)'(?:,?\s+or\s+'[^']+')*,?\s*(.*)$", mt)
            if tm:
                # the book's own note stays: "Ein Feste Burg (Rhythmic)" and
                # "(Isorhythmic)" are two tunes for one text
                tune = tm.group(1).strip()
                tune_by = tm.group(2).strip().rstrip('.')
            else:
                tune_by = mt.rstrip('.')
        # Only a notice on the words binds what the Hymnal shows; a
        # copyrighted setting or tune is music it does not print.
        words_bound = bool(re.search(
            r'(words|lyrics)[^.]*copyright|^copyright|this hymn \(lyrics', rights, re.I))
        notice = re.sub(r'\s*This score is a part of the Open Hymnal Project.*$', '',
                        rights).strip() if words_bound else ''
        rev = re.search(r'Open Hymnal Project,\s*(\d{4})\s+Revision', rights)
        hymns.append(_record(
            book='openhymnal', key=meta['number'] or title, title=_title_case(title),
            author=author, year=year, credit=credit, translator=translator,
            tune=tune, tune_by=tune_by,
            metre=meta['metre'], topic=meta['topic'],
            refs=refs_from(meta['scripture'], where) if meta['scripture'] else [],
            stanzas=stanzas, refrain=refrain, refrain_first=bool(opening),
            notice=notice,
            source=f'Open Hymnal Project, {rev.group(1)} revision' if rev else 'Open Hymnal Project'))
        if not stanzas:
            note('no words', where)
        lost = _lost_words(groups, body, hymns[-1])
        if lost:
            note('WORDS LOST', f'{where}: {" ".join(sorted(lost))}')
    return hymns


def _lost_words(groups: list[list[str]], body: str, rec: dict) -> set[str]:
    """Words under the music that the built hymn does not have: the check
    that no cut, refrain or stanza number has dropped any. A word the
    music splits across two lines is found inside the joined one."""
    def words(text: str) -> set[str]:
        return set(re.findall(r"[a-z’']+", text.lower()))
    src = ' '.join(_join(_strip_number(_syllables(w))) for g in groups for w in g)
    src = re.sub(r'(?i)insert appropriate verse', '', src)
    src += ' ' + ' '.join(_DELTA.sub('', l[2:]) for l in body.splitlines()
                          if l.startswith('W:'))
    out = words(' '.join(l for st in rec['stanzas'] for l in st) + ' '
                + ' '.join(rec.get('refrain', [])))
    return {w for w in words(src) - out if not any(w in o for o in out)}


# ── Watts ───────────────────────────────────────────────────────────────────

_METRE = re.compile(r'^(?:[CLSH]\. ?M\.(?: ?D\.)?|[\d,\s]+|\d+(?:st|nd|rd|th)\b.*|'
                    r'(?:Long|Common|Short|Peculiar|Particular) Metre.*)$', re.I)
_VERSES = re.compile(r'^vv?\.\s*(.*)$')
_PAUSE = re.compile(r'^PAUSE\b')


def _paragraphs(lines: list[str]) -> list[tuple[int, str]]:
    """(blank lines before, text) for each line that has text."""
    out, gap = [], 0
    for line in lines:
        if re.fullmatch(r'\s*_{5,}\s*', line):
            continue                       # the e-text's rule between items
        if line.strip():
            out.append((gap, line.strip()))
            gap = 0
        else:
            gap += 1
    return out


#: Misread letters in the text of Watts, and what is left of its own setting:
#: a first word in capitals, a footnote's mark.
_WATTS_SLIPS = {'Is al] that I require.': 'Is all that I require.',
                'Against our Maker\'s face.l': 'Against our Maker\'s face.]',
                '[COME, Jet us join a joyful tune,': '[Come, let us join a joyful tune,',
                'Give to {he Lord renown and power,': 'Give to the Lord renown and power,',
                'THE heav\'ns declare thy glory, Lord,': 'The heav\'ns declare thy glory, Lord,',
                'Isr\'el, rejoice, now Joshua* leads,': 'Isr\'el, rejoice, now Joshua leads,',
                'How holy is his way !"': 'How holy is his way!"',
                'And every pleasure dies ?': 'And every pleasure dies?'}


def watts() -> list[dict]:
    lines = open(os.path.join(SRC, 'watts.txt'), encoding='utf-8').read().split('\n')
    end = next(i for i, l in enumerate(lines) if l.strip() == 'Indexes and Tables')
    heads = [i for i in range(end)
             if re.match(r'^  (PSALM|HYMN|DOXOLOGY) ', lines[i])
             or re.match(r'^  END OF', lines[i])
             or lines[i].strip().startswith('Hymns, Book') or lines[i].strip() == 'Addendum']
    section = 'psalms'
    hymns = []
    seen: Counter = Counter()
    for n, i in enumerate(heads):
        head = lines[i].strip()
        if head.startswith('Hymns, Book'):
            section = {'Hymns, Book I': 'book1', 'Hymns, Book II': 'book2',
                       'Hymns, Book III': 'book3'}[head]
            continue
        if head == 'Addendum':
            section = 'other'
            continue
        if head.startswith('END OF'):
            continue
        stop = heads[n + 1] if n + 1 < len(heads) else end
        paras = _paragraphs(lines[i + 1:stop])
        # the heading block runs to the first line after two blank lines
        k = 0
        while k < len(paras) and not (k and paras[k][0] >= 2):
            k += 1
        header, body = [t for _g, t in paras[:k]], paras[k:]
        metre, verses, subject = '', '', []
        for t in header:
            if not metre and _METRE.match(t):
                metre = t
            elif not verses and _VERSES.match(t):
                verses = _VERSES.match(t).group(1)
            elif _PAUSE.match(t):
                continue
            else:
                subject.append(t)
        stanzas: list[list[str]] = []
        pauses: list[int] = []
        for gap, t in body:
            if _PAUSE.match(t):
                pauses.append(len(stanzas))
                continue
            if gap >= 2 or not stanzas:
                stanzas.append([])
            stanzas[-1].append(_WATTS_SLIPS.get(t.strip(), t))
        if len(stanzas) == 1 and len(stanzas[0]) > 8 and len(stanzas[0]) % 4 == 0 \
                and re.match(r'^[CLS]\. ?M\.$', metre):
            # printed without its stanza breaks (the addendum's one hymn)
            stanzas = [stanzas[0][j:j + 4] for j in range(0, len(stanzas[0]), 4)]
        # a heading like "PSALM 90 PART 1" or "HYMN 4 PART 2"
        hm = re.match(r'^(PSALM|HYMN|DOXOLOGY) (\d+)\s*(.*)$', head)
        kind, num, rest = hm.group(1), hm.group(2), hm.group(3).strip()
        label = {'PSALM': 'Psalm', 'HYMN': 'Hymn', 'DOXOLOGY': 'Doxology'}[kind] + ' ' + num
        if rest:
            label += ', ' + rest.lower().strip(' .')
        where = f'Watts {section} {head}'
        refs: list[dict] = []
        if kind == 'PSALM':
            ch = int(num)
            vm = re.match(r'(\d+)(?:\s*[-–]\s*(\d+))?', verses) if verses else None
            v1 = int(vm.group(1)) if vm else 0
            lab = f'Ps {ch}' + (f':{v1}' if v1 else '') + \
                (f'–{vm.group(2)}' if vm and vm.group(2) else '')
            refs.append({'label': lab, 'book': 'Psalms', 'chapter': ch, 'verse': v1})
        else:
            for t in subject:
                rm = re.search(r'((?:[123] )?[A-Z][a-z]+\.? \d+(?::[\d\-,ff ]+)?(?:[;,] ?(?:[123] )?[A-Z]?[a-z]*\.? ?\d+(?::[\d\-,ff ]+)?)*)\.?\s*$', t)
                if rm:
                    refs += refs_from(rm.group(1).replace('ff', ''), where)
        seen[(section, label)] += 1
        key = f'{section}-{kind.lower()}{num}' + (f'-{rest.lower().replace(" ", "")}' if rest else '')
        if seen[(section, label)] > 1:
            key += f'-{seen[(section, label)]}'
        if not stanzas:
            note('no words', where)
            continue
        book_name = {'psalms': 'The Psalms of David', 'book1': 'Hymns, Book I',
                     'book2': 'Hymns, Book II', 'book3': "Hymns, Book III (The Lord's Supper)",
                     'other': 'Other hymns'}[section]
        rec = _record(
            book='watts', key=key, title=_first_line_title(stanzas[0][0]),
            author='Isaac Watts', year='', label=f'{book_name} · {label}',
            metre=metre.replace(',', ' '), subject=' '.join(subject).rstrip('.'),    # its lines as the book wraps them
            refs=refs, stanzas=stanzas, source='Isaac Watts, The Psalms and Hymns (CCEL)')
        if pauses:
            rec['pauses'] = pauses
        hymns.append(rec)
    return hymns


def _first_line_title(line: str) -> str:
    """A hymn known by its first line: the line, without its closing comma
    or colon and any bracket the book opens it with."""
    t = line.strip().lstrip('[').rstrip(',;:—-').strip()
    return t


# ── Olney ───────────────────────────────────────────────────────────────────

_X = '{http://www.w3.org/1999/xhtml}'
_E = '{http://www.idpf.org/2007/ops}type'


def _text(el) -> str:
    """An element's text without its footnote marks, spaces closed up."""
    parts = []

    def walk(e):
        if e.get(_E) == 'noteref':
            if e.tail:
                parts.append(e.tail)
            return
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c)
        if e is not el and e.tail:
            parts.append(e.tail)
    walk(el)
    t = ''.join(parts).replace('\u2060', '')
    return re.sub(r'\s+', ' ', t).strip()


def olney() -> list[dict]:
    import xml.etree.ElementTree as ET
    hymns = []
    names = {1: 'Book I · On Select Texts of Scripture',
             2: 'Book II · On Occasional Subjects',
             3: 'Book III · On the Progress and Changes of the Spiritual Life'}
    for bk in (1, 2, 3):
        root = ET.parse(os.path.join(SRC, 'olney', f'book-{bk}.xhtml')).getroot()

        def visit(el, topic):
            typ = el.get(_E) or ''
            if el.tag == _X + 'section' and typ in ('division', 'z3998:section'):
                hg = next((c for c in el if c.tag in (_X + 'hgroup', _X + 'header')), None)
                h = next((c for c in el if re.fullmatch(re.escape(_X) + 'h[1-6]', c.tag)), None)
                if hg is not None:
                    t = next((p for p in hg.iter(_X + 'p') if p.get(_E) == 'title'), None)
                    if t is None:
                        t = next((c for c in hg.iter() if re.fullmatch(re.escape(_X) + 'h[1-6]', c.tag)), None)
                    if t is not None and _text(t):
                        topic = _text(t)
                elif h is not None and _text(h):
                    topic = _text(h)
            if el.tag == _X + 'section' and typ == 'z3998:hymn':
                hymns.append(_olney_hymn(el, bk, topic, names[bk]))
                return
            for c in el:
                visit(c, topic)
        visit(root, '')
    return hymns


def _olney_hymn(el, bk: int, topic: str, book_name: str) -> dict:
    head = el.find(_X + 'header')
    num = title = by = bridge = ''
    for e in head.iter():
        t = e.get(_E) or ''
        if t == 'z3998:ordinal' and not num:
            num = _text(e)
        elif t == 'title' and not title:
            title = _text(e).rstrip('.')
        elif t == 'contributors':
            by = _text(e).replace('By ', '')
        elif t == 'se:bridgehead':
            bridge = _text(e)
    stanzas = []
    for st in el.findall(_X + 'section'):
        for p in st.findall(_X + 'p'):
            lines = []
            for span in p.findall(_X + 'span'):
                cls = span.get('class') or ''
                level = int(cls[1:]) if re.fullmatch(r'i\d', cls) else 0
                lines.append('  ' * level + _text(span))
            if lines:
                # two stanzas carry their own number as a stray first word
                # ("3 Thy merciful restraint …" in stanza III)
                n = str(len(stanzas) + 1) + ' '
                if lines[0].startswith(n):
                    lines[0] = lines[0][len(n):]
                    note('stray stanza number removed', f'Olney {bk}.{num}')
                stanzas.append(lines)
    where = f'Olney {bk}.{num}'
    if title in ('', 'Another') and stanzas:
        # the Gloria Patri hymns have no title, and "Another" is on the text
        # of the hymn before it: known by their first line
        title = _first_line_title(stanzas[0][0])
        note('titled by first line', where)
    author = {'Newton': 'John Newton', 'Cowper': 'William Cowper'}.get(by, by)
    return _record(
        book='olney', key=f'{bk}-{num}', title=title, author=author, year='1779',
        label=f'{book_name} · Hymn {num}', topic=topic,
        refs=refs_from(bridge, where) if bridge else [],
        stanzas=stanzas, source='Olney Hymns (1779), Standard Ebooks edition')


# ── The record ──────────────────────────────────────────────────────────────

def _record(*, book: str, key: str, title: str, author: str, year: str,
            stanzas: list[list[str]], tune: str = '', tune_by: str = '',
            metre: str = '', topic: str = '', subject: str = '',
            label: str = '', credit: str = '', translator: str = '', refs: list[dict] | None = None,
            refrain: list[str] | None = None, refrain_first: bool = False, notice: str = '',
            source: str = '') -> dict:
    """One hymn. `stanzas` are lists of lines; a line may start with spaces,
    two per level of indent the book gives it. `notice` is the copyright
    notice the hymn must carry, empty when its words are public domain."""
    first = stanzas[0][0].strip() if stanzas and stanzas[0] else ''
    rec = {
        'id': f'{book}:{key}',
        'book': book,
        'title': title,
        'first': first,
        'author': author,
        'year': year,
        'stanzas': stanzas,
    }
    for k, v in (('label', label), ('credit', credit), ('translator', translator), ('subject', subject), ('tune', tune),
                 ('tune_by', tune_by), ('metre', metre), ('topic', topic),
                 ('refs', refs), ('refrain', refrain), ('refrain_first', refrain_first),
                 ('notice', notice),
                 ('source', source)):
        if v:
            rec[k] = v
    return rec


#: Words that begin with an apostrophe for the letters they drop, where any
#: other at the head of a word opens a quotation.
_ELIDED = re.compile(r"(?i)(?:tis|twas|twere|twill|twould|twixt|tween|gainst|neath|mid|midst|"
                     r"mong|mongst|scape|scapes|scaped|stablished|rase|til|till|fore|round|bove|cause|er|em|stead|ve|way|st|t|m)\b")

#: The scans' own slips, as the book they were typed from must have had them.
_SLIPS = {"'All this,\" says he": '"All this," says he', "''": '"', '“0 help': '“O help'}

#: Where a hyphen and a space are a dash, not a word the music divides.
_DASHES = re.compile(r'(?<=\w)\\?- (?=(?:Source|strangely|through|grace free|sweet|then this)\b)')


def _typeset(text: str) -> str:
    """Print's marks for the typewriter's: curly quotes and apostrophes, and
    a dash for the hyphen that stands for one. No word is changed."""
    text = text.replace('`', "'")
    for slip, right in _SLIPS.items():
        text = text.replace(slip, right)
    # "heavy\\- hearted": a word with its own hyphen, divided under the music
    text = _DASHES.sub('—', text)
    text = _hyphens(text)
    # a dash: "--", a hyphen after a stop (",- He"), or one that ends a line
    text = re.sub(r'\s*--+\s*', '—', text)
    text = re.sub(r'(?<=[,;:.!?])\s?-\s*', '—', text)
    text = re.sub(r'(?<=\w)-$', '—', text)
    text = re.sub(r'\s-\s', '—', text)
    out = []
    for i, c in enumerate(text):
        opens = (i == 0 or text[i - 1] in ' ([—"' or (c == '"' and text[i - 1] in "'‘")) \
            and i + 1 < len(text) and not text[i + 1].isspace()
        if c == '"':
            out.append('“' if opens else '”')
        elif c == "'":
            if opens and not _ELIDED.match(text[i + 1:]):
                note('opening quote', text)
                out.append('‘')
            else:
                out.append('’')
        else:
            out.append(c)
    return ''.join(out)


def _hyphens(text: str) -> str:
    """A word's own hyphen where the music divides the word at it
    ("loving\\- kindness" in the score's code is "loving-kindness")."""
    text = re.sub(r'(?<=\w)\\-(?=\w)', '—', text)
    text = re.sub(r'(?<=\w)\\?- (?=[a-z])', '-', text)
    return text.replace('\\-', '-')


def _set_type(h: dict) -> None:
    """_typeset() on every text of a hymn, except that words under copyright
    stay as their notice requires, "not altered", to the mark."""
    keys = ['title', 'author', 'credit', 'translator', 'subject', 'tune', 'tune_by', 'label']
    if h.get('notice'):
        h['stanzas'] = [[_hyphens(line) for line in st] for st in h['stanzas']]
    else:
        keys.append('first')
        h['stanzas'] = [[_typeset(line) for line in st] for st in h['stanzas']]
        if h.get('refrain'):
            h['refrain'] = [_typeset(line) for line in h['refrain']]
    for k in keys:
        if h.get(k):
            h[k] = _typeset(h[k])


#: Lines the writers themselves run on this way.
_RUNS_ON = ('All around us Lord we see a', 'Or just with uncertainty, Your',
            'Lord now Heal Thou', 'Eternal Strength, here Thou',
            'Toward Thy kingdom’s throne where Thou')

_OPENERS = frozenset(w.capitalize() for w in _RUN_ON - {'thee', 'which'}) | {
    'Ye', 'Thou', 'When', 'Where', 'Then', 'We', 'They'}


def _torn_line(line: str) -> bool:
    """Whether a printed line stops in the middle of a phrase: on "the", or
    on a small word whose capital opens the line after it ("so strong Ye")."""
    words = line.split()
    return len(words) > 1 and line not in _RUNS_ON and (
        words[-1] in ('a', 'an', 'the') or words[-1] in _OPENERS)


def _set_lines(hymns: list[dict]) -> None:
    """Give the hymns of lines.txt the line ends set there by hand."""
    def words(h: dict) -> Counter:
        text = ' '.join(l for st in h['stanzas'] + [h.get('refrain', [])] for l in st)
        # an Alleluia the score writes out in each stanza is the refrain's
        return Counter(w for w in text.split() if not w.startswith('Alleluia'))
    by_id = {h['id']: h for h in hymns}
    with open(os.path.join(HERE, 'lines.txt'), encoding='utf-8') as f:
        parts = re.split(r'^#(\S+) .*\n', f.read(), flags=re.M)[1:]
    for key, text in zip(parts[::2], parts[1::2]):
        h = by_id[f'openhymnal:{key}']
        before = words(h)
        stanzas = [st.split('\n') for st in text.strip().split('\n\n')]
        if stanzas[-1][0] == 'Refrain':
            h['refrain'] = stanzas.pop()[1:]
        h['stanzas'] = stanzas
        if words(h) != before:
            sys.exit(f"lines.txt changes the words of {h['id']}: "
                     f"{(words(h) - before) + (before - words(h))}")
    for h in hymns:
        for line in (l for st in h['stanzas'] + [h.get('refrain', [])] for l in st):
            if _torn_line(line):
                note('TORN LINE', f"{h['id']}: {line}")


def _mend(hymns: list[dict]) -> None:
    """Put right the slips of slips.txt."""
    by_id = {h['id']: h for h in hymns}
    with open(os.path.join(HERE, 'slips.txt'), encoding='utf-8') as f:
        slips = [line.rstrip('\n').split(' | ') for line in f if ' | ' in line]
    for key, was, now in slips:
        h = by_id[key]
        texts = [*h['stanzas'], h.get('refrain', [])]
        if sum(line.count(was) for st in texts for line in st) != 1:
            sys.exit(f'slips.txt: not once in {key}: {was}')
        for st in texts:
            st[:] = [line.replace(was, now) for line in st]
        for k in ('title', 'first'):
            h[k] = h[k].replace(was, now)


def main() -> None:
    hymns = open_hymnal() + watts() + olney()
    _checked(hymns)
    for h in hymns:
        # the metre's "4 4 7" parts one exclamation in two
        if h['title'] == 'My Savior\'s Love':
            h['refrain'] = re.sub(r'(How marvelous!)\n', r'\1 ', '\n'.join(h['refrain'])).split('\n')
        _set_type(h)
    _set_lines(hymns)
    more = []
    for d in (*hymnbooks.lutheran(), *hymnbooks.otterbein(), *hymnbooks.songs()):
        scripture = d.pop('scripture', '')
        more.append(_record(**d, refs=refs_from(scripture, f"{d['book']}:{d['key']}")))
        _set_type(more[-1])
    hymns += hymnbooks.without_repeats(more, hymns, note)
    _mend(hymns)
    print(len(hymns), 'hymns', dict(Counter(h['book'] for h in hymns)))
    for kind, items in REPORT.items():
        print(f'\n{kind}: {len(items)}')
        for it in items[:400]:
            print('  ', it)
    if REPORT.get('WORDS LOST'):
        sys.exit('words lost: not written')
    if REPORT.get('TORN LINE'):
        sys.exit('torn lines: not written (set them in lines.txt)')
    if '--write' in sys.argv:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'hymns': hymns}, f, ensure_ascii=False,
                      separators=(',', ':'))


if __name__ == '__main__':
    main()
