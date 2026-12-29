"""Build data/hymnal/hymnal-ru.json from russian.txt.

    python3 tools/hymnal/build_russian.py --write

russian.txt is the 1911 edition of Гусли, all 508 hymns, from its text in the
old spelling on ru.wikisource (its later editions there are not used). The
spelling is today's ("вере" for "вѣрѣ"); no word is changed, and there is no
ё, as the book has none. Doubtful words were looked up in the Russian State
Library's scan. The sign the book has around what is sung twice is "|:" and
":|". The names are those Wikisource found; the book signs only its editor's
own hymns and translations. Its form:

    == gusli 220                   the hymn's number; two are 84
    author: Огастус Монтейг Топледи    and, where there is one, any other field
    over: Бог мой — скала моя.     the line the book sets over the hymn
    refs: Psalms 8:5 = 8:4         where it is from: as the Synodal Bible
                                   counts, and the King James if otherwise
    (a blank line, then the stanzas, a blank line between them; "Припев:"
    heads the refrain)
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'data', 'hymnal', 'hymnal-ru.json')

SOURCE = '«Гусли», 3-е изд. (1911)'

#: The book's sections, by the last hymn of each.
SECTIONS = (
    (33, 'Любовь Божия и Его величие'), (105, 'Призыв к вере и новой жизни'),
    (146, 'Моления и прошения'), (187, 'Хвала и благодарение'), (218, 'Первые шаги веры'),
    (281, 'Чувства веры'), (306, 'Мир Божий и христианская радость'), (328, 'Путь веры'),
    (371, 'Плоды и подвиги веры'), (412, 'Чаяния веры'),
    (493, 'На разные случаи христианской жизни'), (500, 'CHILDREN'), (507, 'Разные песнопения'),
)

#: What the section for all occasions holds, as the app's topics.
OCCASIONS = {
    'EASTER': (413, 414, 415, 417, 431, 432, 458, 488), 'ASCENSION': (423,),
    'CHRISTMAS': (463, 465, 467), 'NEW YEAR': (419, 444, 453, 490, 491),
    'MORNING': (460, 461, 466), 'EVENING': (468, 469, 470, 471, 473, 492),
    "LORD'S SUPPER": (439,), 'MARRIAGE': (475, 477), 'FUNERAL': (474, 476, 478, 481),
    'NATIONAL PRAYER': (479, 485, 486),
}


def _title(line: str) -> str:
    """A first line as a title: the stop at its end goes, and a mark that
    opens there and does not close."""
    line = line.strip().removeprefix('|: ').removesuffix(' :|').rstrip(',;:.— ')
    if line.count('«') != line.count('»'):
        line = line.replace('«', '').replace('»', '')
    return line[:1].upper() + line[1:]


def _ref(text: str) -> dict:
    """"Psalms 8:5 = 8:4": the label is the book's number, the rest the
    King James's, which the app goes by."""
    shown, _, kjv = text.partition(' = ')
    book, number = shown.rsplit(' ', 1)
    chapter, _, verse = (kjv or number).partition(':')
    return {'label': f"{book} {number.replace('-', '–')}", 'book': book, 'chapter': int(chapter),
            'verse': int(verse.partition('-')[0] or 0)}


def _credit(said: dict) -> str:
    """Who wrote the hymn and who translated it, for the hymn's foot."""
    if 'translator' not in said:
        return ''
    author = ', '.join(said[k] for k in ('author', 'year') if k in said)
    return '. '.join(x for x in (author, f"Перевод: {said['translator']}") if x)


def _topic(number: int) -> str:
    for topic, numbers in OCCASIONS.items():
        if number in numbers:
            return topic
    return next(name for last, name in SECTIONS if number <= last)


def read() -> list[dict]:
    with open(os.path.join(HERE, 'russian.txt'), encoding='utf-8') as f:
        parts = re.split(r'(?m)^== gusli (\d+b?)\n', f.read())
    hymns = []
    for number, body in zip(parts[1::2], parts[2::2]):
        head, words = body.split('\n\n', 1) if not body.startswith('\n') else ('', body[1:])
        said = dict(line.split(': ', 1) for line in head.split('\n') if line)
        stanzas, refrain = [], []
        for p in words.rstrip('\n').split('\n\n'):
            lines = p.split('\n')
            if lines[0] == 'Припев:':
                refrain = lines[1:]
            else:
                stanzas.append(lines)
        h = {'id': f'gusli:{number}', 'lang': 'ru', 'book': 'gusli', 'title': said.get('title') or _title(stanzas[0][0]),
             'first': stanzas[0][0], 'author': said.get('author', ''), 'year': said.get('year', ''),
             'translator': said.get('translator', ''), 'credit': _credit(said), 'stanzas': stanzas,
             'label': f"№ {number.replace('b', 'б')}", 'topic': _topic(int(number.rstrip('b'))),
             'subject': said.get('over', ''), 'refrain': refrain,
             'refs': [_ref(r) for r in said['refs'].split('; ')] if 'refs' in said else [],
             'source': SOURCE}
        hymns.append({k: v for k, v in h.items() if v or k in ('author', 'year')})
    return hymns


def main() -> None:
    hymns = read()
    print(len(hymns), 'hymns')
    assert len({h['id'] for h in hymns}) == len(hymns)
    if '--write' in sys.argv:
        with open(OUT, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'hymns': hymns}, f, ensure_ascii=False, separators=(',', ':'))


if __name__ == '__main__':
    main()
