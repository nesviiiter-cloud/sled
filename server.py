import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from flask import Flask, abort, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from offline import sync
from history import archive_lock, archive_path, restore_missing

ROOT = Path(__file__).resolve().parent
DELIVERY_COORDINATES = "43.238372, 76.913979"
ORDER_COLUMNS = "id, productId, buyer, status, created, updated"


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_app(db_path=None):
    path = Path(db_path) if db_path else ROOT / "data" / "sled.sqlite3"
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    folder = archive_path(path)
    with archive_lock(folder):
        restore_missing(path, folder)
        conn = connect(path)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
            products = json.loads((ROOT / "products.json").read_text(encoding="utf-8"))
            with conn:
                conn.executemany(
                    "INSERT OR IGNORE INTO products (id,name,category,price,art,label,desc) "
                    "VALUES (:id,:name,:category,:price,:art,:label,:desc)", products)
        finally:
            conn.close()

    app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="/static")
    app.json.ensure_ascii = False

    sync(path)

    def db():
        if "conn" not in g:
            if not path.is_file():
                abort(503, "Рабочая база отсутствует. Перезапустите стенд для восстановления из архива.")
            g.conn = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=15)
            g.conn.row_factory = sqlite3.Row
            g.conn.execute("PRAGMA foreign_keys = ON")
        return g.conn

    @app.teardown_appcontext
    def close_connection(error):
        if "conn" in g:
            g.conn.close()

    @app.before_request
    def begin_action():
        # Чтение панели и загрузка ресурсов не являются действиями покупателя.
        if request.path.startswith(("/api/items/", "/api/orders/")) or request.path == "/api/orders":
            db().execute("BEGIN IMMEDIATE")
            g.request_id = str(uuid4())
            g.started = utc_now()

    @app.after_request
    def finish_action(response):
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if "request_id" in g:
            if response.status_code >= 400:
                db().rollback()
            db().execute(
                "INSERT INTO http_log (requestId,at,method,path,code) VALUES (?,?,?,?,?)",
                (g.request_id, g.started, request.method, request.path, response.status_code))
            db().commit()
            try:
                sync(path)
            except (OSError, sqlite3.Error, ValueError):
                app.logger.exception("Не удалось завершить архивацию и выгрузку отчёта.")
                response = jsonify(error="Запрос записан в БД. Архив или отчёт не обновлён. "
                                   "Проверьте свободное место, закройте CSV и выполните python offline.py.")
                response.status_code = 503
                response.headers["Cache-Control"] = "no-store"
            response.headers["X-Request-ID"] = g.request_id
        return response

    @app.errorhandler(HTTPException)
    def api_error(error):
        response = error.get_response()
        if request.path.startswith("/api/"):
            response.data = app.json.dumps({"error": error.description})
            response.content_type = "application/json"
        return response

    def record(action, event_type, actor, product_id, order_id=None):
        db().execute(
            "INSERT INTO app_log (requestId,at,action,type,actor,productId,orderId) "
            "VALUES (?,?,?,?,?,?,?)",
            (g.request_id, utc_now(), action, event_type, actor, product_id, order_id))

    def product(product_id):
        if product_id > 2**63 - 1:
            abort(404, "Товар не найден.")
        row = db().execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if row is None:
            abort(404, "Товар не найден.")
        return row

    @app.get("/analysis")
    def analysis_report():
        # Выдаём уже опубликованный согласованный снимок без записи запроса в журнал.
        response = send_file(folder / "traces" / "report.html", conditional=False)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.route("/api/items/<int:product_id>", methods=["GET"], provide_automatic_options=False)
    def view(product_id):
        row = product(product_id)
        if request.method == "HEAD":
            return "", 200
        record("view", "item.viewed", "U17", product_id)
        return jsonify(dict(row))

    @app.post("/api/orders")
    def create_order():
        body = request.get_json(silent=True)
        product_id = body.get("productId") if isinstance(body, dict) else None
        if type(product_id) is not int or not 0 < product_id <= 2**63-1:
            abort(400, "Передайте целое положительное значение productId.")
        product(product_id)
        key = request.headers.get("Idempotency-Key")
        if key is not None:
            if not 1 <= len(key) <= 128:
                abort(400, "Недопустимый ключ оформления заказа.")
            existing = db().execute("SELECT id,productId FROM orders WHERE checkout_key=?", (key,)).fetchone()
            if existing:
                if existing["productId"] != product_id:
                    abort(409, "Ключ оформления уже использован для другого товара.")
                return jsonify(orderId=existing["id"])
        at = utc_now()
        order_id = db().execute(
            "INSERT INTO orders (productId,buyer,status,created,updated,checkout_key) "
            "VALUES (?,'U17','Создан',?,?,?)", (product_id, at, at, key)).lastrowid
        record("create", "order.created", "U17", product_id, order_id)
        return jsonify(orderId=order_id), 201

    @app.patch("/api/orders/<int:order_id>")
    def accept_order(order_id):
        if order_id > 2**63 - 1:
            abort(404, "Заказ не найден.")
        if request.get_json(silent=True) != {"status": "Принят"}:
            abort(400, "Допустимый новый статус — «Принят».")
        row = db().execute("SELECT productId,status FROM orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            abort(404, "Заказ не найден.")
        if row["status"] != "Создан":
            abort(409, "Заказ уже принят.")
        db().execute("UPDATE orders SET status='Принят', updated=? WHERE id=?", (utc_now(), order_id))
        record("accept", "order.accepted", "S03", row["productId"], order_id)
        db().execute(
            "INSERT INTO delivery_messages (orderId,at,coordinates,requestId) VALUES (?,?,?,?)",
            (order_id, utc_now(), DELIVERY_COORDINATES, g.request_id))
        return jsonify(orderId=order_id)

    @app.get("/api/state")
    def state():
        conn = db()
        conn.execute("BEGIN")  # Единый снимок для всех вкладок панели.
        def rows(query):
            return [dict(row) for row in conn.execute(query)]
        return jsonify(
            products=rows("SELECT * FROM products ORDER BY id"),
            orders=rows(f"SELECT {ORDER_COLUMNS} FROM orders ORDER BY id"),
            deliveries=rows("SELECT orderId,at,coordinates,requestId FROM delivery_messages ORDER BY orderId"),
            events=rows("SELECT * FROM app_log ORDER BY id"),
            http=rows("SELECT * FROM http_log ORDER BY id"))

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8000, debug=False)
