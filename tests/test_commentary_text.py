"""How a commentary's markup becomes paragraphs (commentary_text.py).

The fixtures are shortened from the installed modules: Catena Aurea, Matthew
Henry, Calvin, Clarke, Abbott and the Treasury of Scripture Knowledge, and
for <scripRef> Barnes and the others that write their references so.
"""

import pytest

import sword_bridge
from commentary_text import paint, typeset

INKS = {'_ink_muted': '#808080', '_ink_link': '#5a7fa3',
        '_ink_redletter': '#aa2222'}


def text(source, **kw):
    return ''.join(run.text for run in typeset(source, **kw).runs)


def page(source, label=lambda n: n):
    return paint(typeset(source).runs, INKS, lambda s: s, label)


CATENA = (
    '<div annotateRef="Mark.14.1" annotateType="commentary" sID="a" '
    'type="section"/> <div sID="b" type="x-p"/><hi type="bold">Ver.</hi> 1. '
    'After two days, and put Him to death.2. But they said, "Not on the feast '
    'day." <div eID="b" type="x-p"/> <div sID="c" type="x-p"/> '
    '<hi type="bold">Pseudo-Jerome:</hi> Zarah [<reference '
    'osisRef="Gen.38.30">Gen 38:30</reference>], that we may. '
    '<div eID="c" type="x-p"/> <div eID="a" type="section"/>')


def test_paragraphs_open_flush_with_one_blank_line_between():
    assert text(CATENA) == (
        'Ver. 1. After two days, and put Him to death. 2. But they said, '
        '"Not on the feast day."\n\n'
        'Pseudo-Jerome: Zarah [Gen 38:30], that we may.')


@pytest.mark.parametrize('source, want', [
    ('from the <hi type="small-caps">Lord</hi> . <hi type="super">2</hi> And',
     'from the Lord. 2 And'),
    ('<reference osisRef="Gen.12.6">Gen 12:6</reference> : "And the',
     'Gen 12:6: "And the'),
    ('( <i>v.</i> 4 ) ends', '(v. 4) ends'),
    ('was born . . . behold', 'was born . . . behold'),
    ('stricken . . .', 'stricken . . .'),
    ('cost 3 .50 each', 'cost 3 .50 each'),
])
def test_a_space_on_the_wrong_side_of_a_mark_is_closed(source, want):
    assert text(source) == want


def test_french_keeps_its_space_before_tall_punctuation():
    assert text('Il dit : viens , toi !', lang='fr') == 'Il dit : viens, toi !'


@pytest.mark.parametrize('source, want', [
    ('the remission of sins.5. And there', 'the remission of sins. 5. And there'),
    ('Son is heard.<hi type="bold">Pseudo-Jerome:</hi> Morally',
     'Son is heard. Pseudo-Jerome: Morally'),
    ('see v.12 and Ph.D. and 2.5', 'see v.12 and Ph.D. and 2.5'),
])
def test_sentences_run_together_are_parted(source, want):
    assert text(source) == want


def test_a_heading_sits_on_the_paragraph_it_titles():
    source = ('<div sID="a" type="x-p"/> Before. <div eID="a" type="x-p"/> '
              '<title type="x-s3">The Creation. (<hi type="small-caps">b. c.</hi> '
              '4004.)</title> <div sID="b" type="x-p"/> In these verses')
    assert text(source) == ('Before.\n\nThe Creation. (b. c. 4004.)\n'
                            'In these verses')
    assert text(source, headings=False) == 'Before.\n\nIn these verses'


def test_a_parallel_passage_title_is_not_a_heading():
    assert text('<title type="parallel">Mt 1</title><p>Body</p>') == 'Body'


def test_the_modules_own_verse_heading_is_read_not_printed():
    note = typeset('<hi type="bold">Verses 1-2</hi> <div sID="a" type="x-p"/> '
                   'The first verse')
    assert note.verses == (1, 2)
    assert note.runs[0].text == 'The first verse'
    assert typeset('<hi type="bold">Verse 3</hi> Alabaster').verses == (3, 3)
    assert typeset('<hi type="bold">Ver.</hi> 1. After').verses is None


def test_line_breaks_stay_lines_and_doubled_ones_part_paragraphs():
    assert text('<br />being.<br /><scripRef>Mt 26:6</scripRef><br /><br />'
                'of ointment.\n <br />more') == (
        'being.\nMt 26:6\n\nof ointment.\nmore')


def links(source, **kw):
    return [(run.text, run.ref) for run in typeset(source, **kw).runs if run.ref]


def test_each_reference_in_a_scripref_is_its_own_link():
    # Barnes, the Dutch Kanttekeningen, PNT, Family and Geneva.
    assert links('See <scripRef passage="Php 2: 8, 9, Heb 2: 9,10">'
                 'Php 2: 8, 9, Heb 2: 9,10</scripRef>.') == [
        ('Php 2: 8, 9', 'Phil.2.8'), ('Heb 2: 9,10', 'Heb.2.9')]
    assert links('<scripRef>Joh 10.28 17.12 1Pe 1.5</scripRef>') == [
        ('Joh 10.28', 'John.10.28'), ('17.12', 'John.17.12'),
        ('1Pe 1.5', '1Pet.1.5')]
    assert links('<scripRef>Lu 22:19-21 1Co 11:23-25</scripRef>') == [
        ('Lu 22:19-21', 'Luke.22.19'), ('1Co 11:23-25', '1Cor.11.23')]
    assert links('<scripRef>Ps 33.9 , 3 Heb 4.1</scripRef>') == [
        ('Ps 33.9, 3', 'Ps.33.9'), ('Heb 4.1', 'Heb.4.1')]


def test_a_scripref_keeps_its_words_and_its_odd_forms():
    source = '<scripRef>Mt 23:7 Son of God; 1Timm 4:14; Jude 14; Rom 1</scripRef>'
    assert text(source) == 'Mt 23:7 Son of God; 1Timm 4:14; Jude 14; Rom 1'
    assert links(source) == [
        ('Mt 23:7', 'Matt.23.7'), ('1Timm 4:14', '1Tim.4.14'),
        ('Jude 14', 'Jude.1.14'), ('Rom 1', 'Rom.1.1')]
    # No book to be sure of: plain text, not a guess.
    assert links('<scripRef>20:18</scripRef>') == []
    assert links('<scripRef>Xyz 4:5; 6:7</scripRef>') == []


def test_a_number_with_no_book_counts_from_the_notes_own_place():
    # The Treasury of Scripture Knowledge, on Genesis 17.
    here = {'place': ('Genesis', 17)}
    assert links('<scripRef>15; 32:28; Nu 13:16; 14:2; 9</scripRef>',
                 **here) == [
        ('15', 'Gen.17.15'), ('32:28', 'Gen.32.28'),
        ('Nu 13:16', 'Num.13.16'), ('14:2', 'Num.14.2')]
    assert links('<scripRef>11,26-28</scripRef>', **here) == [
        ('11', 'Gen.17.11'), ('26-28', 'Gen.17.26')]
    assert links('<scripRef>1 van mijn</scripRef>', **here) == []


def test_empty_paragraphs_leave_nothing_behind():
    assert text('<div sID="a" type="x-p"/>CALLED<div eID="a" type="x-p"/> '
                '<div sID="b" type="x-p"/>\xa0<div eID="b" type="x-p"/> '
                '<div sID="c" type="x-p"/>GENESIS') == 'CALLED\n\nGENESIS'


def test_table_cells_do_not_run_together():
    assert text('<table><row><cell>"King of the Jews,"</cell><cell>'
                '<hi type="italic">Matt.</hi></cell></row> <row><cell>"The King,"'
                '</cell><cell>Mark</cell></row></table>') == (
        '"King of the Jews," Matt.\n"The King," Mark')


def test_plain_text_keeps_its_own_newlines():
    assert text('one\ntwo\n\nthree') == 'one\ntwo\n\nthree'


def test_plain_text_wrapped_at_a_fixed_width_flows():
    # The Fourfold Gospel: its paragraphs are indented, its wraps are not.
    assert text('    <FB>And Jacob begat Judah and his brethren.<Fb> Mentioned '
                'here because they\n were the heads of the tribes for whom '
                'especially Matthew wrote his\n Gospel.\n \n (TFG 5)') == (
        'And Jacob begat Judah and his brethren. Mentioned here because they '
        'were the heads of the tribes for whom especially Matthew wrote his '
        'Gospel.\n\n(TFG 5)')
    # The Darby notes: each line is an entry of its own, and indented.
    entry = "10:12  down (d-10)  Or 'set himself down for good,' as in ch. 1.3,"
    assert len(entry) > 60
    assert text(entry + '\n  perpetuity (e-12)  See Note b.').count('\n') == 1


def test_letters_from_an_old_code_page_are_read():
    assert text('Isra\x89l, \x82\x82n, v\x95\x95r, kler\x93n') == (
        'Israël, één, vòòr, klerôn')
    assert text('interdi\x97 noctu') == 'interdiù noctu'
    # Windows bytes, in Luther: never after a letter.
    assert text('to say: \x93God') == 'to say: “God'
    assert text('no power,\x97treasures') == 'no power,—treasures'


def test_links_and_notes_land_on_their_words():
    got = page('<p> See <reference osisRef="Acts.17.24">Acts xvii. 24 '
               '</reference> , &amp; on<note n="a" swordFootnote="1"></note> .'
               '</p><p>End<note swordFootnote="2"/></p>')
    assert got.text == 'See Acts xvii. 24, & on1.\n\nEnd2'
    [(start, end, osis)] = got.refs
    assert (got.text[start:end], osis) == ('Acts xvii. 24', 'Acts.17.24')
    assert [(got.text[at], n) for at, n, _label in got.notes] == [
        ('1', '1'), ('2', '2')]


def test_a_link_partly_in_italics_is_one_link():
    got = page('<reference osisRef="Ps.60.1">Ps. <hi type="italic">lx.</hi>, '
               'title</reference> here')
    assert ''.join(got.text[a:b] for a, b, _r in got.refs) == 'Ps. lx., title'
    assert {ref for _a, _b, ref in got.refs} == {'Ps.60.1'}


def test_a_note_with_no_body_leaves_no_marker():
    got = page('on<note swordFootnote="9"/> it', label=lambda n: '')
    assert (got.text, got.notes) == ('on it', [])


def test_a_note_alone_in_its_paragraph_joins_the_one_before():
    got = page('<p>the earth.</p><p><note swordFootnote="1"/></p><p>Ambrose</p>')
    assert got.text == 'the earth.1\n\nAmbrose'


def test_a_self_closed_link_does_not_swallow_what_follows():
    # Calvin on Exodus 20: the old pattern ran on to the next closing tag.
    got = page('<reference osisRef="Deut.4.20"/><p>THE REPETITION</p>'
               '<reference osisRef="Deut.5.1">Deuteronomy 5:1</reference>')
    assert [(got.text[a:b], ref) for a, b, ref in got.refs] == [
        ('Deuteronomy 5:1', 'Deut.5.1')]


def test_markup_parses_and_says_what_the_text_says():
    from gi.repository import Pango
    got = page('<p>a &lt;b&gt; &amp; <hi type="bold">c <i>d</i></hi> '
               '<hi type="super">2</hi>\x15 <q who="Jesus">e</q>\udcff</p>'
               '<title>T</title>')
    assert Pango.parse_markup(got.markup, -1, '\0')[2] == got.text
    assert got.text == 'a <b> & c d 2 e\n\nT'


# The Fourfold Gospel, as installed.
CODED = (' <FU>#Mr 4:25|<Fu>\n \n    <FB>He that hath.<Fb> Compare\n'
         ' <FU>#Joh 1:1,14 5:19|<Fu>, "\\~hggike\\~", in \\\\#Lu 15:1,2\\-the\n'
         ' Pharisees.')


def test_the_fourfold_gospels_codes_are_read_not_printed():
    assert text(CODED) == ('Mr 4:25\n\nHe that hath. Compare\nJoh 1:1,14 5:19, '
                           '"hggike", in Lu 15:1,2-the\nPharisees.')
    assert links(CODED) == [
        ('Mr 4:25', 'Mark.4.25'), ('Joh 1:1,14', 'John.1.1'),
        ('5:19', 'John.5.19'), ('Lu 15:1,2', 'Luke.15.1')]
    assert [run.text for run in typeset(CODED).runs if 'i' in run.styles] == [
        'hggike']


def test_copied_text_has_no_codes_and_keeps_other_signs():
    copied = sword_bridge.plain_text(CODED)
    assert not set('#|~\\') & set(copied)
    assert 'Joh 1:1,14 5:19' in copied
    for own in ('hymn #12| tune', 'the #1<b>x</b>', 'A | B', 'C:\\~x'):
        assert sword_bridge.codes_to_tags(own) == own


def test_the_fourfold_gospels_bold_and_italic_are_drawn():
    runs = typeset('<FB>After <FI>the feast of<Fi> the passover and the<Fb>\n '
                   '<FB>bread.<Fb> We may').runs
    assert [(run.text, run.styles) for run in runs if run.text.strip()] == [
        ('After ', ('b',)), ('the feast of', ('b', 'i')),
        (' the passover and the', ('b',)), ('bread.', ('b',)), (' We may', ())]


@pytest.mark.parametrize('target, opens', [
    ('Exo.20.8', 'Exod.20.8'),                  # Clarke
    ('Zep.2.1-Zep.2.3', 'Zeph.2.1'),
    ('Jde.1.16', 'Jude.1.16'),
    ('Scofield:2Sa 7:16', '2Sam.7.16'),
    ('1ch 16:27 1ch 16:33', '1Chr.16.27'),
    ('2Corinthians.3.15', '2Cor.3.15'),         # Luther
    ('Psalm.19.4', 'Ps.19.4'),
    ('Bible:Deut.28', 'Deut.28.1'),             # Calvin
    ('Ps.104.9 Job.38.9-Job.38.11', 'Ps.104.9'),
    ('Bible:Eph.1.3', 'Bible:Eph.1.3'),         # already good: left alone
])
def test_a_link_opens_the_place_its_module_means(target, opens):
    [run] = typeset(f'<reference osisRef="{target}">here</reference>').runs
    assert run.ref == opens
    assert sword_bridge.parse_osis_ref(run.ref)


def test_a_reference_the_app_cannot_open_is_not_drawn_as_a_link():
    for target in ('Bible:Sir.18.1', 'Thessalonians.2.8', 'Title_Page'):
        [run] = typeset(f'<reference osisRef="{target}">here</reference>').runs
        assert (run.text, run.ref) == ('here', '')


def opened(*links, place):
    """What each link opens: ('Ps.6.11', 'v. 11'), with the text between."""
    source = ''.join(
        part if isinstance(part, str)
        else f'<reference osisRef="{part[0]}">{part[1]}</reference>'
        for part in links)
    return [run.ref for run in typeset(source, place=place).runs if run.ref]


def test_a_verse_link_that_went_by_the_wrong_chapter_opens_its_own():
    # Matthew Henry on Proverbs 6, linked as if it were Psalm 6.
    assert opened('slothfulness, ', ('Ps.6.11', 'v. 11'), '. He that (',
                  ('Ps.6.10', 'v. 10'), ')',
                  place=('Proverbs', 6)) == ['Prov.6.11', 'Prov.6.10']


@pytest.mark.parametrize('place, links', [
    # The chapter was named before, so its verses are meant.
    (('Acts', 8), [('Isa.53.7', 'Isa. liii. 7'), ' and ',
                   ('Isa.53.8', 'v. 8')]),
    # One of many, and the words say whose it is.
    (('Philemon', 1), [('Phlm.1.4', 'v. 4'), ', ', ('Phlm.1.5', 'v. 5'),
                       '. Pray one for another, says James, ',
                       ('Jas.5.16', 'v. 16')]),
    # John, chapter five.
    (('Matthew', 12), ['mentioned by John, (', ('John.5.18', 'v. 18'), ')']),
    # The page misprints "xcv."; the module knew.
    (('Hebrews', 3), ['a passage out of ', ('Ps.95.7', 'Ps. xc. 7')]),
    # Chapters, and a second reference in one link.
    (('Acts', 1), [('Ps.3.1-Ps.3.8', 'Pss 3'), ', ',
                   ('Ps.34.1-Ps.34.22', '34')]),
    (('Job', 13), [('Job.4.2 Job.11.2', 'ch. iv. 2, xi. 2'), ', ',
                   ('Job.11.3', '3')]),
])
def test_a_link_that_means_another_chapter_keeps_it(place, links):
    assert opened(*links, place=place) == [
        part[0] for part in links if not isinstance(part, str)]


def test_a_lone_number_is_a_verse_of_the_reference_before_it():
    assert opened(('1Cor.10.1', '1Co 10:1'), ', ', ('2Cor.10.2', '2'), '. ',
                  place=('Exodus', 14)) == ['1Cor.10.1', '1Cor.10.2']
    assert opened(('Heb.9.7', 'He 9:7'), ', ', ('Heb.12.25', '12, 25'),
                  place=('Hebrews', 12)) == ['Heb.9.7', 'Heb.9.12']


def test_a_link_opens_the_passage_it_prints():
    assert opened(('Ps.32.2', 'Deut. xxxii. 2'), '; ', ('Gen.17.17',
                  'ch. xvii. 7'), place=('Genesis', 32)) == [
                      'Deut.32.2', 'Gen.17.7']


def test_a_name_and_the_next_verses_number_are_no_reference():
    assert not opened('the other put he in ', ('Dan.30', 'Dan. 30'),
                      ' And this thing', place=('1 Kings', 12))
    assert not opened('the other put he in ', ('Dan.30', 'Dan. \xa0 30'),
                      ' And this thing', place=('1 Kings', 12))
    assert not opened('the ten were displeased with James and ',
                      ('John.42', 'John. 42'), ' But Jesus',
                      place=('Mark', 10))
    assert opened('the history of ', ('Dan.5', 'Dan. 5'), '. Babylon had',
                  place=('Isaiah', 45)) == ['Dan.5.1']
    # The number of a new point.
    assert opened(('Matt.5.28', 'Mt 5:28'), '. ', ('2Cor.5.2', '2'),
                  '. She took.', place=('Genesis', 3)) == ['Matt.5.28']


def test_a_reference_the_program_always_misread_opens_what_it_prints():
    # Robertson; then the Treasury of David.
    assert opened(('Deut.23.1-Deut.23.25', 'De 22:23f'), '., ',
                  ('Mark.5.1-Mark.5.43', '28'),
                  place=('Matthew', 1)) == ['Deut.22.23', 'Deut.22.28']
    assert opened(('Zeph.2.3', 'So 2:3'), '; ', ('Isa.1.7', 'Es 1:7'),
                  place=('Psalms', 42)) == ['Song.2.3', 'Esth.1.7']
    # "Jud" is Jude here, as the module says.
    assert opened(('Jude.1.7', 'Jud 1:7'),
                  place=('Genesis', 6)) == ['Jude.1.7']


def test_a_note_on_the_apocrypha_keeps_its_links():
    assert opened(('Ps.6.1', 'v. 1'), place=('Tobit', 1)) == ['Ps.6.1']


def raised(source):
    return [run.text.strip() for run in typeset(source).runs
            if 'sup' in run.styles]


def test_a_plain_verse_number_between_raised_ones_is_raised():
    sup = '<hi type="super">%d</hi>'
    assert raised(f'{sup % 5} Jesus answered. 6 That which is born of the '
                  f'flesh. {sup % 7} Marvel not.') == ['5', '6', '7']


def test_the_numbers_after_the_last_raised_one_are_raised():
    """As far as the passage's own paragraph goes, not into the notes."""
    sup = '<hi type="super">%d</hi>'
    assert raised(f'<p>{sup % 26} And God said. 27 So God created. '
                  '28 And God blessed.</p><p>We have here 29 Things.</p>'
                  ) == ['26', '27', '28']


def test_a_book_s_number_is_not_a_verse_s():
    sup = '<hi type="super">%d</hi>'
    assert raised(f'{sup % 1} See 2 Tim. ii. 5 and 2 Cor. v. 1. '
                  f'{sup % 3} For this man.') == ['1', '3']


def test_a_number_out_of_sequence_stays_plain():
    sup = '<hi type="super">%d</hi>'
    assert raised(f'{sup % 5} He had 12 Men. {sup % 6} And so.') == ['5', '6']
