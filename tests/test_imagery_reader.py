"""The heading on a place card."""
import pytest

import imagery_reader


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: the card labels are real Gtk.Labels')


def _heading(ancient, modern):
    place = {'ancient_name': ancient, 'modern_name': modern}
    return imagery_reader._place_labels(place)[0].get_label()


def test_modern_name_follows_the_bible_name(display):
    assert _heading('Sychar', 'Askar') == 'Sychar · today Askar'


def test_a_name_unchanged_today_is_said_once(display):
    assert _heading('Hauran', 'Hauran') == 'Hauran'
    # OpenBible's numeric suffix is not a different name.
    assert _heading('Samaria 2', 'Samaria') == 'Samaria'
    assert _heading('Самария', 'Самария') == 'Самария'


def test_other_traditions_expander_builds_lazily(display):
    from gi.repository import Adw, Gtk
    Adw.init()
    reader = imagery_reader.ImageryReader()
    items = [
        {'kind': 'illustration', 'tradition': 'engraving', 'title': 'Main',
         'caption': None, 'passage_label': 'Gen 1:1', 'path': None,
         'source': 's', 'source_url': None, 'license': 'PD',
         'attribution': 'A', 'artist': 'Art', 'year': 1866,
         'book': 'Genesis', 'chapter': 1, 'verse': 1},
        {'kind': 'painting', 'tradition': 'old_master', 'title': 'Oil',
         'caption': None, 'passage_label': 'Gen 1:1', 'path': None,
         'source': 's', 'source_url': None, 'license': 'PD',
         'attribution': 'A', 'artist': 'Art', 'year': 1600,
         'book': 'Genesis', 'chapter': 1, 'verse': 1},
    ]
    reader._build_art(items)
    # Second child of _art_box is the collapsed Gtk.Expander; its inner box
    # is deferred until expanded.
    first = reader._art_box.get_first_child()
    exp = first.get_next_sibling()
    assert isinstance(exp, Gtk.Expander)
    assert exp.get_child() is None
    exp.set_expanded(True)
    assert exp.get_child() is not None


def test_render_for_rebuilds_after_pack_reset(display, monkeypatch):
    from gi.repository import Adw
    Adw.init()
    import imagery_bridge
    calls = []
    monkeypatch.setattr(imagery_bridge, 'art_for',
                        lambda b, c, v: calls.append((b, c, v)) or [])
    monkeypatch.setattr(imagery_bridge, 'maps_for', lambda b, c, v: [])
    monkeypatch.setattr(imagery_bridge, 'places_for', lambda b, c, v: [])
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
    assert viewer._tex is None and viewer._svg is None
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
