import cv2
import os
import datetime
import sqlite3
import face_utils
import pickle
import numpy as np
import collections
import requests
import shutil

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TRAINER_FILE = os.path.join(BASE_DIR, "instance/embeddings.pkl")
CONFIDENCE_THRESHOLD = 0.50
UNKNOWN_DIR = os.path.join(BASE_DIR, "static/unknown_faces")
SPOOF_DIR = os.path.join(BASE_DIR, "static/spoof_attempts")
WINDOW_SIZE = 10
MATCH_RATIO_NEEDED = 0.5
DEBUG_PRINT = True
MARK_COOLDOWN = 15  # Cooldown between updates for the same person

os.makedirs(UNKNOWN_DIR, exist_ok=True)
os.makedirs(SPOOF_DIR, exist_ok=True)

# Mode Config
API_SERVER_URL = "http://AIATTENDANCESYSTEM.pythonanywhere.com"  
RUN_MODE = "remote"  # Set to "local" for local database, or "remote" for cloud API

conn = None
cursor = None
if RUN_MODE == "local":
    db_path = os.path.join(BASE_DIR, "erp.db")
    conn = sqlite3.connect(db_path, timeout=30.0)
    cursor = conn.cursor()

# Copy trainer embeddings from sibling if not present locally
sibling_embeddings_file = os.path.join(BASE_DIR, "../FaceAttendanceSystem/trainer/embeddings.pkl")
if not os.path.exists(TRAINER_FILE) and os.path.exists(sibling_embeddings_file):
    print(f"Copying pre-existing embeddings from {sibling_embeddings_file}...")
    try:
        os.makedirs(os.path.dirname(TRAINER_FILE), exist_ok=True)
        shutil.copy2(sibling_embeddings_file, TRAINER_FILE)
        print("Embeddings copied successfully.")
    except Exception as e:
        print("Failed to copy embeddings file:", e)

# Load trained embeddings
if not os.path.exists(TRAINER_FILE) and RUN_MODE == "local":
    print("No trained embeddings found. Please run train_model.py first.")
    exit()

database_embeddings = {}
last_file_mtime = 0
if os.path.exists(TRAINER_FILE):
    last_file_mtime = os.path.getmtime(TRAINER_FILE)
    with open(TRAINER_FILE, "rb") as f:
        database_embeddings = pickle.load(f)
    print(f"Loaded {len(database_embeddings)} registered people from embeddings.pkl")

# Start camera to get dimensions for YuNet
cam = cv2.VideoCapture(0, cv2.CAP_DSHOW)
ret, test_frame = cam.read()
if not ret:
    print("Could not read from camera.")
    cam.release()
    exit()

height, width = test_frame.shape[:2]
detector = face_utils.get_yunet_detector(width, height)
recognizer = face_utils.get_sface_recognizer()

# Load student and faculty details from database or API
people = {}
def reload_people_cache():
    global people
    people.clear()
    if RUN_MODE == "local":
        cursor.execute("SELECT register_number, name, department FROM students")
        for row in cursor.fetchall():
            people[row[0]] = (row[1], "Student", row[2])
        cursor.execute("SELECT faculty_id, name, department FROM faculty")
        for row in cursor.fetchall():
            people[row[0]] = (row[1], "Faculty", row[2])
    else:
        try:
            r = requests.get(f"{API_SERVER_URL}/api/get_people")
            if r.status_code == 200:
                people = r.json()
                print(f"Loaded {len(people)} people dynamically from cloud API.")
            else:
                print("Failed to load people from API:", r.text)
        except Exception as e:
            print("Error loading people from cloud API:", e)

reload_people_cache()

# Track who was marked recently to avoid duplicates
last_marked = {}
prediction_history = {}
last_stable_result = {}
last_reload_time = 0

def check_and_reload_embeddings():
    global database_embeddings, last_file_mtime, last_reload_time
    now_ts = datetime.datetime.now().timestamp()
    if now_ts - last_reload_time > 5.0:
        last_reload_time = now_ts
        if RUN_MODE == "local":
            if os.path.exists(TRAINER_FILE):
                try:
                    mtime = os.path.getmtime(TRAINER_FILE)
                    if mtime != last_file_mtime:
                        with open(TRAINER_FILE, "rb") as f_in:
                            database_embeddings = pickle.load(f_in)
                        last_file_mtime = mtime
                        print(f"Reloaded {len(database_embeddings)} people from embeddings.pkl")
                        reload_people_cache()
                except Exception as e:
                    print("Error reloading embeddings:", e)
        else:
            try:
                r = requests.get(f"{API_SERVER_URL}/api/download_embeddings")
                if r.status_code == 200:
                    temp_trainer = os.path.join(BASE_DIR, "instance/embeddings_temp.pkl")
                    with open(temp_trainer, "wb") as f_out:
                        f_out.write(r.content)
                    with open(temp_trainer, "rb") as f_in:
                        temp_embeddings = pickle.load(f_in)
                    os.makedirs(os.path.dirname(TRAINER_FILE), exist_ok=True)
                    shutil.move(temp_trainer, TRAINER_FILE)
                    database_embeddings = temp_embeddings
                    print("Successfully synchronized latest embeddings from cloud server.")
                    reload_people_cache()
                else:
                    print("Embeddings download returned status:", r.status_code)
            except Exception as e:
                print("Error syncing embeddings from cloud server:", e)

def get_position_bucket(x, y):
    return (x // 120, y // 120)

def calculate_overlap_ratio(box1, box2):
    x1 = max(box1[0], box2[0])
    y1 = max(box1[1], box2[1])
    x2 = min(box1[0] + box1[2], box2[0] + box2[2])
    y2 = min(box1[1] + box1[3], box2[1] + box2[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    intersection_area = (x2 - x1) * (y2 - y1)
    box1_area = box1[2] * box1[3]
    return intersection_area / box1_area if box1_area > 0 else 0.0

def get_stable_prediction(bucket, raw_result):
    if bucket not in prediction_history:
        prediction_history[bucket] = collections.deque(maxlen=WINDOW_SIZE)
    history = prediction_history[bucket]
    history.append(raw_result)
    if len(history) < 3:
        return "verifying"
    counts = collections.Counter(history)
    most_common_result, count = counts.most_common(1)[0]
    ratio = count / len(history)
    previous = last_stable_result.get(bucket)
    if previous is not None and previous != "unknown" and most_common_result == "unknown" and ratio < 0.85:
        return previous
    if ratio >= MATCH_RATIO_NEEDED:
        last_stable_result[bucket] = most_common_result
        return most_common_result
    return previous if previous is not None else "verifying"

def is_time_in_range(time_range_str, check_time):
    try:
        start_str, end_str = time_range_str.split(" - ")
        start_dt = datetime.datetime.strptime(start_str.strip(), "%I:%M %p").time()
        end_dt = datetime.datetime.strptime(end_str.strip(), "%I:%M %p").time()
        return start_dt <= check_time <= end_dt
    except Exception:
        return False

def mark_attendance(identifier):
    now = datetime.datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    day_of_week = now.strftime("%A")
    current_time = now.time()

    if identifier not in people:
        return

    name, p_type, department = people[identifier]

    if RUN_MODE == "local":
        if p_type == "Student":
            # Find active timetable slot for this student's department
            cursor.execute(
                "SELECT id, subject, faculty, time FROM timetable WHERE day=? AND department=?",
                (day_of_week, department)
            )
            timetable_slots = cursor.fetchall()
            active_subject = "General Entry"
            for slot in timetable_slots:
                if is_time_in_range(slot[3], current_time):
                    active_subject = slot[1]
                    break

            # Check if already marked for this subject today
            cursor.execute(
                "SELECT id FROM attendance WHERE register_number=? AND date=? AND subject=?",
                (identifier, today_str, active_subject)
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    "INSERT INTO attendance (name, register_number, date, subject, department, status, marked_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (name, identifier, today_str, active_subject, department, "Present", "Face Recognition AI")
                )
                conn.commit()
                print(f"[Student Check-in] {name} marked Present for {active_subject}.")
        else:
            # Faculty Check-in
            cursor.execute(
                "SELECT id, subject, time, department FROM timetable WHERE day=? AND faculty=?",
                (day_of_week, name)
            )
            timetable_slots = cursor.fetchall()
            active_slot_id = None
            slot_time_str = ""
            for slot in timetable_slots:
                if is_time_in_range(slot[2], current_time):
                    active_slot_id = slot[0]
                    slot_time_str = slot[2]
                    break

            if active_slot_id is not None:
                cursor.execute(
                    "SELECT id FROM faculty_attendance WHERE faculty_id=? AND class_date=? AND timetable_id=?",
                    (identifier, today_str, active_slot_id)
                )
                if cursor.fetchone() is None:
                    # Lateness calculation
                    status = "Present"
                    try:
                        start_str = slot_time_str.split(" - ")[0].strip()
                        start_time = datetime.datetime.strptime(start_str, "%I:%M %p").time()
                        start_dt = datetime.datetime.combine(now.date(), start_time)
                        if now > start_dt + datetime.timedelta(minutes=10):
                            status = "Late"
                    except Exception as err:
                        print("Error parsing time for lateness:", err)

                    cursor.execute(
                        "INSERT INTO faculty_attendance (faculty_id, class_date, timetable_id, check_in_time, status, alert_sent) VALUES (?, ?, ?, ?, ?, 0)",
                        (identifier, today_str, active_slot_id, now.strftime("%I:%M %p"), status)
                    )
                    conn.commit()
                    print(f"[Faculty Check-in] Prof. {name} marked {status} for slot ID {active_slot_id}.")
    else:
        # Remote mode: Post face detection to cloud server
        try:
            r = requests.post(
                f"{API_SERVER_URL}/api/log_face_detection",
                json={"identifier": identifier}
            )
            if r.status_code == 200:
                res = r.json()
                print(f"[Remote Check-in] {name} logged successfully: {res.get('subject', res.get('slot_id', 'Success'))}")
            else:
                print(f"[Remote Check-in FAILED] {name}: {r.text}")
        except Exception as e:
            print("Error posting attendance detection to cloud:", e)

def log_unknown(face_img):
    now = datetime.datetime.now()
    db_path = f"static/unknown_faces/unknown_{now.strftime('%Y%m%d_%H%M%S')}.jpg"
    filename = os.path.join(BASE_DIR, db_path)
    cv2.imwrite(filename, face_img)
    
    if RUN_MODE == "local":
        cursor.execute(
            "INSERT INTO unknown_alerts (detected_time, image_path) VALUES (?, ?)",
            (now.strftime("%Y-%m-%d %H:%M:%S"), db_path)
        )
        conn.commit()
        print(f"Unknown face logged locally: {filename}")
    else:
        try:
            with open(filename, 'rb') as f:
                r = requests.post(f"{API_SERVER_URL}/api/log_unknown", files={'image': f})
            if r.status_code == 200:
                print(f"[Remote Unknown Alert] Logged successfully to cloud server.")
            else:
                print("Failed to post unknown alert to cloud:", r.text)
        except Exception as e:
            print("Error posting unknown alert to cloud:", e)

def log_spoof(face_img):
    now = datetime.datetime.now()
    db_path = f"static/spoof_attempts/spoof_{now.strftime('%Y%m%d_%H%M%S')}.jpg"
    filename = os.path.join(BASE_DIR, db_path)
    cv2.imwrite(filename, face_img)
    
    if RUN_MODE == "local":
        try:
            cursor.execute(
                "INSERT INTO spoof_alerts (detected_time, image_path) VALUES (?, ?)",
                (now.strftime("%Y-%m-%d %H:%M:%S"), db_path)
            )
            conn.commit()
            print(f"[Anti-Spoof] Spoof attempt logged locally: {db_path}")
        except Exception as e:
            print(f"Error logging spoof locally: {e}")
    else:
        try:
            with open(filename, 'rb') as f:
                r = requests.post(f"{API_SERVER_URL}/api/log_spoof", files={'image': f})
            if r.status_code == 200:
                print(f"[Remote Spoof Alert] Logged successfully to cloud server.")
            else:
                print("Failed to post spoof alert to cloud:", r.text)
        except Exception as e:
            print("Error posting spoof alert to cloud:", e)

liveness_history = {}

def check_liveness_state(bucket, landmarks, face_crop, raw_result):
    if bucket not in liveness_history:
        liveness_history[bucket] = {
            "blink_detected": False,
            "movement_detected": False,
            "liveness_passed": False,
            "ear_history": collections.deque(maxlen=30),
            "landmarks_history": collections.deque(maxlen=15),
            "consecutive_frames": 0,
            "is_blink_state": False,
            "spoof_alert_logged": False
        }
        
    state = liveness_history[bucket]
    if state["liveness_passed"]:
        return "passed"
        
    # Eye Gaze Check
    is_looking_at_camera = True
    if len(landmarks) >= 478:
        denom_l = landmarks[133][0] - landmarks[33][0]
        denom_r = landmarks[263][0] - landmarks[362][0]
        if abs(denom_l) > 1e-5 and abs(denom_r) > 1e-5:
            gaze_left = (landmarks[468][0] - landmarks[33][0]) / denom_l
            gaze_right = (landmarks[473][0] - landmarks[362][0]) / denom_r
            if not (0.25 <= gaze_left <= 0.75 and 0.25 <= gaze_right <= 0.75):
                is_looking_at_camera = False

    if not is_looking_at_camera:
        return "look_at_camera"

    state["consecutive_frames"] += 1
    ear = face_utils.calculate_ear(landmarks)
    state["ear_history"].append(ear)
    state["landmarks_history"].append(landmarks)
    
    # Blink logic
    if ear < 0.22:
        state["is_blink_state"] = True
    elif ear >= 0.22 and state["is_blink_state"]:
        state["blink_detected"] = True
        state["is_blink_state"] = False
        print(f"[Liveness] Blink detected for bucket {bucket}!")
        
    # Micro-movement logic
    if len(state["landmarks_history"]) >= 8:
        coords = np.array(list(state["landmarks_history"]))
        normalized = coords - coords[:, [4], :]
        std_normalized = np.std(normalized, axis=0)
        mean_std = np.mean(std_normalized)
        if mean_std > 0.0002:
            state["movement_detected"] = True
            
    # Liveness passed conditions
    if state["blink_detected"] or (state["movement_detected"] and state["consecutive_frames"] > 10) or state["consecutive_frames"] > 20:
        state["liveness_passed"] = True
        print(f"[Liveness] Liveness PASSED for bucket {bucket}!")
        return "passed"
        
    # Flag spoof
    if state["consecutive_frames"] > 80:
        if not state["spoof_alert_logged"] and raw_result != "unknown":
            log_spoof(face_crop)
            state["spoof_alert_logged"] = True
        return "spoof"
        
    return "verifying"

print("Starting live recognition. Press 'q' to stop.")

frame_count = 0
detected_screens = []

while True:
    ret, frame = cam.read()
    if not ret:
        print("Could not read from camera.")
        break

    frame_count += 1
    if frame_count % 3 == 0 or frame_count == 1:
        detected_screens = face_utils.detect_screens(frame)

    check_and_reload_embeddings()
    detector.setInputSize((frame.shape[1], frame.shape[0]))
    retval, faces = detector.detect(frame)

    active_buckets_this_frame = set()
    face_processed = False

    if faces is not None and len(faces) > 0:
        for face in faces:
            x, y, w, h = map(int, face[0:4])
            if w < 60 or h < 60:
                continue
                
            face_processed = True
            x, y = max(0, x), max(0, y)
            w, h = min(frame.shape[1] - x, w), min(frame.shape[0] - y, h)
            face_crop = frame[y:y + h, x:x + w]
            
            aligned = recognizer.alignCrop(frame, face)
            emb = recognizer.feature(aligned)

            best_similarity = -1.0
            best_person_id = -1

            for person_id, stored_embs in database_embeddings.items():
                for stored_emb in stored_embs:
                    similarity = recognizer.match(emb, stored_emb, cv2.FaceRecognizerSF_FR_COSINE)
                    if similarity > best_similarity:
                        best_similarity = similarity
                        best_person_id = person_id

            # Dynamic cache update
            if best_person_id != -1 and best_person_id not in people:
                reload_people_cache()

            if DEBUG_PRINT:
                known_name = people[best_person_id][0] if best_person_id in people else "not-in-db"
                print(f"predicted_id={best_person_id} ({known_name})  similarity={best_similarity:.3f}")

            raw_result = best_person_id if (best_similarity >= CONFIDENCE_THRESHOLD and best_person_id in people) else "unknown"
            bucket = get_position_bucket(x, y)
            active_buckets_this_frame.add(bucket)

            # Liveness checks
            face_overlaps_screen = False
            for s_box in detected_screens:
                if calculate_overlap_ratio((x, y, w, h), s_box[:4]) > 0.35:
                    face_overlaps_screen = True
                    break

            if face_overlaps_screen:
                liveness_status = "spoof_phone"
            elif raw_result == "unknown":
                liveness_status = "unknown_visitor"
            else:
                landmarks = face_utils.get_face_mesh_landmarks(face_crop)
                liveness_status = "verifying"
                if landmarks is not None:
                    liveness_status = check_liveness_state(bucket, landmarks, face_crop, raw_result)
                else:
                    if bucket in liveness_history:
                        liveness_history[bucket]["consecutive_frames"] += 1
                        if liveness_history[bucket]["consecutive_frames"] > 80:
                            liveness_status = "spoof"

            if liveness_status == "passed":
                liveness_result = raw_result
                if bucket in prediction_history and "verifying" in prediction_history[bucket]:
                    prediction_history[bucket].clear()
            elif liveness_status == "spoof":
                liveness_result = "spoof"
            elif liveness_status == "spoof_phone":
                liveness_result = "spoof_phone"
                if bucket in liveness_history:
                    if not liveness_history[bucket].get("spoof_alert_logged", False) and raw_result != "unknown":
                        log_spoof(face_crop)
                        liveness_history[bucket]["spoof_alert_logged"] = True
            elif liveness_status == "unknown_visitor":
                liveness_result = "unknown"
            elif liveness_status == "look_at_camera":
                liveness_result = "look_at_camera"
            else:
                liveness_result = "verifying"

            stable_result = get_stable_prediction(bucket, liveness_result)
            now_ts = datetime.datetime.now().timestamp()

            if stable_result == "verifying":
                label = "Verifying liveness..."
                color = (0, 200, 255)
            elif stable_result == "look_at_camera":
                label = "Please look at the camera!"
                color = (0, 165, 255)
            elif stable_result == "spoof":
                label = "Spoof suspected"
                color = (0, 0, 255)
            elif stable_result == "spoof_phone":
                label = "Spoof: Phone/Proximity"
                color = (0, 0, 255)
            elif stable_result != "unknown":
                name, person_type, department = people[stable_result]
                label = f"{name} ({person_type})"
                color = (0, 255, 0)
                if now_ts - last_marked.get(stable_result, 0) > MARK_COOLDOWN:
                    mark_attendance(stable_result)
                    last_marked[stable_result] = now_ts
            else:
                label = "Unknown"
                color = (0, 0, 255)
                if now_ts - last_marked.get("unknown", 0) > MARK_COOLDOWN:
                    log_unknown(face_crop)
                    last_marked["unknown"] = now_ts

            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            cv2.putText(frame, label, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)

    if not face_processed:
        msg = " Please show your face properly!"
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.7
        color = (255, 255, 255)
        thickness = 2
        text_size = cv2.getTextSize(msg, font, font_scale, thickness)[0]
        text_x = (frame.shape[1] - text_size[0]) // 2
        text_y = 45
        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (frame.shape[1], 70), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.6, frame, 0.4, 0, frame)
        cv2.putText(frame, msg, (text_x, text_y), font, font_scale, color, thickness)

    # Clean up stale liveness trackers
    stale_buckets = []
    for b in list(liveness_history.keys()):
        if b not in active_buckets_this_frame:
            if "missing_frames" not in liveness_history[b]:
                liveness_history[b]["missing_frames"] = 0
            liveness_history[b]["missing_frames"] += 1
            if liveness_history[b]["missing_frames"] > 30:
                stale_buckets.append(b)
        else:
            liveness_history[b]["missing_frames"] = 0
            
    for b in stale_buckets:
        liveness_history.pop(b, None)
        prediction_history.pop(b, None)
        last_stable_result.pop(b, None)

    cv2.imshow('Live Attendance', frame)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cam.release()
cv2.destroyAllWindows()
if conn is not None:
    conn.close()
