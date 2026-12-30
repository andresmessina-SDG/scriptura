"""The interface audit of 2026-12-29, one test for each fault put right."""
import re
import types
from pathlib import Path

import pytest
from gi.repository import Gdk, Gtk

import annotations
import annotations_window
import journal
import module_manager
import page_markup
import search_panel
import search_query
import sermons

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def display():
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')


@pytest.fixture
def stores(tmp_path, monkeypatch):
    for module, name in ((annotations, 'ANNOTATIONS_FILE'),
                         (journal, 'JOURNAL_FILE'), (sermons, 'SERMONS_FILE')):
        monkeypatch.setattr(module, name, str(tmp_path / f'{name}.json'))
        monkeypatch.setattr(module, '_cache', None)
    monkeypatch.setattr(annotations, '_verse_map_cache', {})
    monkeypatch.setattr(journal, '_load_failed', False)
    monkeypatch.setattr(sermons, '_load_failed', False)


# ── The ESV's line breaks ────────────────────────────────────────────────

def test_an_esv_line_break_parts_the_words():
    """Rev 1:4 read "in Asia:Grace to you"."""
    out = page_markup._RE_LB.sub('\n', 'in Asia:<lb/><lb/>Grace to you')
    assert out == 'in Asia:\n\nGrace to you'


@pytest.mark.parametrize('verse, ends', [
    ('the life was the light of men. <lb/> <lb/>', True),
    ('the light of men.<lb/><lb/>', True),
    ('the light of men.<lb/>', False),
    ('in Asia:<lb/><lb/>Grace to you', False),
])
def test_two_esv_line_breaks_at_a_verse_end_close_the_paragraph(verse, ends):
    assert bool(page_markup._PARA_END_RE.search(verse)) is ends


# ── Search ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('query, text, words', [
    ('love', 'Love one another; beloved, let us love', ['Love', 'love']),
    ('lov*', 'he loveth and beloved', ['loveth']),
    ('grace -works', 'by grace, not of works', ['grace']),
    ('strong:G26 love', 'the love of God', ['love']),
    ('strong:G26', 'the love of God', []),
    ('senor', 'El Señor es mi pastor', ['Señor']),
])
def test_match_spans_marks_the_words_the_index_matched(query, text, words):
    assert [text[a:b] for a, b in search_query.match_spans(query, text)] == words


def test_match_spans_keeps_the_case_when_asked():
    spans = search_query.match_spans('Lord', 'the lord said unto my Lord', True)
    assert spans == [(22, 26)]


def test_a_long_verse_opens_near_its_first_match():
    text = 'and ' * 60 + 'mercy & truth ' + 'and ' * 60
    out = search_panel._excerpt(text, search_query.match_spans('mercy', text))
    assert out.startswith('…')
    assert out.index('<b>mercy</b> &amp; truth') < 60


def test_a_match_in_view_leaves_the_verse_at_its_start():
    text = 'In the beginning was the Word'
    assert search_panel._excerpt(
        text, search_query.match_spans('beginning', text)) == (
        'In the <b>beginning</b> was the Word')


# ── Tags that differ only by capitals ────────────────────────────────────

def test_spellings_of_one_tag_are_one_group_the_most_used_first():
    assert annotations.tag_spellings({'faith': 1, 'Faith': 3, 'hope': 2}) == [
        ['Faith', 'faith'], ['hope']]


def test_the_tag_manager_renames_every_spelling(stores, display):
    annotations.save_note_and_tags(
        'KJV', 'John', 3, 16, 'a', ['Faith'])
    annotations.save_note_and_tags(
        'KJV', 'John', 3, 17, 'b', ['faith'])
    win = annotations_window.TagManagerWindow()
    try:
        rows = []
        child = win._list_box.get_first_child()
        while child is not None:
            rows.append(child)
            child = child.get_next_sibling()
        assert len(rows) == 1
        for old in annotations.tag_spellings({'Faith': 1, 'faith': 1})[0]:
            annotations.rename_tag(old, 'Faith')
        assert {t for e in annotations_window._all_entries()
                for t in e['tags']} == {'Faith'}
    finally:
        win.destroy()


# ── Module Manager ───────────────────────────────────────────────────────

def test_update_all_asks_about_a_metered_connection_once(monkeypatch):
    asked, ran = [], []
    stand = types.SimpleNamespace(_metered_asked=False)

    def ask(size, go):
        if not stand._metered_asked:
            asked.append(size)
        go()
    stand._ask_if_metered = ask
    starts = [lambda n=n: ask(60, lambda: ran.append(n)) for n in range(3)]
    module_manager.ModuleManagerWindow._update_every(stand, starts, 180)
    assert (asked, ran) == ([180], [0, 1, 2])
    assert stand._metered_asked is False


def test_a_search_keeps_the_pinned_rows_that_answer_it(display):
    from gi.repository import Adw
    box = Gtk.Box()
    shelves = {}
    for name, titles in (('Curated', ['Interlinear — Greek NT', 'Pictures']),
                         ('Classics', ['Greek Lessons'])):
        shelves[name] = Adw.PreferencesGroup(title=name)
        for title in titles:
            shelves[name].add(Adw.ActionRow(title=title))
        box.append(shelves[name])

    def seen(query):
        module_manager.ModuleManagerWindow._filter_curated(
            {'curated': box}, query)
        return [row.get_title() for group in shelves.values()
                if box.get_visible() and group.get_visible()
                for row in module_manager._action_rows_in(group)
                if row.get_visible()]
    assert seen('greek') == ['Interlinear — Greek NT']
    assert seen('zzz') == []
    assert len(seen('')) == 3


def test_a_pack_with_an_update_is_listed_where_it_is_counted(display):
    """The Books & More badge counted packs its updates never named."""
    from gi.repository import Adw
    import interlinear_data
    mm = module_manager.ModuleManagerWindow
    ran = []
    stand = types.SimpleNamespace(
        _updates=[], _eb_stale={}, _action_rows={},
        _pack_updates=['pack:catena', 'pack:imagery',
                       'pack:interlinear:' + interlinear_data.HEBREW],
        _on_catena_download=lambda _b: ran.append('catena'),
        _on_imagery_download=lambda _b: ran.append('imagery'),
        _on_interlinear_download=lambda _b, name: ran.append(name),
        _show_job=lambda *_a: False,
        _update_every=lambda starts, size: (
            ran.append(size), [start() for start in starts]))
    for name in ('_pack_update', '_add_actions', '_update_button'):
        setattr(stand, name, types.MethodType(getattr(mm, name), stand))

    def listed(tab):
        t = {'updates_group': Adw.PreferencesGroup(),
             'spec': {'id': tab, 'ebible': False}}
        mm._rebuild_updates(stand, t)
        return t['updates_group'], [r.get_title() for r in t['update_rows']]
    group, titles = listed('books')
    assert group.get_visible() and group.get_title().startswith('3 ')
    assert len(titles) == 3 and all(titles)
    group.get_header_suffix().emit('clicked')
    assert ran == [module_manager._IMAGERY_BYTES, 'catena', 'imagery',
                   interlinear_data.HEBREW]
    group, titles = listed('commentaries')
    assert not group.get_visible() and not titles


@pytest.mark.parametrize('terms, short', [
    ('Public Domain', 'Public domain'),
    ('Copyrighted; Permission to distribute granted to CrossWire', 'Copyrighted'),
    ('copyrighted. Permission to distribute granted to CrossWire', 'Copyrighted'),
    ('Creative Commons: BY-SA 4.0', 'CC BY-SA 4.0'),
    ('Creative Commons: by-nd 3.0', 'CC BY-ND 3.0'),
    ('Creative Commons: CC0', 'CC0'),
    ('GFDL', 'GFDL'), ('', ''), (None, '')])
def test_a_row_names_its_licence_in_short(terms, short):
    assert module_manager._short_license(terms) == short


# ── Large Text ───────────────────────────────────────────────────────────

def test_no_font_size_in_the_stylesheet_is_in_pixels():
    """A px size stays as it is when Large Text enlarges the rest."""
    css = re.sub(r'/\*.*?\*/', '', (REPO / 'data/style.css').read_text(),
                 flags=re.S)
    assert not re.findall(r'font-size:\s*[\d.]+px', css)
