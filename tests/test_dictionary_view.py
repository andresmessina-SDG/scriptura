"""The article view, its glance, and the page's list of headings."""
import re
from pathlib import Path

import gi
import pytest

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk  # noqa: E402

import dictionary_articles  # noqa: E402
import dictionary_view as dv  # noqa: E402
from dictionary_articles import Article  # noqa: E402


class Table(list):
    def at(self, text):
        import bisect
        return bisect.bisect_left([k.encode() for k in self], text.encode())


HEADINGS = Table(['AARON', 'ABEL', 'ABEL-MEHOLAH', 'MOUNT', 'OLIVES, MOUNT OF'])


def test_typing_lists_openers_then_later_words():
    every = list(range(len(HEADINGS)))
    assert [HEADINGS[i] for i in dv.matches(HEADINGS, every, 'mou')] == [
        'MOUNT', 'OLIVES, MOUNT OF']
    assert [HEADINGS[i] for i in dv.matches(HEADINGS, every, ' abel ')] == [
        'ABEL', 'ABEL-MEHOLAH']
    assert dv.matches(HEADINGS, every, '') is every
    assert list(dv.matches(HEADINGS, range(5), 'mou')) == [3]


def test_a_glance_stops_after_a_sentence_or_a_few_lines():
    text = 'One sentence here. ' * 30
    stop = dv._cut(text, 100)
    assert 0 < stop <= 100 and text[:stop].endswith('.')
    lines = '\n'.join(f'• item {n}' for n in range(30))
    assert lines[:dv._cut(lines, 300)].count('\n') < dv.GLANCE_LINES


@pytest.fixture
def view(monkeypatch):
    if Gdk.Display.get_default() is None:
        pytest.skip('no display')
    Adw.init()
    monkeypatch.setattr(dictionary_articles, 'headings', lambda n: None)
    monkeypatch.setattr(
        dictionary_articles, 'heading_for',
        lambda n, text: text.strip(' .').upper()
        if text.strip(' .') in ('Cain', 'Seth') else '')
    said = []
    v = dv.ArticleView(lambda *r: said.append(r),
                       lambda m, k: said.append((m, k)), lambda: 'KJV')
    v.said = said
    return v


def _text(v):
    return v.get_buffer().get_text(*v.get_buffer().get_bounds(), False)


ARTICLE = Article('D', 'ABEL', 0, (
    'Son of Adam, <reference osisRef="Bible:Gen.4.2">Gen 4:2</reference>. '
    '<i>See</i> Cain; Seth'))


def test_links_open_what_they_name_by_key(view):
    view.show_articles([ARTICLE], 'ABEL')
    text = _text(view)
    assert dv.LINK_OPEN not in text and dv.LINK_CLOSE not in text
    assert [text[a:b].strip() for a, b, _l in view._links] == [
        'Gen 4:2', 'Cain', 'Seth']
    for _n in range(3):
        assert view._on_key(None, Gdk.KEY_Tab, 0, Gdk.ModifierType(0))
        view._on_key(None, Gdk.KEY_Return, 0, Gdk.ModifierType(0))
    assert view.said == [('Genesis', 4, 2), ('D', 'CAIN'), ('D', 'SETH')]
    # Past the last one, Tab leaves the article.
    assert not view._on_key(None, Gdk.KEY_Tab, 0, Gdk.ModifierType(0))


def test_a_glance_says_what_it_leaves_out(view):
    many = [Article('D', 'ABEL', n, f'Man {n}. ' + 'Word after word. ' * 60)
            for n in range(6)]
    view.show_articles(many, 'ABEL', glance=True)
    text = _text(view)
    assert view.cut and len(text) < 1100
    assert '1 of 6' in text and '4 of 6' in text and '5 of 6' not in text
    assert '2 more articles' in text
    view.show_articles(many, 'ABEL')
    assert not view.cut and '6 of 6' in _text(view)


def test_a_followed_heading_says_so(view):
    view.show_articles([Article('D', 'SAUL', 0, 'King.', 'KISH')], 'KISH')
    assert _text(view).startswith('Kish: see Saul')


def test_a_tab_keeps_its_width_when_chosen():
    """The checked tab was bolder than the rest, so a press moved the row,
    the popover was placed again, and that closed it."""
    css = Path(dv.__file__).with_name('data') / 'style.css'
    weights = re.findall(r'\.module-tabs [^{]*\{[^}]*font-weight:\s*(\d+)',
                         css.read_text(encoding='utf-8'))
    assert weights and set(weights) == {'600'}


class Pane:
    """What the page asks of its pane."""
    _book, _chapter = 'Genesis', 4

    def __init__(self, module):
        self.module = module
        self.page = None

    def _apply_module_change(self, module):
        self.module = module
        if module in ('D', 'E'):
            self.page.render()

    def _place_changed(self):
        pass


@pytest.fixture
def page(monkeypatch):
    if Gdk.Display.get_default() is None:
        pytest.skip('no display')
    Adw.init()
    monkeypatch.setattr(dv.tasks, 'submit', lambda _k, work, apply, on_error:
                        apply(work(None)))
    monkeypatch.setattr(dictionary_articles, 'headings', lambda n: HEADINGS)
    monkeypatch.setattr(
        dictionary_articles, 'at_heading',
        lambda n, key, place=None, follow=True:
        [Article(n, key, 0, 'Text.')] if key in HEADINGS else [])
    monkeypatch.setattr(dictionary_articles, 'find', lambda *a: None)
    monkeypatch.setattr(dv, 'also_in', lambda module, key: [])
    monkeypatch.setattr(dv.content, 'readable_module_names',
                        lambda: ['KJV', 'D', 'E'])
    monkeypatch.setattr(dv.module_positions, 'get_genbook_path', lambda m: '')
    monkeypatch.setattr(dv.module_positions, 'remember_genbook_path',
                        lambda m, k: None)
    pane = Pane('D')
    pane.page = dv.DictionaryPage(pane)
    pane.page.render()
    return pane.page


def test_an_article_opens_after_the_pane_has_shown_something_else(page):
    page.open_in('D', 'AARON')
    page._pane._apply_module_change('KJV')
    page.open_in('D', 'ABEL')
    assert page._pane.module == 'D' and page.place() == 'Abel'
    # The article it was left at, too.
    page._pane._apply_module_change('KJV')
    page.open_in('D', 'ABEL')
    assert page._pane.module == 'D'


def test_back_holds_only_the_articles_shown(page):
    page.open('AARON')
    page.open('NOWHERE')
    assert page._back == [] and page.place() == 'Aaron'
    page.open('ABEL')
    page._on_back(None)
    assert page.place() == 'Aaron' and page._back == []


def test_back_passes_over_a_dictionary_since_removed(page):
    page.open('AARON')
    page._back = [('E', 'MOUNT'), ('GONE', 'X')]
    page._on_back(None)
    assert (page._pane.module, page.place()) == ('E', 'Mount')
    page._back = [('GONE', 'X')]
    page._on_back(None)
    assert page._pane.module == 'E'


def test_the_arrow_keys_stay_in_a_narrow_list(page):
    page._split.set_collapsed(True)
    page._split.set_show_content(False)
    page._picked.set_selected(1)
    assert page.place() == 'Abel' and not page._split.get_show_content()
    page._on_row_pressed(None, 1)
    assert page._split.get_show_content()


def test_an_article_opens_where_the_headings_cannot_be_read(page, monkeypatch):
    monkeypatch.setattr(dv, '_all_headings', lambda m: (None, ()))
    page.open_in('E', 'ABEL')
    assert page.place() == 'Abel'


def test_large_heading_list_stays_bounded_and_tracks_deep_articles(
        page, monkeypatch):
    big = Table([f'WORD{i:05d}' for i in range(4000)])
    monkeypatch.setattr(dictionary_articles, 'headings', lambda n: big)
    monkeypatch.setattr(
        dictionary_articles, 'at_heading',
        lambda n, key, place=None, follow=True:
        [Article(n, key, 0, 'Text.')] if key in big else [])
    page.open_in('E', 'WORD03500')
    assert len(page._model.rows) == 4000
    assert page._slice.get_n_items() <= dv._SLICE_PAGE
    assert page._picked.get_selected_item().get_string() == 'WORD03500'
    # Growing the tail extends the slice without replacing the backing list.
    before = page._slice.get_size()
    page._grow_slice_tail()
    assert page._slice.get_size() > before
    # Typing resets the slice window to the start of the new matches.
    page._entry.set_text('word0001')
    page._on_typed(page._entry)
    assert page._slice.get_offset() == 0
    assert page._slice.get_n_items() == 10
