from __future__ import annotations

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


def classify_hand(hand_landmarks: list[Any]) -> str:
    """Classify 21 MediaPipe hand landmarks into Smart Bedroom gestures.

    Returns one of: 'open_palm', 'fist', 'point_up', 'peace', or 'unknown'.
    Works for both left and right hands held upright toward the camera.
    """
    lm = hand_landmarks

    # 4 main fingers: tip above PIP joint (smaller y = higher in image)
    is_index_open = lm[HandLandmark.INDEX_FINGER_TIP].y < lm[HandLandmark.INDEX_FINGER_PIP].y
    is_middle_open = lm[HandLandmark.MIDDLE_FINGER_TIP].y < lm[HandLandmark.MIDDLE_FINGER_PIP].y
    is_ring_open = lm[HandLandmark.RING_FINGER_TIP].y < lm[HandLandmark.RING_FINGER_PIP].y
    is_pinky_open = lm[HandLandmark.PINKY_TIP].y < lm[HandLandmark.PINKY_PIP].y

    # Thumb: compare tip vs IP distance from pinky MCP (orientation-agnostic for L/R hand)
    thumb_tip_dist = _dist2d(lm[HandLandmark.THUMB_TIP], lm[HandLandmark.PINKY_MCP])
    thumb_ip_dist = _dist2d(lm[HandLandmark.THUMB_IP], lm[HandLandmark.PINKY_MCP])
    is_thumb_open = (
        thumb_tip_dist > thumb_ip_dist * 1.10
        and lm[HandLandmark.THUMB_TIP].y < lm[HandLandmark.THUMB_MCP].y
    )

    if is_thumb_open and is_index_open and is_middle_open and is_ring_open and is_pinky_open:
        return "open_palm"
    if not is_index_open and not is_middle_open and not is_ring_open and not is_pinky_open:
        return "fist"
    if is_index_open and not is_middle_open and not is_ring_open and not is_pinky_open:
        return "point_up"
    if is_index_open and is_middle_open and not is_ring_open and not is_pinky_open:
        return "peace"
    return "unknown"


TWO_HAND_SCENES: dict[str, str] = {
    "fist": "sleep_mode",          # 2x fist -> close curtain + lamp off
    "open_palm": "morning_mode",   # 2x open_palm -> open curtain + lamp off
    "peace": "dim_lamp",           # 2x peace -> dim lamp 30%
}

VALID_PUBLISH_GESTURES = (
    "open_palm",
    "fist",
    "point_up",
    "peace",
    "sleep_mode",
    "morning_mode",
    "dim_lamp",
)


def resolve_multi_hand_gesture(per_hand: list[tuple[str, float]]) -> tuple[str, float]:
    """Resolve 0, 1, or 2 detected hands into a single command gesture & confidence.

    - 0 hands -> ('none', 0.0)
    - 1 hand  -> single-hand gesture ('open_palm', 'fist', 'point_up', 'peace', or 'unknown')
    - 2 hands -> matched 2-hand scene ('sleep_mode', 'morning_mode', 'dim_lamp'),
                 otherwise 'ambiguous' to prevent accidental commands.
    """
    if not per_hand:
        return "none", 0.0
    if len(per_hand) == 1:
        return per_hand[0]

    (g1, c1), (g2, c2) = per_hand[0], per_hand[1]
    min_conf = min(c1, c2)
    if g1 == g2 and g1 in TWO_HAND_SCENES:
        return TWO_HAND_SCENES[g1], min_conf
    return "ambiguous", min_conf


class GestureCamera:
    """Runs Pi Camera (or USB webcam) + MediaPipe HandLandmarker (auto 0/1/2 hands) in a background thread."""

    def __init__(
        self,
        cfg: PiConfig,
        on_gesture: Callable[[str, float, float, int], None] | None = None,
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
        self._last_publish_ts: float = 0.0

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

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            t_start = time.perf_counter()
            frame = self._read_frame()
            if frame is None:
                time.sleep(0.02)
                continue

            if self.cfg.camera_flip:
                frame = cv2.flip(frame, 1)

            # Picamera2 RGB888 & OpenCV frames are BGR in memory -> convert to RGB for MediaPipe
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            mp_image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb_frame)

            t_det0 = time.perf_counter()
            result = self._detector.detect(mp_image)
            detect_ms = (time.perf_counter() - t_det0) * 1000.0

            h, w, _ = frame.shape
            per_hand_results: list[tuple[str, float]] = []
            hand_boxes: list[tuple[int, int, int, int, str, float]] = []

            if result.hand_landmarks:
                for idx, hand_landmarks in enumerate(result.hand_landmarks):
                    hand_g = classify_hand(hand_landmarks)
                    if result.handedness and idx < len(result.handedness) and result.handedness[idx]:
                        hand_c = float(result.handedness[idx][0].score)
                    else:
                        hand_c = 1.0
                    per_hand_results.append((hand_g, hand_c))

                    # Draw hand skeleton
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
            gesture, conf = resolve_multi_hand_gesture(per_hand_results)

            # Color-code bounding boxes: cyan/gold = 2-hand scene, green = valid 1-hand, orange = unknown/ambiguous
            for x1, y1, x2, y2, hand_g, hand_c in hand_boxes:
                if hands_count >= 2 and gesture in TWO_HAND_SCENES.values():
                    color = (255, 210, 0)
                elif hands_count == 1 and hand_g in ("open_palm", "fist", "point_up", "peace"):
                    color = (0, 220, 0)
                else:
                    color = (0, 140, 255)
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                cv2.putText(
                    frame,
                    f"{hand_g} ({hand_c:.2f})",
                    (x1, max(34, y1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.46,
                    color,
                    2,
                    cv2.LINE_AA,
                )

            if hands_count >= 2:
                banner_color = (255, 210, 0) if gesture in TWO_HAND_SCENES.values() else (0, 140, 255)
                banner_text = f"2-HAND: {gesture} ({conf:.2f})"
                cv2.rectangle(frame, (0, h - 24), (w, h), (20, 20, 20), -1)
                cv2.putText(
                    frame,
                    banner_text,
                    (6, h - 7),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    banner_color,
                    2,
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

            # HUD overlay (resolution, FPS, hands, light, curtain)
            hud_extra = f" | H:{hands_count}"
            if self.status_provider is not None:
                st = self.status_provider()
                light = st.get("light")
                curtain = st.get("curtain_state", "-")
                hud_extra += f" | L:{light if light is not None else '-'} | C:{curtain}"
            cv2.rectangle(frame, (0, 0), (w, 22), (20, 20, 20), -1)
            cv2.putText(
                frame,
                f"{w}x{h} {fps:.1f}fps ({detect_ms:.0f}ms){hud_extra}",
                (6, 15),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.40,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

            # Throttled MQTT publish when a valid 1-hand or 2-hand gesture is detected
            now = time.monotonic()
            if (
                self.on_gesture is not None
                and gesture in VALID_PUBLISH_GESTURES
                and (now - self._last_publish_ts) >= self.cfg.gesture_publish_interval
            ):
                self._last_publish_ts = now
                try:
                    self.on_gesture(gesture, round(conf, 2), round(fps, 1), hands_count)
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
