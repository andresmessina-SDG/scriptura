"""archaeology_reader.py — the "Scripture in Stone" pane subsystem.

Renders the bundled archaeology gallery (archaeology_bridge) as a short
illustrated book: a frontispiece, then artifacts grouped into era "chapters"
in biblical sequence. Each artifact is a plate (image · title · provenance ·
caption) followed by tappable verse chips; clicking a chip drives the Bible
pane to that passage via the pane's word-study navigation callback (the same
channel a Strong's link uses → window._go_to).

Layout is magazine-style: a comfortable narrow measure for text, with images
allowed to run wider — so a wide / single pane reads like long-form rather
than a thin centred column. Prose is selectable (native right-click Copy), and
the document scales with the app's reading font size (the .stone-* sizes are
em-relative, so one base size on .stone-page scales the whole thing).

Unlike the imagery/catena readers it is NOT verse-keyed — it's a standalone
document you open and read, so it ignores the partnered Bible's navigation and
renders once. A Contents button jumps between chapters.
"""

from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
import functools
import logging
import math
import re

import cairo
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib, Gio, Gdk, Graphene

import archaeology_bridge
import motion
from i18n import _, ngettext, N_
from menu_rows import (menu_page, menu_popover, menu_row, menu_separator,
                       set_checked)
from page_markup import curl_quotes
import styles

_log = logging.getLogger('scriptura.archaeology')

# Cairo font-face slant/weight aliases for the map's text overlays.
cairo_normal = cairo.FONT_SLANT_NORMAL
cairo_italic = cairo.FONT_SLANT_ITALIC
cairo_book = cairo.FONT_WEIGHT_NORMAL
cairo_bold = cairo.FONT_WEIGHT_BOLD

_TEXT_W = 680    # comfortable reading measure
#: The labels that are reading text, and follow the reading size; the rest
#: of the page is chrome.
_READING = frozenset(('stone-front-body', 'stone-era-intro', 'stone-caption',
                      'stone-fact', 'stone-quote'))
#: Titles keep their rank above the reading text, whatever its size.
_TITLES = {'stone-front-title': 1.6, 'stone-era-title': 1.35,
           'stone-title': 1.25, 'stone-front-sub': 1.1}
_IMG_W = 920     # images run wider than the text

# Bounds of the bundled biblical-world base map (the crop in build/data).
#: How wide the timeline window opens.
_TL_WIDTH = 1080
_MAP_BOUNDS = (11.0, 50.0, 24.0, 43.0)   # lon_min, lon_max, lat_min, lat_max

# Faint orientation labels on the find-spot map (lat, lon, text). Seas are set
# in italic, land regions in spaced uppercase, key cities in plain small caps —
# enough to read the geography at a glance without competing with the markers.
# Marked here and translated at draw time: a module-level constant is built
# once, before the language is known, and the map is redrawn on every frame.
_SEA_LABELS = [
    (34.0, 18.5, N_('Mediterranean Sea')),
    (25.6, 35.2, N_('Red Sea')),
    (28.4, 48.6, N_('Persian Gulf')),
]
_REGION_LABELS = [
    (27.2, 30.0, N_('EGYPT')),
    (25.8, 44.0, N_('ARABIA')),
    (39.2, 32.5, N_('ASIA  MINOR')),
    (39.6, 21.8, N_('GREECE')),
    (35.6, 41.2, N_('MESOPOTAMIA')),
]
# The three cities are also find-spots in the gallery, so they share their
# msgids with the `place` field rather than adding three of their own.
_CITY_LABELS = [
    (31.78, 35.23, N_('Jerusalem')),
    (36.36, 43.15, N_('Nineveh')),
    (32.54, 44.42, N_('Babylon')),
]


#: How far outside the viewport a photograph is worth decoding, and how far
#: it is worth holding on to, both in page-sizes. Two bands rather than one,
#: so a plate resting on the edge is not decoded, dropped and decoded again
#: as the reader nudges the scrollbar: LOAD is what to have ready, KEEP is
#: what not to throw away yet.
_LOAD_MARGIN = 1.0
_KEEP_MARGIN = 3.0
#: Maximum decoded photo bytes kept in the LRU cache for instant back-scroll
#: and zoom. Holds ~6–8 plates (average ~3 MB RGBA each) while bounding RAM.
_TEX_CACHE_MAX_BYTES = 24 * 1024 * 1024
_MAX_CONCURRENT_DECODES = 2


def _estimate_plate_height(entry):
    """Conservative height estimate for an unmaterialized plate shell so the
    scrollbar reflects the document's true length before plates are visited."""
    h = 600
    if entry.get('provenance'):
        h += 32
    if entry.get('fact'):
        h += max(36, len(entry['fact']) // 3)
        for q in entry.get('quotes', []):
            h += 48 + max(32, len(q['text']) // 3)
        h += 28 * len(entry.get('notes', []))
        if entry.get('refs'):
            h += 28
            for r in entry['refs']:
                h += 46 + max(28, len(r.get('text', '')) // 3)
    else:
        h += max(70, len(entry.get('caption', '')) // 2)
        if entry.get('refs'):
            h += 46
    if any(r.get('apocrypha') for r in entry.get('refs', [])):
        h += 240
    if entry.get('related'):
        h += 46
    return h


def _band(y0, y1, top, page):
    """`(near, far)` for a plate spanning [y0, y1) against a viewport of
    `page` starting at `top` — worth decoding, and worth letting go of.

    Between the two answers is the band where nothing happens: a plate there
    keeps whatever state it has, which is what stops a nudge of the scrollbar
    from decoding and dropping the same file over and over.
    """
    bottom = top + page
    near = y1 > top - page * _LOAD_MARGIN and y0 < bottom + page * _LOAD_MARGIN
    far = y1 < top - page * _KEEP_MARGIN or y0 > bottom + page * _KEEP_MARGIN
    return near, far


class ArchaeologyReader:
    def __init__(self, pane=None):
        self._pane = pane
        self._built = False
        self._chapter_anchors: dict[str, Gtk.Widget] = {}
        self._verse_anchors: dict[tuple, Gtk.Widget] = {}
        self._entry_anchors: dict[str, Gtk.Widget] = {}
        self._sections: list[tuple] = []     # (divider, [(plate, search_text)])
        self._lazy: list[tuple] = []         # (plate, picture, image path)
        self._shells: list[tuple] = []       # (container, kind, state dict)
        self._shell_by_widget: dict[Gtk.Widget, tuple] = {}
        self._chapter_first_plates: dict[str, list[Gtk.Widget]] = {}
        self._mat_queue: deque[tuple] = deque()
        self._to_load: deque[tuple] = deque()  # queued for background decode
        self._load_source = 0
        self._tex_cache: OrderedDict[str, tuple[Gdk.Texture, int]] = OrderedDict()
        self._tex_cache_bytes = 0
        self._tex_inflight: set[str] = set()
        self._decode_pool: ThreadPoolExecutor | None = None
        self._decode_gen = 0
        self._awaiting_alloc = False
        self._focus_idle = 0
        self._pump_idle = 0
        self._flash_timer = 0
        self._flash_widget: Gtk.Widget | None = None
        self._apparatus: list[Gtk.Widget] = []  # glossary / further-reading
        self._front = None
        self._apocrypha: list = []          # what the Apocrypha is, quoted
        self._scroll_target = None
        self._scroll_tries = 0
        self._scroll_timer = 0
        self._hold: tuple | None = None     # (widget, gap above it)
        self._hold_tick = 0
        self._hold_still = self._hold_frames = 0
        self._font_pt = 0
        self._scope_class = f'stone-page-{id(self)}'
        self._provider_display: Gdk.Display | None = None
        self._pointer_cursor: Gdk.Cursor | None = None
        self._map_points: list = []
        self._map_screen: list = []
        self._map_pts_raw: list = []
        self._map_src: tuple | None = None
        self._map_base_surf = None
        self._map_base_key = None
        self._map_here_pos = None
        self._map_dialog = None
        self._map_area = None
        self._map_hover = None      # entry under the cursor (hover-to-identify)
        self._map_here = None       # entry being read when the map was opened
        self._map_tick = 0          # frame-clock tick for the "you are here" pulse
        self._tl_dialog = None
        self._tl_area = None
        self._tl_points: list = []
        self._tl_screen: list = []
        self._tl_hover = None
        self._tl_base_surf = None
        self._tl_base_key = None
        self._tl_dark_handler = 0
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ────────────────────────────────────────────────────────
    def _build_widget(self):
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Slim top bar with a Contents jump menu (the "book" affordance).
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        bar.add_css_class('stone-topbar')
        self._search = Gtk.SearchEntry(placeholder_text=_('Search artifacts'))
        self._search.add_css_class('stone-search')
        self._search.set_hexpand(False)
        self._search.set_max_width_chars(28)
        self._search.connect('search-changed', self._on_search)
        # When the page appears, GTK hands the focus on from the hidden
        # reading view to the first field it finds: this one, so every visit
        # opened on a lit search box. Let it go; a click or Tab reaches it.
        self._root.connect('map', self._on_map)
        self._root.connect('unmap', self._on_unmap)
        self._root.connect('realize', self._on_realize)
        self._root.connect('unrealize', self._on_unrealize)
        self._contents_btn = Gtk.MenuButton(
            icon_name='scriptura-view-list-bullet-symbolic', tooltip_text=_('Contents'))
        self._contents_btn.add_css_class('flat')
        # Icon-only buttons need an explicit accessible name — a tooltip is
        # not a reliable AT-SPI label for Orca/screen readers.
        self._contents_btn.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Contents')])
        self._contents_pop = menu_popover()
        self._contents_pop.connect('show', self._mark_place)
        self._contents_btn.set_popover(self._contents_pop)
        self._timeline_btn = Gtk.Button(
            icon_name='scriptura-timeline-symbolic',
            tooltip_text=_('Timeline: when they date from'))
        self._timeline_btn.add_css_class('flat')
        self._timeline_btn.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Timeline')])
        self._timeline_btn.connect('clicked', lambda *_a: self._open_timeline())
        self._map_btn = Gtk.Button(
            icon_name='scriptura-mark-location-symbolic',
            tooltip_text=_('Map: where these were found'))
        self._map_btn.add_css_class('flat')
        self._map_btn.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Map')])
        self._map_btn.connect('clicked', lambda *_a: self._open_map())
        bar.append(self._search)
        bar.append(Gtk.Box(hexpand=True))
        bar.append(self._timeline_btn)
        bar.append(self._map_btn)
        bar.append(self._contents_btn)
        self._root.append(bar)

        self._scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self._page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self._page.add_css_class('stone-page')
        self._page.add_css_class(self._scope_class)
        self._scroller.set_child(self._page)
        self._root.append(self._scroller)

        # Both signals, because they answer different questions: `value-changed`
        # is the reader scrolling, `changed` is the page itself getting an
        # allocation — which is when the first plates learn where they are, and
        # so the only moment the top of the gallery can be filled in at all.
        # Coalesced via _schedule_pump so scroll/resize bursts don't walk the
        # gallery multiple times inside one frame.
        adj = self._scroller.get_vadjustment()
        adj.connect('value-changed', lambda *_a: self._schedule_pump())
        adj.connect('changed', self._on_adj_changed)
        # The reader's own scrolling ends a jump that is still settling.
        wheel = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL,
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        wheel.connect('scroll', self._on_user_scroll)
        self._scroller.add_controller(wheel)
        press = Gtk.GestureClick(
            button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        press.connect('pressed', lambda *_a: self._release_hold())
        self._scroller.add_controller(press)
        keys = Gtk.EventControllerKey(
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_user_scroll)
        self._scroller.add_controller(keys)

        # Font scaling: the reading text follows the app's reading size
        # (apply_font_size, called by the pane); titles, meta lines, chips
        # and credits follow the desktop, as on the Creeds page. Scoped to
        # this page's unique class on the display provider so meta/chips and
        # zoom dialogs stay untouched without per-label StyleContext calls.
        self._font_provider = Gtk.CssProvider()

        # Trimmed right-click menu for the read-only prose. GtkLabel's stock
        # selection menu carries inert Cut/Paste/Delete items and can't be
        # pruned via public API, so we suppress it (claim the secondary click)
        # and show our own Copy / Select all popover, wired to the label.
        self._menu_target: Gtk.Label | None = None
        actions = Gio.SimpleActionGroup()
        a_copy = Gio.SimpleAction.new('copy', None)
        a_copy.connect('activate', self._menu_copy)
        a_sel = Gio.SimpleAction.new('select-all', None)
        a_sel.connect('activate', self._menu_select_all)
        actions.add_action(a_copy)
        actions.add_action(a_sel)
        self._root.insert_action_group('stonetext', actions)
        model = Gio.Menu()
        model.append(_('Copy'), 'stonetext.copy')
        model.append(_('Select all'), 'stonetext.select-all')
        self._text_menu = Gtk.PopoverMenu.new_from_model(model)
        self._text_menu.set_has_arrow(False)

    def _pointer(self):
        if self._pointer_cursor is None:
            self._pointer_cursor = Gdk.Cursor.new_from_name('pointer', None)
        return self._pointer_cursor

    def _on_realize(self, _w):
        self._attach_font_provider()

    def _on_map(self, _w):
        if self._focus_idle:
            GLib.source_remove(self._focus_idle)
        self._focus_idle = GLib.idle_add(self._release_focus)
        if self._built:
            self._schedule_pump()

    def _on_unmap(self, _w=None):
        if self._focus_idle:
            GLib.source_remove(self._focus_idle)
            self._focus_idle = 0
        if self._pump_idle:
            GLib.source_remove(self._pump_idle)
            self._pump_idle = 0
        if self._load_source:
            GLib.source_remove(self._load_source)
            self._load_source = 0
        self._mat_queue.clear()
        self._to_load.clear()
        self._decode_gen += 1
        self._tex_inflight.clear()
        self._tex_cache.clear()
        self._tex_cache_bytes = 0
        self._release_hold()
        self._cancel_scroll_timer()
        self._clear_flash()
        self._text_menu.popdown()
        self._contents_pop.popdown()

    def _on_unrealize(self, _w=None):
        self._on_unmap()
        if self._decode_pool is not None:
            self._decode_pool.shutdown(wait=False)
            self._decode_pool = None
        self._detach_font_provider()
        if self._text_menu.get_parent() is not None:
            self._text_menu.unparent()
        self._menu_target = None

    @staticmethod
    def _clamp(child, width):
        c = Adw.Clamp(maximum_size=width, tightening_threshold=int(width * 0.85))
        c.set_child(child)
        return c

    def _label(self, text, css, selectable=False, xalign=0):
        lbl = Gtk.Label(label=curl_quotes(text), xalign=xalign, wrap=True)
        lbl.add_css_class(css)
        if selectable:
            lbl.set_selectable(True)
            # A selectable label shows a blinking text caret only while it has
            # focus; making it non-focusable removes the "editable field" look
            # (the caret) while mouse drag-select and right-click Copy still
            # work. This is read-only prose — there's nothing to type into.
            lbl.set_focusable(False)
            gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            gesture.connect('pressed', self._on_label_secondary, lbl)
            lbl.add_controller(gesture)
            # Same double-click dictionary peek as the reading view.
            if self._pane is not None:
                self._pane.attach_dict_to_label(lbl)
        return lbl

    # ── trimmed Copy / Select all menu ─────────────────────────────────────────
    def _on_label_secondary(self, gesture, _n, x, y, label):
        # Claim the secondary click so GtkLabel's stock menu never opens, then
        # show our own at the cursor.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._menu_target = label
        ok, pt = label.compute_point(self._root, Graphene.Point().init(x, y))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = (
            (int(pt.x), int(pt.y), 1, 1) if ok else (0, 0, 1, 1))
        if self._text_menu.get_parent() is None:
            self._text_menu.set_parent(self._root)
        self._text_menu.set_pointing_to(rect)
        self._text_menu.popup()

    def _menu_copy(self, *_):
        lbl = self._menu_target
        if lbl is None:
            return
        ok, start, end = lbl.get_selection_bounds()
        text = lbl.get_text()[start:end] if ok else lbl.get_text()
        lbl.get_clipboard().set(text)

    def _menu_select_all(self, *_):
        if self._menu_target is not None:
            self._menu_target.select_region(0, -1)

    # ── rendering ─────────────────────────────────────────────────────────────
    def render(self):
        """Build the document once (idempotent).

        Only lightweight plate/apparatus shells are attached up front; each
        shell populates its ~34 widgets as it nears the viewport and evicts
        them once scrolled far away (keeping its measured height), so opening,
        resizing, font scaling and scrolling only lay out the ~3–5 plates on
        screen instead of all 2,078 widgets across the 64,000px page.
        """
        if self._built:
            return
        doc = archaeology_bridge.document()
        self._apocrypha = doc.get('apocrypha', [])

        self._front = self._clamp(self._frontispiece(doc), _TEXT_W)
        self._page.append(self._front)
        for chap in doc['chapters']:
            if not chap['entries']:
                continue
            divider = self._clamp(
                self._era_divider(chap['title'], chap['intro']), _TEXT_W)
            self._chapter_anchors[chap['id']] = divider
            self._page.append(divider)
            plates: list[tuple] = []
            first_plates: list[Gtk.Widget] = []
            for entry in chap['entries']:
                plate = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                plate.add_css_class('stone-plate')
                est_h = _estimate_plate_height(entry)
                plate.set_size_request(-1, est_h)
                pic = self._make_picture(entry)
                path = archaeology_bridge.image_path(entry['image'])
                self._lazy.append((plate, pic, path))
                state = {
                    'built': False, 'h': est_h,
                    'entry': entry, 'pic': pic, 'path': path,
                }
                shell = (plate, 'plate', state)
                self._shells.append(shell)
                self._shell_by_widget[plate] = shell
                self._page.append(plate)
                self._entry_anchors[entry['image']] = plate
                plates.append((plate, self._search_text(entry)))
                if len(first_plates) < 2:
                    first_plates.append(plate)
                # Map each referenced verse to the first plate that attests it,
                # matching archaeology_bridge._ensure_index() so the Bible
                # pane's tooltip and jump target always agree.
                for r in entry['refs']:
                    self._verse_anchors.setdefault(
                        (r['book'], r['chapter'], r['verse']), plate)
            self._chapter_first_plates[chap['id']] = first_plates
            self._sections.append((divider, plates))

        # Closing reference sections (scholarly apparatus), also virtualized
        # until scrolled near the bottom of the gallery.
        if doc['terms']:
            sec = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            est_h = 120 + len(doc['terms']) * 96
            sec.set_size_request(-1, est_h)
            shell = (sec, 'glossary',
                     {'built': False, 'h': est_h, 'data': doc['terms']})
            self._shells.append(shell)
            self._shell_by_widget[sec] = shell
            self._chapter_anchors['_glossary'] = sec
            self._apparatus.append(sec)
            self._page.append(sec)
        if doc['reading']:
            sec = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            est_h = 120 + len(doc['reading']) * 78
            sec.set_size_request(-1, est_h)
            shell = (sec, 'reading',
                     {'built': False, 'h': est_h, 'data': doc['reading']})
            self._shells.append(shell)
            self._shell_by_widget[sec] = shell
            self._chapter_anchors['_reading'] = sec
            self._apparatus.append(sec)
            self._page.append(sec)

        self._build_contents(doc)
        self.apply_font_size(getattr(self._pane, '_font_size', None))
        # Materialize the top two plates immediately so the first visible
        # frame renders text without waiting for an idle round-trip (images
        # still stay empty until the viewport pumps them).
        for container, kind, state in self._shells[:2]:
            self._materialize(container, kind, state, anchor=False)
        self._built = True
        # The adjustment's `changed` covers the normal path; this covers a
        # reader rendered into a pane that is already laid out, where nothing
        # about the scroller is about to change.
        self._schedule_pump()

    def _frontispiece(self, doc):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-front')
        box.append(self._label(doc['title'], 'stone-front-title', selectable=True))
        if doc['subtitle']:
            box.append(self._label(doc['subtitle'], 'stone-front-sub',
                                   selectable=True))
        if doc['body']:
            for para in doc['body'].split('\n\n'):
                box.append(self._label(para.strip(), 'stone-front-body',
                                       selectable=True))
        return box

    def _era_divider(self, title, intro=''):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-era')
        box.append(self._label(title, 'stone-era-title'))
        # De-ruled: chapter/section headers group by whitespace, not a
        # separator (the app's house style — see the UI coherence pass).
        if intro:
            box.append(self._label(intro, 'stone-era-intro', selectable=True))
        return box

    def _glossary_section(self, terms):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-apparatus')
        box.append(self._era_divider(_('Glossary')))
        for t in terms:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.add_css_class('stone-term')
            row.append(self._label(t['term'], 'stone-term-name', selectable=True))
            row.append(self._label(t['definition'], 'stone-term-def',
                                   selectable=True))
            box.append(row)
        return box

    def _reading_section(self, reading):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-apparatus')
        box.append(self._era_divider(_('Sources & further reading')))
        for r in reading:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.add_css_class('stone-read')
            row.append(self._label(r['title'], 'stone-read-title', selectable=True))
            if r['note']:
                row.append(self._label(r['note'], 'stone-read-note',
                                       selectable=True))
            box.append(row)
        return box

    def _make_picture(self, entry):
        pic = Gtk.Picture()
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_can_shrink(True)
        pic.set_hexpand(True)
        pic.set_size_request(-1, 420)          # uniform plate band
        pic.set_alternative_text(entry['title'])
        pic.add_css_class('stone-pic')
        # Click to zoom — inscriptions and reliefs reward a closer look.
        click = Gtk.GestureClick()
        click.connect('released', lambda *_a, e=entry: self._zoom(e))
        pic.add_controller(click)
        pic.set_cursor(self._pointer())
        n_views = 1 + len(entry.get('details', []))
        pic.set_tooltip_text(
            _('Click to enlarge') if n_views == 1
            else ngettext('Click to enlarge ({n} view)',
                          'Click to enlarge ({n} views)', n_views).format(n=n_views))
        return pic

    def _populate_plate(self, plate, entry, pic):
        plate.append(self._clamp(pic, _IMG_W))
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        txt.append(self._label(entry['title'], 'stone-title', selectable=True))

        meta_bits = [b for b in (entry['place'], entry['date'],
                                 entry['holding']) if b]
        if meta_bits:
            txt.append(self._label(' · '.join(meta_bits), 'stone-meta',
                                   selectable=True))

        if entry.get('provenance'):
            # How the object is known — excavated in context vs. market-bought —
            # is the field's whole point: it shows why a piece earns its place.
            # The lead word is set as a small-caps eyebrow so the line reads as
            # a labelled field, not a second meta line.
            prov = self._label('', 'stone-prov', selectable=True)
            prov.set_markup(
                '<span variant="smallcaps" letter_spacing="1024">{lead}</span>'
                ' · {text}'.format(
                    lead=GLib.markup_escape_text(_('Provenance')),
                    text=GLib.markup_escape_text(entry['provenance'])))
            txt.append(prov)

        if entry.get('fact'):
            # A rewritten entry speaks in its sources' words: one line of
            # fact, then the stone's own words, then short notes.
            txt.append(self._label(entry['fact'], 'stone-fact', selectable=True))
            for q in entry['quotes']:
                txt.append(self._quotation(q))
            if entry['contested'] or entry['notes']:
                notes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                notes.add_css_class('stone-notes')
                if entry['contested']:
                    flag = Gtk.Label(label=_('Contested'))
                    flag.add_css_class('stone-flag')
                    flag.set_halign(Gtk.Align.START)
                    notes.append(flag)
                for n in entry['notes']:
                    notes.append(self._label(n, 'stone-note', selectable=True))
                txt.append(notes)
        else:
            txt.append(self._label(entry['caption'], 'stone-caption',
                                   selectable=True))

        if entry.get('details'):
            n = len(entry['details'])
            hint = self._label(
                ngettext('{n} detail closeup · click the image to view',
                         '{n} detail closeups · click the image to view',
                         n).format(n=n),
                'stone-views')
            txt.append(hint)

        if entry['refs'] and entry.get('fact'):
            txt.append(self._scripture(entry['refs']))
        elif entry['refs']:
            # WrapBox (not a plain HBox): the chip row wraps to new lines on a
            # narrow pane instead of summing every chip's width into one wide
            # min that would clip the whole document.
            chips = Adw.WrapBox(child_spacing=0, line_spacing=6)
            chips.add_css_class('stone-chips')
            lead = self._label(_('Attests'), 'stone-chips-lead')
            lead.set_valign(Gtk.Align.CENTER)
            chips.append(lead)
            for ref in entry['refs']:
                chips.append(self._verse_chip(ref))
            txt.append(chips)

        if any(r.get('apocrypha') for r in entry['refs']) and self._apocrypha:
            # What those books are, in the words of the confessions.
            txt.append(self._label(_('On the Apocrypha'), 'stone-chips-lead'))
            for q in self._apocrypha:
                txt.append(self._quotation(q))

        if entry.get('related'):
            # "See also" — jump to a thematically related artifact in the gallery
            # (a wrapping flow, since titles are long). Turns the list into a web.
            flow = Adw.WrapBox(child_spacing=0, line_spacing=6)
            flow.add_css_class('stone-seealso')
            lead = self._label(_('See also'), 'stone-chips-lead')
            lead.set_valign(Gtk.Align.CENTER)
            flow.append(lead)
            for r in entry['related']:
                flow.append(self._related_chip(r))
            txt.append(flow)

        if entry['credit']:
            txt.append(self._credit(entry))
        plate.append(self._clamp(txt, _TEXT_W))

    def _materialize(self, container, kind, state, *, anchor=True):
        """Populate a shell's widgets on demand, keeping the viewport pinned
        if a shell above the current scroll position changes height."""
        if state['built']:
            return
        adj = self._scroller.get_vadjustment()
        top = adj.get_value()
        above = False
        cw = container.get_width() or max(1, self._page.get_width() - 40)
        old_h = float(state['h'])
        if anchor and not self._awaiting_alloc and adj.get_page_size() > 0:
            ok, rect = container.compute_bounds(self._page)
            if ok and rect.get_height() > 0:
                # Use measure() (margin-box) for both old_h and new_h so CSS
                # margins (.stone-plate has 44px top + 10px bottom) match
                # set_size_request(-1, h) exactly to 0.0 px.
                _mn, cur_h, _, _ = container.measure(
                    Gtk.Orientation.VERTICAL, cw)
                old_h = float(cur_h)
                above = (rect.get_y() + rect.get_height()) <= top + 1.0
        container.set_size_request(-1, -1)
        if kind == 'plate':
            self._populate_plate(container, state['entry'], state['pic'])
        elif kind == 'glossary':
            container.append(
                self._clamp(self._glossary_section(state['data']), _TEXT_W))
        elif kind == 'reading':
            container.append(
                self._clamp(self._reading_section(state['data']), _TEXT_W))
        state['built'] = True
        if anchor and above and cw > 0:
            _mn, nat_h, _, _ = container.measure(
                Gtk.Orientation.VERTICAL, cw)
            dh = nat_h - old_h
            if abs(dh) >= 1.0 and self._hold is None:
                adj.set_value(max(0.0, top + dh))

    def _materialize_widget(self, widget, *, anchor=False):
        shell = self._shell_by_widget.get(widget)
        if shell is not None:
            self._materialize(shell[0], shell[1], shell[2], anchor=anchor)

    def _evict(self, container, kind, state):
        """Drop a far-off-screen shell's widgets while locking in its measured
        height so eviction never shifts the scroll position."""
        if not state['built']:
            return
        if container is self._flash_widget:
            return
        if (self._menu_target is not None
                and self._menu_target.is_ancestor(container)):
            return
        cw = container.get_width() or max(1, self._page.get_width() - 40)
        if cw > 0 and container.get_visible():
            _mn, nat_h, _, _ = container.measure(
                Gtk.Orientation.VERTICAL, cw)
            if nat_h > 0:
                state['h'] = max(40, int(nat_h))
        if kind == 'plate':
            pic = state['pic']
            pic.set_paintable(None)
            parent = pic.get_parent()
            if isinstance(parent, Adw.Clamp):
                parent.set_child(None)
        while (ch := container.get_first_child()) is not None:
            container.remove(ch)
        container.set_size_request(-1, state['h'])
        state['built'] = False

    def _release_focus(self):
        self._focus_idle = 0
        win = self._root.get_root()
        focus = win.get_focus() if win is not None else None
        if focus is not None and (focus is self._search
                                  or focus.is_ancestor(self._search)):
            win.set_focus(None)
        return GLib.SOURCE_REMOVE

    def _quotation(self, q):
        """A quotation and where it stands: the source's words in its own
        English, never translated (tools/stone/build_stone.py checks each
        against its source)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class('stone-quotation')
        box.append(self._label(f'“{q["text"]}”', 'stone-quote', selectable=True))
        box.append(self._label(q['cite'], 'stone-cite', selectable=True))
        return box

    def _scripture(self, refs):
        """The verses a rewritten entry bears on: for each, what kind of link
        it is, the reference (to the Bible pane), and the verse itself."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class('stone-scripture')
        box.append(self._label(_('In Scripture'), 'stone-chips-lead'))
        for ref in refs:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            head = Gtk.Box(spacing=8)
            kind = archaeology_bridge.KIND_NAMES.get(ref['kind'])
            if kind:
                lab = self._label('', 'stone-kind')
                lab.set_markup('<span variant="smallcaps" letter_spacing="1024">'
                               f'{GLib.markup_escape_text(_(kind))}</span>')
                lab.set_valign(Gtk.Align.CENTER)
                lab.set_wrap(False)     # one line, beside its chip
                head.append(lab)
            chip = self._verse_chip(ref)
            chip.set_halign(Gtk.Align.START)
            head.append(chip)
            row.append(head)
            if ref.get('text'):
                row.append(self._label(ref['text'], 'stone-verse', selectable=True))
            box.append(row)
        return box

    def _related_chip(self, rel):
        """A chip that jumps to another artifact's plate within the gallery."""
        btn = Gtk.Button(label=rel['title'])
        btn.add_css_class('stone-chip')
        btn.add_css_class('stone-chip-rel')
        # Content-width pill, not stretched to the full cell; ellipsize a long
        # title rather than force the chip (and the document) wider than a
        # narrow pane.
        btn.set_halign(Gtk.Align.START)
        btn.set_can_shrink(True)
        btn.set_tooltip_text(_('Go to {title}').format(title=rel['title']))
        btn.connect('clicked', lambda _b, img=rel['image']: self.scroll_to_entry(img))
        return btn

    def _zoom(self, entry):
        """Open the artifact full-size in a dialog. When the entry has detail
        closeups, present them as a swipeable carousel (full view first, then
        each detail with its own caption). Inscriptions reward the closer look."""
        root = self._root.get_root()
        if root is None:
            return
        meta = ' · '.join(b for b in (entry['place'], entry['date'],
                                      entry['holding']) if b)
        pages = [(entry['image'], meta)]
        pages += [(d['image'], d['caption']) for d in entry.get('details', [])]

        dialog = Adw.Dialog()
        dialog.set_title(entry['title'])
        dialog.set_content_width(1000)
        dialog.set_content_height(800)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        if len(pages) == 1:
            view.set_content(self._zoom_page(*pages[0], alt=entry['title']))
        else:
            carousel = Adw.Carousel(hexpand=True, vexpand=True)
            for idx, (img, cap) in enumerate(pages):
                carousel.append(self._zoom_page(
                    img, cap, alt=entry['title'] if idx == 0 else cap or entry['title']))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.append(carousel)
            box.append(Adw.CarouselIndicatorDots(carousel=carousel,
                                                 margin_top=6, margin_bottom=6))
            view.set_content(box)
        dialog.set_child(view)
        dialog.present(root)

    def _zoom_page(self, image, caption, alt=''):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        path = archaeology_bridge.image_path(image)
        cached = self._tex_cache.get(path)
        if cached is not None:
            self._tex_cache.move_to_end(path)
            pic = Gtk.Picture.new_for_paintable(cached[0])
        else:
            pic = Gtk.Picture.new_for_filename(path)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_can_shrink(True)
        pic.set_alternative_text(alt or '')
        scroll.set_child(pic)
        box.append(scroll)
        if caption:
            lbl = Gtk.Label(label=curl_quotes(caption), xalign=0, wrap=True)
            lbl.add_css_class('stone-caption')
            lbl.add_css_class('stone-zoom-caption')
            box.append(lbl)
        return box

    def _credit(self, entry):
        """The photo credit line — a link to the source (the Commons file page,
        which carries the full attribution and licence) when one is recorded,
        so a reader can click through to verify or learn more."""
        lbl = Gtk.Label(xalign=0, wrap=True)
        lbl.add_css_class('stone-credit')
        if entry.get('source'):
            text = GLib.markup_escape_text(entry['credit'])
            url = GLib.markup_escape_text(entry['source'])
            # underline="none": Pango underlines label links itself, outside
            # CSS reach — the quiet-at-rest styling is in .stone-credit link.
            lbl.set_markup(f'<a href="{url}"><span underline="none">{text}'
                           '</span></a>')   # opens in browser
        else:
            lbl.set_text(entry['credit'])
            lbl.set_selectable(True)
            lbl.set_focusable(False)
        return lbl

    def _verse_chip(self, ref):
        btn = Gtk.Button(label=ref['label'])
        btn.add_css_class('stone-chip')
        btn.set_can_shrink(True)
        btn.set_tooltip_text(
            _('Open {ref} in the Bible pane').format(ref=ref['label']))
        btn.connect('clicked', lambda _b, r=ref: self._open_ref(r))
        return btn

    def _open_ref(self, ref):
        """Drive the Bible pane to this passage. Reuses the pane's word-study
        navigation callback (→ window._go_to), which updates the global nav and
        loads the partnered Bible pane; the artifact pane itself isn't
        verse-keyed, so it stays put."""
        cb = getattr(self._pane, '_on_word_study_navigate', None)
        if cb:
            cb(ref['book'], ref['chapter'], ref['verse'])

    # ── search / filter ────────────────────────────────────────────────────────
    @staticmethod
    def _search_text(entry):
        """The haystack a plate matches against — everything a reader might
        reasonably type: title, place, date, museum, provenance, caption, the
        verses it attests, and the artifacts it links to."""
        parts = [entry['title'], entry['place'], entry['date'],
                 entry['holding'], entry.get('provenance', ''),
                 entry['caption'], entry.get('fact', '')]
        parts += [q['text'] for q in entry.get('quotes', [])]
        parts += entry.get('notes', [])
        parts += [r['label'] for r in entry['refs']]
        parts += [r['title'] for r in entry.get('related', [])]
        return ' '.join(parts).casefold()

    def _on_search(self, search):
        q = search.get_text().strip().casefold()
        # Frontispiece and the reference sections aren't artifacts — hide them
        # while a query is active so the result list reads clean.
        searching = bool(q)
        if self._front is not None:
            self._front.set_visible(not searching)
        for w in self._apparatus:
            w.set_visible(not searching)
        first_hits: list[Gtk.Widget] = []
        for divider, plates in self._sections:
            any_visible = False
            for plate, text in plates:
                hit = (not searching) or (q in text)
                plate.set_visible(hit)
                if not hit:
                    shell = self._shell_by_widget.get(plate)
                    if shell is not None and shell[2]['built']:
                        self._evict(shell[0], shell[1], shell[2])
                elif searching and len(first_hits) < 3:
                    first_hits.append(plate)
                any_visible = any_visible or hit
            divider.set_visible(any_visible)
        if searching:
            # A filtered list is much shorter than the full gallery; return to
            # the top and materialize the first matches immediately so results
            # appear at once even if the reader had scrolled far down.
            self._scroller.get_vadjustment().set_value(0)
            for plate in first_hits:
                self._materialize_widget(plate, anchor=False)
        elif self._scroller.get_vadjustment().get_value() < 100:
            for container, kind, state in self._shells[:2]:
                self._materialize(container, kind, state, anchor=False)
        # Visibility changes invalidate every child's y-coordinate until the
        # next layout pass emits adjustment `changed`; hold off band-based
        # materialization and eviction until then so newly revealed shells
        # with stale y=0 bounds aren't all materialized at once.
        self._awaiting_alloc = True
        self._schedule_pump()

    # ── font scaling ──────────────────────────────────────────────────────────
    def apply_font_size(self, pt):
        """Set the reading text to look as large as the reader's Bible.
        Called on render and whenever the pane's appearance changes."""
        if not pt:
            return
        pt = styles.prose_pt(pt)
        if pt == self._font_pt:
            return
        self._font_pt = pt
        scope = f'.{self._scope_class}'
        sel = ', '.join(f'{scope} .{c}' for c in sorted(_READING))
        rules = [f'{sel} {{ font-size: {pt:.1f}pt; }}']
        rules += [f'{scope} .{c} {{ font-size: {pt * k:.1f}pt; }}'
                  for c, k in _TITLES.items()]
        self._font_provider.load_from_string('\n'.join(rules))
        self._attach_font_provider()

    def _attach_font_provider(self):
        if self._provider_display is not None or not self._font_pt:
            return
        display = self._root.get_display() or Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self._font_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            self._provider_display = display

    def _detach_font_provider(self):
        if self._provider_display is not None:
            Gtk.StyleContext.remove_provider_for_display(
                self._provider_display, self._font_provider)
            self._provider_display = None

    # ── contents jump ─────────────────────────────────────────────────────────
    def _build_contents(self, doc):
        box = menu_page()
        self._contents_rows: dict[str, Gtk.Button] = {}

        def row(cid, title):
            btn = menu_row(None, title, checked=False, radio=True)
            btn.connect('clicked', lambda _b: self._jump(cid))
            box.append(btn)
            self._contents_rows[cid] = btn

        for chap in doc['chapters']:
            if chap['entries']:
                row(chap['id'], chap['title'])
        back = [(cid, title) for cid, title in (
            ('_glossary', _('Glossary')),
            ('_reading', _('Sources & further reading')))
            if cid in self._chapter_anchors]
        if back:
            box.append(menu_separator())
        for cid, title in back:
            row(cid, title)
        self._contents_pop.set_child(box)

    def _chapter_in_view(self) -> str | None:
        """The last chapter whose heading is above the top third of the
        page: the one being read."""
        adj = self._scroller.get_vadjustment()
        line = adj.get_value() + adj.get_page_size() / 3
        here = None
        for cid in self._contents_rows:
            anchor = self._chapter_anchors[cid]
            ok, rect = anchor.compute_bounds(self._page)
            if ok and anchor.get_mapped() and rect.get_y() <= line:
                here = cid
        return here

    def _mark_place(self, _pop):
        """Check the chapter being read and start the keyboard there."""
        here = self._chapter_in_view()
        for cid, row in self._contents_rows.items():
            set_checked(row, cid == here)
        if here is not None:
            self._contents_rows[here].grab_focus()

    # ── viewport virtualization & off-thread photograph decoding ──────────
    def _on_adj_changed(self, *_args):
        self._awaiting_alloc = False
        self._schedule_pump()

    def _schedule_pump(self):
        if self._pump_idle:
            return
        self._pump_idle = GLib.idle_add(self._run_pump_idle)

    def _run_pump_idle(self):
        self._pump_idle = 0
        self._pump_images()
        return GLib.SOURCE_REMOVE

    def _pump_images(self):
        """Materialize shells and decode photos near the viewport; evict far
        ones.

        Only the ~3–5 plates within the viewport band exist as live widgets;
        off-screen plates collapse to empty height-preserving boxes so opening,
        window/pane resizing, font scaling and scrolling only measure a handful
        of widgets instead of all 2,078. Photos decode off the main thread into
        a bounded LRU cache so scrolling never stalls on JPEG decoding.
        """
        adj = self._scroller.get_vadjustment()
        page = adj.get_page_size()
        if page <= 0:                 # not laid out yet; `changed` will call
            return
        if self._awaiting_alloc:
            # Bounds are stale until the post-filter layout pass emits
            # `changed`; decode photos for already-built visible plates only.
            want_img: list[tuple] = []
            for container, kind, state in self._shells:
                if kind == 'plate' and state['built'] and container.get_visible():
                    self._queue_or_apply_photo(0.0, state, want_img)
            self._to_load = deque(
                (pic, path, state) for _d, pic, path, state in want_img)
            self._dispatch_decodes()
            return
        top = adj.get_value()
        bottom = top + page
        middle = top + page / 2
        want_in_view = []
        want_margin = []
        want_img = []
        for container, kind, state in self._shells:
            if not container.get_visible():
                continue
            ok, rect = container.compute_bounds(self._page)
            if not ok:
                continue
            y0 = rect.get_y()
            y1 = y0 + rect.get_height()
            near, far = _band(y0, y1, top, page)
            dist = abs((y0 + y1) / 2 - middle)
            if near and not state['built']:
                if y1 > top and y0 < bottom:
                    want_in_view.append((dist, container, kind, state))
                else:
                    want_margin.append((dist, container, kind, state))
            elif far and state['built']:
                self._evict(container, kind, state)
            if kind == 'plate' and state['built'] and near:
                self._queue_or_apply_photo(dist, state, want_img)

        # Build plates currently intersecting the viewport immediately so a
        # scrollbar drag or Contents jump never flashes an empty box.
        want_in_view.sort(key=lambda w: w[0])
        for dist, container, kind, state in want_in_view:
            self._materialize(container, kind, state, anchor=True)
            if kind == 'plate':
                self._queue_or_apply_photo(dist, state, want_img)

        # Build off-screen preload-band plates one per idle tick, nearest first.
        want_margin.sort(key=lambda w: w[0])
        self._mat_queue = deque(
            (container, kind, state)
            for _d, container, kind, state in want_margin)
        if self._mat_queue and self._load_source == 0:
            self._load_source = GLib.idle_add(self._load_one)

        # Nearest the middle of the view first, so what the reader is looking
        # at arrives before what is merely close.
        want_img.sort(key=lambda w: w[0])
        self._to_load = deque(
            (pic, path, state) for _d, pic, path, state in want_img)
        self._dispatch_decodes()

    def _queue_or_apply_photo(self, dist, state, want_img):
        pic = state['pic']
        if pic.get_paintable() is not None:
            return
        path = state['path']
        cached = self._tex_cache.get(path)
        if cached is not None:
            self._tex_cache.move_to_end(path)
            pic.set_paintable(cached[0])
        else:
            want_img.append((dist, pic, path, state))

    def _load_one(self):
        """Materialize one preload-band shell per turn of the main loop so
        rapid scrolling stays responsive."""
        while self._mat_queue:
            container, kind, state = self._mat_queue.popleft()
            if not state['built'] and container.get_visible():
                self._materialize(container, kind, state, anchor=True)
                if kind == 'plate':
                    want_img: list[tuple] = []
                    self._queue_or_apply_photo(0.0, state, want_img)
                    if want_img:
                        _d, pic, path, st = want_img[0]
                        self._to_load.append((pic, path, st))
                        self._dispatch_decodes()
                return GLib.SOURCE_CONTINUE
        self._load_source = 0
        return GLib.SOURCE_REMOVE

    def _dispatch_decodes(self):
        """Start up to `_MAX_CONCURRENT_DECODES` off-thread photo decodes."""
        while (self._to_load
               and len(self._tex_inflight) < _MAX_CONCURRENT_DECODES):
            pic, path, state = self._to_load.popleft()
            if not state['built'] or pic.get_paintable() is not None:
                continue
            cached = self._tex_cache.get(path)
            if cached is not None:
                self._tex_cache.move_to_end(path)
                pic.set_paintable(cached[0])
                continue
            if path in self._tex_inflight:
                continue
            self._tex_inflight.add(path)
            if self._decode_pool is None:
                self._decode_pool = ThreadPoolExecutor(
                    max_workers=_MAX_CONCURRENT_DECODES,
                    thread_name_prefix='stone-img')
            gen = self._decode_gen
            fut = self._decode_pool.submit(self._decode_texture, path)
            fut.add_done_callback(functools.partial(
                self._on_decoded, path, gen, pic, state))

    def _on_decoded(self, path, gen, pic, state, fut):
        GLib.idle_add(self._finish_decode, fut, path, gen, pic, state)

    @staticmethod
    def _decode_texture(path):
        """Decode one photograph on a worker thread (no GTK widget touches)."""
        return Gdk.Texture.new_from_filename(path)

    def _finish_decode(self, fut, path, gen, pic, state):
        self._tex_inflight.discard(path)
        try:
            tex = fut.result()
        except Exception:
            _log.warning('failed to decode artifact image %s', path,
                         exc_info=True)
            tex = None
        if tex is not None and gen == self._decode_gen:
            size = tex.get_width() * tex.get_height() * 4
            prev = self._tex_cache.pop(path, None)
            if prev is not None:
                self._tex_cache_bytes -= prev[1]
            self._tex_cache[path] = (tex, size)
            self._tex_cache_bytes += size
            while (len(self._tex_cache) > 4
                   and self._tex_cache_bytes > _TEX_CACHE_MAX_BYTES):
                _k, (_old_tex, old_size) = self._tex_cache.popitem(last=False)
                self._tex_cache_bytes -= old_size
            if state['built'] and pic.get_paintable() is None:
                pic.set_paintable(tex)
        if gen == self._decode_gen:
            self._dispatch_decodes()
        return GLib.SOURCE_REMOVE

    def _reveal_for_navigation(self, target):
        """Clear an active search filter if it is hiding the jump target."""
        if not target.get_visible() and self._search.get_text():
            self._search.set_text('')
            # GtkSearchEntry debounces search-changed (~150ms), so apply the
            # clear immediately before the jump/scroll timer computes bounds.
            self._on_search(self._search)

    def _jump(self, chapter_id):
        self._contents_pop.popdown()
        anchor = self._chapter_anchors.get(chapter_id)
        if anchor is None:
            return
        self._reveal_for_navigation(anchor)
        self._materialize_widget(anchor, anchor=False)
        for plate in self._chapter_first_plates.get(chapter_id, ()):
            self._materialize_widget(plate, anchor=False)
        self._cancel_scroll_timer()
        self._hold_at(anchor, 0)

    # ── landing a jump ────────────────────────────────────────────────────────
    #: Frames the target must keep its place before a jump is over, and the
    #: most frames one may take.
    _SETTLED, _HOLD_MAX = 8, 150

    def _hold_at(self, widget, gap):
        """Put `widget` `gap` px below the top of the view and keep it there
        while the plates around it are built. A plate above it is an estimate
        until then, and each one that takes its true height moves the rest."""
        self._release_hold()
        self._hold = (widget, gap)
        self._hold_still = self._hold_frames = 0
        self._hold_tick = self._scroller.add_tick_callback(
            lambda *_a: self._hold_step())

    def _hold_step(self):
        """One frame of a jump; False when it is over."""
        widget, gap = self._hold
        self._hold_frames += 1
        adj = self._scroller.get_vadjustment()
        ok, rect = widget.compute_bounds(self._page)
        if ok and adj.get_page_size() > 0 and not self._awaiting_alloc:
            want = min(max(0.0, rect.get_y() - gap),
                       adj.get_upper() - adj.get_page_size())
            if abs(adj.get_value() - want) >= 1.0:
                adj.set_value(want)
                self._hold_still = 0
            elif not self._mat_queue:
                self._hold_still += 1
        if (self._hold_still < self._SETTLED
                and self._hold_frames < self._HOLD_MAX):
            return GLib.SOURCE_CONTINUE
        self._hold = None
        self._hold_tick = 0
        return GLib.SOURCE_REMOVE

    def _release_hold(self):
        if self._hold_tick:
            self._scroller.remove_tick_callback(self._hold_tick)
            self._hold_tick = 0
        self._hold = None

    def _on_user_scroll(self, *_a):
        self._release_hold()
        return Gdk.EVENT_PROPAGATE

    def _cancel_scroll_timer(self):
        if self._scroll_timer:
            GLib.source_remove(self._scroll_timer)
            self._scroll_timer = 0
        self._scroll_target = None

    def _clear_flash(self):
        if self._flash_timer:
            GLib.source_remove(self._flash_timer)
            self._flash_timer = 0
        if self._flash_widget is not None:
            self._flash_widget.remove_css_class('stone-flash')
            self._flash_widget = None

    def _end_flash(self):
        self._flash_timer = 0
        if self._flash_widget is not None:
            self._flash_widget.remove_css_class('stone-flash')
            self._flash_widget = None
        return GLib.SOURCE_REMOVE

    # ── scroll to a specific artifact (from a Bible verse marker) ──────────────
    def scroll_to_verse(self, book, chapter, verse):
        """Scroll to the plate of the artifact that references this verse, and
        flash it. Called when a 'related artifact' marker is clicked in a Bible
        pane (the gallery may have just been revealed, so retry until laid out)."""
        self.render()
        w = self._verse_anchors.get((book, chapter, verse))
        if w is None:
            return
        self._reveal_for_navigation(w)
        self._materialize_widget(w, anchor=False)
        self._cancel_scroll_timer()
        self._scroll_target = w
        self._scroll_tries = 0
        self._scroll_timer = GLib.timeout_add(40, self._do_scroll)

    def _do_scroll(self):
        w = self._scroll_target
        if w is None:
            self._scroll_timer = 0
            return GLib.SOURCE_REMOVE
        self._scroll_tries += 1
        ok, rect = w.compute_bounds(self._page)
        if not ok:
            if self._scroll_tries < 25:         # retry until the pane lays out
                return GLib.SOURCE_CONTINUE
            self._scroll_timer = 0
            self._scroll_target = None
            return GLib.SOURCE_REMOVE
        self._hold_at(w, 8)
        self._clear_flash()
        self._flash_widget = w
        w.add_css_class('stone-flash')
        self._flash_timer = GLib.timeout_add(motion.FLASH_HOLD_MS, self._end_flash)
        self._scroll_timer = 0
        self._scroll_target = None
        return GLib.SOURCE_REMOVE

    def scroll_to_entry(self, image):
        """Scroll to a specific artifact's plate (used by the map) and flash it."""
        self.render()
        w = self._entry_anchors.get(image)
        if w is None:
            return
        self._reveal_for_navigation(w)
        self._materialize_widget(w, anchor=False)
        self._cancel_scroll_timer()
        self._scroll_target = w
        self._scroll_tries = 0
        self._scroll_timer = GLib.timeout_add(40, self._do_scroll)

    # ── map (where the artifacts were found) ──────────────────────────────────
    _HIT = 22.0    # click / hover tolerance in px (generous hit targets)

    def _open_map(self):
        """Show the bundled biblical-world map with a marker at every artifact's
        find-spot. Hover a marker to read its name; click to jump the gallery to
        it. If a marker exists for the artifact currently being read, it is
        ringed as a gentle "you are here"."""
        root = self._root.get_root()
        if root is None:
            return
        self.render()
        self._on_map_closed(None)
        pts = [e for c in archaeology_bridge.document()['chapters']
               for e in c['entries']
               if e.get('lat') is not None and e.get('lon') is not None]
        self._map_points = self._jitter(pts)
        self._map_screen = []
        self._map_hover = None
        self._map_here = self._current_entry()
        self._map_here_pos = None
        self._map_base_surf = None
        self._map_base_key = None
        try:
            self._map_src = self._load_map_surface(archaeology_bridge.map_path())
        except Exception:
            _log.exception('failed to load the biblical-world map')
            self._map_src = None

        area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        area.set_draw_func(self._draw_map, None)
        area.set_cursor(self._pointer())
        self._map_area = area
        click = Gtk.GestureClick()
        click.connect('released', self._on_map_click)
        area.add_controller(click)
        hover = Gtk.EventControllerMotion()
        hover.connect('motion', self._on_map_motion)
        hover.connect('leave', self._on_map_leave)
        area.add_controller(hover)
        # Gentle pulse for the "you are here" ring (only if there's one to
        # draw). Under reduced motion the ring holds still at its mid size.
        if self._map_here is not None and motion.should_move():
            self._map_tick = area.add_tick_callback(
                lambda a, _c, _d: (a.queue_draw() or True), None)

        title = Adw.WindowTitle(title=_('Where they were found'))
        if self._map_here is not None:
            title.set_subtitle(
                _('Reading: {title}').format(title=self._map_here['title']))
        header = Adw.HeaderBar()
        header.set_title_widget(title)

        dialog = Adw.Dialog()
        dialog.set_title(_('Where they were found'))
        dialog.set_content_width(1060)
        dialog.set_content_height(620)
        dialog.connect('closed', self._on_map_closed)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(area)
        dialog.set_child(view)
        self._map_dialog = dialog
        dialog.present(root)

    def _on_map_closed(self, _dialog):
        if self._map_tick and self._map_area is not None:
            self._map_area.remove_tick_callback(self._map_tick)
        self._map_tick = 0
        self._map_area = None
        self._map_dialog = None
        self._map_src = None
        self._map_base_surf = None
        self._map_base_key = None
        self._map_points = []
        self._map_pts_raw = []
        self._map_screen = []
        self._map_hover = None
        self._map_here = None
        self._map_here_pos = None

    def _current_entry(self):
        """The artifact whose plate is at the top of the viewport — used so the
        map can orient the reader to where they are. None if nothing maps."""
        adj = self._scroller.get_vadjustment().get_value()
        by_image = {e['image']: e
                    for c in archaeology_bridge.document()['chapters']
                    for e in c['entries']
                    if e.get('lat') is not None and e.get('lon') is not None}
        best, best_y = None, -1.0
        for image, w in self._entry_anchors.items():
            if image not in by_image or not w.get_visible():
                continue
            ok, rect = w.compute_bounds(self._page)
            if not ok:
                continue
            y = rect.get_y()
            # The topmost plate at or just above the viewport top.
            if y <= adj + 80 and y > best_y:
                best_y, best = y, by_image[image]
        if best is None:                 # scrolled above the first plate
            return next(iter(by_image.values()), None)
        return best

    def _jitter(self, pts):
        """Spread artifacts sharing a find-spot into a small ring so each marker
        stays clickable (e.g. the many finds at Jerusalem or Nineveh)."""
        self._map_pts_raw = pts
        groups: dict = {}
        for e in pts:
            groups.setdefault((round(e['lat'], 2), round(e['lon'], 2)), []).append(e)
        out = []
        for members in groups.values():
            n = len(members)
            if n == 1:
                e = members[0]
                out.append((e['lat'], e['lon'], 0.0, 0.0, e))
            else:
                r = 9.0 + 1.9 * n
                for i, e in enumerate(members):
                    a = 2 * math.pi * i / n - math.pi / 2
                    out.append((e['lat'], e['lon'],
                                r * math.cos(a), r * math.sin(a), e))
        return out

    def _nearby_count(self, lat, lon, deg=0.6):
        """How many find-spots fall within ~deg° of a point — lets a city label
        double as a 'N finds here' badge without a separate cluttered marker."""
        return sum(1 for e in getattr(self, '_map_pts_raw', [])
                   if abs(e['lat'] - lat) <= deg and abs(e['lon'] - lon) <= deg)

    @staticmethod
    def _project(lon, lat, ox, oy, dw, dh):
        lon0, lon1, lat0, lat1 = _MAP_BOUNDS
        return (ox + (lon - lon0) / (lon1 - lon0) * dw,
                oy + (lat1 - lat) / (lat1 - lat0) * dh)

    @staticmethod
    def _stroked_text(cr, x, y, text, size, *, italic=False, bold=False,
                      align='left', alpha=1.0, bounds=None):
        """Draw legible text over any background: a dark halo then light glyphs.

        `bounds` is (left, right) in device pixels: a label anchored near the
        edge of the map is pulled back inside it rather than running off the
        plate. The anchors are geographic and the words are not — «Персидский
        залив» is half again the width of "Persian Gulf" and hung off the
        right edge of the map at every size.
        """
        slant = cairo_italic if italic else cairo_normal
        weight = cairo_bold if bold else cairo_book
        cr.select_font_face('sans-serif', slant, weight)
        cr.set_font_size(size)
        ext = cr.text_extents(text)
        if align == 'center':
            x -= ext.width / 2 + ext.x_bearing
        elif align == 'right':
            x -= ext.width + ext.x_bearing
        if bounds is not None:
            # The halo is drawn a pixel out on each side, so it is part of
            # what has to fit.
            lo, hi = bounds
            over = (x + ext.x_bearing + ext.width + 1) - hi
            if over > 0:
                x -= over
            under = lo - (x + ext.x_bearing - 1)
            if under > 0:
                x += under
        cr.set_source_rgba(0, 0, 0, 0.55 * alpha)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            cr.move_to(x + dx, y + dy)
            cr.show_text(text)
        cr.set_source_rgba(1, 1, 1, 0.92 * alpha)
        cr.move_to(x, y)
        cr.show_text(text)
        return ext.width

    @staticmethod
    def _axis_text(cr, x, y, text, size, ink, alpha, align='center'):
        """Plain text in the theme's foreground colour — for the timeline, which
        sits on a solid background and so needs no halo (unlike the map)."""
        cr.select_font_face('sans-serif', cairo_normal, cairo_book)
        cr.set_font_size(size)
        ext = cr.text_extents(text)
        if align == 'center':
            x -= ext.width / 2 + ext.x_bearing
        cr.set_source_rgba(ink[0], ink[1], ink[2], alpha)
        cr.move_to(x, y)
        cr.show_text(text)

    @staticmethod
    def _load_map_surface(path):
        tex = Gdk.Texture.new_from_filename(path)
        dl = Gdk.TextureDownloader.new(tex)
        dl.set_format(Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED)
        gbytes, stride = dl.download_bytes()
        buf = bytearray(gbytes.get_data())
        surf = cairo.ImageSurface.create_for_data(
            buf, cairo.FORMAT_ARGB32, tex.get_width(), tex.get_height(), stride)
        return surf, buf

    def _ensure_map_base(self, src_surf, w, h):
        """Render the static base map, orientation labels, city pills, and
        unhovered markers once per size into an offscreen surface so 60fps
        pulse ticks and hover motion only blit it and draw overlays."""
        key = (w, h, id(src_surf), len(self._map_points), id(self._map_here))
        if self._map_base_surf is not None and self._map_base_key == key:
            return self._map_base_surf
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        bcr = cairo.Context(surf)
        pw, ph = src_surf.get_width(), src_surf.get_height()
        scale = min(w / pw, h / ph)
        dw, dh = pw * scale, ph * scale
        ox, oy = (w - dw) / 2, (h - dh) / 2
        bcr.save()
        bcr.translate(ox, oy)
        bcr.scale(scale, scale)
        bcr.set_source_surface(src_surf, 0, 0)
        bcr.paint()
        bcr.restore()

        # Orientation labels (drawn under the markers).
        inside = (ox + 6, ox + dw - 6)
        for lat, lon, text in _SEA_LABELS:
            px, py = self._project(lon, lat, ox, oy, dw, dh)
            self._stroked_text(bcr, px, py, _(text), 13, italic=True,
                               align='center', alpha=0.75, bounds=inside)
        for lat, lon, text in _REGION_LABELS:
            px, py = self._project(lon, lat, ox, oy, dw, dh)
            self._stroked_text(bcr, px, py, _(text), 13, bold=True,
                               align='center', alpha=0.7, bounds=inside)
        # City labels as legible pills above their (often dense) swarm, with the
        # nearby find-count folded in so a busy spot reads as "Jerusalem · 14".
        dots = []
        for lat, lon, jx, jy, _e in self._map_points:
            bx, by = self._project(lon, lat, ox, oy, dw, dh)
            dots.append((bx + jx, by + jy))
        for lat, lon, name in _CITY_LABELS:
            px, py = self._project(lon, lat, ox, oy, dw, dh)
            n = self._nearby_count(lat, lon)
            name = _(name)
            text = f'{name} · {n}' if n >= 3 else name
            # Above the highest dot it would cover.
            tops = [y for x, y in dots
                    if abs(x - px) < 48 and py - 60 < y <= py]
            self._pill_label(bcr, px, min([py - 12, *tops]) - 18, text,
                             bounds=inside)

        # Unhovered markers + hit-test screen positions.
        self._map_screen = []
        self._map_here_pos = None
        for lat, lon, jx, jy, e in self._map_points:
            bx, by = self._project(lon, lat, ox, oy, dw, dh)
            px, py = bx + jx, by + jy
            self._map_screen.append((px, py, e))
            if e is self._map_here:
                self._map_here_pos = (px, py)
            bcr.set_source_rgba(1, 1, 1, 0.96)             # white ring
            bcr.arc(px, py, 5.5, 0, 6.2831853)
            bcr.fill()
            bcr.set_source_rgba(0.70, 0.42, 0.26, 1)       # clay dot
            bcr.arc(px, py, 3.4, 0, 6.2831853)
            bcr.fill()

        self._map_base_surf = surf
        self._map_base_key = key
        return surf

    def _draw_map(self, _area, cr, w, h, _data):
        if self._map_src is None or w <= 0 or h <= 0:
            return
        surf = self._ensure_map_base(self._map_src[0], w, h)
        cr.set_source_surface(surf, 0, 0)
        cr.paint()

        # "You are here" ring on the currently-read artifact (gentle pulse).
        if self._map_here_pos is not None:
            px, py = self._map_here_pos
            pulse = 0.5
            if self._map_tick:
                t = GLib.get_monotonic_time() / 1e6
                pulse = 0.5 + 0.5 * math.sin(t * 3.0)
            cr.set_source_rgba(0.20, 0.52, 0.89, 0.85)
            cr.set_line_width(2.5)
            cr.arc(px, py, 11 + 3 * pulse, 0, 6.2831853)
            cr.stroke()

        # Hovered marker + name card (drawn last, on top of everything).
        if self._map_hover is not None:
            for px, py, e in self._map_screen:
                if e is self._map_hover:
                    cr.set_source_rgba(1, 1, 1, 0.96)
                    cr.arc(px, py, 7.5, 0, 6.2831853)
                    cr.fill()
                    cr.set_source_rgba(0.70, 0.42, 0.26, 1)
                    cr.arc(px, py, 5.0, 0, 6.2831853)
                    cr.fill()
                    self._draw_name_card(cr, px, py, e, w, h)
                    break

    def _draw_name_card(self, cr, px, py, e, w, h):
        title, place = e['title'], e.get('place', '')
        cr.select_font_face('sans-serif', cairo_normal, cairo_bold)
        cr.set_font_size(14)
        tw = cr.text_extents(title).width
        cr.select_font_face('sans-serif', cairo_normal, cairo_book)
        cr.set_font_size(11.5)
        pw_ = cr.text_extents(place).width if place else 0
        cw = max(tw, pw_) + 22
        ch = 44 if place else 28
        # Prefer above the marker; flip below / clamp to stay on screen.
        cx = max(6, min(px - cw / 2, w - cw - 6))
        cy = py - ch - 14
        if cy < 6:
            cy = py + 16
        cy = max(6, min(cy, h - ch - 6))
        self._rounded_rect(cr, cx, cy, cw, ch, 8)
        cr.set_source_rgba(0.12, 0.10, 0.09, 0.92)
        cr.fill()
        cr.select_font_face('sans-serif', cairo_normal, cairo_bold)
        cr.set_font_size(14)
        cr.set_source_rgba(1, 1, 1, 0.98)
        cr.move_to(cx + 11, cy + 19)
        cr.show_text(title)
        if place:
            cr.select_font_face('sans-serif', cairo_normal, cairo_book)
            cr.set_font_size(11.5)
            cr.set_source_rgba(0.82, 0.70, 0.58, 0.95)
            cr.move_to(cx + 11, cy + 35)
            cr.show_text(place)

    def _pill_label(self, cr, cx, cy, text, bounds=None):
        """A small dark rounded pill centred at (cx, cy) with light text — reads
        cleanly over a busy marker swarm where plain stroked text would not.

        `bounds` keeps it on the plate, as in `_stroked_text`."""
        cr.select_font_face('sans-serif', cairo_normal, cairo_bold)
        cr.set_font_size(11.5)
        ext = cr.text_extents(text)
        pw, ph = ext.width + 16, 20
        if bounds is not None:
            cx = min(max(cx, bounds[0] + pw / 2),
                     max(bounds[0] + pw / 2, bounds[1] - pw / 2))
        self._rounded_rect(cr, cx - pw / 2, cy - ph / 2, pw, ph, 9)
        cr.set_source_rgba(0.12, 0.10, 0.09, 0.82)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.96)
        cr.move_to(cx - ext.width / 2 - ext.x_bearing, cy + 4)
        cr.show_text(text)

    @staticmethod
    def _rounded_rect(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
        cr.close_path()

    def _nearest(self, x, y):
        best, bd = None, self._HIT * self._HIT
        for px, py, e in self._map_screen:
            d = (px - x) ** 2 + (py - y) ** 2
            if d < bd:
                bd, best = d, e
        return best

    def _on_map_motion(self, _ctrl, x, y):
        hit = self._nearest(x, y)
        if hit is not self._map_hover:
            self._map_hover = hit
            if self._map_area is not None:
                self._map_area.queue_draw()

    def _on_map_leave(self, _ctrl):
        if self._map_hover is not None:
            self._map_hover = None
            if self._map_area is not None:
                self._map_area.queue_draw()

    def _on_map_click(self, _gesture, _n, x, y):
        best = self._nearest(x, y)
        if best is not None:
            if self._map_dialog is not None:
                self._map_dialog.close()
            self.scroll_to_entry(best['image'])

    # ── timeline (when the artifacts date from) ────────────────────────────────
    _CENTURY = re.compile(r'(\d+)\s*(?:st|nd|rd|th)?\s*c(?:entury|\.)')
    _NUMBER = re.compile(r'\d+')

    @classmethod
    def _parse_year(cls, date):
        """A representative year for a date string ('9th century BC' → -850,
        'c. AD 81' → 81), or None when it can't be placed (e.g. 'Roman era')."""
        s = date.lower().replace('–', '-').replace('—', '-')
        if not s:
            return None
        bc, ad = 'bc' in s, 'ad' in s
        m = cls._CENTURY.search(s)
        if m:
            year = (int(m.group(1)) - 1) * 100 + 50      # century midpoint
        else:
            m = cls._NUMBER.search(s)
            if not m:
                return None
            year = int(m.group())
        if bc and ad:
            return 0                                     # spans the turn of era
        if bc:
            return -year
        if ad:
            return year
        return None                                      # no era token → skip

    def _open_timeline(self):
        """A chronological axis of the artifacts; hover a tick to read it, click
        to jump. The gallery's spine is chronological, so this is the 'when' that
        partners the map's 'where'."""
        root = self._root.get_root()
        if root is None:
            return
        self.render()
        self._on_tl_closed(None)
        items = []
        for c in archaeology_bridge.document()['chapters']:
            for e in c['entries']:
                y = self._parse_year(e['date_key'])
                if y is not None and -1450 <= y <= 150:   # keep to the biblical era
                    items.append((y, e))
        items.sort(key=lambda t: t[0])
        self._tl_points = items
        self._tl_screen = []
        self._tl_hover = None
        self._tl_base_surf = None
        self._tl_base_key = None

        area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        area.set_draw_func(self._draw_timeline, None)
        area.set_cursor(self._pointer())
        self._tl_area = area
        click = Gtk.GestureClick()
        click.connect('released', self._on_tl_click)
        area.add_controller(click)
        hover = Gtk.EventControllerMotion()
        hover.connect('motion', self._on_tl_motion)
        hover.connect('leave', self._on_tl_leave)
        area.add_controller(hover)
        sm = Adw.StyleManager.get_default()
        self._tl_dark_handler = sm.connect(
            'notify::dark', lambda *_a: area.queue_draw())

        dialog = Adw.Dialog()
        dialog.set_title(_('When they date from'))
        dialog.set_content_width(_TL_WIDTH)
        dialog.set_content_height(self._timeline_height(items))
        dialog.connect('closed', self._on_tl_closed)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(area)
        dialog.set_child(view)
        self._tl_dialog = dialog
        dialog.present(root)

    def _on_tl_closed(self, _dialog):
        if self._tl_dark_handler:
            Adw.StyleManager.get_default().disconnect(self._tl_dark_handler)
            self._tl_dark_handler = 0
        self._tl_dialog = None
        self._tl_area = None
        self._tl_points = []
        self._tl_screen = []
        self._tl_hover = None
        self._tl_base_surf = None
        self._tl_base_key = None

    @staticmethod
    def _lanes(xs, mingap=15):
        """The lane each dot takes, lowest free first, so none touch."""
        ends: list[float] = []
        out = []
        for x in xs:
            lane = next((i for i, lx in enumerate(ends) if x - lx > mingap),
                        len(ends))
            ends[lane:lane + 1] = [x]
            out.append(lane)
        return out

    def _timeline_height(self, items):
        """Room for the tallest stack at the window's full width, with the
        header, the axis and a little air above."""
        if not items:
            return 330
        years = [year for year, _e in items]
        span = max(years[-1] - years[0], 100) * 1.08
        lanes = self._lanes([(y - years[0]) / span * (_TL_WIDTH - 84)
                             for y in years])
        return 228 + 17 * max(lanes)

    @staticmethod
    def _year_label(yv):
        # Translated, because the axis of a chart is interface, not content:
        # a Russian reader writes «1400 до н. э.», and the era goes AFTER the
        # year in Russian and BEFORE it in English — which only a whole
        # format string can express. catena_reader has always done this; this
        # axis was the one place left writing the era in English by hand.
        if yv < 0:
            return _('{year} BC').format(year=-yv)
        return _('AD {year}').format(year=yv if yv > 0 else 1)

    def _ensure_timeline_base(self, items, w, h, dark):
        key = (w, h, dark, len(items))
        if self._tl_base_surf is not None and self._tl_base_key == key:
            return self._tl_base_surf
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        bcr = cairo.Context(surf)
        years = [y for y, _ in items]
        lo, hi = min(years), max(years)
        span = max(hi - lo, 100)
        lo, hi = lo - span * 0.04, hi + span * 0.04
        ml, mr, axis_y = 56, 28, h - 64
        plot_w = w - ml - mr
        if plot_w <= 0:
            self._tl_screen = []
            self._tl_base_surf = surf
            self._tl_base_key = key
            return surf

        def xof(year):
            return ml + (year - lo) / (hi - lo) * plot_w

        # Unlike the map (which sits on a dark photo), the timeline sits on the
        # themed dialog background — so its grid/axis/labels follow the theme.
        ink = (1, 1, 1) if dark else (0, 0, 0)

        # Century gridlines + labels.
        step = 100 if (hi - lo) <= 1300 else 200
        bcr.set_line_width(1)
        gv = math.ceil(lo / step) * step
        while gv <= hi:
            gx = xof(gv)
            bcr.set_source_rgba(*ink, 0.09)
            bcr.move_to(gx, 30)
            bcr.line_to(gx, axis_y)
            bcr.stroke()
            self._axis_text(bcr, gx, axis_y + 20, self._year_label(gv), 11,
                            ink, 0.7)
            gv += step

        # Axis line.
        bcr.set_source_rgba(*ink, 0.32)
        bcr.set_line_width(1.5)
        bcr.move_to(ml, axis_y)
        bcr.line_to(w - mr, axis_y)
        bcr.stroke()

        # Lay artifacts out in stacked lanes so close dates don't overlap.
        base = axis_y - 26
        lane_rows = []
        xs = [xof(year) for year, _e in items]
        for x, lane, (_year, e) in zip(xs, self._lanes(xs), items):
            lane_rows.append((x, lane, e))

        max_lane = max((lane for _x, lane, _e in lane_rows), default=0)
        rowh = min(17.0, max(8.0, (base - 24) / max_lane)) if max_lane else 17.0

        self._tl_screen = []
        for x, lane, e in lane_rows:
            y = base - lane * rowh
            self._tl_screen.append((x, y, e))
            bcr.set_source_rgba(0.70, 0.42, 0.26, 0.45)   # stem to the axis
            bcr.set_line_width(1)
            bcr.move_to(x, axis_y)
            bcr.line_to(x, y)
            bcr.stroke()
            bcr.set_source_rgba(1, 1, 1, 0.96)
            bcr.arc(x, y, 5.0, 0, 6.2831853)
            bcr.fill()
            bcr.set_source_rgba(0.70, 0.42, 0.26, 1)
            bcr.arc(x, y, 3.2, 0, 6.2831853)
            bcr.fill()

        self._tl_base_surf = surf
        self._tl_base_key = key
        return surf

    def _draw_timeline(self, _area, cr, w, h, _data):
        items = self._tl_points
        if not items or w <= 0 or h <= 0:
            return
        dark = Adw.StyleManager.get_default().get_dark()
        surf = self._ensure_timeline_base(items, w, h, dark)
        cr.set_source_surface(surf, 0, 0)
        cr.paint()

        if self._tl_hover is not None:
            for x, y, e in self._tl_screen:
                if e is self._tl_hover:
                    cr.set_source_rgba(1, 1, 1, 0.96)
                    cr.arc(x, y, 7.0, 0, 6.2831853)
                    cr.fill()
                    cr.set_source_rgba(0.70, 0.42, 0.26, 1)
                    cr.arc(x, y, 4.5, 0, 6.2831853)
                    cr.fill()
                    self._draw_name_card(cr, x, y, e, w, h)
                    break

    @staticmethod
    def _nearest_in(screen, x, y, tol):
        best, bd = None, tol * tol
        for px, py, e in screen:
            d = (px - x) ** 2 + (py - y) ** 2
            if d < bd:
                bd, best = d, e
        return best

    def _on_tl_motion(self, _ctrl, x, y):
        hit = self._nearest_in(self._tl_screen, x, y, 16.0)
        if hit is not self._tl_hover:
            self._tl_hover = hit
            if self._tl_area is not None:
                self._tl_area.queue_draw()

    def _on_tl_leave(self, _ctrl):
        if self._tl_hover is not None:
            self._tl_hover = None
            if self._tl_area is not None:
                self._tl_area.queue_draw()

    def _on_tl_click(self, _gesture, _n, x, y):
        best = self._nearest_in(self._tl_screen, x, y, 16.0)
        if best is not None:
            if self._tl_dialog is not None:
                self._tl_dialog.close()
            self.scroll_to_entry(best['image'])
