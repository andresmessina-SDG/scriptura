"""Tests for plan_session.PlanSession — stepping through a plan day."""

from plan_session import PlanSession

DAY = [('Matthew', 12, 22, 12, 50), ('Luke', 7, 36, 8, 3)]


def test_a_passage_opens_at_its_first_verse_and_lights_its_verses():
    s = PlanSession('p', 10, DAY)
    assert s.target() == ('Matthew', 12, 22)
    assert s.lit() == ('Matthew', 12, 22, 50)
    assert s.where() == 'Day 11 · Matthew 12:22–50 · 1 of 2'


def test_the_end_of_a_passage_offers_the_next_by_where_it_opens():
    s = PlanSession('p', 10, DAY)
    assert s.step() == 'next'
    assert s.offer() == 'Next: Luke 7:36 →'
    s.advance()
    assert s.target() == ('Luke', 7, 36)
    assert s.lit() == ('Luke', 7, 36, 0)          # on to the chapter's end


def test_a_passage_over_two_chapters_continues_into_the_second():
    s = PlanSession('p', 10, DAY, index=1, read={0})
    assert s.step() == 'continue'
    assert s.offer() == 'Continue: Luke 8 →'
    s.advance()
    assert s.target() == ('Luke', 8, 0)
    assert s.lit() == ('Luke', 8, 0, 3)
    assert s.step() == 'done'
    assert s.offer() == 'Mark day 11 read'


def test_paging_on_inside_the_passage_is_held_and_elsewhere_is_not():
    s = PlanSession('p', 10, DAY, index=1)
    assert s.holds('Luke', 8)
    assert not s.holds('Luke', 9)
    assert not s.holds('Matthew', 12)
    s.follow(8)
    assert s.lit() == ('Luke', 8, 0, 3)


def test_a_chapter_plan_steps_through_whole_chapters():
    s = PlanSession('p', 2, [('Genesis', 3, 0, 4, 0), ('Psalms', 4, 0, 4, 0)])
    assert s.target() == ('Genesis', 3, 0)
    assert s.lit() == ('Genesis', 3, 0, 0)
    assert s.offer() == 'Continue: Genesis 4 →'
    s.advance()
    assert s.offer() == 'Next: Psalms 4 →'
    s.advance()
    assert s.where() == 'Day 3 · Psalms 4 · 2 of 2'
    assert s.step() == 'done'


def test_a_one_passage_day_names_no_count():
    s = PlanSession('p', 0, [('John', 3, 1, 3, 21)])
    assert s.where() == 'Day 1 · John 3:1–21'


# ── The window's side: following the reader, and letting go ─────────────────

class _Pane:
    def __init__(self, module='KJV'):
        self.lit = 'unset'
        self.module = module
        self.pill = None
        self.on_end = None

    def get_visible(self):
        return True

    def take_foot_pill(self, pill):
        self.pill = pill

    def set_lit_passage(self, lit, on_end=None, on_left=None):
        self.lit = lit
        self.on_end = on_end


class _Pill:
    def __init__(self):
        self.where = None
        self.shown = False

    def show_where(self, text):
        self.where = text

    def dismiss(self):
        self.shown = False


def _window():
    from types import SimpleNamespace
    import window
    win = SimpleNamespace(pane1=_Pane(), pane2=_Pane(), _plan_pill=_Pill(),
                          _plan_session=PlanSession('p', 10, DAY, index=1),
                          _keep_plan_place=lambda: None,
                          _show_bible_for=lambda *_a, **_k: None,
                          _holds=lambda *_a: True)
    for name in ('_on_plan_left', '_end_plan_session', '_light_plan_passage',
                 '_on_plan_end_seen', '_plan_reading_pane'):
        setattr(win, name, getattr(window.BibleWindow, name).__get__(win))
    return win


def test_paging_into_the_passages_next_chapter_carries_the_session():
    win = _window()
    win._on_plan_left('Luke', 8)
    assert win._plan_session.chapter == 8
    assert win.pane1.lit == win.pane2.lit == ('Luke', 8, 0, 3)


def test_going_anywhere_else_ends_the_session_and_lifts_the_veil():
    win = _window()
    win._on_plan_left('Romans', 1)
    assert win._plan_session is None
    assert win.pane1.lit is None and win.pane2.lit is None


def test_a_refused_move_ends_the_session_rather_than_naming_a_passage():
    """A module without the book refuses the move with a toast; a pill
    left naming Genesis over the chapter still on screen would be wrong."""
    import window
    win = _window()
    win._current_loc = ('Matthew', 1)
    win._go_to = lambda book, chapter, verse=None: None      # refused
    win._plan_session = PlanSession('p', 2, [('Genesis', 3, 0, 4, 0)])
    window.BibleWindow._plan_session_go(win)
    assert win._plan_session is None
    assert win.pane1.lit is None


def test_the_pane_holding_the_bible_reads_the_day(monkeypatch):
    """The harmony page in pane 1 and the Bible in pane 2: the pill and the
    end of the passage are pane 2's. In pane 1 the end was never watched,
    so "Next" never came."""
    import content
    monkeypatch.setattr(content, 'is_text_bible', lambda m: m == 'KJV')
    win = _window()
    win.pane1.module = 'GospelHarmony'
    win._light_plan_passage()
    assert win.pane2.pill is win._plan_pill and win.pane1.pill is None
    assert win.pane2.on_end is not None and win.pane1.on_end is None


# ── Where the day was left ──────────────────────────────────────────────────

def test_a_day_taken_up_again_opens_at_its_place():
    s = PlanSession('p', 10, DAY, 1, chapter=8, read={0})
    assert s.target() == ('Luke', 8, 0)


def test_a_day_begun_in_its_middle_still_leads_to_its_start():
    s = PlanSession('p', 0, [('Genesis', 1, 0, 1, 0), ('Matthew', 1, 0, 1, 0),
                             ('Ezra', 1, 0, 1, 0)], 1)
    order = []
    while s.step() != 'done':
        s.advance()
        order.append(s.passage[0])
    assert order == ['Ezra', 'Genesis']


def test_the_day_is_read_in_the_pane_whose_bible_has_the_book(monkeypatch):
    """A Hebrew Bible in the first pane has no Luke; the pill and the light
    went to it all the same, and the day never came to its end."""
    import content
    monkeypatch.setattr(content, 'is_text_bible', lambda _m: True)
    win = _window()
    win._holds = lambda module, _book, _chapter: module == 'KJV'
    win.pane1.module = 'WLC'
    assert win._plan_reading_pane() is win.pane2
