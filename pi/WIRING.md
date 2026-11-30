# Raspberry Pi 5 Gateway — Wiring & Curtain Angle Calibration Guide

เอกสารคู่มือการต่อสายสำหรับฝั่ง **Raspberry Pi 5 (Gateway)** รองรับการทำงานแบบ Pi 5 Native (`smbus2` + `gpiozero`/`lgpio` + `Picamera2` — ไม่ต้องใช้ `RPi.GPIO` และไม่ต้องใช้ `ADS1115`)

---

## ตารางสรุปการต่อสาย Raspberry Pi 5 (40-Pin Header)

| # | อุปกรณ์ / โมดูล | ขาโมดูล | ขาบน Raspberry Pi 5 (BCM / Physical Pin) | ไฟเลี้ยง / ข้อควรระวัง |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **SHT31 Temp & Humidity** *(I2C)* | `VCC`<br>`GND`<br>`SDA`<br>`SCL` | `3.3V` *(Pin 1)*<br>`GND` *(Pin 6)*<br>`GPIO 2` *(Pin 3 — I2C1 SDA)*<br>`GPIO 3` *(Pin 5 — I2C1 SCL)* | เปิด I2C ใน `sudo raspi-config` → Interface Options → I2C<br>เช็กด้วย `i2cdetect -y 1` ควรขึ้น **`0x44`** |
| **2** | **Sound Detection TK0862** *(LM393 3 ขา)* | `VCC`<br>`GND`<br>`OUT` / `DO` | `3.3V` *(Pin 17)*<br>`GND` *(Pin 14)*<br>`GPIO 4` *(Pin 7)* | **ใช้ 3.3V เท่านั้น** (GPIO Pi 5 ไม่รองรับ 5V)<br>หมุน VR สีน้ำเงินตอนห้องเงียบจนไฟสัญญาณเพิ่งดับพอดี |
| **3** | **Stepper 28BYJ-48 + ULN2003** *(มอเตอร์ม่าน)* | `IN1`<br>`IN2`<br>`IN3`<br>`IN4`<br>`VCC (+)`<br>`GND (-)` | `GPIO 17` *(Pin 11)*<br>`GPIO 27` *(Pin 13)*<br>`GPIO 22` *(Pin 15)*<br>`GPIO 23` *(Pin 16)*<br>`5V` *(แนะนำแหล่งจ่าย 5V แยก)*<br>`GND` *(Pin 9 — Common GND)* | **สำคัญ:** ต่อ GND ของแหล่งจ่าย 5V ร่วมกับ GND ของ Pi 5 เสมอ (หากใช้ Pin 2/4 5V ของ Pi ชั่วคราว ให้แน่ใจว่า Adapter Pi 5 จ่ายไฟ ≥ 5V/5A) |
| **4** | **Camera Pi (CSI)** | Ribbon Cable | `CAM/DISP 0` หรือ `1` | ใช้สายแพ 22-pin (Pi 5) เสียบเข้ากับช่องกล้องบนบอร์ด ทดสอบด้วย `rpicam-hello` |

---

## การติดตั้งและทดสอบบน Raspberry Pi 5

```bash
# 1. ติดตั้ง system packages (Pi 5 native)
sudo apt update
sudo apt install -y python3-picamera2 python3-gpiozero python3-lgpio python3-opencv i2c-tools

# 2. ตรวจว่า SHT31 ขึ้นบน I2C Bus 1 ที่ 0x44
i2cdetect -y 1

# 3. สร้าง venv แบบมองเห็น system-site-packages และลง dependencies
cd pi
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r requirements.txt

# 4. ดาวน์โหลด MediaPipe Hand Landmarker Model
wget -O hand_landmarker.task https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task

# 5. ทดสอบเซนเซอร์ SHT31 + Sound TK0862
python test_hardware.py sensors

# 6. หาองศาเปิด-ปิดม่านที่เหมาะกับ Model (บันทึกอัตโนมัติลง curtain_calibration.json)
python test_hardware.py curtain

# 7. รันระบบจริง (ใส่ IP ของ PC ที่รัน Docker Mosquitto)
python gateway.py --broker 192.168.137.1
```

---

## วิธีหาองศาเปิด-ปิดม่านที่เหมาะสม (28BYJ-48)

มอเตอร์ **28BYJ-48** ในโหมด Half-step 8 จังหวะ หมุนครบ **1 รอบ (360°)** = **4,096 half-steps** สามารถจูนองศาที่พอดีกับ Model ได้ 2 วิธี:

1. **ผ่าน Web UI (`http://<PI_IP>:5000`)** ในกล่อง **Curtain Angle Control & Calibration**:
   - กดปุ่ม `-15° / -45° / +15° / +45°` เลื่อนม่านไปตำแหน่ง **ปิดสนิท** → กด **`Set Closed (0°)`**
   - กดปุ่ม `+15° / +45° / +90°` เลื่อนม่านจน **เปิดสุดพอดี** (เช่น `270°` หรือ `540°`) → กด **`Save Open Angle`**
   - ระบบจะบันทึกค่าองศาลงไฟล์ `pi/curtain_calibration.json` และโหลดใช้อัตโนมัติทุกครั้งที่เปิดเครื่อง
2. **ผ่าน Terminal:** รัน `python test_hardware.py curtain` แล้วพิมพ์ `+45`, `-15`, `zero`, `save`, `open`, `close`
