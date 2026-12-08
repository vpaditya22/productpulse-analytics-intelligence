"""Generate synthetic CSVs and load them into PostgreSQL."""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from productpulse.config import database_url
from productpulse.synthetic import CHANNELS, EVENTS, FEATURES, PLANS, write_csvs

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = ROOT / "data" / "generated"
SCHEMA = ROOT / "sql" / "schema.sql"
TABLE_COLUMNS = {
    "customers": ("customer_id", "created_at", "acquisition_channel", "country", "plan", "is_synthetic"),
    "events": ("event_id", "customer_id", "event_name", "occurred_at", "feature_name"),
    "subscriptions": ("subscription_id", "customer_id", "started_at", "ended_at", "plan", "monthly_price", "status"),
    "experiment_assignments": ("experiment_id", "customer_id", "variant", "exposed_at", "converted"),
}
PRIMARY_KEY_FIELDS = {
    "customers": ("customer_id",),
    "events": ("event_id",),
    "subscriptions": ("subscription_id",),
    "experiment_assignments": ("experiment_id", "customer_id"),
}


def validate_csv_headers(data_dir: str | Path = DEFAULT_DATA_DIR) -> dict[str, Path]:
    """Check every generated file and its column order before touching the database."""
    directory = Path(data_dir)
    paths: dict[str, Path] = {}
    for table, columns in TABLE_COLUMNS.items():
        file_path = directory / f"{table}.csv"
        if not file_path.is_file():
            raise FileNotFoundError(f"Missing {file_path}; run with --generate first.")
        with file_path.open(newline="", encoding="utf-8") as csv_file:
            reader = csv.reader(csv_file)
            header = next(reader, None)
            if tuple(header or ()) != columns:
                expected = ", ".join(columns)
                raise ValueError(f"Unexpected header in {file_path}; expected: {expected}.")
            for row in reader:
                if len(row) != len(columns):
                    raise ValueError(
                        f"Invalid row width in {file_path} at line {reader.line_num}; "
                        f"expected {len(columns)} values, got {len(row)}."
                    )
        paths[table] = file_path
    return paths


def validate_csv_primary_keys(data_dir: str | Path = DEFAULT_DATA_DIR) -> dict[str, Path]:
    """Reject blank or duplicate table keys before the database load begins."""
    paths = validate_csv_headers(data_dir)
    for table, key_fields in PRIMARY_KEY_FIELDS.items():
        seen: set[tuple[str, ...]] = set()
        with paths[table].open(newline="", encoding="utf-8") as csv_file:
            for line_number, row in enumerate(csv.DictReader(csv_file), start=2):
                key = tuple((row.get(field) or "").strip() for field in key_fields)
                if any(not part for part in key):
                    raise ValueError(
                        f"Blank primary key in {table}.csv at line {line_number}."
                    )
                if key in seen:
                    key_label = ", ".join(key_fields)
                    raise ValueError(
                        f"Duplicate primary key ({key_label}) in {table}.csv at line {line_number}."
                    )
                seen.add(key)
    return paths


def validate_csv_references(data_dir: str | Path = DEFAULT_DATA_DIR) -> dict[str, Path]:
    """Reject records that refer to customers absent from the customer export."""
    paths = validate_csv_primary_keys(data_dir)
    with paths["customers"].open(newline="", encoding="utf-8") as csv_file:
        customer_ids = {
            (row.get("customer_id") or "").strip()
            for row in csv.DictReader(csv_file)
        }

    for table in ("events", "subscriptions", "experiment_assignments"):
        with paths[table].open(newline="", encoding="utf-8") as csv_file:
            for line_number, row in enumerate(csv.DictReader(csv_file), start=2):
                customer_id = (row.get("customer_id") or "").strip()
                if customer_id not in customer_ids:
                    raise ValueError(
                        f"Unknown customer_id {customer_id!r} in {table}.csv at line {line_number}."
                    )
    return paths


def validate_csv_domains(data_dir: str | Path = DEFAULT_DATA_DIR) -> dict[str, Path]:
    """Reject unsupported categorical values before the database is truncated."""
    paths = validate_csv_references(data_dir)
    allowed = {
        ("customers", "acquisition_channel"): set(CHANNELS),
        ("customers", "plan"): {plan for plan, _ in PLANS},
        ("events", "event_name"): set(EVENTS),
        ("subscriptions", "plan"): {plan for plan, _ in PLANS},
        ("subscriptions", "status"): {"active", "cancelled", "past_due"},
        ("experiment_assignments", "variant"): {"control", "treatment"},
    }
    for table in TABLE_COLUMNS:
        with paths[table].open(newline="", encoding="utf-8") as csv_file:
            for line_number, row in enumerate(csv.DictReader(csv_file), start=2):
                for (allowed_table, field), values in allowed.items():
                    if table != allowed_table:
                        continue
                    value = (row.get(field) or "").strip()
                    if value not in values:
                        choices = ", ".join(sorted(values))
                        raise ValueError(
                            f"Unsupported {field} {value!r} in {table}.csv at line {line_number}; "
                            f"expected one of: {choices}."
                        )
                if table == "customers":
                    country = (row.get("country") or "").strip()
                    if len(country) != 2 or not country.isalpha() or not country.isupper():
                        raise ValueError(
                            f"Invalid country code in customers.csv at line {line_number}."
                        )
                    synthetic_flag = (row.get("is_synthetic") or "").strip().casefold()
                    if synthetic_flag not in {"true", "false"}:
                        raise ValueError(
                            f"Invalid is_synthetic boolean in customers.csv at line {line_number}."
                        )
                elif table == "events":
                    event_name = (row.get("event_name") or "").strip()
                    feature_name = (row.get("feature_name") or "").strip()
                    if event_name == "feature_used" and feature_name not in FEATURES:
                        raise ValueError(
                            f"Invalid feature_name in events.csv at line {line_number}."
                        )
                    if event_name != "feature_used" and feature_name:
                        raise ValueError(
                            f"Unexpected feature_name in events.csv at line {line_number}."
                        )
                elif table == "experiment_assignments":
                    converted = (row.get("converted") or "").strip().casefold()
                    if converted not in {"true", "false"}:
                        raise ValueError(
                            f"Invalid converted boolean in experiment_assignments.csv at line {line_number}."
                        )
    return paths


def validate_csv_types(data_dir: str | Path = DEFAULT_DATA_DIR) -> dict[str, Path]:
    """Reject malformed dates, timestamps, and prices before the database load."""
    paths = validate_csv_domains(data_dir)
    date_fields = {
        "customers": ("created_at",),
        "subscriptions": ("started_at", "ended_at"),
    }
    timestamp_fields = {
        "events": ("occurred_at",),
        "experiment_assignments": ("exposed_at",),
    }
    for table in TABLE_COLUMNS:
        with paths[table].open(newline="", encoding="utf-8") as csv_file:
            for line_number, row in enumerate(csv.DictReader(csv_file), start=2):
                for field in date_fields.get(table, ()):
                    value = (row.get(field) or "").strip()
                    if not value and table == "subscriptions" and field == "ended_at":
                        continue
                    try:
                        date.fromisoformat(value)
                    except ValueError as exc:
                        raise ValueError(
                            f"Invalid {field} date in {table}.csv at line {line_number}."
                        ) from exc
                for field in timestamp_fields.get(table, ()):
                    value = (row.get(field) or "").strip()
                    try:
                        timestamp = f"{value[:-1]}+00:00" if value.endswith("Z") else value
                        datetime.fromisoformat(timestamp)
                    except ValueError as exc:
                        raise ValueError(
                            f"Invalid {field} timestamp in {table}.csv at line {line_number}."
                        ) from exc
                if table == "subscriptions":
                    value = (row.get("monthly_price") or "").strip()
                    try:
                        price = Decimal(value)
                    except InvalidOperation as exc:
                        raise ValueError(
                            f"Invalid monthly_price in subscriptions.csv at line {line_number}."
                        ) from exc
                    if not price.is_finite() or price < 0:
                        raise ValueError(
                            f"Invalid monthly_price in subscriptions.csv at line {line_number}; "
                            "expected a finite, non-negative amount."
                        )
    return paths


def load_csvs(data_dir: str | Path = DEFAULT_DATA_DIR, url: str | None = None) -> dict[str, int]:
    """Create tables and transactionally replace them from generated CSV files."""
    file_paths = validate_csv_types(data_dir)
    import psycopg
    from psycopg import sql

    counts: dict[str, int] = {}
    with psycopg.connect(url or database_url()) as conn:
        conn.execute(SCHEMA.read_text(encoding="utf-8"))
        conn.execute("TRUNCATE experiment_assignments, events, subscriptions, customers CASCADE")
        for table, columns in TABLE_COLUMNS.items():
            file_path = file_paths[table]
            with file_path.open(newline="", encoding="utf-8") as csv_file:
                query = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT CSV, HEADER TRUE)").format(
                    sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns))
                )
                # PostgreSQL COPY protocol streams rows without loading a full file into memory.
                with conn.cursor().copy(query) as copy:
                    copy.write(csv_file.read().encode("utf-8"))
            with file_path.open(newline="", encoding="utf-8") as count_file:
                counts[table] = sum(1 for _ in csv.DictReader(count_file))
        conn.execute("ANALYZE customers; ANALYZE events; ANALYZE subscriptions; ANALYZE experiment_assignments;")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true", help="regenerate reproducible synthetic CSV files")
    parser.add_argument("--load", action="store_true", help="load generated CSV files into PostgreSQL")
    parser.add_argument("--customers", type=int, default=300, help="number of synthetic customers (default: 300)")
    parser.add_argument("--seed", type=int, default=20261124, help="random seed (default: 20261124)")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args()
    if not args.generate and not args.load:
        parser.error("choose --generate, --load, or both")
    if args.generate:
        counts = write_csvs(args.data_dir, seed=args.seed, customers=args.customers)
        print(f"Generated synthetic demo tables in {args.data_dir}: {counts}")
    if args.load:
        print(f"Loaded rows: {load_csvs(args.data_dir)}")


if __name__ == "__main__":
    main()
