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

    # Raspberry Pi 5 Gateway (default camera stream host; auto-updated if Pi publishes bedroom/room/info)
    pi_host: str = os.getenv("PI_HOST", "192.168.137.234").strip()
    pi_port: int = _as_int("PI_PORT", 5000)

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

    # Light (ESP32-S3 LDR 0..100%) & Sound (Pi 5 TK0862 triggers / 0..100%) thresholds
    light_dark_threshold: float = _as_float("LIGHT_DARK_THRESHOLD", 25.0)
    light_dark_when_below: bool = _as_bool("LIGHT_DARK_WHEN_BELOW", True)
    sound_disturbance_threshold: float = _as_float("SOUND_DISTURBANCE_THRESHOLD", 15.0)
    sound_disturbance_triggers: int = _as_int("SOUND_DISTURBANCE_TRIGGERS", 3)
    sound_disturbance_cooldown_seconds: float = _as_float(
        "SOUND_DISTURBANCE_COOLDOWN_SECONDS", 30.0
    )

    # Gesture hold, cooldown & continuous RGB hand-roll dial rate limit
    gesture_hold_seconds: float = _as_float("GESTURE_HOLD_SECONDS", 3.0)
    gesture_max_gap_seconds: float = _as_float("GESTURE_MAX_GAP_SECONDS", 0.8)
    gesture_cooldown_seconds: float = _as_float("GESTURE_COOLDOWN_SECONDS", 2.0)
    gesture_min_conf: float = _as_float("GESTURE_MIN_CONF", 0.75)
    rgb_dial_min_interval_seconds: float = _as_float("RGB_DIAL_MIN_INTERVAL_SECONDS", 0.15)

    # Alarm Clock (ESP32-S3 Active Buzzer + thumbs_up Snooze)
    alarm_enabled: bool = _as_bool("ALARM_ENABLED", True)
    alarm_hour: int = _as_int("ALARM_HOUR", 7)
    alarm_minute: int = _as_int("ALARM_MINUTE", 0)
    alarm_snooze_minutes: int = _as_int("ALARM_SNOOZE_MINUTES", 5)
    alarm_max_snoozes: int = _as_int("ALARM_MAX_SNOOZES", 6)
    alarm_auto_stop_seconds: int = _as_int("ALARM_AUTO_STOP_SECONDS", 300)
    alarm_config_path: str = os.getenv("ALARM_CONFIG_PATH", "/app/data/alarm_config.json")

    # Nightly AI Sleep Report schedule
    report_cron_hour: int = _as_int("REPORT_CRON_HOUR", 7)
    report_cron_minute: int = _as_int("REPORT_CRON_MINUTE", 0)
    report_window_hours: int = _as_int("REPORT_WINDOW_HOURS", 12)
