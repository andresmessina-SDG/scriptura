"""What each collecting door actually puts into a manuscript.

The doors themselves are menu rows on a live pane; what is worth holding is
the TEXT each one lands, because that is what a reader is left with in the
middle of their own prose — and the anchor beside it, without which a sermon
quotes a passage it is invisible at.
"""
import pytest

import annotation_dialogs
import annotations
import sermons


@pytest.fixture
def display():
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(annotations, 'ANNOTATIONS_FILE',
                        str(tmp_path / 'annotations.json'))
    monkeypatch.setattr(annotations, '_cache', None)
    monkeypatch.setattr(annotations, '_verse_map_cache', {})
    monkeypatch.setattr(sermons, 'SERMONS_FILE', str(tmp_path / 'sermons.json'))
    monkeypatch.setattr(sermons, '_cache', None)
    return tmp_path


class _Pane:
    """The three fields `collected_quote` reads off a pane."""

    def __init__(self, module='KJVA', book='Matthew', chapter=13):
        self.module = module
        self.book = book
        self.chapter = chapter


@pytest.fixture
def chapter(monkeypatch):
    """One chapter of rendered verses, as `content.load_chapter` returns
    them — markup included, because stripping it is part of the job."""
    monkeypatch.setattr(
        annotation_dialogs.content, 'load_chapter',
        lambda module, book, ch: [
            (3, '<w>Behold</w>, a sower went forth to sow;'),
            (4, 'And when he sowed, some seeds fell by the way side'),
        ])


# ── The verse door ──────────────────────────────────────────────────────────

def test_a_collected_verse_is_a_quote_and_a_reference(isolated, chapter):
    text, anchor = annotation_dialogs.collected_quote(_Pane(), [3])
    assert text == '> Behold, a sower went forth to sow; — Matthew 13:3'
    assert anchor == {'book': 'Matthew', 'chapter': 13, 'verses': [3]}


def test_a_commentary_note_is_quoted_as_the_commentators(
        isolated, chapter, monkeypatch):
    """It went in as `> … — Matthew 13:3`: the commentator's words, signed
    as the verse's."""
    monkeypatch.setattr(annotation_dialogs.sword_bridge, 'module_type',
                        lambda module: 'Commentaries')
    monkeypatch.setattr(annotation_dialogs.module_labels, 'display_name',
                        lambda module: 'Matthew Henry (Concise)')
    text, anchor = annotation_dialogs.collected_quote(_Pane('MHCC'), [3])
    assert text == ('> Behold, a sower went forth to sow; '
                    '— Matthew Henry (Concise), on Matthew 13:3')
    # Still filed under the verse it comments on.
    assert anchor['book'] == 'Matthew' and anchor['chapter'] == 13
    # A selection is quoted and not the whole note, which can run a page.
    assert annotation_dialogs.collected_quote(
        _Pane('MHCC'), [3], 'a sower went forth')[0] == (
        '> a sower went forth — Matthew Henry (Concise), on Matthew 13:3')
    # And with no words to quote there is nothing to sign.
    assert annotation_dialogs.collected_quote(
        _Pane('MHCC'), [99])[0] == 'Matthew 13:99'



def test_collected_verses_run_together_under_one_reference(isolated, chapter):
    text, anchor = annotation_dialogs.collected_quote(_Pane(), [3, 4])
    assert text.endswith('— Matthew 13:3–4')
    assert 'way side' in text
    assert anchor['verses'] == [3, 4]


def test_a_verse_the_module_cannot_render_still_collects_its_reference(
        isolated, chapter):
    text, _anchor = annotation_dialogs.collected_quote(_Pane(), [99])
    assert text == 'Matthew 13:99'


def test_disjoint_verses_are_not_cited_as_a_run(isolated, monkeypatch):
    monkeypatch.setattr(
        annotation_dialogs.content, 'load_chapter',
        lambda module, book, ch: [(3, 'Three.'), (4, 'Four.'), (5, 'Five.')])
    text, anchor = annotation_dialogs.collected_quote(_Pane(), [5, 3])
    assert text == '> Three. Five. — Matthew 13:3, 5'
    assert anchor['verses'] == [3, 5]


def test_escaped_text_survives_the_quote(isolated, monkeypatch):
    monkeypatch.setattr(
        annotation_dialogs.content, 'load_chapter',
        lambda module, book, ch: [(3, '<w>a</w> &lt;b&gt; &amp; c')])
    text, _anchor = annotation_dialogs.collected_quote(_Pane(), [3])
    assert text == '> a <b> & c — Matthew 13:3'


def test_the_anchor_is_app_space(isolated, chapter, monkeypatch):
    """The pane speaks its module's numbering; an anchor holds the app's.
    A Synodal psalter's verse 1 is app verse 0, and a sermon anchored to the
    module's number would sit on the line above."""
    monkeypatch.setattr(annotations, 'app_verse',
                        lambda module, book, ch, v: v - 1)
    _text, anchor = annotation_dialogs.collected_quote(_Pane(), [3])
    assert anchor['verses'] == [2]


# ── The lexicon door ────────────────────────────────────────────────────────

def _lexicon(display):
    import lexicon_panel
    return lexicon_panel.LexiconPanel()


def test_the_lexicon_collects_a_gloss_not_the_article(isolated, display):
    panel = _lexicon(display)
    panel._current_strong = 'G4687'
    panel._brief_text = (
        '<b>σπείρω</b>, speirō\n'
        '<b>to sow, scatter seed</b>. Of the word of God, Mk 4:14. '
        'Metaphorically, of sowing to the Spirit, Gal 6:8.')
    assert panel.collected_gloss() == (
        'σπείρω (G4687) — to sow, scatter seed')


def test_a_one_line_entry_collects_as_itself(isolated, display):
    panel = _lexicon(display)
    panel._current_strong = 'H3068'
    panel._brief_text = 'יְהֹוָה Yehovah'
    # A left-to-right mark first: the line is English, though Hebrew opens it.
    assert panel.collected_gloss() == '\u200eיְהֹוָה Yehovah (H3068)'


def test_an_empty_lexicon_collects_nothing(isolated, display):
    panel = _lexicon(display)
    panel._brief_text = ''
    assert panel.collected_gloss() == ''


def test_the_lexicon_offers_the_door_only_when_a_sermon_exists(isolated,
                                                              display):
    panel = _lexicon(display)
    panel._sync_collect_button(True)
    assert not panel._collect_btn.get_visible()
    sermons.save('s1', title='The Sower Went Forth')
    panel._sync_collect_button(True)
    assert panel._collect_btn.get_visible()
    assert 'Sower' in panel._collect_btn.get_tooltip_text()


def test_the_lexicon_offers_no_door_with_no_entry_on_screen(isolated,
                                                            display):
    sermons.save('s1', title='The Sower Went Forth')
    panel = _lexicon(display)
    panel._sync_collect_button(False)
    assert not panel._collect_btn.get_visible()


# ── The target ──────────────────────────────────────────────────────────────

def test_every_door_aims_at_the_sermon_last_written_in(isolated):
    """Named in the row, so it can never be wrong about where the words
    went — and not a pin, which is one more thing to get out of sync."""
    sermons.save('s1', title='The Sower Went Forth')
    sermons.save('s2', title='The Least of All Seeds')
    assert sermons.most_recent()['title'] == 'The Least of All Seeds'
    sermons.save('s1', title='The Sower Went Forth', body='more')
    assert sermons.most_recent()['title'] == 'The Sower Went Forth'


def test_a_note_filed_under_many_verses_is_quoted_once_and_cited_whole(
        isolated, monkeypatch):
    """Matthew Henry (Concise) files its note on John 3:1-8 under each of
    the eight verses: three chosen quoted it three times, and one chosen
    cited it as a note on that verse alone."""
    import passage_export
    monkeypatch.setattr(annotation_dialogs.content, 'load_chapter',
                        lambda module, book, ch: [
                            (1, 'Nicodemus came by night.'),
                            (2, 'Nicodemus came by night.'),
                            (3, 'Nicodemus came by night.'),
                            (4, 'The wind bloweth.'),
                            (5, '')])
    monkeypatch.setattr(annotation_dialogs.sword_bridge, 'module_type',
                        lambda module: 'Commentaries')
    monkeypatch.setattr(annotation_dialogs.module_labels, 'display_name',
                        lambda module: 'Matthew Henry (Concise)')
    pane = _Pane('MHCC', 'John', 3)
    for chosen in ([1, 2, 3], [2]):
        text, anchor = annotation_dialogs.collected_quote(pane, chosen)
        assert text == ('> Nicodemus came by night. '
                        '— Matthew Henry (Concise), on John 3:1–3')
        assert anchor['verses'] == [1, 2, 3]
    # A verse with no note of its own gathers no others to it.
    assert annotation_dialogs.collected_quote(pane, [5])[0] == 'John 3:5'
    assert [v for v, _h in passage_export.passage_rows(
        'MHCC', 'John', 3, [1, 2, 3, 4])] == [1, 4]
    # A Bible's verses are never folded together, alike or not.
    monkeypatch.setattr(annotation_dialogs.sword_bridge, 'module_type',
                        lambda module: 'Biblical Texts')
    assert [v for v, _h in passage_export.passage_rows(
        'KJV', 'John', 3, [1, 2, 3])] == [1, 2, 3]


def test_the_reference_written_is_in_app_numbering(isolated, chapter,
                                                   monkeypatch):
    """A Synodal Psalm 51 prints its first verse as 3. The door wrote
    "51:3", which the body reads in app numbering: the link opened two
    verses below the words quoted."""
    monkeypatch.setattr(annotations, 'app_verse',
                        lambda module, book, chapter, verse: verse - 3)
    text, anchor = annotation_dialogs.collected_quote(_Pane(), [4])
    assert text.endswith('— Matthew 13:1') and anchor['verses'] == [1]
    # The title line is app verse 0, and is cited as verse 1.
    text, anchor = annotation_dialogs.collected_quote(_Pane(), [3, 4])
    assert text.endswith('— Matthew 13:1') and anchor['verses'] == [0, 1]


def test_only_a_commentary_pane_quotes_its_selection(monkeypatch):
    """In a Bible half a verse under the verse's reference misquotes, so the
    door takes whole verses there whatever is selected."""
    from gi.repository import Gtk
    buf = Gtk.TextBuffer()
    buf.set_text('Christ is the  sower,\nand the seed is the word.')
    buf.select_range(buf.get_iter_at_offset(0), buf.get_iter_at_offset(34))
    pane = _Pane('MHCC')
    pane._buffer = buf
    kind = ['Commentaries']
    monkeypatch.setattr(annotation_dialogs.sword_bridge, 'module_type',
                        lambda module: kind[0])
    assert annotation_dialogs._selected_comment(pane) == (
        'Christ is the sower, and the seed')
    kind[0] = 'Biblical Texts'
    assert annotation_dialogs._selected_comment(pane) == ''
    kind[0] = 'Commentaries'
    buf.select_range(buf.get_start_iter(), buf.get_start_iter())
    assert annotation_dialogs._selected_comment(pane) == ''


def test_a_voice_of_the_church_is_signed_by_the_one_who_said_it(
        isolated, monkeypatch):
    import catena_reader
    sermons.save('s1', title='The Sower', body='Words.')
    landed = []

    class _Root:
        def collect_into_sermon(self, *args):
            landed.append(args)

    class _Btn:
        def get_root(self):
            return _Root()

    reader = catena_reader.CatenaReader.__new__(catena_reader.CatenaReader)
    reader._book, reader._chapter, reader._verse = 'John', 3, 16
    entry = {'author': 'Augustine of Hippo', 'author_suffix': '',
             'year': 416, 'source_title': 'Tractates on John',
             'start': 3_000_016, 'end': 3_000_021}
    reader._on_collect(_Btn(), entry, 'God so loved\n\nthe world.')
    (sermon_id, text, anchor), = landed
    assert sermon_id == 's1'
    assert text == '> God so loved the world. ' + reader._citation(entry)
    assert 'Augustine' in text and text.endswith(
        '(died 430), Tractates on John, on John 3:16–21')
    assert anchor == {'book': 'John', 'chapter': 3, 'verses': [16]}
