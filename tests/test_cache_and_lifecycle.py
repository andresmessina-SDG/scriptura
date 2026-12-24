"""Regression tests for cache lockstep, error handling, URI escaping, and query scoping."""

import sqlite3
from types import SimpleNamespace

import pytest

import backup
import bible_audio
import bible_family
import catena_bridge
import creeds_view
import devotional
import ebible_bridge
import family_read
import genbook_reader
import i18n
import imagery_bridge
import interlinear_data
import journal
import journal_markup
import lemma_index
import module_positions
import open_data
import passage_export
import plan_session
import search_panel
import search_query
import sermons
import module_search
import sword_bridge
import transfer
import word_links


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
    monkeypatch.setattr(module_search, 'FTS_INDEX_DIR', str(blocker / 'sub'))
    assert module_search._build_module_index('KJV') is False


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


def test_journal_markup_pattern_cache_handles_case_duplicates_and_new_dicts():
    """Mixed-case aliases still hit the compiled regex cache, and distinct
    dicts never collide even when the earlier dict is collected."""
    names = {'John': 'John', 'john': 'John', 'Jn': 'John'}
    p1, f1 = journal_markup._pattern(names)
    p2, f2 = journal_markup._pattern(names)
    assert p1 is p2
    assert f1 is f2
    other = {'Mark': 'Mark', 'mark': 'Mark', 'Mk': 'Mark'}
    p3, _f3 = journal_markup._pattern(other)
    assert p3 is not p1
    assert journal_markup.reference_spans('See Mark 1:1', other) == [
        (4, 12, 'Mark', 1, 1)]


def test_devotional_ref_tag_updates_color_across_theme_switch():
    """Re-rendering the same devotional reference after toggling dark mode
    refreshes the reused `devref:` tag's foreground colour."""
    from gi.repository import Gdk, Gtk
    if Gdk.Display.get_default() is None:
        pytest.skip('no display available')
    buf = Gtk.TextBuffer()
    raw = ('<p><hi type="italic">Quote</hi> '
           '<reference osisRef="Bible:John.3.16">John 3:16</reference></p>')
    devotional.render_osis(buf, raw, dark=False)
    tag = buf.get_tag_table().lookup('devref:John.3.16')
    light_rgba = tag.get_property('foreground-rgba').to_string()

    buf.set_text('')
    devotional.render_osis(buf, raw, dark=True)
    dark_rgba = tag.get_property('foreground-rgba').to_string()
    assert dark_rgba != light_rgba


def test_open_data_edge_cases(tmp_path, monkeypatch):
    """Deuterocanonical books in get_topics, empty TSV files, and reversed
    ranges must return cleanly instead of raising."""
    monkeypatch.setattr(open_data, '_DIR', str(tmp_path))
    monkeypatch.setattr(open_data, '_xref', None)
    monkeypatch.setattr(open_data, '_topics', None)
    (tmp_path / 'cross_references.txt').write_text('', encoding='utf-8')
    (tmp_path / 'topic-scores.txt').write_text('', encoding='utf-8')

    assert open_data.get_cross_refs('Genesis', 1, 1) is None
    assert open_data.get_topics('Tobit', 1, 1) == []
    assert open_data.get_topics('Genesis', 1, 1) == []
    assert open_data._osis_to_vids('Gen.1.5-Gen.1.2') == [
        open_data._vid('Genesis', 1, 5)]


def test_backup_validate_rejects_bool_and_non_positive_version():
    """`version` must be an int >= 1 and <= VERSION; bools are rejected."""
    for bad in (True, False, 0, -1, backup.VERSION + 1):
        with pytest.raises(ValueError):
            backup.validate({'format': backup.FORMAT, 'version': bad})
    ok = backup.validate({'format': backup.FORMAT, 'version': 1})
    assert ok['version'] == 1


def test_module_positions_rejects_bool_and_non_positive_top_verse(monkeypatch):
    """Corrupt boolean or <= 0 `top_verse` values return None."""
    monkeypatch.setattr(module_positions, '_state', {
        'KJV': {'kind': 'verse', 'book': 'Genesis', 'chapter': 1,
                'top_verse': True},
        'ASV': {'kind': 'verse', 'book': 'Genesis', 'chapter': 1,
                'top_verse': 0},
        'WEB': {'kind': 'verse', 'book': 'Genesis', 'chapter': 1,
                'top_verse': 5},
    })
    assert module_positions.get_verse_position('KJV', 'Genesis', 1) is None
    assert module_positions.get_verse_position('ASV', 'Genesis', 1) is None
    assert module_positions.get_verse_position('WEB', 'Genesis', 1) == 5


def test_search_panel_first_prev_lands_on_last_result(monkeypatch):
    """Pressing Shift+F3 before stepping forward must land on the last
    result rather than skipping it to n - 2."""
    navigated = []
    labels = []
    monkeypatch.setattr(search_panel.a11y, 'status',
                        lambda _w, text: labels.append(text))
    fake = SimpleNamespace(
        _results=[('Genesis', 1, 1, 'a'), ('Genesis', 1, 2, 'b'),
                  ('Genesis', 1, 3, 'c')],
        _current_idx=-1,
        _on_result_clicked=lambda b, c, v: navigated.append((b, c, v)),
        _count_label=None,
    )
    assert search_panel.SearchPanel.step_result(fake, prev=True) is True
    assert fake._current_idx == 2
    assert navigated == [('Genesis', 1, 3)]


def test_plan_session_advance_at_done_does_not_overflow():
    """Calling advance() once the session is already at 'done' is a no-op."""
    sess = plan_session.PlanSession('test', 0, [('Genesis', 1, 1, 1, 31)])
    assert sess.step() == 'done'
    sess.advance()
    assert sess.index == 0
    assert sess.chapter == 1


def test_word_links_preserves_g0_key(monkeypatch):
    """Stripping leading zeros from Strong's numbers must keep 'G0' as 'G0'."""
    monkeypatch.setattr(
        word_links, '_load',
        lambda _m: {('John', 1, 1, 'G0'): 'zero', ('John', 1, 1, 'G25'): 'love'})
    assert word_links.key_for('dict', 'John', 1, 1, ['G0']) == 'zero'
    assert word_links.key_for('dict', 'John', 1, 1, ['G0025']) == 'love'


def test_genbook_contents_of_counts_direct_children(monkeypatch):
    """Single-pass child counting matches nested direct-child counts."""
    entries = [
        ('/Book', 'Book', 0),
        ('/Book/Part_1', 'Part_1', 1),
        ('/Book/Part_1/Ch_1', 'Ch_1', 2),
        ('/Book/Part_1/Ch_2', 'Ch_2', 2),
        ('/Book/Part_1/Ch_2/Sec_1', 'Sec_1', 3),
        ('/Book/Part_2', 'Part_2', 1),
    ]
    monkeypatch.setattr(
        genbook_reader.genbooks, 'load_genbook_entry',
        lambda _m, _p: '<p type="x-summary">Brief summary.</p><p>Body.</p>')
    rows = genbook_reader._contents_of('TestBook', entries, '/Book')
    assert rows == [
        ('/Book/Part_1', 'Part 1', 2, ''),
        ('/Book/Part_2', 'Part 2', 0, 'Brief summary.'),
    ]


def test_bible_audio_chapter_url_rejects_bool():
    """`chapter=True` must not resolve as chapter 1."""
    bsb = bible_audio.reading_for_module('BSB')
    assert bsb is not None
    assert bible_audio.chapter_url(bsb, 'Genesis', True) is None
    assert bible_audio.chapter_url(bsb, 'Genesis', False) is None
    assert bible_audio.chapter_url(bsb, 'Genesis', 1) is not None


def test_journal_and_sermons_ignore_boolean_schema_version(tmp_path, monkeypatch):
    """A corrupted boolean `version` falls back to SCHEMA_VERSION."""
    jfile = tmp_path / 'journal.json'
    jfile.write_text('{"version": true, "entries": {}}', encoding='utf-8')
    monkeypatch.setattr(journal, 'JOURNAL_FILE', str(jfile))
    monkeypatch.setattr(journal, '_cache', None)
    assert journal._load()['version'] == journal.SCHEMA_VERSION

    sfile = tmp_path / 'sermons.json'
    sfile.write_text('{"version": false, "sermons": {}}', encoding='utf-8')
    monkeypatch.setattr(sermons, 'SERMONS_FILE', str(sfile))
    monkeypatch.setattr(sermons, '_cache', None)
    assert sermons._load()['version'] == sermons.SCHEMA_VERSION


def test_creeds_view_fit_handles_inverted_bounds():
    """Collapsed strips where hi < lo return [] instead of negative slicing."""
    items = [{'y': 10.0, 'n': 3}, {'y': 20.0, 'n': 1}]
    assert creeds_view.fit(items, gap=14.0, least=10.0, lo=50.0, hi=10.0) == []


def test_bible_family_matches_cached_and_adhoc_records():
    """Cached TOML nodes and ad-hoc dicts both match cleanly."""
    kjv = bible_family.node('kjv')
    assert kjv is not None
    assert bible_family.matches(kjv, 'king james')
    assert not bible_family.matches(kjv, 'douay')
    adhoc = {'id': 'kjv', 'name': 'Custom Translation', 'abbr': 'CT', 'year': 2020}
    assert bible_family.matches(adhoc, 'custom')
    assert not bible_family.matches(adhoc, 'king james')


def test_passage_export_ignores_boolean_sermon_part():
    """A boolean series part must not render as 'part True'."""
    doc = passage_export.build_annotations([{
        'kind': 'sermon',
        'title': 'Grace',
        'series': {'name': 'Romans', 'part': True},
        'anchors': [],
        'body': 'Notes.',
        'tags': [],
        'preached': [],
    }], 'KJV', markdown=True)
    assert 'part True' not in doc
    assert 'Romans' in doc


def test_family_read_marked_matches_shared_words():
    """Precompiled word-key diff keeps changed words full ink and fades shared ones."""
    out = family_read.marked('In the beginning God made', 'In the beginning God created')
    assert '<span alpha="58%">God</span>' in out
    assert 'made' in out and '<span alpha="58%">made</span>' not in out
