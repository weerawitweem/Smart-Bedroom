from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import signal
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
    "light_adc",
    "latency_ms",
    "correct",
]


class PiGateway:
    def __init__(self, cfg: PiConfig) -> None:
        self.cfg = cfg
        self.mqtt_connected = False
        self._stop_event = threading.Event()
        self._env_thread: threading.Thread | None = None

        self.latest_env: dict[str, Any] = {}
        self.last_gesture_pub_ts: float | None = None
        self.last_cmd_latency_ms: float | None = None
        self.last_cmd_received: dict[str, Any] | None = None
        self.eval_count: int = self._count_existing_eval_rows()

        self.curtain = CurtainController(
            pins=cfg.stepper_pins,
            max_steps=cfg.curtain_max_steps,
            step_delay=cfg.stepper_step_delay,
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
            "light": self.latest_env.get("light"),
            "curtain_state": f"{self.curtain.state}({self.curtain.percent}%)",
        }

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
            client.subscribe("bedroom/cmd/curtain", qos=1)
            logger.info("Subscribed to bedroom/cmd/curtain")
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
        if msg.topic != "bedroom/cmd/curtain":
            return
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            logger.warning("Invalid JSON on %s: %r", msg.topic, msg.payload)
            return

        action = str(payload.get("action", "")).strip().lower()
        now = time.perf_counter()
        if self.last_gesture_pub_ts is not None:
            dt_ms = (now - self.last_gesture_pub_ts) * 1000.0
            if dt_ms < 5000.0:
                self.last_cmd_latency_ms = round(dt_ms, 1)

        self.last_cmd_received = {
            "action": action,
            "time": datetime.now().strftime("%H:%M:%S"),
            "latency_ms": self.last_cmd_latency_ms,
        }
        logger.info("Received bedroom/cmd/curtain -> %s (rtt=%s ms)", payload, self.last_cmd_latency_ms)
        self.curtain.handle_action(action)

    def _on_gesture_detected(self, gesture: str, conf: float, fps: float, hands: int = 1) -> None:
        if not self.mqtt_connected:
            return
        payload = {"gesture": gesture, "conf": conf, "fps": fps, "hands": hands}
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

    def log_eval_trial(self, expected_gesture: str, lighting: str) -> dict[str, Any]:
        predicted = self.camera.latest_gesture
        conf = self.camera.latest_conf
        fps = self.camera.latest_fps
        light_adc = self.latest_env.get("light", "")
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
            "light_adc": light_adc,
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
            "detect_ms": self.camera.latest_detect_ms,
            "fps": self.camera.fps_stats(),
            "env": self.latest_env,
            "sensors_enabled": self.cfg.enable_sensors,
            "curtain": {
                "state": self.curtain.state,
                "position": self.curtain.position,
                "max_steps": self.curtain.max_steps,
                "percent": self.curtain.percent,
                "mock": self.curtain.mock,
            },
            "last_cmd": self.last_cmd_received,
            "eval_count": self.eval_count,
        }

    def start(self) -> None:
        self.mqtt_client.connect_async(self.cfg.broker_host, self.cfg.broker_port, keepalive=60)
        self.mqtt_client.loop_start()
        self.camera.start()

        if self.sensors is not None:
            self._env_thread = threading.Thread(target=self._env_loop, name="env-sensors", daemon=True)
            self._env_thread.start()
        else:
            logger.info("Environment sensors disabled (--no-sensors)")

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
        return jsonify({"ok": True, "state": gateway.curtain.state, "percent": gateway.curtain.percent})

    return app


def parse_args() -> PiConfig:
    parser = argparse.ArgumentParser(description="Smart Bedroom IoT — Raspberry Pi 5 Gateway")
    parser.add_argument("--broker", default=os.getenv("MQTT_HOST", "192.168.137.1"), help="MQTT broker IP")
    parser.add_argument("--port", type=int, default=int(os.getenv("MQTT_PORT", "1883")), help="MQTT broker port")
    parser.add_argument("--width", type=int, default=320, help="Camera width (default: 320)")
    parser.add_argument("--height", type=int, default=240, help="Camera height (default: 240)")
    parser.add_argument("--model", default="hand_landmarker.task", help="Path to hand_landmarker.task")
    parser.add_argument("--num-hands", type=int, default=2, choices=[1, 2], help="Max hands to detect automatically (default: 2)")
    parser.add_argument("--usb-cam", action="store_true", help="Use USB webcam instead of Picamera2")
    parser.add_argument("--no-sensors", action="store_true", help="Disable KY-015 DHT11 & ADS1115/KY-018")
    parser.add_argument("--no-motor", action="store_true", help="Run curtain stepper in mock mode (print only)")
    parser.add_argument("--invert-ldr", action="store_true", help="Invert KY-018 light value (if darker = higher V)")
    parser.add_argument("--max-steps", type=int, default=2048, help="Curtain full travel in half-steps")
    parser.add_argument("--flask-port", type=int, default=5000, help="Debug web UI port (default: 5000)")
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
        ldr_invert=args.invert_ldr,
        curtain_max_steps=args.max_steps,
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
    logger.info("Debug & Evaluation Web UI running on http://0.0.0.0:%d/", cfg.flask_port)
    try:
        app.run(host=cfg.flask_host, port=cfg.flask_port, threaded=True, use_reloader=False)
    finally:
        gateway.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
