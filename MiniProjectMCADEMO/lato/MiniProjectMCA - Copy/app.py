import os
import hmac
import hashlib
import mimetypes
import traceback
from http.server import HTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, unquote, urlsplit
from bson.objectid import ObjectId
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv()

SECRET_KEY = os.getenv("SECRET_KEY", "campusdesk_secret_2026").encode("utf-8")
client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017/"), serverSelectionTimeoutMS=3000)
database_name = os.getenv("DB_NAME")
if not database_name:
    raise RuntimeError("DB_NAME is required; refusing to create or use an unspecified database")
db = client[database_name]
users_col = db["users"]
admins_col = db["admins"]
complaints_col = db["complaints"]
bookings_col = db["bookings"]


def make_session_cookie(username, role):
    payload = f"{username}|{role}"
    sig = hmac.new(SECRET_KEY, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}|{sig}"


def verify_session_cookie(cookie_header):
    if not cookie_header:
        return None
    cookies = SimpleCookie()
    cookies.load(cookie_header)
    if "cd_session" not in cookies:
        return None
    parts = cookies["cd_session"].value.split("|")
    if len(parts) != 3:
        return None
    username, role, sig = parts
    expected_sig = hmac.new(SECRET_KEY, f"{username}|{role}".encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    return {"username": username, "role": role}


def read_template(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read()


def generate_student_id():
    count = users_col.count_documents({"role": "student"})
    return f"STU-{1001 + count}"


def ensure_admin_account():
    admin_email = "admin@college.mail.com"
    admin_account = {
        "email": admin_email,
        "full_name": "Kapil Santosh Phase",
        "gender": "Male",
        "phone_number": "9887766554",
        "password_hash": hashlib.sha256("admin123@".encode("utf-8")).hexdigest()
    }

    admins_col.update_one(
        {"email": admin_email},
        {"$set": admin_account},
        upsert=True
    )


def render_signup_page(error_msg=""):
    alert = f"<div class='alert alert-danger py-2 small'>{error_msg}</div>" if error_msg else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>CampusDesk - Student Registration</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
</head>
<body class="bg-light d-flex align-items-center justify-content-center min-vh-100 py-4">
    <div class="card shadow p-4" style="width: 420px;">
        <h3 class="text-center mb-1">Student Signup</h3>
        <p class="text-muted text-center small mb-3">Student ID is generated automatically upon registration</p>
        {alert}
        <form action="/signup" method="POST">
            <div class="mb-2">
                <label class="form-label">Full Name</label>
                <input type="text" name="name" class="form-control" placeholder="e.g., Rahul Sharma" required>
            </div>
            <div class="mb-2">
                <label class="form-label">Email</label>
                <input type="email" name="email" class="form-control" placeholder="e.g., rahul@college.edu" required>
            </div>
            <div class="mb-2">
                <label class="form-label">Roll Number</label>
                <input type="text" name="roll_no" class="form-control" placeholder="e.g., MCA2026-14" required>
            </div>
            <div class="mb-2">
                <label class="form-label">Department</label>
                <select name="department" class="form-select" required>
                    <option value="">-- Select Department --</option>
                    <option value="MCA">MCA</option>
                    <option value="BCA">BCA</option>
                    <option value="Computer Science">Computer Science</option>
                    <option value="IT">Information Technology</option>
                    <option value="Electronics">Electronics</option>
                </select>
            </div>
            <div class="mb-2">
                <label class="form-label">Password</label>
                <input type="password" name="password" class="form-control" required>
            </div>
            <div class="mb-3">
                <label class="form-label">Confirm Password</label>
                <input type="password" name="confirm_password" class="form-control" required>
            </div>
            <button type="submit" class="btn btn-success w-100">Create Student Account</button>
        </form>
        <div class="text-center mt-3">
            <a href="/" class="small text-decoration-none">Already registered? Back to Login</a>
        </div>
    </div>
</body>
</html>"""


def render_user_dashboard(user, message=""):
    if os.path.exists("templates/user/index.html"):
        html = read_template("templates/user/index.html")
    elif os.path.exists("templates/user/index.html.html"):
        html = read_template("templates/user/index.html.html")
    else:
        raise FileNotFoundError("Could not find templates/user/index.html")

    if not html.strip():
        raise ValueError("templates/user/index.html is completely empty (0 bytes)!")

    my_complaints = list(complaints_col.find({"username": user["username"]}))
    my_bookings = list(bookings_col.find({"username": user["username"]}))

    records_html = f"<div class='alert alert-success py-2'>{message}</div>" if message else ""
    records_html += "<h6>Complaints</h6><ul>"
    for c in my_complaints:
        records_html += f"<li><strong>{c.get('location', '')}</strong>: {c.get('issue', '')} — <span class='badge bg-secondary'>{c.get('status', 'Pending')}</span></li>"
    records_html += "</ul><h6>Bookings</h6><ul>"
    for b in my_bookings:
        records_html += f"<li><strong>{b.get('resource', '')}</strong> on {b.get('date', '')} ({b.get('slot', '')}) — <span class='badge bg-info text-dark'>{b.get('status', 'Pending Approval')}</span></li>"
    records_html += "</ul>"

    return (
        html.replace("{{NAME}}", user.get("name", user["username"]))
        .replace("{{ROLE}}", user.get("role", "student"))
        .replace("{{USERNAME}}", user["username"])
        .replace("{{USER_RECORDS}}", records_html)
    )


def render_admin_dashboard(admin_name="Campus Admin"):
    html = read_template("templates/admin/dashboard.html")

    c_rows = "<table class='table table-sm'><tr><th>By</th><th>Location</th><th>Issue</th><th>Status</th><th>Action</th></tr>"
    for c in complaints_col.find():
        c_rows += f"""
        <tr>
            <td>{c.get('name', '')}</td><td>{c.get('location', '')}</td><td>{c.get('issue', '')}</td><td>{c.get('status', 'Pending')}</td>
            <td>
                <form action='/resolve_complaint' method='POST' class='d-inline'>
                    <input type='hidden' name='id' value='{c['_id']}'>
                    <button class='btn btn-sm btn-success'>Mark Resolved</button>
                </form>
            </td>
        </tr>"""
    c_rows += "</table>"

    b_rows = "<table class='table table-sm'><tr><th>By</th><th>Resource</th><th>Date</th><th>Slot</th><th>Status</th><th>Action</th></tr>"
    for b in bookings_col.find():
        b_rows += f"""
        <tr>
            <td>{b.get('name', '')}</td><td>{b.get('resource', '')}</td><td>{b.get('date', '')}</td><td>{b.get('slot', '')}</td><td>{b.get('status', 'Pending Approval')}</td>
            <td>
                <form action='/approve_booking' method='POST' class='d-inline'>
                    <input type='hidden' name='id' value='{b['_id']}'>
                    <button class='btn btn-sm btn-primary'>Approve</button>
                </form>
            </td>
        </tr>"""
    b_rows += "</table>"

    return (
        html.replace("{{NAME}}", admin_name)
        .replace("{{ALL_COMPLAINTS}}", c_rows)
        .replace("{{ALL_BOOKINGS}}", b_rows)
    )


class CampusDeskHandler(BaseHTTPRequestHandler):
    def send_html(self, html_content, cookie_val=None, status=200):
        self.send_response(status)
        self.send_header("Content-type", "text/html; charset=utf-8")
        if cookie_val is not None:
            self.send_header("Set-Cookie", f"cd_session={cookie_val}; Path=/; HttpOnly")
        self.end_headers()
        self.wfile.write(html_content.encode("utf-8"))

    def serve_static_file(self, request_path):
        for url_prefix, directory in (("/static/", "static"), ("/lato/", "lato")):
            if not request_path.startswith(url_prefix):
                continue

            base_path = os.path.realpath(directory)
            file_path = os.path.realpath(os.path.join(base_path, unquote(request_path[len(url_prefix):])))
            try:
                is_within_directory = os.path.commonpath((base_path, file_path)) == base_path
            except ValueError:
                is_within_directory = False
            if not is_within_directory or not os.path.isfile(file_path):
                self.send_error(404, "File Not Found")
                return True

            content_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
            with open(file_path, "rb") as file:
                content = file.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return True

        return False

    def do_GET(self):
        try:
            request_path = urlsplit(self.path).path
            if self.serve_static_file(request_path):
                return

            if request_path in ("/", "/logout", "/login"):
                login_html = read_template("templates/login.html")
                if "/signup" not in login_html:
                    login_html = login_html.replace(
                        "</form>",
                        "</form><div class='text-center mt-3'><a href='/signup' class='small text-decoration-none'>New Student? Register here</a></div>"
                    )
                self.send_html(login_html, cookie_val="deleted; Max-Age=0")
            elif request_path == "/signup":
                self.send_html(render_signup_page())
            elif request_path == "/admin":
                session = verify_session_cookie(self.headers.get("Cookie"))
                if not session or session["role"] != "admin":
                    self.send_html("<h3>403 Access Denied: Admin privileges required.</h3><a href='/'>Go to Login</a>", status=403)
                    return
                admin = admins_col.find_one({"email": session["username"]})
                self.send_html(render_admin_dashboard(admin["full_name"] if admin else "Campus Admin"))
            else:
                self.send_error(404, "Page Not Found")
        except Exception:
            err = traceback.format_exc()
            self.send_html(f"<h3>Server Error (GET {self.path})</h3><pre>{err}</pre>", status=500)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            form = parse_qs(self.rfile.read(length).decode("utf-8"))

            if self.path == "/signup":
                name = form.get("name", [""])[0].strip()
                email = form.get("email", [""])[0].strip().lower()
                roll_no = form.get("roll_no", [""])[0].strip()
                department = form.get("department", [""])[0].strip()
                password = form.get("password", [""])[0].strip()
                confirm_password = form.get("confirm_password", [""])[0].strip()

                if password != confirm_password:
                    self.send_html(render_signup_page("Passwords do not match."), status=400)
                    return
                if admins_col.find_one({"email": email}) or users_col.find_one(
                    {"$or": [{"username": email}, {"email": email}, {"roll_no": roll_no}]}
                ):
                    self.send_html(render_signup_page("Email or Roll Number is already registered."), status=400)
                    return

                student_id = generate_student_id()
                new_student = {
                    "student_id": student_id,
                    "username": email,
                    "email": email,
                    "name": name,
                    "roll_no": roll_no,
                    "department": department,
                    "password": password,
                    "role": "student"
                }
                users_col.insert_one(new_student)
                cookie = make_session_cookie(email, "student")
                self.send_html(
                    render_user_dashboard(new_student, f"Registration complete! Your Student ID is {student_id}."),
                    cookie_val=cookie
                )

            elif self.path == "/login":
                login_id = form.get("username", [""])[0].strip()
                password = form.get("password", [""])[0].strip()
                admin = admins_col.find_one({"email": login_id.lower()})
                password_hash = hashlib.sha256(password.encode("utf-8")).hexdigest()
                if admin and hmac.compare_digest(admin["password_hash"], password_hash):
                    cookie = make_session_cookie(admin["email"], "admin")
                    self.send_html(render_admin_dashboard(admin["full_name"]), cookie_val=cookie)
                else:
                    user = users_col.find_one({
                        "$or": [{"username": login_id}, {"email": login_id.lower()}],
                        "password": password,
                        "role": "student"
                    })
                    if not user:
                        self.send_html("<h3>Invalid login!</h3><a href='/'>Try again</a>", status=401)
                        return

                    cookie = make_session_cookie(user["username"], user["role"])
                    self.send_html(render_user_dashboard(user), cookie_val=cookie)

            elif self.path == "/submit_complaint":
                session = verify_session_cookie(self.headers.get("Cookie"))
                if not session:
                    self.send_html("<h3>Session expired.</h3><a href='/'>Login again</a>", status=401)
                    return
                user = users_col.find_one({"username": session["username"]})
                complaints_col.insert_one({
                    "username": user["username"],
                    "name": user["name"],
                    "location": form.get("location", [""])[0],
                    "issue": form.get("issue", [""])[0],
                    "status": "Pending"
                })
                self.send_html(render_user_dashboard(user, "Complaint submitted!"))

            elif self.path == "/book_resource":
                session = verify_session_cookie(self.headers.get("Cookie"))
                if not session:
                    self.send_html("<h3>Session expired.</h3><a href='/'>Login again</a>", status=401)
                    return
                user = users_col.find_one({"username": session["username"]})
                resource = form.get("resource", [""])[0]
                date = form.get("date", [""])[0]
                slot = form.get("slot", [""])[0].strip()

                conflict = bookings_col.find_one({"resource": resource, "date": date, "slot": slot})
                if conflict:
                    self.send_html(render_user_dashboard(user, f"Conflict: {resource} is already booked for {slot} on {date}."))
                else:
                    bookings_col.insert_one({
                        "username": user["username"],
                        "name": user["name"],
                        "resource": resource,
                        "date": date,
                        "slot": slot,
                        "status": "Pending Approval"
                    })
                    self.send_html(render_user_dashboard(user, "Booking request sent to Admin!"))

            elif self.path in ("/resolve_complaint", "/approve_booking"):
                session = verify_session_cookie(self.headers.get("Cookie"))
                if not session or session["role"] != "admin":
                    self.send_html("<h3>403 Access Denied: Only the Administrator can perform this action.</h3>", status=403)
                    return

                item_id = form.get("id", [""])[0]
                if self.path == "/resolve_complaint":
                    complaints_col.update_one({"_id": ObjectId(item_id)}, {"$set": {"status": "Resolved"}})
                else:
                    bookings_col.update_one({"_id": ObjectId(item_id)}, {"$set": {"status": "Approved"}})

                admin = admins_col.find_one({"email": session["username"]})
                self.send_html(render_admin_dashboard(admin["full_name"] if admin else "Campus Admin"))
        except Exception:
            err = traceback.format_exc()
            self.send_html(f"<h3>Server Error (POST {self.path})</h3><pre>{err}</pre>", status=500)


if __name__ == "__main__":
    import os
    import sys
    import time
    import subprocess
    from http.server import HTTPServer

    ensure_admin_account()

    if os.environ.get("CD_CHILD") == "1":
        server = HTTPServer(("127.0.0.1", 5000), CampusDeskHandler)
        print("CampusDesk server running at http://127.0.0.1:5000")
        server.serve_forever()
    else:
        env = os.environ.copy()
        env["CD_CHILD"] = "1"
        last_mtime = os.path.getmtime(__file__)
        proc = subprocess.Popen([sys.executable, __file__], env=env)
        try:
            while True:
                time.sleep(1)
                mtime = os.path.getmtime(__file__)
                if mtime != last_mtime:
                    last_mtime = mtime
                    print("Detected change in app.py — restarting server...")
                    proc.terminate()
                    proc.wait()
                    proc = subprocess.Popen([sys.executable, __file__], env=env)
        except KeyboardInterrupt:
            proc.terminate()
            proc.wait()