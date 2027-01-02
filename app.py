# region 01. Imports and application setup
import glob  # For finding files in the filesystem (e.g., avatars)
import os
import re
import secrets  # For generating random OTP codes
import smtplib
import sqlite3
import threading  # For background tasks like reminders
import time
from datetime import (
    datetime,
    timedelta,
    timezone,
)  # For timezone-aware datetime handling
from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,  # 	渲染 HTML Template, 显示 Dashboard
    request,
    session,
    url_for,
)
from flask_socketio import SocketIO, join_room
from werkzeug.security import check_password_hash, generate_password_hash

from chatbot.assistant import reply_to

_APP_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(_APP_DIR, ".env"))
except ImportError:
    pass

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or os.environ.get(
    "SECRET_KEY", "dev-mock-secret-change-in-production"
)

# Real-time layer (owner + sitter): WebSocket / polling; threading mode works with Flask dev server.
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

KL_TZ = ZoneInfo("Asia/Kuala_Lumpur")

# endregion


# region 02. Database connection
DATABASE = os.path.join(_APP_DIR, "PawHub.db")


# SQLite connection helper: returns a new connection with row_factory set to sqlite3.Row
def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.execute("PRAGMA foreign_keys = ON")

    conn.row_factory = sqlite3.Row
    return conn


# endregion


# region 03. Real-time notifications and Socket.IO
# --- Real-time notifications (Flask-SocketIO + SQLite `notifications` table) ---


# Define a Socket.IO room for each user (owner or sitter) to receive notifications.
def notification_user_room(user_id: int) -> str:
    """One Socket.IO room per recipient: user_<id> (owner or sitter)."""
    return f"user_{int(user_id)}"


def _notification_title_fallback(notif_type, message):
    """Short headline shown in the notification list (derived from notif_type only)."""
    nt = (notif_type or "info").strip().lower()
    if nt == "success":
        return "Good News"
    if nt == "warning":
        return "Reminder"
    if nt == "danger":
        return "Important"
    return "Update"


# 只需要调用 create_notification(user_id, message, notif_type) 即可发送通知给指定用户


def create_notification(user_id, message, notif_type="info"):
    """
    Core helper: save a row for the recipient, then emit `new_notification` to their room.

    `notif_type` is stored in DB column notif_type (info / success / warning / danger).
    List UI title is always derived from type (Good News, Reminder, …).
    """
    if user_id is None:
        return None
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    nt = (notif_type or "info").strip().lower()
    if nt not in ("info", "success", "warning", "danger"):
        nt = "info"
    headline = _notification_title_fallback(nt, message)
    new_id = None
    created = "—"
    ts_row = {"iso": "", "labelKl": ""}
    conn = get_db()
    try:
        cur = conn.execute(
            """
            INSERT INTO notifications (user_id, title, message, notif_type)
            VALUES (?, ?, ?, ?)
            """,
            (uid, None, message, nt),
        )
        new_id = cur.lastrowid
        conn.commit()
        row = conn.execute(
            "SELECT created_at FROM notifications WHERE notification_id = ?",
            (new_id,),
        ).fetchone()
        ts_row = _utc_ts_bundle_for_display(row["created_at"] if row else None)
        created = ts_row["labelKl"] or "—"
    finally:
        conn.close()

    payload = {
        "notification_id": new_id,
        "title": headline,
        "message": message,
        "type": nt,
        "notif_type": nt,
        "is_read": 0,
        "created_at": created,
        "created_at_iso": ts_row["iso"],
    }
    # emit means send event to the room for this user (owner or sitter)
    socketio.emit("new_notification", payload, room=notification_user_room(uid))
    return new_id


@socketio.on("connect")
def _socket_on_connect():
    """Client opened a real-time connection (no room yet until `join`)."""
    print(f"[notifications] socket connect sid={request.sid}")


# received user id from pawhub_socket.js, "join"
@socketio.on("join")
def _socket_on_join(data):
    """Client emits { user_id }; must match logged-in session, then join user_<id>."""
    body = data or {}
    try:
        rid = int(body.get("user_id") or 0)
    except (TypeError, ValueError):
        return
    logged = session.get("user_id")
    try:
        logged_int = int(logged) if logged is not None else None
    except (TypeError, ValueError):
        logged_int = None
    if not logged_int or logged_int != rid:
        print(f"[notifications] join rejected sid={request.sid} rid={rid}")
        return
    join_room(notification_user_room(rid))
    print(f"[notifications] sid={request.sid} joined room user_{rid}")


def count_unread_notifications(user_id):
    if not user_id:
        return 0

    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS c FROM notifications
            WHERE user_id = ? AND is_read = 0
            """,
            (int(user_id),),
        ).fetchone()
        return int(row["c"]) if row else 0
    finally:
        conn.close()


# endregion


# region 04. Database schema migrations
def _migrate_users_email_otp_columns(conn):
    """Add email verification + OTP columns to existing SQLite DBs."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users' LIMIT 1"
    ).fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
    changed = False
    if "email_verified" not in cols:
        conn.execute(
            "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 1"
        )
        changed = True
    if "otp_code_hash" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN otp_code_hash TEXT")
        changed = True
    if "otp_expires_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN otp_expires_at TEXT")
        changed = True
    if "otp_last_sent_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN otp_last_sent_at TEXT")
        changed = True
    if "pwd_reset_otp_hash" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN pwd_reset_otp_hash TEXT")
        changed = True
    if "pwd_reset_otp_expires_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN pwd_reset_otp_expires_at TEXT")
        changed = True
    if "pwd_reset_otp_sent_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN pwd_reset_otp_sent_at TEXT")
        changed = True
    if "avatar_filename" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN avatar_filename TEXT")
        changed = True
    return changed


def _migrate_applications_applicant_age(conn):
    """Add per-application age for sitter apply form (existing rows may stay NULL)."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='applications' LIMIT 1"
    ).fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(applications)")}
    if "applicant_age" in cols:
        return False
    conn.execute(
        "ALTER TABLE applications ADD COLUMN applicant_age INTEGER CHECK ("
        "applicant_age IS NULL OR (applicant_age >= 1 AND applicant_age <= 120))"
    )
    return True


def ensure_users_email_otp_schema():
    conn = get_db()
    try:
        if _migrate_users_email_otp_columns(conn):
            conn.commit()
    finally:
        conn.close()


def ensure_applications_applicant_age_schema():
    conn = get_db()
    try:
        if _migrate_applications_applicant_age(conn):
            conn.commit()
    finally:
        conn.close()


def ensure_services_taxi_addresses_schema():
    conn = get_db()
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(services)")}
        if cols:
            for column in ("pickup_address", "destination_address"):
                if column not in cols:
                    conn.execute(f"ALTER TABLE services ADD COLUMN {column} TEXT")
            conn.commit()
    finally:
        conn.close()


def _migrate_services_booking_reminder_column(conn):
    """Add booking_reminder_sent for one-day-before reminders (matches init_db fresh installs)."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='services' LIMIT 1"
    ).fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(services)")}
    if "booking_reminder_sent" in cols:
        return False
    conn.execute(
        "ALTER TABLE services ADD COLUMN booking_reminder_sent INTEGER NOT NULL DEFAULT 0"
    )
    return True


def ensure_services_booking_reminder_schema():
    conn = get_db()
    try:
        if _migrate_services_booking_reminder_column(conn):
            conn.commit()
    finally:
        conn.close()


def _migrate_services_service_end_reminder_column(conn):
    """Add service_end_reminder_sent so owners get one nudge after the booked slot ends."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='services' LIMIT 1"
    ).fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(services)")}
    if "service_end_reminder_sent" in cols:
        return False
    conn.execute(
        "ALTER TABLE services ADD COLUMN service_end_reminder_sent INTEGER NOT NULL DEFAULT 0"
    )
    return True


def ensure_services_end_reminder_schema():
    conn = get_db()
    try:
        if _migrate_services_service_end_reminder_column(conn):
            conn.commit()
    finally:
        conn.close()


def _migrate_notifications_title_column(conn):
    """Add optional headline column for in-app notification cards."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notifications' LIMIT 1"
    ).fetchone():
        return False
    cols = {row[1] for row in conn.execute("PRAGMA table_info(notifications)")}
    if "title" in cols:
        return False
    conn.execute("ALTER TABLE notifications ADD COLUMN title TEXT")
    return True


def ensure_notifications_title_schema():
    conn = get_db()
    try:
        if _migrate_notifications_title_column(conn):
            conn.commit()
    finally:
        conn.close()


def _fix_legacy_application_not_selected_notifications(conn):
    """
    Fix notification rows created before copy / notif_type changes: remove the word
    'listing' from the not-selected sentence and use info (Update headline) instead of
    warning (Reminder). Idempotent.
    """
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notifications' LIMIT 1"
    ).fetchone():
        return False
    changed = False
    cur = conn.execute(
        """
        UPDATE notifications
        SET message = REPLACE(message, ' listing was not selected.', ' was not selected.')
        WHERE message LIKE '% listing was not selected.'
        """
    )
    if cur.rowcount:
        changed = True
    cur2 = conn.execute(
        """
        UPDATE notifications
        SET notif_type = 'info'
        WHERE lower(COALESCE(message, '')) LIKE '%your application for%'
          AND lower(COALESCE(message, '')) LIKE '%was not selected%'
          AND lower(COALESCE(notif_type, '')) = 'warning'
        """
    )
    if cur2.rowcount:
        changed = True
    return changed


def ensure_notifications_legacy_application_fix():
    conn = get_db()
    try:
        if _fix_legacy_application_not_selected_notifications(conn):
            conn.commit()
    finally:
        conn.close()


ensure_users_email_otp_schema()
ensure_applications_applicant_age_schema()
ensure_services_booking_reminder_schema()
ensure_services_taxi_addresses_schema()
ensure_services_end_reminder_schema()
ensure_notifications_title_schema()
ensure_notifications_legacy_application_fix()

# endregion


# region 05. User lookup, authentication and role permissions
def get_user_by_email(email):
    if not email:
        return None
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT user_id, username, role, email, password, is_suspended,
                   email_verified, otp_code_hash, otp_expires_at, otp_last_sent_at,
                   pwd_reset_otp_hash, pwd_reset_otp_expires_at, pwd_reset_otp_sent_at,
                   avatar_filename
            FROM users
            WHERE lower(trim(email)) = ?
            """,
            (email.strip().lower(),),
        ).fetchone()
        return row
    finally:
        conn.close()


def get_user_by_id(user_id):
    if not user_id:
        return None
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    conn = get_db()
    try:
        return conn.execute(
            """
            SELECT user_id, username, role, email, password, is_suspended,
                   email_verified, otp_code_hash, otp_expires_at, otp_last_sent_at,
                   pwd_reset_otp_hash, pwd_reset_otp_expires_at, pwd_reset_otp_sent_at,
                   avatar_filename
            FROM users
            WHERE user_id = ?
            """,
            (uid,),
        ).fetchone()
    finally:
        conn.close()


# 4 sets of endpoints: public, owner-only, sitter-only, admin-only. Used in @app.before_request.
PUBLIC_ENDPOINTS = frozenset(
    {
        "index",
        "login",
        "logout",
        "signup",
        "verify_email",
        "verify_email_resend",
        "forgot_password",
        "forgot_password_verify",
        "forgot_password_resend",
        "forgot_password_new",
    }
)
OWNER_ONLY = frozenset(
    {
        "owner_dashboard",
        "owner_services",
        "owner_applications",
        "create_service",
        "owner_service_complete",
        "owner_service_review",
        "owner_service_delete",
        "owner_service_patch_desc",
        "owner_application_approve",
        "owner_application_reject",
    }
)
SITTER_ONLY = frozenset(
    {
        "sitter_dashboard",
        "sitter_services",
        "sitter_applications",
        "sitter_apply_service",
    }
)
ADMIN_ONLY = frozenset(
    {
        "admin_dashboard",
        "admin_users",
        "admin_user_suspend",
        "admin_user_unsuspend",
        "admin_applications",
        "admin_application_delete",
        "admin_analytics",
    }
)


def _safe_next_url(target):
    if not target or not isinstance(target, str):
        return None
    if not target.startswith("/") or target.startswith("//"):
        return None
    parsed = urlparse(target)
    if parsed.netloc:
        return None
    return target


# Condition of Password Creation
def is_strong_password(password):
    # This function checks whether a password is strong enough before saving it.
    # It enforces four rules: minimum length, uppercase, lowercase, number, and symbol.
    # Returns (True, "") if the password passes, or (False, error_message) if it fails.

    requirements = (
        "Password must be at least 8 characters long and include an uppercase "
        "letter, a lowercase letter, a number, and a symbol."
    )

    if (
        len(password) < 8  # Must be at least 8 characters long
        or not re.search(
            r"[A-Z]", password
        )  # Must contain at least one UPPERCASE letter (e.g. A-Z)
        or not re.search(
            r"[a-z]", password
        )  # Must contain at least one lowercase letter (e.g. a-z)
        or not re.search(r"\d", password)  # Must contain at least one number (0-9)
        or not re.search(
            r"[^\w\s]", password
        )  # Must contain at least one symbol (e.g. @, !, #)
    ):
        return (
            False,
            requirements,
        )  # Password failed at least one rule — return the error message

    return True, ""  # Password passed all rules — return True with no error


@app.context_processor
# inject_auth() 将这些变量提供给 Jinja Template，用来控制不同角色看到的界面。
# 控制 Frontend 显示
def inject_auth():
    role = session.get("role")
    uid = session.get("user_id")
    header_avatar_url = url_for("static", filename="images/avatar-placeholder.svg")
    if role:
        header_avatar_url = _avatar_url_for_storage(session.get("avatar_filename"))
    unread = 0
    if uid and role in ("owner", "sitter"):
        unread = count_unread_notifications(uid)
    return {
        "is_owner": role == "owner",
        "is_sitter": role == "sitter",
        "is_admin": role == "admin",
        "logged_in": bool(role),
        "header_avatar_url": header_avatar_url,
        "notification_unread_count": unread,
        "account_role_label": (
            "Administrator"
            if role == "admin"
            else (
                "Pet Sitter"
                if role == "sitter"
                else "Pet Owner" if role == "owner" else ""
            )
        ),
    }


# Permission Gate: Before every request, check if the user is allowed to access the endpoint.
# 控制 Backend 访问权限
@app.before_request
def mock_auth_gate():
    ep = request.endpoint
    if ep is None or ep == "static":
        return
    if ep in PUBLIC_ENDPOINTS:
        return
    role = session.get("role")
    if not role:
        return redirect(url_for("login", next=request.path))
    if ep in OWNER_ONLY and role != "owner":
        if role == "sitter":
            return redirect(url_for("index"))
        if role == "admin":
            return redirect(url_for("index"))
        return redirect(url_for("login"))
    if ep in SITTER_ONLY and role != "sitter":
        if role == "owner":
            return redirect(url_for("index"))
        if role == "admin":
            return redirect(url_for("index"))
        return redirect(url_for("login"))
    if ep in ADMIN_ONLY and role != "admin":
        if role == "owner":
            return redirect(url_for("index"))
        if role == "sitter":
            return redirect(url_for("index"))
        return redirect(url_for("login"))


# endregion


# region 06. Owner dashboard and shared daily bookings
# Owner dashboard donut: completed jobs only (owner marked service complete).
OWNER_DASHBOARD_SERVICE_TYPES = (
    "Pet Day Care",
    "Pet Sitting",
    "Pet Training",
    "Pet Taxi",
    "Dog Walking",
)


def fetch_owner_dashboard_stats(user_id):
    """Counts from DB for the logged-in owner (new users → zeros / empty)."""
    if not user_id:
        return {
            "totalServices": 0,
            "joinedDays": 1,
            "applicationStatus": {"pending": 0, "approved": 0, "rejected": 0},
            "serviceTypes": [
                {"label": t, "value": 0} for t in OWNER_DASHBOARD_SERVICE_TYPES
            ],
        }
    conn = get_db()
    try:
        total_services = conn.execute(
            "SELECT COUNT(*) AS c FROM services WHERE owner_id = ?",
            (user_id,),
        ).fetchone()["c"]

        created_row = conn.execute(
            "SELECT created_at FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        joined_days = _joined_days_since_registration(
            created_row["created_at"] if created_row else None
        )

        # Count applications by status for the owner dashboard chart.
        # Bar chart shows all applications for the owner's services, grouped by status.
        app_status = {"pending": 0, "approved": 0, "rejected": 0}
        for row in conn.execute(
            """
            SELECT a.status AS st, COUNT(*) AS c
            FROM applications a
            INNER JOIN services s ON a.service_id = s.service_id
            WHERE s.owner_id = ?
            GROUP BY a.status
            """,
            (user_id,),
        ):
            key = (row["st"] or "").lower()
            if key in app_status:
                app_status[key] = int(row["c"])  # convert to int for JSON serialization

        # Count completed jobs by service type for the owner dashboard chart.
        # For Donut chart, we only count services that are marked as "completed" by the owner.
        counts_by_type = {}
        for row in conn.execute(
            """
            SELECT service_type AS st, COUNT(*) AS c
            FROM services
            WHERE owner_id = ? AND lower(status) = 'completed'
            GROUP BY service_type
            """,
            (user_id,),
        ):
            counts_by_type[row["st"]] = int(row["c"])

        service_types = [
            {
                "label": name,
                "value": counts_by_type.get(name, 0),
            }  # if name not in counts_by_type, default to 0, Empty Data Handling
            for name in OWNER_DASHBOARD_SERVICE_TYPES
        ]

        return {
            "totalServices": int(total_services),
            "joinedDays": joined_days,
            "applicationStatus": app_status,
            "serviceTypes": service_types,
        }
    finally:
        conn.close()


def get_owner_dashboard_context():
    uid = session.get("user_id")
    user_display_name = session.get("display_name") or "Member"
    stats = fetch_owner_dashboard_stats(uid)
    today = datetime.now(KL_TZ).date()
    return {
        "user_display_name": user_display_name,
        "owner_dashboard_payload": stats,
        "daily_bookings": fetch_daily_bookings(uid, today, role="owner"),
        "daily_booking_date": today.strftime("%A, %d %B %Y"),
        "booking_role": "owner",
    }


def fetch_daily_bookings(user_id, today, role):
    """Confirmed assignments overlapping a Kuala Lumpur calendar day."""
    if role not in ("owner", "sitter"):
        raise ValueError("Unsupported booking role")
    if not user_id:
        return []
    user_column = "s.owner_id" if role == "owner" else "s.approved_sitter_id"
    day_start = datetime.combine(today, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    conn = get_db()
    try:
        rows = conn.execute(
            f"""
            SELECT s.*, u.username AS owner_name, sitter.username AS sitter_name
            FROM services s
            JOIN users u ON u.user_id = s.owner_id
            JOIN users sitter ON sitter.user_id = s.approved_sitter_id
            WHERE {user_column} = ?
              AND lower(s.status) IN ('approved', 'ongoing')
              AND s.service_date <= ?
            """,
            (user_id, today.isoformat()),
        ).fetchall()
    finally:
        conn.close()
    bookings = []
    # Time Overlap Algorithm
    for row in rows:
        start = _parse_service_start(row["service_date"], row["service_time"])
        duration = _service_duration_to_timedelta(row["duration"])
        if not start or not duration:
            continue
        end = start + duration
        if start < day_end and end > day_start:
            booking = dict(row)
            booking["start_label"] = _format_service_time(row["service_time"])
            booking["continues_today"] = start < day_start
            booking["end_label"] = (
                f"{_format_service_date(end.date().isoformat())}, "
                f"{_format_service_time(end.strftime('%H:%M'))}"
            )
            bookings.append((start, booking))
        # Booking Sorting Algorithm
    bookings.sort(
        key=lambda item: (item[0], item[1]["service_id"])
    )  #  can add on reverse=True, if want to sort in descending order

    return [booking for _, booking in bookings]


# endregion


# region 07. Home, login and logout, password hashing, and signup
@app.route("/")
def index():
    role = session.get("role")
    if role == "sitter":
        return redirect(url_for("sitter_dashboard"))
    if role == "owner":
        return redirect(url_for("owner_dashboard"))
    if role == "admin":
        return redirect(url_for("admin_dashboard"))
    return render_template("landing.html")


@app.route("/owner/dashboard")
def owner_dashboard():
    return render_template("owner_dashboard.html", **get_owner_dashboard_context())


@app.route("/login", methods=["GET", "POST"])
def login():
    """
    Handles the Login page (GET = show the form, POST = process the submitted form).

    SECURITY FEATURES demonstrated here:
      - Passwords are NEVER compared as plain text. We use check_password_hash() which
        compares the typed password against the stored scrambled (hashed) version.
      - Suspended accounts are blocked from logging in.
      - Accounts with unverified email are redirected to finish email verification before they
        can fully access the system.
      - After login, we save user info into the "session" (a server-side cookie) so the app
        remembers who is logged in across pages.
    """

    # If the user is already logged in, don't let them visit the login page again.
    if session.get("role"):
        flash(
            "You're already signed in. Log out first if you need a different account.",
            "info",
        )
        return redirect(url_for("index"))

    if request.method == "POST":
        # --- Step 1: Read what the user typed into the login form ---
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        # --- Step 2: Look up the account by email in the database ---
        row = get_user_by_email(email)

        # --- Step 3: Verify the password using hashing ---
        # not row means no account found with that email, or the password hash check fails.
        # not check_password_hash(row["password"], password) means the typed password does not match the stored hash.
        if not row or not check_password_hash(row["password"], password):
            flash("Invalid email or password.", "danger")

        # --- Step 4: Block suspended accounts ---
        elif row["is_suspended"]:
            flash("This account is suspended. Contact support.", "danger")

        # --- Step 5: Block unverified accounts and redirect to email verification ---
        elif not int(row["email_verified"] or 0):
            # Save the user's ID in a temporary session key so the verify page
            # knows which account needs verification.
            session["pending_verify_user_id"] = row["user_id"]
            flash(
                "Please verify your email. Enter the 6-digit code we sent you.",
                "warning",
            )
            return redirect(url_for("verify_email"))

        else:
            # --- Step 6: All checks passed — log the user in ---
            # Store the user's details in the session (a secure server-side cookie).
            # These values will be available on every page while the user is logged in.
            session["user_id"] = row["user_id"]
            session["role"] = row["role"]  # "owner", "sitter", or "admin"
            session["email"] = row["email"]
            session["display_name"] = row["username"]
            session["avatar_filename"] = (row["avatar_filename"] or "").strip()

            # Role based access control: redirect to the appropriate dashboard based on the user's role.
            nxt = _safe_next_url(request.form.get("next") or request.args.get("next"))
            if nxt:
                return redirect(nxt)
            if row["role"] == "sitter":
                return redirect(url_for("sitter_dashboard"))
            if row["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            if row["role"] == "owner":
                return redirect(url_for("owner_dashboard"))
            return redirect(url_for("index"))

    # 负责生成 HTML Response。
    return render_template("login.html")


@app.route("/logout")
def logout():
    """
    Logs the user out by destroying their session.

    session.clear() removes ALL data stored in the session cookie
    (user_id, role, email, etc.) so the user is fully signed out.
    After clearing, the user is sent back to the home/landing page.
    """
    session.clear()
    return redirect(url_for("index"))


# endregion


# region 08. User registration
def _signup_form_state(
    email="",
    username="",
    phone="",
    role="",
    gender="",
):
    """Template context to repopulate signup after validation errors (never passwords)."""
    return {
        "signup_email": email,
        "signup_username": username,
        "signup_phone": phone,
        "signup_role": role,
        "signup_gender": gender,
    }


@app.route("/signup", methods=["GET", "POST"])
def signup():
    """
    Handles the Sign Up (registration) page.

    WHAT THIS FUNCTION DOES:
      1. Validates every field the user filled in (username, email, phone, role, password).
      2. Checks that the password meets security requirements (using is_strong_password).
      3. Hashes (scrambles) the password so the plain text is NEVER saved to the database.
      4. Creates a new user record in the database with email_verified = 0 (not yet verified).
      5. Sends a 6-digit OTP to the user's email.
      6. Redirects to the email verification page.

    SECURITY FEATURES:
      - Password hashing: generate_password_hash() converts the plain password into an
        unreadable hash before saving. Even the developer cannot reverse it.
      - Email verification: every new account must verify their email before they can log in.
      - Rollback safety: if sending the OTP email fails, the newly created account is
        immediately deleted so no orphaned unverifiable account is left behind.
    """

    # Prevent already-logged-in users from accessing the signup page.
    if session.get("role"):
        flash(
            "You're already signed in. Log out before creating another account.",
            "info",
        )
        return redirect(url_for("index"))

    if request.method == "POST":
        # --- Step 1: Read all the fields from the signup form ---
        email = (request.form.get("email") or "").strip().lower()
        role = (request.form.get("role") or "").strip().lower()  # "owner" or "sitter"
        gender = (request.form.get("gender") or "").strip()
        username = (request.form.get("username") or "").strip()
        phone = (request.form.get("phone") or "").strip()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        # Preserve typed values so if validation fails, the form is re-filled for the user.
        form_ctx = _signup_form_state(
            email=email,
            username=username,
            phone=phone,
            role=role,
            gender=gender,
        )

        # --- Step 2: Validate each field one by one ---

        if role not in ("owner", "sitter"):
            flash("Please select a valid account role.", "danger")
            return render_template("signup.html", **form_ctx)

        if gender and gender not in ("Male", "Female"):
            flash("Please select a valid gender.", "danger")
            return render_template("signup.html", **form_ctx)

        if not username:
            flash("Username is required.", "danger")
            return render_template("signup.html", **form_ctx)

        if not phone.isdigit() or len(phone) < 10 or len(phone) > 12:
            flash(
                "Phone number must contain only digits and be between 10 and 12 digits.",
                "danger",
            )
            return render_template("signup.html", **form_ctx)

        if not email:
            flash("Email is required.", "danger")
            return render_template("signup.html", **form_ctx)

        # --- Step 3: Validate password strength ---
        # is_strong_password() checks: 8+ chars, uppercase, lowercase, number, and symbol.
        is_valid_password, password_message = is_strong_password(password)
        if not is_valid_password:
            flash(password_message, "danger")
            return render_template("signup.html", **form_ctx)

        # Make sure both password fields match.
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("signup.html", **form_ctx)

        # --- Step 4: Check if the email is already registered ---
        if get_user_by_email(email):
            flash("Email already in use.", "danger")
            return render_template("signup.html", **form_ctx)

        # --- Step 5: Hash the password before saving ---
        # generate_password_hash() converts "MyPass@1" → "pbkdf2:sha256:600000$..."
        # This scrambled version is what gets stored in the database — the original is gone.
        pw_hash = generate_password_hash(password)
        gender_val = gender if gender in ("Male", "Female") else None

        conn = get_db()
        try:
            # --- Step 6: Insert the new user row into the database ---
            # email_verified = 0 means the account is NOT yet active until email is confirmed.
            cur = conn.execute(
                """
                INSERT INTO users (
                    username, role, email, phone_number, password, gender,
                    experience_years, email_verified
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, 0)
                """,
                (
                    username,
                    role,
                    email,
                    phone,
                    pw_hash,  # Hashed password — never plain text
                    gender_val,
                ),
            )
            # Registration Failure Handling
            new_uid = cur.lastrowid  # The auto-generated ID for the new user row

            # --- Step 7: Send the OTP verification email ---
            # SAFETY: We send the email BEFORE committing. If email fails, we delete
            # the new account row so no unverifiable account is left in the database.
            ok_send, send_err = assign_and_email_otp(conn, new_uid, email)
            if not ok_send:
                conn.execute("DELETE FROM users WHERE user_id = ?", (new_uid,))
                conn.commit()
                flash(send_err, "danger")
                return render_template("signup.html", **form_ctx)

            conn.commit()  # Save everything to the database now that email was sent

        except sqlite3.IntegrityError:
            # This catches a rare race condition where two people sign up with the same email
            # at exactly the same time — the database's UNIQUE constraint catches it.
            conn.rollback()
            flash("Email already in use.", "danger")
            return render_template("signup.html", **form_ctx)
        finally:
            conn.close()

        # --- Step 8: Redirect to the email verification page ---
        # Store the new user's ID in a temporary session key so the verify page
        # knows which account to verify.
        session.pop("password_reset_user_id", None)
        session.pop("password_reset_verified", None)
        session["pending_verify_user_id"] = new_uid
        flash(
            f"We sent a {OTP_LENGTH}-digit code to your email. Enter it below to verify your account.",
            "success",
        )
        return redirect(url_for("verify_email"))

    # GET request: show the blank signup form.
    return render_template("signup.html", **_signup_form_state())


# endregion


# region 09. Email OTP settings, delivery, verification and resend
OTP_LENGTH = 6
OTP_EXPIRY_MINUTES = 10
OTP_RESEND_SECONDS = 60
MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com").strip()
MAIL_PORT = int(os.environ.get("MAIL_PORT", "587") or "587")
MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "1").strip().lower() not in (
    "0",
    "false",
    "no",
)

# Gmail also supports implicit TLS on port 465 (use when 587 is blocked or STARTTLS fails).
MAIL_USE_SSL = os.environ.get("MAIL_USE_SSL", "0").strip().lower() in (
    "1",
    "true",
    "yes",
)


def _mail_credentials():
    """Load SMTP login from env; tolerate BOM, surrounding quotes, spaces in app passwords."""
    raw_u = (os.environ.get("MAIL_USERNAME") or "").strip().lstrip("\ufeff")
    raw_p = (os.environ.get("MAIL_PASSWORD") or "").strip().lstrip("\ufeff")
    if (raw_p.startswith('"') and raw_p.endswith('"')) or (
        raw_p.startswith("'") and raw_p.endswith("'")
    ):
        raw_p = raw_p[1:-1]
    password = raw_p.replace(" ", "")
    return raw_u, password


# Generate a random 6 digit code, from 000000 to 999999, as it is 10^6
def _generate_otp_code():
    return f"{secrets.randbelow(10**OTP_LENGTH):0{OTP_LENGTH}d}"


def _utc_naive_iso(dt):
    return dt.replace(tzinfo=None).isoformat(timespec="seconds")


def _parse_utc_naive_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def mask_email_for_display(email):
    if not email or "@" not in email:
        return email or ""
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}***@{domain}"


def _smtp_auth_failed_help():
    return (
        "Gmail: enable 2-Step Verification, create an App Password (Google Account → Security), "
        "and put that 16-character password in MAIL_PASSWORD (not your normal Gmail password). "
        "MAIL_USERNAME must be your full Gmail address. "
        "If it still fails, try MAIL_USE_SSL=1, MAIL_PORT=465, or check a VPN/firewall blocking SMTP."
    )


def send_otp_email(to_address, otp_code, purpose):
    """
    Send a 6-digit OTP via SMTP. purpose: 'signup' | 'password_reset'.
    Returns (success: bool, error_message: str).
    """
    from_addr, password = _mail_credentials()
    if not from_addr or not password:
        return (
            False,
            "Email could not be sent: set MAIL_USERNAME and MAIL_PASSWORD in .env.",
        )

    if purpose == "password_reset":
        subject = "Your Paw Hub password reset code"
        body_text = (
            f"Your password reset code is: {otp_code}\n\n"
            f"This code expires in {OTP_EXPIRY_MINUTES} minutes.\n"
            "If you did not request a password reset, you can ignore this email.\n"
        )
    else:
        subject = "Your Paw Hub verification code"
        body_text = (
            f"Your Paw Hub verification code is: {otp_code}\n\n"
            f"This code expires in {OTP_EXPIRY_MINUTES} minutes.\n"
            "If you did not create an account, you can ignore this email.\n"
        )
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Paw Hub", from_addr))
    msg["To"] = to_address
    msg.set_content(body_text)

    def _send_with(smtp_factory, use_starttls):
        with smtp_factory() as smtp:
            if use_starttls:
                smtp.starttls()
            smtp.login(from_addr, password)
            smtp.send_message(msg)

    try:
        if MAIL_USE_SSL:
            _send_with(
                lambda: smtplib.SMTP_SSL(MAIL_SERVER, MAIL_PORT, timeout=30),
                False,
            )
        elif MAIL_USE_TLS:
            _send_with(
                lambda: smtplib.SMTP(MAIL_SERVER, MAIL_PORT, timeout=30),
                True,
            )
        else:
            _send_with(
                lambda: smtplib.SMTP_SSL(MAIL_SERVER, MAIL_PORT, timeout=30),
                False,
            )
    except smtplib.SMTPAuthenticationError as e:
        extra = ""
        if getattr(e, "smtp_code", None) is not None:
            err_b = e.smtp_error
            if isinstance(err_b, bytes):
                err_b = err_b.decode("utf-8", errors="replace")
            extra = f" [{e.smtp_code} {err_b}]"
        return (
            False,
            "SMTP login was rejected (wrong username/password or account security settings)."
            + extra
            + " "
            + _smtp_auth_failed_help(),
        )
    except OSError as e:
        return (
            False,
            f"Email could not be sent ({e.__class__.__name__}). Check MAIL_* and network.",
        )
    except smtplib.SMTPException as e:
        return False, f"Email could not be sent: {e}"

    return True, ""


def send_verification_otp_email(to_address, otp_code):
    """Signup / email verification OTP (wrapper)."""
    return send_otp_email(to_address, otp_code, "signup")


def assign_and_email_otp(conn, user_id, email):
    """
    Generates a one-time password (OTP) for email verification and emails it to the user.

    HOW IT WORKS (step by step):
      1. Generate a random 6-digit OTP code.
      2. Try to send it to the user's email first.
         (If email fails, we stop here — no half-finished record is saved.)
      3. Hash the OTP (so we never store the plain code in the database, only a scrambled version).
      4. Save the hash + expiry time into the users table.

    Returns (True, "") on success, or (False, error_message) if the email could not be sent.
    """
    otp = _generate_otp_code()

    # Try sending the OTP email first. If this fails, we return immediately without saving anything.
    ok, err = send_otp_email(email, otp, "signup")
    if not ok:
        return ok, err  # Email failed — tell the caller what went wrong

    # Hash the OTP before saving it.
    # "Hashing" converts the code into a scrambled string (e.g. "pbkdf2:sha256:...").
    # This means even if someone reads the database, they cannot see the original OTP.
    otp_hash = generate_password_hash(otp)

    # OTP Expiry Calculation
    now = datetime.now(timezone.utc)
    expires = now + timedelta(
        minutes=OTP_EXPIRY_MINUTES
    )  # OTP is only valid for a limited time
    sent_iso = _utc_naive_iso(now)
    exp_iso = _utc_naive_iso(expires)

    # Update the user's record in the database with the new OTP hash and expiry time.

    conn.execute(
        """
        UPDATE users
        SET otp_code_hash = ?, otp_expires_at = ?, otp_last_sent_at = ?
        WHERE user_id = ?
        """,
        (otp_hash, exp_iso, sent_iso, user_id),
    )
    return True, ""


def _verify_page_context(user_row, resend_seconds_left=0):
    return {
        "verify_masked_email": mask_email_for_display(user_row["email"]),
        "resend_locked_seconds": max(0, int(resend_seconds_left)),
        "otp_length": OTP_LENGTH,
        "otp_expiry_minutes": OTP_EXPIRY_MINUTES,
    }


@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    """
    Handles the Email Verification page — the step right after signing up.

    WHY THIS STEP EXISTS:
      Email verification proves that the email address really belongs to the person
      who registered. Without this step, anyone could register using someone else's email.

    HOW IT WORKS:
      1. The user is shown a form asking for the 6-digit code we emailed them.
      2. We check: is the code the right length? Has it expired? Does it match the stored hash?
      3. If all checks pass, we set email_verified = 1 in the database (account is now active).
      4. The OTP fields are cleared from the database (no longer needed).
      5. The user is redirected to the login page.

    SECURITY:
      - The OTP is compared using check_password_hash() — never a plain string comparison.
        This means the exact code is never visible in the database.
      - The OTP has an expiry time — old codes automatically become invalid.
    """

    # Already logged-in users should not be here.
    if session.get("role"):
        return redirect(url_for("index"))

    # The session must contain a pending user ID set during signup or login.
    # Without it, we don't know whose email to verify.
    uid = session.get("pending_verify_user_id")
    if not uid:
        flash(
            "Start by creating an account, or sign in if you already have one.", "info"
        )
        return redirect(url_for("signup"))

    # Load the user record from the database.
    user_row = get_user_by_id(uid)
    if not user_row:
        session.pop("pending_verify_user_id", None)
        flash("That account could not be found. Please sign up again.", "danger")
        return redirect(url_for("signup"))

    # If the email is already verified (e.g. user visits this page twice), skip ahead.
    if int(user_row["email_verified"] or 0):
        session.pop("pending_verify_user_id", None)
        flash("Your email is already verified. You can sign in.", "success")
        return redirect(url_for("login"))

    # Calculate how many seconds the user must wait before they can request a new code.
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    last_sent = _parse_utc_naive_iso(user_row["otp_last_sent_at"])
    resend_left = 0
    if last_sent:
        elapsed = (now_naive - last_sent).total_seconds()
        resend_left = max(
            0, int(OTP_RESEND_SECONDS - elapsed)
        )  # Countdown timer for resend button

    if request.method == "POST":
        # --- Step 1: Read the code the user typed ---
        # Clean the input: strip spaces/hyphens so "48 39 20" or "483-920" both work as "483920".
        raw = (request.form.get("otp") or "").strip()
        digits = re.sub(r"\D", "", raw)  # Keep only the numeric digits

        if len(digits) != OTP_LENGTH:
            flash(f"Enter the {OTP_LENGTH}-digit code from your email.", "danger")
            return render_template(
                "verify_email.html", **_verify_page_context(user_row, resend_left)
            )

        # --- Step 2: Check if the code has expired ---
        exp = _parse_utc_naive_iso(user_row["otp_expires_at"])
        if not exp or now_naive > exp:
            flash("That code has expired. Request a new code below.", "danger")
            return render_template(
                "verify_email.html", **_verify_page_context(user_row, resend_left)
            )

        # --- Step 3: Verify the code against the stored hash ---
        # check_password_hash() hashes the typed digits and compares to the stored hash.
        # This is secure because the original code is never stored as plain text.
        if not user_row["otp_code_hash"] or not check_password_hash(
            user_row["otp_code_hash"], digits
        ):
            flash("Invalid code. Try again or request a new code.", "danger")
            return render_template(
                "verify_email.html", **_verify_page_context(user_row, resend_left)
            )

        # --- Step 4: Code is correct — activate the account ---
        # Update the database to mark the email as verified and clear the OTP fields.
        conn = get_db()
        try:
            conn.execute(
                """
                UPDATE users
                SET email_verified = 1,      -- Mark the account as fully active
                    otp_code_hash = NULL,    -- Delete the used OTP hash (it's done)
                    otp_expires_at = NULL,
                    otp_last_sent_at = NULL
                WHERE user_id = ?
                """,
                (uid,),
            )
            conn.commit()
        finally:
            conn.close()

        # Clear the temporary session key and send the user to login.
        # 清除 OTP 资料可以防止已经使用的 OTP 再次被验证
        session.pop("pending_verify_user_id", None)
        flash("Email verified. You can sign in now.", "success")
        return redirect(url_for("login"))

    # GET request: show the verification code input form.
    return render_template(
        "verify_email.html", **_verify_page_context(user_row, resend_left)
    )


@app.route("/verify-email/resend", methods=["POST"])
def verify_email_resend():
    """
    Resends a fresh OTP verification code to the user's email.

    The user clicks "Resend Code" on the verify-email page.
    A cooldown timer (OTP_RESEND_SECONDS) prevents spamming — the user must wait
    before they can request another code.
    """

    if session.get("role"):
        return redirect(url_for("index"))

    uid = session.get("pending_verify_user_id")
    if not uid:
        flash(
            "Your verification session expired. Please sign up or sign in again.",
            "info",
        )
        return redirect(url_for("signup"))

    user_row = get_user_by_id(uid)
    if not user_row or int(user_row["email_verified"] or 0):
        session.pop("pending_verify_user_id", None)
        flash("Nothing to resend. Try signing in.", "info")
        return redirect(url_for("login"))

    # --- Enforce the resend cooldown ---
    # Resend Cooldown Algorithms
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    last_sent = _parse_utc_naive_iso(user_row["otp_last_sent_at"])
    if last_sent:
        elapsed = (now_naive - last_sent).total_seconds()
        if elapsed < OTP_RESEND_SECONDS:
            wait = int(OTP_RESEND_SECONDS - elapsed)
            flash(
                f"Please wait {wait} seconds before requesting another code.", "warning"
            )
            return redirect(url_for("verify_email"))

    # --- Send a new OTP ---
    conn = get_db()
    try:
        ok_send, send_err = assign_and_email_otp(conn, uid, user_row["email"])
        if not ok_send:
            flash(send_err, "danger")
            return redirect(url_for("verify_email"))
        conn.commit()
    finally:
        conn.close()

    flash("A new verification code has been sent to your email.", "success")
    return redirect(url_for("verify_email"))


# endregion


# region 10. Password reset and reset OTP
def assign_password_reset_otp(conn, user_id, email):
    """
    Generates and emails an OTP specifically for the "Forgot Password" reset flow.

    This is separate from the signup email-verification OTP — it uses different
    database columns (pwd_reset_otp_*) so the two flows never interfere with each other.

    HOW IT WORKS:
      1. Generate a random 6-digit OTP.
      2. Send the OTP to the user's email (abort if sending fails).
      3. Hash the OTP and save it with an expiry time in the database.

    Returns (True, "") on success, or (False, error_message) on failure.
    """
    otp = _generate_otp_code()  # Random 6-digit code, e.g. "719023"

    # Send the reset-password email first. If it fails, don't save anything.
    ok, err = send_otp_email(email, otp, "password_reset")
    if not ok:
        return ok, err

    # Hash the OTP before storing — we never save the plain code in the database.
    otp_hash = generate_password_hash(otp)

    now = datetime.now(timezone.utc)
    expires = now + timedelta(
        minutes=OTP_EXPIRY_MINUTES
    )  # Code expires after a few minutes
    sent_iso = _utc_naive_iso(now)
    exp_iso = _utc_naive_iso(expires)

    # Store the hashed OTP and timing info in the password-reset columns of the users table.
    conn.execute(
        """
        UPDATE users
        SET pwd_reset_otp_hash = ?, pwd_reset_otp_expires_at = ?, pwd_reset_otp_sent_at = ?
        WHERE user_id = ?
        """,
        (otp_hash, exp_iso, sent_iso, user_id),
    )
    return True, ""


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """
    Step 1 of the Forgot Password flow — user enters their registered email address.

    THE 3-STEP FORGOT PASSWORD FLOW:
      Step 1 (this page): User types their email → system sends a 6-digit OTP to that email.
      Step 2 (verify page): User enters the OTP to prove they own the email.
      Step 3 (new password page): User sets a brand-new password.

    WHY 3 STEPS?
      Without email verification, anyone who knows someone's email could reset their password.
      The OTP proves the person making the request actually has access to that email inbox.
    """

    # Logged-in users don't need to reset their password this way.
    if session.get("role"):
        return redirect(url_for("index"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()

        # Clear any previous password reset session data to avoid confusion.
        session.pop("password_reset_user_id", None)
        session.pop("password_reset_verified", None)

        if not email:
            flash("Enter the email you used to register.", "danger")
            return render_template("forgot_password.html", forgot_email="")

        # check if the email exists in the database
        row = get_user_by_email(email)
        if not row:
            flash(
                "No Paw Hub account is registered with that email. "
                "Use the same address you used at sign-up, or create an account first.",
                "warning",
            )
            return render_template("forgot_password.html", forgot_email=email)

        # Suspended accounts cannot reset their password through self-service.
        if int(row["is_suspended"] or 0):
            flash(
                "This account cannot reset its password here. Please contact support.",
                "danger",
            )
            return render_template("forgot_password.html", forgot_email=email)

        # Send the reset OTP email and store the hashed code in the database.
        conn = get_db()
        try:
            ok_send, send_err = assign_password_reset_otp(
                conn, row["user_id"], row["email"]
            )
            if not ok_send:
                flash(send_err, "danger")
                return render_template("forgot_password.html", forgot_email=email)
            conn.commit()
        finally:
            conn.close()

        # Store Reset User ID in Session
        session.pop("pending_verify_user_id", None)
        session["password_reset_user_id"] = row["user_id"]
        session.pop("password_reset_verified", None)
        flash(
            "We sent a 6-digit code to your email. Enter it on the next step.",
            "success",
        )
        return redirect(url_for("forgot_password_verify"))  # Go to Step 2

    return render_template("forgot_password.html", forgot_email="")


@app.route("/forgot-password/verify", methods=["GET", "POST"])
def forgot_password_verify():
    """
    Step 2 of the Forgot Password flow — user enters the OTP sent to their email.

    This page is the security gate: only someone with access to the registered email inbox
    can get the code and proceed to reset the password.

    The OTP check here works identically to email verification after signup:
      - Check length (must be 6 digits).
      - Check expiry (code must not be too old).
      - Check hash match (typed code is hashed and compared to the stored hash).

    If all three checks pass, the session is marked as "verified" and the user
    moves on to Step 3 (choose a new password).
    """

    if session.get("role"):
        return redirect(url_for("index"))

    # Ensure the user came through Step 1 first (we stored their ID in the session).
    uid = session.get("password_reset_user_id")
    if not uid:
        flash("Start from the forgot password page and enter your email.", "info")
        return redirect(url_for("forgot_password"))

    # If the user already verified the code, skip straight to Step 3.
    if session.get("password_reset_verified"):
        return redirect(url_for("forgot_password_new"))

    user_row = get_user_by_id(uid)
    if not user_row:
        session.pop("password_reset_user_id", None)
        session.pop("password_reset_verified", None)
        flash("That account could not be found. Try again.", "danger")
        return redirect(url_for("forgot_password"))

    # Calculate resend cooldown for the UI timer.
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    last_sent = _parse_utc_naive_iso(user_row["pwd_reset_otp_sent_at"])
    resend_left = 0
    if last_sent:
        elapsed = (now_naive - last_sent).total_seconds()
        resend_left = max(0, int(OTP_RESEND_SECONDS - elapsed))

    if request.method == "POST":
        # Read and clean the code input (allow spaces/hyphens from pasting).
        raw = (request.form.get("otp") or "").strip()
        digits = re.sub(r"\D", "", raw)

        # --- Check 1: Must be exactly OTP_LENGTH digits ---
        if len(digits) != OTP_LENGTH:
            flash(f"Enter the {OTP_LENGTH}-digit code from your email.", "danger")
            return render_template(
                "forgot_password_verify.html",
                **_verify_page_context(user_row, resend_left),
            )

        # --- Check 2: Code must not have expired ---
        exp = _parse_utc_naive_iso(user_row["pwd_reset_otp_expires_at"])
        if not exp or now_naive > exp:
            flash("That code has expired. Request a new code below.", "danger")
            return render_template(
                "forgot_password_verify.html",
                **_verify_page_context(user_row, resend_left),
            )

        # --- Check 3: Code must match the stored hash ---
        if not user_row["pwd_reset_otp_hash"] or not check_password_hash(
            user_row["pwd_reset_otp_hash"], digits
        ):
            flash("Invalid code. Try again or request a new code.", "danger")
            return render_template(
                "forgot_password_verify.html",
                **_verify_page_context(user_row, resend_left),
            )

        # --- All checks passed: clear the used OTP and mark the session as verified ---
        conn = get_db()
        try:
            conn.execute(
                """
                UPDATE users
                SET pwd_reset_otp_hash = NULL,        -- OTP has been used, remove it
                    pwd_reset_otp_expires_at = NULL,
                    pwd_reset_otp_sent_at = NULL
                WHERE user_id = ?
                """,
                (uid,),
            )
            conn.commit()
        finally:
            conn.close()

        # Mark in the session that OTP was verified — Step 3 will check this.
        session["password_reset_verified"] = True
        flash("Code accepted. Choose a new password.", "success")
        return redirect(url_for("forgot_password_new"))  # Go to Step 3

    return render_template(
        "forgot_password_verify.html", **_verify_page_context(user_row, resend_left)
    )


@app.route("/forgot-password/resend", methods=["POST"])
def forgot_password_resend():
    """
    Resends the forgot-password OTP code if the user did not receive it or it expired.

    Enforces a cooldown (OTP_RESEND_SECONDS) to prevent email spamming.
    Works the same as verify_email_resend() but uses the password-reset OTP columns.
    """

    if session.get("role"):
        return redirect(url_for("index"))

    uid = session.get("password_reset_user_id")
    if not uid or session.get("password_reset_verified"):
        # Can only resend if we're in the middle of Step 2 (not yet verified).
        flash("Start the reset flow from the forgot password page.", "info")
        return redirect(url_for("forgot_password"))

    user_row = get_user_by_id(uid)
    if not user_row:
        session.pop("password_reset_user_id", None)
        flash("Session expired. Enter your email again.", "info")
        return redirect(url_for("forgot_password"))

    # Enforce the resend cooldown — prevent rapid repeated requests.
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    last_sent = _parse_utc_naive_iso(user_row["pwd_reset_otp_sent_at"])
    if last_sent:
        elapsed = (now_naive - last_sent).total_seconds()
        if elapsed < OTP_RESEND_SECONDS:
            wait = int(OTP_RESEND_SECONDS - elapsed)
            flash(
                f"Please wait {wait} seconds before requesting another code.", "warning"
            )
            return redirect(url_for("forgot_password_verify"))

    # Generate and send a fresh OTP.
    conn = get_db()
    try:
        ok_send, send_err = assign_password_reset_otp(conn, uid, user_row["email"])
        if not ok_send:
            flash(send_err, "danger")
            return redirect(url_for("forgot_password_verify"))
        conn.commit()
    finally:
        conn.close()

    flash("A new code has been sent to your email.", "success")
    return redirect(url_for("forgot_password_verify"))


@app.route("/forgot-password/new", methods=["GET", "POST"])
def forgot_password_new():
    """
    Step 3 (final step) of the Forgot Password flow — user sets their new password.

    This page is only reachable if:
      - The user went through Step 1 (provided their registered email).
      - The user completed Step 2 (entered the correct OTP from their email).

    Both conditions are checked using session values. If either is missing, the user
    is sent back to Step 1 — this prevents someone from jumping directly to this URL.

    SECURITY:
      - The new password is validated with is_strong_password() (same rules as signup).
      - The new password is hashed with generate_password_hash() before saving —
        the plain text password is NEVER written to the database.
      - Once saved, the reset OTP columns are cleared and the session is cleaned up.
    """

    if session.get("role"):
        return redirect(url_for("index"))

    # Guard: user must have completed both Step 1 and Step 2.
    uid = session.get("password_reset_user_id")
    if not uid or not session.get(
        "password_reset_verified"
    ):  # Prevent Skipping OTP Verification
        flash("Verify the code from your email first.", "info")
        return redirect(url_for("forgot_password"))

    user_row = get_user_by_id(uid)
    if not user_row:
        session.pop("password_reset_user_id", None)
        session.pop("password_reset_verified", None)
        flash("That account could not be found.", "danger")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""

        # --- Validate the new password strength ---
        ok_pw, msg = is_strong_password(password)
        if not ok_pw:
            flash(msg, "danger")
            return render_template("forgot_password_new.html")

        # --- Make sure both fields match ---
        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("forgot_password_new.html")

        # --- Hash the new passord before saving ---
        # This is exactly the same as during signup — the plain text is never stored.
        pw_hash = generate_password_hash(password)

        conn = get_db()
        try:
            conn.execute(
                """
                UPDATE users
                SET password = ?,                      -- Save the new hashed password
                    pwd_reset_otp_hash = NULL,         -- Clean up the reset OTP fields
                    pwd_reset_otp_expires_at = NULL,
                    pwd_reset_otp_sent_at = NULL
                WHERE user_id = ?
                """,
                (pw_hash, uid),  # ? mean number of parameters to be passed in the tuple
            )
            conn.commit()
        finally:
            conn.close()

        # Clean up the session and send the user to login with their new password.
        session.pop("password_reset_user_id", None)
        session.pop("password_reset_verified", None)
        flash("Your password was updated. Sign in with your new password.", "success")
        return redirect(url_for("login"))

    # GET request: show the new password form.
    return render_template("forgot_password_new.html")


# endregion


# region 11. Service formatting and booking validation
# Duration option values: shared by create-service validation, end-of-slot reminders, and DB rows.
# Keep in sync with templates/create_service.html (name="duration" options).

# this Dictionary maps the human-readable duration labels to Python timedelta objects for calculations.
SERVICE_DURATION_TO_TIMEDELTA = {
    "30 Minutes": timedelta(minutes=30),
    "1 Hour": timedelta(hours=1),
    "2 Hours": timedelta(hours=2),
    "4 Hours": timedelta(hours=4),
    "8 Hours": timedelta(hours=8),
    "1 Day": timedelta(days=1),
    "2 Days": timedelta(days=2),
    "3 Days": timedelta(days=3),
    "1 Week": timedelta(weeks=1),
}


def _service_duration_to_timedelta(duration):
    """Resolve a stored duration label to timedelta; None if missing or unknown."""
    d = (duration or "").strip()
    return SERVICE_DURATION_TO_TIMEDELTA.get(d)


def _format_service_date(iso_date):
    if not iso_date:
        return "—"
    try:
        return datetime.strptime(str(iso_date)[:10], "%Y-%m-%d").strftime("%d %B %Y")
    except (ValueError, TypeError):
        return str(iso_date)


def _parse_service_start(service_date, service_time):
    """
    Build a datetime from DB service_date/service_time.
    Accepts common time shapes used in this project (HH:MM, HH:MM:SS, 12-hour AM/PM).
    Returns None when parsing fails.
    """
    d = (str(service_date or "")[:10]).strip()
    t = str(service_time or "").strip()
    t_norm = " ".join(t.split())
    if not d:
        return None
    if not t_norm:
        t_norm = "00:00"
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H",
        "%Y-%m-%d %I:%M %p",
        "%Y-%m-%d %I:%M%p",
        "%Y-%m-%d %I %p",
        "%Y-%m-%d %I%p",
    ):
        try:
            return datetime.strptime(f"{d} {t_norm}", fmt)
        except ValueError:
            continue
    return None


# Prevent siiter from booking overlapping services. This checks both confirmed bookings and pending applications (if include_pending=True). Adjacent slots are allowed (no overlap).
def _sitter_booking_time_error(
    conn, sitter_id, service, service_id, *, include_pending=False
):
    """Check assignments and, when applying, pending applications; allow adjacent slots."""
    start = _parse_service_start(service["service_date"], service["service_time"])
    duration = _service_duration_to_timedelta(service["duration"])
    if not start or not duration:
        return "This service has invalid booking times. Please contact the owner."

    end = start + duration
    bookings = conn.execute(
        """
        SELECT service_date, service_time, duration FROM services
        WHERE approved_sitter_id = ? AND service_id != ?
          AND lower(status) IN ('approved', 'ongoing')
        """,
        (sitter_id, service_id),
    ).fetchall()

    # Retrieve pending applications for this sitter, if requested. These are not confirmed bookings, but we still want to prevent overlapping applications.
    pending_bookings = []
    if include_pending:
        pending_bookings = conn.execute(
            """
            SELECT s.service_date, s.service_time, s.duration
            FROM services s
            JOIN applications a ON a.service_id = s.service_id
            WHERE a.sitter_id = ? AND s.service_id != ?
              AND lower(a.status) = 'pending' AND lower(s.status) = 'pending'
            """,
            (sitter_id, service_id),
        ).fetchall()

    # Combine and Loop Through Bookings to Check for Time Conflicts
    for booking in (
        bookings + pending_bookings
    ):  # merge confirmed and pending bookings lists
        booked_start = _parse_service_start(
            booking["service_date"], booking["service_time"]
        )
        booked_duration = _service_duration_to_timedelta(booking["duration"])
        if not booked_start or not booked_duration:
            return "An existing booking has invalid times. Please resolve it before booking another service."
        # Time conflict check: if the new service starts before the existing booking ends, and the existing booking starts before the new service ends, there is a conflict.
        # Time conflict and Overlap Algorithm logic
        if start < booked_start + booked_duration and booked_start < end:
            if include_pending:
                return "Time conflict: this service overlaps with an existing booking or pending application. You cannot apply for this service."
            return "Time conflict: this service overlaps with an existing confirmed booking. You cannot apply for this service."
    return None


def _format_service_time(service_time):
    if not service_time:
        return "—"
    t = str(service_time).strip()
    t_norm = " ".join(t.split())
    for fmt in ("%H:%M:%S", "%H:%M", "%H", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(t_norm, fmt).strftime("%I:%M %p").lstrip("0")
        except ValueError:
            continue
    return t_norm


# Hide the service from the owner dashboard if the service date/time is in the past. This is used to filter out old pending listings that the owner forgot to remove.
def _is_service_in_past(row):
    dt = _parse_service_start(row["service_date"], row["service_time"])
    if not dt:
        return False
    now_kl = datetime.now(KL_TZ).replace(tzinfo=None)
    return dt < now_kl


def _format_posted_at(val):
    """When the listing was created (services.created_at), for sitter cards."""
    if not val:
        return "—"
    s = str(val).strip().replace("T", " ")
    try:
        if len(s) >= 19:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        elif len(s) >= 16:
            dt = datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
        else:
            dt = datetime.strptime(s[:10], "%Y-%m-%d")
        # SQLite CURRENT_TIMESTAMP is UTC; convert display to Malaysia time.
        dt_kl = dt.replace(tzinfo=timezone.utc).astimezone(KL_TZ)
        return dt_kl.strftime("%d %b %Y, %I:%M %p")
    except (ValueError, TypeError):
        return s[:19] if len(s) > 10 else "—"


def _utc_ts_bundle_for_display(val):
    """DB timestamps stored as UTC: ISO Z for clients + Kuala Lumpur label for tooltips."""
    if val is None:
        return {"iso": "", "labelKl": ""}
    s = str(val).strip().replace("T", " ")
    if not s:
        return {"iso": "", "labelKl": ""}
    dt_utc = None
    try:
        if len(s) >= 19:
            dt_utc = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc
            )
        elif len(s) >= 16:
            dtp = datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
            dt_utc = dtp.replace(tzinfo=timezone.utc)
        elif len(s) >= 10:
            dtp = datetime.strptime(s[:10], "%Y-%m-%d")
            dt_utc = dtp.replace(tzinfo=timezone.utc)
        else:
            return {"iso": "", "labelKl": s[:32]}
    except ValueError:
        return {"iso": "", "labelKl": s[:19] if len(s) > 10 else s}
    iso = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    label_kl = dt_utc.astimezone(KL_TZ).strftime("%d %b %Y, %I:%M %p")
    return {"iso": iso, "labelKl": label_kl}


def _salary_display(val):
    if val is None:
        return "—"
    v = float(val)
    if abs(v - round(v)) < 0.001:
        return f"RM {int(round(v))}"
    return f"RM {v:.2f}"


def _word_count(text):
    if not text:
        return 0
    return len([w for w in str(text).split() if w])


## Service Card Formatting for Owner and Sitter Views
def _service_row_to_card(row):
    return {
        "id": row["service_id"],
        "serviceType": row["service_type"],
        "petType": row["pet_type"],
        "pets": row["number_of_pets"],
        "date": _format_service_date(row["service_date"]),
        "time": _format_service_time(row["service_time"]),
        "location": row["location"],
        "salary": _salary_display(row["salary"]),
        "description": (row["description"] or "").strip(),
        "sitterApplied": row["approved_sitter_id"] is not None,
        "postedAt": _format_posted_at(row["created_at"]),
    }


def _status_title(st):
    s = (st or "").lower()
    return s.capitalize() if s else "Pending"


# endregion


# region 12. Owner services, completion and reviews
def fetch_owner_service_partition(owner_id):
    """Owner My Services: pending listings, active jobs (approved/ongoing), and completed."""
    if not owner_id:
        return {"latest": [], "upcoming": [], "completed": []}
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT * FROM services
            WHERE owner_id = ?
            ORDER BY service_id DESC
            """,
            (owner_id,),
        ).fetchall()

        # Owner Status Classification Algorithm
        # 1. 创建三个空 Lists，用来储存不同分类的 Service Cards。
        latest, upcoming, completed = [], [], []

        # 2. 逐一检查 SQL 返回的每一条 Service Record。
        for r in rows:
            card = _service_row_to_card(r)
            st = (r["status"] or "").lower()
            if st == "pending":
                if not _is_service_in_past(r):
                    latest.append(card)
            elif st in ("approved", "ongoing"):
                # Keep assigned jobs visible in Upcoming until owner marks complete.
                upcoming.append(card)
            elif st == "completed":
                completed.append(card)
        return {"latest": latest, "upcoming": upcoming, "completed": completed}
    finally:
        conn.close()


@app.route("/owner/services")
def owner_services():
    uid = session.get("user_id")
    part = fetch_owner_service_partition(uid)
    return render_template(
        "owner_services.html",
        owner_service_partition=part,
    )


@app.route("/owner/services/<int:sid>/complete", methods=["POST"])
def owner_service_complete(sid):
    uid = session.get("user_id")
    sitter_uid = None
    svc_type = ""
    conn = get_db()
    try:
        meta = conn.execute(
            """
            SELECT approved_sitter_id, service_type, service_date, service_time
            FROM services
            WHERE service_id = ? AND owner_id = ?
            """,
            (sid, uid),
        ).fetchone()

        # 先确认 service 存在，并属于当前 owner
        if not meta:
            flash("Service not found.", "danger")
            return redirect(url_for("owner_applications"))

        # _parse_service_start() 会把空时间当成 00:00，
        # 因此这里先检查日期和时间是否都有填写
        if not meta["service_date"] or not meta["service_time"]:
            flash("Service date or time is missing.", "warning")
            return redirect(url_for("owner_applications"))

        service_start = _parse_service_start(
            meta["service_date"],
            meta["service_time"],
        )

        # 日期或时间格式无效时，不继续比较
        # Error message is shown to the user, and they are redirected back to the applications page.
        if not service_start:
            flash("Service date or time is invalid.", "warning")
            return redirect(url_for("owner_applications"))

        current_time = datetime.now(KL_TZ).replace(tzinfo=None)

        if service_start > current_time:
            flash("Service has not started yet.", "warning")
            return redirect(url_for("owner_applications"))

        if meta and meta["approved_sitter_id"]:
            sitter_uid = int(meta["approved_sitter_id"])
            svc_type = (meta["service_type"] or "service").strip()

        # Update the service status to 'completed'
        cur = conn.execute(
            """
            UPDATE services SET status = 'completed'
            WHERE service_id = ? AND owner_id = ? AND approved_sitter_id IS NOT NULL
              AND status IN ('approved', 'ongoing')
            """,
            (sid, uid),
        )
        conn.commit()

        if cur.rowcount:
            flash(
                "Service marked as completed. Kindly leave a review and rating for the sitter.",
                "success",
            )
            if sitter_uid:
                create_notification(
                    sitter_uid,
                    f"The pet parent has marked your {svc_type} visit as finished in Paw Hub. "
                    "Thanks again for taking great care of their pet.",
                    "success",
                )
        else:
            flash(
                "Could not mark that service complete. It may already be finished or not assigned yet.",
                "danger",
            )
    finally:
        conn.close()
    return redirect(url_for("owner_applications") + "#applications-approved")


@app.route("/owner/services/<int:sid>/review", methods=["POST"])
def owner_service_review(sid):
    owner_id = session.get("user_id")

    # received from the form submission
    raw_rating = request.form.get("rating")
    comment = (request.form.get("review_comment") or "").strip()
    try:
        rating = int(raw_rating)
    except (TypeError, ValueError):
        flash("Please choose a rating from 1 to 5.", "danger")
        return redirect(url_for("owner_applications") + "#applications-approved")
    if rating < 1 or rating > 5:
        flash("Rating must be between 1 and 5.", "danger")
        return redirect(url_for("owner_applications") + "#applications-approved")
    if len(comment) > 200:
        flash("Review comment is too long (max 200 characters).", "danger")
        return redirect(url_for("owner_applications") + "#applications-approved")

    if (rating == 1 or rating == 2) and not comment:
        flash("Please give a comment.", "danger")
        return redirect(url_for("owner_applications") + "#applications-approved")

    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT service_id, owner_id, status, approved_sitter_id
            FROM services
            WHERE service_id = ?
            """,
            (sid,),
        ).fetchone()
        if not row or row["owner_id"] != owner_id:
            flash("Service not found.", "danger")
            return redirect(url_for("owner_applications") + "#applications-approved")
        if (row["status"] or "").lower() != "completed":
            flash(
                "You can only review sitters after the service is completed.", "danger"
            )
            return redirect(url_for("owner_applications") + "#applications-approved")
        sitter_id = row["approved_sitter_id"]
        if not sitter_id:
            flash("This service has no assigned sitter to review.", "danger")
            return redirect(url_for("owner_applications") + "#applications-approved")

        # Check for duplicate review submission
        dup = conn.execute(
            "SELECT 1 FROM reviews WHERE service_id = ?",
            (sid,),
        ).fetchone()
        if dup:
            flash("You already submitted a review for this service.", "info")
            return redirect(url_for("owner_applications") + "#applications-approved")
        conn.execute(
            """
            INSERT INTO reviews (service_id, owner_id, sitter_id, rating, review_comment)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sid, owner_id, sitter_id, rating, comment or None),
        )
        conn.commit()
        flash("Thanks for your feedback!", "success")
        create_notification(
            int(sitter_id),
            f"The pet parent just left you a {rating}-star review.",
        )
    except sqlite3.IntegrityError:
        conn.rollback()
        flash("A review for this service already exists.", "info")
    finally:
        conn.close()
    return redirect(url_for("owner_applications") + "#applications-approved")


# Delete service listing (and all associated applications and reviews)
@app.route("/owner/services/<int:sid>/delete", methods=["POST"])
def owner_service_delete(sid):
    uid = session.get("user_id")
    conn = get_db()
    try:
        # Keep the ownership check and deletion in one transaction
        conn.execute("BEGIN IMMEDIATE")

        # Retrieve service type and owner username
        service = conn.execute(
            """
            SELECT s.service_type, u.username AS owner_name
            FROM services s
            INNER JOIN users u ON s.owner_id = u.user_id
            WHERE s.service_id = ?
            AND s.owner_id = ?
            AND lower(s.status) = 'pending'
            """,
            (sid, uid),
        ).fetchone()

        if not service:
            flash("No post found.", "danger")
            return redirect(url_for("owner_services"))

        # Retrieve pending applicants before deleting the service
        applicants = conn.execute(
            """
            SELECT sitter_id
            FROM applications
            WHERE service_id = ?
            AND lower(status) = 'pending'
            """,
            (sid,),
        ).fetchall()  # Fetch all pending applicants for the service

        # Delete all related records in a single transaction to maintain database integrity.
        conn.execute("DELETE FROM applications WHERE service_id = ?", (sid,))
        conn.execute(
            "DELETE FROM reviews WHERE service_id = ?",
            (sid,),
        )
        conn.execute(
            "DELETE FROM services WHERE service_id = ? AND owner_id = ? AND lower(status) = 'pending'",
            (sid, uid),
        )
        conn.commit()
        flash("Post deleted.", "success")
    finally:
        conn.close()

        # Notify all pending applicants when owner deletes the post
    for applicant in applicants:
        create_notification(
            applicant["sitter_id"],
            f"The {service['service_type']} service you applied for "
            f"has been deleted by {service['owner_name']}. "
            "Browse other available posts to find your next job.",
            "warning",
        )
    return redirect(url_for("owner_services"))


# Edit service description
@app.route("/owner/services/<int:sid>/description", methods=["POST"])
def owner_service_patch_desc(sid):
    uid = session.get("user_id")
    desc = (request.form.get("description") or "").strip()
    conn = get_db()
    try:
        cur = conn.execute(
            """
            UPDATE services SET description = ?
            WHERE service_id = ? AND owner_id = ?
            AND lower(status) = 'pending'
            """,
            (desc, sid, uid),
        )
        conn.commit()
        if cur.rowcount:
            flash("Description updated.", "success")
        else:
            flash("Could not update description.", "danger")
    finally:
        conn.close()
    return redirect(url_for("owner_services"))


@app.route("/owner/create-service", methods=["GET", "POST"])
def create_service():
    if request.method == "POST":
        uid = session.get("user_id")
        pet_type = request.form.get("pet_type")
        service_type = request.form.get("service_type")
        try:
            n_pets = int(request.form.get("number_of_pets") or 0)
        except ValueError:
            n_pets = 0
        service_date = (request.form.get("service_date") or "").strip()
        service_time = (request.form.get("service_time") or "").strip()
        duration = (request.form.get("duration") or "").strip()
        location = request.form.get("location")
        try:
            salary = float(request.form.get("salary") or 0)
        except ValueError:
            salary = 0.0
        description = (request.form.get("description") or "").strip()
        # Full address is optional — owner may leave it blank and contact sitter directly.
        # It is stored privately and only shown to the approved sitter (never shown on the public listing).

        # Initiallize pickup and destination addresses for Pet Taxi to empty strings.
        # 如果没有初始化，普通 Service 执行 SQL 时可能出现 UnboundLocalError
        full_address = (request.form.get("full_address") or "").strip()

        pickup_address = ""
        destination_address = ""

        # For Pet Taxi, pickup and destination addresses are required and must be validated.
        if service_type == "Pet Taxi":
            pickup_address = (request.form.get("pickup_address") or "").strip()
            destination_address = (
                request.form.get("destination_address") or ""
            ).strip()
            if not pickup_address or not destination_address:
                flash(
                    "Please enter both pickup and destination addresses.",
                    "danger",
                )
                return render_template("create_service.html"), 400
            if len(pickup_address) > 255 or len(destination_address) > 255:
                flash(
                    "Pickup and destination addresses must be 255 characters or fewer.",
                    "danger",
                )
                return render_template("create_service.html"), 400
            # replace full_address
            full_address = ""

        # Whitelists keep options aligned with dropdown UI and protect DB integrity.
        allowed_pet = {"Dog", "Cat", "Rabbit", "Bird"}
        allowed_svc = {
            "Pet Sitting",
            "Pet Day Care",
            "Pet Taxi",
            "Pet Training",
            "Dog Walking",
        }
        allowed_loc = {
            "Petaling Jaya",
            "Bukit Bintang",
            "Bukit Jalil",
            "Puchong",
            "Cheras",
            "other",
        }
        if (
            pet_type not in allowed_pet
            or service_type not in allowed_svc
            or location not in allowed_loc
            or n_pets < 1
            or salary <= 0
            or not service_date
            or not service_time
            or duration not in SERVICE_DURATION_TO_TIMEDELTA
        ):
            flash("Please fill all required fields with valid values.", "danger")
            return render_template("create_service.html"), 400

        start_dt = _parse_service_start(service_date, service_time)
        if not start_dt:
            flash("Please enter a valid service date and time.", "danger")
            return render_template("create_service.html"), 400
        now_kl = datetime.now(KL_TZ).replace(tzinfo=None)
        if start_dt <= now_kl:
            flash("Service date and time must be in the future.", "danger")
            return render_template("create_service.html"), 400
        # Store canonical 24-hour time so comparisons are consistent.
        service_time = start_dt.strftime("%H:%M")

        conn = get_db()
        try:
            # Store the service listing in the database with status 'pending' for sitters to apply.
            conn.execute(
                """
                INSERT INTO services (
                    owner_id, pet_type, service_type, number_of_pets,
                    service_date, service_time, duration, location, salary,
                    description, status, full_address, pickup_address, destination_address
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    uid,
                    pet_type,
                    service_type,
                    n_pets,
                    service_date,
                    service_time,
                    duration,
                    location,
                    salary,
                    description,
                    full_address or None,
                    pickup_address or None,
                    destination_address or None,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        flash("Your service posted. Sitters can now apply.", "success")
        return redirect(url_for("owner_services"))

    return render_template("create_service.html")


# endregion


# region 13. Owner applications, approval and rejection


# Get the sitter rating and review for owner to view
def _fetch_sitter_reputation_bundle(conn, sitter_id):
    """Average rating, count, and up to 3 most recent review snippets for a sitter."""

    # Fetch the average rating and count of reviews for the sitter.
    agg = conn.execute(
        """SELECT AVG(rating) AS avg_r, COUNT(*) AS c
        FROM reviews
        WHERE sitter_id = ?
        """,
        (sitter_id,),
    ).fetchone()

    # Calculate average rating and count, rounding to 1 decimal place for display.
    cnt = int(agg["c"] or 0)
    avg = None
    if cnt > 0 and agg["avg_r"] is not None:
        avg = round(float(agg["avg_r"]), 1)

    # Display up to 3 most recent reviews for the sitter, ordered by creation date descending.
    rev_rows = conn.execute(
        """
        SELECT rating, review_comment, created_at
        FROM reviews
        WHERE sitter_id = ?
        ORDER BY datetime(created_at) DESC
        LIMIT 3
        """,
        (sitter_id,),
    ).fetchall()
    past = []
    for rr in rev_rows:
        ts = _utc_ts_bundle_for_display(rr["created_at"])
        past.append(
            {
                "rating": int(rr["rating"]),
                "comment": (rr["review_comment"] or "").strip(),
                "createdAtIso": ts["iso"],
                "createdAtLabelKl": ts["labelKl"],
            }
        )
    return {"avgRating": avg, "reviewCount": cnt, "pastReviews": past}


# Fetch all the applications for a given owner, including sitter info and review eligibility.
# sent to owner_applications.html for rendering.
# sent to owner_application json API for dynamic updates.
def fetch_owner_applications_payload(owner_id):
    if not owner_id:
        return []
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT a.application_id, a.service_id AS job_service_id, a.sitter_id,
                   a.applicant_name, a.applicant_phone,
                   a.applicant_gender, a.experience_years, a.applicant_age,
                   a.short_description, a.status, s.service_type, s.pet_type, s.number_of_pets,
                   s.status AS service_status,
                   u.email AS sitter_email,
                   u.avatar_filename AS sitter_avatar_filename
            FROM applications a
            INNER JOIN services s ON s.service_id = a.service_id
            INNER JOIN users u ON u.user_id = a.sitter_id
            WHERE s.owner_id = ?
            ORDER BY a.application_id DESC
            """,
            (owner_id,),
        ).fetchall()
        sitter_ids = {int(r["sitter_id"]) for r in rows}
        rep_map = {
            sid: _fetch_sitter_reputation_bundle(conn, sid) for sid in sitter_ids
        }
        out = []
        for r in rows:
            ey = r["experience_years"]
            exp = f"{int(ey)} years" if ey is not None else "—"
            sitter_user_id = int(r["sitter_id"])
            rep = rep_map.get(sitter_user_id) or {
                "avgRating": None,
                "reviewCount": 0,
                "pastReviews": [],
            }
            svc_st = (r["service_status"] or "").lower()
            app_raw = (r["status"] or "").lower()
            job_id = int(r["job_service_id"])

            review_eligible = False
            has_review = False
            my_rating = None
            my_comment = ""
            my_ts = {"iso": "", "labelKl": ""}
            if app_raw == "approved" and svc_st == "completed":
                svc_row = conn.execute(
                    """
                    SELECT approved_sitter_id FROM services
                    WHERE service_id = ? AND owner_id = ?
                    """,
                    (job_id, owner_id),
                ).fetchone()
                if svc_row and svc_row["approved_sitter_id"]:
                    review_eligible = True
                    rev = conn.execute(
                        """
                        SELECT rating, review_comment, created_at
                        FROM reviews
                        WHERE service_id = ?
                        """,
                        (job_id,),
                    ).fetchone()
                    if rev:
                        has_review = True
                        my_rating = int(rev["rating"])
                        my_comment = (rev["review_comment"] or "").strip()
                        my_ts = _utc_ts_bundle_for_display(rev["created_at"])

            age_val = r["applicant_age"]
            try:
                age_disp = str(int(age_val)) if age_val is not None else "—"
            except (TypeError, ValueError):
                age_disp = "—"

            rec = {
                "applicationId": r["application_id"],
                "serviceId": job_id,
                "serviceStatus": svc_st,
                "sitterId": sitter_user_id,
                "name": r["applicant_name"],
                "gender": r["applicant_gender"] or "—",
                "age": age_disp,
                "experience": exp,
                "avgRating": rep["avgRating"],
                "reviewCount": rep["reviewCount"],
                "pastReviews": rep["pastReviews"],
                "serviceType": r["service_type"],
                "petType": r["pet_type"] or "",
                "pets": int(r["number_of_pets"] or 0) or 1,
                "status": _status_title(r["status"]),
                "description": (r["short_description"] or "").strip(),
                # Privacy: owner can view sitter phone only after this application is approved.
                "phone": (r["applicant_phone"] or "") if app_raw == "approved" else "",
                "phoneLocked": app_raw != "approved",
                "email": (r["sitter_email"] or "").strip(),
                "avatarUrl": _avatar_url_for_storage(r["sitter_avatar_filename"]),
                "reviewEligible": review_eligible,
                "hasReview": has_review,
            }
            if has_review:
                rec["myReviewRating"] = my_rating
                rec["myReviewComment"] = my_comment
                rec["myReviewAtIso"] = my_ts["iso"]
                rec["myReviewAtLabelKl"] = my_ts["labelKl"]
            out.append(rec)
        return out
    finally:
        conn.close()


@app.route("/owner/applications")
def owner_applications():
    uid = session.get("user_id")
    apps = fetch_owner_applications_payload(uid)
    return render_template(
        "owner_applications.html",
        owner_applications_payload=apps,
    )


@app.route("/owner/applications/<int:aid>/approve", methods=["POST"])
# Use application ID (aid)
def owner_application_approve(aid):
    owner_id = session.get("user_id")
    sitter_id = None
    svc_label = ""
    notify_not_selected_sitter_ids = []
    conn = get_db()
    try:
        # Serialize booking decisions so concurrent approvals cannot double-book a sitter.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT a.application_id, a.sitter_id, a.service_id, s.owner_id,
                   s.service_type, s.pet_type, s.service_date, s.service_time,
                   s.duration, s.status AS service_status, a.status AS application_status
            FROM applications a
            INNER JOIN services s ON s.service_id = a.service_id
            WHERE a.application_id = ?
            """,
            (aid,),
        ).fetchone()

        # Ownership validation
        if not row or row["owner_id"] != owner_id:
            flash("Application not found.", "danger")
            return redirect(url_for("owner_applications"))
        sid = row["service_id"]
        sitter_id = row["sitter_id"]

        # Status Validation
        if row["service_status"] != "pending" or row["application_status"] != "pending":
            flash("This application is no longer available for approval.", "warning")
            return redirect(url_for("owner_applications"))
        time_error = _sitter_booking_time_error(conn, sitter_id, row, sid)
        if time_error:
            flash("Cannot approve this sitter. " + time_error, "danger")
            return redirect(url_for("owner_applications"))
        svc_label = f"{row['service_type']} ({row['pet_type']})"
        # Only notify sitters still pending for this job — already-rejected sitters were
        # notified when the owner rejected them; do not send a duplicate when another wins.

        # Auto reject all other pending applications for this service and notify those sitters that they were not selected.
        pending_other = conn.execute(
            """
            SELECT sitter_id FROM applications
            WHERE service_id = ? AND application_id != ? AND lower(status) = 'pending'
            """,
            (sid, aid),
        ).fetchall()
        notify_not_selected_sitter_ids = [
            int(rr["sitter_id"]) for rr in pending_other if rr["sitter_id"]
        ]
        # CRUD : Update the applications and services tables to reflect the approval decision.
        # Reject
        conn.execute(
            "UPDATE applications SET status = 'rejected' WHERE service_id = ? AND application_id != ?",
            (sid, aid),
        )
        # Approve
        conn.execute(
            "UPDATE applications SET status = 'approved' WHERE application_id = ?",
            (aid,),
        )
        # Assign the sitter to the service and mark it as ongoing.
        conn.execute(
            """
            UPDATE services
            SET approved_sitter_id = ?, status = 'ongoing'
            WHERE service_id = ? AND owner_id = ?
            """,
            (sitter_id, sid, owner_id),
        )
        conn.commit()
        flash(
            "Application approved. The sitter is assigned to this service.", "success"
        )
    finally:
        conn.close()
        # Notify the approved sitter and all other pending sitters that they were not selected.
    if sitter_id:
        create_notification(
            sitter_id,
            f"You're booked! The pet parent chose you for their {svc_label} request. "
            "Check Applications for date, time, and any notes they left.",
            "success",
        )

    not_selected_msg = f"Your application for the {svc_label} was not selected."
    # loop through the list of sitters who were not selected and send them a notification
    for other_sitter_id in notify_not_selected_sitter_ids:
        if sitter_id and int(other_sitter_id) == int(sitter_id):
            continue
        create_notification(other_sitter_id, not_selected_msg, "info")
    return redirect(url_for("owner_applications"))


@app.route("/owner/applications/<int:aid>/reject", methods=["POST"])
def owner_application_reject(aid):
    owner_id = session.get("user_id")
    sitter_id = None
    svc_label = ""
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT a.application_id, a.sitter_id, s.owner_id, s.service_type, s.pet_type, s.status AS service_status, a.status AS application_status
            FROM applications a 
            INNER JOIN services s ON s.service_id = a.service_id
            WHERE a.application_id = ?
            """,
            (aid,),
        ).fetchone()
        if not row or row["owner_id"] != owner_id:
            flash("Application not found.", "danger")
            return redirect(url_for("owner_applications"))

        if row["service_status"] != "pending" or row["application_status"] != "pending":
            flash("Application cannot be rejected.", "danger")
            return redirect(url_for("owner_applications"))

        sitter_id = row["sitter_id"]
        svc_label = f"{row['service_type']} ({row['pet_type']})"
        conn.execute(
            "UPDATE applications SET status = 'rejected' WHERE application_id = ?",
            (aid,),
        )
        conn.commit()
        flash("Application rejected.", "info")
    finally:
        conn.close()
    if sitter_id:
        create_notification(
            sitter_id,
            f"Your application for the {svc_label} was not selected.",
            "info",
        )
    return redirect(url_for("owner_applications"))


# endregion


# region 14. Admin dashboard and activity data
ADMIN_SERVICE_TYPE_ORDER = (
    "Pet Sitting",
    "Pet Day Care",
    "Pet Taxi",
    "Pet Training",
    "Dog Walking",
)


# calculate days since registration for admin dashboard stats, inclusive of signup day
def _joined_days_since_registration(created_at_raw):
    """Calendar days on Paw Hub, inclusive of signup day (minimum 1)."""
    if created_at_raw is None:
        return 1
    s = str(created_at_raw).strip()
    if not s:
        return 1
    try:
        if "T" in s:
            d = datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        else:
            d = datetime.strptime(  # strptime convert the string to datetime object,that python can understand.
                s[:10],
                "%Y-%m-%d",  #  # first 10 chars = YYYY-MM-DD, result eg : "2026-12-01"
            ).date()  # only take the date part, ignore time
    except ValueError:
        return 1
    today = datetime.now(timezone.utc).date()
    return max(1, (today - d).days + 1)  # +1 to include the signup day itself


def _format_activity_timestamp(ts):
    if ts is None:
        return ""
    s = str(ts).strip()
    if not s:
        return ""
    try:
        head = s[:19]
        dt_utc = datetime.strptime(head, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        dt_kl = dt_utc.astimezone(KL_TZ)
        return dt_kl.strftime("%d %b %Y, %I:%M %p")
    except ValueError:
        return s


def _admin_completed_job_counts(conn):
    """Completed jobs by service type, highest count first."""
    rows = conn.execute(
        """
        SELECT service_type AS st, COUNT(*) AS c
        FROM services
        WHERE lower(status) = 'completed'
        GROUP BY service_type
        ORDER BY c DESC
        """
    ).fetchall()
    counts = {row["st"]: int(row["c"]) for row in rows}
    for label in ADMIN_SERVICE_TYPE_ORDER:
        counts.setdefault(label, 0)
    return counts


def fetch_admin_dashboard_payload():
    """Aggregates for admin dashboard (SQLite)."""
    conn = get_db()
    try:
        # "Users" for admin stats = owners + sitters only (excludes admin accounts)
        total_users = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM users WHERE email_verified = 1 AND lower(role) IN ('owner', 'sitter')"
            ).fetchone()["c"]
        )

        total_owners = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM users WHERE email_verified = 1 AND lower(role) = 'owner'"
            ).fetchone()["c"]
        )
        total_sitters = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM users WHERE email_verified = 1 AND lower(role) = 'sitter'"
            ).fetchone()["c"]
        )

        # Completed jobs by service type, highest count first. Include all known service types even if zero.
        counts_by_type = _admin_completed_job_counts(conn)
        service_types = [
            {"label": label, "value": counts_by_type[label]}
            for label in dict.fromkeys((*ADMIN_SERVICE_TYPE_ORDER, *counts_by_type))
        ]

        activity_rows = conn.execute(
            """
            SELECT username, role, created_at, user_id
            FROM users
            WHERE email_verified = 1 AND created_at IS NOT NULL
            ORDER BY datetime(created_at) DESC, user_id DESC
            LIMIT 3
            """
        ).fetchall()

        recent_activity = []
        today_kl = datetime.now(KL_TZ).date()
        for r in activity_rows:
            uname = (r["username"] or "").strip() or "A new user"
            ts_raw = str(r["created_at"] or "").strip()
            joined_when = "recently"
            try:
                dt_utc = datetime.strptime(ts_raw[:19], "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=timezone.utc
                )
                dt_kl = dt_utc.astimezone(KL_TZ)
                joined_when = (
                    "today"
                    if dt_kl.date() == today_kl
                    else dt_kl.strftime("on %d %b %Y")
                )
            except ValueError:
                pass

            recent_activity.append(
                {
                    "summary": f"{uname} had joined Paw Hub {joined_when}.",
                    "timeLabel": _format_activity_timestamp(r["created_at"]),
                    "kind": "user",
                }
            )

        return {
            "totalUsers": total_users,
            "totalOwners": total_owners,
            "totalSitters": total_sitters,
            "serviceTypes": service_types,
            "recentActivity": recent_activity,
        }
    finally:
        conn.close()


def get_admin_dashboard_context():
    return {
        "admin_display_name": session.get("display_name") or "Admin",
        "admin_dashboard_payload": fetch_admin_dashboard_payload(),
    }


@app.route("/admin/dashboard")
def admin_dashboard():
    return render_template("admin_dashboard.html", **get_admin_dashboard_context())


# endregion


# region 15. Admin user management
def _admin_user_search_blob(**parts):
    chunks = []
    for v in parts.values():
        if v is None:
            continue
        s = str(v).strip()
        if s and s != "—":
            chunks.append(s)
    return re.sub(r"\s+", " ", " ".join(chunks)).lower()


def _admin_rating_star_glyphs(numeric):
    if numeric is None:
        return ""
    try:
        n = int(round(min(5, max(0, float(numeric)))))
    except (TypeError, ValueError):
        return ""
    return "\u2605" * n + "\u2606" * (5 - n)


def _admin_user_row_dict(row, review_avg, review_text, is_suspended, *, role_key):
    g = row["gender"]
    gender_display = g if g else "—"
    avg = review_avg
    rating_numeric = None
    if avg is not None:
        try:
            rating_numeric = float(avg)
        except (TypeError, ValueError):
            rating_numeric = None
    if rating_numeric is not None:
        rating_label = f"{rating_numeric:.1f}"
    else:
        rating_label = "—"
    rev = (review_text or "").strip() or "—"
    role_label = "Pet Owner" if role_key == "owner" else "Pet Sitter"
    return {
        "userId": row["user_id"],
        "username": row["username"],
        "email": row["email"],
        "phone": row["phone_number"],
        "gender": gender_display,
        "ratingLabel": rating_label,
        "ratingNumeric": rating_numeric,
        "starGlyphs": _admin_rating_star_glyphs(rating_numeric),
        "reviewSummary": rev,
        "isSuspended": bool(is_suspended),
        "roleKey": role_key,
        "roleLabel": role_label,
        "searchBlob": _admin_user_search_blob(
            username=row["username"],
            email=row["email"],
            phone=row["phone_number"],
            gender=gender_display,
            review=rev,
            role=role_label,
        ),
    }


def fetch_admin_users_lists():
    """Pet owners and sitters (SQLite). Sitters include review aggregates; owners do not."""
    conn = get_db()
    try:
        sitter_review = {}
        for r in conn.execute(
            """
            SELECT sitter_id AS uid,
                   AVG(rating) AS avg_r,
                   GROUP_CONCAT(TRIM(COALESCE(review_comment, '')), char(10)) AS txt
            FROM reviews
            GROUP BY sitter_id
            """
        ):
            uid = r["uid"]
            parts = [p.strip() for p in (r["txt"] or "").split("\n") if p.strip()]
            merged = " · ".join(parts) if parts else ""
            sitter_review[uid] = {"avg": r["avg_r"], "text": merged}

        pet_owners = []
        for row in conn.execute(
            """
            SELECT user_id, username, email, phone_number, gender, role, is_suspended
            FROM users
            WHERE email_verified = 1 AND lower(role) = 'owner'
            ORDER BY lower(username)
            """
        ):
            pet_owners.append(
                _admin_user_row_dict(
                    row,
                    None,
                    None,
                    row["is_suspended"],
                    role_key="owner",
                )
            )

        pet_sitters = []
        for row in conn.execute(
            """
            SELECT user_id, username, email, phone_number, gender, role, is_suspended
            FROM users
            WHERE email_verified = 1 AND lower(role) = 'sitter'
            ORDER BY lower(username)
            """
        ):
            agg = sitter_review.get(row["user_id"], {})
            pet_sitters.append(
                _admin_user_row_dict(
                    row,
                    agg.get("avg"),
                    agg.get("text"),
                    row["is_suspended"],
                    role_key="sitter",
                )
            )

        return pet_owners, pet_sitters
    finally:
        conn.close()


## Admin users page context for rendering,
def get_admin_users_context():
    owners, sitters = fetch_admin_users_lists()
    rows = sorted(owners + sitters, key=lambda r: r["username"].lower())
    return {
        "admin_pet_owners": owners,
        "admin_pet_sitters": sitters,
        "admin_users_rows": rows,
        "admin_users_count": len(rows),
    }


@app.route("/admin/users")
def admin_users():
    return render_template("admin_users.html", **get_admin_users_context())


@app.route("/admin/users/<int:uid>/suspend", methods=["POST"])
def admin_user_suspend(uid):
    admin_id = session.get("user_id")
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT role, is_suspended FROM users WHERE user_id = ?",
            (uid,),
        ).fetchone()
        if not row:
            flash("User not found.", "danger")
        elif (row["role"] or "").lower() == "admin":
            flash("Administrator accounts cannot be suspended.", "warning")
        elif admin_id is not None and uid == admin_id:
            flash("You cannot suspend your own account.", "warning")
        elif row["is_suspended"]:
            flash("This account is already suspended.", "info")
        else:
            conn.execute(
                "UPDATE users SET is_suspended = 1 WHERE user_id = ?",
                (uid,),
            )
            conn.commit()
            flash(
                "User has been suspended. They cannot sign in until reactivated.",
                "success",
            )
    finally:
        conn.close()
    return redirect(url_for("admin_users"))


@app.route("/admin/users/<int:uid>/unsuspend", methods=["POST"])
def admin_user_unsuspend(uid):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT role, is_suspended FROM users WHERE user_id = ?",
            (uid,),
        ).fetchone()
        if not row:
            flash("User not found.", "danger")
        elif (row["role"] or "").lower() == "admin":
            flash("Administrator accounts are managed separately.", "warning")
        elif not row["is_suspended"]:
            flash("This account is already active.", "info")
        else:
            conn.execute(
                "UPDATE users SET is_suspended = 0 WHERE user_id = ?",
                (uid,),
            )
            conn.commit()
            flash("User has been reactivated. They can sign in again.", "success")
    finally:
        conn.close()
    return redirect(url_for("admin_users"))


# endregion


# region 16. Admin applications
def _admin_application_status_label(st):
    s = (st or "").lower()
    if s == "approved":
        return "Approved"
    if s == "rejected":
        return "Rejected"
    return "Pending"


def fetch_admin_applications_rows():
    """All applications with service and user names for the admin applications page (SQLite)."""
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT
                a.application_id,
                a.applicant_name,
                a.applicant_phone,
                a.applicant_gender,
                a.experience_years,
                a.applicant_age,
                a.short_description,
                a.status,
                a.applied_at,
                s.service_id,
                s.service_type,
                s.pet_type,
                s.location,
                s.service_date,
                o.username AS owner_username,
                sit.username AS sitter_username,
                review.rating AS service_rating
            FROM applications a
            INNER JOIN services s ON s.service_id = a.service_id
            INNER JOIN users o ON o.user_id = s.owner_id
            INNER JOIN users sit ON sit.user_id = a.sitter_id
            LEFT JOIN reviews review ON review.service_id = a.service_id
                AND review.sitter_id = a.sitter_id
            ORDER BY a.application_id DESC
            """
        ).fetchall()
        out = []
        for r in rows:
            desc = (r["short_description"] or "").strip()
            st_label = _admin_application_status_label(r["status"])
            title = f"{r['pet_type']} · {r['service_type']}"
            applicant_nm = (r["applicant_name"] or "").strip()
            sitter_acct = (r["sitter_username"] or "").strip()
            try:
                app_age = (
                    int(r["applicant_age"]) if r["applicant_age"] is not None else None
                )
            except (TypeError, ValueError):
                app_age = None
            applied = r["applied_at"]
            date_display = (
                _format_activity_timestamp(applied)
                if applied
                else _format_service_date(r["service_date"])
            )
            owner_nm = r["owner_username"] or "—"
            sitter_nm = applicant_nm or sitter_acct or "—"
            stype = r["service_type"] or "—"
            out.append(
                {
                    "applicationId": int(r["application_id"]),
                    "id": str(r["application_id"]),
                    "serviceTitle": title,
                    "ownerName": owner_nm,
                    "sitterName": sitter_nm,
                    "serviceType": stype,
                    "date": date_display,
                    "status": st_label,
                    "message": desc or "No message provided.",
                    "rating": r["service_rating"],
                    "applicantPhone": (r["applicant_phone"] or "").strip(),
                    "applicantAge": app_age,
                    "sitterAccountName": sitter_acct or "—",
                    "location": r["location"] or "—",
                    "searchBlob": _admin_user_search_blob(
                        svc=title,
                        owner=owner_nm,
                        sitter=sitter_nm,
                        stype=stype,
                        status=st_label,
                        msg=desc,
                    ),
                }
            )
        return out
    finally:
        conn.close()


def get_admin_applications_context():
    return {"admin_applications_rows": fetch_admin_applications_rows()}


@app.route("/admin/applications")
def admin_applications():
    return render_template(
        "admin_applications.html", **get_admin_applications_context()
    )


@app.route("/admin/applications/<int:aid>/delete", methods=["POST"])
def admin_application_delete(aid):
    conn = get_db()
    try:
        cur = conn.execute(
            "DELETE FROM applications WHERE application_id = ?",
            (aid,),
        )
        conn.commit()
        if cur.rowcount:
            flash("Application removed.", "success")
        else:
            flash("Application not found.", "danger")
    finally:
        conn.close()
    return redirect(url_for("admin_applications"))


# endregion


# region 17. Admin analytics


# get the current month key in YYYY-MM format for admin analytics
def _admin_current_month_key():
    now = datetime.now()
    return f"{now.year:04d}-{now.month:02d}"


# Arrange the months
def _admin_month_key_range(start_ym, end_ym):
    start = datetime.strptime(
        start_ym + "-01", "%Y-%m-%d"
    )  # convert string to datetime object, -01 is added to add day to the string so that it can be parsed as a date. The format "%Y-%m-%d" specifies that the input string is in the format of year-month-day.
    end = datetime.strptime(end_ym + "-01", "%Y-%m-%d")
    if start > end:
        start, end = end, start

    out = []
    y, m = start.year, start.month
    end_y, end_m = end.year, end.month

    # Loop through the months from the start month to the end month, appending each month in YYYY-MM format to the output list.
    while (y, m) <= (end_y, end_m):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        # If the month exceeds 12, reset to January and increment the year.
        if m == 13:
            m = 1
            y += 1
    return out


# Format the month key into a human-readable label for admin analytics
def _admin_month_label(ym_key):
    return datetime.strptime(ym_key + "-01", "%Y-%m-%d").strftime("%b %Y")


def fetch_admin_analytics_payload():
    """Aggregates for admin analytics (SQLite)"""
    conn = get_db()
    try:
        total_services = int(
            conn.execute("SELECT COUNT(*) AS c FROM services").fetchone()["c"]
        )
        total_apps = int(
            conn.execute("SELECT COUNT(*) AS c FROM applications").fetchone()["c"]
        )
        total_reviews = int(
            conn.execute("SELECT COUNT(*) AS c FROM reviews").fetchone()["c"]
        )

        registrations = {}
        for row in conn.execute(
            # strftime is used to format the created_at timestamp into a year-month string (YYYY-MM) for grouping registrations by month. The '+8 hours' adjustment is applied to account for timezone differences, ensuring that the registration counts reflect the correct local time in Kuala Lumpur (UTC+8).
            """
            SELECT strftime('%Y-%m', created_at, '+8 hours') AS ym, COUNT(*) AS c
            FROM users
            WHERE email_verified = 1 AND role IN ('owner', 'sitter') AND created_at IS NOT NULL
            GROUP BY ym
            """
        ):
            # append into the registrations dictionary with the year-month as the key and the count of registrations as the value.
            if row["ym"]:
                registrations[row["ym"]] = int(row["c"])

        # Determine the range of months to display in the analytics, from the earliest registration month to the current month.
        # if there are no registrations, use the current month as the start month.
        current_ym = _admin_current_month_key()
        active_months = sorted(
            registrations
        )  # the earliest month is the first element in the sorted list of registration months.
        start_ym = active_months[0] if active_months else current_ym
        keys = _admin_month_key_range(start_ym, current_ym)

        # Display monthly registration counts
        monthly_registrations = [
            {
                "ym": ym,
                "label": _admin_month_label(ym),
                "users": registrations.get(ym, 0),
            }
            for ym in keys
        ]  # give to admin_analytics.html and admin_analytics.js to render the monthly registration chart.

        # Query sitters by average rating, review count, then alphabetical username.
        sitter_rows = conn.execute(
            """
            SELECT u.username AS un, u.user_id,
                   AVG(r.rating) AS avg_r, COUNT(*) AS n
            FROM reviews r
            INNER JOIN users u ON u.user_id = r.sitter_id
            WHERE u.role = 'sitter'
            GROUP BY r.sitter_id
            ORDER BY avg_r DESC, n DESC, u.username COLLATE NOCASE, u.user_id
            """
        ).fetchall()

        # Keep exactly three sitters in the top list.
        top_sitters = []
        attention_sitters = []
        for position, row in enumerate(sitter_rows, start=1):
            score = (float(row["avg_r"]), int(row["n"]))
            sitter = {
                "username": row["un"],
                "avgRating": round(score[0], 2),
                "reviewCount": score[1],
                "rank": position,
            }
            # Keep list length at three. SQL orders equal ratings alphabetically.
            if len(top_sitters) < 3:
                top_sitters.append(sitter)
            if score[0] < 3:
                attention_sitters.append(sitter)
        attention_sitters.sort(key=lambda sitter: sitter["avgRating"])

        # Most popular services rank
        popular_services = [
            {"serviceType": label, "count": count}
            for label, count in _admin_completed_job_counts(conn).items()
        ]

        popular_name = "—"
        if popular_services and popular_services[0]["count"] > 0:
            popular_name = popular_services[0]["serviceType"]

        payload = {
            "totalServices": total_services,
            "totalApplications": total_apps,
            "totalReviews": total_reviews,
            "popularServiceName": popular_name,
            "monthlyRegistrations": monthly_registrations,
            "topSitters": top_sitters,
            "attentionSitters": attention_sitters,
            "popularServices": popular_services,
        }
        return payload
    finally:
        conn.close()


def get_admin_analytics_context():
    return {"admin_analytics_payload": fetch_admin_analytics_payload()}


@app.route("/admin/analytics")
def admin_analytics():
    return render_template("admin_analytics.html", **get_admin_analytics_context())


# endregion


# region 18. Sitter dashboard
# Sitter dashboard: same five types (counts = completed jobs as assigned sitter).
SITTER_DASHBOARD_SERVICE_TYPES = OWNER_DASHBOARD_SERVICE_TYPES


def fetch_sitter_dashboard_stats(user_id):
    """Counts from DB for the logged-in sitter (new users → zeros / empty)."""
    if not user_id:
        return {
            "joinedServices": 0,
            "myRating": None,
            "applicationStatus": {"pending": 0, "approved": 0, "rejected": 0},
            "serviceCategoriesJoined": [
                {"label": t, "value": 0} for t in SITTER_DASHBOARD_SERVICE_TYPES
            ],
        }
    conn = get_db()
    try:
        joined = conn.execute(
            "SELECT COUNT(*) AS c FROM services WHERE approved_sitter_id = ?",
            (user_id,),
        ).fetchone()["c"]

        avg_row = conn.execute(
            "SELECT AVG(rating) AS avg_r FROM reviews WHERE sitter_id = ?",
            (user_id,),
        ).fetchone()["avg_r"]

        # Bar chart counts for the sitter dashboard: pending / approved / rejected applications.
        app_status = {"pending": 0, "approved": 0, "rejected": 0}
        for row in conn.execute(
            """
            SELECT status AS st, COUNT(*) AS c
            FROM applications
            WHERE sitter_id = ?
            GROUP BY status
            """,
            (user_id,),
        ):
            key = (row["st"] or "").lower()
            if key in app_status:
                app_status[key] = int(row["c"])

        # Count completed jobs by service type for the sitter dashboard chart.
        counts_by_type = {}
        for row in conn.execute(
            """
            SELECT s.service_type AS st, COUNT(*) AS c
            FROM services s
            WHERE s.approved_sitter_id = ? AND lower(s.status) = 'completed'
            GROUP BY s.service_type
            """,
            (user_id,),
        ):
            counts_by_type[row["st"]] = int(row["c"])

        categories = [
            {"label": name, "value": counts_by_type.get(name, 0)}
            for name in SITTER_DASHBOARD_SERVICE_TYPES
        ]

        my_rating = None
        if avg_row is not None:
            my_rating = round(float(avg_row), 1)

        return {
            "joinedServices": int(joined),
            "myRating": my_rating,
            "applicationStatus": app_status,
            "serviceCategoriesJoined": categories,
        }
    finally:
        conn.close()


def fetch_sitter_daily_bookings(user_id, today):
    return fetch_daily_bookings(user_id, today, role="sitter")


def get_sitter_dashboard_context():
    uid = session.get("user_id")
    stats = fetch_sitter_dashboard_stats(uid)
    today = datetime.now(KL_TZ).date()
    return {
        "sitter_display_name": session.get("display_name") or "Member",
        "sitter_dashboard_payload": stats,
        "booking_role": "sitter",
        "daily_bookings": fetch_sitter_daily_bookings(uid, today),
        "daily_booking_date": today.strftime("%A, %d %B %Y"),
    }


@app.route("/sitter")
def sitter_dashboard():
    return render_template("sitter_dashboard.html", **get_sitter_dashboard_context())


# endregion


# region 19. Sitter service listings and applications
def _service_row_to_card_for_sitter(row):
    """Adds owner username and Pet Taxi addresses."""
    card = _service_row_to_card(row)
    card["ownerName"] = (row["owner_name"] or "").strip() or "Owner"

    if row["service_type"] == "Pet Taxi":
        card["pickupAddress"] = (row["pickup_address"] or "").strip()
        card["destinationAddress"] = (row["destination_address"] or "").strip()

    return card


def fetch_sitter_service_partition(sitter_id):
    if not sitter_id:
        return {"browse": [], "upcoming": [], "completed": []}
    conn = get_db()
    try:
        # Retrieve Pending Applications
        pending_rows = conn.execute(
            """
            SELECT service_id FROM applications
            WHERE sitter_id = ? AND lower(status) = 'pending'
            """,
            (sitter_id,),
        ).fetchall()

        pending_apply_ids = {int(r["service_id"]) for r in pending_rows}

        # Retrieve Rejected Applications
        rejected_rows = conn.execute(
            """
            SELECT service_id FROM applications
            WHERE sitter_id = ? AND lower(status) = 'rejected'
            """,
            (sitter_id,),
        ).fetchall()
        rejected_apply_ids = {int(r["service_id"]) for r in rejected_rows}

        # Browse Available Services
        browse_rows = conn.execute(
            """
            SELECT s.*, u.username AS owner_name
            FROM services s
            INNER JOIN users u ON u.user_id = s.owner_id
            WHERE s.status = 'pending' AND s.owner_id != ?
            ORDER BY s.service_id DESC
            """,
            (sitter_id,),
        ).fetchall()

        # Upcoming and Completed Services for the Sitter
        up_rows = conn.execute(
            """
            SELECT s.*, u.username AS owner_name
            FROM services s
            INNER JOIN users u ON u.user_id = s.owner_id
            WHERE s.approved_sitter_id = ? AND s.status IN ('approved', 'ongoing')
            ORDER BY s.service_id DESC
            """,
            (sitter_id,),
        ).fetchall()
        done_rows = conn.execute(
            """
            SELECT s.*, u.username AS owner_name
            FROM services s
            INNER JOIN users u ON u.user_id = s.owner_id
            WHERE s.approved_sitter_id = ? AND s.status = 'completed'
            ORDER BY s.service_id DESC
            """,
            (sitter_id,),
        ).fetchall()

        # Sitter Listing Classification Algorithm
        browse_cards = []
        for r in browse_rows:
            sid_svc = int(r["service_id"])
            if sid_svc in rejected_apply_ids:
                continue
            if _is_service_in_past(r):
                continue
            # continue means skip , so rejected and past services are not shown in browse cards
            card = _service_row_to_card_for_sitter(r)
            card["alreadyApplied"] = sid_svc in pending_apply_ids
            # service card will check and show Time Conflict error
            card["applicationBlockedReason"] = (
                _sitter_booking_time_error(
                    conn, sitter_id, r, sid_svc, include_pending=True
                )
                # if True, go to sitter_services.js
                if not card["alreadyApplied"]
                else None
            )
            browse_cards.append(card)
        upcoming_cards = []
        for r in up_rows:
            # Keep approved/ongoing jobs visible for sitter tracking even after start time.
            upcoming_cards.append(_service_row_to_card_for_sitter(r))
        return {
            "browse": browse_cards,
            "upcoming": upcoming_cards,
            "completed": [_service_row_to_card_for_sitter(r) for r in done_rows],
        }
    finally:
        conn.close()


def fetch_sitter_apply_defaults(user_id):
    """Prefill apply modal from account (username as display name)."""
    if not user_id:
        return {
            "name": "",
            "phone": "",
            "gender": "",
            "experienceYears": 0,
        }
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT username, phone_number, gender, experience_years
            FROM users WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()
        if not row:
            return {
                "name": "",
                "phone": "",
                "gender": "",
                "experienceYears": 0,
            }
        ey = row["experience_years"]
        try:
            exp = int(ey) if ey is not None else 0
        except (TypeError, ValueError):
            exp = 0
        g = (row["gender"] or "").strip()
        if g not in ("Male", "Female"):
            g = ""
        return {
            "name": (row["username"] or "").strip(),
            "phone": (row["phone_number"] or "").strip(),
            "gender": g,
            "experienceYears": max(0, min(60, exp)),
        }
    finally:
        conn.close()


@app.route("/sitter/services")
def sitter_services():
    uid = session.get("user_id")
    part = fetch_sitter_service_partition(uid)
    return render_template(
        "sitter_services.html",
        sitter_service_partition=part,
        sitter_apply_defaults=fetch_sitter_apply_defaults(uid),
    )


# Sitter apply job
@app.route("/sitter/services/<int:sid>/apply", methods=["POST"])
def sitter_apply_service(sid):
    sitter_id = session.get("user_id")
    if not sitter_id:
        flash("Please log in.", "danger")
        return redirect(url_for("login"))

    # Retrieve and Validate Application Data
    name = (request.form.get("applicant_name") or "").strip()
    phone = (request.form.get("applicant_phone") or "").strip()
    gender = (request.form.get("applicant_gender") or "").strip()
    desc = (request.form.get("short_description") or "").strip()

    try:
        exp = int(request.form.get("experience_years", "-1"))
    except (TypeError, ValueError):
        exp = -1
    try:
        age = int(request.form.get("applicant_age", "0"))
    except (TypeError, ValueError):
        age = 0

    # Collect validation errors
    errs = []
    if not name or len(name) > 120:
        errs.append("Name is required (max 120 characters).")
    if not phone or len(phone) > 12:
        errs.append("Phone number is required (max 12 characters).")
    if gender not in ("Male", "Female"):
        errs.append("Please select a gender.")
    if exp < 0 or exp > 60:
        errs.append("Please select years of experience (0–60).")
    if age < 1 or age > 120:
        errs.append("Please enter a valid age (1–120).")
    if _word_count(desc) > 100:
        errs.append("Short description must be 100 words or fewer.")

    if errs:
        flash(errs[0], "danger")
        return redirect(url_for("sitter_services"))

    # Check service availability and apply
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        svc = conn.execute(
            """
            SELECT owner_id, status, service_type, pet_type,
                   service_date, service_time, duration
            FROM services WHERE service_id = ?
            """,
            (sid,),
        ).fetchone()

        # prevent sitters from applying to their own services, and only allow applications for pending services
        if (
            not svc
            or svc["owner_id"] == sitter_id
            or (svc["status"] or "").lower() != "pending"
        ):
            flash("This listing is not available to apply for.", "danger")
            return redirect(url_for("sitter_services"))

        # Only allow one application per sitter per service
        dup = conn.execute(
            """
            SELECT 1 FROM applications
            WHERE service_id = ? AND sitter_id = ?
            LIMIT 1
            """,
            (sid, sitter_id),
        ).fetchone()
        if dup:
            flash("You have already applied for this service.", "warning")
            return redirect(url_for("sitter_services"))

        # Time conflict check: prevent sitters from applying to overlapping services (including pending applications)
        time_error = _sitter_booking_time_error(
            conn, sitter_id, svc, sid, include_pending=True
        )
        if time_error:
            flash(time_error, "danger")
            return redirect(url_for("sitter_services"))

        conn.execute(
            """
            INSERT INTO applications (
                service_id, sitter_id, applicant_name, applicant_phone,
                applicant_gender, experience_years, applicant_age,
                short_description, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                sid,
                sitter_id,
                name,
                phone,
                gender,
                exp,
                age,
                desc or None,
            ),
        )
        conn.commit()
        flash("Application sent. The owner will review it.", "success")
        owner_uid = int(svc["owner_id"])

        # Notify the owner that a new application has been submitted for their service
        create_notification(
            owner_uid,
            f"{name} would like to help with your {svc['service_type']} request for {svc['pet_type']}. "
            "Check out their application and get back to them!",
            "info",
        )
    except sqlite3.IntegrityError:
        conn.rollback()
        flash("You have already applied for this service.", "warning")
    finally:
        conn.close()
    return redirect(url_for("sitter_services"))


def fetch_sitter_applications_payload(sitter_id):
    if not sitter_id:
        return []
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT a.application_id, a.status,
                   s.service_type, s.pet_type, s.number_of_pets, s.service_date, s.service_time,
                   s.location, s.salary, s.full_address, s.pickup_address, s.destination_address,
                   o.username AS owner_name, o.phone_number AS owner_phone,
                   o.email AS owner_email,
                   o.avatar_filename AS owner_avatar_filename
            FROM applications a
            INNER JOIN services s ON s.service_id = a.service_id
            INNER JOIN users o ON o.user_id = s.owner_id
            WHERE a.sitter_id = ?
            ORDER BY a.application_id DESC
            """,
            (sitter_id,),
        ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "applicationId": r["application_id"],
                    "serviceType": r["service_type"],
                    "petType": r["pet_type"],
                    "pets": int(r["number_of_pets"] or 0) or 1,
                    "date": _format_service_date(r["service_date"]),
                    "time": r["service_time"] or "—",
                    "location": r["location"],
                    "salary": _salary_display(r["salary"]),
                    "ownerName": r["owner_name"],
                    "status": _status_title(r["status"]),
                    "ownerPhone": (r["owner_phone"] or "").strip(),
                    "ownerEmail": (r["owner_email"] or "").strip(),
                    "ownerAvatarUrl": _avatar_url_for_storage(
                        r["owner_avatar_filename"]
                    ),
                    # PRIVACY: Full address is only sent to the frontend if this application is 'approved'.
                    # For pending or rejected applications, fullAddress is returned as an empty string
                    # so the sitter cannot see the address until the owner officially approves them.
                    "pickupAddress": (
                        (r["pickup_address"] or "").strip()
                        if (r["status"] or "").lower() in {"pending", "approved"}
                        else ""
                    ),
                    "destinationAddress": (
                        (r["destination_address"] or "").strip()
                        if (r["status"] or "").lower() in {"pending", "approved"}
                        else ""
                    ),
                    "fullAddress": (
                        (r["full_address"] or "").strip()
                        if (r["status"] or "").lower() == "approved"
                        else ""
                    ),
                }
            )
        return out
    finally:
        conn.close()


@app.route("/sitter/applications")
def sitter_applications():
    uid = session.get("user_id")
    apps = fetch_sitter_applications_payload(uid)
    return render_template(
        "sitter_applications.html",
        sitter_applications_payload=apps,
    )


# endregion


# region 20. Chatbot messages
@app.route("/chatbot/message", methods=["POST"])
def chatbot_message():
    if not session.get("user_id") or session.get("role") not in {
        "owner",
        "sitter",
        "admin",
    }:
        return jsonify({"reply": "Your session has expired."}), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):  # Ensure JSON is an object
        return jsonify(reply="Invalid request."), 400
    message = payload.get("message")
    if (
        not isinstance(message, str) or not message.strip() or len(message) > 200
    ):  # Ensure message is a non-empty string and within character limit
        return jsonify(reply="Enter a question of up to 200 characters."), 400

    if (
        "history" in payload or "thread_id" in payload
    ):  # disallow frontend from sending history or thread_id to prevent tampering with the conversation context
        return jsonify(reply="Invalid request."), 400

    try:
        reply = reply_to(message.strip(), session["role"], session["user_id"])
        # reply to 调用 ai assistant to generate a response based on the user's message, role, and user ID. The reply is expected to be a string containing the assistant's response.

    except Exception as exc:
        app.logger.warning("Assistant unavailable (%s)", type(exc).__name__)
        return (
            jsonify(reply="The assistant is unavailable. Please try again later."),
            503,
        )
    return jsonify(
        reply=reply
    )  # Return the assistant's reply as a JSON response to the frontend, which can then display it in the chat interface.


# endregion


# region 21. Notification history and read status
def _format_notification_created_at(val):
    """Format notification timestamps to Kuala Lumpur local time."""
    if not val:
        return "—"
    s = str(val).strip().replace("T", " ")
    try:
        if len(s) >= 19:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        elif len(s) >= 16:
            dt = datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
        else:
            dt = datetime.strptime(s[:10], "%Y-%m-%d")
        dt_kl = dt.replace(tzinfo=timezone.utc).astimezone(KL_TZ)
        return dt_kl.strftime("%d %b %Y, %I:%M %p")
    except (ValueError, TypeError):
        return s[:19] if len(s) > 10 else "—"


# newest notification displayed on top
def fetch_notifications_for_user(user_id):
    if not user_id:
        return []
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT notification_id, title, message, notif_type, is_read, created_at
            FROM notifications
            WHERE user_id = ?
            ORDER BY notification_id DESC 
            """,
            (user_id,),
        ).fetchall()
        out = []
        for r in rows:
            ts = _utc_ts_bundle_for_display(r["created_at"])
            headline = _notification_title_fallback(r["notif_type"], r["message"])
            out.append(
                {
                    "notification_id": r["notification_id"],
                    "title": headline,
                    "message": r["message"],
                    "notif_type": r["notif_type"],
                    "is_read": int(r["is_read"] or 0),
                    "created_at": ts["labelKl"] or "—",
                    "created_at_iso": ts["iso"],
                }
            )
        return out
    finally:
        conn.close()


@app.route("/notifications")
def notifications():
    uid = session.get("user_id")
    rows = fetch_notifications_for_user(uid)
    return render_template("notifications.html", notifications=rows)


# Update notification read status (mark as read) for a specific notification ID
@app.route("/notifications/<int:nid>/read", methods=["POST"])
def notification_mark_read(nid):
    uid = session.get("user_id")
    conn = get_db()
    try:
        conn.execute(
            """
            UPDATE notifications SET is_read = 1
            WHERE notification_id = ? AND user_id = ?
            """,
            (nid, uid),
        )
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for("notifications"))


@app.route("/notifications/mark-all-read", methods=["POST"])
def notifications_mark_all_read():
    uid = session.get("user_id")
    conn = get_db()
    try:
        conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE user_id = ?",
            (uid,),
        )
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for("notifications"))


@app.route("/api/notifications")
def api_notifications_list():
    """JSON: latest notifications for the logged-in owner or sitter (newest first)."""
    uid = session.get("user_id")
    role = session.get("role")
    if not uid or role not in ("owner", "sitter"):
        return jsonify({"error": "Unauthorized"}), 401
    rows = fetch_notifications_for_user(uid)
    out = []
    for r in rows:
        out.append(
            {
                "notification_id": r["notification_id"],
                "title": r.get("title") or "",
                "message": r["message"],
                "notif_type": r["notif_type"],
                "is_read": bool(int(r["is_read"] or 0)),
                "created_at": r.get("created_at") or "",
                "created_at_iso": r.get("created_at_iso") or "",
            }
        )
    return jsonify({"notifications": out})


# endregion


# region 22. Admin recent activity API
@app.route("/api/admin/recent-activity")
def api_admin_recent_activity():
    """JSON: latest admin dashboard recent activity rows."""
    uid = session.get("user_id")
    role = session.get("role")
    if not uid or role != "admin":
        return jsonify({"error": "Unauthorized"}), 401
    payload = fetch_admin_dashboard_payload()
    return jsonify({"recentActivity": payload.get("recentActivity", [])})


# endregion


# region 23. Profile and avatar management
AVATAR_MAX_BYTES = 5 * 1024 * 1024
AVATAR_STATIC_PREFIX = "uploads/avatars"


def _image_extension_from_magic(prefix: bytes):
    """Return file suffix (e.g. '.png') from magic bytes, or None."""
    if len(prefix) < 12:
        return None
    if prefix.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if prefix[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if prefix.startswith(b"RIFF") and len(prefix) >= 12 and prefix[8:12] == b"WEBP":
        return ".webp"
    return None


def _avatar_abs_dir():
    return os.path.join(_APP_DIR, "static", "uploads", "avatars")


def _static_file_exists(relative_under_static: str) -> bool:
    if not relative_under_static or ".." in relative_under_static:
        return False
    parts = relative_under_static.replace("\\", "/").split("/")
    full = os.path.realpath(os.path.join(_APP_DIR, "static", *parts))
    root = os.path.realpath(os.path.join(_APP_DIR, "static"))
    if full != root and not full.startswith(root + os.sep):
        return False
    return os.path.isfile(full)


def _save_user_avatar_file(user_id: int, file_storage):
    """
    Validate and save uploaded avatar. Returns (ok, error_message, relative_static_path).
    relative_static_path like 'uploads/avatars/3.png' for url_for('static', filename=...).
    """
    if not file_storage or not (file_storage.filename or "").strip():
        return False, "No file selected.", None
    raw = file_storage.read(AVATAR_MAX_BYTES + 1)
    if len(raw) > AVATAR_MAX_BYTES:
        return False, "Image must be 5 MB or smaller.", None
    ext = _image_extension_from_magic(raw[:16])
    if not ext:
        return False, "Please upload a JPG, PNG, GIF, or WebP image.", None

    dest_dir = _avatar_abs_dir()
    os.makedirs(dest_dir, exist_ok=True)
    for old in glob.glob(os.path.join(dest_dir, f"{int(user_id)}.*")):
        try:
            os.remove(old)
        except OSError:
            pass

    basename = f"{int(user_id)}{ext}"
    abs_path = os.path.join(dest_dir, basename)
    try:
        with open(abs_path, "wb") as f:
            f.write(raw)
    except OSError as e:
        return False, f"Could not save image ({e}).", None

    rel = f"{AVATAR_STATIC_PREFIX}/{basename}"
    return True, "", rel


def _avatar_url_for_storage(relative_path):
    """Build avatar URL; fall back to neutral placeholder avatar."""
    fn = (relative_path or "").strip()
    if fn and _static_file_exists(fn):
        return url_for("static", filename=fn)
    return url_for("static", filename="images/avatar-placeholder.svg")


def _profile_page_context(user_id):
    conn = get_db()
    try:
        row = conn.execute(
            """
            SELECT username, email, phone_number, gender, email_verified, avatar_filename
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return {
            "user_display_name": session.get("display_name") or "Member",
            "profile_username": "",
            "profile_email": "",
            "profile_phone": "",
            "profile_gender": "",
            "profile_email_verified": False,
            "profile_avatar_url": _avatar_url_for_storage(None),
        }
    g = row["gender"]
    gender_val = g if g in ("Male", "Female") else ""
    return {
        "user_display_name": (row["username"] or "").strip() or "Member",
        "profile_username": (row["username"] or "").strip(),
        "profile_email": (row["email"] or "").strip(),
        "profile_phone": (row["phone_number"] or "").strip(),
        "profile_gender": gender_val,
        "profile_email_verified": bool(int(row["email_verified"] or 0)),
        "profile_avatar_url": _avatar_url_for_storage(row["avatar_filename"]),
    }


@app.route("/profile", methods=["GET", "POST"])
def profile():
    uid = session.get("user_id")
    if not uid:
        return redirect(url_for("login"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        phone = (request.form.get("phone") or "").strip()
        gender_raw = (request.form.get("gender") or "").strip()
        password_current = request.form.get("password_current") or ""
        password_new = request.form.get("password_new") or ""
        password_confirm = request.form.get("password_confirm") or ""

        if gender_raw and gender_raw not in ("Male", "Female"):
            flash("Please choose a valid gender option.", "profile_danger")
            return render_template("profile.html", **_profile_page_context(uid))

        gender_val = gender_raw if gender_raw in ("Male", "Female") else None

        if not username:
            flash("Username is required.", "profile_danger")
            return render_template("profile.html", **_profile_page_context(uid))
        if not email:
            flash("Email is required.", "profile_danger")
            return render_template("profile.html", **_profile_page_context(uid))
        if not phone:
            flash("Phone number is required.", "profile_danger")
            return render_template("profile.html", **_profile_page_context(uid))

        new_avatar_rel = None
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT user_id, email, password FROM users WHERE user_id = ?",
                (uid,),
            ).fetchone()
            if not row:
                flash("Account not found.", "danger")
                return redirect(url_for("login"))

            existing = get_user_by_email(email)
            if existing and int(existing["user_id"]) != int(uid):
                flash(
                    "That email is already in use by another account.", "profile_danger"
                )
                return render_template("profile.html", **_profile_page_context(uid))

            # Password managers may autofill the current password during a profile edit.
            # Only a new password or confirmation indicates a password-change attempt.
            wants_pw_change = bool(password_new or password_confirm)
            if wants_pw_change:
                if not (password_current and password_new and password_confirm):
                    flash(
                        "To change your password, fill in current, new, and confirm fields.",
                        "profile_danger",
                    )
                    return render_template("profile.html", **_profile_page_context(uid))
                if not check_password_hash(row["password"], password_current):
                    flash("Current password is incorrect.", "profile_danger")
                    return render_template("profile.html", **_profile_page_context(uid))
                if password_new != password_confirm:
                    flash(
                        "New password and confirmation do not match.", "profile_danger"
                    )
                    return render_template("profile.html", **_profile_page_context(uid))
                ok_pw, msg = is_strong_password(password_new)
                if not ok_pw:
                    flash(msg, "profile_danger")
                    return render_template("profile.html", **_profile_page_context(uid))
                new_hash = generate_password_hash(password_new)
            else:
                new_hash = None

            upload = request.files.get("profile_photo")
            if upload and upload.filename:
                ok_av, err_av, rel_av = _save_user_avatar_file(int(uid), upload)
                if not ok_av:
                    flash(err_av, "profile_danger")
                    return render_template("profile.html", **_profile_page_context(uid))
                new_avatar_rel = rel_av

            set_parts = ["username = ?", "email = ?", "phone_number = ?", "gender = ?"]
            params = [username, email, phone, gender_val]
            if new_avatar_rel is not None:
                set_parts.append("avatar_filename = ?")
                params.append(new_avatar_rel)
            if wants_pw_change:
                set_parts.append("password = ?")
                params.append(new_hash)
            params.append(uid)
            conn.execute(
                f"UPDATE users SET {', '.join(set_parts)} WHERE user_id = ?",
                tuple(params),
            )
            conn.commit()
        finally:
            conn.close()

        session["display_name"] = username
        session["email"] = email
        if new_avatar_rel is not None:
            session["avatar_filename"] = new_avatar_rel
            flash("Your profile picture has been updated.", "profile_success")
        else:
            flash("Your profile has been saved.", "profile_success")
        return redirect(url_for("profile"))

    return render_template("profile.html", **_profile_page_context(uid))


# endregion


# region 24. Booking and service end reminders
# Background reminders: day-before booking (KL date), end-of-slot nudge for owners to complete + review;
# start_booking_reminder_scheduler in __main__ (daemon thread, tick via PAWHUB_REMINDER_TICK_SEC).


def run_booking_reminder_job():
    """
    One day before the booked service date (Kuala Lumpur calendar): notify owner and
    assigned sitter once per service via create_notification (Socket.IO when online).
    """

    # Algorithm to calcute the next day in Kuala Lumpur timezone and fetch services scheduled for that day
    today_kl = datetime.now(KL_TZ).date()
    booking_day_str = (
        today_kl + timedelta(days=1)
    ).isoformat()  # Get the next day in ISO format (YYYY-MM-DD)
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT service_id, owner_id, approved_sitter_id, service_type, pet_type,
                   service_date, service_time, location
            FROM services
            WHERE service_date = ?
              AND lower(status) IN ('approved', 'ongoing')
              AND approved_sitter_id IS NOT NULL
              AND IFNULL(booking_reminder_sent, 0) = 0
            """,
            (booking_day_str,),
        ).fetchall()  # Fetch all services scheduled for the next day that are approved or ongoing and have an assigned sitter, and for which a booking reminder has not yet been sent.

        for r in rows:
            sid = int(r["service_id"])
            oid = int(r["owner_id"])
            sitter_id = int(r["approved_sitter_id"])
            st = (r["service_type"] or "service").strip()
            pt = (r["pet_type"] or "").strip()
            date_disp = _format_service_date(r["service_date"])
            time_disp = _format_service_time(r["service_time"])
            loc = (r["location"] or "").strip()
            loc_phrase = f" in {loc}" if loc else ""
            msg_owner = f"Just a heads-up: your {st} visit is tomorrow ({date_disp}) at {time_disp}"
            msg_sitter = (
                f"You're on for {st} ({pt}) tomorrow ({date_disp}) at {time_disp}"
            )
            try:
                create_notification(oid, msg_owner, "warning")
                create_notification(sitter_id, msg_sitter, "warning")
                conn.execute(
                    "UPDATE services SET booking_reminder_sent = 1 WHERE service_id = ?",
                    (sid,),
                )
                conn.commit()
            except Exception as exc:
                conn.rollback()
                print(f"[pawhub reminders] service_id={sid}: {exc}")
    finally:
        conn.close()


# Reminder to owner when a service has reached its scheduled end (start + duration) in Kuala Lumpur wall time.
def run_service_end_reminder_job():
    """
    After scheduled end (start + duration in Kuala Lumpur wall time): notify the pet owner
    once per service to mark the visit complete and leave a review (Socket.IO when online).
    """
    now_kl = datetime.now(KL_TZ).replace(tzinfo=None)
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT service_id, owner_id, service_type, service_date, service_time, duration, location
            FROM services
            WHERE lower(status) IN ('approved', 'ongoing')
              AND approved_sitter_id IS NOT NULL
              AND IFNULL(service_end_reminder_sent, 0) = 0
            """
        ).fetchall()
        for r in rows:
            sid = int(r["service_id"])
            oid = int(r["owner_id"])
            start_dt = _parse_service_start(r["service_date"], r["service_time"])
            delta = _service_duration_to_timedelta(r["duration"] or "")
            if not start_dt or not delta:
                continue
            end_dt = start_dt + delta
            if now_kl < end_dt:
                continue
            st = (r["service_type"] or "service").strip()
            time_disp = _format_service_time(r["service_time"])
            date_disp = _format_service_date(r["service_date"])
            loc = (r["location"] or "").strip()
            loc_phrase = f" ({loc})" if loc else ""
            msg = (
                f"Your {st} on {date_disp} at {time_disp}{loc_phrase} has reached its scheduled end. "
                " Mark it as complete and then leave a rating and review for your sitter."
            )
            try:
                create_notification(oid, msg, "info")
                conn.execute(
                    "UPDATE services SET service_end_reminder_sent = 1 WHERE service_id = ?",
                    (sid,),
                )
                conn.commit()
            except Exception as exc:
                conn.rollback()
                print(f"[pawhub reminders] service_end service_id={sid}: {exc}")
    finally:
        conn.close()


def _booking_reminder_scheduler_loop():
    """Runs service-end nudges and day-before booking reminders on one tick (daemon thread)."""
    initial_delay = int(
        os.environ.get("BOOKING_REMINDER_START_DELAY_SEC", "15") or "15"
    )
    # End-of-slot checks need a short interval; BOOKING_REMINDER_INTERVAL_SEC is no longer read here.
    tick = int(os.environ.get("PAWHUB_REMINDER_TICK_SEC", "60") or "60")
    time.sleep(max(5, initial_delay))
    while True:
        try:
            run_service_end_reminder_job()
        except Exception as exc:
            print(f"[pawhub reminders] service-end job error: {exc}")
        try:
            run_booking_reminder_job()
        except Exception as exc:
            print(f"[pawhub reminders] booking-day job error: {exc}")
        time.sleep(max(30, tick))


_booking_reminder_scheduler_started = False


def start_booking_reminder_scheduler():
    """Start background jobs: post-slot owner nudge + day-before booking reminders (see PAWHUB_REMINDER_TICK_SEC)."""
    global _booking_reminder_scheduler_started
    if _booking_reminder_scheduler_started:
        return
    _booking_reminder_scheduler_started = True
    t = threading.Thread(
        target=_booking_reminder_scheduler_loop,
        name="pawhub-reminder-scheduler",
        daemon=True,
    )
    t.start()


# endregion


# region 25. Application entry point
if __name__ == "__main__":
    # Use socketio.run so WebSocket / Engine.IO works (real-time notifications).
    # On macOS, Control Center (AirPlay Receiver) often binds TCP port 5000 and
    # responds to http://127.0.0.1:5000 with HTTP 403 — not your Flask app.
    _reloader_child = os.environ.get("WERKZEUG_RUN_MAIN") == "true"
    if (not app.debug) or _reloader_child:
        start_booking_reminder_scheduler()
    _default_port = (
        "5001" if hasattr(os, "uname") and os.uname().sysname == "Darwin" else "5000"
    )
    _port = int(os.environ.get("PORT", _default_port))
    socketio.run(app, debug=True, allow_unsafe_werkzeug=True, port=_port)

# endregion
