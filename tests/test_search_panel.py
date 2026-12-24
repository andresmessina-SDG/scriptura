"""Tests for the pure search-history helpers in search_panel.py — save,
load, per-entry delete, clear, dedupe, and the size cap. _HISTORY_FILE is
redirected to a tmp file per test; no GTK widgets are constructed."""

import pytest

import search_panel


@pytest.fixture(autouse=True)
def tmp_history(tmp_path, monkeypatch):
    monkeypatch.setattr(search_panel, '_HISTORY_FILE', str(tmp_path / 'history.json'))


def test_save_and_load_roundtrip():
    search_panel._save_history('grace', 'KJV')
    assert search_panel._load_history() == [{'query': 'grace', 'module': 'KJV'}]


def test_most_recent_first():
    search_panel._save_history('a', 'KJV')
    search_panel._save_history('b', 'KJV')
    assert [e['query'] for e in search_panel._load_history()] == ['b', 'a']


def test_dedupe_moves_to_front():
    search_panel._save_history('a', 'KJV')
    search_panel._save_history('b', 'KJV')
    search_panel._save_history('a', 'KJV')
    hist = search_panel._load_history()
    assert [e['query'] for e in hist] == ['a', 'b']
    assert len(hist) == 2


def test_cap_at_max():
    for i in range(search_panel._HISTORY_MAX + 5):
        search_panel._save_history(f'q{i}', 'KJV')
    assert len(search_panel._load_history()) == search_panel._HISTORY_MAX


def test_delete_one_entry():
    search_panel._save_history('a', 'KJV')
    search_panel._save_history('b', 'KJV')
    search_panel._delete_history({'query': 'a', 'module': 'KJV'})
    assert [e['query'] for e in search_panel._load_history()] == ['b']


def test_delete_only_matches_same_module():
    search_panel._save_history('a', 'KJV')
    search_panel._save_history('a', 'ESV')
    search_panel._delete_history({'query': 'a', 'module': 'KJV'})
    assert search_panel._load_history() == [{'query': 'a', 'module': 'ESV'}]


def test_clear_history():
    search_panel._save_history('a', 'KJV')
    search_panel._save_history('b', 'KJV')
    search_panel._clear_history()
    assert search_panel._load_history() == []


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: builds SearchPanel widgets')


def test_clearing_entry_cancels_search_and_hides_word_header(display):
    from gi.repository import Gtk
    panel = search_panel.SearchPanel(
        on_result_clicked=lambda *a: None, on_close=lambda: None)
    cancelled = []
    panel._runner.cancel = lambda: cancelled.append(True)
    panel._word_box.append(Gtk.Label(label='agape'))
    panel._word_box.set_visible(True)
    panel._delayed_spinner.start()
    prev_gen = panel._search_gen

    panel._entry.set_text('')
    panel._on_entry_changed(panel._entry)

    assert cancelled == [True]
    assert panel._search_gen > prev_gen
    assert not panel._word_box.get_visible()
    assert panel._word_box.get_first_child() is None


def test_stale_indexing_status_is_ignored(display):
    panel = search_panel.SearchPanel(
        on_result_clicked=lambda *a: None, on_close=lambda: None)
    panel._search_gen = 3
    panel._count_label.set_text('10 verses found')
    panel._update_indexing_status(2, 'Building search index…', True)
    assert panel._count_label.get_text() == '10 verses found'
    assert not panel._spinner.get_visible()

    panel._update_indexing_status(3, 'Building search index…', True)
    assert panel._count_label.get_text() == 'Building search index…'
    assert panel._spinner.get_visible()


def test_current_module_tracks_dropdown_snapshot(display, monkeypatch):
    modules = ['KJV', 'WEB']
    monkeypatch.setattr(search_panel, '_searchable_modules', lambda: list(modules))
    monkeypatch.setattr(search_panel.module_labels, 'display_name', lambda n: n)
    panel = search_panel.SearchPanel(
        on_result_clicked=lambda *a: None, on_close=lambda: None)
    panel.set_module('WEB')
    assert panel._current_module() == 'WEB'
    # Removing a module from the backend must not shift the selected key until
    # the dropdown model is refreshed.
    modules.pop(0)
    assert panel._current_module() == 'WEB'


def test_unrealize_cancels_runner_and_pending_idles(display):
    panel = search_panel.SearchPanel(
        on_result_clicked=lambda *a: None, on_close=lambda: None)
    cancelled = []
    panel._runner.cancel = lambda: cancelled.append(True)
    panel._populate_results([('John', 3, 16, 'For God so loved')])
    panel._schedule_history_refresh()
    assert panel._populate_idle != 0
    assert panel._history_idle != 0

    panel._on_unrealize(panel)
    assert cancelled == [True]
    assert panel._populate_idle == 0
    assert panel._history_idle == 0
