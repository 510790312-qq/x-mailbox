"""Automatic data migration from a previous package folder (v20)."""
import importlib.util
import os
import time
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "launcher", Path(__file__).resolve().parent.parent / "launcher.py"
)
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)


def _make_package(parent: Path, name: str, *, with_data=True, marker="") -> Path:
    pkg = parent / name
    (pkg / "app").mkdir(parents=True)
    (pkg / "app" / "launcher.py").write_text("", encoding="utf-8")
    (pkg / "data").mkdir()
    if with_data:
        (pkg / "data" / "mail.db").write_text(f"db{marker}", encoding="utf-8")
        (pkg / "data" / "secrets.json").write_text(
            f'{{"k": "{marker}"}}', encoding="utf-8"
        )
        profile = pkg / "data" / "netease-profile"
        profile.mkdir()
        (profile / "Cookies").write_text("session", encoding="utf-8")
    return pkg


def test_migrates_newest_sibling_data_on_first_run(tmp_path):
    old = _make_package(tmp_path, "x-mailbox-windows-v19", marker="-old")
    older = _make_package(tmp_path, "x-mailbox-windows-v18", marker="-older")
    past = time.time() - 3600
    os.utime(older / "data" / "mail.db", (past, past))
    new = _make_package(tmp_path, "x-mailbox-windows", with_data=False)

    migrated = launcher.maybe_migrate_previous_data(new)

    assert migrated == old / "data"
    assert (new / "data" / "mail.db").read_text(encoding="utf-8") == "db-old"
    assert '"-old"' in (new / "data" / "secrets.json").read_text(encoding="utf-8")
    assert (new / "data" / "netease-profile" / "Cookies").exists()


def test_never_overwrites_existing_database(tmp_path):
    _make_package(tmp_path, "x-mailbox-windows-v19", marker="-old")
    new = _make_package(tmp_path, "x-mailbox-windows", marker="-new")

    assert launcher.maybe_migrate_previous_data(new) is None
    assert (new / "data" / "mail.db").read_text(encoding="utf-8") == "db-new"


def test_ignores_unrelated_folders(tmp_path):
    stray = tmp_path / "random-folder"
    (stray / "data").mkdir(parents=True)
    (stray / "data" / "mail.db").write_text("db", encoding="utf-8")
    (stray / "data" / "secrets.json").write_text("{}", encoding="utf-8")
    new = _make_package(tmp_path, "x-mailbox-windows", with_data=False)

    assert launcher.maybe_migrate_previous_data(new) is None
    assert not (new / "data" / "mail.db").exists()


def test_no_sibling_is_a_no_op(tmp_path):
    new = _make_package(tmp_path, "x-mailbox-windows", with_data=False)
    assert launcher.maybe_migrate_previous_data(new) is None
