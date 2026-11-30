from __future__ import annotations

import logging
import threading
import time
from typing import Any

from config import PiConfig

logger = logging.getLogger("pi.sensors")


def sht31_crc8(data: bytes | list[int]) -> int:
    """Compute Sensirion SHT31 CRC-8 (polynomial 0x31, init 0xFF)."""
    crc = 0xFF
    for byte in data:
        crc ^= byte & 0xFF
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc


class SHT31Reader:
    """Pi 5-native SHT31 Temperature & Humidity I2C reader using smbus2 directly.

    Wiring on Raspberry Pi 5:
      VCC -> 3.3V (Pin 1)
      GND -> GND  (Pin 6)
      SDA -> GPIO 2 (Pin 3, I2C1 SDA)
      SCL -> GPIO 3 (Pin 5, I2C1 SCL)
      (Leave ADDR floating for default address 0x44; auto-probes 0x45 as fallback.)
    """

    CMD_SOFT_RESET = (0x30, 0xA2)
    CMD_SINGLE_HIGH = (0x24, 0x00)  # High repeatability, clock stretching disabled

    def __init__(self, bus_id: int = 1, address: int = 0x44) -> None:
        self.bus_id = bus_id
        self.preferred_address = address
        self.address: int | None = None
        self._bus = None
        self._i2c_msg = None

        try:
            from smbus2 import SMBus, i2c_msg

            self._bus = SMBus(self.bus_id)
            self._i2c_msg = i2c_msg
            self._probe_and_init()
        except Exception as exc:
            logger.warning("SHT31 I2C init failed (bus=%d): %s", self.bus_id, exc)

    def _probe_address(self, addr: int) -> bool:
        if self._bus is None or self._i2c_msg is None:
            return False
        try:
            msg = self._i2c_msg.write(addr, list(self.CMD_SOFT_RESET))
            self._bus.i2c_rdwr(msg)
            time.sleep(0.01)
            return True
        except Exception:
            return False

    def _probe_and_init(self) -> bool:
        candidates = [self.preferred_address]
        for fallback in (0x44, 0x45):
            if fallback not in candidates:
                candidates.append(fallback)
        for addr in candidates:
            if self._probe_address(addr):
                self.address = addr
                logger.info("SHT31 ready on /dev/i2c-%d addr=0x%02X", self.bus_id, addr)
                return True
        self.address = None
        logger.warning("SHT31 not found on /dev/i2c-%d (tried %s)", self.bus_id, [hex(a) for a in candidates])
        return False

    @staticmethod
    def parse_raw_frame(data: bytes | list[int]) -> tuple[float, float] | None:
        """Decode 6-byte SHT31 response with CRC-8 verification -> (temp_c, hum_pct)."""
        if len(data) != 6:
            return None
        if sht31_crc8(data[0:2]) != data[2] or sht31_crc8(data[3:5]) != data[5]:
            return None
        raw_t = (data[0] << 8) | data[1]
        raw_h = (data[3] << 8) | data[4]
        temp_c = -45.0 + 175.0 * (raw_t / 65535.0)
        hum_pct = max(0.0, min(100.0, 100.0 * (raw_h / 65535.0)))
        return round(temp_c, 2), round(hum_pct, 1)

    def read(self) -> tuple[float | None, float | None]:
        if self._bus is None or self._i2c_msg is None:
            return None, None
        if self.address is None and not self._probe_and_init():
            return None, None

        assert self.address is not None
        try:
            write_cmd = self._i2c_msg.write(self.address, list(self.CMD_SINGLE_HIGH))
            self._bus.i2c_rdwr(write_cmd)
            time.sleep(0.02)  # Datasheet max measurement time = 15 ms

            read_resp = self._i2c_msg.read(self.address, 6)
            self._bus.i2c_rdwr(read_resp)
            raw_bytes = list(read_resp)

            parsed = self.parse_raw_frame(raw_bytes)
            if parsed is None:
                logger.warning("SHT31 CRC mismatch on addr 0x%02X", self.address)
                return None, None
            return parsed
        except Exception as exc:
            logger.warning("SHT31 read error (will auto-redetect): %s", exc)
            self.address = None
            return None, None

    def close(self) -> None:
        if self._bus is not None:
            try:
                self._bus.close()
            except Exception:
                pass


class SoundTK0862Reader:
    """Pi 5-native Sound Detection Sensor TK0862 (LM393 Digital Output) via gpiozero/lgpio.

    Wiring on Raspberry Pi 5:
      VCC      -> 3.3V (Pin 17)
      GND      -> GND  (Pin 14)
      OUT / DO -> GPIO 4 (Pin 7, default)

    Uses edge interrupts (2 ms software debounce) so short claps, coughs, or snores
    are never missed between 1-second MQTT publish windows.
    """

    DEBOUNCE_SECONDS = 0.002  # 2 ms edge debounce

    def __init__(self, gpio: int = 4, active_low: bool = True, peak_triggers: int = 1) -> None:
        self.gpio = gpio
        self.active_low = active_low
        self.peak_triggers = max(1, peak_triggers)
        self._device = None
        self._available = False

        self._lock = threading.Lock()
        self._trigger_count: int = 0
        self._last_edge_ts: float = 0.0

        try:
            from gpiozero import DigitalInputDevice

            # pull_up=True for active-low LM393 open-collector/comparator safety
            self._device = DigitalInputDevice(
                pin=self.gpio,
                pull_up=self.active_low,
                active_state=None,  # automatic: active_low when pull_up=True, active_high when False
            )
            self._device.when_activated = self._on_sound_edge
            self._available = True
            logger.info(
                "Sound TK0862 ready on BCM GPIO %d (%s)",
                self.gpio,
                "Active-LOW" if self.active_low else "Active-HIGH",
            )
        except Exception as exc:
            logger.warning("Sound TK0862 unavailable on GPIO %d: %s", self.gpio, exc)

    def _on_sound_edge(self) -> None:
        now = time.monotonic()
        with self._lock:
            if (now - self._last_edge_ts) >= self.DEBOUNCE_SECONDS:
                self._trigger_count += 1
                self._last_edge_ts = now

    @staticmethod
    def triggers_to_payload(triggers: int, currently_loud: bool = False, peak_triggers: int = 1) -> dict[str, Any]:
        """Convert 1-second TK0862 pulse count to normalized MQTT sound payload."""
        effective_triggers = max(triggers, 1 if currently_loud else 0)
        # Scale pulse count cleanly to 0..100 noise activity index (20 pulses/sec = 100%)
        level = min(100, effective_triggers * 5)
        peak = 1 if effective_triggers >= peak_triggers else 0
        return {
            "triggers": int(effective_triggers),
            "level": int(level),
            "peak": int(peak),
            "detected": bool(peak == 1),
        }

    def read_window(self) -> dict[str, Any] | None:
        if not self._available or self._device is None:
            return None
        with self._lock:
            triggers = self._trigger_count
            self._trigger_count = 0
        currently_loud = bool(self._device.is_active)
        return self.triggers_to_payload(
            triggers=triggers,
            currently_loud=currently_loud,
            peak_triggers=self.peak_triggers,
        )

    def close(self) -> None:
        if self._device is not None:
            try:
                self._device.close()
            except Exception:
                pass


class BedroomSensors:
    """Combines Pi 5 sensors: SHT31 (I2C Temp/Hum) and Sound TK0862 (Digital GPIO)."""

    def __init__(self, cfg: PiConfig) -> None:
        self.cfg = cfg
        self.sht31 = SHT31Reader(bus_id=cfg.sht31_i2c_bus, address=cfg.sht31_i2c_addr)
        self.sound = SoundTK0862Reader(
            gpio=cfg.sound_gpio,
            active_low=cfg.sound_active_low,
            peak_triggers=cfg.sound_peak_triggers,
        )
        self.last_env: dict[str, Any] = {}
        self.last_sound: dict[str, Any] = {}

    def read_env(self) -> dict[str, Any] | None:
        temp, hum = self.sht31.read()
        payload: dict[str, Any] = {}
        if temp is not None:
            payload["temp"] = temp
        elif "temp" in self.last_env:
            payload["temp"] = self.last_env["temp"]

        if hum is not None:
            payload["hum"] = hum
        elif "hum" in self.last_env:
            payload["hum"] = self.last_env["hum"]

        if not payload:
            return None

        self.last_env = dict(payload)
        return payload

    def read_sound(self) -> dict[str, Any] | None:
        data = self.sound.read_window()
        if data is None:
            return None
        self.last_sound = dict(data)
        return data

    def close(self) -> None:
        self.sht31.close()
        self.sound.close()
