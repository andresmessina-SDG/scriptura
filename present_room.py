"""The window the room sees: one slide and nothing else.

`SlideArea` draws a slide at whatever size it is given; the leader's window
uses it for its small pictures too. `RoomWindow` fills a screen with one. When
that is the only screen, the leader works from it as well, so it has a strip
of buttons at the foot and a place to type a reference, out of sight until
asked for.
"""
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GLib, Gtk

import motion
import slides
from a11y import set_accessible_label
from gtk_utils import release_tree
from i18n import _

_NEXT = {Gdk.KEY_Right, Gdk.KEY_Down, Gdk.KEY_Page_Down, Gdk.KEY_KP_Page_Down,
         Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter}
_PREV = {Gdk.KEY_Left, Gdk.KEY_Up, Gdk.KEY_Page_Up, Gdk.KEY_KP_Page_Up,
         Gdk.KEY_BackSpace}
#: What the leader's window leaves to its own list and buttons.
_FOR_WIDGETS = {Gdk.KEY_Down, Gdk.KEY_Up, Gdk.KEY_space, Gdk.KEY_Return,
                Gdk.KEY_KP_Enter, Gdk.KEY_BackSpace}


def turn(control, keyval, state, widgets_first=False):
    """Do what a key asks of the presentation; True if it asked anything.
    A clicker is a keyboard: most send Page Down and Page Up, and B or a full
    stop for a black screen."""
    if state & (Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK):
        return False
    show = control.show
    if keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
        control.nudge(1)
        return True
    if keyval in (Gdk.KEY_minus, Gdk.KEY_underscore, Gdk.KEY_KP_Subtract):
        control.nudge(-1)
        return True
    if state & Gdk.ModifierType.CONTROL_MASK:
        return False
    if control.typed and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
        control.go_typed()
        return True
    if widgets_first and keyval in _FOR_WIDGETS:
        return False
    key = chr(Gdk.keyval_to_unicode(Gdk.keyval_to_lower(keyval)) or 0)
    if keyval in _NEXT:
        show.next()
    elif keyval in _PREV:
        show.prev()
    elif keyval == Gdk.KEY_Home:
        show.home()
    elif keyval == Gdk.KEY_End:
        show.end()
    elif key in ('b', '.'):
        show.toggle_blank('black')
    elif key in ('w', ','):
        show.toggle_blank('empty')
    elif key == 'n':
        show.next_verse()
    elif key == 'v':
        control.set_look(one_verse=not show.style.one_verse)
    elif key == 'p':
        control.set_look(second=not show.style.second)
    elif key.isdecimal():
        control.digit(int(key))
    else:
        return False
    return True


class SlideArea(Gtk.Widget):
    """A slide, as wide as it is given and as tall as the screen's shape
    makes that. `fill` takes any height too."""
    __gtype_name__ = 'ScripturaSlideArea'

    def __init__(self, fill=False, width=0):
        super().__init__(overflow=Gtk.Overflow.HIDDEN,
                         accessible_role=Gtk.AccessibleRole.IMG)
        self._fill, self._width = fill, width
        self._slide, self._style, self._blank = None, slides.Style(), ''

    def show_slide(self, slide, style, blank=''):
        self._slide, self._style, self._blank = slide, style, blank
        words = slide.words() if slide is not None and not blank else ''
        set_accessible_label(self, words or _('Blank slide'))
        self.queue_resize()
        self.queue_draw()

    def do_get_request_mode(self):
        return (Gtk.SizeRequestMode.CONSTANT_SIZE if self._fill
                else Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH)

    def do_measure(self, orientation, for_size):
        if self._fill:
            return 0, 0, -1, -1
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._width, self._width, -1, -1
        wide = max(for_size, self._width)
        tall = round(wide * slides.H / self._style.width)
        return tall, tall, -1, -1

    def do_snapshot(self, snap):
        slides.snapshot(self._slide, snap, self.get_width(), self.get_height(),
                        self._style, self._blank)


class RoomWindow(Gtk.Window):
    """`alone` when there is no other screen for the leader."""
    #: The strip shows while the pointer is this near the bottom.
    _NEAR = 150

    def __init__(self, control, alone):
        super().__init__(title=_('Presentation'), decorated=False)
        self._control, self._alone = control, alone
        self._area = SlideArea(fill=True)
        self._area.set_cursor(Gdk.Cursor.new_from_name('none'))
        overlay = Gtk.Overlay(child=self._area)
        self.set_child(overlay)
        self._strip: Any = None
        self._jump: Any = None
        if alone:
            self._build_strip(overlay)
            self._build_jump(overlay)
            move = Gtk.EventControllerMotion()
            move.connect('motion', self._on_motion)
            move.connect('enter', self._on_motion)
            self.add_controller(move)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        click = Gtk.GestureClick(button=0)
        click.connect('released', self._on_click)
        self._area.add_controller(click)
        self.connect('close-request', self._on_close)
        self._area.connect('notify::scale-factor', lambda *_a: self.refresh())
        control.show.watch(self.refresh)
        self.refresh()

    # ── What it shows ────────────────────────────────────────────────────
    def refresh(self):
        show = self._control.show
        self._area.show_slide(show.slide, show.style, show.blank)
        if self._strip is None:
            return
        self._quiet = True
        self._blank_btn.set_active(show.blank == 'black')
        self._numbers_btn.set_active(show.style.numbers)
        self._one_btn.set_active(show.style.one_verse)
        item = show.items[show.item] if show.items else {}
        self._second_btn.set_visible(bool(item.get('second')))
        self._second_btn.set_active(show.style.second)
        self._quiet = False

    def do_size_allocate(self, width, height, baseline):
        Gtk.Window.do_size_allocate(self, width, height, baseline)
        self._control.screen_shape(width, height)

    # ── Keys and clicks ──────────────────────────────────────────────────
    def _on_key(self, _ctl, keyval, _code, state):
        if self._jump is not None and self._jump.get_reveal_child():
            if keyval == Gdk.KEY_Escape:
                self._show_jump(False)
                return True
            return False
        if keyval == Gdk.KEY_Escape:
            self._control.end()
            return True
        if (keyval in (Gdk.KEY_l, Gdk.KEY_L)
                and state & Gdk.ModifierType.CONTROL_MASK):
            if self._jump is not None:
                self._show_jump(True)
            else:
                self._control.focus_entry()
            return True
        return turn(self._control, keyval, state)

    def _on_click(self, gesture, _n, _x, _y):
        if self._jump is not None and self._jump.get_reveal_child():
            self._show_jump(False)
        elif gesture.get_current_button() == Gdk.BUTTON_PRIMARY:
            self._control.show.next()
        elif gesture.get_current_button() == Gdk.BUTTON_SECONDARY:
            self._control.show.prev()

    def _on_close(self, _w):
        self._control.end()
        return True

    def say(self, text):
        """A line over the slide for a few seconds, at the top, where the
        words are not."""
        note = Gtk.Label(label=text, wrap=True, max_width_chars=90,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
                         margin_top=24, can_target=False)
        for css in ('osd', 'present-said'):
            note.add_css_class(css)
        overlay = self.get_child()
        overlay.add_overlay(note)

        def gone():
            if note.get_parent() is overlay:
                overlay.remove_overlay(note)
            return GLib.SOURCE_REMOVE
        GLib.timeout_add_seconds(5, gone)

    def shut(self):
        self._control.show.unwatch(self.refresh)
        self.destroy()
        GLib.idle_add(release_tree, self)

    # ── One screen: the leader's strip ───────────────────────────────────
    def _build_strip(self, overlay):
        self._quiet = False
        control = self._control
        strip = Gtk.Box(spacing=2)
        for css in ('osd', 'toolbar', 'present-controls'):
            strip.add_css_class(css)

        def button(child, tip, act, toggle=False):
            btn = Gtk.ToggleButton() if toggle else Gtk.Button()
            if isinstance(child, str):
                btn.set_icon_name(child)
            else:
                btn.set_child(child)
            btn.add_css_class('flat')
            btn.set_tooltip_text(tip)
            btn.set_focusable(False)        # Space turns the slide
            set_accessible_label(btn, tip)
            if toggle:
                btn.connect('toggled', lambda b: None if self._quiet
                            else act(b.get_active()))
            else:
                btn.connect('clicked', lambda _b: act())
            strip.append(btn)
            return btn

        def rule():
            strip.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        button('scriptura-go-previous-symbolic', _('Previous'),
               lambda: control.show.prev())
        button('scriptura-go-next-symbolic', _('Next'),
               lambda: control.show.next())
        self._blank_btn = button(
            'scriptura-weather-clear-night-symbolic', _('Black screen (B)'),
            lambda _on: control.show.toggle_blank('black'), toggle=True)
        rule()
        self._numbers_btn = button(
            'scriptura-view-list-ordered-symbolic', _('Verse numbers'),
            lambda on: control.set_look(numbers=on), toggle=True)
        glyph = Gtk.Label(label='V')
        glyph.add_css_class('present-verse-glyph')
        self._one_btn = button(
            glyph, _('One verse on a slide'),
            lambda on: control.set_look(one_verse=on), toggle=True)
        self._second_btn = button(
            'scriptura-view-dual-symbolic', _('Both Bibles'),
            lambda on: control.set_look(second=on), toggle=True)
        button('scriptura-weather-clear-symbolic', _('Paper, night or plain'),
               control.next_look)
        rule()
        button('scriptura-zoom-out-symbolic', _('Smaller text'),
               lambda: control.nudge(-1))
        button('scriptura-zoom-in-symbolic', _('Larger text'),
               lambda: control.nudge(1))
        rule()
        button('scriptura-window-close-symbolic', _('End the presentation'),
               control.end)
        self._strip = Gtk.Revealer(
            child=strip, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
            margin_bottom=28, reveal_child=False,
            transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
            transition_duration=motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._strip)
        overlay.add_overlay(self._strip)

    def _on_motion(self, _ctl, _x, y):
        near = y > self.get_height() - self._NEAR
        if near == self._strip.get_reveal_child():
            return
        self._strip.set_reveal_child(near)
        self._area.set_cursor(None if near else
                              Gdk.Cursor.new_from_name('none'))

    # ── One screen: going to a passage ───────────────────────────────────
    def _build_jump(self, overlay):
        entry = Gtk.Entry(placeholder_text=_('John 3:16–18'), width_chars=24)
        set_accessible_label(entry, _('Go to a passage'))
        entry.connect('activate', self._on_jump)
        entry.connect('changed', lambda e: e.remove_css_class('error'))
        box = Gtk.Box()
        for css in ('osd', 'toolbar', 'present-controls'):
            box.add_css_class(css)
        box.append(entry)
        self._entry = entry
        self._jump = Gtk.Revealer(
            child=box, halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
            margin_top=28, reveal_child=False,
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
            transition_duration=motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._jump)
        overlay.add_overlay(self._jump)

    def _show_jump(self, on):
        self._jump.set_reveal_child(on)
        self._entry.set_text('')
        if on:
            self._entry.grab_focus()
        else:
            self.set_focus(None)

    def _on_jump(self, entry):
        if self._control.jump(entry.get_text()):
            self._show_jump(False)
        else:
            entry.add_css_class('error')
