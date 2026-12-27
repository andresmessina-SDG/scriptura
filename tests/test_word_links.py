"""A double-click in a tagged Bible opens the article that verse's word is
about, even where no spelling of it is a dictionary key.

Russian inflects: `спросил` is filed under СПРАШИВАТЬ, and by spelling alone
the Russian Bible dictionary answered 9.6% of John. Door43's word links
name the article per verse and Strong's number; tools/build_russian_tw_dict.py
ships them beside the dictionary's data as `links.tsv.gz`.
"""
import gzip
import types

import gi

gi.require_version('Gtk', '4.0')

import content  # noqa: E402
import dictionary_articles  # noqa: E402
import sword_bridge  # noqa: E402
import word_links  # noqa: E402
from pane_peek import PeekController  # noqa: E402

DICT = ('RussianBibleWords', 'Библейский словарь')


def _links(monkeypatch, tmp_path, lines):
    with gzip.open(tmp_path / word_links.LINKS_FILE, 'wt',
                   encoding='utf-8') as fh:
        fh.write(''.join('\t'.join(map(str, row)) + '\n' for row in lines))
    monkeypatch.setattr(sword_bridge, 'module_data_path',
                        lambda m: str(tmp_path) if m == DICT[0] else '')
    monkeypatch.setattr(word_links, '_links', {})


def test_a_link_names_the_key_for_the_word_in_its_verse(monkeypatch, tmp_path):
    _links(monkeypatch, tmp_path, [('John', 3, 16, 'G25', 'ЛЮБОВЬ')])
    assert word_links.key_for(DICT[0], 'John', 3, 16, ['G0025']) == 'ЛЮБОВЬ'
    assert word_links.key_for(DICT[0], 'John', 3, 17, ['G25']) is None


def test_two_articles_for_one_word_answer_nothing(monkeypatch, tmp_path):
    """"сотворил" carries H1254 and H853; were both linked to different
    articles, choosing one would be a guess."""
    _links(monkeypatch, tmp_path, [('Genesis', 1, 1, 'H1254', 'ТВОРЕНИЕ'),
                                   ('Genesis', 1, 1, 'H853', 'ЗНАК')])
    assert word_links.key_for(
        DICT[0], 'Genesis', 1, 1, ['H1254', 'H853']) is None
    assert word_links.key_for(
        DICT[0], 'Genesis', 1, 1, ['H1254']) == 'ТВОРЕНИЕ'


def test_a_dictionary_without_links_answers_nothing(monkeypatch, tmp_path):
    _links(monkeypatch, tmp_path, [])
    assert word_links.key_for('Easton', 'John', 3, 16, ['G25']) is None


def _peek(module, book, chapter, verse):
    peek = PeekController(types.SimpleNamespace(
        module=module, book=book, chapter=chapter))
    peek._peek_verse = verse
    return peek


def test_the_peek_opens_the_linked_article(monkeypatch, tmp_path):
    """The spelling finds nothing; the link finds the article, and it counts
    as an exact answer so its tab opens first."""
    _links(monkeypatch, tmp_path, [('John', 18, 21, 'G2065', 'СПРАШИВАТЬ')])
    monkeypatch.setattr(
        dictionary_articles, 'entries_under',
        lambda mod, key: ['спрашивать'] if key == 'СПРАШИВАТЬ' else [])
    monkeypatch.setattr(dictionary_articles, 'headings', lambda mod: None)
    monkeypatch.setattr(content, 'language_code', lambda m: 'ru')
    results = _peek('RusSynodalLIO', 'John', 18, 21).dict_results(
        'спросил', [DICT], strongs=('G2065',), where=('John', 18, 21))
    assert [a.raw for _m, _d, found in results for a in found] == [
        'спрашивать']


def test_without_a_place_the_peek_spells(monkeypatch, tmp_path):
    _links(monkeypatch, tmp_path, [('John', 18, 21, 'G2065', 'СПРАШИВАТЬ')])
    looked_up = []
    monkeypatch.setattr(dictionary_articles, 'find',
                        lambda mod, word, place: looked_up.append(word))
    monkeypatch.setattr(content, 'language_code', lambda m: 'ru')
    assert _peek('RusSynodal', 'John', 18, 21).dict_results(
        'спросил', [DICT]) == []
    assert looked_up == ['спросил']


def test_an_untagged_word_opens_what_its_verse_links(monkeypatch, tmp_path):
    """The plain Synodal carries no numbers: "Аврааму" is the АВРААМ this
    verse links, by the letters they share. A word that only opens like a
    heading, or like two of them, is left to its spelling."""
    _links(monkeypatch, tmp_path, [
        ('Genesis', 12, 7, 'H85', 'АВРААМ'),
        ('Genesis', 12, 7, 'H776', 'ЗЕМЛЯ'),
        ('John', 2, 13, 'G3957', 'ПРАЗДНИК ПАСХИ'),
        ('Psalms', 1, 1, 'H1', 'ЦАРСТВО'), ('Psalms', 1, 1, 'H2', 'ЦАРСТВИЕ')])

    def key(word, *ref):
        return word_links.key_for(DICT[0], *ref, (), word)
    assert key('Аврааму', 'Genesis', 12, 7) == 'АВРААМ'
    assert key('землю', 'Genesis', 12, 7) == 'ЗЕМЛЯ'
    assert key('Пасхе', 'John', 2, 13) == 'ПРАЗДНИК ПАСХИ'
    assert key('Аврааму', 'John', 2, 13) is None
    assert key('он', 'Genesis', 12, 7) is None
    assert key('царства', 'Psalms', 1, 1) is None


def test_the_verse_is_asked_in_app_numbering(monkeypatch):
    """The Synodal Bible numbers some verses its own way; the links are in
    app-space, so the displayed verse goes through map_verse_to_app — on
    the UI thread, before the lookup is handed to a worker."""
    monkeypatch.setattr(sword_bridge, 'map_verse_to_app',
                        lambda m, b, c, v: v - 1)
    assert _peek('RusSynodalLIO', 'Psalms', 3, 2)._link_ref() == (
        'Psalms', 3, 1)
    assert _peek('RusSynodalLIO', 'Psalms', 3, 0)._link_ref() is None


def test_an_updated_dictionary_links_without_a_restart(monkeypatch, tmp_path):
    """Asked once before the Module Manager update, when there was no file,
    the answer must not stick."""
    monkeypatch.setattr(sword_bridge, 'module_data_path',
                        lambda m: str(tmp_path))
    monkeypatch.setattr(word_links, '_links', {})
    assert word_links.key_for(DICT[0], 'John', 3, 16, ['G25']) is None
    with gzip.open(tmp_path / word_links.LINKS_FILE, 'wt',
                   encoding='utf-8') as fh:
        fh.write('John\t3\t16\tG25\tЛЮБОВЬ\n')
    assert word_links.key_for(DICT[0], 'John', 3, 16, ['G25']) == 'ЛЮБОВЬ'


def test_the_word_under_the_click_gives_its_numbers():
    """What the pane tags each word with (`strg:` per number) is what the
    peek hands the links; a word the text left untagged gives nothing."""
    from gi.repository import Gtk
    buf = Gtk.TextBuffer()
    buf.set_text('Иисус спросил их')
    tag = buf.create_tag('strg:G2065')
    buf.apply_tag(tag, buf.get_iter_at_offset(6), buf.get_iter_at_offset(13))
    peek = PeekController(types.SimpleNamespace(_buffer=buf))
    assert peek._strongs_at_offset(6) == ('G2065',)
    assert peek._strongs_at_offset(0) == ()
