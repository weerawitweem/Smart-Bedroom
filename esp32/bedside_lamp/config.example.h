#pragma once

// =============================================================================
// Smart Bedroom IoT — ESP32-S3-N16R8 Bedside Lamp, Phone Dock & Alarm Node
// Copy this file to config.h and fill in your Wi-Fi Hotspot & Broker IP.
// =============================================================================
// Connected Modules (all on ESP32-S3-N16R8 safe GPIOs):
//   1. LDR Photosensitive Module (4-pin)  : AO -> GPIO 4 (ADC1_CH3), DO -> GPIO 5 (VCC = 3V3!)
//   2. Ultrasonic HC-SR04 (Phone Dock)    : TRIG -> GPIO 17, ECHO -> GPIO 18 via 1k+2k divider (VCC = 5V)
//   3. RGB LED Module (Common Cathode)    : R -> GPIO 11, G -> GPIO 12, B -> GPIO 13 (Common -> GND)
//   4. Active Buzzer Module (3.3-5V)      : I/O -> GPIO 14 (VCC = 3V3)
//   5. KY-039 IR Heartbeat Sensor         : S -> GPIO 7 (ADC1_CH6), VCC = 3V3!
//   6. 4-Digit LED Display (TM1637)       : CLK -> GPIO 8, DIO -> GPIO 9 (VCC = 3V3)
// =============================================================================

// --- Wi-Fi Credentials (PC Mobile Hotspot or LAN Wi-Fi) ---
#define WIFI_SSID        "YOUR_HOTSPOT_SSID"
#define WIFI_PASSWORD    "YOUR_HOTSPOT_PASSWORD"

// --- MQTT Broker (PC IP on Windows Mobile Hotspot is usually 192.168.137.1) ---
#define MQTT_BROKER_IP   "192.168.137.1"
#define MQTT_BROKER_PORT 1883
#define MQTT_CLIENT_ID   "smart-bedroom-esp32s3-lamp"

// --- Pinout (ESP32-S3-N16R8 Safe GPIOs — avoids Strapping, USB, Flash/PSRAM) ---
#define PIN_LDR_AO       4    // LDR Analog Output (ADC1_CH3 — works with Wi-Fi)
#define PIN_LDR_DO       5    // LDR Digital Comparator Output
#define PIN_US_TRIG      17   // HC-SR04 Trigger
#define PIN_US_ECHO      18   // HC-SR04 Echo (MUST use 1kΩ + 2kΩ voltage divider from 5V!)
#define PIN_RGB_R        11   // RGB LED Red channel (PWM)
#define PIN_RGB_G        12   // RGB LED Green channel (PWM)
#define PIN_RGB_B        13   // RGB LED Blue channel (PWM)
#define PIN_BUZZER       14   // Active Buzzer 3.3-5V I/O pin
#define PIN_HEARTBEAT_AO 7    // KY-039 IR Heartbeat Analog Output (ADC1_CH6 — works with Wi-Fi!)
#define PIN_TM1637_CLK   8    // 4-Digit LED Display (TM1637) Clock
#define PIN_TM1637_DIO   9    // 4-Digit LED Display (TM1637) Data I/O

// --- LDR Photosensitive Calibration (0..100% brightness) ---
// Standard 4-pin LDR module: brighter light -> LOWER AO voltage, DO = LOW (0).
// Set LDR_INVERT_AO to false if your module reads HIGHER AO when brighter.
#define LDR_INVERT_AO        true
#define LDR_DARK_DO_STATE    HIGH   // DO == HIGH means dark on standard LM393 LDR boards
#define LIGHT_PUBLISH_MS     2000   // Publish room light level every 2 seconds

// --- Ultrasonic HC-SR04 Phone Dock Calibration ---
// Place phone in the model cradle, open Serial Monitor ('d') and measure exact distance.
// Hysteresis prevents rapid flipping near the boundary.
#define US_SAMPLE_INTERVAL_MS  200    // Sample HC-SR04 every 200 ms (> 60 ms echo settle)
#define US_TIMEOUT_US          10000UL // ~1.7m max timeout (keeps 20 ms HR sampling loop tight)
#define PHONE_DOCKED_MIN_CM    0.5f   // Ignore 0/noise readings
#define PHONE_DOCKED_MAX_CM    8.0f   // <= 8 cm inside cradle -> phone DOCKED
#define PHONE_UNDOCKED_MIN_CM  11.0f  // >= 11 cm (or no echo) -> phone PICKED UP
#define PHONE_DEBOUNCE_MS      600    // Must remain stable for 600 ms before MQTT publish

// --- RGB LED PWM Configuration ---
#define RGB_COMMON_ANODE       false  // Common Cathode = false (Common -> GND)
#define RGB_PWM_FREQ           5000
#define RGB_PWM_RES            8      // 8-bit duty cycle (0..255)
#define LAMP_BLINK_INTERVAL_MS 220
// Default warm-white color when turned ON without specifying a hue
#define LAMP_DEFAULT_R         255
#define LAMP_DEFAULT_G         210
#define LAMP_DEFAULT_B         140

// --- Active Buzzer Alarm Configuration ---
// Most 3-pin Active Buzzer modules (3.3-5V) use PNP transistors -> Active-LOW.
// If it buzzes continuously on boot, press 'i' in Serial Monitor and flip this to false.
#define BUZZER_ACTIVE_LOW_DEFAULT true
#define ALARM_AUTO_TIMEOUT_MS     300000UL  // 5-minute safety auto-silence if disconnected

// --- KY-039 IR Heartbeat Calibration (Test 05 + Wi-Fi/ADC Trimmed-Mean Noise Immunity) ---
#define HR_SAMPLE_WINDOW_MS    20     // 20 ms = 1 full 50Hz AC mains cycle (rejects lamp flicker)
#define HR_SUBSAMPLE_US        200    // ADC subsample interval inside uninterrupted 20 ms window
#define HR_MIN_THRESHOLD       4.5f   // Above ESP32-S3 Wi-Fi open-air ADC noise so no-finger stays 0.0 BPM
#define HR_ENV_CLAMP_MAX       80.0f  // Clamp extreme spikes before envelope EMA
#define HR_ENV_MULT            1.15f  // Dynamic threshold = max(HR_MIN_THRESHOLD, signalEnv * 1.15)
#define HR_MIN_IBI_MS          375    // ~160 BPM ceiling
#define HR_MAX_IBI_MS          1400   // ~43 BPM floor
#define HR_BEAT_TIMEOUT_MS     2500   // Reset BPM buffer if no beat for 2.5s
#define HR_VALID_BPM_MIN       43
#define HR_VALID_BPM_MAX       160
#define HR_BPM_AVG_SIZE        5      // Rolling average of 5 beats before publishing BPM
#define HR_PUBLISH_COOLDOWN_MS 5000

// --- 4-Digit LED Display (TM1637) Configuration ---
#define TM1637_BRIGHTNESS      4      // 0 (dimmest) .. 7 (brightest)
#define NTP_UTC_OFFSET_SEC     25200  // Asia/Bangkok = UTC+7 (7 * 3600)

// --- Module Enable Flags (set to 0 during partial bench testing) ---
#define ENABLE_LDR_SENSOR       1
#define ENABLE_PHONE_SENSOR     1
#define ENABLE_RGB_LED          1
#define ENABLE_BUZZER           1
#define ENABLE_HEARTBEAT_SENSOR 1
#define ENABLE_DISPLAY          1
