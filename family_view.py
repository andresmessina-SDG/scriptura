"""family_view.py — the Family: the Bibles people read, and where they
came from, drawn down the page in time.

The lines, axis, lanes and margin notes are painted; every Bible is a real
button placed over them, so each is focusable, has a sentence for screen
readers, and opens its Card. Arrow keys walk the family: Up to the parent,
Down to the eldest child, Left and Right to the nearest Bible either side.
Hovering or focusing a Bible lights its whole line and dims the rest.

The drawing keeps its size and scrolls inside its frame in a narrow pane,
rather than shrinking its type (the genealogy lesson); a reader who wants it
a little smaller or larger can zoom. The outline is the same family as an indented list, for readers who want it without a drawing.
"""

import functools
import math
from typing import Any

import cairo
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import (Adw, Gdk, GLib, Graphene, Gsk, Gtk, Pango,
                           PangoCairo)

import bible_family
import family_layout as fl
import motion
from family_card import (high_contrast, lift, place_sentences,
                         redraw_on_contrast, short_name)
from family_line import wrap_words
from gtk_utils import text_scale
from i18n import _

DOT = 7.0               # the mark's radius, in the drawing's units
BAR_BELOW = 15          # a range bar's distance under its Bible's mark
#: A range narrower than this is one chart's point: no bar is drawn.
BAR_MIN_W = 4.0
NODE_H = 24
#: The rule under the root, and where it sits with the root folded: the
#: root, eight Bibles before 1611, filled the first screen, and the Bibles
#: people read were further down (2026-09-26).
ROOT_RULE = fl.AXIS_TOP - 52
FOLDED_RULE = 56
FOLD_SHIFT = ROOT_RULE - FOLDED_RULE
#: How far below the rule a line out of the folded root comes to full ink.
STUB_FADE = 44
#: How far the reader can zoom, and one step of it: a little either way. Any
#: smaller and the years could not be read.
ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.8, 1.4, 0.1


def _record(node_id: str) -> dict[str, Any]:
    """The record of a Bible the drawing holds, so one the data has."""
    record = bible_family.node(node_id)
    assert record is not None, node_id
    return record


def _sentence(record, reading, installed):
    """What a screen reader says for a Bible in the Family."""
    line = bible_family.descent(record['id'])
    if len(line) > 1:
        parent, rel = line[1]
        came = (_('Reworded from {name}.') if rel == 'para'
                else _('Revision of {name}.')).format(name=parent['name'])
    else:
        came = bible_family.origin_sentence(record)
    root = record['id'] in bible_family.family_data().get('root', {})
    # Say what the drawing shows: the 1611 KJV wears the 1769 text's mark.
    shown = _record(fl.PLACED_AS.get(record['id'], record['id']))
    where = (_('Before the Line: its spelling cannot be measured.') if root
             else ' '.join(place_sentences(shown)))
    if shown is not record and not root:
        where = _('Placed as {name}: {where}').format(
            name=shown['name'], where=where)
    have = (_('You are reading this.') if reading
            else _('Installed.') if installed else '')
    return ' '.join(p for p in (
        '{}, {}.'.format(record['name'], record.get('year_label',
                                                    record['year'])),
        came, where, have) if p)


def node_year(record):
    """The year after a Bible's name on the drawing: "NASB 1995" says its
    own."""
    year = str(record['year'])
    return '' if year in short_name(record) else year


class _Node(Gtk.Button):
    """One Bible: its mark, short name and year, placed on the drawing."""

    def __init__(self, view, record, x, y):
        super().__init__()
        self.record = record
        self.x, self.y = x, y
        self.add_css_class('flat')
        self.add_css_class('family-node')
        self._view = view
        self.root = record['id'] in bible_family.family_data().get('root', {})
        self.spot = fl.spot(record['id'])
        self.bar_above = False      # its range bar, when one crosses a label
        self.placed_x = None        # where place() last put its left edge
        self.reading = False

        self._dot = Gtk.DrawingArea()
        side = int(DOT * 2 + 8)
        self._dot.set_content_width(side)
        self._dot.set_content_height(side)
        self._dot.set_draw_func(self._draw_dot)
        self._name = Gtk.Label(label=short_name(record))
        self._name.add_css_class('family-node-name')
        self._year = Gtk.Label(label=node_year(record))
        self._year.set_visible(bool(self._year.get_label()))
        self._year.add_css_class('family-node-year')
        self._box = Gtk.Box(spacing=4)
        self.set_child(self._box)
        self.set_left(fl.label_left(x, self.root))

        self.connect('clicked', lambda _b: view._open_card(self))
        motion = Gtk.EventControllerMotion()
        motion.connect('enter', lambda *_a: view._on_hover(self.record['id'], True))
        motion.connect('leave', lambda *_a: view._on_hover(self.record['id'], False))
        self.add_controller(motion)
        focus = Gtk.EventControllerFocus()
        focus.connect('enter', lambda *_a: view._on_focus(self.record['id'], True))
        focus.connect('leave', lambda *_a: view._on_focus(self.record['id'], False))
        self.add_controller(focus)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

    def _on_key(self, _c, kv, _kc, st):
        if st & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        return self._view._walk(self, kv)

    def set_left(self, left):
        """Run the label left of the mark (True) or right of it."""
        self.left = left
        for w in (self._dot, self._name, self._year):
            if w.get_parent() is not None:
                self._box.remove(w)
        for w in ((self._year, self._name, self._dot) if left
                  else (self._dot, self._name, self._year)):
            self._box.append(w)

    def box(self, nat=None):
        """The node's rectangle on the drawing: (x0, y0, x1, y1)."""
        if nat is None:
            nat = self.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        side = DOT * 2 + 8
        pad = 4     # the flat button's own padding, left and right
        x0 = (self.x - nat + pad + side / 2) if self.left \
            else (self.x - pad - side / 2)
        return (x0, self.y - NODE_H / 2, x0 + nat, self.y + NODE_H / 2)

    def label_box(self, nat=None):
        """The rectangle of its name and year alone, not its mark: where a
        line of descent is cut so it never strikes through them."""
        x0, _y0, x1, _y1 = self.box(nat)
        half = (DOT * 2 + 8) / 2
        if self.left:
            x1 = self.x - half
        else:
            x0 = self.x + half
        return (x0, self.y - 8, x1, self.y + 8)

    def place(self, fixed):
        """Put the node so its mark's centre sits on (x, y)."""
        x0, y0, _x1, _y1 = self.box()
        y0 += self._view._dy(self)
        self.placed_x = x0
        if self.get_parent() is fixed:
            fixed.move(self, x0, y0)
        else:
            fixed.put(self, x0, y0)

    def refresh(self, reading, installed):
        self.reading = reading
        self.update_property([Gtk.AccessibleProperty.LABEL],
                             [_sentence(self.record, reading, installed)])
        self._dot.queue_draw()

    def _draw_dot(self, area, cr, w, h):
        cx, cy, r = w / 2, h / 2, DOT - 1.5
        if self.reading:
            accent = Adw.StyleManager.get_default().get_accent_color_rgba()
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 1.0)
            cr.set_line_width(2.0)
            cr.arc(cx, cy, r + 3.5, 0, 2 * math.pi)
            cr.stroke()
        _paint_mark(cr, cx, cy, self.spot, area.get_color())


def _paint_mark(cr, cx, cy, spot, ink):
    """A Bible's mark: filled where charts place it, a ring where Scriptura
    measured it, a dashed ring where only its makers' word is known, a thin
    ring where nothing places it (the root)."""
    r = DOT - 1.5
    kind = spot.kind if spot is not None else None
    # A fresh path: on the poster the marks share one surface with the text,
    # and an arc begun from the last label's point drew a line back to it.
    cr.new_path()
    cr.set_source_rgba(ink.red, ink.green, ink.blue, 1.0)
    if kind == 'band':
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()
        return
    cr.set_line_width(2.0 if kind == 'measured' else 1.4)
    if kind == 'class':
        cr.set_dash([2.0, 2.0])
    cr.arc(cx, cy, r - 0.5, 0, 2 * math.pi)
    cr.stroke()
    cr.set_dash([])


def _overlap(a, b, slack=2):
    return (a[0] < b[2] - slack and b[0] < a[2] - slack
            and a[1] < b[3] - slack and b[1] < a[3] - slack)


def _clashes(node, others, bars=(), widths=None):
    """What `node`'s label would run into: other nodes, and the range bars
    and brackets drawn under other Bibles (a bar through a label reads as a
    strike-through — the RNJB's bracket crossed NASB 2020)."""
    box = node.box(widths.get(node) if widths is not None else None)
    hits = [o for o in others if o is not node
            and _overlap(box, o.box(widths.get(o) if widths is not None else None))]
    hits += [o for o, bar in bars if o is not node and _overlap(box, bar)]
    return hits


def _settle(node, placed, bars=(), widths=None):
    """Find `node` a side for its label clear of those already placed and
    of every bar: its own side, else the other; failing both, flip the
    neighbour it hits (HCSB, a year and a lane from TNIV, took both of
    TNIV's sides)."""
    if not _clashes(node, placed, bars, widths):
        return
    node.set_left(not node.left)
    if not _clashes(node, placed, bars, widths):
        return
    node.set_left(not node.left)
    for other in _clashes(node, placed, widths=widths):
        other.set_left(not other.left)
        if _clashes(other, placed + [node], bars, widths):
            other.set_left(not other.left)


@functools.cache
def _font_desc(serif: bool, bold: bool, italic: bool, size_units: int):
    desc = Pango.FontDescription.from_string(
        'Newsreader' if serif else 'Adwaita Sans')
    desc.set_size(size_units)
    if bold:
        desc.set_weight(Pango.Weight.BOLD)
    if italic:
        desc.set_style(Pango.Style.ITALIC)
    return desc


def _measure(layout, text, base_size, size, bold=True, height=False):
    """How wide (or tall) `text` sets in the sans at `size` of the base:
    bold, as a lane name, unless told otherwise."""
    layout.set_font_description(
        _font_desc(False, bold, False, int(size * base_size)))
    layout.set_width(-1)
    layout.set_text(text, -1)
    return layout.get_pixel_size()[1 if height else 0]


def lane_labels(lanes, measure, floor=0.56):
    """(size, [(lane, lines)]): each lane's name broken to fit its lane,
    and the size that lets every word fit, down to `floor`.
    `measure(text, size)` gives a width in pixels."""
    gap = min((b.x - a.x for a, b in zip(lanes, lanes[1:])), default=80.0)
    size = 0.68
    while size > floor and max(measure(word, size) for lane in lanes
                              for word in lane.name.split()) > gap - 6:
        size -= 0.02
    return size, [(lane, wrap_words(lane.name, gap - 6,
                                     lambda t: measure(t, size)))
                  for lane in lanes]


def _bar(node):
    """The rectangle of the range bar or bracket drawn under a Bible in the
    'by literalness' arrangement, or None."""
    here = node.spot
    if here is None or here.kind not in ('band', 'class'):
        return None
    if node.record['id'] in fl.PLACED_AS:
        # The 1611 KJV wears the 1769 text's place: its bar would be the
        # same bar again, ten rows above.
        return None
    if (here.kind == 'band'
            and fl.line_x(here.high) - fl.line_x(here.low) < BAR_MIN_W):
        return None
    y = node.y + (-BAR_BELOW if node.bar_above else BAR_BELOW)
    return (fl.line_x(here.low) - 3, y - 4, fl.line_x(here.high) + 3, y + 3)


class FamilyView:
    """The drawing and its nodes, in a frame that scrolls both ways."""

    def __init__(self, on_open_card, arrangement='family'):
        self._on_open_card = on_open_card
        self._nodes: dict[str, _Node] = {}
        self._lit: set | None = None
        self._hover_id: str | None = None
        self._focus_id: str | None = None
        self._lineage_cache: dict[str, set[str]] = {}
        self._head_cache: dict[tuple, tuple] = {}
        self._comp_cache: dict[tuple, float] = {}
        self._last = None
        self._arrangement = arrangement
        self._animation = None
        self._pos = fl.positions(arrangement)
        self._edges = fl.edges()
        self._lanes = fl.lanes()
        self._notes = fl.notes()
        self._root_ids = set(bible_family.family_data().get('root', {}))
        # The root starts folded; the pane restores the reader's choice.
        self._root_open = False
        self._fold = 1.0
        self._fold_anim = None
        self.on_root = None
        self._resettle_idle = 0
        self._scroll_idle = 0
        self._scroll_handler = 0

        # The painting is the lines, axis and lane names: presentation, so a
        # screen reader walks the Bibles and notes instead.
        self._area = Gtk.DrawingArea(
            accessible_role=Gtk.AccessibleRole.PRESENTATION)
        # A size request, not just a content size: the content size is only
        # natural, and the frame squeezed the drawing to its own size.
        self._width = float(fl.WIDTH)
        self._area.set_size_request(fl.WIDTH, int(fl.HEIGHT) - FOLD_SHIFT)
        self._area.set_draw_func(self._draw)
        redraw_on_contrast(self._area)
        self._fixed = Gtk.Fixed()
        overlay = Gtk.Overlay(halign=Gtk.Align.CENTER)
        overlay.set_child(self._area)
        overlay.add_overlay(self._fixed)
        self._scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        # GTK scales what is inside, so the type stays sharp, a click lands
        # on its Bible, and everything here keeps the drawing's own units:
        # only the scrolling and the names above it reckon with the zoom.
        self._zoom = 1.0
        self.on_zoom = None
        self._overlay = overlay
        self._plate = Gtk.Fixed(halign=Gtk.Align.CENTER)
        self._plate.put(overlay, 0, 0)
        self._scroll.set_child(self._plate)
        self._add_zoom_gestures()
        self._scroll.connect('unmap', self._on_unmap)
        self._scroll.connect('unrealize', self._on_unmap)
        # The lanes' or zones' names stay over the drawing as it scrolls:
        # a reader of a recent Bible opens far below them.
        self._names = Gtk.DrawingArea(
            accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self._names.set_draw_func(self._draw_names)
        self._names_h = 0
        self._names_room = 0.0      # the names' height, before the zoom
        redraw_on_contrast(self._names)
        for signal in ('value-changed', 'changed'):
            self._scroll.get_hadjustment().connect(
                signal, lambda _a: self._names.queue_draw())
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.widget.append(self._names)
        self.widget.append(self._scroll)

        # The root's own line at the top, which folds and opens it. First
        # in the drawing, so Tab meets it before the Bibles.
        self._root_btn = Gtk.Button()
        self._root_btn.add_css_class('flat')
        self._root_btn.add_css_class('family-root-toggle')
        # One line: a Fixed gives a wrapping label its narrowest width.
        self._root_label = Gtk.Label(xalign=0)
        box = Gtk.Box(spacing=6)
        box.append(Gtk.Image(icon_name='scriptura-pan-end-symbolic'))
        box.append(self._root_label)
        self._root_btn.set_child(box)
        self._root_btn.connect(
            'clicked', lambda _b: self.set_root_open(not self._root_open))
        self._fixed.put(self._root_btn, 12, 10)
        self._show_root_state()

        for nid in bible_family.family_members():
            x, y = self._pos[nid]
            node = _Node(self, bible_family.node(nid), x, y)
            self._nodes[nid] = node
        # The margin notes, in the reading serif, as real labels so a screen
        # reader reaches them. The early ones fall close together where the
        # axis is compressed, so each starts below the one above.
        self._note_spots = []
        self._note_labels = []
        self._show_notes = True
        notes = []
        bottom = 0.0
        for note in self._notes:
            label = Gtk.Label(label=note.text, xalign=0, wrap=True)
            label.set_natural_wrap_mode(Gtk.NaturalWrapMode.WORD)
            label.add_css_class('family-note')
            label.set_size_request(fl.NOTE_WIDTH, -1)
            top = max(note.y - 9, bottom + 10)
            height = label.measure(Gtk.Orientation.VERTICAL,
                                   fl.NOTE_WIDTH)[1]
            self._note_spots.append((note.y, top))
            self._note_labels.append(label)
            notes.append((top, label))
            bottom = top + height

        # Into the drawing in reading order, down the page in time: Tab and
        # a screen reader meet each note beside the Bibles of its years.
        self._settle_labels()
        things = [(n.y, 1, n) for n in self._nodes.values()]
        things += [(top, 0, label) for top, label in notes]
        for _y, is_node, w in sorted(things, key=lambda t: (t[0], t[1])):
            if is_node:
                w.place(self._fixed)
            else:
                self._fixed.put(w, fl.NOTE_LEFT, _y)
        self._apply_fold(self._fold)
        self._resettling = False

    def _on_unmap(self, _w):
        if self._resettle_idle:
            GLib.source_remove(self._resettle_idle)
            self._resettle_idle = 0
            self._resettling = False
        if self._scroll_idle:
            GLib.source_remove(self._scroll_idle)
            self._scroll_idle = 0
        if self._scroll_handler:
            self._scroll.get_vadjustment().disconnect(self._scroll_handler)
            self._scroll_handler = 0
        if self._fold_anim is not None:
            anim, self._fold_anim = self._fold_anim, None
            anim.pause()
        if self._animation is not None:
            anim, self._animation = self._animation, None
            anim.skip()

    def _check_placing(self, widths=None):
        """A label left of its mark is placed by its width, and the width
        changes under it: measured before the stylesheet reached it, and
        again after a theme switch, the 1769 KJV's mark sat 6px off its
        lane. Checked at each paint; any node that moved is placed again,
        after the paint, where a widget may move."""
        if (self._resettling or self._animation is not None
                or self._fold_anim is not None):
            return
        if self._names_h != self._names.get_content_height() or any(
               n.placed_x is not None
               and abs(n.box(widths.get(nid) if widths is not None else None)[0]
                       - n.placed_x) > 0.5
               for nid, n in self._nodes.items()):
            self._resettling = True
            self._resettle_idle = GLib.idle_add(self._resettle)

    def _resettle(self):
        self._resettle_idle = 0
        self._resettling = False
        self._names.set_content_height(self._names_h)
        self._settle_labels()
        for node in self._nodes.values():
            node.place(self._fixed)
        self._fit_width()
        self._area.queue_draw()
        return GLib.SOURCE_REMOVE

    def widget_hadjustment(self):
        return self._scroll.get_hadjustment()

    # ── its width ────────────────────────────────────────────────────────

    def _full_width(self):
        """How wide the drawing is now: with its notes, or, with them put
        away, to the end of its last label."""
        if self._show_notes:
            return fl.WIDTH
        right = max(n.box()[2] for n in self._nodes.values())
        if self._arrangement == 'line':
            right = max(right, fl.NOT_PLACED_X + 40)
        return min(fl.WIDTH, max(fl.LANE_RIGHT + 40, right + 16))

    def _fit_width(self):
        self._width = float(self._full_width())
        self._size_area()

    def _size_area(self):
        self._area.set_size_request(round(self._width),
                                    int(fl.HEIGHT) - self._shift())

    # ── its zoom ─────────────────────────────────────────────────────────

    @property
    def zoom(self):
        return self._zoom

    def set_zoom(self, zoom, at=None):
        """Show the drawing at `zoom` times its size, within the limits,
        keeping what is under `at` (x, y in the frame; its middle when None)
        where it is."""
        zoom = round(max(ZOOM_MIN, min(ZOOM_MAX, zoom)), 3)
        if zoom == self._zoom:
            return
        old, self._zoom = self._zoom, zoom
        self._plate.set_child_transform(
            self._overlay, Gsk.Transform.new().scale(zoom, zoom))
        self._fit_names()
        self._names.queue_draw()
        width, height = self._area.get_size_request()
        for adj, size, p, centred in (
                (self._scroll.get_hadjustment(), width, at and at[0], True),
                (self._scroll.get_vadjustment(), height, at and at[1], False)):
            page = adj.get_page_size()
            if page <= 0:
                continue
            if p is None:
                p = page / 2

            def margin(z, size=size, page=page, centred=centred):
                return max(0.0, (page - size * z) / 2) if centred else 0.0
            spot = (adj.get_value() + p - margin(old)) / old
            # The new length now, not at the next layout: the old one would
            # hold the scroll short of its place.
            adj.set_upper(max(page, size * zoom))
            adj.set_value(spot * zoom + margin(zoom) - p)
        if self.on_zoom is not None:
            self.on_zoom(zoom)

    def zoom_step(self, sign):
        """One step in (1) or out (-1), to the next whole step, so the
        drawing's own size is always one of the stops."""
        at = self._zoom / ZOOM_STEP
        step = (math.floor(at + 1e-6) + 1 if sign > 0
                else math.ceil(at - 1e-6) - 1)
        self.set_zoom(step * ZOOM_STEP)

    def _add_zoom_gestures(self):
        """Ctrl and the wheel, and a pinch, zoom at the pointer, as they
        size the text in a reading pane."""
        pointer = [0.0, 0.0]
        moved = Gtk.EventControllerMotion()
        moved.connect('motion', lambda _c, x, y: pointer.__setitem__(
            slice(None), (x, y)))
        self._scroll.add_controller(moved)
        wheel = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL,
            propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def turned(ctrl, _dx, dy):
            if not (ctrl.get_current_event_state()
                    & Gdk.ModifierType.CONTROL_MASK):
                return False
            # A wheel counts its clicks; a touchpad, pixels.
            step = (ZOOM_STEP if ctrl.get_unit() == Gdk.ScrollUnit.WHEEL
                    else ZOOM_STEP / 40)
            self.set_zoom(self._zoom - dy * step, pointer)
            return True
        wheel.connect('scroll', turned)
        self._scroll.add_controller(wheel)

        pinch = Gtk.GestureZoom()
        began = [1.0]
        pinch.connect('begin', lambda *_a: began.__setitem__(0, self._zoom))

        def pinched(gesture, scale):
            ok, x, y = gesture.get_bounding_box_center()
            self.set_zoom(began[0] * scale, (x, y) if ok else None)
        pinch.connect('scale-changed', pinched)
        self._scroll.add_controller(pinch)

    def _fit_names(self):
        self._names_h = 12 + round(self._names_room * self._zoom)
        self._names.set_content_height(self._names_h)

    # ── the root, folded or open ─────────────────────────────────────────

    @property
    def root_open(self):
        return self._root_open

    def set_root_open(self, open_, animate=True):
        """Open the root (the Bibles before 1611) or fold it to one line.
        Folding, the root's Bibles sink onto the rule and fade while the
        drawing rises under them; the lines they gave the KJV and the
        Douay–Rheims stand straight up out of the fold."""
        if open_ == self._root_open:
            return
        self._root_open = open_
        self._show_root_state()
        if self.on_root is not None:
            self.on_root(open_)
        # A fold still running turns round from where it is.
        if self._fold_anim is not None:
            self._fold_anim.pause()
            self._fold_anim = None
        target = 0.0 if open_ else 1.0
        if not animate or not motion.should_move():
            self._apply_fold(target)
            return
        anim = Adw.TimedAnimation.new(
            self._area, self._fold, target,
            max(1, int(motion.DURATION_CHART_FOLD
                       * abs(target - self._fold))),
            Adw.CallbackAnimationTarget.new(self._apply_fold))
        anim.set_easing(motion.EASE_MOVE)
        anim.connect('done', lambda *_a: setattr(self, '_fold_anim', None))
        self._fold_anim = anim
        anim.play()

    def _show_root_state(self):
        if self._root_open:
            words = _('Before 1611 — the root. These texts cannot be placed '
                      'on the Line; their spelling defeats the measure.')
            tip = _('Fold the root')
            self._root_btn.add_css_class('open')
        else:
            root = sorted((_record(i) for i in self._root_ids),
                          key=lambda r: r['year'])
            words = _('Before 1611 — the root: {first} to {last}').format(
                first=f"{short_name(root[0])} {root[0]['year']}",
                last=f"{short_name(root[-1])} {root[-1]['year']}")
            tip = _('Show the root')
            self._root_btn.remove_css_class('open')
        self._root_label.set_label(words)
        self._root_btn.set_tooltip_text(tip)
        # EXPANDED is boolean-or-undefined, held as an int.
        self._root_btn.update_state([Gtk.AccessibleState.EXPANDED],
                                    [int(self._root_open)])

    def _shift(self):
        """How far the drawing has risen for the fold."""
        return round(self._fold * FOLD_SHIFT)

    def _sink(self, nid, y):
        """How far a root Bible has sunk toward the rule."""
        return (ROOT_RULE - y) * self._fold if nid in self._root_ids else 0.0

    def _room_left(self, y, h, widths=None):
        """Where the leftmost Bible label between `y` and `y + h` begins, in
        the drawing's own units; far right when none does."""
        edge = float(fl.WIDTH)
        for nid, node in self._nodes.items():
            if not node.get_visible():
                continue
            x0, y0, _x1, y1 = node.box(
                widths.get(nid) if widths is not None else None)
            sink = self._dy(node) + self._shift()
            if y0 + sink < y + h and y1 + sink > y:
                edge = min(edge, x0)
        return edge

    def _dy(self, node):
        """Where a node is drawn, below where the layout puts it."""
        return self._sink(node.record['id'], node.y) - self._shift()

    def _apply_fold(self, fold):
        self._fold = fold
        shift = self._shift()
        for node in self._nodes.values():
            if node.root:
                # Gone before they reach the rule, so they never pile up
                # on it; opening, they appear in the second half.
                node.set_opacity(max(0.0, 1.0 - fold * 1.6))
                node.set_visible(fold < 1.0)
            node.place(self._fixed)
        for (_y, top), label in zip(self._note_spots, self._note_labels):
            self._fixed.move(label, fl.NOTE_LEFT, top - shift)
        self._size_area()
        self._area.queue_draw()

    def set_notes_visible(self, visible):
        """Show or hide the margin notes and their leaders; the poster,
        which prints what is on screen, follows."""
        self._show_notes = visible
        for label in self._note_labels:
            label.set_visible(visible)
        self._fit_width()
        self._area.queue_draw()

    def _settle_labels(self):
        """Each label on its natural side, then flipped where it would run
        into one placed before it (down the page, then across)."""
        order = sorted(self._nodes.values(), key=lambda n: (n.y, n.x))
        for node in order:
            node.bar_above = False
        bars = ([(n, b) for n in order if (b := _bar(n)) is not None]
                if self._arrangement == 'line' else [])
        # The lines rising out of the folded root, straight up from their
        # Bibles, are obstacles too: the Douay-Rheims's crossed "KJV 1611",
        # and cut there it seemed to hang from the KJV. Kept open or
        # folded, so a label does not jump as the root folds.
        stubs = []
        for e in self._edges:
            if (e.kind == 'rev' and e.parent in self._root_ids
                    and e.child not in self._root_ids):
                child = self._nodes[e.child]
                stubs.append((child, (child.x - 2, ROOT_RULE,
                                      child.x + 2, child.y - DOT)))
        obstacles = bars + stubs
        widths = {n: n.measure(Gtk.Orientation.HORIZONTAL, -1)[1] for n in order}
        placed: list[_Node] = []
        for node in order:
            node.set_left(fl.label_left(node.x, node.root))
            _settle(node, placed, obstacles, widths)
            placed.append(node)
        # A bar no label could dodge (a bracket spans a whole zone) goes
        # above its own Bible instead, when that side is clear.
        boxes = {o: o.box(widths[o]) for o in order}
        for owner, _b in bars:
            bar = _bar(owner)
            if any(_overlap(boxes[o], bar) for o in order if o is not owner):
                owner.bar_above = True
                bar = _bar(owner)
                if any(_overlap(boxes[o], bar) for o in order if o is not owner):
                    owner.bar_above = False

    # ── the arrangements ─────────────────────────────────────────────────

    @property
    def arrangement(self):
        return self._arrangement

    def set_arrangement(self, arrangement, animate=True):
        """'family' (lanes) or 'line' (each Bible slid to its place on the
        Line). The Bibles glide there, time staying put; with animations
        off (GNOME's reduced motion) they are simply there."""
        if arrangement == self._arrangement:
            return
        # A slide still running is finished first, and the new one starts
        # from where that left the Bibles, not from where it found them.
        if self._animation is not None:
            self._animation.skip()
        start = dict(self._pos)
        end = fl.positions(arrangement)
        self._arrangement = arrangement
        self._names.queue_draw()

        def step(t):
            for nid, node in self._nodes.items():
                (x0, y0), (x1, y1) = start[nid], end[nid]
                node.x, node.y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                node.place(self._fixed)
            self._pos = {k: (n.x, n.y) for k, n in self._nodes.items()}
            self._area.queue_draw()

        def done(*_a):
            self._animation = None
            self._pos = end
            for nid, node in self._nodes.items():
                node.x, node.y = end[nid]
            self._settle_labels()
            for node in self._nodes.values():
                node.place(self._fixed)
            self._fit_width()
            self._area.queue_draw()

        if not animate or not motion.should_move():
            step(1.0)
            done()
            return
        target = Adw.CallbackAnimationTarget.new(step)
        anim = Adw.TimedAnimation.new(
            self._area, 0.0, 1.0, motion.DURATION_CHART_MORPH, target)
        anim.set_easing(motion.EASE_MOVE)
        anim.connect('done', done)
        self._animation = anim
        anim.play()

    # ── the pane's calls ─────────────────────────────────────────────────

    def refresh(self, installed, reading):
        installed_by_id = bible_family.installed_map(installed)
        reading_node = (bible_family.node_for_module(reading)
                        if reading else None)
        target = None
        for nid, node in self._nodes.items():
            is_reading = reading_node is not None and \
                reading_node['id'] == nid
            node.refresh(is_reading, installed_by_id.get(nid))
            if is_reading:
                target = node
        return target

    def scroll_to(self, node, then=None):
        """Bring `node` into view, a third of the way down; `then` runs
        after. A frame not yet laid out has no page to scroll, and would
        clamp the scroll to the top, so this waits until it has one."""
        if node.root:
            self.set_root_open(True, animate=False)
        vadj = self._scroll.get_vadjustment()
        hadj = self._scroll.get_hadjustment()
        if self._scroll_idle:
            GLib.source_remove(self._scroll_idle)
            self._scroll_idle = 0
        if self._scroll_handler:
            vadj.disconnect(self._scroll_handler)
            self._scroll_handler = 0

        def go():
            self._scroll_idle = 0
            vadj.set_value(max(0.0, (node.y + self._dy(node)) * self._zoom
                               - vadj.get_page_size() / 3))
            hadj.set_value(max(0.0, node.x * self._zoom
                               - hadj.get_page_size() / 2))
            if then is not None:
                then()
            return GLib.SOURCE_REMOVE

        if vadj.get_page_size() > 0:
            go()
            return

        def on_changed(_adj):
            if vadj.get_page_size() > 0:
                if self._scroll_handler:
                    vadj.disconnect(self._scroll_handler)
                    self._scroll_handler = 0
                # Not inside the layout that sent this: a scroll set there
                # moved the value but never the drawing.
                self._scroll_idle = GLib.idle_add(go)
        self._scroll_handler = vadj.connect('changed', on_changed)

    def focus_last(self):
        if self._last is not None and self._last.get_mapped():
            self._last.grab_focus()

    def show_node(self, node_id, then=None):
        """Give one Bible the keyboard, which lights its line, and scroll
        to it; `then` runs once it is in view."""
        node = self._nodes.get(node_id)
        if node is None:
            if then is not None:
                then()
            return
        self._last = node
        if node.root:
            self.set_root_open(True, animate=False)
        node.grab_focus()
        self.scroll_to(node, then)

    # ── interaction ──────────────────────────────────────────────────────

    def _open_card(self, node):
        self._last = node
        self._on_open_card(node.record['id'])

    def _lineage(self, nid):
        """This Bible, everything it came from and everything from it."""
        cached = self._lineage_cache.get(nid)
        if cached is not None:
            return cached
        seen = {nid}
        for direction in ('up', 'down'):
            stack = [nid]
            while stack:
                here = stack.pop()
                for e in self._edges:
                    nxt = (e.parent if direction == 'up' and e.child == here
                           else e.child if direction == 'down'
                           and e.parent == here else None)
                    if nxt is not None and nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
        self._lineage_cache[nid] = seen
        return seen

    def _on_hover(self, nid, entered):
        if entered:
            self._hover_id = nid
        elif self._hover_id == nid:
            self._hover_id = None
        self._apply_lit(self._hover_id or self._focus_id)

    def _on_focus(self, nid, entered):
        if entered:
            self._focus_id = nid
        elif self._focus_id == nid:
            self._focus_id = None
        self._apply_lit(self._hover_id or self._focus_id)

    def _light(self, nid):
        self._hover_id = None
        self._focus_id = None
        self._apply_lit(nid)

    def _apply_lit(self, nid):
        new_lit = self._lineage(nid) if nid else None
        if new_lit == self._lit:
            return
        self._lit = new_lit
        for k, node in self._nodes.items():
            if self._lit is not None and k not in self._lit:
                node.add_css_class('dim')
            else:
                node.remove_css_class('dim')
        self._area.queue_draw()

    def _walk(self, node, keyval):
        """Arrow keys move along the family; returns True when handled."""
        nid = node.record['id']
        target = None
        if keyval == Gdk.KEY_Up:
            ups = [e for e in self._edges if e.child == nid]
            ups.sort(key=lambda e: e.kind != 'rev')
            target = ups[0].parent if ups else None
        elif keyval == Gdk.KEY_Down:
            downs = [e.child for e in self._edges if e.parent == nid]
            downs.sort(key=lambda c: _record(c)['year'])
            target = downs[0] if downs else None
        elif keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            sign = 1 if keyval == Gdk.KEY_Right else -1
            x, y = self._pos[nid]
            cands = [k for k, (kx, ky) in self._pos.items()
                     if k != nid and (kx - x) * sign > 4
                     and (self._root_open or k not in self._root_ids)]
            cands.sort(key=lambda k: abs(self._pos[k][0] - x)
                       + 2 * abs(self._pos[k][1] - y))
            target = cands[0] if cands else None
        else:
            return False
        if target in self._root_ids and not self._root_open:
            # Up from the KJV into the folded root: its line, which opens it.
            if keyval == Gdk.KEY_Up:
                self._root_btn.grab_focus()
            return True
        if target is not None:
            nxt = self._nodes[target]
            nxt.grab_focus()
            self.scroll_to_visible(nxt)
        return True

    def scroll_to_visible(self, node):
        vadj = self._scroll.get_vadjustment()
        top, page = vadj.get_value(), vadj.get_page_size()
        y = (node.y + self._dy(node)) * self._zoom
        if not top + 40 < y < top + page - 40:
            vadj.set_value(max(0.0, y - page / 2))

    # ── painting ─────────────────────────────────────────────────────────

    def _draw(self, area, cr, w, h):
        widths = {nid: n.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                  for nid, n in self._nodes.items()}
        self._check_placing(widths)
        self._paint(cr, w, h, area.get_color(),
                    area.get_pango_context().get_font_description().get_size(),
                    self._lit, hc=high_contrast(), fold=self._fold,
                    caption=False, text_k=text_scale(area), widths=widths)

    def _head_names(self, layout, base_size, text_k, arrangement):
        """(size, line height, [(lines, x)]): the names over the drawing, the
        lanes' or the zones', at the size that lets them all fit."""
        key = (arrangement, base_size, text_k)
        cached = self._head_cache.get(key)
        if cached is not None:
            return cached
        if arrangement == 'family':
            # In one row, each wrapped to its own lane's width: staggered in
            # two rows, neighbours read as one tangle (2026-09-25). In title
            # case: in capitals "JERUSALEM" alone outran its lane. A name
            # that still will not fit sets the whole row a size down.
            size, labels = lane_labels(
                self._lanes, lambda t, sz: _measure(layout, t, base_size, sz),
                floor=0.56 / text_k)
            names = [(lines, lane.x) for lane, lines in labels]
        else:
            # Each name within its zone. With Large Text "Thought for
            # thought" ran into "Free": the row may shrink back to its
            # normal size, no further.
            names, size, lo = [], 0.8, 0.0
            for bound, name in bible_family.ZONES:
                hi = min(bound, 1.0)
                x0, x1 = fl.line_x(lo), fl.line_x(hi)
                lo = hi
                names.append(([_(name)], (x0 + x1) / 2))
                while (size > 0.8 / text_k and _measure(
                        layout, _(name), base_size, size) > x1 - x0 - 8):
                    size -= 0.02
            names.append(([_('Not placed')], fl.NOT_PLACED_X))
        # A name's lines step by their own height, not 13px: Large Text set
        # the second line over the first.
        pitch = _measure(layout, 'Ag', base_size, size, height=True)
        self._head_cache[key] = (size, pitch, names)
        return self._head_cache[key]

    def _draw_names(self, area, cr, w, h):
        """The names over the drawing, which follow it sideways."""
        base_size = area.get_pango_context().get_font_description().get_size()
        layout = PangoCairo.create_layout(cr)
        PangoCairo.context_set_resolution(layout.get_context(), 96)
        both = {a: self._head_names(layout, base_size, text_scale(area), a)
                for a in ('family', 'line')}
        size, pitch, names = both[self._arrangement]
        # Room for either arrangement's names, so the drawing does not move
        # as they change.
        self._names_room = max(p * max(len(lines) for lines, _x in ns)
                               for _s, p, ns in both.values())
        self._names_h = 12 + round(self._names_room * self._zoom)
        ok, at = self._area.compute_point(area, Graphene.Point())
        ink = area.get_color()
        cr.set_source_rgba(ink.red, ink.green, ink.blue,
                           lift(0.65, high_contrast(), text=True))
        layout.set_font_description(
            _font_desc(False, True, False, int(size * base_size)))
        cr.save()
        cr.translate(at.x, h - 6)
        cr.scale(self._zoom, self._zoom)
        for words, x in names if ok else ():
            for k, line in enumerate(reversed(words)):
                layout.set_text(line, -1)
                tw = layout.get_pixel_size()[0]
                cr.move_to(x - tw / 2, -pitch * (k + 1))
                PangoCairo.show_layout(cr, layout)
        cr.restore()
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.15)
        cr.rectangle(0, h - 1, w, 1)
        cr.fill()

    def _unplaced(self, node_id):
        """Whether a Bible stands in Not placed: arranged by literalness,
        with no place on the Line and not one of the root."""
        node = self._nodes[node_id]
        return (self._arrangement == 'line' and node.spot is None
                and not node.root)

    def _paint(self, cr, w, h, ink, base_size, lit, hc=False, fold=0.0,
               caption=True, text_k=1.0, widths=None):
        """The drawing under the Bibles: axis, zones, lines of descent,
        bars. `ink` is anything with red/green/blue; `lit` the
        Bibles to keep bright (None for all); `hc` lifts the faint inks for
        high contrast, but not the rules and grid, which only divide;
        `fold` how far the root is folded (1 folded); `caption` whether to
        write the root's line, which on screen is the button that folds it,
        and the lanes' or zones' names, which there stay over the drawing. The poster calls it too, with the root open. `text_k` is the
        desktop's text scaling, already inside `base_size`: the labels that
        must fit a fixed space may shrink back by it, no further."""
        if widths is None:
            widths = {nid: n.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                      for nid, n in self._nodes.items()}
        cr.save()
        shift = round(fold * FOLD_SHIFT)
        cr.translate(0, -shift)
        h += shift

        def rgba(alpha):
            cr.set_source_rgba(ink.red, ink.green, ink.blue, alpha)

        layout = PangoCairo.create_layout(cr)
        # Points to units as on screen, so a poster sets type like the view.
        PangoCairo.context_set_resolution(layout.get_context(), 96)

        # Where the names over the lines sit: the lines of descent are cut
        # there, so no line strikes through a name.
        knockouts = []

        def text(s, x, y, size=0.8, italic=False, bold=False, width=None,
                 alpha=0.6, serif=False, anchor='left', knock=False):
            layout.set_font_description(
                _font_desc(serif, bold, italic, int(size * base_size)))
            layout.set_width(int(width * Pango.SCALE) if width else -1)
            layout.set_wrap(Pango.WrapMode.WORD)
            layout.set_text(s, -1)
            tw, th = layout.get_pixel_size()
            dx = {'left': 0, 'center': -tw / 2, 'right': -tw}[anchor]
            if knock:
                knockouts.append((x + dx - 4, y - 2, tw + 8, th + 4))
            cr.move_to(x + dx, y)
            rgba(lift(alpha, hc, text=True))
            PangoCairo.show_layout(cr, layout)
            return th

        # Before 1611: the root, and a rule under it.
        # Translated, so in the sans: Newsreader has no Cyrillic. The notes
        # below stay English facts, and keep the reading serif.
        if caption:
            text(_('Before 1611 — the root. These texts cannot be placed '
                   'on the Line; their spelling defeats the measure.'),
                 24, 20, italic=True, width=fl.NOTE_LEFT - 60)
        rgba(0.15)
        cr.set_line_width(1.0)
        cr.move_to(20, ROOT_RULE - 0.5)
        cr.line_to(w - 20, ROOT_RULE - 0.5)
        cr.stroke()

        # The time axis.
        for year in fl.TICKS:
            y = round(fl.year_y(year)) + 0.5
            rgba(0.12)
            if year % 100:
                cr.set_dash([2.0, 4.0])
            # Centred on its line by its own height, the line starting after
            # it: with Large Text the years hung below their lines.
            tw = _measure(layout, str(year), base_size, 0.75, bold=False)
            th = _measure(layout, str(year), base_size, 0.75, bold=False,
                          height=True)
            cr.move_to(max(70, 24 + tw + 8), y)
            cr.line_to(min(fl.NOTE_LEFT, w) - 20, y)
            cr.stroke()
            cr.set_dash([])
            text(str(year), 24, y - th / 2, size=0.75)
        # Beside the axis, and clear of any Bible's label at that height
        # (the 1769 KJV's): with Large Text the two grew into each other.
        word, y = _('⋮ compressed'), fl.year_y(1745) - 8
        base_h = _measure(layout, word, base_size, 0.75, bold=False, height=True)
        room = self._room_left(y, base_h, widths) - 24 - 8
        comp_key = (base_size, text_k, round(room))
        size = self._comp_cache.get(comp_key)
        if size is None:
            size = 0.75
            while (size > 0.75 / text_k
                   and _measure(layout, word, base_size, size, bold=False) > room):
                size -= 0.02
            self._comp_cache[comp_key] = size
        text(word, 24, y, size=size)

        if caption:
            size, pitch, names = self._head_names(layout, base_size, text_k,
                                                  self._arrangement)
            for lines, x in names:
                for k, line in enumerate(reversed(lines)):
                    text(line, x, fl.AXIS_TOP - 24 - pitch * k, size=size,
                         bold=True, anchor='center', knock=True)
        if self._arrangement == 'line':
            # The Line's zones across the page, and a column for the rest.
            rgba(0.18)
            cr.set_dash([1.0, 5.0])
            for bound, _n in bible_family.ZONES[:-1]:
                x = round(fl.line_x(bound)) + 0.5
                cr.move_to(x, fl.AXIS_TOP - 18)
                cr.line_to(x, h - 20)
            cr.stroke()
            cr.set_dash([])
            # Where charts place a Bible, its range as a soft bar under it;
            # where only its makers' word is known, a bracket over the zone.
            if self._animation is None:
                for nid, node in self._nodes.items():
                    here = node.spot
                    if (here is None or here.kind not in ('band', 'class')
                            or nid in fl.PLACED_AS):
                        continue
                    # A bar fades with its Bible when another line is lit.
                    fade = 0.3 if (lit is not None
                                   and nid not in lit) else 1.0
                    y = node.y + (-BAR_BELOW if node.bar_above
                                  else BAR_BELOW)
                    x0, x1 = fl.line_x(here.low), fl.line_x(here.high)
                    if here.kind == 'band' and x1 - x0 < BAR_MIN_W:
                        # One chart's figure has no width, and its mark
                        # already sits on it: as a bar it was a speck under
                        # the name, like dirt; as a tick, hidden behind the
                        # Bible's own line (NASB 1995).
                        continue
                    if here.kind == 'band':
                        rgba(lift(0.22, hc) * fade)
                        cr.set_line_width(4.0)
                        cr.set_line_cap(cairo.LINE_CAP_ROUND)
                        cr.move_to(x0, y)
                        cr.line_to(x1, y)
                        cr.stroke()
                    else:
                        # The bracket's ends point at its own Bible.
                        tip = 4 if node.bar_above else -4
                        rgba(lift(0.45, hc) * fade)
                        cr.set_line_width(1.3)
                        cr.move_to(x0 + 3, y + tip)
                        cr.line_to(x0 + 3, y)
                        cr.line_to(x1 - 3, y)
                        cr.line_to(x1 - 3, y + tip)
                        cr.stroke()
                cr.set_line_cap(cairo.LINE_CAP_BUTT)

        # Every Bible's name and year cut the lines too: the line rising out
        # of the fold into the Douay-Rheims struck through "KJV 1611".
        for nid, node in self._nodes.items():
            if node.root and fold >= 1.0:
                continue
            x0, y0, x1, y1 = node.label_box(widths.get(nid))
            sink = self._sink(nid, node.y) if fold else 0.0
            knockouts.append((x0, y0 + sink, x1 - x0, y1 - y0))

        # The lines of descent, cut where they pass behind a name.
        self._knockouts = knockouts
        cr.save()
        if knockouts:
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, w, h)
            for kx, ky, kw, kh in knockouts:
                cr.rectangle(kx, ky, kw, kh)
            cr.clip()
        for e in self._edges:
            (ax, ay), (bx, by) = self._pos[e.parent], self._pos[e.child]
            bright = lit is None or (e.parent in lit and e.child in lit)
            strong = e.kind == 'rev'
            # A line to a Bible with no place on the Line stays faint: the
            # longest strokes ran to the two Bibles known least.
            alpha = (lift(0.55 if strong else 0.38, hc)
                     * (1 if bright else 0.25)
                     * (0.4 if self._unplaced(e.child) else 1))
            from_root = e.parent in self._root_ids
            if from_root:
                ay += (ROOT_RULE - ay) * fold
            if e.child in self._root_ids:
                by += (ROOT_RULE - by) * fold
            b = (bx, by)
            if from_root and e.child not in self._root_ids and strong:
                # A revision of a root Bible stands straight up out of the
                # fold, fading into it: the line leaves the rule above its
                # own Bible, not a Bible folded out of sight.
                ax += (b[0] - ax) * fold
                grad = cairo.LinearGradient(0, ROOT_RULE, 0,
                                            ROOT_RULE + STUB_FADE)
                grad.add_color_stop_rgba(0, ink.red, ink.green, ink.blue,
                                         alpha * (1 - fold))
                grad.add_color_stop_rgba(1, ink.red, ink.green, ink.blue,
                                         alpha)
                cr.set_source(grad)
            elif from_root:
                # Inside the root, and the root's "drew on" lines, go with it.
                rgba(alpha * (1 - fold))
            else:
                rgba(alpha)
            a = (ax, ay)
            cr.set_line_width(1.6 if strong else 1.1)
            cr.set_dash([] if strong else [1.5, 3.0] if e.kind == 'para'
                        else [5.0, 4.0])
            p0, p1, p2, p3 = fl.edge_curve(a, b)
            cr.move_to(*p0)
            cr.curve_to(*p1, *p2, *p3)
            cr.stroke()
        cr.set_dash([])
        cr.restore()

        # A note pushed down by the one above keeps a dotted leader back to
        # its year. (The notes themselves are labels, for screen readers.)
        rgba(lift(0.3, hc))
        cr.set_dash([1.0, 3.0])
        for year_y, top in (self._note_spots if self._show_notes else ()):
            if top > year_y - 9 + 1:
                cr.move_to(fl.NOTE_LEFT - 18, year_y)
                cr.line_to(fl.NOTE_LEFT - 6, top + 9)
        cr.stroke()
        cr.set_dash([])
        cr.restore()


def _key_bar(cr, w, h, ink):
    cr.set_source_rgba(ink.red, ink.green, ink.blue,
                       lift(0.22, high_contrast()) / 0.22 * 0.35)
    cr.set_line_width(4.0)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.move_to(3, h / 2)
    cr.line_to(w - 3, h / 2)
    cr.stroke()
    cr.set_line_cap(cairo.LINE_CAP_BUTT)


def _key_bracket(cr, w, h, ink):
    cr.set_source_rgba(ink.red, ink.green, ink.blue,
                       lift(0.45, high_contrast()))
    cr.set_line_width(1.3)
    y = round(h / 2) + 2.5
    cr.move_to(2, y - 4)
    cr.line_to(2, y)
    cr.line_to(w - 2, y)
    cr.line_to(w - 2, y - 4)
    cr.stroke()


class FamilyKey(Adw.WrapBox):
    """The key to the drawing, as the poster has it: its marks and its lines
    of descent, and by literalness the bar and the bracket too, each drawn
    and named."""

    def __init__(self):
        super().__init__(child_spacing=14, line_spacing=2, align=0.5)
        self._line_only = []

        def mark(kind):
            spot = (bible_family.Place(kind, 0.5, 0.5, 0.5) if kind else None)

            def draw(cr, w, h, ink):
                cr.scale(0.8, 0.8)
                _paint_mark(cr, w / 1.6, h / 1.6, spot, ink)
            return draw

        def line(dash, width):
            def draw(cr, w, h, ink):
                cr.set_source_rgba(ink.red, ink.green, ink.blue,
                                   lift(0.7, high_contrast()))
                cr.set_line_width(width)
                cr.set_dash(dash)
                cr.move_to(0, h / 2)
                cr.line_to(w, h / 2)
                cr.stroke()
            return draw

        self._item(mark('band'), _('published charts place it'))
        self._item(mark('measured'), _('measured in Scriptura'))
        self._item(mark('class'), _('described by its makers'))
        self._item(mark(None), _('no place on the Line'))
        for draw, words in ((_key_bar, _('published range')),
                            (_key_bracket, _('its makers’ word'))):
            self._line_only.append(self._item(draw, words, width=22))
        self._item(line([], 1.6), _('a revision of'), width=24)
        self._item(line([1.5, 3.0], 1.4), _('reworded from'), width=24)
        self._item(line([5.0, 4.0], 1.4), _('drew on'), width=24)

    def _item(self, draw, words, width=16):
        cell = Gtk.Box(spacing=5)
        area = Gtk.DrawingArea(accessible_role=Gtk.AccessibleRole.PRESENTATION)
        area.set_content_width(width)
        area.set_content_height(16)
        area.set_valign(Gtk.Align.CENTER)
        area.set_draw_func(lambda a, cr, w, h: draw(cr, w, h, a.get_color()))
        redraw_on_contrast(area)
        cell.append(area)
        label = Gtk.Label(label=words)
        label.add_css_class('family-line-meta')
        cell.append(label)
        self.append(cell)
        return cell

    def set_arrangement(self, arrangement):
        for cell in self._line_only:
            cell.set_visible(arrangement == 'line')


#: The poster's title band above the drawing and key below it.
PLATE_HEAD = 110
PLATE_FOOT = 96
#: Type on the poster, as on screen: 11pt Adwaita Sans at 96 dpi.
PLATE_BASE = 11 * Pango.SCALE
_PLATE_INK = Gdk.RGBA(red=0.1, green=0.1, blue=0.1, alpha=1.0)


def paint_plate(view, cr, page_w, page_h):
    """The Family as a poster: what the view shows, in black on white, with
    a title, a key and a source line, fitted to one page. No reading ring and
    nothing lit: the poster is the class's, not the reader's."""
    plate_w, plate_h = fl.WIDTH, PLATE_HEAD + fl.HEIGHT + PLATE_FOOT
    scale = min(page_w / plate_w, page_h / plate_h)
    cr.save()
    cr.translate((page_w - plate_w * scale) / 2, 0)
    cr.scale(scale, scale)
    ink = _PLATE_INK
    layout = PangoCairo.create_layout(cr)
    PangoCairo.context_set_resolution(layout.get_context(), 96)

    def text(s, x, y, size=1.0, bold=False, italic=False, serif=False,
             width=None, alpha=1.0, anchor='left'):
        desc = Pango.FontDescription.from_string(
            'Newsreader' if serif else 'Adwaita Sans')
        desc.set_size(int(size * PLATE_BASE))
        if bold:
            desc.set_weight(Pango.Weight.BOLD)
        if italic:
            desc.set_style(Pango.Style.ITALIC)
        layout.set_font_description(desc)
        layout.set_width(int(width * Pango.SCALE) if width else -1)
        layout.set_wrap(Pango.WrapMode.WORD)
        layout.set_text(s, -1)
        tw, th = layout.get_pixel_size()
        dx = {'left': 0, 'right': -tw}[anchor]
        cr.move_to(x + dx, y)
        cr.set_source_rgba(ink.red, ink.green, ink.blue, alpha)
        PangoCairo.show_layout(cr, layout)
        return tw, th

    # Title band.
    text(_('The Bible Family Tree'), 24, 18, size=2.0, bold=True)
    subtitle = (_('The English Bibles read today, placed by how literally '
                  'they translate')
                if view.arrangement == 'line' else
                _('The English Bibles read today, and the Bibles they came '
                  'from'))
    text(subtitle, 24, 58, size=1.15, italic=True, alpha=0.7)

    # The drawing, then the Bibles and notes on it.
    cr.save()
    cr.translate(0, PLATE_HEAD)
    side = DOT * 2 + 8

    def printed_width(node):
        """A Bible's width in the poster's type, not the screen's: a line cut
        for the screen's ran through "1568"."""
        year = node_year(node.record)
        return (8 + side + 4
                + _measure(layout, short_name(node.record), PLATE_BASE, 0.9)
                + (4 + _measure(layout, year, PLATE_BASE, 0.8, bold=False)
                   if year else 0))

    view._paint(cr, fl.WIDTH, fl.HEIGHT, ink, PLATE_BASE, None,
                widths={nid: printed_width(n)
                        for nid, n in view._nodes.items()})
    for node in view._nodes.values():
        _paint_mark(cr, node.x, node.y, node.spot, ink)
        name = short_name(node.record)
        year = node_year(node.record)
        desc = Pango.FontDescription.from_string('Adwaita Sans')
        desc.set_size(int(0.9 * PLATE_BASE))
        desc.set_weight(Pango.Weight.BOLD)      # as text() draws it
        layout.set_width(-1)
        layout.set_font_description(desc)
        layout.set_text(name, -1)
        name_w, name_h = layout.get_pixel_size()
        top = node.y - name_h / 2
        if node.left:           # year · name · mark, ending at the mark
            x = node.x - side / 2 - 4
            text(year, x - name_w - 4, top + 1, size=0.8, alpha=0.55,
                 anchor='right')
            text(name, x - name_w, top, size=0.9, bold=True)
        else:
            x = node.x + side / 2 + 4
            text(name, x, top, size=0.9, bold=True)
            text(year, x + name_w + 4, top + 1, size=0.8, alpha=0.55)
    notes = zip(view._note_spots, view._notes) if view._show_notes else ()
    for (_year_y, top), note in notes:
        text(note.text, fl.NOTE_LEFT, top, size=0.95, italic=True,
             serif=True, width=fl.NOTE_WIDTH, alpha=0.75)
    cr.restore()

    # Key and source line.
    y = PLATE_HEAD + fl.HEIGHT + 14
    x = 24
    for spot_kind, words in (
            ('band', _('published charts place it')),
            ('measured', _('measured in Scriptura')),
            ('class', _('described by its makers')),
            (None, _('no place on the Line')),):
        spot = (bible_family.Place(spot_kind, 0.5, 0.5, 0.5)
                if spot_kind else None)
        _paint_mark(cr, x + DOT, y + 9, spot, ink)
        x += DOT * 2 + 6 + text(words, x + DOT * 2 + 6, y, size=0.85)[0] + 22
    x = 24
    y += 28
    for dash, width, words in (([], 1.6, _('a revision of')),
                               ([1.5, 3.0], 1.1, _('reworded from')),
                               ([5.0, 4.0], 1.1, _('drew on'))):
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.6)
        cr.set_line_width(width)
        cr.set_dash(dash)
        cr.move_to(x, y + 9)
        cr.line_to(x + 30, y + 9)
        cr.stroke()
        cr.set_dash([])
        x += 38 + text(words, x + 38, y, size=0.85)[0] + 22
    if view.arrangement == 'line':
        for draw, words in ((_key_bar, _('published range')),
                            (_key_bracket, _('its makers’ word'))):
            cr.save()
            cr.translate(x, y + 1)
            draw(cr, 22, 16, ink)
            cr.restore()
            x += 28 + text(words, x + 28, y, size=0.85)[0] + 22
    text(_('Scriptura · every fact and its source is in the app’s Bible '
           'Family Tree'), fl.WIDTH - 24, y + 30, size=0.75, alpha=0.55,
         anchor='right')
    cr.restore()


class _OutlineRow(Gtk.ListBoxRow):
    """One Bible in the list: the thin lines that join it to its parent, its
    dot, and its name, year and whether you have it. `trail` says for each
    Bible above it in its line whether that one has a sibling further down,
    whose line passes this row; `last`, whether it has none itself."""

    STEP = 18

    def __init__(self, record, trail, last, parent, reworded):
        super().__init__()
        self.record = record
        self._trail, self._last, self._parent = trail, last, parent
        self._reworded = reworded
        self._lines = Gtk.DrawingArea(
            accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self._lines.set_content_width(len(trail) * self.STEP + 24)
        self._lines.set_draw_func(self._draw)
        redraw_on_contrast(self._lines)
        self._name = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self._name.set_max_width_chars(1)       # wrap at the pane, not beyond
        self._name.set_margin_top(5)
        self._name.set_margin_bottom(5)
        self._name.set_margin_end(14)
        box = Gtk.Box()
        box.append(self._lines)
        box.append(self._name)
        self.set_child(box)
        self.refresh(None, False)

    def refresh(self, installed, reading):
        facts = [bible_family.title(self.record),
                 bible_family.year_beside(self.record),
                 _('You are reading this') if reading
                 else _('Installed') if installed else '']
        text = ' · '.join(f for f in facts if f)
        if self._reworded:
            text += '  ' + _('(reworded)')
        self._name.set_label(text)
        for css in ('family-line-name', 'accent'):
            if reading:
                self._name.add_css_class(css)
            else:
                self._name.remove_css_class(css)

    def _draw(self, area, cr, w, h):
        ink = area.get_color()
        cr.set_source_rgba(ink.red, ink.green, ink.blue,
                           lift(0.3, high_contrast()))
        cr.set_line_width(1.0)

        def at(level):
            return 12.5 + level * self.STEP

        x, y = at(len(self._trail)), round(h / 2) + 0.5
        for level, more in enumerate(self._trail[1:]):
            if more:
                cr.move_to(at(level), 0)
                cr.line_to(at(level), h)
        if self._trail:
            up = at(len(self._trail) - 1)
            cr.move_to(up, 0)
            cr.line_to(up, y if self._last else h)
            cr.move_to(up, y)
            cr.line_to(x, y)
        if self._parent:
            cr.move_to(x, y)
            cr.line_to(x, h)
        cr.stroke()
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 1.0)
        cr.arc(x, y, 3.5, 0, 2 * math.pi)
        cr.fill()


class _OutlineList(Gtk.ListBox):
    """Tab comes in at `at`, the Bible being read, where the list opened: the
    first row would take the reader back to the top."""

    at: Gtk.Widget | None = None

    def do_focus(self, direction):
        if (direction == Gtk.DirectionType.TAB_FORWARD
                and self.at is not None and self.get_focus_child() is None):
            return self.at.grab_focus()
        return Gtk.ListBox.do_focus(self, direction)


class FamilyOutline:
    """The same family as an indented list: parents above their children,
    in time order, for readers who want it without the drawing."""

    def __init__(self, on_open_card):
        self._on_open_card = on_open_card
        self._list = _OutlineList()
        self._list.add_css_class('family-outline')
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.connect('row-activated', self._on_row)
        self._last = None
        members = set(bible_family.family_members())
        edges = fl.edges()
        # A Bible's main parent is the first in the data, as everywhere
        # else (the Card, the sentence, the Up key): Matthew's Bible sat
        # under Coverdale here while the Card called it Tyndale's.
        main: dict = {}
        for e in edges:
            if e.kind != 'drew':
                main.setdefault(e.child, e)
        self._parent = {c: e.parent for c, e in main.items()}
        kids: dict[str, list] = {}
        for child, e in main.items():
            kids.setdefault(e.parent, []).append(child)
        roots = sorted((i for i in members if i not in main),
                       key=lambda i: _record(i)['year'])
        done: set[str] = set()

        def add(nid, trail, last):
            if nid in done:
                return
            done.add(nid)
            rec = _record(nid)
            row = _OutlineRow(rec, trail, last, bool(kids.get(nid)),
                              bool(trail) and main[nid].kind == 'para')
            self._list.append(row)
            below = sorted(kids.get(nid, []), key=lambda i: _record(i)['year'])
            for c in below:
                add(c, (*trail, not last), c is below[-1])

        for r in roots:
            add(r, (), True)
        clamp = Adw.Clamp(maximum_size=720)
        clamp.set_child(self._list)
        self.widget = Gtk.ScrolledWindow(vexpand=True)
        self.widget.set_policy(Gtk.PolicyType.NEVER,
                               Gtk.PolicyType.AUTOMATIC)
        self.widget.set_child(clamp)
        self._pending = None        # the Bible to open at, until it can
        self._open_idle = 0
        self.widget.connect('map', lambda _w: self._open_there())
        self.widget.get_vadjustment().connect(
            'changed', lambda _a: self._open_there())

    def refresh(self, installed, reading):
        """Say on each row what is installed and what is being read, and
        open at that one: when it changes, not at every refresh, as the
        drawing does."""
        installed_by_id = bible_family.installed_map(installed)
        here = bible_family.node_for_module(reading) if reading else None
        for row in self._rows():
            is_reading = row.record is here
            row.refresh(installed_by_id.get(row.record['id']), is_reading)
            if is_reading and row is not self._list.at:
                self._list.at = self._pending = row
        if self.widget.get_mapped():
            self._open_there()

    def _open_there(self):
        """Scroll to the Bible being read, a third of the way down, once the
        list is laid out: before that the scroll clamps to the top."""
        if self._pending is None or self._open_idle:
            return

        def go():
            self._open_idle = 0
            row, vadj = self._pending, self.widget.get_vadjustment()
            if row is None or not self.widget.get_mapped():
                return GLib.SOURCE_REMOVE
            ok, bounds = row.compute_bounds(self._list)
            if ok and 0 < bounds.get_height() <= (vadj.get_upper()
                                                  - bounds.get_y()):
                self._pending = None
                vadj.set_value(max(0.0, bounds.get_y()
                                   - vadj.get_page_size() / 3))
            return GLib.SOURCE_REMOVE
        self._open_idle = GLib.idle_add(go)

    def _on_row(self, _list, row):
        self._last = row
        self._on_open_card(row.record['id'])

    def show_node(self, node_id, then=None):
        self._pending = None        # it beats the Bible being read
        for row in self._rows():
            if row.record['id'] == node_id:
                self._last = row
                row.grab_focus()     # the list scrolls to its focus
                break
        if then is not None:
            then()

    def _rows(self):
        row = self._list.get_first_child()
        while row is not None:
            yield row
            row = row.get_next_sibling()

    def focus_last(self):
        if self._last is not None and self._last.get_mapped():
            self._last.grab_focus()
