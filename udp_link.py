"""MCX-UDP 传输层——电脑端(protocol.md §9,v1.1 新增)。

纯标准库(socket/struct/threading/time),不 import PySide6 / winmm / engine /
link / smf——帧编解码为纯函数,--selftest 可直接覆盖。语义层零改动:帧内的
原始 MIDI 三元组 (status, d1, d2) 喂给与 WinMM 回调同构的 queue(由 app.py
桥接),link.py / engine.py 不感知来源。

帧格式(§9.2,二进制大端,单数据报 ≤1 MTU):
  'MCX'(3B) | ver=1(1B) | type(1B) | seq u16 | tstamp u32 | count u8 | count×3B
  type: 0x01 事件 / 0x03 探测(载荷空)/ 0x04 通告(载荷 = hostname_len+hostname
        + ver_len+version + flags(bit0=USB 在线)+ rsv)
会话方向(§9.3,跨网段实测决定):手机先发起,PC 恒向「最后收到包的来源地址」
回发,绝不由 PC 主动直连手机;seq 仅做丢包诊断,不重传不重排。
"""

from __future__ import annotations

import socket
import struct
import threading
import time

MAGIC = b"MCX"
PROTOCOL_VER = 1
TYPE_EVENT = 0x01
TYPE_PROBE = 0x03
TYPE_ANNOUNCE = 0x04
DEFAULT_PORT = 50052          # protocol.md §9.1;手机端常量,PC 端可配
MAX_COUNT = 127               # count u8 域;1 MTU 内远到不了,防御性钳制
SESSION_TIMEOUT_MS = 3000     # 与 ALIVE_TIMEOUT_MS 对齐:3 s 无入站帧视为会话不活跃
SILENT_HINT_MS = 60000        # §9.6:会话在但 60 s 零包 → 防火墙自检提示

_HDR = struct.Struct(">3sBBHI B")


# ---------------------------------------------------------------------------
# 帧编解码(纯函数)
# ---------------------------------------------------------------------------

def pack_event(seq: int, tstamp_ms: int, triples) -> bytes:
    """0x01 事件帧:count × (status, d1, d2) 原始三元组。"""
    items = list(triples)[:MAX_COUNT]
    out = [_HDR.pack(MAGIC, PROTOCOL_VER, TYPE_EVENT, seq & 0xFFFF,
                     int(tstamp_ms) & 0xFFFFFFFF, len(items))]
    for status, d1, d2 in items:
        out.append(struct.pack(">BBB", status & 0xFF, d1 & 0x7F, d2 & 0x7F))
    return b"".join(out)


def pack_probe(seq: int, tstamp_ms: int) -> bytes:
    """0x03 探测帧:载荷空(count=0,§9.2)。"""
    return _HDR.pack(MAGIC, PROTOCOL_VER, TYPE_PROBE, seq & 0xFFFF,
                     int(tstamp_ms) & 0xFFFFFFFF, 0)


def pack_announce(seq: int, tstamp_ms: int, hostname: str, version: str,
                  usb_online: bool) -> bytes:
    """0x04 通告帧(§9.2):hostname_len u8 + hostname(UTF-8) + ver_len u8 +
    version(ASCII) + flags u8(bit0 USB 在线)+ rsv u8=0。"""
    host = hostname.encode("utf-8")[:32]
    ver = version.encode("ascii")[:16]
    payload = (bytes([len(host)]) + host + bytes([len(ver)]) + ver
               + bytes([1 if usb_online else 0, 0]))
    return (_HDR.pack(MAGIC, PROTOCOL_VER, TYPE_ANNOUNCE, seq & 0xFFFF,
                      int(tstamp_ms) & 0xFFFFFFFF, len(payload)) + payload)


def parse_frame(data: bytes):
    """解析帧 → dict(type, seq, tstamp, triples, hostname, version, usb_online)
    或 None(魔数/版本/长度不符;未知尾部字节一律忽略,前向兼容铁律 5 精神)。"""
    if data is None or len(data) < _HDR.size:
        return None
    magic, ver, ftype, seq, tstamp, count = _HDR.unpack(data[:_HDR.size])
    if magic != MAGIC or ver != PROTOCOL_VER:
        return None
    body = data[_HDR.size:]
    out = {"type": ftype, "seq": seq, "tstamp": tstamp, "triples": [],
           "hostname": None, "version": None, "usb_online": False}
    if ftype == TYPE_EVENT:
        if len(body) < count * 3:
            return None
        for i in range(count):
            status, d1, d2 = struct.unpack(">BBB", body[i * 3:i * 3 + 3])
            out["triples"].append((status, d1, d2))
        return out
    if ftype == TYPE_PROBE:
        return out                            # 载荷域留给未来 MINOR
    if ftype == TYPE_ANNOUNCE:
        try:
            hlen = body[0]
            host = body[1:1 + hlen].decode("utf-8", "replace")
            vlen = body[1 + hlen]
            ver_s = body[2 + hlen:2 + hlen + vlen].decode("ascii", "replace")
            flags = body[2 + hlen + vlen]
        except IndexError:
            return None
        out["hostname"] = host
        out["version"] = ver_s
        out["usb_online"] = bool(flags & 0x01)
        return out
    return None                               # 未知 type:忽略


# ---------------------------------------------------------------------------
# 本机候选 IP(状态栏显示;PC 常多网卡,design §12.6 实测 4 个地址)
# ---------------------------------------------------------------------------

def local_ip_candidates() -> list[str]:
    """UDP connect 探测(不发任何包)+ 主机名解析,去环回去重,保持顺序。"""
    ips: list[str] = []
    for probe in ("192.168.255.255", "10.255.255.255", "172.16.255.255",
                  "8.8.8.8", "1.1.1.1"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((probe, 9))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
        except OSError:
            pass
        finally:
            s.close()
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def now_ms() -> int:
    return int(time.monotonic() * 1000.0) & 0xFFFFFFFF


_seq_counter = 0


def next_seq() -> int:
    """诊断用帧序号(进程内自增,u16 回绕;与协议心跳的模 16 序号无关)。"""
    global _seq_counter
    _seq_counter = (_seq_counter + 1) & 0xFFFF
    return _seq_counter


def log_stub(_text: str) -> None:
    pass


# ---------------------------------------------------------------------------
# 接收线程 + 出站单路仲裁的 UDP 侧
# ---------------------------------------------------------------------------

class UdpLink:
    """PC 端 UDP 会话:bind 0.0.0.0:50052;0x01 → on_triples(与 WinMM 回调同构
    地交给调用方入队);0x03 探测 → 按 §9.2 回 0x04 通告到来源地址;seq 仅做
    丢包计数(§9.2)。出站 send_event 只发往最后来源地址(§9.3),绝不主动直连。"""

    def __init__(self, port: int = DEFAULT_PORT, on_triples=None, log=log_stub):
        self.port = port
        self.on_triples = on_triples          # (triples, src_addr) -> None
        self._log = log
        self.ok = False
        self.peer = None                      # (ip, port) 最后入站帧来源(§9.3)
        self.last_rx_mono_ms = None           # 最近入站(单调毫秒)
        self.rx_count = 0
        self.tx_count = 0
        self.lost = 0                         # seq 空洞估计(仅诊断)
        self._last_seq = None
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._sock.bind(("0.0.0.0", port))
            self.ok = True
        except OSError as exc:
            self._log(f"udp bind failed port {port}: {exc!r}")
        self._thread = None
        self._stop = threading.Event()
        self._usb_online_cb = None            # () -> bool(通告时的 USB 在线标志)
        self._hostname = socket.gethostname()
        self._version = ""
        if self.ok:
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="mcx-udp-rx")
            self._thread.start()

    # -- 生命周期 ------------------------------------------------------------

    def start(self, hostname: str, version: str, usb_online_cb) -> None:
        self._hostname = hostname
        self._version = version
        self._usb_online_cb = usb_online_cb

    def stop(self) -> None:
        self._stop.set()
        if self.ok:
            try:
                # 发一条空探测唤醒阻塞在 recvfrom 的线程?UDP 无连接,直接关闭即可
                self._sock.close()
            except OSError:
                pass

    # -- 入站 ------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(2048)
            except OSError:
                return                        # socket closed on stop
            frame = parse_frame(data)
            if frame is None:
                continue
            self.rx_count += 1
            self.peer = addr
            self.last_rx_mono_ms = time.monotonic() * 1000.0
            self._count_gap(frame["seq"])
            if frame["type"] == TYPE_EVENT and frame["triples"]:
                if self.on_triples is not None:
                    try:
                        self.on_triples(frame["triples"], addr)
                    except Exception as exc:  # noqa: BLE001 - 永不让线程带异常退出
                        self._log(f"udp on_triples error: {exc!r}")
            elif frame["type"] == TYPE_PROBE:
                usb = False
                if self._usb_online_cb is not None:
                    try:
                        usb = bool(self._usb_online_cb())
                    except Exception:
                        usb = False
                try:
                    self._sock.sendto(pack_announce(next_seq(), now_ms(),
                                                    self._hostname,
                                                    self._version or "0", usb), addr)
                    self.tx_count += 1
                except OSError:
                    pass

    def _count_gap(self, seq: int) -> None:
        if self._last_seq is None or seq == self._last_seq:
            self._last_seq = seq
            return
        gap = (seq - self._last_seq - 1) & 0xFFFF
        if gap < 0x8000:
            self.lost += gap
        self._last_seq = seq

    # -- 出站(仲裁层调用;调用方保证 USB 不活时才走这里,§9.4) ---------------

    def has_session(self) -> bool:
        """会话活跃:见过入站帧且 3 s 内仍有(手机心跳 1 Hz,对齐判离线窗口)。"""
        return (self.peer is not None and self.last_rx_mono_ms is not None
                and (time.monotonic() * 1000.0 - self.last_rx_mono_ms) <= SESSION_TIMEOUT_MS)

    def send_event(self, triples) -> int:
        """0x01 事件帧发往最后来源地址。返回失败条数(调用方与 midiOut 同口径)。"""
        if not (self.ok and self.peer):
            return len(list(triples))
        try:
            self._sock.sendto(pack_event(next_seq(), now_ms(), triples), self.peer)
            self.tx_count += 1
            return 0
        except OSError as exc:
            self._log(f"udp send failed: {exc!r}")
            return len(list(triples))

    def silent_hint(self) -> bool:
        """§9.6:会话曾有包但已 60 s 零入站 → True(调用方显示防火墙自检提示,
        恢复入站后自动转 False)。"""
        if self.peer is None or self.last_rx_mono_ms is None:
            return False
        return (time.monotonic() * 1000.0 - self.last_rx_mono_ms) > SILENT_HINT_MS
