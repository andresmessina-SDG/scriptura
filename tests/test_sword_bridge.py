"""Tests for sword_bridge.py — focused on the pure-Python helpers that do
not touch the SWORD library (OSIS parsing, TSK cross-ref text parsing,
.conf file parsing, morphology decoders). The import path requires the
`Sword` Python binding to be installed, but no SWMgr is created during
these tests."""

import types

import pytest

import crossref_sources
import dictionary_lookup
import genbooks
import module_search
import module_store
import sword_bridge
import word_morphology


# ── parse_osis_ref ───────────────────────────────────────────────────────────

def test_parse_osis_ref_plain():
    assert sword_bridge.parse_osis_ref('Eph.1.3') == ('Ephesians', 1, 3)


def test_parse_osis_ref_with_bible_prefix():
    assert sword_bridge.parse_osis_ref('Bible:Eph.1.3') == ('Ephesians', 1, 3)


def test_parse_osis_ref_with_extra_path_segments():
    # OSIS allows more parts (e.g. word-level); we use the first three.
    assert sword_bridge.parse_osis_ref('Eph.1.3.4') == ('Ephesians', 1, 3)


def test_parse_osis_ref_unknown_book():
    assert sword_bridge.parse_osis_ref('Bogus.1.1') is None


def test_parse_osis_ref_too_few_parts():
    assert sword_bridge.parse_osis_ref('Eph.1') is None


def test_parse_osis_ref_non_numeric():
    assert sword_bridge.parse_osis_ref('Eph.one.three') is None


def test_osis_books_table_covers_canon():
    # Spot-check: every English book name should appear at least once.
    canon_books = {
        'Genesis', 'Exodus', 'Psalms', 'Isaiah', 'Matthew',
        'Romans', 'Hebrews', 'Revelation', '1 Corinthians', '1 John',
    }
    mapped = set(sword_bridge._OSIS_BOOKS.values())
    assert canon_books.issubset(mapped)


# ── _parse_cross_ref_text — TSK-style parsing ────────────────────────────────

def test_parse_cross_ref_text_simple_list():
    refs = crossref_sources._parse_cross_ref_text('Ge 1:2; Ps 33:6')
    # (book, chapter, verse, label)
    books_chapters_verses = [(r[0], r[1], r[2]) for r in refs]
    assert ('Genesis', 1, 2) in books_chapters_verses
    assert ('Psalms', 33, 6) in books_chapters_verses


def test_parse_cross_ref_text_same_book_chapter_continuation():
    # "Ps 33:6; 136:5" — second ref shares the book from the first.
    refs = crossref_sources._parse_cross_ref_text('Ps 33:6; 136:5')
    assert ('Psalms', 33, 6) in [(r[0], r[1], r[2]) for r in refs]
    assert ('Psalms', 136, 5) in [(r[0], r[1], r[2]) for r in refs]


def test_parse_cross_ref_text_hyphen_range_emits_each_verse():
    # "1Jn 5:7-8" → both v7 and v8 appear.
    refs = crossref_sources._parse_cross_ref_text('1Jn 5:7-8')
    verses = sorted({r[2] for r in refs if r[0] == '1 John' and r[1] == 5})
    assert verses == [7, 8]


def test_parse_cross_ref_text_en_dash_range_also_supported():
    refs = crossref_sources._parse_cross_ref_text('Ge 1:1–3')
    verses = sorted({r[2] for r in refs if r[0] == 'Genesis' and r[1] == 1})
    assert verses == [1, 2, 3]


def test_parse_cross_ref_text_range_capped_to_prevent_runaway():
    # 1-500 would otherwise emit 500 refs. Implementation caps at 200.
    refs = crossref_sources._parse_cross_ref_text('Ps 119:1-500')
    psalm119 = [r for r in refs if r[0] == 'Psalms' and r[1] == 119]
    assert len(psalm119) <= 200


def test_parse_cross_ref_text_comma_extras():
    refs = crossref_sources._parse_cross_ref_text('Ge 1:1, 3, 5')
    verses = sorted({r[2] for r in refs if r[0] == 'Genesis' and r[1] == 1})
    assert verses == [1, 3, 5]


def test_parse_cross_ref_text_bare_verses_continue_in_same_chapter():
    # After "Ge 1:1", a bare "3" should be Ge 1:3.
    refs = crossref_sources._parse_cross_ref_text('Ge 1:1; 3')
    assert ('Genesis', 1, 1) in [(r[0], r[1], r[2]) for r in refs]
    assert ('Genesis', 1, 3) in [(r[0], r[1], r[2]) for r in refs]


def test_parse_cross_ref_text_unknown_abbrev_skipped():
    refs = crossref_sources._parse_cross_ref_text('Zzz 1:1; Ge 1:1')
    # Zzz silently dropped; Ge is found.
    assert ('Genesis', 1, 1) in [(r[0], r[1], r[2]) for r in refs]


def test_parse_cross_ref_text_empty_string():
    assert crossref_sources._parse_cross_ref_text('') == []


def test_parse_cross_ref_text_compact_abbrev():
    # "1Co 3:16" — no space between digit prefix and abbrev.
    refs = crossref_sources._parse_cross_ref_text('1Co 3:16')
    assert ('1 Corinthians', 3, 16) in [(r[0], r[1], r[2]) for r in refs]


def test_cross_ref_abbrevs_table_covers_common_books():
    # Spot-check the abbreviation map.
    expected = {'ge': 'Genesis', 'ps': 'Psalms', '1co': '1 Corinthians',
                '1jn': '1 John', 'rev': 'Revelation'}
    for k, v in expected.items():
        assert crossref_sources._CROSS_REF_ABBREVS.get(k) == v


# ── decode_robinson — Greek morphology ───────────────────────────────────────

def test_decode_robinson_none_input():
    assert word_morphology.decode_robinson(None) is None
    assert word_morphology.decode_robinson('') is None


def test_decode_robinson_no_prefix_returns_none():
    assert word_morphology.decode_robinson('V-PAI-3S') is None


def test_decode_robinson_verb_present_active_indicative():
    # V-PAI-3S = Verb · Present · Active · Indicative · 3rd Person · Singular
    result = word_morphology.decode_robinson('robinson:V-PAI-3S')
    assert result is not None
    assert 'Verb' in result
    assert 'Present' in result
    assert 'Active' in result
    assert 'Indicative' in result


def test_decode_robinson_verb_second_aorist_prefix():
    # 2A prefix: 2nd Aorist
    result = word_morphology.decode_robinson('robinson:V-2AAI-3S')
    assert result is not None
    assert '2' in result and 'Aorist' in result


def test_decode_robinson_participle_with_case_number_gender():
    # V-PAP-NSM = Verb · Present · Active · Participle · Nom · Sg · Masc
    result = word_morphology.decode_robinson('robinson:V-PAP-NSM')
    assert 'Participle' in result
    assert 'Nominative' in result
    assert 'Singular' in result
    assert 'Masculine' in result


def test_decode_robinson_noun_case_number_gender():
    # N-GSM = Noun · Genitive · Singular · Masculine
    result = word_morphology.decode_robinson('robinson:N-GSM')
    assert 'Noun' in result
    assert 'Genitive' in result
    assert 'Singular' in result
    assert 'Masculine' in result


def test_decode_robinson_negative_particle_is_not_nominative():
    # PRT-N = negative particle (μή, οὐ). The -N suffix on a caseless part
    # of speech is a qualifier, not a case — this used to decode as
    # 'Particle · Nominative'.
    result = word_morphology.decode_robinson('robinson:PRT-N')
    assert result == 'Particle · Negative'


def test_decode_robinson_indeclinable_suffixes():
    assert word_morphology.decode_robinson(
        'robinson:ADV-N') == 'Adverb · Negative'
    assert word_morphology.decode_robinson(
        'robinson:ADV-I') == 'Adverb · Interrogative'
    assert word_morphology.decode_robinson(
        'robinson:ADV-S') == 'Adverb · Superlative'
    assert word_morphology.decode_robinson(
        'robinson:CONJ-N') == 'Conjunction · Negative'
    assert word_morphology.decode_robinson(
        'robinson:COND-K') == 'Conditional · Crasis'


def test_decode_robinson_declinables_unaffected_by_suffix_fix():
    # The CNG path must still handle real cases — N starts a CNG triple
    # only on declinable parts of speech.
    result = word_morphology.decode_robinson('robinson:N-NSF')
    assert 'Nominative' in result and 'Feminine' in result


# ── decode_hebrew_morph — Hebrew morphology ──────────────────────────────────

def test_decode_hebrew_morph_none_input():
    assert word_morphology.decode_hebrew_morph(None) is None
    assert word_morphology.decode_hebrew_morph('') is None


def test_decode_hebrew_morph_basic_noun():
    # HNcms — Hebrew prefix + Noun (common, masculine, singular).
    # POS letters in OSHB are uppercase (N, V, A, P, R, S, T, etc.).
    result = word_morphology.decode_hebrew_morph('HNcms')
    assert result is not None
    assert 'Noun' in result
    assert 'Masculine' in result
    assert 'Singular' in result


def test_decode_hebrew_morph_with_prefix():
    # OSHM prefix variant should be handled.
    result = word_morphology.decode_hebrew_morph('oshm:HNcms')
    assert result is not None
    assert 'Noun' in result


def test_decode_hebrew_morph_multi_word():
    # Two morphs separated by space — joined with ' + '.
    result = word_morphology.decode_hebrew_morph('HNcms HNcfp')
    assert result is not None
    assert '+' in result
    # Both should be decoded as Noun.
    assert result.count('Noun') == 2


def test_decode_hebrew_morph_verb():
    # HVqp3ms — Hebrew + Verb (qal, perfect, 3rd person, masculine, singular).
    result = word_morphology.decode_hebrew_morph('HVqp3ms')
    assert result is not None
    assert 'Verb' in result
    assert 'Qal' in result


# ── _parse_conf — SWORD .conf file parsing ───────────────────────────────────

def test_parse_conf_basic(tmp_path):
    p = tmp_path / 'mod.conf'
    p.write_text(
        '[KJV]\n'
        'Description=King James Version\n'
        'Category=Biblical Texts\n'
        'Lang=en\n',
        encoding='utf-8',
    )
    info = module_store._parse_conf(str(p))
    assert info['name'] == 'KJV'
    assert info['description'] == 'King James Version'
    assert info['category'] == 'Biblical Texts'
    assert info['lang'] == 'en'


def test_parse_conf_strips_bom(tmp_path):
    p = tmp_path / 'mod.conf'
    p.write_bytes(
        '﻿[KJV]\nDescription=King James Version\n'.encode('utf-8'))
    info = module_store._parse_conf(str(p))
    # Without BOM stripping, name would be e.g. "﻿KJV".
    assert info['name'] == 'KJV'


def test_parse_conf_line_continuation(tmp_path):
    p = tmp_path / 'mod.conf'
    # Trailing backslash continues to the next line.
    p.write_text(
        '[MOD]\n'
        'Description=Part one \\\n'
        'and part two together\n',
        encoding='utf-8',
    )
    info = module_store._parse_conf(str(p))
    assert info['description'] == 'Part one and part two together'


def test_parse_conf_collects_features(tmp_path):
    p = tmp_path / 'mod.conf'
    p.write_text(
        '[MOD]\n'
        'Feature=StrongsNumbers\n'
        'Feature=Morphology\n',
        encoding='utf-8',
    )
    info = module_store._parse_conf(str(p))
    assert info['features'] == {'StrongsNumbers', 'Morphology'}


def test_parse_conf_missing_file_returns_empty(tmp_path):
    info = module_store._parse_conf(str(tmp_path / 'does_not_exist.conf'))
    assert info == {}


def test_parse_conf_ignores_unknown_keys(tmp_path):
    p = tmp_path / 'mod.conf'
    p.write_text(
        '[MOD]\n'
        'Description=A description\n'
        'GlobalOptionFilter=OSISFootnotes\n'
        'UnknownKey=ignored\n',
        encoding='utf-8',
    )
    info = module_store._parse_conf(str(p))
    assert 'description' in info
    # Unknown keys silently dropped.
    assert 'globaloptionfilter' not in info
    assert 'unknownkey' not in info


# ── module_has_footnotes ─────────────────────────────────────────────────────
# Stubbed mgr() — keeps this file's no-SWMgr contract while locking in the
# repeated-conf-key behavior: getConfigEntry returns only the FIRST
# GlobalOptionFilter line, so the probe must walk the full config map.

class _FakeConfigMod:
    """SWModule stand-in exposing just getConfigMap().items()."""
    def __init__(self, pairs):
        self._pairs = pairs

    def getConfigMap(self):
        pairs = self._pairs

        class _Map:
            def items(self):
                return list(pairs)
        return _Map()


def _patch_mgr(monkeypatch, mods):
    class _FakeMgr:
        def getModule(self, name):
            return mods.get(name)
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: _FakeMgr())


def test_module_has_footnotes_scans_all_repeated_filter_lines(monkeypatch):
    """A footnote filter declared after other filters must still be found
    (e.g. a conf listing UTF8GreekAccents first)."""
    mod = _FakeConfigMod([('GlobalOptionFilter', 'UTF8GreekAccents'),
                          ('GlobalOptionFilter', 'OSISFootnotes'),
                          ('Lang', 'grc')])
    _patch_mgr(monkeypatch, {'X': mod})
    assert sword_bridge.module_has_footnotes('X')


def test_module_has_footnotes_false_without_footnote_filter(monkeypatch):
    mod = _FakeConfigMod([('GlobalOptionFilter', 'OSISHeadings'),
                          ('GlobalOptionFilter', 'OSISScripref')])
    _patch_mgr(monkeypatch, {'X': mod})
    assert not sword_bridge.module_has_footnotes('X')


def test_module_has_footnotes_thml_and_gbf_variants(monkeypatch):
    _patch_mgr(monkeypatch, {
        'A': _FakeConfigMod([('GlobalOptionFilter', 'ThMLFootnotes')]),
        'B': _FakeConfigMod([('GlobalOptionFilter', 'GBFFootnotes')])})
    assert sword_bridge.module_has_footnotes('A')
    assert sword_bridge.module_has_footnotes('B')


def test_module_has_footnotes_missing_module(monkeypatch):
    _patch_mgr(monkeypatch, {})
    assert not sword_bridge.module_has_footnotes('Nope')


# ── Cross-versification mapping ──────────────────────────────────────────────
# Real VerseKey work (standalone — still no SWMgr), stubbed module config
# for the versification lookup.

class _FakeV11nMod:
    """SWModule stand-in exposing just the Versification config entry."""
    def __init__(self, v11n):
        self._v11n = v11n

    def getConfigEntry(self, key):
        return self._v11n if key == 'Versification' else None


@pytest.fixture
def v11n_mods(monkeypatch):
    _patch_mgr(monkeypatch, {'FakeVulg': _FakeV11nMod('Vulg'),
                             'FakeKJV': _FakeV11nMod('KJV'),
                             'FakeGerman': _FakeV11nMod('German')})
    monkeypatch.setattr(sword_bridge, '_book_maps', {})
    monkeypatch.setattr(sword_bridge, '_line_maps', {})


def test_map_ref_psalter_offset():
    assert sword_bridge._map_ref('Psalms', 23, 1, 'Vulg') == ('Psalms', 22, 1)


def test_map_ref_rejects_clamped_input():
    """VerseKey silently clamps bad references; the guard must catch that
    instead of mapping a different verse than the caller asked for."""
    assert sword_bridge._map_ref('Psalms', 999, 1, 'Vulg') is None


def test_mapped_chapter_psalter_offset(v11n_mods):
    assert sword_bridge.mapped_chapter('FakeVulg', 'Psalms', 23) == ('Psalms', 22)
    assert sword_bridge.mapped_chapter('FakeVulg', 'Psalms', 110) == ('Psalms', 109)


def test_mapped_chapter_merged_psalms_share_target(v11n_mods):
    """KJV Ps 9 and 10 are one Vulgate psalm — both anchor to it."""
    assert sword_bridge.mapped_chapter('FakeVulg', 'Psalms', 9) == ('Psalms', 9)
    assert sword_bridge.mapped_chapter('FakeVulg', 'Psalms', 10) == ('Psalms', 9)


def test_mapped_chapter_identity_book_unmapped(v11n_mods):
    """Genesis numbering agrees between KJV and Vulg — no map, no overhead."""
    assert sword_bridge.mapped_chapter('FakeVulg', 'Genesis', 1) is None


def test_mapped_chapter_kjv_module_unmapped(v11n_mods):
    assert sword_bridge.mapped_chapter('FakeKJV', 'Psalms', 23) is None


def test_mapped_chapter_no_tables_is_identity(v11n_mods):
    """The engine has no Joel reslice tables for German — positionFrom
    clamps instead of mapping, which must read as identity (unmapped),
    keeping today's module-space behavior for the whole book."""
    assert sword_bridge.mapped_chapter('FakeGerman', 'Joel', 2) is None


def test_chapter_count_mapped_book_uses_app_space(v11n_mods):
    assert sword_bridge.chapter_count('Psalms', 'FakeVulg') == 150


def test_map_target_verse_title_verse_shift(v11n_mods):
    """Vulgate psalms count the title as a verse: KJV Ps 9:1 is Vulg 9:2."""
    assert sword_bridge.map_target_verse('FakeVulg', 'Psalms', 9, 1) == 2


def test_map_target_verse_plain_offset(v11n_mods):
    assert sword_bridge.map_target_verse('FakeVulg', 'Psalms', 23, 4) == 4


def test_map_target_verse_falls_back(v11n_mods):
    assert sword_bridge.map_target_verse('FakeKJV', 'Psalms', 23, 4) == 4
    assert sword_bridge.map_target_verse('FakeVulg', 'Genesis', 1, 5) == 5
    assert sword_bridge.map_target_verse('FakeVulg', 'Psalms', 23, None) is None


# ── available_updates ────────────────────────────────────────────────────────

def test_available_updates_compares_catalogue_to_installed(monkeypatch):
    cat = [
        {'name': 'KJV', 'installed': True, 'version': '3.1'},
        {'name': 'ASV', 'installed': True, 'version': '1.0'},   # current
        {'name': 'WEB', 'installed': False, 'version': '9.9'},  # not installed
        {'name': 'Old', 'installed': True, 'version': ''},      # no version
    ]
    monkeypatch.setattr(module_store, 'list_available_modules', lambda: cat)
    monkeypatch.setattr(module_store, 'installed_version',
                        lambda n: {'KJV': '3.0', 'ASV': '1.0'}.get(n, ''))
    ups = module_store.available_updates()
    assert [(m['name'], old) for m, old in ups] == [('KJV', '3.0')]


def test_available_updates_without_catalogue_is_empty(monkeypatch):
    def no_catalogue():
        raise FileNotFoundError('no shadow dir')
    monkeypatch.setattr(module_store, 'list_available_modules', no_catalogue)
    assert module_store.available_updates() == []


def test_map_verse_to_app_inverse_of_target(v11n_mods):
    """Vulgate title-verses: KJV Ps 9:1 is Vulg 9:2 — the displayed 2
    must broadcast back as app-space 1."""
    assert sword_bridge.map_verse_to_app('FakeVulg', 'Psalms', 9, 2) == 1
    assert sword_bridge.map_verse_to_app('FakeVulg', 'Psalms', 23, 1) == 1


def test_map_verse_to_app_falls_back(v11n_mods):
    assert sword_bridge.map_verse_to_app('FakeKJV', 'Psalms', 23, 4) == 4
    assert sword_bridge.map_verse_to_app('FakeVulg', 'Genesis', 1, 5) == 5
    assert sword_bridge.map_verse_to_app('FakeVulg', 'Psalms', 23, None) is None


def test_map_verse_to_app_merged_chapter_stays_put(v11n_mods):
    """Vulg 9:25 is KJV Ps 10 and app ch 9 no longer renders it; a number
    the page does not hold is handed back, never broadcast to another
    chapter, where it would desync the panes."""
    assert sword_bridge.map_verse_to_app('FakeVulg', 'Psalms', 9, 25) == 25


# ── Merged and split psalms, drawn line by line ─────────────────────────────

#: Every app chapter SWORD's Vulg and Synodal tables merge or split. Measured
#: over all 150 psalms; the rest are one module chapter shown whole.
_REDRAWN = (9, 10, 114, 115, 116, 147)


def test_only_merged_and_split_psalms_are_redrawn(v11n_mods):
    redrawn = [ch for ch in range(1, 151)
               if sword_bridge.chapter_lines('FakeVulg', 'Psalms', ch)]
    assert tuple(redrawn) == _REDRAWN
    assert sword_bridge.chapter_lines('FakeKJV', 'Psalms', 116) is None
    assert sword_bridge.chapter_lines('FakeVulg', 'Genesis', 1) is None


def test_a_merged_psalm_shows_only_its_own_half(v11n_mods):
    """KJV Ps 10 is Vulg 9:22-39. It showed all 39 lines, 21 of them KJV 9."""
    lines = sword_bridge.chapter_lines('FakeVulg', 'Psalms', 10)
    assert [(k, c, v) for k, _b, c, v in lines] == \
        [(v, 9, v) for v in range(22, 40)]
    assert sword_bridge.module_chapter_breaks('FakeVulg', 'Psalms', 10) == {}


def test_a_split_psalm_goes_on_into_the_next_chapter(v11n_mods):
    """KJV Ps 116 is Vulg 114:1-9 then 115:1-10; the second half was
    reachable from nowhere. It continues the keys and prints its own
    numerals, from 1, under its own chapter."""
    lines = sword_bridge.chapter_lines('FakeVulg', 'Psalms', 116)
    assert [(k, c, v) for k, _b, c, v in lines] == \
        [(v, 114, v) for v in range(1, 10)] + \
        [(9 + v, 115, v) for v in range(1, 11)]
    assert sword_bridge.printed_verse('FakeVulg', 'Psalms', 116, 10) == 1
    assert sword_bridge.printed_verse('FakeVulg', 'Psalms', 116, 9) == 9
    assert sword_bridge.printed_verse('FakeVulg', 'Psalms', 23, 4) == 4
    assert sword_bridge.module_chapter_breaks('FakeVulg', 'Psalms', 116) \
        == {10: 115}


def test_rendered_reference_includes_the_split_chapter_seam(v11n_mods):
    assert sword_bridge.rendered_verse_ref('FakeVulg', 'Psalms', 116, 10) == (
        'Psalms', 115, 1)
    assert sword_bridge.rendered_verse_ref('FakeVulg', 'Psalms', 23, 4) == (
        'Psalms', 22, 4)
    assert sword_bridge.rendered_verse_ref('FakeKJV', 'John', 3, 16) == (
        'John', 3, 16)


def test_every_verse_of_a_redrawn_psalm_is_on_its_page(v11n_mods):
    """Each KJV verse targets a line the page renders, and that line
    reports the same verse back — the round trip the panes, the marks and
    search all make."""
    for ch in _REDRAWN:
        keys = {ln[0] for ln in
                sword_bridge.chapter_lines('FakeVulg', 'Psalms', ch)}
        for v in range(1, sword_bridge.verse_count('Psalms', ch) + 1):
            key = sword_bridge.map_target_verse('FakeVulg', 'Psalms', ch, v)
            assert key in keys, (ch, v)
            assert sword_bridge.map_verse_to_app(
                'FakeVulg', 'Psalms', ch, key) == v, (ch, v)


def test_a_v3_index_stays_valid_unless_the_module_is_mapped(
        v11n_mods, tmp_path):
    """v4 only changed what a mapped module indexes; nobody else rebuilds."""
    import sqlite3
    path = tmp_path / 'idx.db'
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE verses (content)')
    conn.execute('PRAGMA user_version = 3')
    conn.commit()
    conn.close()
    assert module_search._index_is_valid(str(path), 'FakeKJV')
    assert not module_search._index_is_valid(str(path), 'FakeVulg')


# ── installed_dict_modules: no language filter ───────────────────────────────

class _FakeDictMod:
    """SWModule stand-in for the dictionary scan: type plus conf entries."""
    def __init__(self, mtype, entries):
        self._type, self._entries = mtype, entries

    def getType(self):
        return self._type

    def getConfigEntry(self, key):
        return self._entries.get(key)


def test_installed_dict_modules_keeps_every_language(monkeypatch):
    """The scan used to keep only en/eng, which hid a dictionary the reader
    had installed on purpose — every French, Russian and Spanish one, in an
    app that ships a Spanish interface."""
    mods = {
        'Easton': _FakeDictMod('Lexicons / Dictionaries',
                               {'Lang': 'en', 'Description': "Easton's"}),
        'FreDAW': _FakeDictMod('Lexicons / Dictionaries',
                               {'Lang': 'fr', 'Description': 'Westphal'}),
        'EsWik':  _FakeDictMod('Lexicons / Dictionaries',
                               {'Lang': 'es', 'Description': 'Wikcionario'}),
    }
    _patch_mgr(monkeypatch, mods)
    monkeypatch.setattr(sword_bridge, 'module_names', lambda: list(mods))
    monkeypatch.setattr(sword_bridge, 'is_devotional_module', lambda n: False)
    assert sorted(n for n, _d in dictionary_lookup.installed_dict_modules()) == \
        ['Easton', 'EsWik', 'FreDAW']


def test_installed_dict_modules_still_rejects_non_dictionaries(monkeypatch):
    """Dropping the language filter must not widen the type filter with it."""
    mods = {'KJV':    _FakeDictMod('Biblical Texts', {'Lang': 'en'}),
            'Easton': _FakeDictMod('Lexicons / Dictionaries', {'Lang': 'en'})}
    _patch_mgr(monkeypatch, mods)
    monkeypatch.setattr(sword_bridge, 'module_names', lambda: list(mods))
    monkeypatch.setattr(sword_bridge, 'is_devotional_module', lambda n: False)
    assert [n for n, _d in dictionary_lookup.installed_dict_modules()] == ['Easton']


# ── Exact vs de-inflected hits ──────────────────────────────────────────────
#
# Which dictionary tab opens is decided by whether the module held the word as
# written. Without that signal the peek ranked by description, and Webster's
# 1913 answered the Spanish `pues` with its entry for `Pue` — "to make a low
# whistling sound; to chirp, as birds" — in front of the Spanish entry.


def test_candidate_tiers_keep_the_guesses_out_of_the_exact_list():
    exact, extra = dictionary_lookup._dict_candidate_tiers('pues')
    assert 'pues' in exact and 'Pues' in exact
    assert 'pue' not in exact          # the English plural strip is a guess
    assert 'pue' in extra


def test_candidate_tiers_still_compose_the_old_flat_list():
    for word in ('pues', 'Abraham', 'alegróse', 'prophecies'):
        exact, extra = dictionary_lookup._dict_candidate_tiers(word)
        assert dictionary_lookup._dict_candidates(word) == exact + extra


class _FakeLexicon:
    """A lexicon holding exactly the keys given, case-insensitively."""

    def __init__(self, keys):
        self._keys = {k.lower(): k for k in keys}
        self._key = ''

    def setKeyText(self, text):
        self._key = self._keys.get(text.lower(), text)

    def getKeyText(self):
        return self._key

    def getRawEntry(self):
        return 'entry' if self._key.lower() in self._keys else ''


def _patch_lexicon(monkeypatch, keys):
    fake = _FakeLexicon(keys)
    monkeypatch.setattr(sword_bridge.Sword, 'SWMgr',
                        lambda: types.SimpleNamespace(
                            getModule=lambda _n: fake))


def test_lookup_reports_an_exact_hit(monkeypatch):
    _patch_lexicon(monkeypatch, ['pues'])
    assert dictionary_lookup.lookup_dict_entry('EsWik', 'pues') == ('entry', True)


def test_lookup_reports_a_de_inflected_hit_as_inexact(monkeypatch):
    """Webster's holds `Pue`, not `pues`; the English plural strip found it."""
    _patch_lexicon(monkeypatch, ['Pue'])
    html, exact = dictionary_lookup.lookup_dict_entry('Webster1913', 'pues')
    assert html == 'entry' and exact is False


def test_lookup_reports_a_de_accented_hit_as_inexact(monkeypatch):
    """`destituídos` reaches `destituidos` only by dropping an accent."""
    _patch_lexicon(monkeypatch, ['destituidos'])
    assert dictionary_lookup.lookup_dict_entry('EsWik', 'destituídos')[1] is False


def test_lookup_on_a_miss_is_empty_and_inexact(monkeypatch):
    _patch_lexicon(monkeypatch, [])
    assert dictionary_lookup.lookup_dict_entry('EsWik', 'zzz') == ('', False)


def test_lookup_dict_word_still_returns_bare_html(monkeypatch):
    _patch_lexicon(monkeypatch, ['pues'])
    assert dictionary_lookup.lookup_dict_word('EsWik', 'pues') == 'entry'


# ── De-inflection is language-bound ─────────────────────────────────────────


def test_the_english_plural_strip_stays_out_of_a_spanish_lexicon():
    """Dropping the `s` from `pues` lands on `pue`, a real but unrelated
    Spanish word — so the reader got a confident entry for something they
    did not click, this time from inside the Spanish dictionary itself."""
    assert 'pue' not in dictionary_lookup._dict_candidates('pues', 'es')
    assert 'pue' in dictionary_lookup._dict_candidates('pues', 'en')


def test_spanish_repairs_stay_out_of_an_english_lexicon():
    assert 'alegro' not in dictionary_lookup._dict_candidates('alegróse', 'en')
    assert 'alegro' in dictionary_lookup._dict_candidates('alegróse', 'es')


def test_an_unknown_language_still_tries_everything():
    """A module with no Lang set should lose no reach it had before."""
    both = dictionary_lookup._dict_candidates('alegróse', None)
    assert 'alegro' in both


def test_english_de_inflection_is_untouched_for_english():
    for word, stem in (('sins', 'sin'), ('prophecies', 'prophecy'),
                       ('loaves', 'loaf'), ('praying', 'pray')):
        assert stem in dictionary_lookup._dict_candidates(word, 'en'), word


def test_exact_forms_survive_in_every_language():
    for lang in ('es', 'en', None):
        assert 'Pues' in dictionary_lookup._dict_candidates('pues', lang)


def test_a_catalogue_snapshot_knows_only_what_it_held(tmp_path, monkeypatch):
    """`catalogue_has` is what tells a stale module list from a current one:
    the cached list is a snapshot, and one taken before a module was
    published has no conf for it."""
    import module_store
    shadow = tmp_path / '20260817100347'
    (shadow / 'mods.d').mkdir(parents=True)
    (shadow / 'mods.d' / 'nbla.conf').write_text('[NBLA]\n')
    monkeypatch.setattr(module_store, '_shadow_path', lambda: str(shadow))

    assert module_store.catalogue_has('NBLA')
    assert module_store.catalogue_has('nbla'), 'the lookup is case-insensitive'
    assert not module_store.catalogue_has('Wikcionario')


def test_no_cached_catalogue_knows_nothing(monkeypatch):
    import module_store
    monkeypatch.setattr(module_store, '_shadow_path', lambda: None)
    assert not module_store.catalogue_has('NBLA')


def test_a_module_is_named_in_its_own_language_only_to_that_reader(monkeypatch):
    """DISPLAY_NAMES is an English table by convention — "Luther Bible
    (German)", "Reina-Valera (1909)" — which is right for an English reader
    meeting a foreign text and wrong for the reader it was translated for. A
    Russian split headed "Russian Open Bible | Russian Synodal Bible" named
    two Russian Bibles in the one language the reader had not chosen."""
    import i18n
    import module_labels

    monkeypatch.setattr(i18n, 'current_language', lambda: 'ru')
    assert module_labels.display_name('RusOpenBible') == 'Русский открытый перевод'
    assert module_labels.display_name('RusSynodal') == 'Синодальный перевод'

    monkeypatch.setattr(i18n, 'current_language', lambda: 'en')
    assert module_labels.display_name('RusOpenBible') == 'Russian Open Bible'
    assert module_labels.display_name('RusSynodal') == 'Russian Synodal Bible'


def test_a_native_name_never_swallows_a_module_it_does_not_name(monkeypatch):
    """The fallback chain still ends where it did: an unlisted module keeps
    its curated English name, and one in neither table keeps its own key."""
    import i18n
    import module_labels

    monkeypatch.setattr(i18n, 'current_language', lambda: 'ru')
    assert module_labels.display_name('BSB') == 'Berean Standard Bible'
    assert module_labels.display_name('NoSuchModule') == 'NoSuchModule'


def test_every_native_name_declares_a_language(monkeypatch):
    """The language is declared in the table rather than read from the
    module's `Lang`, because display_name runs for every pane header and
    every module-manager row. A malformed entry would silently never fire."""
    import module_labels
    for key, entry in module_labels.NATIVE_NAMES.items():
        assert isinstance(entry, tuple) and len(entry) == 2, key
        lang, native = entry
        assert lang and lang.isalpha() and lang == lang.lower(), key
        assert native and native != key, key


# ── Devotional keys ──────────────────────────────────────────────────────────

def test_devotional_keys_name_the_month_in_english_whatever_the_locale():
    """A devotional key is a module key, not display text. `%b` follows
    LC_TIME, so a Spanish or Russian desktop was asking for "sep 2" and
    «сен 2» — keys no module is written with."""
    import datetime
    import locale

    import daily_readings

    day = datetime.date(2026, 9, 2)
    expected = ['09.02', 'Sep 2', 'Sep. 2', '09/02', '9/2']
    assert daily_readings._devotional_keys(day) == expected
    # setlocale is process-global and outlives the test, so put back what was
    # there rather than a plausible-looking 'C'. Restoring to 'C' left
    # locale.getpreferredencoding at ASCII for every later test, and
    # subprocess(text=True) decodes with it: the moment a subprocess printed
    # a translated date, an unrelated test failed on 'ANSI_X3.4-1968'.
    was = locale.setlocale(locale.LC_ALL)
    try:
        locale.setlocale(locale.LC_ALL, 'es_ES.UTF-8')
    except locale.Error:
        pytest.skip('es_ES.UTF-8 not built on this machine')
    try:
        assert day.strftime('%b') != 'Sep'      # the locale really did change
        assert daily_readings._devotional_keys(day) == expected
    finally:
        locale.setlocale(locale.LC_ALL, was)


def test_a_key_the_module_does_not_hold_is_not_this_day_s_entry():
    """`setKeyText` does not fail on a key a module does not use — it snaps
    to another entry and returns it at full length. Ask SME for "Sep 2" and
    it answers with December 31."""
    import datetime

    import daily_readings

    day = datetime.date(2026, 9, 2)
    assert daily_readings._devotional_key_is('09.02', day)
    assert daily_readings._devotional_key_is('Sep 2', day)
    assert daily_readings._devotional_key_is('Sep. 2', day)
    assert daily_readings._devotional_key_is('September 2', day)
    assert daily_readings._devotional_key_is('2 Sep', day)
    assert daily_readings._devotional_key_is('9/2', day)
    assert not daily_readings._devotional_key_is('12.31', day)
    assert not daily_readings._devotional_key_is('09.30', day)
    assert not daily_readings._devotional_key_is('01.01', day)
    assert not daily_readings._devotional_key_is('Sep 3', day)


def test_a_key_shape_this_cannot_read_is_given_the_benefit_of_the_doubt():
    """An unrecognised key is no evidence of a miss, and refusing it would
    silence a module that works."""
    import datetime

    import daily_readings

    day = datetime.date(2026, 9, 2)
    assert daily_readings._devotional_key_is('', day)
    assert daily_readings._devotional_key_is('Week 36', day)
    assert daily_readings._devotional_key_is('Nonesuch 2', day)


# ── plain_text ──────────────────────────────────────────────────────────────

TAGGED = ('<w savlm="strong:G25">loved</w> <w savlm="strong:G3588">the</w> '
          '<w savlm="strong:G2889">world</w>, <w savlm="strong:G3754">that'
          '</w> he gave.')


def test_a_tag_between_a_word_and_its_comma_leaves_no_gap():
    """The defect this exists for. A Strong's-tagged module marks up single
    words, so tags must strip to a SPACE or the words weld together — and
    KJVA puts the tag between the word and the comma, so the space then has
    to come back off. Three call sites wrote the first half and only the
    exporter wrote the second: the Today epigraph, the devotional pane and
    every cross-reference read "loved the world , that he gave"."""
    out = sword_bridge.plain_text(TAGGED)
    assert out == 'loved the world, that he gave.'


def test_words_in_adjacent_tags_do_not_weld():
    assert sword_bridge.plain_text(
        '<w>loved</w><w>the</w><w>world</w>') == 'loved the world'


def test_it_closes_up_before_every_closing_mark():
    for mark in ',.;:!?’”)':
        assert sword_bridge.plain_text(f'<w>word</w>{mark}') == f'word{mark}'


def test_it_survives_nothing_at_all():
    for empty in ('', None, '<w/>', '   '):
        assert sword_bridge.plain_text(empty) == ''


def test_an_opening_bracket_keeps_its_space():
    """Only *closing* marks close up. A tag before an opening bracket is
    still a word boundary."""
    assert sword_bridge.plain_text('<w>word</w> (aside)') == 'word (aside)'



# ── generic-book walk: popError is a character, not a flag ───────────────────

def test_no_error_does_not_end_the_walk():
    # SWORD answers a healthy position with '\x00', which Python counts as
    # true. `if mod.popError()` therefore broke the walk immediately.
    assert sword_bridge._walk_ended('\x00') is False


def test_running_off_the_end_ends_the_walk():
    assert sword_bridge._walk_ended('\x01') is True


def test_an_empty_answer_does_not_end_the_walk():
    assert sword_bridge._walk_ended('') is False


def test_a_binding_answering_with_an_int_still_works():
    assert sword_bridge._walk_ended(0) is False
    assert sword_bridge._walk_ended(1) is True


class _FlatModule:
    """A Generic Book with no TreeKey, walked by increment() alone."""

    def __init__(self, paths):
        self._paths = paths
        self._i = -1

    def setKeyText(self, text):
        self._i = -1

    def increment(self):
        self._i += 1

    def popError(self):
        return '\x00' if 0 <= self._i < len(self._paths) else '\x01'

    def getKeyText(self):
        return self._paths[self._i] if 0 <= self._i < len(self._paths) else ''


def test_flat_fallback_collects_every_entry(monkeypatch):
    """The fallback is what a binding without TreeKey access gets. It had
    been returning nothing at all."""
    mod = _FlatModule(['/Preface', '/Book I', '/Book I/Chapter 1'])
    monkeypatch.setattr(sword_bridge, 'mgr',
                        lambda: types.SimpleNamespace(getModule=lambda n: mod))
    monkeypatch.setattr(genbooks, '_genbook_tree_key', lambda m: None)
    genbooks._GENBOOK_TOC_CACHE.pop('Flat', None)

    entries = genbooks.list_genbook_entries('Flat')

    assert entries == [('/Preface', 'Preface', 0),
                       ('/Book I', 'Book I', 0),
                       ('/Book I/Chapter 1', 'Chapter 1', 1)]
    genbooks._GENBOOK_TOC_CACHE.pop('Flat', None)


def test_install_or_update_reset_forgets_a_previous_books_contents(monkeypatch):
    monkeypatch.setattr(sword_bridge, '_mgr', None)
    genbooks._GENBOOK_TOC_CACHE.pop('UpdatedBook', None)
    current = [_FlatModule(['/Old chapter'])]
    monkeypatch.setattr(sword_bridge, 'mgr',
                        lambda: types.SimpleNamespace(getModule=lambda n: current[0]))
    monkeypatch.setattr(genbooks, '_genbook_tree_key', lambda m: None)
    assert genbooks.list_genbook_entries('UpdatedBook')[0][0] == '/Old chapter'
    current[0] = _FlatModule(['/New chapter', '/Another chapter'])
    sword_bridge._reset()
    assert [p for p, label, depth in genbooks.list_genbook_entries('UpdatedBook')] \
        == ['/New chapter', '/Another chapter']
    genbooks._GENBOOK_TOC_CACHE.pop('UpdatedBook', None)


def test_a_tag_after_an_opening_quote_leaves_no_gap():
    """The mirror of the comma defect, found on the Today page's antiphon.
    The Berean sets its quotation mark outside the tagged word — `“<w>Flee`
    — so the tag's space landed inside the quotation: "say to me: “ Flee
    like a bird to your mountain"."""
    assert sword_bridge.plain_text(
        'say to me: “<w savlm="strong:H5110">Flee</w> like a bird'
    ) == 'say to me: “Flee like a bird'


def test_it_closes_up_after_every_opening_mark():
    for mark in '“‘(¿¡':
        assert sword_bridge.plain_text(f'{mark}<w>word</w>') == f'{mark}word'


def test_a_guillemet_keeps_its_space():
    """French sets « » with a space by design — that one is not a defect."""
    assert sword_bridge.plain_text('« <w>mot</w> »') == '« mot »'


def test_a_latin1_conf_value_reaches_gtk_as_clean_text():
    """The ESV's About text carries a Latin-1 ©, which arrives as a lone
    surrogate; GTK raised on it and the module's info page never opened."""
    import sword_bridge
    assert sword_bridge._conf_text('Copyright \udca9 2001') == 'Copyright © 2001'
    assert sword_bridge._conf_text('caf\udcc3\udca9') == 'café'   # UTF-8 bytes
    assert sword_bridge._conf_text(None) == ''
    for text in ('Copyright \udca9 2001', 'caf\udcc3\udca9', 'plain'):
        sword_bridge._conf_text(text).encode('utf-8')


def test_conf_formatting_codes_become_plain_paragraphs():
    """About text carries RTF codes and a few HTML links; the info page
    showed them as text ('Henry Beveridge\\par Published by …')."""
    import sword_bridge
    t = sword_bridge._conf_text
    # Measured forms from the CrossWire catalogue.
    assert t('Calvin \\par Published by CCEL') == 'Calvin\nPublished by CCEL'
    assert t('\\pard Webster\\par\\par This version') == 'Webster\n\nThis version'
    assert t('one\\par\\par\\par\\par two') == 'one\n\ntwo'
    assert t('Society\\parhttp://x.org') == 'Society\nhttp://x.org'
    assert t('congiuntivo\\par\\pardat. dativo') == 'congiuntivo\n\ndat. dativo'
    assert t('\\qc Title\\par text') == 'Title\ntext'
    assert t('teksteille\\n\\nLupa') == 'teksteille\n\nLupa'
    assert t("Nestle\\'s Greek") == "Nestle's Greek"
    assert t('corrections.\\\\par For') == 'corrections.\nFor'
    assert t('Daniel\\') == 'Daniel'
    assert t('Project \\ This version') == 'Project This version'
    assert t('<a href="www.lockman.org">www.lockman.org</a> (English)') \
        == 'www.lockman.org (English)'
    # An address in angle brackets is text, not a tag.
    assert t('Luke Plant <L.Plant.98@cantab.net>') == 'Luke Plant <L.Plant.98@cantab.net>'
    assert t('3 < 4 and 5 > 2') == '3 < 4 and 5 > 2'
    assert t('Copyright \udca9 2001\\par Lockman') == 'Copyright © 2001\nLockman'
