"""Main window assembly (PySide6) - design.md sections 3, 5, 7.

Threading model (design.md section 3): the WinMM callback runs on a winmm
thread and only does queue.Queue.put; the Qt main thread drains the queue
via a 16 ms QTimer and feeds the engine; midiOut handles are independent.
The callback never touches Qt objects and never calls WinMM APIs.

WinMM discipline (design.md section 1): this program permanently holds the
midiIn device and keeps reading it - it is the only reader (a host that
stops reading deadlocks the Android USB-MIDI pipe; measured with X Studio).
"""

from __future__ import annotations

import queue
import socket
import smf
import time

import companion
import jianpu
import engine as engine_mod
import link as link_mod
import udp_link
import winmm
from companion import (
    APP_VERSION,
    Engine,
    build_song_smf,
    export_jianpu_text,
    export_mid_bytes,
    load_project,
    log_event,
    save_project,
)
from engine import GRIDS

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSpinBox,
    QToolButton,
)

from roll import RollPane

DRAIN_MS = 16          # queue drain period (design.md section 3)
HEARTBEAT_MS = 1000    # 1 Hz bundle (protocol.md section 4)
POLL_MS = 1000         # hotplug poll (protocol.md section 5.3)
AUDITION_TICK_MS = 10
AUDITION_TAIL_MS = 300

TOOLBAR_QSS = """
QToolBar { background: #23262B; border: none; padding: 5px 6px; spacing: 4px;
    border-bottom: 1px solid #3A3F46; }
QToolButton { background: #2E3238; color: #C8CDD6; border: 1px solid #3A3F46;
    border-radius: 4px; min-height: 28px; max-height: 28px; min-width: 44px;
    padding: 0 8px; }
QToolButton[iconBtn="true"] { min-width: 28px; padding: 0 4px; }
QToolButton:hover { background: #3A4048; border-color: #5B8DEF; }
QToolButton:pressed { background: #34528E; }
QToolButton:checked { background: #34528E; border-color: #5B8DEF; color: #FFFFFF; }
QToolButton:disabled { color: #6B7078; background: #26292E; border-color: #2E3238; }
QComboBox, QSpinBox { background: #26292E; color: #C8CDD6; border: 1px solid #3A3F46;
    border-radius: 4px; min-height: 26px; max-height: 26px; padding: 0 6px; }
QComboBox:hover, QSpinBox:hover { border-color: #5B8DEF; }
QComboBox QAbstractItemView { background: #26292E; color: #C8CDD6;
    selection-background-color: #34528E; }
QSpinBox::up-button, QSpinBox::down-button { width: 14px; }
QLabel { color: #C8CDD6; }
"""

# window icon: dev tree keeps assets/companion.ico; the frozen exe gets a copy
# next to it (build_exe.bat copies it into dist/companion/assets/)
_ICON_CANDIDATES = (
    "assets/companion.ico",
    "companion.ico",
)


def _grid_label(index: int) -> str:
    """Toolbar long-form note-value label (design 12.5 table; data/protocol
    index domain untouched)."""
    return engine_mod.GRID_LABEL_LONG[index]


def _find_icon() -> str | None:
    import os
    import sys
    cands = []
    if getattr(sys, "frozen", False):          # exe dir first (portable data dir)
        cands.append(os.path.join(companion.BASE_DIR, "assets", "companion.ico"))
        cands.append(os.path.join(companion.BASE_DIR, "companion.ico"))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cands.append(os.path.join(meipass, "assets", "companion.ico"))
    cands.extend(_ICON_CANDIDATES)
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


class MidiIO:
    """WinMM glue: permanent midiIn reader, phone midiOut, GS wavetable out."""

    def __init__(self, on_message, on_device_change):
        self.enabled = winmm is not None and winmm._winmm is not None
        self.on_message = on_message        # (status, d1, d2, t_ms) -> None
        self.on_device_change = on_device_change
        self.midi_in = winmm.MidiIn() if self.enabled else None
        self.phone_out = winmm.MidiOut() if self.enabled else None
        self.gs_out = winmm.MidiOut() if self.enabled else None
        self.in_name = ""
        self.phone_out_name = ""            # health-check anchor for re-enum (12.1-R9)
        self.udp = None                     # UdpLink, wired by MainWindow (12.6)
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self._callback = None               # keep the MidiInProc reference alive

    # -- input (permanent holder) ------------------------------------------

    def poll_devices(self, preferred_in_id=None) -> None:
        """Hotplug poll + health check (design 12.1-R9). No is_open early
        return: a stale WinMM handle after USB re-enumeration (MIM_CLOSE never
        delivered, user-measured) must be detected by validating the device
        count/name list, then invalidated and reopened by name in the same
        tick. Guardrail: with no devices present we only skip reopening (no
        per-second log spam). While a device is present this never releases a
        healthy handle (design.md section 1 permanent-holder discipline)."""
        if not self.enabled:
            return
        names = winmm.midi_in_names()
        num = len(names)
        if self.midi_in.is_open:
            if num > 0 and self.in_name in names:
                return                        # healthy: nothing to do (regression gate)
            log_event(f"midiIn stale (re-enum?), in_name={self.in_name!r}")
            old_name = self.in_name
            self.midi_in.invalidate()         # best-effort close + handle=None
            self.in_name = ""
            if num <= 0:
                self.on_device_change()
                return                        # reopen guardrail: no device -> wait
            dev_id = names.index(old_name) if old_name in names else 0
            if preferred_in_id is not None and old_name not in names \
                    and preferred_in_id < num:
                dev_id = preferred_in_id
            self.in_name = names[dev_id] if dev_id < num else "?"
            self._callback = self._make_callback()
            rc = self.midi_in.open(dev_id, self._callback)
            if rc == 0:
                log_event(f"midiIn reopened by name dev {dev_id} name {self.in_name!r}")
            else:
                log_event(f"midiIn reopen failed dev {dev_id}: {winmm.error_name(rc)}")
                self.in_name = ""
            self.on_device_change()
            return
        if num <= 0:
            return
        dev_id = preferred_in_id if preferred_in_id is not None else 0
        if dev_id >= num:
            dev_id = 0
        self.in_name = names[dev_id] if dev_id < num else "?"
        self._callback = self._make_callback()
        rc = self.midi_in.open(dev_id, self._callback)
        if rc == 0:
            log_event(f"midiIn opened dev {dev_id} name {self.in_name!r}")
        else:
            log_event(f"midiIn open failed dev {dev_id}: {winmm.error_name(rc)}")
            self.in_name = ""
        self.on_device_change()

    def _make_callback(self):
        def cb(h, msg, inst, p1, p2):       # winmm thread: enqueue only
            if msg is None:
                return
            m = int(msg) & 0xFFFFFFFF
            if m == winmm.MIM_DATA:
                p1 = int(p1 or 0) & 0xFFFFFFFF
                t = int(p2 or 0) & 0xFFFFFFFF
                self.queue.put((p1 & 0xFF, (p1 >> 8) & 0xFF, (p1 >> 16) & 0xFF, t))
            elif m in (winmm.MIM_OPEN, winmm.MIM_CLOSE):
                self.queue.put((0xF8, 0, m, 0))     # internal marker
        return cb

    def close_input(self) -> None:
        if self.midi_in is not None and self.midi_in.is_open:
            log_event(f"midiIn closed name {self.in_name!r}")
            self.midi_in.close()
        self.in_name = ""
        self.on_device_change()

    # -- outputs -----------------------------------------------------------

    def attach_phone_out(self) -> bool:
        """Open / health-check the phone's output direction (design 12.1-R9-M2):
        the midiOut handle belongs to the same replaced USB device instance as
        the input, so a healthy check validates the recorded name against the
        enumeration instead of trusting is_open; stale -> close + reopen by
        name (same anchor as the input)."""
        if not self.enabled:
            return False
        if self.phone_out.is_open:
            names = winmm.midi_out_names()
            if self.phone_out_name and self.phone_out_name in names:
                return True                   # healthy
            log_event(f"phone midiOut stale (re-enum?), name={self.phone_out_name!r}")
            self.phone_out.close()
            self.phone_out_name = ""
        if not self.in_name:
            return False
        names = winmm.midi_out_names()
        dev = None
        for i, name in enumerate(names):
            if name == self.in_name:
                dev = i
                break
        if dev is None:                      # fallback: first non-GS output
            for i, name in enumerate(names):
                if "GS Wavetable" not in name and "Wavetable" not in name:
                    dev = i
                    break
        if dev is None:
            return False
        rc = self.phone_out.open(dev)
        if rc == 0:
            self.phone_out_name = names[dev]
            log_event(f"phone midiOut opened dev {dev} name {names[dev]!r}")
            return True
        log_event(f"phone midiOut open failed dev {dev}: {winmm.error_name(rc)}")
        return False

    def open_gs(self) -> bool:
        """Open the GS Wavetable synth (exclusive). One attempt per call; never
        latched (12.4-2): every ensure_gs() retries once, so the user can
        recover by closing the occupying program."""
        if not self.enabled:
            return False
        if self.gs_out.is_open:
            return True
        dev = winmm.find_out_device("GS Wavetable")
        if dev is None:
            dev = winmm.find_out_device("Wavetable")
        if dev is None:
            dev = 0                          # OUT[0] per design.md section 6.6
        rc = self.gs_out.open(dev)
        if rc == 0:
            log_event(f"GS midiOut opened dev {dev}")
            return True
        log_event(f"GS midiOut open failed: {winmm.error_name(rc)} (ALLOCATED=4)")
        return False

    def ensure_gs(self) -> bool:
        """Lazy-open wrapper (design 12.4-1): open_gs if not open yet, True if
        the GS handle is usable afterwards. Used by monitor-ON and keyboard
        preview so sound never silently no-ops on a closed synth."""
        return self.open_gs()

    def send_phone(self, triples) -> int:
        """PC->phone outbound with single-path arbitration (protocol.md 9.4):
        a live USB midiOut session wins; otherwise an active UDP session (the
        phone contacted us within 3 s) carries the bundle to its last source
        address. Never both paths (double heartbeat would corrupt seq deltas)."""
        triples = list(triples)
        if self.phone_out.is_open:
            fails = 0
            for status, d1, d2 in triples:
                if self.phone_out.send_short(status, d1, d2) != 0:
                    fails += 1
            return fails
        if self.udp is not None and self.udp.has_session():
            return self.udp.send_event(triples)
        return len(triples)

    def reopen_phone_out_by_name(self) -> bool:
        """Heartbeat-failure self-heal (design 12.1-R9-M2): close the possibly
        stale midiOut handle and reopen anchored on the input device name."""
        if not self.enabled:
            return False
        if self.phone_out.is_open:
            log_event(f"phone midiOut reopen by name (was {self.phone_out_name!r})")
            self.phone_out.close()
            self.phone_out_name = ""
        return self.attach_phone_out()

    def send_gs(self, status: int, d1: int, d2: int) -> None:
        if self.gs_out is not None and self.gs_out.is_open:
            self.gs_out.send_short(status, d1, d2)

    def gs_all_notes_off(self) -> None:
        if self.gs_out is not None and self.gs_out.is_open:
            self.gs_out.send_all_notes_off(0)
            self.gs_out.send_sustain_off(0)

    def shutdown(self) -> None:
        if self.gs_out is not None:
            self.gs_out.close()
        if self.phone_out is not None:
            self.phone_out.close()
        if self.midi_in is not None and self.midi_in.is_open:
            self.midi_in.close()


class Audition:
    """From-the-top playback of committed notes via the GS synth (Enter).

    v2 (design 12.4-3a/b): audition lives on channel 2 (0x91/0x81) so it can
    never be cut short by monitor-throughput NoteOffs of the same pitch on the
    phone's own channel; stop() clears only ch2 - it must not send a global
    All-Notes-Off, which would kill monitor-throughput sustained notes on the
    phone's channel (cleanup stays inside its own channel domain)."""

    AUD_ON = 0x91
    AUD_OFF = 0x81

    def __init__(self, io: MidiIO, on_state):
        self.io = io
        self.on_state = on_state
        self.playing = False
        self._events = []
        self._idx = 0
        self._ms_per_tick = 2.5
        self._t0 = 0.0
        self._sounding = set()
        self._on_playhead = None
        self.timer = QTimer()
        self.timer.setInterval(AUDITION_TICK_MS)
        self.timer.timeout.connect(self._tick)

    def start(self, notes, bpm: int, end_tick: int, on_playhead) -> None:
        if self.playing:
            self.stop()
            return
        if (self.io.gs_out is None or not self.io.gs_out.is_open) and not self.io.open_gs():
            self.on_state("GS Wavetable open failed (exclusive); audition unavailable")
            return
        self._events = []
        for start, pitch, vel, ln in sorted(notes, key=lambda n: (n[0], n[1])):
            self._events.append((start, 1, pitch, vel))          # on
            self._events.append((start + ln, 0, pitch, 0))       # off
        self._events.sort(key=lambda e: (e[0], e[1]))
        self._idx = 0
        self._sounding = set()
        self._ms_per_tick = 60000.0 / (engine_mod.clamp_bpm(bpm) * 480.0)
        self._t0 = time.monotonic() * 1000.0
        self._on_playhead = on_playhead
        self.playing = True
        self.timer.start()
        self.on_state(None)

    def stop(self) -> None:
        if not self.playing:
            return
        self.timer.stop()
        self.playing = False
        for pitch in list(self._sounding):
            self.io.send_gs(self.AUD_OFF, pitch, 0)      # ch2 only (12.4-3b)
        self._sounding.clear()
        # NOTE: no global all-notes-off here - monitor throughput on the
        # phone's own channel must survive an audition stop (design 12.4-3b)
        if self._on_playhead:
            self._on_playhead(None)
        self.on_state(None)

    def toggle(self, notes, bpm, end_tick, on_playhead) -> None:
        if self.playing:
            self.stop()
        else:
            self.start(notes, bpm, end_tick, on_playhead)

    def _tick(self) -> None:
        now = time.monotonic() * 1000.0
        playhead = (now - self._t0) / self._ms_per_tick
        while self._idx < len(self._events) and self._events[self._idx][0] <= playhead:
            tick, kind, pitch, vel = self._events[self._idx]
            if kind == 1:
                self.io.send_gs(self.AUD_ON, pitch, vel)
                self._sounding.add(pitch)
            else:
                self.io.send_gs(self.AUD_OFF, pitch, 0)
                self._sounding.discard(pitch)
            self._idx += 1
        self._on_playhead(playhead if self._idx < len(self._events) else None)
        if self._idx >= len(self._events) and (now - self._t0) > self._end_ms():
            self.stop()

    def _end_ms(self) -> float:
        last = self._events[-1][0] if self._events else 0
        return last * self._ms_per_tick + AUDITION_TAIL_MS


class MainWindow(QMainWindow):
    """Toolbar + piano roll + WinMM I/O + protocol heartbeat (design 7.1/12)."""

    def __init__(self, winmm_enabled: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"MidiCompanion v{APP_VERSION}")
        # v4 F1 (design 14.1-3): hard minimum width BEFORE the initial resize
        # so no window width can clip the fixed two-row toolbar's right end.
        self.setMinimumWidth(1280)
        self.resize(1280, 760)
        self._hb_fail_streak = 0            # consecutive heartbeat failures (12.1-R9-M2)

        self.engine = Engine()
        self.bpm = engine_mod.DEFAULT_BPM
        self.monitor_on = False
        self._phone_was_online = False
        # v3 P11 jianpu export defaults (design 13.8 Phase B-2)
        self._jp_key = "auto"
        self._jp_resolution = 8
        self._jp_chord_policy = "melody"
        self._link = link_mod.LinkState()
        self._seq = link_mod.SeqGen()
        self._features = (link_mod.FEATURE_AUDITION | link_mod.FEATURE_BPM_SYNC |
                          link_mod.FEATURE_UDP)          # bit4 (12.9)

        # -- central roll (pane = view + scrollbars) -----------------------
        self.roll_pane = RollPane(self.engine)
        self.roll = self.roll_pane.roll
        self.setCentralWidget(self.roll_pane)
        self.roll.opPerformed.connect(self._on_roll_op)
        self.roll.auditionToggle.connect(self._toggle_audition)
        self.roll.previewNote.connect(self._preview_note)
        self.roll.gridTarget.connect(self._on_grid_combo)
        self.roll.snapChanged.connect(self._on_snap_changed)
        self.roll.statusMessage.connect(
            lambda msg: self.statusBar().showMessage(msg, 3000))
        self.roll.toolChanged.connect(self._set_tool)

        # -- toolbar (uniform 28px buttons, X Studio grouping) --------------
        # v3 P10 (design 13.7): every action lives on a QToolButton via
        # setDefaultAction, so the shared QSS (28px height) styles all of
        # them - bare QAction items rendered small/uneven before.
        # v4 F1 (design 14.1): fixed two rows (no dynamic wrap/collapse) +
        # setMinimumWidth(1280) so no width can clip the rightmost controls.
        tb = self.toolbar = self.addToolBar("main")
        tb.setMovable(False)
        tb.setFixedHeight(42)
        tb.setStyleSheet(TOOLBAR_QSS)

        act_new = QAction("新建", self)
        act_new.setShortcut("Ctrl+N")
        act_new.triggered.connect(self._new_project)
        tb.addWidget(_tool_button("", action=act_new))
        act_open = QAction("打开", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self._open_project)
        tb.addWidget(_tool_button("", action=act_open))
        act_save = QAction("保存", self)
        act_save.setShortcut("Ctrl+S")
        act_save.triggered.connect(self._save_now)
        tb.addWidget(_tool_button("", action=act_save))
        tb.addSeparator()

        self.act_undo = QAction("撤销", self)
        self.act_undo.setShortcut("Ctrl+Z")
        self.act_undo.triggered.connect(self._undo)
        tb.addWidget(_tool_button("", action=self.act_undo))
        self.act_redo = QAction("重做", self)
        self.act_redo.setShortcut("Ctrl+Y")
        self.act_redo.triggered.connect(self._redo)
        tb.addWidget(_tool_button("", action=self.act_redo))
        # v3 P3/P10: renamed from 休止 to the jianpu rest "空音 0" (phone P3
        # alignment); engine/CC114 semantics untouched (protocol.md 3.1)
        act_rest = QAction("空音 0", self)
        act_rest.setToolTip("空音 0(简谱休止符):空占一格,光标推进(Space 同效)")
        act_rest.triggered.connect(self._rest)
        tb.addWidget(_tool_button("", action=act_rest))
        tb.addSeparator()

        # v3 P4/P10: playhead remote, same entry as phone CC116 (_cursor_op)
        act_home = QAction("⏮", self)
        act_home.setToolTip("光标回开头(tick 0)")
        act_home.triggered.connect(lambda: self._cursor_op(3))
        tb.addWidget(_tool_button("", action=act_home, icon=True))
        act_cur_left = QAction("◀", self)
        act_cur_left.setToolTip("光标左移一格")
        act_cur_left.triggered.connect(lambda: self._cursor_op(1))
        tb.addWidget(_tool_button("", action=act_cur_left, icon=True))
        act_cur_right = QAction("▶", self)
        act_cur_right.setToolTip("光标右移一格")
        act_cur_right.triggered.connect(lambda: self._cursor_op(2))
        tb.addWidget(_tool_button("", action=act_cur_right, icon=True))

        # ---- row 2 (v4 F1: 监听/视图/参数/工具/导出) -----------------------
        self.addToolBarBreak()
        tb2 = self.toolbar2 = self.addToolBar("edit")
        tb2.setMovable(False)
        tb2.setFixedHeight(40)
        tb2.setStyleSheet(TOOLBAR_QSS)

        self.btn_monitor = _tool_button("监听", checkable=True)
        self.btn_monitor.setToolTip(
            "实时监听:手机任意通道音符/延音(CC64)不等提交,直通 GS Wavetable(独占)")
        self.btn_monitor.toggled.connect(self._toggle_monitor)
        tb2.addWidget(self.btn_monitor)
        self.btn_audition = _tool_button("试听", checkable=True)
        self.btn_audition.setToolTip("从头试听已录入音符(Enter 同效)")
        self.btn_audition.clicked.connect(self._toggle_audition)
        tb2.addWidget(self.btn_audition)
        tb2.addSeparator()

        # v3 P7: visible-octave zoom for the keyboard rows (design 13.4)
        tb2.addWidget(_make_label("琴键"))
        self.combo_keys = QComboBox()
        for n in (1, 2, 3, 4):
            self.combo_keys.addItem(f"{n} 个八度")
        self.combo_keys.setCurrentIndex(1)              # default 2 octaves
        self.combo_keys.currentIndexChanged.connect(self._on_keys_zoom)
        tb2.addWidget(self.combo_keys)
        act_focus = QAction("聚焦", self)
        act_focus.setToolTip("视图居中到选中音符(或光标/编辑行)区域")
        act_focus.triggered.connect(self.roll.focus_content)
        tb2.addWidget(_tool_button("", action=act_focus))

        tb2.addWidget(_make_label("网格"))
        self.combo_grid = QComboBox()
        for i in range(len(GRIDS)):
            self.combo_grid.addItem(_grid_label(i))
        self.combo_grid.setCurrentIndex(engine_mod.DEFAULT_GRID_INDEX)
        self.combo_grid.currentIndexChanged.connect(self._on_grid_combo)
        tb2.addWidget(self.combo_grid)

        tb2.addWidget(_make_label("BPM"))
        self.spin_bpm = QSpinBox()
        self.spin_bpm.setRange(engine_mod.MIN_BPM, engine_mod.MAX_BPM)
        self.spin_bpm.setValue(engine_mod.DEFAULT_BPM)
        self.spin_bpm.valueChanged.connect(self._on_bpm_changed)
        tb2.addWidget(self.spin_bpm)
        # v4 F1 (design 14.1-5): time signature as a combo (was a static
        # "拍号 4/4" QLabel). 4/4 is the only export/backing value today;
        # the combo carries the label without spending extra width.
        self.combo_time = QComboBox()
        self.combo_time.addItem("4/4")
        self.combo_time.setToolTip("拍号(当前固定 4/4,仅导出 meta 用)")
        tb2.addWidget(self.combo_time)
        tb2.addSeparator()

        # v4 F5 (design 14.5-3): the four editor tools as mutually exclusive
        # checkable buttons (X Studio toolbar layout). Shortcuts F1/F2 kept,
        # F3 = eraser, F4 = scissors (grep-verified unoccupied).
        from PySide6.QtGui import QActionGroup
        self._tool_group = QActionGroup(self)
        self._tool_group.setExclusive(True)
        self.act_tool_select = QAction("选中", self)
        self.act_tool_select.setCheckable(True)
        self.act_tool_select.setChecked(True)
        self.act_tool_select.setShortcut("F1")
        self.act_tool_select.setToolTip(
            "选中工具:点选/框选音符,Ctrl 对称差、Shift 加选,拖动移动/右缘改长")
        self.act_tool_select.triggered.connect(lambda: self._set_tool("select"))
        self.act_tool_paint = QAction("画笔", self)
        self.act_tool_paint.setCheckable(True)
        self.act_tool_paint.setShortcut("F2")
        self.act_tool_paint.setToolTip("画笔工具:点击/拖拽放置音符(落音有声)")
        self.act_tool_paint.triggered.connect(lambda: self._set_tool("paint"))
        self.act_tool_erase = QAction("橡皮", self)
        self.act_tool_erase.setCheckable(True)
        self.act_tool_erase.setShortcut("F3")
        self.act_tool_erase.setToolTip("橡皮工具:点击/拖拽删除音符")
        self.act_tool_erase.triggered.connect(lambda: self._set_tool("erase"))
        self.act_tool_split = QAction("分割", self)
        self.act_tool_split.setCheckable(True)
        self.act_tool_split.setShortcut("F4")
        self.act_tool_split.setToolTip("分割工具:点击音符一分为二(两侧各保底一格)")
        self.act_tool_split.triggered.connect(lambda: self._set_tool("split"))
        for act in (self.act_tool_select, self.act_tool_paint,
                    self.act_tool_erase, self.act_tool_split):
            self._tool_group.addAction(act)
            tb2.addWidget(_tool_button("", action=act, icon=True))
        tb2.addSeparator()

        act_export = QAction("导出 MID", self)
        act_export.triggered.connect(self._export_mid)
        tb2.addWidget(_tool_button("", action=act_export))
        # v3 P11 (design 13.8): Phase A converter + literal-name txt export
        act_export_jp = QAction("导出简谱", self)
        act_export_jp.setToolTip("导出数字简谱 txt(jianpu-ly 语法;"
                                 "转 PDF 需自装 LilyPond)")
        act_export_jp.triggered.connect(self._export_jianpu)
        tb2.addWidget(_tool_button("", action=act_export_jp))

        # v4 F1 (design 14.1-4 fallback ②, applied after the real-screen
        # PrintWindow check showed lbl_phone clipped at the 1280 minimum:
        # row-2 sizeHint measured 1331 > 1280): the phone status label lives
        # in the statusBar as a permanent widget (lbl_udp precedent,
        # app.py:601) instead of the toolbar, so no window width clips it.
        self.lbl_phone = _make_label("手机:-- ")
        self.statusBar().addPermanentWidget(self.lbl_phone)

        # -- MIDI I/O + UDP --------------------------------------------------
        self.io = MidiIO(self._route_message, self._on_device_change)
        self.audition = Audition(self.io, self._audition_state)
        # MCX-UDP (design 12.6): always listening; USB wins whenever alive
        self.udp = udp_link.UdpLink(on_triples=self._on_udp_triples,
                                    log=log_event)
        self.udp.start(socket.gethostname(), APP_VERSION,
                       lambda: bool(self.io.enabled and self.io.midi_in is not None
                                    and self.io.midi_in.is_open))
        self.io.udp = self.udp                          # outbound arbitration hook
        self.lbl_udp = QLabel("")
        self.lbl_udp.setStyleSheet("color: #8A9099; padding: 0 8px;")
        self.statusBar().addPermanentWidget(self.lbl_udp)
        self._udp_timer = QTimer(self)
        self._udp_timer.setInterval(POLL_MS)
        self._udp_timer.timeout.connect(self._update_udp_label)
        self._udp_timer.start()
        self._update_udp_label()
        self.statusBar().showMessage("设备扫描中...")
        if winmm_enabled and self.io.enabled:
            self.io.poll_devices()
            self.io.attach_phone_out()
            self._drain_timer = QTimer(self)
            self._drain_timer.setInterval(DRAIN_MS)
            self._drain_timer.timeout.connect(self._drain)
            self._drain_timer.start()
            self._hb_timer = QTimer(self)
            self._hb_timer.setInterval(HEARTBEAT_MS)
            self._hb_timer.timeout.connect(self._heartbeat)
            self._hb_timer.start()
            self._poll_timer = QTimer(self)
            self._poll_timer.setInterval(POLL_MS)
            self._poll_timer.timeout.connect(self._poll)
            self._poll_timer.start()
        else:
            self.statusBar().showMessage("无设备待机(纯 UI 模式)" if not winmm_enabled
                                         else "WinMM 不可用")
        self._sync_enabled_state()

    # ------------------------------------------------------------------
    # toolbar helpers / state sync
    # ------------------------------------------------------------------

    def _on_roll_op(self, _what: str) -> None:
        # v4 F5-7 (design.md 14.5-7): every opPerformed path distills the
        # selection against the live engine notes (drag replace, undo, split)
        self.roll._prune_selection()
        self._sync_enabled_state()

    def _sync_enabled_state(self) -> None:
        self.act_undo.setEnabled(self.engine.can_undo())
        self.act_redo.setEnabled(self.engine.can_redo())

    def _set_tool(self, tool: str) -> None:
        """v4 F5-3 (design.md 14.5-3): the toolbar's four editor-tool buttons
        are the single source of truth - a tool change from any path (button
        click, F1-F4 key, QActionGroup exclusive check) lands here and syncs
        roll.tool; the roll's F-keys update the actions via _on_roll_tool."""
        self.roll.tool = tool
        for act, name in ((self.act_tool_select, "select"),
                          (self.act_tool_paint, "paint"),
                          (self.act_tool_erase, "erase"),
                          (self.act_tool_split, "split")):
            if act.isChecked() != (name == tool):
                act.blockSignals(True)          # avoid re-entering triggered
                act.setChecked(name == tool)
                act.blockSignals(False)

    def _undo(self) -> None:
        if self.engine.undo():
            self.roll.follow_data_change()
            self._sync_enabled_state()

    def _redo(self) -> None:
        if self.engine.redo():
            self.roll.follow_data_change()
            self._sync_enabled_state()

    def _rest(self) -> None:
        self.engine.rest()
        self.roll.follow_data_change()
        self._sync_enabled_state()

    # ------------------------------------------------------------------
    # toolbar edits (grid / bpm / monitor)
    # ------------------------------------------------------------------

    def _on_grid_combo(self, index: int) -> None:
        """Single grid-switch entry (combo, roll keys 1-6, phone CC112): keeps
        the engine, the combo display and the CC102 echo in sync (design 12.5
        acceptance: keys 1-6 must update the PC dropdown)."""
        if not self.engine.set_grid(index):
            return
        if self.combo_grid.currentIndex() != index:   # keys/phone path: sync display
            self.combo_grid.blockSignals(True)
            self.combo_grid.setCurrentIndex(index)
            self.combo_grid.blockSignals(False)
        self.roll.follow_data_change()      # grid switch resumes auto-follow (12.2-4)
        self._sync_enabled_state()
        self._send_state_echo()
        log_event(f"grid -> {index} ({_grid_label(index)})")

    def _on_snap_changed(self, on: bool) -> None:
        self.statusBar().showMessage("吸附:开" if on else "吸附:关(画笔/拖动落自由位置)",
                                     3000)

    def _on_keys_zoom(self, index: int) -> None:
        """v3 P7 (design 13.4): '琴键' combo -> visible octaves (1-4); the
        RollView recomputes row_h, re-clamps scroll, drops its background
        and notifies the scrollbar pane."""
        self.roll.set_octaves_visible(index + 1)

    def _on_bpm_changed(self, value: int) -> None:
        self.bpm = value
        self._send_state_echo()

    def _toggle_monitor(self, on: bool) -> None:
        if on:
            if not self.io.ensure_gs():
                self.btn_monitor.setChecked(False)
                QMessageBox.warning(self, "监听不可用",
                                    "GS 打开失败(可能被其他程序占用);\n"
                                    "稍后重试或先关闭占用程序。")
                return
            self.monitor_on = True
            log_event("monitor on")
        else:
            self.monitor_on = False
            # cleanup order (design 12.4-3d): stop audition (ch2 + timer) first,
            # then a 16-channel CC123+CC64 sweep covering non-default channels
            self._release_gs_sounding()
            log_event("monitor off")
        self._send_state_echo()

    def _release_gs_sounding(self) -> None:
        """Monitor-off / phone-offline GS cleanup (design 12.4-3d): audition
        stop first (no dangling timer), then the full 16-channel sweep so no
        channel keeps a hanging note."""
        self.audition.stop()
        self._send_all_notes_off_all()

    # ------------------------------------------------------------------
    # projects / export
    # ------------------------------------------------------------------

    def _new_project(self) -> None:
        if self.engine.notes and not self._confirm_discard():
            return
        self.audition.stop()
        self.engine.reset()
        self.spin_bpm.blockSignals(True)
        self.spin_bpm.setValue(engine_mod.DEFAULT_BPM)
        self.bpm = engine_mod.DEFAULT_BPM
        self.spin_bpm.blockSignals(False)
        self.combo_grid.blockSignals(True)
        self.combo_grid.setCurrentIndex(engine_mod.DEFAULT_GRID_INDEX)
        self.combo_grid.blockSignals(False)
        self.roll.selection.clear()
        self.roll.edit_row = 60
        self.roll.follow_cursor()
        self._sync_enabled_state()
        self.statusBar().showMessage("已新建工程", 3000)

    def _confirm_discard(self) -> bool:
        ret = QMessageBox.question(self, "新建/打开工程", "当前内容将被丢弃,继续?",
                                   QMessageBox.Yes | QMessageBox.No)
        return ret == QMessageBox.Yes

    def _open_project(self) -> None:
        if self.engine.notes and not self._confirm_discard():
            return
        ok, bpm, err = load_project(self.engine)
        if not ok:
            QMessageBox.warning(self, "打开工程", err or "加载失败")
            return
        self.audition.stop()
        self.bpm = bpm if bpm is not None else self.bpm
        self.spin_bpm.blockSignals(True)
        self.spin_bpm.setValue(self.bpm)
        self.spin_bpm.blockSignals(False)
        self.combo_grid.blockSignals(True)
        self.combo_grid.setCurrentIndex(self.engine.grid_index)
        self.combo_grid.blockSignals(False)
        self.roll.selection.clear()
        self.roll.follow_cursor()
        self._sync_enabled_state()
        self.statusBar().showMessage(f"工程已加载({len(self.engine.notes)} 音符)", 3000)

    def _save_now(self) -> None:
        if save_project(self.engine, self.bpm):
            self.statusBar().showMessage("工程已保存 companion_project.json", 3000)
        else:
            QMessageBox.warning(self, "保存工程", "保存失败(见 companion_log.txt)")

    def _export_mid(self) -> None:
        mf = build_song_smf(self.engine.sorted_notes(), self.bpm)
        payload = smf.toBytes(mf)
        try:
            path = export_mid_bytes(payload)
        except RuntimeError as exc:
            QMessageBox.warning(self, "导出 MID", str(exc))
            return
        log_event(f"export ok: {path} ({len(payload)} bytes, "
                  f"{len(self.engine.notes)} notes, {self.bpm} bpm)")
        QMessageBox.information(self, "导出 MID",
                                f"已导出:{path}\n\n(本机安全钩子约束:导出使用固定\n"
                                f"文件名,拖入 X Studio/Vocaloid 前可自行改名;\n"
                                f"format 1 / 480 PPQ / tempo {self.bpm} / 4-4)")

    def _export_jianpu(self) -> None:
        """v3 P11 Phase B (design 13.8): jianpu txt export via the Phase A
        converter. Options dialog = key / quantization / melody-vs-chord;
        the txt lands in the fixed literal-name chain (jianpu.txt -> _2 -> _3,
        same Mimosa-hook ladder as the .mid export). Phase D (PDF via
        LilyPond) is out of this round - the dialog says so honestly."""
        if self.engine.notes and not self._jianpu_options_confirmed():
            return
        score = jianpu.convert(self.engine.sorted_notes(), self.bpm,
                               key=self._jp_key, resolution=self._jp_resolution,
                               chord_policy=self._jp_chord_policy)
        text = score.to_text()
        try:
            path = export_jianpu_text(text)
        except RuntimeError as exc:
            QMessageBox.warning(self, "导出简谱", str(exc))
            return
        log_event(f"jianpu export ok: {path} ({score.note_count} notes, "
                  f"{score.rest_count} rests, key 1={score.key_name}, "
                  f"{len(self.engine.notes)} engine notes)")
        warn = ("\n\n警告:" + ";".join(score.warnings)) if score.warnings else ""
        QMessageBox.information(
            self, "导出简谱",
            f"已导出:{path}\n\n1={score.key_name}  4/4  4={score.bpm}\n"
            f"音符 {score.note_count} / 休止 {score.rest_count}{warn}\n\n"
            f"(本机安全钩子约束:固定文件名,重导出自动落到 jianpu_2/_3.txt;\n"
            f"用 jianpu-ly 转 PDF 需安装 LilyPond,未装则仅落 txt)")

    def _jianpu_options_confirmed(self) -> bool:
        """One-shot options dialog (design 13.8 Phase B-2). Cancel keeps the
        previous choices; the stored defaults mean a plain click exports."""
        from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                                       QFormLayout, QRadioButton)
        dlg = QDialog(self)
        dlg.setWindowTitle("导出简谱选项")
        form = QFormLayout(dlg)
        combo_key = QComboBox()
        combo_key.addItem("自动", "auto")
        for name in jianpu.KEY_NAMES:
            combo_key.addItem(name, name)
        for name in jianpu.FLAT_NAMES:
            if name not in jianpu.KEY_NAMES:
                combo_key.addItem(name, name)
        combo_key.setCurrentIndex(max(0, combo_key.findData(self._jp_key)))
        combo_res = QComboBox()
        for r, label in ((8, "1/8"), (16, "1/16"), (32, "1/32")):
            combo_res.addItem(label, r)
        combo_res.setCurrentIndex(combo_res.findData(self._jp_resolution))
        rb_mel = QRadioButton("单声部(取最高音)")
        rb_chord = QRadioButton("和弦堆叠(同长组)")
        (rb_chord if self._jp_chord_policy == "chord" else rb_mel).setChecked(True)
        form.addRow("调号", combo_key)
        form.addRow("量化精度", combo_res)
        form.addRow(rb_mel)
        form.addRow(rb_chord)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() != QDialog.Accepted:
            return False
        self._jp_key = combo_key.currentData()
        self._jp_resolution = int(combo_res.currentData())
        self._jp_chord_policy = "chord" if rb_chord.isChecked() else "melody"
        return True

    # ------------------------------------------------------------------
    # audition / preview
    # ------------------------------------------------------------------

    def _toggle_audition(self) -> None:
        self.audition.toggle(self.engine.sorted_notes(), self.bpm,
                             self.engine.song_end_tick(), self.roll.set_playhead)
        self.btn_audition.setChecked(self.audition.playing)
        log_event(f"audition {'on' if self.audition.playing else 'off'}")

    def _audition_state(self, msg) -> None:
        if msg:
            self.statusBar().showMessage(msg, 5000)
        self.btn_audition.setChecked(self.audition.playing)

    def _preview_note(self, pitch: int, is_on: bool) -> None:
        """Keyboard-column click feedback (design 12.4-1/2): lazily open the GS
        synth on first sound; on exclusive-open failure show a status-bar hint
        (no dialog) and retry on the next press - never latched. Channel 2 so
        a monitor-throughput phone note of the same pitch cannot cut it."""
        if is_on:
            if not self.io.ensure_gs():
                self.statusBar().showMessage("GS 打开失败(独占占用),反馈声不可用", 3000)
                return
            self.io.send_gs(0x91, pitch, 100)
        else:
            self.io.send_gs(0x81, pitch, 0)

    # ------------------------------------------------------------------
    # WinMM routing (main thread)
    # ------------------------------------------------------------------

    def _drain(self) -> None:
        while True:
            try:
                status, d1, d2, t = self.io.queue.get_nowait()
            except queue.Empty:
                return
            if status == 0xF8:                       # internal open/close marker
                if d2 == winmm.MIM_CLOSE:
                    log_event("MIM_CLOSE from winmm")
                    self.io.close_input()
                continue
            try:
                self._route_message(status, d1, d2, t)
            except Exception as exc:                 # noqa: BLE001
                log_event(f"route error: {exc!r}")

    def _route_message(self, status: int, d1: int, d2: int, t: int) -> None:
        now = time.monotonic() * 1000.0
        g = self.engine
        if link_mod.is_note_status(status):          # any channel, incl ch16
            pending_before = len(g.pending)
            if (status & 0xF0) == 0x90 and d2 > 0:
                g.note_on(d1, d2, t)
            else:
                g.note_off(d1, t)
            committed = len(g.pending) < pending_before
            if self.monitor_on:
                self.io.send_gs(status, d1, d2)      # realtime through (not queued)
                hi = status & 0xF0
                if hi == 0x90:
                    log_event(f"gs on {d1} vel {d2}" if d2 > 0 else f"gs off {d1}")
                elif hi == 0x80:
                    log_event(f"gs off {d1}")
            if committed:
                self.roll.follow_data_change()       # commit resumes auto-follow
            else:
                self.roll.refresh()
            self._sync_enabled_state()
            return
        if link_mod.is_all_notes_off(status, d1):    # panic: any channel CC123
            committed = g.panic_commit()
            if self.monitor_on:
                self._send_all_notes_off_all()
            self.io.gs_all_notes_off()
            if committed:
                self.roll.follow_data_change()
            else:
                self.roll.refresh()
            self._sync_enabled_state()
            log_event(f"panic (CC123): committed {committed} pending group(s)")
            return
        if (status & 0xF0) == 0xB0:
            if d1 == link_mod.CC_SUSTAIN:            # monitor-domain CC64
                if self.monitor_on:
                    self.io.send_gs(status, d1, d2)
                return
            cmd = link_mod.decode_command(status, d1, d2)
            if cmd is None:
                return                               # unknown CC ignored
            name = cmd[0]
            if name == "phone_hb":
                seq, send_fail, keys_active = cmd[1], cmd[2], cmd[3]
                event = self._link.feed_phone_hb(seq, now)
                self._link.send_fail_flag = send_fail
                self._link.keys_active = keys_active
                if event == link_mod.HeartbeatTracker.DESYNC:
                    log_event("phone heartbeat desync -> resync bundle sent")
                    self._heartbeat()                # immediate full bundle (5.2)
                self._phone_online_transition(now)
                self._update_phone_label()
                return
            if name == "proto_major":
                self._link.feed_version(cmd[1], self._link.peer_minor or 0)
                self._update_phone_label()
                return
            if name == "proto_minor":
                self._link.feed_version(self._link.peer_major or link_mod.PROTOCOL_MAJOR, cmd[1])
                self._update_phone_label()
                return
            # command/state CCs 112-116: gated by handshake (protocol.md 6)
            if not self._link.commands_enabled(now):
                return
            if name == "grid_target":
                if self.engine.set_grid(cmd[1]):
                    self.combo_grid.blockSignals(True)
                    self.combo_grid.setCurrentIndex(cmd[1])
                    self.combo_grid.blockSignals(False)
                    self.roll.follow_data_change()
                    self._send_state_echo()
                    log_event(f"phone grid -> {cmd[1]}")
            elif name == "undo":
                self._undo()
                log_event("phone undo")
            elif name == "rest":
                self._rest()
                log_event("phone rest")
            elif name == "audition_toggle":
                self._toggle_audition()
                log_event("phone audition toggle")
            elif name == "cursor_op":
                # v1.2 CC116 (design 13.3): 1/2/3 cursor nav, 4/5 BPM steps.
                # Same entry as the toolbar buttons (_cursor_op) and the
                # keyboard arrows: pure navigation, does not reset
                # suppress_follow; UDP frames funnel through the same
                # _drain -> _route_message pipeline, so USB and WiFi both
                # land here with zero extra routing.
                self._cursor_op(cmd[1], source="phone")
            # (decode_command already rejects CC116 values 0 / 6-127, so the
            # reserved domain can never reach this branch - protocol.md 3.1)

    def _cursor_op(self, op: int, source: str = "toolbar") -> None:
        """Playhead remote (design 13.3/13.7, one implementation for the
        toolbar buttons and the phone CC116): 1 = one grid cell left,
        2 = one cell right, 3 = home (tick 0), 4 = BPM -1, 5 = BPM +1.
        Cursor ops are pure navigation (follow_cursor, suppress_follow
        untouched); BPM steps go through the QSpinBox so CC103 echoes."""
        g = self.engine
        if op == 1:
            g.set_cursor_tick(g.cursor - g.grid_len())
            self.roll.follow_cursor()
            log_event(f"{source} cursor left -> {g.cursor}")
        elif op == 2:
            g.set_cursor_tick(g.cursor + g.grid_len())
            self.roll.follow_cursor()
            log_event(f"{source} cursor right -> {g.cursor}")
        elif op == 3:
            g.set_cursor_tick(0)
            self.roll.follow_cursor()
            log_event(f"{source} cursor home -> 0")
        elif op == 4:
            self._bpm_step(-1, source)
        elif op == 5:
            self._bpm_step(+1, source)
        self._sync_enabled_state()

    def _bpm_step(self, delta: int, source: str = "toolbar") -> None:
        """BPM +/- 1 (design 13.3): the QSpinBox range clamps 40-239 and its
        valueChanged fires _on_bpm_changed -> _send_state_echo (CC103)."""
        self.spin_bpm.setValue(engine_mod.clamp_bpm(self.bpm + delta))
        log_event(f"{source} bpm {'+' if delta > 0 else '-'}1 -> {self.bpm}")

    def _on_udp_triples(self, triples, addr) -> None:
        """MCX-UDP inband events (design 12.6): same pipeline as the WinMM
        callback - just enqueue; the main thread drains uniformly. UDP frames
        never carry the 0xF8 internal marker (real MIDI bytes only)."""
        t = int(time.monotonic() * 1000.0)
        for status, d1, d2 in triples:
            self.io.queue.put((status & 0xFF, d1 & 0x7F, d2 & 0x7F, t))

    def _send_all_notes_off_all(self) -> None:
        for ch in range(16):                     # mirror the phone's panic sweep
            self.io.send_gs(0xB0 | ch, 123, 0)
            self.io.send_gs(0xB0 | ch, 64, 0)

    # ------------------------------------------------------------------
    # heartbeat / online / echo
    # ------------------------------------------------------------------

    def _phone_online_transition(self, now: float) -> None:
        online = self._link.online(now)
        if online and not self._phone_was_online:
            log_event(f"phone online (v{self._link.version_label()}"
                      f"{', degraded' if self._link.degraded else ''})")
            self._send_state_echo()
        elif not online and self._phone_was_online:
            log_event("phone offline -> panic commit + all notes off")
            self.engine.panic_commit()
            if self.monitor_on:
                # setChecked(False) triggers _toggle_monitor(False), which runs
                # the audited release order: audition.stop() then 16-ch sweep
                self.btn_monitor.setChecked(False)   # monitor auto-off (design 6.6)
            else:
                self._release_gs_sounding()
            self.roll.refresh()
            self._sync_enabled_state()
        self._phone_was_online = online

    def _heartbeat(self) -> None:
        now = time.monotonic() * 1000.0
        if self._link.take_resync():
            log_event("resync: full bundle resent")
        seq = self._seq.next()
        self._features = (link_mod.FEATURE_AUDITION | link_mod.FEATURE_BPM_SYNC |
                          (link_mod.FEATURE_MONITOR if self.monitor_on else 0))
        if self.io.phone_out.is_open:
            if self._link.degraded:
                fails = self.io.send_phone(link_mod.alive_bundle(seq))
            else:
                bundle = link_mod.heartbeat_bundle(
                    seq, self.engine.grid_index, self.bpm,
                    self.audition.playing, self._features)
                fails = self.io.send_phone(bundle)
            if fails:
                self._hb_fail_streak += 1
                log_event(f"heartbeat send failures: {fails} "
                          f"(streak {self._hb_fail_streak})")
                # re-enum self-heal (12.1-R9-M2): two consecutive failed bundles
                # -> close the stale midiOut and reopen anchored on in_name
                if self._hb_fail_streak >= 2:
                    self._hb_fail_streak = 0
                    self.io.reopen_phone_out_by_name()
            else:
                self._hb_fail_streak = 0
        self._update_phone_label()

    def _send_state_echo(self) -> None:
        """Immediate CC102/CC103 echo on state change (protocol.md 3.2)."""
        now = time.monotonic() * 1000.0
        if self.io.phone_out.is_open and self._link.commands_enabled(now):
            self.io.send_phone([
                link_mod.cmd(link_mod.CC_GRID_ECHO, self.engine.grid_index),
                link_mod.cmd(link_mod.CC_BPM, link_mod.bpm_to_cc103(self.bpm)),
            ])

    def _poll(self) -> None:
        self.io.poll_devices()
        if self.io.midi_in.is_open:
            self.io.attach_phone_out()
        self._update_phone_label()

    def _update_udp_label(self) -> None:
        """Status-bar permanent label (design 12.6): local candidate IPs (all
        of them - the PC has several NICs), peer addr, loss estimate, and the
        60 s-silence firewall hint (protocol.md 9.6)."""
        udp = self.udp
        if udp is None or not udp.ok:
            self.lbl_udp.setText(f"UDP:{udp_link.DEFAULT_PORT} 未监听(端口被占)")
            return
        ips = udp_link.local_ip_candidates()
        ip_txt = "/".join(ips[:4]) if ips else "本机 IP 未知"
        parts = [f"UDP {ip_txt}:{udp.port}"]
        if udp.peer is not None:
            parts.append(f"对端 {udp.peer[0]}:{udp.peer[1]}")
            if udp.lost:
                parts.append(f"丢包~{udp.lost}")
            if udp.silent_hint():
                parts.append("⚠60s 无包:检查防火墙/同网")
        else:
            parts.append("等待手机探测")
        self.lbl_udp.setText(" · ".join(parts))

    def _on_device_change(self) -> None:
        # (re)open resets the dwParam2 epoch: commit any pending groups so a
        # long-press never leaves a permanently reserved cell
        self.engine.panic_commit()
        name = self.io.in_name or "无设备"
        self.statusBar().showMessage(f"midiIn: {name}"
                                     + ("" if self.io.midi_in.is_open else "(未打开)"))
        self._update_phone_label()

    def _update_phone_label(self) -> None:
        now = time.monotonic() * 1000.0
        link = self._link
        if link.online(now):
            color = "#E8B84B" if link.degraded else "#5BD98D"
            text = f"手机:● v{link.version_label()}"
            if link.degraded:
                text += "(降级:仅音符)"
            if link.send_fail_flag:
                text += " ⚠管道阻塞"
            if link.keys_active:
                text += " ♪弹奏中"
        else:
            color = "#8A9099"
            text = "手机:-- 离线/未连接"
        self.lbl_phone.setText(text)
        self.lbl_phone.setStyleSheet(f"color: {color}; padding: 0 8px;")

    def closeEvent(self, ev) -> None:  # noqa: N802
        self.audition.stop()
        if self.udp is not None:
            self.udp.stop()
        self.io.shutdown()
        log_event("shutdown")
        super().closeEvent(ev)


def _make_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setContentsMargins(6, 0, 2, 0)
    return lbl


def _tool_button(text: str, checkable: bool = False, action: QAction = None,
                 icon: bool = False) -> QToolButton:
    """Uniform toolbar button (design 12.2-6 / 13.7): fixed 28px height via
    QSS, hover/checked states from the shared stylesheet. With action= the
    QAction rides on setDefaultAction so shortcut/triggered/disabled wiring
    is preserved while the button picks up the uniform rendering. icon=True
    (v4 F1, design 14.1-2) applies the narrow QToolButton[iconBtn="true"]
    rule: min-width 28 / padding 0 4px, for symbol-only buttons."""
    btn = QToolButton()
    btn.setText(text)
    btn.setCheckable(checkable)
    btn.setCursor(Qt.PointingHandCursor)
    if icon:
        btn.setProperty("iconBtn", True)
    if action is not None:
        btn.setDefaultAction(action)
        btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
    return btn


def run_gui() -> int:
    app = QApplication.instance() or QApplication([])
    icon_path = _find_icon()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))
        log_event(f"window icon: {icon_path}")
    win = MainWindow()
    if icon_path:
        win.setWindowIcon(QIcon(icon_path))
    win.show()
    log_event(f"gui start v{APP_VERSION}")
    return app.exec()


def run_smoke() -> int:
    """Offscreen assembly smoke test: build the window without any device,
    exercise the v2 UI paths (resize clamp, follow arbitration, grid switch,
    snap toggle, scrollbar sync, release order)."""
    import os as _os
    _os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    win = MainWindow(winmm_enabled=False)
    win.resize(1100, 700)
    win.show()
    win._sync_enabled_state()
    win.roll.follow_cursor()

    def _exercise() -> None:
        roll = win.roll
        # v4 F1 (design 14.1-3): minimum width clamp - resize below 1280 must
        # be clamped so the fixed two-row toolbar can never be clipped
        win.resize(700, 380)
        assert win.width() >= 1280, f"min-width clamp failed: {win.width()}"
        win.resize(1600, 1000)
        # v4 F1 (design 14.1-4) hard gate: every child of both toolbar rows
        # must end inside the toolbar width (nothing clipped at the right end)
        for tbar in (win.toolbar, win.toolbar2):
            from PySide6.QtWidgets import QWidget as _QW
            for child in tbar.findChildren(_QW):
                if child.parent() is tbar and child.isVisible():
                    assert child.geometry().right() <= tbar.width() - 4, \
                        f"{child.__class__.__name__} '{child.objectName()}' " \
                        f"clipped: right {child.geometry().right()} > " \
                        f"{tbar.width() - 4} (toolbar {tbar.width()})"
        # v4 F5-3: four tool buttons exist, are exclusive, checked -> roll.tool
        acts = (win.act_tool_select, win.act_tool_paint,
                win.act_tool_erase, win.act_tool_split)
        assert sum(1 for a in acts if a.isChecked()) == 1
        win.act_tool_erase.trigger()
        assert win.roll.tool == "erase" and win.act_tool_erase.isChecked()
        win.act_tool_select.trigger()
        assert win.roll.tool == "select"
        # F-key path syncs back to the actions (design 14.5-3 two-way sync)
        roll.tool = "paint"
        roll.toolChanged.emit("paint")
        assert win.act_tool_paint.isChecked() and not win.act_tool_erase.isChecked()
        roll.tool = "select"
        roll.toolChanged.emit("select")
        # R1-6 follow arbitration: manual vertical scroll sets suppress_follow,
        # rest keeps it (pure-nav rest? no: rest resumes follow), locate keeps
        roll.set_scroll_y(roll.max_scroll_y(), user=True)
        assert roll.suppress_follow, "manual scroll must pause follow"
        win._rest()                                # data change -> resumes follow
        assert not roll.suppress_follow, "rest must resume auto-follow"
        roll.set_scroll_y(roll.max_scroll_y(), user=True)
        roll.engine.set_cursor_tick(roll.engine.cursor + roll.engine.grid_len())
        roll.follow_cursor()
        assert roll.suppress_follow, "pure navigation must not resume follow"
        # R6 grid keys -> same entry as the combo
        win._on_grid_combo(3)
        assert win.engine.grid_index == 3 and win.combo_grid.currentIndex() == 3
        win.roll.gridTarget.emit(9)
        assert win.engine.grid_index == 9
        # snap toggle
        roll.snap = False
        assert roll._snap(5) == 5
        roll.snap = True
        # scrollbars synced to the view
        pane = win.roll_pane
        assert pane.vbar.maximum() == roll.max_scroll_y()
        # resize extremes: nothing out of bounds
        win.resize(1300, 380)
        win.resize(1600, 1000)
        roll._clamp_scroll()
        assert 0 <= roll.scroll_y <= roll.max_scroll_y()
        assert 0 <= roll.scroll_x <= roll.max_scroll_x()
        # v3 P6 (design 13.3): playline never bleeds into the keyboard column;
        # engine cursor clamps at 0 (arrow-left at home stays at tick 0)
        assert roll.playline_x(0) == 80, roll.playline_x(0)   # KEY_W
        for zx in (0.5, 1.0, 8.0):
            roll.zoom = zx
            for sx in (0, 5000):
                roll.scroll_x = sx
                assert roll.playline_x(roll.engine.cursor) >= 80
        roll.zoom = 1.0
        roll.scroll_x = 0
        g0 = roll.engine.grid_len()
        roll.engine.set_cursor_tick(0)
        assert roll.engine.cursor == 0
        roll.engine.set_cursor_tick(roll.engine.cursor - g0)
        assert roll.engine.cursor == 0, "cursor-below-0 must clamp to 0 (P6-5)"
        # v3 P7 (design 13.4): octave zoom -> row_h changes, scroll stays in
        # range, background rebuilds; ROW_H references are the one constant
        for n in (1, 2, 3, 4):
            win._on_keys_zoom(n - 1)
            assert roll.octaves_visible == n
            assert roll.row_h == max(8, roll.grid_h() // (12 * n + 1))
            assert 0 <= roll.scroll_y <= roll.max_scroll_y()
        win._on_keys_zoom(1)                                  # back to 2 octaves
        # focus_content: cursor-only state lands in a legal domain
        win.roll.engine.set_cursor_tick(480)
        win.roll.focus_content()
        assert 0 <= win.roll.scroll_x <= win.roll.max_scroll_x()
        assert 0 <= win.roll.scroll_y <= win.roll.max_scroll_y()
        # focus with a selection: also legal, suppress_follow untouched
        n = win.roll.engine.add_note(480, 60, 100, 240)
        win.roll.selection = {n}
        win.roll.focus_content()
        assert 0 <= win.roll.scroll_x <= win.roll.max_scroll_x()
        assert 0 <= win.roll.scroll_y <= win.roll.max_scroll_y()
        win.roll.selection.clear()
        win.roll.engine.delete_notes([n])
        # v3 P11 (design 13.8): the Phase A converter runs on engine notes
        n1 = win.roll.engine.add_note(0, 60, 100, 480)
        n2 = win.roll.engine.add_note(480, 62, 100, 480)
        score = jianpu.convert(win.roll.engine.sorted_notes(), win.bpm)
        assert score.to_text().startswith("1=C\n4/4\n4=120\n")
        win.roll.engine.delete_notes([n1, n2])
        # v4 F5 smoke assertions (design 14.5): erase decrements, split undoes
        a = win.roll.engine.add_note(0, 60, 100, 240)
        cnt = len(win.roll.engine.notes)
        win.roll.engine.delete_notes([a])          # erase core path
        assert len(win.roll.engine.notes) == cnt - 1
        assert win.roll.engine.undo() and a in win.roll.engine.notes
        halves = win.roll.engine.split_note(a, 120)
        assert halves == ((0, 60, 100, 120), (120, 60, 100, 120))
        assert win.roll.engine.undo() and a in win.roll.engine.notes
        assert win.roll.engine.redo() and a not in win.roll.engine.notes
        assert win.roll.engine.undo() and a in win.roll.engine.notes
        win.roll.engine.delete_notes([a])
        # release order runs without a device (no GS): must not raise
        win._release_gs_sounding()
        app.quit()

    QTimer.singleShot(300, _exercise)
    return app.exec()
