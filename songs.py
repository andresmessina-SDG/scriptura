"""Songs of the church's own: their parts, and the order they are sung in.

A pasted song names its parts on lines by themselves ("Verse 1", "[Chorus]"),
says "(Repeat Chorus x2)" and ends with who wrote it and the licence. None of
that is for the congregation to sing. `read` sorts it out once, when the song
is pasted; what is kept is the words with a name over each part, the order,
and the credit.
"""
import re
from typing import Any, NamedTuple

_VERSE = r'verse|vers|estrofa|verso|куплет|строфа'
_OTHER = (r'chorus|refrain|pre-?\s?chorus|post-?\s?chorus|bridge|tag|ending|'
          r'outro|intro|interlude|instrumental|vamp|coda|coro|estribillo|'
          r'pre-?\s?coro|puente|final|припев|пред-?припев|бридж|мост|кода')
#: "Verse 1", "[Chorus]", "Coro:", "V2", "Chorus (x2)"
_LABEL = (r'(?:(?P<verse>' + _VERSE + r'|v(?=\s?\d))|(?P<other>' + _OTHER
          + r'))\s*(?P<n>\d{1,2})?')
_TIMES = r'(?:[(\[]?\s*(?:[xх×]\s*(?P<x>\d)|(?P<x2>\d)\s*[xх×])\s*[)\]]?)?'
_LABEL_RE = re.compile(r'^[\[(]?\s*' + _LABEL + r'\s*[\])]?\s*[:.]?\s*'
                       + _TIMES + r'\s*[\])]?\s*[:.]?$', re.IGNORECASE)
_REPEAT_RE = re.compile(r'^[\[(]?\s*(?:repeat|repetir|repite|se repite|'
                        r'повторить|повтор)\s+(?:the\s+|el\s+|la\s+)?'
                        + _LABEL + r'\s*[:.]?\s*' + _TIMES + r'\s*[\])]?\.?$',
                        re.IGNORECASE)
_CREDIT_RE = re.compile(
    r'^(?:ccli\b|©|\(c\)\s|copyright\b|used by permission|usado con permiso|'
    r'for use solely|all rights reserved|www\.)', re.IGNORECASE)
#: "Words and music by Ana Lee", "Letra: Ana Lee". A song may be sung about
#: words and music ("Música de los cielos"), and a line taken for a credit is
#: a line not sung: this counts only where a name must follow.
_WROTE = r'(?:words|music|lyrics|text|tune|letra|música|слова|музыка)'
_WRITER_RE = re.compile(
    r'^(?:' + _WROTE + r'(?:\s*(?:and|&|/|,|y|и)\s*' + _WROTE + r')*\s*'
    r'(?::|(?:by|por)\s+(?=(?-i:[^\W\d_a-zà-ÿа-яё])))|letra y música de\s'
    r'|authors?\s*:|autor(?:es)?\s*:|written by\s)', re.IGNORECASE)
#: Lines of the licence that say nothing about the song.
_BOILERPLATE_RE = re.compile(
    r'^(?:ccli\b|for use solely|all rights reserved|www\.)', re.IGNORECASE)
_LICENCE_RE = re.compile(r'ccli\s+licen[sc]e\s*(?:#|no\.?|number|:)*\s*(\d+)',
                         re.IGNORECASE)


class Part(NamedTuple):
    name: str                   # "Verse 1", as it was written
    key: str                    # what the order calls it: "1", "C"
    verse: int                  # the verse's number, or 0
    slides: list[list[str]]     # its lines, parted at blank lines


class Song(NamedTuple):
    title: str
    words: str
    order: str
    credit: str
    licence: str


def _label(line: str) -> re.Match | None:
    return _LABEL_RE.match(line.strip())


def looks_like(words: str) -> bool:
    """Whether words of one's own are a song with its parts named."""
    return sum(bool(_label(line)) for line in words.splitlines()) >= 2


def _split(words: str) -> list[tuple[str, int, list[list[str]]]]:
    """(name, verse number, slides) of each part. With no names, every group
    of lines is a verse; with some, a group with none goes on from the part
    above it."""
    named = any(_label(line) for line in words.splitlines())
    out: list[tuple[str, int, list[list[str]]]] = []
    fresh, verses = True, 0
    for raw in words.splitlines():
        line = raw.strip()
        m = _label(line) if line else None
        if m:
            number = 0
            if m['verse']:
                number = int(m['n']) if m['n'] else verses + 1
                verses = number
            name = re.sub(r'[\[\](){}:.]|\s*[xх×]\s*\d$|\s\d[xх×]$', '',
                          line).strip()
            out.append((name[:1].upper() + name[1:], number, []))
            fresh = True
        elif not line:
            fresh = True
        else:
            if not out or (fresh and not named):
                verses += 1
                out.append(('', verses, []))
                fresh = True
            if fresh:
                out[-1][2].append([])
                fresh = False
            out[-1][2][-1].append(line)
    return out


def parts(words: str) -> list[Part]:
    """The parts of a song, each with the short name its order uses."""
    out: list[Part] = []
    taken: set[str] = set()
    for name, verse, slides in _split(words):
        if not slides:
            continue
        digits = re.search(r'\d+$', name)
        number = digits.group() if digits and not verse else ''
        key = str(verse) if verse else name[0].upper() + number
        if key in taken and not verse:          # Pre-Chorus and Puente
            key = name[:2].capitalize() + number
        n = 2
        while key in taken:                     # a second, different Chorus
            key, n = (f'{name[0].upper()}{n}' if not verse
                      else f'{verse}{chr(95 + n)}'), n + 1
        taken.add(key)
        out.append(Part(name, key, verse, slides))
    return out


def order_of(order: str, known: list[Part]) -> list[Part] | None:
    """The parts an order such as "1, C, 2, C" names; all of them, once each,
    when it says nothing; None when it names one the song has not."""
    by_key = {p.key.casefold(): p for p in known}
    keys = [k for k in re.split(r'[\s,;]+', order.casefold()) if k]
    if any(k not in by_key for k in keys):
        return None
    return [by_key[k] for k in keys] or known


def _sort_credit(lines: list[str]) -> tuple[list[str], list[str]]:
    """Part the words from who wrote them. The writers' names stand on a line
    of their own over the licence, so they go with it."""
    out: list[str] = []
    credit: list[str] = []
    group: list[str] = []
    for line in [*lines, '']:
        if line.strip():
            group.append(line)
            continue
        first = next((i for i, x in enumerate(group)
                      if _CREDIT_RE.match(x.strip())
                      or _WRITER_RE.match(x.strip())), None)
        if first is not None:
            licensed = any(re.match(r'ccli\b', x.strip(), re.IGNORECASE)
                           for x in group)
            if (licensed and first <= 2
                    and not any(_label(x) for x in group[:first])):
                first = 0
            credit += group[first:]
            group = group[:first]
        out += [*group, '']
        group = []
    return out, credit


def read(pasted: str, title: str = '') -> Song:
    """Sort out a pasted song."""
    lines, credit = _sort_credit(pasted.strip().splitlines())
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and not _label(lines[0]) and any(x.strip() for x in lines[1:]):
        alone = not lines[1].strip() or _label(lines[1])
        if lines[0].strip().casefold() == title.strip().casefold() or (
                alone and not title.strip()):
            title = lines.pop(0).strip()
    # A part named again is sung again: its words stay in one place.
    order: list[str] = []
    body: list[str] = []
    seen: dict[str, list[str]] = {}
    name = ''
    said = False                # the song itself says what is repeated

    def close() -> None:
        nonlocal body, said
        words = '\n'.join(body).strip()
        body = []
        if not name:
            if words:
                seen.setdefault('', []).append(words)
            return
        known = seen.get(name.casefold())
        if known is None and words:
            seen[name.casefold()] = [name, words]
        elif known is not None and words and words != known[1]:
            n = 2
            while f'{name} {n}'.casefold() in seen:
                n += 1
            seen[f'{name} {n}'.casefold()] = [f'{name} {n}', words]
            order[len(order) - times:] = [f'{name} {n}'.casefold()] * times
            said = True
        elif known is not None:
            said = True
        elif order:             # "Instrumental", with nothing to sing
            del order[len(order) - times:]
    times = 1
    for line in lines:
        again = _REPEAT_RE.match(line.strip())
        m = again or _label(line)
        if not m:
            body.append(line)
            continue
        close()
        times = int(m['x'] or m['x2'] or 1)
        name = ' '.join(filter(None, (
            {'v': 'Verse'}.get((m['verse'] or '').casefold())
            or (m['verse'] or m['other']).capitalize(), m['n'])))
        order += [name.casefold()] * times
        said = said or times > 1
        if again:
            close()
            name = ''
    close()
    plain = seen.pop('', [])
    words = '\n\n'.join([*plain, *(f'{n}\n{w}' for n, w in seen.values())])
    known = parts(words)
    keys = {p.name.casefold(): p.key for p in known}
    sung = [keys[n] for n in order if n in keys]
    if not said:
        sung = _with_chorus(known)
    if sung == [p.key for p in known]:
        sung = []
    kept = [c.strip() for c in credit if not _BOILERPLATE_RE.match(c.strip())]
    licence = _LICENCE_RE.search('\n'.join(credit))
    return Song(title.strip(), words, ', '.join(sung), ' · '.join(kept),
                licence[1] if licence else '')


def _with_chorus(known: list[Part]) -> list[str]:
    """A chorus printed once, after the first verse, is sung after each."""
    verses = [p for p in known if p.verse]
    others = [p for p in known if not p.verse]
    if (len(verses) < 2 or not others or len(known) < 3
            or known[0].verse == 0 or known[1] is not others[0]
            or not re.match(r'chorus|refrain|coro|estribillo|припев',
                            others[0].name, re.IGNORECASE)):
        return [p.key for p in known]
    chorus = others[0].key
    out: list[str] = []
    for p in known:
        if p is others[0]:
            continue
        out.append(p.key)
        if p.verse:
            out.append(chorus)
    return out


def item(song: Song) -> dict[str, Any]:
    return {'kind': 'song', 'title': song.title, 'words': song.words,
            'order': song.order, 'credit': song.credit}
