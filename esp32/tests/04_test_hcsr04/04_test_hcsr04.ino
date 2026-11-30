/*
 * =============================================================================
 * Test 04: Ultrasonic Sensor Module HC-SR04 — ESP32-S3-N16R8
 * =============================================================================
 * การต่อสาย (Wiring):
 *   HC-SR04 VCC   ->  ESP32-S3 5V (หรือ 5VIN)
 *   HC-SR04 GND   ->  ESP32-S3 GND
 *   HC-SR04 TRIG  ->  ESP32-S3 GPIO 17
 *   HC-SR04 ECHO  ->  ผ่าน Voltage Divider 1kΩ + 2kΩ -> ESP32-S3 GPIO 18
 *
 *   ผัง Voltage Divider (สำคัญมาก! ขา ECHO จ่าย 5V, ESP32-S3 รับได้แค่ 3.3V):
 *     HC-SR04 [ECHO] (5V) ──[ 1 kΩ ]──┬──► ESP32-S3 [GPIO 18] (~3.33V)
 *                                     │
 *                                  [ 2 kΩ ]
 *                                     │
 *                                    GND
 *
 * Serial Monitor: 115200 baud
 * =============================================================================
 */

#include <Arduino.h>

#define PIN_US_TRIG    17
#define PIN_US_ECHO    18
#define US_TIMEOUT_US  30000UL  // Timeout ~5.1 เมตร

void setup() {
  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && (millis() - t0 < 3000)) delay(10);
  delay(200);

  pinMode(PIN_US_TRIG, OUTPUT);
  digitalWrite(PIN_US_TRIG, LOW);
  pinMode(PIN_US_ECHO, INPUT);

  Serial.println("\n=== Test 04: Ultrasonic HC-SR04 (ESP32-S3-N16R8) ===");
  Serial.println("ลองวางมือหรือกระดาษแข็งห่างจากหัวเซนเซอร์ 5 - 50 cm");
}

void loop() {
  // ส่งสัญญาณ Trigger 10 ไมโครวินาที
  digitalWrite(PIN_US_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_US_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_US_TRIG, LOW);

  unsigned long duration = pulseIn(PIN_US_ECHO, HIGH, US_TIMEOUT_US);

  if (duration == 0) {
    Serial.println("HC-SR04 | NO_ECHO / OUT_OF_RANGE (เช็กไฟ 5V และวงจร Divider ที่ GPIO 18)");
  } else {
    float distCm = (duration * 0.0343f) / 2.0f;
    Serial.printf("HC-SR04 | Distance = %6.1f cm (%6.0f mm) | pulse = %lu us\n",
                  distCm, distCm * 10.0f, duration);
  }

  delay(300);  // เว้นระยะ > 60 ms กันคลื่นสะท้อนซ้อนกัน
}
