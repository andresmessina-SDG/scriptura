#!/usr/bin/env python3
"""Build data/lectionary/bcp1871.json: Morning and Evening Prayer as the
Book of Common Prayer keeps them, for the Today page's Anglican office.

The psalms are the 1662 Psalter's thirty days. The lessons are the Table of
Lessons of 1871 (the Prayer Book (Tables of Lessons) Act 1871), which every
English Prayer Book printed from 1872 until 1922 carried.

Source for the daily Calendar: Lynda Howell's transcription of the 1871
table at eskimo.com/~lhowell/bcp1662/info/cal_1871/ (january.html ...
december.html), downloaded into one folder:

    python3 tools/build_lectionary.py DIR

Every cell of that transcription was read against a scan of a 1910 Prayer
Book printing the same table (archive.org, bookofcommonpray00chur_23,
pages n21-n32). Where the two differ the scan wins: FIXES holds those cells,
as printed. The Apocrypha cells, the Sunday table and the moveable holy days
are typed here from the scan (n17-n20), as printed, because the
transcription links none of the first and leaves out the rest.

The printed notation: "17 v. 9" is chapter 17 from verse 9 to its end; "41
to v. 17" stops before verse 17, which is where the next lesson begins.
"""
import html
import json
import os
import re
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import sword_bridge  # noqa: E402

OUT = os.path.join(ROOT, 'data', 'lectionary', 'bcp1871.json')
MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july',
          'august', 'september', 'october', 'november', 'december']
APOCRYPHA = {'Wisdom', 'Sirach', 'Baruch'}

# Cells the transcription has wrong, as the 1910 scan prints them.
# Key: "MM-DD n", n = 0 morning first lesson, 1 morning second, 2 evening
# first, 3 evening second.
FIXES = {
    '01-01 0': 'Genesis 17 v. 9',
    '01-27 2': 'Genesis 41 to v. 17',
    '02-05 3': 'Acts 21 v. 17 to v. 37',
    '02-13 2': 'Exodus 15 to v. 22',
    '02-15 1': 'Matthew 25 v. 31',
    '03-28 1': 'Luke 3 to v. 23',
    '04-15 3': 'Galatians 5 v. 13',
    '04-16 2': '1 Samuel 2 to v. 21',
    '06-11 1': 'Acts 4 v. 31',
    '07-12 2': 'Job 31 v. 13',
    '07-15 1': 'Acts 18 v. 24 to 19 v. 21',
    '07-18 2': 'Proverbs 4 v. 20 to 5 v. 15',
    '07-22 1': 'Acts 22 v. 23 to 23 v. 12',
    '07-24 2': 'Proverbs 14 v. 28 to 15 v. 18',
    '07-27 0': 'Proverbs 16 v. 31 to 17 v. 18',
    '07-27 3': 'Matthew 13 v. 53 to 14 v. 13',
    '08-04 3': 'Matthew 18 v. 21 to 19 v. 3',
    # The transcription has Ezekiel for thirteen days of Jeremiah.
    '08-11 0': 'Jeremiah 7 to v. 17',
    '08-12 0': 'Jeremiah 9 to v. 17',
    '08-13 0': 'Jeremiah 15',
    '08-13 1': 'Romans 11 to v. 25',
    '08-14 0': 'Jeremiah 18 to v. 18',
    '08-15 0': 'Jeremiah 21',
    '08-16 0': 'Jeremiah 22 v. 13',
    '08-17 0': 'Jeremiah 24',
    '08-18 0': 'Jeremiah 26',
    '08-19 0': 'Jeremiah 29 v. 4 to v. 20',
    '08-20 0': 'Jeremiah 31 to v. 15',
    '08-21 0': 'Jeremiah 33 to v. 14',
    '08-22 0': 'Jeremiah 35',
    '08-23 0': 'Jeremiah 36 v. 14',
    '09-07 2': 'Ezekiel 27 v. 26',
    '10-12 2': 'Habakkuk 2',
    '10-14 2': 'Zephaniah 2 v. 4',
    '10-14 3': 'Luke 11 v. 29',
    '10-15 2': 'Haggai 1',
    '10-16 2': 'Haggai 2 v. 10',
    '10-18 2': 'Sirach 38 to v. 15',  # linked as Zechariah 38
    '11-01 1': 'Hebrews 11 v. 33 & 12 to v. 7',
    '11-10 1': 'Hebrews 3 v. 7 to 4 v. 14',
    '12-21 1': 'John 20 v. 19 to v. 24',
    '12-27 1': 'John 13 v. 23 to v. 36',
}

# "Job 29 & 30 v. 1" (11 July): the next morning reads 30 v. 12, so this is
# chapter 29 and the one verse, as printed, and is written so.
ODD = {'07-11 2': {'book': 'Job', 'chapter': 29, 'verse': 1,
                   'ref': '29, 30:1'}}

# The Apocrypha cells, which the transcription prints without links.
APOCRYPHA_CELLS = {
    '10-27 2': 'Wisdom 1',
    '10-29 0': 'Wisdom 2', '10-29 2': 'Wisdom 4 v. 7',
    '10-30 0': 'Wisdom 6 to v. 22', '10-30 2': 'Wisdom 6 v. 22 to 7 v. 15',
    '10-31 0': 'Wisdom 7 v. 15', '10-31 2': 'Wisdom 8 to v. 19',
    '11-01 0': 'Wisdom 3 to v. 10', '11-01 2': 'Wisdom 5 to v. 17',
    '11-02 0': 'Wisdom 9', '11-02 2': 'Wisdom 11 to v. 15',
    '11-03 0': 'Wisdom 11 v. 15 to 12 v. 3', '11-03 2': 'Wisdom 17',
    '11-04 0': 'Sirach 1 to v. 14', '11-04 2': 'Sirach 2',
    '11-05 0': 'Sirach 3 v. 17 to v. 30', '11-05 2': 'Sirach 4 v. 10',
    '11-06 0': 'Sirach 5', '11-06 2': 'Sirach 7 v. 27',
    '11-07 0': 'Sirach 10 v. 18', '11-07 2': 'Sirach 14 to v. 20',
    '11-08 0': 'Sirach 15 v. 9', '11-08 2': 'Sirach 16 v. 17',
    '11-09 0': 'Sirach 18 to v. 15', '11-09 2': 'Sirach 18 v. 15',
    '11-10 0': 'Sirach 19 v. 13', '11-10 2': 'Sirach 22 v. 6 to v. 24',
    '11-11 0': 'Sirach 24 to v. 24', '11-11 2': 'Sirach 24 v. 24',
    '11-12 0': 'Sirach 33 v. 7 to v. 23', '11-12 2': 'Sirach 34 v. 15',
    '11-13 0': 'Sirach 35', '11-13 2': 'Sirach 37 v. 8 to v. 19',
    '11-14 0': 'Sirach 39 to v. 13', '11-14 2': 'Sirach 39 v. 13',
    '11-15 0': 'Sirach 41 to v. 14', '11-15 2': 'Sirach 42 v. 15',
    '11-16 0': 'Sirach 44 to v. 16', '11-16 2': 'Sirach 50 to v. 25',
    '11-17 0': 'Sirach 51 v. 10', '11-17 2': 'Baruch 4 to v. 21',
    '11-18 0': 'Baruch 4 v. 36 & 5',
    '12-28 2': 'Baruch 4 v. 21 to v. 31',
}

# Lessons Proper for Sundays: [morning 1, morning 2, evening 1, evening 2].
# None takes the Calendar's lesson for the day. Where evensong offers a
# choice ("Isaiah 2 or Isaiah 4 v. 2") the first is kept.
SUNDAYS = {
    'advent1': ['Isaiah 1', None, 'Isaiah 2', None],
    'advent2': ['Isaiah 5', None, 'Isaiah 11 to v. 11', None],
    'advent3': ['Isaiah 25', None, 'Isaiah 26', None],
    'advent4': ['Isaiah 30 to v. 27', None, 'Isaiah 32', None],
    'christmas1': ['Isaiah 35', None, 'Isaiah 38', None],
    'christmas2': ['Isaiah 42', None, 'Isaiah 43', None],
    'epiphany1': ['Isaiah 51', None, 'Isaiah 52 v. 13 & 53', None],
    'epiphany2': ['Isaiah 55', None, 'Isaiah 57', None],
    'epiphany3': ['Isaiah 62', None, 'Isaiah 65', None],
    'epiphany4': ['Job 27', None, 'Job 28', None],
    'epiphany5': ['Proverbs 1', None, 'Proverbs 3', None],
    'epiphany6': ['Proverbs 9', None, 'Proverbs 11', None],
    'septuagesima': ['Genesis 1 & 2 to v. 4', 'Revelation 21 to v. 9',
                     'Genesis 2 v. 4', 'Revelation 21 v. 9 to 22 v. 6'],
    'sexagesima': ['Genesis 3', None, 'Genesis 6', None],
    'quinquagesima': ['Genesis 9 to v. 20', None, 'Genesis 12', None],
    'lent1': ['Genesis 19 v. 12 to v. 30', None, 'Genesis 22 to v. 20', None],
    'lent2': ['Genesis 27 to v. 41', None, 'Genesis 28', None],
    'lent3': ['Genesis 37', None, 'Genesis 39', None],
    'lent4': ['Genesis 42', None, 'Genesis 43', None],
    'lent5': ['Exodus 3', None, 'Exodus 5', None],
    'palm_sunday': ['Exodus 9', 'Matthew 26', 'Exodus 10',
                    'Luke 19 v. 28'],
    'easter': ['Exodus 12 to v. 29', 'Revelation 1 v. 10 to v. 19',
               'Exodus 12 v. 29', 'John 20 v. 11 to v. 19'],
    'easter1': ['Numbers 16 to v. 36', '1 Corinthians 15 to v. 29',
                'Numbers 16 v. 36', 'John 20 v. 24 to v. 30'],
    'easter2': ['Numbers 20 to v. 14', None, 'Numbers 20 v. 14 to 21 v. 10',
                None],
    'easter3': ['Numbers 22', None, 'Numbers 23', None],
    'easter4': ['Deuteronomy 4 to v. 23', None,
                'Deuteronomy 4 v. 23 to v. 41', None],
    'easter5': ['Deuteronomy 6', None, 'Deuteronomy 9', None],
    'ascension1': ['Deuteronomy 30', None, 'Deuteronomy 34', None],
    'whitsun': ['Deuteronomy 16 to v. 18', 'Romans 8 to v. 18', 'Isaiah 11',
                'Galatians 5 v. 16'],
    'trinity': ['Isaiah 6 to v. 11', 'Revelation 1 to v. 9', 'Genesis 18',
                'Ephesians 4 to v. 17'],
    'trinity1': ['Joshua 3 v. 7 to 4 v. 15', None,
                 'Joshua 5 v. 13 to 6 v. 21', None],
    'trinity2': ['Judges 4', None, 'Judges 5', None],
    'trinity3': ['1 Samuel 2 to v. 27', None, '1 Samuel 3', None],
    'trinity4': ['1 Samuel 12', None, '1 Samuel 13', None],
    'trinity5': ['1 Samuel 15 to v. 24', None, '1 Samuel 16', None],
    'trinity6': ['2 Samuel 1', None, '2 Samuel 12 to v. 24', None],
    'trinity7': ['1 Chronicles 21', None, '1 Chronicles 22', None],
    'trinity8': ['1 Chronicles 29 v. 9 to v. 29', None, '2 Chronicles 1',
                 None],
    'trinity9': ['1 Kings 10 to v. 25', None, '1 Kings 11 to v. 15', None],
    'trinity10': ['1 Kings 12', None, '1 Kings 13', None],
    'trinity11': ['1 Kings 18', None, '1 Kings 19', None],
    'trinity12': ['1 Kings 22 to v. 41', None, '2 Kings 2 to v. 16', None],
    'trinity13': ['2 Kings 5', None, '2 Kings 6 to v. 24', None],
    'trinity14': ['2 Kings 9', None, '2 Kings 10 to v. 32', None],
    'trinity15': ['2 Kings 18', None, '2 Kings 19', None],
    'trinity16': ['2 Chronicles 36', None, 'Nehemiah 1 & 2 to v. 9', None],
    'trinity17': ['Jeremiah 5', None, 'Jeremiah 22', None],
    'trinity18': ['Jeremiah 36', None, 'Ezekiel 2', None],
    'trinity19': ['Ezekiel 14', None, 'Ezekiel 18', None],
    'trinity20': ['Ezekiel 34', None, 'Ezekiel 37', None],
    'trinity21': ['Daniel 3', None, 'Daniel 4', None],
    'trinity22': ['Daniel 6', None, 'Daniel 7 v. 9', None],
    'trinity23': ['Hosea 14', None, 'Joel 2 v. 21', None],
    'trinity24': ['Amos 3', None, 'Amos 5', None],
    'trinity25': ['Micah 4 & 5 to v. 8', None, 'Micah 6', None],
    'trinity26': ['Habakkuk 2', None, 'Habakkuk 3', None],
    # "Shall always be read on the Sunday next before Advent."
    'next_before_advent': ['Ecclesiastes 11 & 12', None,
                           'Haggai 2 to v. 10', None],
}

# Moveable holy days, by days from Easter. The fixed ones the Calendar
# already prints on their day.
MOVEABLE = {
    -46: ['Isaiah 58 to v. 13', 'Mark 2 v. 13 to v. 23', 'Jonah 3',
          'Hebrews 12 v. 3 to v. 18'],
    -6: ['Lamentations 1 to v. 15', 'John 14 to v. 15',
         'Lamentations 2 v. 13', 'John 14 v. 15'],
    -5: ['Lamentations 3 to v. 34', 'John 15 to v. 14',
         'Lamentations 3 v. 34', 'John 15 v. 14'],
    -4: ['Lamentations 4 to v. 21', 'John 16 to v. 16', 'Daniel 9 v. 20',
         'John 16 v. 16'],
    -3: ['Hosea 13 to v. 15', 'John 17', 'Hosea 14', 'John 13 to v. 36'],
    -2: ['Genesis 22 to v. 20', 'John 18', 'Isaiah 52 v. 13 & 53',
         '1 Peter 2'],
    -1: ['Zechariah 9', 'Luke 23 v. 50', 'Hosea 5 v. 8 to 6 v. 4',
         'Romans 6 to v. 14'],
    1: ['Exodus 15 to v. 22', 'Luke 24 to v. 13', 'Song of Solomon 2 v. 10',
        'Matthew 28 to v. 10'],
    2: ['2 Kings 13 v. 14 to v. 22', 'John 21 to v. 15',
        'Ezekiel 37 to v. 15', 'John 21 v. 15'],
    39: ['Daniel 7 v. 9 to v. 15', 'Luke 24 v. 44', '2 Kings 2 to v. 16',
         'Hebrews 4'],
    50: ['Genesis 11 to v. 10', '1 Corinthians 12 to v. 14',
         'Numbers 11 v. 16 to v. 31', '1 Corinthians 12 v. 27 & 13'],
    51: ['Joel 2 v. 21', '1 Thessalonians 5 v. 12 to v. 24',
         'Micah 4 to v. 8', '1 John 4 to v. 14'],
}

# The 1662 Psalter's thirty days: (morning, evening). Psalm 119 is read in
# sections, given as (psalm, first verse, last verse).
PSALTER = [
    ('1-5', '6-8'), ('9-11', '12-14'), ('15-17', '18'), ('19-21', '22-23'),
    ('24-26', '27-29'), ('30-31', '32-34'), ('35-36', '37'),
    ('38-40', '41-43'), ('44-46', '47-49'), ('50-52', '53-55'),
    ('56-58', '59-61'), ('62-64', '65-67'), ('68', '69-70'),
    ('71-72', '73-74'), ('75-77', '78'), ('79-81', '82-85'),
    ('86-88', '89'), ('90-92', '93-94'), ('95-97', '98-101'),
    ('102-103', '104'), ('105', '106'), ('107', '108-109'),
    ('110-113', '114-115'), ('116-118', '119:1-32'),
    ('119:33-72', '119:73-104'), ('119:105-144', '119:145-176'),
    ('120-125', '126-131'), ('132-135', '136-138'), ('139-141', '142-143'),
    ('144-146', '147-150'),
]

# Proper Psalms on certain days, keyed as church_year names the day.
PROPER_PSALMS = {
    'feast:12-25': ([19, 45, 85], [89, 110, 132]),
    'ash_wednesday': ([6, 32, 38], [102, 130, 143]),
    'good_friday': ([22, 40, 54], [69, 88]),
    'easter': ([2, 57, 111], [113, 114, 118]),
    'ascension': ([8, 15, 21], [24, 47, 108]),
    'whitsun': ([48, 68], [104, 145]),
}

_PRINTED = re.compile(
    r'^(?P<book>.+?) (?P<c1>\d+)(?: v\. (?P<v1>\d+))?'
    r'(?:(?: (?P<amp>&) (?P<c2a>\d+))?(?: to (?:(?P<c2>\d+) )?v\. (?P<v2>\d+))?)$')


def _count(book, chapter):
    if book in APOCRYPHA:
        return sword_bridge.verse_count_in('KJVA', book, chapter)
    return sword_bridge.verse_count(book, chapter)


def _span(book, c1, v1, c2, v2):
    """How a span is written after the book's name: "6", "30:1–26",
    "14–15", "22:23–23:11"."""
    if v1 == 1 and v2 == _count(book, c2):
        if sword_bridge.chapter_count(book) == 1:
            return ''                   # "Jude", "Obadiah"
        return str(c1) if c1 == c2 else f'{c1}\u2013{c2}'
    if v1 == 1 and c1 != c2:
        return f'{c1}\u2013{c2}:{v2}'
    if c1 == c2:
        return f'{c1}:{v1}\u2013{v2}'
    return f'{c1}:{v1}\u2013{c2}:{v2}'


def _lesson(book, spans):
    """The lesson as Today's links take it: where it opens, and the
    reference after the book's name, "1, 3" when it reads two places."""
    c1, v1 = spans[0][0], spans[0][1]
    out = {'book': book, 'chapter': c1, 'verse': v1,
           'ref': ', '.join(_span(book, *s) for s in spans)}
    if book in APOCRYPHA:
        out['apocrypha'] = True
    return out


def printed(text):
    """A lesson in the 1871 table's notation."""
    m = _PRINTED.match(text)
    if not m:
        raise ValueError(f'cannot read {text!r}')
    book = m['book']
    c1 = int(m['c1'])
    v1 = int(m['v1'] or 1)
    c2 = int(m['c2a'] or m['c2'] or c1)
    if m['v2']:
        v2 = int(m['v2']) - 1           # "to v. 17" stops before 17
        if v2 == 0:                     # "to 19 v. 1" ends chapter 18
            c2 -= 1
            v2 = _count(book, c2)
    else:
        v2 = _count(book, c2)
    if not v2:
        raise ValueError(f'{text!r}: no such chapter in {book}')
    return _lesson(book, [(c1, v1, c2, v2)])


_REF = re.compile(r'^(?P<book>.+?)(?: ?(?P<c1>\d+)(?::(?P<v1>\d+))?'
                  r'(?:-(?:(?P<c2>\d+):)?(?P<v2>\d+|end))?)?$')
_BOOKS = {'2Peter': '2 Peter', 'Psalm': 'Psalms'}


def _from_refs(refs):
    """The transcription's links for one cell. Its "-17" is the printed "to
    v. 17", which stops before 17; a link that runs to the chapter's last
    verse is the printed "v. 31", which runs to the end."""
    spans = []
    for ref in refs:
        ref = re.sub(r'\s+-\s*|\s*-\s+', '-', ref.strip())
        ref = re.sub(r':(\d+):1-', r':\1-', ref)     # "Mark 6:14:1-30"
        m = _REF.match(ref)
        if not m:
            raise ValueError(f'cannot read link {ref!r}')
        book = _BOOKS.get(m['book'], m['book'])
        c1 = int(m['c1'] or 1)          # "Philemon", "Jude"
        v1 = int(m['v1'] or 1)
        c2 = int(m['c2'] or c1)
        last = _count(book, c2)
        if not last:
            raise ValueError(f'{ref!r}: no such chapter')
        if m['v2'] in (None, 'end', '999') or int(m['v2']) >= last:
            v2 = last
        else:
            v2 = int(m['v2']) - 1
        spans.append([book, c1, v1, c2, v2])
    # "14 & 15 to v. 8" arrives as two links; one lesson reads on.
    joined = [spans[0]]
    for s in spans[1:]:
        p = joined[-1]
        if s[0] == p[0] and s[1] == p[3] + 1 and s[2] == 1 \
                and p[4] == _count(p[0], p[3]):
            p[3], p[4] = s[3], s[4]
        elif s[0] == p[0]:
            joined.append(s)
        else:
            raise ValueError(f'two books in one cell: {refs}')
    return _lesson(joined[0][0], [s[1:] for s in joined])


def _parse_month(path):
    s = open(path, encoding='latin-1').read()
    for row in re.findall(r'<TR\b.*?</TR>', s, re.S | re.I):
        day = re.search(r'NAME\s*=\s*"Day(\d+)"', row)
        if not day:
            continue
        cells = re.findall(r'<TD\b[^>]*>(.*?)</TD>', row, re.S | re.I)[-4:]
        refs = [[urllib.parse.unquote_plus(html.unescape(h)) for h in
                 re.findall(r'search=([^"&]+)"', c)] for c in cells]
        yield int(day.group(1)), refs


def _psalms(spec):
    if ':' in spec:
        n, verses = spec.split(':')
        a, b = verses.split('-')
        return [{'psalm': int(n), 'from': int(a), 'to': int(b)}]
    a, _, b = spec.partition('-')
    return [{'psalm': n} for n in range(int(a), int(b or a) + 1)]


def build(src):
    days = {}
    for mi, month in enumerate(MONTHS, 1):
        for d, refs in _parse_month(os.path.join(src, f'{month}.html')):
            key = f'{mi:02d}-{d:02d}'
            row = []
            for n, cell in enumerate(refs):
                cell_key = f'{key} {n}'
                if cell_key in APOCRYPHA_CELLS:
                    if cell:
                        raise ValueError(f'{cell_key}: linked Apocrypha')
                    row.append(printed(APOCRYPHA_CELLS[cell_key]))
                elif cell_key in ODD:
                    row.append(dict(ODD[cell_key]))
                elif cell_key in FIXES:
                    row.append(printed(FIXES[cell_key]))
                elif not cell:
                    raise ValueError(f'{cell_key}: empty cell')
                else:
                    row.append(_from_refs(cell))
            days[key] = row
    if len(days) != 366:
        raise ValueError(f'{len(days)} days')
    for table in (APOCRYPHA_CELLS, FIXES):
        for k in table:
            if k[:5] not in days:
                raise ValueError(f'{k}: no such day')
    return {
        'source': 'Book of Common Prayer: the 1662 Psalter and the Table '
                  'of Lessons of 1871',
        'days': days,
        'sundays': {k: [printed(x) if x else None for x in v]
                    for k, v in SUNDAYS.items()},
        'moveable': {str(k): [printed(x) for x in v]
                     for k, v in MOVEABLE.items()},
        'psalter': [[_psalms(m), _psalms(e)] for m, e in PSALTER],
        'proper_psalms': {k: [[{'psalm': n} for n in m],
                              [{'psalm': n} for n in e]]
                          for k, (m, e) in PROPER_PSALMS.items()},
    }


def main():
    data = build(sys.argv[1])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
        f.write('\n')
    print(f'{OUT}: {len(data["days"])} days, {len(data["sundays"])} '
          f'Sundays, {len(data["moveable"])} moveable holy days')


if __name__ == '__main__':
    main()
