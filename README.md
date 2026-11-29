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
python companion.py --smoke    # 离屏装配冒烟(不打开 MIDI 设备,内部验证用)
```

依赖:Python 3.14 + PySide6_Essentials(见 docs/design.md §7;日志写
`companion_log.txt`;安装走阿里云镜像,见 requirements.txt 头注)。

模块结构(engine/link/smf 纯标准库,--selftest 只 import 这三个):
`companion.py`(入口/导出/工程)+ `engine.py`(步进录入引擎)+ `link.py`
(协议编解码/心跳握手)+ `smf.py`(SMF 编解码,缝合 montyroll 0.5.0,MIT)
+ `winmm.py`(WinMM ctypes 底座)+ `roll.py`(卷帘控件)+ `app.py`(主窗口装配)。

## 快捷键与操作(X Studio 对齐,dev 12.5;偏离行业惯例处务必留意)

- **空格 = 休止/空推进**(有意偏离 X Studio「空格=播放」;本工具休止是高频操作),
  **试听 = Enter**;
- **1-6 = 切网格**(索引 0/1/3/5/7/9 = 1/4、1/8、1/16、1/32、1/64、1/128 音符;
  与 X Studio 直分档语义一致,**~ = 吸附开关**,Alt 拖动 = 临时不吸附);
- **Ctrl+Z = 撤销,Ctrl+Y / Ctrl+Shift+Z = 重做,Ctrl+N/O/S = 新建/打开/保存**;
- **Backspace / Delete = 删除选中**(Backspace 不再兼任撤销——对齐 X Studio);
- **Shift+↑/↓ 或 Ctrl+↑/↓ = 选中音符/编辑行升八度降八度**;
- F1 / F2 = 选择工具 / 画笔工具;
- 左键空白 = 定位光标,右键音符 = 删除,滚轮 = 横移,Shift+滚轮 = 纵移,
  Ctrl+滚轮 = 指针锚点缩放;右侧/底部滚动条与键盘列全部随视口联动。

网格标签为**音符时值命名**(design 12.5):下拉显示 1/4 音符、1/8 音符、1/3 三连…
手机端显示对应短式(1/4、1/8、1/3…);默认档 = **1/8 音符**(索引 1)。

## WiFi/局域网连接(v1.1,MCX-UDP)

无 USB 时,同一 WiFi/热点/局域网下手机可经 UDP 自动发现并连接本程序
(端口 **UDP 50052**,协议见 docs/protocol.md §9;USB 在线时恒走 USB)。
状态栏右侧显示本机候选 IP 全列表、对端地址与丢包估计。

**防火墙放行(需管理员;exe 首次监听会弹 Windows 防火墙提示,点「允许」即可;
若点了拒绝,UDP 会静默全断,用下面的命令补放行)**:

```text
netsh advfirewall firewall add rule name="MidiCompanion UDP" dir=in action=allow protocol=UDP localport=50052 profile=any
```

状态栏出现「⚠60s 无包:检查防火墙/同网」提示时,先查上面这条规则,再确认手机
与电脑处于同一网段(热点/AP 客户端隔离场景广播与直连均不可达,只能换网)。

## 打包(R8,exe 分发)

```bat
build_exe.bat   :: 一键构建;产物 dist\companion\companion.exe(onedir,约 103 MB)
```

- PyInstaller `--onedir --windowed --icon assets\companion.ico`;图标由手机 app
  PNG 生成(`assets\make_ico.py`,Pillow 仅开发依赖,不进 requirements.txt);
- **onedir 形态**:exe 与 `_internal\` 必须一起移动;产物可整目录搬走,
  日志/工程/导出跟随 exe 所在目录(v1.1 冻结感知,design 12.7-1);
- 未签名产物可能被 **SmartScreen/杀软**拦截(未验证风险,如实标注):
  首次运行选「仍要运行」或为 exe 添加排除项;
- `companion.exe --selftest` 退出码 0 = 自测通过(与源码同套断言)。

## 导出与工程的落盘位置(本机安全钩子约束)

本机 Mimosa 安全钩子拦截 `open()` 参数派生路径(实测「w/wb 截断写」与
pathlib 变量拼接均被拦),因此:

- **导出 .mid** 固定落在 `MidiCompanion/export.mid`(重名递增 `export_2/3.mid`),
  成功弹窗展示实际路径;拖入 X Studio/Vocaloid 前可自行改名/移动;
- **工程** 固定为 `MidiCompanion/companion_project.json`(工具栏 新建/打开/保存);
- 日志固定 `MidiCompanion/companion_log.txt`;自测产物 `selftest.mid` /
  `selftest_project.json` 均已 gitignore。

## 与其他程序的共存(重要)

本程序运行期间**永久持握 midiIn 并持续读取**(唯一读者;宿主停读会卡死
Android USB-MIDI 管道——X Studio 实测)。在无多客户端红利的老 Windows 栈上,
其他程序 `midiInOpen` 同一设备会失败——需先退出 MidiCompanion 再用其他 DAW
直收手机。本工作流不要求 DAW 持设备(导 .mid 文件导入),通常无此需要。

## 协议与设计文档

- [docs/protocol.md](docs/protocol.md):TinyMidiKeys ↔ MidiCompanion 控制协议规范
  (spec_version 1.1;手机↔电脑命令通道 ch16,CC102-119 私有号段,版本握手 + feature
  掩码能力协商,§9 MCX-UDP 传输层)
- [docs/design.md](docs/design.md):TinyMidiKeys + MidiCompanion 架构设计(v2 迭代规格 §12)
- [docs/research/](docs/research/):数字简谱导出调研(jianpu-export.md)、
  LMMS 二次开发评估(lmms-evaluation.md)、蓝牙 BLE-MIDI 结论见 design §12.6

协议文档在 TinyMidiKeys 仓库 `docs/` 各存一份,**同步维护,协议变更须两仓同时
修订**(变更铁律见 protocol.md 头部)。

## 独立版本说明

本仓库与 TinyMidiKeys(安卓端)是**两个独立 git 仓库、独立版本号**:不做
monorepo,不做版本绑死,两端靠协议版本握手各自演进。当前代码版本 **v1.1.0**
(`companion.py` APP_VERSION;协议 v1.1 = v1.0 + UDP 传输层 + CC107 bit4,
纯 MINOR 增量,与旧手机端互通不破坏)。
