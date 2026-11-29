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
import smf
import time

import companion
import engine as engine_mod
import link as link_mod
import winmm
from companion import (
    APP_VERSION,
    Engine,
    build_song_smf,
    export_mid_bytes,
    load_project,
    log_event,
    save_project,
)
from engine import GRIDS

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
)

from roll import RollView

DRAIN_MS = 16          # queue drain period (design.md section 3)
HEARTBEAT_MS = 1000    # 1 Hz bundle (protocol.md section 4)
POLL_MS = 1000         # hotplug poll (protocol.md section 5.3)
AUDITION_TICK_MS = 10
AUDITION_TAIL_MS = 300


def _grid_label(index: int) -> str:
    return f"1/{GRIDS[index]}"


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
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self._callback = None               # keep the MidiInProc reference alive

    # -- input (permanent holder) ------------------------------------------

    def poll_devices(self, preferred_in_id=None) -> None:
        """Hotplug poll: open when a device appears, close when it vanishes.
        While a device is present this never releases it (design.md section 1)."""
        if not self.enabled:
            return
        num = winmm.midi_in_count()
        if self.midi_in.is_open:
            return
        if num <= 0:
            return
        dev_id = preferred_in_id if preferred_in_id is not None else 0
        names = winmm.midi_in_names()
        if dev_id >= len(names):
            dev_id = 0
        self.in_name = names[dev_id] if dev_id < len(names) else "?"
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
        """Open the phone's output direction (same device name as the input)."""
        if not self.enabled:
            return False
        if self.phone_out.is_open:
            return True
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
            log_event(f"phone midiOut opened dev {dev} name {names[dev]!r}")
            return True
        log_event(f"phone midiOut open failed dev {dev}: {winmm.error_name(rc)}")
        return False

    def open_gs(self) -> bool:
        """Open the GS Wavetable synth (exclusive). One attempt per call; the
        caller disables monitor on failure and never auto-retries."""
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

    def send_phone(self, triples) -> int:
        """Send short messages to the phone; returns the failure count."""
        if not self.phone_out.is_open:
            return len(triples)
        fails = 0
        for status, d1, d2 in triples:
            if self.phone_out.send_short(status, d1, d2) != 0:
                fails += 1
        return fails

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
    """From-the-top playback of committed notes via the GS synth (Enter)."""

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
            self.io.send_gs(0x80, pitch, 0)
        self._sounding.clear()
        self.io.gs_all_notes_off()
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
                self.io.send_gs(0x90, pitch, vel)
                self._sounding.add(pitch)
            else:
                self.io.send_gs(0x80, pitch, 0)
                self._sounding.discard(pitch)
            self._idx += 1
        self._on_playhead(playhead if self._idx < len(self._events) else None)
        if self._idx >= len(self._events) and (now - self._t0) > self._end_ms():
            self.stop()

    def _end_ms(self) -> float:
        last = self._events[-1][0] if self._events else 0
        return last * self._ms_per_tick + AUDITION_TAIL_MS


class MainWindow(QMainWindow):
    """Toolbar + piano roll + WinMM I/O + protocol heartbeat (design 7.1)."""

    def __init__(self, winmm_enabled: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"MidiCompanion v{APP_VERSION}")
        self.resize(1280, 760)

        self.engine = Engine()
        self.bpm = engine_mod.DEFAULT_BPM
        self.monitor_on = False
        self._phone_was_online = False
        self._link = link_mod.LinkState()
        self._seq = link_mod.SeqGen()
        self._features = (link_mod.FEATURE_AUDITION | link_mod.FEATURE_BPM_SYNC)

        # -- central roll -------------------------------------------------
        self.roll = RollView(self.engine)
        self.setCentralWidget(self.roll)
        self.roll.opPerformed.connect(self._on_roll_op)
        self.roll.auditionToggle.connect(self._toggle_audition)
        self.roll.previewNote.connect(self._preview_note)

        # -- toolbar ------------------------------------------------------
        tb = self.toolbar = self.addToolBar("main")
        tb.setMovable(False)

        act_new = QAction("新建", self)
        act_new.triggered.connect(self._new_project)
        tb.addAction(act_new)
        act_open = QAction("打开", self)
        act_open.triggered.connect(self._open_project)
        tb.addAction(act_open)
        act_save = QAction("保存", self)
        act_save.triggered.connect(self._save_now)
        tb.addAction(act_save)
        tb.addSeparator()

        self.act_undo = QAction("撤销", self)
        self.act_undo.setShortcut("Ctrl+Z")
        self.act_undo.triggered.connect(self._undo)
        tb.addAction(self.act_undo)
        self.act_redo = QAction("重做", self)
        self.act_redo.triggered.connect(self._redo)
        tb.addAction(self.act_redo)
        act_rest = QAction("休止", self)
        act_rest.triggered.connect(self._rest)
        tb.addAction(act_rest)
        tb.addSeparator()

        self.chk_monitor = QCheckBox("监听")
        self.chk_monitor.setToolTip("实时监听:任意通道音符/延音直通 GS Wavetable(独占)")
        self.chk_monitor.toggled.connect(self._toggle_monitor)
        tb.addWidget(self.chk_monitor)
        self.btn_audition = QPushButton("试听")
        self.btn_audition.setCheckable(True)
        self.btn_audition.clicked.connect(self._toggle_audition)
        tb.addWidget(self.btn_audition)
        tb.addSeparator()

        tb.addWidget(_make_label("网格"))
        self.combo_grid = QComboBox()
        for i in range(len(GRIDS)):
            self.combo_grid.addItem(_grid_label(i))
        self.combo_grid.setCurrentIndex(engine_mod.DEFAULT_GRID_INDEX)
        self.combo_grid.currentIndexChanged.connect(self._on_grid_combo)
        tb.addWidget(self.combo_grid)

        tb.addWidget(_make_label("BPM"))
        self.spin_bpm = QSpinBox()
        self.spin_bpm.setRange(engine_mod.MIN_BPM, engine_mod.MAX_BPM)
        self.spin_bpm.setValue(engine_mod.DEFAULT_BPM)
        self.spin_bpm.valueChanged.connect(self._on_bpm_changed)
        tb.addWidget(self.spin_bpm)
        tb.addWidget(_make_label("拍号 4/4"))
        tb.addSeparator()

        act_export = QAction("导出 MID", self)
        act_export.triggered.connect(self._export_mid)
        tb.addAction(act_export)

        self.lbl_phone = _make_label("手机:-- ")
        tb.addWidget(self.lbl_phone)

        # -- MIDI I/O -------------------------------------------------------
        self.io = MidiIO(self._route_message, self._on_device_change)
        self.audition = Audition(self.io, self._audition_state)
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
        self._sync_enabled_state()

    def _sync_enabled_state(self) -> None:
        self.act_undo.setEnabled(self.engine.can_undo())
        self.act_redo.setEnabled(self.engine.can_redo())

    def _undo(self) -> None:
        if self.engine.undo():
            self.roll.follow_cursor()
            self._sync_enabled_state()

    def _redo(self) -> None:
        if self.engine.redo():
            self.roll.follow_cursor()
            self._sync_enabled_state()

    def _rest(self) -> None:
        self.engine.rest()
        self.roll.follow_cursor()
        self._sync_enabled_state()

    # ------------------------------------------------------------------
    # toolbar edits (grid / bpm / monitor)
    # ------------------------------------------------------------------

    def _on_grid_combo(self, index: int) -> None:
        if not self.engine.set_grid(index):
            return
        self.roll.follow_cursor()
        self._sync_enabled_state()
        self._send_state_echo()
        log_event(f"grid -> {index} ({_grid_label(index)})")

    def _on_bpm_changed(self, value: int) -> None:
        self.bpm = value
        self._send_state_echo()

    def _toggle_monitor(self, on: bool) -> None:
        if on:
            if not self.io.open_gs():
                self.chk_monitor.setChecked(False)
                QMessageBox.warning(self, "监听不可用",
                                    "GS Wavetable 打开失败(软件音源独占,可能已被\n"
                                    "其他程序占用)。监听已关闭,不会自动重试。")
                return
            self.monitor_on = True
            log_event("monitor on")
        else:
            self.monitor_on = False
            self.io.gs_all_notes_off()
            log_event("monitor off")
        self._send_state_echo()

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
        if is_on:
            self.io.send_gs(0x90, pitch, 100)
        else:
            self.io.send_gs(0x80, pitch, 0)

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
            if (status & 0xF0) == 0x90 and d2 > 0:
                g.note_on(d1, d2, t)
            else:
                g.note_off(d1, t)
            if self.monitor_on:
                self.io.send_gs(status, d1, d2)      # realtime through
            self.roll.refresh()
            self._sync_enabled_state()
            return
        if link_mod.is_all_notes_off(status, d1):    # panic: any channel CC123
            committed = g.panic_commit()
            if self.monitor_on:
                self._send_all_notes_off_all()
            self.io.gs_all_notes_off()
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
            # command/state CCs 112-115: gated by handshake (protocol.md 6)
            if not self._link.commands_enabled(now):
                return
            if name == "grid_target":
                if self.engine.set_grid(cmd[1]):
                    self.combo_grid.blockSignals(True)
                    self.combo_grid.setCurrentIndex(cmd[1])
                    self.combo_grid.blockSignals(False)
                    self.roll.follow_cursor()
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
            self.io.gs_all_notes_off()
            if self.monitor_on:
                self.chk_monitor.setChecked(False)   # monitor auto-off (design 6.6)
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
                log_event(f"heartbeat send failures: {fails}")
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
        self.io.shutdown()
        log_event("shutdown")
        super().closeEvent(ev)


def _make_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setContentsMargins(6, 0, 2, 0)
    return lbl


def run_gui() -> int:
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.show()
    log_event(f"gui start v{APP_VERSION}")
    return app.exec()


def run_smoke() -> int:
    """Offscreen assembly smoke test: build the window without any device."""
    import os as _os
    _os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    win = MainWindow(winmm_enabled=False)
    win.resize(1100, 700)
    win._sync_enabled_state()
    win.roll.follow_cursor()
    QTimer.singleShot(200, app.quit)
    return app.exec()
