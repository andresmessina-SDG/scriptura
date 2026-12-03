"""The melodies and the staff they are set on (engraving.py)."""
import json
import os
import re

import pytest

import engraving
import hymnal

cairo = pytest.importorskip('cairo')

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    'data', 'hymnal')


def _measure(text):
    return 1.0 * len(text)


def _tunes():
    return [(h, hymnal.melody(h)) for h in hymnal.hymns() if hymnal.melody(h)]


def _hymn(title):
    return next(h for h in hymnal.hymns() if h['title'] == title and h['book'] == 'openhymnal')


def test_every_free_tune_has_its_melody():
    open_hymnal = [h for h in hymnal.hymns() if h['book'] == 'openhymnal']
    without = {h['title'] for h in open_hymnal if hymnal.melody(h) is None}
    # under copyright, by their own notices
    assert without == {'My Song Shall Be of Jesus', 'Christ My King on High',
                       'I Trust in the Blood of Calvary'}
    assert not any(hymnal.melody(h) for h in hymnal.hymns() if h['book'] != 'openhymnal')


def test_the_words_under_the_notes_are_the_hymn():
    """Letter for letter the first stanza and the refrain as the page has
    them (sung again from a line's start where the tune repeats)."""
    def letters(text):
        return ''.join(c for c in text.lower() if c.isalnum())
    for h, m in _tunes():
        sung = letters(''.join(w for w in m['words'] if w != '_'))
        stanza, refrain = letters(''.join(h['stanzas'][0])), letters(''.join(h.get('refrain', [])))
        text = refrain + stanza if h.get('refrain_first') else stanza + refrain
        assert sung.startswith(text), h['title']


def test_each_note_has_its_word():
    for h, m in _tunes():
        events = engraving.read(m)
        notes = [e for e in events if e.kind == 'note']
        assert len(notes) == len(m['words']), h['title']
        assert [e.word for e in notes] == m['words'], h['title']
        assert notes[0].line or notes[1].line, h['title']
        assert events[-1].kind == 'bar', h['title']


def test_abide_with_me():
    m = hymnal.melody(_hymn('Abide with Me'))
    events = engraving.read(m)
    assert (m['key'], m['time']) == (-3, '4/4')
    assert [e.step for e in events if e.kind == 'note'][:5] == [4, 4, 3, 2, 6]    # G G F E B
    assert [e.word for e in events if e.kind == 'note'][:4] == ['A-', 'bide', 'with', 'me;']
    assert [len([e for e in p if e.kind == 'note']) for p in engraving.phrases(events)] == [10] * 4


def test_bars_hold_what_the_time_says():
    """A misread length shows as a bar too long: at most a few a tune (the
    half bars a phrase is parted in, a pickup, a change of time)."""
    for h, m in _tunes():
        if not m['time'] or 'M' in m['notes']:
            continue
        top, below = map(int, m['time'].split('/'))
        whole = top * 64 // below
        bars = [0.0]
        for e in engraving.read(m):
            if e.kind == 'bar':
                bars.append(0.0)
            else:
                bars[-1] += e.length * (2 / 3 if e.triplet else 1)
        over = [b for b in bars if b > whole + 0.01]
        assert len(over) <= max(1, len(bars) // 5), (h['title'], m['time'], over)


def test_no_word_touches_the_next():
    for h, m in _tunes():
        for s in engraving.systems(m, 120, _measure):
            right = -1.0
            for n, wide in sorted(s.wide.items()):
                x = s._word_x(n)
                assert x > right, (h['title'], s.events[n].word)
                right = x + wide


def test_systems_hold_the_melody_in_order_and_fit():
    for h, m in _tunes():
        for width in (70, 130):
            found = engraving.systems(m, width, _measure)
            notes = [e for s in found for e in s.events if e.kind == 'note']
            assert [e.word for e in notes] == m['words'], h['title']
            assert all(s.width <= width + 1e-6 for s in found), (h['title'], width)
            # a key on every staff, the time on the first
            assert [s.time for s in found] == [m['time']] + [''] * (len(found) - 1)


def test_a_system_begins_where_a_line_of_the_words_does():
    m = hymnal.melody(_hymn('Abide with Me'))
    for s in engraving.systems(m, 130, _measure):
        assert next(e for e in s.events if e.kind == 'note').line


def test_beamed_stems_reach_one_beam():
    for h, m in _tunes():
        for s in engraving.systems(m, 130, _measure):
            for group in engraving._beam_groups(s.events):
                assert len({e.up for e in group}) == 1, h['title']
                for e in group:
                    assert (e.tip < e.y) == e.up, h['title']
                    assert abs(e.tip - e.y) > 2, h['title']


def test_every_melody_draws_inside_its_extents():
    """Nothing is drawn above the top or below the words: the widget that
    holds a staff is exactly that tall."""
    words = []
    for h, m in _tunes():
        for s in engraving.systems(m, 130, _measure):
            surface = cairo.RecordingSurface(cairo.CONTENT_ALPHA, None)
            cr = cairo.Context(surface)
            cr.scale(20, 20)
            s.draw(cr, lambda *a: words.append(a))
            x, y, w, t = (v / 20 for v in surface.ink_extents())
            assert y >= s.top - 0.15, (h['title'], y, s.top)
            assert y + t <= s.bottom + 0.15, (h['title'], y + t, s.bottom)
            assert x >= -0.1 and x + w <= s.width + 1.2, h['title']
    assert len(words) > 15000


def test_the_opening_is_whole_lines_or_nothing():
    h = _hymn('Abide with Me')
    m = hymnal.melody(h)
    s = engraving.opening(m, 200, _measure)
    notes = [e.word for e in s.events if e.kind == 'note']
    assert notes == m['words'][:20] and s.width <= 200
    assert len([e for e in engraving.opening(m, 75, _measure).events if e.kind == 'note']) == 10
    assert engraving.opening(m, 20, _measure) is None


def test_stanzas_with_music_of_their_own_have_it():
    """Four hymns have a second tune, or a second half, for some stanzas. It
    follows the first, on a staff of its own, under those stanzas' numbers."""
    parts = {}
    for h, m in _tunes():
        for e in engraving.read(m):
            if e.part:
                parts[h['title']] = e.part, e.word
    assert parts == {
        'See, the Lord Ascends in Triumph': ('6–10', 'Ho-'),
        'I Bind unto Myself Today': ('2–5', 'His'),
        'Day of Wrath, O Day of Mourning': ('2, 4, 6, 8, 10', 'Oh,'),
        'For All the Saints': ('4–8', 'For'),
    }
    for title in parts:
        found = engraving.systems(hymnal.melody(_hymn(title)), 130, _measure)
        firsts = [next(e for e in s.events if e.kind == 'note') for s in found]
        assert sum(bool(e.part) for e in firsts) == 1, title


def test_the_signs_and_their_license_ship():
    with open(os.path.join(DATA, 'glyphs.json'), encoding='utf-8') as f:
        signs = json.load(f)
    with open(os.path.join(DATA, 'Bravura-OFL.txt'), encoding='utf-8') as f:
        license = f.read()
    assert 'SIL Open Font License' in license and 'Steinberg' in license
    for h, m in _tunes():
        for e in engraving.read(m):
            if e.kind == 'note':
                assert e.head in signs and (not e.accidental or e.accidental in signs)
            elif e.kind == 'rest':
                assert f'rest{e.base}' in signs, h['title']
    assert all(re.fullmatch(r'[MLCZ\d\s-]+', g['path']) for g in signs.values())
