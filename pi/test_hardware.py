#!/usr/bin/env python3
"""Smart Bedroom IoT — Raspberry Pi 5 Hardware Tester & Curtain Angle Calibrator.

Tests all Pi 5 modules without needing MQTT/Docker running:
  1. SHT31 Temperature & Humidity (I2C-1: SDA=GPIO 2, SCL=GPIO 3, addr 0x44/0x45)
  2. Sound Detection Sensor TK0862 (LM393 DO -> GPIO 4)
  3. Stepper Motor 28BYJ-48 + ULN2003 (IN1..IN4 -> GPIO 17, 27, 22, 23) + Angle Calibration

Usage:
  python test_hardware.py sensors     # Stream SHT31 + Sound TK0862 readings every 1s
  python test_hardware.py curtain     # Interactive CLI to find & save curtain open angle (degrees)
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from curtain import CurtainController
from sensors import SHT31Reader, SoundTK0862Reader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def run_sensor_test(i2c_bus: int, sht31_addr: int, sound_gpio: int) -> int:
    print("=== Raspberry Pi 5 Sensor Test: SHT31 (I2C) + Sound TK0862 (GPIO) ===")
    sht = SHT31Reader(bus_id=i2c_bus, address=sht31_addr)
    snd = SoundTK0862Reader(gpio=sound_gpio, active_low=True)
    print("Press Ctrl+C to stop. (หมุน VR สีน้ำเงินบน TK0862 จนเงียบ=0 แล้วลองตบมือ)\n")
    try:
        while True:
            time.sleep(1.0)
            temp, hum = sht.read()
            sound = snd.read_window()

            sht_str = f"Temp={temp:5.2f} °C  Hum={hum:5.1f} %" if temp is not None else "NOT FOUND (check SDA=GPIO2, SCL=GPIO3, i2cdetect -y 1)"
            if sound is not None:
                snd_str = f"triggers={sound['triggers']:3d}  level={sound['level']:3d}%  peak={sound['peak']}"
                if sound["peak"]:
                    snd_str += " [SOUND!]"
            else:
                snd_str = f"UNAVAILABLE (check GPIO {sound_gpio})"

            print(f"SHT31: {sht_str} | TK0862: {snd_str}")
    except KeyboardInterrupt:
        print("\nStopped sensor test.")
    finally:
        sht.close()
        snd.close()
    return 0


def run_curtain_calibration(open_degrees: float, cal_path: str, mock: bool) -> int:
    print("=== Stepper 28BYJ-48 + ULN2003 Curtain Angle Calibrator ===")
    curtain = CurtainController(
        open_degrees=open_degrees,
        calibration_path=cal_path,
        mock=mock,
    )
    if curtain.mock and not mock:
        print("\n[WARNING] ไม่สามารถจองขา GPIO 17/27/22/23 ได้ (อาจมี gateway.py รันค้างอยู่!)")
        print(f"          สาเหตุ: {curtain.init_error}")
        print("          ขณะนี้ระบบอยู่ในโหมด MOCK มอเตอร์จะไม่หมุนจริง — กรุณาปิด gateway.py ก่อน หรือจูนผ่าน Web UI http://<PI_IP>:5000\n")
    print(f"Loaded open_degrees = {curtain.open_degrees}° ({curtain.max_steps} half-steps, mock={curtain.mock})")
    print("Commands:")
    print("  +<deg> / -<deg>  : Jog motor by degrees (e.g. +45, -15, +180)")
    print("  zero             : Set current position as 0° (Closed)")
    print("  save             : Save current angle as Open Angle -> curtain_calibration.json")
    print("  open / close     : Test moving to calibrated Open / Closed position")
    print("  stop             : Stop motor immediately")
    print("  q                : Quit\n")

    try:
        while True:
            st = curtain.status_dict()
            cmd = input(f"[pos={st['current_degrees']}° / open={st['open_degrees']}° ({st['state']})] > ").strip().lower()
            if not cmd:
                continue
            if cmd in ("q", "quit", "exit"):
                break
            if cmd == "zero":
                curtain.set_zero()
                print("-> Marked current position as 0.0° (Closed).")
            elif cmd == "save":
                try:
                    res = curtain.save_open_angle()
                    print(f"-> Saved open_degrees = {res['open_degrees']}° ({res['max_steps']} half-steps) to {cal_path}!")
                except ValueError as exc:
                    print(f"-> Error: {exc}")
            elif cmd in ("open", "close", "stop"):
                curtain.handle_action(cmd)
            else:
                try:
                    deg = float(cmd)
                    curtain.handle_action("jog", degrees=deg)
                    print(f"-> Jogging {deg:+.1f}°...")
                except ValueError:
                    print("-> Unknown command. Enter +/-degrees (e.g. +30, -15), zero, save, open, close, stop, or q.")
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        curtain.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Raspberry Pi 5 Hardware Test & Curtain Angle Calibration")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_sens = sub.add_parser("sensors", help="Test SHT31 (I2C) and Sound TK0862 (GPIO)")
    p_sens.add_argument("--i2c-bus", type=int, default=1)
    p_sens.add_argument("--sht31-addr", type=lambda x: int(x, 0), default=0x44)
    p_sens.add_argument("--sound-gpio", type=int, default=4)

    p_curt = sub.add_parser("curtain", help="Interactive 28BYJ-48 curtain angle calibration")
    p_curt.add_argument("--open-degrees", type=float, default=180.0)
    p_curt.add_argument("--cal-path", default="curtain_calibration.json")
    p_curt.add_argument("--mock", action="store_true")

    args = parser.parse_args()
    if args.mode == "sensors":
        return run_sensor_test(args.i2c_bus, args.sht31_addr, args.sound_gpio)
    return run_curtain_calibration(args.open_degrees, args.cal_path, args.mock)


if __name__ == "__main__":
    sys.exit(main())
