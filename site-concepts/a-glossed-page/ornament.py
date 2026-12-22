#!/usr/bin/env python3
"""Draw Concept A's ornament into ornament/*.svg.

One vocabulary, taken from the illuminated S of the wordmark: a tapering
stem, scrolls that leave it and coil inward, a trefoil, a curled leaf and
round ball ends. The lozenge between two points is the app's own headpiece
(today_page.py, _draw_headpiece).

Each piece is written twice. The .svg files are masks for a page without
scripts. ornament.js holds the same strokes as a plant grows them: each with
the moment, in units of stem, at which it starts and ends. living.js grows
the vine from that and gilds it."""

import json
import re
from itertools import pairwise
from math import acos, atan2, cos, hypot, pi, sin
from pathlib import Path

OUT = Path(__file__).parent / 'ornament'


def smooth(pts):
    """A closed outline through the midpoints of `pts`."""
    n = len(pts)
    mid = [((pts[i][0] + pts[(i + 1) % n][0]) / 2, (pts[i][1] + pts[(i + 1) % n][1]) / 2) for i in range(n)]
    d = f'M{mid[-1][0]:.1f} {mid[-1][1]:.1f}'
    for p, m in zip(pts, mid, strict=True):
        d += f'Q{p[0]:.1f} {p[1]:.1f} {m[0]:.1f} {m[1]:.1f}'
    return d + 'Z'


GROWN = {}


def lengths(pts):
    """How far along `pts` each point is."""
    out = [0.0]
    for (ax, ay), (bx, by) in pairwise(pts):
        out.append(out[-1] + hypot(bx - ax, by - ay))
    return out


class Piece:
    def __init__(self, w, h):
        self.w, self.h, self.body, self.live = w, h, [], []

    def grow(self, kind, at, end, *rest):
        self.live.append([kind, round(at, 1), round(end, 1), *[round(v, 2) for v in rest]])

    def path(self, d, extra=''):
        self.body.append(f'<path d="{d}"{extra}/>')

    def ball(self, x, y, r, at=0.0, live=True):
        if live:
            self.grow('b', at, at + 5, x, y, r)
        self.body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}"/>')

    def stroke(self, pts, w0, w1, swell=0.0, at=0.0, live=True):
        """A pen stroke along `pts`, w0 wide at the start and w1 at the end."""
        if live:
            self.grow('s', at, at + lengths(pts)[-1], w0, w1, swell)
            self.live[-1].append([round(v, 1) for p in pts for v in p])
        left, right, n = [], [], len(pts) - 1
        for i, (x, y) in enumerate(pts):
            (ax, ay), (bx, by) = pts[max(0, i - 1)], pts[min(n, i + 1)]
            k = hypot(bx - ax, by - ay) or 1
            t = i / n
            h = (w0 + (w1 - w0) * t + swell * sin(pi * t)) / 2
            nx, ny = -(by - ay) / k * h, (bx - ax) / k * h
            left.append((x + nx, y + ny))
            right.append((x - nx, y - ny))
        self.path(smooth(left + right[::-1]))

    def curl(self, x, y, a, size, turn, w0=1.4, w1=2.6, ball=1.0, at=0.0):
        """The S's curled leaf: it leaves the stem thin at angle `a`, fills,
        and rolls over to a ball. `turn` is +1 or -1."""
        pts, n = [(x, y)], 22
        for i in range(n):
            t = i / n
            a += turn * (0.5 + 4.6 * t * t) / n * 1.55
            x, y = x + cos(a) * size / n, y + sin(a) * size / n
            pts.append((x, y))
        s = size / 18
        self.stroke(pts, w0 * s ** .5, w1 * s, 1.5 * s, live=False)
        bx, by = x + sin(a) * -turn * .5 * s, y + cos(a) * turn * .5 * s
        self.ball(bx, by, 1.95 * s * ball, live=False)
        self.grow('c', at, at + size * 2.2, w0 * s ** .5, w1 * s, 1.5 * s, bx, by, 1.95 * s * ball)
        self.live[-1].append([round(v, 1) for p in pts for v in p])

    def trefoil(self, x, y, a, s, at=0.0):
        """The S's trefoil, standing on (x, y) and pointing along `a`, with
        a vein cut in each lobe."""
        self.grow('t', at, at + 34, x, y, a, s)
        ca, sa = cos(a), sin(a)

        def at(u, v):   # u along, v across
            return f'{x + (u * ca - v * sa) * s:.1f} {y + (u * sa + v * ca) * s:.1f}'

        def side(k):
            return (f'M{at(0, .55 * k)}C{at(1.2, .7 * k)} {at(1.0, 1.7 * k)} {at(1.1, 3 * k)}'
                    f'C{at(1.2, 5.1 * k)} {at(3.4, 6.7 * k)} {at(5.3, 6.2 * k)}'
                    f'C{at(7.4, 5.6 * k)} {at(7.1, 2.8 * k)} {at(6.1, 1.5 * k)}L{at(5, 0)}L{at(0, 0)}Z'
                    f'M{at(3.0, 1.7 * k)}Q{at(4.7, 3.2 * k)} {at(4.7, 4.9 * k)}Q{at(3.6, 3.6 * k)} {at(3.0, 1.7 * k)}Z')
        top = (f'M{at(4.2, 0)}L{at(5.9, 1.5)}C{at(7.3, 3.1)} {at(9.4, 2.9)} {at(10.6, 1.6)}Q{at(11.8, .7)} {at(12.8, 0)}'
               f'Q{at(11.8, -.7)} {at(10.6, -1.6)}C{at(9.4, -2.9)} {at(7.3, -3.1)} {at(5.9, -1.5)}Z'
               f'M{at(6.4, 0)}Q{at(8.4, .55)} {at(10.4, 0)}Q{at(8.4, -.55)} {at(6.4, 0)}Z')
        self.path(side(1) + side(-1) + top, ' fill-rule="evenodd"')

    def lozenge(self, x, y, r, at=0.0):
        self.grow('l', at, at + 12, x, y, r)
        self.path(f'M{x} {y - r}L{x + r} {y}L{x} {y + r}L{x - r} {y}Z')

    def scroll(self, cx, cy, r, a0, turn, w, end, leaf=True, at=0.0):
        """The branch that stays with its circle and coils inward, throwing
        one leaf into the hollow outside it and one into its own."""
        n, turns = 48, 1.18
        pts = []
        for i in range(n + 1):
            t = i / n
            a = a0 + turn * t * turns * 2 * pi
            q = r * (1 - .66 * t ** 1.05)
            pts.append((cx + cos(a) * q, cy + sin(a) * q))
        self.stroke(pts, w * .8, w * .55, w * .5, at=at)
        far = lengths(pts)

        def heading(i):
            (ax, ay), (bx, by) = pts[max(0, i - 1)], pts[min(n, i + 1)]
            return atan2(by - ay, bx - ax)
        if end == 'trefoil':
            self.trefoil(*pts[-3], heading(n) + turn * .75, r * .078, at + far[-4])
        else:
            self.ball(*pts[-1], r * .13, at + far[-1])
            self.curl(*pts[n - 6], heading(n - 6) - turn * .9, r * .34, -turn, w * .5, w * .9, .8, at + far[n - 6])
        i = int(n * .40)
        self.curl(*pts[i], heading(i) + turn * .45, r * .66, turn, w * .7, w * 1.35, .9, at + far[i])
        if leaf:
            i = int(n * .17)
            self.curl(*pts[i], heading(i) - turn * .55, r * .8, -turn, w * .7, w * 1.5, .9, at + far[i])

    def vine(self, x, y, radii, w0, w1, tail=0, up=True, open_=1.2, last_leaf=True, lead=(), at=0.0):
        """One stem, over one circle and under the next, crossing between
        them on the slant; each circle carries on into a scroll."""
        n, line, scrolls, shoulders = len(radii), list(lead), [], []
        cx = x + radii[0]
        entry = pi
        for i, r in enumerate(radii):
            turn = 1 if up else -1
            last = i == n - 1
            nxt = radii[i + 1] if not last else r * .75
            d = open_ * (r + nxt)
            alpha = acos((r + nxt) / d)
            a, b = turn * entry, turn * (2 * pi - alpha) if turn > 0 else alpha
            if turn < 0:
                a = entry
            line += [(cx + r * cos(a + (b - a) * k / 16), y + r * sin(a + (b - a) * k / 16)) for k in range(17)]
            scrolls.append((cx, y, r, b, turn, w0 + (w1 - w0) * i / max(1, n - 1), 'trefoil' if i % 2 == 0 and r > 10 else 'ball', last_leaf or not last, len(line) - 1))
            # The leaf on the shoulder of the curve, thrown outward.
            c = b - turn * .55
            shoulders.append((cx + r * cos(c), y + r * sin(c), c + turn * pi / 2 - turn * .5, r * .82, -turn, w0 * .7, w0 * 1.35 * (r / radii[0]) ** .5, .9, len(line) - 4))
            up = not up
            entry = pi + alpha if up else pi - alpha
            cx += d
        if tail:
            # The stem runs out along the line in one last lazy wave.
            (ax, ay), (bx, by) = line[-2], line[-1]
            a = atan2(by - ay, bx - ax)
            px, py = bx, by
            for k in range(1, 61):
                t = k / 60
                want = max(-.9, min(.9, (y - py) / 9)) * min(1, t * 5)
                a += (want - a) * .16
                px, py = px + cos(a) * tail / 60, py + sin(a) * tail / 60
                line.append((px, py))
            self.ball(px, py, 1.7, at + lengths(line)[-1])
        far = lengths(line)
        for q in shoulders:
            self.curl(*q[:8], at=at + far[q[8]])
        self.stroke(line, w0, w1 * (.55 if tail else 1), w0 * .25, at=at)
        for q in scrolls:
            self.scroll(*q[:7], leaf=q[7], at=at + far[q[8]])

    def save(self, name, mirror=False, box=None, placed=None):
        placed = placed or ([[1, 0, 0, 1, self.w / 2, 0], [-1, 0, 0, 1, self.w / 2, 0]] if mirror else [[1, 0, 0, 1, 0, 0]])
        GROWN[name] = {'w': self.w, 'h': self.h, 'end': max(i[2] for i in self.live), 'at': placed, 'i': self.live}
        body = ''.join(self.body)
        if mirror:   # drawn to the right of x=0, then again to the left
            body = f'<g transform="translate({self.w / 2})"><g id="r">{body}</g><use href="#r" transform="scale(-1 1)"/></g>'
        box = box or f'0 0 {self.w} {self.h}'
        OUT.mkdir(exist_ok=True)
        (OUT / f'{name}.svg').write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">{body}</svg>\n', encoding='utf-8')


def headpiece(name, width, radii, tail):
    p = Piece(width, 84)
    p.trefoil(0, 47, -pi / 2, 2.35, 14)
    p.stroke([(0, 64), (0, 54), (0, 44)], 1.6, 3.0)
    p.lozenge(0, 72, 4)
    p.curl(3, 63, -.5, 14, -1, 1.2, 2.2, at=6)
    p.vine(18, 42, radii, 2.7, 1.5, tail, lead=[(0, 62), (5, 63), (10, 61), (14.5, 56), (17, 50)])
    p.save(name, mirror=True)


def tailpiece():
    p = Piece(320, 104)
    p.trefoil(0, 35, -pi / 2, 2.2, 46)
    p.stroke([(0, 82), (0, 68), (0, 50), (0, 32)], 3.0, 1.8)
    p.lozenge(0, 91, 4)
    p.ball(0, 100, 1.5)
    p.curl(4, 75, .35, 24, -1, 1.4, 3.0, at=8)
    p.vine(14, 40, [23, 17, 12], 2.6, 1.5, 34, lead=[(0, 78), (5, 75), (9, 68), (12, 59), (13.6, 49)])
    p.save('tailpiece', mirror=True)


def sprig():
    """Grows out of the gold rule at a section's head."""
    p = Piece(256, 66)
    p.vine(103, 36, [23, 17.5, 12.5], 2.4, 1.4, 34, lead=[(2, 65.3), (20, 65.2), (38, 64.6), (54, 63), (69, 60.4), (82, 56.4), (92, 51), (99, 44)])
    p.curl(58, 63, -.35, 27, -1, 1.2, 2.7, at=57)
    p.curl(36, 64.6, -.3, 17, -1, 1.0, 2.0, .9, at=35)
    p.save('sprig')


def bar():
    """The stem that comes down beside the text, and its foot."""
    p = Piece(40, 224)
    p.stroke([(20, -4), (20, 50), (20, 110), (20, 170), (20, 228)], 1.5, 1.5)
    for y, k in ((20, 1), (132, -1)):
        p.curl(20, y, pi / 2 - k * .42, 25, -k, 1.3, 2.7, at=y)
        p.curl(20, y + 9, pi / 2 + k * .4, 15, k, 1.1, 2.0, at=y + 9)
        p.stroke([(20, y + 46), (20 - k * 1, y + 52), (20 - k * 4, y + 57), (20 - k * 9, y + 59)], 1.1, 1.3, at=y + 46)
        p.trefoil(20 - k * 7, y + 58.4, pi / 2 + k * 1.15, .98, y + 60)
    p.save('bar')
    p = Piece(40, 80)
    p.stroke([(20, -4), (20, 10), (20, 24), (20, 40)], 1.5, 2.2)
    for k in (1, -1):
        p.curl(20, 12, pi / 2 - k * .3, 25, -k, 1.3, 2.8, at=12)
    p.trefoil(20, 38, pi / 2, 1.8, 40)
    p.lozenge(20, 70, 3, 66)
    p.save('foot')


def initial():
    """The field of the opening initial: two vines, and room for the letter."""
    p = Piece(160, 160)
    q = Piece(0, 0)
    q.vine(0, 0, [23, 21, 18], 2.7, 1.8, open_=1.1, last_leaf=False, lead=[(-7, 9), (-5, 5), (-2, 2)])
    vine = ''.join(q.body)
    for k in (1, -1):
        p.body.append(f'<g transform="translate({80 + k * 48} 146) scale({k} 1) rotate(-90)">{vine}</g>')
    p.live = q.live
    p.save('initial', placed=[[0, -1, k, 0, 80 + k * 48, 146] for k in (1, -1)])


def small():
    p = Piece(64, 44)   # the tendril that reaches from the stem to the open tool
    p.stroke([(63.5, 40), (62, 30), (56, 23), (46, 20.5), (36, 21), (28, 22)], 1.2, 1.5)
    p.trefoil(30, 22, pi, 1.25, 40)
    p.curl(57, 24, -pi / 2 - .5, 20, 1, 1.1, 2.2, at=16)
    p.curl(45, 20.5, pi - .6, 15, -1, 1.0, 1.9, at=28)
    p.save('tendril')
    p = Piece(40, 12)
    p.lozenge(20, 6, 4)
    p.ball(11, 6, 1.4)
    p.ball(29, 6, 1.4)
    p.save('lozenge')


if __name__ == '__main__':
    headpiece('headpiece', 1120, [26, 23.5, 21, 18.5, 16, 13.5, 11], 208)
    headpiece('headpiece-narrow', 420, [26, 20, 14.5], 44)
    for draw in (tailpiece, sprig, bar, initial, small):
        draw()
    svg = (OUT.parent / 'shared' / 'img' / 'initial-s.svg').read_text(encoding='utf-8')
    GROWN['mark'] = {'box': [float(v) for v in re.search(r'viewBox="([^"]+)"', svg)[1].split()], 'd': re.search(r'<path[^>]* d="([^"]+)"', svg)[1]}
    (OUT.parent / 'ornament.js').write_text('// Written by ornament.py; do not edit.\nwindow.ORNAMENT = '
                                           + json.dumps(GROWN, separators=(',', ':')) + ';\n', encoding='utf-8')
