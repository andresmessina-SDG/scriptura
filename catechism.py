"""The Baptist Catechism, one question a week, for the Today page.

`data/catechism/baptist-1695.json` is the fifth edition (London, 1695) as
tools/build_catechism.py sets it from EEBO-TCP A29458 (CC0): the 1695 words
in modern type, with the proofs printed beside each answer.

A household learns one question a week. The week turns on the Lord's Day,
and the first week is the one in which the reader chose the Baptist
tradition (the `catechism_start` setting), so the catechism starts at its
first question rather than wherever the calendar happens to stand.
"""
import datetime
import functools
import json
import os

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'catechism', 'baptist-1695.json')

#: The Second London Confession on the Lord's Day, chapter 22 paragraph 7,
#: word for word as the CrossWire BaptistConfession1689 module (1.0.2,
#: public domain) gives it, with the proofs it prints.
LORDS_DAY_TEXT = (
    'As it is the law of nature, that in general a proportion of time, by '
    'God\u2019s appointment, be set apart for the worship of God, so by his '
    'Word, in a positive moral, and perpetual commandment, binding all men, '
    'in all ages, he has particularly appointed one day in seven for a '
    'sabbath to be kept holy unto him, which from the beginning of the world '
    'to the resurrection of Christ was the last day of the week, and from '
    'the resurrection of Christ was changed into the first day of the week, '
    'which is called the Lord\u2019s Day: and is to be continued to the end '
    'of the world as the Christian Sabbath, the observation of the last day '
    'of the week being abolished.')
LORDS_DAY_PROOFS: list[dict] = [
    {'book': 'Exodus', 'chapter': 20, 'verses': '8', 'verse': 8},
    {'book': '1 Corinthians', 'chapter': 16, 'verses': '1\u20132', 'verse': 1},
    {'book': 'Acts', 'chapter': 20, 'verses': '7', 'verse': 7},
    {'book': 'Revelation', 'chapter': 1, 'verses': '10', 'verse': 10},
]

#: Psalm 118:24 (KJV), under the Lord's Day's title.
LORDS_DAY_VERSE = ('This is the day which the LORD hath made; '
                   'we will rejoice and be glad in it.')

#: "A Psalm or Song for the sabbath day."
SABBATH_PSALM = ('Psalms', 92)


@functools.cache
def questions() -> list[dict]:
    with open(_PATH, encoding='utf-8') as fh:
        data: dict = json.load(fh)
    qs: list[dict] = data['questions']
    return qs


def lords_day_of(day: datetime.date) -> datetime.date:
    """The Lord's Day that opens `day`'s week: `day` itself on a Sunday."""
    return day - datetime.timedelta(days=(day.weekday() + 1) % 7)


def question_for(day: datetime.date, start: str | None) -> dict:
    """The week's question. `start` is the ISO date the tradition was
    chosen; a missing or unreadable one counts from this week."""
    try:
        began = datetime.date.fromisoformat(start) if start else day
    except (TypeError, ValueError):
        began = day
    weeks = (lords_day_of(day) - lords_day_of(began)).days // 7
    qs = questions()
    return qs[max(weeks, 0) % len(qs)]
