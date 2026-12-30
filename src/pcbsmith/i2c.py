"""I2C addresses of common chips, from the way their address pins are wired.

Two parts answering to the same address on one bus cannot both work -- an MPU-6050 and a DS3231 are
both 0x68, an ADS1115 and an LM75 both 0x48 with their pins at GND -- and the bring-up's I2C scan
should know what to expect. Each entry: a pattern for the part, its address pins and how their
levels make the address. A pin's level comes from its net: ground 0, a supply rail 1, and for the
chips that use them, SDA or SCL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["I2cChip", "address_of", "chip_of", "CHIPS"]


@dataclass(frozen=True)
class I2cChip:
    name: str
    pattern: str
    base: int
    pins: tuple[str, ...] = ()                # address pins, lowest bit first
    mode: str = "bits"                         # bits: base + levels as binary; table: 4 levels (GND/VDD/SDA/SCL)
    high: int | None = None                    # a single pin that switches to another address (not base+1)


CHIPS: tuple[I2cChip, ...] = (
    I2cChip("BME280/BMP280", r"\b(bme|bmp)(280|680|388|390)(?!\d)", 0x76, ("SDO",)),
    I2cChip("SHT3x", r"\bsht3[015](?!\d)", 0x44, ("ADDR",)),
    I2cChip("MPU-6050/9250, ICM-20948", r"\b(mpu-?(6050|6500|9250)|icm-?(20948|42688|20602))(?!\d)", 0x68, ("AD0",)),
    I2cChip("DS3231/DS1307", r"\bds(3231|1307)", 0x68),
    I2cChip("PCF8563", r"\bpcf8563(?!\d)", 0x51),
    I2cChip("SSD1306/SH1106", r"\b(ssd1306|sh1106)(?!\d)", 0x3C, ("SA0",)),
    I2cChip("ADS1x1x", r"\bads1[01]1[345](?!\d)", 0x48, ("ADDR",), "table"),
    I2cChip("TMP102", r"\btmp102(?!\d)", 0x48, ("ADD0",), "table"),
    I2cChip("INA219/INA226", r"\bina2(19|26)(?!\d)", 0x40, ("A0", "A1"), "table"),
    I2cChip("LM75", r"\blm75", 0x48, ("A0", "A1", "A2")),
    I2cChip("PCF8574A", r"\bpcf8574a(?!\d)", 0x38, ("A0", "A1", "A2")),
    I2cChip("PCF8574", r"\bpcf8574(?!a)", 0x20, ("A0", "A1", "A2")),
    I2cChip("MCP23017/MCP23008", r"\bmcp230(17|08)(?!\d)", 0x20, ("A0", "A1", "A2")),
    I2cChip("TCA9548A", r"\btca9548a?(?!\d)", 0x70, ("A0", "A1", "A2")),
    I2cChip("24xx EEPROM", r"\b(24(lc|c|aa)\d{2,3}|at24c\d{2,3})", 0x50, ("A0", "A1", "A2")),
    I2cChip("AHT20/AHT21", r"\baht2[01](?!\d)", 0x38),
    I2cChip("VL53L0X/VL53L1X", r"\bvl53l[01]x?(?!\d)", 0x29),
    I2cChip("BH1750", r"\bbh1750", 0x23, ("ADDR",), high=0x5C),
    I2cChip("Si7021/HTU21D", r"\b(si70[12]\d|htu21d?)(?!\d)", 0x40),
    I2cChip("LIS3DH", r"\blis3dh(?!\d)", 0x18, ("SA0",)),
    I2cChip("HMC5883L", r"\bhmc5883", 0x1E),
    I2cChip("QMC5883L", r"\bqmc5883", 0x0D),
    I2cChip("MAX30102", r"\bmax3010[12](?!\d)", 0x57),
    I2cChip("BNO055", r"\bbno055(?!\d)", 0x28, ("COM3",)),
    I2cChip("SGP30", r"\bsgp30(?!\d)", 0x58),
    I2cChip("SCD40/SCD41", r"\bscd4[01](?!\d)", 0x62),
    I2cChip("CCS811", r"\bccs811(?!\d)", 0x5A, ("ADDR",)),
)


def chip_of(text: str) -> I2cChip | None:
    for chip in CHIPS:
        if re.search(chip.pattern, text, re.I):
            return chip
    return None


def address_of(chip: I2cChip, level_of) -> tuple[int | None, str]:
    """(address, how) -- ``level_of(pin name)`` returns 0, 1, "SDA", "SCL" or None (not connected / not found)."""
    if not chip.pins:
        return chip.base, "fixed"
    levels = [level_of(p) for p in chip.pins]
    how = ", ".join(f"{p} {_say(lv)}" for p, lv in zip(chip.pins, levels))
    if any(lv is None for lv in levels):
        return None, how
    if chip.mode == "table":               # each pin: GND 0, VDD 1, SDA 2, SCL 3 -- A1 counts in fours
        code = {0: 0, 1: 1, "SDA": 2, "SCL": 3}
        if any(lv not in code for lv in levels):
            return None, how
        return chip.base + sum(code[lv] * 4 ** i for i, lv in enumerate(levels)), how
    if any(lv not in (0, 1) for lv in levels):
        return None, how
    if chip.high is not None:
        return (chip.high if levels[0] else chip.base), how
    return chip.base + sum(int(lv) << i for i, lv in enumerate(levels)), how


def _say(level) -> str:
    return {0: "to GND", 1: "high", "SDA": "to SDA", "SCL": "to SCL", None: "not connected"}.get(level, str(level))
