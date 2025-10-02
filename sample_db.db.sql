-- Drop tables if re-running
DROP TABLE IF EXISTS users;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS events;
DROP TABLE IF EXISTS carts;
DROP TABLE IF EXISTS subscriptions;

-- USERS
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT,
    phone TEXT,
    country TEXT,
    state TEXT,
    city TEXT,
    created_at DATE,
    last_login DATE
);

-- ORDERS
CREATE TABLE orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    order_date DATE,
    amount REAL,
    status TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

-- EVENTS
CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    event_name TEXT,
    event_time DATE,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

-- CARTS
CREATE TABLE carts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    updated_at DATE,
    status TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

-- SUBSCRIPTIONS
CREATE TABLE subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    status TEXT,
    started_at DATE,
    current_period_end DATE,
    canceled_at DATE,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

-- ------------------------
-- SAMPLE DATA
-- ------------------------

-- Users
INSERT INTO users (email, phone, country, state, city, created_at, last_login) VALUES
('alice@example.com', '111-111-1111', 'US', 'CA', 'San Francisco', DATE('now','-20 days'), DATE('now','-2 days')),
('bob@example.com',   '222-222-2222', 'US', 'NY', 'New York',      DATE('now','-200 days'), DATE('now','-190 days')),
('carol@example.com', '333-333-3333', 'IN', 'MH', 'Mumbai',        DATE('now','-5 days'), DATE('now','-1 days')),
('dave@example.com',  '444-444-4444', 'US', 'TX', 'Austin',        DATE('now','-400 days'), DATE('now','-200 days')),
('eve@example.com',   '555-555-5555', 'UK', 'LN', 'London',        DATE('now','-30 days'), DATE('now','-29 days'));

-- Orders
INSERT INTO orders (user_id, order_date, amount, status) VALUES
(1, DATE('now','-15 days'), 120.50, 'completed'),
(1, DATE('now','-5 days'),  99.99, 'completed'),
(2, DATE('now','-180 days'), 200.00, 'completed'),
(2, DATE('now','-200 days'), 150.00, 'completed'),
(3, DATE('now','-3 days'),  50.00,  'completed'),
(4, DATE('now','-250 days'), 500.00, 'completed');

-- Events
INSERT INTO events (user_id, event_name, event_time) VALUES
(1, 'login', DATE('now','-2 days')),
(1, 'purchase', DATE('now','-5 days')),
(2, 'login', DATE('now','-190 days')),
(3, 'signup', DATE('now','-5 days')),
(3, 'purchase', DATE('now','-3 days')),
(4, 'login', DATE('now','-200 days'));

-- Carts
INSERT INTO carts (user_id, updated_at, status) VALUES
(3, DATE('now','-2 days'), 'open'),
(5, DATE('now','-6 days'), 'open');

-- Subscriptions
INSERT INTO subscriptions (user_id, status, started_at, current_period_end, canceled_at) VALUES
(1, 'active', DATE('now','-60 days'), DATE('now','+10 days'), NULL),
(2, 'canceled', DATE('now','-365 days'), DATE('now','-5 days'), DATE('now','-2 days')),
(3, 'active', DATE('now','-30 days'), DATE('now','+20 days'), NULL);
