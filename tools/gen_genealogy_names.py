#!/usr/bin/env python3
"""Build data/genealogy/names.json: which verses name which person.

One name covers many people, so the double-click panel needs to know who is
meant in THIS verse. Tyndale House has worked that out for the whole Bible in
TIPNR, "Translators Individualised Proper Names with all References"
(STEPBible.org, CC BY 4.0). This reads their file and keeps only what the
panel asks: for each person in genealogy.toml, the verses that name him.
Family details do not come from here; genealogy.toml has them, each with its
own verse.

A verse goes in only when it settles the question: where two people of one
name stand in the same verse, it is left out and the panel stays silent.

    ./tools/gen_genealogy_names.py PATH/TO/TIPNR.txt

Get the file from https://github.com/STEPBible/STEPBible-Data.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

import genealogy_bridge as gb  # noqa: E402

_OUT = os.path.join(_ROOT, 'data', 'genealogy', 'names.json')

_BOOKS = dict(zip(
    'Gen Exo Lev Num Deu Jos Jdg Rut 1Sa 2Sa 1Ki 2Ki 1Ch 2Ch Ezr Neh Est Job '
    'Psa Pro Ecc Sng Isa Jer Lam Ezk Dan Hos Jol Amo Oba Jon Mic Nam Hab Zep '
    'Hag Zec Mal Mat Mrk Luk Jhn Act Rom 1Co 2Co Gal Eph Php Col 1Th 2Th 1Ti '
    '2Ti Tit Phm Heb Jas 1Pe 2Pe 1Jn 2Jn 3Jn Jud Rev'.split(),
    'Genesis|Exodus|Leviticus|Numbers|Deuteronomy|Joshua|Judges|Ruth|1 Samuel|'
    '2 Samuel|1 Kings|2 Kings|1 Chronicles|2 Chronicles|Ezra|Nehemiah|Esther|'
    'Job|Psalms|Proverbs|Ecclesiastes|Song of Solomon|Isaiah|Jeremiah|'
    'Lamentations|Ezekiel|Daniel|Hosea|Joel|Amos|Obadiah|Jonah|Micah|Nahum|'
    'Habakkuk|Zephaniah|Haggai|Zechariah|Malachi|Matthew|Mark|Luke|John|Acts|'
    'Romans|1 Corinthians|2 Corinthians|Galatians|Ephesians|Philippians|'
    'Colossians|1 Thessalonians|2 Thessalonians|1 Timothy|2 Timothy|Titus|'
    'Philemon|Hebrews|James|1 Peter|2 Peter|1 John|2 John|3 John|Jude|'
    'Revelation'.split('|')))
_REF = re.compile(r'\b([1-3]?[A-Z][a-z]{1,2})\.(\d+)\.(\d+)')

Verse = tuple[str, int, int]

#: Jacob and his sons are also a nation and its tribes, and TIPNR lists both
#: under the man. Outside Genesis they answer only in the chapters that speak
#: of the men.
_THE_MEN = {
    'Exodus': (1, 2, 3, 4, 6, 13), 'Numbers': (26,), 'Joshua': (24,),
    'Ruth': (4,), '1 Samuel': (12,), '1 Chronicles': (1, 2, 3, 4, 5, 6, 7, 8),
    'Psalms': (105,), 'Hosea': (12,), 'Malachi': (1,),
    'Matthew': (1, 8, 22), 'Mark': (12,), 'Luke': (3, 13, 20), 'John': (4,),
    'Acts': (3, 7), 'Romans': (9,), 'Hebrews': (7, 11),
}


def _records(text: str, kind: str) -> list[list[tuple[str, set[Verse]]]]:
    """`[(form, verses), …]` for each person, place or other name."""
    out = []
    for block in re.split(r'(?m)^(?=\$=+ ?[A-Z])', text):
        if not re.match(r'\$=+ ?' + kind, block):
            continue
        forms: list[tuple[str, set[Verse]]] = []
        for line in block.split('\n')[1:]:
            cols = line.split('\t')
            if not line.startswith('–') or 'Total' in cols[0] or len(cols) < 5:
                continue
            verses = {(_BOOKS[b], int(c), int(v))
                      for b, c, v in _REF.findall(' '.join(cols[4:]))
                      if b in _BOOKS}
            for form in re.split(r'[,;/=]|\bKJV\b|\bNIV\b|\bESV\b', cols[3]):
                form = form.strip(' ():')
                if form[:1].isupper():
                    forms.append((gb._fold(form), verses))
        if forms:
            out.append(forms)
    return out


def _pack(verses: set[Verse]) -> str:
    books: dict[str, list[str]] = {}
    run: list[int] = []
    last: tuple[str, int] | None = None

    def flush() -> None:
        if run and last:
            books.setdefault(last[0], []).append(
                '%d:%d' % (last[1], run[0])
                + ('-%d' % run[-1] if len(run) > 1 else ''))
        run.clear()

    order = {b: i for i, b in enumerate(_BOOKS.values())}
    for b, c, v in sorted(verses, key=lambda r: (order[r[0]], r[1], r[2])):
        if (b, c) != last or (run and v != run[-1] + 1):
            flush()
        last = (b, c)
        run.append(v)
    flush()
    return '; '.join('%s %s' % (b, ' '.join(r)) for b, r in books.items())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('tipnr')
    with open(ap.parse_args().tipnr, encoding='utf-8') as f:
        text = f.read()
    persons = _records(text, r'PERSON\(s\)')
    elsewhere = {f for kind in ('PLACE', 'OTHER')
                 for rec in _records(text, kind) for f, _v in rec}

    # form → verse → how many different people it names there
    named: dict[tuple[str, Verse], set[int]] = {}
    for i, rec in enumerate(persons):
        for form, verses in rec:
            for v in verses:
                named.setdefault((form, v), set()).add(i)

    out: dict[str, object] = {
        '_credit': 'Drawn from TIPNR, STEPBible.org, Tyndale House Cambridge, '
                   'CC BY 4.0. Built by tools/gen_genealogy_names.py.'}
    missing = []
    tribes = {'jacob'} | {e['child'] for e in gb.children_of('jacob')}
    for pid, p in gb.document()['people'].items():
        ours = {(e['ref']['book'], e['ref']['chapter'], e['ref']['verse'])
                for e in gb.document()['edges']
                if pid in (e['parent'], e['child'], e['mother'])}
        ours |= {(m['ref']['book'], m['ref']['chapter'], m['ref']['verse'])
                 for m in gb.document()['marriages'] if pid in (m['a'], m['b'])}
        forms = {gb._fold(f) for f in
                 [p['name'], *p['also'], *p['written'].values()]}
        best, best_n = -1, 0
        for i, rec in enumerate(persons):
            if not any(f in forms for f, _v in rec):
                continue
            n = len(ours & set().union(*(v for f, v in rec if f in forms)))
            if n > best_n:
                best, best_n = i, n
        if best < 0:
            missing.append(pid)
            continue
        lists: dict[str, set[Verse]] = {'': set()}
        name = gb._fold(p['name'])
        for form, verses in persons[best]:
            keep = {v for v in verses
                    if all(named.get((f, v), {best}) == {best}
                           for f in forms)}
            if pid in tribes:
                keep = {v for v in keep if v[0] == 'Genesis'
                        or v[1] in _THE_MEN.get(v[0], ())}
            if form not in forms:
                continue
            # "Israel" and "Edom" too are a man, a people and a land.
            if form != name and form in elsewhere:
                lists.setdefault(form, set()).update(
                    v for v in keep if v[0] == 'Genesis')
            else:
                lists[''] |= keep
        packed = {k: _pack(v) for k, v in lists.items() if v}
        if packed:
            out[pid] = packed[''] if set(packed) == {''} else packed
    with open(_OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=0)
        f.write('\n')
    print('%d people, %d KB; not found: %s'
          % (len(out) - 1, os.path.getsize(_OUT) // 1024,
             ', '.join(missing) or 'none'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
