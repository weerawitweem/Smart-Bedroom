import os
from dataclasses import dataclass


def _as_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _as_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _as_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


@dataclass(frozen=True)
class Settings:
    tz: str = os.getenv("TZ", "Asia/Bangkok")

    # MQTT
    mqtt_host: str = os.getenv("MQTT_HOST", "mosquitto")
    mqtt_port: int = _as_int("MQTT_PORT", 1883)

    # InfluxDB 2.x
    influxdb_url: str = os.getenv("INFLUXDB_URL", "http://influxdb:8086")
    influxdb_token: str = os.getenv("INFLUXDB_TOKEN", "smart-bedroom-super-secret-token")
    influxdb_org: str = os.getenv("INFLUXDB_ORG", "smart-bedroom")
    influxdb_bucket: str = os.getenv("INFLUXDB_BUCKET", "bedroom_raw")

    # Google Gemini AI
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv(
        "GEMINI_MODEL", "gemini-3.8-flash,gemini-3.7-flash,gemini-3.5-flash-lite"
    ).strip()
    ai_mock_mode: bool = _as_bool("AI_MOCK_MODE", False)

    # Light & Sound thresholds
    light_dark_threshold: float = _as_float("LIGHT_DARK_THRESHOLD", 150.0)
    light_dark_when_below: bool = _as_bool("LIGHT_DARK_WHEN_BELOW", True)
    light_morning_threshold: float = _as_float("LIGHT_MORNING_THRESHOLD", 400.0)
    sound_disturbance_threshold: float = _as_float("SOUND_DISTURBANCE_THRESHOLD", 700.0)
    sound_disturbance_cooldown_seconds: float = _as_float(
        "SOUND_DISTURBANCE_COOLDOWN_SECONDS", 30.0
    )

    # Gesture hold & cooldown
    gesture_hold_seconds: float = _as_float("GESTURE_HOLD_SECONDS", 1.0)
    gesture_max_gap_seconds: float = _as_float("GESTURE_MAX_GAP_SECONDS", 0.8)
    gesture_cooldown_seconds: float = _as_float("GESTURE_COOLDOWN_SECONDS", 2.0)
    gesture_min_conf: float = _as_float("GESTURE_MIN_CONF", 0.75)

    # Morning auto-curtain
    auto_morning_curtain: bool = _as_bool("AUTO_MORNING_CURTAIN", True)
    morning_window_start_hour: int = _as_int("MORNING_WINDOW_START_HOUR", 6)
    morning_window_end_hour: int = _as_int("MORNING_WINDOW_END_HOUR", 9)

    # Nightly AI Sleep Report schedule
    report_cron_hour: int = _as_int("REPORT_CRON_HOUR", 7)
    report_cron_minute: int = _as_int("REPORT_CRON_MINUTE", 0)
    report_window_hours: int = _as_int("REPORT_WINDOW_HOURS", 12)
