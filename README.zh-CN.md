<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/logo-light.svg">
  <img alt="pcbsmith" src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/logo-dark.svg" width="320">
</picture>

### 用一段描述生成电路板：自动布局、自动布线、DRC 通过、直接下单打样。

*面向 AI Agent 的开源 Text-to-PCB 引擎 —— Claude Code、Codex、Cursor 或任何 MCP 客户端只需写几行 YAML，pcbsmith 负责布局、布线、KiCad 10 原理图与 ERC/DRC、全套生产文件，甚至自动生成可 3D 打印的外壳。*

[![CI](https://img.shields.io/github/actions/workflow/status/wellkilo/pcbsmith/ci.yml?branch=main&label=CI&labelColor=0e1a16&color=3ddc97)](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/github/v/release/wellkilo/pcbsmith?label=PyPI&labelColor=0e1a16&color=3ddc97)](https://pypi.org/project/pcbsmith/)
[![License: MIT](https://img.shields.io/badge/license-MIT-3ddc97?labelColor=0e1a16)](https://github.com/wellkilo/pcbsmith/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3ddc97?labelColor=0e1a16)](https://github.com/wellkilo/pcbsmith/blob/main/pyproject.toml)
[![KiCad 9 | 10](https://img.shields.io/badge/KiCad-9%20%7C%2010-f2b366?labelColor=0e1a16)](https://www.kicad.org/)
[![MCP Ready](https://img.shields.io/badge/MCP-17%20tools-f2b366?labelColor=0e1a16)](#在-ai-agent-里使用)

**[浏览器在线试用](https://wellkilo.github.io/pcbsmith/playground/)** · **[3D 示例展厅](https://wellkilo.github.io/pcbsmith/#examples)** · **[Agent 文档 (`llms-full.txt`)](https://wellkilo.github.io/pcbsmith/llms-full.txt)** · **[English README](https://github.com/wellkilo/pcbsmith/blob/main/README.md)**

<br>

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/demo.gif" width="820" alt="pcbsmith 演示：45 行 YAML 规格变成自动布局、布线、DRC 通过的 ESP32-C3 电路板">

*45 行 YAML（ESP32-C3 + USB-C + ESD + LDO + BME280 + 按键 + LED）→ 大约 1 分钟生成 DRC/ERC 0 错误的完整 KiCad 10 工程、嘉立创 Gerber/BOM/CPL、STEP 模型和 3D 渲染图。*

</div>

---

## 10 秒看懂怎么用

运行 `python -m pip install pcbsmith==0.7.2` 安装正式版，或从 [v0.7.2 发布页](https://github.com/wellkilo/pcbsmith/releases/tag/v0.7.2) 下载嘉立创打样文件。新版气象站与两款 USB-C 指示灯的布线、DRC、ERC 均已通过，尚待实板验证。详见[嘉立创打样说明](docs/jlcpcb-prototypes.md)。

用极简声明式 YAML 描述电路（直接复用内置子电路 `modules:`，或按引脚名连接任意 KiCad/立创器件）：

```yaml
name: usb-c-led
board: {mounting_holes: m3}                   # 尺寸可省略，布不通自动放大重试

modules:
  pwr:
    use: usb-c-3v3
    edge: left
    params: {ldo_rot: 270, c2_rot: 0}
    nets: {3V3: 3V3, GND: GND}
  led: {use: status-led, params: {color: green}, nets: {IN: 3V3, GND: GND}}
```

运行 `pcbsmith build usb-c-led.yaml`，一条无头、确定性的完整流水线：

```text
spec.yaml → 校验 → 自动布局 → Freerouting 布线 → 原理图 + ERC → 铺铜 + DRC → Gerber / BOM / CPL / STEP / 3D 外壳
   ▲                                                                                                │
   └───────────────────────── report.json（可直接照改的报错）+ 3D 渲染图（MCP）◄─────────────────────────┘
```

### 核心亮点

| | |
|---|---|
| **为 AI Agent 打造的反馈闭环** | 每条报错都写明具体改法；命令全面支持 `--json`；17 个 MCP 工具，构建后直接把 3D 渲染图返回给模型做视觉自检。 |
| **真实元件，告别封装幻觉** | 内置精选校验库、**全部约 2.3 万个 KiCad 符号与封装**（按引脚名 `U1.TXD` 连线）、**按立创料号导入任意元件**（`{lcsc: C2040}`），以及 12 个即插即用的 `modules:` 子电路。 |
| **2 / 4 / 6 层、异形板与键盘** | 完整地平面、双面贴装、90 Ω 耦合等长 USB 差分对、并行总线等长、BGA 自动扇出、HDI 微孔、圆形/多边形/SVG 板框，以及 6 行 `matrix:` 生成 QMK 机械键盘。 |
| **原生支持 4 家板厂** | **嘉立创（JLCPCB）**、**PCBWay**、**OSH Park**、**AISLER**（`board: {fab: oshpark}`），自动对齐工艺规则、阻焊/表面处理与 BOM/CPL 格式，并支持嘉立创实时查库存、估价与封装核对。 |
| **从初稿到量产的工程护栏** | 每块板自带审查清单（`review.html`）、越界范围检查、`signoff` 指纹签核、`preflight` 下单终检、`diff` 版本对比、`pcbsmith fab`（保留 KiCad 手改！）、V-Cut/邮票孔拼板（`pcbsmith panel`）、顶针测试治具（`pcbsmith jig`）与 **3D 打印外壳**（`pcbsmith case`）。 |
| **标准 KiCad 10 产出** | 生成普通 `.kicad_sch` + `.kicad_pcb`（原理图/PCB 一致性校验），可随时在 KiCad 中打开微调；也支持 `pcbsmith import board.kicad_sch` 反向导入已有原理图自动布局布线。 |

---

## 快速开始

### 方式一：浏览器直接试用（零安装）

打开 **[在线 Playground](https://wellkilo.github.io/pcbsmith/playground/)**（基于 WebAssembly 在浏览器里直接运行 pcbsmith）。选一个示例或用一句话描述电路——自带任意大模型 Key（Anthropic、OpenAI、Gemini、DeepSeek、通义千问、Kimi、Ollama 等）或完全不用 Key 复制提示词，点击**开始摆放**和**自动布线**即可实时预览并导出 KiCad 文件。

<a href="https://wellkilo.github.io/pcbsmith/playground/"><img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/playground-routed.png" width="820" alt="pcbsmith 在线试用：ESP32-C3 示例在浏览器里完成摆放和布线"></a>

### 方式二：命令行（`pip` 或 Docker）

```bash
pip install pcbsmith                   # Python ≥ 3.10（需本地 KiCad 9/10 或 Docker）
pcbsmith setup                         # 自动下载 Freerouting；未装 KiCad 时通过 Docker 提取元件库
pcbsmith init --example usb-c-led      # 复制示例规格（单独写 `--example` 列出全部 19 个）
pcbsmith build usb-c-led.yaml
```

或者**只装 Docker** 一条命令跑通（内置 KiCad 10、Freerouting、OpenSCAD 和 pcbsmith）：

```bash
docker run --rm -v "$PWD:/work" --user "$(id -u):$(id -g)" ghcr.io/wellkilo/pcbsmith build my-board.yaml
```

### 方式三：GitHub Actions（硬件即代码）

```yaml
# .github/workflows/pcb.yml
on: push
jobs:
  board:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: wellkilo/pcbsmith@v0.7.2        # 锁定版本镜像；`version: sha256:...` 可逐比特锁定
        with: {spec: hardware/board.yaml}     # 可选：require-signoff: true, args: "--layers 4"
```

---

## 在 AI Agent 里使用

**Claude Code 插件**（技能 + MCP 服务器一步装好，通过 `uvx pcbsmith mcp` 运行）：

```text
/plugin install pcbsmith --marketplace wellkilo/pcbsmith
```

*(Claude Code 低于 2.1.275 时先 `/plugin marketplace add wellkilo/pcbsmith`，再 `/plugin install pcbsmith@pcbsmith`。)*

装好后直接说：
> *“帮我设计一块 USB-C 供电的 ESP32-C3 板子，带 BME280 传感器、USB ESD 保护和两个按键。”*

**MCP 服务器**（Claude Code、Claude Desktop、Cursor、Codex 等）：

```bash
claude mcp add pcbsmith -- pcbsmith mcp
```

**仅安装 Skill**：`mkdir -p ~/.claude/skills && cp -r skills/pcbsmith ~/.claude/skills/`

**单文件 Agent 文档**：[`llms-full.txt`](https://wellkilo.github.io/pcbsmith/llms-full.txt)（包含完整语法、精选元件引脚和示例）。

<details><summary><b>查看全部 17 个 MCP 工具</b></summary>

`pcbsmith_spec_reference`、`pcbsmith_example`、`pcbsmith_modules`（浏览可复用子电路模块）、`pcbsmith_import_schematic`、`pcbsmith_search_parts`、`pcbsmith_part_info`、`pcbsmith_lcsc_lookup`、`pcbsmith_import_part`、`pcbsmith_check`、`pcbsmith_build`（返回报告 + 3D 渲染图，支持 `layers`/`fab`/`case`）、`pcbsmith_stock`（嘉立创实时库存、估价、替代料与封装核对）、`pcbsmith_fab`（在 KiCad 手改后重出生产文件与清单）、`pcbsmith_panel`（V-Cut 或邮票孔拼板，含工艺边、定位孔、Mark 点与拼板 Gerber/BOM/CPL）、`pcbsmith_jig`（生成顶针测试治具规格）、`pcbsmith_diff`（版本对比）、`pcbsmith_case`（生成 3D 打印外壳）、`pcbsmith_preflight`（下单前终检）。

</details>

---

## 应用案例 · 设备箱温湿度与气压探头

[构建记录与首板验收](docs/bme280-probe.md) · [YAML 规格](examples/bme280-probe.yaml) · [Linux 采集脚本](scripts/read_probe.py)

这块 24 × 18 mm 的小板把传感器移离主控热源。案例包含接线和测试点、ERC 警告的核对依据，以及采集首批数据的步骤。软件检查已完成，实物待打样。

## 示例展示

下面每块板子均由 [`examples/`](https://github.com/wellkilo/pcbsmith/blob/main/examples) 里的规格直接通过 `pcbsmith build` 生成，**零手工修改**。下方 18 个示例在 CI 中持续验证，可在 **[官网 3D 展厅](https://wellkilo.github.io/pcbsmith/#examples)** 对照规格自由旋转查看。

| | |
|---|---|
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/macropad-32u4-iso.png" width="400"><br>**QMK 机械小键盘** — 9 个 Cherry MX 轴 + 二极管、EC11 旋钮、ATmega32U4 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ortho-4x12-iso.png" width="400"><br>**48 键直列键盘** — 117 个元件，234×105 mm，6 行 `matrix:` |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32s3-4layer-iso.png" width="400"><br>**ESP32-S3 四层板** — 完整地平面，90 Ω 耦合等长 USB 差分对，58×38 mm | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32s3-4layer-bottom.png" width="400"><br>**它的背面** — 模组去耦电容、EN 上拉和 CC 电阻贴在背面 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/max2-cpld-iso.png" width="400"><br>**MAX II CPLD（BGA-100）** — 自动狗骨头扇出 + 8 位总线等长 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/heart-badge-iso.png" width="400"><br>**SVG 爱心徽章** — SVG 路径板框，12 颗 LED，背面 CR2032 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/rp2040-minimal-iso.png" width="400"><br>**RP2040 最小系统板** — QFN-56 + QSPI Flash + 晶振，33 个元件 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ws2812-ring-iso.png" width="400"><br>**圆形 LED 灯环** — `shape: round` + 中心开孔，12 颗 WS2812B |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-schematic.png" width="400"><br>**早期版本的原理图** — 功能分块、电源符号、ERC 0 错误 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/case.png" width="400"><br>**可打印 3D 外壳（`pcbsmith case`）** — 接插件开口、螺丝柱与按键/LED 孔 |

---

## 从初稿到量产

pcbsmith 的输出是通过了 DRC/ERC 的**高完成度初稿**，而不是跳过人工审查的黑盒。每次构建都会附带完整的工程审查与打样护栏：

<img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/review.png" width="820" alt="pcbsmith 量产审查清单：范围检查、极性图与定制化检查项">

1. **定制化审查清单与范围守卫**（`<name>-review.html` + `<name>-bringup.md`）：自动识别超出自动布线范围的设计（市电 / >60 V、>2 A 开关电源、DDR/PCIe/MIPI/以太网、精密模拟、射频芯片），并逐项测量电源树、去耦电容距离、LED 电流、LDO 发热、晶振负载电容、I²C 地址冲突、ESD/防反接保护、烧录口可达性与极性图。
2. **指纹签核、下单终检与版本对比**：
   ```bash
   pcbsmith signoff build/my-board --by "张工"     # 绑定板图指纹的签核文件
   pcbsmith preflight build/my-board -q 5         # 下单前最后一查：签核、DRC/ERC、实时库存与封装核对
   pcbsmith diff build/rev-a build/rev-b          # 精准列出两版之间的元件、位置、网络与检查差异
   ```
3. **保留你在 KiCad 里的手工微调**（`pcbsmith fab build/my-board`）：审图后在 KiCad 里挪了元件或加宽了走线？直接基于修改后的板子重跑 DRC/ERC 并输出全套 Gerber/BOM/CPL/STEP 和新清单，**不会重新布局布线冲掉你的修改**。
4. **电流/高压规则、测试治具与 3D 外壳**：
   * `currents: {VM: 2.4}` 按 IPC-2221 加宽铜皮并自动并排打多过孔；`voltages: {HV: 48}` 通过 KiCad DRC 强制 IPC-2221B 电气间隙。
   * `test_points: {nets: [3V3, VBUS, GND, SDA], side: bottom}` 放置裸铜测试焊盘，`pcbsmith jig` 一键生成匹配的顶针测试治具规格。
   * `pcbsmith case build/my-board --stl` 按元件真实 KiCad 3D 模型生成参数化 OpenSCAD 底壳与上盖。
   * 在规格里写 `pcbsmith: "0.7"` 锁定版本，避免未来升级工具改变已签核板子的布线。

<details><summary><b>在嘉立创 / PCBWay / OSH Park / AISLER 下单步骤</b></summary>

1. 运行 `pcbsmith stock board.yaml -q 5`：核对实时库存、元件费用、扩展库换料费、缺货替代料以及立创封装与 PCB 封装一致性。
2. 在嘉立创下单页上传 `build/<name>/<name>-gerbers.zip`（加 `board: {order_number: true}` 可指定订单号丝印位置）。
3. 如需贴片，上传 `<name>-bom.csv` 和 `<name>-cpl.csv`，在贴片预览里复核元件角度；建议先打 5 片、贴 2 片，按 `<name>-bringup.md` 上电调试。
4. 如需在其他板厂下单，设置 `board: {fab: pcbway | oshpark | aisler}` 或传 `--fab oshpark`，规则、阻焊/表面处理与 BOM/CPL 格式自动切换。

</details>

---

## 规格语法与常用命令

<details><summary><b>更多 YAML 语法示例（直接写元件、四层板、差分对、键盘）</b></summary>

`pcbsmith init` 生成的文件首行带 `$schema` 注释，在 VS Code / JetBrains / Neovim 里编辑可自动补全和实时标错。

```yaml
# 直接使用精选元件、KiCad 符号或任意立创编号
parts:
  J1: {part: usb-c-16p, edge: left}
  U1: {part: ams1117-3.3}
  U2: {symbol: "Sensor:BME280", lcsc: C92489}
  U3: {lcsc: C2040}                                # 自动导入立创封装、引脚名和 3D 模型

# 四层板 + 背面贴装 + 90 Ω 耦合等长 USB 差分对
board: {layers: 4}
parts:
  C3: {part: capacitor, value: 22uF, near: U1.3V3, side: bottom}
diff_pairs:
  USB: {nets: [USB_DP, USB_DN], impedance: 90, max_skew: 0.15}

# 48 键机械键盘矩阵
board: {size: [234, 105], color: black, text: ORTHO 4x12 rev1}
matrix:
  rows: 4
  cols: 12
  at: [12.2, 36]
  row_pins: [U1.PF4, U1.PF5, U1.PF6, U1.PF7]
  col_pins: [U1.PB0, U1.PB1, U1.PB2, U1.PB3, U1.PB4, U1.PB5, U1.PB6, U1.PB7, U1.PD0, U1.PD1, U1.PD2, U1.PD3]
```

</details>

<details><summary><b>常用 CLI 命令一览（共 18 个命令）</b></summary>

| 命令 | 作用 |
|---|---|
| `pcbsmith build SPEC` | 完整构建 → KiCad 原理图/PCB、PDF、Gerber、BOM、CPL、STEP、渲染图、审查清单与调试计划（支持 `--layers`、`--fab`、`--effort fast`、`--case`） |
| `pcbsmith fab BUILD_DIR` | 在 KiCad 里手工改过板子后，直接重跑 DRC/ERC 并导出全套生产文件与审查清单 |
| `pcbsmith panel BUILD_DIR` | 将已构建板子拼成 V-Cut 或邮票孔生产拼板（`--rows`、`--cols`、`--rails 5`），带定位孔、Mark 点、KiCad DRC 及拼板 Gerber/BOM/CPL |
| `pcbsmith case BUILD_DIR` | 按元件真实 KiCad 3D 模型生成可打印 OpenSCAD 外壳（`--stl` 导出底壳和上盖） |
| `pcbsmith jig BUILD_DIR` | 为带 `test_points:` 的板子生成顶针测试治具规格 |
| `pcbsmith preflight BUILD_DIR` | 下单前终检（签核、DRC/ERC、实时库存、封装核对、版本锁定） |
| `pcbsmith diff OLD NEW` | 比较两版板子的元件、位置、网络连接、尺寸、布线与检查变化 |
| `pcbsmith signoff BUILD_DIR --by NAME` | 绑定板图指纹的签核（`--verify` 可用于 CI 卡点） |
| `pcbsmith check SPEC` | 1 秒内无 KiCad 校验与试布局（支持 `--review`、`--svg`、`--watch`） |
| `pcbsmith import board.kicad_sch` | 把已有 KiCad 原理图转为规格，交由 pcbsmith 自动布局布线 |
| `pcbsmith modules list / show` | 浏览内置 12 个可复用子电路模块（或查看本地 `.yaml` 模块） |
| `pcbsmith parts list / show / search` | 浏览精选元件库与全部 2.3 万个 KiCad 符号 |
| `pcbsmith parts lcsc / import C2040` | 实时查询或按编号导入任意立创元件 |
| `pcbsmith stock SPEC -q 10` | 实时检查整份 BOM 的嘉立创库存、价格、替代料与封装一致性 |
| `pcbsmith footprints QUERY` | 搜索 KiCad 封装 |
| `pcbsmith init` / `schema` / `doctor` / `setup` / `mcp` | 生成模板、查看格式/JSON Schema、环境诊断、依赖安装、启动 MCP 服务器 |

</details>

### 当前限制

最多 6 层板。阻抗为解析公式估算（USB 2.0、CAN、RS-485、中低速 LVDS 适用；DDR、PCIe、射频匹配网络不适用）。BGA 自动扇出支持到板厂最小标准过孔球距（1.0 mm；嘉立创四层及以上 0.8 mm，暂不支持盘中孔）。板框支持矩形、圆形、多边形与 SVG 路径开孔（暂不支持金属化槽孔）。自动布线是极佳的 80% 初稿起点，但**不能替代**安规/高压隔离、大功率开关电源、精密模拟或独立射频版图的专业人工设计。

---

## 路线图

### 接下来计划

- [ ] **真实打样实物展示**：为核心示例板（`esp32c3-weather`、`macropad-32u4`）补充嘉立创实拍打样贴片与上电点亮记录
- [ ] **槽孔与更多结构约束**：支持金属化/非金属化槽孔、限高禁布区与 DXF 外框导入
- [ ] **更多元器件渠道与精选模板**：扩展 DigiKey / Mouser 料号对照，补充 RP2350、STM32G0/C0、ESP32-C6、USB-PD 受电等参考电路

<details><summary><b>0.1–0.7+ 已完成（27 项）</b></summary>

- [x] 生产拼板（`pcbsmith panel`、`pcbsmith_panel`）：支持 V-Cut 与邮票孔（Mouse-bites）拼板，自带 5 mm 工艺边、2 mm 定位孔、3 个不对称 Mark 点、子板网络隔离与拼板 Gerber / BOM / CPL 导出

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

---

## 参与贡献与社区

* **用 pcbsmith 打样出了真实板子？** [欢迎分享实物照片与调试记录](https://github.com/wellkilo/pcbsmith/issues/new?template=showcase.yml)，我们会展示在社区实拍区！
* **欢迎 PR**：尤其欢迎补充已验证立创料号的精选元件（`src/pcbsmith/data/parts.yaml`）、可复用子电路模块（`src/pcbsmith/data/modules.yaml`）与示例板，详见 [CONTRIBUTING.md](https://github.com/wellkilo/pcbsmith/blob/main/CONTRIBUTING.md)。
* **开源协议**：MIT。pcbsmith 以独立程序调用 KiCad（GPL）和 Freerouting（GPL），生成的电路板完全归你所有。
