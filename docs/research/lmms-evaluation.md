# LMMS 二次开发替代自研电脑端——评估报告

> 评估轮次:2026-11-30。**只评估,未动任何代码。**
> 评估对象:用 LMMS(Linux MultiMedia Studio)二次开发替代自研的 MidiCompanion(电脑端)。
> 结论先行:**不建议转 LMMS 二次开发;继续自研 MidiCompanion,可选吸收「导出对接 LMMS」的混合增强。** 详见 §6。

---

## 0. 证据与方法的诚实清单

本报告每条主张都标注来源;分三类:

| 标记 | 含义 |
|------|------|
| 【实测】 | 本轮在本机实际运行命令或实读文件得到 |
| 【API/文档】 | 本轮经网络抓取的官方一手材料(GitHub API、源码文件、官方 wiki) |
| 【任务给定】 | 任务材料给定的环境事实/上一轮真机结论,本轮未重做 |
| 【二手】 | 第三方社区信息(如 Reddit 反馈),未经一手验证 |

**本轮未能做到的事(如实声明):**

1. **X Studio 截图未找到。** 任务说「路径在任务里」,但任务文本未给出具体路径;全工作区搜索 `*.png/jpg/jpeg/webp`(排除 .git/mipmap/build)仅得 4 张:`.tmp-research/scr.png`、`scr2.png`(实读确认是**手机端 TinyMidiKeys 运行截图**:25 键键盘 + C3/C4/C5 音名 + 连接状态栏)与 `e2e_phone*.png`(上一轮 e2e 验证截图)。**X Studio 主界面/快捷键面板截图缺失,相关对标信息仅引自任务文字描述。**
2. **未实际安装/构建 LMMS。** 构建成本结论基于其官方构建文档与 CMakeLists 的静态分析,不是本机实测构建时长(理由见 §3:连工具链都为零,实测构建需先装 MSYS2 全家桶,超出本轮范围)。
3. LMMS **安装后磁盘占用未实测**(仅实测安装包体积);Reddit「导出 MIDI 质量差」帖未直接访问,标【二手】。
4. 「USB 重枚举后 WinMM 句柄僵死」的**真机复现未重做**,引用上一轮结论【任务给定】;但缺陷的代码层成因本轮已定位(§5.4)。
5. WiFi/蓝牙连接需求只给了方向性判断,未做链路选型(见 §4.3)。

---

## 1. 维度一:许可证——GPL-2.0 对 MIT 双仓库的影响

### 1.1 事实【API/文档】

- LMMS 仓库许可:GitHub API `GET /repos/LMMS/lmms` → `license.spdx_id = "GPL-2.0"`(2026-11-29 实测拉取);`LICENSE.txt`(master 分支 raw 文件,已下载本地比对)全文为 GNU GPL **v2** 许可文本。
- 源码文件头部声明(实测 `src/core/midi/MidiController.cpp` 头部):`modify it under the terms of the GNU General Public License as published by the Free Software Foundation; either version 2 of the License, or (at your option) any later version`——即 **GPLv2+**(v2 或更高,由开发者任选其一执行)。
- 我们两仓库均为 MIT【实测】:实读 `MidiCompanion/LICENSE`、`TinyMidiKeys/LICENSE`,均为 `MIT License / Copyright (c) 2026 fanqu`。`design.md:9` 也明文「两仓库均采用 MIT」。
- GPLv2 允许商用收费分发(实读 LICENSE.txt 开篇:`Everyone is permitted to copy and distribute verbatim copies ... charge for this service if you wish`),但义务是**随附或可索取完整对应源码**、保留许可声明、用户可自由再分发。

### 1.2 传染性分析

- **电脑端 MidiCompanion**:二次开发 = 修改 LMMS 源码并与其编译为一个程序(链接合并),构成 GPL 意义上的衍生作品。分发的 exe 及其源码**整体必须以 GPLv2+ 提供**;MIT 部分并入 GPL 工程是合法的(MIT 许可证与 GPLv2 兼容,方向单向),但我们自己的代码也随之落入 GPL 约束——**失去闭源化、应用商店专有分发、商业授权许可的选项**,且任何拿到 exe 的用户都可索取源码并合法再分发。这不是「能否商用」的阻断(GPLv2 可以卖),而是**产品形态自由度的永久让渡**。
- **手机端 TinyMidiKeys**:**不受传染**。它与电脑端通过 USB-MIDI 物理通道上的字节流通信(`docs/protocol.md` 定义的 ch1 音符 + ch16 CC102-119),是「独立程序 + 协议通信」,不构成衍生作品。手机端继续 MIT、未来闭源上架商店都不受影响。
- **smf.py 缝合先例佐证方向性**:我们此前的选型正是利用了单向兼容——缝合 MIT 的 montyroll/smf.py 进 MIT 工程(`smf.py:1-13` SPDX 头,`design.md:122-123`);反方向(GPL 代码进 MIT 工程)则不可行,LMMS 属于反方向。

### 1.3 维度结论

许可证**可行但不自由**:不阻断交付,但把电脑端钉死在 GPLv2+ 上。对一个服务入门用户的工具软件,这是**无收益的约束**——LMMS 的 GPL 我们用不到其任何代码也能达成同等功能。

---

## 2. 维度二:技术栈——C++/Qt 构建链 vs 已跑通的 PySide6

### 2.1 LMMS 的 Windows 构建要求【API/文档,本轮抓取官方材料】

- `CMakeLists.txt`(master,实测抓取):默认 **Qt5**(最低 5.15,行 279-281);Qt6 为实验选项 `WANT_QT6` **默认 OFF**(行 119,最低 6.0/6.8,行 270-277)。依赖组件 `Core Gui Widgets Xml Svg` + LinguistTools(行 284-285)。
- 官方 wiki《Dependencies-Windows》(raw markdown 265 行,实测抓取)给出**两条路线**:
  - **MSYS2**:先 `pacman -Syu` 更新,再一条 pacboy 命令装 **17 个包**:`cmake:p cc:p libsndfile:p fluidsynth:p fltk:p fftw:p libsamplerate:p libgig:p SDL2:p stk:p qt5-base:p qt5-svg:p lv2:p lilv:p jack2:p nsis:p perl-list-moreutils:p perl-xml-parser:p`;且必须在 UCRT64/CLANG64 终端(MINGW64 缺包、MSYS 终端禁用);wiki 还明确记录已知坑——旧 PR 需手动 `sed` 给 ZynAddSubFx 补 `windows.h` include、CMake policy CMP0050 报错需手改。
  - **MSVC**:Visual Studio 2022(C++ 工具集)+ Qt 官方安装器装 **Qt 6.8.3**(需注册账号)+ **手动另装 CMake**(VS 自带的不能用)+ **vcpkg 装 11 个依赖**(`fftw3 libsamplerate libsndfile lilv lv2 sdl2 fluidsynth fltk portaudio libstk vulkan`)。
- 上游发布节奏:GitHub Releases API 实测——最新**稳定版 v1.2.2 发布于 2020-07-04**(已 6 年多);最新 release 是 **v1.3.0-alpha.2**(2026-09-06,prerelease);alpha.1(2020-11)→ alpha.2(2026)间隔 **6 年**。二次开发只能基于 master/alpha 分支,意味着跟随上游的每次 rebase 都要跨年际周期重放补丁。
- 仓库体量:`size = 101668 KB`(≈99 MB 源码,GitHub API 实测);仅卷帘一个文件 `src/gui/editors/PianoRoll.cpp` 就是 **5910 行** C++(raw 文件实测 `wc -l`)。

### 2.2 本机现状【实测】

- `which gcc cmake ninja qmake` → **全部不存在**(Git Bash PATH 无任何 C++/CMake/Qt 工具链,退出码 1)。
- `which python` → `C:/Atian/Python/python`,Python 3.14.6;PySide6 已装并验证【任务给定;`design.md:119` 记录当时实测 `import PySide6` → 6.12.0】。
- 安装成本对比:PySide6 路线 = 2 个 pip 包(`requirements.txt`:`PySide6_Essentials==6.12.0 shiboken6==6.12.0`);LMMS 路线 = MSYS2 全家桶或 VS2022+Qt6.8.3+vcpkg,**从零到能编译**即数小时起步,还不含读懂 5910 行 PianoRoll.cpp 的时间。

### 2.3 「真正的 exe」问题【实测/文档】

用户诉求之一是 exe 化。两条路线的打包成本:
- PySide6 路线:PyInstaller/Nuitka 打包(未验证,列为后续验证项;但这是**单一脚本仓库的打包**,改动面小);
- LMMS 路线:官方用 NSIS 打包(wiki `nsis:p` 依赖即为此)——但前提是整条 C++ 链先跑通,且我们的改动(协议嵌入)散布在其核心文件中,每次都要全量重编。
- LMMS 产物本身的体积:安装包 v1.2.2 win64 = **35.1 MB**、v1.3.0-alpha.2 x64 = **123.6 MB**(GitHub Releases assets 实测;装后体积未实测)。

### 2.4 维度结论

构建链从零搭建 + 年际周期的上游合并节奏 + 99MB 陌生 C++ 代码库,**全面劣于**已端到端真机验证的 PySide6 基线(7 个 Python 模块共 **3314 行**,`wc -l` 实测;协议两端真机联调通过【任务给定/上一轮交付】)。

---

## 3. 维度三:功能匹配度——嵌入手机协议要改 LMMS 核心输入层

### 3.1 我们的核心需求(基线事实【实测】)

核心 = **手机遥控步进录入 + 轻量卷帘 + 导出 .mid**(`design.md:15-30` 工作流:手机触屏 → 电脑卷帘步进占位 → 导出 .mid → 拖入 X Studio 填歌词)。支撑它的是三层自研件:

1. **协议层**(两端已同步定型 v1.0):`link.py:32-56` CC102-119 号段、心跳/握手/降级状态机(`link.py:179-291` SeqGen/HeartbeatTracker/LinkState);手机侧镜像 `CommandLink.kt:62-101` 同一套常量与语义,`CommandLink.kt:313-348` 发送逻辑。号段选型有正式迁移记录(`protocol.md:45-54`:原型 CC70-74 撞 GM2 Sound Controller,迁至 CC102-119 官方 Undefined 区)。
2. **录入引擎**(纯逻辑可自测):`engine.py` 369 行——GRIDS 十档(`engine.py:20`)、90ms 和弦窗口(`engine.py:22,186-193`)、未决群组长按重叠(`engine.py:143-208`)、占格碰撞顺延(`engine.py:195-208`)、undo/redo(`engine.py:327-358`)。**这是产品差异化所在,LMMS 里不存在等价物。**
3. **WinMM 底座**:`winmm.py` 274 行 ctypes 绑定(MidiInProc 5 槽位实测结论,`winmm.py:88-121`)。

### 3.2 LMMS 侧的对应缺口【API/文档,本轮读源码】

| 我们需要 | LMMS 现状 | 缺口 |
|----------|-----------|------|
| ch16 CC102-119 → 卷帘动作(切档/撤销/休止/试听) | MIDI 输入链 `MidiWinMM.cpp:179-221`:`MIM_DATA → MidiEvent → port->processInEvent()`,面向乐器/MidiPort;`MidiController.cpp` 的 CC 映射只产 0..1 连续自动化值(连旋钮用) | **没有「CC → 编辑器动作」的任何机制**。CC 只能驱动连续参数,无法映射光标步进/撤销/休止。社区佐证【二手/issue】:连把 Beat+Bassline 的 step 按钮 MIDI 化都是未实现的功能请求(GitHub issue #8435);LMMS 无「MIDI learn」至编辑器 |
| 90ms 和弦窗口/未决群组/占格顺延引擎 | PianoRoll 自带 step recorder(`PianoRoll.cpp:201-202,861-872,1313-1315` 引用;`StepRecorderWidget.cpp` 仅是画红色步进区间的 QPainter 控件),语义 =「键盘按键驱动、写入当前 MidiClip」 | 语义完全不同(无和弦窗口、无多未决群组、无整格替换规格)。要嵌入必须改 `PianoRoll.cpp`(5910 行)内部状态机,并适配其 TimePos/beats-per-tact 时间模型(与我们 480PPQ 自由 tick 不同,`engine.py:19`,导出规格需重对齐) |
| 撤销 = 多重集差分 + 光标恢复(`engine.py:77-92`) | LMMS 撤销 = song state 快照栈 | CC113→LMMS undo 的粒度/语义不匹配,需改 |
| 心跳/握手/降级(1Hz 存活集,3s 判离线,`link.py:243-291`) | 无此概念 | 全部 C++ 重写 + Qt 定时器 |
| 导出 .mid(480PPQ,`smf.py` 382 行直出) | LMMS 有 File → Export MIDI(官方手册确认)【API/文档】;但社区反馈导出质量差——「每个通道乐器变钢琴、丢音量/自动化」【二手,Reddit r/lmms】 | 若要保真导出仍需自己写导出路径 |

即:嵌入协议 ≈ 把 `link.py` + `engine.py`(约 1000 行)与 `protocol.md` 全部规格**用 C++ 在 LMMS 核心里重写一遍**,改动散布于 PianoRoll.cpp(5910 行)/MidiWinMM/MidiClient 等大文件;此后每次跟随上游(年际周期)都要在这些文件上重放补丁。对照:在自研代码里加功能 = 改自己 537 行的 `roll.py`、738 行的 `app.py`,零合并成本。

### 3.3 LMMS 的真实优势(如实记录)

- 自带音源与完整 DAW 能力(SongEditor/AutomationEditor/乐器库),「两头没声音」的监听发声在 LMMS 里天然有解;
- 卷帘交互成熟。
但注意:我们的监听发声缺的是 **WinMM GS Wavetable 直通实现**(`design.md:314-319` 已定规格:任意通道音符 + CC64/CC123 转发 OUT[0],GS 独占 MMSYSERR_ALLOCATED 已实测,`winmm.py:33`),补齐它比把声音引擎换宿主便宜得多;而「导出 .mid 拖 X Studio 填歌词」的下游已经有了,LMMS 的 DAW 能力与既定工作流重叠度低。

### 3.4 维度结论

**不匹配。** LMMS 能给的是我们不要的(DAW/音源/轨道),我们要的是它没有的(CC→编辑器动作、和弦窗口步进引擎)。二次开发 = 在 99MB 陌生代码库里重写全部差异化逻辑,且永久承担 rebase 税。

---

## 4. 维度四:用户价值——入门者视角

### 4.1 用户画像与实测诉求【任务给定/上一轮交付】

用户 = 买不起 MIDI 键盘的入门者。实测反馈:手机按 1/xx 显示控件崩溃;两端都没声音;卷帘键盘不跟随滚动;按钮大小不一;要真正的 exe;要 WiFi/局域网/蓝牙;手机琴键要全音名。对标物是 X Studio 风格的**单窗口轻量录入器**(截图诉求:卷帘 + 键位标注 + 网格下拉 + 快捷键表)。

### 4.2 LMMS 对每条诉求的映射【逐条】

| 用户诉求 | 转 LMMS 是否解决 | 依据 |
|----------|------------------|------|
| 手机按 1/xx 崩溃 | ❌ 无关 | 手机端 bug(TinyMidiKeys 显示控件),与电脑端技术栈无关 |
| 两端都没声音 | ❌ 不解决,反而绕远 | 缺的是 GS 直通实现(design.md:314-319 规格);LMMS 有音源但等于「换宿主」,WinMM 独占/直通问题照样要处理;且重枚举僵死缺陷在 LMMS 的 WinMM 后端也存在与否需另行验证 |
| 卷帘不跟随/按钮不一 | ❌ 无关 | 自研 UI 缺陷,与平台无关 |
| 要真正的 exe | ⚠️ 两边都要做打包 | LMMS 打包还叠加 C++ 链成本(§2.2) |
| WiFi/局域网/蓝牙 | ❌ 无关 | 这是**链路层**需求:现协议跑在 USB-MIDI 物理层上(`protocol.md:19-21`),`link.py`/`CommandLink.kt` 与物理层无关;方案 = 加桥(局域网 TCP/rtpMIDI)把同一套 CC102-119 字节流搬过去——自研架构里协议层与传输层天然解耦(纯逻辑模块不依赖设备),换 LMMS 反而要深改其 WinMM 后端 |
| 体积/复杂度伤害体验 | ✅ 反向确认 | 安装包 35.1MB(v1.2.2)/123.6MB(alpha.2)【API 实测】;装后体积未实测;启动即完整 DAW(Song Editor/FX Mixer/乐器浏览器),对「手机弹+电脑看+导出」的单窗任务,认知成本远高于一个轻量卷帘工具 |

### 4.3 维度结论

对入门用户,LMMS 的体积与复杂度**是负资产**:90% 的功能(Song Editor 33KB、AutomationEditor 62KB 源码体量【API 实测】、轨道/乐器/FX)与用户工作流无关,而用户要的每一项都要在自研侧补齐。LMMS 唯一的用户价值场景是「想继续玩 DAW 的进阶用户」——那是 X Studio 已覆盖的下游。

---

## 5. 上一轮缺陷与「换 LMMS 能否顺带解决」【代码定位 + 任务给定】

本轮必修缺陷:**USB 重枚举后 WinMM 输入句柄僵死(MIM_CLOSE 不回调,is_open 轮询永不重开,只能重启进程)【任务给定,上一轮真机实测】**。

代码层成因定位【实测】:
- `winmm.py:192-194`:`is_open` property 仅判 `self.handle is not None`——句柄僵死后恒为 True;
- `app.py:76-83`(`poll_devices`):`is_open` 为 True 直接 return,**永不重开**;
- `app.py:540-543`(`_drain`):其实已有「收到 MIM_CLOSE 标记 → `close_input()` → 下轮 poll 重开」的恢复链路;但上一轮真机实测证明**重枚举时 winmm 不投递 MIM_CLOSE 回调**,恢复链路的前置条件不成立 → 僵死。

结论:该缺陷是**自研代码 20 行内的可修问题**(修复方向:以「心跳存活集缺席 + midi_in_count/设备名轮询变化」驱动主动 close+reopen,不再依赖 MIM_CLOSE)。换 LMMS **不能**顺带解决:LMMS 的 WinMM 后端(`MidiWinMM.cpp`)面临同一系统行为,而且到时我们要在其 99MB 代码库里定位它是否处理了该场景——比在自己 274 行的 `winmm.py` 里修贵一个数量级。

---

## 6. 三方案对比与最终建议

### 6.1 对比表

| 维度 | A. 继续自研 MidiCompanion | B. 转 LMMS 二次开发 | C. 混合:仅导出对接 LMMS |
|------|---------------------------|---------------------|--------------------------|
| 许可证 | MIT 自由 | 电脑端钉死 GPLv2+,失闭源/商店选项 | MIT 不变(LMMS 仅作可选外部程序,不链接不分发其代码,无衍生问题) |
| 构建链 | 已跑通(PySide6 6.12 + pip,2 包) | 本机零工具链;MSYS2 17 包或 VS2022+Qt6.8.3+vcpkg 11 依赖;官方文档自录已知坑 | 同 A |
| 功能匹配 | 协议 v1.0 两端定型,引擎已验证 | CC→编辑器动作机制不存在;和弦窗口引擎须在 5910 行 PianoRoll.cpp 中重写;年际 rebase 税 | 同 A |
| 缺陷修复 | WinMM 僵死 20 行级可修;GS 直通按既定规格补 | 同样的系统问题,定位与修复成本放大 | 同 A |
| 用户价值 | 单窗口轻量,贴 X Studio 对标 | 完整 DAW,体积/认知成本反噬入门者 | 同 A,并白得「在 LMMS 里再加工」的进阶出口 |
| 风险 | PyInstaller exe 化未验证(后续项) | 高:工具链、上游 alpha、核心改写三重不确定 | 同 A,新增项≈一个菜单项 |

### 6.2 最终建议

**继续自研 MidiCompanion(方案 A),吸收方案 C 作为低成本增强;否决方案 B。**

下一轮(实现轮)必修与建议顺序:

1. **修 WinMM 重枚举僵死**:以「手机心跳存活集 3s 缺席(已有 `link.py:190-241`)或 `midi_in_count`/设备名变化」驱动主动 close→reopen,不依赖 MIM_CLOSE 回调(依据 §5 定位);
2. **补齐监听发声**(GS Wavetable 直通,规格已在 `design.md:314-319`),顺手解决「两端没声音」的电脑侧;
3. **UI 三修**:卷帘键盘跟随滚动 + 垂直自动跟随、工具栏按钮统一尺寸(用户对标 X Studio 截图的诉求);
4. **手机侧**:1/xx 显示控件崩溃修复 + 琴键全音名标注(全音名可参照 scr.png 现状:C3/C4/C5 仅白键根音标注 → 扩展为每键标注或按键显示);
5. **exe 化**:验证 PyInstaller 打包(新验证项,本轮未做);
6. **可选增强(方案 C)**:导出后一键「用 LMMS / X Studio 打开」(对 .mid 路径 ShellExecute 默认程序即可);监听发声若不依赖 GS,可在文档中向进阶用户推荐自行安装 LMMS 作下游 DAW——不链接、不分发其代码,保持 MIT 干净;
7. **WiFi/蓝牙(新需求,单独评估)**:协议层(link.py/CommandLink.kt)与传输层解耦已成立,方向 = 新增局域网 TCP 桥(手机↔电脑直连,复用同一 CC102-119 字节语义)或 rtpMIDI;**建议单独立项调研,不与 LMMS 评估捆绑**。

**重新触发本评估的条件**:若产品定位变更为「面向进阶用户的免费 DAW 套件」,或用户明确要求在电脑端内合成/混音,届时 LMMS(或同样 GPL 的同类)才有重议价值。

---

## 附录 A:本轮实际执行的命令与抓取清单

- `wc -l MidiCompanion/*.py` → 7 文件 3314 行(app 738 / companion 724 / roll 537 / smf 382 / engine 369 / link 290 / winmm 274)
- 实读:`engine.py`、`link.py`、`winmm.py`、`smf.py`、`app.py`(75-134、528-552)、`docs/design.md`(1-319)、`docs/protocol.md`(1-80)、`TinyMidiKeys/.../CommandLink.kt`(全文 360 行)、两仓库 LICENSE 头部
- `grep` 定位:MIM_CLOSE / is_open / poll_devices(app.py、winmm.py)
- `find` 全工作区图片文件(确认 X Studio 截图缺失;实读 scr.png、scr2.png = 手机端截图)
- `curl -sk https://raw.githubusercontent.com/LMMS/lmms/master/LICENSE.txt`(17987 字节,GPL v2 全文)
- `curl -sk https://api.github.com/repos/LMMS/lmms` → license=GPL-2.0、size=101668KB、pushed_at=2026-11-29
- `curl -sk https://api.github.com/repos/LMMS/lmms/releases?per_page=3` → v1.2.2(2020-07-04,win64 35.1MB)/ v1.3.0-alpha.1(2020-11-09,94.5MB)/ v1.3.0-alpha.2(2026-09-06,x64 123.6MB、arm64 85.5MB)
- `curl -sk …/master/CMakeLists.txt` → Qt5 min 5.15(默认)、WANT_QT6 OFF(实验,Qt6 min 6.0/6.8)、组件 Core/Gui/Widgets/Xml/Svg
- `curl -sk https://raw.githubusercontent.com/wiki/LMMS/lmms/Dependencies-Windows.md`(265 行)→ MSYS2 pacboy 17 包 / MSVC + Qt6.8.3 + vcpkg 11 依赖 + 已知坑
- `curl -sk …/master/src/gui/editors/StepRecorderWidget.cpp`(头部)、`…/src/core/midi/MidiWinMM.cpp`(grep)、`…/src/gui/editors/PianoRoll.cpp`(wc -l = 5910,grep MIDI/stepRecord)
- `which gcc cmake ninja qmake` → 全无;`which python` → Python 3.14.6
- WebSearch:LMMS 许可证/版本体积、构建文档、Export MIDI、MIDI learn 生态(引 GitHub issues #8435/#1472/#1159、官方手册 docs.lmms.io)

## 附录 B:来源链接

- LMMS 仓库:https://github.com/LMMS/lmms
- LICENSE.txt:https://github.com/LMMS/lmms/blob/master/LICENSE.txt
- Releases:https://github.com/LMMS/lmms/releases
- Windows 构建文档(官方 wiki):https://github.com/LMMS/lmms/wiki/dependencies-windows
- 官方手册(Export MIDI):https://docs.lmms.io/user-manual/navigation/menu-bar
- 社区佐证:https://github.com/LMMS/lmms/issues/8435 、https://github.com/LMMS/lmms/issues/1472 、https://github.com/LMMS/lmms/issues/1159
- 导出质量反馈【二手】:https://www.reddit.com/r/lmms/comments/m4vjun/export_midi_broken
