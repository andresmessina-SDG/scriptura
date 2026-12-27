"""The Creeds page: its layout helper, and the widget driven without a screen.

The widgets are built and driven, never presented; a display is still needed
to build them (see test_genealogy_reader.py for why that is a skip, not a
failure).
"""
import time

import pytest
from gi.repository import Gdk, GLib, Gtk

Gtk.init_check()
if Gdk.Display.get_default() is None:
    pytest.skip('needs a display: building real GTK widgets without one '
                'segfaults rather than failing',
                allow_module_level=True)

import creeds
import creeds_view as cv
import settings


def _pump(n=20):
    ctx = GLib.MainContext.default()
    for _ in range(n):
        while ctx.pending():
            ctx.iteration(False)


def test_spread_keeps_order_gap_and_bounds():
    items = [{'y': y} for y in (100, 101, 102, 103, 400, 5)]
    cv.spread(items, 24, 0, 500)
    ys = [it['py'] for it in items]
    assert ys == sorted(ys)
    assert all(b - a >= 24 - 1e-9 for a, b in zip(ys, ys[1:]))
    assert ys[0] >= 0 and ys[-1] <= 500
    # A crowded run is centred on its true places.
    run = [it for it in items if 100 <= it['y'] <= 103]
    mean_py = sum(it['py'] for it in run) / 4
    assert abs(mean_py - 101.5) < 1


def test_spread_stays_inside_when_crowded_at_the_foot():
    items = [{'y': 498} for _ in range(5)]
    cv.spread(items, 24, 0, 500)
    assert max(it['py'] for it in items) <= 500


def test_ref_label_keeps_the_verse():
    link = {'ref': '1 Corinthians 15:3-4', 'book': '1 Corinthians'}
    assert cv.ref_label(link).endswith('15:3-4')


@pytest.fixture
def page():
    settings.put('creeds_tab', 'apostles')
    settings.put('creeds_text', 'en')
    pg = cv.CreedsPage(None)
    pg.render()
    _pump()
    yield pg
    pg._detach_font_provider()


def test_the_page_opens_on_the_apostles_creed(page):
    assert page.current_creed() == 'apostles'
    assert len(page._rows) == len(creeds.phrases('apostles'))


def test_picking_a_line_and_putting_it_down(page):
    page.select_line('5a')
    assert page._sel == '5a'
    assert {link['ref'] for _p, link in page._active()} >= {'Ephesians 4:9'}
    page.select_line('5a')
    assert page._sel is None and not page._active()


def test_picking_a_book_lights_its_lines(page):
    page.select_book('John')
    lines = {p['id'] for p, _l in page._active()}
    assert '12a' in lines and '2b' in lines
    assert page._sel is None


def test_show_line_turns_to_the_creed(page):
    page.show_line('nicene', '7c')
    _pump()
    assert page.current_creed() == 'nicene'
    assert page._sel == '7c'
    assert settings.get('creeds_tab') == 'nicene'


def test_up_and_down_walk_the_lines(page):
    page.select_line('1a')
    page._on_key(None, Gdk.KEY_Down, 0, 0)
    assert page._sel == '1b'
    page._on_key(None, Gdk.KEY_Up, 0, 0)
    assert page._sel == '1a'


def test_escape_puts_the_line_down(page):
    page.select_line('2b')
    assert page._on_escape(None, Gdk.KEY_Escape, 0, 0)
    assert page._sel is None


def test_the_original_text_marks_every_form_of_a_chosen_word(page):
    page.show_line('athanasian', '3')
    page._text_orig.set_active(True)
    _pump()
    markup = page._texts['3'].get_label()
    # "Trinitate" and "Trinitatem" both, and "catholica".
    assert markup.count('underline="single"') == 3
    assert settings.get('creeds_text') == 'orig'


def test_the_disputed_mark_covers_only_the_disputed_words(page):
    page.show_line('athanasian', '23')
    _pump()
    markup = page._texts['23'].get_label()
    assert 'underline="error"' in markup
    assert '>and of the Son</span>' in markup


def test_the_lines_follow_the_reading_size(page):
    """A widget's own CSS provider styles that widget only, so a size loaded
    on the page never reached its lines. Each line carries it now, and a
    line built after the size changes (another creed) carries it too."""
    from gi.repository import Pango

    import styles
    px = styles.prose_pt(30) * 4 / 3     # held to 26pt, then matched

    def size(label):   # in px: GTK sets the font in pixels
        return label.get_pango_context().get_font_description().get_size()

    page.apply_font_size(30)
    _pump()
    text = next(iter(page._texts.values()))
    assert size(text) == pytest.approx(px * Pango.SCALE, abs=80)
    page.show_line('nicene', '1a')
    _pump()
    assert size(next(iter(page._texts.values()))) == pytest.approx(px * Pango.SCALE, abs=80)


def test_the_strip_stays_put_while_the_lines_scroll(page):
    """The strip was once as tall as the creed, so a line near the top sent
    its New Testament threads off the foot of the pane. It sits beside the
    scroller now, never in it."""
    assert page._lines.is_ancestor(page._scroll)
    assert not page._strip.is_ancestor(page._scroll)
    assert not page._labels.is_ancestor(page._scroll)


def test_too_many_labels_close_up_and_never_pile():
    """Thirty books at 21px want more than a short pane's strip: they close
    up evenly instead of being pushed past its top onto one another."""
    items = [{'y': 10 + i, 'n': 1} for i in range(30)]
    kept = cv.fit(items, 21, 17, 0, 540)
    assert len(kept) == 30
    ys = [it['py'] for it in kept]
    assert ys[0] >= 0 and ys[-1] <= 540
    assert all(b - a >= 17 for a, b in zip(ys, ys[1:]))


def test_past_the_least_gap_the_smallest_go():
    items = [{'y': i, 'n': 1 if i % 2 else 5} for i in range(30)]
    kept = cv.fit(items, 21, 17, 0, 170)
    assert len(kept) == 11
    assert all(it['n'] == 5 for it in kept)


def test_each_opening_example_is_a_real_thread_of_its_kind():
    for cid, kinds in cv.EXAMPLES.items():
        by_id = {p['id']: p for p in creeds.phrases(cid)}
        for kind, (pid, ref) in kinds.items():
            assert any(link['ref'] == ref and link['kind'] == kind
                       for link in by_id[pid]['links']), (cid, kind, ref)


def test_the_opening_offers_a_line_to_try_for_each_thread(page):
    page._wide = True
    opening = page._detail()
    examples = []
    child = opening.get_first_child()
    stack = [opening]
    while stack:
        w = stack.pop()
        if w.has_css_class('creeds-example'):
            examples.append(w)
        c = w.get_first_child()
        while c is not None:
            stack.append(c)
            c = c.get_next_sibling()
    assert child is not None and len(examples) == 3
    examples[0].emit('clicked')
    assert page._sel in {pid for pid, _r in cv.EXAMPLES['apostles'].values()}


def test_beside_the_bible_the_rail_narrows_but_stays(page):
    """In the split a verse opens, the pane is about 500px: the threads stay,
    on a narrower rail."""
    page._wide, page._narrow = False, False
    page._apply_width()
    assert page._rail.get_visible()
    assert page._field.get_size_request()[0] == cv.COMPACT_FIELD_W
    page._wide = True
    page._apply_width()
    assert page._field.get_size_request()[0] == cv.FIELD_W


def test_large_text_widens_the_label_column(page, monkeypatch):
    """With GNOME's Large Text the labels grew past their 128px column, the
    column grew after the threads were measured, and every thread ended a
    label's width away from its dot, on the label's first letter."""
    monkeypatch.setattr(cv, 'text_scale', lambda _w: 1.3)
    page._wide, page._narrow = False, False
    page._apply_width()
    labels = page._labels.get_size_request()[0]
    assert labels == round(cv.COMPACT_LABELS_W * 1.3)
    assert page._rail_room.get_size_request()[0] == (
        cv.COMPACT_FIELD_W + cv.STRIP_W + labels + cv.RAIL_END)


def test_a_label_wider_than_its_column_widens_it(page):
    """A long reference (a translation, or Large Text past the planned
    factor) widens the column on purpose, and the room beside the lines
    with it, rather than pushing the strip under the threads."""
    page._set_labels_w(300)
    assert page._labels.get_size_request()[0] == 300
    field = page._field.get_size_request()[0]
    assert page._rail_room.get_size_request()[0] == (
        field + cv.STRIP_W + 300 + cv.RAIL_END)


def test_show_line_twice_keeps_the_line_selected(page):
    """Clicking a creed mark twice (or two verses sharing a line) keeps the
    line open instead of toggling it off."""
    page.show_line('nicene', '7c')
    _pump()
    assert page._sel == '7c'
    page.show_line('nicene', '7c')
    _pump()
    assert page._sel == '7c'


def test_ctrl_and_alt_arrows_are_not_stolen_and_unknown_ids_are_safe(page):
    page.select_line('1a')
    assert not page._on_key(None, Gdk.KEY_Down, 0, Gdk.ModifierType.CONTROL_MASK)
    assert not page._on_key(None, Gdk.KEY_Down, 0, Gdk.ModifierType.ALT_MASK)
    assert page._sel == '1a'
    # Unknown line/book ids must not crash.
    page.select_line('nonexistent')
    assert page._sel == '1a'
    page.select_book('NotABook')
    assert page._book is None


def test_switching_language_in_compact_width_keeps_inline_detail(page):
    page._wide, page._narrow = False, False
    page._apply_width()
    page.select_line('1a')
    _pump()
    assert page._inline is not None and page._inline.get_parent() is page._lines
    page._text_orig.set_active(True)
    _pump()
    assert page._inline is not None and page._inline.get_parent() is page._lines


def test_initial_font_size_follows_the_pane():
    from types import SimpleNamespace
    from gi.repository import Pango
    import styles
    pane = SimpleNamespace(_font_size=24, _place_changed=lambda: None)
    pg = cv.CreedsPage(pane)
    pg.render()
    _pump()
    text = next(iter(pg._texts.values()))
    assert text.get_pango_context().get_font_description().get_size() == (
        pytest.approx(styles.prose_pt(24) * 4 / 3 * Pango.SCALE, abs=80))
    pg._detach_font_provider()


def test_tab_switch_resets_scroll_to_top(page):
    win = Gtk.Window(default_width=1000, default_height=500)
    win.set_child(page.widget)
    win.present()
    _pump(30)
    page._tabs.set_active_name('athanasian')
    _pump(20)
    adj = page._scroll.get_vadjustment()
    adj.set_value(adj.get_upper())
    assert adj.get_value() > 0
    page._tabs.set_active_name('apostles')
    _pump(20)
    assert adj.get_value() == 0
    win.destroy()
    _pump(10)
    assert page._in_view_timer == 0
    assert page._layout_idle == 0
    assert page._reveal_idle == 0
    assert page._provider_display is None


# ── the chosen line's place, measured in a window ────────────────────────────

def _frames(seconds=0.4):
    """Let the window draw: lines are laid out only as frames are."""
    ctx = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.004)


def _settles(check, seconds=3.0):
    """Whether `check` comes true and is still true a few frames on. A
    window without a screen draws when it likes, so this waits for it."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _frames(0.05)
        if check():
            _frames(0.3)
            if check():
                return True
    return False


@pytest.fixture
def beside(page):
    """The page as it is beside a Bible: a line's verses open under it."""
    win = Gtk.Window(default_width=640, default_height=600)
    win.set_child(page.widget)
    win.present()
    _frames(0.6)
    if page._scroll.get_height() < 100 or page._wide:
        win.destroy()
        pytest.skip('the window was not laid out')
    yield page
    win.destroy()
    _pump(10)


def _y(page, pid):
    ok, b = page._rows[pid].compute_bounds(page._scroll)
    assert ok
    return b.get_y()


def _in_view(page, pid):
    y = _y(page, pid)
    return -1 <= y and y + page._rows[pid].get_height() <= (
        page._scroll.get_height() + 1)


def test_a_clicked_line_stays_where_it_was(beside):
    """The verses open above it close, about 2000px of them, and the page
    kept its scroll: the line clicked ended far above the window."""
    beside._rows['1a'].emit('clicked')
    assert _settles(lambda: _y(beside, '3a') > beside._scroll.get_height())
    adj = beside._scroll.get_vadjustment()
    adj.set_value(adj.get_value() + _y(beside, '3a') - 200)
    assert _settles(lambda: abs(_y(beside, '3a') - 200) <= 1)
    beside._rows['3a'].emit('clicked')
    assert beside._sel == '3a'
    assert _settles(lambda: abs(_y(beside, '3a') - 200) <= 2
                    and beside._inline.get_height() > 0), _y(beside, '3a')


def test_a_mark_in_the_bible_lands_on_its_line(beside):
    for cid, pid in (('athanasian', '38'), ('nicene', '9a'), ('nicene', '2a')):
        beside.show_line(cid, pid)
        assert _settles(lambda: _in_view(beside, pid)), (cid, pid)


def test_the_arrows_keep_the_line_in_view(beside):
    beside.show_line('athanasian', '1')
    assert _settles(lambda: _in_view(beside, '1'))
    for key in [Gdk.KEY_Down] * 4 + [Gdk.KEY_Up] * 2:
        beside._on_key(None, key, 0, 0)
        assert _settles(lambda: _in_view(beside, beside._sel)), beside._sel


def test_a_line_is_brought_into_view_when_the_frame_is_late(beside):
    """A window held up for more than a second gave up on the scroll."""
    beside.show_line('athanasian', '1')
    assert _settles(lambda: _in_view(beside, '1') and not beside._bring)
    last = list(beside._rows)[-1]
    beside._want_in_view(last)
    GLib.source_remove(beside._in_view_timer)
    beside._on_in_view_timeout()
    assert _settles(lambda: _in_view(beside, last))
    assert beside._bring is None and not beside._settle_handler


def test_a_book_picked_from_the_foot_shows_its_first_line(beside):
    adj = beside._scroll.get_vadjustment()
    adj.set_value(adj.get_upper())
    _frames()
    beside.select_book('John')
    first = beside._books['John'][0][0]['id']
    assert _settles(lambda: _in_view(beside, first))


# ── what narrower panes are given ────────────────────────────────────────────

def _all(widget):
    yield widget
    for child in cv._children(widget):
        yield from _all(child)


def _said(widget):
    return [w.get_text() for w in _all(widget) if isinstance(w, Gtk.Label)]


def test_the_opening_folds_after_the_creed_beside_a_bible(page):
    page._wide = False
    page._apply_width()
    assert page._about.get_visible() and page._about_body is None
    page._about_fold.emit('clicked')
    said = _said(page._about_body)
    assert 'An Orthodox Creed, General Baptists, 1679' in said
    page._tabs.set_active_name('chalcedon')     # another creed: folded again
    assert page._about_body is None
    page._wide = True
    page._apply_width()
    assert not page._about.get_visible()


def test_the_charter_of_three_creeds_is_not_shown_for_the_fourth(page):
    page._wide = True
    assert any('Three Creeds' in s for s in _said(page._detail()))
    page._tabs.set_active_name('chalcedon')
    assert not any('Three Creeds' in s for s in _said(page._detail()))


def test_the_card_under_a_line_does_not_say_it_again(page):
    p = next(p for p in creeds.phrases('apostles') if p['id'] == '2a')
    en, la = p['en'].strip(), p['orig']
    page._wide = False
    page.select_line('2a')
    assert en not in _said(page._inline) and la in _said(page._inline)
    page._text_orig.set_active(True)
    assert en in _said(page._inline) and la not in _said(page._inline)
    page._wide = True
    page._show_detail()
    assert {en, la} <= set(_said(page._detail()))


def test_verses_and_quotations_can_be_selected(page):
    page.select_line('5a')
    chosen = {'creeds-verse', 'creeds-quote', 'creeds-orig-verse'}
    found = [w for w in _all(page._detail()) if isinstance(w, Gtk.Label)
             and chosen & set(w.get_css_classes())]
    assert found
    # Not focusable: Tab keeps to what can be pressed.
    assert all(w.get_selectable() and not w.get_focusable() for w in found)


def test_the_two_rows_of_names_follow_the_one(page):
    first, second = page._pairs
    assert first.get_active_name() == 'apostles'
    assert not second.get_active_name()
    second.set_active_name('athanasian')
    assert page.current_creed() == 'athanasian'
    assert page._tabs.get_active_name() == 'athanasian'
    assert not first.get_active_name()
    page.show_line('nicene', '1a')
    assert first.get_active_name() == 'nicene'
    assert not second.get_active_name()


def test_a_later_warning_leads_to_the_first(page):
    page.show_line('athanasian', '42')
    see = next(w for w in _all(page._detail()) if isinstance(w, Gtk.Button)
               and w.has_css_class('creeds-see'))
    see.emit('clicked')
    assert page._sel == '1'
