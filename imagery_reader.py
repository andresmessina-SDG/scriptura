"""imagery_reader.py — the Bible Imagery pane subsystem.

Shows imagery for the verse the partnered Bible pane is on, in two tabs
(an Adw.ViewSwitcher over an Adw.ViewStack):

  * **Art**   — illustrations/paintings/icons/glass. The kind of the picture
    whose passage is closest to the verse stands large; the other kinds follow
    small, under "More pictures". A verse with none shows its chapter's.
  * **Where** — photos of the places named in the verse (with a confidence cue
    for contested identifications), then maps covering the passage.

The tab the reader chose holds from verse to verse; the switcher shows when
there is a Where to turn to. **Contents** (imagery_browse) holds everything in
the pack. Mirrors catena_reader's compose-and-drive shape. Follows the
partnered Bible pane and degrades gracefully — never locks down.
"""

from functools import partial
import logging
import os
import re
import threading
import weakref

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib, Pango

from a11y import set_accessible_label, set_role
from gtk_utils import clear_children, fade_in

from archaeology_layout import PhotoLayout
import imagery_bridge
import imagery_browse
import paths
from imagery_browse import (TRADITION_LABEL, ColumnsLayout, ContentsPage, Rsvg,
                            reference, tile, tiles)
from i18n import _, ngettext, book_label

if Rsvg is not None:
    import cairo

_log = logging.getLogger('scriptura.imagery')


def _crisp_worker(viewer_ref, state, svg_lock, gen, svg, w, h, ox, oy, dw, dh):
    """Render the zoomed SVG viewport on a worker thread without holding a
    strong reference to the ZoomViewer widget."""
    if gen != state[0] or w <= 0 or h <= 0:
        return
    with svg_lock:
        if gen != state[0]:
            return
        try:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        except (cairo.Error, MemoryError):
            _log.warning('crisp SVG surface allocation failed (%dx%d)', w, h)
            return
        cr = cairo.Context(surf)
        cr.translate(-ox, -oy)
        vp = Rsvg.Rectangle()
        vp.x = vp.y = 0
        vp.width, vp.height = dw, dh
        try:
            svg.render_document(cr, vp)
        except GLib.Error:
            return
        surf.flush()
        data = GLib.Bytes.new(bytes(surf.get_data()))
        stride = surf.get_stride()
    if gen == state[0]:
        GLib.idle_add(_deliver_crisp, viewer_ref, gen, data, w, h, stride)


def _deliver_crisp(viewer_ref, gen, data, w, h, stride):
    viewer = viewer_ref()
    if viewer is not None:
        return viewer._apply_crisp(gen, data, w, h, stride)
    return GLib.SOURCE_REMOVE


def _credit_line(item):
    """'Jan Luyken (1705) — Rijksmuseum, Amsterdam': the artist, the book or
    museum and the date, each said once, without the title."""
    line = item.get('attribution') or ''
    title = item.get('title') or ''
    line = re.sub(rf'(, |^){re.escape(title)}(?=$|[ ,(])(, )?',
                  lambda m: m[1] and (m[2] or ''), line, count=1) if title else line
    line = line[:1].upper() + line[1:]
    artist, year = item.get('artist') or '', item.get('year')
    if year and re.search(r'\d{3}|\dth c\.', line):
        year = None
    who = artist if artist not in line and artist != 'Unknown artist' else ''
    lead = ', '.join(str(b) for b in (who, year if who else None) if b)
    return ' · '.join(
        str(b) for b in (lead, line, None if who else year) if b)


def _place_credit(place):
    """The photographer and the licence, which the photographs ask for."""
    credit = ' · '.join(
        b for b in (place.get('credit'), place.get('license')) if b)
    # LRM prefix: an RTL photographer name would otherwise reorder the
    # ' · '-joined line in display.
    return '\u200e' + credit if credit else ''


def _place_labels(place, pane=None):
    """The words on one place: its name, its name today, what the photograph
    shows and whose it is, and the low-confidence cue. Shared by the imagery
    pane and the catena pane's place dialog (which passes no pane, so the
    caption gets no dictionary attachment)."""
    name = imagery_bridge.place_display_name(place['ancient_name'])
    out = [_words(name, 'imagery-title')]
    # 'Hauran, today Hauran' says nothing the name did not.
    if place.get('modern_name') and place['modern_name'] != name:
        out.append(_words(
            _('Today {place}').format(place=place['modern_name']), 'stone-small'))
    if place.get('caption'):
        cap = _words(place['caption'], 'stone-small')
        if pane is not None:
            pane.attach_dict_to_label(cap)
        out.append(cap)
    if _place_credit(place):
        out.append(_words(_place_credit(place), 'stone-small'))
    # Don't assert a contested identification as fact. OpenBible confidence
    # is 0-100 (its 0-1000 score, normalised).
    conf = place.get('confidence')
    if conf is not None and conf < 50:
        out.append(_words(_('Traditional / uncertain identification'),
                          'stone-small'))
    return out


def _one_per_photograph(places):
    """Sodom and Gomorrah are shown by one photograph: one plate, both names."""
    out: dict = {}
    for place in places:
        name = imagery_bridge.place_display_name(place['ancient_name'])
        first = out.setdefault(place['source_url'] or place['place_id'],
                               dict(place, ancient_name=name))
        if name not in first['ancient_name'].split(' · '):
            first['ancient_name'] += f' · {name}'
            first['confidence'] = min(
                (c for c in (first['confidence'], place['confidence'])
                 if c is not None), default=None)
    return list(out.values())


def _words(text, css):
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.add_css_class(css)
    return label


def present_place_dialog(root, place):
    """A small dialog showing one place's photo and identification.

    Used by the catena pane's place chips — 'a quote on Acts 13 highlights
    the place' — so the cross-link never has to displace either pane (with
    two panes, swapping one to the imagery module would evict the Bible or
    the commentary the user is reading)."""
    if root is None:
        return
    dialog = Adw.Dialog()
    dialog.set_title(imagery_bridge.place_display_name(place['ancient_name']))
    dialog.set_content_width(460)
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.set_margin_start(16)
    box.set_margin_end(16)
    box.set_margin_top(4)
    box.set_margin_bottom(16)

    if place['path'] and os.path.exists(place['path']):
        pic = Gtk.Picture()
        pic.set_paintable(imagery_browse.Smooth(_texture(place['path']), pic))
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_can_shrink(True)
        pic.set_alternative_text(
            imagery_bridge.place_display_name(place['ancient_name']))
        pic.set_size_request(-1, 280)
        box.append(pic)

    for lbl in _place_labels(place):
        box.append(lbl)

    view.set_content(box)
    dialog.set_child(view)
    dialog.present(root)


class ZoomViewer(Gtk.ScrolledWindow):
    """Scroll-/button-to-zoom, drag-to-pan image view for the zoom dialog.

    Starts fitted to the viewport; zooming past fit sizes the picture
    explicitly in natural-pixel multiples so the scrolled window provides the
    panning. The antique map scans are stored at full resolution, so zooming
    actually reveals the place names the fit view is too small to show.
    """

    _MAX = 4.0    # cap display at 400% of the image's natural pixels
    _STEP = 1.4   # multiplicative zoom per scroll notch / button press

    def __init__(self, texture, vector_path=None):
        super().__init__(hexpand=True, vexpand=True)
        self.texture = texture
        self._nw = texture.get_width() or 1
        self._nh = texture.get_height() or 1
        # SVG sources stay pixel-crisp at any zoom: the base raster shows
        # during interaction, and a viewport-sized sharp render (librsvg in
        # a worker thread, ~200 ms) overlays it when the view settles —
        # re-rendering the whole sheet at 4x would take seconds.
        self._svg = None
        if vector_path is not None and Rsvg is not None:
            try:
                self._svg = Rsvg.Handle.new_from_file(vector_path)
            except GLib.Error:
                pass
        self.crisp_layer = Gtk.Picture()    # dialog pins this over the view
        self.crisp_layer.set_visible(False)
        self.crisp_layer.set_can_target(False)   # input falls through
        self._render_id = 0
        self._render_gen = 0
        # Plain single-element counter shared with crisp-render worker threads
        # so workers never hold a strong reference to this GTK widget.
        self._render_state = [0]
        self._svg_lock = threading.Lock()
        self._anchor_tick = 0
        self._grab_cursor: Gdk.Cursor | None = None
        for adj in (self.get_hadjustment(), self.get_vadjustment()):
            adj.connect('value-changed', lambda *_a: self._invalidate_crisp())
            adj.connect('notify::page-size', self._on_viewport_resized)
        self._scale = None        # None == fitted; otherwise display/natural
        self._pan0 = (0.0, 0.0)
        self._pending = None      # (frac_x, frac_y, vx, vy) anchor after a zoom
        self._pinch = None        # (base_scale, frac_x, frac_y, cx, cy) during pinch
        self._changed_cb = None

        self._pic = Gtk.Picture()
        self._pic.set_paintable(imagery_browse.Smooth(texture, self._pic))
        self._pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._pic.set_can_shrink(True)
        self._pic.set_halign(Gtk.Align.CENTER)
        self._pic.set_valign(Gtk.Align.CENTER)
        self.set_child(self._pic)

        # Two-finger scroll pans the image — the GtkScrolledWindow does this
        # natively once the picture overflows the viewport, so we don't touch
        # scroll events. Pinch zooms; mouse users get click-drag panning and
        # the header-bar buttons.
        pinch = Gtk.GestureZoom()
        pinch.connect('begin', self._on_pinch_begin)
        pinch.connect('scale-changed', self._on_pinch_scale)
        self.add_controller(pinch)
        drag = Gtk.GestureDrag()
        drag.connect('drag-begin', self._on_drag_begin)
        drag.connect('drag-update', self._on_drag_update)
        self.add_controller(drag)

        # Everything above is pointer-only: pinch, click-drag pan, scroll.
        # WCAG 2.5.7 wants a single-pointer/keyboard route to the same
        # thing, so the viewer takes focus and answers the keys every image
        # viewer uses. The header buttons already cover zoom; panning had
        # no alternative to dragging at all.
        self.set_focusable(True)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        self.connect('unrealize', self._on_unrealize)

    def _on_unrealize(self, *_a):
        self._render_gen += 1
        self._render_state[0] = self._render_gen
        if self._render_id:
            GLib.source_remove(self._render_id)
            self._render_id = 0
        if self._anchor_tick:
            self.remove_tick_callback(self._anchor_tick)
            self._anchor_tick = 0
        self._pending = None
        self.crisp_layer.set_paintable(None)
        self.crisp_layer.set_visible(False)

    def let_go(self, *_a):
        """Free the picture. For a dialog's `closed`: the widgets of a closed
        dialog hold one another through their handlers, and so stay for good.
        Not for `unrealize`, which also comes when a narrow window turns the
        dialog into a sheet."""
        self._svg = None
        self.texture = None
        self._pic.set_paintable(None)

    def _on_viewport_resized(self, *_a):
        self._invalidate_crisp()
        if self._changed_cb is not None:
            self._changed_cb()

    _PAN_STEP = 64      # px per arrow press, at the current display scale

    def _on_key(self, _controller, keyval, _keycode, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.zoom_in()
            return True
        if keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.zoom_out()
            return True
        if keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self.reset()
            return True
        pan = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0),
               Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1)}.get(keyval)
        if pan is None:
            return False
        dx, dy = pan
        for adj, step in ((self.get_hadjustment(), dx * self._PAN_STEP),
                          (self.get_vadjustment(), dy * self._PAN_STEP)):
            if not step:
                continue
            adj.set_value(min(max(adj.get_value() + step, adj.get_lower()),
                              max(adj.get_lower(),
                                  adj.get_upper() - adj.get_page_size())))
        return True

    # ── state ────────────────────────────────────────────────────────────────

    def set_changed_cb(self, cb):
        self._changed_cb = cb

    def set_texture(self, texture, vector_path=None):
        """Swap the displayed image in place, keeping the zoom/pan state —
        the map era pair shares one geometry, so the view must not jump."""
        self.texture = texture
        self._nw = texture.get_width() or 1
        self._nh = texture.get_height() or 1
        self._pic.set_paintable(imagery_browse.Smooth(texture, self._pic))
        if self._scale is not None:
            self._pic.set_size_request(int(self._nw * self._scale),
                                       int(self._nh * self._scale))
        self._svg = None
        if vector_path is not None and Rsvg is not None:
            try:
                self._svg = Rsvg.Handle.new_from_file(vector_path)
            except GLib.Error:
                pass
        self._invalidate_crisp()

    # ── crisp vector overlay ─────────────────────────────────────────────────
    # Any pan or zoom hides the sharp layer (the base raster shows through);
    # once the view rests for 120 ms the visible window is re-rendered from
    # the SVG at display resolution off the main thread and overlaid.

    def _invalidate_crisp(self):
        self._render_gen += 1
        self._render_state[0] = self._render_gen
        if self._render_id:
            GLib.source_remove(self._render_id)
            self._render_id = 0
        if self._svg is None:
            self.crisp_layer.set_visible(False)
            return
        self.crisp_layer.set_visible(False)
        if self._scale is None or self._eff() <= 1.001:
            return    # the natural-size decode is already exact
        self._render_id = GLib.timeout_add(120, self._start_crisp_render)

    def _start_crisp_render(self):
        self._render_id = 0
        svg = self._svg
        if svg is None or self._scale is None:
            return GLib.SOURCE_REMOVE
        self._render_gen += 1
        self._render_state[0] = self._render_gen
        s = min(self._eff(), self._MAX)
        sf = self.get_scale_factor() or 1
        vw, vh = self.get_width(), self.get_height()
        if vw <= 0 or vh <= 0:
            return GLib.SOURCE_REMOVE
        dw, dh = self._nw * s, self._nh * s
        ox = self.get_hadjustment().get_value() - max(0.0, (vw - dw) / 2)
        oy = self.get_vadjustment().get_value() - max(0.0, (vh - dh) / 2)
        threading.Thread(
            target=_crisp_worker, daemon=True,
            args=(weakref.ref(self), self._render_state, self._svg_lock,
                  self._render_gen, svg,
                  int(vw * sf), int(vh * sf),
                  ox * sf, oy * sf, dw * sf, dh * sf)).start()
        return GLib.SOURCE_REMOVE

    def _apply_crisp(self, gen, data, w, h, stride):
        # a pan/zoom after this render started has already queued a fresh one
        if (gen != self._render_gen or self._scale is None
                or not self.get_realized()):
            return GLib.SOURCE_REMOVE
        self.crisp_layer.set_paintable(Gdk.MemoryTexture.new(
            w, h, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, data, stride))
        self.crisp_layer.set_visible(True)
        return GLib.SOURCE_REMOVE

    def _fit(self):
        vw, vh = self.get_width(), self.get_height()
        if vw <= 0 or vh <= 0:
            return 1.0
        return min(vw / self._nw, vh / self._nh)

    def _eff(self):
        return self._fit() if self._scale is None else self._scale

    def _ceil(self):
        return max(self._fit(), self._MAX)

    def can_zoom_in(self):
        return self._eff() < self._ceil() - 1e-3

    def can_zoom_out(self):
        return self._scale is not None

    # ── apply ────────────────────────────────────────────────────────────────

    def _apply(self):
        if self._scale is None:
            self._pic.set_content_fit(Gtk.ContentFit.CONTAIN)
            self._pic.set_can_shrink(True)
            self._pic.set_hexpand(True)
            self._pic.set_vexpand(True)
            self._pic.set_size_request(-1, -1)
            self.set_cursor(None)
        else:
            self._pic.set_content_fit(Gtk.ContentFit.FILL)
            self._pic.set_can_shrink(False)
            self._pic.set_hexpand(False)
            self._pic.set_vexpand(False)
            self._pic.set_size_request(int(self._nw * self._scale),
                                       int(self._nh * self._scale))
            if self._grab_cursor is None:
                self._grab_cursor = Gdk.Cursor.new_from_name('grab', None)
            self.set_cursor(self._grab_cursor)
        if self._pending is not None:
            if self._anchor_tick:
                self.remove_tick_callback(self._anchor_tick)
            self._anchor_tick = self.add_tick_callback(self._restore_anchor)
        self._invalidate_crisp()
        if self._changed_cb is not None:
            self._changed_cb()

    def _content_fraction_at(self, vx, vy):
        vw, vh = self.get_width(), self.get_height()
        if self._scale is None:
            fit = self._fit()
            iw, ih = self._nw * fit, self._nh * fit
            mx, my = max(0.0, (vw - iw) / 2), max(0.0, (vh - ih) / 2)
            fx = min(max((vx - mx) / iw, 0.0), 1.0) if iw else 0.5
            fy = min(max((vy - my) / ih, 0.0), 1.0) if ih else 0.5
        else:
            dw, dh = self._nw * self._scale, self._nh * self._scale
            mx, my = max(0.0, (vw - dw) / 2), max(0.0, (vh - dh) / 2)
            fx = min(max((self.get_hadjustment().get_value() + vx - mx) / dw, 0.0), 1.0)
            fy = min(max((self.get_vadjustment().get_value() + vy - my) / dh, 0.0), 1.0)
        return fx, fy

    def _restore_anchor(self, *_a):
        self._anchor_tick = 0
        if self._pending is None or self._scale is None:
            return GLib.SOURCE_REMOVE
        fx, fy, vx, vy = self._pending
        self._pending = None
        vw, vh = self.get_width(), self.get_height()
        dw, dh = self._nw * self._scale, self._nh * self._scale
        mx, my = max(0.0, (vw - dw) / 2), max(0.0, (vh - dh) / 2)
        ha, va = self.get_hadjustment(), self.get_vadjustment()
        ha.set_value(min(max(fx * dw + mx - vx, 0.0),
                         max(0.0, ha.get_upper() - ha.get_page_size())))
        va.set_value(min(max(fy * dh + my - vy, 0.0),
                         max(0.0, va.get_upper() - va.get_page_size())))
        return GLib.SOURCE_REMOVE

    def _zoom_to(self, scale, anchor):
        fit = self._fit()
        scale = max(fit, min(scale, self._ceil()))
        if scale <= fit * 1.001:
            self._scale = None
            self._pending = None
        else:
            self._scale = scale
            self._pending = anchor
        self._apply()

    # ── controls ─────────────────────────────────────────────────────────────

    def _zoom_at(self, factor, x, y):
        """Zoom by `factor`, keeping what is under (x, y) where it is."""
        fx, fy = self._content_fraction_at(x, y)
        self._zoom_to(self._eff() * factor, (fx, fy, x, y))

    def zoom_in(self):
        self._zoom_at(self._STEP, self.get_width() / 2, self.get_height() / 2)

    def zoom_out(self):
        self._zoom_at(1 / self._STEP, self.get_width() / 2, self.get_height() / 2)

    def zoom_on_wheel(self):
        """Let a mouse's wheel zoom at the pointer. Two fingers on a touchpad
        still move the picture."""
        at = [0.0, 0.0]
        motion_ctrl = Gtk.EventControllerMotion()
        motion_ctrl.connect('motion', lambda _c, x, y: at.__setitem__(slice(None), (x, y)))
        self.add_controller(motion_ctrl)
        wheel = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL,
            propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def turned(ctrl, _dx, dy):
            if ctrl.get_unit() != Gdk.ScrollUnit.WHEEL:
                return False
            self._zoom_at(self._STEP ** -dy, *at)
            return True

        wheel.connect('scroll', turned)
        self.add_controller(wheel)

    def reset(self):
        self._scale = None
        self._pending = None
        self._apply()

    def _on_pinch_begin(self, gesture, _seq):
        ok, cx, cy = gesture.get_bounding_box_center()
        if not ok:
            cx, cy = self.get_width() / 2, self.get_height() / 2
        fx, fy = self._content_fraction_at(cx, cy)
        self._pinch = (self._eff(), fx, fy, cx, cy)

    def _on_pinch_scale(self, _gesture, scale):
        if self._pinch is None:
            return
        base, fx, fy, cx, cy = self._pinch
        self._zoom_to(base * scale, (fx, fy, cx, cy))

    def _on_drag_begin(self, _g, _x, _y):
        self._pan0 = (self.get_hadjustment().get_value(),
                      self.get_vadjustment().get_value())

    def _on_drag_update(self, _g, ox, oy):
        if self._scale is None:
            return
        h0, v0 = self._pan0
        self.get_hadjustment().set_value(h0 - ox)
        self.get_vadjustment().set_value(v0 - oy)


def zoom_buttons(viewer):
    """The three buttons a viewer's header carries: out, in, and fit."""
    buttons = []
    for icon, label, act in (
            ('scriptura-zoom-out-symbolic', _('Zoom out'), viewer.zoom_out),
            ('scriptura-zoom-in-symbolic', _('Zoom in'), viewer.zoom_in),
            ('scriptura-zoom-fit-best-symbolic', _('Fit to window'), viewer.reset)):
        btn = Gtk.Button(icon_name=icon, tooltip_text=label)
        set_accessible_label(btn, label)
        btn.connect('clicked', lambda _b, act=act: act())
        buttons.append(btn)
    out_btn, in_btn, fit_btn = buttons

    def sync():
        in_btn.set_sensitive(viewer.can_zoom_in())
        out_btn.set_sensitive(viewer.can_zoom_out())
        fit_btn.set_sensitive(viewer.can_zoom_out())
    viewer.set_changed_cb(sync)
    sync()
    return buttons


def picture_item(item):
    """A picture of the pack, as an item for an order of service."""
    view = ImageryReader._view(item)
    return {'kind': 'picture', 'source': 'art',
            'image': os.path.relpath(view['path'], paths.imagery_dir()),
            'title': view['title'], 'caption': view['title'],
            'credit': view['about']}


def order_button(root, item, toast):
    """Put the picture shown in the order of service."""
    btn = Gtk.Button(icon_name='scriptura-order-add-symbolic',
                     tooltip_text=_('Add to the order of service'))
    set_accessible_label(btn, _('Add to the order of service'))
    btn.connect('clicked', lambda _b: root.add_to_order([item()], toast))
    return btn


class ImageryReader:
    def __init__(self, pane=None):
        self._pane = pane
        self._at = None             # (book, chapter, verse, pack generation)
        self._shown = None          # what the page was last built from
        self._choice = 'art'        # the tab the reader last chose
        self._contents: ContentsPage | None = None
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ────────────────────────────────────────────────────────

    def _build_widget(self):
        self._root = Adw.BreakpointBin()
        self._root.set_size_request(280, 200)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._root.set_child(page)

        self._header = Gtk.Label(xalign=0)
        self._header.set_ellipsize(Pango.EllipsizeMode.END)
        self._header.add_css_class('title-4')

        # The place, and the app's page switcher over what it turns.
        self._stack = Adw.ViewStack(vexpand=True)
        self._switcher = Adw.InlineViewSwitcher(stack=self._stack)
        self._switcher.set_display_mode(
            Adw.InlineViewSwitcherDisplayMode.LABELS)
        self._switcher.add_css_class('round')
        self._switcher.add_css_class('page-switcher')
        self._contents_btn = Gtk.ToggleButton(tooltip_text=_('Contents'))
        set_accessible_label(self._contents_btn, _('Contents'))
        word = Gtk.Label(label=_('Contents'))
        icon = Gtk.Image(icon_name='scriptura-view-list-bullet-symbolic',
                         visible=False)
        face = Gtk.Box(halign=Gtk.Align.CENTER)
        face.append(word)
        face.append(icon)
        self._contents_btn.set_child(face)
        self._contents_btn.add_css_class('flat')
        self._contents_btn.set_valign(Gtk.Align.CENTER)
        self._contents_btn.connect('toggled', self._on_contents)
        bar = Gtk.CenterBox()
        bar.add_css_class('page-head')
        bar.add_css_class('imagery-head')
        bar.set_start_widget(self._header)
        bar.set_center_widget(self._switcher)
        bar.set_end_widget(self._contents_btn)
        page.append(bar)
        self._pages = Gtk.Stack(vexpand=True)
        self._pages.add_named(self._stack, 'verse')
        page.append(self._pages)
        # In a narrow pane the reference needs the room more than the word.
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 460sp'))
        narrow.add_setter(word, 'visible', False)
        narrow.add_setter(icon, 'visible', True)
        self._root.add_breakpoint(narrow)

        self._art_box, self._art_scroll = self._scrolling_list()
        self._where_box, self._where_scroll = self._scrolling_list()
        self._stack.add_titled_with_icon(
            self._art_scroll, 'art', _('Art'), 'scriptura-image-x-generic-symbolic')
        self._stack.add_titled_with_icon(
            self._where_scroll, 'where', _('Where'), 'scriptura-mark-location-symbolic')
        self._stack.connect('notify::visible-child-name', self._on_tab)

    def _scrolling_list(self):
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('imagery-list')
        scroll.set_child(box)
        imagery_browse.follow(scroll)
        return box, scroll

    # ── public drive ──────────────────────────────────────────────────────────

    def render_for(self, book, chapter, verse):
        """Show imagery for a verse (driven by the partnered Bible pane)."""
        at = (book, chapter, verse, imagery_bridge._generation)
        if at == self._at:      # synced panes send the same verse twice
            return
        if self._at is not None and at[3] != self._at[3]:
            # Another pack: Contents is built again when next opened.
            imagery_browse.forget()
            self._contents_btn.set_active(False)
            if self._contents is not None:
                self._pages.remove(self._contents)
                self._contents = None
        self._at = at
        if not (book and chapter and verse):
            self._shown = None
            self._name_page()
            clear_children(self._art_box)
            self._art_box.append(self._status(
                'scriptura-image-x-generic-symbolic',
                _('Open a Bible alongside this pane'),
                _('Navigate there to see illustrations, maps, and photos of the '
                  'places named in each verse.')))
            self._show_tab(False)
            return

        try:
            art = imagery_bridge.art_for(book, chapter, verse)
            maps = imagery_bridge.maps_for(book, chapter, verse)
            places = imagery_bridge.places_for(book, chapter, verse)
            photos = imagery_bridge.photos_for(book, chapter, verse)
            near = [] if art else imagery_bridge.art_in_chapter(book, chapter)
            nearest = ([] if art or near
                       else imagery_bridge.nearest_art(book, chapter))
        except Exception:
            _log.exception('imagery lookup failed')
            art, maps, places, photos, near, nearest = [], [], [], [], [], []

        self._name_page()
        # Half of all steps from verse to verse change nothing here: the page
        # then stays as it is, where the reader had it.
        shown = (at[3], art, maps, places, photos, near, nearest)
        if shown == self._shown:
            return
        self._shown = shown
        fade_in(self._stack)
        for box, scroll in ((self._art_box, self._art_scroll),
                            (self._where_box, self._where_scroll)):
            clear_children(box)
            scroll.get_vadjustment().set_value(0)
        if art:
            self._build_art(art)
        else:
            self._build_near(near, nearest)
        self._build_where(maps, places, photos)
        self._show_tab(bool(maps or places or photos), bool(art or near))

    def _name_page(self):
        if self._contents_btn.get_active() or not (self._at and all(self._at[:3])):
            self._header.set_text(_('Scripture in Art'))
        else:
            book, chapter, verse, _gen = self._at
            self._header.set_text(f'{book_label(book)} {chapter}:{verse}')

    def _show_tab(self, has_where, has_art=True):
        """The tab the reader chose, or the other when that one is empty."""
        self._switcher.set_visible(
            has_where and not self._contents_btn.get_active())
        self._has_where, self._has_art = has_where, has_art
        choice = self._choice
        if choice == 'where' and not has_where:
            choice = 'art'
        elif choice == 'art' and has_where and not has_art:
            choice = 'where'
        self._turning = True
        self._stack.set_visible_child_name(choice)
        self._turning = False

    _turning = False
    _has_where, _has_art = False, True

    def _on_tab(self, *_a):
        if not self._turning:
            self._choice = self._stack.get_visible_child_name()

    # ── art tab ───────────────────────────────────────────────────────────────

    def _build_art(self, items):
        """The kind of the closest picture, large; then the other kinds."""
        first = [i for i in items if i['tradition'] == items[0]['tradition']]
        kinds: dict[str, list] = {}
        for it in items:
            if it not in first:
                kinds.setdefault(it['tradition'], []).append(it)
        more = [it for group in kinds.values() for it in group]
        views = [self._view(it) for it in first + more]
        self._art_box.append(self._plates(
            [self._image_plate(it, views, at) for at, it in enumerate(first)]))
        if not more:
            return
        self._art_box.append(self._head(
            ngettext('More pictures ({n})', 'More pictures ({n})', len(more))
            .format(n=len(more))))
        grid: list[Gtk.Button] = []
        for tradition, group in kinds.items():
            raw = TRADITION_LABEL.get(tradition)
            kind = _(raw) if raw else tradition.title()
            for it in group:
                grid.append(tile(
                    it['path'], it['title'], self._by(it),
                    partial(self._zoom, views, len(first) + len(grid)),
                    kind=kind))
                kind = ''
        self._art_box.append(tiles(grid))

    @staticmethod
    def _by(item):
        """The artist, or where the picture comes from, for a small one."""
        artist = item.get('artist')
        return artist if artist and artist != 'Unknown artist' \
            else _credit_line(item)

    def _build_near(self, near, nearest):
        """For a verse with no picture: the chapter's, or else the last one
        before it and the first after."""
        if near:
            self._art_box.append(self._head(_('Pictures in this chapter')))
        elif nearest:
            self._art_box.append(self._head(_('Nearest pictures')))
            self._art_box.append(_words(
                _('This chapter has none.'), 'stone-small'))
        else:
            self._art_box.append(self._status(
                'scriptura-image-x-generic-symbolic',
                _('No illustration for this verse'), ''))
            return
        grid = tiles([tile(it['path'], it['title'], reference(it),
                           partial(self._go, it))
                      for it in near or nearest])
        grid.add_css_class('imagery-after-head')
        self._art_box.append(grid)

    def _go(self, item):
        """Turn the Bible, and this page with it, to a picture's verse, on
        the tab that has it."""
        self._contents_btn.set_active(False)
        self._choice = 'where' if item['kind'] in ('map', 'photo') else 'art'
        self._show_tab(self._has_where, self._has_art)
        cb = getattr(self._pane, '_on_word_study_navigate', None)
        if cb is not None:
            cb(item['book'], item['chapter'], item['verse'])
        # A locked pane does not follow the Bible, but this was pressed in it.
        self.render_for(item['book'], item['chapter'], item['verse'])

    # ── where tab ───────────────────────────────────────────────────────────

    def _build_where(self, maps, places, photos):
        """The places the verse names, older photographs of them, then the
        maps of its passage."""
        places = _one_per_photograph(places)
        # A view from space shows little: last among the places, and small.
        far = [p for p in places if 'Copernicus' in (p['license'] or '')]
        near = [p for p in places if p not in far]
        # The modern map leads the antique ones for the same passage.
        maps = sorted(maps, key=lambda m: m['tradition'] != 'modern_map')
        views = [self._place_view(p) for p in near + far]
        views += [self._view(it) for it in photos + maps]
        if places:
            self._where_box.append(self._head(_('Places in this verse')))
        plates = [self._plate(p['path'] if self._has(p) else None,
                              _place_labels(p, pane=self._pane), views, at)
                  for at, p in enumerate(near)]
        if plates:
            self._where_box.append(self._plates(plates))
        if far:
            grid = []
            for at, p in enumerate(far, len(near)):
                name = imagery_bridge.place_display_name(p['ancient_name'])
                grid.append(tile(p['path'], name, p['caption'] or '',
                                 partial(self._zoom, views, at)))
            box = tiles(grid)
            box.add_css_class('imagery-after-head')
            self._where_box.append(box)
        at = len(places)
        for head, items in ((_('Older photographs'), photos), (_('Maps'), maps)):
            if items:
                self._where_box.append(self._head(head))
                self._where_box.append(self._plates(
                    [self._image_plate(it, views, at + k)
                     for k, it in enumerate(items)]))
            at += len(items)

    # ── plates ───────────────────────────────────────────────────────────────

    @staticmethod
    def _has(item):
        return bool(item['path'] and os.path.exists(item['path']))

    @staticmethod
    def _head(text):
        label = _words(text, 'imagery-head-line')
        set_role(label, Gtk.AccessibleRole.HEADING)
        return label

    @staticmethod
    def _plates(plates):
        box = Gtk.Box()
        box.set_layout_manager(ColumnsLayout())
        box.add_css_class('imagery-plates')
        for plate in plates:
            box.append(plate)
        return box

    def _image_plate(self, item, views, at):
        words = [_words(item['title'], 'imagery-title')]
        # A map's passage can be opened. A picture's is the verse already on
        # screen.
        if item['kind'] == 'map':
            chip = self._passage_chip(item)
            if chip is not None:
                words.append(chip)
        if item['caption']:
            words.append(_words(item['caption'], 'stone-small'))
        words.append(_words(_credit_line(item), 'stone-small'))
        return self._plate(item['path'] if self._has(item) else None,
                           words, views, at)

    def _plate(self, path, words, views, at):
        """A picture on the page, a button that enlarges it, and its words."""
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for label in words:
            text.append(label)
        if path is None:
            return text
        pic = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN,
                          alternative_text=views[at]['title'])
        try:
            if Rsvg is not None and path.endswith('.svg'):
                w, h = imagery_browse.svg_size(path)
                imagery_browse.fill(pic, path)
            else:
                texture = Gdk.Texture.new_from_filename(path)
                w, h = texture.get_width(), texture.get_height()
                pic.set_paintable(imagery_browse.Smooth(texture, pic))
        except GLib.Error as err:
            _log.warning('%s cannot be read: %s', path, err.message)
            return text
        plate = Gtk.Box()
        # The picture is the point: it may take more than in Scripture in
        # Stone.
        plate.set_layout_manager(PhotoLayout(w / h, w, tall=(420, 520, 0.56)))
        pic.set_overflow(Gtk.Overflow.HIDDEN)
        pic.add_css_class('stone-pic')
        btn = Gtk.Button(child=pic)
        btn.add_css_class('flat')
        btn.add_css_class('stone-photo')
        btn.set_cursor_from_name('pointer')
        btn.set_tooltip_text(_('Click to enlarge'))
        set_accessible_label(
            btn, _('Enlarge: {title}').format(title=views[at]['title']))
        btn.connect('clicked', lambda _b: self._zoom(views, at))
        plate.append(btn)
        plate.append(text)
        return plate

    def _passage_chip(self, item):
        """A map's passage, which turns the Bible pane to its start. None
        when it has no passage, or no pane to turn."""
        label = item.get('passage_label')
        cb = getattr(self._pane, '_on_word_study_navigate', None)
        if not (label and cb):
            return None
        label = imagery_bridge.passage_label(label)
        btn = Gtk.Button(label=label, halign=Gtk.Align.START)
        btn.add_css_class('flat')
        btn.add_css_class('stone-ref')
        btn.set_can_shrink(True)
        tip = _('Open {ref} in the Bible pane').format(ref=label)
        btn.set_tooltip_text(tip)
        set_accessible_label(btn, tip)
        btn.connect('clicked', lambda _b: self._go(item))
        return btn

    # ── contents ─────────────────────────────────────────────────────────────

    def _on_contents(self, btn):
        opened = btn.get_active()
        contents = self._contents
        if contents is None:
            contents = self._contents = ContentsPage(self._go)
        if opened and self._at is not None:
            contents.go_to(self._at[0], self._at[1])
        if contents.get_parent() is None:
            self._pages.add_named(contents, 'contents')
        self._pages.set_visible_child_name('contents' if opened else 'verse')
        self._switcher.set_visible(self._has_where and not opened)
        self._name_page()

    # ── the enlarged view ─────────────────────────────────────────────────────

    @staticmethod
    def _view(item):
        about = [item['caption'], _credit_line(item)]
        return {'path': item['path'], 'title': item['title'],
                'about': ' · '.join(b for b in about if b),
                'link': item['source_url']}

    @staticmethod
    def _place_view(place):
        about = [place['caption'], _place_credit(place)]
        return {'path': place['path'],
                'title': imagery_bridge.place_display_name(place['ancient_name']),
                'about': ' · '.join(b for b in about if b),
                'link': place['source_url']}

    def _zoom(self, views, at):
        """A picture enlarged, with its credit, and the way to the page's
        others."""
        root = self._root.get_root()
        if root is None or not self._has(views[at]):
            return
        at = sum(self._has(v) for v in views[:at])
        views = [v for v in views if self._has(v)]
        dialog = Adw.Dialog(content_width=1000, content_height=800)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Toasts confirm the copy actions; local to the dialog since the
        # reader has no window toast hook (and the dialog overlays the pane).
        toaster = Adw.ToastOverlay(child=view)
        viewer = ZoomViewer(_texture(views[at]['path']))
        dialog.connect('closed', viewer.let_go)

        def toast(msg):
            toaster.add_toast(Adw.Toast.new(msg))

        def copy_image(_b):
            # Provide explicit image/png bytes: a bare texture value only
            # works for same-process pastes (local reads skip
            # serialization); browsers and other apps negotiate a mime
            # type, and image/png is what they all accept. The texture
            # value rides along for GTK-native consumers.
            provider = Gdk.ContentProvider.new_union([
                Gdk.ContentProvider.new_for_bytes(
                    'image/png', viewer.texture.save_to_png_bytes()),
                Gdk.ContentProvider.new_for_value(viewer.texture),
            ])
            self._root.get_clipboard().set_content(provider)
            toast(_('Image copied'))

        def copy_credit(_b):
            v = views[at]
            self._root.get_clipboard().set(
                '\n'.join(b for b in (v['title'], v['about'], v['link']) if b))
            toast(_('Credit copied'))

        def load(path):
            viewer.set_texture(
                _texture(path),
                vector_path=path if path.endswith('.svg') else None)

        def modern(path):
            """Our own maps come in two eras: the same map, with the names of
            the present day."""
            other = path.removesuffix('_ancient.svg') + '_modern.svg'
            return other if path.endswith('_ancient.svg') \
                and os.path.exists(other) else None

        def show(index):
            nonlocal at
            at = index
            v = views[at]
            era.set_visible(modern(v['path']) is not None)
            if era.get_active():
                era.set_active(False)
            load(v['path'])
            viewer.reset()
            dialog.set_title(v['title'])
            about.set_label(v['about'])
            link.set_visible(bool(v['link']))
            if v['link']:
                link.set_uri(v['link'])
            set_accessible_label(viewer, f"{v['title']}. {v['about']}")
            for step, btn in turn.items():
                btn.set_sensitive(0 <= at + step < len(views))

        turn: dict[int, Gtk.Button] = {}
        if len(views) > 1:
            for step, icon, label in (
                    (1, 'scriptura-go-next-symbolic', _('Next picture')),
                    (-1, 'scriptura-go-previous-symbolic', _('Previous picture'))):
                btn = Gtk.Button(icon_name=icon, tooltip_text=label)
                set_accessible_label(btn, label)
                btn.connect('clicked', lambda _b, step=step: show(at + step))
                header.pack_end(btn)
                turn[step] = btn
        copy_btn = Gtk.Button(icon_name='scriptura-edit-copy-symbolic',
                              tooltip_text=_('Copy image'))
        set_accessible_label(copy_btn, _('Copy image'))
        copy_btn.connect('clicked', copy_image)
        header.pack_end(copy_btn)
        era = Gtk.ToggleButton(
            label=_('Today'),
            tooltip_text=_('Switch between Bible-time and present-day names'))
        era.connect('toggled', lambda btn: load(
            modern(views[at]['path']) if btn.get_active() else views[at]['path']))
        header.pack_end(era)
        for btn in zoom_buttons(viewer):
            header.pack_start(btn)
        header.pack_start(order_button(root, lambda: {
            'kind': 'picture', 'source': 'art',
            'image': os.path.relpath(views[at]['path'], paths.imagery_dir()),
            'title': views[at]['title'], 'caption': views[at]['title'],
            'credit': views[at]['about']}, toaster.add_toast))
        view.add_top_bar(header)

        about = _words('', 'stone-small')
        about.set_selectable(True)
        link = Gtk.LinkButton(label=_('Open the source page'))
        credit = Gtk.Button(label=_('Copy credit'),
                            tooltip_text=_("Copy the artwork's title, artist, "
                                           'and source'))
        credit.add_css_class('flat')
        credit.connect('clicked', copy_credit)
        acts = Gtk.Box(spacing=6)
        acts.append(link)
        acts.append(credit)
        foot = Adw.WrapBox(child_spacing=12, line_spacing=2,
                           justify=Adw.JustifyMode.SPREAD,
                           justify_last_line=True)
        foot.add_css_class('imagery-zoom-foot')
        foot.append(about)
        foot.append(acts)
        view.add_bottom_bar(foot)

        # The crisp SVG layer renders exactly the visible window, so it pins
        # to the viewport (an overlay), not to the scrolling content.
        overlay = Gtk.Overlay(child=viewer)
        overlay.add_overlay(viewer.crisp_layer)
        view.set_content(overlay)
        dialog.set_child(toaster)
        dialog.set_focus(viewer)
        show(at)
        dialog.present(root)

    # ── helpers ───────────────────────────────────────────────────────────────

    def _status(self, icon, title, detail):
        page = Adw.StatusPage()
        page.set_icon_name(icon)
        page.set_title(title)
        page.set_description(detail)
        page.set_vexpand(True)
        return page


def _texture(path):
    """The picture whole; an empty one where the file cannot be read."""
    try:
        return imagery_browse.texture(path)
    except GLib.Error as err:
        _log.warning('%s cannot be read: %s', path, err.message)
        return Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8,
                                     GLib.Bytes.new(bytes(4)), 4)
