"""Regression tests for startup performance and stability invariants:
lazy imports, SWORD single-verse / metadata / deuterocanon fast paths,
lightweight index holders, deferred hidden-pane loading, and direct URI load."""

import types

import content
import main
import navigation
import search_provider
import sword_bridge
import window


class _FakeMod:
    def __init__(self, mtype='Biblical Texts', v11n='KJV',
                 cat='', feat='', osis_books=()):
        self._type = mtype
        self._v11n = v11n
        self._cat = cat
        self._feat = feat
        self._books = set(osis_books)
        self.has_entry_calls = 0

    def getType(self):
        return self._type

    def getConfigEntry(self, key):
        if key == 'Versification':
            return self._v11n
        if key == 'Category':
            return self._cat
        if key == 'Feature':
            return self._feat
        return None

    def hasEntry(self, vk):
        self.has_entry_calls += 1
        return str(vk.getOSISRef()).split('.')[0] in self._books


class _FakeMgr:
    def __init__(self, mods):
        self._mods = mods
        self.get_module_calls = 0

    def getModules(self):
        return self._mods

    def getModule(self, name):
        self.get_module_calls += 1
        return self._mods.get(name)


def test_sword_metadata_caches_per_mgr_and_refreshes_on_swap(monkeypatch):
    mgr1 = _FakeMgr({
        'KJV': _FakeMod('Biblical Texts'),
        'SME': _FakeMod('Generic Books', cat='Daily Devotional'),
    })
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: mgr1)

    assert sword_bridge.module_names() == ['KJV', 'SME']
    assert sword_bridge.module_type('KJV') == 'Biblical Texts'
    assert sword_bridge.is_devotional_module('SME') is True
    calls_after_first = mgr1.get_module_calls

    # Repeated queries hit the cache instead of crossing SWIG again.
    assert sword_bridge.module_type('KJV') == 'Biblical Texts'
    assert sword_bridge.is_devotional_module('SME') is True
    assert mgr1.get_module_calls == calls_after_first

    # Swapping mgr() automatically invalidates the metadata caches.
    mgr2 = _FakeMgr({'ESV': _FakeMod('Biblical Texts')})
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: mgr2)
    assert sword_bridge.module_names() == ['ESV']
    assert sword_bridge.module_type('KJV') is None
    assert sword_bridge.is_devotional_module('SME') is False


def test_has_any_deuterocanon_fast_paths_and_short_circuits(monkeypatch):
    kjv = _FakeMod('Biblical Texts', v11n='KJV')
    mt = _FakeMod('Biblical Texts', v11n='MT')
    kjva = _FakeMod('Biblical Texts', v11n='KJVA',
                    osis_books={'Tob', 'Jdt', 'Wis', 'Sir', '1Macc'})
    mgr = _FakeMgr({'KJV': kjv, 'MT': mt, 'KJVA': kjva})
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: mgr)
    sword_bridge._module_dc.clear()

    assert sword_bridge.has_any_deuterocanon('KJV') is False
    assert sword_bridge.has_any_deuterocanon('MT') is False
    assert kjv.has_entry_calls == 0
    assert mt.has_entry_calls == 0

    # KJVA holds Tobit (the first book in DEUTEROCANON), so has_any_deuterocanon
    # short-circuits after a single probe rather than checking all 17 books.
    assert sword_bridge.has_any_deuterocanon('KJVA') is True
    assert kjva.has_entry_calls == 1
    assert sword_bridge.has_any_deuterocanon('KJVA') is True
    assert kjva.has_entry_calls == 1


def test_load_verse_reads_from_chapter_cache_without_re_rendering(monkeypatch):
    key = ('TESTMOD', 'Psalms', 23)
    monkeypatch.setitem(
        sword_bridge._cache, key,
        [(0, 'A Psalm of David'), (1, 'The LORD is my shepherd'), (2, 'He maketh me')])
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: (_ for _ in ()).throw(AssertionError('should not hit SWMgr')))

    assert sword_bridge.load_verse('TESTMOD', 'Psalms', 23, 0) == 'The LORD is my shepherd'
    assert sword_bridge.load_verse('TESTMOD', 'Psalms', 23, 2) == 'He maketh me'
    assert sword_bridge.load_verse('TESTMOD', 'Psalms', 23, 99) is None


def test_content_load_verse_uses_fast_path_and_respects_patched_load_chapter(monkeypatch):
    called = []
    monkeypatch.setattr(
        sword_bridge, 'load_verse',
        lambda m, b, c, v=1: (called.append((m, b, c, v)), 'In the beginning')[1])
    assert content.load_verse('KJVA', 'Genesis', 1, 1) == 'In the beginning'
    assert called == [('KJVA', 'Genesis', 1, 1)]

    # When a caller or test patches content.load_chapter, load_verse falls back to it.
    monkeypatch.setattr(
        content, 'load_chapter',
        lambda m, b, c: [(1, 'Patched verse 1'), (2, 'Patched verse 2')])
    assert content.load_verse('KJVA', 'Genesis', 1, 2) == 'Patched verse 2'


def test_index_holder_tracks_model_and_selection():
    class _Model:
        def __init__(self, items):
            self._items = list(items)

        def get_n_items(self):
            return len(self._items)

        def get_string(self, i):
            return self._items[i]

    holder = window._IndexHolder(_Model(['Genesis', 'Exodus', 'Leviticus']))
    assert holder.get_selected() == 0
    holder.set_selected(2)
    assert holder.get_selected() == 2
    # Out-of-range selection is ignored cleanly.
    holder.set_selected(99)
    assert holder.get_selected() == 2
    # Replacing the model resets selection to 0.
    holder.set_model(_Model(['Genesis']))
    assert holder.get_selected() == 0
    assert holder.get_model().get_n_items() == 1


def test_lazy_module_getattr_exposes_expected_symbols():
    assert main.BibleWindow is window.BibleWindow
    assert hasattr(window, 'AnnotationsWindow')
    assert search_provider.content is content


def test_single_pane_defers_hidden_pane2_load_and_uri_skips_positions(monkeypatch):
    import module_positions

    class _FakePane:
        def __init__(self, module, visible):
            self.module = module
            self._visible = visible
            self.loads = []
            self.verse_loads = []
            self.veiled = False
            self._restore_top_verse = None
            self._deferred_initial_load = False
            self._window_book = 'Genesis'
            self._window_chapter = 1
            self._window_target_verse = None
            self._sync_btn = types.SimpleNamespace(get_active=lambda: False)
            self.book = 'Genesis'
            self.chapter = 1

        def get_visible(self):
            return self._visible

        def load_reference(self, book, chapter):
            self.loads.append((book, chapter))

        def load_reference_at_verse(self, book, chapter, verse):
            self.verse_loads.append((book, chapter, verse))

        def veil_opening(self):
            self.veiled = True

        def reading_verse(self):
            return None

    class _FakeModel:
        def __init__(self, items):
            self._items = list(items)

        def get_n_items(self):
            return len(self._items)

        def get_string(self, i):
            return self._items[i]

    from gi.repository import Gtk
    monkeypatch.setattr(Gtk.StringList, 'new', staticmethod(_FakeModel))
    monkeypatch.setattr(sword_bridge, 'chapter_count_in', lambda m, b: 150)
    monkeypatch.setattr(module_positions, 'get_verse_position', lambda m, b, c: 42)

    p1 = _FakePane('KJVA', visible=True)
    p2 = _FakePane('MHCC', visible=False)
    win = types.SimpleNamespace(
        pane1=p1,
        pane2=p2,
        book_drop=window._IndexHolder(_FakeModel(window.BOOKS)),
        chapter_drop=window._IndexHolder(_FakeModel(['1'])),
        _today_suppress=True,
    )
    nav = navigation.NavigationController(win)
    nav._current_loc = ('Psalms', 119)
    nav.nav_books = lambda: window.BOOKS
    nav._book_module = lambda b: 'KJVA'
    nav._update_ref_label = lambda b, c: None
    nav._push_recent = lambda b, c: None
    nav._update_nav_btns = lambda: None

    # Normal single-pane startup: pane1 loads + restores v42; hidden pane2 defers.
    nav._load_all_panes()
    assert p1.loads == [('Psalms', 119)]
    assert p1._restore_top_verse == 42
    assert p1.veiled is True
    assert p2.loads == []
    assert p2._deferred_initial_load is True
    assert (p2._window_book, p2._window_chapter) == ('Psalms', 119)

    # Subsequent _go_to while pane2 is still hidden & deferred keeps deferring.
    nav._go_to('John', 3, 16, record=False)
    assert p1.verse_loads == [('John', 3, 16)]
    assert p2.verse_loads == []
    assert (p2._window_book, p2._window_chapter, p2._window_target_verse) == ('John', 3, 16)

    # Direct URI startup without verse: does not restore stale module_positions.
    p1b = _FakePane('KJVA', visible=True)
    p2b = _FakePane('MHCC', visible=True)
    win.pane1, win.pane2 = p1b, p2b
    nav._current_loc = ('John', 3)
    nav._load_all_panes(target_verse=None, from_uri=True)
    assert p1b.loads == [('John', 3)]
    assert p1b._restore_top_verse is None
    assert p2b.loads == [('John', 3)]
    assert p2b._restore_top_verse is None
