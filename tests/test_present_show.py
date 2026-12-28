"""Going through an order: the step, the black screen, the verse after."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from gi.repository import Gdk

import present_room
import present_show
import slide_items
import sword_bridge
from present_show import Show
from slides import Style


def _text(*slides):
    return slide_items.text_item('\n\n'.join(slides))


@pytest.fixture
def show():
    s = Show(Style())
    s.set_items([_text('a', 'b'), {'kind': 'creed', 'creed': 'none'},
                 _text('c')])
    return s


def _on(show):
    return show.slide.words().strip()


def test_the_step_goes_slide_to_slide_then_on_past_what_cannot_be_shown(show):
    seen = [_on(show)]
    for _ in range(4):
        show.next()
        seen.append(_on(show))
    assert seen == ['a', 'b', 'c', 'c', 'c']
    assert show.coming is None
    show.prev()
    assert _on(show) == 'b'


def test_a_step_brings_the_words_back_from_a_black_screen(show):
    show.toggle_blank('black')
    assert show.blank == 'black' and _on(show) == 'a'
    show.next()
    assert not show.blank and _on(show) == 'b'


def test_the_screen_keeps_its_slide_when_the_order_changes(show):
    show.next()
    a, bad, c = show.items
    show.set_items([c, bad, a])
    assert (show.item, _on(show)) == (2, 'b')
    show.set_items([c])
    assert _on(show) == 'c'


def test_every_window_hears_of_a_step(show):
    heard = []
    show.watch(lambda: heard.append(_on(show)))
    show.next()
    assert heard == ['b']


def test_a_change_of_look_keeps_the_place(show):
    show.go(2, 0)
    show.set_style(Style(step=3))
    assert _on(show) == 'c'


def test_the_verse_after_leaves_the_order_as_it_was_written(monkeypatch):
    monkeypatch.setattr(sword_bridge, 'verse_count', lambda *a: 18)
    item = slide_items.bible_item('NoSuchBible', 'John', 3, [16])
    order = [item, _text('c')]
    show = Show(Style())
    show.set_items(order)
    assert show.verse_after() == 17
    show.next_verse()
    show.next_verse()
    assert show.items[0]['verses'] == [16, 17, 18]
    assert show.verse_after() is None
    assert order[0]['verses'] == [16]
    show.set_items([_text('new'), *order])     # an edit while it is showing
    assert show.items[1]['verses'] == [16, 17, 18] and show.item == 1


def test_a_passage_from_the_reading_page_runs_on(monkeypatch):
    monkeypatch.setattr(sword_bridge, 'verse_count', lambda *a: 36)
    roll = present_show.chapter_roll(
        lambda b, c, d: None if c + d < 1 else (b, c + d))
    item = slide_items.bible_item('KJVA', 'John', 3, [16, 17])
    on, _verse = roll(item, 1)
    assert on['verses'] == list(range(18, 37))
    assert roll(item, -1)[0]['verses'] == list(range(1, 16))
    assert roll({**item, 'verses': []}, 1)[0]['chapter'] == 4
    assert roll({**item, 'chapter': 1, 'verses': []}, -1) is None


class _Control:
    def __init__(self, show):
        self.show, self.size, self.typed = show, 0, 0

    def nudge(self, step):
        self.size += step


@pytest.mark.parametrize('key', [
    'Right', 'Down', 'Page_Down', 'space', 'Return'])
def test_these_keys_go_on(show, key):
    assert present_room.turn(_Control(show), Gdk.keyval_from_name(key), 0)
    assert _on(show) == 'b'


@pytest.mark.parametrize('key', ['Left', 'Up', 'Page_Up', 'BackSpace'])
def test_these_keys_go_back(show, key):
    show.go(0, 1)
    assert present_room.turn(_Control(show), Gdk.keyval_from_name(key), 0)
    assert _on(show) == 'a'


def test_the_other_keys(show):
    c = _Control(show)

    def key(name, **more):
        return present_room.turn(c, Gdk.keyval_from_name(name), 0, **more)
    assert key('b') and show.blank == 'black'
    assert key('period') and not show.blank
    assert key('w') and show.blank == 'empty'
    assert key('End') and _on(show) == 'b' and not show.blank
    assert key('Home') and _on(show) == 'a'
    assert key('plus') and key('plus') and key('minus') and c.size == 1
    assert not key('x')
    # In the leader's window a list or a button has its own use for these.
    assert not key('space', widgets_first=True)
    assert not key('Down', widgets_first=True)
    assert key('Right', widgets_first=True) and _on(show) == 'b'


def test_a_number_goes_to_the_verse_that_has_it():
    show = Show(Style())
    show.set_items([
        {'kind': 'hymn', 'hymn': 'openhymnal:219', 'stanzas': [2, 0, 1]},
        _text('a', 'b')])
    assert [show.page_of_number(n) for n in (1, 2, 3)] == [1, 2, 0]
    show.go(1, 0)
    assert [show.page_of_number(n) for n in (0, 1, 2, 3)] == [None, 0, 1, None]
    show.set_items([])
    assert show.page_of_number(1) is None


def _typing(show):
    from present_mode import PresentController
    control = PresentController.__new__(PresentController)
    control.show, control.typed = show, 0
    control._typed_at, control._typed_idle = None, 0
    return control


def test_a_digit_waits_only_where_another_could_follow(show):
    control = _typing(show)
    control.digit(0)
    assert _on(show) == 'a'
    assert present_room.turn(control, Gdk.KEY_KP_2, 0)
    assert _on(show) == 'b' and not control._typed_idle
    show.set_items([_text(*(f's{n}' for n in range(1, 13)))])
    show.go(0, 4)
    control.digit(1)
    assert control._typed_idle and _on(show) == 's5'
    control.digit(2)
    assert _on(show) == 's12' and not control._typed_idle
    control.digit(1)
    assert present_room.turn(control, Gdk.KEY_Return, 0)
    assert _on(show) == 's1' and not control._typed_idle


def test_a_number_is_dropped_when_the_slide_moves_first():
    show = Show(Style())
    show.set_items([_text(*(f's{n}' for n in range(1, 13)))])
    control = _typing(show)
    control.digit(1)
    show.go(0, 6)
    control.go_typed()
    assert _on(show) == 's7'
    control.digit(9)
    assert _on(show) == 's9'


# ── A slide whose item is taken out ──────────────────────────────────────────

def _item(words, **said):
    return {**slide_items.text_item(words), **said}


def _words(show):
    return show.slide.words().strip() if show.slide else None


def test_taking_out_what_is_on_the_screen_does_not_change_it():
    show = Show(Style())
    a, b, c = (_item(x) for x in 'abc')
    show.set_items([a, b, c])
    show.go(1, 0)
    show.set_items([a, c], hold=True)
    assert (_words(show), show.held, show.coming.words().strip()) == (
        'b', True, 'c')
    new = _item('n')
    show.set_items([a, new, c], hold=True)      # added while it is held
    assert _words(show) == 'b'
    show.next()
    assert (_words(show), show.held) == ('n', False)
    show.go(1, 0)
    show.set_items([a, c], hold=True)
    show.prev()
    assert _words(show) == 'a'


def test_the_last_one_taken_out_stays_too_and_can_come_back():
    show = Show(Style())
    a, b = _item('a'), _item('b\n\nb2')
    show.set_items([a, b])
    show.go(1, 1)
    show.set_items([a], hold=True)
    assert _words(show) == 'b2' and show.coming is None
    show.set_style(replace(show.style, look='night'))
    assert _words(show) == 'b2'
    show.set_items([a, b], hold=True)
    assert (show.item, show.page, show.held) == (1, 1, False)
    show.set_items([], hold=True)
    assert _words(show) == 'b2'
    show.next()
    assert _words(show) == 'b2'
    show.set_items([a], hold=True)
    show.next()
    assert _words(show) == 'a'


def test_a_slide_taken_out_is_gone_when_the_presentation_ends():
    show = Show(Style())
    a, b = _item('a'), _item('b')
    show.set_items([a, b])
    show.go(1, 0)
    show.set_items([a], hold=True)
    show.let_go()
    assert (_words(show), show.held) == ('a', False)


def test_without_a_room_the_next_item_takes_the_place():
    show = Show(Style())
    a, b = _item('a'), _item('b')
    show.set_items([a, b])
    show.set_items([b])
    assert _words(show) == 'b' and not show.held


# ── Moving on by themselves ──────────────────────────────────────────────────

def test_slides_go_round_by_themselves_until_next_is_pressed():
    show = Show(Style())
    show.set_items([_item('w'), _item('a\n\na2', every=5), _item('b', every=9),
                    _item('end')])
    assert show.seconds() == 0
    show.next()
    seen = []
    for _ in range(4):
        seen.append((_words(show), show.seconds()))
        show.turn_by_itself()
    assert seen == [('a', 5), ('a2', 5), ('b', 9), ('a', 5)]
    assert show.coming.words().strip() == 'end'
    show.toggle_blank('black')
    assert show.seconds() == 0
    show.next()
    assert _words(show) == 'end'


def test_one_slide_alone_has_nowhere_to_go():
    show = Show(Style())
    show.set_items([_item('a', every=5)])
    assert show.seconds() == 0
    show.set_items([_item('a', every=5), _item('b', every=5, skip=True)])
    assert show.seconds() == 0


def test_a_skipped_item_and_a_line_are_passed_over():
    show = Show(Style())
    show.set_items([_item('a'), {'kind': 'cue', 'title': 'Prayer'},
                    _item('b', skip=True), _item('c')])
    show.next()
    assert _words(show) == 'c'


# ── A clicker, in another window ─────────────────────────────────────────────

def test_a_clicker_turns_the_slides_from_another_window(show):
    shift = Gdk.ModifierType.SHIFT_MASK
    none = Gdk.ModifierType(0)
    assert not present_room.clicker(Gdk.KEY_Page_Down, none)
    present_room.room_sees(SimpleNamespace(show=show))
    try:
        before = show.item, show.page
        assert present_room.clicker(Gdk.KEY_Page_Down, none)
        assert (show.item, show.page) != before
        assert present_room.clicker(Gdk.KEY_Page_Up, none)
        assert (show.item, show.page) == before
        assert not present_room.clicker(Gdk.KEY_Page_Down, shift)
        assert not present_room.clicker(Gdk.KEY_Down, none)
    finally:
        present_room.room_sees(None)
