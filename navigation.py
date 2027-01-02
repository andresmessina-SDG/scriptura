"""NavigationController — the passage-navigation funnel extracted from
BibleWindow (STRUCTURAL_ANALYSIS.md T2 / Step 4, part 1).

It owns the single `_go_to` funnel every navigation routes through, the
back/forward history stacks (`_nav_back` / `_nav_fwd`), the current location
(`_current_loc`), the recent-passages popover, and the combined book/chapter
reference popover with its chapter and verse grids.

It holds a back-reference to its window and reads the window's header widgets
(book/chapter dropdowns, the ref/back/forward buttons, the two popovers) and
the two panes through the small proxy properties below, so the method bodies
are the inline originals unchanged. The window keeps thin same-named delegates
(and forwarding `_current_loc` / `_nav_back` / `_nav_fwd` properties) so every
navigation, keyboard, button, bookmark, search, and present-mode call site is
untouched.
"""
import logging

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, Gdk, GLib, Pango
from gtk_utils import clear_children, release_tree
import sword_bridge
import settings
import module_positions
import motion
from a11y import set_accessible_label
from genbook_reader import BookPlace
import window
from i18n import _, book_label

_log = logging.getLogger('scriptura.navigation')


def _focus_selected_row(book_list):
    """Put the focus on the picker's chosen book, once.

    An idle callback runs again for as long as it returns something true,
    and `grab_focus()` returns True when it works. Written as
    `row and row.grab_focus() or False`, it returned True and ran on every
    turn of the main loop for as long as the app stayed open: one core at
    95% from the first time the picker opened."""
    row = book_list.get_selected_row()
    if row is not None:
        row.grab_focus()
    return GLib.SOURCE_REMOVE


class NavigationController:
    _NAV_MAX = 100

    def __init__(self, win):
        self._win = win
        self._nav_back = []
        self._nav_fwd = []
        self._returning = False     # Back or Forward is opening a section
        self._current_loc = ('Genesis', 1)
        self._header_pane = None

    # ── Proxy access to window-owned widgets / panes / Today state ───────────
    @property
    def book_drop(self):
        return self._win.book_drop

    @property
    def chapter_drop(self):
        return self._win.chapter_drop

    @property
    def _ref_btn(self):
        return self._win._ref_btn

    @property
    def _back_btn(self):
        return self._win._back_btn

    @property
    def _fwd_btn(self):
        return self._win._fwd_btn

    @property
    def _ref_pop(self):
        return self._win._ref_pop

    @property
    def _recent_pop(self):
        return self._win._recent_pop

    @property
    def pane1(self):
        return self._win.pane1

    @property
    def pane2(self):
        return self._win.pane2

    @property
    def _today_suppress(self):
        return self._win._today_suppress

    @property
    def _dismiss_today(self):
        return self._win._dismiss_today

    # ── The navigation funnel ────────────────────────────────────────────────
    def _open_panes(self):
        """The panes actually on screen — pane 2 only when it is open."""
        panes = [self.pane1]
        if self.pane2 is not None and self.pane2.get_visible():
            panes.append(self.pane2)
        return panes

    def nav_books(self):
        """The book list navigation offers, for the modules now on screen."""
        return window.nav_books([p.module for p in self._open_panes()],
                                current_book=self._current_loc[0])

    def _sync_nav_books(self):
        """Keep book_drop's model on the list navigation is offering.

        book_drop is the invisible index holder every navigation reads and
        writes, so a model that disagrees with nav_books() puts an index on
        the wrong book or off the end. The list moves for two reasons — a
        pane changed module, or the reader stepped into or out of the
        appendix — so this runs on both."""
        books = self.nav_books()
        model = self.book_drop.get_model()
        if [model.get_string(i) for i in range(model.get_n_items())] == books:
            return
        book = self._current_loc[0]
        self.book_drop.set_model(Gtk.StringList.new(books))
        if book in books:
            self.book_drop.set_selected(books.index(book))

    def _book_module(self, book):
        """A module on screen that can answer for `book`, or None.

        The 66 can always be gone to: a pane whose Bible lacks one (a Hebrew
        Bible, asked for John) says so on its page. An appendix book is
        another matter: it is counted against the module that holds it, so
        with none open there is nowhere to go."""
        panes = self._open_panes()
        for p in panes:
            if sword_bridge.module_has_book(p.module, book):
                return p.module
        if book in window.BOOKS and panes:
            return panes[0].module
        return None

    def _step_book(self, book, delta):
        """The next/previous book the open modules can answer for, or None.

        Stepping has to skip rather than stop: the Vulgate carries Baruch
        and 1 Maccabees but not the three books listed between them, so a
        plain +1 would leave next-book dead on Baruch with half the
        appendix still ahead. Every one of the 66 is answerable, so this
        walks exactly one step there."""
        books = self.nav_books()
        try:
            i = books.index(book) + delta
        except ValueError:
            return None
        while 0 <= i < len(books):
            if self._book_module(books[i]) is not None:
                return books[i]
            i += delta
        return None

    def _say_book_missing(self, book):
        """Say why a navigation was refused, instead of ignoring it.

        Navigation's own callers can only name a book already on the list,
        but everything else funnels through `_go_to` too — a Scripture in
        Stone link to 2 Maccabees, a Strong's or cross-reference link, a
        search result carried over from another module, a bookmark. On a
        66-book library those all refused in silence, which reads as a
        dead button. The wording is the nav list's own, which dims such a
        book and says exactly this.

        Programmatic navigation stays quiet: the startup devotional moves
        pane 1 beneath the Today page and the reader asked for nothing."""
        if self._today_suppress:
            return
        self._win._toast(_('%s isn’t in this translation.') % book_label(book))

    def _go_to(self, book, chapter, verse=None, record=True):
        holder = self._book_module(book)
        if holder is None or book not in self.nav_books():
            self._say_book_missing(book)
            return
        # Any navigation is "an action" — it takes the reader in, so the
        # Today page leaves (unless this is the programmatic startup
        # devotional auto-nav, which happens beneath it) — once the chapter
        # it is going to has been set under it.
        if not self._today_suppress:
            self._dismiss_today(after_load=True)
        if record:
            self._push_nav_back(self._here())
            self._nav_fwd.clear()
            self._update_nav_btns()

        self.book_drop.set_selected(self.nav_books().index(book))
        # Appendix books are counted against the module that holds them:
        # the app-space (KJV) key has no Tobit and would answer with
        # Revelation's 22 chapters instead of Tobit's 14.
        count = sword_bridge.chapter_count_in(holder, book)
        # Stale callers (bookmarks, search results from a different
        # versification) may pass a chapter outside this book's range.
        chapter = max(1, min(chapter, count))
        self.chapter_drop.set_model(Gtk.StringList.new([str(i) for i in range(1, count + 1)]))
        self.chapter_drop.set_selected(chapter - 1)

        self._current_loc = (book, chapter)
        # Leaving the appendix can take it out of the list (nav_books keeps
        # it only while the reader stands in it), so resync after the move.
        self._sync_nav_books()
        self._update_ref_label(book, chapter)

        if record:
            self._push_recent(book, chapter)

        if verse:
            self.pane1.load_reference_at_verse(book, chapter, verse)
            if (not getattr(self.pane2, '_deferred_initial_load', False)
                    or self.pane2.get_visible()):
                self.pane2.load_reference_at_verse(book, chapter, verse)
            else:
                self.pane2._window_book = book
                self.pane2._window_chapter = chapter
                self.pane2._window_target_verse = verse
        else:
            self.pane1.load_reference(book, chapter)
            if (not getattr(self.pane2, '_deferred_initial_load', False)
                    or self.pane2.get_visible()):
                self.pane2.load_reference(book, chapter)
            else:
                self.pane2._window_book = book
                self.pane2._window_chapter = chapter
                self.pane2._window_target_verse = None

    def _here(self):
        """(book, chapter, verse) for the history: the window's place and
        the verse pane 1 is on, so Back returns to it, not the chapter top.

        Only while pane 1 shows the window's place: a pane locked elsewhere
        would lend a verse from another chapter. The pane counts in its
        module's numbering; history is in the app's (the Synodal psalter
        numbers Psalm 51:1 as 50:3)."""
        book, chapter = self._current_loc
        pane = self._win.pane1
        if (pane._sync_btn.get_active()
                or (pane.book, pane.chapter) != (book, chapter)):
            return (book, chapter, None)
        verse = pane.reading_verse()
        if verse is not None:
            verse = sword_bridge.map_verse_to_app(pane.module, book, chapter,
                                                  verse)
        return (book, chapter, verse)

    def _push_nav_back(self, loc):
        self._nav_back.append(loc)
        if len(self._nav_back) > self._NAV_MAX:
            del self._nav_back[0]

    def _push_recent(self, book, chapter):
        """Push a (book, chapter) onto the recent-passages list, dedup so
        the same passage never appears twice, cap at 10 entries."""
        cur = settings.get('recent_passages') or []
        if not isinstance(cur, list):
            cur = []
        entry = [book, int(chapter)]
        cur = [e for e in cur if isinstance(e, list) and e[:2] != entry]
        cur.insert(0, entry)
        settings.put('recent_passages', cur[:10])

    def _build_recent_popover_content(self):
        """Fill the Recent popover; returns its first passage's row, if any."""
        first = None
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_size_request(220, -1)

        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header_box.set_margin_start(16)     # the rows' own left edge
        header_box.set_margin_end(6)
        header_box.set_margin_top(8)
        header_box.set_margin_bottom(6)
        title = Gtk.Label(label=_('Recent'), xalign=0, hexpand=True)
        title.add_css_class('heading')
        header_box.append(title)
        clear_btn = Gtk.Button(icon_name='scriptura-user-trash-symbolic')
        clear_btn.add_css_class('flat')
        clear_btn.set_tooltip_text(_('Clear recent list'))
        set_accessible_label(clear_btn, _('Clear recent list'))
        clear_btn.connect('clicked', self._on_recent_clear)
        header_box.append(clear_btn)
        outer.append(header_box)
        # No separator rule — grouped by whitespace, matching the search panel
        # and the bookmarks popover so the side surfaces read as a set.

        valid_books = set(self.nav_books())
        raw_entries = settings.get('recent_passages') or []
        entries = [(e[0], e[1]) for e in raw_entries
                   if isinstance(e, list) and len(e) >= 2
                   and e[0] in valid_books
                   and type(e[1]) is int and e[1] >= 1
                   and (e[0], e[1]) != self._current_loc]

        if not entries:
            empty = Gtk.Label(
                label=_('No recent passages yet.\nNavigate around — they\'ll show here.'),
                xalign=0.5, wrap=True)
            empty.add_css_class('dim-label')
            empty.set_margin_start(12)
            empty.set_margin_end(12)
            empty.set_margin_top(10)
            empty.set_margin_bottom(12)
            outer.append(empty)
        else:
            scroll = Gtk.ScrolledWindow(vexpand=True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_max_content_height(360)
            scroll.set_propagate_natural_height(True)
            listbox = Gtk.ListBox()
            listbox.add_css_class('navigation-sidebar')
            for book, ch in entries:
                row = Gtk.ListBoxRow()
                row._passage = (book, ch)
                lbl = Gtk.Label(label=f'{book_label(book)} {ch}', xalign=0)
                lbl.set_margin_start(2)
                lbl.set_margin_end(12)
                lbl.set_margin_top(6)
                lbl.set_margin_bottom(6)
                row.set_child(lbl)
                listbox.append(row)
            first = listbox.get_row_at_index(0)
            listbox.connect('row-activated', self._on_recent_row_activated)
            scroll.set_child(listbox)
            outer.append(scroll)

        old = self._recent_pop.get_child()
        self._recent_pop.set_child(outer)
        if old is not None:
            release_tree(old)       # rebuilt on every open
        return first

    def _on_back_history(self, gesture, *_args):
        # Right-click / long-press on the back arrow opens recent passages.
        # Claim the sequence so a long-press doesn't also fire back navigation.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        first = self._build_recent_popover_content()
        self._recent_pop.popup()
        if first is not None:
            first.grab_focus()      # not Clear, which comes first in the box

    def _on_recent_row_activated(self, _lb, row):
        if not hasattr(row, '_passage'):
            return
        self._recent_pop.popdown()
        book, ch = row._passage
        self._go_to(book, ch)

    def _on_recent_clear(self, _btn):
        settings.put('recent_passages', [])
        self._build_recent_popover_content()

    def _load_all_panes(self, target_verse=None, from_uri=False):
        # Source of truth at startup is self._current_loc, which was
        # restored from settings in __init__ (or overridden by a bible: URI).
        # Sync the hidden dropdowns (used by Alt+arrow nav and the
        # chapter-count model) to match.
        book, chapter = self._current_loc
        # book_drop was built on the bare 66 — the panes did not exist yet,
        # so nothing could know whether the appendix belonged. They do now.
        self._sync_nav_books()
        self.book_drop.set_selected(self.nav_books().index(book))
        sword_bridge.wait_warm()
        count = sword_bridge.chapter_count_in(self._book_module(book), book)
        chapter = max(1, min(chapter, count))
        self._current_loc = (book, chapter)
        self.chapter_drop.set_model(
            Gtk.StringList.new([str(i) for i in range(1, count + 1)]))
        self.chapter_drop.set_selected(chapter - 1)
        self._update_ref_label(book, chapter)
        if target_verse:
            self.pane1.load_reference_at_verse(book, chapter, target_verse)
            self.pane1.veil_opening()
            if self.pane2.get_visible():
                self.pane2.load_reference_at_verse(book, chapter, target_verse)
                self.pane2.veil_opening()
            else:
                self.pane2._deferred_initial_load = True
                self.pane2._window_book = book
                self.pane2._window_chapter = chapter
                self.pane2._window_target_verse = target_verse
            return
        # Restore per-module scroll positions via the shared
        # module_positions store (skipped on an explicit `bible:` URI so
        # `bible:John+3` opens at the top of the chapter).
        v1 = (None if from_uri else
              module_positions.get_verse_position(self.pane1.module, book, chapter))
        if v1:
            self.pane1._restore_top_verse = v1
            self.pane1.veil_opening()
        self.pane1.load_reference(book, chapter)
        if self.pane2.get_visible():
            v2 = (None if from_uri else
                  module_positions.get_verse_position(self.pane2.module, book, chapter))
            if v2:
                self.pane2._restore_top_verse = v2
                self.pane2.veil_opening()
            self.pane2.load_reference(book, chapter)
        else:
            self.pane2._deferred_initial_load = True
            self.pane2._window_book = book
            self.pane2._window_chapter = chapter
            self.pane2._window_target_verse = None

    def _update_ref_label(self, book, chapter):
        # Over a resource with no chapter (the Creeds, a devotional) the
        # header names its place: the chapter is the last one read, not
        # what is on screen. Any pane that follows the chapter keeps it.
        win = self._win
        panes = [p for p in (win.pane1, win.pane2) if p.get_visible()]
        place = None
        self._header_pane = None
        if panes and all(p.place_label() is not None for p in panes):
            pane = win._pane_in_view()
            self._header_pane = pane if pane in panes else panes[0]
            place = self._header_pane.place_label()
        self._ref_btn.set_label(place or f'{book_label(book)} {chapter}')
        # Gtk.MenuButton's default label does not ellipsize. A chapter-long
        # title otherwise forces the whole toolbar beyond the window edge.
        def bound_label(widget):
            if isinstance(widget, Gtk.Popover):
                return
            if isinstance(widget, Gtk.Label):
                widget.set_ellipsize(Pango.EllipsizeMode.END)
                widget.set_max_width_chars(36)
            child = widget.get_first_child()
            while child is not None:
                bound_label(child)
                child = child.get_next_sibling()
        bound_label(self._ref_btn)
        genbook = self._header_pane is not None and self._header_pane._is_genbook
        self._ref_btn.set_popover(self._ref_pop if place is None or genbook else None)
        self._ref_btn.set_tooltip_text(
            place if place else _('Choose passage (Ctrl+L)') + '\n'
            + _('Scroll to change chapter'))

    def _build_ref_popover_content(self):
        """Books on the left; right column flips between a Chapter grid and
        a Verse grid via a Stack. Left-click on a chapter navigates straight
        to that chapter; right-click slides the panel over to the verse
        picker for that chapter."""
        if self._header_pane is not None:
            if self._header_pane._is_genbook:
                self._header_pane._genbook._build_toc(self._ref_pop)
            return
        current_book    = self.nav_books()[self.book_drop.get_selected()]
        current_chapter = self.chapter_drop.get_selected() + 1

        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        outer.set_size_request(440, 380)

        # ── Books (left) ──────────────────────────────────────────────────
        book_scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        book_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        book_list = Gtk.ListBox()
        book_list.set_selection_mode(Gtk.SelectionMode.BROWSE)
        book_list.add_css_class('navigation-sidebar')

        # ── Right column (header + stack) ─────────────────────────────────
        right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right_col.set_size_request(190, -1)

        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        header_box.set_margin_start(6)
        header_box.set_margin_end(8)
        header_box.set_margin_top(6)
        header_box.set_margin_bottom(4)

        back_btn = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        back_btn.add_css_class('flat')
        back_btn.set_tooltip_text(_('Back to chapters'))
        set_accessible_label(back_btn, _('Back to chapters'))
        back_btn.set_visible(False)
        header_box.append(back_btn)

        title_lbl = Gtk.Label(label=_('Chapter'), xalign=0, hexpand=True)
        title_lbl.add_css_class('heading')
        header_box.append(title_lbl)

        right_col.append(header_box)

        stack = Gtk.Stack()
        stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        stack.set_transition_duration(motion.DURATION_SHORT)
        motion.follow_reduced_motion(stack)
        stack.set_vexpand(True)

        # Chapter grid
        chap_scroll = Gtk.ScrolledWindow(vexpand=True)
        chap_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        chap_flow = Gtk.FlowBox()
        chap_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        chap_flow.set_min_children_per_line(4)
        chap_flow.set_max_children_per_line(4)
        chap_flow.set_homogeneous(True)
        chap_flow.set_valign(Gtk.Align.START)
        chap_flow.set_margin_start(8)
        chap_flow.set_margin_end(8)
        chap_flow.set_margin_top(8)
        chap_flow.set_margin_bottom(8)
        chap_flow.set_column_spacing(6)
        chap_flow.set_row_spacing(6)
        chap_scroll.set_child(chap_flow)
        stack.add_named(chap_scroll, 'chapters')

        # Verse grid
        verse_scroll = Gtk.ScrolledWindow(vexpand=True)
        verse_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        verse_flow = Gtk.FlowBox()
        verse_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        verse_flow.set_min_children_per_line(5)
        verse_flow.set_max_children_per_line(5)
        verse_flow.set_homogeneous(True)
        verse_flow.set_valign(Gtk.Align.START)
        verse_flow.set_margin_start(8)
        verse_flow.set_margin_end(8)
        verse_flow.set_margin_top(8)
        verse_flow.set_margin_bottom(8)
        verse_flow.set_column_spacing(4)
        verse_flow.set_row_spacing(4)
        verse_scroll.set_child(verse_flow)
        stack.add_named(verse_scroll, 'verses')

        right_col.append(stack)

        state = {'book': current_book, 'chapter': current_chapter}

        def show_chapters():
            title_lbl.set_label(_('Chapter'))
            back_btn.set_visible(False)
            stack.set_visible_child_name('chapters')

        def show_verses(ch):
            # Rebuild verse grid for state.book / ch
            clear_children(verse_flow)
            try:
                v_count = sword_bridge.verse_count_in(
                    self._book_module(state['book']), state['book'], ch)
            except Exception:
                _log.exception('verse count of %s %s failed', state['book'], ch)
                v_count = 1
            for v in range(1, v_count + 1):
                vbtn = Gtk.Button(label=str(v))
                vbtn.add_css_class('nav-cell')
                vbtn.add_css_class('flat')
                vbtn.set_valign(Gtk.Align.CENTER)
                vbtn._verse = v
                vbtn.connect('clicked', self._on_ref_verse_chosen, state)
                verse_flow.append(vbtn)
            state['chapter'] = ch
            title_lbl.set_label(_('Chapter {n} Verse').format(n=ch))
            back_btn.set_visible(True)
            stack.set_visible_child_name('verses')

        def rebuild_chapters():
            clear_children(chap_flow)
            try:
                count = sword_bridge.chapter_count_in(
                    self._book_module(state['book']), state['book'])
            except Exception:
                _log.exception('chapter count of %s failed', state['book'])
                count = 1
            for ch in range(1, count + 1):
                btn = Gtk.Button(label=str(ch))
                btn.add_css_class('nav-cell')
                btn.set_valign(Gtk.Align.CENTER)
                if state['book'] == current_book and ch == current_chapter:
                    btn.add_css_class('nav-current')   # filled-accent pill
                else:
                    btn.add_css_class('flat')
                btn.connect('clicked', self._on_ref_chapter_chosen, state)
                btn._chapter = ch
                # Right-click → slide to verse picker for this chapter
                rc = Gtk.GestureClick()
                rc.set_button(Gdk.BUTTON_SECONDARY)
                rc.connect('pressed',
                           lambda g, n, x, y, _c=ch: show_verses(_c))
                btn.add_controller(rc)
                chap_flow.append(btn)

        def add_book_row(name):
            row = Gtk.ListBoxRow()
            row._book = name
            lbl = Gtk.Label(label=book_label(name), xalign=0)
            lbl.set_margin_start(12)
            lbl.set_margin_end(12)
            lbl.set_margin_top(6)
            lbl.set_margin_bottom(6)
            row.set_child(lbl)
            # The appendix keeps its full length whatever is open, so the
            # list never grows and shrinks under the reader's hand; a book
            # the open modules cannot answer for goes dim instead, which
            # says which Bible is missing it rather than hiding the book.
            if self._book_module(name) is None:
                row.set_sensitive(False)
                row.set_tooltip_text(
                    _('%s isn’t in this translation.') % book_label(name))
            book_list.append(row)
            if name == current_book:
                book_list.select_row(row)

        for name in window.BOOKS:
            add_book_row(name)

        if len(self.nav_books()) > len(window.BOOKS):
            head = Gtk.ListBoxRow()
            head.set_selectable(False)
            head.set_activatable(False)
            head_lbl = Gtk.Label(label=_('Deuterocanon'), xalign=0)
            head_lbl.add_css_class('dim-label')
            head_lbl.add_css_class('caption-heading')
            head_lbl.set_margin_start(12)
            head_lbl.set_margin_end(12)
            head_lbl.set_margin_top(12)
            head_lbl.set_margin_bottom(4)
            head.set_child(head_lbl)
            book_list.append(head)
            for name in window.DEUTEROCANON:
                add_book_row(name)

        def on_book_row(_lb, row):
            if row is None:
                return
            state['book'] = row._book
            # Switching book resets back to the chapter view.
            show_chapters()
            rebuild_chapters()

        book_list.connect('row-selected', on_book_row)
        back_btn.connect('clicked', lambda _b: show_chapters())

        rebuild_chapters()

        book_scroll.set_child(book_list)
        outer.append(book_scroll)
        nav_sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        nav_sep.add_css_class('nav-divider')
        outer.append(nav_sep)
        outer.append(right_col)

        old = self._ref_pop.get_child()
        self._ref_pop.set_child(outer)
        if old is not None:
            release_tree(old)       # rebuilt on every open

        GLib.idle_add(_focus_selected_row, book_list)

    def _on_ref_chapter_chosen(self, btn, state):
        self._ref_pop.popdown()
        self._go_to(state['book'], btn._chapter)

    def _on_ref_verse_chosen(self, btn, state):
        self._ref_pop.popdown()
        self._go_to(state['book'], state['chapter'], btn._verse)

    def _on_ref_btn_scroll(self, _ctrl, _dx, dy):
        # Vertical scroll: down → next chapter, up → previous chapter.
        if self._header_pane is not None:
            if self._header_pane._is_genbook and dy:
                self._header_pane._genbook.step(1 if dy > 0 else -1)
            return True
        if dy > 0:
            self._go_next_chapter()
        elif dy < 0:
            self._go_prev_chapter()
        return True

    # ── Back / forward ──────────────────────────────────────────────────────
    def _on_nav_back(self, _btn):
        if not self._nav_back:
            return
        place = self._nav_back.pop()
        self._nav_fwd.append(self._beside(place))
        self._return_to(place)

    def _on_nav_fwd(self, _btn):
        if not self._nav_fwd:
            return
        place = self._nav_fwd.pop()
        self._push_nav_back(self._beside(place))
        self._return_to(place)

    def leave_page(self, place):
        """A reader has gone from one section of a book to another: Back
        returns to the one left. Going back is not itself a step to record."""
        if self._returning:
            return
        self._push_nav_back(place)
        self._nav_fwd.clear()
        self._update_nav_btns()

    def _beside(self, place):
        """Where the reader is now, of the same kind as `place`: a section
        where that is a section, so each step undoes what it did."""
        if isinstance(place, BookPlace):
            for pane in (self._win._pane_in_view(), self._win.pane1, self._win.pane2):
                now = pane._is_genbook and pane.get_visible() and pane._genbook.place()
                if now:
                    return now
        return self._here()

    def _return_to(self, place):
        self._update_nav_btns()
        if not isinstance(place, BookPlace):
            book, chapter, verse = place
            self._go_to(book, chapter, verse, record=False)
            return
        module_positions.remember_genbook_path(*place)
        self._returning = True
        try:
            self._win._open_bookmarked_page(place.module, place.path)
        finally:
            self._returning = False

    def _update_nav_btns(self):
        self._back_btn.set_sensitive(bool(self._nav_back))
        self._fwd_btn.set_sensitive(bool(self._nav_fwd))

    # ── Keyboard chapter/book navigation ─────────────────────────────────────
    def _go_prev_chapter(self):
        book    = self.nav_books()[self.book_drop.get_selected()]
        chapter = self.chapter_drop.get_selected() + 1
        if chapter > 1:
            self._go_to(book, chapter - 1)
            return
        prev = self._step_book(book, -1)
        if prev:
            self._go_to(prev, sword_bridge.chapter_count_in(
                self._book_module(prev), prev))

    def _go_next_chapter(self):
        book    = self.nav_books()[self.book_drop.get_selected()]
        chapter = self.chapter_drop.get_selected() + 1
        if chapter < sword_bridge.chapter_count_in(self._book_module(book), book):
            self._go_to(book, chapter + 1)
            return
        nxt = self._step_book(book, 1)
        if nxt:
            self._go_to(nxt, 1)

    def _go_prev_book(self):
        prev = self._step_book(
            self.nav_books()[self.book_drop.get_selected()], -1)
        if prev:
            self._go_to(prev, 1)

    def _go_next_book(self):
        nxt = self._step_book(
            self.nav_books()[self.book_drop.get_selected()], 1)
        if nxt:
            self._go_to(nxt, 1)
