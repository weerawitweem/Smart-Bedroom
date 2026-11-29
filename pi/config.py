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
    num_hands: int = int(os.getenv("NUM_HANDS", "2"))  # Auto-detects 0, 1, or 2 hands
    min_detection_conf: float = 0.4
    min_tracking_conf: float = 0.5
    gesture_publish_interval: float = 0.25  # seconds (4 Hz while hand detected)

    # Sensors (Pi 5 native)
    enable_sensors: bool = True
    env_publish_interval: float = 5.0  # DHT11 max rate <= 1 Hz; read every 5s
    dht_gpio: int = int(os.getenv("DHT_GPIO", "4"))  # BCM GPIO 4 (Pin 7)
    ads_i2c_bus: int = int(os.getenv("ADS_I2C_BUS", "1"))
    ads_i2c_addr: int = int(os.getenv("ADS_I2C_ADDR", "0x48"), 16)
    ads_channel: int = int(os.getenv("ADS_CHANNEL", "0"))  # AIN0
    ldr_invert: bool = False  # Set True if higher ADS1115 voltage means darker

    # Curtain Stepper Motor (28BYJ-48 + ULN2003 via gpiozero/lgpio)
    enable_motor: bool = True
    stepper_pins: tuple[int, int, int, int] = (17, 27, 22, 23)  # BCM IN1..IN4
    curtain_max_steps: int = int(os.getenv("CURTAIN_MAX_STEPS", "2048"))  # half-steps (4096 = 1 rev)
    stepper_step_delay: float = float(os.getenv("STEPPER_DELAY", "0.0015"))  # seconds per half-step

    # Flask Debug & Evaluation Web UI
    flask_host: str = "0.0.0.0"
    flask_port: int = int(os.getenv("FLASK_PORT", "5000"))
    captures_dir: str = "captures"
    eval_csv_path: str = "eval_log.csv"
