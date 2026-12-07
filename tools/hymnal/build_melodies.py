"""Build data/hymnal/melodies.json: each Open Hymnal tune's melody, with the
words of the stanzas the score sets under its notes, and the refrain's.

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
          fermata; t one of a triplet; < > % a slur and a tie that only other
          stanzas hold. z:16 is a rest. | || |] |: :| [1 [2
          are bars; M3/4 is a new time; #4–8 begins music that only those
          stanzas have, with the words of the first of them; $ stands where
          the refrain begins, $$ where it is over, ; where a line of the words
          begins.
  words   one for each note: its syllable ("-" at its end: the word goes on),
          "_" if the syllable before is held, "" if it has none
  more    the other stanzas the score has under its notes, by number: their
          words the same way, "|" between, "=" where the word is in `words`
          for all of them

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
    trip = 0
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
                trip = int(m.group(3) or 3)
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


def piece(lines: list[str], at: list[tuple[int, int]], a: int, b: int) -> str:
    """The text from its letter `a` up to its letter `b`, with what opens and
    closes the word, and "-" if the word goes on."""
    n, i = at[a]
    m, j = at[b - 1]
    line = lines[n]
    while i and not line[i - 1].isalnum() and not line[i - 1].isspace() \
            and (i < 2 or line[i - 2].isspace() or i == 1):
        i -= 1
    if line[i - 1:i] == '’' and re.match(r's\b', line[i:]):
        i -= 1                      # Church-’s
    if a == 0 or at[a - 1][0] != n:
        i = 0
    end = lines[m]
    j += 1
    while j < len(end) and not end[j].isalnum() and not end[j].isspace() \
            and not re.match(r'’s\b', end[j:]):
        j += 1
    text = line[i:j] if n == m else line[i:] + ' ' + end[:j]
    goes_on = j < len(end) and not end[j].isspace() and text[-1] not in '-—'
    return text + ('-' if goes_on else '')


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
    top, at_top = lines, at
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
    lead = len(refrain) if hymn.get('refrain_first') else 0
    for e, a, b, lines, at in sung:
        if a == 0 or at[a - 1][0] != at[a][0]:
            e['line'] = True
        e['w'] = piece(lines, at, a, b)
        # the line of the first stanza it is in, for the stanzas the score
        # does not set (None in music of other stanzas)
        e['ln'] = at[a][0] - lead if lines is top else None
    if refrain:
        first_tune = [x for x in sung if x[3] is top]
        for (e, a, *_r), before in zip(first_tune, [None, *first_tune]):
            is_refrain = (at_top[a][0] < len(refrain)) if hymn.get('refrain_first') \
                else at_top[a][0] >= len(top) - len(refrain)
            was = before is not None and before[0].get('in_refrain')
            e['in_refrain'] = is_refrain
            if is_refrain and not was:
                e['refrain'] = '$'
            elif was and not is_refrain:
                e['refrain'] = '$$'
    return True


def other_stanzas(notes: list[dict], raw: list[str], hymn: dict,
                  where: str) -> dict[int, list[str]]:
    """The words of each stanza after the first, as `words` has the first's,
    and "=" where a note's word is the first stanza's for all. A stanza the
    score does not print whole under its notes is left out."""
    out: dict[int, list[str]] = {}
    refrain = [x.strip() for x in hymn.get('refrain', [])]
    for k in range(2, len(hymn['stanzas']) + 1):
        lines = [x.strip() for x in hymn['stanzas'][k - 1]]
        at = [(n, i) for n, line in enumerate(lines) for i, c in enumerate(line) if c.isalnum()]
        flat = ''.join(lines[n][i].lower() for n, i in at)
        own = [_letters(e['rows'][k]) if e.get('rows', {}).get(k, '*') not in '*_' else ''
               for e in notes]
        theirs = [_letters(w) if w not in '*_' else '' for w in raw]
        dead: set[tuple[int, int]] = set()
        took: list[tuple[int, int, bool]] = []      # (place, letters, shared) by note

        def find(x: int, pos: int) -> bool:
            # the stanza's letters from `pos` on, under the notes from `x` on
            stack: list[tuple[int, int, int]] = [(x, pos, 0)]
            del took[:]
            while stack:
                x, pos, way = stack.pop()
                del took[x:]
                if x == len(notes) or pos == len(flat):
                    if pos == len(flat):
                        took.extend([(pos, 0, True)] * (len(notes) - x))
                        return True
                    continue
                if (x, pos) in dead:
                    continue
                ways: list[tuple[int, bool]] = []
                if own[x]:
                    if flat.startswith(own[x], pos):
                        ways = [(len(own[x]), False)]
                    elif own[x] and refrain and notes[x].get('in_refrain'):
                        ways = [(0, True)]
                else:
                    if theirs[x] and not notes[x].get('in_refrain') \
                            and flat.startswith(theirs[x], pos):
                        ways = [(len(theirs[x]), True)]
                    ways.append((0, bool(notes[x].get('in_refrain'))))
                if way >= len(ways):
                    dead.add((x, pos))
                    continue
                stack.append((x, pos, way + 1))
                n, shared = ways[way]
                took.append((pos, n, shared))
                stack.append((x + 1, pos + n, 0))
            return False
        if not find(0, 0):
            best = max((p for _x, p in dead), default=0)
            note('stanza not under the notes', f'{where}: {k}, at {flat[best:best + 24]!r}')
            continue
        row: list[str] = []
        held = False
        for x, (pos, n, shared) in enumerate(took):
            if shared:
                row.append('=')
                held = True
                continue
            if not n:
                row.append('_' if held else '')
                continue
            row.append(piece(lines, at, pos, pos + n))
            held = True
        out[k] = row
    return out


def melody(body: str, title: str, hymn: dict) -> dict | None:
    def field(k: str) -> str:
        m = re.search(rf'^{k}:(.*)$', body, re.M)
        return re.sub(r'%.*', '', m.group(1)).strip() if m else ''
    unit = Fraction(field('L'))
    time = field('M')
    where = f'{hymn["id"]} {title}'
    voice = None
    group: list[int] = []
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
        if nums:
            group = nums
        # a line of words with no numbers is in the order of the last that had them
        for k, w in zip(group, under) if len(under) > 1 else []:
            row = [dict(e) for e in found]
            align(row, syllables(w), where)
            for e, r in zip(found, row):
                if e['k'] == 'note':
                    e.setdefault('rows', {})[k] = r['w']
        head = next((e for e in found if e['k'] == 'note' and e['w'] not in '*_'), None)
        if nums and head is not None:
            head['nums'] = nums
        events += found
    raw = [e['w'] for e in events if e['k'] == 'note']
    if not lay_words(events, hymn, where):
        return None
    notes = [e for e in events if e['k'] == 'note']
    more = other_stanzas(notes, raw, hymn, where)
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
            elif a is not e:
                a['open2'] = 1
                e['shut2'] = 1
        if e['tie']:
            nxt = notes[n + 1] if n + 1 < len(notes) else None
            if nxt is None or nxt['p'] != e['p'] or (e.get('tiedot') and nxt['w'] not in '*_'):
                if nxt is not None and nxt['p'] != e['p']:
                    note('tie to another pitch', where)
                e['tie2'] = nxt is not None and nxt['p'] == e['p']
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
            ('~' if e['tie'] else '') + ('<' if e.get('open2') else '') + \
            ('>' if e.get('shut2') else '') + ('%' if e.get('tie2') else '') + ('@' if e['fermata'] else '') + \
            ('t' if e.get('t') else '')
        nxt = events[n + 1] if n + 1 < len(events) else None
        if not e.get('space') and e['d'] < Fraction(1, 4) and nxt is not None \
                and nxt['k'] == 'note' and nxt['d'] < Fraction(1, 4):
            marks += '+'
        if e.get('refrain'):
            toks.append(e['refrain'])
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
    out = {'key': _SHARPS[field('K')], 'time': '' if time == 'none' else time,
           'notes': ' '.join(toks), 'words': words}
    if more:
        out['more'] = {str(k): '|'.join(row) for k, row in more.items()}
    out['_slots'] = [(e.get('ln'), bool(e.get('in_refrain'))) for e in notes]
    return out


def _lexicon(melodies) -> dict[str, list[int]]:
    """How the scores divide each word they set: its letters → the letters
    in each syllable, as most often divided."""
    seen: dict[str, dict[tuple[int, ...], int]] = {}
    for m in melodies:
        rows = [m['words']] + [r.split('|') for r in m.get('more', {}).values()]
        for row in rows:
            parts: list[str] = []
            for tok in row:
                if tok in ('', '_', '='):
                    continue
                parts.append(tok)
                if tok.endswith('-') and not tok.endswith('—'):
                    continue
                key = ''.join(_letters(x) for x in parts)
                if key:
                    cut = tuple(len(_letters(x)) for x in parts)
                    tally = seen.setdefault(key, {})
                    tally[cut] = tally.get(cut, 0) + 1
                parts = []
    return {k: list(max(v, key=lambda c: v[c])) for k, v in seen.items()}


#: Two letters that stay together at the start of a syllable.
_ONSETS = frozenset('bl br ch cl cr dr fl fr gl gr ph pl pr sc sh sk sl sm sn sp st sw th '
                    'tr tw wh wr qu'.split())


#: What follows a silent e inside a word.
_SUFFIX = re.compile(r'ly|less|lessly|ness|ment|ments|ful|fully|wise|how|some|where|more'
                     r'|liness|ward|wards|time')


def _split(letters: str) -> list[int]:
    """A word no score sets, divided by rule: before a lone consonant
    ("glo-ry"), between two ("bles-sing") unless they begin syllables
    together ("a-bring"); a silent e kept with the syllable before it, at
    the end ("hope", "groves") and before a suffix ("close-ly", "like-wise")."""
    vowel = 'aeiouyàáâäæèéêëìíîïòóôöùúûü'
    spaced = re.sub(r'(?<=.)y(?=[aeiou])', 'y|', letters)
    spaced = re.sub(r'(?<=[^tscxg\W|])i(?=[aou])', 'i|', spaced)
    spaced = re.sub(r'ie(?=th$)', 'i|e', spaced)          # "li-eth"
    spaced = re.sub(r'^(un|)(re|ide)al$', r'\1\2|al', spaced)  # "re-al", "i-de-al"
    spaced = re.sub(r'(?<=[gq])ue(?=[sd]?$)', '', spaced)  # "plague", "plagues"

    groups, k = [], 0
    for m in re.finditer(f'[{vowel}]+|\\|', spaced):
        if m.group() == '|':
            k += 1
            continue
        groups.append((m.start() - k, m.end() - k))
    def silent(g: int) -> bool:
        a, b = groups[g]
        if letters[a:b] != 'e' or g == 0:
            return False
        before = letters[groups[g - 1][1]:a]
        if g + 1 == len(groups):
            # "hope", "groves", "atoned"; not "heaven", "table", "parted",
            # "voices"
            after = letters[b:]
            return (len(before) == 1 or len(before) == 2 and (before[-1] != 'l' or before == 'll')) \
                and (after == '' or after == 'd' and before[-1] not in 'td'
                     or after == 's' and not re.search(r'(?:[sxzcg]|ch|sh)$', before))
        # "close-ly", "like-wise", "guile-less"; not "gen-e-ra-tion"
        return (len(before) == 1 or before in ('ng', 'dg', 'nc', 'rc', 'rg')) \
            and bool(_SUFFIX.fullmatch(letters[b:]))
    gone = {g for g in range(len(groups)) if silent(g)}
    groups = [x for g, x in enumerate(groups) if g not in gone]
    if len(groups) <= 1:
        return [len(letters)]
    cuts = []
    for (_a1, b1), (a2, _b2) in zip(groups, groups[1:]):
        mid = letters[b1:a2]
        if len(mid) <= 1:
            cut = b1
        elif mid[-2:] in _ONSETS and len(mid) == 2:
            cut = b1
        elif mid[-2:] in _ONSETS:
            cut = a2 - 2
        else:
            cut = a2 - 1
        cuts.append(cut)
    sizes, last = [], 0
    for c in cuts + [len(letters)]:
        sizes.append(c - last)
        last = c
    return [x for x in sizes if x] or [len(letters)]


def _syllables_of(word: str, lexicon: dict[str, list[int]]) -> list[str]:
    """A word of the text as pieces under notes: "glory," → ["glo-", "ry,"]."""
    pieces: list[str] = []
    # a hyphen of the word's own parts it in two words
    for part in re.split(r'(?<=\w[-—])(?=\w)', word):
        letters = _letters(part)
        sizes = lexicon.get(letters) or _split(letters)
        out, take, k = [], sizes[0] if sizes else 0, 0
        cur = ''
        for ch in part:
            if ch.isalnum() and take == 0 and k + 1 < len(sizes):
                out.append(cur)
                k += 1
                take = sizes[k]
                cur = ''
            cur += ch
            if ch.isalnum():
                take -= 1
        out.append(cur)
        pieces += [x + ('-' if i < len(out) - 1 else '') for i, x in enumerate(out)]
    return pieces


#: A last syllable sung with the one before it where a line needs one
#: fewer: "heav'n", "giv'n", "pow'r", "spir't", "ris'n", "myst'ries".
_RUNS = frozenset('ven vens ver vers wer wers ers rers en ens el sen rit ries'.split())


def _runs_together(a: str, b: str) -> bool:
    """Whether two syllables are sung as one where the line needs it."""
    a, b = _letters(a), _letters(b)
    return bool(a and b) and (a[-1] in 'aeiouy' and b[0] in 'aeiou' and len(b) <= 3
                              or b in _RUNS)


def _set_the_rest(m: dict, hymn: dict, lexicon: dict[str, list[int]], where: str) -> None:
    """Lay the stanzas the score does not set under the first stanza's
    notes: each line's syllables under that line's, one to a note; one more
    takes a note the first stanza holds, one fewer is sung in a word that
    runs two syllables together ("heav'n"). A stanza that will not lie so is
    left to be printed as verse."""
    slots = m['_slots']
    first = m['words']
    first_lines = hymn['stanzas'][0]
    if any(ln is None for w, (ln, refr) in zip(first, slots) if not refr and w not in ('', '_')) \
            or any(t.startswith('#') for t in m['notes'].split()):
        return
    more = m.setdefault('more', {})
    for k in range(2, len(hymn['stanzas']) + 1):
        if str(k) in more:
            continue
        lines = hymn['stanzas'][k - 1]
        row = _lay(first, slots, lines, lexicon) if len(lines) == len(first_lines) \
            else _lay_other(first, slots, first_lines, lines, lexicon)
        if row is None and len(lines) != len(first_lines):
            note('stanza left as verse', f'{where}: {k}, {len(lines)} lines')
            continue
        if row is None:
            note('stanza left as verse', f'{where}: {k}, syllables differ')
            continue
        more[str(k)] = '|'.join(row)
        note('stanza set by rule', f'{where}: {k}')
    if not more:
        del m['more']


def _praise(line: str) -> bool:
    """A line that is only Alleluias (or Hallelujahs, Amens)."""
    return bool(re.fullmatch(r'(?:alleluia|hallelujah|halleluiah|amen)+', _letters(line)))


def _lay_other(first: list[str], slots: list[tuple[int | None, bool]],
               first_lines: list[str], lines: list[str],
               lexicon: dict[str, list[int]]) -> list[str] | None:
    """A stanza printed with other lines than the first: without the line
    the first sings again ("In shades of death have been", twice), which it
    sings again too; without the first's Alleluias, which it sings as the
    first does; or in lines of other lengths, laid under the notes as one."""
    same = [_letters(x) for x in first_lines]
    again = {i: same.index(t) for i, t in enumerate(same) if same.index(t) < i}
    if again and len(lines) + len(again) == len(first_lines):
        whole: list[str] = []
        mine = iter(lines)
        for i in range(len(first_lines)):
            whole.append(whole[again[i]] if i in again else next(mine))
        return _lay(first, slots, whole, lexicon)
    praise = [i for i, x in enumerate(first_lines) if _praise(x)]
    if praise and len(lines) + len(praise) == len(first_lines):
        mine = iter(lines)
        whole = [first_lines[i] if i in praise else next(mine) for i in range(len(first_lines))]
        row = _lay(first, slots, whole, lexicon)
        if row is not None:
            row = ['=' if ln in praise and w not in ('', '_') else r
                   for r, w, (ln, _refr) in zip(row, first, slots)]
        return row
    # the stanza as one line under all the notes: its syllables must be as
    # many, and each line of the music must begin where a line of sense can
    one = [(0 if ln is not None else None, refr) for ln, refr in slots]
    row = _lay(first, one, [' '.join(lines)], lexicon)
    if row is None:
        return None
    said: list[str] = []      # the words of the line so far
    last = None
    for r, w, (ln, refr) in zip(row, first, slots):
        if refr or w in ('', '_') or r in ('', '_', '='):
            continue
        if ln != last and said:
            if said[-1].endswith('-'):
                return None     # a line of the music begins in a word
            # nor ends on a word that begins the next clause: "...from Him! When"
            if len(said) > 1 and said[-1][:1].isupper() and said[-1] not in ('I', 'O') \
                    and re.search(r'[,;:.!?]$', said[-2]):
                return None
            said = []
        last = ln
        said.append(r)
    return row


def _lay(first: list[str], slots: list[tuple[int | None, bool]], lines: list[str],
         lexicon: dict[str, list[int]]) -> list[str] | None:
    row = ['=' if refr else ('_' if w == '_' else '') for w, (ln, refr) in zip(first, slots)]
    # each pass through a line: the notes that begin its syllables, and the
    # notes that hold one
    passes: list[tuple[int, list[int], list[int]]] = []
    for x, (w, (ln, refr)) in enumerate(zip(first, slots)):
        if refr:
            continue
        if w in ('', '_'):
            if passes and w == '_':
                passes[-1][2].append(x)
            continue
        if not passes or passes[-1][0] != ln:
            passes.append((ln, [], []))
        passes[-1][1].append(x)
    for ln, starts, held in passes:
        if ln is None or not 0 <= ln < len(lines):
            return None
        words = lines[ln].split()
        sung = [_syllables_of(w, lexicon) for w in words]
        flat = [p for w in sung for p in w]
        diff = len(flat) - len(starts)
        if diff == 1:
            at = next((i for i, w in enumerate(sung)
                       if len(w) > 1 and _runs_together(w[-2], w[-1])), None)
            if at is not None:
                # "heav'n": the two on one note
                w = sung[at]
                sung[at] = w[:-2] + [w[-2].rstrip('-') + w[-1]]
            elif held:
                # a note the first stanza holds takes the extra syllable
                starts = sorted(starts + [held[0]])
            else:
                return None
            flat = [p for w in sung for p in w]
        elif diff:
            return None
        for x, p in zip(starts, flat):
            row[x] = p
        for x in held:
            if x not in starts and row[x] == '':
                row[x] = '_'
    return row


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
    words = _lexicon(out.values())
    for hymn in hymns:
        got = out.get(hymn['id'])
        if got is not None:
            _set_the_rest(got, hymn, words, f'{hymn["id"]} {hymn["title"]}')
            del got['_slots']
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
