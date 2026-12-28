"""OverlayManager logic: jump parsing + overlay mutual-exclusion (no real UI).

_parse_jump is pure (BOOKS + versification); _close_other_overlays is exercised
against fake split/revealer widgets that record their visibility calls."""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import overlays


class _Split:
    def __init__(self):
        self.shown = None

    def set_show_sidebar(self, v):
        self.shown = v


class _Revealer:
    def __init__(self):
        self.revealed = None

    def set_reveal_child(self, v):
        self.revealed = v


def _mgr():
    # _parse_ref reads the window's book list, which follows the modules in
    # the open panes — a 66-book pair here, which is what these cases are
    # about. _book_module answers for the appendix only.
    import window
    win = types.SimpleNamespace(
        _menu_split=_Split(), _search_split=_Split(),
        _jump_revealer=_Revealer(),
        nav_books=lambda: window.BOOKS,
        _book_module=lambda _b: None)
    return overlays.OverlayManager(win)


def test_close_other_overlays_keeps_only_the_named_one():
    m = _mgr()
    m._close_other_overlays(keep='search')
    assert m._win._menu_split.shown is False
    assert m._win._jump_revealer.revealed is False
    assert m._win._search_split.shown is None  # untouched — it's the kept one


def test_close_other_overlays_none_closes_all_three():
    m = _mgr()
    m._close_other_overlays()
    assert m._win._menu_split.shown is False
    assert m._win._search_split.shown is False
    assert m._win._jump_revealer.revealed is False


def test_parse_jump_exact_beats_prefix():
    m = _mgr()
    # "Job" must not silently become "Joshua".
    assert m._parse_jump('Job')[0] == 'Job'
    assert m._parse_jump('Job 5')[:2] == ('Job', 5)


def test_parse_jump_chapter_and_verse():
    m = _mgr()
    assert m._parse_jump('John 3:16') == ('John', 3, 16)
    assert m._parse_jump('John 3')[2] is None


def test_parse_jump_prefix_and_clamp():
    m = _mgr()
    # Prefix match; chapter beyond the book clamps to its last.
    assert m._parse_jump('Gen')[0] == 'Genesis'
    b, ch, _v = m._parse_jump('Genesis 999')
    assert b == 'Genesis' and ch == 50


def test_parse_jump_rejects_junk():
    m = _mgr()
    assert m._parse_jump('') is None
    assert m._parse_jump('Zzznotabook') is None


# ── Reading mode ─────────────────────────────────────────────────────────────

class _Vis:
    def __init__(self, v=True):
        self.visible = v

    def set_visible(self, v):
        self.visible = v


class _Reveal:
    def __init__(self, revealed=False):
        self.revealed = revealed

    def set_reveal_child(self, v):
        self.revealed = v

    def get_reveal_child(self):
        return self.revealed

    def set_show_sidebar(self, v):
        self.revealed = v


class _Pane:
    def __init__(self):
        self._toolbar = _Vis()
        self.strips = 0

    def _animate_page_strip(self):
        self.strips += 1


def _reading_mgr():
    calls = []
    win = types.SimpleNamespace(
        _header=_Vis(), pane1=_Pane(), pane2=_Pane(),
        _menu_split=_Reveal(), _search_split=_Reveal(),
        _jump_revealer=_Reveal(), _crossref_revealer=_Reveal(),
        _exit_reading_revealer=_Reveal(),
        _dismiss_today=lambda animate=True: calls.append('dismiss_today'),
        _toast=lambda msg: calls.append(('toast', msg)))
    return overlays.OverlayManager(win), calls


def test_set_reading_mode_on_hides_chrome_and_overlays():
    m, calls = _reading_mgr()
    m._set_reading_mode(True)
    assert m._reading_mode is True
    assert m._win._header.visible is False
    assert m._win.pane1._toolbar.visible is False
    assert m._win.pane2._toolbar.visible is False
    assert m._win.pane1.strips == 1 and m._win.pane2.strips == 1
    # Floating panels dismissed; entering is "an action" so Today goes too.
    assert m._win._menu_split.revealed is False
    assert m._win._crossref_revealer.revealed is False
    assert 'dismiss_today' in calls
    assert any(c[0] == 'toast' for c in calls if isinstance(c, tuple))


def test_set_reading_mode_off_restores_header():
    m, _ = _reading_mgr()
    m._set_reading_mode(True)
    m._set_reading_mode(False, toast=False)
    assert m._reading_mode is False
    assert m._win._header.visible is True


def test_reading_motion_noop_when_not_in_reading_mode():
    m, _ = _reading_mgr()
    m._on_reading_mouse_motion(None, 0, 5)
    assert m._reading_hover_timer is None


def test_reading_motion_arms_timer_in_trigger_zone(monkeypatch):
    m, _ = _reading_mgr()
    m._reading_mode = True
    monkeypatch.setattr(overlays.GLib, 'timeout_add', lambda ms, fn: 4242)
    m._on_reading_mouse_motion(None, 0, m._READING_TRIGGER_ZONE_PX - 1)
    assert m._reading_hover_timer == 4242


def test_parse_jump_takes_the_name_the_reader_is_shown(monkeypatch):
    """The jump bar matched canonical English only, so «Бытие 3» — the very
    name in the book picker two inches away — flashed red for every reader
    but the English one. The English name stays the key; the shown name is
    just another way in."""
    import overlays
    ru = {'Genesis': 'Бытие', 'John': 'От Иоанна', '1 John': '1-е Иоанна',
          '1 Samuel': '1-я Царств', 'Job': 'Иов', 'Joshua': 'Иисус Навин'}
    monkeypatch.setattr(overlays, 'book_label', lambda n: ru.get(n, n))
    m = _mgr()
    assert m._parse_jump('Бытие 3')[:2] == ('Genesis', 3)
    assert m._parse_jump('Быт')[0] == 'Genesis'          # prefix, localized
    assert m._parse_jump('Иоанна 3:16') == ('John', 3, 16)   # contains
    assert m._parse_jump('Genesis 3')[:2] == ('Genesis', 3)  # English still works


def test_parse_jump_contains_never_outranks_an_exact_name(monkeypatch):
    """The contains pass is last for a reason: «Иов» is a whole book name and
    must not lose to a book that merely contains it."""
    import overlays
    ru = {'Job': 'Иов', 'Joshua': 'Иисус Навин', 'Genesis': 'Бытие'}
    monkeypatch.setattr(overlays, 'book_label', lambda n: ru.get(n, n))
    m = _mgr()
    assert m._parse_jump('Иов')[0] == 'Job'
    assert m._parse_jump('Job')[0] == 'Job'


def test_match_book_knows_the_short_names_bibles_print(monkeypatch):
    """«Ин 3:16» went to Joshua, whose name has those letters, «Ис» to
    Exodus, and «1 Кор» nowhere, because the shown name begins «1-е»."""
    import pathlib

    import overlays
    import window
    where = pathlib.Path(__file__).parent.parent / 'po'
    said = {
        'ru': {'Ин': 'John', 'Мф.': 'Matthew', 'Мк': 'Mark', 'Лк': 'Luke', 'Ис': 'Isaiah',
               'Исх': 'Exodus', '1 Кор': '1 Corinthians', '1-е Кор': '1 Corinthians',
               '1 Коринфянам': '1 Corinthians', '3 Цар': '1 Kings', '2 Ин': '2 John',
               'Псалом': 'Psalms', 'Иоанна': 'John', 'Иак': 'James', 'Нав': 'Joshua',
               'Флп': 'Philippians', 'Флм': 'Philemon', 'Иуд': 'Jude'},
        'es': {'Mc': 'Mark', 'Lc': 'Luke', 'Hch': 'Acts', 'Stg': 'James', 'Ez': 'Ezekiel',
               'Esd': 'Ezra', 'Jud': 'Jude', 'Jue': 'Judges', '1 Ts': '1 Thessalonians',
               'Dn': 'Daniel', 'Jn': 'John', 'Salmo': 'Psalms'},
        'en': {'Dt': 'Deuteronomy', 'Dn': 'Daniel', 'Jud': 'Judges', 'Ez': 'Ezra',
               'Mk': 'Mark', '1 Pt': '1 Peter', 'Ps.': 'Psalms',
               'Song of Songs': 'Song of Solomon'},
    }
    for lang, names in said.items():
        words = _po(where / f'{lang}.po') if lang != 'en' else {}
        monkeypatch.setattr(overlays, 'current_language', lambda lang=lang: lang)
        monkeypatch.setattr(overlays, 'book_label', lambda n, words=words: words.get(n, n))
        for name, book in names.items():
            query = name.lower().replace(' ', '')
            assert overlays.match_book(query, window.BOOKS) == book, (lang, name)
        # and every book by the name the picker shows
        for b in window.BOOKS:
            assert overlays.match_book(
                words.get(b, b).lower().replace(' ', ''), window.BOOKS) == b, (lang, b)


def _po(path):
    import re
    return dict(re.findall(r'(?<!")\nmsgid "([^"]+)"\nmsgstr "([^"]+)"', path.read_text('utf-8')))
