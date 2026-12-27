"""creeds_view.py — The Creeds, the pane page.

Each creed is set in sense-lines, one phrase to a line, and every line ends in
a tick. Pick a line (or walk them with Up and Down) and threads run from its
tick to the verses it is drawn from, on a strip that is the whole Bible:
Genesis at the top, Revelation at the foot, each Testament filling half. The
strip stays put while the lines scroll, so the whole Bible is always on
screen and every thread lands. Pick a book on the strip and the lines that
draw on it light instead.

Three kinds of link, drawn three ways: the same words (a solid thread), the
same teaching (a fine one), foretold (dashed). A thread grows a little heavier
with each older witness that cites the verse for the same article. Each
thread ends at its verse's true place; verses sitting close together get
their own labels, fanned out on leaders, so four verses of John 1 read as
four.

Every verse reference goes to the Bible beside the page, the way Scripture in
Stone's chips do. Colour follows the two-accent law: references are accent
(they go to the Bible); nothing on the page is clay.

The detail sits beside the lines when the pane is wide, and opens under the
chosen line when it is not. On a narrow pane the strip turns sideways above
the lines and the threads are not drawn.
"""

from __future__ import annotations

import math
import re

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

import creeds
import motion
import settings
import styles
from a11y import set_accessible_label
from family_card import high_contrast, lift
from gtk_utils import clear_children, text_scale
from i18n import _, book_label, ngettext
from page_markup import curl_quotes

#: Width of the Bible strip, and of the label column beside it.
STRIP_W = 12
#: The run the threads cross between the lines' ticks and the strip; both
#: narrower when the pane is (beside the Bible, in the split).
FIELD_W = 120
LABELS_W = 176
COMPACT_FIELD_W = 44
COMPACT_LABELS_W = 128
#: Least room between two labels, and between a label and the next.
LABEL_GAP = 24
BOOK_GAP = 21
#: The closest two labels may come when there are too many for the strip.
MIN_LABEL_GAP = 22
#: The room left beyond the rail for the scrollbar.
RAIL_END = 14
MIN_BOOK_GAP = 17
#: Below this width the detail opens under the line and the rail narrows;
#: below the second the strip turns sideways and the threads go. The wide
#: rail and the side panel take 681 px together and the lines want about
#: 352 (44 characters), so wide waits for a pane that holds all three: at
#: 880 the lines got 213 px and every title wrapped.
WIDE_SP = 1080
# Medium mode's compact rail + column measures ~428px under Adwaita Sans 11;
# breaking to narrow at 440sp keeps a clean margin with no dead zone.
NARROW_SP = 440
THREAD_MS = 550


def _children(widget: Gtk.Widget):
    c = widget.get_first_child()
    while c is not None:
        yield c
        c = c.get_next_sibling()


def ref_label(link: dict) -> str:
    """A reference in the reader's language, from its canonical book."""
    tail = link['ref'][len(link['book']):].strip()
    return f"{book_label(link['book'])} {tail}"


def fit(items: list[dict], gap: float, least: float, lo: float,
        hi: float) -> list[dict]:
    """Spread the items that fit in lo..hi. Too many at `gap` close up to
    as near as `least`; past that, the ones with the smallest `n` go."""
    if hi < lo or least <= 0:
        return []
    room = int((hi - lo) / least) + 1
    if len(items) > room:
        items = sorted(items, key=lambda it: -it['n'])[:room]
    if len(items) > 1:
        gap = min(gap, (hi - lo) / (len(items) - 1))
    spread(items, gap, lo, hi)
    return items


def spread(items: list[dict], gap: float, lo: float, hi: float) -> None:
    """Give each item a `py` near its `y`, in order, at least `gap` apart,
    each crowded run centred on its true places, all within lo..hi (so
    `gap` must fit them: see `fit`)."""
    items.sort(key=lambda it: it['y'])
    groups: list[dict] = []
    for it in items:
        groups.append({'start': it['y'], 'items': [it]})
        while len(groups) > 1:
            a, b = groups[-2], groups[-1]
            if a['start'] + len(a['items']) * gap <= b['start']:
                break
            a['items'] += b['items']
            groups.pop()
            mean = sum(x['y'] for x in a['items']) / len(a['items'])
            a['start'] = mean - (len(a['items']) - 1) * gap / 2
    floor = lo
    for g in groups:
        g['start'] = max(g['start'], floor)
        floor = g['start'] + len(g['items']) * gap
    ceil = hi
    for g in reversed(groups):
        g['start'] = min(g['start'], ceil - (len(g['items']) - 1) * gap)
        ceil = g['start'] - gap
    for g in groups:
        for k, it in enumerate(g['items']):
            it['py'] = g['start'] + k * gap


def _bezier_length(p0, p1, p2, p3, n=16) -> float:
    total, prev = 0.0, p0
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        x = (u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0]
             + t ** 3 * p3[0])
        y = (u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1]
             + t ** 3 * p3[1])
        total += math.hypot(x - prev[0], y - prev[1])
        prev = (x, y)
    return total


class CreedsPage:
    """The pane subsystem: the creed tabs, the lines, the drawing, the detail."""

    def __init__(self, pane=None):
        self._pane = pane
        self._creed_id = settings.get('creeds_tab') or 'apostles'
        if self._creed_id not in creeds.CREED_IDS:
            self._creed_id = 'apostles'
        self._orig = settings.get('creeds_text') == 'orig'
        self._sel: str | None = None
        self._book: str | None = None
        self._hot: str | None = None
        self._focus_ref: str | None = None
        self._wide = True
        self._narrow = False
        self._text_k = 1.0
        self._progress = 1.0
        self._anim = None
        self._rows: dict[str, Gtk.Button] = {}
        self._texts: dict[str, Gtk.Label] = {}
        self._geo: dict | None = None
        self._layout_pending = False
        self._layout_idle = 0
        self._paint_clock: Gdk.FrameClock | None = None
        self._paint_handler = 0
        self._reveal_idle = 0
        self._lines_dirty = True
        self._line_h: dict[str, float] = {}
        self._inline: Gtk.Widget | None = None
        self._suppress_tab_detail = False
        # The line to scroll to once the lines settle, and the line to keep
        # where it stands on screen while they do (its id, its y in the view).
        self._bring: str | None = None
        self._hold: tuple[str, float] | None = None
        self._in_view_timer = 0
        self._settle_clock: Gdk.FrameClock | None = None
        self._settle_handler = 0
        self._built = False
        self._font_pt = 0.0
        self._chips: dict[str, Gtk.Button] = {}

        self._scope_class = f'creeds-page-{id(self)}'
        self._font_provider = Gtk.CssProvider()
        self._provider_display: Gdk.Display | None = None
        self.widget = Adw.BreakpointBin()
        self.widget.add_css_class(self._scope_class)
        self.widget.set_size_request(300, 200)
        # One breakpoint is in force at a time, the last added that matches;
        # so the page's width is read from which one that is.
        self._bp_medium = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {WIDE_SP}sp'))
        self._bp_narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {NARROW_SP}sp'))
        self.widget.add_breakpoint(self._bp_medium)
        self.widget.add_breakpoint(self._bp_narrow)
        self.widget.connect('notify::current-breakpoint', self._on_breakpoint)
        self._dpi_handler = 0
        self._hc_handler = 0
        self.widget.connect('realize', self._on_realize)
        self.widget.connect('unmap', self._on_unmap)
        self.widget.connect('unrealize', self._on_unrealize)

    # ── building ─────────────────────────────────────────────────────────

    def _build(self):
        self._built = True
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # The four creeds in the app's page switcher, and the text switch.
        names = (('apostles', _('Apostles')), ('nicene', _('Nicene')),
                 ('chalcedon', _('Chalcedonian')),
                 ('athanasian', _('Athanasian')))
        self._tabs = _switcher(names)
        self._tabs.set_active_name(self._creed_id)
        self._tabs.connect('notify::active-name', self._on_tab)
        # The same four in two rows, for a pane too narrow to spell them out
        # in one. `_tabs` holds the choice; these follow it and set it.
        self._pairs = (_switcher(names[:2]), _switcher(names[2:]))
        pairs = _vbox(0, 'creeds-pairs')
        for group in self._pairs:
            group.set_halign(Gtk.Align.CENTER)
            group.connect('notify::active-name', self._on_pair)
            pairs.append(group)
        self._sync_pairs()
        self._switch = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self._switch.add_named(self._tabs, 'row')
        self._switch.add_named(pairs, 'pairs')
        self._text_en = Gtk.ToggleButton(label=_('English'))
        self._text_orig = Gtk.ToggleButton(label=_('Latin'))
        self._text_orig.set_group(self._text_en)
        for b in (self._text_en, self._text_orig):
            b.add_css_class('flat')
            b.add_css_class('family-pill')
        (self._text_orig if self._orig else self._text_en).set_active(True)
        self._text_orig.connect('toggled', self._on_text)
        text_box = Gtk.Box(spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)
        text_box.append(self._text_en)
        text_box.append(self._text_orig)
        copy = Gtk.Button(icon_name='scriptura-edit-copy-symbolic',
                          tooltip_text=_('Copy this creed'))
        copy.add_css_class('flat')
        copy.add_css_class('creeds-copy')
        set_accessible_label(copy, _('Copy this creed'))
        copy.connect('clicked', self._on_copy)
        text_box.append(copy)
        bar = Gtk.CenterBox()
        bar.add_css_class('page-head')
        self._head = bar
        bar.set_center_widget(self._switch)
        root.append(bar)

        body = Gtk.Box()
        body.set_vexpand(True)
        root.append(body)

        # The page: header, the key, the lines with their drawing.
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        page.set_margin_start(20)
        page.set_margin_end(20)
        page.set_margin_top(12)
        page.set_margin_bottom(40)
        self._title = Gtk.Label(xalign=0, wrap=True)
        self._title.add_css_class('creeds-title')
        self._origin = Gtk.Label(xalign=0, wrap=True)
        self._origin.add_css_class('creeds-origin')
        self._origin_cite = Gtk.Label(xalign=0, wrap=True)
        self._origin_cite.add_css_class('creeds-cite')
        self._sources = Gtk.Label(xalign=0, wrap=True)
        self._sources.add_css_class('creeds-cite')
        self._facts = Gtk.Label(xalign=0, wrap=True)
        self._facts.add_css_class('creeds-facts')
        for lab in (self._origin, self._origin_cite, self._sources):
            _selectable(lab)
        # The switch sits beside the title where there is room and under it
        # where there is not: side by side, a long title and a long switch
        # (Russian's) were wider than the column and pushed the page past
        # the window's edge.
        head = Adw.WrapBox(child_spacing=12, line_spacing=4,
                           justify=Adw.JustifyMode.SPREAD)
        head.append(self._title)
        head.append(text_box)
        page.append(head)
        page.append(self._origin)
        page.append(self._origin_cite)
        page.append(self._sources)
        page.append(self._facts)
        page.append(self._key())
        hint = Gtk.Label(
            label=_('Pick a line, or move with Up and Down, to follow its '
                    'threads to the verses it comes from. Pick a book on the '
                    'strip to light the lines that rest on it.'),
            xalign=0, wrap=True)
        hint.add_css_class('creeds-hint')
        page.append(hint)
        # The side panel says the same when it shows.
        self._hint = hint

        # Sideways strip, for a narrow pane.
        self._hstrip = Gtk.DrawingArea()
        self._hstrip.set_content_height(40)
        self._hstrip.set_draw_func(self._draw_hstrip)
        self._hstrip.set_visible(False)
        self._hstrip.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self._hstrip.connect('resize', self._on_area_resize)
        page.append(self._hstrip)

        self._lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._lines.add_css_class('creeds-lines')
        self._lines.set_valign(Gtk.Align.START)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self._lines.add_controller(keys)
        page.append(self._lines)

        # What the side panel says before a line is picked, for the panes
        # that have no side panel: folded, after the creed.
        self._about = _vbox(0, 'creeds-about')
        self._about_fold = Gtk.Button(halign=Gtk.Align.START)
        for css in ('flat', 'family-root-toggle', 'family-read-fold'):
            self._about_fold.add_css_class(css)
        inner = Gtk.Box(spacing=6)
        inner.append(Gtk.Image(icon_name='scriptura-pan-end-symbolic'))
        inner.append(Gtk.Label(label=_('About this page')))
        self._about_fold.set_child(inner)
        self._about_fold.connect('clicked', self._on_about)
        self._about.append(self._about_fold)
        self._about_body: Gtk.Widget | None = None
        page.append(self._about)

        scroll = Gtk.ScrolledWindow()
        scroll.set_hexpand(True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp(maximum_size=740, tightening_threshold=560)
        clamp.set_child(page)
        clamp.set_hexpand(True)
        # The scroller runs under the rail to the panel's edge, so its bar
        # sits there, not in the middle of the page; this keeps the room.
        self._rail_room = Gtk.Box()
        content = Gtk.Box()
        self._content = content
        content.append(clamp)
        content.append(self._rail_room)
        scroll.set_child(content)
        scroll.get_vadjustment().connect('value-changed', self._on_scrolled)
        scroll.get_vadjustment().connect('changed', self._on_lines_resized)
        self._scroll = scroll

        # The strip stays put while the lines scroll: the whole Bible is on
        # screen at every place in the creed, so every thread lands. Beside
        # it, the verse labels; before it, the run the threads cross. It
        # lies over the scroller, short of its edge, clear of the bar.
        self._rail = Gtk.Box(halign=Gtk.Align.END, margin_end=RAIL_END)
        self._field = Gtk.Box()
        self._rail.append(self._field)
        self._strip = Gtk.Box(width_request=STRIP_W)
        self._rail.append(self._strip)
        self._labels = Gtk.Fixed()
        self._rail.append(self._labels)
        # The rail is over the scroller, not in it; a wheel over it still
        # moves the lines.
        wheel = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect('scroll', self._on_rail_scroll)
        self._rail.add_controller(wheel)

        self._overlay = Gtk.Overlay()
        self._overlay.set_hexpand(True)
        self._overlay.set_child(scroll)
        self._area = Gtk.DrawingArea()
        self._area.set_can_target(False)
        self._area.set_draw_func(self._draw)
        self._area.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self._area.connect('resize', self._on_area_resize)
        self._overlay.add_overlay(self._area)
        self._overlay.add_overlay(self._rail)
        body.append(self._overlay)

        # The detail, beside the lines on a wide pane.
        self._side = Gtk.ScrolledWindow()
        self._side.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._side.set_size_request(360, -1)
        # Set, so no child's expand (the author label's) can widen the panel.
        self._side.set_hexpand(False)
        self._side.add_css_class('creeds-side')
        body.append(self._side)

        esc = Gtk.EventControllerKey()
        esc.connect('key-pressed', self._on_escape)
        root.add_controller(esc)
        self.widget.set_child(root)
        if not self._font_pt and self._pane is not None:
            pt = getattr(self._pane, '_font_size', 0)
            if pt:
                self.apply_font_size(pt)
        self._apply_width()
        self._load()

    def _key(self) -> Gtk.Widget:
        """The key: the three threads, a heavier one, the two marks."""
        box = Adw.WrapBox(child_spacing=16, line_spacing=6)
        box.add_css_class('creeds-key')
        box.set_margin_top(10)
        box.set_margin_bottom(4)

        swatch = _swatch

        def heavier(cr, ink):
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.9)
            for x0, x1, w in ((1, 11, 1.0), (15, 25, 2.3)):
                cr.set_line_width(w)
                cr.move_to(x0, 5)
                cr.line_to(x1, 5)
                cr.stroke()

        items = ((_THREAD['w'], _('Same words')),
                 (_THREAD['t'], _('Same teaching')),
                 (_THREAD['f'], _('Foretold')),
                 (heavier, _('Heavier: more witnesses')))
        for draw, text in items:
            item = Gtk.Box(spacing=6)
            item.append(swatch(draw))
            item.append(Gtk.Label(label=text))
            box.append(item)
        for wrap, sample, text in ((_coined, _('word'),
                                    _('A word the Church chose')),
                                   (_disputed, _('words'), _('Disputed'))):
            item = Gtk.Box(spacing=6)
            s = Gtk.Label(use_markup=True)
            s.set_markup(wrap(GLib.markup_escape_text(sample)))
            s.add_css_class('creeds-key-sample')
            item.append(s)
            item.append(Gtk.Label(label=text))
            box.append(item)
        return box

    # ── the creed shown ──────────────────────────────────────────────────

    def _load(self, show_detail: bool = True):
        c = creeds.creed(self._creed_id) or {}
        self._creed = c
        self._phrases = creeds.phrases(self._creed_id)
        self._byid = {p['id']: p for p in self._phrases}
        self._all = [(p, link) for p in self._phrases for link in p['links']]
        self._books: dict[str, list] = {}
        for p, link in self._all:
            self._books.setdefault(link['book'], []).append((p, link))
        self._verses: dict[str, dict] = {}
        for p, link in self._all:
            v = self._verses.setdefault(link['ref'], {'link': link, 'lines': set()})
            v['lines'].add(p['id'])
        self._sel = self._book = self._hot = None
        self._geo = None
        self._stop_anim()
        self._stop_bringing()
        self._scroll.get_vadjustment().set_value(0)
        self._title.set_label(
            curl_quotes(_(creeds.TITLES.get(self._creed_id, ''))))
        if self._pane is not None:
            self._pane._place_changed()
        origin = c.get('origin') or {}
        self._origin.set_label(_quoted(origin.get('text', '')))
        self._origin_cite.set_label(origin.get('cite', ''))
        self._sources.set_label(creeds.sources(self._creed_id))
        self._text_orig.set_label(_('Greek') if c.get('orig') == 'grc'
                                  else _('Latin'))
        self._set_facts()
        self._render_lines()
        self._show_about(False)
        if show_detail:
            self._show_detail()

    def _set_facts(self):
        links = len(self._all)
        older = sum(1 for _p, link in self._all
                    if any(w != 'Word match' for w in link['witness']))
        books = len(self._books)
        disputed = sum(1 for p in self._phrases if p.get('disputed'))
        parts = [
            ngettext('{n} link to Scripture', '{n} links to Scripture',
                     links).format(n=links),
            ngettext('{n} book', '{n} books', books).format(n=books),
            ngettext('{n} cited by a witness',
                     '{n} cited by a witness', older).format(n=older),
        ]
        if disputed:
            parts.append(ngettext('{n} disputed line', '{n} disputed lines',
                                  disputed).format(n=disputed))
        # Each fact keeps to one line; the line breaks between them.
        self._facts.set_label('   '.join(p.replace(' ', '\u00a0')
                                         for p in parts))

    def _line_markup(self, p: dict) -> tuple[str, bool]:
        """The line's text as markup, with the words the Church chose and the
        disputed words marked; and whether the line is missing here."""
        if self._orig:
            text = p.get('orig', '')
            if not text:
                return (GLib.markup_escape_text(
                    _('[not in the Greek]') if self._creed.get('orig') == 'grc'
                    else _('[not in the Latin]')), True)
            coined = [w for w, _g in p.get('coined', [])]
            disp = p.get('disp_orig')
            stems = [_fold(w)[:6] for w in coined]
            words = []
            for w in text.split(' '):
                esc = GLib.markup_escape_text(w)
                core = w.strip(':;,.()')
                if core and any(_fold(core).startswith(s) for s in stems):
                    esc = esc.replace(GLib.markup_escape_text(core),
                                      _coined(GLib.markup_escape_text(core)), 1)
                words.append(esc)
            s = ' '.join(words)
        else:
            text = p['en'].strip()
            coined = (self._creed.get('coined_en') or {}).get(p['id'], [])
            disp = p.get('disp_en')
            s = GLib.markup_escape_text(text)
            for w in coined:
                s = _replace_words(s, GLib.markup_escape_text(w), _coined)
        if p.get('disputed'):
            if disp:
                s = s.replace(GLib.markup_escape_text(disp),
                              _disputed(GLib.markup_escape_text(disp)), 1)
            else:
                s = _disputed(s)
        return s, False

    def _render_lines(self):
        clear_children(self._lines)
        self._rows.clear()
        self._texts.clear()
        self._line_h.clear()
        self._inline = None
        self._lines_dirty = True
        sections = dict((n, name) for n, name in (self._creed.get('sections') or []))
        greek = self._orig and self._creed.get('orig') == 'grc'
        self._lines.remove_css_class('creeds-greek')
        if greek:
            self._lines.add_css_class('creeds-greek')
        unit = creeds.UNITS.get(self._creed_id, 'article')
        every = unit != 'article'      # each line its own number
        for p in self._phrases:
            if p['first'] and p['art'] in sections:
                head = Gtk.Label(label=_(sections[p['art']]), xalign=0)
                head.add_css_class('creeds-section')
                self._lines.append(head)
            markup, absent = self._line_markup(p)
            num = Gtk.Label(label=str(p['art']) if p['first'] else '',
                            xalign=0, yalign=0)
            num.add_css_class('creeds-num')
            num.set_size_request(26, -1)
            text = Gtk.Label(xalign=0, wrap=True, use_markup=True)
            text.set_markup(markup)
            text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            # Bounds the column's natural width. The expand gives the label
            # the row: without it GTK sizes a wrapped label to the narrowest
            # width that keeps its line count, so every line broke elsewhere.
            text.set_max_width_chars(44)
            text.set_hexpand(True)
            text.add_css_class('creeds-text')
            if absent:
                text.add_css_class('creeds-absent')
            box = Gtk.Box(spacing=4)
            box.append(num)
            box.append(text)
            # A toggle to a screen reader, which can then say it is chosen.
            btn = Gtk.Button(child=box,
                             accessible_role=Gtk.AccessibleRole.TOGGLE_BUTTON)
            btn.add_css_class('flat')
            btn.add_css_class('creeds-line')
            if p['first'] and not every:
                btn.add_css_class('creeds-article-start')
            label = {'verse': _('Verse {n}: {text}'),
                     'line': _('Line {n}: {text}')}.get(
                unit, _('Article {n}: {text}')).format(
                n=p['art'], text=text.get_text())
            if p.get('disputed'):
                label += ' ' + _('(disputed)')
            set_accessible_label(btn, label)
            btn.connect('clicked', self._on_line, p['id'])
            motion_ctl = Gtk.EventControllerMotion()
            motion_ctl.connect('enter', self._on_enter, p['id'])
            motion_ctl.connect('leave', self._on_leave, p['id'])
            btn.add_controller(motion_ctl)
            self._lines.append(btn)
            self._rows[p['id']] = btn
            self._texts[p['id']] = text
        self._queue_layout()

    # ── choosing ─────────────────────────────────────────────────────────

    def render(self):
        """Show the page (called when a pane turns to The Creeds)."""
        if not self._built:
            self._build()
        else:
            self._queue_layout()

    def apply_font_size(self, pt: float):
        """The creed's lines look as large as the reader's Bible; the rest
        is sized in styles.py."""
        if not pt:
            return
        greek = pt * styles.script_scale(pt)
        pt = styles.prose_pt(pt, 'x')      # the creed is in English
        if pt == self._font_pt:
            return
        self._font_pt = pt
        self._font_provider.load_from_string(
            f'.{self._scope_class} .creeds-text {{ font-size: {pt:.1f}pt; }} '
            f'.{self._scope_class} .creeds-greek .creeds-text '
            f'{{ font-size: {greek:.1f}pt; }}')
        self._attach_font_provider()
        self._line_h.clear()
        self._lines_dirty = True
        self._queue_layout()

    def _attach_font_provider(self):
        if self._provider_display is not None or not self._font_pt:
            return
        display = self.widget.get_display() or Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self._font_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self._provider_display = display

    def _detach_font_provider(self):
        if self._provider_display is not None:
            Gtk.StyleContext.remove_provider_for_display(
                self._provider_display, self._font_provider)
            self._provider_display = None

    def select_line(self, pid: str | None, ref: str | None = None, *,
                    toggle: bool = True):
        """Pick a line (or put it down, picked twice); `ref` picks one of its
        verses in the detail."""
        if pid is not None and pid not in self._byid:
            return
        if toggle and pid is not None and pid == self._sel and ref is None:
            pid = None
        self._book = None
        self._hot = None
        self._sel = pid
        self._focus_ref = ref
        self._animate()
        self._show_detail()
        self._queue_layout()

    def _on_line(self, _btn, pid):
        # The verses of the line chosen before may close above this one: it
        # stays under the pointer.
        self._bring = None
        self._hold_line(pid)
        self.select_line(pid)

    def _pick(self, pid: str, ref: str | None = None):
        """Pick a line from somewhere else on the page, and go to it."""
        self.select_line(pid, ref, toggle=False)
        self._hold = None
        self._want_in_view(pid)

    def select_book(self, name: str | None):
        if name is not None and name not in self._books:
            return
        self._sel = None
        self._hot = None
        self._book = None if name == self._book else name
        self._animate()
        self._show_detail()
        self._queue_layout()
        if self._book and not self._wide:     # its lines open under the first
            self._want_in_view(self._books[self._book][0][0]['id'])

    def show_line(self, creed_id: str, pid: str):
        """Open the page at a line (the reading view's mark asks for this)."""
        if not self._built:
            self._build()
        if creed_id != self._creed_id and creed_id in creeds.CREED_IDS:
            self._suppress_tab_detail = True
            try:
                self._tabs.set_active_name(creed_id)   # → _on_tab loads it
            finally:
                self._suppress_tab_detail = False
        if pid not in self._byid:
            return
        self._pick(pid)
        btn = self._rows.get(pid)
        if btn is not None:
            self._schedule_reveal(btn)

    def current_creed(self) -> str:
        return str(self._creed_id)

    def _schedule_reveal(self, widget: Gtk.Widget):
        self._cancel_reveal()
        self._reveal_idle = GLib.idle_add(self._reveal, widget)

    def _cancel_reveal(self):
        if self._reveal_idle:
            GLib.source_remove(self._reveal_idle)
            self._reveal_idle = 0

    def _reveal(self, btn):
        self._reveal_idle = 0
        if btn.get_mapped() and btn.get_root() is not None:
            btn.grab_focus()
        return GLib.SOURCE_REMOVE

    def _on_tab(self, group, _pspec):
        cid = group.get_active_name()
        if not cid or cid == self._creed_id:
            return
        self._creed_id = cid
        self._sync_pairs()
        settings.put('creeds_tab', cid)
        self._load(show_detail=not self._suppress_tab_detail)

    def _on_text(self, btn):
        self._orig = btn.get_active()
        settings.put('creeds_text', 'orig' if self._orig else 'en')
        self._render_lines()
        if not self._wide and (self._sel or self._book):
            self._show_detail()
            if self._sel:
                self._want_in_view(self._sel)

    def _on_copy(self, btn):
        btn.get_clipboard().set(
            creeds.plain_text(self._creed_id, original=self._orig))
        root = self.widget.get_root()
        if hasattr(root, '_toast'):
            root._toast(_('Copied'))

    def _on_pair(self, group, _pspec):
        cid = group.get_active_name()
        if cid:
            self._tabs.set_active_name(cid)

    def _sync_pairs(self):
        for group in self._pairs:
            here = group.get_toggle_by_name(self._creed_id) is not None
            if not here:
                group.set_active(Gtk.INVALID_LIST_POSITION)
            elif group.get_active_name() != self._creed_id:
                group.set_active_name(self._creed_id)

    def _fit_tabs(self):
        """One row of names where they fit whole, else two rows of two."""
        room = self._head.get_width()
        if room <= 0:
            return
        need = self._tabs.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        self._switch.set_visible_child_name(
            'pairs' if self._narrow and need > room else 'row')

    def _on_about(self, _btn):
        self._show_about(self._about_body is None)

    def _show_about(self, opened: bool):
        if self._about_body is not None:
            self._about.remove(self._about_body)
            self._about_body = None
        if opened:
            self._about_body = self._opening()
            self._about.append(self._about_body)
            self._about_fold.add_css_class('open')
        else:
            self._about_fold.remove_css_class('open')
        # EXPANDED is boolean-or-undefined, held as an int.
        self._about_fold.update_state([Gtk.AccessibleState.EXPANDED],
                                      [int(opened)])

    def _on_enter(self, _ctl, _x, _y, pid):
        if self._sel or self._book or self._narrow:
            return
        self._hot = pid
        self._queue_layout()

    def _on_leave(self, _ctl, pid):
        if self._hot == pid:
            self._hot = None
            self._queue_layout()

    def _on_key(self, _ctl, keyval, _code, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if keyval not in (Gdk.KEY_Up, Gdk.KEY_Down):
            return False
        root = self.widget.get_root()
        focus = root.get_focus() if root is not None else None
        if (self._inline is not None and focus is not None
                and (focus is self._inline or focus.is_ancestor(self._inline))):
            return False
        cur = self._sel
        for pid, btn in self._rows.items():
            if focus is not None and (focus is btn or focus.is_ancestor(btn)):
                cur = pid
        if cur is None:
            return False
        ids = [p['id'] for p in self._phrases]
        if cur not in ids:
            return False
        i = ids.index(cur) + (1 if keyval == Gdk.KEY_Down else -1)
        if not 0 <= i < len(ids):
            return True
        if not self._wide:
            # The next line stands just under or over the last one, once that
            # one's verses have closed.
            self._hold_line(cur)
        self.select_line(ids[i], toggle=False)
        self._rows[ids[i]].grab_focus()
        if not self._wide:
            self._want_in_view(ids[i])
        return True

    def _on_escape(self, _ctl, keyval, _code, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if keyval != Gdk.KEY_Escape or not (self._sel or self._book):
            return False
        pid = self._sel
        self.select_line(None) if self._sel else self.select_book(None)
        if pid in self._rows:
            self._rows[pid].grab_focus()
            if not self._wide:
                self._want_in_view(pid)
        return True

    def _on_breakpoint(self, bin_, _pspec):
        bp = bin_.get_current_breakpoint()
        self._wide = bp is None
        self._narrow = bp is self._bp_narrow
        if not self._built:
            return
        self._apply_width()
        self._show_detail()
        self._queue_layout()
        # The lines reflowed (a verse just split the window, say): keep the
        # chosen one in view.
        if self._sel:
            self._want_in_view(self._sel)

    def _want_in_view(self, pid: str):
        """Bring a line into view, and again each time the lines' height
        settles further (a creed just loaded, the page just narrowed) for a
        second; past that the reader's own scrolling is left alone."""
        self._bring = pid
        self._start_settling()

    def _hold_line(self, pid: str):
        """Keep a line where it stands in the view while what is above it
        opens or closes. Called before the change."""
        y = self._line_y(pid)
        if y is not None:
            self._hold = (pid, y - self._scroll.get_vadjustment().get_value())
            self._start_settling()

    def _start_settling(self):
        if self._in_view_timer:
            GLib.source_remove(self._in_view_timer)
        self._in_view_timer = GLib.timeout_add(1000, self._on_in_view_timeout)
        self._queue_settle()

    def _on_in_view_timeout(self):
        self._in_view_timer = 0
        # A frame that is late still gets its scroll; it is then the last.
        if not self._settle_handler:
            self._stop_bringing()
        return GLib.SOURCE_REMOVE

    def _stop_bringing(self):
        self._bring = self._hold = None
        if self._in_view_timer:
            GLib.source_remove(self._in_view_timer)
            self._in_view_timer = 0
        self._cancel_settle()

    def _on_lines_resized(self, _adj):
        self._lines_dirty = True
        if self._bring or self._hold:
            self._queue_settle()

    def _queue_settle(self):
        """Scroll once the lines have been laid out, in the same frame. The
        scroller's `changed` comes in the middle of a layout, when the lines
        still stand at their old places: read there, a line under one whose
        verses had just closed was scrolled to where it used to be."""
        clock = self.widget.get_frame_clock() if self.widget.get_mapped() \
            else None
        if clock is None or self._settle_handler:
            return
        self._settle_clock = clock
        self._settle_handler = clock.connect_after('layout', self._on_settle)
        clock.request_phase(Gdk.FrameClockPhase.LAYOUT)

    def _cancel_settle(self):
        if self._settle_clock is not None and self._settle_handler:
            self._settle_clock.disconnect(self._settle_handler)
        self._settle_clock = None
        self._settle_handler = 0

    def _on_settle(self, _clock):
        self._cancel_settle()
        self._settle()
        if not self._in_view_timer:
            self._stop_bringing()

    def _settle(self):
        if self._hold is not None:
            pid, at = self._hold
            y = self._line_y(pid)
            if y is not None:
                adj = self._scroll.get_vadjustment()
                adj.set_value(y - at)
        if self._bring in self._rows:
            self._keep_in_view(self._rows[self._bring])

    def _line_y(self, pid: str) -> float | None:
        """Where a line's top stands on the page, whatever the scroll."""
        btn = self._rows.get(pid)
        if btn is None:
            return None
        ok, b = btn.compute_bounds(self._content)
        return b.get_y() if ok else None

    def _keep_in_view(self, btn):
        """Scroll so the line sits a third of the way down, unless it is
        already well inside the view; focus stays where it is."""
        ok, b = btn.compute_bounds(self._content)
        if not ok:
            return
        adj = self._scroll.get_vadjustment()
        top, page = adj.get_value(), adj.get_page_size()
        margin = page / 6
        if top + margin <= b.get_y() <= top + page - margin - b.get_height():
            return
        adj.set_value(min(max(0, b.get_y() - page / 3),
                          adj.get_upper() - page))

    def _on_realize(self, _w):
        self._attach_font_provider()
        gs = Gtk.Settings.get_default()
        if gs is not None and not self._dpi_handler:
            self._dpi_handler = gs.connect(
                'notify::gtk-xft-dpi', self._on_text_scale)
        if not self._hc_handler:
            self._hc_handler = Adw.StyleManager.get_default().connect(
                'notify::high-contrast', self._on_high_contrast)

    def _on_unmap(self, _w):
        self._cancel_layout()
        self._cancel_reveal()
        self._stop_anim()
        self._stop_bringing()

    def _on_unrealize(self, _w):
        self._on_unmap(_w)
        self._detach_font_provider()
        if self._dpi_handler:
            gs = Gtk.Settings.get_default()
            if gs is not None:
                gs.disconnect(self._dpi_handler)
            self._dpi_handler = 0
        if self._hc_handler:
            Adw.StyleManager.get_default().disconnect(self._hc_handler)
            self._hc_handler = 0

    def _on_high_contrast(self, *_a):
        if self._built:
            self._area.queue_draw()
            self._hstrip.queue_draw()

    def _on_text_scale(self, *_a):
        # The desktop's Large Text switched while the page is up.
        if self._built:
            self._line_h.clear()
            self._lines_dirty = True
            self._apply_width()
            self._queue_layout()

    def _on_area_resize(self, *_a):
        self._lines_dirty = True
        self._queue_layout()

    def _apply_width(self):
        self._hstrip.set_visible(self._narrow)
        if self._narrow:
            self._head.add_css_class('narrow')
        else:
            self._head.remove_css_class('narrow')
        for w in (self._rail, self._rail_room, self._area):
            w.set_visible(not self._narrow)
        field, labels = ((FIELD_W, LABELS_W) if self._wide
                         else (COMPACT_FIELD_W, COMPACT_LABELS_W))
        # The labels are text, and grow with the desktop's Large Text; the
        # column has to grow with them. `_set_labels_w` widens it further
        # if a label still does not fit.
        self._text_k = text_scale(self.widget)
        self._field.set_size_request(field, -1)
        self._set_labels_w(round(labels * self._text_k))

    def _set_labels_w(self, labels: int):
        """Size the label column, and the room kept for the rail beside the
        lines. The rail sits at the end of the page, so a column wider than
        planned pushes the strip left under the threads drawn for it."""
        field = self._field.get_size_request()[0]
        self._labels.set_size_request(labels, -1)
        self._rail_room.set_size_request(field + STRIP_W + labels + RAIL_END, -1)
        self._side.set_visible(self._wide)
        self._hint.set_visible(not self._wide)
        self._about.set_visible(not self._wide)

    # ── the detail ───────────────────────────────────────────────────────

    def _show_detail(self):
        """Put the detail where it belongs: beside the lines on a wide pane,
        under the chosen line on a narrow one."""
        old = getattr(self, '_inline', None)
        if old is not None and old.get_parent() is not None:
            self._lines.remove(old)
        self._inline = None
        body = self._detail()
        if self._wide:
            self._side.set_child(body)
            self._side.get_vadjustment().set_value(0)
            self._side.set_visible(True)
        else:
            self._side.set_child(None)
            self._side.set_visible(False)
            anchor = None
            if self._sel:
                anchor = self._rows.get(self._sel)
            elif self._book:
                first = self._books[self._book][0][0]['id']
                anchor = self._rows.get(first)
            if anchor is not None and body is not None:
                body.add_css_class('creeds-inline')
                self._lines.insert_child_after(body, anchor)
                self._inline = body
        if body is not None and self._focus_ref:
            ref, self._focus_ref = self._focus_ref, None
            chip = self._chips.get(ref)
            if chip is not None:
                self._schedule_reveal(chip)

    def _detail(self) -> Gtk.Widget | None:
        if self._book:
            return self._book_detail(self._book)
        if not self._sel:
            if not self._wide:
                return None
            return self._opening()
        p = self._byid[self._sel]
        box = _vbox(14, 'creeds-detail')
        self._chips = {}
        total = len(self._creed.get('articles', []))
        kicker = {'verse': _('Verse {n} of {total}'),
                  'line': _('Line {n} of {total}')}.get(
            creeds.UNITS.get(self._creed_id, 'article'),
            _('Article {n} of {total}'))
        box.append(_label(kicker.format(n=p['art'], total=total),
                          'creeds-kicker'))
        # Under its line, the card leaves out the text the line has just said.
        said = None if self._wide else 'orig' if self._orig else 'en'
        if said != 'en':
            box.append(_text(p['en'].strip(), 'creeds-phrase'))
        if p.get('orig') and said != 'orig':
            o = _text(p['orig'], 'creeds-orig')
            if self._creed.get('orig') == 'grc':
                o.add_css_class('creeds-greek-text')
            box.append(o)
        if p.get('disputed'):
            flag = Gtk.Label(label=_('Disputed'))
            flag.add_css_class('creeds-flag')
            flag.set_halign(Gtk.Align.START)
            box.append(flag)
        for q in p.get('quotes', []):
            box.append(_quotation(q))
        if p.get('see'):
            see = Gtk.Button(halign=Gtk.Align.START, child=_label(
                _('Schaff on this warning: see verse {n}').format(n=p['see']),
                'creeds-ui'))
            see.add_css_class('flat')
            see.add_css_class('creeds-see')
            see.connect('clicked', lambda _b, i=p['see']: self._pick(i))
            box.append(see)
        if p.get('note'):
            box.append(_text(p['note'], 'creeds-body'))
        if p.get('old'):
            old = _vbox(2, 'creeds-old')
            old.append(_label(_('Old words'), 'creeds-section-head'))
            for word, meaning in p['old']:
                w = Gtk.Label(xalign=0, wrap=True, use_markup=True)
                w.set_markup(f'<b>{GLib.markup_escape_text(word)}</b>  '
                             f'{GLib.markup_escape_text(meaning)}')
                w.add_css_class('creeds-old-word')
                old.append(w)
            box.append(old)
        for word, gloss in p.get('coined', []):
            where = (_('Not in the New Testament.')
                     if self._creed.get('orig') == 'grc'
                     else _('Not in the Latin Bible.'))
            c = Gtk.Label(xalign=0, wrap=True, use_markup=True)
            # A gloss that quotes a word already ('uncreate, “uncreated”')
            # is not quoted again.
            said = (gloss if '“' in gloss else f'“{gloss}”')
            c.set_markup(f'<b>{GLib.markup_escape_text(word)}</b> '
                         f'{GLib.markup_escape_text(said)}. '
                         f'{GLib.markup_escape_text(where)}')
            c.add_css_class('creeds-coined-note')
            box.append(c)
        for kind in ('w', 't', 'f'):
            links = [link for link in p['links'] if link['kind'] == kind]
            if not links:
                continue
            box.append(_label(f"{_(creeds.KIND_NAMES[kind])} · {len(links)}",
                              'creeds-section-head'))
            for link in links:
                box.append(self._link_card(link, self._chips))
        art: dict = next((a for a in self._creed.get('articles', [])
                    if a['n'] == p['art']), {})
        for lo in art.get('left_out', []):
            left = _vbox(6, 'creeds-left-out')
            left.append(_label(_('Left out: {ref}').format(
                ref=ref_label({'ref': lo['ref'],
                               'book': lo['ref'].rsplit(' ', 1)[0]})),
                'creeds-section-head'))
            left.append(_text(lo['note'], 'creeds-body'))
            left.append(_text(lo['text'], 'creeds-verse'))
            box.append(left)
        return box

    def _opening(self) -> Gtk.Widget:
        """Before a line is picked: why the Scripture, how to read the
        threads (each with a line of this creed to try), who the witnesses
        are."""
        opening = creeds.data().get('opening', {})
        box = _vbox(10, 'creeds-detail')
        box.append(_label(_('Proved by Scripture'), 'creeds-kicker'))
        for q in opening.get('why', []):
            if self._creed_id in q.get('of', creeds.CREED_IDS):
                box.append(_quotation(q))

        head = _label(_('Reading the threads'), 'creeds-kicker')
        head.set_margin_top(12)
        box.append(head)
        for kind in ('w', 't', 'f'):
            row = Gtk.Box(spacing=10)
            sw = _swatch(_THREAD[kind])
            sw.set_valign(Gtk.Align.START)
            sw.set_margin_top(5)
            row.append(sw)
            col = _vbox(2, 'creeds-reading')
            col.append(_label(_(creeds.KIND_NAMES[kind]), 'creeds-ui'))
            pid, ref = EXAMPLES[self._creed_id][kind]
            p = self._byid.get(pid)
            if p is not None:
                text = Gtk.Label(xalign=0, wrap=True)
                text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                text.set_label('“{line}” · {ref}'.format(
                    line=curl_quotes(p['en'].strip().rstrip(',;:.')),
                    ref=ref_label({'ref': ref,
                                   'book': ref.rsplit(' ', 1)[0]})))
                ex = Gtk.Button(child=text)
                ex.add_css_class('flat')
                ex.add_css_class('creeds-example')
                ex.set_tooltip_text(_('Show this line'))
                ex.connect('clicked',
                           lambda _b, i=pid, r=ref: self._pick(i, r))
                col.append(ex)
            row.append(col)
            box.append(row)

        if opening.get('words'):
            head = _label(_('Words the Church chose'), 'creeds-kicker')
            head.set_margin_top(12)
            box.append(head)
            box.append(_quotation(opening['words']))

        head = _label(_('The witnesses'), 'creeds-kicker')
        head.set_margin_top(12)
        box.append(head)
        named = {w for _p, link in self._all for w in link['witness']}
        for w in _WITNESS_ORDER:
            if w in named:
                box.append(_label(_WITNESS_FULL[w], 'creeds-witness-line'))
        if self._wide:      # elsewhere the hint stands above the lines
            box.append(_label(_('Pick a line to begin. Up and Down move '
                                'between lines; Esc clears the choice.'),
                              'creeds-hint'))
        return box

    def _link_card(self, link: dict, chips: dict) -> Gtk.Widget:
        card = _vbox(6, 'creeds-link')
        top = Gtk.Box(spacing=8)
        chip = Gtk.Button(label=ref_label(link))
        chip.add_css_class('flat')
        chip.add_css_class('creeds-ref')
        chip.set_tooltip_text(_('Open in the Bible'))
        chip.connect('clicked', lambda _b, lk=link: self._open(lk))
        chips[link['ref']] = chip
        top.append(chip)
        who = _label(creeds.author_name(link['author']), 'creeds-who')
        who.set_hexpand(True)
        who.set_xalign(1)
        top.append(who)
        card.append(top)
        card.append(_text(link['text'], 'creeds-verse'))
        if link.get('orig_words'):
            parts = []
            for word, hit, gloss in link['orig_words']:
                w = GLib.markup_escape_text(word)
                parts.append(f'<b><u>{w}</u></b>' if hit else w)
            o = Gtk.Label(xalign=0, wrap=True, use_markup=True)
            o.set_markup(' '.join(parts))
            o.add_css_class('creeds-orig-verse')
            if self._creed.get('orig') == 'grc':
                o.add_css_class('creeds-greek-text')
            card.append(_selectable(o))
        if link.get('note'):
            card.append(_text(link['note'], 'creeds-link-note'))
        if not link['witness']:
            return card
        wits = Adw.WrapBox(child_spacing=6, line_spacing=6)
        for w in link['witness']:
            if w == 'Word match':
                n = link.get('shared', 0)
                t = _label(ngettext('{n} word shared', '{n} words shared',
                                    n).format(n=n), 'creeds-witness')
                t.add_css_class('creeds-witness-measured')
                t.set_tooltip_text(_('The words in bold are the ones this '
                                     'verse shares with the creed in its '
                                     'Greek or Latin'))
            else:
                t = _label(w, 'creeds-witness')
                t.set_tooltip_text(_WITNESS_FULL.get(w, w))
            wits.append(t)
        card.append(wits)
        return card

    def _book_detail(self, book: str) -> Gtk.Widget:
        items = self._books[book]
        by_line: dict[str, list] = {}
        for p, link in items:
            by_line.setdefault(p['id'], []).append(link)
        box = _vbox(12, 'creeds-detail')
        box.append(_label(_('Book'), 'creeds-kicker'))
        box.append(_label(book_label(book), 'creeds-phrase'))
        box.append(_label('  ·  '.join((
            ngettext('{n} link', '{n} links', len(items)).format(n=len(items)),
            ngettext('{n} line of the creed', '{n} lines of the creed',
                     len(by_line)).format(n=len(by_line)))), 'creeds-ui'))
        for pid, links in by_line.items():
            entry = _vbox(6, 'creeds-book-line')
            line = Gtk.Button()
            lab = _label(self._byid[pid]['en'].strip(), 'creeds-body')
            line.set_child(lab)
            line.add_css_class('flat')
            line.add_css_class('creeds-book-line-btn')
            line.connect('clicked', lambda _b, i=pid: self._pick(i))
            entry.append(line)
            refs = Adw.WrapBox(child_spacing=6, line_spacing=6)
            for link in links:
                chip = Gtk.Button(label=ref_label(link))
                chip.add_css_class('flat')
                chip.add_css_class('creeds-ref')
                chip.set_tooltip_text(_(creeds.KIND_NAMES[link['kind']]))
                chip.connect('clicked', lambda _b, lk=link: self._open(lk))
                refs.append(chip)
            entry.append(refs)
            box.append(entry)
        return box

    def _open(self, link: dict):
        """Open the verse in the Bible beside the page, the channel Scripture
        in Stone's chips use."""
        pane = self._pane
        cb = getattr(pane, '_on_word_study_navigate', None)
        if cb is not None:
            cb(link['book'], link['ch'], link['v'])

    # ── drawing ──────────────────────────────────────────────────────────

    def _stop_anim(self):
        if self._anim is not None:
            anim, self._anim = self._anim, None
            anim.skip()
        self._progress = 1.0

    def _animate(self):
        self._stop_anim()
        if not (self._sel or self._book) or not motion.should_animate():
            return
        self._progress = 0.0
        target = Adw.CallbackAnimationTarget.new(self._on_progress)
        self._anim = Adw.TimedAnimation.new(self._area, 0.0, 1.0, THREAD_MS,
                                            target)
        self._anim.set_easing(motion.EASE_ENTER)
        self._anim.play()

    def _on_progress(self, value):
        self._progress = value
        self._area.queue_draw()

    def _cancel_layout(self):
        self._layout_pending = False
        if self._layout_idle:
            GLib.source_remove(self._layout_idle)
            self._layout_idle = 0
        if self._paint_clock is not None and self._paint_handler:
            self._paint_clock.disconnect(self._paint_handler)
            self._paint_clock = None
            self._paint_handler = 0

    def _queue_layout(self):
        if self._layout_pending or not self._built:
            return
        self._layout_pending = True
        self._layout_idle = GLib.idle_add(self._layout_if_pending)
        # Idle waits while the split or the window is dragged, and the strip
        # and its labels stayed where they were until the drag stopped. The
        # frame clock keeps going: a mapped page also lays out once the next
        # frame is painted, when the allocation is settled, and repaints.
        # Whichever comes first does the work.
        clock = self.widget.get_frame_clock() if self.widget.get_mapped() \
            else None
        if clock is not None:
            self._paint_clock = clock
            self._paint_handler = clock.connect(
                'after-paint', self._on_after_paint)
            clock.request_phase(Gdk.FrameClockPhase.AFTER_PAINT)

    def _on_after_paint(self, _clk):
        if self._layout_pending:
            self._layout()

    def _layout_if_pending(self):
        self._layout_idle = 0
        if self._layout_pending:
            self._layout()
        return GLib.SOURCE_REMOVE

    def _layout(self):
        """Measure where everything is, then place the labels and repaint.
        Run idle: positions read inside an allocation are mid-settle."""
        self._cancel_layout()
        for pid, btn in self._rows.items():
            btn.remove_css_class('chosen')
            btn.remove_css_class('hot')
            btn.remove_css_class('lit')
        active = self._active()
        lit = {p['id'] for p, _l in active}
        for pid, btn in self._rows.items():
            # PRESSED is a tristate: GTK reads it as an int, not a bool.
            btn.update_state([Gtk.AccessibleState.PRESSED],
                             [int(pid == self._sel)])
            if pid == self._sel:
                btn.add_css_class('chosen')
            elif pid == self._hot:
                btn.add_css_class('hot')
            elif self._book and pid in lit:
                btn.add_css_class('lit')
        self._lines.remove_css_class('creeds-active')
        if active:
            self._lines.add_css_class('creeds-active')
        if self._bring:
            self._queue_settle()
        self._fit_tabs()
        if self._narrow:
            self._geo = None
            self._hstrip.queue_draw()
            return GLib.SOURCE_REMOVE
        g = self._measure()
        self._geo = g
        clear_children(self._labels)
        if g is None:
            return GLib.SOURCE_REMOVE
        if active:
            ports: dict[str, dict] = {}
            for p, link in active:
                e = ports.setdefault(link['ref'], {'y': g['y'](link), 'link': link,
                                                   'pid': p['id'], 'n': 0})
                e['n'] += 1
                if link['kind'] == 'w':
                    e['link'] = link
            g['ports'] = ports
            k = self._text_k
            for e in fit(list(ports.values()), LABEL_GAP * k, MIN_LABEL_GAP * k,
                         g['top'], g['bottom']):
                text = ref_label(e['link'])
                if e['n'] > 1:
                    text += f"  ×{e['n']}"
                btn = Gtk.Button(label=text)
                btn.add_css_class('flat')
                btn.add_css_class('creeds-ref')
                btn.add_css_class('creeds-port')
                set_accessible_label(btn, '{ref}, {kind}'.format(
                    ref=ref_label(e['link']),
                    kind=_(creeds.KIND_NAMES[e['link']['kind']])))
                btn.connect('clicked', self._on_port, e['pid'], e['link']['ref'])
                self._place(btn, e['py'])
        else:
            counts = [(name, items) for name, items in self._books.items()]
            most = max((len(i) for _n, i in counts), default=1)
            entries = [{'y': sum(g['y'](link) for _p, link in items) / len(items),
                        'name': name, 'n': len(items)} for name, items in counts]
            k = self._text_k
            entries = fit(entries, BOOK_GAP * k, MIN_BOOK_GAP * k,
                          g['top'], g['bottom'])
            g['books'] = entries
            for e in entries:
                btn = Gtk.Button()
                row = Gtk.Box(spacing=6)
                row.append(Gtk.Label(label=book_label(e['name'])))
                if self._wide:      # no room for the bar beside the Bible
                    bar = Gtk.Box()
                    bar.add_css_class('creeds-count-bar')
                    bar.set_size_request(round(4 + 44 * e['n'] / most), 4)
                    bar.set_valign(Gtk.Align.CENTER)
                    row.append(bar)
                n = Gtk.Label(label=str(e['n']))
                n.add_css_class('creeds-count')
                row.append(n)
                btn.set_child(row)
                btn.add_css_class('flat')
                btn.add_css_class('creeds-book')
                set_accessible_label(btn, ngettext(
                    '{book}: {n} link', '{book}: {n} links', e['n']).format(
                    book=book_label(e['name']), n=e['n']))
                btn.connect('clicked', lambda _b, nm=e['name']: self.select_book(nm))
                self._place(btn, e['py'])
        # A label wider than its column (a long reference in a translation,
        # or Large Text) would widen the column now, after `g` was measured,
        # and the threads would be drawn to where the strip was. Widen it on
        # purpose and measure again.
        need = max((c.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                    for c in _children(self._labels)), default=0)
        if need > self._labels.get_size_request()[0]:
            self._set_labels_w(need)
            self._queue_layout()
        self._area.queue_draw()
        return GLib.SOURCE_REMOVE

    def _place(self, btn: Gtk.Widget, y: float):
        self._labels.put(btn, 0, 0)
        _m, nat, _b1, _b2 = btn.measure(Gtk.Orientation.VERTICAL, -1)
        self._labels.move(btn, 0, max(0, y - nat / 2))

    def _on_port(self, _btn, pid, ref):
        self._pick(pid, ref)

    def _active(self) -> list:
        if self._book:
            return self._books.get(self._book, [])
        pid = self._sel or self._hot
        if pid and pid in self._byid:
            p = self._byid[pid]
            return [(p, link) for link in p['links']]
        return []

    def _measure(self) -> dict | None:
        ov = self._overlay
        if not self._rows or ov.get_width() <= 0:
            return None
        ok_s, strip = self._strip.compute_bounds(ov)
        ok_f, lab = self._labels.compute_bounds(ov)
        if not (ok_s and ok_f):
            return None
        top = float(strip.get_y()) + 18.0
        bottom = float(strip.get_y()) + float(strip.get_height()) - 18.0
        half = (bottom - top) / 2.0
        span = half - 5.0

        def y_of(tp: float, nt: bool) -> float:
            return (top + half + 5 + tp * span) if nt else (top + tp * span)

        def y(link):
            return y_of(link['tp'], link['nt'])

        bands = [
            (y_of(a, nt), max(0.6, y_of(z, nt) - y_of(a, nt) - 0.4),
             0.13 if i % 2 else 0.07)
            for i, (a, z, nt) in enumerate(creeds.book_spans())
        ]
        verse_ys = [
            (ref, y_of(v['link']['tp'], v['link']['nt']),
             1.7 + 0.9 * (len(v['lines']) - 1))
            for ref, v in self._verses.items()
        ]
        g = {'sx': strip.get_x(), 'lx': lab.get_x(),
             'top': top, 'bottom': bottom, 'mid': top + half, 'y': y,
             'bands': bands, 'verse_ys': verse_ys, 'lengths': {}}
        g.update(self._measure_lines())
        self._lines_dirty = False
        return g

    def _measure_lines(self) -> dict:
        """Where each line's tick sits now: it moves with the scroll."""
        ov = self._overlay
        ok_l, lines = self._lines.compute_bounds(ov)
        ys = {}
        line_h = self._line_h
        for pid, text in self._texts.items():
            ok, b = text.compute_bounds(ov)
            if not ok:
                continue
            h = line_h.get(pid)
            if h is None:
                layout = text.get_layout()
                line = layout.get_line_readonly(0)
                h = line.get_pixel_extents()[1].height if line else b.get_height()
                if h > 0:
                    line_h[pid] = h
            ys[pid] = b.get_y() + min(h, b.get_height()) / 2
        gx = lines.get_x() + lines.get_width() + 10 if ok_l else 0
        return {'gx': gx, 'ys': ys}

    def _on_scrolled(self, _adj):
        # Not measured here: the signal comes before the lines move, so the
        # ticks are read again when the threads are drawn.
        self._lines_dirty = True
        self._area.queue_draw()

    def _on_rail_scroll(self, ctl, _dx, dy):
        event = ctl.get_current_event()
        if (event is not None
                and event.get_modifier_state() & Gdk.ModifierType.CONTROL_MASK):
            return False
        adj = self._scroll.get_vadjustment()
        if ctl.get_unit() == Gdk.ScrollUnit.WHEEL:
            dy *= adj.get_page_size() ** (2 / 3)   # GTK's own wheel step
        adj.set_value(adj.get_value() + dy)
        return True

    def _draw(self, area, cr, w, h):
        g = self._geo
        if g is None:
            return
        # The strip and labels move with the pane's width. `_layout` runs
        # idle, and idle is starved while the split is dragged, so their x
        # is read here too, or the strip is painted where it was.
        ov = self._overlay
        ok_s, strip = self._strip.compute_bounds(ov)
        ok_f, lab = self._labels.compute_bounds(ov)
        moved = False
        if ok_s and ok_f:
            new_sx, new_lx = strip.get_x(), lab.get_x()
            if new_sx != g['sx'] or new_lx != g['lx']:
                g['sx'], g['lx'] = new_sx, new_lx
                moved = True
        if self._lines_dirty or moved:
            g.update(self._measure_lines())
            g['lengths'].clear()
            self._lines_dirty = False
        ink = area.get_color()
        hc = high_contrast()

        def src(alpha):
            cr.set_source_rgba(ink.red, ink.green, ink.blue, lift(alpha, hc))

        active = self._active()
        lines_on = {p['id'] for p, _l in active}
        refs_on = {link['ref'] for _p, link in active}
        sx = g['sx']
        # The strip: every book a band, the Testaments parted by a rule.
        for y1, bh, alpha in g['bands']:
            src(alpha)
            cr.rectangle(sx, y1, STRIP_W, bh)
            cr.fill()
        src(0.22)
        cr.set_line_width(1)
        cr.move_to(sx - 5, g['mid'])
        cr.line_to(sx + STRIP_W + 5, g['mid'])
        cr.stroke()
        # Every line ends in a tick.
        for pid, y in g['ys'].items():
            if pid not in self._byid:
                continue      # measured for the creed shown before
            on = pid in lines_on
            disputed = self._byid[pid].get('disputed')
            src((0.9 if on else 0.18) if active else (0.38 if not disputed else 0.5))
            cr.set_line_width(2 if on else 1.4)
            cr.move_to(g['gx'] - 6, y)
            cr.line_to(g['gx'] + 4, y)
            cr.stroke()
        # One dot per verse, larger when more lines use it.
        cx = sx + STRIP_W / 2
        dot_alpha = 0.16 if active else 0.55
        src(dot_alpha)
        for ref, vy, r in g['verse_ys']:
            if active and ref in refs_on:
                continue
            cr.arc(cx, vy, r, 0, 2 * math.pi)
            cr.fill()
        if active:
            ports = g.get('ports', {})
            # Each label on a leader from its verse's true place, the way the
            # book labels sit when nothing is chosen.
            for e in ports.values():
                if 'py' not in e:
                    continue      # no room for its label; the thread still lands
                src(0.3)
                cr.set_line_width(1)
                cr.move_to(sx + STRIP_W + 1, e['y'])
                cr.line_to(g['lx'] - 4, e['py'])
                cr.stroke()
            prog = self._progress
            lengths = g['lengths']
            for p, link in active:
                e = ports.get(link['ref'])
                y1 = g['ys'].get(p['id'])
                if e is None or y1 is None:
                    continue
                x1, x2, y2 = g['gx'] + 4, sx - 1, e['y']
                dx = max(24.0, (x2 - x1) * 0.5)
                # Heavier for each older witness, as the key says; the
                # word match is the kind's own mark, not a witness.
                n = sum(1 for x in link['witness'] if x != 'Word match')
                width = {'w': 1.4, 't': 0.9, 'f': 1.1}[link['kind']] + 0.3 * n
                alpha = {'w': 0.95, 't': 0.6, 'f': 0.85}[link['kind']]
                pts = ((x1, y1), (x1 + dx, y1), (x2 - dx, y2), (x2, y2))
                cr.set_line_width(width)
                if link['kind'] == 'f':
                    src(alpha * prog)
                    cr.set_dash([5, 3])
                else:
                    src(alpha)
                    if prog < 1:
                        key = (p['id'], link['ref'])
                        length = lengths.get(key)
                        if length is None:
                            length = _bezier_length(*pts)
                            lengths[key] = length
                        cr.set_dash([length * prog, length + 1])
                cr.move_to(*pts[0])
                cr.curve_to(*pts[1], *pts[2], *pts[3])
                cr.stroke()
                cr.set_dash([])
                src(1.0)
                cr.arc(cx, e['y'], 3.4, 0, 2 * math.pi)
                cr.fill()
        elif g.get('books'):
            for e in g['books']:
                if abs(e['py'] - e['y']) > 2:
                    src(0.12)
                    cr.set_line_width(1)
                    cr.move_to(sx + STRIP_W + 1, e['y'])
                    cr.line_to(g['lx'] - 4, e['py'])
                    cr.stroke()

    def _draw_hstrip(self, area, cr, w, h):
        """The strip turned sideways, for a narrow pane: dots only."""
        if not self._built:
            return
        ink = area.get_color()
        hc = high_contrast()
        refs_on = {link['ref'] for _p, link in self._active()}
        active = bool(refs_on)

        def x(tp, nt):
            return (w / 2 + 3 + tp * (w / 2 - 3)) if nt else tp * (w / 2 - 3)

        for i, (a, z, nt) in enumerate(creeds.book_spans()):
            cr.set_source_rgba(ink.red, ink.green, ink.blue,
                               lift(0.13 if i % 2 else 0.07, hc))
            cr.rectangle(x(a, nt), 8, max(0.5, x(z, nt) - x(a, nt) - 0.3), 10)
            cr.fill()
        for ref, v in self._verses.items():
            on = ref in refs_on
            cr.set_source_rgba(ink.red, ink.green, ink.blue,
                               lift((1.0 if on else 0.15) if active else 0.55, hc))
            cr.arc(x(v['link']['tp'], v['link']['nt']), 13, 3.6 if on else 1.8,
                   0, 2 * math.pi)
            cr.fill()


# ── helpers ──────────────────────────────────────────────────────────────

#: One line of each creed per kind of thread, for the opening to show:
#: (line id, reference). tests/test_creeds_view.py holds each to the data.
EXAMPLES = {
    'apostles': {'w': ('7a', '2 Timothy 4:1'), 't': ('1b', 'Genesis 1:1'),
                 'f': ('3b', 'Isaiah 7:14')},
    'nicene': {'w': ('7c', 'Luke 1:33'), 't': ('2c', 'John 1:1'),
               'f': ('3c', 'Isaiah 7:14')},
    'chalcedon': {'w': ('6', 'Hebrews 4:15'), 't': ('4', 'John 10:30'),
                  'f': ('8', 'Isaiah 7:14')},
    'athanasian': {'w': ('41', 'John 5:29'), 't': ('8', 'Psalms 90:2'),
                   'f': ('22', 'Micah 5:2')},
}

#: Oldest first.
_WITNESS_ORDER = ('Cyril', 'Leo', 'Westminster', 'Larger Catechism',
                  'Orthodox Creed', 'Philaret')

_WITNESS_FULL = {
    'Cyril': 'Cyril of Jerusalem, Catechetical Lectures, c. 350',
    'Leo': 'Leo the Great, Tome to Flavian, 449',
    'Philaret': 'Philaret of Moscow, Longer Catechism, 1839',
    'Orthodox Creed': 'An Orthodox Creed, General Baptists, 1679',
    'Larger Catechism': 'Westminster Larger Catechism, 1648',
    'Westminster': 'Westminster Confession of Faith, 1647',
}


def _quoted(text: str) -> str:
    return curl_quotes(f'"{text}"') if text else ''


def _quotation(q: dict) -> Gtk.Widget:
    """A quotation and where it stands. The words are the source's own, in
    English as written: content, never translated; tools/creeds/quotes.py
    holds them and the builder checks each against its source."""
    box = _vbox(2, 'creeds-quotation')
    box.append(_text(_quoted(q['text']), 'creeds-quote'))
    box.append(_text(q['cite'], 'creeds-cite'))
    return box


def _swatch(draw) -> Gtk.DrawingArea:
    a = Gtk.DrawingArea()
    a.set_content_width(26)
    a.set_content_height(10)
    a.set_valign(Gtk.Align.CENTER)
    a.set_draw_func(lambda ar, cr, w, h: draw(cr, ar.get_color()))
    return a


def _line_drawer(width, alpha, dash=None):
    def draw(cr, ink):
        cr.set_source_rgba(ink.red, ink.green, ink.blue, alpha)
        cr.set_line_width(width)
        if dash:
            cr.set_dash(dash)
        cr.move_to(1, 5)
        cr.line_to(25, 5)
        cr.stroke()
    return draw


#: How each kind of thread looks in the key and the opening.
_THREAD = {'w': _line_drawer(2.0, 0.95), 't': _line_drawer(1.2, 0.55),
           'f': _line_drawer(1.4, 0.8, [4, 3])}


def _fold(word: str) -> str:
    w = word.lower().replace('æ', 'ae').replace('œ', 'oe').replace('j', 'i')
    w = w.replace('v', 'u')
    return ''.join(c for c in w if c.isalpha())


#: The marks' colour: a mid grey that reads on the light papers and the dark,
#: never the accent (these are not links) and never clay (the two-accent law).
_MARK = '#8a8780'


def _coined(markup: str) -> str:
    return f'<span underline="single" underline_color="{_MARK}">{markup}</span>'


def _disputed(markup: str) -> str:
    return f'<span underline="error" underline_color="{_MARK}">{markup}</span>'


def _replace_words(markup: str, word: str, wrap) -> str:
    """Wrap every whole-word `word` in `markup`."""
    return re.sub(r'\b' + re.escape(word) + r'\b', lambda m: wrap(m.group(0)),
                  markup)


def _switcher(names) -> Adw.ToggleGroup:
    group = Adw.ToggleGroup()
    group.add_css_class('round')
    group.add_css_class('page-switcher')
    for cid, label in names:
        group.add(Adw.Toggle(name=cid, label=label))
    return group


def _vbox(spacing: int, css: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    box.add_css_class(css)
    return box


def _label(text: str, css: str) -> Gtk.Label:
    lab = Gtk.Label(label=curl_quotes(text), xalign=0, wrap=True)
    lab.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    lab.add_css_class(css)
    return lab


def _selectable(lab: Gtk.Label) -> Gtk.Label:
    """Text to drag over and copy. Not focusable: it is not a field, and Tab
    keeps to what can be pressed. Nor may it be asked: a selectable label
    says it took the focus whether or not it could, and Tab stops there."""
    lab.set_selectable(True)
    lab.set_focusable(False)
    lab.set_can_focus(False)
    return lab


def _text(text: str, css: str) -> Gtk.Label:
    return _selectable(_label(text, css))
