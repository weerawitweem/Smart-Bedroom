from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

logger = logging.getLogger("pi.curtain")

# 8-step half-step sequence for 28BYJ-48 + ULN2003 (4096 half-steps = 360 degrees)
HALF_STEP_SEQ = (
    (1, 0, 0, 0),
    (1, 1, 0, 0),
    (0, 1, 0, 0),
    (0, 1, 1, 0),
    (0, 0, 1, 0),
    (0, 0, 1, 1),
    (0, 0, 0, 1),
    (1, 0, 0, 1),
)


class CurtainController:
    """Non-blocking ULN2003 + 28BYJ-48 stepper curtain controller with degree calibration.

    Supports:
      - open / close / stop (0° = closed, open_degrees = fully open)
      - set_angle(degrees): move to an exact target angle
      - jog(delta_degrees): rotate +/- degrees freely to find the optimal angle on the physical model
      - set_zero(): define current physical position as 0° (closed reference)
      - save_open_angle(): lock current angle (or explicit angle) as open_degrees & persist to JSON
    """

    def __init__(
        self,
        pins: tuple[int, int, int, int] = (17, 27, 22, 23),
        open_degrees: float = 180.0,
        steps_per_rev: int = 4096,
        step_delay: float = 0.0025,
        calibration_path: str | None = "curtain_calibration.json",
        mock: bool = False,
    ) -> None:
        self.pins = pins
        self.steps_per_rev = max(64, int(steps_per_rev))
        self.step_delay = max(0.0012, float(step_delay))
        self.calibration_path = calibration_path
        self.mock = mock
        self.init_error: str | None = None

        self._devices = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None

        self.open_degrees: float = max(5.0, float(open_degrees))
        self._load_calibration()

        self.position: int = 0  # current half-step position (0 = closed)
        self.state: str = "closed"
        self._seq_idx: int = 0

        if not self.mock:
            opened = []
            try:
                from gpiozero import OutputDevice

                for pin in self.pins:
                    opened.append(OutputDevice(pin, initial_value=False))
                self._devices = opened
                logger.info(
                    "ULN2003 stepper initialized on BCM GPIO %s (open=%.1f deg / %d half-steps, delay=%.4fs)",
                    self.pins,
                    self.open_degrees,
                    self.max_steps,
                    self.step_delay,
                )
            except Exception as exc:
                for dev in opened:
                    try:
                        dev.close()
                    except Exception:
                        pass
                self.init_error = str(exc)
                logger.error(
                    "GPIO init failed on pins %s (%s); falling back to MOCK curtain mode! "
                    "(Check if another gateway.py / test_hardware.py process is already using these pins.)",
                    self.pins,
                    exc,
                )
                self.mock = True
        else:
            self.init_error = "disabled (--no-motor)"
            logger.info(
                "CurtainController running in MOCK mode (open=%.1f deg / %d half-steps)",
                self.open_degrees,
                self.max_steps,
            )

    def degrees_to_steps(self, degrees: float) -> int:
        return int(round((degrees / 360.0) * self.steps_per_rev))

    def steps_to_degrees(self, steps: int) -> float:
        return round((steps / self.steps_per_rev) * 360.0, 1)

    @property
    def max_steps(self) -> int:
        return max(1, self.degrees_to_steps(self.open_degrees))

    @property
    def current_degrees(self) -> float:
        return self.steps_to_degrees(self.position)

    @property
    def percent(self) -> int:
        pct = int(round((self.position / self.max_steps) * 100))
        return max(0, min(100, pct))

    def _load_calibration(self) -> None:
        if not self.calibration_path or not os.path.exists(self.calibration_path):
            return
        try:
            with open(self.calibration_path, encoding="utf-8") as f:
                data = json.load(f)
            saved_deg = float(data.get("open_degrees", 0))
            if saved_deg >= 5.0:
                self.open_degrees = round(saved_deg, 1)
                logger.info("Loaded curtain calibration from %s: open_degrees=%.1f°", self.calibration_path, self.open_degrees)
        except Exception as exc:
            logger.warning("Failed to load curtain calibration %s: %s", self.calibration_path, exc)

    def _persist_calibration(self) -> None:
        if not self.calibration_path:
            return
        try:
            data = {
                "open_degrees": round(self.open_degrees, 1),
                "max_steps": self.max_steps,
                "steps_per_rev": self.steps_per_rev,
            }
            with open(self.calibration_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            logger.info("Saved curtain calibration to %s: %s", self.calibration_path, data)
        except Exception as exc:
            logger.warning("Failed to save curtain calibration: %s", exc)

    def _write_coils(self, pattern: tuple[int, int, int, int]) -> None:
        if self.mock or not self._devices:
            return
        for dev, val in zip(self._devices, pattern):
            if val:
                dev.on()
            else:
                dev.off()

    def _release_coils(self) -> None:
        """De-energize all 4 coils when idle to prevent ULN2003 / motor overheating."""
        self._write_coils((0, 0, 0, 0))

    def _cancel_current_move(self) -> None:
        self._stop_event.set()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.0)
        self._release_coils()

    def _start_move_locked(self, target_steps: int, moving_label: str, done_label: str) -> None:
        self._cancel_current_move()
        if self.position == target_steps:
            self.state = done_label
            logger.info("Curtain already at %.1f° (%s)", self.current_degrees, done_label)
            return

        self._stop_event.clear()
        self.state = moving_label
        self._worker = threading.Thread(
            target=self._move_to,
            args=(target_steps, done_label),
            name="curtain-stepper",
            daemon=True,
        )
        self._worker.start()

    def handle_action(self, action: str, degrees: float | None = None) -> None:
        action = action.strip().lower()
        with self._lock:
            if action == "stop":
                self._cancel_current_move()
                self.state = "stopped"
                logger.info(
                    "Curtain STOPPED at %.1f° / %.1f° (%d%%)",
                    self.current_degrees,
                    self.open_degrees,
                    self.percent,
                )
                return

            if action == "open":
                self._start_move_locked(self.max_steps, "opening", "open")
            elif action == "close":
                self._start_move_locked(0, "closing", "closed")
            elif action == "set_angle":
                if degrees is None:
                    logger.warning("Curtain set_angle called without degrees")
                    return
                target_deg = max(0.0, min(1440.0, float(degrees)))
                target_steps = self.degrees_to_steps(target_deg)
                done = "closed" if target_steps == 0 else ("open" if target_steps >= self.max_steps else "partial")
                moving = "opening" if target_steps > self.position else "closing"
                self._start_move_locked(target_steps, moving, done)
            elif action == "jog":
                if degrees is None:
                    logger.warning("Curtain jog called without degrees")
                    return
                delta_steps = self.degrees_to_steps(float(degrees))
                target_steps = self.position + delta_steps
                self._start_move_locked(target_steps, "calibrating", "calibrated")
            else:
                logger.warning("Unknown curtain action: %r", action)

    def set_zero(self) -> dict[str, Any]:
        """Mark current motor angle as 0° (closed position)."""
        with self._lock:
            self._cancel_current_move()
            self.position = 0
            self.state = "closed"
            logger.info("Curtain zero reference set (0.0°)")
            return self.status_dict()

    def save_open_angle(self, degrees: float | None = None) -> dict[str, Any]:
        """Save current angle (or explicit positive angle) as the fully-open angle."""
        with self._lock:
            self._cancel_current_move()
            target_deg = abs(float(degrees)) if degrees is not None else abs(self.current_degrees)
            if target_deg < 5.0:
                raise ValueError("Open angle must be at least 5.0 degrees (jog curtain open first)")
            if self.position < 0:
                self.position = abs(self.position)
            self.open_degrees = round(target_deg, 1)
            self.state = "open" if abs(self.current_degrees - self.open_degrees) < 2.0 else "partial"
            self._persist_calibration()
            return self.status_dict()

    def _move_to(self, target: int, done_label: str) -> None:
        direction = 1 if target > self.position else -1
        steps_needed = abs(target - self.position)
        logger.info(
            "Curtain %s (%d half-steps, %.1f° -> %.1f°, mock=%s)",
            self.state,
            steps_needed,
            self.steps_to_degrees(self.position),
            self.steps_to_degrees(target),
            self.mock,
        )

        try:
            while self.position != target and not self._stop_event.is_set():
                self._seq_idx = (self._seq_idx + direction) % len(HALF_STEP_SEQ)
                self._write_coils(HALF_STEP_SEQ[self._seq_idx])
                self.position += direction
                time.sleep(self.step_delay)
        finally:
            self._release_coils()

        if not self._stop_event.is_set():
            self.state = done_label
            logger.info(
                "Curtain reached %s (%.1f° / %.1f°, pos=%d/%d)",
                done_label,
                self.current_degrees,
                self.open_degrees,
                self.position,
                self.max_steps,
            )

    def status_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "position": self.position,
            "max_steps": self.max_steps,
            "current_degrees": self.current_degrees,
            "open_degrees": self.open_degrees,
            "percent": self.percent,
            "mock": self.mock,
            "init_error": self.init_error,
        }

    def close(self) -> None:
        with self._lock:
            self._cancel_current_move()
            for dev in self._devices:
                try:
                    dev.close()
                except Exception:
                    pass
