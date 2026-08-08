import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB = Path(__file__).resolve().parents[1] / "traceback.db"
DB_PATH = Path(os.getenv("TRACEBACK_DB_PATH", DEFAULT_DB))

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS assets (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, asset_type TEXT NOT NULL,
  owner TEXT, description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lineage_edges (
  upstream_id TEXT NOT NULL REFERENCES assets(id),
  downstream_id TEXT NOT NULL REFERENCES assets(id),
  PRIMARY KEY (upstream_id, downstream_id)
);
CREATE TABLE IF NOT EXISTS evidence (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,
  asset_id TEXT NOT NULL REFERENCES assets(id),
  occurred_at TEXT NOT NULL, title TEXT NOT NULL,
  details_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
  id TEXT PRIMARY KEY, title TEXT NOT NULL,
  failed_asset_id TEXT NOT NULL REFERENCES assets(id),
  initial_evidence_id TEXT NOT NULL REFERENCES evidence(id),
  detected_at TEXT NOT NULL, symptom TEXT NOT NULL,
  expected_root_cause_id TEXT REFERENCES evidence(id)
);
CREATE TABLE IF NOT EXISTS investigation_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  incident_id TEXT NOT NULL REFERENCES incidents(id),
  engine TEXT NOT NULL, status TEXT NOT NULL,
  result_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

ASSETS = [
    ("raw_customers", "raw_customers", "source", "Customer Platform", "Raw customer records."),
    ("stg_customers", "stg_customers", "dbt_model", "Customer Data", "Normalized customer records."),
    ("raw_payments", "raw_payments", "source", "Payments Platform", "Raw payment events."),
    ("stg_payments", "stg_payments", "dbt_model", "Payments Analytics", "Typed payment records."),
    ("orders", "orders", "dbt_model", "Orders Analytics", "Joined orders and customers."),
    ("fct_revenue", "fct_revenue", "dbt_model", "Finance Analytics", "Recognized revenue facts."),
    ("exec_dashboard", "executive_revenue_dashboard", "dashboard", "Finance Analytics", "Executive revenue reporting."),
]

EDGES = [
    ("raw_customers", "stg_customers"),
    ("stg_customers", "orders"),
    ("raw_payments", "stg_payments"),
    ("stg_payments", "fct_revenue"),
    ("orders", "fct_revenue"),
    ("fct_revenue", "exec_dashboard"),
]

EVIDENCE = [
    ("TEST_220", "test_pass", "orders", "2026-08-08T10:20:00Z", "orders.customer_id not-null test passed", {"column": "customer_id", "test": "not_null", "status": "passed"}),
    ("SCHEMA_104", "schema_change", "stg_customers", "2026-08-08T10:38:00Z", "customer_id renamed to customer_key", {"change": "column_renamed", "old_column": "customer_id", "new_column": "customer_key"}),
    ("SCHEMA_105", "schema_change", "stg_customers", "2026-08-08T10:54:00Z", "marketing_opt_in description updated", {"change": "description_updated", "column": "marketing_opt_in"}),
    ("DEPLOY_103", "transformation_change", "raw_payments", "2026-08-08T10:52:00Z", "Payment description cleanup deployed", {"field": "description", "change": "formatting_only"}),
    ("TEST_221", "test_failure", "orders", "2026-08-08T11:00:00Z", "orders.customer_id not-null test failed", {"column": "customer_id", "test": "not_null", "status": "failed"}),
    ("TEST_301", "test_pass", "stg_payments", "2026-08-08T11:15:00Z", "stg_payments freshness test passed", {"test": "freshness", "status": "passed"}),
    ("SOURCE_302", "source_delay", "raw_payments", "2026-08-08T11:44:00Z", "raw_payments ingestion delayed by 47 minutes", {"delay_minutes": 47, "expected_interval_minutes": 10}),
    ("SCHEMA_303", "schema_change", "raw_customers", "2026-08-08T11:51:00Z", "marketing_opt_in description updated", {"change": "description_updated", "column": "marketing_opt_in"}),
    ("TEST_304", "test_failure", "stg_payments", "2026-08-08T12:00:00Z", "stg_payments freshness test failed", {"test": "freshness", "status": "failed", "lag_minutes": 47}),
    ("TEST_400", "test_pass", "fct_revenue", "2026-08-08T12:25:00Z", "fct_revenue order_id uniqueness passed", {"column": "order_id", "test": "unique", "status": "passed"}),
    ("TRANSFORM_401", "transformation_change", "orders", "2026-08-08T12:43:00Z", "Orders join key changed from order_id to customer_id", {"change": "join_key_changed", "old_key": "order_id", "new_key": "customer_id"}),
    ("SCHEMA_402", "schema_change", "stg_payments", "2026-08-08T12:49:00Z", "Payment status column description updated", {"change": "description_updated", "column": "payment_status"}),
    ("TEST_403", "test_failure", "fct_revenue", "2026-08-08T13:00:00Z", "fct_revenue order_id uniqueness failed", {"column": "order_id", "test": "unique", "status": "failed", "duplicates": 184}),
    ("TEST_500", "test_pass", "stg_payments", "2026-08-08T12:45:00Z", "stg_payments amount type test passed", {"column": "amount", "test": "numeric_type", "status": "passed"}),
    ("SCHEMA_501", "schema_change", "raw_payments", "2026-08-08T13:08:00Z", "amount changed from decimal to text", {"change": "column_type_changed", "column": "amount", "old_type": "decimal", "new_type": "text"}),
    ("DEPLOY_502", "transformation_change", "stg_customers", "2026-08-08T13:12:00Z", "Customer name casing standardized", {"field": "customer_name", "change": "upper_to_title_case"}),
    ("TEST_503", "test_failure", "stg_payments", "2026-08-08T13:20:00Z", "stg_payments amount numeric type failed", {"column": "amount", "test": "numeric_type", "status": "failed"}),
    ("TEST_600", "test_failure", "raw_customers", "2026-08-08T15:00:00Z", "raw_customers email validity failed", {"column": "email", "test": "valid_email", "status": "failed"}),
    ("TEST_700", "test_pass", "fct_revenue", "2026-08-08T14:40:00Z", "fct_revenue payment_status accepted values passed", {"column": "payment_status", "test": "accepted_values", "status": "passed"}),
    ("SCHEMA_701", "schema_change", "stg_payments", "2026-08-08T15:05:00Z", "payment_status type changed", {"change": "column_type_changed", "column": "payment_status", "old_type": "text", "new_type": "integer"}),
    ("SCHEMA_702", "schema_change", "stg_payments", "2026-08-08T15:07:00Z", "payment_status allowed values changed", {"change": "allowed_values_changed", "column": "payment_status", "removed_value": "pending"}),
    ("TEST_703", "test_failure", "fct_revenue", "2026-08-08T15:25:00Z", "fct_revenue payment_status accepted values failed", {"column": "payment_status", "test": "accepted_values", "status": "failed"}),
]

INCIDENTS = [
    ("INC_18", "Revenue dashboard dropped 37%", "orders", "TEST_221", "2026-08-08T11:00:00Z", "A not-null test failed after a customer model change.", "SCHEMA_104"),
    ("INC_24", "Payment model is 47 minutes stale", "stg_payments", "TEST_304", "2026-08-08T12:00:00Z", "The latest payment partition did not arrive on time.", "SOURCE_302"),
    ("INC_31", "Duplicate recognized revenue records", "fct_revenue", "TEST_403", "2026-08-08T13:00:00Z", "The unique order identifier test found 184 duplicates.", "TRANSFORM_401"),
    ("INC_37", "Payment amount type check failed", "stg_payments", "TEST_503", "2026-08-08T13:20:00Z", "Payment amounts can no longer be parsed as numeric values.", "SCHEMA_501"),
    ("INC_42", "Customer email validity declined", "raw_customers", "TEST_600", "2026-08-08T15:00:00Z", "Email validation failed without a recent related change.", None),
    ("INC_48", "Payment status values became invalid", "fct_revenue", "TEST_703", "2026-08-08T15:25:00Z", "Two upstream payment-status changes are equally plausible.", None),
]


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    finally:
        db.close()

def initialize() -> None:
    with connect() as db:
        db.executescript(SCHEMA)
        db.executemany(
            "INSERT OR IGNORE INTO assets VALUES (?, ?, ?, ?, ?)", ASSETS
        )
        db.executemany(
            "INSERT OR IGNORE INTO lineage_edges VALUES (?, ?)", EDGES
        )
        db.executemany(
            """INSERT OR IGNORE INTO evidence
               (id, kind, asset_id, occurred_at, title, details_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [(*item[:5], json.dumps(item[5])) for item in EVIDENCE],
        )
        db.executemany(
            """INSERT OR IGNORE INTO incidents
               (id, title, failed_asset_id, initial_evidence_id, detected_at,
                symptom, expected_root_cause_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            INCIDENTS,
        )


def save_run(incident_id: str, engine: str, status: str, result: dict) -> int:
    with connect() as db:
        cursor = db.execute(
            """INSERT INTO investigation_runs
               (incident_id, engine, status, result_json)
               VALUES (?, ?, ?, ?)""",
            (incident_id, engine, status, json.dumps(result)),
        )
        return int(cursor.lastrowid)
