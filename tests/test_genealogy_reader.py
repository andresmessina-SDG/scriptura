"""The genealogy reader's widget: that it paints, and in which language.

`genealogy_layout` is pure geometry and is tested without GTK next door in
test_genealogy.py. This file covers the half that file cannot: the Cairo
drawing path, the Pango measurement the charts are laid out against, and the
hit list a click resolves through. Nothing here is ever shown — the widgets
are built, drawn onto an image surface and walked, never presented.

A display is still needed to build them: `Gtk.DrawingArea()` is a GTK widget,
and constructing one without a display SEGFAULTS the interpreter rather than
raising, which took the whole suite down in CI (where the test job is
deliberately headless) the first time this branch was pushed.
"""
import struct

import cairo
import pytest
from gi.repository import Adw, GLib, Gdk, Gtk

# init_check() opens the default display if there is one; it is not the test,
# because it returns True with no display at all (GUIDANCE §4). What actually
# answers the question is whether a display object exists afterwards.
Gtk.init_check()
if Gdk.Display.get_default() is None:
    pytest.skip('needs a display: building real GTK widgets without one '
                'segfaults rather than failing',
                allow_module_level=True)

import genealogy_bridge as gb
import genealogy_layout as gl
import genealogy_paint as gp
import genealogy_reader as gr
import settings
from i18n import _
from page_markup import curl_quotes

WIDTH = 820


def _area(chart_id, heard=None):
    """A chart on its own. `heard` collects what it asks the reader for."""
    def on(kind):
        return lambda *a: heard.append((kind, *a)) if heard is not None \
            else None
    return gr.ChartArea(chart_id, on('verse'), on('person'), on('chart'),
                        on('focus'))


def _draw(chart_id):
    """One chart painted onto an image surface. Returns (area, surface)."""
    area = _area(chart_id)
    area._layout_width = float(WIDTH)
    area._refresh()
    height = max(1, int(area._plate.height))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, height)
    area._draw(None, cairo.Context(surface), WIDTH, height)
    return area, surface


@pytest.mark.parametrize('chart_id', [c['id'] for c in gb.charts()])
def test_every_chart_paints(chart_id):
    """A chart that raises mid-paint leaves a half-drawn widget and no error
    anywhere a reader can see. Every declared chart goes through the real
    Cairo path here, which is the only thing that exercises the
    rounded-rect helper and the hatch and dash roles at all."""
    area, surface = _draw(chart_id)
    assert area._plate is not None
    assert surface.get_height() > 40, chart_id


@pytest.mark.parametrize('chart_id', [c['id'] for c in gb.charts()])
def test_paint_puts_ink_on_the_surface(chart_id):
    """The guard on the guard: a paint that silently drew nothing would pass
    the test above. Counts distinct pixel values, so a surface holding only
    the background fails."""
    _area, surface = _draw(chart_id)
    data = bytes(surface.get_data())
    assert len(set(data[i:i + 4] for i in range(0, len(data), 4))) > 4, chart_id


# ── the book ───────────────────────────────────────────────────────────────

def _book():
    """The reader, rendered. Offscreen: nothing here needs a window."""
    reader = gr.GenealogyReader()
    reader.ensure_built()
    return reader


@pytest.fixture(autouse=True)
def _own_settings(tmp_path, monkeypatch):
    """The reader remembers its page; not in the user's own settings."""
    monkeypatch.setattr(settings, '_FILE', str(tmp_path / 'settings.json'))
    monkeypatch.setattr(settings, '_cache', None, raising=False)


def test_the_book_opens_with_the_map_and_has_a_page_for_each_family():
    """The first page is the whole line, and every branch on it opens."""
    reader = _book()
    assert reader._pages == [c['id'] for c in gb.charts() if c['page']]
    assert gb.chart(reader._pages[0])['structure'] == 'map'
    for cid in reader._pages:
        assert reader._stack.get_child_by_name(cid) is not None
    area = reader._areas[0]
    area._lay_out(900.0)
    doors = [h for h in area._plate.hits if h.kind == 'chart']
    for hit in doors:
        reader._show(0)
        area._open(hit)
        assert reader._pages[reader._at] == gb.host_of(hit.payload)
    assert {gb.host_of(h.payload) for h in doors} >= {
        'gen5', 'nations', 'terah', 'house_jacob', 'levi', 'david', 'matthew',
        'luke', 'witnesses'}


def test_the_foot_turns_the_page_and_stops_at_the_ends():
    """A book does not wrap: the first page has no previous and the last has
    no next, and the arrows say so rather than doing nothing when pressed."""
    reader = _book()
    last = len(reader._pages) - 1
    assert reader._at == 0
    assert not reader._prev.get_sensitive() and reader._next.get_sensitive()
    reader.turn(1)
    assert reader._at == 1
    assert reader._prev.get_sensitive()
    reader.turn(-1)
    assert reader._at == 0
    reader.turn(-1)                      # off the front: stays put
    assert reader._at == 0
    reader._show(last)
    assert not reader._next.get_sensitive()
    reader.turn(1)
    assert reader._at == last


def test_the_foot_says_which_page_this_is():
    reader = _book()
    reader._show(0)
    assert reader._foot_title.get_label() == '', \
        'a book prints no running head on its title page'
    assert '1' in reader._foot_count.get_label()
    reader._show(1)
    assert reader._foot_title.get_label() == curl_quotes(
        _(gb.chart(reader._pages[1])['title']))
    assert '2' in reader._foot_count.get_label()
    assert str(len(reader._pages)) in reader._foot_count.get_label()


def test_the_contents_lists_every_page_but_the_title_page():
    """A book's contents does not list itself, and it numbers the pages of
    the book — page 2 is the second page, not the second chart."""
    reader = _book()
    assert len(reader._toc_rows) == len(reader._pages) - 1
    reader._pick(3)
    assert reader._at == 3
    assert 'gen-toc-current' in reader._toc_rows[2].get_css_classes()
    assert 'gen-toc-current' not in reader._toc_rows[0].get_css_classes()


def test_a_name_carries_the_reader_to_the_chart_that_draws_it():
    """The cross-chart hop is the one navigation a printed plate cannot do,
    and paging must not have cost it."""
    reader = _book()
    reader.open_chart('luke')
    assert reader._pages[reader._at] == 'luke'
    assert reader._stack.get_visible_child_name() == 'luke'


def test_the_lineage_hop_works_on_a_book_nobody_has_opened_yet():
    """The marker beside a verse loads this module into the other pane and
    asks for a chart in the same breath. A reader with no pages yet has
    nothing to turn to, and the link would look dead."""
    reader = gr.GenealogyReader()          # deliberately not built
    reader.open_chart('matthew')
    assert reader._pages[reader._at] == 'matthew'


def test_a_companion_chart_opens_the_page_it_is_drawn_on():
    """Genesis 5's field of lives has no page of its own — it is drawn under
    the list it belongs to, and asking for it must not fall through."""
    reader = _book()
    reader._show(0)
    reader.open_chart('gen5_lives')
    assert reader._pages[reader._at] == 'gen5'


def test_every_page_keeps_its_own_scroll():
    """Turning away and back returns the reader to the line they left; a
    single shared adjustment would put them at the top of a chart they were
    halfway down."""
    reader = _book()
    assert len({id(sw) for sw in reader._scrolls}) == len(reader._pages)


def test_everything_the_app_calls_on_the_reader_exists():
    """A tripwire, and it exists because renaming one method broke a feature
    nothing tested.

    The lineage marker beside a Bible verse opens the other pane on the chart
    that draws those people, and window.py reaches the reader by name to do
    it. When the paged rewrite turned `scroll_to` into `open_chart` that call
    kept compiling and died at the click — which no test and no import check
    would ever have said."""
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    wanted = set()
    for name in ('window.py', 'pane.py', 'pane_content.py'):
        tree = ast.parse((root / name).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Attribute)
                    and node.value.attr == '_genealogy'):
                wanted.add(node.attr)
    assert wanted, 'nothing was found to check — the scan stopped working'
    missing = [a for a in sorted(wanted)
               if not hasattr(gr.GenealogyReader, a)]
    assert not missing, f'the app calls {missing} on a reader that has none'


def test_pango_and_the_estimate_are_different_measures():
    """The widget measures with Pango and the SVG plates with a per-character
    estimate. A `measure` that quietly fell back to the estimate would make
    every offscreen check here meaningless."""
    text = 'Mahalaleel begat Jared'
    assert gp.measure(text, gl.LEAD) != gl.estimate(text, gl.LEAD)


def test_a_name_on_the_chart_is_clickable_where_it_is_drawn():
    """Hit regions are computed in the layout and consumed here, so a chart
    can look right and be dead to the pointer. Takes a person hit off the
    plate and asks the widget what is at its centre."""
    area, _surface = _draw('gen5')
    people = [h for h in area._plate.hits if h.kind == 'person']
    assert people, 'the spine drew no clickable name'
    hit = people[0]
    got = area._hit((hit.x + hit.w / 2) * area._scale,
                    (hit.y + hit.h / 2) * area._scale)
    assert got is not None and got.payload == hit.payload


def test_the_septuagint_button_redraws_the_lives_by_its_numbers():
    area, _surface = _draw('gen5_lives')
    before = area._plate.alt
    area._open(next(h for h in area._plate.hits
                    if h.kind == 'tradition' and h.payload == 'lxx'))
    assert area._plate.alt != before and 'Septuagint' in area._plate.alt


def test_a_redraw_keeps_the_keyboard_on_its_name():
    """Ctrl+plus, or the other text's button, sent it back to the start."""
    area = _area('gen5_lives')
    area._layout_width = float(WIDTH)
    area._refresh()
    seth = next(h for h in area._plate.hits if h.payload == 'seth')
    area._land(seth)
    area.set_reading_size(20)
    assert (area._focus.kind, area._focus.payload) == ('person', 'seth')
    other = next(h for h in area._plate.hits if h.payload == 'lxx')
    area._land(other)
    area._open(other)
    assert area._focus in area._plate.hits and area._focus.payload == 'lxx'


def test_a_place_is_measured_on_the_page_not_the_screen():
    """The scroller's child is GTK's viewport. Measured from that, a page
    already scrolled sent the arrows and the jumps off the screen."""
    reader = _book()
    for scroll in reader._scrolls:
        assert isinstance(reader._paper(scroll), Adw.Clamp)
        assert not scroll.get_child().get_scroll_to_focus()


def test_the_keyboard_walks_every_name_and_opens_one():
    """The charts answered a pointer and nothing else."""
    heard = []
    area = _area('matthew', heard)
    area._lay_out(900.0)
    none = Gdk.ModifierType(0)
    area._land(area._plate.hits[0])
    column = []
    while area._on_key(None, Gdk.KEY_Down, 0, none):
        if area._focus.kind == 'person':
            column.append(area._focus.payload)
        assert len(column) < 60, 'Down went round in a circle'
    first = [e['child'] for e in gb.chain('abraham', 'david', 'Matthew')]
    assert [p for p in column if p in first] == first
    before = area._focus
    assert area._on_key(None, Gdk.KEY_Right, 0, none)
    assert area._focus.x > before.x
    area._land(next(h for h in area._plate.hits if h.payload == 'david'))
    assert area._on_key(None, Gdk.KEY_Return, 0, none)
    kind, _area_, hit = heard[-1]
    assert (kind, hit.payload) == ('person', 'david')


def _said(widget):
    out = []
    while widget is not None:
        if isinstance(widget, Gtk.Label):
            out.append(widget.get_text().replace('\u00a0', ' '))
        out += _said(widget.get_first_child())
        widget = widget.get_next_sibling()
    return out


def test_the_card_says_who_and_where_it_is_written():
    reader = _book()
    area = next(a for a in reader._areas if a._cid == 'matthew')
    area._lay_out(900.0)
    hit = next(h for h in area._plate.hits if h.payload == 'jesus')
    card = '\n'.join(_said(reader._card_body(
        area, hit, gb.fragment('jesus', 'Matthew', 1))))
    assert 'Mother  Mary  Matthew 1:16' in card
    assert 'Son, as was supposed, of  Joseph  Luke 3:23' in card


def test_the_book_opens_beside_the_chapter_being_read():
    """Else where the reader left it."""
    class _Bible:
        book, chapter = 'Genesis', 10

        def get_visible(self):
            return True

        def _is_verse_navigable(self):
            return True

    class _Root:
        pane1 = _Bible()

    class _Pane:
        _font_size = 0

        def get_root(self):
            return _Root

    reader = gr.GenealogyReader(_Pane())
    reader.ensure_built()
    assert reader._pages[reader._at] == 'nations'
    _Bible.book, _Bible.chapter = 'John', 3
    reader.open_chart('ruth')
    reader.start_here()
    assert reader._pages[reader._at] == 'ruth'
    again = gr.GenealogyReader(_Pane())
    again.ensure_built()
    assert again._pages[again._at] == 'ruth'


def test_a_page_prints_one_chart_to_a_sheet():
    reader = _book()
    reader.open_chart('david')
    c = gb.chart('david')
    assert reader.can_print()
    assert reader.build_print().get_property('n-pages') == 1 + len(c['with_'])


@pytest.mark.parametrize('chart_id', [c['id'] for c in gb.charts()])
def test_every_chart_fits_its_sheet(chart_id):
    """Ink inside the margins of an A4 page, and none beyond the drawing."""
    w, h = 523, 770
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 40, h + 40)
    cr = cairo.Context(surface)
    cr.translate(20, 20)
    gp.paint_sheet(cr, chart_id, '', w, h)
    data, stride = bytes(surface.get_data()), surface.get_stride()
    assert any(data)
    for y in range(h + 40):
        row = data[y * stride:y * stride + (w + 40) * 4]
        edge = row[:14 * 4] + row[-14 * 4:]
        assert not any(edge), (chart_id, 'ink in the margin', y)
        assert 14 <= y < h + 26 or not any(row), (chart_id, y)


def test_the_chart_is_labelled_for_a_screen_reader():
    """The plate's `alt` is the whole chart in words, and the widget has to
    actually hand it to the accessibility tree — a drawing area exposes
    nothing on its own."""
    area, _surface = _draw('matthew')
    assert area._plate.alt.count('\n') > 10


def _png_ihdr(path):
    with open(path, 'rb') as f:
        head = f.read(24)
    assert head[:8] == b'\x89PNG\r\n\x1a\n'
    return struct.unpack('>II', head[16:24])


def test_the_widget_and_the_plate_agree_on_height(tmp_path):
    """Same geometry, two backends: what the widget sets as its content
    height is what the SVG plate would be. They share `genealogy_layout`
    precisely so a printed plate and the chart on screen cannot drift."""
    import genealogy_svg as gsvg

    area, surface = _draw('ruth')
    out = tmp_path / 'ruth.png'
    surface.write_to_png(str(out))
    _w, h = _png_ihdr(str(out))
    svg = gsvg.render(gl.build('ruth', gp.measure, float(WIDTH)))
    assert 'height="%d"' % round(area._plate.height) in svg
    assert abs(h - round(area._plate.height)) <= 1


def test_the_reading_size_scales_the_chart():
    """`apply_font_size` stored the size and never used it, so a pane set to
    23pt drew large prose around 13pt charts. The scale is a paint transform,
    not a font swap, so row pitch and chips grow with the type."""
    area, _surface = _draw('gen5')
    natural = area._plate.height
    area.set_reading_size(23)
    assert area._scale > 1.0
    assert area.get_content_height() > natural


def test_a_resize_lays_the_chart_out_on_the_next_frame():
    """Not inside the allocation, which is where it used to happen.

    A chart's height is a function of its width, so laying out sets the
    content height — and doing that mid-allocation asks the parent to resize
    during the pass that is resizing it. A ScrolledWindow absorbs that request
    instead of passing it on, and with one chart to a page the page kept the
    height it had while the chart was empty: the chart was clipped to nothing.
    """
    area = _area('gen5')
    area._on_resize(None, 800, 0)
    assert area._plate is None, 'the chart laid itself out inside the allocation'
    assert area._pending
    ctx = GLib.MainContext.default()
    for _tick in range(64):        # never `_`: it shadows gettext
        if not ctx.pending():
            break
        ctx.iteration(False)
    assert area._plate is not None
    assert area.get_content_height() > 0


def test_a_paint_never_shows_the_previous_width_s_chart():
    """The plate is measured against the width it was CUT for.

    A resize sets the width the widget was handed a frame before the new
    plate exists, so a paint that compares itself to that number draws the
    previous step's chart inside the current step's pane — for every frame of
    a window drag. And once the paint has laid the new width out, the idle
    behind it must not build the same thing again."""
    area = _area('gen5')
    area._lay_out(800.0)
    stale = area._plate
    area._on_resize(None, 700, 0)
    assert area._plate is stale, 'the allocation laid out on the spot'
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 700, 40)
    area._draw(None, cairo.Context(surface), 700, 40)
    assert area._plate is not stale, 'painted a plate cut for another width'
    assert area._laid_at == 700
    fresh = area._plate
    ctx = GLib.MainContext.default()
    for _tick in range(64):               # never `_`: it shadows gettext
        if not ctx.pending():
            break
        ctx.iteration(False)
    assert area._plate is fresh, 'the idle built the same width twice'


def test_a_chart_that_refuses_a_narrow_pane_is_painted_down():
    """A family tree draws up only as far as its names allow. A pane narrower
    than that gets the plate the chart needs, painted down, never a squeezed
    one with a name on top of another."""
    area = _area('david')
    # Wide enough that the readability floor below does not bind, narrow
    # enough that the chart still refuses it.
    area._lay_out(700.0)
    assert area._plate.width > 700.0, 'the chart accepted a width it cannot draw'
    assert area._scale == pytest.approx(700.0 / area._plate.width)


def test_a_chart_stops_shrinking_before_it_stops_being_readable():
    """Painting down is right up to a point: then the chart stops at the
    floor and scrolls sideways."""
    area = _area('david')
    area._lay_out(420.0)
    smallest = min(p.face.size for p in area._plate.prims
                   if p.kind in ('text', 'chip') and p.text.strip())
    assert smallest * area._scale >= gr.ChartArea.MIN_TYPE_PX - 0.01
    # And what will not fit asks for the room it needs, so the scroller
    # beside it can offer it rather than clipping the chart.
    assert area.get_content_width() > 420


def test_a_chart_narrower_than_its_pane_keeps_its_size():
    area = _area('gen11')
    area._lay_out(700.0)
    assert area._plate.width <= 700.0
    assert area._scale == pytest.approx(1.0)
    assert area.get_content_height() == int(area._plate.height)


def test_a_chart_painted_down_is_still_clickable_where_it_is_drawn():
    """The scale is undone on the way in whichever direction it went."""
    area = _area('david')
    area._lay_out(620.0)
    assert area._scale < 1.0
    hit = [h for h in area._plate.hits if h.kind == 'verse'][0]
    got = area._hit((hit.x + hit.w / 2) * area._scale,
                    (hit.y + hit.h / 2) * area._scale)
    assert got is not None and got.payload == hit.payload


def test_a_scaled_chart_is_still_clickable_where_it_is_drawn():
    """The guard on the guard: hit regions are plate-space and the pointer is
    widget-space, so a scale that is not undone moves every target away from
    the name it belongs to."""
    area, _surface = _draw('gen5')
    area.set_reading_size(23)
    s = area._scale
    assert s > 1.0
    hit = [h for h in area._plate.hits if h.kind == 'person'][0]
    got = area._hit((hit.x + hit.w / 2) * s,
                    (hit.y + hit.h / 2) * s)
    assert got is not None and got.payload == hit.payload


def test_measurements_are_cached_across_rebuilds():
    """A resize rebuilds the chart, and measuring is most of the cost: an
    uncached rebuild is a visible hitch in a window drag."""
    area = _area('luke')
    area._lay_out(800.0)
    first = len(gp._widths)
    assert first > 10
    area._lay_out(801.0)
    assert len(gp._widths) == first, 'the cache is not being reused'


def test_a_scrolling_chart_does_not_chase_its_own_allocation():
    """The flicker his narrow pane showed, made into a check.

    A widget inside a horizontally scrolling viewport is allocated its
    CONTENT width, not the width the reader can see. Asking its own
    allocation how much room it had answered it with the room it had just
    requested, and the three states chased each other several times a
    second: allocated 420 it asked for 600, allocated 600 it asked for 700,
    allocated 700 it fitted and asked for nothing, and was squeezed back to
    420. The scrollbar could not be grabbed.
    """
    area = _area('david')
    area.set_viewport_width(420)
    first = (area._scale, area.get_content_width())
    assert first[1] > 420, 'a chart at the floor must ask for its own width'
    # Feed the allocation back the way GTK does. Nothing may move.
    for _round in range(6):
        area._on_resize(None, max(420, area.get_content_width()), 0)
        if area._pending:
            GLib.source_remove(area._pending)
            area._pending = 0
            area._refresh_idle()
        assert (area._scale, area.get_content_width()) == first


def test_the_viewport_not_the_allocation_decides_the_scale():
    """The narrow half of the same rule: what the reader can see is what the
    chart is fitted to, whatever width the widget has been handed."""
    area = _area('gen5')
    area.set_viewport_width(900)
    wide = area._scale
    area._lay_out(2000.0)          # an allocation far past the viewport
    assert area._scale == wide


def test_a_verse_chip_and_a_name_actually_reach_the_bible_pane():
    """The whole feature was wired to a callback that does not exist.

    The pane offers `_on_word_study_navigate`; `_on_word_study_nav` is the
    WINDOW's method of that name, and that is what this file asked the pane
    for. `getattr(pane, name, None)` returned None every time and the click
    was dropped in silence, so every verse chip and every name on every chart
    had been dead since the feature was built. Nothing caught it because
    nothing followed a click past the widget.

    So this drives one of each all the way to the other pane, and checks the
    name against the real `BiblePane` rather than against a stand-in that
    would happily answer to a misspelling.
    """
    import pane as pane_mod
    assert ('_on_word_study_navigate'
            in pane_mod.BiblePane.__init__.__code__.co_names)

    class Recording:
        def __init__(self):
            self.went = []

        def _on_word_study_navigate(self, book, chapter, verse):
            self.went.append((book, chapter, verse))

    pane = Recording()
    reader = gr.GenealogyReader(pane)
    reader.ensure_built()
    area = [a for a in reader._areas if a._cid == 'gen11'][0]
    area._lay_out(700.0)

    chip = next(h for h in area._plate.hits if h.kind == 'verse')
    book, chapter, verse = chip.payload.split('|')
    area._on_verse(book, int(chapter), int(verse))
    assert pane.went == [(book, int(chapter), int(verse))]

    # God, on Luke's chart, has no family to show: the verse, then.
    luke = next(a for a in reader._areas if a._cid == 'luke')
    luke._lay_out(700.0)
    luke._open(next(h for h in luke._plate.hits if h.payload == 'god'))
    assert pane.went[-1] == ('Luke', 3, 38)


def test_the_book_opens_at_the_pane_s_reading_size():
    """A reader at 23pt met a book set at the paint default and, the first
    time they pressed Ctrl+plus, watched every chart jump twelve points at
    once. The pane pushes `apply_font_size` only when the size CHANGES, so a
    book that does not take the size at build time has the wrong one until
    something else moves — the archaeology and catena readers both read it
    off the pane at the end of their build, and this one did not."""
    class _Pane:
        _font_size = 23

    reader = gr.GenealogyReader(_Pane())
    reader.ensure_built()
    assert reader._font_pt == 23
    assert reader._areas, 'no charts were built, so this proves nothing'
    assert {a._reading_pt for a in reader._areas} == {23}


def test_large_text_scales_the_whole_chart(monkeypatch):
    """GNOME's Large Text raises the font resolution. Measured and painted
    at that resolution, the type grew inside rows that stayed put: Leah's
    name ran into her note and the note into the verse chip. Type now keeps
    its planned size and the text scaling joins the chart's one scale."""
    plain = _area('house_jacob')
    width = gp.measure('Leah', gl.NAME)
    scale = plain._reading_scale()
    monkeypatch.setattr(gr.gtk_utils, 'text_scale', lambda _w: 1.3)
    large = _area('house_jacob')
    assert gp.measure('Leah', gl.NAME) == width
    assert abs(large._reading_scale() - 1.3 * scale) < 1e-9


def test_a_new_height_is_asked_for_again_after_the_frame(monkeypatch):
    """A height set inside an allocation or a paint goes unheard. With
    animations off no page-turn slide allocated again, and every chart in
    the book stayed 0px tall: the pages showed their prose and no chart."""
    area = _area('gen5')
    asked = []
    monkeypatch.setattr(area, 'queue_resize', lambda: asked.append(1))
    area._lay_out(800.0)
    assert area.get_content_height() > 0
    ctx = GLib.MainContext.default()
    for _tick in range(64):
        if not ctx.pending():
            break
        ctx.iteration(False)
    assert asked
