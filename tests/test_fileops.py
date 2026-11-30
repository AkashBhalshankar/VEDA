"""Files and apps by voice: read, open, create, edit, copy, move, rename, delete, close (temporary folders only)."""


import pytest

from veda.agent.router import route
from veda.tools.fileops import FileActions, clean_name


@pytest.fixture
def fx(cfg, safety, tmp_path):
    from veda import db
    db.init_db(cfg["paths"]["db_file"])
    home = tmp_path / "me"
    for d in ("Desktop", "Documents", "Downloads"):
        (home / d).mkdir(parents=True)
    cfg["paths"]["data_dir"] = tmp_path / "data"
    cfg["rag"]["roots"] = []
    opened, ran = [], []
    fa = FileActions(cfg, safety, home=home, asker=lambda system, user, **kw: "It is a short test document.",
                     opener=opened.append, runner=lambda *a, **k: ran.append(a[0]) or type("R", (), {"stdout": ""})())
    fa.opened, fa.ran = opened, ran
    return fa, home, safety


def test_clean_name():
    assert clean_name("read my tax return pdf") == "tax return pdf"
    assert clean_name("please open the report.pdf") == "report.pdf"


def test_read_open_and_list(fx):
    fa, home, _ = fx
    (home / "Documents" / "meeting notes.txt").write_text("We agreed to ship on Friday.", encoding="utf-8")
    text, data = fa.read_file("read the file meeting notes")
    assert "We agreed to ship on Friday." in text and data["name"] == "meeting notes.txt"
    text, _ = fa.read_file("summarize the meeting notes file")
    assert text == "It is a short test document."
    text, data = fa.open_path("open meeting notes.txt")
    assert fa.opened == [str(home / "Documents" / "meeting notes.txt")] and text == "Opening meeting notes.txt."
    (home / "Downloads" / "a.zip").write_bytes(b"x" * 10)
    text, data = fa.list_folder("what's in my downloads folder")
    assert "Downloads has 1 items" in text and data["files"][0]["path"].endswith("a.zip")
    assert "couldn't find" in fa.read_file("read the file missing report")[0]


def test_private_files_are_never_read_or_opened(fx):
    fa, home, _ = fx
    (home / "Documents" / ".env").write_text("TOKEN=secret", encoding="utf-8")
    (home / "AppData" / "Roaming").mkdir(parents=True)
    (home / "AppData" / "Roaming" / "passwords.txt").write_text("hunter2", encoding="utf-8")
    assert "private or system" in fa.read_file(f'read the file "{home / "Documents" / ".env"}"')[0]
    assert "private or system" in fa.open_path(f'open "{home / "AppData" / "Roaming" / "passwords.txt"}"')[0]
    assert fa.opened == []


def test_create_file_and_folder_at_once_and_undo(fx):
    fa, home, safety = fx
    text, data = fa.create_file("create a file called todo.txt on the desktop saying buy milk and eggs")
    f = home / "Desktop" / "todo.txt"
    assert text.startswith("Created todo.txt in Desktop.") and f.read_text(encoding="utf-8") == "buy milk and eggs"
    assert "already exists" in fa.create_file("create a file called todo.txt on the desktop")[0]
    text, _ = fa.create_folder("make a new folder called Projects in documents")
    assert (home / "Documents" / "Projects").is_dir() and "Created the folder Projects" in text
    assert "undone" in safety.undo().message.lower() or not (home / "Documents" / "Projects").exists()
    assert not (home / "Documents" / "Projects").exists()  # the undo removed the (empty) folder
    assert f.exists()


def test_a_name_without_extension_becomes_a_text_file(fx):
    fa, home, _ = fx
    fa.create_file("write a text file called shopping list with milk")
    assert (home / "Documents" / "shopping_list.txt").read_text(encoding="utf-8") == "milk"


def test_copy_never_overwrites(fx):
    fa, home, _ = fx
    (home / "Documents" / "report.pdf").write_bytes(b"pdf")
    text, _ = fa.copy_file("copy report.pdf to the desktop")
    assert (home / "Desktop" / "report.pdf").exists() and "Copied report.pdf" in text
    fa.copy_file("copy report.pdf to the desktop")
    assert (home / "Desktop" / "report (2).pdf").exists() and (home / "Documents" / "report.pdf").exists()


def test_edit_needs_approval_keeps_a_backup_and_undoes(fx):
    fa, home, safety = fx
    f = home / "Documents" / "shopping.txt"
    f.write_text("milk\n", encoding="utf-8")
    text, data, prop = fa.edit_file("add eggs to shopping.txt")
    assert prop.status == "proposed" and f.read_text(encoding="utf-8") == "milk\n"  # nothing changed yet
    assert "add to shopping.txt" in text
    out = safety.apply(prop.id)
    assert f.read_text(encoding="utf-8") == "milk\neggs\n" and "Updated shopping.txt" in out.message
    safety.undo()
    assert f.read_text(encoding="utf-8") == "milk\n"  # the earlier version is back
    _, _, prop = fa.edit_file("replace the text in shopping.txt with tea")
    safety.apply(prop.id)
    assert f.read_text(encoding="utf-8") == "tea"


def test_move_rename_delete_ask_first(fx):
    fa, home, safety = fx
    src = home / "Downloads" / "invoice.pdf"
    src.write_bytes(b"x")
    _, _, prop = fa.move_file("move invoice.pdf to documents")
    assert prop.status == "proposed" and src.exists()
    safety.apply(prop.id)
    moved = home / "Documents" / "invoice.pdf"
    assert moved.exists() and not src.exists()
    _, _, prop = fa.rename_file("rename invoice.pdf to march invoice")
    safety.apply(prop.id)
    assert (home / "Documents" / "march invoice.pdf").exists()
    _, _, prop = fa.delete_file("delete the file march invoice.pdf")
    assert prop.status == "proposed" and (home / "Documents" / "march invoice.pdf").exists()


def test_protected_places_are_refused(fx, monkeypatch, tmp_path):
    fa, home, safety = fx
    windows = tmp_path / "Windows"
    windows.mkdir()
    (windows / "x.txt").write_text("hi", encoding="utf-8")
    monkeypatch.setenv("SystemRoot", str(windows))
    from veda.safety import PathGuard
    safety.guard = PathGuard(fa.cfg)
    text, data, prop = fa.edit_file(f'add "evil" to "{windows / "x.txt"}"')
    assert prop is None and "won't change" in text


def test_close_app_is_polite_and_skips_protected(fx, monkeypatch):
    fa, _, _ = fx
    import psutil

    class P:
        def __init__(self, name, pid):
            self.info = {"name": name, "pid": pid}
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: [P("chrome.exe", 11), P("explorer.exe", 5)])
    text, data = fa.close_app("close chrome")
    assert data == {"closed": ["chrome.exe"]} and fa.ran[-1] == ["taskkill", "/IM", "chrome.exe"]  # no /F
    assert "don't see" in fa.close_app("close spotify")[0]
    text, _ = fa.close_app("close explorer")
    assert "protected" in text or "don't see" in text


@pytest.mark.parametrize("text,intent", [
    ("read my resume pdf", "file_read"), ("open the report.pdf", "file_open"), ("open my downloads folder", "file_open"),
    ("create a file called todo.txt on the desktop saying buy milk", "file_create"),
    ("make a new folder called projects on the desktop", "folder_create"), ("copy report.pdf to the desktop", "file_copy"),
    ("add buy eggs to shopping.txt", "file_edit"), ("rename report.pdf to final report", "file_rename"),
    ("move invoice.pdf to documents", "file_move"), ("delete the file old.txt", "file_delete"),
    ("close chrome", "app_close"), ("what apps are open", "apps_running"), ("what programs are installed", "apps_installed"),
    ("what's in my downloads folder", "file_list"), ("open settings", "open_app"), ("find the invoice from March", "search_files"),
    ("kill process notepad", "kill_process"),
])
def test_phrases(text, intent):
    assert route(text).name == intent
