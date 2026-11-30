# MidiCompanion — 电脑端 MIDI 卷帘步进录入器(Piano Roll Step Editor)

把安卓手机 [TinyMidiKeys](https://github.com/fanquanpp/TinyMidiKeys) 变成电脑的
**MIDI 键盘 + 卷帘遥控器**:电脑端永久持握 WinMM MIDI 输入设备,在自研 PySide6
钢琴卷帘里**严格 1/xx 步进**录入音符,导出 `.mid`(format 1 / 480 PPQ)拖入
X Studio / Vocaloid 填歌词。纯 Python(PySide6_Essentials + ctypes WinMM,
SMF 读写为内嵌缝合代码,无第三方 MIDI 运行时依赖)。

> 为什么需要常驻程序(实测系统约束):WinMM 一次只允许一个程序持有一个 MIDI
> 输入设备,且**宿主停止读取会让 Android USB-MIDI 管道卡死**(X Studio 录完即
> 失效)——本程序永久持握 `midiIn` 并持续读取,是设备的唯一读者;导出走文件
> 导入,彻底绕开 DAW 释放设备的行为。详见 [docs/design.md](docs/design.md) §1。

## 功能

- **步进录入引擎**(`engine.py`,纯标准库可自测):音符按 90ms 和弦窗口分组
  提交,同格整格替换,光标随提交推进;滑音/刮奏(>90ms)不粘连,同键快速
  重复正确分格;网格档位 10 档 `GRIDS=(1,2,3,4,6,8,12,16,24,32)`,默认 1/8 音符。
- **网格系统**:1/4-1/128 音符时值命名表,与 X Studio 直分档语义对齐
  (十档 ⊇ X Studio 六档,超集);两端(手机短式/电脑长式)同源一表
  (`engine.py:26-30`,design.md §12.5)。
- **完整编辑器四工具**(v0.4.0):选中(F1,点选/框选/Ctrl 对称差/Shift 加选/
  拖动移动/拖右缘改长)、画笔(F2,落音有声)、橡皮(F3)、分割(F4,一键两半,
  单条 undo 原子还原)。
- **随身手机遥控**:手机常驻控制行改网格档位、空音 0(休止)、试听、
  ◀▶⏮ 播放线遥控、BPM±,经协议 v1.2 的 CC116 空闲位回传
  (`app.py:1013-1036`,protocol.md §3.1)。
- **MCX-UDP WiFi 传输**(v1.1+):同一 WiFi/热点/局域网下 UDP 50052 自动发现
  连接;**USB 恒优先仲裁**——live USB midiOut 会话恒胜出,USB 掉线自动回
  WiFi,双路径永不同发(`app.py:264-278`,protocol.md §9.4)。
- **GS 音源试听与监听**:GS Wavetable 独占懒开,「实时监听」把手机任意通道
  音符/延音不等提交直通音源;画笔落音经编辑预览发声;All-Notes-Off 保护
  监听长音(`app.py:238-298、712-740`)。
- **SMF 导出**:format 1 / 480 PPQ / tempo + 4/4 meta / track2 = ch1 音符
  (`companion.py:65-87`);固定落盘 `export.mid`(重名递增)。
- **数字简谱导出**(`jianpu.py`):MIDI → jianpu-ly 语法 txt,自动选调
  (最少临时升降号)、跨小节 `~` 延音线切分、末小节补休止、和弦/单声部两种
  模式,规则源自 [docs/research/jianpu-export.md](docs/research/jianpu-export.md)。
- **撤销/重做与工程**:Ctrl+Z/Y LIFO 全操作撤销(含手机提交与鼠标编辑混排);
  工程 JSON 存取(`companion_project.json`)。
- **离线可用**:无 MIDI 设备时进入「无设备待机」,编辑/撤销/导出/简谱导出
  全部可用——**双端独立可用,连接只是增强**(design.md §14.7)。

## 安装与运行

### 方式一:Python 直跑(源码)

```bash
pip install PySide6_Essentials shiboken6      # 或 pip install -r requirements.txt
python companion.py              # GUI:PySide6 卷帘 + WinMM 永久读者线程
python companion.py --selftest   # 纯逻辑自测 28 项,退出码 0 = 通过(不 import PySide6/winmm)
python companion.py --smoke      # 离屏装配冒烟(不打开 MIDI 设备)
```

依赖:Python 3.12+(本机 3.14 实测)+ PySide6_Essentials 6.12 + shiboken6;
无需 mido 等第三方 MIDI 库(`engine/link/smf/udp_link/jianpu/winmm` 全部纯
标准库)。日志写 `companion_log.txt`;导出/工程落盘在 exe/仓库目录下。

### 方式二:Windows exe(推荐普通用户)

从 [Releases](https://github.com/fanquanpp/MidiCompanion/releases) 下载
`MidiCompanion-vX.Y.Z-win64.zip`,解压后 `companion\companion.exe` 直接运行
(onedir 形态:exe 与 `_internal\` 必须一起移动)。

自行打包:

```bat
build_exe.bat    :: PyInstaller onedir+windowed,产物 dist\companion\companion.exe(约 103 MB)
```

- 图标 `assets\companion.ico`;`companion.exe --selftest` 退出码 0 = 自测通过;
- 未签名产物可能被 SmartScreen/杀软拦截(未验证风险,如实标注):首次运行
  选「仍要运行」或添加排除项;
- WiFi 模式首次监听会弹 Windows 防火墙提示,点「允许」;若已拒绝,管理员运行:

```text
netsh advfirewall firewall add rule name="MidiCompanion UDP" dir=in action=allow protocol=UDP localport=50052 profile=any
```

## 使用说明(快捷键与鼠标)

| 操作 | 键/鼠标 |
| --- | --- |
| 切网格 | **1-6** = 1/4、1/8、1/16、1/32、1/64、1/128 音符(索引 0/1/3/5/7/9;`roll.py:44-47`) |
| 吸附开关 | **~(反引号)**;Alt 拖动 = 临时不吸附 |
| 空格 | 休止/空推进一格(有意偏离 X Studio「空格=播放」——休止是本工具高频操作) |
| 试听/停止 | **Enter** |
| 撤销/重做 | **Ctrl+Z / Ctrl+Y(或 Ctrl+Shift+Z)**,一次还原一次完整操作 |
| 删除选中 | **Backspace / Delete** |
| 工具 | **F1** 选中、**F2** 画笔、**F3** 橡皮、**F4** 分割 |
| 光标 | **←/→** 左右一格 |
| 音高 | **↑/↓** 移动选中音符/编辑行(±半音);**Shift/Ctrl+↑/↓** ±八度(`roll.py:873-885`) |
| 全选/清选 | Ctrl+A / Esc |
| 工程 | Ctrl+N / Ctrl+O / Ctrl+S 新建/打开/保存 |
| 鼠标 | 左键按当前工具(点选/框选/画/擦/割);右键音符 = 删除;滚轮 = 纵向滚动(暂停自动跟随);**Shift+滚轮 = 横向**;Ctrl+滚轮 = 指针锚点缩放(`roll.py:803-820`) |

## 配套安卓端:TinyMidiKeys

电脑端与手机端是**两个独立 git 仓库、独立版本号**(不 monorepo、不绑死,
兼容性由协议版本握手 + feature 掩码决定,protocol.md §6):

- 手机端仓库:<https://github.com/fanquanpp/TinyMidiKeys>
  (USB/WiFi MIDI 键盘 + 随身钢琴 + 卷帘遥控,当前 v1.4.0)
- 协议规范:[docs/protocol.md](docs/protocol.md)(spec_version 1.2)在两仓
  `docs/` 各存一份,**同步维护,协议变更须两仓同一逻辑变更内同步修订**
  (变更铁律见 protocol.md 头部);[docs/design.md](docs/design.md) 同理。

## 架构速览

| 文件 | 职责 | 依赖纪律 |
| --- | --- | --- |
| `companion.py` | 入口/门禁契约;SMF 导出与工程落盘;`--selftest`(28 项断言)/`--smoke` | 装配层 |
| `app.py` | 主窗口装配;MidiIO(WinMM 永久读者/手机 midiOut/GS 音源);播放线程;UDP 桥接与单路径仲裁 | Qt 主线程 |
| `engine.py` | 步进录入引擎:和弦窗口 90ms、网格换算、undo/redo、split;480 PPQ | 纯标准库 |
| `link.py` | 协议编解码与状态机:CC102-119 号段、心跳/序号/重同步、版本握手 | 纯标准库 |
| `roll.py` | PySide6 钢琴卷帘控件:四工具、吸附、缩放、跟随、真实感琴键 | 仅 PySide6 |
| `smf.py` | SMF 解析/写出(format 0/1、VLQ、PPQ);**缝合自 acscpt/montyroll 0.5.0(MIT,保留 SPDX 头)** | 纯标准库 |
| `winmm.py` | WinMM ctypes 底座:midiIn 回调(唯一读者)/midiOut;常量以本机探针实测为准 | 仅 win32 |
| `udp_link.py` | MCX-UDP 传输层:UDP 50052、PROBE 发现、事件帧、与 USB 并存 | 纯标准库 |
| `jianpu.py` | MIDI → 数字简谱(jianpu-ly 语法)转换器:自动选调/量化/延音线切分 | 纯标准库 |

设计全文与逐迭代实现记录:[docs/design.md](docs/design.md)(§1-§11 总体设计、
§12-§14 v2/v3/v4 迭代规格);协议全文:[docs/protocol.md](docs/protocol.md);
调研:[docs/research/](docs/research/)(简谱导出、LMMS 二次开发评估)。

### 版本历史

| 仓库 Release | APP_VERSION | 内容 |
| --- | --- | --- |
| v0.1(设计稿) | — | 设计文档(协议 v1) |
| 电脑端卷帘录入器 v1 | 1.0.0 | 引擎 + 卷帘 + WinMM 永久读者 |
| v0.2 | 1.1.0 | X Studio 对齐 UI + 声音监听 + MCX-UDP WiFi + 打包 |
| v0.3.0 | 1.2.0 | 琴键缩放聚焦/真实感/C 键红点/小节标尺/播放线遥控;简谱导出(协议 v1.2) |
| **v0.4.0(当前)** | 1.3.0 | 完整编辑器四工具 + 键盘重绘(JDXI 缝合)+ 工具栏固定两行 |

> 命名注记:早期 Release 名与 APP_VERSION 不同步(v0.3.0 ↔ 1.2.0);自 v0.4.0 起
> Release 名 = tag = 仓库版本号,对应关系已在本表注明。手机端 TinyMidiKeys 当前
> v1.4.0(versionCode 5),与本仓库版本互相独立。

## 致谢与出处(逐条,含许可证)

以下均为「缝合/参考」关系,逐条登记许可与用法(design.md §9、§14.4):

| 来源 | 许可证 | 用法 |
| --- | --- | --- |
| [markxbrooks/JDXI-Editor](https://github.com/markxbrooks/JDXI-Editor) | MIT | **缝合**:钢琴键盘绘制参数(键描边、按压高亮条、C 红点色),design.md §14.4 |
| [ouestlabs/audio-ui](https://github.com/ouestlabs/audio-ui) | MIT | **缝合**:骑缝黑键布局数学(`piano.ts`) |
| [juzzlin/Noteahead](https://github.com/juzzlin/Noteahead) | GPL-3.0 | **仅数值翻译,不搬代码**:白/黑键 4-stop 渐变、键缝、投影的具体色值/尺寸 |
| [acscpt/montyroll](https://github.com/acscpt/montyroll) 0.5.0 | MIT | **缝合**:`smf.py` 直接来自其 `montyroll/smf.py`(保留 SPDX 头),SMF 读写 |
| [ssb22/jianpu-ly](https://github.com/ssb22/jianpu-ly) | Apache-2.0 | 简谱输出语法与可选印刷级 PDF 后端(用法见 [docs/research/jianpu-export.md](docs/research/jianpu-export.md)) |
| [ls111934/midi2pdf](https://github.com/ls111934/midi2pdf) | MIT | 简谱转换算法参考(音级映射/自动选调规则) |
| [OpenMPT](https://github.com/OpenMPT/openmpt) `View_pat.cpp` | BSD-3-Clause | 仅参考步进录入/和弦窗口交互思路,不搬代码 |
| [FamiStudio](https://github.com/BleuBleu/FamiStudio) `PianoRoll.cs` | MIT | 仅参考吸附/拖拽手感思路,不搬代码 |
| win32midi(winmm ctypes 骨架) | BSD-3-Clause | 结构参考;常量/槽位以自写探针实测为准(`winmm.py` 头注) |
| [mido](https://github.com/mido/mido) | MIT | **评估过、未引入**(避免第三方运行时依赖,design.md §3);SMF 能力由内嵌缝合的 montyroll 提供 |
| [mikke89/android-midi-samples](https://github.com/android/midi-samples) MidiFramer | Apache-2.0 | 仅思路参考(TinyMidiKeys 端 CommandLink 自行实现) |
| [philburk/android-midisuite](https://github.com/philburk/android-midisuite) MidiTools | Apache-2.0 | 仅接收方向/生命周期思路参考(TinyMidiKeys 端) |
| [PySide6 / Qt for Python](https://doc.qt.io/qtforpython/) | LGPL-3.0 | GUI 框架(requirements.txt 仅装 Essentials) |
| [PyInstaller](https://pyinstaller.org/) | 自定义 GPL 兼容许可证 | exe 打包(build_exe.bat) |
| 网易 [X Studio](https://xstudio.music.163.com/) | 非开源 | **产品思路/交互参考,非代码**:快捷键对齐表、网格命名、默认导出目录(design.md §12.5) |
| Cakewalk / FL Studio / Cubase / Synthesizer V | — | 通用 DAW 惯例参考(§7 交互/配色调研记录) |
| LMMS | GPL-2.0+ | 评估过二次开发替代方案,**未采纳**(详见 [docs/research/lmms-evaluation.md](docs/research/lmms-evaluation.md)) |

GPL 项目(Noteahead、LMMS)一律只参考思路/翻译数值,不搬代码。

## License

[MIT](LICENSE) © 2026 fanqu。第三方组件/参考来源各自按其许可证授权
(见上表),本项目不重新授权任何第三方代码;缝合来源的许可头(SPF/MIT)
在对应源文件内保留。

## 与其他程序的共存

本程序运行期间永久持握 midiIn 并持续读取(唯一读者)。在无多客户端红利的
老 Windows 栈上,其他程序 `midiInOpen` 同一设备会失败——需先退出本程序再用
其他 DAW 直收手机;本工作流不要求 DAW 持设备(导 .mid 文件导入),通常无此需要。
