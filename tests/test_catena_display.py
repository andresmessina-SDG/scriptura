"""Tests for catena_reader — how a voice is named, dated and placed, the order
of the page, the references in a quotation, and the page itself driven as the
pane drives it. Suffix/title normalization is the pack build's (see
test_catena_build)."""

import pytest

import catena_bridge
import catena_reader
from catena_reader import (_author_name, _category_name, _date, _passage,
                           _preview, _source_markup, _work, arrange,
                           references)


def _key(chapter, verse):
    return catena_bridge._encode(chapter, verse)


def _voice(author='Tertullian', year=220, start=(3, 16), end=None,
           category='Early Fathers (Pre-Nicaea)', id=1, **kw):
    e = {'id': id, 'start': _key(*start), 'end': _key(*(end or start)),
         'author': author, 'author_suffix': None, 'year': year,
         'category': category, 'source_title': 'Homily', 'source_url': None,
         'wiki_url': None, 'text': 'Grace and peace.', 'translation': 0}
    e.update(kw)
    return e


def test_category_name_translates_known_shortens_display():
    # The DB key is the full upstream category; the display name is shorter.
    assert _category_name('Eastern & Byzantine Theology') == 'Eastern & Byzantine'
    assert _category_name('Western & Medieval Theology') == 'Western & Medieval'


def test_category_name_passes_unknown_value_through():
    assert _category_name('Uncategorized') == 'Uncategorized'


def test_preview_prefers_sentence_boundary():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 70) + '. ' + 'b' * 200
    p = _preview(text)
    assert p == 'a' * (n - 70) + '.'


def test_preview_falls_back_to_word_cut():
    text = 'word ' * 200
    p = _preview(text)
    assert p.endswith('…')
    assert len(p) <= catena_reader._PREVIEW_CHARS + 1


def test_preview_ignores_too_early_sentence_break():
    text = 'Short. ' + 'a' * 400
    assert _preview(text).endswith('…')


def test_preview_word_cut_sheds_clause_punctuation():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 8) + ' flesh, and more words beyond the window'
    p = _preview(text)
    assert p.endswith('flesh…')


def test_preview_word_cut_sheds_dangling_dash_and_its_space():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 9) + ' earth - the Lord, the God of hosts'
    p = _preview(text)
    assert p.endswith('earth…')


def test_preview_never_doubles_a_source_ellipsis():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 9) + ' earth … and more words beyond the window'
    p = _preview(text)
    assert p.endswith('earth …')
    assert not p.endswith('……')


def test_an_author_takes_the_name_the_readers_language_gives_him(monkeypatch):
    monkeypatch.setattr(catena_reader, 'current_language', lambda: 'es')
    assert _author_name('Augustine of Hippo') == 'Agustín de Hipona'
    # The suffix's template is the catalogue's; the name inside is the table's.
    _title, suffix = _work(_voice(
        author_suffix='(as quoted by Eusebius of Caesarea, AD 339)'))
    assert 'Eusebio de Cesarea' in suffix and '339' in suffix


def test_a_name_the_table_lacks_stays_english(monkeypatch):
    monkeypatch.setattr(catena_reader, 'current_language', lambda: 'ru')
    assert _author_name('Nobody of Nowhere') == 'Nobody of Nowhere'


def test_aquinas_is_named_once():
    title, suffix = _work(_voice(
        source_title='Catena Aurea by Aquinas',
        author_suffix='(as quoted by Aquinas, AD 1274)'))
    assert title == 'in Aquinas’s Catena Aurea' and suffix == ''


def test_a_year_is_called_a_death_only_where_that_is_confirmed():
    assert _date(_voice('Augustine of Hippo', 430)) == 'died 430'
    assert _date(_voice('Tertullian', 220)) == 'c. 220 AD'
    assert _date(_voice('1 Corinthians', 55)) == 'c. 55 AD'
    assert _date(_voice('Nobody of Nowhere', 9999)) == ''
    assert _date(_voice('Nobody of Nowhere', None)) == ''


def test_a_voice_names_the_passage_it_is_about_unless_it_is_this_verse():
    assert _passage(_voice(start=(3, 16))) == '3:16'
    assert _passage(_voice(start=(3, 16), end=(3, 21))) == '3:16–21'
    wide = _voice(start=(7, 8), end=(11, 10))
    assert _passage(wide) == '7:8–11:10'
    assert '7:8–11:10' in _source_markup(wide, _key(9, 5))
    assert '3:16' not in _source_markup(_voice(), _key(3, 16))


def test_a_translation_with_no_translator_says_so():
    line = _source_markup(
        _voice(translation=catena_bridge.NEW_TRANSLATION), _key(3, 16))
    assert 'no translator named' in line
    line = _source_markup(
        _voice(translation=catena_bridge.MACHINE_TRANSLATION), _key(3, 16))
    assert 'machine' in line


def test_the_page_names_a_writer_once_and_this_verse_comes_first():
    here = _key(3, 16)
    entries = [
        _voice('Ignatius of Antioch', 108, (3, 1), (3, 36), id=1),
        _voice('Tertullian', 220, (3, 1), (3, 36), id=2),
        _voice('Tertullian', 220, id=3),
        _voice('Augustine of Hippo', 430, id=4,
               category='Western & Medieval Theology'),
        _voice('Tertullian', 220, id=5),
    ]
    page = arrange(entries, here)
    assert [(cat, [(w.author, [e['id'] for e in w.voices]) for w in writers])
            for cat, writers in page] == [
        ('Early Fathers (Pre-Nicaea)', [
            ('Tertullian', [3, 5, 2]), ('Ignatius of Antioch', [1])]),
        ('Western & Medieval Theology', [('Augustine of Hippo', [4])])]
    # The search's own find stands first of its writer's.
    assert arrange(entries, here, picked=2)[0][1][-1].voices[0]['id'] == 2


def test_references_are_found_but_not_in_the_doubtful_psalms():
    text = 'See John 3:16, Psalm 22:1 and Psalm 2:7, and John 40:1.'
    assert [(text[a:b], ref) for a, b, ref in references(text)] == [
        ('John 3:16', ('John', 3, 16)), ('Psalm 2:7', ('Psalms', 2, 7))]


def test_every_condemned_writer_is_one_the_pack_names():
    """The table is keyed by the pack's spelling; the names table has every
    writer in it."""
    known = {'Heracleon', 'Valentinus', 'Aerius of Sebaste'}
    for name in (*catena_reader._CONDEMNED, *catena_reader._CONDEMNED_LATER):
        assert (name in known or catena_bridge.died(name)
                or catena_bridge.author_name(name, 'es') != name), name


def test_a_pseudonymous_author_is_never_named_as_the_real_one():
    """Pseudo-Athanasius's Wikipedia link is Athanasius's own page, so its
    Wikidata labels name Athanasius. The build drops them."""
    for lang in ('es', 'ru'):
        assert catena_bridge.author_name('Pseudo-Athanasius', lang) == 'Pseudo-Athanasius'


def _buttons(widget, css):
    from gi.repository import Gtk
    out, stack = [], [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, Gtk.Button) and w.has_css_class(css):
            out.append(w)
        c, kids = w.get_first_child(), []
        while c is not None:
            kids.append(c)
            c = c.get_next_sibling()
        stack.extend(reversed(kids))
    return out


@pytest.fixture
def page(monkeypatch):
    """A page over ten voices on every verse but John 3:17, which has two."""
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    import imagery_bridge
    import sermons
    west = 'Western & Medieval Theology'
    ten = [_voice(f'Father {i // 2}', 200 + i, id=i,
                  category=west if i > 5 else 'Early Fathers (Pre-Nicaea)')
           for i in range(10)]
    monkeypatch.setattr(
        catena_bridge, 'lookup',
        lambda _b, _c, v: list(ten[:2] if v == 17 else ten if v else []))
    monkeypatch.setattr(catena_bridge, 'neighbours',
                        lambda *_a: ((3, 15), (3, 17)))
    monkeypatch.setattr(imagery_bridge, 'places_for', lambda *_a: [])
    monkeypatch.setattr(sermons, 'most_recent',
                        lambda: {'id': 's1', 'title': 'Draft'})
    reader = catena_reader.CatenaReader()
    reader.render_for('John', 3, 16)
    reader.ten = ten
    return reader


def test_the_rest_of_a_writer_opens_under_the_first(page):
    assert len(page._blocks) == 5 and len(page._cards) == 5
    more = _buttons(page._list, 'catena-rest')
    assert len(more) == 5 and more[0].get_label() == '1 more from Father 0'
    more[0].emit('clicked')
    assert len(page._cards) == 6
    assert len(_buttons(page._list, 'catena-rest')) == 4


def test_a_tradition_stays_from_verse_to_verse_and_a_writer_does_not(page):
    west = 'Western & Medieval Theology'
    page._set_category(west)
    page._set_author('Father 4')
    assert list(page._blocks) == ['Father 4'] and len(page._cards) == 2
    page.render_for('John', 3, 17)
    assert page._category_filter == west and page._author_filter is None
    # None of it here: say so, with the way back.
    assert not page._blocks
    back, = _buttons(page._list, 'catena-more')
    back.emit('clicked')
    assert page._category_filter is None and list(page._blocks) == ['Father 0']


def test_the_line_of_centuries_is_for_a_verse_with_many_voices(page):
    assert page._strip.get_visible()
    page.render_for('John', 3, 17)
    assert not page._strip.get_visible()


def test_a_voice_found_by_the_search_is_opened_where_it_stands(page):
    page._set_category('Western & Medieval Theology')
    page.open_voice('John', (3, 18), 3)
    assert (page._chapter, page._verse) == (3, 18)
    assert page._category_filter is None
    assert 3 in page._cards and 2 not in page._cards


def test_a_new_pack_without_the_chosen_writer_shows_the_rest(page, monkeypatch):
    page._set_author('Father 4')
    monkeypatch.setattr(catena_bridge, 'lookup', lambda *_a: page.ten[:4])
    monkeypatch.setattr(catena_bridge, 'generation', lambda: 99)
    page.render_for('John', 3, 16)
    assert page._author_filter is None and len(page._blocks) == 2


def test_the_page_keeps_what_is_open_when_nothing_moved(page):
    first = page._blocks['Father 0']
    page.render_for('John', 3, 16)
    assert page._blocks['Father 0'] is first


def test_one_font_size_is_loaded_once(page, monkeypatch):
    loads = []
    orig_load = page._font_provider.load_from_data
    monkeypatch.setattr(
        page._font_provider, 'load_from_data',
        lambda data: (loads.append(data), orig_load(data))[1])
    page.apply_font_size(14)
    page.apply_font_size(14)
    assert len(loads) == 1


def test_copy_timers_end_with_the_page(page):
    from gi.repository import Gtk
    btn = Gtk.Button()
    page._on_copy(btn, page.ten[0], 'Grace')
    first_sid = page._copy_timers[btn]
    page._on_copy(btn, page.ten[0], 'Grace')
    assert page._copy_timers[btn] != first_sid
    page._rebuild()
    assert page._copy_timers == {}


def test_tab_passes_over_words_to_read_and_stops_at_a_reference(page):
    from gi.repository import Gtk
    from gtk_utils import ReadingLabel
    forward = Gtk.DirectionType.TAB_FORWARD
    plain = ReadingLabel(label='Grace')
    assert plain.get_selectable() and plain.get_focusable()
    assert not plain.child_focus(forward)
    followed = []
    quote = catena_reader.QuoteLabel(followed.append, lambda *_a: None)
    window = Gtk.Window(child=quote)
    quote.show_text('Grace and peace.', page.ten[0])
    assert not quote.child_focus(forward)
    quote.show_text('See John 3:16 and Psalm 2:7.', page.ten[0])
    assert quote.child_focus(forward) and quote._at == 0
    assert quote.child_focus(forward) and quote._at == 1
    from gi.repository import Gdk
    quote._on_key(None, Gdk.KEY_Return, 0, 0)
    assert followed == [('Psalms', 2, 7)]
    assert not quote.child_focus(forward)
    window.destroy()


def test_no_label_to_read_is_made_a_place_tab_cannot_leave():
    """`set_selectable(True)` with `set_focusable(False)` holds Tab for good:
    gtk_utils.ReadingLabel is the way."""
    import pathlib
    import re
    root = pathlib.Path(catena_reader.__file__).parent
    for path in root.glob('*.py'):
        code = path.read_text(encoding='utf-8')
        for m in re.finditer(r'(\w+)\.set_focusable\(False\)', code):
            near = code[max(0, m.start() - 600):m.end() + 200]
            if f'{m[1]}.set_selectable(True)' in near:
                assert f'{m[1]}.set_can_focus(False)' in near, path.name
