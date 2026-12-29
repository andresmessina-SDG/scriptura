"""The Today page — a calm pre-reading landing surface ("Morning Office").

Shown once per session over the reading layout when the app opens (opt-out
via the menu panel's "Open to Today" switch). Printed like a prayer book, in
the reader's ink and one red: the date, the active plan's day as a serif hero
line, its doors (begin, listen, write), and a card for prayer — the day's
collect when a church calendar is chosen, Daily Light on the Daily Path
otherwise. The card scrolls inside itself; the page never does.

The page is deliberately standalone: it composes reading_plans, the
last-position settings, and the devotional bridge, and never touches
BiblePane internals. Any action on it navigates in and the surface slides
away; Esc skips it; nothing on it demands anything (GUIDANCE §9 — calm
technology, no gamification).
"""

import datetime
import html
import logging
import unicodedata
import math
import re
from dataclasses import dataclass, field

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Graphene', '1.0')
gi.require_version('Gsk', '4.0')
from gi.repository import (Gdk, GLib, GObject, Graphene, Gsk, Gtk, Adw, Pango,
                           PangoCairo)

_log = logging.getLogger('scriptura.today')

# Slavonic and Greek carry their accents as COMBINING marks, and a mark is
# only drawn over its letter when the font gives it zero advance. Georgia —
# a reading face the picker offers, and one people choose — does not: at 19px
# the acute takes 13px of its own, wider than the letter it belongs to, so
# «Све́тлую» draws as "Све ́тлую" with the mark stranded after the vowel. The
# reading pane already guards Greek and Hebrew this way (page_markup._GREEK_FONT);
# the Today epigraph takes the reader's chosen family too, and until the
# Orthodox tradition began carrying Church Slavonic there was nothing
# accented for it to render.
#
# A Pango attribute rather than a CSS class: it does not depend on winning a
# cascade against the family this label is given live, and it is measurable —
# with it the acute's advance goes from 13px to 0 in roman and italic alike.
_MARK_SAFE_SERIF = 'Noto Serif, DejaVu Serif, Source Serif 4, serif'
_COMBINING_MARK = re.compile('[\u0300-\u036f]')


def _mark_safe_attrs(text: str) -> 'Pango.AttrList | None':
    """A font attribute for text whose marks must sit on their letters, or
    None when there are none and the reader's own face should stand."""
    if not _COMBINING_MARK.search(text):
        return None
    attrs = Pango.AttrList()
    attrs.insert(Pango.attr_family_new(_MARK_SAFE_SERIF))
    return attrs


import reading_plans
from reading_plans import passage_parts
import scribal_field
from a11y import set_accessible_label
from gtk_utils import DelayedPulse, text_scale
from menu_rows import short_title
from i18n import (_, C_, N_, book_label, format_date, month_name, ngettext,
                  weekday_name)

# Longest devotional quote the card sets for a module other than Daily Light
# — beyond this it is cut at a word boundary. Opening quotes are a verse
# line, almost always shorter; the cap only guards against chatty modules.
_EPIGRAPH_MAX = 240

# The card's measure: narrower than the column it sits in, so the page's
# centre of gravity stays the day's reading and not its prayer.
_CARD_MEASURE = 560

# The card's height ceilings, tallest first. On a short window the card gives
# way before the title does (_fit_hero): it scrolls inside itself, so a lower
# ceiling costs the reader a scroll, where a smaller title costs the page.
_CARD_HEIGHTS = (196, 160, 120)

# The card's height when it is let be as tall as its text: the page fits it
# first, and only a page that cannot fit it makes it scroll.
_CARD_NATURAL = 4000

# The one colour on the page that is not the reader's ink: the rubric red of
# a prayer book, for its headings, its ornament and its initial. The same red
# for every tradition, with a lighter cast on a dark paper.
_RUBRIC_LIGHT = '#9b3a2e'
_RUBRIC_DARK = '#d98a74'

# ── The paper ─────────────────────────────────────────────────────────────
# The surface was laid paper — the wire marks of a mould — until the page
# gained an abecedary to stand on. Laid paper is the substrate of a PRINTED
# Bible and its 5px pitch ran a second rhythm under the letters' 44px one;
# the ground is now prepared skin, with the alphabet written in the margins.
# See scribal_field, which draws it.
#
# Every stroke there is still the reader's OWN ink, so sepia, a dark paper
# and the Night Light dusk blend all carry for free and the page never gains
# a colour that did not come from it (the material rule the listening pill
# set — GUIDANCE §9).
_VIGNETTE_ALPHA = 0.032

# Ornament: the headpiece that opens the page (a lozenge between two rules)
# and the tailpiece that closes it (an asterism of three). Drawn as paths,
# never typed — a fleuron character would depend on a font the reader may
# have swapped out, and Georgia has no ornament block at all.
_ORNAMENT_ALPHA = 0.22

# Daily Light's own SWORD key; a reader with no devotional is offered it.
DAILY_LIGHT = 'Daily'

# The margin rail's measure: what the date line asks for whole in the widest
# language the app ships — English 207px, Russian 259, Spanish 265 (measured)
# — because the rail's first line is a date, and a date that folds reads as a
# mistake. Sized for English alone it folded in both other languages.
#
# A size request is a MINIMUM and cannot cap a wrapping label — left to it the
# rail measured 275px and shouldered the column off the page's centre. Only
# max-width-chars caps a label's natural width, so the rail's measure is set
# in characters and the pixel figure is the floor beneath it.
# Shares of the page's spare height above and below the type block. The
# block rises by slack x (below - above) / (2 x total) — a tenth here.
_RISE_ABOVE = 2
_RISE_BELOW = 3

# The margins either side of the column. The default gutter is the mark's
# own width plus its gap from the type; the wide one is what the rail asks
# for, and the marks simply move to its inner edge.
# The page's three spacings, on the house 4px grid. Its gap ladder used to
# run 20-6-30-14-8-24-16-16-28-32, where the difference between "inside a
# group" and "between groups" was about 8px and the whole column therefore
# read as one evenly-spread list.
_GAP_TIGHT = 8     # lines of one voice (date and designation)
_GAP_CLOSE = 12    # within a block (reference, its verse, its whisper)
_GAP_BLOCK = 40    # between the page's blocks

# The doors under the hero: Begin, Listen, Write.
_ACTION_GAP = 10

# How long the page's size must hold still before its ground is struck
# again. A sheet costs ~43ms and the page is re-sized on every frame of a
# window drag and of its own slide, so redrawing per size is exactly the
# per-frame cost the sheet was made to avoid — and a size-keyed cache cannot
# help, because every frame is a new key. The last sheet is stretched over
# the new size meanwhile, which nothing can see on a cloud and on letters at
# three per cent ink.
_SHEET_SETTLE_MS = 120

_RAIL_WIDTH = 268
_RAIL_MARGIN = 36
_RAIL_CHARS = 34

# The wide margin is the rail's own measure; the marks move to its inner edge.
_GUTTER_WIDE = _RAIL_WIDTH + _RAIL_MARGIN

# Where the rail opens: the first width at which a page carrying one still
# gives the column everything it would have had without it.
_WIDE_AT = 720 + 2 * _GUTTER_WIDE

# The hero's size at each breakpoint ('' is the default width; the CSS sets
# the same 42px). A Pango attribute, not a `.today-wide` CSS rule: a
# breakpoint applies inside size-allocate, where a class change is only
# restyled on the NEXT frame. At launch that frame came ~330ms later, so the
# page opened at 42px and then jumped to 54. An attribute lands in the
# allocation that set it.
_HERO_PX = {'narrow': 32, '': 42, 'wide': 54}
# The least the hero comes down to when the day's readings would otherwise
# make the page scroll (_fit_hero): still a size over the verse under it.
_HERO_LEAST_PX = 26
# Progressive vertical spacing tiers (outer, block, close, tight) on the 4px
# grid. Default keeps the page's generous 40/40/12/8 breathing room whenever
# it fits; tighter tiers reclaim empty whitespace on short viewports or long
# collects/8-passage days so the Today page stays scroll-free.
_SPACING_TIERS = (
    (40, _GAP_BLOCK, _GAP_CLOSE, _GAP_TIGHT),
    (24, 24, 8, 6),
    (12, 16, 6, 4),
    (8, 12, 4, 4),
    (4, 8, 4, 2),
)


def _stop(offset: float, color: 'Gdk.RGBA') -> 'Gsk.ColorStop':
    stop = Gsk.ColorStop()
    stop.offset = offset
    stop.color = color
    return stop


def _draw_lozenge(cr, cx, cy, r):
    cr.move_to(cx, cy - r)
    cr.line_to(cx + r, cy)
    cr.line_to(cx, cy + r)
    cr.line_to(cx - r, cy)
    cr.close_path()
    cr.fill()


def _strip_tags(fragment: str) -> str:
    # sword_bridge.plain_text, not a local strip: a bare one leaves the
    # space its tag stood in sitting before the comma, and the epigraph
    # read "loved the world , that he gave".
    import sword_bridge
    return sword_bridge.plain_text(fragment)


# Hour from which the epigraph takes a two-section devotional's *evening*
# portion (SME-style modules pack morning + evening into one entry).
# Evensong hour — a starting value, tunable to taste.
EVENING_HOUR = 16

_QUOTE_RE = re.compile(
    r'<hi\b[^>]*type=["\']italic["\'][^>]*>(.*?)</hi>', re.DOTALL)
_REF_RE = re.compile(r'<reference\b[^>]*>(.*?)</reference>', re.DOTALL)


def parse_epigraph(raw_osis: str, evening: bool = False) -> tuple[str, str] | None:
    """Extract (quote, reference_display) from a devotional entry's raw OSIS.

    Devotional sections open with an italic scripture line plus a
    <reference> link. When the entry carries two such sections (Morning &
    Evening in one entry, SME-style) and `evening` is set, the second
    section's quote is taken — the foot of the page stays truthful to the
    hour. Titles part the two where the module has them: a paragraph of the
    text itself can hold italics and a reference too. Returns None
    when there's no usable quote — the epigraph is whole or not at all."""
    if not raw_osis:
        return None
    readings = raw_osis.split('<title')[1:]
    if len(readings) > 1:
        raw_osis, evening = readings[evening], False
    # Prefer a proper section block (italic + reference in one <p>); fall
    # back to the whole entry for unstructured modules.
    sections = [p for p in re.findall(r'<p\b[^>]*>(.*?)</p>', raw_osis, re.DOTALL)
                if _QUOTE_RE.search(p) and _REF_RE.search(p)]
    if len(sections) >= 2 and evening:
        target = sections[1]
    elif sections:
        target = sections[0]
    else:
        target = raw_osis
    quote_m = _QUOTE_RE.search(target)
    if not quote_m:
        return None
    quote = _strip_tags(quote_m.group(1)).strip('"“”')
    if not quote:
        return None
    if len(quote) > _EPIGRAPH_MAX:
        cut = quote.rfind(' ', 0, _EPIGRAPH_MAX)
        quote = quote[:cut if cut > 0 else _EPIGRAPH_MAX].rstrip(' ,;:') + '…'
    ref_m = _REF_RE.search(target)
    ref = _strip_tags(ref_m.group(1)) if ref_m else ''
    return quote, ref


@dataclass
class Card:
    """What the prayer card holds. `body` paragraphs and `lead` are Pango
    markup, escaped; `offer` asks for a door to Daily Light instead of text."""
    heading: str
    lead: str = ''
    body: list[str] = field(default_factory=list)
    source: str = ''
    offer: bool = False
    #: Scripture proofs: dicts of book, chapter, verses (as printed), verse
    proofs: list[dict] = field(default_factory=list)
    #: a second section under a rule, in the same scrolling sheet
    then: 'Card | None' = None
    #: the second section is the day's own, and does not give way to room
    keep_then: bool = False


_DL_SECTION = re.compile(r'<i>\s*(Morning|Evening)\s*</i>\s*:', re.I)
_DL_REF = re.compile(r'<scripRef\b[^>]*>(.*?)</scripRef>', re.S)
_DL_PARA = re.compile(r'<br\s*/?>\s*<br\s*/?>')
_DL_SUPPLIED = re.compile(r'\[([^\]]+)\]')


def _dl_markup(text: str) -> str:
    """One Daily Light paragraph as markup: its line breaks closed up, the
    verses run on with an em dash as the printed book sets them, and the
    words the KJV translators supplied — bracketed in the module — set in
    italic, as a KJV prints them."""
    text = html.unescape(re.sub(r'<[^>]+>', ' ', text))
    text = re.sub(r'\s+', ' ', text).strip()
    text = re.sub(r'\s*--\s*', '\u2014', text)
    return _DL_SUPPLIED.sub(r'<i>\1</i>', html.escape(text, quote=False))


def parse_daily_light(raw: str, evening: bool = False) -> dict | None:
    """Daily Light's portion for the hour: {'lead', 'body', 'refs'}, or None.

    The module is ThML, one entry a day holding both portions: an italic
    "Morning:" or "Evening:", the portion's key verse, its paragraphs, and
    the references in <scripRef> runs at the foot. Every word of it is
    Scripture, so nothing is cut."""
    if not raw:
        return None
    parts = _DL_SECTION.split(raw)
    sections = {parts[i].lower(): parts[i + 1]
                for i in range(1, len(parts) - 1, 2)}
    text = sections.get('evening' if evening else 'morning') or sections.get(
        'morning')
    if not text:
        return None
    refs = ' '.join(re.sub(r'\s+', ' ', r).strip()
                    for r in _DL_REF.findall(text))
    paras = [p for p in (_dl_markup(chunk) for chunk in
                         _DL_PARA.split(_DL_REF.sub('', text))) if p]
    if not paras:
        return None
    return {'lead': paras[0], 'body': paras[1:], 'refs': refs}


def fetch_card(collect_key: str | None = None, language: str = 'en',
               tradition: str | None = None,
               catechism_start: str | None = None,
               day: datetime.date | None = None) -> Card | None:
    """Today's prayer card, or None when there is nothing to set.

    The Baptist tradition keeps the week's catechism question, and on the
    Lord's Day the Confession on that day with the new question under it.
    The day's collect wins when a church calendar is chosen: the reader asked
    to be shown their tradition's day. Otherwise Daily Light on the Daily
    Path — Scripture only, so every reader can pray it — and failing that
    any devotional the reader has installed. A reader with none, in a
    language Daily Light is written in, is offered it.
    Blocking SWORD work — call from a task worker or before the first frame.
    """
    if tradition == 'baptist':
        return _baptist_card(day or datetime.date.today(), catechism_start,
                             language)
    if collect_key:
        import collects
        found = collects.collect_for(collect_key, language)
        if found:
            return Card(heading=_('The Collect'),
                        body=[html.escape(found[0], quote=False)],
                        source=found[1])
    return _devotional_card(language)


def _baptist_card(day: datetime.date, start: str | None,
                  language: str) -> Card:
    import catechism
    q = catechism.question_for(day, start)
    asked = Card(heading=_('For prayer this week'),
                 lead=html.escape(q['q'], quote=False),
                 body=[html.escape(q['a'], quote=False)],
                 source=_('Baptist Catechism, 1695 · Question {n}').format(
                     n=q['n']),
                 proofs=q['proofs'])
    if day.weekday() == 6:
        asked.heading = _('For the household tonight')
        return Card(heading=_('From the Confession'),
                    body=[html.escape(catechism.LORDS_DAY_TEXT,
                                      quote=False)],
                    source=_('Second London Confession, 1689 · 22.7'),
                    proofs=catechism.LORDS_DAY_PROOFS, then=asked,
                    keep_then=True)
    asked.then = _devotional_card(language)
    return asked


def _devotional_card(language: str) -> Card | None:
    import daily_readings
    import sword_bridge
    evening = datetime.datetime.now().hour >= EVENING_HOUR
    hour = _('Evening') if evening else _('Morning')
    installed = sword_bridge.installed_devotional_modules()
    if DAILY_LIGHT in installed:
        portion = parse_daily_light(
            daily_readings.get_devotional_raw(DAILY_LIGHT), evening)
        if portion:
            return Card(heading=f'Daily Light \u00b7 {hour}',
                        lead=portion['lead'], body=portion['body'],
                        source=portion['refs'])
    for name in installed:
        if name == DAILY_LIGHT:
            continue
        parsed = parse_epigraph(daily_readings.get_devotional_raw(name), evening)
        if parsed:
            quote, ref = parsed
            desc = sword_bridge.module_info(name)['description'] or name
            # Module descriptions often carry a subtitle after a colon
            # ("… Morning and Evening: Daily Readings") — too loud for a
            # heading. The reference's own colons are never touched.
            desc = desc.split(':', 1)[0].strip()
            return Card(heading=desc,
                        body=['\u201c' + html.escape(quote, quote=False)
                              + '\u201d'],
                        source=ref)
    if language == 'en' and DAILY_LIGHT not in installed:
        return Card(heading='Daily Light', offer=True)
    return None


def proof_markup(proofs: list[dict]) -> str:
    """The proofs as links, `2 Timothy 3:16 · Ephesians 2:20`; each link's
    target is its index into `proofs`."""
    links = []
    for i, p in enumerate(proofs):
        ref = f'{book_label(p["book"])} {p["chapter"]}'
        if p['verses']:
            ref += f':{p["verses"]}'
        links.append(f'<a href="{i}">{html.escape(ref)}</a>')
    return '  \u00b7  '.join(links)


#: Books whose Mass reading is an Epistle; the rest are a Lesson.
_NEW_TESTAMENT_LETTERS = {
    'Romans', '1 Corinthians', '2 Corinthians', 'Galatians', 'Ephesians',
    'Philippians', 'Colossians', '1 Thessalonians', '2 Thessalonians',
    '1 Timothy', '2 Timothy', 'Titus', 'Philemon', 'Hebrews', 'James',
    '1 Peter', '2 Peter', '1 John', '2 John', '3 John', 'Jude', 'Acts',
    'Revelation'}

#: The Prayer Book's name for the book the reader's Bible calls Sirach.
_PRAYER_BOOK_NAMES = {'Sirach': N_('Ecclesiasticus')}


def lessons_markup(lessons: list[dict], start: int = 0) -> str:
    """The office's lessons, `Isaiah 30:1–26 · John 4`. Each is a link
    whose target is its index into `lessons`; an Apocrypha lesson says so,
    and is plain text when no installed Bible holds it (no 'module')."""
    parts = []
    for i, lesson in enumerate(lessons):
        name = _PRAYER_BOOK_NAMES.get(lesson['book'])
        ref = '{book} {ref}'.format(
            book=_(name) if name else book_label(lesson['book']),
            ref=lesson['ref']).strip()
        text = html.escape(ref)
        if (lesson.get('apocrypha') or lesson.get('deuterocanon')) \
                and not lesson.get('module'):
            parts.append(text)
        else:
            parts.append(f'<a href="{start + i}">{text}</a>')
        if lesson.get('apocrypha'):
            parts[-1] += ' <span size="80%">{}</span>'.format(
                html.escape(_('(Apocrypha)')))
    return '  \u00b7  '.join(parts)


def psalms_title(psalms: list[dict]) -> str:
    """The office's psalms as the page's title: "Psalms 75–77", "Psalm 78",
    "Psalm 119:1–32", "Psalms 19, 45, 85"."""
    numbers = [p['psalm'] for p in psalms]
    if len(psalms) == 1:
        p = psalms[0]
        n = str(p['psalm'])
        if 'from' in p:
            n += f':{p["from"]}\u2013{p["to"]}'
        return _('Psalm {n}').format(n=n)
    if numbers == list(range(numbers[0], numbers[-1] + 1)):
        n = f'{numbers[0]}\u2013{numbers[-1]}'
    else:
        n = ', '.join(str(x) for x in numbers)
    return _('Psalms {n}').format(n=n)


def fetch_office(day: datetime.date, hour: int) -> dict:
    """The day's Morning or Evening Prayer (Evening from EVENING_HOUR), as
    populate() takes it. An Apocrypha lesson is given a Bible to open in
    when one that holds it is installed."""
    import lectionary
    import sword_bridge
    evening = hour >= EVENING_HOUR
    psalms, proper = lectionary.psalms(day, evening)
    lessons = lectionary.lessons(day, evening)
    for i, lesson in enumerate(lessons):
        if lesson.get('apocrypha'):
            held = [m for m in _bibles()
                    if sword_bridge.module_has_book(m, lesson['book'])]
            if held:
                lessons[i] = dict(lesson, module=held[0])
    return {'evening': evening, 'psalms': psalms, 'proper': proper,
            'day': lectionary.psalter_day(day), 'lessons': lessons}


DOUAY_RHEIMS = 'DRC'

#: Books whose Vulgate chapters run past the app's numbering: a lesson in
#: the additions to them is shown as text, as no chapter would open.
_VULGATE_ADDITIONS = {'Esther', 'Daniel'}


def _bibles() -> list[str]:
    """The installed Bibles, KJVA first: a commentary or a lexicon that
    holds a book is not a Bible to open a lesson in."""
    import content
    names = content.text_bible_names()
    return sorted(names, key=lambda m: m != 'KJVA')


def fetch_mass(day: datetime.date, language: str) -> dict | None:
    """The day's Mass, as populate() takes it: its Gospel for the title and
    its Epistle (or Lesson) under it, both opening in the Douay-Rheims when
    that is installed. Where it is not, a lesson from the books a Protestant
    Bible leaves out opens in a Bible that holds it, and an English page
    offers the Douay-Rheims. None on a day with no Mass."""
    import lectionary
    import sword_bridge
    mass = lectionary.mass(day)
    if mass is None:
        return None
    installed = _bibles()
    drc = DOUAY_RHEIMS in installed
    out: dict = {'mass': True, 'offer_bible': language == 'en' and not drc}
    for key in ('epistle', 'gospel'):
        lesson = dict(mass[key]) if mass[key] else None
        if (lesson and lesson.get('deuterocanon')
                and lesson['book'] in _VULGATE_ADDITIONS):
            pass    # Esther 13 and Daniel 13-14 have no place in the app's numbering
        elif lesson and drc:
            lesson['module'] = DOUAY_RHEIMS
        elif lesson and lesson.get('deuterocanon'):
            held = [m for m in installed
                    if sword_bridge.module_has_book(m, lesson['book'])]
            if held:
                lesson['module'] = held[0]
        out[key] = lesson
    return out


def fetch_liturgy(day, old_calendar: bool):
    """The Divine Liturgy's readings, as populate() takes them: the first
    Gospel for the title, the Epistles under it, any further Gospel after
    them. None on a day with no Liturgy in the table."""
    import lectionary
    found = lectionary.liturgy(day, old_calendar)
    if found is None:
        return None
    return {'mass': True, 'liturgy': True, 'offer_bible': False,
            'epistle': found['epistles'][0] if found['epistles'] else None,
            'gospel': found['gospels'][0],
            'epistles': found['epistles'], 'gospels': found['gospels']}


class _Viewport(Gtk.ScrolledWindow):
    """The page's scroller, which asks for the hero to be fitted again when
    its size changes (after the layout pass: the fit changes what is in
    it), as the hymnal's stand does."""

    def __init__(self, on_resize):
        super().__init__(vexpand=True)
        self._on_resize = on_resize
        self._size = (0, 0)
        self._idle_id = 0
        self.connect('unrealize', self._on_unrealize)

    def _on_unrealize(self, *_a):
        if self._idle_id:
            GLib.source_remove(self._idle_id)
            self._idle_id = 0

    def do_size_allocate(self, width, height, baseline):
        Gtk.ScrolledWindow.do_size_allocate(self, width, height, baseline)
        if (width, height) != self._size:
            self._size = (width, height)
            if not self._idle_id:
                # ahead of the frames: an idle's own priority would wait out
                # the slide that brings the page in, and the hero jump after it
                self._idle_id = GLib.idle_add(
                    self._resized, priority=GLib.PRIORITY_DEFAULT)

    def _resized(self):
        self._idle_id = 0
        self._on_resize()
        return GLib.SOURCE_REMOVE


class _Sheet(Gtk.ScrolledWindow):
    """The card's scroller. Where there is more text above or below, that
    edge fades into the paper instead of cutting a line in half — and only
    there: a card that fits, or a reader at the top, sees a plain edge."""

    _FADE_TOP = 16
    _FADE_BOTTOM = 28

    def __init__(self):
        super().__init__()
        self.get_vadjustment().connect('value-changed',
                                       lambda *_a: self.queue_draw())
        self.get_vadjustment().connect('changed',
                                       lambda *_a: self.queue_draw())

    def do_snapshot(self, snapshot):
        adj = self.get_vadjustment()
        w, h = self.get_width(), self.get_height()
        above = adj.get_value() > 0.5
        below = adj.get_value() + adj.get_page_size() < adj.get_upper() - 0.5
        if not (above or below) or h <= self._FADE_TOP + self._FADE_BOTTOM:
            Gtk.ScrolledWindow.do_snapshot(self, snapshot)
            return
        black, clear = Gdk.RGBA(), Gdk.RGBA()
        black.alpha = 1.0
        clear.alpha = 0.0
        stops = [_stop(0.0, clear if above else black),
                 _stop(self._FADE_TOP / h, black),
                 _stop(1.0 - self._FADE_BOTTOM / h, black),
                 _stop(1.0, clear if below else black)]
        snapshot.push_mask(Gsk.MaskMode.ALPHA)
        snapshot.append_linear_gradient(
            Graphene.Rect().init(0, 0, w, h),
            Graphene.Point().init(0, 0), Graphene.Point().init(0, h), stops)
        snapshot.pop()
        Gtk.ScrolledWindow.do_snapshot(self, snapshot)
        snapshot.pop()


def _week_line(day: datetime.date) -> str:
    """Under the week's letters: what the Lord's Day is, on it, and when it
    comes, on the other six."""
    if day.weekday() == 6:
        return _('The first day of the week, on which Christ rose.')
    if day.weekday() == 5:
        return _('The Lord’s Day comes tomorrow.')
    sunday = day + datetime.timedelta(days=6 - day.weekday())
    return _('The Lord’s Day comes on {day}, {date}.').format(
        day=weekday_name(6),
        date=C_('date, day and month', '{day} {month}').format(
            day=sunday.day, month=month_name(sunday.month)))


class _WeekStrip(Gtk.DrawingArea):
    """The week as seven letters, Lord's Day first: its letter in the
    rubric, today's in full ink with a point under it, the rest faint."""

    _STEP = 22

    def __init__(self, view):
        super().__init__()
        self._view = view
        self._today = 0              # 0 = the Lord's Day … 6 = Saturday
        self.fit_text()
        self.set_draw_func(self._draw)

    def fit_text(self) -> None:
        """The strip's size, for letters that Large Text enlarges."""
        self._step = self._STEP * text_scale(self)
        self.set_content_width(round(self._step * 7))
        self.set_content_height(round(24 * text_scale(self)))
        self.queue_draw()

    def set_day(self, day: datetime.date) -> None:
        self._today = (day.weekday() + 1) % 7
        self.queue_draw()

    def _draw(self, _area, cr, width, _height):
        ink = Gdk.RGBA()
        ink.parse(self._view._ink)
        red = Gdk.RGBA()
        red.parse(self._view._rubric)
        layout = self.create_pango_layout('')
        font = Pango.FontDescription.from_string('Sans Semi-Bold 10')
        layout.set_font_description(font)
        x0 = (width - self._step * 7) / 2
        for i in range(7):
            # Monday is 0 to weekday_name; the strip starts on Sunday (6).
            letter = weekday_name((i + 6) % 7)[:1].upper()
            layout.set_text(letter, -1)
            lw, lh = layout.get_pixel_size()
            colour = red if i == 0 else ink
            alpha = 1.0 if i in (0, self._today) else 0.4
            cr.set_source_rgba(colour.red, colour.green, colour.blue, alpha)
            cx = x0 + self._step * i + self._step / 2
            cr.move_to(cx - lw / 2, 0)
            PangoCairo.show_layout(cr, layout)
            if i == self._today:
                cr.arc(cx, lh + 5, 1.6, 0, 2 * math.pi)
                cr.fill()


class TodayView(Gtk.Box):
    """The Morning Office surface. The window owns showing/dismissing it;
    this widget owns its content and look."""

    _paint_failed = False

    def __init__(self, on_begin, on_continue, on_choose_plans,
                 on_listen=None, on_write=None, on_add_daily=None,
                 on_add_bible=None,
                 on_open_ref=None, on_sermon=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class('today-view')
        self._on_begin = on_begin
        self._on_continue = on_continue
        self._on_choose_plans = on_choose_plans
        self._on_listen = on_listen
        self._on_write = on_write
        self._on_add_daily = on_add_daily
        self._on_add_bible = on_add_bible
        self._on_open_ref = on_open_ref
        self._on_sermon = on_sermon
        #: the Baptist tradition's Lord's Day: its own title and doors
        self.is_lords_day = False
        self.is_office = False
        self._baptist = False
        #: the Bible Begin opens in, when the day names one (the Mass)
        self._begin_module: str | None = None
        #: the card's text before its red initial, which follows the theme
        self._card_text = ''
        # (book, chapter, verse) for the plan day; verse 0 is the chapter's top
        self._begin_target: tuple[str, int, int] | None = None
        self._continue_target = None   # (book, chapter) for last position
        self._mode = ''          # '' | 'narrow' | 'wide' (breakpoints)
        #: the hero's parts (passage_parts), which _set_hero joins
        self._hero_parts: list[str] = []
        self._fit_idle = 0
        self._marks_move_queued = False
        self._church_line = None
        self._css = Gtk.CssProvider()
        self.get_style_context().add_provider(
            self._css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._serif_css = Gtk.CssProvider()
        # Everything struck from the reader's ink, paper and the rubric: a
        # provider styles only the widget it is added to, so it goes on each
        # one that needs it (_dress).
        self._ink_css = Gtk.CssProvider()
        self._ink = '#888888'
        self._rubric = _RUBRIC_LIGHT
        self._card_cap = _CARD_HEIGHTS[0]
        self._more_wanted = False
        self._more_kept = False
        self._more_offer = False
        self._surface = '#ffffff'
        self._sheet = None          # the ground, struck once and kept
        self._sheet_for = None      # what it was struck for
        self._sheet_timer = 0

        # No vexpand: the row takes the height of its type and the page's
        # spacers place it. With it the clamp swallowed the page's slack and
        # left the column standing at the top of a tall empty box.
        self._clamp = clamp = Adw.Clamp(
            maximum_size=720, tightening_threshold=640, hexpand=True)
        v = self._column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        v.set_margin_top(40)
        v.set_margin_bottom(40)
        v.set_margin_start(24)
        v.set_margin_end(24)
        clamp.set_child(v)
        # The page is a column, with a margin either side only at the wide
        # breakpoint, where the left one carries the rail (the date as a
        # Kalendar heading) and the right one balances it so the column stays
        # on the page's centre. The rail sits at the head of its margin, so
        # its first line lands on the column's first line with no arithmetic.
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._margin_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._margin_left.append(self._build_rail())
        self._margin_right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        row.append(self._margin_left)
        row.append(clamp)
        row.append(self._margin_right)
        # The row as a whole is clamped to the column plus its two margins.
        # Without it the page's spare width went to the inner clamp, which
        # then centred the column inside ITSELF.
        self._row_clamp = Adw.Clamp(maximum_size=720,
                                    tightening_threshold=720)
        self._row_clamp.set_child(row)

        # Optically centred, not geometrically: a block of type set on the
        # exact middle of a page reads as having sunk. The rise is bought by
        # splitting the page's slack 2:3 between the spacers above and below
        # — a tenth of whatever is spare, the printer's ~5% — rather than
        # with a fixed margin, which measured as part of the page's minimum
        # height and made a 700px window overflow by the rise's own amount.
        # NOT `for _ in ...`: `_` is gettext, and naming a loop variable after
        # it shadows the catalogue for the whole function (the trap this
        # file's own i18n notes already record).
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for _i in range(_RISE_ABOVE):
            page.append(Gtk.Box(vexpand=True))
        page.append(self._row_clamp)
        for _i in range(_RISE_BELOW):
            page.append(Gtk.Box(vexpand=True))

        # vexpand so the page fills the view; without it the box packs it at
        # its natural height and everything inside centres within that shrunk
        # block, sitting low on the surface.
        page.set_vexpand(True)

        # A short window must not cost the reader the foot of the page: the
        # page's blocks are 40px apart now and the day's verse is on it, so
        # the full state asks for 748px where a 700px window had been clipping
        # the tailpiece off. The viewport gives the page the whole height
        # whenever there is enough of it — the spacers still centre the type
        # and nothing scrolls — and hands back a scroll only when there is not.
        #
        # The page answers the width it is GIVEN, not the window's: on a
        # split screen this surface is a pane, and a breakpoint read off the
        # window would set a 54px hero in a 500px column. An
        # Adw.BreakpointBin measures its own allocation, which is the pane.
        bin_ = Adw.BreakpointBin(width_request=300, height_request=200)
        # The scroller goes INSIDE the bin, not around it: a BreakpointBin
        # reports its own size request as its minimum and lets its child
        # overflow, so a viewport above it believes the page fits and squeezes
        # it instead of scrolling.
        scroller = _Viewport(self._fit_hero)
        self._scroller = scroller
        self._page_box = page
        # EXTERNAL, not NEVER: NEVER makes the page's least width the
        # scroller's own, and a line too long for a narrow pane then hides
        # the pane's true width from _fold_lines.
        scroller.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(page)
        bin_.set_child(scroller)
        self._narrow_bp = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse('max-width: 640sp'))
        self._narrow_bp.add_setter(clamp, 'maximum-size', 560)
        self._narrow_bp.add_setter(clamp, 'tightening-threshold', 480)
        self._narrow_bp.add_setter(self._row_clamp, 'maximum-size', 560)
        self._narrow_bp.add_setter(self._row_clamp, 'tightening-threshold', 560)
        self._narrow_bp.connect('apply', lambda _b: self._set_mode('narrow'))
        self._narrow_bp.connect('unapply', lambda _b: self._set_mode(''))
        # 1328 is where the rail starts costing nothing: the two margins
        # take 2 x 304px, so at 1328 the column is still the 720 it gets
        # without a rail, and every pixel past that goes to the column until
        # it reaches 780. Set at 1400 — the width at which the column is at
        # its widest — the rail simply never appeared on a 1366px screen,
        # which is most laptops.
        self._wide_bp = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f'min-width: {_WIDE_AT}sp'))
        self._wide_bp.add_setter(clamp, 'maximum-size', 780)
        self._wide_bp.add_setter(clamp, 'tightening-threshold', 700)
        _wide_row = 780 + 2 * _GUTTER_WIDE
        self._wide_bp.add_setter(self._row_clamp, 'maximum-size', _wide_row)
        self._wide_bp.add_setter(self._row_clamp, 'tightening-threshold',
                                 _wide_row)
        self._wide_bp.connect('apply', lambda _b: self._set_mode('wide'))
        self._wide_bp.connect('unapply', lambda _b: self._set_mode(''))
        bin_.add_breakpoint(self._narrow_bp)
        bin_.add_breakpoint(self._wide_bp)

        self.append(bin_)

        # The headpiece: a page of an office book opens with an ornament,
        # and this one sets the date line under something rather than under
        # nothing.
        self._headpiece = self._build_ornament(self._draw_headpiece, 140, 12)
        self._headpiece.set_margin_bottom(_GAP_BLOCK)
        v.append(self._headpiece)

        def _centered(label: Gtk.Label) -> Gtk.Label:
            """Multi-line voice (hero, epigraph verse): wraps at the clamp."""
            label.set_halign(Gtk.Align.CENTER)
            label.set_justify(Gtk.Justification.CENTER)
            label.set_wrap(True)
            label.set_natural_wrap_mode(Gtk.NaturalWrapMode.NONE)
            return label

        def _line(label: Gtk.Label) -> Gtk.Label:
            """One-line voice (the tracked caps lines, the whisper). NEVER
            uses wrap: a letter-spaced label folds its last word even when
            allocated exactly its natural width (measured — GTK rounds the
            tracked width short when it sets the layout width), so a line
            that must stay a line gets no layout width at all. One longer
            than the page is wide is folded by _fold_lines."""
            label.set_halign(Gtk.Align.CENTER)
            label.set_justify(Gtk.Justification.CENTER)
            label.set_wrap(False)
            return label

        self._eyebrow = _line(Gtk.Label())
        self._eyebrow.add_css_class('today-eyebrow')
        v.append(self._eyebrow)

        # Church-year line (opt-in via the church_calendar setting): a
        # second whisper under the date, e.g. "The Sixth Sunday after
        # Trinity". Hidden when the setting is None or nothing applies.
        self._church = _line(Gtk.Label())
        self._church.add_css_class('today-church')
        self._church.set_margin_top(_GAP_TIGHT)
        self._church.set_visible(False)
        v.append(self._church)

        # The Baptist tradition's week: seven letters with the Lord's Day in
        # the rubric, and a line saying when it comes.
        self._week = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._week.set_halign(Gtk.Align.CENTER)
        self._week.set_margin_top(_GAP_CLOSE)
        self._week_strip = _WeekStrip(self)
        self._week_strip.set_halign(Gtk.Align.CENTER)
        self._week.append(self._week_strip)
        self._week_line = _line(Gtk.Label())
        self._week_line.add_css_class('today-week-line')
        self._week_line.get_style_context().add_provider(
            self._serif_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._week.append(self._week_line)
        self._week.set_visible(False)
        v.append(self._week)

        self._kicker = _line(Gtk.Label())
        self._kicker.add_css_class('today-kicker')
        self._tick = Gtk.Image.new_from_icon_name(
            'scriptura-object-select-symbolic')
        self._tick.add_css_class('today-kicker')
        self._tick.set_tooltip_text(C_('a day of a plan', 'Read'))
        set_accessible_label(self._tick, C_('a day of a plan', 'Read'))
        self._kicker_row = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self._kicker_row.append(self._kicker)
        self._kicker_row.append(self._tick)
        self._kicker_row.set_margin_top(_GAP_BLOCK)
        self._kicker.bind_property('visible', self._kicker_row, 'visible',
                                   GObject.BindingFlags.SYNC_CREATE)
        v.append(self._kicker_row)

        self._passage = _centered(Gtk.Label())
        self._passage.add_css_class('today-passage')
        self._passage.set_margin_top(_GAP_CLOSE)
        self._passage.get_style_context().add_provider(
            self._serif_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        v.append(self._passage)

        # The Lord's Day's verse, under its title.
        self._verse = _centered(Gtk.Label(use_markup=True))
        self._verse.add_css_class('today-verse')
        self._verse.set_margin_top(_GAP_CLOSE)
        self._verse.get_style_context().add_provider(
            self._serif_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._verse.set_visible(False)
        self._verse.connect('activate-link', self._on_proof_link)
        self._dress(self._verse)
        v.append(self._verse)

        # The doors: Begin in ink, Listen and Write beside it as outlines.
        # One row at the default and wide widths; at narrow Begin takes the
        # row and the other two share the one under it (_place_actions).
        self._actions = Gtk.Grid(column_spacing=_ACTION_GAP,
                                 row_spacing=_ACTION_GAP)
        self._actions.set_halign(Gtk.Align.CENTER)
        self._actions.set_margin_top(_GAP_BLOCK)
        v.append(self._actions)

        self._begin_btn = Gtk.Button()
        self._begin_btn.add_css_class('today-begin')
        self._begin_btn.connect('clicked', self._on_begin_clicked)
        self._dress(self._begin_btn)
        self._actions.attach(self._begin_btn, 0, 0, 1, 1)
        self._listen_btn = self._build_listen()
        self._actions.attach(self._listen_btn, 1, 0, 1, 1)
        self._write_btn = self._pill(
            'scriptura-document-edit-symbolic', _('Write'),
            self._on_write_clicked)
        self._write_btn.set_tooltip_text(_('Write about today'))
        set_accessible_label(self._write_btn, _('Write about today'))
        self._write_btn.set_visible(self._on_write is not None)
        self._actions.attach(self._write_btn, 2, 0, 1, 1)
        self._actions_key = (False, True, True)

        self._continue_btn = self._quiet_line(
            lambda: self._on_continue(self._continue_target))
        self._continue_btn.set_margin_top(_GAP_CLOSE)
        v.append(self._continue_btn)
        # The second plan, when two are being read.
        self._second_btn = self._quiet_line(
            lambda: self._on_continue(self._second_target))
        v.append(self._second_btn)

        self._card = self._build_card()
        v.append(self._card)

        self._dpi_handler = 0
        self.connect('realize', self._on_realize)
        self.connect('unrealize', self._on_unrealize)

    def _on_realize(self, *_a):
        self._dpi_handler = Gtk.Settings.get_default().connect(
            'notify::gtk-xft-dpi', self._on_text_scale)

    def _on_unrealize(self, *_a):
        if self._dpi_handler:
            Gtk.Settings.get_default().disconnect(self._dpi_handler)
            self._dpi_handler = 0
        if self._fit_idle:
            GLib.source_remove(self._fit_idle)
            self._fit_idle = 0
        if self._sheet_timer:
            GLib.source_remove(self._sheet_timer)
            self._sheet_timer = 0

    # ── The page itself: paper, ornament, and the width it is given ──────

    def do_snapshot(self, snapshot):
        """Paint the laid paper under everything, then the page on top.

        A drawn surface rather than an image: the texture is struck from the
        reader's live ink, so it costs nothing to ship and cannot be the one
        object on the page that did not come from the reader's own choices.

        Render nodes, NOT cairo. Measured at 1366x700: the cairo version cost
        14.3ms a paint, of which the vignette's radial gradient alone was
        12.6, and `append_cairo` also rasterises and uploads a full-window
        surface every frame. The page repaints on every frame of an animation
        — the menu sliding in while this page slides away — so a whole frame
        budget spent on the background is what made opening the menu stall.
        As nodes the same paper is a gradient the GPU draws and ~150 one-pixel
        colour quads.
        """
        w, h = self.get_width(), self.get_height()
        try:
            if w > 0 and h > 0:
                self._snapshot_paper(snapshot, w, h)
        except Exception:
            # The ground is decoration and the page is not. When the sheet
            # raised here the exception left do_snapshot before the line
            # below, so the whole page painted NOTHING — a widget briefly
            # reporting a size cairo will not take cost the reader the words.
            # Nothing under here is ever worth that, so it is caught whole.
            if not self._paint_failed:       # once, not at every frame
                self._paint_failed = True
                _log.exception('painting failed')
        Gtk.Box.do_snapshot(self, snapshot)

    def _ink_rgb(self):
        ink = Gdk.RGBA()
        ink.parse(self._ink)
        return ink.red, ink.green, ink.blue

    def _paper_rgb(self):
        paper = Gdk.RGBA()
        paper.parse(self._surface)
        return paper.red, paper.green, paper.blue

    def _snapshot_paper(self, snapshot, w, h):
        # The slight settling of tone toward the edges that any real sheet
        # has under a lamp, keeping the centre of the page — where the type
        # is — the calmest thing on the surface.
        #
        # Black rather than the reader's ink: the one mark here that is not
        # struck from it, because this is a shadow and not something written.
        # In ink it inverted on a dark paper, the edges LIT UP and the page
        # glowed outward, exactly backwards.
        shadow = Gdk.RGBA()
        shadow.red = shadow.green = shadow.blue = 0.0
        shadow.alpha = _VIGNETTE_ALPHA
        clear = Gdk.RGBA()
        clear.red = clear.green = clear.blue = clear.alpha = 0.0

        # The skin and the writing on it. Drawing it costs ~43ms at
        # 1366x733, so it is struck once and blitted after — see
        # _SHEET_SETTLE_MS for why a size-keyed cache is not enough on its
        # own, and why a stale sheet is stretched rather than redrawn while
        # the page is still moving.
        key = (int(w), int(h), self.get_scale_factor(),
               self._surface, self._ink)
        if key != self._sheet_for:
            if self._sheet is None:
                self._strike_sheet()        # nothing to stretch yet
            else:
                self._arm_sheet()
        if self._sheet is not None:
            snapshot.append_texture(self._sheet,
                                    Graphene.Rect().init(0, 0, w, h))

        radius = math.hypot(w, h) / 2
        snapshot.append_radial_gradient(
            Graphene.Rect().init(0, 0, w, h),
            Graphene.Point().init(w / 2, h / 2), radius, radius, 0.45, 1.0,
            [_stop(0.0, clear), _stop(1.0, shadow)])

    def _strike_sheet(self):
        """Draw the ground for the page's size as it stands now."""
        w, h = self.get_width(), self.get_height()
        scale = self.get_scale_factor()
        texture = scribal_field.sheet(int(w), int(h), scale,
                                      self._paper_rgb(), self._ink_rgb())
        if texture is None:
            return False
        self._sheet = texture
        self._sheet_for = (int(w), int(h), scale, self._surface, self._ink)
        return True

    def _arm_sheet(self):
        """Strike it again once the page has held still."""
        if self._sheet_timer:
            GLib.source_remove(self._sheet_timer)
        self._sheet_timer = GLib.timeout_add(_SHEET_SETTLE_MS,
                                             self._on_sheet_settled)

    def _on_sheet_settled(self):
        self._sheet_timer = 0
        # Not while the page is on its way out. The timer outlives the
        # dismissal — a timeout holds a reference to its own widget — and a
        # 43ms strike landing inside the slide is the per-frame cost this
        # whole arrangement exists to keep off the animation.
        if not self.get_mapped():
            return GLib.SOURCE_REMOVE
        if self._strike_sheet():
            self.queue_draw()
        return GLib.SOURCE_REMOVE

    def _build_ornament(self, draw_func, width, height):
        area = Gtk.DrawingArea()
        area.set_content_width(width)
        area.set_content_height(height)
        area.set_halign(Gtk.Align.CENTER)
        area.set_can_target(False)
        area.set_draw_func(lambda _a, cr, w, h: draw_func(cr, w, h))
        return area

    def _draw_headpiece(self, cr, w, h):
        """Two rules in the ink and, between them, a lozenge between two
        points in the rubric — the page's opening, printed in two colours."""
        r, g, b = self._ink_rgb()
        cx, cy = w / 2, h / 2
        cr.set_source_rgba(r, g, b, _ORNAMENT_ALPHA)
        cr.set_line_width(1.0)
        for direction in (-1, 1):
            cr.move_to(cx + direction * 16, cy + 0.5)
            cr.line_to(cx + direction * (w / 2), cy + 0.5)
        cr.stroke()
        rub = Gdk.RGBA()
        rub.parse(self._rubric)
        cr.set_source_rgba(rub.red, rub.green, rub.blue, 1.0)
        _draw_lozenge(cr, cx, cy, 4.0)
        for direction in (-1, 1):
            cr.arc(cx + direction * 9, cy, 1.3, 0, 2 * math.pi)
            cr.fill()

    def _draw_rail_rule(self, cr, w, h):
        """A short rule in the rubric, under the rail's date."""
        rub = Gdk.RGBA()
        rub.parse(self._rubric)
        cr.set_source_rgba(rub.red, rub.green, rub.blue, 1.0)
        cr.set_line_width(1.0)
        cr.move_to(0, h / 2 + 0.5)
        cr.line_to(w, h / 2 + 0.5)
        cr.stroke()

    def _build_rail(self):
        """The wide-width margin rail: at 1240px and over, the date and the
        day's designation leave the column and stand in the left margin as a
        Kalendar heading, so the width carries something instead of nothing.

        Separate labels rather than the column's own, reparented: these wrap
        and those must not (a tracked label folds its last word — see
        `_line`), and a mode switch that only toggles visibility cannot
        strand a label in the wrong container."""
        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        rail.set_halign(Gtk.Align.START)
        rail.set_valign(Gtk.Align.START)  # its head sits on the column's head
        rail.set_margin_start(_RAIL_MARGIN)
        rail.set_margin_top(40)           # the column's own top margin
        rail.set_size_request(_RAIL_WIDTH, -1)
        # The day's name large and italic in the reading serif, the date in
        # caps under it, then a short rule in the rubric: a Kalendar's head.
        self._rail_day = Gtk.Label(xalign=0.0)
        self._rail_day.add_css_class('today-rail-day')
        self._rail_day.get_style_context().add_provider(
            self._serif_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        rail.append(self._rail_day)
        self._rail_date = Gtk.Label(xalign=0.0, wrap=True,
                                    max_width_chars=_RAIL_CHARS)
        self._rail_date.add_css_class('today-rail-date')
        self._rail_date.set_margin_top(8)
        rail.append(self._rail_date)
        self._rail_rule = self._build_ornament(self._draw_rail_rule, 28, 9)
        self._rail_rule.set_halign(Gtk.Align.START)
        self._rail_rule.set_margin_top(14)
        rail.append(self._rail_rule)
        self._rail_church = Gtk.Label(xalign=0.0, wrap=True,
                                      max_width_chars=_RAIL_CHARS)
        self._rail_church.add_css_class('today-rail-church')
        self._rail_church.set_margin_top(12)
        rail.append(self._rail_church)
        self._rail_week = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                  spacing=6)
        self._rail_week.set_margin_top(18)
        self._rail_week_strip = _WeekStrip(self)
        self._rail_week_strip.set_halign(Gtk.Align.START)
        self._rail_week.append(self._rail_week_strip)
        self._rail_week_line = Gtk.Label(xalign=0.0, wrap=True,
                                         max_width_chars=_RAIL_CHARS)
        self._rail_week_line.add_css_class('today-week-line')
        self._rail_week_line.get_style_context().add_provider(
            self._serif_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._rail_week.append(self._rail_week_line)
        self._rail_week.set_visible(False)
        rail.append(self._rail_week)
        rail.set_visible(False)
        self._rail = rail
        return rail

    def _set_mode(self, mode):
        """Apply a breakpoint's layout. '' is the default width."""
        self._mode = mode
        for name in ('today-narrow', 'today-wide'):
            self.remove_css_class(name)
        if mode:
            self.add_css_class(f'today-{mode}')
        self._set_hero(_HERO_PX[mode])
        wide = mode == 'wide'
        self._size_margins()
        self._rail.set_visible(wide)
        self._eyebrow.set_visible(not wide)
        self._church.set_visible(bool(self._church_line) and not wide)
        self._week.set_visible(self._baptist and not wide)
        self._apply_spacing(0)
        self._place_actions()
        self._queue_fit()

    def _size_margins(self) -> None:
        """The wide page's two margins, at the size of the type in the rail."""
        k = text_scale(self)
        gutter = round(_GUTTER_WIDE * k) if self._mode == 'wide' else -1
        self._margin_left.set_size_request(gutter, -1)
        self._margin_right.set_size_request(gutter, -1)
        self._rail.set_size_request(round(_RAIL_WIDTH * k), -1)

    def _on_text_scale(self, *_a) -> None:
        """Large Text turned on or off with the page open."""
        self._size_margins()
        for strip in (self._week_strip, self._rail_week_strip):
            strip.fit_text()
        self._queue_fit()

    def _apply_spacing(self, tier: int, ornaments: bool = True) -> None:
        """Apply vertical whitespace tier from `_SPACING_TIERS`."""
        outer, block, close, tight = _SPACING_TIERS[tier]
        self._headpiece.set_visible(ornaments)
        self._column.set_margin_top(outer)
        self._column.set_margin_bottom(outer)
        # In wide mode the date moves to the margin rail so _eyebrow/_church
        # are hidden; avoid stacking headpiece margin_bottom + kicker margin_top.
        self._headpiece.set_margin_bottom(0 if self._mode == 'wide' else block)
        self._church.set_margin_top(tight)
        self._week.set_margin_top(close)
        self._kicker_row.set_margin_top(block)
        self._passage.set_margin_top(close)
        self._verse.set_margin_top(close)
        self._actions.set_margin_top(block)
        self._continue_btn.set_margin_top(close)
        self._card.set_margin_top(block)

    def _queue_fit(self) -> None:
        if not self._fit_idle:
            self._fit_idle = GLib.idle_add(
                self._run_queued_fit, priority=GLib.PRIORITY_DEFAULT)

    def _run_queued_fit(self):
        self._fit_idle = 0
        self._fit_hero()
        return GLib.SOURCE_REMOVE

    def _set_hero(self, px: int) -> None:
        """Set the hero at px, which Large Text enlarges, its parts joined so
        that a line breaks only between them: a part kept whole where it
        fits the column at that size (a narrow Russian page cannot hold
        '1-е Коринфянам 11:23–26' unbroken at 32px), and the '·' at the end
        of a line, not the start of the next."""
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_size_new_absolute(
            round(px * text_scale(self) * Pango.SCALE)))
        self._passage.set_attributes(attrs)
        parts = self._hero_parts
        if not parts:
            return
        column = self._passage.get_parent().get_width()

        def held(part: str) -> str:
            bound = reading_plans.unbroken(part.replace(' ', '\u00a0'))
            layout = self._passage.create_pango_layout(bound)
            layout.set_attributes(attrs)
            # Leave a small rounding margin so unbroken parts never exceed
            # the allocated column width and trigger GTK measure warnings.
            return bound if 0 < layout.get_pixel_size()[0] <= column - 4 else part
        self._passage.set_text(reading_plans.unbroken(
            '\u00a0· '.join(held(p) for p in parts)))

    def _fold_lines(self, width: int) -> None:
        """Let a line longer than the page is wide run on to a second."""
        tick = 24 if self._tick.get_visible() else 0
        for label, taken in ((self._eyebrow, 0), (self._church, 0),
                             (self._week_line, 0), (self._kicker, tick)):
            label.set_wrap(False)
            natural = label.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
            fold = natural > width - 48 - taken
            label.set_wrap(fold)
            # The whole width, once folded: centred, a tracked label is given
            # a little less than it measured with, and folds a line more.
            label.set_halign(Gtk.Align.FILL if fold else Gtk.Align.CENTER)
            if label is self._kicker:
                label.set_hexpand(fold)
                self._kicker_row.set_halign(label.get_halign())
        begin = self._begin_btn.get_child()
        if isinstance(begin, Gtk.Label):
            begin.set_justify(Gtk.Justification.CENTER)
            begin.set_wrap(False)
            begin.set_wrap(self._begin_btn.measure(
                Gtk.Orientation.HORIZONTAL, -1)[1] > width - 48)

    def _fits_viewport(self, width: int, height: int) -> bool:
        least = self._page_box.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        m_min, m_nat, _, _ = self._page_box.measure(
            Gtk.Orientation.VERTICAL, max(width, least))
        return bool(max(m_min, m_nat) <= height)

    def _fit_hero(self) -> None:
        """Fit the page into the viewport without scrolling, the card whole.
        In order: the card's second section goes (Daily Light's evening,
        under the catechism; not the Lord's Day's question), the hero steps
        down (54 → 42 → 32 → 26px), the empty vertical margins tighten. A
        card too long for that is let scroll instead (196 → 160 → 120px)
        with the title and margins given back, and only then does the hero
        step down again, the margins tighten and the headpiece go."""
        width, height = self._scroller.get_width(), self._scroller.get_height()
        if width <= 0 or height <= 0:
            return
        self._fold_lines(width)
        self._apply_spacing(0)
        self._set_card_cap(_CARD_NATURAL)
        self._show_more(self._more_wanted)
        has_hero = bool(self._hero_parts and self._passage.get_visible())
        if has_hero:
            self._set_hero(_HERO_PX[self._mode])
        if self._fits_viewport(width, height):
            return
        if self._more_wanted and not self._more_kept:
            self._show_more(False)
            if self._fits_viewport(width, height):
                return
        sizes = {p for p in _HERO_PX.values() if p < _HERO_PX[self._mode]}
        if has_hero:
            for px in sorted(sizes | {_HERO_LEAST_PX}, reverse=True):
                self._set_hero(px)
                if self._fits_viewport(width, height):
                    return
        for tier in range(1, len(_SPACING_TIERS)):
            self._apply_spacing(tier)
            if self._fits_viewport(width, height):
                return
        # The card cannot be kept whole: it scrolls. Then the title and the
        # margins are given back and the card gives way first (196 → 160 →
        # 120px), so a long card costs a scroll and not the whole page.
        self._apply_spacing(0)
        if has_hero:
            self._set_hero(_HERO_PX[self._mode])
        for cap in _CARD_HEIGHTS:
            self._set_card_cap(cap)
            if self._fits_viewport(width, height):
                return
        if has_hero:
            for px in sorted(sizes | {_HERO_LEAST_PX}, reverse=True):
                self._set_hero(px)
                if self._fits_viewport(width, height):
                    return
        for tier in range(1, len(_SPACING_TIERS)):
            self._apply_spacing(tier)
            if self._fits_viewport(width, height):
                return
        # Final fallback for very short windows (e.g. narrow split with a
        # long collect): drop the purely decorative headpiece before scrolling.
        self._apply_spacing(len(_SPACING_TIERS) - 1, ornaments=False)
        # The date is then level with the header's buttons, and must clear
        # them where it is too wide to stand between.
        if self._eyebrow.measure(
                Gtk.Orientation.HORIZONTAL, -1)[1] > width - 2 * 90:
            self._column.set_margin_top(40)

    def _show_more(self, shown: bool) -> None:
        """The card's second section, with the door it may end on."""
        self._card_more.set_visible(shown)
        if self._more_offer:
            self._card_add.set_visible(shown)

    def _dress(self, widget):
        """Give `widget` the ink provider (see set_appearance)."""
        widget.get_style_context().add_provider(
            self._ink_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        return widget

    @staticmethod
    def _quiet_line(clicked) -> Gtk.Button:
        label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        btn = Gtk.Button(child=label)
        btn._label = label
        btn.add_css_class('flat')
        btn.add_css_class('today-quiet')
        btn.set_halign(Gtk.Align.CENTER)
        btn.connect('clicked', lambda _b: clicked())
        return btn

    @staticmethod
    def _set_quiet(btn: Gtk.Button, text: str,
                   spoken: str | None = None) -> None:
        btn._label.set_label(text)
        set_accessible_label(btn, spoken or text)
        btn.set_visible(bool(text))

    def _pill(self, icon_name, text, on_clicked):
        """An outlined door: a glyph and a word."""
        box = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        box.append(icon)
        label = Gtk.Label(label=text)
        box.append(label)
        btn = Gtk.Button(child=box)
        btn.add_css_class('today-pill')
        btn.connect('clicked', on_clicked)
        btn._icon = icon
        btn._label = label
        return self._dress(btn)

    def _build_listen(self):
        """The day's reading read aloud, as the second door.

        Its progress is a hairline along the foot of the pill rather than a
        number: the page counts nothing. Fetching, a short arc travels the
        same hairline, so the one mark does both jobs."""
        self._listen_fraction = 0.0
        self._listen_shown = False
        # Where the fetch's travelling arc has got to, or None when there is
        # no fetch.
        self._listen_sweep = None
        btn = self._pill('scriptura-media-playback-start-symbolic',
                         _('Listen'),
                         lambda _b: self._on_listen and self._on_listen())
        inner = btn.get_child()
        btn.set_child(None)
        self._listen_track = Gtk.DrawingArea()
        self._listen_track.set_content_height(2)
        self._listen_track.set_valign(Gtk.Align.END)
        self._listen_track.set_can_target(False)
        self._listen_track.set_draw_func(self._draw_listen_track)
        overlay = Gtk.Overlay(child=inner)
        overlay.add_overlay(self._listen_track)
        btn.set_child(overlay)
        self._listen_wait = DelayedPulse(
            show=lambda: setattr(self, '_listen_sweep', 0.0),
            tick=self._advance_listen_sweep,
            hide=self._clear_listen_sweep,
            interval_ms=40)
        btn.set_visible(False)
        return btn

    def _place_actions(self):
        """One row of doors, or at narrow Begin above the other two.

        A door alone under Begin takes the whole row, not half of it.

        On an idle: a breakpoint applies inside the bin's size-allocate, and
        re-laying out the grid there is not allowed."""
        key = (self._mode == 'narrow', self._listen_btn.get_visible(),
               self._write_btn.get_visible())
        if key == self._actions_key:
            return
        self._actions_key = key
        GLib.idle_add(self._lay_out_actions)

    def _lay_out_actions(self):
        narrow, listen, write = self._actions_key
        grid = self._actions
        for child in (self._begin_btn, self._listen_btn, self._write_btn):
            grid.remove(child)
        if narrow:
            grid.attach(self._begin_btn, 0, 0, 2, 1)
            both = listen and write
            grid.attach(self._listen_btn, 0, 1, 1 if both else 2, 1)
            grid.attach(self._write_btn, 1 if both else 0, 1,
                        1 if both else 2, 1)
        else:
            grid.attach(self._begin_btn, 0, 0, 1, 1)
            grid.attach(self._listen_btn, 1, 0, 1, 1)
            grid.attach(self._write_btn, 2, 0, 1, 1)
        grid.set_column_homogeneous(narrow)
        grid.set_halign(Gtk.Align.FILL if narrow else Gtk.Align.CENTER)
        self._queue_fit()
        return GLib.SOURCE_REMOVE

    def _build_card(self):
        """The card for prayer: a sheet between two hairlines, its heading in
        the rubric, its text scrolling inside it so the page never has to."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class('today-sheet')
        self._dress(card)
        self._card_heading = Gtk.Label()
        self._card_heading.add_css_class('today-sheet-heading')
        self._dress(self._card_heading)
        card.append(self._card_heading)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        text.set_margin_start(8)
        text.set_margin_end(8)
        text.set_margin_bottom(18)

        def para(css):
            label = Gtk.Label(xalign=0.0, wrap=True, use_markup=True)
            label.set_natural_wrap_mode(Gtk.NaturalWrapMode.NONE)
            label.add_css_class(css)
            label.get_style_context().add_provider(
                self._serif_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            return label
        def proofs():
            label = Gtk.Label(xalign=0.0, wrap=True, use_markup=True)
            label.add_css_class('today-sheet-proofs')
            label.set_margin_top(2)
            label.connect('activate-link', self._on_proof_link)
            return self._dress(label)

        def source():
            label = Gtk.Label(xalign=0.0, wrap=True)
            label.add_css_class('today-sheet-source')
            label.set_margin_top(4)
            return label

        self._card_lead = para('today-sheet-lead')
        text.append(self._card_lead)
        self._card_body = para('today-sheet-body')
        text.append(self._card_body)
        self._card_proofs = proofs()
        text.append(self._card_proofs)
        self._card_source = source()
        text.append(self._card_source)

        # A second section under a short rule: the devotional under the
        # week's question, or the question under the Lord's Day's Confession.
        self._card_more = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                  spacing=6)
        self._card_more.set_margin_top(18)
        rule = self._build_ornament(self._draw_section_rule, 28, 9)
        rule.set_halign(Gtk.Align.CENTER)
        self._card_rule = rule
        self._card_more.append(rule)
        self._more_heading = Gtk.Label()
        self._more_heading.add_css_class('today-sheet-heading')
        self._dress(self._more_heading)
        self._card_more.append(self._more_heading)
        self._more_lead = para('today-sheet-lead')
        self._card_more.append(self._more_lead)
        self._more_body = para('today-sheet-body')
        self._card_more.append(self._more_body)
        self._more_proofs = proofs()
        self._card_more.append(self._more_proofs)
        self._more_source = source()
        self._card_more.append(self._more_source)
        self._card_more.set_visible(False)
        text.append(self._card_more)
        self._card_add = Gtk.Button(label=_('Add Daily Light'))
        self._card_add.add_css_class('today-pill')
        self._card_add.set_halign(Gtk.Align.CENTER)
        self._card_add.set_tooltip_text(
            _('Download Daily Light on the Daily Path, a reading of '
              'Scripture for each morning and evening'))
        self._card_add.connect('clicked', self._on_add_daily_clicked)
        self._dress(self._card_add)
        text.append(self._card_add)

        self._card_scroll = _Sheet()
        self._card_scroll.set_policy(Gtk.PolicyType.NEVER,
                                     Gtk.PolicyType.AUTOMATIC)
        self._card_scroll.set_propagate_natural_height(True)
        self._card_scroll.set_max_content_height(_CARD_HEIGHTS[0])
        self._card_scroll.set_child(text)
        card.append(self._card_scroll)

        holder = Adw.Clamp(maximum_size=_CARD_MEASURE,
                           tightening_threshold=_CARD_MEASURE)
        holder.set_margin_top(_GAP_BLOCK)
        holder.set_child(card)
        holder.set_visible(False)
        return holder

    def _draw_section_rule(self, cr, w, h):
        rgba = Gdk.RGBA()
        rgba.parse(self._ink)
        cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 0.3)
        cr.set_line_width(1)
        cr.move_to(0, h / 2 + 0.5)
        cr.line_to(w, h / 2 + 0.5)
        cr.stroke()

    def _on_proof_link(self, label, uri):
        if uri == 'add-bible':
            if self._on_add_bible is not None:
                # The offer turns to its progress, so it cannot be pressed
                # again; populate() sets the line afresh when it is done.
                label.set_markup(re.sub(
                    '<a href="add-bible">.*?</a>',
                    html.escape(_('Adding the Douay-Rheims…')),
                    label.get_label()))
                self._on_add_bible()
            return True
        proofs = getattr(label, '_proofs', [])
        try:
            p = proofs[int(uri)]
        except (ValueError, IndexError):
            return True
        if self._on_open_ref is not None:
            self._on_open_ref(p['book'], p['chapter'], p['verse'],
                              p.get('module'))
        return True

    def _on_write_clicked(self, _btn):
        if self.is_lords_day and self._on_sermon is not None:
            self._on_sermon()
        elif self._on_write is not None:
            self._on_write()

    def _set_card_cap(self, cap: int) -> None:
        if cap != self._card_cap:
            self._card_cap = cap
            self._card_scroll.set_max_content_height(cap)

    def _on_add_daily_clicked(self, _btn):
        if self._on_add_daily is None:
            return
        self._card_add.set_sensitive(False)
        self._card_add.set_label(_('Adding Daily Light…'))
        self._on_add_daily()

    def _draw_listen_track(self, _area, cr, width, height):
        """The part of the reading that has been heard, or the fetch's arc."""
        ink = Gdk.RGBA()
        ink.parse(self._ink)
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.55)
        if self._listen_sweep is not None:
            span = width / 4
            x = (width + span) * self._listen_sweep - span
            cr.rectangle(max(0.0, x), 0, min(span, width - max(0.0, x)), height)
            cr.fill()
        elif self._listen_fraction > 0.0:
            cr.rectangle(0, 0, width * self._listen_fraction, height)
            cr.fill()

    def _advance_listen_sweep(self):
        self._listen_sweep = ((self._listen_sweep or 0.0) + 0.03) % 1.0
        self._listen_track.queue_draw()

    def _clear_listen_sweep(self):
        self._listen_sweep = None
        self._listen_track.queue_draw()

    # ── Content ──────────────────────────────────────────────────────────

    def _on_begin_clicked(self, _btn):
        if self._begin_goes is not None:
            self._on_continue(self._begin_goes)
        elif self._begin_target is not None:
            self._on_begin(*self._begin_target)
        else:
            self._on_choose_plans()

    def populate(self, last_position: tuple[str, int] | None,
                 continue_detail: str | None,
                 church_line: str | None = None,
                 baptist: bool = False,
                 office: dict | None = None) -> None:
        """Fill the page from the plan store and the given last reading
        position. `continue_detail` is the pane's module name (shown after
        the reference), or None to omit it. `church_line` is the liturgical
        designation from church_year (None hides the line). `baptist` keeps
        the Baptist tradition's week, and its Lord's Day in place of the
        plan. `office` (from fetch_office) puts the day's Morning or Evening
        Prayer in the plan's place."""
        today = datetime.date.today()
        # Day name and date, composed with the house '·' separator. Both come
        # from the catalogue rather than strftime — see i18n's Dates section
        # for why LC_TIME cannot answer where the app ships.
        self._eyebrow.set_text('{day} · {date}'.format(
            day=weekday_name(today.weekday()),
            date=format_date(today)))
        self._church_line = church_line
        self._church.set_text(church_line or '')
        self._church.set_visible(bool(church_line) and self._mode != 'wide')
        self._rail_day.set_text(weekday_name(today.weekday()))
        self._rail_date.set_text(format_date(today))
        self._rail_church.set_text(church_line or '')
        self._rail_church.set_visible(bool(church_line))
        self._baptist = baptist
        self.is_lords_day = lords_day = baptist and today.weekday() == 6
        self.is_office = office is not None
        self._begin_module = None
        if baptist:
            week_line = _week_line(today)
            for strip, line in ((self._week_strip, self._week_line),
                                (self._rail_week_strip, self._rail_week_line)):
                strip.set_day(today)
                line.set_text(week_line)
        self._week.set_visible(baptist and self._mode != 'wide')
        self._rail_week.set_visible(baptist)
        self._verse.set_visible(lords_day or office is not None)
        self._write_btn._label.set_text(
            _('Sermon notes') if lords_day else _('Write'))
        tip = (_('Begin notes on today’s sermon') if lords_day
               else _('Write about today'))
        self._write_btn.set_tooltip_text(tip)
        set_accessible_label(self._write_btn, tip)
        self._write_btn.set_visible(
            (self._on_sermon if lords_day else self._on_write) is not None)
        self._place_actions()

        running = reading_plans.running()
        now = reading_plans.standing(running[0]) if running else None
        #: The chapters the page names, for Listen (window.py).
        self.listen_chapters: list[tuple[str, int]] = []
        self._begin_goes: tuple | None = None
        self._continue_target = last_position
        self._tick.set_visible(False)
        self._set_quiet(self._continue_btn, '')
        if now is not None:
            self._set_plan(running[0], now)
        else:
            # No plan running: one quiet line offering the plans instead.
            self._kicker.set_visible(False)
            self._passage.set_visible(False)
            self._begin_target = None
            self._set_begin(_('Choose a reading plan'))

        keeping = now is not None and now.state in ('due', 'lapsed')
        day = now.day if now is not None else 0
        if lords_day:
            self._set_lords_day(keeping, day)
        elif office is not None:
            self._set_office(office, keeping, day)
        elif now is not None and self._plan_offer(running[0], now,
                                                  last_position):
            pass
        elif last_position:
            book, chapter = last_position
            ref = f'{book_label(book)} {chapter}'
            if now is None:
                self.listen_chapters = [(book, chapter)]
            # The module name is spoken, not shown. On the page it made this
            # the widest line there was — 473px against a 313px hero, so the
            # page's loudest mark was its fallback door — and the reader
            # learns the translation the moment the door opens anyway.
            # "Or" only when there is something for this to be an
            # alternative TO. Keyed to the plan before, which left a finished
            # plan — Begin hidden, nothing above the line — reading "Or
            # continue where you left off" as the page's first offer.
            self._set_quiet(
                self._continue_btn,
                _('Or continue where you left off — {ref}').format(ref=ref)
                if self._begin_btn.get_visible() else
                _('Continue where you left off — {ref}').format(ref=ref),
                _('Continue where you left off — {ref}').format(
                    ref=f'{ref} · {continue_detail}' if continue_detail
                    else ref))
        self._set_second(running[1:])
        self._fit_hero()

    def _set_begin(self, text: str) -> None:
        self._begin_btn.set_label(text)
        set_accessible_label(self._begin_btn, text)
        self._begin_btn.set_visible(True)

    def _set_plan(self, plan_id: str, now: reading_plans.Standing) -> None:
        """The plan's day as the title, with the door into it."""
        # A reader's own name for a plan can be a long one, and the tracked
        # line cannot be left to shorten itself: GTK rounds its width short
        # and cuts a line that fits.
        name = reading_plans.plan_name(plan_id)
        if reading_plans.is_own(plan_id):
            name = short_title(name)
        self._kicker.set_visible(True)
        self._passage.set_visible(True)
        if now.state == 'finished':
            # The plan's name without a day number: "day 30" over "Plan
            # complete" counts out a plan that is over, and the count was
            # clamped to the last day anyway — it would have said day 30 on
            # the hundredth day as well.
            self._kicker.set_text(name)
            self._hero_parts = []
            self._passage.set_text(_('Plan complete'))
            # A door forward: the page had none, and a finished plan left the
            # reader on a hero that named an ending.
            self._begin_target = None
            self._set_begin(_('Choose another reading plan'))
            return
        kicker = _('{plan} — day {n}').format(plan=name, n=now.day + 1)
        if now.state == 'read':
            self._tick.set_visible(True)
        elif now.state == 'rest':
            kicker = _('A day off · next, day {n}').format(n=now.day + 1)
        elif now.state == 'waiting':
            kicker = _('Begins {date}').format(
                date=format_date(reading_plans.day_dates(plan_id)[0]))
        self._kicker.set_text(kicker)
        readings = reading_plans.get_plan_days(plan_id)[now.day]
        self._hero_parts = passage_parts(readings)
        self._set_hero(_HERO_PX[self._mode])
        spans = reading_plans.passages(readings)
        at, chapter, read = reading_plans.day_place(plan_id, now.day)
        begun = bool(at or chapter or read)
        self._begin_target = spans[at][:3] if spans else None
        self.listen_chapters = list(dict.fromkeys(
            (p[0], c) for i, p in enumerate(spans) if i not in read
            for c in range(chapter if i == at and chapter else p[1],
                           p[3] + 1)))
        self._set_begin(
            _('Begin day {n}').format(n=now.day + 1)
            if now.state in ('rest', 'waiting', 'lapsed') else
            _('Continue today’s reading') if begun
            else _('Begin today’s reading'))
        self._begin_btn.set_visible(self._begin_target is not None)

    def _plan_offer(self, plan_id: str, now: reading_plans.Standing,
                    last_position: tuple[str, int] | None) -> bool:
        """What a plan puts on the quiet line in place of the last reading:
        the next day once today's is read, or carrying on from the first day
        missed. False when it has nothing to say there."""
        if now.state == 'read':
            onward = (('day', plan_id, now.ahead)
                      if now.ahead is not None else None)
            if last_position:
                book, chapter = last_position
                self._begin_goes = last_position
                self._set_begin(_('Open {ref}').format(
                    ref=f'{book_label(book)} {chapter}'))
            else:
                self._begin_btn.set_visible(False)
            if onward is not None:
                self._continue_target = onward
                self._set_quiet(
                    self._continue_btn,
                    _('Or go on to day {n}').format(n=onward[2] + 1))
            return True
        if reading_plans.can_carry_on(plan_id):
            self._continue_target = ('carry', plan_id)
            self._set_quiet(
                self._continue_btn,
                (_('Or make today day {n}') if now.carry == now.day
                 and datetime.date.today().weekday()
                 not in reading_plans.days_off(plan_id)
                 else _('Or carry on from day {n}')).format(n=now.carry + 1),
                ngettext('{n} day was missed. Carry on from day {day}',
                         '{n} days were missed. Carry on from day {day}',
                         now.missed).format(n=now.missed, day=now.carry + 1))
            return True
        return False

    def _set_second(self, others: list[str]) -> None:
        """The second plan, on a quiet line of its own while its day is
        unread."""
        self._second_target = None
        self._set_quiet(self._second_btn, '')
        for plan_id in others:
            now = reading_plans.standing(plan_id)
            if now.state in ('due', 'lapsed'):
                self._second_target = ('day', plan_id, now.day)
                self._set_quiet(self._second_btn, _('Also {plan} — day {n}')
                                .format(plan=reading_plans.plan_name(plan_id),
                                        n=now.day + 1))

    def _set_lords_day(self, plan_running: bool, anchor: int) -> None:
        """The Lord's Day in the plan's place: its title and verse, a door to
        the sabbath psalm, and the plan kept on the quiet line."""
        import catechism
        self._kicker.set_text(_('The Christian Sabbath'))
        self._kicker.set_visible(True)
        self._hero_parts = [_('The Lord’s Day')]
        self._set_hero(_HERO_PX[self._mode])
        self._passage.set_visible(True)
        self._verse._proofs = []
        self._verse.set_markup(
            '<i>\u201c{v}\u201d</i>\n<span size="80%">{ref}</span>'.format(
                v=html.escape(catechism.LORDS_DAY_VERSE),
                ref=html.escape(_('Psalm {n}').format(n='118:24'))))
        book, chapter = catechism.SABBATH_PSALM
        self._begin_target = (book, chapter, 0)
        self.listen_chapters = [(book, chapter)]
        label = _('Prepare for worship · {psalm}').format(
            psalm=_('Psalm {n}').format(n=chapter))
        self._begin_btn.set_label(label)
        set_accessible_label(self._begin_btn, label)
        self._begin_btn.set_visible(True)
        self._keep_plan(plan_running, anchor)

    def _set_office(self, office: dict, plan_running: bool,
                    anchor: int) -> None:
        """Morning or Evening Prayer in the plan's place: the psalms as the
        title, the lessons as a line of links under it, a door to the first
        psalm, and the plan kept on the quiet line."""
        if office.get('mass'):
            self._set_mass(office, plan_running, anchor)
            return
        import church_year
        evening = office['evening']
        if office['proper']:
            kicker = (_('Evening Prayer · Proper Psalms') if evening
                      else _('Morning Prayer · Proper Psalms'))
        else:
            kicker = (_('Evening Prayer · The {ordinal} Day') if evening
                      else _('Morning Prayer · The {ordinal} Day')
                      ).format(ordinal=church_year._ordinal(office['day']))
        self._kicker.set_text(kicker)
        self._kicker.set_visible(True)
        self._hero_parts = [psalms_title(office['psalms'])]
        self._set_hero(_HERO_PX[self._mode])
        self._passage.set_visible(True)
        self._verse._proofs = office['lessons']
        self._verse.set_markup(lessons_markup(office['lessons']))
        self.listen_chapters = list(dict.fromkeys(
            [('Psalms', p['psalm']) for p in office['psalms']]
            + [(x['book'], x['chapter']) for x in office['lessons']]))
        first = office['psalms'][0]
        self._begin_target = ('Psalms', first['psalm'], first.get('from', 0))
        label = (_('Begin Evening Prayer') if evening
                 else _('Begin Morning Prayer'))
        self._begin_btn.set_label(label)
        set_accessible_label(self._begin_btn, label)
        self._begin_btn.set_visible(True)
        self._keep_plan(plan_running, anchor)

    def _set_mass(self, mass: dict, plan_running: bool, anchor: int) -> None:
        """The day's Mass in the plan's place: the Gospel as the title, the
        Epistle under it, a door to the Gospel."""
        gospel, epistle = mass['gospel'], mass['epistle']
        self._kicker.set_text(_('The Divine Liturgy') if mass.get('liturgy')
                              else _('Holy Mass'))
        self._kicker.set_visible(True)
        self._hero_parts = ['{book} {ref}'.format(
            book=book_label(gospel['book']), ref=gospel['ref'])]
        self._set_hero(_HERO_PX[self._mode])
        self._passage.set_visible(True)
        epistles = mass.get('epistles') or ([epistle] if epistle else [])
        also = mass.get('gospels', [])[1:]
        self._verse._proofs = epistles + also
        self.listen_chapters = list(dict.fromkeys(
            (x['book'], x['chapter']) for x in [*epistles, gospel, *also]))
        parts = []
        if epistles:
            label = (_('Epistle') if epistles[0]['book']
                     in _NEW_TESTAMENT_LETTERS else _('Lesson'))
            parts.append('<span size="80%">{}</span>  {}'.format(
                html.escape(label), lessons_markup(epistles)))
        if also:
            parts.append('<span size="80%">{}</span>  {}'.format(
                html.escape(_('Also')),
                lessons_markup(also, start=len(epistles))))
        if mass['offer_bible']:
            parts.append('<span size="80%"><a href="add-bible">{}</a></span>'
                         .format(html.escape(_('Add the Douay-Rheims'))))
        self._verse.set_markup('\n'.join(parts))
        self._begin_target = (gospel['book'], gospel['chapter'],
                              gospel['verse'])
        self._begin_module = gospel.get('module')
        self._begin_btn.set_label(_('Read the Gospel'))
        set_accessible_label(self._begin_btn, _('Read the Gospel'))
        self._begin_btn.set_visible(True)
        self._keep_plan(plan_running, anchor)

    def _keep_plan(self, plan_running: bool, anchor: int) -> None:
        """The quiet line when the day has its own title: the plan, kept."""
        if plan_running:
            self._continue_target = 'plan'
            self._set_quiet(
                self._continue_btn,
                _('Or keep your plan — day {n}').format(n=anchor + 1))

    def set_card(self, card: 'Card') -> None:
        """Set the prayer card. Whole or not at all: the caller clears it
        when there is nothing to set."""
        self._card_heading.set_text(card.heading)
        self._fill_section(card, self._card_lead, self._card_body,
                           self._card_proofs, self._card_source, initial=True)
        self._card_add.set_visible(card.offer)
        self._card_add.set_sensitive(True)
        self._card_add.set_label(_('Add Daily Light'))
        more = card.then
        if more is not None:
            self._more_heading.set_text(more.heading)
            self._fill_section(more, self._more_lead, self._more_body,
                               self._more_proofs, self._more_source)
        self._more_wanted = more is not None
        self._more_kept = card.keep_then
        self._more_offer = more is not None and more.offer
        self._show_more(self._more_wanted)
        self._card_scroll.get_vadjustment().set_value(0)
        self._card.set_visible(True)
        self._fit_hero()

    def _fill_section(self, card, lead, body_label, proofs, source,
                      initial=False):
        lead.set_markup(card.lead)
        lead.set_visible(bool(card.lead))
        body = '\n\n'.join(card.body)
        if body and initial:
            self._card_text = body
            body = self._initial(body)
        body_label.set_markup(body)
        body_label.set_attributes(_mark_safe_attrs(body))
        body_label.set_visible(bool(body))
        proofs._proofs = card.proofs
        proofs.set_markup(proof_markup(card.proofs))
        proofs.set_visible(bool(card.proofs))
        text = self._trim_source(card.source)
        source.set_text(text)
        source.set_visible(bool(text))

    def _initial(self, markup: str) -> str:
        """The body's first letter set larger and in the rubric — a prayer
        book's initial. A label cannot drop it into the lines below, so it
        stands in the first line, raised."""
        start = 0
        while start < len(markup) and markup[start] == '<':
            start = markup.index('>', start) + 1
        if start >= len(markup) or not markup[start].isalpha():
            return markup
        end = start + 1
        while end < len(markup) and unicodedata.combining(markup[end]):
            end += 1            # a stress mark stays with its letter
        return (f'{markup[:start]}<span foreground="{self._rubric}" '
                f'size="165%">{markup[start:end]}</span>{markup[end:]}')

    def _trim_source(self, source: str) -> str:
        """Drop the day's designation from the foot line when the head of the
        page already carries it.

        A collect's source reads "The First Sunday in Advent — Book of Common
        Prayer", and that first half is the church-year line standing at the
        top of the same page. Printing it twice tells the reader nothing and
        makes the foot the longest tracked line on the surface."""
        head = (self._church_line or '').strip()
        if not head:
            return source
        for dash in ('—', '–', '-'):
            prefix = f'{head} {dash} '
            if source.lower().startswith(prefix.lower()):
                return source[len(prefix):]
        return source

    def set_listen(self, title: str, playing: bool = False,
                   fetching: bool = False) -> None:
        """Offer the day's reading aloud; `title` is the chapter it is at.

        Three states, and the middle one is the reason this takes a flag
        rather than a boolean: the reading has to be fetched before it can
        be heard, and a pause icon over that wait claims a playback that has
        not begun. Fetching shows a stop — press it and the fetch is dropped
        — and the ring sweeps once the wait is long enough to be worth
        showing.
        """
        if fetching:
            icon, label = ('scriptura-media-playback-stop-symbolic',
                           _('Stop fetching the reading'))
        elif playing:
            icon, label = ('scriptura-media-playback-pause-symbolic',
                           _('Pause {passage}').format(passage=title))
        else:
            icon, label = ('scriptura-media-playback-start-symbolic',
                           _('Listen to {passage}').format(passage=title))
        self._listen_btn._icon.set_from_icon_name(icon)
        self._listen_btn.set_tooltip_text(label)
        self._listen_shown = True
        self._listen_btn.set_visible(True)
        self._place_actions()
        self._fit_hero()
        set_accessible_label(self._listen_btn, label)
        if fetching:
            self._listen_wait.start()
        else:
            self._listen_wait.stop()

    def clear_listen(self) -> None:
        """No reading for today — the invitation is simply not made."""
        self._listen_wait.stop()
        self._listen_shown = False
        self._listen_btn.set_visible(False)
        self._place_actions()
        self.set_listen_progress(0.0, showing=False)
        self._fit_hero()

    def set_listen_progress(self, fraction: float,
                            showing: bool = True) -> None:
        self._listen_fraction = fraction if showing else 0.0
        self._listen_track.queue_draw()

    def clear_card(self) -> None:
        """Empty the card.

        Needed because the page can be rebuilt in place, when the reader
        changes calendar. Without it a tradition that has nothing for today
        leaves the previous tradition's prayer standing under the new day's
        name."""
        self._card.set_visible(False)
        self._card_lead.set_text('')
        self._card_body.set_text('')
        self._card_source.set_text('')
        self._card_proofs.set_text('')
        self._more_wanted = self._more_offer = False
        self._card_more.set_visible(False)
        self._fit_hero()

    # ── Look ─────────────────────────────────────────────────────────────

    def set_appearance(self, appearance: dict) -> None:
        """Mirror the reading pane's paper / ink / serif (already
        evening-blended by the caller — see pane.reading_appearance)."""
        from inks import is_dark_paper
        was = self._rubric
        self._rubric = (_RUBRIC_DARK if is_dark_paper(appearance['surface'])
                        else _RUBRIC_LIGHT)
        if self._rubric != was and self._card_body.get_text():
            self._card_body.set_markup(self._initial(self._card_text))
        self._css.load_from_data((
            '.today-view {{ background-color: {surface}; color: {ink}; }}'
            .format(**appearance)).encode())
        # Begin is set in the ink, its word in the paper: the one solid
        # object on the page, and it is the door into Scripture. The other
        # doors are outlines in the same ink.
        self._ink_css.load_from_data((
            'button.today-begin {{ background-color: {ink};'
            ' color: {surface}; }}'
            'button.today-begin:hover {{'
            ' background-color: alpha({ink}, 0.86); }}'
            'button.today-pill {{ color: {ink};'
            ' border-color: alpha({ink}, 0.22); }}'
            'button.today-pill:hover {{'
            ' background-color: alpha({ink}, 0.06); }}'
            '.today-sheet {{ border-color: alpha({ink}, 0.16); }}'
            '.today-sheet-heading {{ color: {rubric}; }}'
            'label.today-sheet-proofs > link {{'
            ' color: alpha({ink}, 0.72); text-decoration: none; }}'
            'label.today-sheet-proofs > link:hover {{'
            ' color: {rubric}; text-decoration: underline; }}'
            'label.today-verse > link {{'
            ' color: {ink}; text-decoration: none; }}'
            'label.today-verse > link:hover {{'
            ' color: {rubric}; text-decoration: underline; }}'
            .format(rubric=self._rubric, **appearance)).encode())
        self._ink = appearance['ink']
        self._surface = appearance['surface']
        self._listen_track.queue_draw()
        self._headpiece.queue_draw()
        self._rail_rule.queue_draw()
        self._card_rule.queue_draw()
        self._week_strip.queue_draw()
        self._rail_week_strip.queue_draw()
        self.queue_draw()          # the sheet is struck from this ink
        self._serif_css.load_from_data((
            'label {{ font-family: {family}; }}'
            .format(**appearance)).encode())
        self._fit_hero()

