"""family_tree.py — The Bible Family Tree, the pane document.

Three views of the same Bibles behind a switch: the Family (the Bibles people
read, drawn down the page in time; the default), the Line (every English
Bible on one track) and Read the difference (one verse down the Line). The
Family also has an outline, the same tree as an indented list. The app
remembers the view last used.
"""

import logging
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk

import bible_family
import family_layout
import settings
from a11y import set_accessible_label
from family_line import FamilyLine
from family_read import FamilyRead
from family_view import (ZOOM_MAX, ZOOM_MIN, FamilyKey, FamilyOutline,
                         FamilyView, paint_plate)
from i18n import _

_log = logging.getLogger('scriptura.bible_family')

#: The margin notes show at first only where the whole drawing fits beside
#: them: cut off at the pane's edge they cannot be read.
NOTES_ROOM = family_layout.WIDTH


def reading_module(pane):
    """The Bible being read beside this pane: the other pane's, when it shows
    one the data knows; else the Bible this pane showed before it opened the
    Family Tree."""
    root = pane.get_root() if pane is not None else None
    for other in (getattr(root, 'pane1', None), getattr(root, 'pane2', None)):
        if (other is not None and other is not pane and other.get_visible()
                and bible_family.node_for_module(other.module)):
            return other.module
    came_from = getattr(pane, '_came_from', None)
    if came_from and bible_family.node_for_module(came_from):
        return came_from
    return None


class FamilyTree:
    """The pane subsystem: the switch, and the views under it."""

    def __init__(self, pane=None):
        self._pane = pane
        self.line = FamilyLine(pane)
        self.read = FamilyRead(pane)
        self.family: Any = None          # built on first show: 37 widgets
        self.outline: Any = None
        self._scrolled_for = None
        self._scroll_idle = 0
        self._notes_idle = 0
        self._fitting_notes = False
        self._showing = None        # a Bible the Card asked to show
        self._read_asked = False    # Compare chose the verse to read

        # The three views in the app's page switcher, the Journal's: one
        # control, the selection sliding between the words, centred over
        # what it turns. What belongs to one view sits apart and quiet: the
        # Family's own buttons at the end of this row, its arrangement
        # beside the hint under it (2026-09-26).
        self._views = Adw.ToggleGroup()
        self._views.add_css_class('round')
        self._views.add_css_class('page-switcher')
        # A tooltip only where the word is short of the name: one that
        # repeats a visible label only drops a box over the page.
        for name, label in (('family', _('Family')), ('line', _('Line')),
                            ('read', _('Read'))):
            self._views.add(Adw.Toggle(name=name, label=label))
        self._views.get_toggle_by_name('read').set_tooltip(
            _('Read the difference'))
        bar = Gtk.CenterBox()
        bar.add_css_class('page-head')
        bar.set_center_widget(self._views)
        tools = Gtk.Box(spacing=2)
        tools.add_css_class('family-tools')
        tools.set_valign(Gtk.Align.CENTER)
        bar.set_end_widget(tools)
        # The Family's two arrangements: by family (lanes), or by
        # literalness — every Bible slid to its place on the Line.
        self._arrangements = Gtk.Box(spacing=2)
        self._by_family = Gtk.ToggleButton(label=_('By family'))
        self._by_line = Gtk.ToggleButton(label=_('By literalness'))
        self._by_line.set_group(self._by_family)
        set_accessible_label(self._by_family, _('Arrange by family'))
        set_accessible_label(self._by_line, _('Arrange by literalness'))
        for btn in (self._by_family, self._by_line):
            btn.add_css_class('flat')
            btn.add_css_class('family-pill')
            self._arrangements.append(btn)
        self._list_btn = Gtk.ToggleButton(
            icon_name='scriptura-view-list-symbolic')
        self._list_btn.add_css_class('flat')
        self._list_btn.set_tooltip_text(_('Show the Family as a list'))
        set_accessible_label(self._list_btn, _('Show the Family as a list'))
        tools.append(self._list_btn)
        # The margin notes (a burning in 1952, a Bible in every parish) are
        # history beside the drawing; a reader who wants the lines alone
        # can put them away.
        self._notes_btn = Gtk.ToggleButton(
            icon_name='scriptura-margin-notes-symbolic')
        self._notes_btn.add_css_class('flat')
        self._notes_btn.set_tooltip_text(_('Show the margin notes'))
        set_accessible_label(self._notes_btn, _('Show the margin notes'))
        tools.append(self._notes_btn)
        self._print_btn = Gtk.Button(
            icon_name='scriptura-document-print-symbolic')
        self._print_btn.add_css_class('flat')
        self._print_btn.set_tooltip_text(_('Print the Family as a poster'))
        set_accessible_label(self._print_btn,
                             _('Print the Family as a poster'))
        self._print_btn.connect('clicked', lambda _b: self.print_poster())
        tools.append(self._print_btn)

        # A little smaller to see more of the drawing, a little larger to
        # read it; Ctrl and the wheel, Ctrl with plus or minus, and a pinch
        # do the same. Under the switch, in the row that wraps: beside the
        # tools they pushed the switch off its centre in half a window.
        self._zoom_box = Gtk.Box(spacing=2)
        self._zoom_btns = []
        for sign, icon, label in (
                (-1, 'scriptura-zoom-out-symbolic', _('Zoom out')),
                (1, 'scriptura-zoom-in-symbolic', _('Zoom in'))):
            btn = Gtk.Button(icon_name=icon, tooltip_text=label)
            btn.add_css_class('flat')
            btn.add_css_class('family-pill')
            set_accessible_label(btn, label)
            btn.connect('clicked', lambda _b, sign=sign: self.zoom_step(sign))
            self._zoom_box.append(btn)
            self._zoom_btns.append(btn)

        self._stack = Gtk.Stack()
        # Sized by what is showing: the hidden outline's long names set the
        # whole pane's minimum at 509px, squeezing the Bible beside it.
        self._stack.set_hhomogeneous(False)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.add_named(self.line.widget, 'line')
        self._stack.add_named(self.read.widget, 'read')

        # The Line says in a line how to read it, and the drawing has its key,
        # drawn and named. Read has neither: its verses need the room.
        # Centred under the switch, like it: at the left it lined up with
        # nothing, the views' content starting well in from the edge.
        self._hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._hint.add_css_class('family-line-meta')
        self._hint.set_valign(Gtk.Align.CENTER)
        self._hint.set_label(_('Word for word at the left, free at the '
                               'right. Press a Bible to open its card.'))
        self._key = FamilyKey()
        self._key.set_valign(Gtk.Align.CENTER)
        under = Adw.WrapBox(child_spacing=12, line_spacing=2, align=0.5)
        under.set_margin_start(14)
        under.set_margin_end(14)
        under.set_margin_top(4)
        under.append(self._arrangements)
        under.append(self._zoom_box)
        under.append(self._hint)
        under.append(self._key)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(bar)
        box.append(under)
        box.append(self._stack)
        self.widget = box

        view = settings.get('family_tree_view')
        self._views.set_active_name(
            view if view in ('line', 'read') else 'family')
        self._list_btn.set_active(bool(settings.get('family_tree_outline')))
        self._notes_btn.set_active(settings.get('family_tree_notes')
                                   is not False)
        self._notes_btn.connect('toggled', self._on_notes)
        (self._by_line if settings.get('family_tree_arrangement') == 'line'
         else self._by_family).set_active(True)
        self._by_family.connect('toggled', self._on_arrangement)
        self._by_line.connect('toggled', self._on_arrangement)
        self._views.connect('notify::active-name',
                            lambda _g, _p: self._on_view(None))
        self._list_btn.connect('toggled', self._on_view)
        # The drawing is built when it is first seen, not with the pane: a
        # pane that opens on a Bible would lay out every family for nothing
        # (0.18s of a launch, two panes).
        box.connect('map', lambda _w: self._show_view())
        box.connect('unmap', self._on_unmap)
        box.connect('unrealize', self._on_unmap)
        self._show_view()

    def _on_unmap(self, _w):
        if self._scroll_idle:
            GLib.source_remove(self._scroll_idle)
            self._scroll_idle = 0
        if self._notes_idle:
            GLib.source_remove(self._notes_idle)
            self._notes_idle = 0

    # ── the pane's calls ─────────────────────────────────────────────────

    def render(self):
        if self.view == 'line' or self.line._rows:
            self.line.render()
        if self.view == 'read':
            self.read.render()
        if self.family is not None:
            self._refresh_family()

    def reading_module(self):
        return reading_module(self._pane)

    def showing_family(self):
        """True when the Family (drawn or as a list) is showing, not the
        Line."""
        return self.view == 'family'

    def show_node(self, node_id):
        """Turn to the Family and put the keyboard on one Bible there, its
        line lit: in the drawing, or in the list if the reader chose it."""
        self.turn_to('family')
        self._ensure_family()
        view = self.outline if self._list_btn.get_active() else self.family
        # It beats the scroll to the Bible being read, which a pane just
        # turned to the Family has queued already.
        self._showing = node_id
        view.show_node(node_id, lambda: setattr(self, '_showing', None))

    def show_on_line(self, node_id):
        """Turn to the Line and put the keyboard on one Bible's row."""
        self.turn_to('line')
        self.line.show_node(node_id)

    def show_can_install(self):
        """Turn to the Line, showing the Bibles that can be installed."""
        self.turn_to('line')
        self.line.show_can_install()

    def show_read(self, book, chapter, verse):
        """Turn to Read the difference at one verse."""
        self._read_asked = True
        self.read.show_verse(book, chapter, verse)
        self.turn_to('read')
        self._read_asked = False

    def focus_last(self):
        name = self._stack.get_visible_child_name()
        target = {'line': self.line, 'read': self.read, 'family': self.family,
                  'outline': self.outline}.get(name)
        if target is not None:
            target.focus_last()

    # ── views ────────────────────────────────────────────────────────────

    @property
    def view(self):
        """The view showing: 'family', 'line' or 'read'."""
        return self._views.get_active_name()

    def turn_to(self, view):
        self._views.set_active_name(view)

    def _on_view(self, btn):
        """The switch turned (`btn` None) or the list toggled."""
        view = self.view
        settings.put('family_tree_view', view)
        settings.put('family_tree_outline', self._list_btn.get_active())
        if btn is None and view == 'read':
            # Turned to, it reads the verse it kept while away; turned to
            # by Compare, show_read has set the verse already.
            if not self._read_asked:
                self.read.turned_to()
        elif btn is None and view == 'line' and not self.line._rows:
            self.line.render()
        self._show_view()

    def _on_notes(self, btn):
        if not self._fitting_notes:
            settings.put('family_tree_notes', btn.get_active())
        if self.family is not None:
            self.family.set_notes_visible(btn.get_active())

    def _fit_notes(self, hadj):
        """Until the reader has chosen, the margin notes show where there is
        room for them beside the drawing: in half a window they start put
        away."""
        room = hadj.get_page_size()
        if room <= 0 or settings.get('family_tree_notes') is not None:
            return
        show = room >= NOTES_ROOM
        if show == self._notes_btn.get_active() or self._notes_idle:
            return

        def fit():
            # After the layout that measured the room, not inside it.
            self._notes_idle = 0
            self._fitting_notes = True
            self._notes_btn.set_active(show)
            self._fitting_notes = False
            return GLib.SOURCE_REMOVE
        self._notes_idle = GLib.idle_add(fit)

    def _show_view(self):
        family = self.view == 'family'
        drawing = family and not self._list_btn.get_active()
        self._list_btn.set_visible(family)
        self._arrangements.set_visible(drawing)
        self._print_btn.set_visible(drawing)
        self._notes_btn.set_visible(drawing)
        self._zoom_box.set_visible(drawing)
        read = self.view == 'read'
        self._show_under()
        if not family:
            self._stack.set_visible_child_name('read' if read else 'line')
            return
        if not self.widget.get_mapped():
            return
        self._ensure_family()
        self._stack.set_visible_child_name(
            'outline' if self._list_btn.get_active() else 'family')

    def _show_under(self):
        """What stands under the switch: the Line's hint, or the drawing's
        arrangements and key."""
        drawing = self.showing_family() and not self._list_btn.get_active()
        self._hint.set_visible(self.view == 'line')
        self._key.set_visible(drawing)
        self._key.set_arrangement('line' if self._by_line.get_active()
                                  else 'family')

    def _on_arrangement(self, btn):
        if not btn.get_active():
            return
        arrangement = 'line' if btn is self._by_line else 'family'
        settings.put('family_tree_arrangement', arrangement)
        self._show_under()
        if self.family is not None:
            self.family.set_arrangement(arrangement)

    def _ensure_family(self):
        if self.family is not None:
            return
        self.family = FamilyView(
            self._open_card,
            'line' if self._by_line.get_active() else 'family')
        self.family.set_notes_visible(self._notes_btn.get_active())
        self.family.set_root_open(bool(settings.get('family_tree_root_open')),
                                  animate=False)
        self.family.on_root = lambda open_: settings.put(
            'family_tree_root_open', open_)
        self.family.set_zoom(settings.get('family_tree_zoom'))
        self.family.on_zoom = self._on_zoom
        self._show_zoom_limits()
        self.family.widget_hadjustment().connect('changed', self._fit_notes)
        self.outline = FamilyOutline(self._open_card)
        self._stack.add_named(self.family.widget, 'family')
        self._stack.add_named(self.outline.widget, 'outline')
        self._refresh_family()

    def _refresh_family(self):
        installed = list(getattr(self._pane, '_names', []) or [])
        reading = self.reading_module()
        target = self.family.refresh(installed, reading)
        self.outline.refresh(installed, reading)
        # Scroll only when the Bible being read changes (the Line's rule):
        # a theme switch re-renders too, and must leave the reader be.
        if target is not None and target is not self._scrolled_for:
            self._scrolled_for = target
            if self._scroll_idle:
                GLib.source_remove(self._scroll_idle)

            def _do_scroll(node=target):
                self._scroll_idle = 0
                if self._showing is None and self.family is not None:
                    self.family.scroll_to(node)
                return GLib.SOURCE_REMOVE

            self._scroll_idle = GLib.idle_add(_do_scroll)

    def can_zoom(self):
        """Whether the drawing is what shows, so Ctrl with plus or minus
        sizes it and not the reading text."""
        return self._zoom_box.get_visible() and self.family is not None

    def zoom_step(self, sign):
        self.family.zoom_step(sign)

    def _on_zoom(self, zoom):
        settings.put('family_tree_zoom', zoom)
        self._show_zoom_limits()

    def _show_zoom_limits(self):
        out, into = self._zoom_btns
        out.set_sensitive(self.family.zoom > ZOOM_MIN)
        into.set_sensitive(self.family.zoom < ZOOM_MAX)

    def can_print(self):
        """Whether the poster can be printed now: from the Family drawn,
        where its Print button shows, not from the Line or the list."""
        return self._print_btn.get_visible()

    def build_print(self):
        """The print job for the poster: one page, the Family fitted to it.
        GNOME's dialog offers the paper (A3 or tabloid for a wall) and
        'Print to File' for a PDF to take to a print shop."""
        operation = Gtk.PrintOperation()
        operation.set_job_name(_('The Bible Family Tree'))
        operation.set_n_pages(1)
        operation.set_use_full_page(False)
        operation.set_unit(Gtk.Unit.POINTS)
        family = self.family
        operation.connect(
            'draw-page', lambda _op, ctx, _n: paint_plate(
                family, ctx.get_cairo_context(), ctx.get_width(),
                ctx.get_height()))
        return operation

    def print_poster(self):
        if self.family is None:
            return
        # Printed mid-slide, the Bibles would be caught half-way across.
        if self.family._animation is not None:
            self.family._animation.skip()
        root = self._pane.get_root() if self._pane is not None else None
        try:
            self.build_print().run(Gtk.PrintOperationAction.PRINT_DIALOG,
                                   root)
        except Exception:
            # A refused portal, no printers, a cancelled job: none of them
            # is a reason to take the app down.
            _log.exception('printing the Family failed')
            toast = getattr(self._pane, '_on_toast', None)
            if toast:
                toast(_('Could not print the Family'))

    def _open_card(self, node_id):
        root = self._pane.get_root() if self._pane is not None else None
        if root is not None and hasattr(root, 'show_family_card'):
            root.show_family_card(node_id, self._pane)
