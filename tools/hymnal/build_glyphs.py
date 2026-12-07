"""Take the few music signs the Hymnal draws out of Bravura, as outlines.

    python3 tools/hymnal/build_glyphs.py Bravura.otf

needs fontTools, and writes data/hymnal/glyphs.json. The outlines are drawn
as shapes (engraving.py), so the font itself is neither shipped nor
installed, and a staff looks the same on every machine. Bravura is under
the SIL Open Font License, and so are its outlines here: the license is
beside them in data/hymnal/Bravura-OFL.txt.

Bravura.otf 1.482: https://github.com/steinbergmedia/bravura (redist/otf).
"""
import json
import os
import sys

from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, 'data', 'hymnal', 'glyphs.json')

#: The signs, by their SMuFL code points.
SIGNS = {
    'clef': 0xE050,
    **{str(n): 0xE080 + n for n in range(10)},
    'breve': 0xE0A0, 'whole': 0xE0A2, 'half': 0xE0A3, 'black': 0xE0A4,
    'flag8up': 0xE240, 'flag8down': 0xE241, 'flag16up': 0xE242, 'flag16down': 0xE243,
    'flat': 0xE260, 'natural': 0xE261, 'sharp': 0xE262,
    'doublesharp': 0xE263, 'doubleflat': 0xE264,
    'rest64': 0xE4E3, 'rest32': 0xE4E4, 'rest16': 0xE4E5, 'rest8': 0xE4E6, 'rest4': 0xE4E7,
    'fermata': 0xE4C0, 'triplet': 0xE883,
}


class _Path(BasePen):
    def __init__(self, glyphs):
        super().__init__(glyphs)
        self.out: list[str] = []

    def _add(self, op, *pts):
        self.out.append(op + ' '.join(f'{round(x)} {round(y)}' for x, y in pts))

    def _moveTo(self, p):
        self._add('M', p)

    def _lineTo(self, p):
        self._add('L', p)

    def _curveToOne(self, a, b, c):
        self._add('C', a, b, c)

    def _closePath(self):
        self.out.append('Z')


def main() -> None:
    font = TTFont(sys.argv[1])
    assert font['head'].unitsPerEm == 1000      # so a staff space is 250
    glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
    out = {}
    for name, code in SIGNS.items():
        glyph = glyphs[cmap[code]]
        pen, bounds = _Path(glyphs), BoundsPen(glyphs)
        glyph.draw(pen)
        glyph.draw(bounds)
        out[name] = {'path': ' '.join(pen.out),
                     'box': [round(v / 250, 3) for v in bounds.bounds]}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, separators=(',', ':'))
        f.write('\n')
    print(len(out), 'signs,', os.path.getsize(OUT), 'bytes')


if __name__ == '__main__':
    main()
