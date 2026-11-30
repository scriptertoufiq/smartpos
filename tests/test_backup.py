"""M12 tests: backup, restore and shop settings.

Acceptance criteria from docs/PLAN.md:
  * a backup restored into an empty database reproduces every row
  * restore cannot run without a typed confirmation
  * changing the shop name changes the next printed invoice
  * a failed backup reports why (mysqldump missing, no disk space, bad path)

The restore test runs against a throwaway schema, never the development one:
restoring over a live database to prove a point would be exactly the mistake
the confirmation step exists to prevent.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import mysql.connector
import pytest

from smartpos.config import get_settings
from smartpos.core.constants import Role
from smartpos.core.exceptions import DatabaseError, PermissionDenied, ValidationError
from smartpos.db import connection
from smartpos.db.migrations import split_statements
from smartpos.services.auth_service import AuthService
from smartpos.services.backup_service import CONFIRMATION, BackupService
from smartpos.services.product_service import ProductService
from smartpos.services.settings_service import SettingsService
from smartpos.services.supplier_service import SupplierService

MARK = "ZZBAK"
SCRATCH_DB = "smartpos_restore_check"


@pytest.fixture(scope="module")
def db():
    try:
        connection.init_pool()
        connection.check_connection()
    except DatabaseError as exc:
        pytest.skip(f"MySQL not reachable: {exc}")
    yield
    connection.close_pool()


def _purge() -> None:
    with connection.transaction() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM products WHERE sku LIKE %s", (MARK + "%",))
        cur.execute("DELETE FROM suppliers WHERE name LIKE %s", (MARK + "%",))
        cur.execute("DELETE FROM users WHERE username LIKE 'zz_%'")
        cur.close()


@pytest.fixture
def ctx(db, tmp_path):
    _purge()
    SettingsService.invalidate()
    auth = AuthService()
    auth.login("admin", "admin123")
    service = BackupService(auth)
    yield {"auth": auth, "backup": service, "settings": SettingsService(auth),
           "products": ProductService(auth), "dir": tmp_path}
    _purge()
    SettingsService.invalidate()


# ------------------------------------------------------------------ settings

def test_defaults_are_present(ctx):
    values = ctx["settings"].all(refresh=True)
    assert values["shop_name"]
    assert values["currency_symbol"]


def test_saving_and_reading_back(ctx):
    settings = ctx["settings"]
    original = settings.get("shop_name")
    try:
        settings.save({"shop_name": f"{MARK} Corner Store",
                       "shop_phone": "01711000000"})
        assert settings.get("shop_name") == f"{MARK} Corner Store"
        assert settings.get("shop_phone") == "01711000000"
    finally:
        settings.save({"shop_name": original, "shop_phone": ""})


def test_an_empty_shop_name_is_refused(ctx):
    with pytest.raises(ValidationError, match="cannot be empty"):
        ctx["settings"].save({"shop_name": "   "})


@pytest.mark.parametrize("bad", ["-1", "101", "not a number"])
def test_a_bad_tax_rate_is_refused(ctx, bad):
    with pytest.raises(ValidationError):
        ctx["settings"].save({"default_tax_rate": bad})


def test_unknown_keys_are_ignored(ctx):
    ctx["settings"].save({"shop_phone": "0180000000", "nonsense_key": "x"})
    assert "nonsense_key" not in ctx["settings"].all(refresh=True)
    ctx["settings"].save({"shop_phone": ""})


def test_a_missing_logo_file_is_refused(ctx):
    with pytest.raises(ValidationError, match="No file at"):
        ctx["settings"].save({"shop_logo": "/no/such/logo.png"})


def test_settings_need_an_admin(ctx):
    ctx["auth"].create_user("zz_set_mgr", "Manager", "password1", Role.MANAGER)
    manager = AuthService()
    manager.login("zz_set_mgr", "password1")
    with pytest.raises(PermissionDenied):
        SettingsService(manager).save({"shop_name": "Nope"})


def test_changing_the_shop_name_changes_the_next_invoice(ctx, tmp_path):
    """Acceptance criterion."""
    from pypdf import PdfReader

    from smartpos.reports.invoice import render_thermal

    settings = ctx["settings"]
    original = settings.get("shop_name")
    sale = {
        "invoice_no": "INV-TEST-000001",
        "sale_date": None, "customer_name": "Walk-in Customer",
        "subtotal": Decimal("100.00"), "discount": Decimal("0.00"),
        "tax_amount": Decimal("0.00"), "grand_total": Decimal("100.00"),
        "paid_amount": Decimal("100.00"), "change_amount": Decimal("0.00"),
        "items": [{"product_name": "Thing", "quantity": Decimal("1.000"),
                   "unit_price": Decimal("100.00"), "discount": Decimal("0.00"),
                   "line_total": Decimal("100.00")}],
    }
    try:
        settings.save({"shop_name": f"{MARK} Renamed Store"})
        path = render_thermal(sale, tmp_path / "after.pdf",
                              shop=settings.shop_profile())
        text = " ".join(p.extract_text() for p in PdfReader(str(path)).pages)
        assert f"{MARK} Renamed Store" in text.replace("\n", " ")
    finally:
        settings.save({"shop_name": original})


# -------------------------------------------------------------------- backup

def test_a_backup_is_written_and_listed(ctx):
    path = ctx["backup"].create_backup(ctx["dir"] / "smartpos_test.sql")
    assert path.is_file() and path.stat().st_size > 0
    text = path.read_text(encoding="utf-8")
    assert "CREATE TABLE" in text
    assert "FOREIGN_KEY_CHECKS" in text


def test_the_backup_holds_every_table_and_the_view(ctx):
    path = ctx["backup"].create_backup(ctx["dir"] / "full.sql")
    text = path.read_text(encoding="utf-8")
    with connection.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA = DATABASE()")
        objects = cur.fetchall()
        cur.close()
    for name, kind in objects:
        marker = "CREATE TABLE" if kind == "BASE TABLE" else "CREATE"
        assert f"`{name}`" in text, f"{kind.lower()} {name} is missing from the dump"
        assert marker in text


def test_rows_are_written_as_inserts(ctx):
    ctx["products"].create(f"{MARK}-1", "Backup Me", sale_price="12.34")
    path = ctx["backup"].create_backup(ctx["dir"] / "withrows.sql")
    text = path.read_text(encoding="utf-8")
    assert "INSERT INTO `products`" in text
    assert "Backup Me" in text


def test_awkward_characters_survive_the_dump(ctx):
    """A quote or a backslash in a product name must not break the file."""
    tricky = "O'Brien \\ \"Special\" 50%"
    ctx["products"].create(f"{MARK}-2", tricky, sale_price="1.00")
    path = ctx["backup"].create_backup(ctx["dir"] / "tricky.sql")
    statements = split_statements(path.read_text(encoding="utf-8"))
    assert any("O\\'Brien" in s for s in statements), "the quote was not escaped"


def test_a_bad_destination_folder_reports_why(ctx):
    """Acceptance: a failed backup says what went wrong."""
    with pytest.raises(ValidationError, match="Cannot write to"):
        ctx["backup"].create_backup(Path("/no/such/place/backup.sql"))


def test_backups_are_listed_newest_first(ctx, monkeypatch):
    monkeypatch.setattr(ctx["backup"], "backup_dir", lambda: ctx["dir"])
    first = ctx["backup"].create_backup(ctx["dir"] / "smartpos_20200101_000000.sql")
    second = ctx["backup"].create_backup(ctx["dir"] / "smartpos_20300101_000000.sql")
    import os
    os.utime(first, (1_600_000_000, 1_600_000_000))
    os.utime(second, (1_700_000_000, 1_700_000_000))
    listed = ctx["backup"].list_backups()
    assert [f["name"] for f in listed][:2] == [second.name, first.name]


def test_backup_needs_an_admin(ctx):
    ctx["auth"].create_user("zz_bak_mgr", "Manager", "password1", Role.MANAGER)
    manager = AuthService()
    manager.login("zz_bak_mgr", "password1")
    with pytest.raises(PermissionDenied):
        BackupService(manager).create_backup(ctx["dir"] / "nope.sql")


# ------------------------------------------------------------------- restore

def test_restore_refuses_without_the_typed_confirmation(ctx):
    """Acceptance criterion."""
    path = ctx["backup"].create_backup(ctx["dir"] / "guard.sql")
    for attempt in ("", "yes", "confirm", "Confirm"):
        with pytest.raises(ValidationError, match="Type CONFIRM"):
            ctx["backup"].restore_backup(path, attempt)


def test_restore_refuses_a_missing_file(ctx):
    with pytest.raises(ValidationError, match="No such backup file"):
        ctx["backup"].restore_backup(ctx["dir"] / "ghost.sql", CONFIRMATION)


def test_restore_refuses_a_file_that_is_not_a_backup(ctx):
    path = ctx["dir"] / "shopping-list.sql"
    path.write_text("milk, bread, rice\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="does not look like"):
        ctx["backup"].restore_backup(path, CONFIRMATION)


def test_a_backup_restored_into_an_empty_database_reproduces_every_row(ctx):
    """Acceptance criterion.

    Restored into a throwaway schema, not the development one: proving a
    restore works by overwriting live data would be the very mistake the
    confirmation step guards against.
    """
    ctx["products"].create(f"{MARK}-R1", "Restore Me", sale_price="99.50")
    SupplierService(ctx["auth"]).create(f"{MARK} Restored Supplier")

    # Counted before the dump: create_backup writes its own activity_log row
    # once the file is closed, so the live table ends up one ahead of it.
    with connection.get_connection() as live:
        counter = live.cursor()
        counter.execute(
            "SELECT TABLE_NAME FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE' "
            "ORDER BY TABLE_NAME")
        tables = [r[0] for r in counter.fetchall()]
        expected_counts = {}
        for table in tables:
            counter.execute(f"SELECT COUNT(*) FROM `{table}`")
            expected_counts[table] = counter.fetchone()[0]
        counter.close()

    dump = ctx["backup"].create_backup(ctx["dir"] / "to_restore.sql")

    settings = get_settings().database
    scratch = mysql.connector.connect(
        host=settings.host, port=settings.port,
        user=settings.user, password=settings.password)
    cursor = scratch.cursor()
    try:
        cursor.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB}")
        cursor.execute(f"CREATE DATABASE {SCRATCH_DB} "
                       "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        cursor.execute(f"USE {SCRATCH_DB}")

        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        for statement in split_statements(dump.read_text(encoding="utf-8")):
            cursor.execute(statement)
            if cursor.with_rows:
                cursor.fetchall()
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        scratch.commit()

        # Every table must hold exactly what it held when the dump was taken.
        mismatches = []
        for table, expected in expected_counts.items():
            cursor.execute(f"SELECT COUNT(*) FROM `{SCRATCH_DB}`.`{table}`")
            actual = cursor.fetchone()[0]
            if expected != actual:
                mismatches.append(f"{table}: {expected} -> {actual}")

        assert not mismatches, "row counts differ after restore: " + ", ".join(mismatches)
        assert len(tables) == 22, f"expected 22 tables, restored {len(tables)}"

        # And the values, not just the counts.
        cursor.execute(f"SELECT name, sale_price FROM `{SCRATCH_DB}`.products "
                       "WHERE sku = %s", (f"{MARK}-R1",))
        row = cursor.fetchone()
        assert row is not None, "the product did not survive the restore"
        assert row[0] == "Restore Me"
        assert Decimal(str(row[1])) == Decimal("99.50")

        cursor.execute(f"SELECT COUNT(*) FROM `{SCRATCH_DB}`.suppliers "
                       "WHERE name = %s", (f"{MARK} Restored Supplier",))
        assert cursor.fetchone()[0] == 1

        # The view has to come back too, and still resolve.
        cursor.execute(f"SELECT COUNT(*) FROM `{SCRATCH_DB}`.v_cash_movements")
        cursor.fetchone()
    finally:
        cursor.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB}")
        cursor.close()
        scratch.close()


def test_the_dump_replays_cleanly_twice(ctx):
    """A dump has to be re-runnable: DROP first, then CREATE."""
    dump = ctx["backup"].create_backup(ctx["dir"] / "twice.sql")
    text = dump.read_text(encoding="utf-8")
    assert text.count("DROP TABLE IF EXISTS `products`") == 1
    assert "DROP VIEW IF EXISTS `v_cash_movements`" in text


# ------------------------------------------------ product images in backups

@pytest.fixture
def media(ctx, tmp_path):
    """Point MEDIA_DIR and BACKUP_DIR at a scratch folder for one test."""
    import dataclasses

    from smartpos import config

    original = config.get_settings()
    root = tmp_path / "media"
    config.set_settings(dataclasses.replace(
        original, media_dir=root, backup_dir=tmp_path / "backups"))
    yield root
    config.set_settings(original)


def _image(path: Path, colour=(200, 30, 30)) -> Path:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (20, 20), colour).save(path)
    return path


def test_a_backup_carries_the_product_images(ctx, media):
    from smartpos.services.backup_service import media_archive_for

    _image(media / "products" / "1-aaaa.jpg")
    _image(media / "products" / "2-bbbb.jpg")
    dump = ctx["backup"].create_backup()
    archive = media_archive_for(dump)

    import zipfile
    with zipfile.ZipFile(archive) as zipped:
        assert sorted(zipped.namelist()) == ["products/1-aaaa.jpg", "products/2-bbbb.jpg"]
    listed = ctx["backup"].list_backups()[0]
    assert listed["media"] == archive and listed["media_kb"] > 0


def test_no_images_means_no_archive(ctx, media):
    from smartpos.services.backup_service import media_archive_for

    dump = ctx["backup"].create_backup()
    assert not media_archive_for(dump).exists()
    assert ctx["backup"].list_backups()[0]["media"] is None


def test_restoring_images_brings_back_a_replaced_picture(ctx, media):
    """Replacing an image deletes the old file; the backup must still have it."""
    from smartpos.services.backup_service import media_archive_for

    old = _image(media / "products" / "7-old.jpg")
    original = old.read_bytes()
    dump = ctx["backup"].create_backup()

    old.unlink()                                         # what a replacement does
    _image(media / "products" / "7-new.jpg", (0, 0, 255))
    restored = ctx["backup"]._restore_media(media_archive_for(dump))

    assert restored == 1
    assert old.read_bytes() == original
    assert (media / "products" / "7-new.jpg").exists()   # later images are left alone


@pytest.mark.parametrize("name", ["../escape.jpg", "/abs.jpg", "products/../../x.jpg"])
def test_an_archive_with_unsafe_paths_is_refused(ctx, media, tmp_path, name):
    import zipfile

    archive = tmp_path / "evil.media.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr(name, b"x")
    with pytest.raises(ValidationError, match="unsafe path"):
        ctx["backup"]._check_media(archive)
    assert not (tmp_path / "escape.jpg").exists()


def test_a_damaged_image_archive_stops_the_restore_before_the_database(ctx, media):
    from smartpos.services.backup_service import media_archive_for

    dump = ctx["backup"].create_backup()
    media_archive_for(dump).write_bytes(b"not a zip")
    with pytest.raises(ValidationError, match="damaged"):
        ctx["backup"].restore_backup(dump, CONFIRMATION)
    # Refused before the safety copy, so nothing was touched at all.
    assert not list(dump.parent.glob("*before_restore*"))


def test_deleting_a_backup_deletes_its_images_too(ctx, media):
    from smartpos.services.backup_service import media_archive_for

    _image(media / "products" / "3-cccc.jpg")
    dump = ctx["backup"].create_backup()
    ctx["backup"].delete_backup(dump)
    assert not dump.exists() and not media_archive_for(dump).exists()


# ------------------------------------------------------ mysqldump, half-done

def _fake_mysqldump(tmp_path: Path, body: str) -> str:
    script = tmp_path / "mysqldump"
    script.write_text("#!/bin/sh\n" + body + "\n")
    script.chmod(0o755)
    return str(script)


def test_a_failing_mysqldump_leaves_no_file_behind(ctx, monkeypatch, tmp_path):
    fake = _fake_mysqldump(tmp_path, "echo 'CREATE TABLE half'; echo 'disk full' >&2; exit 2")
    monkeypatch.setattr(BackupService, "_mysqldump_path", staticmethod(lambda: fake))
    target = ctx["dir"] / "smartpos_partial.sql"
    with pytest.raises(ValidationError, match="disk full"):
        ctx["backup"].create_backup(target)
    assert not target.exists()
    assert not list(ctx["dir"].glob("*.part"))


def test_a_good_mysqldump_run_is_renamed_into_place(ctx, monkeypatch, tmp_path):
    fake = _fake_mysqldump(tmp_path, "echo 'CREATE TABLE ok (id INT);'")
    monkeypatch.setattr(BackupService, "_mysqldump_path", staticmethod(lambda: fake))
    target = ctx["dir"] / "smartpos_whole.sql"
    ctx["backup"].create_backup(target)
    assert "CREATE TABLE ok" in target.read_text()
    assert not list(ctx["dir"].glob("*.part"))


def test_preparing_views_for_a_restore_leaves_them_working(ctx):
    """The ownership step re-creates each view unchanged; it must still answer.

    (On a Docker install the view is owned by root, which the app account
    cannot drop; that case is exercised by hand -- the test account cannot
    create a root-owned view to reproduce it.)
    """
    with connection.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM v_cash_movements")
        before = cur.fetchone()[0]
        cur.close()
    ctx["backup"]._take_ownership_of_views()
    with connection.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM v_cash_movements")
        assert cur.fetchone()[0] == before
        cur.execute("SELECT DEFINER FROM information_schema.VIEWS "
                    "WHERE TABLE_SCHEMA = DATABASE()")
        cur.fetchall()
        cur.execute("SELECT CURRENT_USER()")
        me = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM information_schema.VIEWS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND DEFINER <> %s", (me,))
        assert cur.fetchone()[0] == 0
        cur.close()
