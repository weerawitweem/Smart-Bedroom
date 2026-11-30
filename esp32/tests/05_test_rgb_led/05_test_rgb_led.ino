/*
 * =============================================================================
 * Test 05: RGB LED Module (4-pin Common Cathode) — ESP32-S3-N16R8
 * =============================================================================
 * การต่อสาย (Wiring):
 *   RGB GND / -  ->  ESP32-S3 GND
 *   RGB R        ->  ESP32-S3 GPIO 11
 *   RGB G        ->  ESP32-S3 GPIO 12
 *   RGB B        ->  ESP32-S3 GPIO 13
 *
 * ข้อควรระวัง:
 *   - ตรวจดูบนบอร์ด RGB ว่ามีตัวต้านทาน SMD ติดมาหรือไม่ (เช่น KY-016 มี / KY-009 ไม่มี)
 *   - หากไม่มีตัวต้านทานบนบอร์ด ให้ต่อตัวต้านทาน 220 Ω - 330 Ω อนุกรมทั้ง 3 ขา R, G, B
 *
 * รองรับ ESP32 Arduino Core 2.x และ 3.x | Serial Monitor: 115200 baud
 * =============================================================================
 */

#include <Arduino.h>
#include <esp_arduino_version.h>

#define PIN_RGB_R         11
#define PIN_RGB_G         12
#define PIN_RGB_B         13
#define RGB_COMMON_ANODE  false   // Common Cathode = false
#define RGB_PWM_FREQ      5000
#define RGB_PWM_RES       8       // 0..255

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
static void rgbInit() {
  ledcAttach(PIN_RGB_R, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttach(PIN_RGB_G, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttach(PIN_RGB_B, RGB_PWM_FREQ, RGB_PWM_RES);
}
static void rgbWriteRaw(uint8_t r, uint8_t g, uint8_t b) {
  ledcWrite(PIN_RGB_R, r);
  ledcWrite(PIN_RGB_G, g);
  ledcWrite(PIN_RGB_B, b);
}
#else
static void rgbInit() {
  ledcSetup(0, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcSetup(1, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcSetup(2, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttachPin(PIN_RGB_R, 0);
  ledcAttachPin(PIN_RGB_G, 1);
  ledcAttachPin(PIN_RGB_B, 2);
}
static void rgbWriteRaw(uint8_t r, uint8_t g, uint8_t b) {
  ledcWrite(0, r);
  ledcWrite(1, g);
  ledcWrite(2, b);
}
#endif

static void setRGB(uint8_t r, uint8_t g, uint8_t b) {
  if (RGB_COMMON_ANODE) {
    rgbWriteRaw(255 - r, 255 - g, 255 - b);
  } else {
    rgbWriteRaw(r, g, b);
  }
}

void setup() {
  rgbInit();
  setRGB(0, 0, 0);

  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && (millis() - t0 < 3000)) delay(10);
  delay(200);

  Serial.println("\n=== Test 05: RGB LED Common Cathode (ESP32-S3-N16R8) ===");
  Serial.println("สังเกตสีที่หลอดให้ตรงกับข้อความบน Serial Monitor (ถ้าสีสลับ ให้สลับสาย R/G/B)");
}

void loop() {
  Serial.println("RGB -> RED     (255, 0, 0)");
  setRGB(255, 0, 0);
  delay(800);

  Serial.println("RGB -> GREEN   (0, 255, 0)");
  setRGB(0, 255, 0);
  delay(800);

  Serial.println("RGB -> BLUE    (0, 0, 255)");
  setRGB(0, 0, 255);
  delay(800);

  Serial.println("RGB -> YELLOW  (255, 255, 0)");
  setRGB(255, 255, 0);
  delay(800);

  Serial.println("RGB -> CYAN    (0, 255, 255)");
  setRGB(0, 255, 255);
  delay(800);

  Serial.println("RGB -> MAGENTA (255, 0, 255)");
  setRGB(255, 0, 255);
  delay(800);

  Serial.println("RGB -> WHITE   (255, 255, 255)");
  setRGB(255, 255, 255);
  delay(800);

  Serial.println("RGB -> Smooth PWM Fade (R -> G -> B -> Off)");
  for (int v = 0; v <= 255; v += 5) { setRGB(v, 0, 0); delay(10); }
  for (int v = 0; v <= 255; v += 5) { setRGB(255 - v, v, 0); delay(10); }
  for (int v = 0; v <= 255; v += 5) { setRGB(0, 255 - v, v); delay(10); }
  for (int v = 255; v >= 0; v -= 5) { setRGB(0, 0, v); delay(10); }

  Serial.println("RGB -> OFF     (0, 0, 0)\n");
  setRGB(0, 0, 0);
  delay(1000);
}
