from __future__ import annotations

import argparse
import json
import math
import os
import random
import signal
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import paho.mqtt.client as mqtt
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

MQTT_HOST = os.getenv("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
INFLUXDB_URL = os.getenv("INFLUXDB_URL", "http://influxdb:8086")
INFLUXDB_TOKEN = os.getenv("INFLUXDB_TOKEN", "smart-bedroom-super-secret-token")
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG", "smart-bedroom")
INFLUXDB_BUCKET = os.getenv("INFLUXDB_BUCKET", "bedroom_raw")
TZ = ZoneInfo(os.getenv("TZ", "Asia/Bangkok"))


def seed_history(days: int = 7) -> None:
    print(f"[seed] Seeding {days} days of realistic Smart Bedroom history into '{INFLUXDB_BUCKET}'...")
    client = InfluxDBClient(url=INFLUXDB_URL, token=INFLUXDB_TOKEN, org=INFLUXDB_ORG)
    write_api = client.write_api(write_options=SYNCHRONOUS)

    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(TZ)
    rng = random.Random(42)
    points: list[Point] = []

    sample_summaries = [
        "สภาพห้องเงียบและอุณหภูมิจาก SHT31 เหมาะสม ตื่นตามปลุกโดยไม่กดเลื่อน แนะนำรักษาเวลานอนให้สม่ำเสมอ",
        "พบเสียงรบกวนเล็กน้อยช่วงตี 2 และมีการหยิบมือถือออกจากแท่นหลังปิดไฟ 1 ครั้ง ควรวางมือถือบนแท่นทันทีที่ปิดไฟ",
        "คุณภาพการนอนดีมาก ห้องมืดสนิทและเย็นสบาย ไม่มีการเล่นมือถือก่อนนอน",
        "อุณหภูมิห้องค่อนข้างอุ่นช่วงหัวค่ำและพบเสียงรบกวน 2 ครั้ง พร้อมเลื่อนปลุก 2 ครั้ง แนะนำลดแอร์ลง 1 องศาก่อนนอน",
        "นอนหลับต่อเนื่องดี มีหยิบมือถือ 1 ครั้งและเลื่อนปลุก 1 ครั้งตอนเช้า",
        "ห้องเงียบสงบดีมาก ตื่นเช้ารับแสงธรรมชาติได้ตามเวลา คะแนนการนอนอยู่ในระดับดีเยี่ยม",
    ]

    for d in range(days - 1, 0, -1):
        day_local = (now_local - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
        date_str = day_local.strftime("%Y-%m-%d")

        # KY-039 Pre-sleep HR (23:00 previous evening) & wake-up HR (06:45)
        pre_ts = (day_local - timedelta(hours=1)).astimezone(timezone.utc)
        wake_ts = (day_local + timedelta(hours=6, minutes=45)).astimezone(timezone.utc)
        points.append(Point("heartrate").tag("device", "lamp").field("bpm", float(rng.randint(66, 76))).time(pre_ts, WritePrecision.S))
        points.append(Point("heartrate").tag("device", "lamp").field("bpm", float(rng.randint(58, 66))).time(wake_ts, WritePrecision.S))

        pickups = rng.choice([0, 0, 1, 2])
        disturbances = rng.choice([0, 1, 1, 2, 3])
        snoozes = rng.choice([0, 0, 1, 2])

        for i in range(pickups):
            ev_ts = (day_local + timedelta(minutes=15 + i * 20)).astimezone(timezone.utc)
            points.append(
                Point("sleep_event")
                .tag("type", "phone_pickup")
                .tag("device", "lamp")
                .field("count", 1)
                .time(ev_ts, WritePrecision.S)
            )
        for i in range(disturbances):
            ev_ts = (day_local + timedelta(hours=1 + i * 2)).astimezone(timezone.utc)
            points.append(
                Point("sleep_event")
                .tag("type", "disturbance")
                .tag("device", "pi")
                .field("count", 1)
                .field("level", float(rng.randint(20, 65)))
                .time(ev_ts, WritePrecision.S)
            )
        for i in range(snoozes):
            ev_ts = (day_local + timedelta(hours=7, minutes=i * 5)).astimezone(timezone.utc)
            points.append(
                Point("sleep_event")
                .tag("type", "alarm_snooze")
                .tag("device", "lamp")
                .field("count", 1)
                .field("level", 5.0)
                .time(ev_ts, WritePrecision.S)
            )

        score = max(55, min(96, 92 - pickups * 6 - disturbances * 5 - snoozes * 3 + rng.randint(-3, 3)))
        report_ts = (day_local + timedelta(hours=7, minutes=15)).astimezone(timezone.utc)
        points.append(
            Point("sleep_report")
            .tag("date", date_str)
            .field("score", int(score))
            .field("summary", sample_summaries[d % len(sample_summaries)])
            .time(report_ts, WritePrecision.S)
        )

    # Seed rich last-24h curve (every 5 minutes)
    start_24h = now_utc - timedelta(hours=24)
    step_ts = start_24h
    gestures = ["open_palm", "fist", "point_up", "peace", "rgb_dial", "thumbs_up"]
    idx = 0
    while step_ts <= now_utc:
        local_hour = step_ts.astimezone(TZ).hour
        is_night = local_hour >= 22 or local_hour < 6
        temp = 24.5 + 2.2 * math.sin((local_hour - 8) / 24 * 2 * math.pi) + rng.uniform(-0.2, 0.2)
        hum = 56.0 + 6.0 * math.cos(local_hour / 24 * 2 * math.pi) + rng.uniform(-1.0, 1.0)
        light_pct = float(rng.randint(2, 14) if is_night else rng.randint(58, 92))
        light_raw = int(round((100.0 - light_pct) / 100.0 * 4095))
        triggers = 0
        sound_level = float(rng.randint(0, 5) if is_night else rng.randint(0, 10))
        peak = 0
        if is_night and idx in (90, 145):
            triggers = rng.randint(5, 12)
            sound_level = float(min(100, triggers * 5))
            peak = 1
            points.append(
                Point("sleep_event")
                .tag("type", "disturbance")
                .tag("device", "pi")
                .field("count", 1)
                .field("level", sound_level)
                .time(step_ts, WritePrecision.S)
            )

        points.append(
            Point("env")
            .tag("device", "pi")
            .field("temp", round(temp, 2))
            .field("hum", round(hum, 1))
            .time(step_ts, WritePrecision.S)
        )
        points.append(
            Point("light")
            .tag("device", "lamp")
            .field("light", light_pct)
            .field("raw", light_raw)
            .field("dark_do", 1 if light_pct < 25 else 0)
            .time(step_ts, WritePrecision.S)
        )
        points.append(
            Point("sound")
            .tag("device", "pi")
            .field("triggers", triggers)
            .field("level", sound_level)
            .field("peak", peak)
            .time(step_ts, WritePrecision.S)
        )
        if idx % 24 == 0:
            g = gestures[(idx // 24) % len(gestures)]
            pt = (
                Point("gesture")
                .tag("device", "pi")
                .field("gesture", g)
                .field("conf", round(rng.uniform(0.84, 0.97), 2))
                .field("fps", round(rng.uniform(13.0, 17.5), 1))
                .time(step_ts, WritePrecision.S)
            )
            if g == "rgb_dial":
                pt = pt.field("hue", rng.randint(0, 359))
            points.append(pt)
        step_ts += timedelta(minutes=5)
        idx += 1

    # Recent pre-sleep & wake-up BPM (KY-039), bedtime pickup, snooze, phone status & device online status
    points.append(
        Point("heartrate")
        .tag("device", "lamp")
        .field("bpm", 71.0)
        .time(now_utc - timedelta(hours=9), WritePrecision.S)
    )
    points.append(
        Point("heartrate")
        .tag("device", "lamp")
        .field("bpm", 62.0)
        .time(now_utc - timedelta(hours=1), WritePrecision.S)
    )
    points.append(
        Point("sleep_event")
        .tag("type", "phone_pickup")
        .tag("device", "lamp")
        .field("count", 1)
        .time(now_utc - timedelta(hours=8, minutes=30), WritePrecision.S)
    )
    points.append(
        Point("sleep_event")
        .tag("type", "alarm_snooze")
        .tag("device", "lamp")
        .field("count", 1)
        .field("level", 5.0)
        .time(now_utc - timedelta(hours=1), WritePrecision.S)
    )
    points.append(
        Point("phone")
        .tag("device", "lamp")
        .field("docked", True)
        .field("distance_cm", 4.2)
        .time(now_utc - timedelta(minutes=1), WritePrecision.S)
    )
    points.append(
        Point("device_status")
        .tag("device", "room")
        .field("status", "online")
        .time(now_utc - timedelta(seconds=10), WritePrecision.S)
    )
    points.append(
        Point("device_status")
        .tag("device", "lamp")
        .field("status", "online")
        .time(now_utc - timedelta(seconds=10), WritePrecision.S)
    )

    write_api.write(bucket=INFLUXDB_BUCKET, record=points)
    client.close()
    print(f"[seed] Wrote {len(points)} data points successfully.")


def run_live() -> None:
    print(f"[live] Connecting to MQTT broker at {MQTT_HOST}:{MQTT_PORT}...")
    stop_event = threading.Event()

    def _stop(_sig, _frame):
        stop_event.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    pi_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="sim-pi")
    pi_client.will_set("bedroom/room/status", "offline", qos=1, retain=True)

    lamp_client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="sim-lamp")
    lamp_client.will_set("bedroom/lamp/status", "offline", qos=1, retain=True)

    pi_client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    lamp_client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    pi_client.loop_start()
    lamp_client.loop_start()

    pi_client.publish("bedroom/room/status", "online", qos=1, retain=True)
    lamp_client.publish("bedroom/lamp/status", "online", qos=1, retain=True)
    lamp_client.publish("bedroom/lamp/phone", json.dumps({"docked": True, "distance_cm": 4.2}), qos=1, retain=True)

    gestures = ["peace", "fist", "point_up", "thumbs_up", "rgb_dial"]
    tick = 0
    print("[live] Publishing simulated Raspberry Pi 5 & ESP32-S3 telemetry (Ctrl+C to stop)...")
    try:
        while not stop_event.is_set():
            # Pi 5 TK0862 Sound every 1s
            is_spike = tick > 0 and tick % 30 == 0
            triggers = random.randint(5, 14) if is_spike else random.choice([0, 0, 0, 1])
            level = min(100, triggers * 5)
            pi_client.publish(
                "bedroom/room/sound",
                json.dumps({"triggers": triggers, "level": level, "peak": 1 if triggers >= 1 else 0, "detected": triggers >= 1}),
                qos=0,
            )

            # ESP32-S3 LDR Light every 2s
            if tick % 2 == 0:
                light_pct = random.randint(60, 78)
                lamp_client.publish(
                    "bedroom/lamp/light",
                    json.dumps({"light": light_pct, "raw": int((100 - light_pct) * 40.95), "dark_do": 0}),
                    qos=0,
                )

            # Pi 5 SHT31 Env every 5s
            if tick % 5 == 0:
                env_payload = {
                    "temp": round(25.2 + random.uniform(-0.3, 0.3), 2),
                    "hum": round(58.0 + random.uniform(-1.5, 1.5), 1),
                }
                pi_client.publish("bedroom/room/env", json.dumps(env_payload), qos=0)

            # ESP32-S3 KY-039 Heart rate every 20s
            if tick > 0 and tick % 20 == 0:
                lamp_client.publish(
                    "bedroom/lamp/heartrate",
                    json.dumps({"bpm": random.randint(62, 74)}),
                    qos=1,
                )

            # Gesture every 15s
            if tick > 0 and tick % 15 == 0:
                gesture = gestures[(tick // 15) % len(gestures)]
                if gesture == "rgb_dial":
                    for hue in (0, 60, 120, 210, 300):
                        pi_client.publish(
                            "bedroom/room/gesture",
                            json.dumps({"gesture": "rgb_dial", "hue": hue, "angle": hue * 0.5 - 65.0, "conf": 0.93, "fps": 15.0, "hands": 1}),
                            qos=1,
                        )
                        time.sleep(0.22)
                else:
                    for _ in range(4):
                        pi_client.publish(
                            "bedroom/room/gesture",
                            json.dumps({
                                "gesture": gesture,
                                "conf": round(random.uniform(0.88, 0.96), 2),
                                "fps": round(random.uniform(13.5, 16.0), 1),
                                "hands": 1,
                            }),
                            qos=1,
                        )
                        time.sleep(0.35)

            tick += 1
            stop_event.wait(1.0)
    finally:
        pi_client.publish("bedroom/room/status", "offline", qos=1, retain=True)
        lamp_client.publish("bedroom/lamp/status", "offline", qos=1, retain=True)
        time.sleep(0.3)
        pi_client.loop_stop()
        lamp_client.loop_stop()
        pi_client.disconnect()
        lamp_client.disconnect()
        print("[live] Simulator stopped.")


def run_test_rules() -> int:
    print(f"[test] Running end-to-end MQTT & Rules Engine verification against {MQTT_HOST}:{MQTT_PORT}...")
    received: list[tuple[str, dict]] = []
    ready = threading.Event()

    def on_connect(client, _ud, _flags, reason_code, _props=None):
        if not reason_code.is_failure:
            client.subscribe("bedroom/cmd/curtain", qos=1)
            client.subscribe("bedroom/cmd/lamp", qos=1)
            client.subscribe("bedroom/cmd/alarm", qos=1)
            ready.set()

    def on_message(_client, _ud, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            data = {"raw": msg.payload.decode("utf-8", errors="replace")}
        received.append((msg.topic, data))
        print(f"  <- CMD {msg.topic}: {data}")

    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="sim-rule-tester")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()

    if not ready.wait(5.0):
        print("[test] FAIL: Could not connect to Mosquitto.")
        return 1

    client.publish("bedroom/room/status", "online", qos=1, retain=True)
    client.publish("bedroom/lamp/status", "online", qos=1, retain=True)
    time.sleep(0.3)

    # 1. peace hold >= 3.0s -> curtain open (replaces open_palm; no stop-curtain gesture)
    print("[test] 1) Holding 'peace' for 3.2s -> expecting curtain open...")
    for _ in range(11):
        client.publish("bedroom/room/gesture", json.dumps({"gesture": "peace", "conf": 0.94, "fps": 15.2}), qos=1)
        time.sleep(0.32)
    time.sleep(2.2)

    # 2. fist -> curtain close
    print("[test] 2) Sending 'fist' (held=true)...")
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "fist", "conf": 0.91, "fps": 14.8, "held": True}), qos=1)
    time.sleep(2.2)

    # 3. rgb_dial (Hand-Roll clockwise RGB color wheel) -> instant lamp color
    print("[test] 3) Sweeping 'rgb_dial' (hue=120° Green -> hue=240° Blue)...")
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "rgb_dial", "hue": 120, "angle": -5.0, "conf": 0.92, "fps": 15.0}), qos=1)
    time.sleep(0.25)
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "rgb_dial", "hue": 240, "angle": 55.0, "conf": 0.93, "fps": 15.0}), qos=1)
    time.sleep(0.4)

    # 4. Single-hand point_up toggle OFF -> ON
    print("[test] 4) Sending 'point_up' (toggle lamp OFF then ON)...")
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "point_up", "conf": 0.92, "fps": 14.5, "hands": 1, "held": True}), qos=1)
    time.sleep(2.2)
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "point_up", "conf": 0.92, "fps": 14.5, "hands": 1, "held": True}), qos=1)
    time.sleep(2.2)

    # 5. Alarm Clock: Trigger -> thumbs_up Snooze (+5m) -> thumbs_up Snooze (+10m) -> Trigger -> fist Stop!
    print("[test] 5) Triggering Alarm -> 'thumbs_up' Snooze (+5m) -> 'fist' Dismiss...")
    client.publish("bedroom/cmd/alarm_control", json.dumps({"action": "trigger"}), qos=1)
    time.sleep(0.4)
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "thumbs_up", "conf": 0.92, "fps": 15.0, "held": True}), qos=1)
    time.sleep(2.2)
    client.publish("bedroom/cmd/alarm_control", json.dumps({"action": "trigger"}), qos=1)
    time.sleep(0.4)
    client.publish("bedroom/room/gesture", json.dumps({"gesture": "fist", "conf": 0.91, "fps": 15.0, "held": True}), qos=1)
    time.sleep(0.5)

    # 6. Dark room (LDR=8%) + HC-SR04 phone undocked -> lamp blink warning
    print("[test] 6) Dark room (LDR 8%) + HC-SR04 phone pickup -> expecting RGB warning blink...")
    client.publish("bedroom/lamp/light", json.dumps({"light": 8, "raw": 3760, "dark_do": 1}), qos=0)
    client.publish("bedroom/room/env", json.dumps({"temp": 25.4, "hum": 58.2}), qos=0)
    client.publish("bedroom/lamp/phone", json.dumps({"docked": True, "distance_cm": 4.1}), qos=1, retain=True)
    time.sleep(0.4)
    client.publish("bedroom/lamp/phone", json.dumps({"docked": False, "distance_cm": 28.5}), qos=1, retain=True)
    time.sleep(0.4)

    # 7. Dark room + Pi 5 TK0862 loud sound disturbance + ESP32-S3 KY-039 heartrate
    print("[test] 7) Dark room + TK0862 sound disturbance & KY-039 heartrate...")
    client.publish("bedroom/room/sound", json.dumps({"triggers": 8, "level": 40, "peak": 1, "detected": True}), qos=0)
    client.publish("bedroom/lamp/heartrate", json.dumps({"bpm": 68}), qos=1)
    time.sleep(0.8)

    # Restore docked & bright env
    client.publish("bedroom/lamp/phone", json.dumps({"docked": True, "distance_cm": 4.2}), qos=1, retain=True)
    client.publish("bedroom/lamp/light", json.dumps({"light": 72, "raw": 1146, "dark_do": 0}), qos=0)
    time.sleep(0.4)

    client.loop_stop()
    client.disconnect()

    expected = [
        ("bedroom/cmd/curtain", "open"),
        ("bedroom/cmd/curtain", "close"),
        ("bedroom/cmd/lamp", "color"),
        ("bedroom/cmd/lamp", "off"),
        ("bedroom/cmd/lamp", "on"),
        ("bedroom/cmd/lamp", "blink"),
        ("bedroom/cmd/alarm", "ring"),
        ("bedroom/cmd/alarm", "snooze"),
        ("bedroom/cmd/alarm", "stop"),
    ]
    missing = [
        e for e in expected
        if not any(t == e[0] and p.get("action") == e[1] for t, p in received)
    ]
    if missing:
        print(f"[test] FAIL: Missing expected commands: {missing}")
        return 1

    print("[test] PASS: All expected automation, RGB Hand-Roll, and Alarm Snooze commands received!")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Smart Bedroom IoT Simulator")
    parser.add_argument("--seed", action="store_true", help="Seed 7 days of historical data into InfluxDB")
    parser.add_argument("--live", action="store_true", help="Continuously publish live simulated MQTT telemetry")
    parser.add_argument("--test-rules", action="store_true", help="Run automated rules verification over MQTT")
    args = parser.parse_args()

    if args.seed:
        seed_history(days=7)
        if not args.live and not args.test_rules:
            return 0
    if args.test_rules:
        return run_test_rules()
    run_live()
    return 0


if __name__ == "__main__":
    sys.exit(main())
