#!/usr/bin/env python3
"""Build data/lectionary/missal1962.json: the Epistle and Gospel of the
Roman Missal under the rubrics of 1960 (the 1962 Missal), for the Today
page's Catholic tradition.

Source: Divinum Officium (MIT licence), the Latin Mass propers in
web/www/missa/Latin and the commons in web/www/horas/Latin/Commune, from https://github.com/DivinumOfficium/divinum-officium

    python3 tools/build_missal.py PATH/TO/web/www/missa/Latin

Only the references are taken; the page opens them in a Bible. A file may
hold one section several times under conditions ("(rubrica 196)"), and may
take a section, or all it lacks, from another file ("@Tempora/Pasc5-4").
Both are resolved here as the 1960 rubrics read them.

Kept: every day of the Proper of Seasons that has readings of its own (the
Sundays, Lent and Passiontide, the octaves, the Ember days) and the
principal feasts the app's church calendar names. A weekday without
readings of its own is left out, and the page shows its Sunday's Mass, as
the rubrics do for a feria.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data', 'lectionary', 'missal1962.json')

# The principal fixed feasts church_year names for the Roman calendar; the
# Mass of Christmas is the third, the Mass of the day; Christmas Eve has
# its own vigil Mass.
FEASTS = {'01-01': '01-01', '01-06': '01-06', '02-02': '02-02',
          '03-19': '03-19', '03-25': '03-25', '06-24': '06-24',
          '06-29': '06-29', '07-25': '07-25', '08-06': '08-06',
          '08-15': '08-15', '09-29': '09-29', '11-01': '11-01',
          '11-02': '11-02m1', '12-08': '12-08', '12-25': '12-25m3',
          '12-24': '12-24', '12-26': '12-26', '12-27': '12-27', '12-28': '12-28'}

# The Vulgate's names, as the app's books.
BOOKS = {
    'Gen': 'Genesis', 'Exod': 'Exodus', 'Exodi': 'Exodus',
    'Lev': 'Leviticus', 'Num': 'Numbers', 'Deut': 'Deuteronomy',
    'Jos': 'Joshua', 'Judic': 'Judges', 'Ruth': 'Ruth',
    '1 Reg': '1 Samuel', '2 Reg': '2 Samuel', '3 Reg': '1 Kings',
    '4 Reg': '2 Kings', '1 Par': '1 Chronicles', '2 Par': '2 Chronicles',
    '1 Esdr': 'Ezra', '2 Esdr': 'Nehemiah', 'Neh': 'Nehemiah',
    'Tob': 'Tobit', 'Judith': 'Judith', 'Esth': 'Esther', 'Job': 'Job',
    'Ps': 'Psalms', 'Prov': 'Proverbs', 'Pro': 'Proverbs',
    'Eccl': 'Ecclesiastes', 'Cant': 'Song of Solomon', 'Sap': 'Wisdom',
    'Eccli': 'Sirach', 'Is': 'Isaiah', 'Isa': 'Isaiah', 'Jer': 'Jeremiah',
    'Lam': 'Lamentations', 'Thren': 'Lamentations', 'Bar': 'Baruch',
    'Ezech': 'Ezekiel', 'Dan': 'Daniel', 'Osee': 'Hosea', 'Joel': 'Joel',
    'Amos': 'Amos', 'Jon': 'Jonah', 'Mich': 'Micah', 'Soph': 'Zephaniah',
    'Agg': 'Haggai', 'Zach': 'Zechariah', 'Mal': 'Malachi',
    '1 Mach': '1 Maccabees', '2 Mach': '2 Maccabees',
    'Matt': 'Matthew', 'Marc': 'Mark', 'Luc': 'Luke', 'Joann': 'John',
    'Joannes': 'John', 'John': 'John', 'Act': 'Acts', 'Acts': 'Acts',
    'Rom': 'Romans', '1 Cor': '1 Corinthians', '2 Cor': '2 Corinthians',
    'Gal': 'Galatians', 'Eph': 'Ephesians', 'Ephes': 'Ephesians',
    'Phil': 'Philippians', 'Philipp': 'Philippians', 'Col': 'Colossians',
    '1 Thess': '1 Thessalonians', '2 Thess': '2 Thessalonians',
    '1 Tim': '1 Timothy', '2 Tim': '2 Timothy', 'Tit': 'Titus',
    'Hebr': 'Hebrews', 'Heb': 'Hebrews', 'Jac': 'James', 'Jas': 'James',
    '1 Pet': '1 Peter', '2 Pet': '2 Peter', '1 Petri': '1 Peter',
    '1 Joann': '1 John', 'Apoc': 'Revelation',
    '1 Joannes': '1 John', '1 Joannnes': '1 John', '1 John': '1 John',
    '2 Petri': '2 Peter', 'Ab': 'Obadiah', 'Acta': 'Acts', 'Ap': 'Revelation',
    'Apo': 'Revelation', 'Baruch': 'Baruch', 'Eccle': 'Ecclesiastes',
    'Eccles': 'Ecclesiastes', 'Esdr': 'Ezra', 'Esther': 'Esther',
    'Ex': 'Exodus', 'Exodus': 'Exodus', 'Ezek': 'Ezekiel',
    'Genesis': 'Genesis', 'Habac': 'Habakkuk', 'Habacuc': 'Habakkuk',
    'Hos': 'Hosea', 'Iob': 'Job', 'Isai': 'Isaiah', 'Jc': 'James',
    'Jo': 'John', 'Joan': 'John', 'Joh': 'John', 'Jud': 'Jude',
    'Levit': 'Leviticus', 'Malach': 'Malachi', 'Mt': 'Matthew',
    'Philip': 'Philippians', 'Sir': 'Sirach', 'Joël': 'Joel', 'Jonæ': 'Jonah',
}
DEUTEROCANON = {'Tobit', 'Judith', 'Wisdom', 'Sirach', 'Baruch',
                '1 Maccabees', '2 Maccabees'}

_TRUE = ('rubrica 196', 'rubrica 1960')


def _holds(cond):
    """Whether a section's condition holds under the 1960 rubrics."""
    cond = cond.strip().lower()
    if cond.startswith('sed '):
        cond = cond[4:]
    if cond.startswith('nisi '):
        return not _holds(cond[5:])
    return any(any(alt.strip().startswith(t) for t in _TRUE)
               and 'tempore' not in alt and ' et ' not in alt
               for alt in cond.split(' aut '))


def _raw(root, name):
    """The file's sections that hold under the 1960 rubrics, and the file
    it takes the rest from."""
    path = os.path.join(root, name + '.txt')
    if not os.path.exists(path):
        # The common Masses are kept with the Office's commons.
        path = os.path.join(root, '..', '..', 'horas', 'Latin', name + '.txt')
    if not os.path.exists(path):
        raise ValueError(f'no file {name}')
    sections, current, whole = {}, None, None
    for line in open(path, encoding='utf-8'):
        line = line.rstrip('\n')
        m = re.match(r'^\[([A-Za-z0-9 ]+)\]\s*(?:\((.*)\))?\s*$', line)
        if m:
            current = None
            if m[2] is None or _holds(m[2]):
                current = m[1]
                sections[current] = []
            continue
        if current is None:
            if whole is None and line.startswith('@'):
                whole = line[1:].split(':')[0]
            continue
        if line.strip():
            sections[current].append(line)
    return whole, sections


def _section(root, name, key, seen=()):
    """One section, following "@" to wherever it is written."""
    if (name, key) in seen:
        raise ValueError(f'loop through {name}:{key}')
    seen = seen + ((name, key),)
    whole, sections = _raw(root, name)
    if key not in sections:
        return _section(root, whole, key, seen) if whole else []
    body = sections[key]
    if body and body[0].startswith('@'):
        target, _, sect = body[0][1:].partition(':')
        return _section(root, target or name, sect.split(':')[0] or key,
                        seen)
    return body


_REF = re.compile(r'^(?P<book>(?:[1-4] )?[A-Z][^\W\d_]+)\.?\s+(?P<rest>.+?)\.?$')


def _lesson(lines):
    """The first reference in a reading's lines."""
    for line in lines:
        if line.startswith('!'):
            m = _REF.match(line[1:].strip())
            if not m or m['book'] not in BOOKS:
                raise ValueError(f'cannot read {line!r}')
            book = BOOKS[m['book']]
            parts = []
            for part in m['rest'].split(';'):
                part = part.strip().replace(': ', ':')
                # "Judith 13, 22-25": chapter, verse, the old way; elsewhere
                # a comma only parts the verses.
                if re.match(r'\d+,\s*\d', part):
                    part = part.replace(',', ':', 1)
                parts.append(re.sub(r'\s*,\s*', ', ', part))
            rest = ', '.join(parts).replace('-', '\u2013')
            rest = re.sub(r'\s*\u2013\s*', '\u2013', rest).replace(': ', ':').rstrip('.')
            # '13:8\u201311, 13:15\u201317' repeats its chapter.
            while True:
                again = re.sub(r'\b(\d+):(\d+(?:\u2013\d+)?), \1:', r'\1:\2, ', rest)
                if again == rest:
                    break
                rest = again
            c = re.match(r'(\d+)(?::(\d+))?', rest)
            out = {'book': book, 'chapter': int(c[1]),
                   'verse': int(c[2] or 1), 'ref': rest}
            # The Vulgate's Daniel 13-14 and Esther 11-16 are the additions
            # a Protestant Bible leaves out.
            if (book in DEUTEROCANON or (book == 'Daniel' and out['chapter'] >= 13)
                    or (book == 'Esther' and out['chapter'] >= 11)):
                out['deuterocanon'] = True
            return out
    return None


def _mass(root, name):
    gospel = _lesson(_section(root, name, 'Evangelium'))
    if gospel is None:
        return None
    return {'epistle': _lesson(_section(root, name, 'Lectio')),
            'gospel': gospel}


def build(root):
    tempora = {}
    for f in sorted(os.listdir(os.path.join(root, 'Tempora'))):
        key = f[:-4]
        # Variants for other rubrics (1570, Tridentine, the old octaves)
        # carry a suffix; the 1960 day is the bare key.
        if not re.fullmatch(r'(Adv\d|Nat\d|Epi\d|Quadp\d|Quad\d|Pasc\d|'
                            r'Pent\d\d|PentEpi\d)-\d|Nat\d\d|093-\d|Quad5-5Feria', key):
            continue
        mass = _mass(root, 'Tempora/' + key)
        if mass is None:
            continue
        sunday = re.sub(r'-\d$', '-0', key)
        if key != sunday and sunday in tempora and \
                mass['gospel'] == tempora[sunday]['gospel']:
            continue        # a weekday repeating its Sunday
        tempora[key] = mass
    sancti = {}
    for day, f in FEASTS.items():
        mass = _mass(root, 'Sancti/' + f)
        if mass is None:
            raise ValueError(f'no Mass for {day}')
        sancti[day] = mass
    return {'source': 'Divinum Officium (MIT): the Roman Missal, rubrics '
                      'of 1960', 'tempora': tempora, 'sancti': sancti}


def main():
    data = build(sys.argv[1])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
        f.write('\n')
    print(f'{OUT}: {len(data["tempora"])} days of the season, '
          f'{len(data["sancti"])} feasts')


if __name__ == '__main__':
    main()
