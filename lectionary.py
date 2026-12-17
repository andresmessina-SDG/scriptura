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

import church_year

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'lectionary', 'bcp1871.json')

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


def psalter_day(day: datetime.date) -> int:
    """The Psalter's day for `day`: the 31st reads the 30th's psalms."""
    return min(day.day, 30)
