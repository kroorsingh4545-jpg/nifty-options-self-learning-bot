"""Safe one-click backup of the bot's data (run by scripts\\backup-data.bat).

Tooling only: it reads the project's files and writes one zip file,
``%USERPROFILE%\\Documents\\nifty-backup\\YYYY-MM-DD_HHMM.zip``. It never changes the
bot's databases, settings or logs, makes no network call and never reads ``.env``.

What it does, in order:

1. Checks the free disk space first: it needs at least 2x the expected backup size
   (the raw copies are made first, then compressed). Too little: it stops and copies nothing.
2. Finds every SQLite database under ``data\\`` (by the SQLite file header, so
   ``trading.db``, ``research.db`` and any other one) and copies each with
   SQLite's online backup API into a temporary folder: a consistent copy even while
   the bot has the database open. The copy is a single stand-alone file.
3. Copies the research reports in ``logs\\research\\``.
4. Runs ``PRAGMA integrity_check`` on every database copy and prints OK / FAILED.
5. Compresses everything into one zip, re-reads the zip to verify it, and removes
   the temporary folder.
6. Only if everything is OK: keeps the newest 3 backups and deletes older ones.
   It deletes only zips it made itself: a file directly in the ``nifty-backup``
   folder, named ``YYYY-MM-DD_HHMM.zip`` and holding its ``BACKUP-INFO.txt``.

A file whose name looks like a secret (``.env``, tokens, keys, passwords) is never
opened and never copied. Standard library only, so any Python 3.11+ runs it.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
import zipfile
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

KEEP_BACKUPS = 3
BACKUP_ROOT_NAME = "nifty-backup"
MARKER_NAME = "BACKUP-INFO.txt"
STAMP_FORMAT = "%Y-%m-%d_%H%M"
ZIP_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}\.zip$")
INCOMPLETE_SUFFIX = ".incomplete"
FAILED_ZIP_SUFFIX = "_FAILED.zip"
SQLITE_HEADER = b"SQLite format 3\x00"
SIDE_FILE_SUFFIXES = ("-wal", "-shm", "-journal")
SPACE_FACTOR = 2  # raw copies first, then the zip: need 2x the expected size free

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NO_SPACE = 2

_SECRET_WORDS = ("token", "secret", "credential", "password", "passwd", "apikey", "api_key", "api-key")
_SECRET_SUFFIXES = (".env", ".pem", ".key", ".pfx", ".p12")


def is_secret_name(name: str) -> bool:
    """True for a file name that may hold a secret: such a file is never opened or copied."""
    low = name.lower()
    if low == ".env" or low.startswith(".env."):
        return True
    if low.endswith(_SECRET_SUFFIXES):
        return True
    return any(word in low for word in _SECRET_WORDS)


def is_sqlite_file(path: Path) -> bool:
    """True if the file starts with the SQLite database header."""
    try:
        with path.open("rb") as fh:
            return fh.read(len(SQLITE_HEADER)) == SQLITE_HEADER
    except OSError:
        return False


def human_size(n_bytes: int) -> str:
    size = float(n_bytes)
    for unit in ("bytes", "KB", "MB"):
        if size < 1024:
            return f"{int(size)} bytes" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _walk_files(folder: Path) -> list[Path]:
    """Every regular file under ``folder`` (links are not followed), in a stable order."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__" and not (here / d).is_symlink())
        for name in sorted(filenames):
            path = here / name
            if not path.is_symlink() and path.is_file():
                found.append(path)
    return found


@dataclass
class Scan:
    databases: list[Path] = field(default_factory=list)
    reports: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)


def scan_project(project: Path) -> Scan:
    """Find what to back up. Secret-looking files are skipped by name, before any read."""
    scan = Scan()
    data_dir = project / "data"
    if data_dir.is_dir():
        for path in _walk_files(data_dir):
            name = path.name
            if is_secret_name(name):
                scan.skipped.append((path, "looks like a secret, never copied"))
                continue
            if name.lower().endswith(SIDE_FILE_SUFFIXES):
                continue  # SQLite side file: its content is read through the database itself
            if not is_sqlite_file(path):
                if path.stat().st_size == 0 and path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                    scan.skipped.append((path, "empty file, nothing to back up"))
                continue
            scan.databases.append(path)
    reports_dir = project / "logs" / "research"
    if reports_dir.is_dir():
        for path in _walk_files(reports_dir):
            if is_secret_name(path.name):
                scan.skipped.append((path, "looks like a secret, never copied"))
                continue
            scan.reports.append(path)
    return scan


def expected_backup_size(scan: Scan) -> int:
    """Raw size of what will be copied: databases (with their write-ahead logs) and reports."""
    total = 0
    for db in scan.databases:
        total += db.stat().st_size
        wal = db.with_name(db.name + "-wal")
        if wal.is_file():  # changes still in a write-ahead log end up in the copy too
            total += wal.stat().st_size
    total += sum(p.stat().st_size for p in scan.reports)
    return total


def backup_database(source: Path, target: Path) -> None:
    """Copy one database with SQLite's online backup API (safe while it is open elsewhere).

    The source is opened read-only, and copied in one step: one consistent snapshot,
    which a writer elsewhere cannot force to restart. The copy is switched to rollback
    journal mode so it is a single stand-alone file.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    source_uri = source.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE").fetchall()
        dst.commit()


def check_integrity(path: Path) -> tuple[bool, str]:
    """Run ``PRAGMA integrity_check`` on a copy: (True, "ok") or (False, what is wrong)."""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            rows = [str(row[0]) for row in conn.execute("PRAGMA integrity_check").fetchall()]
    except sqlite3.Error as exc:
        return False, f"could not be checked: {exc}"
    if rows == ["ok"]:
        return True, "ok"
    return False, "; ".join(rows[:5]) + (" ..." if len(rows) > 5 else "")


def zip_folder(folder: Path, target: Path) -> None:
    """Compress every file of ``folder`` into ``target``, then re-read the zip to verify it."""
    files = _walk_files(folder)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in files:
            zf.write(path, path.relative_to(folder).as_posix())
    with zipfile.ZipFile(target) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise OSError(f"the zip is damaged at {bad}")
        expected = {p.relative_to(folder).as_posix() for p in files}
        if set(zf.namelist()) != expected:
            raise OSError("the zip does not hold every file")


def _is_own_backup(path: Path, root: Path) -> bool:
    if path.parent != root or ZIP_NAME_RE.match(path.name) is None:
        return False
    if path.is_symlink() or not path.is_file() or not zipfile.is_zipfile(path):
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            return MARKER_NAME in zf.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def prune_old_backups(root: Path, keep: int = KEEP_BACKUPS) -> list[Path]:
    """Delete all but the newest ``keep`` backups made by this tool; return what was deleted.

    Only zips directly in the ``nifty-backup`` folder, named ``YYYY-MM-DD_HHMM.zip`` and
    holding ``BACKUP-INFO.txt`` are candidates; anything else there is left alone.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    root = root.resolve()
    if root.name != BACKUP_ROOT_NAME or not root.is_dir():
        return []
    own = sorted((p for p in root.iterdir() if _is_own_backup(p, root)), key=lambda p: p.name, reverse=True)
    deleted: list[Path] = []
    for old in own[keep:]:
        if old.resolve().parent != root:  # belt and braces: never outside the backup folder
            continue
        old.unlink()
        deleted.append(old)
    return deleted


def default_backup_root() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home()) / "Documents" / BACKUP_ROOT_NAME


@dataclass
class DbResult:
    source: Path
    copy: Path
    source_size: int
    copy_size: int = 0
    ok: bool = False
    detail: str = ""


def _write_marker(folder: Path, project: Path, stamp: str, results: list[DbResult], n_reports: int) -> None:
    lines = [
        "NIFTY bot data backup (made by scripts\\backup-data.bat)",
        f"Made:    {stamp}",
        f"Project: {project}",
        "",
        "Databases (SQLite online backup, then PRAGMA integrity_check):",
    ]
    for r in results:
        rel = r.copy.relative_to(folder)
        lines.append(f"  {'OK    ' if r.ok else 'FAILED'}  {rel}  {human_size(r.copy_size)}  {r.detail}")
    lines += ["", f"Research reports copied: {n_reports}", "No .env, token or secret file is ever copied.", ""]
    (folder / MARKER_NAME).write_text("\n".join(lines), encoding="utf-8")


def _remove_own_temp(path: Path, root: Path) -> None:
    """Remove this run's temporary folder or partial zip (only ever inside ``root``)."""
    if path.parent != root or not path.name.endswith(INCOMPLETE_SUFFIX):
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    elif path.is_file():
        path.unlink(missing_ok=True)


def run_backup(project: Path, backup_root: Path, now: datetime | None = None, keep: int = KEEP_BACKUPS) -> int:
    """Make one backup and print what happened in simple words. Returns an exit code."""
    project = project.resolve()
    backup_root = backup_root.resolve()
    stamp = (now or datetime.now()).strftime(STAMP_FORMAT)
    print(f"Project folder: {project}")
    print(f"Backups go to:  {backup_root}")
    print()

    if not (project / "data").is_dir():
        print(f"FAILED: there is no data folder in {project}. Nothing was copied.")
        return EXIT_FAILED
    scan = scan_project(project)
    for path, why in scan.skipped:
        print(f"Skipped {path.relative_to(project)}: {why}.")
    if not scan.databases:
        print("FAILED: no database files were found in the data folder. Nothing was copied.")
        return EXIT_FAILED

    final_zip = backup_root / f"{stamp}.zip"
    failed_zip = backup_root / f"{stamp}{FAILED_ZIP_SUFFIX}"
    staging = backup_root / f"{stamp}{INCOMPLETE_SUFFIX}"
    partial_zip = backup_root / f"{stamp}.zip{INCOMPLETE_SUFFIX}"
    if any(p.exists() for p in (final_zip, failed_zip, staging, partial_zip)):
        print(f"STOPPED: a backup named {stamp} already exists. Wait one minute and run it again.")
        return EXIT_FAILED

    expected = expected_backup_size(scan)
    needed = SPACE_FACTOR * expected
    backup_root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(backup_root).free
    print(f"Expected backup size (before compression): {human_size(expected)}")
    print(f"Free disk space: {human_size(free)}   Needed (2x): {human_size(needed)}")
    if free < needed:
        print()
        print("STOPPED: not enough free disk space for a backup.")
        print(f"  Free some space, or delete an old backup in {backup_root}")
        print("Nothing was copied and no old backup was deleted.")
        return EXIT_NO_SPACE
    print()

    staging.mkdir()
    results: list[DbResult] = []
    report_errors: list[str] = []
    try:
        for db in scan.databases:
            rel = db.relative_to(project)
            result = DbResult(source=db, copy=staging / rel, source_size=db.stat().st_size)
            print(f"Copying {rel} ({human_size(result.source_size)}) ...", flush=True)
            try:
                backup_database(db, result.copy)
            except (sqlite3.Error, OSError) as exc:
                result.detail = f"copy failed: {exc}"
            else:
                result.copy_size = result.copy.stat().st_size
                print("  checking the copy (integrity_check) ...", flush=True)
                result.ok, result.detail = check_integrity(result.copy)
            results.append(result)

        for report in scan.reports:
            target = staging / report.relative_to(project)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(report, target)
            except OSError as exc:
                report_errors.append(f"{report.relative_to(project)}: {exc}")

        all_ok = all(r.ok for r in results) and not report_errors
        _write_marker(staging, project, stamp, results, len(scan.reports) - len(report_errors))
        print("Compressing into one zip and checking the zip ...", flush=True)
        zip_folder(staging, partial_zip)
        done = final_zip if all_ok else failed_zip
        partial_zip.rename(done)
    except OSError as exc:
        _remove_own_temp(partial_zip, backup_root)
        print()
        print(f"RESULT: FAILED. The backup could not be written: {exc}")
        print("Nothing was kept from this run and no old backup was deleted.")
        return EXIT_FAILED
    finally:
        _remove_own_temp(staging, backup_root)

    print()
    print("Databases:")
    for r in results:
        rel = r.source.relative_to(project)
        size = f"original {human_size(r.source_size)}, copy {human_size(r.copy_size)}"
        print(f"  {'OK    ' if r.ok else 'FAILED'}  {rel}  ({size})" + ("" if r.ok else f"  {r.detail}"))
    print(f"Research reports copied: {len(scan.reports) - len(report_errors)}")
    for err in report_errors:
        print(f"  FAILED to copy {err}")
    zip_size = done.stat().st_size
    raw = sum(r.copy_size for r in results) or 1
    print(f"Zip size: {human_size(zip_size)} ({100 * zip_size / raw:.0f} % of the database copies)")
    print()
    print(f"Backup file: {done}")

    leftovers = sorted(
        p.name
        for p in backup_root.iterdir()
        if p != done and (p.name.endswith(INCOMPLETE_SUFFIX) or p.name.endswith(FAILED_ZIP_SUFFIX))
    )

    if not all_ok:
        print()
        print("RESULT: FAILED. This backup is NOT good; it was kept as the file above (name ends in _FAILED).")
        print("No old backup was deleted.")
        return EXIT_FAILED

    deleted = prune_old_backups(backup_root, keep=keep)
    print()
    if deleted:
        print(f"Old backups deleted (only the newest {keep} are kept):")
        for d in deleted:
            print(f"  {d}")
    else:
        print(f"No old backup deleted (keeping the newest {keep}).")
    if leftovers:
        print("Not deleted automatically (failed or unfinished backups, delete by hand if not needed):")
        for name in leftovers:
            print(f"  {backup_root / name}")
    print()
    print("RESULT: OK. Every database copy passed the integrity check.")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Safe backup of the bot's databases and research reports.")
    parser.add_argument(
        "--project",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="project folder (default: the folder above this script)",
    )
    parser.add_argument(
        "--backup-root",
        type=Path,
        default=None,
        help=f"where backups go (default: %%USERPROFILE%%\\Documents\\{BACKUP_ROOT_NAME})",
    )
    args = parser.parse_args(argv)
    root: Path = args.backup_root if args.backup_root is not None else default_backup_root()
    if root.name != BACKUP_ROOT_NAME:
        root = root / BACKUP_ROOT_NAME  # old backups are only ever deleted inside a nifty-backup folder
    return run_backup(args.project, root)


if __name__ == "__main__":
    sys.exit(main())
