/*
 * =============================================================================
 * Smart Bedroom IoT — ESP32-S3-N16R8 Hardware Test Sketch (6 Modules)
 * =============================================================================
 * ทดสอบอุปกรณ์ทั้ง 6 ตัวบนบอร์ด ESP32-S3-N16R8 (16MB Flash + 8MB OPI PSRAM)
 * รองรับ ESP32 Arduino Core 2.x และ 3.x | ไม่ต้องติดตั้ง Library ภายนอกเพิ่ม
 * (หมายเหตุ: SHT31 และ Sound TK0862 ย้ายไปอยู่บน Raspberry Pi 5 แล้ว ดู pi/test_hardware.py)
 *
 * การตั้งค่า Arduino IDE สำหรับ ESP32-S3-N16R8:
 *   - Board           : ESP32S3 Dev Module
 *   - Flash Size      : 16MB (128Mb)
 *   - PSRAM           : OPI PSRAM
 *   - USB CDC On Boot : Enabled (ถ้าเสียบสายที่ช่อง USB/OTG)
 *                       Disabled (ถ้าเสียบสายที่ช่อง COM/UART)
 *   - Serial Monitor  : 115200 baud
 *
 * ขาที่เลือกใช้ทั้งหมดปลอดภัยสำหรับ ESP32-S3-N16R8:
 *   - หลีกเลี่ยงขา Strapping (0, 3, 45, 46), Native USB (19, 20),
 *     Flash/OPI PSRAM (26-37), UART0 (43, 44) และ LED บนบอร์ด (38, 48)
 *
 * อุปกรณ์และขาที่ใช้งาน:
 *   1. LDR Photosensitive (4-pin)     : AO -> GPIO 4 (ADC1), DO -> GPIO 5 (VCC = 3V3)
 *   2. Ultrasonic HC-SR04             : TRIG -> GPIO 17, ECHO -> GPIO 18 ผ่าน Voltage Divider 1k+2k (VCC = 5V)
 *   3. RGB LED (4-pin Common Cathode) : R -> GPIO 11, G -> GPIO 12, B -> GPIO 13 (Common -> GND)
 *   4. Active Buzzer Module (3.3-5V)  : I/O -> GPIO 14 (VCC = 3V3)
 *   5. KY-039 IR Heartbeat Sensor     : S -> GPIO 7 (ADC1_CH6, VCC = 3V3)
 *   6. 4-Digit LED Display (TM1637)   : CLK -> GPIO 8, DIO -> GPIO 9 (VCC = 3V3)
 *
 * คำสั่งใน Serial Monitor (115200 baud):
 *   a = ทดสอบ Actuator ทั้งหมด (RGB แดง->เขียว->น้ำเงิน->ขาว + Buzzer 2 ครั้ง)
 *   r / g / b / w / o = เปิดไฟ RGB สี แดง / เขียว / น้ำเงิน / ขาว / ปิด
 *   f = ทดสอบหรี่ไฟ PWM ไล่สีวงล้อ RGB (HSV 0..360°)
 *   z = ทดสอบเสียงปลุก Buzzer 3 ครั้ง
 *   i = สลับโหมด Buzzer (Active-LOW <-> Active-HIGH) *กดถ้า Buzzer ดังค้าง*
 *   m = เปิด/ปิดโหมดตอบสนองอัตโนมัติ (วางมือถือ < 8cm -> เขียว, ห้องมืด -> เหลืองวอร์ม)
 *   p = หยุด/เล่นการแสดงผลค่าเซนเซอร์ชั่วคราว
 *   h = แสดงรายการคำสั่งทั้งหมด
 * =============================================================================
 */

#include <Arduino.h>
#include <ctype.h>
#include <math.h>
#include <esp_arduino_version.h>

// =============================================================================
// Pin Configuration — ESP32-S3-N16R8 Safe GPIOs
// =============================================================================
// 1. LDR Photosensitive Module (4-pin: VCC=3V3, GND, DO, AO)
#define PIN_LDR_AO         4    // ADC1_CH3 (ใช้งานพร้อม Wi-Fi ได้)
#define PIN_LDR_DO         5    // Digital output (ปรับความไวที่ VR สีน้ำเงิน)

// 2. Ultrasonic Sensor HC-SR04 (VCC=5V, GND, TRIG, ECHO ผ่าน 1kΩ + 2kΩ Divider!)
#define PIN_US_TRIG        17
#define PIN_US_ECHO        18

// 3. RGB LED Module (4-pin Common Cathode: R, G, B, GND/-)
#define PIN_RGB_R          11
#define PIN_RGB_G          12
#define PIN_RGB_B          13
#define RGB_COMMON_ANODE   false
#define RGB_PWM_FREQ       5000
#define RGB_PWM_RES        8    // 8-bit: 0..255

// 4. Active Buzzer Module 3.3-5V (VCC=3V3, GND, I/O)
#define PIN_BUZZER         14
#define BUZZER_ACTIVE_LOW_DEFAULT true

// 5. KY-039 IR Heartbeat Sensor (VCC=3V3!, GND, S -> ADC1_CH6)
#define PIN_HEARTBEAT_AO   7

// 6. 4-Digit LED Display TM1637 (VCC=3V3, GND, CLK=GPIO 8, DIO=GPIO 9)
#define PIN_TM1637_CLK     8
#define PIN_TM1637_DIO     9

// Sampling / Display Interval
#define PRINT_INTERVAL_MS  500
#define US_TIMEOUT_US      30000UL  // ~5.1 เมตร

// =============================================================================
// ESP32 Arduino Core 2.x / 3.x Compatible LEDC PWM Wrapper for RGB LED
// =============================================================================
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
#define RGB_CH_R 0
#define RGB_CH_G 1
#define RGB_CH_B 2
static void rgbInit() {
  ledcSetup(RGB_CH_R, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcSetup(RGB_CH_G, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcSetup(RGB_CH_B, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttachPin(PIN_RGB_R, RGB_CH_R);
  ledcAttachPin(PIN_RGB_G, RGB_CH_G);
  ledcAttachPin(PIN_RGB_B, RGB_CH_B);
}
static void rgbWriteRaw(uint8_t r, uint8_t g, uint8_t b) {
  ledcWrite(RGB_CH_R, r);
  ledcWrite(RGB_CH_G, g);
  ledcWrite(RGB_CH_B, b);
}
#endif

static void setRGB(uint8_t r, uint8_t g, uint8_t b) {
  if (RGB_COMMON_ANODE) {
    rgbWriteRaw(255 - r, 255 - g, 255 - b);
  } else {
    rgbWriteRaw(r, g, b);
  }
}

static void hueToRgb(float hueDeg, uint8_t& outR, uint8_t& outG, uint8_t& outB) {
  float h = fmodf(hueDeg, 360.0f);
  if (h < 0.0f) h += 360.0f;
  float sector = h / 60.0f;
  int i = (int)floorf(sector) % 6;
  float f = sector - floorf(sector);
  uint8_t rising  = (uint8_t)roundf(f * 255.0f);
  uint8_t falling = (uint8_t)roundf((1.0f - f) * 255.0f);

  switch (i) {
    case 0: outR = 255;     outG = rising;  outB = 0;       break;
    case 1: outR = falling; outG = 255;     outB = 0;       break;
    case 2: outR = 0;       outG = 255;     outB = rising;  break;
    case 3: outR = 0;       outG = falling; outB = 255;     break;
    case 4: outR = rising;  outG = 0;       outB = 255;     break;
    default: outR = 255;    outG = 0;       outB = falling; break;
  }
}

// =============================================================================
// Active Buzzer Helpers
// =============================================================================
bool buzzerActiveLow = BUZZER_ACTIVE_LOW_DEFAULT;

static void setBuzzer(bool on) {
  int level = buzzerActiveLow ? (on ? LOW : HIGH) : (on ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, level);
}

static void beepBuzzer(int times, int onMs, int offMs) {
  for (int i = 0; i < times; i++) {
    setBuzzer(true);
    delay(onMs);
    setBuzzer(false);
    if (i < times - 1) {
      delay(offMs);
    }
  }
}

// =============================================================================
// 4-Digit LED Display (TM1637 — Built-in Driver)
// =============================================================================
static const uint8_t TM1637_DIGITS[10] = {
  0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F
};
static void tmDelay() { delayMicroseconds(50); }
static void tmStart() {
  digitalWrite(PIN_TM1637_CLK, HIGH); digitalWrite(PIN_TM1637_DIO, HIGH); tmDelay();
  digitalWrite(PIN_TM1637_DIO, LOW); tmDelay();
}
static void tmStop() {
  digitalWrite(PIN_TM1637_CLK, LOW); tmDelay();
  digitalWrite(PIN_TM1637_DIO, LOW); tmDelay();
  digitalWrite(PIN_TM1637_CLK, HIGH); tmDelay();
  digitalWrite(PIN_TM1637_DIO, HIGH); tmDelay();
}
static void tmWriteByte(uint8_t b) {
  for (uint8_t i = 0; i < 8; i++) {
    digitalWrite(PIN_TM1637_CLK, LOW); tmDelay();
    digitalWrite(PIN_TM1637_DIO, (b & 0x01) ? HIGH : LOW); tmDelay();
    digitalWrite(PIN_TM1637_CLK, HIGH); tmDelay();
    b >>= 1;
  }
  digitalWrite(PIN_TM1637_CLK, LOW);
  pinMode(PIN_TM1637_DIO, INPUT_PULLUP); tmDelay();
  digitalWrite(PIN_TM1637_CLK, HIGH); tmDelay();
  digitalWrite(PIN_TM1637_CLK, LOW);
  pinMode(PIN_TM1637_DIO, OUTPUT);
}
static void tmShowTime(int mins, int secs, bool colonOn) {
  mins = constrain(mins, 0, 99);
  secs = constrain(secs, 0, 99);
  tmStart(); tmWriteByte(0x40); tmStop();
  tmStart();
  tmWriteByte(0xC0);
  tmWriteByte(TM1637_DIGITS[mins / 10]);
  tmWriteByte(TM1637_DIGITS[mins % 10] | (colonOn ? 0x80 : 0));
  tmWriteByte(TM1637_DIGITS[secs / 10]);
  tmWriteByte(TM1637_DIGITS[secs % 10]);
  tmStop();
  tmStart(); tmWriteByte(0x88 | 4); tmStop();
}

// =============================================================================
// Ultrasonic HC-SR04 Measurement
// =============================================================================
static float readUltrasonicCm() {
  digitalWrite(PIN_US_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_US_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_US_TRIG, LOW);

  unsigned long duration = pulseIn(PIN_US_ECHO, HIGH, US_TIMEOUT_US);
  if (duration == 0) {
    return -1.0f;
  }
  return (duration * 0.0343f) / 2.0f;
}

// =============================================================================
// Actuator Self-Test Sequences
// =============================================================================
static void runRgbColorWheelTest() {
  Serial.println("[RGB] Sweeping HSV color wheel 0..360 deg...");
  for (int hue = 0; hue <= 360; hue += 4) {
    uint8_t r, g, b;
    hueToRgb((float)hue, r, g, b);
    setRGB(r, g, b);
    delay(18);
  }
  setRGB(0, 0, 0);
  Serial.println("[RGB] Color wheel sweep complete.");
}

static void runActuatorSelfTest() {
  Serial.println("\n[TEST] RGB LED -> RED");
  setRGB(255, 0, 0);
  delay(350);

  Serial.println("[TEST] RGB LED -> GREEN");
  setRGB(0, 255, 0);
  delay(350);

  Serial.println("[TEST] RGB LED -> BLUE");
  setRGB(0, 0, 255);
  delay(350);

  Serial.println("[TEST] RGB LED -> WHITE");
  setRGB(255, 255, 255);
  delay(350);

  Serial.println("[TEST] RGB LED -> OFF");
  setRGB(0, 0, 0);

  Serial.printf("[TEST] Active Buzzer 2x beep (mode=%s)\n",
                buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
  beepBuzzer(2, 120, 120);

  Serial.println("[TEST] 4-Digit TM1637 -> 88:88 -> 05:00");
  tmShowTime(88, 88, true);
  delay(400);
  tmShowTime(5, 0, true);
  Serial.println("[TEST] Actuator self-test done!\n");
}

static void printHelp() {
  Serial.println("\n================ Serial Test Commands ================");
  Serial.println("  a : ทดสอบ RGB (R->G->B->W) + Buzzer 2 ครั้ง");
  Serial.println("  r : RGB สีแดง (Red)");
  Serial.println("  g : RGB สีเขียว (Green)");
  Serial.println("  b : RGB สีน้ำเงิน (Blue)");
  Serial.println("  w : RGB สีขาว (White)");
  Serial.println("  o : ปิดไฟ RGB (Off)");
  Serial.println("  f : ทดสอบไล่วงล้อสี HSV 0..360 องศา");
  Serial.println("  z : ทดสอบเสียงนาฬิกาปลุก Buzzer 3 ครั้ง");
  Serial.printf("  i : สลับโหมด Buzzer Active-LOW / Active-HIGH (ตอนนี้: %s)\n",
                buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
  Serial.println("  m : เปิด/ปิด Interactive Mode (วางมือถือ <8cm -> เขียว, มืด -> เหลืองวอร์ม)");
  Serial.println("  p : หยุดชั่วคราว / แสดงผลต่อ");
  Serial.println("  h : แสดงเมนูคำสั่งนี้");
  Serial.println("======================================================\n");
}

// =============================================================================
// Runtime State & Serial Command Handler
// =============================================================================
bool paused = false;
bool interactiveMode = false;
unsigned long lastPrintMs = 0;

static void handleSerialInput() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r' || c == '\n' || c == ' ') continue;

    switch (tolower((unsigned char)c)) {
      case 'a': runActuatorSelfTest(); break;
      case 'r': interactiveMode = false; setRGB(255, 0, 0); Serial.println("[RGB] RED"); break;
      case 'g': interactiveMode = false; setRGB(0, 255, 0); Serial.println("[RGB] GREEN"); break;
      case 'b': interactiveMode = false; setRGB(0, 0, 255); Serial.println("[RGB] BLUE"); break;
      case 'w': interactiveMode = false; setRGB(255, 255, 255); Serial.println("[RGB] WHITE"); break;
      case 'o': interactiveMode = false; setRGB(0, 0, 0); Serial.println("[RGB] OFF"); break;
      case 'f': interactiveMode = false; runRgbColorWheelTest(); break;
      case 'z':
        Serial.printf("[BUZZER] Alarm beep 3x (mode=%s)\n",
                      buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
        beepBuzzer(3, 120, 100);
        break;
      case 'i':
        buzzerActiveLow = !buzzerActiveLow;
        setBuzzer(false);
        Serial.printf("[BUZZER] Switched polarity -> %s (Buzzer set OFF)\n",
                      buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
        break;
      case 'm':
        interactiveMode = !interactiveMode;
        if (!interactiveMode) setRGB(0, 0, 0);
        Serial.printf("[MODE] Interactive sensor->RGB mode: %s\n",
                      interactiveMode ? "ON" : "OFF");
        break;
      case 'p':
        paused = !paused;
        Serial.printf("[STREAM] Sensor output: %s\n", paused ? "PAUSED" : "RESUMED");
        break;
      case 'h':
        printHelp();
        break;
      default:
        Serial.printf("[CMD] Unknown command '%c' (พิมพ์ 'h' ดูเมนู)\n", c);
        break;
    }
  }
}

// =============================================================================
// Setup & Main Loop
// =============================================================================
void setup() {
  setBuzzer(false);
  pinMode(PIN_BUZZER, OUTPUT);
  setBuzzer(false);

  rgbInit();
  setRGB(0, 0, 0);

  pinMode(PIN_TM1637_CLK, OUTPUT);
  pinMode(PIN_TM1637_DIO, OUTPUT);
  digitalWrite(PIN_TM1637_CLK, HIGH);
  digitalWrite(PIN_TM1637_DIO, HIGH);

  Serial.begin(115200);
  unsigned long serialWaitStart = millis();
  while (!Serial && (millis() - serialWaitStart < 3000)) {
    delay(10);
  }
  delay(300);

  analogReadResolution(12);
  analogSetPinAttenuation(PIN_LDR_AO, ADC_11db);
  analogSetPinAttenuation(PIN_HEARTBEAT_AO, ADC_11db);
  pinMode(PIN_LDR_AO, INPUT);
  pinMode(PIN_LDR_DO, INPUT);
  pinMode(PIN_HEARTBEAT_AO, INPUT);

  pinMode(PIN_US_TRIG, OUTPUT);
  digitalWrite(PIN_US_TRIG, LOW);
  pinMode(PIN_US_ECHO, INPUT);

  Serial.println("\n==========================================================");
  Serial.println("  Smart Bedroom IoT — ESP32-S3-N16R8 6-Module Tester");
  Serial.println("==========================================================");
  Serial.println("* ถ้า Buzzer ดังค้าง ให้พิมพ์ 'i' ใน Serial Monitor ทันที *");

  runActuatorSelfTest();
  printHelp();
  lastPrintMs = millis();
}

void loop() {
  handleSerialInput();

  unsigned long now = millis();
  if (paused || (now - lastPrintMs < PRINT_INTERVAL_MS)) {
    return;
  }
  lastPrintMs = now;

  int ldrRaw = analogRead(PIN_LDR_AO);
  uint32_t ldrMv = analogReadMilliVolts(PIN_LDR_AO);
  int ldrDo = digitalRead(PIN_LDR_DO);
  int brightPct = map(constrain(ldrRaw, 0, 4095), 4095, 0, 0, 100);

  float distCm = readUltrasonicCm();
  bool docked = (distCm >= 0.5f && distCm <= 8.0f);
  int hrRaw = analogRead(PIN_HEARTBEAT_AO);
  uint32_t hrMv = analogReadMilliVolts(PIN_HEARTBEAT_AO);

  Serial.printf("LDR: %3d%% (AO=%4d %4lumV DO=%d) | ",
                brightPct, ldrRaw, (unsigned long)ldrMv, ldrDo);

  if (distCm >= 0.0f) {
    Serial.printf("HC-SR04: %6.1f cm [%s] | ", distCm, docked ? "DOCKED" : "EMPTY ");
  } else {
    Serial.print("HC-SR04: NO_ECHO  [EMPTY ] | ");
  }

  Serial.printf("KY-039: AO=%4d (%4lumV)\n", hrRaw, (unsigned long)hrMv);

  if (interactiveMode) {
    if (docked) {
      setRGB(0, 200, 60);        // วางมือถือบนแท่น (< 8 cm) -> เขียว
    } else if (brightPct < 25) {
      setRGB(255, 160, 0);       // ห้องมืด -> เหลืองวอร์ม
    } else {
      setRGB(0, 80, 180);        // ปกติ -> ฟ้าอ่อน
    }
  }
}
