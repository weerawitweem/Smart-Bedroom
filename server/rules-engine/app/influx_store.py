from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

from app.config import Settings

logger = logging.getLogger(__name__)


class InfluxStore:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = InfluxDBClient(
            url=settings.influxdb_url,
            token=settings.influxdb_token,
            org=settings.influxdb_org,
            timeout=10_000,
        )
        self.write_api = self.client.write_api(write_options=SYNCHRONOUS)
        self.query_api = self.client.query_api()

    def close(self) -> None:
        self.client.close()

    def ping(self) -> bool:
        try:
            return bool(self.client.ping())
        except Exception as exc:
            logger.warning("InfluxDB ping failed: %s", exc)
            return False

    def write_sleep_event(
        self,
        event_type: str,
        device: str = "lamp",
        level: float | None = None,
    ) -> None:
        point = (
            Point("sleep_event")
            .tag("type", event_type)
            .tag("device", device)
            .field("count", 1)
            .time(datetime.now(timezone.utc), WritePrecision.MS)
        )
        if level is not None:
            point = point.field("level", float(level))
        self.write_api.write(bucket=self.settings.influxdb_bucket, record=point)

    def write_sleep_report(
        self,
        report_date: str,
        score: int,
        summary: str,
        timestamp: datetime | None = None,
    ) -> None:
        ts = timestamp or datetime.now(timezone.utc)
        point = (
            Point("sleep_report")
            .tag("date", report_date)
            .field("score", int(score))
            .field("summary", str(summary))
            .time(ts, WritePrecision.S)
        )
        self.write_api.write(bucket=self.settings.influxdb_bucket, record=point)

    def _query_single_number(self, flux: str) -> float | None:
        tables = self.query_api.query(flux, org=self.settings.influxdb_org)
        for table in tables:
            for record in table.records:
                val = record.get_value()
                if val is not None:
                    return float(val)
        return None

    def _query_field_stats(self, measurement: str, field: str, hours: int) -> dict[str, float | None]:
        bucket = self.settings.influxdb_bucket
        base = (
            f'from(bucket: "{bucket}") '
            f"|> range(start: -{hours}h) "
            f'|> filter(fn: (r) => r._measurement == "{measurement}" and r._field == "{field}") '
            f"|> group()"
        )
        avg_val = self._query_single_number(f"{base} |> mean()")
        min_val = self._query_single_number(f"{base} |> min()")
        max_val = self._query_single_number(f"{base} |> max()")
        return {
            "avg": round(avg_val, 2) if avg_val is not None else None,
            "min": round(min_val, 2) if min_val is not None else None,
            "max": round(max_val, 2) if max_val is not None else None,
        }

    def _query_event_sum(self, event_type: str, hours: int) -> int:
        bucket = self.settings.influxdb_bucket
        val = self._query_single_number(
            f'from(bucket: "{bucket}") '
            f"|> range(start: -{hours}h) "
            f'|> filter(fn: (r) => r._measurement == "sleep_event" and r.type == "{event_type}" and r._field == "count") '
            f"|> group() |> sum()"
        )
        return int(val or 0)

    def query_sleep_window(self, hours: int = 12) -> dict[str, Any]:
        bucket = self.settings.influxdb_bucket

        temp_stats = self._query_field_stats("env", "temp", hours)
        hum_stats = self._query_field_stats("env", "hum", hours)
        light_stats = self._query_field_stats("light", "light", hours)
        sound_stats = self._query_field_stats("sound", "level", hours)

        hr_base = (
            f'from(bucket: "{bucket}") '
            f"|> range(start: -{hours}h) "
            f'|> filter(fn: (r) => r._measurement == "heartrate" and r._field == "bpm") '
            f"|> group()"
        )
        pre_sleep_bpm = self._query_single_number(f"{hr_base} |> first()")
        wake_up_bpm = self._query_single_number(f"{hr_base} |> last()")
        avg_bpm = self._query_single_number(f"{hr_base} |> mean()")

        phone_pickups = self._query_event_sum("phone_pickup", hours)
        disturbances = self._query_event_sum("disturbance", hours)
        alarm_snoozes = self._query_event_sum("alarm_snooze", hours)

        return {
            "window_hours": hours,
            "environment": {
                "temp_c": temp_stats,
                "humidity_pct": hum_stats,
                "light_pct": light_stats,
            },
            "sound": {
                "activity_pct": sound_stats,
                "disturbances": disturbances,
            },
            "heartrate": {
                "pre_sleep_bpm": round(pre_sleep_bpm, 1) if pre_sleep_bpm is not None else None,
                "wake_up_bpm": round(wake_up_bpm, 1) if wake_up_bpm is not None else None,
                "avg_bpm": round(avg_bpm, 1) if avg_bpm is not None else None,
            },
            "phone": {
                "bedtime_pickups": phone_pickups,
            },
            "alarm": {
                "snooze_count": alarm_snoozes,
            },
        }
