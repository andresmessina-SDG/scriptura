"""A broad `except` may keep the app running, but it must say so. One that
says nothing hid real faults: an empty page, and no line in the log."""

import ast
import logging
import pathlib

import pytest

import sword_bridge

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Where silence is right: the error goes to the reader or the caller, or the
#: code tries one way after another and a miss is the normal answer.
ALLOWED = {
    ('annotations_window', '_on_export_finish'),
    ('family_read', 'fetch'),
    ('genbooks', '_depth'),
    ('genbooks', '_genbook_tree_key'),
    ('genbooks', '_label_of'),
    ('genbooks', '_mod_path'),
    ('genbooks', '_path_of'),
    ('genbooks', 'list_genbook_entries'),
    ('hymnal_window', '_apply_appearance'),
    ('i18n', '_catalogue'),
    ('main', '_setup_gettext'),
    ('module_picker', '_do_remove'),
    ('pane', '_cancel_all_flashes'),
    ('search_provider', '_on_call'),
    # These keep the last error and log it once, after the loop.
    ('sword_bridge', '_load_chapter_for_index'),
    ('sword_bridge', 'chapter_in_index'),
    ('sword_bridge', 'load_chapter'),
}


def _silent(tree, owner=''):
    for node in ast.iter_child_nodes(tree):
        name = node.name if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
        if isinstance(node, ast.ExceptHandler) and (
                node.type is None or ast.unparse(node.type)
                in ('Exception', 'BaseException')):
            body = ast.unparse(node)
            if 'raise' not in body and '_log' not in body \
                    and 'getLogger' not in body:
                yield name
        yield from _silent(node, name)


def test_a_broad_except_says_what_it_caught():
    found = {(path.stem, name) for path in ROOT.glob('*.py')
             for name in _silent(ast.parse(path.read_text('utf-8')))}
    assert found <= ALLOWED, sorted(found - ALLOWED)
    assert ALLOWED <= found, sorted(ALLOWED - found)


class _BadVerses:
    """A module whose verses raise from the third on."""

    def __init__(self):
        self.verse = 0

    def getConfigEntry(self, _name):
        return None

    def setKey(self, key):
        self.verse = key.getVerse()

    def renderText(self):
        if self.verse > 2:
            raise RuntimeError('bad block')
        return f'verse {self.verse}'


@pytest.fixture
def records():
    seen = []

    class _Keep(logging.Handler):
        def emit(self, record):
            seen.append(record)

    handler = _Keep()
    log = logging.getLogger('scriptura.sword')
    log.addHandler(handler)
    yield seen
    log.removeHandler(handler)


def test_a_chapter_with_bad_verses_logs_once(monkeypatch, records):
    mod = _BadVerses()
    monkeypatch.setattr(sword_bridge, 'mgr', lambda: type(
        'Mgr', (), {'getModule': lambda self, _name: mod})())
    monkeypatch.setattr(sword_bridge, 'chapter_lines', lambda *_a: None)
    verses = sword_bridge._load_chapter_for_index('Bad', 'Genesis', 1)
    assert [v for v, _t in verses] == [1, 2]
    assert len(records) == 1
    line = records[0].getMessage()
    assert 'Genesis 1' in line and 'Bad' in line and 'bad block' in line
