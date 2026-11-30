from __future__ import annotations

import colorsys
import json
import logging
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app.config import Settings
from app.influx_store import InfluxStore

logger = logging.getLogger(__name__)

PublishFn = Callable[[str, dict[str, Any], int, bool], None]
ReportTriggerFn = Callable[[int | None], None]


def hue_to_rgb(hue_deg: float) -> tuple[int, int, int]:
    """Convert HSV hue (0..360) to full-saturation RGB (0..255)."""
    h = (hue_deg % 360.0) / 360.0
    r, g, b = colorsys.hsv_to_rgb(h, 1.0, 1.0)
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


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
        self.latest_env: dict[str, Any] = {}     # SHT31 (Pi 5): temp, hum
        self.latest_light: dict[str, Any] = {}   # LDR (ESP32-S3): light (0..100%), raw, dark_do
        self.latest_sound: dict[str, Any] = {}   # TK0862 (Pi 5): triggers, level, peak
        self.latest_heartrate: dict[str, Any] = {}  # KY-039 (ESP32-S3): bpm
        self.latest_gesture: dict[str, Any] = {} # Pi Camera + MediaPipe
        self.phone_docked: bool | None = None
        self.phone_distance_cm: float | None = None
        self.device_status: dict[str, str] = {}
        self.pi_info: dict[str, Any] = (
            {
                "ip": settings.pi_host,
                "port": settings.pi_port,
                "stream_url": f"http://{settings.pi_host}:{settings.pi_port}/video_feed",
                "ui_url": f"http://{settings.pi_host}:{settings.pi_port}/",
                "source": "config",
            }
            if settings.pi_host
            else {}
        )

        # Actuator state (synchronized closed-loop via ESP32 reported bedroom/lamp/state + seq)
        self.curtain_state: str = "closed"
        self.lamp_on: bool = False
        self.lamp_level: int = 0
        self.lamp_hue: int | None = None
        self.lamp_rgb: tuple[int, int, int] = (255, 210, 140)
        self._lamp_cmd_seq: int = 0
        self._lamp_cmd_sent_at: float = 0.0
        self.lamp_reported_seq: int = 0
        self.lamp_state_synced: bool = False

        # Alarm Clock state (Active Buzzer + thumbs_up Snooze)
        self.alarm_enabled: bool = settings.alarm_enabled
        self.alarm_hour: int = settings.alarm_hour
        self.alarm_minute: int = settings.alarm_minute
        self.alarm_snooze_minutes: int = settings.alarm_snooze_minutes
        self.alarm_state: str = "idle"  # idle | ringing | snoozed
        self.alarm_snooze_count: int = 0
        self.alarm_snooze_until: datetime | None = None
        self._alarm_timer: threading.Timer | None = None
        self._alarm_auto_stop_timer: threading.Timer | None = None
        self._load_alarm_config()

        # Gesture hold / debounce / RGB dial state
        self._hold_gesture: str | None = None
        self._hold_started_at: float = 0.0
        self._hold_last_seen_at: float = 0.0
        self._gesture_cooldown_until: float = 0.0
        self._last_rgb_dial_at: float = 0.0

        # Sound disturbance cooldown
        self._last_disturbance_at: float = 0.0

        # Recent command & event audit trail for /api/state
        self.recent_commands: deque[dict[str, Any]] = deque(maxlen=25)
        self.last_report: dict[str, Any] | None = None

    def close(self) -> None:
        with self._lock:
            self._cancel_alarm_timers_locked()

    def _now_iso(self) -> str:
        return datetime.now(self.tz).isoformat(timespec="seconds")

    def _current_light_value(self) -> float | None:
        val = self.latest_light.get("light")
        if val is None:
            val = self.latest_env.get("light")
        return float(val) if val is not None else None

    def is_dark(self) -> bool:
        light = self._current_light_value()
        if light is None:
            return False
        if self.settings.light_dark_when_below:
            return light < self.settings.light_dark_threshold
        return light > self.settings.light_dark_threshold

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

    def _cancel_alarm_timers_locked(self) -> None:
        if self._alarm_timer is not None:
            self._alarm_timer.cancel()
            self._alarm_timer = None
        if self._alarm_auto_stop_timer is not None:
            self._alarm_auto_stop_timer.cancel()
            self._alarm_auto_stop_timer = None

    # =========================================================================
    # Curtain & RGB Lamp Commands
    # =========================================================================
    def send_curtain_command(
        self,
        action: str,
        degrees: float | None = None,
        reason: str = "manual",
    ) -> dict[str, Any]:
        with self._lock:
            payload: dict[str, Any] = {"action": action}
            if degrees is not None:
                payload["degrees"] = float(degrees)
            if action == "open":
                self.curtain_state = "open"
            elif action == "close":
                self.curtain_state = "closed"
            elif action == "stop":
                self.curtain_state = "stopped"
            elif action in ("set_angle", "jog"):
                self.curtain_state = "custom"
            self._emit_command("bedroom/cmd/curtain", payload, reason)
            return payload

    def _emit_lamp_command_locked(self, payload: dict[str, Any], reason: str) -> dict[str, Any]:
        self._lamp_cmd_seq += 1
        self._lamp_cmd_sent_at = time.monotonic()
        enriched = dict(payload)
        enriched["seq"] = self._lamp_cmd_seq
        self._emit_command("bedroom/cmd/lamp", enriched, reason)
        return enriched

    def send_lamp_command(
        self,
        action: str,
        level: int | None = None,
        times: int | None = None,
        hue: int | None = None,
        r: int | None = None,
        g: int | None = None,
        b: int | None = None,
        reason: str = "manual",
    ) -> dict[str, Any]:
        with self._lock:
            if action == "toggle":
                self.lamp_on = not self.lamp_on
                resolved_action = "on" if self.lamp_on else "off"
                resolved_level = (self.lamp_level if self.lamp_level > 0 else 100) if self.lamp_on else 0
                self.lamp_level = resolved_level
                payload: dict[str, Any] = {"action": resolved_action, "level": resolved_level}
                if self.lamp_on:
                    payload.update({"r": self.lamp_rgb[0], "g": self.lamp_rgb[1], "b": self.lamp_rgb[2]})
                    if self.lamp_hue is not None:
                        payload["hue"] = self.lamp_hue
            elif action == "color":
                if r is not None and g is not None and b is not None:
                    rgb = (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))
                else:
                    h_val = (int(hue) if hue is not None else (self.lamp_hue or 0)) % 360
                    self.lamp_hue = h_val
                    rgb = hue_to_rgb(h_val)
                self.lamp_rgb = rgb
                if hue is not None:
                    self.lamp_hue = int(hue) % 360
                self.lamp_on = True
                self.lamp_level = level if level is not None else (self.lamp_level if self.lamp_level > 0 else 100)
                payload = {
                    "action": "color",
                    "r": rgb[0],
                    "g": rgb[1],
                    "b": rgb[2],
                    "level": self.lamp_level,
                }
                if self.lamp_hue is not None:
                    payload["hue"] = self.lamp_hue
            else:
                payload = {"action": action}
                if level is not None:
                    payload["level"] = level
                if times is not None:
                    payload["times"] = times
                if r is not None and g is not None and b is not None:
                    payload.update({"r": int(r), "g": int(g), "b": int(b)})
                elif hue is not None:
                    cr, cg, cb = hue_to_rgb(int(hue) % 360)
                    payload.update({"hue": int(hue) % 360, "r": cr, "g": cg, "b": cb})

                if action == "on":
                    self.lamp_on = True
                    self.lamp_level = level if level is not None else (self.lamp_level if self.lamp_level > 0 else 100)
                    payload.setdefault("level", self.lamp_level)
                elif action == "off":
                    self.lamp_on = False
                    self.lamp_level = 0
                    payload.setdefault("level", 0)
                elif action == "dim":
                    self.lamp_level = level if level is not None else 30
                    self.lamp_on = self.lamp_level > 0
                    payload.setdefault("level", self.lamp_level)

            return self._emit_lamp_command_locked(payload, reason)

    # =========================================================================
    # Alarm Clock & Snooze State Machine (Active Buzzer + thumbs_up Gesture)
    # =========================================================================
    def _log_event_async(self, event_type: str, device: str = "lamp", level: float | None = None) -> None:
        try:
            self.store.write_sleep_event(event_type=event_type, device=device, level=level)
        except Exception as exc:
            logger.error("Failed to write sleep_event type=%s: %s", event_type, exc)

    def _on_snooze_expired(self) -> None:
        logger.info("Alarm snooze timer expired — re-ringing buzzer!")
        self.trigger_alarm(reason="snooze_expired", reset_snooze_count=False)

    def _on_alarm_auto_stop(self) -> None:
        logger.info("Alarm auto-stop timeout reached — silencing buzzer.")
        self.stop_alarm(reason="auto_timeout")

    def trigger_alarm(self, reason: str = "schedule", reset_snooze_count: bool = True) -> dict[str, Any]:
        with self._lock:
            self._cancel_alarm_timers_locked()
            self.alarm_state = "ringing"
            self.alarm_snooze_until = None
            if reset_snooze_count:
                self.alarm_snooze_count = 0

            payload = {"action": "ring"}
            self._emit_command("bedroom/cmd/alarm", payload, reason)

            if self.settings.alarm_auto_stop_seconds > 0:
                self._alarm_auto_stop_timer = threading.Timer(
                    float(self.settings.alarm_auto_stop_seconds),
                    self._on_alarm_auto_stop,
                )
                self._alarm_auto_stop_timer.daemon = True
                self._alarm_auto_stop_timer.start()

            st = self._alarm_state_locked()

        self._log_event_async("alarm_ring", device="lamp")
        return st

    def snooze_alarm(self, minutes: int | None = None, reason: str = "manual") -> dict[str, Any]:
        add_min = max(1, int(minutes if minutes is not None else self.alarm_snooze_minutes))
        log_snooze = False

        with self._lock:
            if self.alarm_state not in ("ringing", "snoozed"):
                logger.info("Ignored alarm snooze (%s): alarm is idle", reason)
                return self._alarm_state_locked()

            if self.alarm_snooze_count >= self.settings.alarm_max_snoozes:
                logger.warning("Max snooze limit (%d) reached; ignoring extra snooze", self.settings.alarm_max_snoozes)
                return self._alarm_state_locked()

            now = datetime.now(self.tz)
            if self.alarm_state == "snoozed" and self.alarm_snooze_until is not None and self.alarm_snooze_until > now:
                # Stack additional time onto existing snooze!
                new_target = self.alarm_snooze_until + timedelta(minutes=add_min)
            else:
                new_target = now + timedelta(minutes=add_min)

            self._cancel_alarm_timers_locked()
            self.alarm_state = "snoozed"
            self.alarm_snooze_count += 1
            self.alarm_snooze_until = new_target
            delay_seconds = max(1.0, (new_target - now).total_seconds())
            total_minutes = int(round(delay_seconds / 60.0))

            self._alarm_timer = threading.Timer(delay_seconds, self._on_snooze_expired)
            self._alarm_timer.daemon = True
            self._alarm_timer.start()

            payload = {
                "action": "snooze",
                "minutes": add_min,
                "total_minutes": total_minutes,
                "remaining_seconds": int(round(delay_seconds)),
                "snooze_count": self.alarm_snooze_count,
            }
            self._emit_command("bedroom/cmd/alarm", payload, reason)
            log_snooze = True
            st = self._alarm_state_locked()

        if log_snooze:
            self._log_event_async("alarm_snooze", device="lamp", level=float(add_min))
        return st

    def stop_alarm(self, reason: str = "manual") -> dict[str, Any]:
        was_active = False
        with self._lock:
            was_active = self.alarm_state in ("ringing", "snoozed")
            self._cancel_alarm_timers_locked()
            self.alarm_state = "idle"
            self.alarm_snooze_until = None
            self._emit_command("bedroom/cmd/alarm", {"action": "stop"}, reason)
            st = self._alarm_state_locked()

        if was_active:
            self._log_event_async("alarm_stop", device="lamp")
        return st

    def send_alarm_command(
        self,
        action: str,
        minutes: int | None = None,
        times: int | None = None,
        reason: str = "manual",
    ) -> dict[str, Any]:
        action = action.strip().lower()
        if action == "ring":
            return self.trigger_alarm(reason=reason)
        if action == "snooze":
            return self.snooze_alarm(minutes=minutes, reason=reason)
        if action == "stop":
            return self.stop_alarm(reason=reason)
        with self._lock:
            payload: dict[str, Any] = {"action": action}
            if times is not None:
                payload["times"] = int(times)
            self._emit_command("bedroom/cmd/alarm", payload, reason)
            return payload

    def _load_alarm_config(self) -> None:
        cfg_path = (self.settings.alarm_config_path or "").strip()
        if not cfg_path:
            return
        path = Path(cfg_path)
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if "enabled" in data:
                self.alarm_enabled = bool(data["enabled"])
            if "hour" in data:
                self.alarm_hour = max(0, min(23, int(data["hour"])))
            if "minute" in data:
                self.alarm_minute = max(0, min(59, int(data["minute"])))
            if "snooze_minutes" in data:
                self.alarm_snooze_minutes = max(1, min(60, int(data["snooze_minutes"])))
            logger.info(
                "Loaded persisted alarm config from %s: enabled=%s %02d:%02d snooze=%dm",
                path,
                self.alarm_enabled,
                self.alarm_hour,
                self.alarm_minute,
                self.alarm_snooze_minutes,
            )
        except Exception as exc:
            logger.warning("Could not load persisted alarm config from %s: %s", path, exc)

    def _save_alarm_config_locked(self) -> None:
        cfg_path = (self.settings.alarm_config_path or "").strip()
        if not cfg_path:
            return
        path = Path(cfg_path)
        payload = {
            "enabled": self.alarm_enabled,
            "hour": self.alarm_hour,
            "minute": self.alarm_minute,
            "snooze_minutes": self.alarm_snooze_minutes,
            "updated_at": self._now_iso(),
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp_path.replace(path)
            logger.info("Saved alarm config to %s", path)
        except Exception as exc:
            logger.warning("Could not persist alarm config to %s: %s", path, exc)

    def configure_alarm(
        self,
        enabled: bool,
        hour: int,
        minute: int,
        snooze_minutes: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.alarm_enabled = bool(enabled)
            self.alarm_hour = max(0, min(23, int(hour)))
            self.alarm_minute = max(0, min(59, int(minute)))
            if snooze_minutes is not None:
                self.alarm_snooze_minutes = max(1, min(60, int(snooze_minutes)))
            self._save_alarm_config_locked()
            return self._alarm_state_locked()

    def _alarm_state_locked(self) -> dict[str, Any]:
        now = datetime.now(self.tz)
        snooze_rem: int | None = None
        if self.alarm_state == "snoozed" and self.alarm_snooze_until is not None:
            snooze_rem = max(0, int(round((self.alarm_snooze_until - now).total_seconds())))
        return {
            "enabled": self.alarm_enabled,
            "time": f"{self.alarm_hour:02d}:{self.alarm_minute:02d}",
            "hour": self.alarm_hour,
            "minute": self.alarm_minute,
            "snooze_minutes": self.alarm_snooze_minutes,
            "state": self.alarm_state,
            "snooze_count": self.alarm_snooze_count,
            "snooze_until": self.alarm_snooze_until.isoformat(timespec="seconds") if self.alarm_snooze_until else None,
            "snooze_remaining_seconds": snooze_rem,
            "server_time": now.strftime("%H:%M:%S"),
        }

    def alarm_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._alarm_state_locked()

    # =========================================================================
    # Incoming MQTT Telemetry Router
    # =========================================================================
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
        elif topic == "bedroom/room/sound":
            self._handle_sound(payload)
        elif topic == "bedroom/room/gesture":
            self._handle_gesture(payload)
        elif topic == "bedroom/room/info":
            self._handle_pi_info(payload)
        elif topic == "bedroom/lamp/light":
            self._handle_light(payload)
        elif topic == "bedroom/lamp/phone":
            self._handle_phone(payload)
        elif topic == "bedroom/lamp/heartrate":
            self._handle_heartrate(payload)
        elif topic == "bedroom/lamp/state":
            self._handle_lamp_state(payload)
        elif topic == "bedroom/cmd/alarm_control":
            self._handle_alarm_control(payload)

    def _handle_pi_info(self, payload: dict[str, Any]) -> None:
        ip = str(payload.get("ip", "")).strip()
        if not ip:
            return
        port = int(payload.get("port", 5000))
        with self._lock:
            self.pi_info = {
                "ip": ip,
                "port": port,
                "stream_url": str(payload.get("stream_url") or f"http://{ip}:{port}/video_feed"),
                "ui_url": str(payload.get("ui_url") or f"http://{ip}:{port}/"),
                "updated_at": self._now_iso(),
            }
        logger.info("Updated Pi 5 gateway info: %s:%d", ip, port)

    def _handle_alarm_control(self, payload: dict[str, Any]) -> None:
        action = str(payload.get("action", "")).strip().lower()
        if action in ("trigger", "ring"):
            self.trigger_alarm(reason="mqtt_control")
        elif action == "snooze":
            mins = payload.get("minutes")
            self.snooze_alarm(minutes=int(mins) if mins is not None else None, reason="mqtt_control")
        elif action == "stop":
            self.stop_alarm(reason="mqtt_control")

    def _handle_env(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self.latest_env = {
                "temp": payload.get("temp"),
                "hum": payload.get("hum"),
                "updated_at": self._now_iso(),
            }
            if "light" in payload:
                self.latest_env["light"] = payload.get("light")

    def _handle_light(self, payload: dict[str, Any]) -> None:
        if "light" not in payload:
            return
        with self._lock:
            self.latest_light = {
                "light": float(payload["light"]),
                "raw": payload.get("raw"),
                "dark_do": payload.get("dark_do"),
                "updated_at": self._now_iso(),
            }

    _GESTURE_ALIASES: dict[str, str] = {
        "fist": "fist",
        "rock": "fist",
        "peace": "peace",
        "scissors": "peace",
        "point_up": "point_up",
        "thumbs_up": "thumbs_up",
        "snooze": "thumbs_up",
        "rgb_dial": "rgb_dial",
    }

    # Single-hand gestures only:
    # - 'open_palm' alone is NOT a command; it unlocks 'rgb_dial' on Pi after a 3s hold.
    # - Curtain stop gesture & 2-hand gestures are removed.
    _VALID_GESTURES = (
        "peace",
        "fist",
        "point_up",
        "thumbs_up",
        "rgb_dial",
    )

    def _handle_gesture(self, payload: dict[str, Any]) -> None:
        raw_gesture = str(payload.get("gesture", "")).strip().lower()
        gesture = self._GESTURE_ALIASES.get(raw_gesture, raw_gesture)
        conf = float(payload.get("conf", 1.0)) if payload.get("conf") is not None else 1.0
        fps = payload.get("fps")
        hands = int(payload.get("hands", 1))
        held_override = bool(payload.get("held", False))
        now = time.monotonic()

        # Continuous Hand-Roll RGB Color Dial (real-time, bypasses 1s discrete hold)
        if gesture == "rgb_dial":
            hue_raw = payload.get("hue")
            angle_raw = payload.get("angle")
            with self._lock:
                self.latest_gesture = {
                    "gesture": gesture,
                    "conf": conf,
                    "fps": fps,
                    "hands": hands,
                    "hue": hue_raw,
                    "angle": angle_raw,
                    "updated_at": self._now_iso(),
                }
                self._hold_gesture = None
                if conf < self.settings.gesture_min_conf or hue_raw is None:
                    return
                if (now - self._last_rgb_dial_at) < self.settings.rgb_dial_min_interval_seconds:
                    return
                self._last_rgb_dial_at = now

                hue = int(round(float(hue_raw))) % 360
                r, g, b = hue_to_rgb(hue)
                self.lamp_on = True
                self.lamp_hue = hue
                self.lamp_rgb = (r, g, b)
                if self.lamp_level <= 0:
                    self.lamp_level = 100
                self._emit_lamp_command_locked(
                    {
                        "action": "color",
                        "hue": hue,
                        "r": r,
                        "g": g,
                        "b": b,
                        "level": self.lamp_level,
                    },
                    reason="gesture:rgb_dial",
                )
            return

        # Discrete gestures (require hold duration + cooldown)
        action_after_lock: str | None = None
        with self._lock:
            self.latest_gesture = {
                "gesture": gesture,
                "conf": conf,
                "fps": fps,
                "hands": hands,
                "updated_at": self._now_iso(),
            }

            if gesture not in self._VALID_GESTURES or conf < self.settings.gesture_min_conf:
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

            if gesture == "thumbs_up":
                action_after_lock = "snooze_alarm"
            elif gesture == "fist" and self.alarm_state == "ringing":
                action_after_lock = "stop_alarm"
            elif gesture == "peace":
                self.curtain_state = "open"
                self._emit_command("bedroom/cmd/curtain", {"action": "open"}, reason="gesture:peace")
            elif gesture == "fist":
                self.curtain_state = "closed"
                self._emit_command("bedroom/cmd/curtain", {"action": "close"}, reason="gesture:fist")
            elif gesture == "point_up":
                self.lamp_on = not self.lamp_on
                action = "on" if self.lamp_on else "off"
                self.lamp_level = (self.lamp_level if self.lamp_level > 0 else 100) if self.lamp_on else 0
                lamp_payload: dict[str, Any] = {"action": action, "level": self.lamp_level}
                if self.lamp_on:
                    lamp_payload.update({"r": self.lamp_rgb[0], "g": self.lamp_rgb[1], "b": self.lamp_rgb[2]})
                    if self.lamp_hue is not None:
                        lamp_payload["hue"] = self.lamp_hue
                self._emit_lamp_command_locked(lamp_payload, reason="gesture:point_up")

        # Execute alarm transitions outside the lock to avoid re-entrant locking
        if action_after_lock == "snooze_alarm":
            self.snooze_alarm(reason="gesture:thumbs_up")
        elif action_after_lock == "stop_alarm":
            self.stop_alarm(reason="gesture:fist_stop_alarm")

    def _handle_phone(self, payload: dict[str, Any]) -> None:
        if "docked" not in payload:
            return
        new_docked = bool(payload["docked"])
        dist_cm = payload.get("distance_cm")
        trigger_warning = False

        with self._lock:
            prev_docked = self.phone_docked
            self.phone_docked = new_docked
            if dist_cm is not None:
                self.phone_distance_cm = float(dist_cm)
            if prev_docked is True and new_docked is False:
                trigger_warning = True
                # Non-destructive blink overlay: ESP32 restores true lamp state afterwards
                self._emit_lamp_command_locked(
                    {"action": "blink", "times": 3, "level": 60, "r": 255, "g": 40, "b": 0},
                    reason="phone_pickup",
                )

        if trigger_warning:
            self._log_event_async("phone_pickup", device="lamp")
            logger.info("Logged sleep_event type=phone_pickup")

    def _handle_sound(self, payload: dict[str, Any]) -> None:
        triggers = int(payload.get("triggers", 0))
        level = float(payload.get("level", min(100, triggers * 5)))
        peak = int(payload.get("peak", 1 if triggers >= self.settings.sound_disturbance_triggers else 0))
        now = time.monotonic()
        log_disturbance = False

        with self._lock:
            self.latest_sound = {
                "triggers": triggers,
                "level": level,
                "peak": peak,
                "detected": bool(payload.get("detected", peak >= 1)),
                "updated_at": self._now_iso(),
            }
            is_disturbing = (
                triggers >= self.settings.sound_disturbance_triggers
                or level >= self.settings.sound_disturbance_threshold
                or peak >= 1
            )
            if (
                is_disturbing
                and (now - self._last_disturbance_at) >= self.settings.sound_disturbance_cooldown_seconds
            ):
                self._last_disturbance_at = now
                log_disturbance = True

        if log_disturbance:
            self._log_event_async("disturbance", device="pi", level=level)
            logger.info("Logged sleep_event type=disturbance level=%.1f triggers=%d", level, triggers)

    def _handle_heartrate(self, payload: dict[str, Any]) -> None:
        if "bpm" not in payload:
            return
        with self._lock:
            self.latest_heartrate = {
                "bpm": float(payload["bpm"]),
                "updated_at": self._now_iso(),
            }

    def _handle_lamp_state(self, payload: dict[str, Any]) -> None:
        """Sync authoritative physical RGB LED state reported by ESP32 (closed-loop shadow).

        Ignores stale in-flight reports (reported_seq < latest_cmd_seq) for 2s so network
        latency cannot overwrite a newly-sent command; always accepts seq == 0 (ESP32 reboot).
        """
        if "on" not in payload:
            return
        reported_seq = int(payload.get("seq", 0))
        now = time.monotonic()

        with self._lock:
            is_reboot = reported_seq == 0
            in_flight_stale = (
                not is_reboot
                and self._lamp_cmd_seq > 0
                and reported_seq < self._lamp_cmd_seq
                and (now - self._lamp_cmd_sent_at) < 2.0
            )
            if in_flight_stale:
                logger.debug(
                    "Ignoring stale bedroom/lamp/state seq=%d (awaiting seq=%d)",
                    reported_seq,
                    self._lamp_cmd_seq,
                )
                return

            self.lamp_on = bool(payload["on"])
            if "level" in payload and payload["level"] is not None:
                self.lamp_level = max(0, min(100, int(payload["level"])))
            if "hue" in payload and payload["hue"] is not None and int(payload["hue"]) >= 0:
                self.lamp_hue = int(payload["hue"]) % 360
            if all(k in payload and payload[k] is not None for k in ("r", "g", "b")):
                self.lamp_rgb = (
                    max(0, min(255, int(payload["r"]))),
                    max(0, min(255, int(payload["g"]))),
                    max(0, min(255, int(payload["b"]))),
                )
            self.lamp_reported_seq = reported_seq
            self.lamp_state_synced = True
            logger.info(
                "Synced physical lamp state from ESP32: on=%s level=%d%% seq=%d%s",
                self.lamp_on,
                self.lamp_level,
                reported_seq,
                " (reboot resync)" if is_reboot else "",
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "server_time": datetime.now(self.tz).strftime("%H:%M:%S"),
                "is_dark": self.is_dark(),
                "device_status": dict(self.device_status),
                "pi_info": dict(self.pi_info),
                "latest_env": dict(self.latest_env),
                "latest_light": dict(self.latest_light),
                "latest_sound": dict(self.latest_sound),
                "latest_heartrate": dict(self.latest_heartrate),
                "latest_gesture": dict(self.latest_gesture),
                "phone_docked": self.phone_docked,
                "phone_distance_cm": self.phone_distance_cm,
                "curtain_state": self.curtain_state,
                "lamp_state": {
                    "on": self.lamp_on,
                    "level": self.lamp_level,
                    "hue": self.lamp_hue,
                    "rgb": list(self.lamp_rgb),
                    "synced": self.lamp_state_synced,
                    "cmd_seq": self._lamp_cmd_seq,
                    "reported_seq": self.lamp_reported_seq,
                },
                "alarm_state": self._alarm_state_locked(),
                "recent_commands": list(self.recent_commands),
                "last_report": self.last_report,
            }
