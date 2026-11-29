"""The Hymnal window driven without a screen: built, never presented."""
import pytest
from gi.repository import Gdk, GLib, Gtk

Gtk.init_check()
if Gdk.Display.get_default() is None:
    pytest.skip('needs a display: building real GTK widgets without one '
                'segfaults rather than failing',
                allow_module_level=True)

import hymnal
import hymnal_window as hw


def _pump(n=20):
    ctx = GLib.MainContext.default()
    for _ in range(n):
        while ctx.pending():
            ctx.iteration(False)


def _rows(win):
    out, c = [], win._list.get_first_child()
    while c is not None:
        out.append(c)
        c = c.get_next_sibling()
    return out


@pytest.fixture
def win():
    went = []
    w = hw.HymnalWindow(on_navigate=lambda *ref: went.append(ref),
                        appearance=lambda: {'surface': '#f7f4ee', 'ink': '#2b2722',
                                            'family': 'serif', 'font_size': 14})
    w.went = went
    yield w
    w.close()
    w.destroy()


def test_the_list_draws_thirty_then_thirty_more(win):
    assert len(_rows(win)) == hw.PAGE
    assert win._more_box.get_visible()
    win._show_more()
    assert len(_rows(win)) == 2 * hw.PAGE


def test_typing_filters_and_marks_the_match(win):
    win._search.set_text('found')
    win._on_search_changed(win._search)
    rows = _rows(win)
    assert 0 < len(rows) < hw.PAGE
    assert not win._more_box.get_visible()
    assert '<b>Found</b>' in hw._marked('How Firm a Foundation', 'found')


def test_punctuation_alone_is_no_search(win):
    win._search.set_text('—')
    win._on_search_changed(win._search)
    assert len(_rows(win)) == hw.PAGE
    assert 'found' not in win._count.get_label()


def test_no_match_says_so(win):
    win._search.set_text('zzqx')
    win._on_search_changed(win._search)
    assert _rows(win) == []
    assert win._empty.get_visible()


def test_opening_a_hymn_and_its_verse_chip(win):
    h = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    win.open_hymn(h)
    _pump()
    assert win._nav.get_visible_page().get_tag() == 'hymn'
    win._on_ref(None, h['refs'][0])
    assert win.went == [('2 Timothy', 2, 19)]


def test_a_copyrighted_hymn_shows_its_notice(win):
    h = next(x for x in hymnal.hymns() if x['title'] == 'Magnificat')
    assert hw._rights(h) == h['notice']
    pd = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    assert hw._rights(pd).startswith('Public domain.')


def test_a_short_hymn_is_set_large_in_one_column():
    cols, size, pages = hw.plan([7.2, 7.2, 7.2], widest=20.0, width=900, height=600)
    assert cols == 1 and size > 20
    assert pages == [[[0, 1, 2]]]


def test_a_long_hymn_takes_columns_to_stay_in_view():
    heights = [14.4] * 7                  # eight lines of 1.8 px per point
    cols, size, pages = hw.plan(heights, widest=14.0, width=1400, height=700)
    assert cols >= 2 and size >= hw.MIN_PT
    assert len(pages) == 1
    parts = pages[0]
    # every stanza once, in order, never split
    assert [i for p in parts for i in p] == list(range(7))
    tallest = max(sum(heights[i] for i in p) * size + len(p) * hw._STANZA_GAP
                  for p in parts)
    assert tallest <= 700 + 1e-6
    assert (1400 - (cols - 1) * hw._GAP) / cols >= 14.0 * size - 1e-6


def test_a_hymn_too_long_for_one_screen_turns_in_pages():
    """Below MIN_PT nothing is set: a long psalm goes onto pages of whole
    stanzas, in order, each page within the height."""
    heights = [7.2] * 30
    cols, size, pages = hw.plan(heights, widest=20.0, width=900, height=500)
    assert size == hw.MIN_PT and len(pages) > 1
    assert [i for pg in pages for col in pg for i in col] == list(range(30))
    for pg in pages:
        assert len(pg) <= cols
        for col in pg:
            assert sum(heights[i] * size + hw._STANZA_GAP for i in col) <= 500 + 1e-6
    # lines stay whole at that size
    assert (900 - (cols - 1) * hw._GAP) / cols >= 20.0 * size


def test_turning_pages_with_the_pedal_keys(win):
    from gi.repository import Gdk
    psalm = max((x for x in hymnal.hymns() if x['book'] == 'watts'),
                key=lambda x: len(x['stanzas']))
    win.open_hymn(psalm)
    win._planned = (2, hw.MIN_PT, None)
    win._pages = [[[0], [1]], [[2], [3]], [[4]]]
    win._show_page(0)
    assert win._title.get_subtitle()
    assert win._on_key(None, Gdk.KEY_Page_Down, 0, 0) and win._page == 1
    assert win._on_key(None, Gdk.KEY_Right, 0, 0) and win._page == 2
    assert not win.turn(1) and win._page == 2
    win._on_key(None, Gdk.KEY_Page_Up, 0, 0)
    assert win._page == 1
    win._on_key(None, Gdk.KEY_Home, 0, 0)
    assert win._page == 0


def test_the_first_column_is_the_longer():
    assert hw._partition([4] * 7, 2) == [[0, 1, 2, 3], [4, 5, 6]]


def test_rows_tell_two_settings_of_one_hymn_apart():
    """Open Hymnal has "A Mighty Fortress" twice: Hedge's translation on
    the isorhythmic tune, the Church Book's on Luther's rhythmic one."""
    rows = [hw._meta(h) for h in hymnal.search('a mighty fortress')]
    assert len(rows) == 2 and rows[0] != rows[1]
    assert any('Hedge' in r and 'Isorhythmic' in r for r in rows)
    assert any('(Rhythmic)' in r for r in rows)
