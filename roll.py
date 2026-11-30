"""Piano roll widget (PySide6, design.md sections 7 / 12.2 / 13.3-13.6).

One widget holds the keyboard column (w80), the ruler (h24) and the main
grid area. Background y-structure (rows, octave lines, keyboard) is cached
in a QPixmap keyed by (width, height, scroll_x, scroll_y, row_h); time
lines, notes, ghost notes, cursor, playhead and rubber band are overlaid
every frame (measured budget: full repaint of the benchmark scene took
~1.19 ms, design.md section 3).

v3 (design section 13): row height is zoomable (P7, 1-4 visible octaves),
the keyboard column gets a realistic 3D rendering with a pressed-state
overlay (P8), every C key carries a light-red dot and the ruler carries
beat numbers (P9), and the cursor/audition playhead lines are clamped to
the keyboard-column right edge so they can never bleed into it (P6).

Pure view: all note data lives in engine.Engine; edits go through engine
methods (each pushing undo entries). Timestamps/MIDI never enter here.
"""

from __future__ import annotations

from engine import Engine, PPQ

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QGridLayout, QScrollBar, QWidget

DEFAULT_ROW_H = 16        # v3 P7: kept as the fallback/minimum-history value; the
                          # live row height is RollView.row_h (default 2 visible
                          # octaves -> ~29px in the 1280x760 window)
KEY_W = 80                # v2: 64 -> 80 (X Studio keyboard column ~78px, design 12.2)
RULER_H = 24
TOP_PITCH = 84          # C6
BOT_PITCH = 36          # C2 (design says C2..C6)
N_ROWS = TOP_PITCH - BOT_PITCH + 1
BAR_TICKS = PPQ * 4     # 4/4 fixed
BEAT_TICKS = PPQ
BASE_CELL_W_16 = 56.0   # 1/16 cell = 56 px at zoom 1 (design 7.1)
BASE_PX_PER_TICK = BASE_CELL_W_16 / (PPQ // 16)
ZOOM_MIN, ZOOM_MAX = 0.5, 8.0
EDIT_ROW_DEFAULT = 60   # C4
# X Studio alignment (design 12.5): keys 1-6 switch grid -> indices
# 0 / 1 / 3 / 5 / 7 / 9 (= 1/4, 1/8, 1/16, 1/32, 1/64, 1/128 notes)
GRID_KEY_TARGETS = {
    Qt.Key_1: 0, Qt.Key_2: 1, Qt.Key_3: 3, Qt.Key_4: 5, Qt.Key_5: 7, Qt.Key_6: 9,
}

# Colors: design.md 7.3 (dark theme) + phone keyboard palette (PianoView)
COL_ROW_WHITE = QColor("#202225")
COL_ROW_BLACK = QColor("#141416")
COL_LINE_C = QColor("#4A5058")
COL_BAR = QColor("#3E444C")
COL_BEAT = QColor("#33383F")
COL_SUB = QColor("#272B31")
COL_NOTE = QColor("#5B8DEF")
COL_NOTE_BORDER = QColor("#7FA8E0")
COL_CURSOR = QColor("#E8B84B")
COL_CURSOR_CELL = QColor(232, 184, 75, 31)          # same hue 12%
COL_SELECT = QColor("#FFFFFF")
COL_TEXT = QColor("#C8CDD6")
COL_RULER_BG = QColor("#1B1D21")
COL_GHOST = QColor(91, 141, 239, 102)               # note color at 40%
COL_RUBBER = QColor(255, 255, 255, 30)
# v3 P8 realistic keyboard column (design 13.5): strong black/white contrast,
# vertical gradients (enabled at row_h >= 20), 1px edge highlights
COL_KEY_WHITE = QColor("#FAF8F3")
COL_KEY_BLACK = QColor("#0B0D11")
COL_KEY_DIVIDER = QColor("#23262B")                 # 1-2px line between key blocks
COL_KEY_W_TOP = QColor("#FBFAF7")                   # white-key gradient top
COL_KEY_W_BOT = QColor("#E7E4DC")                   # white-key gradient bottom
COL_KEY_W_SHADOW = QColor("#C9C5BB")                # white-key bottom 1px shadow
COL_KEY_B_TOP = QColor("#2A2E38")                   # black-key gradient top
COL_KEY_B_HL = QColor("#3A4048")                    # black-key top 1px highlight
COL_PRESSED = QColor(91, 141, 239, 102)             # pressed-state overlay (40% blue,
                                                    # same family as COL_GHOST, 13.5-3)
COL_KEY_ACCENT = QColor("#5B8DEF")                  # C3-C5 highlight outline
COL_GRID_BG = QColor("#17181B")
# v4 F4 (design.md 14.4): JDXI-Editor (MIT) stroke/press-bar parameters +
# Noteahead (GPL: numbers translated, no code copied) 4-stop gradient values.
# White-key gradient stops (base = white): top edge 1.12x darker, 8% stop 1.02x,
# middle pure base, bottom 1.06x darker; pressed: 1.22 / 1.10 / 1.06 / 1.18.
KEY_GRAD_STOPS = (0.0, 0.08, 0.55, 0.93, 1.0)
KEY_WHITE_FACTORS = (1.12, 1.02, 1.00, 1.06, 1.18)  # darkening factors
KEY_WHITE_FACTORS_PRESSED = (1.22, 1.10, 1.06, 1.06, 1.18)
# Black-key gradient stops (Noteahead lighter() over base #0B0D11 -> luminance
# lifted #333 top, #000 base, #111 bottom edge); pressed: #505050 top (JDXI 26-27).
COL_KEY_B_STOP_TOP = QColor("#333333")
COL_KEY_B_STOP_MID = QColor("#000000")
COL_KEY_B_STOP_BOT = QColor("#111111")
COL_KEY_B_STOP_TOP_P = QColor("#505050")
COL_KEY_B_STOP_MID_P = QColor("#282828")
COL_KEY_B_STOP_BOT_P = QColor("#181818")
KEY_SEAM_DARK = QColor("#5F5F5F")                   # white-key seam pair (Noteahead)
KEY_SEAM_LIGHT = QColor(255, 255, 255, 153)         # 1px white at alpha 0.6
COL_KEY_STROKE = QColor(60, 60, 60)                 # JDXI key.py:46 1px border
COL_KEY_PRESS_BAR = QColor(255, 0, 0, 100)          # JDXI key.py:41-44 4px red bar
COL_BLACK_SHADOW = QColor(0, 0, 0, 77)              # black-key cast shadow (alpha .3)
COL_KEY_SPEC = QColor(255, 255, 255, 36)            # black-key specular line (alpha .14)
BLACK_KEY_WIDTH_RATIO = 0.62                        # audio-ui piano.ts BLACK_KEY_WIDTH
                                                    # (0.65 there; 0.62 per design table)
BLACK_KEY_DEPTH = 0.62                              # black key height = row_h * 0.62
# v2 full note-name labels (design 12.2: white keys letter+octave, black keys
# C#4 style at ~0.75x font, brightened gray on the black background)
SHOW_BLACK_LABELS = True
PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
COL_KEY_TEXT_W = QColor("#2E3238")                  # label on white keys (dark, v3 13.5-4)
COL_KEY_TEXT_B = QColor("#9AA0AA")                  # label on black keys (brightened gray)
# v3 P9 (design 13.6): C(do) key light-red dot + ruler beat numbers
# v4 F3 (design.md 14.3): dot radius 3 -> 4, color -> #E05A4E, +1px deep outline
COL_C_DOT = QColor("#E05A4E")
COL_C_DOT_EDGE = QColor("#7A2E28")
COL_BEAT_NUM = QColor("#6B7078")                    # ruler beat numbers 2/3/4


def _is_black(pitch: int) -> bool:
    return (pitch % 12) in (1, 3, 6, 8, 10)


class RollView(QWidget):
    """Step-entry piano roll: cursor locating, selection/drag/resize/paint,
    ghost notes for pending groups, auto-follow."""

    opPerformed = Signal(str)        # engine content or cursor changed
    auditionToggle = Signal()        # Enter pressed
    previewNote = Signal(int, bool)  # keyboard column click: (pitch, is_on)
    viewportChanged = Signal()       # scroll/zoom/size moved (scrollbar pane syncs)
    gridTarget = Signal(int)         # keys 1-6: request grid index (design 12.5)
    snapChanged = Signal(bool)       # ~ toggles snap (design 12.5)
    statusMessage = Signal(str)      # v4 F5: split rejection / tool hints
    toolChanged = Signal(str)        # v4 F5: F1-F4 key path -> toolbar sync

    def __init__(self, engine: Engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.zoom = 1.0
        self.scroll_x = 0.0
        self.scroll_y = 0.0
        self.selection = set()
        self.tool = "select"          # "select" | "paint" | "erase" | "split" (v4 F5)
        self.edit_row = EDIT_ROW_DEFAULT
        self.playhead = None          # tick during audition, else None
        self.paint_velocity = 100
        self.snap = True              # ~ toggles (design 12.5); Alt = temporary bypass
        self.suppress_follow = False  # manual vertical scroll pauses auto-follow (12.2-4)
        # v3 P7 (design 13.4): zoomable row height. octaves_visible is the user
        # choice (1-4, default 2 octaves); row_h is recomputed from it on every
        # resize so the choice stays meaningful as the window grows/shrinks.
        self.octaves_visible = 2
        self.row_h = DEFAULT_ROW_H
        # v3 P8 (design 13.5-3): keyboard-column pressed state for the overlay
        self.pressed_pitch = None
        self._bg = None
        self._bg_key = None
        self._drag = None
        self._paint_off = None        # v4 F5-6: pitch awaiting preview note-off
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(640, 360)
        self._center_vertically()

    # ------------------------------------------------------------------
    # geometry
    # ------------------------------------------------------------------

    def ppt(self) -> float:
        """Pixels per tick at the current zoom."""
        return BASE_PX_PER_TICK * self.zoom

    def grid_h(self) -> int:
        return max(1, self.height() - RULER_H)

    def _apply_row_h(self) -> None:
        """Row height from the visible-octave choice (design 13.4):
        12*n + 1 rows (n octaves + the top C), 8px floor."""
        n = max(1, min(4, int(self.octaves_visible)))
        self.row_h = max(8, self.grid_h() // (12 * n + 1))

    def set_octaves_visible(self, n: int) -> None:
        """Toolbar '琴键' combo entry (design 13.4): switch the visible-octave
        zoom level, re-clamp the scroll range, invalidate the background and
        notify the scrollbar pane."""
        self.octaves_visible = max(1, min(4, int(n)))
        self._apply_row_h()
        self._clamp_scroll()
        self._bg = None               # bg cache key includes row_h, but be explicit
        self.update()
        self.viewportChanged.emit()

    def _center_vertically(self) -> None:
        view = max(1, self.height() - RULER_H)
        y_center_c4 = (TOP_PITCH - 60) * self.row_h
        self.scroll_y = max(0, min(self.max_scroll_y(), y_center_c4 - view // 2))

    def max_scroll_y(self) -> int:
        return max(0, N_ROWS * self.row_h - self.grid_h())

    def max_scroll_x(self) -> float:
        end = max(self.engine.song_end_tick(), self.engine.cursor) + BAR_TICKS * 2
        return max(0.0, end * self.ppt() - (self.width() - KEY_W))

    def x_to_tick(self, x: float) -> float:
        return (x - KEY_W + self.scroll_x) / self.ppt()

    def tick_to_x(self, tick: float) -> float:
        return KEY_W + tick * self.ppt() - self.scroll_x

    def playline_x(self, tick: float) -> int:
        """v3 P6 (design 13.3): the play/cursor line x, clamped so its 2px body
        never bleeds into the keyboard column (x < KEY_W was reachable at
        cursor=0 / scroll_x=0: tick_to_x(0) - 1 = KEY_W - 1)."""
        return max(KEY_W, int(self.tick_to_x(tick)) - 1)

    def y_to_pitch(self, y: float) -> int:
        row = int((y - RULER_H + self.scroll_y) // self.row_h)
        return TOP_PITCH - row

    def pitch_to_y(self, pitch: int) -> float:
        return RULER_H + (TOP_PITCH - pitch) * self.row_h - self.scroll_y

    def _clamp_scroll(self) -> None:
        self.scroll_x = max(0.0, min(self.max_scroll_x(), self.scroll_x))
        self.scroll_y = max(0, min(self.max_scroll_y(), self.scroll_y))
        self.viewportChanged.emit()

    def set_scroll_y(self, y: int, user: bool = False) -> None:
        """Vertical scroll entry. user=True (wheel / scrollbar drag) pauses the
        vertical auto-follow until the next data/cursor-cell change (12.2-4)."""
        if user:
            self.suppress_follow = True
        y = max(0, min(self.max_scroll_y(), int(y)))
        if y != self.scroll_y:
            self.scroll_y = y
            self._bg = None            # bg is scroll-dependent (12.2-2 cache key)
            self.update()
            self.viewportChanged.emit()

    def set_scroll_x(self, x: float, user: bool = False) -> None:
        x = max(0.0, min(self.max_scroll_x(), float(x)))
        if x != self.scroll_x:
            self.scroll_x = x
            self._bg = None
            self.update()
            self.viewportChanged.emit()

    def follow_data_change(self) -> None:
        """Follow after commit/rest/undo/redo/grid-switch: these change the data
        or the cursor cell, so vertical auto-follow resumes (12.2-4)."""
        self.suppress_follow = False
        self.follow_cursor()

    def follow_cursor(self) -> None:
        """Auto-follow: keep the cursor cell and edit row visible (design 6.6).

        Horizontal follow always applies; vertical follow is skipped while
        suppress_follow is set (manual scroll wins until the next data change)."""
        self._clamp_scroll()
        cx = self.tick_to_x(self.engine.cursor)
        right = self.width() - 160
        if cx > right:
            self.scroll_x = self.engine.cursor * self.ppt() - (self.width() - KEY_W - 200)
            self._clamp_scroll()
        elif cx < KEY_W + 40:
            self.scroll_x = max(0.0, self.engine.cursor * self.ppt() - 200)
            self._clamp_scroll()
        if not self.suppress_follow:
            cy = self.pitch_to_y(self.edit_row)
            if cy < RULER_H or cy > self.height() - self.row_h:
                self.scroll_y = max(0, min(self.max_scroll_y(),
                                           (TOP_PITCH - self.edit_row) * self.row_h - self.grid_h() // 2))
                self.viewportChanged.emit()
        self.update()

    # ------------------------------------------------------------------
    # painting
    # ------------------------------------------------------------------

    def _white_factor(self, f: float, color: QColor) -> QColor:
        """Noteahead's Qt.darker() translation: multiply each channel by (2 - f)
        semantics are different; Qt.darker(color, f) = color/f per channel. We
        keep the darker() direction: f > 1 darkens."""
        r = max(0, min(255, int(color.red() / f)))
        g = max(0, min(255, int(color.green() / f)))
        b = max(0, min(255, int(color.blue() / f)))
        return QColor(r, g, b)

    def _ensure_bg(self) -> None:
        # v2 root-cause fix (design 12.2-2): the cache key must include the
        # scroll position - the keyboard column / row stripes are baked into
        # the pixmap, so without scroll in the key the keyboard stayed on
        # stale pixels after any vertical scroll ("roll keys don't follow").
        # v3 P7 (design 13.4): row_h joined the key as well, so any future
        # path that forgets to drop _bg on a zoom change still cannot reuse
        # a stale row-height background.
        key = (self.width(), self.height(), int(self.scroll_x), int(self.scroll_y),
               self.row_h)
        if self._bg is not None and self._bg_key == key:
            return
        w, h = max(1, self.width()), max(1, self.height())
        pm = QPixmap(w, h)
        pm.fill(COL_GRID_BG)
        p = QPainter(pm)
        row_h = self.row_h
        # pitch rows across the grid area
        for row in range(N_ROWS):
            pitch = TOP_PITCH - row
            y = row * row_h
            if y - self.scroll_y > h or y - self.scroll_y + row_h < RULER_H:
                continue
            p.fillRect(QRect(KEY_W, y + RULER_H - self.scroll_y, w - KEY_W, row_h),
                       COL_ROW_BLACK if _is_black(pitch) else COL_ROW_WHITE)
            if pitch % 12 == 0:                      # octave C line, bold
                p.fillRect(QRect(KEY_W, y + RULER_H - self.scroll_y + row_h - 1, w - KEY_W, 2),
                           COL_LINE_C)
        # ------------------------------------------------------------------
        # keyboard column - v4 F4 (design.md 14.4): JDXI-Editor (MIT) stroke /
        # press-bar parameters + Noteahead (GPL) numeric gradient translation +
        # audio-ui (MIT) black-key placement math. Fidelity table in design.
        # Two passes: whites first, then riding (overlapping) black keys.
        # ------------------------------------------------------------------
        p.fillRect(QRect(0, RULER_H, KEY_W, h - RULER_H), COL_KEY_DIVIDER)
        grad = row_h >= 20
        # pass 1: white keys (the base layer)
        for row in range(N_ROWS):
            pitch = TOP_PITCH - row
            y = RULER_H + row * row_h - self.scroll_y
            if y > h or y + row_h < RULER_H:
                continue
            black = _is_black(pitch)
            if black:
                continue                             # black keys ride in pass 2
            block = QRect(0, y, KEY_W - 4, row_h)
            pressed = pitch == self.pressed_pitch
            if grad:                                 # 4-stop white gradient (Noteahead)
                g = QLinearGradient(0, block.top(), 0, block.bottom())
                factors = KEY_WHITE_FACTORS_PRESSED if pressed else KEY_WHITE_FACTORS
                for pos, f in zip(KEY_GRAD_STOPS, factors):
                    g.setColorAt(pos, self._white_factor(f, COL_KEY_WHITE))
                p.fillRect(block, QBrush(g))
                # seam pair at the left edge (between neighbouring whites)
                if row < N_ROWS - 1 and TOP_PITCH - row - 1 >= BOT_PITCH \
                        and not _is_black(pitch - 1):
                    p.fillRect(QRect(block.left(), y, 1, row_h), KEY_SEAM_DARK)
                    p.fillRect(QRect(block.left() + 1, y, 1, row_h), KEY_SEAM_LIGHT)
            else:                                    # small rows: flat fallback
                p.fillRect(block, COL_KEY_WHITE)
            # 1px key stroke (JDXI key.py:46)
            p.setPen(QPen(COL_KEY_STROKE, 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(block.adjusted(0, 0, -1, -1))
            if 48 <= pitch <= 72 and pitch % 12 != 0:
                # C3..C5 accent outline, skipping C - the red dot owns C keys
                # now (v4 F3: same-key double marking was the visibility bug)
                p.setPen(QPen(COL_KEY_ACCENT, 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(block.adjusted(1, 1, -2, -2))
            label = f"{PITCH_NAMES[pitch % 12]}{pitch // 12 - 1}"
            p.setPen(COL_KEY_TEXT_W)
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(QRect(0, y, KEY_W - 8, row_h), Qt.AlignRight | Qt.AlignVCenter,
                       label)
        # pass 2: riding black keys (audio-ui placement: centered on the
        # boundary between their two neighbouring white keys). Row model is
        # one row per pitch, so a black key is drawn as a narrower block
        # centered over the seam with the white key ABOVE it (lower pitch).
        for row in range(N_ROWS):
            pitch = TOP_PITCH - row
            y = RULER_H + row * row_h - self.scroll_y
            if y > h or y + row_h < RULER_H:
                continue
            if not _is_black(pitch):
                continue
            pressed = pitch == self.pressed_pitch
            if grad:
                # riding geometry: width 0.62 of the white key, height 0.62 of
                # the row, hugging the boundary toward the white key below
                bw = max(8, int((KEY_W - 4) * BLACK_KEY_WIDTH_RATIO))
                bh = max(6, int(row_h * BLACK_KEY_DEPTH))
                bx = (KEY_W - 4 - bw) // 2           # centered in the column
                by = y                                # top edge = boundary line
                # cast shadow under the black key (alpha .3, Noteahead)
                p.fillRect(QRect(bx + 1, by + bh, bw, max(1, row_h // 8)),
                           COL_BLACK_SHADOW)
                brect = QRect(bx, by, bw, bh)
                g = QLinearGradient(0, brect.top(), 0, brect.bottom())
                if pressed:                          # JDXI pressed top #505050
                    g.setColorAt(0.0, COL_KEY_B_STOP_TOP_P)
                    g.setColorAt(0.45, COL_KEY_B_STOP_MID_P)
                    g.setColorAt(0.82, COL_KEY_B_STOP_MID_P)
                    g.setColorAt(1.0, COL_KEY_B_STOP_BOT_P)
                else:                                # Noteahead black stops
                    g.setColorAt(0.0, COL_KEY_B_STOP_TOP)
                    g.setColorAt(0.45, COL_KEY_B_STOP_MID)
                    g.setColorAt(0.82, COL_KEY_B_STOP_MID)
                    g.setColorAt(1.0, COL_KEY_B_STOP_BOT)
                p.fillRect(brect, QBrush(g))
                # specular line along the back edge (alpha .14)
                p.fillRect(QRect(bx + 2, by + 1, bw - 4, 1), COL_KEY_SPEC)
                p.setPen(QPen(COL_KEY_STROKE, 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(brect.adjusted(0, 0, -1, -1))
                if SHOW_BLACK_LABELS and row_h >= 14:
                    p.setPen(COL_KEY_TEXT_B)
                    p.setFont(QFont("Segoe UI", 6))
                    p.drawText(QRect(0, y, KEY_W - 8, row_h), Qt.AlignRight | Qt.AlignVCenter,
                               f"{PITCH_NAMES[pitch % 12]}{pitch // 12 - 1}")
            else:                                    # small rows: full-row block
                block = QRect(2, y + 1, KEY_W - 6, row_h - 2)
                p.fillRect(block, COL_KEY_BLACK)
        # C-key finishing pass: red dot (v4 F3) + octave labels on the whites.
        # Drawn last so nothing can cover the dot (F3 root cause: draw order).
        for row in range(N_ROWS):
            pitch = TOP_PITCH - row
            y = RULER_H + row * row_h - self.scroll_y
            if y > h or y + row_h < RULER_H:
                continue
            if pitch % 12 == 0:
                p.setPen(QPen(COL_C_DOT_EDGE, 1))    # 1px deep outline
                p.setBrush(QBrush(COL_C_DOT))
                p.drawEllipse(QPoint(10, y + row_h // 2), 4, 4)
                p.setPen(COL_KEY_TEXT_W)
                p.setFont(QFont("Segoe UI", 8))
                p.drawText(QRect(0, y, KEY_W - 8, row_h), Qt.AlignRight | Qt.AlignVCenter,
                           f"{PITCH_NAMES[pitch % 12]}{pitch // 12 - 1}")
        # F6-1 (design.md 14.6): keyboard-column right edge divider, baked in
        p.fillRect(QRect(KEY_W - 1, RULER_H, 1, h - RULER_H), COL_BAR)
        p.end()
        self._bg = pm
        self._bg_key = key

    def paintEvent(self, ev) -> None:  # noqa: N802 (Qt naming)
        self._ensure_bg()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._bg)
        w, h = self.width(), self.height()
        g = self.engine
        ppt = self.ppt()
        t_left, t_right = self.x_to_tick(KEY_W), self.x_to_tick(w)

        # vertical time lines: subdivision / beat / bar
        sub = g.grid_len()
        step = max(sub, int(120 / ppt / max(1, self.zoom)) // sub * sub or sub)
        tick = (int(t_left) // sub) * sub
        while tick <= t_right:
            x = self.tick_to_x(tick)
            if x >= KEY_W:
                if tick % BAR_TICKS == 0:
                    p.fillRect(QRect(int(x), RULER_H, 1, h - RULER_H), COL_BAR)
                elif tick % BEAT_TICKS == 0:
                    p.fillRect(QRect(int(x), RULER_H, 1, h - RULER_H), COL_BEAT)
                else:
                    p.fillRect(QRect(int(x), RULER_H, 1, h - RULER_H), COL_SUB)
            tick += step

        # committed notes
        for start, pitch, vel, ln in g.sorted_notes():
            if start + ln < t_left or start > t_right:
                continue
            y = self.pitch_to_y(pitch)
            x0, x1 = self.tick_to_x(start), self.tick_to_x(start + ln)
            rect = QRectF(x0 + 1, y + 1, max(3.0, x1 - x0 - 2), self.row_h - 3)
            self._paint_note(p, rect, selected=(start, pitch, vel, ln) in self.selection,
                             ghost=False)

        # pending groups as ghost notes (pressed / inside chord window)
        for grp in g.pending_groups():
            for pitch in grp.notes:
                y = self.pitch_to_y(pitch)
                x0, x1 = self.tick_to_x(grp.target), self.tick_to_x(grp.target + grp.locked_len)
                if x1 < KEY_W or x0 > w:
                    continue
                rect = QRectF(x0 + 1, y + 1, max(3.0, x1 - x0 - 2), self.row_h - 3)
                self._paint_note(p, rect, selected=False, ghost=True)

        # cursor cell highlight + vertical line (design 7.1; v3 P6 clamping:
        # at cursor=0 / scroll_x=0 the raw x-1 = KEY_W-1 put 1px of the line
        # inside the keyboard column - both are pinned to >= KEY_W now)
        cx = max(self.tick_to_x(g.cursor), float(KEY_W))
        cell_w = g.grid_len() * ppt
        p.fillRect(QRectF(cx, self.pitch_to_y(self.edit_row), cell_w, self.row_h),
                   COL_CURSOR_CELL)
        p.fillRect(QRect(self.playline_x(g.cursor), RULER_H, 2, h - RULER_H), COL_CURSOR)

        # playhead during audition (same clamp as the cursor line, v3 P6)
        if self.playhead is not None:
            px = max(self.tick_to_x(self.playhead), float(KEY_W))
            p.fillRect(QRect(int(px), RULER_H, 2, h - RULER_H), COL_NOTE_BORDER)

        # pressed-key overlay (v3 P8, design 13.5-3): drawn in paintEvent, never
        # into the cached background, so it cannot invalidate the pixmap.
        # v4 F4: JDXI key.py:41-44 - the key face colors through and a 4px red
        # bar sits at the key's bottom edge (paintEvent overlay + bg both).
        if self.pressed_pitch is not None:
            py = self.pitch_to_y(self.pressed_pitch)
            if py + self.row_h > RULER_H and py < h:
                p.fillRect(QRect(2, int(py) + 1, KEY_W - 6, self.row_h - 2), COL_PRESSED)
                p.fillRect(QRect(2, int(py) + self.row_h - 5, KEY_W - 6, 4),
                           COL_KEY_PRESS_BAR)

        # drag preview (move/resize ghosts already drawn via offset below)
        if self._drag and self._drag["kind"] in ("move", "resize"):
            for orig, cur in self._drag["preview"].items():
                y = self.pitch_to_y(cur[1])
                x0, x1 = self.tick_to_x(cur[0]), self.tick_to_x(cur[0] + cur[3])
                rect = QRectF(x0 + 1, y + 1, max(3.0, x1 - x0 - 2), self.row_h - 3)
                self._paint_note(p, rect, selected=True, ghost=True)

        # rubber band
        if self._drag and self._drag["kind"] in ("rubber", "rubdel"):
            r = self._rubber_rect()
            p.fillRect(r, COL_RUBBER)
            p.setPen(QPen(COL_SELECT, 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)

        # ruler strip
        p.fillRect(QRect(0, 0, w, RULER_H), COL_RULER_BG)
        p.setFont(QFont("Segoe UI", 8))
        bar = max(1, int(t_left) // BAR_TICKS)
        # v3 P9 (design 13.6): beat numbers 2/3/4 next to the beat ticks (beat 1
        # shares the bar line with the bar number, so it is not drawn). The 40px
        # spacing guard is defensive only: BASE_PX_PER_TICK * BEAT_TICKS is
        # 448px even at ZOOM_MIN, so the numbers always show in the current
        # zoom domain.
        show_beat_nums = BEAT_TICKS * ppt >= 40.0
        while bar * BAR_TICKS <= t_right:
            x = self.tick_to_x(bar * BAR_TICKS)
            p.fillRect(QRect(int(x), 0, 1, RULER_H), COL_BAR)
            p.setPen(COL_TEXT)
            p.drawText(QRect(int(x) + 4, 2, 60, RULER_H - 4), Qt.AlignLeft | Qt.AlignVCenter,
                        f"{bar + 1}")
            for beat in range(1, 4):
                bx = self.tick_to_x(bar * BAR_TICKS + beat * BEAT_TICKS)
                p.fillRect(QRect(int(bx), RULER_H - 6, 1, 6), COL_BEAT)
                if show_beat_nums:
                    p.setPen(COL_BEAT_NUM)
                    p.setFont(QFont("Segoe UI", 7))
                    p.drawText(QRect(int(bx) + 3, 2, 24, RULER_H - 8),
                               Qt.AlignLeft | Qt.AlignVCenter, f"{beat + 1}")
            bar += 1
        # F6-2 (design.md 14.6): ruler bottom edge - full width (was keyboard
        # column only), a clear boundary between the ruler and the grid
        p.fillRect(QRect(0, RULER_H - 1, w, 1), COL_BAR)
        p.end()

    def _paint_note(self, p: QPainter, rect: QRectF, selected: bool, ghost: bool) -> None:
        if ghost:
            p.setBrush(QBrush(COL_GHOST))
            p.setPen(QPen(COL_NOTE_BORDER, 1, Qt.DashLine))
        else:
            p.setBrush(QBrush(COL_NOTE))
            p.setPen(QPen(COL_SELECT, 2 if selected else 1) if selected
                     else QPen(COL_NOTE_BORDER, 1))
        p.drawRoundedRect(rect, 3, 3)

    def resizeEvent(self, ev) -> None:  # noqa: N802 (Qt naming)
        """Full-resize adaptation (design 12.2-5): re-clamp the scroll range so
        nothing can go out of bounds, drop the stale background, notify bars.
        v3 P7: also recompute row_h from the visible-octave choice, so the
        zoom level stays meaningful as the window grows/shrinks."""
        self._apply_row_h()
        self._clamp_scroll()
        self.viewportChanged.emit()
        super().resizeEvent(ev)

    # ------------------------------------------------------------------
    # hit testing / interaction
    # ------------------------------------------------------------------

    def _hit_note(self, x: float, y: float):
        pitch = self.y_to_pitch(y)
        tick = self.x_to_tick(x)
        for note in reversed(self.engine.sorted_notes()):
            start, p_, _v, ln = note
            if p_ == pitch and start <= tick <= start + ln:
                return note
        return None

    def _snap(self, tick: int) -> int:
        if not self.snap:                        # ~ toggles snap off (design 12.5)
            return int(tick)
        g = self.engine.grid_len()
        return int(round(tick / g)) * g

    def _rubber_rect(self) -> QRect:
        d = self._drag
        x0, y0 = d["start"]
        x1, y1 = d["cur"]
        return QRect(QPoint(int(min(x0, x1)), int(min(y0, y1))),
                     QPoint(int(max(x0, x1)), int(max(y0, y1)))).normalized()

    def _prune_selection(self) -> None:
        """v4 F5-7 (design.md 14.5-7): drop stale tuples left by engine-side
        replacement (step-commit replacing the dragged note by value, undo,
        phone edits). One distillation on every opPerformed path."""
        self.selection = {n for n in self.selection if n in self.engine.notes}

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        x, y = ev.position().x(), ev.position().y()
        g = self.engine
        if ev.button() == Qt.LeftButton:
            if x < KEY_W:                              # keyboard column preview
                pitch = self.y_to_pitch(y)
                if BOT_PITCH <= pitch <= TOP_PITCH:
                    self._drag = {"kind": "preview", "pitch": pitch}
                    self.pressed_pitch = pitch         # v3 P8: pressed-state overlay
                    self.previewNote.emit(pitch, True)
                return
            if y < RULER_H:                            # ruler click locates too
                g.set_cursor_tick(int(self.x_to_tick(x)))
                self.follow_cursor()
                self.opPerformed.emit("locate")
                return
            if self.tool == "paint":                   # paint tool (key 2)
                pitch = self.y_to_pitch(y)
                start = self._snap(int(self.x_to_tick(x)))
                note = (start, pitch, self.paint_velocity, g.grid_len())
                if note not in g.notes:
                    g.add_note(start, pitch, self.paint_velocity, g.grid_len())
                    # v4 F5-6: audible feedback on the painted pitch (GS-only,
                    # never requires a phone connection - design 14.7)
                    self.previewNote.emit(pitch, True)
                    self._paint_off = pitch            # off at release
                self._drag = {"kind": "paint"}
                return
            if self.tool == "erase":                   # v4 F5: eraser tool
                note = self._hit_note(x, y)
                if note is not None:
                    g.delete_notes([note])
                    self.selection.discard(note)
                    self.opPerformed.emit("delete")
                self._drag = {"kind": "erase"}         # drag deletes along the way
                return
            if self.tool == "split":                   # v4 F5: scissors tool
                note = self._hit_note(x, y)
                if note is not None:
                    at = self._snap(int(self.x_to_tick(x)))
                    start, _p, _v, ln = note
                    at = max(start + 1, min(start + ln - 1, at))
                    res = g.split_note(note, at)
                    if res is None:
                        self.statusMessage.emit(
                            "分割点太靠边(两侧各需至少一格)")
                    else:
                        self.selection = {res[0], res[1]}
                    self.opPerformed.emit("split")
                return
            note = self._hit_note(x, y)
            if note is not None:                       # select / move / resize
                mods = ev.modifiers()
                if mods & Qt.ControlModifier:          # Ctrl = symmetric difference
                    self.selection.symmetric_difference_update({note})
                elif mods & Qt.ShiftModifier:          # v4 F5-4: Shift = add
                    self.selection.add(note)
                else:
                    self.selection = {note}
                near_edge = self.tick_to_x(note[0] + note[3]) - x <= 6
                orig = {n: n for n in self.selection}
                self._drag = {"kind": "resize" if near_edge else "move",
                              "start": (x, y), "orig": orig,
                              "preview": dict(orig), "moved": False}
            else:                                      # locate or rubber band
                if not (ev.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
                    self.selection.clear()
                g.set_cursor_tick(int(self.x_to_tick(x)))
                self._drag = {"kind": "rubber", "start": (x, y), "cur": (x, y)}
            self.follow_cursor()
            self._prune_selection()
            self.opPerformed.emit("locate")
        elif ev.button() == Qt.RightButton:
            note = self._hit_note(x, y)
            if note is not None:                       # delete one / selection
                targets = self.selection if note in self.selection else {note}
                self.engine.delete_notes(list(targets))
                self.selection.difference_update(targets)
                self.opPerformed.emit("delete")
            else:
                self._drag = {"kind": "rubdel", "start": (x, y), "cur": (x, y)}
        self.update()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if not self._drag:
            return
        x, y = ev.position().x(), ev.position().y()
        d = self._drag
        if d["kind"] == "preview":
            pitch = self.y_to_pitch(y)
            if pitch != d["pitch"] and BOT_PITCH <= pitch <= TOP_PITCH:
                self.previewNote.emit(d["pitch"], False)
                self.previewNote.emit(pitch, True)
                d["pitch"] = pitch
                self.pressed_pitch = pitch             # overlay follows the slide
                self.update()
            return
        if d["kind"] in ("rubber", "rubdel"):
            d["cur"] = (x, y)
            if d["kind"] == "rubber":
                self.selection = set(self._notes_in_rect(self._rubber_rect()))
            self.update()
            return
        if d["kind"] == "paint":
            pitch = self.y_to_pitch(y)
            start = self._snap(int(self.x_to_tick(x)))
            note = (start, pitch, self.paint_velocity, self.engine.grid_len())
            if BOT_PITCH <= pitch <= TOP_PITCH and note not in self.engine.notes:
                self.engine.add_note(start, pitch, self.paint_velocity, self.engine.grid_len())
                self.opPerformed.emit("paint")
            return
        if d["kind"] == "erase":                   # v4 F5: eraser drag deletes along
            note = self._hit_note(x, y)
            if note is not None:
                self.engine.delete_notes([note])
                self.selection.discard(note)
                self.opPerformed.emit("delete")
            self.update()
            return
        g = self.engine.grid_len()
        d_ticks = (x - d["start"][0]) / self.ppt()
        d_pitch = -int(round((y - d["start"][1]) / self.row_h))
        if d["kind"] == "move":
            # v4 F5-5: below the drag threshold nothing happens (no preview,
            # no moved flag) - a plain click must not jiggle notes
            if not d["moved"] and abs(x - d["start"][0]) + abs(y - d["start"][1]) \
                    < QApplication.startDragDistance():
                return
            if not (ev.modifiers() & Qt.AltModifier):   # Alt = temporary no-snap
                d_ticks = int(round(d_ticks / g)) * g
            else:
                d_ticks = int(d_ticks)
            d["preview"] = {}
            for orig in d["orig"]:
                s, p_, v, ln = orig
                new_pitch = max(0, min(127, p_ + d_pitch))
                new_start = max(0, s + int(d_ticks))
                d["preview"][(s, p_, v, ln)] = (new_start, new_pitch, v, ln)
            d["delta"] = (int(d_ticks), d_pitch)
            d["moved"] = True
        elif d["kind"] == "resize":
            if not d["moved"] and abs(x - d["start"][0]) + abs(y - d["start"][1]) \
                    < QApplication.startDragDistance():
                return
            d["preview"] = {}
            for orig in d["orig"]:
                s, p_, v, ln = orig
                d["preview"][(s, p_, v, ln)] = (s, p_, v, max(g, ln + int(d_ticks)))
            d["delta"] = (0, 0)
            d["moved"] = True
        self.update()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        d = self._drag
        if not d:
            return
        self._drag = None
        if d["kind"] == "preview":
            self.previewNote.emit(d["pitch"], False)
            self.pressed_pitch = None                 # v3 P8: overlay released
            self.update()
            return
        if d["kind"] == "paint":                      # v4 F5-6: preview note off
            if self._paint_off is not None:
                self.previewNote.emit(self._paint_off, False)
                self._paint_off = None
            self.update()
            return
        if d["kind"] == "erase":                      # v4 F5: drag erase done
            self.update()
            return
        if d["kind"] == "rubdel":
            if self.selection:
                self.engine.delete_notes(list(self.selection))
                self.selection.clear()
                self.opPerformed.emit("delete")
            self.update()
            return
        if d["kind"] == "move" and d.get("moved"):
            dt, dp = d.get("delta", (0, 0))
            if dt or dp:
                moved = self.engine.move_notes(list(d["orig"]), dt, dp)
                self.selection = set(moved)
                self.opPerformed.emit("move")
        elif d["kind"] == "resize" and d.get("moved"):
            for orig, cur in d["preview"].items():
                if cur[3] != orig[3]:
                    new = self.engine.resize_note(orig, cur[3])
                    if new:
                        self.selection = {new} if len(d["orig"]) == 1 else self.selection
            self.opPerformed.emit("resize")
        self._prune_selection()               # v4 F5-7: drop engine-replaced tuples
        self.update()

    def _notes_in_rect(self, rect: QRect):
        out = []
        for start, pitch, vel, ln in self.engine.notes:
            x0, x1 = self.tick_to_x(start), self.tick_to_x(start + ln)
            y0, y1 = self.pitch_to_y(pitch), self.pitch_to_y(pitch) + self.row_h
            if QRectF(min(x0, x1), y0, abs(x1 - x0), self.row_h).intersects(QRectF(rect)):
                out.append((start, pitch, vel, ln))
        return out

    # ------------------------------------------------------------------
    # wheel / keys
    # ------------------------------------------------------------------

    def wheelEvent(self, ev) -> None:  # noqa: N802
        # v4 F6 (design.md 14.6): plain wheel = vertical (user=True pauses the
        # vertical auto-follow until the next data/cursor change); Shift+wheel
        # = horizontal (the old plain-wheel behavior), Ctrl+wheel = zoom (kept)
        d = ev.angleDelta()
        mods = ev.modifiers()
        if mods & Qt.ControlModifier:                       # zoom at pointer
            x = ev.position().x()
            anchor_tick = self.x_to_tick(x)
            factor = 1.15 if d.y() > 0 else 1 / 1.15
            self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, self.zoom * factor))
            self.set_scroll_x(anchor_tick * self.ppt() - (x - KEY_W))
        elif mods & Qt.ShiftModifier:                       # horizontal (tilt aware)
            self.set_scroll_x(self.scroll_x + (d.y() + d.x()) / 120 * 60)
        else:                                               # vertical (pauses follow)
            self.set_scroll_y(self.scroll_y - int(d.y() / 120 * 3 * self.row_h),
                              user=True)
        self.update()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        # X Studio alignment (design 12.5): 1-6 = grid, ~ = snap,
        # Ctrl+Z/Y = undo/redo, Backspace/Delete = delete selection,
        # F1/F2 = select/paint tools. Space rest is a deliberate deviation.
        g = self.engine
        k, mods = ev.key(), ev.modifiers()
        if k == Qt.Key_Space:
            g.rest()
            self.follow_data_change()
            self.opPerformed.emit("rest")
        elif k == Qt.Key_Z and mods & Qt.ControlModifier and not mods & Qt.ShiftModifier:
            if g.undo():
                self.follow_data_change()
                self.opPerformed.emit("undo")
        elif (k == Qt.Key_Y and mods & Qt.ControlModifier) or \
             (k == Qt.Key_Z and mods & (Qt.ControlModifier | Qt.ShiftModifier)):
            if g.redo():
                self.follow_data_change()
                self.opPerformed.emit("redo")
        elif k in (Qt.Key_Backspace, Qt.Key_Delete):        # both: delete selection only
            if self.selection:
                g.delete_notes(list(self.selection))
                self.selection.clear()
                self.opPerformed.emit("delete")
        elif k in (Qt.Key_Enter, Qt.Key_Return):
            self.auditionToggle.emit()
        elif k in GRID_KEY_TARGETS:
            self.gridTarget.emit(GRID_KEY_TARGETS[k])
        elif k == Qt.Key_QuoteLeft:                         # ~ snap toggle
            self.snap = not self.snap
            self.snapChanged.emit(self.snap)
        elif k == Qt.Key_F1:
            self.tool = "select"
            self.toolChanged.emit("select")
        elif k == Qt.Key_F2:
            self.tool = "paint"
            self.toolChanged.emit("paint")
        elif k == Qt.Key_F3:                  # v4 F5: eraser tool
            self.tool = "erase"
            self.toolChanged.emit("erase")
        elif k == Qt.Key_F4:                  # v4 F5: scissors tool
            self.tool = "split"
            self.toolChanged.emit("split")
        elif k == Qt.Key_Left:
            g.set_cursor_tick(g.cursor - g.grid_len())
            self.follow_cursor()                            # pure nav: no follow reset (12.2-4)
            self.opPerformed.emit("locate")
        elif k == Qt.Key_Right:
            g.set_cursor_tick(g.cursor + g.grid_len())
            self.follow_cursor()
            self.opPerformed.emit("locate")
        elif k == Qt.Key_Up or k == Qt.Key_Down:
            step = 12 if mods & (Qt.ControlModifier | Qt.ShiftModifier) else 1
            delta = -step if k == Qt.Key_Up else step
            if self.selection:                              # move selected notes (data change)
                moved = g.move_notes(list(self.selection), 0, delta)
                self.selection = set(moved)
                self.follow_data_change()
                self.opPerformed.emit("move")
            else:                                           # move the edit row (pure nav)
                self.edit_row = max(BOT_PITCH, min(TOP_PITCH, self.edit_row + delta))
                self.follow_cursor()
                self.opPerformed.emit("locate")
        elif k == Qt.Key_A and mods & Qt.ControlModifier:
            self.selection = set(g.notes)
        elif k == Qt.Key_Escape:
            self.selection.clear()
        else:
            super().keyPressEvent(ev)
            return
        self.update()

    # ------------------------------------------------------------------
    # external hooks (app.py)
    # ------------------------------------------------------------------

    def focus_content(self) -> None:
        """v3 P7 (design 13.4) toolbar '聚焦' entry: center the view on the
        selection (midpoint of its time span / average pitch) or, with no
        selection, on the cursor tick / edit row. Pure navigation - like
        left/right keys it must NOT reset suppress_follow (12.2-4)."""
        self._clamp_scroll()
        if self.selection:
            starts = [n[0] for n in self.selection]
            ends = [n[0] + n[3] for n in self.selection]
            anchor_tick = (min(starts) + max(ends)) / 2.0
            avg_pitch = sum(n[1] for n in self.selection) / len(self.selection)
        else:
            anchor_tick = float(self.engine.cursor)
            avg_pitch = float(self.edit_row)
        self.scroll_x = max(0.0, anchor_tick * self.ppt() - (self.width() - KEY_W) / 2.0)
        self._clamp_scroll()
        row = max(BOT_PITCH, min(TOP_PITCH, int(round(avg_pitch))))
        cy = self.pitch_to_y(row)
        if cy < RULER_H or cy > self.height() - self.row_h:
            self.scroll_y = max(0, min(self.max_scroll_y(),
                                       (TOP_PITCH - row) * self.row_h - self.grid_h() // 2))
            self.viewportChanged.emit()
        self.update()

    def set_playhead(self, tick) -> None:
        self.playhead = tick
        self.update()

    def refresh(self) -> None:
        """Redraw after engine changed from outside (phone input, undo...)."""
        self.update()


SCROLLBAR_QSS = """
QScrollBar:vertical { background: #1B1D21; width: 14px; margin: 0; }
QScrollBar::handle:vertical { background: #3A4048; min-height: 30px;
    border-radius: 4px; margin: 2px; }
QScrollBar::handle:vertical:hover { background: #5B8DEF; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: #1B1D21; height: 14px; margin: 0; }
QScrollBar::handle:horizontal { background: #3A4048; min-width: 30px;
    border-radius: 4px; margin: 2px; }
QScrollBar::handle:horizontal:hover { background: #5B8DEF; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
"""


class RollPane(QWidget):
    """RollView + vertical/horizontal QScrollBar, mutually synced (design 12.2-3).

    - view -> bars: RollView.viewportChanged re-syncs ranges/values (signals
      blocked, no feedback loop);
    - bars -> view: dragging either scrollbar is a manual scroll -> vertical
      drags set suppress_follow so auto-follow does not fight the user;
    - style matches the X Studio dual-axis scrollbars (dark, thin)."""

    def __init__(self, engine: Engine, parent=None):
        super().__init__(parent)
        self.roll = RollView(engine)
        self.vbar = QScrollBar(Qt.Orientation.Vertical)
        self.hbar = QScrollBar(Qt.Orientation.Horizontal)
        for bar, step in ((self.vbar, DEFAULT_ROW_H), (self.hbar, 60)):
            bar.setSingleStep(step)
            bar.setPageStep(200)
        self.vbar.setRange(0, 0)
        self.hbar.setRange(0, 0)
        corner = QWidget()
        corner.setFixedWidth(14)
        corner.setStyleSheet("background-color: #1B1D21; border: none;")
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.roll, 0, 0)
        lay.addWidget(self.vbar, 0, 1)
        lay.addWidget(self.hbar, 1, 0)
        lay.addWidget(corner, 1, 1)
        self.roll.viewportChanged.connect(self._sync_bars)
        self.vbar.valueChanged.connect(self._v_moved)
        self.hbar.valueChanged.connect(self._h_moved)
        self.setStyleSheet(SCROLLBAR_QSS)
        self._sync_bars()

    # -- bars -> view (manual scroll) --------------------------------------

    def _v_moved(self, value: int) -> None:
        self.roll.set_scroll_y(value, user=True)     # manual: pause auto-follow

    def _h_moved(self, value: int) -> None:
        self.roll.set_scroll_x(float(value))

    # -- view -> bars -------------------------------------------------------

    def _sync_bars(self) -> None:
        # v3 P7: the vertical single step follows the live row height
        self.vbar.setSingleStep(max(1, self.roll.row_h))
        for bar, value, vmax, page in (
                (self.vbar, self.roll.scroll_y, self.roll.max_scroll_y(),
                 max(1, self.roll.grid_h())),
                (self.hbar, int(self.roll.scroll_x), int(self.roll.max_scroll_x()),
                 max(1, self.roll.width() - KEY_W))):
            bar.blockSignals(True)
            bar.setRange(0, max(0, int(vmax)))
            bar.setPageStep(max(1, int(page)))
            bar.setValue(int(value))
            bar.blockSignals(False)
