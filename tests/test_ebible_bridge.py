"""Tests for ebible_bridge.py — USFM parsing + SQLite-backed verse storage.

Pure-Python: redirects the module-level _DB path to a tmp file so the
SQLite layer is testable without touching real user data. No network
calls — download_translation_sync / download_catalog_sync are not tested
here (they need real eBible.org reachability)."""

import sqlite3

import pytest

import ebible_bridge as eb


# ── PREFIX guard ────────────────────────────────────────────────────────────

def test_is_ebible_module():
    assert eb.is_ebible_module('eBible: engwebp')
    assert eb.is_ebible_module('eBible: ')  # prefix alone still matches
    assert not eb.is_ebible_module('KJVA')
    assert not eb.is_ebible_module('')
    assert not eb.is_ebible_module(None)
    assert not eb.is_ebible_module(123)


# ── _apply_char — USFM inline marker → HTML ─────────────────────────────────

def test_apply_char_words_of_jesus():
    out = eb._apply_char(r'He said, \wj Truly I say to you\wj* now.')
    assert '<q who="Jesus">Truly I say to you</q>' in out


def test_apply_char_translator_addition():
    out = eb._apply_char(r'The Lord \add is\add* my shepherd.')
    assert '<transChange type="added">is</transChange>' in out


def test_apply_char_italic_emphasis():
    assert '<i>love</i>' in eb._apply_char(r'\em love\em*')
    assert '<i>faith</i>' in eb._apply_char(r'\it faith\it*')


def test_apply_char_strong_word_attribute_becomes_a_w_tag():
    """USFM \\w word|strong="G1234"\\w* becomes the <w> shape the reading
    view already reads for SWORD modules.

    This used to strip the number and keep only the word, which is why no
    eBible translation ever had a lexicon — the tagging was discarded at
    parse time and never reached the database.
    """
    out = eb._apply_char(r'\w God|strong="G2316"\w* loves us')
    assert out == '<w lemma="strong:G2316">God</w> loves us'
    assert '\\' not in out


def test_apply_char_unpads_the_strong_number():
    """eBible zero-pads (G0746), SWORD does not (G746), and the lexicon keys
    on SWORD's form — a padded number would miss every entry while still
    looking well-formed."""
    out = eb._apply_char(r'\w principio|strong="G0746"\w*')
    assert out == '<w lemma="strong:G746">principio</w>'


def test_apply_char_splits_a_word_standing_for_two_originals():
    """One rendered word can carry two source words; eBible comma-joins them
    and SWORD space-joins each with its own strong: prefix, which is what
    pane._extract_segments splits on."""
    out = eb._apply_char(r'\w nada|strong="G3761,G1520"\w*')
    assert out == '<w lemma="strong:G3761 strong:G1520">nada</w>'


def test_apply_char_leaves_a_word_with_no_number_bare():
    """An empty <w> would cost the renderer a segment and give the lexicon
    nothing to look up, so a word carrying other attributes but no strong=
    keeps only its text."""
    assert eb._apply_char(r'\w word|lemma="x"\w*') == 'word'


def test_apply_char_strong_word_without_attribute_keeps_text():
    out = eb._apply_char(r'\w Jesus\w* wept')
    assert 'Jesus wept' == out


def test_apply_char_strips_unknown_markers():
    out = eb._apply_char(r'plain \unknown text \unknown* here')
    assert '\\' not in out
    assert 'plain' in out and 'here' in out


def test_apply_char_collapses_whitespace_but_preserves_newlines():
    out = eb._apply_char('a   b\n   c')
    assert out == 'a b\nc'


def test_apply_char_strips_published_verse_number_spans():
    out = eb._apply_char(r'\va 2\va* And the Lord said')
    assert 'And the Lord said' in out
    assert '2' not in out  # the alt verse number is dropped


# ── _parse_usfm — small end-to-end samples ──────────────────────────────────

def _parse(s):
    """Verse dict only — most tests don't care about footnotes."""
    return eb._parse_usfm(s)[0]


def test_parse_basic_verse():
    usfm = r'''\id GEN Genesis
\c 1
\v 1 In the beginning God created the heavens and the earth.
\v 2 The earth was without form, and void.
'''
    verses = _parse(usfm)
    assert verses[('Genesis', 1, 1)].startswith('In the beginning')
    assert 'without form' in verses[('Genesis', 1, 2)]


def test_parse_verse_range_marker():
    """\\v 1-2 keys off the first number and drops the range suffix
    rather than leaking "-2" into the verse text."""
    usfm = '\\id GEN Genesis\n\\c 1\n\\v 1-2 In the beginning God created.\n'
    verses = _parse(usfm)
    assert verses[('Genesis', 1, 1)] == 'In the beginning God created.'


def test_apply_char_nested_marker():
    """Nested character markers (\\+wj … \\+wj*) are styled like their plain
    form, not leaked as raw tags."""
    out = eb._apply_char(r'\add an \+wj angel\+wj* spoke\add*')
    assert out == ('<transChange type="added">an '
                   '<q who="Jesus">angel</q> spoke</transChange>')
    assert '\\+' not in out


def test_parse_book_code_resolution():
    """USFM book codes are uppercased and looked up in _BOOK."""
    usfm = '\\id jhn John\n\\c 3\n\\v 16 For God so loved the world.\n'
    verses = _parse(usfm)
    assert ('John', 3, 16) in verses


def test_parse_skips_metadata_lines():
    usfm = r'''\id GEN
\h Genesis
\toc1 The First Book of Moses
\mt1 The First Book of Moses
\c 1
\v 1 In the beginning.
'''
    verses = _parse(usfm)
    # Only the verse survives — none of the metadata becomes content.
    assert list(verses.keys()) == [('Genesis', 1, 1)]
    assert verses[('Genesis', 1, 1)] == 'In the beginning.'


def test_parse_footnotes_become_anchors_cross_refs_stripped():
    usfm = r'''\id GEN
\c 1
\v 1 In the beginning\f + footnote text \f* God created\x + cross ref \x*.
'''
    verses, notes = eb._parse_usfm(usfm)
    text = verses[('Genesis', 1, 1)]
    # The note body moves out of the text into the notes dict; an anchor
    # (the same shape SWORD's filters emit) marks the attachment point.
    assert 'footnote' not in text
    assert '<note swordFootnote="1"/>' in text
    assert 'cross ref' not in text
    assert 'In the beginning' in text
    assert 'God created' in text
    assert notes[('Genesis', 1, 1)] == [(1, '', 'footnote text')]


def test_parse_footnote_numbering_restarts_per_verse():
    usfm = r'''\id GEN
\c 1
\v 1 First\f + \fr 1:1 \ft origin note\f* verse.
\v 2 Second\f + \ft note a\f* verse\f + \ft note b\f* here.
'''
    verses, notes = eb._parse_usfm(usfm)
    assert verses[('Genesis', 1, 1)].count('swordFootnote="1"') == 1
    v2 = verses[('Genesis', 1, 2)]
    assert '<note swordFootnote="1"/>' in v2
    assert '<note swordFootnote="2"/>' in v2
    # \fr origin renders bold, \ft text plain.
    assert notes[('Genesis', 1, 1)] == [
        (1, '', '<hi type="bold">1:1</hi> origin note')]
    assert notes[('Genesis', 1, 2)] == [(1, '', 'note a'), (2, '', 'note b')]


def test_parse_footnote_quotation_italicised():
    usfm = ('\\id GEN\n\\c 1\n'
            '\\v 6 God said\\f + \\fr 1:6 \\ft Or \\fq expanse\\f*.\n')
    _, notes = eb._parse_usfm(usfm)
    assert notes[('Genesis', 1, 6)] == [
        (1, '', '<hi type="bold">1:6</hi> Or <i>expanse</i>')]


def test_parse_footnote_in_heading_dropped():
    usfm = ('\\id GEN\n\\c 1\n'
            '\\s1 The Creation\\f + \\ft heading note\\f*\n'
            '\\v 1 In the beginning.\n')
    verses, notes = eb._parse_usfm(usfm)
    assert verses[('Genesis', 1, 1)].startswith('<title>The Creation</title>')
    assert 'heading note' not in verses[('Genesis', 1, 1)]
    assert notes == {}


def test_parse_section_heading_attached_to_next_verse():
    usfm = r'''\id GEN
\c 1
\s1 The Creation
\v 1 In the beginning God created.
'''
    verses = _parse(usfm)
    assert verses[('Genesis', 1, 1)].startswith('<title>The Creation</title>')
    assert 'In the beginning' in verses[('Genesis', 1, 1)]


def test_parse_marks_that_begin_like_others_leave_no_letters():
    r"""\pmo is not \p, \pi1 not \p, \qa not \q: each left its tail in the
    text ("saying, i1", "mo")."""
    verses = _parse('\\id EZR\n\\c 1\n\\v 1 writing, saying,\n\\pi1\n'
                    '\\pmo\n\\pm “Thus says Cyrus\n\\v 2 The LORD\n')
    assert verses[('Ezra', 1, 1)] == 'writing, saying, “Thus says Cyrus'


def test_parse_line_opening_on_a_marked_word_keeps_its_strongs():
    verses = _parse('\\id GEN\n\\c 1\n\\v 1 In\n'
                    '\\w God|strong="H0430"\\w* made\n')
    assert verses[('Genesis', 1, 1)] == 'In <w lemma="strong:H430">God</w> made'


def test_parse_headings_keep_their_kind_order_and_place():
    verses = _parse('\\id SNG\n\\c 3\n\\ms1 BOOK I\n'
                    '\\s1 \\w Save|strong="H1"\\w* Me\n'
                    '\\d A \\w Psalm|strong="H4210"\\w* of David\n'
                    '\\v 1 Draw me.\n\\sp Friends\n\\q1 We will be glad.\n'
                    '\\qa BETH\n\\v 2 Dark am I.\n\\d For the choir\n')
    assert verses[('Song of Solomon', 3, 1)] == (
        '<title>BOOK I</title> <title>Save Me</title> <title type="psalm">A '
        '<w lemma="strong:H4210">Psalm</w> of David</title> Draw me. '
        '<title>Friends</title>\n\u2003We will be glad.')
    assert verses[('Song of Solomon', 3, 2)] == (
        '<title type="acrostic">BETH</title> Dark am I. '
        '<title type="psalm">For the choir</title>')
    assert eb._plain_text(verses[('Song of Solomon', 3, 2)]) == 'Dark am I.'


def test_parse_a_verse_number_given_twice_loses_no_words():
    verses = _parse('\\id JOB\n\\c 41\n\\v 3 Will it beg?\n\\v 3 Will it speak?\n')
    assert verses[('Job', 41, 3)] == 'Will it beg? Will it speak?'


def test_parse_red_letter_through_full_pipeline():
    usfm = r'''\id JHN
\c 3
\v 16 \wj For God so loved the world\wj*, that he gave his only Son.
'''
    verses = _parse(usfm)
    assert '<q who="Jesus">For God so loved the world</q>' in verses[('John', 3, 16)]


def test_parse_poetry_lines_indented():
    usfm = r'''\id PSA
\c 23
\v 1 The LORD is my shepherd.
\q1 I shall not want.
\q2 He maketh me to lie down.
'''
    verses = _parse(usfm)
    text = verses[('Psalms', 23, 1)]
    # Poetry lines are prefixed with newline + em-space indent.
    assert 'shepherd' in text
    assert 'shall not want' in text
    assert 'lie down' in text
    assert '\n' in text


def test_parse_multiple_books_in_one_file():
    """USFM normally has one book per file, but the parser should still
    handle a sequence correctly if it sees one."""
    usfm = r'''\id GEN
\c 1
\v 1 First.
\id EXO
\c 1
\v 1 Names of children.
'''
    verses = _parse(usfm)
    assert verses[('Genesis', 1, 1)] == 'First.'
    assert verses[('Exodus', 1, 1)] == 'Names of children.'


def test_parse_paragraph_marker_with_inline_text():
    """\\p sometimes carries text on the same line — it must attach to
    the currently open verse."""
    usfm = r'''\id JHN
\c 1
\v 1 In the beginning was the Word,
\p and the Word was with God.
'''
    verses = _parse(usfm)
    assert 'In the beginning' in verses[('John', 1, 1)]
    assert 'with God' in verses[('John', 1, 1)]


def test_parse_empty_input_yields_nothing():
    assert eb._parse_usfm('') == ({}, {})


def test_parse_only_metadata_yields_nothing():
    assert eb._parse_usfm('\\id GEN\n\\h Genesis\n\\mt1 Genesis\n') == ({}, {})


# ── SQLite-backed API (with isolated DB) ────────────────────────────────────

@pytest.fixture
def db(tmp_path, monkeypatch):
    """Point _DB at a tmp file and clear the thread-local connection
    cache so the next _db() call opens against the new path."""
    monkeypatch.setattr(eb, '_DB', str(tmp_path / 'ebible.db'))
    # Versification is detected from the stored text and memoised by id, so
    # a detection made against a previous tmp DB would answer for this one.
    eb._forget_v11n()
    # _conn_local is threading.local() — clear any cached conn so the
    # new test gets a fresh DB pointing at the tmp path.
    if hasattr(eb._conn_local, 'conn'):
        try:
            eb._conn_local.conn.close()
        except Exception:
            pass
        del eb._conn_local.conn

    # Seed: one translation with a handful of verses.
    conn = eb._db()
    conn.execute(
        'INSERT INTO translations '
        '(id, title, language, lang_code, copyright, license) '
        'VALUES (?,?,?,?,?,?)',
        ('engwebp', 'WEB', 'English', 'en', '© WEB', 'Public Domain'))
    conn.executemany(
        'INSERT INTO verses (translation, book, chapter, verse, text) '
        'VALUES (?,?,?,?,?)',
        [('engwebp', 'John', 3, 16, 'For God so loved the world'),
         ('engwebp', 'John', 3, 17, 'For God did not send his Son to condemn'),
         ('engwebp', 'Genesis', 1, 1, 'In the beginning God created'),
         ('engwebp', 'Genesis', 1, 2, 'And the earth was without form')])
    conn.executemany(
        'INSERT INTO notes VALUES (?,?,?,?,?,?,?)',
        [('engwebp', 'Genesis', 1, 1, 1, '', 'Or <i>when God began</i>'),
         ('engwebp', 'Genesis', 1, 2, 1, '', 'Hebrew <i>tohu</i>'),
         ('engwebp', 'Genesis', 1, 2, 2, '', 'second note')])
    conn.commit()
    yield tmp_path
    if hasattr(eb._conn_local, 'conn'):
        try:
            eb._conn_local.conn.close()
        except Exception:
            pass
        del eb._conn_local.conn


def test_titles_above_a_verse_are_handed_over_apart_from_it(db):
    eb._db().execute(
        "INSERT INTO verses VALUES ('engwebp', 'Psalms', 3, 1, 'LORD', "
        "'<title>BOOK</title> <title type=\"psalm\">Of David</title> LORD')")
    ref = ('eBible: engwebp', 'Psalms', 3)
    assert [h.strip() for _v, h in eb.load_chapter(*ref)] == ['LORD']
    assert eb.chapter_headings(*ref) == {1: ['BOOK']}
    assert eb.chapter_titles(*ref) == {1: ['Of David']}


def test_installed_translations(db):
    rows = eb.installed_translations()
    assert len(rows) == 1
    tid, title, lang, code, copyr, lic = rows[0]
    assert tid == 'engwebp'
    assert title == 'WEB'
    assert code == 'en'


def test_module_names(db):
    assert eb.module_names() == ['eBible: engwebp']


def test_display_name(db):
    # The key carries the stable id; the friendly title is resolved from
    # the DB for display.
    assert eb.display_name('eBible: engwebp') == 'WEB'
    # Unknown id falls back to the id itself rather than blowing up.
    assert eb.display_name('eBible: zzz') == 'zzz'


def test_duplicate_titles_get_distinct_keys(db):
    """Two translations can share a shortTitle; identity must stay
    distinct (keyed on the id), or one would shadow the other in
    loading, search, and annotations."""
    conn = eb._db()
    conn.execute('INSERT INTO translations '
                 '(id, title, language, lang_code, copyright, license) '
                 'VALUES (?,?,?,?,?,?)',
                 ('engwebp2', 'WEB', 'English', 'en', '© WEB2', 'PD'))
    conn.execute('INSERT INTO verses (translation, book, chapter, verse, text) VALUES (?,?,?,?,?)',
                 ('engwebp2', 'John', 3, 16, 'A different WEB rendering'))
    conn.commit()
    assert set(eb.module_names()) == {'eBible: engwebp', 'eBible: engwebp2'}
    # Each key resolves to its own text, not the other's.
    assert eb.load_chapter('eBible: engwebp', 'John', 3)[0][1] \
        == 'For God so loved the world'
    assert eb.load_chapter('eBible: engwebp2', 'John', 3)[0][1] \
        == 'A different WEB rendering'
    # Colliding titles are disambiguated by id so the dropdown labels
    # aren't identical.
    assert eb.display_name('eBible: engwebp') == 'WEB (engwebp)'
    assert eb.display_name('eBible: engwebp2') == 'WEB (engwebp2)'


def test_installed_ids(db):
    assert eb.installed_ids() == {'engwebp'}


def test_schema_version_stamped(db):
    """A fresh DB carries the current v5 stamp (v1 base tables + v2 FTS
    index + v3 notes + v4 markup column + v5 import stamps), locking in the
    migration hook."""
    conn = eb._db()
    assert conn.execute('PRAGMA user_version').fetchone()[0] == 5


# ── Import stamps: what makes an installed translation stale ────────────────

def test_an_old_import_reads_as_version_one(db):
    """The fixture seeds a row the way every pre-stamp install left one —
    both columns NULL. That has to read as the older parser, not as current,
    or the texts this was built for would never be offered an update."""
    assert eb.import_stamps() == {'engwebp': ('', 1)}


def test_a_download_stamps_what_it_imported(db, monkeypatch):
    """The stamp is written by the same call that writes the text, so a
    finished download is the only thing that can clear a stale row."""
    import io as _io
    import urllib.request
    import zipfile as _zipfile

    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, 'w') as z:
        z.writestr('01-GENengwebp.usfm',
                   '\\id GEN\n\\c 1\n\\v 1 In the beginning\n'
                   '\\v 2 And the earth\n')

    monkeypatch.setattr(urllib.request, 'urlopen',
                        lambda req, timeout=None: _io.BytesIO(buf.getvalue()))
    eb.download_translation_sync(
        'engwebp', {'translationId': 'engwebp', 'shortTitle': 'WEB',
                    'UpdateDate': '2026-08-08'})
    assert eb.import_stamps() == {'engwebp': ('2026-08-08', eb.IMPORT_VERSION)}


def _serve_usfm(monkeypatch, usfm):
    import io as _io
    import urllib.request
    import zipfile as _zipfile

    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, 'w') as z:
        if usfm is not None:
            z.writestr('01-GENengwebp.usfm', usfm)

    monkeypatch.setattr(urllib.request, 'urlopen',
                        lambda req, timeout=None: _io.BytesIO(buf.getvalue()))


@pytest.mark.parametrize('usfm', [None, '\\id GEN\n\\c 1\n\\v 1 Only one\n'])
def test_an_update_that_parses_too_little_keeps_the_text(db, monkeypatch,
                                                         usfm):
    """The old rows are deleted before the new ones go in. A download that
    parsed to nothing (or to a quarter of the text) used to leave an empty
    Bible behind; now it is refused and the installed copy stays whole."""
    _serve_usfm(monkeypatch, usfm)
    with pytest.raises(eb.TooFewVerses):
        eb.download_translation_sync(
            'engwebp', {'translationId': 'engwebp', 'shortTitle': 'WEB'})
    conn = eb._db()
    assert conn.execute("SELECT COUNT(*) FROM verses "
                        "WHERE translation='engwebp'").fetchone()[0] == 4
    assert eb.installed_ids() == {'engwebp'}


def test_failed_update_rolls_back_before_next_download(db, monkeypatch):
    """A parsed number too large for SQLite fails after the old rows were
    deleted and one new verse inserted. The lane reuses this connection:
    another download must never commit those half-finished changes."""
    conn = eb._db()
    before = {table: conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()
              for table in ('verses', 'notes', 'translations')}
    _serve_usfm(monkeypatch,
                '\\id GEN\n\\c 1\n\\v 1 Replacement\n'
                '\\c 99999999999999999999\n\\v 1 Invalid chapter\n')
    with pytest.raises(OverflowError):
        eb.download_translation_sync('engwebp', {})
    assert not conn.in_transaction
    for table, rows in before.items():
        assert conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall() == rows

    _serve_usfm(monkeypatch, '\\id GEN\n\\c 1\n\\v 1 Another Bible\n')
    eb.download_translation_sync('other', {})
    with sqlite3.connect(eb._DB) as reader:
        for table, rows in before.items():
            key = 'id' if table == 'translations' else 'translation'
            assert reader.execute(f'SELECT * FROM {table} WHERE {key}=? ORDER BY rowid',
                                  ('engwebp',)).fetchall() == rows
    # Rollback keeps the external-content FTS index consistent too.
    assert len(eb.search_module(eb.PREFIX + 'engwebp', 'God')) == 3
    assert eb.search_module(eb.PREFIX + 'engwebp', 'Replacement') == []


def test_failed_removal_rolls_back_verses_and_notes(db):
    conn = eb._db()
    before = {table: conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()
              for table in ('verses', 'notes', 'translations')}
    conn.execute('CREATE TRIGGER refuse_removal BEFORE DELETE ON translations '
                 "BEGIN SELECT RAISE(ABORT, 'removal failed'); END")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError, match='removal failed'):
        eb.remove_translation('engwebp')
    assert not conn.in_transaction
    for table, rows in before.items():
        assert conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall() == rows
    assert len(eb.search_module(eb.PREFIX + 'engwebp', 'God')) == 3


def test_source_date_prefers_the_update_date():
    assert eb.source_date({'UpdateDate': '2026-08-08',
                           'sourceDate': '2020-10-09'}) == '2026-08-08'
    assert eb.source_date({'sourceDate': '2020-10-09'}) == '2020-10-09'


def test_source_date_drops_what_it_cannot_order():
    """A third party's CSV; a date that cannot be compared is worse than no
    date, because comparing it would give a confident wrong answer."""
    assert eb.source_date({'UpdateDate': 'Aug 2026'}) == ''
    assert eb.source_date({'UpdateDate': ''}) == ''
    assert eb.source_date({}) == ''


def test_update_reason_older_parser():
    assert eb.update_reason(('2026-08-08', 1),
                            {'UpdateDate': '2026-08-08'}) == 'parser'


def test_update_reason_newer_upstream():
    assert eb.update_reason(('2026-05-16', eb.IMPORT_VERSION),
                            {'UpdateDate': '2026-08-08'}) == 'source'


def test_update_reason_current():
    assert eb.update_reason(('2026-08-08', eb.IMPORT_VERSION),
                            {'UpdateDate': '2026-08-08'}) is None
    # An older upstream date than the copy on disk is not an update.
    assert eb.update_reason(('2026-08-08', eb.IMPORT_VERSION),
                            {'UpdateDate': '2026-05-16'}) is None


def test_update_reason_undatable_catalogue_entry():
    """With no date to compare, a current import stays current — a missing
    date must not read as 'newer'."""
    assert eb.update_reason(('2026-08-08', eb.IMPORT_VERSION), {}) is None


def test_stamps_migrate_onto_a_v4_database(tmp_path, monkeypatch):
    """A user's existing DB has the six-column table and stamps 4. Opening it
    must add the columns in place, keep the rows, and read them as stale."""
    path = str(tmp_path / 'ebible.db')
    conn = sqlite3.connect(path)
    conn.execute('''CREATE TABLE translations (
        id TEXT PRIMARY KEY, title TEXT, language TEXT, lang_code TEXT,
        copyright TEXT, license TEXT)''')
    conn.execute('INSERT INTO translations VALUES (?,?,?,?,?,?)',
                 ('latVUC', 'Vulgate', 'Latin', 'la', '', 'PD'))
    conn.execute('PRAGMA user_version = 4')
    conn.commit()
    conn.close()

    monkeypatch.setattr(eb, '_DB', path)
    if hasattr(eb._conn_local, 'conn'):
        eb._conn_local.conn.close()
        del eb._conn_local.conn
    try:
        assert eb.import_stamps() == {'latVUC': ('', 1)}
        assert eb._db().execute(
            'PRAGMA user_version').fetchone()[0] == 5
    finally:
        eb._conn_local.conn.close()
        del eb._conn_local.conn


def test_module_language(db):
    assert eb.module_language('eBible: engwebp') == 'en'


def test_module_language_unknown(db):
    assert eb.module_language('eBible: Nonexistent') == ''


def test_module_info_known(db):
    info = eb.module_info('eBible: engwebp')
    assert info['language'] == 'en'
    assert info['copyright'] == '© WEB'
    assert info['license'] == 'Public Domain'
    assert info['type'] == 'eBible translation'
    # The title, not the language's own name ('English', 'Latine').
    assert info['description'] == 'WEB'


def test_module_info_unknown_still_returns_shape(db):
    info = eb.module_info('eBible: Nonexistent')
    # Shape contract: all expected keys present, even if empty.
    assert set(info.keys()) >= {'name', 'description', 'version', 'copyright',
                                 'license', 'about', 'language', 'type'}
    assert info['type'] == 'eBible translation'


def test_load_chapter(db):
    verses = eb.load_chapter('eBible: engwebp', 'John', 3)
    assert verses == [(16, 'For God so loved the world'),
                      (17, 'For God did not send his Son to condemn')]


def test_load_chapter_missing_returns_empty(db):
    assert eb.load_chapter('eBible: engwebp', 'Revelation', 22) == []


def test_search_case_insensitive(db):
    results = eb.search_module('eBible: engwebp', 'GOD')
    books = {(b, c, v) for (b, c, v, _t) in results}
    assert ('John', 3, 16) in books
    assert ('John', 3, 17) in books
    assert ('Genesis', 1, 1) in books


def test_search_case_sensitive(db):
    # 'world' is lowercase in the seed.
    assert len(eb.search_module('eBible: engwebp', 'world', case_sensitive=True)) == 1
    # 'World' (capital) shouldn't match.
    assert eb.search_module('eBible: engwebp', 'World', case_sensitive=True) == []


def test_search_AND_across_words(db):
    """Both 'God' AND 'world' should land only on John 3:16."""
    results = eb.search_module('eBible: engwebp', 'God world')
    assert len(results) == 1
    assert results[0][:3] == ('John', 3, 16)


def test_search_case_insensitive_non_ascii(db):
    """Case-insensitive search folds non-ASCII too — a lowercase Greek
    query matches a verse with a capital (accented) initial, which plain
    SQLite LIKE/LOWER (ASCII-only) would miss."""
    conn = eb._db()
    conn.execute('INSERT INTO verses (translation, book, chapter, verse, text) VALUES (?,?,?,?,?)',
                 ('engwebp', 'John', 1, 1, 'Ἰησοῦς Χριστός'))
    conn.commit()
    results = eb.search_module('eBible: engwebp', 'ἰησοῦς')
    assert ('John', 1, 1) in {(b, c, v) for (b, c, v, _t) in results}


def test_search_wildcards_are_literal(db):
    """LIKE/GLOB metacharacters in a query match literally, not as wildcards."""
    conn = eb._db()
    conn.executemany('INSERT INTO verses (translation, book, chapter, verse, text) VALUES (?,?,?,?,?)',
                     [('engwebp', 'Mark', 1, 1, 'gave 100% effort'),
                      ('engwebp', 'Mark', 1, 2, 'gave one hundred percent'),
                      ('engwebp', 'Mark', 1, 3, 'the [Lord] reigns')])
    conn.commit()
    # '%' must not act as a LIKE wildcard.
    pct = {(b, c, v) for (b, c, v, _t) in eb.search_module('eBible: engwebp', '100%')}
    assert pct == {('Mark', 1, 1)}
    # '[' must not act as a GLOB character class.
    brk = {(b, c, v) for (b, c, v, _t)
           in eb.search_module('eBible: engwebp', '[Lord]', case_sensitive=True)}
    assert brk == {('Mark', 1, 3)}


def test_search_empty_query_returns_empty(db):
    assert eb.search_module('eBible: engwebp', '') == []
    assert eb.search_module('eBible: engwebp', '   ') == []


def test_search_word_boundary_not_substring(db):
    """FTS5 fix: a word query no longer matches inside another word, as the
    old LIKE '%art%' did ('art' must not match 'heart')."""
    conn = eb._db()
    conn.execute('INSERT INTO verses (translation, book, chapter, verse, text) VALUES (?,?,?,?,?)',
                 ('engwebp', 'Psalms', 119, 11, 'hidden in my heart'))
    conn.commit()
    assert eb.search_module('eBible: engwebp', 'art') == []


def test_search_phrase(db):
    """A quoted phrase matches adjacent words in order; a loose AND of the
    same words anywhere does not constrain order."""
    phrase = {r[:3] for r in eb.search_module('eBible: engwebp', '"loved the world"')}
    assert phrase == {('John', 3, 16)}
    assert eb.search_module('eBible: engwebp', '"world loved"') == []


def test_search_exclude(db):
    res = {r[:3] for r in eb.search_module('eBible: engwebp', 'God -world')}
    assert ('John', 3, 16) not in res     # excluded — contains "world"
    assert ('John', 3, 17) in res
    assert ('Genesis', 1, 1) in res


def test_search_prefix(db):
    res = {r[:3] for r in eb.search_module('eBible: engwebp', 'creat*')}
    assert ('Genesis', 1, 1) in res       # matches "created"


def test_search_or(db):
    res = {r[:3] for r in eb.search_module('eBible: engwebp', 'beginning OR condemn')}
    assert ('Genesis', 1, 1) in res
    assert ('John', 3, 17) in res


def test_remove_translation(db):
    eb.remove_translation('engwebp')
    assert eb.installed_ids() == set()
    assert eb.load_chapter('eBible: engwebp', 'John', 3) == []
    assert eb.chapter_footnotes('eBible: engwebp', 'Genesis', 1) == {}


def test_chapter_footnotes_shape(db):
    """Same {verse: [(marker_index, type, body)]} shape as
    sword_bridge.chapter_footnotes — marker_index as a string matching
    the swordFootnote anchor, ordered by (verse, n)."""
    notes = eb.chapter_footnotes('eBible: engwebp', 'Genesis', 1)
    assert notes == {1: [('1', '', 'Or <i>when God began</i>')],
                     2: [('1', '', 'Hebrew <i>tohu</i>'),
                         ('2', '', 'second note')]}


def test_chapter_footnotes_missing_chapter_empty(db):
    assert eb.chapter_footnotes('eBible: engwebp', 'John', 3) == {}


def test_module_has_footnotes(db):
    assert eb.module_has_footnotes('eBible: engwebp')
    # A translation with no stored notes (e.g. imported before the notes
    # table existed) reports False.
    assert not eb.module_has_footnotes('eBible: Nonexistent')


# ── catalog_entries — file-backed CSV cache ─────────────────────────────────

@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """Redirect the catalog CSV path."""
    monkeypatch.setattr(eb, '_CAT', str(tmp_path / 'catalog.csv'))
    return tmp_path


def test_catalog_entries_missing_file(catalog):
    assert eb.catalog_entries() == []


def test_catalog_entries_reads_csv(catalog):
    (catalog / 'catalog.csv').write_text(
        'translationId,shortTitle,languageName,languageCode\n'
        'engwebp,WEB,English,en\n'
        'spavbl,RVR,Spanish,es\n',
        encoding='utf-8')
    rows = eb.catalog_entries()
    assert len(rows) == 2
    assert rows[0]['translationId'] == 'engwebp'
    assert rows[1]['languageCode'] == 'es'


def test_catalog_entries_handles_utf8_bom(catalog):
    """eBible.org sometimes serves a UTF-8 BOM — DictReader needs the
    utf-8-sig encoding to not stick \\ufeff onto the first key."""
    (catalog / 'catalog.csv').write_bytes(
        b'\xef\xbb\xbftranslationId,shortTitle\nengwebp,WEB\n')
    rows = eb.catalog_entries()
    assert 'translationId' in rows[0]
    assert rows[0]['translationId'] == 'engwebp'


# ── the markup / text split (schema v4) ──────────────────────────────────────

def _store(conn, tid, book, chapter, verse, text, markup=None):
    conn.execute(
        'INSERT OR REPLACE INTO verses '
        '(translation, book, chapter, verse, text, markup) '
        'VALUES (?,?,?,?,?,?)', (tid, book, chapter, verse, text, markup))
    conn.commit()


def test_reading_prefers_the_markup_column(db):
    """`text` feeds the search index and `markup` feeds the reader, so the
    tagged form has to come back from load_chapter, not the plain one."""
    conn = eb._db()
    _store(conn, 'engwebp', 'John', 3, 16, 'God so loved',
           '<w lemma="strong:G2316">God</w> so loved')
    assert dict(eb.load_chapter('eBible: engwebp', 'John', 3))[16] == (
        '<w lemma="strong:G2316">God</w> so loved')


def test_reading_falls_back_to_text_for_rows_imported_before_the_split(db):
    """Translations imported under v3 kept their markup in `text` and have no
    `markup` at all. They must keep rendering exactly as they did rather than
    coming back blank."""
    conn = eb._db()
    _store(conn, 'engwebp', 'John', 3, 16,
           '<q who="Jesus">I am</q>', None)
    assert dict(eb.load_chapter('eBible: engwebp', 'John', 3))[16] == (
        '<q who="Jesus">I am</q>')


def test_search_does_not_match_tag_names(db):
    """The regression this split exists to prevent. The index is external
    content over `text`, so markup left in that column made every tag name a
    word: `who` matched every red-letter verse, and preserving Strong's would
    have added `lemma` and `strong` — the latter a real word a reader would
    search for."""
    conn = eb._db()
    _store(conn, 'engwebp', 'John', 3, 16, 'God so loved the world',
           '<q who="Jesus"><w lemma="strong:G2316">God</w></q> so loved '
           'the world<note swordFootnote="1"/>')
    for junk in ('who', 'lemma', 'strong', 'swordFootnote', 'note'):
        assert eb.search_module('eBible: engwebp', junk) == [], junk
    assert len(eb.search_module('eBible: engwebp', 'loved')) == 1


def test_plain_text_strips_every_tag_but_keeps_the_words():
    markup = ('<q who="Jesus"><w lemma="strong:G26">amor</w></q> de '
              '<transChange type="added">un</transChange> Dios'
              '<note swordFootnote="1"/>')
    assert eb._plain_text(markup) == 'amor de un Dios'


def test_import_stores_plain_in_text_and_tags_in_markup():
    """The decision the split turns on. `text` is what the FTS index reads,
    so a verse whose tags leaked into it would make every tag name — `who`,
    `lemma`, `strong` — a searchable word again."""
    rows = eb._verse_rows('spaRV1909', {
        ('John', 3, 16): '<w lemma="strong:G2316">Dios</w> amó al mundo',
        ('John', 3, 17): 'sin marcado ninguno',
    })
    by_verse = {r[3]: r for r in rows}
    assert by_verse[16][4] == 'Dios amó al mundo'          # text: plain
    assert by_verse[16][5] == '<w lemma="strong:G2316">Dios</w> amó al mundo'
    # An untagged verse stores no second copy of itself.
    assert by_verse[17][4] == 'sin marcado ninguno'
    assert by_verse[17][5] is None


def test_import_skips_verses_with_no_book():
    """A USFM file whose \\id never resolved yields keys with an empty book;
    they were dropped before the split and must still be."""
    assert eb._verse_rows('x', {('', 1, 1): 'orphan'}) == []


# ── Versification ───────────────────────────────────────────────────────────

def _seed_psalter(v11n, tid, text='verse'):
    """Insert a Psalms-only translation numbered the way `v11n` numbers it.

    The chapter ends come from SWORD's own tables, which is what makes the
    fixture worth having: the detector is asked to recognise a real
    versification, not one invented to match it."""
    ends = eb._verse_max_profile(v11n)
    conn = eb._db()
    conn.execute('INSERT INTO translations (id, title, language, lang_code, '
                 'copyright, license) VALUES (?,?,?,?,?,?)',
                 (tid, tid, 'Test', 'xx', '', 'Public Domain'))
    conn.executemany(
        'INSERT INTO verses (translation, book, chapter, verse, text) '
        'VALUES (?,?,?,?,?)',
        [(tid, 'Psalms', ch, v, f'{text} {ch}:{v}')
         for (book, ch), mx in ends.items() if book == 'Psalms'
         for v in range(1, mx + 1)])
    conn.commit()
    return ends


def test_the_two_psalters_really_do_disagree():
    """The premise everything below rests on, stated as a fact rather than
    assumed: a Synodal psalm 9 swallows the Hebrew psalm 10."""
    assert eb._verse_max_profile('KJV')[('Psalms', 9)] == 20
    assert eb._verse_max_profile('Synodal')[('Psalms', 9)] == 39


def test_a_kjv_shaped_translation_stays_app_keyed(db):
    _seed_psalter('KJV', 'engkjvish')
    assert eb.module_v11n(eb.PREFIX + 'engkjvish') is None


def test_a_synodal_psalter_is_detected(db):
    _seed_psalter('Synodal', 'russynish')
    assert eb.module_v11n(eb.PREFIX + 'russynish') == 'Synodal'


def test_the_old_reina_valera_is_detected(db):
    """Seven chapters give their last verse, or more, to the next one."""
    import verse_numbering
    _seed_psalter('KJV', 'spaold')
    conn = eb._db()
    conn.executemany(
        'INSERT INTO verses (translation, book, chapter, verse, text) '
        'VALUES (?,?,?,?,?)',
        [('spaold', book, ch, v, 'texto')
         for (book, ch), end in verse_numbering.TELLING_ENDS.items()
         for v in range(1, end + 1)])
    conn.commit()
    assert eb.module_v11n(eb.PREFIX + 'spaold') == verse_numbering.REINA_VALERA


def test_a_vulgate_psalter_is_detected(db):
    _seed_psalter('Vulg', 'latvulgish')
    assert eb.module_v11n(eb.PREFIX + 'latvulgish') == 'Vulg'


def test_app_space_psalm_23_reads_the_module_s_psalm_22(db):
    """The defect this was built for. A Synodal text files the shepherd
    psalm under 22; asked for app-space 23 it used to hand back its own
    23, which is the Hebrew psalm 24."""
    _seed_psalter('Synodal', 'russynish', text='shepherd')
    rows = eb.load_chapter(eb.PREFIX + 'russynish', 'Psalms', 23)
    assert rows and rows[0][1].startswith('shepherd 22:')
    # Verse numbers stay the module's own, as they do for a mapped SWORD
    # module — the pane translates at the tag level.
    assert [v for v, _ in rows] == list(range(1, len(rows) + 1))


def test_an_app_keyed_translation_is_read_exactly_as_before(db):
    _seed_psalter('KJV', 'engkjvish', text='plain')
    rows = eb.load_chapter(eb.PREFIX + 'engkjvish', 'Psalms', 23)
    assert rows[0][1] == 'plain 23:1'


def test_a_translation_missing_a_disputed_verse_stays_app_keyed(db):
    """The margin guard. Dropping a verse here and there is ordinary
    editorial variation, not a different versification, and adopting one
    on that evidence would renumber a book nobody asked to renumber."""
    _seed_psalter('KJV', 'engpatchy')
    conn = eb._db()
    conn.execute('DELETE FROM verses WHERE translation=? AND book="Psalms" '
                 'AND chapter IN (12, 43, 88) AND verse > 3', ('engpatchy',))
    conn.commit()
    assert eb.module_v11n(eb.PREFIX + 'engpatchy') is None


def test_a_translation_with_no_verses_at_all_stays_app_keyed(db):
    conn = eb._db()
    conn.execute('INSERT INTO translations (id, title, language, lang_code, '
                 'copyright, license) VALUES (?,?,?,?,?,?)',
                 ('empty', 'Empty', 'Test', 'xx', '', ''))
    conn.commit()
    assert eb.module_v11n(eb.PREFIX + 'empty') is None


def test_search_hands_back_app_space_references(db):
    """Stored rows carry the module's numbering; the result list, the pane
    and the cross-reference panel all speak app space."""
    _seed_psalter('Synodal', 'russynish', text='shepherd')
    hits = eb.search_module(eb.PREFIX + 'russynish', 'shepherd')
    by_text = {t: (b, c, v) for b, c, v, t in hits}
    assert by_text['shepherd 22:2'] == ('Psalms', 23, 2)


def test_a_re_import_forgets_the_previous_detection(db):
    _seed_psalter('Synodal', 'shifty')
    assert eb.module_v11n(eb.PREFIX + 'shifty') == 'Synodal'
    eb.remove_translation('shifty')
    _seed_psalter('KJV', 'shifty')
    assert eb.module_v11n(eb.PREFIX + 'shifty') is None


def test_picking_one_verse_out_of_a_mapped_chapter_needs_the_mapped_number(db):
    """The contract the verse peek and the comparison list depend on.

    A Synodal psalter counts the superscription, so its psalm 3 verse 1 is
    the note about Absalom and the KJV's verse 1 is its verse 2. Both
    surfaces used to match the app number straight against the rows and
    show the reader the wrong line — on 670 of 1650 psalm probes.
    """
    import sword_bridge
    _seed_psalter('Synodal', 'russynish', text='line')
    module = eb.PREFIX + 'russynish'
    rows = dict(eb.load_chapter(module, 'Psalms', 3))
    want = sword_bridge.map_target_verse(module, 'Psalms', 3, 1)
    assert want == 2
    assert rows[want] == 'line 3:2'
    # An app-keyed translation is unmoved, which is why the call is safe
    # to make unconditionally at both sites.
    _seed_psalter('KJV', 'engkjvish')
    assert sword_bridge.map_target_verse(
        eb.PREFIX + 'engkjvish', 'Psalms', 3, 1) == 1



def test_a_split_psalm_reads_on_into_the_module_s_next_chapter(db):
    """KJV Ps 116 is Synodal 114 and the first ten verses of 115. The
    anchor alone showed 114, so 116:10-19 were in no chapter at all; and
    KJV Ps 10, merged into Synodal 9, showed all of 9 twice over."""
    _seed_psalter('Synodal', 'russplit', text='line')
    module = eb.PREFIX + 'russplit'
    rows = eb.load_chapter(module, 'Psalms', 116)
    assert [t for _v, t in rows] == \
        [f'line 114:{v}' for v in range(1, 10)] + \
        [f'line 115:{v}' for v in range(1, 11)]
    assert [v for v, _t in rows] == list(range(1, 20))
    assert eb.load_chapter(module, 'Psalms', 10)[0] == (22, 'line 9:22')


@pytest.mark.parametrize('v11n', ['Synodal', 'Vulg'])
def test_psalm_nine_excludes_psalm_ten_even_when_chapter_number_matches(
        db, v11n):
    """9 → 9 still needs the merged-chapter line mapping. The second half
    belongs to app Psalm 10, for text and translator footnotes alike."""
    tid = 'merged-nine-' + v11n
    _seed_psalter(v11n, tid, text='line')
    conn = eb._db()
    conn.executemany('INSERT INTO notes VALUES (?,?,?,?,?,?,?)',
                     [(tid, 'Psalms', 9, v, 1, '', f'note {v}')
                      for v in (1, 21, 22, 39)])
    conn.commit()
    module = eb.PREFIX + tid
    assert eb.load_chapter(module, 'Psalms', 9) == [
        (v, f'line 9:{v}') for v in range(1, 22)]
    assert eb.chapter_footnotes(module, 'Psalms', 9) == {
        1: [('1', '', 'note 1')], 21: [('1', '', 'note 21')]}
    assert eb.chapter_footnotes(module, 'Psalms', 10) == {
        22: [('1', '', 'note 22')], 39: [('1', '', 'note 39')]}
