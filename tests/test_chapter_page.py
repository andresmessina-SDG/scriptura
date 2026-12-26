"""A chapter as blocks (chapter_page.py): what the pane is told to insert."""

import chapter_page
from chapter_page import Look, bible_page, commentary_page, is_empty

LOOK = Look(dark=False, smallcaps=False, headings=True, oldstyle=False)


def page(verses, look=LOOK, notes=None, headings=None, titles=None,
         numerals=None, seams=None):
    return bible_page(verses, look, notes or {}, headings or {}, titles or {},
                      numerals or {}, seams or {})


def test_an_ellipsis_alone_is_an_empty_chapter():
    assert is_empty([(1, '<w>…</w>'), (2, ' ')])
    assert not is_empty([(1, '…'), (2, 'And he said')])


def test_a_verse_carries_its_number_and_its_text():
    [one, two] = page([(1, 'In the'), (2, 'And <i>the</i>')])
    assert (one.label, two.label) == (' 1 ', ' 2 ')
    assert two.markup == 'And <i>the</i> '
    assert two.plain == 'And the '


def test_youngs_added_words_are_in_italic():
    [is_, opens, closes] = page([
        (4, 'the light that <FI>it is<Fi> good, and <FI> the<Fi> day'),
        (7, 'testifying <FI>in the heaven'),
        (8, 'in the earth<Fi> , the Spirit')])
    assert is_.markup == 'the light that <i>it is</i> good, and <i>the</i> day '
    assert opens.markup == 'testifying <i>in the heaven</i> '
    assert closes.markup == '<i>in the earth</i> , the Spirit '


def test_only_verse_one_has_a_drop_cap_and_it_knows_where():
    [one, two] = page([(1, '“In the'), (2, 'And')])
    assert one.cap_index == 1
    assert chapter_page._DROPCAP_SPAN in one.markup
    assert two.cap_index is None


def test_footnote_letters_run_through_the_chapter():
    anchor = '<note swordFootnote="1"/>'
    blocks = page([(1, f'In{anchor} the'), (2, f'And{anchor}')],
                  notes={1: [('1', 'x', 'first')], 2: [('1', 'x', 'second')]})
    assert [b.fn_markers for b in blocks] == [[(2, '1', 'a')], [(3, '1', 'b')]]
    assert blocks[1].vnotes == {'1': ('x', 'second')}


def test_a_paragraph_opens_after_one_closes_but_never_on_the_first_verse():
    end = '<div eID="g1" type="x-p"/>'
    opens = [b.opens_paragraph
             for b in page([(1, '¶ a' + end), (2, 'b'), (3, 'c'), (4, '¶ d')])]
    assert opens == [False, True, False, True]


def test_a_split_psalm_prints_its_own_numerals_under_a_seam():
    blocks = page([(9, 'a'), (10, 'b')], numerals={10: 1},
                  seams={10: 'Psalms 115'})
    assert [(b.start_v, b.label, b.seam) for b in blocks] == [
        (9, ' 9 ', ''), (10, ' 1 ', 'Psalms 115')]


def test_a_poetry_line_carries_over_the_verse_break():
    [one, two] = page([(2, 'a <l sID="1" level="2"/>b'), (3, 'c<l eID="1"/>')])
    assert one.poetry_lines == {1: 2}
    assert two.poetry_lines == {0: 2}


def test_a_commentary_section_is_one_block_for_all_its_verses():
    note = '<p>The first verse of the Bible gives us an account.</p>'
    blocks = commentary_page([(1, note), (2, note), (3, '<b>3</b>'), (4, note)],
                             LOOK, {}, 'en')
    assert [(b.start_v, b.end_v, b.label) for b in blocks] == [
        (1, 2, 'Verses 1–2'), (4, 4, 'Verse 4')]


def test_a_short_comment_is_shown():
    [block] = commentary_page([(16, 'Mocked; deceived.')], LOOK, {}, 'en')
    assert block.plain.strip() == 'Mocked; deceived.'


def test_a_commentarys_own_verse_heading_wins():
    [b] = commentary_page(
        [(3, '<hi type="bold">Verses 3-5</hi> <p>Alabaster box, and more.</p>')],
        LOOK, {}, 'en')
    assert (b.start_v, b.end_v, b.label) == (3, 3, 'Verses 3–5')


def test_commentary_note_letters_run_on_and_skip_notes_with_no_body():
    text = '<p>Long enough to be a comment<note swordFootnote="{}"/></p>'
    blocks = commentary_page(
        [(1, text.format(1)), (2, text.format(7)), (3, text.format(2))],
        LOOK, {1: [('1', 'x', 'a')], 3: [('2', 'x', 'b')]}, 'en')
    assert [[label for _at, _n, label in b.note.notes] for b in blocks] == [
        ['a'], [], ['b']]
