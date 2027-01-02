"""Interlinear data layer — TAGNT (Greek NT) and TAHOT (Hebrew OT).

Downloads STEPBible's Translators Amalgamated texts (Tyndale House
Cambridge, CC BY 4.0) and parses them into local SQLite databases, one
row per word: surface form, transliteration, context-sensitive English
gloss, disambiguated Strong's, morphology (Robinson / OSHM), lemma and
lexical gloss.

Greek: the rendered stream is the Nestle-Aland text (type markers
containing N/n, and the two passages it prints in double brackets);
TR/Byz-only words are stored but not rendered. Each row
also keeps TAGNT's apparatus: which editions carry the word, the other
tradition's reading where one exists, and the source's own note. The
interlinear's Variants chip and the passage export read them through
`apparatus()`.

Hebrew: the rendered stream is Leningrad plus Qere readings plus the
verses Leningrad omits but the KJV-shaped app-space carries (type L/Q/R;
X-typed insertion rows are stored but not rendered). A Qere row keeps the
Ketiv, the form the scribes wrote, in its variants column; the
interlinear's Ketiv chip shows it under the read form (`ketiv()`).

References: both files count verses as the NRSV does and add the other
numberings in brackets; `[17.14]` is the King James one, which is the app's.
Words are numbered in the order they come, since the files' own numbers can
start again inside a verse. Surface forms arrive morpheme-slashed with
backslash-escaped punctuation and parashah markers — cleaned at parse.

STEPBible asks that the data be fetched from their repository rather
than re-hosted, so installation streams from raw.githubusercontent.com —
the same at-install pattern as the OpenBible downloads in open_data.py.
"""
import logging
import os
import re
import sqlite3
import threading
import unicodedata
import zlib
from typing import Callable, NamedTuple, Optional

import paths
from i18n import _, C_

_log = logging.getLogger('scriptura.interlinear')

_BASE = ('https://raw.githubusercontent.com/STEPBible/STEPBible-Data/'
         'master/Translators%20Amalgamated%20OT%2BNT/')

GREEK = 'InterlinearGreek'
HEBREW = 'InterlinearHebrew'

# Stamped in PRAGMA user_version at build. 2 added the apparatus columns
# (variant, note: the Greek editions' other readings and notes, the
# Hebrew Ketiv); a database from before is migrated to answer every query
# with them empty, and needs_rebuild() tells the Module Manager a
# re-download would fill them. 3 holds the 355 words older builds left out
# and the two bracketed passages in the reading stream.
SCHEMA_VERSION = 3

ATTRIBUTION = 'STEPBible / Tyndale House Cambridge'
SOURCE_URL = 'https://stepbible.github.io/STEPBible-Data/'

_GREEK_BOOKS = {
    'Mat': 'Matthew', 'Mrk': 'Mark', 'Luk': 'Luke', 'Jhn': 'John',
    'Act': 'Acts', 'Rom': 'Romans', '1Co': '1 Corinthians',
    '2Co': '2 Corinthians', 'Gal': 'Galatians', 'Eph': 'Ephesians',
    'Php': 'Philippians', 'Col': 'Colossians', '1Th': '1 Thessalonians',
    '2Th': '2 Thessalonians', '1Ti': '1 Timothy', '2Ti': '2 Timothy',
    'Tit': 'Titus', 'Phm': 'Philemon', 'Heb': 'Hebrews', 'Jas': 'James',
    '1Pe': '1 Peter', '2Pe': '2 Peter', '1Jn': '1 John', '2Jn': '2 John',
    '3Jn': '3 John', 'Jud': 'Jude', 'Rev': 'Revelation',
}

_HEBREW_BOOKS = {
    'Gen': 'Genesis', 'Exo': 'Exodus', 'Lev': 'Leviticus',
    'Num': 'Numbers', 'Deu': 'Deuteronomy', 'Jos': 'Joshua',
    'Jdg': 'Judges', 'Rut': 'Ruth', '1Sa': '1 Samuel', '2Sa': '2 Samuel',
    '1Ki': '1 Kings', '2Ki': '2 Kings', '1Ch': '1 Chronicles',
    '2Ch': '2 Chronicles', 'Ezr': 'Ezra', 'Neh': 'Nehemiah',
    'Est': 'Esther', 'Job': 'Job', 'Psa': 'Psalms', 'Pro': 'Proverbs',
    'Ecc': 'Ecclesiastes', 'Sng': 'Song of Solomon', 'Isa': 'Isaiah',
    'Jer': 'Jeremiah', 'Lam': 'Lamentations', 'Ezk': 'Ezekiel',
    'Dan': 'Daniel', 'Hos': 'Hosea', 'Jol': 'Joel', 'Amo': 'Amos',
    'Oba': 'Obadiah', 'Jon': 'Jonah', 'Mic': 'Micah', 'Nam': 'Nahum',
    'Hab': 'Habakkuk', 'Zep': 'Zephaniah', 'Hag': 'Haggai',
    'Zec': 'Zechariah', 'Mal': 'Malachi',
}


class Word(NamedTuple):
    verse: int
    pos: int
    surface: str
    translit: str
    gloss: str
    strongs: str        # normalized primary Strong's, e.g. 'G1080' / 'H7225'
    strongs_all: str    # space-joined normalized list (compounds/affix chains)
    morph: str          # Robinson code(s) / OSHM chain
    lemma: str
    lemma_gloss: str
    # The apparatus fields, filled by load_chapter_full; load_chapter
    # answers with the reading stream only and leaves them at rest.
    in_stream: bool = True
    wtype: str = ''
    editions: str = ''
    variant: str = ''
    note: str = ''


class VariantWord(NamedTuple):
    """A word as the apparatus sees it: what it says, and who attests it.

    `editions` is TAGNT's own list, `+`-joined — e.g.
    `NA28+NA27+Tyn+SBL+WH+Treg+TR+Byz` for a word every edition carries, or
    `Treg+TR+Byz` for one the critical text omits. `in_stream` is whether the
    reading text renders it.
    """
    verse: int
    pos: int
    surface: str
    gloss: str
    editions: str
    in_stream: bool
    wtype: str = ''
    variant: str = ''   # TAGNT's "Meaning variants" column, raw
    note: str = ''      # TAGNT's "Variant Notes" column, tags stripped


class Reading(NamedTuple):
    """What another edition reads in place of a word: `parse_reading`'s
    view of `υἱός (T=huios) son - G5207=N-NSM in: Tyn+TR+Byz`. `minor` is
    TAGNT's own judgement (a lower-case marker): a difference too small to
    change a translation."""
    surface: str
    translit: str
    gloss: str
    editions: str
    minor: bool


class Apparatus(NamedTuple):
    """The three lines a word can show under the Variants chip. Each is ''
    when there is nothing to say. `editions` names who carries a word the
    critical text omits, or who lacks a word it carries (led by −);
    `reading` is the other tradition's word; `note` is a sentence for the
    tooltip."""
    editions: str
    reading: str
    note: str


class ParsedRow(NamedTuple):
    book: str
    chapter: int
    verse: int
    pos: int
    wtype: str
    surface: str
    translit: str
    gloss: str
    strongs: str
    strongs_all: str
    strongs_ext: str
    morph: str
    lemma: str
    lemma_gloss: str
    editions: str
    rendered: bool
    variant: str = ''
    note: str = ''


# `Mat.17.15[17.14]#01=NKO`: the NRSV's number, then the King James one in
# square brackets where it differs. Round and curly brackets hold the numbers
# of Nestle-Aland or the Hebrew, and of a few others.
_REF_RE = re.compile(
    r'^([0-9A-Za-z]{2,3})\.(\d+)\.(\d+)'
    r'(?:\([0-9.]+\)|\{[0-9.]+\}|\[(\d+)\.(\d+)\])*#(\d+)=(\S+)$')
# The same numbers repeated at the head of a gloss: `[14] I have written`.
_GLOSS_NUMBER_RE = re.compile(r'^[\[{(]\d+(?:\.\d+)?b?[\]})]\s*')
_SURFACE_RE = re.compile(r'^(.*?)\s*\(([^)]*)\)\s*$')
_NORM_STRONGS_RE = re.compile(r'^([GH])0*(\d+)', re.IGNORECASE)
_PARASHAH_RE = re.compile(r'\s+[פס]$')


def _norm_strongs(ext: str) -> str:
    """'G0011' / 'G2424G' / 'H7225G' → the app's plain form ('G11' /
    'G2424' / 'H7225'): letter + digits with leading zeros stripped,
    disambiguation suffix dropped — the key shape lookup_strong expects."""
    s = ext.strip()
    m = _NORM_STRONGS_RE.match(s)
    if not m:
        return s.upper()
    return m.group(1).upper() + m.group(2)


def _parse_ref(field: str, books: dict[str, str]
               ) -> Optional[tuple[str, int, int, int, str]]:
    """(book, chapter, verse, word number, type) in the app's numbering."""
    m = _REF_RE.match(field.strip())
    if not m or m.group(1) not in books:
        return None
    code, chapter, verse, kjv_ch, kjv_v, pos, wtype = m.groups()
    return (books[code], int(kjv_ch or chapter), int(kjv_v or verse),
            int(pos), wtype)


def in_na_stream(wtype: str) -> bool:
    """Whether a Greek type marker (NKO, N(k)O, K, ko…) places the word
    in the NA-equivalent text — any N, parenthesised or not, any case."""
    return 'n' in wtype.lower()


def _in_double_brackets(book: str, chapter: int, verse: int) -> bool:
    """Mark 16:9–20 and John 7:53–8:11. Nestle-Aland prints both, in double
    brackets, and the type markers leave them out of its text."""
    return ((book == 'Mark' and chapter == 16 and verse >= 9)
            or (book == 'John' and (chapter, verse) >= (7, 53)
                and (chapter, verse) <= (8, 11)))


#: Mark's bracket closes on an amen Nestle-Aland does not have; its own last
#: word takes it.
_MARK_CLOSES = ('Mark', 16, 20, 16)


def parse_line(line: str) -> Optional[ParsedRow]:
    """One TAGNT (Greek) data line → ParsedRow, or None for headers/
    comments/blank lines. Pure — unit-tested against real rows."""
    # The shipped files carry decomposed (NFD) Greek; the app's SWORD texts
    # and lexicon keys are NFC — normalize once at parse time.
    fields = unicodedata.normalize('NFC', line.rstrip('\n')).split('\t')
    if len(fields) < 6:
        return None
    ref = _parse_ref(fields[0], _GREEK_BOOKS)
    if ref is None:
        return None
    book, chapter, verse, pos, wtype = ref

    sm = _SURFACE_RE.match(fields[1].strip())
    if sm:
        surface, translit = sm.group(1), sm.group(2)
    else:
        surface, translit = fields[1].strip(), ''
    # TAGNT embeds paragraph/line markers in surface forms (Ἰακώβ.¶) —
    # layout metadata, not text; [brackets] are text-critical and kept.
    surface = surface.replace('¶', '').replace('¬', '').strip()

    gloss = _GLOSS_NUMBER_RE.sub('', fields[2].strip())

    rendered = in_na_stream(wtype)
    if not rendered and _in_double_brackets(book, chapter, verse):
        rendered = bool({'NA27', 'NA28'} & set(editions_of(fields[5])))
        if not rendered:
            surface = surface.replace('[[', '').replace(']]', '')
        elif (book, chapter, verse, pos) == _MARK_CLOSES:
            surface += ']]'
    surface = surface.replace('[[', '⟦').replace(']]', '⟧')

    # Grammar: 'G1080=V-AAI-3S' or compounds 'G1473=P-1NS + G2532=CONJ'.
    exts, morphs = [], []
    for pair in fields[3].split(' + '):
        left, _sep, right = pair.strip().partition('=')
        if left:
            exts.append(left.strip())
            morphs.append(right.strip())
    strongs_all = ' '.join(_norm_strongs(e) for e in exts)
    strongs = strongs_all.split(' ')[0] if strongs_all else ''

    # Lemma: 'γεννάω=to beget'; spelling variants list the forms
    # comma-separated ('Δαυείδ, Δαυίδ, Δαβίδ=David') — keep the first.
    lemma_field, _sep, lemma_gloss = fields[4].partition('=')
    lemma = lemma_field.split(',')[0].strip()

    # Column 6 is the other tradition's reading, column 13 the source's
    # note on it — the apparatus. Both are absent on most rows.
    variant = fields[6].strip() if len(fields) > 6 else ''
    note = _clean_note(fields[13]) if len(fields) > 13 else ''

    return ParsedRow(
        book=book, chapter=chapter, verse=verse, pos=pos,
        wtype=wtype, surface=surface, translit=translit, gloss=gloss,
        strongs=strongs, strongs_all=strongs_all,
        strongs_ext=' '.join(exts), morph=' '.join(m for m in morphs if m),
        lemma=lemma, lemma_gloss=lemma_gloss.strip(),
        editions=fields[5].strip(), rendered=rendered,
        variant=variant, note=note,
    )


_TAG_RE = re.compile(r'</?i>')


def _clean_note(raw: str) -> str:
    """A TAGNT note without its <i> tags and doubled spaces; the leading
    `v` (a different reading) or `^` (added text) marker is kept."""
    return ' '.join(_TAG_RE.sub('', raw).split())


_BRACED_RE = re.compile(r'\{(H\d+[A-Za-z]?)\}')
_HSTRONG_RE = re.compile(r'H\d+')
#: STEPBible's own numbers for prefixes, suffixes and points start here. They
#: are not Strong's, and no lexicon has an entry for them.
_FIRST_AFFIX = 9000
# An ending English puts before the word: kept to it with a hyphen, as printed
# interlinears do ("shepherd-my").
_ENDING_RE = re.compile(r'^(my|your|his|its|our|their)\b')


def _join_gloss(raw: str, morph: str) -> str:
    """`and/ from/ sin/ my` → 'and from sin-my'."""
    parts = [' '.join(p.split()) for p in raw.split('/')]
    parts = [p for p in parts if p]
    if len(parts) > 1:
        tags = morph.split('/')
        noun = len(tags) > 1 and tags[-2].lstrip('HA')[:1] in ('N', 'A')
        last = parts[-1]
        if (_ENDING_RE.match(last) or (last == 'her' and noun)
                or (last == 'the' and tags[-1] == 'Ta')):
            parts[-2:] = [f'{parts[-2]}-{last}']
        elif last[0] in '!-':
            parts[-2:] = [parts[-2] + last]
    return ' '.join(parts)


_SUPPLIED_RE = re.compile(r'<[^>]*>')


def gloss_text(gloss: str) -> tuple[str, bool]:
    """(the gloss as a reader sees it, whether the word marks the object).

    The source puts in angle brackets what is in the original and best left
    out of English: 'to <the> me', 'wood<s>', and '<obj.>' for את, which
    marks the definite object. A gloss that is one such word stays, for the
    page to set apart; '<obj.>' is jargon to a reader and never shows."""
    marker = '<obj.>' in gloss
    bare = ' '.join(_SUPPLIED_RE.sub('', gloss).split())
    if not bare.strip('.,;·') and not marker:
        return gloss, False
    return bare, marker
# Lemma breakdown, braced content word: {H7225G=רֵאשִׁית=: beginning»first:…}
_HEB_LEMMA_RE = re.compile(r'\{H\d+[A-Za-z]?=([^=]*)=([^}]*)\}')


def parse_line_hebrew(line: str) -> Optional[ParsedRow]:
    """One TAHOT (Hebrew) data line → ParsedRow, or None. Pure.

    Surface forms are morpheme-slashed (בְּ/רֵאשִׁ֖ית) with
    backslash-escaped trailing punctuation and parashah markers
    (צֽוּר\\׃\\ \\פ) — joined and cleaned here. The strongs chain marks
    the content word in braces ({H7225G}); H9xxx affix pseudo-numbers
    (prefixes/suffixes) are kept in strongs_ext but excluded from the
    clickable strongs_all (no lexicon carries them)."""
    fields = unicodedata.normalize('NFC', line.rstrip('\n')).split('\t')
    if len(fields) < 12:
        return None
    ref = _parse_ref(fields[0], _HEBREW_BOOKS)
    if ref is None:
        return None
    book, chapter, verse, pos, wtype = ref

    surface = fields[1].replace('\\', '').replace('/', '').strip()
    # Parashah layout markers (petuchah פ / setumah ס) trail the last word
    # of a paragraph after a space — layout, not text; sof pasuq is kept.
    surface = _PARASHAH_RE.sub('', surface).strip()

    translit = fields[2].replace('/', '').strip()
    gloss = _join_gloss(fields[3], fields[5].strip())

    chain = fields[4].strip()
    braced = _BRACED_RE.findall(chain)
    strongs = _norm_strongs(braced[0]) if braced else ''
    # Clickable numbers: real Strong's only. A preposition with its pronoun
    # ("to him") has none, though the source braces one of its own.
    all_norm = []
    for tok in _HSTRONG_RE.findall(chain):
        n = _norm_strongs(tok)
        if int(n[1:]) < _FIRST_AFFIX and n not in all_norm:
            all_norm.append(n)
    strongs_all = ' '.join(all_norm)
    if strongs not in all_norm:
        strongs = ''
    if not strongs and strongs_all:
        strongs = strongs_all.split(' ')[0]

    morph = fields[5].strip()

    lemma, lemma_gloss = '', ''
    lm = _HEB_LEMMA_RE.search(fields[11])
    if lm:
        lemma = lm.group(1).strip()
        # Gloss tail like ': beginning»first:1_beginning' — take the text
        # before the »-alternatives, minus the leading punctuation.
        lemma_gloss = lm.group(2).split('»')[0].lstrip(':').strip()

    # Column 6 holds the variants — the Ketiv under a Qere word among them
    # (`K= 'a.cho.ta/i (אַחוֹתַ/י) "sister/ my" (…)`), read by
    # parse_hebrew_variants. Column 7's spelling variants are not kept:
    # the source says they change nothing and does not lay them out.
    variant = fields[6].strip() if len(fields) > 6 else ''

    return ParsedRow(
        book=book, chapter=chapter, verse=verse, pos=pos,
        wtype=wtype, surface=surface, translit=translit, gloss=gloss,
        strongs=strongs, strongs_all=strongs_all, strongs_ext=chain,
        morph=morph, lemma=lemma, lemma_gloss=lemma_gloss,
        editions='', rendered=not wtype.startswith('X'), variant=variant,
    )


# ── Module registry ───────────────────────────────────────────────────────────

def _tagnt(name: str) -> str:
    return (_BASE + 'TAGNT%20' + name +
            '%20-%20Translators%20Amalgamated%20Greek%20NT%20-%20'
            'STEPBible.org%20CC-BY.txt')


def _tahot(name: str) -> str:
    return (_BASE + 'TAHOT%20' + name +
            '%20-%20Translators%20Amalgamated%20Hebrew%20OT%20-%20'
            'STEPBible.org%20CC%20BY.txt')


_MODULES: dict[str, dict] = {
    GREEK: {
        'db': os.path.join(paths.open_data_dir(), 'interlinear_greek.sqlite'),
        'urls': [_tagnt('Mat-Jhn'), _tagnt('Act-Rev')],
        'parse': parse_line,
        'books': list(_GREEK_BOOKS.values()),
        'min_words': 100_000,
    },
    HEBREW: {
        'db': os.path.join(paths.open_data_dir(), 'interlinear_hebrew.sqlite'),
        'urls': [_tahot('Gen-Deu'), _tahot('Jos-Est'),
                 _tahot('Job-Sng'), _tahot('Isa-Mal')],
        'parse': parse_line_hebrew,
        'books': list(_HEBREW_BOOKS.values()),
        'min_words': 250_000,
    },
}

# Tests monkeypatch these per-module DB paths (never env vars — paths
# bind at import).
_DB_FILES = {name: spec['db'] for name, spec in _MODULES.items()}


def is_interlinear_module(name: str) -> bool:
    return name in _MODULES


def is_hebrew(name: str) -> bool:
    return name == HEBREW


def module_for(book: str) -> Optional[str]:
    """The interlinear that covers `book`, installed or not; None for a book
    outside both, such as Sirach."""
    return next((n for n, spec in _MODULES.items() if book in spec['books']),
                None)


def is_installed(name: str) -> bool:
    return name in _MODULES and os.path.exists(_DB_FILES[name])


def module_names() -> list[str]:
    return [n for n in _MODULES if is_installed(n)]


def display_name(name: str) -> str:
    if name == HEBREW:
        return _('Interlinear — Hebrew OT')
    return _('Interlinear — Greek NT')


# ── Installation ──────────────────────────────────────────────────────────────

def download_and_build(
        name: str,
        on_progress: Optional[Callable[[int, int], None]] = None) -> None:
    """Stream a module's source files and build its SQLite database.
    Raises on failure. on_progress(bytes_done, bytes_total) follows the
    open_data contract (total may be 0); rows are parsed as bytes stream
    in, so the byte scale tracks the whole build except the final
    count-check/commit. Atomic: builds to a .tmp sibling, os.replace."""
    spec = _MODULES[name]
    db_file = _DB_FILES[name]
    parse = spec['parse']
    os.makedirs(os.path.dirname(db_file), exist_ok=True)
    tmp = f'{db_file}.{os.getpid()}.{threading.get_ident()}.tmp'
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = sqlite3.connect(tmp)
    try:
        conn.execute('''
            CREATE TABLE words (
                book TEXT NOT NULL, chapter INTEGER NOT NULL,
                verse INTEGER NOT NULL, pos INTEGER NOT NULL,
                wtype TEXT NOT NULL, in_stream INTEGER NOT NULL,
                surface TEXT NOT NULL, translit TEXT NOT NULL,
                gloss TEXT NOT NULL,
                strongs TEXT NOT NULL, strongs_all TEXT NOT NULL,
                strongs_ext TEXT NOT NULL, morph TEXT NOT NULL,
                lemma TEXT NOT NULL, lemma_gloss TEXT NOT NULL,
                editions TEXT NOT NULL,
                variant TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (book, chapter, verse, pos)
            ) WITHOUT ROWID''')
        conn.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')

        done_bytes = 0
        # The HEAD pre-flight only serves progress scaling — skip the
        # round trips when nobody is listening.
        totals = _content_lengths(spec['urls']) if on_progress else []
        total_bytes = sum(totals) if totals and all(totals) else 0
        batch: list[tuple[object, ...]] = []
        seen: dict[tuple[str, int, int], int] = {}

        def push(row: ParsedRow) -> None:
            verse = (row.book, row.chapter, row.verse)
            seen[verse] = seen.get(verse, 0) + 1
            batch.append((
                *verse, seen[verse],
                row.wtype, int(row.rendered),
                row.surface, row.translit, row.gloss,
                row.strongs, row.strongs_all, row.strongs_ext,
                row.morph, row.lemma, row.lemma_gloss, row.editions,
                row.variant, row.note))

        import urllib.request
        for url in spec['urls']:
            # Ask for gzip: the raw text compresses ~5× (the Hebrew set is
            # 70 MB plain, ~14 MB on the wire), and GitHub's CDN honours it.
            # urllib doesn't negotiate encodings itself, so decompress the
            # stream by hand; file:// test URLs have no Content-Encoding
            # and pass through untouched.
            req = urllib.request.Request(
                url, headers={'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=60) as resp:
                gz = (resp.headers.get('Content-Encoding') or '') == 'gzip'
                decomp = zlib.decompressobj(16 + zlib.MAX_WBITS) if gz \
                    else None
                expected = int(resp.headers.get('Content-Length') or 0)
                received = 0
                buf = b''
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        if decomp is not None:
                            buf += decomp.flush()
                        break
                    received += len(chunk)
                    done_bytes += len(chunk)   # wire bytes — matches totals
                    buf += decomp.decompress(chunk) if decomp else chunk
                    *lines, buf = buf.split(b'\n')
                    for raw in lines:
                        row = parse(raw.decode('utf-8', 'replace'))
                        if row is not None:
                            push(row)
                    if len(batch) >= 2000:
                        conn.executemany(
                            'INSERT INTO words VALUES '
                            '(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', batch)
                        batch.clear()
                    if on_progress:
                        try:
                            on_progress(done_bytes, total_bytes)
                        except Exception:
                            _log.exception('progress callback failed')
                row = parse(buf.decode('utf-8', 'replace'))
                if row is not None:
                    push(row)
                # A connection that drops ends the stream like the end of
                # the file, and a book or two would be missing in silence.
                if ((expected and received < expected)
                        or (decomp is not None and not decomp.eof)):
                    raise ValueError(f'{name} download ended early: {url}')
        if batch:
            conn.executemany(
                'INSERT INTO words VALUES '
                '(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', batch)
        # Guard against a truncated or wrong-file download building an
        # empty shell that is_installed() would then report as ready.
        count = conn.execute('SELECT COUNT(*) FROM words').fetchone()[0]
        if count < spec['min_words']:
            raise ValueError(
                f'{name} parse produced only {count} words; refusing install')
        missing = set(spec['books']) - {book for book, _c, _v in seen}
        if missing:
            raise ValueError(f'{name} has no {sorted(missing)}; refusing install')
        conn.commit()
    except BaseException:
        conn.close()
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    conn.close()
    os.replace(tmp, db_file)
    _close_thread_conn(name)
    with _migrate_lock:
        _migrated.discard(name)
    _chapter_count_cache.pop(name, None)
    _needs_rebuild_cache.pop(name, None)


def _content_lengths(urls: list[str]) -> list[int]:
    """Content-Length of each source file (0 where the server omits it) —
    lets a multi-file download report one continuous progress scale.
    Asks for gzip like the download itself, so the totals match the wire
    bytes the progress counter accumulates."""
    import urllib.request
    sizes = []
    for url in urls:
        try:
            req = urllib.request.Request(
                url, method='HEAD', headers={'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=15) as resp:
                sizes.append(int(resp.headers.get('Content-Length') or 0))
        except Exception:
            _log.info('download size unknown for %s', url, exc_info=True)
            sizes.append(0)
    return sizes


def remove(name: str) -> None:
    _close_thread_conn(name)
    with _migrate_lock:
        _migrated.discard(name)
    _chapter_count_cache.pop(name, None)
    _needs_rebuild_cache.pop(name, None)
    if name in _DB_FILES and os.path.exists(_DB_FILES[name]):
        os.remove(_DB_FILES[name])


# ── Queries ───────────────────────────────────────────────────────────────────
# Thread-local read-only connections keyed by (db_file, mtime_ns, size), so
# chapter loads and lemma scans avoid reopening SQLite while still picking up
# rebuilds, removals, and test monkeypatches.

_migrated: set[str] = set()     # module names migrated this process
# Two panes can load chapters concurrently (dual-pane session restore);
# without the lock both threads pass the flag check and race the ALTER on
# separate connections — the loser raises OperationalError.
_migrate_lock = threading.Lock()
_conn_local = threading.local()
_chapter_count_cache: dict[str, tuple[tuple[str, int, int], dict[str, int]]] = {}
_needs_rebuild_cache: dict[str, tuple[tuple[str, int, int], bool]] = {}


def _close_thread_conn(name: str) -> None:
    conns: Optional[dict[str, tuple[tuple[str, int, int], sqlite3.Connection]]] = getattr(
        _conn_local, 'conns', None)
    if not conns or name not in conns:
        return
    _sig, conn = conns.pop(name)
    try:
        conn.close()
    except sqlite3.Error:
        pass


def _open_ro(name: str, *, migrate: bool = True) -> Optional[sqlite3.Connection]:
    if name not in _DB_FILES:
        return None
    db_file = _DB_FILES[name]
    try:
        st = os.stat(db_file)
    except OSError:
        _close_thread_conn(name)
        return None
    if migrate and name not in _migrated:
        try:
            wconn = sqlite3.connect(db_file)
            try:
                _migrate(wconn, name)
            finally:
                wconn.close()
        except sqlite3.Error as exc:
            _log.warning('interlinear %s migration failed: %s', name, exc)
            _close_thread_conn(name)
            return None
        try:
            st = os.stat(db_file)
        except OSError:
            _close_thread_conn(name)
            return None
    sig = (db_file, st.st_mtime_ns, st.st_size)
    conns: Optional[dict[str, tuple[tuple[str, int, int], sqlite3.Connection]]] = getattr(
        _conn_local, 'conns', None)
    if conns is None:
        conns = {}
        _conn_local.conns = conns
    hit = conns.get(name)
    if hit is not None and hit[0] == sig:
        return hit[1]
    _close_thread_conn(name)
    uri_path = db_file.replace('%', '%25').replace('?', '%3F').replace('#', '%23')
    try:
        conn = sqlite3.connect(f'file:{uri_path}?mode=ro', uri=True)
    except sqlite3.Error as exc:
        _log.warning('could not open interlinear %s: %s', name, exc)
        return None
    conns[name] = (sig, conn)
    return conn


def _migrate(conn: sqlite3.Connection, name: str) -> None:
    """One-shot cleanup of databases built before the current schema —
    saves an existing install the re-download. Gated on cheap probes so
    clean databases pay a LIMIT-1 scan per process.

    Greek: parse_line once left TAGNT's ¶/¬ layout markers in surfaces,
    and a column was renamed. Both: schema 2's columns are added empty —
    the data is in the raw files, not on disk — so user_version stays
    below SCHEMA_VERSION and needs_rebuild() keeps offering the update."""
    if name in _migrated:
        return
    with _migrate_lock:
        if name in _migrated:
            return
        cols = [r[1] for r in conn.execute('PRAGMA table_info(words)')]
        if 'in_na' in cols:
            conn.execute('ALTER TABLE words RENAME COLUMN in_na TO in_stream')
            conn.commit()
        for col in ('variant', 'note'):
            if col not in cols:
                conn.execute(
                    f"ALTER TABLE words ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
                conn.commit()
        if name == GREEK:
            dirty = conn.execute(
                "SELECT 1 FROM words WHERE surface LIKE '%¶%' "
                "OR surface LIKE '%¬%' LIMIT 1").fetchone()
            if dirty:
                conn.execute(
                    "UPDATE words SET surface = TRIM(REPLACE(REPLACE("
                    "surface, '¶', ''), '¬', '')) "
                    "WHERE surface LIKE '%¶%' OR surface LIKE '%¬%'")
                conn.commit()
        elif conn.execute("SELECT 1 FROM words WHERE strongs GLOB "
                          "'H9[0-9][0-9][0-9]' LIMIT 1").fetchone():
            # The source's own numbers for prefixes and suffixes, once kept
            # as Strong's: a press on one opened an empty entry.
            conn.execute("UPDATE words SET strongs = '' WHERE strongs GLOB "
                         "'H9[0-9][0-9][0-9]'")
            conn.commit()
        _migrated.add(name)


def load_chapter(name: str, book: str, chapter: int) -> list[Word]:
    """The rendered-stream words of one chapter, in canonical order."""
    conn = _open_ro(name)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            'SELECT verse, pos, surface, translit, gloss, strongs, '
            'strongs_all, morph, lemma, lemma_gloss FROM words '
            'WHERE book=? AND chapter=? AND in_stream=1 '
            'ORDER BY verse, pos',
            (book, chapter)).fetchall()
    except sqlite3.Error as exc:
        _log.warning('interlinear %s read failed for %s %s: %s',
                     name, book, chapter, exc)
        _close_thread_conn(name)
        return []
    return [Word(*r) for r in rows]


def verse_morphs(name: str, book: str, chapter: int, verse: int,
                 strongs: str) -> list[str]:
    """The distinct parsing codes of one word in one verse. The words only
    other editions carry answer when the main text does not have it."""
    conn = _open_ro(name)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            'SELECT morph, in_stream FROM words '
            'WHERE book=? AND chapter=? AND verse=? AND morph != \'\' '
            "AND instr(' ' || strongs || ' ' || strongs_all || ' ', ?) > 0 "
            'ORDER BY pos', (book, chapter, verse, f' {strongs} ')).fetchall()
    except sqlite3.Error as exc:
        _log.warning('interlinear %s read failed for %s %s:%s: %s',
                     name, book, chapter, verse, exc)
        _close_thread_conn(name)
        return []
    main = [m for m, in_stream in rows if in_stream]
    return list(dict.fromkeys(main or [m for m, _s in rows]))


def load_chapter_full(name: str, book: str, chapter: int) -> list[Word]:
    """Every word of one chapter, the ones the reading stream leaves out
    included, each with its apparatus fields — what the interlinear shows
    with the Variants chip on."""
    conn = _open_ro(name)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            'SELECT verse, pos, surface, translit, gloss, strongs, '
            'strongs_all, morph, lemma, lemma_gloss, in_stream, wtype, '
            'editions, variant, note FROM words '
            'WHERE book=? AND chapter=? ORDER BY verse, pos',
            (book, chapter)).fetchall()
    except sqlite3.Error as exc:
        _log.warning('interlinear %s full read failed for %s %s: %s',
                     name, book, chapter, exc)
        _close_thread_conn(name)
        return []
    return [Word(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9],
                 bool(r[10]), r[11], r[12], r[13], r[14]) for r in rows]


def needs_rebuild(name: str) -> bool:
    """Whether an installed database predates the apparatus columns and a
    re-download would fill them. False when nothing is installed."""
    if name not in _DB_FILES:
        return False
    db_file = _DB_FILES[name]
    try:
        st = os.stat(db_file)
    except OSError:
        _needs_rebuild_cache.pop(name, None)
        return False
    sig = (db_file, st.st_mtime_ns, st.st_size)
    hit = _needs_rebuild_cache.get(name)
    if hit is not None and hit[0] == sig:
        return hit[1]
    conn = _open_ro(name, migrate=False)
    if conn is None:
        return False
    try:
        res = int(conn.execute('PRAGMA user_version').fetchone()[0]) < SCHEMA_VERSION
    except sqlite3.Error as exc:
        _log.warning('interlinear %s version check failed: %s', name, exc)
        _close_thread_conn(name)
        return False
    _needs_rebuild_cache[name] = (sig, res)
    return res


def chapter_variants(name: str, book: str, chapter: int) -> list[VariantWord]:
    """Every word of a chapter with the editions that carry it — including
    the ones the reading stream leaves out.

    `load_chapter` answers with the rendered stream only (`in_stream=1`),
    which is the right answer for an interlinear: it is the text being read.
    A textual apparatus is the opposite question — it wants precisely the
    words the streams disagree about, and half of those are the ones the
    critical text omits. So this selects the lot, and lets the caller judge.
    """
    conn = _open_ro(name)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            'SELECT verse, pos, surface, gloss, editions, in_stream, wtype, '
            'variant, note FROM words WHERE book=? AND chapter=? '
            'ORDER BY verse, pos',
            (book, chapter)).fetchall()
    except sqlite3.Error as exc:
        _log.warning('interlinear %s variants failed for %s %s: %s',
                     name, book, chapter, exc)
        _close_thread_conn(name)
        return []
    return [VariantWord(v, p, s, g, e, bool(i), t, va, n)
            for v, p, s, g, e, i, t, va, n in rows]


# ── The apparatus ─────────────────────────────────────────────────────────────
# Pure readers of TAGNT's edition columns, shared by the interlinear's
# Variants chip and the passage export.

#: The eight editions TAGNT collates, in its own order. Anything else in an
#: edition list (KJV, P66, Latin…) keeps the order it came in, after these.
EDITION_ORDER = ('NA28', 'NA27', 'Tyn', 'SBL', 'WH', 'Treg', 'TR', 'Byz')
_EDITION_RANK = {e: i for i, e in enumerate(EDITION_ORDER)}
_ORDER_MARK_RE = re.compile(r'[»«].*$')


def editions_of(raw: str) -> list[str]:
    """The editions in a `+`-joined list, canonical order, order markers
    dropped: `TR»1` means TR carries the word one place along — still TR.
    Presence is what the apparatus reports; word order is a claim the data
    would not support here."""
    seen: list[str] = []
    for part in str(raw).split('+'):
        name = _ORDER_MARK_RE.sub('', part).strip()
        if name and name not in seen:
            seen.append(name)
    n_known = len(_EDITION_RANK)
    return sorted(seen, key=lambda e: (_EDITION_RANK.get(e, n_known), 0))


_READING_RE = re.compile(r'^(.+?)\s*\(([A-Za-z]+)=([^)]*)\)\s*(.*)$')


def parse_reading(raw: str) -> Optional[Reading]:
    """`υἱός (T=huios) son - G5207=N-NSM in: Tyn+TR+Byz` → Reading. The
    tail is split from the right, since a gloss may itself carry ` - `
    and a compound reading tags each word (`G1722=PREP + G3588=T-DPM`)."""
    head, sep, eds = raw.rpartition(' in: ')
    if not sep:
        return None
    head, sep, _tagging = head.rpartition(' - ')
    if not sep:
        return None
    m = _READING_RE.match(head.strip())
    if not m:
        return None
    surface, mark, translit, gloss = m.groups()
    return Reading(surface.strip(), translit.strip(), gloss.strip(),
                   eds.strip(), mark.islower())


def parse_readings(raw: str) -> list[Reading]:
    """Every reading of a variants column: `¦` stands between two."""
    found = (parse_reading(part.strip()) for part in raw.split('¦'))
    return [r for r in found if r is not None]


class HebrewReading(NamedTuple):
    """One entry of a TAHOT variants column: `K=` is the Ketiv, the
    others (A, B, S…) manuscripts and editions the chip does not show."""
    source: str
    surface: str
    translit: str
    gloss: str


class Ketiv(NamedTuple):
    written: str
    translit: str
    gloss: str
    minor: bool     # TAHOT's own judgement: Q(k), a difference that need
                    # not change the translation


_HEB_VARIANT_RE = re.compile(
    r'^([A-Za-z]+)=\s*(\S+)\s*\(([^)]*)\)\s*"([^"]*)"\s*\(([^)]*)\)\s*$')


def parse_hebrew_variants(raw: str) -> list[HebrewReading]:
    """`K= 'a.cho.ta/i (אַחוֹתַ/י) "sister/ my" (H0269/H9020=…)`, `¦`-joined
    → readings, with the morpheme slashes and escapes cleaned the way the
    surface forms are."""
    out = []
    for entry in raw.split('¦'):
        m = _HEB_VARIANT_RE.match(entry.strip())
        if not m:
            continue
        source, translit, surface, gloss, tags = m.groups()
        out.append(HebrewReading(
            source, surface.replace('\\', '').replace('/', '').strip(),
            translit.replace('/', '').strip(),
            _join_gloss(gloss, tags.partition('=')[2])))
    return out


def ketiv(word: Word) -> Optional[Ketiv]:
    """The written form under a Qere word, or None: for a word Leningrad
    reads as written, and for a Qere whose Ketiv differs only in spelling
    (TAHOT records no K entry for those)."""
    if not word.wtype.startswith('Q') or not word.variant:
        return None
    for reading in parse_hebrew_variants(word.variant):
        if reading.source == 'K':
            return Ketiv(reading.surface, reading.translit, reading.gloss,
                         'k' in word.wtype)
    return None


def ketiv_note(word: Word, k: Ketiv) -> str:
    """The tooltip sentence for a Qere word."""
    if not word.surface:
        return _('Written (Ketiv) {written} “{written_gloss}”, and not read '
                 'aloud.').format(written=k.written, written_gloss=k.gloss)
    return _('Written (Ketiv) {written} “{written_gloss}”; '
             'read (Qere) {read} “{read_gloss}”.').format(
        written=k.written, written_gloss=k.gloss,
        read=word.surface, read_gloss=word.gloss)


def _named(names: list[str], last_sep: str) -> str:
    if len(names) <= 1:
        return ''.join(names)
    return ', '.join(names[:-1]) + f' {last_sep} ' + names[-1]


def apparatus(word: VariantWord) -> Apparatus:
    """What the Variants chip shows under `word`, or three empty strings
    for a word every edition carries alike.

    The `editions` line is a bare list (`Tyn TR Byz`) for a word the
    reading stream leaves out, and a subtracted one (`− TR Byz`) for a word
    it carries that some of the eight lack. The `reading` line is the other
    tradition's word with its gloss, a line to each where there are two. The
    note is the source's own sentence when it wrote one about a single
    different reading; otherwise a sentence built from the same facts. A `^` note only lists the added words, which the
    cells already show in place, so it is not repeated."""
    present = editions_of(word.editions)
    readings = parse_readings(word.variant) if word.variant else []
    if word.in_stream:
        missing = [e for e in EDITION_ORDER if e not in present]
        editions = ('− ' + ' '.join(missing)) if missing else ''
        note = _('Not in {editions}.').format(
            editions=_named(missing, C_('edition list', 'or'))) if missing else ''
    else:
        editions = ' '.join(present)
        who = _named(present, C_('edition list', 'and'))
        # Some of these are in the 28th edition: TAGNT's text is the 27th.
        note = (_('In {editions}; not in the text shown here.')
                if {'NA27', 'NA28'} & set(present) else
                _('In {editions}; not in the Nestle-Aland text.')).format(
            editions=who)
    lines, notes = [], []
    for reading in readings:
        names = editions_of(reading.editions)
        # `<the>` marks a word English supplies; in a quoted gloss the
        # brackets would read as markup.
        gloss = reading.gloss.replace('<', '').replace('>', '')
        lines.append('{who}: {surface} “{gloss}”'.format(
            who=' '.join(names), surface=reading.surface, gloss=gloss))
        notes.append(_('{editions} read {surface} “{gloss}”.').format(
            editions=_named(names, C_('edition list', 'and')),
            surface=reading.surface, gloss=gloss))
    reading_line = '\n'.join(lines)
    if notes:
        note = ' '.join(notes)
    # The source's note on two readings runs them together, codes and all.
    if word.note.startswith('v ') and '¦' not in word.note:
        note = word.note[2:]
    if not editions and not reading_line:
        return Apparatus('', '', '')
    return Apparatus(editions, reading_line, note)


def chapter_count(name: str, book: str) -> int:
    """Highest chapter present for a book (0 when absent) — keeps the
    interlinear's navigation self-contained rather than assuming the
    KJV shape."""
    if name not in _DB_FILES:
        return 0
    db_file = _DB_FILES[name]
    try:
        st = os.stat(db_file)
    except OSError:
        _chapter_count_cache.pop(name, None)
        return 0
    sig = (db_file, st.st_mtime_ns, st.st_size)
    hit = _chapter_count_cache.get(name)
    if hit is not None and hit[0] == sig:
        return hit[1].get(book, 0)
    conn = _open_ro(name, migrate=False)
    if conn is None:
        return 0
    try:
        counts = {
            str(b): int(c or 0)
            for b, c in conn.execute(
                'SELECT book, MAX(chapter) FROM words GROUP BY book')
        }
    except sqlite3.Error as exc:
        _log.warning('interlinear %s chapter counts failed: %s', name, exc)
        _close_thread_conn(name)
        return 0
    _chapter_count_cache[name] = (sig, counts)
    return counts.get(book, 0)
