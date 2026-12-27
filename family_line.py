"""family_line.py — the Line: every English Bible on one track.

The first view of The Bible Family Tree, opened in a pane from the module
list like The Book of Generations. One row per Bible — name, year and
tradition on the left, its mark on the Line on the right, every track the
same width so the eye reads straight down. Pressing a row opens its Card.

Filters (decided 2026-09-24): availability, tradition (seven chips), era,
and a sort — by place on the Line (the default, grouped by zone), by year
(grouped by era) or by name.
"""

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, GLib, Gtk, Pango, PangoCairo

import bible_family
from a11y import set_accessible_label
from family_card import paint_track
from i18n import _, ngettext
from menu_rows import menu_page, menu_popover, menu_row, set_checked

#: The name column's width: the tracks start where it ends, in every row
#: and in the axis above them, and fill the rest of the column.
NAME_W = 300
ROW_SPACING = 16
#: The Line reads as a page, not a spreadsheet: past this it stays centred.
COLUMN_MAX = 860
#: Below this width the rows stack: name above, track below.
STACK_BELOW = 560
#: The track's inset at each end, in the rows and on the axis above them.
TRACK_PAD = 6.0


def line_group(spot):
    """Where a Bible at `spot` falls in the Line's order, as (order, kind):
    its zone, the described-only Bibles after the placed ones in each, and
    the Bibles with no place last."""
    if spot is None:
        return (99, 'none')
    zone = next(i for i, (bound, _n) in enumerate(bible_family.ZONES)
                if spot.value < bound)
    return (zone * 2 + (spot.kind == 'class'), 'zone')


def zone_name_spots(w, widths):
    """Where each zone's name starts on an axis `w` wide, or None where it
    cannot be set: centred over its stretch of the track, as the rows draw
    it; a name wider than its zone at either end of the track is set to that
    end instead ("Свободно" outruns the Free zone), and a name that would
    touch the one before it is left out rather than squeezed."""
    spots = []
    lo, last_end = 0.0, -1e9
    n = len(bible_family.ZONES)
    for i, ((bound, _name), tw) in enumerate(zip(bible_family.ZONES,
                                                 widths)):
        hi = min(bound, 1.0)
        x0 = TRACK_PAD + lo * (w - 2 * TRACK_PAD)
        x1 = TRACK_PAD + hi * (w - 2 * TRACK_PAD)
        x = (x0 + x1 - tw) / 2
        if tw > x1 - x0 - 6:
            x = (TRACK_PAD if i == 0 else w - TRACK_PAD - tw
                 if i == n - 1 else None)
        if x is not None and (x < last_end + 8 or x < 0 or x + tw > w):
            x = None
        spots.append(x)
        if x is not None:
            last_end = x + tw
        lo = hi
    return spots


def _zone_layouts(area, w, wrap):
    """The zones' names set for an axis `w` wide; `wrap` breaks a name wider
    than its zone into lines."""
    layouts = [area.create_pango_layout(_(name))
               for _b, name in bible_family.ZONES]
    if wrap:
        edges = [0.0, *(min(b, 1.0) for b, _n in bible_family.ZONES)]
        rooms = [(hi - lo) * (w - 2 * TRACK_PAD) - 8
                 for lo, hi in zip(edges, edges[1:])]
        # A last name wider than its zone ("Свободно") runs back into the one
        # before it, which then keeps clear of it.
        over = layouts[-1].get_pixel_size()[0] - rooms[-1]
        rooms[-2] -= 2 * max(0.0, over)
        for lay, room, (_b, name) in zip(layouts, rooms, bible_family.ZONES):
            lay.set_alignment(Pango.Alignment.CENTER)
            lay.set_text('\n'.join(wrap_words(
                _(name), room, lambda t: area.create_pango_layout(
                    t).get_pixel_size()[0])), -1)
    return layouts


def zone_names_height(area, w):
    """The height the wrapped names need: three lines in Spanish."""
    return max(lay.get_pixel_size()[1] for lay in _zone_layouts(area, w, True))


def paint_zone_names(area, cr, w, h, wrap=False):
    """The zones' names along an axis, at `zone_name_spots`; with `wrap`, in
    lines from the top."""
    color = area.get_color()
    cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    layouts = _zone_layouts(area, w, wrap)
    widths = [lay.get_pixel_size()[0] for lay in layouts]
    for lay, x in zip(layouts, zone_name_spots(w, widths)):
        if x is not None:
            cr.move_to(x, 0 if wrap else (h - lay.get_pixel_size()[1]) / 2)
            PangoCairo.show_layout(cr, lay)


def wrap_words(text, width, measure):
    """`text` broken between words into lines no wider than `width` where a
    word allows; a '·' stays with the word before it."""
    words = text.replace(' · ', '\u00a0· ').split(' ')
    lines: list[str] = []
    for word in words:
        word = word.replace('\u00a0', ' ')
        if lines and measure(f'{lines[-1]} {word}') <= width:
            lines[-1] = f'{lines[-1]} {word}'
        else:
            lines.append(word)
    return lines


def _clamped(child):
    """`child` held to the Line's column, centred when the pane is wider."""
    clamp = Adw.Clamp(maximum_size=COLUMN_MAX, tightening_threshold=COLUMN_MAX)
    clamp.set_child(child)
    return clamp


class _Row(Gtk.ListBoxRow):
    """One Bible. Its facts are fixed; `installed` and `reading` follow the
    app's modules and are refreshed on every render."""

    def __init__(self, record):
        super().__init__()
        self.record = record
        self.spot = bible_family.place_of(record)
        self._line_group = line_group(self.spot)
        self._name_lower = record['name'].lower()
        self.chip = bible_family.tradition_chip(record)
        self.era = bible_family.era(record)
        self.installed = None
        self.reading = False

        self._box = Gtk.Box(spacing=ROW_SPACING)
        self._box.set_margin_start(14)
        self._box.set_margin_end(14)
        self._box.set_margin_top(7)
        self._box.set_margin_bottom(7)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_size_request(NAME_W, -1)
        self._text = text
        # Both labels ask for almost no width, so the name column is exactly
        # NAME_W in every row and every track starts at the same x.
        name = bible_family.title(record)
        self._name = Gtk.Label(label=name, xalign=0)
        self._name.set_ellipsize(Pango.EllipsizeMode.END)
        self._name.set_max_width_chars(1)
        self._name.add_css_class('family-line-name')
        # Four names outrun the column; the whole name on hover. (A screen
        # reader hears it whole from the row's own label.)
        if self._name.create_pango_layout(
                name).get_pixel_size()[0] > NAME_W:
            self._name.set_tooltip_text(name)
        text.append(self._name)
        self._meta = Gtk.Label(xalign=0)
        self._meta.set_ellipsize(Pango.EllipsizeMode.END)
        self._meta.set_max_width_chars(1)
        self._meta.add_css_class('family-line-meta')
        text.append(self._meta)
        self._box.append(text)

        if self.spot is not None:
            self._track = Gtk.DrawingArea(hexpand=True)
            self._track.set_content_width(160)
            self._track.set_content_height(18)
            self._track.set_valign(Gtk.Align.CENTER)
            spot = self.spot
            self._track.set_draw_func(lambda a, cr, w, h: paint_track(
                cr, w, h, spot, a.get_color(), pad=TRACK_PAD, r=4.0))
            self._box.append(self._track)
        else:
            # Said, not left blank: sorted by name or year, a Bible with no
            # place had an empty gap where its track should be.
            self._track = Gtk.Label(
                label=_('Before the Line') if record['year'] < 1611
                else _('Not placed'), xalign=0, hexpand=True)
            self._track.add_css_class('family-line-meta')
            self._track.set_margin_start(int(TRACK_PAD))
            self._box.append(self._track)
        self.set_child(self._box)

    def refresh(self, installed, reading):
        self.installed = installed
        self.reading = reading
        tradition = _(bible_family.TRADITIONS.get(
            self.record.get('tradition'), ''))
        # The year it is plotted at; its full dates are on the Card. A long
        # date line ("2016 (as Berean Study Bible) · 2022 (renamed) · …")
        # crowded the row and pushed "Installed" out of sight.
        parts = [bible_family.year_beside(self.record), tradition]
        if reading:
            parts.append(_('You are reading this'))
        elif installed:
            parts.append(_('Installed'))
        self._meta.set_label(' · '.join(p for p in parts if p))
        self._name.remove_css_class('accent')
        if reading:
            self._name.add_css_class('accent')
        self.update_property([Gtk.AccessibleProperty.LABEL],
                             [self._sentence(tradition)])

    def _sentence(self, tradition):
        """What a screen reader says for the row: the facts, where it lands
        and whether you have it."""
        from family_card import place_sentences
        where = ' '.join(place_sentences(self.record))
        have = (_('You are reading this.') if self.reading
                else _('Installed.') if self.installed
                else _('Not installed.'))
        return '{}, {}, {}. {} {}'.format(
            bible_family.title(self.record), self.record['year'], tradition,
            where, have)

    def set_stacked(self, stacked):
        self._box.set_orientation(Gtk.Orientation.VERTICAL if stacked
                                  else Gtk.Orientation.HORIZONTAL)
        self._box.set_spacing(4 if stacked else ROW_SPACING)
        self._text.set_size_request(-1 if stacked else NAME_W, -1)

    # ── ordering ──────────────────────────────────────────────────────────

    def group(self, sort):
        """The header group this row sits in under `sort`, as (order, key)."""
        if sort == 'year':
            return (self.era, 'era')
        if sort == 'name':
            return (0, '')
        return self._line_group

    def sort_key(self, sort):
        if sort == 'year':
            return (self.record['year'], self._name_lower)
        if sort == 'name':
            return (self._name_lower,)
        value = self.spot.value if self.spot is not None else 0.0
        return (self._line_group[0], value, self._name_lower)


class _Menu(Gtk.Box):
    """One filter as a quiet button that opens its choices. At rest it
    names the filter ("All traditions"); once narrowed it names the choice
    and grows a × that puts the filter back. `choices` is [(key, label)],
    the first being the unfiltered one; `on_pick(key)` runs on a choice."""

    def __init__(self, name, choices, on_pick, clear_words='', shown=None,
                 tint=True):
        """`name` is what the filter is ("Tradition"), for screen readers,
        which would otherwise hear only "Catholic". `shown` formats the
        visible label from the choice (the sort's "Sort: {choice}").
        `tint`: whether a choice past the first shows as narrowed; a sort
        hides nothing, so it never does."""
        super().__init__()
        self.add_css_class('linked')
        self.add_css_class('family-filter')
        self._name = name
        self._choices = choices
        self._on_pick = on_pick
        self._shown = shown or '{choice}'
        self._tint = tint
        self._key = choices[0][0]

        self._button = Gtk.MenuButton()
        self._button.add_css_class('flat')
        self._label = Gtk.Label()
        inner = Gtk.Box(spacing=4)
        inner.append(self._label)
        inner.append(Gtk.Image.new_from_icon_name('scriptura-pan-down-symbolic'))
        self._button.set_child(inner)
        pop = menu_popover()
        items = menu_page()
        self._checks = {}
        for key, label in choices:
            check = menu_row(None, label, checked=key == self._key, radio=True)
            check.connect('clicked', lambda _b, k=key: self.pick(k))
            self._checks[key] = check
            items.append(check)
        pop.set_child(items)
        # The keyboard starts on the choice in force.
        pop.connect('show', lambda _p: self._checks[self._key].grab_focus())
        self._pop = pop
        self._button.set_popover(pop)
        self.append(self._button)

        self._clear = Gtk.Button(icon_name='scriptura-window-close-symbolic')
        self._clear.add_css_class('flat')
        self._clear.set_tooltip_text(clear_words)
        set_accessible_label(self._clear, clear_words)
        self._clear.connect('clicked', self._on_clear)
        self._clear.set_visible(False)
        self._clearable = bool(clear_words)
        self.append(self._clear)
        self._show()

    @property
    def key(self):
        return self._key

    def pick(self, key):
        """Choose `key`, as a click on it does."""
        self._pop.popdown()
        if key == self._key:
            return
        set_checked(self._checks[self._key], False)
        set_checked(self._checks[key], True)
        self._key = key
        self._show()
        self._on_pick(key)

    def clear(self):
        """Back to the first, unfiltered choice."""
        self.pick(self._choices[0][0])

    def _on_clear(self, _button):
        # The × hides itself once the filter is clear; the keyboard goes
        # back to the menu rather than vanishing with it.
        self.clear()
        self._button.grab_focus()

    def _show(self):
        label = dict(self._choices)[self._key]
        self._label.set_label(self._shown.format(choice=label))
        narrowed = self._key != self._choices[0][0]
        self._clear.set_visible(self._clearable and narrowed)
        if narrowed and self._tint:
            self.add_css_class('narrowed')
        else:
            self.remove_css_class('narrowed')
        set_accessible_label(self._button, _('{filter}: {choice}').format(
            filter=self._name, choice=label))


class FamilyLine:
    """The pane subsystem for The Bible Family Tree's Line."""

    def __init__(self, pane=None):
        self._pane = pane
        self._rows: list[_Row] = []
        self._availability = 'all'
        self._tradition = ''
        self._era = -1
        self._query = ''
        self._query_words: list[str] = []
        self._sort = 'place'
        self._stacked = False
        self._counts: dict = {}
        self._scrolled_for = None
        self._scroll_idle = 0
        self._show_idle = 0
        self._show_handler = 0
        self._hc_handler = 0
        self._build()

    @property
    def widget(self):
        return self._root

    # ── construction ─────────────────────────────────────────────────────

    def _build(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        bar = Gtk.Box(spacing=8)
        bar.set_margin_start(14)
        bar.set_margin_end(14)
        bar.set_margin_top(8)
        bar.set_margin_bottom(4)
        filters = Adw.WrapBox(child_spacing=6, line_spacing=4, hexpand=True)
        # Find a Bible by name, abbreviation, makers or year: the rows are too
        # many to scan for one.
        self._search = Gtk.SearchEntry(placeholder_text=_('Find a Bible'))
        self._search.set_width_chars(12)
        set_accessible_label(self._search, _('Find a Bible'))
        self._search.connect('search-changed', self._on_search)
        self._search.connect('stop-search', lambda e: e.set_text(''))
        filters.append(self._search)
        self._avail_menu = _Menu(
            _('Availability'),
            [('all', _('All Bibles')), ('installed', _('Installed')),
             ('can', _('Can install'))], self._set_availability,
            clear_words=_('Show every Bible again'))
        self._trad_menu = _Menu(
            _('Tradition'),
            [('', _('All traditions'))]
            + [(k, _(t)) for k, t in bible_family.TRADITION_CHIPS],
            self._set_tradition,
            clear_words=_('Show every tradition again'))
        self._era_menu = _Menu(
            _('Era'),
            [(-1, _('All eras'))]
            + [(i, _(label)) for i, (_lo, _hi, label)
               in enumerate(bible_family.ERAS)], self._set_era,
            clear_words=_('Show every era again'))
        for m in (self._avail_menu, self._trad_menu, self._era_menu):
            filters.append(m)
        bar.append(filters)
        self._bar = bar
        self._filters = filters
        self._sort_menu = _Menu(
            _('Sort'),
            [('place', _('Place on the Line')), ('year', _('Year')),
             ('name', _('Name'))], self._set_sort,
            shown=_('Sort: {choice}'), tint=False)
        self._sort_menu.set_valign(Gtk.Align.START)
        bar.append(self._sort_menu)
        box.append(_clamped(bar))

        # The axis over the tracks: the ends of the Line, lined up with the
        # track column so the eye reads straight down.
        self._axis = Gtk.Box(spacing=ROW_SPACING)
        self._axis.add_css_class('family-line-axis')
        self._axis.set_margin_start(14)
        self._axis.set_margin_end(14)
        spacer = Gtk.Box()
        spacer.set_size_request(NAME_W, -1)
        self._axis_spacer = spacer
        self._axis.append(spacer)
        # The four zones named over their stretch of the track, between the
        # ticks: with only its two ends named, the ticks meant nothing to a
        # reader sorting by name or year, where no zone headings come.
        zones = Gtk.DrawingArea(hexpand=True)
        zones.set_content_height(16)
        zones.set_draw_func(paint_zone_names)
        self._axis.append(zones)
        self._axis_clamp = _clamped(self._axis)
        box.append(self._axis_clamp)

        self._list = Gtk.ListBox()
        self._list.add_css_class('family-line-list')
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.set_filter_func(self._filter)
        self._list.set_sort_func(self._compare_rows)
        self._list.set_header_func(self._header)
        self._list.connect('row-activated', self._on_row_activated)
        set_accessible_label(self._list, _('English Bibles on the Line'))
        self._empty = Gtk.Label(label=_('No Bible matches these filters.'))
        self._empty.add_css_class('dim-label')
        self._empty.set_margin_top(24)
        self._list.set_placeholder(self._empty)

        self._scroll = Gtk.ScrolledWindow(vexpand=True)
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_child(_clamped(self._list))
        box.append(self._scroll)

        # Narrow panes stack each row: the track under the name, full width.
        self._root = Adw.BreakpointBin()
        self._root.set_size_request(280, 200)
        self._root.set_child(box)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {STACK_BELOW}sp'))
        narrow.connect('apply', lambda _b: self._set_stacked(True))
        narrow.connect('unapply', lambda _b: self._set_stacked(False))
        self._root.add_breakpoint(narrow)
        self._root.connect('realize', self._on_realize)
        self._root.connect('unmap', self._on_unmap)
        self._root.connect('unrealize', self._on_unrealize)

    def _on_realize(self, _w):
        if not self._hc_handler:
            self._hc_handler = Adw.StyleManager.get_default().connect(
                'notify::high-contrast', self._on_high_contrast)

    def _on_unmap(self, _w):
        if self._scroll_idle:
            GLib.source_remove(self._scroll_idle)
            self._scroll_idle = 0
        if self._show_idle:
            GLib.source_remove(self._show_idle)
            self._show_idle = 0
        if self._show_handler:
            self._scroll.get_vadjustment().disconnect(self._show_handler)
            self._show_handler = 0

    def _on_unrealize(self, _w):
        self._on_unmap(_w)
        if self._hc_handler:
            Adw.StyleManager.get_default().disconnect(self._hc_handler)
            self._hc_handler = 0

    def _on_high_contrast(self, *_a):
        for row in self._rows:
            if row.spot is not None:
                row._track.queue_draw()

    def _compare_rows(self, a, b):
        ka = a.sort_key(self._sort)
        kb = b.sort_key(self._sort)
        return (ka > kb) - (ka < kb)

    def _ensure_rows(self):
        if self._rows:
            return
        for record in bible_family.translations():
            row = _Row(record)
            row.set_stacked(self._stacked)
            self._rows.append(row)
            self._list.append(row)

    # ── the pane's calls ─────────────────────────────────────────────────

    def render(self):
        """Refresh what is installed and read, then show the reading Bible."""
        self._ensure_rows()
        installed = bible_family.installed_map(self._installed_keys())
        reading = self._reading_module()
        reading_node = (bible_family.node_for_module(reading)
                        if reading is not None else None)
        target = None
        for row in self._rows:
            have = installed.get(row.record['id'])
            is_reading = reading_node is row.record
            row.refresh(have, is_reading)
            if is_reading:
                target = row
        self._refilter()
        # Scroll to it only when the Bible being read has changed. The pane
        # re-renders for other reasons too (a theme switch, a backup
        # restored), and each one threw the reader back to their own row.
        if target is not None and target is not self._scrolled_for:
            self._scrolled_for = target
            if self._scroll_idle:
                GLib.source_remove(self._scroll_idle)

            def _do_scroll(row=target):
                self._scroll_idle = 0
                self._scroll_to(row)
                return GLib.SOURCE_REMOVE

            self._scroll_idle = GLib.idle_add(_do_scroll)

    def reading_module(self):
        return self._reading_module()

    # ── state ────────────────────────────────────────────────────────────

    def _installed_keys(self):
        return list(getattr(self._pane, '_names', []) or [])

    def _reading_module(self):
        from family_tree import reading_module
        return reading_module(self._pane)

    def _on_search(self, entry):
        self._query = entry.get_text()
        self._query_words = bible_family.fold_query(self._query)
        self._refilter()

    def _set_availability(self, key):
        self._availability = key
        self._refilter()

    def _set_tradition(self, key):
        self._tradition = key
        self._refilter()

    def _set_era(self, key):
        self._era = key
        self._refilter()

    def _set_sort(self, key):
        self._sort = key
        self._list.invalidate_sort()
        self._refilter()

    def _set_stacked(self, stacked):
        # Narrow: the sort joins the filters' wrapping row, so they share
        # the width instead of each taking a line of its own beside it.
        # Wide: it stands apart at the right.
        sort = self._sort_menu
        if stacked and sort.get_parent() is self._bar:
            self._bar.remove(sort)
            self._filters.append(sort)
        elif not stacked and sort.get_parent() is self._filters:
            self._filters.remove(sort)
            self._bar.append(sort)
        self._stacked = stacked
        for row in self._rows:
            row.set_stacked(stacked)
        # Stacked, the tracks run the full width under their names, and the
        # axis with its zone names does too: hidden, the ticks meant nothing.
        self._axis_spacer.set_visible(not stacked)
        self._axis.set_spacing(0 if stacked else ROW_SPACING)

    # ── the list's functions ─────────────────────────────────────────────

    def _filter(self, row):
        if self._availability == 'installed' and row.installed is None:
            return False
        if self._availability == 'can' and (
                row.installed is not None
                or not row.record.get('installable')):
            return False
        if self._tradition and row.chip != self._tradition:
            return False
        if self._era >= 0 and row.era != self._era:
            return False
        if self._query_words and not bible_family.matches_words(
                row.record, self._query_words):
            return False
        return True

    def _refilter(self):
        # Header counts follow the filters, so count before the list asks.
        # A zone's count holds every Bible in it, described-only ones too.
        self._counts = {}
        for row in self._rows:
            if self._filter(row):
                g = self._count_key(row)
                self._counts[g] = self._counts.get(g, 0) + 1
        self._list.invalidate_filter()
        self._list.invalidate_headers()

    def _count_key(self, row):
        order, kind = row.group(self._sort)
        return (order // 2, kind) if kind == 'zone' else (order, kind)

    def _header(self, row, before):
        group = row.group(self._sort)
        if before is not None and before.group(self._sort) == group:
            row.set_header(None)
            return
        order, kind = group
        n = self._counts.get(self._count_key(row), 0)
        if kind == 'zone':
            # A new zone gets its heading; the described-only Bibles in it
            # get a quiet line under it (under the heading too, when the
            # zone holds nothing else).
            zone = _(bible_family.ZONES[order // 2][1])
            new_zone = (before is None
                        or self._count_key(before) != self._count_key(row))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            if new_zone:
                head = Gtk.Label(label=ngettext(
                    '{zone} · {n} Bible', '{zone} · {n} Bibles', n).format(
                        zone=zone, n=n), xalign=0)
                head.add_css_class('family-line-head')
                box.append(head)
            if order % 2:
                sub = Gtk.Label(label=_('Described by their makers as '
                                        '“{zone}”').format(zone=zone), xalign=0)
                sub.add_css_class('family-line-subhead')
                box.append(sub)
            row.set_header(box)
            return
        if kind == 'era':
            text = ngettext('{era} · {n} Bible', '{era} · {n} Bibles',
                            n).format(era=_(bible_family.ERAS[order][2]), n=n)
            css = 'family-line-head'
        elif kind == 'none':
            text = ngettext('Not placed · {n} Bible', 'Not placed · {n} Bibles',
                            n).format(n=n)
            css = 'family-line-head'
        else:
            row.set_header(None)
            return
        label = Gtk.Label(label=text, xalign=0)
        label.add_css_class(css)
        row.set_header(label)

    def _scroll_to(self, row):
        ok, bounds = row.compute_bounds(self._list)
        if ok:
            adj = self._scroll.get_vadjustment()
            adj.set_value(max(0.0, bounds.get_y() - adj.get_page_size() / 3))

    def show_can_install(self):
        """Only the Bibles that can be installed: the Module Manager's
        'See all on the Line'."""
        if not self._rows:
            self.render()
        self._avail_menu.pick('can')
        self._scroll.get_vadjustment().set_value(0)

    def show_node(self, node_id):
        """Bring one Bible's row into view and give it the keyboard. Filters
        that hide it are cleared first: a row asked for by name must show."""
        if not self._rows:
            self.render()
        row = next((r for r in self._rows if r.record['id'] == node_id), None)
        if row is None:
            return
        if not self._filter(row):
            self._search.set_text('')
            for menu in (self._avail_menu, self._trad_menu, self._era_menu):
                menu.clear()
            self._query, self._query_words, self._availability = '', [], 'all'
            self._tradition, self._era = '', -1
            self._refilter()
        self._last_row = row
        row.grab_focus()
        vadj = self._scroll.get_vadjustment()
        if self._show_idle:
            GLib.source_remove(self._show_idle)
            self._show_idle = 0
        if self._show_handler:
            vadj.disconnect(self._show_handler)
            self._show_handler = 0

        def go():
            self._show_idle = 0
            self._scroll_to(row)
            return GLib.SOURCE_REMOVE

        if vadj.get_page_size() > 0:
            self._show_idle = GLib.idle_add(go)
            return

        def on_changed(_adj):
            # A pane just turned to the Family Tree has no page yet, and a
            # scroll before it has one clamps to the top.
            if vadj.get_page_size() > 0:
                if self._show_handler:
                    vadj.disconnect(self._show_handler)
                    self._show_handler = 0
                self._show_idle = GLib.idle_add(go)
        self._show_handler = vadj.connect('changed', on_changed)

    def focus_last(self):
        """Put the keyboard back on the row whose Card just closed."""
        row = getattr(self, '_last_row', None)
        if row is not None and row.get_mapped():
            row.grab_focus()

    def _on_row_activated(self, _list, row):
        self._last_row = row
        root = self._pane.get_root() if self._pane is not None else None
        if root is not None and hasattr(root, 'show_family_card'):
            root.show_family_card(row.record['id'], self._pane)
