"""The menus share one row, and the keyboard starts in them.

An audit of every menu found eight set in bold with six different insets,
filters that chose for the reader on the first arrow press, and menus that
opened with the focus still outside them.
"""
import re
import types

import pytest

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import menu_rows  # noqa: E402

ROLE = Gtk.AccessibleRole


@pytest.fixture(autouse=True)
def _display():
    if Gdk.Display.get_default() is None:
        pytest.skip('builds widgets; no display here')


def _walk(w):
    yield w
    c = w.get_first_child()
    while c is not None:
        yield from _walk(c)
        c = c.get_next_sibling()


def _rows(root):
    return [w for w in _walk(root)
            if isinstance(w, Gtk.Button) and w.has_css_class('menu-row')]


def _words(row):
    return next(w.get_text() for w in _walk(row) if isinstance(w, Gtk.Label)
                and w.get_hexpand())


def _settle(seconds=0.4):
    done = []
    GLib.timeout_add(int(seconds * 1000), lambda: done.append(1))
    while not done:
        GLib.MainContext.default().iteration(True)


def test_a_row_says_what_it_is():
    act = menu_rows.menu_row(None, 'Go')
    on = menu_rows.menu_row(None, 'Footnotes', checked=True)
    pick = menu_rows.menu_row(None, 'Pane 1', checked=False, radio=True)
    assert act.get_accessible_role() == ROLE.MENU_ITEM
    assert on.get_accessible_role() == ROLE.MENU_ITEM_CHECKBOX
    assert pick.get_accessible_role() == ROLE.MENU_ITEM_RADIO
    assert on._tick.get_opacity() == 1 and pick._tick.get_opacity() == 0


def test_a_check_keeps_its_room_when_it_is_off():
    row = menu_rows.menu_row(None, 'Footnotes', checked=True)
    wide = row.measure(Gtk.Orientation.HORIZONTAL, -1)
    menu_rows.set_checked(row, False)
    assert row.measure(Gtk.Orientation.HORIZONTAL, -1) == wide


def test_marks_of_different_widths_leave_the_words_at_one_x():
    glyph = Gtk.Label(label='1')
    icon = Gtk.Image.new_from_icon_name('scriptura-user-bookmarks-symbolic')
    slots = [menu_rows.menu_row(m, 'x').get_child().get_first_child()
             for m in (glyph, icon)]
    assert len({s.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
                for s in slots}) == 1


def test_a_menu_filled_on_opening_opens_with_its_first_row_focused():
    win = Gtk.Window()
    button = Gtk.MenuButton()
    pop = menu_rows.menu_popover()

    def build():
        page = menu_rows.menu_page()
        for name in ('first', 'second'):
            page.append(menu_rows.menu_row(None, name))
        return page
    menu_rows.fill_on_open(button, pop, build)
    win.set_child(button)
    win.present()
    _settle()
    button.popup()
    _settle()
    assert _words(win.get_focus()) == 'first'
    pop.popdown()
    win.destroy()


def test_the_overflow_menu_says_what_is_on_and_which_pane_shows():
    from window import BibleWindow

    def toggle(on):
        return types.SimpleNamespace(get_active=lambda: on,
                                     get_sensitive=lambda: True)
    win = types.SimpleNamespace(
        _show_bookmarks=lambda: None,
        _ultra_narrow=True, _nav_back=[1], _nav_fwd=[], _narrow_pane=2,
        lex_toggle=toggle(False), fnote_toggle=toggle(True),
        xref_toggle=toggle(True), harmony_toggle=toggle(False),
        _btn_split=toggle(True))
    rows = {_words(r): r for r in _rows(
        BibleWindow._build_overflow_content(win))}
    on = {name for name, r in rows.items()
          if getattr(r, '_tick', None) and r._tick.get_opacity()}
    assert on == {'Footnotes', 'Cross-references', 'Show pane 2'}
    assert not rows['Go forward'].get_sensitive()
    assert rows['Show pane 1'].get_accessible_role() == ROLE.MENU_ITEM_RADIO


def test_a_filter_row_only_chooses_when_pressed():
    """They were radio buttons, which GTK switches as the arrows cross them:
    one Down chose Protestant and shut the menu."""
    from family_line import _Menu
    picked = []
    menu = _Menu('Tradition', [('', 'All'), ('p', 'Protestant')], picked.append)
    assert not [w for w in _walk(menu._pop) if isinstance(w, Gtk.CheckButton)]
    menu._checks['p'].emit('clicked')
    assert picked == ['p'] and menu.key == 'p'
    assert menu._checks['p']._tick.get_opacity() == 1
    assert menu._checks['']._tick.get_opacity() == 0


def test_recent_leaves_out_the_chapter_on_screen(monkeypatch):
    import settings
    from navigation import NavigationController
    monkeypatch.setattr(settings, 'get', lambda k: [
        ['John', 3], ['Romans', 8]] if k == 'recent_passages' else None)
    nav = NavigationController(types.SimpleNamespace(
        _recent_pop=Gtk.Popover()))
    nav.nav_books = lambda: ['John', 'Romans']
    nav._current_loc = ('John', 3)
    first = nav._build_recent_popover_content()
    assert first._passage == ('Romans', 8)
    assert first.get_next_sibling() is None


def test_a_references_menu_opens_from_the_keyboard():
    from crossref_panel import CrossRefPanel
    asked = []
    panel = CrossRefPanel(lambda *a: None, lambda: None,
                          on_ref_menu=lambda *a: asked.append(a[:3]))
    panel._show_refs([('Romans', 5, 8, 'Romans 5:8')])
    chip = panel._ref_box.get_first_child()
    controllers = chip.observe_controllers()
    found = [controllers.get_item(i) for i in range(controllers.get_n_items())]
    keys = next(c for c in found if isinstance(c, Gtk.ShortcutController)
                and c.get_n_items()
                and 'F10' in c.get_item(0).get_trigger().to_string())
    keys.get_item(0).get_action().activate(0, chip, None)
    assert asked == [('Romans', 5, 8)]
    assert any(isinstance(c, Gtk.GestureLongPress) for c in found)


def test_a_combo_row_can_list_whole_names():
    """Adwaita cut both Orthodox calendars to «Ortodoxo (calendario …»."""
    from gi.repository import Adw
    from gtk_utils import show_whole_names
    names = ['Ortodoxo (calendario nuevo)', 'Ortodoxo (calendario antiguo)']
    row = Adw.ComboRow(model=Gtk.StringList.new(names))
    show_whole_names(row)
    win = Adw.Window(content=row)
    win.present()
    _settle()
    row.activate()
    _settle()
    shown = {w.get_text(): w for w in _walk(row) if isinstance(w, Gtk.Label)
             and w.get_mapped() and w.get_ancestor(Gtk.Popover)}
    assert set(names) <= set(shown)
    assert not any(shown[n].get_layout().is_ellipsized() for n in names)
    win.destroy()


def test_every_listed_language_has_a_name():
    import module_manager as mm
    for code in mm._LANG_NAMES:
        assert re.fullmatch(rf'.+ \({re.escape(code)}\)', mm._lang_label(code))
    assert mm._lang_label('aau', {'aau': 'Abau'}) == 'Abau (aau)'
    assert mm._lang_label('qqq', {}) == 'qqq'


def test_names_sort_as_a_reader_reads_them():
    from i18n import alphabetical
    assert sorted(['Zulú', 'Árabe', 'faith', 'Faith', 'Galés', "'Auhelawa"],
                  key=alphabetical) == [
        'Árabe', "'Auhelawa", 'faith', 'Faith', 'Galés', 'Zulú']


def test_the_search_list_puts_bibles_first_by_shown_name(monkeypatch):
    import search_panel as sp
    kinds = {'zz': 'Biblical Texts', 'aa': 'Commentaries', 'bb': 'Commentaries'}
    names = {'zz': 'American', 'aa': 'Clarke', 'bb': 'Abbott', 'eb': 'Berean'}
    monkeypatch.setattr(sp.sword_bridge, 'module_names', lambda: list(kinds))
    monkeypatch.setattr(sp.sword_bridge, 'module_type', kinds.get)
    monkeypatch.setattr(sp.ebible_bridge, 'module_names', lambda: ['eb'])
    monkeypatch.setattr(sp.module_labels, 'is_internal_use', lambda n: False)
    monkeypatch.setattr(sp.module_labels, 'display_name', names.get)
    assert sp._searchable_modules() == ['zz', 'eb', 'bb', 'aa']
