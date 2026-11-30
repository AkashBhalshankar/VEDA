"""Phase 6, slice C: clipboard history, converters, calculator, download organizer, screen reading, vault."""
# covers: F1, F2, F3, F4, P1

import os
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from veda import db, main
from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.productivity.actions import Productivity
from veda.productivity.clip import ClipboardHistory, ClipboardMonitor, looks_like_secret
from veda.productivity.extras import which_item
from veda.tools.convert import calculate, convert, parse_conversion
from veda.tools.organize import folder_for, plan_moves, unique_name
from veda.tools.screen import read_screen
from veda.vault import Vault, VaultError, VaultMissing, WrongPassphrase

NOW = datetime(2026, 11, 30, 10, 0)


class Clock:
    def __init__(self, start=NOW):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class FakeClipboard:
    """Stands in for the Windows clipboard."""

    def __init__(self):
        self.seq, self.text, self.is_excluded, self.fail_set = 1, None, False, False

    def sequence(self):
        return self.seq

    def excluded(self):
        return self.is_excluded

    def get_text(self):
        return self.text

    def set_text(self, text):
        if self.fail_set:
            return False
        self.text, self.seq = text, self.seq + 1
        return True

    def copy(self, text, excluded=False):  # what the user doing Ctrl+C looks like
        self.text, self.is_excluded, self.seq = text, excluded, self.seq + 1


# ---- converters and calculator --------------------------------------------------------------------


@pytest.mark.parametrize("text,answer", [
    ("convert 5 km to miles", "5 km is 3.1069 miles."),
    ("5 km to miles", "5 km is 3.1069 miles."),
    ("what is 20 celsius in fahrenheit", "20°C is 68°F."),
    ("100 f to c", "100°F is 37.7778°C."),
    ("0 kelvin to celsius", "0 K is -273.15°C."),
    ("how many mb in 2 gb", "2 gb is 2,048 mb."),
    ("how many seconds in an hour", "1 hour is 3,600 seconds."),
    ("convert 2.5 kg to lb", "2.5 kg is 5.5116 lb."),
    ("10 miles per hour to km/h", "10 miles per hour is 16.0934 km/h."),
    ("convert 1,000 mb to gb", "1,000 mb is 0.9766 gb."),
    ("3 hours in minutes", "3 hours is 180 minutes."),
    ("72 degrees fahrenheit to celsius", "72°F is 22.2222°C."),
    ("1 acre to sqm", "1 acre is 4,046.86 sqm."),
    ("convert 2 gallons to liters", "2 gallons is 7.5708 liters."),
])
def test_convert(text, answer):
    assert convert(text) == answer


@pytest.mark.parametrize("text", ["5 apples to oranges", "what is 2 in binary", "convert 5 km to kg", "how many files",
                                  "hello", "convert", "5 km to"])
def test_convert_rejects_what_it_does_not_know(text):
    assert convert(text) is None and parse_conversion(text) is None


@pytest.mark.parametrize("text,answer", [
    ("what is 15 percent of 2400", "360"), ("calculate 12*(3+4)", "84"), ("what is 2 plus 2", "4"),
    ("what's 10 divided by 4", "2.5"), ("5 squared", "25"), ("2**10", "1,024"), ("sqrt(16)", "4"),
    ("what is 7 times 8", "56"), ("what is 15% of 200", "30"), ("square root of 81", "9"),
    ("what is 1000000 * 1000000", "1,000,000,000,000"), ("10 minus 3.5", "6.5"), ("2 to the power of 8", "256"),
    ("what is 17 mod 5", "2"), ("how much is 3 x 4", "12"), ("1 / 3", "0.3333"),
])
def test_calculate(text, answer):
    assert calculate(text) == answer


@pytest.mark.parametrize("text", ["what is the capital of France", "100/0", "__import__('os').system('x')",
                                  "what is 9**9999", "open('x')", "what is x + 1", "", "hello there", "2 +"])
def test_calculate_is_safe_and_refuses_non_arithmetic(text):
    assert calculate(text) is None


def test_math_and_unit_tools_reply(cfg, safety):
    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, Clock(), FakeClipboard()))
    assert reg.call("calculate", {"text": "what is 15 percent of 2400?"}).text == "what is 15 percent of 2400 = 360"
    assert "couldn't work that out" in reg.call("calculate", {"text": "blah"}).text
    assert reg.call("convert_units", {"text": "convert 5 km to miles"}).text == "5 km is 3.1069 miles."
    assert "I can convert" in reg.call("convert_units", {"text": "convert 5 km to purple"}).text


# ---- download organizer ---------------------------------------------------------------------------


def make(path: Path, size=10, age_hours=5):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = time.time() - age_hours * 3600
    os.utime(path, (t, t))
    return path


def test_folder_for_and_unique_names(tmp_path):
    folders = {"Documents": [".pdf"], "Images": [".png"]}
    assert folder_for(".PDF", folders) == "Documents" and folder_for(".xyz", folders) is None
    (tmp_path / "a.pdf").write_text("x")
    assert unique_name(tmp_path, "a.pdf", set()).name == "a (2).pdf"
    assert unique_name(tmp_path, "a.pdf", {os.path.normcase(str(tmp_path / "a (2).pdf"))}).name == "a (3).pdf"
    assert unique_name(tmp_path, "new.pdf", set()).name == "new.pdf"


def test_plan_moves_sorts_settled_files_by_type(tmp_path):
    make(tmp_path / "report.pdf")
    make(tmp_path / "photo.JPG")
    make(tmp_path / "setup.exe")
    make(tmp_path / "data.zip")
    make(tmp_path / "unknown.xyz")
    make(tmp_path / "fresh.pdf", age_hours=0.1)  # still being used
    make(tmp_path / "big.iso.crdownload")  # still downloading
    make(tmp_path / ".hidden.pdf")
    make(tmp_path / "~$report.docx")  # an Office lock file
    make(tmp_path / "Documents" / "old.pdf")  # already in a folder: sub-folders are not touched
    moves, left = plan_moves(tmp_path, {"min_age_hours": 2})
    plan = {Path(s).name: Path(d).relative_to(tmp_path).as_posix() for s, d in moves}
    assert plan == {"data.zip": "Archives/data.zip", "photo.JPG": "Images/photo.JPG",
                    "report.pdf": "Documents/report.pdf", "setup.exe": "Installers/setup.exe"}
    assert left == 5  # unknown type, fresh, partial download, hidden, Office lock file


def test_plan_moves_avoids_name_clashes_and_missing_folders(tmp_path):
    make(tmp_path / "a.pdf")
    make(tmp_path / "Documents" / "a.pdf")
    moves, _ = plan_moves(tmp_path, {})
    assert [Path(d).name for _, d in moves] == ["a (2).pdf"]
    assert plan_moves(tmp_path / "nope", {}) == ([], 0)
    custom, _ = plan_moves(tmp_path, {"folders": {"Papers": [".pdf"]}})
    assert Path(custom[0][1]).parent.name == "Papers"


def test_safety_move_dry_run_apply_and_undo(cfg, safety, tmp_path):
    root = tmp_path / "Downloads"
    a, b = make(root / "a.pdf", 100), make(root / "b.png", 50)
    prop = safety.propose_move([(a, root / "Documents" / "a.pdf"), (b, root / "Images" / "b.png"),
                                (root / "ghost.pdf", root / "Documents" / "ghost.pdf")])
    assert prop.status == "proposed" and prop.count == 2 and prop.total_bytes == 150
    assert len(prop.skipped) == 1 and a.exists() and not (root / "Documents").exists()  # a dry run touches nothing
    text = prop.summary()
    assert text.startswith("Dry run: move 2 files (150 B) into folders: Documents (1), Images (1).")
    assert "Nothing is deleted" in text and "a.pdf  ->  Documents" in text
    out = safety.apply(prop.id)
    assert out.ok and out.message == "Moved 2 files into folders. Say 'undo that' to put them back."
    assert (root / "Documents" / "a.pdf").read_bytes() == b"x" * 100 and not a.exists()
    undone = safety.undo()
    assert undone.ok and undone.message == "Put back 2 files." and a.exists() and b.exists()
    assert not (root / "Documents" / "a.pdf").exists()
    assert "Nothing to undo" in safety.undo().message or "undo" in safety.undo().message.lower()


def test_safety_move_never_overwrites_and_handles_changes(cfg, safety, tmp_path):
    root = tmp_path / "Downloads"
    a, b = make(root / "a.pdf"), make(root / "b.pdf")
    prop = safety.propose_move([(a, root / "Documents" / "a.pdf"), (b, root / "Documents" / "b.pdf")])
    make(root / "Documents" / "a.pdf", 3)  # the name was taken after the dry run
    b.unlink()  # and this file disappeared
    out = safety.apply(prop.id)
    assert not out.ok and len(out.failed) == 2 and a.exists()
    assert (root / "Documents" / "a.pdf").read_bytes() == b"xxx"  # the other file was not overwritten
    assert safety.apply(prop.id).message.endswith("already failed.")


def test_safety_move_undo_checks_both_ends(cfg, safety, tmp_path):
    root = tmp_path / "Downloads"
    a, b = make(root / "a.pdf"), make(root / "b.pdf")
    prop = safety.propose_move([(a, root / "Documents" / "a.pdf"), (b, root / "Documents" / "b.pdf")])
    safety.apply(prop.id)
    make(a, 7)  # something new now sits where a.pdf used to be
    (root / "Documents" / "b.pdf").unlink()  # and b.pdf was removed by the user
    undone = safety.undo()
    assert not undone.ok and len(undone.failed) == 2 and a.read_bytes() == b"x" * 7


def test_safety_move_refuses_protected_symlink_and_other_drive(cfg, safety, tmp_path, monkeypatch):
    root = tmp_path / "Downloads"
    a = make(root / "a.pdf")
    cfg["protected_paths"] = [tmp_path / "Vault"]
    safety.guard = type(safety.guard)(cfg, env={}, home=tmp_path / "home")
    assert safety.propose_move([(a, tmp_path / "Vault" / "a.pdf")]).status == "empty"  # not into a protected folder
    assert safety.propose_move([(make(tmp_path / "Vault" / "k.pdf"), root / "k.pdf")]).status == "empty"  # nor out
    assert safety.propose_move([(a, a)]).skipped[0]["reason"].startswith("something with that name")
    assert safety.propose_move([(root / "nope.pdf", root / "x" / "nope.pdf")]).skipped[0]["reason"].startswith("missing")
    assert safety.propose_move([]).summary() == "Nothing to organize."
    other = Path("Z:/Documents/a.pdf") if tmp_path.anchor.lower() != "z:\\" else Path("Y:/Documents/a.pdf")
    assert "different drive" in safety.propose_move([(a, other)]).skipped[0]["reason"]
    cfg["safety"]["max_files_per_apply"] = 1
    assert safety.propose_move([(a, root / "D" / "a.pdf"), (make(root / "b.pdf"), root / "D" / "b.pdf")]
                               ).status == "refused"


def test_assistant_organizes_downloads_end_to_end(cfg, safety, tmp_path):
    root = tmp_path / "Downloads"
    cfg["junk"]["downloads_dir"] = root
    make(root / "invoice.pdf")
    make(root / "photo.png")
    make(root / "notes.xyz")

    class NoLlm:
        def run(self, text, history=None):
            raise AssertionError("no LLM needed")

    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, Clock(), FakeClipboard()))
    a, s = Assistant(cfg, safety, reg, llm=NoLlm()), Session()
    reply = a.handle("organize my downloads", s)
    assert reply.intent == "organize_downloads" and reply.text.startswith("Dry run: move 2 files")
    assert (root / "invoice.pdf").exists()  # nothing moved yet
    assert a.handle("yes, do it", s).text.startswith("Moved 2 files into folders.")
    assert (root / "Documents" / "invoice.pdf").exists() and (root / "Images" / "photo.png").exists()
    assert a.handle("undo that", s).text == "Put back 2 files."
    assert (root / "invoice.pdf").exists() and (root / "notes.xyz").exists()
    for f in list(root.rglob("*.pdf")) + list(root.rglob("*.png")):
        f.unlink()
    assert "already tidy" in a.handle("organize my downloads", s).text


# ---- clipboard history ----------------------------------------------------------------------------


@pytest.mark.parametrize("text,secret", [
    ("hunter2", False), ("a normal sentence with spaces and 123", False), ("https://example.com/path?x=1&y=2", False),
    ("C:\\Users\\akash\\Documents\\file.txt", False), ("invoice_march_2024.pdf", False),
    ("Tr0ub4dor&3xKq", True), ("sk-proj-AbC123xyzAbC123xyz", True), ("ghp_1234567890abcdefghijklmnopqrstuv", True),
    ("correcthorsebatterystaple", False), ("a1b2c3d4e5f6a7b8c9d0e1f2a3", True), ("short", False)])
def test_looks_like_secret(text, secret):
    assert looks_like_secret(text) is secret


OPTS = {"keep_days": 7, "max_items": 5, "max_chars": 100, "skip_secrets": True}


@pytest.fixture
def history(tmp_path):
    clock = Clock()
    return ClipboardHistory(tmp_path / "veda.db", OPTS, clock), clock


def test_history_adds_dedupes_and_orders(history):
    h, clock = history
    assert h.add("first thing") and h.add("second thing")
    assert not h.add("second thing")  # same as the latest: ignored
    assert h.add("first thing")  # copied again: moves to the top, no duplicate row
    assert [r["text"] for r in h.recent()] == ["first thing", "second thing"] and h.count() == 2
    assert not h.add("   ") and not h.add("x" * 101) and not h.add("Tr0ub4dor&3xKq")
    assert [r["text"] for r in h.recent(5, "second")] == ["second thing"] and h.recent(5, "zzz") == []
    assert h.clear() == 2 and h.count() == 0


def test_history_forgets_old_and_excess_items(history):
    h, clock = history
    h.add("old one")
    clock.advance(days=8)
    h.add("new one")
    assert [r["text"] for r in h.recent()] == ["new one"]  # older than keep_days is gone
    for i in range(10):
        h.add(f"item number {i}")
    assert h.count() == 5 and h.recent(1)[0]["text"] == "item number 9"  # max_items keeps the newest


def test_secrets_can_be_allowed(tmp_path):
    h = ClipboardHistory(tmp_path / "veda.db", {**OPTS, "skip_secrets": False}, Clock())
    assert h.add("Tr0ub4dor&3xKq")


def test_monitor_records_changes_and_respects_exclusions(history):
    h, _ = history
    backend = FakeClipboard()
    mon = ClipboardMonitor(h, backend)
    assert mon.tick() is False  # nothing copied yet
    backend.copy("hello clipboard")
    assert mon.tick() is True and mon.tick() is False  # recorded once
    backend.copy("from a password manager", excluded=True)
    assert mon.tick() is False  # apps mark secrets so history tools skip them
    mon.paused = True
    backend.copy("while paused")
    assert mon.tick() is False
    mon.paused = False
    backend.copy(None)  # an image or file was copied: no text
    assert mon.tick() is False
    assert [r["text"] for r in h.recent()] == ["hello clipboard"]


def test_monitor_thread_runs_and_survives_errors(history):
    h, _ = history
    backend = FakeClipboard()
    mon = ClipboardMonitor(h, backend, interval=0.01)
    boom = [True]
    real = backend.get_text

    def flaky():
        if boom[0]:
            boom[0] = False
            raise OSError("clipboard busy")
        return real()

    backend.get_text = flaky
    mon.start()
    mon.start()  # starting twice is harmless
    backend.copy("one")
    backend.copy("two")  # the first read fails, the watcher carries on
    for _ in range(100):
        if h.count():
            break
        time.sleep(0.02)
    mon.stop()
    assert h.count() >= 1


@pytest.mark.parametrize("text,n", [("copy item 3 again", 3), ("put the second one back", 2), ("the 4th item", 4),
                                    ("paste the last thing I copied", 1), ("copy it again", None), ("number 2", 2)])
def test_which_item(text, n):
    assert which_item(text) == n


def test_clipboard_words(cfg, tmp_path):
    clock, backend = Clock(), FakeClipboard()
    prod = Productivity(cfg, clock, backend)
    assert "empty so far" in prod.clipboard_history("")[0]
    for t in ("the wifi code is on the router", "meeting at 5 with the design team", "https://example.com/x"):
        prod.clips.add(t)
    text, rows = prod.clipboard_history("what did I copy")
    lines = text.splitlines()
    assert lines[0] == "Clipboard history (newest first):" and "1. Mon 10:00  https://example.com/x" in lines[1]
    assert len(rows) == 3 and "Say 'copy item 2 again'" in lines[-1]
    assert prod.clipboard_history("find wifi in my clipboard")[0].splitlines()[1].endswith("on the router")
    assert "Nothing in your clipboard history about 'zzz'" in prod.clipboard_history("show clipboard zzz")[0]
    assert prod.clipboard_copy("copy item 2 again")[0].startswith("Copied item 2 back to the clipboard: meeting")
    assert backend.text == "meeting at 5 with the design team"
    assert prod.clipboard_copy("copy item 9 again")[0] == "I only remember 3 copied items."
    backend.fail_set = True
    assert "couldn't reach the clipboard" in prod.clipboard_copy("copy it again")[0]
    assert prod.clipboard_clear()[0] == "Cleared 3 items from your clipboard history."
    assert prod.clipboard_clear()[0] == "Your clipboard history was already empty."
    cfg["clipboard"]["enabled"] = False
    assert "turned off" in prod.clipboard_history("")[0]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows clipboard")
def test_real_windows_clipboard_round_trip():
    from veda.productivity.clip import WinClipboard

    cb = WinClipboard()
    before = cb.get_text()
    try:
        seq = cb.sequence()
        assert cb.set_text("VEDA clipboard test \u00e9\u4e2d") is True
        assert cb.get_text() == "VEDA clipboard test \u00e9\u4e2d" and cb.sequence() != seq
        assert cb.excluded() is False
    finally:
        cb.set_text(before or "")


# ---- screen reading -------------------------------------------------------------------------------


class FakeImage:
    def convert(self, mode):
        assert mode == "RGB"
        return np.zeros((4, 4, 3), dtype=np.uint8)


class FakeOcr:
    def __init__(self, text="Error: file not found\nPress OK", available=True):
        self.text, self.available, self.seen = text, available, None

    def read_array(self, array):
        self.seen = array.shape
        return self.text


def test_read_screen_uses_a_screenshot_in_memory():
    ocr = FakeOcr()
    assert read_screen(ocr, lambda: FakeImage()) == "Error: file not found\nPress OK" and ocr.seen == (4, 4, 3)
    with pytest.raises(RuntimeError, match="not installed"):
        read_screen(FakeOcr(available=False), lambda: FakeImage())


def test_read_screen_tool(cfg, safety, monkeypatch):
    backend = FakeClipboard()
    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, Clock(), backend))
    monkeypatch.setattr("veda.tools.screen.grab_screen", lambda: FakeImage())
    monkeypatch.setattr("veda.rag.extract.Ocr", lambda: FakeOcr())
    out = reg.call("read_screen")
    assert out.text == "Text on your screen:\nError: file not found\nPress OK" and backend.text is None
    assert "(copied to the clipboard)" in reg.call("read_screen", {"to_clipboard": True}).text
    assert backend.text == "Error: file not found\nPress OK"
    monkeypatch.setattr("veda.rag.extract.Ocr", lambda: FakeOcr(text=""))
    reg2 = Registry(cfg, safety, junk_env={}, productivity=reg.prod)
    assert "can't see any text" in reg2.call("read_screen").text
    monkeypatch.setattr("veda.rag.extract.Ocr", lambda: FakeOcr(available=False))
    reg3 = Registry(cfg, safety, junk_env={}, productivity=reg.prod)
    assert "couldn't read the screen: OCR is not installed" in reg3.call("read_screen").text
    monkeypatch.setattr("veda.rag.extract.Ocr", lambda: FakeOcr(text="word " * 300))
    reg4 = Registry(cfg, safety, junk_env={}, productivity=reg.prod)
    assert reg4.call("read_screen").text.endswith("...")


# ---- vault ----------------------------------------------------------------------------------------

FAST = {"n": 2**4, "r": 8, "p": 1}  # real vaults use 2**15; tests need to be quick


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path / "vault.dat", FAST)
    v.create("correct horse battery")
    return v


def test_vault_stores_nothing_in_clear_text(vault):
    vault.set("GitHub", "s3cr3t-token-value", "akash", "work account")
    raw = vault.path.read_text(encoding="utf-8")
    for needle in ("s3cr3t", "akash", "GitHub", "work account"):
        assert needle not in raw


def test_vault_round_trip_and_case_insensitive_names(vault):
    assert vault.set("GitHub", "pw1", "akash") is True and vault.set("github", "pw2") is False  # replaced, not added
    again = Vault(vault.path)
    again.unlock("correct horse battery")
    assert again.names() == ["GitHub"] and again.get("GITHUB")["secret"] == "pw2"
    assert again.delete("github") is True and again.delete("github") is False and again.names() == []
    with pytest.raises(KeyError):
        again.get("nope")


def test_vault_rejects_wrong_passphrase_tampering_and_misuse(vault, tmp_path):
    vault.set("a", "b")
    fresh = Vault(vault.path)
    with pytest.raises(WrongPassphrase):
        fresh.unlock("wrong passphrase!")
    with pytest.raises(VaultError, match="locked"):
        fresh.names()
    doc = vault.path.read_text(encoding="utf-8")
    vault.path.write_text(doc.replace('"data": "', '"data": "AAAA'), encoding="utf-8")
    with pytest.raises(WrongPassphrase):
        Vault(vault.path).unlock("correct horse battery")  # a changed file never decrypts to something else
    vault.path.write_text("not json", encoding="utf-8")
    with pytest.raises(VaultError, match="damaged"):
        Vault(vault.path).unlock("correct horse battery")
    with pytest.raises(VaultMissing):
        Vault(tmp_path / "missing.dat").unlock("whatever you like")
    with pytest.raises(VaultError, match="already exists"):
        vault.create("another passphrase")
    short = Vault(tmp_path / "short.dat", FAST)
    with pytest.raises(VaultError, match="at least"):
        short.create("short")


def test_vault_entries_need_a_name_and_secret_and_passphrase_can_change(vault):
    with pytest.raises(VaultError):
        vault.set("", "x")
    with pytest.raises(VaultError):
        vault.set("name", "")
    vault.set("bank", "1234-pin")
    with pytest.raises(VaultError, match="at least"):
        vault.change_passphrase("tiny")
    vault.change_passphrase("a brand new passphrase")
    with pytest.raises(WrongPassphrase):
        Vault(vault.path).unlock("correct horse battery")
    fresh = Vault(vault.path)
    fresh.unlock("a brand new passphrase")
    assert fresh.get("bank")["secret"] == "1234-pin"
    assert not [p for p in vault.path.parent.iterdir() if p.name.startswith(".vault-")]  # no temp files left


def answers(*values):
    it = iter(values)
    return lambda prompt="": next(it)


def run_vault(cfg, action, name=None, vault=None, ask=(), secrets=(), clipboard=None, out=None, **kw):
    out = out if out is not None else []
    code = main.run_vault(cfg, action, name, vault=vault, ask=answers(*ask), ask_secret=answers(*secrets),
                          clipboard=clipboard, sleep=lambda s: None, out=out.append, **kw)
    return code, out


def test_vault_cli_full_flow(cfg, tmp_path):
    v = Vault(tmp_path / "v.dat", FAST)
    assert run_vault(cfg, "list", vault=v) == (1, ["There is no vault yet. Create one with: python -m veda vault init"])
    assert run_vault(cfg, "init", vault=v, secrets=("a long passphrase", "different one"))[0] == 1
    assert not v.exists()
    code, out = run_vault(cfg, "init", vault=v, secrets=("a long passphrase", "a long passphrase"))
    assert code == 0 and out[0].startswith("Vault created")
    code, out = run_vault(cfg, "add", "github", vault=Vault(v.path, FAST), ask=("akash", "work"),
                          secrets=("a long passphrase", "tok-123"))
    assert (code, out) == (0, ["Saved 'github'."])
    assert run_vault(cfg, "list", vault=Vault(v.path, FAST), secrets=("a long passphrase",)) == (0, ["github"])
    clip = FakeClipboard()
    code, out = run_vault(cfg, "get", "GitHub", vault=Vault(v.path, FAST), secrets=("a long passphrase",), clipboard=clip)
    assert code == 0 and "Username: akash" in out and "Note: work" in out and "cleared in 20 seconds" in out[2]
    assert out[-1] == "Clipboard cleared." and clip.text == "" and not any("tok-123" in line for line in out)
    clip2 = FakeClipboard()  # if something else was copied meanwhile, VEDA does not wipe it

    def sleep_and_copy(_):
        clip2.text = "something else"

    code = main.run_vault(cfg, "get", "github", vault=Vault(v.path, FAST), ask=answers(),
                          ask_secret=answers("a long passphrase"), clipboard=clip2, sleep=sleep_and_copy,
                          out=lambda t: None)
    assert code == 0 and clip2.text == "something else"
    clip3 = FakeClipboard()
    clip3.fail_set = True
    assert "nothing was shown" in run_vault(cfg, "get", "github", vault=Vault(v.path, FAST),
                                            secrets=("a long passphrase",), clipboard=clip3)[1][-1]
    assert run_vault(cfg, "get", "nope", vault=Vault(v.path, FAST), secrets=("a long passphrase",), clipboard=clip)[0] == 1
    assert run_vault(cfg, "get", vault=Vault(v.path, FAST), secrets=("a long passphrase",))[0] == 1
    assert run_vault(cfg, "delete", "github", vault=Vault(v.path, FAST), secrets=("a long passphrase",))[1] == [
        "Deleted 'github'."]
    assert run_vault(cfg, "delete", "github", vault=Vault(v.path, FAST), secrets=("a long passphrase",))[1] == [
        "No entry called 'github'."]
    assert run_vault(cfg, "delete", vault=Vault(v.path, FAST), secrets=("a long passphrase",))[0] == 1
    code, out = run_vault(cfg, "list", vault=Vault(v.path, FAST), secrets=("wrong wrong wrong",))
    assert code == 1 and "wrong passphrase" in out[0]
    assert run_vault(cfg, "passwd", vault=Vault(v.path, FAST),
                     secrets=("a long passphrase", "new passphrase!", "new passphrase!"))[1] == ["Passphrase changed."]
    assert run_vault(cfg, "passwd", vault=Vault(v.path, FAST),
                     secrets=("new passphrase!", "x", "y"))[1] == ["The two passphrases differ. Nothing was changed."]


def test_vault_cli_asks_before_replacing_an_entry(cfg, tmp_path):
    v = Vault(tmp_path / "v.dat", FAST)
    v.create("a long passphrase")
    v.set("bank", "old-pin")
    code, out = run_vault(cfg, "add", "bank", vault=Vault(v.path, FAST), ask=("n",), secrets=("a long passphrase",))
    assert (code, out) == (0, ["Left unchanged."])
    code, out = run_vault(cfg, "add", vault=Vault(v.path, FAST), ask=("bank", "y", "", ""),
                          secrets=("a long passphrase", "new-pin"))
    assert out == ["Saved 'bank'."]
    check = Vault(v.path, FAST)
    check.unlock("a long passphrase")
    assert check.get("bank")["secret"] == "new-pin"


def test_cli_parser_knows_vault():
    args = main.build_parser().parse_args(["vault", "get", "github"])
    assert (args.command, args.action, args.name) == ("vault", "get", "github")


# ---- router, schema, server -----------------------------------------------------------------------


@pytest.mark.parametrize("text,name", [
    ("convert 5 km to miles", "convert_units"), ("what is 20 celsius in fahrenheit", "convert_units"),
    ("how many mb in 2 gb", "convert_units"), ("5 km to miles", "convert_units"),
    ("what is 15 percent of 2400", "calculate"), ("calculate 12*(3+4)", "calculate"), ("12*3", "calculate"),
    ("what is 2 plus 2", "calculate"), ("how much is 5 times 6", "calculate"),
    ("show clipboard history", "clipboard_history"), ("what did I copy", "clipboard_history"),
    ("find in my clipboard the wifi code", "clipboard_history"),
    ("copy item 2 again", "clipboard_copy"), ("put the second one back on the clipboard", "clipboard_copy"),
    ("clear my clipboard history", "clipboard_clear"),
    ("read my screen", "read_screen"), ("what's on my screen", "read_screen"),
    ("organize my downloads", "organize_downloads"), ("sort my downloads folder", "organize_downloads"),
    ("tidy up my downloads", "organize_downloads"),
    # not hijacked
    ("how many files are on my desktop", None), ("what is the capital of France", None), ("what is a transformer", None),
    ("what's eating my disk", "disk_usage"), ("what's my cpu", "system_health"), ("find junk", "find_junk"),
    ("clean junk", "clean_junk"), ("find the invoice from March", "search_files"), ("spent 200 on lunch", "add_expense"),
    ("what is 100 f in c", "convert_units"), ("how is my computer", "system_health"),
])
def test_router_slice_c(text, name):
    intent = route(text)
    assert (intent.name if intent else None) == name


def test_router_screen_copy_flag_and_args():
    assert route("copy the text from my screen").args == {"to_clipboard": True}
    assert route("read my screen").args == {}
    assert route("convert 5 km to miles").args == {"text": "convert 5 km to miles"}


def test_schema_upgrades_from_version_3(tmp_path):
    from veda.db.schema import MIGRATIONS

    path = tmp_path / "veda.db"
    with closing(db.connect(path)) as conn:
        for v in (1, 2, 3):
            conn.executescript(MIGRATIONS[v])
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    assert db.init_db(path) == db.SCHEMA_VERSION == 5
    with closing(db.connect(path)) as conn:
        conn.execute("SELECT id, ts, text, sha FROM clipboard").fetchall()


def test_server_runs_the_clipboard_monitor_only_when_enabled(cfg, safety, monkeypatch):
    class NoLlm:
        def run(self, text, history=None):
            return "ok"

    backend = FakeClipboard()
    prod = Productivity(cfg, Clock(), backend)
    reg = Registry(cfg, safety, junk_env={}, productivity=prod)
    cfg["voice"]["speak"] = False
    app, _ = main.build_server(cfg, voice=False, assistant=Assistant(cfg, safety, reg, llm=NoLlm()))
    assert isinstance(app.state.clipboard, ClipboardMonitor)
    backend.copy("copied while VEDA runs")
    assert app.state.clipboard.tick() is True and prod.clips.recent(1)[0]["text"] == "copied while VEDA runs"
    cfg["clipboard"]["enabled"] = False
    app2, _ = main.build_server(cfg, voice=False, assistant=Assistant(cfg, safety, reg, llm=NoLlm()))
    assert app2.state.clipboard is None


def test_assistant_end_to_end_slice_c(cfg, safety):
    class NoLlm:
        def run(self, text, history=None):
            raise AssertionError("no LLM needed")

    backend = FakeClipboard()
    prod = Productivity(cfg, Clock(), backend)
    reg = Registry(cfg, safety, junk_env={}, productivity=prod)
    a, s = Assistant(cfg, safety, reg, llm=NoLlm()), Session()
    prod.clips.add("the wifi code is on the router")
    assert a.handle("what is 15 percent of 2400", s).text == "what is 15 percent of 2400 = 360"
    assert a.handle("convert 2 gb to mb", s).text == "2 gb is 2,048 mb."
    assert "wifi code" in a.handle("what did I copy", s).text
    assert a.handle("copy item 1 again", s).text.startswith("Copied item 1 back to the clipboard")
    assert a.handle("clear my clipboard history", s).text.startswith("Cleared 1 item")


def test_vault_info_in_chat_never_handles_secrets(cfg, safety):
    reg = Registry(cfg, safety, junk_env={}, productivity=Productivity(cfg, Clock(), FakeClipboard()))
    a, s = Assistant(cfg, safety, reg, llm=None), Session()
    reply = a.handle("save my github password in the vault", s)
    assert reply.intent == "vault_info" and "python -m veda vault" in reply.text and "never" in reply.text.lower()
