"""The Scripture in Art pane: its pages, its words and its enlarged view."""
import pytest

import imagery_reader


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: the card labels are real Gtk.Labels')


def _names(ancient, modern):
    place = {'ancient_name': ancient, 'modern_name': modern}
    return [w.get_label() for w in imagery_reader._place_labels(place)]


def test_modern_name_follows_the_bible_name(display):
    assert _names('Sychar', 'Askar') == ['Sychar', 'Today Askar']


def test_a_name_unchanged_today_is_said_once(display):
    assert _names('Hauran', 'Hauran') == ['Hauran']
    # OpenBible's numeric suffix is not a different name.
    assert _names('Samaria 2', 'Samaria') == ['Samaria']
    assert _names('Самария', 'Самария') == ['Самария']


def _item(title, tradition='engraving', path=None, **more):
    return {'kind': 'illustration', 'tradition': tradition, 'title': title,
            'caption': None, 'passage_label': None, 'path': path,
            'source': 's', 'source_url': 'https://example.org/', 'license': 'PD',
            'attribution': 'A Book (1866)', 'artist': None, 'year': 1866,
            'book': 'John', 'chapter': 3, 'verse': 1, 'until': 3_000_001} | more


def _place(name, licence='CC BY 2.0', path=None):
    return {'place_id': name, 'ancient_name': name, 'modern_name': name,
            'confidence': 90, 'path': path, 'caption': 'Ruins', 'credit': 'Deensel',
            'license': licence, 'source_url': f'https://example.org/{name}'}


def _labels(widget):
    from gi.repository import Gtk
    out = [widget.get_label()] if isinstance(widget, Gtk.Label) else []
    child = widget.get_first_child()
    while child is not None:
        out += _labels(child)
        child = child.get_next_sibling()
    return out


@pytest.fixture
def pages(display, monkeypatch):
    """A reader over a small made-up pack: verse → (art, maps, places, *photos)."""
    from gi.repository import Adw
    Adw.init()
    import imagery_bridge
    pack = {}
    monkeypatch.setattr(imagery_bridge, 'art_for',
                        lambda b, c, v: pack.get(v, ([], [], []))[0])
    monkeypatch.setattr(imagery_bridge, 'maps_for',
                        lambda b, c, v: pack.get(v, ([], [], []))[1])
    monkeypatch.setattr(imagery_bridge, 'places_for',
                        lambda b, c, v: pack.get(v, ([], [], []))[2])
    monkeypatch.setattr(imagery_bridge, 'photos_for',
                        lambda b, c, v: list(pack.get(v, ())[3:]))
    monkeypatch.setattr(imagery_bridge, 'catalog', lambda: [
        it for art, *_rest in pack.values() for it in art])
    return imagery_reader.ImageryReader(), pack


def test_the_other_kinds_are_small_and_in_view(pages):
    reader, pack = pages
    pack[1] = ([_item('Main'), _item('Oil', 'old_master', artist='Rembrandt'),
                _item('Icon', 'byzantine_icon')], [], [])
    reader.render_for('John', 3, 1)
    said = _labels(reader._art_box)
    assert said[:3] == ['Main', 'A Book (1866)', 'More pictures (2)']
    assert said[3:6] == ['Paintings', 'Oil', 'Rembrandt']
    assert said[6:8] == ['Icons', 'Icon']


def test_the_chosen_tab_holds(pages):
    """Where stays chosen past a verse that names no place."""
    reader, pack = pages
    both = ([_item('Main')], [], [_place('Aenon')])
    pack.update({1: both, 2: ([_item('Second')], [], []), 3: both})
    reader.render_for('John', 3, 1)
    assert reader._stack.get_visible_child_name() == 'art'
    reader._stack.set_visible_child_name('where')
    reader.render_for('John', 3, 2)
    assert reader._stack.get_visible_child_name() == 'art'
    assert not reader._switcher.get_visible()
    reader.render_for('John', 3, 3)
    assert reader._stack.get_visible_child_name() == 'where'


def test_a_verse_with_no_art_shows_its_chapters(pages):
    reader, pack = pages
    pack[1] = ([_item('Main')], [], [])
    reader.render_for('John', 3, 9)
    assert _labels(reader._art_box) == [
        'Pictures in this chapter', 'Main', 'John 3:1']
    reader.render_for('John', 7, 9)
    assert _labels(reader._art_box) == [
        'Nearest pictures', 'This chapter has none.', 'Main', 'John 3:1']


def test_the_same_pictures_are_not_drawn_again(pages):
    reader, pack = pages
    pack.update({1: ([_item('Main')], [], []), 2: ([_item('Main')], [], [])})
    reader.render_for('John', 3, 1)
    drawn = reader._art_box.get_first_child()
    reader.render_for('John', 3, 2)
    assert reader._art_box.get_first_child() is drawn
    assert reader._header.get_text() == 'John 3:2'


def test_places_come_before_maps_and_satellite_views_last(pages):
    reader, pack = pages
    atlas = _item('Atlas', 'cartography', kind='map')
    pack[1] = ([], [atlas], [_place('Far', 'Copernicus Sentinel'), _place('Near')])
    reader.render_for('John', 3, 1)
    said = _labels(reader._where_box)
    order = [said.index(x) for x in (
        'Places in this verse', 'Near', 'Far', 'Maps', 'Atlas')]
    assert order == sorted(order)


def test_places_with_one_photograph_share_one_plate(pages):
    reader, pack = pages
    sodom, gomorrah = _place('Sodom'), _place('Gomorrah 2')
    gomorrah |= {'source_url': sodom['source_url'], 'confidence': 24}
    pack[1] = ([], [], [sodom, gomorrah, _place('Zoar')])
    reader.render_for('John', 3, 1)
    said = _labels(reader._where_box)
    assert 'Sodom · Gomorrah' in said and 'Zoar' in said
    assert said.count('Ruins') == 2
    # The less certain of the two speaks for both.
    assert said.count('Traditional / uncertain identification') == 1


def test_a_picture_is_a_button_that_enlarges_it(pages, tmp_path, monkeypatch):
    from gi.repository import Gdk, GLib, Gtk
    path = str(tmp_path / 'a.png')
    Gdk.MemoryTexture.new(20, 10, Gdk.MemoryFormat.R8G8B8A8,
                          GLib.Bytes.new(bytes(800)), 80).save_to_png(path)
    reader, pack = pages
    pack[1] = ([_item('Main', path=path)], [], [_place('Aenon', path=path)])
    seen = []
    monkeypatch.setattr(reader, '_zoom', lambda views, at: seen.append(views[at]))
    reader.render_for('John', 3, 1)
    for box in (reader._art_box, reader._where_box):
        found = box
        while found is not None and not isinstance(found, Gtk.Button):
            found = (found.get_last_child()
                     if box is reader._where_box and found is box
                     else found.get_first_child())
        found.emit('clicked')
    assert seen[0]['link'] == 'https://example.org/'
    # The photographer and licence go with a place's photograph.
    assert 'Deensel · CC BY 2.0' in seen[1]['about']


@pytest.mark.parametrize('item, line', [
    (dict(title='The Red Heifer', artist='Jan Luyken', year=1705,
          attribution='Jan Luyken, The Red Heifer (1705) — Rijksmuseum, Amsterdam'),
     'Jan Luyken (1705) — Rijksmuseum, Amsterdam'),
    (dict(title='The High Priest', artist='Unknown artist', year=1874,
          attribution='The High Priest, The Jewish Tabernacle (1874)'),
     'The Jewish Tabernacle (1874)'),
    (dict(title='The Sacrifice of Isaac', artist='Caravaggio', year=1603,
          attribution='Uffizi, Florence'), 'Caravaggio, 1603 · Uffizi, Florence'),
    (dict(title='The Annunciation', artist=None, year=1150,
          attribution='Byzantine, 12th c.'), 'Byzantine, 12th c.'),
    (dict(title='A Map', artist=None, year=1882,
          attribution='Jesse L. Hurlbut, Bible Atlas (1882)'),
     'Jesse L. Hurlbut, Bible Atlas (1882)'),
    (dict(title='The Last Supper', artist='James Tissot', year=1894,
          attribution='James Tissot, The Life (Brooklyn Museum)'),
     'James Tissot, The Life (Brooklyn Museum) · 1894'),
])
def test_a_credit_says_each_thing_once(item, line):
    assert imagery_reader._credit_line(item) == line


def test_render_for_rebuilds_after_pack_reset(display, monkeypatch):
    from gi.repository import Adw
    Adw.init()
    import imagery_bridge
    calls = []
    monkeypatch.setattr(imagery_bridge, 'art_for',
                        lambda b, c, v: calls.append((b, c, v)) or [])
    monkeypatch.setattr(imagery_bridge, 'maps_for', lambda b, c, v: [])
    monkeypatch.setattr(imagery_bridge, 'places_for', lambda b, c, v: [])
    monkeypatch.setattr(imagery_bridge, 'photos_for', lambda b, c, v: [])
    monkeypatch.setattr(imagery_bridge, 'catalog', lambda: [])
    reader = imagery_reader.ImageryReader()
    reader.render_for('John', 3, 16)
    reader.render_for('John', 3, 16)
    assert len(calls) == 1
    imagery_bridge._reset()
    reader.render_for('John', 3, 16)
    assert len(calls) == 2


def test_zoom_viewer_centering_anchor_and_unrealize(display):
    from gi.repository import Adw, Gdk, GLib
    Adw.init()
    # 200x100 texture (2:1 panoramic map) in a 400x400 viewport at scale=2.5
    # gives dw=500 (>400, mx=0) and dh=250 (<400, my=75).
    data = GLib.Bytes.new(bytes(200 * 100 * 4))
    tex = Gdk.MemoryTexture.new(
        200, 100, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, data, 200 * 4)
    viewer = imagery_reader.ZoomViewer(tex)
    viewer._scale = 2.5
    viewer.get_width = lambda: 400
    viewer.get_height = lambda: 400
    fx, fy = viewer._content_fraction_at(200.0, 200.0)
    assert abs(fy - 0.5) < 1e-6
    assert abs(fx - 200.0 / 500.0) < 1e-6
    viewer._on_unrealize()
    viewer.let_go()
    assert viewer.texture is None and viewer._svg is None
    assert viewer._render_id == 0 and viewer._anchor_tick == 0


def test_the_wheel_zooms_where_the_pointer_is(display):
    """A letter under the pointer stays under it."""
    from gi.repository import Adw, Gdk, GLib
    Adw.init()
    data = GLib.Bytes.new(bytes(200 * 100 * 4))
    tex = Gdk.MemoryTexture.new(
        200, 100, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, data, 200 * 4)
    viewer = imagery_reader.ZoomViewer(tex)
    viewer.get_width = lambda: 400
    viewer.get_height = lambda: 400
    asked = []
    viewer._zoom_to = lambda scale, anchor: asked.append((scale, anchor))
    before = viewer._content_fraction_at(120.0, 210.0)
    eff = viewer._eff()
    viewer._zoom_at(viewer._STEP, 120.0, 210.0)
    assert asked == [(eff * viewer._STEP, (*before, 120.0, 210.0))]


def test_the_zoom_buttons_follow_the_picture(display):
    from gi.repository import Adw, Gdk, GLib
    Adw.init()
    data = GLib.Bytes.new(bytes(200 * 100 * 4))
    tex = Gdk.MemoryTexture.new(
        200, 100, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, data, 200 * 4)
    viewer = imagery_reader.ZoomViewer(tex)
    zoomed = [False]
    viewer.can_zoom_out = lambda: zoomed[0]
    viewer.can_zoom_in = lambda: True
    out, into, fit = imagery_reader.zoom_buttons(viewer)
    assert [b.get_sensitive() for b in (out, into, fit)] == [False, True, False]
    zoomed[0] = True
    viewer._changed_cb()
    assert [b.get_sensitive() for b in (out, into, fit)] == [True, True, True]


def test_contents_finds_by_book_kind_and_artist(display, monkeypatch):
    from gi.repository import Adw
    Adw.init()
    import imagery_bridge
    import imagery_browse
    items = [
        _item('One', artist='Jan Luyken'),
        _item('Two', artist='After Jan Luyken', book='Acts'),
        _item('Three', 'old_master', artist='Rembrandt', book='Acts'),
        _item('Atlas', 'modern_map', kind='map', book='Acts')]
    monkeypatch.setattr(imagery_bridge, 'catalog', lambda: items)
    page = imagery_browse.ContentsPage(lambda _it: None)
    assert page._artists == ['Jan Luyken', 'Rembrandt']

    def shown():
        return [page._store.get_item(i).item['title']
                for i in range(page._store.get_n_items())]

    page._artist_drop.set_selected(1)
    assert shown() == ['One', 'Two']
    page._book_drop.set_selected(page._books.index('Acts') + 1)
    assert shown() == ['Two']
    page._artist_drop.set_selected(0)
    page._kind_drop.set_selected(page._kinds.index('cartography') + 1)
    assert shown() == ['Atlas']
    page._artist_drop.set_selected(1)
    assert page._pages.get_visible_child_name() == 'none'


def test_a_map_of_absurd_size_is_drawn_at_a_sane_one(display, tmp_path):
    """The Assyrian Empire calls itself 46,995 pixels wide, and the page
    stopped for a minute to draw them all."""
    import imagery_browse
    if imagery_browse.Rsvg is None:
        pytest.skip('needs librsvg')
    path = str(tmp_path / 'm.svg')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('<svg xmlns="http://www.w3.org/2000/svg" width="46995" '
                'height="23500"><rect width="46995" height="23500"/></svg>')
    whole = imagery_browse.texture(path)
    assert (whole.get_width(), whole.get_height()) == (2000, 1000)
    small = imagery_browse._decode(path, 200)
    assert (small.get_width(), small.get_height()) == (200, 200)


def test_a_small_picture_is_fetched_when_it_is_seen(display, tmp_path):
    from gi.repository import Gdk, GLib, Gtk
    import imagery_browse
    path = str(tmp_path / 'a.png')
    Gdk.MemoryTexture.new(20, 40, Gdk.MemoryFormat.R8G8B8A8,
                          GLib.Bytes.new(bytes(3200)), 80).save_to_png(path)
    picture = imagery_browse.SmallPicture()
    picture.show_path(path)
    loop = GLib.MainContext.default()
    while loop.iteration(False):
        pass
    assert picture.get_paintable() is None
    assert picture not in imagery_browse._waiting     # nothing holds it
    window = Gtk.Window(child=picture)
    window.present()
    end = GLib.get_monotonic_time() + 5_000_000
    while picture.get_paintable() is None and GLib.get_monotonic_time() < end:
        loop.iteration(False)
    assert picture.get_paintable() is not None
    window.destroy()


def test_pressing_a_picture_shows_it(pages):
    """Not the Where tab chosen before, and on a locked pane too."""
    reader, pack = pages
    main = _item('Main')
    pack[1] = ([main], [], [_place('Aenon')])
    pack[5] = ([_item('Other', verse=5)], [], [_place('Salim')])
    reader.render_for('John', 3, 5)
    reader._stack.set_visible_child_name('where')
    reader._go(main)
    assert reader._header.get_text() == 'John 3:1'
    assert reader._stack.get_visible_child_name() == 'art'
    reader._go(_item('Atlas', 'cartography', kind='map', verse=5))
    assert reader._stack.get_visible_child_name() == 'where'


def test_an_unreadable_picture_does_not_stop_the_rest(display, monkeypatch):
    from gi.repository import GLib, Gtk
    import imagery_browse

    def broken(_path, _side):
        raise ValueError('no such shape')

    monkeypatch.setattr(imagery_browse, '_decode', broken)
    window = Gtk.Window(child=imagery_browse.SmallPicture())
    window.present()
    window.get_child().show_path('/nowhere/a.png')
    end = GLib.get_monotonic_time() + 5_000_000
    while (window.get_child().wants is not None
           and GLib.get_monotonic_time() < end):
        GLib.MainContext.default().iteration(False)
    assert window.get_child().wants is None
    assert imagery_browse._working == 0 and not imagery_browse._busy
    window.destroy()


def test_a_closed_picture_is_let_go(display):
    """A closed dialog's widgets stay; the picture, megabytes of it, must
    not."""
    from gi.repository import Gdk, GLib
    from imagery_reader import ZoomViewer
    viewer = ZoomViewer(Gdk.MemoryTexture.new(
        1, 1, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(b'abc'), 3))
    viewer._on_unrealize()      # a sheet: still open
    assert viewer._pic.get_paintable() is not None
    viewer.let_go()
    assert viewer._pic.get_paintable() is None and viewer.texture is None


def test_older_photographs_stand_between_the_places_and_the_maps(pages):
    reader, pack = pages
    old = _item('Hebron in 1900', 'photo', kind='photo',
                caption='Traditional site')
    pack[1] = ([], [_item('Atlas', 'cartography', kind='map')],
               [_place('Hebron')], old)
    reader.render_for('John', 3, 1)
    words = _labels(reader._where_box)
    heads = [w for w in words
             if w in ('Places in this verse', 'Older photographs', 'Maps')]
    assert heads == ['Places in this verse', 'Older photographs', 'Maps']
    at = words.index('Hebron in 1900')
    assert words[at + 1] == 'Traditional site'
    # Nothing but a photograph: the page still has a Where side.
    pack[2] = ([], [], [], old)
    reader.render_for('John', 3, 2)
    assert reader._stack.get_visible_child_name() == 'where'


def test_a_picture_drawn_small_has_no_waves(display):
    """Lines one pixel wide, drawn at a third of the size, are an even grey."""
    from gi.repository import Gdk, GLib, Gtk
    from imagery_browse import Smooth
    row = (b'\x00' * 3 + b'\xff' * 3) * 150
    whole = Gdk.MemoryTexture.new(300, 300, Gdk.MemoryFormat.R8G8B8,
                                  GLib.Bytes.new(row * 300), 900)
    picture = Smooth(whole, Gtk.Picture())
    assert (picture.get_intrinsic_width(), picture.get_intrinsic_height()) == (300, 300)
    picture.snapshot(Gtk.Snapshot(), 100, 100)
    assert picture._size == (100, 100)
    loader = Gdk.TextureDownloader.new(picture._small)
    data, _stride = loader.download_bytes()
    line = data.get_data()[4 * 10:4 * 90:4]
    assert max(line) - min(line) < 90
    # Another size waits until it rests, and then gets its own copy.
    picture.snapshot(Gtk.Snapshot(), 120, 120)
    assert picture._size == (100, 100)
    end = GLib.get_monotonic_time() + 2_000_000
    while not picture._rested and GLib.get_monotonic_time() < end:
        GLib.MainContext.default().iteration(False)
    picture.snapshot(Gtk.Snapshot(), 120, 120)
    assert picture._size == (120, 120)
    # At its own size it needs no copy.
    picture.snapshot(Gtk.Snapshot(), 300, 300)
    assert picture._size == (120, 120)
