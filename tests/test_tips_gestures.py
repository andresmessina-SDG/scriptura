"""Tests that keep Tips & Gestures tied to the app it documents.

The Keyboard Shortcuts dialog cannot drift: it reads its accelerators back
from the action map. Nothing registers gestures centrally, so Tips has no such
anchor and it rotted — six of its thirteen rows had become keyboard shortcuts
the shortcuts dialog already stated, while gestures added since went unlisted.

These are the substitute anchor. Pure-Python: the list is data and the
tripwire reads source, so no display is needed.
"""

import ast
import pathlib
import re

import pytest

import onboarding

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Gesture / event-controller construction sites per runtime module. NOT a
#: style rule — a tripwire. When it fails, the app grew or lost a pointer
#: affordance, and the question to answer is whether a reader can find it.
#: Update the number in the same commit that answers it.
#:
#: Most sites are plumbing a reader never thinks about (click-outside-to-close,
#: focus reveals, wheel forwarding) and rightly appear in no list. The ones
#: this list exists to catch are the other kind.
EXPECTED_GESTURE_SITES = {
    # The Voices page. On a quotation: a key controller (Enter opens the
    # reference Tab is on) and a focus controller that lets go of it. On the
    # line of centuries: a click on a mark goes to its writer, and a motion
    # controller gives the hand and the name there; the writers' menu does the
    # same in words. And one that watches for a finger, to keep the voices'
    # buttons shown, which a mouse shows by coming to them. The search: Escape
    # leaves it. Nothing a reader has to be told.
    'catena_reader.py': 5,
    'catena_search.py': 1,
    # A key controller: Delete removes the row the keyboard is on, Ctrl+B
    # closes what it opened, and Escape leaves the page for one bookmark.
    'bookmark_view.py': 1,
    # A key controller on a general book's contents: Right shows a part's
    # sections and Left hides them, as in any tree; the arrow on the row does
    # the same with the mouse.
    'book_contents.py': 1,
    # A key controller on the month of a reading plan: the arrows, Page Up
    # and Page Down move by day, week and month, as on any calendar.
    'plan_view.py': 1,
    # Three key controllers. The window's own: Esc goes back from a hymn to
    # the list and then closes, Ctrl+F returns to the search, the keys every
    # window of the app answers; and on a hymn too long for one screen,
    # Space, Page Down and the arrows turn its pages — what a page-turner
    # pedal sends, and what the page's own edges say. The search field's: Down steps from the
    # field into the list, as in any list with a search above it; and the
    # list's: Up from its first row steps back. And one scroll controller
    # on those edges, so the wheel over one scrolls the page beneath as it
    # would without it. Nothing a
    # reader has to be told, so onboarding.GESTURES is unchanged.
    'hymnal_window.py': 4,
    # One click gesture, plus the two key controllers the study menu's pages
    # need: Right opens a page, Left and Escape come back. Standard menu
    # keys, and the chevron on the row says the page is there — nothing a
    # reader has to be told, so onboarding.GESTURES is unchanged.
    'annotation_dialogs.py': 3,
    # One motion controller, and it is the exit from writing mode (F11): with
    # the header bar gone the window has no close button and nothing to drag
    # by, so the header comes back while the pointer is at the top edge and
    # folds again when it leaves. Not a Tips row — the toast that opens the
    # mode names all three ways out, which is the same bargain the reading
    # mode in the main window strikes.
    #
    # The second is a capture-phase key controller that takes Esc out of
    # writing mode before anything below can close the window on it. A key,
    # and the one the mode's toast already names.
    #
    # The third is the Tag Manager's Esc, which closes it as Esc closes
    # every other window of the app. The convention, not something to teach.
    'annotations_window.py': 3,
    # Two, and they moved here with the editors they belong to. One focus
    # controller, reused across the note, tags, title and body fields,
    # flushing a pending autosave when the reader leaves one — invisible by
    # design and discoverable by nobody, because there is nothing to
    # discover: not having to press Save is the absence of an affordance.
    # The other is the Ctrl+click that follows a reference typed in a
    # journal entry, and that one IS visible — it carries the accent ink and
    # the underline the app uses for every other link — so it teaches itself
    # and needs no Tips row, the same call the genealogy charts got.
    #
    # Two more came with tag completion: a key controller on the tags field
    # (Tab or ↓ takes the first suggestion, Esc dismisses) and a focus
    # controller that closes the list when the field is left. Neither wants a
    # Tips row. The suggestions themselves are VISIBLE the moment you type,
    # and every one of them can be clicked — the keys are the convention a
    # completion list carries everywhere, offered to the hands already on the
    # keyboard, not the only way in.
    #
    # The fifth is a focus controller on the sermon's Series and Part fields:
    # leaving either one re-groups the list, so a sermon just given a series
    # stops sitting under "No series". Nothing to discover — the reader typed
    # the series and the list agrees with them; the controller only decides
    # when, so the rebuild does not fire on every keystroke.
    #
    # The sixth is a focus controller that says the reader is writing:
    # entering the body shows the markdown on the line being written.
    # Nothing to discover — the notation appears where the caret goes,
    # which is the whole point. A click on a reference now opens a card
    # that names the passage and says Ctrl+click goes straight there, so
    # that one teaches itself.
    #
    # The seventh is a focus controller on the title that undoes the
    # select-all an entry does when focus arrives, so the first key typed
    # does not replace the title. Nothing to discover: it removes a trap.
    #
    # The eighth takes Tab inside a table, to move from cell to cell. A key,
    # not a gesture: the Keyboard Shortcuts window lists it under Writing.
    'annotation_editors.py': 8,
    # Scripture in Stone's map: a click on a pin lights its place in the list
    # beside it, and the pin's name shows under the pointer. The list does the
    # same with buttons, so nothing is hidden in the map. The timeline's key
    # controller lets Left and Right go from object to object, as Tab does.
    'archaeology_charts.py': 3,
    # Three left when the map and the timeline did.
    'archaeology_reader.py': 4,
    # The wheel over the chips, and a chip's menu by right-click or a long
    # press: one menu, two ways in.
    'crossref_panel.py': 3,
    # The Creeds: a motion controller on each line that lights its threads
    # while the pointer is on it (seen the moment it happens); a key
    # controller for Up and Down, which walk the lines; and Esc, which puts
    # a line down. The keys cannot be seen, so the page names them in a
    # line under its key, where the reader needs them, not in Tips. The
    # fourth passes a wheel over the Bible strip on to the lines, so the
    # page scrolls wherever the pointer is: nothing to discover.
    'creeds_view.py': 4,
    # The harmony: a key controller for Up and Down, which walk the
    # sections, and Esc, which goes back to the opening. The keys cannot be
    # seen, so the opening names them in its last line, as The Creeds does.
    'harmony_view.py': 2,
    # Click, Tab and Enter follow an article's links, which look like links;
    # the pointer turns to a hand over them.
    'dictionary_view.py': 4,
    # The genealogy charts take a click and a motion controller each. Both
    # are VISIBLE affordances — the cursor becomes a pointer and a tooltip
    # names the target — so they teach themselves and need no Tips row, which
    # is the whole distinction this file's anchor exists to force. The third
    # walks the names with the arrow keys and opens one with Enter; it cannot
    # be seen, so the book's first page says it.
    'genealogy_reader.py': 3,
    # The Family view: on each Bible a motion and a focus controller that
    # light its whole line while the pointer or keyboard is on it (seen the
    # moment it happens), and a key controller for the arrow keys that walk
    # from parent to child. The walk cannot be seen, so the view says it in
    # a line under its switch; being in the view, not in Tips, it is where
    # the reader needs it. The last three zoom the drawing with Ctrl and the
    # wheel or a pinch, as in a reading pane; its two buttons zoom as well.
    'family_view.py': 6,
    # Double-clicking a split-pane divider resets it to its default ratio
    # (50/50 for the main split). Standard desktop split convention; Ctrl+\
    # is already listed in Keyboard Shortcuts.
    'gtk_utils.py': 1,
    # The last two let a mouse's wheel zoom a photograph of Scripture in Stone
    # where the pointer is; the header's buttons zoom as well.
    'imagery_reader.py': 5,
    # A press on a word, its menu by right click and by long press, and the
    # keys that walk the words. The menu is in Tips.
    'interlinear_view.py': 4,
    # Tab and Enter reach the entry's links, as in any text with links; the
    # third is the pointer's shape over one.
    'lexicon_panel.py': 3,
    # The find bar's field takes Shift+Enter for the previous match. A key,
    # not a gesture, and named in the button's tooltip.
    'manuscript_find.py': 1,
    # The Module Manager's Esc for the Bible Family Tree's Card, in the
    # capture phase so it closes the Card before the window. Esc closes the
    # Card in the main window too: the convention, nothing to teach. And a
    # click on the dimmed list closes the side sheet, as any sheet's scrim.
    'module_manager.py': 2,
    # A row's drag and its right click, which opens the menu its button
    # shows; the window's keys; and a dialog's first focus, which is no
    # gesture. The drag has a Presenting row.
    'order_window.py': 4,
    'navigation.py': 1,
    # The hover card hands a press on it to the text beneath: the reader
    # clicked the text, so there is nothing new to learn.
    'pane.py': 15,
    # A card label's double-click look-up, moved out of pane.py with the
    # rest of the peek. Tips already names double-click to look a word up.
    'pane_peek.py': 1,
    # The chapter find bar takes Shift+Enter for the previous match, the same
    # key and tooltip as the manuscript's find bar. A key, not a gesture.
    'pane_search.py': 1,
    # The slide's click and right click, which have a Presenting row, and the
    # keys, which the shortcuts dialog lists.
    'present_room.py': 3,
    # The delivery view's keys: scroll, heading to heading, Esc to leave.
    # Keys, not gestures, and the view's own foot line names them.
    'sermon_delivery.py': 1,
    # Two of them are the mouse's back and forward buttons: invisible, so
    # they have a Reading row.
    'window.py': 11,
    # The seventh editor controller, moved here with the writing page: a
    # focus controller on the title and tags that folds the body's markdown
    # when the reader leaves it. Nothing to discover.
    'writing_page.py': 1,
}

_GESTURE_CALL = re.compile(
    r'^Gtk\.(Gesture|EventController)\w*(\.new)?$')

#: Key names have no business in a gesture list. Anything matching belongs in
#: the Keyboard Shortcuts dialog instead.
_KEY_MENTION = re.compile(
    r'\b(ctrl|control|shift|alt|super|f\d{1,2}|esc|escape|enter|return|tab|'
    r'space|arrow|backspace|delete|home|end|page ?up|page ?down|keys?)\b',
    re.IGNORECASE)


def _gesture_sites(path: pathlib.Path) -> int:
    """Count constructions of a GTK gesture or event controller in one file.

    Counted from the parse tree rather than by grepping, so a call split
    across lines counts once and a mention inside a comment or docstring
    counts not at all."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    return sum(1 for node in ast.walk(tree)
               if isinstance(node, ast.Call)
               and _GESTURE_CALL.match(ast.unparse(node.func)))


def _runtime_modules():
    return sorted(p for p in REPO_ROOT.glob('*.py'))


def _rows():
    for section, rows in onboarding.GESTURES:
        for gesture, result in rows:
            yield section, gesture, result


def test_the_app_has_not_grown_a_gesture_tips_ignores():
    """The anchor. Any change to the app's pointer surface fails here, so
    Tips gets reconsidered instead of quietly falling behind."""
    actual = {p.name: n for p in _runtime_modules()
              if (n := _gesture_sites(p))}
    assert actual == EXPECTED_GESTURE_SITES, (
        'the app\'s gesture surface changed.\n'
        'Decide whether a reader can discover what changed, update '
        'onboarding.GESTURES if not, then correct EXPECTED_GESTURE_SITES '
        'in this file.')


@pytest.mark.parametrize('section,gesture,result', list(_rows()),
                         ids=[g for _s, g, _r in _rows()])
def test_no_row_teaches_a_keystroke(section, gesture, result):
    """Keys live in the Keyboard Shortcuts dialog, which builds itself from
    the action map. A key restated here is a second copy that nothing keeps
    honest — which is exactly how the old Presentation section went stale."""
    for text in (gesture, result):
        assert not _KEY_MENTION.search(text), (
            f'{section!r} row names a key: {text!r}. '
            'Put it in _SHORTCUT_SECTIONS instead.')


def test_no_gesture_is_listed_twice():
    gestures = [g for _s, g, _r in _rows()]
    assert len(gestures) == len(set(gestures))


def test_every_section_has_rows():
    for section, rows in onboarding.GESTURES:
        assert rows, f'{section!r} is empty'


def test_the_presentation_section_is_gone():
    """It held six rows, all of them keyboard shortcuts already stated in the
    shortcuts dialog — nearly half the reference restating another one."""
    assert 'Presentation' not in [s for s, _rows in onboarding.GESTURES]
