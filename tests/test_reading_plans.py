"""Tests for reading_plans.py — pure-Python plan generation, grouping, and
date math. No GTK / SWORD dependency."""

import datetime
import pytest

import reading_plans
from reading_plans import _expand, _spread


# ── _expand: (book, n) → flat list of (book, chapter) ────────────────────────

def test_expand_single_book():
    assert reading_plans._expand([('Genesis', 3)]) == [
        ('Genesis', 1), ('Genesis', 2), ('Genesis', 3)
    ]


def test_expand_multiple_books():
    result = reading_plans._expand([('Ruth', 2), ('Jonah', 4)])
    assert result == [
        ('Ruth', 1), ('Ruth', 2),
        ('Jonah', 1), ('Jonah', 2), ('Jonah', 3), ('Jonah', 4),
    ]


def test_expand_empty():
    assert reading_plans._expand([]) == []


# ── _spread: distribute N chapters across D days ─────────────────────────────

def test_spread_even_division():
    chapters = [('A', i) for i in range(1, 11)]   # 10 chapters
    days = reading_plans._spread(chapters, 5)
    assert len(days) == 5
    assert all(len(d) == 2 for d in days)
    assert days[0] == [('A', 1), ('A', 2)]
    assert days[4] == [('A', 9), ('A', 10)]


def test_spread_uneven_division_distributes_remainder():
    # 7 chapters across 3 days — sizes should be 2, 2, 3 (last larger).
    chapters = [('A', i) for i in range(1, 8)]
    days = reading_plans._spread(chapters, 3)
    sizes = [len(d) for d in days]
    assert sum(sizes) == 7
    assert sizes == [2, 2, 3]


def test_spread_more_days_than_chapters_pads_empty():
    chapters = [('A', 1), ('A', 2)]
    days = reading_plans._spread(chapters, 5)
    assert len(days) == 5
    assert sum(len(d) for d in days) == 2
    # Some days should be empty when there aren't enough chapters.
    assert any(d == [] for d in days)


def test_spread_single_day_gets_everything():
    chapters = [('A', i) for i in range(1, 11)]
    days = reading_plans._spread(chapters, 1)
    assert days == [chapters]


# ── group_readings: contiguous same-book runs ────────────────────────────────

def test_group_readings_single_chapter():
    assert reading_plans.group_readings([('Genesis', 1)]) == [('Genesis', 1, 1)]


def test_group_readings_contiguous_same_book():
    chapters = [('Genesis', 1), ('Genesis', 2), ('Genesis', 3)]
    assert reading_plans.group_readings(chapters) == [('Genesis', 1, 3)]


def test_group_readings_breaks_on_chapter_gap():
    chapters = [('Genesis', 1), ('Genesis', 2), ('Genesis', 5)]
    assert reading_plans.group_readings(chapters) == [
        ('Genesis', 1, 2),
        ('Genesis', 5, 5),
    ]


def test_group_readings_breaks_on_book_change():
    chapters = [('Genesis', 50), ('Exodus', 1), ('Exodus', 2)]
    assert reading_plans.group_readings(chapters) == [
        ('Genesis', 50, 50),
        ('Exodus', 1, 2),
    ]


def test_group_readings_multiple_streams():
    # Blended-plan day: 4 different books.
    chapters = [
        ('Genesis', 1), ('Genesis', 2),
        ('Isaiah', 1),
        ('Matthew', 1),
        ('Psalms', 1), ('Psalms', 2),
    ]
    assert reading_plans.group_readings(chapters) == [
        ('Genesis', 1, 2),
        ('Isaiah', 1, 1),
        ('Matthew', 1, 1),
        ('Psalms', 1, 2),
    ]


def test_group_readings_empty():
    assert reading_plans.group_readings([]) == []


# ── format_passages: human-readable rendering ────────────────────────────────

def test_format_passages_single_chapter():
    assert reading_plans.format_passages([('Genesis', 1)]) == 'Genesis 1'


def test_format_passages_contiguous_range_uses_dash():
    result = reading_plans.format_passages([('Genesis', 1), ('Genesis', 2), ('Genesis', 3)])
    # Uses en-dash (–) per the implementation.
    assert 'Genesis 1' in result
    assert '–3' in result or '-3' in result   # tolerant: en-dash or hyphen


def test_format_passages_multi_book_uses_separator():
    result = reading_plans.format_passages([('Genesis', 1), ('Matthew', 1)])
    assert 'Genesis 1' in result
    assert 'Matthew 1' in result
    # Multiple groups separated by middle dot · per the implementation.
    assert '·' in result or '|' in result   # tolerant


def test_format_passages_empty_returns_empty_string():
    assert reading_plans.format_passages([]) == ''


# ── passages: chapter runs and part-chapter readings ─────────────────────────

def test_a_run_of_chapters_is_one_passage_with_no_verse():
    assert reading_plans.passages(
        [('Genesis', 1), ('Genesis', 2), ('Matthew', 1)]) == [
        ('Genesis', 1, 0, 2, 0), ('Matthew', 1, 0, 1, 0)]


def test_a_passage_stays_as_it_is():
    day = [('Matthew', 12, 22, 12, 50), ('Luke', 7, 36, 8, 3)]
    assert reading_plans.passages(day) == day


@pytest.mark.parametrize('p,text', [
    (('Genesis', 1, 0, 1, 0), 'Genesis 1'),
    (('Genesis', 1, 0, 3, 0), 'Genesis 1–3'),
    (('Luke', 6, 17, 6, 49), 'Luke 6:17–49'),
    (('Luke', 7, 36, 8, 3), 'Luke 7:36–8:3'),
    (('1 Corinthians', 15, 5, 15, 5), '1 Corinthians 15:5'),
])
def test_passage_text(p, text):
    assert reading_plans.passage_text(p, p[0]) == text


def test_format_passages_names_the_verses_of_a_passage_day():
    assert reading_plans.format_passages(
        [('Matthew', 12, 22, 12, 50), ('Luke', 7, 36, 8, 3)]) == \
        'Matthew 12:22–50 · Luke 7:36–8:3'


def test_a_passage_line_never_breaks_after_a_dash():
    text = reading_plans.unbroken('Mark 3:19–35 · Luke 7:36–8:3')
    assert text == 'Mark 3:19–\u206035 · Luke 7:36–\u20608:3'


# ── The Life of Christ plan ──────────────────────────────────────────────────

LIFE = 'life_of_christ_40_days'


def test_the_life_of_christ_reads_every_section_in_robertsons_order():
    """Forty days, and the sections run 1 to 185, each on one day only."""
    import harmony
    ids = [s['id'] for s in harmony.data()['sections']]
    days = [reading_plans.day_sections(LIFE, i) for i in range(40)]
    assert len(reading_plans.get_plan_days(LIFE)) == 40
    assert all(days)
    assert [sid for day in days for sid in day] == ids


def test_each_account_of_a_days_sections_is_in_its_passages():
    """Every account of every section is read on the section's day."""
    import harmony
    book = {'Matt': 'Matthew', 'Mark': 'Mark', 'Luke': 'Luke',
            'John': 'John', 'Acts': 'Acts', '1Cor': '1 Corinthians'}
    sections = {s['id']: s for s in harmony.data()['sections']}
    for i, day in enumerate(reading_plans.get_plan_days(LIFE)):
        for sid in reading_plans.day_sections(LIFE, i):
            for r in sections[sid]['refs']:
                assert any(
                    p[0] == book[r['book']]
                    and (p[1], p[2]) <= tuple(r['start'])
                    and tuple(r['end']) <= (p[3], p[4])
                    for p in day), (i, sid, r)


def test_a_plan_of_chapters_has_no_harmony_sections():
    assert reading_plans.day_sections('nt_90_days', 0) == []
    assert reading_plans.day_sections(LIFE, 40) == []


def _days_ago(n):
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


# ── today_index: date arithmetic ─────────────────────────────────────────────

def test_today_index_for_today():
    today = datetime.date.today().isoformat()
    assert reading_plans.today_index(today) == 0


def test_today_index_for_yesterday():
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    # If yesterday was the start, today is day index 1.
    assert reading_plans.today_index(yesterday) == 1


def test_today_index_for_future_date_is_negative():
    future = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()
    assert reading_plans.today_index(future) == -5


def test_today_index_invalid_format_returns_zero():
    assert reading_plans.today_index('not a date') == 0
    assert reading_plans.today_index('') == 0


# ── Plan catalog ─────────────────────────────────────────────────────────────

def test_get_plans_returns_all_eight(isolated_plans):
    plans = reading_plans.get_plans()
    assert len(plans) == 8
    ids = {p['id'] for p in plans}
    assert ids == {
        'bible_1_year', 'blended_1_year', 'ot_1_year',
        'nt_90_days', 'life_of_christ_40_days', 'psalms_30_days',
        'proverbs_31_days', 'mcheyne_1_year',
    }


def test_each_plan_has_required_fields():
    for p in reading_plans.get_plans():
        assert 'id' in p
        assert 'name' in p
        assert 'description' in p
        assert 'total_days' in p
        assert p['total_days'] > 0


def test_get_plan_days_returns_correct_length(isolated_plans):
    assert len(reading_plans.get_plan_days('bible_1_year')) == 365
    assert len(reading_plans.get_plan_days('nt_90_days')) == 90
    assert len(reading_plans.get_plan_days('psalms_30_days')) == 30
    assert len(reading_plans.get_plan_days('mcheyne_1_year')) == 365


def test_get_plan_days_unknown_id_returns_empty():
    assert reading_plans.get_plan_days('does_not_exist') == []


def test_blended_plan_reads_each_chapter_once():
    """The blended plan's four streams must partition the canon — no book
    read twice. Regression: Psalms/Proverbs once appeared in both the
    Gen–Song stream and their own stream."""
    from collections import Counter
    flat = [ch for day in reading_plans.get_plan_days('blended_1_year')
            for ch in day]
    assert len(flat) == 1189  # whole Bible, exactly once
    assert max(Counter(flat).values()) == 1


# ── Progress persistence ─────────────────────────────────────────────────────

@pytest.fixture
def isolated_plans(tmp_path, monkeypatch):
    """Redirect the persistence file and reset module cache."""
    monkeypatch.setattr(reading_plans, '_FILE', str(tmp_path / 'reading_plans.json'))
    monkeypatch.setattr(reading_plans, '_cache', None)
    return tmp_path


def test_set_and_get_active_plan(isolated_plans):
    reading_plans.set_start_date('nt_90_days', '2026-01-01')
    plan_id, start = reading_plans.get_active()
    assert plan_id == 'nt_90_days'
    assert start == '2026-01-01'


def test_set_start_date(isolated_plans):
    reading_plans.set_start_date('nt_90_days', '2026-01-01')
    plan_id, start = reading_plans.get_active()
    assert plan_id == 'nt_90_days'
    assert start == '2026-01-01'


def test_set_day_done_and_get_completed(isolated_plans):
    reading_plans.set_day_done('nt_90_days', 0, True)
    reading_plans.set_day_done('nt_90_days', 5, True)
    reading_plans.set_day_done('nt_90_days', 12, True)
    assert reading_plans.get_completed('nt_90_days') == {0, 5, 12}


def test_set_day_done_can_unset(isolated_plans):
    reading_plans.set_day_done('nt_90_days', 0, True)
    reading_plans.set_day_done('nt_90_days', 0, False)
    assert reading_plans.get_completed('nt_90_days') == set()


def test_get_completed_unknown_plan_returns_empty(isolated_plans):
    assert reading_plans.get_completed('unknown_plan') == set()


def test_mark_done_through_marks_range_and_preserves_later(isolated_plans):
    reading_plans.set_day_done('nt_90_days', 40, True)   # a later day, already done
    result = reading_plans.mark_done_through('nt_90_days', 5)
    assert result == {0, 1, 2, 3, 4, 5, 40}
    assert reading_plans.get_completed('nt_90_days') == {0, 1, 2, 3, 4, 5, 40}


def test_mark_done_through_is_idempotent(isolated_plans):
    reading_plans.mark_done_through('nt_90_days', 5)
    assert reading_plans.mark_done_through('nt_90_days', 5) == {0, 1, 2, 3, 4, 5}


def test_reset_progress_clears_start_and_completed(isolated_plans):
    reading_plans.set_start_date('nt_90_days', '2026-01-01')
    reading_plans.mark_done_through('nt_90_days', 5)
    reading_plans.reset_progress('nt_90_days')
    _, start = reading_plans.get_active()
    assert start is None                                   # un-started
    assert reading_plans.get_completed('nt_90_days') == set()  # progress wiped


def test_the_blended_description_promises_only_what_it_delivers():
    """Psalms/Proverbs is 181 chapters over 365 days, so _spread leaves
    that stream silent on 184 of them and all four speak on 95. The
    description used to say "Four daily readings", which was the promise
    readers picked the plan for."""
    desc = next(p['description'] for p in reading_plans.get_plans()
                if p['id'] == 'blended_1_year')
    days = reading_plans.get_plan_days('blended_1_year')
    assert min(len(d) for d in days) < 4      # the promise cannot hold
    assert 'Four daily readings' not in desc


# ── plan_anchor: which day is it, once ───────────────────────────────────────
# One definition shared by the Today page and the plan panel. They disagreed:
# a plan whose dates had run out read "Plan complete" over "2 of 30 days read".

def test_anchor_inside_the_schedule_is_the_date_s_own_day(isolated_plans):
    reading_plans.set_start_date('psalms_30_days',
                                 _days_ago(4))
    assert reading_plans.plan_anchor('psalms_30_days', _days_ago(4), 30) == (4, False)


def test_anchor_inside_the_schedule_ignores_what_was_read(isolated_plans):
    reading_plans.set_day_done('psalms_30_days', 0, True)
    reading_plans.set_day_done('psalms_30_days', 4, True)
    # The day is the day: a reader keeping up sees the date's reading whether
    # or not it is already ticked.
    assert reading_plans.plan_anchor('psalms_30_days', _days_ago(4), 30) == (4, False)


def test_a_lapsed_schedule_offers_the_earliest_unread_day(isolated_plans):
    for day in (0, 1):
        reading_plans.set_day_done('psalms_30_days', day, True)
    anchor, finished = reading_plans.plan_anchor(
        'psalms_30_days', _days_ago(56), 30)
    assert (anchor, finished) == (2, False)


def test_a_lapsed_schedule_picks_up_at_the_gap(isolated_plans):
    for day in (0, 1, 5, 6):
        reading_plans.set_day_done('psalms_30_days', day, True)
    assert reading_plans.plan_anchor('psalms_30_days', _days_ago(56), 30)[0] == 2


def test_finished_means_read_not_expired(isolated_plans):
    for day in range(30):
        reading_plans.set_day_done('psalms_30_days', day, True)
    assert reading_plans.plan_anchor('psalms_30_days', _days_ago(56), 30) == (29, True)


def test_a_plan_not_yet_begun_anchors_on_its_first_day(isolated_plans):
    future = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()
    assert reading_plans.plan_anchor('psalms_30_days', future, 30) == (0, False)


def test_an_empty_plan_is_never_finished(isolated_plans):
    assert reading_plans.plan_anchor('psalms_30_days', _days_ago(1), 0) == (0, False)


# ── Carry on from the first unread day ───────────────────────────────────────
# A missed or lapsed plan moves its dates and keeps what was read. Reset stays
# the only thing that wipes it.

def test_a_plan_lapses_when_its_dates_run_out_unread(isolated_plans):
    assert not reading_plans.lapsed('psalms_30_days', _days_ago(4), 30)
    assert reading_plans.lapsed('psalms_30_days', _days_ago(56), 30)
    for day in range(30):
        reading_plans.set_day_done('psalms_30_days', day, True)
    assert not reading_plans.lapsed('psalms_30_days', _days_ago(56), 30)


def test_carrying_on_makes_today_the_first_unread_day(isolated_plans):
    reading_plans.set_start_date('psalms_30_days', _days_ago(56))
    for day in (0, 1, 5):
        reading_plans.set_day_done('psalms_30_days', day, True)
    reading_plans.carry_on('psalms_30_days')
    _plan, start = reading_plans.get_active()
    assert start == _days_ago(2)
    assert reading_plans.get_completed('psalms_30_days') == {0, 1, 5}
    assert reading_plans.plan_anchor('psalms_30_days', start, 30) == (2, False)
    assert not reading_plans.lapsed('psalms_30_days', start, 30)


# ── Undo ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('act', [
    lambda pid: reading_plans.reset_progress(pid),
    lambda pid: reading_plans.mark_done_through(pid, 9)])
def test_a_plan_comes_back_as_it_was(isolated_plans, act):
    pid = 'psalms_30_days'
    reading_plans.set_start_date(pid, _days_ago(9))
    for day in (0, 2):
        reading_plans.set_day_done(pid, day, True)
    saved = reading_plans.progress(pid)
    act(pid)
    assert reading_plans.progress(pid) != saved
    reading_plans.restore_progress(pid, saved)
    reading_plans._cache = None             # as a next launch reads it
    assert reading_plans.progress(pid) == saved
    assert reading_plans.get_completed(pid) == {0, 2}


# ── The cut ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('pid,least,most', [
    ('bible_1_year', 7, 14), ('ot_1_year', 5, 12), ('nt_90_days', 7, 13),
    ('blended_1_year', 7, 14), ('psalms_30_days', 5, 10)])
def test_the_days_of_a_plan_are_of_a_length(isolated_plans, pid, least, most):
    """By chapters alone the Bible in a Year ran from 3 minutes to 27."""
    took = [reading_plans.minutes(d) for d in reading_plans.get_plan_days(pid)]
    assert least <= min(took) and max(took) <= most


@pytest.mark.parametrize('pid,books', [
    ('bible_1_year', reading_plans._OT + reading_plans._NT),
    ('ot_1_year', reading_plans._OT), ('nt_90_days', reading_plans._NT)])
def test_a_cut_plan_reads_every_chapter_once_in_order(
        isolated_plans, pid, books):
    assert [c for day in reading_plans.get_plan_days(pid) for c in day] \
        == _expand(books)


_PINNED = {
    'bible_1_year': 'cd00cb168884',
    'blended_1_year': '1a82cb0e16e7',
    'ot_1_year': '1c6ec27e20fa',
    'nt_90_days': 'e1342993356d',
    'mcheyne_1_year': 'b7b01964058c',
    'psalms_30_days': 'fd6a343ef15e',
    'life_of_christ_40_days': '05c9efe73e7d',
}


def test_the_cuts_stay_where_they_are(isolated_plans):
    """The days read are stored by number, so moving a cut would put other
    chapters under them. If this fails the cut has changed: give it a new
    `_CUT`, and keep this one in `_old_days`."""
    import hashlib
    import json
    got = {pid: hashlib.sha256(json.dumps(
        reading_plans.get_plan_days(pid)).encode()).hexdigest()[:12]
        for pid in _PINNED}
    assert got == _PINNED


def test_a_plan_begun_before_the_cut_keeps_its_days(isolated_plans):
    old = _spread(_expand(reading_plans._NT), 90)
    reading_plans.set_start_date('nt_90_days', _days_ago(3))
    assert reading_plans.get_plan_days('nt_90_days') == old
    reading_plans.set_day_done('nt_90_days', 0, True)
    reading_plans.keep_place('nt_90_days', 1, 0, 4, ())
    reading_plans.carry_on('nt_90_days')
    assert reading_plans.get_plan_days('nt_90_days') == old
    reading_plans.reset_progress('nt_90_days')
    assert reading_plans.get_plan_days('nt_90_days') != old


def test_mcheyne_reads_the_old_testament_once_and_the_new_twice(
        isolated_plans):
    """Verse by verse, as his calendar has it: some days end mid-chapter."""
    from collections import Counter
    verses = {(b, c): n[1] for b, chs in reading_plans._lengths().items()
              for c, n in enumerate(chs, 1)}
    seen = Counter()
    for day in reading_plans.get_plan_days('mcheyne_1_year'):
        for book, c, v, c2, v2 in day:
            for ch in range(c, c2 + 1):
                last = verses[book, ch]
                hi = v2 if ch == c2 and v2 else last
                assert hi <= last
                for n in range(v if ch == c and v else 1, hi + 1):
                    seen[book, ch, n] += 1
    twice = {b for b, _n in reading_plans._NT} | {'Psalms'}
    assert len(seen) == sum(verses.values())
    assert all(n == (2 if ref[0] in twice else 1) for ref, n in seen.items())


def test_the_psalms_go_by_the_prayer_books_days(isolated_plans):
    days = reading_plans.get_plan_days('psalms_30_days')
    assert all(len(day) == 2 for day in days)
    assert days[0] == [('Psalms', 1, 0, 5, 0), ('Psalms', 6, 0, 8, 0)]
    assert reading_plans.format_passages(days[0]) == 'Psalms 1–8'
    assert reading_plans.portion_name('psalms_30_days', days[0], 1) == 'Evening'


@pytest.mark.parametrize('first', ['2026-12-27', '2027-02-10', '2027-04-01'])
def test_proverbs_follows_the_date(isolated_plans, first):
    day = datetime.date.fromisoformat(first)
    days = reading_plans._proverbs_by_date(day)
    read = []
    for readings in days:
        assert readings[0] == ('Proverbs', day.day)
        read += [c for _b, c in readings]
        day += datetime.timedelta(days=1)
    assert sorted(read) == list(range(1, 32))


# ── Where a plan stands ──────────────────────────────────────────────────────

def _today():
    return datetime.date.today()


def _begin(pid, days_ago, done=(), **kw):
    reading_plans.begin(pid, _today() - datetime.timedelta(days=days_ago), **kw)
    for day in done:
        reading_plans.set_day_done(pid, day, True)


def test_a_day_read_leads_to_the_next(isolated_plans):
    _begin('nt_90_days', 2, (0, 1, 2, 3))
    assert reading_plans.standing('nt_90_days') == (2, 'read', 0, 4, 4)


def test_missed_days_are_counted_and_not_marked(isolated_plans):
    _begin('nt_90_days', 5, (0, 2))
    now = reading_plans.standing('nt_90_days')
    assert (now.day, now.state, now.missed, now.carry) == (5, 'due', 3, 1)
    reading_plans.carry_on('nt_90_days')
    now = reading_plans.standing('nt_90_days')
    assert (now.day, now.state, now.missed) == (1, 'due', 0)
    assert reading_plans.get_completed('nt_90_days') == {0, 2}


def test_a_plan_can_wait_for_its_first_day(isolated_plans):
    _begin('nt_90_days', -4)
    assert reading_plans.standing('nt_90_days').state == 'waiting'


def test_proverbs_is_not_moved_off_its_dates(isolated_plans):
    _begin('proverbs_31_days', 3)
    assert reading_plans.standing('proverbs_31_days').missed == 3
    assert not reading_plans.can_carry_on('proverbs_31_days')


def test_a_finished_plan_keeps_its_dates(isolated_plans):
    _begin('psalms_30_days', 29, range(30))
    assert reading_plans.standing('psalms_30_days').state == 'finished'
    assert reading_plans.ran('psalms_30_days') == (
        _today() - datetime.timedelta(days=29), _today())
    reading_plans.set_day_done('psalms_30_days', 4, False)
    assert reading_plans.ran('psalms_30_days')[1] is None


# ── Two at once ──────────────────────────────────────────────────────────────

def test_two_plans_run_side_by_side(isolated_plans):
    _begin('nt_90_days', 0)
    _begin('psalms_30_days', 0)
    assert reading_plans.running() == ['nt_90_days', 'psalms_30_days']
    _begin('ot_1_year', 0, instead_of='nt_90_days')
    assert reading_plans.running() == ['ot_1_year', 'psalms_30_days']
    reading_plans.put_away('ot_1_year')
    assert reading_plans.running() == ['psalms_30_days']


def test_a_plan_put_away_keeps_its_days(isolated_plans):
    _begin('nt_90_days', 1, (0,))
    reading_plans.put_away('nt_90_days')
    assert reading_plans.running() == []
    reading_plans.take_up('nt_90_days')
    assert reading_plans.running() == ['nt_90_days']
    assert reading_plans.get_completed('nt_90_days') == {0}


def test_a_finished_plan_gives_up_the_lead(isolated_plans):
    _begin('psalms_30_days', 0)
    _begin('nt_90_days', 0)
    reading_plans.mark_done_through('psalms_30_days', 29)
    assert reading_plans.running() == ['nt_90_days', 'psalms_30_days']


def test_undo_gives_a_plan_its_place_back(isolated_plans):
    _begin('nt_90_days', 0)
    _begin('psalms_30_days', 0)
    saved = reading_plans.progress('nt_90_days')
    reading_plans.reset_progress('nt_90_days')
    assert reading_plans.running() == ['psalms_30_days']
    reading_plans.restore_progress('nt_90_days', saved)
    assert reading_plans.running() == ['nt_90_days', 'psalms_30_days']


# ── The place in the day ─────────────────────────────────────────────────────

def test_a_day_opens_where_it_was_left(isolated_plans):
    _begin('mcheyne_1_year', 0)
    assert reading_plans.day_place('mcheyne_1_year', 0) == (0, None, set())
    reading_plans.keep_place('mcheyne_1_year', 0, 2, 1, {0, 1})
    reading_plans._cache = None
    assert reading_plans.day_place('mcheyne_1_year', 0) == (2, 1, {0, 1})
    assert reading_plans.day_place('mcheyne_1_year', 1) == (0, None, set())
    reading_plans.set_day_done('mcheyne_1_year', 0, True)
    assert reading_plans.day_place('mcheyne_1_year', 0) == (0, None, set())


@pytest.mark.parametrize('run', [
    {'day': 0, 'read': 'x', 'at': [9, 9]}, {'day': 0, 'read': [77], 'at': 3},
    {'day': 0, 'at': [0, 400]}, 'junk'])
def test_a_damaged_place_is_no_place(isolated_plans, run):
    _begin('mcheyne_1_year', 0)
    reading_plans._load()['runs'] = {'mcheyne_1_year': run}
    assert reading_plans.day_place('mcheyne_1_year', 0) == (0, None, set())


# ── Plans of the reader's own ────────────────────────────────────────────────

def test_an_own_plan_runs_between_its_dates(isolated_plans):
    first = datetime.date(2027, 1, 4)                   # a Monday
    days = reading_plans.outline(['Mark', 'Romans'], first,
                                 datetime.date(2027, 1, 17), {6})
    assert len(days) == 12
    assert [c for d in days for c in d] == _expand(
        [('Mark', 16), ('Romans', 16)])
    pid = reading_plans.add_own('Two books', ['Romans', 'Mark'], days, {6})
    assert reading_plans.get_plan_days(pid) == days
    reading_plans.begin(pid, first)
    dates = reading_plans.day_dates(pid)
    assert dates[5:7] == [datetime.date(2027, 1, 9), datetime.date(2027, 1, 11)]
    assert reading_plans.plan_name(pid) == 'Two books'


def test_an_own_plan_has_no_empty_days(isolated_plans):
    days = reading_plans.outline(['Jude', 'Philemon'], _today(),
                                 _today() + datetime.timedelta(days=30))
    assert len(days) == 2


def test_a_day_off_asks_for_nothing(isolated_plans):
    off = {_today().weekday()}
    first = _today() - datetime.timedelta(days=2)
    days = reading_plans.outline(['Mark'], first,
                                 first + datetime.timedelta(days=9), off)
    pid = reading_plans.add_own('Mark', ['Mark'], days, off)
    reading_plans.begin(pid, first)
    reading_plans.set_day_done(pid, 0, True)
    now = reading_plans.standing(pid)
    assert (now.state, now.day, now.missed) == ('rest', 2, 1)
    reading_plans.carry_on(pid)
    now = reading_plans.standing(pid)
    assert (now.state, now.day, now.missed) == ('rest', 1, 0)


def test_the_index_counts_reading_days_only():
    for off in ({6}, {0, 3}, {5, 6}):
        for ago in range(40):
            first = _today() - datetime.timedelta(days=ago)
            by_hand = sum((first + datetime.timedelta(days=n)).weekday()
                          not in off for n in range(ago + 1)) - 1
            assert reading_plans.today_index(first.isoformat(), off) == by_hand


def test_a_deleted_plan_can_come_back(isolated_plans):
    days = reading_plans.outline(['Mark'], _today(), _today())
    pid = reading_plans.add_own('Mark', ['Mark'], days)
    reading_plans.begin(pid, _today())
    saved = reading_plans.progress(pid)
    reading_plans.delete_own(pid)
    assert reading_plans.running() == [] and not reading_plans.is_own(pid)
    reading_plans.restore_progress(pid, saved)
    assert reading_plans.running() == [pid]


@pytest.mark.parametrize('own', [
    'x', {'own-1': None}, {'own-1': {'name': 'a', 'books': ['Mark'],
                                     'sizes': [3], 'off': []}},
    {'own-1': {'name': 'a', 'books': ['Nowhere'], 'sizes': [], 'off': []}}])
def test_a_damaged_own_plan_is_left_out(isolated_plans, own):
    reading_plans._load().update(own=own, plan_id='own-1',
                                 start_dates={'own-1': '2026-01-01'})
    assert reading_plans.running() == []
    assert len(reading_plans.get_plans()) == 8


def test_undo_keeps_a_plan_begun_since(isolated_plans):
    today = datetime.date.today()
    reading_plans.begin('bible_1_year', today)
    saved = reading_plans.progress('bible_1_year')
    reading_plans.put_away('bible_1_year')
    reading_plans.begin('nt_90_days', today)
    reading_plans.restore_progress('bible_1_year', saved)
    assert reading_plans.running() == ['bible_1_year', 'nt_90_days']


def test_undo_gives_a_replaced_plan_its_place_back(isolated_plans):
    today = datetime.date.today()
    reading_plans.begin('bible_1_year', today)
    saved = reading_plans.progress('nt_90_days')
    reading_plans.begin('nt_90_days', today, 'bible_1_year')
    reading_plans.restore_progress('nt_90_days', saved)
    assert reading_plans.running() == ['bible_1_year']


def test_a_plan_with_days_read_and_no_dates_is_taken_up(isolated_plans):
    """An older Scriptura kept the days read of a plan whose dates it had
    cleared."""
    reading_plans.mark_done_through('nt_90_days', 4)
    reading_plans.take_up('nt_90_days')
    assert reading_plans.running() == ['nt_90_days']
    assert reading_plans.standing('nt_90_days').day == 5


def test_a_plan_read_before_its_first_day_goes_on(isolated_plans):
    reading_plans.begin('nt_90_days',
                        datetime.date.today() + datetime.timedelta(days=3))
    reading_plans.set_day_done('nt_90_days', 0, True)
    now = reading_plans.standing('nt_90_days')
    assert (now.state, now.day) == ('waiting', 1)


@pytest.mark.parametrize('days', [900, 1000, 1150])
def test_nearly_as_many_days_as_chapters_is_cut_near_the_even_line(days):
    """The search used to widen to every chapter here, and the page that
    makes a plan stood still for a second at each change."""
    sizes = [reading_plans.words([c]) for c in
             _expand(reading_plans._CHAPTERS)]
    cut = reading_plans._cut(sizes, days)
    assert len(cut) == days and min(cut) == 1 and sum(cut) == len(sizes)
    taken = [sum(sizes[sum(cut[:i]):sum(cut[:i + 1])]) for i in range(days)]
    assert max(taken) == max(sizes)         # no day beats Psalm 119's
