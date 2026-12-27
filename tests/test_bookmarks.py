"""Tests for bookmarks.py — JSON-backed bookmark list with malformed-entry
filtering. Pure-Python; no GTK / SWORD."""

import json

import pytest

import bookmarks


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Redirect _FILE to a temp location and reset module-level state."""
    monkeypatch.setattr(bookmarks, '_FILE', str(tmp_path / 'bookmarks.json'))
    monkeypatch.setattr(bookmarks, '_load_failed', False)
    return tmp_path


# ── Empty / no-file behaviour ────────────────────────────────────────────────

def test_get_all_with_no_file_returns_empty(isolated):
    assert bookmarks.get_all() == []


def test_load_failed_is_false_when_no_file(isolated):
    bookmarks.get_all()
    assert bookmarks.load_failed() is False


# ── Add / round-trip ────────────────────────────────────────────────────────

def test_add_chapter_bookmark(isolated):
    added = bookmarks.add('Genesis', 1)
    assert added is True
    data = bookmarks.get_all()
    assert len(data) == 1
    assert data[0]['book'] == 'Genesis'
    assert data[0]['chapter'] == 1
    assert data[0]['verse'] is None
    assert data[0]['label'] == 'Genesis 1'


def test_add_verse_bookmark_includes_verse_in_label(isolated):
    bookmarks.add('John', 3, 16)
    bm = bookmarks.get_all()[0]
    assert bm['verse'] == 16
    assert bm['label'] == 'John 3:16'


def test_add_is_most_recent_first(isolated):
    bookmarks.add('Genesis', 1)
    bookmarks.add('Exodus', 1)
    bookmarks.add('Leviticus', 1)
    books = [b['book'] for b in bookmarks.get_all()]
    assert books == ['Leviticus', 'Exodus', 'Genesis']


def test_add_duplicate_returns_false_and_does_not_insert(isolated):
    assert bookmarks.add('John', 3, 16) is True
    assert bookmarks.add('John', 3, 16) is False
    assert len(bookmarks.get_all()) == 1


def test_chapter_and_verse_bookmark_are_distinct(isolated):
    """A whole-chapter bookmark and a verse bookmark for the same chapter
    are different entries (verse=None vs verse=16)."""
    bookmarks.add('John', 3)
    bookmarks.add('John', 3, 16)
    assert len(bookmarks.get_all()) == 2


# ── Remove ───────────────────────────────────────────────────────────────────

def test_remove_by_index(isolated):
    bookmarks.add('Genesis', 1)
    bookmarks.add('Exodus', 1)
    bookmarks.remove(0)  # remove most-recent (Exodus)
    remaining = [b['book'] for b in bookmarks.get_all()]
    assert remaining == ['Genesis']


def test_remove_out_of_range_is_noop(isolated):
    bookmarks.add('Genesis', 1)
    bookmarks.remove(5)
    bookmarks.remove(-1)
    assert len(bookmarks.get_all()) == 1


# ── Persistence: written file is reloadable ──────────────────────────────────

def test_save_writes_json_to_disk(isolated):
    bookmarks.add('John', 3, 16)
    content = json.loads((isolated / 'bookmarks.json').read_text())
    assert content[0]['book'] == 'John'
    assert content[0]['verse'] == 16


def test_get_all_reads_from_disk(isolated):
    # Hand-write a file; bookmarks.py should pick it up.
    (isolated / 'bookmarks.json').write_text(
        json.dumps([{'book': 'Psalms', 'chapter': 23,
                     'verse': None, 'label': 'Psalms 23'}]))
    data = bookmarks.get_all()
    assert len(data) == 1
    assert data[0]['book'] == 'Psalms'


def test_atomic_write_does_not_leave_tmp_file(isolated):
    bookmarks.add('Genesis', 1)
    # The .tmp suffix from the atomic write should be gone.
    assert not (isolated / 'bookmarks.json.tmp').exists()


# ── Malformed-entry filtering ────────────────────────────────────────────────

def test_load_drops_entries_missing_book_or_chapter(isolated):
    (isolated / 'bookmarks.json').write_text(json.dumps([
        {'book': 'Genesis', 'chapter': 1, 'verse': None, 'label': 'OK'},
        {'book': 'Genesis'},                         # missing chapter
        {'chapter': 1},                              # missing book
        'not-a-dict',                                # wrong type
        {'book': 'John', 'chapter': 3, 'label': 'John 3'},  # OK (verse optional)
    ]))
    result = bookmarks.get_all()
    assert len(result) == 2
    assert {e['book'] for e in result} == {'Genesis', 'John'}


def test_corrupt_json_falls_back_to_empty(isolated):
    (isolated / 'bookmarks.json').write_text('this is not json at all')
    assert bookmarks.get_all() == []


def test_corrupt_json_sets_load_failed_flag(isolated):
    (isolated / 'bookmarks.json').write_text('{ broken')
    bookmarks.get_all()
    assert bookmarks.load_failed() is True


def test_valid_file_does_not_set_load_failed(isolated):
    (isolated / 'bookmarks.json').write_text(json.dumps([
        {'book': 'Genesis', 'chapter': 1, 'verse': None, 'label': 'Genesis 1'}
    ]))
    bookmarks.get_all()
    assert bookmarks.load_failed() is False


def test_load_failed_attempts_load_before_reading_flag(isolated):
    """load_failed() should trigger _load() if it hasn't run yet — the
    flag is meaningless without an actual load attempt."""
    (isolated / 'bookmarks.json').write_text('garbage')
    # Don't call get_all() first; load_failed() must do it.
    assert bookmarks.load_failed() is True


# ── UTF-8 preservation ──────────────────────────────────────────────────────

def test_save_preserves_non_ascii_labels(isolated, monkeypatch):
    """Labels currently come from book + chapter (ASCII), but the writer
    is configured ensure_ascii=False — verify by injecting via add()
    using a non-ASCII book name."""
    bookmarks.add('Génesis', 1)
    content = (isolated / 'bookmarks.json').read_text(encoding='utf-8')
    assert 'Génesis' in content


# ── Remove returns the entry; restore undoes it ─────────────────────────────

def test_remove_returns_entry_and_restore_reinserts(isolated):
    bookmarks.add('John', 3, 16)
    bookmarks.add('Genesis', 1)   # list is now [Genesis, John]
    removed = bookmarks.remove(0)
    assert removed['book'] == 'Genesis'
    assert [b['book'] for b in bookmarks.get_all()] == ['John']

    bookmarks.restore(0, removed)
    assert [b['book'] for b in bookmarks.get_all()] == ['Genesis', 'John']


def test_remove_stale_index_returns_none(isolated):
    assert bookmarks.remove(5) is None


def test_restore_clamps_index(isolated):
    bookmarks.add('John', 3, 16)
    bookmarks.restore(99, {'book': 'Genesis', 'chapter': 1,
                           'verse': None, 'label': 'Genesis 1'})
    assert [b['book'] for b in bookmarks.get_all()] == ['John', 'Genesis']


# ── Pages, names, moving ────────────────────────────────────────────────────

def test_a_page_of_a_book_is_a_place_too(isolated):
    page = bookmarks.page('Institutes', '/Book 1/Chapter 3', 'Chapter 3')
    assert bookmarks.add_place(page) is True
    assert bookmarks.add_place(page) is False
    assert bookmarks.get_all() == [page]
    assert bookmarks.holds(page)
    assert bookmarks.verses_in('John', 3) == []


def test_a_chapter_holds_the_bookmarks_of_its_verses(isolated):
    bookmarks.add('John', 3, 16)
    assert bookmarks.holds(bookmarks.place('John', 3))
    assert not bookmarks.holds(bookmarks.place('John', 4))
    assert bookmarks.find(bookmarks.place('John', 3)) is None
    assert bookmarks.verses_in('John', 3) == [16]


def test_a_name_is_given_and_taken_away(isolated):
    bookmarks.add('John', 3, 16)
    assert bookmarks.rename(0, '  Sunday\u2019s  text ')
    assert bookmarks.get_all()[0]['name'] == 'Sunday\u2019s text'
    assert bookmarks.rename(0, ' ')
    assert 'name' not in bookmarks.get_all()[0]
    assert bookmarks.rename(4, 'x') is False


def test_moving_keeps_the_name_and_the_position(isolated):
    bookmarks.add('Genesis', 1)
    bookmarks.add('John', 3, 16)
    bookmarks.rename(1, 'Family worship')
    assert bookmarks.move(1, bookmarks.place('Genesis', 2))
    assert [(b['label'], b.get('name')) for b in bookmarks.get_all()] == [
        ('John 3:16', None), ('Genesis 2', 'Family worship')]
    assert bookmarks.move(1, bookmarks.place('John', 3, 16)) is False


def test_entries_that_cannot_be_opened_are_dropped(isolated):
    (isolated / 'bookmarks.json').write_text(json.dumps([
        {'book': 'John', 'chapter': '3', 'verse': None},
        {'book': 'John', 'chapter': 0},
        {'module': 'Easton', 'key': ''},
        {'module': 'Easton', 'key': 'NINEVEH'},
        {'book': 'John', 'chapter': 3, 'verse': 'x'}]))
    assert [b['label'] for b in bookmarks.get_all()] == ['NINEVEH', 'John 3']


def test_add_and_remove_say_when_the_disk_refused(isolated, monkeypatch):
    bookmarks.add('John', 3)

    def full(*_a):
        raise OSError('disk full')
    monkeypatch.setattr(bookmarks.os, 'replace', full)
    assert bookmarks.add('Acts', 2) is False
    assert bookmarks.remove(0) is None


# ── The window's side ───────────────────────────────────────────────────────

def _window(places):
    import types
    from window import BibleWindow
    win = types.SimpleNamespace(toasts=[], places_here=lambda: places,
                                bookmarks_changed=lambda: None,
                                _bookmarks_gone=[], _bookmark_toast=None,
                                _bookmark_btn=None)
    win._toast = win.toasts.append
    win._add_toast = lambda t: win.toasts.append(t.get_title())
    for name in ('_bookmark_here', 'save_bookmark', 'remove_bookmark',
                 '_on_undo_bookmarks', '_on_bookmark_toast_gone'):
        setattr(win, name, types.MethodType(getattr(BibleWindow, name), win))
    return win


def test_the_shortcut_saves_the_nearest_place_and_then_removes_it(isolated):
    win = _window([bookmarks.place('Romans', 8, 28),
                   bookmarks.place('Romans', 8)])
    win._bookmark_here()
    assert [b['label'] for b in bookmarks.get_all()] == ['Romans 8:28']
    win._bookmark_here()
    assert bookmarks.get_all() == []
    assert win.toasts == ['Bookmarked Romans 8:28', 'Bookmark removed']


def test_nothing_to_bookmark_is_said(isolated):
    win = _window([])
    win._bookmark_here()
    assert bookmarks.get_all() == []
    assert win.toasts == ['There is nothing here to bookmark']


def test_a_failed_save_does_not_say_bookmarked(isolated, monkeypatch):
    win = _window([bookmarks.place('Romans', 8)])
    monkeypatch.setattr(bookmarks, '_save', lambda _d: False)
    win._bookmark_here()
    assert win.toasts == []


def test_undo_puts_back_every_removal_where_it_was(isolated):
    for book in ('Genesis', 'Exodus', 'Ruth', 'John'):
        bookmarks.add(book, 1)
    before = bookmarks.get_all()
    win = _window([])
    win.remove_bookmark(1)
    win.remove_bookmark(0)
    assert win.toasts == ['Bookmark removed', '2 bookmarks removed']
    win._on_undo_bookmarks(None)
    assert bookmarks.get_all() == before


def test_undo_does_not_double_a_bookmark_saved_again(isolated):
    here = bookmarks.place('Romans', 8, 28)
    win = _window([here])
    win._bookmark_here()
    win._bookmark_here()
    win._bookmark_here()
    assert win._bookmarks_gone == []
    win._on_undo_bookmarks(None)
    bookmarks.restore(0, here)
    assert bookmarks.get_all() == [here]


def test_undo_after_a_new_bookmark_keeps_the_order(isolated):
    for chapter in (1, 2, 3):
        bookmarks.add('Isaiah', chapter)
    win = _window([])
    win.remove_bookmark(1)
    win.save_bookmark(bookmarks.place('Ruth', 1))
    win._on_undo_bookmarks(None)
    assert [b['label'] for b in bookmarks.get_all()] == [
        'Ruth 1', 'Isaiah 3', 'Isaiah 2', 'Isaiah 1']
