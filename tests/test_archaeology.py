"""Guards for the Scripture in Stone gallery.

The gallery is curated in TOML, which xgettext cannot read, so every word of
it — 342 strings, four fifths of them the captions that carry the argument —
reached the reader in English whatever language the app was running in. A
Russian reader opened «Писание в камне» on a page headed "Scripture in
Stone". `tools/gen_archaeology_strings.py` mirrors the strings where the
extractor can see them; these check the two halves stay agreed, and that the
three fields deliberately left in the original stay that way.
"""

import importlib.util
import os
import tomllib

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
    the chapter introductions and the glossary — the whole page a reader
    looks at, but for the quotations, which stand in the sources' English."""
    doc = loud
    assert doc['title'].isupper() and doc['subtitle'].isupper()
    assert doc['body'].isupper()
    chapter = doc['chapters'][0]
    assert chapter['title'].isupper() and chapter['intro'].isupper()
    entry = chapter['entries'][0]
    for field in ('title', 'place', 'date', 'holding', 'provenance', 'fact'):
        assert entry[field].isupper(), field
    assert all(n.isupper() for n in entry['notes'])
    assert entry['quotes'] and not any(q['text'].isupper() for q in entry['quotes'])
    term = doc['terms'][0]
    assert term['term'].isupper() and term['definition'].isupper()
    assert doc['reading'][0]['note'].isupper()


def test_the_attribution_and_the_bibliography_are_left_as_printed(loud):
    """Two fields deliberately not marked. A photograph's licence asks us to
    carry its credit as given, and "Amihai Mazar, Archaeology of the Land of
    the Bible" is what a reader would type into a library catalogue —
    translating it would hide the book."""
    entry = loud['chapters'][0]['entries'][0]
    assert entry['credit'].endswith('Osama S. M. Amin \u00b7 CC BY-SA 4.0')
    assert not loud['reading'][0]['title'].isupper()


def test_only_the_word_that_introduces_a_credit_is_translated(loud):
    """`photo` is ours, not the photographer's, and it was the last English
    word on 47 of the 56 translated cards. The name and licence beside it are
    what the attribution actually is, and stay exactly as printed."""
    with open(ab._DOC_FILE, 'rb') as fh:
        raw = tomllib.load(fh)
    shown = {e['title']: e['credit'] for c in loud['chapters']
             for e in c['entries']}
    prefixed = 0
    for entry in raw['entry']:
        printed = entry['credit']
        rendered = shown[entry['title'].upper()]
        if printed.startswith('photo '):
            prefixed += 1
            assert rendered == 'PHOTO ' + printed[len('photo '):]
        else:
            assert rendered == printed
    assert prefixed == 47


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


def test_a_map_label_stays_on_the_plate():
    """The find-spot map anchors its orientation labels geographically, and
    the words are not geographic: «Персидский залив» is half again the width
    of "Persian Gulf" and hung off the right edge of the plate. Drawn onto a
    surface and read back as pixels, because what is wrong here is ink
    outside the map, not a number in the layout.
    """
    cairo = pytest.importorskip('cairo')
    import archaeology_reader as ar

    W, H = 220, 40
    right = W - 6
    for bounds in (None, (6, right)):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        cr = cairo.Context(surface)
        ar.ArchaeologyReader._stroked_text(
            cr, W - 10, 24, 'Персидский залив', 13, align='center',
            bounds=bounds)
        surface.flush()
        data = surface.get_data()
        stride = surface.get_stride()
        inked = [x for y in range(H) for x in range(W)
                 if data[y * stride + x * 4 + 3]]
        assert inked, 'nothing was drawn'
        if bounds is None:
            # The guard is worth having only if the unclamped call really does
            # run off the edge.
            assert max(inked) >= right
        else:
            assert max(inked) < right, 'a label ran past the edge of the map'
            assert min(inked) >= 0


def test_the_timeline_reads_a_date_the_translation_cannot_move():
    """The chronological axis places an artifact by finding an era token in
    its date, and the date a reader sees is prose in their own language:
    «XIV век до н. э.» carries no 'BC' and "siglo XIV a. C." carries none
    either, so a translated gallery would have drawn an empty timeline. The
    parse reads the curated English, which is kept beside the display string
    the way a verse chip keeps its book key.
    """
    import archaeology_reader as ar

    entries = [e for c in ab.document()['chapters'] for e in c['entries']]
    assert entries
    placed = [e for e in entries if ar.ArchaeologyReader._parse_year(
        e['date_key']) is not None]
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
    """56 plates are built up front — a Box does not virtualise — and each
    `set_filename` decodes its file there and then: 383ms and 126MB to open a
    pane showing two of them. Rendering must leave every one of them empty
    and let the viewport ask for what it needs."""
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
    assert len(reader._lazy) == 56
    assert not [pic for _plate, pic, _path in reader._lazy
                if pic.get_paintable() is not None]
    # The paths are still there to load from, and they exist on disk.
    assert all(os.path.exists(path) for _plate, _pic, path in reader._lazy)


def test_a_rewritten_plate_speaks_in_its_sources_words():
    """A plate with a `fact` line: every verse says what kind of link it is
    and carries its KJV text (tools/stone/build_stone.py writes them and
    checks every quotation against its source); every quotation has its
    citation; and what is in our words stays short."""
    import archaeology_bridge as ab
    rewritten = [e for c in ab.document()['chapters'] for e in c['entries']
                 if e['fact']]
    assert len(rewritten) >= 5
    for e in rewritten:
        assert not e['caption'], e['image']
        assert len(e['fact']) <= 160
        for r in e['refs']:
            assert r['kind'] in ab.KIND_NAMES, (e['image'], r['label'])
            assert r['text'], (e['image'], r['label'])
        for q in e['quotes']:
            assert q['text'] and q['cite'], e['image']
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


def test_the_bible_mark_names_the_artifact():
    import archaeology_bridge as ab
    assert ab.artifact_title('2 Kings', 3, 4) == 'The Mesha Stele'
    assert ab.artifact_title('Genesis', 1, 1) == ''


def test_artifact_title_and_verses_follow_language_switch(monkeypatch):
    monkeypatch.setattr(ab, '_doc', None)
    monkeypatch.setattr(ab, '_doc_lang', None)
    monkeypatch.setattr(ab.i18n, 'current_language', lambda: 'en')
    monkeypatch.setattr(ab, '_', str.upper)
    assert ab.artifact_title('2 Kings', 3, 4) == 'THE MESHA STELE'
    assert 4 in ab.verses_with_artifacts('2 Kings', 3)
    monkeypatch.setattr(ab.i18n, 'current_language', lambda: 'ru')
    monkeypatch.setattr(ab, '_', str.lower)
    assert ab.artifact_title('2 Kings', 3, 4) == 'the mesha stele'


def test_shared_verse_anchor_matches_artifact_title():
    """When multiple plates attest the same verse (e.g. 1 Kings 9:15), the
    Bible pane tooltip and the plate jump target must agree on the first one."""
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    Adw.init()
    import archaeology_reader as ar
    reader = ar.ArchaeologyReader()
    reader.render()
    # 1 Kings 9:15 is attested by Tel Hazor, Gezer, and Megiddo.
    first_entry = ab._index()[('1 Kings', 9, 15)]
    assert reader._verse_anchors[('1 Kings', 9, 15)] is reader._entry_anchors[first_entry['image']]
    # 2 Kings 18:13 is attested by Lachish Reliefs and Taylor Prism.
    first_18 = ab._index()[('2 Kings', 18, 13)]
    assert reader._verse_anchors[('2 Kings', 18, 13)] is reader._entry_anchors[first_18['image']]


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


def test_map_and_timeline_cache_base_and_release_on_close():
    cairo = pytest.importorskip('cairo')
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    Adw.init()
    import archaeology_reader as ar
    reader = ar.ArchaeologyReader()
    pts = [e for c in ab.document()['chapters'] for e in c['entries']
           if e.get('lat') is not None and e.get('lon') is not None]
    reader._map_points = reader._jitter(pts)
    reader._map_here = pts[0]
    reader._map_src = reader._load_map_surface(ab.map_path())
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 500)
    cr = cairo.Context(surf)
    reader._draw_map(None, cr, 800, 500, None)
    base1 = reader._map_base_surf
    assert base1 is not None and reader._map_here_pos is not None
    reader._draw_map(None, cr, 800, 500, None)
    assert reader._map_base_surf is base1
    reader._on_map_closed(None)
    assert reader._map_src is None and reader._map_base_surf is None
    assert reader._map_screen == []

    items = sorted(
        [(reader._parse_year(e['date_key']), e)
         for c in ab.document()['chapters'] for e in c['entries']
         if reader._parse_year(e['date_key']) is not None
         and -1450 <= reader._parse_year(e['date_key']) <= 150],
        key=lambda t: t[0])
    reader._tl_points = items
    reader._draw_timeline(None, cr, 800, 500, None)
    tl_base = reader._tl_base_surf
    assert tl_base is not None and len(reader._tl_screen) == len(items)
    reader._draw_timeline(None, cr, 800, 500, None)
    assert reader._tl_base_surf is tl_base
    reader._on_tl_closed(None)
    assert reader._tl_base_surf is None and reader._tl_points == []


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
        if not landed(reader._entry_anchors[image], 8):
            wrong.append(image)
    for cid in reversed(list(reader._chapter_anchors)):
        reader._jump(cid)
        if not landed(reader._chapter_anchors[cid], 0):
            wrong.append(cid)
    reader._on_unrealize()
    assert not wrong
