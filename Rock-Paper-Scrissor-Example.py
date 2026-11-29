from flask import Flask, render_template, Response
import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision
from enum import IntEnum
import random
from time import perf_counter
# --- Camera setup (adjust if your original used different init) ---
from picamera2 import Picamera2
picam2 = Picamera2()
picam2.configure(picam2.create_preview_configuration(main={"format": 'RGB888', "size": (640, 480)}))
picam2.start()

app = Flask(__name__)

# Shared state
character = ""
finger_y_coordinates = {}
time_detect_ms = 0.0  # เพิ่มตัวแปรสำหรับเก็บเวลา (4a)
time_total_ms = 0.0   # เพิ่มตัวแปรสำหรับเก็บเวลา (4b)

# --- Replaces mp.solutions.hands.HandLandmark ---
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

# --- Replaces mp.solutions.hands.HAND_CONNECTIONS ---
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
    (5, 9), (9, 13), (13, 17)
]

finger_landmarks = [
    ("Thumb_finger", HandLandmark.THUMB_MCP, HandLandmark.THUMB_TIP),
    ("Index_finger", HandLandmark.INDEX_FINGER_PIP, HandLandmark.INDEX_FINGER_TIP),
    ("Middle_finger", HandLandmark.MIDDLE_FINGER_PIP, HandLandmark.MIDDLE_FINGER_TIP),
    ("Ring_finger", HandLandmark.RING_FINGER_PIP, HandLandmark.RING_FINGER_TIP),
    ("Pinky_finger", HandLandmark.PINKY_PIP, HandLandmark.PINKY_TIP),
]

# --- Hand landmarker setup (replaces mp_hands.Hands(...)) ---
base_options = mp_python.BaseOptions(model_asset_path='hand_landmarker.task')
hand_options = mp_vision.HandLandmarkerOptions(
    base_options=base_options,
    num_hands=2,
    min_hand_detection_confidence=0.3,
    min_tracking_confidence=0.5,
    running_mode=mp_vision.RunningMode.IMAGE
)
detector = mp_vision.HandLandmarker.create_from_options(hand_options)


# Hand classifier
def classifier(Thumb_finger_tip_y, Thumb_finger_pip_y,Index_finger_tip_y, Index_finger_pip_y, Middle_finger_tip_y, Middle_finger_pip_y,
               Ring_finger_tip_y, Ring_finger_pip_y, Pinky_finger_tip_y, Pinky_finger_pip_y):
    # TODO #1: Implement the `classifier` function to determine the gesture
    # between "ROCK", "SCISSORS", or "PAPER"
    is_thumb_open = Thumb_finger_tip_y < Thumb_finger_pip_y
    is_index_open = Index_finger_tip_y < Index_finger_pip_y
    is_middle_open = Middle_finger_tip_y < Middle_finger_pip_y
    is_ring_open = Ring_finger_tip_y < Ring_finger_pip_y
    is_pinky_open = Pinky_finger_tip_y < Pinky_finger_pip_y

    if is_thumb_open and is_index_open and is_middle_open and is_ring_open and is_pinky_open:
        return "PAPER"
    elif is_index_open and is_middle_open and not is_ring_open and not is_pinky_open:
        return "SCISSORS"
    elif not is_index_open and not is_middle_open and not is_ring_open and not is_pinky_open:
        return "ROCK"
    elif is_thumb_open and is_index_open and not is_middle_open and not is_ring_open and is_pinky_open:
        return "LOVE"
    else:
        return "UNKNOWN" 



# Frame generator
def generate_frames():
    global character, time_detect_ms, time_total_ms
    while True:
        frame = picam2.capture_array()
        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
            print("Ignoring empty camera frame.")
            continue
        frame = cv2.flip(frame, 1)

        # Process with MediaPipe Tasks API
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)

        t_start = perf_counter()
        
        result = detector.detect(mp_image)
        
        t_detect = perf_counter()
        time_detect_ms = (t_detect - t_start) * 1000
        frame_height, frame_width, _ = frame.shape

        if result.hand_landmarks:
            for hand_landmarks in result.hand_landmarks:
                x_, y_ = [], []
                for lm in hand_landmarks:
                    x_.append(lm.x)
                    y_.append(lm.y)

                # Save finger y coordinates
                for finger_name, pip_landmark, tip_landmark in finger_landmarks:
                    finger_y_coordinates[f"{finger_name}_pip_y"] = hand_landmarks[pip_landmark].y * frame_height
                    finger_y_coordinates[f"{finger_name}_tip_y"] = hand_landmarks[tip_landmark].y * frame_height

                # Unpack variables safely
                Thumb_finger_tip_y = finger_y_coordinates["Thumb_finger_tip_y"]
                Thumb_finger_pip_y = finger_y_coordinates["Thumb_finger_pip_y"]
                Index_finger_tip_y = finger_y_coordinates["Index_finger_tip_y"]
                Index_finger_pip_y = finger_y_coordinates["Index_finger_pip_y"]
                Middle_finger_tip_y = finger_y_coordinates["Middle_finger_tip_y"]
                Middle_finger_pip_y = finger_y_coordinates["Middle_finger_pip_y"]
                Ring_finger_tip_y = finger_y_coordinates["Ring_finger_tip_y"]
                Ring_finger_pip_y = finger_y_coordinates["Ring_finger_pip_y"]
                Pinky_finger_tip_y = finger_y_coordinates["Pinky_finger_tip_y"]
                Pinky_finger_pip_y = finger_y_coordinates["Pinky_finger_pip_y"]

                # Classify gesture
                character = classifier(Thumb_finger_tip_y, Thumb_finger_pip_y,
                                        Index_finger_tip_y, Index_finger_pip_y,
                                        Middle_finger_tip_y, Middle_finger_pip_y,
                                        Ring_finger_tip_y, Ring_finger_pip_y,
                                        Pinky_finger_tip_y, Pinky_finger_pip_y)
                
                # Draw hand landmarks manually (replaces mp_drawing.draw_landmarks)
                for start_idx, end_idx in HAND_CONNECTIONS:
                    x1c = int(hand_landmarks[start_idx].x * frame_width)
                    y1c = int(hand_landmarks[start_idx].y * frame_height)
                    x2c = int(hand_landmarks[end_idx].x * frame_width)
                    y2c = int(hand_landmarks[end_idx].y * frame_height)
                    cv2.line(frame, (x1c, y1c), (x2c, y2c), (0, 255, 0), 2)
                for lm in hand_landmarks:
                    cx, cy = int(lm.x * frame_width), int(lm.y * frame_height)
                    cv2.circle(frame, (cx, cy), 4, (0, 0, 255), -1)
                    
                # Draw bounding box & text
                x1 = int(min(x_) * frame_width) - 10
                y1 = int(min(y_) * frame_height) - 10
                x2 = int(max(x_) * frame_width) + 10
                y2 = int(max(y_) * frame_height) + 10
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 0), 4)
                cv2.putText(frame, character, (x1, y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (0, 0, 0), 3, cv2.LINE_AA)
        t_total = perf_counter()
        time_total_ms = (t_total - t_start) * 1000
        # Encode to JPEG
        ret, buffer = cv2.imencode('.jpg', frame)
        if not ret:
            continue
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/video_feed')
def video_feed():
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')


@app.route('/battle', methods=['POST'])
def battle():
    global time_detect_ms, time_total_ms # ดึงค่าเวลาล่าสุดมาใช้
    # TODO #2: Implement the game logic where the computer randomly selects
    # ROCK, PAPER, or SCISSORS, compare it with the player's choice,
    # determine the winner (You Win / You Lose / Tie), and send the result
    # to the game.html template for display.
    options = ["ROCK", "PAPER", "SCISSORS"]
    computer_choice = random.choice(options)
    player_choice = character
    if player_choice == computer_choice:
        result = "Tie"
    elif (player_choice == "ROCK" and computer_choice == "SCISSORS") or \
         (player_choice == "PAPER" and computer_choice == "ROCK") or \
         (player_choice == "SCISSORS" and computer_choice == "PAPER"):
        result = "You Win"
    else:
        result = "You Lose"

    return render_template('game.html', 
                           computer_choice=computer_choice, 
                           player_choice=player_choice, 
                           result=result,
                           time_detect=round(time_detect_ms, 2),
                           time_total=round(time_total_ms, 2))


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
