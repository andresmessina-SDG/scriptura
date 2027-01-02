"""What a general book's source marks: its lines, its references and its
sections' titles. The samples are shortened from the books named."""
import pytest

import book_markup
import genbooks
import module_labels

ENTRIES = [('/summa', 'summa', 0), ('/summa/FP', 'FP', 1),
           ('/summa/FP/FP_Q1', 'FP_Q1', 2)]


def _target(html, module='JOGlory', entries=()):
    match = book_markup.REFERENCE.search(html)
    return book_markup.reference_target(
        match, module, book_markup.entry_index(list(entries)))


@pytest.mark.parametrize('html,verse', [
    ('<reference osisRef="Bible:Rom.8.28">x</reference>', 'Rom.8.28'),
    ('<reference osisRef="Matt.24.10 Matt.24.11">x</reference>', 'Matt.24.10'),
    ('<reference osisRef="1Co.2.13">x</reference>', '1Cor.2.13'),
    ('<reference osisRef="Ps.144">x</reference>', 'Ps.144.1'),
    ('<ref osisRef="Col.1.1-Col.1.8">x</ref>', 'Col.1.1'),
    ('<scripRef passage="Hab. 2:18, 20">x</scripRef>', 'Hab.2.18'),
    ('<scripRef passage="I Cor. 12:6">x</scripRef>', '1Cor.12.6'),
    ('<scripRef>Gal. i. 10</scripRef>', 'Gal.1.10'),
    ('<scripRef passage="Dt 14:1">x</scripRef>', 'Deut.14.1'),
    ('<scripRef passage="Jude 15">x</scripRef>', 'Jude.1.15'),
])
def test_every_way_a_book_writes_a_reference_opens_its_first_verse(html, verse):
    assert _target(html) == ('devref', verse)


@pytest.mark.parametrize('html', [
    '<reference osisRef="Bible.vul:Sir.3.22">x</reference>',
    '<reference osisRef="Matt.3.21">x</reference>',     # no such verse
    '<scripRef passage="Ep. 28">x</scripRef>',          # Augustine's letter
    '<reference osisRef="Heb">x</reference>',
])
def test_what_names_no_verse_of_the_bible_is_no_link(html):
    assert _target(html) is None


@pytest.mark.parametrize('module,ref,verse', [
    ('Imitation', 'Ps.118.125', 'Ps.119.125'),
    ('Imitation', 'Ps.34.17', 'Ps.25.17'),          # a misprint for 24:17
    ('Imitation', 'John.8.12', 'John.8.12'),
    ('Summa', 'Bible.vul:Ps.22.1', 'Ps.23.1'),
    ('JOGlory', 'Ps.118.25', 'Ps.118.25'),
])
def test_latin_psalm_numbers_open_the_psalm_they_mean(module, ref, verse):
    assert _target(f'<reference osisRef="{ref}">x</reference>',
                   module) == ('devref', verse)


@pytest.mark.parametrize('ref', [
    'Summa:summa/FP/FP_Q1', 'Summa:summa/FP/FP_Q1/', 'FP.FP_Q1'])
def test_a_book_s_own_references_open_its_sections(ref):
    assert _target(f'<reference osisRef="{ref}">x</reference>', 'Summa',
                   ENTRIES) == ('bookref', '/summa/FP/FP_Q1')


def test_list_items_rows_and_verse_lines_each_end_a_line():
    assert book_markup.set_lines(
        '<p>Of sin:</p><list> <item>one</item> <item>two</item></list><p>So.</p>'
    ).count('<br/>') == 3
    assert 'a b <' not in book_markup.set_lines('<row><cell>a</cell><cell>b</cell></row>')
    assert '>a</' not in book_markup.set_lines('<row><cell>a</cell><cell>b</cell></row>')
    plain = '<p>No lists here.</p>'
    assert book_markup.set_lines(plain) is plain


@pytest.mark.parametrize('path,html,title,rest', [
    ('/Chapter I', '<title>CHAPTER I</title><title>Of the Holy Scripture</title><p>A</p>',
     'Chapter I: Of the Holy Scripture', '<p>A</p>'),
    ('/Chapter 1', '<title>The First Chapter</title><title level="3">Imitating Christ</title><p>A</p>',
     'Chapter 1: Imitating Christ', '<p>A</p>'),
    ('/Book 1/Chapter 1', '<p>CHAPTER 1.</p><p><b>THE WORLD.</b></p><p>A</p>',
     'Chapter 1: THE WORLD.', '<p>A</p>'),
    ('/summa/FP_Q1', '<title>THE NATURE OF DOCTRINE</title><p>A</p>',
     'Q1: THE NATURE OF DOCTRINE', '<p>A</p>'),
    ('/Chapter 2', '<p>Prose, and no heading.</p>', 'Chapter 2',
     '<p>Prose, and no heading.</p>'),
    ('/Preface', '<title>To the Reader</title><p>A</p>', 'Preface',
     '<title>To the Reader</title><p>A</p>'),
    ('/Enoch 1', '<p>Enoch 1</p><p>A</p>', 'Enoch 1', '<p>A</p>'),
    ('/Enoch/Chapter 2', '<title>Chapter 2<note n="1">n</note></title>A',
     'Chapter 2', '<note n="1">n</note>A'),
    ('/Enoch/Chapter 20', '<p><hi type="bold">XX. The Archangels.</hi></p>'
     '<title>Chapter 20</title>A', 'Chapter 20',
     '<p><hi type="bold">XX. The Archangels.</hi></p>A'),
    ('/Of_Prayer', '<p>Of Prayer.</p><p>A</p>', 'Of Prayer', '<p>A</p>'),
])
def test_a_section_named_by_a_number_gains_its_own_title(path, html, title, rest):
    assert book_markup.section_title(path, html) == (title, rest)


def test_a_heading_that_is_a_whole_summary_stays_on_the_page():
    html = f'<title>{"Moses receives the tables. " * 12}</title><p>A</p>'
    assert book_markup.section_title('/Jubilees 1', html) == ('Jubilees 1', html)


def test_a_quotation_names_the_book_and_section_once():
    assert book_markup.cited('Summa', '/summa/FP/FP_Q1') == 'FP Q1'
    assert book_markup.cited(
        'DarkNightOfTheSoul', '/Dark_Night_of_the_Soul/Prologue') == 'Prologue'
    assert book_markup.cited(
        'JOGlory', '/Part 1/Of Faith') == 'Part 1, Of Faith'


def test_code_printed_as_text_and_letters_encoded_twice_are_mended():
    assert genbooks._clean(
        'END OF BOOK THREE. &amp;lt;/div3&amp;gt; &amp;lt;/div2&amp;gt;').strip() \
        == 'END OF BOOK THREE.'
    assert genbooks._clean('GoÃ«rres &amp;gt;From') == 'Goërres From'
    assert genbooks._clean('Ãlvares &amp;c; a &lt; b') == 'Ãlvares &amp;c; a &lt; b'


def test_two_editions_of_a_book_do_not_share_a_name():
    names = [module_labels.DISPLAY_NAMES[m] for m in (
        'Pilgrim', 'CWPPilgrim', 'JOMortSin', 'CWPMortification')]
    assert len(set(names)) == 4
    assert set(module_labels.BOOK_AUTHORS) <= set(module_labels.DISPLAY_NAMES)
