"""The genealogy table, its geometry and its plates.

No display required: `genealogy_bridge`, `genealogy_layout` and
`genealogy_svg` import no GTK, which is the reason they are separate from
`genealogy_reader` at all. The reader's own widget — the Cairo paint, the
Pango measurement and the hit list — is covered in test_genealogy_reader.py,
which draws every chart onto an image surface.

The assertions here are mostly about honesty rather than pixels — that a
telescoped edge stays telescoped, that a name is not an identity, that a
number never appears without the tradition it was computed under.
"""

import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import genealogy_bridge as gb          # noqa: E402
import genealogy_layout as gl          # noqa: E402
import genealogy_svg as gsvg           # noqa: E402

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── the table ──────────────────────────────────────────────────────────────

def test_every_edge_cites_a_parsable_verse():
    """The rule the whole design rests on. An uncited edge is an assertion."""
    for e in gb.document()['edges']:
        assert e['ref']['book'], e
        assert e['ref']['chapter'] > 0, e
        assert e['ref']['verse'] > 0, e


def test_every_edge_joins_two_known_people():
    people = gb.document()['people']
    for e in gb.document()['edges']:
        assert e['parent'] in people, e
        assert e['child'] in people, e
        if e['mother']:
            assert e['mother'] in people, e


def test_telescoped_edges_say_how_many_and_who_names_them():
    """"Three generations omitted" with no cross-citation tells a reader
    something is missing and gives them nowhere to look."""
    found = 0
    for e in gb.document()['edges']:
        if e['kind'] != 'descends':
            continue
        found += 1
        assert e['omits'] > 0, e
        assert gb.parse_ref(e['cross']) is not None, e
    assert found >= 2, 'Matthew telescopes at least twice; the table lost one'


def test_matthew_omits_the_three_kings_chronicles_names():
    """Matt 1:8 runs Joram to Uzziah; 1 Chr 3:11-12 puts three kings between
    them. A chart that drew this as an ordinary begetting would teach
    something false."""
    edges = gb.chain('abraham', 'jesus', 'Matthew')
    step = [e for e in edges
            if e['parent'] == 'joram' and e['child'] == 'uzziah']
    assert len(step) == 1
    assert step[0]['kind'] == 'descends'
    assert step[0]['omits'] == 3
    assert step[0]['cross'].startswith('1 Chronicles 3')
    # And the men themselves are in the table, so a reader who looks one up is
    # told who does name him.
    for pid in ('ahaziah', 'joash', 'amaziah'):
        assert pid in gb.document()['people']


def test_a_name_is_not_an_identity():
    """Matthew names two different men Jacob: the patriarch in 1:2 and
    Joseph's father in 1:15. Folding them together closed the chain into a
    loop and lost the end of the genealogy; that is what this guards."""
    assert gb.resolve('Jacob', 'Matthew', 1, 2) == ['jacob']
    assert gb.resolve('Jacob', 'Matthew', 1, 15) == ['jacob_f']
    chain = gb.chain('abraham', 'jesus', 'Matthew')
    assert chain, 'the Matthew chain must reach Jesus'
    assert chain[-1]['child'] == 'jesus'


def test_one_person_many_surface_forms():
    """Ruth 4 says Pharez, Matthew says Phares, and they are one man. The id
    is the key; the surface string never is."""
    assert gb.resolve('Pharez', 'Ruth', 4, 18) == ['perez']
    assert gb.resolve('Phares', 'Matthew', 1, 3) == ['perez']
    assert gb.resolve('Booz', 'Matthew', 1, 5) == ['boaz']
    assert gb.resolve('Boaz', 'Ruth', 2, 1) == ['boaz']


@pytest.mark.parametrize('word,book,chapter,verse', [
    ('Joseph', 'Acts', 1, 23),          # called Barsabas, not our Joseph
    ('Judah', 'Isaiah', 1, 1),          # the kingdom
    ('Eliezer', 'Genesis', 15, 2),      # Abraham's steward, not Moses' son
    ('Mary', 'John', 20, 1),            # Magdalene
    ('Levi', 'Mark', 2, 14),            # the tax collector
])
def test_a_name_is_never_answered_with_the_wrong_man(word, book, chapter,
                                                     verse):
    """The panel says who somebody's father was. For a name it cannot place,
    or a man the charts do not draw, it says nothing."""
    assert gb.fragment_for(word, book, chapter, verse) is None


def test_a_psalm_title_inside_verse_1_names_its_man():
    """The Reina-Valera and the Synodal print the title in verse 1."""
    assert gb.resolve('David', 'Psalms', 51, 0) == ['david']
    assert gb.resolve('David', 'Psalms', 51, 1) == ['david']
    assert gb.resolve('David', 'Psalms', 51, 2) == []


def test_the_1909_reina_valera_s_spellings_are_known(monkeypatch):
    """The Spanish Bible the app offers first writes Henoch and Japhet."""
    monkeypatch.setattr(gb, 'current_language', lambda: 'es')
    assert gb.resolve('Naor', 'Genesis', 11, 26) == ['nahor_t']
    # Only a name, and only in a verse that names the man.
    assert gb.resolve('naor', 'Genesis', 11, 26) == []
    assert gb.resolve('Naor', 'Genesis', 12, 1) == []


def test_surface_lookup_ignores_case_and_accents():
    """Spanish writes JUDÁ, and a split accent already cost this app 826
    occurrences of that exact word once."""
    at = ('Genesis', 38, 1)
    assert (gb.resolve('JUDAH', *at) == gb.resolve('judah', *at)
            == gb.resolve('Judah', *at) == ['judah'])


def test_matthew_and_luke_agree_at_exactly_the_shared_names():
    """They touch at Abraham through David, at Shealtiel and Zerubbabel, and
    at Jesus — and nowhere else. An earlier build reported that they disagreed
    about the father of Phares, because Luke's "Juda" had been given an id of
    its own."""
    mt = [e['parent'] for e in gb.chain('abraham', 'jesus', 'Matthew')]
    lk = [e['parent'] for e in gb.chain('god', 'jesus', 'Luke')]
    shared = [p for p in mt if p in set(lk)]
    assert 'judah' in shared
    assert 'david' in shared
    assert 'shealtiel' in shared and 'zerubbabel' in shared
    # Solomon is Matthew's route and Nathan is Luke's; neither may be shared.
    assert 'solomon' not in shared
    assert 'nathan' not in shared


def test_lukes_extra_cainan_is_a_different_man():
    """Luke names a Cainan between Arphaxad and Sala that the Hebrew of
    Genesis 11 does not. Folding him into the Cainan of Genesis 5 would erase
    the one place Luke visibly follows a different text."""
    assert 'cainan_lk' in gb.document()['people']
    assert gb.resolve('Cainan', 'Luke', 3, 36)[0] == 'cainan_lk'


def test_matthews_last_step_is_not_a_begetting():
    """Matt 1:16 stops saying "begat". Jesus is born of Mary; Joseph is her
    husband. A chain that rendered these as two more fathers would be putting
    words in the evangelist's mouth."""
    chain = gb.chain('abraham', 'jesus', 'Matthew')
    kinds = [e['kind'] for e in chain[-2:]]
    assert kinds == ['husband', 'born_of']


def test_lukes_last_step_is_a_claim_not_a_link():
    chain = gb.chain('god', 'jesus', 'Luke')
    assert chain[0]['kind'] == 'of_god'
    assert chain[-1]['kind'] == 'supposed'


def test_matthew_counts_fourteen_fourteen_and_thirteen():
    """Matthew asserts three sets of fourteen (1:17) and writes thirteen in
    the third. The chart prints what is there and says so in his own column;
    it must never renumber to make the claim come out."""
    plate = gl.build('matthew', gl.estimate, 900)
    said = [p.text for p in plate.prims if p.kind == 'text']
    assert said.count('14 names') == 2
    assert '13 names, which Matthew counts as 14' in said


def test_the_four_women_hang_on_the_right_children():
    """Matthew attaches each woman to the child, not the father: "Salmon begat
    Booz of Rachab" makes Rahab Boaz's mother. Getting this wrong on David
    rather than Solomon is a mistake this project has already made once."""
    mothers = {e['child']: e['mother']
               for e in gb.chain('abraham', 'jesus', 'Matthew') if e['mother']}
    assert mothers == {'perez': 'tamar', 'boaz': 'rahab',
                       'obed': 'ruth', 'solomon': 'bathsheba'}
    assert 'david' not in mothers


# ── the lifespans ──────────────────────────────────────────────────────────

def test_lifespans_only_ship_for_a_tradition_we_have_the_text_for():
    """No year on screen without its source named. The Hebrew's figures and
    Brenton's from the Greek can both be read in a Bible the app installs;
    the Samaritan's cannot, so there is no button for it."""
    assert [k for k, _label in gb.traditions()] == ['mt', 'lxx']
    for cid in ('gen5_lives', 'gen11_lives'):
        for text, _label in gb.traditions():
            assert gb.lifespans(cid, text), (cid, text)


def test_methuselah_dies_in_the_flood_year():
    """Arithmetic on Genesis 5:3-32 and 7:6, not a chronology from anywhere
    else. If the table is edited and this stops being true, the table is
    wrong — this is the fact the whole lifespan chart exists to show."""
    rows = gb.lifespans('gen5_lives')
    born, acc = {}, 0
    for ls in rows:
        born[ls['person']] = acc
        acc += ls['begat']
    death = {ls['person']: born[ls['person']] + ls['total'] for ls in rows}
    flood = born['noah'] + 600
    assert flood == 1656
    assert death['methuselah'] == flood


def test_adam_is_alive_when_lamech_is_born():
    """The other thing no list can show."""
    rows = gb.lifespans('gen5_lives')
    born, acc = {}, 0
    for ls in rows:
        born[ls['person']] = acc
        acc += ls['begat']
    adam = next(ls for ls in rows if ls['person'] == 'adam')
    assert born['lamech'] < born['adam'] + adam['total']


# ── markers ────────────────────────────────────────────────────────────────

def test_a_genealogy_chapter_gets_one_marker_not_fifteen():
    """A mark per verse in Matthew 1 marks every line on the page, which marks
    nothing. Dense chapters get one way in."""
    assert len(gb.verses_with_people('Matthew', 1)) > 10
    assert len(gb.marker_verses('Matthew', 1)) == 1
    assert len(gb.marker_verses('Genesis', 5)) == 1


def test_a_sparse_chapter_keeps_its_per_verse_markers(monkeypatch):
    """Where the reference is rare the marker is a cue, exactly like the
    artifact marker — so the thinning must be a threshold, not a blanket.

    Driven directly rather than by finding an example: every chapter the
    curated table currently touches IS a genealogy chapter, so real data
    exercises only one side of the rule. When the table grows to cover a
    narrative chapter that names two or three people, this is the behaviour it
    will get."""
    monkeypatch.setattr(gb, 'verses_with_people',
                        lambda book, chapter: {4, 11})
    assert gb.marker_verses('Genesis', 22) == {4, 11}
    monkeypatch.setattr(gb, 'verses_with_people',
                        lambda book, chapter: {1, 2, 3, 4})
    assert gb.marker_verses('Genesis', 22) == {1}


def test_no_markers_where_the_table_is_silent():
    assert gb.verses_with_people('John', 3) == set()
    assert gb.marker_verses('John', 3) == set()


# ── the peek fragment ──────────────────────────────────────────────────────

def _rows(frag):
    return {r['label']: [p[0] for p in r['people']] for r in frag['rows']}


def test_fragment_answers_parents_and_children():
    frag = gb.fragment_for('Booz', 'Matthew', 1, 5)
    assert _rows(frag) == {'Father': ['salmon'], 'Mother': ['rahab'],
                           'Married': ['ruth'], 'Children': ['obed']}


def test_jesus_is_born_of_mary_and_supposed_the_son_of_joseph():
    """The panel said "Parents: Joseph, Mary", which neither writer does."""
    assert _rows(gb.fragment('jesus')) == {
        'Mother': ['mary'], 'Son, as was supposed, of': ['joseph_h']}


def test_joseph_is_one_man_with_two_fathers():
    """Jacob in Matthew, Heli in Luke: the question itself, which a separate
    man for each list would hide."""
    assert _rows(gb.fragment('joseph_h'))['Father'] == ['jacob_f', 'heli']


def test_fragment_gives_each_person_once_with_the_reader_s_own_verse():
    """Boaz is Salmon's son in three books. Three rows saying "Salmon" would
    fill the peek with the same answer three times, and the peek has 140-320px
    of body to work with."""
    for book, chapter, verse in (('Ruth', 4, 21), ('Matthew', 1, 5),
                                 ('Luke', 3, 32)):
        frag = gb.fragment_for('Boaz', book, chapter, verse) \
            or gb.fragment_for('Booz', book, chapter, verse)
        (pid, _name, ref), = frag['rows'][0]['people']
        assert (pid, ref['book']) == ('salmon', book)


def test_fragment_offers_the_chart_for_the_book_being_read():
    assert gb.fragment_for('Booz', 'Matthew', 1, 5)['chart'] == 'matthew'
    assert gb.fragment_for('Boaz', 'Ruth', 4, 21)['chart'] == 'ruth'


def test_chart_offered_is_one_the_person_appears_on():
    """Judah is cited from Genesis and so is the Adam-to-Noah chain, but Judah
    is not on it. Matching by book alone sent the reader to a chart their
    person was not in."""
    for pid in ('judah', 'adam', 'boaz', 'jesus'):
        cid = gb.chart_containing(pid)
        assert cid, pid
        assert pid in gb.chart_people(cid), (pid, cid)


def test_unknown_word_gets_no_fragment():
    assert gb.fragment_for('notwithstanding', 'Matthew', 1, 5) is None


# ── geometry ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('cid', [c['id'] for c in gb.charts()])
def test_every_chart_draws_something(cid):
    plate = gl.build(cid, gl.estimate, 760)
    assert plate.height > 0
    assert plate.prims
    assert plate.alt, 'a drawn chart with no text equivalent is invisible'


@pytest.mark.parametrize('cid', [c['id'] for c in gb.charts()])
def test_nothing_runs_off_its_plate(cid):
    """The bug this app has shipped twice: a translated string in a fixed
    container overflows. Measured, not eyeballed, and with a measurer wider
    than any real face as well."""
    for by in (1.0, 1.6):
        def measure(text, face):
            return gl.estimate(text, face) * by
        for width in (300.0, 560.0, 760.0, 1040.0):
            plate = gl.build(cid, measure, width)
            for p in plate.prims:
                if p.kind != 'text':
                    continue
                w = measure(p.text, p.face)
                x0 = p.x - {'start': 0, 'middle': w / 2, 'end': w}[p.anchor]
                assert x0 >= -1, (cid, width, p.text)
                assert x0 + w <= plate.width + 1, (cid, width, p.text)


@pytest.mark.parametrize('cid', ['gen5', 'gen11', 'matthew', 'luke',
                                 'priests', 'kings', 'witnesses'])
def test_every_name_in_a_list_is_printed(cid):
    """Runs of names used to fold into one row, and the reader who came to
    see the list met "7 generations, collapsed"."""
    said = ' '.join(p.text for p in gl.build(cid, gl.estimate, 900).prims
                    if p.kind == 'text')
    drawn = {e[end] for e in gb.chart_edges(cid) for end in ('parent', 'child')}
    assert not [pid for pid in drawn if gb.person_name(pid) not in said]


def test_two_families_never_hang_from_one_line():
    """Drawn up tight for a narrow pane, two families' bars ran into each
    other, and Asahel hung from Abigail."""
    for cid in ('terah', 'levi', 'david'):
        sons = {}
        for e in gb.chart_edges(cid):
            sons.setdefault(e['parent'], []).append(e['child'])
        for width in (300.0, 560.0, 700.0, 900.0):
            plate = gl.build(cid, gl.estimate, width)
            at = {h.payload: h.x + h.w / 2 for h in plate.hits
                  if h.kind == 'person'}
            row = {h.payload: h.y for h in plate.hits if h.kind == 'person'}
            bars = {}
            for father, kids in sons.items():
                xs = [at[p] for p in (father, *kids)]
                bars.setdefault(round(max(row[k] for k in kids)), []).append(
                    (min(xs), max(xs)))
            for spans in bars.values():
                spans.sort()
                for (_a, right), (left, _b) in zip(spans, spans[1:]):
                    assert left - right > 10, (cid, width)


def test_columns_fall_under_each_other_when_the_pane_is_narrow():
    """Three sets of fourteen side by side, then two and one, then one under
    another: never squeezed until a name meets its verse."""
    def heads(width):
        heads = [p for p in gl.build('matthew', gl.estimate, width).prims
                 if p.face == gl.HEAD]
        return len({p.x for p in heads}), len({p.y for p in heads})
    assert heads(900.0) == (3, 1)
    assert heads(300.0) == (1, 3)


def test_the_covenant_thread_is_gold_on_every_structure():
    """The thread is what makes the charts one system rather than several
    drawings; it must not be a per-chart decision."""
    for cid in ('gen5', 'matthew', 'gen5_lives', 'house_jacob'):
        plate = gl.build(cid, gl.estimate, 760)
        assert any(p.role == 'thread' for p in plate.prims), cid


def test_lifespan_plate_names_its_tradition():
    for text, label in gb.traditions():
        plate = gl.build('gen5_lives', gl.estimate, 760, text)
        assert [p.text for p in plate.prims
                if p.role == 'chip-on'] == [label]
        assert 'Reckoned under the %s.' % label in plate.alt


def test_abraham_s_birth_is_left_open():
    """Terah was 70 (Genesis 11:26) or 130 (12:4 with 11:32 and Acts 7:4).
    The chart draws both and picks neither."""
    plate = gl.build('gen11_lives', gl.estimate, 760)
    assert [h.payload for h in plate.hits
            if h.kind == 'person'].count('abraham') == 2


def test_every_verse_number_goes_to_its_verse():
    plate = gl.build('gen5', gl.estimate, 760)
    verse_hits = [h for h in plate.hits if h.kind == 'verse']
    assert verse_hits
    for h in verse_hits:
        assert re.match(r'^.+\|\d+\|\d+$', h.payload), h.payload


# ── the SVG backend ────────────────────────────────────────────────────────

@pytest.mark.parametrize('dark', [False, True])
def test_svg_parses_and_carries_its_text_equivalent(dark):
    from xml.dom import minidom
    plate = gl.build('matthew', gl.estimate, 760)
    svg = gsvg.render(plate, dark=dark)
    doc = minidom.parseString(svg)
    assert doc.getElementsByTagName('title')
    desc = doc.getElementsByTagName('desc')
    assert desc and desc[0].firstChild.data.strip()


def test_svg_uses_no_css_variables():
    """librsvg does not resolve `var()`, and the first version of this backend
    rendered every plate as a black rectangle because of it. The theme is a
    render parameter instead."""
    for dark in (False, True):
        svg = gsvg.render(gl.build('gen5', gl.estimate, 760), dark=dark)
        assert 'var(--' not in svg


def test_light_and_dark_plates_actually_differ():
    plate = gl.build('gen5', gl.estimate, 760)
    assert gsvg.render(plate, dark=False) != gsvg.render(plate, dark=True)


# ── the tools ──────────────────────────────────────────────────────────────

def test_the_build_audit_is_clean():
    """`tools/gen_genealogy.py` is the atlas's build-time guarantee applied to
    this table. A clean run is the contract."""
    r = subprocess.run([sys.executable,
                        os.path.join(_ROOT, 'tools', 'gen_genealogy.py'),
                        '--check'],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_generated_strings_are_in_sync_with_the_table():
    """xgettext cannot read TOML, so the msgids are mirrored into
    genealogy_strings.py. A curator who adds a person and forgets to
    regenerate should get a red test now, not an untranslatable name later."""
    r = subprocess.run([sys.executable,
                        os.path.join(_ROOT, 'tools',
                                     'gen_genealogy_strings.py'), '--check'],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_translatable_field_reaches_the_pot_file():
    """Spot-check the bridge and the mirror agree on what a msgid looks like:
    a person name is extracted WITH its context, because several of these are
    also book names."""
    import genealogy_strings
    src = open(genealogy_strings.__file__, encoding='utf-8').read()
    assert "C_('person', 'Ruth')" in src
    assert "C_('person', 'Judah')" in src
    # ...and the plain fields without one.
    assert "N_('The Book of Generations')" in src


def test_person_names_are_translated_through_a_context():
    """`Ruth` the woman and `Ruth` the book are one word in English and need
    not be in every language."""
    assert gb.person_name('ruth') == 'Ruth'
    assert gb.person_name('judah') == 'Judah'


def test_module_registers_with_the_content_registry():
    import content
    assert content.type_key(gb.MODULE_KEY) == 'genealogy'
    assert gb.MODULE_KEY in content.readable_module_names()


def test_module_info_is_complete():
    info = gb.info()
    for key in ('description', 'type', 'license', 'about'):
        assert info.get(key), key


def test_no_chart_cites_a_book_it_is_not_drawn_from():
    """A chart's whole claim is that every line cites the passage in front of
    you. The last row has no next edge and looked for any verse where the
    person begets, which put "Matthew 1:2" on the final row of a Genesis 11
    chart and "Matthew 1:6" on the final row of Ruth 4."""
    for cid in ('gen5', 'gen11', 'ruth', 'matthew', 'luke', 'nations'):
        c = gb.chart(cid)
        books = {gb.passage_book(c['passage'])}
        cited = {h.payload.split('|')[0]
                 for h in gl.build(cid, gl.estimate, 760).hits
                 if h.kind == 'verse' and '–' not in h.label}
        assert cited == books, cid


def test_the_display_name_router_knows_this_module():
    """`module_labels.display_name` is a chain of `is_x_module` branches, and a
    feature that forgets to add one shows its raw key in the pane header —
    which is what "BookOfGenerations" was doing above a document titled The
    Book of Generations."""
    import module_labels

    for name in gb.module_names():
        assert module_labels.display_name(name) == gb.display_name()
        assert module_labels.display_name(name) != name


@pytest.mark.parametrize('cid', [c['id'] for c in gb.charts()])
def test_every_name_a_reader_can_click_goes_somewhere(cid):
    """A name lights up under the pointer and shows a tooltip, so it promises
    a destination. Sixty-three of the ninety-nine did not have one: they
    resolved to the chart they were already being read on, and on Genesis 5,
    Genesis 11 and Ruth that was every name on the page.

    A name always has the verse that names it, which is what the fallback is
    for — including a mother, who is neither the parent nor the child of any
    edge but a field on one.
    """
    for hit in gl.build(cid, gl.estimate, 900.0).hits:
        if hit.kind != 'person':
            continue
        pid = hit.payload
        elsewhere = gb.chart_containing(pid) not in ('', cid)
        verse = (gb.parents_of(pid) or gb.births_named(pid)
                 or gb.children_of(pid))
        assert elsewhere or verse, (cid, hit.label, 'leads nowhere')


def test_a_name_leads_where_its_own_row_says():
    """Derived from the person rather than carried by the row, the verse
    disagreed with the one printed beside it: Obed read on the Ruth chart
    resolved to Matthew 1:5."""
    for cid in ('gen11', 'ruth', 'matthew', 'nations'):
        plate = gl.build(cid, gl.estimate, 900.0)
        verses = [(h.y, h.payload) for h in plate.hits if h.kind == 'verse']
        for h in plate.hits:
            if h.kind == 'person' and h.ref:
                assert any(ref == h.ref and abs(y - h.y) < 9
                           for y, ref in verses), h.label


# ── opening the book, and its doors ─────────────────────────────────────────

@pytest.mark.parametrize('book,chapter,verse,cid', [
    ('Genesis', 5, 0, 'gen5'), ('Genesis', 10, 0, 'nations'),
    ('Genesis', 11, 0, 'gen11'), ('Genesis', 4, 0, 'cain'),
    ('Ruth', 4, 0, 'ruth'), ('Exodus', 6, 0, 'levi'),
    ('Matthew', 1, 3, 'matthew'), ('Luke', 3, 30, 'luke'),
    ('John', 3, 16, '')])
def test_a_chapter_opens_the_chart_that_draws_it(book, chapter, verse, cid):
    assert gb.chart_for(book, chapter, verse) == cid


def test_every_chart_is_on_a_page():
    pages = {c['id'] for c in gb.charts() if c['page']}
    for c in gb.charts():
        assert gb.host_of(c['id']) in pages, c['id']


def test_an_empty_field_never_reaches_the_catalogue(monkeypatch):
    """gettext answers an empty string with the catalogue's own header, so in
    Spanish and Russian a column with no heading was headed
    "Project-Id-Version"."""
    asked = []
    monkeypatch.setattr(gl, '_', lambda t: asked.append(t) or t)
    monkeypatch.setattr(gb, '_', lambda t: asked.append(t) or t)
    for c in gb.charts():
        gl.build(c['id'], gl.estimate, 760)
    for pid in gb.document()['people']:
        gb.fragment(pid)
    assert asked and '' not in asked


@pytest.mark.parametrize('dark', [False, True])
def test_type_on_a_chart_can_be_read(dark):
    """Captions in the drawing colours read at 3:1 and less. Everything set
    as type has 4.5:1 on the paper it stands on."""
    def light(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
             for v in c]
        return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]

    roles = {p.role for c in gb.charts() for t in ('mt', 'lxx')
             for p in gl.build(c['id'], gl.estimate, 760, t).prims
             if p.kind == 'text'}
    for paper in ('#1e1e1e', '#242424') if dark else ('#ffffff', '#f7f3ec'):
        for role in roles:
            a, b = sorted((light(gsvg.PALETTE[role][dark]), light(paper)))
            assert (b + .05) / (a + .05) >= 4.5, (role, paper)


def test_prose_carries_no_line_breaks_of_its_own():
    """A wrapping label breaks lines where the pane needs them. The opening
    paragraph used to keep the source file's own breaks as well, so in a
    narrow pane it read "They / are not / filler" in English, while the
    Spanish and Russian, written without them, wrapped cleanly. Paragraph
    breaks (a blank line) are fine; a lone newline is not."""
    import tomllib
    with open(os.path.join(_ROOT, 'data', 'genealogy', 'genealogy.toml'), 'rb') as f:
        table = tomllib.load(f)

    def strings(node, path=''):
        if isinstance(node, dict):
            for k, v in node.items():
                yield from strings(v, f'{path}.{k}')
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from strings(v, f'{path}[{i}]')
        elif isinstance(node, str):
            yield path, node.strip()

    wrapped = [p for p, s in strings(table) if re.search(r'[^\n]\n[^\n]', s)]
    assert not wrapped, f'hard line breaks in {wrapped}'


def test_god_has_no_family_peek():
    # Luke 3:38's "son of God" is a claim the chart draws, not a family
    # link: a double-clicked "God" answered "Children: Adam".
    assert gb.fragment_for('God', '2 Corinthians', 6, 4) is None


def test_adams_peek_does_not_name_god_a_parent():
    frag = gb.fragment_for('Adam', 'Luke', 3, 38)
    assert _rows(frag) == {'Married': ['eve'],
                           'Children': ['cain', 'abel', 'seth']}
    assert frag['chart'] == 'luke'      # the chart still draws Luke's line
