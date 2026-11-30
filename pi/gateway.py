from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import signal
import socket
import sys
import threading
import time
from datetime import datetime
from typing import Any

import paho.mqtt.client as mqtt
from flask import Flask, Response, jsonify, render_template, request

from config import PiConfig
from curtain import CurtainController
from gesture import GestureCamera
from sensors import BedroomSensors

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pi.gateway")

EVAL_CSV_HEADERS = [
    "timestamp",
    "lighting",
    "resolution",
    "expected_gesture",
    "predicted_gesture",
    "conf",
    "fps",
    "light_pct",
    "latency_ms",
    "correct",
]


class PiGateway:
    def __init__(self, cfg: PiConfig) -> None:
        self.cfg = cfg
        self.mqtt_connected = False
        self._stop_event = threading.Event()
        self._env_thread: threading.Thread | None = None
        self._sound_thread: threading.Thread | None = None

        self.latest_env: dict[str, Any] = {}
        self.latest_sound: dict[str, Any] = {}
        self.latest_light: dict[str, Any] = {}  # Received passively from ESP32 bedroom/lamp/light
        self.last_gesture_pub_ts: float | None = None
        self.last_cmd_latency_ms: float | None = None
        self.last_cmd_received: dict[str, Any] | None = None
        self.eval_count: int = self._count_existing_eval_rows()

        self.curtain = CurtainController(
            pins=cfg.stepper_pins,
            open_degrees=cfg.curtain_open_degrees,
            steps_per_rev=cfg.stepper_steps_per_rev,
            step_delay=cfg.stepper_step_delay,
            calibration_path=cfg.curtain_calibration_path,
            mock=not cfg.enable_motor,
        )
        self.sensors = BedroomSensors(cfg) if cfg.enable_sensors else None
        self.camera = GestureCamera(
            cfg=cfg,
            on_gesture=self._on_gesture_detected,
            status_provider=self._hud_status,
        )

        self.mqtt_client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="smart-bedroom-pi-gateway",
        )
        self.mqtt_client.will_set("bedroom/room/status", "offline", qos=1, retain=True)
        self.mqtt_client.on_connect = self._on_connect
        self.mqtt_client.on_disconnect = self._on_disconnect
        self.mqtt_client.on_message = self._on_message
        self.mqtt_client.reconnect_delay_set(min_delay=1, max_delay=15)

    def _count_existing_eval_rows(self) -> int:
        if not os.path.exists(self.cfg.eval_csv_path):
            return 0
        try:
            with open(self.cfg.eval_csv_path, encoding="utf-8") as f:
                return max(0, sum(1 for _ in f) - 1)
        except OSError:
            return 0

    def _hud_status(self) -> dict[str, Any]:
        return {
            "light": self.latest_light.get("light"),
            "curtain_state": f"{self.curtain.state}({self.curtain.current_degrees:.0f}d)",
        }

    def _detect_local_ip(self) -> str | None:
        """Detect the LAN IP used to reach the MQTT broker (no packets sent)."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((self.cfg.broker_host, self.cfg.broker_port))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    return ip
        except OSError:
            pass
        return None

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        self.mqtt_connected = not reason_code.is_failure
        if self.mqtt_connected:
            logger.info("Connected to MQTT broker at %s:%d", self.cfg.broker_host, self.cfg.broker_port)
            client.publish("bedroom/room/status", "online", qos=1, retain=True)
            local_ip = self._detect_local_ip()
            if local_ip:
                info_payload = {
                    "ip": local_ip,
                    "port": self.cfg.flask_port,
                    "stream_url": f"http://{local_ip}:{self.cfg.flask_port}/video_feed",
                    "ui_url": f"http://{local_ip}:{self.cfg.flask_port}/",
                }
                client.publish("bedroom/room/info", json.dumps(info_payload), qos=1, retain=True)
                logger.info("Published bedroom/room/info: %s", info_payload)
            client.subscribe("bedroom/cmd/curtain", qos=1)
            client.subscribe("bedroom/lamp/light", qos=0)
            logger.info("Subscribed to bedroom/cmd/curtain & bedroom/lamp/light")
        else:
            logger.error("MQTT connection failed: %s", reason_code)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        self.mqtt_connected = False
        logger.warning("Disconnected from MQTT broker (%s); reconnecting...", reason_code)

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            logger.warning("Invalid JSON on %s: %r", msg.topic, msg.payload)
            return

        if msg.topic == "bedroom/lamp/light":
            if isinstance(payload, dict) and "light" in payload:
                self.latest_light = payload
            return

        if msg.topic != "bedroom/cmd/curtain":
            return

        action = str(payload.get("action", "")).strip().lower()
        degrees = payload.get("degrees")
        now = time.perf_counter()
        if self.last_gesture_pub_ts is not None:
            dt_ms = (now - self.last_gesture_pub_ts) * 1000.0
            if dt_ms < 5000.0:
                self.last_cmd_latency_ms = round(dt_ms, 1)

        self.last_cmd_received = {
            "action": action,
            "degrees": degrees,
            "time": datetime.now().strftime("%H:%M:%S"),
            "latency_ms": self.last_cmd_latency_ms,
        }
        logger.info("Received bedroom/cmd/curtain -> %s (rtt=%s ms)", payload, self.last_cmd_latency_ms)
        self.curtain.handle_action(action, degrees=float(degrees) if degrees is not None else None)

    def _on_gesture_detected(
        self,
        gesture: str,
        conf: float,
        fps: float,
        hands: int = 1,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if not self.mqtt_connected:
            return
        payload: dict[str, Any] = {"gesture": gesture, "conf": conf, "fps": fps, "hands": hands}
        if extra:
            payload.update(extra)
        self.last_gesture_pub_ts = time.perf_counter()
        self.mqtt_client.publish("bedroom/room/gesture", json.dumps(payload), qos=1)
        logger.info("Published bedroom/room/gesture: %s", payload)

    def _env_loop(self) -> None:
        assert self.sensors is not None
        while not self._stop_event.is_set():
            env = self.sensors.read_env()
            if env:
                self.latest_env = env
                if self.mqtt_connected:
                    self.mqtt_client.publish("bedroom/room/env", json.dumps(env), qos=0)
                    logger.info("Published bedroom/room/env: %s", env)
            self._stop_event.wait(self.cfg.env_publish_interval)

    def _sound_loop(self) -> None:
        assert self.sensors is not None
        while not self._stop_event.is_set():
            self._stop_event.wait(self.cfg.sound_publish_interval)
            if self._stop_event.is_set():
                break
            sound = self.sensors.read_sound()
            if sound is not None:
                self.latest_sound = sound
                if self.mqtt_connected:
                    self.mqtt_client.publish("bedroom/room/sound", json.dumps(sound), qos=0)

    def log_eval_trial(self, expected_gesture: str, lighting: str) -> dict[str, Any]:
        predicted = self.camera.latest_gesture
        conf = self.camera.latest_conf
        fps = self.camera.latest_fps
        light_pct = self.latest_light.get("light", "")
        latency = self.last_cmd_latency_ms if self.last_cmd_latency_ms is not None else ""
        correct = int(predicted == expected_gesture)

        row = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "lighting": lighting,
            "resolution": f"{self.cfg.camera_width}x{self.cfg.camera_height}",
            "expected_gesture": expected_gesture,
            "predicted_gesture": predicted,
            "conf": conf,
            "fps": fps,
            "light_pct": light_pct,
            "latency_ms": latency,
            "correct": correct,
        }

        write_header = not os.path.exists(self.cfg.eval_csv_path)
        with open(self.cfg.eval_csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=EVAL_CSV_HEADERS)
            if write_header:
                writer.writeheader()
            writer.writerow(row)

        self.eval_count += 1
        return row

    def status_dict(self) -> dict[str, Any]:
        return {
            "mqtt_connected": self.mqtt_connected,
            "broker": f"{self.cfg.broker_host}:{self.cfg.broker_port}",
            "resolution": f"{self.cfg.camera_width}x{self.cfg.camera_height}",
            "gesture": self.camera.latest_gesture,
            "conf": self.camera.latest_conf,
            "hands": self.camera.latest_hands_count,
            "per_hand": self.camera.latest_per_hand,
            "roll_deg": self.camera.latest_roll_deg,
            "rgb_hue": self.camera.latest_rgb_hue,
            "rgb_color": list(self.camera.latest_rgb_color) if self.camera.latest_rgb_color else None,
            "detect_ms": self.camera.latest_detect_ms,
            "fps": self.camera.fps_stats(),
            "env": self.latest_env,
            "sound": self.latest_sound,
            "light": self.latest_light,
            "sensors_enabled": self.cfg.enable_sensors,
            "curtain": self.curtain.status_dict(),
            "last_cmd": self.last_cmd_received,
            "eval_count": self.eval_count,
        }

    def start(self) -> None:
        self.mqtt_client.connect_async(self.cfg.broker_host, self.cfg.broker_port, keepalive=60)
        self.mqtt_client.loop_start()
        self.camera.start()

        if self.sensors is not None:
            self._env_thread = threading.Thread(target=self._env_loop, name="env-sht31", daemon=True)
            self._env_thread.start()
            self._sound_thread = threading.Thread(target=self._sound_loop, name="sound-tk0862", daemon=True)
            self._sound_thread.start()
        else:
            logger.info("Environment & sound sensors disabled (--no-sensors)")

    def stop(self) -> None:
        self._stop_event.set()
        self.camera.stop()
        if self.sensors is not None:
            self.sensors.close()
        self.curtain.close()
        if self.mqtt_connected:
            self.mqtt_client.publish("bedroom/room/status", "offline", qos=1, retain=True)
            time.sleep(0.2)
        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()


def create_app(gateway: PiGateway) -> Flask:
    app = Flask(__name__, template_folder="templates")

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/video_feed")
    def video_feed():
        def generate():
            while True:
                jpeg = gateway.camera.get_jpeg()
                if jpeg is not None:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                time.sleep(0.05)

        return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")

    @app.route("/api/status")
    def api_status():
        return jsonify(gateway.status_dict())

    @app.route("/api/snapshot", methods=["POST"])
    def api_snapshot():
        data = request.get_json(silent=True) or {}
        label = str(data.get("label", "case"))
        path = gateway.camera.save_snapshot(label=label)
        if not path:
            return jsonify({"ok": False, "error": "No camera frame available yet"}), 503
        return jsonify({"ok": True, "path": path})

    @app.route("/api/eval/trial", methods=["POST"])
    def api_eval_trial():
        data = request.get_json(silent=True) or {}
        expected = str(data.get("expected_gesture", "open_palm"))
        lighting = str(data.get("lighting", "bright"))
        row = gateway.log_eval_trial(expected_gesture=expected, lighting=lighting)
        return jsonify({"ok": True, "row": row, "eval_count": gateway.eval_count})

    @app.route("/api/curtain/<action>", methods=["POST"])
    def api_curtain(action: str):
        if action not in ("open", "close", "stop"):
            return jsonify({"ok": False, "error": "Invalid action"}), 400
        gateway.curtain.handle_action(action)
        return jsonify({"ok": True, "curtain": gateway.curtain.status_dict()})

    @app.route("/api/curtain/jog", methods=["POST"])
    def api_curtain_jog():
        data = request.get_json(silent=True) or {}
        delta = float(data.get("degrees", 15.0))
        gateway.curtain.handle_action("jog", degrees=delta)
        return jsonify({"ok": True, "curtain": gateway.curtain.status_dict()})

    @app.route("/api/curtain/angle", methods=["POST"])
    def api_curtain_angle():
        data = request.get_json(silent=True) or {}
        target = float(data.get("degrees", 0.0))
        gateway.curtain.handle_action("set_angle", degrees=target)
        return jsonify({"ok": True, "curtain": gateway.curtain.status_dict()})

    @app.route("/api/curtain/calibrate/zero", methods=["POST"])
    def api_curtain_cal_zero():
        st = gateway.curtain.set_zero()
        return jsonify({"ok": True, "curtain": st})

    @app.route("/api/curtain/calibrate/open", methods=["POST"])
    def api_curtain_cal_open():
        data = request.get_json(silent=True) or {}
        explicit = data.get("degrees")
        try:
            st = gateway.curtain.save_open_angle(float(explicit) if explicit is not None else None)
            return jsonify({"ok": True, "curtain": st})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    return app


def parse_args() -> PiConfig:
    parser = argparse.ArgumentParser(description="Smart Bedroom IoT — Raspberry Pi 5 Gateway")
    parser.add_argument("--broker", default=os.getenv("MQTT_HOST", "192.168.137.1"), help="MQTT broker IP")
    parser.add_argument("--port", type=int, default=int(os.getenv("MQTT_PORT", "1883")), help="MQTT broker port")
    parser.add_argument("--width", type=int, default=320, help="Camera width (default: 320)")
    parser.add_argument("--height", type=int, default=240, help="Camera height (default: 240)")
    parser.add_argument("--model", default="hand_landmarker.task", help="Path to hand_landmarker.task")
    parser.add_argument("--num-hands", type=int, default=1, choices=[1, 2], help="Max hands to detect (default: 1)")
    parser.add_argument("--usb-cam", action="store_true", help="Use USB webcam instead of Picamera2")
    parser.add_argument("--no-sensors", action="store_true", help="Disable SHT31 (I2C) & Sound TK0862 (GPIO)")
    parser.add_argument("--no-motor", action="store_true", help="Run curtain stepper in mock mode (print only)")
    parser.add_argument("--sound-gpio", type=int, default=4, help="BCM GPIO for Sound TK0862 DO (default: 4)")
    parser.add_argument("--open-degrees", type=float, default=180.0, help="Curtain open angle in degrees (default: 180)")
    parser.add_argument("--flask-port", type=int, default=5000, help="Debug & Calibration Web UI port (default: 5000)")
    args = parser.parse_args()

    return PiConfig(
        broker_host=args.broker,
        broker_port=args.port,
        camera_width=args.width,
        camera_height=args.height,
        model_path=args.model,
        num_hands=args.num_hands,
        use_usb_camera=args.usb_cam,
        enable_sensors=not args.no_sensors,
        enable_motor=not args.no_motor,
        sound_gpio=args.sound_gpio,
        curtain_open_degrees=args.open_degrees,
        flask_port=args.flask_port,
    )


def main() -> int:
    cfg = parse_args()
    gateway = PiGateway(cfg)

    def _shutdown(_sig, _frame):
        logger.info("Shutting down Raspberry Pi Gateway...")
        gateway.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    gateway.start()
    app = create_app(gateway)
    logger.info("Debug, Calibration & Evaluation Web UI running on http://0.0.0.0:%d/", cfg.flask_port)
    try:
        app.run(host=cfg.flask_host, port=cfg.flask_port, threaded=True, use_reloader=False)
    finally:
        gateway.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
