"""engraving.py — a melody set as a staff, with its words beneath.

Takes one record of data/hymnal/melodies.json (tools/hymnal/build_melodies.py
says what is in it) and sets it as hymnals do: a treble staff, the notes
spaced by their length and by the words under them, the lines broken where
the words' lines break, as many stanzas under the notes as are asked for. Nothing here knows about GTK; a System draws itself
on a cairo context in the color that context has.

Every length is in staff spaces, the distance between two lines of the
staff; y grows downward from the staff's top line. The signs are Bravura's
outlines (data/hymnal/glyphs.json), and the weights of the lines are the
ones Bravura's makers give for it.
"""
from __future__ import annotations

import bisect
import functools
import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'hymnal')

#: An em of the words, and their leading, in staff spaces.
WORD_EM = 2.1
LEAD = 2.35              # from one stanza's words to the next's, at the least
LEAD_MAX = 2.55          # and where there is room

_LINE = 0.12             # a staff line's thickness
_STEM = 0.12
_BEAM = 0.5
_BEAM_GAP = 0.25
_LEDGER = 0.4            # how far a ledger line runs past its note
_HEAD = 1.18             # a notehead's width
_STEM_LEN = 3.5
_WORD_GAP = 0.75         # between two words
_HYPHEN_GAP = 1.0        # between two syllables of one word

# The order sharps and flats come in, as steps from middle C.
_SHARPS = (10, 7, 11, 8, 5, 9, 6)
_FLATS = (6, 9, 5, 8, 4, 7, 3)
_STEPS = 'CDEFGAB'

#: A word's width in staff spaces.
Measure = Callable[[str], float]

#: Draws a text at (x, baseline): 'word', a stanza's 'number', or the 'label'
#: over the refrain.
Word = Callable[[str, float, float, str], None]

SYSTEM_GAP = 1.2         # between two systems, at the least
_SYSTEM_GAP_MAX = 2.8
_LABEL = 1.7             # the height kept for the label over a refrain


@functools.cache
def _glyphs() -> dict:
    with open(os.path.join(_DATA, 'glyphs.json'), encoding='utf-8') as f:
        data: dict = json.load(f)
    for g in data.values():
        ops = []
        for op, args in re.findall(r'([MLCZ])([-\d ]*)', g['path']):
            n = [int(x) / 250 for x in args.split()]
            ops.append((op, [n[i] if i % 2 == 0 else -n[i] for i in range(len(n))]))
        b = g['box']
        g['bbox'] = (float(b[0]), -float(b[3]), float(b[2]), -float(b[1]))
        g['ops'] = ops
    return data


@functools.cache
def _widths() -> dict[str, float]:
    return {name: float(g['box'][2]) for name, g in _glyphs().items()}


def _width(name: str) -> float:
    return _widths()[name]


# ── The melody, read ────────────────────────────────────────────────────────

@dataclass
class Event:
    kind: str                       # note, rest, bar, time, volta
    text: str = ''                  # a bar's sign, a time, a volta's number
    step: int = 0                   # from middle C
    accidental: str = ''
    length: int = 0                 # in 64ths of a whole note
    slur: bool = False              # begins a slur
    shut: bool = False              # ends one
    tie: bool = False
    slur2: bool = False             # a slur, a tie, only other stanzas need
    shut2: bool = False
    tie2: bool = False
    fermata: bool = False
    triplet: bool = False
    beam: bool = False              # beamed to the next note
    word: str = ''
    rows: list[str] = field(default_factory=list)       # its word in each stanza shown
    shared: bool = False            # one word for every stanza
    numbers: tuple[str, ...] = ()   # the stanzas in `rows`
    refrain: str = ''               # '$' the refrain begins here, '$$' is over
    line: bool = False              # a line of the words begins here
    part: str = ''                  # the stanzas whose own music begins here
    # set by the layout
    x: float = 0.0
    up: bool = True
    tip: float = 0.0                # y of the stem's end
    beamed: bool = False
    edge: float | None = None       # where every stanza's word begins, from x:
                                    # a system's first words are one column

    @property
    def base(self) -> int:
        """Its length without the dot."""
        return 1 << (self.length.bit_length() - 1) if self.length else 0

    @property
    def dotted(self) -> bool:
        return self.length > self.base

    @property
    def flagged(self) -> bool:
        return self.base < 16 and not self.beamed

    @property
    def room(self) -> float:
        """What it needs to its right: its head, a dot, a flag."""
        b = 1 << (self.length.bit_length() - 1) if self.length else 0
        head = 'black' if b < 32 else 'half' if b == 32 else \
            'whole' if b == 64 else 'breve'
        return _widths()[head] + (0.6 if self.length > b else 0) \
            + (0.95 if b < 16 and not self.beamed and self.up else 0)

    @property
    def y(self) -> float:
        return 4 - (self.step - 2) / 2

    @property
    def head(self) -> str:
        return 'black' if self.base < 32 else 'half' if self.base == 32 else \
            'whole' if self.base == 64 else 'breve'


_TOKEN = re.compile(r"([\^_=]*)([A-Ga-gz])([,']*):(\d+)(\S*)$")
_ACCIDENTALS = {'^': 'sharp', '_': 'flat', '=': 'natural', '^^': 'doublesharp',
                '__': 'doubleflat'}


def _sections(melody: dict) -> list[tuple[int, list[int]]]:
    """Where each tune of the melody begins, by its first note, and the
    stanzas whose words are under it: one tune, but four hymns have another
    for some stanzas."""
    starts, n = [0], 0
    for tok in melody['notes'].split():
        if tok.startswith('#'):
            starts.append(n)
        elif ':' in tok and tok[0] in "^_=ABCDEFGabcdefg":
            n += 1
    starts.append(n)
    out = []
    for at, end in zip(starts, starts[1:]):
        under = [k for k, row in _more(melody).items()
                 if any(w not in ('=', '_', '') for w in row[at:end])]
        out.append((at, under if at else [1, *under]))
    return out


def _more(melody: dict) -> dict[int, list[str]]:
    return {int(k): row.split('|') for k, row in melody.get('more', {}).items()}


def _rows(melody: dict, stanzas: int | tuple[int, ...]) -> list[tuple[int, list[int]]]:
    """_sections(), with the stanzas to set under each: the first `stanzas`,
    and none whose words under the tune before are left out; or those
    stanzas by number, under a melody of one tune (a later page's)."""
    if isinstance(stanzas, tuple):
        return [(at, [k for k in under if k in stanzas]) for at, under in _sections(melody)]
    out: list[tuple[int, list[int]]] = []
    cut: set[int] = set()
    for at, under in _sections(melody):
        keep = [k for k in under if k not in cut][:max(1, stanzas)]
        if under and at and under[0] not in keep:
            keep = under[:1]        # `words` has the first of them
        cut |= set(under) - set(keep)
        out.append((at, keep))
    return out


def most_rows(melody: dict) -> int:
    """How many stanzas can stand under the notes."""
    return max(len(under) for _at, under in _sections(melody))


def sung(melody: dict) -> list[int]:
    """Every stanza that has its words under the notes, in order."""
    return sorted({k for _at, under in _sections(melody) for k in under})


def shown(melody: dict, stanzas: int) -> set[int]:
    """The stanzas that systems(…, stanzas) sets whole."""
    rows, whole = _rows(melody, stanzas), _sections(melody)
    every = {k for _at, under in whole for k in under}
    return {k for k in every
            if all(k in keep for (_a, keep), (_b, under) in zip(rows, whole) if k in under)}


def read(melody: dict, stanzas: int | tuple[int, ...] = 1) -> list[Event]:
    """A melody's events, in order, with the words of the first `stanzas`
    (or of those stanzas, by number)."""
    out: list[Event] = []
    rows = _rows(melody, stanzas)
    more = _more(melody)
    n = 0
    ri = 0
    rows_len = len(rows)
    line, part, refrain = False, '', ''
    shared = False
    for tok in melody['notes'].split():
        if tok == ';':
            line = True
            continue
        if tok in ('$', '$$'):
            refrain = tok
            # a double bar closes what went before
            if out and out[-1].kind == 'bar':
                if out[-1].text == '|':
                    out[-1].text = '||'
            elif n:
                out.append(Event('bar', '||'))
            continue
        if tok.startswith('#'):
            part = tok[1:].replace(',', ', ')
            continue
        m = _TOKEN.match(tok)
        if m is None:
            if tok.startswith('M'):
                out.append(Event('time', tok[1:]))
            elif tok.startswith('['):
                out.append(Event('volta', tok[1:]))
            elif out and out[-1].kind == 'bar':
                # two bars together are one sign
                out[-1].text = ':|:' if (out[-1].text, tok) == (':|', '|:') else \
                    max(out[-1].text, tok, key=len)
            else:
                out.append(Event('bar', tok))
            continue
        acc, letter, octave, length, marks = m.groups()
        if letter == 'z':
            out.append(Event('rest', length=int(length), fermata='@' in marks))
            continue
        step = _STEPS.index(letter.upper()) + (7 if letter.islower() else 0) \
            + 7 * octave.count("'") - 7 * octave.count(',')
        first = melody['words'][n]
        while ri + 1 < rows_len and rows[ri + 1][0] <= n:
            ri += 1
        keep = rows[ri][1]
        # the top row is the first stanza's, or on a later page the first
        # of its stanzas'; "=" is the first stanza's word for all
        word = first if keep[0] == 1 or more[keep[0]][n] == '=' else more[keep[0]][n]
        others = [more[k][n] for k in keep[1:]]
        shared = all(w == '=' or (w == '_' and word in ('_', '') and shared) for w in others)
        out.append(Event(
            'note', step=step, accidental=_ACCIDENTALS.get(acc, ''), length=int(length),
            slur='(' in marks, shut=')' in marks, tie='~' in marks, fermata='@' in marks,
            slur2='<' in marks, shut2='>' in marks, tie2='%' in marks,
            triplet='t' in marks, beam='+' in marks, word=word,
            rows=[word] if shared else [word, *(first if w == '=' else w for w in others)],
            shared=shared and bool(others),
            numbers=(part,) if part and len(keep) == 1 else tuple(str(k) for k in keep),
            line=line or bool(part) or refrain == '$', part=part, refrain=refrain))
        line, part, refrain = False, '', ''
        n += 1
    return out


def phrases(events: list[Event]) -> list[list[Event]]:
    """The events parted where the words' lines begin. What stands before a
    line's first note and after a bar (a rest, a repeat sign) is the line's."""
    out: list[list[Event]] = [[]]
    for e in events:
        if e.line and any(x.kind == 'note' for x in out[-1]):
            lead: list[Event] = []
            while out[-1][-1].kind in ('rest', 'time', 'volta') or out[-1][-1].text == '|:':
                lead.insert(0, out[-1].pop())
            out.append(lead)
        out[-1].append(e)
    return out


# ── A system ────────────────────────────────────────────────────────────────

@dataclass
class System:
    """One staff's worth of a melody, laid out."""
    events: list[Event]
    width: float
    key: int = 0
    time: str = ''
    top: float = 0.0                # how far above the top line it reaches (≤ 0)
    words: float = 0.0              # the words' baseline
    bottom: float = 0.0
    lead: float = LEAD              # from one stanza's words to the next's
    start: float = 0.0              # where its notes begin
    numbers: tuple[str, ...] = ()   # the numbers before the stanzas' words,
    numbers_at: int = 0             # and the event of the first of those
    numbers_wide: float = 0.0
    wide: dict[tuple[int, int], float] = field(default_factory=dict)    # a word's width
                                    # by event and stanza
    label: float = 0.0              # the baseline of the label over a refrain
    before: Event | None = None     # the note before it, if a slur or tie runs in
    _at: float = 0.0                # a staff space in pixels, as drawn

    def stretch(self, width: float) -> None:
        """Open the notes out to fill `width`, as an engraver does: each
        note's room grows with its length, and a gap a word has already
        made wider than that keeps what it has until the rest catch up.
        So the time reads evenly along the staff, however the words fall."""
        want = width - self.start
        if want <= self.width - self.start:
            return
        # the places that move: notes, rests, bars and time signatures
        at = sorted({e.x for e in self.events if e.kind in ('note', 'rest', 'bar', 'time')})
        if not at:
            return
        marks = [self.start, *[x for x in at if x > self.start], self.width]
        # each gap: as it is, how much it grows by its note's length, and
        # what an accidental at its end takes from it
        by_x = {e.x: e for e in self.events if e.kind in ('note', 'rest', 'bar', 'time')}
        gaps: list[tuple[float, float, float]] = []
        for a, b in zip(marks, marks[1:]):
            e, f = by_x.get(a), by_x.get(b)
            ideal = _advance(e.length) if e is not None and e.kind in ('note', 'rest') else 0.0
            extra = _width(f.accidental) + 0.4 if f is not None and f.kind == 'note' \
                and f.accidental else 0.0
            gaps.append((b - a, ideal, extra))
        if not any(ideal for _g, ideal, _x in gaps):
            return

        # Piecewise-linear exact solve for total(force) == want: each
        # stretchable gap activates at force = (g - extra) / ideal.
        const = sum(g for g, _ideal, _x in gaps)
        slope = 0.0
        active = sorted(((g - extra) / ideal, g, ideal, extra)
                        for g, ideal, extra in gaps if ideal)
        for t, g, ideal, extra in active:
            if t > 0 and slope > 0 and const + slope * t >= want:
                break
            const += extra - g
            slope += ideal
        hi = max(0.0, (want - const) / slope)
        new = [self.start]
        for g, ideal, extra in gaps:
            new.append(new[-1] + (max(g, hi * ideal + extra) if ideal else g))

        last_seg = len(marks) - 2
        for e in self.events:
            if e.x >= self.start:
                k = bisect.bisect_left(marks, e.x) - 1
                if k < 0:
                    k = 0
                elif k > last_seg:
                    k = last_seg
                a, b = marks[k], marks[k + 1]
                c, d = new[k], new[k + 1]
                e.x = c + (e.x - a) * ((d - c) / (b - a) if b > a else 1.0)
        self.width = width

    @property
    def rows(self) -> int:
        """How many lines of words stand under it."""
        return max((len(e.rows) for e in self.events if e.kind == 'note'), default=1)

    # ── Drawing ──────────────────────────────────────────────────────────

    def draw(self, cr, word: Word, space: float = 0.0, faint: float = 1.0) -> None:
        """On `cr`, scaled so that 1 is a staff space, the staff's top line
        at y 0. `word` draws the words. With `space`, its size in pixels,
        the lines are whole pixels; with `faint` the staff's own are that
        much of the ink."""
        pen = max(1, round(_LINE * space)) / space if space else _LINE
        cr.save()
        if faint < 1:
            r, g, b, alpha = cr.get_source().get_rgba()
            cr.set_source_rgba(r, g, b, alpha * faint)
        cr.set_line_width(pen)
        for i in range(5):
            _rule(cr, 0, self.width, i)
        cr.restore()
        self._at = space
        _sign(cr, 'clef', 0.6, 3)
        x = 0.6 + _width('clef') + 0.7
        for step in (_SHARPS if self.key > 0 else _FLATS)[:abs(self.key)]:
            _sign(cr, 'sharp' if self.key > 0 else 'flat', x, 4 - (step - 2) / 2)
            x += 1.0 if self.key > 0 else 0.92
        if self.time:
            _time(cr, self.time, x + (0.5 if self.key else 0))
        self.draw_notes(cr)
        for r in range(self.rows):
            self._words(cr, word, r)
        self._numbers(word)
        head = next((e for e in self.events if e.refrain == '$'), None)
        if head is not None:
            word('', head.x, self.label, 'label')

    def draw_notes(self, cr) -> None:
        for e in self.events:
            if e.kind == 'note':
                self._note(cr, e)
            elif e.kind == 'rest':
                _sign(cr, f'rest{e.base}', e.x, 1 if e.base == 64 else 2)
                if e.dotted:
                    _dot(cr, e.x + _width(f'rest{e.base}') + 0.4, 1.5)
                if e.fermata:
                    _sign(cr, 'fermata', e.x - 0.6, -0.6)
            elif e.kind == 'time':
                _time(cr, e.text, e.x)
            elif e.kind == 'volta':
                self._volta(cr, e)
            else:
                _bar(cr, e.text, self._snap(e.x), self._at)
        self._beams(cr)
        self._triplets(cr)
        self._slurs(cr)

    def _snap(self, x: float) -> float:
        """The nearest whole pixel."""
        return round(x * self._at) / self._at if self._at else x

    def _note(self, cr, e: Event) -> None:
        y = e.y
        cr.set_line_width(0.16)
        w = _width(e.head)
        for n in range(int(y), 4, -1) if y > 4 else range(math.ceil(y), 0):
            _rule(cr, e.x - _LEDGER, e.x + w + _LEDGER, n)
        _sign(cr, e.head, e.x, y)
        if e.accidental:
            _sign(cr, e.accidental, e.x - _width(e.accidental) - 0.25, y)
        if e.dotted:
            # in a space, never on a line
            _dot(cr, e.x + w + 0.45 + (0.55 if e.flagged and e.up else 0),
                 y if y % 1 else y - 0.5)
        if e.base < 64:
            cr.set_line_width(_STEM)
            at = e.x + _HEAD - _STEM / 2 if e.up else e.x + _STEM / 2
            if self._at:            # a whole number of pixels wide, and on them
                pen = max(1, round(_STEM * self._at)) / self._at
                cr.set_line_width(pen)
                at = self._snap(at - pen / 2) + pen / 2
            cr.move_to(at, y - 0.168 if e.up else y + 0.168)
            cr.line_to(at, e.tip)
            cr.stroke()
            if e.flagged:
                _sign(cr, f'flag{64 // e.base}' + ('up' if e.up else 'down'),
                      at - _STEM / 2, e.tip)
        if e.fermata:
            top = min(0.0, e.tip if e.up and e.base < 64 else y - 0.5)
            _sign(cr, 'fermata', e.x + w / 2 - _width('fermata') / 2, top - 0.6)

    def _volta(self, cr, e: Event) -> None:
        """A first or second ending: its number under a bracket to the bar."""
        rest = self.events[self.events.index(e) + 1:]
        to = next((x.x for x in rest if x.kind == 'bar'), self.width)
        cr.set_line_width(0.14)
        cr.move_to(e.x, -1.6)
        cr.line_to(e.x, -3.0)
        cr.line_to(to, -3.0)
        cr.stroke()
        cr.save()
        cr.translate(e.x + 0.4, -1.9)
        cr.scale(0.55, 0.55)
        _sign(cr, e.text, 0, 0)
        cr.restore()

    def _beams(self, cr) -> None:
        for group in _beam_groups(self.events):
            for n, (a, b) in enumerate(zip(group, group[1:])):
                _beam(cr, a, b, 0, 0.0, 1.0)
                if a.base <= 4 and b.base <= 4:
                    _beam(cr, a, b, 1, 0.0, 1.0)
                # a sixteenth beside an eighth: a stub on its own side
                elif b.base <= 4 and n == len(group) - 2:
                    _beam(cr, a, b, 1, 1 - 1.1 / max(1.2, b.x - a.x), 1.0)
                elif a.base <= 4 and n == 0:
                    _beam(cr, a, b, 1, 0.0, 1.1 / max(1.2, b.x - a.x))
                elif b.base <= 4 and group[n + 2].base > 4:
                    _beam(cr, a, b, 1, 1 - 1.1 / max(1.2, b.x - a.x), 1.0)

    def _triplets(self, cr) -> None:
        for group in _triplet_groups(self.events):
            mid = (group[0].x + group[-1].x + _HEAD) / 2 - _width('triplet') / 2
            tips = [e.tip for e in group] + [e.y for e in group]
            # over stems that go up; else under, where no slur is
            y = min([*tips, 0.0]) - 0.5 if all(e.up for e in group) \
                else max(*tips, 4.0) + 2.0
            _sign(cr, 'triplet', mid, y)

    def _slurs(self, cr) -> None:
        notes = [e for e in self.events if e.kind == 'note']
        open_at: Event | None = None
        open2: Event | None = None
        running = self.before is not None and self.before.slur
        running2 = self.before is not None and self.before.slur2
        for n, e in enumerate(notes):
            if e.shut and (open_at is not None or running):
                part = notes[notes.index(open_at) if open_at is not None else 0:n + 1]
                self._arc(cr, open_at, e, part,
                          dashed=_held(part, open_at is None) == 'some')
                open_at, running = None, False
            if e.shut2 and (open2 is not None or running2):
                part = notes[notes.index(open2) if open2 is not None else 0:n + 1]
                if _held(part, open2 is None) != 'none':
                    self._arc(cr, open2, e, part, dashed=True)
                open2, running2 = None, False
            if e.slur:
                open_at = e
            if e.slur2:
                open2 = e
            nxt = notes[n + 1] if n + 1 < len(notes) else None
            if e.tie:
                self._arc(cr, e, nxt, [e], tie=True,
                          dashed=nxt is not None and _held([e, nxt]) == 'some')
            elif e.tie2 and (nxt is None or _held([e, nxt]) != 'none'):
                self._arc(cr, e, nxt, [e], tie=True, dashed=True)
        if open_at is not None:
            part = notes[notes.index(open_at):]
            self._arc(cr, open_at, None, part,
                      dashed=len(part) > 1 and _held(part) == 'some')
        if open2 is not None:
            part = notes[notes.index(open2):]
            if len(part) == 1 or _held(part) != 'none':
                self._arc(cr, open2, None, part, dashed=True)
        if self.before is not None and notes:
            if self.before.tie:
                self._arc(cr, None, notes[0], notes[:1], tie=True)
            elif self.before.tie2 and any(_sung(notes[0], r) in ('', '_')
                                          for r in range(len(notes[0].rows))):
                self._arc(cr, None, notes[0], notes[:1], tie=True, dashed=True)

    def _arc(self, cr, a: Event | None, b: Event | None, part: list[Event],
             tie: bool = False, dashed: bool = False) -> None:
        """A slur or a tie, on the side away from the stems (over, where
        they go both ways); broken, if not every stanza holds over it."""
        under = all(e.up for e in part)
        sign = 1 if under else -1
        x1 = a.x + (_HEAD + 0.15 if tie else _HEAD / 2) if a is not None else self.start - 0.6
        x2 = b.x + (-0.15 if tie else _HEAD / 2) if b is not None else self.width - 0.2
        if x2 - x1 < 0.8:
            x1, x2 = (x1 + x2) / 2 - 0.4, (x1 + x2) / 2 + 0.4

        def edge(e: Event) -> float:
            if tie:
                return e.y + sign * 0.55
            # over a stem that goes up, its end is what the slur clears
            reach = e.tip if not under and e.up and e.base < 64 else e.y
            return reach + sign * 0.85
        y1 = edge(a) if a is not None else edge(part[0])
        y2 = edge(b) if b is not None else edge(part[-1])
        if not tie:
            # an arch, not a ramp: the nearer end comes most of the way out
            out = max(y1, y2) if under else min(y1, y2)
            y1, y2 = y1 + (out - y1) * 0.6, y2 + (out - y2) * 0.6
        span = x2 - x1
        rise = min(1.6, 0.45 + span * 0.09) * sign
        # clear of the notes between
        inner = [edge(e) for e in part]
        worst = max(inner) if under else min(inner)
        mid = (y1 + y2) / 2 + rise * 0.75
        if not tie and (worst - mid) * sign > 0:
            rise += (worst - mid) / 0.75
        c1, c2 = x1 + span * 0.28, x2 - span * 0.28
        cr.move_to(x1, y1)
        cr.curve_to(c1, y1 + rise, c2, y2 + rise, x2, y2)
        if dashed:
            cr.set_line_width(0.14)
            cr.set_dash([0.5, 0.4])
            cr.stroke()
            cr.set_dash([])
            return
        thick = 0.2 * sign
        cr.curve_to(c2, y2 + rise - thick, c1, y1 + rise - thick, x1, y1)
        cr.set_line_width(0.06)
        cr.fill_preserve()
        cr.stroke()

    def _words(self, cr, word: Word, row: int) -> None:
        """One stanza's words; what all the stanzas share stands once, midway."""
        sung = [(n, e) for n, e in enumerate(self.events)
                if e.kind == 'note' and (row == 0 or row < len(e.rows) or e.shared)]
        for k, (n, e) in enumerate(sung):
            text = _sung(e, row)
            if text in ('', '_') or (len(e.rows) == 1 and row):
                continue
            base = self.words + self.lead * (row if len(e.rows) > 1 else (self.rows - 1) / 2)
            x = self._word_x(n, row)
            word(text.removesuffix('-'), x, base, 'word')
            right = x + self.wide[n, row]
            after = next((j for j, f in sung[k + 1:] if _sung(f, row) not in ('', '_')), None)
            to_word = None if after is None else \
                self._word_x(after, row if len(self.events[after].rows) > 1 else 0)
            if text.endswith('-'):
                to = self.width if to_word is None else to_word
                cr.set_line_width(0.14)
                count = max(1, int((to - right) / 9))
                for c in range(count):
                    mid = right + (to - right) * (c + 1) / (count + 1)
                    half = min(0.35, (to - right) / 2 - 0.1)
                    if half > 0.1:
                        _rule(cr, mid - half, mid + half, base - 0.55)
            else:
                held = None
                for _j, f in sung[k + 1:]:
                    if _sung(f, row) != '_':
                        break
                    held = f
                if held is None:
                    continue
                to = held.x + _HEAD
                if to_word is not None:
                    to = min(to, to_word - 0.4)
                if to - right > 1.2:
                    cr.set_line_width(0.1)
                    _rule(cr, right + 0.25, to, base + 0.05)

    def _numbers(self, word: Word) -> None:
        if not self.numbers:
            return
        n = self.numbers_at
        left = min(self._word_x(n, r) if (n, r) in self.wide else self.events[n].x
                   for r in range(len(self.numbers)))
        for r, text in enumerate(self.numbers):
            word(text, left - 0.9, self.words + self.lead * r, 'number')

    def _word_x(self, n: int, row: int = 0) -> float:
        return self.events[n].x + _word_dx(self.events, n, self.wide[n, row], row)


def _sung(e: Event, row: int) -> str:
    """A note's word in a stanza, its own or the one they share."""
    return e.rows[row if row < len(e.rows) else 0]


def _held(part: list[Event], continued: bool = False) -> str:
    """Whether the stanzas hold a syllable over these notes: all, some, none."""
    rows = max(len(e.rows) for e in part)
    tail = part if continued else part[1:]
    held = [all(_sung(e, r) in ('', '_') for e in tail) for r in range(rows)]
    return 'all' if all(held) else 'some' if any(held) else 'none'


def _word_dx_next(e: Event, nxt: Event | None, wide: float, row: int = 0) -> float:
    edge = e.edge
    if edge is not None:
        return edge
    if nxt is not None and _sung(nxt, row) == '_':
        return min(0.0, (_HEAD - wide) / 2 + 1.0)
    return (_HEAD - wide) / 2


def _word_dx(events: list[Event], n: int, wide: float, row: int = 0) -> float:
    """Where a word begins, from its note: centred under it, or, held over
    more notes, beginning with it; a system's first at their one edge."""
    e = events[n]
    if e.edge is not None:
        return e.edge
    nxt = next((f for f in events[n + 1:] if f.kind == 'note'), None)
    return _word_dx_next(e, nxt, wide, row)


# ── Layout ──────────────────────────────────────────────────────────────────

@functools.cache
def _advance(length: int) -> float:
    """A note's ideal room: a third more for each doubling of its length."""
    return float(2.1 * 1.32 ** math.log2(max(length, 2) / 4))


def lay(events: list[Event], key: int, time: str, measure: Measure,
        said: tuple[str, ...] = (), *, stems: bool = True) -> System:
    """One system, its notes as close as they read well. The numbers of the
    stanzas under it stand before their words, unless they are the ones
    `said` already, by a system above."""
    sys_ = System(events, 0.0, key, time)
    for e in events:
        e.edge = None
    _mark_beams(events)
    nxt_note: list[Event | None] = [None] * len(events)
    after_note: Event | None = None
    for i in range(len(events) - 1, -1, -1):
        nxt_note[i] = after_note
        if events[i].kind == 'note':
            after_note = events[i]
    x = 0.6 + _width('clef') + 0.7
    x += abs(key) * (1.0 if key > 0 else 0.92) + (0.5 if key else 0)
    if time:
        x += _time_width(time) + 0.8
    x += 0.4
    sys_.start = x
    rows = sys_.rows
    first = next((e for e in events if e.kind == 'note' and (len(e.rows) > 1 or e.part)), None)
    if first is not None and first.numbers != said:
        sys_.numbers, sys_.numbers_at = first.numbers, events.index(first)
        sys_.numbers_wide = max(measure(t) for t in first.numbers)
    ends, hyphens = [0.0] * rows, [False] * rows        # of each stanza's words
    head = next((n for n, e in enumerate(events) if e.kind == 'note'), None)
    if head is not None and len(events[head].rows) > 1:
        he, hnxt = events[head], nxt_note[head]
        he.edge = min(
            (_word_dx_next(he, hnxt, measure(t.removesuffix('-')), r)
             for r, t in enumerate(he.rows) if t not in ('', '_')), default=None)
    last: Event | None = None
    end = x
    for n, e in enumerate(events):
        if e.kind == 'volta':
            e.x = x - 1.0
            continue
        if e.kind in ('bar', 'time'):
            if last is not None and last.kind in ('note', 'rest'):
                x = max(x - 0.6, last.x + last.room + 0.6)
            e.x = x
            x += _bar_width(e.text) + 1.0 if e.kind == 'bar' else _time_width(e.text) + 0.9
            end = e.x + (_bar_width(e.text) if e.kind == 'bar' else _time_width(e.text))
            last = e
            continue
        left = _width(e.accidental) + 0.4 if e.accidental else 0.0
        if last is not None and last.kind == 'note' and left:
            x = max(x, last.x + last.room + left + 0.2)
        elif left:
            x += left * 0.8
        under = []                  # (stanza, its word's place, its width)
        nxt = nxt_note[n]
        for r in range(len(e.rows) if e.kind == 'note' else 0):
            text = e.rows[r]
            if text in ('', '_'):
                continue
            wide = measure(text.removesuffix('-'))
            sys_.wide[n, r] = wide
            dx = _word_dx_next(e, nxt, wide, r)
            # one word for all the stanzas is clear of every stanza's last
            for q in range(rows) if len(e.rows) == 1 else (r,):
                if ends[q]:
                    x = max(x, ends[q] + (_HYPHEN_GAP if hyphens[q] else _WORD_GAP) - dx)
                under.append((q, dx, wide, text.endswith('-')))
            if e is first and sys_.numbers:
                x = max(x, max(0.6, max(ends) + _WORD_GAP) + sys_.numbers_wide + 0.9 - dx)
        for q, dx, wide, goes_on in under:
            ends[q], hyphens[q] = x + dx + wide, goes_on
        e.x = x
        x += max(_advance(e.length), e.room + 0.3 if e.kind == 'note' else 0)
        end = e.x + (e.room if e.kind == 'note' else 1.2)
        last = e
    word_end = max(ends)
    sys_.width = max(end if last is not None and last.kind == 'bar' else end + 0.8,
                     word_end)
    if last is not None and last.kind == 'bar' and word_end > end:
        last.x += word_end - end
    if stems:
        _stems(events)
    return sys_


def _mark_beams(events: list[Event]) -> None:
    """Set `up` and `beamed` before x-placement so `e.room` knows which notes
    carry a flag; full stem tips wait for `_stems` once x is known."""
    for e in events:
        if e.kind == 'note':
            e.up = e.step < 6
            e.beamed = False
    for group in _beam_groups(events):
        far = max(group, key=lambda e: abs(e.step - 6))
        up = far.step < 6
        for e in group:
            e.up, e.beamed = up, True


def _stems(events: list[Event]) -> None:
    notes = [e for e in events if e.kind == 'note']
    for e in notes:
        e.up = e.step < 6
        e.beamed = False
        tip = e.y - _STEM_LEN if e.up else e.y + _STEM_LEN
        e.tip = min(tip, 2.0) if e.up else max(tip, 2.0)
    for group in _beam_groups(events):
        far = max(group, key=lambda e: abs(e.step - 6))
        up = far.step < 6
        for e in group:
            e.up, e.beamed = up, True
        a, b = group[0], group[-1]
        slope = max(-1.0, min(1.0, (b.y - a.y) * 0.5))
        span = max(1e-6, b.x - a.x)
        sign = -1 if up else 1
        lines = [e.y + sign * _STEM_LEN - slope * (e.x - a.x) / span for e in group]
        base = min(lines) if up else max(lines)
        # the shortest stem is the one that governs; let it be a little short
        base -= sign * min(0.6, max(lines) - min(lines))
        for e in group:
            e.tip = base + slope * (e.x - a.x) / span


class _Reach:
    """Stands in for a cairo context, to learn how high and how low what is
    drawn reaches (between `left` and `right`)."""

    def __init__(self, left: float = -math.inf, right: float = math.inf):
        self.top, self.low = 0.0, 4.0
        self._at = (0.0, 0.0)
        self._left, self._right = left, right

    def move_to(self, x, y):
        self._at = (x, y)
        if not self._left <= x <= self._right:
            return
        self.top, self.low = min(self.top, y), max(self.low, y)

    line_to = move_to

    def curve_to(self, x1, y1, x2, y2, x3, y3):
        x0, y0 = self._at
        for t in (0.25, 0.5, 0.75):
            u = 1 - t
            x = u ** 3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x3
            self.move_to(x, u ** 3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y3)
        self.move_to(x3, y3)

    def arc(self, x, y, r, _a, _b):
        self.move_to(x, y - r)
        self.move_to(x, y + r)

    def rectangle(self, x, y, w, h):
        self.move_to(x, y)
        self.move_to(x + w, y + h)

    def sign_box(self, name: str, x: float, y: float) -> None:
        x0, y0, x1, y1 = _glyphs()[name]['bbox']
        if x + x1 >= self._left and x + x0 <= self._right:
            if y + y0 < self.top:
                self.top = y + y0
            if y + y1 > self.low:
                self.low = y + y1

    def _nothing(self, *_a):
        pass

    set_line_width = stroke = fill = fill_preserve = close_path = _nothing
    save = restore = translate = scale = set_dash = _nothing


def _extents(s: System) -> None:
    """How far the system reaches, and where that leaves its words."""
    notes = _Reach()
    s.draw_notes(notes)
    # the clef reaches that high, or the G sharp of the key
    s.top = min(notes.top, -1.9 if s.key > 2 else -1.45) - 0.1
    head = next((e for e in s.events if e.refrain == '$'), None)
    if head is not None:
        near = _Reach(head.x - 1, head.x + 7)
        s.draw_notes(near)
        s.label = min(near.top, -0.2) - 0.8
        s.top = min(s.top, s.label - _LABEL)
    s.words = notes.low + 0.55 + WORD_EM * 0.75
    s.bottom = s.words + s.lead * (s.rows - 1) + WORD_EM * 0.3


def with_lead(systems: list[System], lead: float) -> list[System]:
    """The same systems with their stanzas' lines `lead` apart: the breaks
    and the notes are as they were, only the foot of each moves."""
    return [replace(s, lead=lead, bottom=s.words + lead * (s.rows - 1) + WORD_EM * 0.3)
            for s in systems]


def stack(systems: list[System], room: float = 0.0) -> tuple[list[float], float]:
    """Systems one under another: the y of each staff's top line, and how
    high they stand. From staff to staff is as far all the way down, where
    as many words lie between and `room` allows; what it has over opens
    them up."""
    if not systems:
        return [], 0.0
    ends = -systems[0].top + systems[-1].bottom
    least = [a.bottom + SYSTEM_GAP - b.top for a, b in zip(systems, systems[1:])]
    most: dict[int, float] = {}
    for a, pitch in zip(systems, least):
        most[a.rows] = max(most.get(a.rows, 0.0), pitch)
    even = [most[a.rows] for a in systems[:-1]]
    pitches = even if ends + sum(even) <= room else least
    if pitches:
        spare = (room - ends - sum(pitches)) / len(pitches)
        more = min(_SYSTEM_GAP_MAX - SYSTEM_GAP, max(0.0, spare))
        pitches = [p + more for p in pitches]
    at = [-systems[0].top]
    for p in pitches:
        at.append(at[-1] + p)
    return at, at[-1] + systems[-1].bottom


@dataclass(frozen=True)
class Prepared:
    """Phrase table for a melody at one width and stanza set, shared between
    packed and even break passes."""
    melody: dict
    width: float
    measure: Measure
    parts: list[list[Event]]
    said: list[tuple[str, ...]]
    full: dict[tuple[int, int], float]


def prepare(melody: dict, width: float, measure: Measure,
            stanzas: int | tuple[int, ...] = 1) -> Prepared:
    """Split a melody into phrases and measure every valid staff span once."""
    parts: list[list[Event]] = []
    for part in phrases(read(melody, stanzas)):
        parts += _split(part, melody, width, measure)
    n = len(parts)
    # the numbers the stanzas were last told by, before each part
    said: list[tuple[str, ...]] = [()]
    for part in parts:
        told = [e.numbers for e in part if e.kind == 'note' and (len(e.rows) > 1 or e.part)]
        said.append(told[-1] if told else said[-1])
    # how full each staff that can be is: (i, j) the parts it holds
    full: dict[tuple[int, int], float] = {}
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            # another stanza's music begins a staff of its own
            if any(e.part for p in parts[i + 1:j] for e in p):
                break
            s = lay([e for p in parts[i:j] for e in p], melody['key'],
                    melody['time'] if i == 0 else '', measure, said[i], stems=False)
            if s.width > width and j - i > 1:
                break
            full[i, j] = min(1.0, s.width / width)
    return Prepared(melody, width, measure, parts, said, full)


def systems_from(prep: Prepared, lead: float = LEAD,
                 even: bool = False) -> list[System]:
    """Choose line breaks and lay out systems from a Prepared table."""
    melody, width, measure = prep.melody, prep.width, prep.measure
    parts, said, full = prep.parts, prep.said, prep.full
    n = len(parts)

    def breaks(aim: float | None) -> list[int]:
        """The cuts, as the systems most alike; with `aim`, each as near
        that fullness as can be."""
        best = [0.0] + [math.inf] * n
        cut = [0] * (n + 1)
        for j in range(1, n + 1):
            for i in range(j - 1, -1, -1):
                if (i, j) not in full:
                    continue
                f = full[i, j]
                if aim is None:
                    # a last line may be the shorter, though not for nothing
                    cost = best[i] + ((1 - f) ** 2) * (0.8 if j == n else 1.0) + 0.02
                else:
                    cost = best[i] + (0.0 if j == n and f < aim else (f - aim) ** 2) + 0.002
                # and a refrain begins a staff where that costs little
                if any(e.refrain for p in parts[i + 1:j] for e in p):
                    cost += 0.06
                if cost < best[j]:
                    best[j], cut[j] = cost, i
        out, j = [n], n
        while j > 0:
            j = cut[j]
            out.append(j)
        return out[::-1]

    def spread(cuts: list[int]) -> float:
        """How unlike the staves are: the fullest against the emptiest, and
        a little for each staff."""
        fs = [full[i, j] for i, j in zip(cuts, cuts[1:])]
        return max(fs) - min(fs) + 0.03 * len(fs)
    cuts = breaks(None)
    if even:
        cuts = min([breaks(a / 20) for a in range(6, 21)] + [cuts], key=spread)
    cut = [0] * (n + 1)
    for i, j in zip(cuts, cuts[1:]):
        cut[j] = i
    out, j = [], n
    while j > 0:
        i = cut[j]
        # Fresh Event copies so packed and even layouts sharing `prep` never
        # overwrite each other's coordinates.
        s = lay([replace(e) for p in parts[i:j] for e in p], melody['key'],
                melody['time'] if i == 0 else '', measure, said[i], stems=False)
        out.append(s)
        j = i
    out.reverse()
    for a, b in zip(out, out[1:]):
        _run_over(a, b)
    for k, s in enumerate(out):
        if k < len(out) - 1 or s.width > 0.5 * width:
            s.stretch(width)
        s.lead = lead
        _stems(s.events)
        _extents(s)
    return out


def systems(melody: dict, width: float, measure: Measure,
            stanzas: int | tuple[int, ...] = 1, lead: float = LEAD,
            even: bool = False) -> list[System]:
    """A whole melody in systems `width` wide, with the words of the first
    `stanzas` under it, `lead` from one's to the next's. Lines of the words
    are kept whole; a line too long for the width is broken at a bar. The
    breaks are the ones that leave the systems most alike; `even`, the ones
    that leave them most alike in how full they are, though that takes
    more of them (Holy, Holy, Holy: a line of the words to each, not two
    crowded into the last)."""
    return systems_from(prepare(melody, width, measure, stanzas), lead, even)


def _run_over(a: System, b: System) -> None:
    notes = [e for e in a.events if e.kind == 'note']
    slurred = False
    slurred2 = False
    for e in notes:
        slurred = (slurred and not e.shut) or e.slur
        slurred2 = (slurred2 and not e.shut2) or e.slur2
    if notes and (slurred or slurred2 or notes[-1].tie or notes[-1].tie2):
        b.before = Event('note', slur=slurred, tie=notes[-1].tie,
                         slur2=slurred2, tie2=notes[-1].tie2)


def _split(part: list[Event], melody: dict, width: float,
           measure: Measure) -> list[list[Event]]:
    """A line of the words that is wider than the staff, parted at a bar as
    near its middle as can be."""
    if lay(part, melody['key'], melody['time'], measure, stems=False).width <= width:
        return [part]
    bars = [i for i, e in enumerate(part) if e.kind == 'bar' and i + 1 < len(part)]
    bars = [i for i in bars if any(e.kind == 'note' for e in part[i + 1:])
            and any(e.kind == 'note' for e in part[:i])]
    if not bars:
        # a chant, with none: between two words
        notes = [i for i, e in enumerate(part) if e.kind == 'note']
        bars = [i for i, j in zip(notes, notes[1:])
                if not any(t.endswith('-') for t in part[i].rows)
                and all(t not in ('_', '') for t in part[j].rows)]
    if not bars:
        return [part]
    i = min(bars, key=lambda b: abs(b - len(part) / 2)) + 1
    return _split(part[:i], melody, width, measure) + _split(part[i:], melody, width, measure)


def opening(melody: dict, width: float) -> System | None:
    """The melody's first line (and as many of the next as there is room for)
    on one staff without words, which stand below it on the leaf, ending on a
    bar line and opened out to `width` if it comes near it; None if not even
    the first line fits."""
    best = None
    events: list[Event] = []
    for part in phrases(read(melody)):
        events = events + part
        for e in events:
            e.word, e.rows, e.refrain, e.part = '', [''], '', ''
        shut = [] if events[-1].kind == 'bar' else [Event('bar', '|')]
        s = lay(events + shut, melody['key'], melody['time'], len)
        if s.width > width:
            break
        best = events + shut
    if best is None:
        return None
    s = lay(best, melody['key'], melody['time'], len)
    if s.width > 0.5 * width:
        s.stretch(width)
    _stems(s.events)
    _extents(s)
    s.bottom = s.words - 0.55 - WORD_EM * 0.75
    return s


def incipit(melody: dict, width: float) -> System | None:
    """The melody's first bars, as many whole ones as `width` holds (or of
    its notes, where a chant has no bar so soon), opened out to it: how a tune
    is told from another in an index. None if it holds not one note."""
    events = [e for part in phrases(read(melody)) for e in part]
    for e in events:
        e.word, e.rows, e.refrain, e.part, e.shared = '', [''], '', '', False
    # One full-system layout establishes every event's left edge `x` (words
    # are blank, so a prefix events[:i+1] shares exact x positions with the
    # full list up through index i; only the tail event's own width or un-beamed
    # flag can differ, by at most ~4.5 staff spaces). Check `lay` only near the
    # boundary instead of once per note.
    full = lay(events, melody['key'], melody['time'], len, stems=False)
    xs = [e.x for e in full.events]
    safe_x = width - 5.0
    best: dict[str, int] = {}
    for i, e in enumerate(events):
        if e.kind not in ('bar', 'note'):
            continue
        if xs[i] <= safe_x:
            best[e.kind] = i + 1
            continue
        if lay(events[:i + 1], melody['key'], melody['time'], len, stems=False).width > width:
            break
        best[e.kind] = i + 1
    found = events[:best['bar']] if 'bar' in best else []
    if sum(e.kind == 'note' for e in found) < 4:
        found = events[:best['note']] if 'note' in best else []
    if not found:
        return None
    s = lay(found, melody['key'], melody['time'], len)
    s.stretch(width)
    _stems(s.events)
    _extents(s)
    return s


# ── Marks ───────────────────────────────────────────────────────────────────

def _beam_groups(events: list[Event]) -> list[list[Event]]:
    groups: list[list[Event]] = []
    cur: list[Event] = []
    for e in events:
        if e.kind != 'note' or e.base >= 16:
            cur = []
            continue
        cur.append(e)
        if not e.beam:
            if len(cur) > 1:
                groups.append(cur)
            cur = []
    return groups


def _triplet_groups(events: list[Event]) -> list[list[Event]]:
    groups: list[list[Event]] = []
    cur: list[Event] = []
    for e in events:
        if e.kind != 'note' or not e.triplet:
            cur = []
            continue
        cur.append(e)
        if sum(x.length for x in cur) >= 3 * min(x.length for x in cur):
            groups.append(cur)
            cur = []
    return groups


def _sign(cr, name: str, x: float, y: float) -> None:
    if isinstance(cr, _Reach):
        cr.sign_box(name, x, y)
        return
    for op, n in _glyphs()[name]['ops']:
        if op == 'M':
            cr.move_to(x + n[0], y + n[1])
        elif op == 'L':
            cr.line_to(x + n[0], y + n[1])
        elif op == 'C':
            cr.curve_to(x + n[0], y + n[1], x + n[2], y + n[3], x + n[4], y + n[5])
        else:
            cr.close_path()
    cr.fill()


def _rule(cr, x1: float, x2: float, y: float) -> None:
    cr.move_to(x1, y)
    cr.line_to(x2, y)
    cr.stroke()


def _dot(cr, x: float, y: float) -> None:
    cr.arc(x, y, 0.22, 0, 2 * math.pi)
    cr.fill()


def _time_width(time: str) -> float:
    return max(sum(_width(d) for d in part) for part in time.split('/'))


def _time(cr, time: str, x: float) -> None:
    wide = _time_width(time)
    for part, y in zip(time.split('/'), (1, 3)):
        at = x + (wide - sum(_width(d) for d in part)) / 2
        for d in part:
            _sign(cr, d, at, y)
            at += _width(d)


def _bar_width(text: str) -> float:
    return {'|': 0.16, '||': 0.7, '|]': 1.0, '[|': 1.0, ':|': 1.7, '|:': 1.7,
            ':|:': 2.6}.get(text, 0.16)


def _bar(cr, text: str, x: float, space: float = 0.0) -> None:
    def line(at: float, thick: float) -> None:
        if space:
            at = round(at * space) / space
            thick = max(1, round(thick * space)) / space
        cr.rectangle(at, -_LINE / 2, thick, 4 + _LINE)
        cr.fill()
    def dots(at: float) -> None:
        _dot(cr, at, 1.5)
        _dot(cr, at, 2.5)
    if text == '||':
        line(x, 0.13)
        line(x + 0.54, 0.13)
    elif text == '|]':
        line(x, 0.13)
        line(x + 0.5, 0.5)
    elif text == ':|':
        dots(x + 0.22)
        line(x + 0.7, 0.13)
        line(x + 1.2, 0.5)
    elif text in ('|:', '[|'):
        line(x, 0.5)
        line(x + 0.84, 0.13)
        if text == '|:':
            dots(x + 1.48)
    elif text == ':|:':
        dots(x + 0.22)
        line(x + 0.7, 0.13)
        line(x + 1.2, 0.5)
        line(x + 2.04, 0.13)
        dots(x + 2.5)
    else:
        line(x, 0.13)


def _beam(cr, a: Event, b: Event, level: int, f: float, t: float) -> None:
    """The beam between two stems, from fraction `f` to `t` of the way."""
    off = _HEAD - _STEM if a.up else 0.0
    sign = 1 if a.up else -1
    d = sign * level * (_BEAM + _BEAM_GAP)
    x1, x2 = a.x + off, b.x + off + _STEM

    def at(k: float) -> tuple[float, float]:
        return x1 + (x2 - x1) * k, a.tip + (b.tip - a.tip) * k + d
    (xa, ya), (xb, yb) = at(f), at(t)
    thick = sign * _BEAM
    cr.move_to(xa, ya)
    cr.line_to(xb, yb)
    cr.line_to(xb, yb + thick)
    cr.line_to(xa, ya + thick)
    cr.close_path()
    cr.fill()
