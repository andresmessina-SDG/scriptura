"""Layouts: every word stays on the slide, whatever the layout, and the first
one can always be had back."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from gi.repository import Adw, GdkPixbuf, Gtk

import hymnal
import orders
import slide_items
import slide_layouts
import slides
from slides import Style
from tests import test_order_window, test_slides

STYLE = Style()
_fits = test_slides._fits
bible = test_slides.bible           # fixtures of theirs
win = test_order_window.win
VERSE = 'For God so loved the world, that he gave his only Son. '


def _text(layout, words):
    return {'kind': 'text', 'title': '', 'words': words, 'layout': layout}


def _passage(layout='', **more):
    item = slide_items.bible_item('KJVA', 'John', 3, [16, 17],
                                  more.pop('second', ''))
    return {**item, **({'layout': layout} if layout else {}), **more}


@pytest.fixture
def picture(tmp_path, monkeypatch):
    """A picture file of a given shape, as an item."""
    monkeypatch.setattr(orders, 'picture_path',
                        lambda name: str(tmp_path / name))

    def make(wide, high):
        pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, wide,
                                   high)
        pix.fill(0x336699ff)
        name = f'{wide}x{high}.jpg'
        pix.savev(str(tmp_path / name), 'jpeg', [], [])
        return {'kind': 'picture', 'source': 'file', 'image': name,
                'title': 'Hills', 'caption': '', 'credit': 'A. Painter'}
    return make


WORDS = {'title': 'The Gospel of John\nA new year',
         'section': 'The Bread of Life\nJohn 6',
         'point': 'Jesus gives what bread cannot',
         'body': 'This week\n- Prayer\n- A meal\nand *more*',
         'columns': 'Serving\nChairs\nCoffee\n\nChildren\nVisits',
         'number': '7:00\nPrayer in the hall',
         'quote': 'Our heart is restless.\n— Augustine'}


@pytest.mark.parametrize('width', [1440, 1920])
@pytest.mark.parametrize('look', slides.LOOKS)
@pytest.mark.parametrize('layout', orders.LAYOUTS['text'])
def test_a_layout_shows_every_word(layout, look, width):
    for step in (-4, 0, 6):
        style = replace(STYLE, look=look, width=width, step=step)
        built = slide_items.build(_text(layout, WORDS[layout]), style)
        assert not built.unlaid
        for s in built.slides:
            _fits(s)
        shown = ' '.join(s.words() for s in built.slides)
        for word in WORDS[layout].replace('*', '').split():
            assert word in ('-', '—') or word in shown


@pytest.mark.parametrize('layout', orders.LAYOUTS['text'])
def test_a_long_text_is_never_cut_short(layout):
    said = ' '.join(f'word{n} goes here.' for n in range(300))
    built = slide_items.build(_text(layout, said), STYLE)
    for s in built.slides:
        _fits(s)
    shown = ' '.join(s.words() for s in built.slides).split()
    assert [w for w in shown if w.startswith('word')] == [
        f'word{n}' for n in range(300)]


def test_a_long_word_is_made_smaller_and_not_broken():
    built = slide_items.build(
        _text('columns', 'x\nБлаготворительность\n\nThessalonians'), STYLE)
    [slide] = built.slides
    assert not any(slides._breaks_a_word(p.layout) for p in slide.placed())


def test_a_heading_stays_over_words_that_take_more_slides():
    words = 'Notices\n' + '\n'.join(f'- thing {n}' for n in range(30))
    made = slide_items.build(_text('body', words), STYLE).slides
    assert len(made) > 1
    assert all(s.words().startswith('Notices') for s in made)


def test_a_blank_line_still_starts_a_slide():
    made = slide_items.build(_text('title', 'One\na\n\nTwo\nb'), STYLE).slides
    assert [s.label for s in made] == ['One', 'Two']


def test_columns_part_at_a_blank_line_or_are_shared_out():
    assert slide_layouts.halves([['h', 'a', 'b', 'c']]) == (
        'h', ['a', 'b'], ['c'])
    assert slide_layouts.halves([['h', 'a'], ['b', 'c']]) == (
        'h', ['a'], ['b', 'c'])


@pytest.mark.parametrize('layout', ['left', 'centred', 'top', 'point'])
def test_a_passage_says_what_it_is_in_every_layout(bible, layout):
    bible['KJVA'] = [(16, VERSE * 9), (17, VERSE * 9)]
    made = slide_items.build(_passage(layout, point='God gave'), STYLE).slides
    assert len(made) > 1
    for s in made:
        _fits(s)
        drawn = ' '.join(p.layout.get_text() for p in s.placed())
        assert 'John 3:1' in drawn and 'KJVA' in drawn
        assert ('God gave' in drawn) == (layout == 'point')
    assert ' '.join(s.words() for s in made).count('loved') == 18


def test_two_bibles_one_over_the_other(bible):
    bible['KJVA'] = [(16, VERSE * 7), (17, VERSE)]
    bible['BSB'] = [(16, 'Because. ' * 60), (17, 'So.')]
    made = slide_items.build(_passage('over', second='BSB'), STYLE).slides
    for s in made:
        _fits(s)
        ends = [p.y + p.layout.get_pixel_size()[1] for p in s.placed()]
        starts = [p.y for p in s.placed()][1:]
        assert all(a <= b + 1 for a, b in zip(ends, starts))
    said = ' '.join(s.words() for s in made)
    assert said.count('loved') == 8 and said.count('Because') == 60


def test_a_layout_for_one_bible_does_not_ask_for_the_second(bible):
    bible['KJVA'] = [(16, VERSE), (17, VERSE)]
    item = _passage('centred', second='Gone')
    assert slide_items.build(item, STYLE).slides
    assert 'Gone' not in slide_items.detail(item, None)
    assert not slide_items.build(_passage(second='Gone'), STYLE).slides


@pytest.mark.parametrize('shape', [(300, 700), (900, 500), (2000, 300),
                                   (100, 2000)])
@pytest.mark.parametrize('side', ['left', 'right'])
def test_a_picture_at_the_side_is_whole_and_clear_of_the_words(
        picture, shape, side):
    item = {**picture(*shape), 'layout': side,
            'caption': 'The hills\n' + 'Lift up your eyes. ' * 20}
    built = slide_items.build(item, STYLE)
    for s in built.slides:
        _fits(s)
        x, y, w, h = slides._picture_place(
            s, SimpleNamespace(get_width=lambda: shape[0],
                               get_height=lambda: shape[1]))
        assert w / h == pytest.approx(shape[0] / shape[1])
        assert x >= 0 and y >= -0.01 and x + w <= 1920.01 and y + h <= 1080.01
        for p in s.placed():
            wide = p.layout.get_width() / 1024
            assert p.x >= x + w if side == 'left' else p.x + wide <= x
    said = ' '.join(s.words() for s in built.slides)
    assert said.count('Lift') == 20


def test_a_passage_whose_picture_is_gone_is_still_shown(bible, picture):
    bible['KJVA'] = [(16, VERSE), (17, VERSE)]
    item = _passage('picture', **{**picture(300, 400), 'kind': 'bible',
                                  'image': 'gone.jpg'})
    [slide] = slide_items.build(item, STYLE).slides
    assert not slide.image and 'loved' in slide.words()


@pytest.mark.parametrize('hymn', ['short', 'long'])
def test_two_verses_of_a_hymn_share_a_slide(hymn):
    size = 4 if hymn == 'short' else 8
    h = next(h for h in hymnal.hymns() if not h.get('refrain')
             and len(h['stanzas']) == 5
             and all(len(s) == size for s in h['stanzas']))
    item = {'kind': 'hymn', 'hymn': h['id'], 'stanzas': [], 'layout': 'pair'}
    made = slide_items.build(item, STYLE).slides
    assert [(s.units[0].number, s.units[0].also) for s in made] == [
        (1, 2), (3, 4), (5, 0)]
    for s in made:
        _fits(s)
    from present_show import Show
    show = Show(STYLE)
    show.set_items([item])
    assert [show.page_of_number(n) for n in (1, 2, 3, 4, 5)] == [0, 0, 1, 1, 2]


def test_a_picture_is_kept_until_the_pdf_is_finished(picture, monkeypatch):
    """pycairo reaches for a freed surface as it lets a JPEG go."""
    import weakref
    kept, drawn = [], slides._paint_picture

    def watch(page, slide):
        surface = drawn(page, slide)
        kept.append(weakref.ref(surface)
                    if hasattr(type(surface), '__weakref__') else surface)
        return surface
    monkeypatch.setattr(slides, '_paint_picture', watch)
    made = slide_items.build(picture(300, 400), STYLE).slides
    assert slides.pdf(made * 5).startswith(b'%PDF')
    assert len(kept) == 5 and all(kept)


# ── What is kept ─────────────────────────────────────────────────────────────

def test_the_store_keeps_a_layout_only_where_it_belongs():
    assert orders.clean(_text('title', 'a'))['layout'] == 'title'
    assert 'layout' not in orders.clean(_text('pair', 'a'))
    assert 'layout' not in orders.clean(_text(['title'], 'a'))
    kept = orders.clean(_passage('point', point=' God ' + 'x' * 900))
    assert kept['point'].startswith('God') and len(kept['point']) == 200
    assert 'image' not in orders.clean(
        _passage('picture', source='file', image='../a.jpg'))


def test_a_file_with_a_layout_is_not_for_an_older_app(picture):
    plain = {'title': '', 'items': [slide_items.text_item('a')]}
    assert orders.to_file(plain)['version'] == 1
    item = _passage('picture', **{k: v for k, v in picture(30, 40).items()
                                  if k in orders.WITH_IT})
    doc = orders.to_file({'title': '', 'items': [item]})
    assert doc['version'] == 2 and list(doc['pictures']) == ['30x40.jpg']


# ── The menus ────────────────────────────────────────────────────────────────

def _walk(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _walk(child)
        child = child.get_next_sibling()


def _named(page, name):
    return next(b for b in _walk(page) if isinstance(b, Gtk.Button) and any(
        isinstance(w, Gtk.Label) and w.get_label() == name for w in _walk(b)))


def test_another_layout_keeps_the_words_and_undo_brings_the_first_back(win):
    import layout_menu
    win._add([slide_items.text_item('John\nA new year')])
    _named(layout_menu.change_page(win), 'Title slide').emit('clicked')
    assert win.items[0] == {'kind': 'text', 'title': '',
                            'words': 'John\nA new year', 'layout': 'title'}
    _named(layout_menu.change_page(win), 'Simple').emit('clicked')
    assert 'layout' not in win.items[0]
    win._undo()
    win._undo()
    assert 'layout' not in win.items[0]


def test_one_layout_for_every_hymn_and_song_is_one_change(win):
    import layout_menu
    ids = [h['id'] for h in hymnal.hymns()[:2]]
    win._add([{'kind': 'hymn', 'hymn': i, 'stanzas': []} for i in ids])
    win._add([slide_items.text_item('a')])
    win._viewed = 0
    page = layout_menu.change_page(win)
    next(w for w in _walk(page) if isinstance(w, Gtk.Switch)).set_active(True)
    _named(page, 'Two verses').emit('clicked')
    assert [i.get('layout') for i in win.items] == ['pair', 'pair', None]
    win._undo()
    assert [i.get('layout') for i in win.items] == [None] * 3


def test_a_layout_is_not_offered_for_what_has_none(win):
    win._add([{'kind': 'creed', 'creed': 'apostles'}])
    assert not win._layout_btn.get_visible()
    win._add([slide_items.text_item('a')])
    assert win._layout_btn.get_visible()


def _form(win, item, at=None):
    import layout_menu
    return layout_menu.edit(win, at, item, {**item, 'words': 'x\ny'})._form


@pytest.mark.parametrize('layout', orders.LAYOUTS['text'])
def test_the_form_gives_back_the_words_it_was_given(win, layout):
    item = _text(layout, WORDS[layout])
    assert _form(win, item, 0).made() == item


def test_a_form_needs_its_first_line(win):
    form = _form(win, _text('body', ''))
    assert form.keep() is False and not win.items
    form.rows['head'].set_text('This week')
    form.listed.set_active(True)
    assert form.keep() is True
    assert win.items == [_text('body', 'This week')]


def test_more_words_than_a_form_has_lines_are_edited_as_ones_own(win):
    win._add([_text('title', 'One\na\n\nTwo')])
    dialog = win._edit_text(0)
    assert isinstance(dialog, Adw.Dialog) and not hasattr(dialog, '_form')


def test_a_second_bible_chosen_for_a_passage_is_seen(win, monkeypatch):
    win._add([_passage('centred')])
    monkeypatch.setattr(win, '_bible_rows',
                        lambda *a: lambda: ('KJVA', 'BSB'))
    monkeypatch.setattr(slide_items, 'passages', lambda *a:
                        slide_items.Passages('', [_passage(second='BSB')]))
    done = []
    monkeypatch.setattr(win, '_dialog', lambda t, b, d, *a, **k: done.append(d))
    win._edit_passage(0)
    done[0]()
    assert slide_layouts.now(win.items[0]) == 'beside'


def test_lines_made_even_are_no_more_than_they_were():
    setting = slides.Setting(0, 0, centred=True, even=True)
    font = slides._font('Newsreader', 90, 500)
    for tenth in range(120):
        width = 900 + tenth / 10
        layout = slides._layout(VERSE * 3, font, 90, width, True)
        high = layout.get_pixel_size()[1]
        slides._evened(slides.Placed(layout, 0, 0), 0, 0, width, setting)
        assert layout.get_pixel_size()[1] == high


def test_a_form_changes_the_name_in_the_order_and_a_credit(win, picture):
    named = {**_text('point', 'One thing'), 'title': 'Sermon'}
    form = _form(win, named, 0)
    form.rows['name'].set_text('First point')
    assert form.made() == {**named, 'title': 'First point'}
    side = {**picture(30, 40), 'layout': 'left', 'caption': 'Hills\nand more'}
    form = _form(win, side, 0)
    assert form.made() == side
    form.rows['credit'].set_text('Me')
    assert form.made()['credit'] == 'Me'


def test_a_closed_window_drops_the_menu_with_a_menu_inside(win):
    """Its inner button would keep the whole window in memory."""
    popover = win._plus_btn.get_popover()
    popover.set_child(win._add_menu())
    assert win._on_close(None) is False
    assert popover.get_child() is None
    win.disconnect_by_func(win._on_close)       # the fixture closes it too


# ── Beauty ───────────────────────────────────────────────────────────────────

def _light(colour):
    """Relative luminance."""
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
               for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    a, b = sorted((_light(a), _light(b)), reverse=True)
    return (a + 0.05) / (b + 0.05)


@pytest.mark.parametrize('look', slides.LOOKS)
def test_every_look_can_be_read_from_the_back(look):
    style = Style(look=look)
    assert _contrast(style.paper, style.ink) > 12
    assert _contrast(style.paper, style.accent) > 3
    _old, red = slide_items._RED[style.dark]
    assert _contrast(style.paper, red) > 6


@pytest.mark.parametrize('grey', [0, 90, 160, 255])
def test_light_words_can_be_read_over_any_picture(grey, tmp_path):
    pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 60, 40)
    pix.fill(grey << 24 | grey << 16 | grey << 8 | 0xff)
    path = str(tmp_path / 'p.png')
    pix.savev(path, 'png', [], [])
    style = slide_layouts.over_picture(STYLE)
    for _down, dark in slide_layouts._veil(path):
        seen = round(grey * (1 - dark) + 10 * dark)
        assert _contrast(f'#{seen:02x}{seen:02x}{seen:02x}', style.ink) > 4.5


@pytest.mark.parametrize('shape', [(300, 900), (1600, 900), (2400, 500)])
def test_a_picture_behind_the_words_fills_the_slide(picture, shape):
    item = {**picture(*shape), 'layout': 'behind',
            'caption': 'The Good Shepherd\nHe knows his own'}
    assert orders.clean(item) == item
    for width in (1440.0, 1920.0):
        slide, = slide_items.build(item, replace(STYLE, width=width)).slides
        texture = slides._texture(slide.image)
        x, y, w, h = slides._picture_place(slide, texture)
        assert x <= 0.1 and y <= 0.1
        assert x + w >= width - 0.1 and y + h >= slides.H - 0.1
        assert w / h == pytest.approx(shape[0] / shape[1])
        _fits(slide)
        assert 'He knows his own' in slide.words()
        assert slides.png(slide, 320).startswith(b'\x89PNG')
        assert slides.pdf([slide]).startswith(b'%PDF')


def test_a_picture_behind_needs_no_words_and_takes_many(picture):
    item = {**picture(1600, 900), 'title': '', 'layout': 'behind'}
    bare, = slide_items.build(item, STYLE).slides
    assert not bare.heads and not bare.units
    many = {**item, 'caption': 'A heading\n' + VERSE * 20}
    made = slide_items.build(many, STYLE).slides
    assert ' '.join(s.words() for s in made).count('only Son') == 20
    assert all(s.side == 'behind' and s.veil for s in made)


def test_a_passage_over_a_picture_is_light_and_falls_back(bible, picture):
    bible['KJVA'] = [(16, f'<font color="red">{VERSE}</font>'), (17, VERSE)]
    more = {k: v for k, v in picture(1600, 900).items()
            if k in ('source', 'image', 'credit')}
    slide = slide_items.build(_passage('behind', **more), STYLE).slides[0]
    assert slide.style.dark and slide.side == 'behind'
    markup = slide.units[0].cols[0][0].markup
    assert slide.style.ink in markup and slide_items._RED[True][1] not in markup
    for gone in ({**more, 'image': 'gone.jpg'}, {}):
        slide = slide_items.build(_passage('behind', **gone), STYLE).slides[0]
        assert not slide.style.dark and not slide.image


def test_no_word_is_alone_on_a_last_line():
    for n in range(8, 40):
        words = ' '.join(['everlasting'] * n) + ' life.'
        made = slides.make([slides.Unit(((slides.Line(words),),))], STYLE,
                           slides.Setting(76, 76, edge=True))
        for s in made:
            layout = s.placed()[0].layout
            lines = layout.get_line_count()
            if lines > 2:
                last = layout.get_line_readonly(lines - 1).start_index
                assert len(layout.get_text().encode()[last:].split()) > 1
            _fits(s)


def test_the_marks_in_words_are_printed_ones(bible):
    bible['KJVA'] = [(16, "God's elect, the disciples' feet")]
    slide = slide_items.build(_passage(), STYLE).slides[0]
    assert 'God’s elect, the disciples’ feet' in slide.words()
    own = slide_items.build(slide_items.text_item("We're glad"), STYLE)
    assert own.slides[0].words() == 'We’re glad'


def test_the_words_under_a_heading_are_no_larger_than_it():
    for layout in ('body', 'columns'):
        slide = slide_items.build(_text(layout, 'Week\n- a\n- b'),
                                  STYLE).slides[0]
        head = slide.heads[0].layout.get_font_description().get_size()
        assert slide.size * 1024 < head


def test_a_look_is_picked_from_its_picture(win, monkeypatch):
    import layout_menu
    win._add([slide_items.text_item('Welcome')])
    picked = []
    win._control.set_look = lambda **k: picked.append(k['look'])
    grid = layout_menu.look_grid(win)
    cells = [grid.get_child_at(i % 3, i // 3) for i in range(6)]
    assert [c.has_css_class('slide-live') for c in cells].count(True) == 1
    cells[4].emit('clicked')
    assert picked == ['olive'] and set(slides.LOOKS) >= set(picked)
    assert [c.has_css_class('slide-live') for c in cells] == [
        i == 4 for i in range(6)]


def _painted(path, wide, high, busy):
    """A plain picture with a chequered band `busy` rows down."""
    pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, wide, high)
    pix.fill(0x808080ff)
    for y in range(*busy, 20):
        for x in range(y // 20 % 2 * 20, wide - 20, 40):
            pix.new_subpixbuf(x, y, 20, 20).fill(0xffffffff)
    pix.savev(path, 'png', [], [])
    return path


def test_a_tall_picture_shows_where_the_most_is_going_on(tmp_path):
    path = _painted(str(tmp_path / 'low.png'), 400, 800, (500, 640))
    top = slides._best_part(path, 0.28) * 800
    assert 380 <= top <= 500            # the band, and in the upper part
    # Little is lost here, so it starts where the heads are.
    assert slides._best_part(path, 0.7) == 0


def test_the_part_shown_can_be_chosen(win, picture):
    import layout_menu
    item = {**picture(400, 800), 'layout': 'behind'}
    win._add([item])
    row = layout_menu._part_row(win, 0)
    parts = row.get_last_child()
    assert parts.get_active_name() == 'auto'
    seen = {}
    for part in orders.PARTS:
        parts.set_active_name(part)
        assert win.items[0]['shown'] == part
        assert orders.clean(win.items[0]) == win.items[0]
        slide, = slide_items.build(win.items[0], STYLE).slides
        seen[part] = slides._picture_place(
            slide, slides._texture(slide.image))[1]
    assert seen['top'] == 0 > seen['middle'] > seen['bottom']
    parts.set_active_name('auto')
    assert 'shown' not in win.items[0]
    win._undo()
    assert win.items[0]['shown'] == 'bottom'
    assert 'shown' not in orders.clean({**item, 'shown': 'left'})


def _broken(picture, ending='png'):
    """An item whose picture has its beginning and no more."""
    item = {**picture(900, 1600), 'layout': 'behind'}
    path = slide_items.picture_file(item)
    kept = open(path, 'rb').read()
    open(path, 'wb').write(kept[:60])
    for cached in (slides._texture, slides._best_part,
                   slide_layouts._brightest):
        cached.cache_clear()
    return item


def test_a_damaged_picture_does_not_stop_a_service(bible, picture):
    item = _broken(picture)
    for made in (slide_items.build(item, STYLE),
                 slide_items.build(_passage('behind', **{
                     k: item[k] for k in ('source', 'image', 'credit')}),
                     STYLE)):
        for slide in made.slides:
            assert slides.png(slide, 320).startswith(b'\x89PNG')


def test_light_words_have_a_dark_ground_under_a_clear_picture(picture):
    """On the screen as in the file: a see-through picture darkens nothing."""
    item = {**picture(1600, 900), 'layout': 'behind'}
    clear = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 160, 90)
    clear.fill(0)
    clear.savev(slide_items.picture_file(item), 'png', [], [])
    slides._texture.cache_clear()
    slide, = slide_items.build(item, STYLE).slides
    snap = Gtk.Snapshot()
    slides.snapshot(slide, snap, 1920, 1080, STYLE)
    drawn = snap.to_node().serialize().get_data().decode()
    red, green, blue = (int(slide.style.paper[i:i + 2], 16) for i in (1, 3, 5))
    assert f'rgb({red},{green},{blue})' in drawn.replace(', ', ',')


def test_the_creeds_menu_closes_after_a_choice(win):
    import layout_menu
    chosen = []
    menu = Gtk.Popover()
    menu.set_child(layout_menu._rows([('One', lambda: chosen.append(1))],
                                     lambda act: act()))
    closed = []
    menu.popdown = lambda: closed.append(True)
    row = menu.get_child()
    while not isinstance(row, Gtk.Button):
        row = row.get_first_child()
    row.emit('clicked')
    assert chosen == [1] and closed == [True]


@pytest.mark.parametrize('layout', ['body', 'columns'])
@pytest.mark.parametrize('n', [9, 14, 23])
def test_a_long_list_stays_on_its_slides(layout, n):
    """The space between its lines counts when it is cut."""
    words = 'A heading\n' + '\n'.join(
        f'- number {i} ' + 'of a list ' * (i % 4) for i in range(n))
    made = slide_items.build(_text(layout, words), STYLE).slides
    for slide in made:
        _fits(slide)
    said = ' '.join(s.words() for s in made)
    assert all(f'number {i}' in said for i in range(n))


def test_the_slides_to_begin_with_fit_a_small_window(win):
    """Beside the slide on the screen, too: an order emptied in a service."""
    win._control.live = True
    win.items = []
    win._commit()
    for side in (win._left, win._right):
        side.set_size_request(220, -1)
    least = win._toasts.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    assert win._right.get_visible() and least <= win.get_size_request()[0]
