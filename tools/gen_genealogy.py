#!/usr/bin/env python3
"""Build the static genealogy plates, and audit the table they come from.

Follows the atlas (`tools/gen_maps.py`): geometry is computed, aesthetics are
parameters, and the build FAILS on the things a chart must never quietly get
wrong. A clean run prints zero `!` lines.

The guarantees, and why each exists:

  * **Every edge cites a verse, and the verse parses.** An uncited edge is an
    assertion, and the whole design rests on a reader being able to check any
    line against the text in front of them.
  * **Every edge's ends are people the table knows.** A typo'd id silently
    drops a generation out of a chart; the first run of this check found ten
    people who had surface names but no records.
  * **Every telescoped edge names who does list the missing names.** "Three
    generations omitted" with no cross-citation tells a reader something is
    missing and gives them no way to look.
  * **Every declared chart draws.** A chart whose chain cannot be walked
    renders as an empty box in the app with no error anywhere.
  * **No chart's text runs off its own plate, and nothing is drawn through
    it.** Measured, not eyeballed, at every width and in every language.

    ./tools/gen_genealogy.py --check          # audit only
    ./tools/gen_genealogy.py --out plates/    # audit, then write SVGs
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import genealogy_bridge as gb        # noqa: E402
import genealogy_layout as gl        # noqa: E402
import genealogy_svg as gsvg         # noqa: E402

def _linguas() -> list[str]:
    """The shipped languages, read off po/LINGUAS rather than restated here.

    A language added to LINGUAS and not to this list would be a language
    whose plates nobody audits, which is exactly the failure this file is
    supposed to make impossible."""
    path = os.path.join(ROOT, 'po', 'LINGUAS')
    with open(path, encoding='utf-8') as f:
        return [ln.strip() for ln in f
                if ln.strip() and not ln.startswith('#')]


LANGUAGES = _linguas()

_warnings: list[str] = []


def warn(msg: str) -> None:
    _warnings.append(msg)
    print('! ' + msg)


def audit() -> None:
    doc = gb.document()
    people = doc['people']

    for e in doc['edges']:
        ref = e['ref']
        where = '%s %d:%d' % (ref['book'], ref['chapter'], ref['verse'])
        for end in ('parent', 'child'):
            if e[end] not in people:
                warn('edge at %s names unknown person %r' % (where, e[end]))
        if e['mother'] and e['mother'] not in people:
            warn('edge at %s names unknown mother %r' % (where, e['mother']))
        if e['kind'] == 'descends':
            if not e['omits']:
                warn('telescoped edge at %s does not say how many it omits'
                     % where)
            if not e['cross']:
                warn('telescoped edge at %s omits %d generations and cites '
                     'nobody who names them' % (where, e['omits']))
            elif gb.parse_ref(e['cross']) is None:
                warn('telescoped edge at %s has an unparsable cross-citation '
                     '%r' % (where, e['cross']))

    # A person on no chart is not an error. Ahaziah, Joash, Amaziah and
    # Jehoiakim are exactly the men Matthew leaves out, and the table holds
    # them so a reader who double-clicks one gets told who DOES name him; Ham
    # and Japheth are Noah's other sons, cited but off the drawn line.
    # Reported as a count so a curator can watch it, never as a failure.
    drawn: set[str] = set()
    for c in doc['charts']:
        drawn |= gb.chart_people(c['id'])
    undrawn = sorted(pid for pid in people if pid not in drawn)
    if undrawn:
        print('  %d people are looked up but not drawn: %s'
              % (len(undrawn), ', '.join(undrawn[:8])
                 + ('…' if len(undrawn) > 8 else '')))

    for c in doc['charts']:
        if c['structure'] != 'map' and not gb.chart_people(c['id']):
            warn('chart %r draws nobody — its chain could not be walked'
                 % c['id'])
        for cid in filter(None, (c['beside'], *c['with_'])):
            if gb.chart(cid) is None:
                warn('chart %r names chart %r, which does not exist'
                     % (c['id'], cid))
        for mark in c['marks']:
            if gb.chart(mark['chart']) is None:
                warn('chart %r has a door to %r, which does not exist'
                     % (c['id'], mark['chart']))
        if c['structure'] == 'witnesses':
            for side in ('left', 'right'):
                if gb.chart(c[side]) is None:
                    warn('witness chart %r names %s side %r, which does not '
                         'exist' % (c['id'], side, c[side]))

    for r in doc['readings']:
        if gb.chart(r['chart']) is None:
            warn('reading %r is attached to unknown chart %r'
                 % (r['title'][:40], r['chart']))
        if not r['attribution']:
            warn('reading %r carries no attribution' % r['title'][:40])


def _kjv() -> "object | None":
    """A reader for the KJV with Apocrypha, if this machine has one.

    Optional on purpose: the audit still runs without it and says so. When it
    is there, every citation in the table gets read against the text it cites,
    which is the only check that can tell a right reference from a plausible
    one.
    """
    import shutil
    if shutil.which('diatheke') is None:
        return None
    probe = subprocess.run(['diatheke', '-b', 'KJVA', '-k', 'Genesis 5:3'],
                           capture_output=True, text=True)
    if probe.returncode or 'Seth' not in probe.stdout:
        return None

    cache: dict[str, str] = {}

    def verse(ref: str) -> str:
        if ref not in cache:
            m = re.match(r'^(.+?) (\d+):(\d+)', ref)
            if m is None:
                cache[ref] = ''
            else:
                out = subprocess.run(
                    ['diatheke', '-b', 'KJVA', '-o', '', '-k',
                     '%s %s:%s' % m.groups()],
                    capture_output=True, text=True).stdout
                cache[ref] = ' '.join(
                    re.sub(r'<[^>]*>', '', out).replace('(KJVA)', '')
                    .replace('–', '-').split())
        return cache[ref]

    return verse


def audit_citations() -> None:
    """Every edge must be named by the verse it cites.

    The rule the table follows, and the reason only one end is required: an
    edge cites **the verse where the newer name first appears**. Genesis and
    Chronicles run forwards, so that is the child's verse and the parent was
    named earlier ("Lamech begat a son" in 5:28, "he called his name Noah" in
    5:29 — the edge cites 5:29). Luke runs backwards, so it is the parent's
    verse and the child closed the verse before. Requiring both ends would
    fail 21 correct citations; requiring neither would let a typo through, and
    a wrong reference under a true statement is the failure this whole table
    is built to prevent.
    """
    verse = _kjv()
    if verse is None:
        print('  no KJVA via diatheke — citations parsed, not read')
        return

    doc = gb.document()
    people = doc['people']

    def named(pid: str, text: str) -> bool:
        p = people.get(pid)
        if p is None:
            return False
        low = text.lower()
        return any(re.search(r'(?<![a-z])' + re.escape(f.lower()) + r'(?![a-z])',
                             low)
                   for f in [p['name'], *p['also'], *p['written'].values()])

    # Each verse is a program run, so read them side by side.
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(verse, {'%s %d:%d' % (r['book'], r['chapter'],
                                            r['verse'])
                              for r in [e['ref'] for e in doc['edges']]
                              + [ls['ref'] for ls in doc['lifespans']]}))

    checked = 0
    for e in doc['edges']:
        ref = e['ref']
        where = '%s %d:%d' % (ref['book'], ref['chapter'], ref['verse'])
        text = verse(where)
        if not text:
            warn('citation %s could not be read from the KJV' % where)
            continue
        checked += 1
        if not (named(e['parent'], text) or named(e['child'], text)):
            warn('%s names neither %s nor %s' % (where, e['parent'], e['child']))
        # A mother may be "she" there, named a few verses before.
        if e['mother'] and not any(
                named(e['mother'], verse('%s %d:%d' % (
                    ref['book'], ref['chapter'], v)))
                for v in range(ref['verse'], max(0, ref['verse'] - 6), -1)):
            warn('%s does not name %s, who is hung on it' % (where, e['mother']))

    # A lifespan is a number read off a verse; if the person is not in it, the
    # number came from somewhere else.
    # The Greek's own man, Cainan, is in no verse of the KJV's Genesis.
    for ls in doc['lifespans']:
        if ls['person'] == 'cainan_lk':
            continue
        for key in ('ref', 'death_ref'):
            r = ls.get(key)
            if not r:
                continue
            where = '%s %d:%d' % (r['book'], r['chapter'], r['verse'])
            text = verse(where)
            checked += 1
            if text and not named(ls['person'], text):
                warn('%s is cited for %s, who is not named in it'
                     % (where, ls['person']))
    print('  %d citations read against the KJV' % checked)


def painter() -> "object | None":
    """`genealogy_paint`, if this machine has a font engine: the measure and
    the type the widget really uses. It needs no display.

    The layout's own `estimate` is not an upper bound on Pango, so without it
    a clean run proves less, and the audit says so."""
    try:
        import genealogy_paint
    except (ImportError, ValueError):
        return None
    return genealogy_paint


#: The widths the reader can hand a chart: half a laptop's window at the
#: largest type, up to the widest plate.
WIDTHS = (300.0, 420.0, 560.0, 700.0, 900.0, 1040.0)

Box = tuple[float, float, float, float]


def _ink(paint, p: gl.Prim) -> Box:
    """The box a string actually inks. A line box carries the font's leading,
    and two lines of a wrapped note have line boxes that touch while nothing
    a reader can see does."""
    lay = paint._layout(p.text, p.face)
    box, _log = lay.get_pixel_extents()
    w = paint.measure(p.text, p.face)
    x = p.x - {'start': 0.0, 'middle': w / 2, 'end': w}[p.anchor]
    base = lay.get_baseline() / 1024
    return x + box.x, p.y - base + box.y, box.width, box.height


def _path(p: gl.Prim) -> list[tuple[float, float]]:
    """Points along a stroke, close enough together to miss no letter."""
    pts = p.points
    out: list[tuple[float, float]] = []
    if p.kind == 'curve':
        a, b, c, d = pts
        for i in range(61):
            t = i / 60
            k = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t),
                 t ** 3)
            out.append((sum(q * v[0] for q, v in zip(k, (a, b, c, d))),
                        sum(q * v[1] for q, v in zip(k, (a, b, c, d)))))
        return out
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = max(1, int(max(abs(x1 - x0), abs(y1 - y0)) / 3))
        out += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n)
                for i in range(n + 1)]
    return out


def audit_plate(where: str, plate: gl.Plate, paint) -> None:
    """Nothing runs off the plate, and nothing is drawn through a word.

    Lines are painted first and names over them, but a name has no ground of
    its own: a line under one strikes it through all the same. The faint
    ruling of an axis is the exception, as on any graph paper."""
    if plate.height <= 0 or not plate.alt:
        warn('%s: empty, or no text equivalent for a screen reader' % where)
        return
    words = [(p, _ink(paint, p)) for p in plate.prims if p.kind == 'text']
    for p, (x, y, w, h) in words:
        if x < -2 or x + w > plate.width + 2 or y < -2 \
                or y + h > plate.height + 2:
            warn('%s: %r runs off the plate' % (where, p.text[:40]))
    words.sort(key=lambda word: word[1][1])
    for i, (p, a) in enumerate(words):
        for q, b in words[i + 1:]:
            if b[1] > a[1] + a[3]:
                break
            ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
            oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
            if ox > 0.5 and oy > 0.25 * min(a[3], b[3]):
                warn('%s: %r is drawn over %r' % (where, p.text[:30],
                                                  q.text[:30]))
    for p in plate.prims:
        if p.kind == 'dot':
            pts = [(p.x + dx, p.y + dy) for dx in (-p.r, 0, p.r)
                   for dy in (-p.r, 0, p.r)]
        elif p.kind in ('line', 'curve') and p.role != 'rule':
            pts = _path(p)
        else:
            continue
        left, right = min(a for a, _b in pts), max(a for a, _b in pts)
        top, low = min(b for _a, b in pts), max(b for _a, b in pts)
        for q, (x, y, w, h) in words:
            if x < right and x + w > left and y < low and y + h > top and any(x < px < x + w and y + 1 < py < y + h - 1
                    for px, py in pts):
                warn('%s: a %s runs through %r' % (where, p.kind,
                                                   q.text[:40]))


def audit_plates(lang: str, paint) -> None:
    """Once per language: a chart audited only in English is audited in the
    one language whose widths nobody chose."""
    for c in gb.charts():
        texts = ([t for t, _label in gb.traditions()]
                 if c['structure'] == 'lifespan' else [''])
        for text in texts:
            for width in WIDTHS:
                audit_plate('[%s] %s%s at %.0fpx' % (lang, c['id'], text
                                                     and ' ' + text, width),
                            gl.build(c['id'], paint.measure, width, text),
                            paint)


def _locale_tree() -> str | None:
    """Compile po/*.po into a throwaway tree and point i18n at it.

    `i18n.localedir()` resolves next to the installed package, so a run from
    a source checkout sees English and nothing else — which would make the
    per-language plate audit below silently pass by measuring English three
    times. Compiling here keeps the audit honest without a meson install.
    """
    import shutil
    import subprocess
    import tempfile

    if shutil.which('msgfmt') is None:
        print('  msgfmt not installed — auditing English only')
        return None

    po_dir = os.path.join(ROOT, 'po')
    base = tempfile.mkdtemp(prefix='genealogy-locale-')
    built = False
    for code in LANGUAGES:
        po = os.path.join(po_dir, code + '.po')
        if not os.path.isfile(po):
            continue
        out = os.path.join(base, code, 'LC_MESSAGES')
        os.makedirs(out, exist_ok=True)
        r = subprocess.run(['msgfmt', '-o',
                            os.path.join(out, 'scriptura.mo'), po],
                           capture_output=True, text=True)
        if r.returncode:
            warn('po/%s.po does not compile: %s' % (code, r.stderr.strip()))
        else:
            built = True
    if not built:
        return None

    import i18n
    i18n._localedir_cache = base
    return base


def audit_every_language() -> None:
    import i18n

    paint = painter()
    if paint is None:
        print('  no PangoCairo: the plates were not checked')
        return
    codes = ['en'] + (LANGUAGES if _locale_tree() else [])
    done: list[str] = []
    before = os.environ.get('LANGUAGE')
    try:
        for code in codes:
            if code == 'en':
                os.environ.pop('LANGUAGE', None)
            else:
                os.environ['LANGUAGE'] = code
            i18n._catalogue()          # re-resolve for the new env
            if code != 'en' and i18n.current_language() != code:
                warn('%s did not load — its plates were not audited' % code)
                continue
            audit_plates(code, paint)
            done.append(code)
    finally:
        if before is None:
            os.environ.pop('LANGUAGE', None)
        else:
            os.environ['LANGUAGE'] = before
        i18n._catalogue()
    print('  plates audited in: %s' % ', '.join(done))


def write(out_dir: str, width: float) -> None:
    os.makedirs(out_dir, exist_ok=True)
    # The estimate, not Pango: a plate is an SVG, and the face it ends up in
    # is whatever the machine that opens it has. Laying it out against this
    # machine's fonts would bake one viewer's metrics into a shared file.
    for c in gb.charts():
        plate = gl.build(c['id'], gl.estimate, width)
        for theme, dark in (('light', False), ('dark', True)):
            path = os.path.join(out_dir, '%s-%s.svg' % (c['id'], theme))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(gsvg.render(plate, dark=dark))
            print('  %s  %.0fx%.0f' % (os.path.basename(path), plate.width,
                                       plate.height))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', help='directory to write SVG plates into')
    ap.add_argument('--width', type=float, default=760.0)
    ap.add_argument('--check', action='store_true',
                    help='audit only; do not write anything')
    args = ap.parse_args()

    doc = gb.document()
    print('%d people · %d edges · %d charts · %d readings'
          % (len(doc['people']), len(doc['edges']), len(doc['charts']),
             len(doc['readings'])))
    audit()
    audit_citations()
    audit_every_language()

    if _warnings:
        print('\n%d warning(s)' % len(_warnings))
        return 1
    print('clean')
    if args.out and not args.check:
        print('\nwriting plates to %s' % args.out)
        write(args.out, args.width)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
