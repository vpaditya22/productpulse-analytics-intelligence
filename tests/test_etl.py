from io import StringIO
from pathlib import Path

import pytest

from productpulse.etl import (
    TABLE_COLUMNS,
    validate_csv_domains,
    validate_csv_headers,
    validate_csv_primary_keys,
    validate_csv_references,
    validate_csv_types,
)


def _mock_csv_files(monkeypatch, overrides=None, missing=(), rows=None):
    overrides = overrides or {}
    rows = rows or {}

    def is_file(path):
        return path.name not in missing

    def open_csv(path, *args, **kwargs):
        columns = overrides.get(path.stem, TABLE_COLUMNS[path.stem])
        content = ",".join(columns) + "\n"
        content += "\n".join(rows.get(path.stem, ()))
        return StringIO(content)

    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(Path, "open", open_csv)


def test_validate_csv_headers_accepts_expected_files_and_order(monkeypatch):
    _mock_csv_files(monkeypatch)

    paths = validate_csv_headers(Path("demo-csv"))

    assert set(paths) == set(TABLE_COLUMNS)
    assert all(path.is_file() for path in paths.values())


def test_validate_csv_headers_rejects_reordered_columns(monkeypatch):
    reordered = tuple(reversed(TABLE_COLUMNS["customers"]))
    _mock_csv_files(monkeypatch, {"customers": reordered})

    with pytest.raises(ValueError, match="Unexpected header.*customers.csv"):
        validate_csv_headers(Path("demo-csv"))


def test_validate_csv_headers_reports_missing_file(monkeypatch):
    _mock_csv_files(monkeypatch, missing={"events.csv"})

    with pytest.raises(FileNotFoundError, match="events.csv"):
        validate_csv_headers(Path("demo-csv"))


@pytest.mark.parametrize("row", ["C00001,2025-01-01", "C00001,2025-01-01,organic,US,free,true,extra"])
def test_validate_csv_headers_rejects_malformed_row_width(monkeypatch, row):
    _mock_csv_files(monkeypatch, rows={"customers": [row]})

    with pytest.raises(ValueError, match="Invalid row width.*customers.csv at line 2"):
        validate_csv_headers(Path("demo-csv"))


def test_validate_csv_primary_keys_rejects_duplicate_customer_ids(monkeypatch):
    rows = {
        "customers": [
            "C00001,2025-01-01,organic,US,free,true",
            "C00001,2025-02-01,paid_search,IN,starter,true",
        ]
    }
    _mock_csv_files(monkeypatch, rows=rows)

    with pytest.raises(ValueError, match="Duplicate primary key.*customers.csv"):
        validate_csv_primary_keys(Path("demo-csv"))


def test_validate_csv_primary_keys_checks_composite_experiment_key(monkeypatch):
    assignment = "EXP-1,C00001,control,2025-01-01T00:00:00+00:00,false"
    _mock_csv_files(monkeypatch, rows={"experiment_assignments": [assignment, assignment]})

    with pytest.raises(ValueError, match="Duplicate primary key.*experiment_assignments.csv"):
        validate_csv_primary_keys(Path("demo-csv"))


def test_validate_csv_primary_keys_rejects_blank_key(monkeypatch):
    _mock_csv_files(monkeypatch, rows={"customers": [",2025-01-01,organic,US,free,true"]})

    with pytest.raises(ValueError, match="Blank primary key.*customers.csv"):
        validate_csv_primary_keys(Path("demo-csv"))


def test_validate_csv_references_rejects_orphaned_event(monkeypatch):
    rows = {
        "customers": ["C00001,2025-01-01,organic,US,free,true"],
        "events": ["E00001,C99999,feature_used,2025-01-01T00:00:00+00:00,dashboard"],
    }
    _mock_csv_files(monkeypatch, rows=rows)

    with pytest.raises(ValueError, match="Unknown customer_id.*events.csv at line 2"):
        validate_csv_references(Path("demo-csv"))


def test_validate_csv_references_accepts_customer_references(monkeypatch):
    rows = {
        "customers": ["C00001,2025-01-01,organic,US,free,true"],
        "events": ["E00001,C00001,feature_used,2025-01-01T00:00:00+00:00,dashboard"],
        "subscriptions": ["S00001,C00001,2025-01-01,,free,0.0,active"],
        "experiment_assignments": ["EXP-1,C00001,control,2025-01-01T00:00:00+00:00,false"],
    }
    _mock_csv_files(monkeypatch, rows=rows)

    paths = validate_csv_references(Path("demo-csv"))

    assert set(paths) == set(TABLE_COLUMNS)


@pytest.mark.parametrize(
    ("table", "row", "message"),
    [
        ("customers", "C00001,2025-01-01,organic,US,unknown,true", "Unsupported plan.*customers.csv"),
        ("customers", "C00001,2025-01-01,unknown,US,free,true", "Unsupported acquisition_channel.*customers.csv"),
        ("customers", "C00001,2025-01-01,organic,USA,free,true", "Invalid country code"),
        ("customers", "C00001,2025-01-01,organic,US,free,yes", "Invalid is_synthetic boolean"),
        ("events", "E00001,C00001,unknown,2025-01-01T00:00:00+00:00,", "Unsupported event_name.*events.csv"),
        ("events", "E00001,C00001,feature_used,2025-01-01T00:00:00+00:00,unknown", "Invalid feature_name"),
    ],
)
def test_validate_csv_domains_rejects_invalid_categorical_values(monkeypatch, table, row, message):
    rows = {"customers": ["C00001,2025-01-01,organic,US,free,true"]}
    rows[table] = [row]
    _mock_csv_files(monkeypatch, rows=rows)

    with pytest.raises(ValueError, match=message):
        validate_csv_domains(Path("demo-csv"))


@pytest.mark.parametrize(
    ("table", "row", "message"),
    [
        ("customers", "C00001,not-a-date,organic,US,free,true", "Invalid created_at date"),
        ("events", "E00001,C00001,signup,not-a-timestamp,", "Invalid occurred_at timestamp"),
        ("subscriptions", "S00001,C00001,2025-01-01,,free,abc,active", "Invalid monthly_price"),
        ("subscriptions", "S00001,C00001,2025-01-01,,free,-1,active", "Invalid monthly_price"),
        ("experiment_assignments", "EXP-1,C00001,control,not-a-timestamp,false", "Invalid exposed_at timestamp"),
    ],
)
def test_validate_csv_types_rejects_invalid_dates_timestamps_and_prices(
    monkeypatch, table, row, message
):
    rows = {"customers": ["C00001,2025-01-01,organic,US,free,true"]}
    rows[table] = [row]
    _mock_csv_files(monkeypatch, rows=rows)

    with pytest.raises(ValueError, match=message):
        validate_csv_types(Path("demo-csv"))


