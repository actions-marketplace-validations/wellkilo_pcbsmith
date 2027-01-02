"""Read a pcbsmith BME280 probe on a Linux I2C host. See docs/bme280-probe.md."""

import argparse
import csv
import math
import sys
import time
from datetime import datetime, timezone

ADDRESS = 0x76


def record(bus, sensor, output, count):
    chip = bus.read_byte_data(ADDRESS, 0xD0)
    if chip != 0x60:
        raise ValueError(f"expected a BME280 at 0x76 (ID 0x60), got 0x{chip:02x}")
    calibration = sensor.load_calibration_params(bus, ADDRESS)
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["utc", "chip_id", "temperature_c", "humidity_pct", "pressure_hpa"])
    for index in range(count):
        if index:
            time.sleep(1)
        sample = sensor.sample(bus, ADDRESS, calibration)
        values = sample.temperature, sample.humidity, sample.pressure
        if not all(math.isfinite(v) for v in values) or not 0 <= sample.humidity <= 100 or sample.pressure <= 0:
            raise ValueError(f"invalid sample {index + 1}: {values}")
        writer.writerow([datetime.now(timezone.utc).isoformat(), hex(chip), *(f"{v:.2f}" for v in values)])
        output.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bus", type=int, default=1, help="Linux I2C bus number")
    parser.add_argument("--count", type=int, default=10, help="samples, one second apart")
    args = parser.parse_args()
    if args.count < 1 or args.bus < 0:
        parser.error("use a positive count and a non-negative bus number")
    try:
        import bme280
        import smbus2
    except ImportError:
        parser.error("install the probe dependencies with python -m pip install RPi.bme280 smbus2")
    try:
        with smbus2.SMBus(args.bus) as bus:
            record(bus, bme280, sys.stdout, args.count)
    except (OSError, ValueError) as error:
        sys.exit(f"Probe read failed on /dev/i2c-{args.bus}: {error}")


if __name__ == "__main__":
    main()
