"""Regression tests for rendering, search, startup, and catalogue optimizations."""
import io
import os
import struct
import tarfile

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gdk, GdkPixbuf, Gtk

import pytest

import archaeology_bridge as ab
import commentary_text
import genealogy_bridge as gb
import gtk_utils
import module_store
import search_query
import styles


# ── 1. Image header dimension reader ─────────────────────────────────────────

def test_image_size_matches_gdkpixbuf_for_all_archaeology_photos():
    doc = ab.document()
    paths = [ab.image_path(e['image'])
             for c in doc['chapters'] for e in c['entries']]
    assert len(paths) >= 50
    for p in paths:
        _fmt, gw, gh = GdkPixbuf.Pixbuf.get_file_info(p)
        assert gtk_utils.image_size(p) == (gw, gh), p


def test_image_size_handles_png_webp_and_malformed_headers(tmp_path):
    # Minimal valid PNG header (width=320, height=240)
    png = tmp_path / 'sample.png'
    png.write_bytes(b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR'
                    + struct.pack('>II', 320, 240) + b'\x08\x02\x00\x00\x00')
    assert gtk_utils._image_size_from_header(str(png)) == (320, 240)

    # Minimal WebP VP8X header (width=640, height=480 -> stored minus 1)
    webp = tmp_path / 'sample.webp'
    vp8x = (b'RIFF\x22\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00'
            + (639).to_bytes(3, 'little') + (479).to_bytes(3, 'little'))
    webp.write_bytes(vp8x)
    assert gtk_utils._image_size_from_header(str(webp)) == (640, 480)

    # Invalid magic bytes inside PNG / VP8 / VP8L must reject cleanly
    bad_png = tmp_path / 'bad.png'
    bad_png.write_bytes(b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rXXXX'
                        + struct.pack('>II', 320, 240))
    assert gtk_utils._image_size_from_header(str(bad_png)) is None

    bad_vp8 = tmp_path / 'bad.webp'
    bad_vp8.write_bytes(b'RIFF\x22\x00\x00\x00WEBPVP8 \x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x20\x01\xf0\x00')
    assert gtk_utils._image_size_from_header(str(bad_vp8)) is None

    # Truncated / zero-length JPEG segment must return None without hanging
    bad_jpg = tmp_path / 'bad.jpg'
    bad_jpg.write_bytes(b'\xff\xd8\xff\xe0\x00\x00')
    assert gtk_utils._image_size_from_header(str(bad_jpg)) is None


# ── 2. Startup marker JSON indexes stay in sync with source TOML ─────────────

def test_archaeology_markers_json_matches_toml(monkeypatch):
    monkeypatch.setattr(ab, '_doc', None)
    monkeypatch.setattr(ab, '_doc_lang', None)
    monkeypatch.setattr(ab, '_markers_cache', None)

    # Fast lookup must NOT load the full TOML document.
    _ = ab.verses_with_artifacts('John', 3)
    assert ab._doc is None

    # Compare every chapter in markers.json against the full TOML index.
    fast = ab._markers()
    assert fast is not None
    full = ab._index()
    assert set(fast.keys()) == set(full.keys())
    for key, vs in full.items():
        assert fast[key] == frozenset(vs), key


def test_genealogy_markers_json_matches_toml(monkeypatch):
    monkeypatch.setattr(gb, '_doc', None)
    monkeypatch.setattr(gb, '_verse_index', None)
    monkeypatch.setattr(gb, '_markers_cache', None)

    # Fast lookup must NOT load the full TOML document.
    _ = gb.marker_verses('John', 3)
    assert gb._doc is None

    fast = gb._markers()
    assert fast is not None
    gb._build_indexes()
    assert gb._verse_index is not None
    expected: dict[tuple[str, int], set[int]] = {}
    for b, c, v in gb._verse_index:
        expected.setdefault((b, c), set()).add(v)
    assert set(fast.keys()) == set(expected.keys())
    for key, vs in expected.items():
        assert fast[key] == frozenset(vs), key


# ── 3. Case-sensitive search fast path matches reference token semantics ─────

def _reference_case_matches(query: str, text: str) -> bool:
    groups = search_query._compiled_case_groups(query or '')
    if not groups:
        return True
    body = search_query._case_tokens(text or '')
    if not body:
        return False
    for group in groups:
        if all(search_query._term_matches(body, words, prefix)
               for words, prefix, _needles, _rx in group):
            return True
    return False


@pytest.mark.parametrize('query', [
    'Lord', 'LORD', 'Lord*', '"Son of God"', '"Son of Man"*',
    'Jesus OR Christ', 'Lord God', 'grace -works', 'Señor', 'Господь',
    'e', 'strong:G26 Charity',
])
@pytest.mark.parametrize('text', [
    'And the LORD God formed man of the dust of the ground.',
    'The Lord said unto my Lord, Sit thou at my right hand.',
    'Blessed be the Lord, who daily loadeth us with benefits.',
    'Lordship is not the same as Lord.',
    'Jesus Christ, the Son of God, full of grace and truth.',
    'And he said, “Lord, I believe.” And he worshipped him.',
    'El Señor es mi pastor; nada me faltará.',
    'El Sen\u0303or es mi pastor.',
    'Господь — Пастырь мой; я ни в чем не буду нуждаться.',
    'cafe\u0301 and e and edge',
    '',
])
def test_case_matches_matches_reference(query, text):
    assert search_query.case_matches(query, text) == _reference_case_matches(query, text)


# ── 4. Commentary verse raising & line tidying ───────────────────────────────

def test_commentary_raise_numbers_and_tidy():
    src = '<hi type="super">5</hi> Jesus answered. 6 That which is born. 1 Tim. ii. 5.<br/>'
    out = commentary_text._raise_numbers(src)
    assert '<hi type="super">6</hi>' in out
    assert '<hi type="super">1</hi>' not in out

    line = commentary_text._Line()
    assert line.tidy(commentary_text._STRAY_SPACE) == []
    line.add(commentary_text.Run('  Hello ,  world.And more '))
    runs = line.tidy(commentary_text._STRAY_SPACE)
    assert ''.join(r.text for r in runs) == 'Hello, world. And more'


# ── 5. Module catalogue index & in-memory tar extraction ─────────────────────

def test_extract_catalogue_and_json_index_roundtrip(tmp_path):
    shadow = tmp_path / '20260101000000'
    mods_d = shadow / 'mods.d'
    mods_d.mkdir(parents=True)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name, drv, feat in (
            ('Alpha', 'zText', 'StrongsNumbers'),
            ('Beta', 'zCom', ''),
        ):
            body = (
                f'[{name}]\nDescription={name} desc\nModDrv={drv}\nLang=en\n'
                + (f'Feature={feat}\n' if feat else '')
            ).encode('utf-8')
            ti = tarfile.TarInfo(f'mods.d/{name.lower()}.conf')
            ti.size = len(body)
            tf.addfile(ti, io.BytesIO(body))

    entries_by_file: dict = {}
    written = module_store._extract_catalogue(
        buf.getvalue(), str(mods_d), entries_by_file=entries_by_file)
    assert written == ['Alpha', 'Beta']
    entries = sorted(entries_by_file.values(), key=lambda m: m['name'].lower())
    assert len(entries) == 2
    assert entries[0]['features'] == {'StrongsNumbers'}

    module_store._save_catalogue_index(str(shadow), entries)
    loaded = module_store._load_catalogue_index(str(shadow))
    assert loaded is not None
    assert [m['name'] for m in loaded] == ['Alpha', 'Beta']
    assert loaded[0]['features'] == {'StrongsNumbers'}

    # Touching mods.d/ invalidates the index automatically.
    (mods_d / 'gamma.conf').write_text('[Gamma]\nModDrv=zText\n', encoding='utf-8')
    os.utime(mods_d, (os.stat(mods_d).st_atime, os.stat(mods_d).st_mtime + 5))
    assert module_store._load_catalogue_index(str(shadow)) is None


def test_sword_fast_raw_falls_back_on_nested_and_milestone_notes(monkeypatch):
    import sword_bridge
    filters = {'GlobalOptionFilter': 'OSISFootnotes'}

    class _Mod:
        def __init__(self):
            self.v = 1
            self.rendered = []

        def getConfigEntry(self, key):
            return 'OSIS' if key == 'SourceType' else None

        def getConfigMap(self):
            return dict(filters)

        def setKey(self, vk):
            self.v = vk.getVerse()

        def getRawEntry(self):
            if self.v == 1:
                return 'In the beginning<note>plain note</note> God created.'
            if self.v == 2:
                return 'Outer <note>a <note>nested</note> b</note> end.'
            return 'Before <note sID="1"/>milestone<note eID="1"/> after.'

        def renderText(self):
            self.rendered.append(self.v)
            return f'RENDERED_{self.v}'

    mod = _Mod()
    monkeypatch.setattr(sword_bridge, '_cache', {})
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: type(
        'Mgr', (), {'getModule': lambda self, _n: mod})())
    monkeypatch.setattr(sword_bridge, 'module_has_book', lambda *_a: True)
    monkeypatch.setattr(sword_bridge, 'mapped_chapter', lambda *_a: None)
    monkeypatch.setattr(
        sword_bridge, 'chapter_lines',
        lambda *_a: [(1, 'Genesis', 1, 1), (2, 'Genesis', 1, 2), (3, 'Genesis', 1, 3)])

    verses = sword_bridge._load_chapter_for_index('MockOSIS', 'Genesis', 1)
    assert verses == [
        (1, 'In the beginning God created.'),
        (2, 'RENDERED_2'),
        (3, 'RENDERED_3'),
    ]
    assert mod.rendered == [2, 3]

    # A Hebrew Bible with chant marks is read as the page reads it.
    filters['GlobalOptionFilter'] = 'UTF8Cantillation'
    assert sword_bridge._load_chapter_for_index('MockOSIS', 'Genesis', 1) == [
        (1, 'RENDERED_1'), (2, 'RENDERED_2'), (3, 'RENDERED_3')]


# ── 6. GTK-backed checks (styles, Hymnal filter/sort, pane verse tag) ────────

def _need_display():
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')


def test_styles_face_probe_and_match_pt():
    _need_display()
    styles._face.cache_clear()
    styles._face_probe.cache_clear()
    # Non-variable font: probe reports invariant and returns constant height.
    varies_noto, base_noto = styles._face_probe(styles.GREEK_SERIF, 'x')
    assert not varies_noto
    assert styles._face(styles.GREEK_SERIF, 10.0, 'x') == base_noto
    assert styles._face(styles.GREEK_SERIF, 24.0, 'x') == base_noto
    # match_pt remains sensible and finite.
    pt = styles.match_pt(14.0, styles.READING_SERIF_STACK, styles.HOUSE_SERIF, 'x')
    assert 10.0 < pt < 20.0


def test_hymnal_filter_sort_order_matches_search():
    _need_display()
    import hymnal
    import hymnal_window as hw

    w = hw.HymnalWindow(on_navigate=lambda *_a: None)
    try:
        for q in ('', 'amazing', 'watts', 'zzqx', ''):
            w._search.set_text(q)
            w._on_search_changed(w._search)
            # the hymns of the language chosen
            expected_ids = [h['id'] for h, _why, _said in hymnal.find(q)
                            if hymnal.language(h) == w._lang]
            got_ids = [w._model.get_item(i).hymn['id']
                       for i in range(w._model.get_n_items())]
            assert got_ids == expected_ids
    finally:
        w.close()
        w.destroy()
