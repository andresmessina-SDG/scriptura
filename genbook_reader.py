"""Generic Books (TreeKey) reader extracted from BiblePane.

SWORD's Generic Books are tree-keyed modules (Augsburg Confession,
Spurgeon's sermons-as-book, Westminster Standards). Unlike Bibles they
have no book/chapter/verse — entries are addressed by TreeKey paths
like '/Article_1' or '/Sermon_42/Section_A'.

This module owns:
  - The three toolbar widgets (prev / next / TOC menubutton + popover).
  - The current entry-path state.
  - The full render pipeline: async fetch on a background thread,
    fallback-to-first-non-empty when the saved entry is stale or empty,
    breadcrumb title, GTK idle_add display, TOC popover lazy-build,
    sibling step navigation, position persistence.

The pane still owns `_is_genbook` because it gates pane-level chrome
(sync / chapter-note / search visibility) and dispatches between
verse-keyed / genbook / devotional render paths. Calls into the reader
are the four entry points: build_toolbar, set_module, update_visibility,
fetch_and_render — plus step / save_position / entry property.
"""

from __future__ import annotations

import html as html_mod
import logging
import re
from typing import TYPE_CHECKING, Callable, NamedTuple

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gdk, Gtk, Adw, GLib, Pango

import book_markup
import menu_rows
import module_labels
import module_positions
import genbooks
import tasks
from book_contents import BookContents
from book_notes import NOTE_MARKER, prepare_notes
from a11y import set_accessible_label
from gtk_utils import clear_text, free_when_closed
from i18n import _, ngettext

if TYPE_CHECKING:
    from pane import BiblePane

_log = logging.getLogger('scriptura.books')

# (path, label, depth) — TreeKey listing tuple from sword_bridge.
Entry = tuple[str, str, int]
HtmlToMarkup = Callable[..., str]


_NON_ALNUM_RE = re.compile(r'[^a-z0-9]')
_TAG_STRIP_RE = re.compile(r'<[^>]+>')
_LEADING_NODE_RE = re.compile(
    r'\s*<(h[1-6]|title|p)\b[^>]*>(.*?)</\1>', re.DOTALL | re.IGNORECASE)
_OPENING_PARA_RE = re.compile(
    r'\s*(?:<div\b[^>]*>\s*)*<p\b([^>]*)>(.*?)</p>', re.DOTALL)
_SUMMARY_ATTR_RE = re.compile(r'\btype="x-summary"')
_OWEN_CHAPTER_RE = re.compile(r'Chapter\s+[IVXLCDM]+', re.IGNORECASE)
_OWEN_MODULES = frozenset({
    'CWPMortification', 'CWPIndwellingSin',
    'CWPTemptation', 'CWPDeathOfDeath',
})
_CLOSING_HEADING_RE = re.compile(r'</(?:h[1-6]|title)\s*>', re.IGNORECASE)


def _strip_restated_title(html: str, leaf: str) -> str:
    """Drop a leading heading (+ paragraphs) that merely restates the entry's
    own title. CCEL books re-open the body with the chapter heading (Calvin:
    ``<h3>CHAPTER 1.</h3><p>THE KNOWLEDGE…</p>`` reconstructs the leaf label);
    with the leaf now shown as the page title that is a duplicate. Strip ONLY
    the leading run of heading/paragraph nodes whose combined text EXACTLY
    reconstructs the leaf, and require the run to begin with a heading — so
    genuine body prose (Didache's Greek, a plain opening paragraph) is never
    touched. Comparison ignores case and non-alphanumerics so the leaf's
    ' - '/punctuation differences from the body don't defeat the match."""
    target = _NON_ALNUM_RE.sub('', leaf.lower())
    if not target:
        return html
    acc, end, pos, saw_heading = '', 0, 0, False
    while True:
        m = _LEADING_NODE_RE.match(html, pos)
        if not m:
            break
        tag = m.group(1).lower()
        if tag[0] == 'h' or tag == 'title':
            saw_heading = True
        cand = acc + _NON_ALNUM_RE.sub(
            '', _TAG_STRIP_RE.sub('', m.group(2)).lower())
        if cand and target.startswith(cand):
            acc, pos, end = cand, m.end(), m.end()
            if acc == target:
                break
        else:
            break
    if saw_heading and end and acc == target:
        return html[end:]
    return html


#: The notes of the heading that became the title stand first in the text.
_TITLE_NOTES_RE = re.compile(r'(?:' + NOTE_MARKER.pattern + ')+', re.DOTALL)
_BODY_LINK = re.compile(r'(?P<ref>' + book_markup.REFERENCE.pattern
                        + r')|(?P<note>' + NOTE_MARKER.pattern + ')', re.DOTALL)

#: Links tagged in one go; few pages have more.
_LINKS_AT_ONCE = 500

_PARA = re.compile(r'<p[^>]*>(.*?)</p>', re.DOTALL | re.IGNORECASE)
#: The synopsis marker paragraph — CCEL's Institutes writes a bare
#: ``<p>Sections.</p>`` (one chapter has the singular) ahead of the précis.
_SYNOPSIS_MARKER = re.compile(r'Sections?\.?', re.IGNORECASE)
#: A paragraph opening with section number one. Tolerates the transcription
#: noise measured in the source: an OCR'd lowercase ell for the digit, and a
#: missing period ("4 Refutation of those who…").
_SECTION_ONE = re.compile(r'[1l]\.?\s')
#: Any numbered précis item, for counting them on the disclosure row.
_SECTION_ITEM = re.compile(r'(?:\d+|l)\.?\s')


def _split_opening_summary(html: str, module: str,
                           entry: str | None) -> tuple[str, str]:
    """Read an explicit printed summary, including the first CWP editions.

    Those editions lost the EPUB's summary role during conversion. Their
    four Owen books have a synopsis as the first paragraph of each chapter;
    use that measured structure only for those modules and chapter entries.
    Other books need an explicit role, never a guess based on prose.
    """
    first = _OPENING_PARA_RE.match(html)
    if first is None:
        return '', html
    explicit = _SUMMARY_ATTR_RE.search(first.group(1))
    owen = module in _OWEN_MODULES
    chapter = (_OWEN_CHAPTER_RE.fullmatch((entry or '').rsplit('/', 1)[-1])
               if owen else None)
    if not explicit and not chapter:
        return '', html
    return '<p>' + first.group(2) + '</p>', html[first.end():]


#: One line of a part's contents: (path, title, sub-entries, printed summary).
Contents = list[tuple[str, str, int, str]]


class Page(NamedTuple):
    """One section, read and ready to show."""
    entries: list[Entry]
    path: str | None
    html: str
    contents: Contents | None = None
    #: The section's name, with the heading it opens on where the name only
    #: counts; that heading is no longer in `html`.
    title: str = ''
    #: The parts it stands in, outermost first.
    parts: tuple[str, ...] = ()
    #: The section after it, and its name.
    following: tuple[str, str] | None = None
    #: {a path as a reference may spell it: the path}
    own: dict[str, str] = {}
    #: Whether some of the book's titles are still to be read.
    untitled: bool = False


class BookPlace(NamedTuple):
    """Where a reader is in a book: the section and the text at its top."""
    module: str
    path: str
    offset: int | None
    line_offset: float | None


def _has_text(html: str) -> bool:
    return bool(_TAG_STRIP_RE.sub('', html).strip())


def _contents_of(module: str, entries: list[Entry], path: str) -> Contents:
    """A part with no text of its own, as its contents page: each direct
    sub-entry with how many entries it holds in turn, and the summary the
    book itself prints at its head (Owen's chapters), if any. Nothing is
    written for a sub-entry that prints none. Reads entries: run off the
    main thread."""
    depth = next((d for p, _l, d in entries if p == path), None)
    if depth is None:
        return []
    prefix = path + '/'
    child_depth = depth + 1
    grandchild_depth = depth + 2
    children: list[str] = []
    child_counts: dict[str, int] = {}
    for p, _label, d in entries:
        if not p.startswith(prefix):
            continue
        if d == child_depth:
            children.append(p)
        elif d == grandchild_depth:
            parent = p.rsplit('/', 1)[0]
            child_counts[parent] = child_counts.get(parent, 0) + 1
    out: Contents = []
    for p in children:
        held = child_counts.get(p, 0)
        summary = ''
        if not held:
            _title, body = book_markup.section_title(
                p, genbooks.load_genbook_entry(module, p))
            body = _strip_restated_title(body, book_markup.leaf_of(p))
            first, _rest = _split_opening_summary(body, module, p)
            summary = ' '.join(html_mod.unescape(
                _TAG_STRIP_RE.sub('', first)).split())
        out.append((p, book_markup.title_of(module, p), held, summary))
    return out


def _split_synopsis(html: str) -> tuple[str, str]:
    """Split a chapter's opening synopsis off its body → ``(synopsis, rest)``.

    Calvin's chapters open with apparatus rather than prose: an argument
    paragraph ("This chapter consists of two parts…"), a ``Sections.``
    marker, then one short numbered paragraph per section — and only then
    the body, which restarts the very same numbering at 1. Both halves are
    ``<p>N. …</p>``, so numbering alone cannot tell them apart; the fence is
    the marker plus the *restart*. The synopsis runs from the front matter
    through the last item, and the marker paragraph itself is dropped since
    the disclosure row names the block.

    Deliberately tolerant in the middle and strict at the edges: empty
    paragraphs are skipped, and an unnumbered or mis-numbered item never ends
    the run because only a genuine restart does. The region also starts after
    any leading heading — in 5 entries the title's footnote cruft defeats
    `_strip_restated_title`, and absorbing their surviving ``<h3>`` would hide
    text that is still on screen.

    Verified across all 106 Institutes entries: 80 carry a marker and every
    one splits with the synopsis averaging shorter paragraphs than its body.
    Modules without the marker (Concord, Didache, the confessions) return
    ``('', html)`` and are untouched."""
    paras = [(m.start(), m.end(), _TAG_STRIP_RE.sub('', m.group(1)).strip())
             for m in _PARA.finditer(html)]
    marker = next((i for i, (_s, _e, t) in enumerate(paras)
                   if _SYNOPSIS_MARKER.fullmatch(t)), None)
    if marker is None:
        return '', html
    run = [p for p in paras[marker + 1:] if p[2]]
    if not run:
        return '', html
    # The first item opens the run whatever its label reads as, so a chapter
    # whose own "1." was OCR'd as "l." still fences on the body's restart.
    end = next((i for i, (_s, _e, t) in enumerate(run[1:], 1)
                if _SECTION_ONE.match(t)), None)
    if end is None:
        return '', html
    heads = [m.end() for m in _CLOSING_HEADING_RE.finditer(html)
             if m.end() <= paras[marker][0]]
    floor = heads[-1] if heads else 0
    front = next(s for s, _e, _t in paras if s >= floor)
    # Two slices, so the marker paragraph between them is left behind.
    synopsis = html[front:paras[marker][0]] + html[run[0][0]:run[end - 1][1]]
    rest = html[:front] + html[run[end][0]:]
    return synopsis, rest


class GenbookReader:
    def __init__(self, pane: BiblePane, html_to_markup: HtmlToMarkup) -> None:
        self._pane = pane
        self._html_to_markup = html_to_markup
        self._entry_path: str | None = None
        self._displayed_entry: str | None = None
        self._displayed_module: str | None = None
        self._notes: dict[str, str] = {}
        #: Counts the pages drawn, so work left over from one stops.
        self._rendered = 0
        self._synopsis_icon = None
        # Widgets are created by build_toolbar() so the caller controls
        # where they sit in the toolbar Box.
        self._prev_btn: Gtk.Button | None = None
        self._next_btn: Gtk.Button | None = None
        self._toc_btn: Gtk.MenuButton | None = None
        self._toc_pop: Gtk.Popover | None = None
        #: The contents, as last built.
        self._contents: BookContents | None = None
        #: The sections of this book as its references may name them.
        self._own: dict[str, str] = {}

    @property
    def entry(self) -> str | None:
        return self._entry_path

    # ── Lifecycle hooks driven by BiblePane ──────────────────────────────

    def build_toolbar(self, toolbar: Gtk.Box) -> None:
        """Create and append prev / next / TOC widgets to the pane toolbar.
        All three start hidden — `update_visibility(True)` reveals them
        when the active module is a Generic Book."""
        self._prev_btn = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        self._prev_btn.add_css_class('flat')
        self._prev_btn.add_css_class('pane-action')
        self._prev_btn.set_tooltip_text(_('Previous entry'))
        set_accessible_label(self._prev_btn, _('Previous entry'))
        self._prev_btn.set_visible(False)
        self._prev_btn.connect('clicked', lambda _b: self.step(-1))
        toolbar.append(self._prev_btn)

        self._next_btn = Gtk.Button(icon_name='scriptura-go-next-symbolic')
        self._next_btn.add_css_class('flat')
        self._next_btn.add_css_class('pane-action')
        self._next_btn.set_tooltip_text(_('Next entry'))
        set_accessible_label(self._next_btn, _('Next entry'))
        self._next_btn.set_visible(False)
        self._next_btn.connect('clicked', lambda _b: self.step(1))
        toolbar.append(self._next_btn)

        self._toc_btn = Gtk.MenuButton(
            icon_name='scriptura-view-list-bullet-symbolic')
        self._toc_btn.add_css_class('flat')
        self._toc_btn.add_css_class('pane-action')
        self._toc_btn.set_tooltip_text(_('Table of contents'))
        set_accessible_label(self._toc_btn, _('Table of contents'))
        self._toc_btn.set_visible(False)
        self._toc_pop = Gtk.Popover()
        self._toc_pop.set_has_arrow(True)
        self._toc_btn.set_popover(self._toc_pop)
        # Filled before it opens, not as it opens: see menu_rows.fill_on_open.
        self._toc_btn.set_create_popup_func(lambda _b: self._build_toc())
        self._toc_pop.connect('show', lambda _p: self._focus_toc_here())
        toolbar.append(self._toc_btn)

    def set_module(self, module: str | None, is_genbook: bool) -> None:
        """Called on initial pane creation and on every module switch.
        Loads the saved entry path from module_positions for genbooks;
        clears it otherwise."""
        # Another module's page has stood here since: what the view shows is
        # no longer a place in this book, and must not be saved as one.
        self._displayed_entry = self._displayed_module = None
        if is_genbook and module:
            self._entry_path = module_positions.get_genbook_path(module)
        else:
            self._entry_path = None

    def update_visibility(self, is_genbook: bool) -> None:
        if self._prev_btn is None:
            return  # build_toolbar() not yet called
        assert self._next_btn is not None and self._toc_btn is not None
        self._prev_btn.set_visible(is_genbook)
        self._next_btn.set_visible(is_genbook)
        self._toc_btn.set_visible(is_genbook)

    def place(self) -> BookPlace | None:
        """Where the reader is in the section on screen, or None while no
        section of this pane's book is there."""
        module, path = self._pane.module, self._entry_path
        if not path or self._displayed_entry != path \
                or self._displayed_module != module:
            return None
        view = self._pane.view
        if not view.get_mapped():
            return BookPlace(module, path, None, None)
        rect = view.get_visible_rect()
        _found, it = view.get_iter_at_location(rect.x, rect.y)
        y = view.get_iter_location(it).y
        return BookPlace(module, path, it.get_offset(),
                         view.get_vadjustment().get_value() - y)

    def save_position(self) -> None:
        """Persist the current entry path into module_positions."""
        if not self._entry_path or not self._pane.module:
            return
        module_positions.remember_genbook_path(*(
            self.place() or BookPlace(self._pane.module, self._entry_path,
                                      None, None)))

    # ── Render pipeline ──────────────────────────────────────────────────

    def fetch_and_render(self) -> None:
        """Render the current Generic Book entry. If no entry is selected
        (cold open) or the saved entry path no longer renders (module
        restructured between sessions), fall back to the first
        non-empty entry."""
        module = self._pane.module
        self._pane._peek.dismiss()
        # Snapshot on the main thread. A worker must never borrow a path
        # selected later, potentially from another book.
        self.save_position()
        requested_path = self._entry_path

        def fetch(_task: tasks.Task) -> Page:
            entries: list[Entry] = genbooks.list_genbook_entries(module)
            paths = [p for p, _label, _depth in entries]
            # A saved path may be stale: the module reinstalled with another
            # shape. A path still listed is the reader's place, whatever it
            # holds, and one that can't be read raises.
            path = requested_path if requested_path in paths else None
            if path:
                html = genbooks.read_genbook_entry(module, path)
            else:
                # The first of the opening entries with real content, or the
                # very first, for its contents or its empty line.
                path, html = (paths[0] if paths else None), ''
                for first in paths[:8]:
                    text = genbooks.load_genbook_entry(module, first)
                    if _has_text(text):
                        path, html = first, text
                        break
            if path is None:
                return Page(entries, None, '')

            title, html = book_markup.opened(module, path, html)
            contents: Contents | None = None
            if not _has_text(html) and self._entry_has_children(entries, path):
                contents = _contents_of(module, entries, path)
            segs = path.split('/')
            parts = ['/'.join(segs[:n]) for n in range(2, len(segs))]
            after = paths.index(path) + 1
            return Page(
                entries, path, book_markup.set_lines(html), contents, title,
                tuple(self._part_name(module, p) for p in parts),
                (paths[after], book_markup.title_of(module, paths[after]))
                if contents is None and after < len(paths) else None,
                book_markup.entry_index(entries) if '<ref' in html else {},
                book_markup.wants_titles(module, entries))

        # A module that raises while read says so, rather than leaving the
        # last book's page standing.
        tasks.submit(
            key=f'genbook:{id(self._pane)}',
            work=fetch,
            apply=lambda page: self._display(page, module),
            on_error=lambda e: self._show_failure(module, e))

    @staticmethod
    def _part_name(module: str, path: str) -> str:
        """A part's title over the page where it fits on a line or two, else
        its bare name."""
        title = book_markup.title_of(module, path)
        return title if len(title) <= 80 else book_markup.leaf_of(path)

    def _show_failure(self, module: str, error: BaseException) -> None:
        pane = self._pane
        if module != pane.module or not pane._is_genbook:
            return
        self._displayed_entry = self._displayed_module = None
        dark = Adw.StyleManager.get_default().get_dark()
        pane._cancel_all_flashes()
        clear_text(pane.view)
        pane._clear_chapter_scoped_tags()
        pane._place_changed()
        fg = pane._paper_ink(dark)['_ink_muted']
        book = module_labels.display_name(module)
        if self._entry_path:
            text = _('Couldn’t read “{section}” in {book}: {error}').format(
                section=book_markup.known_title(module, self._entry_path),
                book=book, error=error)
        else:
            text = _("Couldn't read {module} — {error}").format(
                module=book, error=error)
        pane._buffer.insert_markup(
            pane._buffer.get_end_iter(),
            f'<span foreground="{fg}">{GLib.markup_escape_text(text)}</span>', -1)

    @staticmethod
    def _entry_has_children(entries: list[Entry], path: str | None) -> bool:
        """True if any other entry in `entries` is a descendant of `path`
        (i.e., `path` is a section heading with sub-entries)."""
        if not path:
            return False
        prefix = path + '/'
        return any(p.startswith(prefix) for p, _l, _d in entries)

    def _display(self, page: Page, module: str) -> None:
        pane = self._pane
        if module != pane.module or not pane._is_genbook:
            return
        entries, entry_path, html, contents = page[:4]
        from inks import theme_ink
        self._displayed_entry = self._displayed_module = None
        self._rendered += 1
        dark = Adw.StyleManager.get_default().get_dark()
        inks = theme_ink(dark)
        pane._cancel_all_flashes()
        clear_text(pane.view)
        pane._clear_chapter_scoped_tags()

        self._entry_path = entry_path
        self._own = page.own
        html, self._notes = prepare_notes(html)
        pane._chapter_footnotes = {(0, n): ('', body, n)
                                   for n, body in self._notes.items()}
        self._synopsis_icon = None
        pane._place_changed()
        if entry_path:
            module_positions.remember_genbook_path(module, entry_path)
        self._update_nav_sensitivity(entries)

        if not entries:
            fg = pane._paper_ink(dark)['_ink_muted']
            pane._buffer.insert_markup(
                pane._buffer.get_end_iter(),
                f'<span foreground="{fg}">'
                f'{GLib.markup_escape_text(module_labels.display_name(module))}\n\n'
                + GLib.markup_escape_text(
                    _('This generic book has no readable entries.'))
                + '</span>', -1)
            return

        # Path → a quiet ancestors breadcrumb (eyebrow) + the leaf as the
        # entry title. The old rendering set the WHOLE TreeKey path as one
        # x-large, letter-spaced heading; on deep CCEL trees whose segments
        # are long all-caps sentences (Calvin) that became a shouting 4-line
        # wall — the least-useful text (the full path) carrying the most
        # visual weight. Now the ancestors read as a small dim breadcrumb and
        # the leaf is a modest bold title, so weight follows information value.
        leaf = book_markup.leaf_of(entry_path or '')
        eyebrow_fg = leaf_fg = inks['_ink_muted']
        title_start = pane._buffer.get_end_iter().get_offset()
        if page.parts:
            crumb = ' › '.join(page.parts)
            pane._buffer.insert_markup(
                pane._buffer.get_end_iter(),
                f'<span size="x-small" letter_spacing="200" '
                f'foreground="{eyebrow_fg}">'
                f'{GLib.markup_escape_text(crumb)}</span>\n',
                -1)
            crumb_tag = (pane._buffer.get_tag_table().lookup('gb-breadcrumb')
                         or pane._buffer.create_tag('gb-breadcrumb'))
            pane._buffer.apply_tag(crumb_tag, pane._buffer.get_iter_at_offset(title_start),
                                   pane._buffer.get_end_iter())
        # The leaf label is usually stored all-caps by the module; render it at
        # a modest size with NO letter-spacing — tracking amplifies caps into a
        # wall. This is the page's title.
        pane._buffer.insert_markup(
            pane._buffer.get_end_iter(),
            f'<span size="115%" weight="bold" foreground="{leaf_fg}">'
            f'{GLib.markup_escape_text(page.title or leaf)}</span>',
            -1)
        on_title = _TITLE_NOTES_RE.match(html)
        if on_title is not None:
            self._insert_body(on_title.group(0), dark)
            html = html[on_title.end():]
        pane._buffer.insert(pane._buffer.get_end_iter(), '\n\n')
        # The view-wide justification (FILL when the user enables "Justified")
        # would stretch a wrapped title into ragged word gaps — headings must
        # never justify. Pin the title paragraph to left-aligned via a tag,
        # which overrides the view default. Reused across renders.
        table = pane._buffer.get_tag_table()
        left_tag = table.lookup('gb-title-left')
        if left_tag is None:
            left_tag = pane._buffer.create_tag(
                'gb-title-left', justification=Gtk.Justification.LEFT)
        pane._buffer.apply_tag(
            left_tag,
            pane._buffer.get_iter_at_offset(title_start),
            pane._buffer.get_end_iter())

        if _has_text(html):
            # The leaf now heads the page; drop any leading body heading that
            # merely restates it (Calvin's chapters do this) so the title
            # isn't printed twice.
            html = _strip_restated_title(html, leaf)
            opening, html = _split_opening_summary(html, module, entry_path)
            # Calvin's chapter précis is apparatus, not the text: fold it
            # behind a disclosure so the body starts under the title and the
            # reader meets prose first.
            synopsis, html = _split_synopsis(html)
            try:
                if synopsis:
                    self._insert_synopsis(synopsis, dark)
                if opening:
                    start = pane._buffer.get_end_iter().get_offset()
                    self._insert_body(opening, dark)
                    tag = table.lookup('gb-opening-summary')
                    if tag is None:
                        tag = pane._buffer.create_tag(
                            'gb-opening-summary', scale=0.9,
                            line_height=1.3, pixels_below_lines=4,
                            justification=Gtk.Justification.LEFT)
                    pane._buffer.apply_tag(
                        tag, pane._buffer.get_iter_at_offset(start),
                        pane._buffer.get_end_iter())
                self._insert_body(html, dark)
            except Exception:
                _log.exception('%s %r not set as markup', module, entry_path)
                pane._buffer.insert(
                    pane._buffer.get_end_iter(),
                    re.sub(r'<[^>]+>', '', opening + html))
        else:
            # Distinguish "section heading with sub-entries" from a
            # genuinely-empty leaf so the user knows whether to open
            # the TOC or whether the module just has nothing here.
            fg = pane._paper_ink(dark)['_ink_muted']
            if entry_path and self._entry_has_children(entries, entry_path):
                # A part with no text of its own is its contents page.
                self._insert_contents(contents or [], dark)
            else:
                pane._buffer.insert_markup(
                    pane._buffer.get_end_iter(),
                    f'<span foreground="{fg}">'
                    f'{GLib.markup_escape_text(_("This section is empty."))}'
                    '</span>', -1)
        if page.following is not None:
            self._insert_next(*page.following)

        self._set_paragraph_gaps()
        # Book links and small text need the same paper-aware contrast as
        # Bible links. Raw markup colours alone miss custom paper themes.
        pane._adopt_theme_ink(dark)
        pane._adopt_scripts()
        self._displayed_module, self._displayed_entry = module, entry_path
        if page.untitled:
            self._read_titles(module, entries)
        if pane._search.on_book_render():
            return
        offset = module_positions.get_genbook_offset(module, entry_path)
        buf = pane._buffer
        at = buf.get_iter_at_offset(min(offset, buf.get_char_count()))
        mark = buf.create_mark(None, at, True)
        # Hold the character through incremental line validation, using the
        # same settling and user-input guards as verse-anchor restoration.
        pane._scroll.restore_text_mark(
            mark, module_positions.get_genbook_line_offset(module, entry_path))

    def _read_titles(self, module: str, entries: list[Entry]) -> None:
        """Read the titles of sections whose names say only a number, for the
        contents, which would otherwise list bare numbers."""
        def read(task: tasks.Task) -> None:
            for path, _label, _depth in entries:
                if not task.is_current():
                    return
                book_markup.title_of(module, path)

        def done(_result: object) -> None:
            if self._contents is not None:
                self._contents.refresh_titles()

        # A section that can't be read keeps its bare name.
        tasks.submit(f'genbook-titles:{id(self._pane)}', read, done,
                     on_error=done)

    def _insert_next(self, path: str, title: str) -> None:
        """The next section's name at the foot, to read on without going to
        the buttons above."""
        buf = self._pane._buffer
        table = buf.get_tag_table()
        look = table.lookup('gb-next') or buf.create_tag(
            'gb-next', weight=Pango.Weight.SEMIBOLD, pixels_above_lines=28,
            pixels_below_lines=8, justification=Gtk.Justification.LEFT)
        if not buf.get_end_iter().starts_line():
            buf.insert(buf.get_end_iter(), '\n')
        link = (table.lookup(f'bookref:{path}')
                or buf.create_tag(f'bookref:{path}'))
        buf.insert_with_tags(buf.get_end_iter(),
                             _('Next: {title}').format(title=title), look, link)

    def _insert_link(self, text: str, path: str) -> None:
        """A section's name as a real link widget, so Tab reaches it and a
        screen reader names it; it takes the reading face and ink."""
        pane = self._pane
        anchor = pane._buffer.create_child_anchor(pane._buffer.get_end_iter())
        label = Gtk.Label(label=text, xalign=0, wrap=True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        # The view gives a child its minimum width, so the minimum is the
        # line: a short title whole, a long one wrapping at a measure
        # that still fits a narrow split pane, in Large Text too.
        view, root = pane.view, pane.view.get_root()
        room = (min(view.get_width(), root.get_width() if root else 0)
                - view.get_left_margin() - view.get_right_margin())
        letter = view.get_pango_context().get_metrics(
            None).get_approximate_char_width() / Pango.SCALE
        measure = max(12, min(34, int(room / letter * 0.8))) if room > 0 else 34
        label.set_width_chars(min(len(text), measure))
        label.set_max_width_chars(measure)
        link = Gtk.Button(child=label, accessible_role=Gtk.AccessibleRole.LINK)
        link.add_css_class('book-contents-link')
        link.set_cursor_from_name('pointer')
        link.connect('clicked', lambda _b: self.open_entry(path))
        pane.view.add_child_at_anchor(link, anchor)

    def _insert_contents(self, contents: Contents, dark: bool) -> None:
        """Each sub-entry's title as a link, as a printed contents page sets
        it, with what it holds or the summary the book prints for it in
        smaller muted type beneath. No blank lines, so the paragraph-gap
        pass leaves the list alone."""
        pane = self._pane
        buf = pane._buffer
        table = buf.get_tag_table()
        # A title and its line beneath read as one entry: tight leading
        # inside the pair, room between pairs. Tag line-heights replace the
        # reading spacing, which would part a title from its own line.
        item = table.lookup('gb-contents-item') or buf.create_tag(
            'gb-contents-item', line_height=1.3,
            pixels_above_lines=16, pixels_below_lines=0,
            justification=Gtk.Justification.LEFT)
        note = table.lookup('gb-contents-note') or buf.create_tag(
            'gb-contents-note', scale=0.9, line_height=1.4,
            pixels_above_lines=2, pixels_below_lines=0,
            justification=Gtk.Justification.LEFT)
        note.set_property('foreground', pane._paper_ink(dark)['_ink_muted'])
        end = buf.get_end_iter
        for path, title, held, summary in contents:
            start = end().get_offset()
            self._insert_link(title, path)
            buf.insert(end(), '\n')
            buf.apply_tag(item, buf.get_iter_at_offset(start), end())
            line = (ngettext('{n} section', '{n} sections', held).format(n=held)
                    if held else summary)
            if line:
                start = end().get_offset()
                buf.insert(end(), line + '\n')
                buf.apply_tag(note, buf.get_iter_at_offset(start), end())

    def open_entry(self, path: str) -> None:
        """Go to another section: every way there comes through here, so the
        header's Back can return to the one left."""
        if path != self._entry_path and self._pane.on_leave_page:
            left = self.place()
            if left is not None:
                self._pane.on_leave_page(left)
        self._entry_path = path
        self.fetch_and_render()

    def _set_paragraph_gaps(self) -> None:
        """Half a line between book paragraphs, scaling with the reading face.

        Keep newlines and offsets intact for citations, verse links, poetry
        and child anchors. Only the empty line's geometry changes.
        """
        buf = self._pane._buffer
        table = buf.get_tag_table()
        tag = table.lookup('gb-paragraph-gap')
        if tag is None:
            tag = buf.create_tag('gb-paragraph-gap', scale=0.5,
                                 line_height=1.0, pixels_above_lines=0,
                                 pixels_below_lines=4)
        text = buf.get_slice(*buf.get_bounds(), True)
        for gap in re.finditer(r'(?<=\n)\n', text):
            buf.apply_tag(tag, buf.get_iter_at_offset(gap.start()),
                          buf.get_iter_at_offset(gap.end()))

    def _insert_body(self, html: str, dark: bool) -> None:
        """Insert an entry, each reference as a link: to a verse, or to a
        section of the book itself (Dark Night's contents page)."""
        pane = self._pane
        buf = pane._buffer
        # CCEL's Owen marks modernized words with editorial notes. Their
        # contents are metadata, not the next word of the author's sentence.
        html = re.sub(r'<note\b[^>]*>\s*Auto-modernized\s*</note>', '', html,
                      flags=re.IGNORECASE)
        # Set as one piece and its links tagged after: the Summa's index has
        # 17,800 of them, and one insertion for each froze the window.
        pieces: list[str] = []
        words: list[str] = []
        links: list[tuple[str, int, int]] = []
        start = at = buf.get_end_iter().get_offset()
        before = buf.get_end_iter()
        before.backward_chars(2)
        tail = '\n\n' + buf.get_slice(before, buf.get_end_iter(), True)

        def add(markup: str) -> None:
            nonlocal at, tail
            # Spaces after a line's end are the source's own indenting, and
            # one blank line parts paragraphs, and the title from them.
            markup = re.sub(r'\n((?:<[^>]+>)*)[ \t]+', r'\n\1', markup)
            if tail.endswith('\n'):
                spare = r'\s' if tail.endswith('\n\n') else r'[ \t]'
                markup = re.sub(rf'^((?:<[^>]+>)*){spare}+', r'\1', markup)
            text = html_mod.unescape(_TAG_STRIP_RE.sub('', markup))
            pieces.append(markup)
            words.append(text)
            at += len(text)
            tail = (tail + text)[-2:]

        pos = 0
        for m in _BODY_LINK.finditer(html):
            add(self._html_to_markup(html[pos:m.start()], dark, strip=False))
            pos = m.end()
            began = at
            if m.group('ref') is not None:
                ref = book_markup.REFERENCE.fullmatch(m.group(0))
                assert ref is not None
                target = book_markup.reference_target(ref, pane.module, self._own)
                if target is None:
                    add(self._html_to_markup(m.group(0), dark, strip=False))
                    continue
                add(GLib.markup_escape_text(' '.join(html_mod.unescape(
                    _TAG_STRIP_RE.sub('', ref.group('shown'))).split())))
                links.append((':'.join(target), began, at))
            else:
                note = NOTE_MARKER.fullmatch(m.group(0))
                assert note is not None
                label = html_mod.unescape(
                    _TAG_STRIP_RE.sub('', note.group(1))).strip()
                add(self._html_to_markup(m.group(0), dark, strip=False))
                if label in self._notes:
                    links.append((f'fnote:0:{label}', began, at))
        add(self._html_to_markup(html[pos:], dark, strip=False))

        try:
            buf.insert_markup(buf.get_end_iter(), ''.join(pieces), -1)
        except Exception:
            _log.exception('an entry not set as markup')
            buf.delete(buf.get_iter_at_offset(start), buf.get_end_iter())
            buf.insert(buf.get_end_iter(), ''.join(words))
        table = buf.get_tag_table()
        look = table.lookup('gb-link') or buf.create_tag(
            'gb-link', underline=Pango.Underline.SINGLE)
        look.set_property('foreground', pane._paper_ink(dark)['_ink_link'])
        marker = pane._fn_marker_tag() if self._notes else None
        rendered = self._rendered

        def tag_some(first: int) -> None:
            for name, began, ended in links[first:first + _LINKS_AT_ONCE]:
                lo, hi = buf.get_iter_at_offset(began), buf.get_iter_at_offset(ended)
                buf.apply_tag(table.lookup(name) or buf.create_tag(name), lo, hi)
                buf.apply_tag(marker if name.startswith('fnote:') else look,
                              lo, hi)

        def tag_rest(first: int) -> bool:
            if rendered != self._rendered or first >= len(links):
                return False
            tag_some(first)
            # Not an idle: laying out so long a page would starve it.
            GLib.timeout_add(30, tag_rest, first + _LINKS_AT_ONCE)
            return False

        # A link moves no text, so the last of a great many can follow.
        tag_rest(0)

    def _insert_synopsis(self, synopsis: str, dark: bool) -> None:
        """Insert the chapter précis collapsed behind a disclosure row.

        The entry renders as one markup blob into the pane's TextView, so the
        reveal is a text tag whose `invisible` property the row toggles —
        not a Gtk.Expander, which cannot wrap a run of buffer text. The row
        itself is a real widget at a child anchor (the pattern
        `_insert_artifact_marker` already uses) so it is focusable and
        clickable. Collapsed on every render: the tag is shared across
        entries, so an entry left open must not leak its state to the next."""
        pane = self._pane
        # Count the numbered items only — the argument paragraph rides along
        # in the block but is not a section, and the row must not miscount it.
        items = sum(bool(_SECTION_ITEM.match(re.sub(r'<[^>]+>', '', p).strip()))
                    for p in re.findall(r'<p[^>]*>.*?</p>', synopsis, re.DOTALL))
        anchor = pane._buffer.create_child_anchor(pane._buffer.get_end_iter())
        icon = Gtk.Image.new_from_icon_name('scriptura-pan-end-symbolic')
        self._synopsis_icon = icon
        label = Gtk.Label(label=_('Sections ({n})').format(n=items) if items
                          else _('Sections'))
        label.add_css_class('caption')
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.append(icon)
        box.append(label)
        btn = Gtk.Button(child=box)
        btn.add_css_class('flat')
        btn.add_css_class('genbook-synopsis-toggle')
        btn.set_halign(Gtk.Align.START)
        set_accessible_label(btn, _('Show the chapter’s section summaries'))
        pane.view.add_child_at_anchor(btn, anchor)
        pane._buffer.insert(pane._buffer.get_end_iter(), '\n')

        table = pane._buffer.get_tag_table()
        tag = table.lookup('gb-synopsis')
        if tag is None:
            # Dimmer and a step smaller than the body: even opened, the précis
            # reads as apparatus the eye can run past.
            # Set apart by size, ink, spacing and ragged-right rather than by
            # an indent: a tag's left-margin *replaces* the view's rather than
            # adding to it, and the view's is recomputed on every resize to
            # centre the reading column — so any absolute value here drifts
            # against the body the moment the window changes width.
            tag = pane._buffer.create_tag(
                'gb-synopsis', scale=0.88,
                pixels_above_lines=0, pixels_below_lines=10,
                justification=Gtk.Justification.LEFT)
        # Ink and collapsed state are set every render, not just at creation:
        # the tag outlives the entry, so a theme flip would otherwise leave the
        # précis in the old palette and a previously-opened block would reopen.
        tag.set_property('foreground', pane._paper_ink(dark)['_ink_muted'])
        tag.set_property('invisible', True)
        start = pane._buffer.get_end_iter().get_offset()
        try:
            markup = self._html_to_markup(synopsis, dark)
            # The converter puts a blank line between paragraphs, which is
            # right for prose and wrong here: it floats the items apart so
            # they read as four body paragraphs instead of one list. Close
            # the block up and let the tag's paragraph spacing separate items.
            markup = re.sub(r'\n{2,}', '\n', markup)
            # The source pads every item after the first with a leading space,
            # which sets their numbers a space right of item 1 and ragged the
            # left edge of the list. Flush them.
            markup = re.sub(r'\n[^\S\n]+', '\n', markup).lstrip()
            pane._buffer.insert_markup(pane._buffer.get_end_iter(), markup, -1)
        except Exception:
            _log.exception('synopsis not set as markup')
            pane._buffer.insert(pane._buffer.get_end_iter(),
                                re.sub(r'<[^>]+>', '', synopsis))
        # A blank line closes the block off from the body — otherwise the last
        # item butts straight against section one and the reader cannot see
        # where the apparatus ends. Both newlines sit inside the tag, so
        # collapsing takes the separation away with the block.
        pane._buffer.insert(pane._buffer.get_end_iter(), '\n\n')
        pane._buffer.apply_tag(tag, pane._buffer.get_iter_at_offset(start),
                               pane._buffer.get_end_iter())

        def _toggle(_btn: Gtk.Button) -> None:
            shown = not tag.get_property('invisible')
            tag.set_property('invisible', shown)
            icon.set_from_icon_name(
                'scriptura-pan-end-symbolic' if shown else 'scriptura-pan-down-symbolic')

        btn.connect('clicked', _toggle)

    # ── Copying, and the menu on the text ────────────────────────────────

    def cite(self, text: str) -> str:
        """A quotation under the book, its author and the section."""
        module = self._pane.module
        book = module_labels.display_name(module)
        author = module_labels.BOOK_AUTHORS.get(module)
        if author:
            book = f'{book} ({author})'
        where = book_markup.cited(module, self._entry_path or '')
        return f'{book}, {where}\n{text}'

    def show_menu(self, it: Gtk.TextIter, x: float, y: float) -> None:
        """The right button on a book's text: copy what is selected, or the
        paragraph, and look up the word."""
        pane = self._pane
        selection = pane._buffer.get_selection_bounds()
        if selection:
            start, end = selection
        else:
            start, end = it.copy(), it.copy()
            start.set_line_offset(0)
            if not end.ends_line():
                end.forward_to_line_end()
        text = pane._quotation_text(start, end)
        word = pane._peek.word_at(it)
        if not text and word is None:
            return
        pop = menu_rows.menu_popover()
        pop.set_parent(pane.view)
        free_when_closed(pop)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        page = menu_rows.menu_page()

        def row(icon: str, label: str, act: Callable[[], None]) -> None:
            def run(_button: Gtk.Button) -> None:
                pop.popdown()
                act()
            button = menu_rows.menu_row(icon, label)
            button.connect('clicked', run)
            page.append(button)

        def copy() -> None:
            pane.view.get_clipboard().set(self.cite(text))
            pane._on_toast(_('Copied'))

        if text:
            row('scriptura-edit-copy-symbolic',
                _('Copy') if selection else _('Copy paragraph'), copy)
        if word is not None:
            row('scriptura-accessories-dictionary-symbolic',
                _('Look up “{word}”').format(word=word[0]),
                lambda: pane._peek.show_dict_popup(*word))
        pop.set_child(page)
        pop.popup()

    def reveal_match(self, it: Gtk.TextIter) -> None:
        """A search hit in Calvin's folded synopsis must be visible."""
        tag = self._pane._buffer.get_tag_table().lookup('gb-synopsis')
        if tag is not None and it.has_tag(tag):
            tag.set_property('invisible', False)
            if self._synopsis_icon is not None:
                self._synopsis_icon.set_from_icon_name('scriptura-pan-down-symbolic')

    # ── Sibling navigation (prev/next entry buttons) ─────────────────────

    def step(self, delta: int) -> None:
        """Move to the previous (delta=-1) or next (delta=+1) entry in
        document order."""
        if not self._pane._is_genbook:
            return
        entries: list[Entry] = genbooks.list_genbook_entries(self._pane.module)
        if not entries:
            return
        paths = [p for p, _l, _d in entries]
        try:
            idx = paths.index(self._entry_path) if self._entry_path else 0
        except ValueError:
            idx = 0
        new_idx = max(0, min(len(paths) - 1, idx + delta))
        if new_idx != idx:
            self.open_entry(paths[new_idx])

    def _update_nav_sensitivity(self, entries: list[Entry]) -> None:
        """Grey out prev/next when at the first/last entry."""
        if self._prev_btn is None or self._next_btn is None:
            return
        if not entries:
            self._prev_btn.set_sensitive(False)
            self._next_btn.set_sensitive(False)
            return
        paths = [p for p, _l, _d in entries]
        try:
            idx = paths.index(self._entry_path) if self._entry_path else 0
        except ValueError:
            idx = 0
        self._prev_btn.set_sensitive(idx > 0)
        self._next_btn.set_sensitive(idx < len(paths) - 1)

    # ── TOC popover (lazy-built on each open) ────────────────────────────

    def _build_toc(self, pop: Gtk.Popover | None = None) -> None:
        """Populate the TOC popover with this module's TreeKey entries.
        Built lazily on each show because the active module can change."""
        assert self._toc_pop is not None
        pop = pop if pop is not None else self._toc_pop
        # Wide enough for a section's name, never wider than the window.
        root = self._pane.get_root()
        win_w = root.get_width() if root is not None else 0
        width = 360 if win_w <= 0 else max(260, min(360, win_w - 24))
        self._contents = BookContents(
            self._pane.module, genbooks.list_genbook_entries(self._pane.module),
            self._entry_path, width, self.open_entry)
        pop.set_child(self._contents)
        if pop.get_mapped():        # the header's passage popover fills late
            self._focus_toc_here()

    def _focus_toc_here(self) -> None:
        """Start the keyboard on the open entry."""
        if self._contents is not None and self._contents.here_row is not None:
            self._contents.here_row.grab_focus()
