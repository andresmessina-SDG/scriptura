"""Fetch the five hymnbooks the Hymnal is built from into src/.

They are not kept in the repository. Run once before a rebuild:
    python3 tools/hymnal/fetch_sources.py
then
    python3 tools/hymnal/build_hymnal.py

Each source is pinned to one edition, so a rebuild gives the same book:

  * The Open Hymnal Project, edition 2026.11: one ABC file, words and music.
    The compilation is public domain; each hymn carries its own notice.
  * Isaac Watts, The Psalms and Hymns, as CCEL prints it ("Rights: Public
    Domain", proofed).
  * John Newton and William Cowper, Olney Hymns (1779), from Standard
    Ebooks' source at one commit (CC0 over a public-domain text).
  * The Evangelical Lutheran Hymn-Book, abridged edition (1927), and The
    Otterbein Hymnal (1892), as Project Gutenberg's proofreaders typed them.
"""
import io
import os
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'src')

OPEN_HYMNAL = 'http://openhymnal.org/OpenHymnal2026.11.abc'
WATTS = 'https://ccel.org/ccel/w/watts/psalmshymns/cache/psalmshymns.txt'
OLNEY_COMMIT = '4881ac83b1649c46aef7a902d07bcf8f300ecf6e'
OLNEY = ('https://codeload.github.com/standardebooks/'
         'john-newton_william-cowper_olney-hymns/zip/' + OLNEY_COMMIT)
GUTENBERG = {'lutheran.txt': 'https://www.gutenberg.org/cache/epub/76498/pg76498.txt',
             'otterbein.txt': 'https://www.gutenberg.org/cache/epub/16455/pg16455.txt'}


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, 'openhymnal.abc'), 'wb') as f:
        f.write(_get(OPEN_HYMNAL))
    with open(os.path.join(OUT, 'watts.txt'), 'wb') as f:
        f.write(_get(WATTS))
    for name, url in GUTENBERG.items():
        with open(os.path.join(OUT, name), 'wb') as f:
            f.write(_get(url))
    olney = os.path.join(OUT, 'olney')
    os.makedirs(olney, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(_get(OLNEY))) as z:
        for name in z.namelist():
            if '/src/epub/text/book-' in name and name.endswith('.xhtml'):
                with open(os.path.join(olney, os.path.basename(name)), 'wb') as f:
                    f.write(z.read(name))
    print('fetched into', OUT)


if __name__ == '__main__':
    main()
