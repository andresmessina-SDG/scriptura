#!/usr/bin/env python3
"""Build Scriptura's Historical Commentaries pack from a checkout of
HistoricalChristianFaith/Commentaries-Database.

Each top-level folder in that repo is a "father" (a person such as
Augustine, or a source such as the book of Acts quoting an OT verse) with
a `metadata.toml` giving its `default_year` and `wiki` link. Inside are
verse-keyed files named `<Book> <chapter>_<verse>[-<verse>|-<ch>_<verse>].toml`,
each holding one or more `[[commentary]]` entries.

We keep only public-domain authors — those whose year is before the U.S.
public-domain cutoff (default 1928) — because the upstream LICENSE's
public-domain dedication explicitly does NOT cover the modern fair-use
excerpts, and we redistribute this as a bundled pack. For the same reason
a quotation with no link to where it is from is dropped, unless it is a
Bible passage (those are all King James text). Books the app can't open are
dropped. The output is a compact SQLite file with one denormalised `quotes` table plus a
`pack_meta` table.

With --writings, a checkout of the sister Writings-Database, each quotation
from a page that says a machine translated it, or that gives a new
translation and names no translator, is marked so (the `translation`
column) and the reader is told.

Usage:
    build_catena_pack.py <commentaries-db-dir> <output.db>
        [--writings DIR] [--cutoff YEAR]
"""

import argparse
import html
import os
import re
import sqlite3
import subprocess
import tomllib
import urllib.parse
from datetime import timezone, datetime

# The books the app opens: the 66, and those of the KJV Apocrypha that
# upstream has commentary on.
CANON = {
    'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy', 'Joshua',
    'Judges', 'Ruth', '1 Samuel', '2 Samuel', '1 Kings', '2 Kings',
    '1 Chronicles', '2 Chronicles', 'Ezra', 'Nehemiah', 'Esther', 'Job',
    'Psalms', 'Proverbs', 'Ecclesiastes', 'Song of Solomon', 'Isaiah',
    'Jeremiah', 'Lamentations', 'Ezekiel', 'Daniel', 'Hosea', 'Joel',
    'Amos', 'Obadiah', 'Jonah', 'Micah', 'Nahum', 'Habakkuk', 'Zephaniah',
    'Haggai', 'Zechariah', 'Malachi', 'Matthew', 'Mark', 'Luke', 'John',
    'Acts', 'Romans', '1 Corinthians', '2 Corinthians', 'Galatians',
    'Ephesians', 'Philippians', 'Colossians', '1 Thessalonians',
    '2 Thessalonians', '1 Timothy', '2 Timothy', 'Titus', 'Philemon',
    'Hebrews', 'James', '1 Peter', '2 Peter', '1 John', '2 John', '3 John',
    'Jude', 'Revelation',
    'Tobit', 'Judith', 'Additions to Esther', 'Wisdom', 'Sirach', 'Baruch',
    'Prayer of Azariah', 'Susanna', 'Bel and the Dragon', '1 Maccabees',
    '2 Maccabees',
}

# HCF book spellings that differ from the app's canonical names.
ALIASES = {
    'Psalm': 'Psalms',
    '1 Pet': '1 Peter',
    '2 Pet': '2 Peter',
}

UNKNOWN_YEAR = 9999  # upstream sentinel for "date unknown"

# The father_category taxonomy the upstream metadata now carries, in the order
# the reader lays the "traditions" out (Scripture-adjacent, then the father
# traditions roughly chronologically, then councils/liturgies/pseudonymous).
# A father whose metadata omits the field falls back to UNCATEGORIZED.
CATEGORY_ORDER = [
    'Second Temple Judaism',
    'Canonical Scriptures',
    'Apocrypha, Pseudepigrapha & Early Documents',
    'Early Fathers (Pre-Nicaea)',
    'Eastern & Byzantine Theology',
    'Syriac & Oriental Theology',
    'Western & Medieval Theology',
    'Reformation & Modern',
    'Councils & Canons',
    'Liturgies & Hymns',
    'Pseudonymous Works',
]
UNCATEGORIZED = 'Uncategorized'

# Attributions upstream has wrong, by folder: {folder: {author, year, category,
# wiki}}, each field optional.
AUTHOR_CORRECTIONS: dict[str, dict] = {
    # The Remigius of the Catena Aurea is "a Monk of Auxerre in the ixth
    # century" (Newman's preface to it), not the bishop who baptized Clovis.
    # Upstream issue #29.
    'Remigius of Rheims': {
        'author': 'Remigius of Auxerre', 'year': 908,
        'wiki': 'https://en.wikipedia.org/wiki/Remigius_of_Auxerre'},
    # Gathered at Laon early in the twelfth century; 1274 is Aquinas's death.
    'Glossa Ordinaria': {'year': 1120},
    'Gregory the Dialogist': {'author': 'Gregory the Great'},
    # Its one quotation is from Panarion 75, which is against Aerius, a
    # presbyter still living when Epiphanius wrote it.
    'Arius': {
        'author': 'Aerius of Sebaste', 'year': 375,
        'wiki': 'https://en.wikipedia.org/wiki/Aerius_of_Sebaste'},
}

# A work under a father's name that its own title says is not his:
# (folder, the title's first words) -> the author it is filed under.
_PSEUDO_TITLE = re.compile(
    r'^(?:(Epistles?) of )?Pseudo-(Ignatius|Tertullian|Cyprian) (.+)$')
_PSEUDO_FOLDERS = {'Ignatius of Antioch', 'Tertullian', 'Cyprian'}

# Files upstream has under the wrong verse or the wrong father, by its own
# issue #52, each read against the text: the place it belongs to, or None to
# drop a copy whose true author's own folder has the passage.
FILE_CORRECTIONS: dict[tuple[str, str, str], tuple[str, str] | None] = {
    ('Bede', 'Luke 8_6', '"And some fell on rocky ground'): ('Luke', '8_13'),
    ('Basil of Caesarea', 'Luke 16_22', '(In Esai. 5.) Hell is'): None,
    ('Theophylact of Ohrid', 'Luke 1_40', 'Learn also, O virgins'): None,
    ('Cyril of Alexandria', 'Luke 19_32-34', 'Those men who were'): None,
}

# A word in the Catena Aurea with the letter of a lost footnote run into it:
# "keeping it, Christ loved himq." Read one by one: a rule would take
# "hastenings" and "Jerusalemb" alike.
STRAY_LETTERS = {w: w[:-1] for w in """
    Aaronh Abrahame Ahazg Babylonn Baptisme Bloodc Bodya Buty Catholicx Christc
    Christe Davidy Elijahc Faustusa Godm Gospela Heavenb Hebrewa Hereticsb Himf
    Himq Holyd Jerusalemb Johnq Lordi Lordr Marye Navec Origena Origenf Racheli
    Rahabr Thise Virgind allb anothera attainedd baptismb baptisme baptismg
    bitternessz bodyb booksi breakingd brethrena bridea builtr burntx chrismb
    committedh confirmatione crimed deniedb devilso drinkb drinkg easta exampleg
    firem foundh highd hime himq hourd incensec isq labouringh languaget leti
    lifetimeu loftya meritsh naturesa notr oathc oned possiblel preachingb
    presencea readingc readl religiono resurrectiond revelationa righteousnessu
    rootse sayp scarleta senseso separatec servantu sicknessess sinsc sinsd
    spirita supposeb synagoguek teethk thata thea thingsb thisa thusb treeg
    uncleannessa understandingc vesselk virginitya virginq watera willingo
    worksa writesu yearss""".split()}
_STRAY_RE = re.compile(r'\b(?:' + '|'.join(STRAY_LETTERS) + r')\b')

# Oecumenius on Acts is partly a chain of other men's comments, each closed
# with its writer's name in capitals: "[CHRYSOSTOM]".
_CHAIN_TAG = re.compile(r'\s*\[([A-Z][A-Z ,.]+)\]\s*$')
_CHAIN_NAMES = {
    'CHRYSOSTOM': 'John Chrysostom', 'AMMONIUS': 'Ammonius of Alexandria',
    'EUSEBIUS': 'Eusebius', 'CYRIL': 'Cyril', 'DIDYMUS': 'Didymus the Blind',
    'JOSEPHUS': 'Josephus', 'THEODORE OF HERACLEA': 'Theodore of Heraclea',
    'ISIDORE': 'Isidore', 'LETTER FROM ISIDORE': 'Isidore',
    'ORIGEN': 'Origen', 'SEVERUS': 'Severus of Antioch',
    'APOLLINARIS OF LAODICEA': 'Apollinaris of Laodicea',
    'HESYCHIUS OF JERUSALEM': 'Hesychius of Jerusalem',
    'SEVERIAN OF GABALA': 'Severian of Gabala', 'EVAGRIUS': 'Evagrius',
    'SEVERUS THE HOLY ARCHBISHOP OF ANTIOCH': 'Severus of Antioch',
    'SEVERUS THE ARCHBISHOP OF ANTIOCH': 'Severus of Antioch',
    'OF SAINT EPIPHANIUS, BISHOP OF CYPRUS,': 'Epiphanius of Salamis',
}

# Words kept lowercase when title-casing an ALL-CAPS source title.
_TITLE_SMALL_WORDS = {'a', 'an', 'and', 'at', 'by', 'for', 'from', 'in',
                      'of', 'on', 'or', 'the', 'to', 'with'}

# A location is `ch_v` followed by any number of `-[ch_]v` segments: a single
# verse, a range, a cross-chapter range, or a father's multi-verse block a
# curator wrote as a list ("20_23-24-26"). `_SEG_RE` reads one segment.
_FN_RE = re.compile(r'^(?P<book>.+?) (?P<loc>\d+_\d+(?:-(?:\d+_)?\d+)*)\.toml$')
_SEG_RE = re.compile(r'^(?:(?P<ch>\d+)_)?(?P<v>\d+)$')


def tame_title(title):
    """An ALL-CAPS source title ("FRAGMENTS ON JOHN 12") to title case; a title
    carrying any lowercase passes through untouched. Small words stay lower,
    roman numerals and locator tokens (XII.3, 215:2) keep their shape. Formerly
    catena_reader._display_title — now baked into the pack."""
    if not title or any(c.islower() for c in title):
        return title
    words = []
    for i, w in enumerate(title.split()):
        lw = w.lower()
        if i and lw in _TITLE_SMALL_WORDS:
            words.append(lw)
        elif re.fullmatch('[IVXLCDM]+', w):
            words.append(w)
        elif any(c.isdigit() for c in w) and not w.isdigit():
            words.append(w)
        else:
            words.append(w.capitalize())
    return ' '.join(words)


def clean_source_title(title, author):
    """Display form of a source title: ALL-CAPS tamed, and a leading repeat of
    the author's name dropped ("Irenaeus Against Heresies Book 3" under an
    Irenaeus eyebrow -> "Against Heresies Book 3"). Formerly the reader's
    _display_title + _source_title, now applied at build time."""
    title = (title or '').strip()
    if author and title.lower().startswith(author.lower()):
        rest = title[len(author):].lstrip(' ,:;-–—')
        if rest:
            title = rest
    # What is left of "Ambrosiaster's Commentary on Romans" and "Apostolic
    # Constitutions (Book VII), Section 2".
    title = re.sub(r"^['’]s ", '', title)
    title = re.sub(r'^\((Book [IVXL]+)\),? ', r'\1, ', title)
    # One title begins with the end of the quotation before it.
    title = re.sub(r'^[a-z].{100,}\.(?=FRAGMENT \d+$)', '', title, flags=re.S)
    title = tame_title(title)
    return title[:1].upper() + title[1:] or None


def clean_suffix(suffix):
    """Normalize an author suffix: strip surrounding whitespace and wrap a bare
    verse locator (" 10:23-33") in parentheses; suffixes that already carry
    their own parenthesis or prose pass through. Formerly the reader's
    _author_parts wrapping, now baked in."""
    suffix = (suffix or '').strip()
    if suffix and '(' not in suffix:
        suffix = f'({suffix})'
    return suffix or None


def encode(chapter, verse):
    """Verse key as the upstream encodes it: chapter*1e6 + verse."""
    return chapter * 1_000_000 + verse


def parse_location(loc):
    """'3_16' / '3_16-18' / '7_53-8_11' / '20_23-24-26' -> (start, end) encoded.
    The last shape is a father's multi-verse block a curator wrote as a list
    (verses 23, 24 ... 26); file it as one continuous span from the first verse
    to the last, ignoring the intermediate markers. A bare trailing verse
    inherits the start chapter; a `ch_v` segment carries its own chapter."""
    parts = loc.split('-')
    first = _SEG_RE.match(parts[0])
    last = _SEG_RE.match(parts[-1])
    if first is None or last is None or first['ch'] is None:
        return None
    start_ch = int(first['ch'])
    end_ch = int(last['ch']) if last['ch'] is not None else start_ch
    return encode(start_ch, int(first['v'])), encode(end_ch, int(last['v']))


def app_place(book, start, end):
    """Upstream files Susanna and Bel as Daniel 13 and 14, and the Greek
    chapters of Esther after the Hebrew ones. The app has each as a book."""
    if book == 'Daniel' and start >= encode(13, 0):
        if start >= encode(14, 0):
            shift, book = 13, 'Bel and the Dragon'
        else:
            shift, book = 12, 'Susanna'
        return book, start - encode(shift, 0), end - encode(shift, 0)
    if book == 'Esther' and start >= encode(10, 4):
        return 'Additions to Esther', start, end
    return book, start, end


# What a page of Writings-Database says of its translation. It names no one,
# or it says a machine made it or revised it.
UNNAMED, MACHINE = 1, 2
_MACHINE = re.compile(
    r'(?:translat\w+|revised|made)\s+(?:\w+\s+){0,4}(?:by|with|via|using|through)'
    r'\s+(?:\w+\s+)?(?:ChatGPT|Claude|GPT|AI\b|Google Translate|DeepL)'
    r'|ChatGPT|\bAI[- ]translat|[Mm]achine.translat')
_RELEASED = re.compile(
    r'(?:This|The) (?:new )?(?:English )?translation (?:is|was|has been)'
    r'(?: hereby)? (?:released|dedicated|placed)')
_NAMED = re.compile(r'[Tt]ranslated (?:\w+ ){0,4}by [A-Z]')


def translation_of(page):
    """How `page`, the HTML of a work, says it was translated: UNNAMED,
    MACHINE, or 0 for a page that names a translator or says nothing."""
    head = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', page[:12000]))
    if _MACHINE.search(head):
        return MACHINE
    m = _RELEASED.search(head)
    # A list of the other English translations names their translators.
    if m and not _NAMED.search(head[:m.start()].split(
            'Other English translation')[0]):
        return UNNAMED
    return 0


class Writings:
    """The pages a quotation's source_url points to, in a local checkout."""

    def __init__(self, folder):
        self._folder = folder
        self._seen = {}

    def translation(self, url):
        if not self._folder or 'historicalchristian.faith' not in (url or ''):
            return 0
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        path = urllib.parse.unquote((query.get('file') or [''])[0])
        if path not in self._seen:
            whole = os.path.realpath(os.path.join(self._folder, path))
            root = os.path.realpath(self._folder) + os.sep
            self._seen[path] = 0
            if whole.startswith(root) and os.path.isfile(whole):
                with open(whole, encoding='utf-8', errors='replace') as f:
                    self._seen[path] = translation_of(f.read())
        return self._seen[path]


def era_for(year):
    """Bucket a year (AD) into a study-friendly church-history era."""
    if year is None or year == UNKNOWN_YEAR:
        return 'Unknown'
    if year < 325:
        return 'Ante-Nicene'
    if year < 600:
        return 'Nicene & Post-Nicene'
    if year < 1454:
        return 'Medieval'
    if year < 1700:
        return 'Reformation'
    return 'Modern'


def read_metadata(folder):
    """Return (default_year:int|None, wiki:str, category:str, condemned:bool)
    from a father's metadata.toml."""
    path = os.path.join(folder, 'metadata.toml')
    if not os.path.isfile(path):
        return None, '', UNCATEGORIZED, False
    try:
        with open(path, 'rb') as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None, '', UNCATEGORIZED, False
    year = data.get('default_year')
    try:
        year = int(year) if year is not None else None
    except (TypeError, ValueError):
        year = None
    category = str(data.get('father_category') or '').strip() or UNCATEGORIZED
    condemned = bool(data.get('condemned_by_council'))
    return year, str(data.get('wiki', '') or ''), category, condemned


def git_commit(repo_dir):
    try:
        return subprocess.run(
            ['git', '-C', repo_dir, 'rev-parse', 'HEAD'],
            capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return ''


def build(src_dir, out_path, cutoff, writings=None):
    pages = Writings(writings)
    conn = sqlite3.connect(out_path)
    conn.executescript("""
        DROP TABLE IF EXISTS quotes;
        DROP TABLE IF EXISTS pack_meta;
        CREATE TABLE quotes (
            book          TEXT NOT NULL,
            loc_start     INTEGER NOT NULL,
            loc_end       INTEGER NOT NULL,
            author        TEXT NOT NULL,
            author_suffix TEXT,
            year          INTEGER,
            era           TEXT,
            category      TEXT,
            condemned     INTEGER,
            source_title  TEXT,
            source_url    TEXT,
            wiki_url      TEXT,
            text          TEXT NOT NULL,
            translation   INTEGER NOT NULL
        );
        CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT);
    """)

    stats = {
        'authors_kept': 0, 'authors_dropped': [], 'authors_no_year': 0,
        'quotes': 0, 'files_skipped_apocrypha': 0, 'files_bad_name': [],
        'unmatched_books': set(), 'era_counts': {}, 'category_counts': {},
        'dupes_dropped': 0, 'corrected': [], 'no_source': 0,
        'no_source_authors': set(), 'files_corrected': 0,
        'translation_counts': {},
    }
    rows = []
    seen = set()  # (book, loc_start, loc_end, author, text) — drop exact dups

    def add(place, text, c, author, year, category, condemned, wiki,
            correction):
        title = clean_source_title(c.get('source_title'), author)
        suffix = clean_suffix(c.get('append_to_author_name'))
        if c.get('time') is not None and not (correction
                                              and 'year' in correction):
            try:
                year = int(c['time'])
            except (TypeError, ValueError):
                pass
        pseudo = (_PSEUDO_TITLE.match(title or '')
                  if author in _PSEUDO_FOLDERS else None)
        if pseudo:
            author = f'Pseudo-{pseudo[2]}'
            title = tame_title(
                f'{pseudo[1]} {pseudo[3]}' if pseudo[1] else pseudo[3])
            year, category, wiki = UNKNOWN_YEAR, 'Pseudonymous Works', ''
        if suffix and 'Aquinas' in suffix:
            text = _STRAY_RE.sub(lambda m: STRAY_LETTERS[m[0]], text)
        tag = (_CHAIN_TAG.search(text) if author == 'Oecumenius' else None)
        who = tag and _CHAIN_NAMES.get(tag[1].split(' FROM THE')[0])
        if tag and who and not suffix:
            text = text[:tag.start()]
            suffix = f'(quoting {who})'
        if '&#' in text or '&amp;' in text:
            text = html.unescape(text)
        key = (*place, author, text)
        if key in seen:          # exact duplicate — same voice, place
            stats['dupes_dropped'] += 1
            return
        seen.add(key)
        translation = pages.translation(c.get('source_url'))
        era = era_for(year)
        for name, value in (('era_counts', era), ('category_counts', category),
                            ('translation_counts', translation)):
            stats[name][value] = stats[name].get(value, 0) + 1
        rows.append((*place, author, suffix, year, era, category,
                     int(condemned), title, c.get('source_url') or None,
                     wiki or None, text, translation))
        stats['quotes'] += 1

    for entry in sorted(os.scandir(src_dir), key=lambda e: e.name):
        # `.git` and `.github` are directories too, and counting them as
        # authors is what made this tool report two authors with no year
        # when every author folder has one.
        # `Summary` holds upstream's own AI-written digests, not a father's.
        if (not entry.is_dir() or entry.name.startswith('.')
                or entry.name == 'Summary'):
            continue
        default_year, wiki, category, condemned = read_metadata(entry.path)
        author = entry.name
        correction = AUTHOR_CORRECTIONS.get(entry.name)
        if correction:
            author = correction.get('author', author)
            default_year = correction.get('year', default_year)
            category = correction.get('category', category)
            wiki = correction.get('wiki', wiki)
            stats['corrected'].append((entry.name, author))
        if default_year is None:
            stats['authors_no_year'] += 1
        # Public-domain gate: drop authors with a known year at/after cutoff.
        if default_year is not None and default_year != UNKNOWN_YEAR \
                and default_year >= cutoff:
            stats['authors_dropped'].append((entry.name, default_year))
            continue
        stats['authors_kept'] += 1

        for fn in os.listdir(entry.path):
            if fn == 'metadata.toml' or not fn.endswith('.toml'):
                continue
            fm = _FN_RE.match(fn)
            if not fm:
                stats['files_bad_name'].append(f'{entry.name}/{fn}')
                continue
            book = ALIASES.get(fm['book'], fm['book'])
            if book not in CANON:
                stats['files_skipped_apocrypha'] += 1
                stats['unmatched_books'].add(fm['book'])
                continue
            loc = parse_location(fm['loc'])
            if loc is None:
                stats['files_bad_name'].append(f'{entry.name}/{fn}')
                continue
            loc_start, loc_end = loc

            try:
                with open(os.path.join(entry.path, fn), 'rb') as f:
                    doc = tomllib.load(f)
            except (OSError, tomllib.TOMLDecodeError):
                stats['files_bad_name'].append(f'{entry.name}/{fn}')
                continue

            for c in doc.get('commentary', []):
                text = (c.get('quote') or '').strip()
                if not text:
                    continue
                if (not c.get('source_url')
                        and category != 'Canonical Scriptures'):
                    stats['no_source'] += 1
                    stats['no_source_authors'].add(author)
                    continue
                place = (book, loc_start, loc_end)
                for (folder, file, opens), to in FILE_CORRECTIONS.items():
                    if (folder == entry.name and file == fn[:-len('.toml')]
                            and text.startswith(opens)):
                        stats['files_corrected'] += 1
                        place = (to[0], *parse_location(to[1])) if to else None
                        break
                if place is None:
                    continue
                add(app_place(*place), text, c, author, default_year,
                    category, condemned, wiki, correction)

    conn.executemany(
        'INSERT INTO quotes (book, loc_start, loc_end, author, author_suffix, '
        'year, era, category, condemned, source_title, source_url, wiki_url, '
        'text, translation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', rows)
    conn.execute(
        'CREATE INDEX idx_quotes_book_loc ON quotes (book, loc_start, loc_end)')

    meta = {
        'schema': '3',
        'built': datetime.now(timezone.utc).strftime('%Y-%m-%d'),
        'source': 'HistoricalChristianFaith/Commentaries-Database',
        'source_commit': git_commit(src_dir),
        'pd_cutoff': str(cutoff),
        'quote_count': str(stats['quotes']),
        'grouping': 'category',
    }
    conn.executemany('INSERT INTO pack_meta (key, value) VALUES (?,?)',
                     list(meta.items()))
    conn.commit()
    conn.execute('VACUUM')
    conn.close()
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('src_dir', help='Commentaries-Database checkout')
    ap.add_argument('out_path', help='output .db path')
    ap.add_argument('--cutoff', type=int, default=1928,
                    help='drop authors whose year is >= this (default 1928)')
    ap.add_argument('--writings', metavar='DIR',
                    help='Writings-Database checkout, to mark new and machine '
                         'translations')
    args = ap.parse_args(argv)

    if not os.path.isdir(args.src_dir):
        ap.error(f'not a directory: {args.src_dir}')

    stats = build(args.src_dir, args.out_path, args.cutoff, args.writings)

    size_mb = os.path.getsize(args.out_path) / (1 << 20)
    print(f'Built {args.out_path}  ({size_mb:.1f} MB)')
    print(f'  authors kept:    {stats["authors_kept"]}')
    print(f'  authors dropped: {len(stats["authors_dropped"])} '
          f'(year >= {args.cutoff})')
    for name, yr in sorted(stats['authors_dropped'], key=lambda x: x[1]):
        print(f'      {yr}  {name}')
    print(f'  authors w/o year: {stats["authors_no_year"]}')
    print(f'  quotes:          {stats["quotes"]}')
    print(f'  exact dupes dropped: {stats["dupes_dropped"]}')
    print(f'  no link, dropped:  {stats["no_source"]}')
    print(f'  files corrected: {stats["files_corrected"]} '
          f'of {len(FILE_CORRECTIONS)}')
    print(f'  translations: {stats["translation_counts"]} '
          '(1 no translator named, 2 by machine)')
    for orig, fixed in stats['corrected']:
        print(f'  attribution fixed: {orig!r} -> {fixed!r}')
    print(f'  apocrypha files skipped: {stats["files_skipped_apocrypha"]} '
          f'({", ".join(sorted(stats["unmatched_books"]))})')
    if stats['files_bad_name']:
        print(f'  unparseable filenames: {len(stats["files_bad_name"])} '
              f'(e.g. {stats["files_bad_name"][:3]})')
    print('  per category:')
    for cat in CATEGORY_ORDER + [UNCATEGORIZED]:
        if cat in stats['category_counts']:
            print(f'      {stats["category_counts"][cat]:>7}  {cat}')


if __name__ == '__main__':
    main()
