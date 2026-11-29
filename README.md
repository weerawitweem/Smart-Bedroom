# Smart Bedroom IoT

ระบบ **ห้องนอนอัจฉริยะ (Smart Bedroom IoT)** ที่ช่วยติดตามสภาพแวดล้อมและพฤติกรรมการนอน ควบคุมม่านและไฟโคมข้างเตียงด้วยท่ามือแบบไม่ต้องสัมผัส พร้อมสรุปคุณภาพการนอนรายคืนอัตโนมัติด้วย **Google Gemini AI**

---

## ภาพรวมและวัตถุประสงค์

ระบบแบ่งอุปกรณ์ฮาร์ดแวร์ออกเป็น 2 ชุดหลักที่สื่อสารกันผ่าน **MQTT Broker** โดยมี Server รันด้วย **Docker Compose** สำหรับเก็บข้อมูล ตัดสินใจสั่งงานอัตโนมัติ สร้างรายงานด้วย AI และแสดงผลแบบ Real-time + ย้อนหลังบน **Grafana**:

1. **ตัวห้องนอน (Gateway — Raspberry Pi):** วัดอุณหภูมิ ความชื้น แสงสว่าง ใช้กล้องร่วมกับ **MediaPipe Hands** ตรวจจับท่ามือเพื่อสั่งงาน และควบคุมมอเตอร์เปิด/ปิดม่าน
2. **โคมไฟข้างเตียง (Sensor Node — ESP32):** เป็นแท่นวางมือถือ ตรวจว่ามือถือวางอยู่บนแท่นหรือไม่ วัดระดับเสียงรบกวนระหว่างนอน วัดชีพจรก่อนนอน/หลังตื่น และควบคุมไฟโคมเตือน

**ความสอดคล้องกับ SDGs**
- **SDG 3 (Good Health & Well-being):** ติดตามสภาพแวดล้อมการนอน ชีพจร เสียงรบกวน และลดพฤติกรรมเล่นมือถือก่อนนอน
- **SDG 7 (Affordable & Clean Energy):** เปิดม่านรับแสงธรรมชาติตอนเช้าแทนการเปิดไฟ
- **SDG 11 (Sustainable Cities & Communities):** ระบบ Smart Home ต้นทุนต่ำจากโมดูลเซนเซอร์ราคาประหยัด

---

## System Architecture

![Smart Bedroom IoT System Architecture](./Architecture.png)

- **ESP32** และ **Raspberry Pi** ไม่เชื่อมต่อกันโดยตรง ทุกข้อความส่งผ่าน **Mosquitto MQTT Broker**
- **Telegraf** subscribe ข้อมูลเซนเซอร์จาก MQTT แล้วเขียนลง **InfluxDB 2.x** (เก็บข้อมูลดิบ 30 วัน + downsample ค่าเฉลี่ยทุก 5 นาทีเก็บ 365 วัน)
- **Rules Engine (Python + FastAPI)** รับ event จาก MQTT เพื่อสั่งงานม่าน/ไฟ (`bedroom/cmd/*`), บันทึก event ระหว่างนอน (`sleep_event`) และเรียก **Google Gemini API** สรุปคุณภาพการนอนทุกเช้าเขียนกลับลง InfluxDB (`sleep_report`)
- **Grafana** แสดงผลทั้งแบบ Real-time (รีเฟรชทุก 5 วินาที), ข้อมูลย้อนหลัง 7 วัน และผลวิเคราะห์ AI Sleep Report

---

## อุปกรณ์ เซนเซอร์ และ Actuators

| อุปกรณ์ / โมดูล | วัด / ควบคุมอะไร | การเชื่อมต่อ | อยู่บน Platform |
| :--- | :--- | :--- | :--- |
| **KY-015 (DHT11)** | อุณหภูมิ (0–50 °C), ความชื้น (20–90 %RH) | Digital single-wire (อ่านทุก 5 วินาที) | Raspberry Pi (Gateway) |
| **KY-018 (LDR)** | ระดับความสว่างในห้อง | Analog → **ADS1115 (I2C)** | Raspberry Pi (Gateway) |
| **Pi Camera / USB Cam** | ภาพท่ามือ (MediaPipe Hands 320×240) | CSI / USB | Raspberry Pi (Gateway) |
| **Curtain Motor** | เปิด / ปิด / หยุดม่าน | Servo / Stepper | Raspberry Pi (Gateway) |
| **KY-037 (Microphone)** | ระดับเสียงรบกวน / เสียงกรน | Analog (**ADC1 GPIO 32–39**) + Digital threshold | ESP32 (Sensor Node) |
| **KY-039 (IR Heartbeat)** | ชีพจรปลายนิ้ว (BPM ก่อนนอนและหลังตื่น) | Analog (**ADC1 GPIO 32–39**) | ESP32 (Sensor Node) |
| **KY-010 (Optical Break)** | ตรวจจับการวางมือถือบนแท่น | Digital | ESP32 (Sensor Node) |
| **Bedside Lamp LED/Relay** | เปิด/ปิด, หรี่ไฟ, กะพริบเตือน | PWM / Relay | ESP32 (Sensor Node) |

> **ข้อควรระวังฝั่งฮาร์ดแวร์:** บน ESP32 ต้องต่อ KY-037 และ KY-039 ที่ขา **ADC1 (GPIO 32–39)** เท่านั้น เพราะ ADC2 ใช้งานไม่ได้เมื่อเปิด Wi-Fi

---

## MQTT Topics Specification

Broker: **Mosquitto** พอร์ต `1883` (TCP) และ `9001` (WebSocket) — โหมด LAN (`allow_anonymous true`)

| Topic | ทิศทาง | QoS / Flags | ตัวอย่าง Payload | คำอธิบาย |
| :--- | :--- | :--- | :--- | :--- |
| `bedroom/room/env` | Pi → Server | QoS 0 | `{"temp":27.1,"hum":62,"light":340}` | ส่งสภาพห้องทุก 5 วินาที |
| `bedroom/room/gesture` | Pi → Server | QoS 1 | `{"gesture":"open_palm","conf":0.93,"fps":14}` | ท่ามือที่ตรวจพบ พร้อม confidence และ FPS |
| `bedroom/lamp/sound` | ESP32 → Server | QoS 0 | `{"level":512,"peak":1}` | ระดับเสียงทุก 1 วินาที |
| `bedroom/lamp/heartrate` | ESP32 → Server | QoS 1 | `{"bpm":68}` | ชีพจรเมื่อวัดเสร็จแต่ละครั้ง |
| `bedroom/lamp/phone` | ESP32 → Server | QoS 1, retained | `{"docked":true}` | สถานะมือถือบนแท่น (ส่งเมื่อเปลี่ยนสถานะ) |
| `bedroom/cmd/curtain` | Server → Pi | QoS 1 | `{"action":"open"}` | สั่งม่าน (`open`, `close`, `stop`) |
| `bedroom/cmd/lamp` | Server → ESP32 | QoS 1 | `{"action":"dim","level":30}` | สั่งไฟโคม (`on`, `off`, `dim`, `blink`) |
| `bedroom/+/status` | Pi & ESP32 → Server | QoS 1, retained, LWT | `online` / `offline` | สถานะการเชื่อมต่อ (`bedroom/room/status`, `bedroom/lamp/status`) |
| `bedroom/cmd/report` *(optional)* | Any → Server | QoS 1 | `{"hours":12}` | สั่งสร้าง AI Sleep Report ทันทีผ่าน MQTT |

---

## Automation Rules & Hand Gestures

### 1. ท่ามือควบคุมอุปกรณ์ (ต้องค้างท่า ≥ 1 วินาที, confidence ≥ 0.75)
| ท่ามือ (`gesture`) | Alias ที่รองรับ | กฎการนับนิ้ว | คำสั่งที่ส่งออก |
| :--- | :--- | :--- | :--- |
| `open_palm` | `PAPER` | เหยียดครบ 5 นิ้ว | `bedroom/cmd/curtain` → `{"action":"open"}` |
| `fist` | `ROCK` | กำมือ 0 นิ้ว | `bedroom/cmd/curtain` → `{"action":"close"}` |
| `peace` | `SCISSORS` | เหยียดนิ้วชี้ + นิ้วกลาง | `bedroom/cmd/curtain` → `{"action":"stop"}` |
| `point_up` | — | เหยียดเฉพาะนิ้วชี้ | `bedroom/cmd/lamp` → สลับ `on`/`off` |

> หากฝั่ง Raspberry Pi เช็กเวลาค้างท่ามาแล้ว สามารถส่ง `"held": true` ใน JSON หรือตั้ง `GESTURE_HOLD_SECONDS=0` ใน `.env` ได้

### 2. กฎอัตโนมัติด้านการนอน
- **ตรวจการเล่นมือถือหลังปิดไฟ:** เมื่อห้องมืด (`light < LIGHT_DARK_THRESHOLD`) และมือถือถูกยกออกจากแท่น (`docked`: `true` → `false`) ระบบจะบันทึก `sleep_event` (`type="phone_pickup"`) และสั่งไฟโคมกะพริบเตือน (`{"action":"blink","times":3,"level":30}`)
- **บันทึกเสียงรบกวนระหว่างนอน:** เมื่อห้องมืดและระดับเสียงเกิน `SOUND_DISTURBANCE_THRESHOLD` (หรือ `peak == 1`) ระบบจะบันทึก `sleep_event` (`type="disturbance"`) พร้อม cooldown 30 วินาที
- **เปิดม่านอัตโนมัติตอนเช้า:** ช่วง 06:00–09:00 น. หากแสงสว่างผ่านเกณฑ์ `LIGHT_MORNING_THRESHOLD` และม่านปิดอยู่ จะสั่งเปิดม่านให้อัตโนมัติวันละ 1 ครั้ง
- **AI Sleep Report รายคืน (Google Gemini):** ทำงานอัตโนมัติทุกวันเวลา `07:00` (`Asia/Bangkok`) หรือสั่งรันเองได้ทุกเมื่อผ่าน API / MQTT โดยสรุปคะแนน (0–100) และคำแนะนำภาษาไทยบันทึกลง InfluxDB measurement `sleep_report` (มี model fallback chain และ mock fallback อัตโนมัติเมื่อไม่ได้ใส่ API key)

---

## โครงสร้างโฟลเดอร์

```text
Smart-Bedroom/
├── docker-compose.yml                         # Docker Compose Stack ทั้งหมด
├── .env.example                               # ตัวอย่างตัวแปรระบบและ thresholds
├── Architecture.png                           # แผนผังสถาปัตยกรรมระบบ
├── Smart Bedroom IoT — System Design.md       # เอกสารออกแบบระบบฉบับเต็ม
├── Rock-Paper-Scrissor-Example.py             # ตัวอย่างโค้ดกล้อง Pi + MediaPipe Tasks
└── server/
    ├── mosquitto/config/mosquitto.conf        # MQTT Broker config (TCP 1883 / WS 9001)
    ├── influxdb/init/01-downsampling.sh       # สร้าง bucket bedroom_5m + Flux task 5 นาที
    ├── telegraf/telegraf.conf                 # 6 MQTT consumers → InfluxDB 2.x
    ├── grafana/
    │   ├── provisioning/                      # Auto-provision InfluxDB datasource & dashboard
    │   └── dashboards/smart-bedroom.json      # Dashboard 16 panels (Real-time + 7-Day + AI)
    ├── rules-engine/                          # Python Automation + Gemini AI + FastAPI (:8000)
    │   ├── Dockerfile
    │   ├── requirements.txt
    │   └── app/
    │       ├── main.py
    │       ├── config.py
    │       ├── rules.py
    │       ├── influx_store.py
    │       └── ai_report.py
    └── simulator/                             # Mock ESP32 & Pi (profile: sim)
        ├── Dockerfile
        ├── requirements.txt
        └── sim.py
```

---

## วิธีติดตั้งและรัน Server (Quick Start)

### 1. สิ่งที่ต้องมี
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (พร้อม Docker Compose v2)
- *(Optional)* Google Gemini API Key จาก [Google AI Studio](https://aistudio.google.com/apikey) — หากยังไม่ใส่ ระบบจะใช้โหมด mock สรุปผลให้ทดสอบได้ทันที

### 2. สร้างไฟล์ `.env`
```powershell
Copy-Item .env.example .env
```
เปิด `.env` เพื่อใส่ `GEMINI_API_KEY` (ถ้ามี) และปรับค่า threshold ตามฮาร์ดแวร์จริง เช่น `LIGHT_DARK_THRESHOLD`, `LIGHT_DARK_WHEN_BELOW`, `SOUND_DISTURBANCE_THRESHOLD`

### 3. สตาร์ท Docker Compose Stack
```powershell
docker compose up -d --build
```
ตรวจสอบสถานะทุก service:
```powershell
docker compose ps
```

### 4. ช่องทางเข้าใช้งาน Services
| Service | URL | บัญชีเริ่มต้น (ตั้งใน `.env`) |
| :--- | :--- | :--- |
| **Grafana Dashboard** | http://localhost:3000 (โฟลเดอร์ **Smart Bedroom → Smart Bedroom IoT**) | `admin` / `smartbedroompass` |
| **InfluxDB 2.x UI** | http://localhost:8086 (`org: smart-bedroom`, `bucket: bedroom_raw`) | `admin` / `smartbedroompass` |
| **Rules Engine API (Swagger)** | http://localhost:8000/docs | — |
| **Mosquitto MQTT Broker** | `tcp://<PC_LAN_IP>:1883` (`ws://<PC_LAN_IP>:9001`) | ไม่ใช้รหัสผ่าน (LAN) |

---

## การทดสอบโดยไม่ต้องรอฮาร์ดแวร์ (`simulator`)

`simulator` อยู่ใน profile `sim` จึง **ไม่รัน** ตอน `docker compose up -d` ปกติ เพื่อไม่ให้ข้อมูลจำลองปนกับฮาร์ดแวร์จริง

```powershell
# 1. ทดสอบ Automation Rules ทั้งหมดผ่าน MQTT อัตโนมัติ
docker compose --profile sim run --rm --build simulator --test-rules

# 2. สร้างข้อมูลย้อนหลัง 7 วัน เพื่อให้กราฟ Historical บน Grafana และ AI Report มีข้อมูลทดสอบ
docker compose --profile sim run --rm simulator --seed

# 3. จำลอง ESP32 และ Raspberry Pi ส่งข้อมูลแบบ Real-time ต่อเนื่อง
docker compose --profile sim up -d simulator

# หยุดตัวจำลองเมื่อพร้อมต่ออุปกรณ์จริง
docker compose --profile sim stop simulator
```

**ล้างข้อมูลจำลองทั้งหมดใน InfluxDB เพื่อเริ่มเก็บข้อมูลจริง:**
```powershell
docker compose down -v
docker compose up -d
```

---

## Rules Engine HTTP API (พอร์ต `8000`)

| Method & Endpoint | หน้าที่ |
| :--- | :--- |
| `GET /health` | ตรวจสถานะการเชื่อมต่อ MQTT, InfluxDB และโหมด AI |
| `GET /api/state` | ดูค่าเซนเซอร์ล่าสุด, สถานะอุปกรณ์ online/offline, สถานะม่าน/ไฟ และประวัติคำสั่งล่าสุด |
| `POST /api/report/generate?hours=12` | สั่งสร้าง AI Sleep Report ทันทีและบันทึกลง InfluxDB (เหมาะสำหรับเดโม) |
| `POST /api/cmd/curtain` | สั่งม่านทดสอบ (`{"action": "open" \| "close" \| "stop"}`) |
| `POST /api/cmd/lamp` | สั่งไฟโคมทดสอบ (`{"action": "on" \| "off" \| "dim" \| "blink" \| "toggle", "level": 30}`) |

---

## การเชื่อมต่อ Raspberry Pi & ESP32 บน Windows LAN

1. เชื่อม PC, Raspberry Pi และ ESP32 เข้ากับ Wi-Fi หรือ Hotspot วงเดียวกัน
2. เปิด Inbound Firewall บน Windows สำหรับพอร์ต `1883` (รัน PowerShell แบบ **Run as Administrator** ครั้งเดียว):
   ```powershell
   New-NetFirewallRule -DisplayName "Smart Bedroom MQTT 1883" -Direction Inbound -Protocol TCP -LocalPort 1883 -Action Allow
   ```
3. เช็ก IPv4 ของเครื่อง PC ด้วยคำสั่ง `ipconfig` แล้วนำไปใส่เป็น MQTT Broker Host ในโค้ดของ Raspberry Pi และ ESP32 (พอร์ต `1883`)

> **หมายเหตุกรณีรันบน Windows + iPhone Personal Hotspot:** หาก `docker compose up` เจอ error `lookup registry-1.docker.io: no such host` ให้ตั้ง IPv4 DNS ของ Wi-Fi บน Windows เป็น `8.8.8.8` / `1.1.1.1` (หรือเพิ่ม `dnsTunneling=true` ใน `%USERPROFILE%\.wslconfig`) แล้ว Restart Docker Desktop

---

## โครงสร้างข้อมูลใน InfluxDB 2.x

- **Primary bucket:** `bedroom_raw` (retention `30d`)
- **Downsampled bucket:** `bedroom_5m` (retention `365d`, ค่าเฉลี่ย `env` และ `sound` ทุก 5 นาทีผ่าน Flux Task)

| Measurement | Tags | Fields | แหล่งข้อมูล |
| :--- | :--- | :--- | :--- |
| `env` | `device=pi` | `temp`, `hum`, `light` | Telegraf ← `bedroom/room/env` |
| `gesture` | `device=pi` | `gesture` (string), `conf`, `fps` | Telegraf ← `bedroom/room/gesture` |
| `sound` | `device=lamp` | `level`, `peak` | Telegraf ← `bedroom/lamp/sound` |
| `heartrate` | `device=lamp` | `bpm` | Telegraf ← `bedroom/lamp/heartrate` |
| `phone` | `device=lamp` | `docked` (bool) | Telegraf ← `bedroom/lamp/phone` |
| `device_status` | `device=room\|lamp` | `status` (`online`/`offline`) | Telegraf ← `bedroom/+/status` |
| `sleep_event` | `type=phone_pickup\|disturbance`, `device=lamp` | `count`, `level` | Rules Engine |
| `sleep_report` | `date=YYYY-MM-DD` | `score` (0–100), `summary` | Rules Engine (Gemini AI) |
