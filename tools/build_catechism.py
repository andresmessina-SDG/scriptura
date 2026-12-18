#!/usr/bin/env python3
"""Build data/catechism/baptist-1695.json from the 1695 Baptist Catechism.

Source: "A Brief Instruction in the Principles of Christian Religion", the
fifth edition, London 1695 (Wing B4602), keyboarded by the Text Creation
Partnership as EEBO-TCP A29458 and dedicated to the public domain (CC0):
https://github.com/textcreationpartnership/A29458

    python3 tools/build_catechism.py A29458.xml

The words are the 1695 words. What changes is the type, as modern editions
set it: the long s is a plain s, common nouns lose the capitals the printer
gave them, and the printer's slips in SLIPS are put right. Proper and divine
names keep theirs (KEEP). The proofs printed beside each answer become
references the Today card can open.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data', 'catechism', 'baptist-1695.json')

# The printer's slips, put right. Each is checked against the sense and
# against the 1677/1689 Confession wording the answer follows.
SLIPS = {
    'Deerees': 'Decrees',
    # Q. 14 runs its question into its answer, the question mark set as an
    # apostrophe: "What are God's Works of Providence's A. God's Works…"
    "Providence's A.": 'Providence? A.',
}

# Words that keep their capital in a modern setting: God's names and titles,
# the persons of Scripture, the Testaments and the ordinances.
KEEP = {
    'God', "God's", 'Christ', "Christ's", 'Jesus', 'Lord', "Lord's", 'LORD',
    'Father', 'Son', 'Spirit', 'Ghost', 'Mediator', 'Redeemer',
    'Scriptures', 'Scripture', 'Word', 'Old', 'New', 'Testament', 'Adam',
    "Adam's", 'Mary', 'Egypt', 'Sabbath', 'Ten', 'I', 'Amen', 'Godhead',
    'Baptism',
}
# Capitals that stand only after a given word: "the Holy Spirit" but "most
# holy", "the Ten Commandments" but "the first commandment".
KEEP_AFTER = {'Commandments': {'Ten'}, 'Prayer': {"Lord's"},
              'Supper': {"Lord's"}}
KEEP_BEFORE = {'Holy': {'Spirit', 'Ghost', 'Scriptures', 'Scripture'}}

# After the capitals are lowered: the names the rule cannot tell from common
# nouns, and the printer's slips found reading all 114 answers.
AFTER_CASE = {
    'WHO is': 'Who is',
    'mary': 'Mary',
    "satan's": "Satan's",
    'more Gods': 'more gods',
    'other Gods': 'other gods',
    'having any other God': 'having any other god',
    'by the Word of his power': 'by the word of his power',
    'thought, Word, or deed': 'thought, word, or deed',
    'frame of Spirit': 'frame of spirit',
    'children to a Father': 'children to a father',
    'Honour thy Father': 'Honour thy father',
    '[Before me]': '[before me]',
    'nor thy Son': 'nor thy son',
    'perish is the estate': 'perish in the estate',
    'What is baprism': 'What is Baptism',
    'inseriours': 'inferiours',
    'man and man,,': 'man and man,',
}

BOOKS = {
    'Gen': 'Genesis', 'Ex': 'Exodus', 'Exod': 'Exodus', 'Levit': 'Leviticus',
    'Deut': 'Deuteronomy', '1 Sam': '1 Samuel', '2 Sam': '2 Samuel',
    '1 King': '1 Kings', '1 Chron': '1 Chronicles', 'Nehem': 'Nehemiah',
    'Esth': 'Esther', 'Job': 'Job', 'Ps': 'Psalms', 'Psal': 'Psalms',
    'Pro': 'Proverbs', 'Prov': 'Proverbs', 'Eccles': 'Ecclesiastes',
    'Isa': 'Isaiah', 'Jer': 'Jeremiah', 'Lam': 'Lamentations',
    'Ezek': 'Ezekiel', 'Dan': 'Daniel', 'Joel': 'Joel', 'Amos': 'Amos',
    'Mich': 'Micah', 'Zech': 'Zechariah', 'Mal': 'Malachi',
    'Mat': 'Matthew', 'Mar': 'Mark', 'Mark': 'Mark', 'Luk': 'Luke',
    'Luke': 'Luke', 'Joh': 'John', 'John': 'John', 'Act': 'Acts',
    'Acts': 'Acts', 'Rom': 'Romans', '1 Cor': '1 Corinthians',
    '2 Cor': '2 Corinthians', 'Gal': 'Galatians', 'Eph': 'Ephesians',
    'Ephes': 'Ephesians', 'Phil': 'Philippians', 'Col': 'Colossians',
    '1 Thess': '1 Thessalonians', '2 Thes': '2 Thessalonians',
    '2 Thess': '2 Thessalonians', '1 Tim': '1 Timothy', '2 Tim': '2 Timothy',
    'Tit': 'Titus', 'Heb': 'Hebrews', 'Jam': 'James', 'James': 'James',
    '1 Pet': '1 Peter', '1 Joh': '1 John', '1 John': '1 John',
    '2 John': '2 John', 'Rev': 'Revelation',
}

_BOOK_RE = re.compile(
    r'(?<![A-Za-z0-9])(' + '|'.join(sorted((re.escape(k) for k in BOOKS),
                                       key=len, reverse=True))
    + r')\.?\s*(?=\d)')
# "19.1, 2, 3." — a chapter and its verses; the lookahead stops a list
# before the next chapter's number. "1. throughout." cites a chapter.
_CV_RE = re.compile(r'(\d+)\s*\.\s*'
                    r'(?:(\d+(?:\s*[,\-–]\s*\d+(?!\s*\.\s*\d))*)|throughout)')


def _plain(fragment: str) -> str:
    text = re.sub(r'<lb/>|<pb[^>]*/>', '', fragment)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('ſ', 's').replace('&amp;', '&')
    for wrong, right in SLIPS.items():
        text = text.replace(wrong, right)
    return re.sub(r'\s+', ' ', text).strip()


def _verses(spec: str) -> list[int]:
    out = []
    for part in re.split(r'\s*,\s*', spec):
        if re.search(r'[-–]', part):
            a, b = (int(x) for x in re.split(r'\s*[-–]\s*', part))
            out.extend(range(a, b + 1))
        elif part:
            out.append(int(part))
    return out


def _span(vs: list[int]) -> str:
    """[4, 7, 8, 9] → '4, 7–9'."""
    runs, start = [], None
    for i, v in enumerate(vs):
        if start is None:
            start = v
        if i + 1 == len(vs) or vs[i + 1] != v + 1:
            runs.append(str(start) if start == v else f'{start}–{v}')
            start = None
    return ', '.join(runs)


# The margin's own slips, each checked against the verse it cites: the
# Sabbath made for man is Mark 2, not Matthew 2; "all scripture is given by
# inspiration" is 2 Timothy; "the Spirit itself maketh intercession" is
# Romans 8, which Romans 6 does not reach.
PROOF_SLIPS = {
    'Mat. 2.27, 28. & 16.2.': 'Mark 2.27, 28. & 16.2.',
    '1 Tim. 3.15, 16, 17.': '2 Tim. 3.15, 16, 17.',
    'Rom. 6.26.': 'Rom. 8.26.',
}


def parse_proofs(note: str) -> list[dict]:
    """A margin note's references: [{'book', 'chapter', 'verses'}]."""
    for wrong, right in PROOF_SLIPS.items():
        note = note.replace(wrong, right)
    refs = []
    # "Mat. 12.1, to 13." is a span.
    note = re.sub(r',?\s*to\s+(?=\d)', '-', note)
    pieces = _BOOK_RE.split(note)
    # pieces: [lead, abbrev, rest, abbrev, rest, ...]
    for i in range(1, len(pieces) - 1, 2):
        book = BOOKS[pieces[i].strip()]
        for m in _CV_RE.finditer(pieces[i + 1]):
            # "Gen. 1. throughout." cites a whole chapter.
            vs = _verses(m.group(2)) if m.group(2) else []
            refs.append({'book': book, 'chapter': int(m.group(1)),
                         'verses': _span(vs), 'verse': vs[0] if vs else 1})
    return refs


def modern_case(text: str) -> str:
    """Lower the printer's capitals on common nouns; keep a sentence's first
    word, the first word of a quotation, and the names in KEEP."""
    toks = re.split(r'(\s+)', text)
    words = [t.strip('.,;:?!()[]') for t in toks]
    out, start, prev = [], True, ''
    for i, tok in enumerate(toks):
        word = words[i]
        nxt = next((w for w in words[i + 1:] if w.strip()), '')
        keep = (word in KEEP or prev in KEEP_AFTER.get(word, ())
                or nxt in KEEP_BEFORE.get(word, ()))
        if (word and word[0].isupper() and not start and not keep
                and not word.isupper() and not tok.startswith('[')):
            tok = tok.replace(word, word[0].lower() + word[1:], 1)
        if tok.startswith('[') and word:
            tok = tok.replace(word, word[0].upper() + word[1:], 1)
        if tok.strip():
            start = tok.rstrip().endswith(('.', '?', '!'))
            prev = word
        out.append(tok)
    text = ''.join(out)
    for wrong, right in AFTER_CASE.items():
        text = text.replace(wrong, right)
    return text


def _tidy(text: str) -> str:
    text = re.sub(r'\s+([,.;:?!])', r'\1', text)
    return text.strip()


def build(xml: str) -> dict:
    body = xml[xml.index('<text'):]
    paras = re.findall(r'<p(?:\s[^>]*)?>(.*?)</p>', body, re.S)
    items: list[dict] = []
    for raw in paras:
        notes = [_plain(n) for n in re.findall(r'<note[^>]*>(.*?)</note>',
                                               raw, re.S)]
        text = _plain(re.sub(r'<note.*?</note>', '', raw, flags=re.S))
        q = re.match(r'^(?:Question|Q\.?)\s*(\d+)\.\s*(.*)$', text)
        if q:
            ask, _sep, answer = q.group(2).partition('? A. ')
            items.append({'n': int(q.group(1)),
                          'q': ask + '?' if answer else ask,
                          'a': answer, 'proofs': []})
            if answer:
                for n in notes:
                    items[-1]['proofs'].extend(parse_proofs(n))
            continue
        if not items:
            continue
        cur = items[-1]
        if not cur['q']:
            cur['q'] = text
        elif not cur['a'] and re.match(r'^(?:Answer|A)\.', text):
            cur['a'] = re.sub(r'^(?:Answer|A)\.\s*', '', text)
            for n in notes:
                cur['proofs'].extend(parse_proofs(n))
        elif cur['a'] and text.startswith('FINIS'):
            break
    for it in items:
        # Q. 30 prints its last proof in the answer's line, not the margin.
        tail = re.search(r'\s+((?:[123] )?[A-Z][a-z]+\. \d+\.\d+\.)$', it['a'])
        if tail:
            it['proofs'].extend(parse_proofs(tail.group(1)))
            it['a'] = it['a'][:tail.start()]
        # A stop the printer left off, most often where a margin note's mark
        # stood at the end of the line.
        if it['a'] and not it['a'].rstrip().endswith(('.', '?', '!')):
            it['a'] = it['a'].rstrip() + '.'
        it['q'] = modern_case(_tidy(it['q']))
        it['a'] = modern_case(_tidy(it['a']))
        it['q'] = it['q'][0].upper() + it['q'][1:]
        it['a'] = it['a'][:1].upper() + it['a'][1:]
    return {
        'title': 'The Baptist Catechism',
        'edition': ('A Brief Instruction in the Principles of Christian '
                    'Religion, the fifth edition, London 1695 '
                    '(EEBO-TCP A29458, CC0)'),
        'questions': items,
    }


def main(argv):
    with open(argv[1], encoding='utf-8') as fh:
        data = build(fh.read())
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.write('\n')
    print(f'{len(data["questions"])} questions → {OUT}')


if __name__ == '__main__':
    main(sys.argv)
