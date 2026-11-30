"""MidiCompanion 协议层(纯逻辑,仅标准库)。

依据:docs/protocol.md(spec_version 1.2)。号码段 CC102-119(设计阶段已把
原型 CC70-74 / CC80-83 迁出 GM2 Sound Controller / GP 5-8 冲突区,见
protocol.md §2)。本模块只做编解码与状态机:字节三元组进、语义命令出;
时间戳(ms)由调用方注入。不 import PySide6 / winmm / engine / smf。

通道约定(protocol.md §1):
- ch1(0x00)音符:任意通道音符都收,入库归一化 ch1(归一化在 engine 层,
  本模块只提供判定);
- ch16(0x0F)命令:全部协议 CC。判定命令只看状态字节 0xBF;ch16 上的
  Note On(0x9F)/Note Off(0x8F)按音符放行;
- CC123 是标准通道模式消息(All Notes Off),任意通道(含 ch16)都不属于
  「未知 CC 忽略」的范畴,由调用方在命令解码之前先行路由。
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 协议常量(protocol.md §3)
# ---------------------------------------------------------------------------

PROTOCOL_MAJOR = 1
PROTOCOL_MINOR = 2             # v1.2:启用空闲位 CC116 光标/BPM 遥控(纯新增,design §13.9);
                               # v1.1 = UDP 传输层 + CC107 bit4
ALIVE_TIMEOUT_MS = 3000        # 存活集缺席 3 秒(3 个周期)判离线(§5.3)

CH_CMD = 0x0F                  # 通道 16(0 起)
STATUS_CMD = 0xB0 | CH_CMD     # 0xBF 命令通道状态字节
PULSE = 127                    # 脉冲类命令的按下值(0 = 抬起,忽略)

# 手机 → 电脑(ch16,电脑在 midiIn 上收到)
CC_GRID_TARGET = 112           # 0-9 = 目标档索引;10-127 保留:一律忽略、不得钳位
CC_UNDO = 113                  # 127 = 脉冲
CC_REST = 114                  # 127 = 脉冲(手机端 UI 名「空音 0」,语义一字不动)
CC_AUDITION_TOGGLE = 115       # 127 = 脉冲 toggle
CC_CURSOR_CTRL = 116           # v1.2 光标/BPM 遥控:1=◀左移格 2=▶右移格 3=⏮回0
                               # 4=BPM-1 5=BPM+1;0=抬起,6-127 保留:忽略不钳位
                               # (原 v1.0/v1.1「预留:手机 feature 掩码」意向作废,
                               #  protocol.md §3.1;手机→电脑方向号段自此用尽)
CC_PHONE_HEARTBEAT = 117       # bit0-3 seq;bit4 发送失败标志;bit5 键盘活动(信息位)
CC_PROTO_MAJOR_P2C = 118
CC_PROTO_MINOR_P2C = 119

# 电脑 → 手机(midiOut → 手机 openOutputPort)
CC_GRID_ECHO = 102             # 0-9 当前档索引;状态变化即发 + 随心跳重发
CC_BPM = 103                   # 值 = BPM - 40(0-199 → 40-239,超出钳 239)
CC_PC_HEARTBEAT = 104          # bit0-3 seq;bit5 试听开启中
CC_PROTO_MAJOR_C2P = 105
CC_PROTO_MINOR_C2P = 106
CC_FEATURE = 107               # feature 掩码

FEATURE_MONITOR = 1 << 0       # bit0 实时监听(GS Wavetable 直通)
FEATURE_AUDITION = 1 << 1      # bit1 试听
FEATURE_BPM_SYNC = 1 << 2      # bit2 BPM 同步
FEATURE_UDP = 1 << 4           # bit4 支持 UDP 传输(v1.1 新增,protocol.md §9.5)
FEATURE_KNOWN_MASK = (FEATURE_MONITOR | FEATURE_AUDITION | FEATURE_BPM_SYNC | FEATURE_UDP)

# 标准通道模式(protocol.md §1:不属于「未知 CC 忽略」)
CC_ALL_NOTES_OFF = 123
CC_SUSTAIN = 64                # 监听转发域内(design.md §6.6:手机延音踏板)


# ---------------------------------------------------------------------------
# 字节分类与解码
# ---------------------------------------------------------------------------

def voice_type(status: int) -> str:
    """状态字节高 4 位 → "note_off" / "note_on" / "cc" / "other"。"""
    t = status & 0xF0
    if t == 0x80:
        return "note_off"
    if t == 0x90:
        return "note_on"
    if t == 0xB0:
        return "cc"
    return "other"


def channel_of(status: int) -> int:
    """状态字节低 4 位 → 0 起通道号。"""
    return status & 0x0F


def is_note_status(status: int) -> bool:
    """音符状态(0x8x/0x9x)。任意通道音符都收,含 ch16 的 0x9F/0x8F(§1)。"""
    return (status & 0xF0) in (0x80, 0x90)


def is_command_status(status: int) -> bool:
    """命令通道 CC 判定:只看状态字节 0xBF(§1)。"""
    return status == STATUS_CMD


def is_all_notes_off(status: int, cc: int) -> bool:
    """任意通道 CC123 = 所有按住音符结束(panic 语义,§1)。"""
    return (status & 0xF0) == 0xB0 and cc == CC_ALL_NOTES_OFF


def decode_command(status: int, cc: int, value: int):
    """解码 ch16 CC → 语义命令元组;不认识/域外/抬起 → None(调用方忽略)。

    返回形态:
      ("grid_target", 0-9)        CC112;10-127 保留域 → None,绝不钳位(§3.1)
      ("undo",) / ("rest",) / ("audition_toggle",)   CC113/114/115,仅 127 脉冲
      ("cursor_op", 1-5)          CC116:v1.2 光标/BPM 遥控(1=◀ 2=▶ 3=⏮ 4=BPM-1
                                  5=BPM+1);0 与 6-127 保留域 → None,绝不钳位(§3.1)
      ("phone_hb", seq, send_fail, keys_active)      CC117
      ("proto_major", v) / ("proto_minor", v)        CC118/119
    未知 CC(含未来 MINOR 新增号)一律 None——前向兼容基石(铁律 5)。
    注意:CC123 由 is_all_notes_off 在进入本函数之前路由,永不到这里。
    """
    if not is_command_status(status):
        return None
    if cc == CC_GRID_TARGET:
        if 0 <= value <= 9:
            return ("grid_target", value)
        return None                          # 保留域 10-127:忽略,不钳位
    if cc == CC_UNDO:
        return ("undo",) if value == PULSE else None
    if cc == CC_REST:
        return ("rest",) if value == PULSE else None
    if cc == CC_AUDITION_TOGGLE:
        return ("audition_toggle",) if value == PULSE else None
    if cc == CC_CURSOR_CTRL:
        if value in (1, 2, 3, 4, 5):
            return ("cursor_op", value)
        return None                          # 抬起 0 / 保留域 6-127:忽略,不钳位
    if cc == CC_PHONE_HEARTBEAT:
        return ("phone_hb", value & 0x0F, bool(value & 0x10), bool(value & 0x20))
    if cc == CC_PROTO_MAJOR_P2C:
        return ("proto_major", value & 0x7F)
    if cc == CC_PROTO_MINOR_P2C:
        return ("proto_minor", value & 0x7F)
    return None                              # 未知 CC:忽略


# ---------------------------------------------------------------------------
# 编码(电脑 → 手机)
# ---------------------------------------------------------------------------

def bpm_to_cc103(bpm: int) -> int:
    """BPM → CC103 值 = BPM − 40,钳 0-199(protocol.md §3.2:1 BPM 步进)。"""
    return max(0, min(199, int(bpm) - 40))


def encode(status: int, cc: int, value: int) -> tuple[int, int, int]:
    """组装一条 short message 三元组 (status, d1, d2)。"""
    return (status & 0xFF, cc & 0x7F, value & 0x7F)


def cmd(cc: int, value: int) -> tuple[int, int, int]:
    """ch16 命令三元组(电脑 → 手机用)。"""
    return encode(STATUS_CMD, cc, value)


def heartbeat_bundle(seq: int, grid_index: int, bpm: int, audition_on: bool,
                     features: int) -> list[tuple[int, int, int]]:
    """电脑心跳束(protocol.md §4):存活集 104/105/106 必发(任何模式);
    状态集 102/103/107 随束捎带(降级模式由调用方剔除)。"""
    v104 = (seq & 0x0F) | (0x20 if audition_on else 0)
    return [
        cmd(CC_PC_HEARTBEAT, v104),
        cmd(CC_PROTO_MAJOR_C2P, PROTOCOL_MAJOR),
        cmd(CC_PROTO_MINOR_C2P, PROTOCOL_MINOR),
        cmd(CC_GRID_ECHO, grid_index & 0x0F),
        cmd(CC_BPM, bpm_to_cc103(bpm)),
        cmd(CC_FEATURE, features & 0x7F),
    ]


def alive_bundle(seq: int) -> list[tuple[int, int, int]]:
    """降级模式下仍须发送的存活集束(§4/§6)。"""
    return [
        cmd(CC_PC_HEARTBEAT, seq & 0x0F),
        cmd(CC_PROTO_MAJOR_C2P, PROTOCOL_MAJOR),
        cmd(CC_PROTO_MINOR_C2P, PROTOCOL_MINOR),
    ]


def resync_bundle(grid_index: int, bpm: int, audition_on: bool, features: int) -> list[tuple[int, int, int]]:
    """全量重同步束(§5.2):seq 由调用方接着失步点续发,无需重传历史。"""
    return heartbeat_bundle(0, grid_index, bpm, audition_on, features)


# ---------------------------------------------------------------------------
# 状态机:心跳序号 / 在线判定 / 版本握手
# ---------------------------------------------------------------------------

class SeqGen:
    """模 16 回绕序号发生器(电脑束 CC104 bit0-3)。"""

    def __init__(self, start: int = 0):
        self.value = start & 0x0F

    def next(self) -> int:
        self.value = (self.value + 1) & 0x0F
        return self.value


class HeartbeatTracker:
    """对端心跳序号跟踪(§5.1/§5.3)。

    delta = (new_seq − last_seq) & 0x0F:
      0        → 重复/重发,忽略;
      1..7     → 正常推进,同步;
      8..15    → 跳变,判失步,标记 resync_needed(重连边界/管道恢复/对端重启)。
    在线判定只依据存活集最后到达时间,3 秒缺席判离线。
    """

    FIRST, DUP, SYNC, DESYNC = "first", "dup", "sync", "desync"

    def __init__(self, timeout_ms: int = ALIVE_TIMEOUT_MS):
        self.timeout_ms = timeout_ms
        self.last_seq = None
        self.last_seen = None
        self.in_sync = False
        self.resync_needed = False

    def feed(self, seq: int, now_ms: float) -> str:
        if self.last_seq is None:
            self.last_seq = seq & 0x0F
            self.last_seen = now_ms
            self.in_sync = True
            self.resync_needed = False
            return self.FIRST
        delta = (seq - self.last_seq) & 0x0F
        self.last_seq = seq & 0x0F
        self.last_seen = now_ms
        if delta == 0:
            return self.DUP
        if delta <= 7:
            self.in_sync = True
            return self.SYNC
        self.in_sync = False
        self.resync_needed = True
        return self.DESYNC

    def is_online(self, now_ms: float) -> bool:
        """存活集 3 秒内见过 → 在线(只看存活集,§5.3)。"""
        return self.last_seen is not None and (now_ms - self.last_seen) <= self.timeout_ms

    def was_ever_online(self) -> bool:
        return self.last_seen is not None

    def take_resync(self) -> bool:
        """取走失步标志(消费型:取一次即清)。"""
        if self.resync_needed:
            self.resync_needed = False
            return True
        return False


class LinkState:
    """电脑端链路状态聚合:在线(存活集)/ 版本握手(降级)/ 心跳附带信息。

    降级规则(§6):对端 MAJOR 不同 → 忽略对方命令/状态 CC(手机侧 112-116),
    存活集照常收发与判定——否则 MAJOR 失配会把对端误判离线。
    """

    def __init__(self, timeout_ms: int = ALIVE_TIMEOUT_MS):
        self.tracker = HeartbeatTracker(timeout_ms)
        self.peer_major = None
        self.peer_minor = None
        self.send_fail_flag = False    # 手机心跳 bit4:管道阻塞警示
        self.keys_active = False       # 手机心跳 bit5:键盘有活动音符(信息位)

    # -- 输入 ---------------------------------------------------------------

    def feed_phone_hb(self, seq: int, now_ms: float) -> str:
        return self.tracker.feed(seq, now_ms)

    def feed_version(self, major: int, minor: int) -> None:
        self.peer_major = major & 0x7F
        self.peer_minor = minor & 0x7F

    # -- 判定 ---------------------------------------------------------------

    def online(self, now_ms: float) -> bool:
        """在线判定只看存活集(§5.3)——版本失配不影响本判定。"""
        return self.tracker.is_online(now_ms)

    def ever_online(self) -> bool:
        return self.tracker.was_ever_online()

    @property
    def degraded(self) -> bool:
        """MAJOR 失配 → 降级「仅音符」模式。对端版本未知(未握手)不判降级。"""
        return self.peer_major is not None and self.peer_major != PROTOCOL_MAJOR

    def commands_enabled(self, now_ms: float) -> bool:
        """命令/状态 CC 是否启用:在线且未降级(§6)。判定只看存活集。"""
        return self.online(now_ms) and not self.degraded

    def version_label(self) -> str:
        if self.peer_major is None:
            return "?"
        return f"{self.peer_major}.{self.peer_minor}"

    def take_resync(self) -> bool:
        return self.tracker.take_resync()
