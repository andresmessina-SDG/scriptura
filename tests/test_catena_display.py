"""Tests for catena_reader's display helpers — the author split (named in
the reader's language), the category display-name lookup, and the
sentence-boundary preview cut. Suffix/title normalization moved into the
pack build (see test_catena_build). Pure functions; no widgets are built."""

import catena_reader
from catena_reader import (_author_label, _author_parts, _category_name,
                           _preview)


def test_author_parts_passes_stored_suffix_through():
    # The pack normalizes suffixes at build time now; the reader just reads
    # the stored field (already stripped and parenthesized).
    e = {'author': '1 Corinthians', 'author_suffix': '(10:23-33)'}
    assert _author_parts(e) == ('1 Corinthians', '(10:23-33)')
    assert _author_label(e) == '1 Corinthians (10:23-33)'


def test_author_parts_absent_suffix():
    assert _author_parts({'author': 'Irenaeus'}) == ('Irenaeus', '')
    assert _author_label(
        {'author': 'Irenaeus', 'author_suffix': None}) == 'Irenaeus'


def test_category_name_translates_known_shortens_display():
    # The DB key is the full upstream category; the display name is shorter.
    assert _category_name('Eastern & Byzantine Theology') == 'Eastern & Byzantine'
    assert _category_name('Western & Medieval Theology') == 'Western & Medieval'


def test_category_name_passes_unknown_value_through():
    assert _category_name('Uncategorized') == 'Uncategorized'


def test_preview_prefers_sentence_boundary():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 70) + '. ' + 'b' * 200
    p = _preview(text)
    assert p == 'a' * (n - 70) + '.'


def test_preview_falls_back_to_word_cut():
    text = 'word ' * 200
    p = _preview(text)
    assert p.endswith('…')
    assert len(p) <= catena_reader._PREVIEW_CHARS + 1


def test_preview_ignores_too_early_sentence_break():
    text = 'Short. ' + 'a' * 400
    assert _preview(text).endswith('…')


def test_preview_word_cut_sheds_clause_punctuation():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 8) + ' flesh, and more words beyond the window'
    p = _preview(text)
    assert p.endswith('flesh…')


def test_preview_word_cut_sheds_dangling_dash_and_its_space():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 9) + ' earth - the Lord, the God of hosts'
    p = _preview(text)
    assert p.endswith('earth…')


def test_preview_never_doubles_a_source_ellipsis():
    n = catena_reader._PREVIEW_CHARS
    text = 'a' * (n - 9) + ' earth … and more words beyond the window'
    p = _preview(text)
    assert p.endswith('earth …')
    assert not p.endswith('……')


def test_an_author_takes_the_name_the_readers_language_gives_him(monkeypatch):
    monkeypatch.setattr(catena_reader, 'current_language', lambda: 'es')
    name, suffix = _author_parts({
        'author': 'Augustine of Hippo',
        'author_suffix': '(as quoted by Aquinas, AD 1274)'})
    assert name == 'Agustín de Hipona'
    # The suffix's template is the catalogue's; the name inside is the table's.
    assert 'Tomás de Aquino' in suffix and '1274' in suffix


def test_a_name_the_table_lacks_stays_english(monkeypatch):
    monkeypatch.setattr(catena_reader, 'current_language', lambda: 'ru')
    assert _author_parts({'author': 'Nobody of Nowhere'})[0] == 'Nobody of Nowhere'


def test_a_pseudonymous_author_is_never_named_as_the_real_one():
    """Pseudo-Athanasius's Wikipedia link is Athanasius's own page, so its
    Wikidata labels name Athanasius. The build drops them."""
    import catena_bridge
    for lang in ('es', 'ru'):
        assert catena_bridge.author_name('Pseudo-Athanasius', lang) == 'Pseudo-Athanasius'


def test_catena_reader_cancels_copy_timers_and_batches_sermon_lookup(monkeypatch):
    import pytest
    from gi.repository import Gdk, Gtk
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    import catena_bridge
    import sermons

    entries = [
        {'author': f'Father {i}', 'author_suffix': None, 'year': 200 + i,
         'era': 'Early', 'category': 'Early Fathers (Pre-Nicaea)' if i % 2 == 0
         else 'Western & Medieval Theology', 'source_title': 'Homily',
         'source_url': None, 'wiki_url': None, 'text': 'Grace and peace.'}
        for i in range(10)
    ]
    monkeypatch.setattr(catena_bridge, 'lookup', lambda *_a: list(entries))
    sermon_calls = []
    monkeypatch.setattr(
        sermons, 'most_recent',
        lambda: sermon_calls.append(1) or {'id': 's1', 'title': 'Draft'})

    reader = catena_reader.CatenaReader()
    reader.render_for('John', 3, 16)
    # One sermons.most_recent() call per rebuild, not once per voice.
    assert len(sermon_calls) == 1

    # Tradition chips stay intact across author-search rebuilds.
    first_chip = reader._chip_box.get_first_child()
    assert first_chip is not None
    reader._author_query = 'father 1'
    reader._rebuild()
    assert reader._chip_box.get_first_child() is first_chip

    # apply_font_size skips redundant CSS loads for the same point size.
    loads = []
    orig_load = reader._font_provider.load_from_data
    monkeypatch.setattr(
        reader._font_provider, 'load_from_data',
        lambda data: (loads.append(data), orig_load(data))[1])
    reader.apply_font_size(14)
    reader.apply_font_size(14)
    assert len(loads) == 1

    # _on_copy tracks timers and _rebuild cancels them cleanly.
    btn = Gtk.Button()
    reader._on_copy(btn, entries[0], 'Grace')
    assert btn in reader._copy_timers
    first_sid = reader._copy_timers[btn]
    reader._on_copy(btn, entries[0], 'Grace')
    assert reader._copy_timers[btn] != first_sid
    reader._rebuild()
    assert reader._copy_timers == {}
