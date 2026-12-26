"""Spoken audio for Spurgeon's *Morning and Evening*, from the publisher's
own podcast feed.

Crossway publish the whole devotional as a daily podcast, two episodes per
calendar day, titled "July 20 | Morning" and "July 20 | Evening". That is a
(month, day, session) key, which is exactly how the devotional itself is
organised — so an episode can be matched to the entry on screen without
guessing at anything. A public podcast feed is published precisely so that
arbitrary clients may play it; nothing here scrapes a page or depends on
undocumented internals.

Two decisions worth keeping:

* **Episodes are cached, never streamed.** The app reads offline and keeps no
  telemetry; streaming would put a request on the publisher's analytics host
  every time the reader pressed play. One download per episode (~5 MB) is
  quieter, works on a train, and hands the pipeline a local file.
* **The pipeline is explicit, not `Gtk.MediaFile`.** GTK's media widget routes
  through GStreamer's `decodebin3`, which was measured aborting outright on
  these files (`gstdecodebin3.c: assertion failed: (collection)`) while the
  same audio decoded cleanly through `mpegaudioparse ! mpg123audiodec`. The
  format is known — it is always MP3 — so nothing needs to be auto-detected
  and the fragile path can simply be avoided.

The network is touched only when a devotional this feed actually reads is
open, and then only to fetch the day's episode once.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import threading

import paths
from _version import USER_AGENT

_log = logging.getLogger('scriptura.devotional_audio')


def __getattr__(name: str):
    if name == 'urllib':
        import urllib.request  # noqa: F401
        import urllib as _urllib
        globals()['urllib'] = _urllib
        return _urllib
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')

#: Crossway's feed for the devotional. Resolved from the podcast's public
#: directory listing; the publisher's own channel, not a mirror.
FEED_URL = 'https://feeds.megaphone.fm/morningandevening'

#: "Daily Strength: A 365-Day Devotional for Men" — the same publisher, but
#: its feed is a ROLLING THIRTY-DAY WINDOW rather than a back catalogue, so a
#: date outside it simply does not exist. Only the current day is ever offered:
#: today is always in the window, and a control that worked in July and failed
#: in October for reasons no reader could see would be worse than none.
DAILY_STRENGTH_FEED_URL = 'https://feeds.megaphone.fm/dailystrength'

#: "July 20 - Discipleship through Discipline" — a date and the day's title.
_DATED_TITLE = re.compile(
    r'^\s*([A-Z][a-z]+)\s+(\d{1,2})\s*[-–—]\s*(.+?)\s*$')


#: "In the Lord I Take Refuge" — Dane Ortlund's daily devotions through the
#: Psalms, one episode a psalm, from the same publisher. Its titles carry the
#: psalm number outright ("Psalm 16 - You Will Not Abandon My Soul"), so the
#: key is the number itself and nothing has to be inferred from position.
PSALMS_FEED_URL = 'https://feeds.megaphone.fm/CXW8316192394'

#: "Psalm 16 - You Will Not Abandon My Soul". The subtitle is the episode's
#: own title for the psalm and is kept for display; the number is the key.
_PSALM_TITLE = re.compile(r'^\s*Psalm\s+(\d{1,3})\s*(?:[-–—]\s*(.*))?$')

#: The floor between refetches of a feed index. refresh_index is only ever
#: called on a miss — a lookup that found no episode for the day (or psalm) on
#: screen — so a miss should refetch, in case the feed has published since the
#: cache was written: a new calendar day's reading, or the evening episode that
#: appears midday. This floor only rate-limits that, so paging across days a
#: feed hasn't published, or repeated Today syncs, can't hammer the publisher.
#: An hour is short enough that today's reading appears the first time it is
#: looked for, and long enough to keep the app off the network the rest of the
#: time. (An earlier 20-hour "trust" meant a new day's episode stayed invisible
#: all morning — the cache was still "fresh" but predated the reading.)
MISS_RETRY_FLOOR = datetime.timedelta(hours=1)

#: The hour from which the evening reading is the one meant. NOON, not the
#: evensong hour the Today page uses for its epigraph: this is a book of two
#: readings a day, and by any reckoning the afternoon belongs to the second
#: one. At 16:00 an afternoon reader was handed the morning reading and had to
#: go looking for the other.
EVENING_HOUR = 12

_UA = USER_AGENT

#: What each reading is a reading OF, for the desktop's media bus — the
#: place a lock screen states the book rather than the passage. The
#: publishers' own titles, not descriptions of them.
MORNING_EVENING_SERIES = 'Spurgeon — Morning and Evening'
PSALMS_SERIES = 'In the Lord I Take Refuge'
DAILY_STRENGTH_SERIES = 'Daily Strength'

#: "July 20 | Evening" — the publisher's own title format.
_TITLE = re.compile(
    r'^\s*([A-Z][a-z]+)\s+(\d{1,2})\s*\|\s*(Morning|Evening)\s*$')

_MONTHS = {m: i for i, m in enumerate(
    ['January', 'February', 'March', 'April', 'May', 'June', 'July',
     'August', 'September', 'October', 'November', 'December'], start=1)}


#: SWORD module keys that are this book. "SME" is CrossWire's own key for
#: Spurgeon's Morning and Evening.
_KNOWN_KEYS = {'sme'}
_NON_ALPHA_RE = re.compile(r'[^a-z]')
_WS_RE = re.compile(r'\s+')
_CACHE_SAFE_RE = re.compile(r'[^A-Za-z0-9._-]')
# Cache of parsed feed index JSON keyed by path -> ((mtime_ns, size), episodes),
# so navigating between chapters/days does one stat instead of re-reading and
# parsing the JSON on the UI thread.
_index_cache: dict[str, tuple[tuple[int, int], dict]] = {}
_index_cache_lock = threading.Lock()


def covers_module(module_name: str) -> bool:
    """Whether this feed is a reading of *this* devotional.

    The feed is one publisher reading one book. Offering its audio beside a
    different devotional would put the wrong words over the right page, so the
    module has to be the one the feed actually reads.

    The name given is the SWORD module KEY, not the title shown in the header
    — CrossWire ships this devotional as "SME" while the header reads
    "Spurgeon — Morning & Evening". Matching only the readable title silently
    matched nothing at all. The key is checked first; the descriptive test is
    kept for other packagings of the same book.
    """
    n = _NON_ALPHA_RE.sub('', (module_name or '').lower())
    if n in _KNOWN_KEYS:
        return True
    return 'spurgeon' in n and 'morning' in n and 'evening' in n


def session_for_hour(hour: int) -> str:
    """Which half of the day an entry means at this hour."""
    return 'evening' if hour >= EVENING_HOUR else 'morning'


def _index_path(feed: str = FEED_URL) -> str:
    name = {PSALMS_FEED_URL: 'psalms',
            DAILY_STRENGTH_FEED_URL: 'daily_strength'}.get(feed, 'devotional')
    return os.path.join(paths.cache_dir(), f'{name}_audio_index.json')


_ITEM = re.compile(r'<item>(.*?)</item>', re.S)
_ITEM_TITLE = re.compile(
    r'<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>', re.S)
_ITEM_URL = re.compile(r'<enclosure[^>]*url="([^"]+)"')


def _feed_items(xml: str):
    """(title, enclosure url) for every item carrying both, in feed order.

    Feed order is newest-first — the RSS convention, and what these feeds do —
    so the FIRST item bearing a given key is the most recent recording of it.
    Every parser below depends on that: they all `setdefault`, so once a feed
    has run past a full cycle and a date comes round again, the newest reading
    is kept rather than the one from the previous year.

    (`parse_feed` used to assign instead, which took the LAST match and so
    would have served the older recording. Morning & Evening began on 1 Jan
    2026 and carries two episodes a day, so nothing repeats yet — it wraps
    around the start of 2027.)
    """
    for block in _ITEM.findall(xml):
        title = _ITEM_TITLE.search(block)
        url = _ITEM_URL.search(block)
        if title and url:
            yield _WS_RE.sub(' ', title.group(1)).strip(), url.group(1)


def parse_psalms_feed(xml: str) -> dict[str, list[str]]:
    """{'<psalm number>': [url, subtitle]} for every psalm the feed carries.

    The trailer and the publisher's book previews carry no psalm number and
    are skipped — an episode whose psalm cannot be read is one the player does
    not offer.
    """
    out: dict[str, list[str]] = {}
    for title, url in _feed_items(xml):
        m = _PSALM_TITLE.match(title)
        if not m:
            continue
        n = int(m.group(1))
        if not 1 <= n <= 150:
            continue
        out.setdefault(str(n), [url, (m.group(2) or '').strip()])
    return out


def parse_dated_feed(xml: str) -> dict[str, list[str]]:
    """{'MM-DD': [url, title]} for a feed whose episodes are titled by date."""
    out: dict[str, list[str]] = {}
    for title, url in _feed_items(xml):
        m = _DATED_TITLE.match(title)
        if not m:
            continue
        month = _MONTHS.get(m.group(1))
        if not month:
            continue
        out.setdefault(f'{month:02d}-{int(m.group(2)):02d}', [url, m.group(3)])
    return out


def todays_strength(date: datetime.date) -> tuple[str, str] | None:
    """(url, the day's title) for today's reading, or None.

    Today only, by design — see DAILY_STRENGTH_FEED_URL.
    """
    got = _load_index(DAILY_STRENGTH_FEED_URL).get(
        f'{date.month:02d}-{date.day:02d}')
    if isinstance(got, list) and got:
        return got[0], (got[1] if len(got) > 1 else '')
    return None


def psalm_episode_url(number: int) -> tuple[str, str] | None:
    """(url, the episode's title for this psalm), or None."""
    got = _load_index(PSALMS_FEED_URL).get(str(number))
    if isinstance(got, list) and got:
        return got[0], (got[1] if len(got) > 1 else '')
    return None


def _episode_dir(sub: str = 'devotional_audio') -> str:
    d = os.path.join(paths.cache_dir(), sub)
    os.makedirs(d, exist_ok=True)
    return d


def parse_feed(xml: str) -> dict[str, str]:
    """{'MM-DD:session': enclosure_url} for every episode the feed carries.

    Titles that are not a dated episode — the channel trailer, say — are
    skipped rather than guessed at. An episode whose title cannot be read is
    an episode the player does not offer.
    """
    out: dict[str, str] = {}
    for title, url in _feed_items(xml):
        m = _TITLE.match(title)
        if not m:
            continue
        month = _MONTHS.get(m.group(1))
        if not month:
            continue
        out.setdefault(
            f'{month:02d}-{int(m.group(2)):02d}:{m.group(3).lower()}', url)
    return out


def _load_index(feed: str = FEED_URL):
    path = _index_path(feed)
    try:
        st = os.stat(path)
    except OSError:
        with _index_cache_lock:
            _index_cache.pop(path, None)
        return {}
    sig = (st.st_mtime_ns, st.st_size)
    with _index_cache_lock:
        hit = _index_cache.get(path)
    if hit is not None and hit[0] == sig:
        return hit[1]
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return {}
        episodes = data.get('episodes', {})
        if not isinstance(episodes, dict):
            return {}
    except (OSError, ValueError):
        return {}
    with _index_cache_lock:
        _index_cache[path] = (sig, episodes)
    return episodes


def _recently_refetched(feed: str = FEED_URL) -> bool:
    """Whether the index was refetched within the retry floor — in which case a
    fresh miss is trusted rather than triggering another fetch."""
    try:
        age = datetime.datetime.now() - datetime.datetime.fromtimestamp(
            os.path.getmtime(_index_path(feed)))
    except OSError:
        return False
    return age < MISS_RETRY_FLOOR


def refresh_index(force: bool = False, feed: str = FEED_URL):
    """The episode index, refetched on a miss unless it was refetched within
    the last MISS_RETRY_FLOOR.

    Blocking network work — call from a task worker. Returns the cached index
    unchanged if the fetch fails: a feed that cannot be reached should leave
    yesterday's answer standing, not erase it.
    """
    cached = _load_index(feed)
    if cached and not force and _recently_refetched(feed):
        return cached
    parse = {PSALMS_FEED_URL: parse_psalms_feed,
             DAILY_STRENGTH_FEED_URL: parse_dated_feed}.get(feed, parse_feed)
    import urllib.request
    try:
        req = urllib.request.Request(feed, headers={'User-Agent': _UA})
        with urllib.request.urlopen(req, timeout=30) as resp:
            episodes = parse(resp.read().decode('utf-8', 'replace'))
    except Exception:
        _log.info('episode list not refreshed', exc_info=True)
        return cached
    if not episodes:
        return cached
    dest = _index_path(feed)
    tmp = f'{dest}.{os.getpid()}.{threading.get_ident()}.tmp'
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump({'feed': feed, 'episodes': episodes}, fh)
        os.replace(tmp, dest)
        st = os.stat(dest)
        with _index_cache_lock:
            _index_cache[dest] = ((st.st_mtime_ns, st.st_size), episodes)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return episodes


def episode_url(date: datetime.date, session: str,
                index: dict[str, str] | None = None) -> str | None:
    """The publisher's URL for one day's morning or evening reading, or None.

    None is the honest answer for a day the feed has not published — the
    control is simply not offered, rather than offered and broken.
    """
    idx = _load_index() if index is None else index
    return idx.get(f'{date.month:02d}-{date.day:02d}:{session}')


def cached_episode(url: str, sub: str = 'devotional_audio',
                   name: str | None = None) -> str | None:
    """The local copy of an episode, if it has already been fetched.

    `sub` names the cache directory: scripture readings keep their own, so
    that trimming those can never remove a devotional episode or vice versa.
    `name` is the file's name there, for a host whose last path segment does
    not tell its files apart; by default it is that segment.
    """
    p = os.path.join(_episode_dir(sub), name or _cache_name(url))
    return p if os.path.exists(p) else None


def _cache_name(url: str) -> str:
    base = os.path.basename(url.split('?', 1)[0]) or 'episode'
    return _CACHE_SAFE_RE.sub('_', base)[-64:]


def fetch_episode(url: str, sub: str = 'devotional_audio',
                  name: str | None = None) -> str | None:
    """Download an episode and return its local path (or None).

    Blocking — call from a task worker. Written to a unique .part file and
    renamed, so an interrupted or concurrent download can never corrupt a
    playable copy.
    """
    have = cached_episode(url, sub, name)
    if have:
        return have
    dest = os.path.join(_episode_dir(sub), name or _cache_name(url))
    part = f'{dest}.{os.getpid()}.{threading.get_ident()}.part'
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={'User-Agent': _UA})
        with urllib.request.urlopen(req, timeout=60) as resp, \
                open(part, 'wb') as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
        os.replace(part, dest)
        return dest
    except Exception:
        _log.info('episode not fetched', exc_info=True)
        try:
            os.unlink(part)
        except OSError:
            pass
        return None


class Player:
    """One devotional playing at a time, on an explicit GStreamer pipeline.

    Deliberately small: play, pause, stop, and where it has got to. There is
    no scrubber and no time readout, because this is a devotional being read
    aloud rather than a media library — see the Today page's own restraint.
    """

    _gst_mod = None

    def __init__(self) -> None:
        self._pipeline = None
        self._path: str | None = None
        self._rate = 1.0
        self._volume = 1.0

    @classmethod
    def _gst(cls):
        """The Gst module, version-pinned and initialised once.

        Imported here rather than at module scope so that a build without
        GStreamer still loads the app; pinned every time because an
        unversioned `from gi.repository import Gst` warns.
        """
        if cls._gst_mod is not None:
            return cls._gst_mod
        import gi
        gi.require_version('Gst', '1.0')
        from gi.repository import Gst
        if not Gst.is_initialized():
            Gst.init(None)
        cls._gst_mod = Gst
        return Gst

    def _build(self, path: str):
        Gst = self._gst()
        # Explicit, because the format is known. decodebin3 — which
        # Gtk.MediaFile uses — was measured aborting on these files.
        # scaletempo holds the pitch when the rate is not 1.0 — without it a
        # faster reading is a chipmunk. It ships in libgstaudiofx.so, which is
        # in the GNOME runtime already, so this costs no new dependency.
        # The named volume element is what the desktop's media bus turns
        # (mpris.py) — the reading surfaces themselves carry no volume
        # control, on the argument that volume belongs to the desktop.
        # Set `location` as a property rather than interpolating `path` into
        # parse_launch, so quotes/backslashes/spaces in cache paths stay safe.
        pipeline = Gst.parse_launch(
            'filesrc name=src ! mpegaudioparse ! mpg123audiodec'
            ' ! audioconvert ! volume name=level ! scaletempo'
            ' ! audioresample ! autoaudiosink')
        src = pipeline.get_by_name('src')
        if src is None:
            raise RuntimeError('filesrc missing from audio pipeline')
        src.set_property('location', path)
        return pipeline

    def play(self, path: str) -> bool:
        """Start (or resume) a file. True if the pipeline took it."""
        Gst = self._gst()
        if self._pipeline is not None and self._path != path:
            self.stop()
        if self._pipeline is None:
            try:
                self._pipeline = self._build(path)
            except Exception:
                _log.exception('could not play %s', path)
                self._pipeline = None
                return False
            self._path = path
        pipeline = self._pipeline
        if pipeline is None:
            return False
        if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.stop()
            return False
        # A fresh pipeline starts at 1.0, so a chosen speed has to be asked
        # for again on every file. Measured: the seek is accepted immediately
        # after PLAYING, without waiting for the pipeline to preroll.
        if self._rate != 1.0:
            self.set_rate(self._rate)
        if self._volume != 1.0:
            # Same reason as the rate: a fresh pipeline is at full volume, so
            # a level set from the media bus has to be asked for again.
            self.volume = self._volume
        return True

    @property
    def rate(self) -> float:
        """The speed this is playing at — for the media bus, which has to
        state it."""
        return self._rate

    @property
    def volume(self) -> float:
        """0.0–1.0. Nothing in the app's own chrome sets this; the desktop
        does, through MPRIS."""
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = max(0.0, min(1.0, float(value)))
        if self._pipeline is None:
            return
        element = self._pipeline.get_by_name('level')
        if element is not None:
            element.set_property('volume', self._volume)

    def set_rate(self, rate: float) -> bool:
        """Play at `rate` times the narrator's own pace, pitch unchanged.

        Remembered even when nothing is open, so the next chapter starts at
        the speed the reader chose rather than reverting to 1.0. GStreamer
        changes speed through a seek carrying the rate — there is no property
        for it — which is why this restates the current position.
        """
        if not (rate > 0):
            return False
        Gst = self._gst()
        self._rate = float(rate)
        if self._pipeline is None:
            return False
        ok, position = self._pipeline.query_position(Gst.Format.TIME)
        return bool(self._pipeline.seek(
            self._rate, Gst.Format.TIME,
            Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
            Gst.SeekType.SET, position if ok else 0, Gst.SeekType.NONE, 0))

    def pause(self) -> None:
        if self._pipeline is not None:
            self._pipeline.set_state(self._gst().State.PAUSED)

    def position(self) -> float | None:
        """Where the reading has got to, in seconds, or None while the
        pipeline cannot yet say."""
        Gst = self._gst()
        if self._pipeline is None:
            return None
        ok, position = self._pipeline.query_position(Gst.Format.TIME)
        return position / Gst.SECOND if ok else None

    def seek_relative(self, seconds: float) -> bool:
        """Move the play position by `seconds` (negative goes back).

        Clamped at the start rather than refused, so pressing back twice near
        the opening lands at the beginning instead of doing nothing the second
        time. False when the pipeline cannot say where it is — a file still
        being opened has no position to move.
        """
        position = self.position()
        if position is None:
            return False
        return self.seek_to(position + seconds)

    def seek_to(self, seconds: float) -> bool:
        """Play from `seconds`, clamped at the start."""
        Gst = self._gst()
        if self._pipeline is None:
            return False
        # seek(), not seek_simple(): the simple form seeks at rate 1.0, so
        # going back fifteen seconds would quietly undo a chosen speed.
        return bool(self._pipeline.seek(
            self._rate, Gst.Format.TIME,
            Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
            Gst.SeekType.SET, max(0, int(seconds * Gst.SECOND)),
            Gst.SeekType.NONE, 0))

    def duration(self) -> float | None:
        """How long the open file runs, in seconds, or None.

        The publisher's chapter files answer this the moment they are opened
        (they carry the header that makes it knowable); a stream that does not
        simply has no length to state, and the pill then says nothing rather
        than guessing.
        """
        Gst = self._gst()
        if self._pipeline is None:
            return None
        ok, nanoseconds = self._pipeline.query_duration(Gst.Format.TIME)
        return nanoseconds / Gst.SECOND if ok and nanoseconds > 0 else None

    def stop(self) -> None:
        if self._pipeline is not None:
            self._pipeline.set_state(self._gst().State.NULL)
        self._pipeline = None
        self._path = None

    @property
    def playing(self) -> bool:
        if self._pipeline is None:
            return False
        return self._pipeline.get_state(0)[1] == self._gst().State.PLAYING

    def progress(self) -> float:
        """How far through, 0.0–1.0. Zero until the pipeline knows."""
        if self._pipeline is None:
            return 0.0
        Gst = self._gst()
        ok_p, pos = self._pipeline.query_position(Gst.Format.TIME)
        ok_d, dur = self._pipeline.query_duration(Gst.Format.TIME)
        if not (ok_p and ok_d) or dur <= 0:
            return 0.0
        return max(0.0, min(1.0, pos / dur))

    def ended(self) -> bool:
        """Whether playback has run to the end of the file (or errored)."""
        if self._pipeline is None:
            return False
        bus = self._pipeline.get_bus()
        if bus is not None:
            Gst = self._gst()
            stop_types = Gst.MessageType.EOS | Gst.MessageType.ERROR
            reached = False
            while True:
                msg = bus.pop()
                if msg is None:
                    break
                if msg.type & Gst.MessageType.ERROR:
                    err, debug = msg.parse_error()
                    _log.warning('audio playback error: %s (%s)', err, debug)
                if msg.type & stop_types:
                    reached = True
            if reached:
                return True
        return self.progress() >= 0.999


#: Memoised: initialising GStreamer builds its plugin registry and probes
#: hardware video drivers, which was measured taking seconds on a cold cache.
#: Module-level rather than on Player, so it survives a test swapping Player.
_available: bool | None = None
_available_lock = threading.Lock()

#: Every element `Player._build` names. GStreamer can be present with one of
#: these missing, and then the pipeline fails only at play time.
_ELEMENTS = ('filesrc', 'mpegaudioparse', 'mpg123audiodec', 'audioconvert',
             'volume', 'scaletempo', 'audioresample', 'autoaudiosink')


def playback_available() -> bool:
    """Whether this build can play the feeds at all: GStreamer, and every
    element the pipeline names. Blocks while GStreamer initialises, so the
    surfaces ask through `playback_ready`."""
    global _available
    with _available_lock:
        if _available is None:
            try:
                Gst = Player._gst()
                _available = all(Gst.ElementFactory.find(name) is not None
                                 for name in _ELEMENTS)
            except Exception:
                _log.exception('GStreamer not usable')
                _available = False
        return _available


def playback_ready(key: str, retry) -> bool:
    """Whether an audio control may be offered, without blocking to find out.

    Until GStreamer has been asked once, this asks off the UI thread, says
    False, and calls `retry` when the answer is in, so the surface syncs
    again and gets it at once. A build that cannot play never shows a
    control that would download a file and then reset.
    """
    if _available is not None:
        return _available
    import tasks
    tasks.submit(key=f'playback-probe:{key}',
                 work=lambda _t: playback_available(),
                 apply=lambda _ok: retry(),
                 on_error=lambda _e: None)
    return False
