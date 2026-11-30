/*
 * =============================================================================
 * Test 08: 4-Digit LED Display (TM1637) — ESP32-S3-N16R8
 * =============================================================================
 * ไม่ต้องติดตั้ง Library ภายนอกเพิ่ม (ใช้ไดรเวอร์ TM1637 ในตัว)
 *
 * การต่อสาย (Wiring):
 *   TM1637 VCC  ->  ESP32-S3 3V3   (ใช้ 3.3V ปลอดภัยกับขา GPIO)
 *   TM1637 GND  ->  ESP32-S3 GND
 *   TM1637 CLK  ->  ESP32-S3 GPIO 8
 *   TM1637 DIO  ->  ESP32-S3 GPIO 9
 *
 * คำสั่งใน Serial Monitor (115200 baud):
 *   + : บวกเวลา Snooze +5 นาที (ทดสอบบวกทบเหมือนท่า thumbs_up)
 *   s : เริ่มนับถอยหลังสั้นๆ 00:15 (เทสต์ตอนนับถึง 00:00 ได้ไว)
 *   r : รีเซ็ตเป็น 05:00
 *   a : ทดสอบหน้าจอตอนปลุก (กะพริบสลับ ALrM / 00:00)
 *   o : แสดง OFF (เหมือนตอนปิดปลุก)
 *   t : ทดสอบหลอดทุกหลัก 88:88 + ไล่ความสว่าง 0..7
 *   0-7 : ปรับระดับความสว่างหน้าจอ (0=หรี่สุด, 7=สว่างสุด)
 *   h : แสดงเมนูคำสั่ง
 * =============================================================================
 */

#include <Arduino.h>
#include <ctype.h>

#define PIN_TM1637_CLK  8
#define PIN_TM1637_DIO  9

static const uint8_t DIGITS[10] = {
  0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F
};
static const uint8_t SEG_COLON = 0x80;
static const uint8_t SEG_BLANK = 0x00;
static const uint8_t SEG_A     = 0x77;
static const uint8_t SEG_L     = 0x38;
static const uint8_t SEG_r     = 0x50;
static const uint8_t SEG_M     = 0x37;
static const uint8_t SEG_O     = 0x3F;
static const uint8_t SEG_F     = 0x71;

enum DisplayMode {
  MODE_SNOOZE,
  MODE_ALARM,
  MODE_OFF
};

DisplayMode mode = MODE_SNOOZE;
uint8_t brightness = 4;     // 0..7
int remainingSec = 5 * 60;  // เริ่มที่ 05:00
unsigned long lastTickMs = 0;

static void tmDelay() { delayMicroseconds(50); }

static void tmStart() {
  digitalWrite(PIN_TM1637_CLK, HIGH);
  digitalWrite(PIN_TM1637_DIO, HIGH);
  tmDelay();
  digitalWrite(PIN_TM1637_DIO, LOW);
  tmDelay();
}

static void tmStop() {
  digitalWrite(PIN_TM1637_CLK, LOW);
  tmDelay();
  digitalWrite(PIN_TM1637_DIO, LOW);
  tmDelay();
  digitalWrite(PIN_TM1637_CLK, HIGH);
  tmDelay();
  digitalWrite(PIN_TM1637_DIO, HIGH);
  tmDelay();
}

static bool tmWriteByte(uint8_t b) {
  for (uint8_t i = 0; i < 8; i++) {
    digitalWrite(PIN_TM1637_CLK, LOW);
    tmDelay();
    digitalWrite(PIN_TM1637_DIO, (b & 0x01) ? HIGH : LOW);
    tmDelay();
    digitalWrite(PIN_TM1637_CLK, HIGH);
    tmDelay();
    b >>= 1;
  }
  digitalWrite(PIN_TM1637_CLK, LOW);
  pinMode(PIN_TM1637_DIO, INPUT_PULLUP);
  tmDelay();
  digitalWrite(PIN_TM1637_CLK, HIGH);
  tmDelay();
  bool ack = (digitalRead(PIN_TM1637_DIO) == LOW);
  digitalWrite(PIN_TM1637_CLK, LOW);
  pinMode(PIN_TM1637_DIO, OUTPUT);
  return ack;
}

static bool tmShowRaw(uint8_t d0, uint8_t d1, uint8_t d2, uint8_t d3, uint8_t br) {
  tmStart();
  bool ok1 = tmWriteByte(0x40);
  tmStop();

  tmStart();
  bool ok2 = tmWriteByte(0xC0);
  tmWriteByte(d0);
  tmWriteByte(d1);
  tmWriteByte(d2);
  tmWriteByte(d3);
  tmStop();

  tmStart();
  bool ok3 = tmWriteByte(0x88 | (br & 0x07));
  tmStop();
  return ok1 && ok2 && ok3;
}

static bool showTime(int mins, int secs, bool colonOn, uint8_t br) {
  mins = constrain(mins, 0, 99);
  secs = constrain(secs, 0, 99);
  return tmShowRaw(
    DIGITS[mins / 10],
    DIGITS[mins % 10] | (colonOn ? SEG_COLON : 0),
    DIGITS[secs / 10],
    DIGITS[secs % 10],
    br
  );
}

static void runSegmentTest() {
  Serial.println("[TEST] ทดสอบติดครบทุกหลัก 88:88 (ไล่ความสว่าง 0 -> 7)...");
  bool ackOk = true;
  for (uint8_t br = 0; br <= 7; br++) {
    ackOk &= showTime(88, 88, true, br);
    delay(160);
  }
  showTime(88, 88, true, brightness);
  if (ackOk) {
    Serial.println("[OK] TM1637 ตอบรับ ACK ปกติ");
  } else {
    Serial.println("[WARN] ไม่ได้รับ ACK จาก TM1637! กรุณาเช็คสาย VCC(3V3), GND, CLK(GPIO 8), DIO(GPIO 9)");
  }
  delay(400);
}

static void printMenu() {
  Serial.println("\n=== Test 08: 4-Digit LED Display TM1637 (CLK=GPIO8, DIO=GPIO9) ===");
  Serial.println("  +   : บวกเวลา Snooze +5 นาที");
  Serial.println("  s   : นับถอยหลังด่วน 00:15 (เทสต์ตอนนับถึง 00:00 -> ALrM)");
  Serial.println("  r   : รีเซ็ต Snooze เป็น 05:00");
  Serial.println("  a   : โหมดปลุก (กะพริบ ALrM / 00:00)");
  Serial.println("  o   : แสดง OFF");
  Serial.println("  t   : ทดสอบ 88:88 + ไล่ความสว่าง + เช็ค ACK");
  Serial.println("  0-7 : ปรับความสว่าง (ปัจจุบัน = " + String(brightness) + ")");
  Serial.println("  h   : แสดงเมนูนี้\n");
}

void setup() {
  pinMode(PIN_TM1637_CLK, OUTPUT);
  pinMode(PIN_TM1637_DIO, OUTPUT);
  digitalWrite(PIN_TM1637_CLK, HIGH);
  digitalWrite(PIN_TM1637_DIO, HIGH);

  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && (millis() - t0 < 3000)) delay(10);
  delay(200);

  printMenu();
  runSegmentTest();

  mode = MODE_SNOOZE;
  remainingSec = 5 * 60;
  lastTickMs = millis();
  Serial.println("[SNOOZE] เริ่มนับถอยหลังจำลอง 05:00...");
}

void loop() {
  unsigned long now = millis();

  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r' || c == '\n' || c == ' ') continue;

    if (c >= '0' && c <= '7') {
      brightness = (uint8_t)(c - '0');
      Serial.printf("[BRIGHTNESS] ตั้งความสว่าง = %u / 7\n", brightness);
      continue;
    }

    switch (tolower((unsigned char)c)) {
      case '+':
        mode = MODE_SNOOZE;
        remainingSec = min(99 * 60, remainingSec + 300);
        lastTickMs = now;
        Serial.printf("[SNOOZE] +5 นาที -> %02d:%02d\n", remainingSec / 60, remainingSec % 60);
        break;
      case 's':
        mode = MODE_SNOOZE;
        remainingSec = 15;
        lastTickMs = now;
        Serial.println("[SNOOZE] นับถอยหลังด่วน 00:15...");
        break;
      case 'r':
        mode = MODE_SNOOZE;
        remainingSec = 300;
        lastTickMs = now;
        Serial.println("[SNOOZE] รีเซ็ตเป็น 05:00");
        break;
      case 'a':
        mode = MODE_ALARM;
        Serial.println("[ALARM] แสดงโหมดปลุก (กะพริบ ALrM / 00:00)");
        break;
      case 'o':
        mode = MODE_OFF;
        Serial.println("[OFF] แสดง OFF");
        break;
      case 't':
        runSegmentTest();
        lastTickMs = millis();
        break;
      case 'h':
        printMenu();
        break;
      default:
        Serial.printf("[CMD] ไม่รู้จักคำสั่ง '%c' (พิมพ์ 'h' ดูเมนู)\n", c);
        break;
    }
  }

  if (mode == MODE_SNOOZE) {
    bool colonOn = ((now / 500) % 2) == 0;
    showTime(remainingSec / 60, remainingSec % 60, colonOn, brightness);

    if (now - lastTickMs >= 1000) {
      lastTickMs = now;
      Serial.printf("  [SNOOZE] %02d:%02d\n", remainingSec / 60, remainingSec % 60);
      if (remainingSec > 0) {
        remainingSec--;
      } else {
        mode = MODE_ALARM;
        Serial.println("[ALARM] หมดเวลา Snooze -> สลับเป็นหน้าจอปลุก ALrM / 00:00");
      }
    }
  } else if (mode == MODE_ALARM) {
    bool showText = ((now / 600) % 2) == 0;
    if (showText) {
      tmShowRaw(SEG_A, SEG_L, SEG_r, SEG_M, brightness);
    } else {
      showTime(0, 0, true, brightness);
    }
  } else {
    tmShowRaw(SEG_O, SEG_F, SEG_F, SEG_BLANK, brightness);
  }

  delay(50);
}
