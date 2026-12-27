#!/usr/bin/env python3
"""Name the English Bibles the app can install that the Family Tree does not
know: neither in data/bible_family/translations.toml nor in its list of texts
left out on purpose. Run it before a release; it fails if it names any.

    python3 tools/verify-family-catalogue.py

CrossWire's list is the one the app last fetched (Module Manager, Refresh);
eBible's is read from its site.
"""

import csv
import glob
import io
import os
import re
import sys
import tomllib
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from _version import USER_AGENT  # noqa: E402

EBIBLE = 'https://ebible.org/Scriptures/translations.csv'
CONFS = os.path.expanduser('~/.sword/InstallMgr/*/mods.d/*.conf')
BIBLE_DRIVERS = ('ztext', 'ztext4', 'rawtext', 'rawtext4')


def crosswire():
    for path in glob.glob(CONFS):
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
        facts = dict(re.findall(r'(?m)^(\w+)=(.*)$', text))
        name = re.search(r'\[(.+?)\]', text)
        if (name and facts.get('Lang', '').strip() == 'en'
                and facts.get('ModDrv', '').strip().lower() in BIBLE_DRIVERS):
            yield name[1], facts.get('Description', '').strip()


def ebible():
    # The site refuses Python's own name for itself; this is the app's.
    ask = urllib.request.Request(EBIBLE, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(ask, timeout=60) as r:
        rows = csv.DictReader(io.StringIO(r.read().decode('utf-8-sig')))
        for row in rows:
            if (row['languageCode'] == 'eng'
                    and row['Redistributable'] == 'True'):
                yield row['translationId'], row['title']


def main():
    with open(f'{ROOT}/data/bible_family/translations.toml', 'rb') as f:
        data = tomllib.load(f)
    known = set(data['not_placed'])
    known.update(m for n in data['node'] for m in n.get('installable', []))
    missing = 0
    for name, texts in (('CrossWire', dict(crosswire())),
                        ('eBible', dict(ebible()))):
        print(f'{name}: {len(texts)} English Bibles')
        if not texts:
            print('  nothing read, so nothing checked')
            missing += 1
        for key in sorted(set(texts) - known):
            print(f'  not known: {key} — {texts[key]}')
            missing += 1
    return 1 if missing else 0


if __name__ == '__main__':
    sys.exit(main())
