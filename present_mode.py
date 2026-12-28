"""PresentController: presenting, from the reading window's side.

It owns the `Show` (what is on the screen), the room's window while there is
one, and the leader's window. With a second screen the room's window goes
there and the leader works from their own; with one screen the room's window
covers it, and F5 presents the passage being read as it always has.

The reading window is left alone throughout: none of it shows on the slide,
because the slide is a window of its own.
"""
import datetime
import logging
import os
import time
from dataclasses import replace
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, GLib, Gtk

import content
import orders
import settings
import slide_items
import slides
import sword_bridge
import window
from i18n import _, ngettext
from overlays import match_book
from present_room import RoomWindow, room_sees
from present_show import Show, chapter_roll
from writing_page import WRITING_FONTS

_log = logging.getLogger('scriptura.present')

#: How long after its last slide a service that was cut short is offered again.
_CARRY_ON_WITHIN = 3 * 3600

_LOOK_KEYS = {'look': 'present_look', 'family': 'present_font',
              'bold': 'present_bold', 'numbers': 'present_numbers',
              'one_verse': 'present_one_verse', 'step': 'present_size'}


def stored_style(width=1920.0):
    look, family = settings.get('present_look'), settings.get('present_font')
    step = settings.get('present_size')
    return slides.Style(
        look=look if look in slides.LOOKS else 'paper',
        family=family if family in WRITING_FONTS else 'Newsreader',
        bold=bool(settings.get('present_bold')),
        numbers=bool(settings.get('present_numbers')),
        one_verse=bool(settings.get('present_one_verse')),
        step=max(-9, min(step, 12)) if type(step) is int else 0, width=width,
        wait=_wait_path(settings.get('present_wait')))


def _wait_path(name):
    """The picture for the page with no words on it, while it is there."""
    path = orders.picture_path(name) if name else ''
    return path if path and os.path.exists(path) else ''


def screen_name(monitor):
    """What tells one screen from another, today and next Sunday."""
    return ' '.join(p for p in (monitor.get_manufacturer(),
                                monitor.get_model(),
                                monitor.get_connector()) if p)


class PresentController:
    def __init__(self, win):
        self._win = win
        self.show = Show(stored_style())
        self._room: Any = None
        self._leader: Any = None
        self._cookie = 0
        self._shape_idle = 0
        #: When, while presenting.
        self.began: datetime.datetime | None = None
        #: A number being typed, the place it was begun at, and its timer.
        self.typed, self._typed_at, self._typed_idle = 0, None, 0
        #: What the leader's window goes back to after a passage shown from
        #: the reading page: an order, or '' to close.
        self._after: str | None = None
        self._esc_at = 0.0          # when Esc was pressed once
        #: What moves the slide on by itself: its timer, and for which slide.
        self._turn_timer: int = 0
        self._turn_for: Any = None
        self.show.watch(self._mind_the_time)
        self.show.watch(self._keep_place)
        self._offered: Any = None   # the toast that offers to carry on
        monitors = win.get_display().get_monitors()
        self._screens_handler = (monitors, monitors.connect(
            'items-changed', self._on_screens))

    @property
    def live(self):
        return self._room is not None

    # ── Screens ──────────────────────────────────────────────────────────
    def screens(self):
        found = self._win.get_display().get_monitors()
        return [found.get_item(i) for i in range(found.get_n_items())]

    def windowed(self):
        """Whether the slides go in a window: to share in a call, or for a
        stream to take."""
        return settings.get('present_screen') == 'window'

    def projector(self):
        """The screen for the room, or None when there is only the leader's."""
        choice = settings.get('present_screen')
        screens = self.screens()
        if choice in ('this', 'window') or len(screens) < 2:
            return None
        named = next((m for m in screens if screen_name(m) == choice), None)
        if named is not None:
            return named
        base = self._leader or self._win
        here = (self._win.get_display().get_monitor_at_surface(
            base.get_surface()) if base.get_surface() else None)
        return next((m for m in screens if m is not here), None)

    def screen_shape(self, width, height):
        """Cut the slides again for a screen of another shape. Not at once:
        this is asked while a window is being laid out."""
        if not (width and height) or self._shape_idle:
            return
        wide = round(slides.H * max(0.75, min(width / height, 3.6)))
        if abs(wide - self.show.style.width) <= 12:
            return

        def set_it():
            self._shape_idle = 0
            self.show.set_style(replace(self.show.style, width=float(wide)))
            return GLib.SOURCE_REMOVE
        self._shape_idle = GLib.idle_add(set_it)

    def _shape_to(self, monitor):
        area = monitor.get_geometry()
        self.show.set_style(replace(self.show.style, width=float(round(
            slides.H * max(0.75, min(area.width / area.height, 3.6))))))

    # ── Beginning and ending ─────────────────────────────────────────────
    def begin(self):
        """Put the show on the screen."""
        if self.live:
            return
        if self.show.slide is None:
            self.show.next()        # past a first item that cannot be shown
        there = self.projector()
        base = self._leader if self._leader is not None else self._win
        monitor = there or (self._win.get_display().get_monitor_at_surface(
            base.get_surface()) if base.get_surface() else None)
        windowed = self.windowed()
        if monitor is not None and not windowed:
            self._shape_to(monitor)
        self._room = RoomWindow(self, alone=there is None and not windowed,
                                windowed=windowed)
        self._room.set_application(self._win.get_application())
        self.show.blank = ''
        self.began = datetime.datetime.now()
        if self._offered is not None:
            self._offered.dismiss()
        if there is not None:
            self._room.fullscreen_on_monitor(there)
        elif not windowed:
            self._room.fullscreen()
        self._room.present()
        app = self._win.get_application()
        if app is not None:
            self._cookie = app.inhibit(
                self._room, Gtk.ApplicationInhibitFlags.IDLE
                | Gtk.ApplicationInhibitFlags.SUSPEND, _('Presenting'))
        room_sees(self)
        if not self._room._alone and self._leader is not None:
            self._leader.rest_keys()
            # A new window is given the keyboard once it is up, whatever was
            # asked before: the leader's asks for it back then, that once. A
            # desktop may refuse, so the room's window knows the keys too.
            self._room.connect('notify::is-active', self._keyboard_back)
        self.show.changed()
        self._say_once()

    def _keyboard_back(self, room, _pspec):
        if room.is_active() and room is self._room and self._leader is not None:
            room.disconnect_by_func(self._keyboard_back)
            self._leader.present()

    def undo_key(self, keyval, state):
        return (self._leader is not None
                and self._leader.undo_key(keyval, state))

    def _say_once(self):
        """How to leave, said the first time only: it covers the slide."""
        seen = list(settings.get('hints_seen') or [])
        if 'present-keys' in seen or not self._room._alone:
            return
        settings.put('hints_seen', seen + ['present-keys'])
        self._room.say(_('Esc ends the presentation. B makes the screen '
                         'black. Buttons are at the bottom edge.'))

    def end(self, moving=False):
        if not self.live:
            return
        if not moving:
            self.show.let_go()
            settings.put('present_place', {})
        room, self._room = self._room, None
        self.began, self._esc_at = None, 0.0
        room_sees(None)
        if self._shape_idle:
            GLib.source_remove(self._shape_idle)
            self._shape_idle = 0
        app = self._win.get_application()
        if self._cookie and app is not None:
            app.uninhibit(self._cookie)
        self._cookie = 0
        self.show.blank = ''
        self._drop_timer()
        self.typed = 0
        room.shut()
        # P is for the time being: the next service has both its Bibles.
        self.show.set_style(replace(self.show.style, second=True))
        self.show.changed()
        after, self._after = self._after, None
        if after is None or self._leader is None or self.show.roll is None:
            return
        if after:
            self._leader.show_order(after)
        else:
            self._leader.close()

    def escape(self):
        """Esc. On the only screen it ends the show, as it does everywhere.
        With the leader's window beside the room's, the first may be a slip,
        and would show the room the desktop: a second one ends it."""
        now = time.monotonic()
        if self._room is None or self._room._alone or self._leader is None \
                or now - self._esc_at < 4:
            self.end()
            return
        self._esc_at = now
        self._leader.say_escape()

    # ── A service cut short ──────────────────────────────────────────────
    def _keep_place(self):
        """Note where the service is, in case the app or the computer goes."""
        order = self._leader.order_id if self._leader is not None else None
        if self.began is None or order is None or self.show.held:
            return
        settings.put('present_place', {
            'order': order, 'item': self.show.item,
            'page': max(0, self.show.page), 'at': time.time(),
            'began': self.began.timestamp()})

    def offer_to_carry_on(self):
        """At a start: the last service did not end, so one press goes back
        to its slide, on its screen."""
        was = settings.get('present_place')
        try:
            soon = 0 <= time.time() - was['at'] < _CARRY_ON_WITHIN
            order = orders.get(was['order'])
            place = int(was['item']), int(was['page'])
            began = datetime.datetime.fromtimestamp(was['began'])
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            return                      # nothing was cut short
        if not soon or order is None or self.live:
            return

        def carry_on(_toast):
            self.open_order(order['id'])
            self.show.go(*place)
            self.begin()
            self.began = began
            self.show.changed()

        def dismissed(_toast):
            self._offered = None
            if not self.live:
                settings.put('present_place', {})
        self._offered = Adw.Toast(
            title=_('“{order}” was cut short').format(order=order['title']),
            use_markup=False, timeout=0, button_label=_('Carry On'),
            priority=Adw.ToastPriority.HIGH)
        self._offered.connect('button-clicked', carry_on)
        self._offered.connect('dismissed', dismissed)
        self._win._add_toast(self._offered)

    def _mind_the_time(self):
        """Start, or stop, the timer of a slide that moves on by itself."""
        seconds = self.show.seconds() if self.live else 0
        now_for = (id(self.show.slide), seconds) if seconds else None
        if now_for == self._turn_for:
            return
        self._turn_for = now_for
        if self._turn_timer:
            GLib.source_remove(self._turn_timer)
            self._turn_timer = 0
        if seconds:
            self._turn_timer = GLib.timeout_add_seconds(seconds, self._turn)

    def _turn(self):
        self._turn_timer, self._turn_for = 0, None
        self.show.turn_by_itself()
        return GLib.SOURCE_REMOVE

    def move(self):
        """Show the same slide on the screen that is right for it now: the
        projector was chosen, plugged in or pulled out."""
        began, blank = self.began, self.show.blank
        after, self._after = self._after, None
        self.end(moving=True)
        self.begin()
        self._after, self.began, self.show.blank = after, began, blank
        self.show.changed()

    def _on_screens(self, *_a):
        if self.live and not self._room._windowed and (
                self._room._alone != (self.projector() is None)):
            self.move()

    def shutdown(self):
        """The reading window is closing, and presenting goes with it."""
        monitors, handler = self._screens_handler
        monitors.disconnect(handler)
        self.end()
        if self._leader is not None:
            self._leader.close()
        # The window has saved by now, and this service was not cut short.
        settings.flush()

    # ── From the reading page ────────────────────────────────────────────
    def _toggle_present_mode(self):
        self._set_present_mode(not self.live)

    def _set_present_mode(self, on):
        if bool(on) == self.live:
            return
        if not on:
            self.end()
            return
        item = self.item_here(whole=True)
        if item is None:
            self._win._toast(_('Open a Bible or a creed to present it'))
            return
        verse = self._verse_here() if item['kind'] == 'bible' else 0
        if (self.projector() is not None or self.windowed()
                or self._leader is not None):
            self._after = (self._leader.order_id or ''
                           if self._leader is not None else '')
            self.open_leader()._show_reading(item)
        self.show_reading(item, verse)
        self.begin()

    def show_reading(self, item, verse=0):
        """The page being read, by itself: its arrows run on through the
        Bible, and it is no part of any order."""
        self.show.item = self.show.page = 0
        if verse:
            item = {**item, 'from': verse}
        self.show.set_items([item])
        self.show.roll = chapter_roll(self._adjacent_chapter)
        if verse:
            self.show.replace_item(0, item, verse)

    def _panes(self):
        pane = self._win._pane_in_view()
        other = self._win.pane2 if pane is self._win.pane1 else self._win.pane1
        return [p for p in (pane, other) if p.get_visible()]

    def _second_for(self, pane):
        """The other pane's Bible, if both are open at one chapter."""
        for other in self._panes():
            if (other is not pane and other.current_passage() is not None
                    and other.module != pane.module
                    and (other.book, other.chapter) == (pane.book,
                                                        pane.chapter)):
                return other.module
        return ''

    def item_here(self, whole=False):
        """What the reader is looking at, as an item: the verses picked, or
        the `whole` chapter; a creed. None on a page with neither."""
        panes = self._panes()
        if whole:                   # the left Bible leads, as on the page
            panes.sort(key=lambda p: p is not self._win.pane1)
        for pane in panes:
            if pane.current_passage() is not None:
                verses = [] if whole else [
                    sword_bridge.map_verse_to_app(pane.module, pane.book,
                                                  pane.chapter, v)
                    for v in pane.current_verses()]
                return slide_items.bible_item(
                    pane.module, pane.book, pane.chapter,
                    [v for v in verses if v], self._second_for(pane))
            if pane._is_creeds:
                return {'kind': 'creed', 'creed': pane._creeds.current_creed()}
        return None

    def _verse_here(self):
        for pane in self._panes():
            if pane.current_passage() is not None and pane.current_verse():
                return sword_bridge.map_verse_to_app(
                    pane.module, pane.book, pane.chapter,
                    pane.current_verse())
        return 0

    def _adjacent_chapter(self, book, chapter, delta):
        """The chapter before or after, over the ends of books, in the Bible
        on the screen; None at either end of it."""
        module = self.show.items[self.show.item]['module']
        books = [b for b in window.nav_books([module])
                 if sword_bridge.module_has_book(module, b)]
        if book not in books:
            return None
        at = books.index(book)
        if delta > 0:
            if chapter < sword_bridge.chapter_count(book, module):
                return book, chapter + 1
            return (books[at + 1], 1) if at + 1 < len(books) else None
        if chapter > 1:
            return book, chapter - 1
        if at == 0:
            return None
        return books[at - 1], sword_bridge.chapter_count(books[at - 1], module)

    # ── Bibles for a typed reference ─────────────────────────────────────
    def bibles(self):
        """(first, second) for what is typed: those of the passage showing,
        else the reading panes'."""
        if self.show.items:
            item = self.show.items[self.show.item]
            here = content.text_bible_names()
            if item['kind'] == 'bible' and item['module'] in here:
                return item['module'], (item['second'] if item['second'] in here
                                        else '')
        for pane in self._panes():
            if pane.current_passage() is not None:
                return pane.module, self._second_for(pane)
        return next(iter(content.text_bible_names()), ''), ''

    def find_book(self, module):
        books = window.nav_books([module] if module else [])
        return lambda said: match_book(said.lower().replace(' ', ''), books)

    def jump(self, text):
        """Show a typed passage at once; False if it names none."""
        module, second = self.bibles()
        found = slide_items.passages(text, module, second, self.find_book)
        if not found.items:
            return False
        first = found.items[0]      # one item at a time here; it runs on
        return self._present_jump(
            first['book'], first['chapter'], first['verses'],
            module=first['module'], second=first['second'])

    def _present_jump(self, book, chapter, verses=None, module=None,
                      second=''):
        if module is None:
            module, second = self.bibles()
        if not (sword_bridge.module_has_book(module, book) and 1 <= chapter
                <= sword_bridge.chapter_count(book, module)):
            return False
        item = slide_items.bible_item(module, book, chapter, verses or [],
                                      second)
        made = slide_items.build(item, self.show.style)
        if not made.slides:
            return False
        if self._leader is not None and self.show.roll is None:
            self._leader._add([item], go=True)
        else:
            self.show_reading(item)
        return True

    # ── A verse or slide by its number ───────────────────────────────────
    #: How long to wait for another digit, in milliseconds.
    _ANOTHER = 900

    def digit(self, d):
        """Go to a number at once, unless one more digit would name another
        place: 1 waits a moment where there is a 12."""
        place = self._place()
        if place != self._typed_at:
            self.typed = 0
        self.typed, self._typed_at = self.typed * 10 + d, place
        self._drop_timer()
        if self.typed and any(
                self.show.page_of_number(self.typed * 10 + more) is not None
                for more in range(10)):
            self._typed_idle = GLib.timeout_add(self._ANOTHER, self._waited)
        else:
            self.go_typed()

    def _place(self):
        return self.show.item, self.show.page, self.show.blank

    def _drop_timer(self):
        if self._typed_idle:
            GLib.source_remove(self._typed_idle)
            self._typed_idle = 0

    def _waited(self):
        self._typed_idle = 0
        self.go_typed()
        return GLib.SOURCE_REMOVE

    def go_typed(self):
        self._drop_timer()
        number, self.typed = self.typed, 0
        page = self.show.page_of_number(number)
        # Something else moved the slide meanwhile: leave it there.
        if page is not None and self._typed_at == self._place():
            self.show.go(self.show.item, page)

    # ── The look ─────────────────────────────────────────────────────────
    def set_look(self, **changes):
        """Change how the slides look, and remember it. `second` is for this
        time only: the Bibles belong to the item."""
        for name, value in changes.items():
            if name in _LOOK_KEYS:
                settings.put(_LOOK_KEYS[name], value)
        self.show.set_style(replace(self.show.style, **changes))

    def nudge(self, step):
        self.set_look(step=max(-9, min(self.show.style.step + step, 12)))

    def set_wait(self, name):
        """The picture for the page with no words on it; '' for none."""
        settings.put('present_wait', name)
        self.show.set_style(replace(self.show.style, wait=_wait_path(name)))

    def next_look(self):
        names = list(slides.LOOKS)
        self.set_look(look=names[(names.index(self.show.style.look) + 1)
                                 % len(names)])

    # ── The leader's window and its orders ───────────────────────────────
    def open_leader(self):
        if self._leader is None:
            from order_window import OrderWindow
            self._leader = OrderWindow(self)
            self._leader.set_application(self._win.get_application())
        self._leader.present()
        return self._leader

    def open_order(self, order_id=None):
        """The leader's window, on the order last worked on. What the room is
        looking at is left alone."""
        there = self._leader is not None
        leader = self.open_leader()
        if not self.live and (not there or (
                order_id is not None and order_id != leader.order_id)):
            leader.show_order(order_id or settings.get('present_order'))
        if not leader.items:
            leader.focus_entry()    # nothing to do here yet but type
        return leader

    def orders_replaced(self):
        """A backup was restored: read the open order again."""
        if self._leader is not None and self._leader.order_id is not None:
            self._leader.show_order(self._leader.order_id, stay=True)
        self.set_wait(settings.get('present_wait'))

    def leader_closed(self):
        self.end()
        self._leader = None

    def focus_entry(self):
        if self._leader is not None:
            self._leader.present()
            self._leader.focus_entry()

    def today_collect(self):
        return self._win._today_collect()

    def readings(self, sunday=False):
        """Today's readings in the reader's church calendar, or the coming
        `sunday`'s; [] with no calendar, and for a Sunday that is today."""
        day, evening = self._win._today_hour()
        if sunday:
            today, day, evening = day, slide_items.sunday(day), False
            if day == today:
                return []
        return slide_items.readings(
            day, evening, settings.get('church_calendar') or '',
            *self.bibles())

    def add_items(self, items, toast=None):
        """Put items in the open order from anywhere in the app; the order is
        made if there is none. `toast(message, undo)` tells the reader."""
        order = orders.get(settings.get('present_order'))
        if self._leader is not None and self._leader.order_id is not None:
            order = orders.get(self._leader.order_id) or order
        if order is None:
            order = orders.get(orders.create(slide_items.next_sunday()))
        if order is None or not orders.add(order['id'], items):
            return
        settings.put('present_order', order['id'])
        if self._leader is not None and self._leader.order_id == order['id']:
            self._leader.show_order(order['id'], stay=True)
        name = (slide_items.title(items[0]) if len(items) == 1
                else ngettext('{n} item', '{n} items',
                                len(items)).format(n=len(items)))
        said = Adw.Toast(title=_('Added {what} to “{order}”').format(
            what=name, order=order['title']), use_markup=False, timeout=4,
            button_label=_('Open'))
        said.connect('button-clicked',
                     lambda _t: self.open_order(order['id']))
        (toast or self._win._add_toast)(said)

    def add_here(self):
        item = self.item_here()
        if item is None:
            self._win._toast(_('Open a Bible or a creed to add it to an '
                               'order of service'))
            return
        self.add_items([item])

    def _on_present_menu_clicked(self, _row):
        self._win._menu_split.set_show_sidebar(False)
        self.open_order()
