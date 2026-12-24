"""The reading text view and everything painted over it.

`BibleTextView` draws its own decorations — highlight bands, search and
flash cues, underlines, the sense-unit rule and the focus veil — through
GtkTextView's `snapshot_layer` hook rather than through tag properties.
The reasons are recorded on the class; the short version is that a tag
background hugs each line's own metrics (so the verse-1 drop cap and the
superscript verse numbers gave uneven bands), and that recolouring text
via a tag applied after layout desyncs from GtkTextView's cached glyph
rendering.

What each decoration is, which layer it paints on, which tag marks its
range and what switches it on is declared once in `_DECORATIONS`, so a new
mark is an entry in that list rather than another branch inside
`_draw_highlights`.

Nothing here imports `pane` — the paint layer is a leaf, which is what
keeps `pane` free to import it at module level.
"""
import logging
from typing import Any

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gdk, GLib, Gsk, Graphene, Pango

from gtk_utils import iter_at_location

_log = logging.getLogger('scriptura.pane')


def _visible_lines(view, vr):
    """The first and last buffer lines the viewport shows.

    `get_line_at_y`, never `get_iter_at_location`. Both are called from
    inside `snapshot`, and `get_iter_at_location` maps an X coordinate to a
    byte index WITHIN the line it lands on — a step this code has no use for,
    since it wants the line and passes x=0. That step is also what crashed
    the app: navigating to a shorter chapter while the reading view had
    focus left the visible rect reaching past the end of the new text, and
    GTK aborted the process from inside its own paint —

        Gtk-ERROR: Byte index 1435 is off the end of the line
        #4  iter_set_from_byte_offset
        #5  gtk_text_iter_set_visible_line_index
        #7  gtk_text_layout_get_iter_at_position
        #8  gtk_text_view_get_iter_at_location   ← ours
        #19 draw_text                            ← inside GtkTextView's paint

    `get_line_at_y` answers with the line and asks nothing about X, so the
    aborting path is not reached. The pointer-driven callers elsewhere do
    want a character and are not called during a paint; they keep what they
    have.
    """
    lo, _top = view.get_line_at_y(vr.y)
    hi, _bot = view.get_line_at_y(vr.y + vr.height)
    hi.forward_line()
    return lo, hi


def heading_line(buf, start):
    """The start of the section heading above `start`, or None if there is
    none.

    Walks back one paragraph from a unit's first verse, past the blank line
    the heading is separated by. A heading is recognised by what it LACKS:
    every verse paragraph opens under a `vnum_` tag and nothing else in the
    reading text does. Modules that carry no headings (KJV, ASV, the
    Vulgate) answer None, and the veil then starts at the verse itself.
    """
    # A unit that begins mid-paragraph has no heading of its own. Without
    # this the walk left the unit's own line and found the paragraph's — in
    # continuous prose, the CHAPTER TITLE a dozen lines above — and the veil
    # then took that as its top edge. `_veil` draws nothing when its bottom
    # is above its top, so every verse between the title and the unit stayed
    # lit: the veil only ever dimmed BELOW. Verse 1 of a chapter starts its
    # line and keeps its heading, which is the case this was written for.
    if not start.starts_line():
        return None
    line = start.copy()
    line.set_line_offset(0)
    for _ in range(3):
        if not line.backward_line():
            return None
        end = line.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        if not buf.get_text(line, end, False).strip():
            continue              # the blank line between heading and verse
        for tag in line.get_tags():
            if (tag.get_property('name') or '').startswith('vnum_'):
                return None       # a verse: this unit opens with no heading
        return line
    return None


def _text_colour(view):
    return view.get_color()


def _themed(view, dark, light):
    col = Gdk.RGBA()
    col.parse(dark if Adw.StyleManager.get_default().get_dark() else light)
    return col


def _lexicon_colour(view):
    return _themed(view, view._LEX_COLOR_DARK, view._LEX_COLOR_LIGHT)


def _unit_rule_colour(view):
    return _themed(view, view._UNIT_RULE_DARK, view._UNIT_RULE_LIGHT)


def _veil_colour(view):
    col = Gdk.RGBA()
    if not col.parse(view._focus_paper or '#ffffff'):
        return None
    col.alpha = view._focus_dim
    return col


def _passage_veil_colour(view):
    col = Gdk.RGBA()
    if not col.parse(getattr(view, '_focus_paper', None) or '#ffffff'):
        return None
    col.alpha = view.PASSAGE_DIM
    return col


class _Decoration:
    """One mark painted over the reading text.

    Declares the layer it draws on, the tag whose ranges it follows, how it
    is drawn and what switches it on — so a new mark is an entry in
    `_DECORATIONS` rather than another branch inside `_draw_highlights`.

    `colour` is a callable of the view (not a constant) because the sources
    genuinely differ: a fixed cue colour, the view's own text colour, or the
    current theme's accent.
    """

    __slots__ = ('name', 'layer', 'tag', 'style', 'colour', 'enabled')

    def __init__(self, name, layer, tag, style, colour, enabled=None):
        self.name = name
        self.layer = layer
        self.tag = tag
        self.style = style
        self.colour = colour
        self.enabled = enabled

    def on(self, view):
        return self.enabled is None or bool(self.enabled(view))


def _flash_colour(view):
    """The navigation flash's band, scaled by how far it has faded."""
    return (f'rgba({view._FLASH_RGB},'
            f'{view._FLASH_ALPHA * view._flash_fade:.3f})')


_BELOW = Gtk.TextViewLayer.BELOW_TEXT
_ABOVE = Gtk.TextViewLayer.ABOVE_TEXT

#: Every decoration, in paint order — bottom of the stack first, so each
#: stays visible over the ones below it (a search hit on a highlighted
#: verse, a navigation flash on either).
_DECORATIONS = (
    # The user's own highlights: a family of `hl_bg_<hex>` tags carrying
    # their colour in the name, so this entry has no single tag or colour.
    _Decoration('verse highlights', _BELOW, None, 'highlights', None),
    _Decoration('search match', _BELOW, '_search_hl', 'band',
                lambda v: v._SEARCH_COLOR),
    _Decoration('search match (current)', _BELOW, '_search_hl_cur', 'band',
                lambda v: v._SEARCH_CUR_COLOR),
    _Decoration('navigation flash', _BELOW, '_flash', 'band',
                _flash_colour),
    _Decoration('annotation underline', _BELOW, '_ul_text', 'underline',
                _text_colour),
    # The rule and the veil share `_cur_unit` — either can run without the
    # other, so both ask their own setting rather than the tag's presence.
    #
    # `_cur_unit` wakes the paint pass like any other decoration. It did not
    # until 2026-07-31, and the rule was therefore invisible on a chapter
    # carrying no highlight, search, flash, annotation or hover tag — the
    # tags that woke it are all created on demand, and a pane that has not
    # yet searched or flashed a verse has none of them. Measured on a clean
    # chapter: 0 rule pixels before, 70 after. The veil paints on the other
    # layer and was never affected, so the two disagreed about a unit they
    # read from the same tag.
    _Decoration('sense-unit rule', _BELOW, '_cur_unit', 'rule',
                _unit_rule_colour,
                enabled=lambda v: getattr(v, '_show_unit_rule', False)),
    _Decoration('lexicon hover', _BELOW, '_strg_hover', 'dotted',
                _lexicon_colour),
    # The fourfold sign beside a verse where a section of the Gospel
    # harmony begins: in the left margin, left of the sense-unit rule, so
    # it never moves the text. Off until the reader turns it on.
    _Decoration('harmony sign', _BELOW, '_harmony_sign', 'sign',
                _text_colour,
                enabled=lambda v: getattr(v, '_show_harmony', False)),
    # A plan passage, lit while a reading plan's day is read, quiets the rest
    # of the chapter as the focus veil does; while one is lit, the unit's
    # veil stands down rather than quieting the passage's own verses too.
    _Decoration('focus veil', _ABOVE, '_cur_unit', 'veil', _veil_colour,
                enabled=lambda v: (bool(getattr(v, '_focus_dim', 0.0))
                                   and not getattr(v, '_passage_lit', False))),
    _Decoration('plan passage veil', _ABOVE, '_plan_passage', 'passage',
                _passage_veil_colour,
                enabled=lambda v: getattr(v, '_passage_lit', False)),
)


class BibleTextView(Gtk.TextView):
    """TextView that paints verse highlights itself, as bands of a uniform
    height, instead of relying on tag backgrounds.

    A tag background hugs each line's run/line metrics, so the enlarged
    verse-1 drop cap (which makes its wrapped line ~2× taller) and the small
    superscript verse numbers (shorter runs) produced uneven block heights and
    notches. Drawing the band ourselves decouples its height from the line:
    every line of a highlight gets `body_height + 2·pad`. GTK lays text at the
    line-box top with the line-height leading added below, so the band is
    anchored to the line top — uniform regardless of line spacing — letting the
    drop cap rise above it and the numbers sit flush. Highlights are marked by
    zero-visual `hl_bg_<hex>` tags (applied in BiblePane._apply_anno_tags); we
    read their ranges and colors here. Drawn before the text (chained super),
    and the `.bible-view` background is transparent, so the band sits behind
    the glyphs.
    """

    __gtype_name__ = 'BibleTextView'

    _HL_PAD = 2
    _HL_RADIUS = 6   # softly-rounded band corners (band height ~ body + 4px)
    # Transient cues (search match, navigation flash) are painted as bands
    # only — they carry NO text-foreground tag. Recolouring the text via a tag
    # applied/removed after the initial layout desyncs from this custom band
    # paint (GtkTextView keeps a cached glyph rendering that a bare queue_draw
    # doesn't revalidate), which showed up as light-on-light during a flash and
    # black-on-dark after it. So instead the band is a *translucent,
    # mid-luminance* colour: it tints visibly while leaving the reading text
    # legible whatever its colour — light text in dark mode, dark text in light
    # mode, and the black text of a user highlight a flash happens to land on.
    # Current sense-unit rule: quiet enough to sit in the periphery, since
    # it moves as the reader scrolls and must never pull the eye off the
    # text (GUIDANCE §9 calm technology).
    _UNIT_RULE_WIDTH = 2.0
    _UNIT_RULE_INSET = 14.0
    _UNIT_RULE_LIGHT = 'rgba(176,118,44,0.42)'
    _UNIT_RULE_DARK = 'rgba(214,150,54,0.36)'
    _SEARCH_COLOR = 'rgba(214,150,40,0.40)'   # amber, search matches
    # The find bar's *current* match — same amber hue, near-opaque so it reads
    # as "you are here" against the soft bands on the other matches (Safari's
    # yellow-all / orange-current split, kept in one colour family).
    _SEARCH_CUR_COLOR = 'rgba(224,150,36,0.85)'
    _FLASH_RGB = '232,120,32'                 # orange, navigation flash
    _FLASH_ALPHA = 0.44
    # How far the flash has faded: 1 while it holds, down to 0 as it leaves.
    _flash_fade = 1.0
    # Paper over all the text while the opening scroll is still to land.
    _blank = False
    # A plan passage is lit (pane.set_lit_passage), and how strongly the rest
    # of its chapter is quieted: the focus veil's strength, his 0.55.
    _passage_lit = False
    PASSAGE_DIM = 0.55
    # Annotation + lexicon underlines are painted (not Pango underlines) so they
    # stay uniform under the 200% verse-1 drop cap. Thickness, and the muted
    # accent of the hover/lexicon dotted underline (per theme).
    _UL_THICK = 1.5
    _LEX_COLOR_DARK = '#7fa3c1'
    _LEX_COLOR_LIGHT = '#5a7fa3'

    def get_iter_at_location(self, x, y):
        """GTK's, minus the abort on a hidden-text line's bottom spacing."""
        return iter_at_location(self, x, y)

    def get_iter_location(self, it):
        """Where GTK draws the character at `it`, hidden text allowed for.

        GTK 4 answers this from the character's byte index in the buffer
        line, and looks that index up in a layout that leaves hidden text
        out. So every character after a hidden footnote marker is reported
        where a later character is drawn: one letter late per marker before
        it in the paragraph. Measured on John 3 with footnotes off, 2,572 of
        3,188 characters came back wrong, and an underline on verse 16 began
        at "God" and ran on under the number 17.

        The cursor position takes the hidden text out, and was right for
        every character tested with footnotes off and on. The two agree to
        the pixel wherever nothing is hidden, so GTK's own answer stands
        there, quirks and all, and the cursor's replaces it only where they
        part.
        """
        rect = Gtk.TextView.get_iter_location(self, it)
        # The band painter asks this once per character; with nothing hidden
        # a second lookup would only add to its cost.
        if self._hides is None:
            self._hides = self._find_hidden()
        if not self._hides:
            return rect
        strong = self._cursor(it)
        # Rounding alone parts them by a pixel, or two in height where a
        # raised verse number shares the line; a hidden marker moves the
        # answer a whole letter or more.
        if abs(rect.x - strong.x) <= 1 and abs(rect.y - strong.y) <= 2:
            return rect
        rect.x, rect.y, rect.height = strong.x, strong.y, strong.height
        nxt = it.copy()
        if nxt.forward_cursor_position():
            after = self._cursor(nxt)
            if after.y == strong.y and after.x >= strong.x:
                rect.width = after.x - strong.x
        return rect

    #: Whether any tag hides text; None until worked out, and again after a
    #: tag is added or changed.
    _hides = None
    #: Cursor positions by offset, kept only while one paint is measuring:
    #: the painter walks a line character by character, and each step's
    #: right edge is the next step's left.
    _cursor_memo: dict[Any, Any] | None = None
    _paint_failed = False

    def _find_hidden(self):
        table = self.get_buffer().get_tag_table()
        if not getattr(self, '_hides_watched', False):
            self._hides_watched = True
            for signal in ('tag-added', 'tag-changed'):
                table.connect(signal, self._forget_hidden)
        hidden = []
        table.foreach(
            lambda t, _d: hidden.append(t)
            if t.get_property('invisible') else None, None)
        return bool(hidden)

    def _forget_hidden(self, *_args):
        self._hides = None
        self._sign_memo = None

    def _cursor(self, it):
        memo = self._cursor_memo
        if memo is None:
            return self.get_cursor_locations(it)[0]
        key = it.get_offset()
        rect = memo.get(key)
        if rect is None:
            rect = memo[key] = self.get_cursor_locations(it)[0]
        return rect

    def do_snapshot_layer(self, layer, snapshot):
        # Paint our bands/underlines via GtkTextView's BELOW_TEXT hook rather
        # than overriding do_snapshot. Overriding do_snapshot breaks the view's
        # internal scroll/viewport pipeline — it leaves stale glyph "trails"
        # while scrolling under stricter GTK backends (e.g. the Flatpak
        # runtime). snapshot_layer is the supported extension point and draws
        # in buffer coordinate space, so no buffer_to_window_coords is needed.
        if layer == _BELOW:
            self._cursor_memo = {}
            try:
                self._draw_highlights(snapshot)
            except Exception:
                if not self._paint_failed:       # once, not at every frame
                    self._paint_failed = True
                    _log.exception('painting failed')
                pass  # never let a paint glitch blank the reading view
            finally:
                self._cursor_memo = None
        elif layer == _ABOVE:
            try:
                self._draw_above(snapshot)
            except Exception:
                if not self._paint_failed:       # once, not at every frame
                    self._paint_failed = True
                    _log.exception('painting failed')

    def _draw_above(self, snapshot):
        """The decorations that paint over the text rather than under it."""
        if self._blank:
            self._draw_blank(snapshot)
            return
        table = self.get_buffer().get_tag_table()
        for dec in _DECORATIONS:
            if dec.layer != _ABOVE or not dec.on(self):
                continue
            tag = table.lookup(dec.tag)
            if tag is None:
                continue
            colour = dec.colour(self)
            if colour is None:
                continue
            if dec.style == 'veil':
                self._draw_focus_veil(snapshot, tag, colour)
            elif dec.style == 'passage':
                self._draw_passage_veil(snapshot, tag, colour)

    def _metrics(self):
        m = self.get_pango_context().get_metrics(None, None)
        return m.get_ascent() / Pango.SCALE, m.get_descent() / Pango.SCALE

    def _hl_tags(self):
        out = []
        table = self.get_buffer().get_tag_table()
        def collect(t, _d):
            name = t.get_property('name') or ''
            if name.startswith('hl_bg_'):
                out.append((t, name[len('hl_bg_'):]))
        table.foreach(collect, None)
        return out

    # A fresh render leaves GtkTextView's layout still moving: heights and
    # wrap points settle over the frames — and, measured on a cold start, over
    # the whole first second — after the first paint. The bands are measured
    # from that layout, so ones painted before it settles land beside the text
    # they belong to, and nothing invalidates the view when it does settle: on
    # a cold start they stayed wrong until the pointer entered the pane and
    # something else asked for a redraw. So the view watches its own
    # measurements after a layout change, paints nothing while they are still
    # moving, and asks for the frame that paints them itself.
    _SETTLE_MS = 33                  # about two frames
    _SETTLE_WINDOW_US = 3_000_000    # how long to keep watching after a move
    _SETTLE_MAX_TICKS = 300          # a layout that never holds still stops here

    def _layout_stamp(self):
        """What the bands are measured against, as one comparable value.

        Scroll is deliberately not in it: `snapshot_layer` draws in buffer
        coordinates, so scrolling moves every band without changing a number
        here, and a stamp that followed the scroll would put a timer on the
        frame clock for every frame of every scroll.
        """
        buf = self.get_buffer()
        # The last line and one in the middle: the end alone would miss a
        # reflow that moved text about without changing the document's
        # height, and a band lands beside its text either way.
        mid = buf.get_iter_at_line(buf.get_line_count() // 2)[1]
        return (self.get_width(), self.get_left_margin(),
                self.get_right_margin(), buf.get_char_count(),
                self.get_line_yrange(mid),
                self.get_line_yrange(buf.get_end_iter()),
                self._metrics())

    def _layout_settled(self):
        """Whether this frame may paint — and arm the watch if it may not.

        A frame is trusted once the measurements have held still since they
        were last read. The first frame after a render therefore paints no
        bands at all; the watch asks for the next one, about two frames
        later, which does. A wrong band is a defect; a highlight arriving a
        frame after its text is not.
        """
        stamp = self._layout_stamp()
        settled = stamp == getattr(self, '_stamp', None)
        self._stamp = stamp
        if not settled:
            self._settle_until = (GLib.get_monotonic_time()
                                  + self._SETTLE_WINDOW_US)
            self._settle_ticks = 0
            if getattr(self, '_settle_id', None) is None:
                self._settle_id = GLib.timeout_add(self._SETTLE_MS,
                                                   self._settle_tick)
        else:
            self._drawn_stamp = stamp
        return settled

    def _settle_tick(self):
        """One look at the layout, off the frame clock.

        Asks for a redraw whenever what is on screen was drawn against
        different measurements than the ones now in force — which covers
        both the move that has just happened and the frame this watch
        skipped. The window is generous because the layout was measured
        still moving a second after a cold start; it closes on its own, and
        `_SETTLE_MAX_TICKS` ends a layout that somehow never holds still
        rather than leaving a 30fps loop behind.
        """
        stamp = self._layout_stamp()
        if stamp != self._stamp:
            self._stamp = stamp
            self._settle_until = (GLib.get_monotonic_time()
                                  + self._SETTLE_WINDOW_US)
        if stamp != getattr(self, '_drawn_stamp', None):
            self.queue_draw()
        self._settle_ticks += 1
        if (GLib.get_monotonic_time() >= self._settle_until
                or self._settle_ticks >= self._SETTLE_MAX_TICKS):
            self._settle_id = None
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def do_unrealize(self):
        sid = getattr(self, '_settle_id', None)
        if sid is not None:
            GLib.source_remove(sid)
            self._settle_id = None
        Gtk.TextView.do_unrealize(self)

    def _draw_highlights(self, snapshot):
        buf = self.get_buffer()
        table = buf.get_tag_table()
        hl_tags = self._hl_tags()
        below = [d for d in _DECORATIONS if d.layer == _BELOW]
        # Nothing to paint unless some waking decoration is actually present.
        # The highlight family counts as present when any hl_bg_ tag exists.
        if not any(bool(hl_tags) if d.style == 'highlights'
                   else table.lookup(d.tag) is not None
                   for d in below):
            return
        if not self._layout_settled():
            return
        vr = self.get_visible_rect()
        lo, hi = _visible_lines(self, vr)
        asc, desc = self._metrics()
        for dec in below:
            if not dec.on(self):
                continue
            if dec.style == 'highlights':
                for tag, hexcol in hl_tags:
                    self._draw_tag_layer(snapshot, buf, tag, hexcol,
                                         lo, hi, asc, desc)
                continue
            tag = table.lookup(dec.tag)
            if tag is None:
                continue
            colour = dec.colour(self)
            if colour is None:
                continue
            if dec.style == 'band':
                self._draw_tag_layer(snapshot, buf, tag, colour,
                                     lo, hi, asc, desc)
            elif dec.style in ('underline', 'dotted'):
                # Painted rather than Pango underlines so they stay uniform
                # under the 200% verse-1 drop cap.
                for s, e in self._tag_ranges(buf, tag, lo, hi):
                    self._draw_band(snapshot, s, e, colour, asc, desc,
                                    underline=True,
                                    dotted=dec.style == 'dotted')
            elif dec.style == 'rule':
                self._draw_unit_rule(snapshot, buf, tag, lo, hi, colour)
            elif dec.style == 'sign':
                self._draw_harmony_signs(snapshot, lo, hi, colour)

    def set_flash_fade(self, fade):
        """Scale the navigation flash's band, 1 (full) to 0 (gone). Paint
        only: the `_flash` tag stays until the pane takes it off."""
        self._flash_fade = float(fade)
        self.queue_draw()

    def set_unit_rule(self, enabled):
        """Whether to draw the margin rule beside the current unit. Asked
        separately from the tag, which the focus veil also reads."""
        self._show_unit_rule = bool(enabled)
        self.queue_draw()

    def set_harmony(self, enabled):
        """Whether to draw the Gospel harmony's signs in the margin. Paint
        only: the signs are found when the chapter renders."""
        self._show_harmony = bool(enabled)
        self.queue_draw()

    def set_harmony_signs(self, signs):
        """The rendered chapter's signs: [(mark, section, told, here)] —
        the verse's start, the section id, which Gospels tell it, and which
        of the four is being read."""
        self._harmony_signs = signs
        self._sign_memo = None

    #: The signs' places, and the layout they were measured in.
    _sign_memo = None
    _SIGN_GAP = 5.0       # between the four dots, top to bottom
    _SIGN_R = 1.8
    _SIGN_INSET = 24.0    # from the text's edge: left of the unit rule

    def _sign_geometry(self, mark):
        """(x, y top, y bottom) of a sign in buffer coordinates, centred on
        the first line of its verse."""
        r = self.get_iter_location(self.get_buffer().get_iter_at_mark(mark))
        x = self._sign_x()
        mid = r.y + r.height / 2
        half = 1.5 * self._SIGN_GAP + self._SIGN_R
        return x, mid - half, mid + half

    def _sign_x(self):
        return max(8.0, self.get_left_margin() - self._SIGN_INSET)

    def _sign_lines(self):
        """The signs to draw, one per line: [(mark, x, y0, told, here,
        sections)]. Two sections can begin on one line (Mark 14:26 and 27);
        they share its sign, and the peek lists both.

        Measured once per layout, not on every frame of a scroll: kept while
        the stamp the bands paint by (`_layout_stamp`) holds and the
        chapter's signs are the same, and dropped when a tag changes (a
        footnote marker hidden or shown moves the lines without a render)."""
        signs = getattr(self, '_harmony_signs', ())
        key = (getattr(self, '_stamp', None), len(signs))
        memo = self._sign_memo
        if memo is not None and memo[0] == key:
            return memo[1]
        lines: dict[float, list] = {}
        for mark, sid, told, here in signs:
            if mark.get_deleted():
                continue
            x, y0, _y1 = self._sign_geometry(mark)
            if y0 in lines:
                lines[y0][5].append(sid)
            else:
                lines[y0] = [mark, x, y0, told, here, [sid]]
        self._sign_memo = (key, list(lines.values()))
        return self._sign_memo[1]

    def harmony_sign_at(self, bx, by):
        """The sections whose sign is under a point in buffer coordinates,
        or None. Read from the marks, never from get_iter_at_location (which
        aborts on some lines; see gtk_utils)."""
        # Every pointer move asks; most are nowhere near the margin.
        if (not getattr(self, '_show_harmony', False)
                or abs(bx - self._sign_x()) > 9):
            return None
        span = 3 * self._SIGN_GAP + 2 * self._SIGN_R
        for _mark, x, y0, _told, _here, sids in self._sign_lines():
            if abs(bx - x) <= 9 and y0 - 6 <= by <= y0 + span + 6:
                return sids
        return None

    def _draw_harmony_signs(self, snapshot, lo, hi, col):
        """Four dots, Matthew at the top, filled where the section is told;
        the Gospel being read is a short bar, so the reader sees where they
        are among the four."""
        from family_card import high_contrast, lift
        signs = self._sign_lines()
        if not signs:
            return
        buf = self.get_buffer()
        top = self.get_iter_location(lo).y - 20
        bottom = self.get_iter_location(hi).y + 40
        cr = snapshot.append_cairo(Graphene.Rect().init(
            0, top, max(1, self.get_left_margin()), max(1, bottom - top)))
        cr.set_source_rgba(col.red, col.green, col.blue,
                           lift(0.45, high_contrast()))
        cr.set_line_width(1.0)
        for mark, x, y0, told, here, _sids in signs:
            it = buf.get_iter_at_mark(mark)
            if it.compare(lo) < 0 or it.compare(hi) > 0:
                continue
            for i, on in enumerate(told):
                y = y0 + self._SIGN_R + i * self._SIGN_GAP
                if i == here:
                    cr.rectangle(x - 3.2, y - 0.8, 6.4, 1.6)
                    cr.fill()
                    continue
                cr.arc(x, y, self._SIGN_R if on else self._SIGN_R - 0.4,
                       0, 6.2832)
                cr.fill() if on else cr.stroke()

    def set_passage_lit(self, lit):
        """Whether a plan passage is lit; see _draw_passage_veil."""
        self._passage_lit = bool(lit)
        self.queue_draw()

    def set_focus_paper(self, paper_hex, dim):
        """The paper the veil is drawn in, and how strongly. `dim` of 0 is
        off, and is the default — nothing here paints until the reader asks
        for it."""
        self._focus_paper = paper_hex
        self._focus_dim = float(dim)
        self.queue_draw()

    def set_blank(self, blank):
        """Show the paper without the text on it, or the text again.

        For the opening of a chapter that lands mid-way: until the scroll
        has landed the view holds the chapter's top, and painting it would
        show verse 1 before the reader's own place. The paper is what the
        focus veil is drawn in, at full strength and over the whole view.
        """
        blank = bool(blank)
        if blank != self._blank:
            self._blank = blank
            self.queue_draw()

    def _draw_blank(self, snapshot):
        colour = Gdk.RGBA()
        if not colour.parse(getattr(self, '_focus_paper', None) or '#ffffff'):
            return
        vr = self.get_visible_rect()
        self._veil(snapshot, colour, vr.y, vr.y + vr.height,
                   float(self.get_width()))

    def _draw_focus_veil(self, snapshot, tag, colour):
        """Quiet everything but the sense-unit being read.

        A paper-coloured veil over the text ABOVE and BELOW the current unit,
        drawn on GtkTextView's own ABOVE_TEXT hook. Nothing is retagged and
        no glyph is recoloured: a foreground tag applied after layout desyncs
        from the cached glyph rendering (the same trap the highlight bands
        were written around), and it would be buffer work on every scroll.
        The veil is paint, so the text cannot move — which is what lets this
        exist beside the scroll north-star at all.

        The unit itself comes from `_cur_unit`, the tag the margin rule
        already uses, so the two agree by construction and the reader can run
        either, both, or neither.
        """
        buf = self.get_buffer()
        vr = self.get_visible_rect()
        lo, hi = _visible_lines(self, vr)
        ranges = list(self._tag_ranges(buf, tag, lo, hi))
        width = float(self.get_width())
        if not ranges:
            # Nothing of the unit is on screen — which also happens when the
            # tag is stale or the buffer has just been rebuilt. FAIL OPEN:
            # veiling the whole viewport here would blank the reading text
            # over a bookkeeping detail, and unlit paper is never worth a
            # page the reader cannot read. (It did exactly that once.)
            return
        top = self.get_iter_location(ranges[0][0])
        bottom = self.get_iter_location(ranges[-1][1])
        # The unit's own heading stays lit with it: it is the title of what is
        # being read, and quieting it leaves the reader in a passage with its
        # name greyed out. The heading is not inside the tag — SWORD hands it
        # over separately from the verse text — so the veil's top is walked
        # back over it here rather than by widening the tag, which the margin
        # rule also reads and was approved without it.
        heading = heading_line(buf, ranges[0][0])
        self._veil(snapshot, colour, vr.y,
                   top.y if heading is None
                   else self.get_iter_location(heading).y, width)
        self._veil(snapshot, colour, bottom.y + bottom.height,
                   vr.y + vr.height, width)

    def _draw_passage_veil(self, snapshot, tag, colour):
        """Quiet the chapter around a plan passage.

        The focus veil's paper, over everything above and below the passage.
        Unlike a sense-unit, the passage stays where it is while the reader
        scrolls, so it is found in the whole buffer rather than on screen: a
        reader who scrolls past it sees the page quieted, which is true. The
        passage's own heading stays lit with it, as the unit's does.
        """
        buf = self.get_buffer()
        start = buf.get_start_iter()
        if not start.has_tag(tag) and not start.forward_to_tag_toggle(tag):
            return                      # nothing lit: fail open
        end = start.copy()
        end.forward_to_tag_toggle(tag)
        vr = self.get_visible_rect()
        width = float(self.get_width())
        heading = heading_line(buf, start)
        top = self.get_iter_location(heading if heading is not None else start)
        bottom = self.get_iter_location(end)
        self._veil(snapshot, colour, vr.y, min(top.y, vr.y + vr.height), width)
        self._veil(snapshot, colour, max(bottom.y + bottom.height, vr.y),
                   vr.y + vr.height, width)

    @staticmethod
    def _veil(snapshot, colour, y0, y1, width):
        if y1 > y0:
            snapshot.append_color(
                colour, Graphene.Rect().init(0, y0, width, y1 - y0))

    def _draw_unit_rule(self, snapshot, buf, tag, lo, hi, col):
        """Vertical rule beside the sense-unit being read.

        Spans the unit's full height, clipped to the visible rect so a long
        unit costs the same as a short one. Sits inside the left margin, so
        it never shifts the reading measure — the text does not move when
        the mark appears, which is the whole point."""
        # _tag_ranges is a generator — materialise it before indexing, or
        # the TypeError vanishes into do_snapshot_layer's paint guard and
        # the rule simply never appears.
        ranges = list(self._tag_ranges(buf, tag, lo, hi))
        if not ranges:
            return
        start, end = ranges[0][0], ranges[-1][1]
        top = self.get_iter_location(start)
        bot = self.get_iter_location(end)
        y0 = top.y
        y1 = bot.y + bot.height
        if y1 <= y0:
            return
        x = max(2.0, self.get_left_margin() - self._UNIT_RULE_INSET)
        snapshot.append_color(
            col, Graphene.Rect().init(x, y0, self._UNIT_RULE_WIDTH, y1 - y0))

    def _draw_tag_layer(self, snapshot, buf, tag, color, lo, hi, asc, desc):
        if tag is None:
            return
        rgba = Gdk.RGBA()
        if not rgba.parse(color):
            return
        for start, end in self._tag_ranges(buf, tag, lo, hi):
            self._draw_band(snapshot, start, end, rgba, asc, desc)

    def _tag_ranges(self, buf, tag, lo, hi):
        it = lo.copy()
        if not it.has_tag(tag) and not it.forward_to_tag_toggle(tag):
            return
        while it.compare(hi) < 0:
            if it.has_tag(tag):
                s = it.copy()
                e = it.copy()
                e.forward_to_tag_toggle(tag)
                yield s, (e if e.compare(hi) < 0 else hi.copy())
                it = e.copy()
            elif not it.forward_to_tag_toggle(tag):
                return

    _BAND_WS = (' ', '\t', ' ', '\n', '\r')

    def _skip_ws_fwd(self, start, end):
        """First non-whitespace iter in [start, end), else end."""
        it = start.copy()
        while it.compare(end) < 0 and it.get_char() in self._BAND_WS:
            if not it.forward_char():
                break
        return it

    def _trim_ws_end(self, start, end):
        """Iter just past the last non-whitespace char in [start, end)."""
        it = end.copy()
        while it.compare(start) > 0:
            probe = it.copy()
            probe.backward_char()
            if probe.get_char() in self._BAND_WS:
                it = probe
            else:
                break
        return it

    def _segment_left(self, cur, r0):
        """Where this segment's first glyph is actually drawn.

        GTK will not say, at a SOFT wrap: ask it for the first character of a
        continuation line and it answers 47 while drawing the glyph at 26 —
        the view's own left margin. That is the same unreliability as the
        right edge, at the other end of the wrap.

        Only at a soft wrap, though, and the test is whether the display line
        begins in the middle of a BUFFER line. A line of poetry is its own
        buffer line and its indent is real — GTK says 58 and means it — so
        taking the margin there dragged every band on every psalm 32px to the
        left, out from under the indent. The first version of this rule did
        exactly that.
        """
        line_start = cur.copy()
        self.backward_display_line_start(line_start)
        soft_wrap = line_start.compare(cur) == 0 and not cur.starts_line()
        return self.get_left_margin() if soft_wrap else int(r0.x)

    def _line_right_edge(self, cur, seg_last):
        """The rightmost ink of this segment on its own display line.

        Neither the iter past the last glyph nor the last glyph itself can be
        trusted at a soft wrap: GTK reports both on the FOLLOWING line, so the
        band's width came out negative — -538px in one measured case — and the
        `max(1.0, …)` floor drew that as a 1px tick standing in the line above
        the band. A verse over three display lines got one band and two ticks.

        Measured on a wrapped line, the tail reads:

            '0'  x= 26 y=221 w=11     ← the last glyph, on the NEXT line
            '3'  x=638 y=189 w= 0
            '1'  x=625 y=189 w=13     → x+w = 638, the true right edge

        So take the maximum over the segment rather than its last member, and
        ignore whatever claims to be on another line.

        "Another line" is the whole difficulty. It used to mean `y != the y of
        the segment's FIRST character`, and within one line that is wrong:
        runs of different size do not share a y. A verse begins with its small
        raised number, and measured on Genesis 47:2 that number sat at y=224
        while the body text beside it on the same display line sat at 223. The
        equality matched the number and nothing else, so the band was painted
        over " 2 " and stopped dead — every verse that began mid-line lost the
        rest of that line, which at a comfortable measure is most of them.

        The two cases are far apart and that is what tells them apart: another
        size on this line is a pixel or two down, another LINE is a whole line
        height down. So the cut is halfway to where the next display line
        starts, measured from where THIS one starts — never from `cur`, which
        may be the raised number, or the lying glyph itself.
        """
        ls = cur.copy()
        self.backward_display_line_start(ls)
        top = self.get_iter_location(ls).y
        nxt = cur.copy()
        limit = None
        if self.forward_display_line(nxt):
            span = self.get_iter_location(nxt).y - top
            if span > 0:
                limit = top + span / 2
        right = None
        probe = cur.copy()
        while probe.compare(seg_last) < 0:
            r = self.get_iter_location(probe)
            if limit is None or r.y < limit:
                edge = int(r.x + r.width) if r.width else int(r.x)
                right = edge if right is None else max(right, edge)
            if not probe.forward_char():
                break
        return right

    def _resume_after(self, seg_end, cur, end):
        """Where the next segment starts, or None when there is no more.

        Exactly at `seg_end`, past any whitespace. A `forward_char()` used to
        stand here to step over the newline a segment ended on — and it
        stepped over a real LETTER when the segment ended at a soft wrap
        instead, which took the opening glyph off every continuation line:
        «ars old» where the verse says «years old».
        """
        nxt = self._skip_ws_fwd(seg_end.copy(), end)
        if nxt.compare(cur) > 0:
            return nxt
        nxt = seg_end.copy()
        if not nxt.forward_char():
            return None
        nxt = self._skip_ws_fwd(nxt, end)
        return nxt if nxt.compare(cur) > 0 else None

    def _draw_band(self, snapshot, start, end, rgba, asc, desc,
                   underline=False, dotted=False):
        pad = self._HL_PAD
        body = asc + desc
        band_h = body + 2 * pad
        # Start on real text — skips the leading space before the verse number
        # and any blank line, so band_top and the x-extent are measured from
        # the same (text-bearing) display line.
        cur = self._skip_ws_fwd(start.copy(), end)
        while cur.compare(end) < 0:
            line_end = cur.copy()
            has_end = self.forward_display_line_end(line_end)
            seg_end = line_end if (has_end and line_end.compare(end) < 0) else end.copy()
            # A verse can cross a paragraph break (rendered as a blank line);
            # the band must pause in the gap and resume on the next paragraph,
            # never bridge it. So a segment never spans a hard newline.
            scan = cur.copy()
            while scan.compare(seg_end) < 0:
                if scan.get_char() == '\n':
                    seg_end = scan
                    break
                if not scan.forward_char():
                    break
            # Trim trailing whitespace so the band hugs the last glyph instead
            # of bleeding onto the space render appends after every verse.
            seg_last = self._trim_ws_end(cur, seg_end)
            if seg_last.compare(cur) > 0:
                r0 = self.get_iter_location(cur)
                right = self._line_right_edge(cur, seg_last)

                # Anchor the band's top to the display line's *start* so a verse
                # that begins mid-line with the small raised number shares one
                # top with its neighbours. (GTK lays text at the line-box top
                # with the line-height leading below, so the line top is the
                # body-text top regardless of line spacing.)
                ls = cur.copy()
                self.backward_display_line_start(ls)
                # snapshot_layer draws in buffer coordinates, so use the iter
                # locations directly — GTK applies the scroll/viewport offset.
                wx0 = self._segment_left(cur, r0)
                wy = int(self.get_iter_location(ls).y - pad)
                wx1 = wx0 if right is None else right
                seg_w = float(wx1 - wx0)
                if seg_w <= 0:
                    # Nothing to draw. This used to be floored at 1px, which
                    # is how a segment with no width became a visible mark.
                    nxt = self._resume_after(seg_end, cur, end)
                    if nxt is None:
                        break
                    cur = nxt
                    continue
                if underline:
                    # Thin line at a fixed offset below the body baseline —
                    # asc is the uniform font ascent, so the line sits at the
                    # same height on every display line, drop cap included.
                    base_uy = wy + pad + asc + 1.0
                    if dotted:
                        # Sit 2px below a solid annotation line so the two read
                        # as parallel lines (not a smear) when a word is both
                        # underlined and hovered for its definition.
                        uy = base_uy + 2.0
                        x = wx0
                        while x < wx1:
                            w = min(2.0, wx1 - x)
                            snapshot.append_color(
                                rgba, Graphene.Rect().init(
                                    x, uy, w, self._UL_THICK))
                            x += 5.0   # 2px dot + 3px gap
                    else:
                        urect = Graphene.Rect().init(
                            wx0, base_uy, seg_w, self._UL_THICK)
                        rounded = Gsk.RoundedRect()
                        # Radius must never exceed half the smallest side, or
                        # the rounded region is degenerate (pixman "invalid
                        # rectangle") — seg_w can be ~1px on a narrow column.
                        rounded.init_from_rect(
                            urect, min(self._UL_THICK / 2, seg_w / 2))
                        snapshot.push_rounded_clip(rounded)
                        snapshot.append_color(rgba, urect)
                        snapshot.pop()
                else:
                    rect = Graphene.Rect().init(wx0, wy, seg_w, band_h)
                    rounded = Gsk.RoundedRect()
                    # Clamp radius to half the smallest side so a ~1px-wide
                    # segment (narrow column) can't make a degenerate region.
                    rounded.init_from_rect(
                        rect, min(self._HL_RADIUS, seg_w / 2, band_h / 2))
                    snapshot.push_rounded_clip(rounded)
                    snapshot.append_color(rgba, rect)
                    snapshot.pop()
            # Advance past this segment, then skip whitespace / blank lines so
            # the next segment starts on real text.
            nxt = self._resume_after(seg_end, cur, end)
            if nxt is None:
                break
            cur = nxt
