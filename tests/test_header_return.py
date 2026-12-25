"""The pane header hides while reading on and must come back on the way up.

Hiding it moves the page by its own height, and the app used to ignore every
scroll for 400ms after each step of that move. A quick turn upward was lost
with it, and one that reached the top of the chapter left the header hidden
with nothing left to scroll.
"""
import types

import pytest

gi = pytest.importorskip('gi')
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

import motion  # noqa: E402
from pane_chrome import ChromeController  # noqa: E402
from pane_scroll import ScrollKeeper  # noqa: E402


@pytest.fixture
def page(monkeypatch):
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('no display')
    Adw.init()
    monkeypatch.setattr(motion, 'should_move', lambda: False)
    adj = Gtk.Adjustment(lower=0, upper=10000, page_size=500)
    pane = types.SimpleNamespace(
        _toolbar=Gtk.Box(height_request=34), _toolbar_revealer=Gtk.Revealer(),
        _lex_paned=Gtk.Box(margin_top=34), _reading_anchor=None,
        _capture_scroll_anchor=lambda: None, _content_child=lambda: 'text',
        _reading_scroll=types.SimpleNamespace(get_vadjustment=lambda: adj))
    pane._chrome = ChromeController(pane)
    pane._scroll = ScrollKeeper(pane)
    pane._scroll._schedule_anchor_capture = lambda ms=250: None
    pane._mark_programmatic_scroll = pane._scroll._mark_programmatic_scroll
    adj.connect('value-changed', pane._scroll._on_reading_scroll)

    def scroll(*steps):
        wheel = types.SimpleNamespace(
            get_current_event_state=lambda: Gdk.ModifierType(0))
        for step in steps:
            pane._scroll._on_wheel_input(wheel, 0, step)
            adj.set_value(adj.get_value() + step)
    pane.scroll, pane.adj = scroll, adj
    return pane


def test_a_quick_turn_upward_brings_the_header_back(page):
    page.scroll(*[20] * 10)
    assert not page._chrome.revealed
    page.scroll(-20, -20)
    assert page._chrome.revealed


def test_the_header_is_there_at_the_top_of_the_chapter(page):
    page.scroll(*[20] * 6)
    assert not page._chrome.revealed
    page.scroll(-200)
    assert page._chrome.revealed


def test_the_readers_scroll_wins_over_the_apps_own(page):
    page.scroll(*[20] * 10)
    page._scroll._mark_programmatic_scroll()
    page.adj.set_value(page.adj.get_value() - 100)   # the app's
    assert not page._chrome.revealed
    page.scroll(-20, -20)                            # the reader's
    assert page._chrome.revealed


def test_leaving_the_top_slowly_does_not_flap_the_header(page):
    seen = []
    for _ in range(60):
        page.scroll(3)
        seen.append(page._chrome.revealed)
    assert seen == sorted(seen, reverse=True) and not seen[-1]
