"""Tests for catena_bridge.py — verse lookup with range containment,
chronological ordering, install/remove state, and pack metadata. A tmp
SQLite file with the real pack schema is seeded per test; catena_db_path
is redirected to it and the thread-local connection is reset."""

import sqlite3

import pytest

import catena_bridge


def _enc(ch, v):
    return ch * 1_000_000 + v


def _seed(path, rows, meta=None):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE quotes (
            book TEXT, loc_start INTEGER, loc_end INTEGER, author TEXT,
            author_suffix TEXT, year INTEGER, era TEXT, category TEXT,
            condemned INTEGER, source_title TEXT, source_url TEXT,
            wiki_url TEXT, text TEXT);
        CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    conn.executemany(
        'INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', rows)
    if meta:
        conn.executemany('INSERT INTO pack_meta VALUES (?,?)', list(meta.items()))
    conn.commit()
    conn.close()


def _q(book, ch, v, author, year, era, *, end=None, text='t',
       category='Early Fathers (Pre-Nicaea)'):
    e = _enc(ch, v)
    return (book, e, end if end is not None else e, author, None, year, era,
            category, 0, None, None, None, text)


@pytest.fixture
def pack(tmp_path, monkeypatch):
    db = tmp_path / 'catena.db'
    monkeypatch.setattr(catena_bridge.paths, 'catena_db_path', lambda: str(db))
    catena_bridge._reset()  # drop any connection cached by a prior test
    return db


def test_not_installed_without_file(pack):
    assert catena_bridge.is_installed() is False
    assert catena_bridge.module_names() == []
    assert catena_bridge.lookup('John', 3, 16) == []
    assert catena_bridge.pack_info() == {}


def test_lookup_single_verse(pack):
    _seed(str(pack), [_q('John', 3, 16, 'Augustine of Hippo', 430,
                         'Nicene & Post-Nicene', text='For God so loved')])
    res = catena_bridge.lookup('John', 3, 16)
    assert len(res) == 1
    assert res[0]['author'] == 'Augustine of Hippo'
    assert res[0]['era'] == 'Nicene & Post-Nicene'
    assert res[0]['text'] == 'For God so loved'


def test_lookup_carries_category(pack):
    _seed(str(pack), [_q('John', 3, 16, 'Origen of Alexandria', 253,
                         'Ante-Nicene', category='Early Fathers (Pre-Nicaea)')])
    res = catena_bridge.lookup('John', 3, 16)
    assert res[0]['category'] == 'Early Fathers (Pre-Nicaea)'


def test_lookup_tolerates_schema1_pack_without_category(pack):
    # A pack built before schema 2 has no `category` column; lookup must still
    # work, filling an empty category, until the user updates the pack.
    conn = sqlite3.connect(str(pack))
    conn.executescript("""
        CREATE TABLE quotes (book TEXT, loc_start INTEGER, loc_end INTEGER,
            author TEXT, author_suffix TEXT, year INTEGER, era TEXT,
            source_title TEXT, source_url TEXT, wiki_url TEXT, text TEXT);
        CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    conn.execute("INSERT INTO quotes VALUES ('John',?,?,'Augustine',NULL,430,"
                 "'Nicene & Post-Nicene',NULL,NULL,NULL,'t')",
                 (_enc(3, 16), _enc(3, 16)))
    conn.commit()
    conn.close()
    catena_bridge._reset()
    res = catena_bridge.lookup('John', 3, 16)
    assert len(res) == 1
    assert res[0]['category'] == ''


def test_lookup_range_containment(pack):
    # A pericope entry spanning John 7:53-8:11.
    _seed(str(pack), [_q('John', 7, 53, 'Jerome', 420, 'Nicene & Post-Nicene',
                         end=_enc(8, 11))])
    assert len(catena_bridge.lookup('John', 8, 3)) == 1   # inside the span
    assert catena_bridge.lookup('John', 8, 12) == []      # just past it
    assert catena_bridge.lookup('John', 7, 52) == []      # just before it


def test_lookup_orders_oldest_first_unknown_last(pack):
    _seed(str(pack), [
        _q('John', 3, 16, 'Later', 1500, 'Reformation'),
        _q('John', 3, 16, 'NoDate', 9999, 'Unknown'),
        _q('John', 3, 16, 'Earliest', 220, 'Ante-Nicene'),
        _q('John', 3, 16, 'NullDate', None, 'Unknown'),
    ])
    res = [r['author'] for r in catena_bridge.lookup('John', 3, 16)]
    # Known dates ascending first; the two unknown-date entries last (their
    # order relative to each other doesn't matter).
    assert res[:2] == ['Earliest', 'Later']
    assert set(res[2:]) == {'NoDate', 'NullDate'}


def test_lookup_scoped_to_book(pack):
    _seed(str(pack), [
        _q('John', 3, 16, 'A', 200, 'Ante-Nicene'),
        _q('Romans', 3, 16, 'B', 200, 'Ante-Nicene'),
    ])
    assert [r['author'] for r in catena_bridge.lookup('John', 3, 16)] == ['A']


def test_module_names_and_predicate(pack):
    _seed(str(pack), [_q('John', 1, 1, 'A', 100, 'Ante-Nicene')])
    assert catena_bridge.module_names() == [catena_bridge.MODULE_KEY]
    assert catena_bridge.is_catena_module(catena_bridge.MODULE_KEY)
    assert not catena_bridge.is_catena_module('KJV')


def test_update_available_compares_built_date(pack, monkeypatch):
    monkeypatch.setattr(catena_bridge, 'LATEST_BUILT', '2026-07-12')
    # nothing installed -> no update (a Download is offered instead)
    assert catena_bridge.update_available() is False
    # an older installed pack -> update available
    _seed(str(pack), [_q('John', 1, 1, 'A', 100, 'Ante-Nicene')],
          meta={'built': '2026-05-29'})
    assert catena_bridge.update_available() is True
    # current pack -> no update
    catena_bridge.remove_pack()
    catena_bridge._reset()
    _seed(str(pack), [_q('John', 1, 1, 'A', 100, 'Ante-Nicene')],
          meta={'built': '2026-07-12'})
    assert catena_bridge.update_available() is False


def test_pack_info(pack):
    _seed(str(pack), [_q('John', 1, 1, 'A', 100, 'Ante-Nicene')],
          meta={'schema': '1', 'quote_count': '1', 'built': '2026-05-29'})
    info = catena_bridge.pack_info()
    assert info['schema'] == '1'
    assert info['quote_count'] == '1'


def test_remove_pack(pack):
    _seed(str(pack), [_q('John', 1, 1, 'A', 100, 'Ante-Nicene')])
    assert catena_bridge.is_installed()
    catena_bridge.remove_pack()
    assert not catena_bridge.is_installed()
    assert not pack.exists()


def test_download_and_install_from_local_gz(tmp_path, monkeypatch):
    import gzip
    src = tmp_path / 'src.db'
    _seed(str(src), [_q('John', 3, 16, 'Augustine', 430, 'Nicene & Post-Nicene')])
    gz = tmp_path / 'pack.db.gz'
    with open(src, 'rb') as f, gzip.open(gz, 'wb') as out:
        out.write(f.read())
    dest = tmp_path / 'installed.db'
    monkeypatch.setattr(catena_bridge.paths, 'catena_db_path', lambda: str(dest))
    catena_bridge._reset()
    assert not catena_bridge.is_installed()

    prog = []
    catena_bridge.download_and_install(
        on_progress=lambda d, t: prog.append(d), url=gz.as_uri())

    assert catena_bridge.is_installed()
    assert len(catena_bridge.lookup('John', 3, 16)) == 1
    assert prog and prog[-1] > 0
    assert not (dest.parent / (dest.name + '.gz.part')).exists()  # temp cleaned


def test_lookup_verses_matches_single_lookup_and_handles_ranges(pack):
    _seed(str(pack), [
        _q('John', 3, 16, 'Later', 1500, 'Reformation'),
        _q('John', 3, 16, 'Earliest', 220, 'Ante-Nicene'),
        _q('John', 3, 16, 'NoDate', 9999, 'Unknown'),
        # Pericope spanning 3:15-17
        _q('John', 3, 15, 'Chrysostom', 390, 'Nicene', end=_enc(3, 17)),
        _q('John', 3, 20, 'Augustine', 420, 'Nicene'),
    ])
    batch = catena_bridge.lookup_verses('John', 3, [15, 16, 17, 18, 20])
    assert [v for v, _ in batch] == [15, 16, 17, 20]
    for v, entries in batch:
        assert entries == catena_bridge.lookup('John', 3, v)
    assert catena_bridge.lookup_verses('John', 3, []) == []
