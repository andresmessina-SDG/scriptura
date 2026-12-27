"""Brown, Driver and Briggs' Hebrew lexicon, one click below Strong's.

Built on this computer from the Open Scriptures Hebrew Lexicon (CC BY 4.0,
Open Scriptures Hebrew Bible Project), an outline of the 1906 lexicon with its
senses numbered and its references marked. LexicalIndex.xml ties its entries
to Strong's numbers; VerseMap.xml moves its references, which count verses as
the Hebrew Bible does, to the English numbering.

Changed from the source, as its licence asks us to say: references renumbered,
the letters that name supposed sources of the Pentateuch left out, and the
words Arabic, Syriac and Ethiopic, which stand where the file lacks the
script, left out.
"""
import collections
import contextlib
import gzip
import logging
import os
import re
import sqlite3
import threading
import urllib.request
import xml.etree.ElementTree as ET
from typing import Callable, Optional
from xml.sax.saxutils import escape

import lexicon_entries
import paths
import sword_bridge

_log = logging.getLogger('scriptura.lexicon')

_BASE = 'https://raw.githubusercontent.com/openscriptures/'
_LEXICON = _BASE + 'HebrewLexicon/21c9add13bc727d3a951361778e97e3ff7afd1ce/'
_URLS = {
    'lexicon': _LEXICON + 'BrownDriverBriggs.xml',
    'index': _LEXICON + 'LexicalIndex.xml',
    'verses': (_BASE + 'morphhb/db6c5c9b46b8f39346f10915ddb1a70dcd429901/'
               'wlc/VerseMap.xml'),
}

# Tests monkeypatch this (never env vars — paths bind at import).
_DB_FILE = os.path.join(paths.open_data_dir(), 'hebrew_lexicon.sqlite')


def is_installed() -> bool:
    return os.path.exists(_DB_FILE)


def remove() -> None:
    if os.path.exists(_DB_FILE):
        os.remove(_DB_FILE)


def _fetch(what: str, strong_num: str) -> Optional[str]:
    if not strong_num.upper().startswith('H') or not is_installed():
        return None
    try:
        with contextlib.closing(sqlite3.connect(_DB_FILE)) as conn:
            row = conn.execute(
                f'SELECT {what} FROM bdb WHERE strongs = ?',
                ('H' + strong_num[1:].lstrip('0'),)).fetchone()
    except sqlite3.Error:
        _log.exception('Hebrew lexicon lookup failed')
        return None
    return str(row[0]) if row else None


def lookup(strong_num: str) -> Optional[str]:
    """The entries for a Strong's number in the lexicon panel's dialect."""
    return _fetch('entry', strong_num)


def has_entry(strong_num: str) -> bool:
    return _fetch('1', strong_num) is not None


# ── Building ─────────────────────────────────────────────────────────────────

def download_and_build(
        on_progress: Optional[Callable[[int, int], None]] = None) -> None:
    """Raises on failure; the finished file takes its place in one step."""
    files = {}
    for i, (name, url) in enumerate(_URLS.items()):
        request = urllib.request.Request(
            url, headers={'Accept-Encoding': 'gzip'})
        with urllib.request.urlopen(request, timeout=60) as resp:
            data = resp.read()
            if (resp.headers.get('Content-Encoding') or '') == 'gzip':
                data = gzip.decompress(data)
        files[name] = data
        if on_progress:
            on_progress(i + 1, len(_URLS))
    rows = build_entries(files['lexicon'], files['index'], files['verses'])
    if len(rows) < 8000:
        raise ValueError(f'only {len(rows)} Hebrew entries read; '
                         'refusing install')
    os.makedirs(os.path.dirname(_DB_FILE), exist_ok=True)
    tmp = f'{_DB_FILE}.{os.getpid()}.{threading.get_ident()}.tmp'
    try:
        with contextlib.closing(sqlite3.connect(tmp)) as conn:
            conn.execute('CREATE TABLE bdb (strongs TEXT PRIMARY KEY, '
                         'entry TEXT NOT NULL) WITHOUT ROWID')
            conn.executemany('INSERT INTO bdb VALUES (?, ?)', rows.items())
            conn.commit()
        os.replace(tmp, _DB_FILE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def build_entries(lexicon: bytes, index: bytes,
                  verses: bytes) -> dict[str, str]:
    """{'H7462': entry in the panel's dialect}. Pure."""
    english = {v.get('wlc', ''): v.get('kjv', '')
               for v in ET.fromstring(verses).iter() if v.get('wlc')}
    entries = {e.get('id', ''): e for e in ET.fromstring(lexicon).iter()
               if _name(e) == 'entry'}
    numbers = collections.defaultdict(list)
    for ref in ET.fromstring(index).iter():
        strongs, entry_id = ref.get('strong'), ref.get('bdb', '')
        if (_name(ref) == 'xref' and strongs and strongs.isdigit()
                and entry_id in entries):
            numbers[int(strongs)].append((ref.get('aug') or '', entry_id))
    out = {}
    for number, found in sorted(numbers.items()):
        ids = dict.fromkeys(entry_id for _aug, entry_id in sorted(found))
        # The word met most often first: "to pasture" before the place name.
        texts = sorted((_render(entries[i], entries, english) for i in ids),
                       key=_times, reverse=True)
        out[f'H{number}'] = '\n\n'.join(texts)
    return out


def _times(text: str) -> int:
    m = re.search(r'\u2003(\d+)×\n', text)
    return int(m.group(1)) if m else 0


def _name(element: ET.Element) -> str:
    return str(element.tag).rpartition('}')[2]


#: Where the source has no letters of a script it writes the script's name.
_NO_LETTERS = {'Arabic', 'Syriac', 'Ethiopic', 'Persian'}
_HEAD_RE = re.compile(
    r'^(\[?\u2068[^\u2069]*\u2069\]?)(?: (\d+)(?= <i>))?,? ?')

# The letters by which the authors name supposed sources of the Pentateuch.
_SOURCE = r'(?:JED|JE|J E|RD|J|E|D|H|P|R)'
_SOURCE_LETTERS = [(re.compile(p, re.MULTILINE), r) for p, r in (
    (rf' ?\((?:all |both |esp\. in |in |not in |chiefly )?{_SOURCE}\)', ''),
    (rf'\({_SOURCE}; ', '('),
    (r'\(poem in J; ', '('),
    (r', only P\)', ')'),
    (r'; only P and late\)', ')'),
    (r', yet only P &amp; late', ''),
    (r', as a matter of usage only P and late', ''),
    (r', only in P\b', ''),
    (r'Hex\. only JED; ', ''),
    (r' &amp; Only JED', ''),
    (r'term\.techn\. in code of P', 'term.techn.'),
    (r'term\. techn\. in P', 'term. techn.'),
    (r'term\. techn\. of P', 'term. techn.'),
    (r' in ritual of H &amp; P', ''),
    (r' in J and esp\. P', ''),
    (r'law of H and D against', 'law against'),
    (r'is not used by E in Gn, but is given', 'is given'),
    (r', especially in D$', ''),
    (r'\(q\.v\.\) in P;', '(q.v.);'),
    (r'\n\u2003+4\. P gives an account(\n\u2003+)5\.(.*\n\u2003+)6\.',
     r'\g<1>4.\g<2>5.'),
    (r'\n\u2003+10\. \S+ in D$', ''),
    (r'always with this meaning in P', 'always with this meaning'),
)]


def _render(entry, entries, english) -> str:
    def text_of(element, depth: int) -> str:
        out = [_plain(element.text)]
        for child in element:
            name = _name(child)
            if name == 'sense':
                number = child.get('n')
                out.append('\n' + '\u2003' * (depth + 1)
                           + (f'{number}. ' if number else '')
                           + text_of(child, depth + 1).strip())
            elif name == 'w':
                out.append(_hebrew(child, entries))
            elif name == 'ref':
                out.append(_reference(child, english))
            elif name != 'status':
                inner = text_of(child, depth)
                mark = {'def': 'b', 'pos': 'i', 'stem': 'i', 'asp': 'i',
                        'em': 'i'}.get(name)
                if inner.strip() not in _NO_LETTERS:
                    out.append(f'<{mark}>{inner}</{mark}>' if mark else inner)
            out.append(_plain(child.tail))
        return ''.join(out)

    text = lexicon_entries.tidy(re.sub(r' {2,}', ' ', text_of(entry, 0)))
    text = re.sub(r' +([,;.:)])', r'\1', re.sub(r' *\n *', '\n', text)).strip()
    for pattern, instead in _SOURCE_LETTERS:
        text = pattern.sub(instead, text)
    numeral = f'{entry.get("mod")}. ' if entry.get('mod') else ''
    head = _HEAD_RE.match(text)
    if not head:
        return numeral + text
    times = f'\u2003{head.group(2)}×' if head.group(2) else ''
    return (f'<b>{numeral}{head.group(1)}</b>{times}\n'
            + text[head.end():].lstrip('\n'))


def _plain(text: Optional[str]) -> str:
    return escape(re.sub(r'\s+', ' ', text or ''))


def _hebrew(word, entries) -> str:
    text = word.text
    source = word.get('src') if not text else text
    if source in entries:
        # A bare pointer at another entry: name the word it points at.
        text = next((w.text for w in entries[source].iter()
                     if _name(w) == 'w' and w.text), '')
    # Isolated, so two Hebrew words with a comma between keep their order.
    return f'\u2068{_plain(text)}\u2069' if text else ''


#: Slips in the source's own references.
_MISNAMED = {'Hosea': 'Hos', 'Ho': 'Hos', 'Is': 'Isa', 'iKgs': '1Kgs',
             'Zec': 'Zech', 'Jugd': 'Judg', 'Ez': 'Ezek', 'Jb': 'Job',
             'Zp': 'Zeph', 'Erz': 'Ezra', '1cHR': '1Chr', 'Jos': 'Josh'}


def _reference(ref, english) -> str:
    """A reference as a link, in the English numbering: 'Jo 4:10' is Joel
    3:10 there, and says so."""
    shown = _plain(''.join(ref.itertext()))
    m = re.match(r'(\w+)\.(\d+)\.(\d+)', ref.get('r', ''))
    if not m:
        return shown
    osis = '.'.join((_MISNAMED.get(m[1], m[1]), m[2], m[3]))
    moved = re.match(r'(\w+)\.(\d+)\.(\d+)', english.get(osis, ''))
    if moved:
        osis = moved.group()
        old = re.search(r'(?:\d+:)?\d+$', shown)
        if old:
            place = (f'{moved[2]}:{moved[3]}'
                     if ':' in old.group() or moved[2] != m[2] else moved[3])
            shown = shown[:old.start()] + place
    place_ref = sword_bridge.parse_osis_ref(osis)
    if place_ref is None:
        return shown
    book, chapter, verse = place_ref
    return f'<a ref="{book}:{chapter}:{verse}">{shown}</a>'
