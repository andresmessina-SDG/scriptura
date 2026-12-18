#!/usr/bin/env python3
"""Dump the Orthodox Epistle and Gospel of every civil date from Orthocal.

Orthocal (https://github.com/brianglass/orthocal-python, MIT) holds the
Byzantine lectionary's rules: the Paschal cycle, the Lukan jump, the floating
feasts and the Greek and Slavic differences. This runs its engine, in a
Python that has its requirements, and writes one file per year and calendar;
tools/build_orthodox.py turns those into data/lectionary/orthodox.json.

    python3 tools/orthocal_dump.py ORTHOCAL_CHECKOUT OUT_DIR FIRST_YEAR LAST_YEAR

The checkout must have its fixtures loaded into its database first
(manage.py migrate; manage.py loaddata calendarium commemorations). A year
already in OUT_DIR is skipped, so a run can be resumed.

"greek" is the Greek Archdiocese's practice on the civil calendar, which the
app's Orthodox (New Calendar) takes; "slavic" is the Slavic practice with
the date read on the Julian calendar, for Orthodox (Old Calendar).
"""
import datetime
import json
import os
import sys


def main():
    checkout, out, first, last = sys.argv[1], sys.argv[2], *map(int, sys.argv[3:5])
    sys.path.insert(0, checkout)
    os.chdir(checkout)
    os.environ.update(DJANGO_SETTINGS_MODULE='orthocal.settings',
                      SECRET_KEY='x', ALLOWED_HOSTS='*', PORT='1')
    import django
    django.setup()
    from calendarium.datetools import Calendar, Tradition
    from calendarium.liturgics import Day
    variants = {'greek': (Calendar.Gregorian, Tradition.Greek),
                'slavic': (Calendar.Julian, Tradition.Slavic)}
    os.makedirs(out, exist_ok=True)
    for year in range(first, last + 1):
        for name, (calendar, tradition) in variants.items():
            path = os.path.join(out, f'{name}-{year}.json')
            if os.path.exists(path):
                continue
            days = {}
            day = datetime.date(year, 1, 1)
            while day.year == year:
                found = Day(day.year, day.month, day.day, calendar, tradition)
                days[day.isoformat()] = [
                    [r.source, r.pericope.display]
                    for r in found.get_readings()
                    if r.source in ('Epistle', 'Gospel')]
                day += datetime.timedelta(days=1)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(days, f, ensure_ascii=False)
            print(path, flush=True)


if __name__ == '__main__':
    main()
