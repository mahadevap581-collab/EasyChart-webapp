import os
import uuid
from flask import Flask, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from config import UPLOAD_FOLDER, ALLOWED_EXTENSIONS, MAX_CONTENT_LENGTH, SECRET_KEY
from database import init_db, get_connection, log_action
from modules.extractor import extract_text
from modules.parser import parse_report_text
from modules.explainer import explain_test_item, build_report_summary

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = str(UPLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.secret_key = SECRET_KEY

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
init_db()


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def current_user_id():
    return session.get("user_id")


def _recalculate_range_status(val: float | None, low: float | None, high: float | None) -> str:
    if val is None:
        return "unknown"
    if low is not None and high is not None:
        if val < low:
            return "low"
        if val > high:
            return "high"
        return "normal"
    if high is not None:
        return "high" if val > high else "normal"
    if low is not None:
        return "low" if val < low else "normal"
    return "unknown"


@app.route("/")
def index():
    if not current_user_id():
        return redirect(url_for("login"))

    with get_connection() as conn:
        reports = conn.execute(
            """
            SELECT r.*,
                   COUNT(t.id) AS test_count,
                   SUM(CASE WHEN t.range_status IN ('low', 'high') THEN 1 ELSE 0 END) AS out_of_range_count,
                   SUM(CASE WHEN t.needs_review = 1 THEN 1 ELSE 0 END) AS review_count
            FROM reports r
            LEFT JOIN extracted_tests t ON t.report_id = r.id
            WHERE r.user_id = ?
            GROUP BY r.id
            ORDER BY r.created_at DESC
            """,
            (current_user_id(),),
        ).fetchall()

        trend_rows = conn.execute(
            """
            SELECT t.canonical_test, t.test_name, t.measured_value, t.unit,
                   COALESCE(r.report_date, substr(r.created_at, 1, 10)) AS effective_date,
                   r.original_filename
            FROM extracted_tests t
            JOIN reports r ON r.id = t.report_id
            WHERE r.user_id = ? AND t.measured_value IS NOT NULL AND t.unit IS NOT NULL
            ORDER BY effective_date ASC, t.id ASC
            """,
            (current_user_id(),),
        ).fetchall()

    trends = {}
    for row in trend_rows:
        key = f"{row['canonical_test']} ({row['unit']})"
        trends.setdefault(key, []).append(
            {
                "date": row["effective_date"],
                "value": row["measured_value"],
                "unit": row["unit"],
                "filename": row["original_filename"],
            }
        )
    comparable_trends = {k: v for k, v in trends.items() if len(v) >= 2}

    return render_template(
        "dashboard.html",
        reports=reports,
        comparable_trends=comparable_trends,
        username=session.get("username"),
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not username or len(password) < 4:
            flash("Enter a username and a password of at least 4 characters.", "error")
            return redirect(url_for("register"))

        with get_connection() as conn:
            existing = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
            if existing:
                flash("Username already exists.", "error")
                return redirect(url_for("register"))

            cur = conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, generate_password_hash(password)),
            )
            conn.commit()
            log_action(cur.lastrowid, "REGISTER", f"User {username} registered")

        flash("Account created. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with get_connection() as conn:
            user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            log_action(user["id"], "LOGIN", f"User {username} logged in")
            return redirect(url_for("index"))

        flash("Invalid username or password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    uid = current_user_id()
    if uid:
        log_action(uid, "LOGOUT", "User logged out")
    session.clear()
    return redirect(url_for("login"))


@app.route("/upload", methods=["GET", "POST"])
def upload_report():
    if not current_user_id():
        return redirect(url_for("login"))

    if request.method == "POST":
        file = request.files.get("report")
        report_date = request.form.get("report_date", "").strip() or None

        if not file or file.filename == "":
            flash("Please choose a PDF, PNG, JPG, or JPEG report file.", "error")
            return redirect(url_for("upload_report"))

        if not allowed_file(file.filename):
            flash("Unsupported file format. Allowed types: PDF, PNG, JPG, JPEG.", "error")
            return redirect(url_for("upload_report"))

        safe_name = secure_filename(file.filename)
        ext = safe_name.rsplit(".", 1)[1].lower()
        stored_name = f"{uuid.uuid4().hex}.{ext}"
        save_path = os.path.join(app.config["UPLOAD_FOLDER"], stored_name)
        file.save(save_path)

        extracted_text, method = extract_text(save_path, ext)
        parsed_tests = parse_report_text(extracted_text)

        with get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO reports (
                    user_id, original_filename, stored_filename, file_type,
                    extraction_method, report_date, raw_text, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    current_user_id(),
                    safe_name,
                    stored_name,
                    ext,
                    method,
                    report_date,
                    extracted_text,
                    f"processed ({method})",
                ),
            )
            report_id = cur.lastrowid

            for item in parsed_tests:
                conn.execute(
                    """
                    INSERT INTO extracted_tests (
                        report_id, test_name, canonical_test, measured_value, raw_value,
                        unit, ref_min, ref_max, ref_raw, range_status, confidence, needs_review
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report_id,
                        item["test_name"],
                        item["canonical_test"],
                        item["measured_value"],
                        item["raw_value"],
                        item["unit"],
                        item["ref_min"],
                        item["ref_max"],
                        item["ref_raw"],
                        item["range_status"],
                        item["confidence"],
                        item["needs_review"],
                    ),
                )
            conn.commit()

        log_action(
            current_user_id(),
            "UPLOAD_ANALYSE",
            f"Report ID={report_id} ({safe_name}) via {method}, {len(parsed_tests)} items",
        )
        flash("Report uploaded and processed.", "success")
        return redirect(url_for("view_report", report_id=report_id))

    return render_template("upload.html")


@app.route("/report/<int:report_id>")
def view_report(report_id):
    if not current_user_id():
        return redirect(url_for("login"))

    with get_connection() as conn:
        report = conn.execute(
            "SELECT * FROM reports WHERE id = ? AND user_id = ?",
            (report_id, current_user_id()),
        ).fetchone()
        if not report:
            flash("Report not found or access denied.", "error")
            return redirect(url_for("index"))

        test_rows = conn.execute(
            "SELECT * FROM extracted_tests WHERE report_id = ? ORDER BY id ASC",
            (report_id,),
        ).fetchall()

    enriched_tests = []
    raw_items = []
    for row in test_rows:
        item = dict(row)
        item["explanation"] = explain_test_item(item)
        enriched_tests.append(item)
        raw_items.append(item)

    summary = build_report_summary(raw_items)
    log_action(current_user_id(), "VIEW_REPORT", f"Viewed Report ID={report_id}")

    return render_template(
        "report_detail.html",
        report=report,
        tests=enriched_tests,
        summary=summary,
    )


@app.route("/test/<int:test_id>/review", methods=["POST"])
def review_test(test_id):
    if not current_user_id():
        return redirect(url_for("login"))

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT t.*, r.user_id
            FROM extracted_tests t
            JOIN reports r ON r.id = t.report_id
            WHERE t.id = ?
            """,
            (test_id,),
        ).fetchone()

        if not row or row["user_id"] != current_user_id():
            flash("Item not found or access denied.", "error")
            return redirect(url_for("index"))

        val_str = request.form.get("measured_value", "").strip()
        unit_str = request.form.get("unit", "").strip() or None
        ref_raw_str = request.form.get("ref_raw", "").strip() or None

        try:
            measured_val = float(val_str) if val_str else None
        except ValueError:
            flash("Measured value must be a valid number.", "error")
            return redirect(url_for("view_report", report_id=row["report_id"]))

        ref_min = row["ref_min"]
        ref_max = row["ref_max"]
        if ref_raw_str and "-" in ref_raw_str:
            parts = [p.strip() for p in ref_raw_str.split("-", 1)]
            try:
                ref_min = float(parts[0])
                ref_max = float(parts[1])
            except ValueError:
                pass

        new_status = _recalculate_range_status(measured_val, ref_min, ref_max)

        conn.execute(
            """
            UPDATE extracted_tests
            SET measured_value = ?, raw_value = ?, unit = ?,
                ref_min = ?, ref_max = ?, ref_raw = ?,
                range_status = ?, confidence = 1.0, needs_review = 0
            WHERE id = ?
            """,
            (
                measured_val,
                val_str if val_str else None,
                unit_str,
                ref_min,
                ref_max,
                ref_raw_str,
                new_status,
                test_id,
            ),
        )
        conn.commit()
        log_action(current_user_id(), "REVIEW_TEST", f"Reviewed Test ID={test_id} in Report ID={row['report_id']}")
        flash("Test item updated and marked as reviewed.", "success")
        return redirect(url_for("view_report", report_id=row["report_id"]))


@app.route("/report/<int:report_id>/delete", methods=["POST"])
def delete_report(report_id):
    if not current_user_id():
        return redirect(url_for("login"))

    with get_connection() as conn:
        rep = conn.execute(
            "SELECT * FROM reports WHERE id = ? AND user_id = ?",
            (report_id, current_user_id()),
        ).fetchone()
        if rep:
            file_path = os.path.join(app.config["UPLOAD_FOLDER"], rep["stored_filename"])
            if os.path.exists(file_path):
                os.remove(file_path)
            conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            conn.commit()
            log_action(current_user_id(), "DELETE_REPORT", f"Deleted Report ID={report_id}")
            flash("Report and associated data deleted.", "success")

    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True)
    