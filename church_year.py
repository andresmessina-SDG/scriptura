"""The church year — liturgical day designations for the Today page.

Four calendars, chosen by the `church_calendar` setting (default None —
the app stays ecumenical by staying silent until asked):

- ``anglican``  — the historic BCP (1662/1928) calendar: Advent → Christmas
  → Epiphany → Pre-Lent (Septuagesima) → Lent → Easter → Whitsun →
  Trinitytide, with the classic red-letter feasts.
- ``roman``     — the traditional Roman calendar (the public-domain missal
  translations key to this shape): Sundays after Pentecost, Passion
  Sunday, Corpus Christi, and the principal feasts.
- ``orthodox``  — the Byzantine year on the New (Revised Julian) calendar:
  the Triodion and Pentecostarion cycles around Pascha (which stays on
  the *Julian* reckoning even for New-Calendar churches) and the Great
  Feasts on their fixed dates. Kept by Constantinople, Greece, Romania,
  Bulgaria, Antioch and the OCA.
- ``orthodox_old`` — the same year on the Old (Julian) calendar, which is
  what the Russian, Serbian, Georgian and Jerusalem Churches keep, along
  with Athos: Nativity on 7 January, Theophany on 19 January, Dormition on
  28 August. Between them these are most of the world's Orthodox
  Christians, and until this existed the app could not name their year.

  Only the *fixed* feasts move. Pascha is reckoned on the Julian computus
  by both calendars, so the whole movable cycle that hangs off it — the
  Triodion, Holy Week, the Pentecostarion, the Sundays after Pentecost —
  is already shared, and the two differ on nothing else. The designation
  key stays ``orthodox:`` under either, because the feast is the same
  feast; the calendar decides only which civil day it lands on.

Deliberately principal-only: seasons, Sundays, and the major feasts — no
full sanctorale, and no precedence/transfer rules (a fixed feast simply
names its civil day; the week designation serves every other day, as the
BCP's weekly collect does). Pure computation over curated tables; the
golden-date tests in tests/test_church_year.py are the guard.

Display strings are translated where they are produced, never at the point of
use: the first half of every pair this module returns is a stable key, read by
the collects pack and by the tests, and it must stay English whatever the UI
language is. Data tables are marked with ``N_()`` and translated at the lookup.

The numbered Sundays are composed from a template and an ordinal word rather
than spelled out one by one, which keeps the catalog to a few dozen entries
instead of a couple of hundred. Translators can reorder the two freely; a
language needing the ordinal to agree with each season's noun can vary the
template, since there is one per season.
"""

import datetime

from i18n import _, C_, N_

Designation = tuple[str, str]   # (stable key for the collects pack, display)

TRADITIONS = ('anglican', 'roman', 'orthodox', 'orthodox_old')

#: Days by which the Gregorian civil calendar runs ahead of the Julian.
#: Holds from 1 March 1900 to 28 February 2100, which is the range the
#: paschalion below is already documented for; both uses share the bound.
_JULIAN_OFFSET = datetime.timedelta(days=13)


# ── Computus ─────────────────────────────────────────────────────────────────

def easter_gregorian(year: int) -> datetime.date:
    """Western Easter (Anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    n, p = divmod(h + l - 7 * m + 114, 31)
    return datetime.date(year, n, p + 1)


def pascha_gregorian(year: int) -> datetime.date:
    """Orthodox Pascha (Julian computus, Meeus) as a Gregorian civil date.
    The +13-day Julian→Gregorian offset holds for 1900–2099."""
    a = year % 4
    b = year % 7
    c = year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    julian = datetime.date(year, month, day + 1)
    return julian + _JULIAN_OFFSET


def advent_sunday(year: int) -> datetime.date:
    """Advent 1 — the Sunday on or after 27 November."""
    d = datetime.date(year, 11, 27)
    return d + datetime.timedelta(days=(6 - d.weekday()) % 7)


# ── Ordinal words ────────────────────────────────────────────────────────────

#: Spelled out rather than composed from tens and units. Building "Twenty-
#: fourth" out of "Twenty" and "fourth" works in English and in very little
#: else.
#:
#: The table must cover every value _ordinal() is ever asked for, and the
#: longest series is not the one it looks like: the Sundays after Trinity stop
#: at twenty-six, but the Orthodox count after Pentecost runs on through the
#: winter until the Triodion opens, and reaches THIRTY-SEVEN. A sweep of
#: 1900–2099 asserts the range in tests/test_church_year.py; forty leaves
#: room. Past the table _ordinal falls back to the bare numeral, which reads
#: "The 37 Sunday after Pentecost" — correct in no language at all.
_ORDINALS = [
    '',
    N_('First'), N_('Second'), N_('Third'), N_('Fourth'), N_('Fifth'),
    N_('Sixth'), N_('Seventh'), N_('Eighth'), N_('Ninth'), N_('Tenth'),
    N_('Eleventh'), N_('Twelfth'), N_('Thirteenth'), N_('Fourteenth'),
    N_('Fifteenth'), N_('Sixteenth'), N_('Seventeenth'), N_('Eighteenth'),
    N_('Nineteenth'), N_('Twentieth'), N_('Twenty-first'), N_('Twenty-second'),
    N_('Twenty-third'), N_('Twenty-fourth'), N_('Twenty-fifth'),
    N_('Twenty-sixth'), N_('Twenty-seventh'), N_('Twenty-eighth'),
    N_('Twenty-ninth'), N_('Thirtieth'), N_('Thirty-first'),
    N_('Thirty-second'), N_('Thirty-third'), N_('Thirty-fourth'),
    N_('Thirty-fifth'), N_('Thirty-sixth'), N_('Thirty-seventh'),
    N_('Thirty-eighth'), N_('Thirty-ninth'), N_('Fortieth'),
]


def _ordinal(n: int, church: bool = False) -> str:
    """The ordinal word for `n`, translated; the bare numeral past the table.

    `church` is for a tradition that counts in numerals rather than words.
    Russian church usage writes «Неделя 13-я по Пятидесятнице» — the numeral
    with a feminine ending, agreeing with «Неделя» — where the same Sunday
    in the Western calendar is «Тринадцатое воскресенье». One contexted
    template rather than forty contexted ordinals: the shape is `{n}` plus
    whatever the language appends, so a catalogue writes it once.

    A language that has not written one keeps the word it already had.
    pgettext answers with the msgid when it finds nothing, and returning
    that would drop a Spanish reader from «Decimotercer» to "{n}" because
    of a change made for Russian.

    The context and the msgid are spelt out here rather than passed in:
    xgettext reads literals, and a `C_(ctx, msg)` on two variables extracts
    as nothing at all — the catalogue would hold a string the build could
    no longer find.
    """
    if not 0 < n < len(_ORDINALS):
        return str(n)
    if church:
        numeral = C_('Orthodox reckoning', '{n}')
        if numeral != '{n}':
            return numeral.format(n=n)
    return _(_ORDINALS[n])


# ── Principal fixed feasts (month, day) → (key suffix, display) ──────────────

_ANGLICAN_FEASTS = {
    (1, 1):   N_('The Circumcision of Christ'),
    (1, 6):   N_('The Epiphany'),
    (1, 25):  N_('The Conversion of St Paul'),
    (2, 2):   N_('The Presentation of Christ in the Temple'),
    (2, 24):  N_('St Matthias the Apostle'),
    (3, 25):  N_('The Annunciation'),
    (4, 25):  N_('St Mark the Evangelist'),
    (5, 1):   N_('St Philip and St James, Apostles'),
    (6, 11):  N_('St Barnabas the Apostle'),
    (6, 24):  N_('The Nativity of St John the Baptist'),
    (6, 29):  N_('St Peter the Apostle'),
    (7, 25):  N_('St James the Apostle'),
    (8, 24):  N_('St Bartholomew the Apostle'),
    (9, 21):  N_('St Matthew the Apostle'),
    (9, 29):  N_('St Michael and All Angels'),
    (10, 18): N_('St Luke the Evangelist'),
    (10, 28): N_('St Simon and St Jude, Apostles'),
    (11, 1):  N_("All Saints' Day"),
    (11, 30): N_('St Andrew the Apostle'),
    (12, 21): N_('St Thomas the Apostle'),
    (12, 25): N_('Christmas Day'),
    (12, 26): N_('St Stephen the Martyr'),
    (12, 27): N_('St John the Evangelist'),
    (12, 28): N_('The Holy Innocents'),
}

_ROMAN_FEASTS = {
    (1, 1):   N_('The Circumcision of Our Lord'),
    (1, 6):   N_('The Epiphany of Our Lord'),
    (2, 2):   N_('The Purification of the Blessed Virgin Mary'),
    (3, 19):  N_('St Joseph, Spouse of the Blessed Virgin Mary'),
    (3, 25):  N_('The Annunciation'),
    (6, 24):  N_('The Nativity of St John the Baptist'),
    (6, 29):  N_('Ss Peter and Paul, Apostles'),
    (7, 25):  N_('St James the Apostle'),
    (8, 6):   N_('The Transfiguration of Our Lord'),
    (8, 15):  N_('The Assumption of the Blessed Virgin Mary'),
    (9, 29):  N_('St Michael the Archangel'),
    (11, 1):  N_('All Saints'),
    (11, 2):  N_('All Souls'),
    (12, 8):  N_('The Immaculate Conception'),
    (12, 25): N_('The Nativity of Our Lord'),
    (12, 26): N_('St Stephen the Protomartyr'),
}

_ORTHODOX_FEASTS = {
    (9, 8):   N_('The Nativity of the Theotokos'),
    (9, 14):  N_('The Exaltation of the Holy Cross'),
    (11, 21): N_('The Entry of the Theotokos into the Temple'),
    (12, 25): N_('The Nativity of Christ'),
    (1, 1):   N_('The Circumcision of Christ'),
    (1, 6):   N_('Theophany'),
    (2, 2):   N_('The Meeting of the Lord'),
    (3, 25):  N_('The Annunciation'),
    (6, 24):  N_('The Nativity of the Forerunner'),
    (6, 29):  N_('Ss Peter and Paul, Apostles'),
    (8, 6):   N_('The Transfiguration'),
    (8, 15):  N_('The Dormition of the Theotokos'),
    (8, 29):  N_('The Beheading of the Forerunner'),
}

_FEASTS = {'anglican': _ANGLICAN_FEASTS, 'roman': _ROMAN_FEASTS,
           'orthodox': _ORTHODOX_FEASTS}


# ── Movable holy days (exact weekdays, not Sundays) ──────────────────────────

def _western_movables(easter: datetime.date,
                      roman: bool) -> dict[datetime.date, Designation]:
    days = {
        easter - datetime.timedelta(days=46): ('ash_wednesday', N_('Ash Wednesday')),
        easter - datetime.timedelta(days=3):  ('maundy_thursday', N_('Maundy Thursday')),
        easter - datetime.timedelta(days=2):  ('good_friday', N_('Good Friday')),
        easter - datetime.timedelta(days=1):  ('easter_even', N_('Easter Even')),
        easter + datetime.timedelta(days=39): ('ascension', N_('Ascension Day')),
    }
    if roman:
        days[easter + datetime.timedelta(days=60)] = (
            'corpus_christi', N_('Corpus Christi'))
    return days


def _orthodox_movables(pascha: datetime.date) -> dict[datetime.date, Designation]:
    return {
        pascha - datetime.timedelta(days=48): ('clean_monday', N_('Clean Monday')),
        pascha - datetime.timedelta(days=8):  ('lazarus_saturday', N_('Lazarus Saturday')),
        pascha - datetime.timedelta(days=2):  ('great_friday', N_('Great and Holy Friday')),
        pascha - datetime.timedelta(days=1):  ('great_saturday', N_('Great and Holy Saturday')),
        pascha + datetime.timedelta(days=39): ('ascension', N_('The Ascension')),
    }


# ── Sunday designations ──────────────────────────────────────────────────────

def _western_sunday(s: datetime.date, roman: bool) -> Designation:
    year = s.year
    easter = easter_gregorian(year)
    advent1 = advent_sunday(year)
    if s >= advent1:
        if s >= datetime.date(year, 12, 26):
            return 'christmas1', _('The Sunday after Christmas Day')
        if s == datetime.date(year, 12, 25):
            # Christmas on a Sunday: its week is Christmastide, not Advent.
            return 'christmastide', _('Christmastide')
        n = (s - advent1).days // 7 + 1
        return (f'advent{n}',
                _('The {ordinal} Sunday in Advent')
                .format(ordinal=_ordinal(n)))
    if s <= datetime.date(year, 1, 5):
        return 'christmas2', _('The Second Sunday after Christmas')
    septuagesima = easter - datetime.timedelta(days=63)
    if s < septuagesima:
        jan6 = datetime.date(year, 1, 6)
        first = jan6 + datetime.timedelta(days=((6 - jan6.weekday()) % 7 or 7))
        n = (s - first).days // 7 + 1
        if n < 1:
            # Epiphany itself fell on this Sunday; its feast serves the week.
            return 'epiphany_week', _('The Epiphany')
        n = min(n, 6)
        return (f'epiphany{n}',
                _('The {ordinal} Sunday after the Epiphany')
                .format(ordinal=_ordinal(n)))
    pre_lent = {
        septuagesima: ('septuagesima', _('Septuagesima')),
        easter - datetime.timedelta(days=56): ('sexagesima', _('Sexagesima')),
        easter - datetime.timedelta(days=49): ('quinquagesima', _('Quinquagesima')),
    }
    if s in pre_lent:
        return pre_lent[s]
    if s < easter:
        n = (s - (easter - datetime.timedelta(days=42))).days // 7 + 1
        if n == 6:
            return 'palm_sunday', _('Palm Sunday')
        if n == 5 and roman:
            return 'passion_sunday', _('Passion Sunday')
        return (f'lent{n}',
                _('The {ordinal} Sunday in Lent')
                .format(ordinal=_ordinal(n)))
    n = (s - easter).days // 7
    if n == 0:
        return 'easter', _('Easter Day')
    if n <= 5:
        if n == 1 and roman:
            return 'low_sunday', _('Low Sunday')
        return (f'easter{n}',
                _('The {ordinal} Sunday after Easter')
                .format(ordinal=_ordinal(n)))
    if n == 6:
        return 'ascension1', _('The Sunday after Ascension Day')
    if n == 7:
        return ('pentecost', _('Pentecost')) if roman else ('whitsun', _('Whitsunday'))
    if n == 8:
        return 'trinity', _('Trinity Sunday')
    last = s + datetime.timedelta(days=7) >= advent1
    if roman:
        if last:
            return 'pentecost_last', _('The Last Sunday after Pentecost')
        return (f'pentecost{n - 7}',
                _('The {ordinal} Sunday after Pentecost')
                .format(ordinal=_ordinal(n - 7)))
    if last:
        return 'next_before_advent', _('The Sunday next before Advent')
    return (f'trinity{n - 8}',
            _('The {ordinal} Sunday after Trinity')
            .format(ordinal=_ordinal(n - 8)))


_LENT_SUNDAYS = [N_('Sunday of Orthodoxy'),
                 N_('Sunday of St Gregory Palamas'),
                 N_('Sunday of the Holy Cross'),
                 N_('Sunday of St John Climacus'),
                 N_('Sunday of St Mary of Egypt')]

_PASCHAL_SUNDAYS = [N_('Thomas Sunday'),
                    N_('Sunday of the Myrrh-bearing Women'),
                    N_('Sunday of the Paralytic'),
                    N_('Sunday of the Samaritan Woman'),
                    N_('Sunday of the Blind Man')]


#: The Sundays about Nativity and Theophany, named by their date in the fixed
#: calendar: (month, first day, last day) -> (key, name). A feast that falls
#: on the Sunday itself (25 December, 1 and 6 January) keeps its week.
_ORTHODOX_AROUND = {
    (12, 11, 17): ('forefathers', N_('Sunday of the Forefathers')),
    (12, 18, 24): ('before_nativity', N_('Sunday before the Nativity')),
    (12, 25, 31): ('after_nativity', N_('Sunday after the Nativity')),
    (1, 1, 5): ('before_theophany', N_('Sunday before Theophany')),
    (1, 6, 13): ('after_theophany', N_('Sunday after Theophany'))}


def _orthodox_sunday(s: datetime.date, julian_fixed: bool = False) -> Designation:
    pascha = pascha_gregorian(s.year)
    triodion = pascha - datetime.timedelta(days=70)
    if s < triodion:
        # Winter Sundays continue last year's after-Pentecost count.
        pascha = pascha_gregorian(s.year - 1)
    pre = {
        pascha - datetime.timedelta(days=70):
            ('publican_pharisee', _('Sunday of the Publican and the Pharisee')),
        pascha - datetime.timedelta(days=63):
            ('prodigal_son', _('Sunday of the Prodigal Son')),
        pascha - datetime.timedelta(days=56):
            ('meatfare', _('Sunday of the Last Judgment (Meatfare)')),
        pascha - datetime.timedelta(days=49):
            ('cheesefare', _('Sunday of Forgiveness (Cheesefare)')),
    }
    if s in pre:
        return pre[s]
    fixed = s - _JULIAN_OFFSET if julian_fixed else s
    for (month, first, last), (key, name) in _ORTHODOX_AROUND.items():
        if fixed.month == month and first <= fixed.day <= last:
            return key, _(name)
    if s < pascha:
        n = (s - (pascha - datetime.timedelta(days=42))).days // 7 + 1
        if n == 6:
            return 'palm_sunday', _('Palm Sunday')
        return f'great_lent{n}', _(_LENT_SUNDAYS[n - 1])
    n = (s - pascha).days // 7
    if n == 0:
        return 'pascha', _('Pascha')
    if n <= 5:
        return f'pascha{n}', _(_PASCHAL_SUNDAYS[n - 1])
    if n == 6:
        return 'nicaea_fathers', _('Sunday of the Fathers of the First Council')
    if n == 7:
        return 'pentecost', _('Pentecost')
    if n == 8:
        return 'all_saints', _('The Sunday of All Saints')
    # The Orthodox line is its own register, not a translation of the Western
    # one. The church counts «Неделя 13-я по Пятидесятнице»: `неделя` is the
    # church word for Sunday (a week is `седмица`) and it is `по`, not
    # `после`. Under one msgid the Russian reader was given the civil form,
    # «Тринадцатое воскресенье после Пятидесятницы», which no Orthodox
    # calendar prints. The Western traditions keep the civil wording, which
    # is right for them, so the split is a context and not a rewording.
    # Its own msgid rather than a context on the Western one. A context has
    # to buy a different translation in every catalogue that carries it —
    # the suite checks that — and Spanish is not recorded as having a church
    # register distinct from its civil one; a separate string lets it read
    # as it always did while Russian says what the church says. The article
    # goes with it: the OCA's own service texts head these "13th Sunday
    # after Pentecost", never "The Thirteenth".
    return (f'pentecost{n - 7}',
            _('{ordinal} Sunday after Pentecost')
                .format(ordinal=_ordinal(n - 7, church=True)))


# ── Public API ───────────────────────────────────────────────────────────────

def day_designation(date: datetime.date, tradition: str) -> Designation | None:
    """The liturgical designation for a civil date under `tradition`.

    Precedence (deliberately simple — no transfer rules): a movable holy
    day names its exact date; a principal fixed feast names its civil day;
    every other day carries its week's Sunday designation, the way the
    Sunday collect serves the week. Returns None for unknown traditions.

    `orthodox_old` is the same Byzantine year read on the Julian calendar.
    It answers with `orthodox:` keys, because a Russian and a Greek keep the
    same Nativity — they keep it thirteen days apart. Only the fixed-feast
    lookup moves: the civil date is converted to its Julian equivalent
    first, so 7 January asks the table for 25 December and is told the
    Nativity. The movable cycle is untouched, being Julian-reckoned in both.
    """
    if tradition not in TRADITIONS:
        return None
    julian_fixed = tradition == 'orthodox_old'
    if julian_fixed:
        tradition = 'orthodox'
    if tradition == 'orthodox':
        movables = _orthodox_movables(pascha_gregorian(date.year))
    else:
        movables = _western_movables(easter_gregorian(date.year),
                                     tradition == 'roman')
    if date in movables:
        key, name = movables[date]
        return f'{tradition}:{key}', _(name)
    fixed = date - _JULIAN_OFFSET if julian_fixed else date
    feast = _FEASTS[tradition].get((fixed.month, fixed.day))
    if feast:
        return f'{tradition}:feast:{fixed.month}-{fixed.day}', _(feast)
    sunday = date - datetime.timedelta(days=(date.weekday() + 1) % 7)
    if tradition == 'orthodox':
        key, name = _orthodox_sunday(sunday, julian_fixed)
    else:
        key, name = _western_sunday(sunday, tradition == 'roman')
    return f'{tradition}:{key}', name


_ORTHODOX_COUNT_KEYS = {key for key, _name in _ORTHODOX_AROUND.values()}


def collect_key(date: datetime.date, tradition: str) -> str | None:
    """The key the collects pack answers to for `date`. The Orthodox Sundays
    about Nativity and Theophany are named for their feasts, but the
    troparion they sing follows the count of Sundays after Pentecost, so
    their collect key is that count."""
    found = day_designation(date, tradition)
    if found is None:
        return None
    if found[0].partition(':')[2] in _ORTHODOX_COUNT_KEYS:
        sunday = date - datetime.timedelta(days=(date.weekday() + 1) % 7)
        pascha = pascha_gregorian(sunday.year)
        if sunday < pascha - datetime.timedelta(days=70):
            pascha = pascha_gregorian(sunday.year - 1)
        n = (sunday - (pascha + datetime.timedelta(days=49))).days // 7
        return f'orthodox:pentecost{n}'
    return found[0]


def sunday_designation(date: datetime.date, tradition: str) -> Designation:
    """The designation of the Sunday that opens `date`'s week, whatever
    holy day `date` itself may be: the BCP lessons are kept by the Sunday
    even when a saint's day falls on it. Western traditions only."""
    sunday = date - datetime.timedelta(days=(date.weekday() + 1) % 7)
    key, name = _western_sunday(sunday, tradition == 'roman')
    return f'{tradition}:{key}', name


#: {tradition: {key: name}} — built once per tradition, on demand.
_NAMES: dict[str, dict[str, str]] = {}


def name_for(key: str) -> str | None:
    """The display name for a designation key ("anglican:sexagesima"), or
    None when no tradition here answers to it.

    A stored key has no date attached to it — a sermon carries which Sunday
    it was written for, not when — so the name is found by walking a year of
    that tradition's own calendar and reading the keys off it. The names do
    not vary by year (the ordinal is in the key), so one year answers for
    all, and the walk is ~15ms, done once per tradition per run.
    """
    tradition = key.partition(':')[0]
    if tradition not in TRADITIONS:
        return None
    names = _NAMES.get(tradition)
    if names is None:
        names = {}
        # From a January so the walk covers a whole Gregorian year, which is
        # what the fixed feasts are keyed by; 400 days so the movable cycle
        # is crossed wherever Easter falls.
        day = datetime.date(datetime.date.today().year, 1, 1)
        for offset in range(400):
            found = day_designation(day + datetime.timedelta(days=offset),
                                    tradition)
            if found:
                names.setdefault(found[0], found[1])
        if tradition == 'orthodox':
            # A year may hold no Sunday in a four-day window.
            for around_key, around_name in _ORTHODOX_AROUND.values():
                names.setdefault(f'orthodox:{around_key}', _(around_name))
        _NAMES[tradition] = names
    return names.get(key)
