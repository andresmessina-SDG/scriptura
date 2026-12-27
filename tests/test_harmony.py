"""The harmony's data and lookups, without GTK.

The data is built and checked by tools/harmony/build_harmony.py; these tests
hold the shipped file to the shape the page reads, and check the lookups it
makes.
"""
import content
import harmony
import module_labels


def test_the_module_is_listed_and_named():
    assert harmony.MODULE_KEY in harmony.module_names()
    assert harmony.MODULE_KEY in content.readable_module_names()
    assert content.type_key(harmony.MODULE_KEY) == 'harmony'
    assert module_labels.display_name(harmony.MODULE_KEY) == \
        'The Harmony of the Gospels'


def test_robertsons_185_sections_in_14_parts():
    ids = harmony.section_ids()
    assert len(ids) == 185 and ids[0] == '1' and ids[-1] == '184'
    parts = harmony.data()['parts']
    assert len(parts) == 14
    assert sorted(sid for p in parts for sid in p['sections']) == sorted(ids)


def test_headings_are_in_sentence_case():
    """Robertson's capitals are print, not emphasis; names keep theirs."""
    s = harmony.section('72')
    assert s['heading'].startswith('The first retirement. The Twelve return')
    assert harmony.section('143')['heading'].endswith(
        "(possibly that of John Mark's father and mother)")
    for s in harmony.data()['sections']:
        assert not s['heading'].isupper(), s['id']
    # Divine titles keep Robertson's capitals; John Mark's father does not.
    assert harmony.section('2')['heading'].endswith('as the Word (Logos)')
    assert harmony.section('58')['heading'].endswith('about the Father')
    assert 'the Son of man' in harmony.section('84')['heading']


def test_spans_come_in_canonical_order():
    """Robertson leads with Mark; the columns never reorder."""
    assert list(harmony.gospel_spans('72')) == list(harmony.GOSPELS)
    assert harmony.ref_text(harmony.gospel_spans('72')['Mark'][0]) == \
        'Mark 6:30–44'


def test_a_verse_finds_its_section():
    assert harmony.section_for_verse('Matthew', 14, 15) == '72'
    assert harmony.section_for_verse('John', 6, 5) == '72'
    # A verse Robertson's text left out stands with its neighbours.
    assert harmony.section_for_verse('Mark', 11, 26) == '131'
    assert harmony.section_for_verse('Acts', 1, 9) is None


def test_the_lords_prayer_is_said_elsewhere_not_one_event():
    """Robertson gives two occasions (§54, §105): a fine link, not solid."""
    to_105 = [m for m in harmony.other_links('54') if m['target'] == '105']
    assert [m['kind'] for m in to_105] == ['same_words']
    assert to_105[0]['witnesses'] == ['eusebius', 'robertson']


def test_the_eusebius_lens_pairs_passages_outside_the_section():
    """§54 is Matthew alone; Eusebius sets Luke 11:1–4 beside its prayer."""
    rows = harmony.eusebius_rows('54')
    prayer = [r for r in rows if any(
        harmony.ref_text(x['span']).startswith('Luke 11:1')
        for x in r['cells'].get('Luke', []))]
    assert prayer and 'Matt' in prayer[0]['cells']
    for r in rows:
        assert r['table'] in harmony.CANON_GOSPELS


def test_textual_questions_are_stated_once_each():
    mark_end = harmony.section_for_verse('Mark', 16, 9)
    assert ('Eusebius’s tables end at Mark 16:8.', ('Mark', 16, 9)) in \
        harmony.facts(mark_end)
    assert any('7:53' in f for f, _v in harmony.facts('97'))
    assert [v for _f, v in harmony.facts('87')] == [('Matthew', 17, 21)]
    assert harmony.facts('72') == []
    # The readings open at a verse the section holds, not at Mark 16:9.
    assert harmony.facts('184')[0][1] == ('Mark', 16, 19)


def test_every_verse_the_revision_leaves_out_is_shown_and_said():
    """Robertson's note lists eleven; two were said and the rest shown with
    no word of it."""
    said = {v for s in harmony.section_ids() for f, v in harmony.facts(s)
            if 'Revised Version' in f}
    assert len(said) == 11
    assert ('John', 5, 4) in said and ('Luke', 23, 17) in said
    shown = {v for s in harmony.section_ids()
             for rs in harmony.gospel_spans(s).values() for r in rs
             for v in harmony.verses_of(r)}
    assert said <= shown
    assert ('Matthew', 8, 1) in shown


def test_only_robertsons_own_words_are_signed_robertson():
    """Three groups rest on Scripture; our note on them stood in quotation
    marks over his name."""
    his = {g['quote'] for g in harmony.data()['similar']
           if g['basis'] == 'robertson'}
    links = [(s, m) for s in harmony.section_ids()
             for m in harmony.other_links(s)]
    assert {m['quote'] for _s, m in links if m.get('quote')} <= his
    assert not any(q.isupper() for q in his)
    assert set(harmony.GROUP_NOTES) == {
        g['title'] for g in harmony.data()['similar'] if 'cite' in g}
    # The quarrel at the supper is § 144's: not said of § 90 and § 125.
    strife = harmony.GROUP_NOTES['The Twelve Contending for Supremacy']
    assert {frozenset((s, m['section'])) for s, m in links
            if m.get('note') == strife} == {
        frozenset(('90', '144')), frozenset(('125', '144'))}


def test_passages_outside_the_gospels_are_accounts_too():
    assert list(harmony.accounts('182')[0]['spans']) == ['1Cor']
    assert list(harmony.accounts('184')[0]['spans']) == ['Mark', 'Luke', 'Acts']


def test_the_sub_headings_divide_the_section_and_repeat_nothing():
    for sid, n in (('54', 9), ('64', 13)):
        rows = harmony.accounts(sid)
        assert len(rows) == n and all(r['title'] for r in rows)
        parts = [v for r in rows for rs in r['spans'].values() for p in rs
                 for v in harmony.verses_of(p)]
        whole = [v for rs in harmony.gospel_spans(sid).values() for p in rs
                 for v in harmony.verses_of(p)]
        assert sorted(parts) == sorted(whole)


def test_no_print_mark_or_stray_reference_is_left_in_the_settings():
    for sid in harmony.section_ids():
        s = harmony.section(sid)
        for line in (s['heading'], *s['setting'], *s.get('summary', [])):
            assert '_' not in line
            assert not line.startswith(('Matt', 'Mark ', 'Luke '))


def test_comparisons_lead_to_sections_that_are_there():
    assert harmony.see('110') == ['49', '50', '51', '114']
    assert harmony.see('102') == ['70']
    assert harmony.see('72') == []
    assert all(harmony.section(n) for s in harmony.section_ids()
               for n in harmony.see(s))


def test_joined_canon_rows_lose_no_pairing():
    """§ 2 printed both genealogies three times, once for each place in John
    they are paired with."""
    rows = harmony.eusebius_rows('2')
    assert sum('Matt' in r['cells'] and r['cells']['Matt'][0]['id'] == '1.1'
               for r in rows) == 1
    eus = harmony._eusebius()
    for sid in harmony.section_ids():
        shown = set()
        for r in harmony.eusebius_rows(sid):
            ids = [x['id'] for c in r['cells'].values() for x in c]
            shown |= {(a, b) for a in ids for b in ids}
        assert all((e, a) in shown for e in harmony.eusebian_sections(sid)
                   for a in eus[e]['assoc']), sid


def test_the_one_odd_canon_is_read_as_canon_one_and_said():
    assert harmony.canon('I.IV') == 'I'
    with_odd = [s for s in harmony.section_ids()
                if any('I.IV' in f for f, _v in harmony.facts(s))]
    assert with_odd == ['141']
    assert 'I.IV' not in harmony.canons('141')


def test_places_fall_inside_their_gospel():
    """John's temple cleansing near his start, the Synoptics' near their end."""
    john = harmony.place(harmony.gospel_spans('31')['John'][0])
    mark = harmony.place(harmony.gospel_spans('129')['Mark'][0])
    assert 0 <= john[0] < john[1] < 0.15
    assert 0.6 < mark[0] < mark[1] <= 1


def test_words_keep_text_and_strongs_in_order():
    markup = ('<w savlm="strong:G2532">And</w> <w savlm="strong:G3588 '
              'strong:G652">the apostles</w>, <w savlm="strong:G3756"/>'
              'went<note type="x">a note</note>')
    got = harmony.words(markup)
    assert ''.join(t for t, _n in got) == 'And the apostles, went'
    assert got[2] == ('the apostles', frozenset({'G3588', 'G652'}))


def test_shared_numbers_leave_out_function_words():
    a = [(1, 1, [('loaves', frozenset({'G740'})), ('and', frozenset({'G2532'}))])]
    b = [(2, 1, [('loaves', frozenset({'G740'})), ('and', frozenset({'G2532'}))])]
    c = [(3, 1, [('boat', frozenset({'G4143'}))])]
    assert harmony.shared_numbers([a, b, c]) == [{'G740'}, {'G740'}, set()]


def test_signs_sit_where_a_shared_section_begins_in_each_gospel():
    """§72 starts at Mark 6:30 and John 6:1; a one-Gospel section (§56,
    Luke 7:11) gets no sign: there is nothing to set beside it."""
    assert harmony.section_starts('Mark', 6)[30] == '72'
    assert harmony.section_starts('John', 6)[1] == '72'
    assert 11 not in harmony.section_starts('Luke', 7)
    assert harmony.section_starts('Acts', 1) == {}
    assert harmony.told('72') == (True, True, True, True)
    assert harmony.gospel_of('Luke') == 2 and harmony.gospel_of('Acts') is None


def test_a_chapter_outside_the_gospels_leaves_the_harmony_unread():
    """Every chapter's render asks for its signs; Romans must not pay for
    reading the harmony's data to learn it has none."""
    harmony.data.cache_clear()
    harmony._starts.cache_clear()
    assert harmony.section_starts('Romans', 8) == {}
    assert harmony.data.cache_info().currsize == 0


def test_the_eusebius_rows_are_worked_out_once_a_section():
    """The page asks for them on every resize of a drag."""
    assert harmony.eusebius_rows('54') is harmony.eusebius_rows('54')
    assert harmony.eusebian_sections('54') is harmony.eusebian_sections('54')


def test_the_passion_is_dense_but_bounded():
    """At most 14 signs in one chapter (Luke 9), as the research measured;
    a section Robertson resumes after a break signs only where it begins.
    Mark 14 has §152 once, at verse 26, though Robertson resumes it at 32."""
    worst = max(len(harmony.section_starts(harmony.BOOK[b], c))
                for b, n in (('Matt', 28), ('Mark', 16), ('Luke', 24),
                             ('John', 21)) for c in range(1, n + 1))
    assert worst == 14
    assert list(harmony.section_starts('Mark', 14).values()).count('152') == 1


def test_same_verse_starts_and_matt_8_1_resolve():
    """Multiple multi-Gospel sections starting on the same verse are all kept
    by section_starts_all(), and Matt 8:1 resolves to §54 without adding a
    spurious RV-omission fact."""
    assert harmony.section_starts_all('Mark', 1)[14] == ('34', '37')
    assert harmony.section_starts_all('Luke', 22)[54] == ('155', '156')
    assert harmony.section_starts_all('Mark', 15)[1] == ('157', '159')
    assert harmony.section_for_verse('Matthew', 8, 1) == '54'
    assert not any('8:1' in f for f, _v in harmony.facts('54'))


def test_words_collapses_spaces_left_by_dropped_notes():
    got = harmony.words('God <note type="x">n</note> loved')
    assert ''.join(t for t, _n in got) == 'God loved'
