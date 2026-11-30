/*
 * =============================================================================
 * Smart Bedroom IoT — ESP32-S3-N16R8 Bedside Lamp, Phone Dock & Alarm Node
 * =============================================================================
 *
 * Sensors & Actuators (ESP32-S3-N16R8 Safe GPIOs):
 *   1. LDR Photosensitive Module (4-pin) : AO -> GPIO 4 (ADC1), DO -> GPIO 5 -> bedroom/lamp/light (2s)
 *   2. Ultrasonic Sensor HC-SR04         : TRIG -> GPIO 17, ECHO -> GPIO 18  -> bedroom/lamp/phone (retained)
 *      (ECHO MUST pass through 1kΩ + 2kΩ Voltage Divider from 5V to 3.3V!)
 *   3. RGB LED Module (Common Cathode)   : R -> GPIO 11, G -> GPIO 12, B -> GPIO 13 <- bedroom/cmd/lamp
 *      (on / off / dim / toggle / blink / color via HSV hue or RGB from Hand-Roll gesture)
 *   4. Active Buzzer Module (3.3-5V)     : I/O -> GPIO 14                    <- bedroom/cmd/alarm
 *      (ring / snooze / stop / beep for alarm clock + thumbs_up snooze gesture)
 *   5. KY-039 IR Heartbeat Sensor        : S -> GPIO 7 (ADC1_CH6, VCC=3V3!)  -> bedroom/lamp/heartrate
 *   6. 4-Digit LED Display (TM1637)      : CLK -> GPIO 8, DIO -> GPIO 9      (Snooze MM:SS & Clock HH:MM)
 *   Status (LWT):
 *      bedroom/lamp/status : "online" / "offline" (retained)
 *
 * Arduino IDE Settings (ESP32-S3-N16R8):
 *   - Board           : ESP32S3 Dev Module
 *   - Flash Size      : 16MB (128Mb)
 *   - PSRAM           : OPI PSRAM
 *   - USB CDC On Boot : Enabled (if plugged into USB/OTG port) / Disabled (UART port)
 *
 * Required Arduino IDE Libraries:
 *   1. PubSubClient (by Nick O'Leary)
 *   2. ArduinoJson  (by Benoit Blanchon, v7.x)
 */

#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ctype.h>
#include <math.h>
#include <time.h>
#include <esp_arduino_version.h>

#include "config.h"

// --- MQTT Topics ---
static const char* TOPIC_LIGHT      = "bedroom/lamp/light";
static const char* TOPIC_PHONE      = "bedroom/lamp/phone";
static const char* TOPIC_HEARTRATE  = "bedroom/lamp/heartrate";
static const char* TOPIC_LAMP_STATE = "bedroom/lamp/state";
static const char* TOPIC_STATUS     = "bedroom/lamp/status";
static const char* TOPIC_CMD_LAMP   = "bedroom/cmd/lamp";
static const char* TOPIC_CMD_ALARM  = "bedroom/cmd/alarm";

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

// =============================================================================
// ESP32 Arduino Core 2.x / 3.x Compatible LEDC PWM Wrapper for RGB LED
// =============================================================================
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
static void rgbPwmInit() {
  ledcAttach(PIN_RGB_R, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttach(PIN_RGB_G, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttach(PIN_RGB_B, RGB_PWM_FREQ, RGB_PWM_RES);
}
static void rgbPwmWriteRaw(uint8_t r, uint8_t g, uint8_t b) {
  ledcWrite(PIN_RGB_R, r);
  ledcWrite(PIN_RGB_G, g);
  ledcWrite(PIN_RGB_B, b);
}
#else
#define RGB_CH_R 0
#define RGB_CH_G 1
#define RGB_CH_B 2
static void rgbPwmInit() {
  ledcSetup(RGB_CH_R, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcSetup(RGB_CH_G, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcSetup(RGB_CH_B, RGB_PWM_FREQ, RGB_PWM_RES);
  ledcAttachPin(PIN_RGB_R, RGB_CH_R);
  ledcAttachPin(PIN_RGB_G, RGB_CH_G);
  ledcAttachPin(PIN_RGB_B, RGB_CH_B);
}
static void rgbPwmWriteRaw(uint8_t r, uint8_t g, uint8_t b) {
  ledcWrite(RGB_CH_R, r);
  ledcWrite(RGB_CH_G, g);
  ledcWrite(RGB_CH_B, b);
}
#endif

static void writeRgbHardware(uint8_t r, uint8_t g, uint8_t b) {
  if (!ENABLE_RGB_LED) return;
  if (RGB_COMMON_ANODE) {
    rgbPwmWriteRaw(255 - r, 255 - g, 255 - b);
  } else {
    rgbPwmWriteRaw(r, g, b);
  }
}

// Convert HSV (hue 0..360, sat=1.0, val=1.0) to full-brightness RGB (0..255)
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
// RGB Lamp Actuator State (Non-blocking PWM + Blink)
// =============================================================================
bool lampOn = false;
int lampLevel = 0;  // 0..100 brightness
uint8_t lampBaseR = LAMP_DEFAULT_R;
uint8_t lampBaseG = LAMP_DEFAULT_G;
uint8_t lampBaseB = LAMP_DEFAULT_B;
int lampHue = -1;   // -1 = default warm white, 0..359 = color wheel hue
uint32_t lastLampCmdSeq = 0;  // Monotonic seq acked back via bedroom/lamp/state

bool blinkActive = false;
int blinkTogglesRemaining = 0;
bool blinkPhaseOn = false;
int blinkLevel = 60;
uint8_t blinkR = 255;
uint8_t blinkG = 40;
uint8_t blinkB = 0;
unsigned long blinkLastToggleMs = 0;

static void applyRgbScaled(uint8_t r, uint8_t g, uint8_t b, int percent) {
  percent = constrain(percent, 0, 100);
  uint8_t sr = (uint8_t)((uint16_t)r * percent / 100);
  uint8_t sg = (uint8_t)((uint16_t)g * percent / 100);
  uint8_t sb = (uint8_t)((uint16_t)b * percent / 100);
  writeRgbHardware(sr, sg, sb);
}

static void applyCurrentLampState() {
  if (!lampOn || lampLevel <= 0) {
    writeRgbHardware(0, 0, 0);
  } else {
    applyRgbScaled(lampBaseR, lampBaseG, lampBaseB, lampLevel);
  }
}

static void startLampBlink(int times, int level, uint8_t r = 255, uint8_t g = 40, uint8_t b = 0) {
  blinkActive = true;
  blinkTogglesRemaining = constrain(times, 1, 10) * 2;
  blinkPhaseOn = false;
  blinkLevel = constrain(level, 10, 100);
  blinkR = r;
  blinkG = g;
  blinkB = b;
  blinkLastToggleMs = 0;  // trigger immediately
}

static void updateLampBlink(unsigned long now) {
  if (!blinkActive) return;
  if (blinkLastToggleMs != 0 && (now - blinkLastToggleMs) < LAMP_BLINK_INTERVAL_MS) return;

  blinkLastToggleMs = now;
  if (blinkTogglesRemaining <= 0) {
    blinkActive = false;
    applyCurrentLampState();
    return;
  }

  blinkPhaseOn = !blinkPhaseOn;
  if (blinkPhaseOn) {
    applyRgbScaled(blinkR, blinkG, blinkB, blinkLevel);
  } else {
    writeRgbHardware(0, 0, 0);
  }
  blinkTogglesRemaining--;
}

// =============================================================================
// Active Buzzer Alarm State Machine (Non-blocking Ring / Snooze / Stop / Beep)
// =============================================================================
bool buzzerActiveLow = BUZZER_ACTIVE_LOW_DEFAULT;
bool alarmRinging = false;
unsigned long alarmStartedMs = 0;
unsigned long alarmStepMs = 0;
uint8_t alarmStepIdx = 0;

// Short non-blocking chirp queue (for snooze/stop/test confirmation)
int chirpRemaining = 0;
bool chirpPhaseOn = false;
int chirpOnMs = 80;
int chirpOffMs = 80;
unsigned long chirpLastMs = 0;

// Rhythmic alarm beep pattern: 3 quick beeps + pause (in ms), alternating ON / OFF
static const uint16_t ALARM_PATTERN_MS[] = { 130, 90, 130, 90, 130, 650 };
static const uint8_t ALARM_PATTERN_LEN = sizeof(ALARM_PATTERN_MS) / sizeof(ALARM_PATTERN_MS[0]);

static void setBuzzerRaw(bool on) {
  if (!ENABLE_BUZZER) return;
  int level = buzzerActiveLow ? (on ? LOW : HIGH) : (on ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, level);
}

static void startAlarmRing(unsigned long now) {
  chirpRemaining = 0;
  alarmRinging = true;
  alarmStartedMs = now;
  alarmStepIdx = 0;
  alarmStepMs = now;
  setBuzzerRaw(true);  // Step 0 is ON
  Serial.println("[ALARM] RINGING started!");
}

static void stopAlarmRing() {
  alarmRinging = false;
  setBuzzerRaw(false);
}

static void startChirps(int times, int onMs, int offMs) {
  chirpRemaining = constrain(times, 1, 10) * 2;
  chirpPhaseOn = false;
  chirpOnMs = onMs;
  chirpOffMs = offMs;
  chirpLastMs = 0;
}

static void updateBuzzer(unsigned long now) {
  if (!ENABLE_BUZZER) return;

  if (alarmRinging) {
    // Safety auto-silence if network drops while ringing (signed diff guards against callback millis() skew)
    if ((long)(now - alarmStartedMs) >= (long)ALARM_AUTO_TIMEOUT_MS) {
      Serial.println("[ALARM] Auto-timeout reached, silencing buzzer.");
      stopAlarmRing();
      return;
    }

    if ((long)(now - alarmStepMs) >= (long)ALARM_PATTERN_MS[alarmStepIdx]) {
      alarmStepMs = now;
      alarmStepIdx = (alarmStepIdx + 1) % ALARM_PATTERN_LEN;
      bool shouldBeOn = (alarmStepIdx % 2 == 0);
      setBuzzerRaw(shouldBeOn);
    }
    return;
  }

  if (chirpRemaining > 0) {
    unsigned long waitMs = chirpPhaseOn ? (unsigned long)chirpOnMs : (unsigned long)chirpOffMs;
    if (chirpLastMs != 0 && (long)(now - chirpLastMs) < (long)waitMs) return;

    chirpLastMs = now;
    chirpPhaseOn = !chirpPhaseOn;
    setBuzzerRaw(chirpPhaseOn);
    chirpRemaining--;
    if (chirpRemaining <= 0) {
      setBuzzerRaw(false);
    }
  }
}

// =============================================================================
// 4-Digit LED Display (TM1637 — Built-in Driver, No External Library Required)
// Shows: Snooze countdown (MM:SS) | Alarm ringing (ALrM / 00:00) | Clock (HH:MM)
// =============================================================================
static const uint8_t TM1637_DIGITS[10] = {
  0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F
};
static const uint8_t SEG_BLANK = 0x00;
static const uint8_t SEG_DASH  = 0x40;
static const uint8_t SEG_COLON = 0x80;  // Bit 7 on digit 1 controls center ':'
static const uint8_t SEG_A     = 0x77;
static const uint8_t SEG_L     = 0x38;
static const uint8_t SEG_r     = 0x50;
static const uint8_t SEG_n     = 0x54;
static const uint8_t SEG_O     = 0x3F;
static const uint8_t SEG_F     = 0x71;

bool snoozeActive = false;
unsigned long snoozeEndMs = 0;
unsigned long displayNoticeUntilMs = 0;
uint8_t displayNoticeSegs[4] = { 0, 0, 0, 0 };
uint8_t lastSentSegs[4] = { 0xFF, 0xFF, 0xFF, 0xFF };
unsigned long lastDisplayUpdateMs = 0;
bool ntpConfigured = false;

static void tm1637Delay() {
  delayMicroseconds(50);
}

static void tm1637Start() {
  digitalWrite(PIN_TM1637_CLK, HIGH);
  digitalWrite(PIN_TM1637_DIO, HIGH);
  tm1637Delay();
  digitalWrite(PIN_TM1637_DIO, LOW);
  tm1637Delay();
}

static void tm1637Stop() {
  digitalWrite(PIN_TM1637_CLK, LOW);
  tm1637Delay();
  digitalWrite(PIN_TM1637_DIO, LOW);
  tm1637Delay();
  digitalWrite(PIN_TM1637_CLK, HIGH);
  tm1637Delay();
  digitalWrite(PIN_TM1637_DIO, HIGH);
  tm1637Delay();
}

static void tm1637WriteByte(uint8_t b) {
  for (uint8_t i = 0; i < 8; i++) {
    digitalWrite(PIN_TM1637_CLK, LOW);
    tm1637Delay();
    digitalWrite(PIN_TM1637_DIO, (b & 0x01) ? HIGH : LOW);
    tm1637Delay();
    digitalWrite(PIN_TM1637_CLK, HIGH);
    tm1637Delay();
    b >>= 1;
  }
  // 9th clock: ACK bit
  digitalWrite(PIN_TM1637_CLK, LOW);
  pinMode(PIN_TM1637_DIO, INPUT_PULLUP);
  tm1637Delay();
  digitalWrite(PIN_TM1637_CLK, HIGH);
  tm1637Delay();
  digitalWrite(PIN_TM1637_CLK, LOW);
  pinMode(PIN_TM1637_DIO, OUTPUT);
}

static void tm1637ShowSegments(uint8_t s0, uint8_t s1, uint8_t s2, uint8_t s3, bool force = false) {
  if (!ENABLE_DISPLAY) return;
  if (!force &&
      s0 == lastSentSegs[0] && s1 == lastSentSegs[1] &&
      s2 == lastSentSegs[2] && s3 == lastSentSegs[3]) {
    return;
  }
  lastSentSegs[0] = s0;
  lastSentSegs[1] = s1;
  lastSentSegs[2] = s2;
  lastSentSegs[3] = s3;

  // Data command: write to display, auto-increment
  tm1637Start();
  tm1637WriteByte(0x40);
  tm1637Stop();

  // Address command: digit 0 + 4 segment bytes
  tm1637Start();
  tm1637WriteByte(0xC0);
  tm1637WriteByte(s0);
  tm1637WriteByte(s1);
  tm1637WriteByte(s2);
  tm1637WriteByte(s3);
  tm1637Stop();

  // Display control: ON + brightness (0..7)
  tm1637Start();
  tm1637WriteByte(0x88 | (constrain(TM1637_BRIGHTNESS, 0, 7) & 0x07));
  tm1637Stop();
}

static void tm1637ShowTwoPairs(int leftVal, int rightVal, bool colonOn) {
  leftVal = constrain(leftVal, 0, 99);
  rightVal = constrain(rightVal, 0, 99);
  uint8_t s0 = TM1637_DIGITS[leftVal / 10];
  uint8_t s1 = TM1637_DIGITS[leftVal % 10] | (colonOn ? SEG_COLON : 0);
  uint8_t s2 = TM1637_DIGITS[rightVal / 10];
  uint8_t s3 = TM1637_DIGITS[rightVal % 10];
  tm1637ShowSegments(s0, s1, s2, s3);
}

static void tm1637Init() {
  if (!ENABLE_DISPLAY) return;
  pinMode(PIN_TM1637_CLK, OUTPUT);
  pinMode(PIN_TM1637_DIO, OUTPUT);
  digitalWrite(PIN_TM1637_CLK, HIGH);
  digitalWrite(PIN_TM1637_DIO, HIGH);
  tm1637ShowSegments(SEG_DASH, SEG_DASH, SEG_DASH, SEG_DASH, true);
}

static void showDisplayNotice(uint8_t s0, uint8_t s1, uint8_t s2, uint8_t s3, unsigned long durationMs) {
  displayNoticeSegs[0] = s0;
  displayNoticeSegs[1] = s1;
  displayNoticeSegs[2] = s2;
  displayNoticeSegs[3] = s3;
  displayNoticeUntilMs = millis() + durationMs;
  tm1637ShowSegments(s0, s1, s2, s3);
}

static void startSnoozeCountdown(unsigned long remainingSec, unsigned long now) {
  snoozeActive = true;
  snoozeEndMs = now + remainingSec * 1000UL;
  displayNoticeUntilMs = 0;
  int mins = (int)min(99UL, remainingSec / 60UL);
  int secs = (int)(remainingSec % 60UL);
  tm1637ShowTwoPairs(mins, secs, true);
}

static void updateDisplay(unsigned long now) {
  if (!ENABLE_DISPLAY) return;
  if (now - lastDisplayUpdateMs < 200) return;
  lastDisplayUpdateMs = now;

  // 1. Temporary notice (e.g. "OFF " after dismissing alarm)
  if (displayNoticeUntilMs != 0) {
    if ((long)(displayNoticeUntilMs - now) > 0) {
      tm1637ShowSegments(displayNoticeSegs[0], displayNoticeSegs[1], displayNoticeSegs[2], displayNoticeSegs[3]);
      return;
    }
    displayNoticeUntilMs = 0;
  }

  // 2. Alarm ringing -> alternate "ALrM" and "00:00"
  if (alarmRinging) {
    bool phase = ((now / 400) % 2) == 0;
    if (phase) {
      tm1637ShowSegments(SEG_A, SEG_L, SEG_r, SEG_n);
    } else {
      tm1637ShowTwoPairs(0, 0, true);
    }
    return;
  }

  // 3. Alarm snoozed -> live MM:SS countdown with 0.5s blinking colon
  if (snoozeActive) {
    long remMs = (long)(snoozeEndMs - now);
    if (remMs <= 0) {
      snoozeActive = false;
      tm1637ShowTwoPairs(0, 0, true);
    } else {
      unsigned long remSec = (unsigned long)((remMs + 999) / 1000);
      int mins = (int)min(99UL, remSec / 60UL);
      int secs = (int)(remSec % 60UL);
      bool colonOn = ((now / 500) % 2) == 0;
      tm1637ShowTwoPairs(mins, secs, colonOn);
    }
    return;
  }

  // 4. Idle -> show NTP local clock HH:MM with steady colon (avoids 1Hz 3.3V rail ripple on ADC)
  struct tm timeinfo;
  if (ntpConfigured && getLocalTime(&timeinfo, 0)) {
    tm1637ShowTwoPairs(timeinfo.tm_hour, timeinfo.tm_min, true);
  } else {
    tm1637ShowSegments(SEG_DASH, SEG_DASH, SEG_DASH, SEG_DASH);
  }
}

// =============================================================================
// LDR Light Sensor State
// =============================================================================
int lastLightPct = 0;
int lastLightRaw = 0;
int lastLightDarkDo = 0;
unsigned long lastLightPubMs = 0;

// =============================================================================
// Ultrasonic HC-SR04 Phone Dock State (Median Filter + Hysteresis + Debounce)
// =============================================================================
static const int US_MEDIAN_N = 5;
float usSamples[US_MEDIAN_N] = { -1, -1, -1, -1, -1 };
int usSampleIdx = 0;
int usSampleCount = 0;
unsigned long lastUsSampleMs = 0;

float lastDistanceCm = -1.0f;
bool phoneDocked = false;
bool phoneCandidateDocked = false;
bool phoneStateInitialized = false;
unsigned long phoneDebounceStartMs = 0;

// =============================================================================
// KY-039 IR Heartbeat Sensor State (Exact Test 05: 20ms 50Hz-Integrated ADC)
// =============================================================================
unsigned long lastHrPublishMs = 0;
float hrDcBaseline = 0.0f;
float hrSmoothAC = 0.0f;
float hrSignalEnv = 0.0f;
float hrPrev1 = 0.0f;
float hrPrev2 = 0.0f;
unsigned long hrLastBeatMs = 0;

float hrBpmBuf[HR_BPM_AVG_SIZE] = { 0 };
int hrBpmIdx = 0;
int hrBpmCount = 0;
float lastPublishedBpm = 0.0f;

// =============================================================================
// Debug / Reconnect Timers
// =============================================================================
bool debugSensors = false;
unsigned long lastDebugMs = 0;
unsigned long lastWifiAttemptMs = 0;
unsigned long lastMqttAttemptMs = 0;
int serialCycleHue = 0;

// =============================================================================
// MQTT Publish Helpers
// =============================================================================
static void publishLight(int pct, int raw, int darkDo) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["light"] = pct;
  doc["raw"] = raw;
  doc["dark_do"] = darkDo;
  char buf[80];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(TOPIC_LIGHT, buf, false);
  if (debugSensors) {
    Serial.printf("[MQTT] Published %s: %s\n", TOPIC_LIGHT, buf);
  }
}

static void publishPhoneStatus(bool docked, float distanceCm) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["docked"] = docked;
  if (distanceCm >= 0.0f) {
    doc["distance_cm"] = roundf(distanceCm * 10.0f) / 10.0f;
  } else {
    doc["distance_cm"] = -1.0f;
  }
  char buf[80];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(TOPIC_PHONE, buf, true);  // retained
  Serial.printf("[MQTT] Published %s: %s\n", TOPIC_PHONE, buf);
}

static void publishHeartRate(float bpm) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["bpm"] = roundf(bpm * 10.0f) / 10.0f;
  char buf[48];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(TOPIC_HEARTRATE, buf, false);
  if (debugSensors) {
    Serial.printf("[MQTT] Published %s: %s\n", TOPIC_HEARTRATE, buf);
  }
}

// Report authoritative physical RGB LED state back to Rules Engine (closed-loop shadow)
static void publishLampState() {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["on"] = lampOn;
  doc["level"] = lampOn ? lampLevel : 0;
  doc["hue"] = lampHue;
  doc["r"] = lampBaseR;
  doc["g"] = lampBaseG;
  doc["b"] = lampBaseB;
  doc["seq"] = lastLampCmdSeq;
  char buf[128];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(TOPIC_LAMP_STATE, buf, true);  // retained
}

// =============================================================================
// MQTT Incoming Command Handlers (bedroom/cmd/lamp & bedroom/cmd/alarm)
// =============================================================================
static void handleLampCommand(JsonDocument& doc) {
  const char* action = doc["action"] | "";
  int level = doc["level"] | -1;
  int times = doc["times"] | 3;
  uint32_t cmdSeq = doc["seq"] | 0UL;

  // Deduplicate exact repeated QoS1 deliveries; allow server restart (cmdSeq == 1)
  if (cmdSeq > 0 && cmdSeq == lastLampCmdSeq) {
    Serial.printf("[CMD/LAMP] Ignoring duplicate seq=%lu\n", (unsigned long)cmdSeq);
    return;
  }
  if (cmdSeq > 0) {
    lastLampCmdSeq = cmdSeq;
  }

  Serial.printf("[CMD/LAMP] seq=%lu action=%s level=%d times=%d\n",
                (unsigned long)cmdSeq, action, level, times);

  if (strcmp(action, "blink") == 0) {
    // Non-destructive alert overlay: restores true lampOn/color after blinking
    uint8_t br = doc["r"] | 255;
    uint8_t bg = doc["g"] | 40;
    uint8_t bb = doc["b"] | 0;
    startLampBlink(times, level > 0 ? level : 60, br, bg, bb);
    publishLampState();
    return;
  }

  // Any explicit lamp command stops an active warning blink (higher user priority)
  blinkActive = false;

  if (strcmp(action, "color") == 0) {
    if (!doc["r"].isNull() && !doc["g"].isNull() && !doc["b"].isNull()) {
      lampBaseR = (uint8_t)constrain((int)doc["r"], 0, 255);
      lampBaseG = (uint8_t)constrain((int)doc["g"], 0, 255);
      lampBaseB = (uint8_t)constrain((int)doc["b"], 0, 255);
      lampHue = doc["hue"] | lampHue;
    } else if (!doc["hue"].isNull()) {
      lampHue = ((int)doc["hue"] % 360 + 360) % 360;
      hueToRgb((float)lampHue, lampBaseR, lampBaseG, lampBaseB);
    }
    lampOn = true;
    lampLevel = (level >= 0) ? constrain(level, 1, 100) : (lampLevel > 0 ? lampLevel : 100);
    applyCurrentLampState();
    Serial.printf("[RGB] Color -> hue=%d RGB(%u,%u,%u) level=%d%%\n",
                  lampHue, lampBaseR, lampBaseG, lampBaseB, lampLevel);
  } else if (strcmp(action, "on") == 0) {
    if (!doc["hue"].isNull()) {
      lampHue = ((int)doc["hue"] % 360 + 360) % 360;
      hueToRgb((float)lampHue, lampBaseR, lampBaseG, lampBaseB);
    } else if (!doc["r"].isNull() && !doc["g"].isNull() && !doc["b"].isNull()) {
      lampBaseR = (uint8_t)constrain((int)doc["r"], 0, 255);
      lampBaseG = (uint8_t)constrain((int)doc["g"], 0, 255);
      lampBaseB = (uint8_t)constrain((int)doc["b"], 0, 255);
    }
    lampOn = true;
    lampLevel = (level >= 0) ? constrain(level, 1, 100) : (lampLevel > 0 ? lampLevel : 100);
    applyCurrentLampState();
  } else if (strcmp(action, "off") == 0) {
    lampOn = false;
    lampLevel = 0;
    applyCurrentLampState();
  } else if (strcmp(action, "dim") == 0) {
    lampLevel = (level >= 0) ? constrain(level, 0, 100) : 30;
    lampOn = (lampLevel > 0);
    applyCurrentLampState();
  } else if (strcmp(action, "toggle") == 0) {
    lampOn = !lampOn;
    lampLevel = lampOn ? (lampLevel > 0 ? lampLevel : 100) : 0;
    applyCurrentLampState();
  }

  publishLampState();
}

static void handleAlarmCommand(JsonDocument& doc) {
  const char* action = doc["action"] | "";
  int minutes = doc["minutes"] | 5;
  int totalMinutes = doc["total_minutes"] | minutes;
  long remainingSec = doc["remaining_seconds"] | ((long)totalMinutes * 60L);
  int times = doc["times"] | 2;
  unsigned long now = millis();

  Serial.printf("[CMD/ALARM] action=%s minutes=%d total=%d rem_s=%ld times=%d\n",
                action, minutes, totalMinutes, remainingSec, times);

  if (strcmp(action, "ring") == 0) {
    snoozeActive = false;
    displayNoticeUntilMs = 0;
    startAlarmRing(now);
  } else if (strcmp(action, "snooze") == 0) {
    stopAlarmRing();
    // 2 quick confirmation chirps + show live Snooze MM:SS countdown on 4-Digit LED Display
    startChirps(2, 70, 70);
    startSnoozeCountdown(remainingSec > 0 ? (unsigned long)remainingSec : 60UL, now);
    Serial.printf("[ALARM] Snoozed (+%d min, countdown=%ld s)\n", minutes, remainingSec);
  } else if (strcmp(action, "stop") == 0) {
    stopAlarmRing();
    snoozeActive = false;
    // 1 brief confirmation chirp + show "OFF " briefly on 4-Digit LED Display
    startChirps(1, 140, 60);
    showDisplayNotice(SEG_O, SEG_F, SEG_F, SEG_BLANK, 1500);
    Serial.println("[ALARM] Stopped / Dismissed");
  } else if (strcmp(action, "beep") == 0) {
    if (!alarmRinging) {
      startChirps(times, 100, 100);
    }
  }
}

static void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, payload, length);
  if (err) {
    Serial.printf("[MQTT] Invalid JSON on %s: %s\n", topic, err.c_str());
    return;
  }

  if (strcmp(topic, TOPIC_CMD_LAMP) == 0) {
    handleLampCommand(doc);
  } else if (strcmp(topic, TOPIC_CMD_ALARM) == 0) {
    handleAlarmCommand(doc);
  }
}

// =============================================================================
// Wi-Fi & MQTT Connection Maintenance (Non-blocking)
// =============================================================================
static void maintainConnections(unsigned long now) {
  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWifiAttemptMs >= 5000) {
      lastWifiAttemptMs = now;
      Serial.printf("[WiFi] Connecting to %s...\n", WIFI_SSID);
      WiFi.mode(WIFI_STA);
      WiFi.setSleep(false);
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
    return;
  }

  // Configure non-blocking NTP clock once Wi-Fi connects (Asia/Bangkok UTC+7)
  if (!ntpConfigured) {
    configTime(NTP_UTC_OFFSET_SEC, 0, "pool.ntp.org", "time.nist.gov");
    ntpConfigured = true;
  }

  if (!mqtt.connected()) {
    if (now - lastMqttAttemptMs >= 5000) {
      lastMqttAttemptMs = now;
      Serial.printf("[MQTT] Connecting to %s:%d...\n", MQTT_BROKER_IP, MQTT_BROKER_PORT);
      // Configure LWT: bedroom/lamp/status -> "offline" (QoS 1, retained)
      if (mqtt.connect(MQTT_CLIENT_ID, TOPIC_STATUS, 1, true, "offline")) {
        Serial.println("[MQTT] Connected!");
        mqtt.publish(TOPIC_STATUS, "online", true);
        mqtt.subscribe(TOPIC_CMD_LAMP, 1);
        mqtt.subscribe(TOPIC_CMD_ALARM, 1);
        Serial.printf("[MQTT] Subscribed to %s & %s\n", TOPIC_CMD_LAMP, TOPIC_CMD_ALARM);
        publishLampState();  // Sync true physical LED state to Rules Engine immediately on connect/reboot
        if (ENABLE_PHONE_SENSOR && phoneStateInitialized) {
          publishPhoneStatus(phoneDocked, lastDistanceCm);
        }
      } else {
        Serial.printf("[MQTT] Connect failed, rc=%d\n", mqtt.state());
      }
    }
  }
}

// =============================================================================
// Sensor Tasks: LDR Light (ADC1) & HC-SR04 Phone Dock
// =============================================================================
static void updateLdrSensor(unsigned long now) {
  if (!ENABLE_LDR_SENSOR) return;
  if (now - lastLightPubMs < LIGHT_PUBLISH_MS) return;
  lastLightPubMs = now;

  // Average 4 rapid ADC samples to smooth ambient flicker
  long sum = 0;
  for (int i = 0; i < 4; i++) {
    sum += analogRead(PIN_LDR_AO);
  }
  int raw = (int)(sum / 4);
  int doPin = digitalRead(PIN_LDR_DO);
  int darkDo = (doPin == LDR_DARK_DO_STATE) ? 1 : 0;

  int clamped = constrain(raw, 0, 4095);
  int pct = LDR_INVERT_AO
      ? map(clamped, 4095, 0, 0, 100)
      : map(clamped, 0, 4095, 0, 100);

  lastLightRaw = raw;
  lastLightPct = pct;
  lastLightDarkDo = darkDo;

  publishLight(pct, raw, darkDo);
}

static float readUltrasonicOnceCm() {
  digitalWrite(PIN_US_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_US_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_US_TRIG, LOW);

  unsigned long duration = pulseIn(PIN_US_ECHO, HIGH, US_TIMEOUT_US);
  if (duration == 0) {
    return -1.0f;  // Out of range / no echo
  }
  return (duration * 0.0343f) / 2.0f;
}

static float medianValidDistance(const float* buf, int n) {
  float valid[US_MEDIAN_N];
  int vc = 0;
  for (int i = 0; i < n; i++) {
    if (buf[i] > 0.0f) {
      valid[vc++] = buf[i];
    }
  }
  if (vc == 0) return -1.0f;
  // Insertion sort (tiny array)
  for (int i = 1; i < vc; i++) {
    float key = valid[i];
    int j = i - 1;
    while (j >= 0 && valid[j] > key) {
      valid[j + 1] = valid[j];
      j--;
    }
    valid[j + 1] = key;
  }
  return valid[vc / 2];
}

static void updatePhoneSensor(unsigned long now) {
  if (!ENABLE_PHONE_SENSOR) return;
  if (now - lastUsSampleMs < US_SAMPLE_INTERVAL_MS) return;
  lastUsSampleMs = now;

  float rawCm = readUltrasonicOnceCm();
  usSamples[usSampleIdx] = rawCm;
  usSampleIdx = (usSampleIdx + 1) % US_MEDIAN_N;
  if (usSampleCount < US_MEDIAN_N) usSampleCount++;

  float medCm = medianValidDistance(usSamples, usSampleCount);
  lastDistanceCm = medCm;

  // Apply hysteresis so distances between 8..11 cm retain previous state
  bool detectedDocked = phoneDocked;
  if (!phoneStateInitialized) {
    detectedDocked = (medCm >= PHONE_DOCKED_MIN_CM && medCm <= PHONE_DOCKED_MAX_CM);
    phoneStateInitialized = true;
    phoneDocked = detectedDocked;
    phoneCandidateDocked = detectedDocked;
    phoneDebounceStartMs = now;
    publishPhoneStatus(phoneDocked, lastDistanceCm);
    return;
  }

  if (medCm >= PHONE_DOCKED_MIN_CM && medCm <= PHONE_DOCKED_MAX_CM) {
    detectedDocked = true;
  } else if (medCm < 0.0f || medCm >= PHONE_UNDOCKED_MIN_CM) {
    detectedDocked = false;
  }

  if (detectedDocked != phoneCandidateDocked) {
    phoneCandidateDocked = detectedDocked;
    phoneDebounceStartMs = now;
  }

  if (phoneCandidateDocked != phoneDocked && (now - phoneDebounceStartMs) >= PHONE_DEBOUNCE_MS) {
    phoneDocked = phoneCandidateDocked;
    Serial.printf("[PHONE] HC-SR04 state changed -> %s (dist=%.1f cm)\n",
                  phoneDocked ? "DOCKED" : "PICKED UP",
                  lastDistanceCm);
    publishPhoneStatus(phoneDocked, lastDistanceCm);
  }
}

static float readIntegratedHrADC(uint32_t windowMs) {
  // Flush ADC1 sample-and-hold capacitor after any GPIO 4 (LDR) read to eliminate MUX crosstalk
  for (int i = 0; i < 4; i++) {
    (void)analogRead(PIN_HEARTBEAT_AO);
    delayMicroseconds(50);
  }

  static const int MAX_HR_SAMPLES = 128;
  uint16_t samples[MAX_HR_SAMPLES];
  int count = 0;
  unsigned long start = millis();

  while (millis() - start < windowMs && count < MAX_HR_SAMPLES) {
    samples[count++] = (uint16_t)analogRead(PIN_HEARTBEAT_AO);
    delayMicroseconds(HR_SUBSAMPLE_US);
  }
  if (count == 0) return 0.0f;

  // 70% trimmed mean (drops lowest 15% & highest 15%) to strip out Wi-Fi TX bursts & ADC spikes
  for (int i = 1; i < count; i++) {
    uint16_t key = samples[i];
    int j = i - 1;
    while (j >= 0 && samples[j] > key) {
      samples[j + 1] = samples[j];
      j--;
    }
    samples[j + 1] = key;
  }

  int trim = (count * 15) / 100;
  int lo = trim;
  int hi = count - trim;
  if (hi <= lo) {
    lo = 0;
    hi = count;
  }

  uint32_t sum = 0;
  for (int i = lo; i < hi; i++) {
    sum += samples[i];
  }
  return (float)sum / (float)(hi - lo);
}

static float getAverageHrBpm() {
  if (hrBpmCount == 0) return 0.0f;
  float total = 0.0f;
  for (int i = 0; i < hrBpmCount; i++) {
    total += hrBpmBuf[i];
  }
  return total / (float)hrBpmCount;
}

static void updateHeartbeatSensor() {
  if (!ENABLE_HEARTBEAT_SENSOR) return;

  // 1. Clean uninterrupted 20 ms integrated ADC window (exact Test 05 algorithm)
  float raw = readIntegratedHrADC(HR_SAMPLE_WINDOW_MS);
  unsigned long now = millis();

  // 2. Separate pulse wave (AC) & adaptive envelope threshold
  hrDcBaseline = 0.95f * hrDcBaseline + 0.05f * raw;
  float ac = raw - hrDcBaseline;
  hrSmoothAC = 0.60f * hrSmoothAC + 0.40f * ac;

  float clampedAbs = fminf(fabsf(hrSmoothAC), HR_ENV_CLAMP_MAX);
  hrSignalEnv = 0.96f * hrSignalEnv + 0.04f * clampedAbs;
  float threshold = fmaxf(HR_MIN_THRESHOLD, hrSignalEnv * HR_ENV_MULT);

  // 3. Detect local peak & compute rolling 5-beat BPM
  bool beatDetected = false;
  if (hrPrev1 > hrPrev2 && hrPrev1 >= hrSmoothAC && hrPrev1 > threshold) {
    if (hrLastBeatMs == 0) {
      hrLastBeatMs = now;
    } else {
      unsigned long ibi = now - hrLastBeatMs;
      if (ibi >= HR_MIN_IBI_MS && ibi <= HR_MAX_IBI_MS) {
        float instBpm = 60000.0f / (float)ibi;
        hrBpmBuf[hrBpmIdx] = instBpm;
        hrBpmIdx = (hrBpmIdx + 1) % HR_BPM_AVG_SIZE;
        if (hrBpmCount < HR_BPM_AVG_SIZE) hrBpmCount++;

        hrLastBeatMs = now;
        beatDetected = true;
      } else if (ibi > HR_MAX_IBI_MS) {
        hrLastBeatMs = now;
      }
    }
  }

  hrPrev2 = hrPrev1;
  hrPrev1 = hrSmoothAC;

  // Reset BPM buffer if no pulse for > 2.5s
  if (hrLastBeatMs != 0 && (now - hrLastBeatMs > HR_BEAT_TIMEOUT_MS)) {
    hrLastBeatMs = 0;
    hrBpmCount = 0;
    hrBpmIdx = 0;
  }

  // 4. Publish average BPM to MQTT once 5 beats are collected
  if (beatDetected && hrBpmCount >= HR_BPM_AVG_SIZE) {
    float avgBpm = getAverageHrBpm();
    if (avgBpm >= HR_VALID_BPM_MIN && avgBpm <= HR_VALID_BPM_MAX &&
        (now - lastHrPublishMs) >= HR_PUBLISH_COOLDOWN_MS) {
      lastHrPublishMs = now;
      lastPublishedBpm = avgBpm;
      publishHeartRate(avgBpm);
    }
  }
}

// =============================================================================
// Serial Monitor Calibration & Test Commands (115200 baud)
// =============================================================================
static void handleSerialCommands(unsigned long now) {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r' || c == '\n' || c == ' ') continue;

    switch (tolower((unsigned char)c)) {
      case 'd':
        debugSensors = !debugSensors;
        Serial.printf("[DEBUG] Live sensor output: %s\n", debugSensors ? "ON" : "OFF");
        break;
      case 'c': {
        blinkActive = false;
        lampHue = serialCycleHue;
        hueToRgb((float)lampHue, lampBaseR, lampBaseG, lampBaseB);
        lampOn = true;
        lampLevel = 100;
        applyCurrentLampState();
        publishLampState();
        Serial.printf("[TEST] RGB Hue=%d -> (%u,%u,%u)\n", lampHue, lampBaseR, lampBaseG, lampBaseB);
        serialCycleHue = (serialCycleHue + 60) % 360;
        break;
      }
      case 'o':
        blinkActive = false;
        lampOn = false;
        lampLevel = 0;
        applyCurrentLampState();
        publishLampState();
        Serial.println("[TEST] RGB OFF");
        break;
      case 'b':
        Serial.println("[TEST] Triggering warning blink (3x @ 60%)");
        startLampBlink(3, 60, 255, 40, 0);
        break;
      case 'z':
        snoozeActive = false;
        startAlarmRing(now);
        break;
      case 's': {
        stopAlarmRing();
        unsigned long addSec = 300UL;  // +5 min local snooze test
        unsigned long curRem = 0;
        if (snoozeActive && (long)(snoozeEndMs - now) > 0) {
          curRem = (unsigned long)((snoozeEndMs - now) / 1000UL);
        }
        startSnoozeCountdown(curRem + addSec, now);
        startChirps(2, 70, 70);
        Serial.printf("[TEST] Snooze countdown -> %lu s\n", curRem + addSec);
        break;
      }
      case 'x':
        stopAlarmRing();
        snoozeActive = false;
        showDisplayNotice(SEG_O, SEG_F, SEG_F, SEG_BLANK, 1200);
        Serial.println("[TEST] Alarm/Snooze silenced");
        break;
      case 'i':
        buzzerActiveLow = !buzzerActiveLow;
        setBuzzerRaw(false);
        Serial.printf("[BUZZER] Polarity -> %s (set OFF)\n",
                      buzzerActiveLow ? "Active-LOW" : "Active-HIGH");
        break;
      case 'p':
        Serial.printf(
            "[STATUS] WiFi=%s (%s) | MQTT=%s | RGB=%s(%d%% hue=%d %u,%u,%u) | Alarm=%s | Phone=%s(%.1fcm) | Light=%d%%(raw=%d) | LastBPM=%.1f\n",
            WiFi.status() == WL_CONNECTED ? "OK" : "DOWN",
            WiFi.localIP().toString().c_str(),
            mqtt.connected() ? "OK" : "DOWN",
            lampOn ? "ON" : "OFF",
            lampLevel,
            lampHue,
            lampBaseR,
            lampBaseG,
            lampBaseB,
            alarmRinging ? "RINGING" : (snoozeActive ? "SNOOZED" : "IDLE"),
            phoneDocked ? "DOCKED" : "PICKED_UP",
            lastDistanceCm,
            lastLightPct,
            lastLightRaw,
            lastPublishedBpm);
        break;
      default:
        break;
    }
  }

  if (debugSensors && (now - lastDebugMs >= 500)) {
    lastDebugMs = now;
    float curThr = fmaxf(HR_MIN_THRESHOLD, hrSignalEnv * HR_ENV_MULT);
    Serial.printf(
        "[RAW] LDR: %3d%% (AO=%4d DO=%d) | HC-SR04: %6.1f cm (docked=%d) | HR: dc=%4.0f ac=%5.2f env=%4.2f thr=%4.2f avgBPM=%.1f (%d/%d) | RGB(%u,%u,%u @%d%%) | Alarm=%d\n",
        lastLightPct,
        lastLightRaw,
        lastLightDarkDo,
        lastDistanceCm,
        phoneDocked ? 1 : 0,
        hrDcBaseline,
        hrSmoothAC,
        hrSignalEnv,
        curThr,
        getAverageHrBpm(),
        hrBpmCount,
        HR_BPM_AVG_SIZE,
        lampBaseR,
        lampBaseG,
        lampBaseB,
        lampOn ? lampLevel : 0,
        alarmRinging ? 1 : 0);
  }
}

// =============================================================================
// Arduino Setup & Main Loop
// =============================================================================
void setup() {
  // Silence buzzer immediately on boot to prevent Active-LOW click/buzz
  setBuzzerRaw(false);
  pinMode(PIN_BUZZER, OUTPUT);
  setBuzzerRaw(false);

  // Initialize RGB LED (off at boot) & 4-Digit LED Display (TM1637)
  rgbPwmInit();
  writeRgbHardware(0, 0, 0);
  tm1637Init();

  Serial.begin(115200);
  unsigned long serialWait = millis();
  while (!Serial && (millis() - serialWait < 2500)) {
    delay(10);
  }
  delay(200);

  Serial.println("\n=== Smart Bedroom IoT — ESP32-S3-N16R8 Bedside Lamp & Alarm ===");
  Serial.println("Serial: 'd' debug, 'c' cycle RGB, 'o' lamp off, 'b' blink, 'z' test alarm, 's' test snooze +5m, 'x' stop, 'i' buzzer polarity, 'p' status");

  // LDR (ADC1 GPIO 4 + Digital GPIO 5) & KY-039 Heartbeat (ADC1 GPIO 7)
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_LDR_AO, ADC_11db);
  analogSetPinAttenuation(PIN_HEARTBEAT_AO, ADC_11db);
  pinMode(PIN_LDR_AO, INPUT);
  pinMode(PIN_LDR_DO, INPUT);
  pinMode(PIN_HEARTBEAT_AO, INPUT);

  if (ENABLE_HEARTBEAT_SENSOR) {
    hrDcBaseline = readIntegratedHrADC(HR_SAMPLE_WINDOW_MS);
  }

  // Ultrasonic HC-SR04
  pinMode(PIN_US_TRIG, OUTPUT);
  digitalWrite(PIN_US_TRIG, LOW);
  pinMode(PIN_US_ECHO, INPUT);

  mqtt.setServer(MQTT_BROKER_IP, MQTT_BROKER_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setKeepAlive(30);
  mqtt.setBufferSize(384);

  // Initial Wi-Fi connection attempt (disable modem sleep so radio doesn't pulse 3.3V rail every DTIM)
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiAttemptMs = millis();
}

void loop() {
  unsigned long now = millis();

  maintainConnections(now);
  if (mqtt.connected()) {
    mqtt.loop();
    // Refresh timestamp after mqtt.loop() so callbacks using millis() are never ahead of `now`
    now = millis();
  }

  updateLampBlink(now);
  updateBuzzer(now);
  updateDisplay(now);
  updateLdrSensor(now);
  updatePhoneSensor(now);
  updateHeartbeatSensor();
  handleSerialCommands(millis());
}
