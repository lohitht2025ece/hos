from flask import Flask, render_template, request, redirect, url_for, session, make_response, flash
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from functools import wraps
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from io import BytesIO
import csv
import io

app = Flask(__name__)
app.secret_key = "your_secret_key_here"  # Change this in production
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///patients.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# Security constants (for initial admin, but now using DB)
USERNAME = "admin"
PASSWORD = "password"

# ---------------- MODELS ----------------
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(150), nullable=False)
    role = db.Column(db.String(20), default='admin', nullable=False)  # 'admin' or 'doctor'

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Patient(db.Model):
    id = db.Column(db.String(8), primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    age = db.Column(db.Integer, nullable=False)
    is_deleted = db.Column(db.Boolean, default=False)
    records = db.relationship('Record', backref='patient', lazy=True, cascade='all, delete-orphan')
    details = db.relationship('PatientDetails', backref='patient', lazy=True, uselist=False, cascade='all, delete-orphan')

class Record(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.String(8), db.ForeignKey('patient.id'), nullable=False)
    hr = db.Column(db.Integer, nullable=False)
    bp = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(50), nullable=False)
    time = db.Column(db.String(50), nullable=False)
    notes = db.Column(db.Text)

class PatientDetails(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.String(8), db.ForeignKey('patient.id'), nullable=False)
    admitted_date = db.Column(db.String(50), nullable=False)
    gender = db.Column(db.String(10))
    phone = db.Column(db.String(15))
    address = db.Column(db.Text)
    blood_group = db.Column(db.String(5))
    handling_doctor = db.Column(db.String(150))
    disease_name = db.Column(db.String(150))
    treatments = db.Column(db.Text)
    medicines = db.Column(db.Text)
    fees_paid = db.Column(db.String(5))

# ---------------- HELPERS ----------------
def get_patient(patient_id):
    """Helper to get patient by ID, returns None if not found."""
    return Patient.query.get(patient_id)

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        if session.get('user_role') != 'admin':
            flash("Access denied. Admin privileges required.")
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return wrapper

def get_current_user():
    """Helper to get current user from session."""
    if 'user_id' in session:
        return User.query.get(session['user_id'])
    return None

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            session['user_id'] = user.id
            session['user_role'] = user.role
            return redirect(url_for('dashboard'))
        flash("Invalid credentials")
    return render_template("login.html")

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    session.pop('user_role', None)
    return redirect(url_for('landing'))

# ---------------- LOGIC ----------------
def calculate_status(bp):
    if bp > 140:
        return "Critical"
    elif bp >= 120:
        return "Warning"
    return "Normal"

def trend(records):
    if len(records) < 3:
        return "Stable"
    last = [r.bp for r in records[-3:]]
    if last[0] < last[1] < last[2]:
        return "High Risk: Increasing BP"
    return "Stable"

# ✅ NEW: REAL DASHBOARD STATS
def get_stats():
    patients = Patient.query.filter_by(is_deleted=False).all()
    total = len(patients)
    critical = 0
    bp_values = []

    for p in patients:
        # Get the latest record
        latest_record = Record.query.filter_by(patient_id=p.id).order_by(Record.time.desc()).first()
        if latest_record:
            bp_values.append(latest_record.bp)
            if latest_record.status == "Critical":
                critical += 1

    avg_bp = round(sum(bp_values) / len(bp_values), 1) if bp_values else 0

    return total, critical, avg_bp

# ---------------- ROUTES ----------------
@app.route('/')
def landing():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('landing.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        if User.query.filter_by(username=username).first():
            flash("Username already exists.")
            return redirect(request.url)

        user = User(username=username)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash("Registration successful! Please login.")
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/dashboard')
@login_required
def dashboard():
    # Get query parameters
    search = request.args.get('search', '').strip().lower()
    filter_type = request.args.get('filter', 'all')
    page = request.args.get('page', 1, type=int)
    per_page = 5

    # Get all active patients (not deleted)
    patients = Patient.query.filter_by(is_deleted=False).all()

    # Apply search filter
    if search:
        filtered_patients = []
        for p in patients:
            if search in p.name.lower():
                filtered_patients.append(p)
            elif p.details:
                if (p.details.disease_name and search in p.details.disease_name.lower()) or \
                   (p.details.handling_doctor and search in p.details.handling_doctor.lower()):
                    filtered_patients.append(p)
        patients = filtered_patients

    # Get latest record for each patient and apply status filter logic
    patient_data = []
    for p in patients:
        latest_record = Record.query.filter_by(patient_id=p.id).order_by(Record.time.desc()).first()
        patient_data.append({
            'patient': p,
            'latest_record': latest_record
        })

    if filter_type == 'critical':
        patient_data = [pd for pd in patient_data if pd['latest_record'] and pd['latest_record'].status == 'Critical']

    # Pagination
    total = len(patient_data)
    total_pages = (total + per_page - 1) // per_page if total > 0 else 1
    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages

    start = (page - 1) * per_page
    end = start + per_page
    page_data = patient_data[start:end]

    # Stats (based on entire filtered set)
    critical_count = sum(1 for pd in patient_data if pd['latest_record'] and pd['latest_record'].status == 'Critical')
    bp_values = [pd['latest_record'].bp for pd in patient_data if pd['latest_record']]
    avg_bp = round(sum(bp_values) / len(bp_values), 1) if bp_values else 0

    return render_template(
        "index.html",
        patients=[pd['patient'] for pd in page_data],
        patient_data=page_data,
        total=total,
        critical=critical_count,
        avg_bp=avg_bp,
        search=search,
        filter_type=filter_type,
        current_page=page,
        total_pages=total_pages
    )

@app.route('/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_patient():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name:
            flash("Name cannot be empty")
            return redirect(request.url)

        try:
            age = int(request.form['age'])
            if age <= 0 or age > 150:
                raise ValueError("Invalid age range")
        except ValueError:
            flash("Age must be a valid integer between 1 and 150.")
            return redirect(request.url)

        import uuid
        patient = Patient(
            id=str(uuid.uuid4())[:8],
            name=name,
            age=age
        )
        db.session.add(patient)
        db.session.commit()
        flash("Patient added successfully.")
        return redirect(url_for('dashboard'))

    return render_template("add_patient.html", edit=False)

@app.route('/edit_patient/<id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_patient(id):
    patient = get_patient(id)
    if not patient:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name:
            flash("Name cannot be empty")
            return redirect(request.url)

        try:
            age = int(request.form['age'])
            if age <= 0 or age > 150:
                raise ValueError("Invalid age range")
        except ValueError:
            flash("Age must be a valid integer between 1 and 150.")
            return redirect(request.url)

        patient.name = name
        patient.age = age
        db.session.commit()

        flash("Patient updated successfully.")
        return redirect(url_for('dashboard'))

    return render_template("add_patient.html", patient=patient, edit=True)

# ✅ SOFT DELETE PATIENT
@app.route('/delete/<id>')
@login_required
@admin_required
def delete_patient(id):
    try:
        p = get_patient(id)
        if not p:
            flash("Patient not found.")
            return redirect(url_for('dashboard'))

        p.is_deleted = True
        db.session.commit()
        flash("✅ Patient moved to trash successfully.")
        return redirect(url_for('dashboard'))
    except Exception as e:
        db.session.rollback()
        flash("❌ Error moving patient to trash. Please try again.")
        return redirect(url_for('dashboard'))

@app.route('/patient/<id>')
@login_required
def patient_detail(id):
    p = get_patient(id)
    if not p:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))

    # Order records by time
    records = Record.query.filter_by(patient_id=id).order_by(Record.time).all()
    labels = [r.time for r in records] if records else []
    hr = [r.hr for r in records] if records else []
    bp = [r.bp for r in records] if records else []

    return render_template(
        "patient.html",
        patient=p,
        records=records,
        labels=labels,
        hr_data=hr,
        bp_data=bp,
        trend=trend(records) if records else "No data"
    )

@app.route('/add_record/<id>', methods=['GET', 'POST'])
@login_required
def add_record(id):
    p = get_patient(id)
    if not p:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        try:
            hr = int(request.form['hr'])
            bp = int(request.form['bp'])
            if hr <= 0 or hr > 300 or bp <= 0 or bp > 300:
                raise ValueError("Invalid range")
        except ValueError:
            flash("Heart rate and blood pressure must be valid integers between 1 and 300.")
            return redirect(request.url)

        record = Record(
            patient_id=id,
            hr=hr,
            bp=bp,
            status=calculate_status(bp),
            time=datetime.now().strftime("%Y-%m-%d %H:%M"),
            notes=request.form['notes']
        )
        db.session.add(record)
        db.session.commit()

        flash("Record added successfully.")
        return redirect(url_for('patient_detail', id=id))

    return render_template("add_record.html", patient=p, edit=False)

@app.route('/edit_record/<int:record_id>', methods=['GET', 'POST'])
@login_required
def edit_record(record_id):
    record = Record.query.get(record_id)
    if not record:
        flash("Record not found.")
        return redirect(url_for('dashboard'))

    p = record.patient
    if not p:
        flash("Patient record not found.")
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        try:
            hr = int(request.form['hr'])
            bp = int(request.form['bp'])
            if hr <= 0 or hr > 300 or bp <= 0 or bp > 300:
                raise ValueError("Invalid range")
        except ValueError:
            flash("Heart rate and blood pressure must be valid integers between 1 and 300.")
            return redirect(request.url)

        record.hr = hr
        record.bp = bp
        record.status = calculate_status(bp)
        record.notes = request.form['notes']
        db.session.commit()

        flash("Record updated successfully.")
        return redirect(url_for('patient_detail', id=p.id))

    return render_template("add_record.html", patient=p, record=record, edit=True)

# -------- DETAILS --------
@app.route('/add_details/<id>', methods=['GET', 'POST'])
@login_required
def add_details(id):
    p = get_patient(id)
    if not p:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        phone = request.form.get('phone', '').strip()
        if not phone.isdigit() or len(phone) != 10:
            flash("Phone number must be exactly 10 digits.")
            return redirect(request.url)

        try:
            if p.details:
                details = p.details
                details.admitted_date = request.form['admitted_date']
                details.gender = request.form.get('gender', '')
                details.phone = phone
                details.address = request.form.get('address', '')
                details.blood_group = request.form.get('blood_group', '')
                details.handling_doctor = request.form.get('handling_doctor', '')
                details.disease_name = request.form.get('disease_name', '')
                details.treatments = request.form['treatments']
                details.medicines = request.form['medicines']
                details.fees_paid = request.form.get('fees_paid', 'No')
            else:
                details = PatientDetails(
                    patient_id=id,
                    admitted_date=request.form['admitted_date'],
                    gender=request.form.get('gender', ''),
                    phone=phone,
                    address=request.form.get('address', ''),
                    blood_group=request.form.get('blood_group', ''),
                    handling_doctor=request.form.get('handling_doctor', ''),
                    disease_name=request.form.get('disease_name', ''),
                    treatments=request.form['treatments'],
                    medicines=request.form['medicines'],
                    fees_paid=request.form.get('fees_paid', 'No')
                )
                db.session.add(details)
            db.session.commit()
            flash("Details saved successfully.")
        except Exception as e:
            flash("An error occurred while saving details. Please try again.")
            return redirect(request.url)

        return redirect(url_for('patient_detail', id=id))

    return render_template("add_details.html", patient=p, edit=False)

@app.route('/edit_details/<id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_details(id):
    p = get_patient(id)
    if not p:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))

    details = p.details
    if not details:
        flash("No details to edit for this patient.")
        return redirect(url_for('add_details', id=id))

    if request.method == 'POST':
        phone = request.form.get('phone', '').strip()
        if not phone.isdigit() or len(phone) != 10:
            flash("Phone number must be exactly 10 digits.")
            return redirect(request.url)

        try:
            details.admitted_date = request.form['admitted_date']
            details.gender = request.form.get('gender', '')
            details.phone = phone
            details.address = request.form.get('address', '')
            details.blood_group = request.form.get('blood_group', '')
            details.handling_doctor = request.form.get('handling_doctor', '')
            details.disease_name = request.form.get('disease_name', '')
            details.treatments = request.form['treatments']
            details.medicines = request.form['medicines']
            details.fees_paid = request.form.get('fees_paid', 'No')
            db.session.commit()
            flash("Details updated successfully.")
            return redirect(url_for('view_details', id=id))
        except Exception:
            flash("An error occurred while updating details. Please try again.")
            return redirect(request.url)

    return render_template("add_details.html", patient=p, details=details, edit=True)

@app.route('/details/<id>')
@login_required
def view_details(id):
    p = get_patient(id)
    if not p:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))
    if not p.details:
        flash("No details available for this patient.")
        return redirect(url_for('patient_detail', id=id))

    return render_template("details.html", patient=p)

# -------- DELETED PATIENTS --------
@app.route('/deleted-patients')
@login_required
@admin_required
def deleted_patients():
    # Get all deleted patients
    deleted_patients = Patient.query.filter_by(is_deleted=True).all()
    return render_template("deleted_patients.html", patients=deleted_patients)

@app.route('/restore/<id>')
@login_required
@admin_required
def restore_patient(id):
    try:
        p = get_patient(id)
        if not p:
            flash("Patient not found.")
            return redirect(url_for('deleted_patients'))

        if not p.is_deleted:
            flash("Patient is not in trash.")
            return redirect(url_for('deleted_patients'))

        p.is_deleted = False
        db.session.commit()
        flash("✅ Patient restored successfully.")
        return redirect(url_for('deleted_patients'))
    except Exception as e:
        db.session.rollback()
        flash("❌ Error restoring patient. Please try again.")
        return redirect(url_for('deleted_patients'))

@app.route('/delete-permanent/<id>', methods=['POST'])
@login_required
@admin_required
def delete_permanent(id):
    """Permanently delete a single patient from database (direct action)."""
    try:
        p = get_patient(id)
        if not p:
            flash("Patient not found.")
            return redirect(url_for('deleted_patients'))

        if not p.is_deleted:
            flash("Patient is not in trash.")
            return redirect(url_for('deleted_patients'))

        patient_name = p.name
        db.session.delete(p)
        db.session.commit()
        flash(f"Patient '{patient_name}' permanently deleted.")
        return redirect(url_for('deleted_patients'))
    except Exception as e:
        db.session.rollback()
        flash("Error permanently deleting patient. Please try again.")
        return redirect(url_for('deleted_patients'))

@app.route('/delete-all-deleted', methods=['POST'])
@login_required
@admin_required
def delete_all_deleted():
    """Permanently delete all soft-deleted patients (requires confirmation)."""
    try:
        deleted_patients = Patient.query.filter_by(is_deleted=True).all()
        count = len(deleted_patients)

        if count == 0:
            flash("No deleted patients to permanently remove.")
            return redirect(url_for('deleted_patients'))

        for p in deleted_patients:
            db.session.delete(p)

        db.session.commit()
        flash(f"All {count} deleted patients permanently removed.")
        return redirect(url_for('deleted_patients'))
    except Exception as e:
        db.session.rollback()
        flash("Error deleting all patients. Please try again.")
        return redirect(url_for('deleted_patients'))

@app.route('/delete-selected', methods=['POST'])
@login_required
@admin_required
def delete_selected():
    """Bulk delete selected soft-deleted patients."""
    ids = request.form.getlist('patient_ids')
    if not ids:
        flash('No patients selected for deletion.')
        return redirect(url_for('deleted_patients'))

    deleted_count = 0
    invalid_ids = []

    try:
        for pid in ids:
            p = get_patient(pid)
            if not p or not p.is_deleted:
                invalid_ids.append(pid)
                continue
            db.session.delete(p)
            deleted_count += 1

        db.session.commit()

        msg = []
        if deleted_count:
            msg.append(f'{deleted_count} selected patient(s) permanently deleted.')
        if invalid_ids:
            msg.append('Some IDs were invalid or not in trash and were ignored.')

        flash(' '.join(msg))
        return redirect(url_for('deleted_patients'))
    except Exception as e:
        db.session.rollback()
        flash('Error deleting selected patients. Please try again.')
        return redirect(url_for('deleted_patients'))

# -------- EXPORT ALL PATIENTS CSV --------
@app.route('/export-all')
@login_required
@admin_required
def export_all():
    # Get all active patients (not deleted)
    patients = Patient.query.filter_by(is_deleted=False).all()

    if not patients:
        flash("No patients found to export.")
        return redirect(url_for('dashboard'))

    # Create CSV in memory
    output = io.StringIO()
    writer = csv.writer(output)

    # Write header
    writer.writerow(['ID', 'Name', 'Age', 'Doctor', 'Disease', 'Latest BP', 'Latest HR', 'Status'])

    # Write patient data
    for patient in patients:
        # Get latest record
        latest_record = Record.query.filter_by(patient_id=patient.id).order_by(Record.time.desc()).first()

        # Get patient details
        doctor = patient.details.handling_doctor if patient.details else ''
        disease = patient.details.disease_name if patient.details else ''

        # Get latest BP, HR, and status
        if latest_record:
            latest_bp = latest_record.bp
            latest_hr = latest_record.hr
            status = latest_record.status
        else:
            latest_bp = ''
            latest_hr = ''
            status = 'No Data'

        # Write row
        writer.writerow([
            patient.id,
            patient.name,
            patient.age,
            doctor,
            disease,
            latest_bp,
            latest_hr,
            status
        ])

    # Prepare response
    output.seek(0)
    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = 'attachment; filename=all_patients_export.csv'

    return response

# -------- EXPORT ALL PATIENTS PDF SUMMARY --------
@app.route('/export-all-pdf')
@login_required
@admin_required
def export_all_pdf():
    # Get all active patients (not deleted)
    patients = Patient.query.filter_by(is_deleted=False).all()

    if not patients:
        flash("No patients found to export.")
        return redirect(url_for('dashboard'))

    # Create PDF buffer
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        'CustomTitle',
        parent=styles['Heading1'],
        fontSize=24,
        spaceAfter=30,
        alignment=1,  # Center alignment
        textColor=colors.HexColor('#6366f1')
    )

    header_style = ParagraphStyle(
        'Header',
        parent=styles['Normal'],
        fontSize=12,
        textColor=colors.gray
    )

    section_style = ParagraphStyle(
        'Section',
        parent=styles['Heading2'],
        fontSize=16,
        spaceAfter=15,
        textColor=colors.HexColor('#6366f1')
    )

    # Build PDF content
    content = []

    # Header
    content.append(Paragraph("HealthSys", title_style))
    content.append(Paragraph("All Patients Summary Report", styles['Heading2']))
    content.append(Spacer(1, 12))

    # Summary Info
    total_patients = len(patients)
    critical_count = 0
    bp_values = []

    for patient in patients:
        latest_record = Record.query.filter_by(patient_id=patient.id).order_by(Record.time.desc()).first()
        if latest_record:
            bp_values.append(latest_record.bp)
            if latest_record.status == "Critical":
                critical_count += 1

    avg_bp = round(sum(bp_values) / len(bp_values), 1) if bp_values else 0

    summary_info = f"""
    <b>Report Generated:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}<br/>
    <b>Total Patients:</b> {total_patients}<br/>
    <b>Critical Cases:</b> {critical_count}<br/>
    <b>Average BP:</b> {avg_bp} mmHg
    """
    content.append(Paragraph(summary_info, header_style))
    content.append(Spacer(1, 20))

    # Patients Table
    content.append(Paragraph("Patient Summary", section_style))

    # Table data
    table_data = [['ID', 'Name', 'Age', 'Doctor', 'Disease', 'Latest BP', 'Latest HR', 'Status']]

    for patient in patients:
        # Get latest record
        latest_record = Record.query.filter_by(patient_id=patient.id).order_by(Record.time.desc()).first()

        # Get patient details
        doctor = patient.details.handling_doctor if patient.details else 'N/A'
        disease = patient.details.disease_name if patient.details else 'N/A'

        # Get latest BP, HR, and status
        if latest_record:
            latest_bp = f"{latest_record.bp} mmHg"
            latest_hr = f"{latest_record.hr} bpm"
            status = latest_record.status
        else:
            latest_bp = 'N/A'
            latest_hr = 'N/A'
            status = 'No Data'

        table_data.append([
            patient.id,
            patient.name,
            str(patient.age),
            doctor,
            disease,
            latest_bp,
            latest_hr,
            status
        ])

    # Create table
    col_widths = [0.8*inch, 1.5*inch, 0.6*inch, 1.2*inch, 1.2*inch, 0.9*inch, 0.9*inch, 0.8*inch]
    table = Table(table_data, colWidths=col_widths)

    # Table style
    table_style = TableStyle([
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#6366f1')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
        ('TOPPADDING', (0, 0), (-1, 0), 6),

        # Data rows
        ('BACKGROUND', (0, 1), (-1, -1), colors.white),
        ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 8),
        ('TOPPADDING', (0, 1), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 4),
        ('LEFTPADDING', (0, 1), (-1, -1), 4),
        ('RIGHTPADDING', (0, 1), (-1, -1), 4),

        # Grid lines
        ('GRID', (0, 0), (-1, -1), 0.5, colors.gray),
        ('BOX', (0, 0), (-1, -1), 1.5, colors.black),
    ])

    # Apply conditional coloring for status
    for i, row in enumerate(table_data[1:], 1):  # Skip header
        status = row[7]
        if status == 'Critical':
            table_style.add('BACKGROUND', (7, i), (7, i), colors.HexColor('#fee2e2'))
            table_style.add('TEXTCOLOR', (7, i), (7, i), colors.HexColor('#dc2626'))
        elif status == 'Warning':
            table_style.add('BACKGROUND', (7, i), (7, i), colors.HexColor('#fef3c7'))
            table_style.add('TEXTCOLOR', (7, i), (7, i), colors.HexColor('#d97706'))
        elif status == 'Normal':
            table_style.add('BACKGROUND', (7, i), (7, i), colors.HexColor('#d1fae5'))
            table_style.add('TEXTCOLOR', (7, i), (7, i), colors.HexColor('#059669'))

    table.setStyle(table_style)
    content.append(table)

    # Footer
    content.append(Spacer(1, 30))
    footer_text = "Generated by HealthSys - Patient Management System"
    content.append(Paragraph(footer_text, header_style))

    # Build PDF
    doc.build(content)

    # Prepare response
    buffer.seek(0)
    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = 'attachment; filename=all_patients_summary.pdf'

    return response

# -------- EXPORT --------
@app.route('/export/<id>')
@login_required
def export(id):
    p = get_patient(id)
    if not p:
        flash("Patient not found.")
        return redirect(url_for('dashboard'))

    records = Record.query.filter_by(patient_id=id).order_by(Record.time).all()
    if not records:
        flash("No records to export.")
        return redirect(url_for('patient_detail', id=id))

    # Create PDF buffer
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        'CustomTitle',
        parent=styles['Heading1'],
        fontSize=24,
        spaceAfter=30,
        alignment=1,  # Center alignment
        textColor=colors.HexColor('#6366f1')
    )

    header_style = ParagraphStyle(
        'Header',
        parent=styles['Normal'],
        fontSize=12,
        textColor=colors.gray
    )

    section_style = ParagraphStyle(
        'Section',
        parent=styles['Heading2'],
        fontSize=16,
        spaceAfter=15,
        textColor=colors.HexColor('#6366f1')
    )

    # Build PDF content
    content = []

    # Header
    content.append(Paragraph("HealthSys", title_style))
    content.append(Paragraph("Patient Health Report", styles['Heading2']))
    content.append(Spacer(1, 12))

    # Patient Info
    patient_info = f"""
    <b>Patient Name:</b> {p.name}<br/>
    <b>Age:</b> {p.age} years<br/>
    <b>Report Generated:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
    """
    content.append(Paragraph(patient_info, header_style))
    content.append(Spacer(1, 20))

    # Summary Section
    content.append(Paragraph("Summary", section_style))

    total_records = len(records)
    latest_record = records[-1] if records else None
    patient_trend = trend(records)

    summary_data = f"""
    <b>Total Records:</b> {total_records}<br/>
    <b>Latest BP Status:</b> {latest_record.status if latest_record else 'N/A'}<br/>
    <b>Health Trend:</b> {patient_trend}
    """
    content.append(Paragraph(summary_data, styles['Normal']))
    content.append(Spacer(1, 20))

    # Records Table
    content.append(Paragraph("Health Records", section_style))

    # Table data with improved headers
    table_data = [['Date & Time', 'Heart Rate\n(bpm)', 'Blood Pressure\n(mmHg)', 'Status', 'Notes']]

    for r in records:
        # Format notes - handle long text and empty notes
        notes = r.notes.strip() if r.notes and r.notes.strip() else 'No notes'
        if len(notes) > 50:  # Truncate very long notes for PDF readability
            notes = notes[:47] + '...'

        table_data.append([
            r.time,           # Date & Time
            f"{r.hr}",        # Heart Rate with units
            f"{r.bp}",        # Blood Pressure with units
            r.status,         # Status
            notes             # Notes (formatted)
        ])

    # Create table with better column widths
    table = Table(table_data, colWidths=[1.8*inch, 1.1*inch, 1.3*inch, 1.1*inch, 2.2*inch])

    # Table style with improved alignment
    table_style = TableStyle([
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#6366f1')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 11),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('TOPPADDING', (0, 0), (-1, 0), 8),

        # Data rows
        ('BACKGROUND', (0, 1), (-1, -1), colors.white),
        ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('TOPPADDING', (0, 1), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 8),
        ('LEFTPADDING', (0, 1), (-1, -1), 6),
        ('RIGHTPADDING', (0, 1), (-1, -1), 6),

        # Column-specific alignments
        ('ALIGN', (0, 1), (0, -1), 'LEFT'),    # Date & Time - Left align
        ('ALIGN', (1, 1), (1, -1), 'CENTER'),  # Heart Rate - Center align
        ('ALIGN', (2, 1), (2, -1), 'CENTER'),  # Blood Pressure - Center align
        ('ALIGN', (3, 1), (3, -1), 'CENTER'),  # Status - Center align
        ('ALIGN', (4, 1), (4, -1), 'LEFT'),    # Notes - Left align

        # Grid lines
        ('GRID', (0, 0), (-1, -1), 0.5, colors.gray),
        ('BOX', (0, 0), (-1, -1), 1.5, colors.black),

        # Header bottom border
        ('LINEBELOW', (0, 0), (-1, 0), 1.5, colors.black),
    ])

    # Apply conditional coloring for status
    for i, row in enumerate(table_data[1:], 1):  # Skip header
        status = row[3]
        if status == 'Critical':
            table_style.add('BACKGROUND', (3, i), (3, i), colors.HexColor('#fee2e2'))
            table_style.add('TEXTCOLOR', (3, i), (3, i), colors.HexColor('#dc2626'))
            table_style.add('FONTNAME', (3, i), (3, i), 'Helvetica-Bold')
        elif status == 'Warning':
            table_style.add('BACKGROUND', (3, i), (3, i), colors.HexColor('#fef3c7'))
            table_style.add('TEXTCOLOR', (3, i), (3, i), colors.HexColor('#d97706'))
            table_style.add('FONTNAME', (3, i), (3, i), 'Helvetica-Bold')
        elif status == 'Normal':
            table_style.add('BACKGROUND', (3, i), (3, i), colors.HexColor('#d1fae5'))
            table_style.add('TEXTCOLOR', (3, i), (3, i), colors.HexColor('#059669'))
            table_style.add('FONTNAME', (3, i), (3, i), 'Helvetica-Bold')

    table.setStyle(table_style)
    content.append(table)

    # Footer
    content.append(Spacer(1, 30))
    footer_text = "Generated by HealthSys - Patient Management System"
    content.append(Paragraph(footer_text, header_style))

    # Build PDF
    doc.build(content)

    # Prepare response
    buffer.seek(0)
    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename={p.name.replace(" ", "_")}_report.pdf'

    return response

# ---------------- RUN ----------------
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)