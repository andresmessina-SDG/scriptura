"""Interlinear reading surface — word-stack cells in original word order.

Renders a TAGNT chapter as a wrapping flow of word cells: the Greek surface
form in the reading serif with its analysis stacked beneath (gloss and
parsing by default; transliteration and Strong's number a chip away). Words
flow and wrap like text — BibleHub's skeleton — but hierarchy comes from
type, not colour: the serif belongs to scripture, apparatus is small warm
sans, and the one accent appears only on tappable things (the chips, the
word under the pointer).

Cells are plain Gtk widgets in a WordFlow (interlinear_flow) — a word-wrap
container with natural per-word widths; GtkFlowBox's uniform grid wasted
half the surface and shifted horizontally during incremental builds. A
chapter is ~500 words (~150 ms to build; the longest ~1200), so
construction is chunked through idle callbacks with a generation guard —
the first screenful paints immediately and navigation can never paint a
stale chapter, and with line-packed layout the streamed-in tail can never
move what's already on screen.
"""
import re
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Graphene, Gtk

import interlinear_data
import settings
import styles
import word_morphology
import tasks
from a11y import set_accessible_description, set_accessible_label
from gtk_utils import free_when_closed
from interlinear_flow import WordFlow
from i18n import _, N_, book_label
from menu_rows import menu_page, menu_popover, menu_row, menu_title


# Line id → (settings default, chip label). Order = stack order in the cell.
# 'variants' is Greek-only and not a stacked line: it shows the words the
# reading stream leaves out, in place, and the edition tags under words the
# editions disagree about (the apparatus — interlinear_data.apparatus).
_LINES = [
    ('strongs',  False, N_('Strong’s')),
    ('translit', False, N_('Translit')),
    ('gloss',    True,  N_('Gloss')),
    ('parse',    True,  N_('Parsing')),
    ('variants', False, N_('Variants')),
    ('ketiv',    False, N_('Ketiv')),
]
_SETTINGS_KEY = 'interlinear_lines'

# Cantillation marks (te'amim, U+0591–05AF) — strippable for a calmer
# Hebrew reading surface; vowel points (niqqud) always stay.
_CANTILLATION_RE = re.compile('[֑-֯]')

_CHUNK = 120            # cells per idle batch — first batch ≈ one screenful

# What stands round a word and is not part of it.
_PUNCTUATION = ' .,;·¶⟦⟧()[]—\u05be\u05c0\u05c3'

# How long after a press the page may still shrink as the lexicon opens.
_OPENING_US = 1_500_000


class _Stack(Gtk.Box):
    """One word and the lines under it, or a verse number: what the arrow
    keys step between and Enter presses. `press` and `menu` are given the
    stack itself."""

    def __init__(self, press, menu=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,
                         accessible_role=Gtk.AccessibleRole.BUTTON, **kwargs)
        self.press, self.menu = press, menu
        self.verse = 0
        self.word: Any = None
        self.set_cursor_from_name('pointer')
        click = Gtk.GestureClick()
        click.connect('released', self._on_released)
        self.add_controller(click)
        if menu is not None:
            right = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            right.connect('pressed', lambda *_a: menu(self))
            self.add_controller(right)
            hold = Gtk.GestureLongPress(touch_only=True)
            hold.connect('pressed', self._on_hold)
            self.add_controller(hold)

    def do_grab_focus(self):
        """A box gives the focus to its children; this one takes it."""
        return self.get_focusable() and Gtk.Widget.do_grab_focus(self)

    def do_focus(self, _direction):
        return not self.is_focus() and self.grab_focus()

    def _on_released(self, _gesture, n_press, _x, _y):
        if n_press == 1:
            self.press(self)

    def _on_hold(self, gesture, _x, _y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.menu(self)


def _object_marker():
    return _('Marks the definite object; English does not translate it')


class InterlinearReader:
    def __init__(self, pane=None):
        self._pane = pane
        self._module = None
        self._rtl = False
        self._book: Any = None
        self._chapter = None
        self._verse_anchors = {}     # verse -> first cell widget (scroll targets)
        self._cells = []             # (cell_box, line_labels dict)
        self._stops: list[Any] = []  # what the arrow keys visit, in order
        self._stop: Any = None       # the one Tab comes to
        self._absent: list[Any] = [] # "not in this text", one a verse
        self._kept: Any = None       # (child at the top of the view, offset)
        self._kept_layout: Any = None  # the layout _kept was read in
        self._keep_idle = 0
        self._open_cell: Any = None  # the word whose entry is open
        self._opened_at = 0
        self._lexicon: Any = None
        self._marked: Any = None     # the chosen verse's number
        self._task_key = f'interlinear:{id(self)}'
        self._build_idle = 0
        self._scroll_idle = 0
        self._scroll_timer = None
        self._scroll_verse = None    # where a scroll under way is going
        self._applied_font = None
        self._lines = self._load_line_prefs()
        self._build_widget()

    @property
    def widget(self):
        return self._root

    # ── construction ────────────────────────────────────────────────────────

    def _build_widget(self):
        self._root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._root.connect('unmap', self._on_unmap)
        self._root.connect('unrealize', self._on_unrealize)

        # Chip strip: which analysis lines show. Same capsule idiom as the
        # module picker's filter chips; a WrapBox so narrow split panes wrap
        # cleanly onto two rows instead of forcing a ~390px pane floor.
        chips = Adw.WrapBox(child_spacing=6, line_spacing=6)
        chips.set_margin_start(14)
        chips.set_margin_end(14)
        chips.set_margin_top(10)
        chips.set_margin_bottom(2)
        self._chip_btns = {}
        for line_id, _default, label in _LINES:
            btn = Gtk.ToggleButton(label=_(label))
            btn.add_css_class('interlinear-chip')
            btn.set_active(self._lines[line_id])
            set_accessible_label(btn, _(label))
            btn.connect('toggled', self._on_chip_toggled, line_id)
            self._chip_btns[line_id] = btn
            chips.append(btn)
        self._chip_btns['variants'].set_tooltip_text(
            _('Textual variants: words other editions add, leave out or '
              'read differently'))
        self._chip_btns['ketiv'].set_tooltip_text(
            _('The written form (Ketiv) under the read form (Qere) where '
              'the scribes corrected the text'))
        # Cantillation toggle — Hebrew only (shown/hidden per module). Not a
        # stacked line: it transforms the word text itself, so it has its
        # own handler rather than the visibility one above.
        self._accents_btn = Gtk.ToggleButton(label=_('Accents'))
        self._accents_btn.add_css_class('interlinear-chip')
        self._accents_btn.set_active(self._lines['accents'])
        self._accents_btn.set_tooltip_text(_('Cantillation marks'))
        set_accessible_label(self._accents_btn, _('Cantillation marks'))
        self._accents_btn.connect('toggled', self._on_accents_toggled)
        self._accents_btn.set_visible(False)
        chips.append(self._accents_btn)
        self._root.append(chips)

        self._header = Gtk.Label(xalign=0)
        self._header.add_css_class('interlinear-chap-head')
        self._header.set_margin_start(22)
        self._header.set_margin_top(14)
        self._header.set_margin_bottom(6)
        self._root.append(self._header)

        self._flow = WordFlow()
        self._flow.set_valign(Gtk.Align.START)
        self._flow.set_margin_start(18)
        self._flow.set_margin_end(18)
        self._flow.set_margin_bottom(24)
        self._flow.on_layout = self._on_layout
        self._flow.on_focus = self._on_page_focus
        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key)
        self._flow.add_controller(keys)

        # In place of the words: outside this Testament, or when the chapter
        # cannot be read. The button leads on from either.
        self._empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                              spacing=12, margin_top=80, margin_bottom=48,
                              margin_start=22, margin_end=22, visible=False)
        self._empty_label = Gtk.Label(wrap=True,
                                      justify=Gtk.Justification.CENTER)
        self._empty_label.add_css_class('dim-label')
        self._empty.append(self._empty_label)
        self._empty_btn = Gtk.Button(halign=Gtk.Align.CENTER)
        self._empty_btn.connect('clicked', self._on_empty_clicked)
        self._empty.append(self._empty_btn)
        self._empty_to: Any = None   # the module the button opens, or None

        # Attribution: the credit is part of the feature, kept quiet. The
        # source asks for the link and for word of any change.
        attrib = Gtk.Label()
        attrib.set_markup(
            '<a href="{url}">{source}</a> · CC BY 4.0 · {changed}'.format(
                url=interlinear_data.SOURCE_URL,
                source=GLib.markup_escape_text(interlinear_data.ATTRIBUTION),
                changed=GLib.markup_escape_text(_('adapted'))))
        attrib.add_css_class('interlinear-attrib')
        attrib.set_wrap(True)
        attrib.set_xalign(0)
        attrib.set_margin_start(22)
        attrib.set_margin_end(22)
        attrib.set_margin_bottom(14)

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        column.append(self._flow)
        column.append(self._empty)
        column.append(attrib)

        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.set_vexpand(True)
        self._scroll.set_child(column)
        self._root.append(self._scroll)
        adj = self._scroll.get_vadjustment()
        adj.connect('value-changed', self._on_scrolled)
        adj.connect('notify::page-size', self._keep_open_word_in_view)

    def _load_line_prefs(self):
        saved = settings.get(_SETTINGS_KEY) or {}
        prefs = {line_id: bool(saved.get(line_id, default))
                 for line_id, default, _label in _LINES}
        prefs['accents'] = bool(saved.get('accents', True))
        return prefs

    # ── rendering ───────────────────────────────────────────────────────────

    def _cancel_build(self):
        if self._build_idle:
            GLib.source_remove(self._build_idle)
            self._build_idle = 0

    def _on_unmap(self, _w=None):
        self._cancel_scroll()
        if self._keep_idle:
            GLib.source_remove(self._keep_idle)
            self._keep_idle = 0

    def _on_unrealize(self, _w=None):
        tasks.cancel(self._task_key)
        self._cancel_build()
        self._clear()

    def _clear(self):
        self._cancel_scroll()
        self._flow.remove_all()
        self._cells = []
        self._verse_anchors = {}
        self._stops = []
        self._stop = self._open_cell = self._marked = self._kept = None
        self._absent = []

    def render_for(self, module, book, chapter, verse):
        """Load and show a chapter; scrolls to `verse` when it's > 1.
        Re-renders only on a module/chapter change — a verse broadcast
        within the current chapter just scrolls."""
        if (module, book, chapter) == (self._module, self._book,
                                       self._chapter):
            self._mark_verse(verse)
            self._scroll_to_verse(verse)
            return
        self._cancel_build()
        self._cancel_scroll()
        self._module = module
        self._rtl = interlinear_data.is_hebrew(module)
        self._book, self._chapter = book, chapter
        # The chapter is loaded whole, with the apparatus columns, so the
        # Variants and Ketiv chips toggle without a reload. Hebrew keeps to
        # the reading stream: its out-of-stream rows are LXX insertions,
        # which the Ketiv chip is not about.
        if self._rtl:
            def load(m, b, c):
                return [w for w in interlinear_data.load_chapter_full(m, b, c)
                        if w.in_stream]
        else:
            load = interlinear_data.load_chapter_full

        # A failed load must still reach _show_chapter: a silently dead
        # worker would leave the previous chapter on screen under the new
        # navigation state. The chunked build keeps polling the task so a
        # newer chapter cancels it mid-build. (apply/on_error fire from the
        # main loop, so closing over `task` is race-free here.)
        task = tasks.submit(
            self._task_key,
            lambda _t: load(module, book, chapter),
            lambda words: self._show_chapter(task, words, verse),
            on_error=lambda _exc: self._show_chapter(task, [], verse))

    def _show_chapter(self, task, words, verse):
        if not task.is_current():
            return GLib.SOURCE_REMOVE
        self._cancel_build()
        self._clear()
        self._header.set_label(f'{book_label(self._book)} {self._chapter}')
        self._flow.set_rtl(self._rtl)
        self._accents_btn.set_visible(self._rtl)
        self._chip_btns['variants'].set_visible(not self._rtl)
        self._chip_btns['ketiv'].set_visible(self._rtl)
        if not words:
            self._flow.set_visible(False)
            self._show_empty()
            self._scroll.get_vadjustment().set_value(0)
            return GLib.SOURCE_REMOVE
        self._flow.set_visible(True)
        self._empty.set_visible(False)
        self._scroll.get_vadjustment().set_value(0)

        # A verse the text leaves out whole says so beside its number.
        in_text = {w.verse for w in words if w.in_stream}

        # Chunked build: append _CHUNK cells per idle tick so the first
        # screenful paints immediately and long chapters never stall input.
        def build(start):
            self._build_idle = 0
            if not task.is_current():
                return GLib.SOURCE_REMOVE
            last_verse = words[start - 1].verse if start else 0
            for w in words[start:start + _CHUNK]:
                if w.verse != last_verse:
                    # A psalm's title, verse 0, keeps a line of its own.
                    self._append_verse_number(
                        w.verse,
                        new_line=last_verse == 0 and words[0].verse == 0)
                    if w.verse not in in_text:
                        self._append_absent()
                    last_verse = w.verse
                self._append_cell(w)
            if start + _CHUNK < len(words):
                self._build_idle = GLib.idle_add(build, start + _CHUNK)
            elif verse and verse > 1:
                # Layout needs a tick after the last append before anchor
                # positions are meaningful.
                self._scroll_idle = GLib.idle_add(self._scroll_to_verse, verse)
            self._mark_verse(verse)
            return GLib.SOURCE_REMOVE

        build(0)
        return GLib.SOURCE_REMOVE

    def _show_empty(self):
        """Why there are no words here, and the way on."""
        home = interlinear_data.module_for(self._book)
        self._empty_to = None
        if home == self._module:
            self._empty_label.set_label(
                _('This chapter could not be read. Download the interlinear '
                  'again.'))
            self._empty_btn.set_label(_('Open the Module Manager'))
        else:
            self._empty_label.set_label(
                _('The Hebrew Old Testament ends at Malachi.')
                if self._rtl else
                _('The Greek New Testament begins at Matthew.'))
            hebrew = home == interlinear_data.HEBREW
            if home and interlinear_data.is_installed(home):
                self._empty_to = home
                self._empty_btn.set_label(
                    _('Open the Hebrew interlinear') if hebrew
                    else _('Open the Greek interlinear'))
            else:
                self._empty_btn.set_label(
                    _('Get the Hebrew interlinear') if hebrew
                    else _('Get the Greek interlinear'))
        self._empty_btn.set_visible(home is not None and self._pane is not None)
        self._empty.set_visible(True)

    def _on_empty_clicked(self, _btn):
        if self._empty_to:
            self._pane._apply_module_change(self._empty_to)
            return
        root = self._root.get_root()
        if hasattr(root, 'show_interlinear_downloads'):
            root.show_interlinear_downloads()

    def _append_stop(self, stop, **place):
        self._flow.append(stop, **place)
        self._stops.append(stop)
        if self._stop is None:
            self._set_stop(stop)

    def _append_verse_number(self, verse, new_line=False):
        stop = _Stack(self._on_verse_pressed)
        stop.verse = verse
        stop.add_css_class('interlinear-vnum-cell')
        lbl = Gtk.Label(label=str(verse))
        lbl.add_css_class('interlinear-vnum')
        stop.append(lbl)
        stop.set_baseline_child(0)
        set_accessible_label(stop, _('Verse {n}').format(n=verse))
        self._append_stop(stop, join_next=True, new_line=new_line)
        self._verse_anchors[verse] = stop

    def _append_absent(self):
        """Beside the number of a verse only other editions have."""
        btn = Gtk.Button(label=_('not in this text'))
        btn.add_css_class('flat')
        btn.add_css_class('interlinear-absent')
        btn.set_tooltip_text(_('Show what other editions read'))
        btn.connect('clicked',
                    lambda _b: self._chip_btns['variants'].set_active(True))
        btn.set_visible(not self._lines['variants'])
        self._flow.append(btn)
        self._absent.append(btn)

    def _append_cell(self, w):
        cell = _Stack(self._on_word_pressed, self._show_word_menu)
        cell.verse, cell.word = w.verse, w
        cell.add_css_class('interlinear-cell')

        labels = {}
        strongs = Gtk.Label(label=w.strongs_all or w.strongs)
        strongs.add_css_class('interlinear-strongs')
        labels['strongs'] = strongs

        translit = Gtk.Label(label=w.translit)
        translit.add_css_class('interlinear-translit')
        labels['translit'] = translit

        shown = w.surface
        if self._rtl and not self._lines['accents']:
            shown = _CANTILLATION_RE.sub('', shown)
        # A word the reading stream leaves out is set in the apparatus
        # brackets a critical edition uses, and dimmed: it is another
        # tradition's text, present for comparison.
        if not w.in_stream:
            shown = f'⟦{shown}⟧'
        surface = Gtk.Label(label=shown)
        surface.add_css_class(
            'interlinear-word-heb' if self._rtl else 'interlinear-word')
        if not w.in_stream:
            surface.add_css_class('interlinear-word-variant')
        labels['surface'] = surface
        labels['_surface_full'] = w.surface   # for the accents toggle

        said, marker = interlinear_data.gloss_text(w.gloss)
        # A space keeps an emptied gloss line its height.
        gloss = Gtk.Label(label=said or ' ')
        gloss.add_css_class('interlinear-gloss')
        # TAGNT marks words English supplies implicitly with angle brackets
        # ('<the>'); render those as quiet annotation, not markup.
        if said.startswith('<') and said.rstrip('.,;·').endswith('>'):
            gloss.add_css_class('interlinear-gloss-implicit')
        if marker:
            gloss.set_tooltip_text(_object_marker())
        labels['gloss'] = gloss

        if self._rtl:
            # 'HR/Ncfsa' → 'R · Ncfsa': the H is the language tag (A for
            # Aramaic), the slashes separate morphemes (prefix/stem/suffix).
            code = w.morph[1:]
            parse = Gtk.Label(label=code.replace('/', ' · '))
        else:
            parse = Gtk.Label(label=w.morph.replace(' ', ' · '))
        parse.add_css_class('interlinear-parse')
        decoded = self._parsing(w)
        if decoded:
            parse.set_tooltip_text(decoded)
        labels['parse'] = parse

        # The apparatus: who carries or lacks the word, and what the other
        # tradition reads. Two small sans lines in the parsing register,
        # shown with the Variants chip; the source's note is the tooltip.
        # Under Hebrew the same box holds the Ketiv: the written form in
        # the Hebrew face, its gloss beneath, shown with the Ketiv chip.
        variants = None
        if self._rtl:
            k = interlinear_data.ketiv(w)
            if k is not None:
                variants = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                written = Gtk.Label(label=k.written)
                kgloss_text, _marker = interlinear_data.gloss_text(k.gloss)
                written.add_css_class('interlinear-ketiv')
                variants.append(written)
                kgloss = Gtk.Label(label=f'“{kgloss_text}”')
                kgloss.add_css_class('interlinear-reading')
                variants.append(kgloss)
                cell.set_tooltip_text(interlinear_data.ketiv_note(w, k))
        else:
            ap = (interlinear_data.apparatus(w)
                  if w.editions or w.variant else None)
            if ap is not None and (ap.editions or ap.reading):
                variants = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                if ap.editions:
                    eds = Gtk.Label(label=ap.editions)
                    eds.add_css_class('interlinear-editions')
                    variants.append(eds)
                if ap.reading:
                    reading = Gtk.Label(label=ap.reading)
                    reading.add_css_class('interlinear-reading')
                    variants.append(reading)
                if ap.note:
                    cell.set_tooltip_text(ap.note)
        labels['variants'] = variants
        # The chip without which the whole word is hidden: another edition's
        # word, or one written in the Hebrew and not read aloud.
        needs = ('variants' if not w.in_stream else
                 'ketiv' if not w.surface else None)
        labels['_needs'] = needs
        if needs == 'ketiv':
            gloss.set_label(' ')

        for line_id in ('strongs', 'translit'):
            labels[line_id].set_visible(self._lines[line_id])
        for line_id in ('gloss', 'parse'):
            labels[line_id].set_visible(self._lines[line_id])
        align = Gtk.Align.END if self._rtl else Gtk.Align.START
        for lbl in (strongs, translit, surface, gloss, parse):
            lbl.set_halign(align)
            cell.append(lbl)
        if variants is not None:
            for lbl in variants:
                lbl.set_halign(align)
            variants.set_visible(
                self._lines['ketiv' if self._rtl else 'variants'])
            cell.append(variants)
        # Words of one line stand on one baseline, whatever hangs below.
        cell.set_baseline_child(2)
        if needs:
            cell.set_visible(self._lines[needs])
        if not w.in_stream:
            cell.add_css_class('interlinear-cell-variant')

        set_accessible_label(
            cell, ' — '.join(t for t in (w.surface, said) if t))
        if decoded:
            set_accessible_description(cell, decoded)

        self._append_stop(cell)
        self._cells.append((cell, labels))

    def _parsing(self, w):
        """The parsing in words, '' where the source gives none."""
        said = word_morphology.describe(self._morph_code(w.morph, self._rtl))
        if said and self._rtl and w.morph.startswith('A'):
            return _('Aramaic') + ' · ' + said
        return said

    @staticmethod
    def _morph_code(morph, hebrew):
        """The stored code as a word click passes it on: 'P-1NS CONJ' names
        its key once for each part."""
        if hebrew:
            return f'oshm:{morph}'
        return ' '.join(f'robinson:{code}' for code in morph.split())

    # ── interactions ────────────────────────────────────────────────────────

    def _on_chip_toggled(self, btn, line_id):
        on = btn.get_active()
        self._lines[line_id] = on
        settings.put(_SETTINGS_KEY, dict(self._lines))
        for cell, labels in self._cells:
            if line_id in ('variants', 'ketiv'):
                # Whole cells come and go (the words other editions add),
                # and the lines under the words that differ — the Greek
                # apparatus or the Hebrew Ketiv, whichever this chip is.
                if labels['_needs'] == line_id:
                    cell.set_visible(on)
                if labels['variants'] is not None:
                    labels['variants'].set_visible(on)
            else:
                labels[line_id].set_visible(on)
        if line_id == 'variants':
            for note in self._absent:
                note.set_visible(not on)
        # Cell heights changed — drop the flow's cached sizes and reflow.
        self._flow.invalidate_sizes()

    def _on_accents_toggled(self, btn):
        on = btn.get_active()
        self._lines['accents'] = on
        settings.put(_SETTINGS_KEY, dict(self._lines))
        for _cell, labels in self._cells:
            full = labels['_surface_full']
            shown = full if on else _CANTILLATION_RE.sub('', full)
            if labels['_needs'] == 'variants':
                shown = f'⟦{shown}⟧'
            labels['surface'].set_label(shown)
        # Mark widths change with the marks — reflow with fresh sizes.
        self._flow.invalidate_sizes()

    def _on_word_pressed(self, cell):
        if cell.word.strongs:
            self._open_entry(cell, cell.word.strongs)
        else:
            # "To him" and its like have no number, so no entry: the meaning
            # and the parsing in full are all there is to say.
            self._show_word_menu(cell)

    def _open_entry(self, cell, strongs):
        """Route through the pane's word-click callback — the same path a
        Strong's-tagged Bible click takes (window shows the lexicon spinner,
        fetches the definition off-thread, then displays). The morph/phrase
        transient buffers are the documented click-time contract."""
        pane, w = self._pane, cell.word
        if pane is None or not pane._on_word_click:
            return
        self._tint_open(cell)
        self._opened_at = GLib.get_monotonic_time()
        pane._current_morph = (self._morph_code(w.morph, self._rtl)
                               if w.morph else None)
        numbers = w.strongs_all.split()
        pane._current_phrase = (numbers if len(numbers) > 1 else None, None)
        pane._on_word_click(pane, strongs)
        if self._lexicon is None:
            self._lexicon = getattr(pane, '_lex_panel', None)
            if self._lexicon is not None:
                self._lexicon.connect('hide', lambda _p: self._tint_open(None))

    def _tint_open(self, cell):
        """Keep the word whose entry is open marked on the page."""
        if self._open_cell is not None:
            self._open_cell.remove_css_class('interlinear-cell-open')
        self._open_cell = cell
        if cell is not None:
            cell.add_css_class('interlinear-cell-open')

    def _keep_open_word_in_view(self, adj, _param):
        """The lexicon opens over the foot of the page: a word pressed there
        comes up with it."""
        cell = self._open_cell
        if (cell is None or GLib.get_monotonic_time() - self._opened_at
                > _OPENING_US):
            return
        ok, box = cell.compute_bounds(self._flow)
        if ok:
            foot = box.get_y() + box.get_height() + 12
            if foot > adj.get_value() + adj.get_page_size():
                adj.set_value(foot - adj.get_page_size())

    def _on_verse_pressed(self, stop):
        """Choose the verse, here and in the other pane."""
        self._mark_verse(stop.verse)
        pane = self._pane
        if pane is not None and pane._on_verse_select:
            pane._selected_verse = stop.verse
            pane._on_verse_select(pane, stop.verse)

    def _mark_verse(self, verse):
        anchor = self._verse_anchors.get(verse)
        if anchor is self._marked:
            return
        if self._marked is not None:
            self._marked.remove_css_class('selected')
        self._marked = anchor
        if anchor is not None:
            anchor.add_css_class('selected')

    # ── a word's menu ───────────────────────────────────────────────────────

    def _shown_word(self, cell):
        """The word as the page has it, accents on or off, without the
        punctuation round it."""
        return next(la['surface'].get_label() for c, la in self._cells
                    if c is cell).strip(_PUNCTUATION)

    def _verse_text(self, verse):
        """The verse's words as shown, and where they stand."""
        words = ' '.join(labels['surface'].get_label()
                         for cell, labels in self._cells
                         if cell.verse == verse and cell.get_visible())
        # A maqaf ties its word to the next.
        words = words.replace('\u05be ', '\u05be')
        where = f'{book_label(self._book)} {self._chapter}'
        return f'{words}\n{where}:{verse}' if verse else f'{words}\n{where}'

    def _show_word_menu(self, cell):
        w = cell.word
        shown = self._shown_word(cell)
        pop = menu_popover()
        pop.set_parent(cell)
        free_when_closed(pop, unparent_later=True)
        page = menu_page()
        page.append(menu_title(shown or w.translit))
        said, marker = interlinear_data.gloss_text(w.gloss)
        about = [_object_marker()] if marker and not said else [
            said.rstrip('.,;·')]
        about.append(self._parsing(w))
        for text in filter(None, about):
            line = Gtk.Label(label=text, wrap=True, max_width_chars=32,
                             justify=Gtk.Justification.CENTER)
            line.add_css_class('dim-label')
            line.set_margin_start(8)
            line.set_margin_end(8)
            page.append(line)
        page.get_last_child().set_margin_bottom(6)

        def row(icon, label, act):
            def run(_b):
                pop.popdown()
                act()
            btn = menu_row(icon, label)
            btn.connect('clicked', run)
            page.append(btn)

        numbers = w.strongs_all.split() if w.strongs else []
        search = getattr(getattr(self._pane, '_lex_panel', None),
                         '_on_search_query', None)
        for n in numbers:
            row('scriptura-accessories-dictionary-symbolic',
                _('Look up {number}').format(number=n),
                lambda n=n: self._open_entry(cell, n))
        if numbers and search is not None:
            row('scriptura-system-search-symbolic', _('Find this word'),
                lambda: search(f'strong:{w.strongs}'))
        row('scriptura-edit-copy-symbolic', _('Copy word'),
            lambda: self._copy(shown))
        row('scriptura-edit-copy-symbolic', _('Copy verse'),
            lambda: self._copy(self._verse_text(w.verse)))
        pop.set_child(page)
        pop.popup()

    def _copy(self, text):
        self._root.get_clipboard().set(text)
        root = self._root.get_root()
        if hasattr(root, '_toast'):
            root._toast(_('Copied'))

    # ── the keyboard ────────────────────────────────────────────────────────

    def _set_stop(self, stop):
        """Tab stops at one word; the arrow keys move which."""
        if self._stop is not None:
            self._stop.set_focusable(False)
        self._stop = stop
        if stop is not None:
            stop.set_focusable(True)

    def _on_page_focus(self):
        """The Tab key has come to the words: to the one it left, or where
        that has gone out of view, to the first in view."""
        if self._stop is None:
            return False
        adj = self._scroll.get_vadjustment()
        top = adj.get_value()
        at = self._flow.line_top(self._stop)
        if at is None or not top <= at < top + adj.get_page_size():
            found = self._flow.line_at(top + 24)
            if found is not None and found[0] in self._stops:
                self._set_stop(found[0])
        return self._stop.grab_focus()

    def _on_key(self, _controller, key, _code, state):
        stop = self._stop
        if stop is None or not stop.is_focus():
            return False
        if state & Gdk.ModifierType.CONTROL_MASK:
            if key in (Gdk.KEY_c, Gdk.KEY_C) and stop.word is not None:
                self._copy(self._shown_word(stop))
                return True
            return False
        if state & Gdk.ModifierType.ALT_MASK:
            return False
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            stop.press(stop)
        elif (key == Gdk.KEY_Menu
              or (key == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK)):
            if stop.menu is not None:
                stop.menu(stop)
        elif key in (Gdk.KEY_Left, Gdk.KEY_Right):
            self._step(1 if (key == Gdk.KEY_Right) != self._rtl else -1)
        elif key in (Gdk.KEY_Up, Gdk.KEY_Down):
            self._step_line(1 if key == Gdk.KEY_Down else -1)
        else:
            return False
        return True

    def _go_to_stop(self, stop):
        self._set_stop(stop)
        stop.grab_focus()

    def _step(self, way):
        i = self._stops.index(self._stop) + way
        while 0 <= i < len(self._stops):
            if self._stops[i].get_visible():
                self._go_to_stop(self._stops[i])
                return
            i += way

    def _step_line(self, way):
        """The nearest word of the line above or below."""
        shown = [s for s in self._stops if s.get_visible()]
        here = self._flow.line_top(self._stop)
        tops = sorted({self._flow.line_top(s) for s in shown})
        i = tops.index(here) + way
        if not 0 <= i < len(tops):
            return

        def middle(stop):
            ok, at = stop.compute_point(
                self._flow, Graphene.Point().init(stop.get_width() / 2, 0))
            return at.x if ok else 0
        x = middle(self._stop)
        self._go_to_stop(min((s for s in shown
                              if self._flow.line_top(s) == tops[i]),
                             key=lambda s: abs(middle(s) - x)))

    # ── the reading place ───────────────────────────────────────────────────

    def _on_scrolled(self, adj):
        """Note the line at the top of the view, to come back to it when the
        words move. GTK clamps the value while they are moving, and that is
        not the reader scrolling."""
        layout = self._flow._layout_cache
        if layout is None or (self._kept is not None
                              and layout is not self._kept_layout):
            return
        found = self._flow.line_at(adj.get_value())
        if found is not None:
            self._kept = (found[0], adj.get_value() - found[1])
            self._kept_layout = layout

    def _on_layout(self):
        """The words have moved: a chip, or a new width. Put the line that
        was at the top back there, unless a scroll is under way."""
        if self._scroll_timer is not None:
            self._kept_layout = self._flow._layout_cache
            return
        if self._kept is None or self._keep_idle:
            return
        self._keep_idle = GLib.idle_add(self._restore_place,
                                        priority=GLib.PRIORITY_HIGH_IDLE)

    def _restore_place(self):
        self._keep_idle = 0
        if self._kept is None:
            return GLib.SOURCE_REMOVE
        child, offset = self._kept
        # The word itself may be one the chip has just hidden.
        while child is not None and self._flow.line_top(child) is None:
            child = child.get_next_sibling()
        self._kept_layout = self._flow._layout_cache
        if child is not None:
            height = self._flow._child_size(child)[1]
            self._scroll.get_vadjustment().set_value(
                self._flow.line_top(child) + min(offset, height))
        return GLib.SOURCE_REMOVE

    def apply_font_size(self, pt):
        """The words and the lines under them are resized by styles.py. The
        flow keeps each cell's size, so it has to be told, and the verse at
        the top of the view is kept there."""
        applied = (pt, styles.script_scale(pt)) if pt else None
        if applied is None or applied == self._applied_font:
            return
        first = self._applied_font is None
        self._applied_font = applied
        if first:
            return
        verse = self._scroll_verse if self._scroll_timer else self._top_verse()
        self._flow.invalidate_sizes()
        self._scroll_to_verse(verse)

    def _top_verse(self):
        """The verse whose line is at the top of the view."""
        top = self._scroll.get_vadjustment().get_value() + 24
        shown = None
        for verse, anchor in self._verse_anchors.items():
            line_y = self._flow.line_top(anchor)
            if shown is None or (line_y is not None and line_y <= top + 4):
                shown = verse
        return shown

    def select_verse(self, verse):
        """Verse broadcast from the partner pane — scroll, don't re-render."""
        self._mark_verse(verse)
        self._scroll_to_verse(verse)

    def _cancel_scroll(self):
        self._scroll_gen = getattr(self, '_scroll_gen', 0) + 1
        if self._scroll_idle:
            GLib.source_remove(self._scroll_idle)
            self._scroll_idle = 0
        if self._scroll_timer is not None:
            GLib.source_remove(self._scroll_timer)
            self._scroll_timer = None

    def _scroll_to_verse(self, verse):
        """Scroll so `verse` sits near the top. The flow's height lands a
        layout pass (or several) after the last cell append, so a scroll
        issued right after building would clamp against a stale, too-small
        adjustment upper — poll until the upper stabilizes and can reach the
        anchor, then set the value once. (Fixed delays lose this race; a
        newer scroll/render supersedes any pending poll via the gen.)"""
        self._scroll_idle = 0
        if not verse:
            return GLib.SOURCE_REMOVE   # nothing to anchor to — don't spin the poll for 4 s
        self._cancel_scroll()
        self._scroll_verse = verse
        gen = self._scroll_gen
        state = {'last_upper': -1.0, 'ticks': 0, 'on_target': 0}

        def attempt():
            if gen != self._scroll_gen:
                return GLib.SOURCE_REMOVE
            adj = self._scroll.get_vadjustment()
            upper = adj.get_upper()
            state['ticks'] += 1
            if state['ticks'] > 80:
                self._scroll_timer = None
                return GLib.SOURCE_REMOVE       # give up quietly
            anchor = self._verse_anchors.get(verse)
            if anchor is None:
                # The chunked build may not have reached this verse yet —
                # keep polling until it appears (or the tick budget ends,
                # which also covers a verse number beyond the chapter).
                state['on_target'] = 0
                return GLib.SOURCE_CONTINUE
            # Anchor to the TOP OF THE LINE holding the verse number: the
            # number sits level with the words, below its line's top, and
            # a scroll anchored to the label itself clips the verse's own
            # words (verse 1 ended up "slightly scrolled down" at startup).
            line_y = self._flow.line_top(anchor)
            quiet = line_y is not None and upper == state['last_upper'] \
                and upper >= line_y
            state['last_upper'] = upper
            if not quiet:
                state['on_target'] = 0
                return GLib.SOURCE_CONTINUE
            # Headroom above the verse, clamped to the (now real) range.
            # Verse 1 is the top, with a psalm's title above it.
            target = 0.0 if verse == 1 else max(
                0.0, min(line_y - 24, upper - adj.get_page_size()))
            if abs(adj.get_value() - target) <= 4:
                # Done only after the value HOLDS across two quiet ticks — a
                # pending relayout (e.g. a just-toggled line chip) can clamp
                # a freshly set value back to 0 after this poll would
                # otherwise have exited.
                state['on_target'] += 1
                if state['on_target'] >= 2:
                    self._scroll_timer = None
                    return GLib.SOURCE_REMOVE
                return GLib.SOURCE_CONTINUE
            state['on_target'] = 0
            adj.set_value(target)
            return GLib.SOURCE_CONTINUE

        self._scroll_timer = GLib.timeout_add(50, attempt)
        return GLib.SOURCE_REMOVE
