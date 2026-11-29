from __future__ import annotations

import glob
import logging
import os
import time
from typing import Any

from config import PiConfig

logger = logging.getLogger("pi.sensors")


class ADS1115Reader:
    """Pi 5-native ADS1115 I2C reader using smbus2 directly (no RPi.GPIO dependency)."""

    REG_CONVERSION = 0x00
    REG_CONFIG = 0x01
    # PGA = ±4.096V (0.125 mV/bit) — ideal for 3.3V sensors such as KY-018
    FULL_SCALE_V = 4.096
    VCC_V = 3.3

    def __init__(self, bus_id: int = 1, address: int = 0x48, channel: int = 0, invert: bool = False) -> None:
        self.bus_id = bus_id
        self.address = address
        self.channel = max(0, min(3, channel))
        self.invert = invert
        self._bus = None
        self._available = False

        try:
            from smbus2 import SMBus

            self._bus = SMBus(self.bus_id)
            # Probe chip by reading config register
            self._bus.read_i2c_block_data(self.address, self.REG_CONFIG, 2)
            self._available = True
            logger.info("ADS1115 ready on /dev/i2c-%d addr=0x%02X ch=AIN%d", self.bus_id, self.address, self.channel)
        except Exception as exc:
            logger.warning("ADS1115 unavailable (i2c-%d 0x%02X): %s", self.bus_id, self.address, exc)

    @staticmethod
    def build_config_bytes(channel: int) -> list[int]:
        """Build 16-bit big-endian config word for single-shot read on AIN{channel} (±4.096V, 128 SPS)."""
        mux = (0x04 + (channel & 0x03)) << 12
        # OS=1 (0x8000), PGA=±4.096V (0x0200), MODE=single-shot (0x0100), DR=128SPS (0x0080), COMP_QUE=off (0x0003)
        cfg = 0x8000 | mux | 0x0200 | 0x0100 | 0x0080 | 0x0003
        return [(cfg >> 8) & 0xFF, cfg & 0xFF]

    @staticmethod
    def raw_to_light_scale(raw_signed: int, invert: bool = False) -> int:
        """Convert signed 16-bit ADS1115 reading (±4.096V PGA) to 0..1023 light scale."""
        voltage = max(0.0, (raw_signed / 32767.0) * ADS1115Reader.FULL_SCALE_V)
        norm = max(0.0, min(1.0, voltage / ADS1115Reader.VCC_V))
        if invert:
            norm = 1.0 - norm
        return int(round(norm * 1023.0))

    def read_light(self) -> int | None:
        if not self._available or self._bus is None:
            return None
        try:
            self._bus.write_i2c_block_data(
                self.address,
                self.REG_CONFIG,
                self.build_config_bytes(self.channel),
            )
            time.sleep(0.012)  # wait >8ms for 128 SPS conversion
            data = self._bus.read_i2c_block_data(self.address, self.REG_CONVERSION, 2)
            raw = (data[0] << 8) | data[1]
            if raw & 0x8000:
                raw -= 0x10000
            return self.raw_to_light_scale(raw, invert=self.invert)
        except Exception as exc:
            logger.warning("ADS1115 read error: %s", exc)
            return None

    def close(self) -> None:
        if self._bus is not None:
            try:
                self._bus.close()
            except Exception:
                pass


class DHT11Reader:
    """KY-015 (DHT11) reader supporting Pi 5 kernel IIO overlay or adafruit-circuitpython-dht."""

    def __init__(self, gpio: int = 4) -> None:
        self.gpio = gpio
        self._sysfs_dir: str | None = self._find_iio_dht()
        self._dht = None

        if self._sysfs_dir:
            logger.info("DHT11 using Linux kernel IIO driver at %s", self._sysfs_dir)
            return

        try:
            import adafruit_dht
            import board

            pin = getattr(board, f"D{self.gpio}")
            self._dht = adafruit_dht.DHT11(pin, use_pulseio=False)
            logger.info("DHT11 initialized via adafruit_dht on GPIO %d", self.gpio)
        except Exception as exc:
            logger.warning("DHT11 unavailable on GPIO %d: %s", self.gpio, exc)

    @staticmethod
    def _find_iio_dht() -> str | None:
        for path in glob.glob("/sys/bus/iio/devices/iio:device*"):
            name_file = os.path.join(path, "name")
            if os.path.exists(name_file):
                try:
                    name = open(name_file, encoding="utf-8").read().strip().lower()
                    if "dht" in name:
                        return path
                except OSError:
                    pass
        return None

    def read(self) -> tuple[float | None, float | None]:
        if self._sysfs_dir:
            for _ in range(3):
                try:
                    t_raw = int(open(os.path.join(self._sysfs_dir, "in_temp_input")).read().strip())
                    h_raw = int(open(os.path.join(self._sysfs_dir, "in_humidityrelative_input")).read().strip())
                    return round(t_raw / 1000.0, 1), round(h_raw / 1000.0, 1)
                except OSError:
                    time.sleep(0.25)
            return None, None

        if self._dht is None:
            return None, None

        for _ in range(3):
            try:
                temp = self._dht.temperature
                hum = self._dht.humidity
                if temp is not None and hum is not None:
                    return round(float(temp), 1), round(float(hum), 1)
            except RuntimeError:
                # Normal transient DHT11 checksum/timing miss
                time.sleep(0.3)
            except Exception as exc:
                logger.warning("DHT11 unexpected error: %s", exc)
                break
        return None, None

    def close(self) -> None:
        if self._dht is not None:
            try:
                self._dht.exit()
            except Exception:
                pass


class BedroomSensors:
    """Combines KY-015 (DHT11) and KY-018 (via ADS1115 I2C) into bedroom/room/env payloads."""

    def __init__(self, cfg: PiConfig) -> None:
        self.cfg = cfg
        self.ads = ADS1115Reader(
            bus_id=cfg.ads_i2c_bus,
            address=cfg.ads_i2c_addr,
            channel=cfg.ads_channel,
            invert=cfg.ldr_invert,
        )
        self.dht = DHT11Reader(gpio=cfg.dht_gpio)
        self.last_env: dict[str, Any] = {}

    def read_env(self) -> dict[str, Any] | None:
        temp, hum = self.dht.read()
        light = self.ads.read_light()

        payload: dict[str, Any] = {}
        if temp is not None:
            payload["temp"] = temp
        elif "temp" in self.last_env:
            payload["temp"] = self.last_env["temp"]

        if hum is not None:
            payload["hum"] = hum
        elif "hum" in self.last_env:
            payload["hum"] = self.last_env["hum"]

        if light is not None:
            payload["light"] = light
        elif "light" in self.last_env:
            payload["light"] = self.last_env["light"]

        if not payload:
            return None

        self.last_env = dict(payload)
        return payload

    def close(self) -> None:
        self.ads.close()
        self.dht.close()
