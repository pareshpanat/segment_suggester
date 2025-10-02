#!/usr/bin/env python3
"""
Segment Suggester: connect to a database, inspect schema, and propose campaign-worthy segments with SQL.

Supports any SQLAlchemy URL, including:
  - Postgres:  postgresql+psycopg://user:pass@host:5432/dbname
  - Redshift:  redshift+psycopg2://user:pass@host:5439/dbname
  - MySQL:     mysql+pymysql://user:pass@host:3306/dbname
  - SQLite:    sqlite:///local.db
  - Snowflake: snowflake://<user>:<password>@<account>/<database>/<schema>?warehouse=<wh>&role=<role>

Usage:
  python segment_suggester.py --url "$DATABASE_URL" --schema public
"""

import os
import re
import json
import argparse
from collections import defaultdict, Counter

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.inspection import inspect


# ----------------------------
# Helpers: heuristics & naming
# ----------------------------

LOWER = lambda s: (s or "").lower()

def score_table_role(table_name: str, columns: list[str]) -> dict:
    """Heuristics to score a table against roles: users, orders, events, carts, subscriptions."""
    t = LOWER(table_name)
    cols_l = [LOWER(c) for c in columns]
    scores = Counter()

    # Users
    if re.search(r"user|customer|account|member|subscriber", t):
        scores["users"] += 3
    for c in cols_l:
        if c in {"user_id", "customer_id", "account_id", "id"}:
            scores["users"] += 2
        if re.search(r"email|phone|first_name|last_name|signup|created_at|country|state|city|locale|last_login", c):
            scores["users"] += 1

    # Orders / transactions
    if re.search(r"order|transaction|payment|invoice|sale", t):
        scores["orders"] += 3
    for c in cols_l:
        if re.search(r"order_id|transaction_id|amount|total|paid|revenue|price|currency|purchased?_at|order_date", c):
            scores["orders"] += 1
        if c in {"user_id", "customer_id", "account_id"}:
            scores["orders"] += 1

    # Events
    if re.search(r"event|activity|click|open|pageview|session|track|log", t):
        scores["events"] += 3
    for c in cols_l:
        if re.search(r"event|type|verb|name|action", c):
            scores["events"] += 1
        if re.search(r"occurred_at|event_time|timestamp|ts|created_at", c):
            scores["events"] += 1
        if c in {"user_id", "customer_id", "account_id", "session_id"}:
            scores["events"] += 1

    # Carts
    if re.search(r"cart|basket|checkout", t):
        scores["carts"] += 3
    for c in cols_l:
        if re.search(r"cart|abandon|checkout|added_at|updated_at|status", c):
            scores["carts"] += 1
        if c in {"user_id", "customer_id", "account_id", "session_id"}:
            scores["carts"] += 1

    # Subscriptions
    if re.search(r"subscr|plan|billing", t):
        scores["subscriptions"] += 3
    for c in cols_l:
        if re.search(r"plan|status|renew|trial|period|start|end|cancel", c):
            scores["subscriptions"] += 1
        if c in {"user_id", "customer_id", "account_id"}:
            scores["subscriptions"] += 1

    return scores


def pick_best_tables(role_scores: dict[str, Counter]) -> dict:
    """Pick the highest scoring table for each role."""
    result = {}
    for role in ["users", "orders", "events", "carts", "subscriptions"]:
        best = None
        best_score = -1
        for t, scores in role_scores.items():
            s = scores.get(role, 0)
            if s > best_score:
                best, best_score = t, s
        if best_score > 0:
            result[role] = best
    return result


def find_col(candidates: list[str], columns: list[str]) -> str | None:
    """Return the first matching column by name heuristic."""
    cl = [LOWER(c) for c in columns]
    for cand in candidates:
        if cand in cl:
            # Return actual cased version
            return columns[cl.index(cand)]
    # try regex contains
    for cand in candidates:
        for i, c in enumerate(cl):
            if cand in c:
                return columns[i]
    return None


# --------------------------------
# Introspection & environment glue
# --------------------------------

def get_engine(url: str) -> Engine:
    engine = create_engine(url)
    return engine

def get_schema(insp, engine: Engine, schema: str | None) -> str | None:
    if schema:
        return schema
    # Default per-dialect
    name = engine.dialect.name
    if name in ("postgresql", "redshift"):
        return "public"
    # Snowflake requires explicit DB.SCHEMA in URL or here
    return None

def introspect(engine: Engine, schema: str | None):
    insp = inspect(engine)
    target_schema = get_schema(insp, engine, schema)
    tables = insp.get_table_names(schema=target_schema)
    meta = {}
    for t in tables:
        cols = [c["name"] for c in insp.get_columns(t, schema=target_schema)]
        pks = insp.get_pk_constraint(t, schema=target_schema).get("constrained_columns") or []
        meta[t] = {"columns": cols, "pks": pks}
    return meta, target_schema


# -----------------------
# Segment SQL generation
# -----------------------

def sql_ident(name: str):
    # simple identifier wrapper to be safe across vendors (avoid quoting unless needed)
    return name

def build_segments(mapping: dict, meta: dict, schema: str | None) -> list[dict]:
    """Create segment suggestions (name, description, rationale, sql). Only include segments we can support."""
    segs = []
    users_t = mapping.get("users")
    orders_t = mapping.get("orders")
    events_t = mapping.get("events")
    carts_t = mapping.get("carts")
    subs_t = mapping.get("subscriptions")

    def fq(t):  # fully qualified
        return f"{schema}.{t}" if schema else t

    # Useful columns per table
    def cols(t): return meta[t]["columns"] if t and t in meta else []

    # Users columns
    user_id_col = find_col(["user_id", "customer_id", "account_id", "id"], cols(users_t)) if users_t else None
    email_col   = find_col(["email"], cols(users_t)) if users_t else None
    phone_col   = find_col(["phone", "phone_number", "mobile"], cols(users_t)) if users_t else None
    created_col = find_col(["created_at", "signup_at", "joined_at", "created", "registered_at"], cols(users_t)) if users_t else None
    country_col = find_col(["country"], cols(users_t)) if users_t else None
    state_col   = find_col(["state", "region", "province"], cols(users_t)) if users_t else None
    city_col    = find_col(["city"], cols(users_t)) if users_t else None
    last_login  = find_col(["last_login", "last_seen_at", "last_active_at"], cols(users_t)) if users_t else None

    # Orders columns
    o_uid = find_col(["user_id", "customer_id", "account_id"], cols(orders_t)) if orders_t else None
    o_time = find_col(["purchased_at", "order_date", "created_at", "paid_at"], cols(orders_t)) if orders_t else None
    o_amount = find_col(["amount", "total_amount", "grand_total", "total", "price", "revenue"], cols(orders_t)) if orders_t else None
    o_status = find_col(["status", "state"], cols(orders_t)) if orders_t else None

    # Events columns
    e_uid = find_col(["user_id", "customer_id", "account_id", "session_id"], cols(events_t)) if events_t else None
    e_time = find_col(["occurred_at", "event_time", "timestamp", "ts", "created_at"], cols(events_t)) if events_t else None
    e_type = find_col(["event", "event_name", "type", "action", "verb"], cols(events_t)) if events_t else None

    # Carts columns
    c_uid = find_col(["user_id", "customer_id", "account_id", "session_id"], cols(carts_t)) if carts_t else None
    c_time = find_col(["updated_at", "created_at", "added_at"], cols(carts_t)) if carts_t else None
    c_status = find_col(["status", "state"], cols(carts_t)) if carts_t else None

    # Subscriptions columns
    s_uid = find_col(["user_id", "customer_id", "account_id"], cols(subs_t)) if subs_t else None
    s_status = find_col(["status", "state"], cols(subs_t)) if subs_t else None
    s_end = find_col(["current_period_end", "renews_at", "expires_at", "end_at"], cols(subs_t)) if subs_t else None
    s_cancel = find_col(["canceled_at", "cancelled_at"], cols(subs_t)) if subs_t else None
    s_start = find_col(["started_at", "start_at", "current_period_start"], cols(subs_t)) if subs_t else None

    # Utility predicates
    def and_ok(*xs): return all(xs)

    # 1) Active users last 30 days (events) or last_login
    if users_t and last_login:
        segs.append({
            "name": "Active last 30d (last_login)",
            "description": "Users who logged in or were active in the last 30 days.",
            "rationale": f"Targets engaged users based on {users_t}.{last_login}.",
            "sql": f"""
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier
FROM {fq(users_t)} u
WHERE u.{last_login} >= CURRENT_DATE - INTERVAL '30 day';
""".strip()
        })
    elif users_t and events_t and and_ok(e_uid, e_time, user_id_col):
        segs.append({
            "name": "Active last 30d (events)",
            "description": "Users with at least one event in the last 30 days.",
            "rationale": f"Uses {events_t} activity as engagement.",
            "sql": f"""
WITH active AS (
  SELECT DISTINCT {e_uid} AS uid
  FROM {fq(events_t)}
  WHERE {e_time} >= CURRENT_DATE - INTERVAL '30 day'
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier
FROM {fq(users_t)} u
JOIN active a ON a.uid = u.{user_id_col};
""".strip()
        })

    # 2) High LTV (top 10% by total spend)
    if and_ok(users_t, orders_t, user_id_col, o_uid, o_amount):
        segs.append({
            "name": "High LTV (top 10%)",
            "description": "Top 10% customers by total spend.",
            "rationale": f"RFM-style high-value cohort computed from {orders_t}.{o_amount}.",
            "sql": f"""
WITH spend AS (
  SELECT {o_uid} AS uid, SUM({o_amount}) AS total_spend
  FROM {fq(orders_t)}
  GROUP BY {o_uid}
),
ranked AS (
  SELECT uid, total_spend,
         NTILE(10) OVER (ORDER BY total_spend DESC) AS decile
  FROM spend
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier, r.total_spend
FROM ranked r
JOIN {fq(users_t)} u ON u.{user_id_col} = r.uid
WHERE r.decile = 1;
""".strip()
        })

    # 3) Churn risk (no orders in 90d but >=2 historical)
    if and_ok(users_t, orders_t, user_id_col, o_uid, o_time):
        segs.append({
            "name": "Churn risk (no purchase 90d, had ≥2 before)",
            "description": "Customers with at least 2 past purchases but none in last 90 days.",
            "rationale": "Good for win-back campaigns.",
            "sql": f"""
WITH hist AS (
  SELECT {o_uid} AS uid,
         COUNT(*) FILTER (WHERE {o_time} < CURRENT_DATE - INTERVAL '90 day') AS before_cnt,
         COUNT(*) FILTER (WHERE {o_time} >= CURRENT_DATE - INTERVAL '90 day') AS recent_cnt
  FROM {fq(orders_t)}
  GROUP BY {o_uid}
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier
FROM hist h
JOIN {fq(users_t)} u ON u.{user_id_col} = h.uid
WHERE h.before_cnt >= 2 AND h.recent_cnt = 0;
""".strip()
        })

    # 4) First-time buyers last 7 days
    if and_ok(users_t, orders_t, user_id_col, o_uid, o_time):
        segs.append({
            "name": "First-time buyers (last 7d)",
            "description": "Users whose first purchase happened within the last 7 days.",
            "rationale": "Great for onboarding/upsell sequence.",
            "sql": f"""
WITH first_order AS (
  SELECT {o_uid} AS uid, MIN({o_time}) AS first_at
  FROM {fq(orders_t)}
  GROUP BY {o_uid}
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier, f.first_at
FROM first_order f
JOIN {fq(users_t)} u ON u.{user_id_col} = f.uid
WHERE f.first_at >= CURRENT_DATE - INTERVAL '7 day';
""".strip()
        })

    # 5) New signups with no purchase (within 14d)
    if and_ok(users_t, user_id_col, created_col) and and_ok(orders_t, o_uid):
        segs.append({
            "name": "New signups (14d) with no purchase",
            "description": "Recently registered users who haven’t purchased yet.",
            "rationale": "Nurture flows and coupon nudges.",
            "sql": f"""
WITH buyers AS (
  SELECT DISTINCT {o_uid} AS uid FROM {fq(orders_t)}
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier
FROM {fq(users_t)} u
LEFT JOIN buyers b ON b.uid = u.{user_id_col}
WHERE u.{created_col} >= CURRENT_DATE - INTERVAL '14 day'
  AND b.uid IS NULL;
""".strip()
        })

    # 6) Cart abandoners (last 7d)
    if and_ok(users_t, carts_t, user_id_col, c_uid, c_time):
        status_filter = f"AND c.{c_status} NOT IN ('completed','purchased')" if c_status else ""
        segs.append({
            "name": "Cart abandoners (last 7d)",
            "description": "Users with a cart updated recently but not checked out.",
            "rationale": "Classic recovery campaign.",
            "sql": f"""
WITH carted AS (
  SELECT DISTINCT {c_uid} AS uid
  FROM {fq(carts_t)} c
  WHERE c.{c_time} >= CURRENT_DATE - INTERVAL '7 day'
  {status_filter}
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier
FROM carted x
JOIN {fq(users_t)} u ON u.{user_id_col} = x.uid;
""".strip()
        })

    # 7) Subscription expiring soon (next 14d) or canceled
    if and_ok(users_t, subs_t, user_id_col, s_uid) and (s_end or s_cancel):
        if s_end:
            segs.append({
                "name": "Subs expiring soon (≤14d)",
                "description": "Active subscribers whose current period ends within 14 days.",
                "rationale": "Renewal reminders / save offers.",
                "sql": f"""
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier, s.{s_end} AS period_end
FROM {fq(subs_t)} s
JOIN {fq(users_t)} u ON u.{user_id_col} = s.{s_uid}
WHERE s.{s_end} BETWEEN CURRENT_DATE AND CURRENT_DATE + INTERVAL '14 day'
{f"  AND s.{s_status} = 'active'" if s_status else ""};
""".strip()
            })
        if s_cancel:
            segs.append({
                "name": "Recently canceled (last 30d)",
                "description": "Subscribers who canceled in the last 30 days.",
                "rationale": "Win-back before they churn for good.",
                "sql": f"""
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier, s.{s_cancel} AS canceled_at
FROM {fq(subs_t)} s
JOIN {fq(users_t)} u ON u.{user_id_col} = s.{s_uid}
WHERE s.{s_cancel} >= CURRENT_DATE - INTERVAL '30 day';
""".strip()
            })

    # 8) Geography targeting (country/state)
    if users_t and (country_col or state_col or city_col):
        geo_col = country_col or state_col or city_col
        segs.append({
            "name": f"Geo cohort by {geo_col}",
            "description": f"Users grouped by location field {geo_col} for localized promos.",
            "rationale": "Tailor campaigns by geography.",
            "sql": f"""
SELECT {geo_col}, COUNT(*) AS users
FROM {fq(users_t)}
GROUP BY {geo_col}
ORDER BY users DESC;
""".strip()
        })

    # 9) Power users (events ≥ N in 30d)
    if and_ok(users_t, events_t, user_id_col, e_uid, e_time):
        segs.append({
            "name": "Power users (≥10 events in 30d)",
            "description": "Highly engaged users by event volume.",
            "rationale": "Good for advocacy/referral programs.",
            "sql": f"""
WITH counts AS (
  SELECT {e_uid} AS uid, COUNT(*) AS evt_30d
  FROM {fq(events_t)}
  WHERE {e_time} >= CURRENT_DATE - INTERVAL '30 day'
  GROUP BY {e_uid}
)
SELECT u.{user_id_col} AS user_id, u.{email_col if email_col else user_id_col} AS identifier, c.evt_30d
FROM counts c
JOIN {fq(users_t)} u ON u.{user_id_col} = c.uid
WHERE c.evt_30d >= 10;
""".strip()
        })

    # 10) Inactive users (no events AND no orders in 180d)
    if and_ok(users_t, user_id_col) and (and_ok(orders_t, o_uid, o_time) or and_ok(events_t, e_uid, e_time)):
        pieces = []
        if and_ok(orders_t, o_uid, o_time):
            pieces.append(f"""
  NOT EXISTS (
    SELECT 1 FROM {fq(orders_t)} o
    WHERE o.{o_uid} = u.{user_id_col}
      AND o.{o_time} >= CURRENT_DATE - INTERVAL '180 day'
  )
""".rstrip())
        if and_ok(events_t, e_uid, e_time):
            pieces.append(f"""
  NOT EXISTS (
    SELECT 1 FROM {fq(events_t)} e
    WHERE e.{e_uid} = u.{user_id_col}
      AND e.{e_time} >= CURRENT_DATE - INTERVAL '180 day'
  )
""".rstrip())
        condition = " AND ".join(pieces)
        segs.append({
            "name": "Dormant users (180d no activity)",
            "description": "Users with no orders and/or events in last 180 days.",
            "rationale": "Reactivation campaigns.",
            "sql": f"""
SELECT u.{user_id_col} AS user_id, {f"u.{email_col}" if email_col else f"u.{user_id_col}"} AS identifier
FROM {fq(users_t)} u
WHERE {condition};
""".strip()
        })

    return segs


# -----------------------
# Runner / CLI
# -----------------------

def main():
    ap = argparse.ArgumentParser(description="Inspect DB schema and propose marketing segments with SQL.")
    ap.add_argument("--url", help="SQLAlchemy database URL (or set DATABASE_URL)", default=os.getenv("DATABASE_URL"))
    ap.add_argument("--schema", help="Schema name (optional; defaults per-dialect)", default=None)
    ap.add_argument("--out", help="Output JSON path", default="segments_suggestions.json")
    args = ap.parse_args()

    if not args.url:
        raise SystemExit("Error: Please provide --url or set DATABASE_URL.")

    try:
        engine = get_engine(args.url)
        meta, schema = introspect(engine, args.schema)
    except SQLAlchemyError as e:
        raise SystemExit(f"Connection/introspection failed: {e}")

    # Score tables
    role_scores = {}
    for t, info in meta.items():
        role_scores[t] = score_table_role(t, info["columns"])
    mapping = pick_best_tables(role_scores)

    print("\n=== Discovered tables (best guess) ===")
    for role, t in mapping.items():
        print(f"  {role:14s} → {t}")

    # Build segments
    segs = build_segments(mapping, meta, schema)

    # Also include context used to build
    output = {
        "connection": {"schema": schema},
        "mapping": mapping,
        "segments": segs,
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    # Console preview
    print("\n=== Suggested Segments ===")
    if not segs:
        print("No segments could be generated from the detected schema. You may need users/orders/events tables.")
    for i, s in enumerate(segs, 1):
        print(f"\n[{i}] {s['name']}\n - {s['description']}\n - {s['rationale']}\nSQL:\n{s['sql']}")

    print(f"\nSaved {len(segs)} segments to {args.out}\n")


if __name__ == "__main__":
    main()
