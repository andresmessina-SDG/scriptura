"""Read two printed hymnbooks, as Project Gutenberg's proofreaders typed them,
for build_hymnal.py: src/lutheran.txt and src/otterbein.txt; and songs.txt,
six well-known hymns no book here has.

  * Evangelical Lutheran Hymn-Book, abridged edition (St. Louis, 1927). A
    number, the metre at the right, the stanzas (the first without its
    number), and who wrote it at the right of the foot. A section heading
    in capitals stands before the hymns of each season or subject.
  * The Otterbein Hymnal (Dayton, 1892). A number with the tune and metre, a
    heading in italics, the stanzas, a chorus marked "Cho.--" or "Ref.--"
    after the first, and the writer at the foot.

`lutheran()`, `otterbein()` and `songs()` give each hymn as the arguments of
build_hymnal._record; `without_repeats` leaves out what the Hymnal has.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterator

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src')

#: Each section of the Lutheran book, as the Open Hymnal names the same
#: subject; the last few are its own.
_LUTHERAN_TOPICS = {
    'THE BEGINNING OF WORSHIP': 'OPENING SONGS', 'THE CLOSE OF WORSHIP': 'CLOSING SONGS',
    'THE REDEEMER': 'REDEEMER', 'GOD’S WORD': 'WORD OF GOD', 'END OF YEAR': 'NEW YEAR',
    'CIRCUMCISION OF CHRIST': 'NEW YEAR', 'PRESENTATION OF CHRIST': 'EPIPHANY',
    'GENERAL': 'LENT', 'BURIAL OF JESUS': 'GOOD FRIDAY', 'SESSION': 'ASCENSION',
    'INTERCESSION': 'ASCENSION', 'ST. MICHAEL AND ALL ANGELS': 'ANGELS',
    'ALL SAINTS': 'COMMUNION OF SAINTS', 'HARVEST AND THANKSGIVING': 'THANKSGIVING',
    'NATIONAL': 'NATIONAL PRAYER', 'FAITH AND JUSTIFICATION': 'JUSTIFICATION',
    'OBEDIENCE': 'NEW OBEDIENCE', 'GIVING': 'STEWARDSHIP', 'WARFARE': 'CHRISTIAN WARFARE',
    'RESIGNATION': 'CROSS AND COMFORT', 'LAW': 'NEW OBEDIENCE', 'CREED': 'TRINITY',
    'BAPTISM': 'BAPTISMAL LIFE', 'CONFESSION': 'CONFESSION/ABSOLUTION',
    'ABSOLUTION': 'CONFESSION/ABSOLUTION', 'THE LORD’S SUPPER': "LORD'S SUPPER",
    'THE LORD’S DAY': "THE LORD'S DAY",
    'HOME, MARRIAGE, CHILDREN': 'CHRISTIAN HOME', 'LAYING OF CORNER-STONE': 'THE CHURCH',
    'DEDICATION OF CHURCH': 'THE CHURCH', 'THE COMMUNION OF SAINTS': 'COMMUNION OF SAINTS',
    'GLORY OF THE CHURCH': 'THE CHURCH', 'DEATH AND BURIAL': 'FUNERAL',
    'JUDGMENT': 'END TIMES'}

#: The Otterbein book's table of contents: the last hymn of each section.
_OTTERBEIN_TOPICS = (
    (29, 'PRAISE'), (42, 'OPENING SONGS'), (51, "THE LORD'S DAY"), (53, 'MORNING'),
    (60, 'EVENING'), (61, 'CLOSING SONGS'), (71, 'WORD OF GOD'), (93, 'PRAISE'),
    (103, 'CHRISTMAS'), (116, 'REDEEMER'), (140, 'GOOD FRIDAY'), (153, 'EASTER'),
    (163, 'ASCENSION'), (177, 'PENTECOST'), (185, 'CONFESSION/ABSOLUTION'),
    (201, 'JUSTIFICATION'), (231, 'INVITATION'), (241, 'CONFESSION/ABSOLUTION'),
    (255, 'JUSTIFICATION'), (285, 'CONSECRATION'), (329, 'REDEEMER'), (378, 'TRUST'),
    (383, 'CROSS AND COMFORT'), (399, 'PRAYER'), (422, 'NEW OBEDIENCE'),
    (433, 'CHRISTIAN WARFARE'), (444, 'THE CHURCH'), (459, 'MISSIONS'),
    (465, 'THE MINISTRY'), (473, 'COMMUNION OF SAINTS'), (474, 'BAPTISMAL LIFE'),
    (482, "LORD'S SUPPER"), (483, 'BAPTISMAL LIFE'), (505, 'FUNERAL'),
    (509, 'END TIMES'), (531, 'HEAVEN'))

#: What the Otterbein book prints that is not verse: the Gloria Patri twice,
#: a round of one line, a sentence, the Lord's Prayer pointed for chanting.
_NOT_HYMNS = (1, 2, 218, 380, 396)

#: The writers the two books name by their initials, by last name.
_NAMES = {n.rsplit(' ', 1)[-1] + n[0]: n for n in (
    'Joseph Addison', 'Horatius Bonar', 'Edward Caswall', 'Philip Doddridge', 'John Fawcett',
    'Johann Franck', 'Paul Gerhardt', 'Joseph Hart', 'Thomas Hastings', 'Johann Heermann',
    'Reginald Heber', 'Thomas Kelly', 'Thomas Ken', 'Matthias Loy', 'Martin Luther',
    'Richard Massie', 'James Montgomery', 'John Newton', 'Johann Olearius', 'Johann Rist',
    'Johann Scheffler', 'Benjamin Schmolck', 'Nikolaus Selnecker', 'Samuel Stennett',
    'Charles Wesley', 'John Wesley', 'Catherine Winkworth', 'Christopher Wordsworth',
    'August Crull', 'William Cowper', 'John Kelly', 'William Williams', 'Frederick William Faber')}
_NAMES |= {'NealeJ': 'John Mason Neale', 'CoxF': 'Frances Elizabeth Cox',
           'HavergalF': 'Frances Ridley Havergal', 'HowW': 'William Walsham How',
           'BakerH': 'Henry Williams Baker', 'CrosbyF': 'Fanny J. Crosby',
           'ZinzendorfL': 'Nikolaus Ludwig von Zinzendorf'}
_SHORT_NAMES = {'Thos.': 'Thomas', 'Wm.': 'William', 'Jos.': 'Joseph'}

#: One name for a writer the books name in more ways than one, or shorter
#: than the Open Hymnal does.
_ONE_NAME = {
    'William, Duke of Saxe-Weimar': 'Duke William of Saxe-Weimar',
    'A. C. Coxe': 'Arthur Cleveland Coxe', 'Bp. Arthur Cleveland Coxe': 'Arthur Cleveland Coxe',
    'A. L. (Aikin) Barbauld': 'Anna Letitia Barbauld', 'A. L. Barbauld': 'Anna Letitia Barbauld',
    'Anna L. Barbauld': 'Anna Letitia Barbauld', 'A. R. Thompson': 'Alexander R. Thompson',
    'Annie S. Hawks': 'Annie Sherwood Hawks', 'B. Beddome': 'Benjamin Beddome',
    'Bohemian Brethren, M. Weiss': 'Michael Weisse', 'M. Weiss': 'Michael Weisse',
    'C. F. Alexander': 'Cecil Frances Alexander', 'C. H. Bogatzky': 'Karl Heinrich von Bogatzky',
    'C. Keymann': 'Christian Keymann', 'Chr. Keymann': 'Christian Keymann',
    'D. W. Whittle': 'Daniel W. Whittle', 'E. C. Homburg': 'Ernst Christoph Homburg',
    'E. Charles': 'Elizabeth Rundle Charles', 'E. H. B. Bickersteth': 'Edward Henry Bickersteth',
    'E. H. Bickersteth': 'Edward Henry Bickersteth', 'E. Osler': 'Edward Osler',
    'E. P. Stites': 'Edgar Page Stites', 'Edward Caswell': 'Edward Caswall',
    'F. Bottome': 'Frank Bottome', 'Fannie J. Crosby': 'Fanny J. Crosby',
    'Frances H. Havergal': 'Frances Ridley Havergal', 'Frances R. Havergal': 'Frances Ridley Havergal',
    'Frances E. Cox': 'Frances Elizabeth Cox', 'G. Duffield': 'George Duffield',
    'G. Thring': 'Godfrey Thring', 'G. W. Doane': 'George W. Doane', 'George Neumark': 'Georg Neumark',
    'H. Alford': 'Henry Alford', 'H. Auber': 'Harriet Auber', 'H. F. Lyte': 'Henry F. Lyte',
    'H. K. White': 'Henry Kirke White', 'H. Kirke White': 'Henry Kirke White',
    'H. W. Longfellow': 'Henry Wadsworth Longfellow', 'Henry W. Baker': 'Henry Williams Baker',
    'Henry W. Longfellow': 'Henry Wadsworth Longfellow', 'J. A. Rimbach': 'J. Adam Rimbach',
    'J. A. Rothe': 'Johann Andreas Rothe', 'J. Agricola': 'Johann Agricola',
    'J. Bowring': 'John Bowring', 'J. Cawood': 'John Cawood', 'J. Chandler': 'John Chandler',
    'J. Ellerton': 'John Ellerton', 'J. G. Whittier': 'John Greenleaf Whittier',
    'J. Gesenius': 'Justus Gesenius', 'J. J. Schuetz': 'Johann Jakob Schütz', 'J. Keble': 'John Keble',
    'J. Leland': 'John Leland', 'J. S. B. Monsell': 'John S. B. Monsell',
    'J. T. Herzog': 'Johann Friedrich Herzog', 'J. W. Alexander': 'James W. Alexander',
    'John H. Gurney': 'John Hampden Gurney', 'Josiah Condor': 'Josiah Conder',
    'L. Helmbold': 'Ludwig Helmbold', 'M. A. W. Cook': 'Martha A. W. Cook',
    'M. Bridges': 'Matthew Bridges', 'M. E. Gates': 'Ellen H. Gates', 'Mad. Guyon': 'Madame Guyon',
    'Mary A. Kidder': 'Mary A. Pepper Kidder', 'N. Decius': 'Nikolaus Decius',
    'P. Nicolai': 'Philipp Nicolai', 'P. P. Bliss': 'Philip Paul Bliss', 'P. Spitta': 'Philipp Spitta',
    'R. Campbell': 'Robert Campbell', 'R. Mant': 'Richard Mant', 'S. Dach': 'Simon Dach',
    'S. F. Smith': 'Samuel F. Smith', 'S. Franck': 'Salomon Franck', 'S. Longfellow': 'Samuel Longfellow',
    'S. Medley': 'Samuel Medley', 'Sal. Franck': 'Salomon Franck', 'T. Clausnitzer': 'Tobias Clausnitzer',
    'T. Cotterill': 'Thomas Cotterill', 'T. Dwight': 'Timothy Dwight', 'T. H. Gill': 'Thomas H. Gill',
    'T. Scott': 'Thomas Scott', 'Tate-Brady': 'Tate and Brady', 'Unknown': 'Anonymous',
    'Voke': 'Mrs. Voke', 'W. A. Muehlenberg': 'William A. Muhlenberg',
    'W. B. Bathurst': 'William Hiley Bathurst', 'W. B. Collyer': 'William B. Collyer',
    'W. B. Tappan': 'William Bingham Tappan', 'W. C. Dix': 'William Chatterton Dix',
    'W. H. Bathhurst': 'William Hiley Bathurst', 'W. Hammond': 'William Hammond',
    'W. O. Cushing': 'William Orcutt Cushing', 'W. W. Walford': 'William W. Walford',
    'William C. Bryant': 'William Cullen Bryant', 'William Endfield': 'William Enfield',
    'William H. Bathurst': 'William Hiley Bathurst', 'William Riley Bathurst': 'William Hiley Bathurst',
    'Baltzell': 'Isaiah Baltzell'}


def _name(text: str) -> str:
    """A writer's name in full where the book gives letters for it, without
    the "Rev." and "D.D." around it."""
    text = re.sub(r',?\s*(D\. ?D|Ph\. ?D)\.?$', '', text.strip(' ,'))
    text = re.sub(r'^Rev\. ', '', text)
    text = re.sub(r'(?<=\b[A-Z]\.)(?=[A-Z])', ' ', text)       # "J.E. Rankin"
    text = re.sub(r'(?<=[a-z]{3})\.$', '', text)
    text = re.sub(r'^Anon\b.*', 'Anonymous', text)
    text = re.sub(r'^(?:Miss|Mrs\.|Dr\.|Sir\.?) (?=\S+ (?!Bonar))', '', text)
    words = [_SHORT_NAMES.get(w, w) for w in text.split()]
    if len(words) > 1 and re.fullmatch(r'[A-Z]\.', words[0]) or len(words) == 2:
        full = _NAMES.get(words[-1] + words[0][0])
        if full and (words[0].endswith('.') or full.split()[0] == words[0]):
            return full
    text = ' '.join(words)
    return _ONE_NAME.get(text, text)


_YEAR = re.compile(r'\b1[0-9]{3}\b')
#: Where a name ends and what the book says of it begins.
_AFTER_NAME = re.compile(r',?\s*(?:before \d|\(\?\)|c\. ?\d|†|d\. ?\d|\d|tr\b|abr\b|a\.|Alt\b|alt\b|Ab\b|ab\b|D\. \d|Arranged|Arr\.).*$')


def _split_credit(part: str) -> tuple[str, str]:
    """'C. Winkworth, tr., 1862, a.' → ('Catherine Winkworth', '1862, alt.')."""
    part = part.strip().rstrip('.').strip()
    who = _AFTER_NAME.sub('', part)
    rest = part[len(who):]
    rest = re.sub(r'\btr\b\.?,?', '', rest)
    rest = re.sub(r'\b(?:and )?abr\b\.?', 'abridged', rest)
    rest = re.sub(r'\b[Aa]b\b\.?', 'abridged', rest)
    rest = re.sub(r'(?<![\w.])a\b\.?', 'altered', rest)
    rest = re.sub(r'(?i)\balt\b\.?', 'altered', rest)
    rest = re.sub(r'†\s*', 'died ', rest)
    rest = re.sub(r'\bd\. ?(?=\d)', 'died ', rest)
    rest = re.sub(r'\bc\. ?(?=\d)', 'about ', rest)
    rest = re.sub(r'\bcent\b\.?', 'century', rest)
    rest = re.sub(r'\D\. \b(?=\d)|^\W+|\W+$', lambda m: '(?)' if '?' in m.group() else '', rest)
    said = [x.strip() for x in re.split(r',|(?<=\d)\.? (?=altered|abridged)', rest) if x.strip()]
    said.sort(key=lambda x: 'altered' in x or 'abridged' in x)      # the year first
    return _name(who), ', '.join(said)


#: Feet that say it their own way: author, year, translator, the whole credit.
_CREDITS = {
    'B. von Hodenberg. 1640; J. Gesenius, a. 1650.': (
        'B. von Hodenberg', '1640', '', 'B. von Hodenberg, 1640; J. Gesenius, 1650, altered'),
    'N. Selnecker, 1611 (3-9 anon.).': (
        'Nikolaus Selnecker', '1611', '', 'Nikolaus Selnecker, 1611. Stanzas 3–9 anonymous'),
    'Die Parente Temporum, 1748; H. W. Baker, tr., 1861.': (
        'Latin', '1748', 'Henry Williams Baker',
        '“Die parente temporum,” 1748. Translated by Henry Williams Baker, 1861'),
    'From the Latin (c. 5th cent.); E. Caswall, tr. 1849.': (
        'Latin', '', 'Edward Caswall', 'Latin, about the 5th century. Translated by Edward Caswall, 1849'),
    'From the Latin of Anselm of Canterbury; J. Heermann, † 1647. C. Winkworth, tr., a.': (
        'Johann Heermann', '', 'Catherine Winkworth',
        'From the Latin of Anselm of Canterbury; Johann Heermann, died 1647. '
        'Translated by Catherine Winkworth, altered'),
    'Johann Boeschenstein, 15th cent.; tr., anon.': (
        'Johann Boeschenstein', '', '', 'Johann Boeschenstein, 15th century. Translator unknown'),
    'Berlin, 1653; C. Winkworth, tr., a.': (
        'Anonymous', '1653', 'Catherine Winkworth',
        'Anonymous, Berlin, 1653. Translated by Catherine Winkworth, altered'),
    'From the German. S. Gilman, tr., 1823.': (
        'German', '', 'S. Gilman', 'From the German. Translated by S. Gilman, 1823'),
    'From the Latin, 6th or 7th cent.; J. Chandler, tr., 1837.': (
        'Latin', '', 'J. Chandler', 'Latin, 6th or 7th century. Translated by J. Chandler, 1837'),
    'From the Latin; J. M. Neale, 1851, a.': (
        'Latin', '', 'John Mason Neale', 'From the Latin. Translated by John Mason Neale, 1851, altered'),
    'From the Latin, tr., 1880.': ('Latin', '', '', 'From the Latin. Translated 1880'),
    'A. C. Coxe, 1851; Stanzas 2 and 3 a., W. G. Polack, 1927.': (
        'A. C. Coxe', '1851', '', 'A. C. Coxe, 1851. Stanzas 2 and 3 altered by W. G. Polack, 1927'),
    '“Deus, ignee fons animarum.” Tr. from the German, C. Winkworth, 1856.': (
        'Latin', '', 'Catherine Winkworth',
        '“Deus, ignee fons animarum.” Translated from the German by Catherine Winkworth, 1856'),
    # the book prints 1176
    'James Allen, 1761. Altered by Walter Shirley, 1176.': (
        'James Allen', '1761', '', 'James Allen, 1761. Altered by Walter Shirley, 1776'),
    'Arr. from Neumaster, 1671.': (
        'Erdmann Neumeister', '', '', 'Arranged from Erdmann Neumeister (born 1671)'),
    'Martin Madan (?), 1760.': ('Martin Madan', '1760', '', 'Martin Madan (?), 1760'),
    'Bernard of Clairvaux, tr. by A.W. Boehm, 1712.': (
        'Bernard of Clairvaux', '', 'A. W. Boehm',
        'Bernard of Clairvaux. Translated by A. W. Boehm, 1712'),
    'V. 1. Thomas Shepherd, 1692. Vs. 2-3, G. N. Allen, 1849, a..': (
        'Thomas Shepherd', '1692', '',
        'Stanza 1, Thomas Shepherd, 1692. Stanzas 2 and 3, G. N. Allen, 1849, altered'),
    '“Ω Chelsea,” 1838.': ('Anonymous', '1838', '', 'Signed “Ω Chelsea,” 1838'),
    'From Ambrose’s Christe, qui lux es et dies: W. Meusslin, 1527.': (
        'W. Meusslin', '1527', '', 'From Ambrose’s “Christe, qui lux es et dies.” W. Meusslin, 1527'),
    'Hayward, in Dobell’s New Sel., 1806.': (
        'Hayward', '1806', '', 'Hayward, in Dobell’s New Selection, 1806'),
    'Praetorius’s Musae Sioniae, 1607.': (
        'Anonymous', '1607', '', 'From Praetorius’s “Musae Sioniae,” 1607'),
    'From the Latin of Philip Melanchthon. Paul Eber, 1566.': (
        'Paul Eber', '1566', '', 'From the Latin of Philip Melanchthon. Paul Eber, 1566'),
    'Probably Paul Eber, † 1569; C. Winkworth, 1869, tr., a.': (
        'Paul Eber', '', 'Catherine Winkworth',
        'Probably Paul Eber, died 1569. Translated by Catherine Winkworth, 1869, altered'),
    'From an ancient hymn, anon., 1801.': ('Anonymous', '1801', '', 'From an ancient hymn, 1801'),
    'Miss Mary O, , , 1841.': ('Mary O.', '1841', '', 'Miss Mary O——, 1841'),
    'Benjamin Gough, 186-.': ('Benjamin Gough', '', '', 'Benjamin Gough, in the 1860s'),
    'Lat., Bernard, of Clairvaux, 1140. Tr., Ray Palmer, 1833.': (
        'Bernard of Clairvaux', '1140', 'Ray Palmer',
        'Bernard of Clairvaux, 1140. Translated by Ray Palmer, 1833'),
}


def _credit(foot: str) -> dict[str, str]:
    """The foot of a hymn as `_record`'s author, year, translator and credit."""
    foot = ' '.join(foot.replace('_', '').replace('--', ', ').split())
    if foot in _CREDITS:
        return dict(zip(('author', 'year', 'translator', 'credit'), _CREDITS[foot]))
    foot = re.sub(r'^(?:Ger|Lat)\.,? ', '', foot)
    foot = re.sub(r',? ?\bTr\.,? ?(?:by )?(?:Miss |Mrs\. )?', '; tr. ', foot).replace('.;', ';')
    foot = re.sub(r',\s*;', ';', foot)
    parts = [p.strip() for p in foot.split(';') if p.strip(' .')]
    if not parts:
        return {}
    words, trs, other = [], [], []
    for p in parts:
        if re.match(r'(?i)(stanza|first stanza|1st stanza|2d stanza|vs?\. \d|altered)', p):
            other.append(p.rstrip('.'))
        elif re.search(r'\btr\b|\bTr\b', p) and not p.startswith('Comp'):
            trs.append(_split_credit(re.sub(r'^tr\. (?:by )?', '', p)))
        else:
            who = _split_credit(p)
            # "S. Rodigast, 1675; C. Winkworth, 1863": she only translates
            (trs if words and who[0] == 'Catherine Winkworth' else words).append(who)
    out: dict[str, str] = {}
    source = ''
    if len(words) > 1 and re.match(r'From the', words[0][0]):
        source = words[0][0]
        out['author'] = words[1][0]
        year = _YEAR.search(words[1][1])
    elif words:
        out['author'] = words[0][0]
        year = _YEAR.search(words[0][1])
    else:
        year = None
    dead = words and 'died' in words[1 if source else 0][1]
    if year and not dead:
        out['year'] = year.group()
    if trs and trs[0][0]:
        out['translator'] = trs[0][0]
    lines = '; '.join(', '.join(x for x in w if x) for w in words)
    said = [lines] if lines else []
    said += ['Translated by ' + ', '.join(x for x in t if x) for t in trs]
    said += [o[:1].upper() + o[1:] for o in other]
    out['credit'] = '. '.join(said)
    if out['credit'] in (out.get('author'), f"{out.get('author')}, {out.get('year')}"):
        del out['credit']
    return out


def _first_line(line: str) -> str:
    return line.strip().rstrip(',;:.—-').strip()


def _twice(m: re.Match) -> str:
    """'|: Come, my Savior, :|' is sung twice, and written so."""
    again = m[1] if m[1][:2] == 'O ' else re.sub('[A-Z]', lambda c: c[0].lower(), m[1], count=1)
    return f'{m[1]}, {again},'


def lutheran() -> Iterator[dict]:
    with open(os.path.join(SRC, 'lutheran.txt'), encoding='utf-8-sig') as f:
        lines = f.read().split('\n')
    lines = lines[lines.index('HYMNS') + 1:lines.index('CHANTS.')]
    topic, at = '', []
    for i, line in enumerate(lines):
        if re.fullmatch(r'[A-Z][A-Z ,.’&-]*\.', line):
            name = line[:-1]
            topic = _LUTHERAN_TOPICS.get(name, name)
        elif re.fullmatch(r'\d+', line):
            at.append((i, topic))
    ends = [i for i, _t in at[1:]] + [len(lines)]
    for (i, topic), end in zip(at, ends):
        number = lines[i]
        body = [x for x in lines[i + 1:end] if x[:1] == ' ' or not x]
        paras = [p.split('\n') for p in re.split(r'\n\s*\n', '\n'.join(body).strip('\n')) if p.strip()]
        metre = paras.pop(0)[0].strip()
        # the foot is set at the right, or, a long one, by itself after the
        # last stanza with no four spaces before it
        foot = ''
        if len(paras) > 1 and not re.match(r'    (?:\d+\. |\S)', paras[-1][0]):
            foot = ' '.join(x.strip() for x in paras.pop())
        stanzas = []
        for p in paras:
            st = [re.sub(r'\|: (.*?),? :\|', _twice, x[4:].replace('_', '')).rstrip() for x in p]
            st[0] = re.sub(r'^\d+\. ', '', st[0])
            stanzas.append(st)
        metre = _metre(metre)
        if metre.count(' ') == 1:          # "7, 6" all through; "8, 7" is said loosely
            metre = ' '.join([metre] * (len(stanzas[0]) // 2)) if metre in ('7 6', '6 5') else ''
        verse = re.match(r'(Ps|Rom)\. ([\d, -]+)\. ', foot)
        if verse:
            foot = foot[verse.end():]
        yield {'book': 'lutheran', 'key': number, 'title': _first_line(stanzas[0][0]),
               'metre': metre, 'topic': topic, 'label': f'No. {number}',
               'stanzas': stanzas,
               'scripture': f'{verse[1]} {verse[2].replace(", ", ":", 1)}' if verse else '',
               'source': 'Evangelical Lutheran Hymn-Book (1927)', 'author': '', 'year': '', **_credit(foot)}


def _metre(text: str) -> str:
    """'8, 7, 8 l' (eight lines), '7s 6 l', 'L. M.' as the Hymnal keeps them:
    '8 7 8 7 8 7 8 7', '7 7 7 7 7 7', 'L. M.'."""
    text = re.sub(r'\s*\((?:C\. P\. M\.|H\. M\.|Iambic)\)', '', text.replace('Hall.', 'Hallelujah'))
    m = re.fullmatch(r'([CLS]\. M\.) (6|8) l', text)
    if m:
        return m[1] + ' D.' if m[2] == '8' else '8 8 8 8 8 8'
    m = re.fullmatch(r'([\d, s]+?),? (\d+) l', text)
    if m:
        feet = re.findall(r'\d+', m[1])
        return ' '.join((feet * int(m[2]))[:int(m[2])])
    m = re.fullmatch(r'(\d+)s\b(.*)', text)
    if m:
        return ' '.join([m[1]] * 4) + m[2]
    return ' '.join(text.replace(',', ' ').split())


#: Songs the book sets to a tune of their own, which is their name too, are
#: "peculiar metre" there; these six tunes have names that are not a song's.
_TUNES_ONLY = ('Convert', 'Hallowed Spot', 'Consolation', 'God is Love', 'Wonderful Grace',
               'Fading, Still Fading')

#: Songs in a common metre that are known by the tune's name all the same.
_SONG_NAMES = {
    160: 'The Crowning Day', 175: 'Fill Me Now', 193: 'Christ Receiveth Sinful Men',
    197: 'Jesus Paid It All', 244: 'At the Cross', 246: 'Only Trust Him',
    252: "Hallelujah! 'Tis Done", 269: 'Even Me', 283: 'The Cleansing Wave', 284: 'Beulah Land',
    294: 'Oh, How I Love Jesus', 315: 'Revive Us Again', 376: 'Trusting Jesus',
    377: 'A Shelter in the Time of Storm', 378: 'Under His Wings', 419: 'I Love to Tell the Story',
    466: 'Happy Day', 525: 'Deliverance Will Come', 529: 'Shall We Gather at the River?'}

_HEAD = re.compile(r'(.*?)[.,]?\s+((?:[CLSHP]\. ?(?:P\. ?)?M\b|\d+s?\b|Chant).*)$')


def otterbein() -> Iterator[dict]:
    with open(os.path.join(SRC, 'otterbein.txt'), encoding='utf-8-sig') as f:
        lines = f.read().replace('\n\'"The Lord', '\n"The Lord').split('\n')     # a slip in No. 145
    lines = lines[lines.index('THE OTTERBEIN HYMNAL.', 200) + 1:lines.index('INDEX OF FIRST LINES.')]
    # a hymn's number stands well clear of its tune ("1O3" for 103, "588"
    # for 538: they are counted, not read)
    heads = [(i, m) for i, x in enumerate(lines) if (m := re.match(r'[\dO]+\s{4,}([A-Z].*)$', x))]
    ends = [i for i, _m in heads[1:]] + [len(lines)]
    for number, ((i, head), end) in enumerate(zip(heads, ends), 1):
        if number in _NOT_HYMNS:
            continue
        m = _HEAD.match(head[1])
        tune, metre = m.groups() if m else (head[1], '')
        paras = [p.split('\n') for p in re.split(r'\n\s*\n', '\n'.join(lines[i + 1:end]).strip('\n'))
                 if p.strip()]
        subject = ''
        if re.match(r'_|\s*\(', paras[0][0]):
            subject = re.sub(r'\s*\(\d+\w?\)\s*$', '', paras.pop(0)[0]).replace('_', '').strip(' .')
            subject = '' if subject == 'Chant' else subject
        foot = ''
        stanzas: list[list[str]] = []
        choruses: list[tuple[int, list[str]]] = []
        for p in paras:
            if re.match(r'(Cho|Ref)\.?--|CHO--', p[0]):
                p[0] = re.sub(r'^\w+\.?--', '', p[0])
                choruses.append((len(stanzas), [x.strip() for x in p]))
            elif re.match(r' {5}\S', p[0]):
                foot = ' '.join(x.strip() if x.strip()[-1] in '.,' else x.strip() + '.' for x in p)
            else:
                p[0] = re.sub(r'^\d+\.? ', '', p[0])
                # a chant's pointing is not of its words
                stanzas.append([re.sub(r'\s*\|+(?=\s|$)', '', x).rstrip() for x in p])
        refrain: list[str] = []
        if len(choruses) == 1 or choruses and choruses[0][0] == len(stanzas):
            refrain = choruses[-1][1]      # two after the last: either may be sung
        else:
            for k, lines_ in choruses:     # its words change with the stanza
                stanzas[k - 1] = stanzas[k - 1] + lines_
        tune = tune.rstrip('.,')
        title = _SONG_NAMES.get(number, '')
        if not title and (not metre or metre.startswith('P')) and tune not in _TUNES_ONLY:
            title = tune
        if title == tune:
            tune = ''
        # "Psalm 23", "Zeal--John 9:4", "Majesty. Ps. 18"
        m = re.search(r'(?:^|\.?--|\. )((?:I+\. )?[A-Z][a-z]+\.? \d+(?::[\d, -]+)?)(?:--.*)?$', subject)
        verse = re.sub(r'^(I+)\. ', lambda n: f'{len(n[1])} ', m[1]) if m else ''
        subject = subject[:m.start()] if m else subject
        yield {'book': 'otterbein', 'key': str(number), 'title': title or _first_line(stanzas[0][0]),
               'metre': _short_metre(metre), 'tune': tune, 'label': f'No. {number}',
               'topic': next((t for last, t in _OTTERBEIN_TOPICS if number <= last), ''),
               'subject': '' if _words(subject) == _words(title) else subject,
               'stanzas': stanzas, 'refrain': refrain, 'scripture': verse,
               'source': 'The Otterbein Hymnal (1892)', 'author': '', 'year': '', **_credit(foot)}


def songs() -> Iterator[dict]:
    with open(os.path.join(os.path.dirname(SRC), 'songs.txt'), encoding='utf-8') as f:
        parts = re.split(r'^#(\w+)\n', f.read(), flags=re.M)[1:]
    for key, text in zip(parts[::2], parts[1::2]):
        head: list[str]
        head, *stanzas = [p.split('\n') for p in text.strip().split('\n\n')]
        refrain = stanzas.pop()[1:] if stanzas[-1][0] == 'Refrain' else []
        yield {'book': 'songs', 'key': key, 'stanzas': stanzas, 'refrain': refrain, 'author': '', 'year': '',
               **dict(x.split(': ', 1) for x in head)}


def _short_metre(text: str) -> str:
    text = re.sub(r'(?<=[A-Z]\.)(?=[A-Z])', ' ', text.strip().rstrip(',.')) + '.' * bool(text)
    if text.startswith(('P. M', 'Chant')):
        return ''                          # "peculiar": it says nothing
    feet = re.findall(r'\d+(?=s)', text)
    if feet:
        double = 2 if re.search(r'\bD\b|Double', text) else 1
        if len(feet) == 1:
            feet *= 4
        elif len(feet) == 2:
            feet *= 2
        else:
            return '8 7 8 7 4 7' if feet == ['8', '7', '4'] else ' '.join(feet)
        return ' '.join(feet * double)
    return text


# ── What the Hymnal already has ─────────────────────────────────────────────

_ALIKE = {'oh': 'o', 'thee': 'you', 'thy': 'your', 'thine': 'your', 'thou': 'you', 'ye': 'you'}


def _words(line: str) -> str:
    line = re.sub(r"['’‘]", '', line.lower())
    return ' '.join(_ALIKE.get(w, w) for w in re.findall(r'\w+', line))


def _runs(h: dict) -> set[str]:
    """Every four words in a row: the same in two printings of a hymn
    however their lines are cut, and rare in two hymns."""
    text = _words(' '.join(x for st in h['stanzas'] + [h.get('refrain') or []] for x in st)).split()
    return {' '.join(text[i:i + 4]) for i in range(len(text) - 3)}


def _start(h: dict) -> str:
    return ' '.join(_words(h['stanzas'][0][0]).split()[:5])


#: How much of a hymn two printings share at the least; and at the least
#: where both begin with the same words.
_SAME, _SAME_START = 0.3, 0.12

#: The same, seen by eye: altered throughout.
_ALTERED = ('lutheran:205', 'lutheran:415', 'otterbein:95', 'otterbein:205')


def without_repeats(new: list[dict], have: list[dict], report) -> list[dict]:
    """`new` without the hymns `have` holds, altered or cut to four stanzas
    as they may be. Another translation of the same hymn stays."""
    keep = []
    where: dict[str, list[dict]] = {}
    size: dict[str, int] = {}

    def add(h: dict) -> None:
        runs = _runs(h)
        size[h['id']] = len(runs)
        for r in runs:
            where.setdefault(r, []).append(h)
    for h in have:
        add(h)
    for h in new:
        runs = _runs(h)
        shared: dict[str, int] = {}
        begins = {}
        for r in runs:
            for other in where.get(r, ()):
                shared[other['id']] = shared.get(other['id'], 0) + 1
                begins[other['id']] = _start(other)
        # of the shorter of the two
        part = {k: n / max(20, min(len(runs), size[k])) for k, n in shared.items()}
        best = max(part, key=lambda k: part[k], default='')
        most = part.get(best, 0)
        same = h['id'] in _ALTERED or most >= _SAME or most >= _SAME_START and begins[best] == _start(h)
        if same:
            report('repeat left out', f"{h['id']} {h['title']} = {best} ({most:.0%})")
            continue
        if most > 0.08:
            report('kept, though like another', f"{h['id']} {h['title']} ~ {best} ({most:.0%})")
        keep.append(h)
        add(h)
    return keep
