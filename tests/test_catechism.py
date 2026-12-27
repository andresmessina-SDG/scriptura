"""The Baptist tradition on Today: the 1695 catechism, a question a week,
and the Lord's Day page."""
import datetime
import re

import pytest

import catechism
import genbooks
import sword_bridge
import today_page

THU = datetime.date(2026, 12, 17)
SUN = datetime.date(2026, 12, 20)


class TestTheText:
    def test_all_114_questions_in_order(self):
        qs = catechism.questions()
        assert [q['n'] for q in qs] == list(range(1, 115))

    def test_every_answer_is_whole(self):
        for q in catechism.questions():
            assert q['q'].endswith('?'), q['n']
            assert q['a'][:1].isupper() and q['a'].endswith(('.', '?', '!'))

    def test_the_1695_words_in_modern_type(self):
        q4 = catechism.questions()[3]
        assert q4['q'] == 'What is the Word of God?'
        assert q4['a'] == (
            'The Holy Scriptures of the Old and New Testament are the Word '
            'of God, and the only certain rule of faith and obedience.')
        text = ' '.join(q['q'] + q['a'] for q in catechism.questions())
        assert 'ſ' not in text          # no long s
        assert 'Deerees' not in text and 'baprism' not in text

    def test_every_proof_names_a_book_and_a_place(self):
        import window
        for q in catechism.questions():
            for p in q['proofs'] + catechism.LORDS_DAY_PROOFS:
                assert p['book'] in window.BOOKS, (q['n'], p)
                assert p['chapter'] >= 1 and p['verse'] >= 1
                assert re.fullmatch(r'[\d,– ]*', p['verses'])
        assert sum(len(q['proofs']) for q in catechism.questions()) == 439

    def test_the_confession_is_quoted_as_the_module_has_it(self):
        try:
            raw = genbooks.load_genbook_entry('BaptistConfession1689',
                                                  '/Chapter 22')
        except Exception:
            raw = None
        if not raw:
            pytest.skip('BaptistConfession1689 not installed')
        plain = re.sub(r'<note.*?</note>|<title>.*?</title>|<[^>]+>', '',
                       raw, flags=re.S).replace("'", '’')
        assert catechism.LORDS_DAY_TEXT in re.sub(r'\s+', ' ', plain)


class TestTheWeek:
    START = '2026-12-17'          # a Thursday

    def test_the_first_week_is_the_first_question(self):
        assert catechism.question_for(THU, self.START)['n'] == 1
        assert catechism.question_for(
            datetime.date(2026, 12, 19), self.START)['n'] == 1

    def test_the_question_turns_on_the_lords_day(self):
        assert catechism.question_for(SUN, self.START)['n'] == 2
        assert catechism.question_for(
            SUN + datetime.timedelta(days=6), self.START)['n'] == 2

    def test_after_the_last_question_it_begins_again(self):
        later = SUN + datetime.timedelta(weeks=113)
        assert catechism.question_for(later, self.START)['n'] == 1

    def test_a_missing_or_bad_start_counts_from_this_week(self):
        assert catechism.question_for(THU, None)['n'] == 1
        assert catechism.question_for(THU, 'soon')['n'] == 1
        assert catechism.question_for(THU, '2027-01-01')['n'] == 1

    def test_the_lords_day_opens_its_week(self):
        assert catechism.lords_day_of(THU) == datetime.date(2026, 12, 13)
        assert catechism.lords_day_of(SUN) == SUN


class TestTheBaptistCard:
    @pytest.fixture(autouse=True)
    def no_devotionals(self, monkeypatch):
        monkeypatch.setattr(
            sword_bridge, 'installed_devotional_modules', lambda: [])

    def test_a_weekday_holds_the_weeks_question(self):
        card = today_page.fetch_card(None, 'en', 'baptist', '2026-11-22',
                                     THU)
        assert card.heading == 'For prayer this week'
        assert card.lead == 'What is the Word of God?'
        assert card.source.endswith('Question 4')
        assert [p['book'] for p in card.proofs] == ['2 Timothy', 'Ephesians']
        # the devotional (here, the offer of one) under the question
        assert card.then is not None and card.then.offer

    def test_the_lords_day_opens_on_the_confession(self):
        card = today_page.fetch_card(None, 'en', 'baptist', '2026-11-22',
                                     SUN)
        assert card.heading == 'From the Confession'
        assert card.source.endswith('22.7')
        assert card.then.heading == 'For the household tonight'
        assert card.then.source.endswith('Question 5')

    def test_a_calendar_collect_does_not_reach_a_baptist_page(self):
        card = today_page.fetch_card('anglican:advent1', 'en', 'baptist',
                                     None, THU)
        assert card.heading == 'For prayer this week'

    def test_the_proofs_are_links_in_order(self):
        got = today_page.proof_markup(catechism.questions()[3]['proofs'])
        assert got == ('<a href="0">2 Timothy 3:16</a>  ·  '
                       '<a href="1">Ephesians 2:20</a>')


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: TodayView builds real widgets')


class _Sunday(datetime.date):
    @classmethod
    def today(cls):
        return SUN


class _Monday(datetime.date):
    @classmethod
    def today(cls):
        return cls(2026, 11, 16)


class TestTheLordsDayPage:
    @pytest.fixture
    def page(self, display, monkeypatch):
        import types
        monkeypatch.setattr(today_page, 'datetime', types.SimpleNamespace(
            date=_Sunday, datetime=datetime.datetime,
            timedelta=datetime.timedelta))
        opened, sermons = [], []
        v = today_page.TodayView(
            lambda *a: None, lambda *a: None, lambda *a: None,
            on_write=lambda: None, on_open_ref=lambda *a: opened.append(a),
            on_sermon=lambda: sermons.append(1))
        v.opened, v.sermons = opened, sermons
        return v

    def test_its_title_verse_and_doors(self, page):
        page.populate(('John', 3), 'KJV', baptist=True)
        assert page.is_lords_day
        assert page._passage.get_text() == 'The Lord’s Day'
        assert page._verse.get_visible()
        assert 'Psalm 118:24' in page._verse.get_label()
        assert page._begin_target == ('Psalms', 92, 0)
        assert page._begin_btn.get_label().startswith('Prepare for worship')
        assert page._write_btn._label.get_text() == 'Sermon notes'
        page._write_btn.emit('clicked')
        assert page.sermons == [1]

    def test_a_baptist_weekday_keeps_its_plan_and_shows_the_week(
            self, display, monkeypatch):
        import types
        # Not the real day: on a Sunday this is the Lord's Day page.
        monkeypatch.setattr(today_page, 'datetime', types.SimpleNamespace(
            date=_Monday, datetime=datetime.datetime,
            timedelta=datetime.timedelta))
        v = today_page.TodayView(lambda *a: None, lambda *a: None,
                                 lambda *a: None, on_write=lambda: None)
        v.populate(('John', 3), 'KJV', baptist=True)
        assert v._week.get_visible() or v._mode == 'wide'
        assert v._rail_week.get_visible()
        assert not v._verse.get_visible()
        assert v._write_btn._label.get_text() == 'Write'

    def test_without_the_tradition_the_week_is_not_shown(self, display):
        v = today_page.TodayView(lambda *a: None, lambda *a: None,
                                 lambda *a: None)
        v.populate(('John', 3), 'KJV')
        assert not v._week.get_visible() and not v._rail_week.get_visible()
        assert not v.is_lords_day

    def test_a_proof_opens_its_verse(self, page):
        page.populate(None, None, baptist=True)
        card = today_page.Card(
            heading='From the Confession', body=['…'],
            proofs=catechism.LORDS_DAY_PROOFS)
        page.set_card(card)
        page._card_proofs.emit('activate-link', '3')
        assert page.opened == [('Revelation', 1, 10, None)]

    def test_a_second_section_stands_under_the_first(self, page):
        page.populate(None, None, baptist=True)
        page.set_card(today_page.Card(
            heading='From the Confession', body=['…'],
            then=today_page.Card(heading='For the household tonight',
                                 lead='What is God?', body=['God is…'])))
        assert page._card_more.get_visible()
        assert page._more_heading.get_text() == 'For the household tonight'
        page.clear_card()
        assert not page._card_more.get_visible()


class TestTheWeekLine:
    def test_each_day_says_when_the_lords_day_comes(self):
        assert today_page._week_line(THU) == (
            'The Lord’s Day comes on Sunday, 20 December.')
        assert today_page._week_line(SUN - datetime.timedelta(days=1)) == (
            'The Lord’s Day comes tomorrow.')
        assert 'Christ rose' in today_page._week_line(SUN)
