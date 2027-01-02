"""Module Manager — install, update, and remove content from every source.

Tabs are the user's content kinds (Bibles / Commentaries / Study Tools /
Books & More), not the app's supply chains: each tab merges every source
that can feed it (CrossWire SWORD catalogue, eBible.org, the curated
packs, the open databases) and badges each row with where it comes from.
Browse lists default to the UI language so the eBible catalogue's ~1,500
languages don't drown the list; the filter is a visible, removable chip,
and a search query widens back to every language so the default can
never dead-end a search.
"""
import logging
import math
from collections import defaultdict
from datetime import datetime
from functools import partial
from typing import Any
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, GLib, Gio, Gdk, Pango
from a11y import announce, set_accessible_label
from gtk_utils import clear_children, file_dialog_failed, text_scale
import module_labels
import module_store
import sword_bridge
import open_data
import ebible_bridge
import catena_bridge
import imagery_bridge
import archaeology_bridge
import bible_family
import interlinear_data
import hebrew_lexicon
import lexicon_data
import content
import downloads
import fetch_errors
import updates
from module_details import ModuleDetails, split_byline
from family_card import (FamilyCard, paint_track, place_sentences,
                         redraw_on_contrast)
from i18n import _, C_, ngettext, N_, alphabetical

_log = logging.getLogger('scriptura.modules')


# ── A big download that ends out of sight ────────────────────────────────────
#
# The GNOME HIG names this case as what a desktop notification is for: a
# long download that finishes, or fails, while the reader is elsewhere. Not
# for small ones, which end before anyone has looked away.

_BIG = 25 * 1024 * 1024
_windows: list = []       # the Module Manager windows open now


def _notify(job):
    if job.state not in (downloads.DONE, downloads.FAILED) \
            or job.total < _BIG or any(w.is_active() for w in _windows):
        return
    app = Gio.Application.get_default()
    if app is None:
        return
    if job.state == downloads.DONE:
        note = Gio.Notification.new(job.done_text or job.title)
    else:
        note = Gio.Notification.new(
            _('{name} couldn’t be downloaded').format(name=job.title))
        note.set_body(fetch_errors.describe(job.error))
    app.send_notification(f'download-{job.key}', note)


downloads.listen(_notify)


def _lane_of(key):
    """The download lane for a row key: which host its bytes come from."""
    kind = key.split(':', 1)[0]
    return {'sword': downloads.CROSSWIRE,
            'ebible': downloads.EBIBLE}.get(kind, downloads.PACKS)


def _mb(n):
    """Bytes as megabytes for a progress line: a decimal under ten, where a
    whole number would read 0 for most of a small download. Rounded, not cut:
    cut, the catena's 32.997 MB read "32" under a row that says ~33 MB."""
    mb = n / (1024 * 1024)
    return f'{mb:.1f}' if mb < 10 else str(round(mb))


class _Ring(Gtk.DrawingArea):
    """A download's progress as a ring around its Cancel (decided
    2026-09-26): filled clockwise from the top as the bytes arrive; a short
    arc going round when the amount is unknown, which says "working" where a
    sliding bar read as "20% done"; a faint dotted ring while queued. It
    takes no room from the row's own words, as a bar beside them did."""

    SIZE = 30

    def __init__(self):
        super().__init__(accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.set_content_width(self.SIZE)
        self.set_content_height(self.SIZE)
        self.set_can_target(False)
        self.state = downloads.QUEUED
        self.fraction = None
        self._angle = 0.0
        self._tick = None
        self.set_draw_func(self._draw)
        self.connect('map', lambda _w: self._sync_tick())
        self.connect('unmap', lambda _w: self._stop_tick())

    def _stop_tick(self):
        if self._tick is not None:
            self.remove_tick_callback(self._tick)
            self._tick = None

    def _sync_tick(self):
        # GNOME's reduced motion stops the arc; it stays where it is.
        settings = Gtk.Settings.get_default()
        moving = bool(settings and settings.get_property('gtk-enable-animations'))
        spin = (self.get_mapped() and self.state == downloads.RUNNING
                and self.fraction is None and moving)
        if spin and self._tick is None:
            self._tick = self.add_tick_callback(self._on_tick)
        elif not spin:
            self._stop_tick()

    def show(self, state, fraction):
        self.state, self.fraction = state, fraction
        self._sync_tick()
        self.queue_draw()

    def _on_tick(self, _widget, clock):
        self._angle = clock.get_frame_time() / 1e6 * 2 * math.pi * 0.8
        self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _draw(self, _area, cr, w, h):
        ink = self.get_color()
        style = Adw.StyleManager.get_default()
        cx, cy, r = w / 2, h / 2, min(w, h) / 2 - 1.5
        cr.set_line_width(2.0)
        cr.set_source_rgba(ink.red, ink.green, ink.blue,
                           0.4 if style.get_high_contrast() else 0.16)
        if self.state == downloads.QUEUED:
            cr.set_dash([1.5, 3.0])
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        cr.set_dash([])
        if self.state != downloads.RUNNING:
            return
        accent = style.get_accent_color_rgba()
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 1.0)
        cr.set_line_cap(1)          # round
        top = -math.pi / 2
        if self.fraction is None:
            start = top + self._angle
            cr.arc(cx, cy, r, start, start + math.pi / 2)
        else:
            cr.arc(cx, cy, r, top,
                   top + 2 * math.pi * max(0.02, min(1.0, self.fraction)))
        cr.stroke()



#: Every word a download's row can show beside its ring, for the width of
#: the column they share: fixed, so the words line up down the list and never
#: shrink under a row (a shrinking label left a stray pixel on a GPU screen).
_JOB_WORDS = (N_('Queued'), N_('Removing…'), N_('Starting…'),
              N_('Downloading…'), N_('Reading the text…'), N_('Saving…'))


_LANG_NAMES = {
    'en': N_('English'), 'de': N_('German'), 'fr': N_('French'), 'es': N_('Spanish'),
    'it': N_('Italian'), 'pt': N_('Portuguese'), 'nl': N_('Dutch'), 'ru': N_('Russian'),
    'el': N_('Greek'), 'he': N_('Hebrew'), 'la': N_('Latin'), 'ar': N_('Arabic'),
    'zh': N_('Chinese'), 'ja': N_('Japanese'), 'ko': N_('Korean'), 'sv': N_('Swedish'),
    'fi': N_('Finnish'), 'da': N_('Danish'), 'no': N_('Norwegian'), 'pl': N_('Polish'),
    'cs': N_('Czech'), 'sk': N_('Slovak'), 'hu': N_('Hungarian'), 'ro': N_('Romanian'),
    'uk': N_('Ukrainian'), 'bg': N_('Bulgarian'), 'hr': N_('Croatian'), 'sr': N_('Serbian'),
    'af': N_('Afrikaans'), 'fa': N_('Persian'), 'tr': N_('Turkish'), 'vi': N_('Vietnamese'),
    'id': N_('Indonesian'), 'sw': N_('Swahili'), 'tl': N_('Tagalog'),
    # The rest of what the SWORD catalogue offers. `mlf` and `kpl` are named
    # for the modules that carry them, a Malayalam Bible and a Kapingamarangi
    # New Testament, and not for what ISO 639 gives those two codes to.
    'az': N_('Azerbaijani'), 'azb': N_('South Azerbaijani'),
    'be': N_('Belarusian'), 'bea': N_('Beaver'), 'br': N_('Breton'),
    'ceb': N_('Cebuano'), 'chr': N_('Cherokee'), 'cop': N_('Coptic'),
    'cop-sa': N_('Sahidic Coptic'), 'cu': N_('Church Slavonic'),
    'cy': N_('Welsh'), 'enm': N_('Middle English'), 'eo': N_('Esperanto'),
    'et': N_('Estonian'), 'eu': N_('Basque'), 'ga': N_('Irish'),
    'gd': N_('Scottish Gaelic'), 'gez': N_("Ge'ez"), 'got': N_('Gothic'),
    'grc': N_('Ancient Greek'), 'gv': N_('Manx'), 'hbo': N_('Ancient Hebrew'),
    'hi': N_('Hindi'), 'ht': N_('Haitian Creole'), 'hy': N_('Armenian'),
    'kek': N_("Q'eqchi'"), 'kk': N_('Kazakh'), 'km': N_('Khmer'),
    'kpl': N_('Kapingamarangi'), 'ksw': N_("S'gaw Karen"), 'ktu': N_('Kituba'),
    'ln': N_('Lingala'), 'lt': N_('Lithuanian'), 'lv': N_('Latvian'),
    'lzh': N_('Classical Chinese'), 'mg': N_('Malagasy'), 'mi': N_('Maori'),
    'mlf': N_('Malayalam'), 'mn': N_('Mongolian'), 'my': N_('Burmese'),
    'nb': N_('Norwegian Bokmål'), 'nd': N_('North Ndebele'),
    'nn': N_('Norwegian Nynorsk'), 'pon': N_('Pohnpeian'),
    'pot': N_('Potawatomi'), 'ppk': N_('Uma'), 'prs': N_('Dari'),
    'rmq': N_('Caló'), 'sl': N_('Slovenian'), 'sml': N_('Central Sama'),
    'sn': N_('Shona'), 'so': N_('Somali'), 'sq': N_('Albanian'),
    'syr': N_('Syriac'), 'th': N_('Thai'), 'tlh': N_('Klingon'),
    'tpi': N_('Tok Pisin'), 'tsg': N_('Tausug'), 'ug': N_('Uyghur'),
    'ur': N_('Urdu'), 'vls': N_('West Flemish'),
    'zh-hans': N_('Simplified Chinese'), 'zh-hant': N_('Traditional Chinese'),
    'zxx': N_('No language'), 'und': N_('Unknown language'),
}

def _norm_lang(code):
    """The canonical two-letter language code. Lives in `content` now — the
    reading pane needs the same answer to order the dictionary tabs, and two
    copies of the table is how the two surfaces would drift apart."""
    return content.normalise_language(code)


def _lang_label(code, others=None):
    """'Welsh (cy)'. `others` names, by code, languages outside our table."""
    raw = _LANG_NAMES.get(code.lower(), '')
    # Guard the empty case: _('') returns the .po metadata header, not ''.
    name = _(raw) if raw else (others or {}).get(code, '')
    return f'{name} ({code})' if name else code


def _eb_lang_display(lang_code, lang_name):
    """eBible language for a row subtitle, rendered like the CrossWire
    rows ('Latin (la)') when the code normalizes to a known language;
    the catalogue's self-name ('Latine') otherwise."""
    norm = _norm_lang(lang_code)
    if norm in _LANG_NAMES:
        return _lang_label(norm)
    return lang_name or _lang_label(lang_code)


def _ui_lang():
    """The language the app is actually running in — the default browse-list
    language filter, and the test for whether a module needs its language
    said out loud.

    Asked of gettext, not of the environment. This read `LC_ALL`/`LANG`, and
    the in-app picker sets `LANGUAGE`: a reader who chose Русский on the
    welcome screen of an English desktop got the whole interface in Russian
    and a Module Manager filtered to «Английский (en)» — the catalogue of
    the one language they had just said they did not want. `LANGUAGE` is
    what gettext resolves the catalogue from, so asking which catalogue
    answered gives the same result for a desktop-chosen language and an
    app-chosen one.
    """
    import i18n
    return i18n.current_language()


# ── Tabs: the user's content kinds, each fed by every capable source ────────
#
# 'sword_types' claims catalogue/installed SWORD categories; 'catch_all'
# sweeps any category no tab claims (odd third-party confs) into Books &
# More rather than losing it. 'lang_default' pre-selects the UI language
# in the browse filter — deliberately NOT on Study Tools, where the
# content (Greek/Hebrew lexicons, morphology) is inherently cross-language.
_TABS: tuple[dict[str, Any], ...] = (
    {'id': 'bibles', 'title': N_('Bibles'),
     'sword_types': ('Biblical Texts',), 'ebible': True,
     'lang_default': True, 'catch_all': False},
    {'id': 'commentaries', 'title': N_('Commentaries'),
     'sword_types': ('Commentaries',), 'ebible': False,
     'lang_default': True, 'catch_all': False},
    {'id': 'study', 'title': N_('Study Tools'),
     'sword_types': ('Lexicons / Dictionaries', 'Glossaries'),
     'ebible': False, 'lang_default': False, 'catch_all': False},
    {'id': 'books', 'title': N_('Books & More'),
     'sword_types': ('Generic Books', 'Daily Devotional'), 'ebible': False,
     'lang_default': True, 'catch_all': True},
)

#: CrossWire's own heading over a few modules, some of them published by
#: groups outside the historic church. They are not offered while browsing: a
#: reader who searches one by name finds it, under that heading.
_SET_APART = 'Cults / Unorthodox / Questionable Material'


def _set_apart_note(mod):
    """What a row says of such a module, or ''."""
    return (_('CrossWire lists this under “{heading}”').format(
        heading=_SET_APART) if mod.get('type') == _SET_APART else '')


_CLAIMED_TYPES = {t for tab in _TABS for t in tab['sword_types']}


def _tab_of_type(sword_type):
    for tab in _TABS:
        if sword_type in tab['sword_types']:
            return tab['id']
    return 'books'  # the catch-all


# The eBible catalogue has ~1,500+ translations (CrossWire ~400) and
# PreferencesGroup rows aren't virtualised, so rendering a whole result set
# is laggy — and idle-batched appends are not an option here: the repeated
# relayout under an open filter popover breaks its outside-click grab. So
# every browse list materialises only the first slice of any result set,
# synchronously, with a Load-more footer row appending the next slice on
# demand.
_RENDER_CAP = 150


#: The imagery pack's download, as its row states it (~693 MB).
_IMAGERY_BYTES = 693 * 1024 * 1024


def _action_rows_in(widget):
    """Every Adw.ActionRow under `widget`, in order."""
    rows: list[Gtk.Widget] = []
    child = widget.get_first_child()
    while child is not None:
        rows += ([child] if isinstance(child, Adw.ActionRow)
                 else _action_rows_in(child))
        child = child.get_next_sibling()
    return rows


def _size_bytes(raw):
    """SWORD InstallSize (bytes, as a string) → int, or 0."""
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return 0


def _fmt_size(raw):
    """SWORD InstallSize (bytes, as a string) → '2.3 MB'."""
    try:
        n = float(raw)
    except (TypeError, ValueError):
        return ''
    if n <= 0:
        return ''
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            if unit == 'bytes':
                return f'{int(n)} bytes'
            return f"{f'{n:.1f}'.removesuffix('.0')} {unit}"
        n /= 1024
    return ''


def _friendly_name(mod):
    """The title for a CrossWire row: our curated name where there is one,
    the module's own Description otherwise.

    A SWORD `Description` is written by whoever packaged the module, and
    not for a list of titles. RusSynodal calls itself «Синодального
    Перевода Библии» — a genitive fragment, correct only as the tail of a
    sentence — and KJVA's runs to a hundred characters. The curated tables
    in sword_bridge exist for exactly this, including the native-language
    names a Russian or Spanish reader should see.

    Most of the catalogue is uncurated, though, and there `display_name`
    returns the bare module key. The Description is the only readable
    thing such a row has, so it stays the fallback.
    """
    key = mod['name']
    curated = module_labels.display_name(key)
    if curated != key:
        return curated
    return mod.get('description') or key


def _is_classic(mod):
    """A Common Weal Press book, offered in the Classics group."""
    return mod.get('collection') == 'Classics'


def _short_license(text):
    """A DistributionLicense in a word or two, in the app's language: the
    details give its full terms."""
    text = (text or '').strip()
    low = text.lower()
    if low.startswith('public domain'):
        return _('Public domain')
    if low.startswith('copyrighted'):
        return _('Copyrighted')
    if low.startswith('creative commons: '):
        name = text.split(': ', 1)[1].upper()
        return name if name.startswith('CC') else f'CC {name}'
    return text if len(text) <= 28 else text[:27].rstrip() + '…'


def _ago(dt):
    """Humanise a catalogue timestamp as 'updated 3 days ago'."""
    if dt is None:
        return ''
    secs = (datetime.now() - dt).total_seconds()
    if secs < 3600:
        return _('updated less than an hour ago')
    if secs < 86400:
        h = int(secs // 3600)
        return ngettext('updated {h} hour ago', 'updated {h} hours ago', h).format(h=h)
    days = int(secs // 86400)
    if days < 30:
        return ngettext('updated {d} day ago', 'updated {d} days ago', days).format(d=days)
    months = days // 30
    return ngettext('updated {m} month ago', 'updated {m} months ago', months).format(m=months)


#: The Bible Family Tree's track on a Module Manager row, in px, and in a
#: window narrower than _FAMILY_NARROW_SP, where 140px left the name 130.
_FAMILY_TRACK_W = 140
_FAMILY_TRACK_NARROW = 80
_FAMILY_NARROW_SP = 560
# Below this width the Card and module details take the whole window.
_SHEET_FULL_SP = 560


def _first_descendant(widget, kind, test=lambda _w: True):
    """The first widget under `widget`, depth first, that is a `kind` and
    passes `test`, or None."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, kind) and test(child):
            return child
        found = _first_descendant(child, kind, test)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def _hide_track(row):
    """Hide a row's track while the row shows a download: the progress is
    wider than the button it replaces, and the track, aligned to the button,
    was pushed left of every other row's."""
    track = getattr(row, '_family_track', None)
    if track is None:
        track = _first_descendant(
            row, Gtk.Button, lambda w: w.get_name() == 'module-family-track')
    if track is not None:
        track.set_visible(False)


def _descendants(widget, test):
    """Every widget under `widget`, depth first, that passes `test`."""
    out = []
    child = widget.get_first_child()
    while child is not None:
        if test(child):
            out.append(child)
        out += _descendants(child, test)
        child = child.get_next_sibling()
    return out


class ModuleManagerWindow(Adw.Window):
    def __init__(self, on_modules_changed=None, on_show_in_family=None,
                 on_see_line=None, **kwargs):
        """`on_show_in_family(node_id)` and `on_see_line()` reach the Bible
        Family Tree in the main window; without them (the welcome window has
        none) the Card and the Bibles tab offer no way there."""
        super().__init__(**kwargs)
        self.set_title(_('Module Manager'))
        # Wider with Large Text, or the four tabs lose their ends.
        self.set_default_size(round(640 * text_scale(self)), 720)
        self._on_modules_changed = on_modules_changed
        self._on_show_in_family = on_show_in_family
        self._on_see_line = on_see_line
        self._track_w = _FAMILY_TRACK_W
        self._all_modules = []
        self._has_catalog = False
        self._eb_catalog = []
        self._eb_by_id = {}
        self._updates = []
        self._eb_stale = {}
        self._pack_updates = []
        self._updating_filters = False
        self._pulse_source = None
        self._closed = False
        self._flash_source = None
        self._tabs = {}
        self._metered_asked = False     # while Update All starts its rows
        self._job_widgets = {}      # job key -> [(label, ring)] on its rows
        self._action_rows = {}      # row key -> [(row, its buttons)]
        self._track_buttons = []    # live family-track buttons across tabs
        self._index_sig = None      # (id(_all_modules), id(_eb_catalog))
        self._sword_by_tab = {}     # (tab_id, installed) -> precomputed tuples
        self._eb_downloadable = []  # precomputed downloadable eBible tuples
        self._eb_lang_names = {}    # language code -> eBible's English name
        self._eb_installed_ids = set()
        self._catalog_ts = None
        self._check_job: Any = None  # the check this window started itself
        self._populate_soon = None  # (source id, languages) of a rebuild due
        self._finished = []         # what ended in this burst, to be said
        self._finished_soon = None
        self.add_css_class('module-manager')
        self._build_ui()
        self.connect('close-request', self._on_close_request)
        self._populate()
        # The queue outlives this window: a download started from an earlier
        # one shows on its row here, and ends here.
        _windows.append(self)
        downloads.listen(self._on_job)
        self._sync_bar()
        self._check_for_updates()

    def _queue_populate(self, languages):
        """Rebuild once, a moment after the last of a burst of jobs ends.
        Each rebuild costs 150-200 ms, and Update All ends many jobs at
        nearly the same time: rebuilt once per job, back to back, sixteen of
        them froze the window for 3.2 s."""
        if self._populate_soon is not None:
            source, earlier = self._populate_soon
            GLib.source_remove(source)
            languages = languages or earlier

        def go():
            self._populate_soon = None
            if not self._closed:
                self._populate(languages=languages)
            return GLib.SOURCE_REMOVE
        self._populate_soon = (GLib.timeout_add(120, go), languages)

    def _queue_finished(self, text):
        """Say what finished, once a burst is over: one job, in its own
        words; many, how many. Update All ended 59 jobs in a few seconds,
        and a screen reader was made to read all 59."""
        self._finished.append(text)
        if self._finished_soon is not None:
            GLib.source_remove(self._finished_soon)

        def say():
            self._finished_soon = None
            texts, self._finished = self._finished, []
            if self._closed or not texts:
                return GLib.SOURCE_REMOVE
            if len(texts) == 1:
                announce(self, texts[0])
            else:
                words = ngettext('{n} download finished',
                                 '{n} downloads finished',
                                 len(texts)).format(n=len(texts))
                announce(self, words)
                self._flash(words)
            return GLib.SOURCE_REMOVE
        self._finished_soon = GLib.timeout_add(300, say)

    def _check_for_updates(self):
        """Download the lists again when they are missing or more than a
        week old, so updates are found without a Refresh (decided
        2026-09-25). Only here, where the reader chose to go, and never
        without a network or on a metered one."""
        with_ebible = bool(ebible_bridge.installed_ids())
        if not (updates.check_due(with_ebible) and updates.may_check()):
            return

        def work(job):
            module_store.refresh_source()
            if with_ebible:
                ebible_bridge.download_catalog_sync()

        # The Refresh button's key: a check and a Refresh never run twice.
        self._check_job = self._submit(
            'sword:refresh', _('Checking for updates…'), work,
            row=False, changes=False)

    # ── Window chrome ─────────────────────────────────────────────────────────

    def _build_ui(self):
        toolbar_view = Adw.ToolbarView()
        # The Bible Family Tree's Card, from a Bible row's "About": over the
        # window from the right, as it comes over the page in the main one.
        self._card = FamilyCard(
            on_close=self._hide_card, on_open=lambda _m: None,
            on_install=self._card_install, on_compare=lambda: None,
            on_show_in_family=self._card_show_in_family)
        self._card_split = Adw.OverlaySplitView()
        self._card_split.add_css_class('search-split')
        self._card_split.set_collapsed(True)
        self._card_split.set_show_sidebar(False)
        self._card_split.set_sidebar_position(Gtk.PackType.END)
        self._card_split.set_min_sidebar_width(420)
        self._card_split.set_max_sidebar_width(460)
        # A module row's own description shares the Card's sheet.
        self._details = ModuleDetails(on_close=self._hide_card)
        self._sheet = Gtk.Stack()
        self._sheet.add_named(self._card, 'card')
        self._sheet.add_named(self._details, 'details')
        self._card_split.set_sidebar(self._sheet)
        # Dim the list under the sheet; a click on it closes the sheet.
        scrim = Gtk.Box(visible=False)
        scrim.add_css_class('sheet-scrim')
        click = Gtk.GestureClick()
        click.connect('released', lambda *_a: self._hide_card())
        scrim.add_controller(click)
        content = Gtk.Overlay(child=toolbar_view)
        content.add_overlay(scrim)
        self._card_split.connect(
            'notify::show-sidebar',
            lambda split, _p: scrim.set_visible(split.get_show_sidebar()))
        self._card_split.set_content(content)
        self.set_content(self._card_split)
        # Esc closes the Card before the window: in the capture phase, ahead
        # of the window's own Esc.
        esc = Gtk.EventControllerKey()
        esc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        esc.connect('key-pressed', self._on_card_escape)
        self.add_controller(esc)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {_FAMILY_NARROW_SP}sp'))
        narrow.connect('apply', lambda _b: self._set_track_width(
            _FAMILY_TRACK_NARROW))
        narrow.connect('unapply', lambda _b: self._set_track_width(
            _FAMILY_TRACK_W))
        self.add_breakpoint(narrow)
        # A narrow window gives the side sheet all of it: a sheet over most
        # of the list read as a list cut off by mistake.
        sheet_full = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            f'max-width: {_SHEET_FULL_SP}sp'))
        sheet_full.add_setter(self._card_split, 'sidebar-width-fraction', 1.0)
        sheet_full.add_setter(self._card_split, 'max-sidebar-width', 10000.0)
        self.add_breakpoint(sheet_full)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        self._import_btn = Gtk.Button(icon_name='scriptura-document-open-symbolic')
        self._import_btn.set_tooltip_text(_('Import module from file'))
        set_accessible_label(self._import_btn, _('Import module from file'))
        self._import_btn.connect('clicked', self._on_import_clicked)
        header.pack_start(self._import_btn)

        # Drag a .zip anywhere onto the window to open the same import sheet.
        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect('drop', self._on_file_dropped)
        self.add_controller(drop)

        self._progress = Gtk.ProgressBar()
        self._progress.set_show_text(True)
        self._progress.set_visible(False)
        toolbar_view.add_top_bar(self._progress)

        # Window-level status strip: transient errors + a Retry for the
        # failed operation (raw exception text alone left no way forward).
        self._status = Gtk.Label(label='', wrap=True, xalign=0, hexpand=True)
        self._status.add_css_class('dim-label')
        self._retry_btn = Gtk.Button(label=_('Retry'))
        self._retry_btn.add_css_class('flat')
        self._retry_btn.set_valign(Gtk.Align.CENTER)
        self._retry_cb = None
        self._retry_btn.connect('clicked', self._on_retry)
        self._status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                                   spacing=8)
        self._status_bar.set_margin_start(12)
        self._status_bar.set_margin_end(12)
        self._status_bar.set_margin_top(4)
        self._status_bar.set_margin_bottom(4)
        self._status_bar.append(self._status)
        self._status_bar.append(self._retry_btn)
        self._status_bar.set_visible(False)
        toolbar_view.add_top_bar(self._status_bar)

        self._stack = Adw.ViewStack()
        # Label-only tabs: Adw.ViewSwitcher renders an empty icon slot for
        # icon-less pages, so the inline switcher's LABELS mode is the
        # supported way to drop icons (four titled tabs with icons truncate
        # at this width, and the icons added nothing the words don't).
        switcher = Adw.InlineViewSwitcher()
        switcher.set_stack(self._stack)
        switcher.set_display_mode(Adw.InlineViewSwitcherDisplayMode.LABELS)
        header.set_title_widget(switcher)

        for spec in _TABS:
            self._build_tab(spec)
        toolbar_view.set_content(self._stack)
        self._stack.connect(
            'notify::visible-child-name',
            lambda stack, _p: self._refresh_if_stale(
                stack.get_visible_child_name()))

    def search_bibles(self, query):
        """Open on the Bibles tab with `query` in its search — the Card's
        Install. A search reaches every language, so the reader's language
        filter cannot hide the Bible they asked for."""
        self._stack.set_visible_child_name('bibles')
        self._tabs['bibles']['search'].set_text(query)

    def show_interlinears(self):
        """Open on the Bibles tab, which pins the two interlinears on top."""
        self.search_bibles('')

    # ── One tab = one content kind ────────────────────────────────────────────

    def _build_tab(self, spec):
        t = {'spec': spec, 'filtered': [], 'shown': 0, 'browse_rows': [],
             'lang_codes': [''], 'lang_sel': '', 'lang_list_dirty': True,
             'lang_query': '', 'lang_checked_row': None, 'scroll_idle': 0,
             'installed_query': None}
        self._tabs[spec['id']] = t

        # Search + the language chip live on one row above the lists.
        t['search'] = Gtk.SearchEntry()
        t['search'].set_placeholder_text(_('Search installed and catalogue…'))
        t['search'].set_hexpand(True)
        t['search'].connect('search-changed',
                            lambda _e, tid=spec['id']: self._refresh_tab(tid))

        # Language filter: an inline single-select ListBox in a popover, NOT
        # a Gtk.DropDown — a DropDown opens its OWN nested autohide popover,
        # and opening that inside this popover steals the parent's
        # outside-click grab and never returns it (stuck popover). A ListBox
        # selects in place, no child popup. Fixed height so the popover
        # never resizes after it maps (a post-map resize snaps an autohide
        # popover shut).
        t['lang_list'] = Gtk.ListBox()
        t['lang_list'].set_selection_mode(Gtk.SelectionMode.SINGLE)
        t['lang_list'].add_css_class('module-filter-list')
        t['lang_list'].connect(
            'row-selected',
            lambda _l, _r, tid=spec['id']: self._on_lang_selected(tid))

        # Type-to-filter: the Bibles union spans eBible's thousand-plus
        # languages, mostly bare ISO codes — scrolling that is hopeless,
        # three typed letters are not.
        t['lang_search'] = Gtk.SearchEntry()
        t['lang_search'].set_placeholder_text(_('Filter languages…'))
        t['lang_search'].connect(
            'search-changed',
            lambda e, tid=spec['id']: self._on_lang_search_changed(tid, e))
        t['lang_list'].set_filter_func(
            lambda row, tid=spec['id']: self._lang_row_visible(tid, row))

        # The popover's own content padding is stripped (.module-filter-pop)
        # so the list can bleed to the right edge — the overlay scrollbar
        # then rides the card's edge instead of crossing the option text.
        filt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        filt_box.set_margin_top(12)
        filt_box.set_margin_bottom(12)
        filt_box.set_margin_start(12)
        t['lang_search'].set_margin_end(12)
        filt_box.set_size_request(210, -1)
        t['lang_scroll'] = Gtk.ScrolledWindow()
        t['lang_scroll'].set_policy(Gtk.PolicyType.NEVER,
                                    Gtk.PolicyType.AUTOMATIC)
        t['lang_scroll'].set_min_content_height(220)
        t['lang_scroll'].set_max_content_height(220)
        t['lang_scroll'].add_css_class('module-filter-scroll')
        t['lang_scroll'].set_child(t['lang_list'])
        filt_box.append(t['lang_search'])
        filt_box.append(t['lang_scroll'])

        popover = Gtk.Popover()
        popover.add_css_class('module-filter-pop')
        popover.set_child(filt_box)
        popover.connect(
            'show', lambda _p, tid=spec['id']: self._on_filter_open(tid))
        # The chip: shows the active language, opens the filter popover.
        # Its ✕ companion (visible only while a language is active) drops
        # back to All — the filter must be visibly removable, or the
        # default reads as "the catalogue is English-only".
        # The chip and its ✕ share one capsule (`.module-lang-chip`, see
        # style.css) so the pair reads as a single removable filter chip.
        t['chip'] = Gtk.MenuButton()
        t['chip'].add_css_class('flat')
        t['chip'].set_popover(popover)
        t['chip'].set_create_popup_func(
            lambda _b, tid=spec['id']: self._ensure_lang_list(tid))
        set_accessible_label(t['chip'], _('Filter by language'))
        t['chip_clear'] = Gtk.Button(icon_name='scriptura-window-close-symbolic')
        t['chip_clear'].add_css_class('flat')
        t['chip_clear'].set_tooltip_text(_('Show all languages'))
        set_accessible_label(t['chip_clear'], _('Show all languages'))
        t['chip_clear'].connect(
            'clicked', lambda _b, tid=spec['id']: self._set_lang(tid, ''))
        # FILL, not CENTER: the capsule stretches to the search entry's
        # height, so the row reads as two equal-weight controls.
        t['chip_clear'].add_css_class('chip-clear')
        t['chip_box'] = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        t['chip_box'].add_css_class('module-chip')
        t['chip_box'].set_valign(Gtk.Align.FILL)
        t['chip_box'].append(t['chip'])
        t['chip_box'].append(t['chip_clear'])

        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        search_row.append(t['search'])
        if spec['id'] == 'bibles':
            # Strong's as its own toggle chip — a useful refinement was
            # buried as a checkbox at the popover's foot; as a chip it is
            # discoverable and speaks the same capsule grammar.
            t['strongs'] = Gtk.ToggleButton(label=_("Strong's"))
            t['strongs'].add_css_class('flat')
            t['strongs'].set_tooltip_text(_("Only modules with Strong's numbers"))
            set_accessible_label(t['strongs'], _("Only modules with Strong's numbers"))
            strongs_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            strongs_box.add_css_class('module-chip')
            strongs_box.set_valign(Gtk.Align.FILL)
            strongs_box.append(t['strongs'])

            def _on_strongs(btn, tid=spec['id'], box=strongs_box):
                if btn.get_active():
                    box.add_css_class('active')
                else:
                    box.remove_css_class('active')
                self._refresh_tab(tid)
            t['strongs'].connect('toggled', _on_strongs)
            search_row.append(strongs_box)
        search_row.append(t['chip_box'])

        # Updates first, or the shelves hide them; then the curated packs,
        # before anything installed/browsable.
        t['curated'] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        t['installed_box'] = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=18)
        t['updates_group'] = Adw.PreferencesGroup()
        t['updates_group'].set_visible(False)

        t['refresh'] = Gtk.Button(icon_name='scriptura-view-refresh-symbolic')
        t['refresh'].add_css_class('flat')
        t['refresh'].set_valign(Gtk.Align.CENTER)
        t['refresh'].set_tooltip_text(_('Refresh the catalogue'))
        set_accessible_label(t['refresh'], _('Refresh the catalogue'))
        t['refresh'].connect(
            'clicked', lambda _b, tid=spec['id']: self._on_refresh(tid))

        t['browse_group'] = Adw.PreferencesGroup()
        t['browse_group'].set_title(_('Browse catalogue'))
        if spec['id'] == 'bibles' and self._on_see_line is not None:
            # The Bible Family Tree's Line, showing what can be installed.
            see = Gtk.Button(label=_('See all on the Line'))
            see.add_css_class('flat')
            see.set_valign(Gtk.Align.CENTER)
            see.connect('clicked', lambda _b: self._on_see_line())
            suffix = Gtk.Box(spacing=4)
            suffix.append(see)
            suffix.append(t['refresh'])
            t['browse_group'].set_header_suffix(suffix)
        else:
            t['browse_group'].set_header_suffix(t['refresh'])

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for m in ('start', 'end'):
            getattr(box, f'set_margin_{m}')(12)
        box.set_margin_top(18)
        box.set_margin_bottom(18)
        box.append(search_row)
        box.append(t['updates_group'])
        box.append(t['curated'])
        box.append(t['installed_box'])
        box.append(t['browse_group'])

        clamp = Adw.Clamp(child=box, maximum_size=720)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(clamp)
        # Label-only switcher tabs: four titled tabs with icons truncate
        # at the default width, and the icons add nothing the words don't.
        t['page'] = self._stack.add_titled(scroll, spec['id'],
                                           _(spec['title']))

    # ── Data gathering ────────────────────────────────────────────────────────

    def _populate(self, languages=True):
        """Read the catalogues and installed modules again and rebuild every
        tab. `languages` False keeps each tab's language list: it comes from
        the catalogue alone, and rebuilding four lists of about 1,300
        languages was more than half of the 0.6s this took after a
        download."""
        try:
            self._all_modules = module_store.list_available_modules()
            self._has_catalog = True
        except Exception as e:
            _log.info('no module catalogue cached yet: %s', e)
            self._has_catalog = False
            # Degraded state: classify what's installed from its local conf
            # so each module still lands on its right tab.
            self._all_modules = []
        # A cached catalogue can predate the installed classics, and imported
        # modules may never appear in it. Their local conf is still available.
        catalogued = {m['name'] for m in self._all_modules}
        for name in sword_bridge.module_names():
            if name not in catalogued:
                info = module_store.installed_module_metadata(name)
                if info is not None:
                    self._all_modules.append(info)
        self._eb_catalog = ebible_bridge.catalog_entries() or []
        self._eb_by_id = {e.get('translationId', '').strip(): e
                          for e in self._eb_catalog}
        self._eb_installed_ids = set(ebible_bridge.installed_ids())
        self._catalog_ts = module_store.catalog_timestamp()
        self._rebuild_index()
        self._updates = module_store.available_updates() if self._has_catalog else []
        self._eb_stale = self._eb_stale_reasons()
        # What the menu's dot and the module picker read.
        packs = self._pack_updates = updates.pack_keys()
        updates.set_pending(
            ['sword:' + m['name'] for m, _old in self._updates]
            + ['ebible:' + tid for tid in self._eb_stale] + packs)
        # And each tab's count, so "5 updates" on the menu can be found
        # here: the fifth was the imagery pack, under Books & More.
        for tab_id, t in self._tabs.items():
            n = sum(_tab_of_type(m['type']) == tab_id
                    for m, _old in self._updates)
            if t['spec']['ebible']:
                n += len(self._eb_stale)
            if tab_id == 'books':       # the curated packs' own tab
                n += len(packs)
            t['page'].set_badge_number(n)
        self._job_widgets = {}
        self._action_rows = {}
        self._track_buttons = []
        # Only the tab on screen is rebuilt now; the others when they are
        # shown. All four at once took most of the time after a download.
        for t in self._tabs.values():
            t['stale'] = ('languages' if languages
                          or t.get('stale') == 'languages' else 'rows')
        self._refresh_if_stale(self._stack.get_visible_child_name())

    def _rebuild_index(self):
        """Precompute per-tab SWORD buckets and downloadable eBible rows once
        per catalogue load so typing in Search or switching filters does no
        redundant string normalization or full-catalogue rescans."""
        sword_by_tab: dict[tuple[str, bool], list[Any]] = {
            (spec['id'], inst): []
            for spec in _TABS for inst in (False, True)}
        for mod in self._all_modules:
            tab_id = _tab_of_type(mod['type'])
            friendly = _friendly_name(mod)
            sword_by_tab[(tab_id, bool(mod['installed']))].append((
                mod, friendly, friendly.lower(), mod['name'].lower(),
                mod.get('description', '').lower(),
                _norm_lang(mod.get('lang', ''))))
        self._sword_by_tab = sword_by_tab

        eb_down = []
        names = defaultdict(set)
        for entry in self._eb_catalog:
            if entry.get('downloadable', '').strip() != 'True':
                continue
            tid = entry.get('translationId', '').strip()
            if not tid:
                continue
            title = (entry.get('shortTitle') or tid).strip()
            lang_code = entry.get('languageCode', '').strip()
            lang_name = entry.get('languageName', '').strip()
            eb_down.append((
                tid, title, title.lower(), lang_code, _norm_lang(lang_code),
                lang_name, lang_name.lower(), tid.lower(), entry))
            english = entry.get('languageNameInEnglish', '').strip()
            if english:
                names[_norm_lang(lang_code)].add(english)
        self._eb_downloadable = eb_down
        # One code can carry several spellings, a few of them not English:
        # the shortest in Latin letters is the plain name.
        self._eb_lang_names = {
            code: min(found, key=lambda n: (not n.isascii(), len(n), n))
            for code, found in names.items()}
        self._index_sig = (id(self._all_modules), id(self._eb_catalog))

    def _ensure_index(self):
        if self._index_sig != (id(self._all_modules), id(self._eb_catalog)):
            self._eb_installed_ids = set(ebible_bridge.installed_ids())
            self._catalog_ts = module_store.catalog_timestamp()
            self._rebuild_index()

    def _prune_dead_widgets(self):
        """Drop references to rows removed by a tab rebuild so repeated
        searches do not retain destroyed widgets or paint detached rings."""
        for key in list(self._action_rows):
            live = [(r, btns) for r, btns in self._action_rows[key]
                    if r.get_parent() is not None]
            if live:
                self._action_rows[key] = live
            else:
                del self._action_rows[key]
        for key in list(self._job_widgets):
            live = []
            for label, ring in self._job_widgets[key]:
                if label.get_parent() is not None:
                    live.append((label, ring))
                else:
                    ring._stop_tick()
            if live:
                self._job_widgets[key] = live
            else:
                del self._job_widgets[key]
        if self._track_buttons:
            self._track_buttons = [d for d in self._track_buttons
                                   if d.get_parent() is not None]

    def _refresh_if_stale(self, tab_id):
        t = self._tabs.get(tab_id)
        if t is None or not t.get('stale'):
            return
        languages = t.pop('stale') == 'languages'
        self._refresh_tab(tab_id, full=True, languages=languages)

    def _refresh_tab(self, tab_id, full=False, languages=True):
        """Re-render one tab against current data. `full` also rebuilds the
        curated rows, updates, and, unless `languages` is False, the language
        filter options (data changed, not just the user's filter/search)."""
        self._ensure_index()
        t = self._tabs[tab_id]
        if full:
            self._rebuild_curated(t)
            if languages:
                self._rebuild_lang_options(t)
            self._rebuild_updates(t)
            t['installed_query'] = None
        query = t['search'].get_text().strip().lower()
        self._filter_curated(t, query)
        if full or t.get('installed_query') != query:
            self._rebuild_installed(t, query)
            t['installed_query'] = query
        self._rebuild_browse(t, query)
        self._sync_chip(t)
        self._prune_dead_widgets()

    # ── Curated packs (pinned rows) ───────────────────────────────────────────

    @staticmethod
    def _filter_curated(t, query):
        """Only the pinned rows that answer the search. The Classics step
        aside for one: a classic that matches is among the results."""
        shown = False
        group = t['curated'].get_first_child()
        while group is not None:
            rows = _action_rows_in(group)
            for row in rows:
                row.set_visible(query in row.get_title().lower()
                                or query in (row.get_subtitle() or '').lower())
            group.set_visible(any(row.get_visible() for row in rows) and not (
                query and group.get_title() == _('Classics')))
            shown = shown or group.get_visible()
            group = group.get_next_sibling()
        t['curated'].set_visible(shown)

    def _rebuild_curated(self, t):
        clear_children(t['curated'])
        tab_id = t['spec']['id']
        if tab_id == 'books':
            group = Adw.PreferencesGroup()
            group.set_title(_('Curated for Scriptura'))
            group.set_description(
                _('Hand-assembled companions, built for this app.'))
            group.add(self._make_catena_row())
            group.add(self._make_archaeology_row())
            group.add(self._make_imagery_row())
            group.add(self._make_interlinear_row(interlinear_data.GREEK))
            group.add(self._make_interlinear_row(interlinear_data.HEBREW))
            t['curated'].append(group)
            classics = sorted((m for m in self._all_modules if _is_classic(m)),
                              key=lambda m: _friendly_name(m).lower())
            if classics:
                group = Adw.PreferencesGroup()
                group.set_title(_('Classics'))
                group.set_description(
                    _('Puritan and Reformed books in new editions from '
                      'Common Weal Press, given to the public domain.'))
                for m in classics:
                    group.add(self._make_sword_row(m, m['installed']))
                t['curated'].append(group)
        elif tab_id == 'bibles':
            # Pinned here too: someone browsing Greek/Hebrew texts should
            # meet the interlinears beside them, without knowing about the
            # curated shelf in Books & More (same pattern as the catena pin
            # below).
            group = Adw.PreferencesGroup()
            group.set_title(_('Curated for Scriptura'))
            group.add(self._make_interlinear_row(interlinear_data.GREEK))
            group.add(self._make_interlinear_row(interlinear_data.HEBREW))
            t['curated'].append(group)
        elif tab_id == 'commentaries':
            # Also pinned here: someone hunting commentaries should meet it
            # without knowing about the curated shelf in Books & More. Same
            # quiet title so the row doesn't float context-free (no
            # description line — compact here, the full shelf explains it).
            group = Adw.PreferencesGroup()
            group.set_title(_('Curated for Scriptura'))
            group.add(self._make_catena_row())
            t['curated'].append(group)
        elif tab_id == 'study':
            group = Adw.PreferencesGroup()
            group.set_title(_('Open databases'))
            group.set_description(
                _('Open-access data behind the word-study features — '
                  'cross-references, Hebrew and Greek lexicons, and '
                  'grammatical parsing.'))
            for src in open_data.get_sources():
                group.add(self._make_db_source_row(src))
            group.add(self._make_lexicon_pack_row())
            group.add(self._make_hebrew_lexicon_row())
            t['curated'].append(group)

    def _update_button(self, tooltip, on_click):
        up = Gtk.Button(label=_('Update'))
        up.add_css_class('suggested-action')
        up.set_valign(Gtk.Align.CENTER)
        up.set_tooltip_text(tooltip)
        up.connect('clicked', on_click)
        return up

    def _download_button(self, on_click, partial=None):
        """Download, or Resume where a download stopped part-way."""
        btn = Gtk.Button(label=_('Resume') if partial else _('Download'))
        btn.add_css_class('suggested-action')
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect('clicked', on_click)
        return btn

    def _pack_row(self, key, title, installed_subtitle, subtitle, update,
                  on_download, on_remove, partial=None, discard=None,
                  info_key=None):
        """The row every curated pack shares. `update` is None or the
        tooltip of an Update button; `partial` the (bytes, total) of a
        download stopped part-way, which the row offers to resume — or to
        throw away with the trash button, through `discard`."""
        row = Adw.ActionRow()
        row.set_title(title)
        if info_key:
            self._details_on_press(row, info_key, title)
        buttons = []
        if installed_subtitle is not None:
            row.set_subtitle(installed_subtitle)
            trash = self._trash_button(
                lambda: self._confirm_remove_generic(title, on_remove, key))
            if update:
                buttons += [self._update_button(update, on_download), trash]
            else:
                buttons.append(self._installed_mark(trash))
        else:
            if partial:
                subtitle += ' · ' + _('{done} of {total} MB downloaded').format(
                    done=_mb(partial[0]), total=_mb(partial[1]))
            row.set_subtitle(subtitle)
            buttons.append(self._download_button(on_download, partial))
            if partial:
                buttons.append(self._trash_button(
                    lambda: self._confirm_remove_generic(title, discard, key)))
        self._add_actions(row, key, *buttons)
        return row

    def _make_catena_row(self):
        installed = None
        if catena_bridge.is_installed():
            n = catena_bridge.pack_info().get('quote_count', '')
            installed = (
                _('{n} quotations from the church fathers through the Middle Ages, '
                  'verse by verse').format(n=f'{int(n):,}') if n else
                _('Church-history commentary, verse by verse'))
        return self._pack_row(
            'pack:catena', _('Voices of the Church'), installed,
            _('How the church read each verse, from the fathers through the '
              'Middle Ages · ~59 MB download'),
            installed is not None and catena_bridge.update_available()
            and _('A newer pack is available'),
            self._on_catena_download, self._do_catena_remove,
            catena_bridge.partial_download(), catena_bridge.discard_partial,
            info_key=catena_bridge.MODULE_KEY)

    def _make_interlinear_row(self, name=interlinear_data.GREEK):
        hebrew = interlinear_data.is_hebrew(name)
        installed = None
        if interlinear_data.is_installed(name):
            installed = (
                _('Every OT word with gloss, parsing, and Strong’s — '
                  'Tyndale House data (CC BY)') if hebrew else
                _('Every NT word with gloss, parsing, and Strong’s — '
                  'Tyndale House data (CC BY)'))
        # A database from an older build: the same download, written through
        # a temp file and renamed over the old one, brings it up to date.
        update = installed is not None and interlinear_data.needs_rebuild(
            name) and _('A newer build restores missing words and verses')
        return self._pack_row(
            'pack:interlinear:' + name,
            _('Interlinear — Hebrew OT') if hebrew
            else _('Interlinear — Greek NT'),
            installed,
            _('The Hebrew Old Testament word by word — gloss, parsing, '
              'and Strong’s under each word · ~16 MB download')
            if hebrew else
            _('The Greek New Testament word by word — gloss, parsing, '
              'and Strong’s under each word · ~7 MB download'),
            update,
            lambda b: self._on_interlinear_download(b, name),
            lambda: self._do_interlinear_remove(name), info_key=name)

    def _make_imagery_row(self):
        installed = None
        if imagery_bridge.is_installed():
            n = imagery_bridge.pack_info().get('image_count', '')
            installed = (
                _('{n} illustrations, maps, and place photos, verse by verse'
                  ).format(n=f'{int(n):,}') if n else
                _('Illustrations, maps, and place photos, verse by verse'))
        return self._pack_row(
            'pack:imagery', _('Scripture in Art'), installed,
            _('Illustrations, historical maps, and photographs of the '
              'places named in each verse · ~693 MB download'),
            installed is not None and imagery_bridge.update_available()
            and _('A newer pack is available'),
            self._on_imagery_download, self._do_imagery_remove,
            imagery_bridge.partial_download(), imagery_bridge.discard_partial,
            info_key=imagery_bridge.MODULE_KEY)

    def _make_archaeology_row(self):
        """Scripture in Stone ships inside the app — nothing to download,
        but it must be discoverable next to its curated siblings."""
        row = Adw.ActionRow()
        row.set_title(_(archaeology_bridge.DISPLAY_NAME))
        self._details_on_press(row, archaeology_bridge.MODULE_KEY,
                               _(archaeology_bridge.DISPLAY_NAME))
        row.set_subtitle(
            _('Artifacts, inscriptions, and excavated places in biblical '
              'sequence — open it from any pane’s module picker'))
        tag = Gtk.Label(label=_('Included'))
        tag.add_css_class('caption')
        tag.add_css_class('dim-label')
        tag.set_valign(Gtk.Align.CENTER)
        row.add_suffix(tag)
        return row

    def _make_db_source_row(self, src):
        row = Adw.ActionRow()
        row.set_title(GLib.markup_escape_text(src['label']))
        row.set_subtitle(GLib.markup_escape_text(src['description']))
        key = 'db:' + src['id']
        if src['installed']:
            btn = self._installed_mark(self._trash_button(
                lambda: self._confirm_remove_generic(
                    src['label'], lambda: self._do_db_remove(src['id']), key)))
        else:
            btn = self._download_button(
                lambda b, sid=src['id']: self._on_db_download(b, sid))
        self._add_actions(row, key, btn)
        return row

    # ── Language filter (chip + popover list) ─────────────────────────────────

    def _tab_sword_modules(self, t, installed):
        spec = t['spec']
        out = []
        for m in self._all_modules:
            if m['installed'] != installed:
                continue
            claimed = m['type'] in spec['sword_types'] or (
                spec['catch_all'] and m['type'] not in _CLAIMED_TYPES)
            if claimed:
                out.append(m)
        return out

    def _lang_text(self, code):
        return _lang_label(code, self._eb_lang_names)

    def _rebuild_lang_options(self, t):
        self._ensure_index()
        tab_id = t['spec']['id']
        langs = {norm for _m, _f, _fl, _nl, _dl, norm
                 in self._sword_by_tab[(tab_id, False)] if norm}
        if t['spec']['ebible']:
            langs |= {norm for _tid, _ti, _til, _lc, norm, _ln, _lnl, _tl, _e
                      in self._eb_downloadable if norm}
        # eBible names most of its languages in English only, and a Russian
        # reader's own names would all sort below those thousand.
        ui = _ui_lang()
        latin = _lang_label(ui)[0].isascii()

        def order(code):
            text = self._lang_text(code)
            return (text[0].isascii() and not latin, alphabetical(text))
        codes = sorted(langs, key=order)
        # The UI language is the one privileged row, pinned right under
        # "All languages"; the rest stay alphabetical and reachable by the
        # type-to-filter above the list.
        if ui in codes:
            codes.remove(ui)
            codes.insert(0, ui)
        if t['lang_sel'] == '' and t['spec']['lang_default'] \
                and ui == (codes[0] if codes else '') \
                and not t.get('lang_touched'):
            t['lang_sel'] = ui
        if t['lang_sel'] and t['lang_sel'] not in codes:
            t['lang_sel'] = ''
        t['lang_codes'] = [''] + codes
        t['lang_list_dirty'] = True

    def _ensure_lang_list(self, tab_id):
        """Populate the language-filter popover rows on demand.

        The Bibles tab spans 1,000+ eBible language codes; building those rows
        only when the filter popover opens avoids constructing thousands of
        hidden GTK widgets on every Module Manager open or catalogue refresh.
        """
        t = self._tabs[tab_id]
        if not t.get('lang_list_dirty'):
            return
        t['lang_list_dirty'] = False
        self._updating_filters = True
        clear_children(t['lang_list'])
        t['lang_rows'] = []
        sel_row = None
        for code in t['lang_codes']:
            text = _('All languages') if not code else self._lang_text(code)
            lbl = Gtk.Label(label=text, xalign=0, hexpand=True)
            # Ellipsize long entries so one outlier can't force the whole
            # popover wide; full text on hover.
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_tooltip_text(text)
            check = Gtk.Image.new_from_icon_name('scriptura-object-select-symbolic')
            check.set_visible(code == t['lang_sel'])
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            box.set_margin_top(4); box.set_margin_bottom(4)
            # end margin keeps the checkmark and text clear of the overlay
            # scrollbar riding the popover's right edge
            box.set_margin_start(10); box.set_margin_end(16)
            box.append(lbl)
            box.append(check)
            row = Gtk.ListBoxRow()
            row.set_child(box)
            row._label_text = text.lower()
            row._check = check
            t['lang_list'].append(row)
            t['lang_rows'].append(row)
            if code == t['lang_sel']:
                sel_row = row
        chosen = sel_row or t['lang_list'].get_row_at_index(0)
        t['lang_checked_row'] = chosen
        t['lang_list'].select_row(chosen)
        self._updating_filters = False

    def _on_lang_search_changed(self, tab_id, entry):
        t = self._tabs[tab_id]
        t['lang_query'] = entry.get_text().strip().lower()
        t['lang_list'].invalidate_filter()

    def _lang_row_visible(self, tab_id, row):
        query = self._tabs[tab_id]['lang_query']
        return not query or query in row._label_text

    def _on_filter_open(self, tab_id):
        """Popover opening: fresh filter, and the current selection in view
        (a picker that opens somewhere mid-alphabet hides your own state)."""
        self._ensure_lang_list(tab_id)
        t = self._tabs[tab_id]
        if t['lang_search'].get_text():
            t['lang_search'].set_text('')
        if t['lang_query']:
            t['lang_query'] = ''
            t['lang_list'].invalidate_filter()
        if t.get('scroll_idle'):
            GLib.source_remove(t['scroll_idle'])
        t['scroll_idle'] = GLib.idle_add(
            self._scroll_filter_to_selection, tab_id)

    def _scroll_filter_to_selection(self, tab_id):
        t = self._tabs[tab_id]
        t['scroll_idle'] = 0
        if self._closed:
            return GLib.SOURCE_REMOVE
        row = t['lang_list'].get_selected_row()
        if row is not None:
            adj = t['lang_scroll'].get_vadjustment()
            alloc = row.get_allocation()
            adj.set_value(max(0.0, alloc.y - (adj.get_page_size()
                                              - alloc.height) / 2))
        return GLib.SOURCE_REMOVE

    def _on_lang_selected(self, tab_id):
        if self._updating_filters:
            return
        t = self._tabs[tab_id]
        row = t['lang_list'].get_selected_row()
        idx = row.get_index() if row else 0
        t['lang_sel'] = t['lang_codes'][idx] if idx < len(t['lang_codes']) else ''
        t['lang_touched'] = True  # user's explicit pick outlives repopulates
        prev = t.get('lang_checked_row')
        if prev is not None and prev is not row:
            prev._check.set_visible(False)
        if row is not None:
            row._check.set_visible(True)
        t['lang_checked_row'] = row
        self._refresh_tab(tab_id)

    def _set_lang(self, tab_id, code):
        t = self._tabs[tab_id]
        t['lang_sel'] = code if code in t['lang_codes'] else ''
        t['lang_touched'] = True
        if not t.get('lang_list_dirty') and t.get('lang_rows'):
            idx = t['lang_codes'].index(t['lang_sel'])
            target = t['lang_rows'][idx] if idx < len(t['lang_rows']) else None
            prev = t.get('lang_checked_row')
            if prev is not None and prev is not target:
                prev._check.set_visible(False)
            if target is not None:
                target._check.set_visible(True)
            t['lang_checked_row'] = target
            self._updating_filters = True
            t['lang_list'].select_row(target)
            self._updating_filters = False
        self._refresh_tab(tab_id)

    def _sync_chip(self, t):
        active = bool(t['lang_sel'])
        t['chip'].set_label(self._lang_text(t['lang_sel']) if active
                            else _('All languages'))
        t['chip_clear'].set_visible(active)
        if active:
            t['chip_box'].add_css_class('active')
        else:
            t['chip_box'].remove_css_class('active')

    # ── Updates ───────────────────────────────────────────────────────────────

    # Why an installed eBible text is behind. Kept here rather than in the
    # (English-free) backend, same i18n boundary as _EB_STATUS.
    _EB_STALE_REASON = {
        'parser': N_('Imported by an older version — '
                     'download again for full formatting'),
        'source': N_('eBible.org published a newer text on {date}'),
    }

    def _eb_stale_text(self, tid, reason):
        text = _(self._EB_STALE_REASON[reason])
        if reason == 'source':
            entry = self._eb_by_id.get(tid, {})
            text = text.format(date=ebible_bridge.source_date(entry))
        return text

    def _eb_stale_reasons(self):
        """{tid: reason} for installed eBible texts that would gain from being
        downloaded again. A text missing from the catalogue is left out: with
        no entry there is nothing to download and nothing to compare against."""
        stamps = ebible_bridge.import_stamps()
        out = {}
        for tid, stamp in stamps.items():
            entry = self._eb_by_id.get(tid)
            if not entry:
                continue
            reason = ebible_bridge.update_reason(stamp, entry)
            if reason:
                out[tid] = reason
        return out

    def _rebuild_updates(self, t):
        group = t['updates_group']
        # PreferencesGroup has no clear API for rows; track and remove.
        for row in t.get('update_rows', []):
            group.remove(row)
        t['update_rows'] = []
        mine = [(m, old) for m, old in self._updates
                if _tab_of_type(m['type']) == t['spec']['id']]
        # eBible translations announce themselves in the same group: to a
        # reader they are Bibles like any other, and which wire they arrived
        # over is plumbing.
        eb = sorted(self._eb_stale.items()) if t['spec']['ebible'] else []
        packs = self._pack_updates if t['spec']['id'] == 'books' else []
        n = len(mine) + len(eb) + len(packs)
        group.set_visible(n > 0)
        if not n:
            return
        group.set_title(ngettext('{n} update available',
                                 '{n} updates available', n).format(n=n))
        starts: list[partial] = []      # each row's Update, for Update all
        for key in packs:
            title, news, start = self._pack_update(key)
            row = Adw.ActionRow(title=title, subtitle=news)
            self._add_actions(row, key, self._update_button(news, start))
            starts.append(partial(start, None))
            group.add(row)
            t['update_rows'].append(row)
        for tid, reason in eb:
            entry = self._eb_by_id.get(tid, {})
            row = Adw.ActionRow()
            row.set_title(GLib.markup_escape_text(
                (entry.get('shortTitle') or tid).strip()))
            row.set_subtitle(GLib.markup_escape_text(
                self._eb_stale_text(tid, reason)))
            btn = Gtk.Button(label=_('Update'))
            btn.add_css_class('suggested-action')
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect('clicked',
                        lambda b, t_=tid, e=entry: self._on_eb_download(b, t_, e))
            starts.append(partial(self._on_eb_download, btn, tid, entry))
            self._add_actions(row, 'ebible:' + tid, btn)
            group.add(row)
            t['update_rows'].append(row)
        for mod, old in mine:
            row = Adw.ActionRow()
            row.set_title(GLib.markup_escape_text(_friendly_name(mod)[:80]))
            # The size, and what its makers say changed: "v2.6 to v3.1" alone
            # said nothing about whether it was worth the download.
            parts = [_('Update from v{old} to v{new}').format(
                old=old, new=mod['version'])]
            size = _fmt_size(mod.get('size'))
            if size:
                parts.append(size)
            news = module_store.newest_history(mod)
            if news:
                parts.append(news)
            row.set_subtitle(GLib.markup_escape_text(' · '.join(parts)))
            row.set_subtitle_lines(2)
            btn = Gtk.Button(label=_('Update'))
            btn.add_css_class('suggested-action')
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect('clicked',
                        lambda b, m=mod, r=row: self._on_install(b, m, r))
            starts.append(partial(self._on_install, btn, mod, row))
            self._add_actions(row, 'sword:' + mod['name'], btn)
            group.add(row)
            t['update_rows'].append(row)
        # Update all, beside the count, when there is more than one: the
        # queue takes them one at a time per host.
        if n > 1:
            every = Gtk.Button(label=_('Update All'))
            every.add_css_class('flat')
            every.set_valign(Gtk.Align.CENTER)
            size = sum(_size_bytes(mod.get('size')) for mod, _old in mine)
            if 'pack:imagery' in packs:
                size += _IMAGERY_BYTES
            every.connect('clicked',
                          lambda _b: self._update_every(starts, size))
            group.set_header_suffix(every)
        else:
            group.set_header_suffix(None)

    def _pack_update(self, key):
        """(title, what is new, what starts it) for a pack in
        `updates.pack_keys()`."""
        if key == 'pack:catena':
            return (_('Voices of the Church'), _('A newer pack is available'),
                    self._on_catena_download)
        if key == 'pack:imagery':
            return (_('Scripture in Art'), _('A newer pack is available'),
                    self._on_imagery_download)
        name = key.removeprefix('pack:interlinear:')
        return (interlinear_data.display_name(name),
                _('A newer build restores missing words and verses'),
                lambda b: self._on_interlinear_download(b, name))

    def _update_every(self, starts, size):
        """Start each update, having asked about a metered connection once
        for the whole."""
        def go():
            self._metered_asked = True
            try:
                for start in starts:
                    start()
            finally:
                self._metered_asked = False
        self._ask_if_metered(size, go)

    # ── Installed section ─────────────────────────────────────────────────────

    def _matches(self, mod, query):
        return (query in mod['name'].lower()
                or query in mod.get('description', '').lower()
                or query in _friendly_name(mod).lower())

    def _rebuild_installed(self, t, query=None):
        self._ensure_index()
        clear_children(t['installed_box'])
        if query is None:
            query = t['search'].get_text().strip().lower()
        tab_id = t['spec']['id']

        entries = []   # (sort_key, (src, payload))
        shelved = 0
        for mod, _friendly, friendly_low, name_low, desc_low, _norm \
                in self._sword_by_tab[(tab_id, True)]:
            if query and query not in name_low and query not in desc_low \
                    and query not in friendly_low:
                continue
            if _is_classic(mod) and not query:
                shelved += 1    # the Classics shelf lists it, with Remove
                continue
            entries.append((friendly_low, ('sword', mod)))
        if t['spec']['ebible']:
            for tid in sorted(self._eb_installed_ids):
                entry = self._eb_by_id.get(tid, {})
                title = (entry.get('shortTitle') or tid).strip()
                title_low = title.lower()
                if query and query not in title_low and query not in tid.lower():
                    continue
                lang_code = entry.get('languageCode', '').strip()
                lang_name = entry.get('languageName', '').strip()
                entries.append((title_low,
                                ('ebible', (tid, title, lang_code,
                                            lang_name, entry))))

        n = len(entries)   # edition count, before folding
        if not entries and shelved:
            return
        entries = self._fold_editions(entries)
        group = Adw.PreferencesGroup()
        group.set_title(_('Installed') + (f' ({n})' if n else ''))
        if not entries:
            group.set_description(
                _('No installed modules match your search.') if query else
                _('Nothing yet — install something from the catalogue below.'))
        rows = []
        for _key, item in sorted(entries, key=lambda e: e[0]):
            row = self._entry_row(item, installed=True)
            group.add(row)
            rows.append(row)
        t['installed_box'].append(group)
        self._align_tracks(group, rows)

    # ── Browse (merged catalogue) ─────────────────────────────────────────────

    def _catalog_status(self, t, query=None):
        self._ensure_index()
        parts = []
        tab_id = t['spec']['id']
        if self._has_catalog:
            n = sum(mod['type'] != _SET_APART for mod, *_rest
                    in self._sword_by_tab[(tab_id, False)])
            parts.append(ngettext('{n} CrossWire module',
                                  '{n} CrossWire modules', n).format(n=n))
        if t['spec']['ebible'] and self._eb_catalog:
            n = len(self._eb_downloadable)
            parts.append(ngettext('{n} eBible translation',
                                  '{n} eBible translations', n).format(n=n))
        ago = _ago(self._catalog_ts)
        if ago:
            parts.append(ago)
        if query is None:
            query = t['search'].get_text().strip()
        if query and t['lang_sel']:
            parts.append(_('searching all languages'))
        return ' · '.join(parts)

    def _rebuild_browse(self, t, query=None):
        self._ensure_index()
        group = t['browse_group']
        for row in t['browse_rows']:
            group.remove(row)
        t['browse_rows'] = []
        if query is None:
            query = t['search'].get_text().strip().lower()
        group.set_description(self._catalog_status(t, query))

        # A search query widens to every language: the language default is
        # a browsing convenience and must never make a search dead-end.
        lang = '' if query else t['lang_sel']
        strongs_only = bool(t.get('strongs') and t['strongs'].get_active())
        tab_id = t['spec']['id']

        merged = []   # (sort_key, ('sword', mod) | ('ebible', tuple))
        for mod, _friendly, friendly_low, name_low, desc_low, norm_lang \
                in self._sword_by_tab[(tab_id, False)]:
            if lang and norm_lang != lang:
                continue
            if _is_classic(mod) and not query:
                continue        # listed in its own group above
            if mod['type'] == _SET_APART and not query:
                continue
            if strongs_only \
                    and 'StrongsNumbers' not in mod.get('features', set()):
                continue
            if query and query not in name_low and query not in desc_low \
                    and query not in friendly_low:
                continue
            merged.append((friendly_low, ('sword', mod)))
        if t['spec']['ebible'] and not strongs_only:
            installed_ids = self._eb_installed_ids
            for (tid, title, title_low, lang_code, norm_lang,
                 lang_name, lang_name_low, tid_low, entry) in self._eb_downloadable:
                if tid in installed_ids:
                    continue
                if lang and norm_lang != lang:
                    continue
                if query and query not in title_low \
                        and query not in lang_name_low \
                        and query not in tid_low:
                    continue
                merged.append((title_low,
                               ('ebible', (tid, title, lang_code,
                                           lang_name, entry))))

        if not merged:
            placeholder = Adw.ActionRow()
            if self._has_catalog or (t['spec']['ebible'] and self._eb_catalog):
                placeholder.set_title(_('No modules match your filters'))
            else:
                placeholder.set_title(
                    _('No catalogue cached yet — refresh to download the '
                      'module list.'))
            placeholder.set_sensitive(False)
            group.add(placeholder)
            t['browse_rows'].append(placeholder)
            return

        merged = self._fold_editions(merged)
        merged.sort(key=lambda e: e[0])
        t['filtered'] = [item for _k, item in merged]
        t['shown'] = 0
        self._append_browse_rows(t)

    def _append_browse_rows(self, t):
        """Materialise the next _RENDER_CAP slice of the filtered result,
        followed by a Load-more footer while results remain (see the
        _RENDER_CAP note up top for why the list is capped + synchronous)."""
        group = t['browse_group']
        chunk = t['filtered'][t['shown']:t['shown'] + _RENDER_CAP]
        for item in chunk:
            row = self._entry_row(item, installed=False)
            group.add(row)
            t['browse_rows'].append(row)
        t['shown'] += len(chunk)
        self._align_tracks(group, t['browse_rows'])
        if t['shown'] < len(t['filtered']):
            footer = Adw.ActionRow()
            footer.set_title(
                _('Load more — showing the first {shown} of {total}').format(
                    shown=f"{t['shown']:,}", total=f"{len(t['filtered']):,}"))
            footer.set_activatable(True)
            footer.add_prefix(Gtk.Image.new_from_icon_name('scriptura-view-more-symbolic'))
            footer.connect('activated', lambda _r: self._on_more(t))
            group.add(footer)
            t['browse_rows'].append(footer)

    def _on_more(self, t):
        # The footer is always the last row; swap it for the next slice.
        footer = t['browse_rows'].pop()
        t['browse_group'].remove(footer)
        self._append_browse_rows(t)

    # ── Rows ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _fold_editions(entries):
        """Fold cross-source editions of one translation
        (content.EDITION_WORKS) into ('group', (work_id, [items])) entries.
        Folding runs over the survivors of the current filters only, and a
        group left with a single member stays a plain row — an expander
        hiding one child would be pure friction."""
        by_work = {}
        out = []
        for sort_key, item in entries:
            src, payload = item
            key = payload['name'] if src == 'sword' else payload[0]
            work = content.edition_work(src, key)
            if work is None:
                out.append((sort_key, item))
                continue
            if work not in by_work:
                members: list[Any] = []
                by_work[work] = members
                out.append((content.edition_work_title(work).lower(),
                            ('group', (work, members))))
            by_work[work].append(item)
        return [(k, it[1][1][0]) if it[0] == 'group' and len(it[1][1]) == 1
                else (k, it)
                for k, it in out]

    def _entry_row(self, item, installed, door=True):
        """The row for one catalogue entry. `door`: give a Bible the Family
        Tree knows its track and About; an edition inside a group has the
        group's."""
        src, payload = item
        if src == 'group':
            work, members = payload
            row = self._make_group_row(work, members, installed=installed)
            key = payload[1][0][1]
        elif src == 'sword':
            row = self._make_sword_row(payload, installed)
            key = payload
        else:
            tid, title, code, name, entry = payload
            row = self._make_eb_row(tid, title, code, name, entry, installed=installed)
            key = payload
        if door:
            name = key['name'] if isinstance(key, dict) else key[0]
            record = bible_family.node_for_module(name)
            if record is not None:
                self._family_door(row, record)
                job = ('sword:' if src == 'sword' else 'ebible:') + name
                if src != 'group' and (downloads.get(job)
                                       or downloads.get('rm:' + job)):
                    _hide_track(row)
        return row

    # ── The Bible Family Tree on a Bible row ─────────────────────────────────

    def _family_door(self, row, record):
        """The Line's track beside the name, at the row's end before its
        buttons, centred on the row, and itself the door to the Bible's
        Card, as pressing a Bible on the Line is. A Bible with no place on
        the Line says so in the track's stead, as the Line does.
        `_align_tracks` then ends every track in a list at one x, so the
        marks compare down it."""
        inner = row
        if isinstance(row, Adw.ExpanderRow):
            inner = _first_descendant(row, Adw.ActionRow)
            if inner is None:
                return
        header = inner.get_child()
        title = _first_descendant(
            header, Gtk.Box, lambda w: w.has_css_class('title')) \
            if header is not None else None
        if title is None:
            return
        spot = bible_family.place_of(record)
        if spot is None:
            face = Gtk.Label(
                label=_('Before the Line') if record['year'] < 1611
                else _('Not placed'), xalign=0)
            face.add_css_class('dim-label')
            face.add_css_class('caption')
        else:
            face = Gtk.DrawingArea()
            # Odd: the track's 1px line then falls on a pixel row, not
            # between two, where it blurred into a 2px rule.
            face.set_content_height(15)
            face.set_draw_func(lambda a, cr, w, h: paint_track(
                cr, w, h, spot, a.get_color(), r=4.0))
            redraw_on_contrast(face)
        face.set_size_request(self._track_w, -1)
        door = Gtk.Button(child=face)
        door.add_css_class('flat')
        door.add_css_class('module-family-track')
        door.set_name('module-family-track')
        door.set_valign(Gtk.Align.CENTER)
        about = _('About {bible}').format(bible=record['name'])
        words = ' '.join(place_sentences(record))
        door.set_tooltip_text(f'{about}\n{words}')
        set_accessible_label(door, about)
        door.update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])
        door.connect('clicked',
                     lambda _b, i=record['id']: self._show_card(i))
        header.insert_child_after(door, title)
        row._family_track = door
        self._track_buttons.append(door)

    def _set_track_width(self, width):
        """Every track at `width`: the rows drawn, and those drawn next."""
        self._track_w = width
        live = []
        for door in self._track_buttons:
            if door.get_parent() is not None:
                door.get_child().set_size_request(width, -1)
                live.append(door)
        self._track_buttons = live

    @staticmethod
    def _align_tracks(group, rows=None):
        """End every track in `group` at one x. Each sits just before its
        row's buttons, and the buttons differ (Install, Remove, Update and
        Remove, an edition group's chevron): a row with narrower ones gets
        the difference as margin."""
        if rows is not None:
            tracks = [t for r in rows
                      if (t := getattr(r, '_family_track', None)) is not None
                      and t.get_visible()]
        else:
            tracks = _descendants(
                group, lambda w: w.get_name() == 'module-family-track'
                and w.get_visible())
        if not tracks:
            return
        pairs = []
        for track in tracks:
            suffixes = track.get_next_sibling()
            while suffixes is not None and \
                    not suffixes.has_css_class('suffixes'):
                suffixes = suffixes.get_next_sibling()
            width = suffixes.measure(Gtk.Orientation.HORIZONTAL, -1)[1] \
                if suffixes is not None else 0
            pairs.append((track, width))
        widest = max((w for _t, w in pairs), default=0)
        for track, width in pairs:
            track.set_margin_end(widest - width)

    def _installed_keys(self):
        return ([m['name'] for m in self._all_modules if m['installed']]
                + [ebible_bridge.PREFIX + t
                   for t in ebible_bridge.installed_ids()])

    def _show_details(self, mod, title):
        """A module row, pressed: what its publisher says about it."""
        meta = []
        if mod.get('version'):
            meta.append(_('Version {version}').format(version=mod['version']))
        size = _fmt_size(mod.get('size'))
        if size:
            meta.append(size)
        # A classic's Description ends in its author: '… (Jonathan Edwards)'.
        # The title alone stays on one line more often; the author leads
        # the byline, as on a book's title page.
        if _is_classic(mod):
            title, author = split_byline(title)
            if author:
                meta.insert(0, author)
        elif mod['name'] in module_labels.BOOK_AUTHORS:
            meta.insert(0, module_labels.BOOK_AUTHORS[mod['name']])
        if note := _set_apart_note(mod):
            meta.append(note)
        self._details.show(
            title, 'Common Weal Press' if _is_classic(mod) else 'CrossWire',
            ' · '.join(meta), mod.get('about', ''), mod.get('copyright', ''),
            mod.get('textsource', ''), license=mod.get('license', ''))
        self._sheet.set_visible_child_name('details')
        self._card_split.set_show_sidebar(True)
        self._details.focus_start()

    def _show_eb_details(self, entry, title, lang_code, lang_name):
        """An eBible row, pressed: the catalogue's description of it."""
        meta = []
        if (lang_code or lang_name) and _norm_lang(lang_code) != _ui_lang():
            meta.append(_eb_lang_display(lang_code, lang_name))
        # Many eBible texts hold one Testament; a whole Bible goes unsaid.
        books = {k: int(v) if (v := (entry.get(k) or '').strip()).isdigit() else 0
                 for k in ('OTbooks', 'NTbooks', 'DCbooks')}
        if books['OTbooks'] and not books['NTbooks']:
            meta.append(_('Old Testament'))
        elif books['NTbooks'] and not books['OTbooks']:
            meta.append(_('New Testament'))
        if books['DCbooks']:
            meta.append(_('Deuterocanon'))
        # The vernacular title, when the row's short one differs from it.
        full = (entry.get('title') or '').strip()
        self._details.show(
            title, 'eBible.org', ' · '.join(meta),
            (entry.get('description') or '').strip(),
            (entry.get('Copyright') or '').strip(),
            (entry.get('publicationURL') or '').strip(),
            deck=full if full and full.lower() != title.lower() else '')
        self._sheet.set_visible_child_name('details')
        self._card_split.set_show_sidebar(True)
        self._details.focus_start()

    def _details_on_press(self, row, name, title):
        row.set_activatable(True)
        row.connect('activated', lambda _r: self._show_pack_details(name, title))

    def _show_pack_details(self, name, title):
        """A curated row, pressed: what we say of our own resource."""
        info = content.info(name)
        meta = []
        if info.get('version'):
            meta.append(_('Version {version}').format(version=info['version']))
        # A pack not yet downloaded has no count to give ('? quotations'),
        # and 'Interlinear' under 'Interlinear — Greek NT' says nothing.
        kind = info.get('type', '')
        if kind and not kind.startswith('?') and kind.lower() not in title.lower():
            meta.append(kind)
        self._details.show(
            title, 'Scriptura', ' · '.join(meta), info.get('about', ''), '', '',
            deck=info.get('description', ''), license=info.get('license', ''))
        self._sheet.set_visible_child_name('details')
        self._card_split.set_show_sidebar(True)
        self._details.focus_start()

    def _show_card(self, node_id):
        self._sheet.set_visible_child_name('card')
        self._card.show(node_id, self._installed_keys(), '',
                        can_compare=False, can_open=False,
                        can_show_family=self._on_show_in_family is not None)
        self._card_split.set_show_sidebar(True)
        self._card.focus_start()

    def _hide_card(self):
        self._card_split.set_show_sidebar(False)

    def _on_card_escape(self, _ctrl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape and self._card_split.get_show_sidebar():
            self._hide_card()
            return True
        return False

    def _card_install(self, query):
        """The Card's Install: its Bible's rows, found in the Bibles tab."""
        self._hide_card()
        self.search_bibles(query)

    def _card_show_in_family(self, node_id):
        self._hide_card()
        if self._on_show_in_family is not None:
            self._on_show_in_family(node_id)

    def _make_group_row(self, work, items, installed):
        """One expandable row per translation; each edition keeps its full
        row (badges, metadata, its own action button) underneath."""
        row = Adw.ExpanderRow()
        row.set_title(GLib.markup_escape_text(content.edition_work_title(work)))
        sources = []
        for src, _p in items:
            label = 'CrossWire' if src == 'sword' else 'eBible.org'
            if label not in sources:
                sources.append(label)
        row.set_subtitle(GLib.markup_escape_text(
            ngettext('{n} edition', '{n} editions',
                     len(items)).format(n=len(items))
            + '  ·  ' + ' · '.join(sources)))
        for item in items:
            row.add_row(self._entry_row(item, installed, door=False))
        # A folded group would hide an edition's progress and its Cancel.
        row.set_expanded(any(
            downloads.get(key) or downloads.get('rm:' + key)
            for key in (('sword:' + p['name']) if src == 'sword'
                        else ('ebible:' + p[0]) for src, p in items)))
        return row

    def _make_sword_row(self, mod, installed):
        row = Adw.ActionRow()
        key = mod['name']
        friendly = _friendly_name(mod)
        # A classic's Description is its title and author, as the press
        # gives them: "The Pilgrim’s Progress (John Bunyan)".
        title = (mod.get('description') or friendly) if _is_classic(mod) \
            else friendly
        row.set_title(GLib.markup_escape_text(title[:80]))
        row.set_activatable(True)
        row.connect('activated', lambda _r, m=mod, t=title: self._show_details(m, t))

        meta = []
        author = (None if _is_classic(mod)
                  else module_labels.BOOK_AUTHORS.get(key))
        if author:
            meta.append(author)
        # A language label on every row is catalogue noise when it's the
        # user's own language — name it only where it informs (Latin,
        # Greek, enm, …), like a library that doesn't label English books
        # "English" in an English library.
        if mod.get('lang') and _norm_lang(mod['lang']) != _ui_lang():
            meta.append(_lang_label(mod['lang']))
        if 'StrongsNumbers' in mod.get('features', set()):
            meta.append(_("Strong's"))
        if mod.get('locked'):
            meta.append(_('Locked'))
        size = _fmt_size(mod.get('size'))
        if size:
            meta.append(size)
        lic = _short_license(mod.get('license', ''))
        if lic:
            meta.append(lic)
        meta.append('Common Weal Press' if _is_classic(mod) else 'CrossWire')
        # The raw module key as a dim monospace tag, friendly name as the title.
        subtitle = f'<tt>{GLib.markup_escape_text(key)}</tt>'
        subtitle += '  ·  ' + GLib.markup_escape_text(' · '.join(meta))
        note = _set_apart_note(mod)
        if note:
            subtitle += '\n' + GLib.markup_escape_text(note)
        row.set_subtitle(subtitle)

        if installed:
            btn = self._trash_button(
                lambda n=key, f=friendly, r=row: self._confirm_remove(n, f, r))
            btn.set_tooltip_text(_('Remove module'))
            set_accessible_label(btn, _('Remove module'))
        else:
            btn = Gtk.Button(label=_('Install'))
            btn.add_css_class('suggested-action')
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect('clicked',
                        lambda b, m=mod, r=row: self._on_install(b, m, r))
        self._add_actions(row, 'sword:' + key, btn)
        return row

    def _make_eb_row(self, tid, title, lang_code, lang_name, entry, installed):
        row = Adw.ActionRow()
        row.set_title(GLib.markup_escape_text(title))
        row.set_activatable(True)
        row.connect('activated', lambda _r, e=entry, t=title, c=lang_code, n=lang_name:
                    self._show_eb_details(e, t, c, n))
        parts = []
        # Same rule as the CrossWire rows: the user's own language goes
        # unsaid; only a differing language earns its label.
        if (lang_code or lang_name) and _norm_lang(lang_code) != _ui_lang():
            parts.append(_eb_lang_display(lang_code, lang_name))
        license_ = (entry.get('licenseType') or '').strip()
        if license_:
            parts.append(license_)
        parts.append('eBible.org')
        row.set_subtitle(GLib.markup_escape_text('  ·  '.join(parts)))

        if installed:
            # An installed translation used to offer nothing but Remove, so
            # the only way to pick up a re-parse (the Strong's numbers the
            # USFM parser now keeps) or a corrected upstream text was to
            # remove it and install it again — losing it in between.
            # download_translation_sync already deletes its own rows before
            # re-inserting, so this is the same call, run over itself.
            #
            # Offered only while the copy on disk is actually behind. A button
            # that never goes away says nothing: it stood on every row, before
            # and after a download alike, so there was no way to tell a text
            # that needed updating from one that had just been updated.
            # _eb_stale_reasons() already excludes anything the catalogue has
            # no entry for — a blank one would rewrite the title and licence
            # as empty strings.
            buttons = []
            reason = self._eb_stale.get(tid)
            if reason:
                upd = Gtk.Button(label=_('Update'))
                upd.set_valign(Gtk.Align.CENTER)
                upd.set_tooltip_text(self._eb_stale_text(tid, reason))
                upd.connect('clicked',
                            lambda b, t_=tid, e=entry:
                                self._on_eb_download(b, t_, e))
                buttons.append(upd)
            btn = self._trash_button(
                lambda t_=tid, ti=title: self._confirm_remove_generic(
                    ti, lambda: self._do_eb_remove(t_), 'ebible:' + t_))
        else:
            # Same verb as the CrossWire rows — the user is installing a
            # module either way; which wire it arrives over is plumbing.
            btn = Gtk.Button(label=_('Install'))
            btn.add_css_class('suggested-action')
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect('clicked',
                        lambda b, t_=tid, e=entry: self._on_eb_download(b, t_, e))
            buttons = []
        self._add_actions(row, 'ebible:' + tid, *buttons, btn)
        return row

    # ── The download queue, drawn on the rows ─────────────────────────────────
    #
    # Every install, update and removal is a job in `downloads`. Its row shows
    # it (queued, bytes so far, a Cancel) instead of its buttons, whichever
    # window started it; work with no row (a catalogue refresh, an import)
    # shows on the window's bar.

    def _submit(self, key, title, work, *, row=True, changes=True,
                done_text='', then=None):
        """Queue `work(job)` under `key` on the lane its key names.
        `changes`: tell the panes when it succeeds, window open or not.
        `then(job)`: run on success while this window is still open."""
        tell_panes = self._on_modules_changed

        def on_finish(job):
            if job.state != downloads.DONE:
                return
            if changes and tell_panes is not None:
                tell_panes()
            if then is not None and not self._closed:
                then(job)
        return downloads.submit(key, title, _lane_of(key), work,
                                on_finish=on_finish, row=row,
                                done_text=done_text)

    def _on_job(self, job):
        if self._closed:
            return
        if not job.row:
            self._sync_bar()
        elif job.active and job.key in self._job_widgets:
            for label, ring in self._job_widgets[job.key]:
                self._paint_job(job, label, ring)
        elif job.active:
            self._show_job_in_rows(job)     # a new job: its rows turn over
        if job.active:
            return
        # It ended: the data changed. The language lists only change with
        # the catalogue.
        self._queue_populate(languages=job.key == 'sword:refresh')
        if job.state == downloads.FAILED and job is self._check_job:
            # A check the reader did not ask for fails quietly: the lists
            # stay as they were, and Refresh is there.
            _log.info('update check failed: %s', job.error)
        elif job.state == downloads.FAILED:
            text = _('{name}: {reason}').format(
                name=job.title, reason=fetch_errors.describe(job.error))
            self._set_error(text, retry=job.again)
            announce(self, text, urgent=True)
        elif job.state == downloads.DONE and job.done_text:
            self._queue_finished(job.done_text)

    def _show_job_in_rows(self, job):
        """Turn the rows a new job belongs to over to its progress, in
        place. Redrawing every tab for it froze the window for 0.56s."""
        key = job.key[3:] if job.key.startswith('rm:') else job.key
        for row, buttons in self._action_rows.get(key, []):
            if row.get_root() is None:
                continue                # a row from an earlier build
            for btn in buttons:
                if btn.get_parent() is not None:
                    row.remove(btn)
            self._show_job(row, key)
            _hide_track(row)
            group = row.get_ancestor(Adw.ExpanderRow)
            if group is not None:
                group.set_expanded(True)    # not hidden in a folded group

    def _sync_bar(self):
        """The window bar shows the first job that has no row, if any. The
        lists' own download (a Refresh, or the check on opening) shows on
        the Refresh button instead: across the window, a check the reader
        never asked for was the loudest thing in it."""
        jobs = [j for j in downloads.active() if not j.row]
        lists = next((j for j in jobs if j.key == 'sword:refresh'), None)
        self._show_refreshing(lists)
        jobs = [j for j in jobs if j is not lists]
        if not jobs:
            self._set_busy(False)
            return
        job = jobs[0]
        text = job.phase or job.title
        if not self._progress.get_visible():
            self._set_busy(True, text)
        self._set_progress(text, job.fraction)

    def _show_refreshing(self, job):
        """Each tab's Refresh as a spinner while the lists download, its
        words in the tooltip; the arrow again when they are done."""
        words = (job.phase or job.title) if job else _('Refresh the catalogue')
        for t in self._tabs.values():
            btn = t['refresh']
            busy = isinstance(btn.get_child(), Adw.Spinner)
            if job is not None and not busy:
                btn.set_child(Adw.Spinner())
            elif job is None and busy:
                btn.set_icon_name('scriptura-view-refresh-symbolic')
            btn.set_tooltip_text(words)
            set_accessible_label(btn, words)

    def _add_actions(self, row, key, *buttons):
        """Give `row` its buttons, or, while a job for `key` is queued or
        running, that job's progress and Cancel instead."""
        self._action_rows.setdefault(key, []).append((row, buttons))
        if not self._show_job(row, key):
            for btn in buttons:
                row.add_suffix(btn)

    def _show_job(self, row, key):
        job = downloads.get(key) or downloads.get('rm:' + key)
        if job is None:
            return False
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_valign(Gtk.Align.CENTER)
        label = Gtk.Label(xalign=1)
        label.add_css_class('caption')
        label.add_css_class('dim-label')
        label.set_size_request(self._job_words_width(label), -1)
        box.append(label)
        ring = _Ring()
        # The Cancel sits inside the ring; a removal has no Cancel, being
        # over before it is worth stopping, and shows the ring alone.
        centre = Gtk.Overlay()
        centre.set_child(ring)
        if job.key == key:
            icon = Gtk.Image.new_from_icon_name(
                'scriptura-window-close-symbolic')
            icon.add_css_class('job-cancel-icon')
            centre.add_overlay(icon)
            cancel = Gtk.Button(child=centre)
            cancel.add_css_class('flat')
            cancel.add_css_class('circular')
            cancel.add_css_class('job-cancel')
            cancel.set_valign(Gtk.Align.CENTER)
            cancel.set_tooltip_text(_('Cancel'))
            set_accessible_label(
                cancel, _('Cancel {name}').format(name=job.title))
            cancel.connect('clicked', lambda _b: downloads.cancel(key))
            box.append(cancel)
        else:
            centre.set_valign(Gtk.Align.CENTER)
            box.append(centre)
        row.add_suffix(box)
        self._job_widgets.setdefault(job.key, []).append((label, ring))
        self._paint_job(job, label, ring)
        return True

    _words_width = None

    @classmethod
    def _job_words_width(cls, label):
        """The width of the words' column, from the longest they can be in
        this language, with "{done} of {total} MB" at three figures each."""
        if cls._words_width is None:
            words = [_(w) for w in _JOB_WORDS]
            words.append(_('{done} of {total} MB').format(done='888',
                                                          total='888'))
            cls._words_width = max(
                label.create_pango_layout(w).get_pixel_size()[0]
                for w in words) + 4
        return cls._words_width

    def _paint_job(self, job, label, ring):
        frac = job.fraction
        if job.state == downloads.QUEUED:
            text = _('Queued')
        elif job.key.startswith('rm:'):
            text = _('Removing…')
        elif job.phase:
            text = job.phase
        elif job.total:
            text = _('{done} of {total} MB').format(
                done=_mb(job.done), total=_mb(job.total))
        elif job.done:
            text = _('{done} MB').format(done=_mb(job.done))
        else:
            text = _('Starting…')
        label.set_text(text)
        ring.show(job.state, frac)

    def _set_busy(self, busy, status='', show_bar=True):
        if self._closed:
            return
        # Per-row installs/removes give their feedback on the row itself (a
        # spinner), so they pass show_bar=False — the global progress bar is
        # reserved for window-level work (refresh, import, pack downloads).
        if busy:
            self._status_bar.set_visible(False)
        if busy and show_bar:
            self._progress.set_text(status)
            self._progress.set_fraction(0.0)
            self._progress.set_visible(True)
            if self._pulse_source is None:
                self._pulse_source = GLib.timeout_add(80, self._pulse)
        else:
            self._progress.set_visible(False)
            self._progress.set_text('')
            self._progress.set_fraction(0.0)
            if self._pulse_source is not None:
                GLib.source_remove(self._pulse_source)
                self._pulse_source = None

    def _set_progress(self, text, frac=None):
        """Update the window bar. A known fraction makes it determinate
        (the pulse stops); None means activity — the pulse resumes, see
        downloads.Job.fraction."""
        if self._closed:
            return GLib.SOURCE_REMOVE
        self._progress.set_text(text)
        if frac is None:
            # Visibility gate: a late idle-queued report arriving after
            # _set_busy(False) must not restart an orphan pulse timer.
            if self._pulse_source is None and self._progress.get_visible():
                self._pulse_source = GLib.timeout_add(80, self._pulse)
        else:
            if self._pulse_source is not None:
                GLib.source_remove(self._pulse_source)
                self._pulse_source = None
            self._progress.set_fraction(frac)
        return GLib.SOURCE_REMOVE

    def _set_error(self, message, retry=None):
        self._status.set_text(message)
        self._retry_cb = retry
        self._retry_btn.set_visible(retry is not None)
        self._status_bar.set_visible(True)

    def _on_retry(self, _btn):
        cb = self._retry_cb
        self._retry_cb = None
        self._status_bar.set_visible(False)
        if cb is not None:
            cb()

    def _flash(self, message):
        """Transient, self-clearing status line (busy-gate refusals). Never
        over an error: "5 downloads finished" arriving just after a failure
        replaced its words and hid its Retry."""
        if self._retry_cb is not None and self._status_bar.get_visible():
            return
        self._status.set_text(message)
        self._retry_btn.set_visible(False)
        self._status_bar.set_visible(True)
        if self._flash_source is not None:
            GLib.source_remove(self._flash_source)
        self._flash_source = GLib.timeout_add(2500, self._end_flash)

    def _end_flash(self):
        self._flash_source = None
        if not self._closed and self._retry_cb is None:
            self._status_bar.set_visible(False)
        return GLib.SOURCE_REMOVE

    def _trash_button(self, on_confirm):
        """A flat trash-icon remove button; `on_confirm` runs when clicked.
        Hover-revealed (`.module-row-action`) per the house row-action rule."""
        btn = Gtk.Button(icon_name='scriptura-user-trash-symbolic')
        btn.add_css_class('flat')
        btn.add_css_class('module-row-action')
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_tooltip_text(_('Remove'))
        set_accessible_label(btn, _('Remove'))
        btn.connect('clicked', lambda _b: on_confirm())
        return btn

    @staticmethod
    def _installed_mark(trash):
        """The word "Installed" on a pack's row, giving place to `trash`
        while the row is pointed at or holds the focus."""
        word = Gtk.Label(label=C_('one pack', 'Installed'), xalign=1)
        for css in ('caption', 'dim-label', 'module-row-installed'):
            word.add_css_class(css)
        word.set_can_target(False)
        trash.set_halign(Gtk.Align.END)
        both = Gtk.Overlay(child=trash, valign=Gtk.Align.CENTER)
        both.add_overlay(word)
        both.set_measure_overlay(word, True)
        return both

    def _pulse(self):
        self._progress.pulse()
        return GLib.SOURCE_CONTINUE

    def destroy(self):
        self._cleanup()
        super().destroy()

    def _on_close_request(self, _win):
        self._cleanup()
        return False

    def _cleanup(self):
        if self._closed:
            return
        # Mark closed so the daemon workers' idle callbacks early-return
        # instead of mutating finalized widgets, and stop the pulse.
        self._closed = True
        downloads.unlisten(self._on_job)
        if self._populate_soon is not None:
            GLib.source_remove(self._populate_soon[0])
            self._populate_soon = None
        if self._finished_soon is not None:
            GLib.source_remove(self._finished_soon)
            self._finished_soon = None
        if self._flash_source is not None:
            GLib.source_remove(self._flash_source)
            self._flash_source = None
        for t in self._tabs.values():
            if t.get('scroll_idle'):
                GLib.source_remove(t['scroll_idle'])
                t['scroll_idle'] = 0
        if self in _windows:
            _windows.remove(self)
        if self._pulse_source:
            GLib.source_remove(self._pulse_source)
            self._pulse_source = None
        for widgets in self._job_widgets.values():
            for _label, ring in widgets:
                ring._stop_tick()
        self._job_widgets.clear()
        self._action_rows.clear()
        self._track_buttons.clear()
        self._retry_cb = None

    def _modules_changed(self):
        if self._on_modules_changed:
            self._on_modules_changed()

    # ── SWORD install / update / remove ───────────────────────────────────────

    def _on_install(self, btn, mod, row):
        name = mod['name']
        if mod.get('locked') and not module_store.is_encrypted_module(name):
            # Enciphered module fresh from the catalogue: ask for the key
            # up front rather than letting it install and render garbage.
            self._prompt_cipher_install(btn, mod, row)
            return
        self._ask_if_metered(_size_bytes(mod.get('size')),
                             lambda: self._start_install(name,
                                                         _friendly_name(mod)))

    def _ask_if_metered(self, size, go):
        """Run `go` now, or, on a metered connection and for a download of
        more than 50 MB, once the reader says so."""
        if self._metered_asked or not (
                size and size > updates.METERED_ASK_BYTES
                and updates.metered()):
            go()
            return
        dialog = Adw.AlertDialog()
        dialog.set_heading(_('Download on a Metered Connection?'))
        dialog.set_body(
            _('This download is about {size} MB, and your connection may '
              'charge by the amount used.').format(size=_mb(size)))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('download', _('Download'))
        dialog.set_response_appearance('download',
                                       Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response('cancel')
        dialog.connect('response',
                       lambda _d, r: go() if r == 'download' else None)
        dialog.present(self)

    def _start_install(self, name, title, cipher_key=None):
        def work(_job):
            module_store.install_module(name)
            if cipher_key:
                module_store.set_cipher_key(name, cipher_key)

        self._submit('sword:' + name, title, work,
                     done_text=_('{name} installed').format(name=title))

    def _prompt_cipher_install(self, btn, mod, row):
        dialog = Adw.AlertDialog()
        dialog.set_heading(_('Unlock Module'))
        dialog.set_body(
            _('“{name}” is enciphered. Enter the unlock key from the '
              'publisher to install it.').format(
                name=_friendly_name(mod)))
        entry = Gtk.PasswordEntry()
        entry.set_show_peek_icon(True)
        entry.set_property('placeholder-text',
                           _('Paste the unlock key from the publisher'))
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('install', _('Install'))
        dialog.set_response_appearance('install',
                                       Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('install')
        dialog.set_close_response('cancel')
        # Asked about a metered connection too, once the key is in.
        dialog.connect(
            'response',
            lambda _d, r: self._ask_if_metered(
                _size_bytes(mod.get('size')),
                lambda: self._start_install(
                    mod['name'], _friendly_name(mod),
                    entry.get_text().strip() or None))
            if r == 'install' else None)
        dialog.present(self)

    def _confirm_remove(self, name, friendly, row):
        dialog = Adw.AlertDialog()
        dialog.set_heading(_('Remove module?'))
        dialog.set_body(
            _('“{name}” will be removed from your library. '
              'You can reinstall it from the catalogue later.').format(name=friendly))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('remove', _('Remove'))
        dialog.set_response_appearance('remove',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect(
            'response',
            lambda _d, r: self._start_remove(name, friendly)
            if r == 'remove' else None)
        dialog.present(self)

    def _start_remove(self, name, title):
        self._submit('rm:sword:' + name, title,
                     lambda _job: module_store.remove_module(name),
                     done_text=_('{name} removed').format(name=title))

    # ── Refresh (per tab: every catalogue that feeds it) ─────────────────────

    def _on_refresh(self, tab_id):
        wants_ebible = self._tabs[tab_id]['spec']['ebible']

        def work(job):
            module_store.refresh_source()
            if wants_ebible:
                job.set_phase(_('Downloading eBible catalog…'))
                ebible_bridge.download_catalog_sync()

        self._submit('sword:refresh',
                     _('Downloading module list from CrossWire…'), work,
                     row=False, changes=False)

    # ── Curated pack / database downloads ────────────────────────────────────

    def _pack_download(self, key, name, download):
        """Shared flow for the curated packs and open databases: the row
        shows its bytes. `download(on_progress)` does the work."""
        self._submit(key, name, lambda job: download(job.progress),
                     done_text=_('{name} installed').format(name=name))

    def _on_catena_download(self, _btn):
        # Download and Update alike: the install writes through a temp file
        # and renames atomically, so it overwrites an older pack in place.
        self._pack_download(
            'pack:catena', _('Voices of the Church'),
            lambda p: catena_bridge.download_and_install(on_progress=p))

    def _on_imagery_download(self, _btn):
        # Download and Update alike: the install extracts into a staging
        # directory and swaps it in whole, so an update replaces the old
        # pack rather than merging with it — plates dropped from the sources
        # do not survive as orphans.
        self._ask_if_metered(
            _IMAGERY_BYTES,
            lambda: self._pack_download(
                'pack:imagery', _('Scripture in Art'),
                lambda p: imagery_bridge.download_and_install(on_progress=p)))

    def _on_db_download(self, _btn, source_id):
        src = next((s for s in open_data.get_sources() if s['id'] == source_id), None)
        if src is None:
            return
        self._pack_download(
            'db:' + source_id, src['label'],
            lambda p: open_data.download_source(source_id, on_progress=p))

    def _make_lexicon_pack_row(self):
        row = Adw.ActionRow()
        row.set_title(_('Scholar’s Greek Lexicon'))
        if lexicon_data.is_installed():
            row.set_subtitle(
                _('Abbott-Smith + full Liddell-Scott-Jones — Tyndale House '
                  'data (CC BY)'))
            btn = self._installed_mark(self._trash_button(
                lambda: self._confirm_remove_generic(
                    _('Scholar’s Greek Lexicon'), self._do_lexicon_remove,
                    'pack:lexicon')))
        else:
            row.set_subtitle(
                _('Upgrade Greek definitions to Abbott-Smith, with the full '
                  'Liddell-Scott-Jones one click deeper · ~7 MB download'))
            btn = Gtk.Button(label=_('Download'))
            btn.add_css_class('suggested-action')
            btn.connect('clicked', self._on_lexicon_download)
        btn.set_valign(Gtk.Align.CENTER)
        self._add_actions(row, 'pack:lexicon', btn)
        return row

    def _on_lexicon_download(self, _btn):
        self._pack_download(
            'pack:lexicon', _('Scholar’s Greek Lexicon'),
            lambda p: lexicon_data.download_and_build(on_progress=p))

    def _do_lexicon_remove(self):
        lexicon_data.remove()

    def _make_hebrew_lexicon_row(self):
        name = _('Scholar’s Hebrew Lexicon')
        row = Adw.ActionRow(title=name)
        if hebrew_lexicon.is_installed():
            row.set_subtitle(
                _('Brown-Driver-Briggs in outline — Open Scriptures Hebrew '
                  'Bible Project (CC BY), edited'))
            btn = self._installed_mark(self._trash_button(
                lambda: self._confirm_remove_generic(
                    name, hebrew_lexicon.remove, 'pack:hebrew-lexicon')))
        else:
            row.set_subtitle(
                _('Brown-Driver-Briggs in outline, one click deeper than '
                  'Strong’s · ~1 MB download'))
            btn = Gtk.Button(label=_('Download'))
            btn.add_css_class('suggested-action')
            btn.connect('clicked', lambda _b: self._pack_download(
                'pack:hebrew-lexicon', name,
                lambda p: hebrew_lexicon.download_and_build(on_progress=p)))
        btn.set_valign(Gtk.Align.CENTER)
        self._add_actions(row, 'pack:hebrew-lexicon', btn)
        return row

    def _on_interlinear_download(self, _btn, name):
        label = (_('Interlinear — Hebrew OT')
                 if interlinear_data.is_hebrew(name)
                 else _('Interlinear — Greek NT'))
        self._pack_download(
            'pack:interlinear:' + name, label,
            lambda p: interlinear_data.download_and_build(name,
                                                          on_progress=p))

    def _do_interlinear_remove(self, name):
        interlinear_data.remove(name)

    def _do_catena_remove(self):
        catena_bridge.remove_pack()
        catena_bridge.discard_partial()

    def _do_imagery_remove(self):
        imagery_bridge.remove_pack()
        imagery_bridge.discard_partial()

    def _do_db_remove(self, source_id):
        open_data.remove_source(source_id)

    def _confirm_remove_generic(self, friendly, on_confirm, key):
        """Confirmation dialog for removing a non-SWORD pack/source.
        `on_confirm` does the removal, queued behind any job on the same
        lane: run straight away it could land in the middle of that pack's
        own update, which then put back what the reader had just removed."""
        dialog = Adw.AlertDialog()
        dialog.set_heading(_('Remove?'))
        dialog.set_body(
            _('“{name}” will be removed. You can download it again later.').format(
                name=friendly))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('remove', _('Remove'))
        dialog.set_response_appearance('remove',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect('response',
                       lambda _d, r: self._start_remove_generic(
                           on_confirm, key, friendly)
                       if r == 'remove' else None)
        dialog.present(self)

    def _start_remove_generic(self, remove, key, title):
        self._submit('rm:' + key, title, lambda _job: remove(),
                     done_text=_('{name} removed').format(name=title))

    # ── eBible download / remove ─────────────────────────────────────────────

    # eBible download phase codes → translated status text. The text lives
    # here, not in the (English-free) ebible_bridge backend — same i18n
    # boundary as the search-truncation message.
    _EB_STATUS = {
        'download': N_('Downloading…'),
        # 'USFM' is the file's format: a reader needs only the step.
        'parse': N_('Reading the text…'),
        'save': N_('Saving…'),
    }

    def _on_eb_download(self, _btn, tid, entry):
        title = (entry.get('shortTitle') or tid).strip()
        # Asked before the download, because afterwards everything is installed.
        updating = tid in ebible_bridge.installed_ids()

        def work(job):
            def on_status(code):
                # While the bytes arrive the row counts them; the steps after
                # have no measure, so they are named instead.
                job.set_phase('' if code == 'download'
                              else _(self._EB_STATUS.get(code, code)))
            ebible_bridge.download_translation_sync(tid, entry,
                                                    on_status=on_status)

        # An install announces itself: the row moves to Installed and the
        # button turns into a trash can. An update is an absence (the row
        # leaves the updates group), and an absence is easy to miss on a
        # window the reader was watching. Name what happened.
        self._submit(
            'ebible:' + tid, title, work,
            done_text=(_('{name} updated') if updating
                       else _('{name} installed')).format(name=title),
            then=lambda job: self._flash(job.done_text) if updating else None)

    def _do_eb_remove(self, tid):
        ebible_bridge.remove_translation(tid)

    # ── Import module from file (sideload) ────────────────────────────────────

    def _on_import_clicked(self, _btn):
        dialog = Gtk.FileDialog()
        dialog.set_title(_('Import SWORD Module'))
        zip_filter = Gtk.FileFilter()
        zip_filter.set_name(_('SWORD module (.zip)'))
        zip_filter.add_pattern('*.zip')
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(zip_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(zip_filter)
        dialog.open(self, None, self._on_import_file_chosen)

    def _on_import_file_chosen(self, dialog, result):
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error as err:
            if file_dialog_failed(err):
                alert = Adw.AlertDialog(heading=_('Could not open the file chooser'))
                alert.add_response('ok', _('OK'))
                alert.present(self)
            return
        if gfile is not None:
            path = gfile.get_path()
            if not path:
                self._flash(_('Drop a SWORD module .zip file to import it.'))
                return
            self._load_zip_path(path)

    def _on_file_dropped(self, _target, value, _x, _y):
        path = value.get_path() if isinstance(value, Gio.File) else None
        if not path or not path.lower().endswith('.zip'):
            self._flash(_('Drop a SWORD module .zip file to import it.'))
            return False
        self._load_zip_path(path)
        return True

    def _load_zip_path(self, path):
        state: dict[str, Any] = {}

        def work(_job):
            with open(path, 'rb') as f:
                state['data'] = f.read()
            state['mods'] = module_store.inspect_module_zip(state['data'])

        def then(_job):
            if state.get('mods'):
                self._show_import_sheet(state['mods'], state['data'])

        self._submit('sword:import-read', _('Reading module file…'), work,
                     row=False, changes=False, then=then)

    def _show_import_sheet(self, mods, zip_bytes):
        dialog = Adw.Dialog()
        dialog.set_title(_('Import Module'))
        dialog.set_content_width(440)
        dialog.set_content_height(420)

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda _b: dialog.close())
        header.pack_start(cancel)
        install = Gtk.Button(label=_('Install'))
        install.add_css_class('suggested-action')
        header.pack_end(install)
        tv.add_top_bar(header)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(16)
        box.set_margin_end(16)
        scroller.set_child(box)
        tv.set_content(scroller)

        rows = []  # list of (mod, check, key_entry|None)
        for mod in mods:
            rows.append(self._build_import_row(box, mod))

        def refresh_install_sensitivity(*_a):
            checked = [(m, c, k) for m, c, k in rows if c.get_active()]
            needs_key = any(
                k is not None and not k.get_text().strip()
                for _m, _c, k in checked)
            install.set_sensitive(bool(checked) and not needs_key)
            # Button label matches the action (see the collision table in
            # ROADMAP.md): a single selected module that's already installed
            # reads Update / Reinstall / Replace; anything else is Install.
            if len(checked) == 1:
                verb, _hint, _warn = self._collision_verb(checked[0][0])
                install.set_label(_(verb))
            else:
                install.set_label(_('Install'))

        for mod, check, key_entry in rows:
            check.connect('toggled', refresh_install_sensitivity)
            if key_entry is not None:
                key_entry.connect('changed', refresh_install_sensitivity)
        refresh_install_sensitivity()

        install.connect(
            'clicked',
            lambda _b: self._do_import(zip_bytes, rows, dialog))

        dialog.set_child(tv)
        dialog.present(self)

    def _build_import_row(self, box, mod):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class('card')

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        inner.set_margin_top(12)
        inner.set_margin_bottom(12)
        inner.set_margin_start(12)
        inner.set_margin_end(12)
        card.append(inner)

        check = Gtk.CheckButton()
        check.set_active(True)
        name_lbl = Gtk.Label(label=mod['name'], xalign=0)
        name_lbl.add_css_class('heading')
        check.set_child(name_lbl)
        inner.append(check)

        meta = []
        if mod.get('type'):
            meta.append(mod['type'])
        if mod.get('lang'):
            meta.append(_lang_label(mod['lang']))
        if mod.get('size'):
            meta.append(f"{mod['size'] / (1 << 20):.1f} MB")
        if mod.get('locked'):
            meta.append(_('Locked'))
        if meta:
            sub = Gtk.Label(label=' · '.join(meta), xalign=0, wrap=True)
            sub.add_css_class('dim-label')
            sub.add_css_class('caption')
            sub.set_margin_start(28)
            inner.append(sub)

        if mod.get('description'):
            desc = Gtk.Label(label=mod['description'], xalign=0, wrap=True)
            desc.add_css_class('caption')
            desc.set_margin_start(28)
            inner.append(desc)

        verb, hint, warn = self._collision_verb(mod)
        if hint:
            hint_lbl = Gtk.Label(label=hint, xalign=0, wrap=True)
            hint_lbl.add_css_class('caption')
            hint_lbl.add_css_class('warning' if warn else 'dim-label')
            hint_lbl.set_margin_start(28)
            inner.append(hint_lbl)

        key_entry = None
        if mod.get('locked'):
            key_entry = Gtk.PasswordEntry()
            key_entry.set_show_peek_icon(True)
            key_entry.set_property('placeholder-text', _('Paste the unlock key from the publisher'))
            key_entry.set_margin_start(28)
            key_entry.set_margin_top(4)
            inner.append(key_entry)

        box.append(card)
        return (mod, check, key_entry)

    @staticmethod
    def _collision_verb(mod):
        """Return (verb, subtext, warn) describing install vs installed.
        The verb is an N_-marked msgid — translate with _() at display."""
        if not mod.get('installed'):
            return N_('Install'), '', False
        new_v = mod.get('version', '')
        old_v = mod.get('installed_version', '')
        if not new_v or not old_v:
            # Can't compare meaningfully — treat as a plain reinstall.
            return N_('Reinstall'), _('Already installed'), False
        cmp = module_store.cmp_version(new_v, old_v)
        if cmp > 0:
            return N_('Update'), _('Update from v{old} to v{new}').format(old=old_v, new=new_v), False
        if cmp == 0:
            return N_('Reinstall'), _('Already installed (v{old})').format(old=old_v), False
        return N_('Replace'), _('Replace v{old} with older v{new}').format(old=old_v, new=new_v), True

    def _do_import(self, zip_bytes, rows, dialog):
        selected = [m['name'] for m, c, _k in rows if c.get_active()]
        cipher_keys = {
            m['name']: k.get_text().strip()
            for m, c, k in rows
            if c.get_active() and k is not None and k.get_text().strip()
        }
        if not selected:
            return
        label = (selected[0] if len(selected) == 1
                 else ngettext('{n} module', '{n} modules',
                               len(selected)).format(n=len(selected)))

        self._submit(
            'sword:import', _('Installing {label}…').format(label=label),
            lambda _job: module_store.install_module_from_zip(
                zip_bytes, selected, cipher_keys),
            row=False)
        dialog.close()
