"""MIDI -> numbered-notation (jianpu) converter - Phase A (design.md 13.8).

Pure stdlib; layering discipline identical to engine.py: no PySide6 / winmm /
link / smf imports, input is plain tuples. `notes` is engine.Engine.sorted_notes()
output [(startTick, pitch, velocity, lenTicks)] at 480 PPQ. Output is a
structured JianpuScore (measures of tokens); to_text() serializes it to
jianpu-ly input syntax (docs/research/jianpu-export.md 3.9: one format doubles
as the human-readable txt and a Phase-D LilyPond feed).

Rules implemented (research doc sections 3.1-3.6, 4-A-2 fixed order):
  1. sort + same-pitch overlap trim (later note start clamped to previous end);
  2. reduce each start tick to one event (melody = top note, default; chord =
     exact (start,len) grouping, longest group wins, others counted as dropped);
  3. monophonic clip: an event ends where the next event starts;
  4. quantized timeline: starts/lengths rounded to the resolution grid, the
     rounding remainder of each event merges into the following gap (no error
     accumulation, research 4-A-2 step 3);
  5. durations render through the note-value table; values off the table are
     decomposed greedily into table entries joined by `~` ties (this replaces
     "round to nearest table entry" - exact bar sums beat pretty rounding:
     jianpu-ly hard-validates that every bar is complete, research 3.5);
  6. notes crossing a barline are split there with `~` ties; the last bar is
     padded with rests (jianpu-ly rejects incomplete final bars, research 3.5);
  7. pitch -> digit: natural semitone positions [0,2,4,5,7,9,11] relative to
     the tonic in the C4..B4 octave (base = tonic_pc + 60); black keys take the
     neighboring natural - sharp spelling (`#` on the lower natural) in
     sharp-leaning keys, flat spelling (`b` on the upper natural) in
     flat-leaning keys (research 3.1 "降种调用降号"; midi2pdf always-# is its
     known weakness); octave marks `'` / `,` per (pitch - base) // 12;
  8. automatic key: fewest accidental-needing notes, tie broken by the key
     complexity weight table (midi2pdf midifile2txt).

Deliberate simplification (documented): chord tokens carry per-digit octave
marks ("11'" spans an octave) - jianpu-ly's token-end dots apply to the whole
token, which cannot express mixed octaves; per-digit marks stay readable and
correct for the common same-octave chord case.

Writing to disk never happens here (Mimosa hook discipline): jianpu.py only
produces strings; the literal-name fallback chain lives in companion.py.
"""

from __future__ import annotations

PPQ = 480                       # keep in sync with engine.PPQ (standalone on purpose)
BAR_TICKS = PPQ * 4             # 4/4 fixed (engine.TIME_SIG)
RESOLUTIONS = (8, 16, 32)       # quantization precision: 1/8, 1/16, 1/32 note
KEY_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
FLAT_LEANING = (1, 3, 5, 6, 8, 10)   # Db Eb F Gb Ab Bb -> spell foreign tones with b
NATURAL_SEMITONES = (0, 2, 4, 5, 7, 9, 11)
# key-complexity weight, index = tonic pitch class (midi2pdf midifile2txt)
KEY_WEIGHT = (0, 5, 2, 3, 4, 1, 6, 1, 4, 3, 2, 5)

# duration table, ticks at 480 PPQ -> token template ('{d}' = digit/chord/0)
DURATION_TABLE = {
    1920: "{d} - - -",          # whole
    1440: "{d} - -",            # dotted half
    960: "{d} -",               # half
    720: "{d}.",                # dotted quarter
    480: "{d}",                 # quarter
    360: "{d}\\.",              # dotted eighth
    240: "{d}\\",               # eighth
    180: "{d}\\\\.",            # dotted sixteenth
    120: "{d}\\\\",             # sixteenth
    60: "{d}\\\\\\",            # thirty-second (smallest grid at resolution 32)
}
_DUR_DESC = sorted(DURATION_TABLE, reverse=True)


def duration_template(ticks: int) -> str | None:
    """Exact table entry for a tick duration, or None if off the table."""
    return DURATION_TABLE.get(int(ticks))


def pitch_token(pitch: int, base_pitch: int, flat_leaning: bool) -> str:
    """MIDI pitch -> jianpu token body (digit with accidental + octave marks).

    base_pitch = tonic pitch class + 60 (digit 1 sits in the C4..B4 octave,
    research 3.1). Black keys take the neighboring natural: `#` on the lower
    natural in sharp-leaning keys, `b` on the upper natural in flat keys."""
    rel = int(pitch) - int(base_pitch)
    oct_shift = rel // 12                       # floor: 0 = no mark, 1 = ', -1 = ,
    semitone = rel % 12
    if semitone in NATURAL_SEMITONES:
        digit = NATURAL_SEMITONES.index(semitone) + 1
        acc = ""
    else:
        lower = max(i for i, s in enumerate(NATURAL_SEMITONES) if s < semitone)
        if flat_leaning:
            digit = lower + 2                   # upper natural, lowered
            acc = "b"
        else:
            digit = lower + 1                   # lower natural, raised
            acc = "#"
    marks = "'" * oct_shift if oct_shift > 0 else "," * (-oct_shift)
    return f"{acc}{digit}{marks}"


def auto_key(pitches) -> int:
    """Tonic pitch class with the fewest accidental-needing notes; ties go to
    the smaller key-complexity weight (midi2pdf), then to the smaller pc."""
    pitches = list(pitches)
    best = None
    for pc in range(12):
        base = pc + 60
        count = sum(1 for p in pitches if (p - base) % 12 not in NATURAL_SEMITONES)
        cand = (count, KEY_WEIGHT[pc], pc)
        if best is None or cand < best:
            best = cand
    return best[2]


def resolve_key(key, pitches) -> int:
    """'auto' or a tonic name (KEY_NAMES / FLAT_NAMES entry) -> pitch class."""
    if key == "auto":
        return auto_key(pitches)
    name = str(key).strip()
    up = name[:1].upper() + name[1:].lower()    # "bb" -> "Bb", "f#" -> "F#"
    if up in KEY_NAMES:
        return KEY_NAMES.index(up)
    if up in FLAT_NAMES:
        return FLAT_NAMES.index(up)
    raise ValueError(f"unknown key: {key!r} (use 'auto' or C..B / Bb / F# ...)")


class JianpuToken:
    """One printed token: a note/chord or a rest, plus its duration and tie."""

    __slots__ = ("kind", "pitches", "dur", "tie")

    def __init__(self, kind: str, pitches, dur: str, tie: bool = False):
        self.kind = kind          # "note" | "rest"
        self.pitches = list(pitches) if pitches else []   # token bodies, ascending
        self.dur = dur            # duration template with the '{d}' placeholder
        self.tie = tie            # True -> " ~" follows (tie into the next token)

    def text(self) -> str:
        body = self.dur.format(d="0" if self.kind == "rest" else "".join(self.pitches))
        return body + (" ~" if self.tie else "")

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"JianpuToken({self.text()!r})"


class JianpuMeasure:
    """One 4/4 bar: its token sum is always exactly BAR_TICKS worth of print."""

    __slots__ = ("tokens",)

    def __init__(self, tokens=None):
        self.tokens = list(tokens or [])

    def text(self) -> str:
        return " ".join(t.text() for t in self.tokens)


class JianpuScore:
    """Structured result: header info + measures + export counters."""

    __slots__ = ("key_pc", "key_name", "bpm", "beats_per_bar", "measures",
                 "note_count", "rest_count", "ignored_notes", "warnings")

    def __init__(self, key_pc: int, bpm: int, measures, note_count: int,
                 rest_count: int, ignored_notes: int, warnings):
        self.key_pc = key_pc
        self.key_name = (FLAT_NAMES[key_pc] if key_pc in FLAT_LEANING
                         else KEY_NAMES[key_pc])
        self.bpm = int(bpm)
        self.beats_per_bar = 4
        self.measures = measures
        self.note_count = note_count
        self.rest_count = rest_count
        self.ignored_notes = ignored_notes
        self.warnings = list(warnings)

    def to_text(self) -> str:
        """jianpu-ly input syntax: `1=X` / `4/4` / `4=120` header, one 4/4 bar
        per line (bars are complete by construction, research 3.5)."""
        head = [f"1={self.key_name}", "4/4", f"4={self.bpm}"]
        body = [m.text() for m in self.measures]
        return "\n".join(head + body) + "\n"


# ---------------------------------------------------------------------------
# internal helpers
# ---------------------------------------------------------------------------

def _quantize(value: int, grid: int) -> int:
    """Round a non-negative tick value to the nearest grid multiple (half up)."""
    return (int(value) + grid // 2) // grid * grid


def _greedy_ticks(remaining: int) -> int:
    """Largest table duration <= remaining (all inputs are grid multiples and
    the smallest table entry is 60 <= grid, so this always terminates)."""
    for ticks in _DUR_DESC:
        if ticks <= remaining:
            return ticks
    raise AssertionError(f"no duration entry fits {remaining} ticks")


def _fill_rests(stream, pos: int, gap: int, grid: int) -> None:
    """Append rest tokens covering [pos, pos+gap); chunks never cross a
    barline (bar-relative chunks keep every measure's sum exact)."""
    remaining = gap
    while remaining > 0:
        to_bar = BAR_TICKS - (pos % BAR_TICKS)
        chunk = min(remaining, to_bar)
        left = chunk
        while left > 0:
            ticks = _greedy_ticks(left)
            stream.append((pos, ticks, "rest", None))
            pos += ticks
            left -= ticks
        remaining -= chunk


def _reduce_events(trimmed, chord_policy: str):
    """Step 2: one event per start tick.

    melody: keep the top note, count the rest as dropped (single voice).
    chord: exact (start,len) groups; the longest group wins (ties: the group
    with the highest top pitch); notes in the other groups are dropped."""
    by_start = {}
    for start, pitch, vel, ln in trimmed:
        by_start.setdefault(start, []).append((ln, pitch))
    events = []                              # (start, len, pitches ascending)
    ignored = 0
    for start in sorted(by_start):
        items = by_start[start]
        if chord_policy == "melody":
            top = max(items, key=lambda ip: ip[1])
            ignored += len(items) - 1
            events.append((start, top[0], [top[1]]))
        elif chord_policy == "chord":
            groups = {}
            for ln, pitch in items:
                groups.setdefault(ln, []).append(pitch)
            best_len = max(groups, key=lambda ln: (ln, max(groups[ln])))
            for ln, group in groups.items():
                if ln != best_len:
                    ignored += len(group)
            events.append((start, best_len, sorted(groups[best_len])))
        else:
            raise ValueError(f"unknown chord_policy: {chord_policy!r}")
    return events, ignored


def convert(notes, bpm: int, *, key="auto", resolution: int = 8,
            chord_policy: str = "melody") -> JianpuScore:
    """Engine notes -> JianpuScore (design 13.8 Phase A contract).

    notes: [(startTick, pitch, velocity, lenTicks), ...] (velocity is unused
    by jianpu notation but stays part of the tuple shape). resolution: 8/16/32
    = smallest note value (1/8 default, research 3.3). chord_policy:
    "melody" (single voice, top note) or "chord" (stack equal-length groups)."""
    if int(resolution) not in RESOLUTIONS:
        raise ValueError(f"resolution must be one of {RESOLUTIONS}, got {resolution!r}")
    grid = BAR_TICKS // (int(resolution) * 4)     # 1920/8=240, /16=120, /32=60
    bpm = int(bpm)

    # step 1: sort + same-pitch overlap trim (research 4-A-2 step 1)
    trimmed = []
    last_end = {}
    ignored = 0
    for start, pitch, vel, ln in sorted(notes, key=lambda n: (n[0], n[1])):
        start, ln, pitch = int(start), int(ln), int(pitch)
        prev_end = last_end.get(pitch)
        if prev_end is not None and start < prev_end:
            start = prev_end
            ln = start + ln - prev_end
        if ln <= 0:
            ignored += 1                          # fully swallowed by the previous note
            continue
        trimmed.append((start, pitch, vel, ln))
        last_end[pitch] = start + ln

    # step 2: one event per start tick (chord policy applied)
    events, ignored_chord = _reduce_events(trimmed, chord_policy)
    ignored += ignored_chord

    # step 3: monophonic clip - an event ends where the next event starts
    clipped = []
    for i, (start, ln, pitches) in enumerate(events):
        end = start + ln
        if i + 1 < len(events):
            end = min(end, events[i + 1][0])
        if end <= start:
            ignored += len(pitches)
            continue
        clipped.append((start, end - start, pitches))

    # steps 4-5: quantized timeline -> atomic (pos, ticks, kind, pitches) stream
    stream = []                              # (pos_q, ticks, kind, pitches|None)
    pos_q = 0
    for start, ln, pitches in clipped:
        start_q = _quantize(start, grid)
        if start_q < pos_q:                  # rounding must not reorder events
            start_q = pos_q
        _fill_rests(stream, pos_q, start_q - pos_q, grid)
        len_q = max(grid, _quantize(ln, grid))    # a note is never invisible
        stream.append((start_q, len_q, "note", pitches))
        pos_q = start_q + len_q

    # key first: tokens need pitch->digit bodies (auto key uses trimmed notes)
    key_pc = resolve_key(key, [n[1] for n in trimmed])
    base_pitch = key_pc + 60
    flat = key_pc in FLAT_LEANING

    def _bodies(pitches):
        return [pitch_token(p, base_pitch, flat) for p in sorted(pitches)]

    # step 6: split notes at barlines (ties) and bucket atoms into measures
    measures = []
    note_count = 0
    rest_count = 0
    for start_q, dur_q, kind, pitches in stream:
        bodies = _bodies(pitches) if kind == "note" else None
        atoms = []
        pos, remaining = start_q, dur_q
        while remaining > 0:
            to_bar = BAR_TICKS - (pos % BAR_TICKS)
            chunk = min(remaining, to_bar)
            left = chunk                 # consumed copy: `chunk` must stay the
            while left > 0:              # pre-consumed amount for the outer
                ticks = _greedy_ticks(left)   # `remaining -= chunk` below
                atoms.append((pos, ticks))
                pos += ticks
                left -= ticks
            remaining -= chunk
        for i, (tpos, tdur) in enumerate(atoms):
            idx = tpos // BAR_TICKS
            while len(measures) <= idx:
                measures.append(JianpuMeasure())
            tie = i < len(atoms) - 1         # same note continues -> `~`
            token = JianpuToken(kind, bodies, DURATION_TABLE[tdur], tie)
            measures[idx].tokens.append(token)
            if kind == "note":
                note_count += 1
            else:
                rest_count += 1

    # final-bar padding: empty song = one full-measure rest; otherwise fill the
    # rest of the last bar (jianpu-ly rejects incomplete final bars, research 3.5)
    if not stream:
        _fill_rests(stream, 0, BAR_TICKS, grid)
        measures = [JianpuMeasure()]
        for pos, ticks, kind, _p in stream:
            measures[0].tokens.append(JianpuToken("rest", None, DURATION_TABLE[ticks]))
            rest_count += 1
    else:
        pad = BAR_TICKS - (pos_q % BAR_TICKS)
        if 0 < pad < BAR_TICKS:
            fill = []
            _fill_rests(fill, pos_q, pad, grid)
            for fpos, fticks, _kind, _p in fill:
                idx = fpos // BAR_TICKS
                while len(measures) <= idx:
                    measures.append(JianpuMeasure())
                measures[idx].tokens.append(
                    JianpuToken("rest", None, DURATION_TABLE[fticks]))
                rest_count += 1

    warnings = []
    if ignored:
        warnings.append(f"{ignored} note(s) dropped "
                        f"(overlap trim / chord policy '{chord_policy}')")
    return JianpuScore(key_pc, bpm, measures, note_count, rest_count,
                       ignored, warnings)
