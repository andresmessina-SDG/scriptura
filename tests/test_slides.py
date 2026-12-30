"""Setting words on slides: nothing is lost, nothing runs off the edge, and
the leader's + and − always do something."""
import datetime
import re
import zlib
from dataclasses import replace

import pytest

import content
import hymnal
import orders
import slide_items
import slides
import sword_bridge
from slides import Line, Style, Unit

STYLE = Style()


@pytest.fixture
def bible(monkeypatch):
    """Two Bibles of our own: `bible['KJVA'] = [(verse, html), …]`."""
    kept = {'KJVA': [], 'BSB': []}
    monkeypatch.setattr(content, 'text_bible_names', lambda: list(kept))
    monkeypatch.setattr(content, 'load_chapter', lambda m, b, c: kept[m])
    monkeypatch.setattr(content, 'chapter_titles', lambda *a: {})
    monkeypatch.setattr(sword_bridge, 'mapped_chapter', lambda *a: False)
    monkeypatch.setattr(sword_bridge, 'map_verse_to_app',
                        lambda m, b, c, v: v)
    monkeypatch.setattr(sword_bridge, 'map_target_verse',
                        lambda m, b, c, v: v)
    monkeypatch.setattr(sword_bridge, 'rendered_verse_ref',
                        lambda m, b, c, v: (b, c, v))
    return kept


def _fits(slide):
    room = 1080
    for p in slide.placed():
        w, h = p.layout.get_pixel_size()
        assert p.x >= 0 and p.x + w <= slide.style.width
        assert p.y >= 0 and p.y + h <= room


def _text(words):
    return {'kind': 'text', 'title': '', 'words': words}


def test_a_blank_line_starts_a_slide_and_one_does_not():
    made = slide_items.build(_text('one\ntwo\n\n\nthree'), STYLE).slides
    assert [s.words().split() for s in made] == [['one', 'two'], ['three']]


@pytest.mark.parametrize('width', [1440, 1920, 2560])
def test_long_words_are_divided_and_none_are_lost(width):
    said = ' '.join(f'word{n} goes here, and on.' for n in range(400))
    made = slide_items.build(_text(said), replace(STYLE, width=width)).slides
    assert len(made) > 5
    assert ' '.join(s.words() for s in made).split() == said.split()
    for slide in made:
        _fits(slide)


def test_a_long_verse_parts_at_the_end_of_a_sentence():
    said = 'He spoke to them. ' * 90
    made = slide_items.build(_text(said.strip()), STYLE).slides
    assert len(made) > 1
    for slide in made:
        assert slide.words().rstrip().endswith('.')


def test_markup_is_cut_without_breaking_it():
    head, tail = slides.cut_markup('ab<b>cd<i>ef</i>gh</b>ij', 5)
    assert slides.plain(head) + slides.plain(tail) == 'abcdefghij'
    assert slides.plain(head) == 'abcde'
    from gi.repository import Pango
    for part in (head, tail):
        assert Pango.parse_markup(part, -1, '\0')[0]


def test_every_step_changes_the_size():
    item = _text(' '.join(['And it came to pass in those days'] * 30))
    sizes = [slide_items.build(item, replace(STYLE, step=n)).slides[0].size
             for n in range(-4, 5)]
    assert sizes == sorted(set(sizes))


def test_a_hymn_gives_a_verse_to_a_slide_and_can_leave_some_out():
    hymn = next(h for h in hymnal.hymns()
                if len(h['stanzas']) >= 4 and not h.get('refrain')
                and all(len(s) <= 4 for s in h['stanzas']))
    item = {'kind': 'hymn', 'hymn': hymn['id'], 'stanzas': []}
    assert len(slide_items.build(item, STYLE).slides) == len(hymn['stanzas'])
    made = slide_items.build({**item, 'stanzas': [2, 0]}, STYLE).slides
    first = [s.words().split()[:3] for s in made]
    assert first == [hymn['stanzas'][n][0].split()[:3] for n in (2, 0)] or \
        len(made) == 2


@pytest.mark.parametrize('item', [
    *({'kind': 'creed', 'creed': c}
      for c in ('apostles', 'nicene', 'chalcedon', 'athanasian')),
    {'kind': 'question', 'n': 1}, {'kind': 'question', 'n': 107},
])
def test_creeds_and_questions_stay_on_the_slide(item):
    for step in (-3, 0, 3):
        made = slide_items.build(item, replace(STYLE, step=step))
        assert made.slides and not made.problem
        for slide in made.slides:
            _fits(slide)


@pytest.mark.parametrize('item', [
    slide_items.bible_item('NoSuchBible', 'John', 3),
    {'kind': 'hymn', 'hymn': 'none', 'stanzas': []},
    {'kind': 'creed', 'creed': 'none'},
    {'kind': 'question', 'n': 999},
    {'kind': 'collect', 'key': 'none', 'lang': 'en'},
    {'kind': 'picture', 'source': 'file', 'image': 'gone.jpg', 'title': '',
     'caption': '', 'credit': ''},
])
def test_what_cannot_be_shown_says_so_and_stops_nothing(item):
    made = slide_items.build(item, STYLE)
    assert made.problem and not made.slides
    assert slide_items.title(item)


BOOKS = {'isaiah': 'Isaiah', 'jude': 'Jude', 'john': 'John', 'psalm': 'Psalms', '1 john': 'I John'}


@pytest.mark.parametrize('typed,want', [
    ('John 3:16', ('John', 3, [16])),
    ('john 3:16-18', ('John', 3, [16, 17, 18])),
    ('John 3:16–18, 21', ('John', 3, [16, 17, 18, 21])),
    ('Psalm 23', ('Psalms', 23, [])),
    ('1 John 4:8', ('I John', 4, [8])),
    ('Jude 5', ('Jude', 1, [5])), ('Jude 1', ('Jude', 1, [])),
    ('John 3:18-16', None), ('Nahum 1', None), ('John', None), ('', None),
])
def test_a_typed_reference(typed, want):
    assert slide_items.parse_reference(
        typed, lambda name: BOOKS.get(name.casefold())) == want


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(orders, 'ORDERS_FILE', str(tmp_path / 'orders.json'))
    monkeypatch.setattr(orders, '_cache', None)


def test_what_is_typed_can_always_be_added_as_it_stands(store):
    found = slide_items.suggest('Amazing Grace')
    assert found[0]['kind'] == 'hymn'
    assert slide_items.text_item('Amazing Grace') in found


@pytest.mark.parametrize('typed', ['Welcome', 'Offering', 'Sermon', 'Prayer'])
def test_enter_on_a_common_word_adds_the_word_and_not_a_hymn(store, typed):
    first, second = slide_items.suggest(typed)[:2]
    assert first == slide_items.text_item(typed)
    assert second == {'kind': 'cue', 'title': typed}


def test_a_sermon_gives_its_passages_in_order():
    got = slide_items.from_sermon(
        {'title': 'The Shepherd', 'idea': 'He keeps us.',
         'anchors': [{'book': 'Psalms', 'chapter': 23, 'verses': []}],
         'body': '# He leads\nSee John 10:11-12 and John 10:11-12.'},
        {'John': 'John'}, 'KJVA')
    assert [(i['kind'], i.get('layout')) for i in got] == [
        ('text', 'title'), ('text', 'point'), ('bible', None),
        ('bible', 'point')]
    assert got[0]['words'] == 'The Shepherd\nPsalm 23'
    assert got[-1]['verses'] == [11, 12] and got[-1]['point'] == 'He leads'


@pytest.mark.parametrize('body, kinds', [
    ('# He leads (John 10:3)', ['point']),
    ('# He leads\n\nJohn 10:3, and John 10:9', ['point', None]),
    ('# He leads\nFirst, a story.\nJohn 10:3', ['section', None]),
    ('# He leads\nRead John 10 at home', ['section', None]),    # a chapter
    ('# He leads\n# He feeds\nJohn 10:9', ['section', 'point']),
    ('# ' + 'word ' * 50 + '\nJohn 10:9', ['section', None]),
    ('John 10:9', [None])])
def test_a_heading_takes_the_passage_right_after_it(body, kinds):
    got = slide_items.from_sermon(
        {'title': '', 'idea': '', 'anchors': [], 'body': body},
        {'John': 'John'}, 'KJVA')
    assert [i.get('layout') for i in got] == kinds
    assert [orders.clean(i) for i in got] == got



SERMON = """Good morning.

# He leads
Think of a *shepherd*.
- He goes first

In John 10:3 he calls, and in John 10:9 he feeds.
So come.
# He stays
Amen."""


def _sermon_items(body=SERMON):
    return slide_items.from_sermon(
        {'title': 'The Shepherd', 'idea': '', 'anchors': [], 'body': body},
        {'John': 'John'}, 'KJVA')


def test_a_sermons_words_go_with_what_shows_while_they_are_said():
    got = _sermon_items()
    named = 'In John 10:3 he calls, and in John 10:9 he feeds.'
    assert [i.get('sermon') for i in got] == [
        'Good morning.', 'Think of a shepherd.\n• He goes first', named,
        f'{named}\nSo come.', 'Amen.']
    assert [orders.clean(i) for i in got] == got


def test_words_before_anything_to_show_are_not_lost():
    got = slide_items.from_sermon(
        {'title': '', 'idea': '', 'anchors': [],
         'body': 'Hello.\n\n|a|b|\n|-|-|\n|c|d|\n# One\nTwo.'}, {}, '')
    assert [i['sermon'] for i in got] == ['Hello.\n\na\tb\nc\td\nTwo.']


def test_a_slide_left_out_leaves_its_words_to_the_one_before():
    got = _sermon_items()
    named = 'In John 10:3 he calls, and in John 10:9 he feeds.'

    def said(*picked, words=True):
        return [i.get('sermon') for i in slide_items.chosen(
            got, [n in picked for n in range(5)], words)]
    assert said(0, 1, 2) == [
        'Good morning.', 'Think of a shepherd.\n• He goes first',
        f'{named}\n\nSo come.\n\nHe stays\nAmen.']
    assert said(4) == [
        'Good morning.\n\nHe leads\nThink of a shepherd.\n• He goes first'
        f'\n\n{named}\n\nSo come.\n\nAmen.']
    assert said(0, 4, words=False) == [None, None]
    assert said() == []
    assert got[0]['sermon'] == 'Good morning.'      # what was offered stays


def test_the_printed_order_does_not_hold_the_sermon():
    assert 'Amen' not in slide_items.as_text('Sunday', _sermon_items())


def test_a_new_order_is_named_for_the_coming_sunday():
    import datetime
    from i18n import format_date
    for day, sunday in ((21, 27), (26, 27), (27, 27)):
        assert slide_items.next_sunday(datetime.date(2026, 12, day)) == \
            format_date(datetime.date(2026, 12, sunday))


def _passage(verses=(), second=''):
    return slide_items.bible_item('KJVA', 'John', 3, list(verses), second)


def test_a_passage_shows_its_own_verses_and_names_them(bible):
    bible['KJVA'] = [(n, f'Verse {n} says this.') for n in range(1, 37)]
    made = slide_items.build(_passage([16, 17, 18]), STYLE).slides
    said = ' '.join(s.words() for s in made)
    assert 'Verse 16 says' in said and 'Verse 18 says' in said
    assert 'Verse 15' not in said and 'Verse 19' not in said
    assert made[0].foot == ('John 3:16–18 · KJVA',)
    one = slide_items.build({**_passage([16, 17, 18]), 'one': True}, STYLE)
    assert [s.label for s in one.slides] == ['verse 16', 'verse 17',
                                             'verse 18']


def test_two_bibles_keep_their_verses_side_by_side(bible):
    bible['KJVA'] = [(n, f'First {n}.') for n in (16, 17, 18)]
    bible['BSB'] = [(n, f'Second {n}.') for n in (16, 18)]
    made = slide_items.build(_passage([16, 17, 18], 'BSB'),
                             Style(one_verse=True)).slides
    assert ['Second' in s.words() for s in made] == [True, False, True]
    assert all('First' in s.words() for s in made)
    # P: one of them only, without opening anything again.
    made = slide_items.build(_passage([16], 'BSB'), Style(second=False)).slides
    assert 'Second' not in made[0].words() and len(made[0].foot) == 1


def test_verse_numbers_can_be_left_off_and_never_end_a_line(bible):
    bible['KJVA'] = [(n, 'He came unto his own.') for n in range(1, 4)]
    with_, without = (slide_items.build(_passage(), Style(numbers=on)).slides
                      for on in (True, False))
    assert '2' in with_[0].words() and '2' not in without[0].words()
    assert '\u2060' in with_[0].units[1].cols[0][0].markup


def test_a_passage_the_bible_does_not_have_says_so(bible):
    bible['KJVA'] = [(1, 'One.')]
    assert slide_items.build(_passage([99]), STYLE).problem
    bible['KJVA'] = []
    assert slide_items.build(_passage(), STYLE).problem


def test_a_passage_over_a_chapter_end_is_an_item_for_each():
    find = lambda name: BOOKS.get(name.casefold())      # noqa: E731
    name, parts = slide_items.across('Isaiah 52:13-53:12', 'KJVA', '', find)
    assert name == 'Isaiah 52:13–53:12'
    assert [(p['chapter'], p['verses']) for p in parts] == [
        (52, [13, 14, 15]), (53, [])]
    for typed in ('Isaiah 53:1-12', 'Isaiah 53:5-52:1', 'Nahum 1:1-2:3', ''):
        assert slide_items.across(typed, 'KJVA', '', find) == ('', [])


def _short(items):
    return [(p['book'], p['chapter'], p['verses'][:1] + p['verses'][-1:])
            for p in items]


@pytest.mark.parametrize('typed, want', [
    ('John 3:16; Isaiah 6; Jude 5', [
        ('John', 3, [16, 16]), ('Isaiah', 6, []), ('Jude', 1, [5, 5])]),
    ('John 3:16-18\nJude 5\n', [('John', 3, [16, 18]), ('Jude', 1, [5, 5])]),
    ('John 3:16, 18, Isaiah 6:1; 9:6', [
        ('John', 3, [16, 18]), ('Isaiah', 6, [1, 1]), ('Isaiah', 9, [6, 6])]),
    ('Isaiah 52:13-53:12; 55', [
        ('Isaiah', 52, [13, 15]), ('Isaiah', 53, []), ('Isaiah', 55, [])]),
    ('John 3:16', []), ('John 3:16; coffee', []), ('John 3:16; Isaiah 6; 99', []),
    ('Welcome; please sit', []), ('; 3', []), ('', []),
])
def test_a_list_of_passages_is_taken_whole_or_not_at_all(typed, want):
    find = lambda name: BOOKS.get(name.casefold())      # noqa: E731
    assert _short(slide_items.several(typed, 'KJVA', '', find)) == want


@pytest.mark.parametrize('book, ref, want', [
    ('Acts', '6:8–7:5, 47–60', [('Acts', 6, [8, 15]), ('Acts', 7, [1, 60])]),
    ('Genesis', '1–2:3', [('Genesis', 1, []), ('Genesis', 2, [1, 3])]),
    ('2 Chronicles', '26–27', [('2 Chronicles', 26, []),
                               ('2 Chronicles', 27, [])]),
    ('Ezra', '1, 3', [('Ezra', 1, []), ('Ezra', 3, [])]),
    ('Job', '29, 30:1', [('Job', 29, []), ('Job', 30, [1, 1])]),
    ('Philemon', '1–25', [('Philemon', 1, [])]),
    ('Luke', '22:39–42, 45–23:1', [('Luke', 22, [39, 71]),
                                   ('Luke', 23, [1, 1])]),
    ('Matthew', '26:1–20; John 13:3–17; Matt 26:40–27:2', [
        ('Matthew', 26, [1, 20]), ('John', 13, [3, 17]),
        ('Matthew', 26, [40, 75]), ('Matthew', 27, [1, 2])]),
])
def test_a_lectionary_reference_becomes_chapters_and_verses(book, ref, want):
    got = [(b, c, v[:1] + v[-1:]) for b, c, v in
           slide_items._reading('KJVA', book, ref)]
    assert got == want


@pytest.mark.parametrize('tradition', [
    'anglican', 'roman', 'orthodox', 'orthodox_old'])
def test_every_day_of_a_year_can_be_read(tradition):
    import datetime
    import lectionary
    if 'KJVA' not in content.text_bible_names():
        pytest.skip('KJVA not installed')
    for n in range(366):
        day = datetime.date(2027, 1, 1) + datetime.timedelta(n)
        for evening in (False, True) if tradition == 'anglican' else (False,):
            got = slide_items.readings(day, evening, tradition, 'KJVA')
            for item in got:
                if item['kind'] == 'bible' and item['module'] == 'KJVA':
                    count = slide_items.last_verse(
                        'KJVA', item['book'], item['chapter'])
                    assert all(1 <= v <= count for v in item['verses']), item
            if tradition == 'anglican':
                assert len(got) >= 3, day
            elif tradition == 'roman':
                assert bool(got) == (lectionary.mass(day) is not None), day
    assert slide_items.readings(day, False, 'baptist', 'KJVA') == []


def test_a_lesson_from_beyond_the_66_keeps_its_own_verses(monkeypatch):
    import datetime
    import lectionary
    day = datetime.date(2026, 11, 3)
    lesson = {'book': 'Wisdom', 'chapter': 6, 'ref': '6:22–7:14',
              'apocrypha': True}
    monkeypatch.setattr(lectionary, 'lessons', lambda *_a: [lesson])
    monkeypatch.setattr(sword_bridge, 'verse_count',
                        lambda _b, c, m=None: {6: 25, 7: 30}.get(c, 1)
                        if m else 1)
    got = slide_items.readings(day, True, 'anglican', 'ESV')[-2:]
    assert [(i['module'], i['chapter'], i['verses'][:1], i['verses'][-1:])
            for i in got] == [('KJVA', 6, [22], [25]), ('KJVA', 7, [1], [14])]


@pytest.mark.parametrize('book, ref, want', [
    ('Mark', '9:16–28', ('Mark', 9, 17, 29)),
    ('Hosea', '14:2–10', ('Hosea', 14, 1, 9)),
    ('John', '3:16–21', ('John', 3, 16, 21)),
    ('Daniel', '3:25, 34–45', None),
])
def test_the_missals_verses_are_numbered_as_the_vulgate(monkeypatch, book, ref,
                                                        want):
    import datetime
    import lectionary
    monkeypatch.setattr(lectionary, 'mass', lambda _d: {
        'epistle': None, 'gospel': {'book': book, 'ref': ref}})
    got, = slide_items.readings(datetime.date(2027, 1, 1), False, 'roman',
                                'KJVA')
    if want is None:
        assert got['kind'] == 'text' and got['words'] == f'{book} {ref}'
    else:
        assert (got['book'], got['chapter'], got['verses'][0],
                got['verses'][-1]) == want


def test_a_picture_is_found_by_its_name_or_painter(monkeypatch):
    import imagery_bridge
    import paths
    row = {'kind': 'painting', 'caption': None, 'year': 1480,
           'attribution': 'Uffizi', 'source_url': ''}
    monkeypatch.setattr(imagery_bridge, 'catalog', lambda: [
        {**row, 'title': t, 'artist': a,
         'path': paths.imagery_dir() + f'/images/{i}.jpg'}
        for i, (t, a) in enumerate([
            ('Mary at the Baptism of Jesus', 'A'), ('The Baptism of Jesus', 'Doré'),
            ('Jesus after the Baptism', 'B')])])
    named = lambda t: [p['image'] for p in slide_items.pictures(t)]  # noqa: E731
    assert named('baptism of jesus') == ['images/1.jpg', 'images/0.jpg']
    assert named('jesus baptism') == [f'images/{i}.jpg' for i in range(3)]
    assert named('dore baptism') == ['images/1.jpg']
    assert named('aptism') == [] and named('  ') == []
    assert slide_items.pictures('flood tablet')[0]['source'] == 'stone'


def test_the_slides_are_saved_as_a_file_of_pages(tmp_path, monkeypatch):
    import paths
    from gi.repository import GdkPixbuf
    monkeypatch.setattr(paths, 'order_pictures_dir', lambda: str(tmp_path))
    for ending in ('jpeg', 'png'):
        GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, ending == 'png', 8, 40,
                             20).savev(str(tmp_path / f'a.{ending}'), ending,
                                       [], [])
    made = [s for item in (
        _text('one\n\ntwo'),
        *({'kind': 'picture', 'source': 'file', 'image': f'a.{e}',
           'title': '', 'caption': 'c', 'credit': ''} for e in ('jpeg', 'png'))
    ) for s in slide_items.build(item, STYLE).slides]
    data = slides.pdf(made)
    assert data.startswith(b'%PDF') and len(made) == 4
    inside = b''
    for part in re.findall(rb'stream\r?\n(.*?)endstream', data, re.DOTALL):
        try:
            inside += zlib.decompress(part)
        except zlib.error:
            pass                    # the picture itself
    assert len(re.findall(rb'/Type /Page\b', data + inside)) == 4
    assert data.count(b'/DCTDecode') == 1


def test_words_with_no_spaces_are_still_divided():
    said = '起初神创造天地地是空虚混沌渊面黑暗' * 60
    made = slide_items.build(_text(said), STYLE).slides
    assert len(made) > 1 and ''.join(s.words() for s in made) == said
    for slide in made:
        _fits(slide)


def test_a_file_that_is_no_picture_says_so(tmp_path, monkeypatch):
    import paths
    monkeypatch.setattr(paths, 'order_pictures_dir', lambda: str(tmp_path))
    (tmp_path / 'bad.jpg').write_text('nope')
    made = slide_items.build(
        {'kind': 'picture', 'source': 'file', 'image': 'bad.jpg',
         'title': '', 'caption': '', 'credit': ''}, STYLE)
    assert made.problem and not made.slides
    assert slides._texture(str(tmp_path / 'bad.jpg')) is None


def test_a_paragraph_inside_a_verse_starts_a_line():
    lines, _on = slide_items._verse_lines(
        'in Asia:<lb/><lb/>Grace to you', 4, {'open': None, 'at_ls': True},
        False, False)
    first, second = (slides.plain(line.markup) for line in lines)
    assert first.endswith('in Asia:') and second == 'Grace to you'


def test_a_verse_presented_from_the_page_opens_its_slide(bible):
    bible['KJVA'] = [(n, f'Verse {n} says this.') for n in range(1, 37)]
    item = slide_items.bible_item('KJVA', 'John', 3)
    first = [s.units[0].verse for s in slide_items.build(
        {**item, 'from': 12}, STYLE).slides]
    assert 12 in first


# ── What people type ─────────────────────────────────────────────────────────

def _find(_module):
    names = {'john': 'John', 'jude': 'Jude', 'genesis': 'Genesis',
             'romans': 'Romans', '1 corinthians': 'I Corinthians'}
    return lambda said: names.get(said.casefold())


@pytest.mark.parametrize('typed,want', [
    ('John 3:16b', [('John', 3, [16])]),
    ('Romans 8:38f', [('Romans', 8, [38, 39])]),
    ('Romans 8:36ff', [('Romans', 8, [36, 37, 38, 39])]),
    ('Genesis 1-2', [('Genesis', 1, []), ('Genesis', 2, [])]),
    ('Jude 3-5', [('Jude', 1, [3, 4, 5])]),
    ('First Corinthians chapter 13', [('I Corinthians', 13, [])]),
    ('John 3 verse 16', [('John', 3, [16])]),
    ('John 3v16', [('John', 3, [16])]),
    ('John 3:35-4:2', [('John', 3, [35, 36]), ('John', 4, [1, 2])]),
    ('Welcome', []), ('Room 101', []),
])
def test_a_reference_as_people_say_it(typed, want):
    found = slide_items.passages(typed, 'KJVA', '', _find)
    assert [(i['book'], i['chapter'], i['verses']) for i in found.items] == want


def test_a_bible_named_with_the_passage(monkeypatch):
    monkeypatch.setattr(content, 'text_bible_names',
                        lambda: ['KJVA', 'ESV', 'SpaRV1909'])

    def said(typed):
        found = slide_items.passages(typed, 'KJVA', 'ESV', _find)
        return ([(i['module'], i['second']) for i in found.items],
                found.missing)
    assert said('John 3:16 ESV') == ([('ESV', '')], '')
    assert said('John 3:16 (rv1909)') == ([('SpaRV1909', 'ESV')], '')
    # One that is not here: the passage all the same, and its name to say so.
    assert said('John 3:16 NIV') == ([('KJVA', 'ESV')], 'NIV')
    assert said('John 3:16 ESV; Romans 5:8') == (
        [('ESV', ''), ('KJVA', 'ESV')], '')
    assert said('John 3:16 please') == ([], '')


# ── One's own words ──────────────────────────────────────────────────────────

def test_ones_own_words_can_be_bold_a_heading_or_a_list():
    made = slide_items.build(slide_items.text_item(
        '# News\n- Potluck on *Saturday*\n- 5 * 3 * 2 & more'), Style()).slides
    lines = made[0].units[0].cols[0]
    assert 'weight="bold"' in lines[0].markup and lines[1].level == 1
    assert '<i>Saturday</i>' in lines[1].markup
    assert '5 * 3 * 2 &amp; more' in lines[2].markup
    assert not made[0].setting.centred
    answer = slide_items.text_item('Leader: Give thanks.\n**People: Amen.**')
    made = slide_items.build(answer, Style()).slides
    assert '<b>People: Amen.</b>' in made[0].units[0].cols[0][1].markup
    assert slide_items.title(slide_items.text_item('**News**')) == 'News'


@pytest.mark.parametrize('line,bold', [
    ('x', '**x**'), ('**x**', 'x'), ('# News', '# **News**'),
    ('- a', '- **a**'), ('- **a**', '- a'), ('', '')])
def test_bold_and_back(line, bold):
    assert slide_items.embolden(line) == bold


@pytest.mark.parametrize('line,sign,now', [
    ('x', '- ', '- x'), ('- x', '- ', 'x'), ('# x', '- ', '- x'), ('', '- ', '- ')])
def test_a_point_and_back(line, sign, now):
    assert slide_items.begun(line, sign) == now


def test_what_has_no_slide_is_in_the_order_and_on_paper():
    cue = orders.clean({'kind': 'cue', 'title': 'Prayer', 'note': 'Ana'})
    gone = {**slide_items.text_item('x y'), 'skip': True}
    assert slide_items.build(cue, Style()) == slide_items.Built([])
    assert slide_items.build(gone, Style()) == slide_items.Built([])
    assert slide_items.as_text('Sunday', [gone, cue]) == (
        'Sunday\n\n1. Prayer\n   Ana\n')


def test_only_what_is_known_is_kept_of_an_item():
    kept = orders.clean({'kind': 'text', 'title': '', 'words': 'a', 'note': ' ',
                         'skip': 'yes', 'every': 9999, 'other': 1})
    assert kept == slide_items.text_item('a')
    assert orders.clean({'kind': 'countdown', 'to': '25:00'}) is None


# ── A countdown ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('now,left', [
    ('10:25:00', '5:00'), ('10:29:59', '0:01'), ('10:30:00', '0:00'),
    ('10:45:00', '0:00'), ('09:00:00', '1:30:00'), ('21:00:00', '13:30:00'),
])
def test_the_time_left(now, left):
    at = datetime.datetime.fromisoformat(f'2026-12-27 {now}')
    assert slides.time_left('10:30', at) == left
    # Between two seconds it shows the one that is not over.
    half = at + datetime.timedelta(milliseconds=-500)
    if now == '10:30:00':
        assert slides.time_left('10:30', half) == '0:01'


def test_a_countdown_is_drawn_and_printed():
    made = slide_items.build({'kind': 'countdown', 'to': '10:30',
                              'words': 'We begin in'}, Style()).slides
    assert made[0].words() == 'We begin in\n10:30'
    for look in slides.LOOKS:
        placed = slides._count_down(replace(made[0], style=Style(look=look)),
                                    '13:30:00')
        assert all(p.layout.get_line_count() == 1 for p in placed)
        assert placed[0].y >= 0 and placed[1].y > placed[0].y
    assert slides.pdf(made).startswith(b'%PDF')


def test_a_countdown_stays_on_the_slide_at_any_size():
    made = slide_items.build(
        {'kind': 'countdown', 'to': '10:30', 'words': 'The baptism of our new '
         'members and the Supper of the Lord begin in'}, Style()).slides[0]
    for width in (1440.0, 1920.0):
        for step in (-9, 0, 12):
            words, figures = slides._count_down(
                replace(made, style=Style(step=step, width=width)), '13:30:00')
            assert words.y >= 0 and figures.layout.get_line_count() == 1
            assert (figures.y + figures.layout.get_pixel_size()[1]) <= slides.H


def test_the_same_lines_are_measured_once(monkeypatch):
    """Psalm 119, a verse to a slide, was set 2,464 times to find its size."""
    units = [Unit(((Line(f'A verse of some length, number {n}, to be set'),),),
                  joins=(False,), breaks=True) for n in range(20)]
    asked = []
    real = slides._set
    monkeypatch.setattr(slides, '_set', lambda lines, size, *a: (
        asked.append((tuple(lines), size)), real(lines, size, *a))[1])
    slides._extent.cache_clear()
    assert len(slides.make(units, Style(), slides.Setting(60, 110))) == 20
    assert len(asked) == len(set(asked))
