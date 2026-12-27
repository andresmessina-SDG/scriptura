"""word_morphology: the parsing codes against the keys their makers publish,
and where a word's parsing is found."""
import re
import subprocess

import pytest

import i18n
import interlinear_data
import word_morphology as wm

# OpenScriptures' key (openscriptures.github.io/morphhb/parsing/HebrewMorphologyCodes.html).
HEBREW_STEMS = 'qNpPhHtoOrmMkKQlLfDjiucvwyz'
ARAMAIC_STEMS = 'qQupPMaheHsitvwozrfbcmlLOG'
CONJUGATIONS = 'pqiwhjvrsac'
TYPES = {'A': 'acgo', 'N': 'cgp', 'P': 'dfipr', 'R': 'd', 'S': 'dhnp',
         'T': 'adeijmnor'}


def test_every_hebrew_code_in_the_key_is_spelt_out():
    codes = [f'H{pos}{kind}' for pos, kinds in TYPES.items() for kind in kinds]
    codes += ['HC', 'HD', 'HR', 'HT']
    codes += [f'HV{s}{c}' for s in HEBREW_STEMS for c in CONJUGATIONS]
    codes += [f'AV{s}{c}' for s in ARAMAIC_STEMS for c in CONJUGATIONS]
    for code in codes:
        line = wm.decode_hebrew_morph(code)
        assert line, code
        assert not re.search(r'(?:^|· )\w(?:$| )', line), (code, line)


def test_hebrew_and_aramaic_stems_are_told_apart():
    assert 'Qal' in wm.decode_hebrew_morph('HVqp3ms')
    assert 'Peal' in wm.decode_hebrew_morph('AVqp3ms')


def test_an_imperative_is_not_an_infinitive():
    """Genesis 1:28, "Be fruitful": the audit found it called something else."""
    assert 'Imperative' in wm.decode_hebrew_morph('HVqv2mp')
    assert 'Active Participle' in wm.decode_hebrew_morph('HVqrmsa')
    assert 'Passive Participle' in wm.decode_hebrew_morph('HVqsmsa')


def test_every_part_of_a_hebrew_word_is_given():
    line = wm.decode_hebrew_morph('HC/Vqw3ms/Sp3fs')
    assert line.count(' + ') == 2
    assert 'Suffix' in line


@pytest.mark.parametrize('code, words', [
    ('V-FPI-3S', ('Future', 'Passive', 'Indicative', '3rd')),
    ('V-2FPI-3S', ('Future', 'Passive')),
    ('V-PAP-NSM', ('Present', 'Active', 'Participle', 'Nominative')),
    ('P-1NS', ('Pronoun', '1st', 'Nominative', 'Singular')),
    ('A-NSM-C', ('Adjective', 'Comparative')),
])
def test_greek_codes(code, words):
    line = wm.decode_robinson('robinson:' + code)
    assert all(w in line for w in words), line


def test_describe_joins_two_forms_that_differ_in_one_place():
    assert wm.describe('robinson:N-ASM|robinson:N-NSM') == \
        'Noun · Accusative/Nominative · Singular · Masculine'
    assert ' / ' in wm.describe('robinson:N-ASM|robinson:N-NPM')


def test_describe_reads_a_word_fused_out_of_two():
    line = wm.describe('robinson:P-1NS robinson:CONJ')
    assert line.startswith('Personal Pronoun') and line.endswith('Conjunction')


def test_describe_says_nothing_for_nothing():
    assert wm.describe(None) == wm.describe('') == ''
    assert wm.describe('strongMorph:TH8762') == ''


def test_for_word_pairs_codes_with_numbers():
    nums, morph = ['G3588', 'G2316'], 'robinson:T-NSM robinson:N-NSM'
    assert wm.for_word(nums, morph, 'G2316') == 'robinson:N-NSM'
    assert wm.for_word(nums, 'robinson:N-NSM', 'G2316') is None
    assert wm.for_word(['H430'], 'strongMorph:TH8762', 'H430') is None


def test_lookup_gives_each_form_the_verse_holds(monkeypatch):
    monkeypatch.setattr(interlinear_data, 'verse_morphs',
                        lambda *_a: ['N-ASM', 'P-1NS CONJ'])
    assert wm.lookup('John', 1, 1, 'G2316') == \
        'robinson:N-ASM|robinson:P-1NS robinson:CONJ'


def test_a_number_strong_gave_to_one_form_finds_that_form(monkeypatch):
    held = {'G1473': ['P-1NS'], 'G3165': ['P-1GS', 'P-1DP'],
            'G1510': ['V-PAI-3S', 'V-IAI-3S']}
    monkeypatch.setattr(interlinear_data, 'verse_morphs',
                        lambda _n, _b, _c, _v, strongs: held.get(strongs, []))
    monkeypatch.setattr(wm, '_module_morphs', lambda *a: [])

    def look(number):
        return wm.lookup('John', 1, 1, number)
    assert look('G3450') == 'robinson:P-1GS'
    assert look('G2254') == 'robinson:P-1DP'
    assert look('G2258') == 'robinson:V-IAI-3S'
    assert look('G2076') == 'robinson:V-PAI-3S'
    assert look('G1488') is None
    assert look('G1473').count('|') == 2


def test_a_psalms_title_is_looked_up_with_its_first_verse(monkeypatch):
    held = {0: ['HNp'], 1: ['HVqp3ms']}
    monkeypatch.setattr(interlinear_data, 'verse_morphs',
                        lambda _n, _b, _c, verse, _s: held.get(verse, []))
    assert wm.lookup('Psalms', 23, 0, 'H1') == 'oshm:HNp|oshm:HVqp3ms'
    assert wm.lookup('Psalms', 23, 1, 'H1') == 'oshm:HVqp3ms'


def test_terms_follow_the_interface_language(monkeypatch, tmp_path):
    """The terms are cached; the cache has to notice a change of language."""
    (tmp_path / 'es' / 'LC_MESSAGES').mkdir(parents=True)
    po = tmp_path / 'es.po'
    po.write_text(
        'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgctxt "grammar"\nmsgid "Aorist"\nmsgstr "Aoristo"\n',
        encoding='utf-8')
    subprocess.run(['msgfmt', '-o', str(tmp_path / 'es' / 'LC_MESSAGES' /
                                        'scriptura.mo'), str(po)], check=True)
    monkeypatch.setattr(i18n, 'localedir', lambda: str(tmp_path))
    assert 'Aorist ' in wm.describe('robinson:V-AAI-3S')
    monkeypatch.setenv('LANGUAGE', 'es')
    assert 'Aoristo' in wm.describe('robinson:V-AAI-3S')
