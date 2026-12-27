"""Morning and Evening Prayer as the Book of Common Prayer keeps them, for
the Today page's Anglican office.

`data/lectionary/bcp1871.json` is built by tools/build_lectionary.py: the
1662 Psalter's thirty days, and the Table of Lessons of 1871, which English
Prayer Books printed from 1872 to 1922, checked cell by cell against a 1910
printing.

Which lessons a day reads follows the table's own rules. The Calendar gives
two lessons for each office of each day. A Sunday has its own first lessons
(and on a few Sundays its own second lessons too); the moveable holy days
have their own; a fixed holy day's lessons are already in the Calendar. "If
any of the Holy-days for which Proper Lessons are appointed fall upon a
Sunday which is the first Sunday in Advent, Easter-Day, Whit-Sunday, or
Trinity-Sunday, the Lessons appointed for such Sunday shall be read, but if
it fall upon any other Sunday ... either ... at the discretion of the
minister": here the holy day's.

The psalms go by the day of the month: "in such months as have One and
thirty days, the same Psalms shall be read the last day of the said month,
which were read the day before". Proper Psalms replace them on six days.
"""
import datetime
import functools
import json
import os
import re

import church_year

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'lectionary', 'bcp1871.json')
_MISSAL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       'data', 'lectionary', 'missal1962.json')
_ORTHODOX = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         'data', 'lectionary', 'orthodox.json')

#: The Sundays whose lessons stand even against a holy day.
_SUNDAYS_FIRST = {'advent1', 'easter', 'whitsun', 'trinity'}


@functools.cache
def _data() -> dict:
    with open(_PATH, encoding='utf-8') as fh:
        data: dict = json.load(fh)
    return data


def _sunday_key(day: datetime.date) -> str | None:
    """The Sunday's own key ("trinity5") when `day` is a Sunday, even when
    a fixed holy day takes the day's name."""
    if day.weekday() != 6:
        return None
    return church_year.sunday_designation(day, 'anglican')[0].partition(':')[2]


def lessons(day: datetime.date, evening: bool) -> list[dict]:
    """The first and second lessons of `day`'s office."""
    data = _data()
    office = slice(2, 4) if evening else slice(0, 2)
    offset = (day - church_year.easter_gregorian(day.year)).days
    moveable = data['moveable'].get(str(offset))
    if moveable:
        return list(moveable[office])
    calendar = data['days'][f'{day.month:02d}-{day.day:02d}'][office]
    sunday = _sunday_key(day)
    proper = data['sundays'].get(sunday) if sunday else None
    if proper is None:
        return list(calendar)
    holy = church_year.day_designation(day, 'anglican')
    if (holy and ':feast:' in holy[0] and sunday not in _SUNDAYS_FIRST):
        return list(calendar)
    return [p if p is not None else c
            for p, c in zip(proper[office], calendar)]


def psalms(day: datetime.date, evening: bool) -> tuple[list[dict], bool]:
    """The psalms of `day`'s office, and whether they are Proper Psalms."""
    data = _data()
    holy = church_year.day_designation(day, 'anglican')
    key = holy[0].partition(':')[2] if holy else ''
    proper = data['proper_psalms'].get(key)
    if proper:
        return list(proper[int(evening)]), True
    return list(data['psalter'][min(day.day, 30) - 1][int(evening)]), False


def psalter() -> list[list[list[dict]]]:
    """The Prayer Book's thirty days of psalms, each [morning, evening]."""
    return list(_data()['psalter'])


def psalter_day(day: datetime.date) -> int:
    """The Psalter's day for `day`: the 31st reads the 30th's psalms."""
    return min(day.day, 30)


# ── The Roman Mass (the Missal under the rubrics of 1960) ────────────────────

@functools.cache
def _missal() -> dict:
    with open(_MISSAL, encoding='utf-8') as fh:
        data: dict = json.load(fh)
    return data


#: Feasts that take a Sunday of the second class; a Sunday of the first
#: class (Advent, Lent, Passiontide, Easter, Low Sunday, Pentecost) keeps
#: its own. The rest give way to every Sunday.
_BEATS_SUNDAY = {'01-01', '01-06', '02-02', '03-19', '03-25', '06-24',
                 '06-29', '08-06', '08-15', '09-29', '11-01', '12-25'}


def _week(day: datetime.date, easter: datetime.date) -> str:
    """The Missal's name for the week `day` is in, as Divinum Officium's
    getweek reckons it: "Adv2", "Epi3", "Quadp1", "Quad4", "Pasc2",
    "Pent07", and "PentEpi4" for the Sundays after the 23rd after
    Pentecost that read the Masses the year's short Epiphany season
    left out."""
    advent1 = church_year.advent_sunday(day.year)
    one = datetime.timedelta
    if day >= advent1:
        if day.month == 12 and day.day >= 25:
            return f'Nat{day.day}'
        return f'Adv{(day - advent1).days // 7 + 1}'
    jan6 = datetime.date(day.year, 1, 6)
    ordtime = jan6 + one(days=7 - (jan6.weekday() + 1) % 7)
    if day < ordtime:
        return f'Nat{day.day:02d}'
    if day < easter - one(days=63):
        return f'Epi{(day - ordtime).days // 7 + 1}'
    d = (day - easter).days
    if d < -49:
        return 'Quadp1' if d < -56 else 'Quadp2'
    if d < -42:
        return 'Quadp3'
    if d < 0:
        return f'Quad{(d + 42) // 7 + 1}'
    if d < 56:
        return f'Pasc{d // 7}'
    n = (d - 49) // 7
    if n < 23:
        return f'Pent{n:02d}'
    wdist = ((advent1 - day).days + 6) // 7
    if wdist < 2:
        return 'Pent24'
    if n == 23:
        return 'Pent23'
    return f'PentEpi{8 - wdist}'


def mass(day: datetime.date) -> dict | None:
    """The Epistle and Gospel of `day`'s Mass: {'epistle', 'gospel'}.

    The proper Masses are kept (the Sundays, Lent and Passiontide, the
    octaves and Ember days, the principal feasts); any other weekday reads
    the Mass of the Sunday before it, as the rubrics have it for a feria.
    Good Friday and Holy Saturday have no Mass, and give None."""
    data = _missal()
    sancti: dict[str, dict] = data['sancti']
    tempora: dict[str, dict] = data['tempora']
    easter = church_year.easter_gregorian(day.year)
    d = (day - easter).days
    if d in (-2, -1):
        return None
    sunday = (day.weekday() + 1) % 7 == 0
    md = f'{day.month:02d}-{day.day:02d}'
    week = _week(day, easter)
    firsts = week.startswith(('Adv', 'Quad', 'Pasc0', 'Pasc1', 'Pasc7')) \
        and not week.startswith('Quadp')
    feast = sancti.get(md)
    # Within the two octaves and Holy Week, and on Ash Wednesday, the
    # season's Mass stands before any feast.
    # Corpus Christi (60) and the Sacred Heart (68) are feasts of the Lord
    # that a fixed feast does not displace.
    held = -7 <= d < 8 or 49 <= d < 56 or d in (-46, 60, 68)
    if feast and not held:
        if not sunday or (md in _BEATS_SUNDAY and not firsts) \
                or md == '12-08':          # the Immaculate Conception, in Advent too
            return feast
    wd = (day.weekday() + 1) % 7
    # The September Ember days: the Wednesday, Friday and Saturday after the
    # third Sunday of September.
    if day.month == 9 and wd in (3, 5, 6) and (day.day - wd - 1) // 7 == 2:
        return tempora[f'093-{wd}']
    if week.startswith('Nat'):
        if sunday:
            week = 'Nat1' if day.month == 12 else 'Nat2'
        elif day.month == 1:
            # Jan. 7-12: the Epiphany's Mass before the Sunday; the days
            # from the Circumcision to the Epiphany keep Christmas.
            return sancti['01-06' if day.day > 6 else '12-25']
        elif day.day <= 28:
            return sancti.get(md) or sancti['12-25']
        else:
            return tempora[week]
    keys = [f'{week}-{wd}', f'{week}-0']
    if keys[0] == 'Quad5-5':
        keys.insert(0, 'Quad5-5Feria')      # 1960: the feria, not the feast
    for key in keys:
        if key in tempora:
            return tempora[key]
    return None


@functools.lru_cache(maxsize=1)
def _orthodox() -> dict:
    with open(_ORTHODOX, encoding='utf-8') as fh:
        data: dict = json.load(fh)
    return data


_LESSON_HEAD = re.compile(r'^((?:[123] )?[A-Za-z]+) (\d+)(?:[:](\d+))?')


def _liturgy_lesson(text: str) -> dict:
    """'Hebrews 11:33\u201312:2' as a lesson. A one-chapter book (Jude) has no
    chapter in its reference, so its first number is a verse."""
    m = _LESSON_HEAD.match(text)
    assert m, text
    book, first, verse = m.groups()
    ref = text[len(book) + 1:]
    if verse is None:
        return {'book': book, 'chapter': 1, 'verse': int(first), 'ref': ref}
    return {'book': book, 'chapter': int(first), 'verse': int(verse),
            'ref': ref}


def liturgy(day: datetime.date, old_calendar: bool) -> dict | None:
    """The Epistles and Gospels the Divine Liturgy reads on `day`, from the
    table tools/build_orthodox.py makes from Orthocal: {'epistles': [...],
    'gospels': [...]}, the day's own reading first and a saint's or feast's
    after it. None where the table has none: a day with no Liturgy, or a
    year it does not cover. `old_calendar` reads the Slavic practice with the
    date on the Julian calendar, otherwise the Greek on the civil one."""
    table = _orthodox()['old' if old_calendar else 'new']
    found = table.get(day.isoformat())
    if not found:
        return None
    out: dict = {'epistles': [], 'gospels': []}
    for item in found:
        out['epistles' if item[0] == 'E' else 'gospels'].append(
            _liturgy_lesson(item[1:]))
    return out if out['gospels'] else None
