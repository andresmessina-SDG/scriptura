"""Regression tests for data integrity, corrupt-file resilience, threading
guards, and widget/window lifecycle cleanup."""

import datetime
import gzip
import sqlite3
import types
import weakref

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gdk, GLib, Gtk
import pytest

import annotation_dialogs
import annotations
import archaeology_reader
import backup
import bookmarks
import catechism
import crossref_sources
import devotional_audio
import ebible_bridge
import imagery_browse
import inks
import interlinear_data
import journal_import
import lexicon_data
import main
import module_store
import mpris
import pane_peek
import pane_search
import reading_plans
import search_query
import settings
import sword_bridge
import transfer
import updates
import verse_articles
import word_links


@pytest.fixture
def display():
    if Gdk.Display.get_default() is None:
        pytest.skip('no display available')


# ── 1. Session-end flushes even during active downloads ──────────────────────

def test_session_end_sets_quit_anyway_before_closing():
    events = []

    class _Win:
        def __init__(self):
            self._quit_anyway = False

        def close(self):
            events.append(('close', self._quit_anyway))

    class _App:
        def get_windows(self):
            return [win]

        def quit(self):
            events.append(('quit',))

    win = _Win()
    main._on_session_end(_App())
    assert events == [('close', True), ('quit',)]


# ── 2. Note dialogs save to the chapter they opened on ───────────────────────

def test_verse_note_saves_to_captured_chapter_after_navigation(
        monkeypatch, tmp_path, display):
    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE',
                        str(tmp_path / 'annotations.json'))
    monkeypatch.setattr(annotations, '_cache', None)

    refreshed = []

    class _Pane:
        module = 'KJV'
        book = 'John'
        chapter = 3

        def _refresh_verse_annotation(self, v):
            refreshed.append((self.book, self.chapter, v))

    pane = _Pane()
    buf = Gtk.TextBuffer()
    buf.set_text('Note for John 3:16')
    tags = Gtk.Entry()
    tags.set_text('grace')

    # Simulate navigation before autosave fires.
    pane.book = 'Romans'
    pane.chapter = 8
    annotation_dialogs._save_note_window(
        pane, 'KJV', 'John', 3, 16, buf, tags)

    john = annotations.get_annotations('KJV', 'John', 3)
    romans = annotations.get_annotations('KJV', 'Romans', 8)
    assert john['16']['note'] == 'Note for John 3:16'
    assert john['16']['tags'] == ['grace']
    assert '16' not in romans
    assert refreshed == []


def test_chapter_note_saves_to_captured_chapter_after_navigation(
        monkeypatch, tmp_path, display):
    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE',
                        str(tmp_path / 'annotations.json'))
    monkeypatch.setattr(annotations, '_cache', None)

    updated = []

    class _Pane:
        module = 'KJV'
        book = 'John'
        chapter = 3

        def _update_chapter_note_indicator(self):
            updated.append((self.book, self.chapter))

    pane = _Pane()
    buf = Gtk.TextBuffer()
    buf.set_text('John 3 summary')
    tags = Gtk.Entry()

    pane.book = 'Romans'
    pane.chapter = 8
    annotation_dialogs._save_chapter_note(
        pane, 'KJV', 'John', 3, buf, tags)

    assert annotations.get_chapter_note('KJV', 'John', 3) == 'John 3 summary'
    assert annotations.get_chapter_note('KJV', 'Romans', 8) is None
    assert updated == []


# ── 3. Archaeology card delivery guards stale gen / dead reader ──────────────

def test_archaeology_deliver_card_ignores_dead_or_stale_reader():
    class _Done:
        def cancelled(self):
            return False

        def exception(self):
            return None

        def result(self):
            return object()

    class _Cancelled:
        def cancelled(self):
            return True

        def exception(self):
            raise AssertionError('must not inspect cancelled future')

    dead = weakref.ref(type('_R', (), {})())
    assert archaeology_reader.ArchaeologyReader._deliver_card(
        dead, 1, _Done()) == GLib.SOURCE_REMOVE

    painted = []

    class _Pic:
        def get_root(self):
            return None

        def set_paintable(self, tex):
            painted.append(tex)

    class _Reader:
        _decode_gen = 2
        _pending_cards = {1: (2, _Pic()), 2: (2, _Pic())}

    reader = _Reader()
    assert archaeology_reader.ArchaeologyReader._deliver_card(
        weakref.ref(reader), 1, _Done()) == GLib.SOURCE_REMOVE
    assert archaeology_reader.ArchaeologyReader._deliver_card(
        weakref.ref(reader), 2, _Cancelled()) == GLib.SOURCE_REMOVE
    assert painted == []


# ── 4. eBible versification lookup locks SWORD access ────────────────────────

def test_ebible_verse_max_profile_holds_sword_lock(monkeypatch):
    held = []

    class _Lock:
        def __enter__(self):
            held.append('enter')
            return self

        def __exit__(self, *_a):
            held.append('exit')

    monkeypatch.setattr(sword_bridge, '_lock', _Lock())
    monkeypatch.setattr(ebible_bridge, '_verse_max_cache', {})
    monkeypatch.setattr(ebible_bridge, '_canonical_books', lambda: ['Genesis'])
    out = ebible_bridge._verse_max_profile('KJV')
    assert ('Genesis', 1) in out
    assert held == ['enter', 'exit']


# ── 5. Corrupt interlinear / lexicon SQLite databases do not crash ───────────

def test_corrupt_interlinear_db_returns_empty(monkeypatch, tmp_path):
    bad = tmp_path / 'corrupt_greek.db'
    bad.write_bytes(b'not a sqlite file')
    monkeypatch.setitem(
        interlinear_data._DB_FILES, interlinear_data.GREEK, str(bad))
    interlinear_data._needs_rebuild_cache.clear()
    interlinear_data._chapter_count_cache.clear()
    interlinear_data._migrated.discard(interlinear_data.GREEK)
    try:
        assert interlinear_data.needs_rebuild(interlinear_data.GREEK) is False
        assert interlinear_data.load_chapter(
            interlinear_data.GREEK, 'John', 3) == []
        assert interlinear_data.load_chapter_full(
            interlinear_data.GREEK, 'John', 3) == []
        assert interlinear_data.chapter_variants(
            interlinear_data.GREEK, 'John', 3) == []
        assert interlinear_data.chapter_count(
            interlinear_data.GREEK, 'John') == 0
    finally:
        interlinear_data._close_thread_conn(interlinear_data.GREEK)


def test_corrupt_lexicon_db_returns_none(monkeypatch, tmp_path):
    bad = tmp_path / 'corrupt_lexicon.db'
    bad.write_bytes(b'not a sqlite file')
    monkeypatch.setattr(lexicon_data, '_DB_FILE', str(bad))
    try:
        assert lexicon_data.lookup_brief('G3056') is None
        assert lexicon_data.lookup_lsj('G3056') is None
        assert lexicon_data.has_brief('G3056') is False
        assert lexicon_data.has_lsj('G3056') is False
    finally:
        lexicon_data._close_thread_conn()


# ── 6. Detached label / parent does not crash pane_peek ──────────────────────

def test_pane_peek_ignores_unrooted_label_and_parent(display):
    called = []
    peek = types.SimpleNamespace(
        show_dict_popup_at=lambda *a: called.append(a),
        pop=None,
        _dict_user_closed=False,
        _dict_arm_reveal=lambda _p: called.append('arm'),
    )
    lbl = Gtk.Label(label='grace')
    lbl.set_selectable(True)
    lbl.select_region(0, 5)
    assert pane_peek.PeekController._label_dict_lookup(
        peek, lbl, 5, 5) == GLib.SOURCE_REMOVE
    assert called == []

    pop = Gtk.Popover()
    pop.set_parent(lbl)
    peek.pop = pop
    assert pane_peek.PeekController._dict_reshow(peek, pop) == GLib.SOURCE_REMOVE
    assert not pop.get_visible()
    pop.unparent()


# ── 7. Smooth.do_snapshot handles native without a surface ───────────────────

def test_smooth_snapshot_tolerates_none_surface(display):
    class _Native:
        def get_surface(self):
            return None

    class _Widget:
        def get_native(self):
            return _Native()

    widget = _Widget()
    tex = Gdk.MemoryTexture.new(
        4, 4, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(b'\x00' * 64), 16)
    sm = imagery_browse.Smooth(tex, widget)
    sm.do_snapshot(Gtk.Snapshot(), 2.0, 2.0)


# ── 8. Malformed settings values stay safe ───────────────────────────────────

@pytest.mark.parametrize('val', [float('nan'), float('inf'), float('-inf')])
def test_settings_rejects_non_finite_floats(val):
    assert settings._fits(val, 12.5) is False


def test_dropcap_color_rejects_invalid_hex(monkeypatch):
    monkeypatch.setattr(settings, '_cache', {'dropcap_color': '<bad>"quote'})
    assert inks.dropcap_color_hex(False) == inks.DROPCAP_GOLD_LIGHT
    assert inks.dropcap_color_hex(True) == inks.DROPCAP_GOLD_DARK


def test_catechism_question_handles_non_string_start():
    q = catechism.question_for(datetime.date(2026, 12, 26), 12345)
    assert 'q' in q and 'a' in q


def test_updates_pending_ignores_non_string_entries(monkeypatch):
    monkeypatch.setattr(
        settings, '_cache', {'module_updates': ['sword:KJV', {'bad': 1}, 42]})
    assert updates.pending() == {'sword:KJV'}


# ── 9. Corrupt JSON sidecars, deflate errors, NUL query, extreme mtime ───────

def test_reading_plans_survives_null_sections(monkeypatch):
    monkeypatch.setattr(
        reading_plans, '_cache',
        {'plan_id': 'mcheyne', 'start_dates': None, 'completed': None})
    assert reading_plans.get_active() == ('mcheyne', None)
    assert reading_plans.get_completed('mcheyne') == set()
    assert reading_plans.progress('mcheyne') == (None, [])


def test_transfer_partial_survives_malformed_meta(tmp_path):
    part = tmp_path / 'pack.part'
    part.write_bytes(b'1234')
    (tmp_path / 'pack.part.json').write_text('null', encoding='utf-8')
    assert transfer.partial(str(part)) is None
    (tmp_path / 'pack.part.json').write_text(
        '{"sizes": [null, "bad"]}', encoding='utf-8')
    assert transfer.partial(str(part)) is None


def test_module_source_survives_null_json(monkeypatch, tmp_path):
    (tmp_path / module_store._SOURCES_FILE).write_text('null', encoding='utf-8')
    monkeypatch.setattr(module_store, '_shadow_path', lambda: str(tmp_path))
    assert module_store._module_source('KJV') is None


def test_devotional_index_survives_null_json(monkeypatch, tmp_path):
    idx = tmp_path / 'idx.json'
    idx.write_text('null', encoding='utf-8')
    monkeypatch.setattr(devotional_audio, '_index_path', lambda _f='': str(idx))
    devotional_audio._index_cache.clear()
    assert devotional_audio._load_index() == {}


def test_word_links_survives_corrupt_deflate(monkeypatch, tmp_path):
    good = gzip.compress(b'Genesis\t1\t1\tH430\tgod\n')
    corrupt = good[:10] + b'\xff' * 8 + good[-8:]
    (tmp_path / word_links.LINKS_FILE).write_bytes(corrupt)
    monkeypatch.setattr(sword_bridge, 'module_data_path', lambda _m: str(tmp_path))
    word_links._links.clear()
    assert word_links._load('FakeMod') == {}


def test_search_query_strips_nul_bytes_for_fts5():
    match = search_query.build_match('God\x00foo')
    assert match is not None and '\x00' not in match
    conn = sqlite3.connect(':memory:')
    conn.execute("CREATE VIRTUAL TABLE verses USING fts5(content, tokenize='unicode61')")
    conn.execute("INSERT INTO verses VALUES ('Godfoo')")
    rows = conn.execute(
        'SELECT content FROM verses WHERE verses MATCH ?', (match,)).fetchall()
    assert rows == [('Godfoo',)]


def test_journal_import_survives_extreme_mtime():
    entry = journal_import.read('Hello world', 'note.md', modified=1e20)
    assert entry is not None
    assert entry['date'] == datetime.date.today().isoformat()


def test_verse_articles_survives_swmgr_failure(monkeypatch):
    def _boom():
        raise RuntimeError('broken sword')

    monkeypatch.setattr(verse_articles.Sword, 'SWMgr', _boom)
    assert verse_articles._walk('Eastons') == ([], 0)
    assert verse_articles.article_text('Eastons', 'GRACE') == ''


# ── 12. Hardening: pane_search, mpris, bookmarks/settings save, backup ───────

def test_pane_search_clear_tolerates_missing_buffer():
    cleared = []
    fake = types.SimpleNamespace(
        _matches=[1],
        _idx=0,
        _clear_book=lambda: cleared.append('book'),
        _status=types.SimpleNamespace(set_text=lambda _t: None),
        _prev_btn=types.SimpleNamespace(set_sensitive=lambda _v: None),
        _next_btn=types.SimpleNamespace(set_sensitive=lambda _v: None),
        _pane=types.SimpleNamespace(),
        _clear_hl_tags=lambda _b: True,
    )
    pane_search.PaneSearch._clear(fake)
    assert cleared == ['book']


def test_mpris_on_call_returns_dbus_error_when_handler_raises():
    errors = []

    class _Inv:
        def return_value(self, _v):
            raise AssertionError('should not succeed')

        def return_dbus_error(self, name, msg):
            errors.append((name, msg))

    bus = mpris._Bus()
    bus._reading = mpris.Reading(
        title='Psalm 23', artist='', player=None,
        on_play=lambda: (_ for _ in ()).throw(RuntimeError('boom')),
        on_pause=lambda: None, on_stop=lambda: None)
    bus._on_call(None, ':1', mpris.OBJECT_PATH, mpris.PLAYER_IFACE,
                 'Play', GLib.Variant('()', ()), _Inv())
    assert errors == [('org.freedesktop.DBus.Error.Failed', 'boom')]


def test_stores_remove_tmp_on_replace_failure(monkeypatch, tmp_path):
    bm_path = tmp_path / 'bookmarks.json'
    monkeypatch.setattr(bookmarks, '_FILE', str(bm_path))
    rp_path = tmp_path / 'reading_plans.json'
    monkeypatch.setattr(reading_plans, '_FILE', str(rp_path))
    monkeypatch.setattr(bookmarks.os, 'replace',
                        lambda _a, _b: (_ for _ in ()).throw(OSError('disk full')))
    assert bookmarks._save([]) is False
    assert not (tmp_path / 'bookmarks.json.tmp').exists()
    assert reading_plans._save({}) is False
    assert not (tmp_path / 'reading_plans.json.tmp').exists()


@pytest.mark.parametrize('bad_payload', [
    {'format': backup.FORMAT, 'version': backup.VERSION,
     'bookmarks': [{'book': 123, 'chapter': 'bad'}]},
    {'format': backup.FORMAT, 'version': backup.VERSION,
     'bookmarks': [{'book': 'John', 'chapter': 0}]},
    {'format': backup.FORMAT, 'version': backup.VERSION,
     'reading_plans': {'plan_id': 99}},
    {'format': backup.FORMAT, 'version': backup.VERSION,
     'reading_plans': {'start_dates': {'mcheyne': 12345}}},
])
def test_backup_validate_rejects_malformed_bookmarks_and_plans(bad_payload):
    with pytest.raises(ValueError, match='damaged'):
        backup.validate(bad_payload)


def test_mpris_on_call_does_not_double_reply_when_changed_raises():
    replies = []
    errors = []

    class _Inv:
        def return_value(self, v):
            replies.append(v)

        def return_dbus_error(self, name, msg):
            errors.append((name, msg))

    bus = mpris._Bus()
    bus.changed = lambda: (_ for _ in ()).throw(RuntimeError('emit failed'))
    bus._on_call(None, ':1', mpris.OBJECT_PATH, mpris.PLAYER_IFACE,
                 'Play', GLib.Variant('()', ()), _Inv())
    assert replies == [None]
    assert errors == []


def test_pane_fetch_error_releases_hold_without_clobbering_switched_module():
    import pane as pane_mod
    events = []
    fake = types.SimpleNamespace(
        _module='Catena',
        _render_pending=True,
        _scroll=types.SimpleNamespace(unveil=lambda: events.append('unveil')),
        _reading_scroll=types.SimpleNamespace(
            release_scroll_hold=lambda: events.append('release_hold')),
        _buffer=types.SimpleNamespace(get_char_count=lambda: 0),
        _show_status_page=lambda *_a: events.append('status'),
    )
    pane_mod.BiblePane._on_chapter_fetch_error(
        fake, 'KJVA', 'John', 3, RuntimeError('boom'))
    assert fake._render_pending is False
    assert events == ['unveil', 'release_hold']


def test_crossref_thompson_uses_private_manager_and_handles_init_error(monkeypatch):
    def _boom():
        raise RuntimeError('no sword')

    monkeypatch.setattr(crossref_sources, '_thompson', None)
    monkeypatch.setattr(crossref_sources, '_DEFAULT_MGR', sword_bridge.mgr)
    monkeypatch.setattr(crossref_sources.Sword, 'SWMgr', _boom)
    crossref_sources._load_thompson('TCR')
    assert crossref_sources._thompson is None
