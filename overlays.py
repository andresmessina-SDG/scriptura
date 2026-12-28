"""OverlayManager — the in-window overlay + immersive-mode lifecycle extracted
from BibleWindow (STRUCTURAL_ANALYSIS.md T2 / Step 4, parts 2-3).

Owns "which overlay is open and how they open, close, and exclude one another":
the mutual-exclusion rule (only one of menu / search / jump visible at a time),
the quick-jump bar (show / hide / activate / parse), the menu-sidebar toggle
(with its deferred first build), and the search-sidebar toggle. Part 3 adds
distraction-free reading mode — the chrome-hiding primitive (hide header + pane
toolbars + any open overlay) and its top-edge hover exit affordance, which
presentation mode reuses.

The overlay widgets stay window-owned; the only state it owns is reading mode's
(`_reading_mode`, `_reading_hover_timer`). It reaches the window's widgets, the
panes, and the Today / plan / present hooks it coordinates through the small
proxy properties below, so the method bodies are the inline originals unchanged.
The window keeps thin same-named delegates (and a forwarding `_reading_mode`
property) so every action, button, key-controller, and idle-callback call site
is untouched. OverlayManager is imported lazily in BibleWindow.__init__ because
this module imports window for BOOKS (avoids a load-order cycle).
"""
import re
from gi.repository import GLib
import content
import crossref_sources
import sword_bridge
import window
from i18n import _, book_label, current_language

# A passage ("John 3:16-18") opens at its first verse.
_JUMP_RE = re.compile(
    r'^(.+?)(?:\s+(\d+)(?::(\d+)(?:\s*[-–—,]\s*\d+)*)?)?$')


class OverlayManager:
    # Two thresholds (window-relative y in reading mode):
    #   TRIGGER zone (12px) — must enter this to start the 2s hover timer.
    #   KEEP-VISIBLE zone (80px) — once the button is revealed, the cursor
    #     can move down this far without dismissing it, giving the user
    #     enough room to actually reach the button to click it.
    _READING_TRIGGER_ZONE_PX = 12
    _READING_KEEP_ZONE_PX = 80
    _READING_HOVER_DELAY_MS = 2000

    def __init__(self, win):
        self._win = win
        self._reading_mode = False
        self._reading_hover_timer = None

    # ── Proxy access to window-owned widgets / panes / hooks ─────────────────
    @property
    def _menu_split(self):
        return self._win._menu_split

    @property
    def _search_split(self):
        return self._win._search_split

    @property
    def _jump_revealer(self):
        return self._win._jump_revealer

    # The book list the jump bar parses against follows the modules in the
    # open panes, so it has to be asked for each time, not captured.
    def nav_books(self):
        return self._win.nav_books()

    def _book_module(self, book):
        return self._win._book_module(book)

    @property
    def _jump_entry(self):
        return self._win._jump_entry

    @property
    def _search_panel(self):
        return self._win._search_panel

    @property
    def pane1(self):
        return self._win.pane1

    @property
    def _menu_panel_built(self):
        return self._win._menu_panel_built

    @_menu_panel_built.setter
    def _menu_panel_built(self, value):
        self._win._menu_panel_built = value

    @property
    def _dismiss_today(self):
        return self._win._dismiss_today

    @property
    def _build_menu_panel(self):
        return self._win._build_menu_panel

    @property
    def _refresh_plan_ui(self):
        return self._win._refresh_plan_ui

    @property
    def _refresh_section_rows(self):
        return self._win._refresh_section_rows

    @property
    def _go_to(self):
        return self._win._go_to

    # ── Mutual exclusion ─────────────────────────────────────────────────────
    def _close_other_overlays(self, keep=None):
        """Dismiss any overlay panels other than the one named in `keep`.
        Only one of menu / search / jump should be visible at a time."""
        if keep != 'menu':
            self._menu_split.set_show_sidebar(False)
        if keep != 'search':
            self._search_split.set_show_sidebar(False)
        if keep != 'jump':
            self._jump_revealer.set_reveal_child(False)

    # ── Quick-jump bar ───────────────────────────────────────────────────────
    def _show_jump(self):
        self._close_other_overlays(keep='jump')
        self._jump_revealer.set_reveal_child(True)
        self._jump_entry.grab_focus()

    def _hide_jump(self):
        self._jump_revealer.set_reveal_child(False)
        self._jump_entry.set_text('')

    def _on_jump_activate(self, entry):
        result = self._parse_jump(entry.get_text().strip())
        if result:
            book, chapter, verse = result
            self._hide_jump()
            self._go_to(book, chapter, verse)
        else:
            entry.add_css_class('error')
            def clear_err():
                entry.remove_css_class('error')
                return GLib.SOURCE_REMOVE
            GLib.timeout_add(600, clear_err)

    def _parse_jump(self, text):
        text = text.strip()
        if not text:
            return None
        # Book name with optional " chapter[:verse]" — a bare book name defaults to ch 1.
        m = _JUMP_RE.match(text)
        if not m:
            return None
        try:
            chapter = int(m.group(2)) if m.group(2) else 1
            verse   = int(m.group(3)) if m.group(3) else None
        except ValueError:
            return None
        query = m.group(1).strip().lower().replace(' ', '')
        if not query:
            return None
        def hit(b):
            # Only an appendix book needs to know what is open — it has no
            # app-space chapter count, so "Tobit 5" would clamp to Tobit 1.
            # The 66 are counted in app space, which keeps parsing
            # "John 3:16" independent of the panes.
            module = None if b in window.BOOKS else self._book_module(b)
            ch_max = sword_bridge.chapter_count_in(module, b)
            return (b, max(1, min(chapter, ch_max)), verse)

        book = match_book(query, self.nav_books())
        return hit(book) if book else None

    # ── Menu sidebar ─────────────────────────────────────────────────────────
    def _ensure_menu_panel(self):
        """Build the menu sidebar on first need. Deferred out of _build_ui
        so its ~80 ms of widget construction doesn't delay first paint;
        normally the post-init idle gets here before the user can."""
        if not self._menu_panel_built:
            self._menu_panel_built = True
            self._menu_split.set_sidebar(self._build_menu_panel())
            self._win._apply_menu_ultra_narrow()
        return GLib.SOURCE_REMOVE

    def _toggle_menu(self, _btn):
        open_ = not self._menu_split.get_show_sidebar()
        if open_:
            # Not animated: this sidebar's own slide changes the width the
            # Today page is laid out at, and the two animations together cost
            # most of a second of dropped frames (see _dismiss_today).
            self._dismiss_today(animate=False)
            self._ensure_menu_panel()
            self._win._show_menu_page('menu')   # opens on the menu, not a subpage
            self._close_other_overlays(keep='menu')
            self._refresh_plan_ui()
            self._refresh_section_rows()
        self._menu_split.set_show_sidebar(open_)

    # ── Search sidebar ───────────────────────────────────────────────────────
    def _on_search_clicked(self, _btn):
        if self._search_split.get_show_sidebar():
            self._search_split.set_show_sidebar(False)
        else:
            self._dismiss_today(animate=False)   # as in _toggle_menu
            self._close_other_overlays(keep='search')
            # Default to pane1's module — but fall back to a Bible-text module
            # if pane1 is showing a devotional (search doesn't work on devotionals).
            mod = self.pane1.module
            if self.pane1._is_devotional:
                # Every source, or a library whose Bibles all came from eBible
                # falls back to nothing and opens search on the devotional.
                texts = content.text_bible_names()
                if texts:
                    mod = texts[0]
            self._search_panel.prepare_for_show(mod)
            self._search_split.set_show_sidebar(True)

    def _search_for(self, query):
        """Open the search panel on a query the app composed — today only
        the lexicon panel's Frequency button, which hands over
        `strong:G26`. Deliberately reuses the reader's own search surface
        rather than growing a second one: the panel already counts hits
        per section and per book, steps with F3, and filters by book.

        It also teaches the syntax, which is the point. Every power
        feature here is an invisible gesture (GUIDANCE §5.1), and a query
        the reader can see, edit and retype is the cheapest lesson
        available.
        """
        self._dismiss_today(animate=False)
        self._close_other_overlays(keep='search')
        mod = self.pane1.module
        if self.pane1._is_devotional:
            texts = content.text_bible_names()
            if texts:
                mod = texts[0]
        self._search_panel.prepare_for_show(mod)
        self._search_panel.run_query(query)
        self._search_split.set_show_sidebar(True)

    def _hide_search(self):
        self._search_split.set_show_sidebar(False)

    # ── Reading mode: proxies ────────────────────────────────────────────────
    @property
    def _header(self):
        return self._win._header

    @property
    def pane2(self):
        return self._win.pane2

    @property
    def _crossref_revealer(self):
        return self._win._crossref_revealer

    @property
    def _exit_reading_revealer(self):
        return self._win._exit_reading_revealer

    @property
    def _toast(self):
        return self._win._toast

    # ── Reading mode: distraction-free chrome ────────────────────────────────
    def _set_reading_mode(self, on, toast=True):
        """Distraction-free mode: hide the window header, pane toolbars, and
        any open overlay panels. Esc / F11 / mouse-to-top-edge to exit."""
        if on:
            # Not animated, as in _toggle_menu: this hides the header and
            # the toolbars, so the page would slide away while the area it
            # sits in is still resizing under it.
            self._dismiss_today(animate=False)
        self._reading_mode = bool(on)
        self._header.set_visible(not on)
        self.pane1._toolbar.set_visible(not on)
        self.pane2._toolbar.set_visible(not on)
        # Slide each page's top edge into (or back out of) the vacated
        # strip, scroll-compensated so the text itself never moves.
        # A hidden toolbar measures 0, so the same animation serves both
        # directions.
        self.pane1._animate_page_strip()
        self.pane2._animate_page_strip()
        if on:
            # Dismiss anything floating so the text stands alone
            self._menu_split.set_show_sidebar(False)
            self._search_split.set_show_sidebar(False)
            self._jump_revealer.set_reveal_child(False)
            self._crossref_revealer.set_reveal_child(False)
            if toast:
                self._toast(
                    _('Reading mode — Esc, F11, or hover the top edge to exit'))
        else:
            self._reading_hide_exit_btn()

    def _toggle_reading_mode(self):
        self._set_reading_mode(not getattr(self, '_reading_mode', False))

    def _on_reading_mouse_motion(self, _controller, _x, y):
        if not getattr(self, '_reading_mode', False):
            return
        revealed = self._exit_reading_revealer.get_reveal_child()

        if revealed:
            # Already showing — keep visible while the cursor stays inside
            # the wide keep zone, hide once it wanders well below.
            if y > self._READING_KEEP_ZONE_PX:
                self._reading_hide_exit_btn()
            return

        # Not yet shown:
        # - Entering the narrow trigger zone arms the hover timer.
        # - Once armed, the timer survives small wobbles between the trigger
        #   zone and the keep zone. Only cancel when the cursor drifts past
        #   the keep zone entirely. Wayland compositors (Hyprland) report
        #   raw pointer motion with no smoothing — holding a cursor inside
        #   a 12 px strip for 2 s is effectively impossible, so the timer
        #   needs the wider keep zone as its cancel boundary.
        if y <= self._READING_TRIGGER_ZONE_PX:
            if self._reading_hover_timer is None:
                self._reading_hover_timer = GLib.timeout_add(
                    self._READING_HOVER_DELAY_MS, self._reading_show_exit_btn)
        elif y > self._READING_KEEP_ZONE_PX:
            self._reading_hide_exit_btn()

    def _reading_show_exit_btn(self):
        self._reading_hover_timer = None
        if getattr(self, '_reading_mode', False):
            self._exit_reading_revealer.set_reveal_child(True)
        return GLib.SOURCE_REMOVE

    def _reading_hide_exit_btn(self):
        if self._reading_hover_timer is not None:
            GLib.source_remove(self._reading_hover_timer)
            self._reading_hover_timer = None
        # Guard preserved from the window original: the revealer is built in
        # _build_ui, so a very early call (before it exists) is a no-op.
        if hasattr(self._win, '_exit_reading_revealer'):
            self._exit_reading_revealer.set_reveal_child(False)


#: The short names Bibles print that do not begin the book's name, or begin
#: another's: «Ис» is Isaiah and not «Исход».
_SHORT_NAMES = {
    'en': {
        'songofsongs': 'Song of Solomon',
        'gn': 'Genesis', 'lv': 'Leviticus', 'nm': 'Numbers', 'nb': 'Numbers',
        'dt': 'Deuteronomy', 'jdg': 'Judges', '1sm': '1 Samuel', '2sm': '2 Samuel',
        'jb': 'Job', 'dn': 'Daniel', 'hg': 'Haggai', 'rm': 'Romans',
        '1pt': '1 Peter', '2pt': '2 Peter', 'rv': 'Revelation',
    },
    'es': {
        'gn': 'Genesis', 'lv': 'Leviticus', 'nm': 'Numbers', 'dt': 'Deuteronomy',
        'rt': 'Ruth', 'ct': 'Song of Solomon', 'cnt': 'Song of Solomon',
        'jr': 'Jeremiah', 'lm': 'Lamentations', 'ez': 'Ezekiel', 'dn': 'Daniel',
        'ag': 'Haggai', 'mc': 'Mark', 'lc': 'Luke', 'hch': 'Acts', 'rm': 'Romans',
        'gl': 'Galatians', 'flp': 'Philippians', '1ts': '1 Thessalonians',
        '2ts': '2 Thessalonians', '1tm': '1 Timothy', '2tm': '2 Timothy',
        'tt': 'Titus', 'flm': 'Philemon', 'stg': 'James', 'jud': 'Jude', 'jds': 'Jude',
    },
    'ru': {
        'ис': 'Isaiah', 'псалом': 'Psalms', 'псалмы': 'Psalms',
        'мф': 'Matthew', 'мк': 'Mark', 'лк': 'Luke', 'ин': 'John',
        'флп': 'Philippians', 'флм': 'Philemon',
        '1ин': '1 John', '2ин': '2 John', '3ин': '3 John', 'иуд': 'Jude',
    },
}


def match_book(query, books):
    """The book in `books` that `query` names, or None. `query` is lowered
    with its spaces taken out. Shared by the jump bar and the desktop search
    provider, which has no window to ask."""
    # What the reader might type for each book: the canonical English
    # name and the name the app is showing them. This matched English
    # only, so the jump bar answered «Бытие 3» — the very name in the
    # book picker two inches away — with a red flash, in every language
    # but English.
    #
    # Built once rather than per pass: three passes over ~80 books was
    # 240 translations of the same names to answer one keystroke.
    def norm(name):
        # «1-е Коринфянам» is typed «1 Коринфянам» too, and «Мф.» with its stop
        return re.sub(r'^(\d)-[ея]', r'\1', name.lower().replace(' ', '').rstrip('.'))

    query = norm(query)
    candidates = []
    for b in books:
        shown = book_label(b)
        candidates.append((b, norm(b), norm(shown) if shown != b else None))

    # Exact match wins over prefix — "Job" must not silently become "Joshua".
    for b, eng, loc in candidates:
        if query == eng or query == loc:
            return b
    short = _SHORT_NAMES.get(current_language(), {}).get(query)
    if short in books:
        return short
    for b, eng, loc in candidates:
        if eng.startswith(query) or (loc and loc.startswith(query)):
            return b
    # Contains, last and localized-only: Russian names the Gospels «От
    # Иоанна» and the reader types «Иоанна», which is a prefix of nothing.
    # Canonical order decides the winner, so «Иоанна» reaches the Gospel
    # before the epistles and «Царств» the first of the four.
    for b, _eng, loc in candidates:
        if loc and query in loc:
            return b
    full = crossref_sources._CROSS_REF_ABBREVS.get(query) or _SHORT_NAMES['en'].get(query)
    if full and full in books:
        return full
    return None
