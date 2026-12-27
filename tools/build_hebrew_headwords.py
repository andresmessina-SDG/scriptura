#!/usr/bin/env python3
"""Build data/lexicon/hebrew_headwords.tsv: the Hebrew word, its spelling in
our letters and its sound for each of Strong's Hebrew numbers.

The SWORD module of Strong's Hebrew dictionary has no Hebrew letters in it.
Source: HebrewStrong.xml of the Open Scriptures Hebrew Lexicon (CC BY 4.0),
https://github.com/openscriptures/HebrewLexicon. Pass the file's path.
"""

import os
import sys
import unicodedata
import xml.etree.ElementTree as ET

NS = '{http://openscriptures.github.com/morphhb/namespace}'
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   'data', 'lexicon', 'hebrew_headwords.tsv')


def main(path: str) -> None:
    rows = []
    for entry in ET.parse(path).iter(f'{NS}entry'):
        word = entry.find(f'{NS}w')
        if word is None or not (word.text or '').strip():
            continue
        fields = (word.text, word.get('xlit') or '', word.get('pron') or '')
        rows.append('\t'.join([entry.get('id', '').lstrip('H')] + [
            unicodedata.normalize('NFC', ' '.join(f.split())) for f in fields]))
    if len(rows) < 8600:
        raise SystemExit(f'only {len(rows)} entries read')
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('\n'.join(rows) + '\n')
    print(len(rows), 'headwords')


if __name__ == '__main__':
    main(sys.argv[1])
