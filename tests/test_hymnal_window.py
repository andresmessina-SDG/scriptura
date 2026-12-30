"""The Hymnal window driven without a screen: built, never presented."""
import re

import pytest
from gi.repository import Gdk, GLib, Gtk

Gtk.init_check()
if Gdk.Display.get_default() is None:
    pytest.skip('needs a display: building real GTK widgets without one '
                'segfaults rather than failing',
                allow_module_level=True)

import hymnal
import hymnal_window as hw

ENGLISH = sum(hymnal.language(h) == 'en' for h in hymnal.hymns())


def _pump(n=20):
    ctx = GLib.MainContext.default()
    for _ in range(n):
        while ctx.pending():
            ctx.iteration(False)


def _bound(query, **kw):
    """An index row as it is bound for the first hymn the query finds."""
    row = hw._Row()
    row.set_hymn(hymnal.search(query)[0], kw.get('letter', ''), query, kw.get('narrow', False))
    return row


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


def test_the_index_holds_every_hymn_and_the_alphabet_finds_its_place(win):
    assert win._model.get_n_items() == ENGLISH
    assert win._letters.get_visible()
    for c, at in win._letter_at.items():
        assert hw._initial(win._results[at]) == c
        assert at == 0 or hw._initial(win._results[at - 1]) != c
    # each letter's hymns stand together, so that one place finds them all
    runs = [c for i, c in enumerate(map(hw._initial, win._results))
            if i == 0 or c != hw._initial(win._results[i - 1])]
    assert len(runs) == len(set(runs))
    assert not win._letter_buttons['X'].get_sensitive()
    win._go_to_letter('T')          # unmapped: no rows to jump among, and no crash


def test_typing_filters_and_marks_the_match(win):
    win._search.set_text('found')
    win._on_search_changed(win._search)
    assert [win._model.get_item(i).hymn['id'] for i in range(3)] \
        == [h['id'] for h in hymnal.search('found')[:3]]
    assert not win._letters.get_visible()
    assert '<b>Found</b>' in hw._marked('How Firm a Foundation', 'found')


def test_a_row_says_why_it_was_found(win):
    win._search.set_text('wretch like me')
    win._on_search_changed(win._search)
    h = win._results[0]
    row = hw._Row()
    row.set_hymn(h, '', 'wretch like me', False, win._why[h['id']])
    assert row.title.get_text() == 'Amazing Grace   That saved a wretch like me!'
    # in a narrow window that stands on the second line, by the author
    row.set_narrow(True)
    assert row.title.get_text() == 'Amazing Grace'
    assert row.under.get_text() == 'John Newton   That saved a wretch like me!'
    assert row.under.get_visible() and not row.who.get_visible()
    row.set_narrow(False)
    assert not row.under.get_visible()
    why = ('words', 'And save a poor wretch')
    assert '<b>save</b> a poor <b>wretch</b>' in hw._index_line(h, 'save wretch', None, why)
    # a passage typed as the reader names it
    assert win._passage('Psalm 23:1') == ('Psalms', 23, [1])
    assert win._passage('rock of ages') is None


def test_the_search_has_the_cursor_and_escape_empties_it_first(win):
    assert win._in_search()
    win._search.set_text('grace')
    win._on_search_changed(win._search)
    closed = []
    win.close = lambda: closed.append(1)
    win.set_focus(win._list)
    win._on_key(None, hw.Gdk.KEY_Escape, 0, hw.Gdk.ModifierType(0))
    win._on_search_changed(win._search)
    assert win._query == '' and not closed and win._in_search()
    win._search.emit('stop-search')
    assert closed
    del win.close


def test_a_hymn_opens_while_the_last_slides_away(win):
    win.open_hymn(hymnal.by_id('songs:blood'))
    win._nav.pop()
    win.open_hymn(hymnal.by_id('lutheran:65'))
    assert win._nav.get_visible_page().get_title() == hymnal.by_id('lutheran:65')['title']


def test_the_list_is_of_one_language(win):
    def shown():
        return {hymnal.language(h) for h in win._results}
    assert shown() == {'en'} and win._tune_switch.get_visible()
    # what no English hymn has is looked for in the others
    win._search.set_text('sangre')
    win._on_search_changed(win._search)
    assert shown() == {'es'}
    win._search.set_text('')
    win._on_search_changed(win._search)
    win._language_buttons['es'].set_active(True)
    assert shown() == {'es'}
    assert not win._tune_switch.get_visible()       # the Spanish have the words only
    win._language_buttons['en'].set_active(True)
    assert shown() == {'en'}


def test_a_long_russian_name_keeps_its_last():
    names = {hw._by(h) for h in hymnal.hymns() if hymnal.language(h) == 'ru'} - {''}
    assert {'И. С. Проханов', 'tr. И. С. Проханов', 'Н. Л. фон Цинцендорф', 'Мартин Лютер'} <= names
    assert max(map(len, names)) <= 20


def test_the_alphabet_is_that_of_the_hymns(win):
    win._language_buttons['ru'].set_active(True)
    assert {hymnal.language(h) for h in win._results} == {'ru'}
    assert set(win._letter_at) <= set(win._letter_buttons)       # every hymn has its letter
    assert win._letter_buttons['А'].get_sensitive()
    win._language_buttons['en'].set_active(True)
    assert 'А' not in win._letter_buttons and win._letter_buttons['A'].get_sensitive()


def test_the_list_opens_in_the_readers_language(monkeypatch):
    monkeypatch.setattr(hw, 'current_language', lambda: 'es')
    w = hw.HymnalWindow(on_navigate=lambda *ref: None)
    assert {hymnal.language(h) for h in w._results} == {'es'}
    w.close()
    w.destroy()


def test_only_the_hymns_with_a_tune(win):
    win._on_tunes(hw.Gtk.ToggleButton(active=True))
    assert len(win._results) == 343 and win._count.get_label() == '343 hymns'
    assert all(hymnal.melody(h) for h in win._results)
    for c, at in win._letter_at.items():
        assert hw._initial(win._results[at]) == c
    assert not win._letter_buttons['Q'].get_sensitive()


def test_it_opens_where_it_was_left():
    left = {}
    w = hw.HymnalWindow(on_navigate=lambda *_a: None, left=left)
    w._search.set_text('nicaea')
    w._on_search_changed(w._search)
    w.open_hymn(w._results[0])
    w.emit('close-request')         # close() asks this of a window on screen
    w.destroy()
    assert left['query'] == 'nicaea' and left['hymn']
    w = hw.HymnalWindow(on_navigate=lambda *_a: None, left=left)
    try:
        assert w._search.get_text() == 'nicaea' and len(w._results) == 1
        assert w._hymn['id'] == left['hymn']
        assert w._nav.get_visible_page().get_tag() == 'hymn'
    finally:
        w.close()
        w.destroy()


def test_a_first_line_stands_by_a_title_that_is_not_it():
    def row(query, title):
        return hw._index_line(_by_title(title), query)
    assert '<i>' not in row('', 'How Firm a Foundation')
    assert 'On man, in his own image made</i>' in row('', 'Adam')
    # where the title is what matched, it is the title's row
    assert '<i>' not in row('adam', 'Adam')
    assert '<b>image made</b>' in row('image made', 'Adam')


def test_a_row_has_the_first_bars_of_its_tune():
    row = _bound('amazing grace', letter='A')
    assert row.letter.get_label() == 'A'
    assert row.who.get_label() == 'John Newton'
    assert row.incipit.get_visible()
    # closed, a small mark; open where the pointer or the keys are, the bars
    # large enough to read
    assert row.incipit.do_measure(Gtk.Orientation.HORIZONTAL, -1)[0] == hw._MARK
    Gtk.Box().append(row)       # as the list's row holds it
    row.get_parent().set_state_flags(Gtk.StateFlags.PRELIGHT, False)
    assert row.incipit.open
    assert row.incipit.do_measure(Gtk.Orientation.VERTICAL, -1)[0] == 4 * hw._INCIPIT_SPACE + 1
    # the title keeps its room while it is open, and gives it back
    assert row.title.get_size_request()[0] > 0
    row.get_parent().unset_state_flags(Gtk.StateFlags.PRELIGHT)
    assert not row.incipit.open and row.title.get_size_request()[0] == -1
    row.set_narrow(True)
    assert not row.incipit.get_visible() and not row.who.get_visible()
    row.set_narrow(False)
    assert row.incipit.get_visible()


def test_a_closed_row_engraves_no_bars():
    # the list binds 200 rows a keystroke, and a tune's bars cost 4.7ms
    hw._opening_bars.cache_clear()
    row = _bound('amazing grace', letter='A')
    assert row.incipit.has_tune and hw._opening_bars.cache_info().currsize == 0
    row.incipit.set_open(True)
    assert row.incipit._system is not None
    assert hw._opening_bars.cache_info().currsize == 1


def test_the_first_bars_grow_with_large_text(monkeypatch):
    row = _bound('amazing grace', letter='A')
    monkeypatch.setattr(hw, '_dots', lambda: 1.5)
    row.incipit.set_open(True)
    assert row.incipit.do_measure(Gtk.Orientation.VERTICAL, -1)[0] == 4 * 9 + 1
    # a row used again for a hymn without a tune
    row.set_hymn(_by_title('2 Corinthians 13:14'), '', '', False)
    row.set_narrow(False)
    assert not row.incipit.get_visible()


def test_the_author_column_shows_the_name_searched():
    row = _bound('watts')
    assert '<b>Watts</b>' in row.who.get_label()
    # a translation: its translator, given names to their letters
    h = next(x for x in hymnal.search('winkworth')
             if x.get('translator', '').startswith('Catherine Winkworth')
             and 'winkworth' not in hw._by(x).casefold())
    assert hw._who(h, 'winkworth') == 'tr. C. <b>Winkworth</b>'


def test_no_author_is_a_fragment_of_a_credit():
    for h in hymnal.hymns():
        who = hw._by(h).removeprefix('tr. ')
        assert not who[:1].islower(), h['id']
        assert who not in ('Attr', 'Unknown', 'St') and not re.search(r'[,;(]', who) \
            or who.startswith('Watts, '), h['id']
    # its book names only the one who translated it
    assert hw._by(hymnal.by_id('nuevo:75')) == 'tr. Vicente Mendoza'
    assert hw._by(hymnal.by_id('nuevo:97')) == 'tr. J. B. Cabrera'
    assert hw._by(_by_title('Be Thou My Vision')) == 'Dallan Forgaill'
    assert hw._by(_by_title('Amazing Grace')) == 'John Newton'
    # a hymn of no known hand says so; one of two hands names the one named
    assert hw._by(_by_title('We Gather Together')) == 'Anonymous'
    assert hw._by(_by_title('The First Noel')) == 'Traditional'
    assert hw._by(_by_title('Come Holy Spirit, Lord Our God')) == 'Martin Luther'
    # two of Watts's that are alike say where each is
    alike = [h for h in hymnal.hymns() if h['title'] == 'The Lord Jehovah reigns']
    assert len({hw._index_line(h, '') for h in alike}) == len(alike) == 2


def test_one_text_twice_is_told_apart_in_the_index():
    """A text in two books, or set to two tunes, never shows two rows alike:
    the book's copy says where it stands, the Open Hymnal's its tune."""
    seen = {(hw._index_line(h, ''), hw._by(h)) for h in hymnal.hymns() if h['id'] in hw._alike()}
    assert len(seen) == len(hw._alike())
    reign = [h for h in hymnal.hymns() if h['_first'].startswith('jesus shall reign where')]
    assert sum('<i>   Watts, Psalm 72, part 2</i>' in hw._index_line(h, '') for h in reign) == 1
    # the Open Hymnal's copies of one text name their tunes after the title
    survey = [h for h in hymnal.hymns() if h['_first'].startswith('when i survey the wondrous')]
    lines = {hw._index_line(h, '') for h in survey if h['book'] == 'openhymnal'}
    assert len(lines) == 4 and any('<i>   Hamburg</i>' in x for x in lines)
    assert {hw._by(h) for h in survey} == {'Isaac Watts'}
    # a book's copy with a title of its own shows its first line, and the
    # search that found it there
    olney = hymnal.by_id('olney:1-41')
    assert '<b>Amazing grace</b>' in hw._index_line(olney, 'amazing grace')


def test_punctuation_alone_is_no_search(win):
    win._search.set_text('—')
    win._on_search_changed(win._search)
    assert win._model.get_n_items() == ENGLISH
    assert 'found' not in win._count.get_label()


def test_no_match_says_so(win):
    win._search.set_text('zzqx')
    win._on_search_changed(win._search)
    assert win._model.get_n_items() == 0
    assert win._empty.get_visible() and not win._scroller.get_visible()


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
    stanzas, in order, each page within the height, and no page is nearly
    empty for the one before's sake."""
    heights = [7.2] * 30
    cols, size, pages = hw.plan(heights, [20.0] * 30, width=900, height=500)
    assert size >= hw.MIN_PT and len(pages) > 1
    counts = [sum(len(col) for col in pg) for pg in pages]
    assert max(counts) - min(counts) <= cols
    assert [i for pg in pages for col in pg for i in col] == list(range(30))
    for pg in pages:
        assert len(pg) <= cols
        for col in pg:
            assert (sum(heights[i] for i in col)
                    + (len(col) - 1) * hw._STANZA_GAP) * size <= 500 + 1e-6
    # lines stay whole at that size
    assert (cols * 20.0 + (cols - 1) * hw._GAP) * size <= 900


def test_pages_are_set_as_large_as_their_number_lets_them():
    """Four long stanzas on two pages stood three and one, at the least size."""
    cols, size, pages = hw.plan([16.0] * 4, [26.0] * 4, width=1100, height=400)
    assert (cols, pages) == (2, [[[0], [1]], [[2], [3]]])
    assert size > hw.MIN_PT + 4
    # the refrain is sung from every page after the first, and has its room
    again = 6.0
    _cols, size, pages = hw.plan([16.0] * 4, [26.0] * 4, 1100, 400, again)
    assert (16.0 + again + hw._STANZA_GAP) * size <= 400 + 1e-6


def test_turning_pages_with_the_pedal_keys(win):
    from gi.repository import Gdk
    psalm = max((x for x in hymnal.hymns() if x['book'] == 'watts'),
                key=lambda x: len(x['stanzas']))
    win.open_hymn(psalm)
    win._planned = (2, hw.MIN_PT, None, 0, 0)
    win._pages = [[[0], [1]], [[2], [3]], [[4]]]
    win._show_page(0)
    # the page's foot says where it is, and that it goes on
    assert win._where.get_label() == '1 / 3  →' and win._where.get_visible()
    # and its edges hold a leaf for each page on that side, and turn them
    back, on = win._edges
    assert not back.get_visible() and on.get_visible() and on.leaves == 2
    on.emit('clicked')
    assert win._page == 1 and back.leaves == 1 and on.leaves == 1
    back.emit('clicked')
    assert win._page == 0
    assert win._on_key(None, Gdk.KEY_Page_Down, 0, 0) and win._page == 1
    assert win._on_key(None, Gdk.KEY_Right, 0, 0) and win._page == 2
    assert win._where.get_label() == '3 / 3' and not on.get_visible()
    assert not win.turn(1) and win._page == 2
    win._on_key(None, Gdk.KEY_Page_Up, 0, 0)
    assert win._page == 1
    win._on_key(None, Gdk.KEY_Home, 0, 0)
    assert win._page == 0


def test_the_wheel_over_an_edge_scrolls_the_page_beneath(win):
    from gi.repository import Gdk
    win.open_hymn(hymnal.hymns()[0])
    adj = win._stand.get_vadjustment()
    edge = win._edges[1]

    class Wheel:
        def get_unit(self):
            return Gdk.ScrollUnit.SURFACE
    adj.configure(0, 0, 100, 1, 10, 100)
    assert not edge._on_wheel(Wheel(), 0, 30)       # nothing to scroll
    adj.configure(0, 0, 300, 1, 10, 100)
    assert edge._on_wheel(Wheel(), 0, 30) and adj.get_value() == 30


def test_the_first_column_is_the_longer():
    assert hw._partition([4] * 7, 2) == [[0, 1, 2, 3], [4, 5, 6]]


def test_rows_tell_two_settings_of_one_hymn_apart():
    """Open Hymnal has "A Mighty Fortress" twice: Hedge's translation on
    the isorhythmic tune, the Church Book's on Luther's rhythmic one."""
    rows = [' '.join(hw._meta(h)) for h in hymnal.search('a mighty fortress')]
    assert len(rows) == 2 and rows[0] != rows[1]
    assert any('Hedge' in r and 'Isorhythmic' in r for r in rows)
    assert any('(Rhythmic)' in r for r in rows)


def test_the_foot_credits_the_words_and_the_tune():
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
    assert win._switch.get_visible() and not win._music
    assert win._words_button.get_active() and not win._music_button.get_active()
    assert win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    assert win._music and win._music_button.get_active()
    # Escape leaves the melody first, then the hymn
    assert win._on_key(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0))
    assert not win._music and not win._music_button.get_active()
    assert win._words_button.get_active()
    # a click on the switch does what M does
    win._music_button.set_active(True)
    assert win._music and not win._words_button.get_active()
    win._words_button.set_active(True)
    assert not win._music and not win._music_button.get_active()
    assert win._nav.get_visible_page().get_tag() == 'hymn'
    win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    win.open_hymn(_by_title('Amazing Grace'))
    assert not win._music


def test_a_hymn_without_a_tune_has_no_opening(win):
    from gi.repository import Gdk
    win.open_hymn(_by_title('2 Corinthians 13:14'))
    assert win._crown is None and not win._switch.get_visible()
    win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    assert not win._music


def test_the_opening_is_a_short_phrase(win):
    win.open_hymn(_by_title('Abide with Me'))
    for width in (hw._OPENING_WIDE, 500, hw._OPENING_WIDE):
        win._set_crown(width)
        assert win._crown.get_content_width() <= width + win._crown._space
    win._set_crown(200)             # too narrow for a line of it
    assert win._crown is None


def test_the_foot_stands_at_the_words_edges(win):
    win.open_hymn(_by_title('Abide with Me'))
    win._set_foot(1000.0, 1300.0, 18.0)
    assert win._foot_clamp.get_maximum_size() == 1000 + 2 * hw._SIDE
    assert win._foot_clamp.get_child().get_margin_start() == 0
    # and where the numbers have no room beside the words, with the words
    win._set_foot(1290.0, 1300.0, 18.0)
    assert win._foot_clamp.get_child().get_margin_start() == 36
    # where its sides have not the width, they are one over the other
    win._set_narrow(True)
    win._set_foot(400.0, 450.0, 18.0)
    assert win._foot_box.get_orientation() == Gtk.Orientation.VERTICAL


def test_a_later_credit_is_in_the_foot_in_one_line():
    assert hw._in_one(['John Newton, 1779', 'Last verse author unknown']) == \
        'John Newton, 1779; last verse author unknown'
    assert hw._in_one(['Paul Gerhardt', 'Catherine Winkworth']) == \
        'Paul Gerhardt; Catherine Winkworth'


def test_the_words_height_leaves_over_is_in_part_over_them(win):
    win.open_hymn(_by_title('Abide with Me'))
    win._measured = win._measure(18.0)
    win._room_h = 2000.0
    pages = [[list(range(4)), list(range(4, 8))]]
    win._place(18.0, pages, 2000.0)
    assert win._head.get_margin_top() == hw._OVER_TITLE[1]
    assert win._words.get_margin_top() == hw._OVER_WORDS[1]
    win._place(18.0, pages, 100.0)          # its lines wrapped
    assert win._head.get_margin_top() == win._words.get_margin_top() == 0
    win._room_h = 0.0
    win._place(18.0, pages, 2000.0)
    assert win._head.get_margin_top() == win._words.get_margin_top() == 0


def test_a_hymn_is_set_alike_whatever_was_open_before(win):
    sizes = set()
    for before in (13.0, 17.3, 22.0):
        win.open_hymn(_by_title('Abide with Me'))
        win._size = before
        win._stand.get_width, win._stand.get_height = lambda: 1366, lambda: 630
        win._stand.get_root = lambda: win
        win._fit()
        sizes.add(win._size)
    assert len(sizes) == 1


def test_down_goes_from_the_search_to_the_first_row(win, monkeypatch):
    told = []
    monkeypatch.setattr(win._list, 'scroll_to', lambda at, *_a: told.append(at))
    monkeypatch.setattr(win._list, 'grab_focus', lambda: told.append('focus'))
    assert win._on_search_key(None, Gdk.KEY_Down, 0, 0)
    assert told == [0, 'focus']


def test_up_from_the_first_row_goes_back_to_the_search(win, monkeypatch):
    row = hw._Row()
    told = []
    monkeypatch.setattr(win, 'get_focus', lambda: row)
    monkeypatch.setattr(win._search, 'grab_focus', lambda: told.append('search'))
    row.at = 3
    assert not win._on_list_key(None, Gdk.KEY_Up, 0, 0)
    row.at = 0
    assert not win._on_list_key(None, Gdk.KEY_Down, 0, 0)
    assert win._on_list_key(None, Gdk.KEY_Up, 0, 0)
    assert told == ['search']


def test_verse_below_the_melody_is_no_wider_than_the_leaf(win):
    win.open_hymn(_by_title('The First Noel'))
    win._music = True
    win._stand.get_width = lambda: 420
    win._room_h = 600.0
    page = win._music_page([[], list(range(len(win._blocks)))])
    col = page.get_first_child().get_first_child()
    assert col.get_size_request()[0] <= 420 - 2 * hw._SIDE


def test_every_stanza_is_sung_from_the_notes(win):
    """Abide with Me has eight stanzas, too many for one staff: the melody
    is set again for the second four, so no stanza is read apart from it."""
    win.open_hymn(_by_title('Abide with Me'))
    win._music = True
    win._stand.get_width, win._stand.get_height = lambda: 1366, lambda: 540
    win._stand.get_root = lambda: win
    win._fit()
    assert len(win._pages) == 2
    assert all(page[0] and not page[1:] for page in win._pages)
    told = [e.numbers for s in win._systems for e in s.events if e.kind == 'note' and e.numbers]
    assert ('1', '2', '3', '4') in told and ('5', '6', '7', '8') in told


def test_stanzas_that_turn_from_the_melody_are_as_large_as_their_page_lets(win):
    """Sing, O Sing has five of its eleven under the notes and the others,
    which the score does not set, on pages of their own: not at the least
    size at the top of an empty page."""
    win.open_hymn(_by_title('Sing, O Sing, This Blessed Morn'))
    win._music = True
    win._stand.get_width, win._stand.get_height = lambda: 1366, lambda: 540
    win._stand.get_root = lambda: win
    win._fit()
    verse = [n for n, page in enumerate(win._pages) if not page[0]]
    assert verse
    under = win._size
    win.turn(verse[0])
    assert win._size == win._rest_size > under
    win.turn(-verse[0])
    assert win._size == under


def test_the_refrain_is_on_the_pages_after_the_melody(win):
    h = _by_title('Sing, O Sing, This Blessed Morn')
    win.open_hymn(h)
    win._music = True
    win._stand.get_width, win._stand.get_height = lambda: 1366, lambda: 630
    win._stand.get_root = lambda: win
    win._fit()
    assert len(win._pages) > 1
    for n, page in enumerate(win._pages):
        win._show_page(n)
        said = [lab.get_label() for lab in hw._labels(win._words)]
        assert (h['refrain'][0] in said) == (not page[0])


def test_the_title_is_smaller_over_the_melody(win):
    win.open_hymn(_by_title('Abide with Me'))
    win._size_title()
    large = win._title.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
    win._music = True
    win._size_title()
    assert win._title.measure(Gtk.Orientation.HORIZONTAL, -1)[1] < large


def test_the_gold_is_the_drop_caps_and_the_inks_in_high_contrast(win, monkeypatch):
    from inks import DROPCAP_GOLD_DARK, DROPCAP_GOLD_LIGHT
    def gold(hexed):
        c = Gdk.RGBA()
        c.parse(hexed)
        return c
    monkeypatch.setattr(hw, 'high_contrast', lambda: False)
    assert win._gold().equal(gold(DROPCAP_GOLD_LIGHT))
    win._look['surface'] = '#1e1e1e'
    assert win._gold().equal(gold(DROPCAP_GOLD_DARK))
    monkeypatch.setattr(hw, 'high_contrast', lambda: True)
    assert win._gold() is None


def test_the_whole_melody_is_as_large_as_shows_it(win):
    """As many stanzas under the notes as the page holds, the rest below,
    each once."""
    for title in ('Abide with Me', 'See, the Lord Ascends in Triumph', 'Joy to the World'):
        win.open_hymn(_by_title(title))
        count = len(win._blocks)
        for room_h in (900, 500, 200):
            pages = win._plan_music(1200, room_h)
            systems = [i for page in pages for i in page[0]]
            assert systems == list(range(len(win._systems))), title
            whole = {int(n) for s in win._systems for e in s.events
                     if e.kind == 'note' for n in e.numbers if n.isdigit()} or {1}
            below = [i for page in pages for col in page[1:] for i in col]
            assert below == [i for i in range(count) if i + 1 not in whole], title
            assert hw.MIN_PT <= win._verse_size(win._space) <= hw.MAX_PT
            assert hw._MIN_SPACE <= win._space / hw._dots() <= hw._MAX_SPACE
            for page in pages:
                if page[0]:
                    tall = hw.engraving.stack([win._systems[i] for i in page[0]])[1]
                    assert tall * win._space <= room_h or len(page[0]) == 1, title


def test_words_under_the_notes_are_no_smaller_than_the_stands_least():
    assert hw.engraving.WORD_EM * hw._MIN_SPACE * 72 / 96 >= hw.MIN_PT


def test_columns_are_as_even_as_they_can_be():
    """Seven stanzas in three columns were 3, 3 and 1."""
    assert [len(p) for p in hw._partition([7.6] * 7, 3)] == [3, 2, 2]
    assert [len(p) for p in hw._partition([7.6] * 5, 3)] == [2, 2, 1]
    assert [len(p) for p in hw._partition([7.6] * 8, 3)] == [3, 3, 2]


def test_one_credit_for_words_and_music():
    h = _by_title('Hallelujah, What a Savior!')
    assert hw._credits(h) == (['Words and music: Philip Paul Bliss, 1875'], ['7.7.7.8'])


def test_a_credit_for_another_verse_has_its_own_line():
    h = _by_title('Amazing Grace')
    assert hw._credits(h)[0] == ['John Newton, 1779', 'Last verse author unknown, before 1829']


def test_watts_brackets_hang_and_are_explained(win):
    h = next(x for x in hymnal.hymns() if x['id'] == 'watts:book2-hymn159')
    assert '[brackets]' in hw._rights(h)
    win.open_hymn(h)
    hung = [l for b in win._blocks for l in hw._labels(b) if l.has_css_class('hymn-bracket')]
    assert len(hung) == sum(st[0].strip().startswith('[') for st in h['stanzas'])
    assert not any(l.get_label().startswith('[') for b in win._blocks for l in hw._labels(b)
                   if l.has_css_class('hymn-line'))
    assert '[' not in hw._rights(_by_title('Amazing Grace'))


def test_the_melodys_button_keeps_no_focus(win):
    from gi.repository import Gdk
    win.open_hymn(_by_title('Abide with Me'))
    win.set_focus(win._music_button)
    win._on_key(None, Gdk.KEY_m, 0, Gdk.ModifierType(0))
    assert win.get_focus() is not win._music_button


def test_the_opening_word_is_in_small_capitals():
    def span(line):
        return line.encode()[:hw._opening(line).get_attributes()[0].end_index].decode()
    assert span('How firm a foundation') == 'How'
    assert span('A mighty fortress') == 'A mighty'
    assert span('O come, O come') == 'O come'
    assert span('My Father is rich') == 'My Father'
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


def test_keyboard_scrolls_overflowing_hymn_and_respects_focused_edge(win):
    from gi.repository import Gdk
    h = next(x for x in hymnal.hymns() if x['title'] == 'How Firm a Foundation')
    win.open_hymn(h)
    win._planned = (1, hw.MIN_PT, None, 0, 0)
    win._pages = [[[0, 1]], [[2, 3]], [[4]]]
    win._show_page(1)
    # Focused previous-page edge: Space must pass through rather than turn forward
    win._edges[0].grab_focus()
    assert not win._on_key(None, Gdk.KEY_space, 0, Gdk.ModifierType(0))
    assert win._page == 1
    # End jumps to the last page
    assert win._on_key(None, Gdk.KEY_End, 0, Gdk.ModifierType(0))
    assert win._page == 2
    # On a single scrolling page, Down/Page_Down pass through to the scroller
    win._pages = [[[0, 1, 2, 3, 4]]]
    win._show_page(0)
    win._stand.get_vadjustment().configure(0, 0, 900, 20, 400, 400)
    assert not win._on_key(None, Gdk.KEY_Down, 0, Gdk.ModifierType(0))
    assert not win._on_key(None, Gdk.KEY_Page_Down, 0, Gdk.ModifierType(0))


def test_destroy_disconnects_singleton_handlers():
    from gi.repository import Adw, GObject
    w = hw.HymnalWindow(on_navigate=lambda *a: None,
                        appearance=lambda: {'surface': '#f7f4ee', 'ink': '#2b2722',
                                            'family': 'serif', 'font_size': 14})
    sm = Adw.StyleManager.get_default()
    st = Gtk.Settings.get_default()
    h_dark, h_hc, h_dpi = w._dark_handler, w._contrast_handler, w._dpi_handler
    w.destroy()
    assert not GObject.signal_handler_is_connected(sm, h_dark)
    assert not GObject.signal_handler_is_connected(sm, h_hc)
    assert not GObject.signal_handler_is_connected(st, h_dpi)


def test_translator_given_name_keeps_bold_and_luther_credit_shortened():
    h = hymnal.by_id('openhymnal:30')
    assert '<b>Catherine</b>' in hw._who(h, 'catherine')
    luther = hymnal.by_id('openhymnal:150')
    assert hw._by(luther) == 'Martin Luther'


def test_stand_refits_after_unmap_cancels_resize_idle(monkeypatch):
    """A breakpoint crossing unmaps the stand before its resize idle fires
    and remaps it without re-allocating; remap must still run _on_resize."""
    hits = []
    stand = hw._Stand(lambda: hits.append(1))
    monkeypatch.setattr(Gtk.ScrolledWindow, 'do_unmap', lambda _self: None)
    monkeypatch.setattr(Gtk.ScrolledWindow, 'do_map', lambda _self: None)
    stand._size = (600, 512)
    stand._idle_id = GLib.idle_add(stand._resized)
    stand.do_unmap()
    assert stand._idle_id == 0 and stand._size == (0, 0)
    # Simulate remap at an allocated size without a second do_size_allocate.
    stand.get_width = lambda: 600
    stand.get_height = lambda: 512
    stand.do_map()
    _pump()
    assert hits == [1]
    assert stand._size == (600, 512)
