<div align="center">

# pcbsmith

**用一段描述生成电路板：自动布局、自动布线、DRC 通过、可以直接在嘉立创下单。**

面向 AI Agent 的开源 Text-to-PCB 引擎。Claude Code、Codex、Cursor 或任何 MCP 客户端写一份简短的
YAML 规格，pcbsmith 负责布局、布线、KiCad DRC 和全部生产文件。

[![CI](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml/badge.svg)](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/github/v/release/wellkilo/pcbsmith?label=PyPI&color=3ddc97)](https://pypi.org/project/pcbsmith/)
[![License: MIT](https://img.shields.io/badge/license-MIT-3ddc97.svg)](https://github.com/wellkilo/pcbsmith/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3ddc97.svg)](https://github.com/wellkilo/pcbsmith/blob/main/pyproject.toml)
[![官网](https://img.shields.io/badge/官网-wellkilo.github.io%2Fpcbsmith-3ddc97.svg)](https://wellkilo.github.io/pcbsmith/)

**[官网](https://wellkilo.github.io/pcbsmith/)** · **[在浏览器里试用](https://wellkilo.github.io/pcbsmith/playground/)** · [English](https://github.com/wellkilo/pcbsmith/blob/main/README.md) · [中文](https://github.com/wellkilo/pcbsmith/blob/main/README.zh-CN.md)

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/demo.gif" width="800" alt="pcbsmith 演示：YAML 规格变成自动布局、布线、DRC 通过的 ESP32-C3 电路板">

*一次真实运行：ESP32-C3 气象站（USB-C、LDO、BME280、按键、LED）的 45 行规格，大约一分钟变成自动布局、
自动布线、DRC 和 ERC 都通过的电路板，附带 Gerber、BOM 和坐标文件。*

</div>

## 为什么做这个

大模型已经能想清楚电路该怎么连，但要把想法变成能下单的板子，仍然要在 EDA 软件里耗上几个小时。
现有的 AI + KiCad 工具要么只做到原理图，要么一步一步去点 KiCad 的界面。pcbsmith 是一条
**无界面、结果可复现的流水线**，输入格式小到 Agent 能稳定写对：

```
spec.yaml → 校验 → 自动布局 → 自动布线 → 原理图 + ERC → GND 铺铜 + DRC → Gerber / BOM / CPL / PDF / 3D
   ▲                                                                                    │
   └──────────────────── report.json（错误 + 可以直接照做的修改建议）◄────────────────────┘
```

* **为审查而生**：每块板子都带一份量身生成的审查清单（电源树、上下拉电阻、去耦距离、载流能力、接口保护、I2C 地址、
  固件烧录方式、极性、封装、贴片角度）、一个判断是否需要工程师介入的范围检查、上电调试步骤、`pcbsmith signoff` 签核和
  下单前的 `pcbsmith preflight`，还有测试点、顶针治具规格，以及按元件 3D 模型生成的**可打印外壳**，见[从初稿到量产](#从初稿到量产)。
* **为 Agent 设计**：每条错误都写明该怎么改；设计检查会指出 ERC 发现不了的问题（USB-C CC 电阻、去耦电容、
  I2C 上拉、晶振负载电容、没有任何来源的电源网络）；所有命令支持 `--json`；MCP 服务器的构建工具会把渲染图直接返回给模型看。
* **真实元件**：精选库里的每个料号都在立创商城和嘉立创接口上核对过（含基础库/扩展库标记），
  可以直接用 **KiCad 全部约 2.3 万个符号和封装**，按引脚名连线（`U1.TXD`、`U2.VDDIO`），
  还能**按料号使用任意立创元件**：写 `U1: {lcsc: C2040}` 就会自动导入封装、引脚名和 3D 模型。
* **双层、四层或六层，双面贴装，方板圆板都行**：`layers: 4|6` 增加完整地平面（嘉立创标准叠层），
  `side: bottom` 把元件放到背面，`shape: round` 做圆形板、`outline: [[x, y], ...]` 做任意多边形板，也可以直接用**矢量图**做板框（`outline: badge.svg` 或 SVG 路径数据），`cutouts:` 在板内开孔，`rules: {hdi: true}` 允许激光微孔和埋孔，USB 数据线自动作为**并行耦合、
  等长的差分对**布线（按叠层算出 90 Ω 的线宽/线距，两根线贴在一起走）；`length_groups:` 还能把一组并行总线（RGB 屏、SDRAM）用蛇形线做等长，等长结果都由 KiCad 自己的 DRC（skew 规则）复查；BGA 会**自动扇出**（每个内圈焊球一个狗骨头过孔，按球距和板厂能力选过孔尺寸）。
* **键盘也能做**：`matrix: {rows: 4, cols: 12, ...}` 一行就能把 Cherry MX 轴按 19.05 mm 网格排好，
  每个键配一个二极管并连好行列线；再加上旋转编码器和可直接刷 QMK 的 ATmega32U4，
  [小键盘示例](https://github.com/wellkilo/pcbsmith/blob/main/examples/macropad-32u4.yaml)只有 74 行 YAML。
* **浏览器里直接试**：[在线试用页面](https://wellkilo.github.io/pcbsmith/playground/)直接运行 pcbsmith 本身
  （Python 编译成 WebAssembly）：用一句话描述电路，AI 帮你写规格——**任何服务商的 Key 都能用**（Anthropic、OpenAI、
  Gemini、DeepSeek、OpenRouter、通义千问、Kimi、豆包、Groq、Mistral……或者本地的 Ollama / LM Studio），**也可以完全不用 Key**
  （把提示词复制给任何聊天机器人，再把回复贴回来）；或者直接粘贴规格。就能看到所有元件摆好，**还能直接在网页里布线**
  （页面内的网格布线器，属于预览；命令行版用 Freerouting 布线并跑 KiCad DRC），最后下载 KiCad 板文件。Key 只会发给你选的
  服务商：没有服务器，默认只留在页面内存里（勾选“记住”才存进浏览器），页面里只运行本站的脚本（Python 在拿不到 Key 的
  Worker 里运行），内容安全策略也不允许连接其他地址。
* **默认可生产**：嘉立创工艺规则——也可以用 `board: {fab: oshpark}` 换成 **PCBWay、OSH Park 或 AISLER**（布线器、KiCad DRC、
  阻焊颜色、表面处理、BOM/坐标文件格式和下单步骤都按那家的规则走）；接口自动朝向板边、遵守天线禁布区、自动修正过小的钻孔、
  排针每个引脚都印上网络名、输出 BOM 和贴片坐标文件，嘉立创的订单号印在你指定的位置（`board: {order_number: true}`），
  下单前还能实时查嘉立创库存、按当天价格估算元件费。
* **标准产出**：一个普通的 KiCad 10 工程：原理图（附 ERC 结果和 PDF）、与之关联的 PCB（DRC 会检查原理图和
  PCB 是否一致）、Gerber，可以打开继续改，完全属于你。反过来也行：`pcbsmith import board.kicad_sch`
  把你自己画的原理图转成规格，自动布局布线。

## 示例展示

下面每块板都由 [`examples/`](https://github.com/wellkilo/pcbsmith/blob/main/examples) 里的规格通过 `pcbsmith build` 直接生成，没有任何手工修改。
在[官网](https://wellkilo.github.io/pcbsmith/#examples)上可以对照规格查看每块板，还能**拖动旋转 3D 模型**。

| | |
|---|---|
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/macropad-32u4-iso.png" width="400"><br>**QMK 机械键盘小键盘**：9 个 Cherry MX 轴（每键一个二极管）、EC11 旋钮、ATmega32U4 + USB-C | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ortho-4x12-iso.png" width="400"><br>**48 键直列键盘**：117 个元件，234×105 mm，整个按键矩阵只是 6 行 `matrix:` |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32s3-4layer-iso.png" width="400"><br>**ESP32-S3 四层板**：完整地平面，90 Ω 耦合等长 USB 差分对，58×38 mm | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32s3-4layer-bottom.png" width="400"><br>**它的背面**：模组去耦电容、EN 上拉和 CC 电阻都贴在底面 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ch340c-usb-uart-iso.png" width="400"><br>**CH340C USB-C 转串口**：32×21 mm，13 个元件，排针印有引脚名 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/heart-badge-iso.png" width="400"><br>**爱心徽章**：板框直接用 SVG 路径数据画出，12 颗 LED，背面 CR2032 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/rp2040-minimal-iso.png" width="400"><br>**RP2040 最小系统板**：QFN-56 + QSPI Flash + 晶振，33 个元件 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ws2812-ring-iso.png" width="400"><br>**圆形 LED 灯环**：`shape: round` 加 `cutouts:` 中心开孔，12 颗 WS2812B |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/max2-cpld-iso.png" width="400"><br>**MAX II CPLD**：四层板上的 BGA-100 自动扇出，8 位总线做了等长 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/max2-cpld-bottom.png" width="400"><br>**它的背面**：BGA 下面的狗骨头过孔，去耦电容排在周围 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-schematic.png" width="400"><br>**自动生成的原理图**（ESP32-C3 气象站），ERC 通过 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-top.png" width="400"><br>**顶视图**：GND 铺铜避开天线下方，USB-C 贴边 |

## 快速开始

**什么都不用装**：打开[在线试用页面](https://wellkilo.github.io/pcbsmith/playground/)，选一个示例（或者用一句话描述，让 Claude 写规格），
点“开始摆放”，再点“自动布线”：

<a href="https://wellkilo.github.io/pcbsmith/playground/"><img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/playground-routed.png" width="800" alt="pcbsmith 在线试用：ESP32-C3 示例在浏览器里完成摆放和布线"></a>

**在自己的电脑上：**

```bash
pip install pcbsmith          # Python ≥ 3.10
pcbsmith setup                # 下载 Freerouting；没装 KiCad 时通过 Docker 获取 KiCad 元件库
pcbsmith init --example usb-c-led      # 把示例规格复制到当前目录（只写 `--example` 会列出全部 18 个）
pcbsmith build usb-c-led.yaml
```

环境要求：**KiCad 9/10** 或 **Docker**（pcbsmith 会使用官方 `kicad/kicad` 镜像，其他都不用装）。
Freerouting 会自动下载，不需要 Java。

也可以放进 CI（硬件即代码），每次 push 都生成一块经过 DRC 检查的新板子：

```yaml
# .github/workflows/pcb.yml
on: push
jobs:
  board:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: wellkilo/pcbsmith@v0.7.0        # KiCad 10 + Freerouting + pcbsmith 0.7.0（Docker 镜像）
        with: {spec: hardware/board.yaml}     # 也可以加 args: "--layers 4" 等参数；输出自动保存为 artifact
```

只装了 Docker 也可以直接用打包好的镜像（内含 KiCad 10、Freerouting、OpenSCAD 和 pcbsmith）：

```bash
docker run --rm -v "$PWD:/work" --user "$(id -u):$(id -g)" ghcr.io/wellkilo/pcbsmith build my-board.yaml
```

<details><summary><b>在嘉立创下单，一步一步来</b></summary>

1. `pcbsmith stock board.yaml -q 5`：确认每个元件都有库存（同时会估算元件费；缺货的元件会给出同值同封装、有库存的替代料）。
2. 在嘉立创下单页上传 `build/<name>/<name>-gerbers.zip`，尺寸和层数会自动识别；阻焊颜色选你在
   `board.color` 里写的（默认绿色，最便宜）。
3. 需要贴片时打开 *SMT 贴片*，上传 `<name>-bom.csv` 和 `<name>-cpl.csv`。标了 `dnp: true` 的元件
   （排针、键盘轴等）故意不在里面，需要自己焊。
4. 付款前看一眼贴片预览：元件角度已经按嘉立创的库做了校正，但下单前检查一遍是好习惯（构建报告也会提醒）。

</details>

## 从初稿到量产

pcbsmith 的输出是通过了 DRC 和 ERC 的**初稿**：大部分重复的画图和连线已经完成，但还不是经过审查的设计。
每次构建都会帮负责签核的人把关：

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/review.png" width="800" alt="pcbsmith 为每块板子生成的量产审查清单：范围检查、极性图和量身定制的检查项">

* **这块板子适合用 pcbsmith 吗？** pcbsmith 面向低风险、标准化的板子：测试治具、转接板、传感器板、MCU 最小系统
  载体板（ESP32、RP2040、STM32、CH32）、灯板、键盘。每次构建都会检查（报告里的 `scope`），遇到需要工程师亲自
  画版图的情况会明确指出：市电或 60 V 以上的电压（30–60 V 要注意电气间隙）、2 A 以上的开关电源和其他功率级、
  高速接口（DDR、PCIe、MIPI、HDMI、USB 3、以太网）、精密模拟前端、自己画射频电路。
* **为这块板子量身生成的审查清单**：`build/<name>/<name>-review.html`（以及 `.md`）列出要在 KiCad 里逐项检查的
  内容，并附上 pcbsmith 找到和测出来的数据：电源树（电源 → 稳压器 → 电源轨，以及每条轨上的负载和电容）、每个
  上拉/下拉电阻及阻值、复位/使能/启动电路、每个电源引脚到最近去耦电容的距离、每个 LED 的电流、每个 LDO 的发热、
  晶振负载电容、接口处的 ESD 和防反接保护、I2C 地址、固件怎么烧进去（USB、串口、SWD、JTAG、ISP）、
  电源走线和过孔的载流能力、晶振和
  天线区域、所有有极性的元件、安装孔和接插件位置、不是来自 pcbsmith 已验证元件库的芯片引脚分配、从立创导入的
  封装，以及要在嘉立创 SMT 预览里核对角度的元件。逐项勾选后：

  ```bash
  pcbsmith signoff build/my-board --by "张工"         # 全部勾选且板子没变 → my-board-signoff.json
  pcbsmith signoff build/my-board --verify           # 比如在 CI 里、下单前检查
  pcbsmith preflight build/my-board -q 5             # 下单前最后一查：已签核且没改动、DRC/ERC、生产文件、
                                                     # 元件有货且封装一致、版本已锁定
  ```

  `pcbsmith check board.yaml --review` 只根据布局，一秒内就能列出需要注意的项目。

  签核只对应一块确定的板子：KiCad 板子和原理图的指纹。规格没变时重新构建，签核依然有效；挪了一个元件、
  一根走线或改了一个阻值，清单就会重新开始——`pcbsmith diff build/rev-a build/rev-b` 会准确列出改了什么
  （元件、阻值、位置、逐个网络的连接变化、尺寸、布线），第二轮审查可以从这里开始。
* **在 KiCad 里改过了？** 审查之后常常要在 KiCad 里动几处——挪一下元件、加宽一根走线。从规格重新构建会从头
  布局布线、把这些修改冲掉，所以改用：

  ```bash
  pcbsmith fab build/my-board     # 直接从改过的板子做 DRC/ERC、Gerber、BOM/CPL、STEP 和审查清单
  ```

  不会重新布局布线，也不会改动板子文件。新的清单第一项就是"在 KiCad 里改了什么"（挪动的元件、改过的值、
  新加的元件、重新走的线），连"改了阻值却忘了换立创编号、贴片还是会贴旧值"这种常见失误也会指出来。
* **锁定版本、可复现构建**：把审查时用的版本锁住——写在规格里（`pcbsmith: "0.7"`，换了版本会拒绝构建）、
  用 pip 锁定（`pcbsmith==0.7.0`），或者按镜像 digest 锁定整套工具链——这样工具升级永远不会把签核过的板子
  重新布一遍线。把规格放进 Git，让 CI 来构建：

  ```yaml
  - uses: wellkilo/pcbsmith@v0.7.0          # 0.7.0 的镜像；`version: sha256:…` 可以逐比特锁定
    with: {spec: hardware/board.yaml, require-signoff: true}
  ```

  所有输出（Gerber、BOM、CPL、STEP、渲染图、审查清单）都会保存为 workflow artifact，`report.json` 记录了
  工具链：pcbsmith 版本、KiCad 镜像 digest、Freerouting 的哈希和规格的哈希。
* **电流要够铜，电压要够间距**：`currents: {VM: 2.4, MOTA1: 1.2}` 会按 IPC-2221（温升 10 °C）加宽这些走线
  （1 A → 0.35 mm，3 A → 1.4 mm），只走外层，只在细间距焊盘处收窄；换层的地方会自动并排多打几个过孔（一个 0.3 mm
  过孔约 0.9 A），审查清单再逐条检查走线宽度和过孔。30 V 以上的网络——名字里带电压（`VIN_48V`）或写 `voltages: {HV: 48}`——铜皮周围会保持
  IPC-2221B 的电气间隙（150 V 以内 0.6 mm），由 KiCad DRC 检查。
* **给测试治具留测试点**：`test_points: {nets: [3V3, VBUS, GND, SDA], side: bottom}` 会在每个网络上放一个裸铜测试
  焊盘（不需要贴片，丝印写网络名），并生成 `<name>-testpoints.csv`——给顶针 / 针床测试治具用的坐标；审查清单会检查
  顶针所需的 2.54 mm 间距，上电调试步骤也会在测试点上测量。接着 `pcbsmith jig build/my-board` 会直接写出测试治具本身的
  规格——同样的板框、每个测试点下面一根顶针、对准板子安装孔的定位孔、通向测试设备的排针——可以继续扩展再构建。
* **小批量试产（EVT）**：先打 5 片、贴 2 片，再按 `<name>-bringup.md` 上电调试：先目检，上电前量各电源轨对地
  电阻，用限流电源第一次上电，量各路电压和测量点，怎么烧录程序。`<name>-polarity.svg` 标出了每个 1 脚、
  阴极和正极，`<name>.step` 可以直接交给做外壳的同事。
* **能直接打印的外壳**：`pcbsmith case build/my-board --stl` 按每个元件的 KiCad 3D 模型量出尺寸，生成参数化的
  OpenSCAD 外壳——板边接插件在侧壁上开口（盖子上的凸块把开口上方封住）、安装孔处做螺丝柱（没有安装孔就在板子
  下方空白处做支撑柱）、盖子卡进侧壁顶部的止口，按键和 LED 上方开孔、排针上方开槽，还有把板子压住的压柱。壁厚、
  间隙和开孔都是文件开头的变量；`--stl` 用 OpenSCAD（本机或它的 Docker 镜像）导出底壳和盖子。

  <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/case.png" width="480" alt="pcbsmith case 为 ESP32-C3 气象站板生成的外壳：底壳为 USB-C 开口，盖子在按键和 LED 上方开孔">

## 在 AI Agent 里使用

**Claude Code 插件**：技能和 MCP 服务器一步装好（服务器通过 [uv](https://docs.astral.sh/uv/) 运行：`uvx pcbsmith mcp`）：

```text
/plugin install pcbsmith --marketplace wellkilo/pcbsmith
```

Claude Code 低于 2.1.275 时：先 `/plugin marketplace add wellkilo/pcbsmith`，再 `/plugin install pcbsmith@pcbsmith`。
然后直接说："帮我设计一块 USB-C 供电的 ESP32-C3 板子，带 BME280 传感器和两个按键"。

**只装 Claude Code Skill**：复制技能目录（它调用 `pcbsmith` 命令行）：

```bash
mkdir -p ~/.claude/skills && cp -r skills/pcbsmith ~/.claude/skills/
```

**MCP 服务器**（Claude Code、Claude Desktop、Cursor、Codex 等）：

```bash
claude mcp add pcbsmith -- pcbsmith mcp
```

共提供 16 个工具：`pcbsmith_spec_reference`、`pcbsmith_example`、`pcbsmith_modules`（浏览可复用子电路模块）、`pcbsmith_import_schematic`、`pcbsmith_search_parts`、`pcbsmith_part_info`、`pcbsmith_lcsc_lookup`、`pcbsmith_import_part`、`pcbsmith_check`、`pcbsmith_build`（返回报告 + 渲染图，支持 `layers`/`fab`/`case`）、`pcbsmith_stock`、`pcbsmith_fab`、`pcbsmith_jig`、`pcbsmith_diff`、`pcbsmith_case`、`pcbsmith_preflight`。

**任何能执行命令的 Agent**：命令行本身就是接口，`pcbsmith schema`、`pcbsmith check spec.yaml --json`、
`pcbsmith build spec.yaml --json`。

**给 Agent 看的文档**：[`llms-full.txt`](https://wellkilo.github.io/pcbsmith/llms-full.txt) 一个文件里包含规格格式、
所有精选元件及其引脚名，以及一个完整示例。

## 规格示例

```yaml
name: usb-c-led
board: {mounting_holes: m3}            # 尺寸可省略：自动确定，布不通会自动放大重试

parts:
  J1: {part: usb-c-16p, edge: left}    # 精选元件，自动朝向板边
  R1: {part: resistor, value: 5.1k, near: J1}
  R2: {part: resistor, value: 5.1k, near: J1}
  U1: {part: ams1117-3.3}
  C1: {part: capacitor, value: 10uF, near: U1.VIN}
  C2: {part: capacitor, value: 22uF, near: U1.VOUT}
  R3: {part: resistor, value: 1k}
  D1: {part: led, color: green}
  U2: {symbol: "Sensor:BME280", lcsc: C92489}   # 也可以直接用 KiCad 符号

nets:
  VBUS: [J1.VBUS, U1.VIN, C1.1]
  GND:  [J1.GND, J1.SHIELD, R1.2, R2.2, U1.GND, C1.2, C2.2, D1.K, U2.GND]
  CC1:  [J1.CC1, R1.1]
  CC2:  [J1.CC2, R2.1]
  3V3:  [U1.VOUT, C2.1, R3.1, U2.VDD, U2.VDDIO]
  LED:  [R3.2, D1.A]
```

完整格式见 `pcbsmith schema`。`pcbsmith init` 生成的规格第一行是
`# yaml-language-server: $schema=https://wellkilo.github.io/pcbsmith/schema.json`，在 VS Code（装 Red Hat YAML 扩展）、
JetBrains 或 Neovim 里编辑时会自动补全键名、实时标出写错的地方。

四层板、背面元件和差分对只需要多写几个键（完整示例见
[`examples/esp32s3-4layer.yaml`](https://github.com/wellkilo/pcbsmith/blob/main/examples/esp32s3-4layer.yaml)）：

```yaml
board: {layers: 4}                    # In1 整层地平面，In2 走线 + 3V3 铺铜（JLC04161H-7628 叠层）
parts:
  C3: {part: capacitor, value: 22uF, near: U1.3V3, side: bottom}   # 放在背面、模组正下方
diff_pairs:
  USB: {nets: [USB_DP, USB_DN], impedance: 90, max_skew: 0.15}    # 按 90 Ω 算线宽线距，自动等长
```

键盘、板子形状和颜色也只是几行（见
[`examples/ortho-4x12.yaml`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ortho-4x12.yaml)、
[`examples/ws2812-ring.yaml`](https://github.com/wellkilo/pcbsmith/blob/main/examples/ws2812-ring.yaml)）：

```yaml
board: {size: [234, 105], color: black, text: ORTHO 4x12 rev1}   # 或 shape: round、outline: [[x, y], ...] / badge.svg、cutouts: [...]
matrix:                               # 48 个 Cherry MX 轴 + 48 个二极管 + 行列网络
  rows: 4
  cols: 12
  at: [12.2, 36]                      # 左上角第一个键的中心，间距 19.05 mm
  row_pins: [U1.PF4, U1.PF5, U1.PF6, U1.PF7]
  col_pins: [U1.PB0, U1.PB1, U1.PB2, U1.PB3, U1.PB4, U1.PB5, U1.PB6, U1.PB7, U1.PD0, U1.PD1, U1.PD2, U1.PD3]
```

## 常用命令

| 命令 | 作用 |
|---|---|
| `pcbsmith build SPEC` | 完整流程，输出 KiCad 原理图和 PCB、原理图 PDF、Gerber 压缩包、BOM、CPL、STEP、渲染图、审查清单和上电调试步骤、`report.json`/`report.md`（加 `--layers 4` 直接改成四层板试试，调试时加 `--effort fast`，加 `--case` 同时生成外壳） |
| `pcbsmith fab BUILD_DIR` | 在 KiCad 里改过板子之后：直接从当前的板子做 DRC/ERC、Gerber、BOM、CPL、STEP、渲染图和审查清单，不重新布局布线，并列出在 KiCad 里改了什么 |
| `pcbsmith case BUILD_DIR` | 按元件的 KiCad 3D 模型生成可 3D 打印的外壳（OpenSCAD；`--stl` 导出底壳和盖子）：板边接插件开口、螺丝柱、按键和 LED 开孔的盖子 |
| `pcbsmith jig BUILD_DIR` | 给带 `test_points:` 的板子生成顶针测试治具的规格（测试点下的顶针、定位孔、接测试设备的排针） |
| `pcbsmith preflight BUILD_DIR` | 下单前最后一查（通过 / 注意 / 不通过）：已签核且没改动、DRC/ERC、生产文件齐全、元件有货且封装和 PCB 封装一致（实时）、版本已锁定、是否双面贴片 |
| `pcbsmith diff OLD NEW` | 比较两个版本（构建目录或 `.kicad_pcb`）：增删改的元件、移动、逐个网络的连接变化、尺寸、布线、DRC 和审查数量 |
| `pcbsmith signoff BUILD_DIR --by NAME` | 签核审查过的板子：清单全部勾选且板子没有变化 → `<name>-signoff.json`（`--verify` 用来检查，比如在 CI 里） |
| `pcbsmith check SPEC` | 1 秒内完成校验和试布局，不需要 KiCad（加 `--svg preview.svg` 画出摆放结果） |
| `pcbsmith parts list / show / search` | 精选元件、引脚名、设计注意事项、KiCad 符号搜索（`parts show 库:名称` 可查看任意 KiCad 符号的引脚） |
| `pcbsmith modules list / show` | 浏览内置可复用子电路模块（`usb-c-3v3-esd`、`ldo-3v3`、`i2c-pullups`、`status-led`、`reset-rc`、`lipo-charger`、`swd-header` 等，也支持引用本地 `.yaml` 模块文件） |
| `pcbsmith parts lcsc C2040` | 实时查询立创/嘉立创：型号、封装、基础/扩展库、库存 |
| `pcbsmith parts import C2040` | 按料号导入任意立创元件（封装、引脚名、3D 模型），之后写 `{lcsc: C2040}` 即可使用 |
| `pcbsmith import board.kicad_sch` | 把你在 KiCad 里画好的原理图转成规格（元件、封装、立创编号、网络，去耦电容自动加 `near:`），再交给 pcbsmith 布局布线 |
| `pcbsmith stock SPEC -q 10` | 下单前实时检查整份 BOM 的嘉立创库存和基础/扩展库，按当天价格估算 10 块板的元件费和扩展库换料费；缺货元件给出有库存的替代料，扩展库阻容给出基础库的等效料，并核对每个料号的封装和 PCB 封装是否一致 |
| `pcbsmith init` / `schema` / `doctor` / `setup` / `mcp` | 生成模板（`init --example 名称` 复制一个示例）、格式说明、环境检查、安装依赖、MCP 服务器 |

## 当前限制

最多六层。差分对按段并行耦合布线，某一段放不下（空间不够，或两端极性相反需要交叉）时退回到逐根布线 + 等长补偿；
阻抗是解析公式的估算值。USB 2.0、CAN、RS-485 和中低速 LVDS 没问题，DDR、PCIe、射频匹配网络不行（需要保证阻抗请在嘉立创下单时选阻抗管控）。
板框支持矩形、圆形和多边形，板内可开圆形、矩形或多边形孔（暂不支持金属化槽孔），BGA 能自动扇出到板厂最小标准过孔能放进焊球间隙的球距（1.0 mm；嘉立创四层及以上 0.8 mm），更细的 BGA 需要盘中孔，pcbsmith 暂不支持。自动布线是很好的起点，但不是成品：pcbsmith 不做安规（爬电距离、隔离）、功率级、信号完整性、精密模拟和射频版图——范围检查会指出这类板子，而且每块板子下单前都应该经过审查和签核（见[从初稿到量产](#从初稿到量产)）。

## 路线图

### 接下来计划

- [ ] **真实打样实物展示**：为核心示例板（如 `esp32c3-weather`、`macropad-32u4`）补充嘉立创实拍打样贴片与上电点亮记录
- [ ] **拼板支持**：为小板和多板原型自动生成 V-Cut / 邮票孔拼板
- [ ] **槽孔与更多结构约束**：支持金属化/非金属化槽孔、限高禁布区与 DXF 外框导入
- [ ] **更多元器件渠道与精选模板**：扩展 DigiKey / Mouser 料号对照，补充 RP2350、STM32G0/C0、ESP32-C6、USB-PD 受电等参考电路

<details><summary><b>0.1–0.7+ 已完成（26 项）</b></summary>

- [x] 可复用子电路模块（`modules:`）：内置 12 个精选子电路（`usb-c-3v3-esd`、`lipo-charger`、`i2c-pullups`、`reset-rc` 等）并支持本地/嵌套 `.yaml` 模块，自动分配位号与隔离内部网络（`pcbsmith modules`、`pcbsmith_modules`）

- [x] 由规格生成 KiCad 原理图（ERC + PDF + 与 PCB 一致性检查）
- [x] 更好看的原理图布局（功能分块、电源符号）
- [x] 按料号导入任意立创元件（封装 + 引脚名 + 3D 模型）
- [x] 四层板（完整地平面，JLC04161H-7628 叠层）和背面贴装
- [x] 差分对：按阻抗算线宽线距、等长补偿、KiCad skew 检查
- [x] 更多精选元件和参考电路（RP2040、STM32、CH32V、充电、电机驱动）
- [x] 差分对并行耦合布线（不仅等长，而且两根线贴在一起走）
- [x] 六层板、盲埋孔（HDI）
- [x] 网页版：粘贴规格，直接在浏览器里摆板
- [x] 「一句话描述」：在网页里由 Claude 写规格，并根据 pcbsmith 的报错自动修改
- [x] 官网上每个示例板都能拖动旋转 3D 模型
- [x] 键盘：轴按 19.05 mm 网格放置、旋转编码器、QMK 小键盘示例
- [x] 按嘉立创当天价格估算元件费（`pcbsmith stock`）
- [x] 任意板形：圆形、多边形、直接用 SVG 矢量图，板内开孔
- [x] 设计检查：ERC 发现不了的问题（CC 电阻、去耦、上拉、没人供电的电源网络……）
- [x] 网页版也能布线：页面内运行的网格布线器（作为 Freerouting 之外的预览）
- [x] 支持更多工厂：嘉立创之外还有 PCBWay、OSH Park、AISLER（`board.fab`）
- [x] BGA 扇出，以及并行总线（SDRAM、RGB 屏）的等长组
- [x] 量产审查：每块板子的审查清单、范围检查、`pcbsmith signoff` 签核、上电调试步骤、STEP、锁定版本的构建
- [x] 审查后在 KiCad 里改过的板子：直接从它生成生产文件、检查和审查清单（`pcbsmith fab`）
- [x] 在规格里写网络电流（`currents: {VMOT: 3}`）自动加宽铜皮，以及高压网络的电气间隙（IPC-2221B）
- [x] 测试点和顶针测试治具（`test_points:`、`pcbsmith jig`）
- [x] 审查清单检查接口保护、LED 电流、LDO 发热、晶振负载电容、I2C 地址和固件烧录方式
- [x] 比较两个版本改了什么（`pcbsmith diff`），缺货元件给出有库存的替代料
- [x] 按元件 3D 模型生成可打印的外壳（`pcbsmith case`）

</details>

## 开源协议

MIT。pcbsmith 以独立程序的方式调用 KiCad（GPL）和 Freerouting（GPL），生成的电路板完全归你所有。
