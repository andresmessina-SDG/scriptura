"""Build data/hymnal/hymnal-es.json from spanish.txt.

    python3 tools/hymnal/build_spanish.py --write

spanish.txt was read from page scans, each page twice (by tesseract and by
the archive's own reader), the two compared and every difference looked up on
the page. Its spelling has the accents of today ("corazón" for "corazon",
"a" for "á"), and "¡Santo" and "Santo!" have both their marks; no word is
changed.
Names are as the book prints them ("Martín Lutero"), but nuevo 96, which it
gives to Bonar, is by Joseph Scriven. Hymns the 1914 book also has are left
out of the 1878 one, with a few choruses and the Scripture set as chants. Its
form:

    == cabrera 13                  the book, and the hymn's number in it
    author: José Zorrilla          and, where there is one, any other field
    (a blank line, then the stanzas, a blank line between them; two spaces
    before a line for each step it is set in; "Coro." heads the refrain)
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'data', 'hymnal', 'hymnal-es.json')

SOURCES = {
    'cabrera': 'Himnario para uso de la Iglesia Cristiana Española (1878)',
    'nuevo': 'El Nuevo Himnario Evangélico (1914)',
}

#: Each book's sections, by the last hymn of each, as the app's topics.
TOPICS = {
    'cabrera': (
        (3, 'TRUST'), (28, 'PRAISE'), (72, 'REDEEMER'), (78, 'PENTECOST'), (84, 'TRINITY'),
        (92, 'WORD OF GOD'), (114, 'INVITATION'), (138, 'CONFESSION/ABSOLUTION'),
        (162, 'CROSS AND COMFORT'), (169, 'PRAYER'), (242, 'LIFE'), (247, 'MORNING'),
        (253, 'EVENING'), (255, 'PRAYER'), (259, "THE LORD'S DAY"), (261, 'NEW YEAR'),
        (263, 'PRAYER'), (267, 'THANKSGIVING'), (269, 'NATIONAL PRAYER'), (271, 'THE CHURCH'),
        (272, 'THE MINISTRY'), (275, 'MISSIONS'), (277, 'MARRIAGE'), (279, 'BAPTISMAL LIFE'),
        (286, "LORD'S SUPPER"), (293, 'FUNERAL'), (294, 'REFORMATION'), (295, 'PRAISE'),
        (298, 'CATECHISM'), (299, 'CLOSING SONGS'), (300, 'PRAISE'),
    ),
    'nuevo': (
        (7, 'PRAISE'), (20, 'OPENING SONGS'), (26, 'CLOSING SONGS'), (32, 'EVENING'),
        (39, 'WORD OF GOD'), (53, 'PRAISE'), (59, 'TRUST'), (78, 'REDEEMER'), (93, 'CHRISTMAS'),
        (96, 'REDEEMER'), (101, 'GOOD FRIDAY'), (105, 'EASTER'), (108, 'ASCENSION'),
        (110, 'END TIMES'), (120, 'PENTECOST'), (123, 'JUSTIFICATION'), (144, 'INVITATION'),
        (149, 'JUSTIFICATION'), (167, 'CONFESSION/ABSOLUTION'), (173, 'JUSTIFICATION'),
        (178, 'THANKSGIVING'), (200, 'TRUST'), (219, 'PRAYER'), (234, 'CONSECRATION'),
        (259, 'CHRISTIAN WARFARE'), (265, 'NEW OBEDIENCE'), (269, 'THE CHURCH'),
        (273, 'THE MINISTRY'), (280, "LORD'S SUPPER"), (282, 'MARRIAGE'),
        (286, 'COMMUNION OF SAINTS'), (294, 'MISSIONS'), (298, 'FUNERAL'), (323, 'HEAVEN'),
        (326, 'NEW YEAR'), (327, 'THE CHURCH'), (342, 'CHILDREN'), (349, 'PRAISE'),
    ),
}


def _title(line: str) -> str:
    """A first line as a title: the stop at its end goes, and a mark that
    opens there and does not close."""
    line = line.strip().rstrip(',;:.— ')
    for a, b in ('¡!', '¿?', '«»', '()'):
        if line.count(a) != line.count(b):
            line = line.replace(a, '').replace(b, '')
    return line[:1].upper() + line[1:]


def read() -> list[dict]:
    with open(os.path.join(HERE, 'spanish.txt'), encoding='utf-8') as f:
        parts = re.split(r'(?m)^== (\w+) (\d+)\n', f.read())
    hymns = []
    for book, number, body in zip(parts[1::3], parts[2::3], parts[3::3]):
        head, words = body.split('\n\n', 1) if not body.startswith('\n') else ('', body[1:])
        said = dict(line.split(': ', 1) for line in head.split('\n') if line)
        paras = words.rstrip('\n').split('\n\n')
        stanzas, refrain = [], []
        for p in paras:
            lines = p.split('\n')
            if lines[0] == 'Coro.':
                refrain = lines[1:]
            else:
                stanzas.append(lines)
        topic = next(t for last, t in TOPICS[book] if int(number) <= last)
        h = {'id': f'{book}:{number}', 'lang': 'es', 'book': book,
             'title': said.pop('title', '') or _title(stanzas[0][0]), 'first': stanzas[0][0].strip(),
             'author': said.pop('author', ''), 'year': said.pop('year', ''), 'stanzas': stanzas,
             'label': f'N.º {number}', 'topic': topic, 'refrain': refrain,
             'source': SOURCES[book], **said}
        hymns.append({k: v for k, v in h.items() if v or k in ('author', 'year')})
    return hymns


def main() -> None:
    hymns = read()
    print(len(hymns), 'hymns', dict(Counter(h['book'] for h in hymns)))
    assert len({h['id'] for h in hymns}) == len(hymns)
    if '--write' in sys.argv:
        with open(OUT, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'hymns': hymns}, f, ensure_ascii=False, separators=(',', ':'))


if __name__ == '__main__':
    main()
