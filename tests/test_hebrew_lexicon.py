"""hebrew_lexicon: Brown-Driver-Briggs out of the Open Scriptures files."""
import contextlib
import sqlite3

import pytest

import hebrew_lexicon as hl

NS = 'xmlns="http://openscriptures.github.com/morphhb/namespace"'
LEXICON = f'''<lexicon {NS}><part><section>
<entry id="a.a" mod="II">[<w>רָעָה</w>] <pos>vb</pos>. prob. <def>associate
  with</def><status p="945">base</status></entry>
<entry id="a.b" mod="I"><w>רָעָה</w> 167 <pos>vb</pos>. <def>pasture</def>
  <sense><stem>Qal</stem> <sense n="1">trans., <ref r="Gen.30.31">Gn
  30:31</ref> (J), cf. Ar. <foreign xml:lang="ara">Arabic</foreign></sense>
  </sense><status p="944">base</status></entry>
<entry id="a.c"><w>חָרוּץ</w> <def>decision</def> <ref r="Joel.4.14">Jo
  4:14</ref>, <ref r="Joel.4.14">14</ref> &amp; <w src="a.b"/></entry>
</section></part></lexicon>'''.encode()
INDEX = f'''<index {NS}><entry id="x"><xref bdb="a.a" strong="7462" aug="a"/>
</entry><entry id="y"><xref bdb="a.b" strong="7462" aug="b"/></entry>
<entry id="z"><xref bdb="a.c" strong="2742"/><xref bdb="a.c" strong="b"/>
</entry></index>'''.encode()
VERSES = (b'<verseMap><verse wlc="Joel.4.14" kjv="Joel.3.14" type="full"/>'
          b'</verseMap>')


@pytest.fixture
def entries():
    return hl.build_entries(LEXICON, INDEX, VERSES)


def test_entries_are_kept_by_strongs_number(entries):
    assert set(entries) == {'H7462', 'H2742'}


def test_the_commonest_word_comes_first_with_its_count(entries):
    first, second = entries['H7462'].split('\n\n')
    assert first.startswith('<b>I. \u2068רָעָה\u2069</b>\u2003167×\n')
    assert 'associate with' in second


def test_senses_open_lines_and_go_in(entries):
    assert '\n\u2003<i>Qal</i>\n\u2003\u20031. trans.,' in entries['H7462']


def test_source_letters_and_missing_scripts_are_left_out(entries):
    assert '(J)' not in entries['H7462']
    assert 'Arabic' not in entries['H7462']


def test_references_count_verses_as_english_bibles_do(entries):
    entry = entries['H2742']
    assert '<a ref="Joel:3:14">Jo 3:14</a>' in entry
    assert '<a ref="Joel:3:14">3:14</a>' in entry


def test_a_bare_pointer_names_its_word_and_signs_stay_escaped(entries):
    assert entries['H2742'].endswith('&amp; \u2068רָעָה\u2069')


def test_lookup(tmp_path, monkeypatch, entries):
    db = tmp_path / 'heb.sqlite'
    monkeypatch.setattr(hl, '_DB_FILE', str(db))
    assert hl.lookup('H7462') is None and not hl.has_entry('H7462')
    with contextlib.closing(sqlite3.connect(db)) as conn:
        conn.execute('CREATE TABLE bdb (strongs TEXT PRIMARY KEY, entry TEXT)')
        conn.executemany('INSERT INTO bdb VALUES (?, ?)', entries.items())
        conn.commit()
    assert 'pasture' in hl.lookup('H07462')
    assert hl.lookup('G26') is None
    db.write_bytes(b'not a database')
    assert hl.lookup('H7462') is None
