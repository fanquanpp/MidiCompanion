# MIDI → 数字简谱导出:调研与分阶段实施计划

> 状态:本轮只调研 + 计划,未实现。全部代码引用为行号实测;全部网络结论标注了来源与本轮是否实测。
> 日期:2026-11-30。仓库基线:MidiCompanion v1.0.0(MIT,`LICENSE:1`)。

---

## 0. 一句话结论

**不需要引重型第三方库作为核心**:我们的引擎音符模型 `notes = [(startTick, pitch, velocity, lenTicks)]`(480 PPQ)到简谱的映射规则简单且已有两份可对照的开源实现(jianpu-ly、midi2pdf),核心转换器自写 ~300 行纯标准库 `jianpu.py` 即可;`pip install jianpu-ly`(Apache-2.0,本轮实测可在本机 Python 3.14 下 import 并出 .ly)作为**可选的印刷级 PDF 后端**缝合。UI 预览按 roll.py 的 QPainter 模式自绘,避开 QtWebEngine(requirements.txt 明确排除)。

---

## 1. 我们的数据基础(导出的输入,代码实测引用)

| 事实 | 出处 |
| --- | --- |
| 音符模型 `(startTick, pitch, velocity, lenTicks)`,分辨率 480 PPQ,导出直出不需换算 | `engine.py:7-10`(docstring)、`engine.py:108`(`self.notes`) |
| 只读视图 `sorted_notes()`(按 (start, pitch) 排序,导出用)、`song_end_tick()`(全曲末尾) | `engine.py:120-129` |
| 网格档位 `GRIDS=(1,2,3,4,6,8,12,16,24,32)`(1/x 四分音符),默认 1/8;音符时长恒为格长整数倍(步进录入)或鼠标编辑任意 tick 长度 | `engine.py:20`、`engine.py:161-166`、`engine.py:272-323` |
| 和弦:90ms 窗口内多音落入同格,提交为同 startTick 等长音符组 | `engine.py:22`(CHORD_WINDOW_MS=90)、`engine.py:186-193`、`engine.py:211-224` |
| 拍号固定 4/4(`TIME_SIG=(4,4)`,仅导出 meta 用);BPM 钳 40-239 | `engine.py:23-24`、`engine.py:42-49` |
| SMF 导出管线样板:`build_song_smf(notes, bpm)` → `smf.toBytes` → 固定字面量名写盘 | `companion.py:58-77`、`companion.py:80-103`、`app.py:494-507` |
| Mimosa 钩子约束:`open(os.path.join(BASE_DIR, "内联字面量名"))` 才能过,参数派生路径会被拦(导出用 export.mid/_2/_3 兜底链) | `companion.py:8-13`、`companion.py:80-103` |
| SMF 层已有 `META_KEY_SIG=0x59` 等常量(未来 .ly/.mid 带调号可直接用) | `smf.py:41` |
| 卷帘控件模式:QPixmap 缓存背景 + 每帧 overlay;纯视图,数据全在 Engine | `roll.py:11-13`、`roll.py:18-21` |
| 依赖纪律:只装 `PySide6_Essentials`,明确不装完整 PySide6(WebEngine ~300MB 排除) | `requirements.txt:1-5` |
| 本仓库 MIT | `LICENSE:1` |

---

## 2. 现有库与项目调研(候选清单)

### 2.1 重点候选(许可证已本轮实测核实)

| 项目 | 许可证(核实方式) | 语言/形态 | 与我们的关系 |
| --- | --- | --- | --- |
| **[ssb22/jianpu-ly](https://github.com/ssb22/jianpu-ly)** | **Apache-2.0**(sdist 内 `LICENSE` 逐行读过;PyPI 元数据 "Apache 2") | Python 2/3 兼容纯脚本,pip 包 v1.891 | **首选缝合对象(PDF 后端)**。简谱文本 → LilyPond 代码 → PDF。语法完整覆盖:调号 `1=Bb`/小调 `6=F#`、八度 `'`/`,`、时值 `s/q` 前缀或 `\` 下划线、附点 `.`、延音线 `-`、休止 `0`、和弦 `,135'`、连谱线/歌词/反复。本轮已 `pip download` 到 `.tmp-research/jianpuly/` 并实测通过(见 §5 检查记录)。`jianpu_ly.process_input(text)` 可当库调,mido 生态内的 [ls111934/midi2pdf](https://github.com/ls111934/midi2pdf) 就是这么用它 |
| **[ls111934/midi2pdf](https://github.com/ls111934/midi2pdf)** | **MIT**(`raw.githubusercontent.com/ls111934/midi2pdf/master/LICENSE` 全文读过:Copyright © 2026 ls111934) | Python + mido + jianpu-ly + GNU LilyPond | **首选算法参考**。完整实现 MIDI→简谱:单音轨单声部约束、量化 `-r`(1/x 拍)、时长→token 表 `length_2_string`、音高→数字 `express_pitch`、自动选调(最小临时升降号 + 调号复杂度权重)、跨小节拆分、末小节补休止。`main.py` ~240 行,规则可直接对照借鉴(MIT 允许) |
| **[paulrosen/abcjs](https://github.com/paulrosen/abcjs)** | **MIT**(npm registry `abcjs/latest` 实测:version 6.7.3, license MIT,"Renderer for abc music notation") | JS,浏览器渲染 ABC → SVG | 备选看不上:ABC 是五线谱生态,**无原生简谱渲染**;且我们是 PySide6 桌面端,引 JS 栈要开 WebEngine,违反 requirements.txt 纪律 |
| **[flufy3d/JianpuRender](https://github.com/flufy3d/JianpuRender)** | **Apache-2.0**(npm `jianpurender/latest` 实测:1.8.1, Apache-2.0) | TypeScript + SVG,浏览器端简谱渲染库 | **数据形状与我们对得上**(输入 `{notes:[{start,length,pitch}], keySignatures, timeSignatures}`,README 实读),是"导出独立 HTML 用浏览器看简谱"的现成渲染器;但库本身要浏览器运行时,进我们 GUI 就得 WebEngine——本机纪律禁止。**列为 Phase D 可选 HTML 导出后端** |
| **[opensheetmusicdisplay](https://github.com/opensheetmusicdisplay/opensheetmusicdisplay)** | **BSD-3-Clause**(npm `latest` 实测:3.0.0, BSD-3-Clause) | JS,MusicXML → 五线谱(VexFlow) | 搜索结果称有 Jianpu display 特性(未代码核实);同样 WebEngine 冲突,仅记录 |
| **[coderline/alphaTab](https://github.com/coderline/alphaTab)** | **MPL-2.0**(`raw.githubusercontent.com/coderline/alphaTab/main/LICENSE` 全文读过) | C#/JS 跨平台记谱库 | 搜索结果称支持数字谱(未代码核实);MPL-2.0 文件级 copyleft 对我们 MIT 仓库可容忍但要留文件级声明;体量大、集成深,**不采用**,仅备案 |
| **[dapume-js(打谱么)](https://www.jsdelivr.com/package/npm/dapume-js)** | **MIT**(npm `latest` 实测:0.2.0, MIT) | JS,线性乐谱文本 → 乐谱对象 + MIDI | 方向相反(文本→MIDI),其线性记谱语法可参考做"简谱 txt 反向导入"远期功能 |

### 2.2 次要候选(许可证未独立核实,如实标注)

| 项目 | 现状 | 许可证核实情况 |
| --- | --- | --- |
| [Unk1ndledAC/MusicSheetConvert](https://github.com/Unk1ndledAC/MusicSheetConvert) | Python,staff↔简谱文本↔MIDI↔MusicXML 双向,基于 music21 + pretty_midi | 搜索结果称 MIT,未独立核实;依赖 music21(重)与 pretty_midi(PyPI 实测 MIT) |
| [lzh9102/musicxml_to_jianpu](https://github.com/lzh9102/musicxml_to_jianpu) | MusicXML→简谱,experimental | 未核实(搜索结果提示 GPL 风格版权头) |
| [huichiy/Music-Score-Converter](https://github.com/huichiy/Music-Score-Converter) | 纯前端 MusicXML/MIDI/ABC→简谱 web 应用 | 未核实 |
| [taidengyoutiao/numbered-musical-notation](https://github.com/taidengyoutiao/numbered-musical-notation) | 在线旋律编写工具 | 未核实 |
| [Akane0721/OrpheusNet](https://github.com/Akane0721/OrpheusNet) | 简谱 OCR(图片→谱),方向相反 | 未核实 |
| [musicxml.tools/jianpu](https://musicxml.tools/jianpu) | 在线 MusicXML→简谱 PDF 服务 | 闭源服务,仅可作对照样例 |
| [MuseScore 简谱插件](https://musescore.org/en/project/jianpu-numbered-notation-ms-2-46)([讨论](https://musescore.org/en/node/285249)) | MS2→4.6 可用;[MuseScore 官方正开发原生简谱](https://musescore.org/en/node/397206)(新谱表类型+数字字体) | 插件许可证未核实;桌面 MuseScore 可当"排版规则参照物",不可缝合进 PySide6 |

### 2.3 GitHub API/沙箱网络事实(本轮实测)

- `curl https://api.github.com/...` 与 `curl https://raw.githubusercontent.com/...` 在本沙箱 Bash 内**被拦**(exit 35 / http_code 000);改用 web_reader 工具或 npm/PyPI registry(curl 可达)完成核实。
- `python -m pip download jianpu-ly -i https://pypi.tuna.tsinghua.edu.cn/simple` **无此包**(tuna 未收录该名);官方 PyPI 源直接可用,下载 `jianpu_ly-1.891.tar.gz`(57,460 字节)成功。
- LilyPond 本机**未安装**(`which lilypond` 空、`C:/Program Files/LilyPond` 不存在)→ PDF 后端只能作为"检测到才启用"的可选项。

---

## 3. 简谱格式转换规则要点(每条注明出处)

以下规则全部来自本轮读过的材料:[jianpu-ly README(实读)](https://github.com/ssb22/jianpu-ly)、jianpu-ly 1.891 源码(本地 sdist,行号)、[midi2pdf main.py(实读)](https://raw.githubusercontent.com/ls111934/midi2pdf/master/main.py)、通用简谱约定。我们引擎侧的对应处置写在右列。

### 3.1 调号 → 1=X

- 规则:大调写 `1=C/1=G/1=Bb`;小调写 `6=F#` 这类(六级为主音)。jianpu-ly README:"Key signature (major): 1=Bb / Key signature (minor): 6=F#";源码按 LilyPond fifths 映射并写 `1=`/`6=` 头(`jianpu_ly/__init__.py:1361-1367`)。
- 数字↔半音:midi2pdf `express_pitch()`(main.py):`base_pitch = key_signature + 60`,即 **1 的基准音 = 该调主音落在 C4..B4 那一组**;`oct_shift, semitone = divmod(pitch - base_pitch, 12)`;自然大调半音位 `[0,2,4,5,7,9,11]` 对应数字 1-7;不在自然音位上的音,**取下方自然音数字加 `#`**(midi2pdf 只拼 `#`,不拼 `b`)。
- 自动选调(midi2pdf `midifile2txt`):遍历 12 个调,数"需要临时升降号的音符数",同数时按调号复杂度表 `[0,5,2,3,4,1,6,1,4,3,2,5]`(下标=主音 pitch class)取小者。
- **我们**:引擎侧不存调号(`engine.py` 全文无调号),SMF meta 里也没写(`companion.py:66-70` 只写 tempo+timesig)。→ 导出 UI 提供"调号下拉(C..B + 自动)",自动逻辑照抄 midi2pdf 的最小升降号算法(简单可靠);拼 `b` 还是 `#` 按"降种调用降号"优化(midi2pdf 全用 `#` 是其已知短板,jianpu-ly 支持 `b`,见其源码 842 行 accidental 白名单 `["","#","b"]`)。

### 3.2 八度高低点

- 规则:数字右上 `'` = 高八度点(印刷为数字上方圆点),右下 `,` = 低八度点(印刷为数字下方圆点);可叠 `'2 / ,2`。jianpu-ly README:"Octaves: `1,, 1, 1 1' 1''`";midi2pdf 按 `oct_shift` 生成对应串(main.py `express_pitch` 尾部)。
- **我们**:`pitch 60..71 → 无点`(以 1=C 为例),`72..83 → 1'` 区,`48..59 → 1,` 区;换调时基准随主音组平移(§3.1 base_pitch)。UI 预览里点画在数字上/下方 3px 处。

### 3.3 时值(减时线 / 增时线 / 延音线)

- 四分音符 = 裸数字(`1`);减时线:数字后每条 `\` 时值减半——`\`=八分、`\\`=十六分、`\\\`=三十二分(jianpu-ly README "Alternate way: `1\\ 1\ 1`";印刷为数字下横线);前缀写法 `s1/q1/d1/h1`(16/8/32/64 分)与 `KeepLength` 粘滞时值同样支持(README;源码时长映射表 `__init__.py:1231,1235`)。
- 增时线(延音线 `-`):二分音符 `1 -`、附点二分 `1 - -`、全音符 `1 - - -`(README;映射表 `__init__.py:1231`:`half→" -"`,`whole→" - - -"`)。jianpu-ly 默认把 `-` 实现为不可见 tie(`__init__.py:696` `dashes_as_ties=True`)。
- 附点:数字尾 `.` = 时值 ×1.5,可与减时线组合 `1\. = 0.75`、`1\\.`(README "Dotted versions";midi2pdf 时长表含 `0.75→"x\."`)。
- **我们**:引擎音符 lenTicks/480 = 四分音符数。量化映射表(midi2pdf `length_2_string` 同构):`{4:"1 - - -", 3:"1 - -", 2:"1 -", 1.5:"1.", 1:"1", 0.75:"1\.", 0.5:"1\", 0.375:"1\\.", 0.25:"1\\", 0.125:"1\\\\"}`(×480 tick)。非表内时长(GRIDS 之外的鼠标自由编辑)四舍五入到最近表项;量化精度参数默认 1/8,可选 1/16、1/32(对齐我们 GRIDS)。

### 3.4 休止符 0

- 规则:休止 = `0`,时值后缀与音符完全一致:`0`(四分休止)、`0\`(八分)、`0.`(附点)、`0 -`(二分)、`0 - - -`(全休止)。jianpu-ly 源码:`figures=="0"` 按 rest 走(`__init__.py:813`),`0` 不许出现在和弦 token 内(`__init__.py:800` "Can't have rest in chord")。
- **我们**:音符之间的空档时间(gap)换算成休止序列(贪心拆表,midi2pdf `express_event` 把 rest 直接 replace("x","0") 同构);曲尾不满一小节补 `0` 到小节线。

### 3.5 小节完整性(硬约束,本轮实测踩过)

- 规则:jianpu-ly **强制小节校验**——音符跨小节线直接抛 `JlyException: barcheck fail: note crosses barline`(本轮实测,见 §5 检查记录 2b);末小节不满也抛 `Incomplete bar at end of score (2 beats)`(本轮实测,检查记录 2c)。
- 处置(midi2pdf 同款):音符跨小节线 → 在小节线处拆成两段,第一段写完接 `~` tie(README "Ties: `1 ~ 1`";midi2pdf 用 `( )` 滑音线分组近似,我们用 `~` 更符合印刷习惯的延音弧);末小节用 `0` 补齐(高分辨率兜底,如 midi2pdf 用 1/128 拍补)。
- **我们**:`sorted_notes()` 的 startTick/lenTicks 沿 `BAR_TICKS = 480*4`(`roll.py:21`)切分;切点两侧再各自过时值映射表(对不齐的部分四舍五入)。

### 3.6 和弦与多声部

- 规则:同拍多音写成一个 token,数字并列如 `,135'`(README "Simple chords";八度点作用于整 token);休止不能与和弦混(源码 842/800);多声部用 `NextPart` 分部。
- **我们**:90ms 和弦窗口提交的音符同 startTick 且等长(`engine.py:211-224`)→ 等长组直接叠数字;**等长但音高组内混黑键时**逐音带各自 `#`/`b`;lenTicks 不一致的"伪和弦"(鼠标编辑可造出)→ v1 策略:按 (startTick, lenTicks) 精确分组,不同长组不入和弦 token,只取最高音进主旋律线,其余忽略并计数告警(如实写入导出结果消息)。
- 单声部化选项:提供"只取最高音"(melody,默认)与"和弦堆叠"两档。

### 3.7 元信息头(导出文件头三行)

- 规则:`1=Bb`(调号)、`4/4`(拍号)、`4=85`(速度:四分音符=85)(README)。附加可选 `title=`、`4/4,8`(弱起小节)。
- **我们**:BPM 来自工具栏值(`clamp_bpm`,`engine.py:42`);拍号固定 4/4(`engine.py:23`);弱起本引擎不支持(光标从 tick 0 起步)→ v1 不输出 `,8`。

### 3.8 超出 v1 范围(jianpu-ly 支持但引擎不产生)

三连音 `3[ ... ]`、倚音 `g[..]`、震音 `1///`、反复 `R{} A{}`、力度记号——引擎网格模型不产出这些;导出器留 token 透传口子(手改 txt 后仍可过 jianpu-ly 编译),不自动生成。

### 3.9 txt 输出语法选型(关键决策)

导出的纯文本简谱**直接采用 jianpu-ly 输入语法**(`1=C` / `4/4` / `4=120` 头 + 空格分隔 token)。理由:

1. 一份格式双用途:人读 + 可直接 `jianpu_ly.process_input(txt)` 进 LilyPond 出 PDF(Phase D 免费获得);
2. 语法已被 midi2pdf 在真实 MIDI 语料上验证(千本樱/Bad Apple!! 等预览图);
3. 我们不需要发明第二套 DSL 和双份解析器。

---

## 4. 分阶段实施计划

依赖关系:A → B → C,D/E 独立可选。全部阶段**零新增 pip 依赖**(jianpu-ly 仅 Phase D 且 vendored/可选)。

### Phase A — 核心转换器 `jianpu.py`(纯标准库,可 selftest)

新文件 `MidiCompanion/jianpu.py`,纪律与 `engine.py` 相同:不 import PySide6/winmm/link/smf,只吃元组。

1. 数据接口:`convert(notes, bpm, *, key="auto", resolution=8, chord_policy="melody") -> JianpuScore`
   - 入参 `notes` 就是 `engine.sorted_notes()` 的输出 `(startTick, pitch, vel, lenTicks)` 列表(`engine.py:120-122`);
   - 出参结构化(不是字符串):`JianpuScore{key, beats_per_bar=4, bpm, measures: list[Measure]}`,`Measure` 内是 `token` 列表(音:digit/acc/oct_shift/dur_tokens;休止:0;和弦:digit 组;tie 标记)——**Phase C 预览直接吃这个结构,txt 只是它的文本序列化**,避免"预览再反向解析 txt"。
2. 内部步骤(顺序固定):
   - ① 排序 + 同 pitch 重叠修剪(后音 start 钳到前音 end;`add_note`/`resize_note` 不禁止重叠,`engine.py:272-323`);
   - ② gap → 休止序列(§3.4);
   - ③ 每音/休止按 `resolution` 量化到时值表(§3.3),误差累计不外溢(量化余数并入下一 gap);
   - ④ 跨小节拆分 + `~` tie(§3.5),末小节补 `0`;
   - ⑤ pitch → (digit, accidental, oct_shift)(§3.1/§3.2);和弦按 (start,len) 精确分组(§3.6);
   - ⑥ 自动选调(§3.1;`key="auto"` 时先转换音高级数再数升降号)。
3. txt 序列化 `JianpuScore.to_text()` → jianpu-ly 语法(§3.9);文件名走固定字面量链 `jianpu.txt` / `jianpu_2.txt` / `jianpu_3.txt`,`open(os.path.join(BASE_DIR, "jianpu.txt"), "x", encoding="utf-8")` 模式逐字照抄 `companion.py:80-103` 的三连兜底(Mimosa 钩子要求,见 `companion.py:8-13`)。
4. selftest:`companion.py --selftest` 增加一段(模式照 `companion.py:603-628` 的 SMF 自测):
   - 音高表断言:1=C 时 pitch 60→`1`、61→`#1`、62→`2`、72→`1'`、48→`1,`;1=F 时 70→`4`、71→`#4`;
   - 时值表断言:480→`1`、960→`1 -`、1440→`1 - -`、1920→`1 - - -`、720→`1.`、240→`1\`;
   - 跨小节拆分断言:start=0 len=2400(tick)拆成 `1 - - -` + `1 -` + tie;
   - 末小节补休止断言;和弦分组断言;自动选调断言(C 大调五声旋律 → 1=C)。

### Phase B — 导出 UI(app.py)

1. 工具栏加「导出简谱」按钮(与「导出 MID」`app.py:352-354` 并排,尺寸本轮顺带统一——用户已报按钮大小不一);
2. 选项对话框(QDialog):调号下拉(C..B + 自动)、量化精度(1/8、1/16、1/32)、单声部/和弦堆叠单选、显示前预览计数(音符数、休止数、被和弦策略忽略的音数);
3. 确定后 `jianpu.convert(engine.sorted_notes(), self.bpm, ...)` → `to_text()` → 字面量名写盘 → statusBar + QMessageBox 提示路径(完整仿 `_export_mid`,`app.py:494-507`);
4. 导出后附一行「用 jianpu-ly 转 PDF:需安装 LilyPond(未检测到)」如实提示(本轮实测本机无 LilyPond)。

### Phase C — 应用内简谱预览 `jianpuview.py`(QPainter 自绘)

1. 模式照抄 `roll.py`:QPixmap 缓存"静态层"(小节线、调号头、谱行底)+ overlay 画"动态层"(token、延音线、时值线、高低点、播放光标),纯视图、数据全来自 `JianpuScore`(`roll.py:11-13` 纪律);
2. 渲染元素:数字(Microsoft YaHei UI,本机默认中文字体,design.md:119 实测可用)+ 数字下时值横线(QPainter drawLine,每条 2px)+ 附点(数字右下 2px 圆)+ 八度点(上/下 3px 圆)+ `-` 增时线 + 小节线 + `~` tie 弧(QPainterPath quadTo);
3. 横向按 tick 比例布局(与 roll 的像素/tick 对齐逻辑一致,`roll.py:23`),滚动条 + 播放光标垂直居中跟随(顺手把用户报的"卷帘键盘不跟随滚动"同一套 viewport 机制复用);
4. 播放联动:复用试听 tick 回调,当前 token 高亮(同试听引擎的 tick 调度)。

### Phase D(可选)— 印刷级 PDF 后端(vendored jianpu-ly)

1. 缝合方式照 design.md §9 的登记格式:把 jianpu-ly 1.891 sdist 内 `jianpu_ly/`(Apache-2.0)vendor 到 `MidiCompanion/third_party/jianpu_ly/`,保留 LICENSE 与版权头、加 NOTICE 说明有本地修改(若有);Apache-2.0 与本仓库 MIT 兼容;
2. `jianpu.py` 加 `JianpuScore.to_ly()`(其实 = to_text() 后 `jianpu_ly.process_input()`;本轮实测该函数在 Python 3.14 下 import/运行正常,输出 13k+ 字符 LilyPond 代码,见 §5 检查记录 2a/2d);
3. 写盘 `jianpu.ly`(字面量名链同上);检测 `lilypond` 在 PATH → subprocess 编译 PDF;未安装则只落 .ly 并提示(本机实测未装,`which lilypond` 空);
4. 已知集成注意(本轮实测):`process_input` 强校验小节(§3.5),所以**必须**由我们的转换器保证小节完整,不能把用户手改的任意 txt 直接喂——喂前先跑一遍小节校验,失败则退回纯 txt 模式并报行号;
5. 可选 HTML 导出(更远):`JianpuScore` → JianpuRender JSON(其输入形状 {notes[{start,length,pitch}], keySignatures, timeSignatures} 与我们几乎同构,README 实读)+ 内联 bundle 的独立 HTML,用户浏览器打开;不进 GUI、不引 WebEngine。

### Phase E — exe 打包约束

- Phase A-C 全部纯 Python + PySide6,PyInstaller 冻结无新增原生依赖;
- jianpu-ly vendored 的是纯 .py,冻结无碍;LilyPond 永不捆绑(安装体积百 MB 级),只在用户机器检测到时启用;
- 固定字面量名导出在只读安装目录下会失败 → 打包版 `BASE_DIR` 需指向可写目录(exe 旁或 %APPDATA%),这一条在 exe 化专项里统一处理,本轮只登记。

### 里程碑与验收口径

| 阶段 | 交付 | 验收(全部可自动化) |
| --- | --- | --- |
| A | `jianpu.py` + selftest 段 | `python companion.py --selftest` 全绿;C 大调样例曲导出 txt 人眼可读、token 数 = 音符数+休止数 |
| B | 工具栏导出 + 对话框 | GUI 手测:默认 1=C、改调后 txt 头行变化;重名兜底链生效 |
| C | 预览控件 | GUI 手测:与 txt 一致;播放光标跟随;缩放不糊 |
| D | .ly/PDF | 有 LilyPond 的机器出 PDF;无 LilyPond 出 .ly + 明确提示 |

---

## 5. 本轮实测检查记录(命令与输出)

1. **本地数据结构核对**:`grep -n "export\|toBytes\|..." companion.py`、读 `engine.py`/`smf.py`/`app.py:494-507`/`roll.py:11-23`/`requirements.txt`/`LICENSE`(结论已入 §1 表格)。
2. **jianpu-ly 下载与冒烟**(全部实际执行):
   - `python -m pip download jianpu-ly --no-deps -q -i https://pypi.tuna.tsinghua.edu.cn/simple -d .` → `ERROR: No matching distribution found for jianpu-ly`(tuna 无此包);
   - 改官方源:`python -m pip download jianpu-ly --no-deps -q -d .` → `jianpu_ly-1.891.tar.gz`(57,460 字节);解包后 `LICENSE` = Apache License Version 2.0;
   - **2a** `python -I` + `sys.path.insert` 后 `import jianpu_ly` 成功(Python 3.14);
   - **2b** 喂一小节 4.5 拍的数据 → `jianpu_ly.JlyException: barcheck fail: note crosses barline at "1" ... (24 skipped from 48 to 72, bypassing 64)`——证实 §3.5 跨小节必须拆分;
   - **2c** 喂 2 拍就结束的曲子 → `JlyException: Incomplete bar at end of score 1 (2 beats)`——证实 §3.5 末小节必须补 `0`;
   - **2d** 合法数据(1=Bb + 4/4 + 4=120 + `0` 休止 + `5 -` 延音 + `#4\` 升号八分)→ `process_input` 返回 **str** 13,855 字符,内含 `RhythmicStaff`(简谱谱表)与 `bes`(Bb)、`r4`(休止)的 LilyPond 代码——证实"我们的 txt 直接可进 jianpu-ly"的缝合路径可用;
   - 附:`process_input('1=C\n4/4\n1 2 3 4\n')` → `str, 13084`。
3. **许可证核实(网络)**:
   - npm registry(curl 实测):`abcjs@6.7.3 license=MIT`;`opensheetmusicdisplay@3.0.0 license=BSD-3-Clause`;`jianpurender@1.8.1 license=Apache-2.0`;`dapume-js@0.2.0 license=MIT`;
   - PyPI JSON API(curl 实测):`jianpu-ly 1.891 license="Apache 2"`;`pretty_midi 0.2.11.post0 license=MIT`;`music21 10.5.2`(license 字段为空,未核实,见 §6);
   - web_reader 实读 raw 文件:`ls111934/midi2pdf/master/LICENSE` = MIT(Copyright © 2026 ls111934);`coderline/alphaTab/main/LICENSE` = MPL-2.0;
   - Bash 直连 `api.github.com`/`raw.githubusercontent.com` 被沙箱拦截(exit 35)——改走上述通道,不影响结论。
4. **LilyPond 存在性**:`which lilypond` + `ls "C:/Program Files/LilyPond"` → 均无(exit 2)。PDF 后端在本机为"装了才启用"。

## 6. 风险与未验证项(如实)

- **未逐行核实**:OSMD 的 Jianpu display、alphaTab 的数字谱支持(均为搜索结果,未读代码);MuseScore 插件、MusicSheetConvert、musicxml_to_jianpu、huichiy、taidengyoutiao、OrpheusNet 的许可证(2.2 已标注);music21 的确切许可证(本轮 PyPI 字段为空)。
- **未实测**:LilyPond 编译端到端(本机未装);JianpuRender 的 JSON 输入细节只到 README 层;jianpu-ly 的歌词 `H:`、Unicode 输出模式未测。
- **已知设计债(登记不阻塞)**:引擎"伪和弦"(同拍不同长)在 melody 策略下会丢音(有计数告警);midi2pdf 式"只拼 #"在我们实现中升级为按调性选拼 `#`/`b`(§3.1);固定字面量名导出与 exe 化的 BASE_DIR 问题(Phase E);手机端(TinyMidiKeys)本轮不涉及简谱——导出是电脑端功能。
- **沙箱网络**:GitHub API/raw 域名在本轮 Bash 沙箱不可达;若后续要在 Bash 内直接拉 GitHub 内容,需换通道(web_reader 或先 pip/npm 载入)。

## 7. 参考链接

- jianpu-ly:https://github.com/ssb22/jianpu-ly (Apache-2.0;PyPI: https://pypi.org/project/jianpu-ly )
- midi2pdf:https://github.com/ls111934/midi2pdf (MIT)
- abcjs:https://github.com/paulrosen/abcjs (MIT)
- JianpuRender:https://github.com/flufy3d/JianpuRender (Apache-2.0)
- OpenSheetMusicDisplay:https://github.com/opensheetmusicdisplay/opensheetmusicdisplay (BSD-3-Clause)
- alphaTab:https://github.com/coderline/alphaTab (MPL-2.0)
- 打谱么 dapume-js:https://www.jsdelivr.com/package/npm/dapume-js (MIT)
- MusicSheetConvert:https://github.com/Unk1ndledAC/MusicSheetConvert(许可未核实)
- musicxml_to_jianpu:https://github.com/lzh9102/musicxml_to_jianpu(许可未核实)
- GitHub jianpu 话题页:https://github.com/topics/jianpu
- MuseScore 简谱插件:https://musescore.org/en/project/jianpu-numbered-notation-ms-2-46 、https://musescore.org/en/node/285249 、原生简谱公告 https://musescore.org/en/node/397206
- Music-Score-Converter:https://github.com/huichiy/Music-Score-Converter(许可未核实)
- OrpheusNet(简谱 OCR):https://github.com/Akane0721/OrpheusNet
- 在线转换器:https://musicxml.tools/jianpu
