import cv2
import os
import sys
import face_utils
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(BASE_DIR, "static/dataset")

# Config
# Replace with your Cloud URL: e.g., "http://AIATTENDANCESYSTEM.pythonanywhere.com"
API_SERVER_URL = "http://AIATTENDANCESYSTEM.pythonanywhere.com"

print("=========================================")
print("  FaceAttendance Local Face Capture Client ")
print("=========================================")

# Ensure models are downloaded
face_utils.download_models_if_needed()

# Determine details (CLI arguments or user input)
if len(sys.argv) >= 3:
    identifier = sys.argv[1].strip()
    name = sys.argv[2].strip()
    print(f"Received Cloud command -> ID: {identifier}, Name: {name}")
else:
    identifier = input("Enter Student ID / Faculty ID: ").strip()
    name = input("Enter Name: ").strip()

if not identifier or not name:
    print("Error: ID and Name are required.")
    sys.exit()

target_folder = os.path.join(DATASET_DIR, f"{identifier}_{name}")
os.makedirs(target_folder, exist_ok=True)

# Start webcam
print("\nOpening camera...")
cam = cv2.VideoCapture(0, cv2.CAP_DSHOW)
ret, test_frame = cam.read()
if not ret:
    print("Error: Could not read from camera. Make sure webcam is connected.")
    try:
        requests.post(f"{API_SERVER_URL}/api/set_register_status", json={"status": "OFF"}, timeout=2)
    except Exception:
        pass
    cam.release()
    sys.exit()

height, width = test_frame.shape[:2]
detector = face_utils.get_yunet_detector(width, height)

print("\nStarting capture. Look directly at the camera.")
print("The camera will automatically record 100 frames when a face is detected.")
print("Press 'q' at any time to abort.\n")

# Inform server we started capturing
try:
    requests.post(f"{API_SERVER_URL}/api/update_register_progress", json={
        "identifier": identifier,
        "progress": 0
    }, timeout=2)
except Exception:
    pass

count = 0
aborted = False

while count < 100:
    ret, frame = cam.read()
    if not ret:
        break
        
    display_frame = frame.copy()
    
    # Detect face
    retval, faces = detector.detect(frame)
    
    if faces is not None and len(faces) > 0:
        face = faces[0]
        # Save raw frame
        img_name = f"{identifier}_{count}.jpg"
        img_path = os.path.join(target_folder, img_name)
        cv2.imwrite(img_path, frame)
        count += 1
        
        # Send progress to server
        if count % 2 == 0 or count == 100: # Send every 2 frames to avoid network lag
            try:
                requests.post(f"{API_SERVER_URL}/api/update_register_progress", json={
                    "identifier": identifier,
                    "progress": count
                }, timeout=1)
            except Exception:
                pass
        
        # Draw bounding box for feedback
        box = face[:4].astype(int)
        cv2.rectangle(display_frame, (box[0], box[1]), (box[0] + box[2], box[1] + box[3]), (0, 255, 0), 2)
        cv2.putText(display_frame, f"Captured: {count}/100", (20, 40), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
    else:
        cv2.putText(display_frame, "No Face Detected", (20, 40), 
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
                    
    cv2.imshow("Register Face - FaceAttendance", display_frame)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        print("Capture aborted by user.")
        aborted = True
        break

cam.release()
cv2.destroyAllWindows()

if not aborted and count >= 100:
    print(f"\n[SUCCESS] Captured 100 face images in: {target_folder}")
    print("Informing server to run training...")
    try:
        # Inform server we are done and ready to retrain
        requests.post(f"{API_SERVER_URL}/api/set_register_status", json={"status": "TRAINING"}, timeout=2)
    except Exception:
        pass
    
    # Retrain local model embeddings too
    import train_model
    success, msg = train_model.train_embeddings()
    if success:
        TRAINER_FILE = os.path.join(BASE_DIR, "instance/embeddings.pkl")
        try:
            print("Uploading trained embeddings to cloud server...")
            with open(TRAINER_FILE, "rb") as f:
                r = requests.post(
                    f"{API_SERVER_URL}/api/upload_embeddings",
                    files={"file": f},
                    timeout=20
                )
            if r.status_code == 200:
                print("Embeddings uploaded successfully to cloud!")
            else:
                print("Failed to upload embeddings to cloud:", r.text)
        except Exception as e:
            print("Error uploading embeddings to cloud:", e)
            
    try:
        # Inform server completed
        requests.post(f"{API_SERVER_URL}/api/set_register_status", json={"status": "COMPLETED"}, timeout=2)
    except Exception:
        pass
else:
    print(f"\nCaptured only {count} images. Please try again.")
    try:
        requests.post(f"{API_SERVER_URL}/api/set_register_status", json={"status": "OFF"}, timeout=2)
    except Exception:
        pass
