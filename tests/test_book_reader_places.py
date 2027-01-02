"""Moving about in a general book: the place it keeps, the sections Back
returns to, its contents list, and what a quotation from it says.

Built and walked, never shown; skips without a display.
"""
import types

import pytest
from gi.repository import Gdk, Gtk

Gtk.init_check()
if Gdk.Display.get_default() is None:
    pytest.skip('needs a display: building real GTK widgets without one '
                'segfaults rather than failing',
                allow_module_level=True)

import book_contents
import book_markup
import book_search
import genbook_reader
import genbooks
import module_positions
import navigation
import pane_search
import tasks
from genbook_reader import BookPlace, GenbookReader

ENTRIES = [('/A', 'A', 0), ('/B', 'B', 0), ('/C', 'C', 0)]


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.setattr(genbooks, 'list_genbook_entries', lambda m: ENTRIES)
    monkeypatch.setattr(tasks, 'submit', lambda *a, **k: None)
    monkeypatch.setattr(module_positions, '_state', {})
    monkeypatch.setattr(module_positions, '_schedule_save', lambda: None)
    view = types.SimpleNamespace(get_mapped=lambda: False)
    left = []
    pane = types.SimpleNamespace(
        module='Book', _is_genbook=True, view=view, left=left,
        on_leave_page=left.append,
        _peek=types.SimpleNamespace(dismiss=lambda: None))
    made = GenbookReader(pane, lambda *a, **k: '')
    made._entry_path = made._displayed_entry = '/A'
    made._displayed_module = 'Book'
    return made


def test_a_bible_shown_in_between_does_not_overwrite_the_place(reader, monkeypatch):
    module_positions.remember_genbook_path('Book', '/A', 900, 4.0)
    reader.set_module('KJV', False)
    reader._pane.module = 'Book'
    reader.set_module('Book', True)
    reader._pane.view.get_mapped = lambda: True     # the Bible's text, still up
    reader.fetch_and_render()
    assert module_positions.get_genbook_offset('Book', '/A') == 900


def test_every_way_to_another_section_records_the_one_left(reader):
    reader.step(1)
    assert reader.entry == '/B'
    assert reader._pane.left == [BookPlace('Book', '/A', None, None)]
    reader.open_entry('/B')         # already there
    assert len(reader._pane.left) == 1


def test_a_section_that_cant_be_read_stays_the_place(reader, monkeypatch):
    calls = {}
    monkeypatch.setattr(tasks, 'submit', lambda **kw: calls.update(kw))

    def bad(_module, _path):
        raise RuntimeError('damaged')
    monkeypatch.setattr(genbooks, 'read_genbook_entry', bad)
    reader.open_entry('/C')
    with pytest.raises(RuntimeError):
        calls['work'](None)
    assert reader.entry == '/C'


def test_an_empty_section_is_shown_as_empty_not_skipped(reader, monkeypatch):
    calls = {}
    monkeypatch.setattr(tasks, 'submit', lambda **kw: calls.update(kw))
    monkeypatch.setattr(genbooks, 'read_genbook_entry', lambda m, p: '<p/>')
    monkeypatch.setattr(genbooks, 'load_genbook_entry', lambda m, p: '<p>x</p>')
    reader.open_entry('/B')
    page = calls['work'](None)
    assert page.path == '/B'
    assert page.following == ('/C', 'C')


# ── Back and Forward ────────────────────────────────────────────────────────

def _navigation(now):
    """A controller whose window has one pane, showing the section `now[0]`."""
    pane = types.SimpleNamespace(
        _is_genbook=True, get_visible=lambda: True,
        _genbook=types.SimpleNamespace(place=lambda: now[0]),
        module='Book', book='John', chapter=3)
    button = types.SimpleNamespace(set_sensitive=lambda _v: None)
    win = types.SimpleNamespace(
        pane1=pane, pane2=pane, _pane_in_view=lambda: pane,
        _back_btn=button, _fwd_btn=button)
    nav = navigation.NavigationController(win)

    def opened(module, path):
        nav.leave_page(now[0])              # as the reader reports it
        now[0] = BookPlace(module, path, 0, 0.0)
    win._open_bookmarked_page = opened
    return nav


def test_back_and_forward_walk_the_sections(monkeypatch):
    monkeypatch.setattr(module_positions, '_state', {})
    monkeypatch.setattr(module_positions, '_schedule_save', lambda: None)
    a, b = BookPlace('Book', '/A', 70, 2.0), BookPlace('Book', '/B', 9, 0.0)
    now = [b]
    nav = _navigation(now)
    nav.leave_page(a)
    nav._on_nav_back(None)
    assert now[0].path == '/A'
    assert module_positions.get_genbook_offset('Book', '/A') == 70
    assert (nav._nav_back, nav._nav_fwd) == ([], [b])
    nav._on_nav_fwd(None)
    assert now[0].path == '/B'
    assert [p.path for p in nav._nav_back] == ['/A']
    assert nav._nav_fwd == []


def test_a_chapter_in_the_history_is_still_a_chapter():
    nav = _navigation([BookPlace('Book', '/B', 0, 0.0)])
    went = []
    nav._go_to = lambda *a, **k: went.append((a, k))
    nav._here = lambda: ('John', 3, None)
    nav._nav_back = [('Genesis', 1, None)]
    nav._on_nav_back(None)
    assert went == [(('Genesis', 1, None), {'record': False})]
    assert nav._nav_fwd == [('John', 3, None)]


# ── The chapter keys ────────────────────────────────────────────────────────

def test_the_chapter_keys_turn_sections_in_a_book():
    from window import BibleWindow
    stepped = []
    book = types.SimpleNamespace(
        _is_genbook=True, _genbook=types.SimpleNamespace(step=stepped.append))
    win = types.SimpleNamespace(_pane_in_view=lambda: book)
    assert BibleWindow._step_section(win, 1)
    assert stepped == [1]
    win._pane_in_view = lambda: types.SimpleNamespace(_is_genbook=False)
    assert not BibleWindow._step_section(win, 1)


# ── The contents ────────────────────────────────────────────────────────────

def _long_book():
    entries = []
    for part in ('One', 'Two'):
        entries.append((f'/{part}', part, 0))
        entries += [(f'/{part}/Of {part} {n}', f'Of {part} {n}', 1)
                    for n in range(30)]
    return entries


def _rows(contents):
    row, out = contents._list.get_first_child(), []
    while row is not None:
        if hasattr(row, '_path'):
            out.append(row._path)
        row = row.get_next_sibling()
    return out


def _contents(entries, here, opened=None):
    return book_contents.BookContents(
        'Book', entries, here, 300, opened or (lambda _p: None))


def test_a_long_contents_opens_on_the_reader_s_own_part():
    contents = _contents(_long_book(), '/Two/Of Two 3')
    assert _rows(contents)[:3] == ['/One', '/Two', '/Two/Of Two 0']
    assert len(_rows(contents)) == 32
    assert contents.here_row._path == '/Two/Of Two 3'
    contents._toggle('/Two')
    contents._toggle('/One')
    assert len(_rows(contents)) == 32 and _rows(contents)[1] == '/One/Of One 0'


def test_a_short_contents_is_shown_whole():
    assert len(_rows(_contents(_long_book()[:31], None))) == 31


def test_the_filter_finds_a_section_in_a_folded_part():
    went = []
    contents = _contents(_long_book(), '/Two', went.append)
    contents._filter.set_text('of one 2')
    contents._fill()
    assert _rows(contents)[0] == '/One/Of One 2'
    assert len(_rows(contents)) == 11       # 2, and 20 to 29
    contents._open_first(contents._filter)
    assert went == ['/One/Of One 2']


def test_contents_show_titles_once_they_are_read(monkeypatch):
    monkeypatch.setattr(book_markup, '_TITLES', {})
    contents = _contents([('/Chapter I', 'Chapter I', 0)], None)
    row = contents._list.get_first_child()
    assert row._title.get_text() == 'Chapter I'
    book_markup._TITLES['Book', '/Chapter I'] = 'Chapter I: Of Faith'
    contents.refresh_titles()
    assert row._title.get_text() == 'Chapter I: Of Faith'


# ── Searching and copying ───────────────────────────────────────────────────

@pytest.mark.parametrize('typed', ["god's", 'God’s', '"God\'s grace"'])
def test_typed_and_printed_quotation_marks_match(monkeypatch, typed):
    monkeypatch.setattr(genbooks, 'list_genbook_entries', lambda m: ENTRIES[:1])
    monkeypatch.setattr(genbooks, 'load_genbook_entry',
                        lambda m, p: '<p>Of “God’s grace” here.</p>')
    task = types.SimpleNamespace(is_current=lambda: True)
    hits, _sections, total = book_search.search_book('Book', typed, False, task)
    assert total == 1
    assert '“God’s grace”' in hits[0][3]        # shown as the book prints it
    assert len(pane_search.fold_quotes('“God’s”')) == len('“God’s”')


def test_a_quotation_names_author_book_and_section(reader):
    reader._pane.module = 'JOGlory'
    assert reader.cite('Words.') == 'The Glory of Christ (John Owen), A\nWords.'
    reader._pane.module = 'Concord'
    assert reader.cite('Words.') == 'Book of Concord, A\nWords.'


def test_the_reader_has_no_second_way_to_change_section():
    """Each way goes through open_entry, or Back would miss it."""
    import inspect
    import re
    source = inspect.getsource(genbook_reader) + inspect.getsource(pane_search)
    assert len(re.findall(r'_entry_path = ', source)) == 4
