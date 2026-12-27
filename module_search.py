"""Full-text search of a SWORD module: a per-module FTS5 index, built on first
use in the background, and queries against it.
"""

import html as _html
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from typing import Any

import search_query
import sword_bridge
import verse_numbering


_search_log = logging.getLogger('scriptura.search')

_indexing_threads: dict[str, threading.Thread] = {} # To keep track of indexing processes per module
# Separate lock for registering/starting indexers — never held during join().
# Keeping it distinct from _lock avoids deadlocks (indexer threads acquire _lock
# inside load_chapter; if we held _lock here, the indexer couldn't make progress).
_indexing_lock = threading.Lock()


def _forget_finished_builders() -> None:
    """Resetting module caches must not forget builders still using their
    temporary databases, or a new search could start a second writer."""
    with _indexing_lock:
        for name, thread in list(_indexing_threads.items()):
            if not thread.is_alive():
                _indexing_threads.pop(name, None)


sword_bridge._after_reset.append(_forget_finished_builders)


FTS_INDEX_DIR = os.path.expanduser('~/.sword/fts5_indexes')
MAX_SEARCH_RESULTS = 5000  # cap result count so a common word can't flood the UI
# Bump when the index schema/tokenizer changes so stale indexes rebuild.
# v2: chapters of versification-mapped modules (Vulg/Synodal psalters…)
# are stored under app-space (KJV) numbers, matching how navigation
# addresses them since the cross-versification mapping landed.
# v3: VERSES of mapped chapters are reverse-mapped to app-space too, so
# every stored reference speaks the one navigation space (a hit's verse
# number previously targeted one verse off on mapped modules); merged
# chapters (KJV Ps 9+10 = Vulg 9) dedupe instead of double-indexing.
# v4: split chapters index their tail (KJV Ps 116:10-19 and 147:12-20 were in
# no index). Only a mapped module's text changed, so a v3 index of any other
# module stays valid and no one else pays for a rebuild.
# v5: the deuterocanon a module carries is indexed too (Tobit was readable
# and never found). Again only the modules that carry it rebuild.
# v6: The Fourfold Gospel (TFG) without its codes ("#Mr 14:3|"). It alone
# rebuilds.
# v7: the words four Bibles file in the wrong place (see
# sword_bridge._verse_text_from_raw and _LOST_TEXT). They alone rebuild.
# v8: a Hebrew Bible without the New Testament. Its index held the Old again
# under those books' names. The Bibles that lack John alone rebuild.
# v9: the verses verse_numbering.py moves, under the King James's numbers.
# The Hebrew, Synodal and old Reina-Valera Bibles alone rebuild.
_FTS_INDEX_VERSION = 9
_V7_MODULES = ('BSB', 'LBLA', 'NBLA', 'GerMenge')


def _get_index_path(module_name: str) -> str:
    # One SQLite/FTS5 file per module. Module names are filename-safe in
    # practice (KJVA, StrongsGreek…); guard against a stray separator anyway.
    safe = module_name.replace(os.sep, '_').replace('/', '_')
    return os.path.join(FTS_INDEX_DIR, safe + '.db')


def _index_is_valid(idx_path: str, module_name: str) -> bool:
    """True if a built, current-version FTS5 index exists at idx_path."""
    if not os.path.exists(idx_path):
        return False
    try:
        conn = sqlite3.connect(idx_path)
        try:
            ver = conn.execute('PRAGMA user_version').fetchone()[0]
            conn.execute('SELECT 1 FROM verses LIMIT 1')  # table present?
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    # An older index stays valid wherever what the newer ones index is the
    # same: v4 changed only mapped psalters, v5 only the appendix books, v6
    # only TFG, v7 only the Bibles named above, v8 only those without a New
    # Testament, v9 only those verse_numbering.py sets right.
    if ver == _FTS_INDEX_VERSION:
        return True
    if sword_bridge._module_v11n(module_name) in verse_numbering.CHECKED:
        return False
    if ver == 8:
        return True
    if not sword_bridge.module_has_book(module_name, 'John'):
        return False
    if ver == 7:
        return True
    if module_name in _V7_MODULES or (module_name == 'TFG' and ver < 6):
        return False
    if ver in (5, 6):
        return True
    if ver not in (3, 4) or sword_bridge.module_books(module_name):
        return False
    return ver == 4 or sword_bridge._module_v11n(module_name) is None


def _build_module_index(module_name: str,
                        on_progress: Callable[..., Any] | None=None) -> bool:
    """Build a fresh FTS5 index for module_name into a per-module SQLite file.

    `on_progress(book_idx, total_books, book_name)` is invoked on the
    indexing thread once per book; the receiver should marshal to the
    main loop itself (via GLib.idle_add). Indexing a full Bible against
    SWORD typically takes 5-15s (dominated by SWORD's per-verse render);
    per-book ticks give the UI something concrete to display.

    Built into a sibling .tmp and atomically renamed, so a killed build
    leaves the previous index (or nothing) rather than a half-built file."""
    idx_path = _get_index_path(module_name)
    tmp_path = idx_path + '.tmp'

    conn = None
    try:
        os.makedirs(FTS_INDEX_DIR, exist_ok=True)
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        conn = sqlite3.connect(tmp_path)
        # Metadata columns UNINDEXED (stored, not searched); content indexed.
        # unicode61 gives word-boundary, case/diacritic-folded matching, shared
        # with the eBible backend via the search_query grammar.
        conn.execute("CREATE VIRTUAL TABLE verses USING fts5("
                     "book UNINDEXED, chapter UNINDEXED, verse UNINDEXED, "
                     "content, tokenize='unicode61')")
        conn.execute(f'PRAGMA user_version = {_FTS_INDEX_VERSION}')
        books = [*sword_bridge._ALL_BOOKS, *sword_bridge.module_books(module_name)]
        total_books = len(books)
        v11n = sword_bridge._module_v11n(module_name)
        all_books_set = set(sword_bridge._ALL_BOOKS)
        use_fast = sword_bridge.load_chapter is sword_bridge._DEFAULT_LOAD_CHAPTER
        for i, book in enumerate(books, start=1):
            if on_progress:
                try:
                    on_progress(i, total_books, book)
                except Exception:
                    _search_log.exception('progress callback failed')
            # App-space iteration bounds: for versification-mapped books
            # chapter_count returns the KJV count and load_chapter
            # translates each chapter, so index rows carry the same
            # app-space numbers navigation uses. Unmapped books keep the
            # module's own count (a KJV-keyed count would under- or
            # over-iterate RusSynodal/Wycliffe). Verse numbers from a
            # mapped chapter are the module's own — reverse-map them so
            # the stored triple is app-space through and through; merged
            # chapters render twice, so identical reversed refs dedupe.
            book_rows = []
            seen_refs = set()
            n_chapters = (sword_bridge.chapter_count(book, module_name)
                          if book in all_books_set
                          else sword_bridge.chapter_count_in(module_name, book))
            for ch in range(1, n_chapters + 1):
                mapped = sword_bridge.mapped_chapter(module_name, book, ch)
                verses = (sword_bridge._load_chapter_for_index(module_name, book, ch)
                          if use_fast else sword_bridge.load_chapter(module_name, book, ch))
                for v_num, html in verses:
                    raw_html = str(html)
                    if '<' in raw_html:
                        plain_text = sword_bridge._STRIP_TAG_RE.sub(
                            '', sword_bridge.codes_to_tags(raw_html))
                    else:
                        plain_text = raw_html
                    if '&' in plain_text:
                        plain_text = _html.unescape(plain_text)
                    if not plain_text.isascii():
                        # A byte that is not UTF-8 reaches Python as a lone
                        # surrogate, which SQLite refuses. The page drops it.
                        plain_text = plain_text.encode(
                            'utf-8', 'ignore').decode('utf-8')
                    ref = (book, ch, v_num)
                    line = (sword_bridge._line_ref(module_name, book, ch, v_num)
                            if mapped and v11n else None)
                    if line is not None and v11n:
                        rev = sword_bridge._map_ref_reverse(v11n, *line)
                        if rev is not None:
                            ref = rev
                    if mapped:
                        if ref in seen_refs:
                            continue
                        seen_refs.add(ref)
                    book_rows.append((*ref, plain_text))
            # Insert in canonical order so rowid order == verse order, which is
            # the result ordering the UI relies on (no relevance re-sort).
            if book_rows:
                conn.executemany(
                    'INSERT INTO verses(book, chapter, verse, content) '
                    'VALUES (?, ?, ?, ?)', book_rows)
        conn.commit()
        conn.close()
        conn = None
        os.replace(tmp_path, idx_path)
        return True
    except Exception:
        _search_log.exception('index build failed for %r', module_name)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def search_module(module_name: str, query: str,
                  on_indexing_start: Callable[[], Any] | None=None,
                  on_indexing_done: Callable[[], Any] | None=None,
                  on_indexing_progress: Callable[..., Any] | None=None,
                  case_sensitive: bool=False) -> list[tuple[str, int, int, str]]:
    """Search a module via its FTS5 index, using the shared query grammar
    (phrase / AND / OR / exclude / prefix — see search_query). Builds the
    index on first use (or after a schema-version bump). Returns
    [(book, chapter, verse, plain_text)], with a truncation sentinel row
    when capped.
    """
    match = search_query.build_match(query)
    if match is None:
        return []

    idx_path = _get_index_path(module_name)

    if not _index_is_valid(idx_path, module_name):
        # Publish only a started thread. Otherwise another search can see
        # is_alive() == False and launch a second writer on the same .tmp.
        def build() -> None:
            if on_indexing_start:
                on_indexing_start()
            _build_module_index(module_name, on_progress=on_indexing_progress)

        thread = None
        with _indexing_lock:
            existing = _indexing_threads.get(module_name)
            if existing is not None and existing.is_alive():
                thread = existing
            elif not _index_is_valid(idx_path, module_name):
                # A builder may have finished since the check above.
                thread = threading.Thread(
                    target=build,
                    daemon=True
                )
                _indexing_threads[module_name] = thread
                try:
                    thread.start()
                except Exception:
                    _indexing_threads.pop(module_name, None)
                    raise

        # Wait for the indexing thread to complete — lock released during join.
        if thread is not None:
            thread.join()

        with _indexing_lock:
            # Only remove if it's still our thread (a later search may have
            # spawned a fresh one after we noticed this one finished).
            if _indexing_threads.get(module_name) is thread:
                _indexing_threads.pop(module_name, None)

        if on_indexing_done:
            on_indexing_done()

        if not _index_is_valid(idx_path, module_name):
            return []

    # Perform search. chapter/verse are stored as FTS5 text columns, so CAST
    # them back to int — the navigation chain (chapter_count/clamp) does
    # integer comparisons. Count only matches in the requested case toward
    # the cap: unicode61's case-insensitive matches can crowd those out.
    try:
        conn = sqlite3.connect(idx_path)
        try:
            cursor = conn.execute(
                'SELECT book, CAST(chapter AS INTEGER), CAST(verse AS INTEGER), '
                'content FROM verses WHERE verses MATCH ? ORDER BY rowid',
                (match,))
            rows = []
            for row in cursor:
                if case_sensitive and not search_query.case_matches(query, row[3]):
                    continue
                rows.append(row)
                if len(rows) > MAX_SEARCH_RESULTS:
                    break
        finally:
            conn.close()
    except Exception:
        _search_log.exception('FTS5 search error')
        return []

    truncated = len(rows) > MAX_SEARCH_RESULTS
    formatted = [(b, c, v, content) for (b, c, v, content) in rows[:MAX_SEARCH_RESULTS]]
    if truncated:
        # Sentinel row the panel detects and replaces with its own translated
        # message, so this backend stays English-free.
        formatted.append(('', 0, 0, ''))
    return formatted
