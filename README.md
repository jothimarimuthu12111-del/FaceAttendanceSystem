# FaceAttendance - AI Face Attendance & ERP System

FaceAttendance is a modern, secure, and production-ready Academic & Industrial ERP integrated with a **Cloud-Edge Hybrid AI Face Recognition Attendance System**. 

The system leverages deep learning models running locally on edge camera stations (for low latency and privacy) while synchronizing records, timetables, and analytics to a central web server in real-time via REST APIs.

---

## 🚀 Key Features

1. **AI Face Scanner (Gate Station):** Real-time face detection (YuNet) and recognition (SFace) running at 30+ FPS on standard CPU hardware.
2. **Biological Liveness Detection:** Anti-spoofing algorithm utilizing MediaPipe Face Mesh and **Eye Aspect Ratio (EAR)** to detect human blinks, preventing photos/video bypasses.
3. **Remote IoT Camera Trigger:** Launch and close the webcam scanner on the local gate laptop remotely from any browser/mobile device.
4. **Remote Face Capturing & Cloud Sync:** Register new students/faculty remotely. The local gate laptop captures the dataset, generates SFace embeddings, and uploads the trained `embeddings.pkl` to the cloud automatically.
5. **Interactive Timetable Scheduler:** Dynamic 5x7 slot scheduler grid with interactive cell dropdowns and bulk Excel (`.xlsx`) sheet importer.
6. **Gemini AI Chatbot:** Floating AI assistant widget globally embedded. It reads live student/faculty directories and today's logs to answer natural language questions.
7. **Email Absence Alert System:** Auto-detects absent faculty and sends automatic email alerts to HODs.

---

## 🛠️ Tech Stack

* **Backend Framework:** Python & Flask
* **AI & Computer Vision:** OpenCV (DNN ONNX runtime), YuNet (Detection), SFace (Recognition), MediaPipe Face Mesh
* **Database:** SQLite3
* **LLM Integration:** Google Generative AI (Gemini Flash)
* **Frontend:** Responsive HTML5, Vanilla CSS (Glassmorphic design), JavaScript (AJAX, chart visualization, Markdown parser)

---

## 📦 Installation & Setup

### Prerequisites
* Python 3.10 or 3.13 installed.
* A web camera connected to the local machine.

### Step 1: Install Dependencies
Clone/unzip the project folder, open a terminal in the root directory, and run:
```bash
pip install -r requirements.txt
```

### Step 2: Configure Environment Variables
Create a file named `.env` in the root directory and add your Google Gemini API Key:
```env
GEMINI_API_KEY="your_actual_gemini_api_key_here"
```

### Step 3: Run the Web Dashboard
```bash
python app.py
```
Open `http://127.0.0.1:5000` in your web browser. 
* **Admin Login Credentials:**
  * **Username:** `admin`
  * **Password:** `admin123`

---

## 📡 Cloud-Edge Hybrid Setup (Production Mode)

To run the ERP server in the cloud (e.g. PythonAnywhere) and the webcam scanner on a local gate laptop:

1. **Deploy Web Server:** Upload the code bundle to your PaaS cloud and start the WSGI server.
2. **Configure Client Server Link:**
   - In `recognize_attendance.py` (Line 27) and `remote_camera_listener.py` (Line 8) on the gate laptop, update the server URL to point to your cloud domain:
     ```python
     API_SERVER_URL = "http://yourdomain.pythonanywhere.com"
     ```
3. **Start the Local Listener:** On the gate laptop terminal, run:
   ```bash
   python remote_camera_listener.py
   ```
4. **Remote Operations:** Click **Launch Camera Scanner** or **Save & Capture Face** on the cloud website to control the gate laptop camera remotely!
