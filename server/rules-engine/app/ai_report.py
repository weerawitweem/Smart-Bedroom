from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, Field

from app.config import Settings

logger = logging.getLogger(__name__)


class SleepReportSchema(BaseModel):
    score: int = Field(..., ge=0, le=100, description="Overall sleep quality score from 0 to 100")
    summary: str = Field(
        ...,
        description="Concise Thai sleep quality summary and actionable advice (2-4 sentences)",
    )


def _generate_mock_report(metrics: dict[str, Any], report_date: str) -> tuple[int, str]:
    score = 92
    notes: list[str] = []

    temp_avg = metrics["environment"]["temp_c"]["avg"]
    hum_avg = metrics["environment"]["humidity_pct"]["avg"]
    disturbances = metrics["sound"]["disturbances"]
    pickups = metrics["phone"]["bedtime_pickups"]
    snoozes = metrics.get("alarm", {}).get("snooze_count", 0)
    hr = metrics.get("heartrate", {})
    pre_bpm = hr.get("pre_sleep_bpm")
    wake_bpm = hr.get("wake_up_bpm")

    if temp_avg is not None:
        if temp_avg > 27.5 or temp_avg < 20.0:
            score -= 10
            notes.append(f"อุณหภูมิห้องเฉลี่ย {temp_avg:.1f} °C อยู่นอกช่วงสบาย (22–26 °C)")
        else:
            notes.append(f"อุณหภูมิห้องเฉลี่ย {temp_avg:.1f} °C เหมาะสมต่อการนอน")

    if hum_avg is not None and (hum_avg > 70 or hum_avg < 35):
        score -= 6
        notes.append(f"ความชื้นเฉลี่ย {hum_avg:.0f}% ควรปรับให้อยู่ช่วง 40–60%")

    if disturbances > 0:
        score -= min(25, disturbances * 5)
        notes.append(f"พบเสียงรบกวนระหว่างนอน {disturbances} ครั้ง")
    else:
        notes.append("สภาพเสียงเงียบสงบตลอดคืน")

    if pickups > 0:
        score -= min(20, pickups * 7)
        notes.append(f"มีการหยิบมือถือออกจากแท่นหลังปิดไฟ {pickups} ครั้ง แนะนำวางมือถือทิ้งไว้บนแท่นก่อนนอน")
    else:
        notes.append("ไม่มีการหยิบมือถือเล่นหลังปิดไฟ")

    if snoozes > 0:
        score -= min(12, snoozes * 3)
        notes.append(f"มีการเลื่อนปลุก (Snooze) {snoozes} ครั้ง แนะนำเข้านอนเร็วขึ้นเล็กน้อยเพื่อให้ตื่นสดชื่น")

    if pre_bpm is not None and wake_bpm is not None:
        notes.append(f"ชีพจรก่อนนอน {pre_bpm:.0f} BPM และหลังตื่น {wake_bpm:.0f} BPM")

    if not notes:
        notes.append("ยังไม่มีข้อมูลเซนเซอร์เพียงพอในช่วงเวลาที่เลือก แต่ระบบบันทึกพร้อมทำงานแล้ว")
        score = 75

    score = max(0, min(100, int(round(score))))
    summary = f"สรุปการนอนวันที่ {report_date}: " + " · ".join(notes) + "."
    return score, summary


def generate_sleep_report(
    metrics: dict[str, Any],
    report_date: str,
    settings: Settings,
) -> dict[str, Any]:
    if settings.ai_mock_mode or not settings.gemini_api_key:
        score, summary = _generate_mock_report(metrics, report_date)
        return {
            "date": report_date,
            "score": score,
            "summary": summary,
            "source": "mock",
            "metrics": metrics,
        }

    prompt = (
        "คุณคือผู้ช่วยวิเคราะห์คุณภาพการนอนของระบบ Smart Bedroom IoT\n"
        f"วันที่สรุปผล: {report_date}\n"
        "ข้อมูลเซนเซอร์จากห้องนอน (SHT31 อุณหภูมิ/ความชื้น, TK0862 เสียง, LDR แสงสว่าง, HC-SR04 แท่นวางมือถือ, KY-039 ชีพจร, นาฬิกาปลุก Active Buzzer) ตลอดคืน (JSON):\n"
        f"{json.dumps(metrics, ensure_ascii=False, indent=2)}\n\n"
        "คำสั่ง:\n"
        "1. ประเมินคะแนนคุณภาพการนอน (score) เป็นจำนวนเต็ม 0-100 โดยพิจารณาจากอุณหภูมิ ความชื้น แสงสว่าง "
        "เสียงรบกวน (disturbances), ชีพจรก่อนนอน/หลังตื่น (heartrate), จำนวนครั้งที่หยิบมือถือหลังปิดไฟ (bedtime_pickups) และจำนวนครั้งที่เลื่อนปลุก (snooze_count)\n"
        "2. เขียนสรุปภาษาไทยที่กระชับ อ่านง่าย ความยาว 2-4 ประโยค (summary) โดยระบุจุดที่ดี จุดที่รบกวนการนอน "
        "และคำแนะนำที่ทำได้จริงสำหรับคืนถัดไป\n"
        "3. ตอบกลับเป็น JSON ที่มีเฉพาะคีย์ score และ summary เท่านั้น"
    )

    candidate_models = [m.strip() for m in settings.gemini_model.split(",") if m.strip()]
    last_exc: Exception | None = None

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=settings.gemini_api_key)
        for model_name in candidate_models:
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=SleepReportSchema,
                        temperature=0.4,
                    ),
                )
                parsed = SleepReportSchema.model_validate_json(response.text)
                return {
                    "date": report_date,
                    "score": parsed.score,
                    "summary": parsed.summary.strip(),
                    "source": f"gemini:{model_name}",
                    "metrics": metrics,
                }
            except Exception as exc:
                last_exc = exc
                logger.warning("Gemini model '%s' failed (%s); trying next fallback...", model_name, exc)
    except Exception as exc:
        last_exc = exc

    logger.error("All Gemini models failed; falling back to mock report: %s", last_exc)
    score, summary = _generate_mock_report(metrics, report_date)
    return {
        "date": report_date,
        "score": score,
        "summary": summary,
        "source": "mock_fallback",
        "error": str(last_exc) if last_exc else "unknown error",
        "metrics": metrics,
    }
