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


def test_a_first_line_shows_only_where_it_is_what_matched(win):
    def firsts():
        return [l.get_text() for l in hw._labels(win._list)
                if l.has_css_class('hymnal-row-first')]
    assert firsts() == []
    win._search.set_text('sweet the sound')
    win._on_search_changed(win._search)
    assert any('sweet the sound' in t for t in firsts())
    win._set_narrow(True)
    assert not any(l.get_visible() for l in hw._labels(win._list)
                   if l.has_css_class('hymnal-row-meta'))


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


def test_opening_a_hymn_and_its_verse_link(win):
    h = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    win.open_hymn(h)
    _pump()
    assert win._nav.get_visible_page().get_tag() == 'hymn'
    win._on_verse_link(None, '0', h['refs'])
    assert win.went == [('2 Timothy', 2, 19)]


def test_a_copyrighted_hymn_shows_its_notice(win):
    h = next(x for x in hymnal.hymns() if x['title'] == 'Magnificat')
    assert hw._rights(h) == h['notice']
    pd = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    assert hw._rights(pd).startswith('Public domain.')


def test_a_short_hymn_is_set_large_in_one_column():
    cols, size, pages = hw.plan([7.2] * 3, [20.0] * 3, width=900, height=600)
    assert cols == 1 and 20 < size <= hw.MAX_PT
    assert pages == [[[0, 1, 2]]]


def test_a_long_hymn_takes_columns_to_stay_in_view():
    heights = [14.4] * 7                  # eight lines of 1.8 px per point
    cols, size, pages = hw.plan(heights, [14.0] * 7, width=1400, height=700)
    assert cols >= 2 and size >= hw.MIN_PT
    assert len(pages) == 1
    parts = pages[0]
    # every stanza once, in order, never split
    assert [i for p in parts for i in p] == list(range(7))
    tallest = max(sum(heights[i] for i in p) + (len(p) - 1) * hw._STANZA_GAP
                  for p in parts) * size
    assert tallest <= 700 + 1e-6
    assert (cols * 14.0 + (cols - 1) * hw._GAP) * size <= 1400 + 1e-6


def test_a_column_is_only_as_wide_as_its_own_lines():
    """Two columns that would not fit at the hymn's widest line fit when
    only one of them has it."""
    heights, widths = [20.0, 20.0], [30.0, 20.0]
    cols, size, pages = hw.plan(heights, widths, width=14 * 54, height=14 * 25)
    assert (cols, pages) == (2, [[[0], [1]]]) and size >= hw.MIN_PT


def test_a_pixel_does_not_lengthen_the_second_column():
    """The first stanza's small capitals can make it a pixel the taller."""
    heights = [7.65] + [7.6] * 6
    _cols, _size, pages = hw.plan(heights, [25.0] * 7, width=1000, height=600)
    assert pages == [[[0, 1, 2, 3], [4, 5, 6]]]


def test_a_hymn_too_long_for_one_screen_turns_in_pages():
    """Below MIN_PT nothing is set: a long psalm goes onto pages of whole
    stanzas, in order, each page within the height."""
    heights = [7.2] * 30
    cols, size, pages = hw.plan(heights, [20.0] * 30, width=900, height=500)
    assert size == hw.MIN_PT and len(pages) > 1
    assert [i for pg in pages for col in pg for i in col] == list(range(30))
    for pg in pages:
        assert len(pg) <= cols
        for col in pg:
            assert (sum(heights[i] for i in col)
                    + (len(col) - 1) * hw._STANZA_GAP) * size <= 500 + 1e-6
    # lines stay whole at that size
    assert (cols * 20.0 + (cols - 1) * hw._GAP) * size <= 900


def test_turning_pages_with_the_pedal_keys(win):
    from gi.repository import Gdk
    psalm = max((x for x in hymnal.hymns() if x['book'] == 'watts'),
                key=lambda x: len(x['stanzas']))
    win.open_hymn(psalm)
    win._planned = (2, hw.MIN_PT, None, 0, 0)
    win._pages = [[[0], [1]], [[2], [3]], [[4]]]
    win._show_page(0)
    assert win._where.get_label()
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
    rows = [' '.join(hw._meta(h)) for h in hymnal.search('a mighty fortress')]
    assert len(rows) == 2 and rows[0] != rows[1]
    assert any('Hedge' in r and 'Isorhythmic' in r for r in rows)
    assert any('(Rhythmic)' in r for r in rows)


def test_the_leaf_credits_the_words_at_left_and_the_tune_at_right():
    h = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    words, tune = hw._credits(h)
    assert words == ['John Rippon, 1787']
    assert tune == [f'Foundation (Funk){hw._SEP}11.11.11.11', 'Joseph Funk, 1832']
    olney = next(x for x in hymnal.hymns() if x['title'] == '2 Corinthians 13:14')
    assert hw._credits(olney)[1] == [f'Book III{hw._SEP}Hymn 101']
    assert hw._running_head(olney) == 'After Sermon'


def test_a_translator_has_a_line_of_their_own():
    h = next(x for x in hymnal.hymns() if x['title'] == 'A Pilgrim and a Stranger')
    assert hw._credits(h)[0] == ['Paul Gerhardt, 1666', 'Translated by Jane Borthwick, 1858']
    assert hw._running_head(h) == 'Funeral'


def test_the_refrain_is_on_every_page():
    """It is sung after every stanza; printed on page 1 alone, the singer
    had to turn back for it."""
    plain = hw._pages([7.0] * 8, 1, 14.0, 360.0)
    again = hw._pages([7.0] * 8, 1, 14.0, 360.0, 5.0)
    assert len(again) > len(plain) or [len(p[0]) for p in again] != [len(p[0]) for p in plain]
    for n, page in enumerate(again):
        tall = sum(7.0 for _i in page[0]) + (len(page[0]) - 1) * hw._STANZA_GAP
        assert (tall + (5.0 + hw._STANZA_GAP if n else 0)) * 14.0 <= 360.0 + 1e-6


def test_turning_the_page_shows_the_refrain(win):
    h = next(x for x in hymnal.hymns() if x['title'] == 'A Child of the King')
    win.open_hymn(h)
    win._planned = (1, hw.MIN_PT, None, 0, 0)
    win._pages = [[[0, 1]], [[2, 3]]]

    def refrains():
        return [l.get_label() for l in hw._labels(win._words)
                if l.has_css_class('hymn-refrain-line')]
    for page in (0, 1, 0):
        win._show_page(page)
        assert refrains() == h['refrain']


def _by_title(title):
    return next(x for x in hymnal.hymns() if x['title'] == title)


def test_m_turns_to_the_melody_and_back(win):
    from gi.repository import Gdk
    win.open_hymn(_by_title('Abide with Me'))
    assert win._music_button.get_visible() and not win._music
    assert win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    assert win._music and win._music_button.get_active()
    # Escape leaves the melody first, then the hymn
    assert win._on_key(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0))
    assert not win._music and not win._music_button.get_active()
    assert win._nav.get_visible_page().get_tag() == 'hymn'
    win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    win.open_hymn(_by_title('Amazing Grace'))
    assert not win._music


def test_a_hymn_without_a_tune_has_an_ornament(win):
    from gi.repository import Gdk, Gtk
    win.open_hymn(_by_title('2 Corinthians 13:14'))
    assert isinstance(win._crown, Gtk.Label) and not win._music_button.get_visible()
    win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    assert not win._music


def test_the_opening_is_set_for_the_leaf(win):
    win.open_hymn(_by_title('Abide with Me'))
    win._set_crown(1300)
    wide = win._crown.get_content_width()
    assert isinstance(win._crown, hw._Staff) and 500 < wide <= hw._HEAD_WIDE * hw._dots() + 8
    win._set_crown(480)
    assert win._crown is None or win._crown.get_content_width() <= 488
    win._set_crown(1300)
    assert win._crown.get_content_width() == wide


def test_the_whole_melody_is_as_large_as_shows_it(win):
    for title in ('Abide with Me', 'See, the Lord Ascends in Triumph'):
        win.open_hymn(_by_title(title))
        sizes = []
        for room_h in (900, 500, 200):
            pages = win._plan_music(1200, room_h)
            shown = [i for page in pages for i in page[0]]
            assert shown == list(range(len(win._systems))), title
            space = win._space / hw._dots()
            sizes.append(space)
            if len(pages) > 1:
                assert space == hw._MIN_SPACE
            for page in pages:
                tall = hw._tall([win._systems[i] for i in page[0]]) * space
                assert tall <= room_h or len(page[0]) == 1, title
        assert sizes == sorted(sizes, reverse=True), title


def test_the_opening_word_is_in_small_capitals():
    def span(line):
        return line.encode()[:hw._opening(line).get_attributes()[0].end_index].decode()
    assert span('How firm a foundation') == 'How'
    assert span('A mighty fortress') == 'A mighty'
    assert span('O come, O come') == 'O come'
    assert span('’Twas grace') == '’Twas'
    assert hw._opening('— —') is None


def test_an_editors_note_does_not_crowd_the_words():
    """One of Watts's subjects is an essay of a thousand letters in brackets."""
    for h in hymnal.hymns():
        subject = hw._subject(h)
        assert '[' not in subject and len(subject) < 200, h['id']
        if h.get('subject') and not h['subject'].startswith('['):
            assert subject, h['id']


def test_every_line_is_measured_unbroken(win):
    """A wrapping label's own idea of its width is not its text's: measured
    by it a stanza came out lines too tall."""
    h = next(x for x in hymnal.hymns() if x['title'] == '2 Corinthians 13:14')
    win.open_hymn(h)
    _pump()
    heights, widths = win._measure(20.0)
    assert len(heights) == len(widths) == len(h['stanzas'])
    per_line = heights[0] / len(h['stanzas'][0])
    assert per_line < 2.2          # pixels per point: one line, not two
    assert widths[0] > 15


def test_stanzas_on_hidden_pages_are_measured_in_their_own_type(win):
    """A stanza on a page not shown is outside the window and has no style:
    measured as a widget it came out in the app's font."""
    psalm = max((x for x in hymnal.hymns() if x['book'] == 'watts'),
                key=lambda x: len(x['stanzas']))
    win.open_hymn(psalm)
    _pump()
    all_in, _w = win._measure(hw.MIN_PT)
    win._pages = [[[0]], [list(range(1, len(psalm['stanzas'])))]]
    win._planned = (1, hw.MIN_PT, win._pages, 0, 0)
    win._show_page(0)
    assert win._measure(hw.MIN_PT)[0] == all_in


def test_the_words_are_fitted_at_a_size_their_lines_were_measured_at(win):
    """Glyphs are rounded to pixels: a line measured at one size can be wider
    for its size at another, and broke."""
    h = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    win.open_hymn(h)
    _pump()
    for room in (500.0, 840.0, 1036.0, 1500.0):
        win._measured = win._measure(win._size_now())
        cols, size, pages = win._plan_exactly(room, 600.0)
        wide = win._measure(size)[1]
        for page in pages if len(pages) == 1 else []:
            total = sum(max(wide[i] for i in col) for col in page) + (cols - 1) * hw._GAP
            assert total * size <= room + 0.01


def test_lines_that_wrap_in_a_narrow_window_are_counted(win):
    h = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    win.open_hymn(h)
    _pump()
    assert sum(win._wrapped(2000.0)) == 0
    assert all(more > 0 for more in win._wrapped(250.0))


def test_a_font_list_is_handed_to_pango_without_its_quotes_and_spaces():
    """" serif" is no family: the fallback came from another face, and the
    words were spaced for it."""
    assert hw._font("'No Such Face', 'Noto Serif', serif", 20).get_family() \
        == 'No Such Face,Noto Serif,serif'


def test_a_credit_begins_with_a_capital():
    for h in hymnal.hymns():
        assert not ''.join(hw._credits(h)[0])[:1].islower(), h['id']
