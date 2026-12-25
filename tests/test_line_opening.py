"""What opens a line of the page stands on the text's edge.

A verse number carries a space to part it from the verse before; at the
start of a line that space pushed it in, by more once justified. A heading
is never justified.
"""
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk

from pane import BiblePane


class Pane:
    _verse_ranges = BiblePane._verse_ranges
    _heading_tag = BiblePane._heading_tag
    _set_titles_left = BiblePane._set_titles_left
    _numerals = {10: 1}
    _show_headings = True

    def __init__(self, *verses):
        self._buffer = Gtk.TextBuffer()
        for n, text in verses:
            tag = self._buffer.create_tag(f'vnum_{n}')
            self._buffer.insert_with_tags(
                self._buffer.get_end_iter(), text, tag)

    def number_and_text(self, n):
        a, b, c = self._verse_ranges(n)
        return (self._buffer.get_text(a, b, True),
                self._buffer.get_text(b, c, True))


def test_the_text_is_found_with_or_without_the_leading_space():
    p = Pane((9, '9 The wicked. '), (10, ' 1 Why standest. '),
             (17, ' 17 Lord.\n'), (18, '18 To judge. '))
    assert p.number_and_text(9) == ('9 ', 'The wicked. ')
    assert p.number_and_text(10) == (' 1 ', 'Why standest. ')
    assert p.number_and_text(17) == (' 17 ', 'Lord.\n')
    assert p.number_and_text(18) == ('18 ', 'To judge. ')


def test_headings_are_set_left():
    p = Pane()
    assert p._heading_tag().props.justification == Gtk.Justification.LEFT
    start = p._buffer.create_mark(None, p._buffer.get_end_iter(), True)
    p._buffer.insert_markup(
        p._buffer.get_end_iter(),
        '<span letter_spacing="800">A Heading</span>\nThe text.\n', -1)
    p._set_titles_left(start)
    left = p._buffer.get_tag_table().lookup('_title_left')
    assert left.props.justification == Gtk.Justification.LEFT
    head = p._buffer.get_start_iter()
    assert head.has_tag(left)
    head.forward_line()
    assert not head.has_tag(left)
