"""pane_content.py — per-mode content strategies for BiblePane.

The already-separate reader modes (imagery, catena, archaeology, genealogy,
the Family Tree, The Creeds, the harmony, interlinear, dictionaries) each render into their own
content-stack child and answer the
same handful of questions the pane's render path asks: which stack child to
show, how to render the current position, how to react to a verse broadcast
from a partnered pane, and how to apply the reading font size. The pane used
to branch on `_is_<mode>` flags at each of those sites.

Each mode is now a `PaneContent` bound to the registry key
`content.type_key()` returns, so the pane resolves one object and calls it
instead of re-deriving the mode at every site. Each strategy holds a
back-reference to the owning pane (the Step-1 collaborator pattern): the
render bodies read the pane's position state and drive the pane's reader
verbatim, so behaviour is unchanged by the move.

Genbook and the Bible/devotional core still render into the shared text
view and stay inline in the pane (STRUCTURAL_ANALYSIS.md Step 2, 8c).
"""

import content
import sword_bridge


def reading_module(pane, book=None) -> str:
    """The Bible a page of its own reads its verses in: the one beside the
    page, else the one its pane showed before, else the first Bible there
    is. A page that needs `book` passes over a Bible without it."""
    def reads(name):
        return bool(name) and content.is_text_bible(name) and (
            book is None or sword_bridge.module_has_book(name, book))

    root = pane.get_root() if pane is not None else None
    for other in (getattr(root, 'pane1', None), getattr(root, 'pane2', None)):
        if (other is not None and other is not pane and other.get_visible()
                and reads(other.module)):
            return str(other.module)
    came = getattr(pane, '_came_from', None)
    if reads(came):
        return str(came)
    first = getattr(root, '_first_bible_module', None)
    name = (first() if first is not None else None) or 'KJV'
    if book is None or reads(name):
        return name
    return next(filter(reads, content.readable_module_names()), 'KJV')


class PaneContent:
    """One pane content mode that renders into its own content-stack child."""

    #: Name of the content-stack child this mode renders into.
    stack_child = 'text'

    def __init__(self, pane) -> None:
        self._pane = pane

    def render(self) -> None:
        """Render the current book/chapter/verse position."""
        raise NotImplementedError

    def on_verse(self, verse_num: int) -> None:
        """React to a verse broadcast from a partnered pane. The card views
        follow the broadcast verse; the default records it and re-renders."""
        self._pane._selected_verse = verse_num
        self.render()

    def apply_font_size(self, pt: int) -> None:
        """Match the pane's reading font size. Default: nothing to scale."""


class ImageryContent(PaneContent):
    stack_child = 'imagery'

    def render(self) -> None:
        p = self._pane
        p._imagery.render_for(p.book, p.chapter, p._selected_verse or 1)


class CatenaContent(PaneContent):
    stack_child = 'catena'

    def render(self) -> None:
        p = self._pane
        p._catena.render_for(p.book, p.chapter, p._selected_verse or 1)

    def apply_font_size(self, pt: int) -> None:
        self._pane._catena.apply_font_size(pt)


class InterlinearContent(PaneContent):
    stack_child = 'interlinear'

    def render(self) -> None:
        p = self._pane
        p._interlinear.render_for(
            p.module, p.book, p.chapter, p._selected_verse or 1)

    def on_verse(self, verse_num: int) -> None:
        # Lighter than a full re-render: just move the selection highlight.
        p = self._pane
        p._selected_verse = verse_num
        p._interlinear.select_verse(verse_num)

    def apply_font_size(self, pt: int) -> None:
        self._pane._interlinear.apply_font_size(pt)


class ArchaeologyContent(PaneContent):
    stack_child = 'archaeology'

    def render(self) -> None:
        self._pane._archaeology.render()

    def on_verse(self, verse_num: int) -> None:
        return  # standalone document — not verse-keyed

    def apply_font_size(self, pt: int) -> None:
        self._pane._archaeology.apply_font_size(pt)


class GenealogyContent(PaneContent):
    stack_child = 'genealogy'

    def render(self) -> None:
        self._pane._genealogy.render()

    def on_verse(self, verse_num: int) -> None:
        return  # standalone document — not verse-keyed

    def apply_font_size(self, pt: int) -> None:
        self._pane._genealogy.apply_font_size(pt)


class FamilyContent(PaneContent):
    stack_child = 'family'

    def render(self) -> None:
        self._pane._family_tree.render()

    def on_verse(self, verse_num: int) -> None:
        # A verse clicked or stepped to in the Bible beside it: Read goes
        # there, whether or not it is the view showing.
        self._pane._family_tree.read.follow_reading()


class CreedsContent(PaneContent):
    stack_child = 'creeds'

    def render(self) -> None:
        self._pane._creeds.render()

    def on_verse(self, verse_num: int) -> None:
        return  # standalone document — not verse-keyed

    def apply_font_size(self, pt: int) -> None:
        self._pane._creeds.apply_font_size(pt)


class HarmonyContent(PaneContent):
    stack_child = 'harmony'

    def render(self) -> None:
        self._pane._harmony.render()

    def on_verse(self, verse_num: int) -> None:
        return  # standalone document — not verse-keyed


class DictionaryContent(PaneContent):
    stack_child = 'dictionary'

    def render(self) -> None:
        self._pane._dictionary.render()

    def on_verse(self, verse_num: int) -> None:
        return  # keyed on words — not verse-keyed


class _TextContent(PaneContent):
    """A mode that renders into the shared text view. A verse broadcast runs
    the pane's text-path; modes without matching verse tags (devotionals,
    generic books) harmlessly find none. Font scaling is the text view's
    (via the pane's font CSS), so these don't override apply_font_size."""

    stack_child = 'text'

    def on_verse(self, verse_num: int) -> None:
        self._pane._broadcast_verse_to_text(verse_num)


class BibleContent(_TextContent):
    def render(self) -> None:
        self._pane._render_bible_chapter()


class DevotionalContent(_TextContent):
    def render(self) -> None:
        self._pane._fetch_and_render_devotional()


class GenbookContent(_TextContent):
    def render(self) -> None:
        self._pane._genbook.fetch_and_render()


class UnsupportedContent(_TextContent):
    def render(self) -> None:
        # A Strong's lexicon: the lexicon panel owns those; the pane shows
        # a placeholder.
        self._pane._display_unsupported_module()


def build(pane) -> dict:
    """The registry-keyed card-mode strategies for a pane, one per already-
    separate reader mode. Keyed to match `content.type_key()`; also the set
    apply_font_size iterates."""
    return {
        'imagery': ImageryContent(pane),
        'catena': CatenaContent(pane),
        'archaeology': ArchaeologyContent(pane),
        'genealogy': GenealogyContent(pane),
        'family': FamilyContent(pane),
        'creeds': CreedsContent(pane),
        'harmony': HarmonyContent(pane),
        'interlinear': InterlinearContent(pane),
        'dictionary': DictionaryContent(pane),
    }


def build_text(pane) -> dict:
    """The text-view content strategies (Bible/commentary core, devotional,
    generic book, unsupported placeholder). Not registry-keyed: which one a
    module uses depends on the pane's finer mode flags, resolved in
    BiblePane._compute_module_flags."""
    return {
        'bible': BibleContent(pane),
        'devotional': DevotionalContent(pane),
        'genbook': GenbookContent(pane),
        'unsupported': UnsupportedContent(pane),
    }
