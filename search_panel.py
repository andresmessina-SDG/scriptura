import json
import logging
import os
import re
import threading
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, GLib, Pango
import a11y
from a11y import set_accessible_label
from gtk_utils import clear_children, DelayedSpinner
import module_labels
import module_search
import sword_bridge
import ebible_bridge
import lemma_index
import paths
import search_controller
import search_query
from empty_state import compact_empty_state
from i18n import _, ngettext, book_label, C_, N_, alphabetical

_log = logging.getLogger('scriptura.search')

_HISTORY_FILE = paths.search_history_path()
# Searches run on worker threads, so overlapping searches (fast typing) can
# call _save_history concurrently. Serialize the read-modify-write so they
# can't race on the shared tmp file or drop each other's entries.
_HISTORY_LOCK = threading.Lock()
_HISTORY_MAX = 10


def _load_history():
    try:
        with open(_HISTORY_FILE, encoding='utf-8') as f:
            data = json.load(f)
        # Defensive: file could have been hand-edited to a non-list (dict, scalar).
        if not isinstance(data, list):
            return []
        # Filter out entries missing the required keys.
        return [e for e in data
                if isinstance(e, dict) and 'query' in e and 'module' in e]
    except (OSError, ValueError):
        return []


def _write_history(history):
    # Atomic write (tmp + fsync + os.replace), matching the other state
    # stores — a killed write can't leave a truncated/malformed file.
    tmp = _HISTORY_FILE + '.tmp'
    try:
        os.makedirs(os.path.dirname(_HISTORY_FILE) or '.', exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(history, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _HISTORY_FILE)
    except OSError:
        _log.exception('search history not saved')
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _save_history(query, module):
    with _HISTORY_LOCK:
        history = _load_history()
        entry = {'query': query, 'module': module}
        history = [e for e in history if e != entry]  # remove duplicate
        history.insert(0, entry)
        _write_history(history[:_HISTORY_MAX])


def _delete_history(entry):
    with _HISTORY_LOCK:
        _write_history([e for e in _load_history() if e != entry])


def _clear_history():
    with _HISTORY_LOCK:
        _write_history([])

SECTIONS = [
    (N_('Pentateuch'),       ['Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy']),
    (N_('History'),          ['Joshua', 'Judges', 'Ruth', '1 Samuel', '2 Samuel', '1 Kings',
                          '2 Kings', '1 Chronicles', '2 Chronicles', 'Ezra', 'Nehemiah', 'Esther']),
    (N_('Wisdom & Poetry'),  ['Job', 'Psalms', 'Proverbs', 'Ecclesiastes', 'Song of Solomon']),
    (N_('Major Prophets'),   ['Isaiah', 'Jeremiah', 'Lamentations', 'Ezekiel', 'Daniel']),
    (N_('Minor Prophets'),   ['Hosea', 'Joel', 'Amos', 'Obadiah', 'Jonah', 'Micah',
                          'Nahum', 'Habakkuk', 'Zephaniah', 'Haggai', 'Zechariah', 'Malachi']),
    (N_('Gospels & Acts'),   ['Matthew', 'Mark', 'Luke', 'John', 'Acts']),
    (N_('Pauline Epistles'), ['Romans', '1 Corinthians', '2 Corinthians', 'Galatians',
                          'Ephesians', 'Philippians', 'Colossians', '1 Thessalonians',
                          '2 Thessalonians', '1 Timothy', '2 Timothy', 'Titus', 'Philemon']),
    (N_('General Epistles'), ['Hebrews', 'James', '1 Peter', '2 Peter', '1 John',
                          '2 John', '3 John', 'Jude', 'Revelation']),
    # Last and only when it has hits: most Bibles carry none of it.
    (N_('Deuterocanon'),     sword_bridge.DEUTEROCANON),
]

_BOOK_TO_SECTION = {book: sec for sec, books in SECTIONS for book in books}
_SECTION_BOOK_SETS = {sec: frozenset(books) for sec, books in SECTIONS}


def _excerpt(text, spans):
    """Two lines' worth of `text` as markup, the words at `spans` in bold.
    It opens near the first of them when that would else fall past the end
    of the second line."""
    start = 0
    if spans and spans[0][1] > 70:
        start = text.rfind(' ', 0, max(0, spans[0][0] - 30)) + 1
    end = min(len(text), start + 200)
    out = ['…'] if start else []
    at = start
    for a, b in spans:
        if b > end:
            break
        out += [GLib.markup_escape_text(text[at:a]), '<b>',
                GLib.markup_escape_text(text[a:b]), '</b>']
        at = b
    out.append(GLib.markup_escape_text(text[at:end]))
    if end < len(text):
        out.append('…')
    return ''.join(out)


def _own_row_matches(row, needle):
    for field in ('note', 'title', 'idea', 'body'):
        val = row.get(field)
        if val and needle in val.casefold():
            return True
    series = row.get('series')
    if isinstance(series, dict):
        name = series.get('name')
        if name and needle in name.casefold():
            return True
    for tag in row.get('tags') or ():
        if tag and needle in tag.casefold():
            return True
    return False


def _searchable_modules():
    """Modules suitable for full-text search — Bibles and commentaries
    (both are book/chapter/verse-keyed, which FTS5 indexing assumes).
    Excludes devotionals (date-keyed), lexicons / generic books (no verse
    key space), and internal-use morphology modules (browsable via the
    lexicon panel instead)."""
    keep = []
    for name in sword_bridge.module_names():
        if module_labels.is_internal_use(name):
            continue
        t = sword_bridge.module_type(name)
        if t in ('Biblical Texts', 'Commentaries'):
            keep.append(name)
    # eBible translations are verse-keyed too, and searchable per-pane;
    # include them here so the window search picker matches.
    keep += ebible_bridge.module_names()
    # Bibles, then commentaries, each by the name the list shows: a module's
    # internal name put Adam Clarke after the Catena.
    return sorted(keep, key=lambda n: (
        sword_bridge.module_type(n) == 'Commentaries',
        alphabetical(module_labels.display_name(n))))

class SearchPanel(Gtk.Box):
    def __init__(self, on_result_clicked, on_close, on_open_entry=None,
                 on_open_sermon=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_result_clicked = on_result_clicked
        self._on_close = on_close
        #: Opens one journal entry in the Annotations window. None simply
        #: leaves the journal out of the results.
        self._on_open_entry = on_open_entry
        self._on_open_sermon = on_open_sermon
        self._results = []
        self._query = ''         # what the results shown answer
        #: The reader's own matches for the current query, kept apart from
        #: `_results` so F3 keeps stepping through scripture alone — a
        #: verse-less journal entry has nowhere to step to.
        self._own = []
        # Rate limiter for the indexing progress announcements (66 books).
        self._progress = a11y.ProgressAnnouncer()
        self._filter_book = None
        self._expanded_section = None
        self._populate_gen = 0
        self._populate_idle = 0
        self._history_idle = 0
        self._search_gen = 0
        self._keys = []
        self._counts_for = None
        self._cached_sec_counts = {}
        self._cached_book_counts = {}
        # Shared search execution (dispatch + threading + stale-result
        # guarding + the 'all Bibles' union) lives in search_controller.
        self._runner = search_controller.SearchRunner()
        # F3 / Shift+F3 step-through pointer into `_results`. Reset to -1
        # whenever a fresh search starts so the first F3 lands on result 0.
        self._current_idx = -1

        # No size request: width is governed by the OverlaySplitView's
        # min/max sidebar width (window.py) so ultra-narrow windows can
        # shrink the panel instead of overflowing.
        self.set_vexpand(True)
        self.add_css_class('search-panel')
        # Clip children to the panel's rounded left corners — without this, a
        # result/recent card's square corner bleeds past the 20px bottom-left arc.
        self.set_overflow(Gtk.Overflow.HIDDEN)

        self._build_ui()
        self.connect('unrealize', self._on_unrealize)

    def _on_unrealize(self, _w):
        self._search_gen += 1
        self._runner.cancel()
        self._delayed_spinner.stop()
        self._populate_gen += 1
        self._cancel_populate_idle()
        self._cancel_history_idle()

    def _cancel_populate_idle(self):
        if self._populate_idle:
            GLib.source_remove(self._populate_idle)
            self._populate_idle = 0

    def _cancel_history_idle(self):
        if self._history_idle:
            GLib.source_remove(self._history_idle)
            self._history_idle = 0

    def _build_ui(self):
        # ── Header — matches the app menu (title-4, no rule) so the two side
        # panels read as a set; grouped by whitespace, not separators. ─────────
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.set_margin_start(14)
        header.set_margin_end(8)
        header.set_margin_top(10)
        header.set_margin_bottom(8)

        # Heading, not an action: a noun in Spanish (Búsqueda), where the
        # button that opens this panel is a verb (Buscar).
        title = Gtk.Label(label=C_('panel heading', 'Search'),
                          xalign=0, hexpand=True)
        title.add_css_class('title-4')
        header.append(title)

        close_btn = Gtk.Button(icon_name='scriptura-window-close-symbolic')
        close_btn.add_css_class('flat')
        close_btn.set_tooltip_text(_('Close search (Esc)'))
        set_accessible_label(close_btn, _('Close search'))
        close_btn.connect('clicked', lambda _: self._on_close())
        header.append(close_btn)

        self.append(header)

        # ── Module + query ────────────────────────────────────────────────────
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        controls.set_margin_start(12)
        controls.set_margin_end(12)
        controls.set_margin_top(8)
        controls.set_margin_bottom(6)

        self._keys, labels = self._module_choices()
        self._module_drop = Gtk.DropDown(
            model=Gtk.StringList.new(labels), hexpand=True)
        self._module_drop.set_tooltip_text(
            _('Search one module, or “All Bibles” for every translation at once'))
        controls.append(self._module_drop)

        entry_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        # SearchEntry gives the leading magnifier + a clear-✕ for free. Enter
        # runs the search (we deliberately do NOT search-as-you-type — it
        # indexes); clearing the field returns to the recent-searches view.
        self._entry = Gtk.SearchEntry(hexpand=True, placeholder_text=_('Search…'))
        self._entry.set_tooltip_text(_(
            'Phrase: "living water" · either: bread OR wine · '
            'exclude: faith -works · prefix: baptiz* · '
            'the word underneath: strong:G26'))
        self._entry.connect('activate', self._on_search)
        self._entry.connect('search-changed', self._on_entry_changed)
        entry_row.append(self._entry)
        self._case_btn = Gtk.ToggleButton(label='Aa')
        self._case_btn.set_tooltip_text(_('Match case'))
        set_accessible_label(self._case_btn, _('Match case'))
        self._case_btn.add_css_class('flat')
        self._case_btn.connect('toggled', self._on_case_toggled)
        entry_row.append(self._case_btn)
        controls.append(entry_row)

        self.append(controls)

        # ── Count + spinner ───────────────────────────────────────────────────
        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status_row.set_margin_start(12)
        status_row.set_margin_end(12)
        status_row.set_margin_bottom(4)

        self._count_label = Gtk.Label(label='', xalign=0, hexpand=True)
        self._count_label.add_css_class('dim-label')
        a11y.set_role(self._count_label, Gtk.AccessibleRole.STATUS)
        status_row.append(self._count_label)

        self._clear_history_btn = Gtk.Button(label=_('Clear'))
        self._clear_history_btn.add_css_class('flat')
        self._clear_history_btn.set_tooltip_text(_('Clear search history'))
        self._clear_history_btn.set_visible(False)
        self._clear_history_btn.connect('clicked', self._on_clear_history)
        status_row.append(self._clear_history_btn)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        self._delayed_spinner = DelayedSpinner(self._spinner)
        status_row.append(self._spinner)

        self.append(status_row)

        # ── The word a search is about ───────────────────────────────────────
        # Only an original-language query fills this. A concordance that
        # printed a reference list without naming the word it gathered
        # would leave the reader unable to check it against the lexicon.
        self._word_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._word_box.set_margin_start(12)
        self._word_box.set_margin_end(12)
        self._word_box.set_margin_bottom(8)
        self._word_box.set_visible(False)
        a11y.set_role(self._word_box, Gtk.AccessibleRole.STATUS)
        self.append(self._word_box)

        # ── Chart area (scrollable, capped height) ────────────────────────────
        self._chart_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self._chart_box.set_margin_start(8)
        self._chart_box.set_margin_end(8)
        self._chart_box.set_margin_top(4)
        self._chart_box.set_margin_bottom(4)

        # Hidden whenever there are no results (recent/empty view) — a chart is
        # meaningless without a search, and leaving it laid out opened a dead
        # band above the recent list. _rebuild_chart caps it at the height of
        # the sections alone, so it only scrolls once one is opened into its
        # books.
        self._chart_scroll = Gtk.ScrolledWindow()
        self._chart_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._chart_scroll.set_propagate_natural_height(True)
        self._chart_scroll.set_visible(False)
        self._chart_scroll.set_child(self._chart_box)
        self.append(self._chart_scroll)

        # ── Results list ──────────────────────────────────────────────────────
        self._results_scroll = Gtk.ScrolledWindow(vexpand=True)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.set_margin_start(12)
        outer.set_margin_end(12)
        outer.set_margin_top(8)
        outer.set_margin_bottom(8)

        self._results_list = Gtk.ListBox()
        self._results_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._results_list.add_css_class('boxed-list')
        self._results_list.connect('row-activated', self._on_row_activated)
        set_accessible_label(self._results_list, _('Search results'))
        outer.append(self._results_list)

        self._results_scroll.set_child(outer)
        self.append(self._results_scroll)

        # Tie the controls to what they act on, and the count to the field it
        # reports for, so AT can explain the panel instead of listing widgets.
        a11y.described_by(self._entry, self._count_label)
        a11y.controls(self._entry, self._results_list)
        a11y.controls(self._module_drop, self._results_list)
        set_accessible_label(self._module_drop, _('Module to search'))
        set_accessible_label(self._chart_box, _('Results by section'))
        a11y.controls(self._chart_box, self._results_list)

    # ── Public ────────────────────────────────────────────────────────────────

    def prepare_for_show(self, module_name):
        self.set_module(module_name)
        if not self._results:
            self._show_history()

    def run_query(self, query):
        """Put `query` in the field and run it — the app's own route in,
        used when a surface hands search a query the reader did not type.
        The text is set rather than hidden so the reader can see, edit and
        learn it."""
        self._entry.set_text(query)
        self._on_search()

    def _module_choices(self):
        """Return (keys, labels) in a single scan of searchable modules."""
        mods = _searchable_modules()
        keys = [search_controller.ALL_BIBLES] + mods
        labels = [_('All Bibles')] + [module_labels.display_name(n) for n in mods]
        return keys, labels

    def _module_keys(self):
        """Picker keys: the 'All Bibles' sentinel first, then every searchable
        module."""
        return [search_controller.ALL_BIBLES] + _searchable_modules()

    def _module_labels(self):
        return [_('All Bibles')] + [module_labels.display_name(n)
                                    for n in _searchable_modules()]

    def set_module(self, module_name):
        self._keys, labels = self._module_choices()
        self._module_drop.set_model(Gtk.StringList.new(labels))
        if module_name in self._keys:
            self._module_drop.set_selected(self._keys.index(module_name))

    # ── Search ────────────────────────────────────────────────────────────────

    def _on_indexing_start(self, gen=None):
        GLib.idle_add(self._update_indexing_status, gen,
                      _('Building search index…'), True)

    def _on_indexing_progress(self, book_idx, total, book_name, gen=None):
        GLib.idle_add(self._update_indexing_status, gen,
                      _('Building search index… {book} ({idx}/{total})').format(
                          book=book_label(book_name), idx=book_idx, total=total),
                      True)

    def _on_indexing_done(self, gen=None):
        GLib.idle_add(self._update_indexing_status, gen, "", False)

    def _update_indexing_status(self, gen, text, show_spinner):
        if gen is not None and gen != self._search_gen:
            return GLib.SOURCE_REMOVE
        self._count_label.set_text(text)
        # Rate-limited: indexing restates itself once per book (66 of them),
        # and a screen reader would read every one.
        self._progress.progress(self._count_label, text)
        if show_spinner:
            self._spinner.set_visible(True)
            self._spinner.start()
        else:
            self._spinner.stop()
            self._spinner.set_visible(False)
        return GLib.SOURCE_REMOVE

    def _current_module(self):
        idx = self._module_drop.get_selected()
        return self._keys[idx] if self._keys and idx < len(self._keys) else None

    def _reset_to_history(self):
        self._search_gen += 1
        self._runner.cancel()
        self._delayed_spinner.stop()
        self._cancel_history_idle()
        self._results = []
        self._own = []
        self._counts_for = None
        self._current_idx = -1
        self._filter_book = None
        self._expanded_section = None
        self._clear_chart()
        self._clear_word_header()
        self._show_history()

    def _on_search(self, *_a):
        query = self._entry.get_text().strip()
        if not query:
            # Empty query returns to the recent-searches view.
            self._reset_to_history()
            return
        module = self._current_module()
        if not module:
            return

        self._cancel_history_idle()
        self._search_gen += 1
        gen = self._search_gen
        self._results = []
        self._own = []
        self._counts_for = None
        self._current_idx = -1
        self._filter_book = None
        self._expanded_section = None
        self._clear_chart()
        self._chart_scroll.set_visible(False)
        self._clear_results()
        self._clear_history_btn.set_visible(False)
        a11y.status(self._count_label, _('Searching…'))
        self._progress.reset()
        # Threshold-gated: an already-indexed FTS query returns fast and
        # never flashes a spinner. The indexing path keeps its immediate
        # spinner + staged text (_update_indexing_status) — genuinely slow
        # work should announce itself at once.
        self._delayed_spinner.start()

        case = self._case_btn.get_active()
        filters, _rest = search_query.split_filters(query)
        self._clear_word_header()
        # The word behind the query is read on the worker thread with the
        # search itself — it costs a table scan, and the panel is the one
        # surface that must never stall the main loop while a reader types.
        # Only the run whose results are accepted is ever read back, so the
        # generation guard covers this too.
        found = {}
        is_current = lambda g=gen: self._search_gen == g
        on_start = lambda g=gen: self._on_indexing_start(g)
        on_prog = lambda i, n, b, g=gen: self._on_indexing_progress(i, n, b, g)
        on_done = lambda g=gen: self._on_indexing_done(g)

        def _search():
            if filters:
                found['senses'] = lemma_index.senses(filters)
            if module == search_controller.ALL_BIBLES:
                return search_controller.search_all_bibles(
                    query, case,
                    on_indexing_start=on_start,
                    on_indexing_progress=on_prog,
                    on_indexing_done=on_done,
                    is_current=is_current)
            return search_controller.search_backend(
                module, query, case,
                on_indexing_start=on_start,
                on_indexing_progress=on_prog,
                on_indexing_done=on_done,
                is_current=is_current)

        self._runner.run(_search, lambda rows, truncated:
                         self._on_search_done(rows, truncated, query, module,
                                              filters, found.get('senses')))

    def _on_case_toggled(self, _btn):
        # Re-run the current query so the result list reflects the new
        # case mode without the user having to hit Enter again.
        if self._entry.get_text().strip():
            self._on_search()

    def _on_search_done(self, results, truncated, query, module,
                        filters=(), senses=None):
        # Stale results were already dropped by the runner's generation guard.
        self._delayed_spinner.stop()
        _save_history(query, module)
        if filters:
            self._show_word_header(senses or [], filters)

        self._query = query
        self._results = results
        self._current_idx = -1
        total = len(results)
        # The search is over: its result outranks any pending index throttle.
        self._progress.reset()
        if truncated:
            a11y.status(
                self._count_label,
                _('Showing first {n} results — try a more specific search.')
                .format(n=module_search.MAX_SEARCH_RESULTS))
        else:
            a11y.status(self._count_label, ngettext(
                '{n} verse found', '{n} verses found', total).format(n=total))

        self._own = self._own_matches(query)
        self._rebuild_chart()
        self._chart_scroll.set_visible(bool(self._results))
        self._populate_results(self._results)
        if not self._results and not self._own and not truncated:
            if filters and not lemma_index.is_available():
                # Nothing installed is not the same answer as nothing found,
                # and only one of the two is the reader's to fix.
                self._results_list.append(self._make_empty_row(
                    _('No interlinear installed'),
                    _('Searching by Greek or Hebrew word needs the '
                      'interlinear data. Install it from the Module '
                      'Manager.')))
            else:
                self._results_list.append(self._make_empty_row(
                    _('No matches'),
                    _('Try a different word or phrase, or pick another module.')))

    # ── The word a search is about ───────────────────────────────────────────

    # How many senses the header spells out before it stops. A spelling
    # shared by more than a handful of words is a sign the reader wants a
    # Strong's number, not a longer list.
    _SENSE_CAP = 4

    def _clear_word_header(self):
        clear_children(self._word_box)
        self._word_box.set_visible(False)

    def _show_word_header(self, senses, filters):
        """Name the Greek or Hebrew word the results were gathered by.

        One sense is a header. Several mean the query gathered more than
        one word, and what to say about that depends on what was asked.

        A LEMMA search really did gather one spelling covering several
        words — חֶסֶד is kindness, its homonym shame, and a man's name —
        so each is offered as a button narrowing to its Strong's number.
        Picking one silently is the trap the genealogy charts refuse for a
        name that covers several people.

        A MORPHOLOGY search gathered a form class, not a spelling.
        `morph:V-AAM` is 145 different words, which share no spelling at
        all, and narrowing to one Strong's number would throw away the
        question the reader asked. So it gets a count and no buttons.
        """
        self._clear_word_header()
        if not senses:
            return
        self._word_box.set_visible(True)
        if len(senses) == 1:
            self._word_box.append(self._sense_line(senses[0]))
            return
        by_spelling = any(f.field == 'lemma' and not f.negate
                          for f in filters)
        note = Gtk.Label(
            label=(ngettext('{n} word shares this spelling',
                            '{n} words share this spelling', len(senses))
                   if by_spelling else
                   ngettext('{n} word matches', '{n} words match',
                            len(senses))).format(n=len(senses)),
            xalign=0, wrap=True)
        note.add_css_class('dim-label')
        self._word_box.append(note)
        if not by_spelling:
            return
        for sense in senses[:self._SENSE_CAP]:
            btn = Gtk.Button()
            btn.add_css_class('flat')
            btn.set_child(self._sense_line(sense, count=True))
            btn.set_tooltip_text(
                _('Search only {strongs}').format(strongs=sense.strongs))
            btn.connect('clicked', self._on_sense_clicked, sense.strongs)
            self._word_box.append(btn)
        if len(senses) > self._SENSE_CAP:
            more = Gtk.Label(
                label=_('and {n} more').format(
                    n=len(senses) - self._SENSE_CAP),
                xalign=0)
            more.add_css_class('dim-label')
            self._word_box.append(more)

    def _sense_line(self, sense, count=False):
        """One word, set the way the interlinear sets it: the original in a
        face that can draw it, the transliteration and gloss beneath."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        if sense.lemma:
            word = Gtk.Label(label=sense.lemma, xalign=0)
            # Greek and Hebrew need different faces; the Strong's letter is
            # the only thing here that says which, and it is reliable.
            word.add_css_class('interlinear-word-heb'
                               if sense.strongs.upper().startswith('H')
                               else 'interlinear-word')
            box.append(word)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                       valign=Gtk.Align.CENTER, hexpand=True)
        if sense.gloss:
            gloss = Gtk.Label(label=sense.gloss, xalign=0, wrap=True)
            gloss.add_css_class('interlinear-gloss')
            side.append(gloss)
        trail = ' · '.join(p for p in (
            sense.translit,
            sense.strongs,
            ngettext('{n} occurrence', '{n} occurrences',
                     sense.occurrences).format(n=sense.occurrences)
            if count else '',
        ) if p)
        if trail:
            sub = Gtk.Label(label=trail, xalign=0)
            sub.add_css_class('interlinear-translit')
            side.append(sub)
        box.append(side)
        return box

    def _on_sense_clicked(self, _btn, strongs):
        """Narrow a lemma search to one of the words that share the
        spelling. Replaces the query outright rather than appending, so the
        entry always shows exactly what produced the list below it."""
        self._entry.set_text(f'strong:{strongs}')
        self._on_search()

    def _make_empty_row(self, title, description):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        # Shared compact empty state (see empty_state.py) — keeps the search,
        # journal, and tag-list empties visually identical.
        body = compact_empty_state('scriptura-system-search-symbolic', title, description)
        row.set_child(body)
        return row

    def _on_entry_changed(self, entry):
        # Emptying the field (typically via the clear-✕) returns to recents.
        # Typing does NOT auto-search — indexing is too costly; Enter searches.
        if not entry.get_text().strip():
            self._reset_to_history()

    def _show_history(self):
        self._chart_scroll.set_visible(False)
        history = _load_history()
        if not history:
            self._count_label.set_text('')
            self._clear_history_btn.set_visible(False)
            self._clear_results()
            self._results_list.append(self._make_empty_row(
                _('Search this module'),
                _("Type a word or phrase above. The chart shows where matches "
                  "cluster across the Bible.")))
            return
        self._count_label.set_text(_('Recent searches'))
        self._clear_history_btn.set_visible(True)
        self._clear_results()
        for entry in history:
            row = Gtk.ListBoxRow()
            row._history = entry

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_margin_start(10)
            box.set_margin_end(6)
            box.set_margin_top(8)
            box.set_margin_bottom(8)

            icon = Gtk.Image.new_from_icon_name('scriptura-document-open-recent-symbolic')
            icon.add_css_class('dim-label')
            box.append(icon)

            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
            query_lbl = Gtk.Label(label=entry['query'], xalign=0)
            query_lbl.add_css_class('result-ref')
            mod_name = (_('All Bibles')
                        if entry['module'] == search_controller.ALL_BIBLES
                        else module_labels.display_name(entry['module']))
            mod_lbl = Gtk.Label(label=mod_name, xalign=0)
            mod_lbl.add_css_class('dim-label')
            text_box.append(query_lbl)
            text_box.append(mod_lbl)
            box.append(text_box)

            del_btn = Gtk.Button(icon_name='scriptura-window-close-symbolic')
            del_btn.add_css_class('flat')
            del_btn.add_css_class('circular')
            del_btn.set_valign(Gtk.Align.CENTER)
            del_btn.set_tooltip_text(_('Remove from history'))
            set_accessible_label(del_btn, _('Remove from history'))
            del_btn.connect('clicked', self._on_delete_history_entry, entry)
            box.append(del_btn)

            row.set_child(box)
            self._results_list.append(row)

    def _schedule_history_refresh(self):
        self._cancel_history_idle()
        self._history_idle = GLib.idle_add(self._refresh_history_idle)

    def _refresh_history_idle(self):
        self._history_idle = 0
        if not self._entry.get_text().strip():
            self._show_history()
        return GLib.SOURCE_REMOVE

    def _on_delete_history_entry(self, _btn, entry):
        _delete_history(entry)
        # Rebuild after the click event finishes — we're removing the row
        # that owns the button being clicked.
        self._schedule_history_refresh()

    def _on_clear_history(self, _btn):
        _clear_history()
        self._schedule_history_refresh()

    # ── Chart ─────────────────────────────────────────────────────────────────

    def _ensure_counts(self):
        if self._counts_for is self._results:
            return
        sec_counts = {sec: 0 for sec, _ in SECTIONS}
        book_counts: dict[str, int] = {}
        for book, *_rest in self._results:
            book_counts[book] = book_counts.get(book, 0) + 1
            sec = _BOOK_TO_SECTION.get(book)
            if sec:
                sec_counts[sec] += 1
        self._cached_sec_counts = sec_counts
        self._cached_book_counts = book_counts
        self._counts_for = self._results

    def _section_counts(self):
        self._ensure_counts()
        return self._cached_sec_counts

    def _book_counts(self, books):
        self._ensure_counts()
        return {b: self._cached_book_counts.get(b, 0) for b in books}

    def _clear_chart(self):
        clear_children(self._chart_box)

    def _rebuild_chart(self):
        self._clear_chart()
        sec_counts = self._section_counts()
        max_val = max(sec_counts.values(), default=1) or 1

        for sec_name, sec_books in SECTIONS:
            count = sec_counts.get(sec_name, 0)
            if not count and sec_books is sword_bridge.DEUTEROCANON:
                continue
            expanded = (sec_name == self._expanded_section)
            btn = self._bar_button(_(sec_name), count, max_val, sub=False, active=expanded)
            btn.connect('clicked', self._on_section_clicked, sec_name, sec_books)
            self._chart_box.append(btn)

            if expanded:
                sub_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                sub_box.set_margin_start(16)
                book_counts = self._book_counts(sec_books)
                sub_max = max(book_counts.values(), default=1) or 1
                for book in sec_books:
                    bc = book_counts[book]
                    if bc == 0:
                        continue
                    # `book_label`, not the bare name: the section above it is
                    # translated, so an untranslated book under it read
                    # "Isaiah / Jeremiah / Ezekiel" indented beneath
                    # «Великие пророки», with «Исаия 1:2» in the results below.
                    # The English name stays the key — it is what the click
                    # handler filters on — and is translated only here, where
                    # it is shown.
                    bb = self._bar_button(book_label(book), bc, sub_max, sub=True,
                                          active=(book == self._filter_book))
                    bb.connect('clicked', self._on_book_clicked, book)
                    sub_box.append(bb)
                self._chart_box.append(sub_box)

        if self._expanded_section is None:
            self._chart_scroll.set_max_content_height(
                self._chart_box.measure(Gtk.Orientation.VERTICAL, -1)[1])

    def _bar_button(self, label_text, count, max_val, sub=False, active=False):
        btn = Gtk.Button()
        btn.add_css_class('flat')
        btn.add_css_class('chart-bar')

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_margin_start(4)
        row.set_margin_end(4)
        row.set_margin_top(1)
        row.set_margin_bottom(1)

        lbl = Gtk.Label(label=label_text, xalign=0)
        lbl.set_size_request(130 if not sub else 110, -1)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        if active:
            lbl.add_css_class('bar-label-active')
        row.append(lbl)

        bar_container = Gtk.Box(hexpand=True, valign=Gtk.Align.CENTER)
        if count > 0:
            bar = Gtk.Box()
            bar.add_css_class('bar-fill' if not sub else 'bar-fill-sub')
            bar.set_size_request(max(4, int(110 * count / max_val)), 10)
            bar_container.append(bar)
        row.append(bar_container)

        count_lbl = Gtk.Label(label=str(count) if count else '—', xalign=1)
        count_lbl.add_css_class('dim-label')
        count_lbl.set_size_request(28, -1)
        row.append(count_lbl)

        btn.set_child(row)
        return btn

    def _on_section_clicked(self, _btn, sec_name, sec_books):
        if self._expanded_section == sec_name:
            self._expanded_section = None
            self._filter_book = None
        else:
            self._expanded_section = sec_name
            self._filter_book = None
        self._rebuild_chart()
        self._populate_results(self._filtered_results())

    def _on_book_clicked(self, _btn, book):
        self._filter_book = None if self._filter_book == book else book
        self._rebuild_chart()
        self._populate_results(self._filtered_results())

    def _filtered_results(self):
        if self._filter_book:
            return [r for r in self._results if r[0] == self._filter_book]
        if self._expanded_section:
            sec_books = _SECTION_BOOK_SETS.get(self._expanded_section, ())
            return [r for r in self._results if r[0] in sec_books]
        return self._results

    # ── The reader's own words ───────────────────────────────────────────────
    #
    # §6.6: a plain in-memory substring pass over a list that is already
    # loaded. No FTS index work, and deliberately none — the deuterocanon
    # index problem stays well clear of this, and a reader's own notes are
    # counted in hundreds, not in hundreds of thousands.

    #: Enough to answer "where did I write that", not enough to bury the
    #: scripture results underneath it.
    _OWN_CAP = 30

    def _own_matches(self, query):
        """The marks, entries and sermons whose words contain `query`.

        The TEXT half of the query only. A reader's own prose has no Greek
        under it, so `strong:G26` matches none of it and the literal
        string "strong:g26 charity" matches nothing at all — while the
        word they actually typed, charity, is sitting in a sermon."""
        q = search_query.split_filters(query)[1].strip().casefold()
        if not q:
            return []
        # Imported here rather than at module level: this is the only path
        # that needs it, and search must not pull a window module in on the
        # way to its first scripture result.
        import annotations_window
        out = []
        for row in annotations_window._all_entries():
            if _own_row_matches(row, q):
                out.append(row)
                if len(out) >= self._OWN_CAP:
                    break
        return out

    def _make_section_row(self, title):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        label = Gtk.Label(label=title, xalign=0)
        label.add_css_class('dim-label')
        label.add_css_class('caption')
        label.set_margin_start(8)
        label.set_margin_top(10)
        label.set_margin_bottom(2)
        row.set_child(label)
        return row

    def _make_own_row(self, entry):
        kind = entry.get('kind')
        is_entry = kind in ('entry', 'sermon')
        row = Gtk.ListBoxRow()
        if kind == 'sermon':
            row._sermon_id = entry['id']
            head = entry.get('title') or _('Untitled sermon')
            # The big idea, where an entry previews its body: it is the one
            # line that says what the manuscript argues.
            idea = entry.get('idea')
            if idea:
                snippet = idea
            else:
                import journal_markup
                snippet = journal_markup.preview(entry.get('body') or '')
        elif is_entry:
            row._entry_id = entry['id']
            head = entry.get('title') or _('Untitled entry')
            # Joined and stripped of its notation: a two-line cap counts
            # SOFT wraps, so a paragraphed entry drew every paragraph and
            # one result filled the panel. Same call the list row makes.
            import journal_markup
            snippet = journal_markup.preview(entry.get('body') or '')
        else:
            row._nav = (entry['book'], entry['chapter'],
                        entry.get('app_verse') or 1)
            head = (f'{book_label(entry["book"])} {entry["chapter"]}'
                    if entry.get('is_chapter_note') else
                    f'{book_label(entry["book"])} {entry["chapter"]}'
                    f':{entry["app_verse"]}')
            snippet = ' '.join((entry.get('note') or '').split())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        ref = Gtk.Label(label=head, xalign=0)
        ref.set_ellipsize(Pango.EllipsizeMode.END)
        ref.add_css_class('result-ref')
        box.append(ref)
        if snippet:
            own = search_query.split_filters(self._query)[1].strip()
            found = re.finditer(re.escape(own), snippet,
                                re.IGNORECASE) if own else ()
            body = Gtk.Label(
                label=_excerpt(snippet, [m.span() for m in found]),
                use_markup=True, xalign=0, wrap=True)
            body.set_lines(2)
            body.set_ellipsize(Pango.EllipsizeMode.END)
            body.add_css_class('dim-label')
            box.append(body)
        row.set_child(box)
        return row

    def _append_own(self, results):
        """The reader's own matches, above the scripture ones.

        A section per kind, because a note, an entry and a sermon are
        different objects and the window they open into treats them so. A
        section whose door was never wired is not offered at all, rather
        than offering a row that cannot be followed.
        """
        notes = [e for e in self._own if e.get('kind') == 'mark']
        entries = [e for e in self._own if e.get('kind') == 'entry']
        sermons_found = [e for e in self._own if e.get('kind') == 'sermon']
        if self._on_open_entry is None:
            entries = []
        if self._on_open_sermon is None:
            sermons_found = []
        own = notes + entries + sermons_found
        for title, rows in ((_('Your notes'), notes),
                            (_('Your journal'), entries),
                            (_('Your sermons'), sermons_found)):
            if not rows:
                continue
            self._results_list.append(self._make_section_row(title))
            for entry in rows:
                self._results_list.append(self._make_own_row(entry))
        # `results` and not `self._results`: with a book filter on, the
        # scripture half can be empty while the unfiltered search was not,
        # and a "Scripture" heading over nothing is a heading that lies.
        if own and results:
            self._results_list.append(self._make_section_row(_('Scripture')))

    # ── Results ───────────────────────────────────────────────────────────────

    def _clear_results(self):
        self._populate_gen += 1  # cancel any in-progress batch
        self._cancel_populate_idle()
        clear_children(self._results_list)

    def _make_result_row(self, book, ch, v, text):
        row = Gtk.ListBoxRow()
        row._nav = (book, ch, v)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        ref = Gtk.Label(label=f'{book_label(book)} {ch}:{v}', xalign=0)
        ref.add_css_class('result-ref')
        body = Gtk.Label(
            label=_excerpt(text, search_query.match_spans(
                self._query, text, self._case_btn.get_active())),
            use_markup=True, xalign=0, wrap=True)
        body.set_lines(2)
        body.set_ellipsize(Pango.EllipsizeMode.END)
        body.add_css_class('dim-label')
        box.append(ref)
        box.append(body)
        row.set_child(box)
        return row

    # Cap the number of result rows rendered as widgets. The search
    # backend returns up to MAX_SEARCH_RESULTS (5000) which F3
    # step-through can walk; the visible list just bloats GtkListBox and
    # drags later UI interactions. 500 is plenty for visual browsing —
    # users narrow down via the book filter or a more specific query.
    _DISPLAY_CAP = 500

    def _populate_results(self, results):
        self._clear_results()
        self._append_own(results)
        total = len(results)
        if not total:
            return
        gen = self._populate_gen
        pending = results[:self._DISPLAY_CAP]
        display_truncated = total > self._DISPLAY_CAP
        offset = 0

        def add_batch():
            nonlocal offset
            self._populate_idle = 0
            if self._populate_gen != gen:
                return GLib.SOURCE_REMOVE
            end = offset + 100
            for book, ch, v, text in pending[offset:end]:
                self._results_list.append(self._make_result_row(book, ch, v, text))
            offset = end
            if offset < len(pending) and self._populate_gen == gen:
                self._populate_idle = GLib.idle_add(add_batch)
            elif display_truncated and self._populate_gen == gen:
                # Final batch done — append a footer row hinting that
                # the visible list is capped. F3 still steps through the
                # full underlying _results so the user isn't cut off
                # from the truncated portion.
                hint = self._make_empty_row(
                    _('Showing first {cap} of {total}').format(
                        cap=self._DISPLAY_CAP, total=total),
                    _('F3 walks the full list; narrow the query or use a book filter for fewer matches.'))
                self._results_list.append(hint)
            return GLib.SOURCE_REMOVE

        self._populate_idle = GLib.idle_add(add_batch)

    def _on_row_activated(self, _listbox, row):
        if hasattr(row, '_sermon_id'):
            self._on_open_sermon(row._sermon_id)
            self._on_close()
        elif hasattr(row, '_entry_id'):
            self._on_open_entry(row._entry_id)
            self._on_close()
        elif hasattr(row, '_nav'):
            book, ch, v = row._nav
            self._on_result_clicked(book, ch, v)
            self._on_close()
        elif hasattr(row, '_history'):
            entry = row._history
            self.set_module(entry['module'])
            self._entry.set_text(entry['query'])
            self._on_search()

    # ── F3 / Shift+F3 step-through ───────────────────────────────────────
    def step_result(self, prev=False):
        """Move to the next (or previous) result and navigate to it.
        Keeps the panel open so the user can keep stepping. Wraps around
        the result list. Returns True if a navigation happened."""
        if not self._results:
            return False
        n = len(self._results)
        if prev:
            self._current_idx = (
                n - 1 if self._current_idx < 0
                else (self._current_idx - 1) % n)
        else:
            self._current_idx = (self._current_idx + 1) % n
        book, ch, v, _text = self._results[self._current_idx]
        self._on_result_clicked(book, ch, v)
        # Update the count label so the user knows where they are
        a11y.status(
            self._count_label,
            _('Result {i} of {n}').format(i=self._current_idx + 1, n=n))
        return True
