"""The reading plan's pages in the menu.

The menu itself carries one row for each plan being read, or one offering the
plans. A row opens the plan's own page: the day, what was missed, and a month
of days at a time. From there, or from the menu, the other plans are listed,
each with a page of its own to start it from, and last a page to make one.

Every page is a child of the menu's stack, so the panel keeps its width, its
back arrow and its footer. `reading_plans` holds the plans and the progress;
nothing here decides which day it is.
"""
import datetime
import re
from collections.abc import Callable
from functools import partial
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, GObject, Gtk

import journal
import reading_plans
from a11y import announce, set_accessible_label
from gtk_utils import clear_children, free_when_closed
from i18n import (_, C_, book_label, first_weekday, format_date,
                  month_heading, ngettext, weekday_letters, weekday_name)
from menu_rows import (menu_page, menu_popover, menu_row, menu_separator,
                       menu_title, set_checked)

#: Each page and the one its back arrow leads to. 'plans' goes back to where
#: it was opened from.
_PARENTS = {'plan': 'menu', 'plans': 'menu', 'plan-about': 'plans',
            'plan-own': 'plans', 'plan-books': 'plan-own'}

_MARGIN = 14


def about_minutes(day: list[reading_plans.Reading]) -> str:
    n = reading_plans.minutes(day)
    return ngettext('about {n} minute', 'about {n} minutes', n).format(n=n)


def pace(days: list[list[reading_plans.Reading]]) -> str:
    """'365 days · about 11 minutes a day'."""
    mean = max(1, round(sum(map(reading_plans.minutes, days)) / len(days)))
    return ' · '.join((
        ngettext('{n} day', '{n} days', len(days)).format(n=len(days)),
        ngettext('about {n} minute a day', 'about {n} minutes a day',
                 mean).format(n=mean)))


def books_label(chosen: list[str]) -> str:
    """'Isaiah–Malachi, Romans': runs of neighbours by their ends."""
    order = reading_plans.books()
    runs: list[list[str]] = []
    for book in chosen:
        if runs and order.index(book) == order.index(runs[-1][-1]) + 1:
            runs[-1].append(book)
        else:
            runs.append([book])
    return ', '.join(
        book_label(r[0]) if len(r) == 1 else
        f'{book_label(r[0])}{", " if len(r) == 2 else "–"}{book_label(r[-1])}'
        for r in runs)


def _label(text: str = '', *classes: str, top: int = 0) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    for name in classes:
        label.add_css_class(name)
    label.set_margin_top(top)
    return label


def _wide_button(text: str, clicked: Callable[[], object],
                 suggested: bool = False) -> Gtk.Button:
    label = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER)
    button = Gtk.Button(child=label)
    if suggested:
        button.add_css_class('suggested-action')
    button.connect('clicked', lambda _b: clicked())
    return button


def carry_message(plan_id: str) -> str:
    """What carrying a plan on will have done. On a day off the day it goes
    on from is the next reading day's, not today's."""
    off = datetime.date.today().weekday() in reading_plans.days_off(plan_id)
    return (_('Carry on from day {n}') if off
            else _('Today is now day {n}')).format(
                n=reading_plans.standing(plan_id).carry + 1)


def _held(passages: str) -> str:
    """The passages for a line that may wrap, each number kept beside its
    book: 'Acts' ended one line and '2' stood alone on the next."""
    return reading_plans.unbroken(
        re.sub(r'(?<![;,·]) (?!·)', '\u00a0', passages))


class PlanPages:
    def __init__(self, win: Any) -> None:
        self._win = win
        self.group = Adw.PreferencesGroup()
        self.group.set_margin_start(12)
        self.group.set_margin_end(12)
        self.group.set_margin_bottom(14)
        self._rows: list[Adw.ActionRow] = []
        self._boxes: dict[str, Gtk.Box] = {}
        #: The plan the page shows, and the plans that page was opened over.
        self.plan_id: str | None = None
        self._plans_from = 'menu'
        self._about: str | None = None
        self._month: datetime.date | None = None
        self._cells: dict[datetime.date, Gtk.Button] = {}
        self._grid_key: tuple | None = None
        self._cursor: datetime.date | None = None
        self._setting = False
        self._own: dict[str, Any] = {}

    # ── The menu's rows ──────────────────────────────────────────────────

    def refresh(self) -> None:
        """Re-read the store: the menu's rows, and the page if it is up."""
        for row in self._rows:
            self.group.remove(row)
        self._rows = []
        for pid in reading_plans.running():
            now = reading_plans.standing(pid)
            line = (_('Plan complete') if now.state == 'finished' else
                    _('Day {n} · {passages}').format(
                        n=now.day + 1, passages=reading_plans.format_passages(
                            reading_plans.get_plan_days(pid)[now.day])))
            if now.state == 'read':
                line = _('Day {n} · Read today').format(n=now.day + 1)
            self._add_row(reading_plans.plan_name(pid), line,
                          partial(self.show_plan, pid))
        if not self._rows:
            self._add_row(_('Reading plans'), '',
                          partial(self.show_plans, 'menu'))
        page = self._win._menu_stack.get_visible_child_name()
        if page == 'plan':
            if self.plan_id in reading_plans.running():
                self._fill_plan()
            else:
                self._win._show_menu_page('menu', move_focus=True)
        elif page == 'plans':
            self._fill_plans()

    def _add_row(self, title: str, subtitle: str,
                 activated: Callable[[], object]) -> None:
        row = Adw.ActionRow(title=GLib.markup_escape_text(title),
                            subtitle=GLib.markup_escape_text(subtitle))
        row.set_subtitle_lines(1)
        row.add_prefix(Gtk.Image.new_from_icon_name(
            'scriptura-x-office-calendar-symbolic'))
        row.add_suffix(self._chevron())
        row.set_activatable(True)
        row.connect('activated', lambda _r: activated())
        self.group.add(row)
        self._rows.append(row)

    @staticmethod
    def _chevron() -> Gtk.Image:
        chevron = Gtk.Image.new_from_icon_name('scriptura-go-next-symbolic')
        chevron.add_css_class('dim-label')
        return chevron

    def grab_focus(self) -> None:
        """Back on the menu: the row that led in."""
        if self._rows:
            self._rows[0].grab_focus()

    # ── The pages ────────────────────────────────────────────────────────

    def owns(self, page: str | None) -> bool:
        return page in _PARENTS

    def parent(self, page: str) -> str:
        return self._plans_from if page == 'plans' else _PARENTS[page]

    def title(self, page: str) -> str:
        return {'plan': _('Reading plan'), 'plans': _('Choose a plan'),
                'plan-about': _('Reading plan'),
                'plan-own': _('Make your own plan'),
                'plan-books': _('Books')}[page]

    def _open(self, page: str) -> None:
        self._win._show_menu_page(page, move_focus=True)

    def back_to(self, page: str) -> None:
        """Set a page again as the back arrow returns to it."""
        if page == 'plan':
            self._fill_plan()
        elif page == 'plans':
            self._fill_plans()
        elif page == 'plan-own':
            self._own_changed()

    def _box(self, page: str) -> Gtk.Box:
        """The page's box. All are put in the stack at once, in the order
        they lead on, as its slide goes by that order."""
        if not self._boxes:
            for name in _PARENTS:
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                box.set_margin_start(_MARGIN)
                box.set_margin_end(_MARGIN)
                box.set_margin_top(4)
                box.set_margin_bottom(18)
                self._boxes[name] = box
                self._win._menu_stack.add_named(
                    self._win._menu_scroller(box), name)
            self._build_plan(self._boxes['plan'])
        return self._boxes[page]

    # ── A plan being read ────────────────────────────────────────────────

    def show_plan(self, plan_id: str) -> None:
        self._box('plan')
        if plan_id != self.plan_id:
            self.plan_id, self._month, self._cursor = plan_id, None, None
        self._fill_plan()
        self._open('plan')

    def _build_plan(self, page: Gtk.Box) -> None:
        head = Gtk.Box(spacing=6)
        self._name = _label('', 'caption', 'plan-eyebrow')
        self._name.set_hexpand(True)
        head.append(self._name)
        head.append(self._build_options())
        page.append(head)
        self._passage = _label('', 'plan-today-passage')
        page.append(self._passage)
        self._facts = _label('', 'caption', 'dim-label', top=3)
        page.append(self._facts)

        doors = Gtk.Box(spacing=10)
        doors.set_margin_top(10)
        self._begin_btn = Gtk.Button()
        self._begin_btn.connect('clicked', self._on_begin)
        doors.append(self._begin_btn)
        self._check = Gtk.CheckButton(label=C_('a day of a plan', 'Read'))
        self._check.set_valign(Gtk.Align.CENTER)
        self._check.connect('toggled', self._on_check)
        doors.append(self._check)
        self._again_btn = Gtk.Button(label=_('Read it again'))
        self._again_btn.connect(
            'clicked', lambda _b: self.show_about(self.plan_id))
        doors.append(self._again_btn)
        self._other_btn = Gtk.Button(label=_('Choose another'))
        self._other_btn.add_css_class('suggested-action')
        self._other_btn.connect('clicked', lambda _b: self.show_plans('plan'))
        doors.append(self._other_btn)
        # All four side by side are wider than the panel, and this page sets
        # its width before a plan is on it.
        self._again_btn.set_visible(False)
        self._other_btn.set_visible(False)
        page.append(doors)

        self._note = _label('', 'caption', top=14)
        page.append(self._note)
        self._carry_btn = Gtk.Button()
        self._carry_btn.set_halign(Gtk.Align.START)
        self._carry_btn.set_margin_top(6)
        self._carry_btn.set_tooltip_text(
            _('Today becomes that day, and the days after it follow'))
        self._carry_btn.connect('clicked', lambda _b: self._on_carry())
        page.append(self._carry_btn)

        self._bar = Gtk.ProgressBar()
        self._bar.add_css_class('plan-progress')
        self._bar.set_margin_top(16)
        page.append(self._bar)
        self._count = _label('', 'caption', 'dim-label', top=5)
        page.append(self._count)

        months = Gtk.CenterBox()
        months.set_margin_top(14)
        self._prev = self._month_button('scriptura-go-previous-symbolic',
                                        _('Previous month'), -1)
        self._next = self._month_button('scriptura-go-next-symbolic',
                                        _('Next month'), 1)
        self._month_lbl = Gtk.Label()
        self._month_lbl.add_css_class('heading')
        months.set_start_widget(self._prev)
        months.set_center_widget(self._month_lbl)
        months.set_end_widget(self._next)
        page.append(months)

        self._grid = Gtk.Grid(row_spacing=5, column_spacing=5,
                              column_homogeneous=True, hexpand=True)
        self._grid.add_css_class('plan-grid')
        self._grid.set_margin_top(6)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_grid_key)
        self._grid.add_controller(keys)
        page.append(self._grid)

    def _month_button(self, icon: str, name: str, step: int) -> Gtk.Button:
        button = Gtk.Button(icon_name=icon)
        button.add_css_class('flat')
        button.add_css_class('menu-utility-action')
        button.set_tooltip_text(name)
        set_accessible_label(button, name)
        button.connect('clicked', lambda _b: self._turn_month(step))
        return button

    def _build_options(self) -> Gtk.MenuButton:
        button = Gtk.MenuButton(icon_name='scriptura-view-more-symbolic')
        button.add_css_class('flat')
        button.add_css_class('menu-utility-action')
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(_('Reading plan options'))
        set_accessible_label(button, _('Reading plan options'))
        pop = menu_popover()
        box = menu_page()

        def row(text: str, act: Callable[[], object]) -> Gtk.Button:
            made = menu_row(None, text)
            made.connect('clicked', lambda _b: (pop.popdown(), act()))
            box.append(made)
            return made

        row(_('Other plans'), lambda: self.show_plans('plan'))
        box.append(menu_separator())
        self._missed_row = row(_('Mark missed days as read'),
                               self._on_mark_missed)
        row(_('Put this plan away'), self._on_put_away)
        row(_('Reset progress'), self._on_reset)
        self._delete_row = row(_('Delete this plan'),
                               lambda: self._delete(self.plan_id))
        pop.set_child(box)
        button.set_popover(pop)
        return button

    def _fill_plan(self) -> None:
        pid = self.plan_id
        assert pid is not None
        days = reading_plans.get_plan_days(pid)
        now = reading_plans.standing(pid)
        done = reading_plans.get_completed(pid) & set(range(len(days)))
        self._days, self._now, self._done = days, now, done
        finished = now.state == 'finished'

        self._name.set_text(reading_plans.plan_name(pid))
        self._passage.set_text(
            _('Plan complete') if finished else _held(
                reading_plans.format_passages(days[now.day])))
        self._facts.set_text(
            self._ran(pid) if finished else ' · '.join((
                _('Day {n}').format(n=now.day + 1),
                about_minutes(days[now.day]))))
        self._facts.set_visible(bool(self._facts.get_text()))

        # What Begin opens: the day, or once it is read, the one after.
        self._target = (now.ahead if now.state == 'read' else now.day)
        self._begin_btn.set_visible(not finished and self._target is not None)
        if self._target is not None:
            self._begin_btn.set_label(
                _('Go on to day {n}').format(n=self._target + 1)
                if now.state == 'read' else
                _('Continue') if self._part_read(pid, self._target)
                else _('Begin'))
        (self._begin_btn.remove_css_class if now.state == 'read'
         else self._begin_btn.add_css_class)('suggested-action')
        self._again_btn.set_visible(finished)
        self._other_btn.set_visible(finished)
        self._check.set_visible(not finished)
        self._setting = True
        self._check.set_active(now.day in done)
        self._setting = False

        note = self._note_text(now, pid)
        self._note.set_text(note)
        self._note.set_visible(bool(note))
        self._carry_btn.set_visible(reading_plans.can_carry_on(pid))
        self._carry_btn.set_label(
            _('Carry on from day {n}').format(n=now.carry + 1))
        self._missed_row.set_visible(now.missed > 0)
        self._delete_row.set_visible(reading_plans.is_own(pid))

        self._bar.set_fraction(len(done) / len(days))
        self._count.set_text(ngettext(
            '{done} of {total} day read', '{done} of {total} days read',
            len(days)).format(done=len(done), total=len(days)))
        self._fill_month()

    @staticmethod
    def _part_read(plan_id: str, day: int) -> bool:
        index, chapter, read = reading_plans.day_place(plan_id, day)
        return bool(index or chapter or read)

    @staticmethod
    def _ran(plan_id: str) -> str:
        began, ended = reading_plans.ran(plan_id)
        if ended is None:
            return ''
        return (_('Begun {first}, finished {last}').format(
            first=format_date(began), last=format_date(ended)) if began
            else _('Finished {last}').format(last=format_date(ended)))

    def _note_text(self, now: reading_plans.Standing, plan_id: str) -> str:
        missed = ngettext('{n} day was missed.', '{n} days were missed.',
                          now.missed).format(n=now.missed)
        if now.state == 'lapsed':
            return ngettext(
                'The plan’s dates have passed, with {n} day unread.',
                'The plan’s dates have passed, with {n} days unread.',
                now.missed).format(n=now.missed)
        if now.state == 'waiting':
            return _('Begins {date}.').format(date=format_date(
                reading_plans.day_dates(plan_id)[0]))
        if now.state == 'rest':
            rest = _('No reading today. This one is next.')
            return f'{rest} {missed}' if now.missed else rest
        return missed if now.missed else ''

    def _on_begin(self, _btn: Gtk.Button) -> None:
        self._win._menu_split.set_show_sidebar(False)
        self._win._start_plan_session(self.plan_id, self._target)

    def _on_check(self, btn: Gtk.CheckButton) -> None:
        if self._setting:
            return
        self._set_done(self._now.day, btn.get_active())
        if not btn.get_visible():       # that was the last day
            self._other_btn.grab_focus()

    def _set_done(self, day: int, done: bool) -> None:
        reading_plans.set_day_done(self.plan_id or '', day, done)
        self.refresh()

    def _undoable(self, message: str, plan_id: str,
                  act: Callable[[], object]) -> None:
        """Do what one click does to a plan, and offer the way back."""
        saved = reading_plans.progress(plan_id)

        def undo(_t: Adw.Toast) -> None:
            reading_plans.restore_progress(plan_id, saved)
            self.refresh()
        act()
        self.refresh()
        t = Adw.Toast.new(message)
        t.set_button_label(_('Undo'))
        t.connect('button-clicked', undo)
        self._win._menu_toasts.add_toast(t)

    def _on_carry(self) -> None:
        pid = self.plan_id or ''
        self._undoable(carry_message(pid), pid,
                       lambda: reading_plans.carry_on(pid))
        self._begin_btn.grab_focus()    # the button pressed is gone

    def _on_mark_missed(self) -> None:
        pid = self.plan_id or ''
        unread = sorted(set(range(len(self._days))) - self._done)
        last = unread[self._now.missed - 1]
        self._undoable(_('Days marked read'), pid,
                       lambda: reading_plans.mark_done_through(pid, last))

    def _on_put_away(self) -> None:
        pid = self.plan_id or ''
        self._undoable(_('Put away. The days you read are kept'), pid,
                       lambda: reading_plans.put_away(pid))

    def _on_reset(self) -> None:
        pid = self.plan_id or ''
        self._undoable(_('Progress reset'), pid,
                       lambda: reading_plans.reset_progress(pid))

    def _delete(self, plan_id: str | None) -> None:
        self._undoable(_('Plan deleted'), plan_id or '',
                       lambda: reading_plans.delete_own(plan_id or ''))
        if self._win._menu_stack.get_visible_child_name() == 'plan-about':
            self._fill_plans()
            self._open('plans')

    # ── The month ────────────────────────────────────────────────────────

    def _fill_month(self) -> None:
        dates = reading_plans.day_dates(self.plan_id or '')
        self._by_date = {date: i for i, date in enumerate(dates)}
        self._dates = dates
        shown = dates[self._now.day]
        if self._cursor not in self._by_date:
            self._cursor = shown
        key = (self.plan_id, dates[0], len(dates))
        if self._month is None or self._grid_key is None \
                or self._grid_key[:3] != key:
            self._month = shown.replace(day=1)
            self._cursor = shown
        self._written = {e['date'] for e in journal.all_entries()
                         if e['date']}
        if self._grid_key != (*key, self._month):
            self._grid_key = (*key, self._month)
            self._lay_month()
        for date, cell in self._cells.items():
            self._style(cell, date)

    def _lay_month(self) -> None:
        month = self._month
        assert month is not None
        clear_children(self._grid)
        self._cells = {}
        self._month_lbl.set_text(month_heading(month))
        self._prev.set_sensitive(self._dates[0] < month)
        self._next.set_sensitive(self._dates[-1] >= self._later(month, 1))
        first = first_weekday()
        for col in range(7):
            head = Gtk.Label(label=weekday_letters((first + col) % 7))
            head.add_css_class('plan-weekday')
            set_accessible_label(head, weekday_name((first + col) % 7))
            self._grid.attach(head, col, 0, 1, 1)
        day = month
        while day.month == month.month:
            place = (day - month).days + (month.weekday() - first) % 7
            tile: Gtk.Widget
            if day in self._by_date:
                tile = Gtk.Button(label=str(day.day), hexpand=True)
                tile.add_css_class('plan-tile')
                tile.set_valign(Gtk.Align.CENTER)
                tile.connect('clicked', self._on_tile, day)
                self._cells[day] = tile
            else:
                tile = Gtk.Label(label=str(day.day))
                tile.add_css_class('plan-no-day')
            self._grid.attach(tile, place % 7, 1 + place // 7, 1, 1)
            day += datetime.timedelta(days=1)
        self._rove()

    @staticmethod
    def _later(month: datetime.date, step: int) -> datetime.date:
        n = month.year * 12 + month.month - 1 + step
        return datetime.date(n // 12, n % 12 + 1, 1)

    def _rove(self) -> None:
        """One tile takes Tab; the arrow keys go from day to day."""
        if self._cursor not in self._cells and self._cells:
            self._cursor = min(self._cells)
        for date, cell in self._cells.items():
            cell.set_focusable(date == self._cursor)

    def _turn_month(self, step: int) -> None:
        assert self._month is not None
        self._month = self._later(self._month, step)
        self._fill_month()
        announce(self._win, self._month_lbl.get_text())
        # The arrow just pressed may have come to its end.
        for button, other in ((self._prev, self._next),
                              (self._next, self._prev)):
            if not button.get_sensitive() and other.get_sensitive() \
                    and self._win.get_focus() in (None, button):
                other.grab_focus()

    def _on_grid_key(self, _c, keyval: int, _code, state) -> bool:
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        here = next((d for d, cell in self._cells.items()
                     if cell.has_focus()), None)
        if here is None:
            return False
        at = self._by_date[here]
        week = datetime.timedelta(days=7)
        month = here.replace(day=1)
        to = {
            Gdk.KEY_Left: lambda: self._dates[max(at - 1, 0)],
            Gdk.KEY_Right: lambda: self._dates[
                min(at + 1, len(self._dates) - 1)],
            Gdk.KEY_Up: lambda: here - week,
            Gdk.KEY_Down: lambda: here + week,
            Gdk.KEY_Page_Up: lambda: self._in_month(month, -1, here.day),
            Gdk.KEY_Page_Down: lambda: self._in_month(month, 1, here.day),
        }.get(keyval)
        if to is None:
            return False
        day = to()
        if day in self._by_date:
            self._cursor = day
            self._month = day.replace(day=1)
            self._fill_month()
            self._rove()
            self._cells[day].grab_focus()
        return True

    def _in_month(self, month: datetime.date, step: int,
                  day: int) -> datetime.date:
        """The plan day nearest the same date a month on or back."""
        start = self._later(month, step)
        end = self._later(start, 1) - datetime.timedelta(days=1)
        want = start.replace(day=min(day, end.day))
        return min(self._dates, key=lambda d: abs((d - want).days))

    def _style(self, cell: Gtk.Button, date: datetime.date) -> None:
        idx = self._by_date[date]
        for name in ('plan-tile-done', 'plan-tile-today', 'plan-tile-overdue',
                     'plan-tile-ahead', 'plan-tile-written'):
            cell.remove_css_class(name)
        says = [f'{weekday_name(date.weekday())}, {format_date(date)}',
                _('Day {n}').format(n=idx + 1),
                reading_plans.format_passages(self._days[idx])]
        # A dot on a day that was written about: it records that something
        # happened, not how well. No count, no chain, no streak.
        if idx in self._done:
            cell.add_css_class('plan-tile-done')
            says.append(C_('a day of a plan', 'Read'))
        elif date < datetime.date.today():
            cell.add_css_class('plan-tile-overdue')
            says.append(_('Not read'))
        else:
            cell.add_css_class('plan-tile-ahead')
        if idx == self._now.day and self._now.state != 'finished':
            # The ring follows the day the page is OFFERING: the date's own
            # while the schedule holds, the earliest unread once it lapses.
            cell.add_css_class('plan-tile-today')
        if date.isoformat() in self._written:
            cell.add_css_class('plan-tile-written')
            says.append(_('Written about'))
        text = ' · '.join(says)
        cell.set_tooltip_text(text)
        set_accessible_label(cell, text)

    def _on_tile(self, cell: Gtk.Button, date: datetime.date) -> None:
        self._cursor = date
        self._rove()
        idx = self._by_date[date]
        pid = self.plan_id or ''
        pop = menu_popover()
        pop.set_parent(cell)
        pop.set_has_arrow(True)
        free_when_closed(pop)
        box = menu_page()
        box.append(menu_title(_('Day {n}').format(n=idx + 1)))

        def leads(row: Gtk.Button, to: Callable[[], object]) -> None:
            def go(_b: Gtk.Button) -> None:
                pop.popdown()
                self._win._menu_split.set_show_sidebar(False)
                to()
            row.connect('clicked', go)
            box.append(row)

        spans = reading_plans.passages(self._days[idx])
        for i, p in enumerate(spans):
            text = reading_plans.passage_text(p, book_label(p[0]))
            portion = reading_plans.portion_name(pid, self._days[idx], i)
            row = menu_row(None, f'{portion} · {text}' if portion else text)
            leads(row, partial(self._win._start_plan_session, pid, idx, i))
        sections = reading_plans.day_sections(pid, idx)
        if sections:
            # Beside the reading, not over it: the passages stay in pane 1.
            span = (sections[0] if len(sections) == 1
                    else f'{sections[0]}–{sections[-1]}')
            row = menu_row(None, _('The Harmony, § {n}').format(n=span))
            leads(row, partial(self._win._on_open_harmony, self._win.pane1,
                               sections[0]))
        box.append(menu_separator())
        read = menu_row(None, C_('a day of a plan', 'Read'),
                        checked=idx in self._done)

        def toggle(_b: Gtk.Button) -> None:
            done = idx not in self._done
            self._set_done(idx, done)
            set_checked(read, done)
        read.connect('clicked', toggle)
        box.append(read)
        pop.set_child(box)
        pop.popup()

    # ── The plans ────────────────────────────────────────────────────────

    def show_plans(self, opened_from: str) -> None:
        self._plans_from = opened_from
        self._box('plans')
        self._fill_plans()
        self._open('plans')

    def _fill_plans(self) -> None:
        box = self._box('plans')
        clear_children(box)
        running = reading_plans.running()
        group = Adw.PreferencesGroup()
        for plan in reading_plans.get_plans():
            pid = plan['id']
            line = pace(reading_plans.get_plan_days(pid))
            if pid in running:
                now = reading_plans.standing(pid)
                line += ' · ' + (_('Plan complete')
                                 if now.state == 'finished' else
                                 _('Day {n}').format(n=now.day + 1))
            elif reading_plans.get_completed(pid):
                line += ' · ' + _('put away')
            row = Adw.ActionRow(title=GLib.markup_escape_text(plan['name']),
                                subtitle=GLib.markup_escape_text(line))
            row.add_suffix(self._chevron())
            row.set_activatable(True)
            row.connect('activated', lambda _r, pid=pid: (
                self.show_plan if pid in running else self.show_about)(pid))
            group.add(row)
        box.append(group)
        own = _wide_button(_('Make your own plan…'), self.show_own)
        own.set_margin_top(14)
        box.append(own)

    def show_about(self, plan_id: str | None) -> None:
        """A plan not being read: what it is, and the ways to start it."""
        pid = plan_id or ''
        self._about = pid
        box = self._box('plan-about')
        clear_children(box)
        self._first = datetime.date.today()
        days = reading_plans.get_plan_days(pid)
        about = next((p['description'] for p in reading_plans.get_plans()
                      if p['id'] == pid), '')
        box.append(_label(reading_plans.plan_name(pid), 'plan-today-passage'))
        if about:
            box.append(_label(about, top=6))
        box.append(_label(pace(days), 'caption', 'dim-label', top=6))
        read = reading_plans.get_completed(pid)
        running = pid in reading_plans.running()

        group = Adw.PreferencesGroup()
        group.set_margin_top(14)
        self._afresh = None
        if read and not running:
            self._afresh = Adw.SwitchRow(
                title=_('Begin again from day 1'),
                subtitle=ngettext('Forgets the {n} day read',
                                  'Forgets the {n} days read',
                                  len(read)).format(n=len(read)))
            group.add(self._afresh)
        first = self._date_row(_('First day'), self._first,
                               lambda day: setattr(self, '_first', day))
        group.add(first)
        box.append(group)
        if self._afresh is not None:
            self._afresh.bind_property('active', first, 'visible',
                                       GObject.BindingFlags.SYNC_CREATE)

        def start(instead_of: str | None) -> None:
            if self._afresh is not None and not self._afresh.get_active():
                reading_plans.take_up(pid, instead_of)
            elif read:
                self._undoable(
                    _('Begun again'), pid,
                    lambda: reading_plans.begin(pid, self._first, instead_of))
            else:
                reading_plans.begin(pid, self._first, instead_of)
            self.refresh()
            self.show_plan(pid)
        box.append(self._start_doors(pid, start))
        if reading_plans.is_own(pid):
            delete = Gtk.Button(label=_('Delete this plan'))
            delete.add_css_class('flat')
            delete.set_halign(Gtk.Align.CENTER)
            delete.set_margin_top(10)
            delete.connect('clicked', lambda _b: self._delete(pid))
            box.append(delete)
        self._open('plan-about')

    @staticmethod
    def _start_doors(plan_id: str,
                     start: Callable[[str | None], object]) -> Gtk.Box:
        """One button to start, or when a plan is being read, one to start
        beside it and one in its place. Two run at most, and a plan that is
        finished gives its place up."""
        running = [p for p in reading_plans.running() if p != plan_id]
        over = [p for p in running
                if reading_plans.standing(p).state == 'finished']
        doors: list[tuple[str, str | None]]
        if over or not running or plan_id in reading_plans.running():
            doors = [(_('Start'), over[0] if over else None)]
        else:
            doors = [(_('Start in place of {plan}').format(
                plan=reading_plans.plan_name(p)), p) for p in running]
            if len(running) == 1:
                doors.insert(0, (_('Start beside {plan}').format(
                    plan=reading_plans.plan_name(running[0])), None))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(14)
        for i, (text, instead_of) in enumerate(doors):
            box.append(_wide_button(
                text, partial(start, instead_of), suggested=i == 0))
        return box

    def _date_row(self, title: str, day: datetime.date,
                  picked: Callable[[datetime.date], object]) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title)
        button = Gtk.MenuButton(label=format_date(day))
        button.add_css_class('flat')
        button.set_valign(Gtk.Align.CENTER)
        set_accessible_label(button, f'{title}: {format_date(day)}')
        calendar = Gtk.Calendar()
        # The 1st to begin with: a month without a 31st is refused on one.
        for part, value in (('day', 1), ('year', day.year),
                            ('month', day.month - 1), ('day', day.day)):
            calendar.set_property(part, value)
        pop = Gtk.Popover(child=calendar)

        def chosen(_c: Gtk.Calendar) -> None:
            got = calendar.get_date()
            new = datetime.date(got.get_year(), got.get_month(),
                                got.get_day_of_month())
            button.set_label(format_date(new))
            set_accessible_label(button, f'{title}: {format_date(new)}')
            picked(new)
        calendar.connect('day-selected', chosen)
        button.set_popover(pop)
        row.add_suffix(button)
        row.set_activatable_widget(button)
        return row

    # ── A plan of the reader's own ───────────────────────────────────────

    def show_own(self) -> None:
        today = datetime.date.today()
        self._own = {'books': [], 'first': today, 'off': set(),
                     'last': today + datetime.timedelta(days=29)}
        box = self._box('plan-own')
        clear_children(box)
        group = Adw.PreferencesGroup()
        self._own_name = Adw.EntryRow(title=_('Name'))
        self._own_name.set_max_length(60)
        group.add(self._own_name)
        self._own_books = Adw.ActionRow(title=_('Books'))
        self._own_books.set_subtitle_lines(2)
        self._own_books.add_suffix(self._chevron())
        self._own_books.set_activatable(True)
        self._own_books.connect('activated', lambda _r: self._show_books())
        group.add(self._own_books)

        def put(key: str) -> Callable[[datetime.date], None]:
            def picked(day: datetime.date) -> None:
                self._own[key] = day
                self._own_changed()
            return picked
        group.add(self._date_row(_('First day'), self._own['first'],
                                 put('first')))
        group.add(self._date_row(_('Last day'), self._own['last'],
                                 put('last')))
        box.append(group)

        box.append(_label(_('Days off'), 'heading', top=14))
        row = Gtk.Box(spacing=4, homogeneous=True)
        row.set_margin_top(6)
        for n in range(7):
            weekday = (first_weekday() + n) % 7
            toggle = Gtk.ToggleButton(label=weekday_letters(weekday))
            toggle.add_css_class('plan-off')
            toggle.set_tooltip_text(weekday_name(weekday))
            set_accessible_label(toggle, weekday_name(weekday))
            toggle.connect('toggled', self._on_off, weekday)
            row.append(toggle)
        box.append(row)
        self._own_says = _label('', 'caption', 'dim-label', top=14)
        box.append(self._own_says)
        self._own_doors = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._own_doors.append(self._start_doors('', self._start_own))
        box.append(self._own_doors)
        self._own_changed()
        self._open('plan-own')

    def _on_off(self, toggle: Gtk.ToggleButton, weekday: int) -> None:
        (self._own['off'].add if toggle.get_active()
         else self._own['off'].discard)(weekday)
        self._own_changed()

    def _own_changed(self) -> None:
        own = self._own
        self._own_books.set_subtitle(GLib.markup_escape_text(
            books_label(own['books']) or _('None chosen')))
        days: list[list[reading_plans.Reading]] = []
        if not own['books']:
            says = _('Choose the books to read.')
        elif own['last'] < own['first']:
            says = _('The last day comes before the first.')
        else:
            days = reading_plans.outline(own['books'], own['first'],
                                         own['last'], own['off'])
            most = max(map(reading_plans.minutes, days), default=0)
            says = pace(days) + '. ' + ngettext(
                'The longest takes about {n} minute.',
                'The longest takes about {n} minutes.', most).format(
                    n=most) if days else _('Every day is a day off.')
        own['days'] = days
        self._own_says.set_text(says)
        self._own_doors.set_sensitive(bool(days))

    def _start_own(self, instead_of: str | None) -> None:
        own = self._own
        name = self._own_name.get_text().strip() or books_label(own['books'])
        pid = reading_plans.add_own(name, own['books'], own['days'],
                                    own['off'])
        reading_plans.begin(pid, own['first'], instead_of)
        self.refresh()
        self.show_plan(pid)

    def _show_books(self) -> None:
        box = self._box('plan-books')
        clear_children(box)
        order = reading_plans.books()
        nt = order.index('Matthew')
        for title, names in ((_('Old Testament'), order[:nt]),
                             (_('New Testament'), order[nt:])):
            group = Adw.PreferencesGroup(title=title)
            group.set_margin_bottom(18)
            checks: dict[str, Gtk.CheckButton] = {}
            whole = Gtk.Button()
            whole.add_css_class('flat')

            def said(checks=checks, whole=whole) -> None:
                whole.set_label(C_('books', 'None') if all(
                    c.get_active() for c in checks.values()) else _('All'))

            def toggled(check, book, said=said) -> None:
                chosen = set(self._own['books'])
                (chosen.add if check.get_active() else chosen.discard)(book)
                self._own['books'] = [b for b in order if b in chosen]
                said()

            def flip(_b, checks=checks) -> None:
                on = not all(c.get_active() for c in checks.values())
                for check in checks.values():
                    check.set_active(on)
            whole.connect('clicked', flip)
            group.set_header_suffix(whole)
            for book in names:
                check = Gtk.CheckButton(active=book in self._own['books'])
                check.set_valign(Gtk.Align.CENTER)
                checks[book] = check
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(book_label(book)))
                row.add_prefix(check)
                row.set_activatable_widget(check)
                group.add(row)
                check.connect('toggled', toggled, book)
            said()
            box.append(group)
        self._open('plan-books')
