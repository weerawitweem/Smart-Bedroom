from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app.config import Settings
from app.influx_store import InfluxStore

logger = logging.getLogger(__name__)

PublishFn = Callable[[str, dict[str, Any], int, bool], None]
ReportTriggerFn = Callable[[int | None], None]


class RulesEngine:
    def __init__(
        self,
        settings: Settings,
        store: InfluxStore,
        publish_fn: PublishFn,
        report_trigger_fn: ReportTriggerFn | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.publish = publish_fn
        self.report_trigger_fn = report_trigger_fn
        self.tz = ZoneInfo(settings.tz)
        self._lock = threading.Lock()

        # Latest device telemetry state
        self.latest_env: dict[str, Any] = {}
        self.latest_sound: dict[str, Any] = {}
        self.latest_heartrate: dict[str, Any] = {}
        self.latest_gesture: dict[str, Any] = {}
        self.phone_docked: bool | None = None
        self.device_status: dict[str, str] = {}

        # Actuator virtual state
        self.curtain_state: str = "closed"
        self.lamp_on: bool = False
        self.lamp_level: int = 0
        self.morning_curtain_opened_date: str | None = None

        # Gesture hold / debounce state
        self._hold_gesture: str | None = None
        self._hold_started_at: float = 0.0
        self._hold_last_seen_at: float = 0.0
        self._gesture_cooldown_until: float = 0.0

        # Sound disturbance cooldown
        self._last_disturbance_at: float = 0.0

        # Recent command & event audit trail for /api/state
        self.recent_commands: deque[dict[str, Any]] = deque(maxlen=20)
        self.last_report: dict[str, Any] | None = None

    def _now_iso(self) -> str:
        return datetime.now(self.tz).isoformat(timespec="seconds")

    def is_dark(self) -> bool:
        light = self.latest_env.get("light")
        if light is None:
            return False
        if self.settings.light_dark_when_below:
            return float(light) < self.settings.light_dark_threshold
        return float(light) > self.settings.light_dark_threshold

    def is_morning_bright(self) -> bool:
        light = self.latest_env.get("light")
        if light is None:
            return False
        if self.settings.light_dark_when_below:
            return float(light) >= self.settings.light_morning_threshold
        return float(light) <= self.settings.light_morning_threshold

    def _emit_command(self, topic: str, payload: dict[str, Any], reason: str) -> None:
        self.publish(topic, payload, 1, False)
        self.recent_commands.appendleft(
            {
                "time": self._now_iso(),
                "topic": topic,
                "payload": payload,
                "reason": reason,
            }
        )
        logger.info("Published %s %s (reason=%s)", topic, payload, reason)

    def send_curtain_command(self, action: str, reason: str = "manual") -> dict[str, Any]:
        with self._lock:
            payload = {"action": action}
            if action == "open":
                self.curtain_state = "open"
            elif action == "close":
                self.curtain_state = "closed"
            elif action == "stop":
                self.curtain_state = "stopped"
            self._emit_command("bedroom/cmd/curtain", payload, reason)
            return payload

    def send_lamp_command(
        self,
        action: str,
        level: int | None = None,
        times: int | None = None,
        reason: str = "manual",
    ) -> dict[str, Any]:
        with self._lock:
            if action == "toggle":
                self.lamp_on = not self.lamp_on
                resolved_action = "on" if self.lamp_on else "off"
                resolved_level = 100 if self.lamp_on else 0
                self.lamp_level = resolved_level
                payload: dict[str, Any] = {"action": resolved_action, "level": resolved_level}
            else:
                payload = {"action": action}
                if level is not None:
                    payload["level"] = level
                if times is not None:
                    payload["times"] = times

                if action == "on":
                    self.lamp_on = True
                    self.lamp_level = level if level is not None else 100
                    payload.setdefault("level", self.lamp_level)
                elif action == "off":
                    self.lamp_on = False
                    self.lamp_level = 0
                    payload.setdefault("level", 0)
                elif action == "dim":
                    self.lamp_on = (level or 0) > 0
                    self.lamp_level = level if level is not None else 30
                    payload.setdefault("level", self.lamp_level)

            self._emit_command("bedroom/cmd/lamp", payload, reason)
            return payload

    def handle_message(self, topic: str, raw_payload: bytes) -> None:
        text = raw_payload.decode("utf-8", errors="replace").strip()

        if topic.startswith("bedroom/") and topic.endswith("/status"):
            parts = topic.split("/")
            if len(parts) == 3:
                device = parts[1]
                with self._lock:
                    self.device_status[device] = text
                logger.info("Device status updated: %s -> %s", device, text)
            return

        if topic == "bedroom/cmd/report":
            hours: int | None = None
            if text:
                try:
                    data = json.loads(text)
                    if isinstance(data, dict) and "hours" in data:
                        hours = int(data["hours"])
                except Exception:
                    pass
            if self.report_trigger_fn is not None:
                threading.Thread(
                    target=self.report_trigger_fn,
                    args=(hours,),
                    daemon=True,
                ).start()
            return

        try:
            payload = json.loads(text)
            if not isinstance(payload, dict):
                return
        except json.JSONDecodeError:
            logger.warning("Ignoring non-JSON payload on %s: %r", topic, text)
            return

        if topic == "bedroom/room/env":
            self._handle_env(payload)
        elif topic == "bedroom/room/gesture":
            self._handle_gesture(payload)
        elif topic == "bedroom/lamp/phone":
            self._handle_phone(payload)
        elif topic == "bedroom/lamp/sound":
            self._handle_sound(payload)
        elif topic == "bedroom/lamp/heartrate":
            self._handle_heartrate(payload)

    def _handle_env(self, payload: dict[str, Any]) -> None:
        now = datetime.now(self.tz)
        with self._lock:
            self.latest_env = {
                "temp": payload.get("temp"),
                "hum": payload.get("hum"),
                "light": payload.get("light"),
                "updated_at": self._now_iso(),
            }
            if (
                self.settings.auto_morning_curtain
                and self.settings.morning_window_start_hour <= now.hour < self.settings.morning_window_end_hour
                and self.curtain_state != "open"
                and self.is_morning_bright()
                and self.morning_curtain_opened_date != now.strftime("%Y-%m-%d")
            ):
                self.morning_curtain_opened_date = now.strftime("%Y-%m-%d")
                self.curtain_state = "open"
                self._emit_command(
                    "bedroom/cmd/curtain",
                    {"action": "open"},
                    reason="morning_auto_curtain",
                )

    _GESTURE_ALIASES: dict[str, str] = {
        "open_palm": "open_palm",
        "paper": "open_palm",
        "fist": "fist",
        "rock": "fist",
        "peace": "peace",
        "scissors": "peace",
        "point_up": "point_up",
    }

    def _handle_gesture(self, payload: dict[str, Any]) -> None:
        raw_gesture = str(payload.get("gesture", "")).strip().lower()
        gesture = self._GESTURE_ALIASES.get(raw_gesture, raw_gesture)
        conf = float(payload.get("conf", 1.0)) if payload.get("conf") is not None else 1.0
        fps = payload.get("fps")
        held_override = bool(payload.get("held", False))
        now = time.monotonic()

        with self._lock:
            self.latest_gesture = {
                "gesture": gesture,
                "conf": conf,
                "fps": fps,
                "updated_at": self._now_iso(),
            }

            if gesture not in ("open_palm", "fist", "point_up", "peace") or conf < self.settings.gesture_min_conf:
                self._hold_gesture = None
                return

            if now < self._gesture_cooldown_until:
                return

            if held_override or self.settings.gesture_hold_seconds <= 0:
                triggered = True
            else:
                if (
                    self._hold_gesture == gesture
                    and (now - self._hold_last_seen_at) <= self.settings.gesture_max_gap_seconds
                ):
                    self._hold_last_seen_at = now
                else:
                    self._hold_gesture = gesture
                    self._hold_started_at = now
                    self._hold_last_seen_at = now

                triggered = (now - self._hold_started_at) >= self.settings.gesture_hold_seconds

            if not triggered:
                return

            self._hold_gesture = None
            self._gesture_cooldown_until = now + self.settings.gesture_cooldown_seconds

            if gesture == "open_palm":
                self.curtain_state = "open"
                self._emit_command("bedroom/cmd/curtain", {"action": "open"}, reason="gesture:open_palm")
            elif gesture == "fist":
                self.curtain_state = "closed"
                self._emit_command("bedroom/cmd/curtain", {"action": "close"}, reason="gesture:fist")
            elif gesture == "peace":
                self.curtain_state = "stopped"
                self._emit_command("bedroom/cmd/curtain", {"action": "stop"}, reason="gesture:peace")
            elif gesture == "point_up":
                self.lamp_on = not self.lamp_on
                action = "on" if self.lamp_on else "off"
                self.lamp_level = 100 if self.lamp_on else 0
                self._emit_command(
                    "bedroom/cmd/lamp",
                    {"action": action, "level": self.lamp_level},
                    reason="gesture:point_up",
                )

    def _handle_phone(self, payload: dict[str, Any]) -> None:
        if "docked" not in payload:
            return
        new_docked = bool(payload["docked"])
        trigger_warning = False

        with self._lock:
            prev_docked = self.phone_docked
            self.phone_docked = new_docked
            if prev_docked is True and new_docked is False and self.is_dark():
                trigger_warning = True
                self._emit_command(
                    "bedroom/cmd/lamp",
                    {"action": "blink", "times": 3, "level": 30},
                    reason="bedtime_phone_pickup",
                )

        if trigger_warning:
            try:
                self.store.write_sleep_event(event_type="phone_pickup", device="lamp")
                logger.info("Logged sleep_event type=phone_pickup")
            except Exception as exc:
                logger.error("Failed to write phone_pickup event: %s", exc)

    def _handle_sound(self, payload: dict[str, Any]) -> None:
        level = float(payload.get("level", 0.0))
        peak = int(payload.get("peak", 0))
        now = time.monotonic()
        log_disturbance = False

        with self._lock:
            self.latest_sound = {
                "level": level,
                "peak": peak,
                "updated_at": self._now_iso(),
            }
            if (
                self.is_dark()
                and (level >= self.settings.sound_disturbance_threshold or peak >= 1)
                and (now - self._last_disturbance_at) >= self.settings.sound_disturbance_cooldown_seconds
            ):
                self._last_disturbance_at = now
                log_disturbance = True

        if log_disturbance:
            try:
                self.store.write_sleep_event(
                    event_type="disturbance",
                    device="lamp",
                    level=level,
                )
                logger.info("Logged sleep_event type=disturbance level=%.1f", level)
            except Exception as exc:
                logger.error("Failed to write disturbance event: %s", exc)

    def _handle_heartrate(self, payload: dict[str, Any]) -> None:
        if "bpm" not in payload:
            return
        with self._lock:
            self.latest_heartrate = {
                "bpm": float(payload["bpm"]),
                "updated_at": self._now_iso(),
            }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "is_dark": self.is_dark(),
                "device_status": dict(self.device_status),
                "latest_env": dict(self.latest_env),
                "latest_sound": dict(self.latest_sound),
                "latest_heartrate": dict(self.latest_heartrate),
                "latest_gesture": dict(self.latest_gesture),
                "phone_docked": self.phone_docked,
                "curtain_state": self.curtain_state,
                "lamp_state": {"on": self.lamp_on, "level": self.lamp_level},
                "recent_commands": list(self.recent_commands),
                "last_report": self.last_report,
            }
