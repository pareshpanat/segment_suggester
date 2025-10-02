#!/usr/bin/env python3
"""
AI Segment Suggester:
1) Connects to a database via SQLAlchemy
2) Introspects tables/columns (+ basic stats)
3) Asks an LLM to propose marketing segments and SQL (JSON-out)
4) Writes segments to segments_suggestions.json

Examples:
  python segment_suggester_ai.py --url "sqlite:///sample_db.db"
  # Postgres:
  python segment_suggester_ai.py --url "postgresql+psycopg://user:pass@host:5432/db" --schema public
"""

import os
import json
import argparse
from typing import Any, Dict, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.inspection import inspect
import re

# ----------------------------
# DB Introspection & Sampling
# ----------------------------

def get_engine(url: str) -> Engine:
    return create_engine(url)

def resolve_default_schema(engine: Engine, schema: Optional[str]) -> Optional[str]:
    if schema:
        return schema
    name = engine.dialect.name
    # Postgres/Redshift default to "public"
    if name in ("postgresql", "redshift"):
        return "public"
    # SQLite/Snowflake/MySQL: let dialect handle it or URL encodes DB/SCHEMA
    return None

def introspect_schema(engine: Engine, schema: Optional[str]) -> Dict[str, Any]:
    insp = inspect(engine)
    target_schema = resolve_default_schema(engine, schema)

    tables = insp.get_table_names(schema=target_schema)
    meta = {}

    for t in tables:
        cols = insp.get_columns(t, schema=target_schema)
        col_names = [c["name"] for c in cols]
        pks = insp.get_pk_constraint(t, schema=target_schema).get("constrained_columns") or []
        fks = insp.get_foreign_keys(t, schema=target_schema)
        meta[t] = {
            "columns": col_names,
            "pk": pks,
            "fks": [
                {
                    "constrained_columns": fk.get("constrained_columns"),
                    "referred_table": fk.get("referred_table"),
                    "referred_columns": fk.get("referred_columns"),
                }
                for fk in fks
            ],
        }
    return {"schema": target_schema, "tables": meta}

def safe_scalar(conn, sql: str, params: dict = None, default=None):
    try:
        res = conn.execute(text(sql), params or {})
        row = res.fetchone()
        return row[0] if row else default
    except Exception:
        return default

def sample_table_stats(engine: Engine, introspected: Dict[str, Any]) -> Dict[str, Any]:
    """Collect lightweight stats per table: row_count, examples for key-ish columns, min/max dates."""
    stats = {}
    schema = introspected["schema"]
    with engine.connect() as conn:
        for t, info in introspected["tables"].items():
            fq = f"{schema}.{t}" if schema else t
            table_stat = {"row_count": None, "examples": {}, "date_ranges": {}}

            # Row count
            table_stat["row_count"] = safe_scalar(conn, f"SELECT COUNT(*) FROM {fq}", default=None)

            cols = info["columns"]
            # Examples for likely identifier columns
            interesting = [c for c in cols if any(k in c.lower() for k in ["id", "email", "user", "customer", "account"])]
            interesting = interesting[:4]
            for c in interesting:
                ex = None
                try:
                    res = conn.execute(text(f"SELECT DISTINCT {c} FROM {fq} WHERE {c} IS NOT NULL LIMIT 3"))
                    ex = [r[0] for r in res.fetchall()]
                except Exception:
                    ex = None
                table_stat["examples"][c] = ex

            # Date ranges for time-ish columns
            timeish = [c for c in cols if any(k in c.lower() for k in ["date", "time", "created", "updated", "login"])]
            for c in timeish[:4]:
                min_dt = safe_scalar(conn, f"SELECT MIN({c}) FROM {fq}", default=None)
                max_dt = safe_scalar(conn, f"SELECT MAX({c}) FROM {fq}", default=None)
                table_stat["date_ranges"][c] = {"min": min_dt, "max": max_dt}

            stats[t] = table_stat
    return stats

# ----------------------------
# AI: Prompt & Response Parsing
# ----------------------------

def build_ai_prompt(db_meta: Dict[str, Any], table_stats: Dict[str, Any]) -> str:
    """
    Builds a prompt that describes the schema + light stats and asks the model
    to return JSON segments with fields: name, description, rationale, sql.
    """
    system = (
        "You are a senior lifecycle marketing analyst and SQL expert. "
        "Given a relational schema, propose high-impact marketing segments for campaigns "
        "(activation, retention, win-back, monetization, referrals). "
        "Return STRICT JSON (no prose) following the required schema. "
        "Prefer ANSI-SQL; avoid engine-specific functions if possible."
    )

    context = {
        "schema": db_meta["schema"],
        "tables": db_meta["tables"],
        "stats": table_stats,
        "requirements": {
            "json_contract": {
                "type": "object",
                "properties": {
                    "segments": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "description": {"type": "string"},
                                "rationale": {"type": "string"},
                                "sql": {"type": "string"}
                            },
                            "required": ["name", "sql"]
                        }
                    }
                },
                "required": ["segments"]
            },
            "guidelines": [
                "Reference the discovered table/column names exactly.",
                "Include 6–12 diverse segments spanning activation, monetization, churn, and engagement.",
                "When dates are needed, use relative windows like INTERVAL '30 day' where possible; for SQLite use DATE('now','-30 day').",
                "Each segment SQL must SELECT a user identifier (id/email/user_id) and be runnable as-is.",
                "If multiple plausible identifiers exist, select one and keep it consistent."
            ]
        }
    }

    return json.dumps({"system": system, "context": context}, indent=2)

def _segments_json_schema():
    # Every object explicitly sets "additionalProperties": false
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "segments": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "rationale": {"type": "string"},
                        "sql": {"type": "string"}
                    },
                    # With strict=True, include EVERY property here
                    "required": ["name", "description", "rationale", "sql"]
                }
            }
        },
        "required": ["segments"]
    }

def _extract_json(text: str) -> str:
    if not isinstance(text, str):
        raise RuntimeError("Model returned non-text content.")
    try:
        json.loads(text)
        return text
    except Exception:
        pass
    m = re.search(r"```json\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m = re.search(r"```\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    return text

def call_openai_for_segments(prompt_json: str, client, model: str = "gpt-4o", temperature: float = 0.2) -> dict:
    """
    Uses Chat Completions with JSON schema. Requires a recent 'openai' SDK.
    Falls back (without schema) if the SDK doesn't support response_format.
    """
    system_msg = (
        "You are a senior lifecycle marketing analyst and SQL expert. "
        "Given a relational schema and light stats, propose high-impact marketing segments. "
        "Return STRICT JSON only that matches the provided JSON schema (no extra keys, no prose). "
        "Prefer ANSI-SQL; avoid engine-specific functions when possible."
    )

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": prompt_json},
    ]

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "segments_schema",
                    "schema": _segments_json_schema(),
                    "strict": True
                },
            },
        )
        raw = resp.choices[0].message.content
    except TypeError:
        # Older SDKs: no response_format support — ask, then parse
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
        )
        raw = resp.choices[0].message.content

    cleaned = _extract_json(raw)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        snippet = (raw or "")[:500]
        raise RuntimeError(f"Model did not return valid JSON: {e}\nRaw snippet: {snippet}")

# ----------------------------
# Runner
# ----------------------------

def main():
    ap = argparse.ArgumentParser(description="AI-based segment suggester (no hardcoded segments).")
    ap.add_argument("--url", default=os.getenv("DATABASE_URL"), help="SQLAlchemy URL (e.g., sqlite:///sample_db.db)")
    ap.add_argument("--schema", default=None, help="Logical schema (Postgres/Redshift). Omit for SQLite.")
    ap.add_argument("--out", default="segments_suggestions_ai.json", help="Output JSON file")
    ap.add_argument("--model", default=os.getenv("OPENAI_MODEL", "gpt-4o"), help="AI model name")
    ap.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature")

    # NEW: allow runtime API key (falls back to env var)
    ap.add_argument("--openai_api_key", default=None, help="OpenAI API key (overrides OPENAI_API_KEY env var)")

    args = ap.parse_args()

    if not args.url:
        raise SystemExit("Provide --url or set DATABASE_URL.")

    # Connect & introspect
    try:
        engine = get_engine(args.url)
        meta = introspect_schema(engine, args.schema)
        stats = sample_table_stats(engine, meta)
    except SQLAlchemyError as e:
        raise SystemExit(f"Connection/introspection failed: {e}")

    # Prepare OpenAI client (CLI arg takes precedence over env var)
    api_key = args.openai_api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise SystemExit(
            "AI provider not configured. Pass --openai_api_key or set OPENAI_API_KEY in environment."
        )

    try:
        from openai import OpenAI  # OpenAI Python SDK (Responses API)
        client = OpenAI(api_key=api_key)
    except Exception as e:
        raise SystemExit(f"OpenAI SDK not available/usable: {e}")

    # Build AI prompt
    prompt = build_ai_prompt(meta, stats)

    # Call AI
    data = call_openai_for_segments(prompt, client=client, model=args.model, temperature=args.temperature)

    # Persist
    payload = {
        "connection": {"schema": meta["schema"], "url_driver": engine.dialect.name},
        "metadata": meta,
        "stats": stats,
        "segments": data.get("segments", [])
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    print(f"\nGenerated {len(payload['segments'])} AI segments → {args.out}")
    for i, seg in enumerate(payload["segments"], 1):
        print(f"\n[{i}] {seg.get('name','(no name)')}")
        if seg.get("description"):
            print(f" - {seg['description']}")
        if seg.get("rationale"):
            print(f" - {seg['rationale']}")
        print("SQL:\n" + seg.get("sql", "").strip())

if __name__ == "__main__":
    main()
