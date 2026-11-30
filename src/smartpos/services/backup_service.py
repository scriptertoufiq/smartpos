"""Database backup and restore.

The dump is written by this process reading the database through its own
connection, not by shelling out to `mysqldump`. That tool is simply not present
on many machines -- it is absent from the development machine this was built on,
and a shop running MySQL from an installer or a container often has the server
without the client utilities. A backup that only works where someone happened to
install a command-line tool is not a backup.

If `mysqldump` *is* available it is used instead, because it is faster and its
output is the canonical format. The Python path produces a file the same
`mysql` client could replay.

Product images live on disk, not in the database (the rows hold paths relative
to MEDIA_DIR). So every backup is a pair: `smartpos_<stamp>.sql` and, when there
are any images, `smartpos_<stamp>.media.zip` beside it. A restore puts both
back; without the archive, restoring on another machine -- or restoring an
older backup after an image was replaced -- leaves products pointing at files
that are not there.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from smartpos.config import get_settings
from smartpos.core.exceptions import DatabaseError, ValidationError
from smartpos.core.logging import get_logger
from smartpos.db.connection import get_connection, transaction
from smartpos.db.migrations import split_statements
from smartpos.db.user_repository import ActivityLogRepository
from smartpos.services.auth_service import AuthService
from smartpos.services.settings_service import SettingsService

log = get_logger(__name__)

MANAGE = "backup.manage"
CONFIRMATION = "CONFIRM"
FILE_PREFIX = "smartpos_"
ROWS_PER_INSERT = 200
MEDIA_SUFFIX = ".media.zip"


def media_archive_for(dump_file: Path) -> Path:
    """The image archive that belongs to a dump: x.sql -> x.media.zip."""
    return dump_file.with_name(dump_file.stem + MEDIA_SUFFIX)


def _safe_members(archive: zipfile.ZipFile, root: Path) -> list[zipfile.ZipInfo]:
    """Every file in the archive, refusing any that would land outside `root`.

    A crafted archive can carry names like ../../somewhere; extracting one
    blindly writes wherever it says.
    """
    root = root.resolve()
    members = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = info.filename
        target = (root / name).resolve()
        if name.startswith(("/", "\\")) or ".." in Path(name).parts or root not in target.parents:
            raise ValidationError(
                f"The image archive contains an unsafe path ({name!r}); "
                "it was not made by SmartPOS. Nothing was restored.")
        members.append(info)
    return members

# `SHOW CREATE VIEW` names the account that created the view, usually root from
# the container's init scripts. Replaying `DEFINER=root@localhost` as the
# application user needs SUPER / SET_USER_ID, so a restore would fail on the
# view. Without the clause the view is owned by whoever restores it.
_DEFINER = re.compile(r"\s+DEFINER\s*=\s*(`[^`]*`|'[^']*'|\S+)@(`[^`]*`|'[^']*'|\S+)",
                      re.IGNORECASE)


def _strip_definer(sql: str) -> str:
    return _DEFINER.sub("", sql)


def _literal(value) -> str:
    """One value as SQL text. Everything the schema can hold is covered."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return "0x" + value.hex() if value else "''"
    if isinstance(value, datetime):
        return "'" + value.strftime("%Y-%m-%d %H:%M:%S") + "'"
    text = str(value)
    # Order matters: the backslash has to be escaped before anything that
    # introduces one.
    for find, replace in (("\\", "\\\\"), ("'", "\\'"), ("\n", "\\n"),
                          ("\r", "\\r"), ("\x00", "\\0"), ("\x1a", "\\Z")):
        text = text.replace(find, replace)
    return f"'{text}'"


class BackupService:
    def __init__(self, auth: AuthService | None = None) -> None:
        self._audit = ActivityLogRepository()
        self._auth = auth

    # ------------------------------------------------------------------ reads

    def backup_dir(self) -> Path:
        return get_settings().backup_dir

    def list_backups(self) -> list[dict]:
        """Newest first, with the size and age a person can judge."""
        directory = self.backup_dir()
        if not directory.is_dir():
            return []
        files = []
        for path in directory.glob(f"{FILE_PREFIX}*.sql"):
            stat = path.stat()
            media = media_archive_for(path)
            files.append({
                "path": path,
                "name": path.name,
                "size_kb": round(stat.st_size / 1024, 1),
                "taken_at": datetime.fromtimestamp(stat.st_mtime),
                "media": media if media.is_file() else None,
                "media_kb": (round(media.stat().st_size / 1024, 1)
                             if media.is_file() else 0.0),
            })
        return sorted(files, key=lambda f: f["taken_at"], reverse=True)

    def mysqldump_available(self) -> bool:
        return self._mysqldump_path() is not None

    # ----------------------------------------------------------------- backup

    def create_backup(self, destination: Path | None = None) -> Path:
        """Write a dump and return the file. Timestamped, never overwritten."""
        actor = self._require()
        settings = get_settings()

        target = destination or (
            self.backup_dir()
            / f"{FILE_PREFIX}{datetime.now():%Y%m%d_%H%M%S}.sql")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValidationError(
                f"Cannot write to {target.parent}: {exc.strerror or exc}. "
                "Choose another folder in Settings.") from exc

        dump = self._mysqldump_path()
        try:
            if dump is not None:
                self._dump_with_mysqldump(dump, target, settings)
            else:
                self._dump_with_python(target, settings)
        except ValidationError:
            raise
        except OSError as exc:
            raise ValidationError(
                f"The backup could not be written: {exc.strerror or exc}") from exc

        if not target.is_file() or target.stat().st_size == 0:
            raise ValidationError(
                "The backup file came out empty; nothing was saved.")

        try:
            images = self._archive_media(media_archive_for(target))
        except OSError as exc:
            raise ValidationError(
                f"The database was saved to {target.name}, but the product "
                f"images could not be: {exc.strerror or exc}. Free some space "
                "or choose another folder, then back up again.") from exc

        with transaction() as conn:
            self._audit.record(actor.id, "backup.create", "settings", None,
                               {"file": target.name,
                                "bytes": target.stat().st_size,
                                "images": images}, conn)
        log.info("Backup written: %s (%d bytes, %d image(s))",
                 target, target.stat().st_size, images)
        return target

    # ------------------------------------------------------------ images

    @staticmethod
    def _media_files() -> list[Path]:
        root = get_settings().media_dir
        if not root.is_dir():
            return []
        return sorted(p for p in root.rglob("*") if p.is_file())

    def _archive_media(self, archive: Path) -> int:
        """Zip the media folder beside the dump. Returns how many files went in.

        Nothing is written when there are no images. Written under a .part
        name and renamed when complete, like the dump itself.
        """
        files = self._media_files()
        if not files:
            archive.unlink(missing_ok=True)     # never pair a dump with a stale archive
            return 0
        root = get_settings().media_dir
        partial = archive.with_name(archive.name + ".part")
        try:
            # Images are already compressed; storing them is as small and faster.
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as out:
                for path in files:
                    out.write(path, path.relative_to(root).as_posix())
            partial.replace(archive)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        return len(files)

    def _check_media(self, archive: Path) -> None:
        """Prove an image archive is readable and safe before touching anything."""
        try:
            with zipfile.ZipFile(archive) as zipped:
                _safe_members(zipped, get_settings().media_dir)
                bad = zipped.testzip()
        except zipfile.BadZipFile as exc:
            raise ValidationError(
                f"{archive.name} is damaged and cannot be read. Nothing was "
                "restored.") from exc
        if bad is not None:
            raise ValidationError(
                f"{archive.name} is damaged ({bad} fails its checksum). Nothing "
                "was restored.")

    def _restore_media(self, archive: Path) -> int:
        """Put the archived images back into the media folder.

        Files are written over any of the same name; images added since the
        backup are left alone, since nothing in the restored database points
        at them and deleting files is not a restore's job.
        """
        root = get_settings().media_dir
        root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zipped:
            members = _safe_members(zipped, root)
            for info in members:
                target = root / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(info) as source, target.open("wb") as sink:
                    shutil.copyfileobj(source, sink)
        return len(members)

    def _dump_with_python(self, target: Path, settings) -> None:
        """Read the schema and every row through the application's own connection.

        Every table is read inside one REPEATABLE READ snapshot, so a sale made
        while the backup runs is either wholly in it or wholly absent -- never
        a sale header without its lines. Rows are streamed to the file a chunk
        at a time rather than held in memory.
        """
        header = [
            "-- SmartPOS backup",
            f"-- taken {datetime.now():%Y-%m-%d %H:%M:%S} from {settings.database.name}",
            "-- restore with: python scripts/backup.py --restore <this file>",
            "",
            "SET NAMES utf8mb4;",
            "SET FOREIGN_KEY_CHECKS = 0;",
            "SET SQL_MODE = 'NO_AUTO_VALUE_ON_ZERO';",
            "",
        ]

        partial = target.with_name(target.name + ".part")
        with get_connection() as conn, partial.open("w", encoding="utf-8") as out:
            out.write("\n".join(header) + "\n")
            if conn.in_transaction:
                conn.rollback()
            conn.start_transaction(consistent_snapshot=True,
                                   isolation_level="REPEATABLE READ",
                                   readonly=True)
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA = DATABASE() ORDER BY TABLE_NAME")
                objects = cursor.fetchall()
                tables = [name for name, kind in objects if kind == "BASE TABLE"]
                views = [name for name, kind in objects if kind == "VIEW"]

                for table in tables:
                    cursor.execute(f"SHOW CREATE TABLE `{table}`")
                    create = cursor.fetchone()[1]
                    out.write(f"DROP TABLE IF EXISTS `{table}`;\n{create};\n\n")

                    cursor.execute(f"SELECT * FROM `{table}`")
                    columns = ", ".join(f"`{c[0]}`" for c in cursor.description)
                    wrote_any = False
                    while True:
                        chunk = cursor.fetchmany(ROWS_PER_INSERT)
                        if not chunk:
                            break
                        values = ",\n".join(
                            "(" + ", ".join(_literal(v) for v in row) + ")"
                            for row in chunk)
                        out.write(f"INSERT INTO `{table}` ({columns}) VALUES\n{values};\n")
                        wrote_any = True
                    if wrote_any:
                        out.write("\n")

                # Views last: they reference the tables above.
                for view in views:
                    cursor.execute(f"SHOW CREATE VIEW `{view}`")
                    create = _strip_definer(cursor.fetchone()[1])
                    out.write(f"DROP VIEW IF EXISTS `{view}`;\n{create};\n\n")
            finally:
                cursor.close()
                conn.rollback()                 # read-only; just end the snapshot

            out.write("SET FOREIGN_KEY_CHECKS = 1;\n")
        # Only a finished dump takes the real name, so a crash halfway never
        # leaves a truncated file that looks like a good backup.
        partial.replace(target)

    def _dump_with_mysqldump(self, dump: str, target: Path, settings) -> None:
        database = settings.database
        command = [
            dump, f"--host={database.host}", f"--port={database.port}",
            f"--user={database.user}", "--single-transaction", "--routines",
            "--default-character-set=utf8mb4", "--add-drop-table",
            # MySQL 8.0.21+ needs the PROCESS privilege to dump tablespaces,
            # which the application user does not have and SmartPOS never uses.
            "--no-tablespaces", database.name,
        ]
        env_password = {"MYSQL_PWD": database.password} if database.password else {}
        # Streamed to a .part file and renamed only when mysqldump succeeds, so
        # a full disk or a crash never leaves a truncated file that looks like
        # a good backup -- the same guarantee the Python path gives.
        partial = target.with_name(target.name + ".part")
        try:
            with partial.open("wb") as out:
                result = subprocess.run(
                    command, stdout=out, stderr=subprocess.PIPE, timeout=600,
                    env={**os.environ, **env_password})
        except subprocess.TimeoutExpired as exc:
            partial.unlink(missing_ok=True)
            raise ValidationError(
                "mysqldump did not finish within ten minutes.") from exc
        except BaseException:
            partial.unlink(missing_ok=True)
            raise

        if result.returncode != 0:
            partial.unlink(missing_ok=True)
            message = result.stderr.decode(errors="replace").strip()
            raise ValidationError(f"mysqldump failed: {message or 'no detail given'}")
        partial.replace(target)

    # ---------------------------------------------------------------- restore

    def restore_backup(self, dump_file: Path, confirmation: str = "") -> dict:
        """Replace the current database with a dump. Destructive.

        Refuses unless `confirmation` is the word CONFIRM, and takes a safety
        copy of the current database first, so a restore of the wrong file is
        itself recoverable.
        """
        actor = self._require()

        if confirmation != CONFIRMATION:
            raise ValidationError(
                f"A restore replaces every row in the database. Type "
                f"{CONFIRMATION} to go ahead.")
        if not dump_file.is_file():
            raise ValidationError(f"No such backup file: {dump_file}")
        try:
            text = dump_file.read_bytes().decode("utf-8")
        except UnicodeDecodeError as exc:
            # Replacing bad bytes would restore silently corrupted names.
            raise ValidationError(
                f"{dump_file.name} is not valid UTF-8 text (byte {exc.start}); "
                "it is not a SmartPOS backup, or it has been damaged.") from exc
        if "CREATE TABLE" not in text.upper():
            raise ValidationError(
                f"{dump_file.name} does not look like a SmartPOS backup — it "
                "contains no tables.")
        media = media_archive_for(dump_file)
        if media.is_file():
            self._check_media(media)

        # Before anything destructive: the restore drops and recreates every
        # view, which fails on a view owned by another account (see below).
        self._take_ownership_of_views()

        safety = (self.backup_dir()
                  / f"{FILE_PREFIX}before_restore_{datetime.now():%Y%m%d_%H%M%S}.sql")
        try:
            safety.parent.mkdir(parents=True, exist_ok=True)
            self._dump_with_python(safety, get_settings())
            self._archive_media(media_archive_for(safety))
        except OSError as exc:
            raise ValidationError(
                f"The safety copy could not be written to {safety.parent}: "
                f"{exc.strerror or exc}. Nothing was restored.") from exc
        log.info("Safety copy taken before restore: %s", safety)

        # Older backups, and mysqldump output, may still carry a DEFINER.
        statements = split_statements(_strip_definer(text))
        applied = 0
        with transaction() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
                for number, statement in enumerate(statements, start=1):
                    try:
                        cursor.execute(statement)
                        if cursor.with_rows:
                            cursor.fetchall()
                        applied += 1
                    except Exception as exc:                      # noqa: BLE001
                        first = statement.strip().splitlines()[0][:110]
                        raise DatabaseError(
                            f"The restore stopped at statement {number}: {exc}\n"
                            f"  {first}\n"
                            # DROP and CREATE commit on their own in MySQL, so
                            # the statements before this one cannot be undone.
                            f"The database is now only partly restored. Restore "
                            f"the copy taken beforehand to put it back: {safety}"
                        ) from exc
                cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
            finally:
                cursor.close()

        SettingsService.invalidate()

        images: int | None = None
        if media.is_file():
            try:
                images = self._restore_media(media)
            except OSError as exc:
                raise ValidationError(
                    f"The database was restored, but the product images could "
                    f"not be written to {get_settings().media_dir}: "
                    f"{exc.strerror or exc}.") from exc
        else:
            log.warning("%s has no image archive beside it; product images "
                        "were not restored", dump_file.name)
        log.info("Restored %s (%d statements, %s image(s))", dump_file.name,
                 applied, images if images is not None else "no")
        return {"file": dump_file, "statements": applied, "safety_copy": safety,
                "images": images}

    def _take_ownership_of_views(self) -> None:
        """Re-create each view, unchanged, as the application's own account.

        Docker's init scripts run as root, so a fresh install's views are owned
        by root@localhost. MySQL 8 then refuses the application account a DROP
        VIEW on them (it lacks SYSTEM_USER), and a restore used to stop there
        -- after every table had already been replaced. CREATE OR REPLACE is
        allowed, and makes the account running it the owner, after which the
        restore's own DROP and CREATE go through. The definitions are not
        changed, so the views return exactly what they did.
        """
        try:
            with transaction() as conn:
                cursor = conn.cursor()
                try:
                    cursor.execute(
                        "SELECT TABLE_NAME FROM information_schema.VIEWS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND DEFINER <> CURRENT_USER()")
                    views = [row[0] for row in cursor.fetchall()]
                    for view in views:
                        cursor.execute(f"SHOW CREATE VIEW `{view}`")
                        create = _strip_definer(cursor.fetchone()[1])
                        cursor.execute(re.sub(r"^\s*CREATE\b", "CREATE OR REPLACE",
                                              create, count=1, flags=re.IGNORECASE))
                        log.info("Took ownership of view %s before restoring", view)
                finally:
                    cursor.close()
        except Exception as exc:
            raise ValidationError(
                f"The database's views could not be prepared for the restore "
                f"({exc}). Nothing was restored. Ask whoever manages MySQL to "
                "run the restore with an account that may replace views.") from exc

    def delete_backup(self, path: Path) -> None:
        self._require()
        if path.parent != self.backup_dir():
            raise ValidationError("Only files in the backup folder can be removed.")
        try:
            path.unlink()
            media_archive_for(path).unlink(missing_ok=True)
        except OSError as exc:
            raise ValidationError(f"Could not delete {path.name}: {exc}") from exc

    # -------------------------------------------------------------- internals

    @staticmethod
    def _mysqldump_path() -> str | None:
        configured = get_settings().mysqldump_path
        if configured and configured != "mysqldump":
            return configured if Path(configured).is_file() else None
        return shutil.which("mysqldump")

    def _require(self):
        if self._auth is None:
            raise ValidationError(
                "This action needs a signed-in user; the service was created "
                "without one.")
        return self._auth.require(MANAGE)
