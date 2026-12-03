from io import StringIO
from pathlib import Path

import pytest

import productpulse.synthetic as synthetic
from productpulse.synthetic import generate_records, write_csvs


def test_synthetic_generator_is_deterministic_and_labeled():
    first = generate_records(seed=7, customers=12)
    second = generate_records(seed=7, customers=12)
    assert first == second
    assert len(first["customers"]) == 12
    assert all(row["is_synthetic"] is True for row in first["customers"])


def test_event_and_experiment_rows_reference_customers():
    tables = generate_records(seed=9, customers=25)
    ids = {row["customer_id"] for row in tables["customers"]}
    assert all(row["customer_id"] in ids for row in tables["events"])
    assert all(row["customer_id"] in ids for row in tables["experiment_assignments"])
    assert {row["variant"] for row in tables["experiment_assignments"]} <= {"control", "treatment"}


def test_paid_demo_data_has_active_and_cancelled_subscriptions():
    statuses = {row["status"] for row in generate_records(seed=20261124, customers=300)["subscriptions"]}
    assert statuses == {"active", "cancelled"}


@pytest.mark.parametrize(
    ("customers", "error"),
    [(0, ValueError), (-1, ValueError), (1.5, TypeError), (True, TypeError), ("12", TypeError)],
)
def test_synthetic_generator_rejects_invalid_customer_counts(customers, error):
    with pytest.raises(error, match="customers must"):
        generate_records(customers=customers)


@pytest.mark.parametrize("seed", [True, 1.5, "not-an-integer"])
def test_synthetic_generator_rejects_invalid_seeds(seed):
    with pytest.raises(TypeError, match="seed must be an integer"):
        generate_records(seed=seed)


def test_write_csvs_replaces_existing_files_only_after_a_complete_write(monkeypatch):
    opened = []
    unlinked = []
    replaced = []

    def pretend_open(path, mode="r", *args, **kwargs):
        opened.append(path.name)
        return StringIO()

    def pretend_replace(path, target):
        replaced.append((path.name, target.name))

    def pretend_unlink(path, missing_ok=False):
        unlinked.append(path.name)

    monkeypatch.setattr(Path, "mkdir", lambda *args, **kwargs: None)
    monkeypatch.setattr(Path, "open", pretend_open)
    monkeypatch.setattr(Path, "replace", pretend_replace)
    monkeypatch.setattr(Path, "unlink", pretend_unlink)
    monkeypatch.setattr(
        synthetic.csv.DictWriter,
        "writerows",
        lambda self, rows: (_ for _ in ()).throw(OSError("simulated disk error")),
    )

    with pytest.raises(OSError, match="simulated disk error"):
        write_csvs(Path("virtual-output"), customers=2)

    assert opened == unlinked
    assert all(name.startswith(".") and name.endswith(".tmp") for name in opened)
    assert replaced == []
