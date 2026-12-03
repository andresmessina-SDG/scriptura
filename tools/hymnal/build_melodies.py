"""Build data/hymnal/melodies.json: each Open Hymnal tune's melody, with the
first stanza's words (and the refrain's) under its notes.

    python3 tools/hymnal/build_hymnal.py --write      # the words, first
    python3 tools/hymnal/build_melodies.py --write    # then the melodies

The melody is the top voice of the score, its highest note where that voice
has two. The words under it are the words of hymnal.json, divided where the
score divides them: each syllable of the score is matched, letter by letter,
to the hymn's text, and the syllable kept is that piece of the text, so the
staff and the stanzas can never differ.

One record per hymn, by its id:

  key     sharps (flats if negative)
  time    "3/4", or "" for none
  notes   tokens with spaces between. A note is its pitch as ABC writes it
          (^ _ = are drawn accidentals; C is middle C, c the octave above),
          a colon, its length in 64ths of a whole note, and marks: ( ) a slur
          begins, ends; ~ tied to the next note; + beamed to the next; @ a
          fermata; t one of a triplet. z:16 is a rest. | || |] |: :| [1 [2
          are bars; M3/4 is a new time; #4–8 begins music that only those
          stanzas have, with the words of the first of them; ; stands where a line of the words
          begins.
  words   one for each note: its syllable ("-" at its end: the word goes on),
          "_" if the syllable before is held, "" if it has none

Only a melody that is free is taken. The tunes are public domain, and a
copyrighted setting is harmony, which is not used; `_BOUND` lists the three
hymns whose tune is itself under copyright. They have no record.
"""
from __future__ import annotations

import json
import os
import re
import sys
from fractions import Fraction

import build_hymnal as bh

OUT = os.path.join(bh.ROOT, 'data', 'hymnal', 'melodies.json')

#: Tunes under copyright (the score's own notices, edition 2026.11).
_BOUND = ('My Song Shall Be Of Jesus', 'Christ My King On High',
          'I Trust in the Blood of Calvary')

_SHARPS = {'C': 0, 'G': 1, 'D': 2, 'A': 3, 'E': 4, 'B': 5, 'F#': 6, 'F': -1, 'Bb': -2,
           'Eb': -3, 'Ab': -4, 'Db': -5, 'Gb': -6, 'FC': -1}

REPORT: dict[str, list[str]] = {}


def note(kind: str, what: str) -> None:
    REPORT.setdefault(kind, []).append(what)


_NOTE = re.compile(r"([\^_=]*)([A-Ga-g])([,']*)(\d*(?:/+\d*)?)")


def _length(text: str) -> Fraction:
    m = re.match(r'(\d*)(/*)(\d*)$', text)
    n = Fraction(int(m.group(1) or 1))
    if m.group(2):
        n /= int(m.group(3)) if m.group(3) else 2 ** len(m.group(2))
    return n


_STEPS = 'CDEFGAB'


def step(letter: str, octave: str) -> int:
    """Diatonic steps from middle C."""
    s = _STEPS.index(letter.upper()) + (7 if letter.islower() else 0)
    return s + 7 * octave.count("'") - 7 * octave.count(',')


def parse(music: str, unit: Fraction, where: str) -> list[dict]:
    """One line of a voice → events: {'k': 'note'|'rest'|'bar', …}."""
    music = re.sub(r'%.*$', '', music)
    music = re.sub(r'\[\s*"([12])[-\d.,]*"', r'[\1', music)
    music = re.sub(r'"[^"]*"|\[[A-LN-Z]:[^\]]*\]', '', music)
    fermatas = '!fermata!'
    music = music.replace(fermatas, '\x01')
    music = re.sub(r'![^!]*!|\{[^}]*\}', '', music)
    out: list[dict] = []
    i = 0
    slurs: list[bool] = []          # open slurs: whether each is dotted
    starts = 0
    dotted = False
    fermata = False
    trip, trip_n = 0, Fraction(1)
    overlay = False
    while i < len(music):
        c = music[i]
        m = re.match(r'\[M:(\d+/\d+)\]', music[i:])
        if m:
            out.append({'k': 'time', 'time': m.group(1)})
            i += len(m.group(0))
            continue
        if c in '|:[' or c == ']':
            m = re.match(r':\||\|:|\|\]|\|\||\||\[\||\[([12])|:', music[i:])
            if c == '[' and re.match(r"\[[\^_=]*[A-Ga-g]", music[i:]) \
                    and ']' in music[i:]:
                end = music.index(']', i)
                inside = _NOTE.findall(music[i + 1:end])
                tail = re.match(r'\d*(?:/+\d*)?', music[end + 1:]).group(0)
                top = max(inside, key=lambda x: step(x[1], x[2]))
                i = end + 1 + len(tail)
                if overlay:
                    continue
                length = _length(top[3]) * _length(tail) * unit
                out.append({'k': 'note', 'acc': top[0], 'p': top[1] + top[2],
                            'd': length, 'open': starts, 'close': 0, 'tie': False,
                            'fermata': fermata, 'at': i, 'dotted': False})
                starts, fermata, dotted = 0, False, False
                continue
            if m is None:
                raise ValueError(f'{where}: {music[i:i + 12]!r}')
            overlay = False
            bar = m.group(0)
            out.append({'k': 'bar', 'b': bar})
            i += len(bar)
            continue
        if c in ' \t~`\\':
            if c == ' ' and out and out[-1]['k'] == 'note':
                out[-1]['space'] = True
            i += 1
            continue
        if c == '\x01':
            # before its note in ABC, but the book writes it after as well
            # ("G3/2!fermata! c/"): it belongs to the note it touches
            if out and out[-1]['k'] == 'note' and not out[-1].get('space') \
                    and (i + 1 >= len(music) or music[i + 1] in ' |)'):
                out[-1]['fermata'] = True
            else:
                fermata = True
            i += 1
            continue
        if c == '(':
            m = re.match(r'\((\d)(?::(\d*))?(?::(\d*))?', music[i:])
            if m:
                assert m.group(1) == '3', where
                trip, trip_n = int(m.group(3) or 3), Fraction(2, 3)
                i += len(m.group(0))
            else:
                if not overlay:
                    starts += 1
                    slurs.append(dotted)
                dotted = False
                i += 1
            continue
        if c == ')':
            if not overlay and slurs:
                was = slurs.pop()
                last = next(e for e in reversed(out) if e['k'] == 'note')
                last['close'] += 1
                last['dotted'] = last.get('dotted') or was
            i += 1
            continue
        if c == '-':
            last = next((e for e in reversed(out) if e['k'] == 'note'), None)
            if last is not None and not overlay:
                last['tie'], last['tiedot'] = True, dotted
            dotted = False
            i += 1
            continue
        if c == '.':
            dotted = True
            i += 1
            continue
        if c in ",'y>":              # a slur's side, a spacer
            i += 1
            continue
        if c == '&':
            overlay = True
            i += 1
            continue
        m = re.match(r'([zxZ])(\d*(?:/+\d*)?)', music[i:])
        if m:
            i += len(m.group(0))
            if m.group(1) == 'z' and not overlay:
                out.append({'k': 'rest', 'd': _length(m.group(2)) * unit, 'fermata': fermata})
                fermata = False
            continue
        m = _NOTE.match(music, i)
        if m:
            i = m.end()
            if overlay:
                continue
            d = _length(m.group(4)) * unit
            e = {'k': 'note', 'acc': m.group(1), 'p': m.group(2) + m.group(3), 'd': d,
                 'open': starts, 'close': 0, 'tie': False, 'fermata': fermata,
                 'dotted': False}
            if trip:
                e['t'] = True
                trip -= 1
            starts, fermata, dotted = 0, False, False
            out.append(e)
            continue
        raise ValueError(f'{where}: {music[i:i + 12]!r} in {music!r}')
    if out:
        out[-1]['space'] = True
    return out


def syllables(w: str) -> list[str]:
    """A `w:` line → what goes under each note: a syllable, '_' (held), '*'
    (none), or '|' (on to the next bar)."""
    w = re.sub(r'%.*$', '', w)
    w = bh._DELTA.sub('', w).replace('\\-', '\x00')
    w = re.sub(r'^\s*\d+(?:-\d+|\(alt\))?[.,]\s*~?', '', w)
    out = []
    for tok in re.findall(r'[_*|]|[^\s\-_*|]+|-', w):
        if tok == '-':
            continue
        out.append(tok.replace('\x00', '-').replace('~', ' '))
    return out


def align(events: list[dict], words: list[str], where: str) -> None:
    """Give each note its syllable (`w`)."""
    k = 0
    left = sum(1 for e in events if e['k'] == 'note')
    for e in events:
        if e['k'] == 'bar':
            if k < len(words) and words[k] == '|':
                k += 1
            continue
        if e['k'] != 'note':
            continue
        left -= 1
        if k < len(words) and words[k] != '|':
            e['w'] = words[k]
            k += 1
        else:
            e['w'] = '*'
    rest = [x for x in words[k:] if x not in '*_|']
    if rest:
        note('syllables over', f'{where}: {" ".join(rest)}')


def _letters(text: str) -> str:
    return ''.join(c for c in text.lower() if c.isalnum())


def lay_words(events: list[dict], hymn: dict, where: str) -> bool:
    """Swap each note's syllable for the piece of the hymn's own text it is,
    and mark the notes a line begins at. False if they differ."""
    lines = [x.strip() for x in hymn['stanzas'][0]]
    refrain = [x.strip() for x in hymn.get('refrain', [])]
    lines = refrain + lines if hymn.get('refrain_first') else lines + refrain

    def spell(text: list[str]) -> tuple[list[tuple[int, int]], str]:
        # every letter of the text: (line, index in it)
        at = [(n, i) for n, line in enumerate(text) for i, c in enumerate(line) if c.isalnum()]
        return at, ''.join(text[n][i].lower() for n, i in at)
    at, flat = spell(lines)
    notes = [e for e in events if e['k'] == 'note']
    pos = far = 0
    sung = []
    for x, e in enumerate(notes):
        if e['w'] in '*_':
            continue
        want = _letters(e['w'])
        if not want:
            e['w'] = '*'
            continue
        if not flat.startswith(want, pos):
            # sung again from the top of a line already sung (a repeat)
            again = [j for j, (n, i) in enumerate(at)
                     if i == 0 or not any(m == n and x < i for m, x in at[:j])]
            ahead = ''.join(_letters(y['w']) for y in notes[x:x + 4])
            j = next((j for j in again if flat.startswith(ahead, j)), None) \
                if pos >= len(flat) else None
            if j is None and pos >= len(flat) and e.get('nums'):
                # Music of another stanza's own: a second tune, or a second
                # half the first stanza does not have.
                nums = e['nums']
                other = [x.strip() for x in hymn['stanzas'][nums[0] - 1]]
                where_in = next((k for k in range(len(other)) if
                                 _letters(''.join(other[k:])).startswith(ahead)), None)
                if where_in is not None:
                    lines = other[where_in:] + refrain
                    at, flat = spell(lines)
                    e['part'] = f'{nums[0]}–{nums[-1]}' if \
                        nums == list(range(nums[0], nums[-1] + 1)) and len(nums) > 2 \
                        else ', '.join(map(str, nums))
                    note('music of other stanzas', f'{where}: {e["part"]}')
                    j = far = 0
            if j is None:
                note('words differ', f'{where}: {want!r} where the text has '
                                     f'{flat[pos:pos + 14]!r}')
                return False
            pos = j
        sung.append((e, pos, pos + len(want), lines, at))
        pos += len(want)
        far = max(far, pos)
    if far < len(flat):
        note('words not sung', f'{where}: {flat[far:][:40]!r}')
        return False
    for e, a, b, lines, at in sung:
        n, i = at[a]
        m, j = at[b - 1]
        line = lines[n]
        # back over what opens the word, on over what closes it
        while i and not line[i - 1].isalnum() and not line[i - 1].isspace() \
                and (i < 2 or line[i - 2].isspace() or i == 1):
            i -= 1
        first = a == 0 or at[a - 1][0] != n
        if first:
            i = 0
            e['line'] = True
        end = lines[m]
        j += 1
        while j < len(end) and not end[j].isalnum() and not end[j].isspace():
            j += 1
        text = line[i:j] if n == m else line[i:] + ' ' + end[:j]
        goes_on = j < len(end) and end[j].isalnum() and text[-1] not in '-—'
        e['w'] = text + ('-' if goes_on else '')
    return True


def melody(body: str, title: str, hymn: dict) -> dict | None:
    def field(k: str) -> str:
        m = re.search(rf'^{k}:(.*)$', body, re.M)
        return re.sub(r'%.*', '', m.group(1)).strip() if m else ''
    unit = Fraction(field('L'))
    time = field('M')
    where = f'{hymn["id"]} {title}'
    voice = None
    events: list[dict] = []
    lines = body.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r'\s*\[V:\s*([^\]\s]+)\](.*)', lines[i])
        if not m:
            i += 1
            continue
        if voice is None:
            voice = m.group(1)
        if m.group(1) != voice:
            i += 1
            continue
        found = parse(m.group(2), unit, where)
        i += 1
        under = []
        while i < len(lines) and (lines[i].startswith('w:') or lines[i].startswith('%')
                                  or not lines[i].strip()):
            if lines[i].startswith('w:'):
                under.append(lines[i][2:].strip())
            i += 1
        mine = next((w for w in under if re.match(r'\s*1[.,]', w)), None) \
            or next((w for w in under if not re.match(r'\s*\d', w)), None) \
            or (under[0] if under else '')
        align(found, syllables(mine), where)
        nums = [int(m.group(1)) for m in (re.match(r'\s*(\d+)[.,]', w) for w in under) if m]
        head = next((e for e in found if e['k'] == 'note' and e['w'] not in '*_'), None)
        if nums and head is not None:
            head['nums'] = nums
        events += found
    if not lay_words(events, hymn, where):
        return None
    notes = [e for e in events if e['k'] == 'note']
    # A dotted slur or tie is for the stanzas with fewer syllables: it is
    # drawn only if this stanza's syllable holds over it.
    open_at: list[dict] = []
    for n, e in enumerate(notes):
        for _ in range(e['open']):
            open_at.append(e)
        e['open'] = 0
        for _ in range(e['close']):
            if not open_at:
                continue
            a = open_at.pop()
            held = all(x['w'] in '*_' for x in notes[notes.index(a) + 1:n + 1])
            if a is not e and (held or not e.get('dotted')):
                a['open'] = 1
                e['shut'] = 1
        if e['tie']:
            nxt = notes[n + 1] if n + 1 < len(notes) else None
            if nxt is None or nxt['p'] != e['p'] or (e.get('tiedot') and nxt['w'] not in '*_'):
                if nxt is not None and nxt['p'] != e['p']:
                    note('tie to another pitch', where)
                e['tie'] = False
    # A syllable held over several notes has a slur (or a beam, or ties).
    n = 0
    while n < len(notes):
        end = n
        while notes[n]['w'] not in '*_' and end + 1 < len(notes) \
                and notes[end + 1]['w'] in '*_':
            end += 1
        run = notes[n:end + 1]
        beamed = all(not a.get('space') and a['d'] < Fraction(1, 4) for a in run[:-1])
        if end > n and not beamed and not any(
                a['open'] or a['tie'] for a in run[:-1]) \
                and not any(e['k'] == 'rest' for e in
                            events[_index(events, run[0]):_index(events, run[-1])]):
            run[0]['open'], run[-1]['shut'] = 1, 1
        n = end + 1
    toks = []
    for n, e in enumerate(events):
        if e['k'] == 'bar':
            toks.append(e['b'])
            continue
        if e['k'] == 'time':
            toks.append('M' + e['time'])
            continue
        d = e['d'] * 64
        if d.denominator != 1:
            note('odd length', f'{where}: {e["d"]}')
            return None
        if e['k'] == 'rest':
            toks.append(f'z:{int(d)}' + ('@' if e['fermata'] else ''))
            continue
        marks = ('(' if e['open'] else '') + (')' if e.get('shut') else '') + \
            ('~' if e['tie'] else '') + ('@' if e['fermata'] else '') + \
            ('t' if e.get('t') else '')
        nxt = events[n + 1] if n + 1 < len(events) else None
        if not e.get('space') and e['d'] < Fraction(1, 4) and nxt is not None \
                and nxt['k'] == 'note' and nxt['d'] < Fraction(1, 4):
            marks += '+'
        if e.get('part'):
            toks.append('#' + e['part'].replace(', ', ','))
        if e.get('line'):
            toks.append(';')
        toks.append(f'{e["acc"]}{e["p"]}:{int(d)}{marks}')
    words = []
    held = False
    for e in events:
        if e['k'] == 'rest' or e.get('b') == ':|':
            held = False
        elif e['k'] == 'note':
            # a note with no syllable of its own holds the one before it
            words.append(e['w'] if e['w'] not in '*_' else '_' if held else '')
            held = held or bool(words[-1])
    if time == '6/8' and hymn['id'] == 'openhymnal:86':
        time = '6/4'        # its bars have six quarters; the score's slip
    return {'key': _SHARPS[field('K')], 'time': '' if time == 'none' else time,
            'notes': ' '.join(toks), 'words': words}


def _index(events: list[dict], e: dict) -> int:
    return next(n for n, x in enumerate(events) if x is e)


def main() -> None:
    with open(bh.OUT, encoding='utf-8') as f:
        hymns = [h for h in json.load(f)['hymns'] if h['book'] == 'openhymnal']
    text = open(os.path.join(bh.SRC, 'openhymnal.abc'), encoding='latin-1').read()
    bodies = [p for p in re.split(r'\n(?=X:)', text) if p.startswith('X:')]
    assert len(hymns) == len(bodies)
    out = {}
    for body, hymn in zip(bodies, hymns):
        title = re.search(r'^T:(.*)$', body, re.M).group(1).strip()
        if title in _BOUND:
            note('under copyright', title)
            continue
        got = melody(body, title, hymn)
        if got is not None:
            out[hymn['id']] = got
    print(len(out), 'melodies of', len(hymns))
    for kind, items in REPORT.items():
        print(f'\n{kind}: {len(items)}')
        for it in items:
            print('  ', it)
    if '--write' in sys.argv:
        with open(OUT, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'melodies': out}, f, ensure_ascii=False,
                      separators=(',', ':'))


if __name__ == '__main__':
    main()
