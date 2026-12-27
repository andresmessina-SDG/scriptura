"""From an item in an order of service to the slides that show it.

`build` answers with slides, or with why there are none: a Bible that is not
on this computer is worth saying before the service, not during it.
"""
from __future__ import annotations

import datetime
import html
import logging
import os
import re
from typing import Any, Callable, NamedTuple

import content
import creeds
import hymnal
import orders
import passage_export
import present_align
import settings
import slides
import sword_bridge
from i18n import _, book_label, format_date, ngettext
from page_markup import (_html_to_markup, _poetry_tokens,
                         _resolve_poetry_markup, _smallcap_divine_literals,
                         curl_quotes, scripture_title_markup)
from slides import GAP, Line, Setting, Slide, Style, Unit

_log = logging.getLogger('scriptura.slides')

Item = dict[str, Any]
_TAG_RE = re.compile(r'<[^>]+>')
#: The ESV's paragraph inside a verse: "in Asia:<lb/><lb/>Grace to you".
_LB_RE = re.compile(r'<lb\s*/?>')

#: Type sizes, in units of a slide 1,080 high: about eight lines of Scripture,
#: ten where two Bibles share the width.
_BIBLE = (76.0, 116.0)
_TWO_BIBLES = (58.0, 88.0)
_SONG = (58.0, 92.0)
_WORDS = (64.0, 100.0)

ICONS = {
    'bible': 'scriptura-user-bookmarks-symbolic',
    'hymn': 'scriptura-audio-x-generic-symbolic',
    'text': 'scriptura-format-text-heading-symbolic',
    'creed': 'scriptura-creeds-symbolic',
    'question': 'scriptura-creeds-symbolic',
    'collect': 'scriptura-creeds-symbolic',
    'picture': 'scriptura-imagery-symbolic',
}


class Built(NamedTuple):
    slides: list[Slide]
    problem: str = ''


# ── Names ────────────────────────────────────────────────────────────────────

def abbreviation(module: str) -> str:
    """The module's short name; an eBible one's curated abbreviation."""
    import ebible_bridge
    if ebible_bridge.is_ebible_module(module):
        import bible_family
        record = bible_family.node_for_module(module)
        if record and record.get('abbr'):
            return str(record['abbr'])
        return module.removeprefix(ebible_bridge.PREFIX)
    return module


def reference(book: str, chapter: int, verses: list[int] | None = None) -> str:
    # One psalm, not the book of them.
    name = _('Psalm') if book == 'Psalms' else book_label(book)
    return passage_export.format_reference(name, chapter, verses, prose=True)


def title(item: Item) -> str:
    kind = item['kind']
    if kind == 'bible':
        return reference(item['book'], item['chapter'],
                         [v for v in item['verses'] if v])
    if kind == 'hymn':
        h = hymnal.by_id(item['hymn'])
        return str(h['title']) if h else _('Hymn')
    if kind == 'text':
        first = next((line.strip() for line in item['words'].splitlines()
                      if line.strip()), '')
        return item['title'].strip() or first
    if kind == 'creed':
        name = creeds.TITLES.get(item['creed'])
        return _(name).replace("'", '’') if name else _('Creed')
    if kind == 'question':
        return _('Catechism, question {n}').format(n=item['n'])
    if kind == 'collect':
        import church_year
        return church_year.name_for(item['key']) or _('Collect')
    return item['title'] or _('Picture')


def detail(item: Item, count: int | None) -> str:
    """The line under an item's name in the leader's list."""
    kind = item['kind']
    if kind == 'bible':
        what = abbreviation(item['module'])
        if item['second']:
            what = _('{a} and {b}').format(a=what,
                                           b=abbreviation(item['second']))
    else:
        what = {'hymn': _('Hymn'), 'text': _('Text'), 'creed': _('Creed'),
                'question': _('Catechism'), 'collect': _('Collect'),
                'picture': _('Picture')}[kind]
    if count is None or kind == 'picture':
        return what
    return f'{what} · ' + ngettext('{n} slide', '{n} slides',
                                   count).format(n=count)


# ── Scripture ────────────────────────────────────────────────────────────────

def _project(module: str, book: str, chapter: int
             ) -> tuple[present_align.Projection, dict[int, tuple[str, int, int]]]:
    """A chapter keyed by the app's verses, and what each of its own lines is
    numbered in print."""
    verses = content.load_chapter(module, book, chapter)
    # Verses with no words (critical texts leave some out, as Mark 9:44) are
    # not slides.
    visible = [(v, str(h)) for v, h in verses
               if _TAG_RE.sub('', str(h)).strip()]
    projection = present_align.project(
        visible,
        lambda v: sword_bridge.map_verse_to_app(module, book, chapter, v),
        lambda v: sword_bridge.map_target_verse(module, book, chapter, v),
        app_verses=(range(1, sword_bridge.verse_count(book, chapter) + 1)
                    if sword_bridge.mapped_chapter(module, book, chapter)
                    else None))
    # This module's printed Ps 114:8 contains both KJV 116:8 and 9. Its
    # engine table still addresses an empty 114:9. Keep that known combined
    # line together; do not infer combinations from arbitrary omissions in
    # other modules (critical texts omit verses too).
    if (module == 'RusSynodal' and book == 'Psalms' and chapter == 116
            and 8 in projection.source_to_app
            and any(v == 9 and not _TAG_RE.sub('', str(h)).strip()
                    for v, h in verses)):
        projection = projection._replace(aliases={
            **projection.aliases, 9: projection.source_to_app[8]})
    refs = {v: sword_bridge.rendered_verse_ref(module, book, chapter, v)
            for v, _h in visible}
    return projection, refs


def _verse_lines(raw: str, number: int, carry: dict[str, Any], dark: bool,
                 smallcaps: bool) -> tuple[list[Line], bool]:
    """One verse as lines, poetry in its own; and whether its first runs on
    from the verse before. `carry` is _resolve_poetry_markup's state."""
    running = not carry['at_ls']
    raw = _LB_RE.sub('<br/>', raw)
    markup = _html_to_markup(_poetry_tokens(raw), dark,
                             divine_smallcaps=smallcaps, show_headings=False)
    if smallcaps:
        markup = _smallcap_divine_literals(markup)
    markup, levels = _resolve_poetry_markup(markup, carry)
    lines: list[Line] = []
    for i, part in enumerate(slides.markup_lines(markup)):
        level = levels.get(i)
        words = slides.plain(part)
        if words.strip():
            part = slides.cut_markup(part, len(words.rstrip()))[0]
            lead = len(words) - len(words.lstrip())
            if lead:
                part = slides.cut_markup(part, lead)[1]
            lines.append(Line(part, level or 0))
            continue
        if i == 0:
            running = False         # the verse opens on a line of its own
        elif level == 0 and lines:
            lines.append(Line('', GAP))
    if lines and number:
        first = next(i for i, line in enumerate(lines) if line.level != GAP)
        lines[first] = Line(
            f'<span size="55%" rise="16000" fgalpha="62%">{number}\u2009\u2060</span>'
            f'{lines[first].markup}', lines[first].level)
    return lines, running


class _Column(NamedTuple):
    projection: present_align.Projection
    refs: dict[int, tuple[str, int, int]]
    titles: dict[int, list[str]]


def _load_column(module: str, book: str, chapter: int) -> _Column:
    projection, refs = _project(module, book, chapter)
    return _Column(projection, refs,
                   content.chapter_titles(module, book, chapter))


def _cells(col: _Column, wanted: list[int], style: Style, numbers: bool
           ) -> dict[int, tuple[list[Line], bool, tuple]]:
    """{verse: (lines, runs on, printed references)} for the verses wanted.
    The whole chapter is walked: a line of poetry runs over from one verse
    into the next."""
    smallcaps = bool(settings.get('smallcaps_divine'))
    carry: dict[str, Any] = {'open': None, 'at_ls': True}
    out = {}
    for app, _joined in col.projection.verses:
        lines: list[Line] = []
        runs_on = False
        above = [Line(scripture_title_markup(t, style.dark, smallcaps))
                 for t in col.titles.get(app, ())]
        for i, (k, raw) in enumerate(col.projection.parts[app]):
            more, running = _verse_lines(
                raw, col.refs[k][2] if numbers else 0, carry, style.dark,
                smallcaps)
            if i == 0:
                runs_on = running
            lines += more
        if app in wanted and (lines or above):
            out[app] = (above + lines, runs_on and not above,
                        tuple(col.refs[k]
                              for k, _r in col.projection.parts[app]))
    return out


def _reference_foot(refs: list[tuple[str, int, int]], module: str) -> str:
    chapters: dict[tuple[str, int], list[int]] = {}
    for book, chapter, verse in refs:
        chapters.setdefault((book, chapter), []).append(verse)
    said = '; '.join(reference(b, c, [v for v in vs if v])
                     for (b, c), vs in chapters.items())
    # The Bible's name stays on every slide: its terms ask for it.
    return f'{said} · {abbreviation(module)}' if said else abbreviation(module)


def _missing(module: str) -> str:
    return _('{bible} isn’t on this computer').format(
        bible=abbreviation(module))


def _bible(item: Item, style: Style) -> Built:
    names = [item['module']]
    if item['second'] and style.second:
        names.append(item['second'])
    installed = content.text_bible_names()
    for name in (item['module'], item['second']):
        if name and name not in installed:
            return Built([], _missing(name))
    book, chapter = item['book'], item['chapter']
    cols = [_load_column(name, book, chapter) for name in names]
    if not cols[0].projection.verses:
        return Built([], _('{book} isn’t in {bible}').format(
            book=reference(book, chapter), bible=abbreviation(names[0])))
    if len(cols) > 1 and not cols[1].projection.verses:
        cols, names = cols[:1], names[:1]   # this chapter in one Bible, then
    joined = present_align.coalesce(*(c.projection for c in cols))
    cols = [c._replace(projection=p) for c, p in zip(cols, joined)]
    every = sorted({v for c in cols for v, _h in c.projection.verses})
    aliases = joined[0].aliases
    wanted = every
    if item['verses']:
        asked = {aliases.get(v, v) for v in item['verses']}
        if 1 in asked:
            asked.add(0)            # a psalm's numbered title goes with it
        wanted = [v for v in every if v in asked]
    if not wanted:
        return Built([], _('{ref} isn’t in {bible}').format(
            ref=title(item), bible=abbreviation(names[0])))
    style = _with_one(style, item)
    alone = style.one_verse or len([v for v in wanted if v]) == 1
    numbers = style.numbers and not alone   # the foot says it already
    cells = [_cells(c, wanted, style, numbers) for c in cols]
    units = []
    for v in wanted:
        found = [c.get(v) for c in cells]
        units.append(Unit(
            cols=tuple(tuple(f[0]) if f else () for f in found),
            joins=tuple(bool(f and f[1]) for f in found),
            refs=tuple(f[2] if f else () for f in found), verse=v,
            # F5 on a verse: it opens its slide, not the verse before it.
            breaks=v == item.get('from')))
    base, most = _BIBLE if len(cols) == 1 else _TWO_BIBLES
    made = slides.make(units, style, Setting(base, most))
    for s in made:
        per = [[r for u in s.units for r in u.refs[c]]
               for c in range(len(cols))]
        s.foot = tuple(_reference_foot(refs, name)
                       for refs, name in zip(per, names))
        verses = sorted({r[2] for r in per[0] if r[2]} or
                        {r[2] for r in per[-1] if r[2]})
        said = passage_export.format_reference('', 0, verses).split(':')[-1]
        s.label = (ngettext('verse {v}', 'verses {v}', len(verses)).format(
            v=said) if verses else _('title'))
    return Built(made)


def _with_one(style: Style, item: Item) -> Style:
    from dataclasses import replace
    return replace(style, one_verse=True) if item.get('one') else style


# ── Hymns, words, creeds ─────────────────────────────────────────────────────

def _plain_lines(lines: list[str]) -> tuple[Line, ...]:
    return tuple(Line(html.escape(line.strip(), quote=False))
                 for line in lines if line.strip())


#: A stanza and its refrain share a slide up to this many lines.
_TOGETHER = 8


def _hymn(item: Item, style: Style) -> Built:
    h = hymnal.by_id(item['hymn'])
    if h is None:
        return Built([], _('This hymn isn’t in the Hymnal'))
    refrain = list(h.get('refrain') or [])
    stanzas = h['stanzas']
    chosen = [i for i in item['stanzas'] if i < len(stanzas)] \
        or list(range(len(stanzas)))
    units: list[Unit] = []

    def unit(lines: list[str], name: str, number: int = 0) -> None:
        units.append(Unit((_plain_lines(lines),), name=name, number=number,
                          breaks=True))
    if refrain and h.get('refrain_first'):
        unit(refrain, _('Refrain'))
    for i in chosen:
        name = _('Verse {n}').format(n=i + 1)
        if refrain and len(stanzas[i]) + len(refrain) <= _TOGETHER:
            unit([*stanzas[i], *refrain], name, i + 1)
            continue
        unit(stanzas[i], name, i + 1)
        if refrain:
            unit(refrain, _('Refrain'))
    by = h.get('author') or h.get('credit') or ''
    made = slides.make(units, style, Setting(
        *_SONG, centred=True, whole_lines=True, notice=h.get('notice') or ''))
    for s in made:
        s.label = s.units[0].name
        s.foot = (f'{h["title"]} · {by}' if by else h['title'],)
    return Built(made)


#: A text no wider or longer than this is set in the middle, as a song or a
#: title is; anything more reads from an edge.
_SHORT_LINE, _SHORT_LINES = 52, 10


def _groups(words: str) -> list[list[str]]:
    """Words of the reader's own, parted at blank lines."""
    out: list[list[str]] = [[]]
    for line in words.splitlines():
        if line.strip():
            out[-1].append(line)
        elif out[-1]:
            out.append([])
    return [g for g in out if g]


def _text(item: Item, style: Style) -> Built:
    groups = _groups(item['words']) or _groups(item['title'])
    centred = all(len(g) <= _SHORT_LINES
                  and all(len(line.strip()) <= _SHORT_LINE for line in g)
                  for g in groups)
    units = [Unit((_plain_lines(g),), breaks=True) for g in groups]
    made = slides.make(units, style, Setting(
        *_WORDS, centred=centred, whole_lines=centred))
    for s in made:
        s.label = slides.plain(s.units[0].cols[0][0].markup)
    return Built(made)


def _creed(item: Item, style: Style) -> Built:
    data = creeds.creed(item['creed'])
    if data is None:
        return Built([], _('This creed isn’t in the app'))
    parts = dict(data.get('sections') or [])
    units, section = [], ''
    for p in creeds.phrases(item['creed']):
        new = p['first'] and p['art'] in parts
        if new:
            section = _(parts[p['art']])
        line = _plain_lines([p['en']])[0]._replace(level=1)
        # "his only Son", "dead, and buried": a phrase that runs on.
        units.append(Unit(((line,),), joins=(line.markup[0].islower(),),
                          name=section, breaks=new))
    made = slides.make(units, style, Setting(*_WORDS))
    for s in made:
        s.label = s.units[0].name
        s.foot = (title(item),)
    return Built(made)


def _question(item: Item, style: Style) -> Built:
    import catechism
    q = next((q for q in catechism.questions() if q['n'] == item['n']), None)
    if q is None:
        return Built([], _('This question isn’t in the Catechism'))
    asked = _plain_lines([q['q']])
    units = [Unit((asked,), name=_('Question'), breaks=True),
             Unit(((Line(f'<i>{asked[0].markup}</i>'), Line('', GAP),
                    *_plain_lines([q['a']])),), name=_('Answer'), breaks=True)]
    made = slides.make(units, style, Setting(*_WORDS))
    for s in made:
        s.label = s.units[0].name
        s.foot = (_('The Baptist Catechism, question {n}').format(n=q['n']),)
    return Built(made)


def _collect(item: Item, style: Style) -> Built:
    import collects
    found = collects.collect_for(item['key'], item['lang'])
    if found is None:
        return Built([], _('This collect isn’t in the app'))
    made = slides.make(
        [Unit((_plain_lines(g),), breaks=True) for g in _groups(found[0])],
        style, Setting(*_WORDS))
    for s in made:
        s.label = _('Collect')
        s.foot = (found[1],)
    return Built(made)


def picture_file(item: Item) -> str:
    if item['source'] == 'file':
        return orders.picture_path(item['image'])
    if item['source'] == 'stone':
        import archaeology_bridge
        return archaeology_bridge.image_path(item['image'])
    import paths
    return os.path.join(paths.imagery_dir(), item['image'])


def _picture(item: Item, style: Style) -> Built:
    from gi.repository import GdkPixbuf
    path = picture_file(item)
    if (not os.path.exists(path)
            or GdkPixbuf.Pixbuf.get_file_info(path)[0] is None):
        return Built([], _('Scripture in Art isn’t on this computer')
                     if item['source'] == 'art'
                     else _('This picture isn’t on this computer'))
    return Built([Slide(units=[], size=0, style=style, setting=Setting(0, 0),
                        image=path, foot=(item['credit'],),
                        caption=html.escape(item['caption'], quote=False),
                        label=title(item))])


_BUILDERS: dict[str, Callable[[Item, Style], Built]] = {
    'bible': _bible, 'hymn': _hymn, 'text': _text, 'creed': _creed,
    'question': _question, 'collect': _collect, 'picture': _picture,
}


def build(item: Item, style: Style) -> Built:
    return _BUILDERS[item['kind']](item, style)


# ── Making items ─────────────────────────────────────────────────────────────

def bible_item(module: str, book: str, chapter: int,
               verses: list[int] | None = None, second: str = '') -> Item:
    return {'kind': 'bible', 'module': module, 'second': second, 'book': book,
            'chapter': chapter, 'verses': sorted(verses or []), 'one': False}


def text_item(words: str, name: str = '') -> Item:
    return {'kind': 'text', 'title': name, 'words': words}


_REF_RE = re.compile(
    r'^(?P<book>.+?)\s*(?P<chapter>\d+)\s*'
    r'(?:[:.,]\s*(?P<verses>\d+(?:\s*[-–—]\s*\d+)?'
    r'(?:\s*,\s*\d+(?:\s*[-–—]\s*\d+)?)*))?\s*$')


def parse_reference(text: str, find_book: Callable[[str], str | None]
                    ) -> tuple[str, int, list[int]] | None:
    """"John 3:16-18, 21" → ('John', 3, [16, 17, 18, 21]); no verses is the
    whole chapter. `find_book` answers a typed name with the book."""
    m = _REF_RE.match(text.strip())
    if m is None:
        return None
    book = find_book(m['book'].strip())
    if book is None:
        return None
    verses: set[int] = set()
    for part in re.split(r'\s*,\s*', m['verses'] or ''):
        if not part:
            continue
        first, *last = (int(n) for n in re.split(r'\s*[-–—]\s*', part))
        end = last[0] if last else first
        if end < first or first < 1:
            return None
        verses.update(range(first, min(end, first + 176) + 1))
    chapter = int(m['chapter'])
    if (chapter > 1 and not verses
            and sword_bridge.chapter_count(book, None) == 1):
        return book, 1, [chapter]       # "Jude 5" is a verse
    return book, chapter, sorted(verses)


def last_verse(module: str, book: str, chapter: int) -> int:
    """How many verses a chapter has. The app counts those of the 66 books;
    past them (Wisdom, Daniel 13) the module is asked."""
    counted = (book in sword_bridge._ALL_BOOKS
               and chapter <= sword_bridge.chapter_count(book, None))
    return sword_bridge.verse_count(book, chapter,
                                    None if counted else module)


_ACROSS_RE = re.compile(r'^(.+?)\s*(\d+)\s*[:.]\s*(\d+)\s*[-–—]\s*'
                        r'(\d+)\s*[:.]\s*(\d+)\s*$')


def across(text: str, module: str, second: str,
           find_book: Callable[[str], str | None]) -> tuple[str, list[Item]]:
    """"Isaiah 52:13-53:12": its name, and an item for each chapter. ('', [])
    for anything else."""
    m = _ACROSS_RE.match(text.strip())
    book = find_book(m[1]) if m and module else None
    if m is None or book is None:
        return '', []
    first, start, last, end = (int(m[i]) for i in range(2, 6))
    if not first < last <= min(first + 9, sword_bridge.chapter_count(
            book, module)):
        return '', []
    out = []
    for chapter in range(first, last + 1):
        lo = start if chapter == first else 1
        count = last_verse(module, book, chapter)
        hi = end if chapter == last else count
        if not 1 <= lo <= hi:
            return '', []
        whole = lo == 1 and hi >= count
        out.append(bible_item(module, book, chapter,
                              [] if whole else list(range(lo, hi + 1)), second))
    return f'{reference(book, first, [start])}–{last}:{end}', out


#: Between references in a list: "John 3:16; Romans 5:8, 1 John 4:9". A comma
#: before a number is only the next verse.
_BETWEEN_RE = re.compile(r'[;\n]+|,\s*(?=(?:[1-3]\s*)?[^\W\d_])')


def several(text: str, module: str, second: str,
            find_book: Callable[[str], str | None]) -> list[Item]:
    """The passages of a typed or pasted list, or [] when any part of it is
    not one: words of the reader's own may hold a semicolon."""
    parts = [p.strip() for p in _BETWEEN_RE.split(text) if p.strip()]
    if len(parts) < 2 or not module:
        return []
    out: list[Item] = []
    book = ''
    for part in parts:
        if not any(c.isalpha() for c in part):
            part = f'{book} {part}'     # "1 Corinthians 13:4-7; 14:1"
        more = across(part, module, second, find_book)[1]
        if not more:
            ref = parse_reference(part, find_book)
            if ref is None or not 1 <= ref[1] <= sword_bridge.chapter_count(
                    ref[0], module):
                return []
            more = [bible_item(module, *ref, second)]
        named = _ACROSS_RE.match(part) or _REF_RE.match(part)
        book = named[1] if named else ''
        out += more
    return out


# ── The day's readings ───────────────────────────────────────────────────────

_READ_RE = re.compile(r'(?:([^\W\d]+)\s+)?(\d+)(?::(\d+))?'
                      r'(?:–(\d+)(?::(\d+))?)?')


def _reading(module: str, book: str, ref: str
             ) -> list[tuple[str, int, list[int]]]:
    """A lectionary's reference by chapters: "6:8–7:5, 47–60", "1–2:3" (from
    the start of a chapter), "26:1–20; John 13:3–17"."""
    out: list[tuple[str, int, list[int]]] = []
    # The chapter whose verses a bare number names; 0 when it names a chapter.
    within = int(sword_bridge.chapter_count(book, None) == 1)
    for part in re.split(r'[,;]\s*', ref):
        m = _READ_RE.fullmatch(part.strip())
        if m is None:
            _log.warning('reading not understood: %s %s', book, ref)
            return []
        if m[1]:
            book, within = {'Matt': 'Matthew'}.get(m[1], m[1]), 0
        a, b, c, d = (int(m[i] or 0) for i in range(2, 6))
        if b:
            first, start = a, b
        elif within:
            first, start = within, a
        else:
            first, start = a, 1
        chapters = not b and not within
        last = c if d or (chapters and c) else first
        end = d or (0 if chapters else c or start)
        for chapter in range(first, last + 1):
            count = last_verse(module, book, chapter)
            lo = start if chapter == first else 1
            hi = end if chapter == last and end else count
            verses = ([] if lo == 1 and hi >= count > 0
                      else list(range(lo, hi + 1)))
            if out and out[-1][:2] == (book, chapter):
                out[-1][2].extend(verses)
            else:
                out.append((book, chapter, verses))
        within = 0 if chapters and not d else last
    return out


#: The Bible each lectionary's references to Wisdom, Judith and the like are
#: numbered for. Another numbers them its own way, and would show other verses.
_BEYOND_66 = {'anglican': 'KJVA', 'roman': 'DRC'}


def readings(day: datetime.date, evening: bool, tradition: str, module: str,
             second: str = '') -> list[Item]:
    """What the church calendar gives to read on a day: the psalms and lessons
    of the Office, or the Epistle and Gospel."""
    import lectionary
    out: list[Item] = []
    lessons: list[dict] = []
    if tradition == 'anglican':
        for p in lectionary.psalms(day, evening)[0]:
            out.append(bible_item(module, 'Psalms', p['psalm'], list(
                range(p['from'], p['to'] + 1)) if 'from' in p else [], second))
        lessons = lectionary.lessons(day, evening)
    elif tradition == 'roman':
        mass = lectionary.mass(day) or {}
        lessons = [mass[k] for k in ('epistle', 'gospel') if mass.get(k)]
    elif tradition in ('orthodox', 'orthodox_old'):
        liturgy = lectionary.liturgy(day, tradition == 'orthodox_old') or {}
        lessons = [x for k in ('epistles', 'gospels')
                   for x in liturgy.get(k, ())]
    for lesson in lessons:
        book, held = lesson['book'], module
        if lesson.get('apocrypha') or lesson.get('deuterocanon'):
            held = _BEYOND_66.get(tradition, module)
        elif not sword_bridge.module_has_book(module, book):
            # A New Testament, on a day that reads from the Old.
            held = next((m for m in ('KJVA', *content.text_bible_names())
                         if m in content.text_bible_names()
                         and sword_bridge.module_has_book(m, book)), module)
        found = (_reading(held, book, lesson['ref']) if lesson['ref']
                 else [(book, lesson['chapter'], [])])
        if tradition == 'roman' and not lesson.get('deuterocanon'):
            found = [app for part in found for app in _from_vulgate(*part)]
        if not found:       # the additions to Daniel 3: only the reference
            out.append(text_item(f'{book_label(book)} {lesson["ref"]}'))
        out += [bible_item(held, b, c, v, second if held == module else '')
                for b, c, v in found]
    return out


def _from_vulgate(book: str, chapter: int, verses: list[int]
                  ) -> list[tuple[str, int, list[int]]]:
    """The missal's verses as the app numbers them: its Mark 9:16 is 9:17.
    [] when the app has no such verses."""
    if not verses:
        return [(book, chapter, [])]
    chapters: dict[int, list[int]] = {}
    for v in verses:
        to = sword_bridge.vulgate_ref_to_app(book, chapter, v)
        if to[0].lower() != book.lower():
            return []
        chapters.setdefault(to[1], []).append(to[2])
    return [(book, c, vs) for c, vs in chapters.items()]


# ── Pictures by name ─────────────────────────────────────────────────────────

def pictures(text: str, most: int = 6) -> list[Item]:
    """The app's own pictures whose title, or artist, has every word of
    `text`: the words as they stand first, then the words in any order."""
    import archaeology_bridge
    import imagery_bridge
    from imagery_reader import picture_item
    said = hymnal.fold(text)
    words = [' ' + w for w in said.split()]
    if not words:
        return []
    ranked: list[tuple[int, int, Callable[[], Item]]] = []

    def look(name: str, by: str, make: Callable[[], Item]) -> None:
        name = ' ' + hymnal.fold(name)
        whole = f'{name} {hymnal.fold(by)}' if by else name
        if all(w in whole for w in words):
            rank = 0 if name.startswith((' ' + said, ' the ' + said)) \
                else 1 if ' ' + said in name else 2
            ranked.append((rank, len(ranked), make))
    for it in imagery_bridge.catalog():
        if it['path']:
            look(it['title'], it['artist'] or '',
                 lambda it=it: picture_item(it))        # type: ignore[misc]
    for chapter in archaeology_bridge.document()['chapters']:
        for e in chapter['entries']:
            look(e['title'], '', lambda e=e: {          # type: ignore[misc]
                'kind': 'picture', 'source': 'stone', 'image': e['image'],
                'title': e['title'], 'caption': e['title'],
                'credit': curl_quotes(e['credit'])})
    return [make() for _r, _i, make in sorted(ranked, key=lambda r: r[:2])
            [:most]]


def suggest(text: str, module: str, second: str,
            find_book: Callable[[str], str | None],
            collect: str | None = None) -> list[Item]:
    """What a typed line could add, the likeliest first; as the reader's own
    words, last."""
    text = text.strip()
    if not text:
        return []
    out: list[Item] = []
    ref = parse_reference(text, find_book)
    if ref and module:
        book, chapter, verses = ref
        if 1 <= chapter <= sword_bridge.chapter_count(book, module):
            out.append(bible_item(module, book, chapter, verses, second))
    said = hymnal.fold(text)
    if len(said) >= 3:
        for creed_id in creeds.TITLES:
            if said in hymnal.fold(title({'kind': 'creed', 'creed': creed_id})):
                out.append({'kind': 'creed', 'creed': creed_id})
        if collect and hymnal.fold(_('Collect')).startswith(said):
            out.append({'kind': 'collect', 'key': collect, 'lang': 'en'})
        out += [{'kind': 'hymn', 'hymn': h['id'], 'stanzas': []}
                for h in hymnal.search(text)[:6 - len(out)]]
        out += pictures(text)
    number = re.search(r'\d+$', said)
    words = said[:number.start()].strip() if number else said
    if number and len(words) >= 1 and any(
            hymnal.fold(w).startswith(words)
            for w in (_('Question'), _('Catechism'))):
        import catechism
        if 1 <= int(number.group()) <= len(catechism.questions()):
            out.append({'kind': 'question', 'n': int(number.group())})
    out.append(text_item(text))
    return out


def from_sermon(sermon: dict[str, Any], names: dict[str, str], module: str,
                second: str = '') -> list[Item]:
    """What a sermon has to show: its title, its one sentence, its headings
    and the passages it names, in the order it comes to them."""
    import journal_markup
    out: list[Item] = []
    lead = [sermon['title'].strip()]
    out += [text_item(w) for w in lead if w]
    if sermon['idea'].strip():
        out.append(text_item(sermon['idea'].strip()))
    if not module:
        names = {}
    seen: set[tuple] = set()

    def passage(book: str, chapter: int, verses: list[int]) -> None:
        key = (book, chapter, tuple(verses))
        if key not in seen:
            seen.add(key)
            out.append(bible_item(module, book, chapter, verses, second))
    for a in sermon['anchors'] if module else []:
        passage(a['book'], a['chapter'], a['verses'])
    for line in sermon['body'].splitlines():
        heading = re.match(r'#{1,3}\s+(.+)', line)
        if heading:
            out.append(text_item(journal_markup.preview(heading[1]).strip()))
        for _start, end, book, chapter, verse in \
                journal_markup.reference_spans(line, names):
            verses = [verse] if verse else []
            tail = re.match(r'\s*[-–—]\s*(\d+)', line[end:])
            if verse and tail and verse < int(tail[1]) <= verse + 176:
                verses = list(range(verse, int(tail[1]) + 1))
            passage(book, chapter, verses)
    return out


def sunday(day: datetime.date) -> datetime.date:
    """The Sunday that `day` is, or the next."""
    return day + datetime.timedelta(days=(6 - day.weekday()) % 7)


def next_sunday(today: datetime.date | None = None) -> str:
    """What a new order is called until it is given a name."""
    return format_date(sunday(today or datetime.date.today()))


def as_text(name: str, items: list[Item]) -> str:
    """The order on paper, for the musicians and whoever reads."""
    out = [name, '']
    for n, item in enumerate(items, 1):
        line = f'{n}. {title(item)}'
        if item['kind'] == 'bible':
            line += f' ({detail(item, None)})'
        elif item['kind'] == 'hymn':
            h = hymnal.by_id(item['hymn']) or {}
            sung = [str(i + 1) for i in item['stanzas']]
            more = [x for x in (
                h.get('author'), h.get('tune') and _('Tune: {name}').format(
                    name=h['tune']),
                sung and _('Verses {list}').format(list=', '.join(sung))) if x]
            line += f' ({"; ".join(more)})' if more else ''
        out.append(line)
    return '\n'.join(out) + '\n'
