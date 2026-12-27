import bisect
import copy
import datetime
import functools
import json
import logging
import os
from collections.abc import Iterable, Sequence
from typing import Any, Callable, NamedTuple, TypedDict

import paths
from i18n import _, book_label


def N_(message: str) -> str:
    """No-op gettext marker for the plan names/descriptions in _PLANS;
    translated at display time (`plan_name`, `plan_description`)."""
    return message

# A reading is a whole chapter, (book, chapter), or a passage for a plan
# that reads part of one; a day's readings is a list of them; a plan stores
# 'days' as a list of days.
Chapter = tuple[str, int]
# (book, chapter, verse, end_chapter, end_verse); verse 0 is a whole chapter.
Passage = tuple[str, int, int, int, int]
Reading = Chapter | Passage
ReadingGroup = tuple[str, int, int]  # (book, start_ch, end_ch)


class PlanSummary(TypedDict):
    id: str
    name: str
    description: str
    total_days: int


class Standing(NamedTuple):
    """Where a plan stands today: the one answer Today, the menu and the
    plan's own page all read.

    `state` is 'waiting' (it begins on a later date), 'due', 'read' (today's
    day is read), 'rest' (a day off), 'lapsed' (the dates have run out with
    days unread) or 'finished'."""
    day: int            # the day to offer
    state: str
    missed: int         # days due before today and not read
    carry: int          # the first unread day, where carrying on begins
    ahead: int | None   # the next unread day after today's

_FILE: str = paths.reading_plans_path()
_log = logging.getLogger('scriptura.plans')
_cache: dict[str, Any] | None = None
_load_failed: bool = False  # Flipped if an existing file failed to parse.
# The UI registers a handler so a failed save (disk full, bad permissions)
# surfaces as a toast rather than silently losing the user's plan progress
# on the next launch — see annotations.py for the same pattern.
_on_save_error: Callable[[], None] | None = None


def set_save_error_handler(handler: Callable[[], None]) -> None:
    global _on_save_error
    _on_save_error = handler


def load_failed() -> bool:
    _load()  # ensure load was attempted before we read the flag
    return _load_failed

# (book, n_chapters) — names match sword_bridge._ALL_BOOKS exactly
_CHAPTERS = [
    ('Genesis', 50), ('Exodus', 40), ('Leviticus', 27), ('Numbers', 36), ('Deuteronomy', 34),
    ('Joshua', 24), ('Judges', 21), ('Ruth', 4), ('1 Samuel', 31), ('2 Samuel', 24),
    ('1 Kings', 22), ('2 Kings', 25), ('1 Chronicles', 29), ('2 Chronicles', 36),
    ('Ezra', 10), ('Nehemiah', 13), ('Esther', 10), ('Job', 42), ('Psalms', 150),
    ('Proverbs', 31), ('Ecclesiastes', 12), ('Song of Solomon', 8), ('Isaiah', 66),
    ('Jeremiah', 52), ('Lamentations', 5), ('Ezekiel', 48), ('Daniel', 12),
    ('Hosea', 14), ('Joel', 3), ('Amos', 9), ('Obadiah', 1), ('Jonah', 4),
    ('Micah', 7), ('Nahum', 3), ('Habakkuk', 3), ('Zephaniah', 3), ('Haggai', 2),
    ('Zechariah', 14), ('Malachi', 4),
    ('Matthew', 28), ('Mark', 16), ('Luke', 24), ('John', 21), ('Acts', 28),
    ('Romans', 16), ('1 Corinthians', 16), ('2 Corinthians', 13), ('Galatians', 6),
    ('Ephesians', 6), ('Philippians', 4), ('Colossians', 4), ('1 Thessalonians', 5),
    ('2 Thessalonians', 3), ('1 Timothy', 6), ('2 Timothy', 4), ('Titus', 3),
    ('Philemon', 1), ('Hebrews', 13), ('James', 5), ('1 Peter', 5), ('2 Peter', 3),
    ('1 John', 5), ('2 John', 1), ('3 John', 1), ('Jude', 1), ('Revelation', 22),
]

_OT = _CHAPTERS[:39]
_NT = _CHAPTERS[39:]

def _expand(books: list[tuple[str, int]]) -> list[Reading]:
    return [(b, c) for b, n in books for c in range(1, n + 1)]


def _spread(chapters: list[Reading], n_days: int) -> list[list[Reading]]:
    """The first cut, by counting chapters. A plan begun under it keeps it:
    the days read are stored by number, and a new cut would put other
    chapters under them."""
    n = len(chapters)
    return [chapters[n * d // n_days: n * (d + 1) // n_days] for d in range(n_days)]


def _make_blended() -> list[list[Reading]]:
    # Four daily streams: OT history/wisdom, OT prophecy, NT, Psalms+Proverbs.
    # Psalms and Proverbs are excluded from s1 — they're their own stream (s4),
    # so without this they'd be read twice a year.
    s1 = _spread(_expand([b for b in _OT[:22]
                          if b[0] not in ('Psalms', 'Proverbs')]), 365)
    s2 = _spread(_expand(_OT[22:]), 365)   # Isaiah–Malachi
    s3 = _spread(_expand(_NT), 365)
    s4 = _spread(_expand([('Psalms', 150), ('Proverbs', 31)]), 365)
    return [s1[d] + s2[d] + s3[d] + s4[d] for d in range(365)]


_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')

#: Words a minute, for "about 11 minutes". An ordinary pace for reading the
#: Bible with attention; the page says "about".
_PACE = 200


def _data_file(*parts: str) -> Any:
    """A data file's contents, or None. A plan without its file is left out
    of the list rather than taking the app down."""
    try:
        with open(os.path.join(_DATA, *parts), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        _log.warning('plan data unreadable: %s', e)
        return None


@functools.cache
def _lengths() -> dict[str, list[list[int]]]:
    """Each book's chapters as [words, verses], counted once from the King
    James Version. Changing a count moves the days of every plan cut by it."""
    return _data_file('plans', 'lengths.json') or {}


def _chapter_words(book: str, chapter: int) -> tuple[int, int]:
    try:
        words, verses = _lengths()[book][chapter - 1]
    except (KeyError, IndexError):
        return 600, 25          # an average chapter
    return words, verses


def words(readings: list[Reading]) -> int:
    """About how many words a day's readings hold. A passage takes its
    share of a chapter by its verses."""
    total = 0.0
    for book, c, v, c2, v2 in passages(readings):
        for ch in range(c, c2 + 1):
            n, verses = _chapter_words(book, ch)
            lo = v if ch == c and v else 1
            hi = v2 if ch == c2 and v2 else verses
            total += n * (hi - lo + 1) / verses
    return round(total)


def minutes(readings: list[Reading]) -> int:
    return max(1, round(words(readings) / _PACE))


def _cut(weights: Sequence[int], n_days: int) -> list[int]:
    """How many chapters each day takes, so the days come out as even as
    whole chapters in order allow (the least sum of squares).

    Only cuts near the even line are tried, where the best one is or one as
    good within a hundredth; the search widens if none of them fits."""
    n = len(weights)
    days = min(n_days, n)
    if days <= 0:
        return []
    upto = [0]
    for w in weights:
        upto.append(upto[-1] + w)
    for band in (5, 20, 80, n):
        layers: list[dict[int, tuple[int, int]]] = []
        best: dict[int, tuple[int, int]] = {0: (0, 0)}
        for d in range(1, days + 1):
            mid = n if d == days else bisect.bisect_left(
                upto, upto[-1] * d / days)
            # Each day has a chapter at least, and leaves one for the rest.
            mid = min(max(mid, d), n - (days - d))
            layer = {}
            for j in range(max(d, mid - band),
                           min(n - (days - d), mid + band) + 1):
                found = min(((cost + (upto[j] - upto[i]) ** 2, i)
                             for i, (cost, _i) in best.items() if i < j),
                            default=None)
                if found is not None:
                    layer[j] = found
            layers.append(layer)
            best = layer
        if n in best:
            break
    out, j = [], n
    for layer in reversed(layers):
        out.append(j - layer[j][1])
        j = layer[j][1]
    return out[::-1]


def _take(chapters: list[Reading], sizes: list[int]) -> list[list[Reading]]:
    out, i = [], 0
    for size in sizes:
        out.append(chapters[i:i + size])
        i += size
    return out


def _even(chapters: list[Reading], n_days: int) -> list[list[Reading]]:
    return _take(chapters, _cut([words([c]) for c in chapters], n_days))


def _even_blended() -> list[list[Reading]]:
    """The four streams, each kept in step with the year: laid into one line
    by how far through its own stream a chapter falls, then cut evenly."""
    streams = [
        _expand([b for b in _OT[:22] if b[0] not in ('Psalms', 'Proverbs')]),
        _expand(_OT[22:]), _expand(_NT),
        _expand([('Psalms', 150), ('Proverbs', 31)])]
    line = []
    for k, stream in enumerate(streams):
        sizes = [words([c]) for c in stream]
        read = 0
        for c, size in zip(stream, sizes):
            line.append(((read + size / 2) / sum(sizes), k, c))
            read += size
    line.sort(key=lambda t: t[:2])
    where = {c: k for _at, k, c in line}
    # Within a day each stream's chapters stand together.
    return [sorted(day, key=lambda c: where[c])
            for day in _even([c for _at, _k, c in line], 365)]


@functools.cache
def _life_of_christ() -> tuple[list[list[Reading]], list[list[str]]]:
    """The Life of Christ plan's days, and each day's harmony sections, from
    the file tools/harmony/build_life_plan.py writes."""
    days = (_data_file('harmony', 'life_of_christ.json') or {}).get('days', [])
    return ([[(b, c, v, c2, v2) for b, c, v, c2, v2 in d['passages']]
             for d in days], [d['sections'] for d in days])


def _mcheyne() -> list[list[Reading]]:
    return [[(b, c, v, c2, v2) for b, c, v, c2, v2 in day]
            for day in (_data_file('plans', 'mcheyne.json') or {}).get('days', [])]


def _prayer_book_psalms() -> list[list[Reading]]:
    """The 1662 Psalter's thirty days, each a morning and an evening
    portion: the division the Anglican office on Today already reads."""
    import lectionary
    out: list[list[Reading]] = []
    for day in lectionary.psalter():
        portions: list[Reading] = []
        for office in day:
            whole: list[Reading] = [('Psalms', p['psalm']) for p in office
                                    if 'from' not in p]
            portions += passages(whole)
            portions += [('Psalms', p['psalm'], p['from'], p['psalm'], p['to'])
                         for p in office if 'from' in p]
        out.append(portions)
    return out


def _proverbs_by_date(first: datetime.date) -> list[list[Reading]]:
    """The chapter with the date's own number, from `first` until all
    thirty-one are read. The last day of a short month reads the rest."""
    out: list[list[Reading]] = []
    unread = set(range(1, 32))
    day = first
    while unread:
        after = day + datetime.timedelta(days=1)
        last = 31 if after.month != day.month else day.day
        out.append([('Proverbs', c) for c in range(day.day, last + 1)
                    if c in unread])
        unread -= set(range(day.day, last + 1))
        day = after
    return out


#: (id, name, description). The days are `_new_days`, or `_old_days` for a
#: plan begun before the cut by length.
_PLANS: list[tuple[str, str, str]] = [
    ('bible_1_year', N_('Bible in a Year'),
     N_('Read the entire Bible cover to cover in 365 days.')),
    ('blended_1_year', N_('Bible in a Year — Blended'),
     N_('Four streams spread across 365 days — OT history, OT prophecy, NT, Psalms/Proverbs. Most days draw on two or three.')),
    ('mcheyne_1_year', N_('M’Cheyne’s Calendar'),
     N_('Robert Murray M’Cheyne’s plan of 1842. In a year it reads the Old Testament once, and the New Testament and the Psalms twice.')),
    ('ot_1_year', N_('Old Testament in a Year'),
     N_('Read the Old Testament in 365 days.')),
    ('nt_90_days', N_('New Testament in 90 Days'),
     N_('Read through the entire New Testament in three months.')),
    ('life_of_christ_40_days', N_('Life of Christ in 40 Days'),
     N_('The four Gospels in the order of the events, every account of '
        'each, after Robertson’s harmony.')),
    ('psalms_30_days', N_('Psalms in 30 Days'),
     N_('The Prayer Book’s thirty days: a portion for the morning and one for the evening.')),
    ('proverbs_31_days', N_('Proverbs in 31 Days'),
     N_('The chapter with the day’s own number: chapter 27 on the 27th.')),
]

#: The plan whose chapter is the date's. Its dates are not moved while it
#: runs, or chapter 27 would leave the 27th.
_BY_DATE = 'proverbs_31_days'


@functools.cache
def _old_days(plan_id: str) -> list[list[Reading]] | None:
    """The days as they were before the cut by length; None where the plan
    has not changed since, or is newer."""
    psalms, proverbs = [('Psalms', 150)], [('Proverbs', 31)]
    return {
        'bible_1_year': lambda: _spread(_expand(_OT + _NT), 365),
        'blended_1_year': _make_blended,
        'ot_1_year': lambda: _spread(_expand(_OT), 365),
        'nt_90_days': lambda: _spread(_expand(_NT), 90),
        'psalms_30_days': lambda: _spread(_expand(psalms), 30),
        'proverbs_31_days': lambda: _spread(_expand(proverbs), 31),
    }.get(plan_id, lambda: None)()


@functools.cache
def _new_days(plan_id: str) -> list[list[Reading]]:
    return {
        'bible_1_year': lambda: _even(_expand(_OT + _NT), 365),
        'blended_1_year': _even_blended,
        'mcheyne_1_year': _mcheyne,
        'ot_1_year': lambda: _even(_expand(_OT), 365),
        'nt_90_days': lambda: _even(_expand(_NT), 90),
        'life_of_christ_40_days': lambda: _life_of_christ()[0],
        'psalms_30_days': _prayer_book_psalms,
    }.get(plan_id, lambda: [])()


def get_plans() -> list[PlanSummary]:
    """The plans that come with the app, then the reader's own."""
    listed = [(pid, _(name), _(about)) for pid, name, about in _PLANS]
    listed += [(pid, own['name'], '') for pid, own in _own(_load()).items()]
    return [{'id': pid, 'name': name, 'description': about,
             'total_days': len(get_plan_days(pid))}
            for pid, name, about in listed if get_plan_days(pid)]


def plan_name(plan_id: str) -> str:
    own = _own(_load()).get(plan_id)
    if own is not None:
        return str(own['name'])
    return next((_(name) for pid, name, _about in _PLANS if pid == plan_id),
                plan_id)


def is_own(plan_id: str) -> bool:
    return plan_id in _own(_load())


def get_plan_days(plan_id: str) -> list[list[Reading]]:
    d = _load()
    own = _own(d).get(plan_id)
    if own is not None:
        return _take(_expand([(b, n) for b, n in _CHAPTERS
                              if b in own['books']]), own['sizes'])
    run = _run(d, plan_id)
    if plan_id == _BY_DATE and (run.get('cut') == _CUT
                                or not _begun(d, plan_id)):
        return _proverbs_by_date(_date(run.get('begun'))
                                 or datetime.date.today())
    if run.get('cut') != _CUT and _begun(d, plan_id):
        old = _old_days(plan_id)
        if old is not None:
            return old
    return _new_days(plan_id)


def day_sections(plan_id: str, day_idx: int) -> list[str]:
    """The harmony sections a plan's day reads; [] for a plan of chapters."""
    if plan_id != 'life_of_christ_40_days':
        return []
    days = _life_of_christ()[1]
    return days[day_idx] if 0 <= day_idx < len(days) else []


def portion_name(plan_id: str, readings: list[Reading], index: int) -> str:
    """'Morning' or 'Evening' for the Prayer Book's psalms, else ''."""
    if plan_id != 'psalms_30_days' or len(readings) != 2 \
            or len(readings[0]) == 2:
        return ''
    return _('Morning') if index == 0 else _('Evening')


def group_readings(readings: list[Chapter]) -> list[ReadingGroup]:
    """Return [(book, start_ch, end_ch)] for contiguous same-book runs."""
    groups: list[ReadingGroup] = []
    i = 0
    while i < len(readings):
        book, ch = readings[i]
        end = ch
        while (i + 1 < len(readings)
               and readings[i + 1][0] == book
               and readings[i + 1][1] == end + 1):
            i += 1
            end = readings[i][1]
        groups.append((book, ch, end))
        i += 1
    return groups


def passages(readings: list[Reading]) -> list[Passage]:
    """A day's readings as passages: a run of whole chapters is one passage
    with verse 0, and a passage stays as it is."""
    out: list[Passage] = []
    run: list[Chapter] = []
    for r in readings + [('', 0, 0, 0, 0)]:      # the sentinel ends a run
        if len(r) == 2:
            run.append(r)
            continue
        out += [(b, s, 0, e, 0) for b, s, e in group_readings(run)]
        run = []
        if r[0]:
            out.append(r)
    return out


def passage_text(p: Passage, book: str) -> str:
    """One passage under the given book name: 'Gen 1–3', 'Luke 6:17–49',
    'Luke 7:36–8:3'."""
    _b, c, v, c2, v2 = p
    if not v:
        return f'{book} {c}' if c == c2 else f'{book} {c}–{c2}'
    if c != c2:
        return f'{book} {c}:{v}–{c2}:{v2}'
    return f'{book} {c}:{v}' if v == v2 else f'{book} {c}:{v}–{v2}'


def unbroken(text: str) -> str:
    """A passage line that never breaks inside a reference's numbers: a line
    ending 'Mark 3:19–' read as a mistake. Only the dash is held; binding
    the book name too left '1-е Коринфянам 11:23–26' wider than a narrow
    Today page (352px at 32px, measured)."""
    return text.replace('–', '–\u2060')


def passage_parts(readings: list[Reading]) -> list[str]:
    """The day's readings with full localized book names, one part a book:
    'Psalms 111–115', and a book read twice in a row is named once, as a
    citation is written — 'Luke 1:1–38; 3:23–38', 'Mark 14:18–25, 27–31'.
    A Life of Christ day lists up to eight passages, and named one by one
    they stood six lines tall and made the page scroll."""
    parts: list[str] = []
    last = ('', 0)          # the book and chapter the part before ended in
    spans: list[Passage] = []
    for p in passages(readings):
        # Whole chapters that follow on are one run here, though they are
        # read as two: the morning's psalms and the evening's.
        if (spans and spans[-1][0] == p[0] and spans[-1][3] + 1 == p[1]
                and not (spans[-1][2] or spans[-1][4] or p[2] or p[4])):
            spans[-1] = (*spans[-1][:3], p[3], 0)
        else:
            spans.append(p)
    for p in spans:
        b, c, v, c2, _v2 = p
        whole = passage_text(p, book_label(b))
        if parts and b == last[0]:
            rest = whole[len(book_label(b)) + 1:]
            if v and c == last[1]:
                parts[-1] += ', ' + rest[len(f'{c}:'):]
            else:
                parts[-1] += '; ' + rest
        else:
            parts.append(whole)
        last = (b, c2)
    return parts


def format_passages(readings: list[Reading]) -> str:
    """Compress [(book, ch), …] into e.g. 'Genesis 1–3 · Matthew 1', under
    the book names of the app's language."""
    return ' · '.join(passage_parts(readings))


# ── Progress persistence ───────────────────────────────────────────────────────

def _load() -> dict[str, Any]:
    global _cache, _load_failed
    if _cache is None:
        if not os.path.exists(_FILE):
            _cache = {}
            return _cache
        try:
            with open(_FILE, encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError('reading_plans.json is not an object')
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
    return _cache


def _save(d: dict[str, Any]) -> bool:
    """Write the store, reporting whether it reached disk.
    The cache is updated either way — see annotations._save."""
    global _cache
    _cache = d
    # Atomic write (tmp + fsync + os.replace) so a crash mid-write can't
    # truncate the user's plan progress — matching settings/annotations/
    # bookmarks. See annotations._save for the rationale.
    tmp = _FILE + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, indent=2, ensure_ascii=False)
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
        if _on_save_error is not None:
            try:
                _on_save_error()
            except Exception:
                _log.exception('save-error handler raised')
        return False
    return True


def _section(d: dict[str, Any], key: str) -> dict[str, Any]:
    """Return `d[key]` as a dict, repairing a non-dict value in place."""
    val = d.get(key)
    if not isinstance(val, dict):
        val = {}
        d[key] = val
    return val


def _completed_days(d: dict[str, Any], plan_id: str) -> list[int]:
    comp = d.get('completed')
    if not isinstance(comp, dict):
        return []
    raw = comp.get(plan_id, [])
    if not isinstance(raw, list):
        return []
    return [x for x in raw if type(x) is int and x >= 0]


#: The present cut of the built-in plans, stamped on a plan as it begins. A
#: change to `_cut` or to a plan's chapters is a new number and an entry in
#: `_old_days`, never an edit: the days read are stored by number.
_CUT = 2


def _date(value: object) -> datetime.date | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def _start(d: dict[str, Any], plan_id: str) -> str | None:
    starts = d.get('start_dates')
    start = starts.get(plan_id) if isinstance(starts, dict) else None
    return start if isinstance(start, str) else None


def _begun(d: dict[str, Any], plan_id: str) -> bool:
    return _start(d, plan_id) is not None or bool(_completed_days(d, plan_id))


def _run(d: dict[str, Any], plan_id: str) -> dict[str, Any]:
    """This reading of a plan: `cut`, `begun` and `ended` (dates), and the
    place in the day being read (`day`, `read`, `at`). {} for a plan begun
    before these were kept."""
    runs = d.get('runs')
    run = runs.get(plan_id) if isinstance(runs, dict) else None
    return run if isinstance(run, dict) else {}


def _keep_run(d: dict[str, Any], plan_id: str) -> dict[str, Any]:
    runs = _section(d, 'runs')
    if not isinstance(runs.get(plan_id), dict):
        runs[plan_id] = {}
    run: dict[str, Any] = runs[plan_id]
    return run


def _own(d: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The reader's own plans, those that can be read: books of the 66, and
    day sizes that add up to their chapters."""
    own = d.get('own')
    if not isinstance(own, dict):
        return {}
    out = {}
    for pid, p in own.items():
        if not (isinstance(p, dict) and isinstance(p.get('name'), str)
                and p['name'] and isinstance(p.get('books'), list)
                and isinstance(p.get('sizes'), list)
                and isinstance(p.get('off'), list)):
            continue
        chapters = sum(n for b, n in _CHAPTERS if b in p['books'])
        if (p['sizes'] and sum(p['sizes'] if all(
                type(n) is int and n > 0 for n in p['sizes']) else [0])
                == chapters):
            out[pid] = p
    return out


def get_active() -> tuple[str | None, str | None]:
    """Return (plan_id, start_date_str_or_None) for the leading plan."""
    d = _load()
    plan_id = d.get('plan_id')
    if not isinstance(plan_id, str) or not plan_id:
        return None, None
    return plan_id, _start(d, plan_id)


def running() -> list[str]:
    """The plans being read, the leading one first; two at most."""
    d = _load()
    seats = [pid for pid in (d.get('plan_id'), d.get('second'))
             if isinstance(pid, str)]
    plans = [pid for pid in dict.fromkeys(seats)
             if _start(d, pid) and get_plan_days(pid)]
    # One that is finished gives the lead to one that is not.
    return sorted(plans, key=lambda p: standing(p).state == 'finished')


def set_start_date(plan_id: str, date_str: str) -> None:
    """Date a plan's first day. It leads, unless it is the second plan."""
    d = _load()
    if d.get('second') != plan_id:
        d['plan_id'] = plan_id
    _section(d, 'start_dates')[plan_id] = date_str
    _save(d)


def _seat(d: dict[str, Any], plan_id: str, instead_of: str | None) -> None:
    """Put a plan among the running ones: in the place of `instead_of`, else
    beside the one that is running, else leading."""
    now = running()
    if plan_id in now:
        return
    if instead_of in now:
        now[now.index(instead_of)] = plan_id
    else:
        now = now[:1] + [plan_id]
    d['plan_id'] = now[0]
    d.pop('second', None)
    if len(now) > 1:
        d['second'] = now[1]


def begin(plan_id: str, first: datetime.date,
          instead_of: str | None = None) -> None:
    """Begin a plan from its first day on `first`, forgetting any earlier
    reading of it."""
    d = _load()
    _seat(d, plan_id, instead_of)
    _section(d, 'completed').pop(plan_id, None)
    _section(d, 'runs')[plan_id] = {'cut': _CUT, 'begun': first.isoformat()}
    _section(d, 'start_dates')[plan_id] = first.isoformat()
    _save(d)


def take_up(plan_id: str, instead_of: str | None = None) -> None:
    """Go back to a plan that was put away, where it was left."""
    d = _load()
    _seat(d, plan_id, instead_of)
    if _start(d, plan_id) is None:      # days read, and no dates kept
        carry_on(plan_id)
    _save(d)


def put_away(plan_id: str) -> None:
    """Stop showing a plan, keeping every day read and its dates."""
    d = _load()
    if d.get('plan_id') == plan_id:
        d['plan_id'] = d.pop('second', None)
    elif d.get('second') == plan_id:
        d.pop('second')
    _save(d)


def reset_progress(plan_id: str) -> None:
    """Wipe a plan's start date and every completed day — a full reset back
    to the not-started state, so a later Start begins genuinely fresh."""
    d = _load()
    for key in ('start_dates', 'completed', 'runs'):
        _section(d, key).pop(plan_id, None)
    put_away(plan_id)


#: What one plan has in the store, beside its place among the running ones.
_KEPT = ('start_dates', 'completed', 'runs', 'own')


def progress(plan_id: str) -> dict[str, Any]:
    """Everything stored for a plan, for `restore_progress`."""
    d = _load()
    kept: dict[str, Any] = {key: _section(d, key)[plan_id] for key in _KEPT
                            if plan_id in _section(d, key)}
    kept['seats'] = (d.get('plan_id'), d.get('second'))
    return copy.deepcopy(kept)


def restore_progress(plan_id: str, saved: dict[str, Any]) -> None:
    """Put a plan back as `progress` found it."""
    d = _load()
    for key in _KEPT:
        if key in saved:
            _section(d, key)[plan_id] = copy.deepcopy(saved[key])
        else:
            _section(d, key).pop(plan_id, None)
    # A plan begun since keeps its place, if there is one.
    seats = [pid for pid in dict.fromkeys(
        (*saved['seats'], d.get('plan_id'), d.get('second')))
        if pid and (pid != plan_id or pid in saved['seats'])]
    d['plan_id'] = seats[0] if seats else None
    d.pop('second', None)
    if len(seats) > 1:
        d['second'] = seats[1]
    _save(d)


def get_completed(plan_id: str) -> set[int]:
    return set(_completed_days(_load(), plan_id))


def _note_end(d: dict[str, Any], plan_id: str) -> None:
    """Date the end of a plan as its last day is read, and take the date
    back if a day is unmarked."""
    total = len(get_plan_days(plan_id))
    if total and len(set(_completed_days(d, plan_id))) >= total:
        _keep_run(d, plan_id).setdefault(
            'ended', datetime.date.today().isoformat())
    else:
        _run(d, plan_id).pop('ended', None)


def set_day_done(plan_id: str, day_idx: int, done: bool) -> None:
    d = _load()
    comp = _completed_days(d, plan_id)
    if done and day_idx not in comp:
        comp.append(day_idx)
    elif not done and day_idx in comp:
        comp.remove(day_idx)
    _section(d, 'completed')[plan_id] = comp
    run = _run(d, plan_id)
    if run.get('day') == day_idx:
        for key in ('day', 'read', 'at'):
            run.pop(key, None)
    _note_end(d, plan_id)
    _save(d)


def mark_done_through(plan_id: str, last_idx: int) -> set[int]:
    """Mark days 0..last_idx (inclusive) read, preserving any later days
    already done. Returns the resulting completed set."""
    d = _load()
    comp = set(_completed_days(d, plan_id))
    comp.update(range(last_idx + 1))
    _section(d, 'completed')[plan_id] = sorted(comp)
    _note_end(d, plan_id)
    _save(d)
    return comp


# ── The place within a day ─────────────────────────────────────────────────────

def day_place(plan_id: str, day: int) -> tuple[int, int | None, set[int]]:
    """(passage, chapter, passages read): where a day was left, so it opens
    there. (0, None, set()) for a day not begun."""
    run = _run(_load(), plan_id)
    days = get_plan_days(plan_id)
    if run.get('day') != day or not 0 <= day < len(days):
        return 0, None, set()
    spans = passages(days[day])
    raw = run.get('read')
    read = {i for i in (raw if isinstance(raw, list) else [])
            if type(i) is int and 0 <= i < len(spans)}
    at = run.get('at')
    if (isinstance(at, list) and len(at) == 2
            and all(type(n) is int for n in at)
            and 0 <= at[0] < len(spans) and at[0] not in read
            and spans[at[0]][1] <= at[1] <= spans[at[0]][3]):
        return at[0], at[1], read
    left = [i for i in range(len(spans)) if i not in read]
    return (left[0] if left else 0), None, read


def keep_place(plan_id: str, day: int, index: int, chapter: int,
               read: Iterable[int]) -> None:
    """Remember the passage and chapter a day has reached, and the passages
    read to their end."""
    d = _load()
    _keep_run(d, plan_id).update(
        day=day, read=sorted(read), at=[index, chapter])
    _save(d)


# ── The schedule ───────────────────────────────────────────────────────────────

def days_off(plan_id: str) -> frozenset[int]:
    """The weekdays (Monday 0) a plan of the reader's own leaves free."""
    own = _own(_load()).get(plan_id)
    if own is None:
        return frozenset()
    off = frozenset(n for n in own['off'] if type(n) is int and 0 <= n <= 6)
    return off if len(off) < 7 else frozenset()


def _reading_dates(first: datetime.date,
                   off: Iterable[int] = ()) -> Iterable[datetime.date]:
    day = first
    while True:
        if day.weekday() not in off:
            yield day
        day += datetime.timedelta(days=1)


def day_dates(plan_id: str) -> list[datetime.date]:
    """The date of each of a running plan's days."""
    first = _date(_start(_load(), plan_id)) or datetime.date.today()
    return [day for day, _d in zip(_reading_dates(first, days_off(plan_id)),
                                   get_plan_days(plan_id))]


def lapsed(plan_id: str, start_date_str: str, total: int) -> bool:
    """True when the calendar has run past the plan while days are unread."""
    return standing(plan_id, start_date_str, total).state == 'lapsed'


def can_carry_on(plan_id: str) -> bool:
    """Whether to offer moving the dates: days were missed, and the plan is
    not the one whose chapter is the date's own."""
    now = standing(plan_id)
    return now.missed > 0 and (
        now.state == 'lapsed' or plan_id != _BY_DATE
        or _run(_load(), plan_id).get('cut') != _CUT)


def carry_on(plan_id: str) -> None:
    """Move a plan's dates so today is its first unread day, keeping every
    day already read and marking nothing.

    The new start date is set back by the first unread day, so today IS that
    day and the schedule runs on from it. Starting at day 1 instead would offer
    a reader who read 20 days their first day again, already ticked."""
    off = days_off(plan_id)
    day = datetime.date.today()
    left = standing(plan_id).carry
    while day.weekday() in off:
        day += datetime.timedelta(days=1)
    while left:
        day -= datetime.timedelta(days=1)
        if day.weekday() not in off:
            left -= 1
    set_start_date(plan_id, day.isoformat())


def today_index(start_date_str: str, off: Iterable[int] = ()) -> int:
    """0-based day index for today. Negative if plan hasn't started yet. On
    a day off, the reading day before it."""
    first = _date(start_date_str)
    if first is None:
        return 0
    gone = (datetime.date.today() - first).days
    if gone < 0 or not off:
        return gone
    weeks, rest = divmod(gone + 1, 7)
    return weeks * (7 - len(set(off))) + sum(
        (first.weekday() + n) % 7 not in off for n in range(rest)) - 1


def standing(plan_id: str, start_date_str: str | None = None,
             total: int | None = None) -> Standing:
    """Where a plan stands today.

    A plan is finished when its days have been READ, not when the calendar
    has run past its length. A reader who starts a thirty-day plan, reads two
    days and comes back in September has not finished it; the schedule has
    simply lapsed, and the day to offer is the earliest one still unread.

    Inside the schedule the day is the date's own, read or not: a reader who
    is keeping up sees the date's reading, and one who missed some is offered
    the move (`carry_on`) rather than given it."""
    if start_date_str is None:
        start_date_str = _start(_load(), plan_id) or ''
    if total is None:
        total = len(get_plan_days(plan_id))
    if total <= 0:
        return Standing(0, 'due', 0, 0, None)
    unread = sorted(set(range(total)) - get_completed(plan_id))
    off = days_off(plan_id)
    idx = today_index(start_date_str, off) if off \
        else today_index(start_date_str)
    if not unread:
        return Standing(max(0, min(idx, total - 1)), 'finished', 0, 0, None)
    carry = unread[0]
    if idx >= total:
        return Standing(carry, 'lapsed', len(unread), carry, None)
    first = _date(start_date_str)
    begun = first is None or first <= datetime.date.today()
    if begun and datetime.date.today().weekday() in off:
        # A day off: the reading before it is due by now, the next is not.
        after = [i for i in unread if i > idx]
        return Standing(after[0] if after else carry,
                        'rest' if after else 'lapsed',
                        sum(i <= idx for i in unread), carry,
                        after[0] if after else None)
    if idx < 0:
        return Standing(carry, 'waiting', 0, carry, None)
    ahead = next((i for i in unread if i > idx), None)
    missed = sum(i < idx for i in unread)
    return Standing(idx, 'due' if idx in unread else 'read', missed, carry,
                    ahead)


def plan_anchor(plan_id: str, start_date_str: str,
                total: int) -> tuple[int, bool]:
    """(day index to show today, whether the plan is finished)."""
    now = standing(plan_id, start_date_str, total)
    return now.day, now.state == 'finished'


def ran(plan_id: str) -> tuple[datetime.date | None, datetime.date | None]:
    """The dates a finished plan was begun and ended, where they are known."""
    d = _load()
    run = _run(d, plan_id)
    return (_date(run.get('begun')) or _date(_start(d, plan_id)),
            _date(run.get('ended')))


# ── Plans of the reader's own ──────────────────────────────────────────────────

def books() -> list[str]:
    return [b for b, _n in _CHAPTERS]


def outline(chosen: Iterable[str], first: datetime.date, last: datetime.date,
            off: Iterable[int] = ()) -> list[list[Reading]]:
    """The days a plan of these books would have between two dates. Never
    more days than chapters, so a short book ends sooner."""
    chosen = set(chosen)
    off = set(off)
    span = sum((first + datetime.timedelta(days=n)).weekday() not in off
               for n in range((last - first).days + 1))
    return _even(_expand([(b, n) for b, n in _CHAPTERS if b in chosen]), span)


def add_own(name: str, chosen: Iterable[str], days: list[list[Reading]],
            off: Iterable[int] = ()) -> str:
    """Keep a plan of the reader's own, and return its id. The size of each
    day is kept rather than worked out again, so a later change to the cut
    cannot move its chapters."""
    d = _load()
    own = _section(d, 'own')
    n = 1
    while f'own-{n}' in own or _begun(d, f'own-{n}'):
        n += 1
    chosen = set(chosen)
    own[f'own-{n}'] = {'name': name, 'books': [b for b in books() if b in chosen],
                       'sizes': [len(day) for day in days],
                       'off': sorted(set(off))}
    _save(d)
    return f'own-{n}'


def delete_own(plan_id: str) -> None:
    _section(_load(), 'own').pop(plan_id, None)
    reset_progress(plan_id)


def export_raw() -> dict[str, Any]:
    """The whole progress store (plans running, dates, days read, own plans)
    in its on-disk shape, for study-data backup. Treat as read-only."""
    return _load()


def replace_all(d: dict[str, Any]) -> bool:
    """Swap in a whole progress store (study-data restore). Returns whether
    it reached disk."""
    return _save(dict(d))
