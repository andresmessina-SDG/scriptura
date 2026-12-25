"""The parts every menu in the app is built from: row, title, page, rule.

The verse menu set the shape and the other menus take it from here, so a
menu cannot drift to its own weight or inset. A row is regular type; bold is
for titles.

Rows are buttons in a popover. `GtkPopoverMenu` gives menu semantics for free
but **cannot show an icon** — measured under GTK 4.22: a model item's `icon`
attribute is ignored and setting `GtkModelButton:icon` leaves the image
hidden, because that image is only drawn for `iconic` (icon-only) buttons.
The app draws its own line art, so the rows are ours and the semantics are put
on by hand: `MENU_ITEM` here, and `menu_popover` for the menu itself.
"""
from collections.abc import Callable

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, Pango

from a11y import set_role
from gtk_utils import text_scale

#: The icon gutter: glyph, then the gap to the words. Every row in a menu
#: starts its words at the same x.
_ICON = 16
_GUTTER = 10
#: The space round a page's rows.
ROW_PAD = 6
#: Room for a mark that is not a 16px icon (אΩ, ※, a pane's number), so the
#: words beside marks of different widths still line up.
_MARK = 22

#: How much of a manuscript's title a menu row carries. The verse menu's pages
#: share one width — the stack is homogeneous, so the longest label anywhere,
#: including a slide away, sets how wide the menu opens over the verse.
#: Measured: an untruncated title took it from 270px to 390px.
_TITLE_CAP = 24


def short_title(title: str | None) -> str:
    """`title`, capped so one long sermon name cannot widen the whole menu."""
    title = ' '.join((title or '').split())
    return title if len(title) <= _TITLE_CAP \
        else title[:_TITLE_CAP].rstrip() + '…'


def menu_popover() -> Gtk.Popover:
    """An empty popover that a screen reader announces as a menu."""
    return Gtk.Popover(accessible_role=Gtk.AccessibleRole.MENU)


def menu_row(lead: str | Gtk.Widget | None, label: str,
             submenu: bool = False, checked: bool | None = None,
             radio: bool = False) -> Gtk.Button:
    """A flat menu row: leading mark, label, and a chevron when it leads to
    a page rather than doing something.

    `lead` is an icon's name, or a widget to centre in the wider column a
    menu with drawn marks needs, or None. `checked` is None for a row that
    does something, and True or False for one that can be on or off; `radio`
    says only one row of its group is on at a time.
    """
    btn = Gtk.Button()
    btn.add_css_class('flat')
    btn.add_css_class('menu-row')
    content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=_GUTTER)
    if isinstance(lead, str):
        image = Gtk.Image.new_from_icon_name(lead)
        image.set_pixel_size(_ICON)
        content.append(image)
    elif lead is not None:
        slot = Gtk.CenterBox()
        slot.set_size_request(round(_MARK * text_scale(slot)), -1)
        slot.set_center_widget(lead)
        content.append(slot)
    text = Gtk.Label(label=label, xalign=0, hexpand=True)
    text.set_ellipsize(Pango.EllipsizeMode.END)
    content.append(text)
    if submenu:
        chevron = Gtk.Image.new_from_icon_name('scriptura-pan-end-symbolic')
        chevron.add_css_class('dim-label')
        content.append(chevron)
    btn.set_child(content)
    if checked is None:
        set_role(btn, Gtk.AccessibleRole.MENU_ITEM)
    else:
        set_role(btn, Gtk.AccessibleRole.MENU_ITEM_RADIO if radio
                 else Gtk.AccessibleRole.MENU_ITEM_CHECKBOX)
        # The check keeps its room when off, so a menu is one width whatever
        # is on.
        btn._tick = Gtk.Image.new_from_icon_name(
            'scriptura-object-select-symbolic')
        content.append(btn._tick)
        set_checked(btn, checked)
    return btn


def set_checked(row: Gtk.Button, on: bool) -> None:
    """Draw or clear a checkable row's check, and say so to a screen reader."""
    row._tick.set_opacity(1.0 if on else 0.0)
    # CHECKED is a tristate: GTK reads it as an int, not a bool.
    row.update_state([Gtk.AccessibleState.CHECKED], [int(on)])


def menu_title(text: str) -> Gtk.Label:
    """What the menu is about, over the middle of it.

    It began as a dim `caption` set against the labels' left edge, and read
    as a row that had lost its icon rather than as the menu's name. A title
    belongs to the whole popover, not to the column of rows under it: it is
    centred, and set in `heading` like the compare popover's own title, so
    the menu opens saying which verse it is holding.
    """
    lbl = Gtk.Label(label=text)
    lbl.set_halign(Gtk.Align.CENTER)
    lbl.add_css_class('heading')
    lbl.set_ellipsize(Pango.EllipsizeMode.END)
    lbl.set_margin_top(4)
    lbl.set_margin_bottom(4)
    return lbl


def menu_page() -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_margin_start(ROW_PAD)
    box.set_margin_end(ROW_PAD)
    box.set_margin_top(ROW_PAD)
    box.set_margin_bottom(ROW_PAD)
    set_role(box, Gtk.AccessibleRole.GROUP)
    return box


def menu_separator() -> Gtk.Separator:
    rule = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    rule.set_margin_top(4)
    rule.set_margin_bottom(4)
    return rule


def fill_on_open(button: Gtk.MenuButton, popover: Gtk.Popover,
                 build: Callable[[], Gtk.Widget]) -> None:
    """Fill `popover` from `build()` each time `button` opens it.

    Before it opens, not from its `show` signal: GTK puts the keyboard on the
    first row as a popover opens, and rows that arrive after that miss it, so
    the first arrow press was spent on stepping into the menu.
    """
    button.set_popover(popover)
    button.set_create_popup_func(lambda _b: popover.set_child(build()))
