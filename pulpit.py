"""A connected phone: a page the leader's window hands to a phone on the same
Wi-Fi, such as the preacher's, with the slide the room sees, the one after it,
the notes and the clock. It can move the slides only while the leader lets it.

Off until the leader turns it on, and off again when their window closes. A
phone gets nothing without the code on the leader's screen; five wrong ones
and that phone is refused until there is a new code. The page is plain HTTP, so
it holds nothing but what the room is about to see and the leader's notes.

Somebody may be preaching from it, so it has to last. A phone that has joined
stays joined: over a lost Wi-Fi, a new address, a window closed by mistake,
an app begun again. It asks twice a second, says nothing of a short silence,
and sends a press again until it is answered; the place sent with it keeps
one from counting twice.
"""
from __future__ import annotations

import datetime
import json
import logging
import secrets
import socket
import time
import zlib
from typing import Any

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Soup', '3.0')
from gi.repository import Adw, Gio, GLib, Gtk, Soup

import qr
import settings
import slides
from a11y import set_accessible_label
from i18n import _, current_language, ngettext
from layout_menu import let_go_when_closed
from menu_rows import fill_on_open

_log = logging.getLogger('scriptura.pulpit')

#: The same every week, so that a phone can keep the address.
PORT = 8316
_TRIES = 5
_WIDE = 1200
#: A phone that has not asked for this long is gone, in seconds.
_GONE = 6
#: How long after it was last used the page comes back by itself.
_BACK_WITHIN = 6 * 3600

_HEADERS = {
    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy':
        "default-src 'none'; style-src 'unsafe-inline'; script-src "
        "'unsafe-inline'; img-src blob:; media-src data:; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}


def here() -> str:
    """This computer's address on the network it uses, or ''. Nothing is
    sent: it asks which way a packet would go."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('192.0.2.1', 9))
            return str(s.getsockname()[0])
        except OSError:
            return ''


def _has(host: str) -> bool:
    """Whether an address is still this computer's."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.bind((host, 0))
            return True
        except OSError:
            return False


class Pulpit:
    def __init__(self, leader: Any):
        self._leader = leader
        self._server: Any = None
        self.host, self.port = '', 0
        self._hosts: set[str] = set()
        self._watch = 0             # the timer that minds the address
        self._astray = 0            # how many looks it has been gone for
        self.may_turn = False
        self.code = ''
        self._phones: dict[str, float] = {}     # its key: when it last asked
        self._wrong: dict[str, int] = {}        # an address: its wrong codes
        self._fresh()
        #: Slides drawn lately: (slide, what its countdown says, name, PNG).
        self._drawn: list[tuple[Any, str, str, bytes]] = []

    # ── On and off ───────────────────────────────────────────────────────
    @property
    def on(self) -> bool:
        return self._server is not None

    @property
    def address(self) -> str:
        return f'http://{self.host}:{self.port}'

    def start(self, host: str, before: int = PORT) -> None:
        """Answer phones at this address only, and at the port they knew if
        it is to be had. Raises GLib.Error."""
        server = Soup.Server()
        for port in (before, PORT, 0):
            try:
                server.listen(Gio.InetSocketAddress.new_from_string(host, port),
                              Soup.ServerListenOptions(0))
                break
            except GLib.Error:
                if not port:
                    raise
        # What a phone sends is all in its headers: a body is thrown away.
        server.add_early_handler(None, lambda _s, msg, *_a: (
            msg.get_request_body().set_accumulate(False)))
        server.add_handler(None, self._on_asked)
        self._server = server
        self.host, self.port = host, server.get_uris()[0].get_port()
        self._hosts = {host}
        self._astray = 0
        self._watch = GLib.timeout_add_seconds(2, self.follow)
        self._remember()

    def stop(self) -> None:
        """The leader's window is closing: the page goes, and comes back with
        the window if that is soon."""
        if self._server is None:
            return
        self._remember()
        GLib.source_remove(self._watch)
        self._server.disconnect()
        self._server.remove_handler('/')
        self._server = None
        self._drawn = []

    def turn_off(self) -> None:
        """The leader wants no phones: those that know the way in lose it."""
        self.stop()
        self._fresh()
        settings.put('present_phone', {})

    def _remember(self) -> None:
        settings.put('present_phone', {
            'code': self.code, 'keys': list(self._phones), 'host': self.host,
            'port': self.port, 'turn': self.may_turn, 'at': time.time()})

    def come_back(self) -> None:
        """Be as it was, if the window was closed with the page on, or the
        app went, and this computer is still in the same place. The phones
        find it again by themselves."""
        was = settings.get('present_phone')
        try:
            soon = 0 <= time.time() - was['at'] < _BACK_WITHIN
            if not soon or not _has(was['host']):
                return
            self.code, self.may_turn = str(was['code']), was['turn'] is True
            self._phones = {str(key): float('-inf') for key in was['keys']}
            self.start(was['host'], int(was['port']))
        except (KeyError, TypeError, ValueError):
            return                      # nothing kept, or nothing of ours
        except GLib.Error:
            _log.exception('the page for the phone did not come back')

    def follow(self) -> Any:
        """Answer at this computer's new address too, if it has moved. The
        old one is kept: an address that comes back is answered at once, and
        most do in a moment, so one look without it is not enough. The
        desktop's own word of a change does not always come."""
        host = here()
        self._astray = 0 if _has(self.host) else self._astray + 1
        if not host or host == self.host or self._astray < 3:
            return GLib.SOURCE_CONTINUE
        if host not in self._hosts:
            try:
                self._server.listen(
                    Gio.InetSocketAddress.new_from_string(host, self.port),
                    Soup.ServerListenOptions(0))
            except GLib.Error:
                _log.exception('could not answer at the new address')
                return GLib.SOURCE_CONTINUE
            self._hosts.add(host)
        self.host, self._astray = host, 0
        self._remember()
        if self._phones:
            self._leader._say(_('This computer has a new address. Scan the '
                                'QR code again on the phone.'))
        return GLib.SOURCE_CONTINUE

    def allow_turning(self, allow: bool) -> None:
        self.may_turn = allow
        self._remember()

    def new_code(self) -> None:
        """Send every phone away, and let them come back with a new code."""
        self._fresh()
        self._remember()

    def _fresh(self) -> None:
        self.code = f'{secrets.randbelow(10 ** 6):06d}'
        self._phones, self._wrong = {}, {}

    def phones(self) -> int:
        now = time.monotonic()
        return sum(now - seen < _GONE for seen in self._phones.values())

    # ── Answers ──────────────────────────────────────────────────────────
    def _on_asked(self, _server, msg, path, _query):
        for name, value in _HEADERS.items():
            msg.get_response_headers().replace(name, value)
        headers = msg.get_request_headers()
        try:
            status, kind, body = self.answer(
                msg.get_method(), path, msg.get_remote_host() or '',
                headers.get_one('X-Code') or '', headers.get_one('X-Key') or '',
                headers.get_one('X-Place') or '')
        except Exception:
            _log.exception('the phone was not answered')
            status, kind, body = 500, 'text/plain', b''
        msg.set_status(status, None)
        msg.set_response(kind, Soup.MemoryUse.COPY, body)

    def answer(self, method: str, path: str, host: str, code: str = '',
               key: str = '', place: str = '') -> tuple[int, str, bytes]:
        """(status, type, body) for what a phone asks."""
        asked = method, path
        if asked == ('GET', '/'):
            return 200, 'text/html; charset=utf-8', page().encode()
        if asked == ('POST', '/join'):
            return self._join(host, code)
        if key not in self._phones:
            return _json(401, {})
        self._phones[key] = time.monotonic()
        if asked == ('GET', '/now'):
            return _json(200, self.state())
        if asked in (('POST', '/next'), ('POST', '/back')):
            show = self._leader._show
            # A press on a slide that has gone already was meant for that one:
            # the leader pressed too.
            if (self.may_turn and self._leader._control.live
                    and place == self._place()):
                show.step(1 if path == '/next' else -1)
            return _json(200, self.state())
        if method == 'GET' and path.startswith('/slide/'):
            for _slide, _said, name, blob in self._drawn:
                if path == f'/slide/{name}':
                    return 200, 'image/png', blob
        return _json(404, {})

    def _join(self, host: str, code: str) -> tuple[int, str, bytes]:
        if self._wrong.get(host, 0) >= _TRIES:
            return _json(429, {})
        if not secrets.compare_digest(code.encode(), self.code.encode()):
            self._wrong[host] = self._wrong.get(host, 0) + 1
            return _json(403, {})
        key = secrets.token_urlsafe(24)
        self._phones[key] = time.monotonic()
        self._remember()
        self._leader._say(_('A phone has joined'))
        return _json(200, {'key': key})

    def _place(self) -> str:
        show = self._leader._show
        return f'{show.item}.{show.page}.{show.blank}.{int(show.held)}'

    def state(self) -> dict[str, Any]:
        leader = self._leader
        show = leader._show
        self._drawn = self._drawn[-4:]
        return {
            'place': self._place(), 'live': leader._control.live,
            'turn': self.may_turn and leader._control.live,
            'blank': {'': '', 'black': _('Black screen'),
                      'empty': _('Empty page')}[show.blank],
            'said': leader._now_said(), 'slide': self._picture(show.slide),
            'then': leader._next_said(), 'coming': self._picture(show.coming),
            'notes': leader._notes(), 'sermon': leader._sermon(),
            'clock': ' · '.join(filter(None, leader._clock_said()))}

    def _picture(self, slide: slides.Slide | None) -> str:
        """The name of a slide's picture, drawn if it has not been."""
        if slide is None:
            return ''
        said = (slides.time_left(slide.until, datetime.datetime.now())
                if slide.until else '')
        for drawn, figures, name, _blob in self._drawn:
            if drawn is slide and figures == said:
                return name
        blob = slides.png(slide, _WIDE, said)
        name = f'{zlib.crc32(blob):08x}'
        self._drawn.append((slide, said, name, blob))
        return name


def _json(status: int, what: dict[str, Any]) -> tuple[int, str, bytes]:
    return status, 'application/json', json.dumps(what).encode()


# ── The leader's side ────────────────────────────────────────────────────────

def dialog(win: Any) -> Any:
    """Where the leader turns it on, and reads out the address and code."""
    pulpit = win.pulpit
    group = Adw.PreferencesGroup(description=_(
        'A page on a phone or tablet with the slide on the screen, the next '
        'one, your notes and the clock.'))
    on = Adw.SwitchRow(title=_('Show it on a phone'), active=pulpit.on)
    group.add(on)
    told = Adw.PreferencesGroup(description=_(
        'The phone must be on the same Wi-Fi as this computer. If its browser '
        'warns that the page is not secure, choose to continue. Set its screen '
        'to stay on. Anyone with the code can read the slides and the notes, '
        'while the presentation window is open.'))
    address = Adw.ActionRow(title=_('Open this address on the phone'),
                            subtitle_selectable=True, use_markup=False)
    scan = Gtk.MenuButton(icon_name='scriptura-qr-symbolic',
                          valign=Gtk.Align.CENTER)
    scan.add_css_class('flat')
    scan.set_tooltip_text(_('Show a QR code'))
    set_accessible_label(scan, _('Show a QR code'))
    fill_on_open(scan, Gtk.Popover(), lambda: _to_scan(pulpit))
    address.add_suffix(scan)
    code = Adw.ActionRow(title=_('And type this code'),
                         subtitle_selectable=True, use_markup=False)
    for row in (address, code):
        row.add_css_class('property')
        row.add_css_class('pulpit-row')
        told.add(row)
    renew = Gtk.Button(label=_('New Code'), valign=Gtk.Align.CENTER)
    renew.set_tooltip_text(_('Sends away the phones that are on now'))
    code.add_suffix(renew)
    turn = Adw.SwitchRow(title=_('Let the phone move the slides'),
                         active=pulpit.may_turn)
    told.add(turn)
    count = Adw.ActionRow(use_markup=False)
    told.add(count)

    def show(*_a):
        told.set_visible(pulpit.on)
        address.set_subtitle(pulpit.address)
        code.set_subtitle(f'{pulpit.code[:3]} {pulpit.code[3:]}')
        n = pulpit.phones()
        count.set_title(ngettext('{n} phone is on', '{n} phones are on',
                                 n).format(n=n) if n else _('No phone is on'))
        return GLib.SOURCE_CONTINUE

    def switched(*_a):
        if on.get_active() == pulpit.on:
            return
        if not on.get_active():
            pulpit.turn_off()
        else:
            wrong = _start(win)
            on.set_subtitle(wrong)
            if wrong:
                on.set_active(False)
        show()

    def turned(*_a):
        pulpit.allow_turning(turn.get_active())

    handlers = [(on, on.connect('notify::active', switched)),
                (turn, turn.connect('notify::active', turned)),
                (renew, renew.connect('clicked', lambda _b: (
                    pulpit.new_code(), show())))]
    show()
    timer = GLib.timeout_add(1000, show)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                  width_request=460)
    box.add_css_class('order-dialog')
    box.append(group)
    box.append(told)
    view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
        child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
        propagate_natural_height=True))
    view.add_top_bar(Adw.HeaderBar())
    made = Adw.Dialog(title=_('Connect a phone'), child=view,
                      follows_content_size=True)
    made.connect('closed', lambda _d: (
        GLib.source_remove(timer), scan.set_create_popup_func(None)))
    let_go_when_closed(made, handlers)
    made.present(win)
    return made


def _to_scan(pulpit: Pulpit) -> Any:
    """The address as a QR code. The code to type goes with it, after a #,
    which a browser keeps to itself."""
    squares = qr.matrix(f'{pulpit.address}/#{pulpit.code}')
    across = qr.SIZE + 8                    # with the light margin it needs

    def draw(_area, cr, width, _height):
        cr.set_source_rgb(1, 1, 1)          # in the dark style too
        cr.paint()
        cr.set_source_rgb(0, 0, 0)
        cr.scale(width / across, width / across)
        for y, row in enumerate(squares):
            for x, dark in enumerate(row):
                if dark:
                    cr.rectangle(x + 4, y + 4, 1, 1)
        cr.fill()
    area = Gtk.DrawingArea(content_width=7 * across, content_height=7 * across,
                           halign=Gtk.Align.CENTER,
                           accessible_role=Gtk.AccessibleRole.IMG)
    area.set_draw_func(draw)
    set_accessible_label(area, _('QR code'))
    told = Gtk.Label(label=_('Point the phone’s camera here. The code is typed '
                             'in for you.'), wrap=True, max_width_chars=30,
                     justify=Gtk.Justification.CENTER)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                  margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
    box.append(area)
    box.append(told)
    return box


def _start(win: Any) -> str:
    """Turn it on. Returns what is wrong, or ''."""
    host = here()
    if not host:
        return _('This computer is not on a network')
    try:
        win.pulpit.start(host)
    except GLib.Error:
        _log.exception('could not answer phones')
        return _('Could not open the page for the phone')
    return ''


# ── The phone's page ─────────────────────────────────────────────────────────

def page() -> str:
    said = {'lang': current_language(), 'code': _('Code'), 'open': _('Open'),
            'ask': _('Type the code on the leader’s screen.'),
            'wrong': _('That is not the code.'),
            'many': _('Too many wrong codes. Ask the leader for a new one.'),
            'lost': _('Reconnecting…'),
            'wifi': _('Check that this phone is on the Wi-Fi.'),
            'back': _('Back'), 'next': _('Next'), 'notes': _('Notes'),
            'title': _('Presentation')}
    words = json.dumps(said, ensure_ascii=False).replace('<', '\\u003c')
    return _PAGE.replace('/*WORDS*/', words).replace('/*FILM*/', _FILM)


#: Ten seconds of black, 16 by 16, with no sound.
_FILM = (
    'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAALwEU2bdLpN'
    'u4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHWTbuMU6uEElTDZ1OsggEyTbuMU6uEHFO7a1Os'
    'ggLa7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrX'
    'sYMPQkBNgIxMYXZmNjMuMS4xMDNXQYxMYXZmNjMuMS4xMDNEiYhAw4gAAAAAABZUrmvXrgEA'
    'AAAAAABO14EBc8WIQ2PF4fDQm8OcgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4Q7msoA4JCw'
    'gRC6gRCagQJVsIRVuYEBVe6BAOwBAAAAAAAAAgAAElTDZ/pzc59jwIBnyJlFo4dFTkNPREVS'
    'RIeMTGF2ZjYzLjEuMTAzc3PVY8CLY8WIQ2PF4fDQm8NnyKBFo4dFTkNPREVSRIeTTGF2YzYz'
    'LjEuMTAzIGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MTAuMDAwMDAwMDAwAB9DtnVA'
    'r+eBAKOjgQAAgBACAJ0BKhAAEAAARwiFhYiZhIgCAgAMDWAA/v+rUICjmYED6ACxAQABEBAA'
    'GAAwP/QMAAAA/v+rUICjmYEH0ACxAQABEBAAGAAwP/QMAAAA/v+rUICjmYELuACxAQABEBAA'
    'GAAwP/QMAAAA/v+rUICjmYEPoACxAQABEBAAGAAwP/QMAAAA/v+rUICjmYETiACxAQABEBAA'
    'GAAwP/QMAAAA/v+rUIAfQ7Z17+eCF3CjmYEAAACxAQABEBAAGAAwP/QMAAAA/v+rUICjmIED'
    '6ACRAQABEBAUYADA/9AwAAD+/6tQgKOZgQfQALEBAAEQEAAYADA/9AwAAAD+/6tQgKOZgQu4'
    'ALEBAAEQEAAYADA/9AwAAAD+/6tQgBxTu2uRu4+zgQC3iveBAfGCAbHwgQM='
)

_PAGE = '''<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f7f4ee">
<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#141210">
<title>Scriptura</title>
<style>
:root { --page: #f7f4ee; --ink: #2c261c; --quiet: #6b6252; --line: #ddd6c8;
        --key: #ebe5d9; --press: #ddd5c5; --main: #2c261c; --on: #f7f4ee;
        --bad: #9b2c1c; }
@media (prefers-color-scheme: dark) {
  :root { --page: #141210; --ink: #f1ece1; --quiet: #a89f8f; --line: #35302a;
          --key: #26221d; --press: #38322b; --main: #f1ece1; --on: #141210;
          --bad: #f0a08f; } }
* { box-sizing: border-box; margin: 0; }
[hidden] { display: none !important; }
html { -webkit-tap-highlight-color: transparent;
       -webkit-text-size-adjust: 100%; overscroll-behavior: none; }
body { height: 100vh; height: 100dvh; background: var(--page); color: var(--ink);
       font: 17px/1.45 system-ui, sans-serif; }
button { font: 600 20px/1 system-ui, sans-serif; border: 0; color: var(--ink);
         border-radius: 14px; background: var(--key); min-height: 64px;
         touch-action: manipulation; user-select: none;
         -webkit-user-select: none;
         transition: transform 120ms cubic-bezier(.23, 1, .32, 1); }
button:active { transform: scale(.97); background: var(--press); }
button.main { background: var(--main); color: var(--on); }
button.main:active { opacity: .85; }
button:disabled { opacity: .45; }
:focus-visible { outline: 3px solid var(--quiet); outline-offset: 2px; }
#join { max-width: 22rem; margin: 0 auto; padding: 18dvh 24px 24px;
        display: grid; gap: 16px; }
#join input { font: 600 32px/1 system-ui, sans-serif; letter-spacing: .12em;
              text-align: center; width: 100%; padding: 16px 8px;
              color: var(--ink); background: none; border-radius: 14px;
              border: 2px solid var(--line); }
#bad { color: var(--bad); min-height: 1.45em; }
#view { height: 100%; display: flex; flex-direction: column; }
#top { display: flex; justify-content: space-between; gap: 16px;
       padding: calc(10px + env(safe-area-inset-top)) 16px 8px;
       color: var(--quiet); font-variant-numeric: tabular-nums; }
#wifi { color: var(--quiet); padding: 0 16px 8px; }
/* Seen by nobody: a page that plays a film keeps the screen on, and one over
   plain HTTP has no other way to ask. It has to be as large as the page. */
#wake { position: fixed; inset: 0; width: 100%; height: 100%; opacity: 0;
        object-fit: fill; z-index: -1; pointer-events: none; }
#all { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain;
       padding: 0 16px 16px; display: grid; gap: 16px; align-content: start; }
.slide { width: 100%; display: block; border-radius: 8px;
         border: 1px solid var(--line); }
#blank { aspect-ratio: 16 / 9; display: grid; place-items: center;
         border-radius: 8px; background: #000; color: #fff; }
h2 { font-size: clamp(15px, 2vw, 18px); font-weight: 600; color: var(--quiet);
     margin-bottom: 6px; }
#notes, #sermon { font-size: clamp(22px, 3.2vw, 32px); line-height: 1.4; white-space: pre-wrap;
         overflow-wrap: anywhere; }
#notes:not(:empty) + #sermon { margin-top: .8em; }
#after .slide { width: 62%; }
/* With the sermon to read, the slides make room for it. */
#all.read { grid-template-columns: 1fr 1fr; align-items: end; }
#all.read #noted { order: 1; grid-column: 1 / -1; align-self: start; }
#all.read #after .slide { width: 100%; }
#keys { display: grid; grid-template-columns: 1fr 2fr; gap: 12px;
        border-top: 1px solid var(--line);
        padding: 12px 16px calc(12px + env(safe-area-inset-bottom)); }
@media (orientation: landscape) and (min-width: 640px) {
  #view { padding-left: env(safe-area-inset-left);
          padding-right: env(safe-area-inset-right); }
  #all { grid-template-columns: 1.2fr 1fr; }
  #first { grid-row: span 2; }
  #after .slide { width: 100%; }
  #all.read { grid-template-columns: 1fr 2fr; grid-template-rows: auto 1fr;
              align-items: start; }
  #all.read #first { grid-row: 1; }
  #all.read #noted { grid-column: 2; grid-row: 1 / span 2; } }
@media (prefers-reduced-motion: reduce) { button:active { transform: none; } }
</style>
</head>
<body>
<form id="join" hidden>
  <label for="code" id="ask"></label>
  <input id="code" inputmode="numeric" autocomplete="off" maxlength="9"
         enterkeyhint="go">
  <p id="bad" role="alert"></p>
  <button class="main" id="open"></button>
</form>
<main id="view" hidden>
  <video id="wake" muted loop playsinline aria-hidden="true"
         src="data:video/webm;base64,/*FILM*/"></video>
  <div id="top"><span id="said"></span><span id="clock"></span></div>
  <p id="wifi" hidden></p>
  <div id="all">
    <section id="first"><img class="slide" id="slide" alt="" hidden>
      <div id="blank" hidden></div></section>
    <section id="noted" hidden><h2 id="notesname"></h2>
      <p id="notes"></p><p id="sermon"></p></section>
    <section id="after"><h2 id="then"></h2>
      <img class="slide" id="coming" alt="" hidden></section>
  </div>
  <div id="keys" hidden><button id="back"></button>
    <button class="main" id="next"></button></div>
</main>
<script>
const words = /*WORDS*/;
const $ = id => document.getElementById(id);
document.documentElement.lang = words.lang;
document.title = words.title;
$('ask').textContent = words.ask;
$('code').placeholder = words.code;
$('open').textContent = words.open;
$('wifi').textContent = words.wifi;
$('notesname').textContent = words.notes;
$('back').textContent = words.back;
$('next').textContent = words.next;

// Kept after the tab is closed, so that opening the address again is enough.
const kept = {
  get() { try { return localStorage.getItem('key') || ''; } catch { return ''; } },
  set(key) { try { localStorage.setItem('key', key); } catch { } }};
let key = kept.get(), place = '', timer = 0, turn = 0, pressing = false;
let heard = Date.now();     // when the computer last answered
const sleep = ms => new Promise(done => setTimeout(done, ms));

function ask(path, method, headers) {
  const stop = new AbortController();
  const patience = setTimeout(() => stop.abort(), 2500);
  return fetch(path, {method, headers, cache: 'no-store', signal: stop.signal})
    .finally(() => clearTimeout(patience));
}

function joining(bad) {
  key = '';
  kept.set('');
  clearTimeout(timer);
  turn++;
  $('wake').pause();
  $('view').hidden = true;
  $('join').hidden = false;
  $('bad').textContent = bad || '';
}

// Slides seen lately. The next one is here before it is wanted.
const drawn = new Map();
async function load(name) {
  let url = drawn.get(name);
  if (!url) {
    const got = await ask('/slide/' + name, 'GET', {'X-Key': key});
    if (!got.ok) throw 0;
    url = URL.createObjectURL(await got.blob());
  }
  drawn.delete(name);
  drawn.set(name, url);
  for (const [old, gone] of drawn) {
    if (drawn.size <= 8) break;
    drawn.delete(old);
    URL.revokeObjectURL(gone);
  }
  return url;
}

async function picture(img, name) {
  if (img.dataset.name === name) return;
  img.dataset.name = name;
  if (!name) { img.hidden = true; return; }
  try {
    const url = await load(name);
    if (img.dataset.name !== name) return;
    img.src = url;
    img.hidden = false;
  } catch { if (img.dataset.name === name) img.dataset.name = ''; }
}

let said = '';
function draw(now) {
  // Another item has other words, and they are read from the top.
  if (place.split('.')[0] !== now.place.split('.')[0]) $('all').scrollTop = 0;
  place = now.place;
  said = now.said;
  $('clock').textContent = now.clock;
  $('blank').hidden = !now.blank;
  $('blank').textContent = now.blank;
  $('slide').style.display = now.blank ? 'none' : '';
  $('then').textContent = now.then;
  $('notes').textContent = now.notes;
  $('notesname').hidden = !now.notes;
  $('sermon').textContent = now.sermon;
  $('noted').hidden = !now.notes && !now.sermon;
  $('all').classList.toggle('read', !!now.sermon);
  $('keys').hidden = !now.turn;
  picture($('slide'), now.slide);
  picture($('coming'), now.coming);
}

// A short silence is nobody's business: the slide and the notes are still here.
function mind() {
  const silent = Date.now() - heard;
  $('said').textContent = silent > 4000 ? words.lost : said;
  if (silent > 4000)        // the phone's own clock goes on
    $('clock').textContent = new Date().toTimeString().slice(0, 5);
  $('wifi').hidden = silent < 20000;
}
setInterval(mind, 500);

// One question at a time. An answer to an older one is not drawn. Returns
// whether there was an answer.
async function look(path = '/now', method = 'GET', at = place) {
  clearTimeout(timer);
  const mine = ++turn;
  let answered = false;
  try {
    const got = await ask(path, method, {'X-Key': key, 'X-Place': at});
    if (mine !== turn) return true;
    if (got.status === 401) { joining(); return true; }
    if (!got.ok) throw 0;
    draw(await got.json());
    heard = Date.now();
    mind();
    answered = true;
  } catch { }
  if (mine === turn) timer = setTimeout(look, answered ? 500 : 400);
  return answered;
}

// A press is sent until it is answered. The place it was made at goes with
// it, so one that did arrive is not done again.
async function press(path) {
  if (pressing) return;
  pressing = true;
  const at = place, until = Date.now() + 5000;
  while (!await look(path, 'POST', at) && Date.now() < until) await sleep(200);
  pressing = false;
}
$('back').onclick = () => press('/back');
$('next').onclick = () => press('/next');

async function join() {
  $('bad').textContent = '';
  try {
    const got = await ask('/join', 'POST',
                          {'X-Code': $('code').value.replace(/[^0-9]/g, '')});
    if (got.status === 429) { $('bad').textContent = words.many; return; }
    if (!got.ok) { $('bad').textContent = words.wrong; $('code').select(); return; }
    key = (await got.json()).key;
    kept.set(key);
    $('code').value = '';
    start();
  } catch { $('bad').textContent = words.lost; }
}
$('join').onsubmit = event => { event.preventDefault(); join(); };

function start() {
  $('join').hidden = true;
  $('view').hidden = false;
  wake();
}
// Back from a dark screen, another app or a lost Wi-Fi: ask at once.
function wake() {
  if (!key || document.hidden) return;
  heard = Date.now();
  $('wake').play().catch(() => { });
  if (!pressing) look();
}
document.addEventListener('visibilitychange', wake);
for (const back of ['pageshow', 'online', 'focus']) addEventListener(back, wake);

// The code a scanned address brings.
function scanned() {
  const code = location.hash.slice(1);
  if (!code) return false;
  history.replaceState(null, '', '/');
  joining();
  $('code').value = code;
  join();
  return true;
}
window.addEventListener('hashchange', scanned);
if (!scanned()) { if (key) start(); else joining(); }
</script>
</body>
</html>
'''
