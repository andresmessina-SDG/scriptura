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
