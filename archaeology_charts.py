"""archaeology_charts.py — Scripture in Stone's map and timeline.

Two windows over the gallery. The map shows where the objects were found: a
list of places, each with its objects, beside pins on a map in the page's own
colours. The timeline shows when they were made: a row for each chapter, each
object's name beside its dot. Both list what they cannot place.
"""

import math
import re

import cairo
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, Gdk, Graphene, Gtk, Pango, PangoCairo

import archaeology_bridge
from a11y import set_accessible_label
from archaeology_layout import YEARS, LaneLayout, disc, x_of
from gtk_utils import links_label
from i18n import _, ngettext, N_
from page_markup import curl_quotes

# ── the map ──────────────────────────────────────────────────────────────────

#: The bounds of the map as shown. The bundled one (tools/stone/build_map.py)
#: goes on south to 16°, to fill a window taller than the map's shape.
_BOUNDS = (11.0, 50.0, 24.0, 43.0)       # lon_min, lon_max, lat_min, lat_max
_SEAS = [
    (34.0, 18.5, N_('Mediterranean Sea')),
    (25.6, 35.7, N_('Red Sea')),
    (28.4, 48.6, N_('Persian Gulf')),
]
_REGIONS = [
    (27.2, 28.3, N_('EGYPT')),
    (27.0, 43.0, N_('ARABIA')),
    (39.3, 32.0, N_('ASIA  MINOR')),
    (39.6, 21.8, N_('GREECE')),
    (34.4, 41.3, N_('MESOPOTAMIA')),
]
#: The sites round Jerusalem lie too close for a name each.
_JUDEA = (31.2, 32.1, 34.8, 35.6)        # lat_min, lat_max, lon_min, lon_max
_NEAR_JERUSALEM = N_('Jerusalem and Judea')

#: By day and by night: the seas' names, the regions', a place's, the pins,
#: and the paper their edge and their halo are cut from.
_INKS = {
    False: {'sea': (0.32, 0.43, 0.48), 'region': (0.45, 0.41, 0.35),
            'name': (0.16, 0.14, 0.12), 'pin': (0.62, 0.36, 0.21),
            'paper': (0.949, 0.925, 0.878)},
    True: {'sea': (0.56, 0.67, 0.72), 'region': (0.66, 0.62, 0.55),
           'name': (0.94, 0.92, 0.88), 'pin': (0.86, 0.60, 0.43),
           'paper': (0.196, 0.184, 0.169)},
}


def project(lon, lat, w, h):
    lon0, lon1, lat0, lat1 = _BOUNDS
    return (lon - lon0) / (lon1 - lon0) * w, (lat1 - lat) / (lat1 - lat0) * h


class Place:
    """A find-place and its objects."""

    def __init__(self, name, lat, lon):
        self.name, self.lat, self.lon = name, lat, lon
        self.entries = []


def places(entries):
    """([places by name], [the objects with no one place])."""
    found: dict[str, Place] = {}
    rest = []
    for e in entries:
        if not e['site_key']:
            rest.append(e)
            continue
        found.setdefault(e['site_key'], Place(
            e['site'], e['lat'], e['lon'])).entries.append(e)
    return sorted(found.values(), key=lambda p: p.name.casefold()), rest


class MapArea(Gtk.DrawingArea):
    """The map: its pins, the names that fit, and the one that is lit."""

    HIT = 18.0

    def __init__(self, sites, on_pick):
        super().__init__(hexpand=True, vexpand=True)
        self._sites = sites
        self._on_pick = on_pick
        self._lit = None
        self._hover = None
        self._named = set()
        self._pins = []
        self._base = None
        self._base_key = None
        self.set_draw_func(self._draw)
        click = Gtk.GestureClick()
        click.connect('released', self._on_click)
        self.add_controller(click)
        hover = Gtk.EventControllerMotion()
        hover.connect('motion', lambda _c, x, y: self._set_hover(self.site_at(x, y)))
        hover.connect('leave', lambda _c: self._set_hover(None))
        self.add_controller(hover)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 200, 840, -1, -1
        height = round((for_size if for_size > 0 else 840) * 19 / 39)
        return min(height, 160), height, -1, -1

    def light(self, site):
        self._lit = site
        self.queue_draw()

    def _set_hover(self, site):
        if site is not self._hover:
            self._hover = site
            self.set_cursor_from_name('pointer' if site is not None else None)
            self.queue_draw()

    def site_at(self, x, y):
        near = min(self._pins, default=None,
                   key=lambda p: math.hypot(p[0] - x, p[1] - y))
        if near is None or math.hypot(near[0] - x, near[1] - y) > self.HIT:
            return None
        return near[2]

    def _on_click(self, _gesture, _n, x, y):
        site = self.site_at(x, y)
        if site is not None:
            self._on_pick(site)

    # ── drawing ──────────────────────────────────────────────────────────
    def _layout(self, text, pt, *, serif=False, italic=False, bold=False,
                spaced=False):
        font = Pango.FontDescription()
        if serif:
            font.set_family('Newsreader, Noto Serif, serif')
        font.set_size(round(pt * Pango.SCALE))
        if italic:
            font.set_style(Pango.Style.ITALIC)
        if bold:
            font.set_weight(Pango.Weight.SEMIBOLD)
        layout = self.create_pango_layout(text)
        layout.set_font_description(font)
        if spaced:
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_letter_spacing_new(2 * Pango.SCALE))
            layout.set_attributes(attrs)
        return layout

    @staticmethod
    def _inside(x, w, width):
        """`x` moved so that `w` of text stays on the map."""
        return max(6, min(x, width - w - 6))

    @staticmethod
    def _halo(cr, layout, x, y, ink, paper):
        """Words with a little paper round them, so a coast does not cross
        them."""
        cr.move_to(x, y)
        PangoCairo.layout_path(cr, layout)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(3)
        cr.set_source_rgba(*paper, 0.85)
        cr.stroke()
        cr.move_to(x, y)
        cr.set_source_rgb(*ink)
        PangoCairo.show_layout(cr, layout)

    @staticmethod
    def _meets(box, others):
        x0, y0, x1, y1 = box
        return any(x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1
                   for b in others)

    def _names(self, w, h, taken):
        """[(layout, x, y)] for the places' names: the group round Jerusalem
        first, then the rest, most objects first, each where it is clear of
        the boxes already `taken` by the pins and by other names."""
        lat0, lat1, lon0, lon1 = _JUDEA
        group = [(x, y) for x, y, s in self._pins
                 if lat0 <= s.lat <= lat1 and lon0 <= s.lon <= lon1]
        out = []

        def clear(box):
            x0, y0, x1, y1 = box
            return (x0 >= 4 and y0 >= 4 and x1 <= w - 4 and y1 <= h - 4
                    and not self._meets((x0 - 3, y0, x1 + 3, y1), taken))

        self._named = set()

        def put(layout, x, y, tw, th):
            taken.append((x, y, x + tw, y + th))
            out.append((layout, x, y))

        if group:
            layout = self._layout(_(_NEAR_JERUSALEM), 9.5, bold=True)
            tw, th = layout.get_pixel_size()
            put(layout, min(x for x, _y in group) - 12 - tw,
                sum(y for _x, y in group) / len(group) - th / 2, tw, th)
        rest = [p for p in self._pins if (p[0], p[1]) not in group]
        for x, y, site in sorted(rest, key=lambda p: -len(p[2].entries)):
            layout = self._layout(site.name, 9.5)
            tw, th = layout.get_pixel_size()
            for lx, ly in ((x + 9, y - th / 2), (x - 9 - tw, y - th / 2),
                           (x - tw / 2, y - 8 - th), (x - tw / 2, y + 8),
                           (x + 7, y - 6 - th), (x + 7, y + 6),
                           (x - 7 - tw, y - 6 - th), (x - 7 - tw, y + 6)):
                if clear((lx, ly, lx + tw, ly + th)):
                    put(layout, lx, ly, tw, th)
                    self._named.add(id(site))
                    break
        return out

    def _draw_base(self, w, h, room, dark, factor):
        """What does not change as the pointer moves, drawn once a size."""
        key = (w, h, room, dark, factor)
        if self._base_key == key:
            return self._base
        inks = _INKS[dark]
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, w * factor, room * factor)
        surface.set_device_scale(factor, factor)
        cr = cairo.Context(surface)
        plate = cairo.ImageSurface.create_from_png(archaeology_bridge.map_path(dark))
        cr.save()
        cr.scale(w / plate.get_width(), w / plate.get_width())
        cr.set_source_surface(plate, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BEST)
        cr.paint()
        cr.restore()
        self._pins = [(*project(s.lon, s.lat, w, h), s) for s in self._sites]
        taken = [(x - 6, y - 6, x + 6, y + 6) for x, y, _s in self._pins]
        for spots, ink, style in ((_SEAS, 'sea', {'italic': True}),
                                  (_REGIONS, 'region', {'spaced': True})):
            for lat, lon, text in spots:
                layout = self._layout(_(text), 11, serif=True, **style)
                tw, th = layout.get_pixel_size()
                x, y = project(lon, lat, w, h)
                x, y = self._inside(x - tw / 2, tw, w), y - th / 2
                if self._meets((x, y, x + tw, y + th), taken):
                    continue
                taken.append((x, y, x + tw, y + th))
                cr.set_source_rgb(*inks[ink])
                cr.move_to(x, y)
                PangoCairo.show_layout(cr, layout)
        for layout, x, y in self._names(w, room, taken):
            self._halo(cr, layout, x, y, inks['name'], inks['paper'])
        for x, y, _site in self._pins:
            self._pin(cr, x, y, 3.5, inks)
        self._base, self._base_key = surface, key
        return surface

    @staticmethod
    def _pin(cr, x, y, r, inks):
        cr.arc(x, y, r + 1.5, 0, 2 * math.pi)
        cr.set_source_rgb(*inks['paper'])
        cr.fill()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgb(*inks['pin'])
        cr.fill()

    def _draw(self, _area, cr, width, height):
        # The map keeps its shape; where there is room below, it goes on.
        w = min(width, round(height * 39 / 19))
        h = round(w * 19 / 39)
        room = min(height, round(w * 27 / 39))
        if w <= 0 or h <= 0:
            return
        dark = Adw.StyleManager.get_default().get_dark()
        inks = _INKS[dark]
        cr.set_source_surface(
            self._draw_base(w, h, room, dark, self.get_scale_factor()), 0, 0)
        cr.paint()
        for site in {id(s): s for s in (self._lit, self._hover) if s}.values():
            x, y = project(site.lon, site.lat, w, h)
            if site is self._lit:
                cr.arc(x, y, 11, 0, 2 * math.pi)
                cr.set_source_rgba(*inks['pin'], 0.28)
                cr.fill()
            self._pin(cr, x, y, 5.5, inks)
            if id(site) not in self._named:
                self._tag(cr, site, x, y, w, inks)

    def _tag(self, cr, site, x, y, w, inks):
        """A lit place's name on a slip of paper over its pin, where the map
        had no room for it."""
        layout = self._layout(site.name, 10.5, bold=True)
        tw, th = layout.get_pixel_size()
        left = self._inside(x - tw / 2 - 10, tw + 20, w)
        top = y - th - 20 if y > th + 28 else y + 13
        cr.new_sub_path()
        r = 6
        for cx, cy, a in ((left + tw + 20 - r, top + r, -90),
                          (left + tw + 20 - r, top + th + 8 - r, 0),
                          (left + r, top + th + 8 - r, 90), (left + r, top + r, 180)):
            cr.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
        cr.close_path()
        cr.set_source_rgb(*inks['paper'])
        cr.fill_preserve()
        cr.set_source_rgba(*inks['region'], 0.6)
        cr.set_line_width(1)
        cr.stroke()
        cr.move_to(left + 10, top + 4)
        cr.set_source_rgb(*inks['name'])
        PangoCairo.show_layout(cr, layout)


def _dialog(title, width, height):
    dialog = Adw.Dialog(title=title, content_width=width, content_height=height)
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())
    dialog.set_child(view)
    return dialog, view


def _follow_dark(dialog, widget):
    """Draw `widget` again when the app turns light or dark."""
    manager = Adw.StyleManager.get_default()
    handler = manager.connect('notify::dark', lambda *_a: widget.queue_draw())
    dialog.connect('closed', lambda _d: manager.disconnect(handler))


def _object_button(entry, label, open_entry):
    """An object's name, that opens it."""
    btn = Gtk.Button(label=curl_quotes(label))
    btn.add_css_class('flat')
    btn.add_css_class('stone-name')
    btn.get_child().set_ellipsize(Pango.EllipsizeMode.END)
    btn.get_child().set_xalign(0)
    btn.connect('clicked', lambda _b: open_entry(entry['image']))
    return btn


class PlacesMap:
    """The map window: a list of places beside the map."""

    #: The list's width: its names', between these two.
    LIST = 300, 440

    def __init__(self, entries, here, on_open):
        """`here` is the object being read, or None; `on_open(image)` goes
        to one."""
        self._on_open = on_open
        sites, rest = places(entries)
        self.dialog, view = _dialog(_('Where they were found'), 1140, 458)
        self.area = MapArea(sites, self._from_map)
        self._rows: dict[int, Gtk.ToggleButton] = {}
        self._lit = None

        column = self._column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        column.add_css_class('stone-places')
        for site in sites:
            column.append(self._place_row(site))
        if rest:
            head = Gtk.Label(label=_('Found in many places, or not recorded'),
                             xalign=0, wrap=True)
            head.set_css_classes(['stone-small', 'stone-place-rest'])
            column.append(head)
            for entry in rest:
                column.append(_object_button(entry, entry['title'], self._open))
        self._scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=column,
            propagate_natural_width=True, max_content_width=self.LIST[1])
        self._scroll.set_size_request(self.LIST[0], -1)

        self.box = Gtk.Box()
        self.box.append(self._scroll)
        self.box.append(self.area)
        view.set_content(self.box)
        # On a narrow window the map goes above its list.
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 760px'))
        narrow.add_setter(self.dialog, 'content-height', 720)
        narrow.connect('apply', self._stack, True)
        narrow.connect('unapply', self._stack, False)
        self.dialog.add_breakpoint(narrow)
        _follow_dark(self.dialog, self.area)

        site = next((s for s in sites if here is not None and here in s.entries), None)
        if site is not None:
            self._light(site)
            self.dialog.set_focus(self._rows[id(site)])
            self._column.connect('map', lambda _w: self._bring_up(site))

    def _stack(self, _breakpoint, on):
        self.box.set_orientation(Gtk.Orientation.VERTICAL if on
                                 else Gtk.Orientation.HORIZONTAL)
        self.box.reorder_child_after(*(
            (self._scroll, self.area) if on else (self.area, self._scroll)))
        self.area.set_vexpand(not on)
        self._scroll.set_size_request(-1 if on else self.LIST[0], -1)

    def _place_row(self, site):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('stone-place')
        btn = Gtk.ToggleButton(label=site.name)
        btn.add_css_class('flat')
        btn.add_css_class('stone-place-name')
        btn.get_child().set_xalign(0)
        btn.get_child().set_ellipsize(Pango.EllipsizeMode.END)
        set_accessible_label(btn, site.name + ', ' + ngettext(
            '{n} object', '{n} objects', len(site.entries)).format(
                n=len(site.entries)))
        btn.connect('clicked', lambda _b: self._light(site))
        self._rows[id(site)] = btn
        box.append(btn)
        for entry in site.entries:
            box.append(_object_button(entry, entry['title'], self._open))
        return box

    def _light(self, site):
        if self._lit is not None:
            self._rows[id(self._lit)].set_active(False)
        self._lit = site
        self._rows[id(site)].set_active(True)
        self.area.light(site)

    def _from_map(self, site):
        """A pin was pressed: light it, and bring its place into the list."""
        self._light(site)
        self._rows[id(site)].grab_focus()
        self._bring_up(site)

    def _bring_up(self, site):
        """Scroll the list so that a place and its objects head it, once the
        list has been laid out and the focus has moved it."""
        def step(_widget, _clock):
            ok, rect = self._rows[id(site)].compute_bounds(self._column)
            if ok and rect.get_height() > 0:
                self._scroll.get_vadjustment().set_value(rect.get_y() - 8)
                return False
            return True
        self._column.add_tick_callback(step)

    def _open(self, image):
        self.dialog.close()
        self._on_open(image)


# ── the timeline ─────────────────────────────────────────────────────────────

_CENTURY = re.compile(r'(\d+)\s*(?:st|nd|rd|th)?\s*c(?:entury|\.)')
_NUMBER = re.compile(r'\d+')


def parse_year(date):
    """A year to stand for a date as curated ('9th century BC' → -850,
    'c. AD 81' → 81), or None when it names none ('Roman era')."""
    s = date.lower()
    bc, ad = 'bc' in s, 'ad' in s
    m = _CENTURY.search(s)
    if m:
        year = (int(m.group(1)) - 1) * 100 + 50      # the century's middle
    else:
        m = _NUMBER.search(s)
        if not m:
            return None
        year = int(m.group())
    if bc and ad:
        return 0                                     # spans the turn of the era
    return -year if bc else year if ad else None


def year_label(year):
    # The era goes after the year in Russian and Spanish and before it in
    # English, which only a whole format string can say.
    if year < 0:
        return _('{year} BC').format(year=-year)
    return _('AD {year}').format(year=year or 1)


def _tint(widget, alpha):
    colour = widget.get_color()
    colour.alpha *= alpha
    return colour


class _Years(Gtk.Box):
    """A row over the lines of the centuries, with its objects' dots."""
    __gtype_name__ = 'StoneYears'

    def __init__(self, years=(), dates=False):
        super().__init__()
        self._dates = dates
        self._lanes = None if dates else LaneLayout(years)
        if self._lanes is not None:
            self.set_layout_manager(self._lanes)

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        line = Graphene.Rect()
        # A date every second century, or every fourth where they would touch.
        first, _h = self.create_pango_layout(year_label(-1400)).get_pixel_size()
        gap = 200 if x_of(200, w) - x_of(0, w) > first + 12 else 400
        for year in range(-1400, YEARS[1], 100):
            x = round(x_of(year, w))
            if not self._dates:
                snapshot.append_color(_tint(self, 0.10), line.init(x, 0, 1, h))
            elif (year + 1400) % gap == 0:
                layout = self.create_pango_layout(year_label(year))
                tw, th = layout.get_pixel_size()
                snapshot.save()
                snapshot.translate(Graphene.Point().init(
                    max(0, min(x - tw / 2, w - tw)), (h - th) / 2))
                snapshot.append_layout(layout, self.get_color())
                snapshot.restore()
        if self._lanes is not None:
            dark = Adw.StyleManager.get_default().get_dark()
            pin = Gdk.RGBA()
            pin.red, pin.green, pin.blue = _INKS[dark]['pin']
            pin.alpha = 1
            for x, y in self._lanes.dots:
                disc(snapshot, x, y, 4, pin)
        Gtk.Box.do_snapshot(self, snapshot)


class Timeline:
    """The timeline window."""

    def __init__(self, chapters, here, on_open):
        self._on_open = on_open
        self.dialog, view = _dialog(_('When they date from'), 1080, 680)
        #: Every object on the line, a chapter at a time, oldest first: the
        #: order the Left and Right keys step through.
        self.names = []
        off = []
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.add_css_class('stone-time')
        focus = None
        for chapter in chapters:
            dated = []
            for entry in chapter['entries']:
                year = parse_year(entry['date_key'])
                if year is None or not YEARS[0] <= year <= YEARS[1]:
                    off.append(entry)
                else:
                    dated.append((year, entry))
            dated.sort(key=lambda item: item[0])
            title = Gtk.Label(label=chapter['title'], xalign=0, wrap=True)
            title.add_css_class('stone-time-chapter')
            page.append(title)
            row = _Years([year for year, _e in dated])
            row.add_css_class('stone-time-row')
            for _year, entry in dated:
                btn = _object_button(entry, entry['short'], self._open)
                btn.set_tooltip_text(curl_quotes(entry['title']) + '\n' + entry['date'])
                set_accessible_label(btn, f"{entry['title']}, {entry['date']}")
                row.append(btn)
                self.names.append(btn)
                if here is entry:
                    btn.add_css_class('stone-here')
                    focus = btn
            page.append(row)
        if off:
            title = Gtk.Label(label=_('Not on this line'), xalign=0)
            title.add_css_class('stone-time-chapter')
            page.append(title)
            for entry in off:
                page.append(links_label(
                    [(entry['image'], entry['title'])], self._open,
                    css='stone-links stone-small', tail=', ' + entry['date']))
        keys = Gtk.EventControllerKey(
            propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        page.add_controller(keys)

        dates = _Years(dates=True)
        dates.add_css_class('stone-time-dates')
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vexpand=True, child=page)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(dates)
        box.append(scroll)
        view.set_content(box)
        if focus is not None:
            self.dialog.set_focus(focus)

    def _on_key(self, _c, key, _code, _state):
        step = {Gdk.KEY_Left: -1, Gdk.KEY_Right: 1}.get(key)
        at = next((i for i, b in enumerate(self.names) if b.has_focus()), None)
        if step is None or at is None or not 0 <= at + step < len(self.names):
            return False
        self.names[at + step].grab_focus()
        return True

    def _open(self, image):
        self.dialog.close()
        self._on_open(image)
