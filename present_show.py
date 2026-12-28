"""What is on the screen, and where the arrows go from there. No widgets.

A `Show` holds a list of items, the slides each makes, the place in them, and
whether the room sees the slide or a blank. Both windows watch one Show: the
room's draws its slide, the leader's draws the slides round it.
"""
from __future__ import annotations

from typing import Any, Callable

from i18n import _
from slide_items import Built, Item, build, last_verse, title
from slides import Slide, Style

#: Given the item stepped off and which way: the item to show in its place and
#: the verse to open on (0 the first slide, -1 the last), or None to stay.
Roll = Callable[[Item, int], 'tuple[Item, int] | None']


class Show:
    def __init__(self, style: Style, builder: Callable[[Item, Style], Built]
                 = build):
        self._builder = builder
        self.style = style
        self.items: list[Item] = []
        self._built: list[Built | None] = []
        self.item, self.page = 0, 0
        self.blank = ''             # '', 'black' or 'empty'
        self.turning = False        # while a slide moves on by itself
        self.roll: Roll | None = None
        #: A slide still on the screen though its item is gone from the order:
        #: (item, its slides, which of them). The next step leaves it.
        self._held: tuple[Item, Built, int] | None = None
        self._past = False      # with nothing in the order after it
        #: An item shown with a verse more than the order has, and the item
        #: it stands for.
        self._longer: tuple[Item, Item] | None = None
        self._watchers: list[Callable[[], None]] = []

    # ── Watching ─────────────────────────────────────────────────────────
    def watch(self, fn: Callable[[], None]) -> None:
        self._watchers.append(fn)

    def unwatch(self, fn: Callable[[], None]) -> None:
        if fn in self._watchers:
            self._watchers.remove(fn)

    def changed(self) -> None:
        for fn in list(self._watchers):
            fn()

    # ── Items and their slides ───────────────────────────────────────────
    def built(self, i: int) -> Built:
        made = self._built[i]
        if made is None:
            made = self._built[i] = self._builder(self.items[i], self.style)
        return made

    def next_unbuilt(self) -> int | None:
        return next((i for i, b in enumerate(self._built) if b is None), None)

    def set_items(self, items: list[Item], hold: bool = False) -> None:
        """Take a changed list. What is on the screen stays there while its
        item is still in the list, and with `hold` when it is not: taking an
        item out must not show the room another."""
        old, made = self.items, self._built
        on = old[self.item] if old else None
        showing = self.page
        if self._held is not None:
            on, _built, showing = self._held
        elif hold and on is not None and self.slide is not None:
            self._held = on, self.built(self.item), self.page
            self._past = False
        kept = {id(item): b for item, b in zip(old, made)}
        self.items = list(items)
        if self._longer and on is self._longer[0]:
            shown, stands_for = self._longer
            self.items = [shown if i is stands_for else i for i in items]
        self._built = [kept.get(id(item)) for item in self.items]
        here = next((i for i, item in enumerate(self.items) if item is on),
                    None)
        if here is not None:
            self.item, self.page, self._held = here, showing, None
        elif self._held is not None:
            # The place is after what stood before the slide, so that a thing
            # added there is what comes next: page -1 is before an item's
            # first slide, and the count of its slides is after the last.
            at = self.item + (self.page >= 0 and self._past)
            before = {id(item) for item in old[:at]}
            to = max((i + 1 for i, item in enumerate(self.items)
                      if id(item) in before), default=0)
            self._past = bool(self.items) and to >= len(self.items)
            self.item = max(0, min(to, len(self.items) - 1))
            self.page = (len(self.built(self.item).slides) if self._past
                         else -1)
        else:
            self.item, self.page = min(self.item, max(0, len(items) - 1)), 0
        self._settle()
        self.changed()

    def replace_item(self, i: int, item: Item, verse: int = 0) -> None:
        self.items[i], self._built[i] = item, None
        self.item, self.page, self._held = i, 0, None
        if verse < 0:
            self.page = max(0, len(self.built(i).slides) - 1)
        elif verse:
            self.page = self._page_of(i, verse)
        self._settle()
        self.changed()

    def set_style(self, style: Style) -> None:
        """Set every slide again, and stay on the same words."""
        if style == self.style:
            return
        if self._held is not None:
            item, _made, page = self._held
            again = self._builder(item, style)
            self.style, self._built = style, [None] * len(self.items)
            self._held = item, again, min(page, len(again.slides) - 1)
            if self._past:
                self.page = len(self.built(self.item).slides)
            self.changed()
            return
        slide = self.slide
        count = len(self.built(self.item).slides) if self.items else 0
        verse = _first_verse(slide)
        self.style = style
        self._built = [None] * len(self.items)
        if self.items:
            now = len(self.built(self.item).slides)
            if verse:
                self.page = self._page_of(self.item, verse)
            elif count:
                self.page = self.page * now // count
        self._settle()
        self.changed()

    def _page_of(self, i: int, verse: int) -> int:
        """The first slide of an item that holds a verse, or the nearest
        before it: one line may hold two."""
        best = 0
        for page, slide in enumerate(self.built(i).slides):
            for unit in slide.units:
                if unit.verse == verse:
                    return page
                if unit.verse < verse:
                    best = page
        return best

    def _settle(self) -> None:
        if self._held is not None:
            return
        if not self.items:
            self.item = self.page = 0
            return
        self.item = max(0, min(self.item, len(self.items) - 1))
        self.page = max(0, min(self.page,
                               len(self.built(self.item).slides) - 1))

    # ── The place ────────────────────────────────────────────────────────
    @property
    def held(self) -> bool:
        """Whether the slide on the screen is no longer in the order."""
        return self._held is not None

    @property
    def slide(self) -> Slide | None:
        if self._held is not None:
            _item, held, page = self._held
            return held.slides[page] if page < len(held.slides) else None
        if not self.items:
            return None
        made = self.built(self.item).slides
        return made[self.page] if self.page < len(made) else None

    def _step(self, delta: int) -> tuple[int, int] | None:
        """The place one slide on or back, past items with nothing to show."""
        if not self.items:
            return None
        if delta > 0 and self.items[self.item].get('every') and not self.held:
            # These move on by themselves: the step is out of them.
            at = self._first_from(self.run(self.item)[1] + 1)
            if at is not None:
                return at
        page = self.page + delta
        if 0 <= page < len(self.built(self.item).slides):
            return self.item, page
        i = self.item + delta
        while 0 <= i < len(self.items):
            made = self.built(i).slides
            if made:
                return i, (0 if delta > 0 else len(made) - 1)
            i += delta
        return None

    def _first_from(self, i: int) -> tuple[int, int] | None:
        """The first slide at or after an item."""
        return next(((n, 0) for n in range(i, len(self.items))
                     if self.built(n).slides), None)

    # ── Moving on by itself ──────────────────────────────────────────────
    def run(self, i: int) -> tuple[int, int]:
        """The items side by side round `i` that move on by themselves: they
        go round together until the leader steps out of them."""
        first = last = i
        while first > 0 and self.items[first - 1].get('every'):
            first -= 1
        while last + 1 < len(self.items) and self.items[last + 1].get('every'):
            last += 1
        return first, last

    def _turn(self) -> tuple[int, int] | None:
        """The place that comes round by itself after this one, if any."""
        if (not self.items or self.held
                or not self.items[self.item].get('every')):
            return None
        if self.page + 1 < len(self.built(self.item).slides):
            return self.item, self.page + 1
        first, last = self.run(self.item)
        round_ = [*range(self.item + 1, last + 1), *range(first, self.item + 1)]
        at = next(((n, 0) for n in round_ if self.built(n).slides), None)
        return at if at != (self.item, self.page) else None

    def seconds(self) -> int:
        """How long the slide stays before it moves on, or 0."""
        if self.blank or self._turn() is None:
            return 0
        return int(self.items[self.item]['every'])

    def turn_by_itself(self) -> None:
        at = self._turn()
        if at is not None:
            self.item, self.page = at
            self.turning = True
            try:
                self.changed()
            finally:
                self.turning = False

    @property
    def coming(self) -> Slide | None:
        """The slide the next step shows."""
        at = self._step(1)
        return self.built(at[0]).slides[at[1]] if at else None

    def step(self, delta: int) -> None:
        at = self._step(delta)
        self.blank = ''
        if at is None and self.roll is not None and self.items:
            to = self.roll(self.items[self.item], delta)
            if to is not None:
                self.replace_item(self.item, *to)
                return
        if at is not None:
            self.item, self.page = at
            self._held = None
        self.changed()

    def next(self) -> None:
        self.step(1)

    def prev(self) -> None:
        self.step(-1)

    def go(self, item: int, page: int) -> None:
        self.item, self.page, self.blank = item, page, ''
        self._held = None
        self._settle()
        self.changed()

    def let_go(self) -> None:
        """Nobody sees the screen now: a slide out of the order goes too."""
        self._held = None
        self._settle()

    def page_of_number(self, n: int) -> int | None:
        """The slide a typed number asks for: the verse with that number, of
        a hymn or a passage, or else the slide that is n-th."""
        if not self.items or self.held or n < 1:
            return None
        made = self.built(self.item).slides
        for page, slide in enumerate(made):
            for u in slide.units:
                if n in (u.number, u.also) or u.refs and any(
                        r[2] == n for r in u.refs[0]):
                    return page
        return n - 1 if n <= len(made) else None

    def place(self) -> str:
        """What is on the screen, in a few words."""
        slide = self.slide
        if self.blank or slide is None:
            return _('nothing')
        name = title(self._held[0] if self._held else self.items[self.item])
        return f'{name}, {slide.label}' if slide.label not in ('', name) \
            else name

    def home(self) -> None:
        self.go(self.item, 0)

    def end(self) -> None:
        self.go(self.item, 1 << 30)

    def toggle_blank(self, kind: str) -> None:
        self.blank = '' if self.blank == kind else kind
        self.changed()

    # ── The verse after ──────────────────────────────────────────────────
    def verse_after(self) -> int | None:
        """The verse that follows a passage in its chapter, or None: at the
        chapter's end, or on something that is not a passage."""
        if (not self.items or self.held
                or self.items[self.item]['kind'] != 'bible'):
            return None
        item = self.items[self.item]
        if not item['verses']:
            return None
        after = max(item['verses']) + 1
        return (after if after <= last_verse(
            item['module'], item['book'], item['chapter']) else None)

    def next_verse(self) -> None:
        """The preacher goes on: show the verse after the passage too. The
        order itself is left as it was written."""
        after = self.verse_after()
        if after is None:
            return
        item = self.items[self.item]
        more = {**item, 'verses': [*item['verses'], after]}
        known = self._longer
        self._longer = (more, known[1] if known and known[0] is item else item)
        self.blank = ''
        self.replace_item(self.item, more, -1)


def _first_verse(slide: Slide | None) -> int:
    return next((u.verse for u in slide.units if u.verse), 0) if slide else 0


def chapter_roll(adjacent: Callable[[str, int, int], tuple[str, int] | None]
                 ) -> Roll:
    """For a passage shown straight from the reading page: off the end of a
    chapter is the next one, and off the end of a few verses is the rest of
    their chapter."""
    def roll(item: Item, delta: int) -> tuple[Item, int] | None:
        if item['kind'] != 'bible':
            return None
        verses = item['verses']
        last = last_verse(item['module'], item['book'], item['chapter'])
        if verses and delta > 0 and max(verses) < last:
            rest = list(range(max(verses) + 1, last + 1))
            return {**item, 'verses': rest}, 0
        if verses and delta < 0 and min(verses) > 1:
            return {**item, 'verses': list(range(1, min(verses)))}, -1
        to = adjacent(item['book'], item['chapter'], delta)
        if to is None:
            return None
        more: dict[str, Any] = {'book': to[0], 'chapter': to[1], 'verses': [],
                                'from': None}
        return {**item, **more}, 0 if delta > 0 else -1
    return roll
