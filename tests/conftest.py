"""Shared pytest setup.

Every database test deletes rows. They must never touch the development
database, so before any test module imports the settings this file points
DB_NAME at TEST_DB_NAME (default `smartpos_test`), and refuses to run at all if
the two are the same.

Create the test schema once:

    docker compose exec db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e \\
      "CREATE DATABASE IF NOT EXISTS smartpos_test; \\
       GRANT ALL PRIVILEGES ON smartpos_test.* TO \\`$MYSQL_USER\\`@\\`%\\`"'
    DB_NAME=smartpos_test python scripts/init_db.py

If it does not exist, the database tests skip; they never fall back to the
development database.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

_dev_name = os.environ.get("DB_NAME", "")
_test_name = os.environ.get("TEST_DB_NAME", "smartpos_test")
if not _test_name or _test_name == _dev_name:
    raise RuntimeError(
        f"TEST_DB_NAME ({_test_name!r}) is the development database. The tests "
        "delete rows; point TEST_DB_NAME at a throwaway schema.")
os.environ["DB_NAME"] = _test_name

# Settings may already be cached if something imported them first.
from smartpos import config  # noqa: E402

config.set_settings(None)
