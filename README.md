# MidiCompanion — 电脑端 MIDI 伴生程序

接收手机端 [TinyMidiKeys](../TinyMidiKeys)(安卓 USB-MIDI 触屏键盘)的弹奏,
在电脑端自研钢琴卷帘里**严格 1/xx 步进**录入音符,并导出 `.mid` 拖入
X Studio / Vocaloid 填歌词。纯 Python:PySide6_Essentials 卷帘 + ctypes 调
WinMM,无第三方 MIDI 依赖。

为什么必须有这个常驻程序(关键系统约束,全部实测):

- WinMM 一次只允许一个程序持有 MIDI 输入设备,且**宿主停止读取会让 Android
  USB-MIDI 管道卡死**(X Studio 录完即失效)——本程序**永久持握 midiIn 并持续
  读取**,是设备的唯一读者;
- 电脑端另用 midiOut 打开同一设备的输出方向,向手机回发状态(网格档位、BPM、
  心跳),实现手机控制条对卷帘的遥控;
- 导出 .mid 走文件导入,彻底绕开 DAW 释放设备的行为。

## 运行

```bash
python companion.py            # GUI:PySide6 卷帘 + MIDI 线程;设备缺失时进入「无设备待机」
python companion.py --selftest # 纯逻辑自测(不 import PySide6/winmm),退出码 0=通过
```

依赖:Python 3.14 + PySide6_Essentials(见 docs/design.md §7;日志写
`companion_log.txt`)。

## 协议与设计文档

- [docs/protocol.md](docs/protocol.md):TinyMidiKeys ↔ MidiCompanion 控制协议规范
  (spec_version 1.0;手机↔电脑命令通道 ch16,CC102-119 私有号段,版本握手 + feature
  掩码能力协商)
- [docs/design.md](docs/design.md):TinyMidiKeys + MidiCompanion 架构设计 v1.0

协议文档在 TinyMidiKeys 仓库 `docs/` 各存一份,**同步维护,协议变更须两仓同时
修订**(变更铁律见 protocol.md 头部)。

## 独立版本说明

本仓库与 TinyMidiKeys(安卓端)是**两个独立 git 仓库、独立版本号**:不做
monorepo,不做版本绑死,两端靠协议版本握手各自演进。当前版本 **v0.1**
(设计文档,协议 v1)。
