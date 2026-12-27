"""Finding a word's articles in a dictionary, and the links inside them."""
import struct

import pytest

import dictionary_articles as da
import sword_bridge

ENTRIES = [
    ('ABEL', 'A breath. The second son of Adam. ' + 'x' * 40),
    ('ABEL', '<ol><li><p>A plain.</p></li><li><p>A stone, '
             '<reference osisRef="Bible:1Sam.6.18">1Sa 6:18</reference>.'
             '</p></li></ol>'),
    ('CORNER, STONE OF THE', 'Laid first.'),
    ('EGYPT, EGYPTIAN', 'The land of the Nile.'),
    ('EPHRAIM', 'A son of Joseph.'),
    ('EPHRAIM, MOUNT', 'The hill country.'),
    ('HITTITES', 'A people.'),
    ('KISH', 'See <i>Saul.</i>'),
    ('MARK, JOHN', 'The evangelist.'),
    ('PAUL, THE APOSTLE', 'Of Tarsus.'),
    ('SAUL', 'The first king. <i>See</i> Hittites; Nowhere.'),
    ('SINAI, OR SINA', 'The mount.'),
    ('ZOAR', '<i>See</i> Sinai'),
]


def _install(tmp_path, monkeypatch, entries, lang='en'):
    """A dictionary on disk in the rawLD4 form, and its entries by key."""
    index, data = b'', b''
    for key, text in sorted(entries, key=lambda e: e[0].encode()):
        record = key.encode() + b'\r\n' + text.encode()
        index += struct.pack('<II', len(data), len(record))
        data += record
    folder = tmp_path / 'rawld4'
    folder.mkdir()
    (folder / 'dict.idx').write_bytes(index)
    (folder / 'dict.dat').write_bytes(data)
    monkeypatch.setattr(sword_bridge, 'module_data_path', lambda n: str(folder))
    monkeypatch.setattr(sword_bridge, 'module_language', lambda n: lang)
    monkeypatch.setattr(da, '_open', {})
    monkeypatch.setattr(da, 'entries_under',
                        lambda n, key: [t for k, t in entries if k == key])


@pytest.fixture
def dictionary(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, ENTRIES)


def _keys(word, place=None):
    found = da.find('D', word, place)
    return ([a.key for a in found.articles], found.exact) if found else None


def test_the_headings_are_read_in_order(dictionary):
    table = da.headings('D')
    assert [table[i] for i in range(len(table))] == [
        k for k in dict.fromkeys(k for k, _t in ENTRIES) for e in ENTRIES
        if e[0] == k]
    assert table[table.at('HITT')] == 'HITTITES'


@pytest.mark.parametrize('word, keys, exact', [
    ('Ephraim', ['EPHRAIM'], True),         # and not the mount
    ("Ephraim's", ['EPHRAIM'], True),
    ('Ephraim’s', ['EPHRAIM'], True),
    ('Hittite', ['HITTITES'], True),
    ('Egypt', ['EGYPT, EGYPTIAN'], True),
    ('Egyptian', ['EGYPT, EGYPTIAN'], True),
    ('Sina', ['SINAI, OR SINA'], True),
    ('Paul', ['PAUL, THE APOSTLE'], True),
])
def test_a_name_finds_its_heading(dictionary, word, keys, exact):
    assert _keys(word) == (keys, exact)


def test_a_title_turned_round_is_not_a_second_name(dictionary):
    assert _keys('John') is None            # not Mark
    assert _keys('stone') is None
    assert _keys('corner') is None          # a title answers names alone


def test_every_entry_of_a_shared_name_the_chapters_own_first(dictionary):
    found = da.find('D', 'Abel')
    assert [a.nth for a in found.articles] == [1, 0]        # the longest
    found = da.find('D', 'Abel', ('1 Samuel', 7))
    assert [a.nth for a in found.articles] == [1, 0]
    found = da.find('D', 'Abel', ('1 Samuel', 6))
    assert found.articles[0].nth == 1


def test_a_heading_that_only_points_is_followed(dictionary):
    found = da.find('D', 'Zoar')
    assert [(a.key, a.via) for a in found.articles] == [
        ('SINAI, OR SINA', 'ZOAR')]


def test_a_general_dictionary_follows_nothing(dictionary, monkeypatch):
    monkeypatch.setattr(da, '_GENERAL_FROM', 5)
    assert _keys('Zoar') == (['ZOAR'], True)
    assert _keys('Paul') is None


def test_links_name_verses_and_headings(dictionary):
    text, links = da.prepare(da.at_heading('D', 'SAUL')[0])
    assert links == [('entry', 'HITTITES')]
    assert f'{da.LINK_OPEN}Hittites{da.LINK_CLOSE}' in text
    stone = next(a for a in da.at_heading('D', 'ABEL') if a.nth == 1)
    text, links = da.prepare(stone)
    assert links == [('ref', ('1 Samuel', 6, 18))]
    assert '1. A plain.' in text and '2. A stone' in text


def test_what_a_module_prints_that_no_reader_needs():
    raw = ('A son\ufffd of Isaac<pron>( ? )</pron>.<lb/>'
           '<hi rend="sub">Source: http://example.org</hi>')
    assert da._clean(raw) == 'A son of Isaac.'


def test_old_spanish_spelling_finds_the_modern_heading(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, [
        ('EFRAÍN', '<b>Sustantivo propio</b> Hijo de José.'),
        ('MARDOQUEO', 'Primo de Ester.'),
        ('SIQUEM', 'Ciudad.'),
        ('UZI', '<b>Sustantivo masculino</b> Arma.')], lang='es')
    assert _keys('Ephraim') == (['EFRAÍN'], False)
    assert _keys('Mardochêo') == (['MARDOQUEO'], False)
    assert _keys('Sichêm') == (['SIQUEM'], False)
    assert _keys('Uzzi') is None            # a gun is not the priest


def test_french_numbered_parts_stay_in_order(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, [
        ('ÉGYPTE (10)', 'j' * 90), ('ÉGYPTE (2)', 'b'),
        ('ÉGYPTE (1)', 'a'), ('CÉPHAS, PIERRE', 'c')], lang='fr')
    assert _keys('Égypte')[0] == ['ÉGYPTE (1)', 'ÉGYPTE (2)', 'ÉGYPTE (10)']
    assert _keys('Pierre') == (['CÉPHAS, PIERRE'], True)
