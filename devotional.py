"""Devotional rendering: a day's entry set into a Gtk.TextBuffer.

Devotional modules in SWORD (Spurgeon's Morning & Evening, for one) hold each
day as a small OSIS fragment: a <title> for each reading, <p> blocks, hymns in
<lg>, italics, and <reference osisRef="...">passages</reference>. The first
paragraph of a reading is its verse and where it stands.

Everything the entry says is shown, in the order it says it. commentary_text
reads the markup.

This module is intentionally state-free: every function takes the buffer to
write into as a parameter. The BiblePane keeps ownership of the buffer and
orchestrates when to call render_osis().
"""

import re

from gi.repository import GLib

import commentary_text
import sword_bridge
from inks import theme_ink
from page_markup import _script_fonts

_TAG_STRIP_RE = re.compile(r'<[^>]+>')
_P_RE = re.compile(r'<p\b')
#: The parts set in their own way: a reading's title, and a hymn.
_PART_RE = re.compile(
    r'(<title\b[^>]*>.*?</title>|<lg\b[^>]*>.*?</lg>)', re.DOTALL)


def render_osis(buffer, raw, dark):
    """Render a devotional entry's raw OSIS into `buffer`, and return the
    (start, end) offsets of its hymns, for the caller to indent.

    A reference gets a named `devref:OSISREF` tag: the BiblePane's left-click
    handler reads that tag and routes the click to navigation.
    """
    # An entry with no paragraphs marked gives its words alone.
    marked = _P_RE.search(raw)
    inks = theme_ink(dark)
    hymns = []
    for part in _PART_RE.split(raw):
        if part.startswith('<title'):
            _insert_title(buffer, part)
            continue
        if not marked:
            buffer.insert(buffer.get_end_iter(), sword_bridge.plain_text(part))
            continue
        page = commentary_text.paint(
            commentary_text.typeset(part).runs, inks, _script_fonts,
            lambda _n: '')
        if not page.text:
            continue
        at = buffer.get_char_count()
        buffer.insert_markup(buffer.get_end_iter(), page.markup, -1)
        for start, end, osis in page.refs:
            name = f'devref:{osis}'
            tag = buffer.get_tag_table().lookup(name) or buffer.create_tag(name)
            buffer.apply_tag(tag, buffer.get_iter_at_offset(at + start),
                             buffer.get_iter_at_offset(at + end))
        if part.startswith('<lg'):
            hymns.append((at, at + len(page.text)))
        buffer.insert(buffer.get_end_iter(), '\n\n')
    return hymns


def _insert_title(buffer, part):
    """One reading's title, on its own line."""
    title = ' '.join(_TAG_STRIP_RE.sub('', part).split())
    if title:
        buffer.insert_markup(
            buffer.get_end_iter(),
            f'<b><big>{GLib.markup_escape_text(title)}</big></b>\n\n', -1)
