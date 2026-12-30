"""Dictionary articles on screen: the text itself, and the page a pane shows.

`ArticleView` sets one word's articles with their references and "See" notes
pressable. The word popover and the cross-reference bar show the opening of
an article in it, the page the whole.

`DictionaryPage` is a dictionary open in a pane: the headings in their own
order with a box to find one, and the article beside them. In a narrow pane
the list and the article take turns.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence

from gi.repository import (
    Adw, Gdk, Gio, GLib, GObject, Gtk, Pango, PangoCairo)

import a11y
import content
import dictionary_articles
import module_positions
import styles
import sword_bridge
import tasks
from a11y import set_accessible_label
from dictionary_articles import LINK_CLOSE, LINK_OPEN, Article, Link
from gtk_utils import clear_children
from i18n import _, book_label, ngettext

_log = logging.getLogger(__name__)

#: How much of an article the popover shows: enough to say who or what it is.
#: The rest is a press away, in the pane. Of the others under the same name,
#: enough to tell them apart.
GLANCE = 320
GLANCE_MORE = 130
GLANCE_ARTICLES = 4
GLANCE_LINES = 7          # and no more, of a list of short lines
#: .dict-article's line-height, in ems of Newsreader.
LEADING = 1.39
#: Below this width the list and the article take turns.
NARROW_SP = 560
TEXT_WIDTH = 640
_SENTENCE_END = re.compile(r'[.!?;](?:[”’"»)\]]*)(?=\s)')

title = dictionary_articles._title


def _cut(text: str, room: int) -> int:
    """Where to stop `text` within `room`: after a sentence, or a word."""
    lines = list(re.finditer(r'\s*\n\s*', text))
    if len(lines) >= GLANCE_LINES and lines[GLANCE_LINES - 1].start() < room:
        return lines[GLANCE_LINES - 1].start()
    if len(text) <= room * 1.15:
        return len(text)
    ends = [m.end() for m in _SENTENCE_END.finditer(text, 0, room)]
    if ends and ends[-1] > room * 0.5:
        return ends[-1]
    return max(text.rfind(' ', 0, room), 1)


class ArticleView(Gtk.TextView):
    """One or more articles, as text whose links can be pressed.

    `on_ref(book, chapter, verse)` opens a verse, `on_entry(module, heading)`
    another article; `verse_module()` names the Bible to quote on hover."""

    __gtype_name__ = 'ScripturaArticleView'

    def __init__(self, on_ref: Callable, on_entry: Callable,
                 verse_module: Callable[[], str | None]):
        super().__init__(editable=False, cursor_visible=False,
                         wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self._on_ref, self._on_entry = on_ref, on_entry
        self._verse_module = verse_module
        self._module = ''
        self._links: list[tuple[int, int, Link]] = []
        self._link_at = -1
        self._quotes: dict[tuple, str] = {}
        #: Whether the text shown is only the opening.
        self.cut = False
        self.add_css_class('definition')
        self.add_css_class('dict-article')
        self.set_left_margin(18)
        self.set_right_margin(18)
        self.set_top_margin(4)
        self.set_bottom_margin(14)
        # Breathe — the app reads generously everywhere else.
        self.set_pixels_below_lines(3)
        self.set_pixels_inside_wrap(3)
        self.set_accepts_tab(False)
        self.set_has_tooltip(True)
        self.connect('query-tooltip', self._on_tooltip)
        buf = self.get_buffer()
        self._link_tag = buf.create_tag('link')
        self._focus_tag = buf.create_tag(
            'link-focus', underline=Pango.Underline.SINGLE)
        self._caption_tag = buf.create_tag(
            'caption', scale=0.86, weight=600, pixels_below_lines=4)
        self._later_tag = buf.create_tag('later', pixels_above_lines=12)
        self._style = Adw.StyleManager.get_default()
        self._style_handlers: list[int] = []
        self.connect('realize', self._on_realize)
        self.connect('unrealize', self._on_unrealize)
        click = Gtk.GestureClick()
        click.connect('released', self._on_click)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect('motion', self._on_motion)
        self.add_controller(motion)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self._on_key)
        self.add_controller(keys)

    # ── the look, which follows the desktop ──────────────────────────────

    def _on_realize(self, _w):
        self._style_handlers = [
            self._style.connect(f'notify::{name}', self._recolour)
            for name in ('accent-color', 'dark')]
        self._recolour()

    def _on_unrealize(self, _w):
        for handler in self._style_handlers:
            self._style.disconnect(handler)
        self._style_handlers = []

    def _recolour(self, *_args):
        self._link_tag.set_property(
            'foreground-rgba',
            self._style.get_accent_color().to_standalone_rgba(
                self._style.get_dark()))

    # ── the text ─────────────────────────────────────────────────────────

    def show_articles(self, articles: Sequence[Article], name: str,
                      glance: bool = False) -> None:
        """Set the articles found for `name`, which the caller prints as the
        title; one under another heading says so."""
        buf = self.get_buffer()
        buf.set_text('')
        self._links, self._link_at, self.cut = [], -1, False
        self._module = articles[0].module if articles else ''
        shown = articles[:GLANCE_ARTICLES] if glance else articles
        for i, article in enumerate(shown):
            caption = self._caption(article, i, len(articles), name)
            if caption:
                self._insert_caption(caption, first=i == 0)
            self._insert(article, 0 if not glance
                         else GLANCE if i == 0 else GLANCE_MORE)
            if i < len(shown) - 1:
                buf.insert(buf.get_end_iter(), '\n')
        if len(shown) < len(articles):
            self.cut = True
            more = len(articles) - len(shown)
            self._insert_caption(ngettext(
                '{n} more article', '{n} more articles', more).format(n=more),
                first=False)
        buf.place_cursor(buf.get_start_iter())

    @staticmethod
    def _caption(a: Article, i: int, n: int, name: str) -> str:
        parts = []
        if a.via:
            parts.append(_('{name}: see {other}').format(
                name=title(a.via), other=title(a.key)))
        elif a.key.casefold() != name.casefold():
            parts.append(title(a.key))
        if n > 1:
            parts.append(_('{n} of {total}').format(n=i + 1, total=n))
        return ' · '.join(parts)

    def _insert_caption(self, text: str, first: bool):
        buf = self.get_buffer()
        if not first:
            buf.insert(buf.get_end_iter(), '\n')
        tags = [self._caption_tag] + ([] if first else [self._later_tag])
        buf.insert_with_tags(buf.get_end_iter(), text, *tags)
        buf.insert(buf.get_end_iter(), '\n')

    def _insert(self, a: Article, room: int):
        from page_markup import _html_to_markup
        from pane_peek import _strip_leading_headword
        html, targets = dictionary_articles.prepare(a)
        html = _strip_leading_headword(html, a.key)
        buf = self.get_buffer()
        base = buf.get_char_count()
        try:
            buf.insert_markup(buf.get_end_iter(), _html_to_markup(
                html, self._style.get_dark()), -1)
        except GLib.Error:
            _log.exception('article %s not set as markup', a.key)
            buf.insert(buf.get_end_iter(), sword_bridge.plain_text(html))
        start = buf.get_iter_at_offset(base)
        text = buf.get_text(start, buf.get_end_iter(), False)
        links, opened, out = [], base, 0
        waiting = iter(targets)
        for m in re.finditer(f'[{LINK_OPEN}{LINK_CLOSE}]', text):
            at = base + m.start() - out
            buf.delete(buf.get_iter_at_offset(at),
                       buf.get_iter_at_offset(at + 1))
            out += 1
            if m.group() == LINK_OPEN:
                opened = at
            else:
                links.append((opened, at, next(waiting)))
        end = buf.get_char_count()
        if room:
            text = buf.get_text(buf.get_iter_at_offset(base),
                                buf.get_end_iter(), False)
            stop = _cut(text, room)
            if stop < len(text.rstrip()):
                self.cut = True
                end = base + stop
                buf.delete(buf.get_iter_at_offset(end), buf.get_end_iter())
                buf.insert(buf.get_end_iter(), ' …')
        for first, last, link in links:
            if last <= end:
                self._links.append((first, last, link))
                buf.apply_tag(self._link_tag, buf.get_iter_at_offset(first),
                              buf.get_iter_at_offset(last))

    # ── links ────────────────────────────────────────────────────────────

    def _link_under(self, x, y) -> tuple[int, int, Link] | None:
        bx, by = self.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(x), int(y))
        over, it = self.get_iter_at_location(bx, by)
        at = it.get_offset() if over else -1
        return next((link for link in self._links
                     if link[0] <= at < link[1]), None)

    def _on_motion(self, _ctrl, x, y):
        self.set_cursor_from_name('pointer' if self._link_under(x, y)
                                  else 'text')

    def _on_click(self, gesture, n_press, x, y):
        found = self._link_under(x, y)
        if n_press == 1 and found and not self.get_buffer().get_has_selection():
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._follow(found[2])

    def _follow(self, link: Link):
        kind, target = link
        if kind == 'ref':
            self._on_ref(*target)
        else:
            self._on_entry(self._module, target)

    def _on_key(self, _ctrl, keyval, _code, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return Gdk.EVENT_PROPAGATE
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            back = (keyval == Gdk.KEY_ISO_Left_Tab
                    or state & Gdk.ModifierType.SHIFT_MASK)
            return self._move_link(-1 if back else 1)
        if (keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
                and self._link_at >= 0):
            self._follow(self._links[self._link_at][2])
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _move_link(self, step):
        """The next link, or on past the last one and out of the article."""
        buf = self.get_buffer()
        buf.remove_tag(self._focus_tag, *buf.get_bounds())
        at = self._link_at + step
        if self._link_at < 0 and step < 0 or not 0 <= at < len(self._links):
            self._link_at = -1
            return Gdk.EVENT_PROPAGATE
        self._link_at = at
        first, last = (buf.get_iter_at_offset(o) for o in self._links[at][:2])
        buf.apply_tag(self._focus_tag, first, last)
        self.scroll_to_iter(first, 0.1, False, 0, 0)
        a11y.announce(self, buf.get_text(first, last, False))
        return Gdk.EVENT_STOP

    def _on_tooltip(self, _w, x, y, keyboard, tooltip):
        found = None if keyboard else self._link_under(x, y)
        if found is None or found[2][0] != 'ref':
            return False
        module, ref = self._verse_module(), found[2][1]
        if not module:
            return False
        said = self._quotes.get((module, ref))
        if said is None:
            # Asked off this thread; the pointer still there asks again.
            tasks.submit(f'article-verse:{id(self)}',
                         lambda _t: _quote(module, *ref),
                         lambda text: self._quoted(module, ref, text),
                         on_error=lambda _e: None)
            return False
        if said:
            tooltip.set_text(said)
        return bool(said)

    def _quoted(self, module, ref, text):
        self._quotes[module, ref] = text
        if self.get_mapped():
            self.trigger_tooltip_query()


def _quote(module: str, book: str, chapter: int, verse: int) -> str:
    want = sword_bridge.map_target_verse(module, book, chapter, verse)
    for number, html in content.load_chapter(module, book, chapter):
        if number == want:
            text = sword_bridge.plain_text(html).strip()
            return f'{book_label(book)} {chapter}:{verse}\n{text}'
    return ''


# ── the page ────────────────────────────────────────────────────────────────

# Bound what GtkSingleSelection + GtkListView see at once: GTK walks every
# added item via get_item() on items_changed, so exposing 114k+ headings
# directly freezes search for seconds (and 1M in Wikcionario for ~20 s).
_SLICE_PAGE = 250
_SLICE_MARGIN = 40


class _HeadingList(GObject.Object, Gio.ListModel):
    """Some of a dictionary's headings, read from its file as the list asks
    for them: Wikcionario has a million."""

    def __init__(self) -> None:
        super().__init__()
        self._table: Sequence[str] = ()
        self.rows: Sequence[int] = ()

    def set(self, table, rows: Sequence[int]):
        before = len(self.rows)
        self._table, self.rows = table, rows
        self.items_changed(0, before, len(rows))

    def do_get_item_type(self):
        return Gtk.StringObject.__gtype__

    def do_get_n_items(self):
        return len(self.rows)

    def do_get_item(self, i):
        if i >= len(self.rows):
            return None
        return Gtk.StringObject.new(self._table[self.rows[i]])


def matches(table, every: Sequence[int], typed: str) -> Sequence[int]:
    """The headings a reader typing `typed` may want: those that open with
    it, then those with a later word that does. In a general dictionary,
    the first kind only."""
    typed = ' '.join(typed.split()).upper()
    if not typed:
        return every
    first, last = table.at(typed), table.at(typed + '\U0010ffff')
    if isinstance(every, range):
        return range(first, last)
    word = re.compile(r'(?<!\w)' + re.escape(typed))
    opens = [i for i in every if first <= i < last]
    return opens + [i for i in every
                    if not first <= i < last and word.search(table[i])]


class DictionaryPage:
    """A dictionary in a pane. `pane` gives it its module and its callbacks."""

    def __init__(self, pane):
        self._pane = pane
        self._module = ''
        self._key = ''
        self._table = None
        self._every: Sequence[int] = ()
        self._back: list[tuple[str, str]] = []
        self._wanted = ''        # a word or heading to open once it loads
        self._settling = False
        self.widget = Adw.BreakpointBin()
        self.widget.set_size_request(260, 200)
        self.widget.add_css_class('dict-page')
        self._split = Adw.NavigationSplitView(
            min_sidebar_width=170, max_sidebar_width=240,
            sidebar_width_fraction=0.3)
        self._split.set_sidebar(Adw.NavigationPage(
            title=_('Headings'), child=self._build_list()))
        self._split.set_content(Adw.NavigationPage(
            title=_('Dictionary article'), child=self._build_article()))
        self.widget.set_child(self._split)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {NARROW_SP}sp'))
        narrow.add_setter(self._split, 'collapsed', True)
        narrow.add_setter(self._list_btn, 'visible', True)
        self.widget.add_breakpoint(narrow)

    # ── building ─────────────────────────────────────────────────────────

    def _build_list(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._entry = Gtk.SearchEntry(placeholder_text=_('Find a heading'))
        set_accessible_label(self._entry, _('Find a heading'))
        self._entry.set_search_delay(120)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(self._entry, f'set_margin_{side}')(8)
        self._entry.connect('search-changed', self._on_typed)
        self._entry.connect('activate', self._on_enter)
        self._entry.connect('stop-search', lambda e: e.set_text(''))
        box.append(self._entry)
        self._model = _HeadingList()
        self._slice = Gtk.SliceListModel(
            model=self._model, offset=0, size=_SLICE_PAGE)
        self._picked = Gtk.SingleSelection(
            model=self._slice, autoselect=False, can_unselect=True)
        self._picked.connect('notify::selected', self._on_picked)
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._on_row_setup)
        factory.connect('bind', self._on_row_bind)
        self._list = Gtk.ListView(model=self._picked, factory=factory,
                                  single_click_activate=False)
        self._list.add_css_class('navigation-sidebar')
        self._list.connect('activate', self._on_row_pressed)
        set_accessible_label(self._list, _('Headings'))
        # A second press on the row that is already chosen: in a narrow pane
        # it is the way back to the article.
        click = Gtk.GestureClick()
        click.connect('released', lambda *_a: self._show_article_side())
        self._list.add_controller(click)
        scroll = Gtk.ScrolledWindow(vexpand=True, child=self._list,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.get_vadjustment().connect('value-changed', self._on_list_scroll)
        self._list_scroll = scroll
        self._none = Gtk.Label(label=_('No heading like that.'), wrap=True,
                               justify=Gtk.Justification.CENTER)
        self._none.add_css_class('dim-label')
        for side in ('top', 'start', 'end'):
            getattr(self._none, f'set_margin_{side}')(18)
        self._none.set_visible(False)
        box.append(self._none)
        box.append(scroll)
        return box

    def _on_row_setup(self, _f, item):
        label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        item.set_child(label)

    def _on_row_bind(self, _f, item):
        text = title(item.get_item().get_string())
        item.get_child().set_label(text)
        item.get_child().set_tooltip_text(text if len(text) > 26 else None)

    def _build_article(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        head = Gtk.Box(spacing=4)
        head.add_css_class('dict-head')
        self._list_btn = Gtk.Button(
            icon_name='scriptura-view-list-bullet-symbolic', valign=Gtk.Align.CENTER,
            visible=False, tooltip_text=_('Headings'))
        set_accessible_label(self._list_btn, _('Headings'))
        self._list_btn.connect(
            'clicked', lambda _b: self._split.set_show_content(False))
        self._back_btn = Gtk.Button(
            icon_name='scriptura-go-previous-symbolic', visible=False,
            valign=Gtk.Align.CENTER, tooltip_text=_('Back to previous article'))
        set_accessible_label(self._back_btn, _('Back to previous article'))
        self._back_btn.connect('clicked', self._on_back)
        for btn in (self._list_btn, self._back_btn):
            btn.add_css_class('flat')
            head.append(btn)
        self._title = Gtk.Label(xalign=0, wrap=True, hexpand=True,
                                wrap_mode=Pango.WrapMode.WORD_CHAR,
                                accessible_role=Gtk.AccessibleRole.HEADING)
        self._title.add_css_class('dict-page-title')
        head.append(self._title)
        self._also = Adw.WrapBox(child_spacing=2, line_spacing=0)
        self._also.add_css_class('dict-also')
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        top.append(head)
        top.append(self._also)
        self._head = Adw.Clamp(maximum_size=TEXT_WIDTH, child=top)
        box.append(self._head)
        self._view = ArticleView(self._open_ref, self._open_entry,
                                 self._verse_module)
        self._view.add_css_class('dict-page-text')
        self._view.set_bottom_margin(40)
        clamp = Adw.ClampScrollable(maximum_size=TEXT_WIDTH, child=self._view)
        self._scroll = Gtk.ScrolledWindow(
            vexpand=True, child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._hint = Gtk.Label(
            label=_('Choose a heading, or type a name to find it.'), wrap=True,
            justify=Gtk.Justification.CENTER, vexpand=True)
        self._hint.add_css_class('dim-label')
        self._stack = Gtk.Stack(vhomogeneous=False)
        self._stack.add_named(self._hint, 'hint')
        self._stack.add_named(self._scroll, 'article')
        box.append(self._stack)
        return box

    # ── opening ──────────────────────────────────────────────────────────

    def place(self) -> str:
        """What the header calls this page: the article showing, or ''."""
        return title(self._key) if self._key else ''

    def key(self) -> str:
        """The heading of the article showing, or ''."""
        return self._key

    def render(self):
        """Show the pane's dictionary, where it was left."""
        module = self._pane.module
        if module != self._module:
            self._module, self._key = module, ''
            self._table, self._every = None, ()
            self._set_rows((), ())
            self._entry.set_text('')
            self._stack.set_visible_child_name('hint')
            self._title.set_label('')
            clear_children(self._also)
            wanted = (self._wanted
                      or module_positions.get_genbook_path(module) or '')
            self._wanted = ''
            tasks.submit(f'dict-list:{id(self)}',
                         lambda _t: _all_headings(module),
                         lambda got: self._listed(module, wanted, *got),
                         on_error=lambda _e: None)
        elif self._wanted and self._table is not None:
            wanted, self._wanted = self._wanted, ''
            self.open(wanted)

    def _listed(self, module, wanted, table, every):
        if module != self._module:
            return
        if table is not None:
            self._table, self._every = table, every
            self._set_rows(table, every)
        # Asked for again while the list was being read.
        wanted, self._wanted = self._wanted or wanted, ''
        if wanted:
            self.open(wanted)

    def open_in(self, module: str, key: str):
        """An article asked for from outside, or in another dictionary."""
        self._wanted = key
        if self._pane.module != module:
            self._pane._apply_module_change(module)
        else:
            self.render()

    def open(self, key: str, keep: bool = True, turn: bool = True):
        """The articles under a heading of this dictionary, or under a word.
        `keep` the one left for the back button; `turn` a narrow pane from
        the list to the article."""
        module = self._module
        place = (self._pane._book, self._pane._chapter)

        def fetch(_task):
            found = dictionary_articles.at_heading(module, key, place)
            if not found:
                word = dictionary_articles.find(module, key, place)
                found = word.articles if word else []
            return found

        tasks.submit(f'dict-article:{id(self)}', fetch,
                     lambda found: self._opened(module, found, keep, turn),
                     on_error=lambda _e: None)

    def _opened(self, module, found, keep, turn):
        if module != self._module or not found:
            return
        key = found[0].via or found[0].key
        if keep and self._key and self._key != key:
            self._back.append((module, self._key))
            del self._back[:-50]
        self._key = key
        self._title.set_label(title(self._key))
        self._view.show_articles(found, self._key)
        self._scroll.get_vadjustment().set_value(0)
        self._stack.set_visible_child_name('article')
        self._back_btn.set_visible(bool(self._back))
        module_positions.remember_genbook_path(module, self._key)
        self._mark_row()
        if turn:
            self._split.set_show_content(True)
        self._pane._place_changed()
        clear_children(self._also)
        tasks.submit(f'dict-also:{id(self)}',
                     lambda _t: also_in(module, key),
                     lambda others: self._show_also(module, key, others),
                     on_error=lambda _e: None)

    def _show_also(self, module, key, others):
        if (module, key) != (self._module, self._key):
            return
        from pane_peek import _short_dict_title
        clear_children(self._also)
        if others:
            lead = Gtk.Label(label=_('Also in'))
            lead.add_css_class('dim-label')
            self._also.append(lead)
        for other, desc, heading in others:
            btn = Gtk.Button(label=_short_dict_title(other, desc))
            btn.add_css_class('flat')
            btn.connect('clicked', self._on_also, other, heading)
            self._also.append(btn)

    def _on_also(self, _btn, module, heading):
        self._back.append((self._module, self._key))
        self._go(module, heading)

    def _go(self, module, key):
        """To another dictionary, the pane turning to it."""
        self._key = ''           # already on the list of places behind
        self.open_in(module, key)

    def _on_back(self, _btn):
        there = content.readable_module_names()
        while self._back:
            module, key = self._back.pop()
            if module in there:
                break
        else:                       # that dictionary has been removed
            self._back_btn.set_visible(False)
            return
        if module == self._module:
            self.open(key, keep=False)
        else:
            self._go(module, key)

    # ── the list ─────────────────────────────────────────────────────────

    def _set_rows(self, table, rows: Sequence[int]):
        """Update the backing rows while keeping the visible slice bounded."""
        self._settling = True
        if self._slice.get_offset() != 0:
            self._slice.set_offset(0)
        if self._slice.get_size() != _SLICE_PAGE:
            self._slice.set_size(_SLICE_PAGE)
        self._model.set(table, rows)
        self._settling = False

    def _grow_slice_tail(self):
        total = len(self._model.rows)
        offset = self._slice.get_offset()
        size = self._slice.get_size()
        if offset + size < total:
            self._slice.set_size(min(total - offset, size + _SLICE_PAGE))

    def _on_list_scroll(self, adj):
        if self._settling or not self._model.rows:
            return
        page = adj.get_page_size()
        upper = adj.get_upper()
        if upper <= page:
            return
        val = adj.get_value()
        if val + page >= upper - 200:
            self._grow_slice_tail()
        elif val <= 10 and self._slice.get_offset() > 0:
            offset = self._slice.get_offset()
            step = min(offset, _SLICE_PAGE)
            self._settling = True
            self._slice.set_offset(offset - step)
            self._slice.set_size(self._slice.get_size() + step)
            self._settling = False
            self._list.scroll_to(step, Gtk.ListScrollFlags.NONE, None)

    def _mark_row(self):
        """Choose the open article in the list, and bring it into view."""
        table = self._table
        if table is None:
            return
        rows = self._model.rows
        at = -1
        spot = table.at(self._key)
        if isinstance(rows, range):
            at = spot - rows.start if spot in rows else -1
        elif spot in rows:
            at = rows.index(spot)
        local = -1
        if at >= 0:
            offset = self._slice.get_offset()
            size = self._slice.get_size()
            if at < offset or at >= offset + size:
                offset = max(0, at - _SLICE_MARGIN)
                self._settling = True
                self._slice.set_offset(offset)
                self._slice.set_size(_SLICE_PAGE)
                self._settling = False
            local = at - offset
        self._settling = True
        self._picked.set_selected(
            local if local >= 0 else Gtk.INVALID_LIST_POSITION)
        self._settling = False
        if local >= 0:
            self._list.scroll_to(local, Gtk.ListScrollFlags.NONE, None)

    def _on_picked(self, *_args):
        item = self._picked.get_selected_item()
        if self._settling or item is None:
            return
        pos = self._picked.get_selected()
        if pos != Gtk.INVALID_LIST_POSITION and pos >= self._slice.get_size() - 8:
            self._grow_slice_tail()
        # The arrow keys choose rows too, and must not leave a narrow list.
        self.open(item.get_string(), turn=False)

    def _on_row_pressed(self, _list, at):
        self._picked.set_selected(at)
        self._show_article_side()

    def _show_article_side(self):
        if self._picked.get_selected_item() is not None:
            self._split.set_show_content(True)

    def _on_typed(self, entry):
        if self._table is None:
            return
        rows = matches(self._table, self._every, entry.get_text())
        self._set_rows(self._table, rows)
        self._none.set_visible(not rows)
        self._mark_row()
        if rows and self._picked.get_selected() == Gtk.INVALID_LIST_POSITION:
            self._list.scroll_to(0, Gtk.ListScrollFlags.NONE, None)

    def _on_enter(self, entry):
        rows = self._model.rows
        if rows and self._table is not None:
            self.open(self._table[rows[0]])
        elif entry.get_text().strip():
            self.open(entry.get_text())

    # ── links ────────────────────────────────────────────────────────────

    def _open_entry(self, _module, key):
        self.open(key)

    def _open_ref(self, book, chapter, verse):
        if self._pane._on_word_study_navigate:
            self._pane._on_word_study_navigate(book, chapter, verse)

    def _verse_module(self):
        import pane_content
        return pane_content.reading_module(self._pane)


def _all_headings(module):
    """(the headings, which of them to list): each name once in a Bible
    dictionary, all of a general one."""
    table = dictionary_articles.headings(module)
    if table is None:
        return None, ()
    if len(table) > dictionary_articles._GENERAL_FROM:
        return table, range(len(table))
    seen, every = '', []
    for i in range(len(table)):
        if table[i] != seen:
            seen = table[i]
            every.append(i)
    return table, every


def also_in(module: str, key: str) -> list[tuple[str, str, str]]:
    """The other dictionaries in this one's language that have the name, and
    the heading each files it under."""
    import dictionary_lookup
    lang = content.language_code(module)
    out = []
    for other, desc in dictionary_lookup.installed_dict_modules():
        if other == module or content.language_code(other) != lang:
            continue
        for name in dictionary_articles.names(key):
            found = dictionary_articles.find(other, name)
            if found and found.exact:
                out.append((other, desc, found.articles[0].via
                            or found.articles[0].key))
                break
    return out


# ── the glance: a popover's share of an article ─────────────────────────────

def glance_width(root) -> int:
    """The one width a dictionary popover has, less where the window is."""
    width = root.get_width() if root is not None else 0
    return 360 if width <= 0 else max(260, min(360, width - 24))


def glance_title(text: str) -> Gtk.Label:
    # Serif title echoing the app's chapter headings, so the peek reads as a
    # Scriptura entry rather than a system tooltip.
    label = Gtk.Label(label=text[:1].upper() + text[1:], xalign=0,
                      ellipsize=Pango.EllipsizeMode.END, max_width_chars=22)
    label.add_css_class('dict-headword')
    for side, px in (('start', 18), ('end', 18), ('top', 10), ('bottom', 2)):
        getattr(label, f'set_margin_{side}')(px)
    return label


def _text_height(view: Gtk.TextView, width: int) -> int:
    """How tall the text stands at this width. The view cannot say before it
    is on screen, and a peek that changes size there gets closed."""
    buf = view.get_buffer()
    layout = view.create_pango_layout(
        buf.get_text(*buf.get_bounds(), False).rstrip())
    face = Pango.FontDescription.from_string('Newsreader, Noto Serif')
    face.set_size(int(styles.glance_pt() * Pango.SCALE))
    layout.set_font_description(face)
    layout.set_width((width - 36) * Pango.SCALE)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    dpi = PangoCairo.context_get_resolution(view.get_pango_context())
    return int(layout.get_line_count()
               * (styles.glance_pt() * dpi / 72 * LEADING + 3)) + 14


def glance(articles: Sequence[Article], name: str, width: int, room: int, *,
           on_ref: Callable, on_open: Callable, verse_module: Callable,
           source: str = '') -> Gtk.Box:
    """The opening of the articles found for `name`, and the way to the rest.
    `on_open(module, heading)` shows an article in a pane."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    if source:
        # Which dictionary, where no tabs say so.
        caption = Gtk.Label(label=source, xalign=0, max_width_chars=30,
                            ellipsize=Pango.EllipsizeMode.END)
        caption.add_css_class('caption')
        caption.add_css_class('dim-label')
        caption.set_margin_start(18)
        caption.set_margin_bottom(4)
        box.append(caption)
    view = ArticleView(on_ref, on_open, verse_module)
    view.set_bottom_margin(6)
    view.show_articles(articles, name, glance=True)
    box.append(Gtk.ScrolledWindow(
        child=view, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
        height_request=min(room, _text_height(view, width))))
    first = articles[0]
    btn = Gtk.Button(label=_('Read the whole article') if view.cut
                     else _('Open in the dictionary'), halign=Gtk.Align.START)
    btn.add_css_class('flat')
    btn.add_css_class('peek-door')
    btn.connect('clicked', lambda _b: on_open(first.module, first.via or first.key))
    box.append(btn)
    return box
