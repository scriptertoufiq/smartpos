# SmartPOS

A desktop Point of Sale and Inventory Management System.
Python + PyQt5 + MySQL. No web framework, no ORM — plain SQL through
`mysql-connector-python`.

> **Status: working.** Sales, held bills, returns, purchases, stock, customer
> and supplier ledgers, reports, invoices and backup/restore are implemented
> and covered by tests.

## Requirements

- Python 3.11+
- Docker Desktop (runs MySQL; the app itself runs natively)

## Getting started

```bash
cp .env.example .env

python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt

docker compose up -d              # MySQL on :3306, phpMyAdmin on :8080
```

The schema and seed data load automatically the first time the container
starts, from `docker/mysql/init/`.

Then run the app:

```bash
PYTHONPATH=src python -m smartpos
```

Or use the helper, which starts the database, waits for it and launches the app:

```bash
./scripts/run_dev.sh
```

Default login: **admin / admin123** — change it after the first sign-in.

## Why Docker only covers the database

A PyQt5 application needs a display server, which a container does not have. The
database, though, benefits from being containerized: every team member gets the
same MySQL 8 with the same schema and no local install. So `docker compose`
runs MySQL and phpMyAdmin, and the app runs on your machine against it.

If the shop already has its own MySQL server, skip Docker entirely and apply the
schema with `python scripts/init_db.py`.

## Layout

```
smartpos/
├── docker/mysql/
│   ├── init/                  schema + seed, applied on first container start
│   │   ├── 001_master_data.sql   users, warehouses, categories, products, parties
│   │   ├── 002_transactions.sql  purchase, sale, sale return
│   │   ├── 003_stock.sql         stock levels, movement ledger, transfers
│   │   ├── 004_payments.sql      customer/supplier payments, document numbers
│   │   ├── 005_seed.sql          default warehouse, units, admin user, settings
│   │   └── 006_test_grants.sh    scratch schemas for the test suite
│   └── my.cnf                 InnoDB, utf8mb4, READ-COMMITTED, strict mode
├── docs/
│   ├── SYSTEM_DESIGN.md   the whole design: context, DFDs, sequences, UI, security
│   ├── PLAN.md            architecture diagrams + module-by-module build plan
│   ├── DATABASE.md        full schema design, open decisions
│   └── ARCHITECTURE.md    layer rules and the data-consistency invariants
├── scripts/
│   ├── init_db.py             apply the schema to a non-Docker MySQL
│   ├── backup.py              back up / restore from the command line
│   ├── manage_users.py        reset passwords, create accounts
│   ├── demo_data.py           fill a database with sample data
│   └── run_dev.sh             start db, wait, launch app
├── src/smartpos/
│   ├── main.py                entry point  (python -m smartpos)
│   ├── config.py              settings from .env
│   ├── core/                  constants, exceptions, logging, password hashing
│   ├── db/                    connection pool, transactions, repository base
│   ├── models/                dataclasses, one per table
│   ├── services/              business rules — the layer worth testing
│   ├── ui/                    PyQt5: main window, login, 15 views, stylesheet
│   ├── reports/               invoice rendering, PDF/Excel export
│   └── utils/                 barcode, formatting, validators
└── tests/
```

## Database

22 tables, described in [docs/DATABASE.md](docs/DATABASE.md). The ones that
carry the most weight:

| Table | Holds |
|---|---|
| `stock` | quantity on hand, one row per product per warehouse |
| `stock_movements` | append-only ledger; every stock change with its source document |
| `sales` / `sale_items` | invoices; line items keep `unit_cost` for profit reporting |
| `sale_returns` / `sale_return_items` | returns, linked back to the original sale line |
| `purchases` / `purchase_items` | supplier purchases, with payment status |
| `stock_transfers` | warehouse-to-warehouse movement |

`stock` is the fast lookup; `stock_movements` is the audit trail. They are
always written together, in one transaction, through
`StockService.apply_movement()`.

## Backups

```bash
python scripts/backup.py              # take a backup
python scripts/backup.py --list
python scripts/backup.py --restore backups/smartpos_<stamp>.sql
```

A backup is two files in `BACKUP_DIR`: `smartpos_<stamp>.sql` (the database)
and, when products have pictures, `smartpos_<stamp>.media.zip` (the images from
`MEDIA_DIR`). **Copy both** when moving to another machine; a restore puts back
both. Before replacing anything, a restore saves the current database and
images as `smartpos_before_restore_<stamp>.*`.

## Build order

Whole-system design (context, data flow, process, UI, security):
**[docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md)**.
Build plan with per-module tasks and acceptance criteria:
**[docs/PLAN.md](docs/PLAN.md)**.

The dependency order that avoids rework:

1. `config` → `db/connection` → `core/logging` (app starts, connects)
2. `core/security` + `services/auth_service` + `ui/login_dialog` (sign in)
3. `ui/main_window` with an empty stack (a window appears)
4. Master data: warehouse → category → product → customer → supplier
5. `services/stock_service` — build this before anything that moves stock
6. `purchase_service` (stock in) → `sale_service` (stock out) → `sale_return_service`
7. `report_service`, `reports/`, `backup_service`

## Development

The database tests delete rows, so they run against `TEST_DB_NAME`
(default `smartpos_test`), never `DB_NAME`. `tests/conftest.py` switches the
name before anything connects and refuses to start if the two are equal.
Create the test schema once:

```bash
docker compose exec db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e \
  "CREATE DATABASE IF NOT EXISTS smartpos_test; \
   GRANT ALL PRIVILEGES ON smartpos_test.* TO \`$MYSQL_USER\`@\`%\`"'
DB_NAME=smartpos_test python scripts/init_db.py
```

Then:

```bash
pytest                  # database tests skip if MySQL is not reachable
ruff check src tests
black src tests
```
