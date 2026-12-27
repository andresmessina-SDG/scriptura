"""verse_numbering: the verses SWORD's tables leave out or misplace."""
import pytest

import dictionary_lookup
import lexicon_entries
import sword_bridge
import verse_articles
import verse_numbering as vn

HEBREW_BOOKS = sword_bridge._ALL_BOOKS[:39]


class _Mod:
    """A module's .conf, and which verses of it hold text."""

    def __init__(self, v11n='KJV', lang='en', empty=()):
        self.conf = {'Versification': v11n, 'Lang': lang}
        self.empty = set(empty)

    def getConfigEntry(self, key):
        return self.conf.get(key)

    def getType(self):
        return 'Biblical Texts'

    def setKey(self, vk):
        self.at = (sword_bridge._book_name(vk), vk.getChapter(), vk.getVerse())

    def getRawEntry(self):
        return '<p></p>' if self.at in self.empty else 'texto'


@pytest.fixture
def bibles(monkeypatch):
    padding = [(b, c, end + 1) for (b, c), end in vn.TELLING_ENDS.items()]
    mods = {'Reina': _Mod(lang='es', empty=padding),
            'Moderna': _Mod(lang='es'),
            'King': _Mod(),
            'Hebrew': _Mod('MT', 'hbo'),
            'Russian': _Mod('Synodal', 'ru'),
            'Latin': _Mod('Vulg', 'la')}
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: type(
        'Mgr', (), {'getModule': lambda self, name: mods.get(name)})())
    for cache in ('_book_maps', '_line_maps', '_reina_valera'):
        monkeypatch.setattr(sword_bridge, cache, {})


def test_the_old_reina_valera_is_known_by_its_empty_verses(bibles):
    """Its .conf says KJV."""
    assert sword_bridge._module_v11n('Reina') == vn.REINA_VALERA
    assert sword_bridge._module_v11n('Moderna') is None
    assert sword_bridge._module_v11n('King') is None


@pytest.mark.parametrize('module, printed, kjv', [
    ('Reina', ('Numbers', 30, 2), ('Numbers', 30, 1)),
    ('Reina', ('1 Samuel', 24, 1), ('1 Samuel', 23, 29)),
    ('Reina', ('Job', 39, 4), ('Job', 39, 1)),
    ('Reina', ('Job', 40, 1), ('Job', 40, 6)),
    ('Reina', ('Hosea', 12, 2), ('Hosea', 12, 1)),
    ('Reina', ('John', 3, 16), ('John', 3, 16)),
    ('Russian', ('1 Samuel', 24, 2), ('1 Samuel', 24, 1)),
    ('Russian', ('Isaiah', 3, 25), ('Isaiah', 3, 26)),
    ('Hebrew', ('Jonah', 2, 1), ('Jonah', 1, 17)),
    ('Hebrew', ('Joel', 4, 1), ('Joel', 3, 1)),
    ('Hebrew', ('Malachi', 3, 19), ('Malachi', 4, 1)),
    ('Hebrew', ('Psalms', 51, 3), ('Psalms', 51, 1)),
    ('Hebrew', ('Psalms', 23, 1), ('Psalms', 23, 1)),
    ('Latin', ('1 Samuel', 21, 5), ('1 Samuel', 21, 5)),
    ('Latin', ('1 Samuel', 24, 1), ('1 Samuel', 23, 29)),
])
def test_a_verse_finds_its_place_and_its_way_back(bibles, module, printed, kjv):
    assert sword_bridge.module_ref_to_app(module, *printed) == kjv
    assert sword_bridge.module_ref(module, *kjv) == printed


def test_a_half_verse_opens_at_its_first_half(bibles):
    """The Reina-Valera's 1 Kings 22:43 and 44 are the King James's 43."""
    assert sword_bridge.module_ref_to_app('Reina', '1 Kings', 22, 44) == (
        '1 Kings', 22, 43)
    assert sword_bridge.module_ref('Reina', '1 Kings', 22, 43) == (
        '1 Kings', 22, 43)


@pytest.mark.parametrize('module, books', [
    ('Reina', sword_bridge._ALL_BOOKS), ('Hebrew', HEBREW_BOOKS)])
def test_every_printed_verse_is_on_one_page(bibles, module, books):
    v11n = sword_bridge._module_v11n(module)
    for book in books:
        shown = []
        for ch in range(1, sword_bridge.chapter_count(book) + 1):
            lines = sword_bridge.chapter_lines(module, book, ch)
            _b, own = sword_bridge.mapped_chapter(module, book, ch) or (book, ch)
            shown += [ln[2:] for ln in lines] if lines else [
                (own, v) for v in
                range(1, sword_bridge._v11n_verse_max(v11n, book, own) + 1)]
        assert shown == sorted(set(shown)), book
        assert {c for c, _v in shown} == set(range(1, shown[-1][0] + 1)), book


def test_a_long_verse_names_all_it_holds(bibles):
    assert sword_bridge.app_refs('Reina', 'Job', 39, 30) == [
        ('Job', 39, 27), ('Job', 39, 28), ('Job', 39, 29), ('Job', 39, 30),
        *(('Job', 40, v) for v in range(1, 6))]
    assert sword_bridge.app_refs('Reina', 'Jonah', 2, 10) == [
        ('Jonah', 2, 9), ('Jonah', 2, 10)]
    assert sword_bridge.app_refs('King', 'Job', 39, 30) == [('Job', 39, 30)]


def test_the_verse_that_ends_a_chapter_from_the_next_one(bibles):
    """Hebrew 1 Samuel 21:1, 'And he arose and departed', ends 20:42."""
    lines = sword_bridge.chapter_lines('Hebrew', '1 Samuel', 20)
    assert lines[-1] == (43, '1 Samuel', 21, 1)
    assert sword_bridge.chapter_lines('Hebrew', '1 Samuel', 21)[0][3] == 2


def test_psalm_151_does_not_end_psalm_150(bibles):
    assert sword_bridge.chapter_lines('Russian', 'Psalms', 150) is None


def test_the_doxology_of_romans_stays_in_chapter_14(bibles):
    assert sword_bridge.mapped_chapter('Russian', 'Romans', 14) is None


@pytest.mark.parametrize('v11n', ['Segond', 'Calvin', 'DarbyFr'])
def test_revelation_is_never_asked_of_sword(v11n):
    """Asking for 13:1 ends the program. Every numbered book is asked."""
    assert sword_bridge._map_ref('Revelation', 13, 1, v11n) is None
    assert sword_bridge._map_ref('3 John', 1, 1, v11n) == ('3 John', 1, 1)


def test_a_book_the_system_lacks_is_not_genesis(bibles):
    assert sword_bridge._map_ref('1 Corinthians', 3, 1, 'MT') is None
    assert sword_bridge.module_ref_to_app('Russian', 'Daniel', 3, 24) == (
        'Daniel', 3, 24)
    assert verse_articles._to_app('Synodal', ('Daniel', 13, 5)) == (
        'Daniel', 13, 5)


@pytest.mark.parametrize('number, words', [
    ('G1418', 'used only in composition as a prefix; hard'),
    ('G4452', 'See G3369, G3380, G3764, G3768, G4455.'),
    ('G4458', 'somehow or anyhow'),
    ('G5600', 'the subjunctive of G1510')])
def test_an_entry_the_module_leaves_out(monkeypatch, number, words):
    """SWORD answers with the entry next to it."""
    import lexicon_data
    import open_data
    monkeypatch.setattr(lexicon_data, 'lookup_brief', lambda _n: None)
    monkeypatch.setattr(open_data, 'lookup_dodson', lambda _n: None)
    monkeypatch.setattr(sword_bridge, 'module_names', lambda: ['StrongsGreek'])
    neighbour = type('Neighbour', (), {
        'setKeyText': lambda self, _k: None,
        'getKeyText': lambda self: '04457',
        'getRawEntry': lambda self: '<def>another word</def>'})()
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: type(
        'Mgr', (), {'getModule': lambda self, _name: neighbour})())
    monkeypatch.setattr(dictionary_lookup, '_strongs_cache',
                        type(dictionary_lookup._strongs_cache)())
    entry = dictionary_lookup.lookup_strong(number)
    assert words in entry and 'another word' not in entry
    assert dictionary_lookup.lookup_strong('G9999') is None
    assert len(lexicon_entries.LEFT_OUT) == 4
