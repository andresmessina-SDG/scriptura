"""Small GTK helpers shared across the UI."""
import logging
import struct
import weakref
from collections.abc import Callable

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import (
    Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gtk, Pango, PangoCairo,
)

import motion


class DelayedSpinner:
    """Show a spinner only when an operation outlasts the perception
    threshold (motion.SPINNER_DELAY_MS) — a fast local op finishing under
    it never flashes an indicator it didn't need.

    `start()` arms the threshold timer; `stop()` cancels a pending show
    and hides the spinner. Call `stop()` on completion *and* on teardown
    paths, so a late timer can't spin a surface that has already moved on.
    """

    def __init__(self, spinner: Gtk.Spinner,
                 delay_ms: int = motion.SPINNER_DELAY_MS) -> None:
        self._spinner = spinner
        self._delay_ms = delay_ms
        self._timer = 0

    def start(self) -> None:
        if self._timer:
            return  # already armed; don't push the threshold out
        self._timer = GLib.timeout_add(self._delay_ms, self._show)

    def _show(self) -> bool:
        self._timer = 0
        self._spinner.set_visible(True)
        self._spinner.start()
        return bool(GLib.SOURCE_REMOVE)

    def stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._spinner.stop()
        self._spinner.set_visible(False)


class DelayedPulse:
    """DelayedSpinner's rule for a busy indicator the app draws itself.

    The spoken-reading controls report their fetch on the progress line they
    already own — a pulsing band under the toolbar, a sweep around the Today
    disc — so there is no Gtk.Spinner to show and hide. The timing is the
    same: `show` runs once when an operation outlasts the perception
    threshold, `tick` follows it immediately and then every `interval_ms`,
    and `stop()` calls `hide`. An operation that finishes under the threshold
    leaves the surface untouched.

    The pulse is not suppressed under reduced motion. A busy indicator has no
    end state to collapse to, and Gtk.Spinner does the same.
    """

    def __init__(self, show, tick, hide,
                 delay_ms: int = motion.SPINNER_DELAY_MS,
                 interval_ms: int = 80) -> None:
        self._show = show
        self._tick = tick
        self._hide = hide
        self._delay_ms = delay_ms
        self._interval_ms = interval_ms
        self._timer = 0

    def start(self) -> None:
        if self._timer:
            return  # already armed; don't push the threshold out
        self._timer = GLib.timeout_add(self._delay_ms, self._begin)

    def _begin(self) -> bool:
        self._show()
        self._tick()
        self._timer = GLib.timeout_add(self._interval_ms, self._pulse)
        return bool(GLib.SOURCE_REMOVE)

    def _pulse(self) -> bool:
        self._tick()
        return bool(GLib.SOURCE_CONTINUE)

    def stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._hide()


def fade_in(widget: Gtk.Widget) -> None:
    """Fade freshly swapped panel content up from transparent so it reads
    as arriving rather than popping (DURATION_MICRO, EASE_FADE) — for the
    satellite panels' result swaps, never the reading text.

    A fade already playing on the widget is left to finish: rapid swaps
    (holding a verse-step key) coalesce into one fade instead of pinning
    the panel at low opacity by restarting from 0 every few frames.
    Adw.TimedAnimation follows gtk-enable-animations, so reduced motion
    collapses this to the instant swap.
    """
    prev = getattr(widget, '_fade_anim', None)
    if prev is not None and prev.get_state() == Adw.AnimationState.PLAYING:
        return
    widget.set_opacity(0.0)
    target = Adw.PropertyAnimationTarget.new(widget, 'opacity')
    anim = Adw.TimedAnimation.new(
        widget, 0.0, 1.0, motion.DURATION_MICRO, target)
    anim.set_easing(motion.EASE_FADE)
    setattr(widget, '_fade_anim', anim)
    anim.play()

    # Stall-safety (mirrors the chrome strip's force_finish): a frame
    # clock that never ticks (broadway headless, GUIDANCE §3) would
    # otherwise pin the content invisible at opacity 0. One timer per
    # animation — coalesced calls return above without adding more.
    def _force_done() -> int:
        if anim.get_state() == Adw.AnimationState.PLAYING:
            anim.skip()
        return int(GLib.SOURCE_REMOVE)

    GLib.timeout_add(motion.DURATION_MICRO + 500, _force_done)


#: How far in from the ends of the popover's side its arrow must stay: the
#: largest corner radius we give a popover (the speed sheet's 18px; Adwaita's
#: is 12) plus half of GTK's 24px arrow base, and 2px to spare.
ARROW_INSET = 32
_arrow_guard_on = False


def keep_popover_arrows_on_body() -> None:
    """Keep every popover's arrow on the straight part of its side.

    A popover whose anchor sits near a screen edge is slid back onto the
    screen, but GTK leaves the arrow on the anchor: within 8px of the edge
    it floats free of the body, and within about 30px it sits on the
    rounded corner. Where the window is, and so how near an edge an anchor
    sits, Wayland does not say, so this checks after GTK has placed the
    popover and, when the arrow would miss, points it at the nearest place
    on the body's straight edge instead. Installed once for the whole app,
    so popovers GTK makes for menu buttons are covered too."""
    global _arrow_guard_on
    if _arrow_guard_on:
        return
    _arrow_guard_on = True
    GObject.add_emission_hook(Gtk.Widget, 'realize', _on_widget_realize)


def _on_widget_realize(widget, *_args) -> bool:
    if isinstance(widget, Gtk.Popover) and widget.get_surface() is not None:
        # A weak reference: the surface holding the popover itself kept
        # every popover the app ever showed alive.
        widget.get_surface().connect('layout', _on_surface_layout,
                                     weakref.ref(widget))
        if not getattr(widget, '_arrow_unmap', False):
            widget._arrow_unmap = True      # once, not on every showing
            widget.connect('unmap', _restore_pointing)
    return True     # keep the hook


def _on_surface_layout(surface, w, h, ref) -> None:
    pop = ref()
    if pop is not None:
        _on_popover_layout(surface, w, h, pop)


def _restore_pointing(pop: Gtk.Popover) -> None:
    """Give back the anchor the popover's owner set, so the next showing
    starts from it rather than from the last correction."""
    saved = getattr(pop, '_arrow_saved', None)
    if saved is not None:
        pop._arrow_saved = None
        pop.set_pointing_to(saved[1] if saved[0] else None)
    pop._arrow_fixes = 0


def _on_popover_layout(surface, _w, _h, pop: Gtk.Popover) -> None:
    if not pop.get_has_arrow() or not pop.get_mapped():
        return
    fixes = getattr(pop, '_arrow_fixes', 0)
    if fixes >= 3:
        return      # never chase a layout that will not settle
    target = arrow_target(pop, surface)
    if target is None:
        return
    if getattr(pop, '_arrow_saved', None) is None:
        pop._arrow_saved = pop.get_pointing_to()
    pop._arrow_fixes = fixes + 1
    pop.set_pointing_to(target)


def arrow_target(pop: Gtk.Popover, surface) -> Gdk.Rectangle | None:
    """The anchor, in the parent's coordinates, that keeps the arrow on the
    body's straight edge, or None when it is there already."""
    parent = pop.get_parent()
    native = parent.get_native() if parent is not None else None
    contents = pop.get_first_child()
    while contents is not None and contents.get_css_name() != 'contents':
        contents = contents.get_next_sibling()
    if native is None or contents is None:
        return None
    ok, rect = pop.get_pointing_to()
    if not ok:
        rect = Gdk.Rectangle()
        rect.x, rect.y = 0, 0
        rect.width, rect.height = parent.get_width(), parent.get_height()
    # Everything in the parent's surface, where the popup is placed.
    ok, at = parent.compute_point(native, Graphene.Point().init(rect.x, rect.y))
    found, body = contents.compute_bounds(pop)
    if not ok or not found:
        return None
    nx, ny = native.get_surface_transform()
    sx, sy = pop.get_surface_transform()
    ax, ay = at.x + nx, at.y + ny
    left = surface.get_position_x() + sx + body.get_x()
    top = surface.get_position_y() + sy + body.get_y()
    right, bottom = left + body.get_width(), top + body.get_height()
    cx, cy = ax + rect.width / 2, ay + rect.height / 2
    if cy <= top or cy >= bottom:       # arrow on the top or bottom side
        tip, lo, hi = cx, left + ARROW_INSET, right - ARROW_INSET
    elif cx <= left or cx >= right:     # arrow on the left or right side
        tip, lo, hi = cy, top + ARROW_INSET, bottom - ARROW_INSET
    else:
        return None                     # the body covers the anchor
    goal = (lo + hi) / 2 if lo > hi else min(max(tip, lo), hi)
    shift = round(goal - tip)
    if shift == 0:
        return None
    new = Gdk.Rectangle()
    if cy <= top or cy >= bottom:
        new.x, new.y = round(rect.x + rect.width / 2 + shift), rect.y
        new.width, new.height = 1, rect.height
    else:
        new.x, new.y = rect.x, round(rect.y + rect.height / 2 + shift)
        new.width, new.height = rect.width, 1
    return new


def shorten_choice(drop: Gtk.DropDown) -> None:
    """Let `drop` be narrower than the name it shows, which it cuts with an
    ellipsis and gives whole in its tooltip and its list."""
    factory = Gtk.SignalListItemFactory()
    factory.connect('setup', lambda _f, item: item.set_child(
        Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)))
    factory.connect('bind', lambda _f, item: item.get_child().set_label(
        item.get_item().get_string()))
    show_whole_names(drop)
    drop.set_factory(factory)

    def tip(*_a):
        item = drop.get_selected_item()
        drop.set_tooltip_text(item.get_string() if item else None)
    drop.connect('notify::selected-item', tip)
    tip()


def show_whole_names(row: Adw.ComboRow | Gtk.DropDown) -> None:
    """Let `row`'s list be as wide as its longest name.

    Adwaita cuts each one at twenty letters, and the two Orthodox calendars
    read the same up to there: «Ortodoxo (calendario …», twice.
    """
    def ticked(item) -> float:
        return 1.0 if item.get_item() is row.get_selected_item() else 0.0

    def setup(_factory, item):
        box = Gtk.Box(spacing=6)
        box.append(Gtk.Label(xalign=0, hexpand=True))
        tick = Gtk.Image.new_from_icon_name('scriptura-object-select-symbolic')
        box.append(tick)
        item.set_child(box)
        row.connect('notify::selected-item',
                    lambda *_a: tick.set_opacity(ticked(item)))

    def bind(_factory, item):
        item.get_child().get_first_child().set_label(
            item.get_item().get_string())
        item.get_child().get_last_child().set_opacity(ticked(item))

    factory = Gtk.SignalListItemFactory()
    factory.connect('setup', setup)
    factory.connect('bind', bind)
    row.set_list_factory(factory)


def text_scale(widget: Gtk.Widget) -> float:
    """How much the desktop's text scaling (GNOME's Large Text) enlarges
    type in `widget`: its font resolution over the 96 dpi a drawing is
    planned at. 1.0 when no resolution is set."""
    dpi = PangoCairo.context_get_resolution(widget.get_pango_context())
    return dpi / 96.0 if dpi > 0 else 1.0


class ReadingLabel(Gtk.Label):
    """Words to read, drag over and copy, that are no field: Tab passes over
    them, and a click takes the focus only so that Ctrl+C has them.

    `set_focusable(False)` looks like the way to say so and is a trap: a
    selectable label answers that it took the focus whether or not it could,
    and Tab stops there for good."""

    def __init__(self, **props):
        super().__init__(**{'selectable': True, 'wrap': True, **props})
        self.add_css_class('reading-label')     # no text cursor

    def do_focus(self, _direction):
        return False

    def do_grab_focus(self):
        """The page stays: it would scroll to the head of a text longer than
        the window."""
        view = self.get_ancestor(Gtk.Viewport)
        if view is not None:
            view.set_scroll_to_focus(False)
        took = Gtk.Label.do_grab_focus(self)
        if view is not None:
            view.set_scroll_to_focus(True)
        return took


def links_label(links: list[tuple[str, str]], follow: Callable[[str], object],
                css: str, lead: str = '', tail: str = '') -> Gtk.Label:
    """Names that go somewhere, set as a line of text: `links` is (where,
    name), and pressing one calls `follow(where)`. The colour is the style
    sheet's, on the `link` node of `css`, one class or more."""
    label = Gtk.Label(xalign=0, wrap=True)
    label.set_css_classes(css.split())
    names = ' · '.join(
        f'<a href="{GLib.markup_escape_text(where)}"><span underline="none">'
        f'{GLib.markup_escape_text(name)}</span></a>' for where, name in links)
    label.set_markup(GLib.markup_escape_text(lead) + names
                     + GLib.markup_escape_text(tail))

    def activate(_label: Gtk.Label, where: str) -> bool:
        follow(where)
        return True

    label.connect('activate-link', activate)
    return label


def clear_text(view: Gtk.TextView) -> None:
    """Empty a text view, its anchored buttons first.

    GTK takes an anchored widget down in the middle of deleting the text.
    With the pointer resting on one, the view is told that the pointer moved,
    asks the half-deleted text for its selection, and the app crashes.
    """
    buf = view.get_buffer()
    text = buf.get_slice(*buf.get_bounds(), True)
    at = text.find('\ufffc')
    while at >= 0:
        remove_anchored(view, buf.get_iter_at_offset(at).get_child_anchor())
        at = text.find('\ufffc', at + 1)
    buf.set_text('')


def remove_anchored(view: Gtk.TextView,
                    anchor: Gtk.TextChildAnchor | None) -> None:
    for widget in (anchor.get_widgets() if anchor else ()):
        view.remove(widget)


def clear_children(widget: Gtk.Widget) -> None:
    """Remove every child of a Gtk.Box / Gtk.ListBox / Gtk.FlowBox.

    GTK4 dropped GtkContainer's foreach / remove-all sweep, so callers
    otherwise hand-roll this get_first_child / get_next_sibling walk — and
    the next sibling must be cached before the removal or the walk breaks.
    """
    child = widget.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        widget.remove(child)
        child = nxt


def release_tree(widget: Gtk.Widget) -> None:
    """Drop every signal handler in a tree that is being thrown away.

    A handler that captures a widget of its own tree makes a cycle through
    GTK that Python's collector cannot break while GTK holds the tree: the
    study menu and the book picker kept every copy they had ever built,
    about 15 MB a minute in random use. Call it only on a tree that will
    not be shown again."""
    for controller in list(widget.observe_controllers()):
        GObject.signal_handlers_destroy(controller)
    GObject.signal_handlers_destroy(widget)
    child = widget.get_first_child()
    while child is not None:
        release_tree(child)
        child = child.get_next_sibling()


def free_when_closed(pop: Gtk.Popover, unparent_later: bool = False) -> None:
    """Unparent a one-time popover when it closes, then release its tree.

    The release waits for an idle, so a handler that closed the popover
    finishes first. `unparent_later` holds the unparent for the idle too,
    for a popover closed by a row inside it."""
    def release(p: Gtk.Popover) -> bool:
        if p.get_parent() is not None:
            p.unparent()
        release_tree(p)
        return bool(GLib.SOURCE_REMOVE)

    def closed(p: Gtk.Popover) -> None:
        if not unparent_later:
            p.unparent()
        GLib.idle_add(release, p)
    pop.connect('closed', closed)


def iter_at_location(view: Gtk.TextView, x: int,
                     y: int) -> tuple[bool, Gtk.TextIter]:
    """`Gtk.TextView.get_iter_at_location`, without the GTK 4.22 abort.

    When y falls in the space below a line's text (`pixels-below-lines`),
    GTK takes the line's full byte count, hidden text included, and walks
    that many VISIBLE bytes. On a line that hides anything (a footnote
    marker, a heading's newline) the walk runs into the next line and GTK
    kills the process:

        Gtk-ERROR: Byte index 849 is off the end of the line
        #7  iter_set_from_byte_offset
        #8  gtk_text_iter_set_visible_line_index
        #10 gtk_text_layout_get_iter_at_position
        #11 gtk_text_view_get_iter_at_location
        #26 gtk_event_controller_motion_handle_event

    For a point in that space on such a line, answer what GTK answers on a
    line that hides nothing: outside, at the line's end.
    """
    line, _top = view.get_line_at_y(y)
    nxt = line.copy()
    nxt.forward_line()
    buf = view.get_buffer()
    # get_text omits embedded widgets/images even when include_hidden_chars
    # is True. GTK counts their replacement characters in the byte offset,
    # so a hidden child anchor needs the same guard as a hidden footnote.
    if buf.get_slice(line, nxt, True) == buf.get_slice(line, nxt, False):
        return _gtk_iter_at_location(view, x, y)
    end = line.copy()
    if not end.ends_line():
        end.forward_to_line_end()
    last = nxt.copy()
    while last.backward_char() and last.compare(line) >= 0:
        if buf.get_slice(last, nxt, False):
            break                       # the line's last visible character
    else:
        return False, end               # nothing on the line is visible
    rect = view.get_cursor_locations(last)[0]
    if y >= rect.y + rect.height:
        return False, end
    return _gtk_iter_at_location(view, x, y)


def _gtk_iter_at_location(view: Gtk.TextView, x: int,
                          y: int) -> tuple[bool, Gtk.TextIter]:
    found, it = Gtk.TextView.get_iter_at_location(view, x, y)
    return found, it


def file_dialog_failed(err: GLib.Error) -> bool:
    """True when a Gtk.FileDialog failed, False when the reader closed it.

    Both arrive as the same GLib.Error from `*_finish`. A failure is what a
    desktop with no file-chooser portal gives (a bare tiling WM, say), and
    treating it as a cancel left the button doing nothing at all.
    """
    if (err.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED)
            or err.matches(Gtk.DialogError.quark(), Gtk.DialogError.CANCELLED)
            or err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED)):
        return False
    logging.getLogger('scriptura.dialogs').warning(
        'file dialog failed: %s', err.message)
    return True


class Autosave:
    """Debounced write-behind for a field the reader is typing in.

    The reader never presses Save. Every edit calls `schedule()`, which
    restarts a single timer; the write happens once typing pauses. Leaving
    the field, closing the editor and closing the window all `flush()`,
    so the last few keystrokes are never the ones that go missing.

    Debouncing is not a nicety here. A store write is a whole-file
    json.dump + fsync + os.replace, and saving per keystroke would pay
    that for every letter. `motion.AUTOSAVE_DELAY_MS` is the pause it
    waits for.

    `flush()` writes only when a write is actually pending, so the focus
    handlers can call it freely — a reader tabbing through a form they
    did not edit rewrites nothing. `cancel()` drops a pending write
    without performing it, which is what deleting the thing being edited
    wants.
    """

    def __init__(self, save, delay_ms: int = motion.AUTOSAVE_DELAY_MS):
        self._save = save
        self._delay = delay_ms
        self._source: int | None = None

    @property
    def pending(self) -> bool:
        return self._source is not None

    def schedule(self) -> None:
        """Note an edit: (re)start the timer."""
        self.cancel()
        self._source = GLib.timeout_add(self._delay, self._fire)

    def _fire(self) -> int:
        self._source = None
        self._save()
        return int(GLib.SOURCE_REMOVE)

    def flush(self) -> None:
        """Write now if a write is pending; otherwise do nothing."""
        if self._source is None:
            return
        self.cancel()
        self._save()

    def cancel(self) -> None:
        """Drop a pending write without performing it."""
        if self._source is not None:
            GLib.source_remove(self._source)
            self._source = None


class ProportionalPaned(Gtk.Paned):
    """Gtk.Paned that scales both panes proportionally on window resize.

    Stock GtkPaned drifts whenever a child temporarily hits its minimum size
    during a shrink (window snap, corner snap, edge drag, or narrow-mode
    collapse). Calling `set_position` inside `do_size_allocate` while both
    `resize-start-child` and `resize-end-child` are True makes GtkPaned scale
    the position a second time and emit `notify::position` back into drag
    listeners — squeezing one pane to its minimum on shrink and the other on
    expand.

    Here the paned keeps the reader's intended split ratio (`_fraction`) as
    the source of truth:
    - `resize-start-child=False, resize-end-child=True` stops GtkPaned from
      double-scaling `position` during allocation.
    - `do_size_allocate` computes `round((total - handle) * _fraction)`,
      clamps it temporarily against child minimum sizes without mutating
      `_fraction`, and wraps the whole allocation (including chaining up to
      `Gtk.Paned.do_size_allocate`) in `_applying = True`.
    - `_record_drag` updates `_fraction` only when the user actually drags
      the handle while both children are visible and the total size has not
      changed.
    - Double-clicking the divider handle resets to `default_fraction`.
    """

    __gtype_name__ = 'ScripturaProportionalPaned'

    _MIN_FRACTION = 0.2
    _MAX_FRACTION = 0.8

    def __init__(self, *, fraction: float = 0.5,
                 min_fraction: float = 0.2,
                 max_fraction: float = 0.8, **kwargs):
        super().__init__(**kwargs)
        self._default_fraction = float(fraction)
        self._fraction = float(fraction)
        self._min_fraction = float(min_fraction)
        self._max_fraction = float(max_fraction)
        self._applying = False
        self._last_size = 0
        # Keep start non-resizing so GtkPaned uses our exact set_position()
        # without re-scaling it on window size changes.
        self.set_resize_start_child(False)
        self.set_resize_end_child(True)
        self.connect('notify::position', self._record_drag)
        self._attach_double_click_reset()

    def _separator(self):
        """Return GtkPaned's internal separator handle widget, if present."""
        start, end = self.get_start_child(), self.get_end_child()
        child = self.get_first_child()
        while child is not None:
            if child.get_css_name() == 'separator' or (
                    child is not start and child is not end):
                return child
            child = child.get_next_sibling()
        return None

    def _attach_double_click_reset(self):
        sep = self._separator()
        if sep is None:
            return
        click = Gtk.GestureClick(button=1)
        click.connect('pressed', self._on_handle_pressed)
        sep.add_controller(click)

    def _on_handle_pressed(self, _gesture, n_press, _x, _y):
        if n_press == 2 and self._both_visible():
            self.set_fraction(self._default_fraction)

    def _axis_size(self) -> int:
        if self.get_orientation() == Gtk.Orientation.HORIZONTAL:
            return int(self.get_width())
        return int(self.get_height())

    def _handle_size(self) -> int:
        sep = self._separator()
        if sep is None:
            return 1
        return max(0, int(sep.measure(self.get_orientation(), -1)[0]))

    def _both_visible(self) -> bool:
        start, end = self.get_start_child(), self.get_end_child()
        return (start is not None and end is not None
                and start.get_visible() and end.get_visible())

    def _available(self, total: int) -> int:
        return max(1, total - self._handle_size())

    def _child_mins(self) -> tuple[int, int]:
        ori = self.get_orientation()
        start, end = self.get_start_child(), self.get_end_child()
        min1 = (0 if self.get_shrink_start_child() or start is None
                else int(start.measure(ori, -1)[0]))
        min2 = (0 if self.get_shrink_end_child() or end is None
                else int(end.measure(ori, -1)[0]))
        return min1, min2

    def _clamped_target(self, total: int) -> int:
        avail = self._available(total)
        target = round(avail * self._fraction)
        min1, min2 = self._child_mins()
        hi = max(min1, avail - min2)
        return min(max(target, min1), hi)

    def _record_drag(self, *_args) -> None:
        if self._applying or not self._both_visible():
            return
        total = self._axis_size()
        if total <= 0 or total != self._last_size:
            return
        avail = self._available(total)
        self._fraction = min(max(self.get_position() / avail, 0.0), 1.0)

    @property
    def fraction(self) -> float:
        """The reader's split, whatever a narrow window clamps it to."""
        return self._fraction

    def nudge_fraction(self, delta: float) -> None:
        """Move the divider by `delta` of the available size, clamped.

        Starts from the currently visible ratio when `_fraction` is
        temporarily clamped at a narrow width, so every keypress moves
        visibly instead of spending presses inside the clamped zone."""
        total = self._axis_size()
        if total > 0 and self._both_visible():
            avail = self._available(total)
            current = self._clamped_target(total) / avail
        else:
            current = self._fraction
        self.set_fraction(current + delta)

    def set_fraction(self, fraction: float) -> None:
        """Store a clamped fraction and re-run the allocation.

        Clamped against the children's own minimum sizes as well as the
        fixed stops, so keyboard nudges never run past what GTK will honor."""
        lo, hi = self._min_fraction, self._max_fraction
        total = self._axis_size()
        if total > 0 and self._both_visible():
            avail = self._available(total)
            min1, min2 = self._child_mins()
            lo = max(lo, min1 / avail)
            hi = min(hi, (avail - min2) / avail)
        self._fraction = min(max(float(fraction), lo), max(lo, hi))
        self.queue_allocate()

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        total = (width if self.get_orientation() == Gtk.Orientation.HORIZONTAL
                 else height)
        self._applying = True
        try:
            if total > 0 and self._both_visible():
                target = self._clamped_target(total)
                if self.get_position() != target:
                    self.set_position(target)
            Gtk.Paned.do_size_allocate(self, width, height, baseline)
            self._last_size = total
        finally:
            self._applying = False


_JPEG_SOF_MARKERS = frozenset((
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
))


def _image_size_from_header(path: str) -> tuple[int, int] | None:
    """Read (width, height) from PNG, WebP, or JPEG file headers without
    spawning an external image-loader process."""
    try:
        with open(path, 'rb') as f:
            head = f.read(32)
            if (len(head) >= 24 and head[:8] == b'\x89PNG\r\n\x1a\n'
                    and head[12:16] == b'IHDR'):
                w, h = struct.unpack('>II', head[16:24])
                return (w, h) if w > 0 and h > 0 else None
            if len(head) >= 30 and head[:4] == b'RIFF' and head[8:12] == b'WEBP':
                chunk = head[12:16]
                if chunk == b'VP8 ' and head[23:26] == b'\x9d\x01\x2a':
                    w, h = struct.unpack('<HH', head[26:30])
                    w, h = w & 0x3FFF, h & 0x3FFF
                    return (w, h) if w > 0 and h > 0 else None
                if chunk == b'VP8L' and head[20] == 0x2F:
                    b0, b1, b2, b3 = head[21:25]
                    w = 1 + (((b1 & 0x3F) << 8) | b0)
                    h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
                    return (w, h) if w > 0 and h > 0 else None
                if chunk == b'VP8X':
                    w = 1 + int.from_bytes(head[24:27], 'little')
                    h = 1 + int.from_bytes(head[27:30], 'little')
                    return (w, h) if w > 0 and h > 0 else None
                return None
            if len(head) >= 2 and head[:2] == b'\xff\xd8':
                f.seek(2)
                while True:
                    b = f.read(1)
                    while b == b'\xff':
                        b = f.read(1)
                    if not b:
                        return None
                    marker = b[0]
                    if marker == 0xD9 or marker == 0xDA:  # EOI / SOS
                        return None
                    if marker == 0x01 or 0xD0 <= marker <= 0xD8:
                        continue
                    raw_len = f.read(2)
                    if len(raw_len) < 2:
                        return None
                    seg_len = struct.unpack('>H', raw_len)[0]
                    if seg_len < 2:
                        return None
                    if marker in _JPEG_SOF_MARKERS:
                        sof = f.read(5)
                        if len(sof) < 5:
                            return None
                        h, w = struct.unpack('>HH', sof[1:5])
                        return (w, h) if w > 0 and h > 0 else None
                    f.seek(seg_len - 2, 1)
    except (OSError, struct.error):
        return None
    return None


def image_size(path: str) -> tuple[int, int]:
    """Return `(width, height)` for an image file.

    Parses PNG, WebP, and JPEG headers directly (~40 µs/file) to avoid the
    ~20–30 ms per-file sandboxed loader round-trip in `GdkPixbuf.Pixbuf.get_file_info`,
    falling back to GdkPixbuf for any other format.
    """
    dims = _image_size_from_header(path)
    if dims is not None:
        return dims
    _format, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
    return int(w), int(h)
