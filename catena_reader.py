"""catena_reader.py — Voices of the Church, the Historical Commentaries pane.

Renders the "chorus" of church-history voices on the verse the partnered
Bible pane is showing: one reading column under the verse's reference,
grouped by tradition and then by writer. A writer is named once, with the
first of his voices; the rest open under it. The search over every voice is
catena_search.py's. Mirrors genbook_reader's shape — a class the pane composes
and drives — but owns the voice column rather than the flowing TextView.
"""

import html
import logging
import re
from collections.abc import Callable
from typing import Any, NamedTuple

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib, Graphene, Pango, PangoCairo
import a11y
from a11y import set_accessible_label
from gtk_utils import (ReadingLabel, clear_children, fade_in, links_label,
                       text_scale)
from i18n import _, ngettext, book_label, current_language, N_

import catena_bridge
import crossref_sources
import menu_rows
import sermons
import styles
import sword_bridge
import tasks
import imagery_bridge
from page_markup import curl_quotes

_log = logging.getLogger('scriptura.catena')

# The pack's father_category values (schema 2), in reading order — each mapped
# to a display name and the one-line deck its section header opens with (both
# translated at display time; the raw category value stays the filter key).
_CATEGORIES = {
    'Second Temple Judaism': (
        N_('Second Temple Judaism'),
        N_('Between the testaments, read for background, not authority.')),
    'Canonical Scriptures': (
        N_('Canonical Scriptures'),
        N_('Scripture interprets Scripture: the New Testament on the Old.')),
    'Apocrypha, Pseudepigrapha & Early Documents': (
        N_('Apocrypha & Pseudepigrapha'),
        N_('Valued by the church as history, never received as canon.')),
    'Early Fathers (Pre-Nicaea)': (
        N_('Early Fathers (Pre-Nicaea)'),
        N_('The church of the martyrs, before the Council of Nicaea.')),
    'Eastern & Byzantine Theology': (
        N_('Eastern & Byzantine'),
        N_('The Greek East of the great christological councils.')),
    'Syriac & Oriental Theology': (
        N_('Syriac & Oriental'),
        N_('The Syriac churches, guarding the gospel east of Antioch.')),
    'Western & Medieval Theology': (
        N_('Western & Medieval'),
        N_('The Latin West, from Augustine to the schoolmen.')),
    'Reformation & Modern': (
        N_('Reformation & Modern'),
        N_("The Reformers' return to the gospel and its sources.")),
    'Councils & Canons': (
        N_('Councils & Canons'),
        N_("The assembled church's judgments, answerable to Scripture.")),
    'Liturgies & Hymns': (
        N_('Liturgies & Hymns'),
        N_('The praying church, her worship confessing her belief.')),
    'Pseudonymous Works': (
        N_('Pseudonymous Works'),
        N_("Writings under a father's name not their own.")),
}
_CATEGORY_ORDER = list(_CATEGORIES)
_CATEGORY_RANK = {cat: i for i, cat in enumerate(_CATEGORY_ORDER)}

# What the church said of a writer it condemned, or of one outside it: under
# his name wherever he speaks. By the acts of the councils, and Irenaeus
# (Against Heresies 1.11, 1.28) and Origen (on John) for the two centuries
# before there were any.
_CONDEMNED = {
    'Pelagius': N_('His teaching was condemned at Carthage in 418 and at the '
                   'Council of Ephesus in 431.'),
    'Julian of Eclanum': N_('Removed as bishop for defending Pelagius; the '
                            'Council of Ephesus confirmed it in 431.'),
    'Apollinaris of Laodicea': N_('His teaching was condemned at the Council '
                                  'of Constantinople in 381.'),
    'Novatian': N_('Set himself up as a rival bishop of Rome, and was cut '
                   'off by a council there in 251.'),
    'Tatian the Assyrian': N_('Left the church and taught against marriage, '
                              'as Irenaeus reports.'),
    'Heracleon': N_('A Gnostic of the school of Valentinus. Origen wrote to '
                    'answer him.'),
    'Aerius of Sebaste': N_('A presbyter who left the church. Epiphanius '
                            'quotes him to answer him.'),
    'Valentinus': N_('A Gnostic teacher. Irenaeus wrote Against Heresies to '
                     'answer his school.'),
}
# Said on the card alone: he died in the peace of the church.
_CONDEMNED_LATER = {
    'Theodore of Mopsuestia': N_('Condemned after his death by the Council '
                                 'of Constantinople in 553.'),
}

_SENTENCE_END_RE = re.compile(r'[.!?]["”’)]?(?=\s)')
_ALL_BOOK_SET = frozenset(sword_bridge._ALL_BOOKS) | frozenset(
    sword_bridge.DEUTEROCANON)

# A long quotation shows this much and a Read more/Show less toggle, so a
# 1,000-word Augustine entry doesn't bury the others — and its full layout
# isn't built until read.
_PREVIEW_CHARS = 320
# But not where the button would only hide two lines.
_SPARE_CHARS = 140

# Draw the centuries once there are enough voices to spread over them.
_STRIP_MIN = 8

# Comfortable reading measure — the same clamp as the Scripture in Stone
# gallery, so the two study surfaces share one column.
_TEXT_W = 680


class Writer(NamedTuple):
    author: str
    voices: list


def arrange(entries: list, key: int, picked: int | None = None
            ) -> list[tuple[str, list[Writer]]]:
    """The voices on the verse `key` as the page sets them: by tradition, in
    reading order, and in each by writer, oldest first. The voices on this
    verse alone come before those on a longer passage, both within a writer
    and between them. The one `picked` by the search is its writer's first.
    `entries` arrive oldest first."""
    groups: dict[str, dict[str, list]] = {}
    for e in entries:
        groups.setdefault(e['category'], {}).setdefault(
            e['author'], []).append(e)

    def wide(e) -> bool:
        return bool(e['start'] != key or e['end'] != key)

    out = []
    for cat in sorted(groups, key=lambda c: _CATEGORY_RANK.get(
            c, len(_CATEGORY_RANK))):
        found = [Writer(a, sorted(
            v, key=lambda e: (e['id'] != picked, wide(e))))
                 for a, v in groups[cat].items()]
        out.append((cat, sorted(found, key=lambda w: wide(w.voices[0]))))
    return out


class CatenaReader:
    def __init__(self, pane=None):
        self._pane = pane
        self._book: Any = None
        self._chapter = 0
        self._verse = 0
        self._shown_key: tuple | None = None
        self._entries: list = []
        self._category_filter: str | None = None  # None == all traditions
        self._author_filter: str | None = None    # None == all writers
        self._applied_font_pt = None
        self._copy_timers: dict[Gtk.Button, int] = {}
        self._places: dict[str, Any] = {}
        self._verses: dict[tuple, str] = {}        # what a reference says
        self._blocks: dict[str, Gtk.Widget] = {}   # author -> his block
        self._cards: dict[int, Gtk.Widget] = {}    # entry id -> its voice
        self._picked: int | None = None            # the voice to open at
        self._search: Any = None
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ────────────────────────────────────────────────────────

    @staticmethod
    def _clamp(child):
        c = Adw.Clamp(maximum_size=_TEXT_W,
                      tightening_threshold=int(_TEXT_W * 0.85))
        c.set_child(child)
        return c

    def _build_widget(self):
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # The verse and the ways on from it stay; the rest goes with the page.
        head = Gtk.Box(spacing=2)
        head.add_css_class('catena-header')
        self._header = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self._header.add_css_class('catena-title')
        head.append(self._header)
        self._prev = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._next = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        self._search_btn = Gtk.ToggleButton(
            icon_name='scriptura-system-search-symbolic')
        self._search_btn.set_tooltip_text(_('Search the voices'))
        set_accessible_label(self._search_btn, _('Search the voices'))
        self._search_btn.connect('toggled', self._on_search_toggled)
        self._prev.connect('clicked', self._on_step, 0)
        self._next.connect('clicked', self._on_step, 1)
        for b in (self._prev, self._next, self._search_btn):
            b.add_css_class('flat')
            b.set_valign(Gtk.Align.CENTER)
            head.append(b)
        self._root.append(self._clamp(head))

        self._stack = Gtk.Stack(vexpand=True)
        self._root.append(self._stack)

        self._page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                             vexpand=True)
        self._page.add_css_class('catena-page')
        self._facts = Adw.WrapBox(child_spacing=16, line_spacing=2)
        self._count = Gtk.Label(xalign=0)
        self._count.add_css_class('catena-small')
        self._facts.append(self._count)
        self._cat_btn = self._filter_button(self._category_menu)
        self._author_btn = self._filter_button(self._author_menu)
        self._page.append(self._facts)
        self._place_box = Gtk.Box()
        self._page.append(self._place_box)
        self._strip = _Centuries(self._on_strip_pick)
        self._page.append(self._strip)

        self._list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        a11y.set_role(self._list, Gtk.AccessibleRole.LIST)
        set_accessible_label(self._list, _('Historical commentary'))
        for b in (self._cat_btn, self._author_btn):
            a11y.controls(b, self._list)
        self._page.append(self._list)
        # A mouse shows a voice's buttons by coming to it; a finger cannot.
        touch = Gtk.GestureClick(touch_only=True)
        touch.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        touch.connect('pressed',
                      lambda *_a: self._page.add_css_class('catena-touched'))
        self._page.add_controller(touch)

        self._scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.ALWAYS)
        self._scroll.set_child(self._clamp(self._page))
        self._stack.add_named(self._scroll, 'voices')

        # Font scaling: the .catena-* sizes are em-relative, so one base
        # font-size on the column scales the whole document with the app's
        # reading font size (apply_font_size, called by the pane).
        self._font_provider = Gtk.CssProvider()
        self._page.get_style_context().add_provider(
            self._font_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._root.connect('unrealize', lambda _w: self._cancel_copy_timers())

    def _filter_button(self, build: Callable[[], Gtk.Widget]
                       ) -> Gtk.MenuButton:
        btn = Gtk.MenuButton(always_show_arrow=True)
        btn.add_css_class('flat')
        btn.add_css_class('catena-filter')
        menu_rows.fill_on_open(btn, menu_rows.menu_popover(), build)
        self._facts.append(btn)
        return btn

    # ── public drive ──────────────────────────────────────────────────────────

    def render_for(self, book, chapter, verse):
        """Show commentary on a verse (driven by the partnered Bible pane)."""
        sermon = sermons.most_recent()
        key = (book, chapter, verse, current_language(),
               catena_bridge.generation(), sermon and sermon['id'],
               sermon and sermon['title'])
        self.apply_font_size(getattr(self._pane, '_font_size', None))
        if key == self._shown_key:
            return           # what is opened stays open, and the page still
        moved = key[:3] != (self._shown_key or ())[:3]
        self._shown_key = key
        self._book, self._chapter, self._verse = book, chapter, verse
        if moved:
            self._picked = None
            self._author_filter = None      # the next verse has other writers
            if not self._searching():
                self._search_btn.set_active(False)
        if self._search is not None:
            self._search.refresh()
        try:
            self._entries = catena_bridge.lookup(book, chapter, verse) \
                if book and chapter and verse else []
        except Exception:
            _log.exception('catena lookup failed')
            self._entries = []
        if self._author_filter not in {e['author'] for e in self._entries}:
            self._author_filter = None      # a new pack may not have him
        self._rebuild(sermon, top=moved)

    def open_voice(self, book, start, entry_id):
        """Go to a quotation found by the search: the first verse it is on,
        open at its place, with the Bible beside it."""
        self._search_btn.set_active(False)
        self.render_for(book, *start)
        self._picked = entry_id
        self._category_filter = self._author_filter = None
        self._rebuild()
        card = self._cards.get(entry_id)
        if card is not None:
            if card._toggle is not None:
                card._toggle.emit('clicked')
            self._scroll_to(card.get_parent())      # with the writer's name
        self._go((book, *start))

    # ── font scaling ──────────────────────────────────────────────────────────

    def apply_font_size(self, pt):
        """Scale the voice column from the app's reading font size (the
        .catena-* sizes are em-relative). The quotations and the title take
        the size itself, from styles.reading_size_css; the small print beside
        them grows more slowly. Called on render and whenever the pane's
        appearance changes."""
        if not pt or pt == self._applied_font_pt:
            return
        self._applied_font_pt = pt
        self._font_provider.load_from_data(
            f'.catena-page {{ font-size: '
            f'{styles._BASE_READING_PT * styles.growth(pt):.1f}pt; }}'.encode())

    # ── rendering ──────────────────────────────────────────────────────────────

    def _cancel_copy_timers(self):
        for sid in self._copy_timers.values():
            GLib.source_remove(sid)
        self._copy_timers.clear()

    def _ref(self) -> str:
        return f'{book_label(self._book)} {self._chapter}:{self._verse}'

    def _rebuild(self, sermon=None, top=True):
        # The rebuilt voice column arrives with a soft fade instead of a
        # pop (verse steps, filter changes). First frame paints after the
        # rebuild below, so starting the fade here covers every exit path.
        sermon = sermon or sermons.most_recent()
        self._cancel_copy_timers()
        fade_in(self._list)
        clear_children(self._list)
        self._blocks.clear()
        self._cards.clear()
        self._sync_steps()
        self._build_places()
        if top:
            self._scroll.get_vadjustment().set_value(0)

        shown = [e for e in self._entries
                 if self._category_filter in (None, e['category'])
                 and self._author_filter in (None, e['author'])]
        self._sync_facts(shown)
        self._strip.show_voices(
            shown if self._book and not self._author_filter else [])

        if not self._book:
            self._header.set_text(_('Voices of the Church'))
            self._list.append(self._status(
                _('Open a Bible alongside this pane'),
                _('Select a verse there to see how the church has read it '
                  'across the centuries.')))
            return
        self._header.set_text(self._ref())
        if not self._entries:
            self._list.append(self._nearest())
            return
        if not shown:
            # The tradition is kept from verse to verse, and this one has
            # none of it.
            self._list.append(_text(
                _('No voices from {tradition} on this verse.').format(
                    tradition=_category_name(self._category_filter)),
                'catena-none'))
            every = _button(_('Show all traditions'), 'catena-more')
            every.connect('clicked', lambda _b: self._set_category(None))
            self._list.append(every)
            return

        key = catena_bridge._encode(self._chapter, self._verse)
        for cat, writers in arrange(shown, key, self._picked):
            self._list.append(self._category_header(cat))
            for w in writers:
                block = self._writer(w, sermon)
                self._blocks[w.author] = block
                self._list.append(block)

    def _sync_facts(self, shown):
        n = len(self._entries)
        self._facts.set_visible(bool(self._book and n))
        if not n or not self._book:
            return
        if len(shown) < n:
            count = _('{shown} of {total}').format(shown=len(shown), total=n)
        else:
            count = ngettext('{n} voice', '{n} voices', n).format(n=n)
        self._count.set_text(count)
        # The pane repopulates itself when the reader picks a verse or a
        # tradition, never taking focus — announce what arrived.
        a11y.announce(self._header, f'{self._ref()}, {count}')
        # A choice in force always has its button, to undo it by.
        self._cat_btn.set_label(
            _('All traditions') if self._category_filter is None
            else _category_name(self._category_filter))
        self._cat_btn.set_visible(
            self._category_filter is not None
            or len({e['category'] for e in self._entries}) > 1)
        self._author_btn.set_label(
            _('All writers') if self._author_filter is None
            else _author_name(self._author_filter))
        self._author_btn.set_visible(
            self._author_filter is not None
            or len({e['author'] for e in shown}) > 1)

    def _nearest(self) -> Gtk.Widget:
        """A verse with no voice: one quiet line, and the nearest that have."""
        near = {f'{ch}:{v}': (self._book, ch, v) for ch, v in filter(
            None, catena_bridge.neighbours(
                self._book, self._chapter, self._verse))}
        lead = _('No voices on this verse.')
        if not near:
            return _text(lead, 'catena-none')
        return links_label(
            [(k, f'{book_label(self._book)} {k}') for k in near],
            lambda k: self._go(near[k]), 'catena-none',
            lead=f'{lead} {_("The nearest:")} ')

    # ── moving ───────────────────────────────────────────────────────────

    def _go(self, place):
        """This page to `place`, and the Bible beside it, where there is one.
        The page first: a locked pane does not follow the window, and the
        reader asked for it."""
        self.render_for(*place)
        go = getattr(self._root.get_root(), '_go_to', None)
        if go:
            go(*place)

    def _sync_steps(self):
        self._steps = (catena_bridge.neighbours(
            self._book, self._chapter, self._verse)
            if self._book else (None, None))
        for btn, to, label, where in (
                (self._prev, self._steps[0], _('Previous verse with voices'),
                 _('Previous verse with voices, {ref}')),
                (self._next, self._steps[1], _('Next verse with voices'),
                 _('Next verse with voices, {ref}'))):
            if to:
                label = where.format(
                    ref=f'{book_label(self._book)} {to[0]}:{to[1]}')
            btn.set_sensitive(to is not None)
            btn.set_tooltip_text(label)
            set_accessible_label(btn, label)
            btn.set_visible(bool(self._book))

    def _on_step(self, _btn, which):
        to = self._steps[which]
        if to:
            self._search_btn.set_active(False)
            self._go((self._book, *to))

    def _scroll_to(self, widget, tries=8):
        """Put `widget` at the head of the page, once it has its place."""
        def bring(_w=None, _clock=None):
            nonlocal tries
            tries -= 1
            ok, at = widget.compute_point(self._page, Graphene.Point())
            adj = self._scroll.get_vadjustment()
            want = max(0, at.y - 12)
            if ok and widget.get_height() > 0 and want <= adj.get_upper():
                adj.set_value(want)
                if abs(adj.get_value() - min(
                        want, adj.get_upper() - adj.get_page_size())) < 1 \
                        and tries < 6:
                    return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE if tries > 0 else GLib.SOURCE_REMOVE
        self._page.add_tick_callback(bring)

    def _on_strip_pick(self, author):
        block = self._blocks.get(author)
        if block is not None:
            self._scroll_to(block)

    # ── the filters ────────────────────────────────────────────────────────

    def _menu(self, every: str, chosen: str | None,
              rows: list[tuple[str, str, int]],
              choose: Callable[[str | None], None]) -> Gtk.Widget:
        """All, and a row for each (value, name, how many voices)."""
        page = menu_rows.menu_page()

        def add(value, label):
            row = menu_rows.menu_row(None, label, checked=value == chosen,
                                     radio=True)

            def pick(btn):
                btn.get_ancestor(Gtk.Popover).popdown()
                choose(value)
            row.connect('clicked', pick)
            page.append(row)

        add(None, every)
        page.append(menu_rows.menu_separator())
        for value, name, n in rows:
            add(value, f'{name} · {n}')
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_width=True, propagate_natural_height=True,
            max_content_height=420)
        scroll.set_child(page)
        return scroll

    def _category_menu(self) -> Gtk.Widget:
        n = {c: sum(e['category'] == c for e in self._entries)
             for c in _CATEGORY_ORDER}
        return self._menu(
            _('All traditions'), self._category_filter,
            [(c, _category_name(c), n[c]) for c in _CATEGORY_ORDER if n[c]],
            self._set_category)

    def _author_menu(self) -> Gtk.Widget:
        n: dict[str, int] = {}
        for e in self._entries:
            if self._category_filter in (None, e['category']):
                n[e['author']] = n.get(e['author'], 0) + 1
        rows = sorted(((a, _author_name(a), k) for a, k in n.items()),
                      key=lambda r: r[1].casefold())
        return self._menu(_('All writers'), self._author_filter, rows,
                          self._set_author)

    def _set_category(self, value):
        if value != self._category_filter:
            self._category_filter = value
            self._author_filter = None
            self._rebuild()

    def _set_author(self, value):
        if value != self._author_filter:
            self._author_filter = value
            self._rebuild()

    # ── the search ─────────────────────────────────────────────────────────

    def _on_search_toggled(self, btn):
        on = btn.get_active()
        if on:
            self._search_page().open()
        self._stack.set_visible_child_name('search' if on else 'voices')

    def _search_page(self):
        if self._search is None:
            from catena_search import VoiceSearch
            self._search = VoiceSearch(
                self.open_voice, self._leave_search)
            self._stack.add_named(self._search.widget, 'search')
        return self._search

    def _searching(self) -> bool:
        """Whether the reader is at work in the search. The Bible may turn a
        chapter meanwhile, read aloud, and that must not put it away."""
        root = self._root.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        return (self._search_btn.get_active() and focus is not None
                and focus.is_ancestor(self._search.widget))

    def _leave_search(self):
        self._search_btn.grab_focus()
        self._search_btn.set_active(False)

    def _search_writer(self, author):
        self._search_page().set_scope(author, self._book)
        self._search_btn.set_active(True)

    # ── places ───────────────────────────────────────────────────────────

    def _build_places(self):
        """The places the verse names (from the imagery pack, when there is
        one), each opening a small dialog, so a quote on Acts 13 can show
        Pisidian Antioch without displacing either pane."""
        clear_children(self._place_box)
        self._places = {}
        if self._book and self._entries:
            try:
                self._places = {p['place_id']: p for p in
                                imagery_bridge.places_for(
                                    self._book, self._chapter, self._verse)}
            except Exception:
                _log.exception('place lookup failed')
        self._place_box.set_visible(bool(self._places))
        if self._places:
            self._place_box.append(links_label(
                [(i, imagery_bridge.place_display_name(p['ancient_name']))
                 for i, p in self._places.items()],
                self._on_place, 'catena-small catena-places',
                lead=_('Places: ')))

    def _on_place(self, place_id):
        # Imported here, not at module top: imagery_reader pulls in the zoom
        # viewer machinery, which the catena pane otherwise never needs.
        from imagery_reader import present_place_dialog
        present_place_dialog(self._root.get_root(), self._places[place_id])

    # ── the column ─────────────────────────────────────────────────────────

    def _category_header(self, cat):
        """Tradition section header, over a one-line italic deck."""
        name, deck = _CATEGORIES.get(cat, (None, None))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('catena-era')
        title = _text(_(name) if name else cat, 'catena-era-title')
        a11y.set_role(title, Gtk.AccessibleRole.HEADING)
        box.append(title)
        if deck:
            box.append(_text(_(deck), 'catena-era-deck'))
        return box

    def _writer(self, writer, sermon):
        """A writer, named once, and what he says: the first of his voices,
        and a way to the rest."""
        box: Any = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('catena-writer')
        author, voices = writer
        name = _author_name(author)
        line = Adw.WrapBox(child_spacing=8)
        btn = _button(name, 'catena-name')
        btn.set_tooltip_text(_('About {name}').format(name=name))
        btn.connect('clicked', self._on_name, voices[0])
        line.append(btn)
        date = _date(voices[0])
        if date:
            line.append(_text(date, 'catena-small'))
        box.append(line)
        if author in _CONDEMNED:
            box.append(_text(_(_CONDEMNED[author]), 'catena-condemned'))
        box._first = self._voice(voices[0], sermon)
        box.append(box._first)
        box._more = None
        rest = voices[1:]
        if self._author_filter:
            for e in rest:
                box.append(self._voice(e, sermon))
        elif rest:
            more = box._more = _button(
                ngettext('{n} more from {writer}', '{n} more from {writer}',
                         len(rest)).format(n=len(rest), writer=name),
                'catena-more', 'catena-rest')
            more.connect('clicked', self._on_more, box, rest)
            box.append(more)
        return box

    def _on_more(self, btn, box, rest):
        had_focus = btn.has_focus()
        sermon = sermons.most_recent()
        for e in rest:
            box.append(self._voice(e, sermon))
        if had_focus:       # the button goes, and the keyboard goes on
            self._cards[rest[0]['id']]._copy.grab_focus()
        box.remove(btn)

    def _voice(self, e, sermon=None):
        """One voice: its work, with the buttons that take it elsewhere, and
        the quotation. No card box: voices sit on the window background,
        separated by rhythm alone."""
        box: Any = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('catena-voice')
        a11y.set_role(box, Gtk.AccessibleRole.LIST_ITEM)
        text = html.unescape(e['text']).strip()

        head = Gtk.Box(spacing=0)
        src = Gtk.Label(xalign=0, wrap=True, hexpand=True,
                        valign=Gtk.Align.CENTER)
        src.add_css_class('catena-small')
        src.add_css_class('catena-source')
        src.set_markup(_source_markup(
            e, catena_bridge._encode(self._chapter, self._verse)))
        head.append(src)
        copy = box._copy = _icon_button('scriptura-edit-copy-symbolic',
                                        _('Copy quote'))
        copy.connect('clicked', self._on_copy, e, text)
        # Into the sermon being written, when there is one — the same door,
        # under the same name, as the verse menu's.
        if sermon is not None:
            add = _icon_button(
                'scriptura-sermon-add-symbolic', _('Add to “{title}”').format(
                    title=sermon['title'] or _('Untitled sermon')))
            add.connect('clicked', self._on_collect, e, text)
            head.append(add)
        head.append(copy)
        box.append(head)

        quote = QuoteLabel(self._follow, self._verse_text)
        quote.set_xalign(0)
        quote.add_css_class('catena-quote')
        box.append(quote)
        if self._pane is not None:
            self._pane.attach_dict_to_label(quote)

        box._toggle, box._opened = None, False
        if len(text) > _PREVIEW_CHARS + _SPARE_CHARS:
            # Lazy: hold only a short preview string until the user expands,
            # so a long quote's full Pango layout is never built unless read.
            preview = _preview(text)
            quote.show_text(preview, e)
            box._toggle = _button(_('Read more'), 'catena-more')
            box._toggle.connect('clicked', self._toggle_more, box, quote,
                                preview, text, e)
            box.append(box._toggle)
        else:
            quote.show_text(text, e)
        self._cards[e['id']] = box
        return box

    def _toggle_more(self, btn, box, quote, preview, full, e):
        box._opened = not box._opened
        quote.show_text(full if box._opened else preview, e)
        btn.set_label(_('Show less') if box._opened else _('Read more'))

    # ── a writer's card ────────────────────────────────────────────────────

    def _on_name(self, btn, e):
        """Who this is: when he lived, his tradition, what the church said
        of him, where to read more, and the rest of him on this book."""
        author = e['author']
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class('catena-card')
        box.append(_text(_author_name(author), 'catena-card-name'))
        facts = [f for f in (_date(e), _category_name(e['category'])) if f]
        box.append(_text(' · '.join(facts), 'catena-card-small'))
        said = _CONDEMNED.get(author) or _CONDEMNED_LATER.get(author)
        if said:
            box.append(_text(_(said), 'catena-card-small'))
        if e['wiki_url']:
            box.append(links_label(
                [(e['wiki_url'], _('Read more on Wikipedia'))],
                lambda url: Gtk.UriLauncher(uri=url).launch(
                    btn.get_root(), None, None),
                'catena-card-small catena-card-link'))
        n = catena_bridge.count_of(author, self._book)
        every = Gtk.Button(label=ngettext(
            '{n} quotation on {book}', 'All {n} quotations on {book}',
            n).format(n=n, book=book_label(self._book)))
        every.add_css_class('flat')
        every.set_halign(Gtk.Align.START)

        def look(_b):
            pop.popdown()
            self._search_writer(author)
        every.connect('clicked', look)
        box.append(every)
        for w in list(_children(box)):
            if isinstance(w, Gtk.Label):
                w.set_max_width_chars(40)
        pop.set_child(box)
        pop.set_parent(btn)
        set_accessible_label(pop, _author_name(author))
        pop.connect('closed', lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    # ── references in a quotation ───────────────────────────────────────────

    def _follow(self, ref):
        cb = getattr(self._pane, '_on_word_study_navigate', None)
        if cb:
            cb(*ref)

    def _verse_text(self, ref, again) -> str:
        """The words of `ref` in the Bible beside, for a tooltip; or nothing
        yet, and `again()` once they are fetched, off this thread."""
        from pane_content import reading_module
        key = (reading_module(self._pane, ref[0]), ref)
        if key not in self._verses:
            from dictionary_view import _quote

            def done(text):
                self._verses[key] = text
                again()
            tasks.submit(f'voice-verse:{id(self)}',
                         lambda _t: _quote(key[0], *ref), done,
                         on_error=lambda _e: None)
        return self._verses.get(key, '')

    # ── taking a voice elsewhere ────────────────────────────────────────────

    def _citation(self, e):
        """"— Augustine of Hippo (died 430), Tractates on John 12, on John
        3:16". The date is the writer's, and stands by his name; the passage
        is the one he wrote about."""
        who = _author_name(e['author'])
        date = _date(e)
        bits = [f'{who} ({date})' if date else who]
        title, suffix = _work(e)
        if title:
            bits.append(title)
        attribution = ', '.join(bits)
        if suffix:
            attribution = f'{attribution} {suffix}'
        return _('— {attribution}, on {ref}').format(
            attribution=attribution,
            ref=f'{book_label(self._book)} {_passage(e)}')

    def _on_collect(self, btn, e, text):
        """Put the quote into the sermon being written, signed as the copy
        is: by the one who said it, never by the collection."""
        sermon = sermons.most_recent()
        root = btn.get_root()
        if sermon is None or not hasattr(root, 'collect_into_sermon'):
            return
        quote = f"> {' '.join(text.split())} {self._citation(e)}"
        anchor = {'book': self._book, 'chapter': self._chapter,
                  'verses': [self._verse]}
        root.collect_into_sermon(sermon['id'], quote, anchor)

    def _on_copy(self, btn, e, text):
        """Copy the quote citation-ready: the text, then an attribution line
        (author, source, year, reference)."""
        line = self._citation(e)
        btn.get_clipboard().set(f'{text}\n{line}')
        # Quiet confirmation: the icon flips to a check for a moment.
        btn.set_icon_name('scriptura-object-select-symbolic')
        prev = self._copy_timers.pop(btn, 0)
        if prev:
            GLib.source_remove(prev)

        def _restore():
            self._copy_timers.pop(btn, None)
            if btn.get_parent() is not None:
                btn.set_icon_name('scriptura-edit-copy-symbolic')
            return GLib.SOURCE_REMOVE
        self._copy_timers[btn] = GLib.timeout_add(1200, _restore)

    def _status(self, title, detail):
        page = Adw.StatusPage()
        page.set_icon_name('scriptura-accessories-dictionary-symbolic')
        page.set_title(title)
        page.set_description(detail)
        page.set_vexpand(True)
        return page


class QuoteLabel(ReadingLabel):
    """A quotation, whose verse references open the verse: pause on one to
    read it. Tab steps through them, and passes over a quotation with none."""

    __gtype_name__ = 'ScripturaQuoteLabel'

    def __init__(self, follow: Callable, fetch: Callable):
        super().__init__()
        self._follow, self._fetch = follow, fetch
        self._refs: list[tuple[int, int, sword_bridge.Ref]] = []
        self._at = -1
        self._shown: tuple[str, int] = ('', 0)
        self.connect('activate-link', self._on_link)
        self.connect('query-tooltip', self._on_tooltip)
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect('leave', lambda _c: self._step_to(-1))
        self.add_controller(focus)

    def show_text(self, text: str, e) -> None:
        text = curl_quotes(text)
        lead = _LEAD_SOURCE.match(text) if _by_aquinas(e) else None
        self._shown = (text, lead.end() if lead else 0)
        self._refs = references(text)
        self._at = -1
        self.set_has_tooltip(bool(self._refs))
        self._paint()

    def _paint(self):
        text, lead = self._shown
        out, at = [], 0
        esc = GLib.markup_escape_text
        if lead:
            # Where Aquinas found it, as he gives it, is no part of what the
            # father says.
            out.append(f'<span size="70%" alpha="74%">{esc(text[:lead])}'
                       '</span>')
            at = lead
        for i, (start, end, _ref) in enumerate(self._refs):
            if start < at:
                continue
            line = 'single' if i == self._at else 'none'
            out.append(f'{esc(text[at:start])}<a href="{i}">'
                       f'<span underline="{line}">{esc(text[start:end])}'
                       '</span></a>')
            at = end
        out.append(esc(text[at:]))
        self.set_markup(''.join(out))

    def _step_to(self, at: int) -> None:
        if at != self._at:
            self._at = at
            self._paint()

    def do_focus(self, direction):
        step = {Gtk.DirectionType.TAB_FORWARD: 1,
                Gtk.DirectionType.TAB_BACKWARD: -1}.get(direction)
        if step is None or not self._refs:
            return False
        if not self.is_focus() or self._at < 0:
            at = 0 if step > 0 else len(self._refs) - 1
            self.grab_focus()
        else:
            at = self._at + step
            if not 0 <= at < len(self._refs):
                return False
        self._step_to(at)
        self._bring(at)
        start, end, _ref = self._refs[at]
        a11y.announce(self, self._shown[0][start:end])
        return True

    def _bring(self, at: int) -> None:
        """Scroll just enough to show reference `at`."""
        view = self.get_ancestor(Gtk.ScrolledWindow)
        if view is None:
            return
        byte = len(self._shown[0][:self._refs[at][0]].encode())
        spot = self.get_layout().index_to_pos(byte)
        ok, p = self.compute_point(view, Graphene.Point().init(
            0, self.get_layout_offsets()[1] + spot.y / Pango.SCALE))
        adj, tall = view.get_vadjustment(), spot.height / Pango.SCALE
        if ok and p.y < 0:
            adj.set_value(adj.get_value() + p.y - tall)
        elif ok and p.y + tall > view.get_height():
            adj.set_value(adj.get_value() + p.y + 2 * tall - view.get_height())

    def _on_key(self, _ctl, keyval, _code, _state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self._at >= 0:
            self._follow(self._refs[self._at][2])
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _on_link(self, _label, uri):
        self._follow(self._refs[int(uri)][2])
        return True

    def _ref_at(self, x, y) -> sword_bridge.Ref | None:
        """The reference under a point: get_current_uri knows only a link
        that is pressed."""
        ox, oy = self.get_layout_offsets()
        inside, byte, _trail = self.get_layout().xy_to_index(
            int((x - ox) * Pango.SCALE), int((y - oy) * Pango.SCALE))
        if not inside:
            return None
        at = len(self._shown[0].encode()[:byte].decode(errors='ignore'))
        return next((ref for start, end, ref in self._refs
                     if start <= at < end), None)

    def _on_tooltip(self, _w, x, y, keyboard, tooltip):
        ref = None if keyboard else self._ref_at(x, y)
        if ref is None:
            return False
        said = self._fetch(ref, lambda: self.get_mapped()
                           and self.trigger_tooltip_query())
        if said:
            tooltip.set_text(said)
        return bool(said)


class _Centuries(Gtk.DrawingArea):
    """The years the voices of a verse come from: a line from 100 to 1500
    with a mark for each voice. Press a mark to go to its writer. The writers'
    menu does the same from the keyboard."""

    __gtype_name__ = 'ScripturaCenturies'

    _LINE = 18

    def __init__(self, pick: Callable[[str], None]):
        super().__init__()
        self.add_css_class('catena-strip')
        a11y.set_role(self, Gtk.AccessibleRole.IMG)
        self._pick = pick
        self._marks: list[tuple[int, str]] = []
        self._from, self._to = 100, 1500
        self.set_draw_func(self._draw)
        self.set_has_tooltip(True)
        self.connect('query-tooltip', self._on_tooltip)
        click = Gtk.GestureClick()
        click.connect('released', self._on_click)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect('motion', lambda _c, x, _y: self.set_cursor_from_name(
            'pointer' if self._near(x) else None))
        self.add_controller(motion)

    def show_voices(self, entries) -> None:
        marks = [(y, e['author']) for e in entries
                 if (y := _writer_year(e)) and y > 0]
        self.set_visible(len(marks) >= _STRIP_MIN)
        self.set_content_height(round(self._LINE + 22 * text_scale(self)))
        self._marks = sorted(marks)
        if marks:
            self._from = min(100, self._marks[0][0] // 100 * 100)
            self._to = max(1500, -(-self._marks[-1][0] // 100) * 100)
            set_accessible_label(self, _(
                'The writers lived between {first} and {last}').format(
                    first=self._marks[0][0], last=self._marks[-1][0]))
        self.queue_draw()

    def _x(self, year: int) -> float:
        return float(2 + (self.get_width() - 4) * (year - self._from)
                     / (self._to - self._from))

    def _near(self, x: float) -> list[str]:
        """The writers whose mark is under the pointer, the nearest first."""
        near = sorted((abs(self._x(y) - x), y, a) for y, a in self._marks
                      if abs(self._x(y) - x) <= 6)
        return list(dict.fromkeys(a for _d, _y, a in near))

    def _on_click(self, _g, _n, x, _y):
        near = self._near(x)
        if near:
            self._pick(near[0])

    def _on_tooltip(self, _w, x, _y, _keyboard, tooltip):
        near = self._near(x)
        years = {a: y for y, a in self._marks}
        tooltip.set_text('\n'.join(
            f'{_author_name(a)}, {years[a]}' for a in near))
        return bool(near)

    def _draw(self, _area, cr, w, _h):
        ink = self.get_color()
        scale = text_scale(self)

        def paint(alpha):
            cr.set_source_rgba(ink.red, ink.green, ink.blue, ink.alpha * alpha)
        paint(0.35)
        cr.rectangle(0, self._LINE, w, 1)
        cr.fill()
        stacked: dict[int, int] = {}
        paint(0.85)
        for year, _author in self._marks:
            # Voices of one time stand on each other, so a crowd is taller.
            slot = round(self._x(year) / 4)
            stacked[slot] = min(stacked.get(slot, 0) + 1, 4)
            tall = 3 + 3 * stacked[slot]
            cr.rectangle(round(self._x(year)) - 1, self._LINE - tall, 2, tall)
            cr.fill()
        paint(0.75)
        last = -8.0
        for year in (self._from, *range(500, self._to, 500), self._to):
            lay = self.create_pango_layout(str(year))
            font = Pango.FontDescription()
            font.set_family('Adwaita Sans')
            font.set_absolute_size(12 * scale * Pango.SCALE)
            lay.set_font_description(font)
            wide = lay.get_pixel_size()[0]
            x = min(max(self._x(year) - wide / 2, 0), w - wide)
            if x < last + 8:
                continue
            last = x + wide
            cr.move_to(x, self._LINE + 5)
            PangoCairo.show_layout(cr, lay)


# ── helpers ──────────────────────────────────────────────────────────────

def _children(box):
    child = box.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


def _text(text: str, css: str) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    label.add_css_class(css)
    return label


def _button(label: str, *css: str) -> Gtk.Button:
    btn = Gtk.Button(label=label, halign=Gtk.Align.START)
    for c in css:
        btn.add_css_class(c)
    return btn


def _icon_button(icon: str, label: str) -> Gtk.Button:
    btn = Gtk.Button(icon_name=icon, valign=Gtk.Align.CENTER)
    for c in ('flat', 'circular', 'catena-copy'):
        btn.add_css_class(c)
    btn.set_tooltip_text(label)
    set_accessible_label(btn, label)
    return btn


def references(text: str) -> list[tuple[int, int, sword_bridge.Ref]]:
    """The verse references `text` prints, where the app can tell the verse:
    (start, end, (book, chapter, verse)). Not from the ninth Psalm to the
    147th: the Latin and Greek Bibles number those one less, half the
    quotations count their way, and the page does not say which."""
    out = []
    for start, end, osis in crossref_sources.find_refs(text):
        ref = sword_bridge.parse_osis_ref(osis)
        if (ref and not (ref[0] == 'Psalms' and 9 <= ref[1] <= 147)
                and crossref_sources._exists(ref)):
            out.append((start, end, ref))
    return out


def _preview(text):
    """Short preview of a long quote. Prefer ending at the last sentence
    boundary in the window — a word-boundary cut can land right after a
    paragraph opener ("Secondly,…") — falling back to the last word plus an
    ellipsis when the final sentence break comes too early. A sentence-ended
    preview keeps its own punctuation and no ellipsis."""
    cut = text[:_PREVIEW_CHARS]
    ends = [m.end() for m in _SENTENCE_END_RE.finditer(cut)]
    if ends and ends[-1] >= int(_PREVIEW_CHARS * 0.6):
        return cut[:ends[-1]].rstrip()
    # The word cut sheds any clause punctuation it landed on ("flesh,…" —
    # one combined strip set, so "earth -" loses the space behind the dash
    # too), and never doubles an ellipsis the source text already carries.
    tail = cut.rsplit(' ', 1)[0].rstrip(' \t\n,;:–—-')
    return tail if tail.endswith('…') else tail + '…'


def _category_name(cat):
    """Display name for a DB category value (translated; raw value on a miss)."""
    name = _CATEGORIES.get(cat, (None, ''))[0]
    return _(name) if name else cat


#: The suffix of a voice that reached us in another's book. Nearly all name
#: Aquinas; the rest are rare and stay as the pack has them.
_QUOTED_BY = re.compile(r'^\(as quoted by ([^,()]+?)(?:, AD (\d+))?\)$')
_CATENA_AUREA = 'Catena Aurea by Aquinas'
#: "(de Trin. xv. c. 20. [xi.]) ", at the head of an extract in it.
_LEAD_SOURCE = re.compile(r'\((?:[^()]|\([^()]*\)){2,120}\)\s*')


def _by_aquinas(e) -> bool:
    return bool(e.get('source_title') == _CATENA_AUREA)


def _author_name(name):
    """An author as the reader's language names them. A Bible book quoted as
    a voice takes the app's own book name; anyone else, the name in
    data/author_names, or the English where that has none."""
    if name in _ALL_BOOK_SET:
        return book_label(name)
    return catena_bridge.author_name(name, current_language())


def _work(e) -> tuple[str, str]:
    """(the work, what more to say of how it reached us), in the reader's
    language."""
    if _by_aquinas(e):
        return _('in Aquinas’s Catena Aurea'), ''
    suffix = e.get('author_suffix') or ''
    m = _QUOTED_BY.match(suffix)
    if m:
        who = _author_name(m.group(1))
        suffix = (_('(as quoted by {name}, AD {year})').format(
                      name=who, year=m.group(2)) if m.group(2)
                  else _('(as quoted by {name})').format(name=who))
    return e.get('source_title') or '', suffix


def _passage(e) -> str:
    """The verses the voice is about: "3:16", "3:16–21", "7:8–11:10"."""
    (ch, v), (end_ch, end_v) = (catena_bridge.place_of(e[k])
                                for k in ('start', 'end'))
    if (ch, v) == (end_ch, end_v):
        return f'{ch}:{v}'
    return (f'{ch}:{v}–{end_v}' if ch == end_ch
            else f'{ch}:{v}–{end_ch}:{end_v}')


def _source_markup(e, key: int) -> str:
    """The line over a quotation: its work (the title itself is the link,
    quiet at rest, clay on hover), the passage it is about where that is more
    than this verse, and what is to be known of its English."""
    esc = GLib.markup_escape_text
    title, suffix = _work(e)
    title = title or (_('Source') if e.get('source_url') else '')
    if title and e.get('source_url'):
        # underline="none": Pango underlines label links itself, outside CSS
        # reach.
        title = (f'<a href="{esc(e["source_url"])}">'
                 f'<span underline="none">{esc(title)}</span></a>')
    else:
        title = esc(title)
    bits = [' '.join(b for b in (title, esc(suffix)) if b)]
    if e['start'] != key or e['end'] != key:
        bits.append(esc(_('on {passage}').format(
            passage=_passage(e)).replace(' ', '\u00a0')))
    if e['translation'] == catena_bridge.NEW_TRANSLATION:
        bits.append(esc(_('new translation, no translator named')))
    elif e['translation'] == catena_bridge.MACHINE_TRANSLATION:
        bits.append(esc(_('translated or revised by machine')))
    return ' · '.join(b for b in bits if b)


def _writer_year(e) -> int | None:
    """The year to set a writer by."""
    year = catena_bridge.died(e['author']) or e['year']
    return None if year == catena_bridge._UNKNOWN_YEAR else year


def _date(e) -> str:
    """When the writer lived: the year he died where that is confirmed, else
    about when he wrote."""
    year = _writer_year(e)
    if year is None:
        return ''
    if catena_bridge.died(e['author']):
        return _('died {year}').format(year=year)
    if year < 0:
        return _('c. {year} BC').format(year=-year)
    return _('c. {year} AD').format(year=year)
