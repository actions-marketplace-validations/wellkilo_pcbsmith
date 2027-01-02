# BME280 环境探头 · 3.3 V I²C

[English guide](bme280-probe.en.md) · [设计规格](../examples/bme280-probe.yaml) · [读取脚本](../scripts/read_probe.py)

给设备箱做温湿度和气压记录时，主控和稳压器会发热。把探头单独固定在通风位置，用短线接到主控，可以把传感器移离热源。主控负责供电和记录数据。板上没有稳压器、电平转换器或微控制器。

![KiCad 生成的探头三维渲染图](images/bme280-probe-iso.png)

**验证进度**　上图是 KiCad 渲染图。已经生成设计文件并运行软件检查，尚未打样、焊接、上电或校准。下文的电压和寄存器值是验收目标，未填写任何实测读数。

## 构建记录

用 pcbsmith 0.7.1、KiCad 10.0.9 和 Freerouting 2.6.0，从本仓库根目录运行以下命令。使用 PyPI 安装时，将第一条命令换成 `python -m pip install pcbsmith==0.7.1`。

```sh
python -m pip install .
pcbsmith setup
pcbsmith check examples/bme280-probe.yaml --review
pcbsmith build examples/bme280-probe.yaml --quality high
pcbsmith preflight build/bme280-probe --offline
```

| 项目 | 本次构建结果 |
| --- | --- |
| 尺寸和安装 | 24 × 18 mm，双层，两个直径 3.2 mm 的孔，中心距 10 mm |
| 物料 | U1 为 BME280，C1/C2 各 100 nF，R1/R2 各 4.7 kΩ，J1 为手焊的 1×4 排针 |
| 布线 | 81.5 mm，4 个过孔，0 条未连接 |
| KiCad | DRC 0 错误、0 警告，原理图与 PCB 一致性检查 0 项差异 |
| 原理图 | ERC 0 错误、1 条警告，见下文 |
| 签核 | 未签核，离线预检应返回失败。联网库存和物料替代情况尚待核实 |

**为什么有一条 ERC 警告**　KiCad 将 U1 的 SDO 标为双向引脚，接地后与地网电源标志产生 `pin_to_pin` 警告。这里把 CSB 接到 VDDIO 以使用 I²C，并将 SDO 接地来选定地址 `0x76`。请对照 [Bosch BME280 数据手册第 5.4.1、6.2、7.2 节](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf) 和生成的原理图复核。本设计保留该警告。

## 接线和首板验收

J1 的方形焊盘是 1 脚。断电接线，主机使用 3.3 V 供电与逻辑电平。主机已有上拉时，应先核算并联阻值、总线电容和上升时间，必要时移除规格中的 `pullups` 模块再构建。

| J1 | 接主机 | 背面测试点 |
| --- | --- | --- |
| 1 | 3V3 | TP1 |
| 2 | GND | TP2 |
| 3 | SDA | TP3 |
| 4 | SCL | TP4 |

1. 打样前打开 `build/bme280-probe/bme280-probe-review.html`，复核 U1 的 1 脚、装配旋转角度、手焊排针和机械尺寸。传感器开口应保持畅通。
2. 首板断电检查焊接和 TP1、TP2 之间有无短路。确认后用限流的 3.3 V 电源单独供电，记录电压和电流。断电后再改由主机供电，避免并接两路电源。
3. 在启用 I²C 的 Linux 主机上用下方命令采集。脚本先读取寄存器 `0xD0`，仅在 ID 为 `0x60` 后读取校准参数和数据。地址无响应时检查电源、接线、上拉和总线号。ID 为 `0x58` 时应核对是否误装 BMP280。

```sh
python -m pip install smbus2 RPi.bme280
python scripts/read_probe.py --bus 1 --count 10 > probe-001.csv
```

4. 验收时检查命令退出码为 0，CSV 有 10 条有效记录。保留原始文件，记录板号、构建指纹、供电电压、电流、环境和参考仪表。与同位置的参考仪表比较，按具体应用的误差要求判断。读数正常只能说明基本通信和采样工作，准确度需要另行验证。

读取程序使用 [RPi.bme280](https://pypi.org/project/RPi.bme280/) 的补偿算法。仓库里的自动测试使用模拟总线，只覆盖软件行为。
