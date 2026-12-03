# Scaling notes

What is built for volume, what was measured, and what would change for production. Nothing here claims more than was tested.

## What was tested

- The `small` seed: 8 companies (4 clients and 4 subsidiaries), 976 accounts, about 198,000 transactions, 443,000 daily balance snapshots and 5,300 payments. The backend suite and the browser run both use it. Seeding takes about a minute.
- `test_v15_hardening.py` runs `EXPLAIN QUERY PLAN` on the hot queries (transaction search by account and date, payment search by status, approvals inbox, audit by sequence, payee lookup) and fails if any becomes a full table scan.

## What was not tested

- The `medium` (5×) and `large` (15×) seeds. The generator accepts them and the queries are written for them, but neither has been run end to end, so no timings are claimed for them.
- Concurrent users. The API was exercised by one browser at a time and by the test suite.

## Design choices that matter at volume

- **Keyset pagination on the big lists** (transactions, payments, incoming payments, audit). The cursor carries the last sort key and ID, so there is no `OFFSET` scan. Smaller lists (payees, users, accounts) use offset paging.
- **Totals are separate queries** that aggregate in SQL over the whole filtered set. The UI loads them in parallel with the first page and never sums the loaded rows.
- **Exports run in the background** and write to disk in chunks, so a long transaction export does not build in memory. The export centre polls the job.
- **Balances are stored, not computed.** `account_balance` holds the current and prior-day values; `balance_snapshot` holds one row per account, day and balance type for history and charts.
- **Search uses SQLite FTS5** for transactions, payees and help articles (migration `0002_fts`), kept in sync by triggers.
- **Real-time updates are pushed by company** over one WebSocket, so a posting wakes only sessions that can see that company.

## What changes for production

| Area | Demo | Production |
|---|---|---|
| Database | SQLite (WAL), one writer behind a lock | PostgreSQL, partition `transaction` by `posted_date`, read replica for reporting; replace FTS5 with `tsvector` or a search service |
| Jobs | in-process scheduler with a `job` table | a queue and separate workers; the handlers are already plain functions |
| Files | local directory | object storage with lifecycle rules (statements seven years, exports seven days) |
| Events | in-process bus | a message broker; the bus interface is the seam |
| Fraud models | trained in process | a model service with versioned artefacts; every assessment already records the model version |
| Sessions | database rows | the same schema on a shared store |
| Secrets | generated on first start | a secrets manager; field-encryption keys need a re-encrypt job to rotate |

## What to watch first

1. The audit table grows fastest. Partition it by month; the verifier already takes a limit.
2. Free-text transaction search is the one query that can still scan widely. Cap it to a date range in production or move it to a search service.
3. The dashboard runs one query per widget. On a large company add a short per-user cache; there is none today.
