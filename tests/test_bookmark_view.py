"""The bookmarks list, and the ribbon a bookmark leaves beside its verse."""
import time
import types

import pytest

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import bookmark_view  # noqa: E402
import bookmarks  # noqa: E402
import creeds  # noqa: E402
import settings  # noqa: E402
from pane import BiblePane  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    if Gdk.Display.get_default() is None:
        pytest.skip('builds widgets; no display here')
    monkeypatch.setattr(bookmarks, '_FILE', str(tmp_path / 'bookmarks.json'))
    monkeypatch.setattr(bookmark_view, 'first_words',
                        lambda _m, bm: f"words of {bm['label']}")
    monkeypatch.setattr(bookmark_view.BookmarkList, '_reading',
                        lambda _s, _book: 'KJV')
    order = {'bookmark_order': 'newest'}
    monkeypatch.setattr(settings, 'get', order.get)
    monkeypatch.setattr(settings, 'put', order.__setitem__)


def _walk(w):
    yield w
    c = w.get_first_child()
    while c is not None:
        yield from _walk(c)
        c = c.get_next_sibling()


def _settle(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.002)


class _Win(Gtk.Window):
    def __init__(self, places=()):
        super().__init__(default_width=600, default_height=700)
        self.places = list(places)
        self.opened, self.changed = [], 0

    def places_here(self):
        return self.places

    def open_bookmark(self, bm):
        self.opened.append(bm)

    def save_bookmark(self, bm):
        bookmarks.add_place(bm)

    def remove_bookmark(self, index):
        bookmarks.remove(index)

    def bookmarks_changed(self):
        self.changed += 1


def _shown(pop):
    """The rows a reader sees: (first line, second line)."""
    out = []
    i = 0
    while (row := pop._rows.get_row_at_index(i)) is not None:
        i += 1
        if pop._matches(row):
            out.append(tuple(x.get_text() for x in _walk(row)
                             if isinstance(x, Gtk.Label)))
    return out


def test_a_row_is_the_place_over_its_first_words():
    bookmarks.add('John', 3, 16)
    bookmarks.add_place(bookmarks.page('Easton', 'NINEVEH', 'Nineveh'))
    bookmarks.add('Deuteronomy', 6)
    bookmarks.rename(0, 'Family worship')
    pop = bookmark_view.BookmarkList(_Win())
    _settle()
    rows = _shown(pop)
    assert rows[0] == ('Family worship', 'Deuteronomy 6 · words of Deuteronomy 6')
    assert rows[1][0] == 'Nineveh' and 'Easton' in rows[1][1]
    assert rows[2] == ('John 3:16', 'words of John 3:16')


def test_bible_order_puts_the_pages_after_the_bible():
    for bm in (bookmarks.place('Genesis', 1), bookmarks.place('Tobit', 4),
               bookmarks.page('Easton', 'NINEVEH', 'Nineveh'),
               bookmarks.place('John', 3, 16), bookmarks.place('John', 3)):
        bookmarks.add_place(bm)
    settings.put('bookmark_order', 'bible')
    pop = bookmark_view.BookmarkList(_Win())
    assert [r[0] for r in _shown(pop)] == [
        'Genesis 1', 'John 3', 'John 3:16', 'Tobit 4', 'Nineveh']


def test_the_search_reads_names_places_and_words():
    for chapter in range(1, 13):
        bookmarks.add('Isaiah', chapter)
    bookmarks.rename(0, 'Sunday’s text')
    pop = bookmark_view.BookmarkList(_Win())
    _settle()
    for query, count in (('sundays', 1), ('isaiah 7', 1),
                         ('words of', 12), ('zzz', 0)):
        pop._query = query
        assert len(_shown(pop)) == count, query


def test_a_place_already_saved_is_offered_for_removal():
    here = [bookmarks.place('Romans', 8, 28), bookmarks.place('Romans', 8)]
    bookmarks.add_place(here[1])
    pop = bookmark_view.BookmarkList(_Win(here))
    said = [x.get_text() for x in _walk(pop._add_rows)
            if isinstance(x, Gtk.Label)]
    assert said == ['Add Romans 8:28', 'Remove Romans 8']


def test_the_list_says_what_to_do_when_it_is_empty():
    pop = bookmark_view.BookmarkList(_Win())
    assert any('Ctrl+D' in x.get_text() for x in _walk(pop._list_page)
               if isinstance(x, Gtk.Label))


def test_removing_leaves_the_list_open():
    for book in ('Genesis', 'Ruth', 'John'):
        bookmarks.add(book, 1)
    pop = bookmark_view.BookmarkList(_Win())
    pop._remove(1)
    assert [r[0] for r in _shown(pop)] == ['John 1', 'Genesis 1']


def test_a_search_stays_through_a_removal_that_leaves_ten():
    for chapter in range(1, 10):
        bookmarks.add('Isaiah', chapter)
    bookmarks.add('Ruth', 1)
    bookmarks.add('Ruth', 2)
    pop = bookmark_view.BookmarkList(_Win())
    pop._query = 'ruth'
    pop._remove(0)
    assert [r[0] for r in _shown(pop)] == ['Ruth 1']
    assert any(isinstance(w, Gtk.SearchEntry) for w in _walk(pop._list_page))


def test_the_save_key_works_in_the_list():
    win = _Win()
    pressed = []
    win._bookmark_here = lambda: pressed.append(1)
    pop = bookmark_view.BookmarkList(win)
    assert pop._on_key(None, Gdk.KEY_d, 0, Gdk.ModifierType.CONTROL_MASK)
    assert pressed == [1]


def test_a_name_and_a_move_are_kept():
    here = [bookmarks.place('Romans', 8, 28)]
    bookmarks.add('Psalms', 23)
    win = _Win(here)
    pop = bookmark_view.BookmarkList(win)
    pop._on_edit(None, 0)
    pop._name.set_text('Evening')
    pop._move(0, here[0])
    assert bookmarks.get_all() == [{**here[0], 'name': 'Evening'}]
    assert win.changed == 1


def test_escape_leaves_the_name_as_it_was():
    bookmarks.add('Psalms', 23)
    pop = bookmark_view.BookmarkList(_Win())
    pop._on_edit(None, 0)
    pop._name.set_text('Evening')
    assert pop._on_key(None, Gdk.KEY_Escape, 0, 0)
    pop._on_closed(pop)
    assert 'name' not in bookmarks.get_all()[0]


def test_every_button_names_its_bookmark(monkeypatch):
    said = []
    monkeypatch.setattr(bookmark_view, 'set_accessible_label',
                        lambda _w, text: said.append(text))
    bookmarks.add('Ruth', 1)
    bookmark_view.BookmarkList(_Win())
    assert said == ['Name or move Ruth 1', 'Remove Ruth 1']


def test_a_page_is_named_in_the_language_of_the_moment():
    assert bookmark_view.label(bookmarks.page(
        creeds.MODULE_KEY, 'nicene', 'El Credo')) == 'The Nicene Creed'
    assert bookmark_view.label(bookmarks.page(
        'Nowhere', '/A/B', 'B')) == 'B'
    # Of a devotional since removed: the day, not the year it was saved in.
    assert bookmark_view.label(bookmarks.page(
        'Nowhere', '11-17', 'November 17, 2026')) == 'November 17'


# ── The ribbon beside a verse ───────────────────────────────────────────────

class _Pane:
    """Three verses, and just enough pane to mark them."""
    for _n in ('sync_ribbons', '_insert_ribbon', '_shift_offsets',
               '_verse_ranges'):
        locals()[_n] = getattr(BiblePane, _n)
    _clear_strg_hover = staticmethod(lambda: None)
    _module_type, _module, _book, _chapter = 'Biblical Texts', 'KJV', 'John', 3
    _rendered_verses = True
    _numerals: dict = {}

    def __init__(self):
        self._view = Gtk.TextView()
        self._buffer = self._view.get_buffer()
        self._artifact_markers, self._ribbons = [], {}
        self._lit_end_offset = None
        self.shifts = []
        self._search = types.SimpleNamespace(
            shift=lambda at, by: self.shifts.append((at, by)))
        self.on_open_bookmarks = None
        for v, text in ((1, '1 First.'), (2, ' 2 Second.'), (3, ' 3 Third.')):
            self._buffer.insert_with_tags(
                self._buffer.get_end_iter(), text,
                self._buffer.create_tag(f'vnum_{v}'))

    def _resolve_present_verse(self, verse):
        return min(verse, 3)

    def _artifact_icon_px(self):
        return 16

    def text(self):
        return self._buffer.get_slice(*self._buffer.get_bounds(), True)


def test_a_ribbon_comes_and_goes_without_touching_the_text():
    pane = _Pane()
    plain = pane.text()
    bookmarks.add('John', 3, 1)
    bookmarks.add('John', 3, 3)
    pane._lit_end_offset = len(plain)
    pane.sync_ribbons()
    assert pane.text() == '￼1 First. 2 Second.￼ 3 Third.'
    # The verse is still found where its number stands, not at the ribbon.
    start, text, _end = pane._verse_ranges(3)
    assert start.get_char() == ' ' and text.get_char() == 'T'
    assert pane._lit_end_offset == len(plain) + 2
    pane.sync_ribbons()
    assert len(pane._artifact_markers) == 2
    bookmarks.replace_all([])
    pane.sync_ribbons()
    assert pane.text() == plain
    assert pane._ribbons == {} and pane._artifact_markers == []
    assert pane._lit_end_offset == len(plain)
    assert sum(by for _at, by in pane.shifts) == 0


def test_a_commentary_wears_no_ribbons():
    pane = _Pane()
    pane._module_type = 'Commentaries'
    bookmarks.add('John', 3, 2)
    pane.sync_ribbons()
    assert pane._ribbons == {}


def test_search_matches_move_with_the_text():
    from pane_search import PaneSearch
    s = types.SimpleNamespace(_matches=[(2, 5), (10, 12), (20, 22)])
    PaneSearch.shift(s, 10, 1)
    assert s._matches == [(2, 5), (11, 13), (21, 23)]
    PaneSearch.shift(s, 10, -1)
    assert s._matches == [(2, 5), (10, 12), (20, 22)]


# ── What a pane has to bookmark ─────────────────────────────────────────────

def _place_pane(**kw):
    pane = types.SimpleNamespace(
        _module='KJV', _book='Romans', _chapter=8, _selected_verse=None,
        place_label=lambda: None, _is_verse_navigable=lambda: True,
        current_verses=lambda: [28], _page_key=lambda: None)
    pane.__dict__.update(kw)
    return [b['label'] for b in BiblePane.bookmark_places(pane)]


def test_the_verse_comes_before_its_chapter():
    assert _place_pane() == ['Romans 8:28', 'Romans 8']
    assert _place_pane(current_verses=lambda: []) == ['Romans 8']


def test_a_page_has_its_own_place_or_none():
    assert _place_pane(place_label=lambda: 'Nineveh',
                       _page_key=lambda: 'NINEVEH') == ['Nineveh']
    assert _place_pane(place_label=lambda: 'Scripture in Stone') == []


def test_a_page_is_cleared_of_its_buttons_before_its_text():
    """GTK crashed when the page changed with the pointer on a ribbon: it
    took the button down in the middle of deleting the text."""
    from gtk_utils import clear_text
    pane = _Pane()
    bookmarks.add('John', 3, 1)
    bookmarks.add('John', 3, 3)
    pane.sync_ribbons()
    buttons = [a.get_widgets()[0] for a in pane._ribbons.values()]
    lengths = []
    pane._buffer.connect('delete-range', lambda *_a: lengths.append(
        [b.get_parent() for b in buttons]))
    clear_text(pane._view)
    assert pane.text() == ''
    assert lengths == [[None, None]]
