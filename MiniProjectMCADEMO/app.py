import argparse
import datetime
import hashlib
import hmac
import html
import json
import mimetypes
import os
import random
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from getpass import getpass
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from bson import ObjectId
from bson.errors import InvalidId
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pymongo import MongoClient
from pymongo.errors import PyMongoError

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_ENV = Environment(
    loader=FileSystemLoader(str(BASE_DIR / "templates")),
    autoescape=select_autoescape(("html", "xml")),
    auto_reload=True,
)
PASSWORD_ITERATIONS = 600_000
SESSION_COOKIE = "campus_session"
ADMIN_SESSION_COOKIE = "campus_admin_session"
USER_SESSION_COOKIE = "campus_user_session"
SESSION_TTL_SECONDS = 8 * 60 * 60
SESSION_STORE_FILE = Path(tempfile.gettempdir()) / "campusdesk_sessions.json"
MAX_REQUEST_BODY = 16 * 1024
DEMO_PASSWORD = "CampusDemo123!"
DEPARTMENTS = {
    "computer-science",
    "information-technology",
    "electronics",
    "electrical",
    "mechanical",
    "civil",
    "other",
}
SPACE_CATEGORIES = {
    "Auditorium",
    "Computer Lab",
    "Conference",
    "Drafting Hall",
    "Seminar Hall",
}
SPACE_BOOKING_TIME_SLOTS = (
    ("08:00", "10:00"),
    ("10:00", "12:00"),
    ("13:00", "15:00"),
    ("15:00", "17:00"),
)
ISSUE_CATEGORIES = (
    "Student Support & Placements",
    "Safety, Ragging & Harassment",
    "Hostel & Dining (Mess)",
    "Finance & Scholarships",
    "IT & Digital Services",
    "Infrastructure & Maintenance",
    "Academics & Examinations",
)
PROBLEM_LEVELS = ("High", "Medium", "Low")
EQUIPMENT_CATEGORIES = {
    "Camera",
    "Digital Board",
    "Display Kit",
    "Extension Board",
    "Microphone & PA",
    "Podium",
    "Projector",
    "Tripod Stand",
}
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
sessions = {}


def format_problem_date(value):
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            value = value.astimezone()
        value = value.date()
    if isinstance(value, datetime.date):
        return f"{value.day} {value:%b}'{value:%y}"
    return str(value)


def issue_status(value):
    status = str(value or "").strip()
    if not status or status.casefold() == "pending":
        return "Pending"
    if status.casefold() == "work done":
        return "Work Done"
    return status


def open_issue_filter():
    return {
        "$or": [
            {
                "status": {
                    "$regex": r"^\s*(pending|seen|solution provided|awaiting confirmation)\s*$",
                    "$options": "i",
                }
            },
            {"status": None},
            {"status": ""},
        ]
    }


def problem_workflow_stage(issue, workflow=None):
    stage = str((workflow or {}).get("stage") or "").casefold()
    if stage in {
        "pending",
        "seen",
        "solution_provided",
        "awaiting_confirmation",
        "reopened",
        "resolved",
    }:
        return stage
    return {
        "Pending": "pending",
        "Seen": "seen",
        "Solution provided": "solution_provided",
        "Awaiting confirmation": "awaiting_confirmation",
        "Work Done": "resolved",
    }.get(issue_status(issue.get("status")), "pending")


def problem_status(issue, workflow=None):
    status = issue_status(issue.get("status"))
    if status == "Work Done":
        return status
    return {
        "seen": "Seen",
        "solution_provided": "Solution provided",
        "awaiting_confirmation": "Awaiting confirmation",
        "reopened": "Pending",
        "resolved": "Work Done",
    }.get(problem_workflow_stage(issue, workflow), status)


def problem_workflows_for(issues):
    issue_ids = [
        issue["_id"]
        for issue in issues
        if isinstance(issue.get("_id"), ObjectId)
    ]
    if not issue_ids:
        return {}
    return {
        workflow["issue_id"]: workflow
        for workflow in problem_workflows_col.find(
            {"issue_id": {"$in": issue_ids}}
        )
    }


def equipment_status(value):
    status = str(value or "").strip()
    if not status or status.casefold() == "pending":
        return "Pending"
    if status.casefold() == "taken":
        return "Taken"
    if status.casefold() == "returned":
        return "Returned"
    return status


def pending_equipment_status_filter(field):
    return [
        {field: {"$regex": r"^\s*pending\s*$", "$options": "i"}},
        {field: None},
        {field: ""},
    ]


def pending_issue_filter():
    return {
        "$or": [
            {"status": {"$regex": r"^\s*pending\s*$", "$options": "i"}},
            {"status": None},
            {"status": ""},
        ]
    }


def valid_time(value):
    return bool(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value))


def parse_problem_time(value):
    try:
        return datetime.datetime.strptime(value, "%I:%M %p").strftime("%H:%M")
    except ValueError:
        if valid_time(value):
            return value
        raise


def format_booking_time(value):
    value = str(value or "")
    try:
        return datetime.datetime.strptime(value, "%H:%M").strftime("%I:%M %p")
    except ValueError:
        return value


def parse_user_date(value):
    value = str(value or "").strip()
    formatted_date = re.fullmatch(
        r"([0-9]{1,2})\s+([A-Za-z]{3})'([0-9]{2})",
        value,
        re.IGNORECASE,
    )
    if formatted_date:
        day, month, year = formatted_date.groups()
        parsed_date = datetime.datetime(
            2000 + int(year),
            datetime.datetime.strptime(month, "%b").month,
            int(day),
        )
        if format_problem_date(parsed_date).casefold() != value.casefold():
            raise ValueError("Invalid date format")
        return parsed_date
    return datetime.datetime.strptime(value, "%Y-%m-%d")


def booking_slot(arrival_time):
    slots = {
        arrival: (arrival, departure)
        for arrival, departure in SPACE_BOOKING_TIME_SLOTS
    }
    return slots.get(arrival_time)


def arrival_time_options():
    return [
        {
            "value": arrival,
            "departure": departure,
            "label": arrival,
        }
        for arrival, departure in SPACE_BOOKING_TIME_SLOTS
    ]


def refresh_expired_space_bookings():
    now = datetime.datetime.now().astimezone()
    today_midnight = datetime.datetime(now.year, now.month, now.day)
    tomorrow_midnight = today_midnight + datetime.timedelta(days=1)
    current_time = now.strftime("%H:%M")
    bookings_col.update_many(
        {
            "status": "Booked",
            "$or": [
                {"date": {"$lt": today_midnight}},
                {
                    "date": {"$gte": today_midnight, "$lt": tomorrow_midnight},
                    "departure_time": {"$lte": current_time},
                },
            ],
        },
        {"$set": {"status": "Used"}},
    )


def equipment_has_overlapping_request(
    equipment_id, request_date, return_date, arrival_time="", departure_time=""
):
    active_requests = equipment_taken_col.find(
        {
            "equipment_id": equipment_id,
            "date": {"$lte": return_date},
            "taken_update": {"$in": ["Pending", "Taken"]},
            "return_update": {"$ne": "Returned"},
        },
        {
            "date": 1,
            "return_date": 1,
            "time": 1,
            "departure_time": 1,
            "taken_update": 1,
        },
    )
    for existing in active_requests:
        if str(existing.get("taken_update") or "").casefold() == "taken":
            return True
        existing_return = existing.get("return_date")
        if existing_return is not None and existing_return < request_date:
            continue
        start = str(existing.get("time") or "")
        end = str(existing.get("departure_time") or "")
        same_day = (
            existing.get("date") == existing.get("return_date") == request_date
            and request_date == return_date
        )
        if (
            arrival_time
            and departure_time
            and same_day
            and valid_time(start)
            and valid_time(end)
        ):
            if start < departure_time and end > arrival_time:
                return True
            continue
        return True
    return False


sessions_lock = threading.Lock()


def load_sessions():
    if not SESSION_STORE_FILE.is_file():
        return {}
    try:
        raw = json.loads(SESSION_STORE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    now = time.time()
    loaded = {}
    for session_id, session in raw.items():
        if (
            isinstance(session_id, str)
            and isinstance(session, dict)
            and isinstance(session.get("expires_at"), (int, float))
            and session["expires_at"] > now
        ):
            loaded[session_id] = session
    return loaded


def persist_sessions():
    now = time.time()
    active = {
        session_id: session
        for session_id, session in sessions.items()
        if isinstance(session.get("expires_at"), (int, float))
        and session["expires_at"] > now
    }
    tmp_path = SESSION_STORE_FILE.with_suffix(".tmp")
    try:
        tmp_path.write_text(json.dumps(active), encoding="utf-8")
        os.replace(tmp_path, SESSION_STORE_FILE)
    except OSError:
        pass


sessions.update(load_sessions())


def _should_use_reloader(argv):
    if os.environ.get("CAMPUSDESK_RELOADER") == "1":
        return False
    blocked_flags = {
        "--no-reload",
        "--set-admin-password",
        "--set-user-password",
        "--seed-demo-users",
        "-h",
        "--help",
    }
    return not any(arg in blocked_flags or arg.startswith("--set-") for arg in argv)


def _python_file_mtimes():
    return {
        path: path.stat().st_mtime_ns
        for path in BASE_DIR.glob("*.py")
        if path.is_file()
    }


def _check_python_syntax(paths):
    for path in paths:
        try:
            source = path.read_text(encoding="utf-8-sig")
            compile(source, str(path), "exec")
        except SyntaxError as error:
            print(
                f"Reload paused due to syntax error in {path.name} "
                f"(line {error.lineno}): {error.msg}",
                file=sys.stderr,
            )
            return False
        except OSError:
            return False
    return True


def _stop_child_process(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def run_with_reloader():
    child_env = os.environ.copy()
    child_env["CAMPUSDESK_RELOADER"] = "1"
    cmd = [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--no-reload"]
    last_mtimes = _python_file_mtimes()
    print("Auto-reload active: save any Python, HTML, or CSS file and refresh your browser.")
    proc = subprocess.Popen(cmd, env=child_env)
    waiting_for_fix = False
    try:
        while True:
            time.sleep(0.5)
            current_mtimes = _python_file_mtimes()
            if current_mtimes != last_mtimes:
                time.sleep(0.15)
                current_mtimes = _python_file_mtimes()
                changed = [
                    path
                    for path, mtime in current_mtimes.items()
                    if last_mtimes.get(path) != mtime
                ]
                last_mtimes = current_mtimes
                if changed and not _check_python_syntax(changed):
                    waiting_for_fix = True
                    continue
                waiting_for_fix = False
                names = ", ".join(path.name for path in changed) or "files"
                print(f"\nDetected change in {names}. Restarting CampusDesk...")
                _stop_child_process(proc)
                proc = subprocess.Popen(cmd, env=child_env)
                continue
            if proc.poll() is not None and not waiting_for_fix:
                exit_code = proc.returncode
                if exit_code == 0:
                    return 0
                waiting_for_fix = True
                print(
                    f"\nCampusDesk exited with code {exit_code}. "
                    "Waiting for file changes to restart...",
                    file=sys.stderr,
                )
    except KeyboardInterrupt:
        print("\nStopping CampusDesk.")
        _stop_child_process(proc)
        return 0


if __name__ == "__main__" and _should_use_reloader(sys.argv[1:]):
    raise SystemExit(run_with_reloader())


def load_environment():
    env_file = BASE_DIR / ".env"
    if not env_file.is_file():
        return

    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


load_environment()

mongo_uri = os.getenv("MONGO_URI")
database_name = os.getenv("DB_NAME")
if not mongo_uri or not database_name:
    raise RuntimeError("Set MONGO_URI and DB_NAME in the environment or .env file.")

client = MongoClient(mongo_uri)
db = client[database_name]

# CampusDesk collections
users_col = db["user"]
admin_col = db["admin"]
issues_col = db["college_issues"]
problem_workflows_col = db["problem_workflows"]
spaces_col = db["college_spaces"]
bookings_col = db["college_space_booking"]
equipment_col = db["equipment"]
equipment_taken_col = db["equipment_taken"]
tokens_col = db["equipment_token"]

print("Connected to MongoDB:", db.name)

try:
    issues_col.update_many(
        {"description": {"$exists": False}},
        {"$set": {"description": ""}},
    )
except PyMongoError:
    print("Could not prepare the problem description field.", file=sys.stderr)

try:
    problem_workflows_col.create_index("issue_id", unique=True)
except PyMongoError:
    print("Could not prepare the problem workflow index.", file=sys.stderr)


def make_password_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("ascii"), PASSWORD_ITERATIONS
    )
    return f"pbkdf2:sha256:{PASSWORD_ITERATIONS}${salt}${digest.hex()}"


def verify_password_hash(stored_hash, password):
    try:
        method, salt, expected_hex = stored_hash.split("$", 2)
        expected = bytes.fromhex(expected_hex)
        password_bytes = password.encode("utf-8")
        salt_bytes = salt.encode("utf-8")

        if method.startswith("pbkdf2:"):
            _, digest_name, iterations_text = method.split(":", 2)
            iterations = int(iterations_text)
            if digest_name not in ("sha256", "sha512") or not 1 <= iterations <= 2_000_000:
                return False
            actual = hashlib.pbkdf2_hmac(
                digest_name, password_bytes, salt_bytes, iterations, dklen=len(expected)
            )
        elif method.startswith("scrypt:"):
            _, n_text, r_text, p_text = method.split(":")
            n, r, p = int(n_text), int(r_text), int(p_text)
            if not (2 <= n <= 262_144 and 1 <= r <= 8 and 1 <= p <= 2):
                return False
            actual = hashlib.scrypt(
                password_bytes,
                salt=salt_bytes,
                n=n,
                r=r,
                p=p,
                dklen=len(expected),
                maxmem=128 * 1024 * 1024,
            )
        else:
            return False
    except (ValueError, TypeError, OverflowError):
        return False

    return hmac.compare_digest(actual, expected)


def account_for_email(collection, email):
    return collection.find_one(
        {"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}
    )


def verify_and_upgrade_password(collection, account, password):
    stored_hash = account.get("password_hash")
    if stored_hash:
        if not isinstance(stored_hash, str) or not verify_password_hash(
            stored_hash, password
        ):
            return False
    else:
        legacy_password = account.get("password")
        if not isinstance(legacy_password, str) or not hmac.compare_digest(
            legacy_password, password
        ):
            return False

    if not stored_hash or not stored_hash.startswith("pbkdf2:sha256:") or "password" in account:
        update_filter = {"_id": account["_id"]}
        if stored_hash:
            update_filter["password_hash"] = stored_hash
        else:
            update_filter["password"] = account["password"]
        result = collection.update_one(
            update_filter,
            {
                "$set": {"password_hash": make_password_hash(password)},
                "$unset": {"password": ""},
            },
        )
        if result.matched_count != 1:
            updated = collection.find_one({"_id": account["_id"]})
            current_hash = updated.get("password_hash") if updated else None
            return bool(
                isinstance(current_hash, str)
                and verify_password_hash(current_hash, password)
            )
    return True


def authenticate_admin(email, password):
    admin = account_for_email(admin_col, email)
    if not admin or str(admin.get("role", "")).casefold() != "admin":
        return None
    return admin if verify_and_upgrade_password(admin_col, admin, password) else None


def authenticate_user(email, password):
    user = account_for_email(users_col, email)
    if (
        not user
        or user.get("is_banned", False)
        or str(user.get("role", "")).casefold() not in ("student", "faculty")
    ):
        return None
    return user if verify_and_upgrade_password(users_col, user, password) else None


def session_role_for_request(handler, role=None):
    if role:
        normalized_role = str(role).casefold()
        if normalized_role == "admin":
            return "admin"
        if normalized_role in ("user", "student", "faculty"):
            return "user"

    path = urlsplit(handler.path).path
    if path == "/api/problem-statuses":
        requested_role = parse_qs(urlsplit(handler.path).query).get("role", [""])[0]
        normalized_role = requested_role.casefold()
        if normalized_role == "admin":
            return "admin"
        if normalized_role in ("user", "student", "faculty"):
            return "user"
        return None
    if path == "/admin/logout" or path.startswith("/admin/"):
        return "admin"
    if path == "/logout" or path == "/index" or path.startswith("/user/"):
        return "user"
    return None


def session_cookie_name_for_role(role):
    normalized_role = str(role or "").casefold()
    if normalized_role == "admin":
        return ADMIN_SESSION_COOKIE
    if normalized_role in ("student", "faculty", "user"):
        return USER_SESSION_COOKIE
    return None


def get_cookie_session_id(handler, role=None):
    cookie = SimpleCookie()
    try:
        cookie.load(handler.headers.get("Cookie", ""))
    except CookieError:
        return None

    role_cookie_name = session_cookie_name_for_role(
        role or session_role_for_request(handler)
    )
    morsel = cookie.get(role_cookie_name) if role_cookie_name else None
    if morsel is not None:
        return morsel.value or None
    legacy_morsel = cookie.get(SESSION_COOKIE)
    return legacy_morsel.value if legacy_morsel else None


def get_session(handler, role=None):
    session_id = get_cookie_session_id(handler, role)
    if not session_id:
        return None
    with sessions_lock:
        current = sessions.get(session_id)
        if not current:
            return None
        if current["expires_at"] <= time.time():
            sessions.pop(session_id, None)
            persist_sessions()
            return None
        if (
            role
            and session_role_for_request(handler, current.get("role"))
            != session_role_for_request(handler, role)
        ):
            return None
        current["expires_at"] = time.time() + SESSION_TTL_SECONDS
        return current


def create_session(account):
    session_id = secrets.token_urlsafe(32)
    with sessions_lock:
        sessions[session_id] = {
            "email": account["email"],
            "name": account.get("name", account["email"]),
            "phone_number": account.get("phone_number", ""),
            "role": str(account.get("role", "")).casefold(),
            "expires_at": time.time() + SESSION_TTL_SECONDS,
        }
        persist_sessions()
    return session_id


def remove_session(handler):
    role = session_role_for_request(handler)
    role_cookie_name = session_cookie_name_for_role(role)
    cookie = SimpleCookie()
    try:
        cookie.load(handler.headers.get("Cookie", ""))
    except CookieError:
        cookie = SimpleCookie()
    role_cookie = cookie.get(role_cookie_name) if role_cookie_name else None
    session_id = get_cookie_session_id(handler, role)
    if session_id:
        with sessions_lock:
            session = sessions.get(session_id)
            session_role_matches = (
                session is not None
                and (
                    role is None
                    or session_role_for_request(handler, session.get("role")) == role
                )
            )
            if session_role_matches and sessions.pop(session_id, None) is not None:
                persist_sessions()
                handler.session_cookie_to_clear = (
                    role_cookie_name if role_cookie is not None else SESSION_COOKIE
                )
            elif role_cookie is not None:
                handler.session_cookie_to_clear = role_cookie_name


def remove_legacy_session_for_role(handler, role):
    cookie = SimpleCookie()
    try:
        cookie.load(handler.headers.get("Cookie", ""))
    except CookieError:
        return False
    legacy_cookie = cookie.get(SESSION_COOKIE)
    if not legacy_cookie:
        return False

    expected_role = session_role_for_request(handler, role)
    session_id = legacy_cookie.value
    with sessions_lock:
        session = sessions.get(session_id)
        if not session or session_role_for_request(handler, session.get("role")) != expected_role:
                return False
        sessions.pop(session_id, None)
        persist_sessions()
    return True


class CampusDeskHandler(BaseHTTPRequestHandler):
    server_version = "CampusDesk"

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/login"):
            self.send_login()
        elif path == "/admin/dashboard":
            self.send_admin_dashboard()
        elif path in ("/user/dashboard", "/index"):
            self.send_user_dashboard()
        elif path == "/user/first-problem":
            self.send_user_first_problem()
        elif path == "/api/problem-statuses":
            self.send_problem_statuses()
        elif path == "/user/equipment-availability":
            self.send_equipment_availability()
        elif path in ("/logout", "/admin/logout"):
            remove_session(self)
            self.send_redirect("/login", "Max-Age=0")
        elif path.startswith("/static/"):
            self.send_file(BASE_DIR / "static", path[len("/static/") :])
        elif path.startswith("/lato/"):
            self.send_file(BASE_DIR / "lato", path[len("/lato/") :])
        elif path.startswith("/admin-form-fonts/"):
            self.send_file(
                BASE_DIR / "templates" / "Finalstartbest" / "Fonts",
                path[len("/admin-form-fonts/") :],
            )
        elif path.startswith("/media/"):
            self.send_file(BASE_DIR / "media", path[len("/media/") :])
        else:
            self.send_html("Not found", status=404)

    def do_POST(self):
        path = urlsplit(self.path).path
        form = self.read_form()
        if form is None:
            return
        if path == "/login":
            self.submit_login(form)
        elif path == "/signup":
            self.submit_signup(form)
        elif path == "/admin/profile":
            self.submit_admin_profile(form)
        elif path == "/user/profile":
            self.submit_user_profile(form)
        elif path == "/admin/action":
            self.submit_admin_action(form)
        elif path == "/user/action":
            self.submit_user_action(form)
        else:
            self.send_html("Not found", status=404)

    def read_form(self):
        content_length = self.headers.get("Content-Length", "")
        try:
            length = int(content_length)
        except ValueError:
            self.send_login("Invalid form submission.", status=400)
            return None
        if length < 0 or length > MAX_REQUEST_BODY:
            self.send_login("Form submission is too large.", status=413)
            return None
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.send_login("Unsupported form submission.", status=400)
            return None
        try:
            body = self.rfile.read(length).decode("utf-8", errors="strict")
            return parse_qs(body, keep_blank_values=True, max_num_fields=50)
        except (UnicodeDecodeError, ValueError):
            self.send_login("Invalid form submission.", status=400)
            return None

    @staticmethod
    def form_field(form, name):
        values = form.get(name, [])
        return values[0] if values else ""

    def submit_login(self, form):
        if self.form_field(form, "form_type") != "login":
            self.send_login("Invalid login form.", status=400)
            return

        email = self.form_field(form, "email").strip().lower()
        password = self.form_field(form, "password")
        if (
            not email
            or len(email) > 254
            or not EMAIL_PATTERN.fullmatch(email)
            or not password
            or len(password) > 1024
        ):
            self.send_login("Enter a valid email address and password.", status=400)
            return

        try:
            account = authenticate_admin(email, password)
            if not account:
                account = authenticate_user(email, password)
        except PyMongoError:
            print("MongoDB operation failed while processing login.", file=sys.stderr)
            self.send_login("Unable to verify login right now. Please try again.", status=503)
            return

        if not account:
            self.send_login("Invalid email or password.", status=401)
            return

        role = str(account.get("role", "")).casefold()
        cookie_name = session_cookie_name_for_role(role)
        if not cookie_name:
            self.send_login("This account cannot be signed in.", status=403)
            return
        legacy_session_removed = remove_legacy_session_for_role(self, role)
        session_id = create_session(account)
        destination = (
            "/admin/dashboard"
            if role == "admin"
            else "/user/dashboard?tab=problems"
        )
        self.send_redirect(
            destination,
            f"Max-Age={SESSION_TTL_SECONDS}; HttpOnly; SameSite=Lax; Path=/",
            cookie_name=cookie_name,
            cookie_value=session_id,
            clear_cookie_names=(SESSION_COOKIE,) if legacy_session_removed else (),
        )

    def submit_signup(self, form):
        if self.form_field(form, "form_type") != "signup":
            self.send_login("Invalid sign-up form.", status=400, mode="signup")
            return

        name = self.form_field(form, "name").strip()
        email = self.form_field(form, "email").strip().lower()
        phone_number = self.form_field(form, "phone_number").strip()
        department = self.form_field(form, "department").strip()
        identity = self.form_field(form, "roll_or_employee_id").strip()
        gender = self.form_field(form, "gender").strip().lower()
        role = self.form_field(form, "role").strip().lower()
        password = self.form_field(form, "password")
        confirm_password = self.form_field(form, "confirm_password")

        if not all(
            (
                name,
                email,
                phone_number,
                department,
                identity,
                gender,
                role,
                password,
                confirm_password,
            )
        ):
            self.send_login("Please complete every required field.", status=400, mode="signup")
            return
        if len(name) > 120:
            self.send_login("Name must be 120 characters or fewer.", status=400, mode="signup")
            return
        if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
            self.send_login("Enter a valid email address.", status=400, mode="signup")
            return
        if not re.fullmatch(r"[0-9]{10}", phone_number):
            self.send_login("Phone number must contain exactly 10 digits.", status=400, mode="signup")
            return
        if department not in DEPARTMENTS:
            self.send_login("Select a valid department.", status=400, mode="signup")
            return
        if not re.fullmatch(r"[0-9]{5}", identity):
            self.send_login(
                "Roll number / Employee ID must contain exactly 5 digits.",
                status=400,
                mode="signup",
            )
            return
        if gender not in ("male", "female"):
            self.send_login("Select a valid gender.", status=400, mode="signup")
            return
        if role not in ("student", "faculty"):
            self.send_login("Select Student or Faculty as the role.", status=400, mode="signup")
            return
        if len(password) < 8 or len(password) > 1024:
            self.send_login(
                "Password must be between 8 and 1024 characters.",
                status=400,
                mode="signup",
            )
            return
        if password != confirm_password:
            self.send_login("Passwords do not match.", status=400, mode="signup")
            return

        try:
            if account_for_email(users_col, email) or account_for_email(admin_col, email):
                self.send_login("An account with this email already exists.", status=409, mode="signup")
                return
            if users_col.find_one({"phone_number": phone_number}):
                self.send_login("An account with this phone number already exists.", status=409, mode="signup")
                return
            if users_col.find_one({"roll_or_employee_id": identity}):
                self.send_login("This Roll Number / Employee ID is already registered.", status=409, mode="signup")
                return

            users_col.insert_one(
                {
                    "name": name,
                    "email": email,
                    "phone_number": phone_number,
                    "department": department,
                    "roll_or_employee_id": identity,
                    "gender": gender,
                    "role": role,
                    "password_hash": make_password_hash(password),
                    "createdAt": datetime.datetime.now(datetime.timezone.utc),
                }
            )
        except PyMongoError:
            print("MongoDB operation failed while creating a user account.", file=sys.stderr)
            self.send_login("Unable to create the account right now. Please try again.", status=503, mode="signup")
            return

        self.send_login(
            "Account created. Log in using your email and password.",
            mode="login",
        )

    def submit_admin_profile(self, form):
        current = get_session(self)
        if not current or current.get("role") != "admin":
            self.send_redirect("/login")
            return
        if self.form_field(form, "form_type") != "admin_profile":
            self.send_admin_dashboard(
                profile_message="Invalid profile form.",
                status=400,
            )
            return

        name = self.form_field(form, "name").strip()
        email = self.form_field(form, "email").strip().lower()
        phone_number = self.form_field(form, "phone_number").strip()

        try:
            account = account_for_email(admin_col, current["email"])
            if not account or str(account.get("role", "")).casefold() != "admin":
                self.send_redirect("/login")
                return

            if not name:
                self.send_admin_dashboard(
                    account=account,
                    profile_message="Name is required.",
                    status=400,
                )
                return
            if len(name) > 120:
                self.send_admin_dashboard(
                    account=account,
                    profile_message="Name must be 120 characters or fewer.",
                    status=400,
                )
                return
            if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
                self.send_admin_dashboard(
                    account=account,
                    profile_message="Enter a valid email address.",
                    status=400,
                )
                return
            if not re.fullmatch(r"[0-9]{10}", phone_number):
                self.send_admin_dashboard(
                    account=account,
                    profile_message="Phone number must contain exactly 10 digits.",
                    status=400,
                )
                return

            matching_user = account_for_email(users_col, email)
            matching_admin = account_for_email(admin_col, email)
            if matching_user or (
                matching_admin and matching_admin["_id"] != account["_id"]
            ):
                self.send_admin_dashboard(
                    account=account,
                    profile_message="An account with this email already exists.",
                    status=409,
                )
                return

            matching_user_phone = users_col.find_one(
                {"phone_number": phone_number}, {"_id": 1}
            )
            matching_admin_phone = admin_col.find_one(
                {"phone_number": phone_number}, {"_id": 1}
            )
            if matching_user_phone or (
                matching_admin_phone
                and matching_admin_phone["_id"] != account["_id"]
            ):
                self.send_admin_dashboard(
                    account=account,
                    profile_message="An account with this phone number already exists.",
                    status=409,
                )
                return

            result = admin_col.update_one(
                {"_id": account["_id"]},
                {
                    "$set": {
                        "name": name,
                        "email": email,
                        "phone_number": phone_number,
                    }
                },
            )
            if result.matched_count != 1:
                self.send_admin_dashboard(
                    profile_message="The admin profile could not be found. Please sign in again.",
                    status=409,
                )
                return
        except PyMongoError:
            print("MongoDB operation failed while updating the admin profile.", file=sys.stderr)
            self.send_html(
                "Unable to update the admin profile right now. Please try again.",
                status=503,
            )
            return

        session_id = get_cookie_session_id(self)
        with sessions_lock:
            active_session = sessions.get(session_id)
            if active_session:
                active_session.update(
                    {"name": name, "email": email, "phone_number": phone_number}
                )
                persist_sessions()

        self.send_redirect("/admin/dashboard")

    def submit_admin_action(self, form):
        current = get_session(self)
        if not current or current.get("role") != "admin":
            self.send_redirect("/login")
            return

        action = self.form_field(form, "action")
        tab = self.form_field(form, "tab")
        if tab not in {
            "problems",
            "bookings",
            "equipment-taken",
            "college-spaces",
            "equipment",
            "users",
        }:
            tab = "problems"

        def finish(notice):
            query_values = {"tab": tab, "notice": notice}
            problem_order = self.form_field(form, "problem_order")
            if tab == "problems" and problem_order in {"new", "upvotes"}:
                query_values["problem_order"] = problem_order
            query = urlencode(query_values)
            self.send_redirect(f"/admin/dashboard?{query}")

        record_id = self.form_field(form, "record_id")
        object_id = None
        if record_id:
            try:
                object_id = ObjectId(record_id)
            except (InvalidId, TypeError):
                finish("The selected record is invalid.")
                return

        try:
            if action in {
                "mark-problem-seen",
                "save-problem-cause",
                "save-problem-solution",
                "save-problem-resolution",
                "admin-confirm-problem-resolution",
            } and object_id:
                issue = issues_col.find_one({"_id": object_id})
                if not issue:
                    finish("This problem could not be found.")
                    return

                workflow = problem_workflows_col.find_one(
                    {"issue_id": object_id}
                ) or {}
                status = problem_status(issue, workflow)
                now = datetime.datetime.now(datetime.timezone.utc)

                if action == "mark-problem-seen":
                    if status != "Pending":
                        finish("Only pending problems can be marked as seen.")
                        return
                    result = issues_col.update_one(
                        {"_id": object_id, **pending_issue_filter()},
                        {"$set": {"status": "Seen", "updatedAt": now}},
                    )
                    if result.matched_count != 1:
                        finish("This problem has already moved to another step.")
                        return
                    problem_workflows_col.update_one(
                        {"issue_id": object_id},
                        {
                            "$set": {
                                "stage": "seen",
                                "seen_at": now,
                                "updated_at": now,
                            },
                            "$setOnInsert": {
                                "issue_id": object_id,
                                "created_at": now,
                            },
                            "$unset": {
                                "admin_confirmation": "",
                                "admin_confirmation_at": "",
                            },
                        },
                        upsert=True,
                    )
                    finish("Problem marked as seen.")
                    return

                if action == "save-problem-cause":
                    cause = self.form_field(form, "cause").strip()
                    if not cause:
                        finish("Describe the cause of the problem.")
                        return
                    if len(cause) > 2000:
                        finish("The cause must be 2000 characters or fewer.")
                        return
                    if status != "Seen":
                        finish("Mark the problem as seen before adding a cause.")
                        return

                    problem_workflows_col.update_one(
                        {"issue_id": object_id},
                        {
                            "$set": {
                                "cause": cause,
                                "cause_updated_at": now,
                                "updated_at": now,
                            },
                            "$setOnInsert": {
                                "issue_id": object_id,
                                "created_at": now,
                            },
                        },
                        upsert=True,
                    )
                    finish("Problem cause saved.")
                    return

                if action == "save-problem-solution":
                    cause = str(workflow.get("cause") or "").strip()
                    if not cause:
                        cause = self.form_field(form, "cause").strip()
                    proposed_solution = self.form_field(
                        form, "proposed_solution"
                    ).strip()
                    if not cause or not proposed_solution:
                        finish("Add both the cause and proposed solution.")
                        return
                    if len(cause) > 2000 or len(proposed_solution) > 2000:
                        finish("Cause and proposed solution must be 2000 characters or fewer.")
                        return
                    if status not in {
                        "Seen",
                        "Solution provided",
                        "Awaiting confirmation",
                        "Work Done",
                    }:
                        finish("Mark the problem as seen before adding a solution.")
                        return

                    workflow_updates = {
                        "$set": {
                            "stage": "resolved" if status == "Work Done" else "solution_provided",
                            "cause": cause,
                            "proposed_solution": proposed_solution,
                            "solution_updated_at": now,
                            "updated_at": now,
                        },
                        "$setOnInsert": {
                            "issue_id": object_id,
                            "created_at": now,
                        },
                    }
                    if status != "Work Done":
                        workflow_updates["$set"]["reporter_response"] = ""
                        workflow_updates["$unset"] = {
                            "resolution": "",
                            "resolution_at": "",
                            "reporter_response_at": "",
                            "admin_confirmation": "",
                            "admin_confirmation_at": "",
                            "confirmation_owner": "",
                        }
                    problem_workflows_col.update_one(
                        {"issue_id": object_id},
                        workflow_updates,
                        upsert=True,
                    )
                    issues_col.update_one(
                        {"_id": object_id, "status": "Awaiting confirmation"},
                        {"$set": {"status": "Seen", "updatedAt": now}},
                    )
                    issues_col.update_one(
                        {"_id": object_id, "status": "Seen"},
                        {"$set": {"status": "Solution provided", "updatedAt": now}},
                    )
                    finish("Cause and proposed solution saved.")
                    return

                if action == "admin-confirm-problem-resolution":
                    answer = self.form_field(form, "answer").strip().casefold()
                    if answer not in {"yes", "no"}:
                        finish("Choose Yes or No to confirm the resolution.")
                        return
                    workflow_stage = workflow.get("stage")
                    confirmation_owner = workflow.get("confirmation_owner")
                    solution_ready = (
                        status in {"Solution provided", "Awaiting confirmation"}
                        and workflow_stage
                        in {"solution_provided", "awaiting_confirmation"}
                        and confirmation_owner in {"admin", "reporter", None}
                    )
                    admin_resolved = (
                        status == "Work Done"
                        and workflow_stage == "resolved"
                        and confirmation_owner in {"admin", "reporter"}
                    )
                    admin_pending = (
                        status == "Pending"
                        and workflow_stage == "reopened"
                        and confirmation_owner in {"admin", "reporter"}
                    )
                    if not solution_ready and not admin_resolved and not admin_pending:
                        finish("This problem is not ready for admin confirmation.")
                        return
                    if not workflow.get("cause") or not workflow.get("proposed_solution"):
                        finish("Add a cause and proposed solution before confirming this problem.")
                        return

                    previous_stage = workflow_stage
                    previous_confirmation_owner = confirmation_owner
                    previous_admin_confirmation = workflow.get("admin_confirmation")
                    previous_admin_confirmation_at = workflow.get("admin_confirmation_at")
                    next_stage = "resolved" if answer == "yes" else "reopened"
                    workflow_result = problem_workflows_col.update_one(
                        {
                            "issue_id": object_id,
                            "stage": previous_stage,
                        },
                        {
                            "$set": {
                                "stage": next_stage,
                                "confirmation_owner": "admin",
                                "admin_confirmation": answer,
                                "admin_confirmation_at": now,
                                "updated_at": now,
                            }
                        },
                    )
                    if workflow_result.matched_count != 1:
                        finish("This problem has already received a confirmation.")
                        return

                    issue_result = issues_col.update_one(
                        {
                            "_id": object_id,
                            "status": {
                                "$in": [
                                    "Solution provided",
                                    "Awaiting confirmation",
                                    "Work Done",
                                    "Pending",
                                ]
                            },
                        },
                        {
                            "$set": {
                                "status": "Work Done" if answer == "yes" else "Pending",
                                "updatedAt": now,
                            }
                        },
                    )
                    if issue_result.matched_count != 1:
                        rollback_set = {
                            "stage": previous_stage,
                            "updated_at": now,
                        }
                        rollback_unset = {}
                        if previous_confirmation_owner is None:
                            rollback_unset["confirmation_owner"] = ""
                        else:
                            rollback_set["confirmation_owner"] = (
                                previous_confirmation_owner
                            )
                        if previous_admin_confirmation is None:
                            rollback_unset["admin_confirmation"] = ""
                        else:
                            rollback_set["admin_confirmation"] = (
                                previous_admin_confirmation
                            )
                        if previous_admin_confirmation_at is None:
                            rollback_unset["admin_confirmation_at"] = ""
                        else:
                            rollback_set["admin_confirmation_at"] = (
                                previous_admin_confirmation_at
                            )
                        rollback = problem_workflows_col.update_one(
                            {
                                "issue_id": object_id,
                                "stage": next_stage,
                                "admin_confirmation": answer,
                            },
                            {
                                "$set": rollback_set,
                                "$unset": rollback_unset,
                            },
                        )
                        if rollback.matched_count != 1:
                            print(
                                "Could not roll back a stale admin problem confirmation.",
                                file=sys.stderr,
                            )
                        finish("This problem changed before the confirmation was saved.")
                        return

                    finish(
                        "Problem marked Work Done."
                        if answer == "yes"
                        else "Problem returned to Pending."
                    )
                    return

                resolution = self.form_field(form, "resolution").strip()
                if not resolution:
                    finish("Describe how the problem was solved.")
                    return
                if len(resolution) > 2000:
                    finish("The resolution must be 2000 characters or fewer.")
                    return
                if (
                    status not in {"Solution provided", "Awaiting confirmation"}
                    or not workflow.get("cause")
                    or not workflow.get("proposed_solution")
                ):
                    finish("Add the cause and proposed solution before marking it solved.")
                    return

                result = issues_col.update_one(
                    {
                        "_id": object_id,
                        "status": {"$in": ["Solution provided", "Awaiting confirmation"]},
                    },
                    {"$set": {"status": "Awaiting confirmation", "updatedAt": now}},
                )
                if result.matched_count != 1:
                    finish("This problem has already moved to another step.")
                    return
                workflow_result = problem_workflows_col.update_one(
                    {
                        "issue_id": object_id,
                        "stage": {"$in": ["solution_provided", "awaiting_confirmation"]},
                    },
                    {
                        "$set": {
                            "stage": "awaiting_confirmation",
                            "resolution": resolution,
                            "resolution_at": now,
                            "confirmation_owner": "admin",
                            "reporter_response": "",
                            "updated_at": now,
                        },
                        "$unset": {"reporter_response_at": ""},
                    },
                )
                if workflow_result.matched_count != 1:
                    rollback = issues_col.update_one(
                        {
                            "_id": object_id,
                            "status": "Awaiting confirmation",
                            "updatedAt": now,
                        },
                        {"$set": {"status": status, "updatedAt": now}},
                    )
                    if rollback.matched_count != 1:
                        print(
                            "Could not roll back a stale problem resolution update.",
                            file=sys.stderr,
                        )
                    finish("This problem changed before the resolution was saved.")
                    return
                finish("Resolution sent to the reporter for confirmation.")
                return

            if action in ("mark-equipment-taken", "mark-equipment-returned") and object_id:
                if action == "mark-equipment-taken":
                    result = equipment_taken_col.update_one(
                        {
                            "_id": object_id,
                            "$or": pending_equipment_status_filter("taken_update"),
                        },
                        {
                            "$set": {
                                "taken_update": "Taken",
                                "taken_at": datetime.datetime.now(datetime.timezone.utc),
                            }
                        },
                    )
                    notice = (
                        "Equipment marked as taken."
                        if result.modified_count
                        else "This equipment record is no longer pending."
                    )
                else:
                    return_date_text = self.form_field(form, "return_date").strip()
                    if not return_date_text:
                        finish("Choose a valid return date.")
                        return
                    try:
                        parsed_return_date = parse_user_date(return_date_text)
                    except ValueError:
                        finish("Enter a valid return date.")
                        return
                    record = equipment_taken_col.find_one(
                        {"_id": object_id},
                        {"date": 1, "taken_update": 1, "return_update": 1},
                    )
                    if not record:
                        finish("This equipment record could not be found.")
                        return
                    if (
                        equipment_status(record.get("taken_update")) != "Taken"
                        or equipment_status(record.get("return_update")) != "Pending"
                    ):
                        finish("This equipment is not waiting to be returned.")
                        return
                    borrow_date = record.get("date")
                    if isinstance(borrow_date, datetime.datetime):
                        borrow_day = (
                            borrow_date.astimezone().date()
                            if borrow_date.tzinfo is not None
                            else borrow_date.date()
                        )
                        if parsed_return_date.date() < borrow_day:
                            finish("Return date cannot be earlier than the request date.")
                            return
                    result = equipment_taken_col.update_one(
                        {
                            "_id": object_id,
                            "taken_update": {
                                "$regex": r"^\s*taken\s*$",
                                "$options": "i",
                            },
                            "$or": pending_equipment_status_filter("return_update"),
                        },
                        {
                            "$set": {
                                "return_update": "Returned",
                                "actual_return_date": parsed_return_date,
                            }
                        },
                    )
                    notice = (
                        "Equipment return date saved."
                        if result.modified_count
                        else "This equipment is not waiting to be returned."
                    )
                finish(notice)
                return

            if action in ("ban-user", "unban-user") and object_id:
                banned = action == "ban-user"
                result = users_col.update_one(
                    {"_id": object_id},
                    {"$set": {"is_banned": banned}},
                )
                if result.matched_count != 1:
                    finish("The selected user could not be found.")
                    return
                if banned:
                    account = users_col.find_one({"_id": object_id}, {"email": 1})
                    if account and account.get("email"):
                        email = account["email"].casefold()
                        with sessions_lock:
                            removed = False
                            for session_id, session in list(sessions.items()):
                                if session.get("email", "").casefold() == email:
                                    sessions.pop(session_id, None)
                                    removed = True
                            if removed:
                                persist_sessions()
                finish("User banned." if banned else "User unbanned.")
                return

            if action == "save-college-space":
                name = self.form_field(form, "name").strip()
                room_number = self.form_field(form, "room_number").strip()
                category = self.form_field(form, "category").strip()
                used_for = self.form_field(form, "used_for").strip()
                categories = SPACE_CATEGORIES.union(
                    str(value)
                    for value in spaces_col.distinct("category")
                    if value is not None
                )
                if not name or not room_number or not category or not used_for:
                    finish("Complete all college space fields.")
                    return
                if len(name) > 120 or len(room_number) > 40 or len(used_for) > 1000:
                    finish("College space details exceed the allowed length.")
                    return
                if category not in categories:
                    finish("Select a valid college space category.")
                    return
                values = {
                    "name": name,
                    "room_number": room_number,
                    "category": category,
                    "used_for": used_for,
                }
                if record_id:
                    result = spaces_col.update_one(
                        {"_id": object_id},
                        {"$set": values},
                    )
                    if result.matched_count != 1:
                        finish("The college space could not be found.")
                        return
                    finish("College space updated.")
                else:
                    spaces_col.insert_one(values)
                    finish("College space added.")
                return

            if action == "delete-college-space" and object_id:
                result = spaces_col.delete_one({"_id": object_id})
                finish(
                    "College space deleted. Related bookings were kept."
                    if result.deleted_count
                    else "The college space could not be found."
                )
                return

            if action == "save-equipment":
                name = self.form_field(form, "name").strip()
                item_code = self.form_field(form, "item_id").strip()
                category = self.form_field(form, "category").strip()
                used_for = self.form_field(form, "used_for").strip()
                categories = EQUIPMENT_CATEGORIES.union(
                    str(value)
                    for value in equipment_col.distinct("category")
                    if value is not None
                )
                if not name or not item_code or not category or not used_for:
                    finish("Complete all equipment fields.")
                    return
                if len(name) > 120 or len(item_code) > 80 or len(used_for) > 1000:
                    finish("Equipment details exceed the allowed length.")
                    return
                if category not in categories:
                    finish("Select a valid equipment category.")
                    return
                duplicate = equipment_col.find_one(
                    {"item_id": item_code},
                    {"_id": 1},
                )
                if duplicate and (not object_id or duplicate["_id"] != object_id):
                    finish("An equipment item already uses that item ID.")
                    return
                values = {
                    "name": name,
                    "item_id": item_code,
                    "category": category,
                    "used_for": used_for,
                }
                if record_id:
                    result = equipment_col.update_one(
                        {"_id": object_id},
                        {"$set": values},
                    )
                    if result.matched_count != 1:
                        finish("The equipment item could not be found.")
                        return
                    finish("Equipment updated.")
                else:
                    equipment_col.insert_one(values)
                    finish("Equipment added.")
                return

            if action == "delete-equipment" and object_id:
                result = equipment_col.delete_one({"_id": object_id})
                finish(
                    "Equipment deleted. Related records were kept."
                    if result.deleted_count
                    else "The equipment item could not be found."
                )
                return
        except PyMongoError:
            print("MongoDB operation failed while processing an admin action.", file=sys.stderr)
            self.send_html(
                "Unable to update dashboard data right now. Please try again.",
                status=503,
            )
            return

        finish("The requested action is invalid.")

    def submit_user_profile(self, form):
        current = get_session(self)
        if not current or current.get("role") not in ("student", "faculty"):
            self.send_redirect("/login")
            return

        query = {
            "tab": self.form_field(form, "return_tab").strip(),
        }
        if query["tab"] not in ("problems", "bookings", "equipment", "upvotes", "about"):
            query["tab"] = "problems"

        def finish(message):
            query["notice"] = message
            self.send_redirect(f"/user/dashboard?{urlencode(query)}")

        if self.form_field(form, "form_type") != "user_profile":
            finish("Invalid profile form.")
            return

        name = self.form_field(form, "name").strip()
        email = self.form_field(form, "email").strip().lower()
        phone_number = self.form_field(form, "phone_number").strip()
        department = self.form_field(form, "department").strip()
        gender = self.form_field(form, "gender").strip().lower()

        try:
            account = account_for_email(users_col, current["email"])
            if (
                not account
                or account.get("is_banned", False)
                or str(account.get("role", "")).casefold() not in ("student", "faculty")
            ):
                remove_session(self)
                self.send_redirect("/login", "Max-Age=0")
                return

            if not name or len(name) > 120:
                finish("Enter a name of 120 characters or fewer.")
                return
            if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
                finish("Enter a valid email address.")
                return
            if not re.fullmatch(r"[0-9]{10}", phone_number):
                finish("Phone number must contain exactly 10 digits.")
                return
            if department not in DEPARTMENTS:
                finish("Select a valid department.")
                return
            if gender not in ("male", "female"):
                finish("Select Male or Female.")
                return

            matching_user = account_for_email(users_col, email)
            if matching_user and matching_user["_id"] != account["_id"]:
                finish("An account with this email already exists.")
                return
            if account_for_email(admin_col, email):
                finish("An account with this email already exists.")
                return

            for collection in (users_col, admin_col):
                matching_phone = collection.find_one(
                    {"phone_number": phone_number}, {"_id": 1}
                )
                if matching_phone and matching_phone["_id"] != account["_id"]:
                    finish("An account with this phone number already exists.")
                    return

            result = users_col.update_one(
                {"_id": account["_id"]},
                {
                    "$set": {
                        "name": name,
                        "email": email,
                        "phone_number": phone_number,
                        "department": department,
                        "gender": gender,
                    }
                },
            )
            if result.matched_count != 1:
                finish("The account could not be updated. Please sign in again.")
                return
        except PyMongoError:
            print("MongoDB operation failed while updating the user profile.", file=sys.stderr)
            finish("Unable to update your profile right now. Please try again.")
            return

        session_id = get_cookie_session_id(self)
        with sessions_lock:
            active_session = sessions.get(session_id)
            if active_session:
                active_session.update(
                    {
                        "name": name,
                        "email": email,
                        "phone_number": phone_number,
                    }
                )
                persist_sessions()
        finish("Profile updated.")

    def submit_user_action(self, form):
        current = get_session(self)
        if not current or current.get("role") not in ("student", "faculty"):
            self.send_redirect("/login")
            return

        try:
            account = account_for_email(users_col, current["email"])
        except PyMongoError:
            print("MongoDB operation failed while loading a user for submission.", file=sys.stderr)
            self.send_html(
                "Unable to submit your request right now. Please try again.",
                status=503,
            )
            return
        if (
            not account
            or account.get("is_banned", False)
            or str(account.get("role", "")).casefold() not in ("student", "faculty")
        ):
            remove_session(self)
            self.send_redirect("/login", "Max-Age=0")
            return

        action = self.form_field(form, "action")
        tab_by_action = {
            "report-problem": "problems",
            "upvote-problem": "upvotes",
            "confirm-problem-resolution": "problems",
            "book-space": "bookings",
            "cancel-space": "bookings",
            "request-equipment": "equipment",
        }
        tab = tab_by_action.get(action)
        if not tab:
            self.send_redirect("/user/dashboard?tab=problems")
            return

        if action == "upvote-problem":
            return_tab = self.form_field(form, "return_tab")
            if return_tab == "upvotes":
                tab = return_tab
        elif action == "cancel-space":
            return_tab = self.form_field(form, "return_tab")
            if return_tab == "bookings":
                tab = return_tab

        redirect_extra = {}

        def finish(notice):
            query = {"tab": tab, "notice": notice}
            query.update(redirect_extra)
            self.send_redirect(f"/user/dashboard?{urlencode(query)}")

        def parse_date(value):
            return parse_user_date(value)

        try:
            if action == "confirm-problem-resolution":
                record_id = self.form_field(form, "record_id").strip()
                answer = self.form_field(form, "answer").strip().casefold()
                if answer not in {"yes", "no"}:
                    finish("Choose Yes or No to confirm the resolution.")
                    return
                try:
                    issue_id = ObjectId(record_id)
                except (InvalidId, TypeError):
                    finish("Choose a valid problem to confirm.")
                    return

                issue = issues_col.find_one(
                    {
                        "_id": issue_id,
                        "registered_by_user_id": account["_id"],
                    }
                )
                workflow = problem_workflows_col.find_one(
                    {"issue_id": issue_id}
                ) or {}
                if (
                    not issue
                    or issue_status(issue.get("status")) != "Awaiting confirmation"
                    or workflow.get("stage") != "awaiting_confirmation"
                    or workflow.get("confirmation_owner") != "reporter"
                ):
                    finish("This problem is waiting for admin confirmation.")
                    return

                now = datetime.datetime.now(datetime.timezone.utc)
                next_stage = "resolved" if answer == "yes" else "reopened"
                workflow_result = problem_workflows_col.update_one(
                    {
                        "issue_id": issue_id,
                        "stage": "awaiting_confirmation",
                    },
                    {
                        "$set": {
                            "stage": next_stage,
                            "reporter_response": answer,
                            "reporter_response_at": now,
                            "updated_at": now,
                        }
                    },
                )
                if workflow_result.matched_count != 1:
                    finish("This problem has already received a response.")
                    return

                issue_result = issues_col.update_one(
                    {
                        "_id": issue_id,
                        "registered_by_user_id": account["_id"],
                        "status": "Awaiting confirmation",
                    },
                    {
                        "$set": {
                            "status": "Work Done" if answer == "yes" else "Pending",
                            "updatedAt": now,
                        }
                    },
                )
                if issue_result.matched_count != 1:
                    rollback = problem_workflows_col.update_one(
                        {
                            "issue_id": issue_id,
                            "stage": next_stage,
                            "reporter_response": answer,
                        },
                        {
                            "$set": {
                                "stage": "awaiting_confirmation",
                                "reporter_response": "",
                                "updated_at": now,
                            },
                            "$unset": {"reporter_response_at": ""},
                        },
                    )
                    if rollback.matched_count != 1:
                        print(
                            "Could not roll back a stale problem confirmation.",
                            file=sys.stderr,
                        )
                    finish("This problem changed before your response was saved.")
                    return

                finish(
                    "Thank you for confirming the fix."
                    if answer == "yes"
                    else "The problem remains pending for follow-up."
                )
                return

            if action == "upvote-problem":
                record_id = self.form_field(form, "record_id").strip()
                try:
                    issue_id = ObjectId(record_id)
                except (InvalidId, TypeError):
                    finish("Choose a valid problem to upvote.")
                    return

                result = issues_col.update_one(
                    {
                        "_id": issue_id,
                        "upvoted_by": {"$ne": account["_id"]},
                        **pending_issue_filter(),
                    },
                    {
                        "$inc": {"upvotes": 1},
                        "$addToSet": {"upvoted_by": account["_id"]},
                        "$set": {
                            "updatedAt": datetime.datetime.now(datetime.timezone.utc)
                        },
                    },
                )
                if result.modified_count:
                    finish("Your upvote was added.")
                    return

                issue = issues_col.find_one(
                    {"_id": issue_id}, {"upvoted_by": 1, "status": 1}
                )
                if not issue:
                    finish("This problem could not be found.")
                elif issue_status(issue.get("status")) != "Pending":
                    finish("Only pending problems can be upvoted.")
                else:
                    finish("You have already upvoted this problem.")
                return

            if action == "report-problem":
                topic_name = self.form_field(form, "topic_name").strip()
                location = self.form_field(form, "location").strip()
                date_text = self.form_field(form, "date").strip()
                event_time = self.form_field(form, "time").strip()
                category = self.form_field(form, "category").strip()
                problem_level = self.form_field(form, "problem_level").strip()
                description = self.form_field(form, "description").strip()
                identity = str(account.get("roll_or_employee_id", ""))
                if not all(
                    (
                        topic_name,
                        location,
                        date_text,
                        event_time,
                        category,
                        problem_level,
                        description,
                    )
                ):
                    finish("Complete all problem report fields.")
                    return
                if len(topic_name) > 160 or len(location) > 200:
                    finish("Problem title or location is too long.")
                    return
                if len(description) > 1000:
                    finish("Problem description must be 1000 characters or fewer.")
                    return
                if category not in ISSUE_CATEGORIES or problem_level not in PROBLEM_LEVELS:
                    finish("Choose a valid problem category and priority.")
                    return
                try:
                    event_time = parse_problem_time(event_time)
                except ValueError:
                    finish("Enter a valid problem time.")
                    return
                if not re.fullmatch(r"[0-9]{5}", identity):
                    finish("Your account is missing a valid student or employee ID.")
                    return
                try:
                    reported_date = parse_date(date_text)
                except ValueError:
                    finish("Enter a valid problem date.")
                    return

                now = datetime.datetime.now(datetime.timezone.utc)
                issues_col.insert_one(
                    {
                        "location": location,
                        "date": reported_date,
                        "time": event_time,
                        "topic_name": topic_name,
                        "description": description,
                        "category": category,
                        "problem_level": problem_level,
                        "registered_by_user_id": account["_id"],
                        "registered_by_role": str(account["role"]).casefold(),
                        "registered_by_roll_or_employee_id": identity,
                        "createdAt": now,
                        "updatedAt": now,
                        "upvotes": 0,
                        "upvoted_by": [],
                        "status": "Pending",
                    }
                )
                finish("Problem report submitted.")
                return

            if action == "cancel-space":
                refresh_expired_space_bookings()
                record_id = self.form_field(form, "record_id").strip()
                try:
                    booking_id = ObjectId(record_id)
                except (InvalidId, TypeError):
                    finish("Choose a valid booking to cancel.")
                    return

                result = bookings_col.update_one(
                    {
                        "_id": booking_id,
                        "booked_by_user_id": account["_id"],
                        "status": "Booked",
                    },
                    {
                        "$set": {
                            "status": "Cancelled",
                            "cancelled_at": datetime.datetime.now(datetime.timezone.utc),
                        }
                    },
                )
                if result.modified_count:
                    finish("Booking cancelled. The room is now available for others.")
                    return

                existing_booking = bookings_col.find_one(
                    {"_id": booking_id, "booked_by_user_id": account["_id"]},
                    {"status": 1},
                )
                if not existing_booking:
                    finish("This booking could not be found.")
                elif str(existing_booking.get("status") or "").casefold() == "used":
                    finish("This booking has already been used and cannot be cancelled.")
                elif str(existing_booking.get("status") or "").casefold() == "cancelled":
                    finish("This booking is already cancelled.")
                else:
                    finish("This booking cannot be cancelled.")
                return

            if action == "book-space":
                refresh_expired_space_bookings()
                space_id_text = self.form_field(form, "college_space_id").strip()
                space_category = self.form_field(form, "space_category").strip()
                date_text = self.form_field(form, "date").strip()
                arrival_time = self.form_field(form, "arrival_time").strip()
                if not space_category:
                    finish("Choose a college space category.")
                    return
                try:
                    space_id = ObjectId(space_id_text)
                except (InvalidId, TypeError):
                    finish("Choose a valid college space.")
                    return
                if not date_text or not arrival_time:
                    finish("Complete all college space booking fields.")
                    return
                slot_times = booking_slot(arrival_time)
                if not slot_times:
                    finish("Choose one of the available arrival times.")
                    return
                arrival_time, departure_time = slot_times
                try:
                    booking_date = parse_date(date_text)
                except ValueError:
                    finish("Enter a valid booking date.")
                    return
                now = datetime.datetime.now().astimezone()
                if booking_date.date() < now.date():
                    finish("A booking date cannot be in the past.")
                    return
                if arrival_time >= departure_time:
                    finish("Departure time must be later than arrival time.")
                    return
                if booking_date.date() == now.date() and arrival_time <= now.strftime("%H:%M"):
                    finish("Choose a future arrival time.")
                    return
                space = spaces_col.find_one(
                    {"_id": space_id},
                    {"_id": 1, "category": 1, "room_number": 1},
                )
                if not space:
                    finish("The selected college space is no longer available.")
                    return
                if space.get("category") != space_category:
                    finish("Choose a room from the selected category.")
                    return

                for existing in bookings_col.find(
                    {
                        "college_space_id": space_id,
                        "date": booking_date,
                        "status": {"$ne": "Cancelled"},
                    },
                    {"arrival_time": 1, "departure_time": 1},
                ):
                    if (
                        existing.get("arrival_time", "") < departure_time
                        and existing.get("departure_time", "") > arrival_time
                    ):
                        finish(
                            f"Room {space.get('room_number')} is already booked "
                            "for this slot. Please select another room or time slot."
                        )
                        return

                bookings_col.insert_one(
                    {
                        "college_space_id": space_id,
                        "booked_by_user_id": account["_id"],
                        "arrival_time": arrival_time,
                        "departure_time": departure_time,
                        "date": booking_date,
                        "status": "Booked",
                    }
                )
                finish("College space booked.")
                return

            equipment_id_text = self.form_field(form, "equipment_id").strip()
            topic_name = self.form_field(form, "topic_name").strip()
            date_text = self.form_field(form, "date").strip()
            arrival_time = self.form_field(form, "arrival_time").strip()
            description = self.form_field(form, "description").strip()
            equipment_category = self.form_field(form, "equipment_category").strip()
            cleaning_confirmed = self.form_field(form, "cleaning_confirmed").strip()
            try:
                equipment_id = ObjectId(equipment_id_text)
            except (InvalidId, TypeError):
                finish("Choose valid equipment.")
                return
            if not all(
                (
                    topic_name,
                    date_text,
                    arrival_time,
                    description,
                    cleaning_confirmed,
                )
            ):
                finish("Complete all equipment request fields.")
                return
            if cleaning_confirmed != "yes":
                finish(
                    "Tick the box to accept that a fine can be applied "
                    "if the equipment is not returned clean."
                )
                return
            if len(topic_name) > 160 or len(description) > 1000:
                finish("Equipment request details exceed the allowed length.")
                return
            slot_times = booking_slot(arrival_time)
            if not slot_times:
                finish("Choose one of the available arrival times.")
                return
            arrival_time, departure_time = slot_times
            try:
                request_date = parse_date(date_text)
            except ValueError:
                finish("Enter a valid equipment request date.")
                return
            return_date = request_date
            now = datetime.datetime.now().astimezone()
            if request_date.date() < now.date():
                finish("An equipment request date cannot be in the past.")
                return
            if request_date.date() == now.date() and arrival_time <= now.strftime("%H:%M"):
                finish("Choose a future equipment collection time.")
                return
            equipment = equipment_col.find_one(
                {"_id": equipment_id}, {"_id": 1, "category": 1, "name": 1}
            )
            if not equipment:
                finish("The selected equipment is no longer available.")
                return
            if equipment.get("category") != equipment_category:
                finish("Choose equipment from the selected category.")
                return
            if equipment_has_overlapping_request(
                equipment_id,
                request_date,
                return_date,
                arrival_time,
                departure_time,
            ):
                finish(
                    f"{equipment.get('name') or 'This item'} is already booked "
                    "for that time. Choose another item or time."
                )
                return

            equipment_taken_col.insert_one(
                {
                    "equipment_id": equipment_id,
                    "registered_by_user_id": account["_id"],
                    "topic_name": topic_name,
                    "date": request_date,
                    "return_date": return_date,
                    "description": description,
                    "time": arrival_time,
                    "departure_time": departure_time,
                    "taken_update": "Pending",
                    "return_update": "Pending",
                    "actual_return_date": None,
                    "cleaning_confirmed": True,
                }
            )
            finish("Equipment request submitted.")
        except PyMongoError:
            print("MongoDB operation failed while submitting user data.", file=sys.stderr)
            finish("Unable to submit your request right now. Please try again.")

    def send_login(self, message="", status=200, mode="login"):
        template = (BASE_DIR / "templates" / "login.html").read_text(
            encoding="utf-8-sig"
        )
        template = (
            template.replace(
                "{{LOGIN_PANEL_STATE}}",
                "hidden" if mode == "signup" else "",
            )
            .replace(
                "{{SIGNUP_PANEL_STATE}}",
                "" if mode == "signup" else "hidden",
            )
            .replace("{{PAGE_ALERT_TEXT}}", html.escape(message or "", quote=True))
        )
        self.send_html(template, status)

    def render_admin_tabs(self, active_tab):
        tabs = (
            (
                "problems",
                "Problems",
                '<path d="M12 3 2.8 20h18.4L12 3Z"></path>'
                '<path d="M12 9v4m0 3h.01"></path>',
            ),
            (
                "bookings",
                "Space bookings",
                '<rect x="3" y="5" width="18" height="16" rx="2"></rect>'
                '<path d="M16 3v4M8 3v4M3 10h18"></path>',
            ),
            (
                "equipment-taken",
                "Equipment taken",
                '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z"></path>'
                '<path d="m4.5 7.5 7.5 4 7.5-4M12 12v9"></path>',
            ),
            (
                "college-spaces",
                "College spaces",
                '<path d="M3 21h18M5 21V5l7-3 7 3v16M9 9h1m4 0h1m-6 4h1m4 0h1m-5 8v-4h4v4"></path>',
            ),
            (
                "equipment",
                "Equipment",
                '<rect x="3" y="7" width="18" height="14" rx="2"></rect>'
                '<path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2m-13 5h18"></path>',
            ),
            (
                "users",
                "Users",
                '<path d="M16 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2m4-10a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm13 10v-2a4 4 0 0 0-3-3.87m-1-12.13a4 4 0 0 1 0 7.75"></path>',
            ),
        )
        links = []
        for key, label, icon in tabs:
            active = key == active_tab
            aria_current = ' aria-current="page"' if active else ""
            links.append(
                f'<a class="dashboard-tab{" active" if active else ""}" '
                f'href="/admin/dashboard?tab={key}"'
                f'{aria_current}>'
                f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
                f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
                f'aria-hidden="true">{icon}</svg><span>{label}</span></a>'
            )
        links.append(
            '<a class="dashboard-logout" href="/admin/logout">'
            '<span>Logout</span></a>'
        )
        return '<nav class="dashboard-tabs" aria-label="Admin sections">' + "".join(links) + "</nav>"

    def render_admin_panel(
        self, tab, notice="", edit_id="", is_new=False, problem_order="new"
    ):
        def display(value, fallback="—"):
            if value is None or value == "":
                value = fallback
            if isinstance(value, datetime.datetime):
                value = value.astimezone().strftime("%d %b %Y, %I:%M %p")
            elif isinstance(value, datetime.date):
                value = value.strftime("%d %b %Y")
            return html.escape(str(value), quote=True)

        def object_id_map(collection, field, documents, projection):
            ids = {
                document.get(field)
                for document in documents
                if isinstance(document.get(field), ObjectId)
            }
            if not ids:
                return {}
            return {
                document["_id"]: document
                for document in collection.find(
                    {"_id": {"$in": list(ids)}},
                    projection,
                )
            }

        def post_form(action, record_id, selected_tab, label, button_class="row-button"):
            problem_order_input = (
                f'<input type="hidden" name="problem_order" value="{display(problem_order)}">'
                if selected_tab == "problems"
                and problem_order in {"new", "upvotes"}
                else ""
            )
            return (
                '<form class="row-action-form" '
                'method="post" action="/admin/action">'
                f'<input type="hidden" name="action" value="{display(action)}">'
                f'<input type="hidden" name="record_id" value="{display(record_id)}">'
                f'<input type="hidden" name="tab" value="{display(selected_tab)}">'
                f"{problem_order_input}"
                f'<button class="{display(button_class)}" type="submit">{display(label)}</button>'
                "</form>"
            )

        def delete_resource_form(action, record_id, selected_tab, resource_label):
            confirmation = (
                f"Delete this {resource_label}? Linked records will be kept."
            )
            return (
                f'<form class="row-action-form" '
                f'onsubmit="return confirm(\'{display(confirmation)}\')" '
                'method="post" action="/admin/action">'
                f'<input type="hidden" name="action" value="{display(action)}">'
                f'<input type="hidden" name="record_id" value="{display(record_id)}">'
                f'<input type="hidden" name="tab" value="{display(selected_tab)}">'
                f'<button class="row-button danger-action" type="submit" '
                f'aria-label="Delete {display(resource_label)}">Delete</button>'
                "</form>"
            )

        def row_card(
            number,
            title,
            subtitle,
            details,
            status="",
            actions="",
            highlighted=False,
            issue_id=None,
            extra_class="",
            filter_status=None,
            filter_category=None,
            extra_content="",
        ):
            status_html = ""
            if status:
                normalized_status = status.casefold()
                status_class = ""
                if normalized_status in {
                    "work done",
                    "returned",
                    "booked",
                    "active",
                } or "returned" in normalized_status:
                    status_class = " status-done"
                elif normalized_status == "seen":
                    status_class = " status-seen"
                elif normalized_status == "solution provided":
                    status_class = " status-solution"
                elif normalized_status == "awaiting confirmation":
                    status_class = " status-awaiting"
                elif normalized_status == "used":
                    status_class = " status-used"
                elif normalized_status == "cancelled":
                    status_class = " status-cancelled"
                issue_status_attr = ' data-issue-status' if issue_id else ""
                status_html = (
                    f'<span class="status-pill{status_class}"{issue_status_attr}>'
                    f"{display(status)}</span>"
                )
            issue_id_attr = (
                f' data-issue-id="{display(issue_id)}"' if issue_id else ""
            )
            filter_attrs = ""
            if filter_status is not None:
                filter_attrs += (
                    f' data-filter-status="{display(filter_status, "")}"'
                )
            if filter_category is not None:
                filter_attrs += (
                    f' data-filter-category="{display(filter_category, "")}"'
                )
            row_classes = "admin-data-row"
            if highlighted:
                row_classes += " community-upvoted"
            if extra_class:
                row_classes += f" {display(extra_class)}"
            is_problem_row = "admin-problem-row" in extra_class.split()
            status_in_actions = is_problem_row or tab in {
                "bookings",
                "equipment-taken",
            }
            title_status_html = "" if status_in_actions else status_html
            action_status_html = status_html if status_in_actions else ""
            return (
                f'<article class="{row_classes}"'
                f"{issue_id_attr}{filter_attrs}>"
                f'<span class="data-row-number">{number}</span>'
                '<div class="data-row-main">'
                f'<div class="data-row-title"><h3>{display(title)}</h3>{title_status_html}</div>'
                f'<p class="data-row-subtitle">{display(subtitle)}</p>'
                f'<div class="data-row-details">{details}</div>'
                "</div>"
                f'<div class="data-row-actions">{actions}{action_status_html}</div>'
                f"{extra_content}"
                "</article>"
            )

        def problem_workflow_form(action, issue_id, fields, submit_label):
            problem_order_input = (
                f'<input type="hidden" name="problem_order" value="{display(problem_order)}">'
                if problem_order in {"new", "upvotes"}
                else ""
            )
            return (
                '<form class="problem-workflow-form" method="post" action="/admin/action">'
                f'<input type="hidden" name="action" value="{display(action)}">'
                f'<input type="hidden" name="record_id" value="{display(issue_id)}">'
                '<input type="hidden" name="tab" value="problems">'
                f"{problem_order_input}{fields}"
                f'<button class="row-button primary-action" type="submit">{display(submit_label)}</button>'
                "</form>"
            )

        def problem_progress_item(
            issue_id,
            number,
            label,
            state,
            popover="",
            form_action="",
            answer="",
            connector_after=False,
            vertical_connector=False,
            extra_content="",
            aria_label="",
        ):
            item_class = f"admin-problem-step {state}"
            if answer:
                item_class += f" has-answer-{answer}"
            button = f'<span class="admin-progress-circle">{number}</span>'
            if label:
                button += f'<span class="admin-progress-name">{display(label)}</span>'
            aria_current = ' aria-current="step"' if state == "is-current" else ""
            aria_label_attribute = (
                f' aria-label="{display(aria_label)}"' if aria_label else ""
            )
            if answer:
                button += f'<span class="admin-progress-answer">{display(answer.title())}</span>'

            if popover:
                trigger = (
                    '<details class="admin-progress-editor">'
                    f'<summary class="admin-progress-button"{aria_current}{aria_label_attribute}>{button}</summary>'
                    f'<div class="admin-progress-popover">{popover}</div></details>'
                )
            elif form_action:
                problem_order_input = (
                    f'<input type="hidden" name="problem_order" value="{display(problem_order)}">'
                    if problem_order in {"new", "upvotes"}
                    else ""
                )
                trigger = (
                    '<form class="admin-progress-action-form" method="post" action="/admin/action">'
                    f'<input type="hidden" name="action" value="{display(form_action)}">'
                    f'<input type="hidden" name="record_id" value="{display(issue_id)}">'
                    '<input type="hidden" name="tab" value="problems">'
                    f"{problem_order_input}"
                    f'<button class="admin-progress-button" type="submit"{aria_current}{aria_label_attribute}>'
                    f"{button}</button></form>"
                )
            else:
                trigger = (
                    f'<button class="admin-progress-button" type="button" disabled{aria_current}{aria_label_attribute}>'
                    f"{button}</button>"
                )

            vertical_connector_markup = ""
            if vertical_connector:
                vertical_connector_markup = '<span class="admin-progress-connector-vertical" aria-hidden="true"></span>'
            if connector_after:
                after_connector = '<span class="admin-progress-connector" aria-hidden="true"></span>'
            else:
                after_connector = ""
            return (
                f'<li class="{item_class}" data-step="{number}">'
                f"{vertical_connector_markup}{trigger}{extra_content}{after_connector}"
                "</li>"
            )

        def problem_progress_markup(steps):
            return (
                '<ol class="admin-problem-progress" aria-label="Problem resolution progress">'
                + "".join(steps)
                + "</ol>"
            )

        def empty_state(message):
            return f'<p class="empty-state">{display(message)}</p>'

        def list_rows(rows, message):
            return (
                f'<div class="admin-data-list">{"".join(rows)}</div>'
                if rows
                else empty_state(message)
            )

        def resource_form(
            action, tab_name, record=None, categories=(), is_open=False, as_dialog=False
        ):
            record = record or {}
            is_edit = bool(record.get("_id"))
            open_attribute = " open" if is_open or is_edit else ""
            record_id = str(record.get("_id", ""))
            selected_category = record.get("category", "")
            options = (
                '<option value="" disabled'
                f'{" selected" if not selected_category else ""}>Choose a category</option>'
            ) + "".join(
                f'<option value="{display(category)}"'
                f'{" selected" if category == selected_category else ""}>'
                f"{display(category)}</option>"
                for category in categories
            )
            if action == "save-college-space":
                fields = (
                    '<label>Name<input name="name" maxlength="120" required '
                    f'value="{display(record.get("name", ""), "")}"></label>'
                    '<label>Room number<input name="room_number" maxlength="40" required '
                    f'value="{display(record.get("room_number", ""), "")}"></label>'
                    f'<label>Category<select name="category" required>{options}</select></label>'
                    '<label class="resource-description">Description<textarea name="used_for" maxlength="1000" required>'
                    f'{display(record.get("used_for", ""), "")}</textarea></label>'
                )
                title = "Edit college space" if is_edit else "Add college space"
            else:
                fields = (
                    '<label>Name<input name="name" maxlength="120" required '
                    f'value="{display(record.get("name", ""), "")}"></label>'
                    '<label>Item ID<input name="item_id" maxlength="80" required '
                    f'value="{display(record.get("item_id", ""), "")}"></label>'
                    f'<label>Category<select name="category" required>{options}</select></label>'
                    '<label class="resource-description">Description<textarea name="used_for" maxlength="1000" required>'
                    f'{display(record.get("used_for", ""), "")}</textarea></label>'
                )
                title = "Edit equipment" if is_edit else "Add equipment"
            form_fields = (
                f'<input type="hidden" name="action" value="{display(action)}">'
                f'<input type="hidden" name="record_id" value="{display(record_id, "")}">'
                f'<input type="hidden" name="tab" value="{display(tab_name)}">'
            )
            if as_dialog:
                dialog_id = f"{tab_name}-dialog"
                dialog_title_id = f"{tab_name}-dialog-title"
                close_button_id = f"close-{tab_name}-dialog"
                return (
                    f'<dialog class="profile-dialog resource-dialog" id="{display(dialog_id)}" '
                    f'aria-labelledby="{display(dialog_title_id)}">'
                    '<form class="resource-form" method="post" action="/admin/action">'
                    f"{form_fields}"
                    f'<h2 id="{display(dialog_title_id)}">{display(title)}</h2>'
                    f"{fields}"
                    '<div class="profile-actions">'
                    f'<button class="profile-cancel" id="{display(close_button_id)}" '
                    'type="button">Cancel</button>'
                    '<button class="profile-save" type="submit">Save</button>'
                    "</div></form></dialog>"
                )
            return (
                f'<details class="resource-editor" id="resource-editor-{display(tab_name)}"{open_attribute}>'
                f"<summary>{display(title)}</summary>"
                '<form class="resource-form" method="post" action="/admin/action">'
                f"{form_fields}"
                f"{fields}"
                '<div class="resource-form-actions">'
                f'<a class="cancel-link" href="/admin/dashboard?tab={display(tab_name)}">Cancel</a>'
                '<button class="row-button primary-action" type="submit">Save</button>'
                "</div></form></details>"
            )

        titles = {
            "problems": (
                "Problems",
                "Choose a problem list order.",
            ),
            "bookings": ("College space bookings", "Booking records and the spaces they refer to."),
            "equipment-taken": ("Equipment taken", "Track equipment collection and returns."),
            "college-spaces": ("College spaces", "Manage rooms and campus spaces."),
            "equipment": ("Equipment", "Manage the equipment inventory."),
            "users": ("Users", "Manage student and faculty account access."),
        }
        title, subtitle = titles[tab]
        if tab == "problems":
            subtitle = (
                "Unresolved problems with community upvotes, highest upvote count first."
                if problem_order == "upvotes"
                else "Newest reported problems appear first by report date and time."
            )
        notice_attr = (
            f' data-dashboard-notice="{display(notice)}"'
            if notice
            else ""
        )
        content = ""
        heading_action = ""
        filter_categories = ()

        if tab == "problems":
            issue_filter = (
                {"$and": [open_issue_filter(), {"upvotes": {"$gt": 0}}]}
                if problem_order == "upvotes"
                else {}
            )
            if problem_order == "new":
                problem_sort = [
                    ("date", -1),
                    ("time", -1),
                    ("createdAt", -1),
                ]
            else:
                problem_sort = [
                    ("upvotes", -1),
                    ("date", -1),
                    ("time", -1),
                    ("createdAt", -1),
                ]
            issues = list(issues_col.find(issue_filter).sort(problem_sort))
            workflows_by_issue = problem_workflows_for(issues)
            reporters = object_id_map(
                users_col,
                "registered_by_user_id",
                issues,
                {"name": 1, "role": 1},
            )
            rows = []
            for number, issue in enumerate(issues, 1):
                workflow = workflows_by_issue.get(issue["_id"], {})
                status = problem_status(issue, workflow)
                reporter = reporters.get(issue.get("registered_by_user_id"), {})
                upvote_count = issue.get("upvotes", 0)
                has_upvotes = isinstance(upvote_count, (int, float)) and upvote_count > 0
                reporter_name = reporter.get("name") or issue.get(
                    "registered_by_roll_or_employee_id"
                )
                reporter_role = reporter.get("role") or issue.get(
                    "registered_by_role"
                )
                details = (
                    '<div class="admin-problem-detail category-row">'
                    '<span class="admin-problem-detail-label">Category :</span>'
                    f'<span>{display(issue.get("category"))}</span></div>'
                    '<div class="admin-problem-detail reporter-row">'
                    '<span class="admin-problem-detail-label">Reported by :</span>'
                    f'<span>{display(reporter_name)}'
                    f'{" · " + display(reporter_role) if reporter_role else ""}</span></div>'
                    '<div class="admin-problem-detail location-row">'
                    '<svg class="admin-problem-location-icon" viewBox="0 0 24 24" aria-hidden="true">'
                    '<path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path>'
                    '<circle cx="12" cy="10" r="3"></circle></svg>'
                    f'<span>{display(issue.get("location") or issue.get("category"))}</span></div>'
                    '<div class="admin-problem-detail priority-row">'
                    '<span class="admin-problem-detail-label">Priority :</span>'
                    f'<span>{display(issue.get("problem_level"))}</span></div>'
                    '<div class="admin-problem-detail date-row">'
                    f'<span>{display(format_problem_date(issue.get("date") or issue.get("createdAt")))}</span></div>'
                    + (
                        '<div class="admin-problem-detail">'
                        '<span class="community-upvote-badge">Community upvoted</span></div>'
                        if has_upvotes
                        else ""
                    )
                )
                actions = (
                    f'<div class="vote-count" aria-label="{display(upvote_count)} upvotes">'
                    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 14 6-6 6 6" '
                    'fill="none" stroke="currentColor" stroke-linecap="round" '
                    'stroke-linejoin="round" stroke-width="2"></path></svg>'
                    f'<strong>{display(upvote_count)}</strong></div>'
                )

                cause = str(workflow.get("cause") or "").strip()
                proposed_solution = str(
                    workflow.get("proposed_solution") or ""
                ).strip()
                resolution = str(workflow.get("resolution") or "").strip()
                admin_confirmation = str(
                    workflow.get("admin_confirmation") or ""
                ).casefold()
                cause_popover = ""
                if status == "Seen":
                    cause_field = (
                        '<label>Cause<textarea name="cause" maxlength="2000" '
                        'rows="3" required>'
                        f'{display(cause, "")}</textarea></label>'
                    )
                    cause_popover = problem_workflow_form(
                        "save-problem-cause",
                        issue["_id"],
                        cause_field,
                        "Save cause",
                    )
                elif cause:
                    cause_popover = (
                        '<p class="admin-progress-saved-value">'
                        f'<strong>Cause</strong>{display(cause)}</p>'
                    )

                solution_popover = ""
                if cause and status in {
                    "Seen",
                    "Solution provided",
                    "Awaiting confirmation",
                    "Work Done",
                }:
                    proposed_solution_field = (
                        '<label>Proposed solution<textarea name="proposed_solution" '
                        'maxlength="2000" rows="3" required>'
                        f'{display(proposed_solution, "")}</textarea></label>'
                    )
                    solution_popover += (
                        '<section class="admin-progress-form-section">'
                        '<h4>Proposed solution</h4>'
                        + problem_workflow_form(
                            "save-problem-solution",
                            issue["_id"],
                            proposed_solution_field,
                            "Save proposed solution",
                        )
                        + "</section>"
                    )
                if status in {"Solution provided", "Awaiting confirmation"}:
                    resolution_field = (
                        '<label>How was it solved?<textarea name="resolution" '
                        'maxlength="2000" rows="3" required>'
                        f'{display(resolution, "")}</textarea></label>'
                    )
                    solution_popover += (
                        '<section class="admin-progress-form-section">'
                        '<h4>Completed solution</h4>'
                        + problem_workflow_form(
                            "save-problem-resolution",
                            issue["_id"],
                            resolution_field,
                            "Save completed solution",
                        )
                        + "</section>"
                    )

                workflow_stage = workflow.get("stage")
                confirmation_owner = workflow.get("confirmation_owner")
                confirmation_is_active = (
                    bool(cause)
                    and bool(proposed_solution)
                    and (
                        (
                            status in {"Solution provided", "Awaiting confirmation"}
                            and workflow_stage
                            in {"solution_provided", "awaiting_confirmation"}
                            and confirmation_owner in {"admin", "reporter", None}
                        )
                        or (
                            status == "Work Done"
                            and workflow_stage == "resolved"
                            and confirmation_owner in {"admin", "reporter"}
                        )
                        or (
                            status == "Pending"
                            and workflow_stage == "reopened"
                            and confirmation_owner in {"admin", "reporter"}
                        )
                    )
                )
                confirmation_state = (
                    "yes"
                    if status == "Work Done" or admin_confirmation == "yes"
                    else "no"
                )
                confirmation_target = (
                    "no" if confirmation_state == "yes" else "yes"
                )
                confirmation_controls = (
                    '<form class="admin-confirmation-control" method="post" '
                    'action="/admin/action">'
                    if confirmation_is_active
                    else '<div class="admin-confirmation-control is-disabled" aria-disabled="true">'
                )
                if confirmation_is_active:
                    confirmation_order_input = (
                        f'<input type="hidden" name="problem_order" value="{display(problem_order)}">'
                        if problem_order in {"new", "upvotes"}
                        else ""
                    )
                    confirmation_controls += (
                        '<input type="hidden" name="action" '
                        'value="admin-confirm-problem-resolution">'
                        f'<input type="hidden" name="record_id" value="{display(issue["_id"])}">'
                        '<input type="hidden" name="tab" value="problems">'
                        f'{confirmation_order_input}'
                        f'<input type="hidden" name="answer" value="{confirmation_target}">'
                    )
                checked_attribute = (
                    " checked" if confirmation_state == "yes" else ""
                )
                disabled_attribute = "" if confirmation_is_active else " disabled"
                confirmation_controls += (
                    '<label class="admin-confirmation-switch">'
                    '<input class="admin-confirmation-toggle" type="checkbox" '
                    'role="switch" aria-label="Mark problem as solved" '
                    f'aria-checked="{str(confirmation_state == "yes").lower()}"'
                    f'{checked_attribute}{disabled_attribute}>'
                    '<span class="admin-confirmation-track">'
                    '<span class="admin-confirmation-label-yes">Yes</span>'
                    '<span class="admin-confirmation-thumb" aria-hidden="true"></span>'
                    '<span class="admin-confirmation-label-no">No</span>'
                    '</span>'
                    '</label>'
                    + ("</form>" if confirmation_is_active else "</div>")
                )

                if status == "Work Done":
                    current_step = 6
                elif (
                    status in {"Solution provided", "Awaiting confirmation"}
                    or (status == "Pending" and workflow_stage == "reopened")
                ):
                    current_step = 5
                elif status == "Seen" and not cause:
                    current_step = 3
                elif status == "Seen":
                    current_step = 4
                else:
                    current_step = 1

                def step_state(step_number):
                    if step_number < current_step:
                        return "is-complete"
                    if step_number == current_step:
                        return "is-current"
                    return "is-upcoming"

                steps = (
                    problem_progress_item(
                        issue["_id"], 1, "Pending", step_state(1),
                        connector_after=True,
                    ),
                    problem_progress_item(
                        issue["_id"], 2, "Seen", step_state(2),
                        form_action=(
                            "mark-problem-seen"
                            if status == "Pending" and workflow_stage != "reopened"
                            else ""
                        ),
                        connector_after=True,
                    ),
                    problem_progress_item(
                        issue["_id"], 3, "Cause", step_state(3),
                        popover=cause_popover if status != "Pending" else "",
                        vertical_connector=True,
                    ),
                    problem_progress_item(
                        issue["_id"], 4, "Solution", step_state(4),
                        popover=solution_popover,
                    ),
                    problem_progress_item(
                        issue["_id"], 5, "", step_state(5),
                        connector_after=True,
                        extra_content=confirmation_controls,
                        aria_label="Step 5: Admin resolution confirmation",
                    ),
                    problem_progress_item(
                        issue["_id"], 6, "Work Done", step_state(6),
                        connector_after=True,
                    ),
                )
                workflow_extra = (
                    '<div class="problem-workflow-content">'
                    f'{problem_progress_markup(steps)}'
                    "</div>"
                )
                rows.append(
                    row_card(
                        number,
                        issue.get("topic_name") or "Campus problem",
                        "",
                        details,
                        status,
                        actions,
                        highlighted=has_upvotes and status != "Work Done",
                        issue_id=issue["_id"],
                        extra_class="admin-problem-row",
                        extra_content=workflow_extra,
                    )
                )
            content = list_rows(
                rows,
                "No unresolved upvoted problems found."
                if problem_order == "upvotes"
                else "No problems have been reported.",
            )

        elif tab == "bookings":
            refresh_expired_space_bookings()
            bookings = list(bookings_col.find({}).sort([("date", -1)]))
            spaces = object_id_map(
                spaces_col,
                "college_space_id",
                bookings,
                {"name": 1, "room_number": 1, "category": 1, "used_for": 1},
            )
            bookers = object_id_map(
                users_col,
                "booked_by_user_id",
                bookings,
                {"name": 1, "email": 1, "role": 1},
            )
            rows = []
            for number, booking in enumerate(bookings, 1):
                space = spaces.get(booking.get("college_space_id"), {})
                booker = bookers.get(booking.get("booked_by_user_id"), {})
                details = (
                    f'<span>Room: {display(space.get("room_number"))}</span>'
                    f'<span>Category: {display(space.get("category"))}</span>'
                    f'<span>Booked by: {display(booker.get("name"))} · '
                    f'{display(booker.get("email"))}</span>'
                    f'<span>Date: {display(booking.get("date"))}</span>'
                    f'<span>Time: {display(format_booking_time(booking.get("arrival_time")))} – '
                    f'{display(format_booking_time(booking.get("departure_time")))}</span>'
                )
                rows.append(
                    row_card(
                        number,
                        space.get("name") or "College space booking",
                        space.get("used_for") or "Space booking",
                        details,
                        booking.get("status") or "Booked",
                        filter_status=str(
                            booking.get("status") or "Booked"
                        ).strip().casefold(),
                    )
                )
            content = list_rows(rows, "No college space bookings found.")

        elif tab == "equipment-taken":
            records = list(equipment_taken_col.find({}).sort([("date", -1)]))
            equipment = object_id_map(
                equipment_col,
                "equipment_id",
                records,
                {"name": 1, "item_id": 1, "category": 1, "used_for": 1},
            )
            borrowers = object_id_map(
                users_col,
                "registered_by_user_id",
                records,
                {"name": 1, "email": 1, "role": 1},
            )
            filter_categories = sorted(
                {
                    str(value).strip()
                    for value in equipment_col.distinct("category")
                    if value is not None and str(value).strip()
                }
            )
            rows = []
            for number, record in enumerate(records, 1):
                item = equipment.get(record.get("equipment_id"), {})
                borrower = borrowers.get(record.get("registered_by_user_id"), {})
                taken_status = equipment_status(record.get("taken_update"))
                return_status = equipment_status(record.get("return_update"))
                if taken_status == "Pending" and return_status == "Pending":
                    filter_status = "both-pending"
                elif taken_status == "Taken" and return_status == "Pending":
                    filter_status = "taken-not-returned"
                elif taken_status == "Taken" and return_status == "Returned":
                    filter_status = "returned"
                else:
                    filter_status = "other"
                details = (
                    f'<span>Equipment: {display(item.get("name"))}</span>'
                    f'<span>Item ID: {display(item.get("item_id"))}</span>'
                    f'<span>Category: {display(item.get("category"))}</span>'
                    f'<span>Requested by: {display(borrower.get("name"))} · '
                    f'{display(borrower.get("email"))}</span>'
                    f'<span>Date / time: {display(record.get("date"))} · '
                    f'{display(record.get("time"))}</span>'
                    f'<span>Expected return: {display(record.get("return_date"))}</span>'
                    f'<span>{display(record.get("description"))}</span>'
                )
                actions = ""
                if taken_status.casefold() == "pending":
                    actions = post_form(
                        "mark-equipment-taken",
                        record["_id"],
                        tab,
                        "Mark taken",
                    )
                elif return_status.casefold() == "pending":
                    today_iso = datetime.datetime.now().astimezone().date().isoformat()
                    borrow_date = record.get("date")
                    borrow_day_iso = ""
                    if isinstance(borrow_date, datetime.datetime):
                        borrow_day = (
                            borrow_date.astimezone().date()
                            if borrow_date.tzinfo is not None
                            else borrow_date.date()
                        )
                        borrow_day_iso = borrow_day.isoformat()
                    elif isinstance(borrow_date, datetime.date):
                        borrow_day_iso = borrow_date.isoformat()
                    min_date_attr = f' min="{borrow_day_iso}"' if borrow_day_iso else ""
                    default_return = (
                        max(today_iso, borrow_day_iso) if borrow_day_iso else today_iso
                    )
                    actions = (
                        '<form class="row-action-form return-date-form" '
                        'method="post" action="/admin/action">'
                        '<input type="hidden" name="action" value="mark-equipment-returned">'
                        f'<input type="hidden" name="record_id" value="{display(record["_id"])}">'
                        f'<input type="hidden" name="tab" value="{display(tab)}">'
                        '<label class="return-date-field">'
                        '<span>Return date</span>'
                        f'<input type="date" name="return_date" value="{default_return}"{min_date_attr} required>'
                        '</label>'
                        '<button class="row-button" type="submit">Update return</button>'
                        "</form>"
                    )
                actual_return = record.get("actual_return_date")
                if actual_return:
                    returned_display = (
                        actual_return.date()
                        if isinstance(actual_return, datetime.datetime)
                        and actual_return.hour == 0
                        and actual_return.minute == 0
                        and actual_return.second == 0
                        else actual_return
                    )
                    details += (
                        f'<span>Returned: {display(returned_display)}</span>'
                    )
                rows.append(
                    row_card(
                        number,
                        record.get("topic_name") or item.get("name") or "Equipment record",
                        item.get("used_for") or record.get("description"),
                        details,
                        f"Taken: {taken_status} · Return: {return_status}",
                        actions,
                        filter_status=filter_status,
                        filter_category=item.get("category") or "",
                    )
                )
            content = list_rows(rows, "No equipment records found.")

        elif tab == "college-spaces":
            categories = sorted(
                SPACE_CATEGORIES.union(
                    str(value)
                    for value in spaces_col.distinct("category")
                    if value is not None
                )
            )
            filter_categories = categories
            edited = None
            if edit_id:
                try:
                    edited = spaces_col.find_one({"_id": ObjectId(edit_id)})
                except (InvalidId, TypeError):
                    notice_attr = ' data-dashboard-notice="The selected space is invalid."'
            if edit_id and not edited:
                notice_attr = ' data-dashboard-notice="The selected space could not be found."'
            spaces = list(spaces_col.find({}).sort([("name", 1)]))
            editor = resource_form(
                "save-college-space",
                tab,
                edited,
                categories,
                is_open=is_new or bool(edit_id),
                as_dialog=True,
            )
            rows = []
            for number, space in enumerate(spaces, 1):
                record_id = str(space["_id"])
                edit_url = "/admin/dashboard?" + urlencode(
                    {"tab": tab, "edit": record_id}
                )
                actions = (
                    f'<a class="row-link" href="{display(edit_url)}">Edit</a>'
                    + delete_resource_form(
                        "delete-college-space",
                        record_id,
                        tab,
                        "college space",
                    )
                )
                details = (
                    f'<span>Room: {display(space.get("room_number"))}</span>'
                    f'<span>Category: {display(space.get("category"))}</span>'
                )
                rows.append(
                    row_card(
                        number,
                        space.get("name"),
                        space.get("used_for"),
                        details,
                        actions=actions,
                        filter_category=space.get("category") or "",
                    )
                )
            add_link = (
                f'<a class="add-button" id="add-college-spaces-button" '
                f'aria-controls="college-spaces-dialog" '
                f'aria-expanded="{str(is_new or bool(edit_id)).lower()}" '
                f'href="/admin/dashboard?tab={tab}&amp;new=1">'
                '<span aria-hidden="true">+</span>Add college space</a>'
            )
            heading_action = add_link
            content = list_rows(rows, "No college spaces found.")

        elif tab == "equipment":
            categories = sorted(
                EQUIPMENT_CATEGORIES.union(
                    str(value)
                    for value in equipment_col.distinct("category")
                    if value is not None
                )
            )
            filter_categories = categories
            edited = None
            if edit_id:
                try:
                    edited = equipment_col.find_one({"_id": ObjectId(edit_id)})
                except (InvalidId, TypeError):
                    notice_attr = ' data-dashboard-notice="The selected equipment item is invalid."'
            if edit_id and not edited:
                notice_attr = ' data-dashboard-notice="The selected equipment item could not be found."'
            inventory = list(equipment_col.find({}).sort([("name", 1)]))
            editor = resource_form(
                "save-equipment",
                tab,
                edited,
                categories,
                is_open=is_new or bool(edit_id),
                as_dialog=True,
            )
            rows = []
            for number, item in enumerate(inventory, 1):
                record_id = str(item["_id"])
                edit_url = "/admin/dashboard?" + urlencode(
                    {"tab": tab, "edit": record_id}
                )
                actions = (
                    f'<a class="row-link" href="{display(edit_url)}">Edit</a>'
                    + delete_resource_form(
                        "delete-equipment",
                        record_id,
                        tab,
                        "equipment item",
                    )
                )
                details = (
                    f'<span>Item ID: {display(item.get("item_id"))}</span>'
                    f'<span>Category: {display(item.get("category"))}</span>'
                )
                rows.append(
                    row_card(
                        number,
                        item.get("name"),
                        item.get("used_for"),
                        details,
                        actions=actions,
                        filter_category=item.get("category") or "",
                    )
                )
            add_link = (
                f'<a class="add-button" id="add-equipment-button" '
                f'aria-controls="equipment-dialog" '
                f'aria-expanded="{str(is_new or bool(edit_id)).lower()}" '
                f'href="/admin/dashboard?tab={tab}&amp;new=1">'
                '<span aria-hidden="true">+</span>Add equipment</a>'
            )
            heading_action = add_link
            content = list_rows(rows, "No equipment found.")

        else:
            users = list(users_col.find({}).sort([("name", 1)]))
            rows = []
            for number, user in enumerate(users, 1):
                banned = bool(user.get("is_banned", False))
                action = "unban-user" if banned else "ban-user"
                button_label = "Unban" if banned else "Ban user"
                button_class = "row-button" if banned else "row-button danger-action"
                actions = post_form(
                    action,
                    user["_id"],
                    tab,
                    button_label,
                    button_class,
                )
                details = (
                    '<span class="admin-user-email">Email: '
                    f'{display(user.get("email"))}</span>'
                    '<span class="admin-user-identity">ID: '
                    f'{display(user.get("roll_or_employee_id"))}</span>'
                    f'<span>Phone: {display(user.get("phone_number"))}</span>'
                    f'<span>Role: {display(user.get("role"))}</span>'
                    f'<span>Department: {display(user.get("department"))}</span>'
                    f'<span>Gender: {display(user.get("gender"))}</span>'
                    f'<span>Joined: {display(user.get("createdAt"))}</span>'
                )
                rows.append(
                    row_card(
                        number,
                        user.get("name"),
                        user.get("email"),
                        details,
                        "Banned" if banned else "Active",
                        actions,
                        extra_class="admin-user-row",
                    )
                )
            content = list_rows(rows, "No users found.")

        problem_filters = ""
        if tab == "problems":
            new_active = " active" if problem_order == "new" else ""
            upvotes_active = " active" if problem_order == "upvotes" else ""
            new_current = ' aria-current="page"' if problem_order == "new" else ""
            upvotes_current = ' aria-current="page"' if problem_order == "upvotes" else ""
            problem_filters = (
                '<div class="problem-sort-controls admin-problem-nav" role="group" aria-label="Problem list">'
                f'<a class="problem-sort-button admin-problem-nav-item{new_active}" '
                f'href="/admin/dashboard?tab=problems&amp;problem_order=new"{new_current}>'
                '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="8" y1="6" x2="21" y2="6"></line>'
                '<line x1="8" y1="12" x2="21" y2="12"></line><line x1="8" y1="18" x2="21" y2="18"></line>'
                '<line x1="3" y1="6" x2="3.01" y2="6"></line><line x1="3" y1="12" x2="3.01" y2="12"></line>'
                '<line x1="3" y1="18" x2="3.01" y2="18"></line></svg><span>All</span></a>'
                f'<a class="problem-sort-button admin-problem-nav-item{upvotes_active}" '
                f'href="/admin/dashboard?tab=problems&amp;problem_order=upvotes"{upvotes_current}>'
                '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3z"></path>'
                '<path d="M7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"></path></svg>'
                '<span>Upvoted</span></a>'
                "</div>"
            )

        if tab == "users":
            heading_tools_content = f"{heading_action}{problem_filters}"
            heading_tools = (
                f'<div class="content-heading-tools">{heading_tools_content}</div>'
                if heading_tools_content
                else ""
            )
            return (
                f'<section class="admin-tab-content"{notice_attr}>'
                '<header class="content-heading"><div>'
                f'<h2>{display(title)}</h2><p>{display(subtitle)}</p></div>'
                f"{heading_tools}</header>{content}</section>"
                f"{editor if tab in {'college-spaces', 'equipment'} else ''}"
            )

        def filter_buttons(group, options):
            option_class = (
                " admin-category-options" if group == "category" else ""
            )
            return (
                f'<div class="admin-filter-options{option_class}" role="group" '
                f'aria-label="{display(group.capitalize())} filters">'
                + "".join(
                    f'<button type="button" class="admin-filter-button" '
                    f'data-admin-filter-button data-admin-filter-group="{display(group)}" '
                    f'data-admin-filter-value="{display(value)}" '
                    f'aria-pressed="{str(index == 0).lower()}">{display(label)}</button>'
                    for index, (label, value) in enumerate(options)
                )
                + "</div>"
            )

        filter_controls = ""
        if tab == "problems":
            filter_controls = (
                f'<nav class="admin-problem-navigation" aria-label="Problem views">{problem_filters}</nav>'
                '<section class="admin-workflow-guide" aria-label="Resolution workflow">'
                "<h3>Resolution steps</h3><ol>"
                "<li>Pending</li><li>Admin marks it seen</li>"
                "<li>Add cause and proposed solution</li>"
                "<li>Describe how it was solved</li>"
                "<li>Reporter confirms Yes or No</li>"
                "</ol></section>"
            )
        elif tab == "bookings":
            filter_controls = (
                '<section class="admin-filter-group"><h3>Booking status</h3>'
                f'{filter_buttons("status", [("All bookings", "all"), ("Booked", "booked"), ("Used", "used"), ("Cancelled", "cancelled")])}'
                "</section>"
            )
        elif tab == "equipment-taken":
            filter_controls = (
                '<section class="admin-filter-group"><h3>Equipment status</h3>'
                f'{filter_buttons("status", [("All records", "all"), ("Both pending", "both-pending"), ("Taken, not returned", "taken-not-returned"), ("Returned", "returned")])}'
                '</section><section class="admin-filter-group">'
                '<h3>Equipment category</h3>'
                f'{filter_buttons("category", [("All categories", "all")] + [(category, category) for category in filter_categories])}'
                "</section>"
            )
        elif tab in {"college-spaces", "equipment"}:
            filter_controls = (
                '<section class="admin-filter-group">'
                '<h3>Category</h3>'
                f'{filter_buttons("category", [("All categories", "all")] + [(category, category) for category in filter_categories])}'
                "</section>"
            )

        results_toolbar = (
            f'<div class="admin-results-toolbar">{heading_action}</div>'
            if heading_action
            else ""
        )
        return (
            f'<section class="admin-tab-content"{notice_attr}>'
            f'<div class="admin-dashboard-layout'
            f'{" admin-problems-layout" if tab == "problems" else " admin-data-sections-layout"}">'
            f'<aside class="admin-filter-sidebar" aria-label="{display(title)} filters">'
            f'<h2>{display(title)}</h2><p>{display(subtitle)}</p>{filter_controls}</aside>'
            '<div class="admin-results-panel">'
            f"{results_toolbar}{content}</div>"
            "</div></section>"
            f"{editor if tab in {'college-spaces', 'equipment'} else ''}"
        )

    def send_admin_dashboard(self, account=None, profile_message="", status=200):
        current = get_session(self)
        if not current or current.get("role") != "admin":
            self.send_redirect("/login")
            return
        query = parse_qs(urlsplit(self.path).query)
        tab = query.get("tab", ["problems"])[0]
        problem_order = query.get("problem_order", ["new"])[0]
        if problem_order not in {"new", "upvotes"}:
            problem_order = "new"
        valid_tabs = {
            "problems",
            "bookings",
            "equipment-taken",
            "college-spaces",
            "equipment",
            "users",
        }
        if tab not in valid_tabs:
            tab = "problems"
        try:
            if account is None:
                account = account_for_email(admin_col, current["email"])
        except PyMongoError:
            print("MongoDB operation failed while loading the admin account.", file=sys.stderr)
            self.send_html(
                "Unable to load the admin account right now. Please try again.",
                status=503,
            )
            return
        if not account or str(account.get("role", "")).casefold() != "admin":
            self.send_redirect("/login")
            return
        try:
            admin_content = self.render_admin_panel(
                tab,
                notice=query.get("notice", [""])[0],
                edit_id=query.get("edit", [""])[0],
                is_new=query.get("new", [""])[0] == "1",
                problem_order=problem_order,
            )
        except PyMongoError:
            print("MongoDB operation failed while loading admin dashboard data.", file=sys.stderr)
            self.send_html(
                "Unable to load the admin dashboard right now. Please try again.",
                status=503,
            )
            return

        template = (BASE_DIR / "templates" / "admin" / "dashboard.html").read_text(
            encoding="utf-8-sig"
        )
        name = str(account.get("name") or account.get("email") or "")
        email = str(account.get("email") or "")
        phone_number = str(account.get("phone_number") or "")
        phone_display = phone_number or "Add phone number"
        body = (
            template.replace("{{ADMIN_NAME}}", html.escape(name, quote=True))
            .replace("{{ADMIN_EMAIL}}", html.escape(email, quote=True))
            .replace("{{ADMIN_PHONE}}", html.escape(phone_display, quote=True))
            .replace("{{ADMIN_PHONE_INPUT}}", html.escape(phone_number, quote=True))
            .replace("{{ADMIN_TABS}}", self.render_admin_tabs(tab))
            .replace("{{ADMIN_CONTENT}}", admin_content)
            .replace("{{PROFILE_MESSAGE}}", html.escape(profile_message or "", quote=True))
            .replace(
                "{{OPEN_PROFILE_DIALOG}}",
                "true" if profile_message else "",
            )
            .replace(
                "{{OPEN_RESOURCE_DIALOG}}",
                f"{tab}-dialog"
                if tab in {"college-spaces", "equipment"}
                and (
                    query.get("new", [""])[0] == "1"
                    or bool(query.get("edit", [""])[0])
                )
                else "",
            )
        )
        self.send_html(body, status)

    def build_user_panel_data(
        self, account, tab, notice="", equipment_category=""
    ):
        def display(value, fallback="\u2014"):
            if value is None or value == "":
                value = fallback
            if isinstance(value, datetime.datetime):
                value = value.astimezone().strftime("%d %b %Y, %I:%M %p")
            elif isinstance(value, datetime.date):
                value = value.strftime("%d %b %Y")
            return str(value)

        def detail(label, value, fallback="\u2014"):
            return {"label": label, "value": display(value, fallback)}

        def record(
            number,
            title,
            subtitle,
            status,
            details,
            upvote=None,
            cancel_booking=None,
            issue_id=None,
            workflow=None,
        ):
            values = {
                "number": number,
                "title": display(title),
                "subtitle": display(subtitle),
                "status": display(status),
                "details": details,
                "upvote": upvote,
                "cancel_booking": cancel_booking,
            }
            if issue_id is not None:
                values["issue_id"] = str(issue_id)
                workflow = workflow or {}
                values["workflow"] = {
                    "stage": workflow.get("stage", "pending"),
                    "cause": display(workflow.get("cause"), ""),
                    "proposed_solution": display(
                        workflow.get("proposed_solution"), ""
                    ),
                    "resolution": display(workflow.get("resolution"), ""),
                    "reporter_response": str(
                        workflow.get("reporter_response") or ""
                    ).casefold(),
                }
            return values

        titles = {
            "problems": ("Problems", "Problems reported from your account."),
            "bookings": ("Space bookings", "Book college spaces and manage your reservations."),
            "equipment": ("Equipment", "Request campus equipment and track returns."),
            "upvotes": ("Upvotes", "Active campus problems ordered by community upvotes."),
            "about": (
                "About CampusDesk",
                "A simple place for students and faculty to get campus help and manage shared resources.",
            ),
        }
        title, subtitle = titles[tab]

        panel = {
            "title": title,
            "subtitle": subtitle,
            "notice": notice,
            "form": None,
            "about": None,
            "records": [],
            "empty_message": "",
        }
        today_local = datetime.datetime.now().astimezone()
        today = today_local.date()
        if tab == "problems":
            panel["form"] = {
                "kind": "problems",
                "button_label": "Add problem",
                "dialog_title": "Report a problem",
                "date": today.isoformat(),
                "time": today_local.strftime("%I:%M %p"),
                "categories": ISSUE_CATEGORIES,
                "levels": PROBLEM_LEVELS,
            }
        elif tab == "bookings":
            spaces_for_form = list(
                spaces_col.find(
                    {},
                    {"name": 1, "room_number": 1, "category": 1},
                ).sort([("category", 1), ("room_number", 1), ("name", 1)])
            )
            booking_categories = sorted(
                SPACE_CATEGORIES.union(
                    str(space.get("category"))
                    for space in spaces_for_form
                    if space.get("category")
                )
            )
            rooms_for_form = [
                {
                    "id": str(space["_id"]),
                    "category": str(space.get("category") or ""),
                    "name": display(space.get("name")),
                    "room_number": display(space.get("room_number")),
                }
                for space in sorted(
                    spaces_for_form,
                    key=lambda space: (
                        int(re.sub(r"\D", "", str(space.get("room_number") or "")) or 0),
                        str(space.get("room_number") or ""),
                        str(space.get("category") or ""),
                        str(space.get("name") or ""),
                    ),
                )
            ]
            default_category = (
                "Seminar Hall"
                if "Seminar Hall" in booking_categories
                else (booking_categories[0] if booking_categories else "")
            )
            category_rooms = [
                room for room in rooms_for_form if room["category"] == default_category
            ]
            default_room = category_rooms[0] if category_rooms else None
            panel["form"] = {
                "kind": "bookings",
                "button_label": "Book space",
                "dialog_title": "Book a college space",
                "categories": booking_categories,
                "rooms": rooms_for_form,
                "default_category": default_category,
                "default_room_id": default_room["id"] if default_room else "",
                "default_room_name": default_room["name"] if default_room else "",
                "date": today.isoformat(),
                "arrival_times": arrival_time_options(),
            }
        elif tab == "equipment":
            inventory = list(
                equipment_col.find(
                    {},
                    {"name": 1, "item_id": 1, "category": 1},
                ).sort([("category", 1), ("name", 1)])
            )
            all_equipment_categories = sorted(
                EQUIPMENT_CATEGORIES.union(
                    str(item.get("category"))
                    for item in inventory
                    if item.get("category")
                )
            )
            default_eq_category = (
                equipment_category
                if equipment_category in all_equipment_categories
                else (
                    "Camera"
                    if "Camera" in all_equipment_categories
                    else (all_equipment_categories[0] if all_equipment_categories else "")
                )
            )
            panel["form"] = {
                "kind": "equipment",
                "button_label": "Book equipment",
                "dialog_title": "Book equipment",
                "categories": all_equipment_categories,
                "default_category": default_eq_category,
                "date": today.isoformat(),
                "arrival_times": arrival_time_options(),
                "items": [
                    {
                        "id": str(item["_id"]),
                        "category": str(item.get("category") or ""),
                        "name": display(item.get("name")),
                        "item_id": display(item.get("item_id")),
                    }
                    for item in inventory
                ],
            }

        if tab == "bookings":
            refresh_expired_space_bookings()

        if tab == "about":
            panel["about"] = {
                "institute": "CampusDesk",
                "institute_meta": (
                    "A campus helpdesk and resource portal for students, faculty, and administrators."
                ),
                "program": "Campus support, made simple",
                "details": [
                    ("Who can use it", "Students and faculty"),
                    ("Get help with", "Campus problems and maintenance requests"),
                    ("Manage resources", "Book spaces and request equipment"),
                    ("Contact support", "Use the administrator's email or mobile number"),
                ],
                "introduction": (
                    "CampusDesk gives students and faculty one clear place to report campus issues, "
                    "follow their status, and highlight problems that need attention. You can also "
                    "reserve available campus spaces, request shared equipment, and contact the "
                    "administrator by email or mobile when you need help. Administrators can review "
                    "requests and keep support and resource information organized."
                ),
                "objectives": [
                    "Report a maintenance issue with its details and check its progress from your account.",
                    "Upvote an existing issue to show that it affects you too and help staff identify priorities.",
                    "Browse and reserve campus spaces, with availability checks to help avoid booking conflicts.",
                    "Request shared equipment and keep track of your equipment reservations and returns.",
                    "Find the administrator's email and mobile number in Contact Us when you need direct assistance.",
                ],
                "modules": [
                    ("Issue reporting", "Send campus problems to the helpdesk and follow their status."),
                    ("Community upvotes", "Highlight common or urgent issues for administrator attention."),
                    ("Space booking", "Check and reserve available campus rooms and facilities."),
                    ("Equipment requests", "Request shared equipment and follow reservation details."),
                    ("Direct support", "Reach the administrator through the displayed email or mobile number."),
                ],
            }
        elif tab == "upvotes":
            sort_order = [("upvotes", -1), ("createdAt", -1)]
            active_issues = list(
                issues_col.find(open_issue_filter()).sort(sort_order)
            )
            workflows_by_issue = problem_workflows_for(active_issues)
            for number, issue in enumerate(active_issues, 1):
                workflow = workflows_by_issue.get(issue["_id"], {})
                has_voted = account["_id"] in (issue.get("upvoted_by") or [])
                upvote_count = issue.get("upvotes", 0)
                panel["records"].append(
                    record(
                        number,
                        issue.get("topic_name") or "Campus problem",
                        issue.get("location") or issue.get("category"),
                        problem_status(issue, workflow),
                        [
                            detail("Category", issue.get("category")),
                            detail("Priority", issue.get("problem_level")),
                            detail("Description", issue.get("description")),
                            detail("Reported", format_problem_date(issue.get("date") or issue.get("createdAt"))),
                        ],
                        {
                            "record_id": str(issue["_id"]),
                            "return_tab": "upvotes",
                            "has_voted": has_voted,
                            "count": upvote_count,
                        },
                        issue_id=issue["_id"],
                        workflow={
                            **workflow,
                            "stage": problem_workflow_stage(issue, workflow),
                        },
                    )
                )
        elif tab == "problems":
            issues = list(
                issues_col.find(
                    {"registered_by_user_id": account["_id"]}
                ).sort([("createdAt", -1), ("date", -1)])
            )
            workflows_by_issue = problem_workflows_for(issues)
            issues.sort(
                key=lambda issue: problem_status(
                    issue, workflows_by_issue.get(issue["_id"], {})
                )
                == "Work Done"
            )
            for number, issue in enumerate(issues, 1):
                workflow = workflows_by_issue.get(issue["_id"], {})
                panel["records"].append(
                    record(
                        number,
                        issue.get("topic_name") or "Campus problem",
                        issue.get("location") or issue.get("category"),
                        problem_status(issue, workflow),
                        [
                            detail("Category", issue.get("category")),
                            detail("Priority", issue.get("problem_level")),
                            detail("Description", issue.get("description")),
                            detail("Reported", format_problem_date(issue.get("date") or issue.get("createdAt"))),
                            detail("Upvotes", issue.get("upvotes", 0), "0"),
                        ],
                        issue_id=issue["_id"],
                        workflow={
                            **workflow,
                            "stage": problem_workflow_stage(issue, workflow),
                        },
                    )
                )
        elif tab == "bookings":
            bookings = list(
                bookings_col.find(
                    {"booked_by_user_id": account["_id"]}
                ).sort([("date", -1)])
            )
            space_ids = {
                booking.get("college_space_id")
                for booking in bookings
                if isinstance(booking.get("college_space_id"), ObjectId)
            }
            spaces = (
                {
                    space["_id"]: space
                    for space in spaces_col.find(
                        {"_id": {"$in": list(space_ids)}},
                        {"name": 1, "room_number": 1, "category": 1, "used_for": 1},
                    )
                }
                if space_ids
                else {}
            )
            for number, booking in enumerate(bookings, 1):
                space = spaces.get(booking.get("college_space_id"), {})
                status = str(booking.get("status") or "Booked")
                cancel_booking = (
                    {"record_id": str(booking["_id"]), "return_tab": "bookings"}
                    if status.casefold() == "booked"
                    else None
                )
                panel["records"].append(
                    record(
                        number,
                        space.get("name") or "College space booking",
                        space.get("used_for") or "Space booking",
                        status,
                        [
                            detail("Room", space.get("room_number")),
                            detail("Category", space.get("category")),
                            detail("Date", format_problem_date(booking.get("date"))),
                            detail(
                                "Time",
                                f"{format_booking_time(booking.get('arrival_time'))} \u2013 "
                                f"{format_booking_time(booking.get('departure_time'))}",
                            ),
                        ],
                        cancel_booking=cancel_booking,
                    )
                )
        elif tab == "equipment":
            records = list(
                equipment_taken_col.find(
                    {"registered_by_user_id": account["_id"]}
                ).sort([("date", -1)])
            )
            equipment_ids = {
                item.get("equipment_id")
                for item in records
                if isinstance(item.get("equipment_id"), ObjectId)
            }
            equipment = (
                {
                    item["_id"]: item
                    for item in equipment_col.find(
                        {"_id": {"$in": list(equipment_ids)}},
                        {"name": 1, "item_id": 1, "category": 1, "used_for": 1},
                    )
                }
                if equipment_ids
                else {}
            )
            for number, item_record in enumerate(records, 1):
                item = equipment.get(item_record.get("equipment_id"), {})
                status = (
                    f"Taken: {equipment_status(item_record.get('taken_update'))} \u00b7 "
                    f"Return: {equipment_status(item_record.get('return_update'))}"
                )
                item_details = [
                    detail("Equipment", item.get("name")),
                    detail("Item ID", item.get("item_id")),
                    detail("Category", item.get("category")),
                    detail(
                        "Date / time",
                        f"{format_problem_date(item_record.get('date'))} \u00b7 "
                        f"{format_booking_time(item_record.get('time'))}"
                        + (
                            f" \u2013 {format_booking_time(item_record.get('departure_time'))}"
                            if item_record.get("departure_time")
                            else ""
                        ),
                    ),
                    detail("Expected return", format_problem_date(item_record.get("return_date"))),
                ]
                if item_record.get("actual_return_date"):
                    item_details.append(
                        detail(
                            "Returned",
                            format_problem_date(item_record.get("actual_return_date")),
                        )
                    )
                panel["records"].append(
                    record(
                        number,
                        item_record.get("topic_name") or item.get("name") or "Equipment request",
                        item.get("used_for") or item_record.get("description"),
                        status,
                        item_details,
                    )
                )

        empty_messages = {
            "upvotes": "No active campus problems to upvote.",
            "problems": "You have not reported any problems yet.",
            "bookings": "You do not have any college space bookings.",
            "equipment": "You do not have any equipment requests.",
            "about": "",
        }
        if not panel["records"] and tab != "about":
            panel["empty_message"] = empty_messages[tab]
        return panel

    def send_user_dashboard(self):
        current = get_session(self)
        if not current or current.get("role") not in ("student", "faculty"):
            self.send_redirect("/login")
            return
        try:
            account = account_for_email(users_col, current["email"])
        except PyMongoError:
            print(
                "MongoDB operation failed while loading the user account.",
                file=sys.stderr,
            )
            self.send_html(
                "Unable to load your account details right now. Please try again.",
                status=503,
            )
            return
        if (
            not account
            or account.get("is_banned", False)
            or str(account.get("role", "")).casefold() not in ("student", "faculty")
        ):
            remove_session(self)
            self.send_redirect("/login", "Max-Age=0")
            return

        query = parse_qs(urlsplit(self.path).query)
        legacy_map = {
            "overview": "problems",
            "show-problems": "upvotes",
            "show-bookings": "bookings",
            "show-equipment": "equipment",
        }
        requested_tab = query.get("tab", ["problems"])[0]
        tab = legacy_map.get(requested_tab, requested_tab)
        if tab not in {"problems", "bookings", "equipment", "upvotes", "about"}:
            tab = "problems"
        show_action_form = (
            query.get("action_form", [""])[0] == tab
            and tab in {"problems", "bookings", "equipment"}
        )
        try:
            equipment_categories = sorted(
                EQUIPMENT_CATEGORIES.union(
                    str(value)
                    for value in equipment_col.distinct("category")
                    if value is not None and str(value).strip()
                )
            )
            equipment_category = query.get("category", [""])[0]
            if equipment_category not in equipment_categories:
                equipment_category = ""
            panel = self.build_user_panel_data(
                account,
                tab,
                notice=query.get("notice", [""])[0],
                equipment_category=equipment_category,
            )
            admin_doc = admin_col.find_one(
                {}, {"name": 1, "email": 1, "phone_number": 1}
            ) or {}
            admin_contact = {
                "name": str(admin_doc.get("name") or "Campus Administrator"),
                "email": str(admin_doc.get("email") or "Not available"),
                "phone": str(admin_doc.get("phone_number") or "Not available"),
            }
        except PyMongoError:
            print("MongoDB operation failed while loading user dashboard data.", file=sys.stderr)
            self.send_html(
                "Unable to load your dashboard data right now. Please try again.",
                status=503,
            )
            return

        name = str(account.get("name") or account.get("email") or "")
        phone_number = str(account.get("phone_number") or "Phone not provided")
        email = str(account.get("email") or "")
        profile = {
            "name": str(account.get("name") or ""),
            "email": str(account.get("email") or ""),
            "phone_number": str(account.get("phone_number") or ""),
            "department": str(account.get("department") or ""),
            "gender": str(account.get("gender") or "").casefold(),
            "identity": str(account.get("roll_or_employee_id") or ""),
            "departments": sorted(DEPARTMENTS),
        }
        user_template = TEMPLATE_ENV.get_template("user/index.html")
        body = user_template.render(
            name=name,
            phone_number=phone_number,
            email=email,
            profile=profile,
            tab=tab,
            equipment_category=equipment_category,
            equipment_categories=equipment_categories,
            admin_contact=admin_contact,
            panel=panel,
            show_action_form=show_action_form,
        )
        self.send_html(body)

    def send_user_first_problem(self):
        current = get_session(self)
        if not current or current.get("role") not in ("student", "faculty"):
            self.send_redirect("/login")
            return
        try:
            account = account_for_email(users_col, current["email"])
        except PyMongoError:
            print("MongoDB operation failed while loading the user account.", file=sys.stderr)
            self.send_html(
                "Unable to load your account details right now. Please try again.",
                status=503,
            )
            return
        if (
            not account
            or account.get("is_banned", False)
            or str(account.get("role", "")).casefold() not in ("student", "faculty")
        ):
            remove_session(self)
            self.send_redirect("/login", "Max-Age=0")
            return

        try:
            panel = self.build_user_panel_data(account, "problems")
        except PyMongoError:
            print(
                "MongoDB operation failed while loading the user's first problem.",
                file=sys.stderr,
            )
            self.send_html(
                "Unable to load your problem right now. Please try again.",
                status=503,
            )
            return

        problem = panel["records"][0] if panel["records"] else None
        problem_summary = {
            "priority": "—",
            "category": "—",
            "reported_date": "—",
            "upvotes": "0",
            "description": "—",
        }
        if problem:
            details_by_label = {
                detail["label"]: detail["value"] for detail in problem["details"]
            }
            problem_summary = {
                "priority": details_by_label.get("Priority", "—"),
                "category": details_by_label.get("Category", "—"),
                "reported_date": details_by_label.get("Reported", "—"),
                "upvotes": details_by_label.get("Upvotes", "0"),
                "description": details_by_label.get("Description", "—"),
            }

        template = TEMPLATE_ENV.get_template("user/first_problem.html")
        body = template.render(
            problem=problem,
            problem_summary=problem_summary,
        )
        self.send_html(body)

    def send_problem_statuses(self):
        query = parse_qs(urlsplit(self.path).query)
        role = query.get("role", [""])[0].casefold()
        if role not in ("admin", "user"):
            self.send_json({"error": "Choose a valid account role."}, 400)
            return

        current = get_session(self, role)
        if not current or current.get("role") not in ("admin", "student", "faculty"):
            self.send_json({"error": "Sign in to check problem statuses."}, 401)
            return

        requested_ids = query.get("ids", [""])[0].split(",")
        requested_ids = [value for value in requested_ids if value]
        if len(requested_ids) > 100:
            self.send_json({"error": "Too many problem statuses requested."}, 400)
            return
        try:
            issue_ids = list({ObjectId(value) for value in requested_ids})
        except (InvalidId, TypeError):
            self.send_json({"error": "A problem identifier is invalid."}, 400)
            return

        if not issue_ids:
            self.send_json({"statuses": {}})
            return

        try:
            if current["role"] == "admin":
                account = account_for_email(admin_col, current["email"])
                if not account or str(account.get("role", "")).casefold() != "admin":
                    self.send_json({"error": "Your admin session has expired."}, 401)
                    return
                issue_filter = {"_id": {"$in": issue_ids}}
            else:
                account = account_for_email(users_col, current["email"])
                if (
                    not account
                    or account.get("is_banned", False)
                    or str(account.get("role", "")).casefold()
                    not in ("student", "faculty")
                ):
                    remove_session(self)
                    self.send_json({"error": "Your session has expired."}, 401)
                    return

                tab = query.get("tab", ["problems"])[0]
                if tab == "problems":
                    issue_filter = {
                        "_id": {"$in": issue_ids},
                        "registered_by_user_id": account["_id"],
                    }
                elif tab == "upvotes":
                    issue_filter = {
                        "_id": {"$in": issue_ids},
                        "$or": [
                            {
                                "status": {
                                    "$regex": (
                                        r"^\s*(pending|seen|solution provided|"
                                        r"awaiting confirmation|work done)\s*$"
                                    ),
                                    "$options": "i",
                                }
                            },
                            {"status": None},
                            {"status": ""},
                        ],
                    }
                else:
                    self.send_json({"error": "This page has no problem statuses."}, 400)
                    return

            statuses = {
                str(issue["_id"]): issue_status(issue.get("status"))
                for issue in issues_col.find(issue_filter, {"status": 1})
            }
            self.send_json({"statuses": statuses})
        except PyMongoError:
            print("MongoDB operation failed while syncing problem statuses.", file=sys.stderr)
            self.send_json(
                {"error": "Unable to update problem statuses right now."}, 503
            )

    def send_equipment_availability(self):
        current = get_session(self)
        if not current or current.get("role") not in ("student", "faculty"):
            self.send_json({"error": "Sign in to check equipment availability."}, 401)
            return

        query = parse_qs(urlsplit(self.path).query)
        try:
            account = account_for_email(users_col, current["email"])
            if (
                not account
                or account.get("is_banned", False)
                or str(account.get("role", "")).casefold() not in ("student", "faculty")
            ):
                remove_session(self)
                self.send_json({"error": "Your session has expired. Please sign in again."}, 401)
                return

            arrival_time = query.get("arrival_time", [""])[0].strip()
            departure_time = query.get("departure_time", [""])[0].strip()
            slot_times = booking_slot(arrival_time) if arrival_time else None
            if slot_times:
                arrival_time, departure_time = slot_times
            try:
                equipment_id = ObjectId(query.get("equipment_id", [""])[0])
                request_date = parse_user_date(query.get("date", [""])[0])
                return_value = query.get("return_date", [""])[0].strip()
                return_date = (
                    parse_user_date(return_value) if return_value else request_date
                )
            except (InvalidId, TypeError, ValueError):
                self.send_json({"error": "Choose a valid equipment item, date, and time."}, 400)
                return
            if return_date < request_date:
                self.send_json({"error": "Return date cannot be before collection date."}, 400)
                return

            equipment = equipment_col.find_one(
                {"_id": equipment_id}, {"_id": 1, "name": 1}
            )
            if not equipment:
                self.send_json({"error": "The selected equipment is no longer available."}, 404)
                return

            available = not equipment_has_overlapping_request(
                equipment_id,
                request_date,
                return_date,
                arrival_time,
                departure_time,
            )
            item_name = str(equipment.get("name") or "This item")
            self.send_json(
                {
                    "available": available,
                    "message": (
                        "Available for this time."
                        if available
                        else f"{item_name} is already booked for this time."
                    ),
                }
            )
        except PyMongoError:
            print("MongoDB operation failed while checking equipment availability.", file=sys.stderr)
            self.send_json(
                {"error": "Unable to check equipment availability right now."}, 503
            )

    def send_file(self, root, relative_path):
        root = root.resolve()
        candidate = (root / unquote(relative_path)).resolve()
        try:
            if os.path.commonpath((str(root), str(candidate))) != str(root):
                self.send_html("Not found", status=404)
                return
        except ValueError:
            self.send_html("Not found", status=404)
            return
        if not candidate.is_file():
            self.send_html("Not found", status=404)
            return

        stat = candidate.stat()
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        suffix = candidate.suffix.casefold()
        content_type = {
            ".css": "text/css",
            ".js": "text/javascript",
        }.get(suffix) or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if suffix in {".avif", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".ico"}:
            cache_control = "public, max-age=604800"
        elif suffix in {".woff", ".woff2", ".ttf"}:
            cache_control = "public, max-age=86400"
        elif suffix in {".css", ".js"}:
            cache_control = "no-cache"
        else:
            cache_control = "no-cache"
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return
        content = candidate.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def send_html(self, body, status=200):
        content = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_session_cookie_clear()
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, payload, status=200):
        content = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_session_cookie_clear()
        self.end_headers()
        self.wfile.write(content)

    def send_session_cookie_clear(self):
        cookie_name = getattr(self, "session_cookie_to_clear", None)
        if cookie_name:
            self.send_header(
                "Set-Cookie",
                f"{cookie_name}=; Max-Age=0; HttpOnly; SameSite=Lax; Path=/",
            )

    def send_redirect(
        self,
        location,
        cookie_attributes=None,
        cookie_name=None,
        cookie_value=None,
        clear_cookie_names=(),
    ):
        self.send_response(302)
        self.send_header("Location", location)
        if cookie_name and cookie_value:
            self.send_header(
                "Set-Cookie", f"{cookie_name}={cookie_value}; {cookie_attributes}"
            )
        elif cookie_attributes:
            cookie_name = (
                cookie_name
                or getattr(self, "session_cookie_to_clear", None)
                or session_cookie_name_for_role(session_role_for_request(self))
                or SESSION_COOKIE
            )
            self.send_header(
                "Set-Cookie",
                f"{cookie_name}=; {cookie_attributes}; HttpOnly; SameSite=Lax; Path=/",
            )
        for clear_cookie_name in clear_cookie_names:
            self.send_header(
                "Set-Cookie",
                f"{clear_cookie_name}=; Max-Age=0; HttpOnly; SameSite=Lax; Path=/",
            )
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format_string, *args):
        print(f"{self.address_string()} - {format_string % args}")


def set_password(collection, email, role_label):
    email = email.strip().lower()
    if not EMAIL_PATTERN.fullmatch(email):
        raise ValueError("Enter a valid email address.")
    account = account_for_email(collection, email)
    if not account:
        raise ValueError(f"No {role_label} account was found for that email.")
    role = str(account.get("role", "")).casefold()
    if role_label == "admin" and role != "admin":
        raise ValueError("That email does not belong to an admin account.")
    if role_label == "user" and role not in ("student", "faculty"):
        raise ValueError("That email does not belong to a student or faculty account.")

    password = getpass("New password (at least 8 characters): ")
    if len(password) < 8 or len(password) > 1024:
        raise ValueError("Password must be between 8 and 1024 characters.")
    if password != getpass("Confirm password: "):
        raise ValueError("Passwords do not match.")

    collection.update_one(
        {"_id": account["_id"]},
        {
            "$set": {"password_hash": make_password_hash(password)},
            "$unset": {"password": ""},
        },
    )
    print(f"{role_label.title()} password updated.")


def seed_demo_users():
    rng = random.SystemRandom()
    first_names = [
        "Aarav", "Aditi", "Anaya", "Arjun", "Diya", "Ishaan", "Kavya", "Krish",
        "Meera", "Mira", "Neel", "Nisha", "Rohan", "Saanvi", "Samar", "Tara",
        "Vihaan", "Yash", "Zoya", "Dev",
    ]
    surnames = [
        "Sample", "Demo", "Test", "Campus", "Student", "Faculty", "Example",
        "College", "Practice", "Fiction",
    ]
    departments = sorted(DEPARTMENTS - {"other"})
    existing_emails = {
        str(document.get("email", "")).casefold()
        for document in users_col.find({}, {"email": 1})
    }
    now = datetime.datetime.now(datetime.timezone.utc)
    records = []

    for role, prefix, id_start, phone_start in (
        ("student", "student", 10000, 0),
        ("faculty", "faculty", 20000, 20),
    ):
        for index in range(1, 21):
            email = f"{prefix}{index:02d}@example.test"
            if email.casefold() in existing_emails:
                continue
            serial = phone_start + index
            records.append(
                {
                    "name": f"{rng.choice(first_names)} {rng.choice(surnames)} {index:02d}",
                    "email": email,
                    "phone_number": f"000000{serial:04d}",
                    "department": rng.choice(departments),
                    "roll_or_employee_id": f"{id_start + index:05d}",
                    "gender": rng.choice(("male", "female")),
                    "role": role,
                    "password_hash": make_password_hash(DEMO_PASSWORD),
                    "createdAt": now,
                }
            )

    if records:
        users_col.insert_many(records)
    print(f"Inserted {len(records)} sample users.")
    print("Sample emails: student01@example.test through student20@example.test")
    print("               faculty01@example.test through faculty20@example.test")
    print("Demo password for all sample users:", DEMO_PASSWORD)


def main():
    parser = argparse.ArgumentParser(description="CampusDesk Python web server")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--set-admin-password",
        metavar="EMAIL",
        help="set or change an admin password and exit",
    )
    actions.add_argument(
        "--set-user-password",
        metavar="EMAIL",
        help="admin-assisted reset of a student/faculty password and exit",
    )
    actions.add_argument(
        "--seed-demo-users",
        action="store_true",
        help="insert 20 sample students and 20 sample faculty accounts",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument(
        "--no-reload",
        action="store_true",
        help="run without the development file-change auto-reloader",
    )
    args = parser.parse_args()

    try:
        if args.set_admin_password:
            set_password(admin_col, args.set_admin_password, "admin")
            return 0
        if args.set_user_password:
            set_password(users_col, args.set_user_password, "user")
            return 0
        if args.seed_demo_users:
            seed_demo_users()
            return 0
    except (ValueError, PyMongoError) as error:
        print(f"Command failed: {error}", file=sys.stderr)
        return 1

    server = ThreadingHTTPServer((args.host, args.port), CampusDeskHandler)
    print(f"CampusDesk is running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping CampusDesk.")
    finally:
        server.server_close()
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
