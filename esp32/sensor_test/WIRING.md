# ESP32-S3-N16R8 Wiring & Verification Guide (6 Modules)

เอกสารคู่มือการต่อสาย (Wiring) สำหรับฝั่ง **Sensor Node — ESP32-S3-N16R8** (16MB Flash + 8MB Octal PSRAM) ใช้ชุดขาเดียวกันทั้งในโค้ดจริง ([`esp32/bedside_lamp/bedside_lamp.ino`](../bedside_lamp/bedside_lamp.ino)), โค้ดทดสอบรวม ([`sensor_test.ino`](./sensor_test.ino)) และโค้ดแยกทีละโมดูลใน [`esp32/tests/`](../tests/):

- `02_test_ldr/02_test_ldr.ino` — ทดสอบ LDR Photosensitive Module (`AO` + `DO`)
- `04_test_hcsr04/04_test_hcsr04.ino` — ทดสอบ Ultrasonic HC-SR04 (ตรวจวางมือถือบนแท่น)
- `05_test_rgb_led/05_test_rgb_led.ino` — ทดสอบ RGB LED (Common Cathode + PWM)
- `06_test_active_buzzer/06_test_active_buzzer.ino` — ทดสอบ Active Buzzer (นาฬิกาปลุก + เช็ก Active-LOW/HIGH)
- `07_test_ky039_heartbeat/07_test_ky039_heartbeat.ino` — ทดสอบ KY-039 IR Heartbeat (วัดชีพจร BPM + โหมด Serial Plotter)
- `08_test_tm1637_display/08_test_tm1637_display.ino` — ทดสอบ 4-Digit LED Display (TM1637 โชว์เวลานับถอยหลัง Snooze `MM:SS`)

> สำหรับโมดูลฝั่ง **Raspberry Pi 5** (`SHT31`, `Sound TK0862`, `Stepper 28BYJ-48 + ULN2003`, `Pi Camera`) ดูคู่มือการต่อสายและสคริปต์ทดสอบได้ที่ [`pi/WIRING.md`](../../pi/WIRING.md) และ [`pi/test_hardware.py`](../../pi/test_hardware.py)

---

## ตารางสรุปการต่อสาย ESP32-S3-N16R8 (6 Modules)

> **ขาทั้งหมดที่เลือก (`GPIO 4, 5, 7, 8, 9, 11, 12, 13, 14, 17, 18`) ปลอดภัย 100% สำหรับ ESP32-S3-N16R8**
> หลีกเลี่ยงขาต้องห้ามครบทุกกลุ่ม: Strapping (`0, 3, 45, 46`), Native USB (`19, 20`), Flash/OPI PSRAM (`26–37`), UART0 (`43, 44`) และ LED บนบอร์ด (`38, 48`)

| # | อุปกรณ์ / โมดูล | ขาโมดูล | ขาบน ESP32-S3-N16R8 | ไฟเลี้ยง / ข้อควรระวัง |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **LDR Photosensitive Module** *(4 ขา — วัดแสงห้อง)* | `VCC`<br>`GND`<br>`AO`<br>`DO` | `3V3`<br>`GND`<br>`GPIO 4`<br>`GPIO 5` | **ต้องใช้ 3.3V เท่านั้น** เพื่อไม่ให้ `AO` เกิน 3.3V<br>`GPIO 4` คือ `ADC1_CH3` (อ่านค่า Analog 0–100% พร้อม Wi-Fi ได้) |
| **2** | **Ultrasonic HC-SR04** *(ตรวจวางมือถือบนแท่น)* | `VCC`<br>`GND`<br>`TRIG`<br>`ECHO` | `5V` *(หรือ `5VIN`)*<br>`GND`<br>`GPIO 17`<br>`GPIO 18` *(ผ่าน Divider)* | **สำคัญมาก:** HC-SR04 ใช้ไฟ **5V** และขา **`ECHO` ส่งไฟ 5V ออกมา** ต้องผ่าน Voltage Divider `1 kΩ + 2 kΩ` ก่อนเข้า `GPIO 18` |
| **3** | **RGB LED Module** *(4 ขา Common Cathode)* | `GND` / `-`<br>`R`<br>`G`<br>`B` | `GND`<br>`GPIO 11`<br>`GPIO 12`<br>`GPIO 13` | ควบคุมสีผ่าน Hand-Roll Gesture (HSV 0–360°)<br>ถ้าบอร์ดไม่มีตัวต้านทาน SMD ติดมา ให้ต่อตัวต้านทาน `220 Ω–330 Ω` อนุกรมทั้ง 3 ขา R, G, B |
| **4** | **Active Buzzer Module** *(3.3–5V — นาฬิกาปลุก)* | `VCC`<br>`GND`<br>`I/O` / `S` | `3V3`<br>`GND`<br>`GPIO 14` | **แนะนำใช้ 3.3V** เพื่อป้องกันอาการ Buzzer แบบ Active-LOW ดังค้างปิดไม่ลงบน ESP32-S3 |
| **5** | **KY-039 IR Heartbeat Sensor** *(วัดชีพจรปลายนิ้ว)* | `S` *(Signal)*<br>`+` *(VCC)*<br>`-` *(GND)* | `GPIO 7`<br>`3V3`<br>`GND` | **ต้องใช้ 3.3V เท่านั้น** และต่อที่ `GPIO 7` (`ADC1_CH6` ใช้พร้อม Wi-Fi ได้)<br>วางปลายนิ้วแตะเบาๆ และบังแสงไฟห้องขณะวัด |
| **6** | **4-Digit LED Display (TM1637)** *(โชว์เวลา Snooze)* | `VCC`<br>`GND`<br>`CLK`<br>`DIO` | `3V3`<br>`GND`<br>`GPIO 8`<br>`GPIO 9` | **ใช้ 3.3V** (ไม่ต้องลง Library เพิ่ม)<br>โชว์นับถอยหลัง Snooze `MM:SS`, กะพริบ `ALrM`/`00:00` ตอนปลุก, โชว์นาฬิกา `HH:MM` ตอนปกติ |

> **ข้อสำคัญเรื่องไฟเลี้ยง:** ต่อ `GND` ของทุกโมดูลและ ESP32-S3 ร่วมกันทั้งหมด (Common Ground) และเสียบสาย USB-C เข้าบอร์ด ขา `5V` บนบอร์ดจะจ่ายไฟ ~5V จาก USB ให้ HC-SR04

---

## ผังการต่อ Voltage Divider สำหรับขา `ECHO` ของ HC-SR04

ขา `ECHO` ของ HC-SR04 จ่ายแรงดัน **5V** แต่ขา GPIO ของ ESP32-S3 รับได้สูงสุด **3.3V** จึงต้องลดแรงดันด้วยตัวต้านทาน 2 ตัว:

```text
HC-SR04 [ECHO] (5V) ────[ R1 = 1 kΩ ]────┬────► ESP32-S3 [GPIO 18] (~3.33V)
                                         │
                                    [ R2 = 2 kΩ ]
                                         │
                                        GND
```

สูตรคำนวณ: $V_{\text{out}} = 5\text{V} \times \frac{2\text{k}\Omega}{1\text{k}\Omega + 2\text{k}\Omega} = 3.33\text{V}$

**ชุดตัวต้านทานที่ใช้แทนได้:**
- `R1 = 1 kΩ` + `R2 = 1 kΩ สองตัวต่ออนุกรม` (**3.33V**)
- `R1 = 10 kΩ` + `R2 = 10 kΩ สองตัวต่ออนุกรม` (**3.33V**)
- `R1 = 1 kΩ` + `R2 = 1.5 kΩ` (**3.00V**)
- `R1 = 2.2 kΩ` + `R2 = 3.3 kΩ` (**3.00V**)

---

## การตั้งค่า Arduino IDE สำหรับ ESP32-S3-N16R8

1. เปิดไฟล์ `esp32/bedside_lamp/bedside_lamp.ino` (หรือ `esp32/sensor_test/sensor_test.ino` สำหรับทดสอบก่อนต่อ Wi-Fi)
2. ตั้งค่าในเมนู **Tools**:
   - **Board:** `ESP32S3 Dev Module`
   - **Flash Size:** `16MB (128Mb)`
   - **PSRAM:** `OPI PSRAM`
   - **USB CDC On Boot:**
     - เสียบช่อง **`USB` (OTG)** → **`Enabled`**
     - เสียบช่อง **`COM` / `UART`** → **`Disabled`**
3. สำหรับ `bedside_lamp.ino` ต้องติดตั้ง Library 2 ตัว: **PubSubClient** และ **ArduinoJson (v7.x)** และใส่ Wi-Fi / Broker IP ใน `esp32/bedside_lamp/config.h`
4. เปิด **Serial Monitor (`115200` baud)** แล้วกด `RST` 1 ครั้ง

---

## การจูนระยะวางมือถือ (HC-SR04) ใน Model

1. เปิด Serial Monitor แล้วพิมพ์ `d` เพื่อดูค่า `HC-SR04: xx.x cm` แบบ Real-time
2. ลองวางมือถือลงในช่องวางของ Model แล้วดูระยะที่วัดได้จริง (ปกติประมาณ `2–6 cm`)
3. ลองยกมือถือออกแล้วดูระยะตอนว่าง (ปกติ `> 12 cm` หรือ `NO_ECHO`)
4. ปรับค่าใน `esp32/bedside_lamp/config.h` ให้พอดีกับ Model:
   ```cpp
   #define PHONE_DOCKED_MAX_CM    8.0f   // <= 8 cm ถือว่าวางมือถือ
   #define PHONE_UNDOCKED_MIN_CM  11.0f  // >= 11 cm ถือว่ายกมือถือออก (Hysteresis กันเด้ง)
   ```
