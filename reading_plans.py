import json
import logging
import os
import datetime
from typing import Any, Callable, NotRequired, TypedDict

import paths


def N_(message: str) -> str:
    """No-op gettext marker for the plan names/descriptions in _PLANS;
    translated at display time via _() in window.py."""
    return message

# A reading is a whole chapter, (book, chapter), or a passage for a plan
# that reads part of one; a day's readings is a list of them; a plan stores
# 'days' as a list of days.
Chapter = tuple[str, int]
# (book, chapter, verse, end_chapter, end_verse); verse 0 is a whole chapter.
Passage = tuple[str, int, int, int, int]
Reading = Chapter | Passage
ReadingGroup = tuple[str, int, int]  # (book, start_ch, end_ch)


class Plan(TypedDict):
    id: str
    name: str
    description: str
    days: list[list[Reading]]
    # The harmony sections each day reads, for a plan built from them.
    sections: NotRequired[list[list[str]]]


class PlanSummary(TypedDict):
    id: str
    name: str
    description: str
    total_days: int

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

_ABBREV = {
    'Genesis': 'Gen', 'Exodus': 'Exod', 'Leviticus': 'Lev', 'Numbers': 'Num',
    'Deuteronomy': 'Deut', 'Joshua': 'Josh', 'Judges': 'Judg', 'Ruth': 'Ruth',
    '1 Samuel': '1 Sam', '2 Samuel': '2 Sam', '1 Kings': '1 Kgs', '2 Kings': '2 Kgs',
    '1 Chronicles': '1 Chr', '2 Chronicles': '2 Chr', 'Ezra': 'Ezra', 'Nehemiah': 'Neh',
    'Esther': 'Esth', 'Job': 'Job', 'Psalms': 'Ps', 'Proverbs': 'Prov',
    'Ecclesiastes': 'Eccl', 'Song of Solomon': 'Song', 'Isaiah': 'Isa',
    'Jeremiah': 'Jer', 'Lamentations': 'Lam', 'Ezekiel': 'Ezek', 'Daniel': 'Dan',
    'Hosea': 'Hos', 'Joel': 'Joel', 'Amos': 'Amos', 'Obadiah': 'Obad',
    'Jonah': 'Jonah', 'Micah': 'Mic', 'Nahum': 'Nah', 'Habakkuk': 'Hab',
    'Zephaniah': 'Zeph', 'Haggai': 'Hag', 'Zechariah': 'Zech', 'Malachi': 'Mal',
    'Matthew': 'Matt', 'Mark': 'Mark', 'Luke': 'Luke', 'John': 'John',
    'Acts': 'Acts', 'Romans': 'Rom', '1 Corinthians': '1 Cor', '2 Corinthians': '2 Cor',
    'Galatians': 'Gal', 'Ephesians': 'Eph', 'Philippians': 'Phil', 'Colossians': 'Col',
    '1 Thessalonians': '1 Thess', '2 Thessalonians': '2 Thess', '1 Timothy': '1 Tim',
    '2 Timothy': '2 Tim', 'Titus': 'Titus', 'Philemon': 'Phlm', 'Hebrews': 'Heb',
    'James': 'Jas', '1 Peter': '1 Pet', '2 Peter': '2 Pet', '1 John': '1 Jn',
    '2 John': '2 Jn', '3 John': '3 Jn', 'Jude': 'Jude', 'Revelation': 'Rev',
}


def _expand(books: list[tuple[str, int]]) -> list[Reading]:
    return [(b, c) for b, n in books for c in range(1, n + 1)]


def _spread(chapters: list[Reading], n_days: int) -> list[list[Reading]]:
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


_LIFE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'data', 'harmony', 'life_of_christ.json')


def _life_of_christ() -> tuple[list[list[Reading]], list[list[str]]]:
    """The Life of Christ plan's days, and each day's harmony sections, from
    the file tools/harmony/build_life_plan.py writes."""
    try:
        with open(_LIFE_FILE, encoding='utf-8') as f:
            days = json.load(f)['days']
    except (OSError, ValueError, KeyError) as e:
        _log.warning('Life of Christ plan unreadable: %s', e)
        return [], []
    return ([[(b, c, v, c2, v2) for b, c, v, c2, v2 in d['passages']]
             for d in days], [d['sections'] for d in days])


_LIFE_DAYS, _LIFE_SECTIONS = _life_of_christ()


_PLANS: list[Plan] = [
    {
        'id': 'bible_1_year',
        'name': N_('Bible in a Year'),
        'description': N_('Read the entire Bible cover to cover in 365 days.'),
        'days': _spread(_expand(_OT + _NT), 365),
    },
    {
        'id': 'blended_1_year',
        'name': N_('Bible in a Year — Blended'),
        'description': N_(
            'Four streams spread across 365 days — OT history, OT prophecy, NT, Psalms/Proverbs. Most days draw on two or three.'),
        'days': _make_blended(),
    },
    {
        'id': 'ot_1_year',
        'name': N_('Old Testament in a Year'),
        'description': N_('Read the Old Testament in 365 days.'),
        'days': _spread(_expand(_OT), 365),
    },
    {
        'id': 'nt_90_days',
        'name': N_('New Testament in 90 Days'),
        'description': N_('Read through the entire New Testament in three months.'),
        'days': _spread(_expand(_NT), 90),
    },
    {
        'id': 'life_of_christ_40_days',
        'name': N_('Life of Christ in 40 Days'),
        'description': N_(
            'The four Gospels in the order of the events, every account of '
            'each, after Robertson’s harmony.'),
        'days': _LIFE_DAYS,
        'sections': _LIFE_SECTIONS,
    },
    {
        'id': 'psalms_30_days',
        'name': N_('Psalms in 30 Days'),
        'description': N_('Five psalms per day for a month.'),
        'days': _spread(_expand([('Psalms', 150)]), 30),
    },
    {
        'id': 'proverbs_31_days',
        'name': N_('Proverbs in 31 Days'),
        'description': N_('One chapter of Proverbs each day of the month.'),
        'days': _spread(_expand([('Proverbs', 31)]), 31),
    },
]


def get_plans() -> list[PlanSummary]:
    return [{'id': p['id'], 'name': p['name'], 'description': p['description'],
             'total_days': len(p['days'])} for p in _PLANS]


def get_plan_days(plan_id: str) -> list[list[Reading]]:
    for p in _PLANS:
        if p['id'] == plan_id:
            return p['days']
    return []


def day_sections(plan_id: str, day_idx: int) -> list[str]:
    """The harmony sections a plan's day reads; [] for a plan of chapters."""
    for p in _PLANS:
        if p['id'] == plan_id:
            days = p.get('sections', [])
            return days[day_idx] if 0 <= day_idx < len(days) else []
    return []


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


def format_passages(readings: list[Reading]) -> str:
    """Compress [(book, ch), …] into e.g. 'Gen 1–3 · Matt 1'."""
    return ' · '.join(passage_text(p, _ABBREV.get(p[0], p[0]))
                      for p in passages(readings))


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


def get_active() -> tuple[str | None, str | None]:
    """Return (plan_id, start_date_str_or_None) for the currently selected plan."""
    d = _load()
    plan_id = d.get('plan_id')
    if not isinstance(plan_id, str) or not plan_id:
        return None, None
    starts = d.get('start_dates')
    start_date = starts.get(plan_id) if isinstance(starts, dict) else None
    if not isinstance(start_date, str):
        start_date = None
    return plan_id, start_date


def set_plan(plan_id: str) -> None:
    d = _load()
    d['plan_id'] = plan_id
    _save(d)


def set_start_date(plan_id: str, date_str: str) -> None:
    d = _load()
    d['plan_id'] = plan_id
    _section(d, 'start_dates')[plan_id] = date_str
    _save(d)


def clear_start_date(plan_id: str) -> None:
    d = _load()
    _section(d, 'start_dates').pop(plan_id, None)
    _save(d)


def reset_progress(plan_id: str) -> None:
    """Wipe a plan's start date and every completed day — a full reset back
    to the not-started state, so a later Start begins genuinely fresh."""
    d = _load()
    _section(d, 'start_dates').pop(plan_id, None)
    _section(d, 'completed').pop(plan_id, None)
    _save(d)


def progress(plan_id: str) -> tuple[str | None, list[int]]:
    """A plan's start date and completed days, for `restore_progress`."""
    d = _load()
    starts = d.get('start_dates')
    start_date = starts.get(plan_id) if isinstance(starts, dict) else None
    if not isinstance(start_date, str):
        start_date = None
    return start_date, _completed_days(d, plan_id)


def restore_progress(plan_id: str,
                     saved: tuple[str | None, list[int]]) -> None:
    """Put a plan back as `progress` found it."""
    start, completed = saved
    d = _load()
    if start is not None:
        _section(d, 'start_dates')[plan_id] = start
    _section(d, 'completed')[plan_id] = completed
    _save(d)


def get_completed(plan_id: str) -> set[int]:
    return set(_completed_days(_load(), plan_id))


def set_day_done(plan_id: str, day_idx: int, done: bool) -> None:
    d = _load()
    comp_map = _section(d, 'completed')
    comp = _completed_days(d, plan_id)
    comp_map[plan_id] = comp
    if done and day_idx not in comp:
        comp.append(day_idx)
    elif not done and day_idx in comp:
        comp.remove(day_idx)
    _save(d)


def mark_done_through(plan_id: str, last_idx: int) -> set[int]:
    """Mark days 0..last_idx (inclusive) read, preserving any later days
    already done. Returns the resulting completed set."""
    d = _load()
    comp = set(_completed_days(d, plan_id))
    comp.update(range(last_idx + 1))
    _section(d, 'completed')[plan_id] = sorted(comp)
    _save(d)
    return comp


def lapsed(plan_id: str, start_date_str: str, total: int) -> bool:
    """True when the calendar has run past the plan while days are unread —
    the one state in which beginning again means anything."""
    return (total > 0 and today_index(start_date_str) >= total
            and len(get_completed(plan_id)) < total)


def begin_again(plan_id: str, total: int) -> None:
    """Restart a lapsed plan from today, keeping every day already read.

    The new start date is set back by the first unread day, so today IS that
    day and the schedule runs on from it. Starting at day 1 instead would offer
    a reader who read 20 days their first day again, already ticked."""
    unread = set(range(total)) - get_completed(plan_id)
    first = min(unread) if unread else 0
    start = datetime.date.today() - datetime.timedelta(days=first)
    set_start_date(plan_id, start.isoformat())


def today_index(start_date_str: str) -> int:
    """0-based day index for today. Negative if plan hasn't started yet."""
    try:
        return (datetime.date.today() - datetime.date.fromisoformat(start_date_str)).days
    except (TypeError, ValueError):
        return 0


def plan_anchor(plan_id: str, start_date_str: str,
                total: int) -> tuple[int, bool]:
    """(day index to show today, whether the plan is finished).

    The one definition of "which day is it", shared by the Today page and the
    plan panel — they disagreed once and a reader saw "Plan complete" over
    "2 of 30 days read".

    A plan is finished when its days have been READ, not when the calendar
    has run past its length. A reader who starts a thirty-day plan, reads two
    days and comes back in September has not finished it; the schedule has
    simply lapsed, and the day to offer is the earliest one still unread —
    catch-up, which the house rule says is shame-free and silent.

    Inside the schedule nothing changes: the day is the day, read or not, so
    a reader who is keeping up sees the date's own reading.
    """
    if total <= 0:
        return 0, False
    done = get_completed(plan_id)
    finished = len(done) >= total
    idx = today_index(start_date_str)
    if idx >= total and not finished:
        return min(set(range(total)) - done), False
    return max(0, min(idx, total - 1)), finished


def export_raw() -> dict[str, Any]:
    """The whole progress store (active plan, start dates, completed days)
    in its on-disk shape, for study-data backup. Treat as read-only."""
    return _load()


def replace_all(d: dict[str, Any]) -> bool:
    """Swap in a whole progress store (study-data restore). Returns whether
    it reached disk."""
    return _save(dict(d))
