"""hymnal_window.py — the Hymnal: find a hymn by name, then read it.

Two pages in one window. The first is a search field over the list of every
hymn, drawn thirty at a time ("Show 30 more" below), filtered as the reader
types by title or first line. The second is the hymn: its title and who
wrote it, the verses it rests on (chips that open the Bible), and the words
on the reader's own paper, in the reader's own serif, in two columns when
the window is wide enough to hold them side by side.

A hymn whose words are still under copyright carries its notice at the foot
of the page, as its terms require; every other hymn says it is public
domain and which book it is from.
"""

from __future__ import annotations

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Gdk', '4.0')
from gi.repository import Adw, Gdk, GLib, Gtk

import hymnal
from a11y import set_accessible_label
from gtk_utils import clear_children
from i18n import C_, _, book_label, ngettext

#: Rows drawn at a time.
PAGE = 30

#: The stand's sizes, in points: never smaller than sings comfortably from
#: a stand, never larger than reads from across a room.
MIN_PT, MAX_PT = 14.0, 30.0

#: At most this many columns: more and a stanza's lines get too short to
#: find the next one by eye.
MAX_COLUMNS = 4

# The page's measures, in pixels, as data/style.css sets them.
_SIDE = 40          # .hymn-page padding left and right
_TOP = 24           # .hymn-page padding top
_WORDS_TOP = 20     # .hymn-words margin-top
_BOTTOM = 16        # breathing room under the last line
_GAP = 48           # between columns
_STANZA_GAP = 18    # .hymn-stanza margin-bottom
_NUMBER_W = 30      # a stanza's number (.hymn-num min-width) and the space after it
_REFRAIN_INSET = 28 # .hymn-refrain margin-left


def plan(heights: list[float], widest: float, width: float,
         height: float) -> tuple[int, float, list[list[list[int]]]]:
    """How to set a hymn on the stand: (columns, size in points, pages), a
    page being its columns, a column its stanzas by index.

    `heights` is each stanza's height and `widest` its widest line, both in
    pixels per point of type (a stanza's gap below it is added apart). Each
    column count is tried with its stanzas shared out so the tallest column
    is as short as can be (stanzas read down one column, then the next, and
    are never split); its size is the largest at which every line fits its
    column unbroken and the tallest column fits the height. The largest size
    wins; within a point of it, the fewest columns. That is one page.

    A hymn that fits no way at MIN_PT is set at MIN_PT in the most columns
    that keep its lines whole, and turned in pages of whole stanzas.
    """
    n = len(heights)
    options = []
    for cols in range(1, min(MAX_COLUMNS, n) + 1):
        colw = (width - (cols - 1) * _GAP) / cols
        if colw <= 0:
            continue
        parts = _partition(heights, cols)
        by_width = colw / widest if widest else MAX_PT
        by_height = min((height - len(p) * _STANZA_GAP)
                        / max(1e-6, sum(heights[i] for i in p))
                        for p in parts)
        options.append((min(by_width, by_height, MAX_PT), by_width, cols, parts))
    if not options:
        return 1, MIN_PT, [[list(range(n))]]
    fits = [o for o in options if o[0] >= MIN_PT]
    if fits:
        top = max(o[0] for o in fits)
        size, _w, cols, parts = min((o for o in fits if o[0] >= top - 1.0),
                                    key=lambda o: o[2])
        return cols, size, [parts]
    whole = [o for o in options if o[1] >= MIN_PT] or options[:1]
    cols = max(o[2] for o in whole)
    return cols, MIN_PT, _pages(heights, cols, MIN_PT, height)


def _pages(heights: list[float], cols: int, size: float,
           height: float) -> list[list[list[int]]]:
    """Whole stanzas, in order, down each column and then onto the next
    page, as many as fit the height at `size`. A stanza taller than the
    page has one to itself (and scrolls)."""
    pages: list[list[list[int]]] = [[[]]]
    used = 0.0
    for i, h in enumerate(heights):
        tall = h * size + _STANZA_GAP
        if pages[-1][-1] and used + tall > height:
            if len(pages[-1]) < cols:
                pages[-1].append([])
            else:
                pages.append([[]])
            used = 0.0
        pages[-1][-1].append(i)
        used += tall
    return pages


def _labels(widget: Gtk.Widget):
    """Every label inside `widget`."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            yield child
        else:
            yield from _labels(child)
        child = child.get_next_sibling()


def _partition(heights: list[float], cols: int) -> list[list[int]]:
    """Share stanzas, in order, among `cols` columns so the tallest is as
    short as it can be."""
    n = len(heights)
    cost = list(heights)
    pre: list[float] = [0.0]
    for c in cost:
        pre.append(pre[-1] + c)
    INF = float('inf')
    best: list[list[float]] = [[INF] * (n + 1) for _ in range(cols + 1)]
    cut = [[0] * (n + 1) for _ in range(cols + 1)]
    best[0][0] = 0
    for k in range(1, cols + 1):
        for j in range(1, n + 1):
            for i in range(k - 1, j):
                v = max(best[k - 1][i], pre[j] - pre[i])
                # on a tie the later cut: the first column the longer
                if v <= best[k][j]:
                    best[k][j], cut[k][j] = v, i
    parts, j = [], n
    for k in range(cols, 0, -1):
        i = cut[k][j]
        parts.append(list(range(i, j)))
        j = i
    return [p for p in reversed(parts) if p]


#: Keys that turn to the next page and the one before: the keyboard's, and
#: what a page-turner pedal sends (most send Page Down / Page Up or the
#: arrows).
_NEXT_KEYS = frozenset({Gdk.KEY_space, Gdk.KEY_Page_Down, Gdk.KEY_Right,
                        Gdk.KEY_Down, Gdk.KEY_KP_Page_Down})
_PREV_KEYS = frozenset({Gdk.KEY_BackSpace, Gdk.KEY_Page_Up, Gdk.KEY_Left,
                        Gdk.KEY_Up, Gdk.KEY_KP_Page_Up})


class _Stand(Gtk.ScrolledWindow):
    """The hymn's scroller, which asks for a new fit when its size changes
    (after the layout pass: a fit changes what is inside it)."""

    def __init__(self, on_resize):
        super().__init__(vexpand=True)
        self._on_resize = on_resize
        self._size = (0, 0)

    def do_size_allocate(self, width, height, baseline):
        Gtk.ScrolledWindow.do_size_allocate(self, width, height, baseline)
        if (width, height) != self._size:
            self._size = (width, height)
            GLib.idle_add(self._resized)

    def _resized(self):
        self._on_resize()
        return GLib.SOURCE_REMOVE


class HymnalWindow(Adw.Window):
    def __init__(self, on_navigate, appearance=None, **kwargs):
        super().__init__(**kwargs)
        #: (book, chapter, verse) → the reader goes there.
        self._on_navigate = on_navigate
        #: A callable returning the reading pane's paper, ink and serif
        #: (BiblePane.reading_appearance), so a hymn reads like Scripture.
        self._appearance = appearance
        self._results: list[dict] = []
        self._shown = 0
        self._query = ''
        self._hymn: dict | None = None
        self._look: dict | None = None
        #: each stanza's height and the widest line, per point of type
        self._measured: tuple[list[float], float] | None = None
        #: the stand's last choice: columns, size, pages
        self._planned: tuple[int, float, list[list[list[int]]]] | None = None
        self._pages: list[list[list[int]]] = []
        self._page = 0
        self.set_title(_('Hymnal'))
        self.set_default_size(900, 760)

        self._css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect('close-request', self._on_close_request)

        self._toasts = Adw.ToastOverlay()
        self._nav = Adw.NavigationView()
        self._toasts.set_child(self._nav)
        self.set_content(self._toasts)
        self._nav.add(self._build_list_page())

        # Capture phase: a page-turner pedal's key must turn the page even
        # when a header button has focus (an arrow would move the focus).
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

        self._apply_appearance()
        # The paper follows the desktop between light and dark, as the
        # reader's does.
        self._dark_handler = Adw.StyleManager.get_default().connect(
            'notify::dark', lambda *_a: self._apply_appearance())
        self._refilter()

    # ── The list ─────────────────────────────────────────────────────────

    def _build_list_page(self) -> Adw.NavigationPage:
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text(_('Search by title or first line'))
        self._search.set_hexpand(True)
        # The list answers each keystroke: there are only a few thousand
        # titles, so there is nothing to wait for.
        self._search.set_search_delay(0)
        set_accessible_label(self._search, _('Search hymns'))
        self._search.connect('search-changed', self._on_search_changed)
        self._search.connect('activate', self._on_search_activate)
        self._search.connect('stop-search', self._on_stop_search)
        down = Gtk.EventControllerKey()
        down.connect('key-pressed', self._on_search_key)
        self._search.add_controller(down)

        self._count = Gtk.Label(xalign=0)
        self._count.add_css_class('hymnal-count')

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        head.add_css_class('hymnal-head')
        head.append(self._search)
        head.append(self._count)

        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.set_activate_on_single_click(True)
        self._list.add_css_class('hymnal-list')
        self._list.connect('row-activated', self._on_row_activated)
        set_accessible_label(self._list, _('Hymns'))

        self._empty = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._empty.add_css_class('hymnal-empty')
        self._empty.set_visible(False)

        self._more = Gtk.Button()
        self._more.add_css_class('pill')
        self._more.set_halign(Gtk.Align.CENTER)
        self._more.connect('clicked', lambda _b: self._show_more())
        self._shown_label = Gtk.Label()
        self._shown_label.add_css_class('hymnal-count')
        self._more_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._more_box.add_css_class('hymnal-more-box')
        self._more_box.append(self._more)
        self._more_box.append(self._shown_label)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self._list)
        body.append(self._empty)
        body.append(self._more_box)
        clamp = Adw.Clamp(maximum_size=680, tightening_threshold=520, child=body)
        self._scroller = Gtk.ScrolledWindow(vexpand=True, child=clamp)
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(Adw.Clamp(maximum_size=680, tightening_threshold=520, child=head))
        page.append(self._scroller)
        view.set_content(page)
        # Typing anywhere on the list page goes to the search.
        self._search.set_key_capture_widget(view)
        return Adw.NavigationPage(title=_('Hymnal'), tag='list', child=view)

    def _on_search_changed(self, entry):
        self._query = entry.get_text()
        self._refilter()

    def _refilter(self):
        self._results = hymnal.search(self._query)
        self._shown = 0
        clear_children(self._list)
        self._show_more()
        n = len(self._results)
        if hymnal.fold(self._query):
            self._count.set_label(ngettext('{n} hymn found', '{n} hymns found', n)
                                  .format(n=n))
        else:
            self._count.set_label(ngettext('{n} hymn', '{n} hymns', n).format(n=n))
        self._empty.set_visible(n == 0)
        if n == 0:
            self._empty.set_label(_('No hymn has “{query}” in its title or first line.')
                                  .format(query=self._query.strip()))
        self._scroller.get_vadjustment().set_value(0)

    def _show_more(self):
        start = self._shown
        # Asked from the button: focus goes on to the first new row, and
        # must be noted now, before the button can hide itself.
        from_button = self._more.has_focus()
        self._shown = min(len(self._results), start + PAGE)
        for h in self._results[start:self._shown]:
            self._list.append(self._row(h))
        left = len(self._results) - self._shown
        self._more_box.set_visible(left > 0)
        if left > 0:
            n = min(PAGE, left)
            self._more.set_label(ngettext('Show {n} more', 'Show {n} more', n).format(n=n))
            self._shown_label.set_label(_('Showing {shown} of {total}').format(
                shown=self._shown, total=len(self._results)))
        if start and from_button:
            row = self._list.get_row_at_index(start)
            if row is not None:
                row.grab_focus()

    def _row(self, h: dict) -> Gtk.ListBoxRow:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = Gtk.Label(xalign=0, wrap=True)
        title.set_markup(_marked(h['title'], self._query))
        title.add_css_class('hymnal-row-title')
        box.append(title)
        if h.get('first') and hymnal.fold(h['first']) != hymnal.fold(h['title']):
            first = Gtk.Label(xalign=0, wrap=True)
            first.set_markup(_marked(h['first'], self._query))
            first.add_css_class('hymnal-row-first')
            box.append(first)
        meta = Gtk.Label(label=_meta(h), xalign=0, wrap=True)
        meta.add_css_class('hymnal-row-meta')
        box.append(meta)
        row = Gtk.ListBoxRow(child=box)
        row.add_css_class('hymnal-row')
        row.hymn_id = h['id']
        return row

    def _on_row_activated(self, _list, row):
        h = hymnal.by_id(getattr(row, 'hymn_id', ''))
        if h is not None:
            self.open_hymn(h)

    def _on_search_activate(self, _entry):
        if self._results:
            self.open_hymn(self._results[0])

    def _on_stop_search(self, entry):
        if entry.get_text():
            entry.set_text('')
        else:
            self.close()

    def _on_search_key(self, _ctl, keyval, _code, _state):
        if keyval == Gdk.KEY_Down:
            row = self._list.get_row_at_index(0)
            if row is not None:
                row.grab_focus()
                return True
        return False

    # ── A hymn ───────────────────────────────────────────────────────────
    #
    # The page is a music stand, not a page to read down: a hymn is sung
    # from it with the hands busy, so the whole hymn should be in view at
    # once. Each time a hymn opens, and whenever the window changes size,
    # the words are measured and set in as many columns (one to four) and
    # at the largest size that shows every line unbroken with nothing to
    # scroll. Only a hymn too long for the window at the smallest size
    # scrolls. The verse chips and the rights line sit under the words, so
    # the words get the room.

    def open_hymn(self, h: dict) -> None:
        self._hymn = h
        self._apply_appearance()
        view = Adw.ToolbarView()
        bar = Adw.HeaderBar()
        self._title = Adw.WindowTitle(title=h['title'])
        bar.set_title_widget(self._title)
        # Pages, for a hymn too long for one screen: these buttons, or Space,
        # Page Down and the arrows, which a page-turner pedal sends.
        self._turns = Gtk.Box(spacing=0)
        self._turns.add_css_class('linked')
        self._prev = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._prev.set_tooltip_text(_('Previous page'))
        set_accessible_label(self._prev, _('Previous page'))
        self._prev.connect('clicked', lambda _b: self.turn(-1))
        self._next = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        self._next.set_tooltip_text(_('Next page'))
        set_accessible_label(self._next, _('Next page'))
        self._next.connect('clicked', lambda _b: self.turn(1))
        self._turns.append(self._prev)
        self._turns.append(self._next)
        self._turns.set_visible(False)
        bar.pack_end(self._turns)
        copy = Gtk.Button(icon_name='scriptura-edit-copy-symbolic')
        copy.set_tooltip_text(_('Copy the words'))
        set_accessible_label(copy, _('Copy the words'))
        copy.connect('clicked', lambda _b: self._copy(h))
        bar.pack_end(copy)
        view.add_top_bar(bar)

        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sheet.add_css_class('hymn-page')
        self._sheet_parts(sheet, h)
        self._stand = _Stand(self._fit)
        self._stand.set_child(sheet)
        self._stand.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._stand.add_css_class('hymn-sheet')
        view.set_content(self._stand)
        page = Adw.NavigationPage(title=h['title'], tag='hymn', child=view)
        if self._nav.get_visible_page() is not None and \
                self._nav.get_visible_page().get_tag() == 'hymn':
            self._nav.replace([self._nav.find_page('list'), page])
        else:
            self._nav.push(page)

    def _sheet_parts(self, sheet: Gtk.Box, h: dict) -> None:
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head.add_css_class('hymn-head')
        kicker = h.get('topic') or _(hymnal.BOOK_NAMES.get(h['book'], ''))
        if kicker:
            k = Gtk.Label(label=kicker.upper(), xalign=0, wrap=True)
            k.add_css_class('hymn-kicker')
            head.append(k)
        title = Gtk.Label(label=h['title'], xalign=0, wrap=True)
        title.add_css_class('hymn-title')
        head.append(title)
        if h.get('subject'):
            s = Gtk.Label(label=h['subject'], xalign=0, wrap=True)
            s.add_css_class('hymn-subject')
            head.append(s)
        b = Gtk.Label(label='  ·  '.join(_byline(h)), xalign=0, wrap=True)
        b.add_css_class('hymn-byline')
        head.append(b)
        sheet.append(head)
        self._head = head

        self._words = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=_GAP,
                              homogeneous=True)
        self._words.add_css_class('hymn-words')
        sheet.append(self._words)
        self._blocks = _stanza_blocks(h)
        self._measured = None
        self._planned = None
        self._pages = [[list(range(len(self._blocks)))]]
        self._page = 0
        self._lay_out(1, self._pages[0])

        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        foot.add_css_class('hymn-foot')
        if h.get('refs'):
            chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                max_children_per_line=12, homogeneous=False)
            chips.set_row_spacing(6)
            chips.set_column_spacing(6)
            for ref in h['refs']:
                book, tail = hymnal.ref_parts(ref)
                text = f'{book_label(book)} {tail}'
                btn = Gtk.Button(label=text)
                btn.add_css_class('flat')
                btn.add_css_class('hymn-ref')
                btn.set_tooltip_text(_('Open {ref} in the reader').format(ref=text))
                btn.set_halign(Gtk.Align.START)
                btn.connect('clicked', self._on_ref, ref)
                chips.append(Gtk.FlowBoxChild(child=btn, focusable=False))
            foot.append(chips)
        rights = Gtk.Label(label=_rights(h), xalign=0, wrap=True)
        rights.add_css_class('hymn-rights')
        rights.set_selectable(True)
        rights.set_can_focus(False)
        foot.append(rights)
        sheet.append(foot)

    def _lay_out(self, columns: int, parts: list[list[int]]) -> None:
        """Set one page: its stanzas in `columns` equal columns (a short last
        page keeps the others' widths, so no line moves)."""
        clear_children(self._words)
        for c in range(columns):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            for i in (parts[c] if c < len(parts) else []):
                widget = self._blocks[i][0]
                if widget.get_parent() is not None:
                    widget.unparent()
                col.append(widget)
            self._words.append(col)

    def turn(self, step: int) -> bool:
        """To the next page (1) or the one before (-1); False if there is
        none that way."""
        pages = getattr(self, '_pages', None) or []
        to = self._page + step
        if not 0 <= to < len(pages):
            return False
        self._show_page(to)
        return True

    def _show_page(self, index: int) -> None:
        self._page = index
        columns = self._planned[0] if self._planned else 1
        self._lay_out(columns, self._pages[index])
        many = len(self._pages) > 1
        self._turns.set_visible(many)
        self._prev.set_sensitive(index > 0)
        self._next.set_sensitive(index < len(self._pages) - 1)
        self._title.set_subtitle(_('Page {n} of {total}').format(
            n=index + 1, total=len(self._pages)) if many else '')
        self._stand.get_vadjustment().set_value(0)

    def _fit(self) -> None:
        """Choose columns and size for the window as it now is."""
        h = self._hymn
        stand = getattr(self, '_stand', None)
        if h is None or stand is None or stand.get_root() is None:
            return
        width, height = stand.get_width(), stand.get_height()
        if width <= 0 or height <= 0:
            return
        if self._measured is None:
            self._measured = self._measure()
        heights, widest = self._measured
        head = self._head.measure(Gtk.Orientation.VERTICAL, width - 2 * _SIDE)[1]
        room_w = width - 2 * _SIDE
        room_h = height - _TOP - head - _WORDS_TOP - _BOTTOM
        columns, size, pages = plan(heights, widest, room_w, room_h)
        if (columns, round(size, 1), pages) == getattr(self, '_planned', None):
            return
        # keep the stanza the singer is on in view across a new fit
        first = self._pages[self._page][0][0] if getattr(self, '_pages', None) \
            and self._pages[self._page] and self._pages[self._page][0] else 0
        self._planned = (columns, round(size, 1), pages)
        self._pages = pages
        self._size = size
        self._write_css()
        at = next((i for i, pg in enumerate(pages)
                   if any(first in col for col in pg)), 0)
        self._show_page(at)

    def _measure(self) -> tuple[list[float], float]:
        """Each stanza's height and the widest stanza, in pixels per point,
        measured on the stanzas themselves at the size they are drawn now
        (type scales evenly with its size). A stanza's gap below it is not
        part of its height: it stays the same at every size."""
        now = self._size_now()
        em = now * 96 / 72                 # one em of the words, in pixels
        heights, widest = [], 0.0
        for widget, _n in self._blocks:
            hgt = widget.measure(Gtk.Orientation.VERTICAL, -1)[1] - _STANZA_GAP
            heights.append(max(1.0, hgt) / now * 1.02)
            # A wrapping label reports a width it would rather have, not its
            # text's, so each line is measured unwrapped in its own font,
            # with its indent and the stanza number beside it.
            for lab in _labels(widget):
                if not (lab.has_css_class('hymn-line') or lab.has_css_class('hymn-refrain-line')):
                    continue
                text = lab.create_pango_layout(lab.get_label()).get_pixel_size()[0]
                indent = 1.2 * em if lab.has_css_class('hymn-indent') else \
                    2.4 * em if lab.has_css_class('hymn-indent2') else 0
                aside = _REFRAIN_INSET if lab.has_css_class('hymn-refrain-line') else _NUMBER_W
                widest = max(widest, (text + indent) / now * 1.03 + aside / now)
        return heights, widest

    def _size_now(self) -> float:
        return float(getattr(self, '_size', None)
                     or (self._look or {}).get('font_size') or 15)

    def _on_ref(self, btn, ref):
        self._on_navigate(ref['book'], ref['chapter'], max(1, ref['verse']))
        # The reader is behind this window; say where it went.
        label = btn.get_label() if btn is not None else ref['label']
        self._toasts.add_toast(Adw.Toast(
            title=_('Opened {ref} in the reader').format(ref=label), timeout=3))

    def _copy(self, h: dict) -> None:
        self.get_clipboard().set(hymnal.plain_text(h))
        self._toasts.add_toast(Adw.Toast(title=_('Copied'), timeout=2))

    # ── Paper and keys ───────────────────────────────────────────────────

    def _apply_appearance(self) -> None:
        if self._appearance is None:
            return
        try:
            self._look = self._appearance()
        except Exception:      # the reader's pane is gone: keep the theme's
            return
        self._write_css()
        if getattr(self, '_stand', None) is not None:
            self._measured = None
            self._planned = None
            GLib.idle_add(self._refit)

    def _refit(self):
        self._fit()
        return GLib.SOURCE_REMOVE

    def _write_css(self) -> None:
        a = self._look
        if not a:
            return
        size = getattr(self, '_size', None) or a.get('font_size') or 15
        self._css.load_from_data((
            '.hymn-sheet {{ background-color: {surface}; color: {ink}; }}'
            '.hymn-line, .hymn-subject, .hymn-refrain-line {{ font-family: {family}; }}'
            '.hymn-words {{ font-size: {size:.1f}pt; }}'
            .format(surface=a['surface'], ink=a['ink'], family=a['family'],
                    size=size)).encode())

    def _on_key(self, _ctl, keyval, _code, state):
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        shift = state & Gdk.ModifierType.SHIFT_MASK
        page = self._nav.get_visible_page()
        on_hymn = page is not None and page.get_tag() == 'hymn'
        if ctrl and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            if on_hymn:
                self._nav.pop()
            self._search.grab_focus()
            return True
        if not on_hymn:
            if keyval == Gdk.KEY_Escape and not self._in_search():
                self.close()
                return True
            return False                # the list and its search have the keys
        if keyval == Gdk.KEY_Escape:
            self._nav.pop()
            return True
        if ctrl or state & Gdk.ModifierType.ALT_MASK:
            return False
        if keyval in _NEXT_KEYS and not (keyval == Gdk.KEY_space and shift):
            self.turn(1)
            return True
        if keyval in _PREV_KEYS or (keyval == Gdk.KEY_space and shift):
            self.turn(-1)
            return True
        if keyval == Gdk.KEY_Home:
            if getattr(self, '_pages', None):
                self._show_page(0)
            return True
        return False

    def _in_search(self) -> bool:
        focus = self.get_focus()
        return focus is not None and (focus == self._search or focus.is_ancestor(self._search))

    def _on_close_request(self, _w):
        Adw.StyleManager.get_default().disconnect(self._dark_handler)
        Gtk.StyleContext.remove_provider_for_display(
            Gdk.Display.get_default(), self._css)
        return False


# ── Pieces ──────────────────────────────────────────────────────────────────

def _marked(text: str, query: str) -> str:
    """`text` as Pango markup with the stretch that matches the search bold."""
    span = hymnal.match_span(text, query)
    if span is None:
        return str(GLib.markup_escape_text(text))
    a, b = span
    esc = GLib.markup_escape_text
    return f'{esc(text[:a])}<b>{esc(text[a:b])}</b>{esc(text[b:])}'


def _meta(h: dict) -> str:
    """What tells one hymn from another in the list: who wrote it, who
    translated it, and its tune and metre ("Martin Luther, 1529 · tr.
    Frederic Henry Hedge · Ein Feste Burg (Isorhythmic) · 8 7 8 7 6 6 6 6 7"
    is not the rhythmic "A Mighty Fortress" below it). Open Hymnal's rows
    name their tune; Watts's and Olney's, which have none, their book."""
    who = ', '.join(x for x in (h.get('author', ''), h.get('year', '')) if x)
    parts = [who]
    if h.get('translator'):
        parts.append(_('tr. {name}').format(name=h['translator']))
    if h['book'] == 'openhymnal':
        parts.append(h.get('tune', ''))
    elif h['book'] == 'watts' and h.get('label'):
        parts.append(_('Watts, {where}').format(where=h['label'].split(' · ')[-1]))
    else:
        parts.append(_(hymnal.BOOK_NAMES.get(h['book'], '')))
    parts.append(h.get('metre', ''))
    return '  ·  '.join(x for x in parts if x)


def _byline(h: dict) -> list[str]:
    # The full credit when the book gives one ("… Translated by John Mason
    # Neale, 1862"); the list shows the name and year only.
    who = h.get('credit') or ', '.join(
        x for x in (h.get('author', ''), h.get('year', '')) if x)
    out = []
    if who:
        out.append(_('Words: {who}').format(who=who))
    metre = h.get('metre', '')
    if h.get('tune'):
        tune = h['tune'].upper()
        if h.get('tune_by'):
            tune += ', ' + h['tune_by']
        if metre:
            tune += '  ·  ' + metre
            metre = ''
        out.append(_('Tune: {tune}').format(tune=tune))
    tail = '  ·  '.join(x for x in (h.get('label', ''), metre) if x)
    if tail:
        out.append(tail)
    return out


def _rights(h: dict) -> str:
    if h.get('notice'):
        return str(h['notice'])
    return _('Public domain. From {source}.').format(
        source=h.get('source') or _(hymnal.BOOK_NAMES.get(h['book'], '')))


def _stanza_blocks(h: dict) -> list[tuple[Gtk.Widget, int]]:
    """Each stanza as a widget, with how many lines it takes (for balancing
    the columns): its number, its lines (indented as the book indents
    them), the refrain after the first, a "Pause" where Watts marks one."""
    pauses = set(h.get('pauses', []))
    out = []
    for i, stanza in enumerate(h['stanzas']):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('hymn-stanza')
        n = len(stanza)
        if i in pauses and i:
            # Watts's mark for where a long psalm may stop
            p = Gtk.Label(label=C_('hymn', 'Pause').upper(), xalign=0)
            p.add_css_class('hymn-pause')
            box.append(p)
            n += 1
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        num = Gtk.Label(label=str(i + 1), xalign=1, yalign=0)
        num.add_css_class('hymn-num')
        row.append(num)
        lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for j, line in enumerate(stanza):
            # Olney prints its own indents; the other books print none, and
            # an indent on every other line is how a hymnal shows the rhyme.
            indent = (len(line) - len(line.lstrip(' '))) // 2
            if h['book'] != 'olney' and j % 2 == 1:
                indent = 1
            lab = Gtk.Label(label=line.strip(), xalign=0, wrap=True)
            lab.add_css_class('hymn-line')
            if indent:
                lab.add_css_class('hymn-indent' if indent == 1 else 'hymn-indent2')
            lines.append(lab)
        row.append(lines)
        box.append(row)
        if i == 0 and h.get('refrain'):
            ref = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            ref.add_css_class('hymn-refrain')
            label = Gtk.Label(label=_('Refrain').upper(), xalign=0)
            label.add_css_class('hymn-pause')
            ref.append(label)
            for line in h['refrain']:
                lab = Gtk.Label(label=line, xalign=0, wrap=True)
                lab.add_css_class('hymn-refrain-line')
                ref.append(lab)
            box.append(ref)
            n += len(h['refrain']) + 1
        out.append((box, n))
    return out

