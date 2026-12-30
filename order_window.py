"""The leader's window: the order of service, and what the room sees.

Three columns. The order, with a line to type the next thing into; the slides
of the item picked in it; and the slide on the screen, the one after it, and
the buttons. Everything here is out of the room's sight when there is a second
screen, so this is where messages go too.

The order is saved at every change. A passage presented straight from the
reading page (F5) is shown here the same way, but is no order until something
is added to it.
"""
import datetime
import json
import logging
from functools import partial
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

import content
import hymnal
import layout_menu
import module_labels
import orders
import passage_print
import pulpit
import settings
import slide_items
import slides
import songs
import sword_bridge
import tasks
from a11y import announce, set_accessible_label
from gtk_utils import (clear_children, file_dialog_failed, free_when_closed,
                       release_tree, show_whole_names)
from i18n import _, ngettext
from menu_rows import (fill_on_open, menu_page, menu_popover, menu_row,
                       menu_separator)
from present_mode import screen_name
from present_room import SlideArea, turn
from writing_page import WRITING_FONTS

_log = logging.getLogger('scriptura.order')

_THUMB = 208
#: Slides pictured at once. A long psalm verse by verse has 176, and each is
#: a page of text set and drawn.
_PICTURED = 60


def _button(icon, tip, act):
    btn = Gtk.Button(icon_name=icon, tooltip_text=tip,
                     valign=Gtk.Align.CENTER)
    btn.add_css_class('flat')
    set_accessible_label(btn, tip)
    btn.connect('clicked', lambda _b: act())
    return btn


def _label(text, *css, **props):
    lbl = Gtk.Label(label=text, xalign=0, **props)
    for name in css:
        lbl.add_css_class(name)
    return lbl


class OrderWindow(Adw.Window):
    def __init__(self, control):
        super().__init__(title=_('Presentation'), default_width=1180,
                         default_height=700)
        self.set_size_request(740, 460)
        self._control, self._show = control, control.show
        self.order_id: Any = None
        self._title = ''
        self.items = []             # the order's own, or the page being read
        self._viewed = 0            # the item whose slides are laid out
        self._shown = None          # what the middle column was built from
        self._thumbs = []
        self._gone = []             # (index, item) taken out, for Undo
        self._was: list = []        # the items as last saved
        self._undone: list = []     # what Ctrl+Z took back, for its return
        self._before: list = []     # the items before each change
        self._build_idle = 0
        self._filling = False
        self._shut = False
        self._left_at = None        # the place a change to the order left
        self.pulpit = pulpit.Pulpit(self)

        self._toasts = Adw.ToastOverlay()
        self.set_content(self._toasts)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect('drop', self._on_files_dropped)
        self._toasts.add_controller(drop)
        view = Adw.ToolbarView()
        self._toasts.set_child(view)
        view.add_top_bar(self._build_header())
        self._banner = Adw.Banner(revealed=False)
        view.add_top_bar(self._banner)
        columns = Gtk.Box()
        self._left = self._build_left()
        self._right = self._build_right()
        columns.append(self._left)
        columns.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        columns.append(self._build_middle())
        self._right_rule = Gtk.Separator(
            orientation=Gtk.Orientation.VERTICAL)
        columns.append(self._right_rule)
        columns.append(self._right)
        view.set_content(columns)

        # In a small window the slides at the side give way, never the buttons
        # under them. Only the last of these that fits is in force.
        coming = (self._next_label, self._coming)
        for size, left, hidden in (
                ('max-width: 980sp or max-height: 640sp', 220, ()),
                ('max-height: 540sp', 220, coming),
                # Only large text comes to this one.
                ('max-height: 400sp', 200, (*coming, self._now))):
            small = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(size))
            small.add_setter(self._left, 'width-request', left)
            small.add_setter(self._right, 'width-request', 220)
            for w in hidden:
                small.add_setter(w, 'visible', False)
            self.add_breakpoint(small)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        self._keys = keys
        self._show.watch(self._refresh)
        screens = self.get_display().get_monitors()
        self._screens_handler = (screens, screens.connect(
            'items-changed', lambda *_a: self._refresh()))
        self._clock = GLib.timeout_add_seconds(5, self._tick)
        self.connect('close-request', self._on_close)
        self._refresh()
        self.pulpit.come_back()

    # ── Building ─────────────────────────────────────────────────────────
    def _build_header(self):
        bar = Adw.HeaderBar()
        self._name = Adw.WindowTitle(title=_('Presentation'))
        bar.set_title_widget(self._name)
        orders_btn = Gtk.MenuButton(icon_name='scriptura-open-menu-symbolic',
                                    tooltip_text=_('Orders of service'))
        set_accessible_label(orders_btn, _('Orders of service'))
        fill_on_open(orders_btn, menu_popover(), self._orders_menu)
        self._orders_btn = orders_btn
        bar.pack_start(orders_btn)
        self._live_btn = Gtk.Button()
        self._live_btn.connect('clicked', lambda _b: self._toggle_live())
        bar.pack_end(self._live_btn)
        more = Gtk.MenuButton(icon_name='scriptura-view-more-symbolic',
                              tooltip_text=_('This order'))
        set_accessible_label(more, _('This order'))
        fill_on_open(more, menu_popover(), self._order_menu)
        self._more_btn = more
        bar.pack_end(more)
        look = Gtk.MenuButton(
            icon_name='scriptura-applications-graphics-symbolic',
            tooltip_text=_('How the slides look'))
        set_accessible_label(look, _('How the slides look'))
        fill_on_open(look, Gtk.Popover(), self._look_page)
        self._look_btn = look
        bar.pack_end(look)
        return bar

    def _build_left(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      width_request=290, hexpand=False)
        box.add_css_class('order-side')
        top = Gtk.Box(spacing=6)
        self._entry = Gtk.SearchEntry(
            placeholder_text=_('Verse, hymn or words'), hexpand=True)
        set_accessible_label(self._entry, _('Add a verse, hymn or text'))
        self._entry.set_search_delay(120)
        self._entry.connect('search-changed', lambda _e: self._suggest())
        self._entry.connect('activate', lambda _e: self._take_first())
        self._entry.connect('stop-search', lambda _e: self._leave_entry())
        down = Gtk.EventControllerKey()
        down.connect('key-pressed', self._on_entry_key)
        self._entry.add_controller(down)
        top.append(self._entry)
        plus = Gtk.MenuButton(icon_name='scriptura-plus-symbolic',
                              tooltip_text=_('More to add'))
        set_accessible_label(plus, _('More to add'))
        plus.add_css_class('flat')
        fill_on_open(plus, Gtk.Popover(), self._add_menu)
        self._plus_btn = plus
        top.append(plus)
        box.append(top)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE,
                                 activate_on_single_click=False)
        self._list.add_css_class('navigation-sidebar')
        set_accessible_label(self._list, _('Order of service'))
        self._list.connect('row-selected', self._on_row_selected)
        self._list.connect('row-activated', self._on_row_activated)
        drop = Gtk.DropTarget.new(GObject.TYPE_INT, Gdk.DragAction.MOVE)
        drop.connect('motion', self._on_drag_over)
        drop.connect('leave', lambda _d: self._list.drag_unhighlight_row())
        drop.connect('drop', self._on_drop)
        self._list.add_controller(drop)
        self._found = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._found.add_css_class('navigation-sidebar')
        set_accessible_label(self._found, _('To add'))
        self._found.connect('row-activated',
                            lambda _l, row: self._take(row._items))
        empty = _label(_('Nothing here yet. Type a reference such as '
                         'John 3:16–18, the name of a hymn, or words of '
                         'your own.'), 'dim-label', wrap=True)
        empty.add_css_class('order-empty')
        empty.set_valign(Gtk.Align.START)
        self._side = Gtk.Stack(vexpand=True)
        for name, child in (('order', self._list), ('found', self._found)):
            scroll = Gtk.ScrolledWindow(
                child=child, hscrollbar_policy=Gtk.PolicyType.NEVER)
            self._side.add_named(scroll, name)
        self._side.add_named(empty, 'empty')
        box.append(self._side)
        return box

    def _build_middle(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      hexpand=True)
        box.add_css_class('order-middle')
        self._item_title = _label('', 'title-3', hexpand=True,
                                  ellipsize=Pango.EllipsizeMode.END)
        top = Gtk.Box(spacing=12)
        top.append(self._item_title)
        self._layout_btn = Gtk.MenuButton(
            tooltip_text=_('Layout of these slides'), visible=False,
            child=Adw.ButtonContent(
                icon_name='scriptura-slide-layout-symbolic',
                label=_('Layout')))
        self._layout_btn.add_css_class('flat')
        fill_on_open(self._layout_btn, Gtk.Popover(),
                     lambda: layout_menu.change_page(self))
        top.append(self._layout_btn)
        box.append(top)
        self._flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
            column_spacing=8, row_spacing=8,
            valign=Gtk.Align.START)
        self._flow.set_focusable(False)
        set_accessible_label(self._flow, _('Slides'))
        self._then = _label('', 'dim-label', wrap=True)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        inner.append(self._flow)
        inner.append(self._then)
        self._middle_scroll = Gtk.ScrolledWindow(
            child=inner, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        box.append(self._middle_scroll)
        # What an order can begin with, while there is nothing in it.
        self._start = Adw.Bin(vexpand=True)
        self._start_style = None
        box.append(self._start)
        return box

    def _build_right(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      width_request=300, hexpand=False)
        box.add_css_class('order-side')
        self._now_label = _label('', 'heading')
        self._now = SlideArea(width=180)
        self._next_label = _label(_('Next'), 'heading')
        self._coming = SlideArea(width=180)
        for area in (self._now, self._coming):
            area.add_css_class('slide-frame')
        for w in (self._now_label, self._now, self._next_label, self._coming):
            box.append(w)
        row = Gtk.Box(spacing=6, margin_top=8)
        back = _button('scriptura-go-previous-symbolic', _('Previous slide'),
                       lambda: self._press(self._show.prev))
        back.remove_css_class('flat')
        row.append(back)
        # The one button pressed all through a service.
        self._next_btn = Gtk.Button(label=_('Next'), hexpand=True)
        self._next_btn.add_css_class('order-next')
        self._next_btn.connect('clicked', lambda _b: self._show.next())
        self._next_btn.set_tooltip_text(_('Next slide'))
        row.append(self._next_btn)
        box.append(row)
        row = Gtk.Box(spacing=6, homogeneous=True)
        self._blank_btn = Gtk.ToggleButton(label=_('Black'))
        self._blank_btn.set_tooltip_text(_('Black screen (B)'))
        self._blank_btn.connect('toggled', self._on_blank)
        row.append(self._blank_btn)
        self._wait_btn = Gtk.ToggleButton()
        self._wait_btn.connect('toggled', self._on_wait)
        row.append(self._wait_btn)
        box.append(row)
        self._verse_btn = Gtk.Button()
        self._verse_btn.connect(
            'clicked', lambda _b: self._press(self._show.next_verse))
        box.append(self._verse_btn)
        self._note = _label('', wrap=True, valign=Gtk.Align.START)
        # A long one scrolls: it would push the window past a small screen.
        self._note_box = Gtk.ScrolledWindow(
            child=self._note, hscrollbar_policy=Gtk.PolicyType.NEVER,
            vexpand=True)
        self._note_box.add_css_class('order-note')
        box.append(self._note_box)
        # Always in the same corner, to be found at a glance.
        self._time = _label('', 'title-2', 'numeric')
        self._since = _label('', 'caption', 'dim-label', 'numeric', wrap=True,
                             hexpand=True)
        self._clock_row = Gtk.Box(spacing=10, valign=Gtk.Align.END)
        self._clock_row.append(self._time)
        self._clock_row.append(self._since)
        box.append(self._clock_row)
        return box

    # ── Which order ──────────────────────────────────────────────────────
    def show_order(self, order_id, stay=False):
        """Open an order; `stay` when it is this one with something added."""
        order = orders.get(order_id)
        self._show.roll = None
        self.order_id = order['id'] if order else None
        self._title = order['title'] if order else ''
        if stay:
            # Items that were here keep their slides and the screen its place.
            new = order['items'] if order else []
            old = list(self.items)
            self.items = [old[i] if i < len(old) and old[i] == item else item
                          for i, item in enumerate(new)]
        else:
            self.items = order['items'] if order else []
            self._viewed = 0
        if order:
            settings.put('present_order', order['id'])
        if stay:
            self._remember()
        else:
            self._gone, self._before, self._undone = [], [], []
            self._was = list(self.items)
        self._fill()
        self._show.set_items(self.items, hold=stay and self._control.live)
        if not stay:
            self._show.go(0, 0)

    def _show_reading(self, item):
        """The page being read, which is no order."""
        self.order_id, self._title = None, ''
        self.items, self._viewed, self._gone = [item], 0, []
        self._before, self._undone, self._was = [], [], [item]
        self._fill()

    def _remember(self):
        """Keep the items as they were before this change, for Ctrl+Z."""
        if self.items != self._was:     # not a dialog saved as it was
            self._before.append(self._was)
            self._undone = []
        self._was = list(self.items)

    def _undo(self):
        self._go_back(self._before, self._undone)

    def _redo(self):
        self._go_back(self._undone, self._before)

    def _go_back(self, taken, kept):
        if not taken:
            return
        now, then = self.items, taken.pop()
        kept.append(list(now))
        differ = [i for i, (a, b) in enumerate(zip(now, then)) if a is not b]
        self.items = list(then)
        if differ:
            self._viewed = differ[0]
        at = self._show.item
        if (at in differ and len(now) == len(then)
                and not any(i is now[at] for i in then)
                and not any(i is then[at] for i in now)):
            self._swap_on_screen(at, then[at])  # changed, not moved
        self._was = list(self.items)
        self._commit(remember=False)

    def _commit(self, remember=True):
        """Save the order as it stands, making one of a first item."""
        self._show.roll = None
        if remember:
            self._remember()
        if self.order_id is None:
            self._title = self._title or slide_items.next_sunday()
            self.order_id = orders.create(self._title, self.items)
            settings.put('present_order', self.order_id)
        else:
            orders.save(self.order_id, self._title, self.items)
        self._fill()
        self._saving = True
        self._show.set_items(self.items, hold=self._control.live)
        self._saving = False
        if not self._control.live:
            if self._show.item != self._viewed:
                self._show.go(self._viewed, 0)
            self._left_at = self._show.item, self._show.page

    # ── Adding ───────────────────────────────────────────────────────────
    def focus_entry(self):
        self._entry.grab_focus()

    def _suggest(self):
        text = self._entry.get_text()
        clear_children(self._found)
        if not text.strip():
            self._side.set_visible_child_name(
                'order' if self.items else 'empty')
            return
        module, second = self._control.bibles()
        found = slide_items.passages(text, module, second,
                                     self._control.find_book)
        if found.items:
            under = (' · '.join(slide_items.title(p) for p in found.items)
                     if found.name
                     else slide_items.detail(found.items[0], None))
            if found.missing:
                under = _('{bible} isn’t here. This is {other}.').format(
                    bible=found.missing, other=slide_items.abbreviation(
                        found.items[0]['module']))
            self._offer(found.items, under, found.name)
        kept = {orders.song_key(i['title']) for i in orders.songs()}
        for item in slide_items.suggest(text, self._control.today_collect()):
            own = item['kind'] == 'text' and item['words'] == text.strip()
            row = self._offer(
                [item], _('As your own words') if own
                else _('In the order only, with no slide')
                if item['kind'] == 'cue'
                else item.get('credit') or slide_items.detail(item, None))
            if item['kind'] == 'song' and orders.song_key(
                    item['title']) in kept:
                forget = _button('scriptura-user-trash-symbolic',
                                 _('Forget this song'),
                                 lambda item=item: self._forget(item))
                forget.add_css_class('order-row-more')
                row.get_child().append(forget)
        self._side.set_visible_child_name('found')

    def _offer(self, items, under, name=''):
        row = Gtk.ListBoxRow()
        row._items = items
        row.set_child(self._row_face(items[0], under, name=name))
        self._found.append(row)
        return row

    def _forget(self, song):
        """Leave a song out of those found by name. Orders keep theirs."""
        orders.forget_song(song['title'])
        self._suggest()
        toast = Adw.Toast(title=_('Forgot {what}').format(
            what=song['title']), use_markup=False, button_label=_('Undo'),
            timeout=6)

        def back(_toast):
            orders.keep_song(song)
            self._suggest()
        toast.connect('button-clicked', back)
        self._toasts.add_toast(toast)

    def _on_entry_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Down:
            first = self._found.get_row_at_index(0)
            if self._side.get_visible_child_name() == 'found' and first:
                first.grab_focus()
                return True
        return False

    def _take_first(self):
        # Enter may come before the pause that fills the list.
        self._suggest()
        first = self._found.get_row_at_index(0)
        if first is not None:
            self._take(first._items)

    def _take(self, items):
        self._clear_entry()
        self._add(items)
        self._entry.grab_focus()

    def _leave_entry(self):
        """Esc: out of the line, so the keys turn the slides again."""
        self._clear_entry()
        self.rest_keys()

    def rest_keys(self):
        """Put the keyboard where every key turns the slides."""
        self._next_btn.grab_focus()

    def _clear_entry(self):
        self._entry.set_text('')
        self._suggest()

    def _add(self, items, go=False):
        """At the end; while presenting, after what is on the screen, where
        the next step finds it. `go` shows it at once."""
        at = len(self.items)
        if self._control.live and self._show.items:
            # A slide whose item is gone has its place before what comes next.
            at = min(self._show.item + (not self._show.held
                                        or self._show.page >= 0), at)
        self.items[at:at] = items
        self._viewed = at
        self._commit()
        announce(self, _('Added {what}').format(
            what=slide_items.title(items[0]) if len(items) == 1
            else ngettext('{n} item', '{n} items',
                          len(items)).format(n=len(items))))
        if go:
            self._show.go(at, 0)

    def _add_menu(self, start=False):
        creeds: list[tuple[str, Any]] = [
            (slide_items.title(item), partial(self._add, [item]))
            for item in ({'kind': 'creed', 'creed': c} for c in (
                'apostles', 'nicene', 'chalcedon', 'athanasian'))]
        creeds.append((_('A question of the Catechism…'),
                       lambda: self._begin_typing(_('Question') + ' ')))
        others: list[tuple[str, Any]] = [
            (_('Words of your own…'), lambda: self._edit_text(None)),
            (_('A song…'), lambda: self._edit_song(None)),
            (_('Picture files…'), self._choose_pictures),
            (_('A creed'), creeds),
            (_('A line with no slide…'), lambda: self._edit_cue(None)),
            (_('A countdown…'), lambda: self._edit_countdown(None))]
        key = self._control.today_collect()
        import collects
        if key and collects.collect_for(key):
            others.append((_('The day’s collect'), lambda: self._add(
                [{'kind': 'collect', 'key': key, 'lang': 'en'}])))
        for text, found in (
                (_('The day’s readings'), self._control.readings()),
                (_('Sunday’s readings'), self._control.readings(sunday=True))):
            if found:
                others.append((text, partial(self._add, found)))
        return layout_menu.add_page(self, others, start)

    def _begin_typing(self, text):
        self._entry.grab_focus()
        self._entry.set_text(text)
        self._entry.set_position(-1)

    def _choose_pictures(self):
        dialog = Gtk.FileDialog(title=_('Choose pictures'))
        dialog.set_filters(self._picture_filter())
        dialog.open_multiple(self, None, self._on_pictures)

    def _picture_filter(self):
        images = Gtk.FileFilter(name=_('Pictures'))
        images.add_mime_type('image/*')
        found = Gio.ListStore.new(Gtk.FileFilter)
        found.append(images)
        return found

    def _on_pictures(self, dialog, result):
        try:
            files = list(dialog.open_multiple_finish(result))
        except GLib.Error as err:
            if file_dialog_failed(err):
                self._say(_('Could not open that picture'))
            return
        self.add_picture_files([f.get_path() for f in files])

    def _on_files_dropped(self, _drop, files, _x, _y):
        self.add_picture_files([f.get_path() for f in files.get_files()])
        return True

    def add_picture_files(self, files):
        """Copy pictures into the app's folder and add them, in the order they
        came. Off the main thread: a photograph takes half a second."""
        def work(_task):
            made = []
            for path in files:
                try:
                    if path is None:        # not a file on this computer
                        raise OSError('no path')
                    made.append((path, orders.keep_picture(path)))
                except (GLib.Error, OSError):
                    _log.exception('picture not kept')
            return made

        def add(made):
            if self._shut:
                return
            if made:
                self._add([{
                    'kind': 'picture', 'source': 'file', 'image': name,
                    'title': GLib.path_get_basename(path).rsplit('.', 1)[0],
                    'caption': '', 'credit': ''} for path, name in made])
            bad = len(files) - len(made)
            if bad:
                self._say(ngettext('{n} file could not be opened as a picture',
                                   '{n} files could not be opened as pictures',
                                   bad).format(n=bad))
        # Its own key each time: a second drop does not cancel the first.
        tasks.submit(f'order-pictures:{id(files)}', work, add,
                     lambda _exc: add([]))

    # ── The order's rows ─────────────────────────────────────────────────
    def _row_face(self, item, under, name=''):
        box = Gtk.Box(spacing=12)
        box.append(Gtk.Image.new_from_icon_name(
            slide_items.ICONS[item['kind']]))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                        valign=Gtk.Align.CENTER)
        words.append(_label(name or slide_items.title(item),
                            ellipsize=Pango.EllipsizeMode.END))
        sub = _label(under, 'caption', 'dim-label',
                     ellipsize=Pango.EllipsizeMode.END)
        words.append(sub)
        box.append(words)
        box._under = sub
        return box

    def _fill(self):
        """Draw the order's rows again."""
        self._filling = True
        self._list.remove_all()
        for i, item in enumerate(self.items):
            row = Gtk.ListBoxRow()
            face = self._row_face(item, slide_items.detail(item, None))
            more = _button('scriptura-view-more-horizontal-symbolic',
                           _('Change {what}').format(
                               what=slide_items.title(item)), lambda: None)
            # No handler holds its own row: GTK would keep every row drawn.
            more.connect('clicked', lambda b: self._row_menu(
                b.get_ancestor(Gtk.ListBoxRow), b))
            more.add_css_class('order-row-more')
            face.append(more)
            row.set_child(face)
            row._face = face
            if item.get('skip'):
                row.add_css_class('order-skipped')
            row.set_tooltip_text(item.get('note'))
            drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
            drag.connect('prepare', self._on_drag_prepare)
            row.add_controller(drag)
            click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            click.connect('pressed', lambda g, _n, _x, _y: self._row_menu(
                g.get_widget(), g.get_widget()._face.get_last_child()))
            row.add_controller(click)
            self._list.append(row)
        self._viewed = max(0, min(self._viewed, len(self.items) - 1))
        self._list.select_row(self._list.get_row_at_index(self._viewed))
        self._filling = False
        if self._side.get_visible_child_name() != 'found':
            self._side.set_visible_child_name(
                'order' if self.items else 'empty')

    def _on_row_selected(self, _list, row):
        if self._filling or row is None:
            return
        self._viewed = row.get_index()
        if not self._control.live:
            self._show.go(self._viewed, 0)
        else:
            self._refresh()

    def _on_row_activated(self, _list, row):
        """A double click: show it. One click only looks, so that a slip does
        not change the screen."""
        self._go_to(row.get_index())

    def _go_to(self, at):
        """Show an item, if it has a slide: the room is not shown a blank for
        a prayer."""
        if self._show.built(at).slides:
            self._show.go(at, 0)

    # ── Moving ───────────────────────────────────────────────────────────
    def _on_drag_prepare(self, source, x, y):
        row = source.get_widget()
        source.set_icon(Gtk.WidgetPaintable.new(row), int(x), int(y))
        value = GObject.Value(GObject.TYPE_INT, row.get_index())
        return Gdk.ContentProvider.new_for_value(value)

    def _on_drag_over(self, _drop, _x, y):
        row = self._list.get_row_at_y(int(y))
        if row is not None:
            self._list.drag_highlight_row(row)
        return Gdk.DragAction.MOVE

    def _on_drop(self, _drop, value, _x, y):
        self._list.drag_unhighlight_row()
        row = self._list.get_row_at_y(int(y))
        self._move(value, row.get_index() if row else len(self.items) - 1)
        return True

    def _move(self, at, to):
        to = max(0, min(to, len(self.items) - 1))
        if not 0 <= at < len(self.items) or at == to:
            return
        self.items.insert(to, self.items.pop(at))
        self._viewed = to
        self._commit()
        row = self._list.get_row_at_index(to)
        row.grab_focus()
        announce(self, _('{what}, number {n} of {all}').format(
            what=slide_items.title(self.items[to]), n=to + 1,
            all=len(self.items)))

    def _remove(self, at):
        item = self.items.pop(at)
        self._gone.append((at, item))
        self._viewed = at
        self._commit()
        toast = Adw.Toast(title=_('Removed {what}').format(
            what=slide_items.title(item)), use_markup=False,
            button_label=_('Undo'), timeout=6)
        toast.connect('button-clicked', lambda _t: self._put_back(item))
        self._toasts.add_toast(toast)

    def _put_back(self, item):
        at = next((i for i, gone in self._gone if gone is item), None)
        if at is None or any(i is item for i in self.items):
            return                  # another order is open, or Ctrl+Z was first
        self._gone = [g for g in self._gone if g[1] is not item]
        self.items.insert(min(at, len(self.items)), item)
        self._viewed = at
        self._commit()

    def _change(self, at, *new):
        """Put an edited item in the place of the old; more than one when a
        passage now runs over a chapter's end."""
        if len(new) == 1:
            self._swap_on_screen(at, new[0])
        self.items[at:at + 1] = new
        self._viewed = at
        self._commit()

    def _change_several(self, changed):
        """Edited items by their places, as one change."""
        for at, item in changed.items():
            self._swap_on_screen(at, item)
            self.items[at] = item
        self._commit()

    def _swap_on_screen(self, at, item):
        """An item on the screen changed: the screen keeps its place."""
        show = self._show
        # One skipped now has no slide: the one it had stays, as if taken out.
        if (show.item == at and show.items and not show.held
                and not (item.get('skip') and self._control.live)):
            page = show.page
            show.items[at] = item
            show._built[at] = None
            show.page = page

    def _with(self, at, **said):
        """The item with something said of it, or no longer: 0, '' and False
        take it away."""
        item = {**self.items[at], **said}
        self._change(at, {k: v for k, v in item.items()
                          if v or k not in said})

    def _row_menu(self, row, anchor):
        at = row.get_index()
        item = self.items[at]
        pop = menu_popover()
        pop.set_parent(anchor)
        free_when_closed(pop)
        page = menu_page()

        def add(icon, text, act, on=None):
            r = menu_row(icon, text, checked=on)
            r.connect('clicked', lambda _b: (pop.popdown(), act()))
            page.append(r)
            return r
        edit = {'bible': self._edit_passage, 'hymn': self._edit_hymn,
                'text': self._edit_text, 'picture': self._edit_picture,
                'song': self._edit_song, 'cue': self._edit_cue,
                'countdown': self._edit_countdown}.get(item['kind'])
        if edit:
            add('scriptura-document-edit-symbolic', _('Edit…'),
                lambda: edit(at))
        if item['kind'] == 'bible':
            add('scriptura-view-paged-symbolic', _('One verse on a slide'),
                lambda: self._change(at, {**item, 'one': not item['one']}),
                on=item['one'])
        add('scriptura-margin-notes-symbolic', _('Note for the leader…'),
            lambda: self._edit_note(at))
        if item['kind'] not in ('cue', 'countdown'):
            add('scriptura-document-open-recent-symbolic',
                _('Move on by itself…'), lambda: self._edit_every(at),
                on=True if item.get('every') else None)
        add('scriptura-go-next-symbolic', _('Skip this time'),
            lambda: self._with(at, skip=not item.get('skip')),
            on=bool(item.get('skip')))
        add('scriptura-edit-copy-symbolic', _('Show again later'),
            lambda: self._again(item))
        if at:
            add('scriptura-go-up-symbolic', _('Move up'),
                lambda: self._move(at, at - 1))
        if at < len(self.items) - 1:
            add('scriptura-go-down-symbolic', _('Move down'),
                lambda: self._move(at, at + 1))
        page.append(menu_separator())
        add('scriptura-user-trash-symbolic', _('Remove'),
            lambda: self._remove(at))
        pop.set_child(page)
        pop.popup()

    def _again(self, item):
        self.items.append(dict(item))
        self._commit()

    # ── Editing ──────────────────────────────────────────────────────────
    def _dialog(self, title, body, done, verb, first, wide=460):
        """A small dialog with one page and one button, ready to type in
        `first`. `done()` returns False to keep it open."""
        dialog = Adw.Dialog(title=title, content_width=wide)
        bar = Adw.HeaderBar(show_start_title_buttons=False,
                            show_end_title_buttons=False)
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda _b: dialog.close())
        bar.pack_start(cancel)
        ok = Gtk.Button(label=verb)
        ok.add_css_class('suggested-action')
        ok.connect('clicked', lambda _b: (done() is not False
                                          and dialog.close()))
        bar.pack_end(ok)
        view = Adw.ToolbarView()
        view.add_top_bar(bar)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class('order-dialog')
        for w in body:
            box.append(w)
        view.set_content(Gtk.ScrolledWindow(
            child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True))
        dialog.set_child(view)
        dialog.set_default_widget(ok)       # Enter in a line saves
        # Some frames after it opens a dialog gives the focus to the first
        # thing that takes it, which would be Cancel: the bar waits its turn.
        bar.set_can_focus(False)
        focus = Gtk.EventControllerFocus()

        def ready():
            bar.set_can_focus(True)
            first.grab_focus()
            return GLib.SOURCE_REMOVE

        def on_enter(controller):
            box.remove_controller(controller)
            # Ahead of drawing, or the first letters go to another line.
            GLib.idle_add(ready, priority=GLib.PRIORITY_HIGH)
        focus.connect('enter', on_enter)
        box.add_controller(focus)

        def let_go():
            # What its buttons do would keep this window in memory.
            GObject.signal_handlers_destroy(ok)
            GObject.signal_handlers_destroy(cancel)
            return GLib.SOURCE_REMOVE
        dialog.connect('closed', lambda _d: GLib.idle_add(let_go))
        dialog.present(self)
        return dialog

    def _words_box(self, text, tall=220):
        """A place to write several lines: (its frame, the text view)."""
        words = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=10, bottom_margin=10,
            left_margin=12, right_margin=12, accepts_tab=False)
        words.add_css_class('order-words')
        words.get_buffer().set_text(text)
        frame = Gtk.ScrolledWindow(child=words, min_content_height=tall)
        frame.add_css_class('card')
        return frame, words

    def _marks(self, words):
        """Bold, a heading and a point of a list, for the words chosen."""
        def bold():
            buf = words.get_buffer()
            chosen = buf.get_selection_bounds()
            text = buf.get_text(*chosen, True) if chosen else ''
            buf.begin_user_action()
            if chosen:
                buf.delete(*chosen)
            # A bold stretch ends with its line, and starts after the sign
            # of a heading or a point.
            buf.insert_at_cursor('\n'.join(
                slide_items.embolden(line) if chosen else '****'
                for line in text.split('\n')))
            buf.end_user_action()
            if not chosen:
                at = buf.get_iter_at_mark(buf.get_insert())
                at.backward_chars(2)
                buf.place_cursor(at)
            words.grab_focus()

        def begin(sign):
            buf = words.get_buffer()
            chosen = buf.get_selection_bounds() or (
                buf.get_iter_at_mark(buf.get_insert()),) * 2
            first, last = (i.get_line() for i in chosen)
            buf.begin_user_action()
            for n in range(first, last + 1):
                start = buf.get_iter_at_line(n)[1]
                end = start.copy()
                if not end.ends_line():
                    end.forward_to_line_end()
                line = buf.get_text(start, end, True)
                if not line.strip() and first != last:
                    continue
                buf.delete(start, end)
                buf.insert(buf.get_iter_at_line(n)[1],
                           slide_items.begun(line, sign))
            buf.end_user_action()
            words.grab_focus()
        row = Gtk.Box(spacing=6)
        row.append(_label(_('Words on the screen'), 'heading', hexpand=True))
        for icon, tip, act in (
                ('scriptura-format-text-bold-symbolic', _('Bold (Ctrl+B)'),
                 bold),
                ('scriptura-format-text-heading-symbolic', _('Heading'),
                 lambda: begin('# ')),
                ('scriptura-view-list-bullet-symbolic', _('Point of a list'),
                 lambda: begin('- '))):
            row.append(_button(icon, tip, act))
        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string('<Control>b'),
            Gtk.CallbackAction.new(lambda *_a: bold() or True)))
        words.add_controller(keys)
        return row

    def _keep(self, at, item):
        """Add a new item, or put an edited one back with what was said of
        it: its note, that it is skipped, that it moves on by itself."""
        if at is None:
            self._add([item])
        else:
            old = self.items[at]
            self._change(at, {**item, **{k: old[k] for k in orders.SAID
                                         if k in old}})

    def _edit_text(self, at):
        old = self.items[at] if at is not None else {'title': '', 'words': ''}
        if at is not None and layout_menu.fits_form(old):
            return layout_menu.edit(self, at, old)
        group = Adw.PreferencesGroup()
        name = Adw.EntryRow(title=_('Name in the order'), activates_default=True)
        name.set_text(old['title'])
        group.add(name)
        frame, words = self._words_box(old['words'])
        set_accessible_label(words, _('Words on the screen'))

        def done():
            buf = words.get_buffer()
            text = buf.get_text(*buf.get_bounds(), True).strip()
            title = name.get_text().strip()
            if not text and not title:
                words.grab_focus()
                return False
            if songs.looks_like(text):
                self._keep_song(at, songs.read(text, title))
            else:
                self._keep(at, slide_items.text_item(text, title))
            return True
        return self._dialog(
            _('Words of your own'),
            [group, self._marks(words), frame,
             _label(_('A blank line starts a new slide.'), 'caption',
                    'dim-label')], done,
            _('Add') if at is None else _('Save'), words)

    def _keep_song(self, at, song):
        if song.licence and not settings.get('song_licence'):
            settings.put('song_licence', song.licence)
        item = songs.item(song)
        orders.keep_song(item)
        self._keep(at, item)

    def _edit_song(self, at):
        old = self.items[at] if at is not None else {
            'title': '', 'words': '', 'order': '', 'credit': ''}
        group = Adw.PreferencesGroup()
        rows = {}
        for key, label in (('title', _('Name of the song')),
                           ('order', _('Order sung')),
                           ('credit', _('Who wrote it, and the copyright')),
                           ('licence',
                            _('Your church’s CCLI licence number'))):
            rows[key] = Adw.EntryRow(title=label, activates_default=True)
            rows[key].set_text(old[key] if key in old
                               else settings.get('song_licence') or '')
            if key != 'title':
                group.add(rows[key])
        rows['order'].connect('changed', lambda r: r.remove_css_class('error'))
        first = Adw.PreferencesGroup()
        first.add(rows['title'])
        frame, words = self._words_box(old['words'], 260)
        set_accessible_label(words, _('Words of the song'))
        known = _label('', 'caption', 'dim-label', wrap=True)
        buf = words.get_buffer()

        def text():
            return buf.get_text(*buf.get_bounds(), True).strip()

        def name_parts(*_a):
            parts = songs.parts(text())
            known.set_label(
                _('Paste the whole song. “Verse 1” or “Chorus” on a line by '
                  'itself names a part, and is not shown.') if not parts else
                _('Parts: {list}').format(list=' · '.join(
                    f'{p.key} {p.name}' if p.name and p.name != p.key
                    else p.key for p in parts)))

        def sort_out(song):
            """Put each thing the song said in its own line."""
            buf.set_text(song.words)
            for key in ('title', 'order', 'credit', 'licence'):
                said = getattr(song, key)
                if said:
                    rows[key].set_text(said)
        buf.connect('changed', name_parts)
        buf.connect('paste-done', lambda *_a: sort_out(
            songs.read(text(), rows['title'].get_text())))
        name_parts()

        def done():
            if not text():
                words.grab_focus()
                return False
            song = songs.read(text(), rows['title'].get_text())
            if song.words != text():        # typed, not pasted
                sort_out(song)
            order = rows['order'].get_text().strip()
            if songs.order_of(order, songs.parts(song.words)) is None:
                rows['order'].add_css_class('error')
                rows['order'].grab_focus()
                return False
            settings.put('song_licence', rows['licence'].get_text().strip())
            self._keep_song(at, song._replace(
                title=rows['title'].get_text().strip() or song.title,
                order=order, credit=rows['credit'].get_text().strip()))
            return True
        return self._dialog(
            _('A song'), [first, _label(_('Words of the song'), 'heading'),
                          frame, known, group], done,
            _('Add') if at is None else _('Save'),
            words if at is None else rows['title'])

    def _edit_cue(self, at):
        row = Adw.EntryRow(title=_('Name in the order'), activates_default=True)
        row.set_text(self.items[at]['title'] if at is not None else '')
        group = Adw.PreferencesGroup(description=_(
            'Such as a prayer or the offering: in the order and on paper, '
            'with nothing on the screen.'))
        group.add(row)

        def done():
            name = ' '.join(row.get_text().split())
            if not name:
                return False
            self._keep(at, {'kind': 'cue', 'title': name})
            return True
        return self._dialog(_('A line with no slide'), [group], done,
                            _('Add') if at is None else _('Save'), row)

    def _edit_countdown(self, at):
        now = datetime.datetime.now()
        soon = now + datetime.timedelta(minutes=30 - now.minute % 30)
        old = self.items[at] if at is not None else {
            'to': f'{soon:%H:%M}', 'words': _('We begin in')}
        group = Adw.PreferencesGroup()
        time = Adw.EntryRow(title=_('Until, such as 10:30'),
                            activates_default=True)
        time.set_text(old['to'])
        time.connect('changed', lambda r: r.remove_css_class('error'))
        words = Adw.EntryRow(title=_('Words over it'), activates_default=True)
        words.set_text(old['words'])
        group.add(time)
        group.add(words)

        def done():
            item = orders.clean({
                'kind': 'countdown', 'words': words.get_text().strip(),
                'to': time.get_text().strip().replace('.', ':')})
            if item is None:
                time.add_css_class('error')
                time.grab_focus()
                return False
            self._keep(at, item)
            return True
        return self._dialog(_('A countdown'), [group], done,
                            _('Add') if at is None else _('Save'), time)

    def _edit_note(self, at):
        frame, words = self._words_box(self.items[at].get('note', ''), 120)
        set_accessible_label(words, _('Note for the leader'))
        body = [frame, _label(
            _('Shown in this window, on a connected phone and in the '
              'printed order.'), 'caption', 'dim-label', wrap=True)]
        boxes = {'note': words}
        if self.items[at].get('sermon'):
            more, preached = self._words_box(self.items[at]['sermon'], 200)
            name = _('Words of the sermon')
            set_accessible_label(preached, name)
            body += [_label(name, 'heading'), more]
            boxes['sermon'] = preached

        def done():
            self._with(at, **{
                what: box.get_buffer().get_text(
                    *box.get_buffer().get_bounds(), True).strip()
                for what, box in boxes.items()})
        return self._dialog(_('Note for the leader'), body, done, _('Save'),
                            words)

    def _edit_every(self, at):
        item = self.items[at]
        group = Adw.PreferencesGroup(description=_(
            'Slides that move on by themselves go round until you press '
            'Next. Those side by side in the order go round together.'))
        every = Adw.SpinRow.new_with_range(0, orders.MOST_SECONDS, 1)
        every.set_title(_('Seconds on each slide'))
        every.set_subtitle(_('0 waits for you'))
        every.set_value(item.get('every', 8))
        group.add(every)
        # A row of announcements is as many pictures, each an item.
        first = last = at
        while first and self.items[first - 1]['kind'] == 'picture':
            first -= 1
        while (last + 1 < len(self.items)
               and self.items[last + 1]['kind'] == 'picture'):
            last += 1
        beside = Adw.SwitchRow(title=_('The pictures beside it too'),
                               active=True)
        if item['kind'] == 'picture' and last > first:
            group.add(beside)
        else:
            beside.set_active(False)

        def done():
            seconds = int(every.get_value())
            which = (range(first, last + 1) if beside.get_active() else [at])
            if len(which) == 1:
                self._with(at, every=seconds)
                return
            for i in which:
                new = {k: v for k, v in self.items[i].items() if k != 'every'}
                if seconds:
                    new['every'] = seconds
                self._swap_on_screen(i, new)
                self.items[i] = new
            self._commit()
        return self._dialog(_('Move on by itself'), [group], done, _('Save'),
                            every)

    def _bible_rows(self, group, none, module, second):
        """Two rows to choose Bibles in, under `none` where neither need be
        chosen; returns what answers (first, second) as they stand, None for
        `none`."""
        names = content.text_bible_names()
        # One that is not on this computer stays named until another is chosen.
        for name in (module, second):
            if name and name not in names:
                names = [name, *names]
        shown = [module_labels.display_name(n) for n in names]
        lead: list[str | None] = [None] if none else []
        firsts = [*lead, *names]
        seconds = [*lead, '', *names]
        first = Adw.ComboRow(
            title=_('Bible'), enable_search=True,
            model=Gtk.StringList.new([*([none] if none else []), *shown]))
        other = Adw.ComboRow(
            title=_('Second Bible'), enable_search=True,
            model=Gtk.StringList.new([*([none] if none else []), _('None'),
                                      *shown]))
        for row in (first, other):
            row.set_expression(Gtk.PropertyExpression.new(
                Gtk.StringObject, None, 'string'))
            row.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
            show_whole_names(row)
            group.add(row)
        first.set_selected(firsts.index(module))
        other.set_selected(seconds.index(second))
        return lambda: (firsts[first.get_selected()],
                        seconds[other.get_selected()])

    def _edit_bibles(self):
        """One Bible, or a second, for every passage of the order."""
        group = Adw.PreferencesGroup(description=_(
            'For every passage in this order. One a Bible does not have '
            'stays as it is.'))
        chosen = self._bible_rows(group, _('As they are'), None, None)

        def done():
            module, second = chosen()
            left = 0
            for i, old in enumerate(self.items):
                if old['kind'] != 'bible':
                    continue
                new = dict(old)
                if module is not None:
                    new['module'] = module
                if second is not None:
                    new['second'] = second
                if new['second'] == new['module']:
                    new['second'] = ''
                if second and new.get('layout') != 'over':
                    new.pop('layout', None)     # one for a single Bible
                if any(m and not sword_bridge.module_has_book(m, old['book'])
                       for m in (new['module'], new['second'])):
                    left += 1
                elif new != old:
                    self._swap_on_screen(i, new)
                    self.items[i] = new
            self._commit()
            if left:
                self._say(ngettext('{n} passage stays as it was',
                                   '{n} passages stay as they were',
                                   left).format(n=left))
        return self._dialog(_('Bibles for every passage'), [group], done,
                            _('Save'), group)

    def _edit_passage(self, at):
        old = self.items[at]
        group = Adw.PreferencesGroup()
        ref = Adw.EntryRow(title=_('Passage'), activates_default=True)
        ref.set_text(slide_items.title(old))
        ref.connect('changed', lambda r: r.remove_css_class('error'))
        group.add(ref)
        chosen = self._bible_rows(group, '', old['module'], old['second'])
        one = Adw.SwitchRow(title=_('One verse on a slide'),
                            active=old['one'])
        group.add(one)
        point = None
        if old.get('layout') == 'point':
            point = Adw.EntryRow(title=_('Point'), activates_default=True,
                                 max_length=orders.LONGEST_POINT)
            point.set_text(old.get('point', ''))
            group.add(point)

        def done():
            module, other = chosen()
            other = other if other != module else ''
            found = slide_items.passages(ref.get_text(), module, other,
                                         self._control.find_book)
            new = found.items
            if not new and ref.get_text() == slide_items.title(old):
                new = [slide_items.bible_item(
                    module, old['book'], old['chapter'], old['verses'], other)]
            if not new or found.missing:
                ref.add_css_class('error')
                ref.grab_focus()
                return False
            kept = {k: old[k] for k in (*orders.SAID, *orders.WITH_IT)
                    if k in old}
            if point is not None and point.get_text().strip():
                kept['point'] = point.get_text().strip()
            if other and other != old['second'] and kept.get(
                    'layout') != 'over':
                kept.pop('layout', None)    # one that shows a single Bible
            for item in new:
                item['one'] = one.get_active()
                item.update(kept)
            self._change(at, *new)
            return True
        return self._dialog(_('Passage'), [group], done, _('Save'), ref)

    def _edit_hymn(self, at):
        old = self.items[at]
        hymn = hymnal.by_id(old['hymn'])
        if hymn is None:
            return None
        group = Adw.PreferencesGroup(
            title=_('Verses to sing'),
            description=_('In this service only. The Hymnal keeps them all.'))
        checks = []
        sung = old['stanzas'] or list(range(len(hymn['stanzas'])))
        for i, stanza in enumerate(hymn['stanzas']):
            row = Adw.ActionRow(title=f'{i + 1}. {stanza[0].strip()}',
                                use_markup=False)
            check = Gtk.CheckButton(active=i in sung,
                                    valign=Gtk.Align.CENTER)
            row.add_prefix(check)
            row.set_activatable_widget(check)
            checks.append(check)
            group.add(row)
        order = Adw.EntryRow(title=_('Or type their order: 1, 3, 2, 1'),
                             activates_default=True)
        plain = sorted(sung) == sung and len(set(sung)) == len(sung)
        order.set_text('' if plain else ', '.join(str(i + 1) for i in sung))
        order.connect('changed', lambda r: r.remove_css_class('error'))
        typed = Adw.PreferencesGroup()
        typed.add(order)

        def done():
            said = order.get_text().replace(',', ' ').split()
            count = len(hymn['stanzas'])
            if said:
                if not all(s.isdecimal() and 1 <= int(s) <= count
                           for s in said):
                    order.add_css_class('error')
                    return False
                chosen = [int(s) - 1 for s in said]
            else:
                chosen = [i for i, c in enumerate(checks) if c.get_active()]
                if not chosen:
                    return False
            if chosen == list(range(count)):
                chosen = []
            self._change(at, {**old, 'stanzas': chosen})
            return True
        return self._dialog(hymn['title'], [group, typed], done, _('Save'),
                            checks[0])

    def _edit_picture(self, at):
        old = self.items[at]
        if layout_menu.fits_form(old):
            return layout_menu.edit(self, at, old)
        group = Adw.PreferencesGroup()
        rows = {}
        for key, text in (('title', _('Name in the order')),
                          ('caption', _('Caption under the picture')),
                          ('credit', _('Credit'))):
            rows[key] = Adw.EntryRow(title=text, activates_default=True)
            rows[key].set_text(old[key])
            group.add(rows[key])

        def done():
            self._change(at, {**old, **{
                k: r.get_text().strip() for k, r in rows.items()}})
        return self._dialog(_('Picture'), [group], done, _('Save'),
                            rows['title'])

    # ── Menus ────────────────────────────────────────────────────────────
    def _orders_menu(self):
        page = menu_page()
        pop = self._orders_btn.get_popover()

        def row(icon, text, act, on=None):
            r = menu_row(icon, text, checked=on, radio=on is not None)
            r.connect('clicked', lambda _b: (pop.popdown(), act()))
            page.append(r)
        row('scriptura-document-edit-symbolic', _('New order'), self._new)
        row('scriptura-document-open-symbolic', _('Open a file…'),
            self._open_file)
        kept = orders.all_orders()
        if kept:
            page.append(menu_separator())
        for order in kept[:12]:
            row(None, order['title'] or _('Untitled order'),
                lambda i=order['id']: self.show_order(i),
                on=order['id'] == self.order_id)
        if len(kept) > 12:
            more = menu_page()
            for order in kept[12:]:
                r = menu_row(None, order['title'] or _('Untitled order'),
                             checked=order['id'] == self.order_id, radio=True)
                r.connect('clicked', lambda _b, i=order['id']: (
                    pop.popdown(), self.show_order(i)))
                more.append(r)
            fold = Gtk.Expander(label=_('Older orders'), child=more)
            page.append(fold)
        return Gtk.ScrolledWindow(
            child=page, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, propagate_natural_width=True,
            max_content_height=460)

    def _new(self):
        self.show_order(orders.create(slide_items.next_sunday()))
        self.focus_entry()

    def _order_menu(self):
        page = menu_page()
        pop = self._more_btn.get_popover()

        def row(icon, text, act, ready=True):
            r = menu_row(icon, text)
            r.set_sensitive(ready)
            r.connect('clicked', lambda _b: (pop.popdown(), act()))
            page.append(r)
        kept, some = self.order_id is not None, bool(self.items)
        row('scriptura-document-edit-symbolic', _('Rename…'), self._rename,
            kept)
        # These put another order on the screen.
        idle = not self._control.live
        row('scriptura-edit-copy-symbolic', _('New order from this one'),
            self._copy_order, some and idle)
        row('scriptura-user-bookmarks-symbolic',
            _('Bibles for every passage…'), self._edit_bibles,
            any(i['kind'] == 'bible' for i in self.items))
        page.append(menu_separator())
        row('scriptura-edit-undo-symbolic', _('Undo'), self._undo,
            bool(self._before))
        row('scriptura-edit-redo-symbolic', _('Redo'), self._redo,
            bool(self._undone))
        page.append(menu_separator())
        row('scriptura-document-print-symbolic', _('Print the order…'),
            self._print, some)
        row('scriptura-send-to-symbolic', _('Copy as text'),
            self._copy_text, some)
        row('scriptura-document-save-symbolic', _('Save as a file…'),
            self._save_file, some)
        row('scriptura-view-paged-symbolic', _('Save the slides as a PDF…'),
            self._save_pdf, some)
        page.append(menu_separator())
        row('scriptura-phone-symbolic', _('Connect a phone…'),
            lambda: pulpit.dialog(self))
        page.append(menu_separator())
        row('scriptura-user-trash-symbolic', _('Delete this order'),
            self._delete, kept and idle)
        return page

    def _rename(self):
        row = Adw.EntryRow(title=_('Name'), activates_default=True)
        row.set_text(self._title)
        group = Adw.PreferencesGroup()
        group.add(row)

        def done():
            self._title = ' '.join(row.get_text().split())
            orders.save(self.order_id, self._title, self.items)
            self._refresh()
        self._dialog(_('Rename the order'), [group], done, _('Save'), row)

    def _copy_order(self):
        self.show_order(orders.create(slide_items.next_sunday(),
                                      [dict(i) for i in self.items]))
        self._say(_('A new order, with the same things in it'))

    def _delete(self):
        gone = orders.delete(self.order_id)
        if gone is None:
            return
        rest = orders.all_orders()
        self.show_order(rest[0]['id'] if rest else None)
        toast = Adw.Toast(title=_('Deleted “{order}”').format(
            order=gone['title']), use_markup=False, button_label=_('Undo'),
            timeout=8)
        toast.connect('button-clicked', lambda _t: (
            orders.restore(gone), self.show_order(gone['id'])))
        self._toasts.add_toast(toast)

    def _as_text(self):
        return slide_items.as_text(self._title or _('Order of service'),
                                   self.items)

    def _copy_text(self):
        self.get_clipboard().set(self._as_text())
        self._say(_('Copied'))

    def _print(self):
        operation = passage_print.build_text_operation(
            self._as_text(), self._title or _('Order of service'))
        try:
            operation.run(Gtk.PrintOperationAction.PRINT_DIALOG, self)
        except GLib.Error:
            _log.exception('order not printed')
            self._say(_('Could not print the order'))

    def _save_file(self):
        """Save the order to give or carry away. A sermon in it goes along
        only if that is what the leader wants."""
        if not any(i.get('sermon') for i in self.items):
            self._save_order(self.items)
            return None
        dialog = Adw.AlertDialog(
            heading=_('Save the sermon’s words too?'),
            body=_('This order holds the words of a sermon. Anyone you give '
                   'the file to could read them.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('with', _('With the Words'))
        dialog.add_response('without', _('Without the Words'))
        dialog.set_response_appearance('without',
                                       Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('without')
        dialog.set_close_response('cancel')

        def answered(_dialog, answer):
            if answer == 'with':
                self._save_order(self.items)
            elif answer == 'without':
                self._save_order([{k: v for k, v in i.items()
                                   if k != 'sermon'} for i in self.items])
        dialog.connect('response', answered)
        dialog.present(self)
        return dialog

    def _save_order(self, items):
        self._save(_('Save the order'), '.json', lambda: json.dumps(
            orders.to_file({'title': self._title, 'items': items}),
            ensure_ascii=False, indent=1).encode())

    def _save_pdf(self):
        self._save(_('Save the slides'), '.pdf', lambda: slides.pdf(
            [s for i in range(len(self._show.items))
             for s in self._show.built(i).slides]))

    def _save(self, title, ending, make):
        dialog = Gtk.FileDialog(
            title=title,
            initial_name=(self._title or _('Order of service')).replace(
                '/', '-') + ending)
        dialog.save(self, None, self._on_save, make)

    def _on_save(self, dialog, result, make):
        try:
            path = dialog.save_finish(result).get_path()
        except GLib.Error as err:
            if file_dialog_failed(err):
                self._say(_('Could not save the file'))
            return
        try:
            data = make()           # before the file is emptied
            with open(path, 'wb') as f:
                f.write(data)
        except OSError:
            _log.exception('order or slides not written')
            self._say(_('Could not save the file'))
            return
        self._say(_('Saved'))

    def _open_file(self):
        dialog = Gtk.FileDialog(title=_('Open an order'))
        dialog.open(self, None, self._on_open_file)

    def _on_open_file(self, dialog, result):
        try:
            path = dialog.open_finish(result).get_path()
        except GLib.Error as err:
            if file_dialog_failed(err):
                self._say(_('Could not open the file'))
            return
        self.open_order_file(path)

    def open_order_file(self, path):
        try:
            with open(path, encoding='utf-8') as f:
                order_id = orders.from_file(json.load(f))
        except (OSError, ValueError, RecursionError):
            _log.exception('order file not read')
            self._say(_('That file is not an order of service'))
            return
        self.show_order(order_id)

    # ── The look ─────────────────────────────────────────────────────────
    def _look_page(self):
        style = self._show.style
        control = self._control
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      width_request=320)
        box.add_css_class('order-look')
        looks = layout_menu.look_grid(self)
        set_accessible_label(looks, _('Look'))
        box.append(looks)
        group = Adw.PreferencesGroup()
        face = Adw.ComboRow(title=_('Typeface'),
                            model=Gtk.StringList.new(list(WRITING_FONTS)))
        face.set_selected(WRITING_FONTS.index(style.family))
        face.connect('notify::selected', lambda r, _p: control.set_look(
            family=WRITING_FONTS[r.get_selected()]))
        group.add(face)
        size = Adw.ActionRow(title=_('Text size'))
        now = Gtk.Label(width_chars=5)
        now.add_css_class('numeric')

        def nudge(by):
            if by:
                control.nudge(by)
            now.set_label(f'{slides.STEP ** self._show.style.step:.0%}')
        nudge(0)
        size.add_suffix(_button('scriptura-zoom-out-symbolic',
                                _('Smaller text'), lambda: nudge(-1)))
        size.add_suffix(now)
        size.add_suffix(_button('scriptura-zoom-in-symbolic',
                                _('Larger text'), lambda: nudge(1)))
        group.add(size)
        for key, text in (('bold', _('Bold')),
                          ('numbers', _('Verse numbers')),
                          ('one_verse', _('One verse on a slide'))):
            row = Adw.SwitchRow(title=text, active=getattr(style, key))
            row.connect('notify::active', lambda r, _p, key=key:
                        control.set_look(**{key: r.get_active()}))
            group.add(row)
        fade = Adw.SwitchRow(title=_('Fade from slide to slide'),
                             active=bool(settings.get('present_fade')))
        fade.connect('notify::active', lambda r, _p: settings.put(
            'present_fade', r.get_active()))
        group.add(fade)
        group.add(self._wait_row())
        group.add(self._screen_row(control.screens()))
        box.append(group)
        return box

    def _wait_row(self):
        """The church's mark, or a welcome, for the page W shows."""
        row = Adw.ActionRow(title=_('Picture while you wait'))
        clear = _button('scriptura-user-trash-symbolic',
                        _('Take the picture away'),
                        lambda: (self._control.set_wait(''), said()))
        choose = _button('scriptura-document-open-symbolic',
                         _('Choose a picture'), lambda: (
                             self._look_btn.get_popover().popdown(),
                             self._choose_wait()))
        row.add_suffix(clear)
        row.add_suffix(choose)

        def said():
            has = bool(self._show.style.wait)
            clear.set_visible(has)
            row.set_subtitle(_('W shows it') if has
                             else _('W shows an empty page'))
        said()
        return row

    def _choose_wait(self):
        dialog = Gtk.FileDialog(title=_('Choose a picture'))
        dialog.set_filters(self._picture_filter())
        dialog.open(self, None, self._on_wait_chosen)

    def _on_wait_chosen(self, dialog, result):
        try:
            path = dialog.open_finish(result).get_path()
        except GLib.Error as err:
            if file_dialog_failed(err):
                self._say(_('Could not open that picture'))
            return
        self.set_wait_file(path)

    def set_wait_file(self, path):
        try:
            if path is None:            # not a file on this computer
                raise OSError('no path')
            self._control.set_wait(orders.keep_picture(path))
        except (GLib.Error, OSError):
            _log.exception('picture not kept')
            self._say(_('Could not open that picture'))
            return
        self._say(_('W shows it while you wait'))

    def _screen_row(self, screens):
        names = [screen_name(m) for m in screens] if len(screens) > 1 else []
        picks = [*([None, *names] if names else []), 'this', 'window']
        shown = [_('The other screen'), *names] if names else []
        row = Adw.ComboRow(title=_('Show slides on'),
                           model=Gtk.StringList.new(
                               [*shown, _('This screen only') if names
                                else _('The whole screen'),
                                _('A window to share')]))
        show_whole_names(row)
        choice = settings.get('present_screen')
        row.set_selected(picks.index(choice) if choice in picks else 0)

        def chosen(r, _p):
            settings.put('present_screen', picks[r.get_selected()])
            if control.live:
                control.move()
            self._refresh()
        control = self._control
        row.connect('notify::selected', chosen)
        return row

    # ── Presenting ───────────────────────────────────────────────────────
    def _toggle_live(self):
        if self._control.live:
            self._control.end()
        elif self.items:
            if self._left_at == (self._show.item, self._show.page):
                # Only what was added or moved last is here, and nobody chose
                # it: a service begins at its beginning.
                self._show.go(0, 0)
            self._left_at = None
            self._control.begin()

    def _on_blank(self, btn):
        if btn.get_active() != (self._show.blank == 'black'):
            self._press(lambda: self._show.toggle_blank('black'))

    def _on_wait(self, btn):
        if btn.get_active() != (self._show.blank == 'empty'):
            self._press(lambda: self._show.toggle_blank('empty'))

    def say_escape(self):
        self._say(_('Press Esc again to end the presentation'))

    def _press(self, act):
        """Do what a button asks. While presenting, the keyboard goes back to
        Next: a second Space is the next slide, not the button again."""
        act()
        if self._control.live:
            self.rest_keys()

    def _on_key(self, _ctl, keyval, _code, state):
        if self.get_visible_dialog() is not None:
            return False
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        alt = state & Gdk.ModifierType.ALT_MASK
        focus = self.get_focus()
        typing = isinstance(focus, Gtk.Editable)
        if keyval == Gdk.KEY_F5:
            if not self._control.live:
                self._toggle_live()
            return True
        if ctrl and keyval in (Gdk.KEY_l, Gdk.KEY_L, Gdk.KEY_f, Gdk.KEY_F):
            self.focus_entry()
            return True
        if ctrl and keyval in (Gdk.KEY_w, Gdk.KEY_W) and not \
                self._control.live:
            self.close()
            return True
        if keyval == Gdk.KEY_Escape and not typing:
            if self._control.live:
                self._control.escape()
            else:
                self.close()
            return True
        # In the line, Ctrl+Z is for its own letters while it has some.
        if ((not typing or (self._entry.get_text() == '' and
                            focus.is_ancestor(self._entry)))
                and self.undo_key(keyval, state)):
            return True
        if typing:
            return False
        row = focus.get_ancestor(Gtk.ListBoxRow) if focus and not isinstance(
            focus, Gtk.ListBoxRow) else focus
        if isinstance(row, Gtk.ListBoxRow) and row.get_parent() is self._list:
            at = row.get_index()
            if alt and keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
                self._move(at, at + (1 if keyval == Gdk.KEY_Down else -1))
                return True
            if keyval == Gdk.KEY_Delete:
                self._remove(at)
                return True
            if keyval == Gdk.KEY_space:
                self._show.next()
                return True
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) \
                    and focus is row:
                self._go_to(at)
                return True
        return turn(self._control, keyval, state,
                    widgets_first=focus not in (None, self._next_btn))

    def undo_key(self, keyval, state):
        """Ctrl+Z and Ctrl+Shift+Z, in this window or the room's."""
        if (not state & Gdk.ModifierType.CONTROL_MASK
                or self.get_visible_dialog() is not None):
            return False            # a dialog knows its item by its place
        if keyval == Gdk.KEY_z:
            self._undo()
        elif keyval in (Gdk.KEY_Z, Gdk.KEY_y):
            self._redo()
        else:
            return False
        return True

    # ── Keeping up ───────────────────────────────────────────────────────
    def _say(self, text):
        self._toasts.add_toast(Adw.Toast(title=text, use_markup=False,
                                         timeout=3))

    def _refresh(self):
        """Draw what changed: called at every step."""
        show, live = self._show, self._control.live
        if show.roll is not None and show.items:
            # The page being read has rolled into another chapter.
            if self.items != show.items:
                self._show_reading(show.items[0])
        self._name.set_title(self._title or (
            _('From the reading page') if show.roll is not None
            else _('New order')))
        there = self._control.projector() is not None
        self._name.set_subtitle(
            (_('On the other screen') if there
             else _('In a window') if self._control.windowed()
             else _('On this screen'))
            if live else (_('Not showing. The other screen is ready.')
                          if there else _('Not showing')))
        self._live_btn.set_label(_('End') if live else _('Present'))
        self._live_btn.set_tooltip_text(_('End the presentation (Esc)')
                                        if live else _('Present (F5)'))
        self._live_btn.set_sensitive(live or bool(self.items))
        (self._live_btn.add_css_class if live else
         self._live_btn.remove_css_class)('destructive-action')
        (self._live_btn.remove_css_class if live else
         self._live_btn.add_css_class)('suggested-action')
        self._orders_btn.set_sensitive(not live)
        blank = live and show.blank
        # Nothing else in this window says that the room sees no words.
        self._now_label.set_label(
            self._now_said() if not blank
            else _('The screen is black') if blank == 'black'
            else _('The waiting picture is on the screen') if show.style.wait
            else _('The screen is empty'))
        (self._now_label.add_css_class if blank
         else self._now_label.remove_css_class)('warning')
        (self._next_btn.add_css_class if live
         else self._next_btn.remove_css_class)('suggested-action')
        for w in (self._right, self._right_rule):
            w.set_visible(live or bool(self.items))
        self._now.show_slide(show.slide, show.style, show.blank)
        coming = show.coming
        self._coming.show_slide(coming, show.style)
        self._next_label.set_label(self._next_said())
        note = '\n\n'.join(filter(None, (self._notes(), self._sermon())))
        if note != self._note.get_label():
            self._note.set_label(note)
            self._note_box.get_vadjustment().set_value(0)
        self._note_box.set_visible(bool(note))
        self._clock_row.set_vexpand(not note)
        self._blank_btn.set_active(show.blank == 'black')
        self._wait_btn.set_active(show.blank == 'empty')
        self._wait_btn.set_label(_('Picture') if show.style.wait
                                 else _('Empty'))
        self._wait_btn.set_tooltip_text(
            _('Picture while you wait (W)') if show.style.wait
            else _('Empty page (W)'))
        self._next_btn.set_sensitive(bool(show.items))
        after = show.verse_after()
        self._verse_btn.set_visible(after is not None)
        if after is not None:
            self._verse_btn.set_label(_('Add verse {n}').format(n=after))
        if (self._at != show.item and not self._saving
                and not (show.turning and self._viewed != self._at)):
            # The step went on to another item: follow it. Slides going round
            # by themselves do not take the leader from another they look at.
            self._viewed = show.item
        self._at = show.item
        self._filling = True
        row = self._list.get_row_at_index(self._viewed)
        if row is not None and not row.is_selected():
            self._list.select_row(row)
        self._filling = False
        self._mark_rows()
        self._lay_out_item()
        self._tick()
        if show.next_unbuilt() is not None and not self._build_idle:
            self._build_idle = GLib.idle_add(self._build_one)

    _at = -1
    _saving = False

    def _now_said(self):
        """Over the slide: where it is among those of its item."""
        show = self._show
        said = _('On the screen') if self._control.live else _('This slide')
        if show.held:
            return said + ' · ' + _('taken out')
        count = len(show.built(show.item).slides) if show.items else 0
        if count > 1:
            said += ' · ' + _('{n} of {all}').format(n=show.page + 1,
                                                     all=count)
        return said

    def _between(self):
        """The lines with no slide that the next step passes."""
        show = self._show
        at = show._step(1) if show.items else None
        # From a slide taken out of the order, the next may be a line itself.
        first = show.item + (not show.held)
        return [i for i in show.items[first:at[0]]
                if i['kind'] == 'cue' and not i.get('skip')] if at else []

    def _next_said(self):
        if self._show.coming is None:
            return _('Next: the end')
        lines = self._between()
        return _('Next, after {what}').format(what=', '.join(
            slide_items.title(i) for i in lines)) if lines else _('Next')

    def _notes(self):
        """The note of what is on the screen, and of what the next step
        comes to when that is another item."""
        show = self._show
        if not show.items:
            return ''
        here = {} if show.held else show.items[show.item]
        said = [here['note']] if here.get('note') else []
        at = show._step(1)
        after = [*self._between(),
                 *([show.items[at[0]]] if at and at[0] != show.item else [])]
        said += [_('Next, {what}: {note}').format(
            what=slide_items.title(i), note=i['note'])
            for i in after if i.get('note')]
        return '\n'.join(said)

    def _sermon(self):
        """What is preached while this is on the screen."""
        show = self._show
        return ('' if show.held or not show.items
                else show.items[show.item].get('sermon', ''))

    def _mark_rows(self):
        show, live = self._show, self._control.live
        i, bad = 0, 0
        while (row := self._list.get_row_at_index(i)) is not None:
            (row.add_css_class if live and i == show.item and not show.held
             else row.remove_css_class)('order-live')
            made = show._built[i] if i < len(show._built) else None
            under = row._face._under
            if made is not None:
                under.set_label(made.problem or slide_items.detail(
                    self.items[i], len(made.slides)))
                under.set_tooltip_text(made.problem or None)
                (under.add_css_class if made.problem
                 else under.remove_css_class)('error')
                bad += bool(made.problem)
            i += 1
        self._banner.set_revealed(bad > 0)
        if bad:
            self._banner.set_title(ngettext(
                '{n} item cannot be shown on this computer',
                '{n} items cannot be shown on this computer',
                bad).format(n=bad))

    def _build_one(self):
        """The rows' slide counts, an item at a time: a long order opens at
        once and fills in."""
        i = self._show.next_unbuilt()
        if i is None:
            self._build_idle = 0
            return GLib.SOURCE_REMOVE
        self._show.built(i)
        self._mark_rows()
        return GLib.SOURCE_CONTINUE

    def _lay_out_item(self):
        """The middle column: every slide of the item picked."""
        show = self._show
        if not show.items or self._viewed >= len(show.items):
            clear_children(self._flow)
            self._thumbs, self._shown = [], None
            self._item_title.set_label('')
            self._layout_btn.set_visible(False)
            self._then.set_label('')
            self._show_start(not self.items)
            return
        self._show_start(False)
        made = show.built(self._viewed)
        if self._shown is not made:
            self._shown = made
            clear_children(self._flow)
            self._thumbs = []
            self._item_title.set_label(
                slide_items.title(show.items[self._viewed]))
            self._layout_btn.set_visible(
                bool(made.slides)
                and layout_menu.can_change(show.items[self._viewed]))
            # Few slides are shown large, many so that they can be taken in.
            many = len(made.slides)
            self._flow.set_max_children_per_line(
                2 if many < 3 else 3 if many < 10 else 4 if many < 17 else 6)
            for page in range(min(len(made.slides), _PICTURED)):
                self._add_thumb(made.slides[page], page)
            self._middle_scroll.get_vadjustment().set_value(0)
        after = (show.items[self._viewed + 1]
                 if self._viewed + 1 < len(show.items) else None)
        if show.item == self._viewed:
            for page in range(len(self._thumbs),
                              min(show.page + 1, len(made.slides))):
                self._add_thumb(made.slides[page], page)
        left = len(made.slides) - len(self._thumbs)
        parts = [made.problem] if made.problem else []
        if left > 0:
            parts.append(ngettext('And {n} more slide', 'And {n} more slides',
                                  left).format(n=left))
        if after is not None:
            parts.append(_('Then: {what}').format(what=slide_items.title(after)))
        self._then.set_label('\n'.join(parts))
        here = (show.page if show.item == self._viewed and not show.held
                else -1)
        for page, (button, _area) in enumerate(self._thumbs):
            on = page == here
            (button.add_css_class if on else button.remove_css_class)(
                'slide-live')
            if on and not button.has_css_class('seen'):
                GLib.idle_add(self._scroll_to, button)
            (button.add_css_class if on else button.remove_css_class)('seen')

    def _show_start(self, on):
        """The slides to begin with, where those of an item would be."""
        style = self._show.style if on else None
        if style != self._start_style:
            self._start_style = style
            self._start.set_child(self._add_menu(start=True) if on else None)
        self._start.set_visible(on)
        self._middle_scroll.set_visible(not on)
        if on:
            self._item_title.set_label(_('Begin with a slide'))

    def _add_thumb(self, slide, page):
        area = SlideArea(width=_THUMB)
        area.show_slide(slide, slide.style)
        area.add_css_class('slide-frame')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(area)
        # “verses 11–13” stands alone here.
        box.append(_label(slide.label[:1].upper() + slide.label[1:],
                          'caption', max_width_chars=1,
                          ellipsize=Pango.EllipsizeMode.END))
        button = Gtk.Button(child=box)
        button.add_css_class('flat')
        button.add_css_class('slide-thumb')
        set_accessible_label(button, f'{slide.label}. {slide.words()}')
        button.connect('clicked',
                       lambda _b: self._press(
                           lambda: self._show.go(self._viewed, page)))
        self._flow.append(button)
        self._thumbs.append((button, area))

    def _scroll_to(self, button):
        ok, box = button.compute_bounds(self._middle_scroll.get_child())
        if ok and button.get_root() is self:
            adj = self._middle_scroll.get_vadjustment()
            adj.clamp_page(box.get_y() - 8, box.get_y() + box.get_height() + 8)
        return GLib.SOURCE_REMOVE

    def _clock_said(self):
        now = datetime.datetime.now()
        gone = (int((now - self._control.began).total_seconds() // 60)
                if self._control.began is not None else 0)
        return f'{now:%H:%M}', (ngettext(
            '{n} minute since you began', '{n} minutes since you began',
            gone).format(n=gone) if gone else '')

    def _tick(self):
        for label, text in zip((self._time, self._since), self._clock_said()):
            if label.get_label() != text:
                label.set_label(text)
        self._since.set_visible(bool(self._since.get_label()))
        return GLib.SOURCE_CONTINUE

    def _ask_end(self):
        dialog = Adw.AlertDialog(
            heading=_('End the presentation?'),
            body=_('Closing this window ends it, and the room sees the '
                   'desktop.'))
        dialog.add_response('keep', _('Keep Presenting'))
        dialog.add_response('end', _('End'))
        dialog.set_response_appearance('end',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('keep')
        dialog.set_close_response('keep')

        def answered(_dialog, answer):
            if answer == 'end':
                self._control.end()
                self.close()
        dialog.connect('response', answered)
        dialog.present(self)

    def _on_close(self, _w):
        if self._control.live:
            self._ask_end()
            return True
        self._shut = True
        self._show.unwatch(self._refresh)
        GLib.source_remove(self._clock)
        if self._build_idle:
            GLib.source_remove(self._build_idle)
            self._build_idle = 0
        model, handler = self._screens_handler
        model.disconnect(handler)
        self._control.leader_closed()
        self.pulpit.stop()
        # The menus' builders, the keys and the handlers inside would keep a
        # closed window in memory. Its own handlers are Adwaita's: left alone.
        for button in (self._orders_btn, self._more_btn, self._look_btn,
                       self._plus_btn, self._layout_btn):
            button.set_create_popup_func(None)
            if button.get_popover() is not None:
                button.get_popover().set_child(None)    # it has a menu inside
        self.remove_controller(self._keys)
        self._toasts.dismiss_all()
        GLib.idle_add(release_tree, self._toasts)
        return False
