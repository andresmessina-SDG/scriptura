"""Guards for the Scripture in Stone gallery.

The gallery is curated in TOML, which xgettext cannot read, so every word of
it reached the reader in English whatever language the app was running in. A
Russian reader opened «Писание в камне» on a page headed "Scripture in
Stone". `tools/gen_archaeology_strings.py` mirrors the strings where the
extractor can see them; these check the two halves stay agreed, and that the
three fields deliberately left in the original stay that way.
"""

import importlib.util
import os
import tomllib
from types import SimpleNamespace

import pytest

import archaeology_bridge as ab

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _generator():
    spec = importlib.util.spec_from_file_location(
        'gen_archaeology_strings',
        os.path.join(ROOT, 'tools', 'gen_archaeology_strings.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def loud(monkeypatch):
    """Rebuild the document with a translator that shouts.

    Every string that goes through `_()` comes back upper-cased, so the test
    can see which fields the bridge translates and which it hands through —
    without a compiled catalogue, which a source checkout does not have.
    """
    monkeypatch.setattr(ab, '_', str.upper)
    monkeypatch.setattr(ab, '_doc', None)
    monkeypatch.setattr(ab, '_doc_lang', None)
    return ab.document()


def test_the_mirror_matches_the_toml():
    """A curator who adds an artifact and forgets to regenerate gets a red
    test here rather than an untranslatable caption six months later."""
    gen = _generator()
    with open(os.path.join(ROOT, 'archaeology_strings.py'),
              encoding='utf-8') as f:
        assert f.read() == gen.render(gen.collect()), \
            'archaeology_strings.py is stale — run tools/gen_archaeology_strings.py'


def test_every_curated_field_is_translated(loud):
    """Titles, fact lines and notes, dates, places, holdings, provenance,
    the chapter introductions and the glossary. A quotation stands in the
    source's English, with our translation beside it."""
    doc = loud
    assert doc['title'].isupper() and doc['subtitle'].isupper()
    assert doc['lead'].isupper() and doc['method'].isupper()
    chapter = doc['chapters'][0]
    assert chapter['title'].isupper() and chapter['intro'].isupper()
    assert chapter['dates'].isupper()
    entry = chapter['entries'][0]
    for field in ('title', 'short', 'place', 'site', 'date', 'holding',
                  'provenance', 'fact'):
        assert entry[field].isupper(), field
    assert all(n.isupper() for n in entry['notes'])
    assert entry['quotes']
    for q in entry['quotes']:
        assert not q['text'].isupper() and q['ours'].isupper()
    term = doc['terms'][0]
    assert term['term'].isupper() and term['definition'].isupper()
    assert doc['reading'][0]['note'].isupper()


def test_the_attribution_and_the_bibliography_are_left_as_printed(loud):
    """Two fields deliberately not marked. A photograph's licence asks us to
    carry its credit as given, and "Amihai Mazar, Archaeology of the Land of
    the Bible" is what a reader would type into a library catalogue —
    translating it would hide the book."""
    entry = loud['chapters'][0]['entries'][0]
    assert entry['credit'].endswith('Andrew West · CC0')
    assert not loud['reading'][0]['title'].isupper()


def test_only_our_words_in_a_credit_are_translated(loud):
    """`photo`, `cropped`, `cut out` and `public domain` are ours, not the
    photographer's. The name and licence beside them are what the attribution
    actually is, and stay exactly as printed."""
    with open(ab._DOC_FILE, 'rb') as fh:
        raw = tomllib.load(fh)
    shown = {e['title']: e['credit'] for c in loud['chapters']
             for e in c['entries']}
    ours = 0
    for entry in raw['entry']:
        printed = entry['credit']
        want = printed
        for words in ('photo ', ', cropped ·', ', cut out ·',
                      'public domain'):
            want = want.replace(words, words.upper())
        ours += want != printed
        assert shown[entry['title'].upper()] == want
    assert ours > 40


def test_an_empty_field_stays_empty():
    """`_('')` returns the catalogue's own PO header — the whole metadata
    block — so an optional field left blank would print it onto the page."""
    assert ab._t('') == ''
    assert ab._t('   ') == '   '


def test_the_verse_chip_is_localized_but_its_key_is_not(monkeypatch):
    """The chip's label is what the reader sees and the book is what drives
    the Bible pane, so only one of them may be translated. Written out in
    full, the chips read "Joshua 10:1" under a Russian UI."""
    monkeypatch.setattr(ab.i18n, 'book_label', lambda name: '<%s>' % name)
    monkeypatch.setattr(ab, '_doc', None)
    monkeypatch.setattr(ab, '_doc_lang', None)
    refs = [r for c in ab.document()['chapters']
            for e in c['entries'] for r in e['refs']]
    assert refs
    for ref in refs:
        assert ref['label'].startswith('<%s>' % ref['book'])
        assert not ref['book'].startswith('<')


def test_the_document_is_rebuilt_when_the_language_changes(monkeypatch):
    """The parse is cached, and every string in it has already been through
    `_()`. The header language picker rebuilds the window inside one run, so
    a document cached under the old language would outlive it."""
    monkeypatch.setattr(ab, '_doc', None)
    monkeypatch.setattr(ab, '_doc_lang', None)
    monkeypatch.setattr(ab.i18n, 'current_language', lambda: 'en')
    monkeypatch.setattr(ab, '_', str.upper)
    first = ab.document()['title']
    monkeypatch.setattr(ab.i18n, 'current_language', lambda: 'ru')
    monkeypatch.setattr(ab, '_', str.lower)
    assert ab.document()['title'] == first.lower()


def test_a_map_name_stays_on_the_map():
    """«Персидский залив» is half again the width of "Persian Gulf", and hung
    off the right edge."""
    from archaeology_charts import MapArea
    assert MapArea._inside(190, 80, 220) + 80 < 220
    assert MapArea._inside(-30, 80, 220) > 0
    assert MapArea._inside(60, 80, 220) == 60


def test_the_timeline_reads_a_date_the_translation_cannot_move():
    """The chronological axis places an artifact by finding an era token in
    its date, and the date a reader sees is prose in their own language:
    «XIV век до н. э.» carries no 'BC' and "siglo XIV a. C." carries none
    either, so a translated gallery would have drawn an empty timeline. The
    parse reads the curated English, which is kept beside the display string
    the way a verse chip keeps its book key.
    """
    from archaeology_charts import parse_year

    entries = [e for c in ab.document()['chapters'] for e in c['entries']]
    assert entries
    placed = [e for e in entries if parse_year(e['date_key']) is not None]
    # Not every date can be placed — "Roman era" names no year — but most can,
    # and the axis is worthless if that number goes to nothing.
    assert len(placed) > len(entries) * 0.8, (
        f'only {len(placed)} of {len(entries)} artifacts reach the timeline')


def test_the_displayed_date_is_translated_and_its_key_is_not(loud):
    """Two fields, one curated string: the reader gets the translation and
    the timeline gets the token it can parse."""
    entry = loud['chapters'][0]['entries'][0]
    assert entry['date'].isupper()
    assert not entry['date_key'].isupper()


def test_the_three_bands_a_photograph_can_be_in():
    """Load, hold, drop — and a gap between the last two.

    Without the gap a plate resting on the edge is decoded, dropped and
    decoded again as the reader nudges the scrollbar, which is worse than
    either answer on its own.
    """
    import archaeology_reader as ar
    page, top = 1000.0, 5000.0
    # In view.
    assert ar._band(5200, 5620, top, page) == (True, False)
    # Just past the load margin: not worth decoding, not yet worth dropping.
    assert ar._band(7100, 7520, top, page) == (False, False)
    # Far below, and far above.
    assert ar._band(9500, 9920, top, page) == (False, True)
    assert ar._band(100, 520, top, page) == (False, True)


def test_render_decodes_no_photographs():
    """A `set_filename` decodes its file there and then: 383ms and 126MB to
    open a pane showing two photographs of 56. Rendering must leave every one
    of them empty and let the viewport ask for what it needs."""
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: building real GTK widgets without one '
                    'segfaults rather than failing')
    Adw.init()
    import archaeology_reader as ar
    reader = ar.ArchaeologyReader()
    reader.render()
    plates = [st for _c, kind, st in reader._shells if kind == 'plate']
    assert len(plates) == 60
    assert all(st['pic'].get_paintable() is None for st in plates)
    assert all(pic.get_paintable() is None for pic, _path in reader._cards)
    # The paths are still there to load from, and they exist on disk.
    assert all(os.path.exists(st['path']) for st in plates)
    assert len(reader._cards) == 11
    assert all(os.path.exists(path) for _pic, path in reader._cards)


def test_a_plate_speaks_in_its_sources_words():
    """Every verse says what kind of link it is; every quotation has its
    citation, given once after the last of those from one text; and what is
    in our words stays short."""
    for e in (e for c in ab.document()['chapters'] for e in c['entries']):
        assert 0 < len(e['fact']) <= 160, e['image']
        assert all(r['kind'] in ab.KIND_NAMES for r in e['refs']), e['image']
        assert all(q['text'] for q in e['quotes']), e['image']
        if e['quotes']:
            assert e['quotes'][-1]['cite'], e['image']
        cites = [q['cite'] for q in e['quotes'] if q['cite']]
        assert len(cites) == len(set(cites)), e['image']
        assert all(len(n) <= 120 for n in e['notes'])


def test_every_verse_the_gallery_links_has_its_text():
    import archaeology_bridge as ab
    for c in ab.document()['chapters']:
        for e in c['entries']:
            for r in e['refs']:
                assert r['text'], (e['image'], r['label'])


def test_a_link_to_the_apocrypha_brings_what_those_books_are():
    """Article VI (1571) and An Orthodox Creed's Article 37 (1679), quoted."""
    import archaeology_bridge as ab
    d = ab.document()
    assert len(d['apocrypha']) == 2
    flagged = [r for c in d['chapters'] for e in c['entries'] for r in e['refs']
               if r['apocrypha']]
    assert {r['book'] for r in flagged} == {'1 Maccabees', '2 Maccabees'}


def test_the_bible_mark_has_every_object_of_its_verse():
    assert [e['title'] for e in ab.artifacts('2 Kings', 3, 4)] == ['The Mesha Stele']
    assert ab.artifacts('Genesis', 1, 1) == []
    # A verse three gates and a mound bear on: the mark lists them.
    images = [e['image'] for e in ab.artifacts('1 Kings', 9, 15)]
    assert {'hazor.jpg', 'gezer_gate.jpg', 'megiddo.jpg'} <= set(images)
    assert len(images) == len(set(images))


def test_the_marks_follow_the_language(monkeypatch):
    monkeypatch.setattr(ab, '_doc', None)
    monkeypatch.setattr(ab, '_doc_lang', None)
    monkeypatch.setattr(ab.i18n, 'current_language', lambda: 'en')
    monkeypatch.setattr(ab, '_', str.upper)
    assert ab.artifacts('2 Kings', 3, 4)[0]['title'] == 'THE MESHA STELE'
    assert 4 in ab.verses_with_artifacts('2 Kings', 3)
    monkeypatch.setattr(ab.i18n, 'current_language', lambda: 'ru')
    monkeypatch.setattr(ab, '_', str.lower)
    assert ab.artifacts('2 Kings', 3, 4)[0]['title'] == 'the mesha stele'


def test_the_object_for_a_chapter():
    """Where the page opens beside a Bible: the verse's own object, else the
    first the chapter has, else none."""
    assert ab.artifact_for('2 Kings', 18, 13) == ab.artifacts('2 Kings', 18, 13)[0]['image']
    assert ab.artifact_for('2 Kings', 3) == 'mesha.jpg'
    assert ab.artifact_for('Obadiah', 1) == ''


def test_navigation_clears_hiding_search_and_teardown_cancels_sources():
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    Adw.init()
    import archaeology_reader as ar
    reader = ar.ArchaeologyReader()
    reader.render()
    reader.apply_font_size(16)
    assert reader._provider_display is not None

    # Filter to a single artifact so another artifact is hidden.
    reader._search.set_text('mesha')
    reader._on_search(reader._search)
    target_img = ab.document()['chapters'][0]['entries'][0]['image']
    assert not reader._entry_anchors[target_img].get_visible()
    reader.scroll_to_entry(target_img)
    assert reader._search.get_text() == ''
    assert reader._entry_anchors[target_img].get_visible()
    assert reader._scroll_timer != 0

    # Teardown cancels timers/idles and detaches the display CSS provider.
    reader._on_unrealize()
    assert reader._scroll_timer == 0
    assert reader._pump_idle == 0
    assert reader._load_source == 0
    assert reader._provider_display is None
    assert reader._text_menu.get_parent() is None


def _reader():
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    Adw.init()
    import archaeology_reader as ar
    return ar.ArchaeologyReader()


def _walk(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from _walk(child)
        child = child.get_next_sibling()


def _texts(widget):
    from gi.repository import Gtk
    return [w.get_text() for w in _walk(widget) if isinstance(w, Gtk.Label)]


def _all_entries():
    return [e for c in ab.document()['chapters'] for e in c['entries']]


def test_every_object_is_named_beside_the_map():
    """The pins alone could not be reached by the keyboard, and nine objects
    with no one find-place were not on the map at all."""
    _reader()
    from archaeology_charts import PlacesMap, places
    entries, opened = _all_entries(), []
    here = next(e for e in entries if e['image'] == 'mesha.jpg')
    chart = PlacesMap(entries, here, opened.append)
    said = _texts(chart.dialog.get_child())
    from page_markup import curl_quotes
    assert not [e['title'] for e in entries if curl_quotes(e['title']) not in said]
    on_map = [e for site in places(entries)[0] for e in site.entries]
    assert len(on_map) == 51


def test_every_object_is_on_the_timeline_or_listed_under_it():
    _reader()
    from archaeology_charts import Timeline
    from page_markup import curl_quotes
    entries = _all_entries()
    line = Timeline(ab.document()['chapters'], entries[0], lambda _image: None)
    said = ' '.join(_texts(line.dialog.get_child()))
    missing = [e['short'] for e in entries if curl_quotes(e['short']) not in said
               and curl_quotes(e['title']) not in said]
    assert not missing


def test_a_search_with_no_result_says_so_and_clears():
    reader = _reader()
    reader.render()
    assert not reader._none.get_visible()
    reader._search.set_text('zzz')
    reader._on_search(reader._search)
    assert reader._none.get_visible()
    from gi.repository import Gtk
    clear = next(w for w in _walk(reader._none) if isinstance(w, Gtk.Button))
    clear.emit('clicked')
    reader._on_search(reader._search)
    assert reader._search.get_text() == '' and not reader._none.get_visible()
    reader._on_unrealize()


def test_the_verses_are_the_reading_bibles(monkeypatch):
    """They were the KJV's whatever Bible was open. A verse the Bible beside
    the page lacks comes from the KJV, and the plate says which is which."""
    from gi.repository import Gtk
    import archaeology_reader as ar
    module = ['MyBible']
    monkeypatch.setattr(ar, 'reading_module', lambda _pane: module[0])
    monkeypatch.setattr(ar.family_read, 'verse_text', lambda mod, key: (
        '' if 'Maccabees' in key[0] else f'{mod} {key[0]} {key[1]}:{key[2]}'))
    monkeypatch.setattr(ar.module_labels, 'display_name', lambda mod: f'<{mod}>')
    reader = _reader()
    reader.render()

    def plate(image):
        widget = reader._entry_anchors[image]
        reader._materialize_widget(widget, anchor=False)
        return _texts(widget)

    mesha = plate('mesha.jpg')
    assert 'MyBible 2 Kings 3:4' in mesha and '<MyBible>' in mesha
    assert '<KJV>' not in mesha
    coin = plate('hyrcanus_coin.png')
    assert '<KJV>' in coin and '<MyBible>' not in coin

    module[0] = 'Other'
    reader.render()
    assert 'Other 2 Kings 3:4' in plate('mesha.jpg')

    # A plate just flashed, or whose words were right-clicked, stays built
    # when it is far off; it kept the old Bible's verses with it.
    mesha = reader._entry_anchors['mesha.jpg']
    reader._flash_widget = mesha
    reader._menu_target = next(w for w in _walk(mesha) if isinstance(w, Gtk.Label))
    module[0] = 'KJV'
    reader.render()
    assert 'KJV 2 Kings 3:4' in plate('mesha.jpg')
    # And the King James is named under a verse of its Apocrypha.
    assert '<KJV>' in plate('hyrcanus_coin.png')
    reader._on_unrealize()


def test_a_translated_quotation_keeps_the_english_and_owns_the_translation(monkeypatch):
    import archaeology_reader as ar
    reader = _reader()
    monkeypatch.setattr(ar, '_', lambda s: s)
    quote = {'text': 'I am Darius', 'ours': '«Yo soy Darío».', 'cite': 'Behistun'}
    said = _texts(reader._quotations([quote]))
    assert said == ['“I am Darius”', '«Yo soy Darío».',
                    'Behistun. Our translation from the English.']
    said = _texts(reader._quotations([{**quote, 'ours': ''}]))
    assert said == ['“I am Darius”', 'Behistun']


@pytest.mark.parametrize('ratio, width, beside', [
    (0.5, 680, True), (1.0, 680, True), (1.5, 680, False), (0.5, 400, False)])
def test_a_tall_photograph_stands_beside_its_words(ratio, width, beside):
    from archaeology_layout import PhotoLayout
    w, h, by = PhotoLayout(ratio, 1000).size(width)
    assert by is beside and w <= width and abs(w / h - ratio) < 0.01


def test_a_photograph_is_not_drawn_larger_than_it_is():
    from archaeology_layout import PhotoLayout
    assert PhotoLayout(3.0, 400).size(680)[0] == 400


#: One spelling for each name, whichever string it stands in.
OTHER_SPELLINGS = {
    'es': ('Abdi-Hepa', 'Khorsabad', 'Nabonido', 'Cafarnaúm'),
    'ru': ('Синаххериб', 'Гезер', 'Эфес', 'Гелиодор', 'Силуан'),
}


@pytest.mark.parametrize('lang', OTHER_SPELLINGS)
def test_a_name_has_one_spelling_in_the_gallery(lang):
    import ast
    import re
    with open(os.path.join(ROOT, 'po', f'{lang}.po'), encoding='utf-8') as f:
        blocks = [b for b in f.read().split('\n\n') if 'archaeology_' in b]
    said = [''.join(ast.literal_eval(line) for line in
                    re.findall(r'"(?:[^"\\]|\\.)*"', b.partition('\nmsgstr')[2]))
            for b in blocks]
    assert len(said) > 500
    assert not [s for s in said for name in OTHER_SPELLINGS[lang] if name in s]


def test_plate_shell_virtualization_eviction_search_and_anchor():
    """Only plates near the viewport exist as live widgets; off-screen plates
    collapse to height-preserving shells and re-materialize cleanly on scroll,
    search, or jump without shifting the visible plate."""
    import time
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk, GLib
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    Adw.init()
    import archaeology_reader as ar

    win = Adw.Window()
    win.set_default_size(900, 800)
    reader = ar.ArchaeologyReader()
    reader.render()
    # Only the top two plates are materialized up front; the rest are shells.
    assert sum(1 for _c, _k, st in reader._shells if st['built']) == 2
    win.set_content(reader.widget)
    win.present()

    ctx = GLib.MainContext.default()
    fc = win.get_frame_clock()
    frames = [0]
    if fc is not None:
        fc.connect('after-paint', lambda _fc: frames.__setitem__(0, frames[0] + 1))

    def wait_frame(timeout_s=1.5):
        start = frames[0]
        deadline = time.monotonic() + timeout_s
        while frames[0] == start and time.monotonic() < deadline:
            ctx.iteration(True)
        t_end = time.monotonic() + 0.04
        while time.monotonic() < t_end:
            while ctx.pending():
                ctx.iteration(False)
            time.sleep(0.004)

    wait_frame()
    adj = reader._scroller.get_vadjustment()
    upper = adj.get_upper()
    page = adj.get_page_size()
    assert page > 0 and upper > page * 10

    # Jump to bottom: top plate evicts; jump back to top: re-materializes cleanly.
    adj.set_value(upper - page)
    wait_frame()
    assert not reader._shells[0][2]['built']
    adj.set_value(0)
    wait_frame()
    assert reader._shells[0][2]['built']

    # Search materializes visible hits; clearing search does not build all 58 shells.
    reader._search.set_text('mesha')
    reader._on_search(reader._search)
    wait_frame()
    vis_hits = [st for c, k, st in reader._shells if k == 'plate' and c.get_visible()]
    assert vis_hits and all(st['built'] for st in vis_hits)

    reader._search.set_text('')
    reader._on_search(reader._search)
    wait_frame()
    assert sum(1 for _c, _k, st in reader._shells if st['built']) <= 8

    # Above-viewport materialization and eviction preserve the visible plate's y.
    # Pick p28 (well above p35 and outside the preload band) so the background
    # idle pump doesn't materialize it before we measure sy_before.
    p35, _k35, s35 = reader._shells[35]
    p28, _k28, s28 = reader._shells[28]
    reader._materialize(p35, 'plate', s35, anchor=False)
    wait_frame()
    ok, b35 = p35.compute_bounds(reader._page)
    assert ok
    adj.set_value(b35.get_y())
    wait_frame()
    reader._evict(p28, 'plate', s28)
    p28.set_size_request(-1, 500)
    wait_frame()
    assert not s28['built']
    ok, b35_before = p35.compute_bounds(reader._page)
    assert ok
    sy_before = b35_before.get_y() - adj.get_value()

    reader._materialize(p28, 'plate', s28, anchor=True)
    wait_frame()
    ok, b35_after = p35.compute_bounds(reader._page)
    assert ok
    sy_after = b35_after.get_y() - adj.get_value()
    assert abs(sy_after - sy_before) <= 2.0

    reader._evict(p28, 'plate', s28)
    wait_frame()
    ok, b35_ev = p35.compute_bounds(reader._page)
    assert ok
    sy_ev = b35_ev.get_y() - adj.get_value()
    assert abs(sy_ev - sy_after) <= 2.0

    reader._on_unrealize()
    assert reader._decode_pool is None
    assert reader._tex_cache_bytes == 0
    win.close()



def test_every_jump_lands_on_its_plate():
    """A plate is an estimated height until it is built, so building the ones
    around a jump's target used to push it away: 51 of 56 plates landed wrong,
    by half a page and more, and nothing here looked where a jump ends."""
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk, GLib, Gtk
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    Adw.init()
    import archaeology_reader as ar

    reader = ar.ArchaeologyReader()
    reader.render()
    root, ctx = reader.widget, GLib.MainContext.default()

    def frame():
        # Laid out by hand: the test display draws one frame a second.
        root.measure(Gtk.Orientation.HORIZONTAL, -1)
        root.measure(Gtk.Orientation.VERTICAL, 900)
        root.allocate(900, 800, -1, None)
        for _ in range(50):
            if not ctx.iteration(False):
                break

    def landed(widget, gap):
        frame()
        while reader._hold is not None and reader._hold_step():
            frame()
        frame()
        adj = reader._scroller.get_vadjustment()
        ok, b = widget.compute_bounds(reader._page)
        assert ok
        want = min(b.get_y() - gap, adj.get_upper() - adj.get_page_size())
        return abs(adj.get_value() - want) <= 1

    frame()
    wrong = []
    images = list(reader._entry_anchors)
    # Far apart, so each target's neighbours are estimates when it is asked for.
    for n in range(len(images)):
        image = images[n * 17 % len(images)]
        reader.scroll_to_entry(image)
        reader._do_scroll()                 # its 40 ms wait, taken as read
        if not landed(reader._entry_anchors[image], 16):
            wrong.append(image)
    for cid in reversed(list(reader._chapter_anchors)):
        reader._jump(cid)
        gap = 0 if cid.startswith('_') else -ar._ERA_LEAD
        if not landed(reader._chapter_anchors[cid], gap):
            wrong.append(cid)
    reader._on_unrealize()
    assert not wrong


def test_names_on_the_timeline_do_not_touch():
    """Four gates of one century fall on one spot: each name that would touch
    another goes a lane lower, and one with room stays in the first."""
    _reader()
    from gi.repository import Gtk
    from archaeology_layout import LaneLayout
    box, lanes = Gtk.Box(), LaneLayout([-950, -950, -950, 50])
    for name in ('Gate of Gezer', 'Gate of Megiddo', 'Calendar', 'Coin'):
        box.append(Gtk.Label(label=name))
    placed = []
    lanes.arrange(box, 960, lambda _w, *spot: placed.append(spot))
    assert [round(y / placed[0][3]) for _x, y, _w, _h in placed] == [0, 1, 2, 0]
    assert all(0 <= x and x + w <= 960 for x, _y, w, _h in placed)


def test_the_page_reopens_where_the_reader_left_it(monkeypatch):
    """It always opened at its front page, sixty objects from the last one."""
    import archaeology_reader as ar
    monkeypatch.setattr(ar.settings, 'get', lambda _key: 'shebna.jpg')
    went = []
    monkeypatch.setattr(ar.ArchaeologyReader, 'scroll_to_entry',
                        lambda _self, image, flash=True: went.append((image, flash)))
    reader = _reader()
    reader.render()
    assert went == [('shebna.jpg', False)]
    reader._on_unrealize()


def test_the_page_opens_at_the_object_of_the_chapter_beside_it(monkeypatch):
    import archaeology_reader as ar
    monkeypatch.setattr(ar.settings, 'get', lambda _key: 'shebna.jpg')
    monkeypatch.setattr(ar, 'reading_module', lambda _pane: 'KJV')
    went = []
    monkeypatch.setattr(ar.ArchaeologyReader, 'scroll_to_entry',
                        lambda _self, image, flash=True: went.append(image))
    reader = _reader()
    bible = SimpleNamespace(book='2 Kings', chapter=3, get_visible=lambda: True,
                            _is_verse_navigable=lambda: True,
                            current_verse=lambda: None)
    pane = SimpleNamespace(attach_dict_to_label=lambda _label: None)
    pane.get_root = lambda: SimpleNamespace(pane1=bible, pane2=pane)
    reader._pane = pane
    reader.render()
    assert went == ['mesha.jpg']
    # Turned to again beside a chapter with no object: it stays put.
    bible.book, bible.chapter = 'Obadiah', 1
    reader.start_here()
    assert went == ['mesha.jpg']
    bible.book, bible.chapter = '2 Kings', 18
    reader.start_here()
    assert went[-1] == ab.artifact_for('2 Kings', 18)
    reader._on_unrealize()


def test_a_page_not_laid_out_yet_keeps_the_place(monkeypatch):
    """It took the page for its front, and forgot where the reader was."""
    import archaeology_reader as ar
    kept = {'stone_place': 'shebna.jpg'}
    monkeypatch.setattr(ar.settings, 'get', kept.get)
    monkeypatch.setattr(ar.settings, 'put', kept.__setitem__)
    reader = _reader()
    reader.render()
    reader._run_pump_idle()
    assert kept['stone_place'] == 'shebna.jpg'
    reader._on_unrealize()


def test_the_place_a_jump_reaches_is_kept(monkeypatch):
    """Only a scroll after it was."""
    reader = _reader()
    reader.render()
    pumped = []
    monkeypatch.setattr(reader, '_schedule_pump', lambda: pumped.append(True))
    reader._hold = (reader._entry_anchors['mesha.jpg'], 16)
    reader._hold_frames = reader._HOLD_MAX
    assert not reader._hold_step()
    assert reader._hold is None and pumped
    reader._on_unrealize()
