import cv2
import os
import numpy as np
import sqlite3
import face_utils
import pickle
import shutil

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_DIR = os.path.join(BASE_DIR, "static/dataset")
TRAINER_FILE = os.path.join(BASE_DIR, "instance/embeddings.pkl")

def train_embeddings():
    # Connect to SQLite erp.db to fetch active registered registration numbers and faculty IDs
    try:
        db_path = os.path.join(BASE_DIR, "erp.db")
        
        # Try copying dataset and trainer from sibling folder if they don't exist locally
        sibling_dataset_dir = os.path.join(BASE_DIR, "../FaceAttendanceSystem/dataset")
        if not os.path.exists(DATASET_DIR) and os.path.exists(sibling_dataset_dir):
            print(f"Copying pre-existing dataset from {sibling_dataset_dir}...")
            try:
                shutil.copytree(sibling_dataset_dir, DATASET_DIR)
                print("Dataset copied successfully.")
            except Exception as e:
                print("Failed to copy dataset:", e)
                
        sibling_embeddings_file = os.path.join(BASE_DIR, "../FaceAttendanceSystem/trainer/embeddings.pkl")
        if not os.path.exists(TRAINER_FILE) and os.path.exists(sibling_embeddings_file):
            print(f"Copying pre-existing embeddings from {sibling_embeddings_file}...")
            try:
                os.makedirs(os.path.dirname(TRAINER_FILE), exist_ok=True)
                shutil.copy2(sibling_embeddings_file, TRAINER_FILE)
                print("Embeddings copied successfully.")
            except Exception as e:
                print("Failed to copy embeddings file:", e)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        cursor.execute("SELECT register_number FROM students")
        valid_ids = {row[0] for row in cursor.fetchall()}
        
        cursor.execute("SELECT faculty_id FROM faculty")
        valid_ids.update({row[0] for row in cursor.fetchall()})
        
        conn.close()
        print(f"Database synced. Active student/faculty IDs in DB: {valid_ids}")
    except Exception as e:
        print(f"Warning: Could not connect to database ({e}). Training on all folders.")
        valid_ids = None

    try:
        recognizer = face_utils.get_sface_recognizer()
    except Exception as e:
        return False, f"Failed to load SFace model: {e}"

    database_embeddings = {}
    total_images = 0

    print("Reading dataset...")

    if not os.path.exists(DATASET_DIR):
        os.makedirs(DATASET_DIR, exist_ok=True)

    for folder_name in os.listdir(DATASET_DIR):
        folder_path = os.path.join(DATASET_DIR, folder_name)
        if not os.path.isdir(folder_path):
            continue

        # folder name format is "<register_number>_<name>" or "<faculty_id>_<name>", e.g. "REG2026001_arun"
        try:
            identifier = folder_name.split("_")[0]
            if valid_ids is not None and identifier not in valid_ids:
                print(f"Skipping folder (not registered in database): {folder_name}")
                continue
        except Exception as err:
            print(f"Skipping folder with unexpected name: {folder_name} ({err})")
            continue

        person_embeddings = []
        for image_name in os.listdir(folder_path):
            image_path = os.path.join(folder_path, image_name)
            img = cv2.imread(image_path)
            if img is None:
                continue
            
            # SFace expects 112x112 aligned color images.
            if img.shape[0] == 112 and img.shape[1] == 112:
                emb = recognizer.feature(img)
            else:
                # Fallback for unaligned images
                detector = face_utils.get_yunet_detector(img.shape[1], img.shape[0])
                retval, faces = detector.detect(img)
                if faces is not None and len(faces) > 0:
                    aligned = recognizer.alignCrop(img, faces[0])
                    emb = recognizer.feature(aligned)
                else:
                    continue

            if emb is not None:
                person_embeddings.append(emb)
                total_images += 1

        if person_embeddings:
            database_embeddings[identifier] = person_embeddings
            print(f"  {folder_name}: {len(person_embeddings)} embeddings extracted")

    if total_images == 0:
        return False, "No valid face images found in dataset/. Please register at least one person first."
    
    print(f"\nExtracted {total_images} embeddings from {len(database_embeddings)} people...")
    
    trainer_dir = os.path.dirname(TRAINER_FILE)
    os.makedirs(trainer_dir, exist_ok=True)
    try:
        with open(TRAINER_FILE, "wb") as f:
            pickle.dump(database_embeddings, f)
        print(f"Training complete. Embeddings saved to {TRAINER_FILE}")
        return True, f"Successfully trained {len(database_embeddings)} people."
    except Exception as e:
        return False, f"Failed to save embeddings: {e}"

if __name__ == "__main__":
    success, msg = train_embeddings()
    print(msg)
