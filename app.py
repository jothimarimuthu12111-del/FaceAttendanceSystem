import os
import sqlite3
import csv
import io
import threading
import time
import subprocess
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, session, url_for, flash, Response

from dotenv import load_dotenv
load_dotenv()
import google.generativeai as genai
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))

app = Flask(__name__, static_folder='static', template_folder='templates')
app.secret_key = "erp_secret_key_super_secure_2026"

def is_face_capture_supported():
    if 'PYTHONANYWHERE_SITE' in os.environ:
        return False
    try:
        import cv2
        import face_utils
        return True
    except ImportError:
        return False

# =========================
# DATABASE CONNECTION & INIT
# =========================

def get_db_connection():
    db_path = os.path.join(os.path.dirname(__file__), "erp.db")
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()

    # USERS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            role TEXT NOT NULL,
            name TEXT,
            department TEXT
        )
    """)
    # Migration for users table
    user_cols = [row['name'] for row in conn.execute("PRAGMA table_info(users)").fetchall()]
    if 'name' not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN name TEXT")
    if 'department' not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN department TEXT")

    # STUDENTS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            register_number TEXT NOT NULL UNIQUE,
            department TEXT NOT NULL,
            year TEXT NOT NULL,
            section TEXT NOT NULL
        )
    """)

    # DEPARTMENTS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS departments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            department_name TEXT NOT NULL UNIQUE,
            department_code TEXT NOT NULL
        )
    """)

    # FACULTY TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS faculty (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            faculty_id TEXT NOT NULL UNIQUE,
            department TEXT NOT NULL,
            subject TEXT NOT NULL
        )
    """)

    # SUBJECTS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject_name TEXT NOT NULL,
            subject_code TEXT NOT NULL UNIQUE,
            department TEXT NOT NULL,
            year TEXT NOT NULL,
            semester TEXT NOT NULL
        )
    """)

    # TIMETABLE TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS timetable (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day TEXT NOT NULL,
            time TEXT NOT NULL,
            subject TEXT NOT NULL,
            faculty TEXT NOT NULL,
            department TEXT NOT NULL
        )
    """)

    # Migration for timetable table
    tt_cols = [row['name'] for row in conn.execute("PRAGMA table_info(timetable)").fetchall()]
    if 'period_number' not in tt_cols:
        conn.execute("ALTER TABLE timetable ADD COLUMN period_number INTEGER DEFAULT 1")
    if 'year' not in tt_cols:
        conn.execute("ALTER TABLE timetable ADD COLUMN year TEXT DEFAULT '1'")
    if 'section' not in tt_cols:
        conn.execute("ALTER TABLE timetable ADD COLUMN section TEXT DEFAULT 'A'")

    # ATTENDANCE TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            register_number TEXT NOT NULL,
            date TEXT NOT NULL,
            subject TEXT,
            department TEXT,
            status TEXT NOT NULL,
            marked_by TEXT
        )
    """)

    # Migration for attendance table
    att_cols = [row['name'] for row in conn.execute("PRAGMA table_info(attendance)").fetchall()]
    if 'date' not in att_cols:
        conn.execute("ALTER TABLE attendance ADD COLUMN date TEXT")
    if 'subject' not in att_cols:
        conn.execute("ALTER TABLE attendance ADD COLUMN subject TEXT")
    if 'department' not in att_cols:
        conn.execute("ALTER TABLE attendance ADD COLUMN department TEXT")
    if 'marked_by' not in att_cols:
        conn.execute("ALTER TABLE attendance ADD COLUMN marked_by TEXT")

    # UNKNOWN ALERTS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS unknown_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detected_time TEXT DEFAULT CURRENT_TIMESTAMP,
            image_path TEXT
        )
    """)

    # SPOOF ALERTS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS spoof_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detected_time TEXT NOT NULL,
            image_path TEXT NOT NULL
        )
    """)

    # FACULTY ATTENDANCE TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS faculty_attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            faculty_id TEXT NOT NULL,
            class_date TEXT NOT NULL,
            timetable_id INTEGER NOT NULL,
            check_in_time TEXT,
            status TEXT,
            alert_sent INTEGER DEFAULT 0
        )
    """)

    # Clean duplicate departments keeping only the first one
    conn.execute("""
        DELETE FROM departments 
        WHERE id NOT IN (
            SELECT MIN(id) 
            FROM departments 
            GROUP BY department_name
        )
    """)
    # Clean duplicate subjects keeping only the first one
    conn.execute("""
        DELETE FROM subjects 
        WHERE id NOT IN (
            SELECT MIN(id) 
            FROM subjects 
            GROUP BY subject_name
        )
    """)
    # Clean duplicate students keeping only the first one
    conn.execute("""
        DELETE FROM students 
        WHERE id NOT IN (
            SELECT MIN(id) 
            FROM students 
            GROUP BY register_number
        )
    """)
    # Clean duplicate faculty keeping only the first one
    conn.execute("""
        DELETE FROM faculty 
        WHERE id NOT IN (
            SELECT MIN(id) 
            FROM faculty 
            GROUP BY faculty_id
        )
    """)

    conn.commit()
    conn.close()
    seed_db()

def seed_db():
    conn = get_db_connection()

    # 1. Seed admin user only
    conn.execute("""
        INSERT OR IGNORE INTO users (username, password, role, name, department)
        VALUES (?, ?, ?, ?, ?)
    """, ("admin", "admin123", "admin", "System Administrator", "Management"))

    # 2. Seed standard Departments
    depts_data = [
        ("Computer Science & Engineering", "CSE"),
        ("Electronics & Communication", "ECE"),
        ("Information Technology", "IT"),
        ("Mechanical Engineering", "MECH")
    ]
    for dname, dcode in depts_data:
        conn.execute("""
            INSERT OR IGNORE INTO departments (department_name, department_code)
            VALUES (?, ?)
        """, (dname, dcode))

    conn.commit()
    conn.close()

# Helper decorater/guard
def login_required(f):
    def decorated_function(*args, **kwargs):
        if "username" not in session:
            flash("Please sign in to access the system.", "danger")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    decorated_function.__name__ = f.__name__
    return decorated_function

# =========================
# AUTHENTICATION ROUTES
# =========================

@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        role = request.form.get("role", "").strip()

        conn = get_db_connection()
        user = conn.execute("""
            SELECT * FROM users
            WHERE username = ? AND password = ? AND role = ?
        """, (username, password, role)).fetchone()
        conn.close()

        if user:
            session["username"] = user["username"]
            session["role"] = user["role"]
            session["name"] = user["name"] or user["username"]
            session["department"] = user["department"] or "Computer Science & Engineering"
            flash(f"Welcome back, {session['name']}!", "success")

            if role == "admin":
                return redirect(url_for("admin_dashboard"))
            elif role == "hod":
                return redirect(url_for("hod_dashboard"))
            elif role == "faculty":
                return redirect(url_for("faculty_dashboard"))
            elif role == "student":
                return redirect(url_for("student_dashboard"))
        else:
            flash("Invalid credentials or role mismatch. Please try again.", "danger")

    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have successfully signed out.", "success")
    return redirect(url_for("login"))

# =========================
# DASHBOARDS
# =========================

@app.route("/admin_dashboard")
@login_required
def admin_dashboard():
    conn = get_db_connection()
    total_students = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
    total_faculty = conn.execute("SELECT COUNT(*) FROM faculty").fetchone()[0]
    total_departments = conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]

    # Overall Attendance %
    att_stats = conn.execute("""
        SELECT 
            SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as present_count,
            COUNT(*) as total_count
        FROM attendance
    """).fetchone()

    total_present = att_stats['present_count'] or 0
    total_records = att_stats['total_count'] or 0
    total_absent = total_records - total_present
    avg_attendance = round((total_present / total_records * 100), 1) if total_records > 0 else 0.0

    # Departmental attendance rates for chart
    depts = conn.execute("SELECT department_name FROM departments").fetchall()
    dept_labels = []
    dept_values = []
    for d in depts:
        dname = d['department_name']
        dstat = conn.execute("""
            SELECT 
                SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as pres,
                COUNT(*) as tot
            FROM attendance WHERE department = ?
        """, (dname,)).fetchone()
        rate = round((dstat['pres'] / dstat['tot'] * 100), 1) if dstat['tot'] and dstat['tot'] > 0 else 85.0
        dept_labels.append(dname.split(" ")[0])
        dept_values.append(rate)

    recent_attendance = conn.execute("""
        SELECT * FROM attendance ORDER BY id DESC LIMIT 5
    """).fetchall()

    conn.close()

    return render_template("admin_dashboard.html",
        page="dashboard",
        total_students=total_students,
        total_faculty=total_faculty,
        total_departments=total_departments,
        avg_attendance=avg_attendance,
        total_present=total_present,
        total_absent=total_absent,
        dept_labels=dept_labels,
        dept_values=dept_values,
        recent_attendance=recent_attendance
    )

@app.route("/hod_dashboard")
@login_required
def hod_dashboard():
    dept = session.get("department", "Computer Science & Engineering")
    conn = get_db_connection()

    dept_students_count = conn.execute("SELECT COUNT(*) FROM students WHERE department = ?", (dept,)).fetchone()[0]
    dept_faculty_count = conn.execute("SELECT COUNT(*) FROM faculty WHERE department = ?", (dept,)).fetchone()[0]

    att_stat = conn.execute("""
        SELECT 
            SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as pres,
            COUNT(*) as tot
        FROM attendance WHERE department = ?
    """, (dept,)).fetchone()

    tot = att_stat['tot'] or 0
    pres = att_stat['pres'] or 0
    dept_attendance_pct = round((pres / tot * 100), 1) if tot > 0 else 0.0

    # Shortage calculation per student
    students = conn.execute("SELECT * FROM students WHERE department = ?", (dept,)).fetchall()
    low_attendance_students = []
    for st in students:
        sstat = conn.execute("""
            SELECT 
                SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as pres,
                COUNT(*) as tot
            FROM attendance WHERE register_number = ?
        """, (st['register_number'],)).fetchone()
        stot = sstat['tot'] or 0
        spres = sstat['pres'] or 0
        pct = round((spres / stot * 100), 1) if stot > 0 else 100.0
        if pct < 75.0:
            low_attendance_students.append({
                "name": st['name'],
                "register_number": st['register_number'],
                "year": st['year'],
                "section": st['section'],
                "present_count": spres,
                "total_count": stot,
                "pct": pct
            })

    faculty_list = conn.execute("SELECT * FROM faculty WHERE department = ?", (dept,)).fetchall()
    conn.close()

    return render_template("hod_dashboard.html",
        page="dashboard",
        department=dept,
        dept_students_count=dept_students_count,
        dept_faculty_count=dept_faculty_count,
        dept_attendance_pct=dept_attendance_pct,
        low_attendance_students=low_attendance_students,
        faculty_list=faculty_list
    )

@app.route("/faculty_dashboard")
@login_required
def faculty_dashboard():
    username = session.get("username")
    conn = get_db_connection()

    faculty_info = conn.execute("SELECT * FROM faculty WHERE name LIKE ? OR faculty_id LIKE ?", (f"%{username}%", f"%{username}%")).fetchone()
    schedule = conn.execute("SELECT * FROM timetable").fetchall()
    total_marked = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]

    conn.close()

    return render_template("faculty_dashboard.html",
        page="dashboard",
        faculty_info=faculty_info,
        schedule=schedule,
        total_marked=total_marked
    )

@app.route("/student_dashboard")
@login_required
def student_dashboard():
    username = session.get("username")
    conn = get_db_connection()

    student = conn.execute("SELECT * FROM students WHERE register_number = 'REG2026001' OR name LIKE ?", (f"%{username}%",)).fetchone()
    if not student:
        student = conn.execute("SELECT * FROM students LIMIT 1").fetchone()

    reg_no = student['register_number'] if student else 'REG2026001'

    # Subject breakdown
    subjects = conn.execute("SELECT DISTINCT subject FROM attendance WHERE register_number = ?", (reg_no,)).fetchall()
    subject_stats = []
    total_p = 0
    total_t = 0

    for s in subjects:
        sub_name = s['subject'] or "General"
        stat = conn.execute("""
            SELECT 
                SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as pres,
                COUNT(*) as tot
            FROM attendance WHERE register_number = ? AND subject = ?
        """, (reg_no, sub_name)).fetchone()
        p = stat['pres'] or 0
        t = stat['tot'] or 0
        pct = round((p / t * 100), 1) if t > 0 else 0.0
        subject_stats.append({
            "subject": sub_name,
            "present": p,
            "total": t,
            "pct": pct
        })
        total_p += p
        total_t += t

    overall_pct = round((total_p / total_t * 100), 1) if total_t > 0 else 90.0

    student_timetable = conn.execute("SELECT * FROM timetable LIMIT 5").fetchall()
    conn.close()

    return render_template("student_dashboard.html",
        page="dashboard",
        student=student,
        subject_stats=subject_stats,
        overall_pct=overall_pct,
        student_timetable=student_timetable
    )

# =========================
# ATTENDANCE ENTRY & MANAGEMENT
# =========================

@app.route("/mark_attendance", methods=["GET", "POST"])
@login_required
def mark_attendance():
    conn = get_db_connection()

    if request.method == "POST":
        department = request.form.get("department")
        subject = request.form.get("subject")
        date = request.form.get("date", datetime.now().strftime("%Y-%m-%d"))
        marked_by = session.get("name", "Faculty")

        # Find all submitted keys status_<id>
        for key in request.form:
            if key.startswith("status_"):
                student_id = key.split("_")[1]
                status = request.form[key]
                
                st = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
                if st:
                    # Update or insert record for that date
                    existing = conn.execute("""
                        SELECT id FROM attendance 
                        WHERE register_number = ? AND date = ? AND subject = ?
                    """, (st['register_number'], date, subject)).fetchone()

                    if existing:
                        conn.execute("""
                            UPDATE attendance SET status = ?, marked_by = ? WHERE id = ?
                        """, (status, marked_by, existing['id']))
                    else:
                        conn.execute("""
                            INSERT INTO attendance (name, register_number, date, subject, department, status, marked_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                        """, (st['name'], st['register_number'], date, subject, department, status, marked_by))

        conn.commit()
        conn.close()
        flash(f"Attendance for {subject} on {date} saved successfully!", "success")
        return redirect(url_for("attendance"))

    departments = conn.execute("SELECT * FROM departments GROUP BY department_name").fetchall()
    subjects = conn.execute("SELECT * FROM subjects GROUP BY subject_name").fetchall()

    selected_dept = request.args.get("department", departments[0]['department_name'] if departments else "Computer Science & Engineering")
    selected_subject = request.args.get("subject", subjects[0]['subject_name'] if subjects else "Python Data Science")
    selected_date = request.args.get("date", datetime.now().strftime("%Y-%m-%d"))

    student_list = conn.execute("SELECT * FROM students WHERE department = ?", (selected_dept,)).fetchall()
    conn.close()

    return render_template("mark_attendance.html",
        page="mark_attendance",
        departments=departments,
        subjects=subjects,
        selected_dept=selected_dept,
        selected_subject=selected_subject,
        selected_date=selected_date,
        student_list=student_list
    )

@app.route("/attendance", methods=["GET"])
@login_required
def attendance():
    conn = get_db_connection()
    attendance_records = conn.execute("SELECT * FROM attendance ORDER BY date DESC, id DESC").fetchall()
    conn.close()
    return render_template("attendance.html", page="attendance", attendance=attendance_records)

@app.route("/delete_attendance/<int:id>")
@login_required
def delete_attendance(id):
    conn = get_db_connection()
    conn.execute("DELETE FROM attendance WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Attendance record deleted.", "success")
    return redirect(url_for("attendance"))

@app.route("/edit_attendance/<int:id>", methods=["GET", "POST"])
@login_required
def edit_attendance(id):
    conn = get_db_connection()
    if request.method == "POST":
        name = request.form["name"]
        register_number = request.form["register_number"]
        status = request.form["status"]

        conn.execute("""
            UPDATE attendance SET name = ?, register_number = ?, status = ? WHERE id = ?
        """, (name, register_number, status, id))
        conn.commit()
        conn.close()
        flash("Attendance updated successfully.", "success")
        return redirect(url_for("attendance"))

    att = conn.execute("SELECT * FROM attendance WHERE id = ?", (id,)).fetchone()
    conn.close()
    return render_template("edit_attendance.html", page="attendance", attendance=att)

# =========================
# STUDENTS CRUD
# =========================

@app.route("/students", methods=["GET", "POST"])
@login_required
def students():
    conn = get_db_connection()
    if request.method == "POST":
        name = request.form["name"]
        reg = request.form["register_number"]
        dept = request.form["department"]
        year = request.form["year"]
        section = request.form["section"]

        action = request.form.get("action", "save")

        try:
            conn.execute("""
                INSERT INTO students (name, register_number, department, year, section)
                VALUES (?, ?, ?, ?, ?)
            """, (name, reg, dept, year, section))
            conn.commit()
            
            if action == "save_capture":
                conn.close()
                return redirect(url_for("register_face", identifier=reg, name=name, redirect_to="students"))
                
            flash(f"Student {name} added successfully!", "success")
        except sqlite3.IntegrityError:
            flash(f"Error: Register number {reg} already exists.", "danger")

    students_list = conn.execute("SELECT * FROM students").fetchall()
    departments_list = conn.execute("SELECT * FROM departments GROUP BY department_name").fetchall()
    conn.close()

    return render_template("students.html", page="students", students=students_list, departments=departments_list)

@app.route("/delete_student/<int:id>")
@login_required
def delete_student(id):
    conn = get_db_connection()
    conn.execute("DELETE FROM students WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Student record removed.", "success")
    return redirect(url_for("students"))

@app.route("/edit_student/<int:id>", methods=["GET", "POST"])
@login_required
def edit_student(id):
    conn = get_db_connection()
    if request.method == "POST":
        name = request.form["name"]
        reg = request.form["register_number"]
        dept = request.form["department"]
        year = request.form["year"]
        sec = request.form["section"]

        conn.execute("""
            UPDATE students SET name = ?, register_number = ?, department = ?, year = ?, section = ?
            WHERE id = ?
        """, (name, reg, dept, year, sec, id))
        conn.commit()
        conn.close()
        flash("Student details updated.", "success")
        return redirect(url_for("students"))

    student = conn.execute("SELECT * FROM students WHERE id = ?", (id,)).fetchone()
    conn.close()
    return render_template("edit_student.html", page="students", student=student)

# =========================
# FACULTY CRUD
# =========================

@app.route("/faculty", methods=["GET", "POST"])
@login_required
def faculty():
    conn = get_db_connection()
    if request.method == "POST":
        name = request.form["name"]
        fid = request.form["faculty_id"]
        dept = request.form["department"]
        subject = request.form["subject"]

        action = request.form.get("action", "save")

        try:
            conn.execute("""
                INSERT INTO faculty (name, faculty_id, department, subject)
                VALUES (?, ?, ?, ?)
            """, (name, fid, dept, subject))
            conn.commit()
            
            if action == "save_capture":
                conn.close()
                return redirect(url_for("register_face", identifier=fid, name=name, redirect_to="faculty"))
                
            flash(f"Faculty member {name} registered.", "success")
        except sqlite3.IntegrityError:
            flash(f"Error: Faculty ID {fid} already registered.", "danger")

    faculty_list = conn.execute("SELECT * FROM faculty").fetchall()
    departments_list = conn.execute("SELECT * FROM departments GROUP BY department_name").fetchall()
    conn.close()

    return render_template("faculty.html", page="faculty", faculty=faculty_list, departments=departments_list)

@app.route("/delete_faculty/<int:id>")
@login_required
def delete_faculty(id):
    conn = get_db_connection()
    conn.execute("DELETE FROM faculty WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Faculty record removed.", "success")
    return redirect(url_for("faculty"))

@app.route("/edit_faculty/<int:id>", methods=["GET", "POST"])
@login_required
def edit_faculty(id):
    conn = get_db_connection()
    if request.method == "POST":
        name = request.form["name"]
        fid = request.form["faculty_id"]
        dept = request.form["department"]
        subject = request.form["subject"]

        conn.execute("""
            UPDATE faculty SET name = ?, faculty_id = ?, department = ?, subject = ? WHERE id = ?
        """, (name, fid, dept, subject, id))
        conn.commit()
        conn.close()
        flash("Faculty profile updated.", "success")
        return redirect(url_for("faculty"))

    teacher = conn.execute("SELECT * FROM faculty WHERE id = ?", (id,)).fetchone()
    conn.close()
    return render_template("edit_faculty.html", page="faculty", teacher=teacher)

# =========================
# DEPARTMENTS CRUD
# =========================

@app.route("/departments", methods=["GET", "POST"])
@login_required
def departments():
    conn = get_db_connection()
    if request.method == "POST":
        dname = request.form["department_name"]
        dcode = request.form["department_code"]

        try:
            conn.execute("INSERT INTO departments (department_name, department_code) VALUES (?, ?)", (dname, dcode))
            conn.commit()
            flash(f"Department {dname} created.", "success")
        except sqlite3.IntegrityError:
            flash(f"Department name already exists.", "danger")

    dept_list = conn.execute("SELECT * FROM departments").fetchall()
    conn.close()
    return render_template("departments.html", page="departments", departments=dept_list)

@app.route("/delete_department/<int:id>")
@login_required
def delete_department(id):
    conn = get_db_connection()
    conn.execute("DELETE FROM departments WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Department deleted.", "success")
    return redirect(url_for("departments"))

@app.route("/edit_department/<int:id>", methods=["GET", "POST"])
@login_required
def edit_department(id):
    conn = get_db_connection()
    if request.method == "POST":
        dname = request.form["department_name"]
        dcode = request.form["department_code"]

        conn.execute("UPDATE departments SET department_name = ?, department_code = ? WHERE id = ?", (dname, dcode, id))
        conn.commit()
        conn.close()
        flash("Department updated.", "success")
        return redirect(url_for("departments"))

    dept = conn.execute("SELECT * FROM departments WHERE id = ?", (id,)).fetchone()
    conn.close()
    return render_template("edit_department.html", page="departments", department=dept)

# =========================
# SUBJECTS CRUD
# =========================

@app.route("/subjects", methods=["GET", "POST"])
@login_required
def subjects():
    conn = get_db_connection()
    if request.method == "POST":
        sname = request.form["subject_name"]
        scode = request.form["subject_code"]
        dept = request.form["department"]
        year = request.form["year"]
        sem = request.form["semester"]

        try:
            conn.execute("""
                INSERT INTO subjects (subject_name, subject_code, department, year, semester)
                VALUES (?, ?, ?, ?, ?)
            """, (sname, scode, dept, year, sem))
            conn.commit()
            flash(f"Subject {sname} added to catalog.", "success")
        except sqlite3.IntegrityError:
            flash("Subject code already exists.", "danger")

    subject_list = conn.execute("SELECT * FROM subjects").fetchall()
    dept_list = conn.execute("SELECT * FROM departments").fetchall()
    conn.close()
    return render_template("subjects.html", page="subjects", subjects=subject_list, departments=dept_list)

@app.route("/delete_subject/<int:id>")
@login_required
def delete_subject(id):
    conn = get_db_connection()
    conn.execute("DELETE FROM subjects WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("Subject removed.", "success")
    return redirect(url_for("subjects"))

@app.route("/edit_subject/<int:id>", methods=["GET", "POST"])
@login_required
def edit_subject(id):
    conn = get_db_connection()
    if request.method == "POST":
        sname = request.form["subject_name"]
        scode = request.form["subject_code"]
        dept = request.form["department"]
        year = request.form["year"]
        sem = request.form["semester"]

        conn.execute("""
            UPDATE subjects SET subject_name = ?, subject_code = ?, department = ?, year = ?, semester = ?
            WHERE id = ?
        """, (sname, scode, dept, year, sem, id))
        conn.commit()
        conn.close()
        flash("Subject updated.", "success")
        return redirect(url_for("subjects"))

    sub = conn.execute("SELECT * FROM subjects WHERE id = ?", (id,)).fetchone()
    conn.close()
    return render_template("edit_subject.html", page="subjects", subject=sub)

# =========================
# TIMETABLE CRUD
# =========================

@app.route("/timetable", methods=["GET"])
@login_required
def timetable():
    conn = get_db_connection()
    
    # 1. Fetch filter parameters
    departments = conn.execute("SELECT * FROM departments GROUP BY department_name").fetchall()
    default_dept = departments[0]['department_name'] if departments else "Computer Science & Engineering"
    selected_dept = request.args.get("department", default_dept)
    selected_year = request.args.get("year", "3")
    selected_section = request.args.get("section", "A")
    
    # 2. Fetch all subjects and faculty for selection dropdowns in the grid
    subjects_list = conn.execute("SELECT * FROM subjects GROUP BY subject_name").fetchall()
    faculty_list = conn.execute("SELECT * FROM faculty").fetchall()
    
    # 3. Load timetable entries for the selected class (Department, Year, Section)
    timetable_db = conn.execute(
        "SELECT * FROM timetable WHERE department=? AND year=? AND section=?",
        (selected_dept, selected_year, selected_section)
    ).fetchall()
    
    timetable_grid = {}
    for entry in timetable_db:
        timetable_grid[(entry['day'], entry['period_number'])] = {
            "subject": entry['subject'],
            "faculty": entry['faculty']
        }
        
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    periods = [1, 2, 3, 4, 5, 6, 7]
    
    period_times = {
        1: "09:20 AM - 10:10 AM",
        2: "10:10 AM - 11:00 AM",
        3: "11:10 AM - 12:00 PM",
        4: "12:00 PM - 12:50 PM",
        5: "01:40 PM - 02:30 PM",
        6: "02:30 PM - 03:20 PM",
        7: "03:30 PM - 04:20 PM"
    }
    
    conn.close()
    
    return render_template(
        "timetable.html",
        page="timetable",
        departments=departments,
        selected_dept=selected_dept,
        selected_year=selected_year,
        selected_section=selected_section,
        subjects=subjects_list,
        faculty=faculty_list,
        timetable_grid=timetable_grid,
        days=days,
        periods=periods,
        period_times=period_times
    )

@app.route("/save_timetable_grid", methods=["POST"])
@login_required
def save_timetable_grid():
    if session.get("role") not in ["admin", "hod"]:
        flash("Unauthorized to modify timetable.", "danger")
        return redirect(url_for("timetable"))
        
    department = request.form.get("department")
    year = request.form.get("year")
    section = request.form.get("section")
    
    if not department or not year or not section:
        flash("Missing parameters.", "danger")
        return redirect(url_for("timetable"))
        
    conn = get_db_connection()
    
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    periods = [1, 2, 3, 4, 5, 6, 7]
    period_times = {
        1: "09:20 AM - 10:10 AM",
        2: "10:10 AM - 11:00 AM",
        3: "11:10 AM - 12:00 PM",
        4: "12:00 PM - 12:50 PM",
        5: "01:40 PM - 02:30 PM",
        6: "02:30 PM - 03:20 PM",
        7: "03:30 PM - 04:20 PM"
    }
    
    for day in days:
        for p in periods:
            sub = request.form.get(f"sub_{day}_{p}", "").strip()
            fac = request.form.get(f"fac_{day}_{p}", "").strip()
            p_time = period_times[p]
            
            existing = conn.execute("""
                SELECT id FROM timetable 
                WHERE day = ? AND period_number = ? AND department = ? AND year = ? AND section = ?
            """, (day, p, department, year, section)).fetchone()
            
            if sub == "" and fac == "":
                if existing:
                    conn.execute("DELETE FROM timetable WHERE id = ?", (existing['id'],))
            else:
                if existing:
                    conn.execute("""
                        UPDATE timetable 
                        SET subject = ?, faculty = ?, time = ?
                        WHERE id = ?
                    """, (sub, fac, p_time, existing['id']))
                else:
                    conn.execute("""
                        INSERT INTO timetable (day, period_number, time, subject, faculty, department, year, section)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (day, p, p_time, sub, fac, department, year, section))
                    
    conn.commit()
    conn.close()
    flash(f"Timetable for {department} Year {year} Sec {section} updated successfully.", "success")
    return redirect(url_for("timetable", department=department, year=year, section=section))

@app.route("/upload_timetable_excel", methods=["POST"])
@login_required
def upload_timetable_excel():
    if session.get("role") not in ["admin", "hod"]:
        flash("Unauthorized access.", "danger")
        return redirect(url_for("timetable"))
        
    file = request.files.get("timetable_file")
    if not file or file.filename == "":
        flash("Please upload a valid Excel file.", "danger")
        return redirect(url_for("timetable"))
        
    try:
        import openpyxl
        wb = openpyxl.load_workbook(file)
        ws = wb.active
        
        conn = get_db_connection()
        
        period_times = {
            1: "09:20 AM - 10:10 AM",
            2: "10:10 AM - 11:00 AM",
            3: "11:10 AM - 12:00 PM",
            4: "12:00 PM - 12:50 PM",
            5: "01:40 PM - 02:30 PM",
            6: "02:30 PM - 03:20 PM",
            7: "03:30 PM - 04:20 PM"
        }
        
        row_count = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or all(v is None for v in row):
                continue
                
            day = str(row[0]).strip()
            period_number = int(row[1])
            department = str(row[2]).strip()
            year = str(row[3]).strip()
            section = str(row[4]).strip()
            subject = str(row[5]).strip()
            faculty = str(row[6]).strip()
            p_time = period_times.get(period_number, "09:00 AM - 09:50 AM")
            
            existing = conn.execute("""
                SELECT id FROM timetable 
                WHERE day = ? AND period_number = ? AND department = ? AND year = ? AND section = ?
            """, (day, period_number, department, year, section)).fetchone()
            
            if existing:
                conn.execute("""
                    UPDATE timetable 
                    SET subject = ?, faculty = ?, time = ?
                    WHERE id = ?
                """, (subject, faculty, p_time, existing['id']))
            else:
                conn.execute("""
                    INSERT INTO timetable (day, period_number, time, subject, faculty, department, year, section)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (day, period_number, p_time, subject, faculty, department, year, section))
            row_count += 1
            
        conn.commit()
        conn.close()
        flash(f"Timetable uploaded successfully! Processed {row_count} slots.", "success")
    except Exception as e:
        flash(f"Error parsing Excel file: {e}", "danger")
        
    return redirect(url_for("timetable"))

# =========================
# SYSTEM USER MANAGEMENT (ADMIN)
# =========================

@app.route("/users")
@login_required
def users():
    if session.get("role") != "admin":
        flash("Access denied. Admin privileges required.", "danger")
        return redirect(url_for("admin_dashboard"))

    conn = get_db_connection()
    users_list = conn.execute("SELECT * FROM users").fetchall()
    conn.close()
    return render_template("users.html", page="users", users=users_list)

@app.route("/add_user", methods=["POST"])
@login_required
def add_user():
    if session.get("role") != "admin":
        flash("Access denied.", "danger")
        return redirect(url_for("admin_dashboard"))

    username = request.form["username"].strip()
    password = request.form["password"].strip()
    role = request.form["role"]
    name = request.form.get("name", "")
    dept = request.form.get("department", "")

    conn = get_db_connection()
    try:
        conn.execute("""
            INSERT INTO users (username, password, role, name, department)
            VALUES (?, ?, ?, ?, ?)
        """, (username, password, role, name, dept))
        conn.commit()
        flash(f"User account {username} created successfully.", "success")
    except sqlite3.IntegrityError:
        flash(f"Username {username} is already taken.", "danger")
    conn.close()

    return redirect(url_for("users"))

@app.route("/delete_user/<int:id>")
@login_required
def delete_user(id):
    if session.get("role") != "admin":
        flash("Access denied.", "danger")
        return redirect(url_for("admin_dashboard"))

    conn = get_db_connection()
    conn.execute("DELETE FROM users WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash("User account deleted.", "success")
    return redirect(url_for("users"))

# =========================
# REPORTS & EXPORTS
# =========================

@app.route("/reports")
@login_required
def reports():
    conn = get_db_connection()
    students = conn.execute("SELECT * FROM students").fetchall()

    student_reports = []
    for st in students:
        stat = conn.execute("""
            SELECT 
                SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as pres,
                COUNT(*) as tot
            FROM attendance WHERE register_number = ?
        """, (st['register_number'],)).fetchone()
        tot = stat['tot'] or 0
        pres = stat['pres'] or 0
        pct = round((pres / tot * 100), 1) if tot > 0 else 0.0

        student_reports.append({
            "register_number": st['register_number'],
            "name": st['name'],
            "department": st['department'],
            "present_count": pres,
            "total_count": tot,
            "pct": pct
        })

    conn.close()
    return render_template("reports.html", page="reports", student_reports=student_reports)

@app.route("/student_attendance_detail/<register_number>")
@login_required
def student_attendance_detail(register_number):
    conn = get_db_connection()
    student = conn.execute("SELECT * FROM students WHERE register_number = ?", (register_number,)).fetchone()
    if not student:
        conn.close()
        flash("Student not found.", "error")
        return redirect(url_for("reports"))
        
    records = conn.execute("""
        SELECT date, subject, status, marked_by 
        FROM attendance 
        WHERE register_number = ? 
        ORDER BY date DESC
    """, (register_number,)).fetchall()
    
    stat = conn.execute("""
        SELECT 
            SUM(CASE WHEN status = 'Present' THEN 1 ELSE 0 END) as pres,
            COUNT(*) as tot
        FROM attendance WHERE register_number = ?
    """, (register_number,)).fetchone()
    
    tot = stat['tot'] or 0
    pres = stat['pres'] or 0
    pct = round((pres / tot * 100), 1) if tot > 0 else 0.0
    
    conn.close()
    
    return render_template(
        "student_attendance_detail.html",
        student=student,
        records=records,
        present_count=pres,
        total_count=tot,
        pct=pct
    )

@app.route("/export_attendance_csv")
@login_required
def export_attendance_csv():
    conn = get_db_connection()
    records = conn.execute("SELECT date, register_number, name, department, subject, status, marked_by FROM attendance ORDER BY date DESC").fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Register Number", "Student Name", "Department", "Subject", "Status", "Marked By"])
    for r in records:
        writer.writerow([r['date'], r['register_number'], r['name'], r['department'], r['subject'], r['status'], r['marked_by']])

    csv_data = output.getvalue()
    return Response(
        csv_data,
        mimetype="text/csv",
        headers={"Content-disposition": "attachment; filename=attendance_report.csv"}
    )

# =========================
# FACE ATTENDANCE INTEGRATION
# =========================

import subprocess
import threading
import time
import pickle
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from dotenv import load_dotenv

# Load SMTP / Gemini keys from .env
load_dotenv()

# Global process tracker for recognition subprocess
recognition_process = None

def check_and_send_faculty_alerts():
    now = datetime.now()
    day_of_week = now.strftime("%A")
    current_time = now.time()
    today_str = now.strftime("%Y-%m-%d")
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Get all timetable slots for today
    cursor.execute("SELECT id, day, time, subject, faculty, department FROM timetable WHERE day=?", (day_of_week,))
    slots = cursor.fetchall()
    
    for slot in slots:
        slot_id = slot['id']
        slot_time_str = slot['time']
        faculty_name = slot['faculty']
        subject_name = slot['subject']
        
        try:
            # Parse start time, e.g. "09:00 AM" from "09:00 AM - 10:00 AM"
            start_str = slot_time_str.split(" - ")[0].strip()
            start_time = datetime.strptime(start_str, "%I:%M %p").time()
            start_dt = datetime.combine(now.date(), start_time)
            
            # Parse end time, e.g. "10:00 AM"
            end_str = slot_time_str.split(" - ")[1].strip()
            end_time = datetime.strptime(end_str, "%I:%M %p").time()
            end_dt = datetime.combine(now.date(), end_time)
            
            # If current time is past start_time + 10 mins and still before class ends
            if now > start_dt + timedelta(minutes=10) and now < end_dt:
                # Find faculty_id and email
                cursor.execute("SELECT faculty_id, email FROM faculty WHERE name=?", (faculty_name,))
                fac_row = cursor.fetchone()
                if not fac_row:
                    continue
                faculty_id = fac_row['faculty_id']
                faculty_email = fac_row['email']
                
                # Check if check-in exists in faculty_attendance
                cursor.execute(
                    "SELECT id, alert_sent FROM faculty_attendance WHERE faculty_id=? AND class_date=? AND timetable_id=?",
                    (faculty_id, today_str, slot_id)
                )
                att_row = cursor.fetchone()
                
                # If no check-in exists and we haven't logged/notified yet
                if not att_row:
                    cursor.execute(
                        "INSERT INTO faculty_attendance (faculty_id, class_date, timetable_id, check_in_time, status, alert_sent) VALUES (?, ?, ?, ?, ?, 1)",
                        (faculty_id, today_str, slot_id, None, "Absent")
                    )
                    conn.commit()
                    send_lateness_emails(faculty_name, faculty_email, subject_name, slot_time_str)
                elif att_row['alert_sent'] == 0:
                    # Update status so we don't send notification
                    cursor.execute("UPDATE faculty_attendance SET alert_sent=1 WHERE id=?", (att_row['id'],))
                    conn.commit()
        except Exception as e:
            print("Error in lateness alert loop:", e)
            
    conn.close()

def send_lateness_emails(faculty_name, faculty_email, subject_name, slot_time):
    sender = os.environ.get("ALERT_EMAIL_SENDER", "")
    password = os.environ.get("ALERT_EMAIL_PASSWORD", "")
    receiver = os.environ.get("ALERT_EMAIL_RECEIVER", "")
    
    if not sender or not password:
        print("[SMTP Alert] Credentials missing in .env. Skipping alert emails.")
        return
        
    # Email to Faculty
    if faculty_email:
        try:
            msg = MIMEMultipart()
            msg['Subject'] = f"⚠️ Class Reminder: {subject_name}"
            msg['From'] = sender
            msg['To'] = faculty_email
            body = f"""
            <html>
              <body style="font-family: Arial, sans-serif; color: #0f172a; padding: 20px;">
                <h2>Class Start Reminder</h2>
                <p>Dear Prof. {faculty_name},</p>
                <p>This is a reminder that you have a scheduled class for <b>{subject_name}</b> at <b>{slot_time}</b> today.</p>
                <p>According to the system, you have not checked in via the Face Attendance terminal yet. Please proceed to the class and scan your face.</p>
                <br>
                <p style="color: #64748b; font-size: 12px;">Automated notification from FaceAttendance.</p>
              </body>
            </html>
            """
            msg.attach(MIMEText(body, 'html'))
            server = smtplib.SMTP("smtp.gmail.com", 587)
            server.starttls()
            server.login(sender, password)
            server.sendmail(sender, faculty_email, msg.as_string())
            server.quit()
            print(f"[Alert] Reminder email sent to Faculty {faculty_name}")
        except Exception as e:
            print("Error sending reminder to faculty:", e)
            
    # Email to HOD
    if receiver:
        try:
            msg = MIMEMultipart()
            msg['Subject'] = f"🚨 Faculty Absence Alert: Prof. {faculty_name}"
            msg['From'] = sender
            msg['To'] = receiver
            body = f"""
            <html>
              <body style="font-family: Arial, sans-serif; color: #0f172a; padding: 20px;">
                <h2 style="color: #ef4444;">🚨 Faculty Absence/Lateness Alert</h2>
                <p>Dear HOD / Administrator,</p>
                <p>This is to alert you that <b>Prof. {faculty_name}</b> has not checked into the scheduled class for <b>{subject_name}</b> ({slot_time}) as of 10 minutes past the starting time.</p>
                <br>
                <p style="color: #64748b; font-size: 12px;">Automated notification from FaceAttendance.</p>
              </body>
            </html>
            """
            msg.attach(MIMEText(body, 'html'))
            server = smtplib.SMTP("smtp.gmail.com", 587)
            server.starttls()
            server.login(sender, password)
            server.sendmail(sender, receiver, msg.as_string())
            server.quit()
            print(f"[Alert] Absence email sent to HOD for Faculty {faculty_name}")
        except Exception as e:
            print("Error sending email to HOD:", e)

def notification_worker_loop():
    print("Notification worker thread started.")
    while True:
        try:
            check_and_send_faculty_alerts()
        except Exception as err:
            print("Notification worker loop exception:", err)
        time.sleep(120)

@app.route("/face_dashboard")
@login_required
def face_dashboard():
    role = session.get('role')
    if role not in ['admin', 'hod', 'faculty']:
        flash("Unauthorized access.", "error")
        return redirect(url_for("dashboard"))
        
    conn = get_db_connection()
    unknown_rows = conn.execute("SELECT id, detected_time, image_path FROM unknown_alerts ORDER BY detected_time DESC LIMIT 10").fetchall()
    spoof_rows = conn.execute("SELECT id, detected_time, image_path FROM spoof_alerts ORDER BY detected_time DESC LIMIT 10").fetchall()
    
    faculty_logs = conn.execute("""
        SELECT fa.id, f.name, fa.class_date, fa.check_in_time, fa.status, t.subject, t.time as class_time
        FROM faculty_attendance fa
        JOIN faculty f ON fa.faculty_id = f.faculty_id
        JOIN timetable t ON fa.timetable_id = t.id
        ORDER BY fa.class_date DESC, fa.id DESC LIMIT 15
    """).fetchall()
    
    students_list = conn.execute("SELECT register_number, name, department FROM students ORDER BY name").fetchall()
    faculty_list = conn.execute("SELECT faculty_id, name, department FROM faculty ORDER BY name").fetchall()
    conn.close()
    
    is_running = (recognition_process is not None and recognition_process.poll() is None) or remote_camera_state == "ON"
    
    return render_template(
        "face_dashboard.html",
        page="face_attendance",
        unknown_rows=unknown_rows,
        spoof_rows=spoof_rows,
        faculty_logs=faculty_logs,
        students_list=students_list,
        faculty_list=faculty_list,
        is_running=is_running
    )

remote_register_trigger = {"status": "OFF", "identifier": "", "name": "", "progress": 0}

@app.route("/api/get_register_trigger", methods=["GET"])
def api_get_register_trigger():
    global remote_register_trigger
    return remote_register_trigger

@app.route("/api/update_register_progress", methods=["POST"])
def api_update_register_progress():
    global remote_register_trigger
    data = request.json
    if data:
        remote_register_trigger["progress"] = data.get("progress", 0)
    return {"status": "success"}

@app.route("/api/set_register_status", methods=["POST"])
def api_set_register_status():
    global remote_register_trigger
    data = request.json
    if data:
        status = data.get("status", "OFF")
        remote_register_trigger["status"] = status
        if status == "OFF" or status == "COMPLETED":
            # Keep progress so the client waiting page shows completed status first, but clear details
            remote_register_trigger["identifier"] = ""
            remote_register_trigger["name"] = ""
    return {"status": "success"}

@app.route("/api/upload_embeddings", methods=["POST"])
def api_upload_embeddings():
    if "file" not in request.files:
        return {"status": "error", "message": "No file uploaded"}, 400
    file = request.files["file"]
    if file.filename == "":
        return {"status": "error", "message": "No selected file"}, 400
        
    save_path = os.path.join(os.path.dirname(__file__), "instance/embeddings.pkl")
    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    file.save(save_path)
    return {"status": "success", "message": "Embeddings uploaded successfully."}

remote_camera_state = "OFF"

@app.route("/api/get_camera_state", methods=["GET"])
def api_get_camera_state():
    global remote_camera_state
    # If local process is running on local server, it's ON. Otherwise read state.
    global recognition_process
    local_is_on = recognition_process is not None and recognition_process.poll() is None
    state = "ON" if local_is_on or remote_camera_state == "ON" else "OFF"
    return {"state": state}

@app.route("/toggle_recognition", methods=["POST"])
@login_required
def toggle_recognition():
    global recognition_process, remote_camera_state
    
    if remote_camera_state == "ON":
        remote_camera_state = "OFF"
        if recognition_process is not None and recognition_process.poll() is None:
            recognition_process.terminate()
            recognition_process = None
        flash("Live face recognition stopped.", "success")
    else:
        remote_camera_state = "ON"
        script_path = os.path.join(os.path.dirname(__file__), "recognize_attendance.py")
        try:
            import sys
            recognition_process = subprocess.Popen([sys.executable, script_path], cwd=os.path.dirname(__file__))
            flash("Live face recognition started. Camera window should open shortly.", "success")
        except Exception as e:
            # We are likely running on the cloud server. Spawning subprocess fails or camera fails, which is normal.
            flash("Live camera status toggled! If your local camera client is running, the camera window will open shortly.", "success")
            
    return redirect(url_for("face_dashboard"))

@app.route("/register_face", methods=["GET", "POST"])
@login_required
def register_face():
    if request.method == "POST":
        identifier = request.form.get("identifier")
        name = request.form.get("name")
        redirect_to = request.form.get("redirect_to", "face_dashboard")
    else:
        identifier = request.args.get("identifier")
        name = request.args.get("name")
        redirect_to = request.args.get("redirect_to", "face_dashboard")
    
    if not identifier or not name:
        flash("Identifier and Name are required.", "error")
        return redirect(url_for(redirect_to))
        
    global remote_register_trigger
    remote_register_trigger = {
        "status": "ON",
        "identifier": identifier,
        "name": name,
        "progress": 0
    }
    return render_template("register_face_waiting.html", identifier=identifier, name=name, redirect_to=redirect_to)

@app.route("/upload_face_frame", methods=["POST"])
@login_required
def upload_face_frame():
    data = request.json
    identifier = data.get("identifier")
    name = data.get("name")
    frame_data = data.get("frame")
    count = data.get("count", 0)

    if not identifier or not name or not frame_data:
        return {"status": "error", "message": "Missing arguments"}, 400

    import base64
    from io import BytesIO
    from PIL import Image
    import numpy as np
    import cv2
    import face_utils

    try:
        header, encoded = frame_data.split(",", 1)
        image_bytes = base64.b64decode(encoded)
        image = Image.open(BytesIO(image_bytes))
        frame = np.array(image)
        frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
    except Exception as e:
        return {"status": "error", "message": f"Image decode failed: {e}"}, 400

    height, width = frame.shape[:2]
    try:
        detector = face_utils.get_yunet_detector(width, height)
        detector.setInputSize((width, height))
        retval, faces = detector.detect(frame)
    except Exception as e:
        return {"status": "error", "message": f"Face detector init failed: {e}"}, 500

    if faces is None or len(faces) == 0:
        return {"status": "error", "message": "No face detected. Please align your face in front of the camera."}, 400

    dataset_dir = os.path.join(os.path.dirname(__file__), "static/dataset", f"{identifier}_{name}")
    os.makedirs(dataset_dir, exist_ok=True)
    
    try:
        recognizer = face_utils.get_sface_recognizer()
        largest_face = max(faces, key=lambda f: f[2] * f[3])
        aligned_face = recognizer.alignCrop(frame, largest_face)
        cv2.imwrite(os.path.join(dataset_dir, f"{count}.jpg"), aligned_face)
    except Exception as e:
        cv2.imwrite(os.path.join(dataset_dir, f"{count}.jpg"), frame)

    return {"status": "success", "message": f"Frame {count} saved successfully."}

@app.route("/api/train_embeddings", methods=["POST"])
@login_required
def api_train_embeddings():
    try:
        import train_model
        success, message = train_model.train_embeddings()
        if success:
            return {"status": "success", "message": message}
        else:
            return {"status": "error", "message": message}, 500
    except Exception as e:
        return {"status": "error", "message": str(e)}, 500

@app.route("/retrain_model", methods=["POST"])
@login_required
def retrain_model():
    try:
        import cv2
        import face_utils
        import numpy as np
    except ImportError:
        flash("OpenCV or MediaPipe is not installed.", "error")
        return redirect(url_for("face_dashboard"))
        
    dataset_dir = os.path.join(os.path.dirname(__file__), "static/dataset")
    trainer_file = os.path.join(os.path.dirname(__file__), "instance/embeddings.pkl")
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT register_number FROM students")
    valid_ids = {row['register_number'] for row in cursor.fetchall()}
    cursor.execute("SELECT faculty_id FROM faculty")
    valid_ids.update({row['faculty_id'] for row in cursor.fetchall()})
    conn.close()
    
    recognizer = face_utils.get_sface_recognizer()
    database_embeddings = {}
    total_images = 0
    
    if not os.path.exists(dataset_dir):
        os.makedirs(dataset_dir, exist_ok=True)
        
    for folder_name in os.listdir(dataset_dir):
        folder_path = os.path.join(dataset_dir, folder_name)
        if not os.path.isdir(folder_path):
            continue
            
        try:
            identifier = folder_name.split("_")[0]
            if identifier not in valid_ids:
                continue
        except Exception:
            continue
            
        person_embeddings = []
        for image_name in os.listdir(folder_path):
            image_path = os.path.join(folder_path, image_name)
            img = cv2.imread(image_path)
            if img is None:
                continue
                
            if img.shape[0] == 112 and img.shape[1] == 112:
                emb = recognizer.feature(img)
            else:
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
            
    if total_images == 0:
        flash("No valid face images found in dataset/. Please register a face first.", "error")
    else:
        trainer_dir = os.path.dirname(trainer_file)
        os.makedirs(trainer_dir, exist_ok=True)
        with open(trainer_file, "wb") as f:
            pickle.dump(database_embeddings, f)
        flash(f"AI model retrained successfully! Loaded {len(database_embeddings)} people (Total {total_images} images).", "success")
        
    return redirect(url_for("face_dashboard"))

@app.route("/delete_spoof/<int:alert_id>", methods=["POST"])
@login_required
def delete_spoof(alert_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT image_path FROM spoof_alerts WHERE id=?", (alert_id,))
    row = cursor.fetchone()
    if row:
        image_path = row['image_path']
        cursor.execute("DELETE FROM spoof_alerts WHERE id=?", (alert_id,))
        conn.commit()
        abs_path = os.path.join(os.path.dirname(__file__), image_path)
        if os.path.exists(abs_path):
            try:
                os.remove(abs_path)
            except Exception:
                pass
        flash("Spoof alert deleted.", "success")
    conn.close()
    return redirect(url_for("face_dashboard"))

@app.route("/delete_unknown/<int:alert_id>", methods=["POST"])
@login_required
def delete_unknown(alert_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT image_path FROM unknown_alerts WHERE id=?", (alert_id,))
    row = cursor.fetchone()
    if row:
        image_path = row['image_path']
        cursor.execute("DELETE FROM unknown_alerts WHERE id=?", (alert_id,))
        conn.commit()
        abs_path = os.path.join(os.path.dirname(__file__), image_path)
        if os.path.exists(abs_path):
            try:
                os.remove(abs_path)
            except Exception:
                pass
        flash("Unknown visitor alert deleted.", "success")
    conn.close()
    return redirect(url_for("face_dashboard"))

@app.route("/chatbot_api", methods=["POST"])
@login_required
def chatbot_api():
    user_message = request.json.get("message", "").strip()
    if not user_message:
        return {"response": "I didn't receive a message."}
        
    try:
        conn = get_db_connection()
        
        # Get directory stats
        total_students = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        total_faculty = conn.execute("SELECT COUNT(*) FROM faculty").fetchone()[0]
        total_depts = conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
        total_subjects = conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
        
        # Get directories
        students_list = [dict(row) for row in conn.execute("SELECT name, register_number, department, year, section FROM students").fetchall()]
        faculty_list = [dict(row) for row in conn.execute("SELECT name, faculty_id, department, subject FROM faculty").fetchall()]
        timetable_list = [dict(row) for row in conn.execute("SELECT day, time, subject, faculty, department, year, section, period_number FROM timetable").fetchall()]
        subjects_list = [dict(row) for row in conn.execute("SELECT subject_name, subject_code, department FROM subjects").fetchall()]
        
        # Get today's attendance logs
        today_date = datetime.now().strftime("%Y-%m-%d")
        attendance_today = [dict(row) for row in conn.execute(
            "SELECT name, register_number, subject, department, status, marked_by FROM attendance WHERE date = ?",
            (today_date,)
        ).fetchall()]
        
        conn.close()
        
        system_prompt = f"""
You are the AI Academic Assistant for FaceAttendance, a college/industrial attendance and scheduler system.
You have access to the current system data listed below:

- Total Students: {total_students}
- Total Faculty: {total_faculty}
- Total Departments: {total_depts}
- Total Subjects: {total_subjects}

Student Directory:
{students_list}

Faculty Directory:
{faculty_list}

Subjects Catalog:
{subjects_list}

Class Timetable Schedules (7-period day: 1=9:20-10:10, 2=10:10-11:00, 3=11:10-12:00, 4=12:00-12:50, 5=1:40-2:30, 6=2:30-3:20, 7=3:30-4:20):
{timetable_list}

Today's Attendance Logs (Date: {today_date}):
{attendance_today}

Rules:
1. Answer the user's questions about the college schedule, faculty, students, timetable, and today's attendance logs based ONLY on the provided data.
2. If the user asks general questions, answer them in a helpful, academic, and friendly manner.
3. Keep your answers concise, clear, and professional. Use clean bullet points and lists to present data neatly.
4. If a student/faculty is not in the directories, tell the user politely that they are not enrolled.
5. Translate your response to the user's language if they ask in Tamil/Tanglish.
"""

        model = genai.GenerativeModel("gemini-flash-latest")
        response = model.generate_content([system_prompt, user_message])
        reply = response.text.strip()
        
        return {"response": reply}
        
    except Exception as e:
        return {"response": f"Sorry, I encountered an error: {str(e)}"}

    except Exception as e:
        return {"response": f"Sorry, I encountered an error: {str(e)}"}

# =========================
# REMOTE EDGE CLIENT APIs
# =========================

@app.route("/api/get_people", methods=["GET"])
def api_get_people():
    conn = get_db_connection()
    people = {}
    
    students = conn.execute("SELECT register_number, name, department FROM students").fetchall()
    for row in students:
        people[row['register_number']] = (row['name'], "Student", row['department'])
        
    faculty = conn.execute("SELECT faculty_id, name, department FROM faculty").fetchall()
    for row in faculty:
        people[row['faculty_id']] = (row['name'], "Faculty", row['department'])
        
    conn.close()
    return people

@app.route("/api/download_embeddings", methods=["GET"])
def api_download_embeddings():
    trainer_file = os.path.join(os.path.dirname(__file__), "instance/embeddings.pkl")
    if os.path.exists(trainer_file):
        from flask import send_file
        return send_file(trainer_file, as_attachment=True)
    return "No embeddings found", 404

@app.route("/api/log_face_detection", methods=["POST"])
def api_log_face_detection():
    data = request.json
    identifier = data.get("identifier")
    if not identifier:
        return {"status": "error", "message": "Identifier required"}, 400
        
    conn = get_db_connection()
    
    # 1. Check if student
    st = conn.execute("SELECT name, department FROM students WHERE register_number=?", (identifier,)).fetchone()
    if st:
        name = st['name']
        department = st['department']
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        day_of_week = now.strftime("%A")
        current_time = now.time()
        
        # Check active timetable class
        timetable_slots = conn.execute(
            "SELECT subject, time FROM timetable WHERE day=? AND department=?",
            (day_of_week, department)
        ).fetchall()
        
        active_subject = "General Entry"
        for slot in timetable_slots:
            try:
                start_str, end_str = slot['time'].split(" - ")
                start_dt = datetime.strptime(start_str.strip(), "%I:%M %p").time()
                end_dt = datetime.strptime(end_str.strip(), "%I:%M %p").time()
                if start_dt <= current_time <= end_dt:
                    active_subject = slot['subject']
                    break
            except Exception:
                continue
                
        # Mark Present
        existing = conn.execute(
            "SELECT id FROM attendance WHERE register_number=? AND date=? AND subject=?",
            (identifier, today_str, active_subject)
        ).fetchone()
        
        if not existing:
            conn.execute(
                "INSERT INTO attendance (name, register_number, date, subject, department, status, marked_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, identifier, today_str, active_subject, department, "Present", "Face Recognition AI")
            )
            conn.commit()
        conn.close()
        return {"status": "success", "type": "Student", "name": name, "subject": active_subject}
        
    # 2. Check if faculty
    fac = conn.execute("SELECT name, department FROM faculty WHERE faculty_id=?", (identifier,)).fetchone()
    if fac:
        name = fac['name']
        department = fac['department']
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        day_of_week = now.strftime("%A")
        current_time = now.time()
        
        timetable_slots = conn.execute(
            "SELECT id, subject, time FROM timetable WHERE day=? AND faculty=?",
            (day_of_week, name)
        ).fetchall()
        
        active_slot_id = None
        slot_time_str = ""
        for slot in timetable_slots:
            try:
                start_str, end_str = slot['time'].split(" - ")
                start_dt = datetime.strptime(start_str.strip(), "%I:%M %p").time()
                end_dt = datetime.strptime(end_str.strip(), "%I:%M %p").time()
                if start_dt <= current_time <= end_dt:
                    active_slot_id = slot['id']
                    slot_time_str = slot['time']
                    break
            except Exception:
                continue
                
        if active_slot_id is not None:
            existing = conn.execute(
                "SELECT id FROM faculty_attendance WHERE faculty_id=? AND class_date=? AND timetable_id=?",
                (identifier, today_str, active_slot_id)
            ).fetchone()
            
            if not existing:
                status = "Present"
                try:
                    start_str = slot_time_str.split(" - ")[0].strip()
                    start_time = datetime.strptime(start_str, "%I:%M %p").time()
                    start_dt = datetime.combine(now.date(), start_time)
                    if now > start_dt + timedelta(minutes=10):
                        status = "Late"
                except Exception:
                    pass
                    
                conn.execute(
                    "INSERT INTO faculty_attendance (faculty_id, class_date, timetable_id, check_in_time, status, alert_sent) VALUES (?, ?, ?, ?, ?, 0)",
                    (identifier, today_str, active_slot_id, now.strftime("%I:%M %p"), status)
                )
                conn.commit()
            conn.close()
            return {"status": "success", "type": "Faculty", "name": name, "slot_id": active_slot_id}
            
    conn.close()
    return {"status": "error", "message": "Identifier not registered"}, 404

@app.route("/api/log_unknown", methods=["POST"])
def api_log_unknown():
    file = request.files.get("image")
    if not file:
        return {"status": "error", "message": "No image uploaded"}, 400
        
    now = datetime.now()
    filename = f"static/unknown_faces/unknown_{now.strftime('%Y%m%d_%H%M%S')}.jpg"
    abs_path = os.path.join(os.path.dirname(__file__), filename)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    file.save(abs_path)
    
    conn = get_db_connection()
    conn.execute(
        "INSERT INTO unknown_alerts (detected_time, image_path) VALUES (?, ?)",
        (now.strftime("%Y-%m-%d %H:%M:%S"), filename)
    )
    conn.commit()
    conn.close()
    return {"status": "success", "image_path": filename}

@app.route("/api/log_spoof", methods=["POST"])
def api_log_spoof():
    file = request.files.get("image")
    if not file:
        return {"status": "error", "message": "No image uploaded"}, 400
        
    now = datetime.now()
    filename = f"static/spoof_attempts/spoof_{now.strftime('%Y%m%d_%H%M%S')}.jpg"
    abs_path = os.path.join(os.path.dirname(__file__), filename)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    file.save(abs_path)
    
    conn = get_db_connection()
    conn.execute(
        "INSERT INTO spoof_alerts (detected_time, image_path) VALUES (?, ?)",
        (now.strftime("%Y-%m-%d %H:%M:%S"), filename)
    )
    conn.commit()
    conn.close()
    return {"status": "success", "image_path": filename}

# =========================
# RUN APPLICATION
# =========================

init_db()

if __name__ == "__main__":
    # Start the background notification thread
    t = threading.Thread(target=notification_worker_loop, daemon=True)
    t.start()
    app.run(debug=True, port=5000)