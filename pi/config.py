from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class PiConfig:
    # MQTT Broker (Windows Mobile Hotspot host IP by default)
    broker_host: str = os.getenv("MQTT_HOST", "192.168.137.1")
    broker_port: int = int(os.getenv("MQTT_PORT", "1883"))

    # Camera & MediaPipe Hands
    camera_width: int = int(os.getenv("CAM_WIDTH", "320"))
    camera_height: int = int(os.getenv("CAM_HEIGHT", "240"))
    camera_flip: bool = True
    use_usb_camera: bool = False
    usb_camera_index: int = 0
    model_path: str = os.getenv("HAND_MODEL_PATH", "hand_landmarker.task")
    num_hands: int = int(os.getenv("NUM_HANDS", "1"))  # Single-hand gestures only
    min_detection_conf: float = 0.4
    min_tracking_conf: float = 0.5
    gesture_publish_interval: float = 0.25  # seconds (4 Hz while hand detected)
    gesture_hold_seconds: float = float(os.getenv("GESTURE_HOLD_SECONDS", "3.0"))  # HUD progress bar & RGB unlock hold

    # Hand-Roll RGB Color Dial Tuning (Hold open_palm >= 3.0s to unlock, then roll left -> right)
    rgb_unlock_hold_seconds: float = float(os.getenv("RGB_UNLOCK_HOLD_SECONDS", "3.0"))
    rgb_roll_min_deg: float = float(os.getenv("RGB_ROLL_MIN_DEG", "-65.0"))
    rgb_roll_max_deg: float = float(os.getenv("RGB_ROLL_MAX_DEG", "115.0"))
    rgb_dial_publish_interval: float = float(os.getenv("RGB_DIAL_INTERVAL", "0.18"))
    rgb_dial_latch_timeout: float = float(os.getenv("RGB_DIAL_LATCH_TIMEOUT", "1.0"))

    # Sensors (Pi 5 native — no ADS1115 required!)
    enable_sensors: bool = True
    env_publish_interval: float = 5.0  # SHT31 I2C temp & hum interval (seconds)
    sht31_i2c_bus: int = int(os.getenv("SHT31_I2C_BUS", "1"))
    sht31_i2c_addr: int = int(os.getenv("SHT31_I2C_ADDR", "0x44"), 16)

    sound_publish_interval: float = 1.0  # TK0862 sound pulse window (seconds)
    sound_gpio: int = int(os.getenv("SOUND_GPIO", "4"))  # BCM GPIO 4 (Pin 7)
    sound_active_low: bool = os.getenv("SOUND_ACTIVE_LOW", "true").strip().lower() in ("1", "true", "yes")
    sound_peak_triggers: int = int(os.getenv("SOUND_PEAK_TRIGGERS", "1"))

    # Curtain Stepper Motor (28BYJ-48 + ULN2003 via gpiozero/lgpio)
    enable_motor: bool = True
    stepper_pins: tuple[int, int, int, int] = (17, 27, 22, 23)  # BCM IN1..IN4
    stepper_steps_per_rev: int = int(os.getenv("STEPPER_STEPS_PER_REV", "4096"))  # 8-step half-step = 360 deg
    curtain_open_degrees: float = float(os.getenv("CURTAIN_OPEN_DEGREES", "180.0"))
    stepper_step_delay: float = float(os.getenv("STEPPER_DELAY", "0.0025"))  # seconds per half-step (2.5ms for reliable torque under Pi 5 load)
    curtain_calibration_path: str = os.getenv("CURTAIN_CAL_PATH", "curtain_calibration.json")

    # Flask Debug, Curtain Calibration & Evaluation Web UI
    flask_host: str = "0.0.0.0"
    flask_port: int = int(os.getenv("FLASK_PORT", "5000"))
    captures_dir: str = "captures"
    eval_csv_path: str = "eval_log.csv"
