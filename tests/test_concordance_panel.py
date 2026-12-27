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
    panel._render_def('see Mat.8:8 and G3056')
    assert table.lookup('sref:Matthew:8:8') is not None
    assert table.lookup('strg:G3056') is not None
    panel._render_def('see Jhn.3:16')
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


def test_large_text_reaches_the_small_labels_not_the_panels_width(panel):
    """Sized in px, the scope row and the depth link stood still under Large
    Text. Sized to follow it, the row on one line made the pane wider."""
    from gi.repository import Gdk, Gtk
    css = Gtk.CssProvider()
    css.load_from_path('data/style.css')
    display, settings = Gdk.Display.get_default(), Gtk.Settings.get_default()
    was = settings.get_property('gtk-xft-dpi')
    small = (panel._scope_book_btn, panel._freq_btn, panel._lsj_btn)

    def measured(scale):
        settings.set_property('gtk-xft-dpi', int(96 * 1024 * scale))
        window = Gtk.Window(child=panel)
        window.present()
        heights = [b.get_child().create_pango_layout('X').get_pixel_size()[1]
                   for b in small]
        width = panel.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        window.set_child(None)
        window.destroy()
        return heights, width

    Gtk.StyleContext.add_provider_for_display(
        display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    try:
        heights, width = measured(1)
        larger, wider = measured(1.5)
    finally:
        Gtk.StyleContext.remove_provider_for_display(display, css)
        settings.set_property('gtk-xft-dpi', was)
    assert all(b >= a * 1.3 for a, b in zip(heights, larger)), (heights, larger)
    assert wider == width


def test_a_narrow_spell_does_not_squeeze_the_definition_for_good(panel):
    """At its narrowest the definition is at its minimum width, and a guard
    against a collapsed divider took that for one and kept the ratio."""
    from gi.repository import Gtk
    window = Gtk.Window(child=panel)
    panel.set_visible(True)
    window.present()
    split = panel._h_paned

    def split_at(width):
        split.allocate(width, 200, -1, None)
        return split.get_position()
    try:
        wide = split_at(670)
        assert split_at(360) < 120 < wide
        assert split_at(670) == wide
    finally:
        window.set_child(None)
        window.destroy()


# ── The entry's links, the way back and the narrow pane ──────────────────────

def _entry(panel, number, text, monkeypatch, **kwargs):
    monkeypatch.setattr(panel, '_load_word_study', lambda _n: None)
    panel._current_strong = number
    panel.show(number, text, **kwargs)


def test_numbers_and_verses_become_links_in_order(panel, monkeypatch):
    _entry(panel, 'G25', 'word\nfrom H2616; see Mat.8:8, 10 and G0026, G0',
           monkeypatch)
    assert [name for _s, _e, name in panel._links] == [
        'strg:H2616', 'sref:Matthew:8:8', 'sref:Matthew:8:10', 'strg:G26']


def test_a_line_that_opens_in_hebrew_still_reads_from_the_left(
        panel, monkeypatch):
    from lexicon_panel import _html_to_markup
    out = _html_to_markup('<b>[\u2068רָעָה\u2069]</b>\n1. \u2068רָעָה\u2069 x\nto רָעָה',
                          False).split('\n')
    assert [line.startswith('\u200e') for line in out] == [True, True, False]
    _entry(panel, 'H7462', 'רָעָה\nto tend a flock', monkeypatch)
    assert panel.collected_gloss().startswith('\u200eרָעָה (H7462) — to tend')


def test_a_link_the_entry_names_loses_its_marks(panel, monkeypatch):
    _entry(panel, 'H2742', '<b>x</b>\nonly <a ref="Joel:3:14">Jo 3:14</a>, '
           'then <a ref="Amos:1:3">Am 1:3</a>.', monkeypatch)
    buf = panel._def_buf
    text = buf.get_text(*buf.get_bounds(), False)
    assert text == 'x\nonly Jo 3:14, then Am 1:3.'
    assert [(text[s:e], name) for s, e, name in panel._links] == [
        ('Jo 3:14', 'sref:Joel:3:14'), ('Am 1:3', 'sref:Amos:1:3')]


def test_tab_walks_the_links_and_then_leaves(panel, monkeypatch):
    from gi.repository import Gdk
    opened = []
    monkeypatch.setattr(panel, '_open_link', lambda name, _it: opened.append(name))
    _entry(panel, 'G25', 'word\nfrom G25 and G26', monkeypatch)

    def press(key, state=Gdk.ModifierType(0)):
        return panel._on_def_key(None, key, 0, state)
    assert not press(Gdk.KEY_Return)            # on no link yet
    assert press(Gdk.KEY_Tab) and press(Gdk.KEY_Tab)
    assert press(Gdk.KEY_Return) and opened == ['strg:G26']
    assert press(Gdk.KEY_ISO_Left_Tab) and panel._link_at == 0
    assert not press(Gdk.KEY_ISO_Left_Tab)      # back out of the entry
    press(Gdk.KEY_Tab), press(Gdk.KEY_Tab)
    assert not press(Gdk.KEY_Tab)               # and on past the last
    assert not press(Gdk.KEY_Tab, Gdk.ModifierType.CONTROL_MASK)


def test_a_double_click_on_a_link_files_one_entry(panel, monkeypatch):
    """The second press lands before the new entry has: it filed the old
    text under the new number, and Back showed the two together."""
    _entry(panel, 'G26', 'one\nfrom G25', monkeypatch)
    monkeypatch.setattr(panel, '_fetch_entry', lambda _n: None)
    panel._navigate_to('G25')
    panel._navigate_to('G25')
    assert [entry[0] for entry in panel._history] == ['G26']
    panel._on_back(None)
    assert panel._current_strong == 'G26' and not panel._history


def test_a_low_window_does_not_cut_the_verses(panel):
    from gi.repository import Gtk
    fold = panel._tabs.get_parent().get_parent()
    panel._set_narrow(True)
    panel._tabs.set_active_name('verses')
    needs = fold.get_child().measure(Gtk.Orientation.VERTICAL, -1)[0]
    assert needs <= fold.measure(Gtk.Orientation.VERTICAL, -1)[0]


def test_back_restores_the_entry_as_it_was(panel, monkeypatch):
    morph = 'robinson:N-NSF'
    _entry(panel, 'G26', 'one\nfrom G25', monkeypatch, morph=morph,
           phrase_chain=['G26', 'G3588'], phrase_text='the love')
    title, parsing = panel._title.get_text(), panel._morph_lbl.get_text()
    assert 'the love' in title and parsing
    monkeypatch.setattr(panel, '_fetch_entry',
                        lambda n: panel._show_content(n, 'two\nto love'))
    panel._navigate_to('G25')
    assert panel._morph_lbl.get_text() == ''
    panel._on_back(None)
    assert panel._title.get_text() == title
    assert panel._morph_lbl.get_text() == parsing
    assert not panel._back_btn.get_sensitive()


def test_a_missing_entry_is_told_from_a_missing_lexicon(panel, monkeypatch):
    import dictionary_lookup
    buf = panel._def_buf
    for installed, words in ((True, 'not found'), (False, 'Install')):
        monkeypatch.setattr(dictionary_lookup, 'has_strong_lexicon',
                            lambda _n, yes=installed: yes)
        _entry(panel, 'G5999', None, monkeypatch)
        assert words in buf.get_text(*buf.get_bounds(), False)
        assert panel.collected_gloss() == ''
        assert not panel._collect_btn.get_visible()


def test_the_way_to_a_parsing_shows_only_where_nothing_can_give_one(
        panel, monkeypatch):
    import word_morphology
    for source in (True, False):
        monkeypatch.setattr(word_morphology, 'has_source',
                            lambda _n, yes=source: yes)
        _entry(panel, 'G26', 'one\ntwo', monkeypatch)
        assert panel._morph_btn.get_visible() is not source
    _entry(panel, 'G26', 'one\ntwo', monkeypatch, morph='robinson:N-NSF')
    assert not panel._morph_btn.get_visible()


def test_several_forms_in_a_verse_say_so(panel, monkeypatch):
    _entry(panel, 'G26', 'one\ntwo', monkeypatch,
           morph='robinson:N-NSF|robinson:N-ASF')
    assert panel._morph_lbl.get_tooltip_text()
    _entry(panel, 'G26', 'one\ntwo', monkeypatch, morph='robinson:N-NSF')
    assert not panel._morph_lbl.get_tooltip_text()


def test_a_narrow_pane_shows_one_half_at_a_time(panel):
    panel._set_narrow(True)
    assert panel._def_box.get_visible() and not panel._ws_box.get_visible()
    panel._tabs.set_active_name('verses')
    assert panel._ws_box.get_visible() and not panel._def_box.get_visible()
    panel._set_narrow(False)
    assert panel._def_box.get_visible() and panel._ws_box.get_visible()


def test_the_whole_bible_is_read_from_the_module_itself(panel, monkeypatch):
    import sword_bridge
    asked = []

    def tagged(module, book, number):
        asked.append((module, number))
        return {'John': [3, 15], 'Romans': [5]}.get(book, [])
    monkeypatch.setattr(sword_bridge, 'tagged_chapters', tagged)
    monkeypatch.setattr(sword_bridge, 'module_books', lambda _m: ())
    steps = list(panel._ws_chapters('G0026', 'John', 'KJV', 'bible'))
    assert len(steps) == 66 and set(asked) == {('KJV', 'G26')}
    assert [p for _n, _b, places in steps for p in places] == [
        ('John', 3), ('John', 15), ('Romans', 5)]
