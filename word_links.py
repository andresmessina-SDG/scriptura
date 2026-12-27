"""Which dictionary article a word in a given verse is about.

Russian inflects, and a dictionary is keyed on dictionary forms, so a
double-click on `спросил` or `иисуса` finds nothing by spelling alone: the
Russian Bible dictionary answered 9.6% of the words in John that way. A
tagged Bible already knows each word's Strong's number, and Door43's
Translation Word Links say, verse by verse, which article each number is
about. A dictionary that ships those links carries them beside its data as
`links.tsv.gz` (see tools/build_russian_tw_dict.py): one line per link,
`book  chapter  verse  Strong's  key`, in app-space (KJV) numbering.

Read on first use, off the UI thread (the peek's own worker asks), and again
whenever the file changes, so a dictionary updated in the Module Manager
links at once rather than after a restart. A dictionary without the file
answers nothing, so every other dictionary is untouched.
"""
from __future__ import annotations

import gzip
import logging
import os
import re
import threading
import zlib

import sword_bridge

LINKS_FILE = 'links.tsv.gz'

_log = logging.getLogger(__name__)
_lock = threading.Lock()
#: module -> (the file's mtime when read, or None when absent; the table; the
#: keys each verse links)
_links: dict[str, tuple[float | None, dict[tuple, str],
                        dict[tuple, set[str]]]] = {}


def _load(module_name: str) -> dict[tuple, str]:
    """The module's links, keyed (book, chapter, verse, Strong's)."""
    path = os.path.join(sword_bridge.module_data_path(module_name) or '',
                        LINKS_FILE)
    try:
        mtime: float | None = os.stat(path).st_mtime
    except OSError:
        mtime = None
    with _lock:
        cached = _links.get(module_name)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        table: dict[tuple, str] = {}
        if mtime is not None:
            try:
                with gzip.open(path, 'rt', encoding='utf-8') as fh:
                    for line in fh:
                        book, chapter, verse, number, key = (
                            line.rstrip('\n').split('\t'))
                        table[(book, int(chapter), int(verse), number)] = key
            except (OSError, ValueError, EOFError, zlib.error):
                _log.exception('unreadable word links in %s', module_name)
                table = {}
        by_verse: dict[tuple, set[str]] = {}
        for ref, key in table.items():
            by_verse.setdefault(ref[:3], set()).add(key)
        _links[module_name] = (mtime, table, by_verse)
        return table


_STRONGS_ZERO_RE = re.compile(r'^([GH])0*(\d+)')


_WORD_RE = re.compile(r'[^\W\d_]+')


def _starts_alike(word: str, key: str) -> int:
    """How many letters a word and a word of the key open with alike, when
    only their endings differ: "Аврааму" and "АВРААМ". Else 0."""
    best = 0
    for part in _WORD_RE.findall(key):
        n = len(os.path.commonprefix((word, part)))
        if n >= 4 and n >= len(part) - 3 and n >= len(word) - 4:
            best = max(best, n)
    return best


def key_for(module_name: str, book: str, chapter: int, verse: int,
            strongs, word: str = '') -> str | None:
    """The key a linked dictionary files this word under, or None.

    `strongs` are the word's own numbers as the text tags them (`G0025`,
    `H430`); `verse` is app-space. A word two numbers link to different
    articles answers nothing rather than guess. The plain Synodal tags no
    words: there the article is the one this verse links whose heading
    opens as `word` does."""
    table = _load(module_name)
    if not table or not verse:
        return None
    keys = {table.get((book, chapter, verse,
                       _STRONGS_ZERO_RE.sub(r'\1\2', n))) for n in strongs}
    keys.discard(None)
    if not keys and not strongs and word:
        with _lock:
            by_verse = _links[module_name][2]
        alike = {key: _starts_alike(word.upper(), key)
                 for key in by_verse.get((book, chapter, verse), ())}
        most = max(alike.values(), default=0)
        keys = {key for key, n in alike.items() if n and n == most}
    return keys.pop() if len(keys) == 1 else None
