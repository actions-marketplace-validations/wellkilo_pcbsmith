# A 3.3 V BME280 probe for an equipment enclosure

[中文说明](bme280-probe.md) · [Design](../examples/bme280-probe.yaml) · [Linux logger](../scripts/read_probe.py)

Mount the sensor near a vent, away from the host processor and regulator. A short four-wire I²C cable carries power and data. The host records temperature, humidity and pressure. The probe has no regulator or level shifter.

![KiCad render of the BME280 probe](images/bme280-probe-iso.png)

**Software validation only.** The image is a KiCad render. Fabrication, assembly, electrical measurements and calibration are pending.

## Reproduce the build

Run these commands from the repository root. To use the PyPI release, replace the first command with `python -m pip install pcbsmith==0.7.1`.

```sh
python -m pip install .
pcbsmith setup
pcbsmith check examples/bme280-probe.yaml --review
pcbsmith build examples/bme280-probe.yaml --quality high
pcbsmith preflight build/bme280-probe --offline
```

The reference run used pcbsmith 0.7.1, KiCad 10.0.9 and Freerouting 2.6.0. The two-layer board measures 24 × 18 mm with two 3.2 mm holes on 10 mm centres. The router produced 81.5 mm of track and four vias. KiCad found zero DRC errors, warnings or unconnected pads and zero schematic parity differences. **Offline preflight should fail until human review and sign-off.** Stock remains unchecked.

ERC reported zero errors and one warning. KiCad models SDO as bidirectional and flags its connection to the ground power flag. CSB is tied to VDDIO for I²C and SDO to GND for address 0x76. Review the warning against the [Bosch datasheet, sections 5.4.1, 6.2 and 7.2](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf).

## First article

1. Check U1 orientation against the assembly preview and leave its port clear. Fit the 1×4 2.54 mm header J1 by hand. C1 and C2 are 100 nF each. R1 and R2 are 4.7 kΩ each. If the host already has pull-ups, check the combined resistance and bus timing and omit the pullups module if appropriate.
2. With power disconnected, check the solder joints and check for a short between TP1 and TP2. Measure voltage and current using one current-limited 3.3 V source. Disconnect it before wiring the host.
3. Use 3.3 V logic. Starting at the square pad, J1 pins 1–4 and TP1–TP4 carry 3V3, GND, SDA and SCL respectively.
4. On a Linux host with I²C enabled, the [RPi.bme280](https://pypi.org/project/RPi.bme280/) logger below checks for ID 0x60 at register 0xD0 before sampling. Check the bus number and wiring if the sensor fails to respond. ID 0x58 suggests a BMP280.

```sh
python -m pip install smbus2 RPi.bme280
python scripts/read_probe.py --bus 1 --count 10 > probe-001.csv
```

Require a zero exit status and ten valid CSV rows. Retain the trace with the board serial number, fingerprint, voltage, current, ambient conditions and reference instrument. Check accuracy against a colocated reference using the application's tolerances. The automated logger tests use a simulated bus.
