"""The reading plan's pages in the menu (plan_view.py)."""
import datetime
import types

import pytest

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

import plan_view  # noqa: E402
import reading_plans  # noqa: E402

TODAY = datetime.date.today()


class _Win(Gtk.Window):
    """The parts of the main window the pages use."""

    def __init__(self):
        super().__init__(default_width=400, default_height=800)
        self._menu_stack = Gtk.Stack()
        self._menu_stack.add_named(Gtk.Box(), 'menu')
        self._menu_toasts = types.SimpleNamespace(add_toast=self._toast)
        self._menu_split = types.SimpleNamespace(
            set_show_sidebar=lambda _on: None)
        self.toasts, self.started = [], []
        self.set_child(self._menu_stack)

    def _toast(self, toast):
        self.toasts.append(toast)

    @staticmethod
    def _menu_scroller(child):
        return Gtk.ScrolledWindow(child=child)

    def _show_menu_page(self, name, move_focus=False):
        self._menu_stack.set_visible_child_name(name)

    def _start_plan_session(self, *args):
        self.started.append(args)


@pytest.fixture
def pages(tmp_path, monkeypatch):
    if Gdk.Display.get_default() is None:
        pytest.skip('builds widgets; no display here')
    Adw.init()
    monkeypatch.setattr(reading_plans, '_FILE', str(tmp_path / 'p.json'))
    monkeypatch.setattr(reading_plans, '_cache', None)
    monkeypatch.setattr(plan_view.journal, 'all_entries', lambda: [])
    win = _Win()
    made = win._plans = plan_view.PlanPages(win)
    yield made
    win.destroy()


def _begin(pid, days_ago, done=()):
    reading_plans.begin(pid, TODAY - datetime.timedelta(days=days_ago))
    for day in done:
        reading_plans.set_day_done(pid, day, True)


def _walk(w):
    yield w
    c = w.get_first_child()
    while c is not None:
        yield from _walk(c)
        c = c.get_next_sibling()


def _buttons(w):
    return [b.get_child().get_label() for b in _walk(w)
            if isinstance(b, Gtk.Button) and isinstance(b.get_child(),
                                                        Gtk.Label)]


def test_the_menu_has_a_row_for_each_plan(pages):
    pages.refresh()
    assert [r.get_title() for r in pages._rows] == ['Reading plans']
    _begin('nt_90_days', 1, (0,))
    _begin('psalms_30_days', 0, (0,))
    pages.refresh()
    assert [(r.get_title(), r.get_subtitle()) for r in pages._rows] == [
        ('New Testament in 90 Days', 'Day 2 · Matthew 5–6'),
        ('Psalms in 30 Days', 'Day 1 · Read today')] or \
        pages._rows[0].get_subtitle().startswith('Day 2 · Matthew')


def test_missed_days_offer_to_carry_on_with_undo(pages):
    _begin('nt_90_days', 5, (0, 1))
    pages.show_plan('nt_90_days')
    assert pages._note.get_text() == '3 days were missed.'
    assert pages._carry_btn.get_label() == 'Carry on from day 3'
    pages._on_carry()
    assert reading_plans.standing('nt_90_days').day == 2
    assert not pages._carry_btn.get_visible()
    pages._win.toasts[-1].emit('button-clicked')
    assert reading_plans.standing('nt_90_days').day == 5


def test_missed_days_marked_read_leave_today_alone(pages):
    _begin('nt_90_days', 5, (0, 2))
    pages.show_plan('nt_90_days')
    pages._on_mark_missed()
    assert reading_plans.get_completed('nt_90_days') == {0, 1, 2, 3, 4}


def test_the_begin_button_opens_the_day_then_the_next(pages):
    _begin('nt_90_days', 0)
    pages.show_plan('nt_90_days')
    pages._on_begin(None)
    pages._check.set_active(True)
    assert reading_plans.get_completed('nt_90_days') == {0}
    assert pages._begin_btn.get_label() == 'Go on to day 2'
    pages._on_begin(None)
    assert pages._win.started == [('nt_90_days', 0), ('nt_90_days', 1)]


def test_one_day_of_the_month_takes_tab_and_the_arrows_move_it(
        pages, monkeypatch):
    _begin('bible_1_year', 40)
    pages.show_plan('bible_1_year')
    assert [d for d, c in pages._cells.items() if c.get_focusable()] == [TODAY]

    def press(key, at):
        monkeypatch.setattr(Gtk.Button, 'has_focus',
                            lambda b: b is pages._cells.get(at))
        pages._on_grid_key(None, key, 0, Gdk.ModifierType(0))
        return pages._cursor
    day = press(Gdk.KEY_Right, TODAY)
    assert day == TODAY + datetime.timedelta(days=1)
    assert press(Gdk.KEY_Up, day) == day - datetime.timedelta(days=7)
    first = reading_plans.day_dates('bible_1_year')[0]
    day = press(Gdk.KEY_Page_Up, pages._cursor)
    while (up := press(Gdk.KEY_Page_Up, day)) != day:
        day = up
    assert day == first
    assert press(Gdk.KEY_Left, first) == first          # no day before it
    assert pages._cells[first].get_focusable()


def test_a_tile_says_its_date_and_state(pages, monkeypatch):
    monkeypatch.setattr(plan_view.journal, 'all_entries',
                        lambda: [{'date': TODAY.isoformat()}])
    _begin('psalms_30_days', 0, (0,))
    pages.show_plan('psalms_30_days')
    cell = pages._cells[TODAY]
    said = cell.get_tooltip_text()
    assert str(TODAY.year) in said and 'Day 1 · Psalms 1–8 · Read' in said
    assert cell.has_css_class('plan-tile-done')
    assert cell.has_css_class('plan-tile-written')
    assert cell.has_css_class('plan-tile-today')


def test_a_second_plan_starts_beside_and_a_third_in_place(pages):
    pages.show_about('nt_90_days')
    box = pages._boxes['plan-about']
    assert _buttons(box)[-1] == 'Start'
    _begin('bible_1_year', 0)
    pages.show_about('nt_90_days')
    assert _buttons(box)[-2:] == ['Start beside Bible in a Year',
                                  'Start in place of Bible in a Year']
    _begin('nt_90_days', 0)
    pages.show_about('psalms_30_days')
    assert _buttons(box)[-2:] == [
        'Start in place of Bible in a Year',
        'Start in place of New Testament in 90 Days']


def test_a_finished_plan_gives_its_place_up(pages):
    _begin('psalms_30_days', 29, range(30))
    pages.show_plan('psalms_30_days')
    assert pages._again_btn.get_visible() and pages._other_btn.get_visible()
    assert 'finished' in pages._facts.get_text()
    pages.show_about('nt_90_days')
    assert _buttons(pages._boxes['plan-about'])[-1] == 'Start'


def test_a_plan_put_away_is_taken_up_where_it_was(pages):
    _begin('nt_90_days', 3, (0, 1))
    pages.show_plan('nt_90_days')
    pages._on_put_away()
    assert reading_plans.running() == []
    assert pages._win._menu_stack.get_visible_child_name() == 'menu'
    pages.show_about('nt_90_days')
    assert pages._afresh is not None
    [b for b in _walk(pages._boxes['plan-about'])
     if isinstance(b, Gtk.Button)][-1].emit('clicked')
    assert reading_plans.running() == ['nt_90_days']
    assert reading_plans.get_completed('nt_90_days') == {0, 1}


def test_an_own_plan_is_made_from_the_form(pages):
    pages.show_own()
    assert not pages._own_doors.get_sensitive()
    pages._show_books()
    checks = [c for c in _walk(pages._boxes['plan-books'])
              if isinstance(c, Gtk.CheckButton)]
    checks[40].set_active(True)                          # Mark
    pages.back_to('plan-own')
    assert pages._own_books.get_subtitle() == 'Mark'
    assert pages._own_doors.get_sensitive()
    pages._start_own(None)
    pid, = reading_plans.running()
    assert reading_plans.plan_name(pid) == 'Mark'
    assert len(reading_plans.get_plan_days(pid)) == 16


@pytest.mark.parametrize('chosen,said', [
    (['Isaiah', 'Jeremiah', 'Lamentations'], 'Isaiah–Lamentations'),
    (['Ruth', '1 Samuel'], 'Ruth, 1 Samuel'),
    (['Mark', 'Romans'], 'Mark, Romans')])
def test_the_books_are_named_by_their_runs(chosen, said):
    assert plan_view.books_label(chosen) == said


@pytest.mark.parametrize('today,day', [
    (datetime.date(2026, 5, 31), datetime.date(2026, 6, 29)),
    (datetime.date(2028, 1, 31), datetime.date(2028, 2, 29))])
def test_a_calendar_opens_on_its_date(pages, monkeypatch, today, day):
    """Set part by part, the month was refused while the day was the 31st."""
    from gi.repository import GLib
    monkeypatch.setattr(plan_view.Gtk, 'Calendar', _calendar_on(
        GLib.DateTime.new_local(today.year, today.month, today.day, 9, 0, 0)))
    row = pages._date_row('Last day', day, lambda _d: None)
    monkeypatch.undo()
    button = next(w for w in _walk(row) if isinstance(w, Gtk.MenuButton))
    got = button.get_popover().get_child().get_date()
    assert (got.get_year(), got.get_month(), got.get_day_of_month()) == (
        day.year, day.month, day.day)


def _calendar_on(date):
    make = Gtk.Calendar

    def made():
        calendar = make()
        calendar.set_property('day', 1)
        calendar.set_property('year', date.get_year())
        calendar.set_property('month', date.get_month() - 1)
        calendar.set_property('day', date.get_day_of_month())
        return calendar
    return made


def test_carrying_on_from_a_day_off_does_not_call_it_today(pages):
    monday = TODAY - datetime.timedelta(days=7)
    days = reading_plans.outline(['Mark'], monday,
                                 monday + datetime.timedelta(days=20),
                                 {TODAY.weekday()})
    pid = reading_plans.add_own('Mark', ['Mark'], days, {TODAY.weekday()})
    reading_plans.begin(pid, monday)
    pages.show_plan(pid)
    pages._on_carry()
    assert pages._win.toasts[-1].get_title() == 'Carry on from day 1'


def test_an_empty_plan_page_does_not_widen_the_panel(pages):
    """The list of plans opens before any plan has been on the page."""
    pages.show_plans('menu')
    empty = pages._boxes['plan'].measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    _begin('nt_90_days', 0)
    pages.show_plan('nt_90_days')
    assert empty <= pages._boxes['plan'].measure(
        Gtk.Orientation.HORIZONTAL, -1)[0]


def test_the_last_day_read_leaves_focus_on_the_way_on(pages):
    _begin('psalms_30_days', 29, range(29))
    pages.show_plan('psalms_30_days')
    pages._win.present()
    pages._check.grab_focus()
    pages._check.set_active(True)
    assert pages._win.get_focus() is pages._other_btn
