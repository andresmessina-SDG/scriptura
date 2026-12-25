"""catena_reader.py — the Historical Commentaries pane subsystem.

Renders the "chorus" of church-history voices on the verse the partnered
Bible pane is showing: a clamped reading column grouped by era, each voice
an author eyebrow, the source title, and the quote (previewed, expandable).
Mirrors genbook_reader's shape — a class the pane composes and drives — but
owns the voice column rather than the flowing TextView.
"""

import html
import logging
import re
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib
import a11y
from a11y import set_accessible_label
from gtk_utils import clear_children, fade_in
from i18n import _, ngettext, book_label, current_language, N_

import catena_bridge
import sermons
import sword_bridge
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
_SENTENCE_END_RE = re.compile(r'[.!?]["”’)]?(?=\s)')
_ALL_BOOK_SET = frozenset(sword_bridge._ALL_BOOKS) | frozenset(
    sword_bridge.DEUTEROCANON)

# Quotes longer than this get a Read more/Show less toggle (the voice shows
# only a short preview string until expanded) so a 1,000-word Augustine
# entry doesn't bury the others — and its full layout isn't built until read.
_PREVIEW_CHARS = 320

# Cap the voices rendered at once. A handful of verses (John 1:1 has 100+)
# would otherwise spawn hundreds of wrapping labels that re-flow on every
# pane resize. The rest surface behind a "show all" button.
_VOICE_CAP = 25

# Show the per-figure author filter only once a verse has enough voices
# that scanning by eye gets tedious.
_AUTHOR_FILTER_MIN = 6

# Comfortable reading measure — the same clamp as the Scripture in Stone
# gallery, so the two study surfaces share one column.
_TEXT_W = 680


class CatenaReader:
    def __init__(self, pane=None):
        self._pane = pane
        self._book: Any = None
        self._chapter = None
        self._verse = None
        self._entries = []
        self._category_filter = None  # None == "All"
        self._author_query = ''  # per-figure substring filter
        self._show_all = False   # cap rendered voices until the user asks
        self._applied_font_pt = None
        self._places_key = None
        self._chips_key = None
        self._syncing_chips = False
        self._copy_timers: dict[Gtk.Button, int] = {}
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

        head_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        head_row.add_css_class('catena-header')
        self._header = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self._header.add_css_class('title-4')
        head_row.append(self._header)
        # The author filter hides behind this toggle: at rest the pane opens
        # with header, chips, first voice — the full-width entry appears only
        # when asked for.
        self._search_btn = Gtk.ToggleButton(icon_name='scriptura-system-search-symbolic')
        self._search_btn.add_css_class('flat')
        self._search_btn.set_valign(Gtk.Align.CENTER)
        self._search_btn.set_visible(False)
        self._search_btn.set_tooltip_text(_('Filter by author'))
        set_accessible_label(self._search_btn, _('Filter by author'))
        self._search_btn.connect('toggled', self._on_search_toggled)
        head_row.append(self._search_btn)
        self._root.append(self._clamp(head_row))

        self._author_entry = Gtk.SearchEntry()
        self._author_entry.set_placeholder_text(_('Filter by author…'))
        self._author_entry.set_margin_start(14)
        self._author_entry.set_margin_end(14)
        self._author_entry.set_margin_top(2)
        self._author_entry.set_margin_bottom(10)
        self._author_entry.connect('search-changed', self._on_author_search)
        self._author_entry.connect('stop-search', self._on_stop_search)
        self._author_entry.set_visible(False)
        self._root.append(self._clamp(self._author_entry))

        self._chip_box = Adw.WrapBox(child_spacing=6, line_spacing=6)
        self._chip_box.add_css_class('catena-chips')
        # One tradition at a time — a radio group, not a pile of toggles.
        a11y.set_role(self._chip_box, Gtk.AccessibleRole.RADIO_GROUP)
        set_accessible_label(self._chip_box, _('Filter by tradition'))
        self._root.append(self._clamp(self._chip_box))

        # Places named in the verse under commentary (from the imagery pack,
        # when installed) — outline chips opening a small place dialog, so a
        # quote on Acts 13 can highlight Pisidian Antioch without displacing
        # either pane. Hidden when the pack is absent or the verse names none.
        self._place_box = Adw.WrapBox(child_spacing=6, line_spacing=6)
        self._place_box.add_css_class('catena-chips')
        self._root.append(self._clamp(self._place_box))

        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.ALWAYS)
        self._list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                             vexpand=True)
        self._list.add_css_class('catena-list')
        self._list.add_css_class('catena-page')
        a11y.set_role(self._list, Gtk.AccessibleRole.LIST)
        set_accessible_label(self._list, _('Historical commentary'))
        scroll.set_child(self._clamp(self._list))
        self._root.append(scroll)

        # Font scaling: the .catena-* sizes are em-relative, so one base
        # font-size on the column scales the whole document with the app's
        # reading font size (apply_font_size, called by the pane).
        self._font_provider = Gtk.CssProvider()
        self._list.get_style_context().add_provider(
            self._font_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._root.connect('unrealize', lambda _w: self._cancel_copy_timers())

    # ── public drive ──────────────────────────────────────────────────────────

    def render_for(self, book, chapter, verse):
        """Show commentary on a verse (driven by the partnered Bible pane)."""
        self._book, self._chapter, self._verse = book, chapter, verse
        self._category_filter = None
        self._show_all = False
        self._author_query = ''
        if self._author_entry.get_text():
            self._author_entry.set_text('')  # guarded no-op rebuild below
        self._search_btn.set_active(False)   # fold the filter away
        try:
            self._entries = catena_bridge.lookup(book, chapter, verse) \
                if book and chapter and verse else []
        except Exception:
            _log.exception('catena lookup failed')
            self._entries = []
        # Group by tradition: the lookup returns entries oldest-first, so a
        # stable sort by category rank keeps each group's voices chronological
        # while laying the categories out in reading order.
        self._entries.sort(
            key=lambda e: _CATEGORY_RANK.get(e.get('category', ''),
                                             len(_CATEGORY_RANK)))
        self._rebuild()
        self.apply_font_size(getattr(self._pane, '_font_size', None))

    # ── font scaling ──────────────────────────────────────────────────────────

    def apply_font_size(self, pt):
        """Scale the voice column from the app's reading font size (the
        .catena-* sizes are em-relative). Called on render and whenever the
        pane's appearance changes."""
        if not pt or pt == self._applied_font_pt:
            return
        self._applied_font_pt = pt
        self._font_provider.load_from_data(
            f'.catena-page {{ font-size: {pt}pt; }}'.encode())

    # ── rendering ──────────────────────────────────────────────────────────────

    def _cancel_copy_timers(self):
        for sid in self._copy_timers.values():
            GLib.source_remove(sid)
        self._copy_timers.clear()

    def _clear(self, box):
        clear_children(box)

    def _rebuild(self):
        # The rebuilt voice column arrives with a soft fade instead of a
        # pop (verse steps, filter changes); the chip row is chrome and
        # swaps in place. First frame paints after the rebuild below, so
        # starting the fade here covers every exit path.
        self._cancel_copy_timers()
        fade_in(self._list)
        self._clear(self._list)
        place_key = (self._book, self._chapter, self._verse)
        if place_key != self._places_key:
            self._places_key = place_key
            self._build_place_chips()

        if not self._book:
            self._chips_key = None
            self._clear(self._chip_box)
            self._header.set_text(_('Voices of the Church'))
            self._search_btn.set_visible(False)
            self._list.append(self._status(
                _('Open a Bible alongside this pane'),
                _('Select a verse there to see how the church has read it '
                  'across the centuries.')))
            return

        ref = f'{book_label(self._book)} {self._chapter}:{self._verse}'
        n = len(self._entries)
        self._search_btn.set_visible(n > _AUTHOR_FILTER_MIN)

        q = self._author_query
        shown = [
            e for e in self._entries
            if (self._category_filter is None
                or e['category'] == self._category_filter)
            and (not q
                 or q in e['author'].casefold()
                 or q in _author_name(e['author']).casefold())
        ]

        filtering = self._category_filter is not None or bool(q)
        if not n:
            self._header.set_text(ref)
        else:
            if filtering:
                count = _('{shown} of {total}').format(
                    shown=len(shown), total=n)
            else:
                count = ngettext('{n} voice', '{n} voices', n).format(n=n)
            # Structure bold, statistics quiet: the count rides dimmed after
            # the reference (markup composed here, outside the translated
            # strings).
            self._header.set_markup(
                '{ref} <span alpha="70%">· {count}</span>'.format(
                    ref=GLib.markup_escape_text(ref),
                    count=GLib.markup_escape_text(count)))
            # The pane repopulates itself when the reader picks a verse or a
            # tradition chip, never taking focus — announce what arrived.
            a11y.announce(self._header, f'{ref}, {count}')

        self._build_chips()

        if not self._entries:
            self._list.append(self._status(
                _('No historical commentary on this verse'),
                _('Try a neighbouring verse, or a passage the fathers wrote '
                  'about more often.')))
            return

        if not shown:
            self._list.append(self._status(
                _('No voices match this filter'),
                _('Clear the author filter or choose a different tradition.')))
            return

        display = shown if self._show_all else shown[:_VOICE_CAP]
        sermon = sermons.most_recent()
        prev_cat = None
        for e in display:
            if e['category'] != prev_cat:
                self._list.append(self._category_header(e['category']))
                prev_cat = e['category']
            self._list.append(self._voice(e, sermon))

        if len(shown) > len(display):
            more = Gtk.Button(label=ngettext(
                'Show all {n} voice', 'Show all {n} voices', len(shown)).format(n=len(shown)))
            more.add_css_class('flat')
            more.set_margin_top(8)
            more.connect('clicked', self._on_show_all)
            self._list.append(more)

    def _build_chips(self):
        present = frozenset(e['category'] for e in self._entries)
        if len(present) <= 1:
            self._chips_key = None
            self._clear(self._chip_box)
            self._chip_box.set_visible(False)
            return
        self._chip_box.set_visible(True)
        chips_key = (present, current_language())
        if chips_key == self._chips_key:
            self._sync_chip_states()
            return
        self._chips_key = chips_key
        self._clear(self._chip_box)
        ordered = ['All'] + [c for c in _CATEGORY_ORDER if c in present]
        self._syncing_chips = True
        try:
            for value in ordered:
                label = _('All') if value == 'All' else _category_name(value)
                chip = Gtk.ToggleButton(label=label)
                chip._cat_value = value
                chip.add_css_class('catena-chip')
                active = (value == 'All' and self._category_filter is None) \
                    or (value == self._category_filter)
                if active:
                    chip.set_active(True)
                chip.connect('toggled', self._on_chip_toggled, value)
                # Each chip filters the commentary list below it; without the
                # relation AT sees an unattached toggle.
                a11y.set_role(chip, Gtk.AccessibleRole.RADIO)
                a11y.controls(chip, self._list)
                self._chip_box.append(chip)
        finally:
            self._syncing_chips = False

    def _sync_chip_states(self):
        want = 'All' if self._category_filter is None else self._category_filter
        self._syncing_chips = True
        try:
            child = self._chip_box.get_first_child()
            while child is not None:
                active = getattr(child, '_cat_value', None) == want
                if child.get_active() != active:
                    child.set_active(active)
                child = child.get_next_sibling()
        finally:
            self._syncing_chips = False

    def _build_place_chips(self):
        self._clear(self._place_box)
        places = []
        if self._book and self._chapter and self._verse:
            try:
                places = imagery_bridge.places_for(
                    self._book, self._chapter, self._verse)
            except Exception:
                _log.exception('place lookup failed')
        self._place_box.set_visible(bool(places))
        if not places:
            return
        lead = Gtk.Label(label=_('Places'))
        lead.add_css_class('caption')
        lead.add_css_class('catena-meta')
        lead.set_valign(Gtk.Align.CENTER)
        self._place_box.append(lead)
        for place in places:
            disp = imagery_bridge.place_display_name(place['ancient_name'])
            chip = Gtk.Button(label=disp)
            chip.add_css_class('xref-chip')
            chip.add_css_class('catena-chip-place')
            chip.set_can_shrink(True)
            chip.set_tooltip_text(_('About {place}').format(place=disp))
            set_accessible_label(
                chip, _('About {place}').format(place=disp))
            chip.connect('clicked', self._on_place_chip, place)
            self._place_box.append(chip)

    def _on_place_chip(self, _btn, place):
        root = self._root.get_root()
        if root is None:
            return
        # Imported here, not at module top: imagery_reader pulls in the zoom
        # viewer machinery, which the catena pane otherwise never needs.
        from imagery_reader import present_place_dialog
        present_place_dialog(root, place)

    def _on_chip_toggled(self, chip, value):
        if self._syncing_chips:
            return
        if not chip.get_active():
            # Keep exactly one chip active: re-press if the user untoggled it.
            current = ('All' if self._category_filter is None
                       else self._category_filter)
            if value == current:
                chip.set_active(True)
            return
        new_filter = None if value == 'All' else value
        if new_filter == self._category_filter:
            return
        self._category_filter = new_filter
        self._show_all = False
        self._rebuild()

    def _on_show_all(self, _btn):
        self._show_all = True
        self._rebuild()

    def _on_search_toggled(self, btn):
        active = btn.get_active()
        self._author_entry.set_visible(active)
        if active:
            self._author_entry.grab_focus()
        elif self._author_entry.get_text():
            self._author_entry.set_text('')  # fires search-changed → rebuild

    def _on_stop_search(self, _entry):
        self._search_btn.set_active(False)   # Esc folds the filter away

    def _on_author_search(self, entry):
        q = entry.get_text().strip().casefold()
        if q == self._author_query:
            return  # guard the programmatic clear in render_for
        self._author_query = q
        self._show_all = False
        self._rebuild()

    def _category_header(self, cat):
        """Tradition section header — the Stone gallery's chapter voice: ink
        semibold sans over a one-line italic serif deck."""
        name, deck = _CATEGORIES.get(cat, (None, None))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class('catena-era')
        title = Gtk.Label(label=_(name) if name else cat, xalign=0, wrap=True)
        title.add_css_class('catena-era-title')
        box.append(title)
        if deck:
            sub = Gtk.Label(label=_(deck), xalign=0, wrap=True)
            sub.add_css_class('catena-era-deck')
            box.append(sub)
        return box

    def _voice(self, e, sermon=None):
        """One voice of the catena — the author eyebrow (with year and the
        copy action), the source title, and the serif quote. No card box:
        voices sit on the window background, separated by rhythm alone."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class('catena-voice')

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        eyebrow = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        eyebrow.add_css_class('catena-eyebrow')
        name, suffix = _author_parts(e)
        # The name in plain normal case (bold via .catena-eyebrow) — a person,
        # not a tracked all-caps label.
        markup = GLib.markup_escape_text(name)
        # Only the name and its year ride the eyebrow; the provenance suffix
        # ("(as quoted by Aquinas, AD 1274)") moves to the source line below,
        # so a long parenthetical never wraps the eyebrow.
        year = _year_label(e['year'])
        if year:
            markup += ' <span alpha="70%">· {y}</span>'.format(
                y=GLib.markup_escape_text(year))
        eyebrow.set_markup(markup)
        head.append(eyebrow)

        text = html.unescape(e['text']).strip()
        copy = Gtk.Button(icon_name='scriptura-edit-copy-symbolic')
        copy.add_css_class('flat')
        copy.add_css_class('circular')
        copy.add_css_class('catena-copy')
        copy.set_valign(Gtk.Align.START)
        copy.set_tooltip_text(_('Copy quote'))
        set_accessible_label(copy, _('Copy quote'))
        copy.connect('clicked', self._on_copy, e, text)
        head.append(copy)
        # Into the sermon being written, when there is one — the same door,
        # under the same name, as the verse menu's.
        if sermon is not None:
            label = _('Add to “{title}”').format(
                title=sermon['title'] or _('Untitled sermon'))
            add = Gtk.Button(icon_name='scriptura-sermons-symbolic')
            add.add_css_class('flat')
            add.add_css_class('circular')
            add.add_css_class('catena-copy')
            add.set_valign(Gtk.Align.START)
            add.set_tooltip_text(label)
            set_accessible_label(add, label)
            add.connect('clicked', self._on_collect, e, text)
            head.append(add)
        box.append(head)

        title = e.get('source_title')
        if title or e.get('source_url') or suffix:
            src = Gtk.Label(xalign=0, wrap=True)
            src.add_css_class('catena-source')
            shown = title or (_('Source') if e.get('source_url') else '')
            parts = []
            if shown and e.get('source_url'):
                # The title itself is the link — quiet at rest, clay on hover
                # (.catena-source link). underline="none": Pango underlines
                # label links itself, outside CSS reach.
                parts.append(
                    '<a href="{u}"><span underline="none">{t}</span></a>'
                    .format(u=GLib.markup_escape_text(e['source_url']),
                            t=GLib.markup_escape_text(shown)))
            elif shown:
                parts.append(GLib.markup_escape_text(shown))
            # The provenance ("(as quoted by Aquinas, AD 1274)") rides here,
            # dimmed after the title, rather than crowding the name eyebrow.
            if suffix:
                parts.append('<span alpha="70%">{s}</span>'.format(
                    s=GLib.markup_escape_text(suffix)))
            src.set_markup(' '.join(parts))
            box.append(src)

        quote = Gtk.Label(xalign=0, wrap=True, selectable=True)
        quote.add_css_class('catena-quote')
        # Selectable, but not focusable: keeps drag-select and right-click
        # Copy while dropping the blinking caret a focused read-only label
        # would show (the Stone reader's read-only-prose pattern).
        quote.set_focusable(False)
        quote.set_margin_top(2)
        box.append(quote)
        if self._pane is not None:
            self._pane.attach_dict_to_label(quote)

        if len(text) > _PREVIEW_CHARS:
            # Lazy: hold only a short preview string until the user expands,
            # so a long quote's full Pango layout is never built unless read.
            preview = _preview(text)
            quote.set_text(curl_quotes(preview))
            toggle = Gtk.Button(label=_('Read more'))
            toggle.add_css_class('catena-more')
            toggle.set_halign(Gtk.Align.START)
            state = {'expanded': False}
            toggle.connect('clicked', self._toggle_more, state, quote,
                           preview, text)
            box.append(toggle)
        else:
            quote.set_text(curl_quotes(text))

        return box

    def _toggle_more(self, btn, state, quote, preview, full):
        state['expanded'] = not state['expanded']
        quote.set_text(curl_quotes(full if state['expanded'] else preview))
        btn.set_label(_('Show less') if state['expanded'] else _('Read more'))

    def _citation(self, e):
        """"— Augustine, Tractates on John (AD 416), on John 3:16"."""
        bits = [_author_label(e)]
        title = e.get('source_title')
        if title:
            bits.append(title)
        attribution = ', '.join(bits)
        year = _year_label(e['year'])
        if year:
            attribution = f'{attribution} ({year})'
        ref = f'{book_label(self._book)} {self._chapter}:{self._verse}'
        return _('— {attribution}, on {ref}').format(
            attribution=attribution, ref=ref)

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


#: The suffix nearly every quoted-by line carries (9,269 of them name
#: Aquinas); the rest are rare and stay as the pack has them.
_QUOTED_BY = re.compile(r'^\(as quoted by ([^,()]+?)(?:, AD (\d+))?\)$')


def _author_name(name):
    """An author as the reader's language names them. A Bible book quoted as
    a voice takes the app's own book name; anyone else, the name in
    data/author_names, or the English where that has none."""
    if name in _ALL_BOOK_SET:
        return book_label(name)
    return catena_bridge.author_name(name, current_language())


def _author_parts(e):
    """(author, display suffix), in the reader's language. The pack
    normalizes suffixes — stray whitespace stripped and bare locators
    parenthesized at build time (suffix drives the dimmed eyebrow aside,
    e.g. '(as quoted by Aquinas, AD 1274)')."""
    suffix = e.get('author_suffix') or ''
    m = _QUOTED_BY.match(suffix)
    if m:
        who = _author_name(m.group(1))
        suffix = (_('(as quoted by {name}, AD {year})').format(
                      name=who, year=m.group(2)) if m.group(2)
                  else _('(as quoted by {name})').format(name=who))
    return _author_name(e['author']), suffix


def _author_label(e):
    """Author with the suffix, one line — the copy line's attribution."""
    name, suffix = _author_parts(e)
    return f'{name} {suffix}' if suffix else name


def _year_label(year):
    if year is None or year == catena_bridge._UNKNOWN_YEAR:
        return ''
    if year < 0:
        return _('c. {year} BC').format(year=-year)
    return _('c. {year} AD').format(year=year)
