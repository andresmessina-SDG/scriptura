"""The leader's window: every change is kept, and the screen stays put."""
from types import SimpleNamespace

import pytest
from gi.repository import Adw, Gdk, Gtk

import orders
import paths
import settings
import slide_items
from present_mode import PresentController
from present_show import Show
from slides import Style

A, B, C = (slide_items.text_item(t) for t in ('a\n\na2', 'b', 'c'))


class _Control:
    """The parts of PresentController the window leans on."""
    def __init__(self):
        self.show, self.live, self.began = Show(Style()), False, None
        self.closed = False

    def screens(self):
        return []

    def projector(self):
        return None

    def bibles(self):
        return 'KJVA', ''

    def find_book(self, _module):
        return lambda said: {'john': 'John'}.get(said.lower())

    def today_collect(self):
        return None

    typed = 0

    def begin(self):
        self.live = True

    def end(self):
        self.live = False

    def readings(self, sunday=False):
        return [A, B] if sunday else []

    def leader_closed(self):
        self.closed = True


@pytest.fixture
def win(tmp_path, monkeypatch):
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: builds real widgets')
    monkeypatch.setattr(orders, 'ORDERS_FILE', str(tmp_path / 'orders.json'))
    monkeypatch.setattr(orders, '_cache', None)
    monkeypatch.setattr(paths, 'order_pictures_dir', lambda: str(tmp_path))
    monkeypatch.setattr(settings, 'put', lambda *a: None)
    from order_window import OrderWindow
    made = OrderWindow(_Control())
    yield made
    made.close()


def _kept(win):
    return [i['words'][0] for i in orders.get(win.order_id)['items']]


def test_the_first_thing_added_makes_an_order(win):
    assert win.order_id is None
    win._add([A])
    assert _kept(win) == ['a']
    assert orders.get(win.order_id)['title'] == slide_items.next_sunday()


def test_moving_and_removing_are_kept_and_can_be_undone(win):
    win._add([A, B, C])
    win._move(0, 2)
    assert _kept(win) == ['b', 'c', 'a']
    win._remove(1)
    assert _kept(win) == ['b', 'a']
    win._put_back(win._gone[-1][1])
    assert _kept(win) == ['b', 'c', 'a']
    win._move(0, 99)
    assert _kept(win) == ['c', 'a', 'b']


def test_while_presenting_a_thing_added_comes_next(win):
    win._add([A, B])
    win._control.live = True
    win._show.go(0, 1)
    win._add([C])
    assert _kept(win) == ['a', 'c', 'b']
    assert win._show.slide.words().strip() == 'a2'
    win._show.next()
    assert win._show.slide.words().strip() == 'c'


def test_picking_an_item_while_presenting_does_not_change_the_screen(win):
    win._add([A, B])
    win._control.live = True
    win._show.go(0, 0)
    win._list.select_row(win._list.get_row_at_index(1))
    assert win._show.item == 0
    win._control.live = False
    win._list.select_row(win._list.get_row_at_index(0))
    win._list.select_row(win._list.get_row_at_index(1))
    assert win._show.item == 1


def test_an_edit_shows_at_once(win):
    win._add([A, B])
    win._show.go(0, 1)
    win._change(0, slide_items.text_item('a\n\nmended'))
    assert win._show.slide.words().strip() == 'mended'
    assert orders.get(win.order_id)['items'][0]['words'] == 'a\n\nmended'


def test_what_cannot_be_shown_is_said_over_the_list(win):
    win._add([A, slide_items.bible_item('NoSuchBible', 'John', 3)])
    while win._show.next_unbuilt() is not None:
        win._show.built(win._show.next_unbuilt())
    win._refresh()
    assert win._banner.get_revealed()


def test_an_open_order_grows_from_elsewhere_and_keeps_its_place(win):
    win._add([A, B])
    win._show.go(0, 1)
    orders.add(win.order_id, [C])
    win.show_order(win.order_id, stay=True)
    assert len(win.items) == 3 and win._show.page == 1


def test_a_key_in_a_text_field_is_a_letter(win):
    win._add([A])
    win.present()
    win._entry.grab_focus()
    if isinstance(win.get_focus(), Gtk.Editable):
        assert win._on_key(None, Gdk.KEY_b, 0, Gdk.ModifierType(0)) is False
        assert not win._show.blank
    win.rest_keys()
    assert win._on_key(None, Gdk.KEY_b, 0, Gdk.ModifierType(0)) is True
    assert win._show.blank == 'black'


def test_after_a_click_the_space_bar_goes_on(win):
    win._add([A, B])
    win._control.live = True
    win._show.go(0, 0)
    space = (None, Gdk.KEY_space, 0, Gdk.ModifierType(0))
    win._thumbs[1][0].emit('clicked')
    assert win._show.page == 1
    assert win._on_key(*space) and win._show.item == 1
    win._blank_btn.set_active(True)
    assert win._show.blank == 'black'
    win._on_key(*space)
    assert not win._show.blank


def test_a_passage_over_a_chapter_end_adds_both_parts(win):
    win._control.find_book = lambda _m: {'Isaiah': 'Isaiah'}.get
    win._entry.set_text('Isaiah 52:13-53:12')
    win._take_first()
    assert [i['chapter'] for i in win.items] == [52, 53]


def test_the_order_cannot_be_changed_for_another_while_presenting(win):
    win._add([A])
    win._control.live = True
    win._refresh()
    assert not win._orders_btn.get_sensitive()


def test_an_item_with_nothing_to_show_can_be_picked(win):
    win._add([A, slide_items.bible_item('NoSuchBible', 'John', 3)])
    win._show.go(1, 0)
    assert win._then.get_label() and not win._thumbs
    win._show.prev()
    assert win._show.item == 0


def test_a_long_item_pictures_the_slide_it_has_come_to(win):
    from order_window import _PICTURED
    win._add([slide_items.text_item('\n\n'.join('abcdefghij' * 9))])
    assert len(win._thumbs) == _PICTURED
    win._show.end()
    assert len(win._thumbs) == 90


def _menu_words(page):
    out, child = [], page.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            out.append(child.get_label())
        out += _menu_words(child)
        child = child.get_next_sibling()
    return out


def test_the_readings_are_offered_only_where_there_are_some(win):
    words = _menu_words(win._add_menu())
    assert 'Sunday’s readings' in words and 'The day’s readings' not in words


def test_a_list_of_passages_is_one_row_and_adds_them_all(win):
    win._entry.set_text('John 3:16; 4:1-3')
    win._take_first()
    assert [(i['chapter'], i['verses']) for i in win.items] == [
        (3, [16]), (4, [1, 2, 3])]


def test_dropped_pictures_are_added_and_the_rest_told_of(win, tmp_path,
                                                         monkeypatch):
    import tasks
    monkeypatch.setattr(orders, 'keep_picture', lambda p: {
        '/a/one.jpg': '1.jpg', '/a/two.png': '2.png'}[p]
        if 'txt' not in p else (_ for _ in ()).throw(OSError('no')))
    monkeypatch.setattr(tasks, 'submit', lambda _k, work, apply, _e:
                        apply(work(None)))
    said = []
    win._say = said.append
    win.add_picture_files(['/a/one.jpg', '/a/x.txt', None, '/a/two.png'])
    assert [i['title'] for i in win.items] == ['one', 'two']
    assert len(said) == 1 and said[0].startswith('2 files')


def test_a_file_that_cannot_be_made_leaves_the_old_one(win, tmp_path):
    kept = tmp_path / 'was.pdf'
    kept.write_text('before')

    class _Dialog:
        def save_finish(self, _r):
            from gi.repository import Gio
            return Gio.File.new_for_path(str(kept))

    def fails():
        raise OSError('no')
    win._on_save(_Dialog(), None, fails)
    assert kept.read_text() == 'before'
    win._on_save(_Dialog(), None, lambda: b'after')
    assert kept.read_text() == 'after'


def test_present_begins_at_the_beginning_unless_a_place_was_chosen(win):
    win._add([A])
    win._add([B, C])
    win._toggle_live()
    assert (win._show.item, win._show.page) == (0, 0)
    win._show.go(1, 0)
    win._toggle_live()              # ended by mistake: goes on from there
    win._toggle_live()
    assert win._show.item == 1
    win._toggle_live()
    win._add([A])
    win._list.select_row(win._list.get_row_at_index(2))
    win._toggle_live()
    assert win._show.item == 2


def test_a_dialog_is_ready_to_type_in(win):
    win._add([{'kind': 'picture', 'source': 'file', 'image': 'a.jpg',
               'title': 'Ruth', 'caption': '', 'credit': ''}])
    dialog = win._edit_picture(0)
    # A dialog soon gives the focus to the first thing that takes it: not
    # Cancel, or a space would close it.
    bar = dialog.get_default_widget().get_parent()
    while not isinstance(bar, Adw.HeaderBar):
        bar = bar.get_parent()
    assert not bar.get_can_focus()
    assert dialog.get_default_widget().get_label() == 'Save'
    dialog.force_close()


def test_a_bible_is_found_by_any_word_of_its_name(win):
    win._add([slide_items.bible_item('KJVA', 'John', 3, [16])])
    dialog = win._edit_passage(0)
    found, todo = [], [dialog]
    while todo:
        w = todo.pop()
        if isinstance(w, Adw.ComboRow):
            found.append(w.get_search_match_mode())
        child = w.get_first_child()
        while child is not None:
            todo.append(child)
            child = child.get_next_sibling()
    assert found == [Gtk.StringFilterMatchMode.SUBSTRING] * 2
    dialog.force_close()


def test_an_empty_order_opens_ready_to_type(win, monkeypatch):
    asked = []
    monkeypatch.setattr(win, 'focus_entry', lambda: asked.append(1))
    monkeypatch.setattr(settings, 'get', lambda *a: None)
    here = SimpleNamespace(open_leader=lambda: win, _leader=None, live=False,
                           show=win._show)
    PresentController.open_order(here)
    assert asked
    asked.clear()
    here._leader = win
    win._add([A])
    PresentController.open_order(here)
    assert not asked
