"""Scholar's Greek lexicon pack — TBESG (Abbott-Smith) + full LSJ.

Downloads STEPBible's formatted lexicons (Tyndale House Cambridge,
CC BY 4.0) into one local SQLite database:

- TBESG, the Translators Brief lexicon of Extended Strongs for Greek —
  Abbott-Smith's Manual Greek Lexicon of the New Testament, the standard
  "brief but scholarly" NT lexicon, keyed to Strong's numbers. Replaces
  Strong's 1890 definitions as the primary Greek entry when installed.
- TFLSJ, the full Liddell-Scott-Jones formatted by Tyndale House — the
  deep layer, one click away from the brief entry. Only the canonical
  0–5624 file is fetched: the "extra" file holds STEPBible-extended
  G6000+ ids (LXX-only words) that no NT click can produce.

Entries are stored as shipped; conversion to the lexicon panel's
HTML dialect (<b>/<i> survive, newlines are literal, everything else
is stripped by the panel) happens at lookup: <BR/> becomes a newline.
LSJ's citations (<a title="…">refs</a>) are three fifths of its text, so
the entry leaves them out until the reader asks for the sources.

Fetched from STEPBible's repository at install time (they ask that the
data not be re-hosted), gzip-negotiated like the interlinear downloads.
"""
import logging
import os
import re
import sqlite3
import threading
import unicodedata
import zlib
from typing import Callable, Optional

import lexicon_entries
import paths
import sword_bridge

_log = logging.getLogger('scriptura.lexicon')

_BASE = ('https://raw.githubusercontent.com/STEPBible/STEPBible-Data/'
         'master/Lexicons/')

_URLS = {
    'tbesg': (_BASE + 'TBESG%20-%20Translators%20Brief%20lexicon%20of%20'
              'Extended%20Strongs%20for%20Greek%20-%20STEPBible.org%20'
              'CC%20BY.txt'),
    'tflsj': (_BASE + 'TFLSJ%20%200-5624%20-%20Translators%20Formatted%20'
              'full%20LSJ%20Bible%20lexicon%20-%20STEPBible.org%20'
              'CC%20BY.txt'),
}

# Tests monkeypatch this (never env vars — paths bind at import).
_DB_FILE = os.path.join(paths.open_data_dir(), 'greek_lexicon.sqlite')

ATTRIBUTION = 'STEPBible / Tyndale House Cambridge · CC BY 4.0'

_ENTRY_RE = re.compile(r'^G0*(\d+)$')


def is_installed() -> bool:
    return os.path.exists(_DB_FILE)


def parse_entry(line: str) -> Optional[tuple[str, str, str, str, str, str]]:
    """One lexicon data line → (strongs, lemma, translit, pos, gloss,
    entry_html), or None for headers/comments. Both files share the
    8-field shape; ids are normalized to the app's plain form (G26).
    Pure — unit-tested against real rows."""
    fields = unicodedata.normalize('NFC', line.rstrip('\n')).split('\t')
    if len(fields) != 8:
        return None
    m = _ENTRY_RE.match(fields[0])
    if not m:
        return None
    entry = fields[7].strip()
    if not entry:
        return None
    return ('G' + m.group(1), fields[3].strip(), fields[4].strip(),
            fields[5].strip(), fields[6].strip(), entry)


def download_and_build(
        on_progress: Optional[Callable[[int, int], None]] = None) -> None:
    """Stream both lexicon files into one SQLite database. Raises on
    failure; atomic (.tmp sibling + os.replace). Same gzip-negotiating
    stream as interlinear_data — progress counts wire bytes."""
    os.makedirs(os.path.dirname(_DB_FILE), exist_ok=True)
    tmp = f'{_DB_FILE}.{os.getpid()}.{threading.get_ident()}.tmp'
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = sqlite3.connect(tmp)
    try:
        for table in ('tbesg', 'tflsj'):
            conn.execute(f'''
                CREATE TABLE {table} (
                    strongs TEXT PRIMARY KEY,
                    lemma TEXT NOT NULL, translit TEXT NOT NULL,
                    pos TEXT NOT NULL, gloss TEXT NOT NULL,
                    entry TEXT NOT NULL
                ) WITHOUT ROWID''')

        done_bytes = 0
        totals = _content_lengths() if on_progress else []
        total_bytes = sum(totals) if totals and all(totals) else 0
        import urllib.request
        for table, url in _URLS.items():
            batch: list[tuple[str, ...]] = []
            req = urllib.request.Request(
                url, headers={'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=60) as resp:
                gz = (resp.headers.get('Content-Encoding') or '') == 'gzip'
                decomp = zlib.decompressobj(16 + zlib.MAX_WBITS) if gz \
                    else None
                buf = b''
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        if decomp is not None:
                            buf += decomp.flush()
                        break
                    done_bytes += len(chunk)
                    buf += decomp.decompress(chunk) if decomp else chunk
                    *lines, buf = buf.split(b'\n')
                    for raw in lines:
                        row = parse_entry(raw.decode('utf-8', 'replace'))
                        if row is not None:
                            batch.append(row)
                    if on_progress:
                        try:
                            on_progress(done_bytes, total_bytes)
                        except Exception:
                            _log.exception('progress callback failed')
                row = parse_entry(buf.decode('utf-8', 'replace'))
                if row is not None:
                    batch.append(row)
            # First row per plain id wins: primary entries precede the
            # 'a Meaning of' / 'a Form of' disambiguation rows.
            conn.executemany(
                f'INSERT OR IGNORE INTO {table} VALUES (?,?,?,?,?,?)',
                batch)
        n_brief = conn.execute('SELECT COUNT(*) FROM tbesg').fetchone()[0]
        n_lsj = conn.execute('SELECT COUNT(*) FROM tflsj').fetchone()[0]
        if n_brief < 4000 or n_lsj < 4000:
            raise ValueError(
                f'lexicon parse produced {n_brief}/{n_lsj} entries; '
                'refusing install')
        conn.commit()
    except BaseException:
        conn.close()
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    conn.close()
    os.replace(tmp, _DB_FILE)
    _close_thread_conn()


def _content_lengths() -> list[int]:
    import urllib.request
    sizes = []
    for url in _URLS.values():
        try:
            req = urllib.request.Request(
                url, method='HEAD', headers={'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=15) as resp:
                sizes.append(int(resp.headers.get('Content-Length') or 0))
        except Exception:
            _log.info('download size unknown for %s', url, exc_info=True)
            sizes.append(0)
    return sizes


def remove() -> None:
    _close_thread_conn()
    if os.path.exists(_DB_FILE):
        os.remove(_DB_FILE)


# ── Conversion to the lexicon panel's dialect ─────────────────────────────────

_BR_RE = re.compile(r'<br\s*/?>', re.IGNORECASE)
# "[<a title="LXX.Jer.2.2, +others">LXX+2nd c.BC+</a>]"
_CITE_RE = re.compile(r'<a\s[^>]*title="([^"]*)"[^>]*>(.*?)</a>',
                      re.DOTALL)
_BRACKETED_CITE_RE = re.compile(
    r',?\s*\[\s*<a\s[^>]*title="[^"]*"[^>]*>.*?</a>\s*\]', re.DOTALL)
# "a second <b>audit,</b>;" once the works after it are gone.
_LEFT_COMMA_RE = re.compile(r',(</[bi]>)(?=\s*(?:[;:.,)]|<br|$))', re.IGNORECASE)
_EMPTY_RE = re.compile(r'\s*(?:\[[\s,;]*\]|\([\s,;]*\))')
# A sense opens a line in print; a handful of entries lack the break.
_LEVEL_RE = re.compile(r'(?<!\n)(<Level\d>)')

_SENSE_MARK_RE = re.compile(r'(<Level\d><b>\s*_+[^<]*?)\.?\s*(</b></Level\d>)')
_INDENT_RE = re.compile(r'^((?:\s*<[^>]+>|[\s,])*)_{2,}[\s_]*', re.MULTILINE)
_UNDERSCORES_RE = re.compile(r' *_+ *')

# Hebrew runs inside the English prose (the '[in LXX for …]' lines).
# Without isolation, a comma between two adjacent RTL words joins their
# bidi run and the pair renders reversed with the comma on the wrong
# side; wrapping each run in FSI…PDI (zero-width) keeps the list in
# logical order while each word still shapes right-to-left.
_HEBREW_RUN_RE = re.compile(r'[\u0590-\u05FF]+')


def to_panel_html(entry: str, sources: bool = True) -> str:
    """Shipped entry HTML → the dialect lexicon_panel._html_to_markup
    speaks: literal newlines, <b>/<i> kept, LSJ citation tooltips inlined
    as bracketed italic text, or left out without `sources` (the panel
    strips every other tag, which disposes of <ref>/<re>/<Level…> wrappers
    while keeping their text).
    STEPBible's '__' hierarchy markers (line-leading, possibly inside a
    <b>/<Level…> wrapper) become an em-space indent — the print lexicons'
    own layout for I. / 1. / (a) sense levels. Elsewhere '_sing._' is its
    mark for italics, and goes."""
    if not sources:
        entry = _BRACKETED_CITE_RE.sub('', entry)
        entry = _LEFT_COMMA_RE.sub(r'\1', entry)
    s = _CITE_RE.sub(lambda m: (f'{m.group(2)} <i>[{m.group(1).strip()}]</i>'
                                if m.group(1).strip() else m.group(2)), entry)
    s = _EMPTY_RE.sub('', s)
    # "__II" bold before a bold meaning: "I greet with affection" read as
    # a sentence.
    s = _SENSE_MARK_RE.sub(r'\1.\2', s)
    # The source runs a few of these together: "compareinfr. VI".
    s = re.sub(r'\bcompare(?=(?:infr|supr|l|pp?)\b)', 'compare ', s)
    s = s.replace('{', '').replace('}', '').replace('<b> ', '<b>')
    s = _BR_RE.sub('\n', s)
    s = _LEVEL_RE.sub(r'\n\1', s)
    s = _INDENT_RE.sub(
        lambda m: re.sub(r',\s*', '', m.group(1)) + '\u2003', s)
    s = _UNDERSCORES_RE.sub(' ', s)
    s = _HEBREW_RUN_RE.sub('⁨\\g<0>⁩', s)
    # STEPBible pre-compensated for fused RTL runs by writing the
    # comma between two Hebrew words as ' ,' glued to the SECOND
    # word; with each run isolated, restore the logical ', '.
    s = s.replace('⁩ ,⁨', '⁩, ⁨')
    s = lexicon_entries.tidy(re.sub(r' {2,}', ' ', s))
    head, newline, rest = s.strip().partition('\n')
    return head.rstrip(' ,') + newline + rest


# ── Scripture references in rendered entry text ──────────────────────────────

# Abbott-Smith's visible-text abbreviations → app book names. Only books
# in the app's canon appear; deuterocanonical citations (Sir, Wis, 1-4Ma,
# Tob, Jdth, Bar, 1Es) resolve to nothing and stay plain text. 1Ki–4Ki
# follow the LXX Kingdoms numbering — confirmed empirically: TBESG cites
# 1Ki.31 (1 Samuel has 31 chapters, 1 Kings only 22).
_REF_BOOKS = {
    'Gen': 'Genesis', 'Exo': 'Exodus', 'Lev': 'Leviticus',
    'Num': 'Numbers', 'Deu': 'Deuteronomy', 'Jos': 'Joshua',
    'Jdg': 'Judges', 'Rut': 'Ruth',
    '1Ki': '1 Samuel', '2Ki': '2 Samuel',
    '3Ki': '1 Kings', '4Ki': '2 Kings',
    '1Ch': '1 Chronicles', '2Ch': '2 Chronicles',
    'Ezr': 'Ezra', 'Neh': 'Nehemiah', 'Est': 'Esther', 'Job': 'Job',
    'Psa': 'Psalms', 'Pro': 'Proverbs', 'Ecc': 'Ecclesiastes',
    'Sng': 'Song of Solomon', 'Isa': 'Isaiah', 'Jer': 'Jeremiah',
    'Lam': 'Lamentations', 'Eze': 'Ezekiel', 'Dan': 'Daniel',
    'Hos': 'Hosea', 'Jol': 'Joel', 'Amo': 'Amos', 'Oba': 'Obadiah',
    'Jon': 'Jonah', 'Mic': 'Micah', 'Nam': 'Nahum', 'Hab': 'Habakkuk',
    'Zep': 'Zephaniah', 'Hag': 'Haggai', 'Zec': 'Zechariah',
    'Mal': 'Malachi',
    'Mat': 'Matthew', 'Mrk': 'Mark', 'Luk': 'Luke', 'Jhn': 'John',
    'Act': 'Acts', 'Rom': 'Romans',
    '1Co': '1 Corinthians', '2Co': '2 Corinthians',
    '1Cor': '1 Corinthians', '2Cor': '2 Corinthians',
    'Gal': 'Galatians', 'Eph': 'Ephesians', 'Php': 'Philippians',
    'Col': 'Colossians',
    '1Th': '1 Thessalonians', '2Th': '2 Thessalonians',
    '1Ti': '1 Timothy', '2Ti': '2 Timothy', 'Tit': 'Titus',
    'Phm': 'Philemon', 'Heb': 'Hebrews', 'Jas': 'James',
    '1Pe': '1 Peter', '2Pe': '2 Peter',
    '1Jn': '1 John', '2Jn': '2 John', '3Jn': '3 John',
    '1Jo': '1 John', '2Jo': '2 John', '3Jo': '3 John',
    'Jud': 'Jude', 'Rev': 'Revelation',
}

# The other spellings he uses, and the Roman numerals.
_REF_BOOKS |= {
    'Acts': 'Acts', 'Mk': 'Mark', 'La': 'Lamentations', 'Ju': 'Jude',
    '1Tim': '1 Timothy', '2Tim': '2 Timothy',
    '1Pet': '1 Peter', '2Pet': '2 Peter',
}
_ROMAN = {'I': '1', 'II': '2', 'III': '3', 'IV': '4'}
_ONE_CHAPTER = {'Obadiah', 'Philemon', '2 John', '3 John', 'Jude'}

# The colon stands directly after the chapter — this deliberately skips the
# dual-numbered LXX psalm forms ('Psa.81(82):6'), whose target numbering the
# app can't pick reliably. A roman numeral belongs to the name: "I Est.4:6"
# is 1 Esdras, not Esther.
_REF_BOOK_RE = re.compile(
    r'(?<!\w)(?:(\d)|(I{1,3}|IV) )?([A-Z][a-z]{1,4})[. ](?=\d)')
_REF_PLACE_RE = re.compile(r'(\d+):(\d+)')
_REF_VERSE_RE = re.compile(r'(\d+)(?![\w:.(]*[\w:(])')
# What stands between two verses of a list: "Jhn.21:15-17, 19 22:3".
_REF_NEXT_RE = re.compile(r'(?:-\d+)?ff?\.?,? +|(?:-\d+)?[,;]? +')
# "1Es.4:44 Est.4:57": the second is 1 Esdras again.
_ESDRAS_RE = re.compile(r'1Es\.[\d:, -]*$')
_REF_PROSE_RE = re.compile(r' +(?!(?:al|and|cf)\b)[a-z]')


def scripture_refs(text: str) -> list[tuple[int, int, str, int, int]]:
    """(start, end, app_book, chapter, verse) for every clickable
    scripture reference in rendered definition text — offsets index the
    text as passed (the panel's buffer contents). A list names its book
    once ("Jhn.21:15, 17") and carries it along; a verse the book does
    not have is left as plain text."""
    out = []
    for m in _REF_BOOK_RE.finditer(text):
        book = _REF_BOOKS.get(
            (m.group(1) or _ROMAN.get(m.group(2) or '', '')) + m.group(3))
        if not book:
            continue
        if book == 'Esther' and _ESDRAS_RE.search(text, 0, m.start()):
            continue
        start, pos = m.start(), m.end()
        chapter = 1 if book in _ONE_CHAPTER else 0
        last = 0
        while True:
            place = _REF_PLACE_RE.match(text, pos)
            verse_only = None if place else _REF_VERSE_RE.match(text, pos)
            if place:
                chapter, verse = int(place.group(1)), int(place.group(2))
            elif verse_only and chapter:
                verse = int(verse_only.group(1))
                # A number that does not climb, or that prose follows
                # ("8 times"), is not the list's next verse.
                if verse <= last or (last and _REF_PROSE_RE.match(
                        text, verse_only.end())):
                    break
            else:
                break
            found = place or verse_only
            assert found is not None
            if _is_verse(book, chapter, verse):
                out.append((start, found.end(), book, chapter, verse))
            last = verse
            sep = _REF_NEXT_RE.match(text, found.end())
            if not sep:
                break
            start = pos = sep.end()
    return out


def _is_verse(book: str, chapter: int, verse: int) -> bool:
    return (1 <= chapter <= sword_bridge.chapter_count(book)
            and 1 <= verse <= sword_bridge.verse_count(book, chapter))


# ── Lookups ───────────────────────────────────────────────────────────────────
# Thread-local read-only connection keyed by (path, mtime_ns, size), so
# repeated word clicks and has_brief/has_lsj probes avoid reopening SQLite
# while still picking up installs, removals, and test monkeypatches.

_NORM_KEY_RE = re.compile(r'^([GH])0*(\d+)', re.IGNORECASE)
_conn_local = threading.local()


def _close_thread_conn() -> None:
    conn: Optional[sqlite3.Connection] = getattr(_conn_local, 'conn', None)
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
        _conn_local.conn = None
        _conn_local.sig = None


def _db() -> Optional[sqlite3.Connection]:
    path = _DB_FILE
    try:
        st = os.stat(path)
    except OSError:
        _close_thread_conn()
        return None
    sig = (path, st.st_mtime_ns, st.st_size)
    conn: Optional[sqlite3.Connection] = getattr(_conn_local, 'conn', None)
    if conn is not None and getattr(_conn_local, 'sig', None) == sig:
        return conn
    _close_thread_conn()
    try:
        uri_path = path.replace('%', '%25').replace('?', '%3F').replace('#', '%23')
        conn = sqlite3.connect(f'file:{uri_path}?mode=ro', uri=True)
    except sqlite3.Error:
        return None
    _conn_local.conn = conn
    _conn_local.sig = sig
    return conn


def _norm_key(strongs: str) -> str:
    """Callers pass both normalized ('G26') and raw zero-padded module
    forms ('G0026') — fold to the stored key shape."""
    m = _NORM_KEY_RE.match((strongs or '').strip())
    if not m:
        return (strongs or '').strip().upper()
    return m.group(1).upper() + m.group(2)


def _fetch(table: str, column: str, strongs: str) -> Optional[str]:
    conn = _db()
    if conn is None:
        return None
    try:
        row = conn.execute(
            f'SELECT {column} FROM {table} WHERE strongs = ?',
            (_norm_key(strongs),)).fetchone()
    except sqlite3.Error as exc:
        _log.warning('lexicon %s lookup failed: %s', table, exc)
        _close_thread_conn()
        return None
    return row[0] if row else None


def short_gloss(strongs: str) -> Optional[str]:
    """STEPBible's gloss of one or two words, or None."""
    return _fetch('tbesg', 'gloss', strongs)


def lemma(strongs: str) -> Optional[str]:
    return _fetch('tbesg', 'lemma', strongs)


def lookup_brief(strongs: str) -> Optional[str]:
    """Abbott-Smith entry in panel dialect, or None."""
    entry = _fetch('tbesg', 'entry', strongs)
    return to_panel_html(entry) if entry else None


def lookup_lsj(strongs: str, sources: bool = False) -> Optional[str]:
    """Full LSJ entry in panel dialect, or None. `sources` puts back the
    works each sense is cited from."""
    entry = _fetch('tflsj', 'entry', strongs)
    return to_panel_html(entry, sources) if entry else None


def _has(table: str, strongs: str) -> bool:
    conn = _db()
    if conn is None:
        return False
    try:
        row = conn.execute(
            f'SELECT 1 FROM {table} WHERE strongs = ?',
            (_norm_key(strongs),)).fetchone()
    except sqlite3.Error as exc:
        _log.warning('lexicon %s probe failed: %s', table, exc)
        _close_thread_conn()
        return False
    return row is not None


def has_brief(strongs: str) -> bool:
    """Cheap existence probe (indexed point query) — tells the panel the
    shown definition is the pack's Abbott-Smith entry (the lookup
    preference order guarantees it when the pack carries the word)."""
    return _has('tbesg', strongs)


def has_lsj(strongs: str) -> bool:
    """Cheap existence probe — drives the panel's 'Full LSJ entry'
    affordance without fetching the (large) entry."""
    return _has('tflsj', strongs)
