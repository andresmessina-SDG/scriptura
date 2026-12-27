"""archaeology_reader.py — the "Scripture in Stone" pane subsystem.

Renders the bundled archaeology gallery (archaeology_bridge) as a short
illustrated book: a front page with a picture for each chapter, then the
artifacts, grouped by chapter in biblical sequence. Each is a plate: its
photograph, what it is, the source's own words, and the verses it touches in
the reader's own Bible. A reference drives the Bible pane to its passage via
the pane's word-study navigation callback (the same channel a Strong's link
uses → window._go_to).

Everything on a plate stands on one left edge, in one reading measure
(archaeology_layout says how a photograph and its words share it). Prose is
selectable (native right-click Copy), and the reading text follows the app's
reading size.

Unlike the imagery/catena readers it is NOT verse-keyed — it's a standalone
document you open and read, so it renders once. It opens at the object for the
chapter beside it, or else where the reader left it.
"""

from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
import functools
import itertools
import logging
import weakref

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gtk, Adw, GLib, Gio, Gdk, GdkPixbuf, Graphene

import archaeology_bridge
from archaeology_charts import PlacesMap, Timeline
from archaeology_layout import CardLayout, PhotoLayout, VerseLayout
import family_read
from gtk_utils import image_size, links_label
from imagery_reader import ZoomViewer, order_button, zoom_buttons
import module_labels
import motion
from empty_state import compact_empty_state
from i18n import _
from menu_rows import (menu_page, menu_popover, menu_row, menu_separator,
                       set_checked)
from page_markup import curl_quotes
from pane_content import reading_module
import settings
import styles

_log = logging.getLogger('scriptura.archaeology')

_TEXT_W = 680    # comfortable reading measure
#: The labels that are reading text, and follow the reading size; the rest
#: of the page is chrome.
_READING = frozenset(('stone-front-body', 'stone-era-intro', 'stone-fact',
                      'stone-quote'))
#: Titles and notes keep their rank beside the reading text, whatever its
#: size.
_TITLES = {'stone-front-title': 1.6, 'stone-era-title': 1.35,
           'stone-title': 1.25, 'stone-front-sub': 1.1, 'stone-note': 0.84}
#: A photograph is decoded no larger than this on the page; enlarged, whole.
_PAGE_PX = 1360
_CARD_PX = 560
#: The empty space the style sheet puts above a chapter's title, less a margin:
#: a jump to the chapter leaves it above the page.
_ERA_LEAD = 80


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


@functools.lru_cache(maxsize=None)
def _shape(path):
    """(a photograph's width over its height, its width), from its file's
    first bytes."""
    w, h = image_size(path)
    return w / h, w


def _estimate_plate_height(entry):
    """What an unbuilt plate is taken to measure, so the scrollbar reflects
    the document's true length before plates are visited."""
    def lines(text, chars):
        return 26 * (len(text) // chars + 1)

    _w, photo, beside = PhotoLayout(
        *_shape(archaeology_bridge.image_path(entry['image']))).size(_TEXT_W)
    words = 100 + lines(entry['fact'], 38 if beside else 74)
    h = 40 + (max(photo, words) if beside else photo + words)
    for q in entry['quotes']:
        h += 14 + lines(q['text'], 70) + (lines(q['ours'], 70) if q['ours'] else 0)
    h += sum(10 + lines(n, 74) for n in entry['notes'])
    h += 50 + sum(16 + max(44, lines(ref['text'], 52)) for ref in entry['refs'])
    if any(ref['apocrypha'] for ref in entry['refs']):
        h += 240
    return round(h + (46 if entry['related'] else 0))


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
        self._entry_anchors: dict[str, Gtk.Widget] = {}
        self._sections: list[tuple] = []     # (divider, [(plate, search_text)])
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
        self._job_ids = itertools.count()
        # Main-thread tables for in-flight image decodes: workers receive only
        # an integer job id and a weakref to this reader, never a GTK widget.
        self._pending_cards: dict[int, tuple[int, Gtk.Picture]] = {}
        self._pending_decodes: dict[int, tuple[str, int, Gtk.Picture, dict]] = {}
        self._awaiting_alloc = False
        self._focus_idle = 0
        self._pump_idle = 0
        self._flash_timer = 0
        self._flash_widget: Gtk.Widget | None = None
        self._apparatus: list[Gtk.Widget] = []  # glossary / further-reading
        self._front: Gtk.Widget | None = None
        self._cards: list[tuple] = []        # (picture, image path)
        self._module: str | None = None      # the Bible the verses are from
        self._place = settings.get('stone_place')
        self._apocrypha: list = []          # what the Apocrypha is, quoted
        self._scroll_target = None
        self._scroll_flash = True
        self._scroll_tries = 0
        self._scroll_timer = 0
        self._hold: tuple | None = None     # (widget, gap above it)
        self._hold_tick = 0
        self._hold_still = self._hold_frames = 0
        self._font_pt = 0
        self._scope_class = f'stone-page-{id(self)}'
        self._provider_display: Gdk.Display | None = None
        self._pointer_cursor: Gdk.Cursor | None = None
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ────────────────────────────────────────────────────────
    def _build_widget(self):
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Contents in words at the left, as on the genealogies and the Harmony.
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        bar.add_css_class('stone-topbar')
        self._contents_btn = Gtk.MenuButton(label=_('Contents'))
        self._contents_btn.add_css_class('flat')
        self._contents_pop = menu_popover()
        self._contents_pop.connect('show', self._mark_place)
        self._contents_btn.set_popover(self._contents_pop)
        self._search = Gtk.SearchEntry(placeholder_text=_('Search artifacts'))
        self._search.add_css_class('stone-search')
        self._search.set_hexpand(False)
        self._search.set_max_width_chars(24)
        self._search.connect('search-changed', self._on_search)
        # When the page appears, GTK hands the focus on from the hidden
        # reading view to the first field it finds: this one, so every visit
        # opened on a lit search box. Let it go; a click or Tab reaches it.
        self._root.connect('map', self._on_map)
        self._root.connect('unmap', self._on_unmap)
        self._root.connect('realize', self._on_realize)
        self._root.connect('unrealize', self._on_unrealize)
        self._map_btn = Gtk.Button(
            icon_name='scriptura-mark-location-symbolic',
            tooltip_text=_('Map: where these were found'))
        self._map_btn.add_css_class('flat')
        self._map_btn.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Map')])
        self._map_btn.connect('clicked', lambda *_a: self._open_map())
        self._timeline_btn = Gtk.Button(
            icon_name='scriptura-timeline-symbolic',
            tooltip_text=_('Timeline: when they date from'))
        self._timeline_btn.add_css_class('flat')
        self._timeline_btn.update_property(
            [Gtk.AccessibleProperty.LABEL], [_('Timeline')])
        self._timeline_btn.connect('clicked', lambda *_a: self._open_timeline())
        bar.append(self._contents_btn)
        bar.append(Gtk.Box(hexpand=True))
        bar.append(self._search)
        bar.append(self._map_btn)
        bar.append(self._timeline_btn)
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
        self._pending_cards.clear()
        self._pending_decodes.clear()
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
        """Build the document once; after that, see that its verses are from
        the Bible now beside it.

        Only lightweight plate/apparatus shells are attached up front; each
        shell populates its ~34 widgets as it nears the viewport and evicts
        them once scrolled far away (keeping its measured height), so opening,
        resizing, font scaling and scrolling only lay out the ~3–5 plates on
        screen instead of all 2,078 widgets across the 64,000px page.
        """
        if self._built:
            self._refresh_verses()
            return
        self._module = reading_module(self._pane)
        doc = archaeology_bridge.document()
        self._apocrypha = doc.get('apocrypha', [])

        self._front = self._clamp(self._frontispiece(doc), _TEXT_W)
        self._chapter_anchors['_front'] = self._front
        self._page.append(self._front)
        self._none = self._no_result()
        self._page.append(self._none)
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
                photo = self._make_photo(entry)
                state = {
                    'built': False, 'h': est_h, 'entry': entry,
                    'photo': photo, 'pic': photo.get_child(),
                    'path': archaeology_bridge.image_path(entry['image']),
                }
                shell = (plate, 'plate', state)
                self._shells.append(shell)
                self._shell_by_widget[plate] = shell
                self._page.append(plate)
                self._entry_anchors[entry['image']] = plate
                plates.append((plate, self._search_text(entry)))
                if len(first_plates) < 2:
                    first_plates.append(plate)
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
        image = self._beside() or self._place
        if image:
            self.scroll_to_entry(image, flash=False)

    def start_here(self):
        """The pane has just turned to this page: go to the object for the
        chapter beside it. A chapter with none leaves the page where it was."""
        image = self._beside() if self._built else ''
        if image:
            self.scroll_to_entry(image, flash=False)

    def _beside(self) -> str:
        """The object for the chapter in the other pane, if any."""
        root = self._pane.get_root() if self._pane is not None else None
        for other in (getattr(root, 'pane1', None), getattr(root, 'pane2', None)):
            if (other is not None and other is not self._pane
                    and other.get_visible() and other._is_verse_navigable()
                    and other.book):
                return archaeology_bridge.artifact_for(
                    other.book, other.chapter, other.current_verse())
        return ''

    def _refresh_verses(self):
        """Set the plates on screen again when another Bible is beside them,
        with the one being read held where it is."""
        module = reading_module(self._pane)
        if module == self._module:
            return
        self._module = module
        plate = self._entry_anchors.get(self._current_image())
        # Neither keeps a plate, and its old verses, from going.
        self._clear_flash()
        self._menu_target = None
        for container, kind, state in self._shells:
            if kind == 'plate':
                self._evict(container, kind, state)
        if plate is not None:
            self._materialize_widget(plate)
            ok, rect = plate.compute_bounds(self._scroller)
            if ok:
                self._hold_at(plate, rect.get_y())
        self._schedule_pump()

    def _frontispiece(self, doc):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-front')
        box.append(self._label(doc['title'], 'stone-front-title', selectable=True))
        if doc['subtitle']:
            box.append(self._label(doc['subtitle'], 'stone-front-sub',
                                   selectable=True))
        box.append(self._label(doc['lead'], 'stone-front-body', selectable=True))
        cards = Gtk.Box()
        cards.set_layout_manager(CardLayout())
        cards.add_css_class('stone-cards')
        for chap in doc['chapters']:
            cards.append(self._chapter_card(chap))
        box.append(cards)
        method = self._label(doc['method'], 'stone-front-body', selectable=True)
        box.append(method)
        return box

    def _chapter_card(self, chap):
        """A chapter on the front page: one photograph, its name and dates."""
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        pic.set_size_request(-1, 132)
        pic.set_overflow(Gtk.Overflow.HIDDEN)
        pic.add_css_class('stone-pic')
        self._cards.append((pic, archaeology_bridge.image_path(chap['image'])))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(pic)
        box.append(self._label(chap['title'], 'stone-card-title'))
        box.append(self._label(chap['dates'], 'stone-small'))
        btn = Gtk.Button(child=box)
        btn.add_css_class('flat')
        btn.add_css_class('stone-card')
        btn.set_cursor(self._pointer())
        btn.update_property([Gtk.AccessibleProperty.LABEL],
                            [f"{chap['title']}, {chap['dates']}"])
        btn.connect('clicked', lambda _b, cid=chap['id']: self._jump(cid))
        return btn

    def _no_result(self):
        """What stands on the page when a search finds nothing."""
        box = compact_empty_state(
            'scriptura-system-search-symbolic', _('No objects found'),
            _('Try a name, a place or a verse.'))
        clear = Gtk.Button(label=_('Clear search'), halign=Gtk.Align.CENTER)
        clear.connect('clicked', lambda _b: self._search.set_text(''))
        box.append(clear)
        box.set_visible(False)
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

    def _make_photo(self, entry):
        """The photograph, as a button that enlarges it."""
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        pic.set_alternative_text(entry['title'])
        pic.set_overflow(Gtk.Overflow.HIDDEN)
        # An object cut out of its background lies on the page; a photograph
        # has corners and an edge.
        if not entry['image'].endswith('.png'):
            pic.add_css_class('stone-pic')
        btn = Gtk.Button(child=pic)
        btn.add_css_class('flat')
        btn.add_css_class('stone-photo')
        btn.set_cursor(self._pointer())
        btn.set_tooltip_text(_('Click to enlarge'))
        btn.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_('Enlarge: {title}').format(title=entry['title'])])
        btn.connect('clicked', lambda _b: self._zoom(entry))
        return btn

    def _populate_plate(self, plate, state):
        entry = state['entry']
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        top = Gtk.Box()
        top.set_layout_manager(PhotoLayout(*_shape(state['path'])))
        top.append(state['photo'])
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        words.append(self._label(entry['title'], 'stone-title', selectable=True))
        # Where and when; then how it was found and where it is kept, which
        # is what earns an object its place here.
        for line in (' · '.join(b for b in (entry['place'], entry['date']) if b),
                     '. '.join(b[:1].upper() + b[1:] for b in
                               (entry['provenance'], entry['holding']) if b) + '.'):
            words.append(self._label(line, 'stone-small', selectable=True))
        if entry['details']:
            words.append(links_label(
                [('1', _('See it closer'))],
                lambda at: self._zoom(entry, int(at)), css='stone-links stone-small'))
        words.append(self._label(entry['fact'], 'stone-fact', selectable=True))
        top.append(words)
        page.append(top)

        if entry['quotes']:
            page.append(self._quotations(entry['quotes']))
        for n in entry['notes']:
            page.append(self._label(n, 'stone-note', selectable=True))
        if entry['refs']:
            page.append(self._scripture(entry['refs']))
        if any(ref['apocrypha'] for ref in entry['refs']):
            # What those books are, in the words of the confessions.
            page.append(self._label(_('On the Apocrypha'), 'stone-small'))
            page.append(self._quotations(self._apocrypha))
        if entry['related']:
            page.append(links_label(
                [(rel['image'], curl_quotes(rel['title']))
                 for rel in entry['related']],
                self.scroll_to_entry, css='stone-links stone-small',
                lead=_('See also') + '\u2002'))
        if entry['credit']:
            page.append(self._credit(entry))
        plate.append(self._clamp(page, _TEXT_W))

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
            self._populate_plate(container, state)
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
            state['pic'].set_paintable(None)
            state['photo'].get_parent().remove(state['photo'])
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

    def _quotations(self, quotes):
        """The sources' words in their own English, which build_stone.py
        checks against each source, with our translation under each."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-quotations')
        for q in quotes:
            text = self._label(f'“{q["text"]}”', 'stone-quote', selectable=True)
            box.append(text)
            if q['ours']:
                text.add_css_class('stone-original')
                # It carries its own marks: languages differ on where they go.
                box.append(self._label(q['ours'], 'stone-quote', selectable=True))
            if q['cite']:
                cite = q['cite'] if not q['ours'] else (
                    f'{q["cite"]}. ' + _('Our translation from the English.'))
                box.append(self._label(cite, 'stone-small', selectable=True))
        return box

    def _scripture(self, refs):
        """The verses an object bears on, in the reader's own Bible: each
        reference (to the Bible pane) and what kind of link it is, then the
        verse; the Bible's name at the end."""
        module = self._module or 'KJV'
        box = Gtk.Box()
        box.set_layout_manager(VerseLayout())
        box.add_css_class('stone-scripture')
        from_here = False
        for ref in refs:
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            btn = Gtk.Button(label=ref['label'], halign=Gtk.Align.START)
            btn.add_css_class('flat')
            btn.add_css_class('stone-ref')
            btn.set_tooltip_text(
                _('Open {ref} in the Bible pane').format(ref=ref['label']))
            btn.connect('clicked', lambda _b, ref=ref: self._open_ref(ref))
            cell.append(btn)
            kind = self._label(_(archaeology_bridge.KIND_NAMES[ref['kind']]),
                               'stone-small')
            kind.set_wrap(False)
            cell.append(kind)
            box.append(cell)

            text = family_read.verse_text(
                module, (ref['book'], ref['chapter'], ref['verse']))
            # The KJV names its Apocrypha too, which come from the KJVA.
            from_here = from_here or bool(text) or module.startswith('KJV')
            verse = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            verse.append(self._label(text or ref['text'], 'stone-verse',
                                     selectable=True))
            if not text and not module.startswith('KJV'):
                # A verse this Bible does not have.
                verse.append(self._label(
                    module_labels.display_name('KJV'), 'stone-small'))
            box.append(verse)
        if from_here:
            box.append(Gtk.Box())
            box.append(self._label(module_labels.display_name(module),
                                   'stone-small'))
        return box

    def _zoom(self, entry, at=0):
        """The object enlarged, and its closer views, to look at closely: the
        wheel, a pinch, the plus and minus keys and the buttons all zoom."""
        root = self._root.get_root()
        if root is None:
            return
        about = ' · '.join(b for b in (entry['place'], entry['date'],
                                       entry['holding']) if b)
        views = [(entry['image'], about)]
        views += [(d['image'], d['caption']) for d in entry['details']]
        files = [image for image, _caption in views]
        views = [(archaeology_bridge.image_path(image), caption)
                 for image, caption in views]

        viewer = ZoomViewer(Gdk.Texture.new_from_filename(views[at][0]))
        viewer.zoom_on_wheel()
        caption = Gtk.Label(xalign=0, wrap=True)
        caption.add_css_class('stone-zoom-caption')
        header = Adw.HeaderBar()
        for btn in zoom_buttons(viewer):
            header.pack_start(btn)
        toaster = Adw.ToastOverlay()
        header.pack_start(order_button(root, lambda: {
            'kind': 'picture', 'source': 'stone',
            'image': files[at], 'title': entry['title'],
            'caption': entry['title'], 'credit': curl_quotes(
                entry['credit'])}, toaster.add_toast))
        turn: dict[int, Gtk.Button] = {}

        def show(index):
            nonlocal at
            at = index
            viewer.set_texture(Gdk.Texture.new_from_filename(views[at][0]))
            viewer.reset()
            describe()

        def describe():
            caption.set_label(curl_quotes(views[at][1]))
            viewer.update_property([Gtk.AccessibleProperty.LABEL],
                                   [f"{entry['title']}. {views[at][1]}"])
            for step, btn in turn.items():
                btn.set_sensitive(0 <= at + step < len(views))

        if len(views) > 1:
            for step, icon, label in (
                    (1, 'scriptura-go-next-symbolic', _('Next view')),
                    (-1, 'scriptura-go-previous-symbolic', _('Previous view'))):
                btn = Gtk.Button(icon_name=icon, tooltip_text=label)
                btn.update_property([Gtk.AccessibleProperty.LABEL], [label])
                btn.connect('clicked', lambda _b, step=step: show(at + step))
                header.pack_end(btn)
                turn[step] = btn
        describe()

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(viewer)
        view.add_bottom_bar(caption)
        toaster.set_child(view)
        dialog = Adw.Dialog(title=entry['title'], content_width=1100,
                            content_height=860, child=toaster)
        dialog.connect('closed', viewer.let_go)
        dialog.set_focus(viewer)
        dialog.present(root)

    def _credit(self, entry):
        """The photo credit line — a link to the source (the Commons file page,
        which carries the full attribution and licence) when one is recorded,
        so a reader can click through to verify or learn more."""
        lbl = Gtk.Label(xalign=0, wrap=True)
        lbl.add_css_class('stone-small')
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
                 entry['holding'], entry['provenance'], entry['fact']]
        parts += [part for q in entry['quotes'] for part in (q['text'], q['ours'])]
        parts += entry['notes']
        parts += [r['label'] for r in entry['refs']]
        parts += [r['title'] for r in entry['related']]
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
        found = False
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
            found = found or any_visible
        self._none.set_visible(not found)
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

        row('_front', doc['title'])
        box.append(menu_separator())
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
        if (self._hold is None and not self._scroll_timer
                and not self._search.get_text()
                and self._scroller.get_vadjustment().get_page_size() > 0):
            place = self._current_image()
            if place != self._place:
                self._place = place
                settings.put('stone_place', place)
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
        self._load_cards(top)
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

    def _load_cards(self, top):
        """The front page's photographs, once it is on screen."""
        if (not self._cards or self._front is None
                or top > self._front.get_height()):
            return
        cards, self._cards = self._cards, []
        gen = self._decode_gen
        reader_ref = weakref.ref(self)
        for pic, path in cards:
            job_id = next(self._job_ids)
            self._pending_cards[job_id] = (gen, pic)
            self._pool().submit(self._decode_card, path).add_done_callback(
                functools.partial(self._on_card_done, reader_ref, job_id))

    @staticmethod
    def _on_card_done(reader_ref, job_id, fut):
        GLib.idle_add(ArchaeologyReader._deliver_card, reader_ref, job_id, fut)

    @staticmethod
    def _deliver_card(reader_ref, job_id, fut):
        reader = reader_ref()
        if reader is None:
            return GLib.SOURCE_REMOVE
        entry = reader._pending_cards.pop(job_id, None)
        if fut.cancelled():
            return GLib.SOURCE_REMOVE
        if fut.exception() is not None:
            _log.warning('a chapter photograph failed: %s', fut.exception())
            return GLib.SOURCE_REMOVE
        if entry is None:
            return GLib.SOURCE_REMOVE
        gen, pic = entry
        if gen == reader._decode_gen and pic.get_root() is not None:
            pic.set_paintable(fut.result())
        return GLib.SOURCE_REMOVE

    def _pool(self):
        if self._decode_pool is None:
            self._decode_pool = ThreadPoolExecutor(
                max_workers=_MAX_CONCURRENT_DECODES,
                thread_name_prefix='stone-img')
        return self._decode_pool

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
            gen = self._decode_gen
            job_id = next(self._job_ids)
            self._pending_decodes[job_id] = (path, gen, pic, state)
            fut = self._pool().submit(self._decode_texture, path, _PAGE_PX)
            fut.add_done_callback(functools.partial(
                self._on_decoded, weakref.ref(self), job_id))

    @staticmethod
    def _on_decoded(reader_ref, job_id, fut):
        GLib.idle_add(ArchaeologyReader._deliver_decode, reader_ref, job_id, fut)

    @staticmethod
    def _deliver_decode(reader_ref, job_id, fut):
        reader = reader_ref()
        if reader is None:
            return GLib.SOURCE_REMOVE
        entry = reader._pending_decodes.pop(job_id, None)
        if entry is None:
            return GLib.SOURCE_REMOVE
        path, gen, pic, state = entry
        return reader._finish_decode(fut, path, gen, pic, state)

    @staticmethod
    def _decode_texture(path, longest):
        """Decode one photograph, no larger than `longest`, on a worker
        thread (no GTK widget touches)."""
        w, h = image_size(path)
        if max(w, h) <= longest:
            return Gdk.Texture.new_from_filename(path)
        return ArchaeologyReader._texture(
            GdkPixbuf.Pixbuf.new_from_file_at_scale(path, longest, longest, True))

    @staticmethod
    def _decode_card(path):
        """A chapter's photograph, small. A tall one gives its upper part,
        where the subject is, and not its middle."""
        buf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, _CARD_PX, _CARD_PX, True)
        w, h = buf.get_width(), buf.get_height()
        if h > w and w >= 4:
            buf = buf.new_subpixbuf(0, h // 12, w, w * 3 // 4).copy()
        return ArchaeologyReader._texture(buf)

    @staticmethod
    def _texture(buf):
        return Gdk.MemoryTexture.new(
            buf.get_width(), buf.get_height(),
            Gdk.MemoryFormat.R8G8B8A8 if buf.get_has_alpha()
            else Gdk.MemoryFormat.R8G8B8,
            buf.read_pixel_bytes(), buf.get_rowstride())

    def _finish_decode(self, fut, path, gen, pic, state):
        self._tex_inflight.discard(path)
        if fut.cancelled():
            return GLib.SOURCE_REMOVE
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
            if (state['built'] and pic.get_paintable() is None
                    and pic.get_root() is not None):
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
        self._hold_at(anchor, 0 if chapter_id.startswith('_') else -_ERA_LEAD)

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
        if self._hold is None:
            return False
        widget, gap = self._hold
        self._hold_frames += 1
        adj = self._scroller.get_vadjustment()
        ok, rect = widget.compute_bounds(self._page)
        if ok and adj.get_page_size() > 0 and not self._awaiting_alloc:
            want = max(0.0, min(rect.get_y() - gap,
                                adj.get_upper() - adj.get_page_size()))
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
        self._schedule_pump()           # which keeps the place just reached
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

    # ── going to one artifact ────────────────────────────────────────────────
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
        self._hold_at(w, 16)
        self._clear_flash()
        if self._scroll_flash:
            self._flash_widget = w
            w.add_css_class('stone-flash')
            self._flash_timer = GLib.timeout_add(motion.FLASH_HOLD_MS,
                                                 self._end_flash)
        self._scroll_timer = 0
        self._scroll_target = None
        return GLib.SOURCE_REMOVE

    def scroll_to_entry(self, image, flash=True):
        """Go to an artifact's plate, and flash it. The gallery may have just
        been revealed, so `_do_scroll` tries until it is laid out."""
        if not self._built:
            self.render()
        w = self._entry_anchors.get(image)
        if w is None:
            return
        self._reveal_for_navigation(w)
        self._materialize_widget(w, anchor=False)
        self._cancel_scroll_timer()
        self._scroll_target = w
        self._scroll_flash = flash
        self._scroll_tries = 0
        self._scroll_timer = GLib.timeout_add(40, self._do_scroll)

    def _current_image(self) -> str:
        """The object being read: the last whose plate begins in the top third
        of the page. '' on the front page."""
        adj = self._scroller.get_vadjustment()
        line = adj.get_value() + adj.get_page_size() / 3
        here = ''
        for image, plate in self._entry_anchors.items():
            ok, rect = plate.compute_bounds(self._page)
            if ok and plate.get_visible() and 0 < rect.get_y() <= line:
                here = image
        return here

    # ── the map and the timeline ──────────────────────────────────────────────
    def _open_map(self):
        entries, here = self._entries_and_here()
        PlacesMap(entries, here, self.scroll_to_entry).dialog.present(
            self._root.get_root())

    def _open_timeline(self):
        _entries, here = self._entries_and_here()
        Timeline(archaeology_bridge.document()['chapters'], here,
                 self.scroll_to_entry).dialog.present(self._root.get_root())

    def _entries_and_here(self):
        """Every object, and the one being read, if any."""
        entries = [e for c in archaeology_bridge.document()['chapters']
                   for e in c['entries']]
        image = self._current_image()
        return entries, next((e for e in entries if e['image'] == image), None)
