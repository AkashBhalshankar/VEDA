# covers: F2, P1
"""File finders (F2) on temp dirs only."""

import os
import time

import pytest

from tests.conftest import make_file
from veda.tools import files

MB = 1024 * 1024


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "scan"
    make_file(root / "big" / "movie.mkv", 5000)
    make_file(root / "big" / "song.mp3", 1000)
    make_file(root / "small" / "a.txt", 10)
    make_file(root / "root.bin", 3000)
    return root


def test_disk_summary_ranks_folders_and_files(tree):
    d = files.disk_summary(tree, top_n=3)
    assert [f["name"] for f in d["folders"]] == ["big", "(files in this folder)", "small"]
    assert d["folders"][0]["size"] == 6000
    assert [os.path.basename(f["path"]) for f in d["files"]] == ["movie.mkv", "root.bin", "song.mp3"]
    assert d["total_size"] == 9010 and d["scanned"] == 4 and not d["truncated"]
    assert d["drive"]["total"] > 0


def test_largest_files_limit_and_truncation(tree):
    assert len(files.largest_files(tree, top_n=2)["files"]) == 2
    assert files.largest_files(tree, max_files=2)["truncated"] is True


def test_missing_root_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        files.disk_summary(tmp_path / "nope")


def test_walk_skips_recycle_bin_and_links(tmp_path):
    make_file(tmp_path / "$Recycle.Bin" / "x.bin", 50)
    make_file(tmp_path / "real.txt", 5)
    try:
        os.symlink(tmp_path / "real.txt", tmp_path / "link.txt")
    except OSError:
        pass  # symlinks need developer mode on Windows; the skip rule is still covered by the bin case
    names = [os.path.basename(e.path) for e in files.walk(tmp_path)]
    assert names == ["real.txt"]


def test_junk_finds_old_temp_dumps_installers_but_not_recent(cfg, tmp_path):
    temp, local, downloads = tmp_path / "Temp", tmp_path / "Local", tmp_path / "Downloads"
    make_file(temp / "old.tmp", 100, age_days=3)
    make_file(temp / "sub" / "old2.log", 50, age_days=3)
    make_file(temp / "fresh.tmp", 999)  # in use / recent: skipped
    make_file(local / "CrashDumps" / "app.dmp", 400)
    make_file(downloads / "setup.exe", 700, age_days=60)
    make_file(downloads / "new.msi", 700, age_days=1)
    make_file(downloads / "report.pdf", 700, age_days=90)
    cfg["junk"]["downloads_dir"] = downloads
    d = files.find_junk(cfg, env={"TEMP": str(temp), "LOCALAPPDATA": str(local)})
    names = sorted(os.path.basename(f["path"]) for f in d["files"])
    assert names == ["app.dmp", "old.tmp", "old2.log", "setup.exe"]
    assert d["total_size"] == 1250
    assert d["by_category"]["temp"] == {"count": 2, "size": 150}
    assert d["by_category"]["old installers"]["count"] == 1


def test_junk_uses_configured_dirs_and_handles_missing(cfg, tmp_path):
    extra = tmp_path / "extra"
    make_file(extra / "cache.bin", 10, age_days=2)
    cfg["junk"]["temp_dirs"] = [tmp_path / "does-not-exist"]
    cfg["junk"]["extra_dirs"] = [extra]
    cfg["junk"]["downloads_dir"] = tmp_path / "no-downloads"
    d = files.find_junk(cfg, env={})
    assert [f["category"] for f in d["files"]] == ["extra"]


def test_duplicates_by_size_then_hash(tmp_path):
    root = tmp_path / "d"
    for name in ("a.jpg", "copy/a.jpg", "b.jpg"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"same-content" * 10)
    (root / "other.jpg").write_bytes(b"diff-content" * 10)  # same size, different content
    (root / "tiny.txt").write_bytes(b"z")
    d = files.find_duplicates(root, min_size=2)
    assert len(d["groups"]) == 1
    assert len(d["groups"][0]["paths"]) == 3 and d["wasted"] == 240


def test_duplicates_large_files_use_full_hash(tmp_path):
    head = b"h" * (64 * 1024)
    (tmp_path / "x1").write_bytes(head + b"tail-A")
    (tmp_path / "x2").write_bytes(head + b"tail-B")  # same size and same first 64 KB
    (tmp_path / "x3").write_bytes(head + b"tail-A")
    groups = files.find_duplicates(tmp_path)["groups"]
    assert len(groups) == 1 and [os.path.basename(p) for p in groups[0]["paths"]] == ["x1", "x3"]


def test_old_files_by_age_and_size(tmp_path):
    now = time.time()
    make_file(tmp_path / "ancient.zip", 5000, age_days=400)
    make_file(tmp_path / "ancient-small.txt", 5, age_days=400)
    make_file(tmp_path / "recent.zip", 5000, age_days=10)
    d = files.find_old_files(tmp_path, days=365, min_size=100, now=now)
    assert [os.path.basename(f["path"]) for f in d["files"]] == ["ancient.zip"]
    assert d["files"][0]["age_days"] >= 399 and d["count"] == 1
