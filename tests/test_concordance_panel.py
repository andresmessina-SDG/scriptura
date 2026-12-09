"""The concordance's controls — the parts a data-layer test cannot see.

The scope pair is two hand-linked ToggleButtons, and GTK4 has no radio
group for them. Everything here is about that pair telling the truth
about what is in the list below it.
"""
import pytest

import lexicon_panel


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')


@pytest.fixture
def panel(display):
    return lexicon_panel.LexiconPanel()


def _state(p):
    return (p._ws_scope, p._scope_book_btn.get_active(),
            p._scope_bible_btn.get_active())


def test_the_scope_starts_on_this_book(panel):
    assert _state(panel) == ('book', True, False)


def test_switching_scope_moves_both_buttons_with_it(panel):
    """Measured before the re-entrancy guard: turning the other button
    off re-entered the handler with the old scope still in place, read
    the pair as 'both off' and lit the button the reader had just left.
    The list went whole-Bible with *This book* still lit — the controls
    lying about what was below them."""
    panel._scope_bible_btn.set_active(True)
    assert _state(panel) == ('bible', False, True)
    panel._scope_book_btn.set_active(True)
    assert _state(panel) == ('book', True, False)


def test_the_pair_is_never_left_with_no_answer(panel):
    """Clicking the lit button again keeps it lit — a scope of neither
    would leave the scan with nothing to read."""
    panel._scope_book_btn.set_active(False)
    assert _state(panel) == ('book', True, False)


def test_clearing_the_list_clears_the_page_backlog(panel):
    """`show_loading` clears between two words. A previous whole-Bible
    scan's pending matches left behind would page into the next word."""
    panel._ws_pending = [('John', 3, 16, 'x')] * 5
    panel._ws_room = 0
    panel._clear_ws()
    assert panel._ws_pending == []
    assert panel._ws_room == lexicon_panel._WS_ROW_CAP


def test_dynamic_tags_are_cleared_between_entries(panel):
    table = panel._def_buf.get_tag_table()
    panel._current_strong = 'G26'
    panel._render_def('see Mat.8:8 and G3056', heuristic_refs=False)
    assert table.lookup('sref:Matthew:8:8') is not None
    assert table.lookup('strg:G3056') is not None
    panel._render_def('see Jhn.3:16', heuristic_refs=False)
    assert table.lookup('sref:Matthew:8:8') is None
    assert table.lookup('strg:G3056') is None
    assert table.lookup('sref:John:3:16') is not None


def test_more_row_updates_in_place_when_page_is_full(panel):
    panel._ws_room = 0
    panel._ws_pending = [('John', 3, 16, 'a'), ('John', 3, 17, 'b')]
    panel._build_ws_page('book')
    row1 = panel._ws_more_row
    btn1 = panel._ws_more_btn
    assert row1 is not None and '2' in btn1.get_label()
    panel._ws_pending.append(('John', 3, 18, 'c'))
    panel._build_ws_page('book')
    assert panel._ws_more_row is row1
    assert panel._ws_more_btn is btn1
    assert '3' in btn1.get_label()


def test_hide_and_unrealize_cancel_divider_timer(panel):
    panel._reveal_if_hidden()
    assert panel._pos_timer != 0
    panel.hide()
    assert panel._pos_timer == 0
