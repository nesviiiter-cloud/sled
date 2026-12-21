CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
    price INTEGER NOT NULL, art TEXT NOT NULL, label TEXT NOT NULL, desc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY, productId INTEGER NOT NULL REFERENCES products(id),
    buyer TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('Создан', 'Принят')),
    created TEXT NOT NULL, updated TEXT NOT NULL,
    checkout_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS http_log (
    id INTEGER PRIMARY KEY, requestId TEXT NOT NULL UNIQUE, at TEXT NOT NULL,
    method TEXT NOT NULL, path TEXT NOT NULL, code INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_log (
    id INTEGER PRIMARY KEY, requestId TEXT NOT NULL UNIQUE, at TEXT NOT NULL,
    action TEXT NOT NULL, type TEXT NOT NULL, actor TEXT NOT NULL,
    productId INTEGER NOT NULL REFERENCES products(id), orderId INTEGER REFERENCES orders(id)
);

CREATE TABLE IF NOT EXISTS delivery_messages (
    orderId INTEGER PRIMARY KEY REFERENCES orders(id),
    at TEXT NOT NULL,
    coordinates TEXT NOT NULL,
    requestId TEXT NOT NULL REFERENCES app_log(requestId)
);
