import json
import logging
import math
import threading
from typing import Any
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
import datetime
from gi.repository import Gtk, Adw, GLib, Gdk, Gio
from gtk_utils import (ProportionalPaned, clear_children, fade_in,
                       file_dialog_failed, free_when_closed)
import daily_readings
import dictionary_lookup
import module_labels
import sword_bridge
import word_morphology
import settings
import updates
from menu_rows import (fill_on_open, menu_page, menu_popover, menu_row,
                       menu_separator, menu_title, set_checked, short_title)
import mpris
import tasks
import motion
import module_positions
import onboarding
import backup
import paths
import bookmarks
import journal
import reading_plans
import sermons
import annotations
from pane import BiblePane
from appearance_page import AppearancePageMixin
from present import PresentView
from plan_session import PlanPill, PlanSession
from family_card import FamilyCard
from search_panel import SearchPanel

_log = logging.getLogger('scriptura.window')
from crossref_panel import CrossRefPanel
from a11y import announce, set_accessible_label
from i18n import _, ngettext, book_label, month_abbr


def _annotations_window_cls():
    cls = globals().get('AnnotationsWindow')
    if cls is None:
        from annotations_window import AnnotationsWindow as cls
        globals()['AnnotationsWindow'] = cls
    return cls


def __getattr__(name):
    if name == 'AnnotationsWindow':
        return _annotations_window_cls()
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


# How long the Today page waits for the chapter it leaves onto before it
# fades anyway. Renders measured 190-250ms; this is the ceiling, not the aim.
_TODAY_WAIT_MS = 800


def N_(message):
    """No-op gettext marker for strings in class-level data; translated at
    display time via _()."""
    return message


# Canonical English book names. These double as keys (SWORD VerseKey text,
# saved positions/bookmarks, BOOKS.index lookups), so the list itself stays
# English; N_() only marks them for translator extraction. The translated
# form is fetched at display time via book_label().
BOOKS = [
    N_('Genesis'), N_('Exodus'), N_('Leviticus'), N_('Numbers'), N_('Deuteronomy'),
    N_('Joshua'), N_('Judges'), N_('Ruth'), N_('1 Samuel'), N_('2 Samuel'),
    N_('1 Kings'), N_('2 Kings'), N_('1 Chronicles'), N_('2 Chronicles'),
    N_('Ezra'), N_('Nehemiah'), N_('Esther'), N_('Job'), N_('Psalms'), N_('Proverbs'),
    N_('Ecclesiastes'), N_('Song of Solomon'), N_('Isaiah'), N_('Jeremiah'),
    N_('Lamentations'), N_('Ezekiel'), N_('Daniel'), N_('Hosea'), N_('Joel'), N_('Amos'),
    N_('Obadiah'), N_('Jonah'), N_('Micah'), N_('Nahum'), N_('Habakkuk'), N_('Zephaniah'),
    N_('Haggai'), N_('Zechariah'), N_('Malachi'),
    N_('Matthew'), N_('Mark'), N_('Luke'), N_('John'), N_('Acts'), N_('Romans'),
    N_('1 Corinthians'), N_('2 Corinthians'), N_('Galatians'), N_('Ephesians'),
    N_('Philippians'), N_('Colossians'), N_('1 Thessalonians'), N_('2 Thessalonians'),
    N_('1 Timothy'), N_('2 Timothy'), N_('Titus'), N_('Philemon'), N_('Hebrews'),
    N_('James'), N_('1 Peter'), N_('2 Peter'), N_('1 John'), N_('2 John'), N_('3 John'),
    N_('Jude'), N_('Revelation'),
]

# The books outside the 66, offered as an appendix after Revelation when
# "Show deuterocanonical books" is on. Same names and order as
# sword_bridge.DEUTEROCANON, which owns the per-module canon check; this
# copy exists to mark them for translation, exactly as BOOKS does.
DEUTEROCANON = [
    N_('Tobit'), N_('Judith'), N_('Additions to Esther'), N_('Wisdom'),
    N_('Sirach'), N_('Baruch'), N_('Epistle of Jeremiah'),
    N_('Prayer of Azariah'), N_('Susanna'), N_('Bel and the Dragon'),
    N_('1 Maccabees'), N_('2 Maccabees'), N_('1 Esdras'),
    N_('Prayer of Manasseh'), N_('3 Maccabees'), N_('2 Esdras'),
    N_('4 Maccabees'),
]


def nav_books(modules, current_book=None):
    """The books navigation offers, given the modules in use.

    The 66 always. The appendix only when one of `modules` actually carries
    at least one of those books — a reader whose Bibles are all 66-book
    never meets them, and a reader who opens the KJV with Apocrypha finds
    them without having to know a setting exists.

    `current_book` keeps the appendix listed while the reader is standing
    in one of its books. Without it, switching that pane to the ESV would
    take the list out from under them mid-read; with it they simply get
    told the ESV has not got this book, and the section leaves once they
    move back into the 66.
    """
    if any(sword_bridge.has_any_deuterocanon(m) for m in modules):
        return BOOKS + DEUTEROCANON
    if current_book in DEUTEROCANON:
        return BOOKS + DEUTEROCANON
    return BOOKS



def _draw_harmony_glyph(area, cr, w, h):
    """The harmony toggle's glyph: a great arch over two, on three columns
    with capitals and a base — the frame painted over Eusebius's canon
    tables, which set the Gospels' parallels side by side."""
    ink = area.get_color()
    cr.set_source_rgba(ink.red, ink.green, ink.blue, ink.alpha)
    lw = 1.3
    cr.set_line_width(lw)
    x0, x1 = lw / 2 + 1.0, w - lw / 2 - 1.0
    xs = (x0, (x0 + x1) / 2, x1)
    r, big = (x1 - x0) / 4, (x1 - x0) / 2
    spring = big + lw / 2 + 0.3
    base = h - lw / 2 - 1.6
    for x in xs:
        cr.move_to(x, base)
        cr.line_to(x, spring)
        cr.stroke()
    for a, b in zip(xs, xs[1:]):
        cr.arc((a + b) / 2, spring, r, math.pi, 0)
        cr.stroke()
    cr.arc(w / 2, spring, big, math.pi, 0)
    cr.stroke()
    cr.set_line_width(1.0)
    for x in xs:
        cr.move_to(x - 1.6, spring + 0.5)
        cr.line_to(x + 1.6, spring + 0.5)
        cr.stroke()
    cr.set_line_width(1.3)
    cr.move_to(0, h - 0.9)
    cr.line_to(w, h - 0.9)
    cr.stroke()


_FractionPaned = ProportionalPaned


class _IndexHolder:
    """Lightweight replacement for the two permanently hidden Gtk.DropDown
    state holders (`book_drop`, `chapter_drop`).

    Preserves the exact `get_model` / `set_model` / `get_selected` /
    `set_selected` interface without building two offscreen GtkPopovers and
    ~230 list-item widgets on startup and on every chapter change."""

    def __init__(self, model):
        self._model = model
        self._selected = 0

    def get_model(self):
        return self._model

    def set_model(self, model):
        self._model = model
        self._selected = 0

    def get_selected(self):
        return self._selected

    def set_selected(self, index):
        n = self._model.get_n_items() if self._model is not None else 0
        if 0 <= index < n:
            self._selected = index
        elif n == 0:
            self._selected = 0


def stored_window_size():
    """(width, height) from settings, or the defaults when either is below a
    pixel. The app writes what it measured; a file edited by hand can hold
    -5, and gtk_window_set_default_size asserts on it."""
    w, h = settings.get('window_width'), settings.get('window_height')
    if w < 1 or h < 1:
        return settings.default('window_width'), settings.default('window_height')
    return w, h


class BibleWindow(AppearancePageMixin, Adw.ApplicationWindow):
    # Built or set after __init__, so the checker cannot see their types.
    _today_view: Any
    _today_player: Any
    _today_media: Any
    _today_listen_tick: int | None

    def __init__(self, **kwargs):
        # bible: URI ref to navigate to once panes are ready (see main.py).
        self._startup_ref = kwargs.pop('startup_ref', None)
        super().__init__(**kwargs)
        # Restore saved window size; falls back to settings defaults
        # (1100x700) on first run.
        self.set_default_size(*stored_window_size())
        if settings.get('window_maximized'):
            self.maximize()
        self.set_title('Scriptura')  # app name — not translated
        # The navigation funnel + history + ref/recent popovers live here; the
        # window keeps thin delegates and forwarding _current_loc/_nav_* props.
        # Imported lazily: navigation.py imports this module for BOOKS, so a
        # top-level import here would be a load-order-fragile cycle.
        from navigation import NavigationController
        self._nav = NavigationController(self)
        # Overlay lifecycle (menu / search / jump mutual-exclusion + toggles);
        # the window keeps thin delegates. Lazy import for the same reason.
        from overlays import OverlayManager
        self._overlays = OverlayManager(self)
        # Presentation mode (fullscreen large-type projection, built on reading
        # mode); the window keeps thin delegates + a forwarding _present_mode.
        from present_mode import PresentController
        self._present = PresentController(self)
        # Warm SWORD's one-time versification init (~150 ms, first VerseKey)
        # on a background thread so it overlaps _build_ui instead of running
        # serially before first paint. _load_all_panes joins it before the
        # first main-thread SWORD call.
        sword_bridge.start_warm()
        # Restore last book/chapter — book validated against BOOKS here;
        # the chapter is range-clamped in _load_all_panes (the clamp needs
        # chapter_count, i.e. the SWORD init warming above).
        saved_book = settings.get('last_book')
        saved_chap = settings.get('last_chapter')
        if (saved_book in BOOKS + DEUTEROCANON
                and isinstance(saved_chap, int) and saved_chap >= 1):
            self._current_loc = (saved_book, saved_chap)
        else:
            self._current_loc = ('Genesis', 1)
        self._updating_plan = False
        self._modules_win: Any = None
        self._annotations_win: Any = None
        self._hymnal_win = None
        # Adaptive layout state, driven by Adw.Breakpoints (see
        # _install_breakpoints).
        # _header_narrow: secondary controls folded into the overflow menu.
        # _panes_narrow: collapsed to a single pane; _narrow_pane (1 or 2) is
        # which one shows while collapsed in split mode.
        self._header_narrow = False
        self._panes_narrow = False
        self._ultra_narrow = False
        self._narrow_pane = 1
        # Keeps the panes below the header while the Today page has the top.
        self._top_bar_handler = None
        self._build_ui()
        _scheme_map = {
            'light':   Adw.ColorScheme.FORCE_LIGHT,
            'dark':    Adw.ColorScheme.FORCE_DARK,
            'default': Adw.ColorScheme.DEFAULT,
        }
        Adw.StyleManager.get_default().set_color_scheme(
            _scheme_map.get(settings.get('color_scheme') or 'default',
                            Adw.ColorScheme.DEFAULT))
        # Evening paper (opt-in): follow Night Light once the panes exist.
        self._night_monitor = None
        self._evening_now = 0.0
        if settings.get('evening_paper'):
            self._start_evening_paper()
        self.connect('close-request', self._on_close_request)
        # Today page content — after the panes & color scheme so its paper
        # mirrors pane 1, and BEFORE _load_all_panes so its synchronous
        # card read never waits on sword_bridge._lock behind
        # background chapter fetches.
        self._today_suppress = False
        self._today_dark_handler = None
        if self._today_view is not None:
            self._populate_today(now=True)
        # If launched via `bible:John+3:16` URI, resolve it BEFORE
        # _load_all_panes so we fetch the URI target directly instead of
        # fetching and discarding the previously saved chapter. The saved
        # place stays on the Back stack; bad refs silently no-op.
        startup_verse = None
        from_uri = False
        if self._startup_ref:
            result = self._parse_jump(self._startup_ref)
            if result:
                u_book, u_chap, u_verse = result
                holder = self._book_module(u_book)
                if holder is not None and u_book in self.nav_books():
                    prev = self._current_loc
                    if prev != (u_book, u_chap):
                        self._nav._push_nav_back((prev[0], prev[1], None))
                        self._nav._update_nav_btns()
                    self._current_loc = (u_book, u_chap)
                    self._nav._push_recent(u_book, u_chap)
                    startup_verse = u_verse
                    from_uri = True
        self._load_all_panes(target_verse=startup_verse, from_uri=from_uri)
        if self._startup_devt_module and not self._startup_ref:
            self._startup_navigate_to_devotional_ref(self._startup_devt_module)
        # Surface any corrupted-data fallbacks once at startup so the user
        # knows their file wasn't readable (and their default state isn't a
        # silent loss). Deferred to idle so the window has time to lay out
        # and the toast overlay is alive.
        GLib.idle_add(self._warn_on_load_failures)
        # Build the cross-reference index ahead of time on a background thread,
        # so the first verse click is instant. Parsing the 8MB OpenBible TSV is
        # ~1.3s of pure-Python (GIL-held) work the first time — paid here at
        # idle instead of stalling the user's click. Cached to a pickle after,
        # so later launches warm in <100ms. Deferred to idle so it doesn't
        # compete with the initial chapter render.
        GLib.idle_add(self._prewarm_cross_refs)
        # The menu's dot, from the list the Module Manager last saved; the
        # packs' part is read again, as a new app can expect a newer pack.
        updates.listen(self._show_updates)
        self._show_updates()
        GLib.idle_add(updates.note_packs)      # returns None: runs once
        # Surface a failed annotation write as a toast — otherwise the
        # in-memory change would quietly disappear on the next launch.
        annotations.set_save_error_handler(
            lambda: GLib.idle_add(
                self._toast,
                _("Couldn't save your annotation — check disk space or "
                  "permissions. The change may be lost when you quit.")))
        # Same treatment for the other user-authored stores: a dropped write
        # should be visible, not a silent loss on next launch.
        journal.set_save_error_handler(
            lambda: GLib.idle_add(
                self._toast,
                _("Couldn't save your journal entry — check disk space or "
                  "permissions. The change may be lost when you quit.")))
        sermons.set_save_error_handler(
            lambda: GLib.idle_add(
                self._toast,
                _("Couldn't save your sermon — check disk space or "
                  "permissions. The change may be lost when you quit.")))
        bookmarks.set_save_error_handler(
            lambda: GLib.idle_add(
                self._toast,
                _("Couldn't save your bookmark — check disk space or "
                  "permissions. The change may be lost when you quit.")))
        reading_plans.set_save_error_handler(
            lambda: GLib.idle_add(
                self._toast,
                _("Couldn't save reading-plan progress — check disk space or "
                  "permissions. The change may be lost when you quit.")))

    def open_reference(self, ref):
        """Go to a reference sent from outside — a `bible:` link, at launch
        or while the window is already open. Bad refs silently no-op."""
        result = self._parse_jump(ref)
        if result:
            book, chapter, verse = result
            GLib.idle_add(lambda: (self._go_to(book, chapter, verse), False)[1])

    def _show_updates(self):
        """The dot on the menu and the count on its Modules row."""
        n = len(updates.pending())
        self._update_dot.set_visible(n > 0)
        set_accessible_label(
            self._burger_btn,
            ngettext('Menu, {n} update available',
                     'Menu, {n} updates available', n).format(n=n)
            if n else _('Menu'))
        label = getattr(self, '_updates_label', None)
        if label is not None:
            label.set_label(ngettext('{n} update', '{n} updates', n).format(n=n))
            label.set_visible(n > 0)

    def _prewarm_cross_refs(self):
        import open_data
        if open_data.has_cross_refs():
            threading.Thread(
                target=open_data.warm_cross_refs, daemon=True).start()
        return GLib.SOURCE_REMOVE

    def _warn_on_load_failures(self):
        failed = []
        if settings.load_failed():
            failed.append(_('settings'))
        if annotations.load_failed():
            failed.append(_('annotations'))
        if journal.load_failed():
            failed.append(_('journal'))
        if sermons.load_failed():
            failed.append(_('sermons'))
        if bookmarks.load_failed():
            failed.append(_('bookmarks'))
        if reading_plans.load_failed():
            failed.append(_('reading plans'))
        if module_positions.load_failed():
            failed.append(_('reading positions'))
        if failed:
            names = ', '.join(failed)
            self._toast(
                _("Couldn't read {names}.json — using defaults. "
                  "Your file is preserved; rename to recover.").format(names=names))
        return GLib.SOURCE_REMOVE

    def _build_ui(self):
        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)
        self._toolbar_view = toolbar_view

        self._build_header(toolbar_view)
        self._build_panes()
        self._build_side_panels()
        overlay = self._build_reading_overlay()
        self._assemble_layout(toolbar_view, overlay)
        self._install_breakpoints()
        self._install_window_controllers()
        self._update_ref_label(*self._current_loc)
        for pane in (self.pane1, self.pane2):
            pane.on_place_changed = self._on_pane_place_changed
            pane.on_shown = self._sync_bookmark_btn
            pane.on_open_bookmarks = self._show_bookmarks
        self._sync_bookmark_btn()
        # With a resource in each pane the header names the one in use, so
        # it follows the focus from one pane to the other.
        self._pane_last_in_view = self._pane_in_view()
        self.connect('notify::focus-widget', self._on_focus_moved)

    def _on_pane_place_changed(self):
        self._update_ref_label(*self._current_loc)
        self._update_fnote_sensitivity()
        self._sync_bookmark_btn()

    def _on_focus_moved(self, *_a):
        pane = self._pane_in_view()
        if pane is not self._pane_last_in_view:
            self._pane_last_in_view = pane
            self._update_ref_label(*self._current_loc)
            self._sync_bookmark_btn()

    def _build_header(self, toolbar_view):
        """The header bar: navigation on the left, reading tools on the right."""
        header = Adw.HeaderBar()
        header.add_css_class('scriptura-header')
        # Flat header so it blends into the window background — the toolbar and
        # the two pane headers read as one calm band (Apple-Books style).
        header.add_css_class('flat')
        self._header = header
        # Its own provider, for the Today dress below. Above the app's own
        # sheet, which sets .scriptura-header at APPLICATION priority.
        self._header_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._header_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        toolbar_view.add_top_bar(header)

        # ── Left: burger + back/forward + navigation ──────────────────────────
        burger_btn = Gtk.Button()
        burger_btn.set_tooltip_text(_('Menu'))
        set_accessible_label(burger_btn, _('Menu'))
        burger_btn.add_css_class('flat')
        burger_btn.add_css_class('header-action')
        burger_btn.connect('clicked', self._toggle_menu)
        # A dot on the menu when a text has an update, as the Modules row
        # inside says how many (decided 2026-09-25: a dot, and a line in
        # the module picker; no notification).
        burger = Gtk.Overlay()
        burger.set_child(Gtk.Image.new_from_icon_name(
            'scriptura-open-menu-symbolic'))
        self._update_dot = Gtk.Box(halign=Gtk.Align.END,
                                   valign=Gtk.Align.START)
        self._update_dot.add_css_class('update-dot')
        self._update_dot.set_can_target(False)
        burger.add_overlay(self._update_dot)
        burger_btn.set_child(burger)
        self._burger_btn = burger_btn
        header.pack_start(burger_btn)

        self._back_btn = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._back_btn.set_tooltip_text(_('Go back (Alt+[)'))
        set_accessible_label(self._back_btn, _('Go back'))
        self._back_btn.add_css_class('flat')
        self._back_btn.add_css_class('header-action')
        self._back_btn.set_sensitive(False)
        self._back_btn.connect('clicked', self._on_nav_back)
        header.pack_start(self._back_btn)

        self._fwd_btn = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        self._fwd_btn.set_tooltip_text(_('Go forward (Alt+])'))
        set_accessible_label(self._fwd_btn, _('Go forward'))
        self._fwd_btn.add_css_class('flat')
        self._fwd_btn.add_css_class('header-action')
        self._fwd_btn.set_sensitive(False)
        self._fwd_btn.connect('clicked', self._on_nav_fwd)
        header.pack_start(self._fwd_btn)

        # Recent passages (last 10 distinct book/chapter pairs, persistent
        # across sessions) now live behind the back arrow — right-click or
        # long-press it — instead of a dedicated button, for a calmer header.
        self._recent_pop = Gtk.Popover()
        self._recent_pop.set_has_arrow(True)
        self._recent_pop.set_position(Gtk.PositionType.BOTTOM)
        self._recent_pop.set_parent(self._back_btn)
        self._back_btn.set_tooltip_text(
            _('Go back (Alt+[) · right-click or hold for recent passages'))

        recent_click = Gtk.GestureClick()
        recent_click.set_button(3)  # secondary (right) button
        recent_click.connect('pressed', self._on_back_history)
        self._back_btn.add_controller(recent_click)
        recent_hold = Gtk.GestureLongPress()
        recent_hold.connect('pressed', self._on_back_history)
        self._back_btn.add_controller(recent_hold)

        # Lightweight index holders for book/chapter state — used by
        # Alt+arrow navigation and the quick-jump bar. All navigation flows
        # through _go_to(), which writes to them.
        self.book_drop = _IndexHolder(Gtk.StringList.new(BOOKS))
        self.chapter_drop = _IndexHolder(
            Gtk.StringList.new([str(i) for i in range(1, 51)]))

        # Combined Book + Chapter reference button — Apple-Books style.
        self._ref_btn = Gtk.MenuButton()
        self._ref_btn.set_always_show_arrow(True)
        self._ref_btn.add_css_class('flat')
        self._ref_btn.add_css_class('reference-title-button')
        self._ref_btn.set_tooltip_text(_('Choose passage (Ctrl+L)') + '\n'
                                       + _('Scroll to change chapter'))
        set_accessible_label(self._ref_btn, _('Choose passage'))
        self._ref_pop = Gtk.Popover()
        self._ref_pop.set_has_arrow(True)
        self._ref_btn.set_popover(self._ref_pop)
        self._ref_pop.connect('show', lambda _p: self._build_ref_popover_content())
        # Mouse wheel over the passage button cycles chapters — matches the
        # convention from native readers and browsers (scroll-over-title).
        ref_scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL)
        ref_scroll.connect('scroll', self._on_ref_btn_scroll)
        self._ref_btn.add_controller(ref_scroll)
        header.set_title_widget(self._ref_btn)

        self.lex_toggle = Gtk.ToggleButton()
        lex_lbl = Gtk.Label()
        lex_lbl.set_markup('<span size="x-large">‎א</span><span size="large">Ω</span>')
        self.lex_toggle.set_child(lex_lbl)
        self.lex_toggle.add_css_class('flat')
        self.lex_toggle.add_css_class('scriptura-lex-toggle')
        self.lex_toggle.set_tooltip_text(
            _("Greek / Hebrew lexicon — click words for definitions"))
        # The visible child is decorative glyphs (אΩ); give AT a real name.
        set_accessible_label(self.lex_toggle, _('Greek / Hebrew lexicon'))
        self.lex_toggle.connect('toggled', self._on_lex_toggle)
        # Packed into the right-hand content cluster below — it acts on the
        # displayed text, so it belongs with the reading-view controls rather
        # than the navigation buttons on the left.

        # Footnotes toggle — an italic f wearing the asterisk, print's
        # oldest footnote mark (a bare dagger was tried and reads as a +
        # in this theme's font; a bare * as "required"). Two-glyph shape
        # mirrors the אΩ toggle it's linked with. Persisted (unlike the
        # lexicon): footnotes are reading content, so the preference
        # carries across sessions.
        self.fnote_toggle = Gtk.ToggleButton()
        fn_lbl = Gtk.Label()
        # 122%/102% ≈ the x-large/large pair scaled down 15% so the pair
        # sits flush beside the אΩ toggle.
        fn_lbl.set_markup('<span size="122%"><i>f</i></span>'
                          '<span size="102%">*</span>')
        self.fnote_toggle.set_child(fn_lbl)
        self.fnote_toggle.add_css_class('flat')
        self.fnote_toggle.add_css_class('scriptura-lex-toggle')
        self.fnote_toggle.add_css_class('scriptura-fnote-toggle')
        self.fnote_toggle.set_tooltip_text(
            _("Footnotes — the translation's own notes, marked in the text"))
        set_accessible_label(self.fnote_toggle, _('Footnotes'))
        self.fnote_toggle.set_active(bool(settings.get('show_footnotes')))
        self.fnote_toggle.connect('toggled', self._on_fnote_toggle)

        # Cross-references toggle — print's reference mark (※), third of the
        # reading-tools glyphs. Persisted like footnotes: whether verse
        # clicks summon the cross-reference bar is a reading preference.
        self.xref_toggle = Gtk.ToggleButton()
        xr_lbl = Gtk.Label()
        # 150%: measured, not guessed — ※ is a light, small-on-the-em symbol,
        # and at the 122% the other two use it inked 11px against אΩ's 13,
        # reading as a speck rather than a mark. 150% is the size at which
        # its ink box matches אΩ's.
        xr_lbl.set_markup('<span size="150%">※</span>')
        self.xref_toggle.set_child(xr_lbl)
        self.xref_toggle.add_css_class('flat')
        self.xref_toggle.add_css_class('scriptura-lex-toggle')
        self.xref_toggle.set_tooltip_text(
            _('Cross-references — related verses appear when you tap a verse'))
        set_accessible_label(self.xref_toggle, _('Cross-references'))
        self.xref_toggle.set_active(bool(settings.get('show_crossrefs')))
        self.xref_toggle.connect('toggled', self._on_xref_toggle)

        # Gospel harmony toggle — a canon-table arcade (his pick, 2026-10-22;
        # four dots read as a "more" menu beside ※ and f*). Drawn: no font
        # has it. Persisted like footnotes; off until the reader asks.
        self.harmony_toggle = Gtk.ToggleButton()
        sign = Gtk.DrawingArea(content_width=17, content_height=20)
        sign.set_valign(Gtk.Align.CENTER)
        sign.set_draw_func(_draw_harmony_glyph)
        self.harmony_toggle.set_child(sign)
        self.harmony_toggle.add_css_class('flat')
        self.harmony_toggle.add_css_class('scriptura-lex-toggle')
        self.harmony_toggle.set_tooltip_text(
            _('Gospel parallels — a sign in the margin where the other '
              'Gospels tell the same event'))
        set_accessible_label(self.harmony_toggle, _('Gospel parallels'))
        self.harmony_toggle.set_active(bool(settings.get('show_harmony')))
        self.harmony_toggle.connect('toggled', self._on_harmony_toggle)

        # ── Right: search + bookmarks + view toggle ────────────────────────────
        self._bookmark_pop = None
        self._bookmark_toast = None
        self._bookmarks_gone: list[Any] = []    # what its Undo puts back
        self._bookmark_btn = Gtk.Button(icon_name='scriptura-user-bookmarks-symbolic')
        self._bookmark_btn.add_css_class('flat')
        self._bookmark_btn.add_css_class('header-action')
        self._bookmark_btn.set_tooltip_text(_('Bookmarks (Ctrl+B)'))
        set_accessible_label(self._bookmark_btn, _('Bookmarks'))
        self._bookmark_btn.connect('clicked', self._on_bookmark_clicked)
        header.pack_end(self._bookmark_btn)

        # Overflow — folds the secondary header controls (lexicon, bookmarks,
        # swap) into one popover when the window is too narrow to show them all.
        # Hidden at full width; the Adw.Breakpoint swaps it in (see
        # _install_breakpoints + _set_header_narrow).
        self._overflow_btn = Gtk.MenuButton(icon_name='scriptura-view-more-symbolic')
        self._overflow_btn.add_css_class('flat')
        self._overflow_btn.add_css_class('header-action')
        self._overflow_btn.set_tooltip_text(_('More'))
        set_accessible_label(self._overflow_btn, _('More actions'))
        self._overflow_pop = menu_popover()
        fill_on_open(self._overflow_btn, self._overflow_pop,
                     self._build_overflow_content)
        self._overflow_btn.set_visible(False)
        header.pack_end(self._overflow_btn)

        self._search_btn = search_btn = Gtk.Button(icon_name='scriptura-system-search-symbolic')
        search_btn.add_css_class('flat')
        search_btn.add_css_class('header-action')
        search_btn.set_tooltip_text(_('Search (Ctrl+F)'))
        set_accessible_label(search_btn, _('Search'))
        search_btn.connect('clicked', self._on_search_clicked)
        header.pack_end(search_btn)

        self._view_box = view_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        view_box.add_css_class('linked')
        self._btn_single = Gtk.ToggleButton(icon_name='scriptura-view-paged-symbolic')
        self._btn_single.add_css_class('header-action')
        self._btn_single.set_tooltip_text(_('Single pane'))
        set_accessible_label(self._btn_single, _('Single pane'))
        self._btn_split = Gtk.ToggleButton(icon_name='scriptura-view-dual-symbolic')
        self._btn_split.add_css_class('header-action')
        self._btn_split.set_tooltip_text(_('Split pane'))
        set_accessible_label(self._btn_split, _('Split pane'))
        self._btn_single.set_group(self._btn_split)
        # Restore saved view mode (split by default for first run).
        if settings.get('split_pane_mode'):
            self._btn_split.set_active(True)
        else:
            self._btn_single.set_active(True)
        self._btn_single.connect('toggled', self._on_view_mode)
        self._btn_split.connect('toggled', self._on_view_mode)
        view_box.append(self._btn_single)
        view_box.append(self._btn_split)
        header.pack_end(view_box)

        # Narrow-mode pane switcher — replaces the single/split toggle when the
        # window is too narrow for two panes (shown only when the user is in
        # split mode and thus has two distinct panes to flip between).
        self._narrow_switch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._narrow_switch_box.add_css_class('linked')
        self._narrow_btn1 = Gtk.ToggleButton(label='1')
        self._narrow_btn1.add_css_class('header-action')
        self._narrow_btn1.set_tooltip_text(_('Show pane 1'))
        set_accessible_label(self._narrow_btn1, _('Show pane 1'))
        self._narrow_btn2 = Gtk.ToggleButton(label='2')
        self._narrow_btn2.add_css_class('header-action')
        self._narrow_btn2.set_tooltip_text(_('Show pane 2'))
        set_accessible_label(self._narrow_btn2, _('Show pane 2'))
        self._narrow_btn2.set_group(self._narrow_btn1)
        self._narrow_btn1.set_active(True)
        self._narrow_btn1.connect('toggled', self._on_narrow_switch)
        self._narrow_btn2.connect('toggled', self._on_narrow_switch)
        self._narrow_switch_box.append(self._narrow_btn1)
        self._narrow_switch_box.append(self._narrow_btn2)
        self._narrow_switch_box.set_visible(False)
        header.pack_end(self._narrow_switch_box)

        self._swap_btn = Gtk.Button(icon_name='scriptura-object-flip-horizontal-symbolic')
        self._swap_btn.add_css_class('flat')
        self._swap_btn.add_css_class('header-action')
        self._swap_btn.set_tooltip_text(_('Swap pane modules'))
        set_accessible_label(self._swap_btn, _('Swap pane modules'))
        self._swap_btn.connect('clicked', self._on_swap_clicked)
        header.pack_end(self._swap_btn)

        # Reading-tools cluster at the inner edge of the right cluster: the
        # אΩ lexicon toggle is the anchor (the glyph is kept deliberately —
        # it names the two languages it covers, which a generic dictionary
        # icon would lose); the f* footnotes and ※ cross-references toggles
        # bloom out of their own Revealers while the pointer or keyboard
        # focus is on the cluster, and fold away after a grace period — the
        # full instrument appears only when summoned. The bloom opens
        # LEFTWARD (the revealers are packed before the anchor): the
        # cluster's right edge is pinned against the swap button, so a
        # rightward bloom would shove the anchor out from under the hovering
        # pointer. Clicking אΩ still toggles the lexicon directly; the
        # click's focus also blooms the cluster, which is the touch/keyboard
        # path to the siblings.
        #
        # The fold only takes away what is OFF. Both are persisted settings,
        # so a session can open with footnote markers already in the text;
        # hiding the control for them behind the anchor left the reader with
        # marks and no switch. A tool that is on therefore stays on show —
        # which says WHICH one, in the tool's own glyph, and needs no badge
        # on the anchor to stand for it.
        #
        # The rule is the pointer's and nothing else's: when the pointer
        # leaves, the cluster folds. Reaching leftward from אΩ to ※ never
        # trips it — the cluster is one box, so travelling between its
        # members never leaves it. Two earlier attempts to hold it open past
        # that (a click latch released by the next press elsewhere, and an
        # unconditional hold while focus sat on a bloomed member) both did
        # the same thing in practice: a click parks focus, the pointer walks
        # away, and the cluster stays open until something unrelated is
        # clicked. Keyboard focus is the one exception, below.
        # Spaced, not linked. The header's other groups (single/split, pane
        # 1/2) are `.linked` because each is one setting with a chosen
        # segment; these are three independent toggles, so they stay three
        # objects. Abutting them looked like neither: the fills touch, and
        # only the corner radii part, biting a wedge out of the band top and
        # bottom at each seam. 3px is under the header's own 6px, so the
        # three still read as one cluster.
        #
        # The gap rides on the CHIPS, not on the box: box spacing would be
        # laid out around a collapsed revealer too, so a folded-away tool
        # would leave its gap behind and the cluster's rhythm would depend
        # on which tools happen to be on.
        self._tools_revealers = []
        self._study_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        for toggle in (self.harmony_toggle, self.xref_toggle,
                       self.fnote_toggle):
            toggle.set_margin_end(3)
            revealer = Gtk.Revealer()
            revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
            revealer.set_transition_duration(motion.DURATION_SHORT)
            motion.follow_reduced_motion(revealer)
            revealer.set_child(toggle)
            # Both of what decides a folded tool's fate, watched at the
            # source: whether it is on, and whether it can do anything. An
            # f* that has just gone insensitive stops accounting for the
            # marks in the text, so it folds away with the rest.
            toggle.connect('toggled', self._apply_tools_reveal)
            toggle.connect('notify::sensitive', self._apply_tools_reveal)
            self._tools_revealers.append(revealer)
            self._study_box.append(revealer)
        self._study_box.append(self.lex_toggle)
        set_accessible_label(self._study_box, _('Reading tools'))
        self._tools_fold_timer = 0
        self._tools_bloomed = False
        self._apply_tools_reveal()
        self._tools_hover = Gtk.EventControllerMotion.new()
        self._tools_hover.connect('enter', self._tools_bloom)
        self._tools_hover.connect('leave', self._tools_arm_fold)
        self._study_box.add_controller(self._tools_hover)
        self._tools_focus = Gtk.EventControllerFocus.new()
        self._tools_focus.connect('enter', self._tools_bloom)
        self._tools_focus.connect('leave', self._tools_arm_fold)
        self._study_box.add_controller(self._tools_focus)
        # Arrow keys walk the cluster, Tab enters and leaves it whole (the
        # toolbar idiom). The bloom puts ※ and f* BEFORE the anchor in the
        # box, so plain Tab order sails forward past the two icons the
        # anchor's own focus had just revealed — they were reachable only by
        # Shift+Tab back into a cluster the reader had already left.
        tools_keys = Gtk.EventControllerKey.new()
        tools_keys.connect('key-pressed', self._on_tools_key)
        self._study_box.add_controller(tools_keys)
        header.pack_end(self._study_box)

    def _build_panes(self):
        """The two reading panes and the split that holds them."""
        # ── Panes ─────────────────────────────────────────────────────────────
        # Only modules readable in a pane (Bibles, commentaries, devotionals,
        # dictionaries) are valid here — support modules like Strong's
        # lexicons and MorphGNT live in the lexicon panel, not the pane
        # dropdown.
        import ebible_bridge as _eb
        import catena_bridge as _cat
        import content
        readable_names = content.readable_module_names()
        # SWORD-only subset for picking a default Bible/commentary pane —
        # eBible texts and the catena pack aren't default-Bible candidates.
        sword_readable = [n for n in readable_names
                          if not _eb.is_ebible_module(n)
                          and not _cat.is_catena_module(n)]

        # Pane 1 module: per-session saved → first readable module.
        # Pane 2 module: per-session saved → auto-detect any installed
        # devotional → mirror pane 1. If pane 2 ends up showing a
        # devotional on startup, we also auto-navigate pane 1 to today's
        # reading (see _startup_navigate_to_devotional_ref).
        p1_mod = settings.get('pane1_module')
        if p1_mod not in readable_names:
            # Prefer an actual Bible. The candidate list is sorted by name and
            # holds commentaries as well, so taking its first entry opened the
            # primary reading pane on whatever sorted first — a commentary,
            # in any library where one leads the alphabet.
            bibles = [n for n in sword_readable if content.kind(n) == 'bible']
            p1_mod = next(iter(bibles or sword_readable or readable_names),
                          None)

        p2_saved = settings.get('pane2_module')
        if p2_saved in readable_names:
            p2_mod = p2_saved
            self._startup_devt_module = (
                p2_saved if p2_saved in sword_readable
                and sword_bridge.is_devotional_module(p2_saved) else None
            )
        else:
            devots = sword_bridge.installed_devotional_modules()
            self._startup_devt_module = devots[0] if devots else None
            # Then a commentary, so the split opens on two different things.
            # Mirroring pane 1 is the last resort it was always used as: it
            # showed the same text twice, which reads as the split being
            # decorative. Welcome now records this pair outright — this
            # branch is for libraries built without it.
            commentary = next(
                (n for n in readable_names
                 if n != p1_mod and content.kind(n) == 'commentary'), None)
            p2_mod = self._startup_devt_module or commentary or p1_mod

        # Modules currently showing a cipher-key error toast — avoids
        # stacking duplicates across panes / re-renders.
        self._cipher_toasting = set()

        # First-run discoverability. The controller decides once-per-hint;
        # its present callback resolves _toast_overlay lazily (built below),
        # so it's safe to construct here, before the panes that fire hints.
        self._hints = onboarding.HintController(self._present_hint_toast)

        self.pane1 = BiblePane(module_name=p1_mod,
                               on_word_click=self._on_word_click,
                               on_click_outside_search=self._hide_search,
                               on_verse_select=self._on_verse_select,
                               on_word_study_navigate=self._on_word_study_nav,
                               on_toast=self._toast,
                               on_font_size_request=self._adjust_font_size,
                               on_cipher_error=self._on_cipher_error,
                               on_edit_cipher=self._show_edit_cipher_key,
                               on_modules_changed=self._on_modules_changed,
                               on_open_artifact=self._on_open_artifact,
                               on_open_lineage=self._on_open_lineage,
                               on_open_creed=self._on_open_creed,
                               on_open_dictionary=self._on_open_dictionary,
                               on_module_switched=self._on_pane_module_switched,
                               on_hint=self._hints.maybe_fire,
                               on_open_verse=self._open_verse_in_pane2,
                               on_search_query=self._search_for,
                               pane_id=1,
                               readable_names=readable_names)
        self.pane2 = BiblePane(module_name=p2_mod,
                               on_word_click=self._on_word_click,
                               on_click_outside_search=self._hide_search,
                               on_verse_select=self._on_verse_select,
                               on_word_study_navigate=self._on_word_study_nav,
                               on_toast=self._toast,
                               on_font_size_request=self._adjust_font_size,
                               on_cipher_error=self._on_cipher_error,
                               on_edit_cipher=self._show_edit_cipher_key,
                               on_modules_changed=self._on_modules_changed,
                               on_open_artifact=self._on_open_artifact,
                               on_open_lineage=self._on_open_lineage,
                               on_open_creed=self._on_open_creed,
                               on_open_dictionary=self._on_open_dictionary,
                               on_module_switched=self._on_pane_module_switched,
                               on_hint=self._hints.maybe_fire,
                               on_open_verse=self._open_verse_in_pane2,
                               on_search_query=self._search_for,
                               pane_id=2,
                               readable_names=readable_names)
        # Initial f* sensitivity for the startup modules — the pane
        # callbacks above only fire on later switches.
        self._update_fnote_sensitivity()

        # Reading a plan day: the passage lit in pane 1, the pill at its foot.
        self._plan_session: Any = None
        self._plan_pill = PlanPill(on_step=self._on_plan_step,
                                   on_close=self._end_plan_session)
        self.pane1.take_foot_pill(self._plan_pill)

        self._paned = _FractionPaned(orientation=Gtk.Orientation.HORIZONTAL,
                                     vexpand=True, hexpand=True)
        self._paned.add_css_class('main-split')
        self._paned.set_start_child(self.pane1)
        self._paned.set_end_child(self.pane2)
        # Apply restored split/single mode to the actual pane visibility.
        # The toggle button's set_active in _build_header ran before pane2
        # existed and before its 'toggled' handler was connected, so
        # without this the button would say "single" while pane2 was
        # still showing.
        self.pane2.set_visible(self._btn_split.get_active())
        self._show_split_controls(self._btn_split.get_active())
        # ProportionalPaned sets resize_start=False, resize_end=True so GTK
        # does not double-scale position on top of do_size_allocate.
        self._paned.set_shrink_start_child(False)
        self._paned.set_shrink_end_child(False)

    def _build_side_panels(self):
        """The surfaces that slide in over the reading area."""
        # ── Search overlay (Adw.OverlaySplitView, end-side sidebar) ──────────
        # Same permanently-collapsed pattern as the menu split below: the
        # panel overlays the reading area from the right with a scrim and
        # click-out dismissal, no reflow. Width is governed by the split
        # view's min/max (≈ the panel's old 420px request) and shrinks to
        # the window on ultra-narrow — the old halign-FILL sheet hack and
        # the drag-resize handle are both retired.
        self._search_panel = SearchPanel(
            on_result_clicked=self._on_search_result,
            on_close=self._hide_search,
            on_open_entry=self._open_journal_entry,
            on_open_sermon=self._open_sermon,
        )
        self._search_split = Adw.OverlaySplitView()
        # .search-split scopes the scrim-base + gizmo-silencing CSS (the
        # rounded-corner two-layer trick) — see style.css.
        self._search_split.add_css_class('search-split')
        self._search_split.set_collapsed(True)
        self._search_split.set_show_sidebar(False)
        self._search_split.set_sidebar_position(Gtk.PackType.END)
        self._search_split.set_min_sidebar_width(420)
        self._search_split.set_max_sidebar_width(460)
        self._search_split.set_sidebar(self._search_panel)

        # ── The Bible Family Tree's Card (end-side sheet, like Search) ───────
        # Opened from the module picker's info page. Its own split view so
        # it and Search keep separate state; nested inside the search split.
        self._family_card = FamilyCard(
            on_close=self._hide_family_card,
            on_open=self._family_card_open,
            on_install=self._family_card_install,
            on_compare=self._family_card_compare,
            on_show_in_family=self._family_card_show_in_family,
        )
        self._card_pane = None
        self._card_from = None
        self._card_split = Adw.OverlaySplitView()
        self._card_split.add_css_class('search-split')
        self._card_split.set_collapsed(True)
        self._card_split.set_show_sidebar(False)
        self._card_split.set_sidebar_position(Gtk.PackType.END)
        self._card_split.set_min_sidebar_width(420)
        self._card_split.set_max_sidebar_width(460)
        self._card_split.set_sidebar(self._family_card)

        # ── Quick jump overlay ────────────────────────────────────────────────
        self._jump_entry = Gtk.SearchEntry()
        self._jump_entry.set_placeholder_text(_('Go to… (e.g. John 3:16)'))
        self._jump_entry.set_size_request(320, -1)
        self._jump_entry.connect('activate', self._on_jump_activate)
        self._jump_entry.connect('stop-search', lambda _: self._hide_jump())

        jump_wrap = Gtk.Box()
        jump_wrap.set_halign(Gtk.Align.CENTER)
        jump_wrap.set_margin_top(8)
        jump_wrap.add_css_class('card')
        jump_wrap.add_css_class('jump-bar')
        jump_wrap.append(self._jump_entry)

        self._jump_revealer = Gtk.Revealer()
        self._jump_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._jump_revealer.set_transition_duration(motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._jump_revealer)
        self._jump_revealer.set_halign(Gtk.Align.CENTER)
        self._jump_revealer.set_valign(Gtk.Align.START)
        self._jump_revealer.set_child(jump_wrap)

        # ── App menu panel (Adw.OverlaySplitView sidebar) ─────────────────────
        # CSS for .jump-bar, .reading-exit-btn, .bible-view, .lex-panel /
        # .ws-panel, .appearance-card, and .plan-today lives in
        # data/style.css (loaded once at startup by styles.load_app_css
        # from main.py).
        #
        # Kept permanently *collapsed*: the sidebar presents as an overlay
        # above the reading area (with a scrim and click-out dismissal), so
        # opening the menu never reflows the reading column — same surface
        # semantics as the old SLIDE_RIGHT Revealer, with native motion and
        # edge-swipe gestures for free. Trade accepted: the old drag-resize
        # handle is gone (OSV sidebars aren't user-resizable; width is pinned
        # around the previous 340px default).
        self._menu_split = Adw.OverlaySplitView()
        # .menu-split scopes the CSS that re-applies the house floating-card
        # chrome (rounded right edge + hairline) to the sidebar pane — see
        # the overlay-split-view rules in style.css.
        self._menu_split.add_css_class('menu-split')
        self._menu_split.set_collapsed(True)
        self._menu_split.set_show_sidebar(False)
        self._menu_split.set_min_sidebar_width(340)
        # This width has to clear the panel's content minimum PLUS the
        # scrollbar's gutter — the body scrolls with `overlay_scrolling(False)`,
        # so the scrollbar takes ~24px of its own and the viewport is handed
        # the rest. It did not clear it: the body's minimum was exactly 400,
        # the viewport got 384, and the overflow came off the right edge —
        # every card in this panel lost its right rounded corners and sat
        # flush against the gutter, in EVERY language, for as long as the
        # gutter has been reserved. The left corners stayed round, which is
        # what made it read as a clipping bug rather than a width one.
        #
        # Fixed at the other end: the font DropDown's label now ellipsizes, so
        # the body's minimum is 342 and the viewport's 395 has room to spare.
        # If a row ever pushes that minimum past ~375 again, the corners are
        # the first thing to go — and the measurement, not the look, is what
        # tells you: viewport allocation against viewport minimum.
        self._menu_split.set_max_sidebar_width(400)
        # The panel itself (~80 ms of widgets) is built lazily after first
        # paint — see _ensure_menu_panel; an idle kicks it off so it's
        # ready long before the user can reach the menu button.
        self._menu_panel_built = False
        # (row, reason label) for the two controls that need a module which
        # marks its sections; refreshed whenever the menu opens.
        self._section_rows = []
        GLib.idle_add(self._ensure_menu_panel)

        # ── Cross-reference panel ─────────────────────────────────────────────
        self._crossref_panel = CrossRefPanel(
            on_ref_clicked=self._on_crossref_clicked,
            on_close=self._hide_crossref,
            on_ref_menu=self._show_crossref_menu,
            on_open_verse=lambda *ref: self._open_beside(
                self._pane_in_view(), *ref),
            on_open_article=lambda module, key: self._on_open_dictionary(
                self._pane_in_view(), module, key),
            verse_module=lambda: self._pane_in_view()._peek._quoted_bible(),
        )
        self._crossref_revealer = Gtk.Revealer()
        self._crossref_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self._crossref_revealer.set_transition_duration(motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._crossref_revealer)
        self._crossref_revealer.set_child(self._crossref_panel)

    def _build_reading_overlay(self):
        """The reading area and everything that floats above it."""
        # The paned + side overlays live inside the toast overlay so
        # toasts float above the reading area; the cross-ref bar sits
        # outside the toast overlay so toasts don't paint over it when
        # both are visible.
        overlay = Gtk.Overlay(vexpand=True, hexpand=True)
        overlay.set_child(self._paned)
        self._build_pane_grip(overlay)

        # ── Exit-reading-mode affordance ─────────────────────────────────────
        # Floats a small circular X at top-center after the cursor hovers in
        # the top "hot zone" for 2s while reading mode is on. Gives users an
        # obvious way out without relying on remembering Esc / F11.
        self._exit_reading_btn = Gtk.Button(icon_name='scriptura-window-close-symbolic')
        self._exit_reading_btn.add_css_class('circular')
        self._exit_reading_btn.add_css_class('reading-exit-btn')
        self._exit_reading_btn.set_tooltip_text(_('Exit reading mode'))
        set_accessible_label(self._exit_reading_btn, _('Exit reading mode'))
        self._exit_reading_btn.connect(
            'clicked', lambda _b: self._set_reading_mode(False))

        self._exit_reading_revealer = Gtk.Revealer()
        self._exit_reading_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._exit_reading_revealer.set_transition_duration(motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._exit_reading_revealer)
        self._exit_reading_revealer.set_halign(Gtk.Align.CENTER)
        self._exit_reading_revealer.set_valign(Gtk.Align.START)
        self._exit_reading_revealer.set_margin_top(6)
        self._exit_reading_revealer.set_child(self._exit_reading_btn)
        self._exit_reading_revealer.set_reveal_child(False)
        overlay.add_overlay(self._exit_reading_revealer)

        # Presentation surface — an opaque fullscreen page laid over the reading
        # panes. Hidden until F5 / present mode; covers the panes so exiting is
        # just a hide (the reading view underneath is never torn down).
        self._present_view = PresentView(on_cross=self._present_cross)
        self._present_view.set_visible(False)
        overlay.add_overlay(self._present_view)
        self._build_present_controls(overlay)

        # Today page (opt-out via the menu's "Open to Today" switch): a calm
        # pre-reading landing laid over the panes, shown once per session at
        # open and dismissed by Esc or any action. Built only when it will
        # show; a `bible:` URI launch skips it (the user asked for a verse).
        self._today_view = None
        self._today_revealer = None
        self._today_leaving = None
        if settings.get('open_to_today') and not self._startup_ref:
            from today_page import TodayView
            self._today_view = TodayView(
                on_begin=self._on_today_begin,
                on_continue=self._on_today_continue,
                on_choose_plans=self._on_today_choose_plans,
                on_listen=self._on_today_listen,
                on_write=self._write_about_today,
                on_add_daily=self._on_today_add_daily,
                on_add_bible=self._on_today_add_bible,
                on_open_ref=self._on_today_ref,
                on_sermon=self._on_today_sermon)
            # A fade, not a slide. A revealer slides by growing its child
            # (height / progress), and an overlay child fills the window, so
            # the "slide" held its box and stretched the page inside it:
            # measured 714 -> 2,147,483,647px in twelve frames, the parchment
            # drawn out into streaks and the words carried off the top. A
            # fade keeps the page its own size. It stays under Reduce motion
            # too, which asks for slides to go and lets fades remain.
            self._today_revealer = Gtk.Revealer()
            self._today_revealer.set_transition_type(
                Gtk.RevealerTransitionType.CROSSFADE)
            self._today_revealer.set_transition_duration(motion.DURATION_STANDARD)
            self._today_revealer.set_child(self._today_view)
            self._today_revealer.set_reveal_child(True)
            overlay.add_overlay(self._today_revealer)

        # The quick-jump bar sits on top of every other overlay — including the
        # opaque presentation surface — so Ctrl+L is never occluded (added here,
        # after the present view, because Gtk.Overlay z-order follows add order).
        overlay.add_overlay(self._jump_revealer)

        # Attach the motion controller to the window itself so that the
        # event reaches us regardless of which child widget (TextView,
        # Paned divider, scrollbars) the cursor is currently over. We also
        # listen for `enter` so the first entry into the hot zone counts,
        # not only subsequent movement.
        self._reading_overlay_for_motion = overlay  # stash for coord remap
        # (named reading_motion, not `motion` — that shadows the motion-tokens
        # module for this whole function scope)
        reading_motion = Gtk.EventControllerMotion.new()
        reading_motion.connect('motion', self._on_reading_mouse_motion)
        reading_motion.connect('enter', self._on_reading_mouse_motion)
        reading_motion.connect('leave', lambda _c: self._reading_hide_exit_btn())
        self.add_controller(reading_motion)
        return overlay

    def _assemble_layout(self, toolbar_view, overlay):
        """Nest the overlays into the window, one edge per split view."""
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.add_css_class('over-reading')
        self._toast_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), self._toast_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self._toast_overlay.set_child(overlay)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        main_box.append(self._toast_overlay)
        main_box.append(self._crossref_revealer)
        # Both sidebars slide over everything below the header (reading
        # area, side overlays, cross-ref bar): the search split wraps the
        # content stack, and the menu split wraps the search split — two
        # nested overlay views, one per edge.
        self._card_split.set_content(main_box)
        self._search_split.set_content(self._card_split)
        self._menu_split.set_content(self._search_split)
        toolbar_view.set_content(self._menu_split)

    def _install_breakpoints(self):
        # Adaptive layout via two breakpoints (thresholds are easy to tune):
        #  • ≤850px — the full header no longer fits, so fold the secondary
        #    controls (lexicon/bookmark/swap) into the overflow ⋯ menu.
        #  • ≤680px — two reading panes get too cramped, so also collapse to
        #    one (with a 1/2 switcher).
        # Adw applies only ONE breakpoint at a time (the last-added match), so
        # we don't drive state from each breakpoint's apply/unapply — that
        # would unapply the header breakpoint the moment the panes one kicks
        # in. Instead we watch `current-breakpoint` and set the full state for
        # whichever is active (panes added last → wins at the narrowest band).
        # Grip/gutters/cards and the user's wide-mode split choice are
        # untouched — only visibility flips.
        self._bp_header = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 850px'))
        self.add_breakpoint(self._bp_header)
        self._bp_panes = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 680px'))
        self.add_breakpoint(self._bp_panes)
        #  • ≤600px — ultra-narrow desktop: fold the *rest* of the chrome
        #    (back/forward, search, the pane switcher) into ⋯ too, leaving only
        #    the menu, passage title, one ⋯, and the system buttons, and tighten
        #    the reading margins. Chrome loses so the text never clips.
        #    This kicks in *above* the ~572px floor of the band-above so there's
        #    no dead range that clips between the two working layouts: the
        #    overflow/panes header can't shrink past ~572, so ultra must take
        #    over before the window reaches it.
        self._bp_ultra = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 600px'))
        self.add_breakpoint(self._bp_ultra)
        self.connect('notify::current-breakpoint', self._on_breakpoint_changed)

    def _install_window_controllers(self):
        """Actions, contextual keys, and the two window-state signals."""
        # Global shortcuts are GActions with accelerators (see
        # _install_actions). Their accelerators are dispatched by GTK's
        # global-scope shortcut controller, which fires regardless of which
        # widget is focused — and even when nothing is focused. That focus
        # independence is the whole point: a window-level EventControllerKey
        # only sees keys while a focus widget exists, so on Wayland a NULL
        # focus (fresh launch, resume, a popover closing) used to leave every
        # shortcut silently dead.
        self._install_actions()

        # Only the genuinely contextual keys stay on a key controller:
        # Escape (dismiss whichever overlay is open) and Home/End (first /
        # last verse, suppressed inside text inputs). CAPTURE phase so the
        # window sees Escape before a focused search entry swallows it.
        key_controller = Gtk.EventControllerKey.new()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect('key-pressed', self._on_key_press)
        self.add_controller(key_controller)

        # A mouse's side buttons go back and forward through history, as in
        # a browser or Files. One gesture per button, so no other click is
        # ever looked at.
        for button in (self._MOUSE_BACK, self._MOUSE_FORWARD):
            side = Gtk.GestureClick(button=button)
            side.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            side.connect('pressed', self._on_side_button)
            self.add_controller(side)

        # Start with the reading view focused so the contextual keys above
        # work from launch (and the app opens in a sensible state) rather
        # than only after the user's first click. One-shot on first map.
        self.connect('map', self._on_first_map)

        # After the compositor suspends/resumes — or the window sits
        # backgrounded for a long time — GTK4-on-Wayland can leave allocations
        # queued while the frame clock was paused (e.g. a just-revealed
        # lexicon panel) unflushed. Manually toggling the split view "fixes"
        # it by forcing a relayout; run that same relayout automatically on
        # reactivation. (Shortcuts no longer depend on this — they're actions.)
        self.connect('notify::is-active', self._on_active_changed)

    # ── Keyboard shortcuts ────────────────────────────────────────────────────

    def _install_actions(self):
        """Register the global shortcuts as window GActions with accelerators.

        Action accelerators dispatch focus-independently (GTK runs them via a
        global-scope shortcut controller), which is why these survive a NULL
        focus where a window-level key controller would not. The displayed
        accelerators in the Keyboard Shortcuts dialog are read back from the
        map registered here, so the two can't drift."""
        app = self.get_application()
        # (action name, accelerators, handler)
        specs = [
            ('zoom-in',  ['<Ctrl>plus', '<Ctrl>equal', '<Ctrl>KP_Add'],
             lambda: self._zoom(1)),
            ('zoom-out', ['<Ctrl>minus', '<Ctrl>KP_Subtract'],
             lambda: self._zoom(-1)),
            ('goto',     ['<Ctrl>l'], self._show_jump),
            ('search',   ['<Ctrl>f'], lambda: self._on_search_clicked(None)),
            ('search-next', ['F3'], lambda: self._step_search_result(prev=False)),
            ('search-prev', ['<Shift>F3'], lambda: self._step_search_result(prev=True)),
            ('reading-mode', ['F11'], self._toggle_reading_mode),
            ('present-mode', ['F5'], self._toggle_present_mode),
            ('focus-pane-1', ['<Ctrl>1'], self.pane1.grab_content_focus),
            ('focus-pane-2', ['<Ctrl>2'], self._focus_pane2),
            ('focus-other-pane', ['<Ctrl>Tab'], self._focus_other_pane),
            # Not Ctrl+Alt+arrows: GNOME takes those for switching
            # workspaces, so the app would never see them. Alt+arrows are
            # the chapter keys below; brackets are this view's other
            # "move" family (bare: sense-unit, Ctrl: the split).
            ('go-back', ['<Alt>bracketleft'], lambda: self._on_nav_back(None)),
            ('go-forward', ['<Alt>bracketright'],
             lambda: self._on_nav_fwd(None)),
            ('prev-chapter', ['<Alt>Left'], self._go_prev_chapter),
            ('next-chapter', ['<Alt>Right'], self._go_next_chapter),
            ('prev-book', ['<Alt>Up'], self._go_prev_book),
            ('next-book', ['<Alt>Down'], self._go_next_book),
            # The passage actions. Everything here also sits in the study
            # menu, which until now was the only way to reach any of it —
            # right-click a verse or do without. These three are the ones a
            # reader arrives at the keyboard already expecting.
            ('print-passage', ['<Ctrl>p'], self._print_passage),
            ('export-passage', ['<Ctrl>e'], self._export_passage),
            ('compare-verse', ['<Ctrl><Shift>c'], self._compare_verse),
            ('bookmark', ['<Ctrl>d'], self._bookmark_here),
            ('bookmarks', ['<Ctrl>b'], self._show_bookmarks),
            ('annotations', ['<Ctrl>j'], self._open_annotations),
            ('write-entry', ['<Ctrl><Shift>j'], self._write_about_here),
            ('write-sermon', ['<Ctrl><Shift>m'], self._sermon_about_here),
            ('show-help-overlay', ['<Ctrl>question'], self._open_shortcuts_dialog),
            ('preferences', ['<Ctrl>comma'], self._open_preferences),
            # The keyboard alternative to dragging the split grip. Ctrl is
            # free here: the verse cursor hands every Ctrl combination back
            # to the window, and bare brackets already mean "move by unit",
            # so Ctrl+brackets reads as moving the boundary itself.
            ('split-narrow', ['<Ctrl>bracketleft'],
             lambda: self._nudge_split(-0.05)),
            ('split-widen', ['<Ctrl>bracketright'],
             lambda: self._nudge_split(0.05)),
            ('split-even', ['<Ctrl>backslash'],
             lambda: self._nudge_split(None)),
        ]
        self._action_accels = {}
        for name, accels, handler in specs:
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda _a, _p, h=handler: h())
            self.add_action(action)
            app.set_accels_for_action(f'win.{name}', accels)
            self._action_accels[name] = accels

    def _focus_pane2(self):
        if self.pane2.get_visible():
            self.pane2.grab_content_focus()

    def _nudge_split(self, delta):
        """Step the divider, or even it up when `delta` is None.

        Silent when there is no second pane on screen — there is no
        boundary to move, and announcing one would be a lie."""
        if not self.pane2.get_visible():
            return
        if delta is None:
            self._paned.set_fraction(0.5)
        else:
            self._paned.nudge_fraction(delta)

    def _on_first_map(self, *_args):
        if getattr(self, '_did_initial_focus', False):
            return
        self._did_initial_focus = True
        self.pane1.view.grab_focus()

    def _on_key_press(self, controller, keyval, keycode, state):
        # A dialog (Preferences, About, Tips, Shortcuts) lives inside this
        # window, so this CAPTURE controller saw its keys first: Escape shut
        # the Today page behind Preferences and left the dialog open, and in
        # presentation Space turned a slide instead of a switch. The dialog
        # owns the keyboard while it is up.
        if self.get_visible_dialog() is not None:
            return False
        alt  = bool(state & Gdk.ModifierType.ALT_MASK)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)

        if keyval == Gdk.KEY_Escape:
            if self.pane1.dismiss_dict_peek() or self.pane2.dismiss_dict_peek():
                return True
            if self._jump_revealer.get_reveal_child():
                self._hide_jump()
                return True
            if self._search_split.get_show_sidebar():
                self._hide_search()
                return True
            if self._card_split.get_show_sidebar():
                self._hide_family_card()
                return True
            if self._menu_split.get_show_sidebar():
                self._menu_split.set_show_sidebar(False)
                return True
            if self._today_revealer is not None:
                self._dismiss_today()
                return True
            if getattr(self, '_present_mode', False):
                self._set_present_mode(False)
                return True
            if getattr(self, '_reading_mode', False):
                self._set_reading_mode(False)
                return True
            if self._plan_session is not None:
                self._end_plan_session()
                return True
            return False

        # Presentation stepping: while presenting, the passage is paged and
        # these keys walk it. Gate on the jump bar being closed (the only text
        # entry over the surface — Ctrl+L) rather than on focus, so stepping
        # works regardless of which widget holds focus, and only pauses while
        # you're actually typing a reference.
        if (getattr(self, '_present_mode', False) and not alt
                and not self._jump_revealer.get_reveal_child()):
            pv = self._present_view
            # Size nudge honours both plain +/- and the universal Ctrl +/- zoom
            # idiom, so it fires whether or not Ctrl is held.
            if keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                pv.bump_size(1)
                return True
            if keyval in (Gdk.KEY_minus, Gdk.KEY_underscore,
                          Gdk.KEY_KP_Subtract):
                pv.bump_size(-1)
                return True
            # Stepping / granularity are plain (unmodified) keys, so Ctrl+F,
            # Ctrl+L, Ctrl+1/2 etc. still pass through in present mode.
            if not ctrl:
                action = None
                if keyval in (Gdk.KEY_Right, Gdk.KEY_space, Gdk.KEY_Page_Down):
                    action = pv.step_next
                elif keyval in (Gdk.KEY_Left, Gdk.KEY_Page_Up):
                    action = pv.step_prev
                elif keyval == Gdk.KEY_Home:
                    action = pv.step_home
                elif keyval == Gdk.KEY_End:
                    action = pv.step_end
                elif keyval in (Gdk.KEY_v, Gdk.KEY_V):
                    action = pv.toggle_granularity
                elif keyval in (Gdk.KEY_p, Gdk.KEY_P):
                    self._present_toggle_parallel(not pv.parallel)
                    return True
                if action is not None:
                    action()
                    # Keep the strip's toggles in sync (e.g. after 'v'); the
                    # strip itself is shown by pointer position, not keys.
                    self._sync_present_controls()
                    return True

        # Home / End jump to first / last verse of current chapter — but
        # only when focus isn't on a text input, so typing in the search
        # bar / jump bar / tag entry still works normally.
        if keyval in (Gdk.KEY_Home, Gdk.KEY_End) and not (ctrl or alt):
            if not self._focus_is_text_input():
                book, ch = self._current_loc
                if keyval == Gdk.KEY_Home:
                    target_v = 1
                else:
                    try:
                        target_v = sword_bridge.verse_count_in(
                            self._book_module(book), book, ch)
                    except Exception:
                        _log.exception('verse count of %s %s failed', book, ch)
                        target_v = 1
                self._go_to(book, ch, target_v, record=False)
                return True

        return False

    def _on_active_changed(self, *_args):
        """Flush layout deferred while the frame clock was paused (suspend /
        resume / long idle). See the connect() comment in
        _install_window_controllers. This is
        what the manual split-view toggle was doing to bring the lexicon
        panel (and the pane's click gestures) back to life."""
        if not self.is_active():
            return
        self.queue_resize()
        # Left open overnight, Today still showed yesterday. Not while its
        # reading plays: the player holds the day it started on.
        player = getattr(self, '_today_player', None)
        if (self._today_view is not None
                and self._today_set_for != self._today_hour()
                and not (player is not None and player.playing)
                and not getattr(self, '_today_fetching', False)):
            self._populate_today()

    def _focus_is_text_input(self):
        f = self.get_focus()
        if f is None:
            return False
        if isinstance(f, Gtk.Editable):
            return True
        if isinstance(f, Gtk.TextView) and f.get_editable():
            return True
        return False

    def _pane_in_view(self):
        """The focused pane, or the last visible pane used by the reader.

        The same focus walk `_focus_other_pane` does — a pane is not the
        focused widget itself, the text view inside it is.
        """
        f = self.get_focus()
        while f is not None:
            if f is self.pane1 or f is self.pane2:
                return f
            f = f.get_parent()
        last = getattr(self, '_pane_last_in_view', None)
        if last is not None and last.get_visible():
            return last
        return self.pane1 if self.pane1.get_visible() else self.pane2

    def _focus_other_pane(self):
        f = self.get_focus()
        while f is not None:
            if f is self.pane1:
                target = self.pane2 if self.pane2.get_visible() else self.pane1
                target.grab_content_focus()
                return
            if f is self.pane2:
                self.pane1.grab_content_focus()
                return
            f = f.get_parent()
        # No pane focused yet — go to pane1 by default
        self.pane1.grab_content_focus()

    def _step_search_result(self, prev=False):
        """F3 / Shift+F3 — step through results.
        Priority:
          1. A search panel that is currently visible AND has results.
          2. Otherwise, any surface that still has cached results from a
             previous search — so F3 keeps working after the panel is
             dismissed (e.g. by clicking a row, which auto-closes the
             window panel)."""
        active = self._pane_in_view()
        panes = (active, self.pane2 if active is self.pane1 else self.pane1)
        # Visible-panel priority pass.
        if (self._search_split.get_show_sidebar()
                and getattr(self._search_panel, '_results', None)):
            self._search_panel.step_result(prev=prev)
            return
        if getattr(active, '_is_genbook', False) and active._pane_search_rev.get_reveal_child():
            active.step_pane_search_result(prev=prev)
            return
        for pane in panes:
            if (pane._pane_search_rev.get_reveal_child()
                    and pane._pane_search_results):
                pane.step_pane_search_result(prev=prev)
                return

        # Fallback: closed panel, but results still cached. Re-reveal the
        # window panel so the user can see the count label update; pane
        # results just keep stepping silently.
        if getattr(self._search_panel, '_results', None):
            self._search_split.set_show_sidebar(True)
            self._search_panel.step_result(prev=prev)
            return
        for pane in panes:
            if pane._pane_search_results:
                pane.step_pane_search_result(prev=prev)
                return
        # No cached results at all — surface a hint so the user knows F3
        # fired but had nothing to step through (also useful for debugging:
        # if you see this toast, the key reached the handler).
        self._toast(_('No active search — Ctrl+F to search'))

    # ── Central navigation ────────────────────────────────────────────────────

    # ── Navigation (delegated to NavigationController; see navigation.py) ─────
    @property
    def _current_loc(self):
        return self._nav._current_loc

    @_current_loc.setter
    def _current_loc(self, value):
        self._nav._current_loc = value

    @property
    def _nav_back(self):
        return self._nav._nav_back

    @property
    def _nav_fwd(self):
        return self._nav._nav_fwd

    def nav_books(self):
        return self._nav.nav_books()

    def _sync_nav_books(self):
        self._nav._sync_nav_books()

    def _book_module(self, book):
        return self._nav._book_module(book)

    def _go_to(self, book, chapter, verse=None, record=True):
        self._nav._go_to(book, chapter, verse, record)

    def _go_prev_chapter(self):
        self._nav._go_prev_chapter()

    def _go_next_chapter(self):
        self._nav._go_next_chapter()

    def _go_prev_book(self):
        self._nav._go_prev_book()

    def _go_next_book(self):
        self._nav._go_next_book()

    _MOUSE_BACK = 8
    _MOUSE_FORWARD = 9

    def _on_side_button(self, gesture, *_args):
        if gesture.get_current_button() == self._MOUSE_BACK:
            self._on_nav_back(None)
        else:
            self._on_nav_fwd(None)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_nav_back(self, btn):
        self._nav._on_nav_back(btn)

    def _on_nav_fwd(self, btn):
        self._nav._on_nav_fwd(btn)

    def _load_all_panes(self, target_verse=None, from_uri=False):
        self._nav._load_all_panes(target_verse=target_verse, from_uri=from_uri)

    def _update_ref_label(self, book, chapter):
        self._nav._update_ref_label(book, chapter)

    def _build_ref_popover_content(self):
        self._nav._build_ref_popover_content()

    def _on_back_history(self, gesture, *args):
        self._nav._on_back_history(gesture, *args)

    def _on_ref_btn_scroll(self, ctrl, dx, dy):
        return self._nav._on_ref_btn_scroll(ctrl, dx, dy)

    def _startup_navigate_to_devotional_ref(self, devt_module):
        """Background thread: parse today's devotional, navigate pane1 to its passage."""
        import datetime as _dt
        date_obj = _dt.date.today()
        def go_quiet(book, chapter, verse):
            # Programmatic — must not dismiss the Today page above it.
            self._today_suppress = True
            try:
                self._go_to(book, chapter, verse, record=False)
            finally:
                self._today_suppress = False
            return GLib.SOURCE_REMOVE

        def arrived(result):
            if result:
                go_quiet(*result)

        tasks.submit(
            key='startup-devotional-ref',
            work=lambda _t: daily_readings.parse_devotional_refs(
                daily_readings.get_devotional_raw(devt_module, date_obj)),
            apply=arrived,
            on_error=lambda _e: None)

    # ── Font size ─────────────────────────────────────────────────────────────

    def _zoom(self, sign):
        """Ctrl with plus or minus: the Family's drawing where that is what
        the reader is in, else the reading text."""
        pane = self._pane_in_view()
        if pane._is_family and pane._family_tree.can_zoom():
            pane._family_tree.zoom_step(sign)
            return
        self._adjust_font_size(float(sign))

    def _adjust_font_size(self, delta):
        new_size = max(8.0, min(26.0, settings.get('font_size') + delta))
        settings.put('font_size', new_size)
        self.pane1.set_appearance(font_size=new_size)
        self.pane2.set_appearance(font_size=new_size)
        import writing_page
        writing_page.refresh_writing_style()
        if hasattr(self, '_size_scale'):
            # Sync the slider without re-firing _on_appear_size, which would
            # redundantly re-apply and re-save the same value.
            self._size_scale.handler_block(self._size_scale_handler)
            self._size_scale.set_value(new_size)
            self._size_scale.handler_unblock(self._size_scale_handler)
            self._size_val_lbl.set_text(f'{new_size:.0f}pt')

    # ── Overlays (delegated to OverlayManager; see overlays.py) ──────────────
    def _show_jump(self):
        self._overlays._show_jump()

    def _hide_jump(self):
        self._overlays._hide_jump()

    def _on_jump_activate(self, entry):
        self._overlays._on_jump_activate(entry)

    def _parse_jump(self, text):
        return self._overlays._parse_jump(text)

    def _ensure_menu_panel(self):
        return self._overlays._ensure_menu_panel()

    def _toggle_menu(self, btn):
        self._overlays._toggle_menu(btn)

    def _on_search_clicked(self, btn):
        pane = self._pane_in_view()
        if pane.get_visible() and pane._is_genbook:
            self._overlays._close_other_overlays()
            pane._search.button.set_active(True)
            pane._search._entry.grab_focus()
            return
        self._overlays._on_search_clicked(btn)

    def _hide_search(self):
        self._overlays._hide_search()

    # ── The Bible Family Tree's Card ──────────────────────────────────────────

    def show_family_card(self, node_id, pane):
        """Open the Card on one Bible, for the pane it was asked from.

        From the Line, the Card acts on the Bible beside it: Open goes to the
        other pane when one is showing, and Compare needs a verse, so it is
        offered only when there is a Bible pane to compare from, and one
        with verses: beside an interlinear it only said to choose one."""
        bible_pane, reading, open_here = pane, pane.module, True
        if pane._is_family:
            other = self.pane2 if pane is self.pane1 else self.pane1
            shown = other.get_visible() and not other._is_family
            bible_pane = other if shown else None
            reading = pane._family_tree.reading_module() or ''
            open_here = not shown
        self._card_pane = bible_pane or pane
        self._card_from = pane
        self._family_card.show(
            node_id, pane._names, reading, open_here=open_here,
            can_compare=(bible_pane is not None
                         and bible_pane._is_verse_navigable()),
            from_family=pane._is_family
            and pane._family_tree.showing_family())
        self._card_split.set_show_sidebar(True)
        self._family_card.focus_start()

    def _hide_family_card(self):
        self._card_split.set_show_sidebar(False)
        # Back where the reader was: the Line's row, or the page.
        src = self._card_from
        if src is not None and src._is_family:
            src._family_tree.focus_last()
        elif src is not None:
            src.view.grab_focus()

    def _family_card_open(self, module):
        pane = self._card_pane
        self._hide_family_card()
        if pane is not None and module != pane.module:
            pane._apply_module_change(module)

    def _family_card_install(self, query):
        self._hide_family_card()
        self.open_bibles(query)

    def open_bibles(self, query=''):
        """The Module Manager on its Bibles tab, `query` in its search. An
        empty search shows the interlinears pinned at its top."""
        self._on_modules_clicked(None)
        self._modules_win.search_bibles(query)

    def _family_pane_for(self, src):
        """Where to show a Bible in the Family Tree, asked from `src`: the
        Family Tree already showing if there is one, else the other pane
        when two are open, else `src` itself, which the Family Tree then
        marks as the Bible left. Turned to the Family Tree if need be."""
        other = self.pane2 if src is self.pane1 else self.pane1
        if src._is_family:
            pane = src
        elif other.get_visible():
            pane = other
        else:
            pane = src
        if not pane._is_family:
            import bible_family
            pane._apply_module_change(bible_family.MODULE_KEY)
        return pane

    def _family_card_show_in_family(self, node_id):
        """Show the Card's Bible in the Family."""
        src = self._card_from
        self._card_from = None      # the keyboard goes to the Bible shown
        self._hide_family_card()
        self._family_pane_for(src)._family_tree.show_node(node_id)

    def _manager_show_in_family(self, node_id):
        """The Card's Show in the Family, from the Module Manager."""
        self._family_pane_for(self._pane_in_view())._family_tree.show_node(
            node_id)

    def _manager_see_line(self):
        """The Module Manager's See all on the Line: what can be
        installed, on the Line."""
        self._family_pane_for(
            self._pane_in_view())._family_tree.show_can_install()

    def show_on_line(self, node_id, src):
        """Compare's 'See on the Line': the Bible `src` is reading, in its
        row on the Line."""
        self._family_pane_for(src)._family_tree.show_on_line(node_id)

    def read_difference(self, src, book, chapter, verse):
        """Compare's 'Read the difference': the verse down the Line."""
        self._family_pane_for(src)._family_tree.show_read(book, chapter,
                                                          verse)

    def read_moved(self, src, book, chapter, verse):
        """Read the difference went to a verse by itself: the header and
        the Bible beside it go there too. Within the chapter on the page,
        only the verse marker moves, so a step is not a re-render."""
        if self._current_loc != (book, chapter):
            self._go_to(book, chapter, verse)
            return
        for pane in (self.pane1, self.pane2):
            if (pane is not src and pane.get_visible()
                    and (pane.book, pane.chapter) == (book, chapter)):
                pane.select_verse(verse)

    def _family_card_compare(self):
        pane = self._card_pane
        self._hide_family_card()
        if pane is None or not pane.book:
            return
        verses = pane.current_verses()
        if not verses:
            if pane._on_toast:
                pane._on_toast(_('Choose a verse to compare'))
            return
        import annotation_dialogs
        annotation_dialogs.compare_translations(pane, verses[0])

    def _search_for(self, query):
        self._overlays._search_for(query)


    # ── Bookmarks ─────────────────────────────────────────────────────────────

    def places_here(self):
        """What a bookmark made now would mark: in the pane in use, else in
        the other one. Empty over Today, which hides the panes, and on a page
        with no place of its own."""
        if self._today_revealer is not None:
            return []
        pane = self._pane_in_view()
        other = self.pane2 if pane is self.pane1 else self.pane1
        for p in (pane, other):
            places = p.bookmark_places() if p.get_visible() else []
            if places:
                return places
        return []

    def _on_bookmark_clicked(self, _btn):
        self._show_bookmarks()

    def _show_bookmarks(self):
        if self._present_mode:
            return      # not over the page the room is reading
        pop = self._bookmark_pop
        if pop is not None and pop.get_visible():
            pop.popdown()
            return
        from bookmark_view import BookmarkList
        self._bookmark_pop = pop = BookmarkList(self)
        # Today takes the ribbon out of the header, and a narrow window
        # folds it into the menu.
        anchor = next((b for b in (self._bookmark_btn, self._overflow_btn)
                       if b.get_mapped() and b.get_child_visible()), None)
        if anchor is None:
            # Reading mode hides the header itself: the top of the page then.
            pop.set_has_arrow(False)
            anchor = self._header
            if not anchor.get_visible():
                anchor = self._toast_overlay
                top = Gdk.Rectangle()
                top.x, top.width, top.height = anchor.get_width() // 2, 1, 1
                pop.set_pointing_to(top)
        pop.open_at(anchor)

    def _bookmark_here(self):
        """Ctrl+D: bookmark this place, or take its bookmark away."""
        places = self.places_here()
        if not places:
            self._toast(_('There is nothing here to bookmark'))
            return
        at = bookmarks.find(places[0])
        if at is None:
            self.save_bookmark(places[0])
        else:
            self.remove_bookmark(at)

    def save_bookmark(self, bm):
        from bookmark_view import label
        if bookmarks.add_place(bm):
            # One saved again is not Undo's to bring back, and the rest now
            # stand one lower.
            self._bookmarks_gone = [
                (i + 1, gone) for i, gone in self._bookmarks_gone
                if bookmarks.where(gone) != bookmarks.where(bm)]
            if not self._bookmarks_gone and self._bookmark_toast is not None:
                self._bookmark_toast.dismiss()
            self._toast(_('Bookmarked {ref}').format(ref=label(bm)))
            self.bookmarks_changed()

    def open_bookmark(self, bm):
        import content
        if 'module' in bm:
            self._open_bookmarked_page(bm['module'], bm['key'])
            return
        # A page with no verses stays where it is, so the place opens beside
        # it.
        if not any(p.get_visible() and p.place_label() is None
                   for p in (self.pane1, self.pane2)):
            self._ensure_bible_visible()
        if self._nav._book_module(bm['book']) is None:
            pane = self._bible_pane_in_view()
            tongue = content.language_code(pane.module) if pane else ''
            bibles = [n for n in content.readable_module_names()
                      if content.is_text_bible(n)
                      and sword_bridge.module_has_book(n, bm['book'])]
            bibles.sort(key=lambda n: content.language_code(n) != tongue)
            if pane is not None and bibles:
                pane._apply_module_change(bibles[0])
        self._go_to(bm['book'], bm['chapter'], bm.get('verse'))

    def _open_bookmarked_page(self, module, key):
        """In the pane already showing that book, else in one showing another
        page of its kind, else beside the Bible being read."""
        import content
        if module not in content.readable_module_names():
            self._toast(_('{name} isn’t installed').format(
                name=module_labels.display_name(module)))
            return
        pane = self._pane_in_view()
        other = self.pane2 if pane is self.pane1 else self.pane1
        shown = [p for p in (pane, other) if p.get_visible()]
        target = next((p for p in shown if p.module == module),
                      next((p for p in shown if p.place_label() is not None),
                           other))
        self._dismiss_today()
        if not target.get_visible() and not self._btn_split.get_active():
            self._btn_split.set_active(True)
        target.open_page(module, key)
        if self._panes_narrow:
            self._select_narrow_pane(2 if target is self.pane2 else 1)
        target.grab_content_focus()     # the page now read

    def remove_bookmark(self, index):
        removed = bookmarks.remove(index)
        if removed is None:
            return
        self.bookmarks_changed()
        # Removals made while the message is up share it, and its Undo puts
        # them all back, last first, each where it was.
        self._bookmarks_gone.append((index, removed))
        old, self._bookmark_toast = self._bookmark_toast, None
        if old is not None:
            old.dismiss()
        n = len(self._bookmarks_gone)
        # Default (longer) timeout, not _toast's 2s — the user needs time
        # to reach the Undo button.
        self._bookmark_toast = t = Adw.Toast.new(
            _('Bookmark removed') if n == 1 else
            ngettext('{n} bookmark removed', '{n} bookmarks removed',
                     n).format(n=n))
        t.set_button_label(_('Undo'))
        t.connect('button-clicked', self._on_undo_bookmarks)
        t.set_priority(Adw.ToastPriority.HIGH)
        t.connect('dismissed', self._on_bookmark_toast_gone)
        self._add_toast(t)

    def _on_undo_bookmarks(self, _toast):
        while self._bookmarks_gone:
            bookmarks.restore(*self._bookmarks_gone.pop())
        self.bookmarks_changed()

    def _on_bookmark_toast_gone(self, toast):
        if toast is self._bookmark_toast:
            self._bookmark_toast = None
            self._bookmarks_gone.clear()

    def bookmarks_changed(self):
        """The marks a bookmark leaves: a ribbon by its verse, and the
        header's filled in."""
        for pane in (self.pane1, self.pane2):
            pane.sync_ribbons()
        self._sync_bookmark_btn()

    def _sync_bookmark_btn(self):
        """Fill the header's ribbon while the page read has a bookmark."""
        places = self.places_here()
        on = bool(places) and bookmarks.holds(places[0])
        self._bookmark_btn.set_icon_name(
            'scriptura-bookmark-filled-symbolic' if on
            else 'scriptura-user-bookmarks-symbolic')
        set_accessible_label(
            self._bookmark_btn, _('Bookmarks, with one on this page') if on
            else _('Bookmarks'))

    def _add_toast(self, toast):
        """Show a toast over the reading, clear of the pills at its foot: it
        would land on the listening pill's pause button."""
        pills = (self.pane1._audio.pill, self.pane2._audio.pill,
                 self._plan_pill)
        # A widget's measure takes in its margin, so this is the pill's top.
        top = max((p.measure(Gtk.Orientation.VERTICAL, -1)[1]
                   for p in pills if p.is_shown() and p.get_mapped()),
                  default=0)
        self._toast_css.load_from_string(
            f'.over-reading toast {{ margin-bottom: {top + 6}px; }}'
            if top else '')
        self._toast_overlay.add_toast(toast)

    def _toast(self, message):
        t = Adw.Toast.new(message)
        # Plain text: a page called "Bread & Wine" came up as an empty toast.
        t.set_use_markup(False)
        t.set_timeout(2)
        # A backup or restore started from Preferences reports there; the
        # window's overlay is under the dialog, dimmed.
        dialog = getattr(self, '_prefs_dialog', None)
        if dialog is not None:
            dialog.add_toast(t)
        else:
            self._add_toast(t)

    def _open_preferences(self, *_a):
        if getattr(self, '_prefs_dialog', None) is not None:
            return
        # The menu has done its job once an item is chosen, and GNOME menus
        # close then. It also matters here: GTK's GPU renderers leave one-step
        # stripes where the dialog's dim halves the menu rows' colour (47 to
        # 23.5, a rounding tie). Measured on his screen; gone under cairo.
        self._menu_split.set_show_sidebar(False)
        import preferences
        self._prefs_dialog = preferences.build(self)
        self._prefs_dialog.present(self)

    def _present_hint_toast(self, message):
        # Contextual hints linger a touch longer than a plain _toast (they're
        # instructional) and carry a way to the full reference, which is also
        # where hints can be turned off — dismissible now, re-findable later.
        t = Adw.Toast.new(message)
        t.set_timeout(6)
        t.set_button_label(_('Tips'))
        t.connect('button-clicked', lambda _t: self._open_tips_dialog())
        self._add_toast(t)

    def _open_tips_dialog(self, *_args):
        onboarding.build_tips_dialog(
            on_shortcuts=self._open_shortcuts_dialog).present(self)

    # ── Study data backup / restore ───────────────────────────────────────────

    def _on_backup_clicked(self, _row):
        dialog = Gtk.FileDialog()
        dialog.set_title(_('Back Up Study Data'))
        dialog.set_initial_name(
            f'scriptura-study-data-{datetime.date.today().isoformat()}.json')
        dialog.save(self, None, self._on_backup_finish)

    def _on_backup_finish(self, dialog, result):
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error as err:
            if file_dialog_failed(err):
                self._toast(_('Could not open the file chooser'))
            return
        try:
            with open(gfile.get_path(), 'w', encoding='utf-8') as f:
                json.dump(backup.collect(), f, indent=2, ensure_ascii=False)
        except Exception:
            _log.exception('backup failed')
            self._toast(_('Could not write the backup file'))
            return
        self._toast(_('Study data backed up'))

    def _on_daily_copies_clicked(self, _row):
        newest = backup.newest_daily_copy()
        if newest is None:
            self._toast(_('No daily copy yet'))
            return
        # Open the folder with the newest copy selected. The portal behind
        # this reaches the host file manager from inside the Flatpak.
        Gtk.FileLauncher.new(Gio.File.new_for_path(newest)).open_containing_folder(
            self, None, None)

    def _on_restore_clicked(self, _row):
        dialog = Gtk.FileDialog()
        dialog.set_title(_('Restore Study Data'))
        dialog.set_initial_folder(Gio.File.new_for_path(paths.backups_dir()))
        dialog.open(self, None, self._on_restore_open)

    def _on_restore_open(self, dialog, result):
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error as err:
            if file_dialog_failed(err):
                self._toast(_('Could not open the file chooser'))
            return
        try:
            with open(gfile.get_path(), encoding='utf-8') as f:
                payload = backup.validate(json.load(f))
        except Exception:
            _log.exception('restore rejected')
            self._toast(_('Not a Scriptura study-data file'))
            return
        c = backup.counts(payload)
        confirm = Adw.AlertDialog(
            heading=_('Replace study data?'),
            body=_('The file contains {a} annotation entries, {j} journal '
                   'entries, {s} sermons, {b} bookmarks and {p} plan days '
                   'marked read. Your current annotations, journal, sermons, '
                   'bookmarks and reading-plan progress will be replaced.'
                   ).format(a=c['annotations'], j=c['journal'],
                            s=c['sermons'], b=c['bookmarks'],
                            p=c['plan_days']),
        )
        confirm.add_response('cancel', _('Cancel'))
        confirm.add_response('replace', _('Replace'))
        confirm.set_response_appearance(
            'replace', Adw.ResponseAppearance.DESTRUCTIVE)
        confirm.set_default_response('cancel')
        confirm.set_close_response('cancel')
        confirm.connect('response', self._on_restore_confirm, payload)
        confirm.present(self)

    def _on_restore_confirm(self, _dialog, response, payload):
        if response != 'replace':
            return
        # An edit still queued in the Annotations window is written now, to
        # the store it was made in. The reload below flushes it too, but by
        # then the store is the file's, and the old words went over it: the
        # editor showed the restored sermon while the file kept the other.
        if self._annotations_win is not None:
            self._annotations_win._autosave.flush()
        failed = backup.restore(payload)
        # Re-render both panes so restored highlights/notes/indicators
        # appear (the reading anchor keeps the text in place), and rebuild
        # the plan section against the restored progress.
        for pane in (self.pane1, self.pane2):
            pane._fetch_and_render()
        if self._menu_panel_built:
            self._refresh_plan_ui()
        # An open Annotations window still lists the replaced marks —
        # deleting one of those stale rows would silently no-op.
        if self._annotations_win is not None and self._annotations_win.get_visible():
            self._annotations_win._reload()
        if failed:
            names = {
                'annotations': _('annotations'),
                'journal': _('journal'),
                'sermons': _('sermons'),
                'bookmarks': _('bookmarks'),
                'reading_plans': _('reading-plan progress'),
            }
            # Each failed store also queues its own save-error toast through
            # GLib.idle_add, and a toast replaces its predecessor — so queue
            # this one behind them, or the last thing read is the generic
            # message with the wrong noun.
            GLib.idle_add(
                self._toast,
                _('Some study data could not be written to disk ({sections}) '
                  '— check disk space or permissions, then restore again.'
                  ).format(
                      sections=', '.join(names[k] for k in failed)))
        else:
            self._toast(_('Study data restored'))

    def _on_cipher_error(self, module):
        """A pane detected unreadable (wrong-key) content for an encrypted
        module. Offer a one-tap path to fix the key."""
        if module in self._cipher_toasting:
            return
        self._cipher_toasting.add(module)
        t = Adw.Toast.new(
            _('{module}: content isn’t readable — the cipher key may be incorrect.').format(
                module=module))
        t.set_timeout(6)
        t.set_button_label(_('Edit Key'))
        t.connect('button-clicked', lambda _t: self._show_edit_cipher_key(module))
        t.connect('dismissed', lambda _t: self._cipher_toasting.discard(module))
        self._add_toast(t)

    def _show_edit_cipher_key(self, module):
        dialog = Adw.AlertDialog(
            heading=_('Unlock Module'),
            body=_('Enter the cipher key for {module}. Keys are issued by the '
                   'module’s publisher (e.g. where you purchased it); '
                   'Scriptura does not provide them.').format(module=module))
        entry = Gtk.PasswordEntry(show_peek_icon=True)
        entry.set_property('placeholder-text', _('Paste the unlock key'))
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')

        def on_resp(_d, resp):
            if resp == 'save':
                key = entry.get_text().strip()
                if key:
                    import module_store
                    module_store.set_cipher_key(module, key)
                    self._reload_module_panes(module)

        dialog.connect('response', on_resp)
        dialog.present(self)

    def _reload_module_panes(self, module):
        """Re-render any pane currently showing `module` (e.g. after the
        cipher key changed)."""
        for pane in (self.pane1, self.pane2):
            if pane.module == module:
                pane.force_navigate(pane.book, pane.chapter, None)

    # ── Reading mode (delegated to OverlayManager; see overlays.py) ──────────
    @property
    def _reading_mode(self):
        return self._overlays._reading_mode

    def _set_reading_mode(self, on, toast=True):
        self._overlays._set_reading_mode(on, toast)

    def _toggle_reading_mode(self):
        self._overlays._toggle_reading_mode()

    def _reading_hide_exit_btn(self):
        self._overlays._reading_hide_exit_btn()

    def _on_reading_mouse_motion(self, controller, x, y):
        self._overlays._on_reading_mouse_motion(controller, x, y)

    # ── Split drag-grip ──────────────────────────────────────────────────────
    def _build_pane_grip(self, overlay):
        # Floating centered drag-grip for the split. The GtkPaned separator
        # stays opacity:0 forever (its built-in hairline never shows); this
        # separate overlay widget is the only visible affordance, fading in on
        # hover near the divider. can_target=False so drags pass straight
        # through to the separator beneath it.
        self._pane_grip = Gtk.Box()
        self._pane_grip.add_css_class('pane-grip')
        self._pane_grip.set_halign(Gtk.Align.START)
        self._pane_grip.set_valign(Gtk.Align.CENTER)
        self._pane_grip.set_can_target(False)
        self._pane_grip.set_visible(False)
        overlay.add_overlay(self._pane_grip)
        self._paned.connect('notify::position', self._update_pane_grip)
        grip_motion = Gtk.EventControllerMotion.new()
        grip_motion.connect('motion', self._on_grip_motion)
        grip_motion.connect('leave', lambda _c: self._pane_grip.set_visible(False))
        overlay.add_controller(grip_motion)

    # The divider's centre x = 8px (paned margin-left) + position + 4px (half of
    # the 8px separator); the 6px grip is centred on it (−3).
    def _update_pane_grip(self, *_args):
        self._pane_grip.set_margin_start(int(8 + self._paned.get_position() + 4 - 3))

    def _on_grip_motion(self, _controller, x, _y):
        if not self.pane2.get_visible():        # single-pane: no divider
            self._pane_grip.set_visible(False)
            return
        center = 8 + self._paned.get_position() + 4
        near = abs(x - center) <= 10
        if near:
            self._update_pane_grip()
        self._pane_grip.set_visible(near)

    # ── Presentation mode (delegated to PresentController; present_mode.py) ───
    @property
    def _present_mode(self):
        return self._present._present_mode

    def _toggle_present_mode(self):
        self._present._toggle_present_mode()

    def _set_present_mode(self, on):
        self._present._set_present_mode(on)

    def _present_cross(self, delta):
        self._present._present_cross(delta)

    def _present_jump(self, book, chapter, verse):
        self._present._present_jump(book, chapter, verse)

    def _build_present_controls(self, overlay):
        self._present._build_present_controls(overlay)

    def _sync_present_controls(self):
        self._present._sync_present_controls()

    def _present_toggle_parallel(self, on):
        self._present._present_toggle_parallel(on)

    def _present_update_controls(self, y):
        self._present._present_update_controls(y)

    def _on_present_menu_clicked(self, row):
        self._present._on_present_menu_clicked(row)


    # ── Lexicon toggle ────────────────────────────────────────────────────────

    def _on_lex_toggle(self, _btn):
        enabled = self.lex_toggle.get_active()
        self.pane1.set_lexicon_enabled(enabled)
        self.pane2.set_lexicon_enabled(enabled)
        # Strong's words carry no visible mark at rest; on first enabling the
        # mode, name the gesture that now pays off — but only where it does.
        # The hint fires once ever, and a reader whose Bibles carry no
        # Strong's (NBLA and LBLA, the Spanish bundle's own opening pair)
        # would spend that one firing on "tap any word" over a pane where
        # tapping does nothing at all.
        if enabled:
            import content
            panes = [self.pane1]
            if self.pane2 is not None and self.pane2.get_visible():
                panes.append(self.pane2)
            if any(content.has_strongs(p.module) for p in panes):
                self._hints.maybe_fire('first_lexicon')

    def _on_fnote_toggle(self, _btn):
        enabled = self.fnote_toggle.get_active()
        settings.put('show_footnotes', enabled)
        self.pane1.set_show_footnotes(enabled)
        self.pane2.set_show_footnotes(enabled)

    def _on_harmony_toggle(self, _btn):
        enabled = self.harmony_toggle.get_active()
        settings.put('show_harmony', enabled)
        self.pane1.set_show_harmony(enabled)
        self.pane2.set_show_harmony(enabled)

    def _on_xref_toggle(self, _btn):
        enabled = self.xref_toggle.get_active()
        settings.put('show_crossrefs', enabled)
        # Off hides an open bar immediately; on doesn't retro-summon it —
        # the next verse tap reveals as usual.
        if not enabled:
            self._hide_crossref()

    # ── Evening paper (follows Night Light) ──────────────────────────────

    def _start_evening_paper(self):
        if self._night_monitor is None:
            import night_light
            self._night_monitor = night_light.NightLightMonitor(
                self._on_evening_strength)

    def _stop_evening_paper(self):
        if self._night_monitor is not None:
            self._night_monitor.stop()
            self._night_monitor = None
        self._on_evening_strength(0.0)

    def _on_evening_strength(self, strength):
        self._evening_now = strength
        for pane in (self.pane1, self.pane2):
            pane.set_evening_strength(strength)
        self._refresh_today_appearance()

    # ── Today page (the Morning Office landing) ──────────────────────────

    def _today_hour(self):
        """What the page is set for: the day, and its morning or evening."""
        from today_page import EVENING_HOUR
        now = datetime.datetime.now()
        return now.date(), now.hour >= EVENING_HOUR

    def _populate_today(self, now=False):
        self._today_set_for = self._today_hour()
        saved_book = settings.get('last_book')
        saved_chap = settings.get('last_chapter')
        last = ((saved_book, saved_chap)
                if saved_book in self.nav_books() and isinstance(saved_chap, int)
                and saved_chap >= 1 else None)
        church_line = None
        collect_key = None
        tradition = settings.get('church_calendar')
        if tradition:
            import church_year
            desig = church_year.day_designation(
                datetime.date.today(), tradition)
            if desig:
                collect_key = church_year.collect_key(
                    datetime.date.today(), tradition)
                church_line = desig[1]
        # Human-friendly module label — the raw key can be an internal
        # eBible id ("eBible: spabes"); display_name resolves every kind.
        module = settings.get('pane1_module')
        detail = module_labels.display_name(module) if module else None
        baptist = tradition == 'baptist'
        office = None
        if tradition == 'anglican':
            from today_page import fetch_office
            now_ = datetime.datetime.now()
            office = fetch_office(now_.date(), now_.hour)
        elif tradition == 'roman':
            import i18n
            from today_page import fetch_mass
            office = fetch_mass(datetime.date.today(), i18n.current_language())
        elif tradition in ('orthodox', 'orthodox_old'):
            from today_page import fetch_liturgy
            office = fetch_liturgy(datetime.date.today(),
                                   tradition == 'orthodox_old')
        self._today_view.populate(last, detail, church_line=church_line,
                                  baptist=baptist, office=office)
        self._refresh_today_appearance()
        # A System-scheme flip (or Night Light toggling dark) re-papers the
        # page while it's up; disconnected again on dismissal. Dropped first
        # so that repopulating — which is what changing the church calendar
        # does — leaves one handler behind rather than another one.
        if self._today_dark_handler is not None:
            Adw.StyleManager.get_default().disconnect(self._today_dark_handler)
        self._today_dark_handler = Adw.StyleManager.get_default().connect(
            'notify::dark', lambda *_a: self._refresh_today_appearance())
        # Emptied before the fetch, not after it: on a rebuild the old card
        # is the previous calendar's, and it must not stand under the new
        # day's name for however long the lookup takes.
        self._today_view.clear_card()
        self._sync_today_listen()
        import i18n
        from today_page import fetch_card
        language = i18n.current_language()
        start = settings.get('catechism_start')
        self._today_fetch('today-card', now,
                          lambda: fetch_card(collect_key, language,
                                             tradition, start),
                          self._on_today_card)

    def _today_fetch(self, key, now, work, apply):
        """Fill one of the page's lines: at once when the window is opening,
        on a task when the page is repopulated while up.

        At open it cannot wait for a task. The applies run at DEFAULT_IDLE,
        below the redraw, so the first frame went out without the card
        though it was read before the window was even mapped; it landed
        ~350ms later and moved the whole column up. Read here it costs a few
        ms before the first frame.
        """
        if now:
            try:
                result = work()
            except Exception:
                _log.exception('%s failed', key)
                result = None
            apply(result)
            return
        tasks.submit(key=f'{key}:{id(self)}', work=lambda _t: work(),
                     apply=apply, on_error=lambda _e: None)

    def _refresh_today_appearance(self):
        if self._today_view is not None:
            appearance = self.pane1.reading_appearance(self._evening_now)
            self._today_view.set_appearance(appearance)
            self._dress_header_for_today(appearance['ink'])

    # ── The header while the Today page is up ────────────────────────────

    def _dress_header_for_today(self, ink):
        """Give the page the top edge, and leave the header its controls.

        The header is `.flat`, so it wears @window_bg_color — the DESKTOP's
        colour — while the paper is the READER's. The two are set
        independently and cannot be made to agree: measured across the seven
        papers the seam runs dE 0.6 (White, the only one that matches) to
        15.7 (Green) against its own-theme header, and dE 79-98 whenever the
        desktop theme does not follow the paper, which nothing makes it do.

        The reading view never shows this, because there the paper is painted
        on textview.bible-view — a column inside a @window_bg_color shell,
        which is what the header matches. Today paints edge to edge in its
        own do_snapshot, so its paper meets the chrome directly. Today did
        not cause the seam; it is the only surface that exposes it.

        So there is no second colour to reconcile: the content is extended to
        the top edge and the header keeps nothing but its controls, struck in
        the page's own ink the way the margin marks are. The page also gets
        the header's height back — its tailpiece was being cut off.
        """
        self._toolbar_view.set_extend_content_to_top_edge(True)
        self._header.add_css_class('today-chrome')
        # The panes are not the page: they keep the place they have under a
        # header, so nothing beneath has to move when the header comes back.
        # Extended, they were laid out with their first 46px behind the bar,
        # and handing that back dropped the text a header's height.
        self._hold_panes_below_header()
        if self._top_bar_handler is None:
            self._top_bar_handler = self._toolbar_view.connect(
                'notify::top-bar-height',
                lambda *_a: self._hold_panes_below_header())
        # The passage button is the window's title, and over this page it
        # repeated one: "Psalms 146" sat centred above the page's own
        # "Psalms 11-15" hero, two titles competing for the same glance.
        self._ref_btn.set_visible(False)
        # The reading tools mean nothing over a page that is not a text, so
        # the header keeps the menu, the way back and forward, search and the
        # window's own controls. Child-visible, not visible: the breakpoints
        # own `visible` on these and go on setting it underneath, so the
        # header comes back in whatever state the width now asks for.
        for w in self._today_hidden_tools():
            w.set_child_visible(False)
        # Only the ink is dynamic; everything structural is in style.css
        # under .today-chrome, where the class-coverage test can see it.
        self._header_css.load_from_data(f"""
            headerbar.today-chrome,
            headerbar.today-chrome > windowhandle,
            headerbar.today-chrome button,
            headerbar.today-chrome windowcontrols > button {{
                color: {ink};
            }}
        """.encode())

    def _today_hidden_tools(self):
        return (self._study_box, self._bookmark_btn, self._view_box,
                self._narrow_switch_box, self._swap_btn)

    def _hold_panes_below_header(self):
        if self._top_bar_handler is not None or self._header.has_css_class(
                'today-chrome'):
            self._paned.set_margin_top(self._toolbar_view.get_top_bar_height())

    def _header_leaving(self):
        """Hand the header back while the page fades, not after it.

        The bar, its ink and its chips travel back across the fade
        (`.today-leaving` in style.css carries the transition) and the
        passage title fades in as the page goes. The content stays extended
        until the end, so the page keeps its place under the bar; the panes
        were held below it all along (_hold_panes_below_header).
        """
        if not self._header.has_css_class('today-chrome'):
            return
        self._header.remove_css_class('today-chrome')
        self._header.add_css_class('today-leaving')
        self._header_css.load_from_data(b'')
        self._ref_btn.set_visible(True)
        fade_in(self._ref_btn)
        for w in self._today_hidden_tools():
            w.set_child_visible(True)
            if w.get_visible():
                fade_in(w)

    def _undress_header(self):
        """Put the chrome back. The panes were held at their place under the
        header all the while, so giving the bar its height back moves
        nothing on screen."""
        if not (self._header.has_css_class('today-chrome')
                or self._header.has_css_class('today-leaving')):
            return
        self._toolbar_view.set_extend_content_to_top_edge(False)
        self._paned.set_margin_top(0)
        if self._top_bar_handler is not None:
            self._toolbar_view.disconnect(self._top_bar_handler)
            self._top_bar_handler = None
        self._header.remove_css_class('today-chrome')
        self._header.remove_css_class('today-leaving')
        self._ref_btn.set_visible(True)
        for w in self._today_hidden_tools():
            w.set_child_visible(True)
        self._header_css.load_from_data(b'')

    def _on_today_card(self, card):
        if self._today_view is None:
            return
        if card is not None:
            self._today_view.set_card(card)
        else:
            self._today_view.clear_card()

    def _on_today_add_bible(self):
        """Install the Douay-Rheims from the Mass's offer, then set the page."""
        import module_store
        import today_page

        def done(_r=None):
            self._on_modules_changed()
            if self._today_view is not None:
                self._populate_today()
        tasks.submit(
            key=f'today-drc:{id(self)}',
            work=lambda _t: module_store.install_module(
                today_page.DOUAY_RHEIMS),
            apply=done,
            on_error=lambda _e: self._today_add_failed(
                _('Could not add the Douay-Rheims'), done))

    def _on_today_add_daily(self):
        """Install Daily Light from the card's offer, then set the card."""
        import module_store
        import today_page

        def done(_r=None):
            self._on_modules_changed()
            if self._today_view is not None:
                self._populate_today()
        tasks.submit(
            key=f'today-daily:{id(self)}',
            work=lambda _t: module_store.install_module(today_page.DAILY_LIGHT),
            apply=done,
            on_error=lambda _e: self._today_add_failed(
                _('Could not add Daily Light'), done))

    def _today_add_failed(self, message, done):
        done()                  # puts the offer back
        announce(self, message, urgent=True)
        self._toast(message)

    # ── Today's spoken devotional ────────────────────────────────────────
    # Offered only for the current day. Its feed is a rolling thirty-day
    # window rather than a back catalogue, so any other date is simply absent
    # — and a control that worked in July and failed in October, for reasons
    # no reader could see, would be worse than no control at all.

    def _sync_today_listen(self):
        if self._today_view is None:
            return
        if not settings.get('show_audio'):
            self._stop_today_listen()
            self._today_view.clear_listen()
            return
        import devotional_audio
        if not devotional_audio.playback_ready(f'today:{id(self)}',
                                               self._sync_today_listen):
            self._today_view.clear_listen()
            return
        today = datetime.date.today()
        got = devotional_audio.todays_strength(today)
        if got is not None:
            self._today_listen = got
            # The page is rebuilt in place when the calendar changes; restating
            # the offer mid-fetch would put a play icon over a fetch that is
            # still running.
            player = getattr(self, '_today_player', None)
            self._today_view.set_listen(
                got[1], playing=(player is not None and player.playing),
                fetching=getattr(self, '_today_fetching', False))
            return
        self._today_view.clear_listen()
        tasks.submit(
            key=f'today-listen:{id(self)}',
            work=lambda _t: devotional_audio.refresh_index(
                feed=devotional_audio.DAILY_STRENGTH_FEED_URL),
            apply=lambda _i: self._on_today_listen_index(today),
            on_error=lambda _e: None)

    def _on_today_listen_index(self, day):
        if self._today_view is None or datetime.date.today() != day:
            return
        import devotional_audio
        got = devotional_audio.todays_strength(day)
        if got is not None:
            self._today_listen = got
            self._today_view.set_listen(got[1])

    def _on_today_listen(self):
        if getattr(self, '_today_fetching', False):
            # A devotional is a few megabytes; the reader who changes their
            # mind says so with the same press that started it.
            self._end_today_fetch()
            tasks.cancel(f'today-audio:{id(self)}')
            return
        player = getattr(self, '_today_player', None)
        if player is not None and player.playing:
            player.pause()
            if getattr(self, '_today_listen_tick', None) is not None:
                GLib.source_remove(self._today_listen_tick)
                self._today_listen_tick = None
            self._today_view.set_listen(self._today_listen[1])
            mpris.update(getattr(self, '_today_media', None))
            return
        if not getattr(self, '_today_listen', None):
            return
        import devotional_audio
        url, title = self._today_listen
        cached = devotional_audio.cached_episode(url)
        if cached:
            self._today_view.set_listen(title, playing=True)
            self._start_today_listen(cached)
            return
        # Nothing to hear until the file is here — the disc shows the fetch
        # and turns to pause only when the reading actually starts.
        self._today_fetching = True
        self._today_view.set_listen(title, fetching=True)
        announce(self, _('Fetching the reading'))
        tasks.submit(
            key=f'today-audio:{id(self)}',
            work=lambda _t: devotional_audio.fetch_episode(url),
            apply=self._finish_today_fetch,
            on_error=lambda _e: self._finish_today_fetch(None))

    def _end_today_fetch(self):
        """Return the disc to rest — success, failure and cancel alike."""
        self._today_fetching = False
        if self._today_view is not None and getattr(self, '_today_listen', None):
            self._today_view.set_listen(self._today_listen[1])

    def _finish_today_fetch(self, path):
        self._end_today_fetch()
        if not path:
            # fetch_episode answers every failure with None, so this says no
            # more than it knows.
            message = _('Could not fetch the reading')
            announce(self, message, urgent=True)
            self._toast(message)
            return
        self._start_today_listen(path)

    def _start_today_listen(self, path):
        if not path or self._today_view is None:
            self._stop_today_listen()
            return
        if getattr(self, '_today_player', None) is None:
            import devotional_audio
            self._today_player = devotional_audio.Player()
        if not self._today_player.play(path):
            self._stop_today_listen()
            message = _('Could not play the reading')
            announce(self, message, urgent=True)
            self._toast(message)
            return
        self._today_view.set_listen(self._today_listen[1], playing=True)
        self._publish_today_media()
        if getattr(self, '_today_listen_tick', None) is None:
            self._today_listen_tick = GLib.timeout_add(
                500, self._on_today_listen_tick)

    def _publish_today_media(self):
        """Hand the day's devotional to the desktop's media bus, titled by
        the publisher's own title for the day."""
        title = self._today_listen[1]
        media = getattr(self, '_today_media', None)
        if media is None or media.title != title:
            import devotional_audio
            self._today_media = mpris.Reading(
                title, devotional_audio.DAILY_STRENGTH_SERIES,
                player=self._today_player,
                on_play=self._on_today_listen,
                on_pause=self._on_today_listen,
                on_stop=self._stop_today_listen)
            mpris.publish(self._today_media)
            return
        media.player = self._today_player
        mpris.update(media)

    def _on_today_listen_tick(self):
        player = getattr(self, '_today_player', None)
        if player is None or self._today_view is None:
            self._today_listen_tick = None
            return GLib.SOURCE_REMOVE
        if player.ended():
            self._stop_today_listen()
            return GLib.SOURCE_REMOVE
        self._today_view.set_listen_progress(player.progress())
        return GLib.SOURCE_CONTINUE

    def _stop_today_listen(self):
        # A fetch still in flight would start playing after the page had been
        # dismissed or the reader had asked for silence.
        tasks.cancel(f'today-audio:{id(self)}')
        self._today_fetching = False
        if getattr(self, '_today_listen_tick', None) is not None:
            GLib.source_remove(self._today_listen_tick)
        self._today_listen_tick = None
        if getattr(self, '_today_player', None) is not None:
            self._today_player.stop()
            self._today_player = None
        mpris.withdraw(getattr(self, '_today_media', None))
        self._today_media = None
        if self._today_view is not None:
            if getattr(self, '_today_listen', None):
                self._today_view.set_listen(self._today_listen[1])
            self._today_view.set_listen_progress(0.0, showing=False)

    def _set_church_calendar(self, tradition):
        """Change the calendar, and let the Today page say so at once.

        The page is built once at startup, so writing the setting alone left
        the line — and the day's collect under it — showing the calendar the
        reader had just changed away from until the next launch.
        """
        # The catechism starts at its first question in the week the
        # Baptist tradition is chosen.
        if tradition == 'baptist' and settings.get('church_calendar') != tradition:
            settings.put('catechism_start', datetime.date.today().isoformat())
        settings.put('church_calendar', tradition)
        if self._today_view is not None:
            self._populate_today()

    def _dismiss_today(self, animate=True, after_load=False):
        """Fade the Today page away. Once per session — there is no way
        back to it until the next launch.

        `animate=False` for a caller that is opening a sidebar over the same
        area. Measured: the page slid away while the split view slid IN, so
        it was re-laid out at a new width on every frame of the other
        animation — 0.83s of frames lost on a 1366px window, which is what
        made opening the menu feel stuck. Dismissed instantly the same toggle
        loses nothing. Nobody watches a page leave while a panel arrives.

        `after_load` for navigation: the page holds until the chapter it
        leaves onto is set under it. Measured: with the render still to come
        the ~230ms it holds the main thread took every frame of the fade —
        the page froze where it stood, then was simply gone.
        """
        if self._today_revealer is None:
            if not animate and self._today_leaving is not None:
                self._hide_today(self._today_leaving)
            return
        revealer, self._today_revealer = self._today_revealer, None
        self._sync_bookmark_btn()
        self._today_leaving = revealer
        self._today_view = None
        if self._today_dark_handler is not None:
            Adw.StyleManager.get_default().disconnect(self._today_dark_handler)
            self._today_dark_handler = None
        tasks.cancel(f'today-card:{id(self)}')
        self._stop_today_listen()
        # can_target off immediately so the leaving page never eats a click;
        # fully hidden (and out of the picking/AT tree) after the fade.
        revealer.set_can_target(False)
        if not animate:
            # Out of the layout at once. With no fade to wait for there is
            # nothing to keep it mapped, and leaving it mapped means its whole
            # tree is still measured through every frame of the sidebar's.
            self._hide_today(revealer)
        elif after_load:
            self._after_panes_render(lambda: self._fade_today(revealer))
        else:
            self._fade_today(revealer)

    def _fade_today(self, revealer):
        if self._today_leaving is not revealer:
            return                      # cut meanwhile by a panel opening
        self._header_leaving()
        revealer.set_reveal_child(False)
        GLib.timeout_add(
            motion.DURATION_STANDARD + 50,
            lambda: (self._today_leaving is revealer
                     and self._hide_today(revealer), GLib.SOURCE_REMOVE)[1])

    def _hide_today(self, revealer):
        self._today_leaving = None
        revealer.set_transition_duration(0)
        revealer.set_reveal_child(False)
        revealer.set_visible(False)
        self._undress_header()

    def _after_panes_render(self, then):
        """Run `then` once no pane has a chapter render still to come, and a
        frame's grace after for its layout; or at _TODAY_WAIT_MS whatever
        happened. A timer, not a tick: a frame clock that does not tick
        (headless) must not leave the page up for good."""
        start = GLib.get_monotonic_time()
        clear = [0]

        def poll():
            if any(p._render_pending for p in (self.pane1, self.pane2)):
                clear[0] = 0
            else:
                clear[0] += 1
            late = GLib.get_monotonic_time() - start > _TODAY_WAIT_MS * 1000
            if clear[0] < 2 and not late:
                return GLib.SOURCE_CONTINUE
            then()
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(16, poll)

    def _on_today_begin(self, book, chapter, verse=0):
        # The Lord's Day's door is the sabbath psalm, and the office's its
        # first psalm, not the plan's day.
        view = self._today_view
        if view is not None and (view.is_lords_day or view.is_office):
            self._on_today_ref(book, chapter, verse or None,
                               getattr(view, '_begin_module', None))
            return
        self._start_todays_plan(book, chapter, verse)

    def _start_todays_plan(self, book=None, chapter=None, verse=0):
        # Navigation dismisses the page. The target is the plan day's first
        # passage, so the day is read as a session from there.
        plan_id, start_date = reading_plans.get_active()
        days = reading_plans.get_plan_days(plan_id) if plan_id else []
        if plan_id and start_date and days:
            idx, _finished = reading_plans.plan_anchor(
                plan_id, start_date, len(days))
            self._start_plan_session(plan_id, idx, 0)
            return
        if book is not None:
            self._go_to(book, chapter, verse or None)

    def _on_today_ref(self, book, chapter, verse, module=None):
        """A proof under the catechism or the Confession, or one of the
        office's lessons: open the verse. A lesson from the Apocrypha comes
        with a Bible that holds it, which the first pane takes when no open
        pane can answer for the book."""
        # A Catholic's readings open in the Douay-Rheims; any other lesson
        # only when no open pane can answer for the book.
        if module and self.pane1.module != module and (
                self._book_module(book) is None
                or settings.get('church_calendar') == 'roman'):
            self.pane1._apply_module_change(module)
        self._go_to(book, chapter, verse)

    def _on_today_sermon(self):
        """The Lord's Day's notes door: a fresh sermon page."""
        self._open_annotations(new_sermon={'anchors': [], 'collect': None})

    def _on_today_continue(self, target):
        if target == 'plan':            # the Lord's Day keeps the plan here
            self._start_todays_plan()
            return
        # The panes already restored the saved position at startup. Navigate
        # only if a startup devotional auto-nav moved pane 1 meanwhile: going
        # to the chapter already shown reloaded it and dropped the place —
        # measured, the reader landed on verse 1 instead of verse 105.
        if target and tuple(target) != self._current_loc:
            self._go_to(target[0], target[1], record=False)
        self._dismiss_today()

    def _on_today_choose_plans(self):
        self._toggle_menu(None)         # opening the menu dismisses the page

    # ── Reading-tools bloom (the אΩ cluster) ─────────────────────────────

    def _apply_tools_reveal(self, *_args):
        """Show a tool while the cluster is bloomed, or while the tool is on.
        An active-but-insensitive f* (no loaded translation has notes) puts
        no markers in the text, so there is nothing for it to account for."""
        for revealer in self._tools_revealers:
            toggle = revealer.get_child()
            revealer.set_reveal_child(
                self._tools_bloomed
                or (toggle.get_active() and toggle.get_sensitive()))

    def _tools_bloom(self, *_args):
        """Pointer or keyboard focus arrived on the cluster: open it and
        cancel any pending fold."""
        if self._tools_fold_timer:
            GLib.source_remove(self._tools_fold_timer)
            self._tools_fold_timer = 0
        self._tools_bloomed = True
        self._apply_tools_reveal()

    def _tools_arm_fold(self, *_args):
        """Pointer or focus left: fold after a grace period. The grace
        absorbs brush-outs and raw-pointer jitter (wlroots compositors
        deliver unsmoothed motion — GUIDANCE §3); re-entry cancels it."""
        if self._tools_fold_timer:
            GLib.source_remove(self._tools_fold_timer)
        self._tools_fold_timer = GLib.timeout_add(
            motion.HOVER_GRACE_MS, self._tools_fold)

    def _tools_fold(self):
        self._tools_fold_timer = 0
        # The pointer decides. A leave from one controller can race an enter
        # on the other (Tab away while the pointer still rests on the
        # cluster), so pointer presence is checked whichever controller
        # armed the fold.
        #
        # Keyboard focus holds it open only when it is VISIBLE focus — a
        # reader navigating by keyboard has no pointer to hold it with.
        # Focus alone is not enough, because a click parks focus on the
        # button it activated and leaves it there: honouring that is what
        # used to pin the cluster open until something else was clicked.
        if (self._tools_hover.contains_pointer()
                or (self._tools_focus.contains_focus()
                    and self.get_focus_visible())):
            return False
        self._tools_bloomed = False
        # Folding would unmap a member the click left focused, yanking focus
        # somewhere arbitrary. Hand it to the anchor first — it stays visible
        # either way, and it is where the reader's attention already is. A
        # tool that stays on show through the fold keeps its own focus.
        focus = self.get_focus()
        if focus in (self.harmony_toggle, self.xref_toggle,
                     self.fnote_toggle) and not (
                focus.get_active() and focus.get_sensitive()):
            self.lex_toggle.grab_focus()
        self._apply_tools_reveal()
        return False

    def _tools_members(self):
        """The cluster's focusable members, in visual (left-to-right) order.
        An insensitive f* (no loaded translation has notes) is not a stop."""
        return [w for w in (self.harmony_toggle, self.xref_toggle,
                            self.fnote_toggle, self.lex_toggle)
                if w.get_sensitive()]

    def _tools_focus_member(self, widget):
        """Focus a cluster member, retrying once on idle: a member inside the
        revealer is unfocusable until the bloom has actually mapped it, and
        the first arrow press can land inside that 150ms transition."""
        if widget.grab_focus():
            return
        GLib.idle_add(lambda: (widget.grab_focus(), False)[1])

    def _on_tools_key(self, _c, keyval, _kc, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        members = self._tools_members()
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            self._tools_bloom()
            try:
                i = members.index(self.get_focus())
            except ValueError:
                # Focus is on the box rather than a member — enter from the
                # end the reader is travelling towards.
                i = len(members) - 1 if keyval == Gdk.KEY_Left else 0
            else:
                i += -1 if keyval == Gdk.KEY_Left else 1
            self._tools_focus_member(members[max(0, min(len(members) - 1, i))])
            return True
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            # Park focus on the member at the edge Tab is leaving by, then
            # let GTK's own focus machinery carry it out of the box.
            self._tools_focus_member(
                members[0] if keyval == Gdk.KEY_ISO_Left_Tab else members[-1])
        return False

    def _on_pane_module_switched(self):
        """Everything the window re-derives when a pane changes module."""
        self._update_fnote_sensitivity()
        self._sync_nav_books()
        self._read_from_beside()

    def _read_from_beside(self):
        """A Line, a Harmony or the gallery reads from the Bible in the other
        pane: have each see which that is now."""
        for pane in (self.pane1, self.pane2):
            if getattr(pane, '_is_family', False):
                pane._family_tree.render()
            elif getattr(pane, '_is_harmony', False):
                pane._harmony.render()
            elif getattr(pane, '_is_archaeology', False):
                pane._archaeology.render()

    def _update_fnote_sensitivity(self):
        """Enable the f* toggle only when a loaded module can actually show
        footnotes, so flipping it never silently does nothing. Disabled (not
        hidden) with an explanatory tooltip — the header layout stays put.
        Runs on every pane module switch and after module installs."""
        import content
        capable = any(content.has_footnotes(p.module)
                      or (p._is_genbook and bool(p._chapter_footnotes))
                      for p in (self.pane1, self.pane2))
        self.fnote_toggle.set_sensitive(capable)
        self.fnote_toggle.set_tooltip_text(
            _('Footnotes — notes marked in the text')
            if capable else
            _('Footnotes — the open resources don’t include any'))

    def _on_view_mode(self, _btn):
        split = self._btn_split.get_active()
        settings.put('split_pane_mode', split)
        if self._panes_narrow:
            # View toggle is hidden while collapsed; the switcher only matters
            # in split mode (two distinct panes to flip between).
            self._show_split_controls(split)
            self._narrow_switch_box.set_visible(split)
            self._apply_narrow_pane()
            return
        self._set_pane_visible(self.pane2, split)
        self._show_split_controls(split)
        if split:
            self._read_from_beside()

    def _show_split_controls(self, split):
        """Controls that only mean something with two panes go away with
        the second pane, rather than staying on screen dimmed."""
        self._swap_btn.set_visible(split and not self._header_narrow)
        for pane in (self.pane1, self.pane2):
            pane.set_alone(self._panes_narrow or not split)

    def _set_pane_visible(self, pane, visible):
        """Show or hide a pane, stopping its audio on a visible→hidden
        transition. Guarded on the transition so the frequent resize-driven
        re-runs of _apply_narrow_pane don't silence a still-visible pane."""
        if not visible and pane.get_visible():
            pane.stop_audio()
        if pane.get_visible() != visible:
            pane.set_visible(visible)
            if visible and getattr(pane, '_deferred_initial_load', False):
                pane._deferred_initial_load = False
                book, chapter = self._current_loc
                target_v = getattr(pane, '_window_target_verse', None)
                if target_v:
                    pane.load_reference_at_verse(book, chapter, target_v)
                else:
                    v = module_positions.get_verse_position(
                        pane.module, book, chapter)
                    if v:
                        pane._restore_top_verse = v
                    pane.load_reference(book, chapter)
            self._update_ref_label(*self._current_loc)

    def _on_breakpoint_changed(self, *_args):
        """Map the single active breakpoint to the full adaptive state. None =
        wide; header breakpoint = condensed header; panes breakpoint = + single
        pane; ultra breakpoint (narrowest) = + fold the rest of the chrome."""
        bp = self.get_current_breakpoint()
        self._set_header_narrow(bp is not None)
        self._set_panes_narrow(bp in (self._bp_panes, self._bp_ultra))
        self._set_ultra_narrow(bp is self._bp_ultra)

    def _set_header_narrow(self, narrow):
        """Fold the secondary header controls (lexicon, bookmarks, swap) into
        the overflow ⋯ menu when the full header no longer fits, and restore
        them when it does."""
        if narrow == self._header_narrow:
            return
        self._header_narrow = narrow
        if narrow:
            self.add_css_class('narrow')
        else:
            self.remove_css_class('narrow')
        for w in (self._study_box, self._bookmark_btn):
            w.set_visible(not narrow)
        self._swap_btn.set_visible(
            not narrow and self._btn_split.get_active())
        self._overflow_btn.set_visible(narrow)

    def _set_panes_narrow(self, narrow):
        """Collapse to a single visible pane when two get too cramped. Reuses
        the single/split visibility plumbing; the user's wide-mode split choice
        is preserved and restored when the window widens again."""
        if narrow == self._panes_narrow:
            return
        self._panes_narrow = narrow
        # Single-column width: let the cross-ref bar drop its title eyebrow so
        # the chips aren't squeezed down to one clipped reference.
        self._crossref_panel.set_compact(narrow)
        split = self._btn_split.get_active()
        for pane in (self.pane1, self.pane2):
            pane.set_alone(narrow or not split)
        if narrow:
            self._view_box.set_visible(False)
            self._narrow_switch_box.set_visible(split)
            # No divider in single-pane: hide the drag grip (it would otherwise
            # linger at the far edge where the collapsed paned puts it).
            self._pane_grip.set_visible(False)
            self._apply_narrow_pane()
        else:
            self._narrow_switch_box.set_visible(False)
            self._view_box.set_visible(True)
            self._set_pane_visible(self.pane1, True)
            self._set_pane_visible(self.pane2, split)

    def _set_ultra_narrow(self, narrow):
        """Stricter desktop-narrow mode: fold the remaining nav/search/switcher
        into the overflow ⋯ too, leaving only menu · passage title · ⋯ · system
        buttons, and tighten the reading margins. Chrome gives way so the text
        keeps reflowing instead of clipping."""
        if narrow == self._ultra_narrow:
            return
        self._ultra_narrow = narrow
        for w in (self._back_btn, self._fwd_btn, self._search_btn):
            w.set_visible(not narrow)
        if narrow:
            self._narrow_switch_box.set_visible(False)
        else:
            # Restore the in-header switcher if we're still in collapsed-panes
            # territory and split; sync it to the active pane.
            show_switch = self._panes_narrow and self._btn_split.get_active()
            self._narrow_switch_box.set_visible(show_switch)
            if show_switch:
                btn = (self._narrow_btn2 if self._narrow_pane == 2
                       else self._narrow_btn1)
                if not btn.get_active():
                    btn.set_active(True)
        margin = 12 if narrow else 26
        self.pane1.set_reading_margin(margin)
        self.pane2.set_reading_margin(margin)
        # The search split's min-sidebar-width is a hard minimum that
        # propagates up to the window even while the sidebar is hidden —
        # below 420px the window under-allocates (Adwaita warns) and the
        # open panel overflows the right edge. Drop the floor here so the
        # sidebar fills the window instead (measured: a collapsed OSV
        # sizes its sidebar to min(max-sidebar-width, window width));
        # restore the 420px floor when leaving the ultra band.
        self._search_split.set_min_sidebar_width(0 if narrow else 420)
        self._card_split.set_min_sidebar_width(0 if narrow else 420)
        self._menu_split.set_min_sidebar_width(0 if narrow else 340)
        self._apply_menu_ultra_narrow()

    def _apply_menu_ultra_narrow(self):
        """Let the menu sidebar shrink cleanly inside ultra-narrow windows.

        Adw.OverlaySplitView propagates its sidebar's minimum width to the
        window even while closed; dropping horizontal NEVER policy and
        folding the footer button labels keeps the window below 360px."""
        if not self._menu_panel_built:
            return
        narrow = self._ultra_narrow
        hpol = (Gtk.PolicyType.AUTOMATIC if narrow else Gtk.PolicyType.NEVER)
        for sc in (self._menu_scroll, self._appear_scroll):
            sc.set_policy(hpol, Gtk.PolicyType.AUTOMATIC)
        for lbl in self._menu_footer_labels:
            lbl.set_visible(not narrow)

    def _apply_narrow_pane(self):
        """While collapsed, show exactly one pane: pane 1 in single mode, or the
        switcher-selected pane in split mode."""
        if not self._btn_split.get_active():
            self._set_pane_visible(self.pane1, True)
            self._set_pane_visible(self.pane2, False)
            return
        sel2 = self._narrow_pane == 2
        self._set_pane_visible(self.pane1, not sel2)
        self._set_pane_visible(self.pane2, sel2)

    def _on_narrow_switch(self, btn):
        if not btn.get_active():
            return
        self._select_narrow_pane(2 if btn is self._narrow_btn2 else 1)

    def _select_narrow_pane(self, n):
        """Show pane n while collapsed. Used by both the in-header switcher and
        the overflow rows (when the switcher itself is folded away in ultra)."""
        self._narrow_pane = n
        self._apply_narrow_pane()
        btn = self._narrow_btn2 if n == 2 else self._narrow_btn1
        if not btn.get_active():
            btn.set_active(True)

    def _build_overflow_content(self):
        """Popover body for the header overflow ⋯ menu: the secondary controls
        that don't fit a narrow header, as flat rows that delegate to the same
        handlers and then dismiss."""
        box = menu_page()

        def row(mark, label, handler, sensitive=True, checked=None,
                radio=False):
            btn = menu_row(mark, label, checked=checked, radio=radio)
            btn.set_sensitive(sensitive)

            def on_click(_b, h=handler):
                self._overflow_pop.popdown()
                h()
            btn.connect('clicked', on_click)
            box.append(btn)

        def icon(name):
            return Gtk.Image.new_from_icon_name(name)

        def glyph(markup):
            lbl = Gtk.Label()
            lbl.set_markup(markup)
            return lbl

        def toggle(mark, label, button):
            row(mark, label, lambda: button.set_active(not button.get_active()),
                sensitive=button.get_sensitive(), checked=button.get_active())

        # Ultra-narrow: nav + search fold in here too (they stay in the header
        # at the wider narrow band).
        if self._ultra_narrow:
            row(icon('scriptura-go-previous-symbolic'),
                _('Go back'), lambda: self._on_nav_back(None),
                sensitive=bool(self._nav_back))
            row(icon('scriptura-go-next-symbolic'),
                _('Go forward'), lambda: self._on_nav_fwd(None),
                sensitive=bool(self._nav_fwd))
            row(icon('scriptura-system-search-symbolic'),
                _('Search'), lambda: self._on_search_clicked(None))
            box.append(menu_separator())

        # The reading tools, each under its header toggle's own mark.
        toggle(glyph('<span size="large">‎א</span><span size="small">Ω</span>'),
               _('Greek / Hebrew lexicon'), self.lex_toggle)
        toggle(glyph('<span size="large"><i>f</i></span>'
                     '<span size="small">*</span>'),
               _('Footnotes'), self.fnote_toggle)
        toggle(glyph('<span size="large">※</span>'),
               _('Cross-references'), self.xref_toggle)
        arcade = Gtk.DrawingArea(content_width=15, content_height=18)
        arcade.set_valign(Gtk.Align.CENTER)
        arcade.set_draw_func(_draw_harmony_glyph)
        toggle(arcade, _('Gospel parallels'), self.harmony_toggle)
        box.append(menu_separator())

        row(icon('scriptura-user-bookmarks-symbolic'),
            _('Bookmarks'), self._show_bookmarks)

        if self._btn_split.get_active():
            row(icon('scriptura-object-flip-horizontal-symbolic'),
                _('Swap pane modules'), lambda: self._on_swap_clicked(None))

        # Ultra-narrow: the 1/2 pane switcher folds in here too (it's hidden
        # from the header at this width).
        if self._ultra_narrow and self._btn_split.get_active():
            row(glyph('1'), _('Show pane 1'),
                lambda: self._select_narrow_pane(1),
                checked=self._narrow_pane == 1, radio=True)
            row(glyph('2'), _('Show pane 2'),
                lambda: self._select_narrow_pane(2),
                checked=self._narrow_pane == 2, radio=True)
        return box

    def _on_swap_clicked(self, _btn):
        a = self.pane1.module
        b = self.pane2.module
        if a == b:
            return
        # No explicit position transfer needed: each _apply_module_change
        # snapshots the outgoing module's position into module_positions
        # before the change, then looks up the incoming module's saved
        # position and applies it. Cross-pane scroll memory comes from
        # the shared store, not from threading position through the swap.
        self.pane1._apply_module_change(b)
        self.pane2._apply_module_change(a)
        self._toast(_('Swapped: {a} ↔ {b}').format(a=a, b=b))

    def _on_close_request(self, _win):
        # A download runs on a daemon thread and dies with the process.
        # Closing this window ends the process, so say so first, as the
        # welcome screen does for its own.
        import downloads
        if downloads.busy() and not getattr(self, '_quit_anyway', False):
            self._ask_quit_mid_download()
            return True
        # Persist current session state so the next launch restores it.
        # close-request fires before destruction; return False to allow
        # the close to proceed.
        try:
            # The Annotations window is transient, not an application
            # window: closing this one ends the process without closing it,
            # and its queued autosave dies with the loop. Write it first.
            if self._annotations_win is not None:
                self._annotations_win._autosave.flush()
            is_max = bool(self.is_maximized())
            settings.put('window_maximized', is_max)
            # When maximized, get_width/get_height return the maximized
            # size — saving that would lose the user's preferred restored
            # size. Only update the dimension keys when we have a real
            # unmaximized size to record.
            if not is_max:
                settings.put('window_width', int(self.get_width()))
                settings.put('window_height', int(self.get_height()))
            book, chapter = self._current_loc
            settings.put('last_book', book)
            settings.put('last_chapter', int(chapter))
            settings.put('pane1_module', self.pane1.module)
            settings.put('pane2_module', self.pane2.module)
            # Snapshot both panes' current positions into the shared
            # module_positions store so each module reopens where it
            # was last viewed regardless of which pane shows it next.
            self.pane1._save_position_to_module_state()
            if not getattr(self.pane2, '_deferred_initial_load', False):
                self.pane2._save_position_to_module_state()
            # Force synchronous writes — the debounced timers above
            # would otherwise still be waiting when the process exits,
            # and the final session state would be lost.
            settings.flush()
            module_positions.flush()
        except Exception:
            _log.exception('close-save failed')
        show_updates = getattr(self, '_show_updates', None)
        if show_updates is not None:
            updates.unlisten(show_updates)
        night_monitor = getattr(self, '_night_monitor', None)
        if night_monitor is not None:
            night_monitor.stop()
            self._night_monitor = None
        stop_today = getattr(self, '_stop_today_listen', None)
        if stop_today is not None:
            stop_today()
        present = getattr(self, '_present', None)
        if present is not None:
            if getattr(present, '_present_dark_handler', 0):
                Adw.StyleManager.get_default().disconnect(
                    present._present_dark_handler)
                present._present_dark_handler = 0
            tasks.cancel(f'present:{id(present)}')
        tools_fold = getattr(self, '_tools_fold_timer', 0)
        if tools_fold:
            GLib.source_remove(tools_fold)
            self._tools_fold_timer = 0
        slider_idle = getattr(self, '_slider_idle_id', 0)
        if slider_idle:
            GLib.source_remove(slider_idle)
            self._slider_idle_id = 0
        dark_handler = getattr(self, '_today_dark_handler', None)
        if dark_handler is not None:
            Adw.StyleManager.get_default().disconnect(dark_handler)
            self._today_dark_handler = None
        if getattr(self, '_header_css', None) is not None:
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.remove_provider_for_display(
                    display, self._header_css)
            self._header_css = None
        return False

    def _ask_quit_mid_download(self):
        import downloads
        jobs = downloads.active()
        if len(jobs) == 1:
            body = _('{name} hasn’t finished. Quit now and it stops; the '
                     'Module Manager can pick it up again.').format(
                         name=jobs[0].title)
        else:
            body = ngettext(
                '{n} download hasn’t finished. Quit now and it stops; the '
                'Module Manager can pick it up again.',
                '{n} downloads haven’t finished. Quit now and they stop; '
                'the Module Manager can pick them up again.',
                len(jobs)).format(n=len(jobs))
        dialog = Adw.AlertDialog(heading=_('Quit while downloading?'),
                                 body=body)
        dialog.add_response('keep', _('Keep Downloading'))
        dialog.add_response('quit', _('Quit'))
        dialog.set_response_appearance('quit',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('keep')
        dialog.set_close_response('keep')
        dialog.connect('response', self._on_quit_mid_download)
        dialog.present(self)

    def _on_quit_mid_download(self, _dialog, response):
        if response != 'quit':
            return
        # Set first, or close() would ask the same question again.
        self._quit_anyway = True
        self.close()

    # ── Search ────────────────────────────────────────────────────────────────

    def _on_search_result(self, book, chapter, verse):
        # Stash the query on any pane whose current module matches the
        # search panel's module, so _apply_search_highlight can paint the
        # matched word(s) once the chapter re-renders.
        query = self._search_panel._entry.get_text().strip()
        case = self._search_panel._case_btn.get_active()
        if query:
            import search_controller
            target_mod = self._search_panel._current_module()
            # 'All Bibles' has no single source module — highlight on whatever
            # each pane is showing; otherwise only the matching module's pane.
            all_bibles = target_mod == search_controller.ALL_BIBLES
            for pane in (self.pane1, self.pane2):
                if all_bibles or pane.module == target_mod:
                    pane._pending_search_highlight = (query, case)
        self._go_to(book, chapter, verse)

    # ── Verse select / cross-references ──────────────────────────────────────

    def _on_verse_select(self, source_pane, verse_num):
        # The source pane reports its own displayed verse number, which on
        # a versification-mapped module (Vulgate/Synodal psalter) is that
        # module's numbering. Normalize to app-space here so the partner
        # pane and the (KJV-keyed) cross-reference panel both receive the
        # one shared reference space; select_verse maps back per receiver.
        verse_num = sword_bridge.map_verse_to_app(
            source_pane.module, source_pane.book, source_pane.chapter,
            verse_num)
        for pane in [self.pane1, self.pane2]:
            if pane is not source_pane:
                pane.select_verse(verse_num)
        if (source_pane.book and source_pane.chapter
                and self.xref_toggle.get_active()):
            if source_pane.book in BOOKS:
                self._crossref_panel.load(
                    source_pane.book, source_pane.chapter, verse_num,
                    source_pane.module)
                self._crossref_revealer.set_reveal_child(True)
            else:
                # Neither TSK nor OpenBible indexes the books outside the 66,
                # and the panel reads "no refs" as "no source installed" — so
                # a verse in Wisdom drew a bar telling the reader to install
                # TSK, which would not cover Wisdom either. Withdraw the bar
                # instead, and take any stale one with it.
                self._crossref_revealer.set_reveal_child(False)
        # They've engaged a verse — the moment to reveal the deeper gesture.
        self._hints.maybe_fire('first_verse_click')

    def _on_crossref_clicked(self, book, chapter, verse):
        if book not in BOOKS:
            return
        # Prefer pane2 in split view, but fall back to pane1 if pane2 is
        # hidden or showing a non-Bible resource (devotional, lexicon,
        # dictionary, generic book). If neither pane can navigate, do nothing.
        if self.pane2.get_visible() and self.pane2._is_verse_navigable():
            target = self.pane2
        elif self.pane1._is_verse_navigable():
            target = self.pane1
        else:
            return
        if target is self.pane1 and not self.pane1._sync_btn.get_active():
            # Pane 1 follows the window: go the window's way, so the jump
            # has a Back entry and the header names where it went.
            self._go_to(book, chapter, verse)
            return
        target.force_navigate(book, chapter, verse)

    def _show_crossref_menu(self, book, chapter, verse, widget):
        if book not in BOOKS:
            return
        popover = menu_popover()
        popover.set_parent(widget)
        free_when_closed(popover)

        box = menu_page()
        box.append(menu_title(f'{book_label(book)} {chapter}:{verse}'))

        def add(mark, label, act, refused=None):
            row = menu_row(mark, label)
            if refused:
                row.set_sensitive(False)
                row.set_tooltip_text(refused)
            row.connect('clicked', lambda _b: (popover.popdown(), act()))
            box.append(row)

        add(Gtk.Label(label='1'), _('Open in pane 1'),
            lambda: self.pane1.force_navigate(book, chapter, verse),
            None if self.pane1._is_verse_navigable()
            else _('Pane 1 is not showing a Bible or commentary'))
        add(Gtk.Label(label='2'), _('Open in pane 2'),
            lambda: self.pane2.force_navigate(book, chapter, verse),
            _('Switch to split view to use pane 2')
            if not self.pane2.get_visible()
            else None if self.pane2._is_verse_navigable()
            else _('Pane 2 is not showing a Bible or commentary'))

        # Into the sermon being written, when there is one. A cross-reference
        # is the commonest thing to want in a manuscript and the slowest to
        # retype, and the row names the sermon so it cannot be wrong about
        # where it went.
        import sermons
        target = sermons.most_recent()
        if target is not None:
            box.append(menu_separator())
            add(Gtk.Image.new_from_icon_name('scriptura-sermons-symbolic'),
                _('Add to “{title}”').format(
                    title=short_title(target['title']) or _('Untitled sermon')),
                lambda: self._collect_reference(target['id'], book, chapter,
                                                verse))

        popover.set_child(box)
        popover.popup()

    def _collect_reference(self, sermon_id, book, chapter, verse):
        """Put one reference into a sermon — the cross-reference door.

        The reference alone, not the verse text: a cross-reference is a
        pointer the preacher follows while writing, and the body's own parser
        turns the line into a link because it is spelled the way the reader's
        language spells it.
        """
        import annotations as annotations_store
        app = annotations_store.app_verse(self.pane1.module, book, chapter,
                                          verse)
        anchor = {'book': book, 'chapter': chapter,
                  'verses': [app] if app is not None else []}
        self.collect_into_sermon(sermon_id,
                                 f'{book_label(book)} {chapter}:{verse}',
                                 anchor)

    def _hide_crossref(self):
        self._crossref_revealer.set_reveal_child(False)

    # ── Annotations ───────────────────────────────────────────────────────────

    def _on_annotations_clicked(self, _btn):
        self._open_annotations()

    def _open_annotations(self, new_entry=None, new_sermon=None):
        """Show the Annotations window, optionally starting a journal entry
        or a sermon.

        An already-open window is reused rather than replaced — a second one
        would show the same store twice and autosave from both.
        """
        if self._annotations_win is not None and self._annotations_win.get_visible():
            self._annotations_win.present()
            if new_entry is not None:
                self._annotations_win.start_entry(**new_entry)
            if new_sermon is not None:
                self._annotations_win.start_sermon(**new_sermon)
            return
        self._annotations_win = _annotations_window_cls()(
            on_navigate=self._on_annotations_navigate,
            on_annotation_changed=self._refresh_panes,
            reading_module=lambda: self.pane1.module,
            new_entry=new_entry,
            new_sermon=new_sermon,
            transient_for=self,
            modal=False,
        )
        # It owns its Esc: leave writing mode first, and never close while
        # the reader is typing (AnnotationsWindow._on_escape).
        self._attach_esc_close(self._annotations_win, '_annotations_win',
                               esc=False)
        # The plan's tiles carry a dot for a day that was written about, and
        # nothing else rebuilds that grid within a session — so an entry
        # written just now would not show until the plan changed.
        self._annotations_win.connect(
            'close-request', lambda _w: self._refresh_plan_dots() or False)
        self._annotations_win.present()

    def _today_collect(self):
        """Today's liturgical designation key, or None when the reader keeps
        no calendar. Provenance for a page of writing begun now: which Sunday
        it was written for cannot be recovered afterwards."""
        tradition = settings.get('church_calendar')
        if not tradition:
            return None
        import church_year
        return church_year.collect_key(datetime.date.today(), tradition)

    def _sermon_about_here(self):
        """The keyboard door to a sermon on the passage in view.

        Anchored to the chapter, as the journal's own keyboard door is: this
        is the shortcut you reach for having read something, and a sermon is
        rarely on one verse.
        """
        pane = self._bible_pane_in_view()
        if pane is None:
            self._toast(_('Open a Bible or commentary to start a sermon on a '
                          'chapter'))
            return
        anchors = []
        if pane.book:
            anchors = [{'book': pane.book, 'chapter': pane.chapter,
                        'verses': []}]
        self._open_annotations(new_sermon={
            'anchors': anchors, 'collect': self._today_collect()})

    def _open_sermon(self, sermon_id):
        """Show one sermon — where a search result for a manuscript leads."""
        self._open_annotations()
        self._annotations_win.select_sermon(sermon_id)

    def collect_into_sermon(self, sermon_id, text, anchor=None):
        """Put collected text into a sermon from anywhere in the reading UI.

        Goes through the open Annotations window when there is one, because a
        sermon open in its editor owns its buffer; otherwise straight to the
        store. Returns whether it landed.

        The toast is here rather than at each door: the reader is looking at
        the reading page and nothing visible moved, so every door owes them
        the same confirmation, naming the manuscript it went into.
        """
        import sermons
        win = self._annotations_win
        if win is not None and win.get_visible():
            landed = win.collect_into(sermon_id, text, anchor)
        else:
            landed = sermons.append(sermon_id, text, anchor) is not None
        if landed:
            sermon = sermons.get(sermon_id)
            self._toast(_('Added to “{title}”').format(
                title=(sermon or {}).get('title') or _('Untitled sermon')))
        return landed

    def _open_journal_entry(self, entry_id):
        """Show one journal entry — where a search result for the reader's
        own writing leads."""
        self._open_annotations()
        self._annotations_win.select_entry(entry_id)

    def _open_journal_on(self, book, chapter):
        """Show what has been written about one chapter — the door from the
        reading page's study menu."""
        self._open_annotations()
        self._annotations_win.show_entries_on(book, chapter)

    def _open_sermons_on(self, book, chapter):
        """Show what has been preached from one chapter — the study menu's
        other backward-looking door."""
        self._open_annotations()
        self._annotations_win.show_sermons_on(book, chapter)

    def _write_about_today(self):
        """The Today door — the reason the journal is worth building.

        The day's readings are already on screen, the plan day is already
        counted and the church-year designation is already resolved, so the
        entry arrives anchored and stamped with nothing typed for the reader.
        An anchor is a chapter: a whole chapter's carries no verses, a
        passage's carries the verses it reads there.
        """
        anchors, plan = [], None
        plan_id, start_date = reading_plans.get_active()
        if plan_id and start_date:
            days = reading_plans.get_plan_days(plan_id)
            if days:
                idx, _finished = reading_plans.plan_anchor(
                    plan_id, start_date, len(days))
                for book, c, v, c2, v2 in reading_plans.passages(days[idx]):
                    for ch in range(c, c2 + 1):
                        lo = v if ch == c and v else 1
                        hi = v2 if ch == c2 and v2 else 0
                        if lo > 1 and not hi:
                            hi = sword_bridge.verse_count(book, ch)
                        anchors.append({'book': book, 'chapter': ch,
                                        'verses': list(range(lo, hi + 1))})
                plan = {'id': plan_id, 'day': idx}
        collect = None
        tradition = settings.get('church_calendar')
        if tradition:
            import church_year
            collect = church_year.collect_key(datetime.date.today(), tradition)
        self._open_annotations({'anchors': anchors, 'plan': plan,
                                'collect': collect})

    # ── The passage actions, from the keyboard ────────────────────────────
    # Each takes the reader's selection, else the verse they are on, else
    # the whole chapter — and each calls exactly the function the study menu
    # calls, so the two doors can never drift apart.

    def _print_passage(self):
        # In the Family Tree and The Book of Generations, print what is on
        # screen, as their own Print buttons do. Aimed at the pane's hidden
        # text, Ctrl+P used to print an empty passage.
        focused = self._pane_in_view()
        if focused is not None and focused._is_family \
                and focused._family_tree.can_print():
            focused._family_tree.print_poster()
            return
        if focused is not None and focused._is_genealogy \
                and focused._genealogy.can_print():
            focused._genealogy.print_charts()
            return
        pane = self._bible_pane_in_view()
        if pane is None:
            self._toast(_('Open a Bible or commentary to print a passage'))
            return
        if not pane.book:
            return
        import passage_print
        passage_print.print_passage(pane, pane.current_verses())

    def _export_passage(self):
        pane = self._bible_pane_in_view()
        if pane is None:
            self._toast(_('Open a Bible or commentary to export a passage'))
            return
        if not pane.book:
            return
        import export_dialog
        export_dialog.export_passage(pane, pane.current_verses())

    def _bible_pane_in_view(self):
        """The pane a verse action acts on: the one in use if it shows a
        Bible or commentary, else the other one if that does and is showing,
        else None. A devotional, a book or the Harmony has no verses to
        print, export or compare."""
        pane = self._pane_in_view()
        # With the focus outside both panes `_pane_in_view` answers pane 1,
        # which a narrow window may be hiding behind pane 2.
        if pane.get_visible() and pane._is_verse_navigable():
            return pane
        other = self.pane2 if pane is self.pane1 else self.pane1
        if other.get_visible() and other._is_verse_navigable():
            return other
        return None

    def _compare_verse(self):
        """One verse, so the selection's first is what it compares."""
        pane = self._bible_pane_in_view()
        if pane is None:
            self._toast(_('Open a Bible or commentary to compare a verse'))
            return
        if not pane.book:
            return
        verses = pane.current_verses()
        if not verses:
            if pane._on_toast:
                pane._on_toast(_('Choose a verse to compare'))
            return
        import annotation_dialogs
        annotation_dialogs.compare_translations(pane, verses[0])

    def _write_about_here(self):
        """The keyboard door: an entry on the passage in view.

        Anchored to the chapter rather than to a verse — this is the shortcut
        you reach for having read something, and a verse-level anchor is what
        the study menu's own entry is for.
        """
        pane = self._bible_pane_in_view()
        if pane is None:
            self._toast(_('Open a Bible or commentary to write about a '
                          'chapter'))
            return
        if not pane.book:
            return
        self._open_annotations({'anchors': [
            {'book': pane.book, 'chapter': pane.chapter, 'verses': []}]})

    def _refresh_panes(self, book, chapter, verse):
        """Called by the Annotations window when a mark changes there.
        Surgical: refresh only the affected verse on whichever pane(s) are
        showing that chapter. No full re-render, no scroll movement.

        `verse` is app space — the store's — so each pane is asked for its own
        number before the refresh, or a Synodal psalter would repaint the
        wrong line."""
        for pane in (self.pane1, self.pane2):
            if pane.book == book and pane.chapter == chapter:
                if verse is None:
                    pane._update_chapter_note_indicator()
                else:
                    pane._refresh_verse_annotation(
                        annotations.module_verse(
                            pane.module, book, chapter, verse))

    def _on_annotations_navigate(self, book, chapter, verse):
        self._go_to(book, chapter, verse)

    # ── Modules ───────────────────────────────────────────────────────────────

    def _attach_esc_close(self, win, slot_name=None, esc=True):
        # `esc=False` for a window that owns its Esc: this controller runs in
        # the bubble phase ahead of the window's own shortcuts, so it would
        # close the window before anything there saw the key.
        if esc:
            ctrl = Gtk.EventControllerKey.new()
            ctrl.connect('key-pressed',
                lambda c, kv, kc, s: win.close() or True if kv == Gdk.KEY_Escape else False)
            win.add_controller(ctrl)
        # Clear the slot on `self` when the window closes, so the next open
        # creates a fresh window instead of presenting a destroyed one.
        if slot_name:
            def _clear(_w):
                if getattr(self, slot_name, None) is win:
                    setattr(self, slot_name, None)
                return False
            win.connect('close-request', _clear)

    def _on_hotkeys_clicked(self, _btn):
        self._open_shortcuts_dialog()

    # ── About ─────────────────────────────────────────────────────────────────

    def _on_about_clicked(self, _btn):
        from _version import __version__
        dlg = Adw.AboutDialog(
            application_name='Scriptura',
            application_icon='io.github.andresmessina_SDG.Scriptura',
            developer_name='Andres Messina',
            version=__version__,
            # Says what the app does, not which desktop it came from. It
            # read "GNOME-native" until 2026-09-19; the app IS built to the
            # GNOME HIG and ARCHITECTURE.md still says so, but that is a
            # design statement for us, and in a KDE reader's software centre
            # it reads as "not for you".
            comments=_('Bible study with SWORD modules, Strong’s lexicon, '
                       'cross-references, and reading plans.'),
            website='https://github.com/andresmessina-SDG/scriptura',
            issue_url='https://github.com/andresmessina-SDG/scriptura/issues',
            license_type=Gtk.License.GPL_3_0,
            copyright='© 2026 Andres Messina',
        )
        dlg.add_credit_section(_('Data'), [
            _('SWORD Project (CrossWire Bible Society) — modules and data layer'),
            _('OpenBible.info — cross-references (CC-BY)'),
            _('United Bible Societies — parallel passages (CC BY-SA 4.0), renumbered with STEPBible’s versification table (CC BY)'),
            _('Thompson Chain-Reference topics (CrossWire, public domain) — chain links'),
            _('Dodson Greek Lexicon — public-domain NT Greek definitions'),
            _('Hebrew words of Strong’s dictionary, and Brown-Driver-Briggs (edited) — Open Scriptures Hebrew Bible Project (CC BY 4.0)'),
            _('Tyndale Open Bible Dictionary and Study Notes — Tyndale House Publishers (CC BY-SA 4.0)'),
            _('eBible.org — modern translation catalog and texts'),
            _('Berean Standard Bible audio — chapters read by Bob Souer (CC0)'),
            _('King James Version audio — Deep Dive Bible (CC0)'),
            _('HistoricalChristianFaith Commentaries Database — historical commentary pack'),
            _('Reina-Valera 1909 (eBible.org) — Spanish word renderings, public domain'),
            _('Russian Literal Open Bible (Door43) — Russian word renderings (CC BY-SA 4.0)'),
        ])
        dlg.add_acknowledgement_section(_('Built with'), [
            'GTK4 + libadwaita',
            'Python 3 / PyGObject',
            'SQLite FTS5 full-text search',
        ])
        dlg.present(self)

    # Display spec for the Keyboard Shortcuts dialog. Each row is
    # (description, kind, value):
    #   'action'  → value is an action name; its accelerator is read from
    #               _action_accels (single source of truth — can't drift).
    #   'accel'   → value is an accelerator string handled elsewhere
    #               (the contextual key controller).
    #   'gesture' → value is (modifier accel, text): a gesture made with a key
    #               held. The key draws as a keycap. A gesture with no key
    #               has no row: Adw.ShortcutsItem draws "No Shortcut" beside
    #               it, so scrolling over the title is told in its tooltip.
    _SHORTCUT_SECTIONS: list[Any] = [
        (N_('Navigation'), [
            (N_('Quick jump to any reference (e.g. John 3:16)'), 'action', 'goto'),
            (N_('Go back'), 'action', 'go-back'),
            (N_('Go forward'), 'action', 'go-forward'),
            (N_('Previous chapter'), 'action', 'prev-chapter'),
            (N_('Next chapter'), 'action', 'next-chapter'),
            (N_('Previous book'), 'action', 'prev-book'),
            (N_('Next book'), 'action', 'next-book'),
            (N_('First verse of current chapter'), 'accel', 'Home'),
            (N_('Last verse of current chapter'), 'accel', 'End'),
        ]),
        (N_('Reading with the keyboard'), [
            (N_('Move between verses'), 'accel', 'Up Down'),
            (N_('Move between sense-units'), 'accel', 'bracketleft bracketright'),
            (N_('Study menu for the current verse'), 'accel', 'Return'),
            (N_('Study menu (context-menu key)'), 'accel', '<Shift>F10'),
            (N_('Step through the words of a verse'), 'accel', 'Left Right'),
            (N_('Look up the word, or open its footnote'), 'accel', 'Return'),
            (N_('Back from words to verses'), 'accel', 'Escape'),
        ]),
        (N_('Panes and view'), [
            (N_('Focus left pane'), 'action', 'focus-pane-1'),
            (N_('Focus right pane'), 'action', 'focus-pane-2'),
            (N_('Cycle between panes'), 'action', 'focus-other-pane'),
            (N_('Open / close search panel'), 'action', 'search'),
            (N_('Next search result'), 'action', 'search-next'),
            (N_('Previous search result'), 'action', 'search-prev'),
            (N_('Increase font size'), 'action', 'zoom-in'),
            (N_('Decrease font size'), 'action', 'zoom-out'),
            (N_('Zoom font (or pinch on touchpad)'), 'gesture', ('<Control>', N_('Ctrl + scroll'))),
            (N_('Narrow the left pane'), 'action', 'split-narrow'),
            (N_('Widen the left pane'), 'action', 'split-widen'),
            (N_('Even up the split'), 'action', 'split-even'),
            (N_('Reading mode (chrome hidden)'), 'action', 'reading-mode'),
            (N_('Close search, jump bar, or menu'), 'accel', 'Escape'),
        ]),
        (N_('Presentation'), [
            (N_('Present the passage full-screen'), 'action', 'present-mode'),
            (N_('Next page'), 'accel', 'Right'),
            (N_('Previous page'), 'accel', 'Left'),
            (N_('First page'), 'accel', 'Home'),
            (N_('Last page'), 'accel', 'End'),
            (N_('One verse per page'), 'accel', 'v'),
            (N_('Larger / smaller text'), 'accel', 'plus minus'),
            (N_('Jump to a passage'), 'action', 'goto'),
            (N_('Exit presentation'), 'accel', 'Escape'),
        ]),
        # Keys of the Annotations window, which has no dialog of its own.
        (N_('Writing'), [
            (N_('New journal entry or sermon'), 'accel', '<Ctrl>n'),
            (N_('Show or hide the list'), 'accel', 'F9'),
            (N_('Writing mode'), 'accel', 'F11'),
            (N_('Leave writing mode'), 'accel', 'Escape'),
            (N_('Bold, italic'), 'accel', '<Ctrl>b <Ctrl>i'),
            (N_('Body, Heading, Subheading, Minor Heading'), 'accel',
             '<Ctrl>0 <Ctrl>1 <Ctrl>2 <Ctrl>3'),
            (N_('Find and replace'), 'accel', '<Ctrl>f <Ctrl>h'),
            (N_('Next or previous match'), 'accel', '<Ctrl>g <Ctrl><Shift>g'),
            (N_('Next or previous table cell'), 'accel', 'Tab <Shift>Tab'),
            (N_('Preach a sermon full-screen'), 'accel', 'F5'),
            (N_('Go straight to a reference'), 'gesture', ('<Control>', N_('Ctrl + click'))),
            (N_('Close the window'), 'accel', '<Ctrl>w'),
        ]),
        (N_('The Bible Family Tree'), [
            (N_('Walk the Family from Bible to Bible'), 'accel',
             'Up Down Left Right'),
            (N_('Open a Bible’s card'), 'accel', 'Return'),
        ]),
        (N_('General'), [
            (N_('Annotations and journal'), 'action', 'annotations'),
            (N_('Write a journal entry about this chapter'), 'action',
             'write-entry'),
            (N_('Start a sermon on this chapter'), 'action', 'write-sermon'),
            (N_('Copy selection with reference'), 'accel', '<Ctrl>c'),
            (N_('Print the passage'), 'action', 'print-passage'),
            (N_('Export the passage'), 'action', 'export-passage'),
            (N_('Compare translations of this verse'), 'action',
             'compare-verse'),
            (N_('Bookmark this verse or page, or remove the bookmark'),
             'action', 'bookmark'),
            (N_('Open the bookmarks'), 'action', 'bookmarks'),
            (N_('Preferences'), 'action', 'preferences'),
            (N_('Keyboard shortcuts'), 'action', 'show-help-overlay'),
        ]),
    ]

    def _open_shortcuts_dialog(self):
        """Native shortcuts dialog (Adw.ShortcutsDialog, libadwaita 1.8+ —
        the official successor to the deprecated Gtk.ShortcutsWindow, which
        is why a hand-rolled Adw.Dialog used to live here). Built from
        _SHORTCUT_SECTIONS; _action_accels stays the single source of truth
        for action accelerators, so the dialog and the dispatch can't
        drift. 'gesture' rows draw the held key as a keycap, with the
        gesture as the subtitle."""
        dialog = Adw.ShortcutsDialog()
        for section, rows in self._SHORTCUT_SECTIONS:
            sec = Adw.ShortcutsSection.new(_(section))
            for desc, kind, value in rows:
                if kind == 'gesture':
                    item = Adw.ShortcutsItem.new(_(desc), value[0])
                    item.set_subtitle(_(value[1]))
                else:
                    accel = (self._action_accels[value][0]
                             if kind == 'action' else value)
                    item = Adw.ShortcutsItem.new(_(desc), accel)
                sec.add(item)
            dialog.add(sec)
        dialog.present(self)

    def open_modules(self):
        """The Module Manager, from outside the menu (the module picker's
        Update available)."""
        self._on_modules_clicked(None)

    def _on_hymnal_clicked(self, _row):
        """Show the Hymnal, reusing a window already open."""
        if self._hymnal_win is not None and self._hymnal_win.get_visible():
            self._hymnal_win.present()
            return
        from hymnal_window import HymnalWindow
        self._hymnal_win = HymnalWindow(
            on_navigate=self._on_annotations_navigate,
            appearance=lambda: self.pane1.reading_appearance(),
            transient_for=self,
            modal=False,
        )
        # It owns its Esc: back from a hymn to the list first, then close.
        self._attach_esc_close(self._hymnal_win, '_hymnal_win', esc=False)
        self._hymnal_win.present()

    def _on_modules_clicked(self, _btn):
        if self._modules_win is not None and self._modules_win.get_visible():
            self._modules_win.present()
            return
        from module_manager import ModuleManagerWindow
        self._modules_win = ModuleManagerWindow(
            on_modules_changed=self._on_modules_changed,
            on_show_in_family=self._manager_show_in_family,
            on_see_line=self._manager_see_line,
            transient_for=self,
            modal=False,
        )
        self._attach_esc_close(self._modules_win, '_modules_win')
        self._modules_win.present()

    def show_interlinear_downloads(self):
        """The lexicon panel's way to a word's parsing."""
        self._on_modules_clicked(None)
        self._modules_win.show_interlinears()

    def _on_modules_changed(self):
        self.pane1.refresh_modules()
        self.pane2.refresh_modules()
        # The Family Tree marks what is installed and reads its verses from
        # it; a refresh alone left a Bible just installed from Read the
        # difference offering to be installed, and the Line calling it not.
        for pane in (self.pane1, self.pane2):
            hm = getattr(pane, '_harmony', None)
            if hm is not None:
                hm.invalidate_texts()
            if getattr(pane, '_is_family', False):
                pane._family_tree.render()
            elif getattr(pane, '_is_harmony', False) and hm is not None:
                hm.render()
        # A same-module refresh doesn't fire on_module_switched, but an
        # install can still change capability (e.g. an eBible re-download
        # that now carries notes).
        self._update_fnote_sensitivity()

    # ── Lexicon word click ────────────────────────────────────────────────────

    def _on_word_study_nav(self, book, chapter, verse):
        # A verse link (a Strong's word-study jump, or a Scripture-in-Stone
        # artifact chip) needs a Bible on screen to land in. Word-study clicks
        # always come from a Bible pane, so one is already visible; but the
        # archaeology gallery isn't verse-keyed, so in single-pane mode there
        # may be no Bible showing — reveal one before navigating.
        self._ensure_bible_visible()
        self._go_to(book, chapter, verse)

    def _ensure_bible_visible(self):
        """Guarantee a visible, verse-navigable Bible pane to receive a verse
        jump. If none is on screen (e.g. the artifact gallery is the only pane),
        reveal the second pane and, if it isn't already a Bible, load one —
        keeping the gallery where it is."""
        panes = (self.pane1, self.pane2)
        if any(p.get_visible() and p._is_verse_navigable() for p in panes):
            return
        source = self._pane_in_view()
        if not self._btn_split.get_active():
            self._btn_split.set_active(True)  # → _on_view_mode reveals pane2
        # Keep the resource whose citation was clicked. This also covers
        # general books and devotionals, including two resources side by side.
        target = self.pane2 if source is self.pane1 else self.pane1
        if not target._is_verse_navigable():
            bible = self._first_bible_module()
            if bible:
                target._apply_module_change(bible)
        if self._panes_narrow:
            self._select_narrow_pane(2 if target is self.pane2 else 1)

    def _open_verse_in_pane2(self, book, chapter, verse, module=None):
        """A verse peek's 'open in Bible pane' button: put the cited verse
        in pane 2 and leave pane 1 exactly where it is — the peek exists
        so a citation never tears the user away from what they're
        studying, and this button extends that to the full-pane view.
        Reveals pane 2 if the window is single-pane; if it isn't showing
        a text Bible, loads `module` (the Bible the peek previewed)."""
        import content
        if not self._btn_split.get_active():
            self._btn_split.set_active(True)  # → _on_view_mode reveals pane2
        if not content.is_text_bible(self.pane2.module):
            fallback = module or self._first_bible_module()
            if not fallback:
                return
            self.pane2._apply_module_change(fallback)
        # A locked pane ignores navigation but still stashes the target;
        # navigate first, then unlock — the unlock's catch-up render then
        # lands on the verse (one render either way).
        self.pane2.load_reference_at_verse(book, chapter, verse)
        if self.pane2._sync_btn.get_active():
            self.pane2._sync_btn.set_active(False)

    def _on_open_artifact(self, source_pane, image):
        """A 'related artifact' marker beside a Bible verse was clicked: show
        Scripture in Stone in the other pane and scroll it to that artifact."""
        self._ensure_artifacts_visible(source_pane)._archaeology.scroll_to_entry(image)

    def _on_open_lineage(self, source_pane, book, chapter, verse, cid=''):
        """A lineage marker beside a Bible verse was clicked: show The Book of
        Generations in the other pane, opened at the chart that draws the
        people this verse names. The double-click peek knows its man, and so
        names the chart itself: David in Psalm 3 has no line drawn there."""
        import genealogy_bridge
        reader = self._ensure_lineage_visible(source_pane)
        if reader is None:
            return
        cid = cid or genealogy_bridge.chart_for(book, chapter, verse)
        if cid:
            reader._genealogy.open_chart(cid)

    def _ensure_lineage_visible(self, source_pane):
        """A pane showing The Book of Generations, loading it opposite the
        Bible we clicked from if it isn't open. Mirrors
        _ensure_artifacts_visible."""
        import genealogy_bridge
        for p in (self.pane1, self.pane2):
            if p.get_visible() and p._is_genealogy:
                return p
        other = self.pane2 if source_pane is self.pane1 else self.pane1
        if not other.get_visible():
            self._btn_split.set_active(True)
        if not other._is_genealogy:
            other._apply_module_change(genealogy_bridge.MODULE_KEY)
        return other

    def _on_open_creed(self, source_pane, book, chapter, verse):
        """A creed mark beside a Bible verse was clicked: show The Creeds in
        the other pane, at the line that uses this verse's words — in the
        creed already showing, if that one has such a line."""
        import creeds
        page = self._ensure_creeds_visible(source_pane)
        if page is None:
            return
        found = creeds.line_for_verse(book, chapter, verse,
                                      prefer=page._creeds.current_creed())
        if found:
            page._creeds.show_line(*found)

    def _on_open_dictionary(self, source_pane, module, key):
        """An article from the word popover or the cross-reference bar, whole:
        in the pane already showing a dictionary, else in the other one."""
        target = next((p for p in (self.pane1, self.pane2)
                       if p.get_visible() and p._is_dictionary), None)
        if target is None:
            target = self.pane2 if source_pane is self.pane1 else self.pane1
            if not target.get_visible():
                self._btn_split.set_active(True)
        target._dictionary.open_in(module, key)
        if self._panes_narrow:
            self._select_narrow_pane(2 if target is self.pane2 else 1)

    def _on_open_harmony(self, source_pane, sid):
        """A harmony sign's door: the harmony page in the other pane, at the
        section."""
        import harmony
        target = next((p for p in (self.pane1, self.pane2)
                       if p.get_visible() and p._is_harmony), None)
        if target is None:
            target = self.pane2 if source_pane is self.pane1 else self.pane1
            if not target.get_visible():
                self._btn_split.set_active(True)
            target._apply_module_change(harmony.MODULE_KEY)
        target._harmony.show_section(sid)

    def _open_beside(self, source_pane, book, chapter, verse):
        """A parallel from a harmony sign, or a verse a dictionary cites: the
        passage in the other pane, and the pane read from left where it is.
        _open_verse_in_pane2 for whichever pane is the other."""
        import content
        import pane_content
        other = self.pane2 if source_pane is self.pane1 else self.pane1
        if not self._btn_split.get_active():
            self._btn_split.set_active(True)
        if not content.is_text_bible(other.module):
            bible = (source_pane.module
                     if content.is_text_bible(source_pane.module)
                     else pane_content.reading_module(source_pane))
            other._apply_module_change(bible or source_pane.module)
        other.load_reference_at_verse(book, chapter, verse)
        if other._sync_btn.get_active():
            other._sync_btn.set_active(False)
        if self._panes_narrow:
            self._select_narrow_pane(2 if other is self.pane2 else 1)

    def _ensure_creeds_visible(self, source_pane):
        """A pane showing The Creeds, loading it opposite the Bible we
        clicked from if it isn't open. Mirrors _ensure_lineage_visible."""
        import creeds
        for p in (self.pane1, self.pane2):
            if p.get_visible() and p._is_creeds:
                return p
        other = self.pane2 if source_pane is self.pane1 else self.pane1
        if not other.get_visible():
            self._btn_split.set_active(True)
        if not other._is_creeds:
            other._apply_module_change(creeds.MODULE_KEY)
        return other

    def _ensure_artifacts_visible(self, source_pane):
        """Return a pane showing Scripture in Stone, loading it into the pane
        opposite the source (the Bible we clicked from) if it isn't open —
        mirrors _ensure_bible_visible in the other direction."""
        import archaeology_bridge
        for p in (self.pane1, self.pane2):
            if p.get_visible() and p._is_archaeology:
                return p
        other = self.pane2 if source_pane is self.pane1 else self.pane1
        if not other.get_visible():
            self._btn_split.set_active(True)  # → _on_view_mode reveals it
        if not other._is_archaeology:
            other._apply_module_change(archaeology_bridge.MODULE_KEY)
        return other

    def _first_bible_module(self):
        """A sensible Bible module key: prefer one a pane was already set to,
        else the first available Bible. Text Bibles only — callers want a
        verse-navigable reading pane, which the interlinear isn't."""
        import content
        names = content.readable_module_names()
        for cand in (settings.get('pane2_module'), settings.get('pane1_module')):
            if cand in names and content.is_text_bible(cand):
                return cand
        for name in names:
            if content.is_text_bible(name):
                return name
        return None

    def _on_word_click(self, source_pane, strong_num):
        book    = source_pane.book
        chapter = source_pane.chapter
        verse   = source_pane._selected_verse
        module  = source_pane.module
        # Snapshot the click's display context on the main thread and thread it
        # through to the async display. Reading the pane's live _current_morph /
        # _current_phrase at display time races a rapid second click — an older
        # worker would show the newer word's text with the wrong morphology.
        click_morph = source_pane._current_morph
        phrase = getattr(source_pane, '_current_phrase', (None, None))

        # Reveal the lexicon panel with a spinner immediately so the
        # user gets feedback that their click registered. Real content
        # arrives via _show_lexicon once the SWORD fetch completes.
        source_pane.show_lexicon_loading(strong_num)

        def fetch(_task):
            text = dictionary_lookup.lookup_strong(strong_num)
            morph = click_morph
            if not morph and verse:
                # The pane counts verses as its translation does.
                found = [code for ref in sword_bridge.app_refs(
                             module, *sword_bridge.rendered_verse_ref(
                                 module, book, chapter, verse))
                         for code in (word_morphology.lookup(
                             *ref, strong_num) or '').split('|') if code]
                morph = '|'.join(dict.fromkeys(found)) or None
            return text, morph

        # Keyed per source pane: rapid word clicks supersede each other's
        # lookups (latest wins), the two panes' lexicons stay independent,
        # and a raised lookup still shows the panel instead of stranding
        # its loading spinner.
        tasks.submit(
            f'lexicon-open:{id(source_pane)}', fetch,
            lambda res: source_pane.show_lexicon(strong_num, *res, phrase),
            on_error=lambda _exc: source_pane.show_lexicon(
                strong_num, None, click_morph, phrase))

    # ── App menu panel ────────────────────────────────────────────────────────

    def _build_menu_panel(self):
        # .menu-panel carries the floating-card chrome (opaque background,
        # hairline edge, rounded right corners); the OverlaySplitView pane
        # behind it paints a scrim-shade base so the rounded cut-outs read
        # as continuous scrim — see the .menu-split rules in style.css.
        # No size request: width is governed by the split view's min/max
        # sidebar width.
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        panel.add_css_class('menu-panel')

        panel.append(self._build_menu_header())

        # Body — a vertical Box inside a ScrolledWindow so the panel can
        # scroll when its content (the expanded appearance card, or a long
        # reading plan) exceeds the available height. The footer below is a
        # sibling of the scroller, so it stays pinned to the panel's foot
        # instead of being pushed off-screen when the body overflows.
        def _scroller(child):
            sc = Gtk.ScrolledWindow(vexpand=True)
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            # Reserve a gutter for the scrollbar instead of overlaying it on
            # the content, so it can't steal clicks from edge controls like
            # the plan ⋯ menu button.
            sc.set_overlay_scrolling(False)
            sc.set_child(child)
            return sc

        # Two pages, one panel. The menu proper holds places and actions
        # only; Appearance slides in over it rather than opening a dialog,
        # because what it sets is judged by eye on the page beside it. The
        # settings you set once and live with are in Preferences (Ctrl+,).
        self._menu_stack = Gtk.Stack(vexpand=True)
        self._menu_stack.set_transition_type(
            Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self._menu_stack.set_transition_duration(motion.DURATION_STANDARD)
        motion.follow_reduced_motion(self._menu_stack)
        _body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        _body.append(self._build_menu_nav_group())
        self._build_plan_section(_body)
        self._menu_scroll = _scroller(_body)
        self._menu_stack.add_named(self._menu_scroll, 'menu')
        self._appear_scroll = _scroller(self._build_appearance_page())
        self._menu_stack.add_named(self._appear_scroll, 'appearance')
        # Its own messages: a narrow window is all menu, and one over the
        # reading would sit behind it.
        self._menu_toasts = Adw.ToastOverlay(child=self._menu_stack)
        panel.append(self._menu_toasts)

        panel.append(self._build_menu_footer())
        return panel

    def _show_menu_page(self, name, move_focus=False):
        """'menu' or 'appearance'. The header follows: a back arrow and the
        page's name on Appearance, the plain title on the menu.

        `move_focus` when the reader went there by the row or the back
        arrow: focus would otherwise stay on a widget the switch just hid,
        and a keyboard or screen-reader user lands nowhere. It goes to the
        back arrow going in, and to the Appearance row coming out."""
        self._menu_stack.set_visible_child_name(name)
        sub = name != 'menu'
        self._menu_back.set_visible(sub)
        self._menu_title.set_label(_('Appearance') if sub else _('Menu'))
        if move_focus:
            (self._menu_back if sub else self._appear_nav_row).grab_focus()

    def _build_menu_header(self):
        # ── Header: title + close only. Global utilities (theme, shortcuts,
        # about) now live in a bottom footer (Apple-sidebar style), which
        # declutters this strip and anchors the panel's otherwise-empty lower
        # area. No separator — the panel reads as one calm surface, grouped by
        # whitespace rather than a stack of rules.
        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hbox.set_margin_start(14)
        hbox.set_margin_end(8)
        hbox.set_margin_top(10)
        hbox.set_margin_bottom(8)
        self._menu_back = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._menu_back.add_css_class('flat')
        self._menu_back.add_css_class('menu-utility-action')
        self._menu_back.set_tooltip_text(_('Back'))
        set_accessible_label(self._menu_back, _('Back'))
        self._menu_back.set_visible(False)
        self._menu_back.connect(
            'clicked', lambda _b: self._show_menu_page('menu', move_focus=True))
        self._menu_title = title = Gtk.Label(label=_('Menu'), hexpand=True)
        title.set_xalign(0)
        title.add_css_class('title-4')
        close_btn = Gtk.Button(icon_name='scriptura-window-close-symbolic')
        close_btn.add_css_class('flat')
        close_btn.add_css_class('menu-utility-action')
        close_btn.set_tooltip_text(_('Close menu (Esc)'))
        set_accessible_label(close_btn, _('Close menu'))
        close_btn.connect('clicked', lambda _: self._menu_split.set_show_sidebar(False))
        hbox.append(self._menu_back)
        hbox.append(title)
        hbox.append(close_btn)
        return hbox

    def _build_menu_nav_group(self):
        # ── Navigation group (Annotations / Modules) as coherent list rows
        # (icon + label + chevron), matching the app's Adw idiom rather than
        # plain grey buttons. ────────────────────────────────────────────────
        nav_group = Adw.PreferencesGroup()
        nav_group.set_margin_start(12)
        nav_group.set_margin_end(12)
        nav_group.set_margin_top(6)
        nav_group.set_margin_bottom(14)
        for icon, label, handler in [
            ('scriptura-accessories-text-editor-symbolic', _('Annotations'), self._on_annotations_clicked),
            ('scriptura-audio-x-generic-symbolic',         _('Hymnal'),        self._on_hymnal_clicked),
            ('scriptura-application-x-addon-symbolic',     _('Modules'),       self._on_modules_clicked),
            ('scriptura-view-fullscreen-symbolic',         _('Presentation'),  self._on_present_menu_clicked),
            ('scriptura-applications-graphics-symbolic',   _('Appearance'),
             lambda _r: self._show_menu_page('appearance', move_focus=True)),
        ]:
            row = Adw.ActionRow(title=label)
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))
            if handler == self._on_modules_clicked:
                self._updates_label = Gtk.Label()
                self._updates_label.add_css_class('update-count')
                self._updates_label.set_valign(Gtk.Align.CENTER)
                row.add_suffix(self._updates_label)
                self._modules_row = row
            chevron = Gtk.Image.new_from_icon_name('scriptura-go-next-symbolic')
            chevron.add_css_class('dim-label')
            row.add_suffix(chevron)
            row.set_activatable(True)
            row.connect('activated', handler)
            nav_group.add(row)
        self._appear_nav_row = row   # the last: focus returns here from Appearance
        return nav_group

    def _on_language_selected(self, codes, languages, drop, toast_to=None):
        """Record the choice, then offer the one thing that can carry it out.

        The window cannot change language where it stands — its strings were
        translated as its widgets were built — so the honest options are to
        wait or to start again. A toast offers the second without insisting:
        it says what will happen anyway, and the button is there for a
        reader who would rather not wait.
        """
        import i18n
        code = codes[drop.get_selected()]
        settings.put('ui_language', code)
        if code == i18n.current_language():
            return          # already reading in it; nothing to relaunch for
        name = dict(languages).get(code, code)
        toast = Adw.Toast.new(
            _('Scriptura will be in {language} when it reopens').format(language=name))
        # Longer than a hint: this one asks a question, and the answer is a
        # button rather than an acknowledgement.
        toast.set_timeout(8)
        toast.set_button_label(_('Reopen now'))
        toast.connect('button-clicked', lambda _t: self._relaunch_now())
        # From the Preferences dialog the toast goes on the dialog: the
        # window's own overlay sits under it, dimmed.
        if toast_to is not None:
            toast_to.add_toast(toast)
        else:
            self._add_toast(toast)

    def _relaunch_now(self):
        import main as _main
        _main.request_relaunch()
        app = self.get_application()
        if app is not None:
            app.quit()

    def _build_plan_section(self, body):
        """Appended straight to the body: five siblings, not a group."""
        # ── Reading Plan ──────────────────────────────────────────────────────
        # Header: title + a quiet ⋯ menu. Reset lives in that menu rather than
        # as a loud red button, keeping the destructive action off the calm
        # surface.
        plan_hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        plan_hdr_box.set_margin_start(8)
        plan_hdr_box.set_margin_end(8)
        plan_hdr_box.set_margin_top(18)
        plan_hdr_box.set_margin_bottom(2)
        # The title row doubles as a collapse toggle: click it to fold the
        # whole section down to just this header (state persists).
        self._plan_collapsed = bool(settings.get('plan_collapsed'))
        self._plan_collapse_btn = Gtk.Button()
        self._plan_collapse_btn.add_css_class('flat')
        self._plan_collapse_btn.add_css_class('plan-section-toggle')
        self._plan_collapse_btn.set_halign(Gtk.Align.START)
        self._plan_collapse_btn.set_tooltip_text(_('Show or hide the reading plan'))
        _hdr_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        plan_hdr = Gtk.Label(label=_('Reading Plan'), xalign=0)
        plan_hdr.add_css_class('menu-section-header')
        _hdr_inner.append(plan_hdr)
        self._plan_chevron = Gtk.Image.new_from_icon_name('scriptura-pan-down-symbolic')
        self._plan_chevron.add_css_class('dim-label')
        _hdr_inner.append(self._plan_chevron)
        self._plan_collapse_btn.set_child(_hdr_inner)
        self._plan_collapse_btn.connect('clicked', self._on_plan_toggle_collapse)
        plan_hdr_box.append(self._plan_collapse_btn)
        self._plan_menu_btn = Gtk.MenuButton(icon_name='scriptura-view-more-symbolic')
        self._plan_menu_btn.add_css_class('flat')
        self._plan_menu_btn.add_css_class('menu-utility-action')
        self._plan_menu_btn.set_valign(Gtk.Align.CENTER)
        self._plan_menu_btn.set_hexpand(True)        # float the ⋯ to the right
        self._plan_menu_btn.set_halign(Gtk.Align.END)
        self._plan_menu_btn.set_tooltip_text(_('Reading plan options'))
        set_accessible_label(self._plan_menu_btn, _('Reading plan options'))
        self._plan_menu_pop = menu_popover()
        _reset_box = menu_page()
        # Offered only once the schedule has run out with days unread.
        self._plan_restart_btn = menu_row(None, _('Begin again from today'))
        self._plan_restart_btn.connect('clicked', self._on_plan_begin_again)
        _reset_box.append(self._plan_restart_btn)
        self._plan_catchup_btn = menu_row(None, _('Catch up to today'))
        self._plan_catchup_btn.connect('clicked', self._on_plan_catch_up)
        _reset_box.append(self._plan_catchup_btn)
        _reset_box.append(menu_separator())
        self._plan_reset_btn = menu_row(None, _('Reset progress'))
        self._plan_reset_btn.connect('clicked', self._on_plan_reset)
        _reset_box.append(self._plan_reset_btn)
        self._plan_menu_pop.set_child(_reset_box)
        self._plan_menu_btn.set_popover(self._plan_menu_pop)
        plan_hdr_box.append(self._plan_menu_btn)
        body.append(plan_hdr_box)

        # Quiet plan switcher.
        plans = reading_plans.get_plans()
        plan_names = [_(p['name']) for p in plans]
        self._plan_ids = [p['id'] for p in plans]
        self._plan_drop = Gtk.DropDown(model=Gtk.StringList.new(plan_names))
        self._plan_drop.set_margin_start(12)
        self._plan_drop.set_margin_end(12)
        self._plan_drop.set_margin_top(6)
        self._plan_drop.set_margin_bottom(8)
        self._plan_drop_handler = self._plan_drop.connect(
            'notify::selected', self._on_plan_dropdown_changed)
        body.append(self._plan_drop)

        # Not-started state: a one-line description + a single Start button.
        self._plan_desc_lbl = Gtk.Label(wrap=True, xalign=0)
        self._plan_desc_lbl.set_margin_start(12)
        self._plan_desc_lbl.set_margin_end(12)
        self._plan_desc_lbl.set_margin_bottom(10)
        self._plan_desc_lbl.add_css_class('dim-label')
        self._plan_desc_lbl.add_css_class('caption')
        body.append(self._plan_desc_lbl)

        self._plan_start_btn = Gtk.Button(label=_('Start today'))
        self._plan_start_btn.add_css_class('suggested-action')
        self._plan_start_btn.set_halign(Gtk.Align.START)
        self._plan_start_btn.set_margin_start(12)
        self._plan_start_btn.set_margin_end(12)
        self._plan_start_btn.set_margin_bottom(8)
        self._plan_start_btn.connect('clicked', self._on_plan_start)
        body.append(self._plan_start_btn)

        # Active-plan view: a "Today" hero, a slim progress meter, and a
        # tappable month dot-grid (done = accent fill, today = ring,
        # missed = hollow). Built/refreshed by _refresh_plan_ui.
        self._plan_active_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._plan_active_box.set_margin_start(14)
        self._plan_active_box.set_margin_end(14)

        self._plan_today_eyebrow = Gtk.Label(xalign=0)
        self._plan_today_eyebrow.add_css_class('caption')
        self._plan_today_eyebrow.add_css_class('plan-eyebrow')
        self._plan_active_box.append(self._plan_today_eyebrow)

        self._plan_today_passage = Gtk.Label(xalign=0, wrap=True)
        self._plan_today_passage.add_css_class('plan-today-passage')
        self._plan_today_passage.set_margin_top(1)
        self._plan_active_box.append(self._plan_today_passage)

        _today_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        _today_actions.set_margin_top(10)
        self._plan_open_btn = Gtk.Button(label=_('Open'))
        self._plan_open_btn.add_css_class('suggested-action')
        self._plan_open_btn.connect('clicked', self._on_plan_open_today)
        _today_actions.append(self._plan_open_btn)
        self._plan_today_check = Gtk.CheckButton(label=_('Mark done'))
        self._plan_today_check.set_valign(Gtk.Align.CENTER)
        self._plan_today_check_handler = self._plan_today_check.connect(
            'toggled', self._on_plan_today_check)
        _today_actions.append(self._plan_today_check)
        self._plan_active_box.append(_today_actions)

        self._plan_progress_bar = Gtk.ProgressBar()
        self._plan_progress_bar.add_css_class('plan-progress')
        self._plan_progress_bar.set_margin_top(16)
        self._plan_active_box.append(self._plan_progress_bar)
        self._plan_progress_lbl = Gtk.Label(xalign=0)
        self._plan_progress_lbl.add_css_class('caption')
        self._plan_progress_lbl.add_css_class('dim-label')
        self._plan_progress_lbl.set_margin_top(5)
        self._plan_active_box.append(self._plan_progress_lbl)

        self._plan_grid = Gtk.Grid()
        self._plan_grid.add_css_class('plan-grid')
        self._plan_grid.set_row_spacing(5)
        self._plan_grid.set_column_spacing(5)
        self._plan_grid.set_margin_top(14)
        # Spread the 7 columns across the full panel width rather than
        # crowding into a left-hand column.
        self._plan_grid.set_hexpand(True)
        self._plan_grid.set_halign(Gtk.Align.FILL)
        self._plan_grid.set_column_homogeneous(True)
        self._plan_active_box.append(self._plan_grid)

        body.append(self._plan_active_box)

    def _build_menu_footer(self):
        # ── Footer: global utilities pinned to the bottom. The scroller above
        # is vexpand, so this stays anchored at the panel's foot — Apple-sidebar
        # placement that also fills the lower void when no plan is active.
        # Spacing 2, not 6: with both doors named, Russian («Параметры»,
        # «Справка») needed 383px of the 379 the footer gets. Measured.
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        footer.add_css_class('menu-footer')
        footer.set_margin_start(12)
        footer.set_margin_end(8)
        footer.set_margin_top(8)
        footer.set_margin_bottom(10)

        theme_picker = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        theme_picker.add_css_class('linked')
        self._theme_light = Gtk.ToggleButton(icon_name='scriptura-weather-clear-symbolic')
        self._theme_light.set_tooltip_text(_('Light theme'))
        set_accessible_label(self._theme_light, _('Light theme'))
        self._theme_dark = Gtk.ToggleButton(icon_name='scriptura-weather-clear-night-symbolic')
        self._theme_dark.set_tooltip_text(_('Dark theme'))
        set_accessible_label(self._theme_dark, _('Dark theme'))
        # Bundled half-filled "auto" disc — light half + dark half = "follow
        # system". Bundled (like the globe/keyboard symbolics) because this
        # theme's platform system/monitor icons hardcode a fill and render
        # blank; ours is fill-only so GTK4 recolors it reliably.
        self._theme_system = Gtk.ToggleButton(
            icon_name='scriptura-theme-system-symbolic')
        self._theme_system.set_tooltip_text(_('Follow system theme'))
        set_accessible_label(self._theme_system, _('Follow system theme'))
        cur_scheme = settings.get('color_scheme') or 'default'
        self._theme_light.set_active(cur_scheme == 'light')
        self._theme_dark.set_active(cur_scheme == 'dark')
        self._theme_system.set_active(cur_scheme not in ('light', 'dark'))
        for _tb in (self._theme_light, self._theme_dark, self._theme_system):
            _tb.add_css_class('menu-theme-toggle')
            _tb.set_valign(Gtk.Align.CENTER)
            _tb.connect('clicked', self._on_appear_theme)
            theme_picker.append(_tb)
        footer.append(theme_picker)

        footer.append(Gtk.Box(hexpand=True))  # spacer

        # Two doors, both named: an icon alone is what this footer used to
        # be, three glyphs a reader had to hover to decode.
        self._menu_footer_labels: list[Any] = []

        def _labelled(icon, text):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            box.append(Gtk.Image.new_from_icon_name(icon))
            lbl = Gtk.Label(label=text)
            self._menu_footer_labels.append(lbl)
            box.append(lbl)
            return box

        prefs_btn = Gtk.Button(child=_labelled(
            'scriptura-emblem-system-symbolic', _('Preferences')))
        prefs_btn.add_css_class('flat')
        prefs_btn.add_css_class('menu-utility-action')
        prefs_btn.set_tooltip_text(_('Preferences (Ctrl+,)'))
        prefs_btn.connect('clicked', lambda _b: self._open_preferences())
        footer.append(prefs_btn)

        # Help folds the three reference doors into one short list.
        help_btn = Gtk.MenuButton(child=_labelled(
            'scriptura-help-browser-symbolic', _('Help')))
        help_btn.add_css_class('flat')
        help_btn.add_css_class('menu-utility-action')
        help_pop = menu_popover()
        help_list = menu_page()
        # Each item keeps the icon it had as a bare footer button, so the
        # welcome window's Tips line still shows the mark a reader will find.
        for icon, label, handler in (
                ('scriptura-tips-symbolic', _('Tips & gestures'),
                 self._open_tips_dialog),
                ('scriptura-keyboard-symbolic', _('Keyboard shortcuts'),
                 self._on_hotkeys_clicked),
                ('scriptura-help-about-symbolic', _('About Scriptura'),
                 self._on_about_clicked)):
            item = menu_row(icon, label)

            def _go(_b, h=handler):
                help_pop.popdown()
                h(None)
            item.connect('clicked', _go)
            help_list.append(item)
        help_pop.set_child(help_list)
        help_btn.set_popover(help_pop)
        footer.append(help_btn)

        return footer

    def _refresh_section_rows(self):
        """Offer the two sense-unit controls only where they can act.

        A module's own config is no help — RusSynodal and KJVA both declare
        `OSISHeadings` and carry not one heading — so the panes are asked,
        and the answer is measured off the text
        (`sword_bridge.module_marks_sections`). Either pane having the data
        is enough: the setting is app-wide, and a reader with LEB beside the
        Synodal is looking at units in one of them.

        The stored setting is never touched. A switch turned on under a
        translation that marks sections stays on, and simply becomes
        available again when one is back on screen.
        """
        if not self._section_rows:
            return
        panes = [self.pane1]
        if self.pane2 is not None and self.pane2.get_visible():
            panes.append(self.pane2)
        usable = any(p.marks_sections() for p in panes)
        for row, reason in self._section_rows:
            row.set_sensitive(usable)
            reason.set_visible(not usable)

    def _refresh_plan_ui(self):
        self._updating_plan = True
        plan_id, start_date = reading_plans.get_active()
        plans = reading_plans.get_plans()

        if plan_id and plan_id in self._plan_ids:
            self._plan_drop.set_selected(self._plan_ids.index(plan_id))
        sel_id = self._plan_ids[self._plan_drop.get_selected()]

        self._plan_chevron.set_from_icon_name(
            'scriptura-pan-end-symbolic' if self._plan_collapsed else 'scriptura-pan-down-symbolic')
        if self._plan_collapsed:
            # Folded: only the header row shows.
            for w in (self._plan_drop, self._plan_desc_lbl,
                      self._plan_start_btn, self._plan_menu_btn,
                      self._plan_active_box):
                w.set_visible(False)
            self._updating_plan = False
            return
        self._plan_drop.set_visible(True)

        plan_active = bool(start_date and reading_plans.get_active()[0] == sel_id)
        if plan_active:
            self._plan_desc_lbl.set_visible(False)
            self._plan_start_btn.set_visible(False)
            self._plan_menu_btn.set_visible(True)
            self._plan_active_box.set_visible(True)
            self._build_plan_view(sel_id, start_date)
        else:
            desc = next((p['description'] for p in plans if p['id'] == sel_id), '')
            self._plan_desc_lbl.set_text(_(desc) if desc else '')
            self._plan_desc_lbl.set_visible(bool(desc))
            self._plan_start_btn.set_visible(True)
            self._plan_menu_btn.set_visible(False)
            self._plan_active_box.set_visible(False)

        self._updating_plan = False

    def _build_plan_view(self, plan_id, start_date):
        """Populate the Today hero, progress meter, and dot grid for an
        active plan."""
        days = reading_plans.get_plan_days(plan_id)
        total = len(days)
        self._plan_id = plan_id
        try:
            self._plan_start_date = datetime.date.fromisoformat(start_date)
        except (TypeError, ValueError):
            self._plan_start_date = datetime.date.today()
        self._plan_days = days
        self._plan_total = total
        self._plan_completed = set(reading_plans.get_completed(plan_id))
        self._plan_today_idx = reading_plans.today_index(start_date)
        # The hero day and whether the plan is over — the same call the Today
        # page makes, so the two surfaces can never disagree again. They did:
        # this panel showed "Plan complete" directly above its own
        # "2 of 30 days read", because the calendar had run past the plan's
        # length while 28 of its days were still unread.
        self._plan_anchor, finished = reading_plans.plan_anchor(
            plan_id, start_date, total)
        self._plan_restart_btn.set_visible(
            reading_plans.lapsed(plan_id, start_date, total))
        self._plan_today_eyebrow.set_text(
            _('Plan complete') if finished
            else _('Day {n} · Today').format(n=self._plan_anchor + 1))
        self._plan_today_passage.set_text(reading_plans.unbroken(
            reading_plans.format_passages(days[self._plan_anchor])) if total else '')

        self._plan_today_check.handler_block(self._plan_today_check_handler)
        self._plan_today_check.set_active(self._plan_anchor in self._plan_completed)
        self._plan_today_check.handler_unblock(self._plan_today_check_handler)

        self._update_plan_progress()
        self._build_plan_grid()

    def _update_plan_progress(self):
        total = self._plan_total
        done_n = len(self._plan_completed)
        self._plan_progress_bar.set_fraction(done_n / total if total else 0.0)
        self._plan_progress_lbl.set_text(ngettext(
            '{done} of {total} day read · tap a day to read',
            '{done} of {total} days read · tap a day to read',
            total).format(done=done_n, total=total))

    def _build_plan_grid(self):
        clear_children(self._plan_grid)
        self._plan_cells = {}
        # The days that were written about. Gathered once for the whole grid
        # rather than per tile: a year plan draws 365 of them.
        self._plan_written = {e['date'] for e in journal.all_entries()
                              if e['date']}
        cols = 7
        row = col = 0
        prev_month = None
        for idx in range(self._plan_total):
            date = self._plan_start_date + datetime.timedelta(days=idx)
            month = (date.year, date.month)
            if month != prev_month:
                # Start each calendar month on a fresh row under its header.
                if col != 0:
                    row += 1
                    col = 0
                header = Gtk.Label(label=self._format_plan_month(date), xalign=0)
                header.add_css_class('plan-month')
                self._plan_grid.attach(header, 0, row, cols, 1)
                row += 1
                prev_month = month
            cell = Gtk.Button(label=str(date.day))
            cell.add_css_class('plan-tile')
            cell.set_valign(Gtk.Align.CENTER)
            cell.set_halign(Gtk.Align.FILL)
            cell.set_hexpand(True)   # share the row width evenly
            summary = self._plan_day_summary(idx)
            cell.set_tooltip_text(summary)
            set_accessible_label(cell, summary)
            cell.connect('clicked', self._on_plan_dot_clicked, idx)
            self._style_plan_cell(cell, idx)
            self._plan_grid.attach(cell, col, row, 1, 1)
            self._plan_cells[idx] = cell
            col += 1
            if col == cols:
                col = 0
                row += 1

    def _format_plan_month(self, date):
        """Localized month header, e.g. 'Jun' — with the year once the plan
        crosses into a different calendar year than its start."""
        label = month_abbr(date.month)
        if date.year != self._plan_start_date.year:
            label = f'{label} {date.year}'
        return label

    def _style_plan_cell(self, cell, idx):
        for c in ('plan-tile-done', 'plan-tile-today',
                  'plan-tile-overdue', 'plan-tile-ahead',
                  'plan-tile-written'):
            cell.remove_css_class(c)
        # A dot on a day that was written about. This is the one surface in
        # the app where a dated thing already lives, and the dot is honest:
        # it records that something happened, not how well. No count, no
        # chain, no streak — the plan's catch-up design already refused to
        # score the reader and this refuses the same thing for the same
        # reason.
        day = (self._plan_start_date + datetime.timedelta(days=idx)).isoformat()
        if day in getattr(self, '_plan_written', ()):
            cell.add_css_class('plan-tile-written')
        if idx in self._plan_completed:
            cell.add_css_class('plan-tile-done')
        elif idx < self._plan_today_idx:
            cell.add_css_class('plan-tile-overdue')  # a scheduled day went unread
        else:
            cell.add_css_class('plan-tile-ahead')
        if idx == self._plan_anchor:
            # The ring follows the day the hero is OFFERING, which is the
            # date's own day while the schedule holds and the earliest unread
            # one once it has lapsed. Ringing the raw date index left no tile
            # marked at all on a lapsed plan, while the hero named a day.
            cell.add_css_class('plan-tile-today')    # ring; composes with the fill

    def _refresh_plan_dots(self):
        """Re-read which days were written about and restyle the tiles.

        Cheaper than `_refresh_plan_ui`, which rebuilds all 365 buttons and
        their month headers; nothing here changes the grid's shape.
        """
        if not getattr(self, '_plan_cells', None):
            return
        self._plan_written = {e['date'] for e in journal.all_entries()
                              if e['date']}
        for idx, cell in self._plan_cells.items():
            self._style_plan_cell(cell, idx)

    def _plan_day_summary(self, idx):
        return _('Day {n} · {passages}').format(
            n=idx + 1,
            passages=reading_plans.format_passages(self._plan_days[idx]))

    def _on_plan_dot_clicked(self, cell, idx):
        pop = menu_popover()
        pop.set_parent(cell)
        pop.set_has_arrow(True)
        free_when_closed(pop)
        box = menu_page()
        box.append(menu_title(_('Day {n}').format(n=idx + 1)))
        # One tappable row per passage — opens it and closes the menu.
        self._append_plan_passages(box, pop, idx)
        box.append(menu_separator())
        done = menu_row(None, _('Mark done'),
                        checked=idx in self._plan_completed)

        def on_done(_b):
            now = idx not in self._plan_completed
            self._set_plan_day_done(idx, now)
            set_checked(done, now)
        done.connect('clicked', on_done)
        box.append(done)
        pop.set_child(box)
        pop.popup()

    def _set_plan_day_done(self, idx, done):
        reading_plans.set_day_done(self._plan_id, idx, done)
        if done:
            self._plan_completed.add(idx)
        else:
            self._plan_completed.discard(idx)
        cell = self._plan_cells.get(idx)
        if cell is not None:
            self._style_plan_cell(cell, idx)
        if idx == self._plan_anchor:
            self._plan_today_check.handler_block(self._plan_today_check_handler)
            self._plan_today_check.set_active(done)
            self._plan_today_check.handler_unblock(self._plan_today_check_handler)
        self._update_plan_progress()

    def _on_plan_today_check(self, btn):
        if self._updating_plan:
            return
        self._set_plan_day_done(self._plan_anchor, btn.get_active())

    def _on_plan_open_today(self, _btn):
        self._open_plan_day(self._plan_anchor, self._plan_open_btn)

    def _open_plan_day(self, idx, anchor):
        passages = reading_plans.passages(self._plan_days[idx])
        if not passages:
            return
        if (len(passages) == 1
                and not reading_plans.day_sections(self._plan_id, idx)):
            self._menu_split.set_show_sidebar(False)
            self._start_plan_session(self._plan_id, idx, 0)
            return
        # Multi-passage day, or one with a door to the harmony: let the
        # user pick which to open.
        pop = menu_popover()
        pop.set_parent(anchor)
        pop.set_has_arrow(True)
        free_when_closed(pop)
        box = menu_page()
        self._append_plan_passages(box, pop, idx)
        pop.set_child(box)
        pop.popup()

    def _append_plan_passages(self, box, pop, idx):
        """A plan day's rows: one per passage, then, for a day built from the
        harmony, one opening its sections on the harmony page beside."""
        for i, p in enumerate(reading_plans.passages(self._plan_days[idx])):
            btn = menu_row(None, reading_plans.passage_text(p, book_label(p[0])))
            btn.connect('clicked', self._on_plan_passage_clicked, pop, idx, i)
            box.append(btn)
        sections = reading_plans.day_sections(self._plan_id, idx)
        if sections:
            span = (sections[0] if len(sections) == 1
                    else f'{sections[0]}–{sections[-1]}')
            btn = menu_row(None, _('The Harmony, § {n}').format(n=span))
            btn.connect('clicked', self._on_plan_harmony_clicked, pop, sections[0])
            box.append(btn)

    def _on_plan_dropdown_changed(self, _drop, _param):
        if self._updating_plan:
            return
        sel_id = self._plan_ids[self._plan_drop.get_selected()]
        reading_plans.set_plan(sel_id)
        self._refresh_plan_ui()

    def _on_plan_start(self, _btn):
        sel_id = self._plan_ids[self._plan_drop.get_selected()]
        today = datetime.date.today().isoformat()
        reading_plans.set_start_date(sel_id, today)
        self._refresh_plan_ui()

    def _on_plan_toggle_collapse(self, _btn):
        self._plan_collapsed = not self._plan_collapsed
        settings.put('plan_collapsed', self._plan_collapsed)
        self._refresh_plan_ui()

    def _on_plan_catch_up(self, _btn):
        """Mark every day up to and including today read, in one action."""
        self._plan_menu_pop.popdown()
        last = min(self._plan_today_idx, self._plan_total - 1)
        if last < 0:
            return
        saved = reading_plans.progress(self._plan_id)
        self._plan_completed = reading_plans.mark_done_through(self._plan_id, last)
        for idx, cell in self._plan_cells.items():
            self._style_plan_cell(cell, idx)
        self._plan_today_check.handler_block(self._plan_today_check_handler)
        self._plan_today_check.set_active(self._plan_anchor in self._plan_completed)
        self._plan_today_check.handler_unblock(self._plan_today_check_handler)
        self._update_plan_progress()
        if self._plan_completed != set(saved[1]):
            self._offer_plan_undo(_('Days marked read'),
                                  self._plan_id, saved)

    def _offer_plan_undo(self, message, plan_id, saved):
        """Say what one click did to a plan's days, with a way back."""
        def undo(_t):
            reading_plans.restore_progress(plan_id, saved)
            self._refresh_plan_ui()
        t = Adw.Toast.new(message)
        t.set_button_label(_('Undo'))
        t.connect('button-clicked', undo)
        self._menu_toasts.add_toast(t)

    def _on_plan_begin_again(self, _btn):
        self._plan_menu_pop.popdown()
        reading_plans.begin_again(self._plan_id, self._plan_total)
        self._refresh_plan_ui()

    def _on_plan_reset(self, _btn):
        self._plan_menu_pop.popdown()
        sel_id = self._plan_ids[self._plan_drop.get_selected()]
        saved = reading_plans.progress(sel_id)
        reading_plans.reset_progress(sel_id)
        self._refresh_plan_ui()
        self._offer_plan_undo(_('Progress reset'), sel_id, saved)

    def _on_plan_passage_clicked(self, _btn, pop, day, index):
        pop.popdown()
        self._menu_split.set_show_sidebar(False)
        self._start_plan_session(self._plan_id, day, index)

    # ── Reading a plan day as one session (plan_session.py) ──────────────

    def _start_plan_session(self, plan_id, day, index):
        passages = reading_plans.passages(reading_plans.get_plan_days(plan_id)[day])
        if not passages:
            return
        self._plan_session = PlanSession(plan_id, day, passages, index)
        self._plan_session_go()

    def _plan_session_go(self):
        """Open the session's place and light it. Navigate first, then
        light: a pane lights at once only a chapter it has already rendered,
        and lit ahead of the move it would read the old page's end."""
        s = self._plan_session
        book, chapter, verse = s.target()
        self._go_to(book, chapter, verse or None)
        if self._current_loc != (book, chapter):
            # The move was refused (a module without the book says so in a
            # toast); a pill naming a passage nobody is reading would stay.
            self._end_plan_session()
            return
        self._plan_pill.show_where(s.where())
        self._plan_pill.present()
        self._light_plan_passage()

    def _plan_reading_pane(self):
        """The pane the day is read in: pane 1, unless it holds a page and
        pane 2 holds the Bible (the harmony beside the reading, say). The
        pill, the end of the passage and the leaving are all that pane's."""
        import content
        if (not content.is_text_bible(self.pane1.module)
                and self.pane2.get_visible()
                and content.is_text_bible(self.pane2.module)):
            return self.pane2
        return self.pane1

    def _light_plan_passage(self):
        lit = self._plan_session.lit()
        reading = self._plan_reading_pane()
        other = self.pane2 if reading is self.pane1 else self.pane1
        reading.take_foot_pill(self._plan_pill)
        reading.set_lit_passage(lit, on_end=self._on_plan_end_seen,
                                on_left=self._on_plan_left)
        other.set_lit_passage(lit)

    def _on_plan_end_seen(self, _seen):
        if self._plan_session is not None:
            offer = self._plan_session.offer()
            self._plan_pill.show_offer(offer)
            # Said once, as it appears: a reader who cannot see the pill
            # change would never learn the step was there.
            announce(self, offer)

    def _on_plan_left(self, book, chapter):
        """Pane 1 rendered a chapter the lit passage is not in. Paging on
        into the passage's own next chapter carries the session with it;
        anywhere else is the reader's own way, and the session ends."""
        s = self._plan_session
        if s is not None and s.holds(book, chapter):
            s.follow(chapter)
            self._plan_pill.show_where(s.where())
            self._light_plan_passage()
        else:
            self._end_plan_session()

    def _on_plan_step(self):
        s = self._plan_session
        if s is None:
            return
        if s.step() == 'done':
            if getattr(self, '_plan_cells', None) and self._plan_id == s.plan_id:
                self._set_plan_day_done(s.day, True)
            else:
                reading_plans.set_day_done(s.plan_id, s.day, True)
            announce(self, _('Day {n} marked read').format(n=s.day + 1))
            self._end_plan_session()
            return
        s.advance()
        self._plan_session_go()

    def _end_plan_session(self):
        if self._plan_session is None:
            return
        self._plan_session = None
        self.pane1.set_lit_passage(None)
        self.pane2.set_lit_passage(None)
        self._plan_pill.dismiss()

    def _on_plan_harmony_clicked(self, _btn, pop, sid):
        # Beside the reading, not over it: the passages stay in pane 1.
        pop.popdown()
        self._menu_split.set_show_sidebar(False)
        self._on_open_harmony(self.pane1, sid)
