"""Tests for gtk_utils.ProportionalPaned: proportional window resizing,
side/corner snapping, non-destructive minimum-width clamping, narrow
collapse preservation, keyboard nudging, and double-click reset."""

import pytest
import gi
gi.require_version('Gdk', '4.0')
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gtk

from gtk_utils import ProportionalPaned


def _require_display():
    if Gdk.Display.get_default() is None:
        pytest.skip('no display available')


def _make_paned(orientation=Gtk.Orientation.HORIZONTAL,
                min1=260, min2=260, fraction=0.5,
                min_fraction=0.2, max_fraction=0.8,
                shrink1=False, shrink2=False):
    _require_display()
    paned = ProportionalPaned(
        orientation=orientation,
        fraction=fraction,
        min_fraction=min_fraction,
        max_fraction=max_fraction,
    )
    c1 = Gtk.Box()
    c2 = Gtk.Box()
    if orientation == Gtk.Orientation.HORIZONTAL:
        c1.set_size_request(min1, 300)
        c2.set_size_request(min2, 300)
    else:
        c1.set_size_request(300, min1)
        c2.set_size_request(300, min2)
    paned.set_start_child(c1)
    paned.set_end_child(c2)
    paned.set_shrink_start_child(shrink1)
    paned.set_shrink_end_child(shrink2)
    win = Adw.Window(content=paned)
    win.set_default_size(1400, 700)
    win.present()
    return win, paned, c1, c2


def test_snap_and_restore_keeps_exact_50_50_split():
    """Snapping from full width to half-screen, corner, and back must scale
    both panes equally rather than double-shrinking pane 1 to its minimum."""
    win, paned, c1, c2 = _make_paned(min1=260, min2=260, fraction=0.5)
    try:
        for w in (1920, 960, 720, 600, 960, 1920):
            paned.allocate(w, 700, -1, None)
            assert abs(c1.get_width() - c2.get_width()) <= 1
            assert paned._fraction == pytest.approx(0.5)
    finally:
        win.destroy()


def test_continuous_edge_drag_has_zero_drift():
    win, paned, c1, c2 = _make_paned(min1=200, min2=200, fraction=0.5)
    try:
        for w in list(range(1400, 599, -25)) + list(range(600, 1401, 25)):
            paned.allocate(w, 700, -1, None)
        assert abs(c1.get_width() - c2.get_width()) <= 1
        assert paned._fraction == pytest.approx(0.5)
    finally:
        win.destroy()


def test_user_drag_ratio_survives_temporary_minimum_clamp():
    """A reader who drags the split to 30/70 and then snaps the window narrow
    enough to clamp pane 1 at its minimum width should get 30/70 back when
    the window widens again."""
    win, paned, c1, c2 = _make_paned(min1=260, min2=260, fraction=0.5)
    try:
        paned.allocate(1400, 700, -1, None)
        avail = paned._available(1400)
        drag_pos = round(avail * 0.30)
        # Simulate a user drag while the window width stays constant.
        paned.set_position(drag_pos)
        saved_frac = paned._fraction
        assert saved_frac == pytest.approx(0.30, abs=0.005)

        # Shrink until pane 1 hits its 260px minimum.
        paned.allocate(700, 700, -1, None)
        assert c1.get_width() == 260
        assert paned._fraction == pytest.approx(saved_frac)

        paned.allocate(600, 700, -1, None)
        assert c1.get_width() == 260
        assert paned._fraction == pytest.approx(saved_frac)

        # Widen back to 1400: exact dragged position returns.
        paned.allocate(1400, 700, -1, None)
        assert c1.get_width() == drag_pos
        assert paned._fraction == pytest.approx(saved_frac)
    finally:
        win.destroy()


def test_asymmetric_minimums_clamp_cleanly_and_recover():
    """When one pane has a larger minimum (e.g. a card view beside a Bible),
    50/50 holds wherever both fit, clamps cleanly when tight, and recovers."""
    win, paned, c1, c2 = _make_paned(min1=192, min2=319, fraction=0.5)
    try:
        paned.allocate(1400, 700, -1, None)
        assert abs(c1.get_width() - c2.get_width()) <= 1

        # Tight width where 50% of ~580 would fall below c2's 319px min.
        paned.allocate(580, 700, -1, None)
        assert c2.get_width() >= 319
        assert c1.get_width() >= 192
        assert paned._fraction == pytest.approx(0.5)

        # Expand back: exact 50/50 returns.
        paned.allocate(1400, 700, -1, None)
        assert abs(c1.get_width() - c2.get_width()) <= 1
    finally:
        win.destroy()


def test_hiding_either_pane_preserves_split_ratio():
    """Narrow-breakpoint collapse or single-pane toggling hides one child
    without corrupting the stored split fraction."""
    win, paned, c1, c2 = _make_paned(min1=200, min2=200, fraction=0.40)
    try:
        paned.allocate(1200, 700, -1, None)
        expected = c1.get_width()

        c2.set_visible(False)
        paned.allocate(600, 700, -1, None)
        assert c1.get_width() == 600
        assert paned._fraction == pytest.approx(0.40)

        c2.set_visible(True)
        paned.allocate(1200, 700, -1, None)
        assert c1.get_width() == expected

        c1.set_visible(False)
        paned.allocate(600, 700, -1, None)
        assert c2.get_width() == 600
        assert paned._fraction == pytest.approx(0.40)

        c1.set_visible(True)
        paned.allocate(1200, 700, -1, None)
        assert c1.get_width() == expected
    finally:
        win.destroy()


def test_nudge_from_clamped_state_moves_visibly_and_double_click_resets():
    win, paned, c1, c2 = _make_paned(min1=260, min2=260, fraction=0.5)
    try:
        paned.allocate(1400, 700, -1, None)
        paned.set_fraction(0.25)
        paned.allocate(680, 700, -1, None)
        # At 680px, 25% is clamped to 260px (~38%). Nudging +0.05 must step
        # visibly past 260px on the first press.
        before = c1.get_width()
        assert before == 260
        paned.nudge_fraction(0.05)
        paned.allocate(680, 700, -1, None)
        assert c1.get_width() > before

        # Double-clicking the divider handle resets to the default 50%.
        paned._on_handle_pressed(None, 2, 0, 0)
        paned.allocate(1400, 700, -1, None)
        assert abs(c1.get_width() - c2.get_width()) <= 1
    finally:
        win.destroy()


def test_vertical_paned_scales_proportionally_across_corner_snaps():
    """Vertical Bible/lexicon split keeps its ratio across height changes."""
    win, paned, top, bot = _make_paned(
        orientation=Gtk.Orientation.VERTICAL,
        min1=150, min2=80, fraction=0.75,
        min_fraction=0.2, max_fraction=0.9, shrink2=True)
    try:
        paned.allocate(600, 800, -1, None)
        top_800 = top.get_height()
        paned.allocate(600, 400, -1, None)
        assert top.get_height() == pytest.approx(top_800 / 2, abs=2)
        paned.allocate(600, 800, -1, None)
        assert top.get_height() == top_800
    finally:
        win.destroy()


def test_menu_split_and_devotional_bar_stay_within_breakpoint_floors():
    """Visiting a devotional must not pin BiblePane's minimum width after
    switching away, and ultra-narrow mode must drop the menu sidebar floor
    below 360px so AdwToolbarView never warns on narrow resizes."""
    _require_display()
    import main
    import window

    app = main.BibleApp(unique=False)
    win = window.BibleWindow(application=app)
    try:
        win._ensure_menu_panel()
        win.pane1._apply_module_change('KJVA')
        base_w = win.pane1.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        # Revealing then hiding the devotional bar leaves no stale min width.
        win.pane1._date_label.set_text('Thursday, December 10')
        win.pane1._date_nav_revealer.set_visible(True)
        win.pane1._date_nav_revealer.set_reveal_child(True)
        win.pane1._date_nav_revealer.set_reveal_child(False)
        win.pane1._date_nav_revealer.set_visible(False)
        after_w = win.pane1.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        assert after_w == base_w

        # Ultra-narrow drops _menu_split and toolbar_view well below 360px.
        win._set_header_narrow(True)
        win._set_panes_narrow(True)
        win._set_ultra_narrow(True)
        tv_min = win._toolbar_view.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        assert tv_min <= 340
    finally:
        win.destroy()


def test_interlinear_chip_bar_wraps_below_half_breakpoint():
    """The interlinear layer-chip bar uses Adw.WrapBox so an interlinear
    beside another wide card view (e.g. Bible Family Tree) still fits inside
    the 680px split breakpoint without AdwToolbarView overflow warnings."""
    _require_display()
    import types
    import interlinear_view

    stub = types.SimpleNamespace(_on_word_click=None, _on_toast=None, _on_hint=None)
    reader = interlinear_view.InterlinearReader(stub)
    win = Adw.Window(content=reader.widget)
    try:
        min_w = reader.widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        assert min_w <= 300
    finally:
        win.destroy()


def test_creeds_medium_mode_fits_above_narrow_breakpoint():
    """CreedsPage medium mode must not require more width than NARROW_SP,
    or AdwBreakpointBin warns in the dead zone just above NARROW_SP."""
    _require_display()
    import types
    import creeds_view

    stub = types.SimpleNamespace(
        _on_open_verse=None, _on_toast=None, _place_changed=lambda: None)
    page = creeds_view.CreedsPage(stub)
    win = Adw.Window(content=page.widget)
    try:
        page.render()
        page._wide, page._narrow = False, False
        page._apply_width()
        root_min = page.widget.get_child().measure(
            Gtk.Orientation.HORIZONTAL, -1)[0]
        assert root_min <= creeds_view.NARROW_SP
    finally:
        win.destroy()
