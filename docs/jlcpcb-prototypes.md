# ESP32-C3 气象站与 USB-C 指示灯打样说明

本次用 pcbsmith 0.7.2 正式版、KiCad 10.0.9 和 Freerouting 2.6.0 实际生成了以下工程。三份工程的原理图 ERC、PCB DRC、原理图与 PCB 一致性检查均为零错误、零警告，未布通项为零。另在副本上启用了 0.10 mm 丝印间距、庭院内孔位、缺失庭院和走线端点对中过孔检查，均通过。未打样、未上电，未经工厂工程审核或人工签核。

| 设计 | 板框与层数 | 顶面贴装 | 需手工处理 |
| --- | --- | ---: | --- |
| esp32c3-weather | 50 × 36 mm，4 层 | 27 件，17 个料号 | 顶边天线外伸 6 mm，底面留 5 个测试点 |
| usb-c-led-red-header | 40 × 26 mm，2 层 | 8 件，7 个料号 | J2 为 1×3、2.54 mm 直排针，另购手焊 |
| usb-c-led-green | 22 × 30 mm，2 层 | 8 件，7 个料号 | 无排针，来自 README 的模块组合 |

[v0.7.2 发布页](https://github.com/wellkilo/pcbsmith/releases/tag/v0.7.2) 提供三套独立的 Gerber、BOM、CPL 和汇总工程包。附件名中的 `red-header` 和 `green` 用于区分两款 LED 板。汇总包按板型分目录，保留了构建工具生成的原文件名。

## 上传前

1. 两份 LED 设计共用文件名前缀。每次只打开一个目录，上传其中的 `*-gerbers.zip`。整套工程压缩包、源码包、STEP 文件都不用于上传制板。
2. 单板、FR-4、板厚 1.6 mm、绿油白字、外层铜厚 1 oz。核对外形尺寸、四个 3.2 mm 非镀安装孔、USB-C 的两个 0.65 mm 定位孔和四个 0.60 mm 宽镀槽。PTH 与 NPTH 已分别导出。气象站优先选沉金，BME280 是底部焊盘器件。
3. 需要贴片时选择顶面，上传同目录的 `*-bom.csv` 和 `*-cpl.csv`。核对位号数、器件型号、替代料、交期、拼板和工艺边。参考 `*-assembly.pdf`、`*-polarity.svg` 与原厂手册检查首脚和方向。坐标以板框左下角为原点，单位 mm，Y 轴向上。贴片库的零度方向可能不同，必须在平台预览中逐件确认。
4. 打开 `*-review.html` 或 `*-review.md` 逐项检查。备料按每款 5 块估算，库存和费用以提交时为准。改板后需重新生成全套文件，重新检查。先做小批首件，按 `*-bringup.md` 分步记录上电结果。

## 气象站检查重点

- 选 [JLC04161H-7628](https://jlcpcb.com/features/4-layer-pcb) 四层叠构，内层 1 为 GND 参考平面，内层 2 包含 3V3 铺铜。USB 差分目标 90 Ω，线宽 0.282 mm，间距 0.15 mm。J1 经 U4 至 R10/R11 的布线长度各为 26.471 mm，至模组一段各为 2.750 mm。两段数据线全程在顶层，无换层过孔。长度为工具统计值，阻抗是叠层模型估算，需用[嘉立创阻抗工具](https://jlcpcb.com/pcb-impedance-calculator/)及工程确认单复核。更换叠层需重新核算。
- U2 选 ESP32-C3-WROOM-02-N4，天线朝板外。板框加天线约 50 × 42 mm。模组本体中心在 CPL 的 (23.0, 32.0)，KiCad 焊盘行原点在 (23.0, 28.9)。核对两侧焊盘和第 1 脚；拼板连接、夹具、外壳和金属件要避开天线。19 号接地焊盘保留九个锡膏开窗，省去可选的焊盘内散热孔。禁止直接从标准库批量刷新封装，这会还原孔阵列及越界丝印。
- J1 开口朝下，U4 靠近 USB-C，R10/R11 为 22 Ω。IO2、IO8、IO9 均有上拉。SW1 是复位键，SW2 是下载键。检查 EN 复位、USB 正反插枚举、烧录和重启。
- U3 选 BME280。C5、C7 各 100 nF，R8 是必须贴装的 0 Ω 地址连接，SDO 接地。SDA 接 IO4，SCL 接 IO5，应答地址 0x76。用 0xD0 寄存器检查芯片 ID 0x60。测试时避开热源，防止涂覆、清洗或外壳堵住传感器开孔。
- 先查短路、方向与焊接，再限流供电。TP1 为 3V3、TP2 为 VBUS、TP3 为 GND、TP4 为 SDA、TP5 为 SCL。确认供电后再验证无线发射负载下的压降、稳压器温升、反复启动、射频表现和传感器热偏差。限流排障时的电流设置不能代表无线工作的供电能力。

## 两款指示灯检查重点

J1 开口朝左，CC1 和 CC2 各用独立的 5.1 kΩ 下拉。D+、D−、SBU 为独立的未连接引脚，不提供 USB 通信。用 USB-C 正反插分别检查 5 V 输入、3.3 V 输出和 LED 极性。D1 的 1 脚是阴极。红灯为 KT-0603R，绿灯为 KT-0805G。红灯版 J2 从 1 到 3 依次为 3V3、GND、VBUS。不要在 USB 供电时从排针反向供电，接负载前先确认稳压器温升。

## 从源码复测

请使用 v0.7.2 的源码或安装包。准备 KiCad 10 完整库和 Freerouting 后，在仓库根目录执行以下命令。绿灯版使用仓库中的 `docs/usb-c-led-green.yaml`，独立输出目录可避免两份同名设计相互覆盖。

```sh
python -m pip install .
pcbsmith build examples/esp32c3-weather.yaml -o build/weather
pcbsmith build examples/usb-c-led.yaml -o build/red
pcbsmith build docs/usb-c-led-green.yaml -o build/green
pcbsmith preflight build/weather -q 5
```

随包的绿灯 YAML 固定了上述板框与工具版本。已生成的交付目录解压后，在相应板子的目录中执行 `pcbsmith preflight . -q 5` 可复查。未人工确认时预检会保留签核拦截。

## 设计依据

- [嘉立创 PCB 工艺能力](https://jlcpcb.com/capabilities/pcb-capabilities)和[贴装能力](https://jlcpcb.com/capabilities/pcb-assembly-capabilities)
- [嘉立创 KiCad 10 BOM 和贴片坐标说明](https://jlcpcb.com/help/article/how-to-generate-the-bom-and-centroid-file-from-kicad)
- [乐鑫模组手册](https://www.espressif.com/sites/default/files/documentation/esp32-c3-wroom-02_datasheet_en.pdf)、[电路检查表](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32c3/schematic-checklist.html)和[PCB 布局指南](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32c3/pcb-layout-design.html)
- [Bosch BME280 数据手册](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf)
