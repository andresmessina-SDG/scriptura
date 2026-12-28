"""A connected phone: a page the leader's window hands to a phone on the same
Wi-Fi, such as the preacher's, with the slide the room sees, the one after it,
the notes and the clock. It can move the slides only while the leader lets it.

Off until the leader turns it on, and off again when their window closes. A
phone gets nothing without the code on the leader's screen; five wrong ones
and that phone is refused until there is a new code. The page is plain HTTP, so
it holds nothing but what the room is about to see and the leader's notes.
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

_HEADERS = {
    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy':
        "default-src 'none'; style-src 'unsafe-inline'; script-src "
        "'unsafe-inline'; img-src blob:; connect-src 'self'; "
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


class Pulpit:
    def __init__(self, leader: Any):
        self._leader = leader
        self._server: Any = None
        self.host, self.port = '', 0
        self.may_turn = False
        self.new_code()
        #: Slides drawn lately: (slide, what its countdown says, name, PNG).
        self._drawn: list[tuple[Any, str, str, bytes]] = []

    # ── On and off ───────────────────────────────────────────────────────
    @property
    def on(self) -> bool:
        return self._server is not None

    @property
    def address(self) -> str:
        return f'http://{self.host}:{self.port}'

    def start(self, host: str) -> None:
        """Answer phones at this address only. Raises GLib.Error."""
        server = Soup.Server()
        for port in (PORT, 0):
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

    def stop(self) -> None:
        if self._server is None:
            return
        self._server.disconnect()
        self._server.remove_handler('/')
        self._server = None
        self._drawn = []
        self.new_code()

    def new_code(self) -> None:
        """Send every phone away, and let them come back with a new code."""
        self.code = f'{secrets.randbelow(10 ** 6):06d}'
        self._phones: dict[str, float] = {}     # its key: when it last asked
        self._wrong: dict[str, int] = {}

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
            'notes': leader._notes(), 'clock': leader._clock_said()}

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
        'to stay on. Anyone with the code can read the slides and the notes. '
        'Closing the presentation window turns this off.'))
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
            pulpit.stop()
        else:
            wrong = _start(win)
            on.set_subtitle(wrong)
            if wrong:
                on.set_active(False)
        show()

    def turned(*_a):
        pulpit.may_turn = turn.get_active()

    if pulpit.on and here() not in ('', pulpit.host):
        # This computer has moved to another network since.
        pulpit.stop()
        on.set_subtitle(_start(win))
        on.set_active(pulpit.on)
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
            'lost': _('No connection. Trying again…'),
            'back': _('Back'), 'next': _('Next'), 'notes': _('Notes'),
            'title': _('Presentation')}
    words = json.dumps(said, ensure_ascii=False).replace('<', '\\u003c')
    return _PAGE.replace('/*WORDS*/', words)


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
#lost { background: var(--bad); color: var(--page); padding: 8px 16px; }
#all { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain;
       padding: 0 16px 16px; display: grid; gap: 16px; align-content: start; }
.slide { width: 100%; display: block; border-radius: 8px;
         border: 1px solid var(--line); }
#blank { aspect-ratio: 16 / 9; display: grid; place-items: center;
         border-radius: 8px; background: #000; color: #fff; }
h2 { font-size: clamp(15px, 2vw, 18px); font-weight: 600; color: var(--quiet);
     margin-bottom: 6px; }
#notes { font-size: clamp(22px, 3.2vw, 32px); line-height: 1.4; white-space: pre-wrap;
         overflow-wrap: anywhere; }
#after .slide { width: 62%; }
#keys { display: grid; grid-template-columns: 1fr 2fr; gap: 12px;
        border-top: 1px solid var(--line);
        padding: 12px 16px calc(12px + env(safe-area-inset-bottom)); }
@media (orientation: landscape) and (min-width: 640px) {
  #view { padding-left: env(safe-area-inset-left);
          padding-right: env(safe-area-inset-right); }
  #all { grid-template-columns: 1.2fr 1fr; }
  #first { grid-row: span 2; }
  #after .slide { width: 100%; } }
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
  <div id="top"><span id="said"></span><span id="clock"></span></div>
  <div id="lost" role="alert" hidden></div>
  <div id="all">
    <section id="first"><img class="slide" id="slide" alt="" hidden>
      <div id="blank" hidden></div></section>
    <section id="noted" hidden><h2 id="notesname"></h2>
      <p id="notes"></p></section>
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
$('lost').textContent = words.lost;
$('notesname').textContent = words.notes;
$('back').textContent = words.back;
$('next').textContent = words.next;

let key = sessionStorage.getItem('key') || '', place = '', timer = 0, turn = 0;
function patience() {
  const stop = new AbortController();
  setTimeout(() => stop.abort(), 4000);
  return stop.signal;
}
const ask = (path, method, headers) => fetch(path, {
  method, headers, cache: 'no-store', signal: patience()});

function joining(bad) {
  key = '';
  sessionStorage.removeItem('key');
  clearTimeout(timer);
  $('view').hidden = true;
  $('join').hidden = false;
  $('bad').textContent = bad || '';
}

async function picture(img, name) {
  if (img.dataset.name === name) return;
  img.dataset.name = name;
  if (!name) { img.hidden = true; return; }
  try {
    const got = await ask('/slide/' + name, 'GET', {'X-Key': key});
    if (!got.ok) throw 0;
    const url = URL.createObjectURL(await got.blob());
    if (img.dataset.name !== name) { URL.revokeObjectURL(url); return; }
    if (img.src) URL.revokeObjectURL(img.src);
    img.src = url;
    img.hidden = false;
  } catch { if (img.dataset.name === name) img.dataset.name = ''; }
}

function draw(now) {
  place = now.place;
  $('said').textContent = now.said;
  $('clock').textContent = now.clock;
  $('blank').hidden = !now.blank;
  $('blank').textContent = now.blank;
  $('slide').style.display = now.blank ? 'none' : '';
  $('then').textContent = now.then;
  $('notes').textContent = now.notes;
  $('noted').hidden = !now.notes;
  $('keys').hidden = !now.turn;
  picture($('slide'), now.slide);
  picture($('coming'), now.coming);
}

// One question at a time. An answer to an older one is not drawn.
async function look(path = '/now', method = 'GET') {
  clearTimeout(timer);
  const mine = ++turn;
  let wait = 600;
  try {
    const got = await ask(path, method, {'X-Key': key, 'X-Place': place});
    if (mine !== turn) return;
    if (got.status === 401) { joining(); return; }
    if (!got.ok) throw 0;
    draw(await got.json());
    $('lost').hidden = true;
  } catch {
    if (mine !== turn) return;
    $('lost').hidden = false;
    wait = 1500;
  }
  if (mine === turn) timer = setTimeout(look, wait);
}

async function press(path) {
  $('back').disabled = $('next').disabled = true;
  await look(path, 'POST');
  $('back').disabled = $('next').disabled = false;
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
    sessionStorage.setItem('key', key);
    $('code').value = '';
    start();
  } catch { $('bad').textContent = words.lost; }
}
$('join').onsubmit = event => { event.preventDefault(); join(); };

function start() {
  $('join').hidden = true;
  $('view').hidden = false;
  look();
}
document.addEventListener('visibilitychange',
                          () => { if (key && !document.hidden) look(); });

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
