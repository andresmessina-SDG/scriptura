"""Literal, cancellable general-book search; no GTK calls on the worker."""
import html
import re
from typing import Any

import genbooks
from book_notes import prepare_notes


_AUTO_MOD_RE = re.compile(r'<note\b[^>]*>\s*Auto-modernized\s*</note>', re.I)
_HI_NOTE_RE = re.compile(r'<hi\b[^>]*n="note"[^>]*>.*?</hi>', re.S)
_BLOCK_BREAK_RE = re.compile(r'</(?:p|title|h[1-6]|li|item|row|cell|l)>|<br\s*/?>', re.I)
_TAG_RE = re.compile(r'<[^>]*>')
#: Typed and printed quotation marks, made one. Each is one character, so a
#: place in the folded text is the same place in the text.
_QUOTES = str.maketrans('‘’ʼ“”„', '\'\'\'"""')


def fold_quotes(text):
    return text.translate(_QUOTES)


def plain_text(raw):
    if '<' in raw:
        if '<note' in raw or '<Note' in raw or '<NOTE' in raw:
            raw = _AUTO_MOD_RE.sub('', raw)
        if 'n="note"' in raw:
            raw = _HI_NOTE_RE.sub('', raw)
        raw = _BLOCK_BREAK_RE.sub(' ', raw)
        raw = _TAG_RE.sub('', raw)
    if '&' in raw:
        raw = html.unescape(raw)
    return ' '.join(raw.split())


def search_book(module, query, case_sensitive, task, limit=None):
    from book_markup import leaf_of, section_title
    from genbook_reader import _strip_restated_title
    query = fold_quotes(' '.join(query.split()))
    if len(query) < 2:
        return [], 0, 0
    pattern = re.compile(re.escape(query), 0 if case_sensitive else re.I)
    hits: list[Any] = []
    sections, total = 0, 0
    for path, _label, _depth in genbooks.list_genbook_entries(module):
        if not task.is_current():
            break
        label, raw = section_title(path, genbooks.load_genbook_entry(module, path))
        raw, _notes = prepare_notes(raw)
        text = label + ' ' + plain_text(_strip_restated_title(raw, leaf_of(path)))
        folded = fold_quotes(text)
        first = pattern.search(folded)
        if first is None:
            continue
        count = 1 + sum(1 for _ in pattern.finditer(folded, first.end()))
        total += count
        sections += 1
        if limit is None or len(hits) < limit:
            start, end = max(0, first.start()-55), min(len(text), first.end()+100)
            snippet = ('…' if start else '') + text[start:end] + ('…' if end<len(text) else '')
            hits.append((path, label, count, snippet))
    return hits, sections, total
