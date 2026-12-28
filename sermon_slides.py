"""Make slides from this sermon: pick from what it has to show, and the order
of service gets those things in the order the sermon comes to them."""
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk

import slide_items
from i18n import _, ngettext
from present_room import SlideArea


def offer(root, sermon):
    """`root` is the Annotations window; the reading window is behind it."""
    from annotations_window import reference_names
    reading = root.get_transient_for()
    module, second = reading._present.bibles()
    items = slide_items.from_sermon(sermon, reference_names(), module, second)
    if not items:
        dialog = Adw.AlertDialog(
            heading=_('Nothing to show yet'),
            body=_('Slides come from a sermon’s title, its one sentence, its '
                   'headings and the passages it names.'))
        dialog.add_response('ok', _('OK'))
        dialog.present(root)
        return None
    dialog = Adw.Dialog(title=_('Slides from this sermon'), content_width=460,
                        content_height=560)
    checks: list[Gtk.CheckButton] = []
    words = Adw.SwitchRow(
        title=_('Keep the sermon’s words with the slides'),
        subtitle=_('In your window and on a connected phone. The room does '
                   'not see them.'),
        active=True, visible=any(i.get('sermon') for i in items))
    group = Adw.PreferencesGroup(
        description=_('Untick what you do not want. The sermon stays as it '
                      'is.'))
    ok = Gtk.Button()
    ok.add_css_class('suggested-action')

    def count(*_a):
        n = sum(c.get_active() for c in checks)
        ok.set_label(ngettext('Add {n} item', 'Add {n} items', n).format(n=n))
        ok.set_sensitive(n > 0)
    style = reading._present.show.style
    for item in items:
        made = slide_items.build(item, style).slides
        row = Adw.ActionRow(title=item.get('point') or slide_items.title(item),
                            use_markup=False,
                            subtitle=slide_items.title(item)
                            if item.get('point')
                            else slide_items.detail(item, len(made)))
        row.set_title_lines(2)
        if made:
            face = SlideArea(width=128)
            face.set_valign(Gtk.Align.CENTER)
            face.add_css_class('slide-frame')
            face.show_slide(made[0], style)
            row.add_suffix(face)
        check = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
        check.connect('toggled', count)
        row.add_prefix(check)
        row.set_activatable_widget(check)
        checks.append(check)
        group.add(row)
    count()

    def add(_b):
        dialog.close()
        reading.add_to_order(
            slide_items.chosen(items, [c.get_active() for c in checks],
                               words.get_active()),
            root._toast_overlay.add_toast)
    ok.connect('clicked', add)
    cancel = Gtk.Button(label=_('Cancel'))
    cancel.connect('clicked', lambda _b: dialog.close())
    bar = Adw.HeaderBar(show_start_title_buttons=False,
                        show_end_title_buttons=False)
    bar.pack_start(cancel)
    bar.pack_end(ok)
    view = Adw.ToolbarView()
    view.add_top_bar(bar)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    box.add_css_class('order-dialog')
    over = Adw.PreferencesGroup(visible=words.get_visible())
    over.add(words)
    box.append(over)
    box.append(group)
    view.set_content(Gtk.ScrolledWindow(
        child=box, hscrollbar_policy=Gtk.PolicyType.NEVER))
    dialog.set_child(view)
    dialog.present(root)
    dialog.set_focus(ok)
    return dialog
