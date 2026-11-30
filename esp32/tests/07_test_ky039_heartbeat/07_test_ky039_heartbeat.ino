/*
 * =============================================================================
 * Test 07: IR Heartbeat Sensor Module KY-039 (BPM Output) — ESP32-S3-N16R8
 * =============================================================================
 * การต่อสาย (Wiring):
 *   KY-039 S   ->  ESP32-S3 GPIO 7  (ADC1_CH6 — ใช้พร้อม Wi-Fi ได้)
 *   KY-039 +   ->  ESP32-S3 3V3     (ใช้ 3.3V เท่านั้น!)
 *   KY-039 -   ->  ESP32-S3 GND
 *
 * โหมดแสดงผล:
 *   - PLOTTER_MODE = false : แสดงตัวเลข BPM บน Serial Monitor
 *   - PLOTTER_MODE = true  : พล็อตกราฟเส้น BPM บน Serial Plotter
 *   (หรือพิมพ์ 'w' ใน Serial Monitor เพื่อสลับโหมดได้ทันที)
 *
 * Serial Monitor / Plotter: 115200 baud
 * =============================================================================
 */

#include <Arduino.h>
#include <math.h>

#define PIN_KY039     7       // ADC1_CH6
#define PLOTTER_MODE  false   // เปลี่ยนเป็น true เพื่อดูกราฟ BPM ใน Serial Plotter

// ค่าพารามิเตอร์กรองสัญญาณและจับชีพจร (20 ms = 1 คาบไฟบ้าน 50Hz)
const uint32_t SAMPLE_WINDOW_MS = 20;
const uint32_t MIN_IBI_MS       = 375;  // สูงสุด ~160 BPM
const uint32_t MAX_IBI_MS       = 1400; // ต่ำสุด ~43 BPM
const uint32_t BEAT_TIMEOUT_MS  = 2500; // เกิน 2.5 วิไม่มีชีพจร -> รีเซ็ตเป็น 0

const int BPM_AVG_SIZE = 5;
float bpmBuf[BPM_AVG_SIZE] = { 0 };
int bpmIdx = 0;
int bpmCount = 0;

float dcBaseline = 0.0f;
float smoothAC   = 0.0f;
float signalEnv  = 0.0f;
float prev1      = 0.0f;
float prev2      = 0.0f;

unsigned long lastBeatMs  = 0;
unsigned long lastPrintMs = 0;
bool plotterMode = PLOTTER_MODE;

float readIntegratedADC(uint32_t windowMs) {
  uint32_t sum = 0;
  uint32_t count = 0;
  unsigned long start = millis();

  while (millis() - start < windowMs) {
    sum += analogRead(PIN_KY039);
    count++;
    delayMicroseconds(200);
  }
  return (count > 0) ? ((float)sum / (float)count) : 0.0f;
}

float getAverageBPM() {
  if (bpmCount == 0) return 0.0f;
  float total = 0.0f;
  for (int i = 0; i < bpmCount; i++) {
    total += bpmBuf[i];
  }
  return total / (float)bpmCount;
}

void setup() {
  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && (millis() - t0 < 3000)) delay(10);
  delay(200);

  analogReadResolution(12);
  analogSetPinAttenuation(PIN_KY039, ADC_11db);
  pinMode(PIN_KY039, INPUT);

  dcBaseline = readIntegratedADC(SAMPLE_WINDOW_MS);

  if (!plotterMode) {
    Serial.println("\n=== Test 07: KY-039 BPM Monitor (ESP32-S3-N16R8) ===");
    Serial.println("วางปลายนิ้วแตะเบาๆ คั่นระหว่างหลอดใสกับตัวรับสีดำ แล้วถือให้นิ่ง... (พิมพ์ 'w' สลับ Plotter)");
  }
}

void loop() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == 'w' || c == 'W') {
      plotterMode = !plotterMode;
      if (!plotterMode) Serial.println("\n[MODE] Serial Monitor BPM Mode");
    }
  }

  // 1. อ่านค่าเฉลี่ยในช่วง 20 ms (หักล้างสัญญาณรบกวนไฟบ้าน 50Hz)
  float raw = readIntegratedADC(SAMPLE_WINDOW_MS);
  unsigned long now = millis();

  // 2. แยกคลื่นชีพจร (AC) และปรับเกณฑ์ (Threshold) อัตโนมัติอยู่เบื้องหลัง
  dcBaseline = 0.95f * dcBaseline + 0.05f * raw;
  float ac   = raw - dcBaseline;
  smoothAC   = 0.60f * smoothAC + 0.40f * ac;

  float clampedAbs = fminf(fabsf(smoothAC), 80.0f);
  signalEnv = 0.96f * signalEnv + 0.04f * clampedAbs;
  float threshold = fmaxf(2.0f, signalEnv * 1.15f);

  // 3. ตรวจจับยอดคลื่นและคำนวณ BPM
  bool beatDetected = false;
  if (prev1 > prev2 && prev1 >= smoothAC && prev1 > threshold) {
    if (lastBeatMs == 0) {
      lastBeatMs = now;
    } else {
      unsigned long ibi = now - lastBeatMs;
      if (ibi >= MIN_IBI_MS && ibi <= MAX_IBI_MS) {
        float instBpm = 60000.0f / (float)ibi;
        bpmBuf[bpmIdx] = instBpm;
        bpmIdx = (bpmIdx + 1) % BPM_AVG_SIZE;
        if (bpmCount < BPM_AVG_SIZE) bpmCount++;

        lastBeatMs = now;
        beatDetected = true;
      } else if (ibi > MAX_IBI_MS) {
        lastBeatMs = now;
      }
    }
  }

  prev2 = prev1;
  prev1 = smoothAC;

  // รีเซ็ตค่า BPM หากไม่มีสัญญาณเกิน 2.5 วินาที
  if (lastBeatMs != 0 && (now - lastBeatMs > BEAT_TIMEOUT_MS)) {
    lastBeatMs = 0;
    bpmCount = 0;
    bpmIdx = 0;
  }

  // 4. แสดงผลเฉพาะ BPM
  float avgBpm = getAverageBPM();

  if (plotterMode) {
    Serial.printf("BPM:%.1f\n", avgBpm);
  } else {
    if (beatDetected) {
      Serial.printf("BPM: %.1f\n", avgBpm);
      lastPrintMs = now;
    } else if (now - lastPrintMs >= 1000) {
      lastPrintMs = now;
      if (bpmCount > 0) {
        Serial.printf("BPM: %.1f\n", avgBpm);
      } else {
        Serial.println("BPM: -- (รอสัญญาณชีพจร)");
      }
    }
  }
}
