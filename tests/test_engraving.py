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


def _under(h):
    """Each other stanza's words as `more` has them, by stanza."""
    return {int(k): row.split('|') for k, row in hymnal.melody(h).get('more', {}).items()}


def test_the_other_stanzas_under_the_notes_are_the_hymn():
    """Letter for letter, with the words that are every stanza's in place."""
    def letters(text):
        return ''.join(c for c in text.lower() if c.isalnum())
    rows = 0
    for h, m in _tunes():
        for k, row in _under(h).items():
            assert len(row) == len(m['words']), h['title']
            own = letters(''.join(w for w in row if w not in ('=', '_')))
            text = letters(''.join(h['stanzas'][k - 1]))
            # or with a line sung again, as the first stanza sings it again
            again = {own[:at] + own[at + len(x):] for x in map(letters, h['stanzas'][k - 1])
                     for at in range(len(own)) if x and own.startswith(x, at)}
            if '=' not in row:
                assert own == text or text in again, (h['title'], k)
            else:
                # what it shares stands between pieces of its own, in order
                whole = letters(''.join(a if w == '=' else w for w, a in zip(row, m['words'])
                                        if w != '_' and a != '_' or w not in ('=', '_')))
                at = 0
                for w in (letters(w) for w in row if w not in ('=', '_', '')):
                    at = text.find(w, at)
                    assert at >= 0, (h['title'], k, w)
                    at += len(w)
                assert own == text or text in whole or h['title'] == 'Day of Wrath, O Day of Mourning', \
                    (h['title'], k)
            rows += 1
    assert rows > 1000


def test_a_score_prints_the_first_five_stanzas_under_its_notes():
    """Only where the stanza has other words or music than the score shows,
    and will not lie under the first stanza's notes, is it left to the verse
    below."""
    without = {(h['title'], k) for h, _m in _tunes()
               for k in range(2, min(5, len(h['stanzas'])) + 1) if k not in _under(h)}
    assert without == {('God the Father Be Our Stay', 4), ('Nearer, My God, to Thee', 5)}


def test_no_word_touches_the_next():
    for h, m in _tunes():
        for rows in (1, 5):
            for s in engraving.systems(m, 120, _measure, rows):
                for r in range(s.rows):
                    right = -1.0
                    for (n, q), wide in sorted(s.wide.items()):
                        if q != r and not (q == 0 and len(s.events[n].rows) == 1):
                            continue
                        x = s._word_x(n, q)
                        assert x > right, (h['title'], s.events[n].word)
                        right = x + wide


def test_every_stanza_is_under_the_notes_or_below():
    """Once and only once, whole."""
    for h, m in _tunes():
        most = engraving.most_rows(m)
        for rows in range(1, most + 1):
            shown = engraving.shown(m, rows)
            assert 1 in shown and len(shown) <= len(h['stanzas']), h['title']
            found = engraving.systems(m, 130, _measure, rows)
            assert max(s.rows for s in found) == rows, h['title']


def test_a_refrain_is_marked_and_stands_once():
    h = _hymn('A Child of the King')
    found = engraving.systems(hymnal.melody(h), 130, _measure, 4)
    assert [s.rows for s in found] == [4] * (len(found) - 1) + [1]
    last = found[-1]
    assert next(e for e in last.events if e.kind == 'note').refrain == '$'
    assert last.label < 0 and last.top < last.label and last.numbers == ()
    assert found[0].numbers == ('1', '2', '3', '4')
    # a double bar closes the stanza
    assert found[-2].events[-1].text == '||'
    for h, m in _tunes():
        assert ('$' in m['notes'].split()) == bool(h.get('refrain')), h['title']


def test_a_slur_not_every_stanza_holds_is_broken():
    m = hymnal.melody(_hymn('A Child of the King'))
    events = engraving.read(m, 4)
    notes = [e for e in events if e.kind == 'note']
    states = [engraving._held(notes[i:i + 2]) for i, e in enumerate(notes[:-1])
              if e.rows[0] == 'His' and notes[i + 1].rows[0] == '_']
    assert 'some' in states


def test_staves_stand_as_far_apart_all_the_way_down():
    for h, m in _tunes():
        found = engraving.systems(m, 130, _measure, 3)
        at, tall = engraving.stack(found, 1000)
        pitches = {}
        for a, b, s in zip(at, at[1:], found):
            pitches.setdefault(s.rows, set()).add(round(b - a, 6))
        assert all(len(p) == 1 for p in pitches.values()), h['title']
        assert tall == pytest.approx(at[-1] + found[-1].bottom)
        # and never over one another, even with no room
        at, _tall = engraving.stack(found)
        for a, b, s, t in zip(at, at[1:], found, found[1:]):
            assert b + t.top >= a + s.bottom, h['title']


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
        for s in (x for rows in (1, 5) for x in engraving.systems(m, 130, _measure, rows)):
            surface = cairo.RecordingSurface(cairo.CONTENT_ALPHA, None)
            cr = cairo.Context(surface)
            cr.scale(20, 20)
            s.draw(cr, lambda *a: words.append(a))
            x, y, w, t = (v / 20 for v in surface.ink_extents())
            assert y >= s.top - 0.15, (h['title'], y, s.top)
            assert y + t <= s.bottom + 0.15, (h['title'], y + t, s.bottom)
            assert x >= -0.1 and x + w <= s.width + 1.2, h['title']
    assert len(words) > 60000


def test_the_opening_is_whole_lines_or_nothing():
    """Without words, ending on a bar line, as wide as the words below it."""
    m = hymnal.melody(_hymn('Abide with Me'))

    def steps(s):
        return [e.step for e in s.events if e.kind == 'note']
    tune = [e.step for e in engraving.read(m) if e.kind == 'note']
    s = engraving.opening(m, 110)
    assert steps(s) == tune[:len(steps(s))] and len(steps(s)) % 10 == 0
    assert s.width == pytest.approx(110)
    assert len(steps(engraving.opening(m, 60))) == 10
    assert engraving.opening(m, 20) is None
    words = []
    for h, m in _tunes():
        s = engraving.opening(m, 130)
        if s is None:
            continue
        assert s.events[-1].kind == 'bar' and s.width <= 130 + 1e-6, h['title']
        cr = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_ALPHA, None))
        s.draw(cr, lambda *a: words.append(a))
        reach = engraving._Reach()
        s.draw_notes(reach)
        assert s.top <= reach.top and reach.low <= s.bottom + 1e-6, h['title']
    assert words == []


def test_every_tune_has_an_incipit():
    import hymnal_window as hw
    for h, m in _tunes():
        s = engraving.incipit(m, hw._INCIPIT_LONG)
        assert s is not None, h['title']
        assert s.width == pytest.approx(hw._INCIPIT_LONG), h['title']
        heads = [e.step for e in s.events if e.kind == 'note']
        assert heads == [e.step for e in engraving.read(m) if e.kind == 'note'][:len(heads)]
        assert not any(e.word for e in s.events)


def test_a_systems_first_words_are_one_column_and_its_numbers_said_once():
    for h, m in _tunes():
        found = engraving.systems(m, 130, _measure, 4)
        told = []
        for s in found:
            n = next(n for n, e in enumerate(s.events) if e.kind == 'note')
            at = {round(s._word_x(n, r), 6) for r in range(len(s.events[n].rows)) if (n, r) in s.wide}
            assert len(at) <= 1, h['title']
            if s.numbers:
                assert not told or told[-1] != s.numbers, h['title']
                told.append(s.numbers)
        assert told or found[0].rows == 1, h['title']


def test_the_leading_opens_the_words_under_the_notes():
    m = hymnal.melody(_hymn('Abide with Me'))
    near = engraving.systems(m, 130, _measure, 3)
    far = engraving.systems(m, 130, _measure, 3, engraving.LEAD_MAX)
    more = engraving.LEAD_MAX - engraving.LEAD
    assert [b.bottom - a.bottom for a, b in zip(near, far)] == \
        pytest.approx([2 * more] * len(near))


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


def test_a_later_page_sets_its_own_stanzas_under_the_notes():
    m = hymnal.melody(_hymn('Abide with Me'))
    assert engraving.sung(m) == list(range(1, 9))
    events = [e for e in engraving.read(m, (5, 6, 7, 8)) if e.kind == 'note']
    assert events[0].numbers == ('5', '6', '7', '8')
    assert [e.rows[0] for e in events[:3]] == ['Thou', 'on', 'my']
    # sung as one: "pow'r", "Heav'n's"
    assert any(r.startswith('power') for e in events for r in e.rows)
    assert any(r.startswith('Heaven’s') for e in events for r in e.rows)


def test_a_stanza_printed_short_is_sung_as_the_first_is():
    """The book prints a later stanza without the line the first sings
    twice, or without its Hallelujah, or in two long lines: under the notes
    it is sung in full, as the first."""
    people = _under(_hymn('The People That in Darkness Sat'))[6]
    words = [w for w in people if w not in ('', '_', '=')]
    assert ' '.join(words).count('His reign shall have no end.') == 2
    praise = _under(_hymn('All Praise to Jesus’ Hallowed Name'))[6]
    assert praise[-4:] == ['='] * 4
    assert 6 in _under(_hymn('Sing, O Sing, This Blessed Morn'))
    # "even this is from Him! | When His Law": each line on its own notes
    seven, first = _under(_hymn('His Gifts'))[7], hymnal.melody(_hymn('His Gifts'))['words']
    assert seven.index('When') == first.index("It's", 1)


def test_a_staff_opened_out_keeps_the_time_even():
    """Filling the width, each note's room grows with its length: notes of
    one length stand equally apart where no word pushes them, and a longer
    note has more room than a shorter one."""
    first = engraving.systems(hymnal.melody(_hymn('Holy, Holy, Holy')), 130, _measure, 4)[0]
    notes = [e for e in first.events if e.kind == 'note']
    gaps = [b.x - a.x for a, b in zip(notes, notes[1:4])]     # "Ho-ly, ho-ly"
    assert max(gaps) - min(gaps) < 0.05
    half = next(i for i, e in enumerate(notes) if e.length > notes[0].length)
    bars = [e.x for e in first.events if e.kind == 'bar']
    after = min(x for x in bars if x > notes[half].x)
    assert after - notes[half].x > gaps[0]


def test_a_new_leading_is_the_systems_laid_at_it():
    m = hymnal.melody(_hymn('Abide with Me'))
    at = engraving.systems(m, 130, _measure, 4, engraving.LEAD_MAX)
    moved = engraving.with_lead(engraving.systems(m, 130, _measure, 4), engraving.LEAD_MAX)
    assert [(s.top, s.words, s.bottom, s.lead) for s in at] == \
        [(s.top, s.words, s.bottom, s.lead) for s in moved]


def test_dashed_tie_carries_across_system_break():
    """A stanza-specific tie (tie2) at a system break carries onto the next
    system's `before` and draws without error."""
    import cairo
    m = hymnal.melody(_hymn('For All the Saints'))
    syss = engraving.systems(m, 100.0, _measure, 5)
    assert any(s.before is not None and s.before.tie2 for s in syss[1:])
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1200, 300))
    for s in syss:
        s.draw(cr, lambda *_a: None, 9)


def test_prepared_table_does_not_alias_packed_and_even():
    m = hymnal.melody(_hymn('Holy, Holy, Holy'))
    prep = engraving.prepare(m, 130.0, _measure, 4)
    packed = engraving.systems_from(prep, even=False)
    xs_before = [[e.x for e in s.events] for s in packed]
    even = engraving.systems_from(prep, even=True)
    assert even
    assert [[e.x for e in s.events] for s in packed] == xs_before
