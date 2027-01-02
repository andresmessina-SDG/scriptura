"""The pane's peek: the small popover that answers a double-clicked word.

One reused, non-autohide popover per pane carries three kinds of peek — a
dictionary look-up, a footnote, and the lexicon panel's verse peek — so the
dismissal paths (a click in the view, Escape, a module change, a newer look-up)
cover all of them. It shows invisibly and is revealed once it has survived the
relayout a click sets off in the other pane; see `_ensure_peek_popover`.

Moved out of pane.py whole. The method bodies read the pane's state through
the proxies below exactly as they did inline; the pane stays the owner of the
view, the buffer and the reading position.
"""
import logging
import re

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Graphene, Gtk

import a11y
import content
import genealogy_bridge
import motion
import dictionary_articles
import dictionary_lookup
import dictionary_view
import settings
import styles
import sword_bridge
import tasks
from a11y import set_accessible_label
from gtk_utils import clear_children
from i18n import _, current_language, ngettext
from page_markup import curl_quotes, scale_scripts

_log = logging.getLogger('scriptura.pane')


def _html_to_markup(html, dark):
    # The reading view's converter. Imported at call time: pane.py imports
    # this module, so importing it back at the top would be a cycle.
    from page_markup import _html_to_markup as convert
    return convert(html, dark)


_DICT_SHORT_NAMES = {
    # Hand-tuned for common SWORD dict modules where the heuristic below
    # would otherwise pick a less recognisable form.
    'Easton':       "Easton's",
    'Smith':        "Smith's",
    'ISBE':         'ISBE',
    'Naves':        "Nave's",
    'Torreys':      "Torrey's",
    'WebstersDict': "Webster's 1913",
    'Wikcionario':  'Wikcionario',
    'TyndaleBD':    'Tyndale',
    'FreDAW':       'Westphal',
    'RusCARSTDICT': 'CARS',
}

_DICT_FLUFF_WORDS = {
    'dictionary', 'encyclopedia', 'revised', 'unabridged',
    'concise', 'of', 'the', 'english', 'language', 'bible',
    'topical', 'textbook', 'a', 'an',
    # Spanish — the app ships a Spanish interface and now a Spanish
    # dictionary, whose Description is generic in exactly the same way.
    'diccionario', 'enciclopedia', 'general', 'español', 'española',
    'lengua',
}

def _short_dict_title(mod_name, mod_desc):
    """Compact label for the dict popup tabs. SWORD descriptions can run
    to ~60 chars (e.g. "Webster's 1913 Revised Unabridged Dictionary of
    the English Language"), which wraps the StackSwitcher awkwardly and
    pushes tabs off the popup edges. Prefer a known short name; fall back
    to first 1-2 distinctive words from the description plus any
    4-digit year."""
    if mod_name in _DICT_SHORT_NAMES:
        return _DICT_SHORT_NAMES[mod_name]
    words = []
    year = None
    for raw in mod_desc.split():
        clean = raw.rstrip(',.;:').strip()
        if not clean:
            continue
        if re.fullmatch(r'\d{4}', clean):
            year = clean
            continue
        # A dash or bullet separating the name from its blurb is not a word:
        # counting it as one spent half the two-word budget and left the
        # label trailing a dangling em dash ("Wikcionario —").
        if not re.search(r'\w', clean):
            continue
        if clean.lower() in _DICT_FLUFF_WORDS:
            break
        words.append(clean)
        if len(words) >= 2:
            break
    short = ' '.join(words) if words else mod_name
    return f'{short} {year}' if year else short

def _strip_leading_headword(html, word):
    """Drop a leading headword that duplicates the peek's serif title (plus
    any indent the SWORD HTML carries). Best-effort: if nothing matches, the
    body is returned unchanged.
    """
    stripped = re.sub(
        r'^\s*(?:<[^>]+>\s*)*' + re.escape(word)
        # A middle dot means the word heads a compound label
        # ("dios · Sustantivo masculino"), where dropping the word
        # alone would strand the separator. Leave those whole.
        + r'(?!\s*·)'
        + r'(?:\s*</[^>]+>)*\s*(?:<br\s*/?>|[—:.\-,])?\s*',
        '', html, count=1, flags=re.IGNORECASE)
    return re.sub(r'^(?:\s| |&nbsp;)+', '', stripped)


class PeekController:

    def __init__(self, pane):
        self._pane = pane
        #: The shared popover, built on first use.
        self.pop = None
        # The self-heal's state: True while the reader (or this code) closed
        # the peek on purpose; how many reshows this show has spent; when it
        # opened; the pending reveal; the running fade.
        self._dict_user_closed = False
        self._dict_retries = 0
        self._dict_open_at = 0
        self._dict_reveal_timer = 0
        self._peek_fade = None
        # The dictionary body's height cap, and the verse the looked-up word
        # sits in (the genealogy fragment disambiguates on it).
        self._dict_max_body = 320
        self._peek_verse = 0
        # Where the reading view was scrolled when the peek opened. A peek
        # points at a place in the text; once the text moves it points at
        # the wrong words, so a scroll closes it (on_reading_scroll).
        self._scroll_at = 0.0
        self._scroll_timer = 0

    # ── Proxies to pane-owned state ──────────────────────────────────────────

    @property
    def _view(self):
        return self._pane.view

    @property
    def _buffer(self):
        return self._pane._buffer

    @property
    def _book(self):
        return self._pane.book

    @property
    def _chapter(self):
        return self._pane.chapter

    @property
    def _module(self):
        return self._pane.module

    @property
    def _chapter_footnotes(self):
        return self._pane._chapter_footnotes

    @property
    def _lex_panel(self):
        return self._pane._lex_panel

    @property
    def _on_open_lineage(self):
        return self._pane._on_open_lineage

    @property
    def _hover_gloss_range(self):
        return self._pane._hover_gloss_range

    @_hover_gloss_range.setter
    def _hover_gloss_range(self, value):
        self._pane._hover_gloss_range = value

    def on_dict_click(self, gesture, n_press, x, y):
        # Any click in the view dismisses an open dict peek (it's non-autohide,
        # so we close it ourselves).
        existing = self.pop
        if existing is not None and existing.get_visible():
            self._dict_user_closed = True
            existing.popdown()
        if n_press != 2:
            return
        bx, by = self._view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        if self._view.harmony_sign_at(bx, by) is not None:
            return      # a harmony sign in the margin, not a word
        found, it = self._view.get_iter_at_location(bx, by)
        if not found:
            return
        word = self.word_at(it)
        if word is not None:
            # Off the click dispatch, but at once: the popover shows invisibly
            # and is revealed only once stable, so there is no relayout to
            # wait out here. A 100 ms wait was a fifth of the time to the peek.
            # A timeout, not an idle: an idle waits behind every frame and
            # layout pass, and never ran while the panels slid open.
            GLib.timeout_add(0, self.show_dict_popup, *word)

    def word_at(self, it):
        """(the word at `it`, where it starts), or None."""
        # Suppress on navigation links (devref) and footnote markers (the
        # first click already opened the note peek); Strong's-tagged words
        # should still open the dict popup on double-click — the lexicon
        # opens on the first click, the dict on the second.
        for tag in it.get_tags():
            name = tag.get_property('name') or ''
            if name.startswith(('devref:', 'bookref:', 'fnote:')):
                return None
        word_start = it.copy()
        word_end = it.copy()
        if not word_start.starts_word():
            word_start.backward_word_start()
        if not word_end.ends_word():
            word_end.forward_word_end()
        word = self._buffer.get_text(word_start, word_end, False).strip()
        if word and word.replace("'", '').replace('’', '').isalpha():
            return word, word_start.get_offset()
        return None

    def attach_to_label(self, label):
        """Wire the double-click dictionary peek onto a card label (commentary
        quote, caption, archaeology body). Makes the text selectable so GTK's
        native double-click selects the word; a CAPTURE-phase click then reads
        that selection and shows the same peek used in the reading view."""
        if label is None:
            return
        label.set_selectable(True)
        g = Gtk.GestureClick.new()
        g.set_button(1)
        g.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        g.connect('pressed', self._on_label_dict_click, label)
        label.add_controller(g)

    def _on_label_dict_click(self, gesture, n_press, x, y, label):
        # Any click dismisses an open peek (it's non-autohide). Defer the
        # lookup so the label has settled its native double-click selection.
        existing = self.pop
        if existing is not None and existing.get_visible():
            self._dict_user_closed = True
            existing.popdown()
        if n_press == 2:
            GLib.timeout_add(50, self._label_dict_lookup, label, int(x), int(y))

    def _label_dict_lookup(self, label, x, y):
        if label.get_root() is None or not label.get_mapped():
            return GLib.SOURCE_REMOVE
        non_empty, s, e = label.get_selection_bounds()
        if non_empty:
            word = label.get_text()[s:e].strip()
            if word and word.replace("'", '').replace('’', '').isalpha():
                rect = Gdk.Rectangle()
                rect.x, rect.y, rect.width, rect.height = x, y, 1, 1
                self.show_dict_popup_at(word, label, rect)
        return GLib.SOURCE_REMOVE

    def _dict_reshow(self, pop):
        """Re-show the dict peek after the relayout cascade unmapped it (see
        the self-heal note in _show_dict_popup). Still invisible (opacity 0)
        until it survives long enough to be revealed."""
        if self.pop is pop and not self._dict_user_closed:
            get_parent = getattr(pop, 'get_parent', None)
            if get_parent is not None:
                parent = get_parent()
                if (parent is None or parent.get_root() is None
                        or not parent.get_mapped()):
                    return GLib.SOURCE_REMOVE
            pop.set_opacity(0.0)
            pop.popup()
            self._dict_arm_reveal(pop)
        return GLib.SOURCE_REMOVE

    def _dict_arm_reveal(self, pop):
        """Reveal the peek once it has stayed mapped briefly — i.e. the
        relayout cascade is over. Re-armed on every (re)show and cancelled
        whenever a close interrupts, so opacity only reaches 1 on a stable
        show and the user never sees the intervening churn."""
        if self._dict_reveal_timer:
            GLib.source_remove(self._dict_reveal_timer)
        self._dict_reveal_timer = GLib.timeout_add(130, self._dict_reveal, pop)

    def _dict_reveal(self, pop):
        self._dict_reveal_timer = 0
        if self.pop is pop and not self._dict_user_closed:
            self._peek_fade_in(pop)
        return GLib.SOURCE_REMOVE

    def _peek_fade_in(self, pop):
        """Fade the stable peek up to full opacity (EASE_FADE) instead of a
        hard flip — the reveal step only; the show-when-stable/self-heal
        choreography around it is untouched. Adw.TimedAnimation follows
        gtk-enable-animations, so reduced motion collapses this back to
        the instant flip."""
        prev = self._peek_fade
        if prev is not None:
            prev.pause()
        target = Adw.PropertyAnimationTarget.new(pop, 'opacity')
        anim = Adw.TimedAnimation.new(
            pop, pop.get_opacity(), 1.0, motion.DURATION_MICRO, target)
        anim.set_easing(motion.EASE_FADE)
        self._peek_fade = anim
        anim.play()

    def dismiss(self):
        """Close an open dictionary peek. Returns True if one was open — the
        window's Escape handler uses this. A reader who had stepped into the
        peek goes back to the word."""
        self._hover_gloss_range = None  # a dismissed gloss can re-dwell
        # Set even when the peek is not showing: the self-heal may have it
        # down for a moment with a reshow queued, and the reshow must not
        # bring it back.
        self._dict_user_closed = True
        pop = self.pop
        if pop is not None and pop.get_visible():
            if pop.get_focus_child() is not None and pop.get_parent():
                pop.get_parent().grab_focus()
            pop.popdown()
            return True
        return False

    def on_reading_scroll(self, value):
        """Close a peek on the reading view once the text scrolls under it.
        A pixel or two of layout settle is not a scroll, and nor is a jump
        undone at once: the first click on a verse opens the cross-reference
        bar, and the page goes 80px and back as it shrinks."""
        if self._scrolled_under(value) and not self._scroll_timer:
            self._scroll_timer = GLib.timeout_add(50, self._close_if_scrolled)

    def _scrolled_under(self, value):
        pop = self.pop
        return (pop is not None and pop.get_visible()
                and pop.get_parent() is self._view
                and abs(value - self._scroll_at) > 2)

    def _close_if_scrolled(self):
        self._scroll_timer = 0
        if self._scrolled_under(self._view.get_vadjustment().get_value()):
            self.dismiss()
        return GLib.SOURCE_REMOVE

    def _peek_room(self, anchor_widget, rect, pop):
        """Point `pop` at whichever side of `rect` has more room, and return
        the pixels available on that side.

        A popover taller than the window is never placed: GTK closes it the
        moment it is shown, the self-heal reshows it, and after twelve rounds
        the peek is simply unopenable. So every peek whose body can run long
        measures the room first and caps itself to it (_peek_scroller). Room
        is measured in the window, where the popover actually lives — it can
        extend up over the toolbar."""
        root = anchor_widget.get_root()
        y, win_h = rect.y, anchor_widget.get_height()
        if root is not None:
            ok, pt = anchor_widget.compute_point(
                root, Graphene.Point().init(float(rect.x), float(rect.y)))
            if ok:
                y = pt.y
            win_h = root.get_height()
        above, below = y, win_h - (y + rect.height)
        if above > below:
            pop.set_position(Gtk.PositionType.TOP)
            return above
        pop.set_position(Gtk.PositionType.BOTTOM)
        return below

    @staticmethod
    def _peek_scroller(child, avail, chrome=86):
        """Wrap a peek's body so a long one scrolls inside the popover instead
        of demanding a height that cannot be placed. `chrome` is what the
        popover spends around the body — caption, margins, arrow. A short body
        keeps its natural height and never shows a bar."""
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(int(max(140, min(420, avail - chrome))))
        scroll.set_child(child)
        return scroll

    def show_anchored(self, anchor_widget, rect, content):
        """Show `content` in the shared self-healing peek popover, anchored
        at `rect` in `anchor_widget`. The lexicon panel's verse peek rides
        the same instance as the dictionary/footnote peeks, so the reshow-
        until-stable machinery and the dismissal paths (Escape, module
        change, new lookup) cover it too.

        `content` arrives whole (header and body together), so the cap wraps
        all of it: a long verse or gloss scrolls with its own caption rather
        than being unopenable."""
        pop = self._ensure_peek_popover(anchor_widget)
        # A dictionary fetch already in flight can't replace this peek's
        # content when it returns.
        tasks.cancel(f'peek:{id(self._pane)}')
        avail = self._peek_room(anchor_widget, rect, pop)
        pop.set_pointing_to(rect)
        pop.set_child(self._peek_scroller(content, avail, chrome=40))
        # Invisible until it has survived the post-click relayout churn —
        # the same show-when-stable dance as the dictionary peek.
        self._dict_retries = 0
        self._dict_open_at = GLib.get_monotonic_time()
        self._dict_user_closed = False
        pop.set_opacity(0.0)
        pop.popup()
        self._dict_arm_reveal(pop)

    def dismiss_lexicon_peek(self):
        """Dismiss the shared peek only when it's the lexicon panel's verse
        peek (anchored on the def view) — clicks inside the lexicon must
        not reach across and close a reading-view dict/footnote peek."""
        pop = self.pop
        if (pop is not None and pop.get_visible()
                and pop.get_parent() is self._lex_panel.def_view):
            self._dict_user_closed = True
            pop.popdown()

    def _verse_at_offset(self, offset):
        """The verse number a buffer offset falls in, or 0.

        The genealogy table disambiguates on the verse — one name covers many
        people, and "this Jacob" means the one this verse is about. The
        `vnum_` tags are already on the text; the right-click menu reads them
        the same way."""
        it = self._buffer.get_iter_at_offset(offset)
        for tag in it.get_tags():
            name = tag.get_property('name') or ''
            if name.startswith('vnum_'):
                try:
                    return int(name.split('_')[1])
                except (ValueError, IndexError):
                    return 0
        return 0

    def show_dict_popup(self, word, word_offset):
        # TextView entry point: compute the word's rectangle in the view's
        # widget coords, then hand off to the shared peek anchored on the view.
        self._peek_verse = self._verse_at_offset(word_offset)
        start = self._buffer.get_iter_at_offset(word_offset)
        end = start.copy()
        if not end.ends_word():
            end.forward_word_end()
        r1 = self._view.get_iter_location(start)
        r2 = self._view.get_iter_location(end)
        wx1, wy1 = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r1.x, r1.y)
        wx2, _wy = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r2.x, r2.y)
        rect = Gdk.Rectangle()
        rect.x = wx1
        rect.y = wy1
        rect.width = max(1, wx2 - wx1) if r2.y == r1.y else max(1, r1.width)
        rect.height = r1.height
        self.show_dict_popup_at(word, self._view, rect,
                                strongs=self._strongs_at_offset(word_offset))

    def _strongs_at_offset(self, offset):
        """The Strong's numbers the text tags this word with, or ()."""
        it = self._buffer.get_iter_at_offset(offset)
        return tuple(name[5:] for tag in it.get_tags()
                     if (name := tag.get_property('name') or '')
                     .startswith('strg:'))

    def _ensure_peek_popover(self, anchor_widget):
        """The shared non-autohide peek popover — dictionary look-ups and
        footnote markers use the same reused instance, so the dismissal
        paths (click in view, Esc, module change) cover both. Created once
        per pane with the self-heal closed-handler; re-parented to whichever
        widget anchors the current peek."""
        # Guard the self-heal (below) against our own teardown/rebuild: True
        # while we intentionally close or replace the popover.
        self._dict_user_closed = True
        # Whatever shows next isn't the hover gloss (the gloss path re-sets
        # this after the show) — so the grace machinery can't dismiss a
        # click-opened peek.
        self._hover_gloss_range = None
        pop = self.pop
        if pop is not None:
            pop.set_can_focus(False)
        if pop is None:
            pop = Gtk.Popover()
            pop.set_has_arrow(True)
            pop.set_autohide(False)
            pop.set_can_focus(False)
            # Clicking a word re-renders the other pane (cross-pane verse
            # sync); that relayout cascade unmaps a freshly-shown popover no
            # matter where it's parented — a Gtk.Popover can't survive a
            # concurrent relayout. So self-heal: if it's torn down within the
            # settle window and the user didn't dismiss it, re-show until the
            # layout goes quiet (the stable state the popover lives in).
            def _on_closed(p):
                # Cancel a pending reveal — the show was interrupted, so it
                # wasn't stable; the next reshow re-arms it. An in-flight
                # fade is stopped too, or its remaining frames would fight
                # the reshow's opacity-0.
                if self._dict_reveal_timer:
                    GLib.source_remove(self._dict_reveal_timer)
                    self._dict_reveal_timer = 0
                fade = self._peek_fade
                if fade is not None:
                    fade.pause()
                    self._peek_fade = None
                if (not self._dict_user_closed
                        and self.pop is p
                        and self._dict_retries < 12
                        and GLib.get_monotonic_time() - self._dict_open_at
                        < 1_200_000):
                    self._dict_retries += 1
                    GLib.timeout_add(60, self._dict_reshow, p)
            pop.connect('closed', _on_closed)
            self.pop = pop
        else:
            pop.popdown()
        # Parent to the anchor widget so the arrow anchors on the word in that
        # widget's own coordinate space (parenting elsewhere mis-anchors it).
        # Re-parent when the lookup comes from a different widget (e.g. the
        # reading view vs. a commentary card label).
        if pop.get_parent() is not anchor_widget:
            if pop.get_parent() is not None:
                pop.unparent()
            pop.set_parent(anchor_widget)
        # A header still sliding would carry the page, and the peek with
        # it, off the word: let it land first.
        self._pane._chrome.finish()
        self._scroll_at = self._view.get_vadjustment().get_value()
        return pop

    def show_footnote_peek(self, key, it):
        """Show a footnote's body in the shared peek popover, anchored at
        the clicked marker letter. `key` is '{verse}:{n}' from the fnote:
        tag. Content is already in memory (no fetch), and the click doesn't
        trigger a cross-pane re-render, so unlike the dictionary peek this
        shows immediately — no stability wait, just the shared fade-in —
        and the self-heal machinery stays armed anyway in case some other
        relayout lands on it."""
        try:
            verse_s, n = key.split(':', 1)
            verse = int(verse_s)
        except ValueError:
            return
        entry = self._chapter_footnotes.get((verse, n))
        if not entry:
            return
        ftype, body, letter = entry
        r = self._view.get_iter_location(it)
        wx, wy = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r.x, r.y)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = (
            wx, wy, max(1, r.width), r.height)

        pop = self._ensure_peek_popover(self._view)
        # A dictionary fetch already in flight can't replace this note's
        # content when it returns.
        tasks.cancel(f'peek:{id(self._pane)}')
        # Open on whichever side of the marker has more room, and cap the body
        # to what fits there. A translator's note is one line; a commentator's
        # is an essay (Straubinger writes 2,377 characters on Psalm 51:13), and
        # an uncapped peek that tall is unopenable — see _peek_room. That is
        # why the failure looked arbitrary: a short note two lines below the
        # unopenable one opened first time.
        avail = self._peek_room(self._view, rect, pop)
        pop.set_pointing_to(rect)

        dark = Adw.StyleManager.get_default().get_dark()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        content.set_size_request(280, -1)
        content.add_css_class('peek-reading-box')
        if verse == 0:
            cap_text = _('Footnote ({letter})').format(letter=letter)
        else:
            cap_text = (_('Cross-references ({letter}) · verse {v}')
                        if ftype == 'crossReference'
                        else _('Footnote ({letter}) · verse {v}')).format(letter=letter, v=verse)
        cap = Gtk.Label(label=cap_text, xalign=0)
        cap.add_css_class('caption')
        cap.add_css_class('dim-label')
        content.append(cap)
        lbl = Gtk.Label(xalign=0, wrap=True)
        lbl.add_css_class('fnote-body')
        lbl.add_css_class('peek-reading')
        lbl.add_css_class('peek-note')
        lbl.set_max_width_chars(40)
        try:
            lbl.set_markup(scale_scripts(
                _html_to_markup(body, dark),
                styles.script_scale(self._pane._font_size, styles.HOUSE_SERIF)))
        except Exception:
            _log.exception('footnote not set as markup')
            lbl.set_text(re.sub(r'<[^>]+>', '', body))
        # The caption stays put and only the note scrolls, so a long note
        # keeps the letter and verse it belongs to in view.
        content.append(self._peek_scroller(lbl, avail))
        for m in ('top', 'bottom', 'start', 'end'):
            getattr(content, f'set_margin_{m}')(14)
        pop.set_child(content)
        # The peek is a transient panel the reader opened deliberately, and
        # its body never takes focus — announce it, or the note is silent.
        a11y.set_role(content, Gtk.AccessibleRole.NOTE)
        set_accessible_label(content, cap_text)
        a11y.labelled_by(lbl, cap)
        a11y.announce(self._view, f'{cap_text}. {lbl.get_text()}')

        self._dict_retries = 0
        self._dict_open_at = GLib.get_monotonic_time()
        self._dict_user_closed = False
        pop.set_opacity(0.0)
        pop.popup()
        self._peek_fade_in(pop)

    def show_harmony_peek(self, sids, bx, by):
        """The Gospel harmony's parallels for the sections whose sign was
        clicked (two can begin on one line), in the shared peek: each other
        Gospel's passage in the accent (it opens in the other pane), and one
        clay line that opens the harmony page at the first section."""
        import harmony
        sections = [s for s in map(harmony.section, sids) if s is not None]
        if not sections:
            return
        wx, wy = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, int(bx), int(by))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = wx - 6, wy - 10, 12, 20
        pop = self._ensure_peek_popover(self._view)
        tasks.cancel(f'peek:{id(self._pane)}')
        avail = self._peek_room(self._view, rect, pop)
        pop.set_pointing_to(rect)

        here = harmony.gospel_of(self._book)
        root = self._view.get_root()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        content.set_size_request(280, -1)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        captions = []
        for section in sections:
            sid = section['id']
            cap_text = _('§ {n} · Same event').format(n=sid)
            captions.append(f"{cap_text}. {section['heading']}")
            cap = Gtk.Label(label=cap_text, xalign=0)
            cap.add_css_class('caption')
            cap.add_css_class('dim-label')
            if len(captions) > 1:
                cap.set_margin_top(10)      # a second section, set apart
            body.append(cap)
            title = Gtk.Label(label=curl_quotes(section['heading']), xalign=0,
                              wrap=True)
            title.set_max_width_chars(40)
            title.add_css_class('peek-harmony-title')
            body.append(title)
            for code, spans in harmony.gospel_spans(sid).items():
                if harmony.GOSPELS.index(code) == here:
                    continue
                for span in spans:
                    btn = Gtk.Button(label=harmony.ref_text(span))
                    btn.add_css_class('flat')
                    btn.add_css_class('peek-harmony-ref')
                    btn.set_halign(Gtk.Align.START)
                    btn.set_tooltip_text(_('Open it beside'))
                    c, v = span['start']

                    def go(_b, b=harmony.BOOK[code], c=c, v=v):
                        pop.popdown()
                        opener = getattr(root, '_open_beside', None)
                        if opener is not None:
                            opener(self._pane, b, c, v)
                    btn.connect('clicked', go)
                    body.append(btn)
        content.append(self._peek_scroller(body, avail, chrome=70))
        door = Gtk.Button(label=_('Open in The Harmony of the Gospels'))
        door.add_css_class('flat')
        door.add_css_class('peek-harmony-door')
        door.set_halign(Gtk.Align.START)

        def open_page(_b, sid=sections[0]['id']):
            pop.popdown()
            opener = getattr(root, '_on_open_harmony', None)
            if opener is not None:
                opener(self._pane, sid)
        door.connect('clicked', open_page)
        content.append(door)
        for m in ('top', 'bottom', 'start', 'end'):
            getattr(content, f'set_margin_{m}')(14)
        pop.set_child(content)
        a11y.set_role(content, Gtk.AccessibleRole.NOTE)
        set_accessible_label(content, captions[0])
        a11y.announce(self._view, ' '.join(captions))
        self._dict_retries = 0
        self._dict_open_at = GLib.get_monotonic_time()
        self._dict_user_closed = False
        pop.set_opacity(0.0)
        pop.popup()
        self._peek_fade_in(pop)

    def show_note_peek(self, verse, it):
        """The reader's note on `verse`, in the shared peek, anchored at the
        marked verse number. Same popover, placement and fade as a footnote;
        the Edit button opens the note editor the verse menu opens."""
        import annotations
        annos = annotations.get_annotations(
            self._module, self._book, self._chapter) or {}
        anno = annos.get(str(verse)) or {}
        note = (anno.get('note') or '').strip()
        if not note:
            return
        tags = [str(t) for t in (anno.get('tags') or []) if t]
        r = self._view.get_iter_location(it)
        wx, wy = self._view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, r.x, r.y)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = (
            wx, wy, max(1, r.width), r.height)

        pop = self._ensure_peek_popover(self._view)
        tasks.cancel(f'peek:{id(self._pane)}')
        avail = self._peek_room(self._view, rect, pop)
        pop.set_pointing_to(rect)

        def edit():
            import annotation_dialogs
            pop.popdown()
            annotation_dialogs._show_note_window(self._pane, verse, note, tags)

        content = note_peek_content(
            verse, note, tags, edit,
            scroll=lambda w: self._peek_scroller(
                w, avail, chrome=NOTE_PEEK_CHROME))
        pop.set_child(content)
        # Its body never takes focus — announce it, as a footnote is.
        a11y.announce(self._view, f'{content.get_first_child().get_text()}. '
                                  f'{note}')
        self._dict_retries = 0
        self._dict_open_at = GLib.get_monotonic_time()
        self._dict_user_closed = False
        pop.set_opacity(0.0)
        pop.popup()
        self._peek_fade_in(pop)

    def show_dict_popup_at(self, word, anchor_widget, rect, strongs=()):
        # A lightweight "Look Up" peek anchored at the double-clicked word,
        # not a detached window centred on the screen. Deep study still goes
        # through the Strong's lexicon panel. `anchor_widget`/`rect` say where
        # to point the arrow (the reading view, or a card label).
        #
        # The popover is *non-autohide* and reused per pane: an autohide
        # popover grabs the pointer the instant it's shown, so the very
        # double-click that opened it would read as a click-outside and dismiss
        # it. We dismiss it ourselves instead — on any click in the view
        # (_on_dict_click), a new lookup, or a module change.

        root = anchor_widget.get_root()
        if root is None or not anchor_widget.get_mapped():
            return
        pop = self._ensure_peek_popover(anchor_widget)
        # "David's" is asked for, and titled, as David.
        name = re.sub("['’]s?$", '', word, flags=re.I) or word

        # Open the peek on whichever side of the word has more room, and cap
        # the definition height so the whole popover *fits* on that side. If it
        # doesn't fit, GTK flips it to the other side but strands the arrow on
        # the original edge (pointing away from the word) — capping avoids the
        # flip entirely. Room is measured in the window, where the popover
        # actually lives (it can extend up over the toolbar).
        ok, pt = anchor_widget.compute_point(
            root, Graphene.Point().init(float(rect.x), float(rect.y)))
        word_y = pt.y if ok else rect.y
        win_h = root.get_height()
        room_above = word_y
        room_below = win_h - (word_y + rect.height)
        if room_above > room_below:
            pop.set_position(Gtk.PositionType.TOP)
            avail = room_above
        else:
            pop.set_position(Gtk.PositionType.BOTTOM)
            avail = room_below
        # ~165px is the title + tabs + popover chrome above the scrolled body,
        # and the door to the pane below it.
        self._dict_max_body = int(max(140, min(270, avail - 165)))
        pop.set_pointing_to(rect)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        width = dictionary_view.glance_width(self._pane.get_root())
        body.set_size_request(width, -1)
        pop.set_child(body)
        spinner = Gtk.Spinner()
        spinner.start()
        spinner.set_margin_top(28)
        spinner.set_margin_bottom(28)
        spinner.set_halign(Gtk.Align.CENTER)
        body.append(spinner)
        # Arm the self-heal, then show *invisibly*: the relayout cascade may
        # unmap the popover a few times before the layout settles. Opacity 0
        # until it has stayed up briefly (see _dict_arm_reveal) hides that
        # churn — the user only ever sees the final, stable peek. (Shown with a
        # spinner first so the wrapped TextView can measure its natural height
        # once mapped; building before showing collapses it to a sliver.)
        self._dict_retries = 0
        self._dict_open_at = GLib.get_monotonic_time()
        self._dict_user_closed = False
        pop.set_opacity(0.0)
        pop.popup()
        self._dict_arm_reveal(pop)

        def _clear():
            clear_children(body)

        def _status(icon, title, desc):
            # Hand-built (not Adw.StatusPage): StatusPage is vexpand and
            # collapses in a small popover, leaving the disclaimer invisible.
            # A plain box reports a real natural height the popover sizes to.
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            box.set_margin_top(22)
            box.set_margin_bottom(22)
            box.set_margin_start(24)
            box.set_margin_end(24)
            box.set_valign(Gtk.Align.CENTER)
            img = Gtk.Image.new_from_icon_name(icon)
            img.set_pixel_size(36)
            img.add_css_class('dim-label')
            box.append(img)
            t = Gtk.Label(label=title)
            t.add_css_class('title-4')
            t.set_wrap(True)
            t.set_justify(Gtk.Justification.CENTER)
            box.append(t)
            d = Gtk.Label(label=desc)
            d.add_css_class('dim-label')
            d.set_wrap(True)
            d.set_justify(Gtk.Justification.CENTER)
            d.set_max_width_chars(34)
            box.append(d)
            body.append(box)

        def _glance(articles, source=''):
            return dictionary_view.glance(
                articles, name, width, self._dict_max_body,
                source=source,
                on_ref=self._open_ref, on_open=self._open_article,
                verse_module=self._quoted_bible)

        def _build_source_tabs(results):
            # Underline tabs matching the module picker, not a chunky
            # StackSwitcher.
            tabs = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            tabs.add_css_class('module-tabs')
            tabs.set_margin_start(10)
            tabs.set_margin_top(2)
            tabs.set_margin_bottom(7)
            # Sideways, so that many dictionaries do not widen the peek.
            row = Gtk.ScrolledWindow(child=tabs)
            row.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
            stack = Gtk.Stack()
            stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            stack.set_transition_duration(motion.DURATION_SHORT)
            # One height, the tallest article's: a peek that changes size
            # when a tab is pressed closes under the press.
            stack.set_vhomogeneous(True)
            btns: dict = {}

            def _on_tab(btn, mn):
                if not btn.get_active():
                    if stack.get_visible_child_name() == mn:
                        btn.set_active(True)   # enforce exactly-one
                    return
                # Switch first, then clear the others — deactivating a sibling
                # re-enters this handler, and it must see the new selection so
                # it doesn't snap itself back on.
                stack.set_visible_child_name(mn)
                for k, b in btns.items():
                    if k != mn and b.get_active():
                        b.set_active(False)

            # Already ranked by `fetch` — re-sorting here by description
            # is what put Webster's 1913 in front of Wikcionario.
            ordered = results
            for mn, md, articles in ordered:
                stack.add_named(_glance(articles), mn)
                btn = Gtk.ToggleButton(label=_short_dict_title(mn, md))
                btns[mn] = btn
                btn.connect('toggled', _on_tab, mn)
                # A press, and not the tab that opens by itself.
                btn.connect('clicked', lambda _b, mn=mn: settings.put(
                    'dictionary_last', mn))
                tabs.append(btn)
            first = ordered[0][0]
            btns[first].set_active(True)
            stack.set_visible_child_name(first)
            body.append(row)
            body.append(stack)

        def _lineage_fragment():
            """The compact 'who were their parents and children' answer, for a
            word the curated genealogy table knows.

            Text, not a drawing. The peek is a 260-360px popover with its body
            capped between 140 and 320px; a chart does not fit there, and
            anything that changes the popover's natural height can bring back
            the arrow-flip the cap exists to prevent. So the fragment's own
            measured height is taken OFF the dictionary body's cap below,
            leaving the whole peek exactly as tall as it was."""
            frag = genealogy_bridge.fragment_for(
                name, self._book, self._chapter,
                self._peek_verse or 0)
            if frag is None:
                return None
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.add_css_class('peek-lineage')
            box.set_margin_start(18)
            box.set_margin_end(18)
            box.set_margin_top(2)
            box.set_margin_bottom(8)

            def _row(label, people):
                r = Gtk.Label(xalign=0)
                r.add_css_class('peek-lineage-row')
                r.add_css_class('dim-label')
                names = ', '.join(GLib.markup_escape_text(n)
                                  for _pid, n, _ref in people)
                r.set_markup('<b>%s</b>  %s'
                             % (GLib.markup_escape_text(label), names))
                r.set_wrap(True)
                r.set_max_width_chars(36)
                box.append(r)

            for row in frag['rows']:
                _row(row['label'], row['people'])
            if frag['note']:
                nl = Gtk.Label(label=frag['note'], xalign=0)
                nl.add_css_class('peek-lineage-note')
                nl.set_wrap(True)
                nl.set_max_width_chars(36)
                box.append(nl)
            if frag['ambiguous']:
                # Never silently pick a Zechariah: say that the name covers
                # more than one person and let the reader open the chart.
                amb = Gtk.Label(xalign=0)
                amb.add_css_class('peek-lineage-note')
                amb.set_wrap(True)
                amb.set_markup(GLib.markup_escape_text(
                    ngettext('%d other person carries this name',
                             '%d other people carry this name',
                             len(frag['ambiguous'])) % len(frag['ambiguous'])))
                box.append(amb)
            if frag['chart'] and self._on_open_lineage:
                link = Gtk.Button(label=_('See the whole line'))
                link.add_css_class('flat')
                link.add_css_class('peek-lineage-link')
                link.set_halign(Gtk.Align.START)
                link.connect('clicked', lambda *_a: self._on_open_lineage(
                    self._pane, self._book, self._chapter,
                    self._peek_verse or 1, frag['chart']))
                box.append(link)
            return box

        def populate(results):
            _clear()
            frag = _lineage_fragment()
            if results or frag is not None:
                body.append(dictionary_view.glance_title(name))
            if frag is not None:
                body.append(frag)
                # Re-measure, do not assume: the ~130px chrome constant was
                # measured for title + tabs and knows nothing about this box.
                _min, nat = frag.measure(Gtk.Orientation.VERTICAL, -1)[:2]
                self._dict_max_body = max(
                    100, self._dict_max_body - max(nat, _min))
            if not results:
                # Names what was actually searched rather than describing what
                # dictionaries hold. The old line taught that they "index
                # proper nouns and key terms" and offered “covenant,”
                # “Abraham,” “atonement” — true of Easton's, false of the
                # general dictionary the Spanish reader has (Wikcionario
                # answers ordinary vocabulary), and the English examples were
                # the wrong words to try in any case.
                _status('scriptura-system-search-symbolic',
                        _('No entry for “%s”') % name,
                        (_('Searched %s. Another dictionary may carry it — '
                           'the Module Manager lists more.')
                         % ', '.join(searched)) if searched else
                        _('Another dictionary may carry it — the Module '
                          'Manager lists more.'))
            else:
                if len(results) == 1:
                    mn, md, articles = results[0]
                    body.append(_glance(articles, _short_dict_title(mn, md)))
                else:
                    _build_source_tabs(results)
                # Tab steps in from the page (step_in), Escape back out.
                pop.set_can_focus(True)

        def show_no_dicts():
            _clear()
            frag = _lineage_fragment()
            if frag is not None:
                # The table answers even with no dictionary installed, which is
                # the common case in a language whose only dictionary is a
                # general one.
                body.append(dictionary_view.glance_title(name))
                body.append(frag)
                return
            _status('scriptura-accessories-dictionary-symbolic',
                    _('No dictionaries installed'),
                    # Named two English dictionaries by name, which is the
                    # wrong advice for a reader who reads in Spanish.
                    _('Add one from the Module Manager, then double-click '
                      'the word again.'))

        # Filled by `fetch` so the empty state can name what it looked in.
        searched: list = []
        # Asked here, on the UI thread: it reads the shared SWORD manager,
        # which the worker below must not touch unlocked.
        where = self._link_ref()

        def fetch(_task):
            dicts = dictionary_lookup.installed_dict_modules()
            if not dicts:
                return None
            searched[:] = [_short_dict_title(mn, md) for mn, md in dicts]
            return self.dict_results(word, dicts, strongs=strongs,
                                     where=where)

        # Latest-wins on the shared peek key: a newer lookup, footnote, or
        # anchored peek supersedes this fetch, so a late return can't
        # overwrite the popover's current content. A raised lookup lands as
        # "no entry" instead of stranding the spinner (details in the log).
        tasks.submit(f'peek:{id(self._pane)}', fetch,
                     lambda results: (show_no_dicts() if results is None
                                      else populate(results)),
                     on_error=lambda _exc: populate([]))
        return GLib.SOURCE_REMOVE

    def _link_ref(self):
        """(book, chapter, verse) of the peeked word in app-space numbering,
        which is what the word links are keyed on, or None."""
        if not self._peek_verse:
            return None
        return (self._book, self._chapter, sword_bridge.map_verse_to_app(
            self._module, self._book, self._chapter, self._peek_verse))

    # ── From the peek to a pane ──────────────────────────────────────────

    def _open_article(self, module, heading):
        self.dismiss()
        if self._pane._on_open_dictionary:
            self._pane._on_open_dictionary(self._pane, module, heading)

    def _open_ref(self, book, chapter, verse):
        """A verse an article cites, in the other pane: the page the word
        was pressed on stays where it is."""
        root = self._pane.get_root()
        self.dismiss()
        opener = getattr(root, '_open_beside', None)
        if opener is not None:
            opener(self._pane, book, chapter, verse)

    def _quoted_bible(self):
        """The Bible an article's references are quoted from on hover."""
        import pane_content
        return (self._module if content.is_text_bible(self._module)
                else pane_content.reading_module(self._pane))

    def step_in(self):
        """Tab from the page into an open dictionary peek: to its first tab,
        or its article. False when there is none to step into."""
        pop = self.pop
        return bool(pop is not None and pop.get_visible()
                    and pop.get_can_focus()
                    and pop.child_focus(Gtk.DirectionType.TAB_FORWARD))

    def dict_results(self, word, dicts, strongs=(), where=None):
        """[(module, description, articles)]: every dictionary that answers
        `word`, in the order the tabs open.

        A dictionary in a language the reader does not read is offered only
        when none in their own has the word. "Their own" is the open Bible's
        language, then the interface's, as on the cross-reference bar. Then
        three things decide the order:

          * an exact hit beats a de-inflected one. The de-inflection is
            English, so it strips the `s` from Spanish `pues` and finds
            Webster's `Pue` — "to make a low whistling sound; to chirp, as
            birds" — a confident answer to a question nobody asked.
          * the dictionary whose tab the reader last chose.
          * then the reading module's own language. A reader in a Spanish
            Bible should not have to click past French to reach Spanish.

        Through content, and normalised: `sword_bridge.module_language`
        answers '' for every eBible translation, so a reader on the Nueva
        Biblia Viva — the Spanish reading tier's own Bible — had no language
        to match and got the tabs alphabetically, English first. The codes
        are normalised because eBible spells the language 'spa' where SWORD
        spells it 'es'.

        **It lives out here, and not in the closure that calls it, because
        the closure could not see the `content` module at all.** Its enclosing
        method once bound a local `content` (the popover's box, now `body`),
        so `content.language_code` resolved to a `Gtk.Box` and every
        double-click raised `AttributeError` inside the task worker — which
        the peek reports as "no entry", so the dictionary looked empty rather
        than broken. At method scope there is nothing to shadow it, and the
        sort is reachable by a test that needs no display.
        """
        langs = [lang for lang in (content.language_code(self._module),
                                   content.normalise_language(
                                       current_language())) if lang]
        last = settings.get('dictionary_last')
        place = where[:2] if where else None
        results = []
        for mod_name, mod_desc in dicts:
            # A verse-aware link names the article this very word is about,
            # which no spelling can: it goes first, and counts as exact.
            # `where` is app-space, worked out on the UI thread.
            found = (dictionary_articles.linked(mod_name, where, strongs, word)
                     if where else None)
            found = found or dictionary_articles.find(mod_name, word, place)
            if found:
                lang = content.language_code(mod_name)
                results.append((
                    (not found.exact, mod_name != last,
                     langs.index(lang) if lang in langs else len(langs),
                     mod_desc.lower()),
                    lang in langs, (mod_name, mod_desc, found.articles)))
        if any(own for _rank, own, _result in results):
            results = [r for r in results if r[1]]
        results.sort(key=lambda r: r[0])
        return [result for _rank, _own, result in results]


#: What the note peek spends round its body: the footnote peek's 86 (caption,
#: margins, arrow) plus a tags line and the Edit button with their spacing.
#: Budgeted as a footnote, a long note asked for more height than it had,
#: and a peek too tall to place is not shown at all.
NOTE_PEEK_CHROME = 150


def note_peek_content(verse, note, tags, on_edit, scroll=None):
    """The note peek's body: a caption, the note, its tags, and Edit.

    Built apart from the popover so it can be checked without one. The note
    is plain text — a mark's note has no notation — set like a footnote's
    body, and only it scrolls, so the caption stays in view.
    """
    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    content.set_size_request(280, -1)
    content.add_css_class('peek-reading-box')
    cap_text = _('Your note · verse {v}').format(v=verse)
    cap = Gtk.Label(label=cap_text, xalign=0)
    cap.add_css_class('caption')
    cap.add_css_class('dim-label')
    content.append(cap)
    body = Gtk.Label(label=note, xalign=0, wrap=True)
    body.add_css_class('fnote-body')
    body.add_css_class('peek-reading')
    body.add_css_class('peek-note')
    body.set_max_width_chars(40)
    body.set_selectable(False)
    content.append(scroll(body) if scroll else body)
    if tags:
        tag_lbl = Gtk.Label(label='  '.join(f'#{t}' for t in tags), xalign=0,
                            wrap=True)
        # Or a long list of tags sets the peek's width, not the note.
        tag_lbl.set_max_width_chars(40)
        tag_lbl.add_css_class('caption')
        tag_lbl.add_css_class('dim-label')
        content.append(tag_lbl)
    edit = Gtk.Button(label=_('Edit note'))
    edit.add_css_class('flat')
    edit.add_css_class('note-peek-edit')
    edit.set_halign(Gtk.Align.START)
    edit.connect('clicked', lambda _b: on_edit())
    content.append(edit)
    for m in ('top', 'bottom', 'start', 'end'):
        getattr(content, f'set_margin_{m}')(14)
    a11y.set_role(content, Gtk.AccessibleRole.NOTE)
    set_accessible_label(content, cap_text)
    a11y.labelled_by(body, cap)
    return content

