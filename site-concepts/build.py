#!/usr/bin/env python3
"""Prepare what the two website concepts share, from the app's own files.

    python3 site-concepts/build.py

Writes shared/data.js (texts, lexicon, voices, translations, map), the hymn
engraved by the app's own engraver, and fonts cut from data/fonts. Needs
pycairo, Pillow, fontTools and brotli. Nothing here touches site/ or docs/.
"""
import html
import io
import json
import os
import re
import sys

import cairo
from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, 'shared')
sys.path.insert(0, ROOT)
import engraving


def load(*parts):
    with open(os.path.join(ROOT, *parts), encoding='utf-8') as fh:
        return json.load(fh)


# ── the texts ──
# Strong's definitions, abridged by hand: his own words, less the print
# shorthand (derivations by number, X and + signs) that means nothing here.
DEFINITIONS = {
    'G1722': 'Fixed position in place, time or state: in, at, on, by.',
    'G746': 'A commencement; or, concretely, chief, in order, time, place or rank.',
    'G1510': 'I exist.',
    'G3056': 'Something said, including the thought; by implication a topic, also reasoning or motive. '
             'With the article in John, the Divine Expression, that is, Christ.',
    'G2532': 'And, also, even, so then, too.',
    'G4314': 'A preposition of direction: forward to, toward; by the side of, near to.',
    'G2316': 'A deity; especially, with the article, the supreme Divinity.',
    'G3778': 'This or that; he, she or it.',
    'G3956': 'All, any, every, the whole.',
    'G1096': 'To cause to be; that is, to become, to come into being.',
    'G1223': 'The channel of an act: through.',
    'G846': 'Self; of the third person, he, she, it, the same.',
    'G5565': 'At a space; separately or apart from.',
    'G3761': 'Not however; neither, nor, not even.',
    'G1520': 'A primary numeral: one.',
    'G2222': 'Life, literally or figuratively.',
    'G5457': 'From an old word, to shine or make manifest, especially by rays: light.',
    'G444': 'Man-faced; that is, a human being.',
    'G5316': 'To lighten, to shine; that is, to show.',
    'G4653': 'Dimness, obscurity, literally or figuratively.',
    'G2638': 'To take eagerly; to seize, to possess.',
}
# The stored entry for G3778 is that of its neighbour G3777 (oute, neither).
LEMMAS = {'G3778': ('οὗτος', 'houtos')}
# How the King James renders each: the plain ones, from Strong's own list.
USES = {
    'G1722': 'in, by, with, among, at, on, through', 'G746': 'beginning, first, principality, corner, power, rule',
    'G1510': 'am, was, have been, it is I', 'G3056': 'word, saying, account, speech, matter, reason, doctrine',
    'G2532': 'and, also, both, but, even, then, yet', 'G4314': 'with, to, unto, toward, among, before',
    'G2316': 'God, god', 'G3778': 'this, these, he, she, it, the same', 'G3956': 'all, every, whole, whosoever, any',
    'G1096': 'be made, become, be done, come to pass, arise', 'G1223': 'by, through, because of, for, after',
    'G846': 'he, she, it, they, the same, himself', 'G5565': 'without, beside, by itself',
    'G3761': 'neither, nor, not even, no more', 'G1520': 'one, a, an, any, only', 'G2222': 'life, lifetime',
    'G5457': 'light, fire', 'G444': 'man', 'G5316': 'shine, appear, be seen, seem', 'G4653': 'darkness, dark',
    'G2638': 'comprehend, apprehend, overtake, attain, perceive',
}


# The margin spells the Greek as the interlinear does, long vowels marked.
SAID = {'ἀρχή': 'archē', 'χωρίς': 'chōris', 'ζωή': 'zōē', 'φῶς': 'phōs', 'ἄνθρωπος': 'anthrōpos',
        'φαίνω': 'phainō', 'καταλαμβάνω': 'katalambanō'}

# Calvin on each verse, word for word from William Pringle's translation
# (ccel.org/ccel/calvin/calcom34), which the app offers as Calvin's
# Commentaries. "Speech" is his own rendering of Logos.
CALVIN = [
    'By these words, therefore, the Evangelist assures us that we do not withdraw from the only and eternal God, when we believe in Christ, and likewise that life is now restored to the dead through the kindness of him who was the source and cause of life, when the nature of man was still uncorrupted. …',
    'In order to impress more deeply on our minds what had been already said, the Evangelist condenses the two preceding clauses into a brief summary, that the Speech always was, and that he was with God; so that it may be understood that the beginning was before all time.',
    'Having affirmed that the Speech is God, and having asserted his eternal essence, he now proves his Divinity from his works. And this is the practical knowledge, to which we ought to be chiefly accustomed; for the mere name of God attributed to Christ will affect us little, if our faith do not feel it to be such by experience. …',
    'As it is not in vain that God imparts his light to their minds, it follows that the purpose for which they were created was, that they might acknowledge Him who is the Author of so excellent a blessing. And since this light, of which the Speech was the source, has been conveyed from him to us, it ought to serve as a mirror, in which we may clearly behold the divine power of the Speech.',
    'The Evangelist anticipates this question, and first of all lays down this caution, that the light which was originally bestowed on men must not be estimated by their present condition; because in this corrupted and degenerate nature light has been turned into darkness. And yet he affirms that the light of understanding is not wholly extinguished; for, amidst the thick darkness of the human mind, some remaining sparks of the brightness still shine. …',
]
# Condemned at Constantinople in 553, on the person of Christ above all.
LEFT_OUT = {'Theodore of Mopsuestia'}


def curly(t):
    """Printers' quotation marks for typewriters'."""
    t = re.sub(r'(^|[\s(\[—])"', r'\1“', t).replace('"', '”')
    return re.sub(r"(^|[\s(\[—“])'", r'\1‘', t).replace("'", '’')


def lexicon(entries):
    out = {}
    for key, e in entries.items():
        g, t = LEMMAS.get(key, (e['g'], e['t']))
        out[key] = {'g': g, 't': SAID.get(g, t), 'd': DEFINITIONS[key], 'u': USES[key]}
    return out


FOOTNOTE_MARKS = {'timeb,': 'time,', 'the worlde.': 'the world.', 'likewisec.': 'likewise.',
                  'illuminated..': 'illuminated.', 'life..': 'life.', 'apostle. writes': 'Apostle writes',
                  'Apostle. writes': 'Apostle writes'}


def voice(q):
    t = q['t']
    for a, b in FOOTNOTE_MARKS.items():
        t = t.replace(a, b)
    return {'a': q['a'], 'y': q['y'].replace(' AD', ''), 's': q['s'], 't': curly(t)}


def words(ws):
    gloss = {'<the>': 'the', '<obj.>': '[object]', 'and <obj.>': 'and [object]'}
    # STEPBible's present text reads archē; the site's stored copy has archēa.
    return [[w['s'], {'archēa': 'archē'}.get(w['t'], w['t']), gloss.get(w['g'], w['g']), w['n'],
             re.sub(r'\s+', ' ', w['p'].replace(' · ', ', ').replace('  +  ', ' + '))] for w in ws]


def data():
    en, demos, xmap = load('site', 'data', 'en.json'), load('site', 'data', 'demos.json'), load('site', 'data', 'xmap.json')
    diff = demos['diff']
    return {
        'left': en['left'], 'right': en['right'], 'lex': lexicon(en['entries']), 'xrefs': en['xrefs'],
        'voices': [[voice(q) for q in v if q['a'] not in LEFT_OUT]
                   + [{'a': 'John Calvin', 'y': '1553', 's': 'Commentary on John', 't': c}]
                   for v, c in zip(en['voices'], CALVIN, strict=True)],
        'nt': words(demos['inter']['nt']['words']), 'ot': words(demos['inter']['ot']['words']),
        'refs': diff['refs'],
        'bibles': [{'k': b['abbr'], 'n': b['name'], 'y': b['year'], 'at': b['at'],
                    't': [re.sub(r'\s*--\s*', '—', t) for t in b['t']]} for b in diff['bibles']],
        'map': {k: xmap[k] for k in ('total', 'chapters', 'refs', 'linked', 'arcs')} | {'names': xmap['names']['en']},
    }


# ── the hymn ──
def engrave(hymn, width, face):
    font = ImageFont.truetype(face, 200)
    em = engraving.WORD_EM
    measure = lambda t: font.getlength(t) / 200 * em
    systems = engraving.systems(load('data', 'hymnal', 'melodies.json')['melodies'][hymn], width, measure, even=True)
    at, tall = engraving.stack(systems)
    buf, texts = io.BytesIO(), []
    surface = cairo.SVGSurface(buf, width + 1, tall + 1)
    cr = cairo.Context(surface)
    for s, y in zip(systems, at):
        cr.save()
        cr.translate(.5, y)
        s.draw(cr, lambda t, x, b, kind, y=y: texts.append((t, x + .5, b + y, kind)))
        cr.restore()
    surface.finish()
    body = re.search(r'<svg[^>]*>(.*)</svg>', buf.getvalue().decode(), re.DOTALL).group(1)
    body = re.sub(r'rgb\(0%, 0%, 0%\)', 'currentColor', body)
    body = re.sub(r'(\d+\.\d{3})\d+', r'\1', body)
    lyric = ''.join(f'<text x="{x:.2f}" y="{b:.2f}">{html.escape(t)}</text>' for t, x, b, k in texts if k == 'word')
    return (f'<svg viewBox="0 0 {width + 1:g} {tall + 1:.2f}" aria-hidden="true">{body}'
            f'<g fill="currentColor" stroke="none" font-size="{em}">{lyric}</g></svg>')


# ── fonts ──
def cut(src, name, ranges, axes=None):
    font = TTFont(os.path.join(ROOT, 'data', 'fonts', src))
    opts = subset.Options()
    opts.flavor, opts.layout_features = 'woff2', ['*']
    s = subset.Subsetter(opts)
    s.populate(unicodes=[c for a, b in ranges for c in range(a, b + 1)])
    s.subset(font)
    if axes:
        from fontTools.varLib import instancer
        font = instancer.instantiateVariableFont(font, axes)
    font.flavor = 'woff2'
    font.save(os.path.join(OUT, 'fonts', name))


LATIN = [(0x20, 0x17f), (0x1e00, 0x1eff), (0x300, 0x304), (0x2010, 0x2026), (0x2190, 0x2193), (0x2212, 0x2212)]
GREEK = [(0x370, 0x3ff), (0x1f00, 0x1fff)]
HEBREW = [(0x590, 0x5ff), (0x20, 0x20)]


def main():
    os.makedirs(os.path.join(OUT, 'fonts'), exist_ok=True)
    garamond = os.path.join(ROOT, 'data', 'fonts', 'EBGaramond[wght].ttf')
    d = data()
    d['hymn'] = {'wide': engrave('openhymnal:27', 100, garamond), 'narrow': engrave('openhymnal:27', 46, garamond)}
    with open(os.path.join(OUT, 'data.js'), 'w', encoding='utf-8') as fh:
        fh.write('// Built by site-concepts/build.py from the app\'s own data; do not edit.\nwindow.S = '
                 + json.dumps(d, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/') + ';\n')
    cut('EBGaramond[wght].ttf', 'garamond.woff2', LATIN + GREEK)
    cut('EBGaramond-Italic[wght].ttf', 'garamond-italic.woff2', LATIN)
    cut('NotoSerif[wdth,wght].ttf', 'noto-serif.woff2', LATIN + GREEK, {'wdth': 100, 'wght': (400, 600)})
    cut('NotoSerifHebrew[wdth,wght].ttf', 'noto-hebrew.woff2', HEBREW, {'wdth': 100, 'wght': 400})


if __name__ == '__main__':
    main()
