# Project Report: AI Face Recognition Attendance & EduPulse ERP Integration

This report provides a comprehensive overview of the design, tools, algorithms, development challenges, and architectural decisions made during the integration of the **AI Face Attendance System** and the **EduPulse ERP** system.

---

## 1. Project Overview & Features Implemented

The objective of this project is to build an automated, secure, and modern **Academic & Industrial ERP** that handles student/staff directories, attendance tracking, and timetable schedules. 

The core feature is an **AI-driven Face Recognition Attendance System** that connects directly to a unified database.

### Key Modules Implemented:
1. **Unified Database Schema:** Combines student information, attendance logs, timetables, visitor unknown alerts, liveness spoof logs, and faculty check-in logs into a single SQLite database (`erp.db`).
2. **AI Camera Scanner:** Captures video streams in real-time, detects faces, checks for biological liveness, and matches them to student/faculty embeddings to mark attendance automatically.
3. **Advanced Timetable Scheduler:**
   - **Bulk Excel Import:** Upload `.xlsx` spreadsheets to populate/update timetable slots instantly.
   - **5x7 Web Grid Editor:** Interactive dropdown editor for Admin/HOD roles to change schedules on-the-fly; read-only view for students and teachers.
4. **Smart Alerts & Workload Tracking:**
   - **SMTP Notification Worker:** A background thread running every 2 minutes that alerts teachers and HODs via email if a teacher fails to check-in for their class within 10 minutes.
   - **Workload Analytics:** Tracks weekly hours, subjects, and sections handled by each staff member.
5. **Instant Search Engine:** Fast client-side JavaScript filtering in directories and logs.
6. **Smart Gemini AI Chatbot:** Features a floating chat bubble widget globally embedded. It injects live student, faculty, and timetable directory contexts into the Google Gemini model, allowing users to ask natural language questions about schedules, teacher subjects, and student departments.
7. **Hybrid Deployment & Remote API:** Exposes REST API endpoints (`/api/log_face_detection`, `/api/log_unknown`, `/api/log_spoof`, `/api/get_people`, `/api/download_embeddings`) to run the camera locally on a laptop/device while hosting the main ERP web application in the cloud (e.g. PythonAnywhere) 24/7.
8. **Remote Camera Trigger Agent:** A local polling agent (`remote_camera_listener.py`) that monitors the cloud server and automatically launches or closes the webcam camera scanner locally when clicked from the web dashboard.

---

## 2. System Architecture

```mermaid
graph TD
    A[Webcam / Video Feed] -->|Real-Time Frame| B(YuNet: Face Detection)
    B -->|Bounding Box| C(MediaPipe: Landmark Check)
    C -->|Blink Detection EAR| D{Liveness Passed?}
    D -->|No| E[Log Spoof Alert & Save Image]
    D -->|Yes| F(SFace: Embeddings Generator)
    F -->|Compare Cosine Similarity| G{Match Found?}
    G -->|No| H[Log Unknown Visitor Alert]
    G -->|Yes| I[Query Timetable for Active Class]
    I -->|Identify Subject & Class| J[(SQLite Database: erp.db)]
    J -->|Auto-Mark Present| K[Attendance Records Table]
```

---

## 3. Tools & Algorithms Used (And Why We Chose Them)

We selected lightweight, high-performance, open-source AI models that run efficiently on local hardware (CPUs) without requiring expensive graphics cards (GPUs).

### A. YuNet (Face Detection)
* **What it is:** An ultra-lightweight, fast, and high-accuracy deep learning face detector.
* **Why chosen:** Unlike traditional Haar Cascades (which struggle with side faces, lighting, and masks) or heavy CNN detectors (which slow down the CPU), YuNet runs at **30+ FPS on normal CPU laptops** while maintaining state-of-the-art accuracy.

### B. SFace (Face Recognition / Feature Extraction)
* **What it is:** A deep learning model trained for facial recognition that converts a face into a 128-dimensional embedding vector.
* **Why chosen:** SFace has exceptional performance in cosine-similarity measurements. It provides stable recognition across different facial expressions, scales, and angles, and does not require complex training architectures.

### C. MediaPipe & EAR (Liveness Detection & Blink Verification)
* **What it is:** Google MediaPipe Face Mesh tracks facial landmarks in real-time. We compute the **Eye Aspect Ratio (EAR)**:
  $$\text{EAR} = \frac{||p_2 - p_6|| + ||p_3 - p_5||}{2||p_1 - p_4||}$$
* **Why chosen:** It prevents **spoofing attacks** (someone showing a printed photo or smartphone picture of a student to the camera). The system demands real human blinks (fluctuations in EAR value) before validating identity. It is fast, CPU-friendly, and requires zero model weight training.

### D. SQLite (Database Management System)
* **What it is:** A file-based, zero-configuration SQL database engine.
* **Why chosen:** It requires no background server setup, meaning the entire ERP is portable. 

### E. Google Gemini API (gemini-flash-latest)
* **What it is:** Google's state-of-the-art multimodal AI model optimized for speed, reasoning, and context window efficiency.
* **Why chosen:** It parses user queries instantly and handles dynamic JSON data structures (like our student/faculty directories and timetables) directly inside the system prompt, providing accurate, conversational answers without requiring complex search indexes or custom NLP pipelines.

---

## 4. Key Engineering & System Integration Challenges

During system integration and deployment, we encountered several technical challenges. Below is an overview of these engineering bottlenecks and the architectural solutions implemented to resolve them:

### A. Concurrent Database Locking in File-Based SQL Engines (SQLite Concurrency)
* **The Challenge:** SQLite normally blocks write operations from multiple concurrent processes. When the Flask web dashboard thread and the local camera loop script (running as a separate subprocess) attempted to write attendance data to the database file simultaneously under WAL (Write-Ahead Logging) mode, it generated file sharing conflicts (`sqlite3.OperationalError: disk I/O error`) on Windows.
* **The Solution:** We transitioned the database journaling configuration from WAL to a standard deletion journal (`journal_mode=DELETE`) and implemented a connection queuing timeout policy (`timeout=30.0`) in the database engine. This safely buffers and queues database queries sequentially, eliminating operational write conflicts.

### B. Prevention of Flask Main Thread Blocking via Multi-Processing
* **The Challenge:** Executing the real-time webcam frame grab and neural network inference loop directly inside the Flask request context blocks the server's main thread. This made the web dashboard completely unresponsive to other users during camera operation.
* **The Solution:** We decoupled the computer vision engine from the web thread. The web dashboard now triggers the camera module (`recognize_attendance.py`) as an **independent background subprocess** (`subprocess.Popen`). The camera loop writes verified logs directly to the database, and the web application reads and updates the dashboard asynchronously.

### C. Client-Side Flexbox Grid Alignment under Complex Table Layouts
* **The Challenge:** The Master Attendance log table experienced layout squishing where columns collapsed to single letters, leaving unused whitespace. This was traced to a DOM structural inconsistency (an unclosed HTML layout tag).
* **The Solution:** We resolved the nesting of DOM elements by restructuring the template block grids. This restored standard Flexbox inheritance, allowing the table container to stretch to 100% width and scale dynamically across different screen sizes.

### D. Data Idempotency and Integrity on Startup Initialization (DB Seeding)
* **The Challenge:** The automatic database initialization process triggered duplicate record entries (departments, subjects, and roles) on every web server reload.
* **The Solution:** We implemented idempotency logic within the seeder script. The initialization queries now execute a cleanup filter, preserving only the oldest record for each unique primary key. Additionally, the SQL selectors in Flask routes use `GROUP BY` parameters to prevent dropdown selections from displaying duplicate options.

### E. Bandwidth and Storage Optimization on Free-Tier PaaS Platforms (Lightweight Deployment)
* **The Challenge:** Free cloud hosting environments (such as PythonAnywhere) impose a strict 10MB file upload limit via browser consoles. Our complete project bundle, including virtual environments and large ONNX model binary files (YuNet, SFace, and YOLO), exceeded 100MB, triggering `413 Request Entity Too Large` blocks.
* **The Solution:** We engineered a lightweight build compiler (`create_deployment_zip.py`) that exports a 150KB source-only package. To handle the missing model binaries, we programmed a **lazy-loading file download manager** in `face_utils.py` that automatically fetches the required ONNX files from OpenCV's public CDN repositories on the server's first load, bypassing file transfer limits.

### F. Graphic Context and GUI Rendering Conflicts in OpenCV Environments
* **The Challenge:** Spawning the webcam window locally threw `AttributeError: module 'cv2' has no attribute 'VideoCapture'` and GTK window implementation failures. This occurred because both `opencv-python-headless` (optimized for data centers) and standard `opencv-python` (optimized for desktop GUI rendering) were installed simultaneously, corrupting the OpenCV namespace.
* **The Solution:** We ran a clean purge of all local OpenCV packages and reinstalled only the standard `opencv-python` package. This restored full access to native desktop graphic contexts, allowing the camera window to display and close smoothly.

---

## 5. Hybrid Deployment Model & Edge Client-Server Architecture

To facilitate **remote access** and cloud hosting (e.g. PythonAnywhere) without losing local webcam support:

![ERP System Architecture Diagram](/C:/Users/Jothimarimuthu/.gemini/antigravity/brain/887a8ff2-0608-4dc9-af08-86bbe2becc68/erp_architecture_diagram_1786439761161.jpg)

### Architectural Breakdown:
1. **Edge-Side Inference:** The local webcam workstation handles the resource-heavy video capture and computer vision inference. No video streams are uploaded to the cloud, preserving internet bandwidth.
2. **REST API Interface:** Five API endpoints (`/api/get_people`, `/api/download_embeddings`, `/api/log_face_detection`, `/api/log_unknown`, `/api/log_spoof`) coordinate communication between the edge workstation and the cloud database.
3. **Dual Operation Modes:** By changing `RUN_MODE` in `recognize_attendance.py` to `remote` and adjusting the `API_SERVER_URL` to point to the cloud web server domain, the camera system functions globally. All logs, visitor alerts, and timetable validations update in the central cloud dashboard instantaneously.
