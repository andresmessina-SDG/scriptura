#!/usr/bin/env python3
"""Build data/author_names/{es,ru}.tsv: the name a Spanish or Russian reader
knows each Voices of the Church author by; and data/author_names/died.tsv:
the year each one died.

    tools/build_author_names.py --catena PATH/catena.db [--cache FILE]

Every author in the pack carries the English Wikipedia page the pack took
them from. The name here is the Spanish or Russian label of that page's
Wikidata item (CC0), so a Father reads as his own language's reference works
name him: Agustín de Hipona, Иоанн Златоуст. An author whose item has no label
in a language is left out of that file, and the app keeps the English.

The suffixes name a second author in a short form ("as quoted by Aquinas"):
such a form is given the label of the one pack author whose name it is (in
any case), ends with, or begins as "FORM of …", and is left out when that is
not exactly one.

The pack's year for an author is "often the year of death" by its source's own
account. died.tsv holds the authors whose Wikidata item gives a year of death
within six years of it, so the app can say "died 430" of them and "c. 200" of
the rest. The year is the pack's where Wikidata has it too, else Wikidata's.

What is fetched is cached (--cache, in the temp dir by default) so a
rebuild needs no network.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data', 'author_names')
LANGS = ('es', 'ru')
WIKIPEDIA = 'https://en.wikipedia.org/w/api.php'
WIKIDATA = 'https://www.wikidata.org/w/api.php'
AGENT = 'author-names-build'

#: Authors whose Wikidata item is labelled in English by another spelling or
#: title of the same person, read and kept by hand. Any other item whose
#: English label shares no word with the pack's name is taken to be the wrong
#: page (one pack link lands on a web-server index, another on a book) and
#: its labels are not used.
SAME_PERSON = {
    'Adamnán of Iona',              # Adomnán
    'Callistus I of Rome',          # Callixtus I
    'Leo the Great',                # Leo I
    'Oresiesis-Heru-sa Ast',        # Orsisius
    'Shenoute the Archimandrite',   # Shenute
    'Theodorus of Tabennese',       # Theodoros of Tabenna
}

#: Labels read by hand on 2026-10-01 and kept out: each is the wrong language,
#: names someone else as well, or drops what tells two authors apart.
REJECT = {
    'Abercius': {'es', 'ru'},                  # the inscription, not the man
    'Council of Carthage of 411': {'es'},      # plural, and no year
    'Council of Carthage of 419': {'es'},
    'Lateran Council of 649': {'es', 'ru'},    # no year: there are several
    'Epiphanius Scholasticus': {'es'},         # Greek spelling
    'Haimo of Auxerre': {'es'},                # French
    'Nicholas of Gorran': {'es'},              # not Spanish
    'Peter Olivi': {'es'},                     # Latin
    'Phileas of Thmuis': {'es'},               # English, and two martyrs
    'Primasius of Hadrumetum': {'es'},         # drops the see
    'Papias the Lexicographer': {'es'},        # reads as Papias of Hierapolis
    'Pseudo-Cyprian': {'es'},                  # French
    'Pseudo-Macarius': {'es'},                 # French
    'Theophanes of Nicaea': {'ru'},            # both Graptoi brothers
    'Venerable Barsanuphius and John the Prophet': {'es', 'ru'},  # no John
    'Lucifer of Cagliari': {'ru'},             # "Saint Lucifer"
    'Heracleon': {'ru'},                       # carries "(philosopher)"
}

#: The suffix forms the app translates; the name is group 1.
SUFFIX = re.compile(r'^\(as quoted by ([^,()]+?)(?:, AD \d+)?\)$')


def _title(url):
    path = urllib.parse.urlparse(url).path
    return urllib.parse.unquote(path.rsplit('/wiki/', 1)[-1]).replace('_', ' ')


def _get(url, params):
    req = urllib.request.Request(f'{url}?{urllib.parse.urlencode(params)}',
                                 headers={'User-Agent': AGENT})
    for _try in range(6):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(min(60, int(e.headers.get('Retry-After') or 20)))
    raise SystemExit('Wikimedia keeps answering "too many requests"')


def _fetch(titles):
    """enwiki title → {lang: label, 'died': [year]}. Wikipedia resolves the
    title, redirects and all, to its Wikidata item; Wikidata's own title
    lookup misses pages the pack names by a redirect ("Pope Clement I")."""
    item = {}
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        data = _get(WIKIPEDIA, {
            'action': 'query', 'titles': '|'.join(batch), 'redirects': 1,
            'prop': 'pageprops', 'ppprop': 'wikibase_item', 'format': 'json'})
        q = data.get('query', {})
        hops = {n['from']: n['to'] for n in
                q.get('normalized', []) + q.get('redirects', [])}
        by_title = {p['title']: p.get('pageprops', {}).get('wikibase_item')
                    for p in q.get('pages', {}).values()}
        for t in batch:
            seen = t
            while seen in hops:
                seen = hops[seen]
            if by_title.get(seen):
                item[t] = by_title[seen]
        time.sleep(2)
    labels: dict[str, dict] = {}
    ids = sorted(set(item.values()))
    for i in range(0, len(ids), 25):
        data = _get(WIKIDATA, {
            'action': 'wbgetentities', 'ids': '|'.join(ids[i:i + 25]),
            'props': 'labels|claims', 'languages': '|'.join(('en', 'mul') + LANGS),
            'format': 'json'})
        for qid, ent in data.get('entities', {}).items():
            labels[qid] = {k: v['value']
                           for k, v in ent.get('labels', {}).items()}
            # A name that is the same in most languages stands once, as "mul".
            if 'mul' in labels[qid]:
                labels[qid].setdefault('en', labels[qid].pop('mul'))
            labels[qid]['died'] = _years(ent.get('claims', {}).get('P570', []))
        time.sleep(3)
    return {t: labels.get(q, {}) for t, q in item.items()}


def _years(claims):
    """The years a Wikidata date claim gives, where it is sure of the year:
    not one marked "circa" (P1480)."""
    times = [c['mainsnak'].get('datavalue', {}).get('value') for c in claims
             if c['rank'] != 'deprecated'
             and 'P1480' not in c.get('qualifiers', {})]
    return [int(t['time'][:t['time'].index('-', 1)]) for t in times
            if t and t['precision'] >= 9]


def _death(year, died):
    """The year of death to print, or None where the pack's is no such year."""
    if year in died:
        return year
    near = [d for d in died if year and abs(d - year) <= 6]
    return min(near, key=lambda d: abs(d - year)) if near else None


def _clean(label):
    """No soft hyphens (one Russian label is full of them), and a capital
    to begin: a label opens the byline."""
    label = label.replace('\u00ad', '')
    return label[:1].upper() + label[1:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--catena', required=True, nargs='+',
                    help='the pack, and any older one still in use')
    ap.add_argument('--cache', default=os.path.join(
        tempfile.gettempdir(), 'scriptura-author-labels.json'))
    args = ap.parse_args()

    authors: dict[str, str] = {}
    suffixes: set[str] = set()
    year_of: dict[str, int] = {}
    for pack in args.catena:        # the first named has the last word
        conn = sqlite3.connect(f'file:{pack}?mode=ro', uri=True)
        for a, u in conn.execute(
                "SELECT author, MIN(wiki_url) FROM quotes "
                "WHERE wiki_url != '' GROUP BY author"):
            authors.setdefault(a, u)
        suffixes.update(s for (s,) in conn.execute(
            'SELECT DISTINCT author_suffix FROM quotes '
            'WHERE author_suffix IS NOT NULL'))
        # An author whose work comes to us through Aquinas may be dated by
        # him: an author's own books first.
        for own in ('WHERE author_suffix IS NULL', ''):
            for a, y in conn.execute(
                    f'SELECT author, MIN(year) FROM quotes {own} '
                    'GROUP BY author'):
                year_of.setdefault(a, y)

    labels = {}
    if os.path.exists(args.cache):
        with open(args.cache, encoding='utf-8') as f:
            labels = json.load(f)
    want = {_title(u) for u in authors.values()} - set(labels)
    if want:
        labels.update(dict.fromkeys(want, {}), **_fetch(sorted(want)))
        with open(args.cache, 'w', encoding='utf-8') as f:
            json.dump(labels, f, ensure_ascii=False, indent=1)

    def words(text):
        return set(re.findall(r'[a-z]{4,}', text.lower()))

    # A Bible book quoted as a voice is named by the app's own book names.
    sys.path.insert(0, ROOT)
    import sword_bridge
    books = set(sword_bridge._ALL_BOOKS) | set(sword_bridge.DEUTEROCANON)
    names = {}
    deaths = {}
    for a, u in authors.items():
        if a in books:
            continue
        lab = dict(labels.get(_title(u), {}))
        if lab and a not in SAME_PERSON and not words(a) & words(lab.get('en', '')):
            print(f'{a}: page labelled {lab.get("en")!r}, not used',
                  file=sys.stderr)
            lab = {}
        # A pseudonymous author linked to the real one's page would be
        # labelled as the real one: Pseudo-Athanasius as Athanasius.
        if a.startswith('Pseudo-'):
            lab = {k: v for k, v in lab.items()
                   if k == 'en' or k != 'died' and re.search('seudo|севдо', v, re.I)}
        year = _death(year_of.get(a), lab.pop('died', []))
        # One man's death does not date a work under his name, or two men's.
        if year and not a.startswith('Pseudo-') and ' and ' not in a:
            deaths[a] = year
        lab = {k: _clean(v) for k, v in lab.items()
               if k not in REJECT.get(a, ())}
        names[a] = lab
    short = set()
    for s in sorted(suffixes):
        m = SUFFIX.match(s)
        if m and m.group(1) not in names:
            short.add(m.group(1))
    for form in sorted(short):
        f = form.lower()
        whose = [a for a in names if a.lower() == f
                 or a.lower().endswith(' ' + f) or a.lower().startswith(f + ' of ')]
        if len(whose) == 1:
            names[form] = names[whose[0]]
        else:
            print(f'suffix name {form!r}: {len(whose)} matches, kept English',
                  file=sys.stderr)

    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, 'died.tsv'), 'w', encoding='utf-8') as f:
        f.write('# The year each Voices of the Church author died, by Wikidata '
                '(CC0), where the\n# pack\'s own year is that year. Built by '
                'tools/build_author_names.py; do not edit.\n')
        for a in sorted(deaths):
            f.write(f'{a}\t{deaths[a]}\n')
    print(f'{len(deaths)} years of death', file=sys.stderr)
    for lang in LANGS:
        rows = sorted((a, lab[lang]) for a, lab in names.items()
                      if lab.get(lang) and lab[lang] != a)
        missing = sorted(a for a, lab in names.items() if not lab.get(lang))
        with open(os.path.join(OUT, f'{lang}.tsv'), 'w', encoding='utf-8') as f:
            f.write(f'# Voices of the Church authors in {lang}: the Wikidata '
                    'label (CC0) of each one\'s\n# Wikipedia page. Built by '
                    'tools/build_author_names.py; do not edit.\n')
            for a, lab in rows:
                f.write(f'{a}\t{lab}\n')
        print(f'{lang}: {len(rows)} names, {len(missing)} kept English',
              file=sys.stderr)
        for a in missing:
            print(f'  {lang} no label: {a}', file=sys.stderr)


if __name__ == '__main__':
    main()
