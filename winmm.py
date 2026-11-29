"""WinMM ctypes 底座(仅 win32 加载;非 win32 导入为桩)。

常量与槽位以本机探针实测为准(.tmp-research/winmm_v10.py,MIM_DATA=0x3C3、
MIM_OPEN=0x3C1;MidiInProc 必须 5 个 c_void_p 槽位且全程持引用防 GC——混用
4/8 字节槽位会参数错位甚至 SEGV,docs/protocol.md §8 实测教训)。

线程纪律(design.md §3):回调运行在 winmm 线程,只允许 queue.Queue.put,
绝不触碰 Qt 对象、绝不调用 WinMM API。
"""

from __future__ import annotations

import ctypes
import sys

# ---------------------------------------------------------------------------
# 常量(winmm_v10.py 实测 + mmsystem 标准值)
# ---------------------------------------------------------------------------

MIM_OPEN = 0x3C1
MIM_CLOSE = 0x3C2
MIM_DATA = 0x3C3
MIM_LONGDATA = 0x3C4
MIM_ERROR = 0x3C5
MIM_LONGERROR = 0x3C6
MIM_MOREDATA = 0x3CC

CALLBACK_NULL = 0x0
CALLBACK_FUNCTION = 0x30000

MMSYSERR_NOERROR = 0
MMSYSERR_BADDEVICEID = 2
MMSYSERR_ALLOCATED = 4      # 软件音源独占(GS Wavetable 第二开实测返回值)
MMSYSERR_INVALIDHANDLE = 5
MMSYSERR_NODRIVER = 6
MMSYSERR_INVALPARAM = 11

ERROR_NAMES = {
    MMSYSERR_BADDEVICEID: "BADDEVICEID",
    MMSYSERR_ALLOCATED: "ALLOCATED",
    MMSYSERR_INVALIDHANDLE: "INVALIDHANDLE",
    MMSYSERR_NODRIVER: "NODRIVER",
    MMSYSERR_INVALPARAM: "INVALPARAM",
}

MAXPNAMELEN = 32


class MIDIINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", ctypes.c_ushort),
        ("wPid", ctypes.c_ushort),
        ("vDriverVersion", ctypes.c_uint),
        ("szPname", ctypes.c_wchar * MAXPNAMELEN),
        ("dwFormats", ctypes.c_uint),
        ("wInputs", ctypes.c_ushort),
        ("wReserved", ctypes.c_ushort),
    ]


class MIDIOUTCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", ctypes.c_ushort),
        ("wPid", ctypes.c_ushort),
        ("vDriverVersion", ctypes.c_uint),
        ("szPname", ctypes.c_wchar * MAXPNAMELEN),
        ("wTechnology", ctypes.c_ushort),
        ("wVoices", ctypes.c_ushort),
        ("wNotes", ctypes.c_ushort),
        ("wChannelMask", ctypes.c_ushort),
        ("dwSupport", ctypes.c_uint),
    ]


def error_name(rc: int) -> str:
    return ERROR_NAMES.get(rc, f"rc={rc}")


def shortmsg(status: int, d1: int, d2: int) -> int:
    """三元组 → midiOutShortMsg 的 DWORD(status | d1<<8 | d2<<16)。"""
    return (status & 0xFF) | ((d1 & 0x7F) << 8) | ((d2 & 0x7F) << 16)


# ---------------------------------------------------------------------------
# 加载(win32 才绑定 WinDLL;其他平台保持可导入,调用时抛 RuntimeError)
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    _winmm = ctypes.WinDLL("winmm")
    # MidiInProc:5 个 c_void_p 槽位(hMidiIn, wMsg, dwInstance, dwParam1,
    # dwParam2)——winmm_v10.py 实测的正确映射。
    MidiInProc = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    _winmm.midiInGetNumDevs.restype = ctypes.c_uint
    _winmm.midiInGetNumDevs.argtypes = []
    _winmm.midiInGetDevCapsW.restype = ctypes.c_uint
    _winmm.midiInGetDevCapsW.argtypes = [ctypes.c_uint, ctypes.POINTER(MIDIINCAPSW), ctypes.c_uint]
    _winmm.midiInOpen.restype = ctypes.c_uint
    _winmm.midiInOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                  ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    _winmm.midiInStart.restype = ctypes.c_uint
    _winmm.midiInStart.argtypes = [ctypes.c_void_p]
    _winmm.midiInStop.restype = ctypes.c_uint
    _winmm.midiInStop.argtypes = [ctypes.c_void_p]
    _winmm.midiInReset.restype = ctypes.c_uint
    _winmm.midiInReset.argtypes = [ctypes.c_void_p]
    _winmm.midiInClose.restype = ctypes.c_uint
    _winmm.midiInClose.argtypes = [ctypes.c_void_p]
    _winmm.midiOutGetNumDevs.restype = ctypes.c_uint
    _winmm.midiOutGetNumDevs.argtypes = []
    _winmm.midiOutGetDevCapsW.restype = ctypes.c_uint
    _winmm.midiOutGetDevCapsW.argtypes = [ctypes.c_uint, ctypes.POINTER(MIDIOUTCAPSW), ctypes.c_uint]
    _winmm.midiOutOpen.restype = ctypes.c_uint
    _winmm.midiOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                   ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    _winmm.midiOutShortMsg.restype = ctypes.c_uint
    _winmm.midiOutShortMsg.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _winmm.midiOutReset.restype = ctypes.c_uint
    _winmm.midiOutReset.argtypes = [ctypes.c_void_p]
    _winmm.midiOutClose.restype = ctypes.c_uint
    _winmm.midiOutClose.argtypes = [ctypes.c_void_p]
else:
    _winmm = None
    MidiInProc = None


def _require_winmm():
    if _winmm is None:
        raise RuntimeError("WinMM 仅在 Windows 上可用(sys.platform != win32)")


# ---------------------------------------------------------------------------
# 设备枚举
# ---------------------------------------------------------------------------

def midi_in_count() -> int:
    """Number of midiIn devices (hotplug polling uses this)."""
    _require_winmm()
    return _winmm.midiInGetNumDevs()


def midi_in_names() -> list[str]:
    """枚举 midiIn 设备名。"""
    _require_winmm()
    names = []
    for i in range(_winmm.midiInGetNumDevs()):
        caps = MIDIINCAPSW()
        if _winmm.midiInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
            names.append(caps.szPname)
        else:
            names.append("?")
    return names


def midi_out_names() -> list[str]:
    """枚举 midiOut 设备名。"""
    _require_winmm()
    names = []
    for i in range(_winmm.midiOutGetNumDevs()):
        caps = MIDIOUTCAPSW()
        if _winmm.midiOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
            names.append(caps.szPname)
        else:
            names.append("?")
    return names


def find_out_device(prefer_substr: str) -> int | None:
    """按名称子串优先挑 midiOut 设备;找不到返回 None(调用方回退 0 号)。"""
    _require_winmm()
    needle = prefer_substr.lower()
    for i, name in enumerate(midi_out_names()):
        if needle in name.lower():
            return i
    return None


# ---------------------------------------------------------------------------
# 句柄封装
# ---------------------------------------------------------------------------

class MidiIn:
    """midiIn 永久持握封装。打开后必须持续读取(唯一读者纪律,design.md §1)。

    callback 由调用方提供;winmm 线程里只做入队(线程纪律见模块头)。
    """

    def __init__(self):
        self.handle = None
        self._callback = None          # 持引用防 GC(protocol.md §8)

    @property
    def is_open(self) -> bool:
        return self.handle is not None

    def open(self, device_id: int, callback) -> int:
        """midiInOpen(CALLBACK_FUNCTION) + midiInStart。返回 0=成功。"""
        _require_winmm()
        if self.handle is not None:
            self.close()
        self._callback = MidiInProc(callback)
        h = ctypes.c_void_p()
        rc = _winmm.midiInOpen(ctypes.byref(h), ctypes.c_uint(device_id),
                               ctypes.cast(self._callback, ctypes.c_void_p),
                               None, CALLBACK_FUNCTION)
        if rc != MMSYSERR_NOERROR:
            self._callback = None
            return rc
        self.handle = h
        rc = _winmm.midiInStart(h)
        if rc != MMSYSERR_NOERROR:
            _winmm.midiInClose(h)
            self.handle = None
            self._callback = None
        return rc

    def stop(self) -> None:
        if self.handle is not None:
            _winmm.midiInStop(self.handle)

    def close(self) -> None:
        """Reset + Close。仅设备消失/程序退出时调用;运行期绝不释放(design.md §1)。"""
        if self.handle is not None:
            _winmm.midiInReset(self.handle)
            _winmm.midiInClose(self.handle)
            self.handle = None
            self._callback = None

    def invalidate(self) -> None:
        """USB 重枚举后的句柄失效处理(design.md §12.1-R9):尽力 close(rc 忽略,
        MIM_CLOSE 回调可能永不到达)并强制 handle=None,让健康校验判定僵死句柄
        为「未打开」,下一 tick 按名称重开。仅 Qt 定时器线程调用。"""
        if self.handle is not None:
            try:
                _winmm.midiInReset(self.handle)
            except OSError:
                pass
            try:
                _winmm.midiInClose(self.handle)
            except OSError:
                pass
            self.handle = None
            self._callback = None


class MidiOut:
    """midiOut 封装(向手机回发状态 / GS Wavetable 试听与监听)。"""

    def __init__(self):
        self.handle = None

    @property
    def is_open(self) -> bool:
        return self.handle is not None

    def open(self, device_id: int, use_callback: bool = False) -> int:
        """midiOutOpen。GS 等软件音源独占,第二开返回 MMSYSERR_ALLOCATED(实测)。"""
        _require_winmm()
        if self.handle is not None:
            self.close()
        h = ctypes.c_void_p()
        cb = None
        fdw = CALLBACK_NULL
        rc = _winmm.midiOutOpen(ctypes.byref(h), ctypes.c_uint(device_id), cb, None, fdw)
        if rc != MMSYSERR_NOERROR:
            return rc
        self.handle = h
        return MMSYSERR_NOERROR

    def send_short(self, status: int, d1: int, d2: int) -> int:
        """midiOutShortMsg。返回 rc;句柄未开时返回 INVALIDHANDLE(调用方计数)。"""
        if self.handle is None:
            return MMSYSERR_INVALIDHANDLE
        return _winmm.midiOutShortMsg(self.handle, shortmsg(status, d1, d2))

    def send_all_notes_off(self, channel: int = 0) -> int:
        return self.send_short(0xB0 | (channel & 0x0F), 123, 0)

    def send_sustain_off(self, channel: int = 0) -> int:
        return self.send_short(0xB0 | (channel & 0x0F), 64, 0)

    def reset(self) -> None:
        if self.handle is not None:
            _winmm.midiOutReset(self.handle)

    def close(self) -> None:
        if self.handle is not None:
            _winmm.midiOutReset(self.handle)
            _winmm.midiOutClose(self.handle)
            self.handle = None
