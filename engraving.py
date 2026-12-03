"""engraving.py — a melody set as a staff, with its words beneath.

Takes one record of data/hymnal/melodies.json (tools/hymnal/build_melodies.py
says what is in it) and sets it as hymnals do: a treble staff, the notes
spaced by their length and by the words under them, the lines broken where
the words' lines break. Nothing here knows about GTK; a System draws itself
on a cairo context in the color that context has.

Every length is in staff spaces, the distance between two lines of the
staff; y grows downward from the staff's top line. The signs are Bravura's
outlines (data/hymnal/glyphs.json), and the weights of the lines are the
ones Bravura's makers give for it.
"""
from __future__ import annotations

import functools
import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'hymnal')

#: An em of the words, and their leading, in staff spaces.
WORD_EM = 2.15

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


@functools.cache
def _glyphs() -> dict:
    with open(os.path.join(_DATA, 'glyphs.json'), encoding='utf-8') as f:
        data: dict = json.load(f)
    for g in data.values():
        ops = []
        for op, args in re.findall(r'([MLCZ])([-\d ]*)', g['path']):
            n = [int(x) / 250 for x in args.split()]
            ops.append((op, [n[i] if i % 2 == 0 else -n[i] for i in range(len(n))]))
        g['ops'] = ops
    return data


def _width(name: str) -> float:
    return float(_glyphs()[name]['box'][2])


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
    fermata: bool = False
    triplet: bool = False
    beam: bool = False              # beamed to the next note
    word: str = ''
    line: bool = False              # a line of the words begins here
    part: str = ''                  # the stanzas whose own music begins here
    # set by the layout
    x: float = 0.0
    up: bool = True
    tip: float = 0.0                # y of the stem's end
    beamed: bool = False

    @property
    def base(self) -> int:
        """Its length without the dot."""
        return 2 ** int(math.log2(self.length)) if self.length else 0

    @property
    def dotted(self) -> bool:
        return self.length > self.base

    @property
    def flagged(self) -> bool:
        return self.base < 16 and not self.beamed

    @property
    def room(self) -> float:
        """What it needs to its right: its head, a dot, a flag."""
        return _width(self.head) + (0.6 if self.dotted else 0) \
            + (0.95 if self.flagged and self.up else 0)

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


def read(melody: dict) -> list[Event]:
    """A melody's events, in order."""
    out: list[Event] = []
    words = iter(melody['words'])
    line, part = False, ''
    for tok in melody['notes'].split():
        if tok == ';':
            line = True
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
        out.append(Event(
            'note', step=step, accidental=_ACCIDENTALS.get(acc, ''), length=int(length),
            slur='(' in marks, shut=')' in marks, tie='~' in marks, fermata='@' in marks,
            triplet='t' in marks, beam='+' in marks, word=next(words), line=line or bool(part), part=part))
        line, part = False, ''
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
    start: float = 0.0              # where its notes begin
    numbers: float = 0.0            # the width of its first word's stanza numbers
    wide: dict[int, float] = field(default_factory=dict)     # a word's width, by event
    before: Event | None = None     # the note before it, if a slur or tie runs in
    after: Event | None = None      # the note after it, if one runs out

    def stretch(self, width: float) -> None:
        """Open the notes out to fill `width`."""
        room, want = self.width - self.start, width - self.start
        if room > 0 and want > room:
            for e in self.events:
                e.x = self.start + (e.x - self.start) * want / room
            self.width = width

    # ── Drawing ──────────────────────────────────────────────────────────

    def draw(self, cr, word: Callable[[str, float, float], None]) -> None:
        """On `cr`, scaled so that 1 is a staff space, the staff's top line
        at y 0. `word(text, x, baseline)` draws a word."""
        cr.set_line_width(_LINE)
        for i in range(5):
            _rule(cr, 0, self.width, i)
        _sign(cr, 'clef', 0.6, 3)
        x = 0.6 + _width('clef') + 0.7
        for step in (_SHARPS if self.key > 0 else _FLATS)[:abs(self.key)]:
            _sign(cr, 'sharp' if self.key > 0 else 'flat', x, 4 - (step - 2) / 2)
            x += 1.0 if self.key > 0 else 0.92
        if self.time:
            _time(cr, self.time, x + (0.5 if self.key else 0))
        self.draw_notes(cr)
        self._words(cr, word)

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
                _bar(cr, e.text, e.x)
        self._beams(cr)
        self._triplets(cr)
        self._slurs(cr)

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
        running = self.before is not None and self.before.slur
        for n, e in enumerate(notes):
            if e.shut and (open_at is not None or running):
                part = notes[notes.index(open_at) if open_at is not None else 0:n + 1]
                self._arc(cr, open_at, e, part)
                open_at, running = None, False
            if e.slur:
                open_at = e
            if e.tie:
                self._arc(cr, e, notes[n + 1] if n + 1 < len(notes) else None, [e], tie=True)
        if open_at is not None:
            self._arc(cr, open_at, None, notes[notes.index(open_at):])
        if self.before is not None and self.before.tie and notes:
            self._arc(cr, None, notes[0], notes[:1], tie=True)

    def _arc(self, cr, a: Event | None, b: Event | None, part: list[Event],
             tie: bool = False) -> None:
        """A slur or a tie, on the side away from the stems (over, where
        they go both ways)."""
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
        thick = 0.2 * sign
        cr.curve_to(c2, y2 + rise - thick, c1, y1 + rise - thick, x1, y1)
        cr.set_line_width(0.06)
        cr.fill_preserve()
        cr.stroke()

    def _words(self, cr, word) -> None:
        sung = [(n, e) for n, e in enumerate(self.events) if e.kind == 'note']
        for k, (n, e) in enumerate(sung):
            if not e.word or e.word == '_':
                continue
            text = e.word.rstrip('-') if e.word.endswith('-') else e.word
            x = self._word_x(n)
            word(text, x, self.words)
            if e.part:
                word(e.part, x - self.numbers - _WORD_GAP * 1.5, self.words)
            right = x + self.wide[n]
            after = next((j for j, f in sung[k + 1:] if f.word and f.word != '_'), None)
            if e.word.endswith('-'):
                to = self._word_x(after) if after is not None else self.width
                cr.set_line_width(0.14)
                count = max(1, int((to - right) / 9))
                for c in range(count):
                    mid = right + (to - right) * (c + 1) / (count + 1)
                    half = min(0.35, (to - right) / 2 - 0.1)
                    if half > 0.1:
                        _rule(cr, mid - half, mid + half, self.words - 0.55)
            else:
                held = None
                for _j, f in sung[k + 1:]:
                    if f.word != '_':
                        break
                    held = f
                if held is None:
                    continue
                to = held.x + _HEAD
                if after is not None:
                    to = min(to, self._word_x(after) - 0.4)
                if to - right > 1.2:
                    cr.set_line_width(0.1)
                    _rule(cr, right + 0.25, to, self.words + 0.05)

    def _word_x(self, n: int) -> float:
        e = self.events[n]
        return e.x + _word_dx(self.events, n, self.wide[n])


def _word_dx(events: list[Event], n: int, wide: float) -> float:
    """Where a word begins, from its note: centred under it, or, held over
    more notes, beginning with it."""
    nxt = next((f for f in events[n + 1:] if f.kind == 'note'), None)
    if nxt is not None and nxt.word == '_':
        return min(0.0, (_HEAD - wide) / 2 + 1.0)
    return (_HEAD - wide) / 2


# ── Layout ──────────────────────────────────────────────────────────────────

def _advance(length: int) -> float:
    """A note's ideal room: a third more for each doubling of its length."""
    return float(2.1 * 1.32 ** math.log2(max(length, 2) / 4))


def lay(events: list[Event], key: int, time: str, measure: Measure) -> System:
    """One system, its notes as close as they read well."""
    sys_ = System(events, 0.0, key, time)
    _stems(events)
    x = 0.6 + _width('clef') + 0.7
    x += abs(key) * (1.0 if key > 0 else 0.92) + (0.5 if key else 0)
    if time:
        x += _time_width(time) + 0.8
    x += 0.4
    sys_.start = x
    word_end = 0.0
    hyphen = False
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
        if e.kind == 'note' and e.word and e.word != '_':
            wide = measure(e.word.rstrip('-') if e.word.endswith('-') else e.word)
            sys_.wide[n] = wide
            dx = _word_dx(events, n, wide)
            gap = _HYPHEN_GAP if hyphen else _WORD_GAP
            x = max(x, word_end + (gap if word_end else 0) - dx)
            if e.part:
                sys_.numbers = measure(e.part)
                x = max(x, 0.6 + sys_.numbers + _WORD_GAP * 1.5 - dx)
            word_end = x + dx + wide
            hyphen = e.word.endswith('-')
        e.x = x
        x += max(_advance(e.length), e.room + 0.3 if e.kind == 'note' else 0)
        end = e.x + (e.room if e.kind == 'note' else 1.2)
        last = e
    sys_.width = max(end if last is not None and last.kind == 'bar' else end + 0.8,
                     word_end)
    if last is not None and last.kind == 'bar' and word_end > end:
        last.x += word_end - end
    _stems(events)
    return sys_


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
    drawn reaches."""

    def __init__(self):
        self.top, self.low = 0.0, 4.0
        self._at = (0.0, 0.0)

    def move_to(self, x, y):
        self._at = (x, y)
        self.top, self.low = min(self.top, y), max(self.low, y)

    line_to = move_to

    def curve_to(self, x1, y1, x2, y2, x3, y3):
        y0 = self._at[1]
        for t in (0.25, 0.5, 0.75):
            u = 1 - t
            self.move_to(0, u ** 3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y3)
        self.move_to(x3, y3)

    def arc(self, x, y, r, _a, _b):
        self.move_to(x, y - r)
        self.move_to(x, y + r)

    def rectangle(self, x, y, w, h):
        self.move_to(x, y)
        self.move_to(x + w, y + h)

    def _nothing(self, *_a):
        pass

    set_line_width = stroke = fill = fill_preserve = close_path = _nothing
    save = restore = translate = scale = _nothing


def _extents(s: System) -> None:
    """How far the system reaches, and where that leaves its words."""
    notes = _Reach()
    s.draw_notes(notes)
    # the clef reaches that high, or the G sharp of the key
    s.top = min(notes.top, -1.9 if s.key > 2 else -1.45) - 0.1
    s.words = notes.low + 0.55 + WORD_EM * 0.75
    s.bottom = s.words + WORD_EM * 0.3


def systems(melody: dict, width: float, measure: Measure) -> list[System]:
    """A whole melody in systems `width` wide. Lines of the words are kept
    whole; a line too long for the width is broken at a bar. The breaks are
    the ones that leave the systems most alike."""
    parts: list[list[Event]] = []
    for part in phrases(read(melody)):
        parts += _split(part, melody, width, measure)
    n = len(parts)
    best = [0.0] + [math.inf] * n
    cut = [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            s = lay([e for p in parts[i:j] for e in p], melody['key'],
                    melody['time'] if i == 0 else '', measure)
            if s.width > width and j - i > 1:
                break
            # another stanza's music begins a staff of its own
            if any(e.part for p in parts[i + 1:j] for e in p):
                break
            spare = max(0.0, width - s.width) / width
            # a last line may be short, though not for nothing
            cost = best[i] + (spare ** 2) * (0.3 if j == n else 1.0) + 0.02
            if cost < best[j]:
                best[j], cut[j] = cost, i
    out, j = [], n
    while j > 0:
        i = cut[j]
        s = lay([e for p in parts[i:j] for e in p], melody['key'],
                melody['time'] if i == 0 else '', measure)
        out.append(s)
        j = i
    out.reverse()
    for a, b in zip(out, out[1:]):
        _run_over(a, b)
    for k, s in enumerate(out):
        if k < len(out) - 1 or s.width > 0.6 * width:
            s.stretch(width)
        _stems(s.events)
        _extents(s)
    return out


def _run_over(a: System, b: System) -> None:
    notes = [e for e in a.events if e.kind == 'note']
    slurred = False
    for e in notes:
        slurred = (slurred and not e.shut) or e.slur
    if notes and (slurred or notes[-1].tie):
        b.before = Event('note', slur=slurred, tie=notes[-1].tie)


def _split(part: list[Event], melody: dict, width: float,
           measure: Measure) -> list[list[Event]]:
    """A line of the words that is wider than the staff, parted at a bar as
    near its middle as can be."""
    if lay(part, melody['key'], melody['time'], measure).width <= width:
        return [part]
    bars = [i for i, e in enumerate(part) if e.kind == 'bar' and i + 1 < len(part)]
    bars = [i for i in bars if any(e.kind == 'note' for e in part[i + 1:])
            and any(e.kind == 'note' for e in part[:i])]
    if not bars:
        return [part]
    i = min(bars, key=lambda b: abs(b - len(part) / 2)) + 1
    return _split(part[:i], melody, width, measure) + _split(part[i:], melody, width, measure)


def opening(melody: dict, width: float, measure: Measure) -> System | None:
    """The melody's first line of words (and the next, if there is room) on
    one staff no wider than `width`; None if not even the first fits."""
    best = None
    events: list[Event] = []
    for part in phrases(read(melody))[:2]:
        events = events + part
        s = lay(list(events), melody['key'], melody['time'], measure)
        if s.width > width:
            break
        best = list(events)
    if best is None:
        return None
    s = lay(best, melody['key'], melody['time'], measure)
    s.stretch(min(width, s.width * 1.15))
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


def _bar(cr, text: str, x: float) -> None:
    def line(at: float, thick: float) -> None:
        cr.rectangle(at, -_LINE / 2, thick, 4 + _LINE)
        cr.fill()
    def dots(at: float) -> None:
        _dot(cr, at, 1.5)
        _dot(cr, at, 2.5)
    if text == '||':
        line(x, 0.16)
        line(x + 0.54, 0.16)
    elif text == '|]':
        line(x, 0.16)
        line(x + 0.5, 0.5)
    elif text == ':|':
        dots(x + 0.22)
        line(x + 0.7, 0.16)
        line(x + 1.2, 0.5)
    elif text in ('|:', '[|'):
        line(x, 0.5)
        line(x + 0.84, 0.16)
        if text == '|:':
            dots(x + 1.48)
    elif text == ':|:':
        dots(x + 0.22)
        line(x + 0.7, 0.16)
        line(x + 1.2, 0.5)
        line(x + 2.04, 0.16)
        dots(x + 2.5)
    else:
        line(x, 0.16)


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
