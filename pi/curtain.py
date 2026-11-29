from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger("pi.curtain")

# 8-step half-step sequence for 28BYJ-48 + ULN2003 (4096 half-steps = 1 full revolution)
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
    """Non-blocking ULN2003 + 28BYJ-48 stepper curtain controller (Pi 5 lgpio/gpiozero safe)."""

    def __init__(
        self,
        pins: tuple[int, int, int, int] = (17, 27, 22, 23),
        max_steps: int = 2048,
        step_delay: float = 0.0015,
        mock: bool = False,
    ) -> None:
        self.pins = pins
        self.max_steps = max(1, max_steps)
        self.step_delay = max(0.0008, step_delay)
        self.mock = mock

        self._devices = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None

        self.position: int = 0  # 0 = closed, max_steps = fully open
        self.state: str = "closed"
        self._seq_idx: int = 0

        if not self.mock:
            try:
                from gpiozero import OutputDevice

                self._devices = [OutputDevice(pin, initial_value=False) for pin in self.pins]
                logger.info("ULN2003 stepper initialized on BCM GPIO pins %s", self.pins)
            except Exception as exc:
                logger.warning("GPIO init failed (%s); falling back to mock curtain mode", exc)
                self.mock = True
        else:
            logger.info("CurtainController running in MOCK mode (--no-motor)")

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

    def handle_action(self, action: str) -> None:
        action = action.strip().lower()
        with self._lock:
            if action == "stop":
                self._cancel_current_move()
                self.state = "stopped"
                logger.info("Curtain STOPPED at position %d/%d (%d%%)", self.position, self.max_steps, self.percent)
                return

            if action == "open":
                target = self.max_steps
                moving_label = "opening"
                done_label = "open"
            elif action == "close":
                target = 0
                moving_label = "closing"
                done_label = "closed"
            else:
                logger.warning("Unknown curtain action: %r", action)
                return

            self._cancel_current_move()
            if self.position == target:
                self.state = done_label
                logger.info("Curtain already %s (pos=%d)", done_label, self.position)
                return

            self._stop_event.clear()
            self.state = moving_label
            self._worker = threading.Thread(
                target=self._move_to,
                args=(target, done_label),
                name="curtain-stepper",
                daemon=True,
            )
            self._worker.start()

    def _move_to(self, target: int, done_label: str) -> None:
        direction = 1 if target > self.position else -1
        steps_needed = abs(target - self.position)
        logger.info(
            "Curtain %s (%d half-steps, pos %d -> %d, mock=%s)",
            self.state,
            steps_needed,
            self.position,
            target,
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
            logger.info("Curtain reached %s (pos=%d/%d)", done_label, self.position, self.max_steps)

    @property
    def percent(self) -> int:
        return int(round((self.position / self.max_steps) * 100))

    def close(self) -> None:
        with self._lock:
            self._cancel_current_move()
            for dev in self._devices:
                try:
                    dev.close()
                except Exception:
                    pass
