import os
import sqlite3
import html
from flask import Flask, request, jsonify, send_from_directory, session, redirect, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from dotenv import load_dotenv

# 1. Load secret password from pass.env
load_dotenv("pass.env")
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "change-this-password")

app = Flask(__name__, static_folder=".")
# Session lock key (keeps your admin login secure)
app.secret_key = os.getenv("FLASK_SECRET_KEY", os.urandom(24))

# 2. Anti-Spam Guard
limiter = Limiter(get_remote_address, app=app, default_limits=["200 per day"])

# 3. Initialize Database
def init_db():
    with sqlite3.connect("enquiries.db") as conn:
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

# 4. Serve Front-End
@app.route("/")
def serve_home():
    return send_from_directory(".", "geminiportweb.html")

@app.route("/<path:filename>")
def serve_static(filename):
    if filename in ["pass.env", ".env", "app.py", "enquiries.db"]:
        return "Access Denied", 403
    return send_from_directory(".", filename)

# 5. Receive User Enquiries
@app.route("/api/enquiry", methods=["POST"])
@limiter.limit("5 per hour")
def save_enquiry():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data received"}), 400

    name = html.escape(data.get("name", "").strip())
    contact = html.escape(data.get("contact", "").strip())
    message = html.escape(data.get("enquiry", "").strip())

    if not name or not contact or not message:
        return jsonify({"error": "All fields are required"}), 400
    if len(name) > 100 or len(contact) > 100 or len(message) > 1000:
        return jsonify({"error": "Text is too long"}), 400

    with sqlite3.connect("enquiries.db") as conn:
        conn.execute(
            "INSERT INTO enquiries (name, contact, message) VALUES (?, ?, ?)",
            (name, contact, message)
        )

    return jsonify({"status": "success", "message": "Enquiry saved securely!"}), 201

# 6. Secure Admin Login & Dashboard (No password in URL!)
@app.route("/admin", methods=["GET", "POST"])
def admin_panel():
    error_msg = ""

    # Handle Login Form Submit
    if request.method == "POST":
        entered_password = request.form.get("password", "")
        if entered_password == ADMIN_SECRET:
            session["admin_logged_in"] = True
            return redirect(url_for("admin_panel"))
        else:
            error_msg = "<p style='color:#f87171; margin-top:10px;'>Wrong password! Try again.</p>"

    # If NOT logged in -> Show Login Box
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

    # If logged in -> Show Enquiries Table + Logout Button
    with sqlite3.connect("enquiries.db") as conn:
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