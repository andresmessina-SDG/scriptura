"""The Hymnal's data and search: the built book, read without a screen."""
import json
import os
from collections import Counter

import hymnal
import sword_bridge

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _hymn(title, book=None):
    return next(h for h in hymnal.hymns()
                if h['title'] == title and (book is None or h['book'] == book))


def test_three_books_are_all_there():
    count = Counter(h['book'] for h in hymnal.hymns())
    assert count == {'openhymnal': 346, 'watts': 722, 'olney': 348}


def test_ids_are_unique_and_every_hymn_has_words():
    ids = [h['id'] for h in hymnal.hymns()]
    assert len(ids) == len(set(ids))
    for h in hymnal.hymns():
        assert h['title'].strip(), h['id']
        assert h['stanzas'] and all(st and all(l.strip() for l in st)
                                    for st in h['stanzas']), h['id']


def test_every_reference_names_one_of_the_apps_books():
    books = set(sword_bridge._ALL_BOOKS)
    for h in hymnal.hymns():
        for ref in h.get('refs', []):
            assert ref['book'] in books, (h['id'], ref)
            assert ref['chapter'] >= 1


def test_the_metre_finds_the_lines():
    """Open Hymnal prints its words syllable by syllable under the music;
    the build cuts them into lines by the metre."""
    firm = _hymn('How Firm a Foundation')
    assert [len(s) for s in firm['stanzas']] == [4] * 7
    assert firm['stanzas'][0][1] == 'Is laid for your faith in His excellent Word!'
    church = _hymn("The Church's One Foundation")
    assert church['stanzas'][0][:2] == ["The Church's one foundation", 'Is Jesus Christ her Lord,']


def test_a_hymn_that_turns_a_page_keeps_its_last_lines():
    head = _hymn('O Sacred Head, Now Wounded')
    assert head['stanzas'][0][-2:] == ['Yet, though despised and gory,',
                                       'I joy to call Thee mine.']


def test_a_refrain_is_kept_once_apart_from_the_stanzas():
    emmanuel = _hymn('O Come O Come Emmanuel')
    assert emmanuel['refrain'][0].startswith('Rejoice! Rejoice!')
    assert all(not l.startswith('Rejoice! Rejoice!')
               for st in emmanuel['stanzas'] for l in st)


def test_every_copyrighted_text_carries_its_notice():
    """Their terms let the words be reproduced for worship only "provided
    they are not altered, and this notice is on each copy"."""
    bound = [h for h in hymnal.hymns() if h.get('notice')]
    assert len(bound) == 18
    assert all(h['book'] == 'openhymnal' for h in bound)
    magnificat = _hymn('Magnificat')
    assert magnificat['notice'].startswith('Words: Copyright 2009, Brian L. Penney.')
    assert 'this notice is on each copy' in magnificat['notice']
    # The public-domain books carry none.
    assert not any(h.get('notice') for h in hymnal.hymns() if h['book'] != 'openhymnal')


def test_watts_is_known_by_his_first_lines():
    ninety = next(h for h in hymnal.hymns() if h['id'] == 'watts:psalms-psalm90-part1')
    assert ninety['title'] == 'Our God, our help in ages past'
    assert ninety['metre'] == 'C. M.'
    assert ninety['refs'][0]['label'] == 'Ps 90:1–5'


def test_olney_keeps_its_indents():
    grace = next(h for h in hymnal.hymns()
                 if h['book'] == 'olney' and h['first'].startswith('Amazing grace'))
    assert grace['title'] == 'Faith’s Review and Expectation'
    assert grace['stanzas'][0][1] == '  That saved a wretch like me!'


def test_search_reads_titles_then_first_lines():
    found = [h['title'] for h in hymnal.search('Found-')]
    assert 'How Firm a Foundation' in found[:4]
    assert "The Church's One Foundation" in found[:4]
    # "Amazing grace" is Olney's "Faith's Review and Expectation" too.
    grace = hymnal.search('amazing grace')
    assert grace[0]['title'] == 'Amazing Grace'
    assert any(h['book'] == 'olney' for h in grace)


def test_search_ignores_case_accents_and_apostrophes():
    assert hymnal.search('OER') == hymnal.search("o'er")
    assert hymnal.search('noel')
    assert len(hymnal.search('')) == len(hymnal.hymns())
    assert hymnal.search('zzqx') == []


def test_match_span_points_at_the_shown_letters():
    text = "The Church's One Foundation"
    a, b = hymnal.match_span(text, 'found')
    assert text[a:b] == 'Found'
    a, b = hymnal.match_span("O'er the hills", 'oer')
    assert "O'er the hills"[a:b] == "O'er"
    assert hymnal.match_span('Holy, Holy, Holy', 'grace') is None


def test_plain_text_numbers_stanzas_and_keeps_the_notice():
    text = hymnal.plain_text(_hymn('Magnificat'))
    assert text.startswith('Magnificat\n\n1. My soul shall magnify the Lord,')
    assert 'this notice is on each copy' in text


def test_the_data_file_is_compact_json():
    path = os.path.join(ROOT, 'data', 'hymnal', 'hymnal.json')
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    assert data['version'] == 1
    assert os.path.getsize(path) < 3_000_000


def test_every_reference_is_in_the_bible():
    """The books misprint a few ("2 Tim. 4:68"); the build drops those and
    reads "Rom. 11:16,17" as one passage, not Romans 17."""
    import pytest
    try:
        sword_bridge.chapter_count('Genesis')
    except Exception:
        pytest.skip('no Bible library to count chapters with')
    for h in hymnal.hymns():
        for r in h.get('refs', []):
            assert r['chapter'] <= sword_bridge.chapter_count(r['book']), (h['id'], r)
            assert r['verse'] <= sword_bridge.verse_count(r['book'], r['chapter']), (h['id'], r)
    rom = hymnal.by_id('watts:book1-hymn114')
    assert [r['label'] for r in rom['refs']] == ['Rom 11:16–17']
