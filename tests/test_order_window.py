"""The leader's window: every change is kept, and the screen stays put."""
import datetime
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

    escape = end

    def windowed(self):
        return False

    def set_wait(self, name):
        self.wait = name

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


# ── Undo ─────────────────────────────────────────────────────────────────────

def test_every_change_can_be_undone_and_done_again(win):
    win._add([A, B])
    win._change(0, slide_items.text_item('z'))
    win._move(0, 1)
    win._remove(0)
    assert _kept(win) == ['z']
    for want in (['b', 'z'], ['z', 'b'], ['a', 'b'], []):
        win._undo()
        assert _kept(win) == want
    win._undo()
    for want in (['a', 'b'], ['z', 'b'], ['b', 'z'], ['z']):
        win._redo()
        assert _kept(win) == want
    win._undo()
    win._add([C])
    win._redo()                 # a new change: nothing to do again
    assert sorted(_kept(win)) == ['b', 'c', 'z']


def test_another_order_has_nothing_of_this_one_to_undo(win):
    win._add([A])
    other = orders.create('Other', [B])
    win.show_order(other)
    win._undo()
    assert _kept(win) == ['b']


def test_a_new_order_begins_empty_after_one_with_items(win):
    win._add([A, B, C])
    win._show.go(2, 0)
    win._new()
    assert win.items == [] and win._show.slide is None
    assert win._list.get_row_at_index(0) is None


def test_undoing_an_edit_keeps_the_screen_on_its_slide(win):
    win._add([A, B])
    win._control.live = True
    win._show.go(0, 1)
    win._change(0, slide_items.text_item('x\n\nx2'))
    assert win._show.slide.words().strip() == 'x2'
    win._undo()
    assert win._show.slide.words().strip() == 'a2' and not win._show.held


# ── While the room is looking ────────────────────────────────────────────────

def test_removing_what_is_on_the_screen_leaves_it_there(win):
    win._add([A, B, C])
    win._control.live = True
    win._show.go(1, 0)
    win._remove(1)
    assert win._show.slide.words().strip() == 'b'
    assert 'taken out' in win._now_label.get_label()
    win._add([slide_items.text_item('n')])
    assert _kept(win) == ['a', 'n', 'c']
    win._show.next()
    assert win._show.slide.words().strip() == 'n'


def test_skipping_what_is_on_the_screen_leaves_it_there(win):
    win._add([A, B])
    win._control.live = True
    win._show.go(0, 0)
    win._with(0, skip=True)
    assert win._show.slide.words().strip() == 'a' and win._show.held
    win._undo()
    assert win._show.slide.words().strip() == 'a' and not win._show.held
    win._with(0, skip=True)
    win._show.next()
    assert win._show.slide.words().strip() == 'b'


def test_choosing_a_line_with_no_slide_does_not_blank_the_room(win):
    win._add([A, {'kind': 'cue', 'title': 'Prayer'}])
    win._control.live = True
    win._show.go(0, 0)
    win._list.emit('row-activated', win._list.get_row_at_index(1))
    assert win._show.slide.words().strip() == 'a'


def test_undoing_a_change_to_many_keeps_the_screen(win):
    win._add([A, B])
    win._control.live = True
    win._show.go(1, 0)
    for i, words in enumerate('xy'):
        new = slide_items.text_item(words)
        win._swap_on_screen(i, new)
        win.items[i] = new
    win._commit()
    win._undo()
    assert win._show.slide.words().strip() == 'b' and not win._show.held


def test_slides_going_round_leave_the_leader_where_they_look(win):
    win._add([{**slide_items.text_item(w), 'every': 5} for w in 'xy'] + [C])
    win._show.go(0, 0)
    win._show.turn_by_itself()
    assert win._viewed == 1             # following
    win._viewed = 2
    win._show.turn_by_itself()
    assert win._show.item == 0 and win._viewed == 2
    win._show.next()
    assert win._show.item == 2


def test_no_undo_under_a_dialog_nor_for_a_change_that_is_none(win):
    win._add([A, B])
    win._change(0, dict(A))
    dialog = win._edit_note(1)
    assert win.undo_key(Gdk.KEY_z, Gdk.ModifierType.CONTROL_MASK) is False
    dialog.force_close()
    win._undo()
    assert win.items == []


def test_the_leader_sees_the_count_the_note_and_the_lines_between(win):
    win._add([A, {'kind': 'cue', 'title': 'Prayer', 'note': 'Ana'}, B])
    win._with(0, note='Stand')
    win._show.go(0, 1)
    assert win._now_label.get_label().endswith('2 of 2')
    assert win._next_label.get_label() == 'Next, after Prayer'
    assert win._note.get_label() == 'Stand\nNext, Prayer: Ana'


# ── Editing ──────────────────────────────────────────────────────────────────

def _rows(dialog, kind):
    todo, out = [dialog], []
    while todo:
        w = todo.pop(0)
        if isinstance(w, kind):
            out.append(w)
        child = w.get_first_child()
        while child is not None:
            todo.append(child)
            child = child.get_next_sibling()
    return out


def test_a_passage_can_be_changed_to_run_over_a_chapter(win):
    win._add([slide_items.bible_item('KJVA', 'John', 3, [16]), B])
    win._with(0, note='Ana')
    dialog = win._edit_passage(0)
    _rows(dialog, Adw.EntryRow)[0].set_text('John 3:35-4:2')
    dialog.get_default_widget().emit('clicked')
    assert [(i.get('chapter'), i.get('note')) for i in win.items] == [
        (3, 'Ana'), (4, 'Ana'), (None, None)]


def test_one_bible_for_every_passage(win, monkeypatch):
    monkeypatch.setattr(slide_items.content, 'text_bible_names',
                        lambda: ['KJVA', 'ESV'])
    monkeypatch.setattr('order_window.sword_bridge.module_has_book',
                        lambda m, b: (m, b) != ('ESV', 'Wisdom'))
    win._add([slide_items.bible_item('KJVA', 'John', 3, [16]), B,
              slide_items.bible_item('KJVA', 'Wisdom', 1)])
    dialog = win._edit_bibles()
    first, second = _rows(dialog, Adw.ComboRow)
    assert first.get_selected_item().get_string() == 'As they are'
    second.set_selected(3)
    dialog.get_default_widget().emit('clicked')
    assert [i.get('second') for i in win.items] == ['ESV', None, '']


def test_a_pasted_song_becomes_one_wherever_it_is_pasted(win):
    said = 'Our Song\n\nVerse 1\na\n\nChorus\nb\n\n© 2015 Ana'
    for edit in (win._edit_text, win._edit_song):
        dialog = edit(None)
        _rows(dialog, Gtk.TextView)[0].get_buffer().set_text(said)
        dialog.get_default_widget().emit('clicked')
        assert win.items[-1] == {
            'kind': 'song', 'title': 'Our Song', 'order': '',
            'words': 'Verse 1\na\n\nChorus\nb', 'credit': '© 2015 Ana'}
    assert [i['title'] for i in orders.songs()] == ['Our Song']


def test_a_song_is_not_saved_with_an_order_it_cannot_sing(win):
    win._add([{'kind': 'song', 'title': 's', 'words': 'a\n\nb', 'order': '',
               'credit': ''}])
    dialog = win._edit_song(0)
    order = next(r for r in _rows(dialog, Adw.EntryRow)
                 if r.get_title() == 'Order sung')
    order.set_text('1, C')
    dialog.get_default_widget().emit('clicked')
    assert order.has_css_class('error') and win.items[0]['order'] == ''
    order.set_text('2 1 2')
    dialog.get_default_widget().emit('clicked')
    assert win.items[0]['order'] == '2 1 2'


def test_pictures_side_by_side_move_on_together(win):
    pictures = [{'kind': 'picture', 'source': 'file', 'image': f'{n}.jpg',
                 'title': n, 'caption': '', 'credit': ''} for n in 'xy']
    win._add([A, *pictures])
    dialog = win._edit_every(1)
    _rows(dialog, Adw.SpinRow)[0].set_value(12)
    dialog.get_default_widget().emit('clicked')
    assert [i.get('every') for i in win.items] == [None, 12, 12]
    dialog = win._edit_every(0)
    _rows(dialog, Adw.SpinRow)[0].set_value(0)
    dialog.get_default_widget().emit('clicked')
    assert 'every' not in win.items[0]


def test_what_was_said_of_an_item_outlives_an_edit(win):
    win._add([A])
    win._with(0, note='Ana', skip=True)
    dialog = win._edit_text(0)
    _rows(dialog, Gtk.TextView)[0].get_buffer().set_text('new')
    dialog.get_default_widget().emit('clicked')
    assert win.items[0] == {**slide_items.text_item('new'), 'note': 'Ana',
                            'skip': True}
    win._with(0, skip=False, note='')
    assert win.items[0] == slide_items.text_item('new')


def test_the_sermons_words_are_beside_the_slide_and_can_be_changed(win):
    win._add([{**A, 'note': 'Stand', 'sermon': 'He leads.'}, B])
    assert win._note.get_label() == 'Stand\n\nHe leads.'
    dialog = win._edit_note(0)
    boxes = _rows(dialog, Gtk.TextView)
    boxes[1].get_buffer().set_text('He stays.')
    dialog.get_default_widget().emit('clicked')
    assert win.items[0]['sermon'] == 'He stays.'
    assert win.items[0]['note'] == 'Stand'
    win._show.go(1, 0)
    assert win._sermon() == '' and not win._note_box.get_visible()
    assert len(_rows(win._edit_note(1), Gtk.TextView)) == 1


def test_a_saved_order_has_the_sermon_only_when_asked(win, monkeypatch):
    saved = []
    monkeypatch.setattr(win, '_save',
                        lambda _t, _e, make: saved.append(make().decode()))
    win._add([A])
    assert win._save_file() is None and len(saved) == 1     # no sermon in it
    win._add([{**B, 'note': 'Stand', 'sermon': 'He leads.'}])
    for answer, there in (('cancel', None), ('without', False),
                          ('with', True)):
        saved.clear()
        dialog = win._save_file()
        assert dialog.get_default_response() == 'without'
        dialog.emit('response', answer)
        dialog.force_close()
        assert [('He leads.' in s, 'Stand' in s) for s in saved] == (
            [] if there is None else [(there, True)])
    assert win.items[1]['sermon'] == 'He leads.'


# ── A service cut short ──────────────────────────────────────────────────────

@pytest.fixture
def cut_short(tmp_path, monkeypatch):
    """A controller as it is at a start, and what is remembered."""
    monkeypatch.setattr(orders, 'ORDERS_FILE', str(tmp_path / 'orders.json'))
    monkeypatch.setattr(orders, '_cache', None)
    kept = {}
    monkeypatch.setattr(settings, 'put', kept.__setitem__)
    monkeypatch.setattr(settings, 'get', lambda k: kept.get(k, {}))
    show = Show(Style())
    show.set_items([A, B])
    here = SimpleNamespace(
        show=show, live=True, _offered=None, toasts=[], did=[],
        began=datetime.datetime(2026, 12, 27, 10),
        _leader=SimpleNamespace(order_id=orders.create('Sunday', [A, B])))
    here._win = SimpleNamespace(_add_toast=here.toasts.append)
    here.open_order = lambda order: here.did.append(order)

    def begin():
        here.live, here.began = True, None
    here.begin = begin
    return here, kept


def test_a_service_cut_short_goes_on_at_its_slide(cut_short):
    here, kept = cut_short
    here.show.go(0, 1)
    PresentController._keep_place(here)
    here.live, here.began = False, None         # the app went, and is back
    here.show.go(0, 0)
    PresentController.offer_to_carry_on(here)
    toast, = here.toasts
    assert toast.get_title() == '“Sunday” was cut short'
    toast.emit('button-clicked')
    assert here.live and here.did == [here._leader.order_id]
    assert (here.show.item, here.show.page) == (0, 1)
    assert here.began == datetime.datetime(2026, 12, 27, 10)
    toast.emit('dismissed')
    assert kept['present_place']


def test_an_offer_sent_away_does_not_come_again(cut_short):
    here, kept = cut_short
    PresentController._keep_place(here)
    here.live = False
    PresentController.offer_to_carry_on(here)
    here.toasts.pop().emit('dismissed')
    assert kept['present_place'] == {}
    PresentController.offer_to_carry_on(here)
    assert here.toasts == []


@pytest.mark.parametrize('change', [
    {'at': 0}, {'at': 1e12}, {'order': 'gone'}, {'item': None},
    {'began': 'x'}, {'began': 1e300}, {'at': None}])
def test_nothing_is_offered_late_or_of_what_is_gone(cut_short, change):
    here, kept = cut_short
    PresentController._keep_place(here)
    kept['present_place'].update(change)
    here.live = False
    PresentController.offer_to_carry_on(here)
    assert here.toasts == []


def test_only_an_order_on_the_screen_is_remembered(cut_short):
    here, kept = cut_short
    began, here.began = here.began, None
    PresentController._keep_place(here)
    here.began, here._leader.order_id = began, None     # the page being read
    PresentController._keep_place(here)
    assert kept == {}


# ── Ending by mistake ────────────────────────────────────────────────────────

def _controller(alone):
    ended, said = [], []
    here = SimpleNamespace(
        _room=SimpleNamespace(_alone=alone), _esc_at=0.0,
        _leader=SimpleNamespace(say_escape=lambda: said.append(1)),
        end=lambda: ended.append(1))
    return here, ended, said


def test_one_esc_does_not_end_it_for_a_room_on_another_screen():
    here, ended, said = _controller(alone=False)
    here._esc_at = -100.0
    PresentController.escape(here)
    assert (ended, said) == ([], [1])
    PresentController.escape(here)
    assert ended == [1]
    here, ended, _said = _controller(alone=True)
    PresentController.escape(here)
    assert ended == [1]


# ── The window itself ────────────────────────────────────────────────────────

def test_an_empty_order_offers_the_slides_to_begin_with(win):
    win.items = []
    win._commit()
    assert win._start.get_visible() and win._start.get_child() is not None
    assert not win._middle_scroll.get_visible()
    assert not win._right.get_visible()         # two blank slides say nothing
    win._add([slide_items.text_item('Welcome')])
    assert not win._start.get_visible() and win._start.get_child() is None
    assert win._middle_scroll.get_visible() and win._right.get_visible()


def test_the_window_says_when_the_room_sees_no_words(win):
    win._add([slide_items.text_item('Welcome')])
    win._show.toggle_blank('black')
    assert not win._now_label.has_css_class('warning')      # nobody sees it
    win._control.live = True
    win._refresh()
    assert win._now_label.get_label() == 'The screen is black'
    assert win._now_said().startswith('On the screen')      # for the phone
    assert win._now_label.has_css_class('warning')
    win._show.toggle_blank('empty')
    assert win._now_label.get_label() == 'The screen is empty'
    win._show.toggle_blank('empty')
    assert win._now_label.get_label().startswith('On the screen')
    assert not win._now_label.has_css_class('warning')


def test_the_time_since_the_start_is_under_the_clock(win):
    win._control.began = None
    assert win._clock_said()[1] == ''
    win._control.began = (datetime.datetime.now()
                          - datetime.timedelta(minutes=23, seconds=5))
    win._tick()
    assert win._since.get_label() == '23 minutes since you began'
    assert win._since.get_visible() and ':' in win._time.get_label()
