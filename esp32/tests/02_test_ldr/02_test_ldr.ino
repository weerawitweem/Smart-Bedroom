/*
 * =============================================================================
 * Test 02: LDR Photosensitive Sensor Module (4-pin) — ESP32-S3-N16R8
 * =============================================================================
 * การต่อสาย (Wiring):
 *   LDR VCC  ->  ESP32-S3 3V3      (ต้องใช้ 3.3V เท่านั้น!)
 *   LDR GND  ->  ESP32-S3 GND
 *   LDR AO   ->  ESP32-S3 GPIO 4   (ADC1_CH3)
 *   LDR DO   ->  ESP32-S3 GPIO 5
 *
 * วิธีทดสอบ:
 *   - เอามือปิดหัว LDR (มืด)       -> ค่า AO จะสูงขึ้น (ใกล้ 3000-4095), DO = 1
 *   - ส่องไฟฉายมือถือใส่ (สว่าง)    -> ค่า AO จะลดลง (ใกล้ 0-800), DO = 0
 *   - หมุน VR สีน้ำเงินบนโมดูลเพื่อปรับจุดตัดของขา DO
 *
 * Serial Monitor: 115200 baud
 * =============================================================================
 */

#include <Arduino.h>

#define PIN_LDR_AO  4   // ADC1_CH3 (ใช้งานพร้อม Wi-Fi ได้)
#define PIN_LDR_DO  5   // Digital threshold output

void setup() {
  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && (millis() - t0 < 3000)) delay(10);
  delay(200);

  analogReadResolution(12);  // 0..4095
  analogSetPinAttenuation(PIN_LDR_AO, ADC_11db);
  pinMode(PIN_LDR_AO, INPUT);
  pinMode(PIN_LDR_DO, INPUT);

  Serial.println("\n=== Test 02: LDR Photosensitive Module (ESP32-S3-N16R8) ===");
  Serial.println("ลองเอามือปิด (มืด -> AO สูง) แล้วส่องไฟใส่ (สว่าง -> AO ต่ำ)");
}

void loop() {
  int raw = analogRead(PIN_LDR_AO);
  uint32_t mv = analogReadMilliVolts(PIN_LDR_AO);
  int doState = digitalRead(PIN_LDR_DO);

  // โมดูล LDR ทั่วไป: ยิ่งสว่างค่า AO ยิ่งต่ำ -> แปลงเป็น % ความสว่างโดยประมาณ
  int brightnessPct = map(constrain(raw, 0, 4095), 4095, 0, 0, 100);

  Serial.printf("LDR | AO = %4d / 4095 (%4lu mV) | Bright ~ %3d%% | DO = %d (%s)\n",
                raw,
                (unsigned long)mv,
                brightnessPct,
                doState,
                doState == HIGH ? "DARK" : "BRIGHT");

  delay(300);
}
