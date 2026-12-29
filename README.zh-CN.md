<div align="center">

# pcbsmith

**用一段描述生成电路板：自动布局、自动布线、DRC 通过、可以直接在嘉立创下单。**

面向 AI Agent 的开源 Text-to-PCB 引擎。Claude Code、Codex、Cursor 或任何 MCP 客户端写一份简短的
YAML 规格，pcbsmith 负责布局、布线、KiCad DRC 和全部生产文件。

[![CI](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml/badge.svg)](https://github.com/wellkilo/pcbsmith/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/pcbsmith.svg?color=3ddc97)](https://pypi.org/project/pcbsmith/)
[![License: MIT](https://img.shields.io/badge/license-MIT-3ddc97.svg)](https://github.com/wellkilo/pcbsmith/blob/main/LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3ddc97.svg)](https://github.com/wellkilo/pcbsmith/blob/main/pyproject.toml)
[![官网](https://img.shields.io/badge/官网-wellkilo.github.io%2Fpcbsmith-3ddc97.svg)](https://wellkilo.github.io/pcbsmith/)

**[官网](https://wellkilo.github.io/pcbsmith/)** · [English](https://github.com/wellkilo/pcbsmith/blob/main/README.md) · [中文](https://github.com/wellkilo/pcbsmith/blob/main/README.zh-CN.md)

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

* **为 Agent 设计**：每条错误都写明该怎么改；所有命令支持 `--json`；MCP 服务器的构建工具会把渲染图直接返回给模型看。
* **真实元件**：精选库里的每个料号都在立创商城和嘉立创接口上核对过（含基础库/扩展库标记），
  可以直接用 **KiCad 全部约 2.3 万个符号和封装**，按引脚名连线（`U1.TXD`、`U2.VDDIO`），
  还能**按料号使用任意立创元件**：写 `U1: {lcsc: C2040}` 就会自动导入封装、引脚名和 3D 模型。
* **默认可生产**：嘉立创双层板工艺规则、接口自动朝向板边、遵守天线禁布区、自动修正过小的钻孔、
  输出嘉立创格式的 BOM 和贴片坐标文件。
* **标准产出**：一个普通的 KiCad 10 工程：原理图（附 ERC 结果和 PDF）、与之关联的 PCB（DRC 会检查原理图和
  PCB 是否一致）、Gerber，可以打开继续改，完全属于你。

## 示例展示

下面每块板都由 [`examples/`](https://github.com/wellkilo/pcbsmith/blob/main/examples) 里的规格通过 `pcbsmith build` 直接生成，没有任何手工修改。

| | |
|---|---|
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ch340c-usb-uart-iso.png" width="400"><br>**CH340C USB-C 转串口**：29×21 mm，13 个元件 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/ne555-blinker-iso.png" width="400"><br>**NE555 LED 闪烁灯**：22×16 mm，9 个元件 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/rp2040-minimal-iso.png" width="400"><br>**RP2040 最小系统板**：QFN-56 + QSPI Flash + 晶振，33 个元件 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/usb-c-led-iso.png" width="400"><br>**USB-C 3.3 V 电源板**：40×26 mm，带安装孔 |
| <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-schematic.png" width="400"><br>**自动生成的原理图**（ESP32-C3 气象站），ERC 通过 | <img src="https://raw.githubusercontent.com/wellkilo/pcbsmith/main/docs/images/esp32c3-weather-top.png" width="400"><br>**顶视图**：GND 铺铜、天线禁布区、USB-C 贴边 |

## 快速开始

```bash
pip install pcbsmith          # Python ≥ 3.10
pcbsmith setup                # 下载 Freerouting；没装 KiCad 时通过 Docker 获取 KiCad 元件库
pcbsmith build examples/usb-c-led.yaml
```

环境要求：**KiCad 9/10** 或 **Docker**（pcbsmith 会使用官方 `kicad/kicad` 镜像，其他都不用装）。
Freerouting 会自动下载，不需要 Java。

只装了 Docker 也可以直接用打包好的镜像（内含 KiCad 10、Freerouting 和 pcbsmith）：

```bash
docker run --rm -v "$PWD:/work" --user "$(id -u):$(id -g)" ghcr.io/wellkilo/pcbsmith build my-board.yaml
```

把生成的 `*-gerbers.zip` 上传到嘉立创即可打板；需要贴片时再上传 `*-bom.csv` 和 `*-cpl.csv`。

## 在 AI Agent 里使用

**Claude Code Skill**：复制技能目录，然后直接提需求：

```bash
mkdir -p ~/.claude/skills && cp -r skills/pcbsmith ~/.claude/skills/
# 然后说："帮我设计一块 USB-C 供电的 ESP32-C3 板子，带 BME280 传感器和两个按键"
```

**MCP 服务器**（Claude Code、Claude Desktop、Cursor、Codex 等）：

```bash
claude mcp add pcbsmith -- pcbsmith mcp
```

**任何能执行命令的 Agent**：命令行本身就是接口，`pcbsmith schema`、`pcbsmith check spec.yaml --json`、
`pcbsmith build spec.yaml --json`。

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

完整格式见 `pcbsmith schema`。

## 常用命令

| 命令 | 作用 |
|---|---|
| `pcbsmith build SPEC` | 完整流程，输出 KiCad 原理图和 PCB、原理图 PDF、Gerber 压缩包、BOM、CPL、渲染图、`report.json`/`report.md` |
| `pcbsmith check SPEC` | 1 秒内完成校验和试布局，不需要 KiCad |
| `pcbsmith parts list / show / search` | 精选元件、引脚名、设计注意事项、KiCad 符号搜索 |
| `pcbsmith parts lcsc C2040` | 实时查询立创/嘉立创：型号、封装、基础/扩展库、库存 |
| `pcbsmith parts import C2040` | 按料号导入任意立创元件（封装、引脚名、3D 模型），之后写 `{lcsc: C2040}` 即可使用 |
| `pcbsmith stock SPEC` | 下单前实时检查整份 BOM 的嘉立创库存和基础/扩展库，并估算扩展库换料费 |
| `pcbsmith init` / `schema` / `doctor` / `setup` / `mcp` | 生成模板、格式说明、环境检查、安装依赖、MCP 服务器 |

## 当前限制

只支持双层板、元件只放顶层、不做等长和阻抗控制布线（USB 全速、I²C、SPI、UART 没问题；DDR、PCIe、
射频匹配不行）。生成的原理图用网络标签连接，重在正确，排版还不够美观。自动布线是很好的起点，电源类和安全相关的设计请人工复核。

## 开源协议

MIT。pcbsmith 以独立程序的方式调用 KiCad（GPL）和 Freerouting（GPL），生成的电路板完全归你所有。
