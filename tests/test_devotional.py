"""How a day's devotional entry is set (devotional.py).

The entry below has the shapes that Spurgeon's Morning and Evening has: two
readings, a paragraph of the text with italics and references of its own, a
hymn, small capitals, and a space left before a full stop.
"""
import datetime
import re

import pytest

import daily_readings
import devotional
import sword_bridge
import today_page

ENTRY = (
    '<div type="entry" osisID="12.26"><div type="section" osisID="12.26.am">'
    '<title>Morning, December 26</title>'
    '<p><hi type="italic">“The last Adam.”</hi><lb/>'
    '<reference osisRef="Bible:1Cor.15.45">1 Corinthians 15:45</reference></p>'
    '<p>We were buried with him (read <reference osisRef="Bible:Col.2.10">'
    'Col. 2:10-13</reference>), and accepted <hi type="italic">in the beloved'
    '</hi> .</p><lg>  <l>Gladly I close this festive day,</l>'
    '  <l>Grasping the altar’s hallow\'d horn;</l></lg></div>'
    '<div type="section" osisID="12.26.pm"><title>Evening, December 26</title>'
    '<p><hi type="italic">“Lo, I am with you alway.”</hi><lb/>'
    '<reference osisRef="Bible:Matt.28.20">Matthew 28:20</reference></p>'
    '<p>I want to find <hi type="small-caps">Him</hi>.</p></div></div>')


@pytest.fixture
def buf():
    from gi.repository import Gdk, Gtk
    if Gdk.Display.get_default() is None:
        pytest.skip('no display available')
    return Gtk.TextBuffer()


def _tags_at(buf, words):
    return buf.get_iter_at_offset(buf.props.text.index(words)).get_tags()


def test_every_word_is_shown_in_order(buf):
    devotional.render_osis(buf, ENTRY, dark=False)
    assert buf.props.text == (
        'Morning, December 26\n\n'
        '“The last Adam.”\n1 Corinthians 15:45\n\n'
        'We were buried with him (read Col. 2:10-13), and accepted in the '
        'beloved.\n\n'
        'Gladly I close this festive day,\n'
        'Grasping the altar’s hallow\'d horn;\n\n'
        'Evening, December 26\n\n'
        '“Lo, I am with you alway.”\nMatthew 28:20\n\n'
        'I want to find Him.\n\n')


def test_the_text_keeps_its_italics_links_and_hymns(buf):
    from gi.repository import Pango
    hymns = devotional.render_osis(buf, ENTRY, dark=False)
    assert [buf.props.text[a:b].split('\n')[0] for a, b in hymns] == [
        'Gladly I close this festive day,']
    assert any(t.props.style == Pango.Style.ITALIC
               for t in _tags_at(buf, 'in the beloved'))
    assert any(t.props.variant == Pango.Variant.SMALL_CAPS
               for t in _tags_at(buf, 'Him.'))
    assert any((t.props.name or '') == 'devref:Bible:Col.2.10'
               for t in _tags_at(buf, 'Col. 2'))


def test_an_entry_with_no_paragraphs_gives_its_words(buf):
    assert devotional.render_osis(
        buf, '<i>Morning</i>:<br /> Fear not.', dark=False) == []
    assert 'Fear not.' in buf.props.text and '<' not in buf.props.text


def test_today_quotes_the_verse_of_each_reading():
    assert today_page.parse_epigraph(ENTRY) == (
        'The last Adam.', '1 Corinthians 15:45')
    assert today_page.parse_epigraph(ENTRY, evening=True) == (
        'Lo, I am with you alway.', 'Matthew 28:20')


def test_no_day_of_spurgeon_loses_a_word(buf):
    if 'SME' not in sword_bridge.module_names():
        pytest.skip('SME not installed')

    def words(text):
        return ''.join(text.split())

    for n in range(366):
        day = datetime.date(2028, 1, 1) + datetime.timedelta(n)
        raw = daily_readings.get_devotional_raw('SME', day)
        buf.set_text('')
        devotional.render_osis(buf, raw, dark=False)
        assert words(buf.props.text) == words(re.sub(r'<[^>]+>', '', raw)), day
        for osis in re.findall(r'devref:(\S+)', ' '.join(_names(buf))):
            assert sword_bridge.parse_osis_ref(osis), (day, osis)


def _names(buf):
    names = []
    buf.get_tag_table().foreach(lambda t: names.append(t.props.name or ''))
    return names
