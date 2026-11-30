/*
 * =============================================================================
 * Test 06: Active Buzzer Alarm Clock Tester (3.3-5V) — ESP32-S3-N16R8
 * =============================================================================
 * การต่อสาย (Wiring):
 *   Buzzer VCC      ->  ESP32-S3 3V3   (แนะนำ 3.3V เพื่อกัน Active-LOW ดังค้าง)
 *   Buzzer GND      ->  ESP32-S3 GND
 *   Buzzer I/O / S  ->  ESP32-S3 GPIO 14
 *
 * คำสั่งใน Serial Monitor (115200 baud):
 *   r : สั่งปลุก (Ring) — ดังเป็นจังหวะ 3 ติ๊ด-พัก เหมือนโค้ดจริง
 *   s : สั่ง Snooze — หยุดปลุก + ติ๊ดยืนยัน 2 ครั้ง + รอ 10 วินาทีแล้วปลุกซ้ำอัตโนมัติ
 *   x : ปิดปลุก (Stop) — หยุดเสียงทันที + ติ๊ดยืนยัน 1 ครั้ง
 *   b : ดังทดสอบสั้นๆ 3 ครั้ง (Beep)
 *   i : สลับโหมด Active-LOW <-> Active-HIGH (*กดทันทีถ้าเสียบแล้วดังค้างไม่หยุด*)
 *   h : แสดงเมนูคำสั่ง
 * =============================================================================
 */

#include <Arduino.h>
#include <ctype.h>

#define PIN_BUZZER                 14
#define BUZZER_ACTIVE_LOW_DEFAULT  true   // ส่วนใหญ่เป็น Active-LOW (ถ้าดังค้างให้พิมพ์ 'i' หรือแก้เป็น false)
#define TEST_SNOOZE_SECONDS        10     // เวลาทดสอบ Snooze (10 วิ จะได้ไม่ต้องรอ 5 นาที)

// จังหวะเสียงปลุก: ติ๊ด-ติ๊ด-ติ๊ด พัก (หน่วย ms, สลับ ON / OFF)
static const uint16_t ALARM_PATTERN_MS[] = { 130, 90, 130, 90, 130, 650 };
static const uint8_t  ALARM_PATTERN_LEN  = sizeof(ALARM_PATTERN_MS) / sizeof(ALARM_PATTERN_MS[0]);

bool buzzerActiveLow = BUZZER_ACTIVE_LOW_DEFAULT;
bool alarmRinging = false;
unsigned long alarmStepMs = 0;
uint8_t alarmStepIdx = 0;

bool snoozeWaiting = false;
unsigned long snoozeEndMs = 0;
unsigned long lastCountdownPrintMs = 0;

int chirpRemaining = 0;
bool chirpPhaseOn = false;
int chirpOnMs = 80;
int chirpOffMs = 80;
unsigned long chirpLastMs = 0;

static void setBuzzer(bool on) {
  int level = buzzerActiveLow ? (on ? LOW : HIGH) : (on ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, level);
}

static void startAlarmRing(unsigned long now) {
  chirpRemaining = 0;
  snoozeWaiting = false;
  alarmRinging = true;
  alarmStepIdx = 0;
  alarmStepMs = now;
  setBuzzer(true);
  Serial.println("[ALARM] >>> RINGING! (พิมพ์ 's' เพื่อ Snooze 10s หรือ 'x' เพื่อปิดปลุก) <<<");
}

static void stopAlarmRing() {
  alarmRinging = false;
  setBuzzer(false);
}

static void startChirps(int times, int onMs, int offMs) {
  chirpRemaining = constrain(times, 1, 10) * 2;
  chirpPhaseOn = false;
  chirpOnMs = onMs;
  chirpOffMs = offMs;
  chirpLastMs = 0;
}

static void updateBuzzer(unsigned long now) {
  if (alarmRinging) {
    if ((now - alarmStepMs) >= ALARM_PATTERN_MS[alarmStepIdx]) {
      alarmStepMs = now;
      alarmStepIdx = (alarmStepIdx + 1) % ALARM_PATTERN_LEN;
      setBuzzer((alarmStepIdx % 2) == 0);
    }
    return;
  }

  if (chirpRemaining > 0) {
    unsigned long waitMs = chirpPhaseOn ? (unsigned long)chirpOnMs : (unsigned long)chirpOffMs;
    if (chirpLastMs != 0 && (now - chirpLastMs) < waitMs) return;

    chirpLastMs = now;
    chirpPhaseOn = !chirpPhaseOn;
    setBuzzer(chirpPhaseOn);
    chirpRemaining--;
    if (chirpRemaining <= 0) {
      setBuzzer(false);
    }
  }
}

static void printMenu() {
  Serial.println("\n=== Test 06: Active Buzzer Alarm Clock (GPIO 14) ===");
  Serial.printf("Mode ปัจจุบัน: %s  (*ถ้าดังค้างให้พิมพ์ 'i'*)\n",
                buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
  Serial.println("  r : เริ่มปลุก (Ring)");
  Serial.printf("  s : Snooze (+%d วินาที แล้วปลุกซ้ำอัตโนมัติ)\n", TEST_SNOOZE_SECONDS);
  Serial.println("  x : ปิดปลุก (Stop)");
  Serial.println("  b : ทดสอบติ๊ด 3 ครั้ง (Beep)");
  Serial.println("  i : สลับ Active-LOW <-> Active-HIGH");
  Serial.println("  h : แสดงเมนูนี้\n");
}

void setup() {
  // ปิดเสียงก่อนตั้ง pinMode กันเสียงคลิกตอนบูต
  setBuzzer(false);
  pinMode(PIN_BUZZER, OUTPUT);
  setBuzzer(false);

  Serial.begin(115200);
  unsigned long t0 = millis();
  while (!Serial && (millis() - t0 < 3000)) delay(10);
  delay(200);

  printMenu();
  Serial.println("[BOOT] ทดสอบติ๊ด 2 ครั้ง...");
  startChirps(2, 100, 100);
}

void loop() {
  unsigned long now = millis();

  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r' || c == '\n' || c == ' ') continue;

    switch (tolower((unsigned char)c)) {
      case 'r':
        startAlarmRing(now);
        break;
      case 's': {
        stopAlarmRing();
        unsigned long addMs = (unsigned long)TEST_SNOOZE_SECONDS * 1000UL;
        if (snoozeWaiting && (long)(snoozeEndMs - now) > 0) {
          snoozeEndMs += addMs;  // กด 's' ซ้ำ = บวกเวลาเพิ่มเหมือน thumbs_up!
        } else {
          snoozeWaiting = true;
          snoozeEndMs = now + addMs;
        }
        lastCountdownPrintMs = 0;
        startChirps(2, 70, 70);
        Serial.printf("[ALARM] SNOOZED! จะปลุกซ้ำในอีก %lu วินาที (พิมพ์ 's' ซ้ำเพื่อบวกเพิ่มได้)\n",
                      (unsigned long)((snoozeEndMs - now + 999) / 1000));
        break;
      }
      case 'x':
        stopAlarmRing();
        snoozeWaiting = false;
        startChirps(1, 140, 60);
        Serial.println("[ALARM] STOPPED / Dismissed");
        break;
      case 'b':
        stopAlarmRing();
        startChirps(3, 100, 100);
        Serial.println("[BUZZER] Beep 3x");
        break;
      case 'i':
        buzzerActiveLow = !buzzerActiveLow;
        stopAlarmRing();
        chirpRemaining = 0;
        Serial.printf("[BUZZER] Switched polarity -> %s (Buzzer set OFF)\n",
                      buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
        break;
      case 'h':
        printMenu();
        break;
      default:
        Serial.printf("[CMD] ไม่รู้จักคำสั่ง '%c' (พิมพ์ 'h' ดูเมนู)\n", c);
        break;
    }
  }

  // นับถอยหลัง Snooze แล้วปลุกซ้ำอัตโนมัติ
  if (snoozeWaiting) {
    long remMs = (long)(snoozeEndMs - now);
    if (remMs <= 0) {
      Serial.println("[ALARM] หมดเวลา Snooze แล้ว!");
      startAlarmRing(now);
    } else if (lastCountdownPrintMs == 0 || (now - lastCountdownPrintMs >= 1000)) {
      lastCountdownPrintMs = now;
      Serial.printf("  [SNOOZE] เหลืออีก %lu วินาที...\n", (unsigned long)((remMs + 999) / 1000));
    }
  }

  updateBuzzer(now);
}
