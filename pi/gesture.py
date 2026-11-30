from __future__ import annotations

import colorsys
import logging
import math
import os
import threading
import time
from collections import deque
from datetime import datetime
from enum import IntEnum
from typing import Any, Callable

import cv2
import numpy as np

from config import PiConfig

logger = logging.getLogger("pi.gesture")


class HandLandmark(IntEnum):
    WRIST = 0
    THUMB_CMC = 1
    THUMB_MCP = 2
    THUMB_IP = 3
    THUMB_TIP = 4
    INDEX_FINGER_MCP = 5
    INDEX_FINGER_PIP = 6
    INDEX_FINGER_DIP = 7
    INDEX_FINGER_TIP = 8
    MIDDLE_FINGER_MCP = 9
    MIDDLE_FINGER_PIP = 10
    MIDDLE_FINGER_DIP = 11
    MIDDLE_FINGER_TIP = 12
    RING_FINGER_MCP = 13
    RING_FINGER_PIP = 14
    RING_FINGER_DIP = 15
    RING_FINGER_TIP = 16
    PINKY_MCP = 17
    PINKY_PIP = 18
    PINKY_DIP = 19
    PINKY_TIP = 20


HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
    (5, 9), (9, 13), (13, 17),
]


def _dist2d(a: Any, b: Any) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def compute_hand_roll_deg(hand_landmarks: list[Any]) -> float:
    """Compute clockwise hand roll angle in degrees relative to straight up (12 o'clock = 0°).

    - Straight up (12 o'clock):   0°
    - Tilted clockwise / right:  +90° (3 o'clock)
    - Tilted counter-CW / left:  -90° (9 o'clock)
    """
    wrist = hand_landmarks[HandLandmark.WRIST]
    middle_mcp = hand_landmarks[HandLandmark.MIDDLE_FINGER_MCP]
    dx = middle_mcp.x - wrist.x
    dy = middle_mcp.y - wrist.y
    return math.degrees(math.atan2(dx, -dy))


def roll_deg_to_hue(roll_deg: float, min_deg: float = -65.0, max_deg: float = 115.0) -> int:
    """Map hand roll angle (left -> right / clockwise) linearly onto HSV Hue 0..359°."""
    span = max(1.0, max_deg - min_deg)
    clamped = max(min_deg, min(max_deg, roll_deg))
    norm = (clamped - min_deg) / span
    return int(round(norm * 359.0)) % 360


def hue_to_rgb(hue_deg: float) -> tuple[int, int, int]:
    """Convert HSV hue (0..360) with S=1, V=1 to (R, G, B) in 0..255."""
    h = (hue_deg % 360.0) / 360.0
    r, g, b = colorsys.hsv_to_rgb(h, 1.0, 1.0)
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


def _is_finger_extended(lm: list[Any], tip: int, pip: int, mcp: int) -> bool:
    """Rotation-invariant finger extension check (works at any hand tilt/roll angle)."""
    wrist = lm[HandLandmark.WRIST]
    return (
        _dist2d(lm[tip], wrist) > _dist2d(lm[pip], wrist) * 1.10
        and _dist2d(lm[tip], lm[mcp]) > _dist2d(lm[pip], lm[mcp]) * 1.15
    )


def classify_hand(
    hand_landmarks: list[Any],
    rgb_dial_unlocked: bool = False,
) -> tuple[str, float]:
    """Classify 21 MediaPipe hand landmarks into Smart Bedroom gestures + roll angle.

    Rules:
      - Open palm (4-5 extended fingers):
          * Before unlock -> 'open_palm' (hold >= 3s to unlock RGB dial!)
          * Once unlocked -> 'rgb_dial' (roll hand left <-> right to control RGB Hue!)
      - 'peace' (index + middle)   -> Open curtain (hold >= 3s)
      - 'fist' (0 fingers)         -> Close curtain / Stop alarm if ringing (hold >= 3s)
      - 'point_up' (index only)    -> Toggle RGB lamp ON/OFF (hold >= 3s)
      - 'thumbs_up' (thumb up)     -> Snooze alarm +5 min (hold >= 3s)
    """
    lm = hand_landmarks
    roll_deg = compute_hand_roll_deg(lm)

    is_index_open = _is_finger_extended(
        lm, HandLandmark.INDEX_FINGER_TIP, HandLandmark.INDEX_FINGER_PIP, HandLandmark.INDEX_FINGER_MCP
    )
    is_middle_open = _is_finger_extended(
        lm, HandLandmark.MIDDLE_FINGER_TIP, HandLandmark.MIDDLE_FINGER_PIP, HandLandmark.MIDDLE_FINGER_MCP
    )
    is_ring_open = _is_finger_extended(
        lm, HandLandmark.RING_FINGER_TIP, HandLandmark.RING_FINGER_PIP, HandLandmark.RING_FINGER_MCP
    )
    is_pinky_open = _is_finger_extended(
        lm, HandLandmark.PINKY_TIP, HandLandmark.PINKY_PIP, HandLandmark.PINKY_MCP
    )

    thumb_tip_dist = _dist2d(lm[HandLandmark.THUMB_TIP], lm[HandLandmark.PINKY_MCP])
    thumb_ip_dist = _dist2d(lm[HandLandmark.THUMB_IP], lm[HandLandmark.PINKY_MCP])
    is_thumb_open = thumb_tip_dist > thumb_ip_dist * 1.08

    # Open palm: hold 'open_palm' >= 3s to unlock 'rgb_dial' (never opens curtain)
    if is_index_open and is_middle_open and is_ring_open and is_pinky_open:
        if rgb_dial_unlocked:
            return "rgb_dial", roll_deg
        if is_thumb_open:
            return "open_palm", roll_deg
        return "unknown", roll_deg

    # All 4 main fingers curled -> distinguish 'thumbs_up' (snooze) vs 'fist' (close/stop alarm)
    if not is_index_open and not is_middle_open and not is_ring_open and not is_pinky_open:
        thumb_tip = lm[HandLandmark.THUMB_TIP]
        thumb_ip = lm[HandLandmark.THUMB_IP]
        thumb_mcp = lm[HandLandmark.THUMB_MCP]
        index_mcp = lm[HandLandmark.INDEX_FINGER_MCP]
        thumb_pointing_up = (
            thumb_tip.y < thumb_ip.y < thumb_mcp.y
            and thumb_tip.y < index_mcp.y - 0.015
            and _dist2d(thumb_tip, index_mcp) > _dist2d(thumb_ip, index_mcp) * 1.05
        )
        if thumb_pointing_up:
            return "thumbs_up", roll_deg
        return "fist", roll_deg

    if is_index_open and not is_middle_open and not is_ring_open and not is_pinky_open:
        return "point_up", roll_deg

    if is_index_open and is_middle_open and not is_ring_open and not is_pinky_open:
        return "peace", roll_deg

    return "unknown", roll_deg


# Only single-hand command gestures are published (open_palm alone unlocks rgb_dial locally on Pi)
VALID_PUBLISH_GESTURES = (
    "peace",
    "fist",
    "point_up",
    "thumbs_up",
    "rgb_dial",
)


def resolve_multi_hand_gesture(per_hand: list[tuple[str, float]]) -> tuple[str, float]:
    """Resolve detected hand(s) into a single-hand gesture & confidence (2-hand commands disabled)."""
    if not per_hand:
        return "none", 0.0
    if len(per_hand) == 1:
        return per_hand[0]
    min_conf = min(c for _, c in per_hand)
    return "ambiguous", min_conf


class RgbDialGate:
    """State machine requiring a continuous open_palm hold (>= 3.0s) before unlocking rgb_dial.

    - Hold open_palm for `unlock_hold_seconds` -> unlocks rgb_dial immediately.
    - While unlocked, open_palm becomes rgb_dial so hand roll adjusts RGB Hue continuously.
    - When hand drops or switches to another gesture for `latch_timeout` -> locks color & re-locks gate.
    """

    def __init__(
        self,
        unlock_hold_seconds: float = 3.0,
        latch_timeout: float = 1.0,
        max_gap_seconds: float = 0.6,
    ) -> None:
        self.unlock_hold_seconds = max(0.0, float(unlock_hold_seconds))
        self.latch_timeout = max(0.2, float(latch_timeout))
        self.max_gap_seconds = max(0.1, float(max_gap_seconds))

        self.unlocked: bool = False
        self._hold_started_at: float | None = None
        self._hold_last_seen_at: float = 0.0
        self._unlocked_last_seen_at: float = 0.0

    def update(self, gesture: str, hands_count: int, now: float) -> tuple[str, float]:
        """Advance gate state and return (effective_gesture, unlock_progress_0_to_1)."""
        # Multi-hand frames or explicit non-palm gestures immediately exit rgb_dial mode
        if hands_count != 1 or gesture in ("fist", "peace", "point_up", "thumbs_up"):
            self._hold_started_at = None
            if gesture in ("fist", "peace", "point_up", "thumbs_up") or hands_count >= 2:
                self.unlocked = False
            elif self.unlocked and (now - self._unlocked_last_seen_at) > self.latch_timeout:
                self.unlocked = False
            return gesture, 0.0

        if gesture in ("open_palm", "rgb_dial"):
            if self.unlocked:
                self._unlocked_last_seen_at = now
                return "rgb_dial", 1.0

            if self._hold_started_at is None or (now - self._hold_last_seen_at) > self.max_gap_seconds:
                self._hold_started_at = now
            self._hold_last_seen_at = now

            elapsed = now - self._hold_started_at
            progress = 1.0 if self.unlock_hold_seconds <= 0 else min(1.0, elapsed / self.unlock_hold_seconds)
            if elapsed >= self.unlock_hold_seconds:
                self.unlocked = True
                self._unlocked_last_seen_at = now
                self._hold_started_at = None
                return "rgb_dial", 1.0
            return "open_palm", progress

        # Unknown / brief blur
        if self._hold_started_at is not None and (now - self._hold_last_seen_at) > self.max_gap_seconds:
            self._hold_started_at = None
        if self.unlocked and (now - self._unlocked_last_seen_at) > self.latch_timeout:
            self.unlocked = False
        return gesture, 0.0


class GestureCamera:
    """Runs Pi Camera (or USB webcam) + MediaPipe HandLandmarker (3s hold + open_palm->rgb_dial unlock)."""

    def __init__(
        self,
        cfg: PiConfig,
        on_gesture: Callable[[str, float, float, int, dict[str, Any] | None], None] | None = None,
        status_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.on_gesture = on_gesture
        self.status_provider = status_provider

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._frame_lock = threading.Lock()
        self._latest_jpeg: bytes | None = None
        self._latest_frame: np.ndarray | None = None

        self.fps_history: deque[float] = deque(maxlen=300)
        self.latest_gesture: str = "none"
        self.latest_conf: float = 0.0
        self.latest_hands_count: int = 0
        self.latest_per_hand: list[str] = []
        self.latest_fps: float = 0.0
        self.latest_detect_ms: float = 0.0
        self.latest_roll_deg: float | None = None
        self.latest_rgb_hue: int | None = None
        self.latest_rgb_color: tuple[int, int, int] | None = None
        self.latest_rgb_unlocked: bool = False
        self.latest_hold_progress: float = 0.0

        self._last_publish_ts: float = 0.0
        self._rgb_gate = RgbDialGate(
            unlock_hold_seconds=cfg.rgb_unlock_hold_seconds,
            latch_timeout=cfg.rgb_dial_latch_timeout,
        )
        self._smoothed_roll: float | None = None

        # Visual hold timer on HUD for discrete gestures (matches Rules Engine 3s hold)
        self._hud_hold_gesture: str | None = None
        self._hud_hold_start: float = 0.0
        self._hud_hold_last_seen: float = 0.0

        self._picam2 = None
        self._cap = None
        self._detector = None

    def _init_camera(self) -> None:
        if self.cfg.use_usb_camera:
            cap = cv2.VideoCapture(self.cfg.usb_camera_index)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.cfg.camera_width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg.camera_height)
            if not cap.isOpened():
                raise RuntimeError(f"Could not open USB camera index {self.cfg.usb_camera_index}")
            self._cap = cap
            logger.info("Opened USB camera %d at %dx%d", self.cfg.usb_camera_index, self.cfg.camera_width, self.cfg.camera_height)
        else:
            from picamera2 import Picamera2

            picam2 = Picamera2()
            picam2.configure(
                picam2.create_preview_configuration(
                    main={"format": "RGB888", "size": (self.cfg.camera_width, self.cfg.camera_height)}
                )
            )
            picam2.start()
            self._picam2 = picam2
            logger.info("Started Picamera2 at %dx%d", self.cfg.camera_width, self.cfg.camera_height)

    def _init_detector(self) -> None:
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision

        if not os.path.exists(self.cfg.model_path):
            raise FileNotFoundError(
                f"MediaPipe model not found at '{self.cfg.model_path}'. Download it with:\n"
                "wget -O hand_landmarker.task "
                "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
            )

        base_options = mp_python.BaseOptions(model_asset_path=self.cfg.model_path)
        options = mp_vision.HandLandmarkerOptions(
            base_options=base_options,
            num_hands=self.cfg.num_hands,
            min_hand_detection_confidence=self.cfg.min_detection_conf,
            min_tracking_confidence=self.cfg.min_tracking_conf,
            running_mode=mp_vision.RunningMode.IMAGE,
        )
        self._mp = mp
        self._detector = mp_vision.HandLandmarker.create_from_options(options)
        logger.info("Loaded MediaPipe HandLandmarker from %s (max num_hands=%d)", self.cfg.model_path, self.cfg.num_hands)

    def _read_frame(self) -> np.ndarray | None:
        if self._picam2 is not None:
            frame = self._picam2.capture_array()
            if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
                return None
            return frame
        if self._cap is not None:
            ok, frame = self._cap.read()
            return frame if ok else None
        return None

    def start(self) -> None:
        self._init_detector()
        self._init_camera()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="gesture-camera", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        if self._picam2 is not None:
            try:
                self._picam2.stop()
            except Exception:
                pass
        if self._cap is not None:
            self._cap.release()
        if self._detector is not None:
            try:
                self._detector.close()
            except Exception:
                pass

    def _update_hud_hold(self, gesture: str, now: float) -> float:
        if gesture not in ("peace", "fist", "point_up", "thumbs_up"):
            if self._hud_hold_gesture is not None and (now - self._hud_hold_last_seen) > 0.8:
                self._hud_hold_gesture = None
            return 0.0
        if self._hud_hold_gesture == gesture and (now - self._hud_hold_last_seen) <= 0.8:
            self._hud_hold_last_seen = now
        else:
            self._hud_hold_gesture = gesture
            self._hud_hold_start = now
            self._hud_hold_last_seen = now
        hold_s = max(0.1, self.cfg.gesture_hold_seconds)
        return min(1.0, (now - self._hud_hold_start) / hold_s)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            t_start = time.perf_counter()
            frame = self._read_frame()
            if frame is None:
                time.sleep(0.02)
                continue

            if self.cfg.camera_flip:
                frame = cv2.flip(frame, 1)

            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            mp_image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb_frame)

            t_det0 = time.perf_counter()
            result = self._detector.detect(mp_image)
            detect_ms = (time.perf_counter() - t_det0) * 1000.0
            now = time.monotonic()

            h, w, _ = frame.shape
            per_hand_results: list[tuple[str, float]] = []
            per_hand_rolls: list[float] = []
            hand_boxes: list[tuple[int, int, int, int, str, float]] = []

            num_detected = len(result.hand_landmarks) if result.hand_landmarks else 0
            allow_rgb = self._rgb_gate.unlocked and num_detected == 1

            if result.hand_landmarks:
                for idx, hand_landmarks in enumerate(result.hand_landmarks):
                    hand_g, hand_roll = classify_hand(hand_landmarks, rgb_dial_unlocked=allow_rgb)
                    if result.handedness and idx < len(result.handedness) and result.handedness[idx]:
                        hand_c = float(result.handedness[idx][0].score)
                    else:
                        hand_c = 1.0
                    per_hand_results.append((hand_g, hand_c))
                    per_hand_rolls.append(hand_roll)

                    xs = [lm.x for lm in hand_landmarks]
                    ys = [lm.y for lm in hand_landmarks]
                    for s_idx, e_idx in HAND_CONNECTIONS:
                        p1 = (int(hand_landmarks[s_idx].x * w), int(hand_landmarks[s_idx].y * h))
                        p2 = (int(hand_landmarks[e_idx].x * w), int(hand_landmarks[e_idx].y * h))
                        cv2.line(frame, p1, p2, (0, 255, 0), 2)
                    for lm in hand_landmarks:
                        cv2.circle(frame, (int(lm.x * w), int(lm.y * h)), 3, (0, 0, 255), -1)

                    x1 = max(0, int(min(xs) * w) - 8)
                    y1 = max(0, int(min(ys) * h) - 8)
                    x2 = min(w - 1, int(max(xs) * w) + 8)
                    y2 = min(h - 1, int(max(ys) * h) + 8)
                    hand_boxes.append((x1, y1, x2, y2, hand_g, hand_c))

            hands_count = len(per_hand_results)
            raw_gesture, conf = resolve_multi_hand_gesture(per_hand_results)
            gesture, rgb_unlock_progress = self._rgb_gate.update(raw_gesture, hands_count, now)
            self.latest_rgb_unlocked = self._rgb_gate.unlocked

            # Update Hand-Roll RGB Dial state (only active AFTER open_palm held >= 3s!)
            extra_payload: dict[str, Any] | None = None
            if hands_count == 1 and gesture == "rgb_dial":
                raw_roll = per_hand_rolls[0]
                if self._smoothed_roll is None:
                    self._smoothed_roll = raw_roll
                else:
                    self._smoothed_roll = 0.65 * self._smoothed_roll + 0.35 * raw_roll

                hue = roll_deg_to_hue(
                    self._smoothed_roll,
                    min_deg=self.cfg.rgb_roll_min_deg,
                    max_deg=self.cfg.rgb_roll_max_deg,
                )
                rgb = hue_to_rgb(hue)
                self.latest_roll_deg = round(self._smoothed_roll, 1)
                self.latest_rgb_hue = hue
                self.latest_rgb_color = rgb
                extra_payload = {"hue": hue, "angle": self.latest_roll_deg}
                hold_progress = 1.0
            else:
                if not self._rgb_gate.unlocked:
                    self._smoothed_roll = None
                self.latest_roll_deg = round(per_hand_rolls[0], 1) if per_hand_rolls else None
                hold_progress = rgb_unlock_progress if gesture == "open_palm" else self._update_hud_hold(gesture, now)

            self.latest_hold_progress = round(hold_progress, 2)

            # Color-code bounding boxes
            for x1, y1, x2, y2, hand_g, hand_c in hand_boxes:
                if gesture == "rgb_dial" and self.latest_rgb_color is not None:
                    r, g_c, b_c = self.latest_rgb_color
                    color = (b_c, g_c, r)
                    label = f"RGB H:{self.latest_rgb_hue} ({self.latest_roll_deg:+.0f}d)"
                elif gesture == "open_palm":
                    color = (255, 220, 0)
                    rem = max(0.0, self.cfg.rgb_unlock_hold_seconds * (1.0 - rgb_unlock_progress))
                    label = f"unlock RGB ({rem:.1f}s)"
                elif hands_count == 1 and hand_g in ("peace", "fist", "point_up", "thumbs_up"):
                    color = (0, 220, 0) if hand_g != "thumbs_up" else (0, 220, 255)
                    label = f"{hand_g} ({hand_c:.2f})"
                else:
                    color = (0, 140, 255)
                    label = f"{hand_g} ({hand_c:.2f})"

                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                cv2.putText(
                    frame,
                    label,
                    (x1, max(34, y1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.44,
                    color,
                    2,
                    cv2.LINE_AA,
                )

            # Bottom banner: RGB Dial Active / 3s Hold Progress Bar
            if gesture == "rgb_dial" and self.latest_rgb_color is not None:
                r, g_c, b_c = self.latest_rgb_color
                cv2.rectangle(frame, (0, h - 26), (w, h), (20, 20, 20), -1)
                cv2.circle(frame, (15, h - 13), 8, (b_c, g_c, r), -1)
                cv2.circle(frame, (15, h - 13), 8, (255, 255, 255), 1)
                cv2.putText(
                    frame,
                    f"RGB ACTIVE: Hue {self.latest_rgb_hue}d RGB({r},{g_c},{b_c})",
                    (30, h - 8),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.42,
                    (255, 255, 255),
                    1,
                    cv2.LINE_AA,
                )
            elif hold_progress > 0.0:
                cv2.rectangle(frame, (0, h - 26), (w, h), (20, 20, 20), -1)
                bar_w = int(w * hold_progress)
                bar_color = (255, 200, 0) if gesture == "open_palm" else (0, 200, 80)
                cv2.rectangle(frame, (0, h - 6), (bar_w, h), bar_color, -1)
                target_s = self.cfg.rgb_unlock_hold_seconds if gesture == "open_palm" else self.cfg.gesture_hold_seconds
                lbl = "HOLD open_palm -> RGB" if gesture == "open_palm" else f"HOLD {gesture}"
                cv2.putText(
                    frame,
                    f"{lbl}: {hold_progress * target_s:.1f} / {target_s:.1f}s",
                    (6, h - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.44,
                    (255, 255, 255),
                    1,
                    cv2.LINE_AA,
                )

            total_s = max(1e-4, time.perf_counter() - t_start)
            fps = 1.0 / total_s
            self.fps_history.append(fps)
            self.latest_gesture = gesture
            self.latest_conf = round(conf, 3)
            self.latest_hands_count = hands_count
            self.latest_per_hand = [g for g, _ in per_hand_results]
            self.latest_fps = round(fps, 1)
            self.latest_detect_ms = round(detect_ms, 1)

            # HUD overlay
            hud_extra = f" | H:{hands_count}"
            if self.status_provider is not None:
                st = self.status_provider()
                light = st.get("light")
                curtain = st.get("curtain_state", "-")
                hud_extra += f" | L:{light if light is not None else '-'}% | C:{curtain}"
            cv2.rectangle(frame, (0, 0), (w, 22), (20, 20, 20), -1)
            cv2.putText(
                frame,
                f"{w}x{h} {fps:.1f}fps ({detect_ms:.0f}ms){hud_extra}",
                (6, 15),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.38,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

            # Publish valid command gestures (and rgb_dial once unlocked)
            pub_interval = (
                self.cfg.rgb_dial_publish_interval
                if gesture == "rgb_dial"
                else self.cfg.gesture_publish_interval
            )
            if (
                self.on_gesture is not None
                and gesture in VALID_PUBLISH_GESTURES
                and (now - self._last_publish_ts) >= pub_interval
            ):
                self._last_publish_ts = now
                try:
                    self.on_gesture(gesture, round(conf, 2), round(fps, 1), hands_count, extra_payload)
                except Exception as exc:
                    logger.warning("on_gesture callback failed: %s", exc)

            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok:
                with self._frame_lock:
                    self._latest_jpeg = buf.tobytes()
                    self._latest_frame = frame

    def get_jpeg(self) -> bytes | None:
        with self._frame_lock:
            return self._latest_jpeg

    def save_snapshot(self, label: str = "snap") -> str | None:
        with self._frame_lock:
            frame = None if self._latest_frame is None else self._latest_frame.copy()
        if frame is None:
            return None
        os.makedirs(self.cfg.captures_dir, exist_ok=True)
        safe_label = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in label).strip("_") or "snap"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{ts}_{safe_label}_{self.latest_gesture}.jpg"
        path = os.path.join(self.cfg.captures_dir, filename)
        cv2.imwrite(path, frame)
        logger.info("Saved snapshot: %s", path)
        return path

    def fps_stats(self) -> dict[str, float]:
        if not self.fps_history:
            return {"current": 0.0, "avg": 0.0, "min": 0.0, "max": 0.0}
        vals = list(self.fps_history)
        return {
            "current": round(vals[-1], 1),
            "avg": round(sum(vals) / len(vals), 1),
            "min": round(min(vals), 1),
            "max": round(max(vals), 1),
        }
