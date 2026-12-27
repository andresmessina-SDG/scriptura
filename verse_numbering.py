"""Where Bibles number their verses otherwise than the King James, and SWORD
does not say so.

SWORD carries tables between its numbering systems. It has none for the old
Reina-Valera, its Hebrew one is empty, and its Synodal and Vulgate ones are
wrong in a chapter or two. These fill the gaps. They were checked by laying the
Strong's numbers of each verse beside the King James's, over the whole Bible;
the Vulgate, which has no such numbers, by reading.

A reference here is (book, chapter, verse).
"""
import functools

Ref = tuple[str, int, int]

REINA_VALERA = 'ReinaValera'

#: Systems whose every verse was compared with the King James.
CHECKED = frozenset({REINA_VALERA, 'Synodal', 'MT', 'Leningrad'})

# (book, chapter, first verse, last verse) as printed, and the King James's
# (chapter, verse) of the first; the rest follow one by one. Where two rows end
# on one King James verse, that verse opens the first of them.
_Run = tuple[str, int, int, int, tuple[int, int]]
_RUNS: dict[str, list[_Run]] = {
    REINA_VALERA: [
        ('Numbers', 13, 1, 1, (12, 16)), ('Numbers', 13, 2, 33, (13, 1)),
        ('Numbers', 30, 1, 1, (29, 40)), ('Numbers', 30, 2, 16, (30, 1)),
        ('Judges', 14, 18, 18, (14, 18)), ('Judges', 14, 19, 19, (14, 18)),
        ('Judges', 14, 20, 20, (14, 19)),
        ('1 Samuel', 24, 1, 1, (23, 29)), ('1 Samuel', 24, 2, 22, (24, 1)),
        ('1 Kings', 22, 43, 43, (22, 43)), ('1 Kings', 22, 44, 53, (22, 43)),
        ('1 Chronicles', 1, 31, 31, (1, 32)),
        ('1 Chronicles', 21, 15, 15, (21, 15)),
        ('1 Chronicles', 21, 16, 30, (21, 15)),
        ('2 Chronicles', 33, 11, 24, (33, 12)),
        ('Job', 39, 1, 3, (38, 39)), ('Job', 39, 4, 30, (39, 1)),
        ('Job', 40, 1, 19, (40, 6)),
        ('Hosea', 12, 1, 1, (11, 12)), ('Hosea', 12, 2, 14, (12, 1)),
        ('Jonah', 2, 1, 1, (1, 17)), ('Jonah', 2, 2, 10, (2, 1)),
        ('2 Corinthians', 13, 13, 13, (13, 14)),
    ],
    'Synodal': [
        ('Isaiah', 3, 20, 25, (3, 21)),
    ],
    # SWORD's table folds the whole of 1 Samuel 21 into 20:43.
    'Vulg': [
        ('1 Samuel', 20, 42, 42, (20, 42)), ('1 Samuel', 20, 43, 43, (20, 42)),
        ('1 Samuel', 21, 1, 15, (21, 1)),
        ('1 Samuel', 24, 1, 1, (23, 29)),
    ],
    'MT': [
        ('Genesis', 32, 1, 1, (31, 55)), ('Genesis', 32, 2, 33, (32, 1)),
        ('Exodus', 7, 26, 29, (8, 1)), ('Exodus', 8, 1, 28, (8, 5)),
        ('Exodus', 21, 37, 37, (22, 1)), ('Exodus', 22, 1, 30, (22, 2)),
        ('Leviticus', 5, 20, 26, (6, 1)), ('Leviticus', 6, 1, 23, (6, 8)),
        ('Numbers', 17, 1, 15, (16, 36)), ('Numbers', 17, 16, 28, (17, 1)),
        ('Numbers', 25, 19, 19, (26, 1)), ('Numbers', 30, 1, 1, (29, 40)),
        ('Numbers', 30, 2, 17, (30, 1)), ('Deuteronomy', 13, 1, 1, (12, 32)),
        ('Deuteronomy', 13, 2, 19, (13, 1)),
        ('Deuteronomy', 23, 1, 1, (22, 30)),
        ('Deuteronomy', 23, 2, 26, (23, 1)),
        ('Deuteronomy', 28, 69, 69, (29, 1)),
        ('Deuteronomy', 29, 1, 28, (29, 2)), ('1 Samuel', 20, 42, 42, (20, 42)),
        ('1 Samuel', 21, 1, 1, (20, 42)), ('1 Samuel', 21, 2, 16, (21, 1)),
        ('1 Samuel', 24, 1, 1, (23, 29)), ('1 Samuel', 24, 2, 23, (24, 1)),
        ('2 Samuel', 19, 1, 1, (18, 33)), ('2 Samuel', 19, 2, 44, (19, 1)),
        ('1 Kings', 5, 1, 14, (4, 21)), ('1 Kings', 5, 15, 32, (5, 1)),
        ('1 Kings', 22, 43, 43, (22, 43)), ('1 Kings', 22, 44, 54, (22, 43)),
        ('2 Kings', 12, 1, 1, (11, 21)), ('2 Kings', 12, 2, 22, (12, 1)),
        ('1 Chronicles', 5, 27, 41, (6, 1)),
        ('1 Chronicles', 6, 1, 66, (6, 16)),
        ('1 Chronicles', 12, 4, 4, (12, 4)),
        ('1 Chronicles', 12, 5, 41, (12, 4)),
        ('2 Chronicles', 1, 18, 18, (2, 1)), ('2 Chronicles', 2, 1, 17, (2, 2)),
        ('2 Chronicles', 13, 23, 23, (14, 1)),
        ('2 Chronicles', 14, 1, 14, (14, 2)), ('Nehemiah', 3, 33, 38, (4, 1)),
        ('Nehemiah', 4, 1, 17, (4, 7)), ('Nehemiah', 7, 68, 72, (7, 69)),
        ('Nehemiah', 10, 1, 1, (9, 38)), ('Nehemiah', 10, 2, 40, (10, 1)),
        ('Job', 40, 25, 32, (41, 1)), ('Job', 41, 1, 26, (41, 9)),
        ('Ecclesiastes', 4, 17, 17, (5, 1)), ('Ecclesiastes', 5, 1, 19, (5, 2)),
        ('Song of Solomon', 7, 1, 1, (6, 13)),
        ('Song of Solomon', 7, 2, 14, (7, 1)), ('Isaiah', 8, 23, 23, (9, 1)),
        ('Isaiah', 9, 1, 20, (9, 2)), ('Isaiah', 64, 1, 11, (64, 2)),
        ('Jeremiah', 8, 23, 23, (9, 1)), ('Jeremiah', 9, 1, 25, (9, 2)),
        ('Ezekiel', 21, 1, 5, (20, 45)), ('Ezekiel', 21, 6, 37, (21, 1)),
        ('Daniel', 3, 31, 33, (4, 1)), ('Daniel', 4, 1, 34, (4, 4)),
        ('Daniel', 6, 1, 1, (5, 31)), ('Daniel', 6, 2, 29, (6, 1)),
        ('Hosea', 2, 1, 2, (1, 10)), ('Hosea', 2, 3, 25, (2, 1)),
        ('Hosea', 12, 1, 1, (11, 12)), ('Hosea', 12, 2, 15, (12, 1)),
        ('Hosea', 14, 1, 1, (13, 16)), ('Hosea', 14, 2, 10, (14, 1)),
        ('Joel', 3, 1, 5, (2, 28)), ('Joel', 4, 1, 21, (3, 1)),
        ('Jonah', 2, 1, 1, (1, 17)), ('Jonah', 2, 2, 11, (2, 1)),
        ('Micah', 4, 14, 14, (5, 1)), ('Micah', 5, 1, 14, (5, 2)),
        ('Nahum', 2, 1, 1, (1, 15)), ('Nahum', 2, 2, 14, (2, 1)),
        ('Zechariah', 2, 1, 4, (1, 18)), ('Zechariah', 2, 5, 17, (2, 1)),
        ('Malachi', 3, 19, 24, (4, 1)),
    ],
}

# The psalms whose title the Hebrew counts as a verse, or as two. In Psalm 13
# it then ends in one verse on the King James's last two.
_TITLE_IS_VERSE_1 = (
    *range(3, 10), 12, 13, *range(18, 23), 30, 31, 34, 36, *range(38, 43),
    *range(44, 50), 53, *range(55, 60), *range(61, 66), *range(67, 71),
    75, 76, 77, 80, 81, 83, 84, 85, 88, 89, 92, 102, 108, 140, 142)
_TITLE_IS_TWO_VERSES = (51, 52, 54, 60)
_LONGEST_PSALM = 176
_RUNS['MT'] += [
    run for psalms, title in ((_TITLE_IS_VERSE_1, 1), (_TITLE_IS_TWO_VERSES, 2))
    for psalm in psalms for run in (
        *(('Psalms', psalm, v, v, (psalm, 0)) for v in range(1, title + 1)),
        ('Psalms', psalm, title + 1, _LONGEST_PSALM, (psalm, 1)))]
_RUNS['Leningrad'] = _RUNS['MT']

# Verses of the King James that the other prints inside a longer one.
_WITHIN: dict[str, dict[Ref, Ref]] = {
    REINA_VALERA: {
        ('Numbers', 13, 33): ('Numbers', 13, 33),
        ('Numbers', 30, 16): ('Numbers', 30, 16),
        ('Judges', 14, 20): ('Judges', 14, 20),
        ('1 Samuel', 24, 22): ('1 Samuel', 24, 22),
        ('2 Samuel', 20, 26): ('2 Samuel', 20, 25),
        ('1 Kings', 22, 53): ('1 Kings', 22, 53),
        ('1 Chronicles', 1, 31): ('1 Chronicles', 1, 30),
        ('1 Chronicles', 21, 30): ('1 Chronicles', 21, 30),
        ('2 Chronicles', 33, 11): ('2 Chronicles', 33, 10),
        ('Job', 35, 16): ('Job', 35, 15),
        **{('Job', 39, v): ('Job', 39, 30) for v in (28, 29, 30)},
        **{('Job', 40, v): ('Job', 39, 30) for v in range(1, 6)},
        ('Hosea', 12, 14): ('Hosea', 12, 14),
        ('Jonah', 2, 10): ('Jonah', 2, 10),
        ('Acts', 19, 41): ('Acts', 19, 40),
        ('2 Corinthians', 13, 13): ('2 Corinthians', 13, 12),
    },
    'Synodal': {('Isaiah', 3, 20): ('Isaiah', 3, 19)},
    'MT': {
        # The Hebrew lacks the horses and mules of Nehemiah 7:68.
        ('Nehemiah', 7, 68): ('Nehemiah', 7, 67),
        ('Psalms', 13, 6): ('Psalms', 13, 6),
        ('Isaiah', 64, 1): ('Isaiah', 63, 19),
    },
}

_WITHIN['Leningrad'] = _WITHIN['MT']

#: The last verse of a chapter that ends before the King James's does.
_ENDS: dict[str, dict[tuple[str, int], int]] = {
    REINA_VALERA: {
        ('Numbers', 12): 15, ('Numbers', 29): 39, ('1 Samuel', 23): 28,
        ('2 Samuel', 20): 25, ('2 Chronicles', 33): 24, ('Job', 35): 15,
        ('Job', 38): 38, ('Job', 40): 19, ('Hosea', 11): 11, ('Jonah', 1): 16,
        ('Acts', 19): 40, ('2 Corinthians', 13): 13,
    },
    'Synodal': {('Isaiah', 3): 25},
}
#: Those that together mark a Bible as numbered this way: in each a verse has
#: crossed into the next chapter.
TELLING_ENDS = {key: _ENDS[REINA_VALERA][key] for key in (
    ('Numbers', 12), ('Numbers', 29), ('1 Samuel', 23), ('Job', 38),
    ('Job', 40), ('Hosea', 11), ('Jonah', 1))}


@functools.cache
def _tables(v11n: str) -> tuple[dict[Ref, Ref], dict[Ref, Ref]]:
    """({printed: King James}, {King James: printed})."""
    out: dict[Ref, Ref] = {}
    for book, chapter, first, last, (k_chapter, k_verse) in _RUNS.get(v11n, ()):
        for v in range(first, last + 1):
            out[(book, chapter, v)] = (book, k_chapter, k_verse + v - first)
    back = dict(_WITHIN.get(v11n, {}))
    for printed, kjv in out.items():
        back.setdefault(kjv, printed)
    return out, back


def to_kjv(v11n: str | None, ref: Ref) -> Ref | None:
    """The King James's number for a printed verse, where these tables move
    it."""
    return _tables(v11n)[0].get(ref) if v11n in _RUNS else None


def from_kjv(v11n: str | None, ref: Ref) -> Ref | None:
    return _tables(v11n)[1].get(ref) if v11n in _RUNS else None


def also_within(v11n: str | None, ref: Ref) -> list[Ref]:
    """The other verses of the King James that a printed one holds."""
    own = to_kjv(v11n, ref) or ref
    return [kjv for kjv, printed in _WITHIN.get(v11n or '', {}).items()
            if printed == ref and kjv != own]


def chapter_end(v11n: str | None, book: str, chapter: int) -> int | None:
    return _ENDS[v11n].get((book, chapter)) if v11n in _ENDS else None
