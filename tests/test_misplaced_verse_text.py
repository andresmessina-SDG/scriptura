"""Bible text a module files in the wrong place is still shown.

SWORD takes whatever stands before a verse out of the text, as it does a
section heading. BSB, LBLA and NBLA file the last words of some verses there;
the shapes below are theirs.
"""
import re
import sqlite3

import pytest

import module_search
import sword_bridge as sb

_LIST = ('<list> <item type="x-indent-2"><w lemma="strong:H1121">From the sons'
         '</w> <w>of Ephraim</w>, ')
_SECTION = ('<title subType="x-preverse" type="section">Saulo persigue a la '
            'iglesia</title> ')


def test_words_before_a_verse_are_told_from_headings():
    assert sb._verse_text_from_raw(_LIST) == _LIST.strip()
    assert sb._verse_text_from_raw(_SECTION) == ''
    assert sb._verse_text_from_raw(
        '<title type="parallel">(Luke 1:1–4)</title> <list> <item>') == ''
    # The heading that parts the verse goes with its words.
    assert sb._verse_text_from_raw(_SECTION + '<B>E</B>n aquel día. ') == (
        _SECTION.strip() + '<B>E</B>n aquel día.')
    # A footnote alone is no text.
    assert sb._verse_text_from_raw(
        '<note swordFootnote="1">See LXX</note> ') == ''


def test_a_psalm_title_keeps_its_second_line():
    raw = ('<title type="x-s">Prayer</title> <title canonical="true" '
           'type="psalm">A Shiggaion of David</title> <l>on account of Cush</l>')
    assert sb._verse_text_from_raw(raw) == ''
    assert 'on account of Cush' in sb._scripture_titles_from_raw(raw)[0]


def test_the_words_go_to_the_verse_before_with_their_notes():
    results = [(38, 'Binnui:<note swordFootnote="1"></note>'),
               (39, 'Shelemiah,<note swordFootnote="2"></note>')]
    notes = {38: [('1', '', 'first')], 39: [('1', '', 'LXX'), ('2', '', 'own')]}
    sb._give_back(results, notes, 'Shimei,<note swordFootnote="1"></note>')
    assert results == [
        (38, 'Binnui:<note swordFootnote="1"></note> '
             'Shimei,<note swordFootnote="2"></note>'),
        (39, 'Shelemiah,<note swordFootnote="2"></note>')]
    assert notes == {38: [('1', '', 'first'), ('2', '', 'LXX')],
                     39: [('2', '', 'own')]}


def test_the_first_verse_of_a_page_keeps_the_words_itself():
    results = [(1, 'Adam')]
    sb._give_back(results, {}, 'These are the names:')
    assert results == [(1, 'These are the names: Adam')]


class _OpenNote:
    raw = ('brazos<note type="explanation">Lit., manos</note>. '
           '<note type="explanation">Y doce leones estaban de pie. ')

    def getRawEntry(self):
        return self.raw

    def renderText(self):
        return 'brazos<note swordFootnote="1"></note>. '


def test_a_note_lbla_never_closes_does_not_hide_the_verse():
    assert sb._verse_html(_OpenNote(), 'LBLA') == (
        'brazos<note swordFootnote="1"></note>. Y doce leones estaban de pie. ')
    # Elsewhere an open note is a note: LEB on John 5:3.
    assert 'leones' not in sb._verse_html(_OpenNote(), 'LEB')


class _LateTitleEnd(_OpenNote):
    raw = ('Auf grünen Auen läßt er mich lagern,</title> <l>zum Wasser<note>'
           'oder: Rast</note> der Ruhe führt er mich;</l>')

    def renderText(self):
        return 'Auf grünen Auen läßt er mich lagern,'


def test_a_psalm_title_closed_late_does_not_hide_the_verse():
    assert sb._verse_html(_LateTitleEnd(), 'GerMenge') == (
        'Auf grünen Auen läßt er mich lagern, <l>zum Wasser der Ruhe führt '
        'er mich;</l>')


class _TitleOverVerseOne(_OpenNote):
    raw = ('<div type="x-milestone" subType="x-preverse" sID="pv1"/><title '
           'type="x-s2">Hilferuf</title> <title type="psalm"> <div '
           'type="x-milestone" subType="x-preverse" eID="pv1"/>Von David. '
           'Schaffe mir Recht,</title> <l>denn ich bin gewandelt</l>')

    def renderText(self):
        return 'Von David. Schaffe mir Recht,'


def test_a_psalm_title_closed_inside_verse_one_does_not_hide_it():
    assert sb._verse_html(_TitleOverVerseOne(), 'GerMenge') == (
        'Von David. Schaffe mir Recht, <l>denn ich bin gewandelt</l>')
    # A heading closed before the verse starts hides nothing.
    whole = _TitleOverVerseOne()
    whole.raw = ('<div subType="x-preverse" sID="pv1"/><title>Hilferuf</title>'
                 '<div subType="x-preverse" eID="pv1"/>Schaffe mir Recht,')
    assert sb._verse_html(whole, 'GerMenge') == 'Von David. Schaffe mir Recht,'


def test_only_the_mended_bibles_are_indexed_again(tmp_path):
    path = tmp_path / 'idx.db'
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE verses (content)')
    conn.execute('PRAGMA user_version = 6')
    conn.commit()
    conn.close()
    for module, valid in (('BSB', False), ('LBLA', False), ('NBLA', False),
                          ('KJVA', True), ('TFG', True)):
        assert module_search._index_is_valid(str(path), module) == valid


@pytest.mark.parametrize('module, book, chapter, verse, words', [
    ('BSB', 'Numbers', 1, 32, 'who could serve in the army'),
    ('NBLA', 'Acts', 8, 1, 'una gran persecución'),
    ('LBLA', '1 Kings', 10, 20, 'doce leones'),
])
def test_the_installed_bibles_show_the_words(
        module, book, chapter, verse, words):
    if module not in sb.module_names():
        pytest.skip(f'{module} not installed')
    for load in (sb.load_chapter, sb._load_chapter_for_index):
        html = str(dict(load(module, book, chapter))[verse])
        assert words in re.sub(r'<[^>]+>', '', html)


_BETH = '<title type="acrostic">BETH</title>'


def test_titles_at_the_ends_of_a_verse_are_lifted_off():
    # Lamentations 1:1 in SpaPlatense, Psalm 119:8 in BSB, 1:4 of the Song.
    assert sb.lift_titles(f'<lg/> {_BETH} <l/>¡Cómo') == (
        '<lg/>  <l/>¡Cómo', _BETH, '')
    assert sb.lift_titles(f'forsake me.<l/> {_BETH} <lg/>') == (
        'forsake me.<l/>  <lg/>', '', _BETH)
    middle = 'his rooms. <title>Friends</title> We will be glad'
    assert sb.lift_titles(middle) == (middle, '', '')


def test_titles_sword_mixes_up_are_told_apart():
    before = ('<div type="x-milestone" subType="x-preverse" sID="pv1"/>'
              '<title subType="x-preverse" type="section">La esposa habla</title>'
              '<div type="x-milestone" subType="x-preverse" eID="pv1"/>')
    speaker = '<title subType="x-preverse" type="scope">LA ESPOSA:</title>'
    psalm = '<title subType="x-preverse" type="psalm">Псалом</title>'
    assert sb._stray_titles(f'{before}El cantar') == ('', '')
    own, late = sb._stray_titles(f'{before}El cantar. {speaker} <l/>')
    assert sb._titles_from_raw(own) == ['La esposa habla']
    assert late == speaker
    own, late = sb._stray_titles(f'{before} {psalm} Блажен')
    assert sb._titles_from_raw(own) == ['La esposa habla'] and not late


class _MarksInTags:
    """The ESV: every quotation mark is a tag with nothing in it."""
    def getRawEntry(self):
        return ''

    def renderText(self):
        return ('<q marker="“" sID="1"/>Follow me<q eID="1" marker="”"/>, '
                '<q who="Jesus">he said</q><q sID="2"/>.')


def test_a_quotation_mark_that_is_only_a_tag_is_printed():
    assert sb._verse_html(_MarksInTags(), 'ESV') == (
        '“Follow me”, <q who="Jesus">he said</q><q sID="2"/>.')
