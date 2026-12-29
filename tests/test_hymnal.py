"""The Hymnal's data and search: the built book, read without a screen."""
import json
import os
import re
from collections import Counter

import hymnal
import sword_bridge

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _hymn(title, book=None):
    return next(h for h in hymnal.hymns()
                if h['title'] == title and (book is None or h['book'] == book))


def test_the_books_are_all_there():
    count = Counter(h['book'] for h in hymnal.hymns() if hymnal.language(h) == 'en')
    assert count == {'openhymnal': 346, 'watts': 722, 'olney': 348,
                     'lutheran': 389, 'otterbein': 367, 'songs': 6}
    # each of the last says which old book it is from
    assert all(h['source'].endswith(')') for h in hymnal.hymns() if h['book'] == 'songs')


def test_the_spanish_books_repeat_no_hymn():
    spanish = [h for h in hymnal.hymns() if hymnal.language(h) == 'es']
    assert {h['book'] for h in spanish} == {'nuevo', 'cabrera'}
    assert hymnal.languages() == ('en', 'es', 'ru')
    # two may open with one line ("Amémonos, hermanos"); no two are one hymn
    firsts = Counter(hymnal.fold(' '.join(h['stanzas'][0][:3])) for h in spanish)
    assert not [f for f, n in firsts.items() if n > 1]
    titles = Counter(hymnal.fold(h['title']) for h in spanish)
    assert not [t for t, n in titles.items() if n > 1]
    assert all(h['label'] and h['topic'] in hymnal.TOPICS for h in spanish)


def test_the_spanish_words_have_the_accents_of_today():
    """The books print "corazon", "piés" and "á"; the build brings each
    word's accent to today's rule and changes no word."""
    words = {w for h in hymnal.hymns() if hymnal.language(h) == 'es'
             for st in (*h['stanzas'], h.get('refrain', [])) for l in st
             for w in re.findall(r'\w+', l.lower())}
    assert {'corazón', 'pies', 'fe', 'jesús'} <= words
    assert not words & {'corazon', 'piés', 'fé', 'jesus', 'á', 'ó', 'fué', 'dió', 'vió', 'tí'}
    assert not [w for w in words if any(c.isdigit() for c in w)]


def test_spanish_marks_open_and_close():
    for h in hymnal.hymns():
        if hymnal.language(h) == 'es':
            for a, z in ('¡!', '¿?'):
                text = '\n'.join(l for st in (*h['stanzas'], h.get('refrain', [])) for l in st)
                assert text.count(a) == text.count(z), h['id']


def test_the_slips_of_the_english_texts_are_put_right():
    english = [h for h in hymnal.hymns() if hymnal.language(h) == 'en']
    lines = [l for h in english for st in (*h['stanzas'], h.get('refrain', [])) for l in st]
    words = {w for l in lines for w in re.findall(r'\w+', l)}
    assert not words & {'tbat', 'kiufe', 'suiik', 'lmmannel', 'recieve', 'truethen', 'Yery'}
    assert 'Oh what a Friend is Christ to me!' in lines
    for h in english:
        text = '\n'.join(l for st in h['stanzas'] for l in st)
        assert text.count('[') == text.count(']') and text.count('(') == text.count(')'), h['id']


def test_the_russian_book_is_whole_and_in_todays_spelling():
    russian = [h for h in hymnal.hymns() if hymnal.language(h) == 'ru']
    # 507 numbers, and two hymns under 84
    assert {h['id'] for h in russian} == {f'gusli:{n}' for n in (*range(1, 508), '84b')}
    titles = Counter(hymnal.fold(h['title']) for h in russian)
    assert not [t for t, n in titles.items() if n > 1]
    lines = [l for h in russian for st in (*h['stanzas'], h.get('refrain', [])) for l in st]
    for l in lines:
        # no old letter, no Latin one, no mark of the source's
        assert not re.search(r'[іѣѳѵІѢѲѴёЁA-Za-z{}<>\[\]]|ъ\b|Припев|^ | $', l), l
    # what is sung twice is marked where it begins and where it ends
    for h in russian:
        for st in (*h['stanzas'], h.get('refrain', [])):
            text = '\n'.join(st)
            assert text.count('|:') == text.count(':|'), h['id']
        # no stanza run into the next, or into the refrain
        sizes = Counter(map(len, h['stanzas']))
        assert max(sizes) < 2 * sizes.most_common(1)[0][0], h['id']
        assert len(h.get('refrain', [])) <= 9, h['id']
    for l in lines:
        assert not re.search(r'[.,;:!?][А-Я]', l), l
    words = {w for l in lines for w in re.findall(r'\w+', l.lower())}
    assert {'вере', 'иисус', 'приди'} <= words
    assert not words & {'прийди', 'безсмертный', 'святаго', 'ея', 'итти', 'дышет'}


def test_a_russian_hymn_shows_the_synodal_number_and_opens_the_kings():
    h = hymnal.by_id('gusli:10')
    assert h['refs'] == [{'label': 'Psalms 29:3', 'book': 'Psalms', 'chapter': 30, 'verse': 2}]
    found = [x['id'] for x, why, _t in hymnal.find('Псалом 29', ('Psalms', 29, [])) if why == 'place']
    assert 'gusli:10' in found
    for h in hymnal.hymns():
        if hymnal.language(h) != 'ru':
            for r in h.get('refs', []):      # one count only
                number = r['label'].rsplit(' ', 1)[-1]
                assert re.match(rf"{r['chapter']}(:{r['verse']}\b|$)", number), (h['id'], r)


def test_the_later_hymnals_repeat_no_hymn():
    """What the Hymnal has already is left out of them, however it is
    altered; "Jesus Paid It All" goes by the name it is known by."""
    for first, times in (('Rock of Ages', 1), ('A mighty Fortress is our God', 2),
                         ('I hear the Savior say,', 1), ('Before the throne of God above', 1)):
        same = [h for h in hymnal.hymns() if h['first'].lower().startswith(first.lower())]
        assert len(same) == times, first
    paid = _hymn('Jesus Paid It All', 'otterbein')
    assert (paid['label'], paid['author']) == ('No. 197', 'Elvina M. Hall')
    assert hymnal.indents(paid)[0] == [0, 1, 0, 1]
    # a translator and what was altered, in words and not the book's letters
    credits = [h.get('credit', '') for h in hymnal.hymns() if h['book'] in ('lutheran', 'otterbein')]
    assert not [c for c in credits if ' tr.' in c or '†' in c or c.endswith((', a', ', a.'))]


def test_no_line_ends_in_the_middle_of_a_phrase():
    """The Open Hymnal's words sit under notes, with no line ends; 29 of its
    hymns the build could not cut well have theirs from lines.txt."""
    fairest = _hymn('Beautiful Savior')
    assert all(len(st) == len(fairest['stanzas'][0]) for st in fairest['stanzas'])
    for h in hymnal.hymns():
        # one is written so: "All around us Lord we see a | World that spins"
        if h['book'] == 'openhymnal' and h['id'] != 'openhymnal:271':
            ends = {hymnal.fold(l).split()[-1] for st in h['stanzas'] for l in st if hymnal.fold(l)}
            assert not ends & {'the', 'a', 'an'}, h['title']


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
    church = _hymn('The Church’s One Foundation')
    assert church['stanzas'][0][:2] == ['The Church’s one foundation', 'Is Jesus Christ her Lord,']


def test_stanzas_after_the_music_are_cut_as_those_under_it():
    """The book prints its later stanzas in long lines; the build cuts them
    by the metre, so every stanza of a hymn stands alike."""
    holy = _hymn('Holy, Holy, Holy')
    assert [len(s) for s in holy['stanzas']] == [4] * 4
    # Nicaea's metre as hymnals give it, not the book's 6.6.6.6.6.6.5.5
    assert holy['stanzas'][3][1].startswith('All Thy works')
    take = _hymn('Take My Life and Let It Be')
    assert take['stanzas'][5][:2] == ['Take my love, my Lord, I pour',
                                      'at Thy feet its treasure store.']
    head = _hymn('O Sacred Head, Now Wounded')
    assert {len(s) for s in head['stanzas']} == {8}
    assert _hymn('Jerusalem the Golden')['stanzas'][6][4] == 'But he whom now we trust in'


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
    assert 'The Church’s One Foundation' in found[:4]
    # "Amazing grace" is Olney's "Faith's Review and Expectation" too.
    grace = hymnal.search('amazing grace')
    assert grace[0]['title'] == 'Amazing Grace'
    assert any(h['book'] == 'olney' for h in grace)


def test_search_ignores_case_accents_and_apostrophes():
    assert hymnal.search('OER') == hymnal.search("o'er")
    assert hymnal.search('noel')
    assert len(hymnal.search('')) == len(hymnal.hymns())
    assert hymnal.search('zzqx') == []


def test_find_looks_past_the_names():
    def found(query, place=None):
        return [(h['title'], why, said) for h, why, said in hymnal.find(query, place)]
    # titles, first lines and authors come first, as `search` has them
    names = [h['id'] for h in hymnal.search('grace')]
    assert [h['id'] for h, _why, _said in hymnal.find('grace')][:len(names)] == names
    assert ('Joy to the World', 'topic', 'Christmas') in found('christmas')
    assert ('Holy, Holy, Holy', 'tune', 'Nicaea') in found('nicaea')
    assert ('Amazing Grace', 'words', 'That saved a wretch like me!') in found('wretch like me')
    assert ('The Love of God', 'place', 'Romans 8:35–39') in found('romans 8', ('Romans', 8, []))
    assert ('The Love of God', 'place', 'Romans 8:35–39') in found('zzqx', ('Romans', 8, [38]))
    assert 'The Love of God' not in [t for t, _w, _s in found('zzqx', ('Romans', 8, [2]))]
    # words from different places: whole, but for the one being typed
    newton = found('newton grac')
    assert newton[0][:2] == ('Amazing Grace', '')
    assert ('My Soul Thirsteth for God', 'words', 'And makes a wretched thorn like me') \
        not in found('wretch like me')
    # words that run over a line's end
    assert ('Amazing Grace', 'words', 'That saved a wretch like me! I once was lost, but now am found;') \
        in found('wretch like me I once')
    assert found('zzqx') == [] and len(found('')) == len(hymnal.hymns())
    assert found('Assissi') == [(h['title'], '', '') for h in hymnal.search('Assissi')]


def test_a_season_is_found_in_the_readers_language(monkeypatch):
    monkeypatch.setattr(hymnal, '_', lambda s: {'Christmas': 'Navidad'}.get(s, s))
    joy = [h for h, why, said in hymnal.find('navidad') if (why, said) == ('topic', 'Navidad')]
    assert len(joy) > 30 and joy[0]['topic'] == 'CHRISTMAS'
    assert {h['id'] for h in joy} <= {h['id'] for h, _w, _s in hymnal.find('christmas')}


def test_every_topic_has_a_name():
    assert {h['topic'] for h in hymnal.hymns() if h.get('topic', '').isupper()} == set(hymnal.TOPICS)


def test_one_psalm_is_a_psalm():
    ref = {'label': 'Ps 63:6', 'book': 'Psalms', 'chapter': 63, 'verse': 6}
    assert hymnal.ref_text(ref) == 'Psalm 63:6'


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
    assert hymnal.plain_text(_hymn('Abide with Me'), 'H. Lyte').endswith('\n\nH. Lyte\n')


def test_the_data_file_is_compact_json():
    for name in ('hymnal.json', 'hymnal-es.json', 'hymnal-ru.json'):
        path = os.path.join(ROOT, 'data', 'hymnal', name)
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


def test_a_credit_for_music_and_setting_is_the_tune():
    """"Music and Setting: 'Binghamton' …" was taken into the words' credit,
    and the hymn lost its tune."""
    child = _hymn('A Child of the King')
    assert child['credit'] == 'Harriet E. Buell, 1877, alt'
    assert (child['tune'], child['tune_by']) == ('Binghamton', 'John Bunnell Sumner, 1877')
    for h in hymnal.hymns():
        assert 'Music' not in h.get('credit', ''), h['id']
        assert not h.get('tune_by', '').startswith("or "), h['id']
        assert h['book'] != 'openhymnal' or h.get('tune'), h['id']


def test_print_marks_for_the_typewriters():
    """Curly quotes and real dashes, except in words under copyright, which
    their notice says are "not altered"."""
    import re
    for h in hymnal.hymns():
        lines = [l for st in h['stanzas'] + [h.get('refrain', [])] for l in st]
        assert not any('\\' in l for l in lines), h['id']
        if not h.get('notice'):
            assert not any(re.search('["\'`]|--|\\w- |[,;]-', l) for l in lines), h['id']
    bound = [h for h in hymnal.hymns() if h.get('notice')]
    assert any("'" in l for h in bound for st in h['stanzas'] for l in st)


def test_the_list_begins_with_a_hymn():
    titles = [h['title'] for h in hymnal.hymns()]
    assert titles[0].startswith('Abide')
    assert titles[-1] == '2 Corinthians 13:14'
    assert titles.index('The Advent of Our God') < titles.index('Alarm')


def test_a_metre_is_as_a_hymnal_prints_it():
    assert hymnal.metre_text('7 6 7 6 7 6 7 6') == '7.6.7.6.D'
    assert hymnal.metre_text('8 6 8 6') == hymnal.metre_text('C. M.') == 'C.M.'
    assert hymnal.metre_text('8 6 8 6 8 6 8 6') == 'C.M.D.'
    assert hymnal.metre_text('10 10 10 10') == '10.10.10.10'
    assert hymnal.metre_text('7 7 7 7 with Alleluias') == '7.7.7.7 with Alleluias'
    assert hymnal.metre_text('Irregular') == 'Irregular'


def test_lines_are_set_in_where_the_rhyme_alternates():
    assert hymnal.indents(_hymn('Abide with Me'))[0] == [0, 0, 0, 0]
    assert hymnal.indents(_hymn('How Firm a Foundation'))[0] == [0, 0, 0, 0]
    assert hymnal.indents(_hymn('Amazing Grace'))[0] == [0, 1, 0, 1]
    assert hymnal.indents(_hymn('A Mighty Fortress Is Our God'))[0] == [0, 1, 0, 1, 0, 0, 0, 0, 0]
    grace = _hymn('Faith’s Review and Expectation')
    assert hymnal.indents(grace)[0] == [0, 1, 0, 1]       # Olney prints it
    for h in hymnal.hymns():
        assert [len(x) for x in hymnal.indents(h)] == [len(st) for st in h['stanzas']]


def test_a_refrain_sung_first_is_set_once():
    """Printed before the stanzas, it was taken into each of them, with the
    stanza's number in the middle of a line."""
    import re
    glory = _hymn('All Glory, Laud, and Honor')
    assert glory['refrain_first'] and len(glory['refrain']) == 4
    assert glory['stanzas'][0][0] == 'Thou art the King of Israel,'
    assert [len(st) for st in glory['stanzas']] == [4] * 5
    text = hymnal.plain_text(glory)
    assert text.index('All glory, laud and honor,') < text.index('1. Thou art')
    assert sum(1 for h in hymnal.hymns() if h.get('refrain_first')) == 3
    for h in hymnal.hymns():
        for line in [l for st in h['stanzas'] for l in st] + h.get('refrain', []):
            assert not re.search(r'\b\d+\. ', line), (h['id'], line)


def test_no_stanza_ends_with_the_refrain_the_others_leave_to_it():
    saints = _hymn('For All the Saints')
    assert [len(st) for st in saints['stanzas']] == [3] * 11
    assert saints['refrain'] == ['Alleluia, Alleluia!']


def test_a_name_finds_the_hymns_its_hand_wrote_or_translated():
    """After titles and first lines: the names of those who wrote and
    translated them, a first name no better than a last."""
    watts = hymnal.search('Watts')
    assert len(watts) > 700 and all('watts' in h['_by'] for h in watts)
    assert 'All Creatures of Our God and King' in [h['title'] for h in hymnal.search('Assisi')]
    assert any(h.get('translator', '').startswith('Catherine Winkworth')
               for h in hymnal.search('Winkworth'))
    luther = hymnal.search('Luther')
    assert luther[0]['title'] != 'He Keeps Me Singing'      # Luther B. Bridgers
    # a title that holds the word still comes first
    grace = hymnal.search('grace')
    assert grace[0]['title'] == 'Grace and Providence'


def test_a_name_a_letter_off_finds_it_where_nothing_else_does():
    assert [h['title'] for h in hymnal.search('Assissi')] == \
        [h['title'] for h in hymnal.search('Assisi')]
    assert hymnal.search('Wesly') and hymnal.search('Wesly') == hymnal.search('Wesley')
    # not a short word, and not where something is found as it is
    assert hymnal.search('Wats') == [] or all('wats' in h['_title'] + h['_first'] + h['_by']
                                             for h in hymnal.search('Wats'))


def test_text_labeled_and_cleaned_credits():
    """Hymns labelled 'Text:' in Open Hymnal keep their author and do not
    duplicate their copyright notice into the author line."""
    thirst = hymnal.by_id('openhymnal:281')
    assert thirst is not None
    assert thirst['author'] == 'Anthony Robertson'
    assert hymnal.plain_text(thirst).count('All other rights reserved.') == 1
    arm = hymnal.by_id('openhymnal:334')
    assert arm is not None
    assert arm['author'] == 'Edward H. Plumptre' and arm['year'] == '1864'
    bianco = hymnal.by_id('openhymnal:140')
    assert bianco is not None and bianco['author'] == 'Bianco of Siena'
    spirit = hymnal.by_id('openhymnal:30')
    assert spirit is not None
    assert spirit.get('translator') == 'Catherine Winkworth'
    assert 'by by' not in spirit.get('credit', '')
