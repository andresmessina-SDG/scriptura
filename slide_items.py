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
import slide_layouts
import slides
import songs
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
    'song': 'scriptura-audio-x-generic-symbolic',
    'text': 'scriptura-format-text-heading-symbolic',
    'cue': 'scriptura-view-list-ordered-symbolic',
    'countdown': 'scriptura-document-open-recent-symbolic',
    'creed': 'scriptura-creeds-symbolic',
    'question': 'scriptura-creeds-symbolic',
    'collect': 'scriptura-creeds-symbolic',
    'picture': 'scriptura-imagery-symbolic',
}


class Built(NamedTuple):
    slides: list[Slide]
    problem: str = ''
    unlaid: bool = False        # the words do not fit the layout asked for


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
        return item['title'].strip() or _unmarked(_first_line(item['words']))
    if kind == 'song':
        if item['title'].strip():
            return str(item['title'].strip())
        return next((p.slides[0][0] for p in songs.parts(item['words'])),
                    _('Song'))
    if kind == 'cue':
        return str(item['title'].strip())
    if kind == 'countdown':
        return _('Countdown to {time}').format(time=item['to'])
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
    if item.get('skip'):
        return _('Skipped')
    if kind == 'cue':
        return _('No slide')
    if kind == 'bible':
        what = abbreviation(item['module'])
        if slide_layouts.two_bibles(item):
            what = _('{a} and {b}').format(a=what,
                                           b=abbreviation(item['second']))
    else:
        what = {'hymn': _('Hymn'), 'text': _('Text'), 'creed': _('Creed'),
                'question': _('Catechism'), 'collect': _('Collect'),
                'song': _('Song'), 'countdown': _('Countdown'),
                'picture': _('Picture')}[kind]
    if item.get('every'):
        what += ' · ' + _('{n} s each').format(n=item['every'])
    if count is None or kind in ('picture', 'countdown'):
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
    markup = _BETWEEN_LETTERS_RE.sub('’', markup)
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


#: "God's": the mark in a word, and after its last s. It is never one of a
#: tag's.
_BETWEEN_LETTERS_RE = re.compile(
    r"(?<=[^\W\d_])(?:'|&#39;|&apos;)(?=[^\W\d_])"
    r"|(?<=s)(?:'|&#39;|&apos;)(?=\s)")
#: The words of Jesus, softer than on the page: here they can be a whole slide.
_RED = {False: ('#bb0000', '#9e2a1f'), True: ('#e07070', '#efa594')}


def _cells(col: _Column, wanted: list[int], style: Style, numbers: bool,
           red: str = '') -> dict[int, tuple[list[Line], bool, tuple]]:
    """{verse: (lines, runs on, printed references)} for the verses wanted.
    The whole chapter is walked: a line of poetry runs over from one verse
    into the next. `red` is a colour for the words of Jesus, for where the
    look's would not be read."""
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
            old, new = _RED[style.dark]
            more = [line._replace(markup=line.markup.replace(
                old, red or new)) for line in more]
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
    two = slide_layouts.two_bibles(item)
    if two and style.second:
        names.append(item['second'])
    installed = content.text_bible_names()
    for name in (item['module'], item['second'] if two else ''):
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
    path = picture_file(item) if item.get('image') else ''
    if item.get('layout') == 'behind' and slide_layouts._size(path):
        style = slide_layouts.over_picture(style)
    else:
        path = path if item.get('layout') != 'behind' else ''
    alone = style.one_verse or len([v for v in wanted if v]) == 1
    numbers = style.numbers and not alone   # the foot says it already
    cells = [_cells(c, wanted, style, numbers,
                    style.ink if item.get('layout') == 'behind' and path
                    else '') for c in cols]
    units = []
    for v in wanted:
        found = [c.get(v) for c in cells]
        units.append(Unit(
            cols=tuple(tuple(f[0]) if f else () for f in found),
            joins=tuple(bool(f and f[1]) for f in found),
            refs=tuple(f[2] if f else () for f in found), verse=v,
            # F5 on a verse: it opens its slide, not the verse before it.
            breaks=v == item.get('from')))
    setting, more = slide_layouts.passage(
        item, style, path, len(cols)) or (
            Setting(*(_BIBLE if len(cols) == 1 else _TWO_BIBLES)), {})
    made = slides.make(units, style, setting)
    for s in made:
        for name, value in more.items():
            setattr(s, name, value)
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
    return tuple(Line(html.escape(curl_quotes(line.strip()), quote=False))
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
    made = _sung(item, units, style, h.get('notice') or '')
    for s in made:
        s.label = s.units[0].name
        s.foot = (f'{h["title"]} · {by}' if by else h['title'],)
    return Built(made)


def _sung(item: Item, units: list[Unit], style: Style,
          notice: str) -> list[Slide]:
    if item.get('layout') == 'pair':
        return slide_layouts.sung(units, style, notice)
    return slides.make(units, style, Setting(
        *_SONG, centred=True, whole_lines=True, notice=notice))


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


#: What a line of one's own may ask for: **bold**, *italic*, "# " a heading,
#: "- " a point of a list.
_BOLD_RE = re.compile(r'\*\*(?=\S)(.+?)(?<=\S)\*\*')
_ITALIC_RE = re.compile(r'(?<![\w*])\*(?=[^\s*])([^*]+?)(?<=\S)\*(?![\w*])')
_HEADING_RE = re.compile(r'^#{1,3}\s+(?=\S)')
_POINT_RE = re.compile(r'^[-*•]\s+(?=\S)')


def _first_line(words: str) -> str:
    return next((x.strip() for x in words.splitlines() if x.strip()), '')


def _unmarked(line: str) -> str:
    """A line of one's own without the signs that say how it looks."""
    line = _POINT_RE.sub('', _HEADING_RE.sub('', line.strip()))
    return _ITALIC_RE.sub(r'\1', _BOLD_RE.sub(r'\1', line))


def _sign(line: str) -> str:
    """The "# " or "- " a line starts with, or ''."""
    m = _HEADING_RE.match(line) or _POINT_RE.match(line)
    return m.group() if m else ''


def embolden(line: str) -> str:
    """A line made bold, or plain again if it was all bold."""
    line = line.strip()
    sign = _sign(line)
    words = line[len(sign):]
    if not words:
        return line
    bold = _BOLD_RE.fullmatch(words)
    return sign + (bold[1] if bold and '**' not in bold[1] else f'**{words}**')


def begun(line: str, sign: str) -> str:
    """A line made a heading or a point, or plain again if it was one."""
    line = line.strip()
    was = _sign(line)
    return line[len(was):] if was == sign else sign + line[len(was):]


#: And a paragraph up to this long.
_NOTICE = 160


def _marked(line: str) -> Line:
    line = line.strip()
    heading, point = _HEADING_RE.match(line), _POINT_RE.match(line)
    if heading or point:
        line = line[(heading or point).end():]  # type: ignore[union-attr]
    markup = html.escape(curl_quotes(line), quote=False)
    markup = _ITALIC_RE.sub(r'<i>\1</i>', _BOLD_RE.sub(r'<b>\1</b>', markup))
    if heading:
        markup = f'<span size="125%" weight="bold">{markup}</span>'
    return Line(f'•\u2002{markup}', 1) if point else Line(markup)


def _text(item: Item, style: Style) -> Built:
    groups = _groups(item['words']) or _groups(item['title'])
    if item.get('layout'):
        laid = slide_layouts.text(item['layout'], groups, style)
        if laid:
            return Built(laid)
        return _text(item | {'layout': ''}, style)._replace(unlaid=True)
    centred = all(len(g) <= _SHORT_LINES
                  and all(len(_unmarked(line)) <= _SHORT_LINE
                          and not _POINT_RE.match(line.strip()) for line in g)
                  for g in groups)
    units = [Unit((tuple(map(_marked, g)),), breaks=True) for g in groups]
    # A sentence or two by itself reads as a notice, in the middle; a word or
    # two, such as "Welcome", as large as a title.
    notice = not centred and all(
        len(g) == 1 and len(g[0]) <= _NOTICE
        and not _POINT_RE.match(g[0].strip()) for g in groups)
    made = slides.make(units, style, Setting(
        _WORDS[0], 150 if centred else 110, centred=centred or notice,
        whole_lines=centred, even=notice))
    for s in made:
        s.label = slides.plain(s.units[0].cols[0][0].markup)
    return Built(made)


#: A line of a song longer than this is broken in two, or its slide would be
#: set small enough to hold it.
_SUNG_LINE = 44


def _halves(line: str) -> list[str]:
    """A long line in two, near its middle: after a comma if one is there."""
    if len(line) <= _SUNG_LINE:
        return [line]
    middle = len(line) / 2
    gaps = [m.start() for m in re.finditer(r'\s+', line)]
    pauses = [g for g in gaps if line[g - 1] in ',;:.!?—'
              and abs(g - middle) < len(line) / 5]
    if not gaps:
        return [line]
    at = min(pauses or gaps, key=lambda g: abs(g - middle))
    return [*_halves(line[:at]), *_halves(line[at:].strip())]


def _song(item: Item, style: Style) -> Built:
    known = songs.parts(item['words'])
    sung = songs.order_of(item['order'], known) or known
    units = [Unit((_plain_lines([half for line in lines
                                 for half in _halves(line)]),),
                  name=p.name or _('Verse {n}').format(n=p.verse),
                  number=0 if i else p.verse, breaks=True)
             for p in sung for i, lines in enumerate(p.slides)]
    credit, licence = item['credit'].strip(), settings.get('song_licence')
    if credit and licence:
        credit += ' · ' + _('CCLI Licence {number}').format(number=licence)
    made = _sung(item, units, style, credit)
    for s in made:
        s.label = s.units[0].name
        s.foot = (item['title'].strip(),)
    return Built(made)


def _cue(_item: Item, _style: Style) -> Built:
    return Built([])


def _countdown(item: Item, style: Style) -> Built:
    return Built([Slide(units=[], size=0, style=style, setting=Setting(0, 0),
                        caption=html.escape(item['words'].strip(), quote=False),
                        until=item['to'], label=item['to'])])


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
    made = slides.make(units, style, Setting(72, 100))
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
    if item.get('layout'):
        return Built(slide_layouts.picture(item, style, path))
    return Built([Slide(units=[], size=0, style=style, setting=Setting(0, 0),
                        image=path, foot=(item['credit'],),
                        # On one line: a second would run into the credit.
                        caption=html.escape(' · '.join(filter(None, map(
                            str.strip, item['caption'].splitlines()))),
                            quote=False),
                        label=title(item))])


_BUILDERS: dict[str, Callable[[Item, Style], Built]] = {
    'song': _song, 'cue': _cue, 'countdown': _countdown,
    'bible': _bible, 'hymn': _hymn, 'text': _text, 'creed': _creed,
    'question': _question, 'collect': _collect, 'picture': _picture,
}


def build(item: Item, style: Style) -> Built:
    if item.get('skip'):
        return Built([])
    return _BUILDERS[item['kind']](item, style)


# ── Making items ─────────────────────────────────────────────────────────────

def bible_item(module: str, book: str, chapter: int,
               verses: list[int] | None = None, second: str = '') -> Item:
    return {'kind': 'bible', 'module': module, 'second': second, 'book': book,
            'chapter': chapter, 'verses': sorted(verses or []), 'one': False}


def text_item(words: str, name: str = '') -> Item:
    return {'kind': 'text', 'title': name, 'words': words}


#: Bibles people ask for by name. One that is not on this computer is said to
#: be missing, and not taken for words to show.
_BIBLE_NAMES = frozenset(
    'amp asv bsb ceb cev csb drb erv esv gnb gnt hcsb jerusalem kjv lbla leb '
    'lsb mev msg nab nabre nasb nasb95 nbla ncv net nirv niv nkjv nlt nrsv '
    'nrsvue nvi ntv pdt rsv rv60 rva rvr rvr60 rvr95 rvr1960 rvr1995 rv1909 '
    'tla dhh web wlc ylt'.split())
_VERSION_RE = re.compile(r'^(.*\d[a-z]{0,2})\s*[,(]?\s*'
                         r'([^\W\d_][\w-]*)\s*\)?$')


def with_version(text: str) -> tuple[str, str, str]:
    """"John 3:16 KJV" → ("John 3:16", "KJV", ""): the reference, the Bible on
    this computer that was asked for, or the name of one that is not."""
    m = _VERSION_RE.match(text.strip())
    if m is None:
        return text, '', ''
    said = m[2].casefold()
    names = content.text_bible_names()
    for name in names:
        if said in (name.casefold(), abbreviation(name).casefold()):
            return m[1], name, ''
    ends = [n for n in names if len(said) > 3 and n.casefold().endswith(said)]
    if len(ends) == 1:
        return m[1], ends[0], ''
    return (m[1], '', m[2].upper()) if said in _BIBLE_NAMES else (text, '', '')


_ORDINALS = ((re.compile(r'^(?:first|1st|primer[ao]?|1(?:ra|ro|er|[ªº]))\s+',
                         re.IGNORECASE), '1 '),
             (re.compile(r'^(?:second|2nd|segund[ao]|2(?:da|do|[ªº]))\s+',
                         re.IGNORECASE), '2 '),
             (re.compile(r'^(?:third|3rd|tercer[ao]?|3(?:ra|ro|er|[ªº]))\s+',
                         re.IGNORECASE), '3 '))
_CHAPTER_RE = re.compile(r'(?<=[^\W\d_])\s+(?:chapters?|chap\.?|ch\.|cap[ií]tulos?|'
                         r'cap\.|глав[аы]|гл\.)\s*(?=\d)', re.IGNORECASE)
_VERSE_WORD_RE = re.compile(r'(?<=\d)\s*,?\s*(?:verses?|vv?\.?|vers[ií]culos?|'
                            r'стихи?|ст\.)\s*(?=\d)', re.IGNORECASE)
_HALF_RE = re.compile(r'(?<=\d)[a-d](?=\s*(?:$|[-–—,;]))')


def _tidy(text: str) -> str:
    """A reference as people say it, as `parse_reference` reads it: "First
    Corinthians chapter 13", "John 3:16b"."""
    text = text.strip()
    for pattern, number in _ORDINALS:
        text = pattern.sub(number, text)
    text = _VERSE_WORD_RE.sub(':', _CHAPTER_RE.sub(' ', text))
    return _HALF_RE.sub('', text) if ':' in text or '.' in text else text


_REF_RE = re.compile(
    r'^(?P<book>.+?)\s*(?P<chapter>\d+)\s*'
    r'(?:[:.,]\s*(?P<verses>\d+(?:\s*[-–—]\s*\d+)?'
    r'(?:\s*,\s*\d+(?:\s*[-–—]\s*\d+)?)*))?\s*$')


_ON_RE = re.compile(r'^(.*\d)\s*(ff?)\.?$')
_CHAPTERS_RE = re.compile(r'^(.*[^\W\d_.]\.?)\s*(\d+)\s*[-–—]\s*(\d+)$')


def parse_reference(text: str, find_book: Callable[[str], str | None]
                    ) -> tuple[str, int, list[int]] | None:
    """"John 3:16-18, 21" → ('John', 3, [16, 17, 18, 21]); no verses is the
    whole chapter. `find_book` answers a typed name with the book."""
    text = _tidy(text)
    on = _ON_RE.match(text)
    if on:                              # "Romans 8:28ff"
        ref = parse_reference(on[1], find_book)
        if ref is None or not ref[2]:
            return None
        most = sword_bridge.verse_count(ref[0], ref[1], None)
        end = most if len(on[2]) > 1 else min(ref[2][-1] + 1, most)
        return ref[0], ref[1], [*ref[2], *range(ref[2][-1] + 1, end + 1)]
    few = _CHAPTERS_RE.match(text)      # "Jude 3-5"
    if few:
        book = find_book(few[1].strip())
        if book is None or sword_bridge.chapter_count(
                book, None) != 1 or not 0 < int(few[2]) <= int(few[3]):
            return None
        return book, 1, list(range(int(few[2]), min(
            int(few[3]), sword_bridge.verse_count(book, 1, None)) + 1))
    m = _REF_RE.match(text)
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
    text = _tidy(text)
    few = _CHAPTERS_RE.match(text)
    if few and module:
        return _chapters(few, module, second, find_book)
    m = _ACROSS_RE.match(text)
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


def _chapters(m: re.Match, module: str, second: str,
              find_book: Callable[[str], str | None]) -> tuple[str, list[Item]]:
    """"Genesis 1-2": whole chapters."""
    book, first, last = find_book(m[1].strip()), int(m[2]), int(m[3])
    if book is None or not 0 < first < last <= min(
            first + 9, sword_bridge.chapter_count(book, module)):
        return '', []
    return (f'{reference(book, first)}–{last}',
            [bible_item(module, book, c, [], second)
             for c in range(first, last + 1)])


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
        part, version, _missing = with_version(part)
        if not any(c.isalpha() for c in part):
            part = f'{book} {part}'     # "1 Corinthians 13:4-7; 14:1"
        held = version or module
        beside = '' if held == second else second
        more = across(part, held, beside, find_book)[1]
        if not more:
            ref = parse_reference(part, find_book)
            if ref is None or not 1 <= ref[1] <= sword_bridge.chapter_count(
                    ref[0], held):
                return []
            more = [bible_item(held, *ref, beside)]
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


class Passages(NamedTuple):
    name: str = ''              # of more than one
    items: list[Item] = []
    missing: str = ''           # a Bible that was asked for and is not here


def passages(text: str, module: str, second: str,
             finder: Callable[[str], Callable[[str], str | None]]) -> Passages:
    """What a typed line names in the Bible: one passage, one that runs over
    chapters, or a list. `finder` answers a Bible with its book finder."""
    asked, version, missing = with_version(text)
    if version:
        module, second = version, '' if second == version else second
    if not module:
        return Passages()
    find = finder(module)
    ref = parse_reference(asked, find)
    if ref:
        if not 1 <= ref[1] <= sword_bridge.chapter_count(ref[0], module):
            return Passages()
        return Passages('', [bible_item(module, *ref, second)], missing)
    name, items = across(asked, module, second, find)
    if not items:
        items = several(asked, module, second, find)
        name = ngettext('{n} passage', '{n} passages',
                        len(items)).format(n=len(items))
    return Passages(name, items, missing) if items else Passages()


def _sure(said: str, *names: str) -> bool:
    """Whether a typed line can only mean this: its whole name, or the start
    of it in two words or more. "Welcome" is not yet "Welcome, sweet day"."""
    said = said.removeprefix('the ')
    return any(name == said or (' ' in said and name.startswith(said))
               for name in (hymnal.fold(n).removeprefix('the ')
                            for n in names))


def _of_ones_own(said: str) -> tuple[list[Item], list[Item]]:
    """Songs kept by name and words from other orders that a line may mean:
    those it names for sure, and the rest."""
    sure: list[Item] = []
    rest: list[Item] = []
    for item in orders.songs():
        words = hymnal.fold(item['words'])
        if _sure(said, item['title']) or (' ' in said and any(
                hymnal.fold(line).startswith(said)
                for line in item['words'].split('\n'))):
            sure.append(item)
        elif said in hymnal.fold(item['title']) or (' ' in said
                                                    and said in words):
            rest.append(item)
    seen = set()
    for order in orders.all_orders():
        for item in order['items']:
            if (item['kind'] != 'text' or item['words'] in seen
                    or len(item['words'].split()) < 2):
                continue
            name = hymnal.fold(title(item))
            if name.startswith(said) and hymnal.fold(item['words']) != said:
                seen.add(item['words'])
                (sure if _sure(said, title(item)) else rest).append(
                    {k: item[k] for k in ('kind', 'title', 'words')})
    return sure[:4], rest[:4]


def suggest(text: str, collect: str | None = None) -> list[Item]:
    """What a typed line could add besides a passage. First what it names for
    sure; then the words as they stand, so that Enter on "Welcome" is not a
    hymn that has the word; then whatever else has it."""
    text = text.strip()
    if not text:
        return []
    sure: list[Item] = []
    rest: list[Item] = []
    said = hymnal.fold(text)
    if len(said) >= 3:
        sure, rest = _of_ones_own(said)
        for creed_id in creeds.TITLES:
            item = {'kind': 'creed', 'creed': creed_id}
            if said in hymnal.fold(title(item)):
                (sure if _sure(said, title(item)) else rest).append(item)
        if collect and hymnal.fold(_('Collect')).startswith(said):
            rest.append({'kind': 'collect', 'key': collect, 'lang': 'en'})
        for h in hymnal.search(text)[:6]:
            (sure if _sure(said, h['title'], h['stanzas'][0][0]) else rest
             ).append({'kind': 'hymn', 'hymn': h['id'], 'stanzas': []})
        rest += pictures(text)
    number = re.search(r'\d+$', said)
    words = said[:number.start()].strip() if number else said
    if number and len(words) >= 1 and any(
            hymnal.fold(w).startswith(words)
            for w in (_('Question'), _('Catechism'))):
        import catechism
        if 1 <= int(number.group()) <= len(catechism.questions()):
            sure.append({'kind': 'question', 'n': int(number.group())})
    return [*sure, text_item(text), {'kind': 'cue', 'title': text}, *rest]


def from_sermon(sermon: dict[str, Any], names: dict[str, str], module: str,
                second: str = '') -> list[Item]:
    """What a sermon has to show: its title, its one sentence, its headings
    and the passages it names, in the order it comes to them. A heading with
    its passage beside it or on the next line is a point over a verse.

    Each has with it, as `sermon`, the words that are preached while it
    shows. A paragraph that names a passage is with that passage, and with
    each one it names: turning to a verse must not take the words away."""
    import journal_markup
    out: list[Item] = []
    if sermon['title'].strip():
        under = [reference(a['book'], a['chapter'], a['verses'])
                 for a in sermon['anchors'][:1]]
        out.append({**text_item('\n'.join([sermon['title'].strip(), *under])),
                    'layout': 'title'})
    if sermon['idea'].strip():
        out.append({**text_item(sermon['idea'].strip()), 'layout': 'point'})
    if not module:
        names = {}
    seen: set[tuple] = set()

    def passage(book: str, chapter: int, verses: list[int]) -> None:
        key = (book, chapter, tuple(verses))
        if key not in seen:
            seen.add(key)
            item = bible_item(module, book, chapter, verses, second)
            if waiting and verses and out[-1] is waiting[-1]:
                item.update(layout='point', point=out.pop()['words'])
            out.append(item)
    waiting: list[Item] = []        # a heading whose passage may come yet
    for a in sermon['anchors'] if module else []:
        passage(a['book'], a['chapter'], a['verses'])
    lines = sermon['body'].split('\n')
    lines = [line for line, kind in zip(
        lines, journal_markup.table_kinds(lines)) if kind != 'rule']
    spoken = journal_markup.for_delivery(sermon['body'])[0].split('\n')
    first: list[str] = []           # said before there is anything to show
    for line, words in zip(lines, spoken):
        n = len(out)
        heading = re.match(r'#{1,3}\s+(.+)', line)
        if heading:
            said = journal_markup.preview(heading[1]).strip()
            out.append({**text_item(said), 'layout': 'section'})
            waiting = out[-1:] if len(said) <= orders.LONGEST_POINT else []
        for _start, end, book, chapter, verse in \
                journal_markup.reference_spans(line, names):
            verses = [verse] if verse else []
            tail = re.match(r'\s*[-–—]\s*(\d+)', line[end:])
            if verse and tail and verse < int(tail[1]) <= verse + 176:
                verses = list(range(verse, int(tail[1]) + 1))
            passage(book, chapter, verses)
        if not heading:
            for item in out[n:] or out[-1:]:
                item.setdefault('sermon', []).append(words)
            if not out:
                first.append(words)
            if line.strip():
                waiting = []
    if out and first:
        out[0]['sermon'] = first + out[0].get('sermon', [])
    for item in out:
        words = '\n'.join(item.pop('sermon', [])).strip()
        if words:
            item['sermon'] = re.sub(r'\n{3,}', '\n\n', words)
    return out


def chosen(items: list[Item], picked: list[bool], words: bool) -> list[Item]:
    """The items picked of a sermon's. The words of one left out go to the
    item before it, with its heading: the sermon is whole, however few slides
    it has."""
    out: list[Item] = []
    first = ''
    for item, on in zip(items, picked):
        item = dict(item)
        said = item.pop('sermon', '')
        if on:
            out.append(item)
        elif item.get('point') or item.get('layout') == 'section':
            said = f'{item.get("point") or item["words"]}\n{said}'
        if not words or not said.strip():
            continue
        if not out:
            first = _run_on(first, said)
            continue
        out[-1]['sermon'] = _run_on(out[-1].get('sermon', '') or first, said)
        first = ''
    if out and first:
        out[0]['sermon'] = first
    return out


def _run_on(before: str, after: str) -> str:
    """One text after another; a paragraph that is with both comes once."""
    if before and after.split('\n', 1)[0] == before.rsplit('\n', 1)[-1]:
        after = after.partition('\n')[2]
    return f'{before}\n\n{after.strip()}'.strip()


def sunday(day: datetime.date) -> datetime.date:
    """The Sunday that `day` is, or the next."""
    return day + datetime.timedelta(days=(6 - day.weekday()) % 7)


def next_sunday(today: datetime.date | None = None) -> str:
    """What a new order is called until it is given a name."""
    return format_date(sunday(today or datetime.date.today()))


def as_text(name: str, items: list[Item]) -> str:
    """The order on paper, for the musicians and whoever reads."""
    out = [name, '']
    for n, item in enumerate((i for i in items if not i.get('skip')), 1):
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
        elif item['kind'] == 'song' and (item['credit'] or item['order']):
            line += f' ({"; ".join(filter(None, (item["credit"], item["order"])))})'
        out.append(line)
        if item.get('note'):
            out.append('   ' + ' '.join(item['note'].split()))
    return '\n'.join(out) + '\n'
