# Smart Bedroom IoT

ระบบ **ห้องนอนอัจฉริยะ (Smart Bedroom IoT)** ที่ช่วยติดตามสภาพแวดล้อมและพฤติกรรมการนอน ควบคุมม่าน ไฟโคม RGB และนาฬิกาปลุกด้วยท่ามือแบบไม่ต้องสัมผัส พร้อมสรุปคุณภาพการนอนรายคืนอัตโนมัติด้วย **Google Gemini AI**

---

## ภาพรวมและวัตถุประสงค์

ระบบแบ่งอุปกรณ์ฮาร์ดแวร์ออกเป็น 2 ชุดหลักที่สื่อสารกันผ่าน **MQTT Broker** โดยมี Server รันด้วย **Docker Compose** สำหรับเก็บข้อมูล ตัดสินใจสั่งงานอัตโนมัติ คุมตารางนาฬิกาปลุก สร้างรายงานด้วย AI และแสดงผลแบบ Real-time + ย้อนหลังบน **Grafana**:

1. **ตัวห้องนอน (Gateway — Raspberry Pi 5):** วัดอุณหภูมิและความชื้นด้วย **SHT31 (I2C)** ตรวจจับเสียงรบกวนในห้องด้วย **Sound TK0862** ใช้ **Pi Camera + MediaPipe Hands** ตรวจจับท่ามือสั่งงานม่าน/ไฟ RGB/เลื่อนปลุก และควบคุม **Stepper Motor 28BYJ-48 + ULN2003** เปิด-ปิดม่านพร้อมระบบจูนองศา
2. **โคมไฟและแท่นวางมือถือข้างเตียง (Sensor Node — ESP32-S3-N16R8):** วัดแสงสว่างในห้องแบบ Analog ด้วย **LDR Module** ตรวจจับการวางมือถือในแท่นของ Model ด้วย **Ultrasonic HC-SR04** ควบคุมสีไฟโคม **RGB LED** ด้วยท่าเอียง/หมุนฝ่ามือตามเข็มนาฬิกา และปลุก/Snooze ด้วย **Active Buzzer**

**ความสอดคล้องกับ SDGs**
- **SDG 3 (Good Health & Well-being):** ติดตามสภาพแวดล้อมการนอน เสียงรบกวน พฤติกรรมการเลื่อนปลุก และลดพฤติกรรมเล่นมือถือก่อนนอน
- **SDG 7 (Affordable & Clean Energy):** เปิดม่านรับแสงธรรมชาติตอนเช้าแทนการเปิดไฟ
- **SDG 11 (Sustainable Cities & Communities):** ระบบ Smart Home ต้นทุนต่ำจากโมดูลเซนเซอร์ราคาประหยัด

---

## System Architecture

![Smart Bedroom IoT System Architecture](./Architecture.png)

- **ESP32-S3-N16R8** และ **Raspberry Pi 5** ไม่เชื่อมต่อกันโดยตรง ทุกข้อความส่งผ่าน **Mosquitto MQTT Broker**
- **Telegraf** subscribe ข้อมูลเซนเซอร์จาก MQTT แล้วเขียนลง **InfluxDB 2.x** (เก็บข้อมูลดิบ 30 วัน + downsample ค่าเฉลี่ยทุก 5 นาทีเก็บ 365 วัน)
- **Rules Engine (Python + FastAPI)** รับ event จาก MQTT เพื่อสั่งงานม่าน/ไฟ RGB/นาฬิกาปลุก (`bedroom/cmd/*`), บันทึก event ระหว่างนอน (`sleep_event`) และเรียก **Google Gemini API** สรุปคุณภาพการนอนทุกเช้าเขียนกลับลง InfluxDB (`sleep_report`)
- **Grafana** แสดงผลทั้งแบบ Real-time (รีเฟรชทุก 5 วินาที), ข้อมูลย้อนหลัง 7 วัน และผลวิเคราะห์ AI Sleep Report

---

## อุปกรณ์ เซนเซอร์ และ Actuators

| อุปกรณ์ / โมดูล | วัด / ควบคุมอะไร | การเชื่อมต่อ / ขาที่ใช้งาน | อยู่บน Platform |
| :--- | :--- | :--- | :--- |
| **SHT31 Temp & Humidity** | อุณหภูมิ (±0.2 °C), ความชื้น (±2 %RH) | **I2C-1** (`SDA=GPIO 2`, `SCL=GPIO 3`, addr `0x44`) | Raspberry Pi 5 (Gateway) |
| **Sound Detection TK0862** | ตรวจจับเสียงรบกวนในห้อง (LM393) | Digital Interrupt (`DO=GPIO 4`, `3.3V`) | Raspberry Pi 5 (Gateway) |
| **Pi Camera** | วิเคราะห์ท่ามือ (MediaPipe Hands 320×240) | CSI (`Picamera2`) | Raspberry Pi 5 (Gateway) |
| **Stepper 28BYJ-48 + ULN2003** | เปิด / ปิด / หยุดม่าน + จูนองศา (`4096` half-steps = 360°) | `IN1..IN4 = GPIO 17, 27, 22, 23` (`5V` แยก + Common GND) | Raspberry Pi 5 (Gateway) |
| **LDR Photosensitive Module** | ความสว่างในห้องต่อเนื่อง 0–100% | Analog `AO=GPIO 4` (**ADC1_CH3**) + `DO=GPIO 5` (`3.3V`) | ESP32-S3-N16R8 (Sensor Node) |
| **Ultrasonic HC-SR04** | วัดระยะเพื่อเช็คว่าวางมือถือบนแท่นใน Model หรือยัง | `TRIG=GPIO 17`, `ECHO=GPIO 18` *(ผ่าน Divider 1kΩ+2kΩ)*, `5V` | ESP32-S3-N16R8 (Sensor Node) |
| **RGB LED Module (Common Cathode)** | ไฟโคมข้างเตียง ปรับสีตามท่าหมุนมือ (HSV 0–360°), หรี่, กะพริบเตือน | 3× PWM (`R=GPIO 11`, `G=GPIO 12`, `B=GPIO 13`) | ESP32-S3-N16R8 (Sensor Node) |
| **Active Buzzer (3.3–5V)** | นาฬิกาปลุก + เสียงยืนยันตอน Snooze/ปิดปลุก | Digital (`I/O=GPIO 14`, `3.3V`, Active-LOW default) | ESP32-S3-N16R8 (Sensor Node) |
| **KY-039 (IR Heartbeat)** | วัดชีพจรปลายนิ้วก่อนนอนและหลังตื่น (BPM) | Analog `S=GPIO 7` (**ADC1_CH6**, `3.3V`) | ESP32-S3-N16R8 (Sensor Node) |
| **4-Digit LED Display (TM1637)** | แสดงเวลานับถอยหลัง Snooze (`MM:SS`), สถานะปลุก (`ALrM`/`00:00`) และนาฬิกา (`HH:MM`) | 2-Wire (`CLK=GPIO 8`, `DIO=GPIO 9`, `3.3V`) | ESP32-S3-N16R8 (Sensor Node) |

> **หมายเหตุเรื่องการแบ่งบอร์ด (ไม่ต้องซื้อ ADS1115):** สลับ **LDR** (Analog) ไปอยู่บน **ESP32-S3** ซึ่งมี ADC1 12-bit ในตัว และนำ **Sound TK0862** (Digital LM393) ไปอยู่บน **Raspberry Pi 5** ร่วมกับ **SHT31 (I2C)** ทำให้ได้กราฟแสงต่อเนื่อง 0–100% ครบทุกฟีเจอร์และผ่านเกณฑ์ I2C + ≥2 เซนเซอร์ต่อบอร์ดครบถ้วน ดูผังสายละเอียดได้ที่ [`esp32/sensor_test/WIRING.md`](./esp32/sensor_test/WIRING.md) และ [`pi/WIRING.md`](./pi/WIRING.md)

---

## MQTT Topics Specification

Broker: **Mosquitto** พอร์ต `1883` (TCP) และ `9001` (WebSocket) — โหมด LAN (`allow_anonymous true`)

| Topic | ทิศทาง | QoS / Flags | ตัวอย่าง Payload | คำอธิบาย |
| :--- | :--- | :--- | :--- | :--- |
| `bedroom/room/env` | Pi 5 → Server | QoS 0 | `{"temp":25.4,"hum":58.2}` | อุณหภูมิ/ความชื้นจาก SHT31 ทุก 5 วินาที |
| `bedroom/room/sound` | Pi 5 → Server | QoS 0 | `{"triggers":4,"level":20,"peak":1,"detected":true}` | กิจกรรมเสียงจาก TK0862 ทุก 1 วินาที |
| `bedroom/room/gesture` | Pi 5 → Server | QoS 1 | `{"gesture":"rgb_dial","hue":210,"angle":42.5,"conf":0.93,"fps":15.0,"hands":1}` | ท่ามือ (รวมมุมและ Hue จาก Hand-Roll) |
| `bedroom/lamp/light` | ESP32-S3 → Server | QoS 0 | `{"light":72,"raw":1146,"dark_do":0}` | ระดับแสงห้อง 0–100% จาก LDR ทุก 2 วินาที |
| `bedroom/lamp/phone` | ESP32-S3 → Server | QoS 1, retained | `{"docked":true,"distance_cm":4.2}` | สถานะมือถือและระยะจาก HC-SR04 (ส่งเมื่อเปลี่ยนสถานะ) |
| `bedroom/lamp/heartrate` | ESP32-S3 → Server | QoS 1 | `{"bpm":68}` | ชีพจรปลายนิ้ว (KY-039) เมื่อวัดครบ 5 จังหวะ |
| `bedroom/lamp/state` | ESP32-S3 → Server | QoS 1, retained | `{"on":true,"level":80,"hue":240,"r":0,"g":0,"b":255,"seq":12}` | รายงานสถานะไฟ RGB จริงแบบ Closed-Loop กัน State Desync |
| `bedroom/cmd/curtain` | Server → Pi 5 | QoS 1 | `{"action":"open"}` / `{"action":"set_angle","degrees":180}` | สั่งม่าน (`open`, `close`, `stop`, `set_angle`, `jog`) |
| `bedroom/cmd/lamp` | Server → ESP32-S3 | QoS 1 | `{"action":"color","hue":210,"r":0,"g":128,"b":255,"level":100}` | สั่งไฟ RGB (`on`, `off`, `dim`, `toggle`, `blink`, `color`) |
| `bedroom/cmd/alarm` | Server → ESP32-S3 | QoS 1 | `{"action":"ring"}` / `{"action":"snooze","minutes":5,"total_minutes":10}` | สั่งนาฬิกาปลุก Buzzer (`ring`, `snooze`, `stop`, `beep`) |
| `bedroom/+/status` | Pi 5 & ESP32-S3 → Server | QoS 1, retained, LWT | `online` / `offline` | สถานะการเชื่อมต่อ (`bedroom/room/status`, `bedroom/lamp/status`) |
| `bedroom/cmd/report` *(optional)* | Any → Server | QoS 1 | `{"hours":12}` | สั่งสร้าง AI Sleep Report ทันทีผ่าน MQTT |

---

## Automation Rules & Hand Gestures

### 1. ท่ามือควบคุมอุปกรณ์ (Pi Camera + MediaPipe Hands)
| ท่ามือ (`gesture`) | ลักษณะท่ามือ | เงื่อนไข | คำสั่งที่ส่งออก |
| :--- | :--- | :--- | :--- |
| **`open_palm` → `rgb_dial`** *(Hand Roll)* | **ค้างแบมือ (`open_palm`) ≥ 3.0 วินาที** เพื่อปลดล็อก จากนั้นเอียงฝ่ามือซ้าย→ขวา (`-65°..+115°`) | ค้างปลดล็อก 3.0s แล้วปรับสี Real-time (~5 Hz) | `bedroom/cmd/lamp` → `{"action":"color","hue":0..359,"r":..,"g":..,"b":..}` ไล่สี RGB (ลดมือลง 1 วิ = ล็อกสี) |
| **`peace`** | ชู 2 นิ้ว (ชี้ + กลาง) | ค้าง ≥ 3.0s | `bedroom/cmd/curtain` → `{"action":"open"}` (เปิดม่านถึงองศาที่จูนไว้) |
| **`fist`** | กำมือ 0 นิ้ว | ค้าง ≥ 3.0s | **ขณะปลุกดัง:** ปิดนาฬิกาปลุก (`alarm: stop`)<br>**เวลาปกติ:** ปิดม่าน (`curtain: close`) |
| **`point_up`** | ชูนิ้วชี้ 1 นิ้ว | ค้าง ≥ 3.0s | `bedroom/cmd/lamp` → สลับเปิด/ปิดไฟ RGB (ซิงก์สถานะจริงผ่าน `bedroom/lamp/state`) |
| **`thumbs_up`** *(Snooze)* | **ยกนิ้วโป้งขึ้น** (4 นิ้วที่เหลืองอ) | ค้าง ≥ 3.0s | `bedroom/cmd/alarm` → **`snooze +5 นาที`** (ทำซ้ำเพื่อบวกเวลาเพิ่ม +5/+10/+15 นาทีได้) |

### 2. กฎอัตโนมัติด้านการนอนและนาฬิกาปลุก
- **ตรวจการหยิบมือถือออกจากแท่น (HC-SR04):** เมื่อมือถือถูกยกออกจากแท่นใน Model (`distance_cm ≥ 11 cm`, `docked`: `true` → `false`) ระบบบันทึก `sleep_event` (`type="phone_pickup"`) และสั่งไฟ RGB กะพริบสีส้มแดงเตือน 3 ครั้งทันที (ทำงานได้ไม่ว่าห้องจะมืดหรือสว่าง)
- **บันทึกเสียงรบกวน (TK0862):** เมื่อเสียงเกินเกณฑ์ (`triggers ≥ 3` หรือ `level ≥ 15%` หรือ `peak == 1`) ระบบบันทึก `sleep_event` (`type="disturbance"`) พร้อม cooldown 30 วินาที (ไม่อิงเงื่อนไขความมืด-สว่างของห้อง)
- **นาฬิกาปลุกและ Snooze (Active Buzzer):** ปลุกอัตโนมัติตามเวลาที่ตั้งไว้ (ค่าเริ่มต้น `07:00` น. หรือกด Trigger ทดสอบได้ทันทีผ่าน API) ใช้ท่า **`thumbs_up`** เพื่อเลื่อนปลุกทีละ +5 นาที (บวกเวลาซ้ำได้) และ **`fist`** เพื่อปิดปลุก โดยบันทึกจำนวนครั้งที่ Snooze ลง InfluxDB
- **AI Sleep Report รายคืน (Google Gemini):** ทำงานอัตโนมัติทุกวันเวลา `07:00` (`Asia/Bangkok`) สรุปคะแนน (0–100) และคำแนะนำภาษาไทยจาก SHT31, LDR, TK0862, HC-SR04 และสถิติ Snooze

---

## โครงสร้างโฟลเดอร์

```text
IoTProject/
├── docker-compose.yml                         # Docker Compose Stack (Mosquitto, InfluxDB, Telegraf, Rules Engine, Grafana, Simulator)
├── .env.example                               # ตัวอย่างตัวแปรระบบ Thresholds และเวลาปลุก
├── Architecture.png                           # แผนผังสถาปัตยกรรมระบบ
├── Smart Bedroom IoT — System Design.md       # เอกสารออกแบบระบบฉบับเต็ม
├── esp32/
│   ├── bedside_lamp/                          # เฟิร์มแวร์จริงสำหรับ ESP32-S3-N16R8 (LDR, HC-SR04, RGB LED, Active Buzzer)
│   ├── sensor_test/                           # สเก็ตช์ทดสอบรวม 4 โมดูล + WIRING.md
│   └── tests/                                 # สเก็ตช์ทดสอบแยกทีละโมดูล (02_ldr, 04_hcsr04, 05_rgb, 06_buzzer)
├── pi/
│   ├── gateway.py                             # Raspberry Pi 5 Gateway + Flask Calibration & Evaluation Web UI (:5000)
│   ├── sensors.py                             # SHT31 (I2C smbus2) + Sound TK0862 (gpiozero/lgpio interrupt)
│   ├── curtain.py                             # 28BYJ-48 + ULN2003 Stepper พร้อมควบคุมและบันทึกองศาเปิด-ปิดม่าน
│   ├── gesture.py                             # MediaPipe Hands (Single-Hand + Hand-Roll RGB + thumbs_up Snooze)
│   ├── test_hardware.py                       # สคริปต์ทดสอบ SHT31/TK0862 และจูนองศาม่านผ่าน Terminal
│   ├── eval_tool.py                           # สรุปผล eval_log.csv เป็น Confusion Matrix & FPS
│   └── WIRING.md                              # คู่มือการต่อสายและจูนองศาม่านสำหรับ Raspberry Pi 5
└── server/
    ├── mosquitto/config/mosquitto.conf
    ├── influxdb/init/01-downsampling.sh
    ├── telegraf/telegraf.conf
    ├── grafana/dashboards/smart-bedroom.json
    ├── rules-engine/app/                      # FastAPI + MQTT Rules + Alarm Clock + Gemini AI (:8000)
    └── simulator/sim.py                       # Mock Pi 5 & ESP32-S3 (--seed, --live, --test-rules)
```

---

## วิธีติดตั้งและรัน Server (Quick Start)

1. คัดลอก `.env` และใส่ `GEMINI_API_KEY` (ถ้ามี):
   ```powershell
   Copy-Item .env.example .env
   ```
2. สตาร์ท Docker Compose Stack:
   ```powershell
   docker compose up -d --build
   ```
3. ช่องทางเข้าใช้งาน Services:
   | Service | URL | บัญชีเริ่มต้น |
   | :--- | :--- | :--- |
   | **Grafana Dashboard** | http://localhost:3000 (โฟลเดอร์ **Smart Bedroom → Smart Bedroom IoT**) | `admin` / `smartbedroompass` |
   | **InfluxDB 2.x UI** | http://localhost:8086 (`org: smart-bedroom`, `bucket: bedroom_raw`) | `admin` / `smartbedroompass` |
   | **Alarm & Control Web UI (ตั้งปลุก/คุมไฟ/ม่าน)** | http://localhost:8000 *(หรือ `http://<PC_LAN_IP>:8000` จากมือถือ)* | — |
   | **Rules Engine API (Swagger)** | http://localhost:8000/docs | — |
   | **Pi 5 Gateway & Curtain Calibration UI** | `http://<PI_IP>:5000` | — |
   | **Mosquitto MQTT Broker** | `tcp://<PC_LAN_IP>:1883` (`ws://<PC_LAN_IP>:9001`) | ไม่ใช้รหัสผ่าน (LAN) |

---

## การทดสอบโดยไม่ต้องรอฮาร์ดแวร์ (`simulator`)

```powershell
# 1. ทดสอบ Automation Rules ทั้งหมด (Curtain, RGB Hand-Roll, Alarm Snooze/Dismiss, Phone Pickup, Sound)
docker compose --profile sim run --rm --build simulator --test-rules

# 2. สร้างข้อมูลย้อนหลัง 7 วันสำหรับ Grafana & AI Sleep Report
docker compose --profile sim run --rm simulator --seed

# 3. จำลอง Pi 5 & ESP32-S3 ส่งข้อมูล Real-time ต่อเนื่อง
docker compose --profile sim up -d simulator
```

---

## Rules Engine HTTP API (พอร์ต `8000`)

| Method & Endpoint | หน้าที่ |
| :--- | :--- |
| `GET /health` | ตรวจสถานะ MQTT, InfluxDB และโหมด Gemini AI |
| `GET /api/state` | ดูค่าเซนเซอร์ล่าสุด, สถานะอุปกรณ์, สถานะม่าน/ไฟ RGB และสถานะนาฬิกาปลุก |
| `POST /api/report/generate?hours=12` | สั่งสร้าง AI Sleep Report ทันทีและบันทึกลง InfluxDB |
| `POST /api/cmd/curtain` | สั่งม่าน (`{"action": "open" \| "close" \| "stop" \| "set_angle" \| "jog", "degrees": 180}`) |
| `POST /api/cmd/lamp` | สั่งไฟ RGB (`{"action": "on" \| "off" \| "dim" \| "blink" \| "toggle" \| "color", "hue": 210, "level": 80}`) |
| `GET /api/alarm` | ดูตารางเวลาและสถานะนาฬิกาปลุก (`idle` / `ringing` / `snoozed`) |
| `POST /api/alarm/config` | ตั้งเวลาปลุก (`{"enabled": true, "hour": 7, "minute": 0, "snooze_minutes": 5}`) |
| `POST /api/alarm/trigger` | สั่งปลุกทันที (เหมาะสำหรับทดสอบและเดโม) |
| `POST /api/alarm/snooze` | เลื่อนปลุก/เพิ่มเวลา (`{"minutes": 5}`) |
| `POST /api/alarm/stop` | ปิดนาฬิกาปลุก |
