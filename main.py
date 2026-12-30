import gc
import gettext
import locale
import logging
import os
import signal
import sys
from urllib.parse import unquote
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GLibUnix', '2.0')
from gi.repository import Gtk, Adw, Gdk, Gio, GLib, GLibUnix


APP_ID = 'io.github.andresmessina_SDG.Scriptura'
# gettext domain — must match i18n.gettext('scriptura') in po/meson.build and
# the installed scriptura.mo, or translations won't load.
GETTEXT_DOMAIN = 'scriptura'


def _setup_logging():
    """Configure the 'scriptura' logger tree. Users debugging SWORD or
    persistence issues can crank verbosity with SCRIPTURA_LOG_LEVEL=DEBUG."""
    level_name = os.environ.get('SCRIPTURA_LOG_LEVEL', 'WARNING').upper()
    level = getattr(logging, level_name, logging.WARNING)
    root = logging.getLogger('scriptura')
    root.setLevel(level)
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter('%(name)s [%(levelname)s] %(message)s'))
        root.addHandler(handler)
    root.propagate = False


_setup_logging()


def _setup_gettext():
    """Bind the app's gettext domain for the whole process. localedir is resolved
    relative to this file (installed at {prefix}/share/scriptura/, locale at
    {prefix}/share/locale — same __file__-relative trick as the icon search
    path). A missing localedir is fine: gettext falls back to the untranslated
    strings. Done before importing the UI so module-level strings translate."""
    import i18n
    localedir = i18n.localedir()
    # A reader's chosen UI language, when they have overridden the desktop.
    # LANGUAGE is the GNU gettext override and outranks LC_MESSAGES, so it
    # steers the catalogue while leaving dates, numbers and sorting on the
    # desktop's locale — which is what a Spanish reader on an English system
    # actually wants. Must be set before the domain is bound below: gettext
    # resolves the catalogue once, at install time.
    try:
        import settings
        chosen = settings.get('ui_language')
    except Exception:
        chosen = None
    # A hand-edited file can hold anything here; only a code is a language.
    if chosen and isinstance(chosen, str):
        os.environ['LANGUAGE'] = chosen
    try:
        locale.setlocale(locale.LC_ALL, '')
        locale.bindtextdomain(GETTEXT_DOMAIN, localedir)
        locale.textdomain(GETTEXT_DOMAIN)
    except (locale.Error, AttributeError):
        pass
    # Bind the domain for the gettext module's own functions too. Every
    # module translates through i18n's `_`, `ngettext`, `C_` and
    # `book_label`; nothing is installed into builtins.
    gettext.bindtextdomain(GETTEXT_DOMAIN, localedir)
    gettext.textdomain(GETTEXT_DOMAIN)


_setup_gettext()

import backup  # noqa: E402
import mpris  # noqa: E402
import search_provider  # noqa: E402


def _bible_window():
    cls = globals().get('BibleWindow')
    if cls is None:
        from window import BibleWindow as cls
        globals()['BibleWindow'] = cls
    return cls


def __getattr__(name):
    if name == 'BibleWindow':
        return _bible_window()
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def _parse_bible_uri(uri):
    """Extract a reference string from a bible: URI. Supports both
    URL-encoded space (`bible:John%203:16`) and the casual `+` form
    (`bible:John+3:16`). Returns the reference string or None."""
    if not uri.startswith('bible:'):
        return None
    # Gio.File rewrites `bible:John+3:16` as `bible:///John+3:16`, which is
    # the form a link handed on to the open window arrives in.
    body = uri[len('bible:'):].lstrip('/')
    if not body:
        return None
    return unquote(body).replace('+', ' ').strip() or None


def _register_icon_search_path():
    """Add our `data/icons/` directory to the default icon theme search
    path so GTK finds the bundled app icon (otherwise the About dialog
    and any other icon lookups fall back to GNOME's generic placeholder).

    In a Flatpak install the icon ends up under /app/share/icons/...
    and is picked up automatically, so this only matters for development
    / direct-source runs."""
    here = os.path.dirname(os.path.abspath(__file__))
    icons_dir = os.path.join(here, 'data', 'icons')
    if not os.path.isdir(icons_dir):
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    theme = Gtk.IconTheme.get_for_display(display)
    theme.add_search_path(icons_dir)


# The icon set the app is drawn against. Every desktop resolves a name like
# `starred-symbolic` out of whatever theme the user runs, so the same button
# is a flat glyph on one machine and a coloured cartoon on the next. Pinning
# one set is the only way the app looks like itself everywhere.
_PINNED_ICON_THEME = 'Adwaita'

# ...except these. Window controls belong to the desktop, not to us: a KDE
# reader should close this window with the button every other window on
# their screen has. They are the one part of the chrome the platform owns.
_PLATFORM_ICONS = (
    'window-close-symbolic', 'window-minimize-symbolic',
    'window-maximize-symbolic', 'window-restore-symbolic',
)

# The generated theme's name. It holds nothing but the platform icons above
# and inherits the pinned set for everything else, so lookup order is
# ours → Adwaita → hicolor (where our own scriptura-* icons live).
_OVERLAY_THEME = 'ScripturaIcons'

_INDEX_THEME = """[Icon Theme]
Name={name}
Comment=Window controls from the desktop; every other icon from {pinned}
Inherits={pinned},hicolor
Directories=scalable/actions,16x16/actions

[scalable/actions]
Context=Actions
Size=16
MinSize=8
MaxSize=512
Type=Scalable

[16x16/actions]
Context=Actions
Size=16
Type=Fixed
"""


def _build_icon_overlay(theme, source_theme):
    """Write a theme holding the desktop's window controls and nothing else.

    Returns the directory to prepend to the search path, or None when there
    is nothing to carry over (the desktop already runs the pinned set, or
    its controls could not be read).

    The copy is what makes the exception possible: a resource path and a
    plain search path both LOSE to the active theme — measured — so the
    only lookup that can win is a theme that comes first and inherits the
    rest. It must not be named after the pinned theme either: the first
    index.theme found defines that theme's whole directory list, so an
    overlay called Adwaita would truncate Adwaita to whatever it declares.
    """
    import shutil
    from paths import cache_dir
    root = os.path.join(cache_dir(), 'icon-overlay')
    dest = os.path.join(root, _OVERLAY_THEME)
    carried = []
    try:
        # Resolve against the desktop's own theme, before anything is pinned.
        for name in _PLATFORM_ICONS:
            paintable = theme.lookup_icon(
                name, None, 16, 1, Gtk.TextDirection.NONE, 0)
            gfile = paintable.get_file() if paintable else None
            path = gfile.get_path() if gfile else None
            if not path or not os.path.isfile(path):
                continue          # only in a resource, or absent — let it fall
            ext = os.path.splitext(path)[1].lower()
            if ext not in ('.svg', '.png'):
                continue
            sub = 'scalable/actions' if ext == '.svg' else '16x16/actions'
            out_dir = os.path.join(dest, sub)
            os.makedirs(out_dir, exist_ok=True)
            shutil.copyfile(path, os.path.join(out_dir, name + ext))
            carried.append(name)
        if not carried:
            return None
        with open(os.path.join(dest, 'index.theme'), 'w', encoding='utf-8') as f:
            f.write(_INDEX_THEME.format(name=_OVERLAY_THEME,
                                        pinned=_PINNED_ICON_THEME))
    except OSError:
        logging.getLogger('scriptura.icons').exception(
            'could not build the icon overlay from %s', source_theme)
        return None
    return root


_repinning = False


def _pin_icon_theme(*_args):
    """Draw every icon from one set, except the ones the desktop owns.

    Without this the app's iconography is whatever theme the reader
    happens to run — the same toolbar reads as clean line art on one
    machine and as colour cartoons on another. Pinning covers GTK's own
    lookups too (dropdown arrows, entry clear buttons), which renaming our
    icons could never reach.

    Also runs whenever the desktop pushes a new icon theme: that value
    overwrites ours, so without re-pinning a mid-session theme change
    quietly undoes all of this.
    """
    global _repinning
    display = Gdk.Display.get_default()
    gtk_settings = Gtk.Settings.get_default()
    if display is None or gtk_settings is None or _repinning:
        return
    desktop_theme = gtk_settings.get_property('gtk-icon-theme-name')
    if desktop_theme in (_OVERLAY_THEME, _PINNED_ICON_THEME):
        # Already pinned, or the desktop runs the pinned set anyway — which
        # is the usual case inside the Flatpak, where the runtime ships it
        # and the host's theme is not visible at all.
        _watch_icon_theme(gtk_settings)
        return
    theme = Gtk.IconTheme.get_for_display(display)
    overlay = _build_icon_overlay(theme, desktop_theme)
    _repinning = True
    try:
        if overlay is None:
            # Nothing to preserve — pin the set directly. The window
            # controls come from it too, which is the honest outcome when
            # the desktop's own could not be read.
            gtk_settings.set_property('gtk-icon-theme-name',
                                      _PINNED_ICON_THEME)
        else:
            if overlay not in theme.get_search_path():
                theme.set_search_path(
                    [overlay] + list(theme.get_search_path()))
            gtk_settings.set_property('gtk-icon-theme-name', _OVERLAY_THEME)
    finally:
        _repinning = False
    _watch_icon_theme(gtk_settings)


def _watch_icon_theme(gtk_settings):
    if getattr(gtk_settings, '_scriptura_icon_watch', False):
        return
    gtk_settings._scriptura_icon_watch = True
    gtk_settings.connect('notify::gtk-icon-theme-name', _pin_icon_theme)


def _strip_icon(layout):
    """`gtk-decoration-layout` with the app icon taken out.

    Buttons are comma-separated, the two sides split by a colon; the side
    and order of the rest stay as the desktop set them.
    """
    sides = [','.join(b for b in side.split(',') if b.strip() != 'icon')
             for side in layout.split(':')]
    return ':'.join(sides)


def _drop_headerbar_icon(*_args):
    """Keep the desktop's window controls, but not its app icon.

    KDE's default layout is `icon:minimize,maximize,close`, which puts the
    full-colour app icon at the far left of every header bar: the one
    colour element in chrome that is otherwise ink on paper. The icon is
    not a control, so dropping it does not touch what the platform owns.

    The watch covers a desktop that adds the icon later. Once the app has
    set the layout, though, GTK stops passing on the desktop's changes to it
    (measured under mutter: set ':close', the desktop asked for
    'close:minimize', GTK kept ':close'). So on KDE, where the icon is there
    from the start, a reader who rearranges the buttons sees it at the next
    launch.
    """
    gtk_settings = Gtk.Settings.get_default()
    if gtk_settings is None:
        return
    layout = gtk_settings.get_property('gtk-decoration-layout') or ''
    stripped = _strip_icon(layout)
    if stripped != layout:
        gtk_settings.set_property('gtk-decoration-layout', stripped)
    if not getattr(gtk_settings, '_scriptura_layout_watch', False):
        gtk_settings._scriptura_layout_watch = True
        gtk_settings.connect('notify::gtk-decoration-layout',
                             _drop_headerbar_icon)


def _apply_manual_font_rendering():
    """Pin GTK to MANUAL font rendering (classic integer-hinted glyph
    placement) instead of the AUTOMATIC mode's fractional vertical
    positioning. The automatic path feeds fractional glyph rects into GSK's
    shared GPU glyph-atlas cache, which shaves the top row off caps and
    ascenders at certain font sizes on every GPU renderer (gl/ngl/vulkan).
    MANUAL sidesteps that while keeping GPU acceleration. Needs a display, so
    it is called from activate/open, not at import. Since GTK 4.16."""
    settings = Gtk.Settings.get_default()
    if settings is None:
        return
    try:
        settings.set_property('gtk-font-rendering', Gtk.FontRendering.MANUAL)
    except (AttributeError, TypeError):
        pass  # older GTK without the enum/property — nothing to pin, no harm


def _scan_argv_for_bible_uri():
    """Return the first bible: ref found in sys.argv, or None.

    Custom URI schemes don't always round-trip cleanly through
    Gio.File.get_uri() — `Gio.File.new_for_uri('bible:John+3:16')`
    may interpret the colon as a path separator and mangle the URI.
    Scanning argv directly is the reliable path: when xdg-open
    launches us via the desktop file, the URI lands here verbatim."""
    for arg in sys.argv[1:]:
        ref = _parse_bible_uri(arg)
        if ref:
            return ref
    return None


class BibleApp(Adw.Application):
    def __init__(self, unique=False):
        # The launcher asks for one copy of the app. Each copy holds the
        # reader's notes, journal and sermons in memory and rewrites the
        # whole file on save, so two copies erase each other's work; a
        # second launch or a clicked `bible:` link goes to the open window
        # instead. Left off by default so the verify tools, which build
        # the app beside whatever copy the reader has open, keep their own.
        flags = Gio.ApplicationFlags.HANDLES_OPEN
        if not unique:
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        # Parsed from argv at init time — applies to both the activate
        # path (no URI args) and the open path (URI args, where Gio may
        # still mangle the URI through Gio.File.get_uri()). Spent on the
        # first window: a link sent on later by another launch arrives
        # through `files`, not through this process's argv.
        self._argv_ref = _scan_argv_for_bible_uri()
        self.connect('activate', self._on_activate)
        self.connect('open', self._on_open)
        # Gives the desktop's media bus something to raise and to quit. It
        # opens no connection: the bus is only reached once a reading is
        # actually playing.
        mpris.attach(self)
        self._search_provider = search_provider.SearchProvider(self)

    def do_dbus_register(self, connection, object_path):
        self._search_provider.register(connection)
        return Adw.Application.do_dbus_register(self, connection, object_path)

    def do_dbus_unregister(self, connection, object_path):
        self._search_provider.unregister(connection)
        Adw.Application.do_dbus_unregister(self, connection, object_path)

    def _raise_open_window(self, ref=None):
        """Bring the open window forward, moved to `ref` when one was sent.
        Returns False when there is no window yet."""
        windows = self.get_windows()
        if not windows:
            return False
        win_cls = _bible_window()
        main_win = next(
            (w for w in windows if isinstance(w, win_cls)), None)
        if main_win is None:
            windows[0].present()        # still on the welcome window
            return True
        if ref:
            main_win.open_reference(ref)
        main_win.present()
        return True

    def _on_activate(self, app):
        if self._raise_open_window():
            return
        import gtk_utils
        from styles import load_app_css
        _register_icon_search_path()
        _pin_icon_theme()
        _drop_headerbar_icon()
        _apply_manual_font_rendering()
        load_app_css()
        self._present_main_or_welcome(app, startup_ref=self._argv_ref)
        # After a window exists: GTK registers a widget's signals only once
        # the first widget is made, and the guard hooks one of them.
        gtk_utils.keep_popover_arrows_on_body()

    def _on_open(self, app, files, _n_files, _hint):
        """Fired when invoked with a URI (e.g. `bible:John+3:16`).
        We prefer the argv-derived ref because Gio.File may not
        preserve custom URI schemes; fall back to Gio.File only if
        argv didn't yield a ref."""
        ref = self._argv_ref
        self._argv_ref = None
        if not ref:
            for f in files:
                ref = _parse_bible_uri(f.get_uri())
                if ref:
                    break
        if self._raise_open_window(ref):
            return
        import gtk_utils
        from styles import load_app_css
        _register_icon_search_path()
        _pin_icon_theme()
        _drop_headerbar_icon()
        _apply_manual_font_rendering()
        load_app_css()
        self._present_main_or_welcome(app, startup_ref=ref)
        gtk_utils.keep_popover_arrows_on_body()

    def _present_main_or_welcome(self, app, startup_ref=None):
        import sword_bridge
        import ebible_bridge
        # BIBLE_READER_FORCE_WELCOME=1 forces the welcome window even
        # when modules exist — useful for testing on systems with
        # /usr/share/sword/ modules that can't be removed without sudo.
        force_welcome = bool(os.environ.get('BIBLE_READER_FORCE_WELCOME'))
        # Cheap probe — avoids paying SWMgr() init before first paint.
        # The first BiblePane render does the real SWORD load.
        has_modules = bool(sword_bridge.has_any_module()
                           or ebible_bridge.module_names())
        if has_modules and not force_welcome:
            _bible_window()(application=app, startup_ref=startup_ref).present()
            return
        # Welcome flow: a bible: URI without installed modules is ignored
        # (no place to navigate to until at least one Bible is installed).
        from welcome import WelcomeWindow
        WelcomeWindow(
            application=app,
            on_ready=lambda: _bible_window()(application=app).present(),
        ).present()


# Whether to start again once this run has finished. Kept in the
# environment rather than in a module global on purpose: run as
# `python main.py`, this file exists TWICE — as `__main__` and as the
# `main` that window.py imports — so a global set through one copy is
# invisible to the `main()` running in the other, and the app would quit
# without ever coming back. The environment belongs to the process, not
# to a module object. (The installed launcher imports main, so there it
# is one copy and a global would have worked; that is luck, not design.)
_RELAUNCH_ENV = 'SCRIPTURA_RELAUNCH'


def request_relaunch():
    """Ask for the app to start again once this run has finished.

    Used by the language picker: a running window cannot change language,
    because every string on it was translated when its widget was built.
    """
    os.environ[_RELAUNCH_ENV] = '1'


def relaunch_requested():
    return bool(os.environ.get(_RELAUNCH_ENV))


#: How often a running app asks for the day's copy. The copy is written
#: once a day whatever the answer, so this only sets how long after midnight
#: an app left open makes it.
_DAILY_TICK_S = 3600


def _daily_tick(app):
    backup.daily_copy()
    for win in app.get_windows():
        if hasattr(win, 'turn_day'):
            win.turn_day()
    return GLib.SOURCE_CONTINUE


def _on_session_end(app):
    """SIGTERM, SIGHUP or SIGINT: the session is ending the process.

    Close the windows first, because close-request is where the editors
    write what they still hold and the main window records its session; a
    bare exit would lose up to the autosave delay of typing. Bypass any
    mid-download prompt so close-request always reaches its flushes. Then quit.
    """
    for win in app.get_windows():
        win._quit_anyway = True
        win.close()
    app.quit()
    return GLib.SOURCE_REMOVE


def _listen_for_session_end(app):
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        GLibUnix.signal_add(GLib.PRIORITY_HIGH, sig, _on_session_end, app)


_GC_TICK_MS = 1000


def _collect_on_main_thread():
    """Python's own collection rule, run where GTK may be touched.

    Left automatic, the cycle collector runs in whichever thread allocates
    past the threshold, often a search or fetch worker, and a widget whose
    last reference sat in a cycle is then freed there. GTK is not safe off
    the main thread: a text view freed on a worker while the main loop ran
    its layout idle crashed the app in random use."""
    counts, limits = gc.get_count(), gc.get_threshold()
    gen = max((g for g in range(3) if counts[g] > limits[g]), default=-1)
    if gen >= 0:
        gc.collect(gen)
    return GLib.SOURCE_CONTINUE


def _on_startup(app):
    # Before any window exists, so no widget is ever collected elsewhere.
    gc.disable()
    GLib.timeout_add(_GC_TICK_MS, _collect_on_main_thread)
    # `startup` fires only in the copy that owns the window, never in a
    # launch that hands off to it, and before any store is changed.
    backup.daily_copy()
    # An app left open for a week made no copy after its first day.
    GLib.timeout_add_seconds(_DAILY_TICK_S, _daily_tick, app)
    # Install the urllib User-Agent on idle after first paint: importing
    # urllib.request + http.client + ssl costs ~20-25ms, and nothing touches
    # the network before the window is up.
    GLib.idle_add(lambda: (_name_ourselves_to_hosts(), GLib.SOURCE_REMOVE)[1])
    # Started by the desktop's search, with no window: stay up between
    # keystrokes, then quit once the reader has stopped typing.
    if app.get_flags() & Gio.ApplicationFlags.IS_SERVICE:
        app.set_inactivity_timeout(10000)


def _name_ourselves_to_hosts():
    """Send Scriptura's User-Agent on every request that sets none.

    urllib otherwise says `Python-urllib/3.x`, which tells a host nothing
    about who is asking and which eBible refuses outright. Installing it once
    here covers every fetch in the app, the ones written since included."""
    import urllib.request
    from _version import USER_AGENT
    opener = urllib.request.build_opener()
    opener.addheaders = [('User-Agent', USER_AGENT)]
    urllib.request.install_opener(opener)


def _add_font_dir(directory: str) -> set[str]:
    """Give Fontconfig a directory of the app's own fonts; returns the files
    it found there, by its scan or the one it kept."""
    import ctypes

    class FontSet(ctypes.Structure):
        _fields_ = [('count', ctypes.c_int), ('room', ctypes.c_int),
                    ('fonts', ctypes.POINTER(ctypes.c_void_p))]
    try:
        fc = ctypes.CDLL('libfontconfig.so.1')
        fc.FcConfigAppFontAddDir.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        fc.FcConfigGetFonts.argtypes = [ctypes.c_void_p, ctypes.c_int]
        fc.FcConfigGetFonts.restype = ctypes.POINTER(FontSet)
        fc.FcPatternGetString.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
            ctypes.POINTER(ctypes.c_char_p)]
        fc.FcConfigAppFontAddDir(None, os.fsencode(directory))
        found = fc.FcConfigGetFonts(None, 1)        # 1: the application's
    except (OSError, AttributeError):
        return set()
    files, name = set(), ctypes.c_char_p()
    for i in range(found.contents.count if found else 0):
        if fc.FcPatternGetString(found.contents.fonts[i], b'file', 0,
                                 ctypes.byref(name)) == 0 and name.value:
            files.add(os.fsdecode(name.value))
    return files


def _register_bundled_fonts():
    """Load our font files before GTK builds the window and its font list.

    Flatpak gives directories a zero mtime. A cached /app/share/fonts can
    retain the previous release's subdirectory list even when the new font
    directory carries a version. Naming that directory to Fontconfig bypasses
    the parent cache, and keeps a scan of the fonts from one start to the
    next. Pango can only take them file by file, reading each one through:
    0.2 s at every start, so that is for those a stale scan leaves out.
    """
    from pathlib import Path
    gi.require_version('PangoCairo', '1.0')
    from gi.repository import PangoCairo
    from _version import __version__

    here = Path(__file__).resolve().parent
    fonts = here / 'data' / 'fonts'
    if not fonts.is_dir():
        fonts = here.parent / 'fonts' / f'scriptura-{__version__}'
    known = _add_font_dir(str(fonts))
    paths = [path for path in sorted(fonts.glob('*'))
             if path.suffix.lower() in {'.ttf', '.otf'}
             and str(path) not in known]
    if not paths:
        return
    font_map = PangoCairo.FontMap.get_default()
    register = getattr(font_map, 'add_font_file', None)
    log = logging.getLogger('scriptura.fonts')
    if register is None:
        log.warning('Loading bundled fonts directly requires Pango 1.56 or newer')
        return
    for path in paths:
        try:
            if not register(str(path)):
                log.warning('Could not load bundled font %s', path.name)
        except GLib.Error as error:
            log.warning('Could not load bundled font %s: %s', path.name, error)


def main():
    _register_bundled_fonts()
    app = BibleApp(unique=True)
    app.connect('startup', _on_startup)
    _listen_for_session_end(app)
    # argv carries `--gapplication-service` when the desktop's search starts
    # the app, and a `bible:` link to hand on to a copy already open.
    app.run(sys.argv)
    # Re-exec here rather than from the button's handler: by now
    # GApplication has shut down and released its bus name, so the new
    # process starts as itself instead of handing straight back to the one
    # it is replacing.
    if os.environ.pop(_RELAUNCH_ENV, None):
        import settings
        # The debounced writer may still be holding the new language.
        settings._save_now()
        os.execv(sys.executable, [sys.executable] + sys.argv)


if __name__ == '__main__':
    main()
