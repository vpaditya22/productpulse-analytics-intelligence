# Analytics demo validation

This runbook describes checks to perform locally; it does not claim that they have been executed.

1. Start the local PostgreSQL service with `docker compose up -d postgres`.
2. Configure the local environment using the README instructions.
3. Run `python -m productpulse.etl --generate --seed 20261124 --customers 300`.
4. Run `python -m productpulse.etl --load` against the dedicated demo database only. Loading replaces demo tables.
5. Check the customer count and synthetic-data marker:

```sql
SELECT COUNT(*) AS customers,
       COUNT(*) FILTER (WHERE is_synthetic IS TRUE) AS synthetic_customers
FROM customers;
```

Both counts should be 300 for this run. Check for orphaned events:

```sql
SELECT COUNT(*) AS orphan_events
FROM events e
LEFT JOIN customers c ON c.customer_id = e.customer_id
WHERE c.customer_id IS NULL;
```

Expect zero orphan events. Repeat generation with the same seed and customer count to check reproducibility. Run `pytest -q` and `ruff check src tests app.py`. Open the dashboard and confirm that the displayed data is identified as synthetic. Do not interpret demo experiment results as evidence of real customer behavior.
