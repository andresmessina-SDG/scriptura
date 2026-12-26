"""imagery_browse.py — Scripture in Art's small pictures, and its Contents.

A small picture stands for a whole one: under "More pictures", for a chapter
whose verse has none, and in Contents, which shows everything in the pack in
the Bible's order. They are decoded small, on worker threads.
"""

from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import functools
import itertools
import logging
import weakref

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import (
    Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango)

# librsvg draws the vector maps at the size asked for. Without it they are
# opened like photographs.
try:
    gi.require_version('Rsvg', '2.0')
    from gi.repository import Rsvg
    import cairo
except (ValueError, ImportError):   # pragma: no cover — runtime fallback
    Rsvg = None

import imagery_bridge
from archaeology_layout import _ByWidth, _children, _height
from empty_state import compact_empty_state
from i18n import _, N_, book_label, ngettext

_log = logging.getLogger('scriptura.imagery')

TRADITION_LABEL = {
    'engraving': N_('Engravings'),
    'old_master': N_('Paintings'),
    'byzantine_icon': N_('Icons'),
    'illumination': N_('Illuminated manuscripts'),
    'stained_glass': N_('Stained glass'),
    'watercolor': N_('Watercolours'),
    'photo': N_('Photographs'),
    'cartography': N_('Maps'),
}

#: A small picture: the least width of its column, and its height.
TILE_W, TILE_H = 150, 170
_KEPT = 160
#: The longer side of a map as the page draws it. One of them calls itself
#: 47,000 pixels wide.
_MAP_PX = 2000


class ColumnsLayout(_ByWidth):
    """Plates in one column, or in two on a wide page. One alone stands in
    the middle."""
    __gtype_name__ = 'ImageryColumnsLayout'

    NATURAL = 680
    GAP, ROW = 36, 32
    TWO = 900
    ALONE = 680

    def arrange(self, widget, width, place=None):
        plates = list(_children(widget))
        n = 2 if width >= self.TWO and len(plates) > 1 else 1
        w = (width - self.GAP * (n - 1)) / n
        if len(plates) == 1:
            w = min(w, self.ALONE)
        left = (width - n * w - self.GAP * (n - 1)) / 2
        y = 0.0
        for i in range(0, len(plates), n):
            row = plates[i:i + n]
            y += self.ROW if i else 0
            tall = [_height(p, w) for p in row]
            if place:
                for k, plate in enumerate(row):
                    place(plate, left + k * (w + self.GAP), y, w, tall[k])
            y += max(tall)
        return y


class TileLayout(_ByWidth):
    """Small pictures, as many to a row as fit."""
    __gtype_name__ = 'ImageryTileLayout'

    NATURAL = 680
    GAP, ROW = 14, 20

    def arrange(self, widget, width, place=None):
        tiles = list(_children(widget))
        n = max(2, int((width + self.GAP) / (TILE_W + self.GAP)))
        w = (width - self.GAP * (n - 1)) / n
        y = 0.0
        for i in range(0, len(tiles), n):
            row = tiles[i:i + n]
            y += self.ROW if i else 0
            tall = [t.measure(Gtk.Orientation.VERTICAL, round(w))[0] for t in row]
            if place:
                for k, tile in enumerate(row):
                    place(tile, k * (w + self.GAP), y, w, tall[k])
            y += max(tall)
        return y


# ── small pictures ──────────────────────────────────────────────────────────

_WORKERS = 2
_pool = ThreadPoolExecutor(_WORKERS, thread_name_prefix='imagery-small')
_working = 0
_waiting: 'list[SmallPicture]' = []
_kept: 'OrderedDict[tuple[str, int], Gdk.Texture]' = OrderedDict()
#: The pictures the workers are busy for. A worker is told the number, never
#: the widget: a thread must not hold the last reference to one.
_busy: dict[int, Gtk.Picture] = {}
_numbers = itertools.count()
_soon = 0


def fetch_soon(*_args: object) -> None:
    """Look at what waits once the page has its places."""
    global _soon
    if not _soon:
        _soon = GLib.idle_add(_pump, priority=GLib.PRIORITY_LOW)


def _pump() -> bool:
    """Send the waiting pictures to the workers, the nearest to the middle
    of the window first. Those far out of view wait until it moves."""
    global _working, _soon
    _soon = 0
    # One off the page, not yet on it or gone for good, comes back by itself.
    _waiting[:] = [p for p in _waiting
                   if p.wants is not None and p.get_root() is not None]
    near = sorted((away, i) for i, away in enumerate(
        p.away() for p in _waiting) if away < 1.5) if _working < _WORKERS else []
    for _away, i in near[:_WORKERS - _working]:
        picture = _waiting[i]
        assert picture.wants is not None
        _working += 1
        number = next(_numbers)
        _busy[number] = picture
        _pool.submit(_work, number, *picture.wants)
        picture.sent = True
    _waiting[:] = [p for p in _waiting if not p.sent]
    return bool(GLib.SOURCE_REMOVE)


def _work(number: int, path: str, side: int) -> None:
    drawn = None
    try:
        drawn = _decode(path, side)
    except Exception:       # whatever it was, the next picture must come
        _log.warning('%s cannot be read', path, exc_info=True)
    GLib.idle_add(_done, number, path, side, drawn)


def _done(number: int, path: str, side: int,
          texture: Gdk.Texture | None) -> bool:
    global _working
    _working -= 1
    picture = _busy.pop(number)
    assert isinstance(picture, SmallPicture)
    if texture is not None:
        _kept[(path, side)] = texture
        while len(_kept) > _KEPT:
            _kept.popitem(last=False)
    if picture.wants == (path, side):
        picture.wants = None
        picture.set_paintable(texture)
    fetch_soon()
    return bool(GLib.SOURCE_REMOVE)


def _decode(path: str, side: int) -> Gdk.Texture:
    """The picture, scaled and cut to a square. A tall one keeps more of its
    top than its foot: that is where the faces are."""
    if Rsvg is not None and path.endswith('.svg'):
        w, h = svg_size(path)
        scale = side / min(w, h)
        w, h = round(w * scale), round(h * scale)
        return _draw(path, w, h, (side - w) // 2, round((side - h) * 0.25),
                     side, side)
    _format, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
    if w and h:
        scale = side / min(w, h)
        buf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            path, max(side, round(w * scale)), max(side, round(h * scale)), False)
    else:
        buf = GdkPixbuf.Pixbuf.new_from_file_at_size(path, side, side)
    w, h = buf.get_width(), buf.get_height()
    cut = min(w, h)
    buf = buf.new_subpixbuf((w - cut) // 2, round((h - cut) * 0.25), cut, cut)
    form = (Gdk.MemoryFormat.R8G8B8A8 if buf.get_has_alpha()
            else Gdk.MemoryFormat.R8G8B8)
    return Gdk.MemoryTexture.new(cut, cut, form, buf.read_pixel_bytes(),
                                 buf.get_rowstride())


def svg_size(path: str) -> tuple[int, int]:
    """The size to draw a vector map at: its own, or less where that is
    beyond reason."""
    _known, w, h = Rsvg.Handle.new_from_file(path).get_intrinsic_size_in_pixels()
    w, h = w or _MAP_PX, h or _MAP_PX
    scale = min(1.0, _MAP_PX / max(w, h))
    return max(1, round(w * scale)), max(1, round(h * scale))


def _draw(path: str, w: int, h: int, x: int = 0, y: int = 0,
          across: int = 0, down: int = 0) -> Gdk.Texture:
    """A vector map drawn `w` by `h`, or a window of it `across` by `down`."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, across or w, down or h)
    box = Rsvg.Rectangle()
    box.x, box.y, box.width, box.height = x, y, w, h
    Rsvg.Handle.new_from_file(path).render_document(cairo.Context(surface), box)
    surface.flush()
    return Gdk.MemoryTexture.new(
        surface.get_width(), surface.get_height(),
        Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


@functools.lru_cache(maxsize=4)
def _map(path: str) -> Gdk.Texture:
    return _draw(path, *svg_size(path))


def texture(path: str) -> Gdk.Texture:
    """A picture whole; a map at the size `svg_size` gives."""
    if Rsvg is not None and path.endswith('.svg'):
        return _map(path)
    return Gdk.Texture.new_from_filename(path)


def _shrink(whole: Gdk.Texture, w: int, h: int) -> Gdk.Texture:
    loader = Gdk.TextureDownloader.new(whole)
    loader.set_format(Gdk.MemoryFormat.R8G8B8A8)
    data, stride = loader.download_bytes()
    buf = GdkPixbuf.Pixbuf.new_from_bytes(
        data, GdkPixbuf.Colorspace.RGB, True, 8, whole.get_width(),
        whole.get_height(), stride).scale_simple(
            w, h, GdkPixbuf.InterpType.BILINEAR)
    return Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8,
                                 buf.read_pixel_bytes(), buf.get_rowstride())


class Smooth(GObject.Object, Gdk.Paintable):
    """A picture that stays clean when `widget` draws it small. The graphics
    card skips pixels, and the fine lines of an engraving turn into waves, so
    this keeps a copy at the size on screen. While that size changes, the card
    does it; the copy follows once it rests."""
    __gtype_name__ = 'ImagerySmooth'

    def __init__(self, texture: Gdk.Texture, widget: Gtk.Widget) -> None:
        super().__init__()
        self._texture = texture
        self._widget = weakref.ref(widget)
        self._small: Gdk.Texture | None = None
        self._size: tuple[int, int] | None = None
        self._rested = True
        self._timer = 0

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return Gdk.PaintableFlags.SIZE

    def do_get_intrinsic_width(self) -> int:
        return int(self._texture.get_width())

    def do_get_intrinsic_height(self) -> int:
        return int(self._texture.get_height())

    def do_snapshot(self, snapshot: Gtk.Snapshot, w: float, h: float) -> None:
        shown = self._texture
        widget = self._widget()
        native = widget.get_native() if widget is not None else None
        surface = native.get_surface() if native is not None else None
        scale = surface.get_scale() if surface is not None else 1
        size = max(1, round(w * scale)), max(1, round(h * scale))
        if size[0] < shown.get_width():
            if size != self._size and self._rested:
                self._small, self._size = _shrink(shown, *size), size
                self._rested = False
            if size == self._size:
                shown = self._small
            else:
                if self._timer:
                    GLib.source_remove(self._timer)
                self._timer = GLib.timeout_add(100, self._rest)
        snapshot.append_scaled_texture(shown, Gsk.ScalingFilter.LINEAR,
                                       Graphene.Rect().init(0, 0, w, h))

    def _rest(self) -> bool:
        self._timer = 0
        self._rested = True
        self.invalidate_contents()
        return bool(GLib.SOURCE_REMOVE)


def forget() -> None:
    """The pack has changed: its files may have too, under the same names."""
    _kept.clear()
    _map.cache_clear()


def fill(picture: Gtk.Picture, path: str) -> None:
    """Put a map on the page when it is drawn, which can take most of a
    second."""
    number = next(_numbers)
    _busy[number] = picture

    def work() -> None:
        drawn = None
        try:
            drawn = texture(path)
        except Exception:
            _log.warning('%s cannot be read', path, exc_info=True)
        GLib.idle_add(done, drawn)

    def done(drawn: Gdk.Texture | None) -> bool:
        shown = _busy.pop(number)
        shown.set_paintable(drawn and Smooth(drawn, shown))
        return bool(GLib.SOURCE_REMOVE)

    _pool.submit(work)


class SmallPicture(Gtk.Picture):
    """A picture that fetches its small self in the background."""
    __gtype_name__ = 'ImagerySmallPicture'

    def __init__(self) -> None:
        super().__init__(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.add_css_class('stone-pic')
        self.wants: tuple[str, int] | None = None
        self.sent = False
        self.connect('map', lambda _p: self._wait())

    def do_measure(self, orientation, _for_size):
        """Always the one height, before the picture comes and after."""
        if orientation == Gtk.Orientation.VERTICAL:
            return TILE_H, TILE_H, -1, -1
        return 0, TILE_W, -1, -1

    def away(self) -> float:
        """How far it is from the middle of the window, in windows."""
        root = self.get_root()
        if root is None or not self.get_mapped():
            return 1e9
        ok, at = self.compute_bounds(root)
        return (abs(at.get_center().y / max(1, root.get_height()) - 0.5)
                if ok else 1e9)

    def show_path(self, path: str | None) -> None:
        self.wants, self.sent = None, False
        if path is None:
            self.set_paintable(None)
            return
        key = (path, 200 * self.get_scale_factor())
        texture = _kept.get(key)
        self.set_paintable(texture)
        if texture is not None:
            _kept.move_to_end(key)
            return
        self.wants = key
        self._wait()

    def _wait(self) -> None:
        if self.wants is not None and not self.sent:
            if self not in _waiting:
                _waiting.append(self)
            fetch_soon()


def follow(scroll: Gtk.ScrolledWindow) -> None:
    """Fetch the small pictures in `scroll` as they come near."""
    for signal in ('value-changed', 'changed'):
        scroll.get_vadjustment().connect(signal, fetch_soon)


class TileBody(Gtk.Box):
    """A small picture over its title and a small line or two. `kind` goes
    above; a tile that follows another of its kind leaves that line empty."""
    __gtype_name__ = 'ImageryTileBody'

    def __init__(self, kind: str | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        if kind is not None:
            label = Gtk.Label(label=kind, xalign=0,
                              ellipsize=Pango.EllipsizeMode.END)
            label.add_css_class('stone-small')
            label.add_css_class('imagery-kind')
            self.append(label)
        self.picture = SmallPicture()
        self.title = Gtk.Label(xalign=0, wrap=True, lines=2,
                               ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class('imagery-tile-title')
        self.small = Gtk.Label(xalign=0, wrap=True, lines=3,
                               ellipsize=Pango.EllipsizeMode.END)
        self.small.add_css_class('stone-small')
        for child in (self.picture, self.title, self.small):
            self.append(child)

    def show(self, path: str | None, title: str, small: str) -> None:
        self.picture.show_path(path)
        self.title.set_label(title)
        self.small.set_label(small)
        self.small.set_visible(bool(small))


def tile(path: str | None, title: str, small: str,
         pressed: Callable[[], object], kind: str | None = None) -> Gtk.Button:
    """A small picture to press."""
    body = TileBody(kind)
    body.show(path, title, small)
    btn = Gtk.Button(child=body, valign=Gtk.Align.START)
    btn.add_css_class('flat')
    btn.add_css_class('stone-card')
    btn.set_cursor_from_name('pointer')
    btn.update_property([Gtk.AccessibleProperty.LABEL],
                        [', '.join(filter(None, (title, small)))])
    btn.connect('clicked', lambda _b: pressed())
    return btn


def tiles(children: list[Gtk.Button]) -> Gtk.Box:
    box = Gtk.Box()
    box.set_layout_manager(TileLayout())
    for child in children:
        box.append(child)
    return box


# ── Contents ────────────────────────────────────────────────────────────────

class _Entry(GObject.Object):
    def __init__(self, item: imagery_bridge.ImageryItem) -> None:
        super().__init__()
        self.item = item


def _kind(item: imagery_bridge.ImageryItem) -> str:
    return 'cartography' if item['kind'] == 'map' else item['tradition']


def artists(items: list[imagery_bridge.ImageryItem]) -> list[str]:
    """The artists to choose from. 'After Jan Luyken' and 'Circle of
    Rembrandt' are found under the name they hold."""
    names = {it['artist'] for it in items
             if it['artist'] and it['artist'] != 'Unknown artist'}
    return sorted(a for a in names
                  if not any(b != a and b in a for b in names))


class ContentsPage(Gtk.Box):
    """Every picture and map in the Bible's order, by book, kind or artist."""
    __gtype_name__ = 'ImageryContentsPage'

    def __init__(self, chosen: Callable[[imagery_bridge.ImageryItem], object]
                 ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._items = imagery_bridge.catalog()
        self._books = list(dict.fromkeys(it['book'] for it in self._items))
        kinds = {_kind(it) for it in self._items}
        self._kinds = [k for k in TRADITION_LABEL if k in kinds]
        self._artists = artists(self._items)

        self._book_drop = self._drop(
            _('All books'), [book_label(b) for b in self._books], _('Book'))
        self._kind_drop = self._drop(
            _('All kinds'), [_(TRADITION_LABEL[k]) for k in self._kinds], _('Kind'))
        self._artist_drop = self._drop(
            _('All artists'), self._artists, _('Artist'))
        bar = Gtk.Box(spacing=8, homogeneous=True)
        bar.add_css_class('imagery-filters')
        for drop in (self._book_drop, self._kind_drop, self._artist_drop):
            bar.append(drop)
        self.append(bar)
        self._count = Gtk.Label(xalign=0)
        self._count.add_css_class('stone-small')
        self._count.add_css_class('imagery-count')
        self.append(self._count)

        self._store = Gio.ListStore(item_type=_Entry)
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._setup)
        factory.connect('bind', self._bind)
        factory.connect('unbind',
                        lambda _f, li: li.get_child().picture.show_path(None))
        self._grid = Gtk.GridView(
            model=Gtk.NoSelection(model=self._store), factory=factory,
            max_columns=8, single_click_activate=True)
        self._grid.add_css_class('imagery-grid')
        self._grid.connect(
            'activate',
            lambda _g, at: chosen(self._store.get_item(at).item))
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    child=self._grid)
        follow(scroll)
        self._pages = Gtk.Stack(vexpand=True)
        self._pages.add_named(scroll, 'grid')
        self._pages.add_named(compact_empty_state(
            'scriptura-image-x-generic-symbolic', _('No pictures found'),
            _('Try another book, kind or artist.')), 'none')
        self.append(self._pages)
        self._apply()

    def _drop(self, every: str, names: list[str], label: str) -> Gtk.DropDown:
        drop = Gtk.DropDown(
            model=Gtk.StringList.new([every, *names]), enable_search=True,
            expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, 'string'))

        def factory(**look: object) -> Gtk.SignalListItemFactory:
            made = Gtk.SignalListItemFactory()
            made.connect('setup', lambda _f, li: li.set_child(
                Gtk.Label(xalign=0, **look)))
            made.connect('bind', lambda _f, li: li.get_child().set_label(
                li.get_item().get_string()))
            return made

        # The button gives up letters; the list spells names out.
        drop.set_factory(factory(ellipsize=Pango.EllipsizeMode.END))
        drop.set_list_factory(factory())
        drop.update_property([Gtk.AccessibleProperty.LABEL], [label])
        drop.connect('notify::selected', lambda *_a: self._apply())
        return drop

    def _setup(self, _factory: object, li: Gtk.ListItem) -> None:
        body = TileBody()
        # Two to a row still fit the narrowest pane.
        body.set_size_request(TILE_W - 20, -1)
        body.set_cursor_from_name('pointer')
        li.set_child(body)

    def _bind(self, _factory: object, li: Gtk.ListItem) -> None:
        it = li.get_item().item
        where = reference(it)
        li.get_child().show(it['path'], it['title'], where)
        li.set_accessible_label(f"{it['title']}, {where}")

    def _apply(self) -> None:
        book, kind, artist = (
            names[at - 1] if at else None for names, at in (
                (self._books, self._book_drop.get_selected()),
                (self._kinds, self._kind_drop.get_selected()),
                (self._artists, self._artist_drop.get_selected())))
        shown = [it for it in self._items
                 if (book is None or it['book'] == book)
                 and (kind is None or _kind(it) == kind)
                 and (artist is None or artist in (it['artist'] or ''))]
        self._store.splice(0, self._store.get_n_items(), [_Entry(it) for it in shown])
        self._count.set_label(ngettext('{n} picture', '{n} pictures', len(shown))
                              .format(n=len(shown)))
        self._pages.set_visible_child_name('grid' if shown else 'none')
        if shown:
            self._grid.scroll_to(0, Gtk.ListScrollFlags.NONE, None)

    def go_to(self, book: str, chapter: int) -> None:
        """Bring the pictures of a chapter into view, where any are shown."""
        for at in range(self._store.get_n_items()):
            it = self._store.get_item(at).item
            if it['book'] == book and it['until'] // 1_000_000 >= chapter:
                self._grid.scroll_to(at, Gtk.ListScrollFlags.FOCUS, None)
                return


def reference(item: imagery_bridge.ImageryItem) -> str:
    return f"{book_label(item['book'])} {item['chapter']}:{item['verse']}"
