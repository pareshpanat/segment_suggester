# Segment Suggester (Rule-Based & AI-Powered)

This project provides two complementary approaches to automatically generate **marketing and user engagement segments** from any SQL database:

1. **Rule-Based (deterministic)** – [`segment_suggester.py`](segment_suggester.py)  
   Uses heuristics to detect key tables (users, orders, events, carts, subscriptions) and generates a curated set of predefined, high-value segment SQL queries.

2. **AI-Powered (adaptive)** – [`segment_suggester_ai.py`](segment_suggester_ai.py)  
   Uses an LLM (via OpenAI API) to analyze your schema and light stats (row counts, sample IDs, date ranges) and propose new, context-specific segments with runnable SQL.  
   *No hardcoded segment definitions — ideas are generated dynamically.*

Both scripts are designed to run on top of **SQLAlchemy-compatible databases** (SQLite, Postgres, Redshift, MySQL, Snowflake, etc.).

We also include a demo SQLite database **`sample_db.db`** pre-populated with realistic tables and data for quick testing.

---

## ✨ Features

- **Database Introspection** – Detects tables, columns, primary keys, and foreign keys.
- **Heuristics or AI** – Choose between curated rule-based segments or creative AI-generated ones.
- **SQL Output** – Generates runnable queries targeting user identifiers (id, email, user_id).
- **JSON Export** – Saves all segment suggestions to `segments_suggestions.json`.
- **Multi-DB Support** – Works with SQLite, Postgres, Redshift, MySQL, and Snowflake.
- **Demo Included** – Ready-to-use `sample_db.db` so you can test instantly.

---

## 📦 Requirements

- **Python 3.9+**
- Install dependencies:
  ```bash
  pip install -r requirements.txt


## How to Run

Run against SQLite: 

python segment_suggester.py --url "sqlite:///sample_db.db"

Run against Postgres:

python segment_suggester.py \
  --url "postgresql+psycopg://user:pass@host:5432/dbname" \
  --schema public

## Run AI Based Script

python segment_suggester_ai.py --url "sqlite:///sample_db.db" --openai_api_key {key}

python segment_suggester_ai.py --url "sqlite:///sample_db.db" --model "gpt-5.1" --temperature 0.2 --openai_api_key {key}

