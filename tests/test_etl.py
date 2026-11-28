from io import StringIO
from pathlib import Path

import pytest

from productpulse.etl import TABLE_COLUMNS, validate_csv_headers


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
