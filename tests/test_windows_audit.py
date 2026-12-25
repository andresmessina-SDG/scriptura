"""The windows and resource pages pass: quote marks, the reader's own tags,
the timeline's stacks, and the verse a page opens on."""

from types import SimpleNamespace

import pytest

import annotation_dialogs
import annotations
import journal
import sermons
import sword_bridge
from archaeology_reader import ArchaeologyReader
from page_markup import curl_quotes
from pane import BiblePane


@pytest.mark.parametrize('straight, curled', [
    ('he saith, "Our law judgeth"; and', 'he saith, “Our law judgeth”; and'),
    ("Pilate's name, the priests' sons", 'Pilate’s name, the priests’ sons'),
    ('"\'Come,\' he said."', '“‘Come,’ he said.”'),
    ('("so")—"and"', '(“so”)—“and”'),
    ("'Twas in '45", '’Twas in ’45'),
    # A space on both sides could be either mark.
    ('meet him. " Likewise', 'meet him. " Likewise'),
    ('no marks at all', 'no marks at all'),
])
def test_curl_quotes(straight, curled):
    assert curl_quotes(straight) == curled


def test_tags_are_the_readers_own_most_used_first(monkeypatch):
    monkeypatch.setattr(annotations, 'get_tag_counts',
                        lambda: {'Faith': 3, 'grace': 4})
    monkeypatch.setattr(journal, 'tag_counts', lambda: {'faith': 2})
    monkeypatch.setattr(sermons, 'tag_counts', lambda: {'Advent': 1})
    assert annotation_dialogs._tags_most_used() == ['Faith', 'grace', 'Advent']
    assert annotation_dialogs._tags_most_used(limit=1) == ['Faith']


def test_timeline_lanes_stack_only_dots_that_would_touch():
    assert ArchaeologyReader._lanes([0, 5, 10, 40]) == [0, 1, 2, 0]
    assert ArchaeologyReader._lanes([]) == []


def _pane(**kw):
    pane = SimpleNamespace(_book='John', _chapter=3, _module='KJV',
                           _selected_verse=None, _heard_verse=None,
                           _is_catena=False, _is_imagery=False,
                           _is_interlinear=False)
    pane.__dict__.update(kw)
    return pane


def test_a_verse_page_opens_on_the_verse_just_picked(monkeypatch):
    monkeypatch.setattr(sword_bridge, 'map_verse_to_app',
                        lambda _m, _b, _c, v: v)
    own = BiblePane._picked_verse(_pane(_selected_verse=16))
    assert own == ('John', 3, 16)
    heard = BiblePane._picked_verse(_pane(_heard_verse=('John', 3, 17)))
    assert heard == ('John', 3, 17)

    voices = _pane(_is_catena=True)
    assert BiblePane._verse_to_keep(voices, own) == 16
    assert BiblePane._verse_to_keep(voices, None) is None
    # The pane moved to the window's chapter as it changed page.
    assert BiblePane._verse_to_keep(_pane(_is_catena=True, _chapter=4),
                                    own) is None
    # A Bible starts with no verse picked, as before.
    assert BiblePane._verse_to_keep(_pane(), own) is None
