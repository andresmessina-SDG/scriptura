"""Choosing a slide's layout by its look.

Two popovers of small slides, drawn by the engine that draws the large ones.
`add_page` is what the leader's window offers to add; `change_page` shows the
item picked in each layout it can have, with its own words. Behind them, a
form with only the lines a layout has, its slide beside it as one types, and
a dialog to find a picture in.
"""
import logging
from dataclasses import replace
from functools import partial
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk, Pango

import content
import orders
import slide_items
import slide_layouts
import sword_bridge
import tasks
from a11y import set_accessible_label
from gtk_utils import clear_children, file_dialog_failed
from i18n import _, ngettext
from menu_rows import fill_on_open, menu_page, menu_popover, menu_row
from present_room import SlideArea

_log = logging.getLogger('scriptura.order')

_WIDE = 176
#: The passages and songs of an order can all have the layout of one.
_ALIKE = {'bible': ('bible',), 'hymn': ('hymn', 'song'),
          'song': ('hymn', 'song')}


def _samples(win) -> list[tuple[str, dict]]:
    """What may be added: a layout's name, and an item to show it."""
    def text(layout, *lines):
        return {**slide_items.text_item('\n'.join(lines)), 'layout': layout}
    week, points = _('Notices'), [
        _('Prayer on Wednesday'), _('Youth on Friday'), _('A meal on Sunday')]
    out = [
        (_('Title slide'), text('title', _('The Gospel of John'),
                          _('A series for the new year'))),
        (_('Section'), text('section', _('The Bread of Life'), _('John 6'))),
        (_('One point'), text('point', _('Jesus gives what bread cannot'))),
        (_('Heading and text'), text(
            'body', week, _('We meet on Wednesday to pray for the city.'))),
        (_('Heading and list'), text('body', week,
                                     *(f'- {p}' for p in points))),
        (_('Two columns'), text(
            'columns', _('Ways to serve'), f'- {_("Welcome people")}',
            f'- {_("Make coffee")}', '', f'- {_("Teach children")}',
            f'- {_("Visit the sick")}')),
        (_('Large number'), text('number', '7:00', _('Prayer in the hall'))),
        (_('Quotation'), text('quote', _(
            'Our heart is restless, until it repose in Thee.'),
            '— ' + _('Augustine'))),
    ]
    picture = _a_picture()
    if picture:
        words = f'{_("The Good Shepherd")}\n{_("He knows his own by name.")}'
        out += [(_('Picture'), picture)] + [
            (name, {**picture, 'layout': side, 'caption': words})
            for name, side in ((_('Picture left'), 'left'),
                               (_('Picture behind'), 'behind'))]
    verse = slide_items.bible_item(win._control.bibles()[0], 'John', 3, [16])
    out.append((_('Point and verse'),
                {**verse, 'layout': 'point', 'point': _('God gave first')}))
    return out


def _a_picture() -> dict | None:
    """A picture to show a layout with, from what is on this computer."""
    for words in ('Good Shepherd', 'Jerusalem', 'a'):
        found = slide_items.pictures(words, 1)
        if found:
            return found[0]
    return None


def _style(win):
    """The room's look, without what the leader does to one service's text."""
    return replace(win._show.style, step=0, one_verse=False)


def _cell(name, slide, act, now=False, wide=_WIDE):
    area = SlideArea(width=wide)
    area.show_slide(slide, slide.style)
    area.add_css_class('slide-frame')
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    box.append(area)
    box.append(Gtk.Label(label=name, css_classes=['caption'],
                         max_width_chars=1, hexpand=True,
                         ellipsize=Pango.EllipsizeMode.END))
    button = Gtk.Button(child=box)
    for css in ('flat', 'slide-thumb', *(('slide-live',) if now else ())):
        button.add_css_class(css)
    set_accessible_label(button, _('{name}, chosen').format(name=name)
                         if now else name)
    button.connect('clicked', lambda _b: act())
    return button


def _grid(cells, across):
    grid = Gtk.Grid(column_homogeneous=True, column_spacing=2, row_spacing=2)
    for i, cell in enumerate(cells):
        grid.attach(cell, i % across, i // across, 1, 1)
    return grid


def _heading(text):
    label = Gtk.Label(label=text, xalign=0)
    for css in ('heading', 'dim-label', 'layout-heading'):
        label.add_css_class(css)
    return label


def _page(*children):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.add_css_class('layout-page')
    for child in children:
        box.append(child)
    return Gtk.ScrolledWindow(
        child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
        propagate_natural_height=True, propagate_natural_width=True,
        max_content_height=680)


def look_grid(win):
    """The slide on the screen in each look there is; a press takes it."""
    names = {'paper': _('Paper'), 'plain': _('Plain'), 'night': _('Night'),
             'dusk': _('Dusk'), 'olive': _('Olive'), 'wine': _('Wine')}
    style = _style(win)
    item = (_some(win.items[win._show.item]) if win.items
            else slide_items.text_item(_('The Gospel of John')))
    cells: dict[str, Any] = {}

    def take(look):
        win._control.set_look(look=look)
        for key, cell in cells.items():
            (cell.add_css_class if key == look
             else cell.remove_css_class)('slide-live')
            set_accessible_label(cell, _('{name}, chosen').format(
                name=names[key]) if key == look else names[key])
    for look, name in names.items():
        built = slide_items.build(item, replace(style, look=look))
        if not built.slides:        # one that cannot be shown here
            item = slide_items.text_item(_('The Gospel of John'))
            built = slide_items.build(item, replace(style, look=look))
        cells[look] = _cell(name, built.slides[0], partial(take, look),
                            look == style.look, 104)
    return _grid(cells.values(), 3)


# ── Adding ───────────────────────────────────────────────────────────────────

def add_page(win, others, start=False):
    """`others` are what has no layout to choose: (name, act), or (name, a
    list of such) for a button with a menu. `start` is for the window itself,
    where the slides take the room there is."""
    pop = win._plus_btn.get_popover()

    def then(act):
        pop.popdown()
        act()
    style, cells = _style(win), []
    for name, item in _samples(win):
        built = slide_items.build(item, style)
        if built.slides:
            cells.append(_cell(name, built.slides[0], partial(
                then, partial(_begin, win, name, item)),
                wide=44 if start else _WIDE))
    # As wide as the slides over it, or its one long line would stretch them.
    more = Adw.WrapBox(child_spacing=6, line_spacing=6,
                       natural_line_length=4 * _WIDE)
    for name, act in others:
        if callable(act):
            button = Gtk.Button(label=name)
            button.connect('clicked', lambda _b, act=act: then(act))
        else:
            button = Gtk.MenuButton(label=name, always_show_arrow=True)
            fill_on_open(button, menu_popover(), partial(_rows, act, then))
        button.add_css_class('pill-button')
        more.append(button)
    more.set_margin_start(6)
    more.set_margin_end(6)
    if start:
        page = _page(_grid(cells, 4), _heading(_('Or add')), more)
        page.set_propagate_natural_height(False)
        return page
    return _page(_heading(_('Slides')), _grid(cells, 4),
                 _heading(_('Or add')), more)


def _rows(rows, then):
    """A menu in a menu, or in the window itself, where nothing else would
    close it."""
    page = menu_page()
    for name, act in rows:
        row = menu_row(None, name)
        row.connect('clicked', lambda b, act=act: (
            b.get_ancestor(Gtk.Popover).popdown(), then(act)))
        page.append(row)
    return page


def _begin(win, name, sample):
    """A new slide in the layout picked."""
    layout = sample.get('layout', '')
    if sample['kind'] == 'picture':
        def found(picture):
            if layout:
                edit(win, None, {**picture, 'layout': layout, 'caption': ''},
                     sample)
            else:
                win._add([picture])
        here = win.items[win._viewed] if win.items else {'kind': ''}
        choose_picture(win, found,
                       _art(here) if here['kind'] == 'bible' else ())
    elif sample['kind'] == 'bible':
        edit(win, None, {**sample, 'point': ''}, sample)
    else:
        edit(win, None, {**slide_items.text_item(''), 'layout': layout},
             sample, name)


# ── Changing ─────────────────────────────────────────────────────────────────

def _some(item):
    """Enough of an item to show how a layout looks."""
    item = {k: v for k, v in item.items() if k != 'skip'}
    if item['kind'] == 'bible':
        item['verses'] = (item['verses'] or [1, 2, 3])[:3]
    elif item['kind'] == 'text':
        groups = slide_items._groups(item['words'])[:2]
        item['words'] = '\n\n'.join('\n'.join(g) for g in groups)
    return item


def _second_bible(win, item):
    """A Bible to put beside this one: the order's, the reading page's, or
    one in another language."""
    module, book = item['module'], item['book']
    names = content.text_bible_names()
    language = sword_bridge.module_language(module)
    likely = [i['second'] for i in win.items if i['kind'] == 'bible']
    likely.append(win._control.bibles()[1])
    likely += [n for n in names if sword_bridge.module_language(n) != language]
    likely += names
    return next((n for n in likely if n in names and n != module
                 and sword_bridge.module_has_book(n, book)), '')


def _art(item):
    """The app's pictures of a passage."""
    import imagery_bridge
    from imagery_reader import picture_item
    asked = set(item['verses'])
    found = [i for i in imagery_bridge.art_in_chapter(
        item['book'], item['chapter']) if i['path']]
    if asked:
        close = [i for v in sorted(asked) for i in imagery_bridge.art_for(
            item['book'], item['chapter'], v) if i['path']]
        found = close + found
    seen, out = set(), []
    for it in found:
        if it['path'] not in seen:
            seen.add(it['path'])
            out.append(picture_item(it))
    return out


#: What a passage's own picture can be.
_PICTURED = ('picture', 'behind')


def _pictured(item, picture, key):
    kept = {k: v for k, v in item.items() if k != 'shown'}
    return {**kept, 'layout': key,
            **{k: picture[k] for k in ('source', 'image', 'credit')}}


def in_layout(win, item, key):
    """The item in a layout, and what must still be asked for it: '', a
    'point' or a 'picture'. None where it cannot be."""
    if item['kind'] != 'bible':
        return slide_layouts.given(item, key), ''
    if key in ('beside', 'over') and not item['second']:
        second = _second_bible(win, item)
        if not second:
            return None
        item = {**item, 'second': second}
    if key == 'point' and not item.get('point'):
        return {**item, 'layout': key, 'point': _('Your point here')}, key
    if key in _PICTURED and not item.get('image'):
        art = _art(item)
        if art:
            return _pictured(item, art[0], key), ''
        shown = _a_picture()
        return (_pictured(item, shown, key), key) if shown else None
    return slide_layouts.given(item, key), ''


def can_change(item):
    return len(slide_layouts.of(item)) > 1


def change_page(win):
    at = win._viewed
    item = win.items[at]
    pop = win._layout_btn.get_popover()
    now, style = slide_layouts.now(item), _style(win)
    alike = [i for i in win.items
             if i['kind'] in _ALIKE.get(item['kind'], ())]
    everywhere = Gtk.Switch(valign=Gtk.Align.CENTER)

    def then(act):
        pop.popdown()
        act()
    cells = []
    for key, name in slide_layouts.of(item):
        made = in_layout(win, _some(item), key)
        built = made and slide_items.build(made[0], style)
        if not built or not built.slides or built.unlaid:
            continue
        cells.append(_cell(name, built.slides[0], lambda key=key: then(
            lambda: _apply(win, at, key, everywhere.get_active())),
            now=key == now))
    page = [_grid(cells, 4 if len(cells) in (4, 7, 8)
                  else min(3, len(cells)))]
    if len(alike) > 1:
        row = Gtk.Box(spacing=12)
        row.add_css_class('layout-heading')
        text = (_('Use for every passage in this order')
                if item['kind'] == 'bible'
                else _('Use for every hymn and song in this order'))
        row.append(Gtk.Label(label=text, xalign=0, hexpand=True))
        set_accessible_label(everywhere, text)
        row.append(everywhere)
        page.append(row)
        everywhere.connect('notify::active', lambda s, _p: s.get_active()
                           and _apply(win, at, now, True))
    if now == 'behind':
        page.append(_part_row(win, at))
    if now in _PICTURED and item['kind'] == 'bible':
        other = Gtk.Button(label=_('Another picture…'), halign=Gtk.Align.START)
        other.add_css_class('pill-button')
        other.connect('clicked', lambda _b: then(lambda: choose_picture(
            win, lambda p: win._change(at, _pictured(item, p, now)),
            _art(item))))
        page.append(other)
    return _page(*page)


def _part_row(win, at):
    """Which part of a picture that fills the slide is seen."""
    row = Gtk.Box(spacing=12)
    row.add_css_class('layout-heading')
    name = _('Part of the picture')
    row.append(Gtk.Label(label=name, xalign=0, hexpand=True))
    parts = Adw.ToggleGroup()
    for key, text in (('auto', _('Automatic')), ('top', _('Top')),
                      ('middle', _('Centre')), ('bottom', _('Bottom'))):
        parts.add(Adw.Toggle(name=key, label=text))
    parts.set_active_name(win.items[at].get('shown', 'auto'))
    set_accessible_label(parts, name)

    def chosen(group, _p):
        key = group.get_active_name()
        win._with(at, shown='' if key == 'auto' else key)
    parts.connect('notify::active-name', chosen)
    row.append(parts)
    return row


def _apply(win, at, key, everywhere):
    item = win.items[at]
    made, ask = in_layout(win, item, key)
    if ask == 'point':
        edit(win, at, {**item, 'layout': 'point', 'point': ''},
             {**_some(made), 'layout': 'point'})
        return
    if ask:
        choose_picture(win, lambda p: win._change(at,
                                                  _pictured(item, p, key)))
        return
    changed = {at: made}
    # A point and a picture belong to one passage.
    if everywhere and key not in ('point', *_PICTURED):
        for i, other in enumerate(win.items):
            if (i != at and other['kind'] in _ALIKE[item['kind']]
                    and other.get('layout') not in ('point', *_PICTURED)):
                laid = in_layout(win, {
                    **other, 'second': other['second'] or made['second']}
                    if key in ('beside', 'over') and sword_bridge.
                    module_has_book(made['second'], other['book'])
                    and other['module'] != made['second']
                    else other, key)
                if laid:
                    changed[i] = laid[0]
    win._change_several(changed)


# ── The form ─────────────────────────────────────────────────────────────────

def fits_form(item):
    """Whether an item's words are no more than its layout's form has lines
    for. More are edited as words of one's own."""
    layout = item.get('layout')
    if item['kind'] == 'picture':
        return bool(layout)
    if item['kind'] != 'text' or not layout:
        return False
    groups = slide_items._groups(item['words'])
    if len(groups) > (2 if layout == 'columns' else 1):
        return False
    return len(groups[0] if groups else ()) <= {
        'title': 2, 'section': 2, 'number': 2, 'point': 1}.get(layout, 999)


class _Form:
    """The lines of one layout, and the slide they make."""

    def __init__(self, win, at, item, sample):
        self.win, self.at, self.item, self.sample = win, at, item, sample
        self.fields: dict[str, Any] = {}
        self.rows: dict[str, Any] = {}
        self.handlers: list[tuple[Any, int]] = []
        self.group = Adw.PreferencesGroup()
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.box.append(self.group)
        self.first: Any = None
        self.listed: Any = None

    def on(self, widget, signal, act):
        self.handlers.append((widget, widget.connect(signal, act)))

    def line(self, key, name, text='', most=0):
        row = Adw.EntryRow(title=name, activates_default=True)
        if most:
            row.set_max_length(most)
        row.set_text(text)
        self.on(row, 'changed', lambda r: (r.remove_css_class('error'),
                                           self.draw()))
        self.group.add(row)
        self.rows[key] = row
        self._keep(key, row, row.get_text)

    def words(self, key, name, lines, into=None, tall=130):
        frame, view = self.win._words_box('\n'.join(lines), tall)
        frame.set_hexpand(True)
        set_accessible_label(view, name)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(Gtk.Label(label=name, xalign=0, css_classes=['heading']))
        box.append(frame)
        (into or self.box).append(box)
        buf = view.get_buffer()
        self.on(buf, 'changed', lambda _b: self.draw())
        self._keep(key, view, lambda: buf.get_text(*buf.get_bounds(), True))

    def _keep(self, key, widget, read):
        self.fields[key] = read
        self.first = self.first or widget

    def list_switch(self, on):
        self.listed = Adw.SwitchRow(title=_('Each line is a point of a list'),
                                    active=on)
        self.on(self.listed, 'notify::active', lambda *_a: self.draw())
        self.group.add(self.listed)

    def said(self, key):
        return ' '.join(self.fields[key]().split())

    def lines(self, key):
        """A box's lines; a blank one would start another slide."""
        out = [x.strip() for x in self.fields[key]().splitlines() if x.strip()]
        if self.listed is not None and self.listed.get_active():
            out = [f'- {x}' if not slide_items._POINT_RE.match(x) else x
                   for x in out]
        return out

    def made(self):
        """The item as the form stands, or None with nothing in it."""
        raise NotImplementedError

    # ── The slide beside it ──────────────────────────────────────────────
    def preview(self):
        self.area = SlideArea(width=328)
        self.area.add_css_class('slide-frame')
        self.note = Gtk.Label(xalign=0, wrap=True, width_chars=40,
                              css_classes=['caption', 'dim-label'])
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                       valign=Gtk.Align.START)
        side.append(self.area)
        side.append(self.note)
        self.draw()
        return side

    area: Any = None

    def draw(self):
        if self.area is None:
            return
        item = self.made()
        built = slide_items.build(item or self.sample, _style(self.win))
        slide = built.slides[0] if built.slides else None
        self.area.show_slide(slide, slide.style if slide
                             else self.win._show.style)
        n = len(built.slides)
        self.note.set_label(
            _('An example, until you write your own.') if item is None
            else built.problem or (
                _('Too much for this layout, so it is shown without it.')
                if built.unlaid else
                ngettext('{n} slide', '{n} slides', n).format(n=n)
                if n > 1 else ''))

    def keep(self):
        item = self.made()
        if item is None:
            self.first.grab_focus()
            return False
        if self.at is None:
            self.win._add([item])
        else:
            self.win._change(self.at, item)
        return True


class _TextForm(_Form):
    def __init__(self, win, at, item, sample):
        super().__init__(win, at, item, sample)
        self.layout = item['layout']
        groups = slide_items._groups(item['words'])
        head, *rest = groups[0] if groups else ['']
        new = at is None
        if self.layout in ('title', 'section', 'number'):
            self.line('head', {'title': _('Heading'), 'section': _('Section'),
                               'number': _('Number')}[self.layout], head)
            self.line('rest', _('Line under it'), rest[0] if rest else '')
        elif self.layout == 'point':
            self.line('head', _('Point'), head)
        elif self.layout == 'quote':
            said, who = slide_layouts.who_said(groups[0] if groups else [])
            self.words('rest', _('Quotation'), said)
            self.box.reorder_child_after(self.group, self.box.get_last_child())
            self.line('who', _('Who said it'), who)
        else:
            columns = self.layout == 'columns'
            one, two = (slide_layouts.halves(groups)[1:] if groups and columns
                        else (rest, []))
            both = [*one, *two] if not new else sample['words'].splitlines()[1:]
            mark = slide_items._POINT_RE
            listed = any(both) and all(mark.match(x) for x in both if x)
            if listed:
                one, two = ([mark.sub('', x) for x in c] for c in (one, two))
            self.line('head', _('Heading'), head)
            self.list_switch(listed)
            into = None
            if columns:
                into = Gtk.Box(spacing=12, homogeneous=True)
                self.box.append(into)
            self.words('one', _('First column') if columns
                       else _('Words on the screen'), one, into)
            if columns:
                self.words('two', _('Second column'), two, into)
        if item['title']:
            self.line('name', _('Name in the order'), item['title'])

    def made(self):
        if self.layout == 'quote':
            lines, who = self.lines('rest'), self.said('who')
            lines += [f'— {who}'] if who and lines else []
        elif self.layout in ('body', 'columns'):
            head, one = self.said('head'), self.lines('one')
            two = self.lines('two') if 'two' in self.fields else []
            lines = [head, *one, *(['', *two] if two else [])]
        else:
            lines = [self.said('head')]
            if 'rest' in self.fields and self.said('rest'):
                lines.append(self.said('rest'))
        if not any(lines):
            return None
        if 'head' in self.fields and not lines[0]:
            # The first line is the heading, so there is always one.
            lines[0] = self.sample['words'].split('\n')[0]
        name = ({'title': self.said('name')} if 'name' in self.fields else {})
        return {**self.item, **name, 'words': '\n'.join(lines)}

    def keep(self):
        head = self.rows.get('head')
        if head is not None and not self.said('head'):
            head.add_css_class('error')
            head.grab_focus()
            return False
        return super().keep()


class _PictureForm(_Form):
    def __init__(self, win, at, item, sample):
        super().__init__(win, at, item, sample)
        head, *rest = (item['caption'] or '').splitlines() or ['']
        self.row = Adw.ActionRow(title=_('Picture'), use_markup=False,
                                 subtitle=item['title'], subtitle_lines=1)
        change = Gtk.Button(label=_('Change…'), valign=Gtk.Align.CENTER)
        self.on(change, 'clicked',
                lambda _b: choose_picture(win, self._put))
        self.row.add_suffix(change)
        self.group.add(self.row)
        self.line('head', _('Heading'), head)
        self.line('credit', _('Credit'), item['credit'])
        self.line('name', _('Name in the order'), item['title'])
        self.words('one', _('Line under it') if item['layout'] == 'behind'
                   else _('Words beside the picture'), rest)

    def _put(self, picture):
        self.item = {**self.item, **{k: picture[k] for k in (
            'source', 'image', 'title', 'credit')}}
        self.item.pop('shown', None)
        self.row.set_subtitle(picture['title'])
        self.rows['credit'].set_text(picture['credit'])
        self.rows['name'].set_text(picture['title'])
        self.draw()

    def made(self):
        lines = [self.said('head'), *self.lines('one')]
        return {**self.item, 'caption': '\n'.join(x for x in lines if x),
                'credit': self.said('credit'), 'title': self.said('name')}


class _PointForm(_Form):
    def __init__(self, win, at, item, sample):
        super().__init__(win, at, item, sample)
        self.line('point', _('Point'), item['point'], orders.LONGEST_POINT)
        self.line('ref', _('Passage'),
                  '' if at is None else slide_items.title(item))
        self.found: list[dict] = []

    def made(self):
        point, ref = self.said('point'), self.said('ref')
        if not point and not ref:
            return None
        module, second = self.item['module'], self.item['second']
        if ref == slide_items.title(self.item):
            self.found = [self.item]
        else:
            self.found = slide_items.passages(
                ref, module, second, self.win._control.find_book).items
        base = self.found[0] if self.found else self.sample
        return {**base, 'layout': 'point',
                'point': point or self.sample['point']}

    def keep(self):
        item = self.made()
        for key, bad in (('point', not self.said('point')),
                         ('ref', item is None or not self.found)):
            if bad:
                row = self.rows[key]
                row.add_css_class('error')
                row.grab_focus()
                return False
        point = {'layout': 'point', 'point': self.said('point')}
        new = [{**found, **point} for found in self.found]
        if self.at is None:
            self.win._add(new)
        else:
            old = {k: v for k, v in self.item.items() if k in orders.SAID}
            self.win._change(self.at, *({**i, **old, **point} for i in new))
        return True


def edit(win, at, item, sample=None, name=''):
    """The form for an item's layout. `sample` stands on the slide until
    something is written."""
    if sample is None:
        sample = item
    kind = {'text': _TextForm, 'picture': _PictureForm,
            'bible': _PointForm}[item['kind']]
    form = kind(win, at, item, sample)
    name = name or next(n for k, n in slide_layouts.of(item)
                        if k == item['layout'])
    both = Gtk.Box(spacing=18, homogeneous=True)
    both.append(form.box)
    both.append(form.preview())
    dialog = win._dialog(name, [both], form.keep,
                         _('Add') if at is None else _('Save'), form.first,
                         wide=820)
    dialog._form = form
    let_go_when_closed(dialog, form.handlers)
    return dialog


def let_go_when_closed(dialog, handlers):
    """What a form does as one types would keep it in memory."""
    def let_go():
        for widget, handler in handlers:
            widget.disconnect(handler)
        handlers.clear()
        return GLib.SOURCE_REMOVE
    dialog.connect('closed', lambda _d: GLib.idle_add(let_go))


# ── Finding a picture ────────────────────────────────────────────────────────

def choose_picture(win, done, found=()):
    """Ask for one of the app's pictures, or a file; `done` has it as an item.
    `found` is shown before anything is typed."""
    entry = Gtk.SearchEntry(placeholder_text=_('A name or an artist'),
                            hexpand=True)
    set_accessible_label(entry, _('Find a picture'))
    flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                       min_children_per_line=3, max_children_per_line=4,
                       column_spacing=6, row_spacing=6,
                       valign=Gtk.Align.START)
    flow.set_focusable(False)
    nothing = Gtk.Label(wrap=True, css_classes=['dim-label'])
    shown: list[dict] = []

    def pick(item):
        dialog.close()
        done(item)

    def fill(*_a):
        text = entry.get_text().strip()
        shown[:] = slide_items.pictures(text, 12) if text else [*found][:12]
        clear_children(flow)
        for item in shown:
            flow.append(_picture_cell(item, pick))
        nothing.set_label('' if shown else _('No picture by that name.')
                          if text else _(
                              'Type a name, such as Good Shepherd, or choose '
                              'a file of your own.'))
        nothing.set_visible(not shown)
    handlers = [
        (entry, entry.connect('search-changed', fill)),
        (entry, entry.connect('activate', lambda _e: (
            fill(), shown and pick(shown[0])))),
        # The entry keeps Esc to itself.
        (entry, entry.connect('stop-search', lambda _e: dialog.close()))]
    pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                   height_request=380)
    for child in (entry, nothing, flow):
        pane.append(child)
    dialog: Any = win._dialog(_('Picture'), [pane],
                              lambda: _choose_file(win, done), _('A file…'),
                              entry, wide=640)
    let_go_when_closed(dialog, handlers)
    dialog.connect('closed', lambda _d: clear_children(flow))
    fill()
    dialog._entry = entry
    return dialog


def _picture_cell(item, pick):
    picture = Gtk.Picture.new_for_filename(slide_items.picture_file(item))
    picture.set_size_request(130, 100)
    picture.set_can_shrink(True)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    box.append(picture)
    box.append(Gtk.Label(label=item['title'], css_classes=['caption'],
                         max_width_chars=1, hexpand=True,
                         ellipsize=Pango.EllipsizeMode.END))
    button = Gtk.Button(child=box, tooltip_text=item['title'])
    button.add_css_class('flat')
    button.add_css_class('slide-thumb')
    set_accessible_label(button, item['title'])
    button.connect('clicked', lambda _b: pick(item))
    return button


def _choose_file(win, done):
    dialog = Gtk.FileDialog(title=_('Choose a picture'))
    dialog.set_filters(win._picture_filter())

    def chosen(dialog, result):
        try:
            path = dialog.open_finish(result).get_path()
        except GLib.Error as err:
            if file_dialog_failed(err):
                win._say(_('Could not open that picture'))
            return
        take_file(win, path, done)
    dialog.open(win, Gio.Cancellable(), chosen)


def take_file(win, path, done):
    """Copy a picture into the app's folder, off the main thread."""
    def work(_task):
        if path is None:            # not a file on this computer
            raise OSError('no path')
        return orders.keep_picture(path)

    def kept(name):
        if not win._shut:
            done({'kind': 'picture', 'source': 'file', 'image': name,
                  'title': GLib.path_get_basename(path).rsplit('.', 1)[0],
                  'caption': '', 'credit': ''})

    def failed(exc):
        _log.warning('picture not kept: %s', exc)
        if not win._shut:
            win._say(_('Could not open that picture'))
    tasks.submit('layout-picture', work, kept, failed)
