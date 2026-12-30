import csv
import io
import os
import sqlite3
from datetime import datetime
from functools import wraps
from flask import (
    Flask, Response, flash, g, jsonify, redirect,
    render_template, request, session, url_for
)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")
DATABASE = os.environ.get("DATABASE_PATH", "expense.db")

CATEGORIES = [
    "Pocket Money", "Salary", "Food", "Travel",
    "Shopping", "Books", "Bills", "Other"
]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db_dir = os.path.dirname(DATABASE)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    db = sqlite3.connect(DATABASE)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            monthly_budget REAL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            tx_type TEXT NOT NULL CHECK(tx_type IN ('income', 'expense')),
            amount REAL NOT NULL CHECK(amount > 0),
            tx_date TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        );
    """)
    db.commit()
    db.close()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Pehle login karo.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("Sab fields bharna zaroori hai.", "danger")
            return render_template("register.html")

        db = get_db()
        if db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
            flash("Ye email already registered hai.", "danger")
            return render_template("register.html")

        db.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
            (name, email, generate_password_hash(password)),
        )
        db.commit()
        flash("Account ban gaya! Ab login karo.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("dashboard"))

        flash("Invalid email ya password.", "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    user_id = session["user_id"]
    month = request.args.get("month", datetime.now().strftime("%Y-%m"))

    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    tx_rows = db.execute(
        """
        SELECT * FROM transactions
        WHERE user_id = ? AND strftime('%Y-%m', tx_date) = ?
        ORDER BY tx_date DESC, id DESC
        """,
        (user_id, month),
    ).fetchall()

    total_income = sum(r["amount"] for r in tx_rows if r["tx_type"] == "income")
    total_expense = sum(r["amount"] for r in tx_rows if r["tx_type"] == "expense")
    balance = total_income - total_expense

    cat_rows = db.execute(
        """
        SELECT category, SUM(amount) AS total
        FROM transactions
        WHERE user_id = ? AND tx_type = 'expense' AND strftime('%Y-%m', tx_date) = ?
        GROUP BY category
        ORDER BY total DESC
        """,
        (user_id, month),
    ).fetchall()

    breakdown = [
        {
            "category": r["category"],
            "total": r["total"],
            "pct": round((r["total"] / total_expense) * 100, 1) if total_expense > 0 else 0,
        }
        for r in cat_rows
    ]

    budget = user["monthly_budget"] or 0
    budget_warning = budget > 0 and total_expense > budget

    return render_template(
        "dashboard.html",
        user=user,
        month=month,
        categories=CATEGORIES,
        transactions=tx_rows,
        total_income=total_income,
        total_expense=total_expense,
        balance=balance,
        breakdown=breakdown,
        budget=budget,
        budget_warning=budget_warning,
        today=datetime.now().strftime("%Y-%m-%d"),
    )


@app.route("/add", methods=["POST"])
@login_required
def add_transaction():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Other").strip()
    tx_type = request.form.get("tx_type", "expense")
    tx_date = request.form.get("tx_date") or datetime.now().strftime("%Y-%m-%d")

    try:
        amount = float(request.form.get("amount", "0"))
    except ValueError:
        amount = 0

    if not title or amount <= 0 or tx_type not in ("income", "expense"):
        flash("Valid title, type aur amount daalo.", "danger")
        return redirect(url_for("dashboard"))

    db = get_db()
    db.execute(
        """
        INSERT INTO transactions (user_id, title, category, tx_type, amount, tx_date)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (session["user_id"], title, category, tx_type, amount, tx_date),
    )
    db.commit()
    flash("Transaction add ho gaya.", "success")
    return redirect(url_for("dashboard", month=tx_date[:7]))


@app.route("/delete/<int:tx_id>", methods=["POST"])
@login_required
def delete_transaction(tx_id):
    db = get_db()
    db.execute(
        "DELETE FROM transactions WHERE id = ? AND user_id = ?",
        (tx_id, session["user_id"]),
    )
    db.commit()
    flash("Transaction delete ho gaya.", "info")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/budget", methods=["POST"])
@login_required
def update_budget():
    try:
        budget = max(0.0, float(request.form.get("monthly_budget", "0")))
    except ValueError:
        budget = 0.0

    db = get_db()
    db.execute(
        "UPDATE users SET monthly_budget = ? WHERE id = ?",
        (budget, session["user_id"]),
    )
    db.commit()
    flash("Monthly budget update ho gaya.", "success")
    return redirect(request.referrer or url_for("dashboard"))


@app.route("/api/chart-data")
@login_required
def chart_data():
    month = request.args.get("month", datetime.now().strftime("%Y-%m"))
    db = get_db()
    rows = db.execute(
        """
        SELECT category, SUM(amount) AS total
        FROM transactions
        WHERE user_id = ? AND tx_type = 'expense' AND strftime('%Y-%m', tx_date) = ?
        GROUP BY category
        ORDER BY total DESC
        """,
        (session["user_id"], month),
    ).fetchall()
    return jsonify({
        "labels": [r["category"] for r in rows],
        "values": [r["total"] for r in rows],
    })


@app.route("/export.csv")
@login_required
def export_csv():
    month = request.args.get("month", datetime.now().strftime("%Y-%m"))
    db = get_db()
    rows = db.execute(
        """
        SELECT tx_date, title, category, tx_type, amount
        FROM transactions
        WHERE user_id = ? AND strftime('%Y-%m', tx_date) = ?
        ORDER BY tx_date DESC
        """,
        (session["user_id"], month),
    ).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Title", "Category", "Type", "Amount"])
    for r in rows:
        writer.writerow([r["tx_date"], r["title"], r["category"], r["tx_type"], r["amount"]])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=expenses_{month}.csv"},
    )


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)