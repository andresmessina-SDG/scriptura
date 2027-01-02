"""module_picker.py — the pane's module selector.

A MenuButton whose popover lists the installed modules (with a search
field and language chips), flips to a per-module info page, and offers
removal behind a confirmation. Extracted from BiblePane; it reaches back
to the pane for the module list, the active module, switching, and the
refresh/toast callbacks — the same composition style as LexiconPanel,
GenbookReader, CatenaReader, and PaneSearch.
"""

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib, Pango
from a11y import set_accessible_label
from gtk_utils import clear_children

import bible_family
import i18n
import re
import module_labels
import content
import motion
import updates
from i18n import _, N_
from module_details import fill, split_byline

_NON_WORD_RE = re.compile(r'\W+')


class ModulePicker:
    # Module languages never change at runtime. The chips call _lang_of()
    # for every module on every keystroke / chip toggle; uncached that's
    # many SWORD/SQLite probes. Class-level so all panes share the cache.
    _lang_cache: dict = {}

    def __init__(self, pane):
        self._pane = pane
        self._search = ''
        self._kind = 'all'
        self._lang = 'All'
        self._info_name = None
        self._card_idle = 0
        self._updating_tabs = False
        self._tab_buttons: dict = {}
        self._lang_rows: dict = {}
        self._build()

    # ── public surface used by the pane ───────────────────────────────────────

    @property
    def menu_button(self):
        return self._button

    def set_current_label(self, name):
        self._label.set_label(module_labels.display_name(name))

    @classmethod
    def invalidate_lang_cache(cls):
        cls._lang_cache.clear()

    # ── construction ──────────────────────────────────────────────────────────

    def _build(self):
        self._button = Gtk.MenuButton()
        self._button.set_hexpand(False)
        self._button.set_size_request(90, -1)
        self._button.add_css_class('flat')
        self._button.add_css_class('pane-module-button')
        self._label = Gtk.Label(
            label=module_labels.display_name(self._pane.module), xalign=0)
        self._label.set_ellipsize(Pango.EllipsizeMode.END)
        self._label.set_max_width_chars(32)
        self._label.add_css_class('pane-module-title')
        label_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        label_box.append(self._label)
        label_box.append(Gtk.Image.new_from_icon_name('scriptura-pan-down-symbolic'))
        self._button.set_child(label_box)
        self._popover = self._build_popover()
        self._button.set_popover(self._popover)
        # Populate before the popover maps (not on its 'show' signal): building
        # the list afterwards resizes the popover post-map, which costs it the
        # autohide grab and leaves it stuck open on a click-away.
        self._button.set_create_popup_func(self._before_popup)
        self._button.connect('unrealize', self._on_unrealize)

    def _on_unrealize(self, _widget):
        if self._card_idle:
            GLib.source_remove(self._card_idle)
            self._card_idle = 0

    def _before_popup(self, _button):
        # Cap the popover pages to the window width so they don't overflow a
        # narrow window (340 when there's room).
        root = self._pane.get_root()
        win_w = root.get_width() if root is not None else 0
        w = 340 if win_w <= 0 else max(260, min(340, win_w - 24))
        self._list_page.set_size_request(w, -1)
        self._info_page.set_size_request(w, -1)
        self._refresh()

    def _build_popover(self):
        pop = Gtk.Popover()
        pop.set_has_arrow(True)

        stack = Gtk.Stack()
        stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        stack.set_transition_duration(motion.DURATION_SHORT)
        # Let each page drive its own height so a short tab (one-item
        # Imagery) doesn't reserve the full list height of dead space.
        stack.set_vhomogeneous(False)
        self._stack = stack

        # ── List page ────────────────────────────────────────────────
        self._list_page = list_page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=6)
        list_page.set_size_request(340, -1)
        list_page.set_margin_start(8)
        list_page.set_margin_end(8)
        list_page.set_margin_top(8)
        list_page.set_margin_bottom(8)

        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._search_entry = Gtk.SearchEntry(hexpand=True)
        self._search_entry.set_placeholder_text(_('Filter modules…'))
        self._search_entry.connect('search-changed', self._on_search_changed)
        search_row.append(self._search_entry)

        # Language demoted to a filter menu — only ever shown for a
        # multilingual library (see _build_lang_menu).
        self._lang_button = Gtk.MenuButton(icon_name='scriptura-globe-symbolic')
        self._lang_button.add_css_class('flat')
        self._lang_button.set_tooltip_text(_('Filter by language'))
        set_accessible_label(self._lang_button, _('Filter by language'))
        self._lang_button.set_valign(Gtk.Align.CENTER)
        lang_pop = Gtk.Popover()
        lang_pop.set_has_arrow(True)
        self._lang_popover = lang_pop
        self._lang_list = Gtk.ListBox()
        self._lang_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._lang_list.add_css_class('navigation-sidebar')
        self._lang_list.connect('row-activated', self._on_lang_row_activated)
        lang_pop.set_child(self._lang_list)
        self._lang_button.set_popover(lang_pop)
        search_row.append(self._lang_button)
        list_page.append(search_row)

        # Kind tabs (underline style). Built from the kinds actually installed.
        self._tabs_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self._tabs_box.add_css_class('module-tabs')
        self._tabs_box.set_halign(Gtk.Align.CENTER)
        list_page.append(self._tabs_box)

        list_scroll = Gtk.ScrolledWindow(vexpand=True)
        list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # Shrink-to-fit: the popover follows the list's natural height up to
        # a cap, then scrolls — instead of a fixed 420 with empty space.
        list_scroll.set_propagate_natural_height(True)
        list_scroll.set_min_content_height(120)
        list_scroll.set_max_content_height(360)
        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._listbox.add_css_class('navigation-sidebar')
        self._listbox.add_css_class('module-list')
        self._listbox.connect('row-activated', self._on_row_activated)
        list_scroll.set_child(self._listbox)
        list_page.append(list_scroll)

        stack.add_named(list_page, 'list')

        # ── Info page ────────────────────────────────────────────────
        self._info_page = info_page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8)
        info_page.set_size_request(340, -1)
        info_page.set_margin_start(8)
        info_page.set_margin_end(8)
        info_page.set_margin_top(8)
        info_page.set_margin_bottom(8)

        info_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        back_btn = Gtk.Button(icon_name='scriptura-go-previous-symbolic')
        back_btn.add_css_class('flat')
        back_btn.set_tooltip_text(_('Back to list'))
        set_accessible_label(back_btn, _('Back to list'))
        back_btn.connect('clicked', lambda _b: stack.set_visible_child_name('list'))
        info_header.append(back_btn)
        # The publisher beside Back; the module's name is the body's title.
        self._info_kicker = Gtk.Label(xalign=0, hexpand=True)
        self._info_kicker.add_css_class('family-card-kicker')
        info_header.append(self._info_kicker)
        info_page.append(info_header)

        self._info_scroll = info_scroll = Gtk.ScrolledWindow(vexpand=True)
        info_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        info_scroll.set_propagate_natural_height(True)
        info_scroll.set_min_content_height(160)
        info_scroll.set_max_content_height(360)
        self._info_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._info_body.set_margin_start(10)
        self._info_body.set_margin_end(10)
        self._info_body.set_margin_bottom(8)
        info_scroll.set_child(self._info_body)
        info_page.append(info_scroll)

        # Pinned at the bottom of the info page — deliberate, behind a
        # confirmation. Hidden for system modules and when this is the
        # pane's last remaining module.
        self._remove_btn = Gtk.Button()
        self._remove_btn.set_child(Adw.ButtonContent(
            icon_name='scriptura-user-trash-symbolic', label=_('Remove module')))
        self._remove_btn.add_css_class('destructive-action')
        self._remove_btn.set_margin_top(4)
        self._remove_btn.connect('clicked', self._on_remove_clicked)
        info_page.append(self._remove_btn)

        stack.add_named(info_page, 'info')
        stack.set_visible_child_name('list')

        pop.set_child(stack)
        return pop

    # ── list page ──────────────────────────────────────────────────────────────

    # Kind tabs, in display order. The picker shows 'All' plus only the
    # kinds actually installed.
    _TAB_DEFS = [('all', N_('All')), ('bible', N_('Bibles')),
                 ('commentary', N_('Commentary')), ('imagery', N_('Imagery')),
                 ('books', N_('Books')),
                 ('dictionary', N_('Dictionaries'))]
    # Section order + headers for the grouped 'All' view.
    _KIND_ORDER = ['bible', 'commentary', 'imagery', 'books', 'dictionary']
    _KIND_HEADERS = {'bible': N_('Translations'), 'commentary': N_('Commentary'),
                     'imagery': N_('Imagery'), 'books': N_('Books & Confessions'),
                     'dictionary': N_('Dictionaries')}
    # Collapse SWORD's redundant ISO variants so the language menu isn't
    # a wall of near-duplicates (en/eng, es/spa, la/lat).
    _LANG_NORMALIZE = {'eng': 'en', 'spa': 'es', 'lat': 'la',
                       'fra': 'fr', 'deu': 'de', 'ger': 'de',
                       'hbo': 'he'}   # ancient Hebrew folds into Hebrew
    _LANG_NAMES = {'All': N_('All languages'), 'en': N_('English'),
                   'enm': N_('Middle English'), 'es': N_('Spanish'),
                   'grc': N_('Greek'), 'la': N_('Latin'), 'ru': N_('Russian'),
                   'fr': N_('French'), 'de': N_('German'), 'he': N_('Hebrew')}

    def _lang_of(self, name):
        cached = self._lang_cache.get(name)
        if cached is not None:
            return cached
        norm = content.normalise_language(content.language(name))
        norm = self._LANG_NORMALIZE.get(norm, norm)
        self._lang_cache[name] = norm
        return norm

    def _refresh(self):
        self._stack.set_visible_child_name('list')
        self._search = ''
        if self._search_entry.get_text():
            self._search_entry.set_text('')
        self._kind = 'all'
        self._build_tabs()
        self._build_lang_menu()
        self._rebuild_list()

    def _build_tabs(self):
        clear_children(self._tabs_box)
        self._tab_buttons = {}
        kinds = {content.kind(name) for name in self._pane._names}
        present = [k for k, _ in self._TAB_DEFS if k == 'all' or k in kinds]
        if self._kind not in present:
            self._kind = 'all'

        # 'All' plus a single kind = nothing to filter; hide the bar.
        if len(present) <= 2:
            self._tabs_box.set_visible(False)
            self._kind = 'all'
            return
        self._tabs_box.set_visible(True)

        labels = dict(self._TAB_DEFS)
        self._updating_tabs = True
        for k in present:
            btn = Gtk.ToggleButton(label=_(labels[k]))
            if k == self._kind:
                btn.set_active(True)
            btn.connect('toggled', self._on_tab_toggled, k)
            self._tabs_box.append(btn)
            self._tab_buttons[k] = btn
        self._updating_tabs = False

    def _on_tab_toggled(self, btn, kind_value):
        if self._updating_tabs:
            return
        if not btn.get_active():
            # Enforce "exactly one active": snap the current tab back on.
            if self._kind == kind_value:
                self._updating_tabs = True
                btn.set_active(True)
                self._updating_tabs = False
            return
        if self._kind == kind_value:
            return
        prev = self._kind
        self._kind = kind_value
        prev_btn = self._tab_buttons.get(prev)
        if prev_btn is not None and prev_btn is not btn:
            self._updating_tabs = True
            prev_btn.set_active(False)
            self._updating_tabs = False
        self._rebuild_list()

    def _build_lang_menu(self):
        clear_children(self._lang_list)
        self._lang_rows = {}
        langs = {self._lang_of(name) for name in self._pane._names}
        langs.discard('')

        # Single-language library: the menu is dead UI weight. Hide it.
        if len(langs) <= 1:
            self._lang_button.set_visible(False)
            self._lang = 'All'
            return
        self._lang_button.set_visible(True)
        self._sync_lang_button()

        for v in ['All'] + sorted(langs):
            row = Gtk.ListBoxRow()
            row._lang_value = v
            hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hb.set_margin_start(8)
            hb.set_margin_end(8)
            hb.set_margin_top(4)
            hb.set_margin_bottom(4)
            lbl = Gtk.Label(
                label=_(self._LANG_NAMES.get(v) or v), xalign=0, hexpand=True)
            hb.append(lbl)
            tick = Gtk.Image.new_from_icon_name('scriptura-object-select-symbolic')
            tick.set_visible(v == self._lang)
            hb.append(tick)
            row._tick = tick
            row.set_child(hb)
            self._lang_list.append(row)
            self._lang_rows[v] = row

    def _sync_lang_button(self):
        if self._lang != 'All':
            self._lang_button.add_css_class('accent')
        else:
            self._lang_button.remove_css_class('accent')

    def _on_lang_row_activated(self, _listbox, row):
        prev = self._lang
        self._lang = row._lang_value
        self._lang_popover.popdown()
        if prev != self._lang:
            prev_row = self._lang_rows.get(prev)
            if prev_row is not None:
                prev_row._tick.set_visible(False)
            row._tick.set_visible(True)
            self._sync_lang_button()
            self._rebuild_list()

    def _on_search_changed(self, entry):
        q = entry.get_text().strip().lower()
        if q == self._search:
            return
        self._search = q
        self._rebuild_list()

    def _rebuild_list(self):
        clear_children(self._listbox)

        q = self._search
        pending = updates.pending()
        # Bucket matching modules by kind, preserving the pane's order.
        buckets: dict = {k: [] for k in self._KIND_ORDER}
        for name in self._pane._names:
            k = content.kind(name)
            if self._kind != 'all' and k != self._kind:
                continue
            if self._lang != 'All' and self._lang_of(name) != self._lang:
                continue
            disp = module_labels.display_name(name)
            if q and q not in name.lower() and q not in disp.lower():
                continue
            buckets.setdefault(k, []).append(
                (name, disp, content.feature_card(name)))

        grouped = self._kind == 'all'
        any_match = False
        for k in self._KIND_ORDER:
            items = buckets.get(k) or []
            if not items:
                continue
            any_match = True
            if grouped:
                self._listbox.append(
                    self._make_header(_(self._KIND_HEADERS[k])))
            # Float the marquee packs to the top of their group so they're
            # the first thing seen, not buried after the plain modules.
            ordered = sorted(items, key=lambda it: it[2] is None)
            for name, disp, card in ordered:
                self._listbox.append(
                    self._make_row(name, disp=disp, card=card, pending=pending))

        if not any_match:
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            lbl = Gtk.Label(label=_('No modules match this filter.'), xalign=0.5)
            lbl.add_css_class('dim-label')
            lbl.set_margin_start(12)
            lbl.set_margin_end(12)
            lbl.set_margin_top(20)
            lbl.set_margin_bottom(20)
            row.set_child(lbl)
            self._listbox.append(row)

    def _make_header(self, text):
        row = Gtk.ListBoxRow()
        row.set_selectable(False)
        row.set_activatable(False)
        lbl = Gtk.Label(label=text.upper(), xalign=0)
        lbl.add_css_class('caption')
        lbl.add_css_class('dim-label')
        lbl.add_css_class('module-section-header')
        lbl.set_margin_start(8)
        lbl.set_margin_top(10)
        lbl.set_margin_bottom(2)
        row.set_child(lbl)
        return row

    def _info_button(self, name):
        btn = Gtk.Button(icon_name='scriptura-help-about-symbolic')
        btn.add_css_class('flat')
        btn.add_css_class('circular')
        # Ghosted until the row is hovered/focused (see CSS) so the list
        # isn't a vertical rail of repeated info icons.
        btn.add_css_class('module-info-btn')
        btn.set_tooltip_text(_('Module info'))
        set_accessible_label(btn, _('Module info'))
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect('clicked', lambda _b, _n=name: self._show_info(_n))
        return btn

    def _make_row(self, name, disp=None, card=False, pending=None):
        if card is False:
            card = content.feature_card(name)
        if disp is None:
            disp = module_labels.display_name(name)
        if card:
            return self._make_feature_row(name, card, disp=disp)
        row = Gtk.ListBoxRow()
        row._module_name = name
        hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        hb.set_margin_start(8)
        hb.set_margin_end(4)
        hb.set_margin_top(2)
        hb.set_margin_bottom(2)
        lbl = Gtk.Label(label=disp, xalign=0, hexpand=True)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        if name == self._pane.module:
            lbl.add_css_class('accent')
        has_upd = (updates.key_for_module(name) in pending
                   if pending is not None else updates.has_update(name))
        if has_upd:
            # A line under the name, and the way to it (decided 2026-09-25).
            names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                            hexpand=True)
            names.append(lbl)
            names.append(self._update_link())
            hb.append(names)
        else:
            hb.append(lbl)
        hb.append(self._info_button(name))
        row.set_child(hb)
        return row

    def _update_link(self):
        """'Update available', which opens the Module Manager."""
        link = Gtk.Button(label=_('Update available'))
        link.add_css_class('flat')
        link.add_css_class('module-update-link')
        link.set_halign(Gtk.Align.START)
        link.set_tooltip_text(_('Open the Module Manager to update it'))

        def go(_b):
            self._popover.popdown()
            root = self._pane.get_root()
            if root is not None and hasattr(root, 'open_modules'):
                root.open_modules()
        link.connect('clicked', go)
        return link

    def _make_feature_row(self, name, card, disp=None):
        """Richer row for the marquee packs — leading icon, curated title,
        and a one-line tagline — so they read as features, not list filler."""
        row = Gtk.ListBoxRow()
        row._module_name = name
        hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        hb.set_margin_start(8)
        hb.set_margin_end(4)
        hb.set_margin_top(6)
        hb.set_margin_bottom(6)
        icon = Gtk.Image.new_from_icon_name(card['icon'])
        icon.add_css_class('module-feature-icon')
        icon.set_valign(Gtk.Align.CENTER)
        hb.append(icon)
        text = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        title = Gtk.Label(
            label=disp if disp is not None else module_labels.display_name(name),
            xalign=0)
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.add_css_class('module-feature-title')
        if name == self._pane.module:
            title.add_css_class('accent')
        text.append(title)
        sub = Gtk.Label(label=card['tagline'], xalign=0)
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        sub.add_css_class('caption')
        sub.add_css_class('dim-label')
        text.append(sub)
        hb.append(text)
        hb.append(self._info_button(name))
        row.set_child(hb)
        return row

    def _on_row_activated(self, _listbox, row):
        if not hasattr(row, '_module_name'):
            return
        name = row._module_name
        self._popover.popdown()
        if name != self._pane.module:
            self._pane._apply_module_change(name)

    # ── info page + removal ────────────────────────────────────────────────────

    def _show_info(self, name):
        """The module's own description, laid out as the Module Manager's
        details sheet: publisher, title, byline, then the publisher's prose."""
        self._info_name = name
        self._remove_btn.set_visible(self._can_remove(name))
        clear_children(self._info_body)

        info = content.info(name)
        kind = content.type_key(name)
        if kind == 'ebible':
            source = 'eBible.org'
        elif kind not in ('sword', 'dictionary'):
            source = 'Scriptura'
        elif info.get('collection') == 'Classics':
            source = 'Common Weal Press'
        else:
            source = 'CrossWire'
        self._info_kicker.set_label(source)

        title, author = module_labels.display_name(name), ''
        if source == 'Common Weal Press':
            # The press's Description carries the author; a curated
            # display name may not.
            title, author = split_byline(info.get('description') or title)
        author = author or module_labels.BOOK_AUTHORS.get(name, '')
        meta = [author] if author else []
        lang = content.normalise_language(info.get('language', ''))
        if lang and lang != i18n.current_language():
            import module_manager
            raw = module_manager._LANG_NAMES.get(lang, '')
            meta.append(_(raw) if raw else lang)
        if info.get('version'):
            meta.append(_('Version {version}').format(version=info['version']))
        # A content pack's kind is a count or a word ('87995 quotations');
        # SWORD's is its internal category name and eBible's repeats the
        # kicker, so neither says anything here.
        if kind not in ('sword', 'ebible') and info.get('type') \
                and info['type'].lower() not in title.lower():
            meta.append(info['type'])

        # The description is worth a deck only when it says something the
        # title, byline and About do not.
        deck = info.get('description', '')
        squash = lambda t: _NON_WORD_RE.sub('', t.lower())
        if squash(deck) in squash(title + author + info.get('about', '')):
            deck = ''
        text_source = info.get('textsource', '')
        if text_source.lower().startswith(source.lower()):
            text_source = ''

        family = None
        record = bible_family.node_for_module(name)
        if record is not None:
            inner = Gtk.Box(spacing=6)
            inner.append(Gtk.Label(label=_('About this translation'),
                                   xalign=0, hexpand=True))
            inner.append(Gtk.Image.new_from_icon_name(
                'scriptura-go-next-symbolic'))
            family = Gtk.Button(child=inner)
            family.add_css_class('module-family-link')
            set_accessible_label(family, _('About this translation'))
            family.connect('clicked',
                           lambda _b, _id=record['id']: self._open_card(_id))

        fill(self._info_body, title, ' · '.join(meta),
             [(_('About'), info.get('about', '')),
              (_('Copyright'), info.get('copyright', '')),
              (_('License'), info.get('license', '')),
              (_('Source'), text_source)],
             deck=deck, after_meta=family)
        self._info_scroll.get_vadjustment().set_value(0)

        self._stack.set_visible_child_name('info')

    def _open_card(self, node_id):
        """Close the picker, then open the Card beside the page. On the next
        idle, so the popover has finished closing first."""
        self._popover.popdown()
        root = self._pane.get_root()
        if root is None or not hasattr(root, 'show_family_card'):
            return
        if getattr(self, '_card_idle', 0):
            GLib.source_remove(self._card_idle)

        def open_it():
            self._card_idle = 0
            cur_root = self._pane.get_root()
            if cur_root is not None and hasattr(cur_root, 'show_family_card'):
                cur_root.show_family_card(node_id, self._pane)
            return GLib.SOURCE_REMOVE

        self._card_idle = GLib.idle_add(open_it)

    def _can_remove(self, name):
        """Removable only if it isn't the pane's last module and isn't a
        read-only system SWORD module."""
        if len(self._pane._names) <= 1:
            return False
        return content.can_remove(name)

    def _on_remove_clicked(self, _btn):
        name = self._info_name
        if not name:
            return
        self._popover.popdown()
        self._confirm_remove(name)

    def _confirm_remove(self, name):
        disp = module_labels.display_name(name)
        dialog = Adw.AlertDialog(
            heading=_('Remove {name}?').format(name=disp),
            body=_('This deletes the module from your library. You can '
                   're-download or re-import it later from the Module Manager.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('remove', _('Remove'))
        dialog.set_response_appearance('remove', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect(
            'response',
            lambda _d, resp: resp == 'remove' and self._do_remove(name))
        dialog.present(self._pane)

    def _do_remove(self, name):
        disp = module_labels.display_name(name)
        try:
            content.remove(name)
        except Exception as e:
            if self._pane._on_toast:
                self._pane._on_toast(
                    _("Couldn't remove {name} — {error}").format(
                        name=disp, error=e))
            return
        # Its update goes with it, or the menu's dot would go on offering one.
        self._info_name = None
        self._lang_cache.pop(name, None)
        updates.set_pending(updates.pending() - {updates.key_for_module(name)})
        if self._pane._on_toast:
            self._pane._on_toast(_('Removed {name}').format(name=disp))
        # Refresh both panes (and fall back if a pane showed this module).
        if self._pane._on_modules_changed:
            self._pane._on_modules_changed()
        else:
            self._pane.refresh_modules()
