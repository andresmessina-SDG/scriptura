"""LexiconPanel — Strong's lexicon definition view + word study list.

Composed by BiblePane. The pane places it as the bottom half of a
vertical Gtk.Paned below the Bible text view, and shows it on word
click via show(). The panel is responsible for:

* Rendering the Strong's definition (with clickable cross-numbers and
  verses in the definition body).
* Loading and displaying word-study results — the concordance. Every
  verse containing this Strong's number, with the matched word(s)
  bolded, over the current book or the whole Bible.
* History navigation back through previously-viewed Strong's entries
  reached by clicking cross-numbers in the definition body, each as the
  reader left it.

The panel keeps no reference to BiblePane — the navigation callback
(`on_word_study_navigate`) is supplied at construction time so the
panel can route word-study row clicks back to the window without
knowing about its composer.
"""

import html as _html_mod
import logging
import re
from typing import Any
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib, Pango
import a11y
from a11y import set_accessible_label
from gtk_utils import ProportionalPaned, clear_children, fade_in, DelayedSpinner

import content
import hebrew_lexicon
import interlinear_data
import lemma_index
import lexicon_data
import lexicon_entries
import renderings
import search_query
import dictionary_lookup
import module_labels
import settings
import sword_bridge
import word_morphology
import tasks
from i18n import _, ngettext, book_label

_log = logging.getLogger('scriptura.lexicon')

# One page of word-study rows. GTK ListBox rows aren't virtualized, and a
# common word (G3588 'the') matches nearly every verse — thousands of rows
# stall the main loop for seconds. This used to be a hard cap with a note
# naming the cut; it is now a page, and the rest waits behind a button, so
# a concordance can reach its last verse.
_WS_ROW_CAP = 200

# Narrower than this the entry and its verses are two tabs, not two columns.
_NARROW_SP = 520
_VERSES_W = 256


_NORM_STRONG_RE = re.compile(r'^([GH])0+(?=\d)')
_SCAN_STRONG_RE = re.compile(r'^([GH])0*(\d+)$', re.IGNORECASE)
_REF_STRONG_RE = re.compile(r'\b([GH])0*([1-9]\d*)\b')


def _norm_strong(strong):
    """G0746 → G746. Module markup zero-pads to four digits while
    interlinear clicks pass the plain form; every comparison between the
    two worlds must go through this."""
    return _NORM_STRONG_RE.sub(r'\1', strong.upper())


def _scan_pattern(strong_num):
    """Compiled regex matching strong_num in SWORD <w> markup regardless
    of zero-padding. Negative-lookahead so G65 doesn't also match G650,
    G651, G652, etc. — see lookup-side comments."""
    m = _SCAN_STRONG_RE.match(strong_num)
    if m:
        return re.compile(rf'strong:{m.group(1)}0*{m.group(2)}(?!\d)',
                          re.IGNORECASE)
    return re.compile(rf'strong:{re.escape(strong_num)}(?!\d)',
                      re.IGNORECASE)


def _scan_chapter(module, book, chapter):
    """[(verse, markup)] of one chapter, for the word study to search.

    An interlinear has no SWORD text: through `content` it answers [], and
    every word counted 0 on a machine without OSHB or MorphGNT to scan
    instead. Its own words carry the Strong's numbers, so they are read as
    the `<w>` markup the scan and the bolding already understand."""
    if not interlinear_data.is_interlinear_module(module):
        return content.load_chapter(module, book, chapter)
    verses: dict[int, Any] = {}
    for w in interlinear_data.load_chapter(module, book, chapter):
        lemma = ' '.join('strong:' + n
                         for n in (w.strongs_all or w.strongs).split())
        verses.setdefault(w.verse, []).append(
            f'<w lemma="{lemma}">{w.surface}</w>')
    return [(v, ' '.join(words)) for v, words in verses.items()]


_W_TAG_RE = re.compile(r'<w\s([^>]*?)(?:/>|>(.*?)</w>)', re.DOTALL)
_STRONGS_ATTR_RE = re.compile(r'strong:([GH]\d+)', re.IGNORECASE)
_MORPH_ATTR_RE = re.compile(r'morph="([^"]+)"')
_TAG_STRIP_RE = re.compile(r'<[^>]+>')
_ITALIC_RE = re.compile(r'<i[^>]*>(.*?)</i>', re.DOTALL)
_BOLD_RE = re.compile(r'<b[^>]*>(.*?)</b>', re.DOTALL)
# A reference the entry names itself: <a ref="Joel:3:10">Jo 3:10</a>. Two
# private-use marks carry it into the buffer, where they become its tag.
_LINK_RE = re.compile(r'<a ref="([^"]*)">(.*?)</a>', re.DOTALL)
_LINK_OPEN, _LINK_CLOSE = '\ue010', '\ue011'
_DIVINE_RE = re.compile(r'<divineName[^>]*>(.*?)</divineName>', re.DOTALL)
_DN_OPEN, _DN_CLOSE = '\ue000', '\ue001'
# A line whose first letter is Hebrew would be set from the right.
_HEBREW_LINE_RE = re.compile(
    r'^(?=(?:\[\[[BI]_[SE]\]\]|[^A-Za-z\n])*[\u0590-\u05ff])', re.MULTILINE)
_LTR = '\u200e'
_MULTI_NL_RE = re.compile(r'\n{3,}')
_LINE_LEAD_RE = re.compile(r'^ +', re.MULTILINE)


def _make_verse_markup(html, target_strong=''):
    """Pango markup for a verse, words matching target_strong in bold and the
    divine name in small capitals where the reading page sets it so."""
    from page_markup import _normalize_divine, _smallcap_divine_literals
    raw = str(html)
    smallcaps = settings.get('smallcaps_divine')
    if smallcaps:
        raw = _DIVINE_RE.sub(
            lambda m: _DN_OPEN + _normalize_divine(m.group(1)) + _DN_CLOSE,
            raw)
    target = _norm_strong(target_strong)
    parts = []
    for seg_html, seg_strong_nums, _morph in _extract_segments(raw):
        plain = GLib.markup_escape_text(
            _html_mod.unescape(_TAG_STRIP_RE.sub('', seg_html)))
        if target in map(_norm_strong, seg_strong_nums):
            parts.append(f'<b>{plain}</b>')
        else:
            parts.append(plain)
    markup = ''.join(parts).strip()
    if smallcaps:
        markup = _smallcap_divine_literals(
            markup.replace(_DN_OPEN, '<span variant="small-caps">')
                  .replace(_DN_CLOSE, '</span>'))
    return markup


def _extract_segments(html):
    """[(text_html, strong_nums_list, morph)] from SWORD <w> markup.

    Returns a list of Strong's numbers per `<w>` tag — SWORD markup can
    fuse multiple source-language words under one tag (e.g. KJV wraps
    'the synagogue' with strong:G3588 strong:G4864). Also handles
    self-closing `<w …/>` tags emitted for untranslated source words;
    without explicit handling, the regex would consume them as openers
    and steal text from the next tag (see pane._extract_segments for
    the full explanation, and for why the prefix match ignores case)."""
    html = str(html)
    if '<w' not in html:
        return [(html, [], None)] if html else []
    segments: list[Any] = []
    pos = 0
    for m in _W_TAG_RE.finditer(html):
        if m.start() > pos:
            segments.append((html[pos:m.start()], [], None))
        content = m.group(2)
        if content is None:
            pos = m.end()
            continue
        attrs = m.group(1)
        # G0 and H0 mark a word the source language does not have.
        strong_nums = [s.upper() for s in _STRONGS_ATTR_RE.findall(attrs)
                       if s[1:].strip('0')]
        mm = _MORPH_ATTR_RE.search(attrs)
        morph = mm.group(1) if mm else None
        segments.append((content, strong_nums, morph))
        pos = m.end()
    if pos < len(html):
        segments.append((html[pos:], [], None))
    return segments


def _html_to_markup(html, dark):
    """Pared-down version of page_markup._html_to_markup for the lexicon
    definition body. Lexicon entries have <i>/<b>/<sup>-style markup
    but never the SWORD red-letter or verse-highlight markers, so we
    don't need the placeholder-token dance."""
    html = str(html)
    # Strip lone surrogates (some SWORD dict modules emit them).
    if not html.isascii() and any('\ud800' <= c <= '\udfff' for c in html):
        html = ''.join(c for c in html if not ('\ud800' <= c <= '\udfff'))
    # Map italic/bold markers before tag-stripping.
    html = _ITALIC_RE.sub(r'[[I_S]]\1[[I_E]]', html)
    html = _BOLD_RE.sub(r'[[B_S]]\1[[B_E]]', html)
    html = _LINK_RE.sub(rf'{_LINK_OPEN}\2{_LINK_CLOSE}', html)
    html = _TAG_STRIP_RE.sub('', html)
    # The entries are HTML: "&lt;" in one is a printed sign.
    html = _HEBREW_LINE_RE.sub(_LTR, _html_mod.unescape(html))
    html = GLib.markup_escape_text(html)
    html = html.replace('[[I_S]]', '<i>').replace('[[I_E]]', '</i>')
    html = html.replace('[[B_S]]', '<b>').replace('[[B_E]]', '</b>')
    # Entries leave a stray space at the start of a line. The em space that
    # indents a sense is deliberate and stays.
    html = _LINE_LEAD_RE.sub('', html)
    html = _MULTI_NL_RE.sub('\n\n', html)
    return html.strip()


def _preview_bible_module():
    """A text Bible to preview cited verses from: the Lexham English
    Bible when installed (a tight, scholarly rendering — the right
    register next to a lexicon entry), else one a pane is already
    reading, else the first available (mirrors the window's
    _first_bible_module — the panel keeps no window reference)."""
    names = content.readable_module_names()
    for cand in ('LEB', settings.get('pane1_module'),
                 settings.get('pane2_module')):
        if cand in names and content.is_text_bible(cand):
            return cand
    for name in names:
        if content.is_text_bible(name):
            return name
    return None


class LexiconPanel(Gtk.Box):
    """Vertical Box containing the lexicon header, definition view, and
    word-study list. Hidden by default; the composer calls show() to
    populate and reveal it.

    `on_word_study_navigate(book, chapter, verse)` is called when the
    user clicks a row in the word-study list. The composer typically
    routes this to window-level navigation."""

    def __init__(self, on_word_study_navigate=None, on_first_show=None,
                 on_show_peek=None, on_dismiss_peek=None,
                 on_open_verse=None, on_search_query=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.set_visible(False)
        self.set_size_request(-1, 80)
        self.add_css_class('lex-panel')

        self._on_word_study_navigate = on_word_study_navigate
        # Routed to the window: opens the search panel on a query string.
        # The word study is a column too narrow for a frequency chart, and
        # the search panel already draws one per section and book — so the
        # concordance sends the reader there rather than growing a second.
        self._on_search_query = on_search_query
        # Rate limiter for the word-study scan's per-chapter progress line.
        self._ws_progress = a11y.ProgressAnnouncer()
        # Verse-peek plumbing: the composing pane lends us its shared
        # self-healing peek popover (show_anchored_peek) and a dismisser
        # scoped to peeks anchored on our def view. A popover of our own
        # dies to the post-click relayout churn the pane's machinery was
        # built to survive.
        self._on_show_peek = on_show_peek
        self._on_dismiss_peek = on_dismiss_peek
        # Verse-peek 'open in Bible pane' button: routed to the window
        # (which owns pane visibility), signature (book, ch, v, module).
        self._on_open_verse = on_open_verse
        # Cancelled by every def-view click and re-render; an in-flight
        # verse fetch only shows its peek while it is still the current
        # submission on this key.
        self._verse_peek_key = f'versepeek:{id(self)}'
        self._lex_key = f'lexicon:{id(self)}'
        self._ws_key = f'wordstudy:{id(self)}'
        self._pos_timer = 0
        self._dynamic_tags = []
        # Hiding the panel (close button, content-kind switch) takes the
        # def view — the peek's anchor — off screen: dismiss an open peek
        # (deliberately, so the pane's self-heal doesn't fight it) and
        # supersede an in-flight fetch so it can't pop up over nothing.
        self.connect('unmap', self._on_panel_unmap)
        self.connect('unrealize', self._on_panel_unrealize)
        # Called the first time the panel becomes visible after being
        # hidden — lets the composer initialize the outer vertical Paned
        # position. Fires on the idle queue, after the panel has been laid
        # out so allocation queries are meaningful.
        self._on_first_show = on_first_show

        # Navigation state — back button walks this stack.
        self._history = []
        self._shown_strong = None   # the entry the buffer holds
        self._current_strong = None
        self._current_morph = None
        # Phrase context for the currently-shown Strong's: a tuple of
        # (chain_list, english_text). Set on show()/show_loading() from
        # a Bible-text word click; cleared on within-lexicon navigation
        # since those clicks aren't anchored to a specific phrase.
        self._current_phrase = (None, None)
        # Whether the word came from a verse, and so has a parsing to miss.
        self._from_text = False

        # Context — the pane's current book/module. Word study uses this
        # to scope its scan. set_context() updates it.
        self._book = None
        self._module = None
        # 'book' or 'bible'. Book is the default because the reader clicked
        # a word in a chapter they are reading, and the near context is the
        # commoner question; whole-Bible is one click away.
        self._ws_scope = 'book'
        # Re-entrancy guard for the linked pair — see _on_scope_toggled.
        self._scope_settling = False
        self._ws_pending = []    # matches found but not yet built as rows
        self._ws_room = _WS_ROW_CAP   # rows left before the next page break
        self._ws_more_row = None
        self._ws_more_btn = None

        # ── Header row ──
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        # Tint + inset live in CSS (.lex-header) as padding, not widget margins,
        # so the header surface is full-bleed and joins the occurrences header.
        header.add_css_class('lex-header')

        self._back_btn = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._back_btn.add_css_class('flat')
        self._back_btn.set_sensitive(False)
        self._back_btn.set_tooltip_text(_('Back to previous definition'))
        set_accessible_label(self._back_btn, _('Back to previous definition'))
        self._back_btn.connect('clicked', self._on_back)
        header.append(self._back_btn)

        # Title + morphology share a horizontal scroller: in a narrow pane
        # the full Strong's heading and morphology stay reachable by
        # scrolling instead of vanishing into an ellipsis. The scroller
        # also serves the purpose the old max-width-chars + ellipsize caps
        # had — a ScrolledWindow doesn't propagate its child's natural
        # width, so a long title (e.g. `Strong's H3068 · in "the LORD"`)
        # can't combine with _ws_header below through the inner h_paned
        # (shrink=False on both children) to push the lexicon — and
        # therefore pane 1 — wider than its allocation when content loads.
        self._title = Gtk.Label(label=_("Strong's Lexicon"), xalign=0)
        self._title.add_css_class('heading')

        self._morph_lbl = Gtk.Label(label='', xalign=0, hexpand=True)
        self._morph_lbl.add_css_class('dim-label')

        # In the parsing's place when nothing installed can give one.
        self._morph_btn = Gtk.Button(label=_('Get the parsing'),
                                     valign=Gtk.Align.CENTER)
        self._morph_btn.add_css_class('flat')
        self._morph_btn.add_css_class('lex-depth-link')
        self._morph_btn.set_tooltip_text(
            _('Install the interlinear, which parses every word'))
        self._morph_btn.set_visible(False)
        self._morph_btn.connect('clicked', self._on_get_parsing)

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box.append(self._title)
        title_box.append(self._morph_lbl)
        title_box.append(self._morph_btn)
        title_scroll = Gtk.ScrolledWindow(hexpand=True)
        title_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        # .lex-title-scroll pins the overlay scrollbar to a hairline at the
        # bottom edge (see style.css) — at this scroller's one-line height
        # the stock hover-fattened bar blankets the text it scrolls.
        title_scroll.add_css_class('lex-title-scroll')
        title_scroll.set_child(title_box)
        header.append(title_scroll)

        # Loading indicator — shown while the SWORD lexicon fetch is in
        # flight on a click. The first-ever click on a Strong's word can
        # take several hundred ms (SWORD initializes its module cache),
        # which previously left the panel blank with no feedback. Lives
        # outside the title scroller so it can't scroll out of view.
        # Delayed: a warm-cache lookup resolving under the perception
        # threshold never flashes it.
        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        header.append(self._spinner)
        self._delayed_spinner = DelayedSpinner(self._spinner)

        # Into the sermon being written. Hidden unless there is a sermon to
        # add to AND an entry on screen to add — a button that is always
        # there and usually inert is a button that teaches nothing.
        self._collect_btn = Gtk.Button(
            icon_name='scriptura-sermons-symbolic')
        self._collect_btn.add_css_class('flat')
        self._collect_btn.set_visible(False)
        self._collect_btn.connect('clicked', self._on_collect)
        header.append(self._collect_btn)

        close_btn = Gtk.Button(icon_name='scriptura-window-close-symbolic')
        close_btn.add_css_class('flat')
        close_btn.set_tooltip_text(_('Close lexicon'))
        set_accessible_label(close_btn, _('Close lexicon'))
        close_btn.connect('clicked', lambda _: self.hide())
        header.append(close_btn)

        # ── Definition view (left side of horizontal paned) ──
        # `def_view` is exposed as a public attribute so the composer can
        # attach extra gestures (e.g. "close search panel on click").
        def_scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        # NEVER on the horizontal policy bounds the scrolled window's
        # natural width to its allocation — otherwise the TextView's
        # natural width briefly balloons to "longest unwrapped line"
        # the moment a new definition is inserted, pushing the lexicon
        # (and therefore the parent pane) wider for a frame.
        def_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._def_view = self.def_view = Gtk.TextView()
        self._def_view.add_css_class('definition')
        self._def_view.set_editable(False)
        self._def_view.set_cursor_visible(False)
        self._def_view.set_wrap_mode(Gtk.WrapMode.WORD)
        self._def_view.set_left_margin(16)
        self._def_view.set_right_margin(16)
        self._def_view.set_top_margin(8)
        self._def_view.set_bottom_margin(8)
        # Tab goes from link to link and Enter opens one; Ctrl+Tab leaves.
        self._def_view.set_accepts_tab(False)
        self._def_buf = self._def_view.get_buffer()
        self._links = []        # (start, end, tag name), in reading order
        self._link_at = -1      # the one the keyboard is on
        self._link_focus_tag = self._def_buf.create_tag(
            'link-focus', underline=Pango.Underline.SINGLE,
            weight=Pango.Weight.BOLD)
        # Headword (first line of an entry) rendered a tad more prominent.
        self._headword_tag = self._def_buf.create_tag(
            'headword', weight=Pango.Weight.BOLD, scale=1.1)
        def_scroll.set_child(self._def_view)

        gesture = Gtk.GestureClick.new()
        gesture.set_button(1)
        gesture.connect('pressed', self._on_def_click)
        self._def_view.add_controller(gesture)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_def_key)
        self._def_view.add_controller(keys)
        motion = Gtk.EventControllerMotion()
        motion.connect('motion', self._on_def_motion)
        self._def_view.add_controller(motion)
        # The links take the accent colour, which follows the desktop's.
        style = Adw.StyleManager.get_default()
        for prop in ('dark', 'accent-color'):
            style.connect_object(f'notify::{prop}',
                                 LexiconPanel._on_accent_changed, self)

        # Depth bar: when a scholar's lexicon pack has the word, one quiet
        # link swaps the brief entry for the full one (and back). A second
        # shows the works a Liddell-Scott entry cites. Hidden otherwise.
        self._lsj_btn = Gtk.Button(label=_('Full LSJ entry'))
        self._lsj_btn.add_css_class('flat')
        self._lsj_btn.add_css_class('lex-depth-link')
        self._lsj_btn.set_halign(Gtk.Align.START)
        # Large Text: shorten the label before pushing the pane wider.
        self._lsj_btn.set_can_shrink(True)
        self._lsj_btn.set_visible(False)
        set_accessible_label(self._lsj_btn, _('Full LSJ entry'))
        self._lsj_btn.connect('clicked', self._on_lsj_toggle)
        self._sources_btn = Gtk.Button(label=_('Show sources'))
        self._sources_btn.add_css_class('flat')
        self._sources_btn.add_css_class('lex-depth-link')
        self._sources_btn.set_can_shrink(True)
        self._sources_btn.set_visible(False)
        self._sources_btn.connect('clicked', self._on_sources_toggle)
        depth_bar = Adw.WrapBox()
        depth_bar.append(self._lsj_btn)
        depth_bar.append(self._sources_btn)
        self._showing_lsj = False
        self._showing_sources = False
        self._brief_text = None      # panel-dialect html of the brief entry

        # Under a Spanish or Russian interface: how that language's Bible
        # renders the word (renderings.py). Below the English entry, which
        # stays; hidden in English and where the Bible leaves it untranslated.
        self._native_lbl = Gtk.Label(xalign=0, wrap=True)
        self._native_lbl.add_css_class('dim-label')
        self._native_lbl.set_margin_start(16)
        self._native_lbl.set_margin_end(16)
        self._native_lbl.set_margin_top(4)
        self._native_lbl.set_margin_bottom(6)
        self._native_lbl.set_visible(False)

        self._def_box = def_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL)
        def_box.set_size_request(110, -1)   # the link whole, at stock size
        def_box.append(def_scroll)
        def_box.append(self._native_lbl)
        def_box.append(depth_bar)

        # ── Word study (right side) ──
        self._ws_box = ws_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=0)
        ws_box.add_css_class('ws-panel')
        # What the scope row below needs on one line at the stock text size,
        # in the widest of the three languages (Spanish).
        ws_box.set_size_request(_VERSES_W, -1)

        self._ws_header = Gtk.Label(label='', xalign=0, hexpand=True)
        self._ws_header.add_css_class('ws-header')
        # Same reason as _title above: bound the natural width so a
        # long progress string ("Searching Proverbs… 87 matches so far
        # (31/31)") doesn't widen the lexicon panel's allocation
        # request when it updates during the word-study scan.
        self._ws_header.set_max_width_chars(32)
        self._ws_header.set_ellipsize(Pango.EllipsizeMode.END)
        a11y.set_role(self._ws_header, Gtk.AccessibleRole.STATUS)
        ws_box.append(self._ws_header)

        # ── Scope + frequency ──
        # Two linked buttons rather than a dropdown: there are exactly two
        # answers and both fit, so a menu would hide one behind a click.
        # A wrap box: under Large Text the three are wider than the column,
        # and a plain row pushed the whole pane wider over the one beside it.
        scope_row = Adw.WrapBox(child_spacing=6)
        scope_row.add_css_class('ws-scope')
        linked = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        linked.add_css_class('linked')
        self._scope_book_btn = Gtk.ToggleButton(label=_('This book'),
                                                active=True)
        self._scope_bible_btn = Gtk.ToggleButton(label=_('Whole Bible'))
        for btn in (self._scope_book_btn, self._scope_bible_btn):
            btn.add_css_class('flat')
            linked.append(btn)
        self._scope_book_btn.connect('toggled', self._on_scope_toggled, 'book')
        self._scope_bible_btn.connect('toggled', self._on_scope_toggled,
                                      'bible')
        set_accessible_label(linked, _('Word study scope'))
        scope_row.append(linked)

        # A link, not a third scope button. It leaves this panel for the
        # search surface, which the two-accent law colours clay; styled in
        # `.ws-freq` and still a Button so it keeps focus and an action role.
        # The spacing alone never said this: 15px inside the scope pair
        # against 24px before this one, measured off a real screenshot, and
        # all three read as one kind.
        self._freq_btn = Gtk.Button(label=_('Frequency'), hexpand=True,
                                    halign=Gtk.Align.END,
                                    valign=Gtk.Align.CENTER)
        self._freq_btn.add_css_class('flat')
        self._freq_btn.add_css_class('ws-freq')
        self._freq_btn.set_tooltip_text(
            _('Open this word in search, with its count per book'))
        self._freq_btn.connect('clicked', self._on_freq_clicked)
        # Nothing to route to when the composer supplied no callback —
        # a button that does nothing is worse than one that is not there.
        self._freq_btn.set_visible(self._on_search_query is not None)
        scope_row.append(self._freq_btn)
        ws_box.append(scope_row)

        self._ws_list = Gtk.ListBox()
        self._ws_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._ws_list.connect('row-activated', self._on_ws_row_activated)
        set_accessible_label(self._ws_list, _('Word study results'))
        # The header counts what is in the list — say so, rather than leaving
        # two unrelated widgets side by side.
        a11y.labelled_by(self._ws_list, self._ws_header)
        set_accessible_label(ws_box, _('Word study'))
        a11y.set_role(ws_box, Gtk.AccessibleRole.GROUP)

        ws_scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        ws_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        ws_scroll.set_child(self._ws_list)
        ws_box.append(ws_scroll)

        # ── Horizontal paned: definition left, word study right ──
        self._h_paned = ProportionalPaned(
            orientation=Gtk.Orientation.HORIZONTAL,
            fraction=0.67, min_fraction=0.25, max_fraction=0.85,
            hexpand=True, vexpand=True)
        self._h_paned.set_start_child(def_box)
        self._h_paned.set_end_child(ws_box)
        self._h_paned.set_shrink_start_child(False)
        self._h_paned.set_shrink_end_child(False)
        self._position_tries = 0

        # No separator rule — the soft .lex-panel top border is the only divider
        # from the reading area; the header below is flat, grouped by whitespace.
        self.append(header)

        # Side by side the two need room; in a narrow pane each takes the
        # whole width in turn, under two tabs.
        self._tabs = Adw.ToggleGroup(halign=Gtk.Align.START)
        self._tabs.add_css_class('lex-tabs')
        for name, label in (('entry', _('Entry')), ('verses', _('Verses'))):
            self._tabs.add(Adw.Toggle(name=name, label=label))
        self._tabs.set_active_name('entry')
        self._tabs.set_visible(False)
        self._tabs.connect('notify::active-name', self._sync_halves)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self._tabs)
        body.append(self._h_paned)
        fold = Adw.BreakpointBin(child=body, vexpand=True)
        # A breakpoint bin does not ask its child: without the height the
        # tabs, the scope row and a verse need, a low window cuts the last.
        fold.set_size_request(_VERSES_W, 164)
        narrow = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f'max-width: {_NARROW_SP}sp'))
        narrow.connect('apply', lambda _b: self._set_narrow(True))
        narrow.connect('unapply', lambda _b: self._set_narrow(False))
        fold.add_breakpoint(narrow)
        self.append(fold)

    def _set_narrow(self, narrow):
        self._tabs.set_visible(narrow)
        (self._ws_box.add_css_class if narrow else
         self._ws_box.remove_css_class)('alone')
        self._sync_halves()

    def _sync_halves(self, *_args):
        """Both halves, or in a narrow pane the one whose tab is on."""
        both = not self._tabs.get_visible()
        shown = self._tabs.get_active_name()
        self._def_box.set_visible(both or shown == 'entry')
        self._ws_box.set_visible(both or shown == 'verses')

    # ── Public API ───────────────────────────────────────────────────────

    def set_context(self, book, module):
        """Update the book/module used to scope word-study scans.
        Called by BiblePane whenever its location changes."""
        self._book = book
        self._module = module

    def show_loading(self, strong_num, morph='', phrase_chain=None, phrase_text=None):
        """Reveal the panel immediately with a spinner while the lexicon
        fetch is running. Called by the composer on click; the real
        content arrives later via show(). Resets back history.

        Setting `_current_strong` here also lets late callbacks for a
        previous Strong's number short-circuit in `_show_content`."""
        tasks.cancel(self._verse_peek_key)
        tasks.cancel(self._ws_key)
        if self._on_dismiss_peek:
            self._on_dismiss_peek()
        self._history.clear()
        self._back_btn.set_sensitive(False)
        self._current_strong = strong_num
        self._current_morph = morph
        self._current_phrase = (phrase_chain, phrase_text)
        self._tabs.set_active_name('entry')
        self._set_title_with_phrase(strong_num, phrase_chain, phrase_text)
        self._morph_lbl.set_text('')
        self._morph_btn.set_visible(False)
        self._def_buf.set_text('')
        self._native_lbl.set_visible(False)
        self._collect_btn.set_visible(False)
        # Clear any prior word-study list and header so the user doesn't
        # see stale content from the previous word during the fetch.
        self._clear_ws()
        self._ws_header.set_text('')
        self._delayed_spinner.start()
        # The previous entry's depth link would be stale for the word now
        # loading — hide until _show_content decides for the new one.
        self._lsj_btn.set_visible(False)
        self._sources_btn.set_visible(False)
        self._reveal_if_hidden()

    def show(self, strong_num, text, morph='', phrase_chain=None, phrase_text=None):
        """Populate the panel for a Strong's number and reveal it.
        Resets the back history (this is a fresh entry from a
        Bible-text word click, not a navigation within the panel)."""
        self._delayed_spinner.stop()
        self._history.clear()
        self._back_btn.set_sensitive(False)
        self._current_strong = strong_num
        self._current_morph = morph
        self._current_phrase = (phrase_chain, phrase_text)
        self._from_text = True
        self._show_content(strong_num, text)
        self._load_word_study(strong_num)

    def _set_title_with_phrase(self, strong_num, chain, text):
        """Render the title label with an optional muted phrase-context
        suffix. For idiomatic multi-word translations like KJV's
        'God forbid' = μή (G3361) + γένοιτο (G1096), the user sees they
        clicked into a phrase, not a one-to-one word lookup."""
        base = _("Strong's {num}").format(num=strong_num)
        if not chain or len(chain) <= 1:
            self._title.set_text(base)
            return
        others = [s for s in chain if s != strong_num]
        bits = []
        if text and ' ' in text.strip():
            bits.append(_('in “{text}”').format(
                text=GLib.markup_escape_text(text.strip())))
        if others:
            bits.append(_('with {strongs}').format(strongs=' + '.join(others)))
        if not bits:
            self._title.set_text(base)
            return
        suffix = ' · '.join(bits)
        self._title.set_markup(
            f"{GLib.markup_escape_text(base)}  "
            f"<span size='small' alpha='65%'>· {suffix}</span>"
        )

    def _cancel_pos_timer(self):
        if self._pos_timer:
            GLib.source_remove(self._pos_timer)
            self._pos_timer = 0

    def hide(self):
        # Teardown path (Esc, module change via clear_state): a pending
        # spinner or divider-init timer must not fire into a hidden panel.
        self._cancel_pos_timer()
        self._delayed_spinner.stop()
        self.set_visible(False)

    def init_inner_position(self):
        """Set the horizontal paned's divider — 67% to the definition,
        33% to the word study. Called by the composer once the panel
        has been laid out (allocated_width is meaningful).

        Returns True while the allocation is not meaningful yet, so an
        idle_add caller is re-run instead of giving up. That mattered: on a
        first reveal the width can still be 0, the one-shot bailed, and
        GtkPaned kept the position it defaults to with
        `shrink_start_child(False)` — the start child's MINIMUM, which for a
        wrapping label is its longest word. The definition read
        "776 'erets eh'-rets from" one word per line down a 60px column, and
        stayed that way for the rest of the session however the pane was
        resized.
        """
        w = self._h_paned.get_allocated_width()
        if w <= 100:
            # Retried on a timer, not on idle. An idle handler returning
            # CONTINUE re-runs the moment the loop is idle, many times per
            # frame — it would burn a core waiting for a layout it cannot
            # hurry, and a bound counted in iterations could expire before
            # the first allocation ever arrived. 120 × 16ms is two seconds
            # of frames; the paned keeps its own ratio through anything slower.
            self._position_tries += 1
            if self._position_tries > 120:
                self._pos_timer = 0
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        self._position_tries = 0
        self._pos_timer = 0
        self._h_paned.set_position(int(w * 0.67))
        return GLib.SOURCE_REMOVE

    def clear_state(self):
        """Reset transient state when the module changes — called by
        BiblePane._on_module_changed."""
        tasks.cancel(self._lex_key)
        tasks.cancel(self._ws_key)
        tasks.cancel(self._verse_peek_key)
        self._history.clear()
        self._back_btn.set_sensitive(False)
        self._current_strong = None
        self._current_morph = None
        self._current_phrase = (None, None)
        self.hide()

    # ── Definition rendering ─────────────────────────────────────────────

    def _show_content(self, strong_num, text):
        # Ignore late callbacks from a previous navigation.
        if self._current_strong != strong_num:
            return GLib.SOURCE_REMOVE
        chain, ptext = self._current_phrase
        self._set_title_with_phrase(strong_num, chain, ptext)
        self._shown_strong = strong_num
        decoded = word_morphology.describe(self._current_morph)
        self._morph_lbl.set_text(decoded)
        self._morph_lbl.set_tooltip_text(
            _('This word stands in the verse in more than one form.')
            if '|' in (self._current_morph or '') else None)
        self._morph_btn.set_visible(
            self._from_text and not decoded
            and not word_morphology.has_source(strong_num))

        rendered = renderings.line(strong_num)
        self._native_lbl.set_text(rendered or '')
        self._native_lbl.set_visible(bool(rendered))

        if not text:
            missing = (
                _('Definition not found.')
                if dictionary_lookup.has_strong_lexicon(strong_num) else
                _('Install StrongsGreek or StrongsHebrew from the Module '
                  'Manager.'))
            self._clear_links()
            self._def_buf.set_text(missing)
            a11y.announce(self._title, missing)
        else:
            self._render_def(text)
            # The panel fills in without taking focus, so an AT user gets no
            # signal that the lookup landed. Name the entry that arrived.
            a11y.announce(self._title, _('{entry} loaded').format(
                entry=self._title.get_text()))

        # Depth link: offer the full article where a scholar's pack carries
        # one for this word.
        self._brief_text = text
        self._showing_lsj = False
        self._sync_depth_bar()
        self._lsj_btn.set_visible(bool(text) and (
            lexicon_data.has_lsj(strong_num) if strong_num.startswith('G')
            else hebrew_lexicon.has_entry(strong_num)))

        self._sync_collect_button(bool(text))
        self._reveal_if_hidden()

    def _sync_collect_button(self, have_entry):
        import sermons
        target = sermons.most_recent() if have_entry else None
        self._collect_target = target['id'] if target else None
        self._collect_btn.set_visible(target is not None)
        if target is None:
            return
        label = _('Add to “{title}”').format(
            title=target['title'] or _('Untitled sermon'))
        self._collect_btn.set_tooltip_text(label)
        set_accessible_label(self._collect_btn, label)

    def collected_gloss(self):
        """The entry as one line of a manuscript: the headword, its Strong's
        number, and as much of the definition as makes a sentence.

        A preacher wants the gloss, not the article — the whole entry pasted
        into a sermon is a page of somebody else's prose in the middle of
        their own, and the panel is one click away for the rest of it.
        """
        if not self._brief_text:
            return ''
        number = self._current_strong or ''
        headword, gloss = lexicon_entries.gloss(self._brief_text, number)
        head = f'{headword} ({number})' if number else headword
        if number.startswith('H'):
            head = _LTR + head      # an English line, though Hebrew opens it
        return f'{head} — {gloss}' if gloss else head

    def _on_collect(self, _btn):
        if not getattr(self, '_collect_target', None):
            return
        root = self.get_root()
        if root is None or not hasattr(root, 'collect_into_sermon'):
            return
        gloss = self.collected_gloss()
        if gloss:
            root.collect_into_sermon(self._collect_target, gloss)

    def _clear_links(self):
        self._links = []
        self._link_at = -1

    def _render_def(self, text):
        """Render a definition (panel-dialect HTML) into the buffer with
        ref tagging and the headword bump — shared by the brief entry and
        the depth view."""
        # Any re-render leaves an open verse peek pointing at stale text —
        # close it, and supersede one whose fetch is still in flight.
        tasks.cancel(self._verse_peek_key)
        if self._on_dismiss_peek:
            self._on_dismiss_peek()
        dark = Adw.StyleManager.get_default().get_dark()
        markup = _html_to_markup(text, dark)
        self._def_buf.set_text('')
        # Drop the previous entry's dynamic ref tags so browsing dozens of
        # citation-dense Abbott-Smith/LSJ articles does not bloat the table.
        if self._dynamic_tags:
            table = self._def_buf.get_tag_table()
            for tag in self._dynamic_tags:
                table.remove(tag)
            self._dynamic_tags.clear()
        try:
            self._def_buf.insert_markup(self._def_buf.get_start_iter(), markup, -1)
        except Exception:
            plain = _TAG_STRIP_RE.sub('', markup)
            self._def_buf.set_text(plain)
            _log.exception('Markup error')
        self._tag_refs([m.group(1) for m in _LINK_RE.finditer(text)])
        # Bump the headword (first line) so the lemma stands out from the gloss.
        head_start = self._def_buf.get_start_iter()
        head_end = head_start.copy()
        if not head_end.ends_line():
            head_end.forward_to_line_end()
        self._def_buf.apply_tag(self._headword_tag, head_start, head_end)
        # Entry swaps (new word, back-nav, LSJ depth toggle) arrive with a
        # soft fade instead of a pop; the word-study list streams in rows
        # and needs none. Never the reading text.
        fade_in(self._def_view)

    def _on_lsj_toggle(self, _btn):
        """Swap the definition area between the brief entry and the full
        article for the same word."""
        self._show_depth(not self._showing_lsj)

    def _on_sources_toggle(self, _btn):
        self._showing_sources = not self._showing_sources
        self._show_depth(True)

    def _show_depth(self, full):
        number = self._current_strong or ''
        text = self._brief_text or ''
        if full:
            text = (lexicon_data.lookup_lsj(number, self._showing_sources)
                    if number.startswith('G') else
                    hebrew_lexicon.lookup(number))
            if not text:
                return
        self._render_def(text)
        self._showing_lsj = full
        self._sync_depth_bar()

    def _sync_depth_bar(self):
        number = self._current_strong or ''
        greek = number.startswith('G')
        if not self._showing_lsj:
            label = _('Full LSJ entry') if greek else _('Brown-Driver-Briggs')
        elif greek and lexicon_data.has_brief(number):
            label = _('Brief entry (Abbott-Smith)')
        else:
            label = _('Brief entry (Strong’s)')
        self._lsj_btn.set_label(label)
        set_accessible_label(self._lsj_btn, label)
        self._sources_btn.set_label(
            _('Hide sources') if self._showing_sources else _('Show sources'))
        self._sources_btn.set_visible(self._showing_lsj and greek)

    def _on_get_parsing(self, _btn):
        root = self.get_root()
        if hasattr(root, 'show_interlinear_downloads'):
            root.show_interlinear_downloads()

    def _reveal_if_hidden(self):
        """Reveal the panel, first nudging the outer vertical paned to the
        lexicon's compact height. Setting that position BEFORE the panel
        becomes visible matters: the outer paned has been allocated since
        BiblePane was constructed (only this end-child was hidden), so its
        height is already known and the position-set sticks for the next
        allocation. Without it, GtkPaned's first layout with both children
        visible uses a roughly 50/50 default and the lexicon flashes as a
        huge empty half-pane for a frame before the idle callback shrinks it
        to ~200px."""
        if self.get_visible():
            return
        if self._on_first_show:
            self._on_first_show()
        self.set_visible(True)
        self._cancel_pos_timer()
        self._position_tries = 0
        self._pos_timer = GLib.timeout_add(16, self.init_inner_position)

    def _link_colour(self):
        style = Adw.StyleManager.get_default()
        return style.get_accent_color().to_standalone_rgba(style.get_dark())

    def _on_accent_changed(self, *_args):
        for tag in self._dynamic_tags:
            tag.set_property('foreground-rgba', self._link_colour())

    def _tag_refs(self, named):
        """Tag the references in the definition body: Strong's numbers with
        their G or H, which open that entry, and verses, which open a peek.
        `named` holds the targets of the links the entry marks itself, in
        order; the marks are taken out here."""
        buf = self._def_buf
        table = buf.get_tag_table()
        text = buf.get_text(*buf.get_bounds(), False)
        links = []
        out = 0         # marks taken out so far
        opened = 0
        targets = iter(named)
        for m in re.finditer(f'[{_LINK_OPEN}{_LINK_CLOSE}]', text):
            at = m.start() - out
            buf.delete(buf.get_iter_at_offset(at),
                       buf.get_iter_at_offset(at + 1))
            out += 1
            if m.group() == _LINK_OPEN:
                opened = at
            else:
                links.append((opened, at, f'sref:{next(targets)}'))
        if out:
            text = buf.get_text(*buf.get_bounds(), False)
        links += [(m.start(), m.end(), f'strg:{m.group(1)}{m.group(2)}')
                  for m in _REF_STRONG_RE.finditer(text)]
        if not named:
            links += [(start, end, f'sref:{book}:{ch}:{v}') for
                      start, end, book, ch, v in
                      lexicon_data.scripture_refs(text)]
        self._links = sorted(links)
        self._link_at = -1
        colour = self._link_colour()
        for start, end, name in self._links:
            tag = table.lookup(name)
            if not tag:
                # Colour-only: at Abbott-Smith's citation density an
                # underline per ref makes the entry read like a link
                # index — the link colour alone carries the affordance.
                tag = buf.create_tag(name, foreground_rgba=colour)
                self._dynamic_tags.append(tag)
            buf.apply_tag(tag, buf.get_iter_at_offset(start),
                          buf.get_iter_at_offset(end))

    # ── Links from the keyboard and under the pointer ────────────────────

    def _on_def_key(self, _ctrl, keyval, _code, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return Gdk.EVENT_PROPAGATE
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            back = (keyval == Gdk.KEY_ISO_Left_Tab
                    or state & Gdk.ModifierType.SHIFT_MASK)
            return self._move_link(-1 if back else 1)
        if (keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
                and self._link_at >= 0):
            start, _end, name = self._links[self._link_at]
            self._open_link(name, self._def_buf.get_iter_at_offset(start))
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _move_link(self, step):
        """The next link, or on past the last one and out of the entry."""
        buf = self._def_buf
        buf.remove_tag(self._link_focus_tag, *buf.get_bounds())
        at = self._link_at + step
        if self._link_at < 0 and step < 0 or not 0 <= at < len(self._links):
            self._link_at = -1
            return Gdk.EVENT_PROPAGATE
        self._link_at = at
        start, end, _name = self._links[at]
        first, last = (buf.get_iter_at_offset(o) for o in (start, end))
        buf.apply_tag(self._link_focus_tag, first, last)
        self._def_view.scroll_to_iter(first, 0.1, False, 0, 0)
        a11y.announce(self._def_view, buf.get_text(first, last, False))
        return Gdk.EVENT_STOP

    def _link_name_at(self, x, y):
        """(tag name, iter) of the link under a point of the view."""
        bx, by = self._def_view.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(x), int(y))
        found, it = self._def_view.get_iter_at_location(bx, by)
        if found:
            for tag in it.get_tags():
                name = tag.get_property('name') or ''
                if name.startswith(('strg:', 'sref:')):
                    return name, it
        return None, it

    def _on_def_motion(self, _ctrl, x, y):
        name, _it = self._link_name_at(x, y)
        self._def_view.set_cursor_from_name('pointer' if name else 'text')

    def _open_link(self, name, it):
        kind, _colon, target = name.partition(':')
        if kind == 'strg':
            self._navigate_to(target)
        else:
            book, ch, v = target.rsplit(':', 2)
            self._show_verse_peek(book, int(ch), int(v), it)

    # ── Word study list ──────────────────────────────────────────────────

    def _on_scope_toggled(self, btn, scope):
        """Linked toggles, held mutually exclusive by hand — GTK4 has no
        radio group for ToggleButton, and letting both go off would leave
        the list scoped to nothing.

        `_scope_settling` is not defensive padding, it is the whole
        correctness of this pair. Turning the other button off emits ITS
        `toggled`, which re-enters here with the old `_ws_scope` still in
        place, reads the pair as "both off" and turns the button the
        reader just left straight back on. The measured result was the
        list scoped to the whole Bible with *This book* still lit — the
        controls lying about what is below them.
        """
        if self._scope_settling:
            return
        if not btn.get_active():
            # Clicking the lit button again: keep it lit rather than
            # leaving the pair with no answer.
            if self._ws_scope == scope:
                self._scope_settling = True
                try:
                    btn.set_active(True)
                finally:
                    self._scope_settling = False
            return
        self._scope_settling = True
        try:
            other = (self._scope_bible_btn if scope == 'book'
                     else self._scope_book_btn)
            other.set_active(False)
        finally:
            self._scope_settling = False
        if self._ws_scope == scope:
            return
        self._ws_scope = scope
        if self._current_strong:
            self._load_word_study(self._current_strong)

    def _on_freq_clicked(self, _btn):
        """Hand the word to the search panel, which already draws a count
        per section and per book."""
        if self._on_search_query and self._current_strong:
            self._on_search_query(
                f'strong:{lemma_index.normalise_strongs(self._current_strong)}')

    def _ws_chapters(self, strong_num, book, module, scope):
        """Yields (steps in all, book, [(book, chapter), …]) — what the scan
        has to load, in reading order: a step per chapter within one book,
        a step per book across the Bible.

        Across the Bible only the chapters whose stored text carries the
        number are rendered, 90-odd rather than 1,189; finding them reads
        the module itself, so both scopes answer to one authority. An
        interlinear is asked through its index of words.

        `scope` is the value captured when the scan started, never
        self._ws_scope: this runs on a worker thread, and a reader who
        switches scope mid-scan would otherwise have the running scan
        change its mind halfway down the Bible.
        """
        if scope == 'book':
            total = sword_bridge.chapter_count_in(module, book)
            for ch in range(1, total + 1):
                yield total, book, [(book, ch)]
            return
        number = lemma_index.normalise_strongs(strong_num)
        books = [*sword_bridge._ALL_BOOKS, *sword_bridge.module_books(module)]
        held: dict[str, list[int]] | None = None
        if interlinear_data.is_interlinear_module(module):
            held = {}
            for ref_book, ch, _verse in lemma_index.refs(
                    [search_query.Filter('strong', number, False)]):
                chapters = held.setdefault(ref_book, [])
                if ch not in chapters:
                    chapters.append(ch)
        for scan_book in books:
            chapters = (held.get(scan_book, []) if held is not None else
                        sword_bridge.tagged_chapters(module, scan_book, number))
            yield len(books), scan_book, [(scan_book, ch) for ch in chapters]

    def _load_word_study(self, strong_num):
        # Clear the list immediately so the user sees the new search start.
        self._clear_ws()

        # Capture the search context so a late callback after navigation
        # can be discarded.
        book, module = self._book, self._module
        scope = self._ws_scope
        if not book or not module:
            self._ws_header.set_text('')   # no context — nothing to scan
            return
        a11y.status(self._ws_header, _('Searching…'))
        self._ws_progress.reset()

        # Padding-agnostic: interlinear clicks pass G746 while module
        # markup carries strong:G0746. Compiled once outside the loop.
        pattern = _scan_pattern(strong_num)

        def fetch(task):
            # A mid-scan failure still reaches _ws_finalize with the partial
            # count — a dead scan would leave the header on 'Searching…'
            # forever. (The runner's on_error backstops the same way.)
            running = 0
            try:
                for i, (total, scan_book, places) in enumerate(
                        self._ws_chapters(strong_num, book, module, scope),
                        start=1):
                    batch = []
                    for place in places:
                        if not task.is_current():
                            return running  # superseded — stop scanning
                        # content, never sword_bridge: an eBible translation
                        # is a Bible the reader may have open, and the SWORD
                        # call answers [] for it without raising.
                        for v_num, html in _scan_chapter(module, *place):
                            if pattern.search(str(html)):
                                markup = _make_verse_markup(html, strong_num)
                                batch.append((*place, v_num, markup))
                    if not task.is_current():
                        return running
                    running += len(batch)
                    task.post(self._ws_chapter_done, strong_num, book,
                              module, scope, batch, scan_book, i, total,
                              running)
            except Exception:
                _log.exception('word study scan failed')
            return running

        tasks.submit(
            self._ws_key, fetch,
            lambda running: self._ws_finalize(strong_num, book, module,
                                              scope, running),
            on_error=lambda _exc: self._ws_finalize(strong_num, book, module,
                                                    scope, 0))

    def _clear_ws(self):
        """Empty the list AND the page bookkeeping. `show_loading` clears
        between two words, so leaving a previous whole-Bible scan's
        hundreds of pending matches behind would have them paged into the
        next word's list."""
        clear_children(self._ws_list)
        self._ws_more_row = None
        self._ws_more_btn = None
        self._ws_pending = []
        self._ws_room = _WS_ROW_CAP

    def _ws_stale(self, strong_num, book, module, scope):
        """Whether a callback belongs to a search the reader has left —
        a different word, book, module, or scope."""
        return (self._current_strong != strong_num
                or self._book != book
                or self._module != module
                or self._ws_scope != scope)

    def _ws_chapter_done(self, strong_num, book, module, scope, batch,
                         scan_book, i, total, running):
        # Discard stale callbacks — the user may have navigated to a
        # different word, book, or module while the scan was in flight.
        if self._ws_stale(strong_num, book, module, scope):
            return GLib.SOURCE_REMOVE
        # Progress header — running count + position. Whole-Bible scope
        # names the book being read; within one book that would repeat the
        # same word on every tick.
        where = book_label(book) if scope == 'book' else book_label(scan_book)
        progress = ngettext(
            'Searching {book}… {n} match so far ({ch}/{total})',
            'Searching {book}… {n} matches so far ({ch}/{total})',
            running).format(book=where, n=running, ch=i, total=total)
        self._ws_header.set_text(progress)
        # The header restates itself once per chapter (up to 150 of them);
        # rate-limit the spoken version.
        self._ws_progress.progress(self._ws_header, progress)
        self._ws_pending.extend(batch)
        self._build_ws_page(scope)
        return GLib.SOURCE_REMOVE

    def _build_ws_page(self, scope):
        """Build up to one page of rows out of what the scan has found.

        Rows are built a page at a time rather than capped outright: a
        GtkListBox does not virtualise, and ἀγάπη alone is 104 verses
        while G3588 is most of the New Testament. The cap used to be the
        end of the list; now it is the end of a page."""
        if self._ws_room == 0 and self._ws_more_btn is not None:
            if self._ws_pending:
                self._ws_more_btn.set_label(ngettext(
                    'Show {n} more verse', 'Show {n} more verses',
                    len(self._ws_pending)).format(n=len(self._ws_pending)))
            return
        if self._ws_more_row is not None:
            self._ws_list.remove(self._ws_more_row)
            self._ws_more_row = None
            self._ws_more_btn = None
        take = self._ws_pending[:self._ws_room]
        del self._ws_pending[:self._ws_room]
        self._ws_room -= len(take)
        for ref_book, c, v_num, markup in take:
            self._ws_list.append(
                self._build_ws_row(ref_book, c, v_num, markup, scope))
        if self._ws_pending:
            self._ws_more_row, self._ws_more_btn = self._make_more_row(scope)
            self._ws_list.append(self._ws_more_row)

    def _make_more_row(self, scope):
        btn = Gtk.Button(label=ngettext(
            'Show {n} more verse', 'Show {n} more verses',
            len(self._ws_pending)).format(n=len(self._ws_pending)))
        btn.add_css_class('flat')
        btn.connect('clicked', self._on_show_more, scope)
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.set_selectable(False)
        row.set_child(btn)
        return row, btn

    def _on_show_more(self, _btn, scope):
        self._ws_room = _WS_ROW_CAP
        self._build_ws_page(scope)

    def _ws_finalize(self, strong_num, book, module, scope, running):
        if self._ws_stale(strong_num, book, module, scope):
            return GLib.SOURCE_REMOVE
        self._ws_progress.reset()
        if scope == 'book':
            summary = ngettext(
                '{n} verse in {book}', '{n} verses in {book}',
                running).format(n=running, book=book_label(book))
        else:
            summary = ngettext(
                '{n} verse in the whole Bible',
                '{n} verses in the whole Bible',
                running).format(n=running)
        a11y.status(self._ws_header, summary)
        return GLib.SOURCE_REMOVE

    def _build_ws_row(self, ref_book, ch, v_num, markup, scope='book'):
        row = Gtk.ListBoxRow()
        row._nav = (ref_book, ch, v_num)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        card.set_margin_start(8)
        card.set_margin_end(8)
        card.set_margin_top(6)
        card.set_margin_bottom(6)
        # Within one book the book name is the header's; across the whole
        # Bible it is the only thing telling Romans 5:8 from 1 John 4:8.
        ref_text = (f'{ch}:{v_num}' if scope == 'book'
                    else f'{book_label(ref_book)} {ch}:{v_num}')
        ref_lbl = Gtk.Label(label=ref_text, xalign=0)
        ref_lbl.add_css_class('dim-label')
        text_lbl = Gtk.Label(xalign=0, wrap=True)
        text_lbl.add_css_class('lex-verse')
        # Cap the label's *natural* width so the ListBox doesn't request
        # "widest verse" worth of horizontal space when a batch of rows
        # arrives — that's what made the panel pop wider for a frame.
        text_lbl.set_max_width_chars(40)
        try:
            text_lbl.set_markup(markup)
        except Exception:
            _log.exception('word study verse not set as markup')
            text_lbl.set_text(_TAG_STRIP_RE.sub('', markup))
        card.append(ref_lbl)
        card.append(text_lbl)
        row.set_child(card)
        return row

    def _on_ws_row_activated(self, _listbox, row):
        if hasattr(row, '_nav') and self._on_word_study_navigate:
            self._on_word_study_navigate(*row._nav)

    # ── Verse peek (clicking a scripture citation) ───────────────────────

    def _on_panel_unmap(self, _widget):
        tasks.cancel(self._verse_peek_key)
        if self._on_dismiss_peek:
            self._on_dismiss_peek()

    def _on_panel_unrealize(self, _widget):
        self._cancel_pos_timer()
        self._delayed_spinner.stop()
        tasks.cancel(self._lex_key)
        tasks.cancel(self._ws_key)
        tasks.cancel(self._verse_peek_key)
        if self._on_dismiss_peek:
            self._on_dismiss_peek()

    def _show_verse_peek(self, book, chapter, verse, it):
        """Preview a cited verse in a small anchored popover — the
        footnote-peek idiom. A citation click must not tear the user away
        from the pane they're studying, so nothing navigates. The popover
        is the pane's shared self-healing peek (on_show_peek): a popover
        of our own — autohide or not — gets unmapped by the post-click
        relayout churn and vanishes within a second; the pane's instance
        reshows until the layout is stable and only then becomes visible."""
        if self._on_show_peek is None:
            return
        r = self._def_view.get_iter_location(it)
        wx, wy = self._def_view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r.x, r.y)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = (
            wx, wy, max(1, r.width), r.height)

        module = _preview_bible_module()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_size_request(280, -1)
        cap_text = f'{book_label(book)} {chapter}:{verse}'
        if module:
            cap_text += f' · {module_labels.display_name(module)}'
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cap = Gtk.Label(label=cap_text, xalign=0, hexpand=True)
        cap.add_css_class('caption')
        cap.add_css_class('dim-label')
        head.append(cap)
        if self._on_open_verse and module:
            open_btn = Gtk.Button(icon_name='scriptura-go-next-symbolic')
            open_btn.add_css_class('flat')
            open_btn.set_valign(Gtk.Align.CENTER)
            open_btn.set_tooltip_text(_('Open in Bible pane'))
            set_accessible_label(open_btn, _('Open in Bible pane'))

            def _open(_btn):
                # The peek's job is done — close it before the pane
                # opens (the relayout would strand it mid-air anyway).
                if self._on_dismiss_peek:
                    self._on_dismiss_peek()
                self._on_open_verse(book, chapter, verse, module)

            open_btn.connect('clicked', _open)
            head.append(open_btn)
        box.append(head)
        body = Gtk.Label(xalign=0, wrap=True)
        body.set_max_width_chars(44)
        body.add_css_class('fnote-body')
        body.add_css_class('peek-reading')
        box.add_css_class('peek-reading-box')
        box.append(body)
        for m in ('top', 'bottom', 'start', 'end'):
            getattr(box, f'set_margin_{m}')(14)

        if module is None:
            body.set_text(_('No Bible installed.'))
            self._on_show_peek(self._def_view, rect, box)
            return

        # Fetch off the main thread (first hit may touch disk), and only
        # show the peek once the verse text is in the box — popping up
        # with an empty body and resizing when the text lands reads as
        # flicker. A newer peek (or any dismissing click) supersedes this
        # one on the task key.
        def fetch(_task):
            verses = content.load_chapter(module, book, chapter)
            # App-space in, module numbering out — same translation the
            # comparison list and pane_search make (see map_target_verse).
            want = sword_bridge.map_target_verse(module, book, chapter, verse)
            for v_num, html in verses:
                if v_num == want:
                    return _make_verse_markup(html)
            return ''

        def show(markup):
            if markup:
                body.set_markup(markup)
            else:
                body.set_text(_('Verse not found in this Bible.'))
            self._on_show_peek(self._def_view, rect, box)

        tasks.submit(self._verse_peek_key, fetch, show,
                     on_error=lambda _exc: show(''))

    # ── In-panel navigation (clicking a cross-reference) ────────────────

    def _navigate_to(self, strong_num):
        # An entry still loading was never seen: a double click on a link
        # would file the old text under the new number.
        if self._current_strong == self._shown_strong:
            top = self._def_view.get_iter_at_location(
                0, self._def_view.get_visible_rect().y)[1]
            self._history.append((
                self._current_strong, self._current_morph,
                self._current_phrase, self._from_text, self._brief_text,
                self._showing_lsj, self._showing_sources, top.get_offset()))
            self._back_btn.set_sensitive(True)
        self._current_strong = strong_num
        self._current_morph = None
        # Within-lexicon navigation isn't anchored to a specific Bible
        # phrase, so clear the phrase suffix from the title.
        self._current_phrase = (None, None)
        self._from_text = False
        self._fetch_entry(strong_num)

    def _on_back(self, _btn):
        """The entry before, as the reader left it."""
        if not self._history:
            return
        tasks.cancel(self._lex_key)
        self._delayed_spinner.stop()
        (self._current_strong, self._current_morph, self._current_phrase,
         self._from_text, text, full, sources, top) = self._history.pop()
        self._back_btn.set_sensitive(bool(self._history))
        self._show_content(self._current_strong, text)
        self._showing_sources = sources
        if full:
            self._show_depth(True)
        mark = self._def_buf.create_mark(
            None, self._def_buf.get_iter_at_offset(top), True)
        self._def_view.scroll_to_mark(mark, 0, True, 0, 0)
        self._load_word_study(self._current_strong)

    def _fetch_entry(self, strong_num):
        """Look up a Strong's entry off-thread, then render it and kick the
        word-study scan. Latest-wins per panel: fast back-to-back
        navigations render only the newest entry (the older lookup used
        to race it to the buffer)."""
        self._delayed_spinner.start()

        def apply(text):
            if self._current_strong != strong_num:
                return
            self._delayed_spinner.stop()
            self._show_content(strong_num, text)
            self._load_word_study(strong_num)

        tasks.submit(self._lex_key,
                     lambda _task: dictionary_lookup.lookup_strong(strong_num),
                     apply, on_error=lambda _exc: apply(None))

    def _on_def_click(self, gesture, n_press, x, y):
        # Any click in the view dismisses an open verse peek (the shared
        # peek is non-autohide, so we close it ourselves) and supersedes
        # a peek whose fetch is still in flight, so it can't pop up after
        # this click moved on. A click on another citation re-peeks below.
        tasks.cancel(self._verse_peek_key)
        if self._on_dismiss_peek:
            self._on_dismiss_peek()
        name, it = self._link_name_at(x, y)
        if name:
            self._open_link(name, it)
