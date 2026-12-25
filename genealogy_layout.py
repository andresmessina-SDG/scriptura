"""genealogy_layout.py — geometry for the genealogy charts.

Computed, never drawn. This module turns a chart id from `genealogy_bridge`
into a flat list of primitives with absolute coordinates, plus the hit regions
that make the live widget clickable. It imports no GTK and touches no drawing
API, so the same geometry feeds four consumers: the live chart and the printed
page (`genealogy_reader`), the SVG plate (`genealogy_svg`), and the tests.

**Text is measured, never assumed.** Every layout takes a `measure(text, face)
-> width` callable; the reader passes Pango. A translated string in a fixed
container overflows, and this app has shipped that bug twice. Nothing here is
ever cut short: a string that does not fit wraps, and a chart that does not
fit drops a column.

**Every size is a pixel at scale 1, and a text's `y` is its baseline.** The
reader paints the whole plate through one scale, so type, spacing and dots
grow together.

Roles, not colours. A primitive says what it *is* (`thread`, `omit`, `link`)
and each backend maps that to its own palette, so the plate follows the app's
light/dark theme without the geometry knowing about either. A role that sets
type ends in `-text` where the line of the same name is too pale to read.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Literal

import genealogy_bridge as gb
from i18n import _, C_, ngettext


@dataclass(frozen=True)
class Face:
    size: float
    weight: str = 'normal'      # normal | medium | semibold | bold
    italic: bool = False
    serif: bool = True


Measure = Callable[[str, Face], float]

# Names and prose are set in the reading serif, figures and verse numbers in
# the sans: the house rule for the rest of the app.
NAME = Face(16.5, 'medium')
LEAD = Face(18, 'bold')
CAPTION = Face(13, italic=True)
NOTE = Face(13.5)
HEAD = Face(17, 'semibold')
SUB = Face(12.5, serif=False)
REF = Face(12, serif=False)
FIGURE = Face(11, serif=False)
CHIP = Face(12, 'semibold', serif=False)

PITCH = 38              # one generation
DOT = 4.0
DOT_LEAD = 5.5
COLUMN_GAP = 44
#: How far past the pane a row of columns may run before one drops out: the
#: reader paints the plate down by this much and no more.
SQUEEZE = 1.25

#: The names a reader looks for first, set larger.
_LEADS = {'adam', 'noah', 'abraham', 'david', 'jesus', 'god', 'aaron',
          'moses'}

DOTS = (0.1, 5.0)       # with round ends: a dotted line


@dataclass
class Prim:
    """One drawable. `kind` picks the shape; `role` picks the colour."""
    kind: Literal['line', 'curve', 'rect', 'dot', 'text', 'chip']
    role: str = 'ink'
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0          # a box's width, or a line's thickness
    h: float = 0.0
    r: float = 0.0
    text: str = ''
    face: Face = NAME
    anchor: str = 'start'       # start | middle | end
    dash: tuple[float, ...] = ()
    points: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class Hit:
    """A clickable region. `kind` says what a click means."""
    x: float
    y: float
    w: float
    h: float
    kind: Literal['person', 'verse', 'tradition', 'chart']
    payload: str
    label: str = ''
    #: For a person: the verse of the row they stand in.
    ref: str = ''


@dataclass
class Plate:
    width: float
    height: float
    prims: list[Prim] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)
    title: str = ''
    subtitle: str = ''
    #: Read aloud in place of the drawing: the same facts, in reading order.
    alt: str = ''


def estimate(text: str, face: Face) -> float:
    """Text width for a backend with no font engine. An average, and not an
    upper bound: `tools/gen_genealogy.py` measures with Pango."""
    wide = face.weight in ('bold', 'semibold')
    return len(text) * face.size * (0.56 if wide else 0.5)


def _wrap(text: str, width: float, face: Face, measure: Measure) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and measure(lines[-1] + ' ' + word, face) <= width:
            lines[-1] += ' ' + word
        else:
            lines.append(word)
    return lines


def _ref_payload(ref: gb.Ref) -> str:
    return '%s|%d|%d' % (ref['book'], ref['chapter'], ref['verse'])


def short_book(book: str) -> str:
    """The book as a chart's margin names it, where the full name would push
    the names apart."""
    return {
        'Genesis': C_('short book', 'Gen'), 'Exodus': C_('short book', 'Exod'),
        'Numbers': C_('short book', 'Num'),
        '1 Samuel': C_('short book', '1 Sam'),
        '2 Samuel': C_('short book', '2 Sam'),
        '1 Chronicles': C_('short book', '1 Chr'),
    }.get(book) or gb.book_label(book)


def short_ref(ref: gb.Ref, home: str = '') -> str:
    """`5:3` on a chart of one book, `1 Chr 2:15` where books mix."""
    place = '%d:%d' % (ref['chapter'], ref['verse'])
    return place if ref['book'] == home else (
        short_book(ref['book']) + ' ' + place)


class Board:
    """A drawing under way: a corner at 0,0 and the space used so far."""

    def __init__(self, measure: Measure):
        self.measure = measure
        self.prims: list[Prim] = []
        self.hits: list[Hit] = []
        self.right = 0.0
        self.bottom = 0.0

    def text(self, x: float, y: float, text: str, face: Face,
             role: str = 'ink', anchor: str = 'start') -> tuple[float, float]:
        """Set one line; returns its left edge and its width."""
        w = self.measure(text, face)
        self.prims.append(Prim('text', role, x=x, y=y, text=text, face=face,
                               anchor=anchor))
        left = x - {'start': 0.0, 'middle': w / 2, 'end': w}[anchor]
        # The last letter of an italic leans past its own width.
        self.right = max(self.right, left + w + (3 if face.italic else 0))
        self.bottom = max(self.bottom, y + face.size * 0.3)
        return left, w

    def lines(self, x: float, y: float, text: str, width: float, face: Face,
              role: str = 'dim', anchor: str = 'start') -> float:
        """Set text that may wrap; returns how far down it reached."""
        step = round(face.size * 1.3)
        rows = _wrap(text, width, face, self.measure)
        for n, row in enumerate(rows):
            self.text(x, y + n * step, row, face, role, anchor)
        return y + step * (len(rows) - 1)

    def _link(self, left: float, y: float, w: float, face: Face, kind,
              payload: str, label: str, ref: str = '') -> None:
        self.hits.append(Hit(left, y - face.size, w, face.size * 1.4, kind,
                             payload, label, ref))

    def person(self, x: float, y: float, pid: str, face: Face = NAME,
               role: str = 'ink', anchor: str = 'start',
               ref: gb.Ref | None = None, name: str = '') -> float:
        name = name or gb.person_name(pid)
        left, w = self.text(x, y, name, face, role, anchor)
        self._link(left, y, w, face, 'person', pid, name.rstrip(','),
                   _ref_payload(ref) if ref else '')
        return w

    def verse(self, x: float, y: float, ref: gb.Ref, home: str = '',
              anchor: str = 'start') -> float:
        left, w = self.text(x, y, short_ref(ref, home), REF, 'link', anchor)
        self._link(left, y, w, REF, 'verse', _ref_payload(ref),
                   gb.ref_label(ref))
        return w

    def door(self, x: float, y: float, cid: str, text: str, face: Face,
             role: str, anchor: str = 'start') -> float:
        left, w = self.text(x, y, text, face, role, anchor)
        c = gb.chart(cid)
        self._link(left, y, w, face, 'chart', cid,
                   _(c['title']) if c else text)
        return w

    def line(self, points: list[tuple[float, float]], role: str = 'line',
             w: float = 1.4, dash: tuple[float, ...] = ()) -> None:
        self.prims.append(Prim('line', role, points=points, w=w, dash=dash))
        self._reach(points)

    def curve(self, points: list[tuple[float, float]], role: str = 'line',
              w: float = 1.4, dash: tuple[float, ...] = ()) -> None:
        """One cubic: start, two handles, end."""
        self.prims.append(Prim('curve', role, points=points, w=w, dash=dash))
        self._reach([points[0], points[3]])

    def dot(self, x: float, y: float, r: float = DOT, role: str = 'thread',
            hollow: bool = False) -> None:
        self.prims.append(Prim('dot', role, x=x, y=y, r=r,
                               w=1.6 if hollow else 0.0))
        self._reach([(x + r, y + r)])

    def rect(self, x: float, y: float, w: float, h: float, role: str,
             r: float = 0.0) -> None:
        self.prims.append(Prim('rect', role, x=x, y=y, w=w, h=h, r=r))
        self._reach([(x + w, y + h)])

    def _reach(self, points: list[tuple[float, float]]) -> None:
        for x, y in points:
            self.right = max(self.right, x)
            self.bottom = max(self.bottom, y)

    def place(self, other: 'Board', dx: float, dy: float) -> None:
        """Copy a finished drawing in at an offset."""
        for p in other.prims:
            self.prims.append(replace(
                p, x=p.x + dx, y=p.y + dy,
                points=[(a + dx, b + dy) for a, b in p.points]))
        for h in other.hits:
            self.hits.append(replace(h, x=h.x + dx, y=h.y + dy))
        self._reach([(other.right + dx, other.bottom + dy)])

    def plate(self, c: gb.Chart, alt: list[str]) -> Plate:
        # Lines first, so a name or a dot is never crossed by one, and the
        # ruling of an axis under everything.
        order = {'rect': 1, 'line': 2, 'curve': 2}
        prims = sorted(self.prims, key=lambda p: 0 if p.role == 'rule'
                       else order.get(p.kind, 3))
        return Plate(self.right, self.bottom + 6, prims, self.hits,
                     title=_(c['title']),
                     subtitle=_(c['subtitle']) if c['subtitle'] else '',
                     alt='\n'.join([_(c['title']), *alt]))


#: A part of a chart that can stand beside others or under them: the width it
#: needs, and how to draw it at a width.
Block = tuple[float, Callable[[float], Board]]


def _flow(blocks: list[Block], measure: Measure, width: float,
          most: float = 0.0) -> Board:
    """Set blocks side by side, as many to a row as the pane holds.

    They share one width, so columns line up from row to row. `most` is as
    wide as one may grow: past that the verse numbers drift from the names."""
    need = max(w for w, _draw in blocks)
    k = len(blocks)
    while k > 1 and k * need + (k - 1) * COLUMN_GAP > width * SQUEEZE:
        k -= 1
    room = (width - (k - 1) * COLUMN_GAP) / k
    each = max(need, min(room, most or need))
    out = Board(measure)
    y = 0.0
    for i in range(0, len(blocks), k):
        for j, (_w, draw) in enumerate(blocks[i:i + k]):
            out.place(draw(each), j * (each + COLUMN_GAP), y)
        y = out.bottom + 34
    return out


def _say(edges: list[gb.Edge]) -> list[str]:
    """The text equivalent of drawn lines, one to a line of speech.

    Child first: every label in `gb.KIND_LABELS` reads from the younger end,
    "son of", "born of"."""
    out: list[str] = []
    for e in edges:
        line = '%s — %s — %s (%s)' % (
            gb.person_name(e['child']), gb.kind_label(e['kind']),
            gb.person_name(e['parent']), gb.ref_label(e['ref']))
        if e['mother']:
            line += ', ' + _('mother: %s') % gb.person_name(e['mother'])
        if e['omits']:
            line += '. ' + _('%(n)d generations omitted here; %(where)s names '
                             'them.') % {'n': e['omits'],
                                         'where': gb.cross_label(e['cross'])}
        out.append(line)
    return out


# ── columns: one line of descent ───────────────────────────────────────────

Rows = list[tuple[str, 'gb.Edge | None']]


def _caption(c: gb.Chart, pid: str, e: gb.Edge | None,
             book: str) -> tuple[str, str]:
    """The small line under a name, and its colour. One line, so the thing the
    writer says about the step comes before how he spells the name."""
    if pid in c['flag']:
        return _(c['flag_text']), 'omit-text'
    if e is not None:
        if e['mother']:
            return C_('mother', 'by %s') % _mother(e), 'omit-text'
        said = {'husband': _('Joseph her husband'),
                'born_of': _('born of Mary'),
                'supposed': _('as was supposed'),
                'of_god': _('the son of God'),
                'house': _('of the sons of Ithamar')}.get(e['kind'])
        if said:
            return said, 'omit-text'
    return gb.written_as(pid, book), 'dim'


def _mother(e: gb.Edge) -> str:
    """Her name; but Matthew will not name Bathsheba, and neither does his
    chart."""
    said = gb.written_as(e['mother'], e['ref']['book'])
    return said if ' ' in said else gb.person_name(e['mother'])


def _segment(b: Board, x: float, y0: float, y1: float,
             e: gb.Edge | None, plain: bool) -> None:
    """The line down from one generation to the next. Dotted where the writer
    himself steps aside from "begat"."""
    if e is None or e['kind'] in ('son', 'of_god'):
        b.line([(x, y0), (x, y1)], 'line' if plain else 'thread',
               1.8 if plain else 2.2)
    else:
        b.line([(x, y0), (x, y1)], 'omit', 2.0, DOTS)


def _count(c: gb.Chart, rows: Rows) -> tuple[str, bool]:
    """Matthew's own count (1:17) against the names he writes. Mary is not a
    generation of her own, and is not counted."""
    n = sum(1 for _p, e in rows if e is None or e['kind'] != 'husband')
    if c['claim'] and n != c['claim']:
        return (_('%(n)d names, which Matthew counts as %(claim)d')
                % {'n': n, 'claim': c['claim']}), True
    return ngettext('%d name', '%d names', n) % n, False


def _column(c: gb.Chart, i: int, rows: Rows, carries_on: bool,
            measure: Measure) -> Block:
    """One narrow column: number, dot, name, verse, one small line under."""
    col = c['columns'][i]
    books = [x.strip() for x in col['book'].split(',')]
    home = gb.passage_book(c['passage'])
    plain = c['id'] == 'priests'
    x = 26.0 + DOT_LEAD if c['numbered'] else DOT_LEAD
    nx = x + 18
    # An empty string is the catalogue's own header, in any language but
    # English.
    head = _(col['head']) if col['head'] else ''
    sub, short = (_count(c, rows) if c['numbered'] else
                  (_(col['sub']) if col['sub'] else '', col['clay']))

    def ref_of(n: int) -> gb.Ref | None:
        e = rows[n][1]
        if e is None and n + 1 < len(rows):
            e = rows[n + 1][1]
        return e['ref'] if e else None

    need = measure(head, HEAD)
    for n, (pid, e) in enumerate(rows):
        face = LEAD if pid in _LEADS else NAME
        ref = ref_of(n)
        need = max(need, nx + measure(gb.person_name(pid), face) + 16
                   + (measure(short_ref(ref, home), REF) if ref else 0))
        for word in _caption(c, pid, e, books[0])[0].split():
            need = max(need, nx + measure(word, CAPTION))

    def draw(w: float) -> Board:
        b = Board(measure)
        y = 14.0
        if head:
            b.text(0, y, head, HEAD)
            if sub:
                y = b.lines(0, y + 20, sub, w, SUB,
                            'omit-text' if short else 'dim')
            y += 34
        count = 0
        above = 0.0
        for n, (pid, e) in enumerate(rows):
            if e is not None and e['omits'] and n:
                # The men this writer passes over, in their places and in
                # clay, with the verse that has them.
                gone = [x['child'] for x in gb.chain(
                    e['parent'], pid,
                    gb.passage_book(e['cross']))][:-1]
                gy = y + 1
                gx = nx
                for k, who in enumerate(gone):
                    tail = ', ' if k + 1 < len(gone) else ''
                    ww = measure(gb.person_name(who) + tail, CAPTION)
                    if gx > nx and gx + ww > w:
                        gx, gy = nx, gy + 17
                    b.person(gx, gy, who, CAPTION, 'omit-text',
                             name=gb.person_name(who) + tail.strip())
                    gx += ww
                first = gb.parse_ref(e['cross'].split('–')[0])
                left, ww = b.text(nx, gy + 17, gb.cross_label(e['cross']),
                                  REF, 'omit-text')
                if first:
                    b._link(left, gy + 17, ww, REF, 'verse',
                            _ref_payload(first), gb.cross_label(e['cross']))
                y += PITCH * (1 if gy == y + 1 else 2)
            big = pid in _LEADS
            if n:
                _segment(b, x, above, y, e, plain)
            if e is None or e['kind'] != 'husband':
                count += 1
                if c['numbered']:
                    b.text(18, y + 4, str(count), FIGURE, 'dim', 'end')
            b.dot(x, y, DOT_LEAD if big else DOT,
                  'line' if plain else 'thread',
                  hollow=e is not None and e['kind'] == 'husband')
            ref = ref_of(n)
            b.person(nx, y + 5.5, pid, LEAD if big else NAME, ref=ref)
            if ref:
                b.verse(w, y + 5, ref, home, 'end')
            said, role = _caption(c, pid, e, books[0])
            low = y
            if said:
                low = b.lines(nx, y + 20.5, said, w - nx, CAPTION, role)
            above = y
            y += PITCH if low <= y + 21 else PITCH + (low - y - 20.5)
        if carries_on:
            b.line([(x, above + 10), (x, above + 26)],
                   'line' if plain else 'thread', 2.2, DOTS)
        b.right = max(b.right, w)
        return b

    return need, draw


def _wide(c: gb.Chart, rows: Rows, measure: Measure) -> Block:
    """One column with room beside it: what each name means goes on its line,
    and what the Bible says of the man goes under."""
    book = c['columns'][0]['book']
    x = DOT_LEAD
    nx = x + 20
    people = gb.document()['people']

    def draw(w: float) -> Board:
        b = Board(measure)
        y = 12.0
        title = c['columns'][0]['head']
        head = _(title) if title else ''
        if head:
            b.text(0, y + 2, head, HEAD)
            y += 36
        above = 0.0
        for n, (pid, e) in enumerate(rows):
            big = pid in _LEADS
            face = LEAD if big else NAME
            edge = e or rows[n + 1][1]
            assert edge is not None
            if n:
                _segment(b, x, above, y, e, False)
            b.dot(x, y, DOT_LEAD if big else DOT)
            nw = b.person(nx, y + 5.5, pid, face, ref=edge['ref'])
            vw = b.verse(w, y + 5, edge['ref'], book, 'end')
            low = y + 5.5
            person = people[pid]
            mean = _(person['meaning']) if person['meaning'] else ''
            if mean and nx + nw + 14 + measure(mean, CAPTION) + 14 \
                    <= w - vw:
                b.text(nx + nw + 14, low, mean, CAPTION, 'dim')
                mean = ''
            for said, f, role in (
                    (gb.written_as(pid, book), CAPTION, 'dim'),
                    (mean, CAPTION, 'dim'),
                    (_(person['note']) if person['note'] else '', NOTE,
                     'ink-soft')):
                if said:
                    low = b.lines(nx, low + 18, said, w - nx, f, role)
            above = y
            y = max(y + PITCH, low + 28)
        b.right = max(b.right, w)
        return b

    return 330.0, draw


def columns(c: gb.Chart, measure: Measure, width: float) -> Board:
    cols = gb.column_rows(c)
    beside = gb.chart(c['beside'])
    if len(cols) == 1:
        blocks = [_wide(c, cols[0], measure)]
        if beside is not None:
            blocks += _outlines(beside, measure, _(beside['title']))
        return _flow(blocks, measure, width, 420 if beside else 500)
    blocks = []
    for i, rows in enumerate(cols):
        on = i + 1 < len(cols) and cols[i + 1][0][1] is not None
        blocks.append(_column(c, i, rows, on, measure))
    return _flow(blocks, measure, width, 300)


# ── outline: a family that spreads ─────────────────────────────────────────

INDENT = 22


def _outlines(c: gb.Chart, measure: Measure, head: str = '') -> list[Block]:
    """Each root as a column, its descendants set in under it.

    An only son stands straight under his father; brothers are set in one
    step, on a line that comes down from him."""
    edges = gb.chart_edges(c['id'])
    home = gb.passage_book(c['passage'])
    people = gb.document()['people']
    gold = set(c['line'])

    def block(root: str) -> Block:
        rows: list[tuple[str, int, gb.Edge]] = []

        def walk(pid: str, depth: int, e: gb.Edge) -> None:
            rows.append((pid, depth, e))
            kids = [k for k in edges if k['parent'] == pid]
            for k in kids:
                walk(k['child'], depth + (len(kids) > 1), k)

        walk(root, 0, next(e for e in gb.parents_of(root)
                           if e['ref']['book'] == home
                           and e['ref']['chapter'] == gb.passage_chapter(c)))

        def at(depth: int) -> float:
            return DOT_LEAD + depth * INDENT

        need = max(at(d) + 14 + measure(gb.person_name(p), NAME) + 16
                   + measure(short_ref(e['ref'], home), REF)
                   for p, d, e in rows)

        def draw(w: float) -> Board:
            b = Board(measure)
            y = 14.0
            if head:
                b.text(0, y, head, HEAD)
                y += 36
            placed: dict[str, tuple[float, float]] = {}
            trunk: dict[tuple[float, float], float] = {}
            gilt: list[list[tuple[float, float]]] = []
            for pid, depth, e in rows:
                x = at(depth)
                big = pid == root and not head
                line = pid in gold
                role = 'thread' if line else 'line'
                b.person(x + 14, y + 5.5, pid, LEAD if big else NAME,
                         ref=e['ref'])
                b.verse(w, y + 5, e['ref'], home, 'end')
                if e['parent'] in placed:
                    px, py = placed[e['parent']]
                    if line:
                        gilt.append([(px, py), (px, y), (x, y)])
                    else:
                        trunk[px, py] = y
                        if x != px:
                            b.line([(px, y), (x, y)])
                b.dot(x, y, DOT if not big else DOT_LEAD, role)
                placed[pid] = (x, y)
                low = y + 5.5
                note = people[pid]['note']
                for said in (C_('mother', 'by %s')
                             % gb.person_name(e['mother'])
                             if e['mother'] else '',
                             _(note) if note else ''):
                    if said:
                        low = b.lines(x + 14, low + 17, said, w - x - 14,
                                      CAPTION, 'dim')
                y = max(y + 29, low + 20)
            for (px, py), to in trunk.items():
                b.line([(px, py), (px, to)])
            for points in gilt:
                b.line(points, 'thread', 2.2)
            b.right = max(b.right, w)
            return b

        return need, draw

    return [block(r) for r in c['roots']]


# ── household: children under their mothers ────────────────────────────────

def household(c: gb.Chart, measure: Measure, width: float) -> Board:
    """The mothers are the structure: they are the reason the tribes are
    grouped as they are for the rest of the Bible. They keep the order the
    text gives them, and close up two by two when four do not fit."""
    edges = gb.chart_edges(c['id'])
    order: list[str] = []
    for e in edges:
        if e['mother'] not in order:
            order.append(e['mother'])
    marks = {m['person']: m for m in c['marks']}
    people = gb.document()['people']

    def block(n: int, m: str) -> Block:
        kids = [e for e in edges if e['mother'] == m]
        # On a page of its own; below another chart the card has the note.
        note = (_(people[m]['note']) if c['page'] and people[m]['note']
                else '')
        need = max(
            [measure(gb.person_name(m), LEAD) + 14
             + measure(short_ref(kids[0]['ref'], c['book']), REF)]
            + [18 + measure(gb.person_name(e['child']), NAME)
               + (14 + measure(_(marks[e['child']]['text']), CAPTION)
                  if e['child'] in marks else 0) for e in kids])

        def draw(w: float) -> Board:
            b = Board(measure)
            b.rect(0, 0, w, 4, 'band%d' % (n % 4 + 1), 2)
            y = 28.0
            b.person(0, y, m, LEAD, ref=kids[0]['ref'])
            b.verse(w, y, kids[0]['ref'], c['book'], 'end')
            if note:
                y = b.lines(0, y + 18, note, w, CAPTION, 'dim')
            y += 32
            for e in kids:
                pid = e['child']
                mark = marks.get(pid)
                line = mark is not None and mark['chart'] != 'levi'
                nw = b.person(18, y, pid, replace(NAME, weight='bold')
                              if line else NAME, ref=e['ref'])
                b.dot(DOT, y - 5.5, DOT, 'thread' if line else 'line')
                if mark:
                    b.door(18 + nw + 14, y, mark['chart'], _(mark['text']),
                           CAPTION, 'thread-text' if line else 'dim')
                y += 27
            b.right = max(b.right, w)
            return b

        return need, draw

    out = Board(measure)
    root = c['root']
    out.dot(DOT_LEAD, 12, DOT_LEAD)
    w = out.person(DOT_LEAD + 18, 18, root, LEAD)
    also = people[root]['also']
    if also:
        out.text(DOT_LEAD + 18 + w + 12, 18,
                 _('also %s') % C_('person', also[0]), CAPTION, 'dim')
    grid = _flow([block(n, m) for n, m in enumerate(order)], measure, width,
                 230)
    out.place(grid, 0, 46)
    return out


# ── tree: a family that marries within itself ──────────────────────────────

def tree(c: gb.Chart, measure: Measure, width: float) -> Board:
    """People where the table puts them, spread until no two names touch.

    A tree does not reflow. On a narrow pane it is painted down, and then it
    scrolls sideways."""
    edges = gb.chart_edges(c['id'])
    books = {e['ref']['book'] for e in edges}
    home = books.pop() if len(books) == 1 else (
        gb.passage_book(c['passage']) if ';' not in c['passage'] else '')
    into = {e['child']: e for e in edges}
    nodes = c['nodes']

    says: dict[str, list[str]] = {}
    half: dict[str, float] = {}         # of everything under a name
    name: dict[str, float] = {}         # of the name alone
    for n in nodes:
        pid = n['person']
        face = LEAD if n['line'] or pid in _LEADS else NAME
        says[pid] = (_wrap(_(n['caption']), 150 if width > 800 else 110,
                           CAPTION, measure)
                     if n['caption'] else [])
        name[pid] = measure(gb.person_name(pid), face) / 2
        half[pid] = max(
            [name[pid] * 2, measure(short_ref(into[pid]['ref'], home), REF)
             if pid in into else 0.0]
            + [measure(s, CAPTION) for s in says[pid]]) / 2

    levels: dict[int, list[gb.Node]] = {}
    for n in sorted(nodes, key=lambda n: n['x']):
        levels.setdefault(n['row'], []).append(n)
    wed = [m for m in gb.document()['marriages']
           if m['a'] in half and m['b'] in half]
    row_of = {n['person']: n['row'] for n in nodes}
    x_of = {n['person']: n['x'] for n in nodes}

    # (left, right, the least room between them)
    pairs: list[tuple[str, str, float]] = []

    def keep(a: str, b: str, need: float) -> None:
        if x_of[a] != x_of[b]:
            pairs.append((a, b, need) if x_of[a] < x_of[b] else (b, a, need))

    # Neighbours in a generation, and a dotted line between the married.
    couples = {frozenset((m['a'], m['b'])) for m in wed}
    for level in levels.values():
        for m, n in zip(level, level[1:]):
            a, b = m['person'], n['person']
            keep(a, b, half[a] + half[b]
                 + (44 if frozenset((a, b)) in couples else 14))
    for a, b in ((m['a'], m['b']) for m in wed):
        if row_of[a] != row_of[b]:
            keep(a, b, name[a if row_of[a] > row_of[b] else b] + 40)
    # Two families side by side: their bars must not touch, or one man's sons
    # would hang from another. And a long trunk stays clear of the names in
    # the generation it passes.
    house: dict[tuple[int, str], list[str]] = {}
    for e in edges:
        a, k = e['parent'], e['child']
        house.setdefault((row_of[k], a), [a]).append(k)
        for n in nodes:
            if row_of[a] < n['row'] < row_of[k]:
                keep(a, n['person'], half[n['person']] + 8)
    spans = sorted((row, min(who, key=x_of.__getitem__),
                    max(who, key=x_of.__getitem__))
                   for (row, _a), who in house.items())
    for row in levels:
        line = sorted((s[1:] for s in spans if s[0] == row),
                      key=lambda s: x_of[s[0]])
        for (_l, right), (left, _r) in zip(line, line[1:]):
            keep(right, left, 24)

    grow = max([1.0, min(1.15, width / 880)]
               + [need / (x_of[b] - x_of[a]) for a, b, need in pairs])
    # The same places drawn up as close as the names allow. Both keep every
    # name clear of the next, and so does any mix of the two.
    close: dict[float, float] = {}
    for x in sorted({n['x'] for n in nodes}):
        close[x] = max([max(close.values(), default=0.0)]
                       + [half[n['person']] for n in nodes if n['x'] == x]
                       + [close[x_of[a]] + need for a, b, need in pairs
                          if x_of[b] == x])

    def spread(t: float) -> dict[str, float]:
        at = {n['person']: n['x'] * grow * (1 - t) + close[n['x']] * t
              for n in nodes}
        shift = min(at[p] - half[p] for p in at)
        return {p: x - shift for p, x in at.items()}

    def across(at: dict[str, float]) -> float:
        return max(at[p] + half[p] for p in at)

    open_, shut = across(spread(0)), across(spread(1))
    t = ((open_ - width) / (open_ - shut) if open_ > shut else 0.0)
    at_x = spread(min(1.0, max(0.0, t)))

    out = Board(measure)
    at_y: dict[str, float] = {}
    low: dict[str, float] = {}
    y = 16.0
    for row in sorted(levels):
        for n in levels[row]:
            pid = n['person']
            face = LEAD if n['line'] or pid in _LEADS else NAME
            at_y[pid] = y
            ref = into[pid]['ref'] if pid in into else None
            out.person(at_x[pid], y, pid, face, anchor='middle', ref=ref)
            under = y
            if ref:
                under += 17
                out.verse(at_x[pid], under, ref, home, 'middle')
            for said in says[pid]:
                under += 17
                out.text(at_x[pid], under, said, CAPTION, 'dim', 'middle')
            low[pid] = under + 7
        y = max(low[n['person']] for n in levels[row]) + 44

    gold = {n['person'] for n in nodes if n['line']}
    # One trunk and one bar to a family, each drawn once; then the gold,
    # over the part it shares.
    families: dict[tuple[str, float], list[str]] = {}
    for e in edges:
        k = e['child']
        families.setdefault((e['parent'], at_y[k] - 32), []).append(k)
    for (a, bar), kids in families.items():
        xs = [at_x[a], *(at_x[k] for k in kids)]
        out.line([(at_x[a], low[a]), (at_x[a], bar)])
        if min(xs) < max(xs):
            out.line([(min(xs), bar), (max(xs), bar)])
        for k in kids:
            out.line([(at_x[k], bar), (at_x[k], at_y[k] - 19)])
    for (a, bar), kids in families.items():
        for k in kids:
            if a in gold and k in gold:
                out.line([(at_x[a], low[a]), (at_x[a], bar), (at_x[k], bar),
                          (at_x[k], at_y[k] - 19)], 'thread', 2.4)

    for a, k in ((m['a'], m['b']) for m in wed):
        if at_x[a] > at_x[k] and row_of[a] == row_of[k] \
                or row_of[a] > row_of[k]:
            a, k = k, a
        if row_of[a] == row_of[k]:
            between = any(at_x[a] < at_x[n['person']] < at_x[k]
                          for n in levels[row_of[a]])
            if between:
                deep = max(low[n['person']] for n in levels[row_of[a]]) + 12
                out.line([(at_x[a], low[a] + 2), (at_x[a], deep),
                          (at_x[k], deep), (at_x[k], low[k] + 2)],
                         'omit', 2.0, DOTS)
            else:
                out.line([(at_x[a] + name[a] + 8, at_y[a] - 5),
                          (at_x[k] - name[k] - 8, at_y[a] - 5)],
                         'omit', 2.0, DOTS)
        else:
            side = 1 if at_x[k] > at_x[a] else -1
            x0, y0 = at_x[a] + side * 12, low[a] + 2
            x1, y1 = at_x[k] - side * (name[k] + 8), at_y[k] - 5
            out.curve([(x0, y0), (x0, y0 + (y1 - y0) * 0.7),
                       (x1 - side * (x1 - x0) * side * 0.5, y1), (x1, y1)],
                      'omit', 2.0, DOTS)
    if wed:
        y = out.bottom + 26
        out.line([(0, y - 4), (30, y - 4)], 'omit', 2.0, DOTS)
        out.text(38, y, _('married'), CAPTION, 'dim')
    return out


# ── lifespan: who lived at the same time ───────────────────────────────────

def lifespan(c: gb.Chart, measure: Measure, width: float,
             tradition: str) -> tuple[Board, list[str]]:
    """One bar per life on a shared axis of years.

    The only chart here that shows what a list cannot: who was alive at the
    same time as whom. Every figure is arithmetic on the verses, and the chart
    names the text it reckons by, because the Hebrew and the Greek give
    different numbers."""
    trad = tradition or 'mt'
    rows = gb.lifespans(c['id'], trad)
    from_flood = c['axis'] == 'flood'
    out = Board(measure)
    x = 0.0
    for key, label in gb.traditions():
        cw = measure(label, CHIP) + 24
        out.prims.append(Prim('chip', 'chip-on' if key == trad else 'chip-off',
                              x=x, y=0, w=cw, h=24, r=12, text=label,
                              face=CHIP))
        out.hits.append(Hit(x, 0, cw, 24, 'tradition', key, label))
        x += cw + 8

    # (person, birth, life, whether this is the second reckoning)
    bars: list[tuple[gb.Lifespan, int, bool]] = []
    year = -98 if from_flood else 0      # Shem was 100 two years after it
    for ls in rows:
        bars.append((ls, year, False))
        year += ls['begat']
    if from_flood:
        terah = next(b for ls, b, _s in bars if ls['person'] == 'terah')
        # Genesis 11:26 against 12:4 and Acts 7:4: Terah at 70, or at 130.
        bars.append((rows[-1], terah + 130, True))
        flood = 0
    else:
        flood = bars[-1][1] + 600        # Genesis 7:6

    first = min(b for _l, b, _s in bars)
    last = max(b + ls['total'] for ls, b, _s in bars)
    gutter = max(measure(gb.person_name(ls['person']), NAME)
                 for ls, _b, _s in bars) + 14
    tail = max(measure(str(ls['total']), FIGURE) for ls, _b, _s in bars) + 8
    wide = max(460.0, min(width, 860.0))
    scale = (wide - gutter - tail) / (last - first)

    def at(v: float) -> float:
        return gutter + (v - first) * scale

    top = 68.0
    pitch = 28.0
    bottom = top + pitch * len(bars)
    # As many years marked as there is room to print.
    step = next(s for s in (100, 200, 500, 1000)
                if s * scale > measure('0000', FIGURE) + 12)
    v = -(-first // step) * step
    while v <= last:
        out.line([(at(v), top - 6), (at(v), bottom)], 'rule', 1.0)
        out.text(at(v), bottom + 15, str(v), FIGURE, 'dim', 'middle')
        v += step
    out.text(gutter, bottom + 33, _('years from the flood') if from_flood
             else _('years from Adam'), CAPTION, 'dim')

    # The flood has a row of its own above the bars.
    seven: gb.Ref = {'book': 'Genesis', 'chapter': 7, 'verse': 6}
    out.line([(at(flood), top - 12), (at(flood), bottom)], 'omit', 2.0, DOTS)
    head = _('the flood')
    vw = measure(short_ref(seven, 'Genesis'), REF)
    hw = measure(head, CAPTION)
    hx = min(at(flood) - hw / 2, wide - hw - 8 - vw)
    out.text(hx, top - 18, head, CAPTION, 'omit-text')
    out.verse(hx + hw + 8, top - 18, seven, 'Genesis')

    alt = [_('Reckoned under the %s.') % dict(gb.traditions())[trad]]
    thread: list[tuple[float, float]] = []
    for i, (ls, born, second) in enumerate(bars):
        pid = ls['person']
        y = top + i * pitch
        out.person(0, y + 15, pid, NAME, ref=ls['ref'])
        died = born + ls['total']
        role = ('life-open' if second else
                'hatch-life' if pid == 'enoch' else 'life')
        out.rect(at(born), y + 3, at(died) - at(born), 14, role, 3)
        out.hits.append(Hit(at(born), y, at(died) - at(born), pitch - 4,
                            'verse', _ref_payload(ls['death_ref']),
                            gb.ref_label(ls['death_ref'])))
        nx = at(died) + 6
        if nx - 3 < at(flood) < nx + tail:
            nx = at(flood) + 6
        out.text(nx, y + 14, str(ls['total']), FIGURE, 'dim')
        if not second:
            thread.append((at(born), y + 10))
        alt.append(_('%(who)s: born in year %(b)d, lived %(t)d years, died in '
                     'year %(d)d (%(ref)s)') % {
            'who': gb.person_name(pid), 'b': born, 't': ls['total'],
            'd': died, 'ref': gb.ref_label(ls['ref'])})
    # Down from each birth to the next: the line of descent itself.
    for (ax, ay), (bx, by) in zip(thread, thread[1:]):
        out.line([(bx, ay), (bx, by)], 'thread', 2.0)
        out.dot(bx, ay, 3.0)
    out.dot(*thread[0], 3.0)

    foot: list[str] = []
    if from_flood:
        foot.append(_('Abraham is drawn twice: born when Terah was 70, and, '
                      'in outline, when he was 130.'))
    else:
        died = next(b + ls['total'] for ls, b, _s in bars
                    if ls['person'] == 'methuselah')
        foot.append(_('Methuselah dies in the year of the flood.')
                    if died == flood else
                    ngettext('By these numbers Methuselah dies %d year after '
                             'the flood. The chart leaves them as they stand.',
                             'By these numbers Methuselah dies %d years after '
                             'the flood. The chart leaves them as they stand.',
                             died - flood) % (died - flood))
        foot.append(_('Enoch’s bar is hatched: “he was not; for God took '
                      'him.”'))
    y = bottom + 58
    for said in foot:
        y = out.lines(0, y, said, wide, NOTE, 'ink-soft') + 20
    return out, alt + foot


# ── witnesses: two lists of one descent ────────────────────────────────────

def witnesses(c: gb.Chart, measure: Measure,
              width: float) -> tuple[Board, list[str]]:
    """The two lists as one line that parts and meets.

    Both are shown as their writers give them and neither is corrected. Where
    they part, every name is printed on its own side; where they share a man
    but not his father, the chart says so and stops. The old answers stand
    below the drawing, each with its author, never on it."""
    left, right = gb.chart(c['left']), gb.chart(c['right'])
    assert left is not None and right is not None
    lrows = [r for col in gb.column_rows(left) for r in col]
    rrows = [r for col in gb.column_rows(right) for r in col]
    lseq, rseq = [p for p, _e in lrows], [p for p, _e in rrows]
    lkind = {p: e for p, e in lrows}
    rkind = {p: e for p, e in rrows}
    shared = [p for p in lseq if p in rseq]

    wide = max(520.0, min(width, 820.0))
    mid = wide / 2
    bulge = min(120.0, wide * 0.15)
    room = mid - bulge - 22
    out = Board(measure)
    out.text(0, 14, _(left['title']), HEAD)
    out.text(wide, 14, _(right['title']), HEAD, anchor='end')
    for x, text, anchor in ((0.0, c['passage'], 'start'),
                            (wide, c['passage_b'], 'end')):
        at, w = out.text(x, 34, _(text), REF, 'link', anchor)
        first = gb.parse_ref(text.split('–')[0])
        assert first is not None
        out._link(at, 34, w, REF, 'verse', _ref_payload(first), _(text))
    y = 62.0

    def names(ids: list[str]) -> str:
        return ', '.join(gb.person_name(p) for p in ids)

    def side(own: gb.Chart, y0: float, ids: list[str]) -> float:
        """One writer's own names, in his order, wrapped down his side. The
        block opens his chart."""
        x, anchor = (0.0, 'start') if own is left else (wide, 'end')
        n = len(ids) - ('god' in ids)
        out.text(x, y0, ngettext('%d name', '%d names', n) % n, SUB, 'dim',
                 anchor)
        low = out.lines(x, y0 + 20, names(ids), room, NOTE, 'ink-soft',
                        anchor)
        out.hits.append(Hit(0 if own is left else wide - room, y0 - 14, room,
                            low - y0 + 20, 'chart', own['id'],
                            _(own['title'])))
        return low

    alt: list[str] = []
    before = rseq[:rseq.index(shared[0])]
    end = side(right, y + 8, before)
    down = end + 34
    out.curve([(mid + bulge, y), (mid + bulge, (y + down) / 2),
               (mid, (y + down) / 2), (mid, down)], 'thread', 2.4)
    y = down

    def meet(pid: str, y: float) -> float:
        """A man both writers name, and what each says of the step to him."""
        out.dot(mid, y, DOT_LEAD)
        out.person(mid + 14, y + 6, pid, LEAD)
        le, re_ = lkind[pid], rkind[pid]
        if le is None or re_ is None:
            return y
        if le['kind'] == re_['kind'] == 'son':
            if le['parent'] != re_['parent']:
                out.text(mid + 14, y + 24, _('one man, two fathers'), CAPTION,
                         'omit-text')
                alt.append('%s: %s. %s; %s' % (
                    gb.person_name(pid), _('one man, two fathers'),
                    gb.person_name(le['parent']),
                    gb.person_name(re_['parent'])))
            return y
        out.text(mid - 14, y + 24, _('born of Mary'), CAPTION, 'omit-text',
                 'end')
        out.text(mid + 14, y + 24, _('as was supposed'), CAPTION, 'omit-text')
        return y

    meet(shared[0], y)
    i = 0
    while i + 1 < len(shared):
        a, b = shared[i], shared[i + 1]
        ls = lseq[lseq.index(a) + 1:lseq.index(b)]
        rs = rseq[rseq.index(a) + 1:rseq.index(b)]
        if not ls and not rs:
            # As far as the two run on together.
            j = i + 1
            while j + 1 < len(shared) \
                    and lseq.index(shared[j + 1]) == lseq.index(shared[j]) + 1 \
                    and rseq.index(shared[j + 1]) == rseq.index(shared[j]) + 1:
                j += 1
            same = shared[i + 1:j]
            down = y + 62
            if same:
                out.text(mid + 18, y + 40,
                         ngettext('%d name in common', '%d names in common',
                                  len(same)) % len(same), SUB, 'agree-text')
                down = out.lines(mid + 18, y + 60, names(same), mid - 18,
                                 NOTE, 'ink-soft') + 34
            out.line([(mid, y), (mid, down)], 'thread', 2.4)
            y = meet(shared[j], down)
            i = j
            continue
        if ls == ['mary']:
            down = y + 74
            out.line([(mid, y), (mid, down)], 'omit', 2.0, DOTS)
            y = meet(b, down)
            i += 1
            continue
        top = y + 44
        low = max(side(left, top, ls), side(right, top, rs))
        down = max(low + 34, y + 150)
        for s in (-1, 1):
            x = mid + s * bulge
            out.curve([(mid, y), (mid, y + 34), (x, y + 24), (x, y + 62)],
                      'thread', 2.4)
            out.line([(x, y + 62), (x, down - 62)], 'thread', 2.4)
            out.curve([(x, down - 62), (x, down - 24), (mid, down - 34),
                       (mid, down)], 'thread', 2.4)
        out.lines(mid, (y + down) / 2 - 2, _('no name in common'),
                  2 * bulge - 24, CAPTION, 'omit-text', 'middle')
        alt.append('%s–%s: %s' % (gb.person_name(a), gb.person_name(b),
                                  _('no name in common')))
        y = meet(b, down)
        i += 1
    alt.insert(0, _('%(a)s and %(b)s trace the same descent and agree at '
                    '%(n)d names: %(who)s. Everywhere else they differ, and '
                    'this chart does not resolve the difference.') % {
        'a': _(left['passage']), 'b': _(right['passage']), 'n': len(shared),
        'who': names(shared)})
    out.right = max(out.right, wide)
    return out, alt


# ── the map of the whole line ──────────────────────────────────────────────

def _stops() -> list[tuple[str, list[str], str]]:
    """`(person, families that leave the line there, the chart of the stretch
    after)`, from Adam to David."""
    return [('adam', ['cain'], 'gen5'), ('noah', ['nations'], 'gen11'),
            ('abraham', ['terah'], ''),
            ('jacob', ['house_jacob', 'levi'], 'ruth'),
            ('david', ['david'], '')]


def whole(measure: Measure, width: float) -> Board:
    """One line from Adam to Jesus and the families that leave it. Every name
    on it opens a page; it is the book's contents, drawn."""
    return (_whole_across if width >= 700 else _whole_down)(measure, width)


def _title(cid: str) -> str:
    c = gb.chart(cid)
    assert c is not None
    return _(c['title'])


def _passage(cid: str) -> str:
    c = gb.chart(cid)
    assert c is not None
    return gb.passages(c)


def _whole_across(measure: Measure, width: float) -> Board:
    out = Board(measure)
    title = replace(HEAD, size=15.5)
    wide = min(width, 940.0)
    stops = _stops()

    def label_w(cid: str) -> float:
        return max(measure(_title(cid), title), measure(_passage(cid), REF))

    # Each stretch is as long as what has to stand over it or under it.
    def named(pid: str) -> float:
        return measure(gb.person_name(pid), LEAD)

    need = []
    for (pid, off, after), (nxt, noff, _n) in zip(stops, stops[1:]):
        gap = [(named(pid) + named(nxt)) / 2 + 14, label_w(off[0]) + 22]
        if after:
            gap.append(measure(_passage(after), REF) + 44)
        if len(noff) > 1 or nxt == 'david':
            gap.append(label_w(noff[-1]) + (30 if nxt == 'david' else 0))
        need.append(max(gap))
    kings, nathan = _('Solomon and the kings'), gb.person_name('nathan')
    loop1 = max(measure(kings, CAPTION), measure(nathan, CAPTION), 70) + 34
    loop2 = max(measure(_title('matthew'), CAPTION),
                measure(_title('luke'), CAPTION), 70) + 20
    x0 = max(DOT_LEAD, named('adam') / 2)
    total = x0 + sum(need) + loop1 + loop2 + named('jesus') / 2
    spare = max(0.0, wide - total) / 6
    y = 118.0

    xs = [x0]
    for n in need:
        xs.append(xs[-1] + n + spare)
    david = xs[-1]
    zer = david + loop1 + spare
    end = zer + loop2 + spare
    out.line([(x0, y), (david, y)], 'thread', 3.0)
    for (pid, off, after), x, nx in zip(stops, xs, [*xs[1:], david]):
        for n, cid in enumerate(off):
            up = n == 0 and pid != 'david'
            s = -1 if up else 1
            t = 1 if up else -1
            out.curve([(x, y), (x, y + 40 * s), (x + 18 * t, y + 56 * s),
                       (x + 40 * t, y + 58 * s)], 'line', 1.6)
            tx, anchor = (x, 'start') if up else (x + 4, 'end')
            ty = y - 88 if up else y + 80
            out.door(tx, ty, cid, _title(cid), title, 'ink', anchor)
            out.door(tx, ty + 17, cid, _passage(cid), REF, 'dim', anchor)
        if after:
            out.door((x + nx) / 2, y - 11, after, _passage(after), REF, 'dim',
                     'middle')
    for a, b, high, top, low in ((david, zer, 44, ('kings', kings),
                                  ('luke', nathan)),
                                 (zer, end, 36,
                                  ('matthew', _title('matthew')),
                                  ('luke', _title('luke')))):
        m = (a + b) / 2
        for s, (cid, said) in ((-1, top), (1, low)):
            h = y + high * s
            out.curve([(a, y), (a + (m - a) * 0.55, y),
                       (a + (m - a) * 0.45, h), (m, h)], 'thread', 3.0)
            out.curve([(m, h), (b - (b - m) * 0.45, h),
                       (b - (b - m) * 0.55, y), (b, y)], 'thread', 3.0)
            out.door(m, h + (-10 if s < 0 else 20), cid, said, CAPTION, 'dim',
                     'middle')
    out.line([(zer, y + 8), (zer, y + 74)], 'line', 1.6, DOTS)
    out.text(zer, y + 92, '%s, %s' % (gb.person_name('shealtiel'),
                                      gb.person_name('zerubbabel')),
             replace(NAME, size=15), anchor='middle')
    out.door(zer, y + 110, 'witnesses', _title('witnesses'), CAPTION, 'dim',
             'middle')
    for (pid, _o, _a), x in zip(stops, xs):
        big = pid in ('adam', 'abraham', 'david')
        out.dot(x, y, 7 if big else 5)
        out.person(x if pid not in ('jacob', 'david') else x - 6, y + 27, pid,
                   LEAD if big else NAME, anchor='middle' if pid not in
                   ('jacob', 'david') else 'end')
    out.dot(zer, y, 5)
    out.dot(end, y, 7)
    out.person(end + named('jesus') / 2 - 6, y + 27, 'jesus', LEAD,
               anchor='middle')
    return out


def _whole_down(measure: Measure, width: float) -> Board:
    out = Board(measure)
    title = replace(HEAD, size=15.5)
    x = 16.0
    tx = 40.0
    y = 14.0
    start = y

    def door(cid: str, y: float, role: str) -> None:
        w = out.door(tx + 28, y + 5, cid, _title(cid), title, role)
        if tx + 28 + w + 12 + measure(_passage(cid), REF) <= width:
            out.door(tx + 28 + w + 12, y + 5, cid, _passage(cid), REF, 'dim')

    marks: list[tuple[str, float]] = []
    for pid, off, after in _stops():
        marks.append((pid, y))
        y += 30
        for cid in off:
            out.curve([(x, y - 22), (x, y - 4), (x + 14, y), (tx + 18, y)],
                      'line', 1.6)
            door(cid, y, 'ink')
            y += 28
        if after:
            out.line([(x, y), (tx + 18, y)], 'thread', 1.6)
            door(after, y, 'ink')
            y += 28
        y += 10
    out.line([(x, start), (x, marks[-1][1])], 'thread', 3.0)
    top = marks[-1][1]
    for cids, after in ((('kings',), 'zerubbabel'),
                        (('matthew', 'luke', 'witnesses'), 'jesus')):
        for cid in cids:
            door(cid, y, 'ink')
            y += 28
        y += 10
        for bow in (-9.0, 9.0):
            m = (top + y) / 2
            out.curve([(x, top), (x, top + 14), (x + bow, top + 10),
                       (x + bow, m)], 'thread', 3.0)
            out.curve([(x + bow, m), (x + bow, y - 10), (x, y - 14),
                       (x, y)], 'thread', 3.0)
        marks.append((after, y))
        top = y
        y += 34
    for pid, my in marks:
        big = pid in ('adam', 'abraham', 'david', 'jesus')
        out.dot(x, my, 7 if big else 5)
        out.person(tx, my + 6, pid, LEAD if big else NAME)
    return out


# ── entry point ────────────────────────────────────────────────────────────

def build(cid: str, measure: Measure = estimate, width: float = 760,
          tradition: str = '') -> Plate:
    """The plate for a chart, whichever structure it declares."""
    c = gb.chart(cid)
    if c is None:
        return Plate(width, 0)
    edges = gb.chart_edges(cid)
    if c['structure'] == 'columns':
        first = gb.column_rows(c)
        beside = gb.chart_edges(c['beside']) if c['beside'] else []
        return columns(c, measure, width).plate(
            c, _say([e for col in first for _p, e in col if e] + beside))
    if c['structure'] == 'outline':
        return _flow(_outlines(c, measure), measure, width, 290).plate(
            c, _say(edges))
    if c['structure'] == 'household':
        return household(c, measure, width).plate(c, _say(edges))
    if c['structure'] == 'tree':
        wed = [_('%(a)s and %(b)s married (%(ref)s)') % {
            'a': gb.person_name(m['a']), 'b': gb.person_name(m['b']),
            'ref': gb.ref_label(m['ref'])}
            for m in gb.document()['marriages']
            if {m['a'], m['b']} <= {n['person'] for n in c['nodes']}]
        return tree(c, measure, width).plate(c, _say(edges) + wed)
    if c['structure'] == 'lifespan':
        board, alt = lifespan(c, measure, width, tradition)
        return board.plate(c, alt)
    if c['structure'] == 'map':
        return whole(measure, width).plate(
            c, ['%s, %s' % (_title(x['id']), gb.passages(x))
                for x in gb.charts()
                if x['page'] and x['structure'] != 'map'])
    board, alt = witnesses(c, measure, width)
    return board.plate(c, alt)
