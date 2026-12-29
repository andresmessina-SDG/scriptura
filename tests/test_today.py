"""Unit tests for the Today page's pure helpers (whisper + epigraph)."""
import datetime
import os
import types
from pathlib import Path

import pytest

import reading_plans
import scribal_field
import today_page

_DATA_COLLECTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'data', 'collects.toml')


class TestPassageDisplay:
    def test_full_names_and_ranges(self):
        readings = [('Psalms', 111), ('Psalms', 112), ('Psalms', 113),
                    ('Psalms', 114), ('Psalms', 115)]
        assert reading_plans.format_passages(readings) == 'Psalms 111–115'

    def test_blended_day_joins_with_middots(self):
        readings = [('1 Kings', 12), ('1 Kings', 13), ('Psalms', 88),
                    ('Romans', 6)]
        assert (reading_plans.format_passages(readings)
                == '1 Kings 12–13 · Psalms 88 · Romans 6')

    def test_empty(self):
        assert reading_plans.format_passages([]) == ''

    def test_a_book_read_twice_in_a_row_is_named_once(self):
        # Life of Christ day 1 and day 33: named one by one, eight passages
        # stood six lines tall and the page scrolled.
        day1 = [('Matthew', 1, 1, 1, 17), ('Luke', 1, 1, 1, 38),
                ('Luke', 3, 23, 3, 38), ('John', 1, 1, 1, 18)]
        assert (reading_plans.format_passages(day1)
                == 'Matthew 1:1–17 · Luke 1:1–38; 3:23–38 · John 1:1–18')
        day = [('Mark', 14, 18, 14, 25), ('Mark', 14, 27, 14, 31),
               ('John', 13, 21, 14, 31), ('John', 14, 32, 14, 40)]
        assert (reading_plans.passage_parts(day)
                == ['Mark 14:18–25, 27–31', 'John 13:21–14:31, 32–40'])
        # only in a row: a book read again after another is named again
        apart = [('Mark', 1, 1, 1, 8), ('Luke', 3, 1, 3, 6), ('Mark', 1, 9, 1, 11)]
        assert len(reading_plans.passage_parts(apart)) == 3

    def test_a_passage_day_names_its_verses(self):
        readings = [('Matthew', 12, 22, 12, 50), ('Luke', 7, 36, 8, 3)]
        assert (reading_plans.format_passages(readings)
                == 'Matthew 12:22–50 · Luke 7:36–8:3')


RAW = (
    '<title>July 18</title>'
    '<p><hi type="italic">My grace is  sufficient\n for thee.</hi>'
    ' <reference osisRef="Bible:2Cor.12.9">2 Corinthians'
    ' 12:9</reference></p>'
    '<p>Body text follows.</p>'
)


class TestParseEpigraph:
    def test_extracts_quote_and_reference(self):
        quote, ref = today_page.parse_epigraph(RAW)
        assert quote == 'My grace is sufficient for thee.'
        assert ref == '2 Corinthians 12:9'

    def test_no_quote_is_none(self):
        assert today_page.parse_epigraph('<p>plain body only</p>') is None
        assert today_page.parse_epigraph('') is None

    def test_quote_without_reference_still_serves(self):
        quote, ref = today_page.parse_epigraph(
            '<p><hi type="italic">A word in season.</hi></p>')
        assert quote == 'A word in season.'
        assert ref == ''

    def test_existing_quotation_marks_are_stripped(self):
        quote, _ref = today_page.parse_epigraph(
            '<p><hi type="italic">“Fear not.”</hi></p>')
        assert quote == 'Fear not.'

    TWO_SECTIONS = (
        '<title>July 18</title>'
        '<p><hi type="italic">Morning word.</hi>'
        ' <reference osisRef="Bible:Ps.5.3">Psalm 5:3</reference></p>'
        '<p>Morning body.</p>'
        '<p><hi type="italic">Evening word.</hi>'
        ' <reference osisRef="Bible:Ps.4.8">Psalm 4:8</reference></p>'
        '<p>Evening body.</p>'
    )

    def test_morning_takes_first_section(self):
        assert today_page.parse_epigraph(self.TWO_SECTIONS) == (
            'Morning word.', 'Psalm 5:3')

    def test_evening_takes_second_section(self):
        assert today_page.parse_epigraph(self.TWO_SECTIONS, evening=True) == (
            'Evening word.', 'Psalm 4:8')

    def test_evening_falls_back_when_single_section(self):
        assert today_page.parse_epigraph(RAW, evening=True) == (
            'My grace is sufficient for thee.', '2 Corinthians 12:9')

    def test_overlong_quote_is_cut_at_a_word(self):
        long = ' '.join(['word'] * 100)
        quote, _ref = today_page.parse_epigraph(
            f'<p><hi type="italic">{long}</hi></p>')
        assert len(quote) <= today_page._EPIGRAPH_MAX + 1
        assert quote.endswith('…')
        assert ' word…' in quote or quote.startswith('word')


class TestAccentedEpigraph:
    """Church Slavonic carries its accents as combining marks, and a mark
    only sits over its letter when the font gives it zero advance.

    Georgia does not. Measured at 19px the acute takes 13px of its own —
    wider than the letter it belongs to — so «Све́тлую» drew as "Све ́тлую"
    with the mark stranded after the vowel, in both roman and italic. It is
    a face the picker offers and one people choose, and the Today epigraph
    takes the reader's chosen family, so the Orthodox troparia landed in it.

    The earlier check that "Georgia shapes the accented text in a single
    run" was counting runs, which one font with a detached mark passes.
    """

    SLAVONIC = ('Све́тлую воскресе́ния про́поведь от А́нгела уве́девша '
                'Госпо́дни учени́цы')

    def test_accented_text_gets_a_mark_safe_face(self):
        assert today_page._mark_safe_attrs(self.SLAVONIC) is not None

    def test_unaccented_text_keeps_the_reader_s_own_face(self):
        """The override is for the text that needs it and nothing else — an
        English or Spanish collect stays in the face the reader chose."""
        assert today_page._mark_safe_attrs(
            'Almighty God, who hast given us thy Son') is None
        assert today_page._mark_safe_attrs('Dios todopoderoso') is None

    def test_every_shipped_slavonic_collect_is_covered(self):
        """A new troparion must not be able to slip in unguarded."""
        import tomllib
        with open(_DATA_COLLECTS, 'rb') as fh:
            texts = tomllib.load(fh)['orthodox']['ru']['texts']
        assert len(texts) >= 22
        bare = [k for k, v in texts.items()
                if today_page._mark_safe_attrs(v) is None]
        assert not bare, f'no accents at all in {bare}'

    def test_the_mark_actually_stops_taking_space(self):
        """The measurement the run count could not make. Without the
        attribute the acute advances 13px under Georgia; with it, none."""
        import gi
        gi.require_version('Pango', '1.0')
        gi.require_version('PangoCairo', '1.0')
        from gi.repository import Pango, PangoCairo

        ctx = PangoCairo.font_map_get_default().create_context()
        desc = Pango.FontDescription.from_string('Georgia 19')
        if desc.get_family().lower() != 'georgia':
            pytest.skip('Georgia not installed')

        def acute_advance(attrs):
            lay = Pango.Layout(ctx)
            lay.set_font_description(desc)
            if attrs is not None:
                lay.set_attributes(attrs)
            lay.set_text('е', -1)
            plain = lay.get_size()[0]
            lay.set_text('е́', -1)
            return (lay.get_size()[0] - plain) / Pango.SCALE

        if acute_advance(None) == 0:
            pytest.skip('this Georgia already attaches the mark')
        assert acute_advance(today_page._mark_safe_attrs('е́')) == 0


@pytest.fixture
def display():
    """Skip when there is no screen — TodayView is a real widget tree.

    `Gdk.Display.get_default()`, never `Gtk.init_check()`, whose True means
    nothing (GUIDANCE §4).
    """
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display: TodayView builds real widgets')


class TestThePlansDay:
    """What Today says of a plan: read, missed, off, and a second one."""

    @pytest.fixture
    def start(self, tmp_path, monkeypatch):
        monkeypatch.setattr(reading_plans, '_FILE', str(tmp_path / 'p.json'))
        monkeypatch.setattr(reading_plans, '_cache', None)

        def go(plan_id, days_ago, done=()):
            reading_plans.begin(plan_id, datetime.date.today()
                                - datetime.timedelta(days=days_ago))
            for day in done:
                reading_plans.set_day_done(plan_id, day, True)
        return go

    def test_a_day_read_says_so_and_offers_the_next(self, view, start):
        start('nt_90_days', 2, (0, 1, 2))
        view.populate(('Romans', 2), 'KJV')
        assert view._kicker.get_text().endswith('day 3')
        assert view._tick.get_visible()
        assert view._begin_btn.get_label() == 'Open Romans 2'
        assert _words(view._continue_btn) == 'Or go on to day 4'
        assert view._continue_target == ('day', 'nt_90_days', 3)

    def test_a_missed_day_is_offered_not_given(self, view, start):
        start('nt_90_days', 5, (0, 1))
        view.populate(('Romans', 2), 'KJV')
        assert 'day 6' in view._kicker.get_text()
        assert _words(view._continue_btn) == 'Or carry on from day 3'
        assert view._continue_target == ('carry', 'nt_90_days')

    def test_a_second_plan_has_one_quiet_line(self, view, start):
        start('nt_90_days', 0)
        start('psalms_30_days', 1, (0,))
        view.populate(('Romans', 2), 'KJV')
        assert view._second_btn.get_visible()
        assert _words(view._second_btn) == 'Also Psalms in 30 Days — day 2'
        reading_plans.set_day_done('psalms_30_days', 1, True)
        view.populate(('Romans', 2), 'KJV')
        assert not view._second_btn.get_visible()

    def test_a_day_part_read_goes_on_where_it_stopped(self, view, start):
        start('mcheyne_1_year', 0)
        reading_plans.keep_place('mcheyne_1_year', 0, 2, 1, {0, 1})
        view.populate(('Romans', 2), 'KJV')
        assert view._begin_target == ('Ezra', 1, 0)
        assert 'Continue' in view._begin_btn.get_label()
        assert view.listen_chapters == [('Ezra', 1), ('Acts', 1)]

    def test_listen_names_every_chapter_of_the_day(self, view, start):
        start('nt_90_days', 0)
        view.populate(('Romans', 2), 'KJV')
        assert view.listen_chapters == [
            (b, c) for b, c in reading_plans.get_plan_days('nt_90_days')[0]]

    def test_with_no_plan_listen_is_the_chapter_left_open(self, view, start):
        view.populate(('Romans', 2), 'KJV')
        assert view.listen_chapters == [('Romans', 2)]


def _settle():
    """Run the idles the page defers its widget moves onto (a breakpoint may
    not reparent from inside size-allocate — see TodayView._place_marks)."""
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    for _i in range(20):
        if not ctx.iteration(False):
            break


@pytest.fixture
def view(display):
    v = today_page.TodayView(lambda *a: None, lambda *a: None, lambda *a: None,
                             on_listen=lambda: None, on_write=lambda: None)
    v.populate(('John', 3), 'KJV', church_line='The Second Sunday in Advent')
    return v


class TestThePageSetAgain:
    """The page is set once and then stands: what changes under it follows."""

    _LIGHT = {'surface': '#f7f4ee', 'ink': '#333333', 'family': 'serif'}
    _DARK = {'surface': '#1d1d20', 'ink': '#dddddd', 'family': 'serif'}

    def test_the_red_initial_follows_the_theme(self, view):
        view.set_appearance(self._LIGHT)
        view.set_card(today_page.Card(heading='The Collect', body=['Almighty']))
        assert today_page._RUBRIC_LIGHT in view._card_body.get_label()
        view.set_appearance(self._DARK)
        assert today_page._RUBRIC_DARK in view._card_body.get_label()
        assert today_page._RUBRIC_LIGHT not in view._card_body.get_label()
        assert view._card_body.get_text() == 'Almighty'

    def test_the_masss_bible_does_not_outlast_it(self, view):
        view._begin_module = 'DRC'
        view.populate(('John', 3), 'KJV', baptist=True)
        assert view._begin_module is None

    def test_the_offer_goes_with_its_section(self, view):
        offer = today_page.Card(heading='Daily Light', offer=True)
        view.set_card(today_page.Card(heading='Q', body=['A'], then=offer))
        view._show_more(True)
        assert view._card_add.get_visible()
        view._show_more(False)
        assert not view._card_add.get_visible()
        view.set_card(offer)            # the card itself: always there
        view._show_more(False)
        assert view._card_add.get_visible()

    def test_the_bible_offer_cannot_be_pressed_twice(self, view):
        asked = []
        view._on_add_bible = lambda: asked.append(1)
        view._verse.set_markup('Lesson <a href="add-bible">Add it</a>')
        view._on_proof_link(view._verse, 'add-bible')
        assert asked == [1]
        assert 'add-bible' not in view._verse.get_label()
        assert view._verse.get_text().startswith('Lesson ')


class TestADayThatTurns:
    """The window sets the page again when it comes back to another day."""

    @staticmethod
    def _back(set_for, now, **extra):
        import types
        import window
        populated = []
        win = types.SimpleNamespace(
            is_active=lambda: True, queue_resize=lambda: None,
            _today_view=object(), _today_set_for=set_for,
            _today_hour=lambda: now, _populate_today=lambda: populated.append(1),
            _menu_panel_built=False)
        win.turn_day = lambda: window.BibleWindow.turn_day(win)
        vars(win).update(extra)
        window.BibleWindow._on_active_changed(win)
        return bool(populated)

    def test_it_is_set_for_the_new_day_and_only_then(self):
        assert self._back(('24th', True), ('25th', False))
        assert self._back(('25th', False), ('25th', True))
        assert not self._back(('25th', False), ('25th', False))

    def test_not_under_a_reading_or_without_a_page(self):
        import types
        playing = types.SimpleNamespace(playing=True)
        assert not self._back(1, 2, _today_player=playing)
        assert not self._back(1, 2, _today_fetching=True)
        assert not self._back(1, 2, _today_view=None)


class TestAdaptiveLayout:
    """The page answers the width it is given. These hold the two moves that
    a later refactor could silently undo."""

    @staticmethod
    def _cell(view, child):
        return tuple(view._actions.query_child(child))

    def test_the_doors_share_one_row_until_the_page_is_narrow(self, view):
        # At narrow Begin takes the row and Listen and Write share the one
        # under it, rather than three pills squeezed side by side.
        view.set_listen('Today’s reading')
        assert view._listen_btn.get_visible()
        assert self._cell(view, view._begin_btn) == (0, 0, 1, 1)
        assert self._cell(view, view._listen_btn) == (1, 0, 1, 1)
        assert self._cell(view, view._write_btn) == (2, 0, 1, 1)
        view._set_mode('narrow')
        _settle()
        assert self._cell(view, view._begin_btn) == (0, 0, 2, 1)
        assert self._cell(view, view._listen_btn) == (0, 1, 1, 1)
        assert self._cell(view, view._write_btn) == (1, 1, 1, 1)
        view._set_mode('')
        _settle()
        assert self._cell(view, view._write_btn) == (2, 0, 1, 1)

    def test_a_reading_nobody_offered_has_no_door(self, view):
        view.set_listen('Today’s reading')
        view.clear_listen()
        assert not view._listen_btn.get_visible()
        assert view._write_btn.get_visible()

    def test_a_page_with_no_journal_has_no_write_door(self, display):
        v = today_page.TodayView(lambda *a: None, lambda *a: None,
                                 lambda *a: None, on_listen=lambda: None)
        assert not v._write_btn.get_visible()

    def test_the_date_lines_move_to_the_rail_and_back(self, view):
        assert view._eyebrow.get_visible() and not view._rail.get_visible()
        view._set_mode('wide')
        _settle()
        assert view._rail.get_visible()
        assert not view._eyebrow.get_visible()
        assert not view._church.get_visible()
        assert view._rail_day.get_text() in view._eyebrow.get_text()
        assert view._rail_date.get_text() in view._eyebrow.get_text()
        assert view._rail_church.get_text() == view._church.get_text()
        # The margins hold their width on both sides, so the column stays on
        # the page's own centre whether or not a mark is in them.
        assert (view._margin_left.get_size_request().width
                == view._margin_right.get_size_request().width)
        view._set_mode('')
        _settle()
        assert view._eyebrow.get_visible() and view._church.get_visible()
        assert not view._rail.get_visible()

    def test_a_day_with_no_designation_leaves_the_rail_line_empty(self, view):
        view.populate(('John', 3), 'KJV', church_line=None)
        view._set_mode('wide')
        _settle()
        assert not view._rail_church.get_visible()
        view._set_mode('')
        _settle()
        assert not view._church.get_visible()


class TestHeroFit:
    """A long day's hero comes down in size until the page does not scroll,
    and a line breaks between its passages, not inside one."""

    def _day(self, view, monkeypatch, column, page_for):
        from gi.repository import Gtk
        view._hero_parts = ['Matthew 26:21–29, 31–35', 'Mark 14:18–25, 27–31',
                            '1 Corinthians 11:23–26']
        view._passage.set_visible(True)
        monkeypatch.setattr(view._passage.get_parent(), 'get_width', lambda: column)
        monkeypatch.setattr(view._scroller, 'get_width', lambda: 1200)
        monkeypatch.setattr(view._scroller, 'get_height', lambda: 700)

        set_at = []
        real = view._set_hero
        monkeypatch.setattr(view, '_set_hero', lambda px: (set_at.append(px), real(px)))

        def measure(orientation, _for):
            if orientation == Gtk.Orientation.HORIZONTAL:
                return 0, 0, -1, -1
            h = page_for(set_at[-1])
            return h, h, -1, -1
        monkeypatch.setattr(view._page_box, 'measure', measure)

    def test_the_hero_comes_down_until_the_page_fits(self, view, monkeypatch):
        tried = []
        self._day(view, monkeypatch, 700,
                  lambda px: (tried.append(px) if not tried or tried[-1] != px else None)
                  or (800 if px > 32 else 650))
        view._set_mode('wide')
        tried.clear()
        view._fit_hero()
        assert tried == [54, 42, 32]
        # and a window too short at the least size still tries every step down
        self._day(view, monkeypatch, 700,
                  lambda px: (tried.append(px) if not tried or tried[-1] != px else None)
                  or 900)
        tried.clear()
        view._fit_hero()
        assert tried[:4] == [54, 42, 32, today_page._HERO_LEAST_PX]
        # The card is then let scroll, with the title given back, and the
        # steps are tried again.
        assert tried[-1] == today_page._HERO_LEAST_PX
        view._set_mode('')

    def test_a_line_breaks_between_passages(self, view, monkeypatch):
        self._day(view, monkeypatch, 700, lambda px: 0)
        view._set_hero(32)
        text = view._passage.get_text()
        assert ' ' not in text.replace('\u00a0· ', '|').split('|')[0]
        assert text.count('\u00a0· ') == 2
        # a part wider than the column is left to break, as a narrow
        # Russian page needs
        self._day(view, monkeypatch, 40, lambda px: 0)
        view._set_hero(32)
        assert 'Matthew 26' in view._passage.get_text()

    def test_the_card_refits_the_page_when_it_comes_and_goes(
            self, view, monkeypatch):
        """The card can arrive after the first layout (a rebuild, an install);
        each change must trigger a re-fit so the page never scrolls."""
        calls = []
        monkeypatch.setattr(view, '_fit_hero', lambda: calls.append('fit'))
        view.set_card(today_page.Card(heading='Daily Light', body=['x']))
        view.clear_card()
        assert len(calls) == 2

    def test_the_second_section_goes_before_the_title_shrinks(
            self, view, monkeypatch):
        # The card is kept whole: its second section gives way first, then
        # the title, and the card scrolls only when nothing else is left.
        view._hero_parts = ['Psalms 83–85']
        view._passage.set_visible(True)
        view._more_wanted = True
        view._card_more.set_visible(True)
        monkeypatch.setattr(view._scroller, 'get_width', lambda: 1000)
        monkeypatch.setattr(view._scroller, 'get_height', lambda: 600)
        monkeypatch.setattr(
            view._page_box, 'measure',
            lambda _o, _w: ((580,) * 2 if not view._card_more.get_visible()
                            else (650,) * 2) + (-1, -1))
        set_at = []
        real = view._set_hero
        monkeypatch.setattr(view, '_set_hero',
                            lambda px: (set_at.append(px), real(px)))
        view._fit_hero()
        assert not view._card_more.get_visible()
        assert view._card_cap == today_page._CARD_NATURAL
        assert set_at == [today_page._HERO_PX['']]

    def test_the_lords_day_question_does_not_go(self, view, monkeypatch):
        view._hero_parts = ['Psalms 83–85']
        view._passage.set_visible(True)
        view._more_wanted = view._more_kept = True
        view._card_more.set_visible(True)
        monkeypatch.setattr(view._scroller, 'get_width', lambda: 1000)
        monkeypatch.setattr(view._scroller, 'get_height', lambda: 600)
        sizes = []
        real = view._set_hero
        monkeypatch.setattr(view, '_set_hero',
                            lambda px: (sizes.append(px), real(px)))
        monkeypatch.setattr(
            view._page_box, 'measure',
            lambda _o, _w: ((580,) * 2 if sizes and sizes[-1] <= 32
                            else (650,) * 2) + (-1, -1))
        view._fit_hero()
        assert view._card_more.get_visible()
        assert sizes[-1] <= 32

    def test_the_card_scrolls_only_when_nothing_else_gives(
            self, view, monkeypatch):
        view._hero_parts = ['Psalms 83–85']
        view._passage.set_visible(True)
        monkeypatch.setattr(view._scroller, 'get_width', lambda: 1000)
        monkeypatch.setattr(view._scroller, 'get_height', lambda: 600)
        monkeypatch.setattr(
            view._page_box, 'measure',
            lambda _o, _w: ((580,) * 2 if view._card_cap <= 160
                            else (650,) * 2) + (-1, -1))
        sizes = []
        real = view._set_hero
        monkeypatch.setattr(view, '_set_hero',
                            lambda px: (sizes.append(px), real(px)))
        view._fit_hero()
        assert view._card_cap == 160
        # The title is given back to full size before the card scrolls.
        assert sizes[-1] == today_page._HERO_PX['']

    def test_vertical_spacing_tightens_when_least_hero_still_overflows(
            self, view, monkeypatch):
        """When even _HERO_LEAST_PX overflows a short viewport, empty vertical
        margins tighten progressively, and restore once room returns."""
        view._hero_parts = ['Matthew 26:21–29, 31–35', 'Mark 14:18–25, 27–31']
        view._passage.set_visible(True)
        monkeypatch.setattr(view._scroller, 'get_width', lambda: 1000)
        monkeypatch.setattr(view._scroller, 'get_height', lambda: 600)
        # Simulate height that only fits once block gap drops to <= 24px
        monkeypatch.setattr(
            view._page_box, 'measure',
            lambda _o, _w: (
                580 if view._actions.get_margin_top() <= 24 else 650,
                580 if view._actions.get_margin_top() <= 24 else 650,
                -1, -1))
        view._fit_hero()
        assert view._actions.get_margin_top() == 24
        assert view._card_cap == today_page._CARD_NATURAL
        assert view._headpiece.get_visible()
        # Growing the viewport back restores full generous spacing
        monkeypatch.setattr(view._scroller, 'get_height', lambda: 800)
        view._fit_hero()
        assert view._actions.get_margin_top() == today_page._GAP_BLOCK
        assert view._card_cap == today_page._CARD_NATURAL


class TestTheCard:
    """The card for prayer: the page says a thing once, and its text opens
    on the rubric's initial."""

    def _card(self, **kw):
        kw.setdefault('heading', 'The Collect')
        kw.setdefault('body', ['Almighty God, give us grace'])
        return today_page.Card(**kw)

    def test_the_days_name_is_not_printed_twice(self, view):
        view.populate(('John', 3), 'KJV',
                      church_line='The First Sunday in Advent')
        view.set_card(self._card(
            source='The First Sunday in Advent — Book of Common Prayer'))
        assert view._card_source.get_text() == 'Book of Common Prayer'

    def test_a_source_that_is_not_the_days_name_is_left_alone(self, view):
        view.populate(('John', 3), 'KJV',
                      church_line='The First Sunday in Advent')
        view.set_card(self._card(source='John 3:16 — Daily Strength'))
        assert view._card_source.get_text() == 'John 3:16 — Daily Strength'

    def test_no_calendar_leaves_every_source_whole(self, view):
        view.populate(('John', 3), 'KJV', church_line=None)
        view.set_card(self._card(source='The First Sunday in Advent — BCP'))
        assert view._card_source.get_text().startswith('The First Sunday')

    def test_the_text_opens_on_a_red_initial(self, view):
        view.set_card(self._card(body=['<i>Almighty</i> God']))
        markup = view._initial('<i>Almighty</i> God')
        assert markup.startswith(f'<i><span foreground="{view._rubric}"')
        assert view._card_body.get_text() == 'Almighty God'

    def test_an_offer_is_a_door_not_text(self, view):
        view.set_card(today_page.Card(heading='Daily Light', offer=True))
        assert view._card.get_visible()
        assert view._card_add.get_visible()
        assert not view._card_body.get_visible()
        view.set_card(self._card())
        assert not view._card_add.get_visible()

    def test_a_cleared_card_is_gone_whole(self, view):
        view.set_card(self._card())
        view.clear_card()
        assert not view._card.get_visible()
        assert view._card_body.get_text() == ''


# Daily Light's own markup for 17 December, cut short; the shape is the
# module's (ThML: an italic hour, the key verse, paragraphs, scripRefs).
_DAILY = (
    '<i>Morning</i>:<br /> <br />           Quicken us, and we will call '
    'upon thy name.<br /> <br />    It is the spirit that quickeneth.--The '
    'Spirit also helpeth<br /> our infirmities.<br /> <br />    And he that '
    'searcheth the<br /> hearts knoweth what [is] the mind of the Spirit.'
    '<br /> <br /> <scripRef passage=" Ps 80:18 Joh 6:63"> Ps 80:18 Joh '
    '6:63</scripRef><br /> <scripRef passage=" Ro 8:26,27"> Ro 8:26,27'
    '</scripRef><br /> <br /> <br /> <i>Evening</i>:<br /> <br />    Have '
    'no fellowship with the unfruitful works of darkness.<br /> <br />    '
    'Be not deceived.<br /> <br /> <scripRef passage=" Eph 5:11"> Eph 5:11'
    '</scripRef><br /> <br /> <br />')


class TestDailyLight:
    """Every word of it is Scripture, so it is set whole, as printed."""

    def test_the_morning_portion_opens_on_its_key_verse(self):
        got = today_page.parse_daily_light(_DAILY)
        assert got['lead'] == 'Quicken us, and we will call upon thy name.'
        assert len(got['body']) == 2
        assert got['refs'] == 'Ps 80:18 Joh 6:63 Ro 8:26,27'

    def test_its_verses_run_on_with_a_dash(self):
        body = today_page.parse_daily_light(_DAILY)['body'][0]
        assert 'quickeneth.\u2014The Spirit' in body
        assert '--' not in body and '<br' not in body

    def test_the_translators_supplied_words_are_set_in_italic(self):
        body = today_page.parse_daily_light(_DAILY)['body'][1]
        assert 'knoweth what <i>is</i> the mind' in body
        assert '[' not in body

    def test_the_evening_takes_the_second_portion(self):
        got = today_page.parse_daily_light(_DAILY, evening=True)
        assert got['lead'].startswith('Have no fellowship')
        assert got['refs'] == 'Eph 5:11'

    def test_nothing_to_parse_is_none(self):
        assert today_page.parse_daily_light('') is None
        assert today_page.parse_daily_light('no portions here') is None

    def test_markup_in_the_text_is_escaped(self):
        got = today_page.parse_daily_light(
            '<i>Morning</i>:<br /><br />a &amp; b<br /><br />x < y')
        assert got['body'] == ['x &lt; y']


class TestTheGround:
    """Parchment, with the alphabet written in the margins."""

    DARK = ((0.118, 0.118, 0.118), (0.847, 0.824, 0.780))
    LIGHT = ((0.969, 0.957, 0.933), (0.169, 0.149, 0.133))
    SEPIA = ((0.957, 0.925, 0.847), (0.227, 0.184, 0.133))

    def test_the_letters_run_in_order_so_nothing_spells_anything(self):
        # An abecedary, not a scatter: a reader of Hebrew must find a
        # familiar object, and no run of letters can land on the Name.
        assert scribal_field._ALEF == sorted(scribal_field._ALEF)
        # Twenty-two, not the block's twenty-seven: the five final forms are
        # positional variants, not letters of the alphabet.
        assert len(scribal_field._ALEF) == 22
        assert not set(scribal_field._ALEF) & set(scribal_field._FINALS)
        # Greek is twenty-four, with no second sigma.
        assert len(scribal_field._ALPHA) == 24

    def test_no_greek_letter_can_be_read_as_latin(self):
        # Half the Greek capitals are Latin homographs and with no word
        # around them a capital beta simply reads as a B.
        assert not set(scribal_field._ALPHA) & set(
            'ABEZHIKMNOPTYXΑΒΕΖΗΙΚΜΝΟΡΤΥΧ')

    def test_the_ink_is_weighed_against_the_paper_not_fixed(self):
        # The bug this replaced: a flat alpha, scaled DOWN for light paper,
        # left the field invisible there. Light and sepia need MORE ink than
        # the dark page, not less.
        dark = scribal_field.alpha_for(*self.DARK)
        assert scribal_field.alpha_for(*self.LIGHT) > dark
        assert scribal_field.alpha_for(*self.SEPIA) > dark

    @pytest.mark.parametrize('paper,ink', [DARK, LIGHT, SEPIA,
                                           ((0.0, 0.0, 0.0), (0.8, 0.8, 0.8))])
    def test_every_paper_lands_at_one_perceived_weight(self, paper, ink):
        a = scribal_field.alpha_for(paper, ink)
        mixed = tuple(paper[k] * (1 - a) + ink[k] * a for k in range(3))
        got = abs(scribal_field._lstar(scribal_field._luminance(mixed))
                  - scribal_field._lstar(scribal_field._luminance(paper)))
        assert abs(got - scribal_field.WEIGHT_FIELD) < 0.05

    def test_the_type_column_never_stands_on_letters(self):
        w = 1366.0
        band, fade = scribal_field._margin_band(w)
        assert scribal_field._margin_weight(w / 2, w, band, fade) == 0.0
        assert scribal_field._margin_weight(4.0, w, band, fade) == 1.0

    def test_a_narrow_page_stands_on_bare_skin(self):
        # Below about 906px there is no margin left to write in, and two
        # cramped strips of letters read worse than none.
        assert scribal_field._margin_band(900.0) == (0.0, 0.0)
        assert scribal_field._margin_band(1100.0)[0] > 0
        widths = [scribal_field._margin_band(float(w))[0]
                  for w in range(960, 1920, 40)]
        assert widths == sorted(widths)

    def test_the_sheet_is_the_same_every_time_it_is_drawn(self):
        # A random one would reshuffle the moment anything repainted.
        import cairo
        out = []
        for _i in range(2):
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 200)
            cr = cairo.Context(surf)
            scribal_field.draw_parchment(cr, 400, 200, self.DARK[1], 0.02)
            scribal_field.draw_abecedary(cr, 400, 200, self.DARK[1], 0.04)
            surf.flush()
            out.append(bytes(surf.get_data()))
        assert out[0] == out[1]

    def test_the_sheet_is_struck_once_and_then_blitted(self):
        # It costs ~43ms to draw and the page repaints on every frame of an
        # animation, so a second ask for the same page must not redraw it.
        scribal_field.forget()
        first = scribal_field.sheet(300, 200, 1, *self.DARK)
        assert first is not None
        assert scribal_field.sheet(300, 200, 1, *self.DARK) is first
        assert scribal_field.sheet(300, 200, 1, *self.LIGHT) is not first

    def test_a_resized_window_cannot_grow_the_cache_without_bound(self):
        scribal_field.forget()
        for w in range(200, 260):
            scribal_field.sheet(w, 100, 1, *self.DARK)
        assert len(scribal_field._cache) <= 4

    @pytest.fixture
    def disk(self, tmp_path, monkeypatch):
        """The sheet's disk copy in scratch, written at once rather than on a
        thread, so a test can read back what the last strike kept."""
        class _Now:
            def __init__(self, target, args, daemon):
                self._run = lambda: target(*args)

            def start(self):
                self._run()
        monkeypatch.setattr(scribal_field, 'DISK_DIR', str(tmp_path))
        monkeypatch.setattr(scribal_field.threading, 'Thread', _Now)
        scribal_field.forget()
        return tmp_path

    def test_a_struck_sheet_is_read_back_from_disk_not_redrawn(
            self, disk, monkeypatch):
        # Drawing costs 40-54ms before the first frame; the raw pixels read
        # back in a few. The next launch must not draw at all.
        first = scribal_field.sheet(300, 200, 1, *self.DARK)
        scribal_field.forget()

        def boom(*_a, **_k):
            raise AssertionError('drew instead of reading the disk copy')
        monkeypatch.setattr(scribal_field, 'draw_parchment', boom)
        monkeypatch.setattr(scribal_field, 'draw_abecedary', boom)
        again = scribal_field.sheet(300, 200, 1, *self.DARK)
        assert again is not first
        assert ((again.get_width(), again.get_height())
                == (first.get_width(), first.get_height()))

    def test_a_torn_disk_copy_is_redrawn_not_shown(self, disk):
        scribal_field.sheet(300, 200, 1, *self.DARK)
        (raw,) = disk.glob('*.raw')
        raw.write_bytes(raw.read_bytes()[:1000])
        scribal_field.forget()
        assert scribal_field.sheet(300, 200, 1, *self.DARK) is not None
        assert raw.stat().st_size == 300 * 200 * 4

    def test_the_disk_keeps_only_the_last_two_sheets(self, disk):
        for w in (300, 310, 320, 330):
            scribal_field.sheet(w, 100, 1, *self.DARK)
        assert len(list(disk.glob('*.raw'))) == 2

    @pytest.mark.parametrize('w,h', [(0, 200), (300, 0), (-1, 200), (300, -1),
                                     (40000, 200), (300, 40000),
                                     (20000, 20000)])
    def test_a_size_cairo_will_not_take_yields_no_sheet(self, w, h):
        # A widget reports a size outside this while it is being allocated,
        # and cairo raises CAIRO_STATUS_INVALID_SIZE past 32767 a side. The
        # ground is the one thing on the page that may simply not be drawn.
        scribal_field.forget()
        assert scribal_field.sheet(w, h, 1, *self.DARK) is None

    def test_the_scale_factor_can_push_a_fine_size_over_the_edge(self):
        scribal_field.forget()
        assert scribal_field.sheet(4000, 3000, 1, *self.DARK) is not None
        assert scribal_field.sheet(4000, 3000, 3, *self.DARK) is None

    def test_the_sheet_is_struck_at_the_device_resolution(self):
        # Drawn at the logical size it would be a small texture stretched
        # over a HiDPI screen, and the letters would blur.
        scribal_field.forget()
        one = scribal_field.sheet(200, 100, 1, *self.DARK)
        two = scribal_field.sheet(200, 100, 2, *self.DARK)
        assert (one.get_width(), one.get_height()) == (200, 100)
        assert (two.get_width(), two.get_height()) == (400, 200)

    def test_the_ground_is_never_worth_the_page(self, view, monkeypatch):
        # When the sheet raised, the exception left do_snapshot before the
        # box's own children were drawn, so the page painted NOTHING.
        from gi.repository import Gtk
        def boom(*_a, **_k):
            raise RuntimeError('no sheet today')
        monkeypatch.setattr(scribal_field, 'sheet', boom)
        view.set_appearance({'surface': '#1e1e1e', 'ink': '#d8d2c7',
                             'family': 'serif', 'bold': False,
                             'font_size': 19})
        win = Gtk.Window()
        win.set_default_size(800, 600)
        win.set_child(view)
        _settle()
        snapshot = Gtk.Snapshot()
        view.do_snapshot(snapshot)      # must not raise
        win.set_child(None)
        win.destroy()


class TestTheGroundWhileThePageMoves:
    """A sheet costs ~43ms; the page's size changes every frame of a drag."""

    def _view(self, display):
        v = today_page.TodayView(lambda *a: None, lambda *a: None,
                                 lambda *a: None, on_listen=lambda: None,
                                 on_write=lambda: None)
        v.set_appearance({'surface': '#1e1e1e', 'ink': '#d8d2c7',
                          'family': 'serif', 'bold': False, 'font_size': 19})
        return v

    def test_a_size_change_reuses_the_last_sheet_instead_of_redrawing(
            self, display, monkeypatch):
        # Measured before the fix: a twenty-step drag drew twenty sheets,
        # 0.511s of cairo. A cache keyed on size cannot help — every frame
        # is a new key.
        v = self._view(display)
        ink, paper = (0.847, 0.824, 0.780), (0.118, 0.118, 0.118)
        v._sheet = scribal_field.sheet(800, 600, 1, paper, ink)
        v._sheet_for = (800, 600, 1, '#1e1e1e', '#d8d2c7')
        struck = []
        real = scribal_field.sheet
        monkeypatch.setattr(scribal_field, 'sheet',
                            lambda *a: struck.append(a[:3]) or real(*a))
        armed = []
        monkeypatch.setattr(v, '_arm_sheet', lambda: armed.append(1))
        monkeypatch.setattr(v, 'get_width', lambda: 780)
        monkeypatch.setattr(v, 'get_height', lambda: 600)
        from gi.repository import Gtk
        v._snapshot_paper(Gtk.Snapshot(), 780, 600)
        assert struck == [], 'a moving page must not redraw its ground'
        assert armed == [1], 'it must arm the settle instead'

    def test_the_first_sheet_is_struck_at_once(self, display, monkeypatch):
        # Nothing to stretch yet: the page would open with no ground and
        # pop one in 120ms later.
        v = self._view(display)
        armed = []
        monkeypatch.setattr(v, '_arm_sheet', lambda: armed.append(1))
        monkeypatch.setattr(v, 'get_width', lambda: 300)
        monkeypatch.setattr(v, 'get_height', lambda: 200)
        from gi.repository import Gtk
        v._snapshot_paper(Gtk.Snapshot(), 300, 200)
        assert armed == []
        assert v._sheet is not None

    def test_the_settle_does_not_fire_onto_a_page_on_its_way_out(
            self, display, monkeypatch):
        # The timeout holds a reference to its own widget, so it outlives
        # the dismissal — and a 43ms strike landing inside the slide is the
        # per-frame cost this whole arrangement exists to avoid.
        v = self._view(display)
        struck = []
        monkeypatch.setattr(v, '_strike_sheet',
                            lambda: struck.append(1) or True)
        monkeypatch.setattr(v, 'get_mapped', lambda: False)
        v._on_sheet_settled()
        assert struck == []

    def test_a_changed_paper_restrikes_rather_than_stretching(
            self, display, monkeypatch):
        # The ink is not a size: stretching the old sheet would keep the
        # previous paper's ground under the new one.
        v = self._view(display)
        v._sheet = scribal_field.sheet(300, 200, 1, (0.118,)*3, (0.85,)*3)
        v._sheet_for = (300, 200, 1, '#1e1e1e', '#d8d2c7')
        armed = []
        monkeypatch.setattr(v, '_arm_sheet', lambda: armed.append(1))
        monkeypatch.setattr(v, 'get_width', lambda: 300)
        monkeypatch.setattr(v, 'get_height', lambda: 200)
        v._surface, v._ink = '#f7f4ee', '#2b2622'
        from gi.repository import Gtk
        v._snapshot_paper(Gtk.Snapshot(), 300, 200)
        assert armed == [1]


class TestTheHeaderOverToday:
    """The chrome gets out of the page's way, and comes back."""

    @pytest.fixture
    def stand(self, display):
        """Everything BibleWindow's two dress methods touch, and no more —
        the real methods are called against this, so what is under test is
        the shipped rule set and not a copy of it."""
        from gi.repository import Adw, Gdk, Gtk

        class Stand:
            pass

        s = Stand()
        s._toolbar_view = Adw.ToolbarView()
        s._header = Adw.HeaderBar()
        s._header.add_css_class('scriptura-header')
        s._sync_header_to_page = lambda: None
        s._ref_btn = Gtk.MenuButton()
        s._header.set_title_widget(s._ref_btn)
        s._toolbar_view.add_top_bar(s._header)
        s._paned = Gtk.Box()
        s._toolbar_view.set_content(s._paned)
        s._top_bar_handler = None
        import window
        s._hold_panes_below_header = (
            lambda: window.BibleWindow._hold_panes_below_header(s))
        s._study_box, s._bookmark_btn, s._view_box = (
            Gtk.Box(), Gtk.Button(), Gtk.Box())
        s._narrow_switch_box, s._swap_btn = Gtk.Box(), Gtk.Button()
        s._narrow_switch_box.set_visible(False)
        for w in (s._study_box, s._bookmark_btn, s._view_box,
                  s._narrow_switch_box, s._swap_btn):
            s._header.pack_end(w)
        s._today_hidden_tools = (
            lambda: window.BibleWindow._today_hidden_tools(s))
        s._header_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), s._header_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        return s

    def test_the_reading_tools_leave_the_header_and_come_back(self, stand):
        # Over a page that is not a text the tools mean nothing. Their
        # `visible` belongs to the breakpoints, so it is left alone: what
        # was hidden for width stays hidden when the header comes back.
        import window
        window.BibleWindow._dress_header_for_today(stand, '#d8d2c7')
        tools = stand._today_hidden_tools()
        assert not any(w.get_child_visible() for w in tools)
        assert stand._bookmark_btn.get_visible()
        window.BibleWindow._undress_header(stand)
        assert all(w.get_child_visible() for w in tools)
        assert not stand._narrow_switch_box.get_visible()

    def test_a_chart_goes_without_the_reading_tools(self, stand, monkeypatch):
        # A resource with no chapter, alone or beside another; the title
        # goes too where the pane just below already gives the name.
        import module_labels
        import window
        monkeypatch.setattr(module_labels, 'display_name', lambda m: m)

        def pane(name, place, shown=True, genbook=False):
            return types.SimpleNamespace(module=name, _is_genbook=genbook,
                                   place_label=lambda: place,
                                   get_visible=lambda: shown)

        def header(one, two):
            stand.pane1, stand.pane2 = one, two
            window.BibleWindow._sync_header_to_page(stand)
            return (stand._study_box.get_child_visible(),
                    stand._ref_btn.get_child_visible())
        bible, off = pane('KJV', None), pane('MHC', None, shown=False)
        creeds = pane('Creeds', 'Creeds')
        assert header(bible, off) == (True, True)
        assert header(creeds, off) == (False, False)
        assert header(creeds, pane('Stone', 'Stone')) == (False, True)
        assert header(bible, creeds) == (True, True)
        assert header(pane('Imago', 'Chapter 1', genbook=True), off) == (
            True, True)

    def test_the_page_is_given_the_top_edge(self, stand):
        import window
        window.BibleWindow._dress_header_for_today(stand, '#d8d2c7')
        assert stand._toolbar_view.get_extend_content_to_top_edge()
        assert stand._header.has_css_class('today-chrome')

    def test_the_header_stops_repeating_the_page_s_title(self, stand):
        # "Psalms 146" sat centred above the page's own "Psalms 11-15".
        import window
        window.BibleWindow._dress_header_for_today(stand, '#d8d2c7')
        assert not stand._ref_btn.get_visible()

    def test_the_chrome_comes_back_whole(self, stand):
        import window
        window.BibleWindow._dress_header_for_today(stand, '#d8d2c7')
        window.BibleWindow._undress_header(stand)
        assert not stand._toolbar_view.get_extend_content_to_top_edge()
        assert not stand._header.has_css_class('today-chrome')
        assert stand._ref_btn.get_visible()

    def test_undressing_twice_is_harmless(self, stand):
        # _dismiss_today can be reached by more than one route.
        import window
        window.BibleWindow._dress_header_for_today(stand, '#d8d2c7')
        window.BibleWindow._undress_header(stand)
        window.BibleWindow._undress_header(stand)
        assert stand._ref_btn.get_visible()

    def test_undressing_a_header_that_was_never_dressed_does_nothing(self, stand):
        import window
        stand._ref_btn.set_visible(False)     # hidden by something else
        window.BibleWindow._undress_header(stand)
        assert not stand._ref_btn.get_visible()

    def test_the_controls_are_struck_in_the_page_s_ink(self, stand):
        import window
        window.BibleWindow._dress_header_for_today(stand, '#3a2f22')
        # to_string() normalises: #3a2f22 comes back as rgb(58,47,34) and
        # `transparent` as rgba(0,0,0,0).
        css = stand._header_css.to_string()
        assert 'rgb(58,47,34)' in css
        assert 'windowcontrols > button' in css

    def test_the_panes_keep_their_place_below_the_bar(self, stand,
                                                        monkeypatch):
        # Extended, the panes were laid out with their first 46px behind the
        # bar, and handing that back dropped the text in view. They are held
        # at the bar's height instead, so the header's return moves nothing.
        import window
        monkeypatch.setattr(stand._toolbar_view, 'get_top_bar_height',
                            lambda: 46, raising=False)
        window.BibleWindow._dress_header_for_today(stand, '#d8d2c7')
        assert stand._paned.get_margin_top() == 46
        window.BibleWindow._undress_header(stand)
        assert stand._paned.get_margin_top() == 0
        assert stand._top_bar_handler is None

    def test_the_header_comes_back_while_the_page_fades(self, stand):
        import window
        window.BibleWindow._dress_header_for_today(stand, '#3a2f22')
        window.BibleWindow._header_leaving(stand)
        # The ink and the chips let go; the page keeps the top edge until the
        # fade is over, and the title is back to fade in with it.
        assert not stand._header.has_css_class('today-chrome')
        assert stand._header.has_css_class('today-leaving')
        assert stand._header_css.to_string().strip() == ''
        assert stand._toolbar_view.get_extend_content_to_top_edge()
        assert stand._ref_btn.get_visible()
        window.BibleWindow._undress_header(stand)
        assert not stand._header.has_css_class('today-leaving')
        assert not stand._toolbar_view.get_extend_content_to_top_edge()

    def test_the_bar_itself_stops_painting(self):
        """The structural half lives in style.css, not in a built string.

        The painting node is headerbar > windowhandle, not the widget the
        class sits on, and the control chip is on the button's IMAGE, not the
        button — Adwaita paints `windowcontrols > button > image`. Targeting
        only the obvious node left the bar and three grey blobs still on the
        paper, twice.
        """
        css = (Path(__file__).resolve().parents[1]
               / 'data' / 'style.css').read_text()
        assert 'headerbar.today-chrome > windowhandle' in css
        assert 'headerbar.today-chrome windowcontrols > button > image' in css
        # And comes back across the fade rather than at its end.
        assert 'headerbar.today-leaving > windowhandle' in css
        assert 'transition:' in css.split('headerbar.today-leaving,')[1][:400]


class TestContinue:
    """Continue where you left off goes nowhere it already is."""

    def _stand(self, loc):
        class Stand:
            pass
        s = Stand()
        s._current_loc = loc
        s.went, s.dismissed = [], []
        s._go_to = lambda *a, **k: s.went.append(a)
        s._dismiss_today = lambda *a, **k: s.dismissed.append(True)
        return s

    def test_the_chapter_already_open_is_not_reloaded(self):
        # Reloading it dropped the restored place: measured, the reader
        # landed on verse 1 of Psalm 119 instead of verse 105, after a
        # 245ms stall that ate the whole exit.
        import window
        s = self._stand(('Psalms', 119))
        window.BibleWindow._on_today_continue(s, ('Psalms', 119))
        assert s.went == []
        assert s.dismissed

    def test_a_pane_moved_meanwhile_is_brought_back(self):
        # The startup devotional auto-nav can move pane 1 under the page.
        import window
        s = self._stand(('John', 3))
        window.BibleWindow._on_today_continue(s, ('Psalms', 119))
        assert s.went == [('Psalms', 119)]


def _words(btn):
    """What a quiet line says."""
    return btn._label.get_label()


class TestTheFinishedPlan:
    """The page must not offer an alternative to nothing."""

    @pytest.fixture
    def plan(self, monkeypatch):
        state = {'day': 12, 'total': 30, 'done': set()}
        monkeypatch.setattr(reading_plans, '_cache', {
            'plan_id': 'p', 'start_dates': {'p': '2026-01-01'}})
        monkeypatch.setattr(reading_plans, 'today_index',
                            lambda _s: state['day'])
        monkeypatch.setattr(reading_plans, 'get_plan_days',
                            lambda _p: [[('Psalms', 111)]] * state['total'])
        monkeypatch.setattr(reading_plans, 'plan_name',
                            lambda _p: 'Psalms in 30 Days')
        # Patched too, or the anchor reads the real plan file.
        monkeypatch.setattr(reading_plans, 'get_completed',
                            lambda _p: set(state['done']))
        return state

    def test_a_running_plan_makes_continue_the_alternative(self, view, plan):
        plan['done'] = set(range(12))          # nothing missed
        view.populate(('Romans', 2), 'KJV')
        assert view._begin_btn.get_visible()
        assert _words(view._continue_btn).startswith('Or continue')

    def test_a_finished_plan_still_offers_a_way_forward(self, view, plan):
        plan['day'] = 30                       # past the last day
        plan['done'] = set(range(30))          # and every day of it read
        view.populate(('Romans', 2), 'KJV')
        assert view._begin_btn.get_visible()
        assert 'plan' in view._begin_btn.get_label().lower()
        assert view._begin_target is None      # the door goes to the plans

    def test_a_finished_plan_stops_counting_days(self, view, plan):
        plan['day'] = 99
        plan['done'] = set(range(30))
        view.populate(('Romans', 2), 'KJV')
        # The plan's own name, whose words are its own — what must be gone
        # is the running count ("— day 30") the plan page appends.
        assert view._kicker.get_text() == 'Psalms in 30 Days'
        assert '—' not in view._kicker.get_text()

    def test_a_day_with_nothing_appointed_offers_continue_plainly(
            self, view, plan, monkeypatch):
        # The only state left where the page has no primary door: the "Or"
        # must not stand alone above it.
        monkeypatch.setattr(reading_plans, 'get_plan_days',
                            lambda _p: [[]] * plan['total'])
        plan['done'] = set(range(12))
        view.populate(('Romans', 2), 'KJV')
        assert not view._begin_btn.get_visible()
        assert not _words(view._continue_btn).startswith('Or ')

class TestALapsedSchedule:
    """A plan whose dates have run out but whose days have not been read.

    His: Psalms in 30 Days started 2026-07-19, two days read, opened on
    2026-09-13 — day index 56 of 30. The page said "Plan complete" over a
    panel that said "2 of 30 days read".
    """

    @pytest.fixture
    def lapsed(self, monkeypatch):
        state = {'day': 56, 'total': 30, 'done': {0, 1}}
        monkeypatch.setattr(reading_plans, '_cache', {
            'plan_id': 'p', 'start_dates': {'p': '2026-07-19'}})
        monkeypatch.setattr(reading_plans, 'today_index',
                            lambda _s: state['day'])
        monkeypatch.setattr(reading_plans, 'get_plan_days',
                            lambda _p: [[('Psalms', 100 + i)]
                                        for i in range(state['total'])])
        monkeypatch.setattr(reading_plans, 'plan_name',
                            lambda _p: 'Psalms in 30 Days')
        monkeypatch.setattr(reading_plans, 'get_completed',
                            lambda _p: set(state['done']))
        return state

    def test_it_is_not_called_complete(self, view, lapsed):
        view.populate(('Romans', 2), 'KJV')
        assert view._passage.get_text() != 'Plan complete'

    def test_it_offers_the_earliest_unread_day(self, view, lapsed):
        view.populate(('Romans', 2), 'KJV')
        assert 'day 3' in view._kicker.get_text()      # days 1 and 2 are read
        assert view._begin_target == ('Psalms', 102, 0)

    def test_a_gap_is_picked_up_at_the_gap(self, view, lapsed):
        lapsed['done'] = {0, 1, 5, 6}
        view.populate(('Romans', 2), 'KJV')
        assert view._begin_target == ('Psalms', 102, 0)   # day 3, not day 8

    def test_every_day_read_is_complete_whatever_the_date(self, view, lapsed):
        lapsed['done'] = set(range(30))
        view.populate(('Romans', 2), 'KJV')
        assert view._passage.get_text() == 'Plan complete'
