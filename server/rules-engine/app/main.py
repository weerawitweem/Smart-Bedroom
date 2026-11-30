from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import paho.mqtt.client as mqtt
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.ai_report import generate_sleep_report
from app.config import Settings
from app.influx_store import InfluxStore
from app.rules import RulesEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("rules-engine")

SUBSCRIBED_TOPICS = [
    ("bedroom/room/env", 0),
    ("bedroom/room/sound", 0),
    ("bedroom/room/gesture", 1),
    ("bedroom/room/info", 1),
    ("bedroom/lamp/light", 0),
    ("bedroom/lamp/phone", 1),
    ("bedroom/lamp/heartrate", 1),
    ("bedroom/lamp/state", 1),
    ("bedroom/+/status", 1),
    ("bedroom/cmd/report", 1),
    ("bedroom/cmd/alarm_control", 1),
]


class CurtainCommand(BaseModel):
    action: Literal["open", "close", "stop", "set_angle", "jog"]
    degrees: float | None = Field(default=None, ge=-1440.0, le=1440.0)


class LampCommand(BaseModel):
    action: Literal["on", "off", "dim", "blink", "toggle", "color"]
    level: int | None = Field(default=None, ge=0, le=100)
    times: int | None = Field(default=None, ge=1, le=10)
    hue: int | None = Field(default=None, ge=0, le=359)
    r: int | None = Field(default=None, ge=0, le=255)
    g: int | None = Field(default=None, ge=0, le=255)
    b: int | None = Field(default=None, ge=0, le=255)


class AlarmCommand(BaseModel):
    action: Literal["ring", "snooze", "stop", "beep"]
    minutes: int | None = Field(default=None, ge=1, le=60)
    times: int | None = Field(default=None, ge=1, le=10)


class AlarmConfigRequest(BaseModel):
    enabled: bool = True
    hour: int = Field(..., ge=0, le=23)
    minute: int = Field(..., ge=0, le=59)
    snooze_minutes: int | None = Field(default=None, ge=1, le=60)


class AlarmSnoozeRequest(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=60)


class AppRuntime:
    def __init__(self) -> None:
        self.settings = Settings()
        self.tz = ZoneInfo(self.settings.tz)
        self.store = InfluxStore(self.settings)
        self.mqtt_connected = False

        self.mqtt_client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="smart-bedroom-rules-engine",
        )
        self.mqtt_client.on_connect = self._on_connect
        self.mqtt_client.on_disconnect = self._on_disconnect
        self.mqtt_client.on_message = self._on_message
        self.mqtt_client.reconnect_delay_set(min_delay=1, max_delay=30)

        self.engine = RulesEngine(
            settings=self.settings,
            store=self.store,
            publish_fn=self._publish_json,
            report_trigger_fn=self.run_sleep_report,
        )
        self.scheduler = BackgroundScheduler(timezone=self.tz)

    def _publish_json(self, topic: str, payload: dict[str, Any], qos: int = 1, retain: bool = False) -> None:
        self.mqtt_client.publish(topic, json.dumps(payload), qos=qos, retain=retain)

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
            logger.info("Connected to Mosquitto at %s:%s", self.settings.mqtt_host, self.settings.mqtt_port)
            client.subscribe(SUBSCRIBED_TOPICS)
            logger.info("Subscribed to %d MQTT topics", len(SUBSCRIBED_TOPICS))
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
        logger.warning("Disconnected from Mosquitto (%s); will auto-reconnect", reason_code)

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            self.engine.handle_message(msg.topic, msg.payload)
        except Exception:
            logger.exception("Error handling MQTT message on %s", msg.topic)

    def _scheduled_alarm_trigger(self) -> None:
        if not self.engine.alarm_enabled:
            return
        logger.info("Scheduled daily alarm triggered!")
        self.engine.trigger_alarm(reason="daily_schedule")

    def reschedule_alarm_job(self) -> None:
        if self.scheduler.get_job("daily_alarm_clock") is not None:
            self.scheduler.remove_job("daily_alarm_clock")
        if self.engine.alarm_enabled:
            self.scheduler.add_job(
                self._scheduled_alarm_trigger,
                CronTrigger(
                    hour=self.engine.alarm_hour,
                    minute=self.engine.alarm_minute,
                    timezone=self.tz,
                ),
                id="daily_alarm_clock",
                replace_existing=True,
            )
            logger.info(
                "Scheduled daily alarm clock at %02d:%02d (%s, snooze=%dm)",
                self.engine.alarm_hour,
                self.engine.alarm_minute,
                self.settings.tz,
                self.engine.alarm_snooze_minutes,
            )
        else:
            logger.info("Daily alarm clock disabled")

    def run_sleep_report(
        self,
        hours: int | None = None,
        report_date: str | None = None,
    ) -> dict[str, Any]:
        window_hours = hours or self.settings.report_window_hours
        target_date = report_date or datetime.now(self.tz).strftime("%Y-%m-%d")

        logger.info("Generating AI sleep report for %s (window=%dh)...", target_date, window_hours)
        metrics = self.store.query_sleep_window(hours=window_hours)
        report = generate_sleep_report(metrics=metrics, report_date=target_date, settings=self.settings)

        self.store.write_sleep_report(
            report_date=report["date"],
            score=report["score"],
            summary=report["summary"],
        )
        self.engine.last_report = report
        logger.info(
            "Saved sleep_report date=%s score=%d source=%s",
            report["date"],
            report["score"],
            report["source"],
        )
        return report

    def start(self) -> None:
        self.mqtt_client.connect_async(self.settings.mqtt_host, self.settings.mqtt_port, keepalive=60)
        self.mqtt_client.loop_start()

        self.scheduler.add_job(
            self.run_sleep_report,
            CronTrigger(
                hour=self.settings.report_cron_hour,
                minute=self.settings.report_cron_minute,
                timezone=self.tz,
            ),
            id="nightly_sleep_report",
            replace_existing=True,
        )
        self.reschedule_alarm_job()
        self.scheduler.start()
        logger.info(
            "Scheduled nightly AI sleep report at %02d:%02d (%s)",
            self.settings.report_cron_hour,
            self.settings.report_cron_minute,
            self.settings.tz,
        )

    def stop(self) -> None:
        self.engine.close()
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()
        self.store.close()


runtime = AppRuntime()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    runtime.start()
    try:
        yield
    finally:
        runtime.stop()


app = FastAPI(
    title="Smart Bedroom IoT — Rules Engine, Alarm Clock & AI Sleep Report",
    version="2.0.0",
    lifespan=lifespan,
)

UI_HTML_PATH = Path(__file__).resolve().parent / "static" / "index.html"


@app.get("/", response_class=HTMLResponse)
def control_ui() -> HTMLResponse:
    if not UI_HTML_PATH.is_file():
        raise HTTPException(status_code=404, detail="Control UI not found")
    return HTMLResponse(
        content=UI_HTML_PATH.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/health")
def health() -> dict[str, Any]:
    influx_ok = runtime.store.ping()
    status = "ok" if (runtime.mqtt_connected and influx_ok) else "degraded"
    return {
        "status": status,
        "mqtt_connected": runtime.mqtt_connected,
        "influxdb_connected": influx_ok,
        "ai_mode": "mock" if (runtime.settings.ai_mock_mode or not runtime.settings.gemini_api_key) else runtime.settings.gemini_model,
    }


@app.get("/api/state")
def get_state() -> dict[str, Any]:
    return runtime.engine.snapshot()


@app.post("/api/report/generate")
def trigger_report(
    hours: int | None = Query(default=None, ge=1, le=168, description="Lookback window in hours"),
    report_date: str | None = Query(default=None, description="Override date tag (YYYY-MM-DD)"),
) -> dict[str, Any]:
    try:
        return runtime.run_sleep_report(hours=hours, report_date=report_date)
    except Exception as exc:
        logger.exception("Manual sleep report failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/cmd/curtain")
def command_curtain(cmd: CurtainCommand) -> dict[str, Any]:
    return runtime.engine.send_curtain_command(cmd.action, degrees=cmd.degrees, reason="http_api")


@app.post("/api/cmd/lamp")
def command_lamp(cmd: LampCommand) -> dict[str, Any]:
    return runtime.engine.send_lamp_command(
        action=cmd.action,
        level=cmd.level,
        times=cmd.times,
        hue=cmd.hue,
        r=cmd.r,
        g=cmd.g,
        b=cmd.b,
        reason="http_api",
    )


@app.get("/api/alarm")
def get_alarm() -> dict[str, Any]:
    return runtime.engine.alarm_snapshot()


@app.post("/api/alarm/config")
def configure_alarm(cfg: AlarmConfigRequest) -> dict[str, Any]:
    st = runtime.engine.configure_alarm(
        enabled=cfg.enabled,
        hour=cfg.hour,
        minute=cfg.minute,
        snooze_minutes=cfg.snooze_minutes,
    )
    runtime.reschedule_alarm_job()
    return st


@app.post("/api/alarm/trigger")
def trigger_alarm_now() -> dict[str, Any]:
    return runtime.engine.trigger_alarm(reason="http_api_demo")


@app.post("/api/alarm/snooze")
def snooze_alarm_now(req: AlarmSnoozeRequest | None = None) -> dict[str, Any]:
    mins = req.minutes if req is not None else None
    return runtime.engine.snooze_alarm(minutes=mins, reason="http_api")


@app.post("/api/alarm/stop")
def stop_alarm_now() -> dict[str, Any]:
    return runtime.engine.stop_alarm(reason="http_api")


@app.post("/api/cmd/alarm")
def command_alarm(cmd: AlarmCommand) -> dict[str, Any]:
    return runtime.engine.send_alarm_command(
        action=cmd.action,
        minutes=cmd.minutes,
        times=cmd.times,
        reason="http_api",
    )
