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
from typing import TYPE_CHECKING, Any, Callable

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib, Pango

import module_positions
import genbooks
import sword_bridge
import tasks
from book_notes import NOTE_MARKER, prepare_notes
from a11y import set_accessible_label
from gtk_utils import clear_text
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


_BIBLE_REF = re.compile(
    r'<reference\s[^>]*osisRef="((?:Bible:)?[1-3]?[A-Za-z]+\.\d[^"\s]*)"[^>]*>(.*?)</reference>',
    re.DOTALL)
_BODY_LINK = re.compile(r'(?P<ref>' + _BIBLE_REF.pattern + r')|(?P<note>'
                        + NOTE_MARKER.pattern + ')', re.DOTALL)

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
    children: list[tuple[str, str]] = []
    child_counts: dict[str, int] = {}
    for p, label, d in entries:
        if not p.startswith(prefix):
            continue
        if d == child_depth:
            children.append((p, label))
        elif d == grandchild_depth:
            parent = p.rsplit('/', 1)[0]
            child_counts[parent] = child_counts.get(parent, 0) + 1
    out: Contents = []
    for p, label in children:
        held = child_counts.get(p, 0)
        summary = ''
        if not held:
            leaf = p.rsplit('/', 1)[-1].replace('_', ' ')
            body = _strip_restated_title(
                genbooks.load_genbook_entry(module, p), leaf)
            first, _rest = _split_opening_summary(body, module, p)
            summary = ' '.join(html_mod.unescape(
                _TAG_STRIP_RE.sub('', first)).split())
        out.append((p, label.replace('_', ' '), held, summary))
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
        self._synopsis_icon = None
        # Widgets are created by build_toolbar() so the caller controls
        # where they sit in the toolbar Box.
        self._prev_btn: Gtk.Button | None = None
        self._next_btn: Gtk.Button | None = None
        self._toc_btn: Gtk.MenuButton | None = None
        self._toc_pop: Gtk.Popover | None = None
        #: The open entry's row in the contents, as last built.
        self._toc_here: Gtk.ListBoxRow | None = None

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

    def save_position(self) -> None:
        """Persist the current entry path into module_positions."""
        if not self._entry_path:
            return
        module = self._pane.module
        if not module:
            return
        offset = None
        line_offset = None
        if (self._displayed_entry == self._entry_path
                and self._displayed_module == module
                and self._pane.view.get_mapped()):
            view = self._pane.view
            rect = view.get_visible_rect()
            _found, it = view.get_iter_at_location(rect.x, rect.y)
            offset = it.get_offset()
            y = view.get_iter_location(it).y
            line_offset = view.get_vadjustment().get_value() - y
        module_positions.remember_genbook_path(module, self._entry_path,
                                               offset, line_offset)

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

        def fetch(_task: tasks.Task) -> tuple[list[Entry], str | None, str,
                                              Contents | None]:
            entries: list[Entry] = genbooks.list_genbook_entries(module)
            entry_path = requested_path
            html = ''
            if entry_path not in {p for p, _label, _depth in entries}:
                entry_path = None

            if entry_path:
                html = genbooks.load_genbook_entry(module, entry_path)
                # Saved path may be stale (module reinstalled with
                # different TreeKey shape). Detect by checking if it
                # strips to empty; if so, fall through to first-non-empty.
                if not (html and re.sub(r'<[^>]+>', '', html).strip()):
                    # Only auto-skip if the entry has no children either —
                    # genuine section-heading entries (with kids) we
                    # WANT to land on so the empty-entry hint can fire.
                    if not self._entry_has_children(entries, entry_path):
                        entry_path = None
                        html = ''

            if entry_path is None and entries:
                # Walk the first few entries until one has real content.
                for path, _label, _depth in entries[:8]:
                    candidate = genbooks.load_genbook_entry(module, path)
                    if candidate and re.sub(r'<[^>]+>', '', candidate).strip():
                        entry_path = path
                        html = candidate
                        break
                else:
                    # All scanned entries were empty — land on the first
                    # one anyway so the section-heading hint can render.
                    entry_path = entries[0][0]
                    html = genbooks.load_genbook_entry(module, entry_path)

            contents: Contents | None = None
            if entry_path and not re.sub(r'<[^>]+>', '', html).strip() \
                    and self._entry_has_children(entries, entry_path):
                contents = _contents_of(module, entries, entry_path)
            return entries, entry_path, html, contents

        # A module that raises while read says so, rather than leaving the
        # last book's page standing.
        tasks.submit(
            key=f'genbook:{id(self._pane)}',
            work=fetch,
            apply=lambda r: self._display(r[0], r[1], r[2], module, r[3]),
            on_error=lambda e: self._show_failure(module, e))

    def _show_failure(self, module: str, error: BaseException) -> None:
        pane = self._pane
        if module != pane.module or not pane._is_genbook:
            return
        self._displayed_entry = self._displayed_module = None
        dark = Adw.StyleManager.get_default().get_dark()
        pane._cancel_all_flashes()
        clear_text(pane.view)
        pane._clear_chapter_scoped_tags()
        fg = pane._paper_ink(dark)['_ink_muted']
        text = _("Couldn't read {module} — {error}").format(module=module, error=error)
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

    def _display(self, entries: list[Entry], entry_path: str | None,
                 html: str, module: str,
                 contents: Contents | None = None) -> Any:
        # Returns GLib.SOURCE_REMOVE — typed as Any since gi stubs don't
        # narrow the constant; this is the GLib.idle_add callback contract.
        pane = self._pane
        if module != pane.module or not pane._is_genbook:
            return GLib.SOURCE_REMOVE
        from inks import theme_ink
        self._displayed_entry = self._displayed_module = None
        dark = Adw.StyleManager.get_default().get_dark()
        inks = theme_ink(dark)
        pane._cancel_all_flashes()
        clear_text(pane.view)
        pane._clear_chapter_scoped_tags()

        self._entry_path = entry_path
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
                f'{GLib.markup_escape_text(module)}\n\n'
                + GLib.markup_escape_text(
                    _('This generic book has no readable entries.'))
                + '</span>', -1)
            return GLib.SOURCE_REMOVE

        # Path → a quiet ancestors breadcrumb (eyebrow) + the leaf as the
        # entry title. The old rendering set the WHOLE TreeKey path as one
        # x-large, letter-spaced heading; on deep CCEL trees whose segments
        # are long all-caps sentences (Calvin) that became a shouting 4-line
        # wall — the least-useful text (the full path) carrying the most
        # visual weight. Now the ancestors read as a small dim breadcrumb and
        # the leaf is a modest bold title, so weight follows information value.
        if entry_path:
            segs = [s.replace('_', ' ') for s in entry_path.split('/') if s]
        else:
            segs = []
        leaf = segs[-1] if segs else module
        ancestors = segs[:-1]
        eyebrow_fg = leaf_fg = inks['_ink_muted']
        title_start = pane._buffer.get_end_iter().get_offset()
        if ancestors:
            crumb = ' › '.join(ancestors)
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
            f'{GLib.markup_escape_text(leaf)}</span>\n\n',
            -1)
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

        if html and re.sub(r'<[^>]+>', '', html).strip():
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
                if contents is None:
                    contents = _contents_of(module, entries, entry_path)
                self._insert_contents(contents, dark)
            else:
                pane._buffer.insert_markup(
                    pane._buffer.get_end_iter(),
                    f'<span foreground="{fg}">'
                    f'{GLib.markup_escape_text("(Empty entry.)")}</span>', -1)

        self._set_paragraph_gaps()
        # Book links and small text need the same paper-aware contrast as
        # Bible links. Raw markup colours alone miss custom paper themes.
        pane._adopt_theme_ink(dark)
        pane._adopt_scripts()
        self._displayed_module, self._displayed_entry = module, entry_path
        if pane._search.on_book_render():
            return GLib.SOURCE_REMOVE
        offset = module_positions.get_genbook_offset(module, entry_path)
        buf = pane._buffer
        at = buf.get_iter_at_offset(min(offset, buf.get_char_count()))
        mark = buf.create_mark(None, at, True)
        # Hold the character through incremental line validation, using the
        # same settling and user-input guards as verse-anchor restoration.
        pane._scroll.restore_text_mark(
            mark, module_positions.get_genbook_line_offset(module, entry_path))
        return GLib.SOURCE_REMOVE

    def _insert_contents(self, contents: Contents, dark: bool) -> None:
        """Each sub-entry's title as a link, as a printed contents page sets
        it, with what it holds or the summary the book prints for it in
        smaller muted type beneath. The titles are real link widgets at
        child anchors, so Tab reaches them and a screen reader names them;
        they take the reading face and ink from the view. No blank lines,
        so the paragraph-gap pass leaves the list alone."""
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
            anchor = buf.create_child_anchor(end())
            label = Gtk.Label(label=title, xalign=0, wrap=True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            # The view gives a child its minimum width, so the minimum is the
            # line: a short title whole, a long one wrapping at a measure
            # that still fits a narrow split pane.
            label.set_width_chars(min(len(title), 34))
            label.set_max_width_chars(34)
            link = Gtk.Button(child=label, accessible_role=Gtk.AccessibleRole.LINK)
            link.add_css_class('book-contents-link')
            link.set_cursor_from_name('pointer')
            link.connect('clicked', lambda _b, p=path: self.open_entry(p))
            pane.view.add_child_at_anchor(link, anchor)
            buf.insert(end(), '\n')
            buf.apply_tag(item, buf.get_iter_at_offset(start), end())
            line = (ngettext('{n} section', '{n} sections', held).format(n=held)
                    if held else summary)
            if line:
                start = end().get_offset()
                buf.insert(end(), line + '\n')
                buf.apply_tag(note, buf.get_iter_at_offset(start), end())

    def open_entry(self, path: str) -> None:
        """A contents-page title, pressed: read that entry."""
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
        """Insert an entry, each Scripture reference as a link. A reference
        to a place inside the book itself (Dark Night's contents page) stays
        text: the click handler knows only Bible verses."""
        pane = self._pane
        # CCEL's Owen marks modernized words with editorial notes. Their
        # contents are metadata, not the next word of the author's sentence.
        html = re.sub(r'<note\b[^>]*>\s*Auto-modernized\s*</note>', '', html,
                      flags=re.IGNORECASE)
        end = pane._buffer.get_end_iter

        def plain(seg: str) -> None:
            markup = self._html_to_markup(seg, dark, strip=False)
            if not markup:
                return
            try:
                pane._buffer.insert_markup(end(), markup, -1)
            except Exception:
                _log.exception('part of an entry not set as markup')
                pane._buffer.insert(end(), re.sub(r'<[^>]+>', '', seg))

        pos = 0
        for m in _BODY_LINK.finditer(html):
            plain(html[pos:m.start()])
            if m.group('ref') is not None:
                ref = _BIBLE_REF.fullmatch(m.group(0))
                assert ref is not None
                text = html_mod.unescape(re.sub(r'<[^>]+>', '', ref.group(2))).strip()
                if not sword_bridge.parse_osis_ref(ref.group(1)):
                    plain(m.group(0))
                elif text:
                    pane._insert_ref_segment(text, ref.group(1), dark)
            else:
                note = NOTE_MARKER.fullmatch(m.group(0))
                assert note is not None
                label = html_mod.unescape(re.sub(r'<[^>]+>', '', note.group(1))).strip()
                start = pane._buffer.get_end_iter().get_offset()
                plain(m.group(0))
                if label in self._notes:
                    tag = (pane._buffer.get_tag_table().lookup(f'fnote:0:{label}')
                           or pane._buffer.create_tag(f'fnote:0:{label}'))
                    pane._buffer.apply_tag(tag, pane._buffer.get_iter_at_offset(start), end())
                    pane._buffer.apply_tag(pane._fn_marker_tag(),
                                           pane._buffer.get_iter_at_offset(start), end())
            pos = m.end()
        plain(html[pos:])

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
        if new_idx == idx:
            return
        self._entry_path = paths[new_idx]
        self.save_position()
        self.fetch_and_render()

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
        entries: list[Entry] = genbooks.list_genbook_entries(self._pane.module)
        self._toc_here = None

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(480)
        scroll.set_propagate_natural_height(True)
        # Force the popover content to be wide. Setting min_content_width
        # on the ScrolledWindow alone wasn't enough on narrow windows —
        # the popover anchors to the TOC button (top-right of the pane
        # toolbar) and constrained itself to the gap to the window edge.
        # set_size_request on the listbox forces the popover to take at
        # least this width; GTK will reposition the popover (flip arrow
        # direction or shift offset) to honor it.
        # …but never wider than the window — cap to the available width so the
        # popover doesn't overflow a narrow window (360 when there's room).
        root = self._pane.get_root()
        win_w = root.get_width() if root is not None else 0
        toc_w = 360 if win_w <= 0 else max(260, min(360, win_w - 24))
        scroll.set_size_request(toc_w, -1)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        listbox.add_css_class('navigation-sidebar')
        listbox.set_size_request(toc_w, -1)

        if not entries:
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            lbl = Gtk.Label(label=_('No entries in this book.'), xalign=0)
            lbl.add_css_class('dim-label')
            lbl.set_margin_start(12)
            lbl.set_margin_end(12)
            lbl.set_margin_top(10)
            lbl.set_margin_bottom(10)
            row.set_child(lbl)
            listbox.append(row)
        else:
            current_row: Gtk.ListBoxRow | None = None
            for path, label, depth in entries:
                row = Gtk.ListBoxRow()
                row._path = path
                # Convert TreeKey segment underscores to spaces for
                # display. The raw `path` is preserved for setKeyText.
                display_label = label.replace('_', ' ')
                lbl = Gtk.Label(label=display_label, xalign=0)
                # Wrap rather than ellipsize so long section names
                # ("Preface to the Electronic Edition") are fully
                # readable. Cap at a reasonable width so the popover
                # doesn't stretch arbitrarily.
                lbl.set_wrap(True)
                lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                lbl.set_max_width_chars(38)
                # Indent according to TreeKey depth so the hierarchy
                # reads visually.
                lbl.set_margin_start(12 + depth * 14)
                lbl.set_margin_end(12)
                lbl.set_margin_top(4)
                lbl.set_margin_bottom(4)
                if path != self._entry_path:
                    row.set_child(lbl)
                else:
                    lbl.set_hexpand(True)
                    line = Gtk.Box()
                    line.append(lbl)
                    tick = Gtk.Image.new_from_icon_name(
                        'scriptura-object-select-symbolic')
                    tick.set_margin_end(12)
                    line.append(tick)
                    row.set_child(line)
                    # SELECTED is a tristate: GTK reads it as an int.
                    row.update_state([Gtk.AccessibleState.SELECTED], [1])
                    self._toc_here = current_row = row
                listbox.append(row)
            def chosen(lb: Gtk.ListBox, row: Any) -> None:
                parent_pop = row.get_ancestor(Gtk.Popover)
                if parent_pop is not None:
                    parent_pop.popdown()
                self._on_entry_chosen(lb, row)
            listbox.connect('row-activated', chosen)

            # Auto-scroll the TOC to the current entry once the popover
            # has had a chance to allocate. Without the idle defer, the
            # row's vadjustment math runs against stale sizes.
            if current_row is not None:
                current_row_capture = current_row

                def _scroll_to_current() -> Any:
                    try:
                        adj = scroll.get_vadjustment()
                        success, rect = current_row_capture.compute_bounds(listbox)
                        if not success or adj is None:
                            return GLib.SOURCE_REMOVE
                        page = adj.get_page_size()
                        target = max(0.0,
                                     rect.get_y() - page / 2 + rect.get_height() / 2)
                        adj.set_value(min(target,
                                          max(0.0, adj.get_upper() - page)))
                    except Exception:
                        _log.exception('contents list not scrolled to the open entry')
                    return GLib.SOURCE_REMOVE
                GLib.idle_add(_scroll_to_current)

        scroll.set_child(listbox)
        pop.set_child(scroll)
        if pop.get_mapped():        # the header's passage popover fills late
            self._focus_toc_here()

    def _focus_toc_here(self) -> None:
        """Start the keyboard on the open entry."""
        if self._toc_here is not None:
            self._toc_here.grab_focus()

    def _on_entry_chosen(self, _lb: Gtk.ListBox, row: Any) -> None:
        if not hasattr(row, '_path'):
            return
        assert self._toc_pop is not None
        self._toc_pop.popdown()
        self._entry_path = row._path
        self.save_position()
        self.fetch_and_render()
