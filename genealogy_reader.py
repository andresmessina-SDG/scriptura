"""genealogy_reader.py — the "Book of Generations" pane subsystem.

The standalone surface: a document of drawn genealogies you open in a pane the
way you open Scripture in Stone. Each chart is a live `Gtk.DrawingArea`
painting the primitives `genealogy_layout` computed, through
`genealogy_paint`; the printed page paints the same ones, so what is on screen
and what prints cannot drift apart.

A verse on a chart drives the Bible beside it. A name opens a small card where
it stands: what the name means, his parents and children, and the verse for
each. The arrow keys walk from name to name and Enter opens one, because a
drawing is otherwise closed to anyone without a pointer.

Reading order matters here. Where the two lists differ, the drawing is followed
by the old explanations, attributed and unranked, and never by a verdict.
"""

from __future__ import annotations

import logging

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib, Pango, Gdk  # noqa: E402

import a11y                              # noqa: E402
import genealogy_bridge as gb            # noqa: E402
import genealogy_layout as gl            # noqa: E402
import genealogy_paint                   # noqa: E402
import gtk_utils                         # noqa: E402
from menu_rows import menu_page, menu_popover  # noqa: E402
import motion                            # noqa: E402
import settings                          # noqa: E402
import styles                            # noqa: E402
from genealogy_svg import PALETTE        # noqa: E402
from i18n import _                       # noqa: E402
from page_markup import curl_quotes      # noqa: E402

_log = logging.getLogger('scriptura.genealogy')

_TEXT_W = 680          # the app's comfortable reading measure
_CHART_MAX = 1040      # a chart may run wider than the prose, like a plate

_STEPS = {Gdk.KEY_Up: (0, -1), Gdk.KEY_Down: (0, 1),
          Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0)}


def _said(text: str) -> str:
    """The words in the reader's language. An empty string stays empty: the
    catalogue answers that one with its own header."""
    return _(text) if text else ''


def _verse(payload: str) -> tuple[str, int, int]:
    book, chapter, verse = payload.split('|')
    return book, int(chapter), int(verse)


class ChartArea(Gtk.DrawingArea):
    """One chart, painted from its plate and clickable through its hit list.

    The widget owns which textual tradition is selected and which name the
    keyboard is on. Acting on a click means rebuilding the plate or asking the
    reader for something; there is no second copy of the drawing to keep in
    step."""

    def __init__(self, chart_id: str, on_verse, on_person, on_chart,
                 on_focus):
        super().__init__()
        self._cid = chart_id
        self._on_verse = on_verse
        self._on_person = on_person
        self._on_chart = on_chart
        self._on_focus = on_focus
        self._tradition = ''
        self._plate: gl.Plate | None = None
        self._hover: gl.Hit | None = None
        self._focus: gl.Hit | None = None
        self._layout_width = 0.0
        self._scale = 1.0
        #: How much of this widget the reader can actually see, which stops
        #: being its allocation the moment it sits in a scroller that scrolls
        #: sideways. Pushed in from outside; 0 means nobody has said, and the
        #: allocation is then the honest answer.
        self._viewport_w = 0.0
        self._reading_pt = 0.0
        self._dpi_handler = 0
        self._pending = 0
        #: The width the plate in hand was actually laid out for. Not the
        #: same as `_layout_width`, which is the width the widget has been
        #: GIVEN — between the two lies the frame where a resize has arrived
        #: and the new plate has not been built yet.
        self._laid_at = -1.0

        self.set_hexpand(True)
        self.set_draw_func(self._draw)
        self.connect('resize', self._on_resize)
        self.connect('realize', self._on_realize)
        self.connect('unrealize', self._on_unrealize)

        click = Gtk.GestureClick.new()
        click.connect('pressed', self._on_click)
        self.add_controller(click)

        motion = Gtk.EventControllerMotion.new()
        motion.connect('motion', self._on_motion)
        motion.connect('leave', self._on_leave)
        self.add_controller(motion)

        keys = Gtk.EventControllerKey.new()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

        # The chart is one stop for Tab, and its description is the text
        # equivalent: a drawn tree is invisible to a screen reader without
        # one.
        self.set_focusable(True)
        self.connect('notify::has-focus', self._on_focus_change)
        a11y.set_role(self, Gtk.AccessibleRole.GROUP)

    def _on_realize(self, _w):
        self._dpi_handler = Gtk.Settings.get_default().connect(
            'notify::gtk-xft-dpi', self._on_text_scale)

    def _on_unrealize(self, _w):
        if self._dpi_handler:
            Gtk.Settings.get_default().disconnect(self._dpi_handler)
            self._dpi_handler = 0
        if self._pending:
            GLib.source_remove(self._pending)
            self._pending = 0

    def _on_text_scale(self, *_a):
        # The desktop's Large Text switched while the chart is up.
        self._refresh()

    #: The reading size the chart geometry is drawn for: a pane set to this
    #: gets scale 1.0 and the plate at its natural size.
    BASE_PT = 12.5

    #: The smallest any type on a chart may be painted. Painting a chart down
    #: to fit its pane is right up to a point; past it the chart scrolls
    #: sideways instead of vanishing. A chart of columns drops one first and
    #: seldom gets here.
    MIN_TYPE_PX = 9.0

    def set_reading_size(self, pt: float) -> None:
        if pt and pt != self._reading_pt:
            self._reading_pt = pt
            self._refresh()

    def set_viewport_width(self, w: float) -> None:
        """Tell the chart how much of it is on screen.

        A widget inside a horizontally scrolling viewport is allocated its
        CONTENT width, not the width the reader can see — so a chart that
        asked its own allocation how much room it had was answered with the
        room it had just requested. That is a loop, and it ran: at a 420px
        pane the chart fitted itself to its own 600px allocation, stopped
        asking for the extra width, was squeezed back to 420, asked again.
        The scrollbar flickered between the two states several times a second
        and could not be grabbed.

        The scroller knows the real number and passes it here.
        """
        w = float(w)
        if w > 0 and abs(w - self._viewport_w) >= 1:
            self._viewport_w = w
            self._refresh()

    def _visible(self, allocated: float) -> float:
        """The width the reader sees: what the scroller said, or the
        allocation before it has said anything."""
        return self._viewport_w or allocated

    def _reading_scale(self) -> float:
        """How much bigger than its drawn size this chart wants to be, from
        the reading size and the desktop's text scaling. The pane has no
        say here: `_lay_out` fits the plate afterwards."""
        text = gtk_utils.text_scale(self)
        if not self._reading_pt:
            return text
        return max(0.85, self._reading_pt / self.BASE_PT) * text

    def _lay_out(self, w: float) -> gl.Plate:
        """The plate for a pane this wide, the scale that paints it, and the
        text a screen reader gets instead. The one place a plate is built.

        The chart is laid out for the room this pane has at the reader's own
        size, and set in fewer columns when that is little. What still comes
        back wider than the pane is painted down to it, but never so far that
        its type stops being readable."""
        self._layout_width = self._laid_at = w
        want = self._reading_scale()
        self._plate = plate = gl.build(self._cid, genealogy_paint.measure,
                                       w / want, self._tradition)
        self._hover = None
        if self._focus is not None:
            # The same name on the new drawing: a new size or the other
            # text's numbers must not send the keyboard back to the start.
            was = self._focus
            self._focus = next(
                (h for h in plate.hits if (h.kind, h.payload, h.ref)
                 == (was.kind, was.payload, was.ref)), None)
        self._scale = max(min(want, w / plate.width),
                          self.MIN_TYPE_PX / gl.FIGURE.size)
        painted = plate.width * self._scale
        tall = self.get_content_height()
        self.set_content_width(int(painted) if painted > w + 0.5 else 0)
        self.set_content_height(int(plate.height * self._scale))
        if self.get_content_height() != tall:
            # Most lay-outs run inside an allocation (the sideways scroller
            # reporting its width) or a paint, where a new size goes
            # unheard: the chart kept its 0px and the page showed no chart
            # at all. A page turn's slide allocated again and hid it; with
            # animations off nothing did. Ask again once the frame is done.
            GLib.idle_add(self._resize_later)
        c = gb.chart(self._cid)
        a11y.set_accessible_label(self, _(c['title']) if c else plate.title)
        a11y.set_accessible_description(self, plate.alt)
        return plate

    def _refresh(self) -> None:
        """Rebuild unconditionally: the callers are the things that change a
        plate without changing its width, the reading size and the textual
        tradition."""
        w = self._visible(self._layout_width or float(self.get_width()))
        if w <= 0:
            return
        self._lay_out(w)
        self.queue_draw()

    def _on_resize(self, _area, width, _height):
        # The allocation, resolved to what the reader can actually see: while
        # the chart is scrolling sideways the two differ, and reacting to the
        # allocation is how the loop in `set_viewport_width` started.
        w = self._visible(float(width))
        if w <= 0 or abs(w - self._layout_width) < 1:
            return
        self._layout_width = w
        # Laid out from an idle, not from inside the allocation. A chart's
        # height is a function of its width, so `_refresh` calls
        # `set_content_height` — and doing that while GTK is allocating asks
        # the parent to resize in the middle of the pass that is resizing it.
        # A ScrolledWindow absorbs that request rather than passing it on, so
        # the page kept the height it had when the chart was still empty: on
        # a page of its own, where the chart IS the page, that height was the
        # viewport's and the chart was clipped to nothing at all. One frame
        # later the same work lands as an ordinary resize and propagates.
        if not self._pending:
            self._pending = GLib.idle_add(self._refresh_idle)

    def _refresh_idle(self):
        self._pending = 0
        # `_draw` may already have laid this width out — it builds on the
        # spot rather than paint a plate cut for a width the widget no longer
        # has. Then there is nothing here to do but let it stand.
        if abs(self._laid_at - self._layout_width) >= 1:
            self._refresh()
        return GLib.SOURCE_REMOVE

    # ── painting ───────────────────────────────────────────────────────────
    def _draw(self, _area, cr, width, height):
        # Measured against the width the PLATE was cut for, not the width the
        # widget was handed: a resize sets the second one frames before the
        # first, and comparing the wrong one paints the previous step's chart
        # inside the current step's pane for every frame of a window drag.
        if self._plate is None or abs(self._visible(width) - self._laid_at) > 1:
            self._lay_out(self._visible(float(width)))
        dark = Adw.StyleManager.get_default().get_dark()
        cr.scale(self._scale, self._scale)
        assert self._plate is not None      # _lay_out has just set it
        genealogy_paint.paint(cr, self._plate, dark)
        for hit, ring in ((self._hover, False), (self._focus, True)):
            if hit is None:
                continue
            r, g, b = genealogy_paint.rgb('link', dark)
            # Kept inside the drawing, which clips at its own edge.
            left, top = max(1.0, hit.x - 5), max(1.0, hit.y - 1)
            right = min(self._plate.width - 1, hit.x + hit.w + 5)
            genealogy_paint.rounded(cr, left, top, right - left,
                                    hit.y + hit.h + 2 - top, 5)
            if ring:
                cr.set_source_rgb(r, g, b)
                cr.set_line_width(2)
                cr.stroke()
            else:
                cr.set_source_rgba(r, g, b, 0.10)
                cr.fill()

    def _resize_later(self):
        self.queue_resize()
        return GLib.SOURCE_REMOVE

    # ── interaction ────────────────────────────────────────────────────────
    def _hit(self, x: float, y: float) -> gl.Hit | None:
        if self._plate is None:
            return None
        # Pointer coordinates are widget-space; hit regions are plate-space,
        # which the paint scales up. Divide, or every target moves away from
        # its own name the moment the reading size leaves the default.
        x, y = x / self._scale, y / self._scale
        # Last match wins: hits are appended in paint order, so the topmost
        # region is the one the reader can see.
        found = None
        for hit in self._plate.hits:
            if hit.x <= x <= hit.x + hit.w and hit.y <= y <= hit.y + hit.h:
                found = hit
        return found

    def _on_motion(self, _c, x, y):
        hit = self._hit(x, y)
        if hit is not self._hover:
            self._hover = hit
            self.set_cursor(Gdk.Cursor.new_from_name(
                'pointer' if hit else 'default', None))
            self.set_tooltip_text(hit.label if hit else None)
            self.queue_draw()

    def _on_leave(self, _c):
        if self._hover is not None:
            self._hover = None
            self.set_cursor(None)
            self.queue_draw()

    def _on_click(self, _g, _n, x, y):
        hit = self._hit(x, y)
        if hit is not None:
            self._open(hit)

    def _open(self, hit: gl.Hit) -> None:
        if hit.kind == 'tradition':
            self._tradition = hit.payload
            self._refresh()
        elif hit.kind == 'verse':
            self._on_verse(*_verse(hit.payload))
        elif hit.kind == 'chart':
            self._on_chart(hit.payload)
        else:
            self._on_person(self, hit)

    def box_of(self, hit: gl.Hit) -> Gdk.Rectangle:
        """Where a target stands in the widget, for the card to point at."""
        box = Gdk.Rectangle()
        box.x, box.y = int(hit.x * self._scale), int(hit.y * self._scale)
        box.width = int(hit.w * self._scale)
        box.height = int(hit.h * self._scale)
        return box

    # ── the keyboard ───────────────────────────────────────────────────────
    def _on_focus_change(self, *_a) -> None:
        """Tab lands on the first name; a click leaves no ring behind."""
        root = self.get_root()
        if self.has_focus() and root is not None and root.get_focus_visible():
            if self._focus is None and self._plate and self._plate.hits:
                self._land(self._plate.hits[0])
        elif self._focus is not None:
            self._focus = None
            self.queue_draw()

    def _land(self, hit: gl.Hit) -> None:
        self._focus = hit
        self.queue_draw()
        self._on_focus(self, hit)

    def _on_key(self, _c, key, _code, state) -> bool:
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            if self._focus is None:
                return False
            self._open(self._focus)
            return True
        if key not in _STEPS or self._plate is None:
            return False
        found = self._next(*_STEPS[key])
        if found is None:
            # The end of the chart: the page scrolls on from here.
            return False
        self._land(found)
        return True

    def _next(self, dx: int, dy: int) -> gl.Hit | None:
        """The nearest target this way. A little to the side counts for more
        than a little further on, so Down stays in its column."""
        assert self._plate is not None
        hits = self._plate.hits
        at = self._focus
        if at is None:
            return hits[0] if hits else None
        best, best_cost = None, 1e9
        for h in hits:
            if dy:
                on = (h.y + h.h / 2 - at.y - at.h / 2) * dy
                off = abs(h.x - at.x)
            else:
                on = (h.x - at.x) * dx
                off = abs(h.y + h.h / 2 - at.y - at.h / 2) * 2
            cost = on + 2 * off
            if on > 4 and cost < best_cost:
                best, best_cost = h, cost
        return best


class GenealogyReader:
    """The pane subsystem: a book of genealogies, one to a page.

    It is paged: a chart is a figure to be looked AT, so a page holds one
    family or one list, two lines to say what it is, the drawing, and below it
    the rest of what there is to say. The first page is the whole line from
    Adam to Jesus, and opens the others.

    Paging pays twice. Only the visible page is allocated, so a window drag
    rebuilds one chart, and the reader always knows where they are in the
    book.
    """

    def __init__(self, pane=None):
        self._pane = pane
        self._built = False
        self._areas: list[ChartArea] = []
        #: Chart id per page, in reading order. The first is the whole line.
        self._pages: list[str] = []
        self._titles: list[str] = []
        self._scrolls: list[Gtk.ScrolledWindow] = []
        self._toc_rows: list[Gtk.Button] = []
        self._at = 0
        self._card: Gtk.Popover | None = None
        self._font_pt = 0
        self._prose_pt = 0.0
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ───────────────────────────────────────────────────────
    def _build_widget(self):
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        bar.add_css_class('stone-topbar')
        self._contents = Gtk.MenuButton(label=_('Contents'))
        self._contents.add_css_class('flat')
        bar.append(self._contents)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)
        self._print_btn = Gtk.Button(
            icon_name='scriptura-document-print-symbolic')
        self._print_btn.add_css_class('flat')
        self._print_btn.set_tooltip_text(_('Print this page’s charts'))
        a11y.set_accessible_label(self._print_btn,
                                  _('Print this page’s charts'))
        self._print_btn.connect('clicked', lambda _b: self.print_charts())
        bar.append(self._print_btn)
        self._root.append(bar)

        # A CssProvider styles only the widget it is added to ([[gtk-traps]]),
        # so sharing the `.stone-page` class with the archaeology reader does
        # not share its font-size provider. Without this the reading-size
        # setting reached this pane and did nothing at all. One provider,
        # added to every page: the pages are siblings, not descendants.
        self._font_provider = Gtk.CssProvider()

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        # The page slides the way the reader turned it, which is the whole
        # reason this is a Stack and not a Notebook: Gtk.Stack takes the
        # direction from the children's own order.
        self._stack.set_transition_type(
            Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._stack.set_transition_duration(motion.DURATION_SHORT)
        motion.follow_reduced_motion(self._stack)
        self._root.append(self._stack)
        self._root.append(self._build_foot())

    def _build_foot(self) -> Gtk.Widget:
        """The running foot: turn one way, turn the other, and where you are.

        A book's page number sits in the outer corner and its running title
        across the middle, so that is where these go. The title ellipsizes
        and the number never can — a translated title is longer than the
        English ([[i18n-width-traps]]) and "3 of 8" is the half a reader
        cannot reconstruct.
        """
        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        foot.add_css_class('gen-foot')

        self._prev = self._turn_button('scriptura-go-previous-symbolic',
                                       _('Previous page'), -1)
        self._next = self._turn_button('scriptura-go-next-symbolic',
                                       _('Next page'), 1)

        self._foot_title = Gtk.Label(label='')
        self._foot_title.add_css_class('gen-foot-title')
        self._foot_title.set_ellipsize(Pango.EllipsizeMode.END)
        self._foot_title.set_hexpand(True)
        self._foot_count = Gtk.Label(label='')
        self._foot_count.add_css_class('gen-foot-count')

        # The title is centred on the FOOT, not on the space left over beside
        # the page number, so a wide number does not shove it off centre.
        gap = Gtk.Box()
        group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        group.add_widget(gap)
        group.add_widget(self._foot_count)

        foot.append(self._prev)
        foot.append(gap)
        foot.append(self._foot_title)
        foot.append(self._foot_count)
        foot.append(self._next)
        return foot

    def _turn_button(self, icon: str, label: str, step: int) -> Gtk.Button:
        btn = Gtk.Button(icon_name=icon, tooltip_text=label)
        btn.add_css_class('flat')
        # An icon-only button needs an explicit accessible name; a tooltip is
        # not a reliable AT-SPI label.
        btn.update_property([Gtk.AccessibleProperty.LABEL], [label])
        btn.connect('clicked', lambda *_a: self.turn(step))
        return btn

    def ensure_built(self):
        if self._built:
            return
        self._built = True
        try:
            self._render()
        except Exception:
            _log.exception('genealogy document failed to render')

    def _render(self):
        for c in gb.charts():
            if c['page']:
                self._add_page(c['id'], _(c['title']), self._front(c)
                               if c['structure'] == 'map' else
                               self._section(c))
        self._contents.set_popover(self._build_contents())
        # Take the pane's size now, the way the archaeology and catena
        # readers do at the end of their build. The pane pushes
        # apply_font_size only when the reader CHANGES the size, so a book
        # built without this opened at the default and then leapt to the
        # reader's own size — twelve points in one step — the first time
        # they pressed Ctrl+plus.
        self.apply_font_size(getattr(self._pane, '_font_size', None))
        self._show(self._first_page())

    def _add_page(self, cid: str, title: str, body: Gtk.Widget) -> None:
        """One page of the book: its own scroll, its own paper, its own place
        in the stack. A chart is tall, so a page still scrolls — and because
        each page keeps its own adjustment, turning away and back returns the
        reader to the line they left."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        page.add_css_class('stone-page')
        page.add_css_class('gen-page')
        page.get_style_context().add_provider(
            self._font_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        page.append(body)
        clamp = Adw.Clamp(maximum_size=_CHART_MAX, tightening_threshold=_TEXT_W)
        clamp.set_child(page)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(clamp)
        # The chart keeps its own name in view (`_reveal`). GTK, bringing the
        # whole tall drawing into view, runs to the far end of it.
        scroll.get_child().set_scroll_to_focus(False)
        self._stack.add_named(scroll, cid)
        self._pages.append(cid)
        self._titles.append(curl_quotes(title))
        self._scrolls.append(scroll)

    def _build_contents(self) -> Gtk.Popover:
        """The table of contents, printed the way a book prints one: what it
        is, which text it draws, and the page it is on.

        The title page does not list itself, and the numbering counts it —
        page 2 is the second page of the book, not the second chart."""
        menu = menu_page()
        self._toc_rows = []
        for i, cid in enumerate(self._pages):
            if not i:
                continue
            c = gb.chart(cid)
            row = Gtk.Button()
            row.add_css_class('flat')
            row.add_css_class('menu-row')
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            names.set_hexpand(True)
            t = Gtk.Label(label=self._titles[i], xalign=0)
            names.append(t)
            if c is not None and c['passage']:
                sub = Gtk.Label(label=gb.passages(c), xalign=0)
                sub.add_css_class('gen-toc-passage')
                names.append(sub)
            line.append(names)
            n = Gtk.Label(label='%d' % (i + 1))
            n.add_css_class('gen-toc-page')
            n.set_valign(Gtk.Align.CENTER)
            line.append(n)
            row.set_child(line)
            a11y.set_role(row, Gtk.AccessibleRole.MENU_ITEM_RADIO)
            row.connect('clicked', lambda _b, k=i: self._pick(k))
            menu.append(row)
            self._toc_rows.append(row)
        pop = menu_popover()
        pop.set_child(menu)
        pop.connect('show', self._focus_page_row)
        return pop

    def _focus_page_row(self, _pop) -> None:
        """Start the keyboard on the page being read; the title page has no
        row, and leaves it on the first."""
        if self._at:
            self._toc_rows[self._at - 1].grab_focus()

    @staticmethod
    def _prose(box: Gtk.Box, text: str, css: str, top: int = 0,
               bottom: int = 0) -> None:
        """One run of the page's words, if there is any."""
        if not text:
            return
        label = Gtk.Label(label=curl_quotes(text), xalign=0)
        label.add_css_class(css)
        label.set_wrap(True)
        label.set_margin_top(top)
        label.set_margin_bottom(bottom)
        box.append(label)

    def _front(self, c: gb.Chart) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.add_css_class('gen-front')
        box.set_margin_top(24)
        self._prose(box, _said(c['title']), 'gen-hero')
        self._prose(box, _said(c['subtitle']), 'gen-deck', bottom=20)
        box.append(self._chart_area(c['id']))
        self._prose(box, _said(c['more']), 'gen-intro', top=20)
        hint = Gtk.Label(label=_(
            'Press a name to see the person, or a branch to open its page. '
            'With the keyboard, the arrows go from name to name, and Enter '
            'opens one.'), xalign=0)
        hint.add_css_class('gen-attribution')
        hint.set_wrap(True)
        hint.set_margin_top(16)
        box.append(hint)
        return box

    def _section(self, c: gb.Chart) -> Gtk.Widget:
        """A page: the text it draws, its name, two lines, the drawing, and
        the rest under it. The charts that belong with it follow, each with
        the old answers to the questions it raises."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.add_css_class('gen-section')
        box.set_margin_top(24)
        self._prose(box, gb.passages(c), 'gen-kicker')
        self._prose(box, _said(c['title']), 'gen-title')
        self._prose(box, _said(c['subtitle']), 'gen-deck')
        self._figure(box, c)
        for cid in c['with_']:
            more = gb.chart(cid)
            assert more is not None
            self._prose(box, gb.passages(more), 'gen-kicker', top=40)
            self._prose(box, _said(more['title']), 'gen-subhead')
            self._prose(box, _said(more['subtitle']), 'gen-deck')
            self._figure(box, more)
        return box

    def _figure(self, box: Gtk.Box, c: gb.Chart) -> None:
        self._prose(box, _said(c['intro']), 'gen-intro', top=8)
        area = self._chart_area(c['id'])
        area.set_margin_top(20)
        box.append(area)
        self._prose(box, _said(c['more']), 'gen-intro', top=20)
        asked = ''
        for r in gb.readings_for(c['id']):
            if r['question'] != asked:
                asked = r['question']
                self._prose(box, _said(asked), 'gen-subhead', top=32)
            box.append(self._reading(r))

    def _chart_area(self, cid: str) -> Gtk.Widget:
        """A chart, in a scroller that only ever scrolls sideways.

        The page scrolls down and never across, which is right for prose and
        wrong for a figure: below `ChartArea.MIN_TYPE_PX` the chart stops
        shrinking, and without this it would be clipped instead. Vertical
        policy stays NEVER so the chart cannot grow a second vertical
        scrollbar inside the page's own."""
        area = ChartArea(cid, on_verse=self._go_to_verse,
                         on_person=self._open_card,
                         on_chart=self.open_chart,
                         on_focus=self._reveal)
        if self._font_pt:
            area.set_reading_size(self._font_pt)
        self._areas.append(area)
        side = Gtk.ScrolledWindow()
        side.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        side.set_child(area)
        side.get_child().set_scroll_to_focus(False)
        # The chart cannot read its own visible width from in here — inside a
        # sideways scroller the allocation IS the content width — so the
        # adjustment's page size, which is exactly the viewport, is pushed to
        # it. Without this the two numbers chase each other and the scrollbar
        # flickers between them.
        hadj = side.get_hadjustment()
        hadj.connect('notify::page-size',
                     lambda a, _p, ar=area: ar.set_viewport_width(
                         a.get_page_size()))
        return side

    def _reading(self, r) -> Gtk.Widget:
        """One classical explanation, attributed and unranked.

        These sit *below* the drawing and never on it. The chart's job is to
        say where the two witnesses differ; choosing between the answers is
        not the app's to do, so each carries its author and its own weakest
        point."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class('gen-reading')
        box.set_margin_top(16)
        t = Gtk.Label(label=curl_quotes(_(r['title'])), xalign=0)
        t.add_css_class('gen-answer')
        t.set_wrap(True)
        box.append(t)
        b = Gtk.Label(label=curl_quotes(_(r['body'])), xalign=0)
        b.add_css_class('gen-intro')
        b.set_wrap(True)
        box.append(b)
        if r['attribution']:
            a = Gtk.Label(label=curl_quotes(_(r['attribution'])), xalign=0)
            a.add_css_class('gen-attribution')
            a.set_wrap(True)
            box.append(a)
        if r['caveat']:
            cv = Gtk.Label(label=curl_quotes(
                _('Against it: %s') % _(r['caveat'])), xalign=0)
            cv.add_css_class('gen-caveat')
            cv.set_wrap(True)
            box.append(cv)
        return box

    # ── turning the page ───────────────────────────────────────────────────
    def turn(self, step: int) -> None:
        """One page forward or back. The book does not wrap: the last page
        has no next, and the foot says so by going insensitive."""
        self._show(self._at + step)

    def _pick(self, index: int) -> None:
        pop = self._contents.get_popover()
        if pop is not None:
            pop.popdown()
        self._show(index)

    def _show(self, index: int) -> None:
        index = max(0, min(index, len(self._pages) - 1))
        if not self._pages:
            return
        turned = index != self._at
        self._at = index
        settings.put('genealogy_page', self._pages[index])
        self._stack.set_visible_child_name(self._pages[index])
        # No running head on the title page: a book does not print one there,
        # and the page says the document's name in type an inch tall already.
        self._foot_title.set_label(self._titles[index] if index else '')
        self._foot_count.set_label(
            _('%(page)d of %(total)d') % {'page': index + 1,
                                          'total': len(self._pages)})
        # Focus must not die under the reader's finger. The arrow they just
        # pressed goes insensitive at the end of the book, and GTK drops the
        # focus to nothing rather than moving it — Tab then starts over at the
        # top of the window, which is where a keyboard reader gets stranded.
        # Hand it to the arrow that still works, BEFORE the other one goes.
        first, last = index == 0, index == len(self._pages) - 1
        if last and not first and self._next.has_focus():
            self._prev.grab_focus()
        elif first and not last and self._prev.has_focus():
            self._next.grab_focus()
        self._prev.set_sensitive(not first)
        self._next.set_sensitive(not last)
        if turned:
            # Turning a page moves nothing a screen reader is looking at: the
            # foot's two labels change and focus stays on the arrow. Said out
            # loud, once, the way every other status line in the app is.
            a11y.announce(self._foot_title, '%s, %s' % (
                self._titles[index], self._foot_count.get_label()))
        # The contents marks where the reader is, the way a finger in a book
        # does. `_toc_rows` skips the title page, so it is one short.
        for i, row in enumerate(self._toc_rows, start=1):
            if i == index:
                row.add_css_class('gen-toc-current')
            else:
                row.remove_css_class('gen-toc-current')
            # CHECKED is a tristate: GTK reads it as an int, not a bool.
            row.update_state([Gtk.AccessibleState.CHECKED], [int(i == index)])

    def open_chart(self, cid: str) -> None:
        """Turn to the page that draws this chart, at its top.

        A cross-reference is an arrival at a new subject, so it does not
        resume where that page was left — unlike a page turn, which does.
        A chart with no page of its own is shown on its host's, scrolled to.

        Built on demand, because this is the one entry point that can arrive
        before the document has been opened: the lineage marker beside a
        Bible verse loads this module into the other pane and asks for a
        chart in the same breath, and an unbuilt book has no pages to turn
        to — it would land on the title page and look like a dead link.
        """
        self.ensure_built()
        host = gb.host_of(cid)
        if host not in self._pages:
            return
        index = self._pages.index(host)
        self._show(index)
        area = next((a for a in self._areas if a._cid == cid), None)
        if host == cid or area is None:
            GLib.idle_add(self._to_top, self._scrolls[index])
        else:
            GLib.idle_add(self._to_chart, self._scrolls[index], area)

    def start_here(self) -> None:
        """The pane has just turned to this book: open it at the chart for
        the chapter being read beside it. A chapter with no chart leaves it
        where it was."""
        if self._built:
            cid = self._beside()
            if cid:
                self.open_chart(cid)

    def _first_page(self) -> int:
        host = gb.host_of(self._beside() or settings.get('genealogy_page'))
        return self._pages.index(host) if host in self._pages else 0

    def _beside(self) -> str:
        """The chart that draws the chapter in the other pane, if any."""
        root = self._pane.get_root() if self._pane is not None else None
        for other in (getattr(root, 'pane1', None),
                      getattr(root, 'pane2', None)):
            if (other is not None and other is not self._pane
                    and other.get_visible() and other._is_verse_navigable()
                    and other.book):
                return gb.chart_for(other.book, other.chapter)
        return ''

    @staticmethod
    def _paper(scroll: Gtk.ScrolledWindow) -> Gtk.Widget:
        """The page itself, which moves. The scroller's own child is the
        viewport GTK puts round it, and a place measured from that is a place
        on the screen, wrong as soon as the page has scrolled."""
        return scroll.get_child().get_child()

    @staticmethod
    def _to_chart(scroll: Gtk.ScrolledWindow, area: ChartArea):
        ok, box = area.compute_bounds(GenealogyReader._paper(scroll))
        if ok:
            scroll.get_vadjustment().set_value(max(0, box.get_y() - 120))
        return GLib.SOURCE_REMOVE

    def _reveal(self, area: ChartArea, hit: gl.Hit) -> None:
        """Keep the name the keyboard is on in view, and say it."""
        scroll = self._scrolls[self._at]
        ok, box = area.compute_bounds(self._paper(scroll))
        if ok:
            at = area.box_of(hit)
            top = box.get_y() + at.y
            scroll.get_vadjustment().clamp_page(top - 60,
                                                top + at.height + 60)
        side = area.get_ancestor(Gtk.ScrolledWindow)
        if side is not None and side is not scroll:
            at = area.box_of(hit)
            side.get_hadjustment().clamp_page(at.x - 20, at.x + at.width + 20)
        said = hit.label
        if hit.ref:
            book, chapter, verse = _verse(hit.ref)
            said += ', ' + gb.ref_label({'book': book, 'chapter': chapter,
                                         'verse': verse})
        a11y.announce(self._foot_title, said)

    @staticmethod
    def _to_top(scroll: Gtk.ScrolledWindow):
        scroll.get_vadjustment().set_value(0)
        return GLib.SOURCE_REMOVE

    def _go_to_verse(self, book: str, chapter: int, verse: int):
        """Drive the partnered Bible pane, the same channel a Strong’s link
        uses.

        The callback on the pane is `_on_word_study_navigate`.
        `_on_word_study_nav` is the WINDOW’s method of that name, and asking
        the pane for it returned None every time — so every verse chip and
        every name on every one of these charts has been dead since the
        feature was built, and silently, because the lookup guards itself
        with a default. `archaeology_reader` and `imagery_reader` both reach
        for the right one; this was the odd file out.
        """
        pane = self._pane
        if pane is None:
            return
        cb = getattr(pane, '_on_word_study_navigate', None)
        if callable(cb):
            cb(book, chapter, verse)

    # ── the card ───────────────────────────────────────────────────────────
    def _open_card(self, area: ChartArea, hit: gl.Hit) -> None:
        self._show_card(area, hit, hit.payload)

    def _show_card(self, area: ChartArea, hit: gl.Hit, pid: str) -> None:
        """Who this is, beside the name that was pressed.

        A card never changes once it is up: a popover that grows on screen is
        closed by the compositor. A name on it opens a new one."""
        if self._card is not None:
            self._card.popdown()
        book = _verse(hit.ref)[0] if hit.ref else ''
        chapter = _verse(hit.ref)[1] if hit.ref else 0
        found = gb.fragment(pid, book, chapter)
        if found is None:
            if hit.ref:
                self._go_to_verse(*_verse(hit.ref))
            return
        card = self._card = Gtk.Popover()
        card.set_child(self._card_body(area, hit, found))
        card.set_parent(area)
        card.set_pointing_to(area.box_of(hit))
        card.connect('closed', self._card_closed)
        a11y.set_accessible_label(card, found['name'])
        card.popup()

    def _card_closed(self, card: Gtk.Popover) -> None:
        if self._card is card:
            self._card = None

        def _drop():
            card.unparent()
            return GLib.SOURCE_REMOVE
        GLib.idle_add(_drop)

    def _card_body(self, area: ChartArea, hit: gl.Hit,
                   found: gb.Fragment) -> Gtk.Widget:
        dark = Adw.StyleManager.get_default().get_dark()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class('gen-card-body')
        box.get_style_context().add_provider(
            self._font_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        def esc(text: str) -> str:
            return str(GLib.markup_escape_text(curl_quotes(text)))

        def tint(text: str, role: str) -> str:
            # Full strength, said aloud: a colour in markup otherwise takes
            # the label's own 80%.
            return '<span foreground="%s" alpha="100%%">%s</span>' % (
                PALETTE[role][dark], esc(text))

        def link(to: str, text: str, role: str) -> str:
            return '<a href="%s"><span underline="none">%s</span></a>' % (
                to, tint(text, role))

        def follow(_label, to: str) -> bool:
            kind, what = to.split(':', 1)
            card = self._card
            if kind == 'who':
                self._show_card(area, hit, what)
                return True
            if card is not None:
                card.popdown()
            if kind == 'verse':
                self._go_to_verse(*_verse(what))
            else:
                self.open_chart(what)
            return True

        def add(markup: str, css: str) -> None:
            label = Gtk.Label(xalign=0)
            label.set_markup(markup)
            label.add_css_class(css)
            label.set_wrap(True)
            label.set_max_width_chars(42)
            label.connect('activate-link', follow)
            box.append(label)

        name = '<b>%s</b>' % esc(found['name'])
        if found['meaning']:
            name += '  <i>%s</i>' % esc(found['meaning'])
        add(name, 'gen-card-name')
        for text in (found['note'], found['reads']):
            if text:
                add(esc(text), 'gen-card-note')
        for row in found['rows']:
            said = ''
            people = row['people']
            for i, (pid, who, ref) in enumerate(people):
                # Six sons in one verse want it once, after the last of them.
                same = i + 1 < len(people) and people[i + 1][2] == ref
                said += (link('who:' + pid, who, 'ink')
                         if gb.fragment(pid) else esc(who))
                if same:
                    said += ', '
                    continue
                # A name keeps its verse on its own line.
                said += '\u00a0\u00a0' + link(
                    'verse:' + '%s|%d|%d' % (ref['book'], ref['chapter'],
                                             ref['verse']),
                    gb.ref_label(ref).replace(' ', '\u00a0'), 'link')
                if i + 1 < len(people):
                    said += ' · '
            add('%s  %s' % (tint(row['label'], 'dim'), said), 'gen-card-row')
        doors = [c for c in gb.charts()
                 if c['page'] and c['structure'] not in ('map', 'witnesses')
                 and c['id'] != self._pages[self._at]
                 and any(found['id'] in gb.chart_people(cid) for cid in
                         (c['id'], c['beside'], *c['with_']) if cid)]
        if doors:
            add('%s  %s' % (tint(_('Also on'), 'dim'),
                            ' · '.join(link('chart:' + c['id'], _(c['title']),
                                            'omit-text') for c in doors)),
                'gen-card-row')
        return box

    # ── printing ───────────────────────────────────────────────────────────
    def can_print(self) -> bool:
        return self._built

    def build_print(self) -> Gtk.PrintOperation:
        """This page's charts, one to a sheet, each as large as it fits."""
        c = gb.chart(self._pages[self._at])
        assert c is not None
        charts = [c['id'], *c['with_']]
        traditions = {a._cid: a._tradition for a in self._areas}
        operation = Gtk.PrintOperation()
        operation.set_job_name(_(c['title']))
        operation.set_n_pages(len(charts))
        operation.set_unit(Gtk.Unit.POINTS)

        def draw(_op, ctx, n):
            cid = charts[n]
            genealogy_paint.paint_sheet(
                ctx.get_cairo_context(), cid, traditions.get(cid, ''),
                ctx.get_width(), ctx.get_height())
        operation.connect('draw-page', draw)
        return operation

    def print_charts(self) -> None:
        root = self._pane.get_root() if self._pane is not None else None
        try:
            self.build_print().run(Gtk.PrintOperationAction.PRINT_DIALOG,
                                   root)
        except Exception:
            # A refused portal, no printers, a cancelled job: none of them
            # is a reason to take the app down.
            _log.exception('printing a genealogy failed')
            toast = getattr(self._pane, '_on_toast', None)
            if toast:
                toast(_('Could not print the charts'))

    def render(self):
        """The PaneContent protocol's entry point. Builds on first show and
        does nothing after: this is a document, not a verse-keyed panel."""
        self.ensure_built()

    def apply_font_size(self, pt: int | None):
        """Match the pane's reading size — the prose through CSS, the charts
        through a paint scale.

        Both halves were missing. `.stone-page` is styled by a provider each
        reader installs on its own widget, and this one never installed it, so
        the prose ignored the setting; and `_font_pt` was stored and never
        read, so `rescale()` rebuilt eight identical plates. At his 23pt the
        document was large type around 13pt charts.

        Each chart works out its own scale from its own allocated width —
        see `ChartArea._lay_out` — because at this point none of them has
        been allocated yet.
        """
        if not pt:
            return
        prose = styles.prose_pt(pt)
        if (self._font_pt, self._prose_pt) == (pt, prose):
            return
        self._font_pt = pt
        self._prose_pt = prose
        self._font_provider.load_from_data(
            f'.stone-page, .gen-card-body {{ font-size: {prose:.1f}pt; }}'
            .encode())
        for area in self._areas:
            area.set_reading_size(pt)

    def rescale(self, *_a):
        """Re-measure everything after a reading-size or theme change.

        The plates are measured with Pango at the size in force when they were
        built, so a font change has to rebuild them — repainting alone would
        draw new glyph sizes into geometry computed for the old ones."""
        for area in self._areas:
            area._refresh()
