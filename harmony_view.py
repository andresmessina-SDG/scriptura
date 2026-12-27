"""harmony_view.py — The Harmony of the Gospels, the pane page.

Robertson's 185 sections down the left, in his 14 parts; each row ends in its
fourfold sign, four dots in canonical order, filled where the section is told.
Pick one (or walk them with Up and Down) and the page shows it: Robertson's
heading and setting, then the accounts side by side in the Bible beside the
page, Matthew, Mark, Luke, John, never reordered. A word whose Greek another
account here also uses is underlined, from the Bible's Strong's numbers.

Two lenses, one switch. Robertson's sets the accounts of one event beside
each other. Eusebius's sets out the rows of his canon tables that touch the
section: each passage beside the ones he paired it with, whether or not they
tell the same event (the Lord's Prayer in Matthew 6 beside Luke 11).

Above the accounts, the four pillars: each Gospel from first verse to last,
the section lit where it falls in each. Below them, the links to other
sections, drawn as The Creeds draws its threads: solid the same event, fine
said elsewhere, dashed a similar event, a hollow dot only here. Each names its
witness; a measured one has a dashed pill.

No commentary: the words are Robertson's headings and the Gospels'. Colour
follows the two-accent law: references are accent (they go to the Bible).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import harmony
import settings
import module_labels
import tasks
from a11y import set_accessible_label
import motion
from creeds_view import (THREAD_MS, _MARK, _THREAD, _bezier_length, _label,
                         _quotation, _swatch, _vbox)
from family_card import high_contrast, lift
from gtk_utils import clear_children
from i18n import _, book_label, ngettext, N_
from page_markup import curl_quotes
from pane_content import reading_module

#: Below this width the outline moves into a popover; below the second the
#: page is a phone's.
WIDE_SP = 880
NARROW_SP = 420
#: The least width a Gospel column reads at; fewer fit, they wrap.
COL_MIN = 220
#: A pillar's height, and the room between two.
STRIP_H = 7
STRIP_GAP = 11   # room for the threads between strips (his call: 30% taller)

#: The links' strokes, The Creeds' grammar: solid is "this is that", fine
#: "this echoes that", dashed "this resembles that".
_STROKE = {'same_event': _THREAD['w'], 'same_words': _THREAD['t'],
           'look_alike': _THREAD['f']}

_WITNESS = {
    'robertson': (N_('Robertson'), 'A. T. Robertson, A Harmony of the Gospels '
                  '(1922), after John A. Broadus'),
    'eusebius': (N_('Eusebius'), 'Eusebius of Caesarea, the canon tables '
                 '(4th century), in the INTF edition'),
}
#: Oldest first.
_WITNESS_ORDER = ('eusebius', 'robertson')

#: The section the opening offers to try: the one miracle in all four.
EXAMPLE = '72'


def _hollow(cr, ink):
    cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.8)
    cr.set_line_width(1.2)
    cr.arc(13, 5, 3.2, 0, 6.2832)
    cr.stroke()


#: A thread's width before its witnesses add to it, and its strength:
#: The Creeds' own, same event as its "same words", a similar event as its
#: "foretold". `other` joins a similar event's own accounts, quieter, so the
#: section's thread stays the one the eye follows.
_THREAD_LINE = {'section': (1.4, 0.95), 'look_alike': (1.1, 0.85),
                'other': (1.0, 0.4)}


def _mark_x(place: tuple[float, float], kind: str, w: float) -> float:
    """Where a mark sits across its strip, so a thread lands on it: the
    middle of a section's block, or the tick at a passage's middle."""
    a, z = place
    if kind == 'section':
        return a * w + max(2.5, (z - a) * w) / 2
    return round((a + z) / 2 * w) + 0.5      # a 1px tick, on the pixel


def _threads(rows: list[list]) -> list[tuple]:
    """The band's threads. The section's accounts are joined Gospel to Gospel
    in canonical order. A similar event's own accounts are joined the same
    way, quieter, and one dashed thread runs to it from the section, between
    the closest pair of marks on different strips: §39's second rejection,
    told in Matthew and Mark, takes one dashed thread from Luke, not two run
    side by side through Mark's strip.

    Said elsewhere stays a tick on its strip (his call, 2026-10-23): the
    Sermon on the Mount has two dozen such links, and their threads drawn
    knotted the band. The rows below the accounts list them all.

    `rows` holds (place, kind, witnesses, event) per Gospel, `event` naming
    the section a similar event is. Returns ((row, place, kind), (row, place,
    kind), thread kind, witness count), the upper end first.
    """
    def chain(firsts: dict[int, tuple], kind: str, n: int) -> list[tuple]:
        told = sorted(firsts)
        return [((a, *firsts[a]), (b, *firsts[b]), kind, n)
                for a, b in zip(told, told[1:])]

    own: dict[int, tuple] = {}
    events: dict[str, dict[int, tuple]] = {}
    wit: dict[str, int] = {}
    n_own = 0
    for r, row in enumerate(rows):
        for place, kind, w, event in row:
            if kind == 'section':
                own.setdefault(r, (place, kind))
                n_own = len(w)
            elif kind == 'look_alike':
                events.setdefault(event, {}).setdefault(r, (place, kind))
                wit[event] = max(wit.get(event, 0), len(w))
    out = chain(own, 'section', n_own)
    for event, marks in events.items():
        out += chain(marks, 'other', 0)
        pairs = [((abs(a - b), abs(sum(own[a][0]) - sum(marks[b][0]))), a, b)
                 for a in own for b in marks if a != b]
        if not pairs:
            continue
        _d, a, b = min(pairs)
        ends = sorted(((a, *own[a]), (b, *marks[b])))
        out.append((ends[0], ends[1], 'look_alike', wit[event]))
    return out


def gospel_name(code: str) -> str:
    return book_label(harmony.BOOK[code])


class HarmonyPage:
    """The pane subsystem: the outline, the lens, the section."""

    def __init__(self, pane=None):
        self._pane = pane
        sel = settings.get('harmony_section') or None
        self._sel: str | None = sel if sel and harmony.section(sel) else None
        self._lens = ('eusebius' if settings.get('harmony_lens') == 'eusebius'
                      else 'robertson')
        self._wide = True
        self._narrow = False
        self._built = False
        self._width = 0
        self._module: str | None = None
        self._rows: dict[str, Gtk.Button] = {}
        self._sign_areas: list[Gtk.DrawingArea] = []
        self._cells: list[dict] = []
        self._account_rows: list[dict] | None = None
        self._grid: Gtk.Grid | None = None
        self._band_area: Gtk.DrawingArea | None = None
        # A similar event set beside the accounts (sketch E): its section.
        self._beside: str | None = None
        self._beside_cell: Gtk.Widget | None = None
        self._away_btn: Gtk.Button | None = None
        # Sections left by a link, with how far down each was: the way back.
        self._trail: list[tuple[str, float]] = []
        self._back_btn: Gtk.Button | None = None
        self._go_btns: dict[str, Gtk.Button] = {}
        # Where the page is to stand once a change to it is laid out.
        self._aim: Callable[[], float | None] | None = None
        self._aim_timer = 0
        self._settle_clock: Gdk.FrameClock | None = None
        self._settle_handler = 0
        self._fit_idle = 0
        self._verse_spots: list[tuple[Gtk.Label, list]] = []
        self._reading: list[dict] | None = None
        self._accounts_box: Gtk.Widget | None = None
        self._links_box: Gtk.Widget | None = None
        self._beside_btns: dict[str, Gtk.ToggleButton] = {}
        self._band_anim: Adw.TimedAnimation | None = None
        self._band_progress = 1.0
        self._whole_left = 0
        self._whole_clock: Gdk.FrameClock | None = None
        self._whole_handler = 0
        self._keep_idle = 0
        self._reveal_idle = 0
        self._read_idle = 0
        self._contrast_handler = 0
        self._texts: dict[tuple, list] = {}
        self.widget = Adw.BreakpointBin()
        self.widget.set_size_request(300, 200)
        # One breakpoint is in force at a time, the last added that matches.
        self._bp_medium = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {WIDE_SP}sp'))
        self._bp_narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {NARROW_SP}sp'))
        self.widget.add_breakpoint(self._bp_medium)
        self.widget.add_breakpoint(self._bp_narrow)
        self.widget.connect('notify::current-breakpoint', self._on_breakpoint)
        self.widget.connect('realize', self._on_realize)
        self.widget.connect('unmap', self._on_unmap)
        self.widget.connect('unrealize', self._on_unrealize)

    # ── building ─────────────────────────────────────────────────────────

    def _build(self):
        self._built = True
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # The lens in the app's page switcher; the outline's door and the
        # steps beside it when the outline is not on screen.
        self._lenses = Adw.ToggleGroup()
        self._lenses.add_css_class('round')
        self._lenses.add_css_class('page-switcher')
        self._lenses.add(Adw.Toggle(name='robertson', label=_('Robertson')))
        self._lenses.add(Adw.Toggle(name='eusebius', label=_('Eusebius')))
        self._lenses.set_active_name(self._lens)
        self._lenses.connect('notify::active-name', self._on_lens)
        self._outline_btn = Gtk.MenuButton(label=_('Sections'))
        self._outline_btn.add_css_class('flat')
        self._outline_pop = Gtk.Popover()
        self._outline_btn.set_popover(self._outline_pop)
        self._outline_pop.connect('show', self._on_outline_open)
        steps = Gtk.Box(spacing=2)
        self._prev = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._next = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        for b, label, d in ((self._prev, _('Previous section'), -1),
                            (self._next, _('Next section'), 1)):
            b.add_css_class('flat')
            b.set_tooltip_text(label)
            b.connect('clicked', lambda _b, d=d: self._step(d))
            steps.append(b)
        self._steps = steps
        bar = Gtk.CenterBox()
        bar.add_css_class('page-head')
        self._head = bar
        bar.set_start_widget(self._outline_btn)
        bar.set_center_widget(self._lenses)
        bar.set_end_widget(steps)
        root.append(bar)
        # The lens's own row, where the bar would cut its names short.
        self._lens_row = Gtk.Box(halign=Gtk.Align.CENTER)
        self._lens_row.add_css_class('page-head')
        self._lens_row.set_visible(False)
        root.append(self._lens_row)

        self._body = Gtk.Box()
        self._body.set_vexpand(True)
        root.append(self._body)

        self._outline = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._outline.add_css_class('harmony-outline')
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self._outline.add_controller(keys)
        self._outline_scroll = Gtk.ScrolledWindow()
        self._outline_scroll.set_policy(Gtk.PolicyType.NEVER,
                                        Gtk.PolicyType.AUTOMATIC)
        self._outline_scroll.set_child(self._outline)
        self._outline_scroll.add_css_class('harmony-outline-scroll')
        # Set, so the titles' expand cannot widen the outline past its width.
        self._outline_scroll.set_hexpand(False)
        self._fill_outline()

        self._page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._page.set_margin_start(20)
        self._page.set_margin_end(20)
        self._page.set_margin_top(12)
        self._page.set_margin_bottom(40)
        # Measures the page's width, for how many columns fit on a line.
        self._probe = Gtk.DrawingArea(hexpand=True, content_height=1)
        self._probe.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self._probe.connect('resize', self._on_width)
        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._page.append(self._probe)
        self._page.append(self._content)
        clamp = Adw.Clamp(maximum_size=1100, tightening_threshold=900)
        clamp.set_child(self._page)
        self._sheet = clamp
        self._main = Gtk.ScrolledWindow()
        self._main.set_hexpand(True)
        self._main.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._main.set_child(clamp)
        self._main.get_vadjustment().connect('changed', self._on_page_height)
        self._body.append(self._main)

        esc = Gtk.EventControllerKey()
        esc.connect('key-pressed', self._on_escape)
        root.add_controller(esc)
        self.widget.set_child(root)
        self._connect_contrast()
        self._apply_width()
        self._show()

    def _connect_contrast(self):
        if not self._contrast_handler:
            self._contrast_handler = Adw.StyleManager.get_default().connect(
                'notify::high-contrast', self._on_contrast)

    def _on_contrast(self, *_a):
        for area in self._sign_areas:
            area.queue_draw()
        if self._band_area is not None:
            self._band_area.queue_draw()
        if self._cells and self._account_rows is not None:
            self._fill(self._account_rows, self._module or 'KJV')

    def _on_realize(self, *_a):
        self._connect_contrast()

    def _on_unmap(self, *_a):
        self._stop_repaint_whole()
        self._stop_aiming()
        if self._band_anim is not None:
            self._band_anim.skip()
            self._band_anim = None
        for attr in ('_keep_idle', '_reveal_idle', '_read_idle', '_fit_idle'):
            sid = getattr(self, attr)
            if sid:
                GLib.source_remove(sid)
                setattr(self, attr, 0)
        tasks.cancel(f'harmony:{id(self)}')

    def _on_unrealize(self, *_a):
        self._on_unmap()
        if self._contrast_handler:
            Adw.StyleManager.get_default().disconnect(self._contrast_handler)
            self._contrast_handler = 0

    def _fill_outline(self):
        for part in harmony.data().get('parts', []):
            head = _label(f"{part['n']}  {part['heading']}", 'harmony-part')
            self._outline.append(head)
            group = None
            for sid in part['sections']:
                s = harmony.section(sid) or {}
                if harmony.group_of(sid) != group:
                    group = harmony.group_of(sid)
                    if group is not None:
                        self._outline.append(_label(
                            harmony.data()['groups'][group]['heading'],
                            'harmony-group'))
                num = Gtk.Label(label=sid, xalign=0, yalign=0)
                num.add_css_class('harmony-num')
                num.set_size_request(30, -1)
                sign = _sign(s.get('gospels', []))
                self._sign_areas.append(sign)
                sign.set_valign(Gtk.Align.START)
                sign.set_margin_top(6)
                title = Gtk.Label(label=curl_quotes(s.get('heading', '')),
                                  xalign=0, wrap=True)
                title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                title.set_max_width_chars(34)
                # A floor for its least width, so GTK measures it at twelve
                # letters a line, not one: the outline's 185 titles took
                # 0.3 s of the page's first frame (measured). The title
                # fills its row either way.
                title.set_width_chars(12)
                title.set_hexpand(True)
                title.add_css_class('harmony-row-title')
                box = Gtk.Box(spacing=8)
                box.append(num)
                box.append(title)
                box.append(sign)
                btn = Gtk.Button(child=box)
                btn.add_css_class('flat')
                btn.add_css_class('harmony-row')
                set_accessible_label(btn, _('Section {n}, {gospels}: '
                                            '{title}').format(
                    n=sid, gospels=', '.join(gospel_name(g)
                                             for g in s.get('gospels', [])),
                    title=s.get('heading', '')))
                btn.connect('clicked', self._on_row, sid)
                self._outline.append(btn)
                self._rows[sid] = btn

    # ── choosing ─────────────────────────────────────────────────────────

    def render(self):
        """Show the page (called when a pane turns to the harmony)."""
        if not self._built:
            self._build()
        elif reading_module(self._pane, 'Matthew') != self._module:
            self._change()

    def invalidate_texts(self):
        """Drop cached Bible passages (called when modules are installed,
        updated or removed)."""
        self._texts.clear()
        self._module = None

    def select(self, sid: str | None):
        if sid is not None and harmony.section(sid) is None:
            return
        self._trail = []
        self._choose(sid)

    def _follow(self, sid: str):
        """Go where a link on the page leads, with a way back to here."""
        if self._sel is not None:
            self._trail.append((self._sel,
                                self._main.get_vadjustment().get_value()))
        self._choose(sid)
        if self._back_btn is not None:
            self._back_btn.grab_focus()
            self._stand(lambda: 0.0)

    def _go_back(self, *_a):
        """Back to the section the link was on, where the page stood then."""
        left = self._sel
        sid, top = self._trail.pop()
        self._choose(sid)
        btn = self._go_btns.get(left or '')
        if btn is not None:
            btn.grab_focus()
        self._stand(lambda: top)

    def _choose(self, sid: str | None):
        self._stop_aiming()
        self._sel = sid
        self._beside = None
        settings.put('harmony_section', sid or '')
        if self._pane is not None:
            self._pane._place_changed()
        self._show()
        self._main.get_vadjustment().set_value(0)
        btn = self._rows.get(sid or '')
        if btn is not None and self._wide:
            self._schedule_keep(btn)

    def _schedule_keep(self, btn):
        if self._keep_idle:
            GLib.source_remove(self._keep_idle)
        self._keep_idle = GLib.idle_add(self._keep_in_view, btn)

    def _on_row(self, _btn, sid: str):
        # Up and Down walk the rows with the popover open; a click closes it.
        if self._outline_pop.get_visible():
            self._outline_pop.popdown()
        self.select(sid)

    def _on_outline_open(self, _pop):
        btn = self._rows.get(self._sel or '')
        if btn is not None:
            btn.grab_focus()        # so Down goes on from here, not from 1
            self._schedule_keep(btn)

    def show_section(self, sid: str):
        """Open the page at a section (for a door from elsewhere)."""
        if not self._built:
            self._build()
        self.select(sid)
        btn = self._rows.get(sid)
        if btn is not None and self._wide:
            if self._reveal_idle:
                GLib.source_remove(self._reveal_idle)
            self._reveal_idle = GLib.idle_add(self._reveal, btn)

    def current_section(self) -> str | None:
        return self._sel

    def _keep_in_view(self, btn):
        """Scroll the outline so the chosen row shows, unless it already
        does; focus stays where it is."""
        self._keep_idle = 0
        if btn.get_root() is None:
            return GLib.SOURCE_REMOVE
        ok, b = btn.compute_bounds(self._outline)
        if ok:
            adj = self._outline_scroll.get_vadjustment()
            top, page = adj.get_value(), adj.get_page_size()
            if not top <= b.get_y() <= top + page - b.get_height():
                adj.set_value(min(max(0, b.get_y() - page / 3),
                                  adj.get_upper() - page))
        return GLib.SOURCE_REMOVE

    def _reveal(self, btn):
        self._reveal_idle = 0
        if btn.get_root() is not None:
            btn.grab_focus()
        return GLib.SOURCE_REMOVE

    def _step(self, d: int):
        ids = harmony.section_ids()
        i = ids.index(self._sel) + d if self._sel in ids else 0
        if 0 <= i < len(ids):
            self.select(ids[i])

    def _on_lens(self, group, _pspec):
        lens = group.get_active_name()
        if not lens or lens == self._lens:
            return
        self._lens = lens
        self._beside = None
        settings.put('harmony_lens', lens)
        self._change()

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval not in (Gdk.KEY_Up, Gdk.KEY_Down):
            return False
        root = self.widget.get_root()
        focus = root.get_focus() if root else None
        cur = self._sel
        for sid, btn in self._rows.items():
            if focus is not None and (focus is btn or focus.is_ancestor(btn)):
                cur = sid
                break
        ids = harmony.section_ids()
        if cur not in ids:
            return False
        i = ids.index(cur) + (1 if keyval == Gdk.KEY_Down else -1)
        if 0 <= i < len(ids):
            self.select(ids[i])
            self._rows[ids[i]].grab_focus()
        return True

    def _on_escape(self, _ctl, keyval, _code, _state):
        if keyval != Gdk.KEY_Escape or self._sel is None:
            return False
        sid = self._sel
        self.select(None)
        if sid in self._rows and self._wide:
            self._rows[sid].grab_focus()
        return True

    def _on_breakpoint(self, bin_, _pspec):
        bp = bin_.get_current_breakpoint()
        self._wide = bp is None
        self._narrow = bp is self._bp_narrow
        if self._built:
            self._apply_width()

    def _apply_width(self):
        """The outline beside the page when wide, in a popover when not."""
        if self._narrow:
            self._head.add_css_class('narrow')
        else:
            self._head.remove_css_class('narrow')
        parent = self._outline_scroll.get_parent()
        if self._wide and parent is not self._body:
            self._outline_pop.set_child(None)
            self._outline_scroll.set_size_request(320, -1)
            self._outline_scroll.set_propagate_natural_height(False)
            self._body.prepend(self._outline_scroll)
        elif (not self._wide
                and self._outline_pop.get_child() is not self._outline_scroll):
            if parent is not None:
                self._body.remove(self._outline_scroll)
            self._outline_scroll.set_size_request(340, 480)
            self._outline_pop.set_child(self._outline_scroll)
        self._outline_btn.set_visible(not self._wide)
        self._steps.set_visible(not self._wide)
        self._queue_fit()

    def _queue_fit(self):
        if not self._fit_idle:
            self._fit_idle = GLib.idle_add(self._fit_head)

    def _fit_head(self):
        """The lens on the bar, or under it where its names would be cut
        short: on a narrow page with large text they read “Robert…”."""
        self._fit_idle = 0
        need = sum(w.measure(Gtk.Orientation.HORIZONTAL, -1)[1] for w in
                   (self._outline_btn, self._lenses, self._steps)
                   if w.get_visible())
        under = 0 < self._head.get_width() < need + 16
        if under != self._lens_row.get_visible():
            if under:
                self._head.set_center_widget(None)
                self._lens_row.append(self._lenses)
            else:
                self._lens_row.remove(self._lenses)
                self._head.set_center_widget(self._lenses)
            self._lens_row.set_visible(under)
        return GLib.SOURCE_REMOVE

    def _on_width(self, _area, width, _height):
        self._queue_fit()
        if self._per_line(width) != self._per_line(self._width):
            self._width = width
            self._place_cells()
        self._width = width

    def _per_line(self, width: int) -> int:
        """How many columns go on a line at this width: as many as fit,
        evened out, so four that fit three to a line go two and two. With a
        similar event beside them they go in pairs."""
        n = len(self._slots()) or 1
        fit = max(1, min(n, width // COL_MIN))
        if self._beside and 1 < fit < n:
            return fit - fit % 2
        return -(-n // -(-n // fit))

    # ── the page ─────────────────────────────────────────────────────────

    def _show(self):
        for sid, btn in self._rows.items():
            on = sid == self._sel
            if on != btn.has_css_class('chosen'):
                (btn.add_css_class if on else btn.remove_css_class)('chosen')
                # PRESSED is a tristate: GTK reads it as an int, not a bool.
                btn.update_state([Gtk.AccessibleState.PRESSED], [int(on)])
        self._prev.set_sensitive(self._sel not in (None, harmony.section_ids()[0]))
        self._next.set_sensitive(self._sel != harmony.section_ids()[-1])
        clear_children(self._content)
        self._cells = []
        self._grid = None
        self._account_rows = self._reading = None
        self._back_btn = None
        self._go_btns = {}
        self._module = reading_module(self._pane, 'Matthew')
        if self._sel is None:
            self._content.append(self._opening())
            return
        self._repaint_whole()
        links = harmony.other_links(self._sel)
        if self._trail:
            self._content.append(self._back(self._trail[-1][0]))
        self._content.append(self._header(self._sel))
        self._content.append(self._band(self._sel, links))
        self._content.append(self._accounts(self._sel))
        canon_x = self._canon_x(self._sel)
        if canon_x is not None:
            self._content.append(canon_x)
        self._links_box = None
        if links:
            self._content.append(self._links(links))
        # Facts about the text come after it, not before (his call).
        for fact, verse in harmony.facts(self._sel):
            self._content.append(self._fact(fact, verse))

    def _change(self):
        """Show the section again in another lens or another Bible, with the
        verse being read kept where it stands. The words there stay up until
        the new ones are read, so the page never empties under the reader."""
        if self._sel is None:
            self._show()
            return
        self._module = reading_module(self._pane, 'Matthew')
        keep = self._place()

        def show():
            # Focus on a thing the change takes away goes to the next one, and
            # the page scrolls after it.
            root = self.widget.get_root()
            focus = root.get_focus() if root is not None else None
            if focus is not None and focus.is_ancestor(self._content):
                root.set_focus(None)
            self._show()
            if keep is not None:
                self._stand(keep)
        self._read(self._account_rows_for(self._sel), self._module, show)

    # ── the reader's place ───────────────────────────────────────────────

    def _top_of(self, w: Gtk.Widget | None) -> float | None:
        """Where a widget's top stands on the page, whatever the scroll."""
        if w is None or w.get_root() is None:
            return None
        ok, b = w.compute_bounds(self._sheet)
        return float(b.get_y()) if ok else None

    def _verse_top(self, book: str, c: int, v: int) -> float | None:
        """Where the first line that prints a verse stands on the page."""
        for lab, starts in self._verse_spots:
            at = next((i for i, *ref in starts if ref == [book, c, v]), None)
            y = self._top_of(lab) if at is not None else None
            if y is not None:
                down = lab.get_layout().index_to_pos(at).y / Pango.SCALE
                return float(y + lab.get_layout_offsets()[1] + down)
        return None

    def _place(self) -> Callable[[], float | None] | None:
        """What stands at the top of the window now, as a way to find how far
        to scroll for it once the page has changed: a verse, or the links
        below the accounts. None at the head of the page."""
        top = self._main.get_vadjustment().get_value()
        if top <= 0:
            return None
        end = self._top_of(self._links_box)
        if end is not None and end <= top:
            return lambda: (None if (y := self._top_of(self._links_box)) is None
                            else y + top - end)
        # The verse at the top of each column; a lens may not print them all.
        seen: list[tuple] = []
        foot = top + self._main.get_vadjustment().get_page_size()
        for lab, starts in self._verse_spots:
            y = self._top_of(lab)
            if y is None or not starts or y + lab.get_height() <= top or y > foot:
                continue
            down = max(top - y, 0) + 4 - lab.get_layout_offsets()[1]
            _in, i, _t = lab.get_layout().xy_to_index(0, int(down * Pango.SCALE))
            ref = [r for r in starts if r[0] <= i][-1:] or starts[:1]
            at = self._verse_top(*ref[0][1:])
            if at is not None:
                seen.append((max(y, top), len(seen), ref[0][1:], at - top))
        if not seen:
            return None
        seen.sort()

        def find():
            for _y, _n, ref, off in seen:
                y = self._verse_top(*ref)
                if y is not None:
                    return y - off
            return None
        return find

    def _stand(self, aim: Callable[[], float | None]):
        """Scroll to where `aim` says once the page is laid out, and again
        each time its height settles further for a second; past that the
        reader's own scrolling is left alone."""
        self._stop_aiming()
        self._aim = aim
        self._aim_timer = GLib.timeout_add(1000, self._on_aim_timeout)
        self._queue_settle()

    def _on_aim_timeout(self):
        self._aim_timer = 0
        # A frame that is late still gets its scroll; it is then the last.
        if not self._settle_handler:
            self._stop_aiming()
        return GLib.SOURCE_REMOVE

    def _stop_aiming(self):
        self._aim = None
        if self._aim_timer:
            GLib.source_remove(self._aim_timer)
            self._aim_timer = 0
        self._cancel_settle()

    def _on_page_height(self, _adj):
        if self._aim is not None:
            self._queue_settle()

    def _queue_settle(self):
        """Scroll after the layout, in the same frame, as The Creeds does:
        the scroller's `changed` comes in the middle of one, when what is on
        the page still stands at its old place."""
        clock = (self.widget.get_frame_clock() if self.widget.get_mapped()
                 else None)
        if clock is None or self._settle_handler:
            return
        self._settle_clock = clock
        self._settle_handler = clock.connect_after('layout', self._on_settle)
        clock.request_phase(Gdk.FrameClockPhase.LAYOUT)

    def _cancel_settle(self):
        if self._settle_clock is not None and self._settle_handler:
            self._settle_clock.disconnect(self._settle_handler)
        self._settle_clock = None
        self._settle_handler = 0

    def _on_settle(self, _clock):
        self._cancel_settle()
        y = self._aim() if self._aim is not None else None
        if y is not None:
            self._main.get_vadjustment().set_value(y)
        if not self._aim_timer:
            self._stop_aiming()

    #: Frames the section is repainted whole after a change: one per
    #: buffer GTK may keep in turn, and one over.
    _WHOLE_FRAMES = 4

    def _stop_repaint_whole(self):
        if self._whole_clock is not None and self._whole_handler:
            self._whole_clock.disconnect(self._whole_handler)
        self._whole_clock = None
        self._whole_handler = 0
        self._whole_left = 0
        if self._built:
            self._content.set_opacity(1.0)

    def _repaint_whole(self):
        """Repaint the whole section for the next few frames, not only what
        changed.

        GTK repaints the boxes its drawing records say changed, and on the GPU
        renderers a title's capitals reach a pixel or two above the box GTK
        records for its letters: going from a long title to a short one left
        the tops of the old letters standing beside and below the new. Proved
        on his screen: with GSK_DEBUG=full-redraw they were gone. One whole
        frame was not enough, as GTK paints into two or three buffers in
        turn. So for a few frames the section's opacity steps between two
        values too close to 1 to see, and each step makes it a new drawing
        that GTK repaints whole, in every buffer.
        """
        box = self._content
        clock = box.get_frame_clock()
        if clock is None:
            self._stop_repaint_whole()
            return
        if self._whole_left and clock is self._whole_clock:
            self._whole_left = self._WHOLE_FRAMES
            return
        self._stop_repaint_whole()
        self._whole_left = self._WHOLE_FRAMES
        self._whole_clock = clock
        box.set_opacity(0.99)

        def after(c):
            self._whole_left -= 1
            if self._whole_left <= 0:
                self._stop_repaint_whole()
                return
            box.set_opacity(0.98 if box.get_opacity() > 0.985 else 0.99)
            c.request_phase(Gdk.FrameClockPhase.PAINT)
        self._whole_handler = clock.connect('after-paint', after)

    def _back(self, sid: str) -> Gtk.Widget:
        btn = Gtk.Button(label=_('Back to § {n}').format(n=sid))
        btn.add_css_class('flat')
        btn.add_css_class('harmony-back')
        btn.set_halign(Gtk.Align.START)
        btn.connect('clicked', self._go_back)
        self._back_btn = btn
        return btn

    def _header(self, sid: str) -> Gtk.Widget:
        s = harmony.section(sid) or {}
        part = harmony.part_of(sid) or {}
        box = _vbox(4, 'harmony-head')
        box.append(_label(f"{part.get('n', '')} · {part.get('heading', '')}",
                          'creeds-kicker'))
        box.append(_label(s.get('heading', ''), 'creeds-title'))
        cite = [_('Robertson § {n}').format(n=sid)]
        tables = harmony.canons(sid)
        if tables:
            cite.append(_('Eusebius {canons}').format(canons=', '.join(tables)))
        spans = [r for rs in harmony.gospel_spans(sid).values() for r in rs]
        spans += [r for rs in harmony.other_spans(sid).values() for r in rs]
        cite.append('; '.join(harmony.ref_text(r) for r in spans))
        box.append(_label('  ·  '.join(cite), 'harmony-cite'))
        for line in s.get('setting', []):
            box.append(_label(line, 'harmony-setting'))
        for line in s.get('summary') or []:
            box.append(_label(line, 'harmony-setting'))
        see = harmony.see(sid)
        if see:
            row = Adw.WrapBox(child_spacing=2, line_spacing=2)
            row.append(_label(_('Compare'), 'creeds-ui'))
            for n in see:
                btn = Gtk.Button(label=_('§ {n}').format(n=n))
                btn.add_css_class('flat')
                btn.add_css_class('harmony-see')
                title = curl_quotes((harmony.section(n) or {}).get('heading', ''))
                btn.set_tooltip_text(title)
                set_accessible_label(btn, _('§ {n}  {title}').format(
                    n=n, title=title))
                btn.connect('clicked', lambda _b, n=n: self._follow(n))
                self._go_btns[n] = btn
                row.append(btn)
            box.append(row)
        return box

    def _kind_line(self, sid: str) -> Gtk.Widget:
        """What joins the accounts: the stroke, its name, its witnesses."""
        row = Adw.WrapBox(child_spacing=8, line_spacing=6)
        gospels = [*harmony.gospel_spans(sid), *harmony.other_spans(sid)]
        if self._lens == 'eusebius':
            row.append(_label(_('The rows of Eusebius’s tables that touch '
                                'this section, each passage beside those he '
                                'paired with it'), 'creeds-ui'))
            return row
        if len(gospels) < 2:
            row.append(_swatch(_hollow))
            row.append(_label(_('Only in {gospel}').format(
                gospel=gospel_name(gospels[0])), 'creeds-ui'))
            row.append(self._witness('robertson'))
            return row
        link = harmony.same_event(sid) or {}
        row.append(_swatch(_STROKE['same_event']))
        row.append(_label(_(harmony.KIND_NAMES['same_event']), 'creeds-ui'))
        for w in _WITNESS_ORDER:
            if w in link.get('witnesses', ['robertson']):
                row.append(self._witness(w))
        if link.get('shares_words'):
            row.append(self._measured(True))
        elif link.get('share_sets'):
            # Not every pair passes: name the Gospels that do.
            row.append(self._measured(True, '; '.join(
                ', '.join(gospel_name(b) for b in some)
                for some in link['share_sets'])))
        return row

    def _witness(self, w: str) -> Gtk.Widget:
        name, full = _WITNESS[w]
        name = _(name)
        t = _label(name, 'creeds-witness')
        # A pill is one line; unwrapped, it is cheap to measure (a wrapping
        # label is laid out a letter to a line to find its least width).
        t.set_wrap(False)
        t.set_tooltip_text(full)
        return t

    def _measured(self, words: bool, gospels: str = '') -> Gtk.Widget:
        t = _label(_('Same words in the Greek: {gospels}').format(
            gospels=gospels) if gospels else
            _('Same words in the Greek') if words
            else _('Same teaching'), 'creeds-witness')
        t.set_wrap(bool(gospels))
        t.add_css_class('creeds-witness-measured')
        t.set_tooltip_text(
            _('Measured from the Greek words: these passages share more of '
              'them than chance gives') if words else
            _('Measured from the Greek words: these passages share few of '
              'them; they agree in what they teach'))
        return t

    def _fact(self, fact: str, verse) -> Gtk.Widget:
        import interlinear_data
        row = Gtk.Box(spacing=8)
        row.add_css_class('harmony-fact')
        row.append(_label(fact, 'creeds-ui'))
        if verse is not None and interlinear_data.is_installed(
                interlinear_data.GREEK):
            btn = Gtk.Button(label=_('Readings'))
            btn.add_css_class('flat')
            btn.add_css_class('creeds-ref')
            btn.set_valign(Gtk.Align.CENTER)
            btn.set_tooltip_text(_('Show what the Greek editions read, in the '
                                   'interlinear'))
            btn.connect('clicked', lambda _b, v=verse: self._open_readings(*v))
            row.append(btn)
        return row

    # ── the pillars ──────────────────────────────────────────────────────

    def _band(self, sid: str, links: list[dict] | None = None) -> Gtk.Widget:
        """Each Gospel from first verse to last, the section lit where it
        falls and the passages it links to marked in their strokes; threads
        join the section's accounts Gospel to Gospel, and each linked passage
        to the nearest of them, as The Creeds joins a line to its verses."""
        # (place, kind, witnesses) per Gospel.
        marks: dict[str, list] = {b: [] for b in harmony.GOSPELS}
        if self._lens == 'eusebius':
            mine = harmony.gospel_spans(sid)
            for row in harmony.eusebius_rows(sid):
                for b, entries in row['cells'].items():
                    for e in entries:
                        inside = any(harmony.overlaps(e['span'], r)
                                     for r in mine.get(b, []))
                        marks[b].append((harmony.place(e['span']),
                                         'section' if inside else 'same_words',
                                         ('eusebius',), None))
        else:
            own = tuple((harmony.same_event(sid) or {}).get('witnesses')
                        or ('robertson',))
            for b, spans in harmony.gospel_spans(sid).items():
                marks[b] += [(harmony.place(r), 'section', own, None)
                             for r in spans]
            for m in (harmony.other_links(sid) if links is None else links):
                for r in m['spans']:
                    marks[r['book']].append((harmony.place(r), m['kind'],
                                             tuple(m['witnesses']),
                                             m['section'] or m['target']))
        grid = Gtk.Grid(column_spacing=10, row_spacing=STRIP_GAP)
        grid.add_css_class('harmony-band')
        names = []
        for i, b in enumerate(harmony.GOSPELS):
            name = _label(gospel_name(b), 'harmony-band-label')
            name.set_wrap(False)
            grid.attach(name, 0, i, 1, 1)
            names.append(name)
        area = Gtk.DrawingArea(hexpand=True)
        area.set_draw_func(self._draw_band,
                           ([marks[b] for b in harmony.GOSPELS],
                            _threads([marks[b] for b in harmony.GOSPELS]),
                            names))
        area.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        grid.attach(area, 1, 0, 1, len(harmony.GOSPELS))
        set_accessible_label(grid, _('Where the section falls in each Gospel'))
        self._band_area = area
        self._draw_in()
        return grid

    def _draw_in(self):
        """The threads draw in as The Creeds' do; under reduced motion they
        are simply there."""
        if self._band_anim is not None:
            self._band_anim.skip()
            self._band_anim = None
        self._band_progress = 1.0
        if not motion.should_animate():
            return
        self._band_progress = 0.0
        area: Any = self._band_area

        def frame(value):
            self._band_progress = value
            area.queue_draw()
        self._band_anim = Adw.TimedAnimation.new(
            area, 0.0, 1.0, THREAD_MS, Adw.CallbackAnimationTarget.new(frame))
        self._band_anim.set_easing(motion.EASE_ENTER)
        # Played once the band is on screen: it is built before it is placed,
        # and an animation started on a widget not yet mapped is skipped to
        # its end — measured, the threads never drew in at all.
        anim = self._band_anim

        def start(*_a):
            area.disconnect(handler)
            anim.play()
        handler = area.connect('map', start)

    def _draw_band(self, area, cr, w, _h, data):
        rows, threads, names = data
        ink = area.get_color()
        hc = high_contrast()

        def src(alpha):
            cr.set_source_rgba(ink.red, ink.green, ink.blue, lift(alpha, hc))

        # Each strip sits level with its Gospel's name.
        mids = []
        for name in names:
            ok, r = name.compute_bounds(area)
            if not ok:
                return
            mids.append(r.get_y() + r.get_height() / 2)
        half = STRIP_H / 2
        for y in mids:
            src(0.10)
            cr.rectangle(0, y - half + 1, w, STRIP_H - 2)
            cr.fill()
        # The threads under the marks, so each lands on its passage.
        prog = self._band_progress
        for (ra, pa, ka), (rb, pb, kb), kind, n in threads:
            x1, x2 = _mark_x(pa, ka, w), _mark_x(pb, kb, w)
            down = ra < rb
            y1 = mids[ra] + (half if down else -half)
            y2 = mids[rb] - (half if down else -half)
            ym = (y1 + y2) / 2
            pts = ((x1, y1), (x1, ym), (x2, ym), (x2, y2))
            width, alpha = _THREAD_LINE[kind]
            cr.set_line_width(width + 0.3 * n)
            if kind == 'look_alike':
                src(alpha * prog)
                cr.set_dash([4, 3])
            else:
                src(alpha)
                if prog < 1:
                    length = _bezier_length(*pts)
                    cr.set_dash([length * prog, length + 1])
            cr.move_to(*pts[0])
            cr.curve_to(*pts[1], *pts[2], *pts[3])
            cr.stroke()
            cr.set_dash([])
        for y, row in zip(mids, rows):
            # The links first, so the section draws over them.
            for (a, z), kind, _w, _e in sorted(row,
                                               key=lambda m: m[1] == 'section'):
                if kind == 'section':
                    src(0.85)
                    bw = max(2.5, (z - a) * w)
                    bx = min(a * w, max(0.0, w - bw))
                    cr.rectangle(bx, y - half, bw, STRIP_H)
                    cr.fill()
                    continue
                x = _mark_x((a, z), kind, w)
                cr.set_line_width(1.2 if kind == 'look_alike' else 1)
                src(0.8 if kind == 'look_alike' else 0.5)
                if kind == 'look_alike':
                    cr.set_dash([2, 1.5])
                cr.move_to(x, y - half)
                cr.line_to(x, y + half)
                cr.stroke()
                cr.set_dash([])

    # ── the accounts ─────────────────────────────────────────────────────

    def _slots(self) -> list[str]:
        """The Gospels that get a column: those told here (Robertson), or any
        in a row (Eusebius), in canonical order."""
        if self._sel is None:
            return []
        if self._lens == 'eusebius':
            found = {b for r in harmony.eusebius_rows(self._sel)
                     for b in r['cells']}
            return [b for b in harmony.GOSPELS if b in found]
        return [*harmony.gospel_spans(self._sel),
                *harmony.other_spans(self._sel),
                *(f'+{b}' for b in harmony.gospel_spans(self._beside or ''))]

    def _account_rows_for(self, sid: str) -> list[dict]:
        """What the page prints: the accounts, under Robertson's sub-headings
        where he gives them, or Eusebius's rows."""
        if self._lens == 'eusebius':
            return [{'head': _canon_head(r), 'cells': [
                {'book': b, 'spans': [e['span'] for e in entries],
                 'eus': [e['id'] for e in entries]}
                for b, entries in r['cells'].items()]}
                for r in harmony.eusebius_rows(sid)]
        rows = [{'head': r['title'], 'sub': r['title'] is not None,
                 'depth': r['depth'], 'cells': [
                     {'book': b, 'spans': spans, 'eus': []}
                     for b, spans in r['spans'].items()]}
                for r in harmony.accounts(sid)]
        rows[0]['cells'] += [
            {'book': b, 'spans': spans, 'eus': [], 'slot': f'+{b}',
             'beside': self._beside}
            for b, spans in harmony.gospel_spans(self._beside or '').items()]
        return rows

    def _accounts(self, sid: str) -> Gtk.Widget:
        box = _vbox(10, 'harmony-accounts')
        box.append(self._kind_line(sid))
        self._note = _label('', 'creeds-hint')
        self._note.set_visible(False)
        box.append(self._note)
        rows = self._account_rows_for(sid)
        module = self._module or 'KJV'
        self._account_rows = rows
        self._grid = Gtk.Grid(column_spacing=22, row_spacing=10)
        self._grid.set_column_homogeneous(True)
        box.append(self._grid)
        self._accounts_box = box
        self._read(rows, module, lambda: self._fill(rows, module))
        return box

    def _canon_x(self, sid: str) -> Gtk.Widget | None:
        """Eusebius's own word for a section told in one Gospel, where he
        too set all of it apart: his tenth table (sketch C). Where he paired
        some of its verses, the header's canons say so, and the line would
        claim more than he did (his call, 2026-10-23)."""
        q = harmony.data().get('canon_x')
        if (self._lens != 'robertson' or q is None
                or len(harmony.gospel_spans(sid)) != 1
                or harmony.canons(sid) != ['X']):
            return None
        box = _vbox(6, 'harmony-canon-x')
        box.append(_label(_('Eusebius, Canon X'), 'creeds-kicker'))
        box.append(_quotation(q))
        return box

    def _set_beside(self, target: str | None):
        """Set a similar event's passages beside the accounts and go to them,
        or take them away and come back to the button. Only the accounts and
        the links are rebuilt: the band above does not move, and its threads
        do not draw in again."""
        sid = self._sel
        if target == self._beside or sid is None:
            return
        prev = self._beside
        self._beside = target

        def swap():
            self._cells = []
            self._go_btns = {n: b for n, b in self._go_btns.items()
                             if n in harmony.see(sid)}
            for old, make in ((self._accounts_box, lambda: self._accounts(sid)),
                              (self._links_box, lambda: self._links(
                                  harmony.other_links(sid)))):
                if old is not None:
                    self._content.insert_child_after(make(), old)
                    self._content.remove(old)
            btn = (self._away_btn if target
                   else self._beside_btns.get(prev or ''))
            if btn is None:
                return
            btn.grab_focus()
            if target:
                self._stand(lambda: None if (y := self._top_of(
                    self._beside_cell)) is None else y - 12)
            else:
                page = self._main.get_vadjustment().get_page_size()
                self._stand(lambda: None if (y := self._top_of(btn)) is None
                            else y - page / 2)
        self._read(self._account_rows_for(sid), self._module or 'KJV', swap)

    def _read(self, rows: list[dict], module: str, then: Callable[[], None]):
        """Fetch the rows' words off the main loop, then go on; at once where
        they are here already. A later call makes this one stale."""
        self._reading = rows
        want = [(module, _span_key(sp)) for r in rows for c in r['cells']
                for sp in c['spans']]
        spans = {_span_key(sp): sp for r in rows for c in r['cells']
                 for sp in c['spans']}
        missing = [k for k in want if k not in self._texts]

        def work(task):
            # A newer section (a held Down key) makes this one stale: stop
            # reading, so the old fetches do not pile up behind the new.
            found = {}
            for k in missing:
                if not task.is_current():
                    break
                found[k] = harmony.passage(module, spans[k[1]])
            return found

        def done(found):
            self._texts.update(found)
            if self._reading is rows:
                then()

        def start():
            self._read_idle = 0
            if self._reading is rows:
                tasks.submit(f'harmony:{id(self)}', work, done,
                             lambda _exc: done({}))
            return GLib.SOURCE_REMOVE

        if missing:
            # After the frame that draws the section: a reading thread holds
            # the interpreter half the time, and the window's frame waits.
            if self._read_idle:
                GLib.source_remove(self._read_idle)
            self._read_idle = GLib.idle_add(start)
        else:
            then()

    def _fill(self, rows: list[dict], module: str):
        self._cells = []
        self._verse_spots = []
        self._beside_cell = self._away_btn = None
        tagged = False
        for r in rows:
            words = [[v for sp in c['spans'] for v in self._texts.get(
                (module, _span_key(sp)), [])] for c in r['cells']]
            # An underline marks the same event's shared Greek, so a similar
            # event set beside counts for none and wears none (his call).
            mine = [i for i, c in enumerate(r['cells']) if not c.get('beside')]
            found = iter(harmony.shared_numbers([words[i] for i in mine]))
            shared = [next(found) if i in mine else set()
                      for i in range(len(words))]
            tagged |= any(nums for col in words for _c, _v, ws in col
                          for _t, nums in ws)
            cells = [self._cell(c, w, s) for c, w, s in
                     zip(r['cells'], words, shared)]
            self._cells.append({**r, 'cells': cells,
                                'books': [c.get('slot', c['book'])
                                          for c in r['cells']]})
        several = any(len(c['cells']) > 1 for c in self._cells)
        notes = []
        beside = reading_module(self._pane)
        if beside != module:
            notes.append(_('{bible} has no Gospels. These words are from '
                           '{other}.').format(
                bible=module_labels.display_name(beside),
                other=module_labels.display_name(module)))
        if several and tagged:
            notes.append(_('Underlined: a word whose Greek another passage '
                           'here also uses.'))
        elif several:
            notes.append(_('{bible} carries no Strong’s numbers, so the words '
                           'the passages share are not underlined.').format(
                bible=module_labels.display_name(module)))
        self._note.set_label(' '.join(notes))
        self._note.set_visible(bool(notes))
        self._place_cells()

    def _cell(self, cell: dict, verses: list, shared: set) -> Gtk.Widget:
        box = _vbox(6, 'harmony-cell')
        head = Gtk.Box(spacing=6)
        head.add_css_class('harmony-col-head')
        name = _label(gospel_name(cell['book']), 'creeds-kicker')
        name.set_wrap(False)
        head.append(name)
        copy = Gtk.Button(icon_name='scriptura-edit-copy-symbolic',
                          tooltip_text=_('Copy this passage'))
        copy.add_css_class('flat')
        copy.add_css_class('harmony-copy')
        set_accessible_label(copy, _('Copy this passage'))
        copy.connect('clicked', self._on_copy,
                     self._copied(cell, verses, self._module or 'KJV'))
        head.append(copy)
        refs = Adw.WrapBox(child_spacing=4, line_spacing=2)
        refs.set_hexpand(True)
        refs.set_halign(Gtk.Align.END)
        for sp, eid in zip(cell['spans'], cell['eus'] or [None] * len(
                cell['spans'])):
            chip = Gtk.Button(label=harmony.ref_text(sp, with_book=False))
            chip.add_css_class('flat')
            chip.add_css_class('creeds-ref')
            chip.set_tooltip_text(_('Open in the Bible'))
            chip.connect('clicked', lambda _b, s=sp: self._open(s))
            set_accessible_label(chip, harmony.ref_text(sp))
            refs.append(chip)
            if eid:
                n = _label(_('§ {n}').format(n=eid.split('.')[1]), 'harmony-num')
                n.set_wrap(False)
                n.set_tooltip_text(_('Eusebius’s section number in this Gospel'))
                refs.append(n)
        head.append(refs)
        box.append(head)
        if cell.get('beside'):
            # Named for what it is, so it is never read as a fifth account;
            # under the head, so the heads stay level across the columns.
            kind = Gtk.Box(spacing=8)
            kind.append(_swatch(_STROKE['look_alike']))
            kind.append(_label(_('Similar event, not the same · § {n}').format(
                n=cell['beside']), 'harmony-beside-head'))
            box.append(kind)
            if self._beside_cell is None:
                self._beside_cell = box
                away = Gtk.Button(label=_('Take it away'))
                away.add_css_class('flat')
                away.add_css_class('harmony-beside')
                away.set_halign(Gtk.Align.START)
                away.connect('clicked', lambda _b: self._set_beside(None))
                self._away_btn = away
                box.append(away)
        text = _PassageText(xalign=0, yalign=0, wrap=True, use_markup=True)
        text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text.set_markup(_markup(verses, shared))
        text.add_css_class('harmony-text')
        text.set_selectable(True)
        box.append(text)
        # Where each verse begins in the text, to find the reader's place by.
        # A passage set beside is not the section's own.
        if not cell.get('beside'):
            self._verse_spots.append((text, _starts(cell['book'], verses)))
        return box

    def _copied(self, cell: dict, verses: list, module: str) -> str:
        """An account for the clipboard: its words, then where they stand and
        whose harmony sets them here."""
        words = ' '.join(filter(None, (
            ''.join(t for t, _n in ws).strip() for _c, _v, ws in verses)))
        if cell['eus']:
            whose = _('Eusebius § {n}').format(n=', '.join(
                e.split('.')[1] for e in cell['eus']))
        else:
            whose = _('Robertson § {n}').format(
                n=cell.get('beside') or self._sel)
        return (f"{words}\n{'; '.join(map(harmony.ref_text, cell['spans']))}, "
                f'{module_labels.display_name(module)} · {whose}')

    def _on_copy(self, btn, text: str):
        btn.get_clipboard().set(text)
        root = self.widget.get_root()
        if hasattr(root, '_toast'):
            root._toast(_('Copied'))

    def _place_cells(self):
        """Lay the cells out, as many to a line as fit; in Eusebius's lens
        each row under its canon, each Gospel keeping its column. Where a
        similar event does not fit beside them all, each of its passages goes
        next to the account in the same Gospel, else to the first."""
        grid = self._grid
        if grid is None:
            return
        for child in list(grid):
            grid.remove(child)
        slots = self._slots()
        width = self._width or self._probe.get_width()
        per = self._per_line(width)
        aligned = per >= len(slots)
        y = 0
        for r in self._cells:
            if r['head'] is not None:
                head = _label(r['head'], 'harmony-canon' if not r.get('sub')
                              else 'harmony-subhead' if not r['depth']
                              else 'harmony-subhead-low')
                grid.attach(head, 0, y, max(1, per), 1)
                y += 1
            order = _in_pairs(r['books'])
            for book, cell in zip(r['books'], r['cells']):
                k = slots.index(book) if aligned else order.index(book)
                grid.attach(cell, k % per, y + k // per, 1, 1)
            used = len(slots) if aligned else len(r['cells'])
            y += (used + per - 1) // per

    # ── the links ────────────────────────────────────────────────────────

    def _links(self, links: list[dict]) -> Gtk.Widget:
        box = _vbox(0, 'harmony-links')
        self._links_box = box
        self._beside_btns = {}
        for kind in ('look_alike', 'same_words'):
            mine = [m for m in links if m['kind'] == kind]
            if not mine:
                continue
            head = _label(f"{_(harmony.KIND_NAMES[kind])} · {len(mine)}",
                          'creeds-section-head')
            head.set_margin_top(18)
            head.set_margin_bottom(4)
            box.append(head)
            for m in mine:
                box.append(self._link_row(m))
        return box

    def _link_row(self, m: dict) -> Gtk.Widget:
        row = Gtk.Box(spacing=12)
        row.add_css_class('harmony-link')
        sw = _swatch(_STROKE[m['kind']])
        sw.set_valign(Gtk.Align.START)
        sw.set_margin_top(6)
        row.append(sw)
        col = _vbox(4, 'harmony-link-body')
        col.set_hexpand(True)
        target = harmony.section(m['section']) if m['section'] else None
        if target is not None:
            go = Gtk.Button()
            go.set_child(_label(_('§ {n}  {title}').format(
                n=target['id'], title=target['heading']), 'harmony-target'))
            go.add_css_class('flat')
            go.add_css_class('harmony-target-btn')
            go.set_tooltip_text(_('Show this section'))
            go.connect('clicked', lambda _b, i=target['id']: self._follow(i))
            self._go_btns.setdefault(target['id'], go)
            col.append(go)
        refs = Adw.WrapBox(child_spacing=6, line_spacing=6)
        for sp in m['spans']:
            chip = Gtk.Button(label=harmony.ref_text(sp))
            chip.add_css_class('flat')
            chip.add_css_class('creeds-ref')
            chip.set_tooltip_text(_('Open in the Bible'))
            chip.connect('clicked', lambda _b, s=sp: self._open(s))
            refs.append(chip)
        for w in _WITNESS_ORDER:
            if w in m['witnesses']:
                refs.append(self._witness(w))
        if m['kind'] == 'same_words':
            refs.append(self._measured(m['shares_words']))
        col.append(refs)
        if m.get('quote'):
            q = _label(f"“{m['quote']}”", 'harmony-quote')
            col.append(q)
            col.append(_label(_('Robertson'), 'creeds-cite'))
        if m.get('note'):
            col.append(_label(_(m['note']), 'creeds-ui'))
        if (m['kind'] == 'look_alike' and target is not None
                and self._lens == 'robertson'):
            on = self._beside == target['id']
            beside = Gtk.ToggleButton(
                label=_('Take it away') if on else _('Set it beside'))
            beside.set_active(on)
            beside.add_css_class('flat')
            beside.add_css_class('harmony-beside')
            beside.set_halign(Gtk.Align.START)
            beside.set_tooltip_text(_('Show this event beside the accounts'))
            beside.connect('toggled', lambda b, i=target['id']: self._set_beside(
                i if b.get_active() else None))
            self._beside_btns[target['id']] = beside
            col.append(beside)
        row.append(col)
        return row

    # ── the opening ──────────────────────────────────────────────────────

    def _opening(self) -> Gtk.Widget:
        """Before a section is picked: why four, how to read the links (with
        a section to try), the witnesses."""
        box = _vbox(10, 'harmony-opening')
        box.append(_label(_(harmony.DISPLAY_NAME), 'creeds-title'))
        d = harmony.data()
        n = len(d.get('sections', []))
        shared = sum(1 for s in d.get('sections', []) if len(s['gospels']) > 1)
        box.append(_label('   '.join((
            ngettext('{n} section', '{n} sections', n).format(n=n),
            ngettext('{n} told in more than one Gospel',
                     '{n} told in more than one Gospel', shared).format(n=shared),
            ngettext('{n} Eusebian section', '{n} Eusebian sections',
                     len(d.get('eusebius', []))).format(
                n=len(d.get('eusebius', []))))), 'creeds-facts'))
        for q in d.get('opening', []):
            box.append(_quotation(q))

        head = _label(_('Reading the links'), 'creeds-kicker')
        head.set_margin_top(12)
        box.append(head)
        for kind, draw in (('same_event', _STROKE['same_event']),
                           ('same_words', _STROKE['same_words']),
                           ('look_alike', _STROKE['look_alike']),
                           ('only_here', _hollow)):
            row = Gtk.Box(spacing=10)
            sw = _swatch(draw)
            sw.set_valign(Gtk.Align.START)
            sw.set_margin_top(5)
            row.append(sw)
            col = _vbox(2, 'creeds-reading')
            col.append(_label(_(harmony.KIND_NAMES[kind]), 'creeds-ui'))
            quote = d.get('kinds', {}).get(kind, {}).get('quote')
            if quote:
                col.append(_label(f'“{quote}” Robertson', 'harmony-quote'))
            row.append(col)
            box.append(row)
        ex = harmony.section(EXAMPLE)
        if ex is not None:
            text = Gtk.Label(xalign=0, wrap=True)
            text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            text.set_label(_('Try § {n}: {title}').format(
                n=EXAMPLE, title=ex['heading']))
            btn = Gtk.Button(child=text)
            btn.add_css_class('flat')
            btn.add_css_class('creeds-example')
            btn.connect('clicked', lambda _b: self.select(EXAMPLE))
            box.append(btn)

        head = _label(_('The witnesses'), 'creeds-kicker')
        head.set_margin_top(12)
        box.append(head)
        for w in _WITNESS_ORDER:
            box.append(_label(_WITNESS[w][1], 'creeds-witness-line'))
        box.append(_label(_('Pick a section to begin. Up and Down move between '
                            'sections; Esc comes back here.'), 'creeds-hint'))
        return box

    # ── doors ────────────────────────────────────────────────────────────

    def _open(self, span: dict):
        """Open a passage in the Bible beside the page, the channel The
        Creeds' chips use."""
        cb = getattr(self._pane, '_on_word_study_navigate', None)
        if cb is not None:
            c, v = span['start']
            cb(harmony.BOOK[span['book']], c, v)

    def _open_readings(self, book: str, chapter: int, verse: int):
        """The Greek interlinear in the other pane, at the verse, with its
        Variants line on."""
        import interlinear_data
        pane = self._pane
        root = pane.get_root() if pane is not None else None
        panes = (getattr(root, 'pane1', None), getattr(root, 'pane2', None))
        other = next((p for p in panes if p is not None and p is not pane), None)
        if other is None:
            return
        split = getattr(root, '_btn_split', None)
        if split is not None and not split.get_active():
            split.set_active(True)
        if other.module != interlinear_data.GREEK:
            other._apply_module_change(interlinear_data.GREEK)
        # Its own chip, so the line shows now and the choice is saved; the
        # reader loads its saved lines only when the app starts.
        other._interlinear._chip_btns['variants'].set_active(True)
        other.load_reference_at_verse(book, chapter, verse)


# ── helpers ──────────────────────────────────────────────────────────────

class _PassageText(Gtk.Label):
    """An account's words: a wrapping label that does not ask Pango its
    width.

    GTK measures a wrapping label's width by laying the text out twice, on
    one line and as narrow as it goes, a word to a line: for the Sermon on
    the Mount thousands of lines, and the frame that showed § 54 took 0.6 s
    (measured; 45 ms without). The column sets the width here, and WORD_CHAR
    breaks a word too long for it, so the label asks for none. Its height is
    still measured at the width it is given."""

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 0, 0, -1, -1
        return Gtk.Label.do_measure(self, orientation, for_size)

    def do_focus(self, _direction):
        """Tab passes over it: there is nothing here to press."""
        return False

    def do_grab_focus(self):
        """A click takes the focus, for Ctrl+C, and the page stays: it would
        scroll to the head of a passage longer than the window."""
        view = self.get_ancestor(Gtk.Viewport)
        if view is not None:
            view.set_scroll_to_focus(False)
        took = Gtk.Label.do_grab_focus(self)
        if view is not None:
            view.set_scroll_to_focus(True)
        return took


def _span_key(span: dict) -> tuple:
    return (span['book'], *span['start'], *span['end'])


def _canon_head(row: dict) -> str:
    gospels = harmony.CANON_GOSPELS[row['table']]
    if not gospels:
        return _('Canon X · only in {gospel}').format(
            gospel=gospel_name(next(iter(row['cells']))))
    return _('Canon {n} · {gospels}').format(
        n=row['table'], gospels=', '.join(gospel_name(b) for b in gospels))


def _in_pairs(books: list[str]) -> list[str]:
    """The columns' order where a similar event's ('+Matt') do not all fit
    beside the accounts: each next to the account in the same Gospel; one
    with none, next to the first account."""
    own = [b for b in books if not b.startswith('+')]
    twins = [x for b in own if f'+{b}' in books for x in (b, f'+{b}')]
    rest = [b for b in own if b not in twins]
    loose = [b for b in books if b.startswith('+') and b not in twins]
    return twins + ([] if twins else rest[:1]) + loose + (
        rest if twins else rest[1:])


def _printed(verses: list):
    """(number, chapter, verse, words) for each verse the Bible has: the
    chapter leads its first. One it leaves out leaves no bare number."""
    chapter = None
    for c, v, words in verses:
        if any(t.strip() for t, _n in words):
            yield (f'{c}:{v}' if c != chapter else str(v)), c, v, words
            chapter = c


def _starts(book: str, verses: list) -> list[tuple[int, str, int, int]]:
    """[(byte, book, chapter, verse)]: where each verse begins in the text
    `_markup` makes."""
    out, at = [], 0
    for n, c, v, words in _printed(verses):
        out.append((at, book, c, v))
        at += len(f"{n} {''.join(t for t, _n in words)} ".encode())
    return out


def _markup(verses: list, shared: set) -> str:
    """The passage as markup: small verse numbers (the chapter where it
    changes), the shared words underlined in the marks' grey."""
    out = []
    # 4.8:1 on the page, as the other small labels; more in high contrast.
    grey = '90%' if high_contrast() else '70%'
    for n, _c, _v, words in _printed(verses):
        out.append(f'<span size="70%" rise="3pt" fgalpha="{grey}">{n}</span> ')
        for text, nums in words:
            t = GLib.markup_escape_text(text)
            if nums & shared:
                t = (f'<span underline="single" '
                     f'underline_color="{_MARK}">{t}</span>')
            out.append(t)
        out.append(' ')
    return ''.join(out).strip()


def _sign(gospels: list[str]) -> Gtk.DrawingArea:
    """The fourfold sign: four dots, Matthew to John, filled where told."""
    area = Gtk.DrawingArea(content_width=26, content_height=8)
    area.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
    told = [b in gospels for b in harmony.GOSPELS]

    def draw(ar, cr, w, h):
        ink = ar.get_color()
        cr.set_source_rgba(ink.red, ink.green, ink.blue,
                           lift(0.55, high_contrast()))
        cr.set_line_width(1.1)
        for i, on in enumerate(told):
            cr.arc(4 + i * 6, h / 2, 2.1, 0, 6.2832)
            cr.fill() if on else cr.stroke()

    area.set_draw_func(draw)
    return area
