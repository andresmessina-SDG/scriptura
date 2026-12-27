"""lexicon_entries: Strong's entries set right, and the meaning alone."""
import lexicon_entries as le

HEBREW = (" 2617  checed  kheh'-sed\n\n from 02616; kindness; by implication "
          "(towards God) piety:\n rarely (by opposition) reproof, or "
          "(subject.) beauty:--favour,\n good deed(-liness, -ness), X mercy, "
          "+ pity.\n see HEBREW for 02616\n")
GREEK = ('<entry n="26"><orth type="writing">a)ga&amp;ph</orth><orth>ἀγάπη</orth>'
         '<orth type="trans">agape</orth><pron>{ag-ah\'-pay}</pron>\n'
         '<def>from 25; love, i.e. affection; see also 02617:--charity, '
         'dear.\n see GREEK for 25\n see HEBREW for 02617</def></entry>')


def test_a_hebrew_entry_has_its_word_and_sound():
    head = le.strongs(HEBREW, 'H2617').split('\n')[0]
    assert head == "חֶסֶד\u2003cheçed\u2003kheh'-sed"


def test_a_number_says_its_language_once():
    out = le.strongs(HEBREW, 'H2617')
    assert 'from H2616; kindness' in out
    assert 'see HEBREW' not in out
    greek = le.strongs(GREEK, 'G26')
    assert 'from G25;' in greek and 'H2617' in greek


def test_the_king_james_words_stand_on_their_own_line():
    out = le.strongs(HEBREW, 'H2617')
    assert ':--' not in out
    assert out.split('\n')[-1] == (
        'King James: favour, good deed(-liness, -ness), × mercy, + pity.')


def test_dodson_comes_first_and_strongs_after():
    lines = le.strongs(GREEK, 'G26', ('ἀγάπη, ης, ἡ', 'love, esteem')).split('\n')
    assert lines[0].startswith('ἀγάπη, ης, ἡ\u2003agape')
    assert lines[1] == 'love, esteem'
    assert any('from G25; love' in line for line in lines[2:])


def test_every_hebrew_number_has_a_word():
    words = le._hebrew_headwords()
    assert len(words) == 8674
    assert words['430'][0] == 'אֱלֹהִים'


def test_beta_code():
    assert le.greek('a)ga/ph, hs, h(') == 'ἀγάπη, ης, ἡ'
    assert le.greek('*)aarw/n, o(') == 'Ἀαρών, ὁ'
    assert le.greek('*xristo/s, ou=, o(') == 'Χριστός, οῦ, ὁ'


def test_the_gloss_skips_the_septuagint_and_the_origin():
    entry = ('<b>ἀγάπη</b>, -ης, ἡ\n [in LXX for \u2068אַהֲבָה\u2069 ;]\n'
             '<b>love, goodwill, esteem</b>: Jhn.13:35')
    assert le.gloss(entry, 'G26') == ('ἀγάπη, -ης, ἡ',
                                      'love, goodwill, esteem')
    head, meaning = le.gloss(le.strongs(HEBREW, 'H2617'), 'H2617')
    assert head.startswith('חֶסֶד')
    assert meaning.startswith('kindness; by implication')
    assert 'favour' not in meaning


def test_the_gloss_does_not_stop_at_an_abbreviation():
    entry = 'word\na thing, i.e. another thing, cf. a third'
    assert le.gloss(entry, 'H1')[1].endswith('a third')


def test_the_gloss_is_capped_at_a_word():
    meaning = le.gloss('word\n' + 'scholarly note ' * 60, 'H1')[1]
    assert len(meaning) <= 201 and meaning.endswith('…')


def test_nothing_in_nothing_out():
    assert le.gloss('', 'H1') == ('', '')


def test_the_sound_is_the_first_one_alone():
    """The module joins two spellings in Chinese: "ak'-ohn} 或 hekon"."""
    raw = GREEK.replace("{ag-ah'-pay}", "{ag-ah'-pay} 或 agapa {ag-ap'-ah}")
    assert le.strongs(raw, 'G26').split('\n')[0].endswith("\u2003ag-ah'-pay")


def test_a_mismatched_brace_is_a_bracket():
    raw = HEBREW.replace('(subject.)', '(subject.}')
    assert '(subject.) beauty' in le.strongs(raw, 'H2617')


def test_tidy_closes_the_gaps_a_source_leaves():
    assert le.tidy('[in LXX for x * ;] a') == '[in LXX for x *] a'
    assert le.tidy('in plural , <i>( passive )</i>,, ὅτι..') == \
        'in plural, <i>(passive)</i>, ὅτι..'
