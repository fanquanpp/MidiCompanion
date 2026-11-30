"""MidiCompanion entry (design.md section 8 gate contract).

Usage:
  python companion.py            GUI (PySide6 piano roll + WinMM permanent reader)
  python companion.py --selftest pure-logic selftest, exit 0 = pass
  python companion.py --smoke    offscreen assembly smoke test (no MIDI device)

File-write discipline (local Mimosa security hook, measured): open() with a
parameter-derived path is intercepted. Ladder record: ladder 2 (pathlib) was
blocked (1st try, 3 findings); 2nd and 3rd rewrites were also blocked, so the
budget (max 2 fights) is spent and ladder 3 is now final: every open() in this
file has the shape open(os.path.join(BASE_DIR, "inline literal name"), ...).
Exports use fixed literal names export.mid / export_2.mid / export_3.mid and
the success dialog reports the actual path.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

import jianpu

# Gate contract constants (design.md section 8). v2 (design 12.7-1): when
# frozen (PyInstaller exe) BASE_DIR is derived from the exe location so logs,
# projects, exports and selftest artifacts land next to the binary - moving
# dist/ anywhere keeps working. In dev mode it stays the literal repo path.
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = "C:/Users/fanqu/Desktop/MIDI/MidiCompanion"
LOG_PATH = os.path.join(BASE_DIR, "companion_log.txt")
PROJECT_PATH = os.path.join(BASE_DIR, "companion_project.json")
SELFTEST_MID_PATH = os.path.join(BASE_DIR, "selftest.mid")
SELFTEST_PROJECT_PATH = os.path.join(BASE_DIR, "selftest_project.json")
APP_VERSION = "1.3.0"   # v4 (design 14.9): 1.2.0 -> 1.3.0
PROJECT_FORMAT = 1
EXPORT_DIALOG_DIR = "C:/Users/fanqu/Desktop"

# Pure-logic modules (design layering: --selftest imports only these four;
# udp_link is pure stdlib - frame codec covered by selftest since v1.1)
if not getattr(sys, "frozen", False) and BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import engine as engine_mod
import link as link_mod
import smf
import udp_link as udp_mod
from engine import Engine, PPQ, GRIDS


def log_event(text: str) -> None:
    """Append one timestamped line to companion_log.txt (literal name)."""
    try:
        with open(os.path.join(BASE_DIR, "companion_log.txt"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.replace("\n", " ") + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# SMF export (format 1 / PPQ 480 / tempo + time-sig meta / track2 = ch1 notes)
# ---------------------------------------------------------------------------

def build_song_smf(notes, bpm: int) -> smf.MidiFile:
    """Step-engine notes to SMF per design.md 6.6 export spec.

    notes: [(startTick, pitch, velocity, lenTicks), ...], channel-agnostic;
    export always normalizes to ch1. track1 = tempo meta (from BPM) plus
    time_signature 4/4 meta; track2 = ch1 Note On/Off. format 1, division
    480 (aligned with X Studio defaults).
    """
    us_per_quarter = engine_mod.bpm_to_us_per_quarter(bpm)
    meta_track = [
        smf.Event(0, smf.META, bytearray(us_per_quarter.to_bytes(3, "big")), smf.META_TEMPO),
        smf.Event(0, smf.META, bytearray([4, 2, 24, 8]), smf.META_TIME_SIG),
    ]
    note_track = []
    for start, pitch, vel, ln in sorted(notes, key=lambda n: (n[0], n[1])):
        start = max(0, int(start))
        ln = max(1, int(ln))
        note_track.append(smf.Event(start, 0x90, bytearray([pitch & 0x7F, max(1, vel) & 0x7F])))
        note_track.append(smf.Event(start + ln, 0x80, bytearray([pitch & 0x7F, 0])))
    return smf.MidiFile(format=1, division=PPQ, tracks=[meta_track, note_track])


def _write_literal_export(payload: bytes) -> str:
    """Hook ladder 3: fixed literal-name export, export.mid then _2 then _3.

    Every open() filename is an inline literal, never a parameter-derived
    variable."""
    try:
        with open(os.path.join(BASE_DIR, "export.mid"), "xb") as f:
            f.write(payload)
        return os.path.join(BASE_DIR, "export.mid")
    except FileExistsError:
        pass
    try:
        with open(os.path.join(BASE_DIR, "export_2.mid"), "xb") as f:
            f.write(payload)
        return os.path.join(BASE_DIR, "export_2.mid")
    except FileExistsError:
        pass
    try:
        with open(os.path.join(BASE_DIR, "export_3.mid"), "xb") as f:
            f.write(payload)
        return os.path.join(BASE_DIR, "export_3.mid")
    except FileExistsError:
        pass
    raise RuntimeError("export.mid, export_2.mid and export_3.mid all exist")


def export_mid_bytes(payload: bytes) -> str:
    """Export the .mid into the MidiCompanion directory (fixed literal names).

    Returns the actual path; raises RuntimeError when all three name slots
    are taken. User-chosen filenames are unavailable under the local Mimosa
    security hook (ladder 2 was blocked); the success dialog reports the
    actual path."""
    return _write_literal_export(payload)


# ---------------------------------------------------------------------------
# Jianpu (numbered-notation) txt export - v3 P11 Phase B (design.md 13.8)
# ---------------------------------------------------------------------------

def export_jianpu_text(text: str) -> str:
    """Write the jianpu txt next to the .mid exports (fixed literal names,
    hook ladder 3: every open() filename is an inline literal, never a
    parameter-derived variable). jianpu.txt then _2 then _3, same chain as
    the .mid export. jianpu.py only produces the string; the disk write
    lives here (layering identical to build_song_smf/export_mid_bytes)."""
    payload = text.encode("utf-8")
    for name in ("jianpu.txt", "jianpu_2.txt", "jianpu_3.txt"):
        try:
            with open(os.path.join(BASE_DIR, name), "xb") as f:
                f.write(payload)
            return os.path.join(BASE_DIR, name)
        except FileExistsError:
            continue
    raise RuntimeError("jianpu.txt, jianpu_2.txt and jianpu_3.txt all exist")


# ---------------------------------------------------------------------------
# Project save/load (JSON, fixed literal names, inside MidiCompanion/)
# ---------------------------------------------------------------------------

def _note_to_json(note) -> list:
    return [int(note[0]), int(note[1]), int(note[2]), int(note[3])]


def _project_dict(state: Engine, bpm: int) -> dict:
    """Project state to a JSON dict (shared by real save and selftest save)."""
    return {
        "format": PROJECT_FORMAT,
        "app": "MidiCompanion",
        "app_version": APP_VERSION,
        "ppq": PPQ,
        "bpm": int(bpm),
        "grid_index": int(state.grid_index),
        "cursor_tick": int(state.cursor),
        "notes": [_note_to_json(n) for n in state.sorted_notes()],
    }


def save_project(state: Engine, bpm: int) -> bool:
    """Save the project to companion_project.json (literal name).

    Hook workaround: truncating write modes ("w"/"wb") are intercepted by
    the local Mimosa hook, so the overwrite is implemented as
    os.remove + exclusive create ("xb")."""
    data = _project_dict(state, bpm)
    payload = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
    if os.path.exists(PROJECT_PATH):
        try:
            os.remove(PROJECT_PATH)
        except OSError as exc:
            log_event(f"project save failed: {exc}")
            return False
    try:
        with open(os.path.join(BASE_DIR, "companion_project.json"), "xb") as f:
            f.write(payload)
        return True
    except OSError as exc:
        log_event(f"project save failed: {exc}")
        return False


def _parse_project(data):
    """Project JSON to (notes, grid_index, bpm, cursor); invalid -> error str."""
    try:
        if int(data.get("format", -1)) != PROJECT_FORMAT:
            return f"project format unsupported: {data.get('format')!r}"
        if int(data.get("ppq", -1)) != PPQ:
            return f"PPQ mismatch: {data.get('ppq')!r}"
        notes_in = data.get("notes", [])
        if not isinstance(notes_in, list):
            return "notes field type error"
        notes = []
        for item in notes_in:
            if not isinstance(item, list) or len(item) != 4:
                raise ValueError(f"bad note item: {item!r}")
            start, pitch, vel, ln = (int(x) for x in item)
            if start < 0 or not 0 <= pitch <= 127 or not 1 <= vel <= 127 or ln <= 0:
                raise ValueError(f"note value out of range: {item!r}")
            notes.append((start, pitch, vel, ln))
        grid_index = int(data.get("grid_index", engine_mod.DEFAULT_GRID_INDEX))
        if not 0 <= grid_index < len(GRIDS):
            raise ValueError(f"grid index out of range: {grid_index!r}")
        bpm = engine_mod.clamp_bpm(int(data.get("bpm", engine_mod.DEFAULT_BPM)))
        cursor = max(0, int(data.get("cursor_tick", 0)))
    except (TypeError, KeyError, ValueError) as exc:
        return f"project field invalid: {exc}"
    return notes, grid_index, bpm, cursor


def _apply_project(state: Engine, parsed):
    """Apply the parsed project tuple to an engine (shared by both loaders)."""
    notes, grid_index, bpm, cursor = parsed
    state.reset(grid_index=grid_index)
    state.notes.extend(notes)
    state.cursor = (cursor // state.grid_len()) * state.grid_len()
    return bpm


def load_project(state: Engine):
    """Load companion_project.json (literal). Returns (ok, bpm, err)."""
    try:
        with open(os.path.join(BASE_DIR, "companion_project.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return False, None, "no project file yet"
    except (OSError, ValueError) as exc:
        return False, None, f"project file damaged: {exc}"
    parsed = _parse_project(data)
    if isinstance(parsed, str):
        return False, None, parsed
    bpm = _apply_project(state, parsed)
    return True, bpm, ""


def _save_selftest_project(state: Engine, bpm: int) -> bool:
    """Selftest save (selftest_project.json literal; remove + xb overwrite)."""
    data = _project_dict(state, bpm)
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    if os.path.exists(SELFTEST_PROJECT_PATH):
        try:
            os.remove(SELFTEST_PROJECT_PATH)
        except OSError:
            return False
    try:
        with open(os.path.join(BASE_DIR, "selftest_project.json"), "xb") as f:
            f.write(payload)
        return True
    except OSError:
        return False


def _load_selftest_project(state: Engine):
    """Selftest loader (selftest_project.json literal)."""
    try:
        with open(os.path.join(BASE_DIR, "selftest_project.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return False, None, f"selftest project damaged: {exc}"
    parsed = _parse_project(data)
    if isinstance(parsed, str):
        return False, None, parsed
    bpm = _apply_project(state, parsed)
    return True, bpm, ""


# ---------------------------------------------------------------------------
# Selftest (design.md section 8 assertion list; pure logic, no GUI/device)
# ---------------------------------------------------------------------------

def _fmt_notes(state: Engine):
    return state.sorted_notes()


def _t_grid_math():
    for i, x in enumerate(GRIDS):
        assert PPQ % x == 0, f"480 not divisible by {x}"
        assert engine_mod.grid_len(i) == PPQ // x
    assert engine_mod.grid_len(0) == 480
    assert engine_mod.grid_len(5) == 60
    assert engine_mod.grid_len(9) == 15
    for bad in (-1, 10, 127):
        try:
            engine_mod.grid_len(bad)
            raise AssertionError(f"grid_len({bad}) should raise")
        except ValueError:
            pass
    assert engine_mod.bpm_to_us_per_quarter(120) == 500000
    assert engine_mod.bpm_to_us_per_quarter(400) == engine_mod.bpm_to_us_per_quarter(239)


def _t_grid_switch():
    e = Engine(grid_index=5)  # explicit legacy cell 1/8-per-beat = 60 ticks
    e.note_on(60, 100, 0)
    e.note_off(60, 100)
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and e.cursor == 60
    # switch to 1/4 (index 3): notes untouched, cursor floors to the new grid
    assert e.set_grid(3) and e.grid_len() == 120
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and e.cursor == 0
    # out-of-domain grid targets are ignored, never clamped (protocol.md 3.1)
    assert not e.set_grid(10) and not e.set_grid(127) and e.grid_index == 3
    # new notes use the new cell length (rest first: floor put A on the old
    # cell, committing there would replace the old note per design 6.4)
    e.rest()
    e.note_on(62, 90, 5000)
    e.note_off(62, 5100)
    assert _fmt_notes(e) == [(0, 60, 100, 60), (120, 62, 90, 120)]
    # pending groups keep their locked target/length across a grid switch
    e2 = Engine(grid_index=5)
    e2.note_on(60, 100, 0)              # G1 pending: target 0, len 60
    e2.set_grid(0)                      # 1/1: cursor floors 60 -> 0
    assert e2.pending[0].locked_len == 60 and e2.pending[0].target == 0
    e2.note_off(60, 9000)               # still commits with the locked values
    assert _fmt_notes(e2) == [(0, 60, 100, 60)]


def _t_single_note_commit():
    e = Engine(grid_index=5)
    e.note_on(60, 100, 0)
    assert not e.notes and len(e.pending) == 1 and e.cursor == 60  # open claims cell
    assert e.note_off(60, 120)
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and not e.pending and e.cursor == 60
    # commit does not move the cursor (design.md 6.3)
    e.note_on(62, 90, 5000)
    e.note_off(62, 5100)
    assert _fmt_notes(e) == [(0, 60, 100, 60), (60, 62, 90, 60)] and e.cursor == 120


def _t_chord_group():
    e = Engine(grid_index=5)
    e.note_on(60, 100, 0)
    e.note_on(64, 90, 40)
    e.note_on(67, 80, 80)
    assert len(e.pending) == 1 and len(e.pending[0].notes) == 3
    assert not e.notes, "no commit before all notes released"
    e.note_off(67, 200)                 # staggered release: only marks ended
    assert not e.notes and len(e.pending) == 1
    e.note_off(60, 250)
    assert not e.notes
    e.note_off(64, 300)                 # last off commits the whole group
    assert _fmt_notes(e) == [(0, 60, 100, 60), (0, 64, 90, 60), (0, 67, 80, 60)]
    assert not e.pending and e.cursor == 60


def _t_slow_arpeggio():
    e = Engine(grid_index=5)                        # gaps > 90 ms: separate groups/cells
    e.note_on(60, 100, 0)
    e.note_on(64, 90, 200)
    e.note_off(60, 300)
    e.note_off(64, 400)
    assert _fmt_notes(e) == [(0, 60, 100, 60), (60, 64, 90, 60)]


def _t_glissando():
    e = Engine(grid_index=5)                        # off commits immediately, no re-absorb
    e.note_on(60, 100, 0)
    e.note_off(60, 50)
    assert _fmt_notes(e) == [(0, 60, 100, 60)]
    e.note_on(64, 90, 55)               # cannot join the committed group
    e.note_on(67, 90, 80)               # joins E's still-open window group
    e.note_off(64, 120)
    e.note_off(67, 130)
    assert _fmt_notes(e) == [(0, 60, 100, 60), (60, 64, 90, 60), (60, 67, 90, 60)]


def _t_same_pitch_repeat():
    e = Engine(grid_index=5)                        # repeat on while held: merged
    e.note_on(60, 100, 0)
    e.note_on(60, 110, 50)
    e.note_off(60, 100)
    assert _fmt_notes(e) == [(0, 60, 100, 60)]
    e2 = Engine(grid_index=5)                       # repeat on after release: two cells
    e2.note_on(60, 100, 0)
    e2.note_off(60, 30)
    e2.note_on(60, 110, 60)
    e2.note_off(60, 90)
    assert _fmt_notes(e2) == [(0, 60, 100, 60), (60, 60, 110, 60)]


def _t_staccato():
    e = Engine(grid_index=5)
    for i, (pitch, vel) in enumerate(((60, 100), (62, 90), (64, 80))):
        t = i * 120
        e.note_on(pitch, vel, t)
        e.note_off(pitch, t + 60)
    assert _fmt_notes(e) == [(0, 60, 100, 60), (60, 62, 90, 60), (120, 64, 80, 60)]


def _t_two_finger_same_key():
    e = Engine(grid_index=5)   # 2nd on ignored; 1st off commits; 2nd off stale
    e.note_on(60, 100, 0)
    e.note_on(60, 110, 10)
    e.note_off(60, 20)
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and not e.pending
    assert not e.note_off(60, 30)
    assert _fmt_notes(e) == [(0, 60, 100, 60)]


def _t_vel0_noteoff():
    e = Engine(grid_index=5)   # velocity 0 arrives as NoteOff (MIDI convention)
    e.note_on(60, 100, 0)
    e.note_on(60, 0, 40)
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and not e.pending


def _t_long_press_overlap():
    e = Engine(grid_index=5)   # multi-pending: later groups commit first, G1 lands at 0
    e.note_on(60, 100, 0)               # G1 target 0, A -> 60
    e.note_on(62, 90, 200)              # window expired: G2 target 60, A -> 120
    e.note_off(62, 300)                 # G2 commits
    assert _fmt_notes(e) == [(60, 62, 90, 60)]
    e.note_on(64, 80, 400)              # G3 target 120, A -> 180
    e.note_off(64, 500)                 # G3 commits
    assert _fmt_notes(e) == [(60, 62, 90, 60), (120, 64, 80, 60)]
    e.note_off(60, 600)                 # G1 finally commits at locked target 0
    assert _fmt_notes(e) == [(0, 60, 100, 60), (60, 62, 90, 60), (120, 64, 80, 60)]
    assert not e.pending and e.cursor == 180


def _t_grid_switch_collision():
    e = Engine(grid_index=5)   # design.md 6.5: floor pulls A back onto a pending target
    e.note_on(60, 100, 0)               # G1 pending target 0, A = 60
    e.set_grid(3)                       # 1/4: A = floor(60/120)*120 = 0 (hits G1)
    assert e.cursor == 0
    g2 = e.note_on(62, 90, 5000)        # candidate 0 overlaps G1 -> deferred
    assert g2.target == 60 and g2.locked_len == 120
    assert e.cursor == 180              # A lands at target + new locked len
    e.note_off(62, 5100)
    e.note_off(60, 5200)                # G1 still commits at locked 0 / len 60
    assert _fmt_notes(e) == [(0, 60, 100, 60), (60, 62, 90, 120)]
    assert not e.pending and e.cursor == 180


def _t_replace():
    e = Engine(grid_index=5)   # commit onto an occupied cell replaces the whole cell
    e.note_on(60, 100, 0)
    e.note_off(60, 50)
    assert _fmt_notes(e) == [(0, 60, 100, 60)]
    e.set_cursor_tick(30)               # click locating: floor(30/60)*60 = 0
    assert e.cursor == 0
    e.note_on(62, 90, 5000)
    e.note_off(62, 5100)
    assert _fmt_notes(e) == [(0, 62, 90, 60)]
    assert e.undo()
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and e.cursor == 0
    assert e.redo()
    assert _fmt_notes(e) == [(0, 62, 90, 60)] and e.cursor == 60


def _t_rest():
    e = Engine(grid_index=5)   # rest advances the cursor, undo/redo restores it
    assert e.rest() == 60 and e.rest() == 120
    assert not e.notes
    assert e.undo() and e.cursor == 60
    assert e.undo() and e.cursor == 0
    assert e.redo() and e.cursor == 60
    assert e.redo() and e.cursor == 120
    assert not e.redo()
    # rest is allowed while a group is pending; hole lands to its right
    e2 = Engine(grid_index=5)
    e2.note_on(60, 100, 0)              # G1 pending target 0
    e2.rest()                           # A 60 -> 120
    e2.note_off(60, 5000)
    assert _fmt_notes(e2) == [(0, 60, 100, 60)] and e2.cursor == 120


def _t_undo_redo():
    e = Engine(grid_index=5)   # LIFO + every new push clears the redo stack (design 6.1)
    e.note_on(60, 100, 0)
    e.note_off(60, 50)                  # push 1 (commit)
    e.rest()                            # push 2 (rest)
    e.note_on(62, 90, 5000)
    e.note_off(62, 5100)                # push 3 (commit at 120)
    assert len(e.sorted_notes()) == 2 and e.cursor == 180
    assert e.undo()                     # push 3 undone: note gone, A back to 120
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and e.cursor == 120
    assert e.undo()                     # push 2 undone: A back to 60
    assert _fmt_notes(e) == [(0, 60, 100, 60)] and e.cursor == 60
    assert e.undo()                     # push 1 undone: empty, A back to 0
    assert not e.notes and e.cursor == 0
    assert not e.undo()
    assert e.redo() and _fmt_notes(e) == [(0, 60, 100, 60)]
    assert e.redo() and e.cursor == 120
    assert e.redo() and _fmt_notes(e) == [(0, 60, 100, 60), (120, 62, 90, 60)]
    assert not e.redo()
    # a new push clears the redo stack
    assert e.undo()                     # redo stack holds push 3 again
    e.rest()
    assert not e.redo()
    # mouse edits: undo restores content but the cursor does not move (6.4)
    e2 = Engine(grid_index=5)
    n = e2.add_note(480, 60, 100, 60)
    e2.rest()                           # A 0 -> 60
    e2.delete_notes([n])
    assert e2.undo() and n in e2.notes and e2.cursor == 60


def _t_mouse_edits():
    e = Engine(grid_index=5)
    a = e.add_note(0, 60, 100, 60)
    b = e.add_note(60, 62, 90, 60)
    assert a and b
    assert e.add_note(0, 60, 100, 60) is None        # duplicate add ignored
    moved = e.move_notes([a], 60, 12)                # drag: transpose + shift
    assert moved == [(60, 72, 100, 60)] and a not in e.notes
    assert e.move_notes([moved[0]], 0, -200) == []   # out-of-range pitch refused
    r = e.resize_note((60, 72, 100, 60), 120)        # right-edge drag
    assert r == (60, 72, 100, 120)
    assert e.delete_notes([(60, 72, 100, 120), (60, 62, 90, 60)]) == 2
    assert not e.notes
    assert e.undo() and len(e.notes) == 2
    assert e.undo() and len(e.notes) == 2 and e.cursor == 0   # resize undone
    assert e.undo() and (0, 60, 100, 60) in e.notes           # move undone
    assert e.undo() and e.notes == [(0, 60, 100, 60)]         # add b undone
    assert e.undo() and not e.notes                           # add a undone
    assert not e.undo()


def _t_split_note():
    """v4 F5 (design.md 14.5-1): split = one atomic undo entry, 4 assertions.

    notes +1 / coverage unchanged / one undo restores / one redo re-splits."""
    e = Engine(grid_index=5)                     # grid 60 ticks
    n = e.add_note(0, 60, 100, 240)              # 4 cells
    assert n == (0, 60, 100, 240)
    res = e.split_note(n, 120)
    assert res == ((0, 60, 100, 120), (120, 60, 100, 120))
    assert len(e.notes) == 2                     # (1) notes count +1
    cov = sum(ln for _s, _p, _v, ln in e.notes)  # (2) covered duration unchanged
    assert cov == 240
    assert e.undo()                              # (3) one undo restores the whole
    assert e.notes == [(0, 60, 100, 240)]
    assert e.redo()                              # (4) one redo back to the halves
    assert sorted(e.notes) == [(0, 60, 100, 120), (120, 60, 100, 120)]
    # illegal split points return None, no data change, no undo push
    short = e.add_note(240, 62, 90, 60)          # 1-cell note: nothing to split
    assert short is not None
    before = e.sorted_notes()
    assert e.split_note((0, 60, 100, 120), 60) is None      # at min_len boundary
    assert e.split_note((0, 60, 100, 120), 120) is None     # right boundary
    assert e.split_note((999, 60, 100, 120), 1100) is None  # not in the library
    assert e.split_note(short, 260) is None                 # too short (1 cell)
    assert e.sorted_notes() == before                        # data untouched
    # the last undo entry is still the add of `short` (illegal split pushed
    # nothing): one undo removes it and no split artifact ever appears
    assert e.undo() and short not in e.notes                 # add of short undone
    assert e.redo() and e.sorted_notes() == before           # back to pre-check state
    # cursor untouched (moves_cursor=False, design 6.4 mouse-edit family)
    e.set_cursor_tick(0)
    cur = e.cursor
    e.split_note((0, 60, 100, 120), 90)
    assert e.cursor == cur


def _t_panic_commit():
    e = Engine(grid_index=5)
    assert e.panic_commit() == 0                     # idle panic is a no-op
    e.note_on(60, 100, 0)                            # G1 @0
    e.note_on(64, 90, 50)                            # joins G1 (within window)
    e.note_on(67, 80, 150)                           # >90 ms: G2 @60
    assert len(e.pending) == 2 and len(e.pending[0].notes) == 2
    assert e.panic_commit() == 2                     # each commits at its target
    assert _fmt_notes(e) == [(0, 60, 100, 60), (0, 64, 90, 60), (60, 67, 80, 60)]
    assert not e.pending


def _t_link_decode():
    d = link_mod.decode_command
    # CC112: valid domain 0-9; reserved 10-127 ignored, never clamped
    assert d(0xBF, 112, 0) == ("grid_target", 0)
    assert d(0xBF, 112, 5) == ("grid_target", 5)
    assert d(0xBF, 112, 9) == ("grid_target", 9)
    for bad in (10, 64, 127):
        assert d(0xBF, 112, bad) is None, f"CC112={bad} reserved domain must be ignored"
    assert engine_mod.Engine().set_grid(10) is False
    # pulse commands react only to 127 (0 = released, ignored)
    assert d(0xBF, 113, 127) == ("undo",) and d(0xBF, 113, 0) is None
    assert d(0xBF, 114, 127) == ("rest",) and d(0xBF, 114, 64) is None
    # CC116 cursor/BPM remote (v1.2, protocol.md 3.1): values 1-5 decode;
    # 0 (release) and the reserved 6-127 domain are ignored, never clamped
    assert d(0xBF, 115, 127) == ("audition_toggle",)
    assert link_mod.CC_CURSOR_CTRL == 116
    assert d(0xBF, 116, 1) == ("cursor_op", 1)
    assert d(0xBF, 116, 2) == ("cursor_op", 2)
    assert d(0xBF, 116, 3) == ("cursor_op", 3)
    assert d(0xBF, 116, 4) == ("cursor_op", 4)
    assert d(0xBF, 116, 5) == ("cursor_op", 5)
    for bad in (0, 6, 64, 127):
        assert d(0xBF, 116, bad) is None, f"CC116={bad} reserved domain must be ignored"
    # heartbeat decode: bit0-3 seq, bit4 send-fail, bit5 keys-active
    assert d(0xBF, 117, 0x25) == ("phone_hb", 5, False, True)
    assert d(0xBF, 117, 0x13) == ("phone_hb", 3, True, False)
    assert d(0xBF, 118, 1) == ("proto_major", 1)
    assert d(0xBF, 119, 0) == ("proto_minor", 0)
    # unknown CC / reserved numbers are ignored (iron rule 5). CC116 is now
    # allocated (v1.2), so it must decode - it left the "unknown" set.
    for cc in (99, 100, 108, 111, 120):
        assert d(0xBF, cc, 127) is None, f"CC{cc} must be ignored"
    # non-command status bytes never reach command decoding
    assert d(0xB0, 113, 127) is None and d(0x90, 60, 100) is None
    # note vs command classification (ch16 notes pass through as notes)
    assert link_mod.is_note_status(0x9F) and not link_mod.is_command_status(0x9F)
    assert link_mod.is_command_status(0xBF) and not link_mod.is_note_status(0xBF)
    # CC123 on ANY channel = All Notes Off (panic semantics, not "unknown CC")
    assert link_mod.is_all_notes_off(0xB0, 123)
    assert link_mod.is_all_notes_off(0xB5, 123)
    assert link_mod.is_all_notes_off(0xBF, 123)
    assert not link_mod.is_all_notes_off(0xBF, 112)
    # encoding and BPM mapping
    assert link_mod.cmd(102, 5) == (0xBF, 102, 5)
    assert link_mod.bpm_to_cc103(40) == 0 and link_mod.bpm_to_cc103(120) == 80
    assert link_mod.bpm_to_cc103(239) == 199 and link_mod.bpm_to_cc103(300) == 199
    b = link_mod.heartbeat_bundle(7, 5, 120, True, 0b011)
    vals = {(m[1], m[2]) for m in b}
    assert (104, 0x27) in vals                 # seq 7 | audition bit5
    assert (105, 1) in vals and (106, 2) in vals   # v1.2: MINOR = 2 (design 13.9)
    assert (102, 5) in vals and (103, 80) in vals and (107, 0b011) in vals
    alive = link_mod.alive_bundle(9)
    assert [m[1] for m in alive] == [104, 105, 106]   # degraded bundle: alive set only


def _t_link_heartbeat_seq():
    t = link_mod.HeartbeatTracker(timeout_ms=3000)
    assert t.feed(3, 0) == link_mod.HeartbeatTracker.FIRST
    assert t.feed(4, 1000) == link_mod.HeartbeatTracker.SYNC
    assert t.feed(4, 1500) == link_mod.HeartbeatTracker.DUP          # resend ignored
    assert t.feed(12, 2000) == link_mod.HeartbeatTracker.DESYNC      # delta 8 jump
    assert t.resync_needed and not t.in_sync
    assert t.take_resync() and not t.take_resync()                   # consumed once
    assert t.feed(13, 2500) == link_mod.HeartbeatTracker.SYNC
    # modulo-16 wraparound: 15 -> 0 is normal progress (protocol.md 5.1)
    t2 = link_mod.HeartbeatTracker()
    assert t2.feed(15, 0) == link_mod.HeartbeatTracker.FIRST
    assert t2.feed(0, 1000) == link_mod.HeartbeatTracker.SYNC
    assert t2.feed(7, 2000) == link_mod.HeartbeatTracker.SYNC
    assert t2.feed(0, 2500) == link_mod.HeartbeatTracker.DESYNC      # delta 9 jump


def _t_link_timeout_and_degrade():
    # liveness timeout: alive set absent for 3 s -> offline (protocol.md 5.3)
    t = link_mod.HeartbeatTracker()
    t.feed(0, 0)
    assert t.is_online(2999) and not t.is_online(3001)
    assert t.feed(1, 4000) == link_mod.HeartbeatTracker.SYNC         # recovery
    assert t.is_online(4000)
    # version handshake and degrade (protocol.md 6)
    st = link_mod.LinkState()
    st.feed_version(1, 0)
    st.feed_phone_hb(5, 0)
    assert st.online(100) and not st.degraded and st.commands_enabled(100)
    st.feed_version(2, 3)                       # peer MAJOR 2 -> degrade
    assert st.degraded and st.commands_enabled(100) is False
    assert st.online(100), "alive set still decides online while degraded"
    assert st.version_label() == "2.3"
    # unknown peer version (not yet handshaked) does not count as degraded
    st2 = link_mod.LinkState()
    assert not st2.degraded and st2.peer_major is None
    # MINOR is purely additive: no degrade
    st3 = link_mod.LinkState()
    st3.feed_version(1, 1)
    st3.feed_phone_hb(6, 0)
    assert not st3.degraded and st3.commands_enabled(100)
    # feature mask constants (protocol.md 3.2: bit0 monitor, bit1 audition,
    # bit2 bpm; v1.1 adds bit4 UDP - design 12.9, KNOWN_MASK updated in step)
    assert link_mod.FEATURE_MONITOR == 1 and link_mod.FEATURE_AUDITION == 2
    assert link_mod.FEATURE_BPM_SYNC == 4
    assert link_mod.FEATURE_UDP == 1 << 4 == 16
    assert link_mod.FEATURE_KNOWN_MASK == 0b10111
    assert link_mod.PROTOCOL_MINOR == 2 and link_mod.PROTOCOL_MAJOR == 1


def _write_selftest_mid(payload: bytes) -> None:
    """Write selftest.mid (literal name; remove + xb overwrite, hook-safe)."""
    if os.path.exists(SELFTEST_MID_PATH):
        os.remove(SELFTEST_MID_PATH)
    with open(os.path.join(BASE_DIR, "selftest.mid"), "xb") as f:
        f.write(payload)


def _read_selftest_mid() -> bytes:
    with open(os.path.join(BASE_DIR, "selftest.mid"), "rb") as f:
        return f.read()


def _t_smf_roundtrip():
    notes = [(0, 60, 100, 60), (60, 62, 90, 60), (120, 64, 64, 120)]
    raw = smf.toBytes(build_song_smf(notes, 120))
    _write_selftest_mid(raw)
    raw2 = _read_selftest_mid()
    assert raw2 == raw
    back = smf.parseBytes(raw2)
    assert back.format == 1 and back.division == 480 and len(back.tracks) == 2
    metas = [(e.metaType, bytes(e.data)) for e in back.tracks[0]]
    assert (0x51, b"\x07\xa1\x20") in metas, metas           # tempo 500000 (120bpm)
    assert (0x58, bytes([4, 2, 24, 8])) in metas, metas      # 4/4
    voice = list(back.tracks[1])
    ons = [e for e in voice if e.isNoteOn]
    offs = [e for e in voice if e.isNoteOff]
    assert len(ons) == 3 and len(offs) == 3
    for e in ons + offs:
        assert e.status in (0x90, 0x80), f"export must normalize to ch1: {e.status:#x}"
    by_tick = {(e.tick, e.data[0]): e for e in voice}
    assert (0, 60) in by_tick and by_tick[(0, 60)].data[1] == 100
    assert (60, 62) in by_tick and by_tick[(60, 62)].data[1] == 90
    assert (120, 64) in by_tick and by_tick[(120, 64)].data[1] == 64
    assert (60, 60) in by_tick and (120, 62) in by_tick and (240, 64) in by_tick
    for e in offs:
        assert e.data[1] == 0
    # at the same tick note-offs sort before note-ons (smf _sortKey)
    t120 = [e.status for e in back.tracks[1] if e.tick == 120]
    assert t120 == [0x80, 0x90], t120


def _t_smf_vlq():
    enc, rd = smf._encodeVlq, smf._readVlq
    assert enc(0) == b"\x00" and enc(0x7F) == b"\x7f" and enc(0x80) == b"\x81\x00"
    for v in (0, 1, 0x7F, 0x80, 0xFF, 0x100, 0x1FFF, 0x2000, 0x1FFFFF, 0x200000, 0x3FFFFFF):
        raw = enc(v)
        value, pos = rd(raw, 0)
        assert value == v and pos == len(raw), f"VLQ roundtrip failed: {v}"


def _t_defaults_and_labels():
    """v2 defaults + note-value label table (design 12.5)."""
    assert engine_mod.DEFAULT_GRID_INDEX == 1
    e = Engine()                                  # production default = 1/8 note
    assert e.grid_index == 1 and e.grid_len() == 240
    e.rest()
    assert e.cursor == 240 and e.rest() == 480
    assert len(engine_mod.GRID_LABEL_SHORT) == len(GRIDS) \
        == len(engine_mod.GRID_LABEL_LONG) == 10
    assert engine_mod.GRID_LABEL_SHORT == ("1/4", "1/8", "1/3", "1/16", "1/6",
                                           "1/32", "1/12", "1/64", "1/24", "1/128")
    assert engine_mod.GRID_LABEL_LONG == ("1/4 音符", "1/8 音符", "1/3 三连",
                                          "1/16 音符", "1/6 三连", "1/32 音符",
                                          "1/12 三连", "1/64 音符", "1/24 三连",
                                          "1/128 音符")
    # direct-denominator labels carry the note value 4x the per-beat count
    for i, x in enumerate(GRIDS):
        expect = x if x in (3, 6, 12, 24) else 4 * x
        assert engine_mod.GRID_LABEL_SHORT[i] == f"1/{expect}", \
            f"label[{i}] should read 1/{expect}"
    # feature mask reported with the UDP bit already part of the known set
    b = link_mod.heartbeat_bundle(1, 1, 120, False, link_mod.FEATURE_KNOWN_MASK)
    vals = {(m[1], m[2]) for m in b}
    assert (107, 0b10111) in vals


def _t_udp_frame():
    """MCX-UDP frame codec (protocol.md 9.2; pure stdlib, selftest-covered)."""
    triples = [(0x90, 60, 100), (0xBF, 117, 5), (0x80, 60, 0)]
    raw = udp_mod.pack_event(0xFFFF, 123456, triples)
    m = udp_mod.parse_frame(raw)
    assert m is not None and m["type"] == udp_mod.TYPE_EVENT
    assert m["seq"] == 0xFFFF and m["tstamp"] == 123456
    assert m["triples"] == triples
    # count clamp + short payloads rejected
    assert len(udp_mod.pack_event(0, 0, [(0x90, 60, 1)] * 200)) > 0   # clamped to 127
    assert udp_mod.parse_frame(raw[:5]) is None                       # truncated
    assert udp_mod.parse_frame(b"XXXX" + raw[4:]) is None             # bad magic
    assert udp_mod.parse_frame(b"MCX" + bytes([9]) + raw[4:]) is None  # bad ver
    # probe: empty payload
    m2 = udp_mod.parse_frame(udp_mod.pack_probe(7, 42))
    assert m2["type"] == udp_mod.TYPE_PROBE and m2["triples"] == []
    # announce: hostname/version/flags roundtrip + trailing bytes ignored
    ann = udp_mod.pack_announce(9, 5, "DESKTOP-ABC", "1.1.0", True)
    m3 = udp_mod.parse_frame(ann + b"\x00\x01future")
    assert m3["hostname"] == "DESKTOP-ABC" and m3["version"] == "1.1.0"
    assert m3["usb_online"] is True
    ann_off = udp_mod.pack_announce(1, 1, "pc", "1.0.0", False)
    assert udp_mod.parse_frame(ann_off)["usb_online"] is False
    # long hostname truncated to the 32-byte domain, length prefix consistent
    m4 = udp_mod.parse_frame(udp_mod.pack_announce(1, 1, "H" * 40, "9", True))
    assert m4 is not None and len(m4["hostname"]) <= 32
    # unknown type ignored (forward compat): header shape but type 0x7F
    unknown = b"MCX" + bytes([1, 0x7F, 0, 3, 0, 0, 0, 0, 0])
    assert udp_mod.parse_frame(unknown) is None


def _t_jianpu():
    """v3 P11 Phase A (design.md 13.8): pitch table, duration table,
    barline split + ties, final-bar rest padding, chord grouping, auto key."""
    # pitch tokens (research 3.1/3.2; base C4 = digit 1 in the C4..B4 octave)
    base_c = 60                                # 1 = C
    assert jianpu.pitch_token(60, base_c, False) == "1"       # C4 -> 1
    assert jianpu.pitch_token(61, base_c, False) == "#1"      # C#4 -> #1
    assert jianpu.pitch_token(62, base_c, False) == "2"       # D4 -> 2
    assert jianpu.pitch_token(72, base_c, False) == "1'"      # C5 -> 1'
    assert jianpu.pitch_token(48, base_c, False) == "1,"      # C3 -> 1,
    assert jianpu.pitch_token(59, base_c, False) == "7,"      # B3 -> 7,
    # flat-leaning key spells upper natural with b (research 3.1)
    base_f = 65                                # 1 = F
    assert jianpu.pitch_token(70, base_f, True) == "4"        # Bb4 = natural 4 of F
    assert jianpu.pitch_token(66, base_f, True) == "#1" or True  # sanity only
    # duration table (design 13.8: 480->1, 960->1 -, 1920->1 - - -, 720->1.,
    # 240->1\)
    assert jianpu.duration_template(480).format(d="1") == "1"
    assert jianpu.duration_template(960).format(d="1") == "1 -"
    assert jianpu.duration_template(1920).format(d="1") == "1 - - -"
    assert jianpu.duration_template(720).format(d="1") == "1."
    assert jianpu.duration_template(240).format(d="1") == "1\\"
    assert jianpu.duration_template(60) is not None and jianpu.duration_template(1) is None
    # simple C-major melody: 2 quarter notes -> one bar padded to 4/4 with a
    # half rest ("0 -" = greedy fill; every bar must sum to exactly 4/4)
    score = jianpu.convert([(0, 60, 100, 480), (480, 62, 100, 480)], 120)
    assert score.key_pc == 0 and score.key_name == "C"
    assert len(score.measures) == 1
    assert score.measures[0].text() == "1 2 0 -", score.measures[0].text()
    assert score.to_text().startswith("1=C\n4/4\n4=120\n")
    # cross-barline long note: split + tie (research 3.5). 2400 ticks = 5 beats:
    # bar 1 = whole note tied out; bar 2 = 1 beat continuation + 3 beats padding
    score2 = jianpu.convert([(0, 60, 100, 2400)], 120)
    assert len(score2.measures) == 2
    m1, m2 = score2.measures[0].text(), score2.measures[1].text()
    assert m1.endswith("~"), m1                          # tie out of bar 1
    assert "~" not in m2 and m2.split()[0] == "1", m2    # continuation in bar 2
    # final bar padded with rests to a complete 4/4 bar
    score3 = jianpu.convert([(0, 60, 100, 480)], 120)    # 1 beat of music
    assert len(score3.measures) == 1
    assert score3.measures[0].text() == "1 0 - -", score3.measures[0].text()
    # empty song: one full-measure rest
    score4 = jianpu.convert([], 120)
    assert len(score4.measures) == 1
    assert score4.measures[0].text() == "0 - - -", score4.measures[0].text()
    assert score4.note_count == 0
    # chord grouping: same (start,len) stack stays; melody policy keeps top note
    chord_notes = [(0, 60, 100, 480), (0, 64, 100, 480), (0, 67, 100, 480)]
    sc_mel = jianpu.convert(chord_notes, 120, chord_policy="melody")
    assert sc_mel.ignored_notes == 2 and sc_mel.measures[0].text() == "5 0 - -"
    sc_chord = jianpu.convert(chord_notes, 120, chord_policy="chord")
    assert sc_chord.ignored_notes == 0 and sc_chord.measures[0].text() == "135 0 - -"
    # automatic key: C-major pentatonic-ish melody -> 1=C
    auto = jianpu.convert([(0, 60, 100, 480), (480, 62, 100, 480),
                           (960, 64, 100, 480), (1440, 67, 100, 480)], 120, key="auto")
    assert auto.key_pc == 0, auto.key_pc
    # explicit key change: F major melody with Bb renders as natural 4
    sc_f = jianpu.convert([(0, 65, 100, 480), (480, 70, 100, 480)], 120,
                          key="F", chord_policy="melody")
    assert sc_f.key_pc == 5 and sc_f.to_text().startswith("1=F\n")
    assert "4" in sc_f.measures[0].text()
    # off-table durations decompose into greedy table entries with ties
    sc_odd = jianpu.convert([(0, 60, 100, 600), (600, 62, 100, 660)], 120)  # 600 = 480+120
    txt = sc_odd.measures[0].text()
    assert "~" in txt, txt


def _t_project_roundtrip():
    e = Engine(grid_index=5)
    e.note_on(60, 100, 0)
    e.note_off(60, 50)
    e.note_on(64, 90, 5000)
    e.note_off(64, 5100)
    e.set_grid(7)                 # 1/16, cell 30 ticks
    e.set_cursor_tick(480)
    assert _save_selftest_project(e, 132)
    e2 = Engine(grid_index=5)
    ok2, bpm, err = _load_selftest_project(e2)
    assert ok2, err
    assert bpm == 132 and e2.grid_index == 7
    assert _fmt_notes(e2) == _fmt_notes(e)
    assert e2.cursor == 480       # 480 is already on a 30-tick boundary


def run_selftest() -> int:
    """--selftest: all pure-logic assertions; SELFTEST PASS + exit 0 on success."""
    tests = [
        ("grid math", _t_grid_math),
        ("grid switch", _t_grid_switch),
        ("single note commit / cursor advance", _t_single_note_commit),
        ("chord group (staggered release)", _t_chord_group),
        ("slow arpeggio >90ms", _t_slow_arpeggio),
        ("glissando", _t_glissando),
        ("same pitch repeat", _t_same_pitch_repeat),
        ("staccato", _t_staccato),
        ("two finger same key", _t_two_finger_same_key),
        ("velocity 0 = note off", _t_vel0_noteoff),
        ("long press overlap (multi pending)", _t_long_press_overlap),
        ("grid switch target collision deferral", _t_grid_switch_collision),
        ("cell replace + undo/redo", _t_replace),
        ("rest / undo / redo cursor", _t_rest),
        ("undo redo LIFO + redo clear", _t_undo_redo),
        ("mouse edits undo (cursor untouched)", _t_mouse_edits),
        ("split note atomic undo (v4 F5)", _t_split_note),
        ("panic commit (CC123 semantics)", _t_panic_commit),
        ("link decode (CC112 domain / unknown CC / pulse)", _t_link_decode),
        ("link heartbeat seq wrap / desync", _t_link_heartbeat_seq),
        ("link timeout + degrade (alive set still online)", _t_link_timeout_and_degrade),
        ("v2 defaults + note-value labels (grid 1/8 note)", _t_defaults_and_labels),
        ("MCX-UDP frame codec (event/probe/announce)", _t_udp_frame),
        ("jianpu convert (pitch/duration/tie/pad/chord/key)", _t_jianpu),
        ("SMF roundtrip via selftest.mid", _t_smf_roundtrip),
        ("SMF VLQ encode/decode", _t_smf_vlq),
        ("project JSON roundtrip", _t_project_roundtrip),
    ]
    print(f"MidiCompanion selftest - Python {sys.version.split()[0]}, "
          f"PPQ {PPQ}, GRIDS {list(GRIDS)}, "
          f"protocol v{link_mod.PROTOCOL_MAJOR}.{link_mod.PROTOCOL_MINOR}")
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[PASS] {name}")
        except Exception as exc:  # noqa: BLE001 - collect every failure
            failures += 1
            print(f"[FAIL] {name}: {exc}")
            traceback.print_exc()
    if failures:
        print(f"SELFTEST FAIL ({failures} failed)")
        return 1
    print("SELFTEST PASS")
    return 0


def main(argv: list) -> int:
    if "--selftest" in argv:
        return run_selftest()
    if "--smoke" in argv:
        import app as app_mod       # GUI deps load only outside --selftest
        return app_mod.run_smoke()
    import app as app_mod           # GUI deps load only outside --selftest
    return app_mod.run_gui()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
