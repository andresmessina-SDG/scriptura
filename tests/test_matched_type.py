"""Text beside the Bible is sized by the height of its small letters.

The app's own serif at the reader's point size was 17% smaller than the
Bible at 16.4pt, since Newsreader's small letters are shorter than Noto
Serif's. Bible words outside the reading view kept a face and size of
their own whatever the reader chose.
"""
import re
from pathlib import Path

import pytest

import styles

NOTO, GARAMOND = "'Noto Serif', serif", "'EB Garamond', serif"


@pytest.fixture
def reader(monkeypatch):
    def wear(family):
        monkeypatch.setattr(styles, '_reading_family', family)
    wear(NOTO)
    return wear


def _rule(css, selector):
    """The size `css` gives `selector`, in its own unit."""
    return float(re.search(
        rf'^{re.escape(selector)} {{ font-size: ([\d.]+)', css, re.M).group(1))


def _height(face, pt):
    return pt * styles._face(face, round(pt, 1), 'x')[0]


@pytest.mark.parametrize('pt', [8, 12.5, 16.4, 26])
@pytest.mark.parametrize('face', [NOTO, GARAMOND])
def test_house_prose_stands_as_tall_as_the_bible(reader, face, pt):
    reader(face)
    assert _height(styles.HOUSE_SERIF, styles.prose_pt(pt)) == pytest.approx(
        _height(face, pt), rel=0.02)


def test_the_same_face_keeps_its_size():
    assert styles.match_pt(16.4, NOTO, NOTO) == pytest.approx(16.4)


def test_greek_is_scaled_to_the_face_around_it(reader):
    assert styles.script_scale(16.4) == pytest.approx(1)
    reader(GARAMOND)
    assert 0.7 < styles.script_scale(16.4) < 0.85


def test_russian_prose_is_already_in_the_bible_s_face(reader, monkeypatch):
    # Newsreader has no Cyrillic; Noto Serif stands in for it.
    monkeypatch.setattr(styles, 'current_language', lambda: 'ru')
    assert styles.prose_pt(16.4) == pytest.approx(16.4, rel=0.01)
    # The creed stays English, so it is matched by its own letters.
    assert styles.prose_pt(16.4, 'x') > 19


def test_bible_words_take_the_readers_face_size_and_leading(reader):
    reader(GARAMOND)
    css = styles.reading_size_css(20, 11, 1.3)
    assert ('.harmony-text, .stone-verse, .creeds-verse '
            '{ font-size: 20pt; line-height: 1.3; }') in css
    faces = next(r for r in css.splitlines() if 'font-family' in r)
    assert GARAMOND in faces
    for name in ('peek-reading', 'compare-text', 'family-read-verse',
                 'journal-verse', 'harmony-text'):
        assert f'.{name}' in faces


def test_what_is_consulted_grows_gently_and_never_shrinks(reader):
    small, default, twice = (
        styles.reading_size_css(pt, 11) for pt in (8, 12.5, 25))
    for sel, size, _unit in styles._CONSULTED:
        assert _rule(default, sel) == pytest.approx(size)
        assert _rule(small, sel) == pytest.approx(size)
        assert _rule(twice, sel) == pytest.approx(size * 2 ** 0.5, abs=0.001)


def test_the_interlinear_word_is_never_below_the_bible_beside_it(reader):
    for pt in (8, 12.5, 16.4, 26):
        word = _rule(styles.reading_size_css(pt, 11), '.interlinear-word')
        assert word >= max(15.7, pt - 0.1)


def test_consulted_sizes_agree_with_the_sheet():
    """Each is named twice, here and in style.css, which is what shows if
    this sheet is not loaded."""
    sheet = (Path(styles.__file__).parent / 'data/style.css').read_text()
    sheet = re.sub(r'/\*.*?\*/', '', sheet, flags=re.S)
    rules = re.findall(r'([^{}]+)\{([^{}]*)\}', sheet)
    for sel, size, unit in styles._CONSULTED:
        found = [m for names, body in rules
                 if sel in [n.strip() for n in names.split(',')]
                 for m in re.findall(r'font-size: ([\d.]+)(\w+)', body)]
        want = {'em': (size, 'em'), 'rem': (size, 'rem'),
                'pt': (size * 4 / 3, 'px')}[unit]
        got = (float(found[-1][0]), found[-1][1]) if found else (1.0, 'em')
        assert got[1] == want[1], sel
        assert got[0] == pytest.approx(want[0]), sel


def test_every_writing_face_is_as_tall_as_the_house_serif():
    import writing_page
    house = _height(styles.HOUSE_SERIF,
                    styles.writing_pt(1.05, 16.4, styles.HOUSE_SERIF))
    for face in writing_page.WRITING_FONTS:
        family = f"'{face}', 'Noto Serif', serif"
        assert _height(family, styles.writing_pt(1.05, 16.4, family)
                       ) == pytest.approx(house, rel=0.02), face


def test_a_change_of_face_rescales_the_greek_on_the_page(reader):
    from gi.repository import Gtk
    from page_markup import _script_fonts
    from pane import BiblePane

    class Pane:
        _SCRIPT_TAG = BiblePane._SCRIPT_TAG
        _adopt_scripts = BiblePane._adopt_scripts
        _sync_script_scale = BiblePane._sync_script_scale
        _tag_ranges = BiblePane._tag_ranges
        _font_size = 16.4

    p = Pane()
    p._buffer = Gtk.TextBuffer()
    p._buffer.insert_markup(p._buffer.get_end_iter(),
                            _script_fonts('grace, χάρις, חסד'), -1)
    p._adopt_scripts()
    tag = p._buffer.get_tag_table().lookup(p._SCRIPT_TAG)
    text = p._buffer.props.text
    tagged = ''.join(text[lo:hi] for lo, hi in p._tag_ranges(tag))
    assert 'χάρις' in tagged and 'חסד' in tagged and 'grace' not in tagged
    assert tag.get_property('scale') == pytest.approx(1)
    reader(GARAMOND)
    p._sync_script_scale()
    assert tag.get_property('scale') < 0.85


def test_scripts_in_markup_take_the_scale():
    import page_markup
    markup = page_markup.scale_scripts(
        page_markup._script_fonts('grace, χάρις'), 0.83)
    assert 'size="83%">χάρις</span>' in markup
    from gi.repository import Pango
    assert Pango.parse_markup(markup, -1, '\0')[0]
