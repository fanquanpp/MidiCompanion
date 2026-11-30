"""MidiCompanion 步进录入引擎(纯逻辑,仅标准库)。

设计依据:docs/design.md §6(数据模型/和弦窗口/光标占格/切网格/边界清单)。
纪律:不 import PySide6 / winmm / link / smf;时间戳(毫秒)与音符数据全部由
调用方注入,便于 --selftest 在无 GUI、无 MIDI 设备下覆盖全部状态机路径。

存储模型:音符 = (startTick, pitch, velocity, lenTicks),分辨率 480 PPQ
(SMF 导出直出,不需换算)。通道不入库——按 design.md §6.6,任何通道的音符
入库一律归一化为 ch1,由调用方丢弃通道字节后调用本引擎,导出规格 track2 =
全部 ch1 音符由此闭合。
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 常量(design.md §6.1)
# ---------------------------------------------------------------------------

PPQ = 480                                   # 音符存储分辨率(tick / 四分音符)
GRIDS = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32)  # 1/x 四分音符,档位索引 0-9
DEFAULT_GRID_INDEX = 1                      # v2 默认档 = "1/8 音符"(240 tick;X Studio
                                            # 工具栏默认 1/8,design.md §12.5;档位索引与
                                            # CC112/CC102 取值域一字不动,仅标签换语义)
# 音符时值命名表(design.md §12.5:两端同源一表;直分档音符分母 = 4×GRIDS 值,
# 三连档按每拍 1/x 记;手机 CommandLink.gridLabel 用短式,PC 下拉用长式)
GRID_LABEL_SHORT = ("1/4", "1/8", "1/3", "1/16", "1/6",
                    "1/32", "1/12", "1/64", "1/24", "1/128")
GRID_LABEL_LONG = ("1/4 音符", "1/8 音符", "1/3 三连", "1/16 音符", "1/6 三连",
                   "1/32 音符", "1/12 三连", "1/64 音符", "1/24 三连", "1/128 音符")
CHORD_WINDOW_MS = 90.0                      # 和弦窗口(design.md §6.2,定稿值)
TIME_SIG = (4, 4)                           # 拍号固定 4/4(仅导出 meta 用)
MIN_BPM, MAX_BPM, DEFAULT_BPM = 40, 239, 120

# 黑键音级(pitch % 12),卷帘底色/导出无关,仅 UI 分色复用
BLACK_PITCH_CLASSES = (1, 3, 6, 8, 10)


def grid_len(index: int) -> int:
    """档位索引 → 格长(PPQ // x)。索引域外直接抛错(调用方先过滤)。"""
    if not 0 <= index < len(GRIDS):
        raise ValueError(f"grid index out of domain: {index!r} (valid 0-{len(GRIDS) - 1})")
    return PPQ // GRIDS[index]


def is_black(pitch: int) -> bool:
    """黑键判定(卷帘行底色用)。"""
    return (pitch % 12) in BLACK_PITCH_CLASSES


def clamp_bpm(bpm: int) -> int:
    """BPM 钳到 40-239(工具栏 QSpinBox 与导出共用)。"""
    return max(MIN_BPM, min(MAX_BPM, int(bpm)))


def bpm_to_us_per_quarter(bpm: int) -> int:
    """BPM → SMF tempo meta 的 µs/四分音符(四舍五入)。"""
    return int(round(60_000_000.0 / clamp_bpm(bpm)))


# ---------------------------------------------------------------------------
# 内部结构
# ---------------------------------------------------------------------------

class PendingGroup:
    """未决群组(design.md §6.2 评审修订版:可同时存在多个)。

    长按未放的群组保持未决,不会被新群组覆盖或丢弃——这是「长按重叠」场景
    不丢音符的前提。target/locked_len 在打开瞬间锁定,跨切网格不重排。
    """

    __slots__ = ("t0", "notes", "ended", "target", "locked_len", "open_cursor")

    def __init__(self, t0, notes, target, locked_len, open_cursor):
        self.t0 = t0                    # 首个 NoteOn 时间戳(ms,调用方注入)
        self.notes = dict(notes)        # {pitch: velocity}(保留首个力度)
        self.ended = set()              # 已收到 off 的 pitch
        self.target = target            # 占格左缘(tick),提交落位
        self.locked_len = locked_len    # 打开时锁定的格长(tick)
        self.open_cursor = open_cursor  # 打开瞬间的光标 A(undo 恢复目标)

    def all_ended(self) -> bool:
        return len(self.ended) >= len(self.notes)


class _UndoEntry:
    """一条可撤销操作的多重集差分 + 光标恢复对(LIFO,design.md §6.1)。

    added/removed 为音符元组列表(按值多重集);moves_cursor=True 时 undo 把
    光标恢复到 a_before、redo 推进到 a_after(步进录入类操作);鼠标编辑类
    moves_cursor=False——undo 只恢复内容,A 不动(design.md §6.4)。
    """

    __slots__ = ("added", "removed", "a_before", "a_after", "moves_cursor")

    def __init__(self, added, removed, a_before, a_after, moves_cursor):
        self.added = list(added)
        self.removed = list(removed)
        self.a_before = a_before
        self.a_after = a_after
        self.moves_cursor = moves_cursor


# ---------------------------------------------------------------------------
# 引擎
# ---------------------------------------------------------------------------

class Engine:
    """步进录入引擎状态机。

    事件入口:note_on / note_off(时间戳 ms 由调用方注入,WinMM 用回调的
    dwParam2,自测直接传合成值);操作入口:rest / set_grid / set_cursor_tick /
    panic_commit / 鼠标编辑族;撤销:undo / redo。
    """

    def __init__(self, grid_index: int = DEFAULT_GRID_INDEX):
        self.notes: list[tuple[int, int, int, int]] = []   # (start, pitch, vel, len)
        self.pending: list[PendingGroup] = []              # 未决群组,插入序=年龄序
        self.cursor = 0                                    # 光标 A(tick)
        self.grid_index = grid_index
        self._undo: list[_UndoEntry] = []
        self._redo: list[_UndoEntry] = []

    # -- 只读视图 -----------------------------------------------------------

    def grid_len(self) -> int:
        return grid_len(self.grid_index)

    def sorted_notes(self) -> list[tuple[int, int, int, int]]:
        """按 (start, pitch) 排序的音符列表(显示/导出用,不影响内部序)。"""
        return sorted(self.notes, key=lambda n: (n[0], n[1]))

    def song_end_tick(self) -> int:
        """全曲末尾(最后音符右缘),空曲为 0。"""
        end = 0
        for start, _p, _v, ln in self.notes:
            end = max(end, start + ln)
        return end

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def pending_groups(self) -> tuple[PendingGroup, ...]:
        """未决群组快照(卷帘幽灵音显示用)。"""
        return tuple(self.pending)

    # -- MIDI 事件入口(design.md §6.2) -------------------------------------

    def note_on(self, pitch: int, velocity: int, t_ms: float) -> PendingGroup | None:
        """NoteOn(vel 1-127)。返回该音落入的群组(供测试/日志),或 None。"""
        if not 0 <= pitch <= 127:
            return None
        if velocity == 0:
            # MIDI 惯例 vel0 = NoteOff(design.md §6.2;对未来发送源的防御规则)
            self.note_off(pitch, t_ms)
            return None
        velocity = max(1, min(127, int(velocity)))

        group = self._find_window_group(t_ms)
        if group is not None:
            if pitch in group.notes:
                return None            # 同音重复且未释放:忽略,保留首个力度
            group.notes[pitch] = velocity
            return group

        # 无窗口群组 → 开新未决群组,打开即占格(§6.3)
        locked = self.grid_len()
        target = self._claim_target(self.cursor, locked)
        group = PendingGroup(t0=t_ms, notes={pitch: velocity}, target=target,
                             locked_len=locked, open_cursor=self.cursor)
        self.pending.append(group)
        self.cursor = target + locked   # 正常路径 A = target + lockedLen;§6.5
        return group                    # 顺延路径亦由 _claim_target 保证 A 同步

    def note_off(self, pitch: int, t_ms: float) -> bool:
        """NoteOff(p, t)。路由到最旧的「p 已按下且未结束」未决群组。

        全部结束 → 立即提交;部分 off 只标记 ended。陈旧 off 忽略,返回 False。
        (t_ms 参数保留以对称 note_on 并便于日志;提交落位用打开时锁定的 target。)
        """
        for group in self.pending:      # 列表插入序 = 年龄序,最旧在前
            if pitch in group.notes and pitch not in group.ended:
                group.ended.add(pitch)
                if group.all_ended():
                    self._commit_group(group)
                    self.pending.remove(group)
                return True
        return False                    # 无匹配:陈旧 off,忽略

    # -- 和弦窗口(§6.2) ----------------------------------------------------

    def _find_window_group(self, t_ms: float) -> PendingGroup | None:
        """可加入的「窗口群组」至多一个:从新到旧扫描,取第一个
        ①尚无任何音符结束(全持)且 ②t − t0 ≤ 90ms 的未决群组。
        ①保证滑音(已发生 off)不再吸后续 on,②限定 90ms。"""
        for group in reversed(self.pending):
            if not group.ended and (t_ms - group.t0) <= CHORD_WINDOW_MS:
                return group
        return None

    def _claim_target(self, candidate: int, locked: int) -> int:
        """§6.5 切网格占格碰撞:candidate 与任一未决群组 [target, target+locked)
        重叠 → 顺延到「被占群组 target + locked_len」之后第一个未占用格。
        未决群组自身永不重排。循环保证与其他未决群组也不冲突。"""
        while True:
            conflict = None
            for group in self.pending:
                if candidate < group.target + group.locked_len and group.target < candidate + locked:
                    conflict = group
                    break
            if conflict is None:
                return candidate
            candidate = conflict.target + conflict.locked_len

    # -- 提交(§6.2 / §6.4) --------------------------------------------------

    def _commit_group(self, group: PendingGroup) -> None:
        """按锁定 target 写入整组等长音符;旧内容有则整格替换;push undo。
        提交不动 A(A 已在打开时占格)。"""
        lo, hi = group.target, group.target + group.locked_len
        # 整格替换:删去与 [lo, hi) 时间区段相交的全部旧音符(§6.4)
        old = [n for n in self.notes if n[0] < hi and n[0] + n[3] > lo]
        new = [(group.target, p, v, group.locked_len) for p, v in sorted(group.notes.items())]
        for n in old:
            self.notes.remove(n)        # 按值移除(元组相等)
        self.notes.extend(new)
        self._push_undo(added=new, removed=old,
                        moves_cursor=True,
                        a_before=group.open_cursor,   # undo 光标回到打开时的格
                        a_after=self.cursor)

    # -- 光标与休止(§6.3 / §6.4) --------------------------------------------

    def rest(self) -> int:
        """休止/空推进:A += gridLen,push undo(undo 恢复 A)。返回新 A。"""
        step = self.grid_len()
        a_before = self.cursor
        self.cursor += step
        self._push_undo(added=[], removed=[], moves_cursor=True,
                        a_before=a_before, a_after=self.cursor)
        return self.cursor

    def set_cursor_tick(self, tick: int) -> int:
        """单击定位:A = floor(tick / gridLen) * gridLen,允许回退。
        导航类操作,不可撤销(§6.4)。v3(P6-5,design §13.3):钳 ≥0——键盘 ←
        在 cursor=0 时原会得负光标,负值会让卷帘播放线被边界钳制钉在键盘列右缘、
        视觉上误似 cursor=0;tick 域本就是 [0,∞),钳 0 同时修 ←/▶/⏮ 三条路径。"""
        step = self.grid_len()
        self.cursor = max(0, (int(tick) // step) * step)
        return self.cursor

    def set_grid(self, index: int) -> bool:
        """切网格(design.md §6.5):合法域 0-9,域外一律忽略、不钳位
        (protocol.md §3.1:钳位会把保留域的未来语义误读成档 9)。
        只影响新音符长度与光标步进;已有音符一字节不动;光标 floor 对齐到
        新网格边界;未决群组的 target/locked_len 保持打开时的值。"""
        if not 0 <= index < len(GRIDS):
            return False
        if index == self.grid_index:
            return True
        self.grid_index = index
        step = grid_len(index)
        self.cursor = (self.cursor // step) * step
        return True

    # -- panic / 清理(§6.6) -------------------------------------------------

    def panic_commit(self) -> int:
        """任意通道 CC123 / 手机离线:全部未决群组立即按各自锁定 target 提交
        (数据保全,音符不丢、不留永久占格)。返回提交的群组数。"""
        committed = 0
        for group in list(self.pending):    # 顺序无关:target 已各自锁定
            self._commit_group(group)
            committed += 1
        self.pending.clear()
        return committed

    # -- 鼠标编辑族(§6.4,push undo,A 不动) ---------------------------------

    def add_note(self, start: int, pitch: int, velocity: int, length: int) -> tuple | None:
        """画笔工具落一个音符(不替换他人;同格同音重复则忽略)。"""
        if not 0 <= pitch <= 127 or length <= 0:
            return None
        if start < 0:
            start = 0
        note = (int(start), int(pitch), max(1, min(127, int(velocity))), int(length))
        if note in self.notes:
            return None
        self.notes.append(note)
        self._push_undo(added=[note], removed=[], moves_cursor=False)
        return note

    def delete_notes(self, notes) -> int:
        """删除给定音符(存在者),push undo。返回实际删除数。"""
        removed = [n for n in notes if n in self.notes]
        for n in removed:
            self.notes.remove(n)
        if removed:
            self._push_undo(added=[], removed=removed, moves_cursor=False)
        return len(removed)

    def move_notes(self, notes, d_ticks: int, d_pitch: int) -> list[tuple]:
        """拖动:整组平移(d_pitch 以半音)。越界 pitch 的音符原地不动。
        返回实际移动后的音符列表。"""
        moved_new, moved_old = [], []
        for n in notes:
            if n not in self.notes:
                continue
            new_pitch = n[1] + d_pitch
            if not 0 <= new_pitch <= 127:
                continue
            new_start = max(0, n[0] + d_ticks)
            old, new = n, (new_start, new_pitch, n[2], n[3])
            moved_old.append(old)
            moved_new.append(new)
        for n in moved_old:
            self.notes.remove(n)
        self.notes.extend(moved_new)
        if moved_new:
            self._push_undo(added=moved_new, removed=moved_old, moves_cursor=False)
        return moved_new

    def split_note(self, note, at_tick: int) -> tuple | None:
        """v4 F5 (design.md 14.5-1) 分割工具:一音切为二(切点吸附由调用方做)。

        切点合法性:note ∈ self.notes 且
        start + min_len < at_tick < start + len - min_len(min_len = 格长,
        两侧各保底一格)。合法 → 删旧音、落左右两半(同音高/力度),
        **单条 undo 原子项**(一次 Ctrl+Z 整体还原,redo 回到两半)。
        不合法(切点太靠边 / 音符不足两格 / note 不在库)返回 None,
        调用方状态栏提示,不弹窗。切分不动光标(moves_cursor=False)。"""
        if note not in self.notes:
            return None
        start, pitch, vel, ln = note
        min_len = self.grid_len()
        if not (start + min_len < at_tick < start + ln - min_len):
            return None
        left = (int(start), int(pitch), int(vel), int(at_tick - start))
        right = (int(at_tick), int(pitch), int(vel), int(start + ln - at_tick))
        self.notes.remove(note)
        self.notes.extend([left, right])
        self._push_undo(added=[left, right], removed=[note], moves_cursor=False)
        return (left, right)

    def resize_note(self, note, new_len: int) -> tuple | None:
        """拖右缘改长(吸附由调用方做)。旧音符消失,替换者入 undo。"""
        if note not in self.notes or new_len <= 0:
            return None
        new = (note[0], note[1], note[2], int(new_len))
        self.notes.remove(note)
        self.notes.append(new)
        self._push_undo(added=[new], removed=[note], moves_cursor=False)
        return new

    # -- 撤销 / 重做(§6.1) --------------------------------------------------

    def undo(self) -> bool:
        if not self._undo:
            return False
        entry = self._undo.pop()
        for n in entry.added:
            if n in self.notes:
                self.notes.remove(n)
        self.notes.extend(entry.removed)
        if entry.moves_cursor and entry.a_before is not None:
            self.cursor = entry.a_before
        self._redo.append(entry)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        entry = self._redo.pop()
        for n in entry.removed:
            if n in self.notes:
                self.notes.remove(n)
        self.notes.extend(entry.added)
        if entry.moves_cursor and entry.a_after is not None:
            self.cursor = entry.a_after
        self._undo.append(entry)
        return True

    def _push_undo(self, added, removed, moves_cursor, a_before=None, a_after=None) -> None:
        """无操作不压栈;任何新 push 清空重做栈(LIFO 标准语义,§6.1)。"""
        if not added and not removed and not moves_cursor:
            return
        self._undo.append(_UndoEntry(added, removed, a_before, a_after, moves_cursor))
        self._redo.clear()

    # -- 全量重置 ------------------------------------------------------------

    def reset(self, grid_index: int = DEFAULT_GRID_INDEX) -> None:
        """新建工程:内容/光标/撤销栈/未决群组全清,网格回默认档。"""
        self.notes.clear()
        self.pending.clear()
        self.cursor = 0
        self.grid_index = grid_index
        self._undo.clear()
        self._redo.clear()
