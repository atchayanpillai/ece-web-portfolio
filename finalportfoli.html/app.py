import contextlib
import hmac
import os
import re
import smtplib
import sqlite3
import ssl
import html
from email.message import EmailMessage
from flask import Flask, request, jsonify, send_from_directory, session, redirect, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix

# 1. Exact folder paths (Online server-ku romba mukkiyam)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "enquiries.db")

load_dotenv(os.path.join(BASE_DIR, "pass.env"))
ADMIN_SECRET = os.getenv("ADMIN_SECRET") or "change-this-password"

# Email configuration (Gmail SMTP)
MAIL_SENDER = (os.getenv("MAIL_SENDER") or "").strip()
MAIL_APP_PASSWORD = (os.getenv("MAIL_APP_PASSWORD") or "").strip().replace(" ", "")
MAIL_RECEIVER = (os.getenv("MAIL_RECEIVER") or MAIL_SENDER).strip()
SMTP_HOST = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT") or "465")

EMAIL_PATTERN = re.compile(r"^[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+$")

app = Flask(__name__, static_folder=BASE_DIR)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or "atchayan-portfolio-session-lock-2026"

# 2. Anti-Spam Guard
limiter = Limiter(get_remote_address, app=app, default_limits=["200 per day"])

# 3. Initialize Database
def init_db():
    with contextlib.closing(sqlite3.connect(DB_PATH)) as conn:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS enquiries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    contact TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

init_db()


def send_enquiry_email(name: str, contact: str, message: str) -> tuple[bool, str]:
    """Send an email notification for a new enquiry via SMTP.

    Returns (success, detail) without raising so database persistence is never blocked.
    """
    if (
        not MAIL_SENDER
        or not MAIL_RECEIVER
        or not MAIL_APP_PASSWORD
        or MAIL_APP_PASSWORD == "your-16-char-app-password"
    ):
        app.logger.warning("Email skipped: MAIL_SENDER / MAIL_APP_PASSWORD not configured in pass.env")
        return False, "Email credentials not configured"

    safe_subject_name = name.replace("\r", " ").replace("\n", " ")[:60]

    msg = EmailMessage()
    msg["Subject"] = f"New Portfolio Enquiry from {safe_subject_name}"
    msg["From"] = MAIL_SENDER
    msg["To"] = MAIL_RECEIVER
    if EMAIL_PATTERN.match(contact):
        msg["Reply-To"] = contact

    plain_body = (
        "You received a new enquiry from your portfolio website.\n\n"
        f"Name: {name}\n"
        f"Contact: {contact}\n\n"
        f"Message:\n{message}\n"
    )
    msg.set_content(plain_body)

    escaped_name = html.escape(name)
    escaped_contact = html.escape(contact)
    escaped_message = html.escape(message).replace("\n", "<br>")
    html_body = f"""
    <html>
      <body style="font-family: Arial, sans-serif; background:#f8fafc; padding:20px; color:#0f172a;">
        <div style="max-width:560px; margin:auto; background:#ffffff; border:1px solid #e2e8f0; border-radius:10px; padding:24px;">
          <h2 style="margin-top:0; color:#0284c7;">New Portfolio Enquiry</h2>
          <p><strong>Name:</strong> {escaped_name}</p>
          <p><strong>Contact:</strong> {escaped_contact}</p>
          <p><strong>Message:</strong></p>
          <div style="background:#f1f5f9; padding:14px; border-radius:8px; line-height:1.5;">
            {escaped_message}
          </div>
        </div>
      </body>
    </html>
    """
    msg.add_alternative(html_body, subtype="html")

    try:
        context = ssl.create_default_context()
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=10) as server:
                server.login(MAIL_SENDER, MAIL_APP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
                server.starttls(context=context)
                server.login(MAIL_SENDER, MAIL_APP_PASSWORD)
                server.send_message(msg)
        return True, "Email sent"
    except Exception as exc:
        app.logger.exception("Failed to send enquiry email: %s", exc)
        return False, str(exc)


# 4. Serve Front-End
@app.route("/")
def serve_home():
    return send_from_directory(BASE_DIR, "geminiportweb.html")

@app.route("/<path:filename>")
def serve_static(filename):
    base = os.path.basename(filename)
    protected_names = {"pass.env", "pass.env.example", "app.py", "enquiries.db", "requirements.txt"}
    if base in protected_names or base.startswith(".") or filename.endswith((".env", ".db", ".py", ".pyc")):
        return "Access Denied", 403
    return send_from_directory(BASE_DIR, filename)

# 5. Receive User Enquiries
@app.route("/api/enquiry", methods=["POST"])
@limiter.limit("5 per hour")
def save_enquiry():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "No data received"}), 400

    raw_name = str(data.get("name") or "").strip()
    raw_contact = str(data.get("contact") or "").strip()
    raw_message = str(data.get("enquiry") or "").strip()

    if not raw_name or not raw_contact or not raw_message:
        return jsonify({"error": "All fields are required"}), 400
    if len(raw_name) > 100 or len(raw_contact) > 100 or len(raw_message) > 1000:
        return jsonify({"error": "Text is too long"}), 400

    name = html.escape(raw_name)
    contact = html.escape(raw_contact)
    message = html.escape(raw_message)

    with contextlib.closing(sqlite3.connect(DB_PATH)) as conn:
        with conn:
            conn.execute(
                "INSERT INTO enquiries (name, contact, message) VALUES (?, ?, ?)",
                (name, contact, message)
            )

    email_sent, _ = send_enquiry_email(raw_name, raw_contact, raw_message)

    return jsonify({
        "status": "success",
        "message": "Enquiry saved securely!",
        "email_sent": email_sent,
    }), 201


@app.errorhandler(429)
def handle_rate_limit(e):
    return jsonify({"error": "Too many enquiries sent. Please wait and try again."}), 429

# 6. Secure Admin Login & Dashboard
@app.route("/admin", methods=["GET", "POST"])
def admin_panel():
    error_msg = ""

    if request.method == "POST":
        entered_password = request.form.get("password", "")
        if hmac.compare_digest(entered_password, ADMIN_SECRET):
            session["admin_logged_in"] = True
            return redirect(url_for("admin_panel"))
        else:
            error_msg = "<p style='color:#f87171; margin-top:10px;'>Wrong password! Try again.</p>"

    if not session.get("admin_logged_in"):
        return f"""
        <html>
        <head><title>Admin Login</title></head>
        <body style="font-family:sans-serif; background:#070b14; color:#f1f5f9; display:flex; justify-content:center; align-items:center; height:100vh; margin:0;">
            <form method="POST" style="background:#0f172a; padding:30px; border-radius:12px; border:1px solid #38bdf8; width:320px; text-align:center;">
                <h2 style="margin-top:0; color:#38bdf8;">Admin Login</h2>
                <input type="password" name="password" placeholder="Enter Admin Password" required
                       style="width:100%; padding:10px; border-radius:6px; border:1px solid #334155; background:#070b14; color:#fff; margin-bottom:15px; box-sizing:border-box;">
                <button type="submit" style="width:100%; padding:10px; border:none; border-radius:6px; background:#38bdf8; color:#04101d; font-weight:bold; cursor:pointer;">
                    Unlock Enquiries
                </button>
                {error_msg}
            </form>
        </body>
        </html>
        """

    with contextlib.closing(sqlite3.connect(DB_PATH)) as conn:
        rows = conn.execute(
            "SELECT id, name, contact, message, created_at FROM enquiries ORDER BY id DESC"
        ).fetchall()

    html_rows = ""
    for row in rows:
        html_rows += f"<tr><td>{row[0]}</td><td>{row[1]}</td><td>{row[2]}</td><td>{row[3]}</td><td>{row[4]}</td></tr>"

    return f"""
    <html>
    <head><title>Portfolio Enquiries</title></head>
    <body style="font-family:sans-serif; padding:25px; background:#070b14; color:#f1f5f9;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px;">
            <h2 style="margin:0; color:#38bdf8;">Received Portfolio Enquiries</h2>
            <a href="/admin/logout" style="padding:8px 16px; background:#ef4444; color:#fff; text-decoration:none; border-radius:6px; font-weight:bold;">Logout</a>
        </div>
        <table border="1" cellpadding="12" style="border-collapse:collapse; width:100%; border-color:#1e293b;">
            <tr style="background:#0f172a; color:#38bdf8;">
                <th>ID</th><th>Name</th><th>Contact</th><th>Enquiry</th><th>Time</th>
            </tr>
            {html_rows}
        </table>
    </body>
    </html>
    """

# 7. Logout Route
@app.route("/admin/logout")
def admin_logout():
    session.pop("admin_logged_in", None)
    return redirect(url_for("admin_panel"))

if __name__ == "__main__":
    app.run(debug=False, port=5000)