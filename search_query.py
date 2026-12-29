"""Translate a user search string into a safe SQLite FTS5 MATCH expression.

Both search backends (eBible SQLite and the SWORD FTS5 index) share this
grammar so the *same query means the same thing* on every module — the
divergence the old Whoosh/LIKE split produced is gone.

Supported grammar (deliberately small and predictable):

    plain words            implicit AND        →  living water
    "quoted phrase"        adjacent, in order  →  "living water"
    OR  (bare, uppercase)  alternation         →  bread OR wine
    -word / -"phrase"      exclude (NOT)        →  faith -works
    trailing *             prefix match         →  baptiz*
    strong: / lemma: /     the Greek or Hebrew   →  strong:G26 charity
    morph:                 word under the verse

The last three are not FTS terms at all — `split_filters` lifts them out
for the interlinear databases to answer, and the caller intersects the two
result sets. A bare OR between two of them is alternation there too:
`strong:H7965 OR strong:G1515` is the verses with either word. Everything
below concerns the text half.

Robustness contract: every term is emitted as a double-quoted FTS5 string
literal, so arbitrary user input (stray quotes, punctuation, operator words,
LIKE/GLOB metacharacters) can NEVER produce an FTS5 syntax error. Worst case
a term tokenizes to nothing and is dropped.

FTS5 tokenization (unicode61) lowercases and folds diacritics, so a MATCH is
inherently case-insensitive; callers wanting case-sensitive results run the
plain terms (see `plain_terms`) as a post-filter over the matched text.
"""

import functools
import re
import unicodedata
from typing import Any, NamedTuple

# A token is: an optional leading '-', then either a "quoted phrase" or a bare
# run of non-space characters, with an optional trailing '*' for prefix match.
_TOKEN_RE = re.compile(r'-?"[^"]*"\*?|-?\S+')
_ASCII_WORD_RE = re.compile(r'[A-Za-z0-9]+')


def _fts_quote(value):
    """Wrap a raw string as an FTS5 string literal (doubling embedded quotes).
    A multi-word value becomes a phrase; a single word, a bare term."""
    return '"' + value.replace('"', '""') + '"'


def _parse(query):
    """Tokenize `query` into (positives, negatives, connectors).

    positives/negatives are lists of (fts_literal, plain_text). connectors[i]
    is the boolean joining positives[i] to positives[i-1] ('AND' or 'OR')."""
    positives: list[tuple[str, str]] = []
    negatives: list[tuple[str, str]] = []
    connectors: list[str] = []
    next_conn = 'AND'
    query = (query or '').replace('\x00', '')
    for raw in _TOKEN_RE.findall(query):
        neg = raw.startswith('-')
        body = raw[1:] if neg else raw
        if not body:
            continue
        # Bare uppercase OR between two terms switches the next connector.
        if body == 'OR' and not neg:
            if positives:
                next_conn = 'OR'
            continue
        prefix = False
        if body.startswith('"'):
            # "quoted phrase" with optional trailing * (prefix on last token).
            if body.endswith('"*'):
                prefix = True
                inner = body[1:-2]
            else:
                inner = body[1:-1] if body.endswith('"') else body[1:]
        else:
            if body.endswith('*'):
                prefix = True
                inner = body[:-1]
            else:
                inner = body
        inner = inner.strip()
        if not inner:
            continue
        fts = _fts_quote(inner) + ('*' if prefix else '')
        if neg:
            negatives.append((fts, inner))
        else:
            positives.append((fts, inner))
            connectors.append(next_conn if len(positives) > 1 else 'AND')
            next_conn = 'AND'
    return positives, negatives, connectors


def build_match(query):
    """Return an FTS5 MATCH expression for `query`, or None if it has no
    usable positive term (empty, whitespace, or only exclusions — neither of
    which defines a result set)."""
    positives, negatives, connectors = _parse(query or '')
    if not positives:
        return None
    parts = []
    for i, (fts, _plain) in enumerate(positives):
        if i > 0:
            parts.append(connectors[i])
        parts.append(fts)
    expr = ' '.join(parts)
    if negatives:
        expr = f'({expr}) NOT ({" OR ".join(n for n, _ in negatives)})'
    return expr


def case_groups(query):
    """The positive terms grouped the way FTS5 evaluates them: a list of
    AND-groups joined by OR. `bread OR wine water` → [['bread'],
    ['wine', 'water']].

    Measured against SQLite rather than assumed: FTS5 binds AND tighter than
    OR, so `a OR b AND c` matches `a` alone and `b c` together, not `(a OR b)
    AND c`.
    """
    # Filter terms first: `strong:G26` is not a word anybody's verse
    # contains, and leaving it in made `case_matches` refuse every row
    # (an AND group of ['strong:G26', 'Charity'] matches no text) and the
    # pane highlight hunt for the literal string in the chapter.
    positives, _neg, connectors = _parse(split_filters(query)[1])
    groups: list[Any] = []
    for i, (_fts, plain) in enumerate(positives):
        words = [w for w in plain.split() if w]
        if not words:
            continue
        if not groups or connectors[i] == 'OR':
            groups.append(list(words))
        else:
            groups[-1].extend(words)
    return groups


def _case_tokens(text):
    """Case-preserving words with the index's Unicode token boundaries.

    unicode61 uses letters, numbers and private-use characters as tokens;
    combining marks belong to their preceding word, not a new word.
    """
    if not text:
        return []
    if text.isascii():
        return _ASCII_WORD_RE.findall(text)
    words: list[str] = []
    word: list[str] = []
    for char in unicodedata.normalize('NFC', text):
        category = unicodedata.category(char)
        if (category[0] in ('L', 'N') or category == 'Co'
                or (category[0] == 'M' and word)):
            word.append(char)
        elif word:
            words.append(''.join(word))
            word = []
    if word:
        words.append(''.join(word))
    return words


def _compile_ascii_term_re(words: tuple[str, ...],
                           prefix: bool) -> re.Pattern[str] | None:
    """Word-boundary regex matching `_term_matches(_ASCII_WORD_RE.findall(t), ...)`
    for ASCII text without allocating a token list."""
    if not words or not all(w.isascii() for w in words):
        return None
    body = r'[^A-Za-z0-9]+'.join(re.escape(w) for w in words)
    tail = '' if prefix else r'(?![A-Za-z0-9])'
    return re.compile(rf'(?<![A-Za-z0-9]){body}{tail}')


@functools.lru_cache(maxsize=256)
def _compiled_case_groups(query):
    """Compile positive terms into OR-joined AND-groups of
    (tokens, prefix, ascii_needles, ascii_regex)."""
    positives, _neg, connectors = _parse(split_filters(query)[1])
    if not positives:
        return ()
    groups: list[Any] = []
    for i, (fts, plain) in enumerate(positives):
        words = tuple(_case_tokens(plain))
        prefix = fts.endswith('*')
        needles = tuple(w for w in words if w.isascii())
        ascii_re = _compile_ascii_term_re(words, prefix)
        term = (words, prefix, needles, ascii_re)
        if not groups or connectors[i] == 'OR':
            groups.append([term])
        else:
            groups[-1].append(term)
    return tuple(tuple(g) for g in groups)


def _term_matches(body, words, prefix):
    n = len(words)
    if not n:
        return False
    if n == 1:
        w0 = words[0]
        if prefix:
            return any(tok.startswith(w0) for tok in body)
        return w0 in body
    limit = len(body) - n + 1
    if limit <= 0:
        return False
    first = words[0]
    mid = words[1:-1]
    last = words[-1]
    for start in range(limit):
        if body[start] != first:
            continue
        if mid and tuple(body[start + 1:start + n - 1]) != mid:
            continue
        tail = body[start + n - 1]
        if tail.startswith(last) if prefix else tail == last:
            return True
    return False


def case_matches(query, text):
    """Whether `text` carries the query's positive terms in the case they were
    typed — the post-filter both backends run for "Match case".

    Honours the connectors, which is the whole reason it is not a bare
    `all(word in text)`: that read `Jesus OR Christ` as `Jesus AND Christ` and
    threw away 959 of the KJV's 1,217 hits, every one of them cased exactly as
    asked. A query with no usable positive term filters nothing.
    """
    groups = _compiled_case_groups(query or '')
    if not groups:
        return True
    text = text or ''
    if not text:
        return False
    is_ascii = text.isascii()
    body: list[str] | None = None
    for group in groups:
        # Fast rejection: every ASCII token in an AND-group must appear as a
        # literal substring in `text` (NFC never synthesizes an ASCII sequence
        # from non-ASCII characters). Rejects ~90% of FTS5 case mismatches in C.
        matched = True
        for words, prefix, needles, ascii_re in group:
            if not words:
                matched = False
                break
            if needles and not all(w in text for w in needles):
                matched = False
                break
            if is_ascii:
                if ascii_re is None or ascii_re.search(text) is None:
                    matched = False
                    break
            else:
                if body is None:
                    body = _case_tokens(text)
                    if not body:
                        return False
                if not _term_matches(body, words, prefix):
                    matched = False
                    break
        if matched:
            return True
    return False


def plain_terms(query):
    """Positive search words in original case, phrases split into their words.

    Used for case-sensitive post-filtering and match highlighting, so the
    highlight reflects exactly what the query asked for — which is why the
    original-language terms come out first. They are not words in any
    verse, and highlighting `strong:G26` in a chapter finds nothing while
    claiming to."""
    positives, _neg, _conn = _parse(split_filters(query)[1])
    words: list[str] = []
    for _fts, plain in positives:
        words.extend(w for w in plain.split() if w)
    return words


#: A word as the index cuts one, with the accents written after a letter.
_WORD_RE = re.compile(r'[^\W_][^\W_\u0300-\u036f\u0483-\u0487]*'
                      r'(?:[\u0300-\u036f\u0483-\u0487]+[^\W_]*)*')


def _bare(word):
    """`word` without its accents, as the index holds it."""
    return ''.join(c for c in unicodedata.normalize('NFD', word)
                   if not unicodedata.combining(c))


def match_spans(query, text, case_sensitive=False):
    """Where in `text` the query's own words stand, as (start, end) pairs."""
    def key(word):
        return word if case_sensitive else _bare(word).casefold()

    whole, starts = set(), []
    for fts, plain in _parse(split_filters(query)[1])[0]:
        words = [key(w) for w in _WORD_RE.findall(plain)]
        if words and fts.endswith('*'):
            starts.append(words.pop())
        whole.update(words)
    if not whole and not starts:
        return []
    spans = []
    for m in _WORD_RE.finditer(text):
        word = key(m.group())
        if word in whole or word.startswith(tuple(starts)):
            spans.append(m.span())
    return spans


# ── Original-language filters ────────────────────────────────────────────────
#
# A query may carry `strong:`, `lemma:` or `morph:` terms, which no FTS index
# can answer: they ask about the Greek or Hebrew word under the translation,
# and that data lives in the interlinear databases, not in the verse text.
# `split_filters` lifts them out so the rest of the query stays ordinary text
# — `strong:G26 charity` means "verses whose Greek carries G26 AND whose
# translation says charity", which is an intersection of two result sets, not
# one MATCH expression.
#
# The prefix is required. A bare `G26` stays a text search, because a reader
# looking for the letter-number is not asking about Strong's, and silently
# reinterpreting it would make the grammar unpredictable — the one thing this
# module's docstring promises it is not.

FILTER_FIELDS = ('strong', 'lemma', 'morph')

_FILTER_RE = re.compile(
    r'^(-?)(' + '|'.join(FILTER_FIELDS) + r')\s*:\s*(.*)$', re.IGNORECASE)


class Filter(NamedTuple):
    """One original-language term. `field` is a FILTER_FIELDS member,
    `value` the text after the colon (quotes stripped), `negate` whether
    it was written with a leading '-', `alt` whether a bare OR joins it
    to the filter before it."""
    field: str
    value: str
    negate: bool
    alt: bool = False


def exclusions(query):
    """The query's exclusion terms rewritten as a positive query.

    `-works` → `works`. Needed because an FTS backend cannot answer
    "everything except works" — it has no result set to subtract from —
    but a caller that already HAS one can: an original-language filter
    defines the verses, and `strong:G26 -love` means those verses minus
    the ones whose text says love. Returns '' when the query excludes
    nothing.

    Several exclusions join with **OR**, matching what `build_match`
    already emits for its own `NOT (a OR b)` clause: `-love -charity`
    means "neither", so the set to subtract is every verse carrying
    either. Joining them the default way instead made it an AND — the
    verses carrying BOTH, which on the KJV is almost none, so
    `strong:G26 -love -charity` subtracted nothing and answered with all
    104 verses rather than 2.
    """
    _pos, negatives, _conn = _parse(query or '')
    terms = [(plain if ' ' not in plain and plain != 'OR' else f'"{plain}"')
             + ('*' if fts.endswith('*') else '')
             for fts, plain in negatives]
    return ' OR '.join(terms)


def split_filters(query):
    """Pull the original-language terms out of `query`.

    Returns (filters, rest) — `rest` is the query with those tokens
    removed, ready for `build_match` and the case post-filter, and is ''
    when the query was nothing but filters. A filter with an empty value
    (`strong:`, a half-typed query) is dropped rather than matching
    everything.

    A bare OR between two positive filters marks the second `alt` and is
    not kept in `rest`. Left in, it joined the two filters with AND, so
    `strong:H7965 OR strong:G1515` asked for one word carrying both
    numbers and found none. An OR beside a text term stays in `rest`."""
    filters = []
    kept = []
    after_filter = False  # the last token kept or lifted was a positive filter
    pending_or = False
    for raw in _TOKEN_RE.findall(query or ''):
        if raw == 'OR' and after_filter:
            pending_or = True
            continue
        m = _FILTER_RE.match(raw)
        if not m:
            if pending_or:
                kept.append('OR')
                pending_or = False
            kept.append(raw)
            after_filter = False
            continue
        value = m.group(3).strip()
        if value.startswith('"') and value.endswith('"') and len(value) > 1:
            value = value[1:-1]
        value = value.strip()
        if not value:
            continue
        negate = bool(m.group(1))
        filters.append(Filter(m.group(2).lower(), value, negate,
                              pending_or and not negate))
        if not negate:
            pending_or = False
            after_filter = True
    return filters, ' '.join(kept)
