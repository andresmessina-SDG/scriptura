import json
import logging
import math
import os
import threading
from typing import Any

import paths

_log = logging.getLogger('scriptura.settings')

# Resolved at import time; paths.settings_path() migrates the legacy
# in-tree settings.json on first call if it exists.
_FILE: str = paths.settings_path()
_defaults: dict[str, Any] = {
    'font_size':          12.5,
    'font_family':        'serif',
    'line_spacing':       1.5,
    'font_bold':          False,
    'font_justify':       False,
    # Tracking, as a fraction of the type size, so it survives a size
    # change — 0.06 stays 0.06 whether the reader is at 10pt or 20pt.
    # Widening letter spacing is the best-replicating readability lever in
    # the dyslexia literature, better than any special face. 0 = the
    # font's own metrics, which is what most readers should stay on.
    'letter_spacing':     0.0,
    # ~66 characters per line at the default face/size (measured: 720px
    # ran ~90 CPL, well past the 45–75 readability band).
    'reading_width':      540,
    # The face the journal and sermon sheets are set in — one of
    # writing_page.WRITING_FONTS. Newsreader is what the sheet was
    # designed in, so it is what a reader who never opens the menu keeps.
    'writing_font':       'Newsreader',
    # Advanced typography (Appearance ▸ Advanced). Five of the Advanced
    # toggles ship on — section headings, small caps, the coloured drop cap,
    # hover preview and spoken readings — and every other one ships off.
    'smallcaps_divine':   True,
    'oldstyle_numerals':  False,
    'poetry_flush':       False,
    'colored_dropcap':    True,
    # None = the scheme-aware gold default (illuminated-initial
    # tradition); a hex string is a user-chosen custom colour.
    'dropcap_color':      None,
    # The page's share of the height above the open lexicon.
    'lexicon_split':      0.667,
    # Appearance ▸ Advanced: dwell over a Strong's word peeks its gloss
    # (no click).
    'hover_preview':      True,
    # Translator-footnote markers in the reading text (the f* header
    # toggle). On by default — markers only appear where notes exist, and
    # the toggle disables on modules that can't show any.
    'show_footnotes':     True,
    # The Gospel harmony's fourfold sign in the margin (the header's
    # reading tools). Off until the reader turns it on.
    'show_harmony':       False,
    # The small creeds mark beside a verse whose words a creed uses
    # (Preferences ▸ Reading Aids). On by default; it is a quiet cue.
    'show_creed_marks':   True,
    # The bookmarks list: 'newest' first, or in 'bible' order.
    'bookmark_order':     'newest',
    # Publisher section headings ("The Baptism of Jesus"). SWORD hands
    # these over as entry attributes rather than in the verse text, so
    # they were silently dropped until DR4. A reading convention, not a
    # taste option — on by default. Modules without the data show none.
    'show_headings':      True,
    # Scroll-driven rule beside the sense-unit you are reading. Opt-in
    # taste, so off by default — and it is the one element that changes
    # on screen without the reader doing anything (GUIDANCE §9).
    'mark_current_unit':  False,
    # Quiet the rest of the page while you read one sense-unit — the
    # same scroll-driven unit the rule marks, painted rather than
    # retagged. Opt-in taste, off by default.
    'focus_current_unit': False,
    # UI language. None follows the desktop, which is what most readers
    # want and never have to think about; a code ('en', 'es') overrides it
    # for readers whose desktop is in a language they do not read the app
    # in. Only codes with an installed catalogue are ever offered.
    'ui_language':        None,
    # Cross-reference bar on verse click (the ※ toggle in the header's
    # Reading-tools cluster). On by default; off keeps the reading surface
    # fully minimal — verse clicks stop summoning the bar.
    'show_crossrefs':     True,
    # Which set the cross-reference bar shows ('openbible', 'tsk', 'ubs',
    # 'thompson'), picked from its caption. None: OpenBible if downloaded,
    # else TSK, as before there was a choice.
    'crossref_set':       None,
    # Appearance ▸ Advanced: follow GNOME Night Light and warm/dim the
    # reading paper in step with the screen (tone only — the text never
    # moves). Off by default: the paper changing on its own must be an
    # explicit choice.
    'evening_paper':      False,
    'text_color_light':   None,
    'text_color_dark':    None,
    'text_color_default': None,
    # Reading-surface "paper" colour, per active scheme. None = the built-in
    # default surface (warm paper in light, @view_bg_color in dark).
    'reading_bg_light':   None,
    'reading_bg_dark':    None,
    'reading_bg_default': None,
    'color_scheme':       'default',
    'window_width':       1100,
    'window_height':      700,
    'window_maximized':   False,
    'last_book':          None,
    'last_chapter':       None,
    'pane1_module':       None,
    'pane2_module':       None,
    'split_pane_mode':    True,
    'recent_passages':    [],
    # Per-pane dict: {module_name: last-read TreeKey path}. Keeps the
    # user's place across module switches and app restarts so genbooks
    # don't always re-open at the first entry.
    'pane1_genbook_entries': {},
    'pane2_genbook_entries': {},
    # First-run discoverability. Contextual hints fire once each; the keys of
    # hints already shown are recorded here so they never repeat. tips_enabled
    # is the master switch (toggled from the Tips & Gestures dialog).
    'tips_enabled':       True,
    'hints_seen':         [],
    # The Today landing page at launch (once per session; Esc or any action
    # dismisses it). Off = straight to the reading surface, which is the
    # default: the first thing a reader meets should be Scripture and its
    # commentary, not a dashboard in front of them. Opt in from the menu.
    'open_to_today':      False,
    # Appearance ▸ Advanced: offer the spoken readings (Spurgeon's morning &
    # evening, the psalm read aloud, the day's reading on Today) where there is
    # a recording. On by default — the controls only ever appear where audio exists;
    # off withdraws them entirely for readers who want none.
    'show_audio':         True,
    # Compare shows the Bibles in the language being read; this adds every
    # other language. Off by default (decided 2026-09-24): a compare reads
    # within one language, and the switch sits in the compare popover.
    'compare_other_languages': False,
    # Presentation: how the slides look, the size over or under the one that
    # fits (in steps), the screen they go to (None: the other one, 'this':
    # never another), and the order of service last open.
    'present_look':       'paper',
    'present_font':       'Newsreader',
    'present_bold':       False,
    'present_numbers':    True,
    'present_one_verse':  False,
    'present_size':       0,
    'present_screen':     None,
    'present_order':      None,
    'present_fade':       True,
    'present_wait':       '',
    # A phone connected to the presentation, so that it is let back in when
    # the window or the app was closed by mistake: `pulpit` says for how long.
    'present_phone':      {},
    # Where the service is while it is on the screen, and nothing once it has
    # ended: what is here at a start was cut short.
    'present_place':      {},
    'song_licence':       '',
    # The Bible Family Tree's view: 'family' (the drawing, the default),
    # 'line' or 'read'; and whether the Family shows as an outline list.
    'family_tree_view':   'family',
    'family_tree_outline': False,
    # The margin notes: None until the reader chooses, and then they show
    # where the pane has room for them.
    'family_tree_notes': None,
    # The installed texts with an update, as the Module Manager last found
    # them ('sword:NAME', 'ebible:ID', 'pack:…'): the menu's dot and the
    # module picker's line read it (updates.py).
    'module_updates': [],
    # Whether the Family opens with the root (the Bibles before 1611) open;
    # folded by default, so the first screen is the Bibles read now.
    'family_tree_root_open': False,
    # The Family's arrangement: 'family' (lanes) or 'line' (by literalness).
    'family_tree_arrangement': 'family',
    # How large the Family is drawn, as a multiple of its own size.
    'family_tree_zoom':   1.0,
    # The Book of Generations: the chart whose page was last shown.
    'genealogy_page': 'whole',
    # Scripture in Stone: the image of the object being read; '' at the front.
    'stone_place': '',
    # The Creeds: the creed last shown ('apostles', 'nicene', 'chalcedon',
    # 'athanasian'),
    # and its text: 'en' (the 1662 English) or 'orig' (the Greek or Latin).
    'creeds_tab': 'apostles',
    # The dictionary whose tab was last chosen in the word popover.
    'dictionary_last': '',
    'creeds_text': 'en',
    # The harmony: the section last shown, and the lens ('robertson' or
    # 'eusebius').
    'harmony_section': '',
    'harmony_lens': 'robertson',
    # Read the difference: the Bibles installed ('installed', decided
    # 2026-09-25) or every one, the rest offering their install ('all').
    'family_read_rows': 'installed',
    # Read the difference fades the words each Bible shares with the one
    # above it (on by default, 2026-09-25).
    'family_read_marks': True,
    # Its Greek or Hebrew, word by word, open above the Bibles.
    'family_read_original': False,
    # How fast the spoken chapter is read, as a multiple of the narrator's own
    # pace. Stored for the app rather than per chapter: a reader following the
    # text has found the speed they read at, not the speed for John 3. Souer
    # narrates near 150 words a minute and silent reading runs faster, so
    # reading along at a fixed 1x means being dragged.
    'reading_rate':       1.0,
    # The reader's tradition, for the Today page: None (the ecumenical
    # default — silent), 'baptist' (the Lord's Day and the 1695 catechism,
    # no church year — see catechism.py), or a liturgical calendar for the
    # church-year line: 'anglican', 'roman', 'orthodox' (New Calendar) or
    # 'orthodox_old' (Julian — see church_year.py for what each means).
    'church_calendar':    None,
    # ISO date the Baptist tradition was chosen: its catechism's first week.
    'catechism_start':    None,
}
_cache: dict[str, Any] | None = None
_load_failed: bool = False  # Flipped if an existing file failed to parse.


def load_failed() -> bool:
    if _cache is None:
        _load()
    return _load_failed


def _load() -> None:
    global _cache, _load_failed
    if not os.path.exists(_FILE):
        _cache = {}
        return
    try:
        with open(_FILE, encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError('settings.json is not an object')
        _cache = data
    except OSError:
        _log.exception('load failed, using defaults')
        _cache = {}
        _load_failed = True
        paths.unread.add(_FILE)
    except paths.UNPARSEABLE:
        _log.exception('load failed, using defaults')
        _cache = {}
        _load_failed = True
        paths.quarantine_unreadable(_FILE)


# ── Debounced save ───────────────────────────────────────────────────────────
# Writes used to fire on every put(), which under bursts (Ctrl+scroll font
# adjustment, recent_passages on every navigation) meant many small full-file
# rewrites in quick succession. The debounce coalesces a burst into a single
# write 500ms after the last put. flush() forces an immediate synchronous
# write — called from close-request so nothing is lost on exit.

_SAVE_DEBOUNCE_S: float = 0.5
_save_timer: threading.Timer | None = None
_save_lock = threading.Lock()
_write_lock = threading.Lock()


def _save_now() -> None:
    """Synchronous write. Snapshots _cache under the lock to avoid the
    'dictionary changed size during iteration' race if a put() lands
    mid-serialise. Atomic write — see annotations.py for the rationale."""
    # A timer already writing cannot be cancelled by flush(). Serialize the
    # snapshot and write together, so it cannot overwrite the final save or
    # keep writing into the same .tmp after flush() has renamed it.
    with _write_lock:
        with _save_lock:
            snapshot = dict(_cache) if _cache is not None else {}
        tmp = _FILE + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(snapshot, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            paths.set_aside_unread(_FILE)
            os.replace(tmp, _FILE)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            _log.exception('save failed')


def _on_debounce_fire() -> None:
    global _save_timer
    with _save_lock:
        _save_timer = None
    _save_now()


def _schedule_save() -> None:
    global _save_timer
    with _save_lock:
        if _save_timer is not None:
            _save_timer.cancel()
        _save_timer = threading.Timer(_SAVE_DEBOUNCE_S, _on_debounce_fire)
        _save_timer.daemon = True
        _save_timer.start()


def flush() -> None:
    """Cancel any pending debounce timer and write synchronously. Call
    this from close-request before the process exits — otherwise a recent
    put() may still be waiting for its debounce window when the GLib loop
    stops, and the change is lost."""
    global _save_timer
    with _save_lock:
        if _save_timer is not None:
            _save_timer.cancel()
            _save_timer = None
    _save_now()


def _fits(value: Any, default: Any) -> bool:
    """Whether a stored value has the type the default shows.

    The app writes settings.json in those types, but a file edited by hand
    can hold anything, and a paper name in place of a colour once stopped
    the window being built. A wrong-typed value reads as unset. Where the
    default is None nothing is known about the type and the reader must
    cope, as it must with an unset key."""
    if default is None:
        return True
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, float):
        return (isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value))
    return type(value) is type(default)


def default(key: str) -> Any:
    return _defaults.get(key)


def get(key: str) -> Any:
    if _cache is None:
        _load()
    assert _cache is not None  # _load() always assigns
    default = _defaults.get(key)
    if key not in _cache:
        return default
    value = _cache[key]
    return value if _fits(value, default) else default


def put(key: str, value: Any) -> None:
    if _cache is None:
        _load()
    assert _cache is not None
    with _save_lock:
        _cache[key] = value
    _schedule_save()
