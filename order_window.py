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
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

import content
import hymnal
import module_labels
import orders
import passage_print
import settings
import slide_items
import slides
import tasks
from a11y import announce, set_accessible_label
from gtk_utils import (clear_children, file_dialog_failed, free_when_closed,
                       release_tree)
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
        self.set_size_request(720, 420)
        self._control, self._show = control, control.show
        self.order_id: Any = None
        self._title = ''
        self.items = []             # the order's own, or the page being read
        self._viewed = 0            # the item whose slides are laid out
        self._shown = None          # what the middle column was built from
        self._thumbs = []
        self._gone = []             # (index, item) taken out, for Undo
        self._build_idle = 0
        self._filling = False
        self._shut = False
        self._left_at = None        # the place a change to the order left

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
        columns.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        columns.append(self._right)
        view.set_content(columns)

        narrow = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 980sp'))
        narrow.add_setter(self._left, 'width-request', 220)
        narrow.add_setter(self._right, 'width-request', 220)
        self.add_breakpoint(narrow)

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
        plus = Gtk.MenuButton(icon_name='scriptura-pan-down-symbolic',
                              tooltip_text=_('More to add'))
        set_accessible_label(plus, _('More to add'))
        plus.add_css_class('flat')
        fill_on_open(plus, menu_popover(), self._add_menu)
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
        self._item_title = _label('', 'title-3', ellipsize=Pango.EllipsizeMode.END)
        box.append(self._item_title)
        self._flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
            max_children_per_line=6, column_spacing=8, row_spacing=8,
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
        self._next_btn = Gtk.Button(label=_('Next'), hexpand=True)
        self._next_btn.connect('clicked', lambda _b: self._show.next())
        self._next_btn.set_tooltip_text(_('Next slide'))
        row.append(self._next_btn)
        self._blank_btn = Gtk.ToggleButton(label=_('Black'))
        self._blank_btn.set_tooltip_text(_('Black screen (B)'))
        self._blank_btn.connect('toggled', self._on_blank)
        row.append(self._blank_btn)
        box.append(row)
        self._verse_btn = Gtk.Button()
        self._verse_btn.connect(
            'clicked', lambda _b: self._press(self._show.next_verse))
        box.append(self._verse_btn)
        self._time = _label('', 'caption', 'dim-label', 'numeric', wrap=True)
        self._time.set_margin_top(4)
        box.append(self._time)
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
            self._show.item = self._show.page = 0
        if order:
            settings.put('present_order', order['id'])
        if not stay:
            self._gone = []
        self._fill()
        self._show.set_items(self.items)

    def _show_reading(self, item):
        """The page being read, which is no order."""
        self.order_id, self._title = None, ''
        self.items, self._viewed, self._gone = [item], 0, []
        self._fill()

    def _commit(self):
        """Save the order as it stands, making one of a first item."""
        self._show.roll = None
        if self.order_id is None:
            self._title = self._title or slide_items.next_sunday()
            self.order_id = orders.create(self._title, self.items)
            settings.put('present_order', self.order_id)
        else:
            orders.save(self.order_id, self._title, self.items)
        self._fill()
        self._saving = True
        self._show.set_items(self.items)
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
        find = self._control.find_book(module)
        name, parts = slide_items.across(text, module, second, find)
        under = slide_items.detail(parts[0], None) if parts else ''
        if not parts:
            parts = slide_items.several(text, module, second, find)
            name = ngettext('{n} passage', '{n} passages',
                            len(parts)).format(n=len(parts))
            under = ' · '.join(slide_items.title(p) for p in parts)
        if parts:
            row = Gtk.ListBoxRow()
            row._items = parts
            row.set_child(self._row_face(parts[0], under, name=name))
            self._found.append(row)
        for item in slide_items.suggest(text, module, second, find,
                                        self._control.today_collect()):
            row = Gtk.ListBoxRow()
            row._items = [item]
            own = item['kind'] == 'text'
            row.set_child(self._row_face(
                item, _('As your own words') if own
                else item.get('credit') or slide_items.detail(item, None)))
            self._found.append(row)
        self._side.set_visible_child_name('found')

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
            at = min(self._show.item + 1, at)
        self.items[at:at] = items
        self._viewed = at
        self._commit()
        announce(self, _('Added {what}').format(
            what=slide_items.title(items[0]) if len(items) == 1
            else ngettext('{n} item', '{n} items',
                          len(items)).format(n=len(items))))
        if go:
            self._show.go(at, 0)

    def _add_menu(self):
        page = menu_page()
        pop = self._plus_btn.get_popover()

        def row(icon, text, act):
            r = menu_row(icon, text)
            r.connect('clicked', lambda _b: (pop.popdown(), act()))
            page.append(r)
        row('scriptura-format-text-heading-symbolic', _('Words of your own…'),
            lambda: self._edit_text(None))
        row('scriptura-image-x-generic-symbolic', _('Picture files…'),
            self._choose_pictures)
        page.append(menu_separator())
        for creed_id in ('apostles', 'nicene', 'chalcedon', 'athanasian'):
            item = {'kind': 'creed', 'creed': creed_id}
            row('scriptura-creeds-symbolic', slide_items.title(item),
                lambda item=item: self._add([item]))
        row('scriptura-creeds-symbolic', _('A question of the Catechism…'),
            lambda: self._begin_typing(_('Question') + ' '))
        key = self._control.today_collect()
        import collects
        if key and collects.collect_for(key):
            row('scriptura-creeds-symbolic', _('The day’s collect'),
                lambda: self._add([{'kind': 'collect', 'key': key,
                                    'lang': 'en'}]))
        for text, found in (
                (_('The day’s readings'), self._control.readings()),
                (_('Sunday’s readings'), self._control.readings(sunday=True))):
            if found:
                row('scriptura-user-bookmarks-symbolic', text,
                    lambda found=found: self._add(found))
        return page

    def _begin_typing(self, text):
        self._entry.grab_focus()
        self._entry.set_text(text)
        self._entry.set_position(-1)

    def _choose_pictures(self):
        dialog = Gtk.FileDialog(title=_('Choose pictures'))
        images = Gtk.FileFilter(name=_('Pictures'))
        images.add_mime_type('image/*')
        found = Gio.ListStore.new(Gtk.FileFilter)
        found.append(images)
        dialog.set_filters(found)
        dialog.open_multiple(self, None, self._on_pictures)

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
        self._show.go(row.get_index(), 0)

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
        if at is None:
            return                  # another order is open now
        self._gone = [g for g in self._gone if g[1] is not item]
        self.items.insert(min(at, len(self.items)), item)
        self._viewed = at
        self._commit()

    def _change(self, at, item):
        """Put an edited item in the place of the old."""
        on_screen = self._show.item == at
        self.items[at] = item
        self._viewed = at
        if on_screen and self._show.items:
            page = self._show.page
            self._show.items[at] = item     # so the screen keeps its place
            self._show._built[at] = None
            self._show.page = page
        self._commit()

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
                'text': self._edit_text, 'picture': self._edit_picture
                }.get(item['kind'])
        if edit:
            add('scriptura-document-edit-symbolic', _('Edit…'),
                lambda: edit(at))
        if item['kind'] == 'bible':
            add('scriptura-view-paged-symbolic', _('One verse on a slide'),
                lambda: self._change(at, {**item, 'one': not item['one']}),
                on=item['one'])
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
    def _dialog(self, title, body, done, verb, first):
        """A small dialog with one page and one button, ready to type in
        `first`. `done()` returns False to keep it open."""
        dialog = Adw.Dialog(title=title, content_width=460)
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
        dialog.present(self)
        return dialog

    def _edit_text(self, at):
        old = self.items[at] if at is not None else {'title': '', 'words': ''}
        group = Adw.PreferencesGroup()
        name = Adw.EntryRow(title=_('Name in the order'), activates_default=True)
        name.set_text(old['title'])
        group.add(name)
        words = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=10, bottom_margin=10,
            left_margin=12, right_margin=12, accepts_tab=False)
        words.add_css_class('order-words')
        words.get_buffer().set_text(old['words'])
        set_accessible_label(words, _('Words on the screen'))
        frame = Gtk.ScrolledWindow(child=words, min_content_height=220)
        frame.add_css_class('card')

        def done():
            buf = words.get_buffer()
            text = buf.get_text(*buf.get_bounds(), True).strip()
            item = slide_items.text_item(text, name.get_text().strip())
            if not text and not item['title']:
                words.grab_focus()
                return False
            if at is None:
                self._add([item])
            else:
                self._change(at, item)
            return True
        return self._dialog(
            _('Words of your own'),
            [group, _label(_('Words on the screen'), 'heading'), frame,
             _label(_('A blank line starts a new slide.'), 'caption',
                    'dim-label')], done,
            _('Add') if at is None else _('Save'), words)

    def _edit_passage(self, at):
        old = self.items[at]
        group = Adw.PreferencesGroup()
        ref = Adw.EntryRow(title=_('Passage'), activates_default=True)
        ref.set_text(slide_items.title(old))
        ref.connect('changed', lambda r: r.remove_css_class('error'))
        group.add(ref)
        names = content.text_bible_names()
        # One that is not on this computer stays named until another is chosen.
        for name in (old['module'], old['second']):
            if name and name not in names:
                names = [name, *names]
        shown = [module_labels.display_name(n) for n in names]
        first = Adw.ComboRow(title=_('Bible'),
                             model=Gtk.StringList.new(shown),
                             enable_search=True)
        second = Adw.ComboRow(title=_('Second Bible'),
                              model=Gtk.StringList.new([_('None'), *shown]),
                              enable_search=True)
        for row in (first, second):
            row.set_expression(Gtk.PropertyExpression.new(
                Gtk.StringObject, None, 'string'))
            row.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
            group.add(row)
        first.set_selected(names.index(old['module']))
        second.set_selected(names.index(old['second']) + 1
                            if old['second'] else 0)
        one = Adw.SwitchRow(title=_('One verse on a slide'),
                            active=old['one'])
        group.add(one)

        def done():
            module = names[first.get_selected()]
            pick = second.get_selected()
            other = names[pick - 1] if pick else ''
            said = slide_items.parse_reference(
                ref.get_text(), self._control.find_book(module))
            if said is None and ref.get_text() == slide_items.title(old):
                said = old['book'], old['chapter'], old['verses']
            if said is None:
                ref.add_css_class('error')
                ref.grab_focus()
                return False
            item = slide_items.bible_item(
                module, *said, other if other != module else '')
            item['one'] = one.get_active()
            self._change(at, item)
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
        self._save(_('Save the order'), '.json', lambda: json.dumps(
            orders.to_file({'title': self._title, 'items': self.items}),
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
        looks = Adw.ToggleGroup(homogeneous=True)
        for name, text in (('paper', _('Paper')), ('night', _('Night')),
                           ('plain', _('Plain'))):
            looks.add(Adw.Toggle(name=name, label=text))
        looks.set_active_name(style.look)
        looks.connect('notify::active-name', lambda g, _p: control.set_look(
            look=g.get_active_name()))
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
        size.add_suffix(_button('scriptura-zoom-out-symbolic',
                                _('Smaller text'), lambda: control.nudge(-1)))
        size.add_suffix(_button('scriptura-zoom-in-symbolic',
                                _('Larger text'), lambda: control.nudge(1)))
        group.add(size)
        for key, text in (('bold', _('Bold')),
                          ('numbers', _('Verse numbers')),
                          ('one_verse', _('One verse on a slide'))):
            row = Adw.SwitchRow(title=text, active=getattr(style, key))
            row.connect('notify::active', lambda r, _p, key=key:
                        control.set_look(**{key: r.get_active()}))
            group.add(row)
        screens = control.screens()
        if len(screens) > 1:
            group.add(self._screen_row(screens))
        box.append(group)
        return box

    def _screen_row(self, screens):
        names = [screen_name(m) for m in screens]
        picks = [None, *names, 'this']
        row = Adw.ComboRow(title=_('Show slides on'),
                           model=Gtk.StringList.new(
                               [_('The other screen'), *names,
                                _('This screen only')]))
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
                self._control.end()
            else:
                self.close()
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
                self._show.go(at, 0)
                return True
        return turn(self._control, keyval, state,
                    widgets_first=focus not in (None, self._next_btn))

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
            (_('On the other screen') if there else _('On this screen'))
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
        self._now_label.set_label(_('On the screen') if live
                                  else _('This slide'))
        self._now.show_slide(show.slide, show.style, show.blank)
        coming = show.coming
        self._coming.show_slide(coming, show.style)
        self._next_label.set_label(
            _('Next') if coming is not None else _('Next: the end'))
        self._blank_btn.set_active(show.blank == 'black')
        self._next_btn.set_sensitive(bool(show.items))
        after = show.verse_after()
        self._verse_btn.set_visible(after is not None)
        if after is not None:
            self._verse_btn.set_label(_('Add verse {n}').format(n=after))
        if self._at != show.item and not self._saving:
            # The step went on to another item: follow it.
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

    def _mark_rows(self):
        show, live = self._show, self._control.live
        i, bad = 0, 0
        while (row := self._list.get_row_at_index(i)) is not None:
            (row.add_css_class if live and i == show.item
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
            self._then.set_label('')
            return
        made = show.built(self._viewed)
        if self._shown is not made:
            self._shown = made
            clear_children(self._flow)
            self._thumbs = []
            self._item_title.set_label(
                slide_items.title(show.items[self._viewed]))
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
        here = show.page if show.item == self._viewed else -1
        for page, (button, _area) in enumerate(self._thumbs):
            on = page == here
            (button.add_css_class if on else button.remove_css_class)(
                'slide-live')
            if on and not button.has_css_class('seen'):
                GLib.idle_add(self._scroll_to, button)
            (button.add_css_class if on else button.remove_css_class)('seen')

    def _add_thumb(self, slide, page):
        area = SlideArea(width=_THUMB)
        area.show_slide(slide, slide.style)
        area.add_css_class('slide-frame')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(area)
        box.append(_label(slide.label, 'caption', max_width_chars=1,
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

    def _tick(self):
        now = datetime.datetime.now()
        text = f'{now:%H:%M}'
        gone = (int((now - self._control.began).total_seconds() // 60)
                if self._control.began is not None else 0)
        if gone:
            text += ' · ' + ngettext('{n} minute since you began',
                                     '{n} minutes since you began',
                                     gone).format(n=gone)
        if self._time.get_label() != text:
            self._time.set_label(text)
        return GLib.SOURCE_CONTINUE

    def _on_close(self, _w):
        self._shut = True
        self._show.unwatch(self._refresh)
        GLib.source_remove(self._clock)
        if self._build_idle:
            GLib.source_remove(self._build_idle)
            self._build_idle = 0
        model, handler = self._screens_handler
        model.disconnect(handler)
        self._control.leader_closed()
        # The menus' builders, the keys and the handlers inside would keep a
        # closed window in memory. Its own handlers are Adwaita's: left alone.
        for button in (self._orders_btn, self._more_btn, self._look_btn,
                       self._plus_btn):
            button.set_create_popup_func(None)
        self.remove_controller(self._keys)
        GLib.idle_add(release_tree, self._toasts)
        return False
