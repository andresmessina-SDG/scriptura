"""imagery_reader.py — the Bible Imagery pane subsystem.

Shows imagery for the verse the partnered Bible pane is on, in two tabs
(an Adw.ViewSwitcher over an Adw.ViewStack):

  * **Art**   — illustrations/paintings/icons/glass. Harmonised by default:
    one tradition (the house-style engraving, sorted first by the bridge)
    is shown, with a "See this scene in other traditions (N)" expander
    revealing the rest — so the default view is always one coherent visual
    world.
  * **Where** — maps covering the passage, then photos of the places named
    in the verse (with a confidence cue for contested identifications).

Adaptive: the switcher only appears when *both* tabs have content; when one
is empty the populated tab is shown bare; when neither has content a single
Adw.StatusPage is shown. Mirrors catena_reader's compose-and-drive shape.
Follows the partnered Bible pane and degrades gracefully — never locks down.
"""

import logging
import os
import threading
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib, Pango

# librsvg for pixel-crisp SVG zoom (the generated maps); optional — without
# it SVGs zoom like rasters, scaled from their natural-size decode.
try:
    gi.require_version('Rsvg', '2.0')
    from gi.repository import Rsvg
    import cairo
except (ValueError, ImportError):   # pragma: no cover — runtime fallback
    Rsvg = None
from a11y import set_accessible_label
from gtk_utils import clear_children, fade_in

import imagery_bridge
from i18n import _, N_, ngettext, book_label

_log = logging.getLogger('scriptura.imagery')


class _ImageryPicture(Gtk.Picture):
    """A Gtk.Picture that caps its *natural* width so the card grid can pair
    cards into two columns. A plain Gtk.Picture reports the image's intrinsic
    width as its natural width, which makes the FlowBox treat a wide map as
    needing a full row (one column); capping the natural width lets two cards
    share a row, while hexpand still lets each fill its column."""
    __gtype_name__ = 'ScripturaImageryPicture'
    NAT_CAP = 340

    def do_measure(self, orientation, for_size):
        m, n, mb, nb = Gtk.Picture.do_measure(self, orientation, for_size)
        if orientation == Gtk.Orientation.HORIZONTAL:
            if n > self.NAT_CAP:
                n = self.NAT_CAP
                if m > n:
                    m = n
            return (m, n, -1, -1)   # horizontal measures carry no baseline
        return (m, n, mb, nb)


_TRADITION_LABEL = {
    'engraving': N_('Engravings'),
    'old_master': N_('Paintings'),
    'byzantine_icon': N_('Icons'),
    'illumination': N_('Illuminated manuscripts'),
    'stained_glass': N_('Stained glass'),
    'watercolor': N_('Watercolours'),
    'cartography': N_('Maps'),
}


def _meta_line(item):
    """'Artist · 1866' (or just one, or the map's passage scope)."""
    bits = []
    if item.get('artist'):
        bits.append(item['artist'])
    if item.get('year'):
        bits.append(str(item['year']))
    if not bits and item.get('passage_label'):
        bits.append(item['passage_label'])
    return ' · '.join(bits)


def _credit_text(item):
    """Multi-line credit for the clipboard: title, artist · year, and the
    full attribution — ready to paste under a slide. The artist/year line
    is skipped when the attribution already names the artist (same
    redundancy rule as the card)."""
    lines = []
    if item.get('title'):
        lines.append(item['title'])
    meta = _meta_line(item)
    artist = item.get('artist')
    attribution = item.get('attribution')
    if meta and not (artist and attribution and artist in attribution):
        lines.append(meta)
    if attribution:
        lines.append(attribution)
    return '\n'.join(lines)


def _place_labels(place, pane=None):
    """The identification labels for one place — name (with modern name),
    caption, photo credit/license, and the low-confidence cue. Shared by the
    imagery pane's place cards and the catena pane's place dialog (which
    passes no pane, so the caption gets no dictionary attachment)."""
    out = []
    name = imagery_bridge.place_display_name(place['ancient_name'])
    # 'Hauran · today Hauran' says nothing the name did not.
    if place.get('modern_name') and place['modern_name'] != name:
        name = _('{ancient} · today {modern}').format(
            ancient=name, modern=place['modern_name'])
    title = Gtk.Label(label=name, xalign=0, wrap=True)
    title.add_css_class('heading')
    out.append(title)

    if place.get('caption'):
        cap = Gtk.Label(label=place['caption'], xalign=0, wrap=True)
        cap.add_css_class('caption')
        cap.add_css_class('imagery-meta')
        if pane is not None:
            pane.attach_dict_to_label(cap)
        out.append(cap)

    # Photo credit + license — required for the CC/PD Commons photos.
    credit = ' · '.join(
        b for b in (place.get('credit'), place.get('license')) if b)
    if credit:
        # LRM prefix: an RTL photographer name would otherwise reorder the
        # ' · '-joined credit/license line in display.
        attr = Gtk.Label(label='\u200e' + credit, xalign=0, wrap=True)
        attr.add_css_class('caption')
        attr.add_css_class('imagery-meta')
        out.append(attr)

    # Confidence cue — don't assert a contested identification as fact.
    # OpenBible confidence is 0-100 (its 0-1000 score, normalised); flag
    # low-confidence modern identifications.
    conf = place.get('confidence')
    if conf is not None and conf < 50:
        note = Gtk.Label(label=_('Traditional / uncertain identification'),
                         xalign=0, wrap=True)
        note.add_css_class('caption')
        note.add_css_class('imagery-meta')
        out.append(note)
    return out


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
        pic = Gtk.Picture.new_for_filename(place['path'])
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
        self._tex = texture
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

        self._pic = Gtk.Picture.new_for_paintable(texture)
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
        if self._render_id:
            GLib.source_remove(self._render_id)
            self._render_id = 0
        if self._anchor_tick:
            self.remove_tick_callback(self._anchor_tick)
            self._anchor_tick = 0
        self._pending = None
        self.crisp_layer.set_paintable(None)
        self.crisp_layer.set_visible(False)
        self._svg = None
        self._tex = None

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
        self._tex = texture
        self._nw = texture.get_width() or 1
        self._nh = texture.get_height() or 1
        self._pic.set_paintable(texture)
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
        s = min(self._eff(), self._MAX)
        sf = self.get_scale_factor() or 1
        vw, vh = self.get_width(), self.get_height()
        if vw <= 0 or vh <= 0:
            return GLib.SOURCE_REMOVE
        dw, dh = self._nw * s, self._nh * s
        ox = self.get_hadjustment().get_value() - max(0.0, (vw - dw) / 2)
        oy = self.get_vadjustment().get_value() - max(0.0, (vh - dh) / 2)
        threading.Thread(
            target=self._crisp_worker, daemon=True,
            args=(self._render_gen, svg, sf,
                  int(vw * sf), int(vh * sf),
                  ox * sf, oy * sf, dw * sf, dh * sf)).start()
        return GLib.SOURCE_REMOVE

    def _crisp_worker(self, gen, svg, sf, w, h, ox, oy, dw, dh):
        if gen != self._render_gen or w <= 0 or h <= 0:
            return
        with self._svg_lock:
            if gen != self._render_gen:
                return
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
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
        if gen == self._render_gen:
            GLib.idle_add(self._apply_crisp, gen, data, w, h, stride)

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


class ImageryReader:
    def __init__(self, pane=None):
        self._pane = pane
        self._book = None
        self._chapter = None
        self._verse = None
        self._render_gen = -1
        self._pointer_cursor: Gdk.Cursor | None = None
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ────────────────────────────────────────────────────────

    def _build_widget(self):
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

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
        bar = Gtk.CenterBox()
        bar.add_css_class('page-head')
        bar.set_start_widget(self._header)
        bar.set_center_widget(self._switcher)
        self._root.append(bar)
        self._root.append(self._stack)

        self._art_box, self._art_scroll = self._scrolling_list()
        self._where_box, self._where_scroll = self._scrolling_list()
        self._stack.add_titled_with_icon(
            self._art_scroll, 'art', _('Art'), 'scriptura-image-x-generic-symbolic')
        self._stack.add_titled_with_icon(
            self._where_scroll, 'where', _('Where'), 'scriptura-mark-location-symbolic')

    def _scrolling_list(self):
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class('imagery-list')
        scroll.set_child(box)
        return box, scroll

    def _card_grid(self):
        """A run of cards that reflows to two columns when the pane is wide
        and collapses to one when narrow (a lone card still fills the width)."""
        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_min_children_per_line(1)
        grid.set_max_children_per_line(2)
        grid.set_homogeneous(True)
        grid.set_column_spacing(10)
        grid.set_row_spacing(10)
        grid.set_valign(Gtk.Align.START)
        return grid

    # ── public drive ──────────────────────────────────────────────────────────

    def render_for(self, book, chapter, verse):
        """Show imagery for a verse (driven by the partnered Bible pane)."""
        # Skip redundant rebuilds: the same verse can be broadcast again (e.g.
        # the back-broadcast between synced panes), and rebuilding re-queries
        # the catalog and reloads every card image from disk for no change.
        gen = imagery_bridge._generation
        if (book, chapter, verse, gen) == (
                self._book, self._chapter, self._verse, self._render_gen):
            return
        self._book, self._chapter, self._verse = book, chapter, verse
        self._render_gen = gen
        # New verse's imagery arrives with a soft fade instead of a pop
        # (the redundant-rebuild skip above never re-fades a same-verse
        # broadcast). First frame paints after the rebuild below.
        fade_in(self._stack)
        clear_children(self._art_box)
        clear_children(self._where_box)
        self._art_scroll.get_vadjustment().set_value(0)
        self._where_scroll.get_vadjustment().set_value(0)

        if not (book and chapter and verse):
            self._header.set_text(_('Scripture in Art'))
            self._switcher.set_visible(False)
            self._art_box.append(self._status(
                'scriptura-image-x-generic-symbolic',
                _('Open a Bible alongside this pane'),
                _('Navigate there to see illustrations, maps, and photos of the '
                  'places named in each verse.')))
            self._stack.set_visible_child_name('art')
            return

        try:
            art = imagery_bridge.art_for(book, chapter, verse)
            maps = imagery_bridge.maps_for(book, chapter, verse)
            places = imagery_bridge.places_for(book, chapter, verse)
        except Exception:
            _log.exception('imagery lookup failed')
            art, maps, places = [], [], []

        self._header.set_text(f'{book_label(book)} {chapter}:{verse}')
        self._build_art(art)
        self._build_where(maps, places)

        has_art = bool(art)
        has_where = bool(maps or places)
        # Tabs only earn their place when both sides have content.
        self._switcher.set_visible(has_art and has_where)
        self._stack.set_visible_child_name(
            'art' if (has_art or not has_where) else 'where')

    # ── art tab ───────────────────────────────────────────────────────────────

    def _build_art(self, items):
        if not items:
            self._art_box.append(self._status(
                'scriptura-image-x-generic-symbolic', _('No illustration for this verse'),
                _('Try a neighbouring verse, or a scene the artists depicted '
                  'more often. The Where tab may still have a map or places.')))
            return

        house = items[0]['tradition']
        default = [i for i in items if i['tradition'] == house]
        others = [i for i in items if i['tradition'] != house]

        grid = self._card_grid()
        for it in default:
            grid.insert(self._image_card(it), -1)
        self._art_box.append(grid)

        if others:
            expander = Gtk.Expander(
                label=ngettext('See this scene in other traditions ({n})',
                               'See this scene in other traditions ({n})',
                               len(others)).format(n=len(others)))
            expander.set_margin_top(4)
            # Defer decoding the hidden traditions until the reader expands
            # the disclosure — avoids decoding 5-10 unused images on every
            # verse navigation.
            built = False

            def _on_expand(exp, _pspec, items=others):
                nonlocal built
                if built or not exp.get_expanded():
                    return
                built = True
                inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
                inner.set_margin_top(8)
                prev = None
                tgrid: Any = None
                for it in items:
                    if it['tradition'] != prev:
                        inner.append(self._tradition_divider(it['tradition']))
                        tgrid = self._card_grid()
                        inner.append(tgrid)
                        prev = it['tradition']
                    tgrid.insert(self._image_card(it), -1)
                exp.set_child(inner)

            expander.connect('notify::expanded', _on_expand)
            self._art_box.append(expander)

    def _tradition_divider(self, tradition):
        raw = _TRADITION_LABEL.get(tradition)
        lbl = Gtk.Label(label=_(raw) if raw else tradition.title(),
                        xalign=0)
        lbl.add_css_class('caption')
        lbl.add_css_class('imagery-meta')
        return lbl

    # ── where tab ───────────────────────────────────────────────────────────

    def _build_where(self, maps, places):
        if not maps and not places:
            self._where_box.append(self._status(
                'scriptura-mark-location-symbolic', _('No places mapped for this verse'),
                _('Not every verse names a place. The Art tab may still have an '
                  'illustration.')))
            return

        # Lead with the modern vector map (Scriptura's modern aesthetic), then
        # the antique atlas maps for the same passage.
        maps = sorted(maps, key=lambda m: 0 if m['tradition'] == 'modern_map' else 1)
        if maps:
            mgrid = self._card_grid()
            for m in maps:
                mgrid.insert(self._image_card(m), -1)
            self._where_box.append(mgrid)

        if places:
            head = Gtk.Label(label=_('Places in this verse'), xalign=0)
            head.add_css_class('caption')
            head.add_css_class('imagery-meta')
            head.set_margin_top(4)
            self._where_box.append(head)
            pgrid = self._card_grid()
            for p in places:
                pgrid.insert(self._place_card(p), -1)
            self._where_box.append(pgrid)

    def _place_card(self, place):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class('card')
        card.add_css_class('imagery-card')
        # No hard min width: the card shrinks to fit a narrow pane (its picture
        # can_shrinks, its labels wrap). Two-column pairing is driven by the
        # picture's *natural* width cap (_ImageryPicture.NAT_CAP) instead, so
        # the grid still stays single-column until the pane is genuinely wide.

        if place['path'] and os.path.exists(place['path']):
            disp = imagery_bridge.place_display_name(place['ancient_name'])
            card.append(self._picture(
                place['path'], disp,
                zoom={'path': place['path'], 'title': disp}))

        for lbl in _place_labels(place, pane=self._pane):
            card.append(lbl)
        return card

    # ── shared card / picture / zoom ─────────────────────────────────────────

    def _image_card(self, item):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class('card')
        card.add_css_class('imagery-card')
        # See _place_card: no hard min width; pairing is natural-width-driven.

        if item['path'] and os.path.exists(item['path']):
            card.append(self._picture(item['path'], item['title'], zoom=item))

        if item.get('title'):
            title = Gtk.Label(label=item['title'], xalign=0, wrap=True)
            title.add_css_class('heading')
            card.append(title)

        meta = _meta_line(item)
        artist = item.get('artist')
        attribution = item.get('attribution')
        # Maps carry their passage scope ("Acts 13–14") as a navigation chip —
        # clicking drives the partnered Bible pane to the start of the range.
        # Art plates don't get one: their range is (almost always) the verse
        # already on screen, so a chip would be noise.
        chip = self._passage_chip(item) if item.get('kind') == 'map' else None
        # The chip already carries the passage label; don't repeat it as the
        # meta fallback line.
        if chip is not None and meta == item.get('passage_label'):
            meta = ''
        # Skip the "artist · year" meta line when the attribution already names
        # the artist — avoids showing "Schnorr · 1860" directly above
        # "Schnorr, Die Bibel in Bildern (1860)". Kept for maps (whose meta is a
        # passage scope, not the artist) and for items lacking attribution.
        if meta and not (artist and attribution and artist in attribution):
            meta_lbl = Gtk.Label(label=meta, xalign=0, wrap=True)
            meta_lbl.add_css_class('caption')
            meta_lbl.add_css_class('imagery-meta')
            card.append(meta_lbl)
        if chip is not None:
            card.append(chip)

        if attribution:
            attr = Gtk.Label(label=attribution, xalign=0, wrap=True)
            attr.add_css_class('caption')
            attr.add_css_class('imagery-meta')
            card.append(attr)
        return card

    def _passage_chip(self, item):
        """A slim outline chip carrying the item's passage label; clicking
        navigates the partnered Bible pane to the start of the covered range
        (mirrors the archaeology reader's verse chips). Returns None when the
        item carries no resolvable target or no pane callback is wired."""
        label = item.get('passage_label')
        book, chapter = item.get('book'), item.get('chapter')
        cb = getattr(self._pane, '_on_word_study_navigate', None)
        if not (label and book and chapter and cb):
            return None
        btn = Gtk.Button(label=label)
        btn.add_css_class('xref-chip')
        btn.set_halign(Gtk.Align.START)
        btn.set_can_shrink(True)
        btn.set_tooltip_text(
            _('Open {ref} in the Bible pane').format(ref=label))
        set_accessible_label(
            btn, _('Open {ref} in the Bible pane').format(ref=label))
        verse = item.get('verse') or 1
        btn.connect(
            'clicked',
            lambda _b, b=book, c=chapter, v=verse: cb(b, c, v))
        return btn

    def _picture(self, path, alt, zoom=None):
        pic = _ImageryPicture()
        pic.set_filename(path)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_can_shrink(True)
        pic.set_hexpand(True)
        pic.set_alternative_text(alt or '')
        # Gtk.Picture under-requests its height, so in a verse with several
        # cards the images get squeezed to slivers (worse the more cards
        # share the pane). Reserve a definite height from the image's aspect
        # ratio at a reference card width, so each renders at a sensible,
        # orientation-aware size regardless of how many cards there are.
        paintable = pic.get_paintable()
        iw = paintable.get_intrinsic_width() if paintable is not None else 0
        ih = paintable.get_intrinsic_height() if paintable is not None else 0
        aspect = ih / iw if iw and ih else 0.7
        pic.set_size_request(-1, max(150, min(int(360 * aspect), 420)))
        if zoom is not None:
            click = Gtk.GestureClick()
            click.connect('released', lambda *_a: self._zoom(zoom))
            pic.add_controller(click)
            pic.set_cursor(self._pointer())
        return pic

    def _pointer(self):
        if self._pointer_cursor is None:
            self._pointer_cursor = Gdk.Cursor.new_from_name('pointer', None)
        return self._pointer_cursor

    def _zoom(self, item):
        if not (item['path'] and os.path.exists(item['path'])):
            return
        root = self._root.get_root()
        if root is None:
            return
        dialog = Adw.Dialog()
        dialog.set_title(item.get('title') or _('Image'))
        dialog.set_content_width(960)
        dialog.set_content_height(720)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Toasts confirm the copy actions; local to the dialog since the
        # reader has no window toast hook (and the dialog overlays the pane).
        toaster = Adw.ToastOverlay()
        toaster.set_child(view)

        try:
            texture = Gdk.Texture.new_from_filename(item['path'])
        except GLib.Error:
            texture = None

        # Generated maps ship in two eras (same geometry, different labels);
        # the present-day sibling sits beside the ancient file.
        modern_path = None
        if item['path'].endswith('_ancient.svg'):
            sibling = item['path'][:-len('_ancient.svg')] + '_modern.svg'
            if os.path.exists(sibling):
                modern_path = sibling

        # ── Copy actions — for pasting plates into slides/documents. The
        # image goes to the clipboard as a texture (pastes as PNG); the
        # credit as title / artist · year / attribution text.
        def _toast(msg):
            toaster.add_toast(Adw.Toast.new(msg))

        def _copy_image(_b):
            # Provide explicit image/png bytes: a bare texture value only
            # works for same-process pastes (local reads skip
            # serialization); browsers and other apps negotiate a mime
            # type, and image/png is what they all accept. The texture
            # value rides along for GTK-native consumers.
            png = texture.save_to_png_bytes()
            provider = Gdk.ContentProvider.new_union([
                Gdk.ContentProvider.new_for_bytes('image/png', png),
                Gdk.ContentProvider.new_for_value(texture),
            ])
            self._root.get_clipboard().set_content(provider)
            _toast(_('Image copied'))

        def _copy_credit(_b):
            self._root.get_clipboard().set(_credit_text(item))
            _toast(_('Credit copied'))

        if _credit_text(item):
            credit_btn = Gtk.Button(label=_('Copy credit'))
            credit_btn.add_css_class('flat')
            credit_btn.set_tooltip_text(
                _("Copy the artwork's title, artist, and source"))
            credit_btn.connect('clicked', _copy_credit)
            header.pack_end(credit_btn)
        if texture is not None:
            copy_btn = Gtk.Button(icon_name='scriptura-edit-copy-symbolic')
            copy_btn.set_tooltip_text(_('Copy image'))
            set_accessible_label(copy_btn, _('Copy image'))
            copy_btn.connect('clicked', _copy_image)
            header.pack_end(copy_btn)

        if texture is None:
            # Fall back to a plain fitted view if the image won't decode.
            pic = Gtk.Picture.new_for_filename(item['path'])
            pic.set_content_fit(Gtk.ContentFit.CONTAIN)
            pic.set_can_shrink(True)
            view.add_top_bar(header)
            view.set_content(pic)
            dialog.set_child(toaster)
            dialog.present(root)
            return

        is_svg = item['path'].lower().endswith('.svg')
        viewer = ZoomViewer(
            texture, vector_path=item['path'] if is_svg else None)

        if modern_path is not None:
            era_textures = {False: texture}

            def _on_era(btn):
                nonlocal texture
                modern = btn.get_active()
                if modern not in era_textures:
                    try:
                        era_textures[modern] = \
                            Gdk.Texture.new_from_filename(modern_path)
                    except GLib.Error:
                        btn.set_active(False)
                        return
                texture = era_textures[modern]
                viewer.set_texture(
                    texture,
                    vector_path=modern_path if modern else item['path'])

            era_btn = Gtk.ToggleButton(label=_('Today'))
            era_btn.set_tooltip_text(
                _('Switch between Bible-time and present-day names'))
            era_btn.connect('toggled', _on_era)
            header.pack_end(era_btn)
            dialog.connect('closed', lambda *_a: era_textures.clear())

        for btn in zoom_buttons(viewer):
            header.pack_start(btn)
        view.add_top_bar(header)
        # The crisp SVG layer renders exactly the visible window, so it pins
        # to the viewport (an overlay), not to the scrolling content.
        overlay = Gtk.Overlay()
        overlay.set_child(viewer)
        overlay.add_overlay(viewer.crisp_layer)
        view.set_content(overlay)
        dialog.set_child(toaster)
        dialog.present(root)

    # ── helpers ───────────────────────────────────────────────────────────────

    def _status(self, icon, title, detail):
        page = Adw.StatusPage()
        page.set_icon_name(icon)
        page.set_title(title)
        page.set_description(detail)
        page.set_vexpand(True)
        return page
