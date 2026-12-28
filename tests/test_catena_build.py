"""Tests for build_catena_pack.py's build-time normalizers — the ALL-CAPS
title taming, author-repeat stripping, and suffix parenthesization that were
formerly repaired at display time in catena_reader. Loaded by path because the
build tool lives under tools/, off the test import path."""

import importlib.util
import os

_SPEC = importlib.util.spec_from_file_location(
    'build_catena_pack',
    os.path.join(os.path.dirname(__file__), '..', 'tools',
                 'build_catena_pack.py'))
assert _SPEC is not None and _SPEC.loader is not None  # by-path load must resolve
bcp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bcp)


def test_tame_title_all_caps():
    assert bcp.tame_title('FRAGMENTS ON JOHN 12') == 'Fragments on John 12'
    assert bcp.tame_title('HOMILY XII ON GENESIS') == 'Homily XII on Genesis'


def test_tame_title_keeps_locator_tokens():
    assert bcp.tame_title('THE LONG RULES, Q.37.R') == 'The Long Rules, Q.37.R'
    assert bcp.tame_title('HOMILY XII.3 ON JOHN') == 'Homily XII.3 on John'
    assert bcp.tame_title('SERMON 215:2') == 'Sermon 215:2'


def test_tame_title_leaves_mixed_case_alone():
    assert bcp.tame_title(
        'Against Heresies Book 3') == 'Against Heresies Book 3'
    assert bcp.tame_title('') == ''


def test_clean_source_title_strips_author_repeat():
    assert bcp.clean_source_title(
        'Irenaeus Against Heresies Book 3', 'Irenaeus') \
        == 'Against Heresies Book 3'
    # tames ALL-CAPS and strips the repeat in one pass
    assert bcp.clean_source_title(
        'IRENAEUS AGAINST HERESIES BOOK 3', 'Irenaeus') \
        == 'Against Heresies Book 3'


def test_clean_source_title_keeps_distinct_title():
    assert bcp.clean_source_title(
        'The Instructor Book 1', 'Clement of Alexandria') \
        == 'The Instructor Book 1'


def test_clean_source_title_equal_to_author_survives():
    assert bcp.clean_source_title('Irenaeus', 'Irenaeus') == 'Irenaeus'


def test_clean_source_title_empty_is_none():
    assert bcp.clean_source_title('', 'Irenaeus') is None
    assert bcp.clean_source_title(None, 'Irenaeus') is None


def test_clean_suffix_bare_locator_gains_parens():
    assert bcp.clean_suffix(' 10:23-33') == '(10:23-33)'


def test_clean_suffix_already_parenthesized_not_double_wrapped():
    assert bcp.clean_suffix(' (as quoted by Aquinas, AD 1274)') \
        == '(as quoted by Aquinas, AD 1274)'


def test_clean_suffix_prose_with_parens_kept():
    assert bcp.clean_suffix(' is referenced above by Jerome (AD 420)') \
        == 'is referenced above by Jerome (AD 420)'


def test_clean_suffix_absent_is_none():
    assert bcp.clean_suffix(None) is None
    assert bcp.clean_suffix('') is None
    assert bcp.clean_suffix('   ') is None


def test_parse_location_shapes():
    enc = bcp.encode
    assert bcp.parse_location('3_16') == (enc(3, 16), enc(3, 16))
    assert bcp.parse_location('3_16-18') == (enc(3, 16), enc(3, 18))
    # cross-chapter range (the pericope John 7:53-8:11)
    assert bcp.parse_location('7_53-8_11') == (enc(7, 53), enc(8, 11))


def test_parse_location_multi_verse_block_spans_first_to_last():
    # A curator's list "20_23-24-26" is filed as one span, verses 23 through 26.
    enc = bcp.encode
    assert bcp.parse_location('20_23-24-26') == (enc(20, 23), enc(20, 26))
    assert bcp.parse_location('20_27-29-29') == (enc(20, 27), enc(20, 29))
    assert bcp.parse_location('20_35-36-38') == (enc(20, 35), enc(20, 38))


def test_the_theodore_correction_is_gone_because_upstream_took_it():
    """It renamed a folder upstream has since renamed itself (their PR #22),
    so matching the old name corrects nothing. The table stays for the next
    correction; a stale entry in it would be a silent no-op."""
    assert 'Theodore Stratelates' not in bcp.AUTHOR_CORRECTIONS


def test_a_dot_directory_is_not_an_author(tmp_path):
    """`.git` and `.github` are directories, and counting them as authors is
    what made the tool report two authors with no year over a checkout where
    every author folder has one."""
    (tmp_path / '.github').mkdir()
    (tmp_path / 'Origen of Alexandria').mkdir()
    (tmp_path / 'Origen of Alexandria' / 'metadata.toml').write_text(
        "default_year=253\nfather_category='Early Fathers (Pre-Nicaea)'\n")
    (tmp_path / 'Origen of Alexandria' / 'John 1_1.toml').write_text(
        "[[commentary]]\nquote='In the beginning was the Word.'\n"
        "source_title='Commentary on John'\n")
    stats = bcp.build(str(tmp_path), str(tmp_path / 'out.db'), 1928)
    assert stats['authors_no_year'] == 0
    assert stats['authors_kept'] == 1


def _father(root, name, files, year=400, category='Western & Medieval Theology'):
    folder = root / name
    folder.mkdir()
    (folder / 'metadata.toml').write_text(
        f"default_year={year}\nfather_category='{category}'\n")
    for place, body in files.items():
        (folder / f'{place}.toml').write_text(f'[[commentary]]\n{body}\n')


def _rows(db, columns):
    import sqlite3
    conn = sqlite3.connect(db)
    try:
        return conn.execute(
            f'SELECT {columns} FROM quotes ORDER BY author, book').fetchall()
    finally:
        conn.close()


_URL = "source_url='https://historicalchristian.faith/x'"


def test_a_quotation_with_no_link_is_kept_only_from_the_bible(tmp_path):
    src, out = tmp_path / 'src', tmp_path / 'out.db'
    src.mkdir()
    _father(src, 'Acts', {'Psalms 16_10': "quote='Thou wilt not leave.'"},
            category='Canonical Scriptures')
    _father(src, 'Pelagius', {'Romans 5_12': "quote='x'\nsource_title='ON ROMANS'"})
    _father(src, 'Jerome', {
        'Romans 5_12': f"quote='With one.'\n{_URL}"})
    _father(src, 'Summary', {'Romans 5_12': f"quote='x'\n{_URL}"})
    stats = bcp.build(str(src), str(out), 1928)
    assert _rows(out, 'author') == [('Acts',), ('Jerome',)]
    assert stats['no_source'] == 1


def test_books_the_app_has_apart_take_their_own_numbers():
    e = bcp.encode
    assert bcp.app_place('Daniel', e(13, 5), e(13, 9)) == (
        'Susanna', e(1, 5), e(1, 9))
    assert bcp.app_place('Daniel', e(14, 2), e(14, 2)) == (
        'Bel and the Dragon', e(1, 2), e(1, 2))
    assert bcp.app_place('Daniel', e(12, 1), e(12, 1))[0] == 'Daniel'
    assert bcp.app_place('Esther', e(10, 4), e(10, 4))[0] == 'Additions to Esther'
    assert bcp.app_place('Esther', e(10, 3), e(10, 3))[0] == 'Esther'


def test_a_page_that_names_no_translator_is_marked(tmp_path):
    free = '<p>This translation is released into the public domain.</p>'
    assert bcp.translation_of('<h1>On Prayer</h1>') == 0
    assert bcp.translation_of(free) == bcp.UNNAMED
    assert bcp.translation_of('<p>Translated by J. Smith</p>' + free) == 0
    assert bcp.translation_of('Machine translation') == bcp.MACHINE
    # The page is read from the clone, by the file its link names, and never
    # from outside it.
    (tmp_path / 'secret.html').write_text('Machine translation')
    clone = tmp_path / 'clone'
    clone.mkdir()
    (clone / 'a.html').write_text('Machine translation')
    pages = bcp.Writings(str(clone))
    url = 'https://historicalchristian.faith/by_father.php?file='
    assert pages.translation(url + 'a.html') == bcp.MACHINE
    assert pages.translation(url + '../secret.html') == 0
    assert pages.translation('https://example.org/?file=a.html') == 0
    assert pages.translation(None) == 0


def test_wrong_names_are_put_right(tmp_path):
    src, out = tmp_path / 'src', tmp_path / 'out.db'
    src.mkdir()
    body = f"quote='Loved himq.'\n{_URL}\n" \
           "append_to_author_name='(as quoted by Aquinas, AD 1274)'"
    _father(src, 'Remigius of Rheims', {'Matthew 1_1': body}, year=533)
    _father(src, 'Arius', {
        '2 Maccabees 12_39': f"quote='Why?'\n{_URL}"})
    _father(src, 'Oecumenius', {
        'Acts 1_1': f"quote='He speaks. [CHRYSOSTOM]'\n{_URL}"})
    bcp.build(str(src), str(out), 1928)
    assert _rows(out, 'author, author_suffix, text') == [
        ('Aerius of Sebaste', None, 'Why?'),
        ('Oecumenius', '(quoting John Chrysostom)', 'He speaks.'),
        ('Remigius of Auxerre', '(as quoted by Aquinas, AD 1274)',
         'Loved him.')]
