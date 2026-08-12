import time
import os
import sys
import subprocess
import requests

# Config
# Replace with your PythonAnywhere URL: e.g. "http://AIATTENDANCESYSTEM.pythonanywhere.com"
API_SERVER_URL = "http://AIATTENDANCESYSTEM.pythonanywhere.com"

print("FaceAttendance Remote Camera Listener started...")
print(f"Polling server: {API_SERVER_URL}")

camera_process = None
register_process = None

while True:
    try:
        # 1. Poll Camera State (for attendance scanner)
        r = requests.get(f"{API_SERVER_URL}/api/get_camera_state", timeout=5)
        if r.status_code == 200:
            server_state = r.json().get("state", "OFF")
            is_running_locally = camera_process is not None and camera_process.poll() is None
            
            if server_state == "ON" and not is_running_locally:
                print(">>> Cloud command received: Turn Attendance Camera ON")
                script_path = os.path.join(os.path.dirname(__file__), "recognize_attendance.py")
                camera_process = subprocess.Popen([sys.executable, script_path], cwd=os.path.dirname(__file__))
                print("Local camera scanner process spawned successfully.")
                
            elif server_state == "OFF" and is_running_locally:
                print(">>> Cloud command received: Turn Attendance Camera OFF")
                camera_process.terminate()
                camera_process = None
                print("Local camera scanner process terminated successfully.")
        
        # 2. Poll Registration State (for face capturing)
        r_reg = requests.get(f"{API_SERVER_URL}/api/get_register_trigger", timeout=5)
        if r_reg.status_code == 200:
            reg_data = r_reg.json()
            reg_status = reg_data.get("status", "OFF")
            identifier = reg_data.get("identifier", "")
            name = reg_data.get("name", "")
            
            is_register_running = register_process is not None and register_process.poll() is None
            
            if reg_status == "ON" and not is_register_running and identifier and name:
                print(f">>> Cloud command received: Register Face for {name} ({identifier})")
                script_path = os.path.join(os.path.dirname(__file__), "capture_face.py")
                # Spawn capture_face.py locally passing identifier and name as arguments
                register_process = subprocess.Popen(
                    [sys.executable, script_path, identifier, name],
                    cwd=os.path.dirname(__file__)
                )
                print("Local face capture process spawned successfully.")
            
            elif reg_status == "OFF" and is_register_running:
                print(">>> Cloud command received: Abort Face Registration")
                register_process.terminate()
                register_process = None
                print("Local face capture process terminated.")

    except Exception as e:
        print(f"Error connecting to server: {e}")
        
    time.sleep(2)
