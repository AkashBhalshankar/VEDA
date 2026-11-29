# covers: F1, P1
"""Safety layer (F1): propose -> apply -> undo, protection rules, thresholds, kill deny list."""

import json
import os
import struct
from contextlib import closing
from pathlib import Path

import pytest

from tests.conftest import FakeBin, make_file
from veda import db
from veda.safety import PathGuard, Safety, human_size, process_denied
from veda.safety.recycle import RecycleBin, RestoreError, build_info_record, parse_info_record


def log_row(cfg, action_id):
    with closing(db.connect(cfg["paths"]["db_file"])) as conn:
        return conn.execute("SELECT * FROM action_log WHERE id = ?", (action_id,)).fetchone()


# ---- propose -----------------------------------------------------------------------------------

def test_propose_is_a_dry_run_and_is_logged(safety, cfg, tmp_path):
    a = make_file(tmp_path / "junk" / "a.tmp", 100)
    b = make_file(tmp_path / "junk" / "b.tmp", 300)
    prop = safety.propose_trash([a, b, a])  # duplicate path counted once
    assert prop.status == "proposed" and prop.count == 2 and prop.total_bytes == 400
    assert a.exists() and b.exists()  # nothing touched
    assert "Dry run: 2 files" in prop.summary() and "yes, do it" in prop.summary()
    row = log_row(cfg, prop.id)
    assert row["status"] == "proposed" and row["tool"] == "trash"
    assert len(json.loads(row["args_json"])["items"]) == 2


def test_protected_and_invalid_paths_are_skipped(safety, cfg, tmp_path, home):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    in_repo = make_file(repo / "src" / "main.py")
    roaming = make_file(home / "AppData" / "Roaming" / "Microsoft" / "creds.bin")
    data_file = make_file(cfg["paths"]["data_dir"] / "x.bin")
    folder = tmp_path / "somefolder"
    folder.mkdir()
    prop = safety.propose_trash([in_repo, roaming, data_file, folder, tmp_path / "missing.txt"])
    assert prop.status == "empty" and prop.id is None
    reasons = {s["path"]: s["reason"] for s in prop.skipped}
    assert reasons[str(in_repo)] == "inside a git repository"
    assert "protected folder" in reasons[str(roaming)]
    assert "protected folder" in reasons[str(data_file)]
    assert reasons[str(folder)] == "not a regular file"
    assert "missing" in reasons[str(tmp_path / "missing.txt")]


def test_user_protected_paths_from_config(cfg, fake_bin, home, tmp_path):
    keep = tmp_path / "keep"
    cfg["protected_paths"] = [keep]
    s = Safety(cfg, recycle=fake_bin, guard=PathGuard(cfg, env={}, home=home))
    prop = s.propose_trash([make_file(keep / "precious.doc")])
    assert prop.status == "empty" and "protected_paths" in prop.skipped[0]["reason"]


def test_too_big_and_non_fixed_drive_files_are_skipped(cfg, home, tmp_path):
    cfg["safety"]["max_trash_file_gb"] = 0.000001  # ~1 KB
    s = Safety(cfg, recycle=FakeBin(tmp_path / "bin"), guard=PathGuard(cfg, env={}, home=home))
    prop = s.propose_trash([make_file(tmp_path / "big.iso", 5000)])
    assert prop.skipped[0]["reason"] == "too big for the Recycle Bin"
    s2 = Safety(cfg, recycle=FakeBin(tmp_path / "bin2", fixed=False), guard=PathGuard(cfg, env={}, home=home))
    prop2 = s2.propose_trash([make_file(tmp_path / "usb.txt")])
    assert "fixed drive" in prop2.skipped[0]["reason"]


def test_second_confirmation_threshold(cfg, fake_bin, home, tmp_path):
    cfg["safety"]["second_confirm_files"] = 2
    s = Safety(cfg, recycle=fake_bin, guard=PathGuard(cfg, env={}, home=home))
    files = [make_file(tmp_path / f"f{i}.tmp") for i in range(3)]
    prop = s.propose_trash(files)
    assert prop.needs_second_confirm
    first = s.apply(prop.id)
    assert not first.ok and first.needs_second_confirm and all(f.exists() for f in files)
    second = s.apply(prop.id, second_confirm=True)
    assert second.ok and not any(f.exists() for f in files)


def test_size_threshold_triggers_second_confirmation(cfg, fake_bin, home, tmp_path):
    cfg["safety"]["second_confirm_gb"] = 0.0000001  # ~100 bytes
    s = Safety(cfg, recycle=fake_bin, guard=PathGuard(cfg, env={}, home=home))
    assert s.propose_trash([make_file(tmp_path / "f.tmp", 500)]).needs_second_confirm


def test_too_many_files_is_refused(cfg, fake_bin, home, tmp_path):
    cfg["safety"]["max_files_per_apply"] = 1
    s = Safety(cfg, recycle=fake_bin, guard=PathGuard(cfg, env={}, home=home))
    prop = s.propose_trash([make_file(tmp_path / "a"), make_file(tmp_path / "b")])
    assert prop.status == "refused" and prop.id is None and "Too many" in prop.summary()


# ---- apply / undo ------------------------------------------------------------------------------

def test_apply_moves_to_recycle_bin_then_undo_restores(safety, cfg, tmp_path, fake_bin):
    a = make_file(tmp_path / "junk" / "a.tmp", 100)
    b = make_file(tmp_path / "junk" / "deep" / "b.log", 50)
    prop = safety.propose_trash([a, b])
    out = safety.apply(prop.id)
    assert out.ok and len(out.done) == 2 and "Recycle Bin" in out.message
    assert not a.exists() and not b.exists()
    assert len(list(fake_bin.bin_root.glob("$R*"))) == 2
    row = log_row(cfg, prop.id)
    assert row["status"] == "applied" and json.loads(row["undo_json"])["op"] == "restore"

    b.parent.rmdir()  # restore must recreate missing parent folders
    undo = safety.undo()
    assert undo.ok and "Restored 2" in undo.message
    assert a.read_bytes() == b"x" * 100 and b.exists()
    assert list(fake_bin.bin_root.iterdir()) == []
    assert log_row(cfg, prop.id)["status"] == "undone"
    assert not safety.undo().ok  # nothing left to undo


def test_proposal_applies_only_once_and_can_be_rejected(safety, tmp_path):
    prop = safety.propose_trash([make_file(tmp_path / "a.tmp")])
    assert safety.apply(prop.id).ok
    again = safety.apply(prop.id)
    assert not again.ok and "already applied" in again.message
    prop2 = safety.propose_trash([make_file(tmp_path / "b.tmp")])
    assert safety.reject(prop2.id).ok
    assert not safety.apply(prop2.id).ok and (tmp_path / "b.tmp").exists()
    assert not safety.reject(prop2.id).ok
    assert not safety.apply(424242).ok


def test_proposal_expires(cfg, fake_bin, home, tmp_path):
    now = [1000.0]
    s = Safety(cfg, recycle=fake_bin, guard=PathGuard(cfg, env={}, home=home), clock=lambda: now[0])
    prop = s.propose_trash([make_file(tmp_path / "a.tmp")])
    now[0] += cfg["safety"]["proposal_ttl_min"] * 60 + 1
    out = s.apply(prop.id)
    assert not out.ok and "expired" in out.message and (tmp_path / "a.tmp").exists()


def test_file_changed_after_dry_run_is_not_deleted(safety, tmp_path):
    f = make_file(tmp_path / "a.tmp", 10, age_days=3)
    prop = safety.propose_trash([f])
    os.utime(f, None)  # modified after the proposal
    out = safety.apply(prop.id)
    assert not out.ok and out.failed[0]["reason"] == "changed since the dry run" and f.exists()


def test_missing_bin_entry_is_warned_and_kept_for_undo(cfg, home, tmp_path):
    naps = []
    s = Safety(cfg, recycle=FakeBin(tmp_path / "bin", permanent=True), guard=PathGuard(cfg, env={}, home=home),
               sleep=naps.append)
    prop = s.propose_trash([make_file(tmp_path / "a.tmp")])
    out = s.apply(prop.id)
    assert out.done[0]["verified"] is False and "Warning: 1 not found in the Recycle Bin" in out.message
    assert len(naps) == 9  # polled before giving up
    undo = s.undo()
    assert not undo.ok and "not found" in undo.failed[0]["reason"]


def test_late_bin_entry_is_found_by_polling(cfg, home, tmp_path):
    bin_ = FakeBin(tmp_path / "bin")
    real_find, calls = bin_.find, []

    def slow_find(path, after):
        calls.append(1)
        return None if len(calls) < 3 else real_find(path, after)

    bin_.find = slow_find
    s = Safety(cfg, recycle=bin_, guard=PathGuard(cfg, env={}, home=home), sleep=lambda _s: None)
    out = s.apply(s.propose_trash([make_file(tmp_path / "a.tmp")]).id)
    assert out.ok and out.done[0]["verified"] is True and "Warning" not in out.message
    assert s.undo().ok


def test_trash_error_is_reported(cfg, home, tmp_path):
    def boom(_path):
        raise OSError("access denied")

    s = Safety(cfg, recycle=RecycleBin(bin_root=tmp_path / "bin", trash_fn=boom, fixed_drive=lambda _p: True),
               guard=PathGuard(cfg, env={}, home=home))
    out = s.apply(s.propose_trash([make_file(tmp_path / "a.tmp")]).id)
    assert not out.ok and "access denied" in out.failed[0]["reason"]


def test_undo_reports_files_that_cannot_be_restored(safety, tmp_path):
    a = make_file(tmp_path / "a.tmp")
    safety.apply(safety.propose_trash([a]).id)
    make_file(a)  # something new now occupies the original path
    out = safety.undo()
    assert not out.ok and "already exists" in out.failed[0]["reason"]


# ---- processes ---------------------------------------------------------------------------------

def test_kill_flow_and_undo_not_possible(safety):
    prop = safety.propose_kill(1234)
    assert prop.status == "proposed" and "notepad.exe" in prop.summary()
    out = safety.apply(prop.id)
    assert out.ok and safety.processes.terminated == [1234]
    undo = safety.undo()
    assert not undo.ok and "not reversible" in undo.message


def test_kill_refuses_critical_missing_and_self(safety):
    assert safety.propose_kill(999).status == "empty"  # svchost.exe
    assert "system-critical" in safety.propose_kill(999).summary()
    assert safety.propose_kill(5555).status == "empty"
    assert process_denied("python.exe", os.getpid(), {}) == "that is VEDA itself"
    assert process_denied("x.exe", 4, {}) == "system process"
    for name in ("MemCompression", "llama-server.exe", "lsass.exe", "csrss.exe"):
        assert process_denied(name, 10, {})
    assert process_denied("Game.exe", 10, {"safety": {"protected_processes": ["game.exe"]}})


def test_kill_rechecks_identity_at_apply(safety):
    prop = safety.propose_kill(1234)
    safety.processes.procs[1234]["create_time"] = 2.0  # PID reused by another process
    out = safety.apply(prop.id)
    assert not out.ok and "reused" in out.failed[0]["reason"] and safety.processes.terminated == []


# ---- guard and recycle internals ---------------------------------------------------------------

def test_guard_system_folders_and_profile(cfg, tmp_path, home):
    win, pf = tmp_path / "Windows", tmp_path / "Program Files"
    guard = PathGuard(cfg, env={"SystemRoot": str(win), "ProgramFiles": str(pf)}, home=home)
    assert guard.check(win / "System32" / "x.dll")
    assert guard.check(pf / "App" / "app.exe")
    assert guard.check(home / "Downloads") == "user profile system folder"
    assert guard.check(home / "NTUSER.DAT") == "user profile registry file"
    assert guard.check(home / "Downloads" / "setup.exe") is None
    assert guard.check(home / "AppData" / "Local" / "Temp" / "x.tmp") is None
    assert guard.check(tmp_path.anchor) == "drive root"
    assert guard.check(os.path.join(tmp_path.anchor, "$Recycle.Bin", "x")) == "system folder"


def test_git_at_home_is_ignored_only_when_configured(cfg, tmp_path):
    fake_home = tmp_path / "h"
    (fake_home / ".git").mkdir(parents=True)
    f = make_file(fake_home / "AppData" / "Local" / "Temp" / "x.tmp")
    cfg["safety"]["ignore_git_at"] = []
    assert PathGuard(cfg, env={}, home=fake_home).check(f) == "inside a git repository"
    cfg["safety"]["ignore_git_at"] = [fake_home, Path.home()]  # real home too: tmp_path lives under it
    assert PathGuard(cfg, env={}, home=fake_home).check(f) is None


def test_info_record_round_trip_and_v1():
    path, size, when = parse_info_record(build_info_record(r"C:\Temp\a.txt", 42, 1_700_000_000.0))
    assert (path, size) == (r"C:\Temp\a.txt", 42) and abs(when - 1_700_000_000.0) < 0.001
    v1 = struct.pack("<qqq", 1, 7, 0) + "D:\\old.txt".encode("utf-16-le").ljust(520, b"\0")
    assert parse_info_record(v1)[:2] == ("D:\\old.txt", 7)
    with pytest.raises(ValueError):
        parse_info_record(b"short")
    with pytest.raises(ValueError):
        parse_info_record(struct.pack("<qqq", 9, 0, 0))


def test_restore_picks_newest_and_errors_when_missing(tmp_path):
    bin_root = tmp_path / "bin"
    bin_root.mkdir()
    target = tmp_path / "doc.txt"
    for ident, content, when in (("000001.txt", b"old", 100.0), ("000002.txt", b"new", 200.0)):
        (bin_root / f"$R{ident}").write_bytes(content)
        (bin_root / f"$I{ident}").write_bytes(build_info_record(str(target), 3, when))
    (bin_root / "$Igarbage").write_bytes(b"bad")
    rb = RecycleBin(bin_root=bin_root, trash_fn=lambda p: None)
    rb.restore(target, after=150.0)
    assert target.read_bytes() == b"new"
    with pytest.raises(RestoreError):
        rb.restore(tmp_path / "never.txt", after=0)


def test_human_size():
    assert human_size(500) == "500 B"
    assert human_size(1536) == "1.5 KB"
    assert human_size(3 * 1024**3) == "3.0 GB"
