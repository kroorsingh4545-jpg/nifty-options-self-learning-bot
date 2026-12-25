"""scripts/backup_data.py: online SQLite copy, integrity check, one zip per backup,
keep-3 rule, 2x free-space check, secrets never copied."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "scripts" / "backup_data.py"
BAT = ROOT / "scripts" / "backup-data.bat"
NOW = datetime(2026, 12, 25, 18, 30)
STAMP = "2026-12-25_1830"
SECRET_TEXT = "UPSTOX_ACCESS_TOKEN=do-not-copy-me"


def _load_helper() -> ModuleType:
    spec = importlib.util.spec_from_file_location("backup_data", HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["backup_data"] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


bd = _load_helper()


def _make_db(path: Path, rows: int = 50, wal: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        if wal:
            conn.execute("PRAGMA journal_mode=WAL").fetchall()
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        conn.execute("CREATE INDEX t_v ON t (v)")
        conn.executemany("INSERT INTO t (v) VALUES (?)", [(f"row-{i:05d}" * 4,) for i in range(rows)])
        conn.commit()


def _count(path: Path) -> int:
    with closing(sqlite3.connect(path)) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    proj = tmp_path / "project"
    data = proj / "data"
    _make_db(data / "trading.db", rows=2000)
    _make_db(data / "research.db", rows=120)
    _make_db(data / "dev" / "ml" / "research_registry.db", rows=7)
    (data / "market_data.py").write_text("# code, not a database\n", encoding="utf-8")
    (data / "dev" / "dev.db").write_bytes(b"")  # empty placeholder
    reports = proj / "logs" / "research"
    reports.mkdir(parents=True)
    (reports / "report-2026-12-24.md").write_text("# report\n", encoding="utf-8")
    (reports / "sub").mkdir()
    (reports / "sub" / "shadow-2026-12-24.txt").write_text("shadow\n", encoding="utf-8")
    (proj / "logs" / "bot.log").write_text("not a research report\n", encoding="utf-8")
    (proj / ".env").write_text(SECRET_TEXT, encoding="utf-8")
    return proj


@pytest.fixture
def backup_root(tmp_path: Path) -> Path:
    return tmp_path / "Documents" / "nifty-backup"


def _names(zip_path: Path) -> set[str]:
    with zipfile.ZipFile(zip_path) as zf:
        return set(zf.namelist())


def _unzip(zip_path: Path, dest: Path) -> Path:
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)
    return dest


def _fake_backup(root: Path, when: datetime, marker: bool = True, suffix: str = ".zip") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / (when.strftime(bd.STAMP_FORMAT) + suffix)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("data/trading.db", b"x")
        if marker:
            zf.writestr(bd.MARKER_NAME, "made by backup_data")
    return path


class _Usage:
    def __init__(self, free: int) -> None:
        self.free = free


def _disk_with(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    def fake(_path: Any) -> _Usage:
        return _Usage(free)

    monkeypatch.setattr(bd.shutil, "disk_usage", fake)


# --- copy + integrity check + zip ------------------------------------------------


def test_backup_is_one_zip_with_every_database_and_the_reports(
    project: Path, backup_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_OK
    zip_path = backup_root / f"{STAMP}.zip"
    assert sorted(p.name for p in backup_root.iterdir()) == [zip_path.name]  # temp folder removed
    assert _names(zip_path) == {
        "BACKUP-INFO.txt",
        "data/trading.db",
        "data/research.db",
        "data/dev/ml/research_registry.db",
        "logs/research/report-2026-12-24.md",
        "logs/research/sub/shadow-2026-12-24.txt",
    }
    with zipfile.ZipFile(zip_path) as zf:
        assert all(i.compress_type == zipfile.ZIP_DEFLATED for i in zf.infolist())
        assert zf.testzip() is None
    out_dir = _unzip(zip_path, tmp_path / "restored")
    assert _count(out_dir / "data" / "trading.db") == 2000
    assert _count(out_dir / "data" / "research.db") == 120
    assert _count(out_dir / "data" / "dev" / "ml" / "research_registry.db") == 7
    assert bd.check_integrity(out_dir / "data" / "trading.db") == (True, "ok")
    assert zip_path.stat().st_size < (project / "data" / "trading.db").stat().st_size  # it compresses
    out = capsys.readouterr().out
    assert "OK      data" in out and "FAILED" not in out
    assert f"Backup file: {zip_path.resolve()}" in out
    assert "Zip size:" in out
    assert "RESULT: OK" in out
    assert "dev.db: empty file" in out


def test_online_backup_of_an_open_wal_database(tmp_path: Path) -> None:
    source = tmp_path / "data" / "live.db"
    _make_db(source, rows=10, wal=True)
    with closing(sqlite3.connect(source)) as writer:  # the "bot", still holding the database open
        writer.execute("PRAGMA wal_autocheckpoint=0").fetchall()
        writer.executemany("INSERT INTO t (v) VALUES (?)", [("in-wal",)] * 5)
        writer.commit()
        assert (tmp_path / "data" / "live.db-wal").stat().st_size > 0  # rows sit in the WAL only
        copy = tmp_path / "copy" / "live.db"
        bd.backup_database(source, copy)
        writer.execute("INSERT INTO t (v) VALUES ('after')")
        writer.commit()
    assert _count(copy) == 15  # committed WAL rows included, the later write is not
    assert bd.check_integrity(copy) == (True, "ok")
    with closing(sqlite3.connect(copy)) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # stand-alone file
    assert sorted(p.name for p in copy.parent.iterdir()) == ["live.db"]
    assert _count(source) == 16  # the source is untouched by the backup


def _corrupt(path: Path) -> None:
    raw = bytearray(path.read_bytes())
    page = 4096
    assert len(raw) > 4 * page
    for offset in range(page, len(raw), page):  # scribble on every page but the header page
        raw[offset + 8 : offset + 200] = b"\xff" * 192
    path.write_bytes(bytes(raw))


def test_integrity_check_reports_a_damaged_copy(tmp_path: Path) -> None:
    db = tmp_path / "bad.db"
    _make_db(db, rows=2000)
    assert bd.check_integrity(db) == (True, "ok")
    _corrupt(db)
    ok, detail = bd.check_integrity(db)
    assert ok is False
    assert detail


def test_damaged_database_fails_the_backup_and_deletes_nothing(
    project: Path, backup_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_db(project / "data" / "broken.db", rows=2000)
    _corrupt(project / "data" / "broken.db")
    old = [_fake_backup(backup_root, NOW - timedelta(days=d)) for d in range(1, 6)]
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_FAILED
    assert (backup_root / f"{STAMP}_FAILED.zip").is_file()
    assert not (backup_root / f"{STAMP}.zip").exists()
    assert not (backup_root / f"{STAMP}.incomplete").exists()
    assert all(p.is_file() for p in old)  # a failed backup never triggers the keep-3 clean-up
    out = capsys.readouterr().out
    assert "FAILED  data" in out and "broken.db" in out
    assert "No old backup was deleted." in out


def test_zip_write_error_leaves_nothing_behind(
    project: Path, backup_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    old = [_fake_backup(backup_root, NOW - timedelta(days=d)) for d in range(1, 6)]

    def broken_zip(folder: Path, target: Path) -> None:
        target.write_bytes(b"half a zip")
        raise OSError("disk full")

    monkeypatch.setattr(bd, "zip_folder", broken_zip)
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_FAILED
    assert sorted(p.name for p in backup_root.iterdir()) == sorted(p.name for p in old)
    out = capsys.readouterr().out
    assert "RESULT: FAILED" in out and "disk full" in out


# --- keep-3 rule ---------------------------------------------------------------------


def test_keeps_the_newest_three_and_says_what_it_deleted(
    project: Path, backup_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old = [_fake_backup(backup_root, NOW - timedelta(days=d)) for d in range(1, 6)]  # 5 older backups
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_OK
    kept = sorted(p.name for p in backup_root.iterdir())
    assert kept == sorted([f"{STAMP}.zip"] + [p.name for p in old[:2]])
    for gone in old[2:]:
        assert not gone.exists()
    out = capsys.readouterr().out
    assert "Old backups deleted (only the newest 3 are kept):" in out
    for gone in old[2:]:
        assert str(gone.resolve()) in out


def test_prune_only_touches_its_own_backup_zips(tmp_path: Path, backup_root: Path) -> None:
    own = [_fake_backup(backup_root, NOW - timedelta(days=d)) for d in range(6)]
    no_marker = _fake_backup(backup_root, NOW - timedelta(days=100), marker=False)
    failed = _fake_backup(backup_root, NOW - timedelta(days=101), suffix="_FAILED.zip")
    partial = _fake_backup(backup_root, NOW - timedelta(days=102), suffix=".zip.incomplete")
    not_a_zip = backup_root / "2019-01-01_0000.zip"
    not_a_zip.write_bytes(b"not a zip at all")
    folder_like = backup_root / "2019-01-02_0000.zip"  # a folder with a backup-like name
    folder_like.mkdir()
    other = backup_root / "my photos.zip"
    other.write_bytes(failed.read_bytes())
    stray = _fake_backup(tmp_path / "Documents", NOW - timedelta(days=200))  # outside nifty-backup

    deleted = bd.prune_old_backups(backup_root, keep=3)

    assert sorted(deleted) == sorted(p.resolve() for p in own[3:])
    assert [p.exists() for p in own] == [True] * 3 + [False] * 3
    for survivor in (no_marker, failed, partial, not_a_zip, other, stray):
        assert survivor.is_file()
    assert folder_like.is_dir()


def test_prune_refuses_a_folder_not_named_nifty_backup(tmp_path: Path) -> None:
    root = tmp_path / "Documents"
    zips = [_fake_backup(root, NOW - timedelta(days=d)) for d in range(6)]
    assert bd.prune_old_backups(root, keep=3) == []
    assert all(p.is_file() for p in zips)
    with pytest.raises(ValueError):
        bd.prune_old_backups(tmp_path / "nifty-backup", keep=0)


def test_main_always_backs_up_inside_a_nifty_backup_folder(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Path] = {}

    def fake_run(proj: Path, root: Path) -> int:
        seen["root"] = root
        return 0

    monkeypatch.setattr(bd, "run_backup", fake_run)
    assert bd.main(["--project", str(project), "--backup-root", str(tmp_path / "Documents")]) == 0
    assert seen["root"] == tmp_path / "Documents" / "nifty-backup"
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    assert bd.main(["--project", str(project)]) == 0
    assert seen["root"] == tmp_path / "me" / "Documents" / "nifty-backup"
    assert bd.KEEP_BACKUPS == 3


# --- secrets are never copied (nor read) ------------------------------------------


def test_env_tokens_and_secrets_are_never_copied_or_opened(
    project: Path, backup_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = project / "data"
    reports = project / "logs" / "research"
    secret_names = [
        ".env",
        ".env.local",
        "prod.env",
        "upstox_token.txt",
        "access-token.json",
        "client_secret.json",
        "credentials.json",
        "server.key",
        "cert.pem",
    ]
    for folder in (data, reports):
        for name in secret_names:
            (folder / name).write_text(SECRET_TEXT, encoding="utf-8")
    _make_db(data / "token_cache.db", rows=3)  # a database with a secret-looking name is skipped too

    opened: list[str] = []
    real = bd.is_sqlite_file

    def spy(path: Path) -> bool:
        opened.append(path.name)
        return bool(real(path))

    monkeypatch.setattr(bd, "is_sqlite_file", spy)
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_OK

    zip_path = backup_root / f"{STAMP}.zip"
    names = {Path(n).name for n in _names(zip_path)}
    for name in [*secret_names, "token_cache.db"]:
        assert name not in names
        assert name not in opened
    restored = _unzip(zip_path, tmp_path / "restored")
    for path in restored.rglob("*"):
        if path.is_file():
            assert SECRET_TEXT.encode() not in path.read_bytes()


@pytest.mark.parametrize(
    ("name", "secret"),
    [
        (".env", True),
        (".ENV", True),
        (".env.example", True),
        ("home.env", True),
        ("upstox_token", True),
        ("API_KEY.txt", True),
        ("my.pem", True),
        ("trading.db", False),
        ("research.db", False),
        ("report-2026-12-24.md", False),
        ("data-quality-2026-12-24.txt", False),
    ],
)
def test_is_secret_name(name: str, secret: bool) -> None:
    assert bd.is_secret_name(name) is secret


# --- free-space check (2x the expected size) --------------------------------------------


def test_less_than_twice_the_backup_size_free_copies_and_deletes_nothing(
    project: Path, backup_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    old = [_fake_backup(backup_root, NOW - timedelta(days=d)) for d in range(1, 6)]
    expected = bd.expected_backup_size(bd.scan_project(project))
    assert expected > 0
    _disk_with(monkeypatch, 2 * expected - 1)
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_NO_SPACE
    assert sorted(p.name for p in backup_root.iterdir()) == sorted(p.name for p in old)  # nothing new, none gone
    out = capsys.readouterr().out
    assert "STOPPED: not enough free disk space" in out
    assert "Nothing was copied and no old backup was deleted." in out


def test_exactly_twice_the_backup_size_free_is_enough(
    project: Path, backup_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = bd.expected_backup_size(bd.scan_project(project))
    _disk_with(monkeypatch, 2 * expected)
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_OK
    assert (backup_root / f"{STAMP}.zip").is_file()


def test_expected_size_counts_databases_wal_and_reports(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    _make_db(proj / "data" / "a.db", rows=10)
    (proj / "data" / "a.db-wal").write_bytes(b"w" * 1000)
    (proj / "logs" / "research").mkdir(parents=True)
    (proj / "logs" / "research" / "r.md").write_bytes(b"r" * 300)
    scan = bd.scan_project(proj)
    assert bd.expected_backup_size(scan) == (proj / "data" / "a.db").stat().st_size + 1000 + 300


# --- other safety stops --------------------------------------------------------------


def test_same_minute_twice_is_refused(project: Path, backup_root: Path) -> None:
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_OK
    before = sorted(p.name for p in backup_root.iterdir())
    assert bd.run_backup(project, backup_root, now=NOW) == bd.EXIT_FAILED
    assert sorted(p.name for p in backup_root.iterdir()) == before


def test_no_database_found_is_a_failure(tmp_path: Path, backup_root: Path) -> None:
    proj = tmp_path / "empty-project"
    (proj / "data").mkdir(parents=True)
    assert bd.run_backup(proj, backup_root, now=NOW) == bd.EXIT_FAILED
    assert not backup_root.exists() or not any(backup_root.iterdir())


# --- the double-click script and .gitignore -------------------------------------------


def test_bat_runs_the_helper_from_its_own_folder_and_ends_with_the_prompt() -> None:
    bat_text = BAT.read_text(encoding="utf-8")
    assert 'cd /d "%~dp0.."' in bat_text  # project = the script's own folder, on E: or F:
    assert '"%PY%" "%~dp0backup_data.py" --project "%CD%"' in bat_text
    lines = [ln.strip() for ln in bat_text.splitlines()]
    assert lines.count("echo Backup finished - press any key") == 2  # normal end and the no-Python stop
    assert "-m research" not in bat_text  # runs only the backup helper, nothing of the bot
    assert b"\r\n" in BAT.read_bytes()  # CRLF (see .gitattributes)


def test_local_backup_copies_are_git_ignored() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "nifty-backup*/" in lines
