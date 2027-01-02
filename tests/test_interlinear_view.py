"""The interlinear's Variants chip.

With the chip off the reading stream shows as before; with it on, the
words other editions add appear in place in ⟦ ⟧, and the words the
editions disagree about carry their apparatus lines. Built against a
database of real TAGNT rows (John 1:18, the θεός / υἱός substitution).
"""
import time

import pytest

import interlinear_data as idata
from tests.test_interlinear_data import ROW_SUBSTITUTION, ROW_SIMPLE

ROW_ARTICLE = (
    'Jhn.1.18#05=ko\tὁ (ho)\tthe\tG3588=T-NSM\tὁ=the/this/who\tTyn+TR+Byz'
    '\t\t\tel\tthe\t#05»07:G2316\tG3588_a\t\t\t\t\t')
ROW_COMMON = (
    'Jhn.1.18#06=NKO\tμονογενὴς (monogenēs)\tonly begotten\tG3439=A-NSM\t'
    'μονογενής=unique\tNA28+NA27+Tyn+SBL+WH+Treg+TR+Byz\t\t\tunigénito\t'
    'unique\t#06\tG3439\t\t\t\t\t')


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: builds real widgets')


@pytest.fixture
def greek_db(tmp_path, monkeypatch):
    raw = tmp_path / 'tagnt.txt'
    raw.write_text('\n'.join([ROW_SIMPLE, ROW_ARTICLE, ROW_COMMON,
                              ROW_SUBSTITUTION]) + '\n', encoding='utf-8')
    import urllib.request
    monkeypatch.setitem(idata._DB_FILES, idata.GREEK,
                        str(tmp_path / 'greek.sqlite'))
    monkeypatch.setitem(idata._MODULES[idata.GREEK], 'urls',
                        ['file://' + urllib.request.pathname2url(str(raw))])
    monkeypatch.setitem(idata._MODULES[idata.GREEK], 'min_words', 1)
    monkeypatch.setitem(idata._MODULES[idata.GREEK], 'books', [])
    monkeypatch.setattr(idata, '_migrated', set())
    idata.download_and_build(idata.GREEK)


def _pump_until(predicate, timeout_s=5.0):
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout_s
    while not predicate() and time.monotonic() < deadline:
        ctx.iteration(False)
        time.sleep(0.001)
    return predicate()


def _texts(box):
    child, out = box.get_first_child(), []
    while child is not None:
        out.append(child.get_label())
        child = child.get_next_sibling()
    return out


def test_the_variants_chip_shows_the_apparatus_in_place(display, greek_db,
                                                        monkeypatch):
    import settings
    monkeypatch.setattr(settings, 'get', lambda key: None)
    monkeypatch.setattr(settings, 'put', lambda key, value: None)
    from interlinear_view import InterlinearReader
    reader = InterlinearReader(pane=None)
    reader.render_for(idata.GREEK, 'John', 1, 18)
    assert _pump_until(lambda: len(reader._cells) == 3)

    by_word = {labels['_surface_full']: (cell, labels)
               for cell, labels in reader._cells}
    article, theos, common = by_word['ὁ'], by_word['θεὸς'], by_word['μονογενὴς']
    # Off by default: the added word is not in the flow, the tags are hidden.
    assert not article[0].get_visible()
    assert article[1]['surface'].get_label() == '⟦ὁ⟧'
    assert not theos[1]['variants'].get_visible()
    assert common[1]['variants'] is None
    assert theos[0].get_tooltip_text().startswith("υἱός (huios) 'son' occurs")

    reader._chip_btns['variants'].set_active(True)
    assert article[0].get_visible()
    assert theos[1]['variants'].get_visible()
    assert _texts(theos[1]['variants']) == ['− Tyn TR Byz',
                                            'Tyn TR Byz: υἱός “son”']
    assert _texts(article[1]['variants']) == ['Tyn TR Byz']
    assert article[0].get_tooltip_text() == \
        'In Tyn, TR and Byz; not in the Nestle-Aland text.'

    reader._chip_btns['variants'].set_active(False)
    assert not article[0].get_visible()
    assert not theos[1]['variants'].get_visible()


def test_an_older_interlinear_offers_an_update(display, monkeypatch):
    """A database from before the apparatus columns gets an Update button
    on its Module Manager row; a current one does not."""
    from gi.repository import Gtk
    from module_manager import ModuleManagerWindow
    monkeypatch.setattr(idata, 'is_installed', lambda _n: True)

    class Fake:
        _pack_row = ModuleManagerWindow._pack_row
        _update_button = ModuleManagerWindow._update_button
        _installed_mark = staticmethod(ModuleManagerWindow._installed_mark)
        _download_button = ModuleManagerWindow._download_button
        _add_actions = ModuleManagerWindow._add_actions
        _show_job = ModuleManagerWindow._show_job
        _details_on_press = ModuleManagerWindow._details_on_press
        _action_rows: dict = {}

        def _trash_button(self, _cb):
            return Gtk.Button()

        def _confirm_remove_generic(self, *_a):
            pass

        def _on_interlinear_download(self, *_a):
            pass

    def buttons(row):
        out = []
        for child in _walk(row):
            if isinstance(child, Gtk.Button) and child.get_label():
                out.append(child.get_label())
        return out

    monkeypatch.setattr(idata, 'needs_rebuild', lambda _n: True)
    assert 'Update' in buttons(ModuleManagerWindow._make_interlinear_row(Fake(), idata.GREEK))
    monkeypatch.setattr(idata, 'needs_rebuild', lambda _n: False)
    assert 'Update' not in buttons(ModuleManagerWindow._make_interlinear_row(Fake(), idata.GREEK))


def _walk(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


from tests.test_interlinear_data import HEB_ROW_QERE_REAL, HEB_ROW_PREFIXED


@pytest.fixture
def hebrew_db(tmp_path, monkeypatch):
    raw = tmp_path / 'tahot.txt'
    raw.write_text('\n'.join([HEB_ROW_PREFIXED, HEB_ROW_QERE_REAL]) + '\n',
                   encoding='utf-8')
    import urllib.request
    monkeypatch.setitem(idata._DB_FILES, idata.HEBREW,
                        str(tmp_path / 'hebrew.sqlite'))
    monkeypatch.setitem(idata._MODULES[idata.HEBREW], 'urls',
                        ['file://' + urllib.request.pathname2url(str(raw))])
    monkeypatch.setitem(idata._MODULES[idata.HEBREW], 'min_words', 1)
    monkeypatch.setitem(idata._MODULES[idata.HEBREW], 'books', [])
    monkeypatch.setattr(idata, '_migrated', set())
    idata.download_and_build(idata.HEBREW)


def test_the_ketiv_chip_shows_the_written_form_under_the_read_one(
        display, hebrew_db, monkeypatch):
    import settings
    monkeypatch.setattr(settings, 'get', lambda key: None)
    monkeypatch.setattr(settings, 'put', lambda key, value: None)
    from interlinear_view import InterlinearReader
    reader = InterlinearReader(pane=None)
    reader.render_for(idata.HEBREW, 'Joshua', 2, 13)
    assert _pump_until(lambda: len(reader._cells) == 1)
    # Hebrew shows the Ketiv chip, not the Greek Variants one.
    assert reader._chip_btns['ketiv'].get_visible()
    assert not reader._chip_btns['variants'].get_visible()
    cell, labels = reader._cells[0]
    assert labels['_surface_full'] == 'אַחְיוֹתַ֔י'
    assert not labels['variants'].get_visible()
    assert cell.get_tooltip_text().startswith('Written (Ketiv) אַחוֹתַי')
    reader._chip_btns['ketiv'].set_active(True)
    assert labels['variants'].get_visible()
    assert _texts(labels['variants']) == ['אַחוֹתַי', '“sister-my”']
    reader._chip_btns['ketiv'].set_active(False)
    assert not labels['variants'].get_visible()


def test_wordflow_caches_layout_and_unrealize_cleans_children(display):
    from gi.repository import Gtk
    from interlinear_flow import WordFlow
    from interlinear_view import InterlinearReader
    flow = WordFlow()
    lbls = [Gtk.Label(label=f'w{i}') for i in range(12)]
    for lbl in lbls:
        flow.append(lbl)
    flow.get_width = lambda: 200
    flow.do_measure(Gtk.Orientation.VERTICAL, 200)
    first_cache = flow._layout_cache
    assert first_cache is not None
    flow.do_size_allocate(200, 400, -1)
    assert flow._layout_cache is first_cache
    assert flow.line_top(lbls[0]) == 0
    assert flow._layout_cache is first_cache
    flow.set_rtl(True)
    assert flow._layout_cache is None
    flow.remove_all()
    assert flow.get_first_child() is None

    reader = InterlinearReader(pane=None)
    reader._append_verse_number(1)
    reader._scroll_to_verse(1)
    assert reader._scroll_timer is not None
    reader._on_unrealize()
    assert reader._scroll_timer is None
    assert reader._flow.get_first_child() is None


def test_a_new_size_drops_the_kept_cells_and_holds_the_verse(display,
                                                             monkeypatch):
    """The flow keeps each cell's size, so without this the words grew into
    one another; and the verse being read slid away."""
    from interlinear_view import InterlinearReader
    r = InterlinearReader()
    calls = []
    monkeypatch.setattr(r._flow, 'invalidate_sizes',
                        lambda: calls.append('sizes'))
    monkeypatch.setattr(r, '_top_verse', lambda: 16)
    monkeypatch.setattr(r, '_scroll_to_verse', calls.append)
    r.apply_font_size(12.5)      # built at this size: nothing to redo
    assert calls == []
    r.apply_font_size(20)
    assert calls == ['sizes', 16]
    r.apply_font_size(20)        # a change of paper, say
    assert calls == ['sizes', 16]


# ── The page and the reader's hands ──────────────────────────────────────────

def _word(verse, pos, surface='λόγος', **over):
    fields = dict(
        verse=verse, pos=pos, surface=surface, translit='', gloss='word',
        strongs='G3056', strongs_all='G3056', morph='N-NSM', lemma='',
        lemma_gloss='', in_stream=True, wtype='NKO', editions='', variant='',
        note='')
    return idata.Word(**{**fields, **over})


class _Pane:
    """What the page asks of its pane."""

    def __init__(self):
        self.pressed, self.chosen = [], []
        self._on_word_click = lambda _p, number: self.pressed.append(number)
        self._on_verse_select = lambda _p, verse: self.chosen.append(verse)


@pytest.fixture
def page(display, monkeypatch):
    import settings
    monkeypatch.setattr(settings, 'get', lambda key: None)
    monkeypatch.setattr(settings, 'put', lambda key, value: None)
    from interlinear_view import InterlinearReader

    def show(words, module=idata.GREEK, book='John', chapter=1, verse=None):
        monkeypatch.setattr(idata, 'load_chapter_full', lambda *_a: words)
        reader = InterlinearReader(pane=_Pane())
        reader.render_for(module, book, chapter, verse)
        assert _pump_until(lambda: len(reader._cells) == len(words)
                           and (bool(words) or reader._empty.get_visible()))
        return reader
    return show


def test_a_verse_number_stays_with_its_verse_at_any_width(page):
    reader = page([_word(v, p) for v in range(1, 9) for p in range(1, 4)])
    flow = reader._flow
    for width in range(60, 700, 20):
        placed, _total, tops = flow._break_lines(width)
        order = [p[0] for p in placed]
        for anchor in reader._verse_anchors.values():
            after = order[order.index(anchor) + 1]
            assert tops[anchor] == tops[after], width


def test_the_words_of_a_line_share_a_baseline(page):
    words = [_word(1, 1), _word(1, 2, editions='TR+Byz', variant=(
        'υἱός (T=huios) son - G5207=N-NSM in: Tyn+TR+Byz')), _word(1, 3)]
    reader = page(words)
    reader._chip_btns['variants'].set_active(True)
    placed, _total, _tops = reader._flow._break_lines(2000)
    heights = {h for _c, _x, _y, _w, h, _t in placed[1:]}
    assert len(heights) > 1                     # one word is taller
    assert len({y for _c, _x, y, _w, _h, _t in placed[1:]}) == 1


def test_a_psalms_title_has_its_own_line(page):
    reader = page([_word(0, 1), _word(0, 2), _word(1, 1), _word(2, 1)],
                  idata.HEBREW, 'Psalms', 51)
    tops = reader._flow._break_lines(4000)[2]
    first, second = (reader._verse_anchors[v] for v in (1, 2))
    assert tops[reader._cells[0][0]] < tops[first] == tops[second]


def test_a_verse_only_other_editions_have_says_so(page):
    reader = page([_word(36, 1), _word(37, 1, in_stream=False, wtype='K',
                                       editions='TR+Byz'), _word(38, 1)],
                  book='Acts', chapter=8)
    note, = reader._absent
    assert note.get_visible()
    note.emit('clicked')
    assert reader._cells[1][0].get_visible() and not note.get_visible()


def test_a_word_written_and_not_read_waits_for_its_chip(page):
    reader = page([_word(12, 1, surface='', gloss='[ ]', strongs='',
                         strongs_all='', wtype='Q(K)',
                         variant='K= \'im (אִם) "if" (H0518B=HTc)')],
                  idata.HEBREW, 'Ruth', 3)
    cell = reader._cells[0][0]
    assert not cell.get_visible()
    reader._chip_btns['ketiv'].set_active(True)
    assert cell.get_visible()


def test_a_press_on_a_number_chooses_the_verse(page):
    reader = page([_word(1, 1), _word(2, 1)])
    reader._on_verse_pressed(reader._verse_anchors[2])
    assert reader._pane.chosen == [2]
    assert reader._verse_anchors[2].has_css_class('selected')
    reader.select_verse(1)
    assert not reader._verse_anchors[2].has_css_class('selected')


def test_a_word_with_no_number_opens_its_menu_and_no_entry(page, monkeypatch):
    reader = page([_word(1, 1), _word(1, 2, strongs='', strongs_all='')])
    shown = []
    monkeypatch.setattr(reader, '_show_word_menu', shown.append)
    with_number, without = (c for c, _labels in reader._cells)
    reader._on_word_pressed(without)
    assert shown == [without] and reader._pane.pressed == []
    reader._on_word_pressed(with_number)
    assert reader._pane.pressed == ['G3056']
    assert with_number.has_css_class('interlinear-cell-open')


def test_one_word_at_a_time_takes_the_tab_key(page):
    from gi.repository import Gtk
    reader = page([_word(1, 1), _word(1, 2, in_stream=False, wtype='K'),
                   _word(1, 3)])

    def stops():
        return [s for s in reader._stops if s.get_focusable()]
    assert stops() == [reader._verse_anchors[1]]
    reader._step(1)
    assert stops() == [reader._cells[0][0]]
    reader._step(1)                             # over the hidden word
    assert stops() == [reader._cells[2][0]]
    reader._step(1)                             # and no further
    assert stops() == [reader._cells[2][0]]
    assert all(s.get_accessible_role() == Gtk.AccessibleRole.BUTTON
               for s in reader._stops)


def test_what_is_copied_is_the_word_without_its_comma(page):
    reader = page([_word(1, 1, surface='⟦λόγος,'), _word(1, 2, surface='ἦν.')])
    assert reader._shown_word(reader._cells[0][0]) == 'λόγος'
    assert reader._verse_text(1) == '⟦λόγος, ἦν.\nJohn 1:1'


def test_the_line_at_the_top_comes_back_when_the_words_move(page):
    """The word noted may be the one the chip hides: the next stands in."""
    reader = page([_word(1, p, in_stream=p != 1, wtype='K' if p == 1 else
                         'NKO') for p in range(1, 9)])
    reader._chip_btns['variants'].set_active(True)
    flow = reader._flow
    flow.get_width = lambda: 90
    reader._kept = (reader._cells[0][0], 4)
    reader._chip_btns['variants'].set_active(False)
    asked = []
    reader._scroll.get_vadjustment = lambda: type(
        'Adj', (), {'set_value': lambda _s, v: asked.append(v)})()
    reader._restore_place()
    assert asked == [flow.line_top(reader._cells[1][0]) + 4]


@pytest.mark.parametrize('installed, label', [
    (True, 'Open the Hebrew interlinear'), (False, 'Get the Hebrew interlinear')])
def test_the_other_testament_leads_to_the_other_interlinear(
        page, monkeypatch, installed, label):
    monkeypatch.setattr(idata, 'is_installed', lambda _n: installed)
    reader = page([], book='Genesis')
    assert reader._empty_label.get_label() == \
        'The Greek New Testament begins at Matthew.'
    assert reader._empty_btn.get_label() == label


def test_a_chapter_that_cannot_be_read_does_not_blame_the_testament(page):
    reader = page([], book='Jude')
    assert 'could not be read' in reader._empty_label.get_label()


def test_aramaic_is_named(page):
    reader = page([_word(8, 1, surface='סָֽפְרָא', morph='ANcbsd/Ta'),
                   _word(8, 2, surface='סָֽפְרָא', morph='HNcbsa')],
                  idata.HEBREW, 'Ezra', 4)
    (_c, aramaic), (_d, hebrew) = reader._cells
    assert aramaic['parse'].get_label() == 'Ncbsd · Ta'
    assert aramaic['parse'].get_tooltip_text().startswith('Aramaic · ')
    assert not hebrew['parse'].get_tooltip_text().startswith('Aramaic')


def test_the_tab_key_comes_to_a_word_and_leaves_by_the_next(page):
    """A Gtk.Box never takes the focus itself, so a word has to."""
    from gi.repository import Gtk
    reader = page([_word(1, 1), _word(1, 2)])
    window = Gtk.Window(child=reader.widget)
    forward = Gtk.DirectionType.TAB_FORWARD
    assert reader._flow.child_focus(forward)
    assert window.get_focus() is reader._stop
    assert not reader._flow.child_focus(forward)
    window.destroy()
