"""The Anglican office on Today: the 1662 Psalter and the 1871 Lessons."""
import datetime

import pytest

import church_year
import lectionary
import today_page


def refs(lessons):
    return [f'{lesson["book"]} {lesson["ref"]}'.strip() for lesson in lessons]


def day(s):
    return datetime.date.fromisoformat(s)


class TestTheTable:
    def test_every_day_has_four_lessons(self):
        days = lectionary._data()['days']
        assert len(days) == 366
        for key, row in days.items():
            assert len(row) == 4, key
            for lesson in row:
                assert lesson['chapter'] >= 1 and lesson['verse'] >= 1, key

    def test_to_verse_stops_before_it(self):
        # "Isaiah 30 to v. 27" (Advent 4): the next lesson opens at 27.
        sundays = lectionary._data()['sundays']
        assert refs(sundays['advent4'][:1]) == ['Isaiah 30:1–26']

    def test_cells_the_scan_put_right(self):
        days = lectionary._data()['days']
        # The transcription had Ezekiel for thirteen days of Jeremiah.
        assert refs(days['08-11'][:1]) == ['Jeremiah 7:1–16']
        assert refs(days['01-01'][:1]) == ['Genesis 17:9–27']
        assert refs(days['10-18'][2:3]) == ['Sirach 38:1–14']

    def test_a_lesson_in_two_places(self):
        assert refs(lectionary._data()['days']['06-17'][2:3]) == ['Ezra 1, 3']

    def test_one_chapter_books_have_no_number(self):
        assert refs(lectionary._data()['days']['10-04'][2:3]) == ['Obadiah']

    def test_apocrypha_is_marked(self):
        first = lectionary._data()['days']['11-18'][0]
        assert first['apocrypha'] and first['book'] == 'Baruch'
        assert 'apocrypha' not in lectionary._data()['days']['11-19'][0]


class TestWhichLessons:
    def test_a_weekday_reads_the_calendar(self):
        assert refs(lectionary.lessons(day('2026-12-17'), False)) == [
            'Isaiah 49:1–12', 'Revelation 1']

    def test_a_sunday_has_its_own_first_lessons(self):
        # Advent 3, 2026: the Sunday's Isaiah, the Calendar's second lesson.
        calendar = lectionary._data()['days']['12-13']
        assert refs(lectionary.lessons(day('2026-12-13'), False)) == [
            'Isaiah 25', refs(calendar[1:2])[0]]

    def test_advent_sunday_wins_over_st_andrew(self):
        # 30 November 2025 is Advent Sunday and St Andrew's day.
        assert refs(lectionary.lessons(day('2025-11-30'), False))[0] == \
            'Isaiah 1'

    def test_another_sunday_gives_way_to_the_holy_day(self):
        # 21 December 2025: Advent 4 and St Thomas; the holy day's lessons.
        assert refs(lectionary.lessons(day('2025-12-21'), False)) == [
            'Job 42:1–6', 'John 20:19–23']

    def test_moveable_holy_days(self):
        good_friday = church_year.easter_gregorian(2027) \
            - datetime.timedelta(days=2)
        assert refs(lectionary.lessons(good_friday, True)) == [
            'Isaiah 52:13–53:12', '1 Peter 2']

    def test_sunday_next_before_advent(self):
        assert refs(lectionary.lessons(day('2027-11-21'), False))[0] == \
            'Ecclesiastes 11–12'


class TestPsalms:
    def test_by_the_day_of_the_month(self):
        psalms, proper = lectionary.psalms(day('2026-12-17'), False)
        assert [p['psalm'] for p in psalms] == [86, 87, 88] and not proper

    def test_the_31st_reads_the_30th(self):
        assert lectionary.psalms(day('2026-12-31'), True) == \
            lectionary.psalms(day('2026-12-30'), True)
        assert lectionary.psalter_day(day('2026-12-31')) == 30

    def test_psalm_119_in_sections(self):
        psalms, _proper = lectionary.psalms(day('2026-12-25'), False)
        assert _proper      # Christmas: proper psalms
        psalms, _proper = lectionary.psalms(day('2027-01-25'), False)
        assert psalms == [{'psalm': 119, 'from': 33, 'to': 72}]

    def test_proper_psalms(self):
        easter = church_year.easter_gregorian(2027)
        psalms, proper = lectionary.psalms(easter, True)
        assert proper and [p['psalm'] for p in psalms] == [113, 114, 118]


class TestOnThePage:
    def test_titles(self):
        title = today_page.psalms_title
        assert title([{'psalm': 75}, {'psalm': 76}, {'psalm': 77}]) == \
            'Psalms 75–77'
        assert title([{'psalm': 78}]) == 'Psalm 78'
        assert title([{'psalm': 119, 'from': 1, 'to': 32}]) == \
            'Psalm 119:1–32'
        assert title([{'psalm': 19}, {'psalm': 45}, {'psalm': 85}]) == \
            'Psalms 19, 45, 85'

    def test_apocrypha_links_only_with_a_bible_that_holds_it(self):
        lesson = {'book': 'Sirach', 'chapter': 1, 'verse': 1,
                  'ref': '1:1–13', 'apocrypha': True}
        plain = today_page.lessons_markup([lesson])
        assert '<a ' not in plain and 'Ecclesiasticus 1:1' in plain
        assert '(Apocrypha)' in plain
        linked = today_page.lessons_markup([dict(lesson, module='KJVA')])
        assert linked.startswith('<a href="0">Ecclesiasticus')

    def test_sunday_designation_under_a_feast(self):
        assert church_year.sunday_designation(
            day('2025-11-30'), 'anglican')[0] == 'anglican:advent1'


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: TodayView builds real widgets')


@pytest.fixture
def display_page(display):
    return today_page.TodayView(lambda *a: None, lambda *a: None,
                                lambda *a: None)


class TestTheOfficePage:
    @pytest.fixture
    def page(self, display):
        opened = []
        v = today_page.TodayView(
            lambda *a: None, lambda *a: None, lambda *a: None,
            on_write=lambda: None, on_open_ref=lambda *a: opened.append(a))
        v.opened = opened
        return v

    def test_office_takes_the_title_and_begin(self, page):
        office = today_page.fetch_office(day('2026-12-17'), 9)
        page.populate(None, None, office=office)
        assert page.is_office
        assert page._kicker.get_text() == \
            'Morning Prayer \u00b7 The Seventeenth Day'
        assert page._hero_parts == ['Psalms 86\u201388']
        assert page._begin_target == ('Psalms', 86, 0)
        assert page._begin_btn.get_label() == 'Begin Morning Prayer'
        assert 'Isaiah 49:1\u201312' in page._verse.get_label()

    def test_a_lesson_opens(self, page):
        office = today_page.fetch_office(day('2026-12-17'), 9)
        page.populate(None, None, office=office)
        page._verse.emit('activate-link', '1')
        assert page.opened == [('Revelation', 1, 1, None)]

    def test_evening_from_four(self):
        office = today_page.fetch_office(day('2026-12-17'), 16)
        assert office['evening']
        assert [p['psalm'] for p in office['psalms']] == [89]


def mass(s):
    m = lectionary.mass(day(s))
    return m and (f'{m["epistle"]["book"]} {m["epistle"]["ref"]}',
                  f'{m["gospel"]["book"]} {m["gospel"]["ref"]}')


class TestTheMass:
    def test_a_sunday(self):
        assert mass('2026-12-13') == ('Philippians 4:4–7',
                                      'John 1:19–28')

    def test_a_feria_reads_the_sundays_mass(self):
        assert mass('2026-12-15') == mass('2026-12-13')

    def test_ember_days_have_their_own(self):
        assert mass('2026-12-16')[1] == 'Luke 1:26–38'      # Advent
        assert mass('2027-09-22')[1] == 'Mark 9:16–28'      # September
        assert mass('2027-09-21') != mass('2027-09-22')

    def test_good_friday_and_holy_saturday_have_no_mass(self):
        assert mass('2027-03-26') is None and mass('2027-03-27') is None

    def test_lent_and_easter_week(self):
        assert mass('2027-02-10')[1] == 'Matthew 6:16–21'     # Ash Wed.
        assert mass('2027-03-29')[1] == 'Luke 24:13–35'       # Easter Mon.

    def test_a_feast_takes_a_second_class_sunday(self):
        # 6 Aug 2028 is a Sunday: the Transfiguration, not Pentecost 10.
        assert mass('2028-08-06')[1] == 'Matthew 17:1–9'

    def test_a_first_class_sunday_keeps_its_own(self):
        # 19 Mar 2028 is Lent 3 and St Joseph's day.
        assert mass('2028-03-19')[1] == 'Luke 11:14–28'

    def test_extra_sundays_after_pentecost_read_the_epiphany_masses(self):
        assert mass('2027-11-07')[1] == 'Matthew 13:24–30'    # Epi. 5
        assert mass('2027-11-21')[1] == 'Matthew 24:15–35'    # the last

    def test_every_day_of_three_years_has_one_or_is_good_friday_eve(self):
        for i in range(3 * 366):
            x = day('2026-01-01') + datetime.timedelta(days=i)
            easter = church_year.easter_gregorian(x.year)
            if (x - easter).days in (-2, -1):
                assert lectionary.mass(x) is None
            else:
                assert lectionary.mass(x)['gospel']['verse'] >= 1, x

    def test_references_are_clean(self):
        for m in (lectionary._missal()['tempora'] | lectionary._missal()['sancti']).values():
            for lesson in (m['epistle'], m['gospel']):
                if lesson:
                    assert ': ' not in lesson['ref'] and ';' not in lesson['ref']

    def test_daniel_13_is_deuterocanon(self):
        m = lectionary._missal()['tempora']['Quad3-6']['epistle']
        assert m['book'] == 'Daniel' and m['deuterocanon']


class TestTheMassPage:
    def test_title_epistle_and_door(self, display_page):
        view = display_page
        view.populate(None, None, office=today_page.fetch_mass(
            day('2026-12-13'), 'en'))
        assert view.is_office
        assert view._kicker.get_text() == 'Holy Mass'
        assert view._hero_parts == ['John 1:19–28']
        assert view._begin_target == ('John', 1, 19)
        assert view._begin_btn.get_label() == 'Read the Gospel'
        assert 'Philippians 4:4' in view._verse.get_label()

    def test_the_douay_offer_only_in_english_and_only_when_missing(
            self, display_page, monkeypatch):
        import content
        monkeypatch.setattr(content, 'text_bible_names', lambda: ['KJV'])
        assert today_page.fetch_mass(day('2026-12-13'), 'en')['offer_bible']
        assert not today_page.fetch_mass(day('2026-12-13'), 'es')['offer_bible']
        monkeypatch.setattr(content, 'text_bible_names',
                            lambda: ['KJV', 'DRC'])
        got = today_page.fetch_mass(day('2026-12-13'), 'en')
        assert not got['offer_bible'] and got['gospel']['module'] == 'DRC'


class TestTheLiturgy:
    def test_the_days_own_reading_comes_first(self):
        got = lectionary.liturgy(day('2026-12-17'), False)
        assert got['gospels'][0]['book'] == 'Mark'
        assert got['epistles'][0]['ref'] == '7:1–6'

    def test_the_old_calendar_reads_another_saint(self):
        new = lectionary.liturgy(day('2026-12-17'), False)
        old = lectionary.liturgy(day('2026-12-17'), True)
        assert new['epistles'][0] == old['epistles'][0]
        assert new['gospels'] != old['gospels']

    def test_a_feast_adds_a_second_gospel(self):
        got = lectionary.liturgy(day('2026-12-20'), False)
        assert [g['ref'] for g in got['gospels']] == ['1:1–25',
                                                       '9:33–41']

    def test_a_short_letter_has_no_chapter_in_its_reference(self):
        got = lectionary.liturgy(day('2027-03-11'), False)
        jude = [e for e in got['epistles'] if e['book'] == 'Jude'][0]
        assert (jude['chapter'], jude['verse']) == (1, 11)

    def test_a_day_without_the_liturgy_or_outside_the_table_has_none(self):
        assert lectionary.liturgy(day('2026-03-03'), False) is None
        assert lectionary.liturgy(day('2099-01-01'), False) is None

    def test_every_reading_parses(self):
        for table in lectionary._orthodox().values():
            for items in table.values():
                for item in items:
                    lesson = lectionary._liturgy_lesson(item[1:])
                    assert lesson['verse'] >= 1


class TestTheLiturgyPage:
    def test_title_epistles_and_the_second_gospel(self, display_page):
        view = display_page
        view.populate(None, None, office=today_page.fetch_liturgy(
            day('2026-12-20'), False))
        assert view._kicker.get_text() == 'The Divine Liturgy'
        assert view._hero_parts == ['Matthew 1:1–25']
        assert view._begin_target == ('Matthew', 1, 1)
        assert [p['ref'] for p in view._verse._proofs] == [
            '11:9–10, 32–40', '10:32–38', '9:33–41']
        assert 'Add the Douay' not in view._verse.get_label()


class TestReviewFixes:
    def test_corpus_christi_and_the_sacred_heart_stand_before_a_fixed_feast(self):
        assert mass('2038-06-24')[1] == 'John 6:56–59'
        assert mass('2033-06-24')[1] != 'Luke 1:57–68'

    def test_a_feast_on_passion_saturday_is_kept(self):
        assert mass('2051-03-25')[1] == 'Luke 1:26–38'

    def test_the_immaculate_conception_stands_before_advent_two(self):
        assert mass('2024-12-08')[1] == 'Luke 1:26–28'

    def test_collect_key_of_a_nativity_sunday_is_the_count_of_sundays(self):
        assert church_year.collect_key(day('2026-12-13'), 'orthodox') \
            == 'orthodox:pentecost28'
        import collects
        assert collects.collect_for('orthodox:pentecost28')

    def test_the_orthodox_week_of_a_feast_on_sunday_keeps_its_name(self):
        for s, want in (('2033-12-27', 'Sunday after the Nativity'),
                        ('2030-01-08', 'Sunday after Theophany'),
                        ('2034-01-03', 'Sunday before Theophany')):
            assert church_year.day_designation(day(s), 'orthodox')[1] == want

    def test_the_triodion_beats_the_sunday_after_theophany(self):
        assert church_year.day_designation(
            day('2037-01-25'), 'orthodox_old')[1] \
            == 'Sunday of the Publican and the Pharisee'

    def test_every_around_name_resolves_from_its_key(self):
        for key in ('forefathers', 'before_nativity', 'after_nativity',
                    'before_theophany', 'after_theophany'):
            assert church_year.name_for(f'orthodox:{key}')

    def test_vulgate_additions_are_text_and_only_bibles_hold_a_lesson(
            self, monkeypatch):
        import content
        import sword_bridge
        monkeypatch.setattr(content, 'text_bible_names', lambda: ['KJV'])
        monkeypatch.setattr(sword_bridge, 'module_has_book',
                            lambda m, b: True)
        got = today_page.fetch_mass(day('2026-03-04'), 'en')   # Esther 13
        assert 'module' not in got['epistle']
        monkeypatch.setattr(content, 'text_bible_names',
                            lambda: ['KJV', 'DRC'])
        got = today_page.fetch_mass(day('2026-12-13'), 'en')
        assert got['gospel']['module'] == 'DRC'

    def test_begin_keeps_the_gospels_module(self, display_page):
        view = display_page
        office = today_page.fetch_mass(day('2026-12-13'), 'en')
        office['gospel'] = dict(office['gospel'], module='DRC')
        view.populate(None, None, office=office)
        assert view._begin_module == 'DRC'
