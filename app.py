"""Small online store with separate Admin and Customer logins (Flask + SQLite)."""
import os
import re
import secrets
import sqlite3
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE = Path(__file__).resolve().parent
CURRENCY = "₹"
LOW_STOCK = 5
DELIVERY = {"ship_name": "Full name", "ship_phone": "Mobile number", "ship_address": "Address",
            "ship_city": "City", "ship_state": "State", "ship_pin": "PIN code"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price INTEGER NOT NULL CHECK (price > 0),      -- stored in paise
    stock INTEGER NOT NULL CHECK (stock >= 0),
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    total INTEGER NOT NULL,
    checkout_token TEXT NOT NULL UNIQUE,           -- blocks double submits
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    product_name TEXT NOT NULL,                    -- copied at time of sale
    unit_price INTEGER NOT NULL,                   -- copied at time of sale
    quantity INTEGER NOT NULL CHECK (quantity > 0)
);
"""


def connect(path):
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def load_secret(folder):
    path = folder / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text()


def create_app(db_path=None):
    app = Flask(__name__)
    db_path = Path(db_path or BASE / "data" / "shop.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    app.config.update(SECRET_KEY=load_secret(db_path.parent), DATABASE=str(db_path),
                      SESSION_COOKIE_SAMESITE="Lax")

    con = connect(db_path)
    con.executescript(SCHEMA)
    # Adds delivery columns to new and existing databases without losing data.
    have = {row["name"] for row in con.execute("PRAGMA table_info(orders)")}
    for column in DELIVERY:
        if column not in have:
            con.execute(f"ALTER TABLE orders ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    if not con.execute("SELECT 1 FROM admins").fetchone():
        password = os.environ.get("ADMIN_PASSWORD") or secrets.token_urlsafe(9)
        con.execute("INSERT INTO admins (username, password_hash) VALUES (?, ?)",
                    ("admin", generate_password_hash(password)))
        print("\n" + "=" * 52)
        print("  Admin account created. SAVE THIS, shown only once:")
        print("  username: admin")
        print(f"  password: {password}")
        print("=" * 52 + "\n", flush=True)
    con.close()

    # ---------- helpers ----------
    def db():
        if "db" not in g:
            g.db = connect(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_db(_):
        con = g.pop("db", None)
        if con:
            con.close()

    def query(sql, *args):
        return db().execute(sql, args).fetchall()

    def one(sql, *args):
        return db().execute(sql, args).fetchone()

    @app.template_filter("money")
    def money(paise):
        return f"{CURRENCY}{paise / 100:,.2f}"

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            if not sent or not secrets.compare_digest(sent.encode(), session.get("csrf", "").encode()):
                abort(400, "Your form expired. Go back, refresh the page and try again.")

    @app.context_processor
    def inject():
        admin = customer = None
        if request.path.startswith("/admin"):
            if "admin_id" in session:
                admin = one("SELECT * FROM admins WHERE id=?", session["admin_id"])
        elif "customer_id" in session:
            customer = one("SELECT * FROM customers WHERE id=?", session["customer_id"])
        return dict(csrf_token=csrf_token, admin=admin, customer=customer,
                    low_stock=LOW_STOCK, currency=CURRENCY,
                    cart_count=sum(session.get("cart", {}).values()))

    def admin_required(view):
        @wraps(view)
        def wrapper(*a, **kw):
            if "admin_id" not in session:
                return redirect(url_for("admin_login"))
            return view(*a, **kw)
        return wrapper

    def customer_required(view):
        @wraps(view)
        def wrapper(*a, **kw):
            if "customer_id" not in session:
                flash("Please log in to continue.", "error")
                return redirect(url_for("login"))
            return view(*a, **kw)
        return wrapper

    # ---------- customer accounts ----------
    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            if not name or "@" not in email or len(password) < 8:
                flash("Enter your name, a valid email and a password of 8+ characters.", "error")
            else:
                try:
                    cur = db().execute(
                        "INSERT INTO customers (name, email, password_hash) VALUES (?,?,?)",
                        (name, email, generate_password_hash(password)))
                except sqlite3.IntegrityError:
                    flash("That email is already registered.", "error")
                else:
                    session["customer_id"] = cur.lastrowid
                    session["cart"] = {}
                    session.pop("delivery", None)
                    flash("Account created. Welcome!", "ok")
                    return redirect(url_for("shop"))
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            row = one("SELECT * FROM customers WHERE email=?",
                      request.form.get("email", "").strip().lower())
            if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
                session["customer_id"] = row["id"]
                session["cart"] = {}
                session.pop("delivery", None)
                return redirect(url_for("shop"))
            flash("Wrong email or password.", "error")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.pop("customer_id", None)
        session.pop("cart", None)
        session.pop("delivery", None)
        return redirect(url_for("shop"))

    # ---------- shopping ----------
    @app.route("/")
    def shop():
        q = request.args.get("q", "").strip()
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        products = query(
            "SELECT * FROM products WHERE active=1 AND "
            "(name LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\') ORDER BY name",
            like, like)
        return render_template("shop.html", products=products, q=q)

    def cart_lines():
        lines, cart = [], session.get("cart", {})
        for pid, qty in list(cart.items()):
            p = one("SELECT * FROM products WHERE id=? AND active=1", int(pid))
            if p is None:
                del cart[pid]
                session.modified = True
                continue
            lines.append({"product": p, "qty": qty, "subtotal": p["price"] * qty})
        return lines

    @app.post("/cart/add/<int:pid>")
    @customer_required
    def cart_add(pid):
        p = one("SELECT * FROM products WHERE id=? AND active=1", pid) or abort(404)
        qty = request.form.get("qty", 1, type=int)
        cart = session.get("cart", {})
        wanted = cart.get(str(pid), 0) + max(qty, 1)
        if wanted > p["stock"]:
            flash(f"Only {p['stock']} of {p['name']} in stock.", "error")
        else:
            cart[str(pid)] = wanted
            session["cart"] = cart
            flash(f"Added {p['name']} to your cart.", "ok")
        return redirect(url_for("shop"))

    @app.route("/cart")
    @customer_required
    def cart():
        lines = cart_lines()
        # Pre-fill from what was just typed, else from the last order.
        saved = session.get("delivery")
        if not saved:
            last = one("SELECT * FROM orders WHERE customer_id=? AND ship_address<>'' "
                       "ORDER BY id DESC", session["customer_id"])
            me = one("SELECT name FROM customers WHERE id=?", session["customer_id"])
            saved = {k: last[k] for k in DELIVERY} if last else {"ship_name": me["name"]}
        return render_template("cart.html", lines=lines, delivery=saved,
                               total=sum(l["subtotal"] for l in lines),
                               token=secrets.token_hex(16))

    @app.post("/cart/update/<int:pid>")
    @customer_required
    def cart_update(pid):
        items = session.get("cart", {})
        qty = request.form.get("qty", 0, type=int)
        if qty > 0 and str(pid) in items:
            items[str(pid)] = qty
        else:
            items.pop(str(pid), None)
        session["cart"] = items
        return redirect(url_for("cart"))

    def delivery_problem(d):
        missing = [label for key, label in DELIVERY.items() if not d[key]]
        if missing:
            return "Please fill in: " + ", ".join(missing) + "."
        if not re.fullmatch(r"(\+91)?[6-9][0-9]{9}", d["ship_phone"].replace(" ", "")):
            return "Enter a valid 10-digit mobile number."
        if not re.fullmatch(r"[1-9][0-9]{5}", d["ship_pin"]):
            return "Enter a valid 6-digit PIN code."
        return None

    @app.post("/checkout")
    @customer_required
    def checkout():
        """Create the order and reduce stock in ONE transaction: all or nothing."""
        items = session.get("cart", {})
        if not items:
            flash("Your cart is empty.", "error")
            return redirect(url_for("cart"))
        delivery = {k: request.form.get(k, "").strip()[:300] for k in DELIVERY}
        session["delivery"] = delivery
        problem = delivery_problem(delivery)
        if problem:
            flash(problem, "error")
            return redirect(url_for("cart"))
        con = db()
        con.execute("BEGIN IMMEDIATE")  # one buyer writes at a time
        try:
            lines, total = [], 0
            for pid, qty in items.items():
                p = one("SELECT * FROM products WHERE id=? AND active=1", int(pid))
                if p is None:
                    problem = "A product in your cart is no longer sold."
                elif p["stock"] < qty:
                    problem = f"Only {p['stock']} of {p['name']} left. Please update your cart."
                if problem:
                    break
                lines.append((p, qty))
                total += p["price"] * qty
            if not problem and total != request.form.get("total", type=int):
                problem = "Prices or your cart changed. Please check the new total."
            if problem:
                con.execute("ROLLBACK")
                flash(problem, "error")
                return redirect(url_for("cart"))
            order_id = con.execute(
                f"INSERT INTO orders (customer_id, total, checkout_token, {', '.join(DELIVERY)}) "
                f"VALUES (?,?,?{',?' * len(DELIVERY)})",
                (session["customer_id"], total, request.form.get("token", ""),
                 *delivery.values())).lastrowid
            for p, qty in lines:
                con.execute("UPDATE products SET stock = stock - ? WHERE id=?", (qty, p["id"]))
                con.execute(
                    "INSERT INTO order_items (order_id, product_id, product_name, unit_price, quantity) "
                    "VALUES (?,?,?,?,?)", (order_id, p["id"], p["name"], p["price"], qty))
            con.execute("COMMIT")
        except sqlite3.IntegrityError:
            con.execute("ROLLBACK")
            flash("This order was already submitted. Check your purchase history.", "error")
            return redirect(url_for("history"))
        except Exception:
            con.execute("ROLLBACK")
            raise
        session["cart"] = {}
        flash(f"Order #{order_id} placed. Thank you!", "ok")
        return redirect(url_for("history"))

    def with_items(orders):
        return [(o, query("SELECT * FROM order_items WHERE order_id=?", o["id"])) for o in orders]

    @app.route("/history")
    @customer_required
    def history():
        orders = query("SELECT * FROM orders WHERE customer_id=? ORDER BY id DESC",
                       session["customer_id"])
        return render_template("history.html", orders=with_items(orders))

    # ---------- admin ----------
    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if request.method == "POST":
            row = one("SELECT * FROM admins WHERE username=?",
                      request.form.get("username", "").strip())
            if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
                session["admin_id"] = row["id"]
                return redirect(url_for("dashboard"))
            flash("Wrong username or password.", "error")
        return render_template("admin_login.html")

    @app.post("/admin/logout")
    def admin_logout():
        session.pop("admin_id", None)
        return redirect(url_for("shop"))

    ORDER_LIST = ("SELECT o.*, c.name AS customer_name, c.email, "
                  "(SELECT SUM(quantity) FROM order_items WHERE order_id=o.id) AS units "
                  "FROM orders o JOIN customers c ON c.id=o.customer_id ")

    @app.route("/admin")
    @admin_required
    def dashboard():
        stats = one("SELECT (SELECT COALESCE(SUM(total),0) FROM orders) AS revenue, "
                    "(SELECT COUNT(*) FROM orders) AS orders, "
                    "(SELECT COALESCE(SUM(quantity),0) FROM order_items) AS units, "
                    "(SELECT COUNT(*) FROM customers) AS customers")
        sales = query("SELECT p.name, p.stock, p.active, COALESCE(SUM(i.quantity),0) AS sold, "
                      "COALESCE(SUM(i.quantity*i.unit_price),0) AS revenue "
                      "FROM products p LEFT JOIN order_items i ON i.product_id=p.id "
                      "GROUP BY p.id HAVING p.active=1 OR sold>0 ORDER BY revenue DESC, p.name")
        recent = query(ORDER_LIST + "ORDER BY o.id DESC LIMIT 10")
        # Graphs: revenue for each of the last 14 days, and the best-selling products.
        by_day = {r["day"]: r["total"] for r in query(
            "SELECT date(created_at) AS day, SUM(total) AS total FROM orders GROUP BY day")}
        days = [date.today() - timedelta(days=n) for n in range(13, -1, -1)]
        daily = [{"label": d.strftime("%d %b"), "value": by_day.get(d.isoformat(), 0)} for d in days]
        top = [s for s in sales if s["revenue"] > 0][:8]
        return render_template("dashboard.html", stats=stats, sales=sales, orders=recent,
                               daily=daily, daily_max=max(d["value"] for d in daily),
                               top=top, top_max=top[0]["revenue"] if top else 0)

    @app.route("/admin/latest-order")
    @admin_required
    def latest_order():
        return jsonify(id=one("SELECT COALESCE(MAX(id),0) AS id FROM orders")["id"])

    @app.route("/admin/orders")
    @admin_required
    def admin_orders():
        return render_template("orders.html", orders=query(ORDER_LIST + "ORDER BY o.id DESC"))

    @app.route("/admin/orders/<int:oid>")
    @admin_required
    def order_detail(oid):
        order = one(ORDER_LIST + "WHERE o.id=?", oid) or abort(404)
        return render_template("order.html", order=order,
                               items=query("SELECT * FROM order_items WHERE order_id=?", oid))

    @app.route("/admin/customers")
    @admin_required
    def customers():
        rows = query("SELECT c.id, c.name, c.email, c.created_at, COUNT(o.id) AS orders, "
                     "COALESCE(SUM(o.total),0) AS spent FROM customers c "
                     "LEFT JOIN orders o ON o.customer_id=c.id GROUP BY c.id ORDER BY c.id DESC")
        return render_template("customers.html", customers=rows)

    @app.route("/admin/customers/<int:cid>")
    @admin_required
    def customer_detail(cid):
        person = one("SELECT * FROM customers WHERE id=?", cid) or abort(404)
        orders = query("SELECT * FROM orders WHERE customer_id=? ORDER BY id DESC", cid)
        return render_template("customer.html", person=person, orders=with_items(orders))

    @app.route("/admin/products")
    @admin_required
    def admin_products():
        return render_template("products.html",
                               products=query("SELECT * FROM products WHERE active=1 ORDER BY name"))

    def read_product_form():
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        try:
            price = Decimal(request.form.get("price", "").strip())
            stock = int(request.form.get("stock", ""))
            if not (name and price.is_finite() and 0 < price <= 10_000_000
                    and price == price.quantize(Decimal("0.01")) and 0 <= stock <= 1_000_000):
                raise ValueError
        except (InvalidOperation, ValueError):
            flash("Enter a name, a price above 0 (max 2 decimals) and a whole stock number.", "error")
            return None
        return name, description, int(price * 100), stock

    @app.route("/admin/products/new", methods=["GET", "POST"])
    @admin_required
    def product_new():
        if request.method == "POST":
            data = read_product_form()
            if data:
                db().execute("INSERT INTO products (name, description, price, stock) VALUES (?,?,?,?)", data)
                flash("Product added.", "ok")
                return redirect(url_for("admin_products"))
        return render_template("product_form.html", product=None)

    @app.route("/admin/products/<int:pid>/edit", methods=["GET", "POST"])
    @admin_required
    def product_edit(pid):
        product = one("SELECT * FROM products WHERE id=? AND active=1", pid) or abort(404)
        if request.method == "POST":
            data = read_product_form()
            if data:
                # Save only if stock has not changed since the form was opened,
                # so a sale made in the meantime is never overwritten.
                cur = db().execute(
                    "UPDATE products SET name=?, description=?, price=?, stock=? WHERE id=? AND stock=?",
                    (*data, pid, request.form.get("old_stock", type=int)))
                if cur.rowcount:
                    flash("Product updated.", "ok")
                    return redirect(url_for("admin_products"))
                flash("Stock changed while you were editing. Check the new figure and save again.", "error")
                return redirect(url_for("product_edit", pid=pid))
        return render_template("product_form.html", product=product)

    @app.post("/admin/products/<int:pid>/delete")
    @admin_required
    def product_delete(pid):
        # Hidden rather than erased, so past orders and revenue stay correct.
        db().execute("UPDATE products SET active=0 WHERE id=?", (pid,))
        flash("Product deleted.", "ok")
        return redirect(url_for("admin_products"))

    @app.route("/admin/password", methods=["GET", "POST"])
    @admin_required
    def admin_password():
        if request.method == "POST":
            row = one("SELECT * FROM admins WHERE id=?", session["admin_id"])
            new = request.form.get("new", "")
            if not check_password_hash(row["password_hash"], request.form.get("current", "")):
                flash("Current password is wrong.", "error")
            elif len(new) < 8:
                flash("New password needs 8+ characters.", "error")
            else:
                db().execute("UPDATE admins SET password_hash=? WHERE id=?",
                             (generate_password_hash(new), row["id"]))
                flash("Password changed.", "ok")
                return redirect(url_for("dashboard"))
        return render_template("password.html")

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000)
