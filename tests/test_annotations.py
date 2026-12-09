"""Tests for annotations.py — per-verse JSON persistence with migration
from the old single-string highlight format. No GTK / SWORD dependency."""

import json
import pytest

import annotations


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Redirect ANNOTATIONS_FILE to a temp file and reset the cache."""
    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE', str(tmp_path / 'annotations.json'))
    monkeypatch.setattr(annotations, '_cache', None)
    return tmp_path


# ── Basic save/load round-trips ──────────────────────────────────────────────

def test_save_and_get_highlight(isolated):
    annotations.save_highlight('KJVA', 'Genesis', 1, 1, '#ffff00')
    data = annotations.get_annotations('KJVA', 'Genesis', 1)
    assert data['1']['highlight'] == '#ffff00'


def test_save_underline(isolated):
    annotations.save_underline('KJVA', 'Genesis', 1, 1, True)
    data = annotations.get_annotations('KJVA', 'Genesis', 1)
    assert data['1']['underline'] is True


def test_save_note(isolated):
    annotations.save_note('KJVA', 'John', 3, 16, 'God so loved')
    assert annotations.get_annotations('KJVA', 'John', 3)['16']['note'] == 'God so loved'


def test_save_tags_strips_whitespace_and_empties(isolated):
    annotations.save_tags('KJVA', 'Psalms', 23, 1, ['shepherd', ' guidance ', '', None])
    tags = annotations.get_annotations('KJVA', 'Psalms', 23)['1']['tags']
    assert tags == ['shepherd', 'guidance']


def test_multiple_attributes_coexist(isolated):
    annotations.save_highlight('KJVA', 'Genesis', 1, 1, '#90ee90')
    annotations.save_underline('KJVA', 'Genesis', 1, 1, True)
    annotations.save_note('KJVA', 'Genesis', 1, 1, 'creation')
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['origin', 'doctrine'])
    a = annotations.get_annotations('KJVA', 'Genesis', 1)['1']
    assert {k: a[k] for k in ('highlight', 'underline', 'note', 'tags')} == {
        'highlight': '#90ee90',
        'underline': True,
        'note': 'creation',
        'tags': ['origin', 'doctrine'],
    }


# ── Migration from legacy single-string format ───────────────────────────────

def test_migration_from_string_to_dict(isolated):
    """Old annotations stored just the highlight color as a string for the
    verse; new ops should migrate to the dict shape without losing data."""
    # Simulate legacy file content.
    legacy = {'KJVA/Genesis/1': {'1': '#ffff00'}}
    isolated.joinpath('annotations.json').write_text(json.dumps(legacy))
    annotations._cache = None  # force reload

    # Saving underline triggers migration.
    annotations.save_underline('KJVA', 'Genesis', 1, 1, True)
    a = annotations.get_annotations('KJVA', 'Genesis', 1)['1']
    assert a['highlight'] == '#ffff00'  # preserved
    assert a['underline'] is True       # newly added


def test_corrupt_file_falls_back_to_empty_dict(isolated):
    isolated.joinpath('annotations.json').write_text('this is not JSON')
    annotations._cache = None
    assert annotations.get_annotations('KJVA', 'Genesis', 1) == {}


def test_non_dict_top_level_falls_back_to_empty(isolated):
    isolated.joinpath('annotations.json').write_text('["a", "b"]')
    annotations._cache = None
    assert annotations.get_annotations('KJVA', 'Genesis', 1) == {}


# ── Chapter notes ────────────────────────────────────────────────────────────

def test_save_and_get_chapter_note(isolated):
    annotations.save_chapter_note('KJVA', 'Genesis', 1, 'Creation account')
    assert annotations.get_chapter_note('KJVA', 'Genesis', 1) == 'Creation account'


def test_save_chapter_note_tags(isolated):
    annotations.save_chapter_note('KJVA', 'Psalms', 23, 'shepherd psalm')
    annotations.save_chapter_note_tags('KJVA', 'Psalms', 23, ['comfort', 'shepherd'])
    data = annotations.get_chapter_note_data('KJVA', 'Psalms', 23)
    assert data == {'note': 'shepherd psalm', 'tags': ['comfort', 'shepherd']}


def test_empty_chapter_note_with_no_tags_is_removed(isolated):
    annotations.save_chapter_note('KJVA', 'Genesis', 1, 'something')
    annotations.save_chapter_note('KJVA', 'Genesis', 1, '')   # clear text
    annotations.save_chapter_note_tags('KJVA', 'Genesis', 1, [])
    assert annotations.get_chapter_note('KJVA', 'Genesis', 1) is None


def test_legacy_chapter_note_string_is_normalised(isolated):
    legacy = {'KJVA/Genesis/1': {'chapter_note': 'legacy string note'}}
    isolated.joinpath('annotations.json').write_text(json.dumps(legacy))
    annotations._cache = None
    data = annotations.get_chapter_note_data('KJVA', 'Genesis', 1)
    assert data == {'note': 'legacy string note', 'tags': []}


# ── delete_annotation ────────────────────────────────────────────────────────

def test_delete_verse_annotation(isolated):
    annotations.save_highlight('KJVA', 'Genesis', 1, 1, '#ffff00')
    annotations.save_highlight('KJVA', 'Genesis', 1, 2, '#90ee90')
    annotations.delete_annotation('KJVA', 'Genesis', 1, 1)
    chap = annotations.get_annotations('KJVA', 'Genesis', 1)
    assert '1' not in chap
    assert '2' in chap


def test_delete_chapter_note(isolated):
    annotations.save_chapter_note('KJVA', 'Genesis', 1, 'a note')
    annotations.delete_annotation('KJVA', 'Genesis', 1, None)
    assert annotations.get_chapter_note('KJVA', 'Genesis', 1) is None


def test_delete_nonexistent_is_safe(isolated):
    # Should not raise.
    annotations.delete_annotation('KJVA', 'Genesis', 1, 99)
    annotations.delete_annotation('KJVA', 'Bogus', 1, 1)


# ── get_all_tags aggregation ─────────────────────────────────────────────────

def test_get_all_tags_deduplicates_and_sorts(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['origin', 'doctrine'])
    annotations.save_tags('KJVA', 'Psalms', 23, 1, ['comfort', 'doctrine'])
    annotations.save_tags('KJVA', 'John', 3, 16, ['salvation', 'comfort'])
    tags = annotations.get_all_tags()
    assert tags == ['comfort', 'doctrine', 'origin', 'salvation']


def test_get_all_tags_empty_when_no_annotations(isolated):
    assert annotations.get_all_tags() == []


# ── Persistence — written file is reloadable ─────────────────────────────────

def test_save_reloads_from_disk(isolated):
    annotations.save_highlight('KJVA', 'Genesis', 1, 1, '#bdd5e8')
    # Force a fresh load from disk.
    annotations._cache = None
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['highlight'] == '#bdd5e8'


def test_save_writes_utf8_without_escaping(isolated):
    annotations.save_note('KJVA', 'Genesis', 1, 1, 'Anständig')
    # File should contain the literal accented character, not a \u escape.
    content = isolated.joinpath('annotations.json').read_text(encoding='utf-8')
    assert 'Anständig' in content


# ── Tag management (rename / merge / delete / counts) ─────────────────────────

def test_get_tag_counts(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['origin', 'doctrine'])
    annotations.save_tags('KJVA', 'John', 3, 16, ['salvation', 'doctrine'])
    annotations.save_chapter_note('KJVA', 'Psalms', 23, 'shepherd psalm')
    annotations.save_chapter_note_tags('KJVA', 'Psalms', 23, ['comfort', 'doctrine'])
    counts = annotations.get_tag_counts()
    assert counts == {'origin': 1, 'doctrine': 3, 'salvation': 1, 'comfort': 1}


def test_get_tag_counts_empty(isolated):
    assert annotations.get_tag_counts() == {}


def test_rename_tag_simple(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['origin', 'doctrine'])
    annotations.save_tags('KJVA', 'John', 3, 16, ['origin', 'salvation'])
    annotations.rename_tag('origin', 'beginnings')
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['beginnings', 'doctrine']
    assert annotations.get_annotations('KJVA', 'John', 3)['16']['tags'] == ['beginnings', 'salvation']


def test_rename_tag_merges_when_target_exists(isolated):
    # 'creation' and 'origin' both present on same verse → merge dedupes.
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['creation', 'origin', 'doctrine'])
    annotations.rename_tag('origin', 'creation')
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['creation', 'doctrine']


def test_rename_tag_touches_chapter_notes(isolated):
    annotations.save_chapter_note('KJVA', 'Psalms', 23, 'shepherd psalm')
    annotations.save_chapter_note_tags('KJVA', 'Psalms', 23, ['comfort', 'old'])
    annotations.rename_tag('old', 'new')
    data = annotations.get_chapter_note_data('KJVA', 'Psalms', 23)
    assert data['tags'] == ['comfort', 'new']


def test_rename_tag_no_op_for_empty_or_same(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['a', 'b'])
    annotations.rename_tag('', 'x')
    annotations.rename_tag('a', '')
    annotations.rename_tag('a', 'a')
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['a', 'b']


def test_rename_tag_missing_tag_does_nothing(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['a', 'b'])
    annotations.rename_tag('nonexistent', 'x')
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['a', 'b']


def test_delete_tag(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['origin', 'doctrine'])
    annotations.save_tags('KJVA', 'John', 3, 16, ['origin', 'salvation'])
    annotations.delete_tag('origin')
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['doctrine']
    assert annotations.get_annotations('KJVA', 'John', 3)['16']['tags'] == ['salvation']


def test_delete_tag_clears_chapter_note_tags(isolated):
    annotations.save_chapter_note('KJVA', 'Psalms', 23, 'shepherd')
    annotations.save_chapter_note_tags('KJVA', 'Psalms', 23, ['comfort', 'drop'])
    annotations.delete_tag('drop')
    data = annotations.get_chapter_note_data('KJVA', 'Psalms', 23)
    assert data['tags'] == ['comfort']


def test_delete_tag_empty_is_noop(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['a', 'b'])
    annotations.delete_tag('')
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['a', 'b']


def test_rename_tag_persists_to_disk(isolated):
    annotations.save_tags('KJVA', 'Genesis', 1, 1, ['a', 'b'])
    annotations.rename_tag('a', 'c')
    annotations._cache = None  # force reload
    assert annotations.get_annotations('KJVA', 'Genesis', 1)['1']['tags'] == ['c', 'b']


# ── Delete returns the payload; restore undoes it ────────────────────────────

def test_delete_returns_payload_and_restore_undoes(isolated):
    annotations.save_highlight('KJVA', 'John', 3, 16, '#ffff00')
    annotations.save_note('KJVA', 'John', 3, 16, 'so loved')
    payload = annotations.delete_annotation('KJVA', 'John', 3, 16)
    assert payload['highlight'] == '#ffff00'
    assert payload['note'] == 'so loved'
    assert annotations.get_annotations('KJVA', 'John', 3) == {}

    annotations.restore_annotation('KJVA', 'John', 3, 16, payload)
    assert annotations.get_annotations('KJVA', 'John', 3)['16']['note'] == 'so loved'


def test_delete_chapter_note_round_trip(isolated):
    annotations.save_chapter_note('KJVA', 'Psalms', 23, 'shepherd')
    payload = annotations.delete_annotation('KJVA', 'Psalms', 23, None)
    assert annotations.get_chapter_note('KJVA', 'Psalms', 23) is None
    annotations.restore_annotation('KJVA', 'Psalms', 23, None, payload)
    assert annotations.get_chapter_note('KJVA', 'Psalms', 23) == 'shepherd'


def test_delete_nothing_returns_none(isolated):
    assert annotations.delete_annotation('KJVA', 'John', 3, 16) is None


def test_restore_none_payload_is_noop(isolated):
    annotations.restore_annotation('KJVA', 'John', 3, 16, None)
    assert annotations.get_annotations('KJVA', 'John', 3) == {}


# ── The save-error handler is latched ───────────────────────────────────────
# Autosave writes on a timer, so an unwritable store would otherwise raise a
# toast every time the reader paused typing.

@pytest.fixture
def unwritable(isolated, monkeypatch):
    """Point the store at a path that cannot be written, and count reports."""
    reports = []
    previous = annotations._on_save_error
    monkeypatch.setattr(annotations, '_save_error_reported', False)
    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE',
                        str(isolated / 'no-such-dir' / 'annotations.json'))
    annotations.set_save_error_handler(lambda: reports.append(1))
    yield reports
    annotations._on_save_error = previous


def test_a_run_of_failed_writes_is_reported_once(unwritable):
    for verse in range(1, 6):
        assert not annotations.save_note('KJVA', 'Genesis', 1, verse, 'x')
    assert unwritable == [1]


def test_a_write_that_succeeds_re_arms_the_report(unwritable, isolated,
                                                  monkeypatch):
    """A disk that frees up says so again the next time it fills."""
    annotations.save_note('KJVA', 'Genesis', 1, 1, 'x')
    assert unwritable == [1]

    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE',
                        str(isolated / 'annotations.json'))
    annotations.save_note('KJVA', 'Genesis', 1, 2, 'y')
    assert annotations._save_error_reported is False

    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE',
                        str(isolated / 'no-such-dir' / 'annotations.json'))
    annotations.save_note('KJVA', 'Genesis', 1, 3, 'z')
    assert unwritable == [1, 1]


# ── change handler ───────────────────────────────────────────────────────────

def test_every_save_tells_the_change_handler(isolated, monkeypatch):
    calls = []
    monkeypatch.setattr(annotations, '_on_change', None)
    annotations.set_change_handler(lambda: calls.append(1))
    annotations.save_highlight(None, 'John', 3, 16, '#ffff00')
    annotations.save_note(None, 'John', 3, 16, 'loved')
    assert len(calls) == 2
    annotations.set_change_handler(None)
    annotations.save_underline(None, 'John', 3, 16, True)
    assert len(calls) == 2


def test_a_raising_handler_does_not_stop_the_save(isolated, monkeypatch):
    def boom():
        raise RuntimeError
    monkeypatch.setattr(annotations, '_on_change', boom)
    annotations.save_highlight(None, 'John', 3, 16, '#ffff00')
    annotations._cache = None
    assert annotations.get_annotations(None, 'John', 3)


def test_save_note_and_tags_writes_once(isolated, monkeypatch):
    saves = []
    real_save = annotations._save
    monkeypatch.setattr(annotations, '_save',
                        lambda d: (saves.append(1), real_save(d))[1])
    annotations.save_note_and_tags('KJVA', 'John', 3, 16, 'beloved',
                                   ['grace', ' love ', ''])
    assert len(saves) == 1
    annotations._cache = None
    entry = annotations.get_annotations('KJVA', 'John', 3)['16']
    assert entry['note'] == 'beloved'
    assert entry['tags'] == ['grace', 'love']


def test_save_chapter_note_and_tags_writes_once(isolated, monkeypatch):
    saves = []
    real_save = annotations._save
    monkeypatch.setattr(annotations, '_save',
                        lambda d: (saves.append(1), real_save(d))[1])
    annotations.save_chapter_note_and_tags(
        'KJVA', 'Romans', 8, 'life in the Spirit', ['spirit', 'assurance'])
    assert len(saves) == 1
    annotations._cache = None
    data = annotations.get_chapter_note_data('KJVA', 'Romans', 8)
    assert data == {'note': 'life in the Spirit',
                    'tags': ['spirit', 'assurance']}
