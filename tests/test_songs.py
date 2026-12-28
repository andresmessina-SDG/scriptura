"""A pasted song: what is sung goes on the slides, and nothing else does."""
import pytest

import orders
import settings
import slide_items
import songs
from slides import Style

PASTED = """Cornerstone of the Morning

Verse 1
My hope is resting on the word You spoke before the world began
And all my days

Chorus
Holy is the Lamb

Verse 2
When the night is long

(Repeat Chorus x2)

Ana Writer | Bo Writer
CCLI Song # 1234567
© 2015 Some Publishing
For use solely with the SongSelect® Terms of Use.  All rights reserved. www.ccli.com
CCLI License # 99999"""


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(orders, 'ORDERS_FILE', str(tmp_path / 'orders.json'))
    monkeypatch.setattr(orders, '_cache', None)


def test_a_pasted_song_is_sorted_out():
    song = songs.read(PASTED)
    assert song.title == 'Cornerstone of the Morning'
    assert song.order == '1, C, 2, C, C'
    assert song.credit == 'Ana Writer | Bo Writer · © 2015 Some Publishing'
    assert song.licence == '99999'
    assert songs.read(song.words, song.title).words == song.words


def test_only_the_words_are_shown_and_who_wrote_them(monkeypatch):
    monkeypatch.setattr(settings, 'get', lambda k: {
        'song_licence': '99999'}.get(k))
    made = slide_items.build(songs.item(songs.read(PASTED)), Style()).slides
    assert [s.label for s in made] == ['Verse 1', 'Chorus', 'Verse 2',
                                       'Chorus', 'Chorus']
    said = ' '.join(s.words() for s in made)
    assert 'Repeat' not in said and 'Verse' not in said
    assert '© 2015 Some Publishing' in made[0].setting.notice
    assert '99999' in made[0].setting.notice
    assert all(s.setting.centred for s in made)


@pytest.mark.parametrize('pasted,order,names', [
    # printed once, a chorus is sung after each verse
    ('Verse 1\na\n\nChorus\nb\n\nVerse 2\nc', '1, C, 2, C',
     ['Verse 1', 'Chorus', 'Verse 2']),
    # printed again, as it was printed
    ('Verse 1\na\n\nChorus\nb\n\nVerse 2\nc\n\nBridge\nd\n\nChorus\nb',
     '1, C, 2, B, C', ['Verse 1', 'Chorus', 'Verse 2', 'Bridge']),
    ('Estrofa 1\na\n\n[Coro]\nb\n\nEstrofa 2\nc\n\n[Coro]', '1, C, 2, C',
     ['Estrofa 1', 'Coro', 'Estrofa 2']),
    ('Куплет 1\nа\n\nПрипев:\nб\n\nКуплет 2\nв\n\nПрипев', '1, П, 2, П',
     ['Куплет 1', 'Припев', 'Куплет 2']),
    ('V1\na\n\nmore of it\n\nChorus\nb\n\nInstrumental\n\nChorus\nother', '',
     ['Verse 1', 'Chorus', 'Chorus 2']),
    # no names at all: each group is a verse
    ('a\nb\n\nc\nd', '', ['', '']),
])
def test_the_parts_and_their_order(pasted, order, names):
    song = songs.read(pasted)
    assert song.order == order
    assert [p.name for p in songs.parts(song.words)] == names


def test_an_order_is_typed_with_short_names():
    known = songs.parts('Verse 1\na\n\nPre-Chorus\nb\n\nPuente\nc')
    assert [p.key for p in known] == ['1', 'P', 'Pu']
    assert [p.key for p in songs.order_of('1 pu, 1', known)] == ['1', 'Pu', '1']
    assert songs.order_of('1, X', known) is None


def test_words_that_are_no_song_are_left_alone():
    assert not songs.looks_like('Welcome\n\nTag along on Friday')
    assert songs.looks_like(PASTED)


def test_a_song_is_found_by_name_after_its_order_is_deleted(store):
    item = songs.item(songs.read(PASTED))
    orders.keep_song({**item, 'note': 'slowly'})
    orders.delete(orders.create('Sunday', [item]))
    first = slide_items.suggest('cornerstone of the morning')[0]
    assert first == item
    assert slide_items.suggest('holy is the')[0] == item
    assert item in slide_items.suggest('is the lamb')
    assert slide_items.suggest('holy')[0] != item
    orders.forget_song(item['title'])
    assert item not in slide_items.suggest('cornerstone of the morning')


def test_words_from_another_sunday_are_found(store):
    kept = slide_items.text_item('Welcome to Grace Church\nWe are glad')
    orders.create('Last Sunday', [kept])
    assert kept in slide_items.suggest('Welcome')
    assert slide_items.suggest('Welcome')[0] == slide_items.text_item('Welcome')
    assert slide_items.suggest('welcome to grace')[0] == kept


def test_songs_travel_with_a_file_and_a_backup(store):
    item = songs.item(songs.read(PASTED))
    doc = orders.to_file({'title': 'x', 'items': [item]})
    assert doc['version'] == orders.FILE_VERSION
    # A file with nothing new in it still opens in an older Scriptura.
    assert orders.to_file({'title': 'x', 'items': []})['version'] == 1
    orders.from_file(doc)
    assert orders.songs() == [item]
    whole = orders.export_raw()
    assert orders.replace_all(whole) and orders.songs() == [item]
    assert orders.replace_all({'songs': {}}) and orders.songs() == []


def test_a_long_line_is_broken_near_its_middle():
    assert slide_items._halves('Holy is the Lamb') == ['Holy is the Lamb']
    assert slide_items._halves('When the night is long, and I am weary of the '
                               'road ahead') == [
        'When the night is long,', 'and I am weary of the road ahead']
    assert slide_items._halves('x' * 60) == ['x' * 60]


@pytest.mark.parametrize('line', [
    'Words of love are spoken by the King', 'Música de los cielos suena',
    'Música de Dios suena', 'Music by the rivers', 'Text me when you get home'])
def test_a_line_that_is_sung_is_never_taken_for_a_credit(line):
    song = songs.read(f'Verse 1\n{line}\nand so on\n\nChorus\nb')
    assert line in song.words and song.credit == ''


@pytest.mark.parametrize('line', [
    'Words and music by Ana Lee', 'Music: Ana Lee', 'Letra y música de Ana Lee',
    'Слова: Анна Ли', 'Written by Ana Lee', '© 2001 Ana Lee'])
def test_who_wrote_it_is_never_sung(line):
    song = songs.read(f'Verse 1\na\n\nChorus\nb\n{line}')
    assert line not in song.words and song.credit == line


def test_the_same_words_are_offered_once(store):
    orders.create('Last Sunday', [slide_items.text_item('Welcome Home')])
    found = slide_items.suggest('Welcome Home')
    assert found.count(slide_items.text_item('Welcome Home')) == 1
    assert slide_items.text_item('Welcome Home') in slide_items.suggest('welc')


def test_an_older_backup_does_not_wipe_the_songs(store):
    item = songs.item(songs.read(PASTED))
    orders.keep_song(item)
    assert orders.replace_all({'version': 1, 'orders': {}})
    assert orders.songs() == [item]
