"""Regression tests for cache lockstep, error handling, URI escaping, and query scoping."""

import sqlite3
from types import SimpleNamespace

import pytest

import catena_bridge
import ebible_bridge
import i18n
import imagery_bridge
import interlinear_data
import lemma_index
import search_query
import sword_bridge
import transfer


def test_sword_chapter_caches_evict_in_lockstep(monkeypatch):
    """Touching one of the four chapter caches must keep all four in the same
    LRU order so eviction never drops footnotes/headings/titles for a chapter
    that stays in `_cache`."""
    monkeypatch.setattr(sword_bridge, '_CHAPTER_CACHE_CAP', 3)
    with sword_bridge._lock:
        saved = (
            sword_bridge._cache.copy(),
            sword_bridge._notes_cache.copy(),
            sword_bridge._headings_cache.copy(),
            sword_bridge._titles_cache.copy(),
        )
        sword_bridge._cache.clear()
        sword_bridge._notes_cache.clear()
        sword_bridge._headings_cache.clear()
        sword_bridge._titles_cache.clear()
    try:
        with sword_bridge._lock:
            for ch in (1, 2, 3):
                k = ('KJV', 'Genesis', ch)
                sword_bridge._cache_chapter(
                    k, [(1, f'v{ch}')], {1: [(f'{ch}', 'study', f'note {ch}')]},
                    {1: [f'head {ch}']}, {1: [f'title {ch}']})
        # Touch chapter 1 only via load_chapter (previously only moved _cache).
        assert sword_bridge.load_chapter('KJV', 'Genesis', 1) == [(1, 'v1')]
        # Insert chapter 4 -> chapter 2 must be evicted from ALL four caches,
        # while chapter 1 keeps its footnotes, headings, and titles intact.
        with sword_bridge._lock:
            sword_bridge._cache_chapter(
                ('KJV', 'Genesis', 4), [(1, 'v4')], {}, {}, {})
            keys_main = set(sword_bridge._cache)
            assert set(sword_bridge._notes_cache) == keys_main
            assert set(sword_bridge._headings_cache) == keys_main
            assert set(sword_bridge._titles_cache) == keys_main
        assert ('KJV', 'Genesis', 2) not in keys_main
        assert sword_bridge.chapter_footnotes('KJV', 'Genesis', 1) == {
            1: [('1', 'study', 'note 1')]}
        assert sword_bridge.chapter_headings('KJV', 'Genesis', 1) == {
            1: ['head 1']}
        assert sword_bridge.chapter_titles('KJV', 'Genesis', 1) == {
            1: ['title 1']}
    finally:
        with sword_bridge._lock:
            sword_bridge._cache.clear()
            sword_bridge._cache.update(saved[0])
            sword_bridge._notes_cache.clear()
            sword_bridge._notes_cache.update(saved[1])
            sword_bridge._headings_cache.clear()
            sword_bridge._headings_cache.update(saved[2])
            sword_bridge._titles_cache.clear()
            sword_bridge._titles_cache.update(saved[3])


def test_build_module_index_handles_unwritable_index_dir(tmp_path, monkeypatch):
    """If FTS_INDEX_DIR cannot be created (e.g. a file blocks it or the
    filesystem is read-only), _build_module_index returns False instead of
    raising out of the background thread."""
    blocker = tmp_path / 'not_a_dir'
    blocker.write_text('x', encoding='utf-8')
    monkeypatch.setattr(sword_bridge, 'FTS_INDEX_DIR', str(blocker / 'sub'))
    assert sword_bridge._build_module_index('KJV') is False


def test_lemma_index_skips_irrelevant_testament(monkeypatch):
    """A Greek Strong's filter skips scanning the Hebrew OT database and vice
    versa; mixed or morphology-only queries scan all installed databases."""
    both = [interlinear_data.GREEK, interlinear_data.HEBREW]
    monkeypatch.setattr(interlinear_data, 'module_names', lambda: both)

    f_grk, _ = search_query.split_filters('strong:G26')
    assert lemma_index._target_modules(f_grk) == [interlinear_data.GREEK]

    f_heb, _ = search_query.split_filters('strong:H430')
    assert lemma_index._target_modules(f_heb) == [interlinear_data.HEBREW]

    f_or, _ = search_query.split_filters('strong:G26 OR strong:H430')
    assert lemma_index._target_modules(f_or) == both

    f_morph, _ = search_query.split_filters('morph:N-NSM')
    assert lemma_index._target_modules(f_morph) == both


def test_catena_and_imagery_open_paths_with_uri_special_chars(tmp_path, monkeypatch):
    """SQLite URI paths containing `#` or `?` must be percent-escaped so
    read-only mode opens the file rather than truncating the path."""
    special = tmp_path / 'dir#1?test'
    special.mkdir()
    catena_db = special / 'catena.db'
    conn = sqlite3.connect(str(catena_db))
    conn.execute('CREATE TABLE quotes (id INTEGER)')
    conn.commit()
    conn.close()

    imagery_db = special / 'imagery.db'
    conn = sqlite3.connect(str(imagery_db))
    conn.execute('CREATE TABLE images (id INTEGER)')
    conn.commit()
    conn.close()

    monkeypatch.setattr(catena_bridge.paths, 'catena_db_path', lambda: str(catena_db))
    catena_bridge._reset()
    assert catena_bridge._db() is not None
    catena_bridge._reset()

    monkeypatch.setattr(imagery_bridge.paths, 'imagery_db_path', lambda: str(imagery_db))
    imagery_bridge._reset()
    assert imagery_bridge._db() is not None
    imagery_bridge._reset()


def test_ebible_db_reopens_when_path_changes_and_fastpaths_v5(tmp_path, monkeypatch):
    """Thread-local connection follows `_DB` changes and skips DDL on an
    already-v5 database."""
    db_a = str(tmp_path / 'a.db')
    db_b = str(tmp_path / 'b.db')
    monkeypatch.setattr(ebible_bridge, '_DB', db_a)
    c1 = ebible_bridge._db()
    assert c1.execute('PRAGMA user_version').fetchone()[0] == 5

    # Switching `_DB` must open the new path rather than reuse `c1`.
    monkeypatch.setattr(ebible_bridge, '_DB', db_b)
    c2 = ebible_bridge._db()
    assert c2 is not c1
    assert c2.execute('PRAGMA user_version').fetchone()[0] == 5

    # Fresh thread-local open of already-v5 `db_a` hits the fast path cleanly.
    ebible_bridge._conn_local.conn = None
    ebible_bridge._conn_local.path = None
    monkeypatch.setattr(ebible_bridge, '_DB', db_a)
    c3 = ebible_bridge._db()
    assert c3.execute('SELECT count(*) FROM translations').fetchone()[0] == 0


def test_i18n_env_cache_tracks_os_environ_mutations(monkeypatch):
    """Direct bytes-env lookup in i18n._env still detects monkeypatch.setenv."""
    monkeypatch.setenv('LANGUAGE', 'en')
    assert i18n._('Genesis') == 'Genesis'
    assert i18n.month_name(1) == 'January'
    assert i18n.month_abbr(5) == 'May'
    k1 = i18n._env()
    monkeypatch.setenv('LANGUAGE', 'es')
    k2 = i18n._env()
    assert k1 != k2
    with pytest.raises(IndexError):
        i18n.month_name(13)


def test_transfer_ensure_space_resolves_relative_path(tmp_path, monkeypatch):
    """ensure_space checks the mount of the resolved path, not bare '/'."""
    seen = []
    real_usage = transfer.shutil.disk_usage

    def spy_usage(p):
        seen.append(p)
        return SimpleNamespace(free=10**12)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(transfer.shutil, 'disk_usage', spy_usage)
    transfer.ensure_space('nested/nonexistent/file.zip', 1024)
    assert seen == [str(tmp_path)]
    assert real_usage is not None
