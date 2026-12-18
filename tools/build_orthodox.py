#!/usr/bin/env python3
"""Build data/lectionary/orthodox.json from tools/orthocal_dump.py's files.

    python3 tools/build_orthodox.py DUMP_DIR

Each date holds its Epistles and Gospels, each a string (E or
G, then the book and reference), in Orthocal's order: the day's own reading
from the cycle of Pascha first, then a saint's or feast's. "new" is
the Greek practice on the civil calendar, "old" the Slavic practice with the
date read on the Julian calendar. A date with no Liturgy has none.
"""
import glob
import json
import os
import re
import sys

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                   'data', 'lectionary', 'orthodox.json')
CALENDARS = {'greek': 'new', 'slavic': 'old'}
HEAD = re.compile(r'^((?:[123] )?[A-Za-z]+) (\d+)[.:](\d+)')
ONE_CHAPTER = re.compile(r'^((?:[123] )?[A-Za-z]+) (\d+)(?!\d*[.:])')


def book_ref(display: str) -> str:
    """'Hebrews 11.9-10, 32-40' as 'Hebrews 11:9–10, 32–40'."""
    lesson(display)  # must parse
    return display.replace('.', ':').replace('-', '\u2013')


def lesson(display: str) -> dict:
    """{'book', 'chapter', 'verse', 'ref'}: 'Hebrews 11.9-10, 32-40' reads
    as chapter 11, verse 9, ref '11:9–10, 32–40'."""
    m = HEAD.match(display)
    if not m:  # Philemon, Jude and the shorter letters have no chapter
        one = ONE_CHAPTER.match(display)
        assert one and one.group(1) in ('Philemon', 'Jude', '2 John',
                                        '3 John'), display
        return {'book': one.group(1), 'chapter': 1,
                'verse': int(one.group(2)),
                'ref': display[len(one.group(1)) + 1:].replace('-', '\u2013')}
    ref = display[len(m.group(1)) + 1:].replace('.', ':').replace('-', '–')
    return {'book': m.group(1), 'chapter': int(m.group(2)),
            'verse': int(m.group(3)), 'ref': ref}


def main() -> None:
    out: dict = {'new': {}, 'old': {}}
    for path in sorted(glob.glob(os.path.join(sys.argv[1], '*.json'))):
        name = os.path.basename(path).split('-')[0]
        with open(path, encoding='utf-8') as fh:
            for date, readings in json.load(fh).items():
                if readings:
                    out[CALENDARS[name]][date] = [
                        kind[0] + book_ref(display)
                        for kind, display in readings]
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(',', ':'))
    print({k: len(v) for k, v in out.items()}, os.path.getsize(OUT), 'bytes')


if __name__ == '__main__':
    main()
