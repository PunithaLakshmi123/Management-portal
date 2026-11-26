import os
import sqlite3
import uuid
from datetime import datetime
from werkzeug.utils import secure_filename
from flask import (Flask, render_template, request, redirect, url_for,
                   flash, jsonify, g, send_from_directory, abort, Response)

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'mevi-workshop-development-key')
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB per upload
os.makedirs(app.instance_path, exist_ok=True)
UPLOAD_FOLDER = os.path.join(app.root_path, 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
DATABASE = os.environ.get('DATABASE_PATH', os.path.join(app.instance_path, 'management.db'))
ALLOWED_EXTENSIONS = {'pdf', 'docx', 'jpg', 'jpeg', 'png'}


def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys = ON')
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db():
    os.makedirs(os.path.dirname(DATABASE) or '.', exist_ok=True)
    with sqlite3.connect(DATABASE) as db:
        db.execute('PRAGMA foreign_keys = ON')
        db.execute('''CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            course TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        # Add new fields without deleting or rebuilding existing student records.
        existing = {row[1] for row in db.execute('PRAGMA table_info(students)').fetchall()}
        additions = {
            'student_code': "TEXT",
            'phone': "TEXT DEFAULT ''",
            'gender': "TEXT DEFAULT ''",
            'dob': "TEXT DEFAULT ''",
            'department': "TEXT DEFAULT 'General'",
            'year_of_study': "TEXT DEFAULT ''",
            'address': "TEXT DEFAULT ''",
            'status': "TEXT DEFAULT 'Active'",
        }
        for column, definition in additions.items():
            if column not in existing:
                db.execute(f'ALTER TABLE students ADD COLUMN {column} {definition}')
        db.execute('''CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            document_name TEXT NOT NULL,
            document_type TEXT NOT NULL,
            stored_filename TEXT NOT NULL UNIQUE,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        )''')
        # Give legacy students a stable display ID.
        rows = db.execute("SELECT id FROM students WHERE student_code IS NULL OR student_code = ''").fetchall()
        for row in rows:
            db.execute('UPDATE students SET student_code = ? WHERE id = ?', (f'STU{row[0]:05d}', row[0]))
        db.commit()


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


@app.context_processor
def inject_sidebar_counts():
    try:
        db = get_db()
        return {'sidebar_document_count': db.execute('SELECT COUNT(*) FROM documents').fetchone()[0]}
    except sqlite3.Error:
        return {'sidebar_document_count': 0}


@app.route('/')
def dashboard():
    db = get_db()
    total_students = db.execute('SELECT COUNT(*) FROM students').fetchone()[0]
    total_courses = db.execute('SELECT COUNT(DISTINCT course) FROM students').fetchone()[0]
    total_documents = db.execute('SELECT COUNT(*) FROM documents').fetchone()[0]
    active_students = db.execute("SELECT COUNT(*) FROM students WHERE COALESCE(status, 'Active') = 'Active'").fetchone()[0]
    inactive_students = total_students - active_students
    recent_students = db.execute('SELECT * FROM students ORDER BY id DESC LIMIT 5').fetchall()
    recent_documents = db.execute('''SELECT d.*, s.name AS student_name, s.student_code
        FROM documents d JOIN students s ON s.id=d.student_id ORDER BY d.id DESC LIMIT 5''').fetchall()
    return render_template('index.html', total_students=total_students, total_courses=total_courses,
        total_documents=total_documents, active_students=active_students,
        inactive_students=inactive_students, recent_students=recent_students,
        recent_documents=recent_documents)


@app.route('/students')
def students():
    db = get_db()
    search = request.args.get('q', '').strip()
    department = request.args.get('department', '').strip()
    course = request.args.get('course', '').strip()
    sql = 'SELECT * FROM students WHERE 1=1'
    params = []
    if search:
        sql += ' AND (name LIKE ? OR email LIKE ? OR student_code LIKE ?)'
        params += [f'%{search}%'] * 3
    if department:
        sql += ' AND department = ?'; params.append(department)
    if course:
        sql += ' AND course = ?'; params.append(course)
    sql += ' ORDER BY id DESC'
    all_students = db.execute(sql, params).fetchall()
    departments = db.execute("SELECT DISTINCT department FROM students WHERE department IS NOT NULL AND department != '' ORDER BY department").fetchall()
    courses = db.execute('SELECT DISTINCT course FROM students ORDER BY course').fetchall()
    return render_template('students.html', students=all_students, departments=departments,
                           courses=courses, filters={'q': search, 'department': department, 'course': course})


@app.route('/students/add', methods=['POST'])
def add_student():
    name = request.form.get('name', '').strip()
    email = request.form.get('email', '').strip().lower()
    course = request.form.get('course', '').strip()
    if not name or not email or not course:
        flash('Name, email and course are required.', 'error'); return redirect(url_for('students'))
    if '@' not in email or '.' not in email.rsplit('@', 1)[-1]:
        flash('Please enter a valid email address.', 'error'); return redirect(url_for('students'))
    db = get_db()
    try:
        cursor = db.execute('''INSERT INTO students
            (name,email,course,student_code,phone,gender,dob,department,year_of_study,address,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
            (name,email,course,None,request.form.get('phone','').strip(),request.form.get('gender','').strip(),
             request.form.get('dob','').strip(),request.form.get('department','').strip() or 'General',
             request.form.get('year_of_study','').strip(),request.form.get('address','').strip(),
             request.form.get('status','Active').strip() or 'Active'))
        db.execute('UPDATE students SET student_code=? WHERE id=?', (f'STU{cursor.lastrowid:05d}', cursor.lastrowid))
        db.commit(); flash('Student added successfully!', 'success')
    except sqlite3.IntegrityError:
        flash('This email address is already registered.', 'error')
    return redirect(url_for('students'))


@app.route('/students/<int:student_id>/edit', methods=['GET'])
def edit_student(student_id):
    student = get_db().execute(
        'SELECT * FROM students WHERE id = ?', (student_id,)
    ).fetchone()
    if student is None:
        flash('Student not found.', 'error')
        return redirect(url_for('students'))
    return render_template('edit_student.html', student=student)


@app.route('/students/<int:student_id>/update', methods=['POST'])
def update_student(student_id):
    db = get_db()
    student = db.execute(
        'SELECT * FROM students WHERE id = ?', (student_id,)
    ).fetchone()
    if student is None:
        flash('Student not found.', 'error')
        return redirect(url_for('students'))

    name = request.form.get('name', '').strip()
    email = request.form.get('email', '').strip().lower()
    course = request.form.get('course', '').strip()
    if not name or not email or not course:
        flash('Name, email and course are required.', 'error')
        return redirect(url_for('edit_student', student_id=student_id))
    if '@' not in email or '.' not in email.rsplit('@', 1)[-1]:
        flash('Please enter a valid email address.', 'error')
        return redirect(url_for('edit_student', student_id=student_id))

    gender = request.form.get('gender', '').strip()
    if gender not in {'', 'Female', 'Male', 'Other', 'Prefer not to say'}:
        flash('Please select a valid gender option.', 'error')
        return redirect(url_for('edit_student', student_id=student_id))
    status = request.form.get('status', 'Active').strip()
    if status not in {'Active', 'Inactive'}:
        flash('Please select a valid student status.', 'error')
        return redirect(url_for('edit_student', student_id=student_id))

    try:
        db.execute("""UPDATE students SET
            name = ?, email = ?, course = ?, phone = ?, gender = ?, dob = ?,
            department = ?, year_of_study = ?, address = ?, status = ?
            WHERE id = ?""", (
            name, email, course,
            request.form.get('phone', '').strip(), gender,
            request.form.get('dob', '').strip(),
            request.form.get('department', '').strip() or 'General',
            request.form.get('year_of_study', '').strip(),
            request.form.get('address', '').strip(), status, student_id
        ))
        db.commit()
        flash('Student details updated successfully.', 'success')
    except sqlite3.IntegrityError:
        db.rollback()
        flash('That email address is already registered to another student.', 'error')
        return redirect(url_for('edit_student', student_id=student_id))

    return redirect(url_for('students'))


@app.route('/students/<int:student_id>/delete', methods=['POST'])
def delete_student(student_id):
    db = get_db()
    docs = db.execute('SELECT stored_filename FROM documents WHERE student_id=?', (student_id,)).fetchall()
    for doc in docs:
        try: os.remove(os.path.join(app.config['UPLOAD_FOLDER'], doc['stored_filename']))
        except FileNotFoundError: pass
    db.execute('DELETE FROM documents WHERE student_id=?', (student_id,))
    cursor = db.execute('DELETE FROM students WHERE id=?', (student_id,))
    db.commit()
    flash('Student and associated document records deleted.' if cursor.rowcount else 'Student not found.', 'success' if cursor.rowcount else 'error')
    return redirect(url_for('students'))


@app.route('/documents')
def documents():
    db = get_db()
    search = request.args.get('q', '').strip()
    sql = '''SELECT d.*, s.name AS student_name, s.student_code, s.email
             FROM documents d JOIN students s ON s.id=d.student_id'''
    params = []
    if search:
        sql += ' WHERE s.name LIKE ? OR s.student_code LIKE ? OR d.document_name LIKE ?'
        params = [f'%{search}%'] * 3
    sql += ' ORDER BY d.uploaded_at DESC, d.id DESC'
    docs = db.execute(sql, params).fetchall()
    student_list = db.execute('SELECT id, student_code, name FROM students ORDER BY name').fetchall()
    return render_template('documents.html', documents=docs, students=student_list, search=search)


@app.route('/documents/upload', methods=['POST'])
def upload_document():
    student_id = request.form.get('student_id', '').strip()
    file = request.files.get('document')
    display_name = request.form.get('document_name', '').strip()
    if not student_id or not file or not file.filename:
        flash('Choose a student and a file to upload.', 'error'); return redirect(url_for('documents'))
    if not allowed_file(file.filename):
        flash('Unsupported file. Allowed formats: PDF, DOCX, JPG, JPEG and PNG.', 'error'); return redirect(url_for('documents'))
    db = get_db()
    if not db.execute('SELECT id FROM students WHERE id=?', (student_id,)).fetchone():
        flash('Selected student does not exist.', 'error'); return redirect(url_for('documents'))
    original = secure_filename(file.filename)
    ext = original.rsplit('.', 1)[1].lower()
    stored = f'{uuid.uuid4().hex}.{ext}'
    path = os.path.join(app.config['UPLOAD_FOLDER'], stored)
    try:
        file.save(path)
        db.execute('INSERT INTO documents (student_id,document_name,document_type,stored_filename) VALUES (?,?,?,?)',
                   (student_id, display_name or original, ext.upper(), stored))
        db.commit(); flash('Document uploaded successfully.', 'success')
    except Exception:
        if os.path.exists(path): os.remove(path)
        app.logger.exception('Document upload failed')
        flash('Upload failed. Please try again.', 'error')
    return redirect(url_for('documents'))


@app.route('/documents/<int:document_id>/download')
def download_document(document_id):
    doc = get_db().execute('SELECT * FROM documents WHERE id=?', (document_id,)).fetchone()
    if not doc: abort(404)
    path = os.path.join(app.config['UPLOAD_FOLDER'], doc['stored_filename'])
    if not os.path.isfile(path):
        flash('The stored file is missing. Ask an administrator to upload it again.', 'error')
        return redirect(url_for('documents'))
    return send_from_directory(app.config['UPLOAD_FOLDER'], doc['stored_filename'],
                               as_attachment=True, download_name=secure_filename(doc['document_name']) or doc['stored_filename'])


@app.route('/documents/<int:document_id>/delete', methods=['POST'])
def delete_document(document_id):
    db = get_db()
    doc = db.execute('SELECT stored_filename FROM documents WHERE id=?', (document_id,)).fetchone()
    if not doc:
        flash('Document not found.', 'error'); return redirect(url_for('documents'))
    try: os.remove(os.path.join(app.config['UPLOAD_FOLDER'], doc['stored_filename']))
    except FileNotFoundError: pass
    db.execute('DELETE FROM documents WHERE id=?', (document_id,)); db.commit()
    flash('Document deleted successfully.', 'success')
    return redirect(url_for('documents'))


@app.route('/reports')
def reports():
    db = get_db()
    total = db.execute('SELECT COUNT(*) FROM students').fetchone()[0]
    active = db.execute("SELECT COUNT(*) FROM students WHERE COALESCE(status,'Active')='Active'").fetchone()[0]
    inactive = total - active
    docs = db.execute('SELECT COUNT(*) FROM documents').fetchone()[0]
    by_department = db.execute('''SELECT COALESCE(NULLIF(department,''), 'General') AS label, COUNT(*) AS total
                                  FROM students GROUP BY department ORDER BY total DESC, label''').fetchall()
    by_course = db.execute('SELECT course AS label, COUNT(*) AS total FROM students GROUP BY course ORDER BY total DESC, label').fetchall()
    monthly = db.execute("SELECT strftime('%Y-%m', created_at) AS label, COUNT(*) AS total FROM students GROUP BY label ORDER BY label DESC LIMIT 6").fetchall()
    monthly = list(reversed(monthly))
    return render_template('reports.html', total=total, active=active, inactive=inactive,
                           docs=docs, by_department=by_department, by_course=by_course, monthly=monthly)


@app.route('/reports/export')
def export_report():
    rows = get_db().execute('SELECT student_code,name,email,phone,department,course,year_of_study,status,created_at FROM students ORDER BY id').fetchall()
    import csv, io
    output = io.StringIO(); writer = csv.writer(output)
    writer.writerow(['Student ID','Name','Email','Phone','Department','Course','Year','Status','Registered At'])
    writer.writerows([tuple(row) for row in rows])
    return Response('\ufeff' + output.getvalue(), mimetype='text/csv', headers={'Content-Disposition':'attachment; filename=student_management_report.csv'})


@app.route('/api/students')
def students_api():
    records = get_db().execute('SELECT id,name,email,course FROM students ORDER BY id DESC').fetchall()
    return jsonify([dict(record) for record in records])


@app.route('/health')
def health():
    return jsonify({'status':'healthy','application':'Student Management Portal'})


@app.errorhandler(413)
def file_too_large(error):
    flash('File is too large. Maximum upload size is 16 MB.', 'error')
    return redirect(url_for('documents'))

init_db()
if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', '5001'))
    app.run(host='0.0.0.0', port=port, debug=False)
