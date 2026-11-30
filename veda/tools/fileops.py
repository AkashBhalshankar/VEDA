"""Files and applications by voice: read, open, create, edit, copy, move, rename and delete files; list and close apps.

How it stays safe while doing what you say:
- reading, opening and listing happen at once, but never inside system, AppData, key or secret locations;
- creating a NEW file or folder and copying happen at once (they never overwrite) and can be undone;
- editing an existing file, moving, renaming and deleting show a dry run and wait for your "yes" (and can be undone;
  deleted files go to the Recycle Bin, edited files keep a backup copy);
- Windows, Program Files and the folders in `protected_paths` are never changed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from veda.rag.extract import extract
from veda.safety.protected import process_denied
from veda.web import llm as local_llm

PLACES = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "pictures": "Pictures",
          "photos": "Pictures", "music": "Music", "videos": "Videos"}
PLACE_WORDS = re.compile(r"\b(" + "|".join(PLACES) + r")\b(?:\s+(?:folder|directory))?|\b[A-Za-z]:?\s+drive\b", re.I)
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", "appdata", "$recycle.bin", "windows", "site-packages"}  # noqa: E501
NO_READ_PARTS = {"appdata", ".ssh", ".aws", ".gnupg", ".kube", "system32", "winsxs"}
NO_READ_NAMES = re.compile(r"^(\.env.*|id_rsa.*|id_ed25519.*|.*\.(pem|key|pfx|kdbx|p12|ovpn)|veda\.db.*|.*vault.*)$", re.I)  # noqa: E501
FILLER = re.compile(
    r"\b(please|can you|could you|would you|veda|hey|open|read|show|me|summari[sz]e|summary|explain|what'?s|what is|in|on|at|to|"  # noqa: E501
    r"the|my|a|an|file|files|document|doc|called|named|name|folder|directory|from|of|for|and|then|it|this|that|"
    r"copy|move|rename|delete|remove|trash|erase|create|make|new|write|save|add|append|into|inside|text|with|saying|"
    r"says|containing|about|out|loud|aloud|contents?)\b", re.I)
EXT_RE = re.compile(r"[\w][\w\-.]*\.(?:pdf|docx?|xlsx?|pptx?|txt|md|csv|json|py|js|html?|png|jpe?g|gif|mp3|mp4|mkv|zip|log|yaml|yml)\b", re.I)  # a file name (no spaces)  # noqa: E501
NAMED_EXT_RE = re.compile(r"(?:called|named)\s+([\w\-. ]+?\.(?:pdf|docx?|xlsx?|pptx?|txt|md|csv|json|py|js|html?|png|jpe?g|gif|mp3|mp4|mkv|zip|log|yaml|yml))\b", re.I)  # "called my file.txt"  # noqa: E501
PROCS = {"chrome": ["chrome.exe"], "edge": ["msedge.exe"], "browser": ["msedge.exe", "chrome.exe", "firefox.exe"],
         "firefox": ["firefox.exe"], "notepad": ["notepad.exe"], "calculator": ["CalculatorApp.exe", "calc.exe"],
         "paint": ["mspaint.exe"], "camera": ["WindowsCamera.exe"], "vs code": ["Code.exe"], "spotify": ["Spotify.exe"],
         "vlc": ["vlc.exe"], "word": ["WINWORD.EXE"], "excel": ["EXCEL.EXE"], "powerpoint": ["POWERPNT.EXE"],
         "teams": ["ms-teams.exe", "Teams.exe"], "zoom": ["Zoom.exe"], "whatsapp": ["WhatsApp.exe"],
         "discord": ["Discord.exe"], "slack": ["slack.exe"], "telegram": ["Telegram.exe"], "terminal": ["WindowsTerminal.exe"],  # noqa: E501
         "snipping tool": ["SnippingTool.exe"], "task manager": ["Taskmgr.exe"]}
PROC_RE = r"\b(" + "|".join(re.escape(n) for n in sorted(PROCS, key=len, reverse=True)) + r")\b"


def clean_name(text: str) -> str:
    """The file words left after the command words are taken out: 'read my tax return pdf' -> 'tax return pdf'."""
    return re.sub(r"\s+", " ", FILLER.sub(" ", text or "")).strip(" .,:;?!'\"")


class FileActions:
    def __init__(self, cfg: dict, safety: Any, home: Path | None = None, asker: Callable[..., str | None] | None = None,
                 opener: Callable[[str], Any] | None = None, runner: Callable[..., Any] = subprocess.run):
        self.cfg, self.safety = cfg, safety
        self.home = Path(home or Path.home())
        self.ask = asker or (lambda system, user, **kw: local_llm.chat(cfg, system, user, **kw))
        self.opener = opener or os.startfile  # type: ignore[attr-defined]
        self.run = runner
        self.backups = Path(cfg["paths"]["data_dir"]) / "backups"
        for op, (apply, undo) in {"file_create": (self._apply_create, self._undo_trash_path),
                                  "folder_create": (self._apply_mkdir, self._undo_mkdir),
                                  "file_copy": (self._apply_copy, self._undo_trash_path),
                                  "file_write": (self._apply_write, self._undo_write)}.items():
            safety.register_task(op, apply, undo)

    # ---- where things are ----
    def roots(self) -> list[Path]:
        names = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
        found = [self.home / n for n in names] + [Path(p) for p in (self.cfg.get("rag") or {}).get("roots", [])]
        out: list[Path] = []
        for p in found:
            if p.is_dir() and p not in out:
                out.append(p)
        return out

    def place(self, text: str) -> Path | None:
        """A folder named in the sentence: a path, 'D drive', 'the desktop', 'my downloads'..."""
        m = re.search(r"\"([^\"]+)\"|([A-Za-z]:\\[^\s\"'?,]*)", text or "")
        if m:
            return Path(next(g for g in m.groups() if g))
        m = re.search(r"\b([A-Za-z]):?\s+drive\b", text or "", re.I)
        if m:
            return Path(m.group(1).upper() + ":\\")
        for word, folder in PLACES.items():
            if re.search(rf"\b{word}\b", (text or "").lower()):
                return self.home / folder
        return None

    def find(self, query: str, limit: int = 5) -> list[Path]:
        """Files whose names match the words in `query` (best first), searched in your usual folders."""
        words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1]
        if not words:
            return []
        scored: list[tuple[float, float, Path]] = []
        seen = 0
        for root in self.roots():
            base = len(root.parts)
            for dirpath, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and len(Path(dirpath, d).parts) - base < 5]
                for f in files:
                    seen += 1
                    if seen > 60000:
                        break
                    stem = re.findall(r"[a-z0-9]+", f.lower())
                    hit = sum(1 for w in words if any(w == s or (len(w) > 3 and w in s) for s in stem))
                    if hit == len(words) or (hit and hit >= max(1, len(words) - 1) and len(words) > 2):
                        p = Path(dirpath, f)
                        try:
                            scored.append((hit / len(words), p.stat().st_mtime, p))
                        except OSError:
                            pass
        scored.sort(key=lambda t: (-t[0], -t[1]))
        return [p for _, _, p in scored[:limit]]

    def resolve(self, text: str) -> tuple[Path | None, str]:
        """The file (or folder) a sentence means. Returns (path, '') or (None, why-not)."""
        m = re.search(r"\"([^\"]+)\"|([A-Za-z]:\\[^\"'?,]*?\.\w{1,5})(?=\s|$|[?.!,])|([A-Za-z]:\\[^\s\"'?,]+)", text or "")  # noqa: E501
        if m:
            p = Path(next(g for g in m.groups() if g))
            return (p, "") if p.exists() else (None, f"I can't find {p}.")
        folder_only = re.search(r"\b(folder|directory)\b", text or "", re.I) and not EXT_RE.search(text or "")
        place = self.place(text)
        query = clean_name(PLACE_WORDS.sub(" ", text or ""))
        if folder_only and not query and place and place.is_dir():
            return place, ""
        if folder_only and query:
            for root in [*([place] if place else []), *self.roots()]:
                for hit in root.glob("*"):
                    if hit.is_dir() and query.lower() in hit.name.lower():
                        return hit, ""
        em = EXT_RE.search(text or "")
        if em:
            query = em.group(0)
        hits = self.find(query) if query else []
        if place and hits:
            inside = [h for h in hits if place in h.parents]
            hits = inside or hits
        if not hits:
            return None, f"I couldn't find a file called {query or 'that'}."
        return hits[0], ""

    # ---- safety around reading ----
    def readable(self, path: Path) -> str | None:
        try:
            rel = path.relative_to(self.home).parts  # only what is below your home folder counts (AppData, .ssh, ...)
        except ValueError:
            rel = path.parts
        parts = {p.lower() for p in rel}
        if parts & NO_READ_PARTS or NO_READ_NAMES.match(path.name):
            return "that is a private or system file, so I keep out of it"
        sys_dirs = [os.environ.get(k) for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)")]
        if any(d and str(path).lower().startswith(d.lower()) for d in sys_dirs):
            return "that is inside Windows or Program Files"
        return None

    # ---- reading and opening ----
    def read_file(self, text: str) -> tuple[str, dict | None]:
        path, why = self.resolve(text)
        if path is None:
            return why, None
        if path.is_dir():
            return self.list_folder(text)
        if (why := self.readable(path)):
            return f"I won't open {path.name}: {why}.", None
        got = extract(path, self.cfg.get("rag") or {})
        if not got.text:
            return f"I couldn't read text from {path.name} ({got.reason or 'no text'}). I can open it instead.", {"path": str(path)}  # noqa: E501
        body = got.text.strip()
        data = {"path": str(path), "name": path.name, "chars": len(body)}
        if re.search(r"\b(summari[sz]e|summary|explain|what'?s in|what is in|tell me about|about)\b", text or "", re.I):
            said = self.ask("You summarise documents for a spoken assistant. Answer in at most 3 short sentences, plain words, "  # noqa: E501
                            "no lists, using only the document.", f"Document {path.name}:\n{body[:6000]}", num_predict=200)  # noqa: E501
            if said:
                return said, data
        head = re.sub(r"\s+", " ", body[:700])
        return f"{path.name}: {head}{'...' if len(body) > 700 else ''}", data

    def open_path(self, text: str) -> tuple[str, dict | None]:
        path, why = self.resolve(text)
        if path is None:
            return why, None
        if (why := self.readable(path)):
            return f"I won't open {path.name}: {why}.", None
        try:
            self.opener(str(path))
        except OSError as exc:
            return f"I couldn't open {path.name}: {exc}", None
        return f"Opening {path.name}.", {"path": str(path), "name": path.name}

    def list_folder(self, text: str) -> tuple[str, dict | None]:
        path = self.place(text) or (self.resolve(text)[0])
        if path is None or not path.is_dir():
            return "Which folder? Say for example 'what's in my downloads folder'.", None
        if (why := self.readable(path)):
            return f"I keep out of that folder: {why}.", None
        try:
            entries = sorted(path.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError as exc:
            return f"I couldn't read {path}: {exc.strerror or exc}", None
        files = [{"path": str(e), "size": e.stat().st_size if e.is_file() else 0, "folder": e.is_dir()} for e in entries[:12]]  # noqa: E501
        names = ", ".join(e.name for e in entries[:5])
        label = path.name or str(path)
        said = f"{label} has {len(entries)} items. Newest: {names}." if entries else f"{label} is empty."
        return said, {"path": str(path), "files": files, "count": len(entries)}

    # ---- creating (new things only: happens at once, can be undone) ----
    def _now(self, op: str, label: str, detail: dict) -> tuple[str, dict | None]:
        prop = self.safety.propose_task(op, label, detail)
        if prop.status != "proposed":
            return "I couldn't set that up: " + "; ".join(s.get("reason", "") for s in prop.skipped), None
        out = self.safety.apply(prop.id)
        return out.message, {"action_id": prop.id, **detail}

    def create_file(self, text: str) -> tuple[str, dict | None]:
        folder = self.place(re.sub(r"\b(saying|says|with|containing)\b.*$", "", text or "", flags=re.I)) or (self.home / "Documents")  # noqa: E501
        content = ""
        m = re.search(r"\b(?:saying|says|that says|containing|with the text|with content|with)\b[\s:,]+(.+)$", text or "", re.I | re.S)  # noqa: E501
        if m:
            content = m.group(1).strip().strip("\"'")
        m = NAMED_EXT_RE.search(text or "")
        if m:
            name = m.group(1).strip()
        elif EXT_RE.search(text or ""):
            name = EXT_RE.search(text or "").group(0).strip()
        else:
            base = clean_name(re.sub(r"\b(saying|says|containing|with)\b.*$", "", PLACE_WORDS.sub(" ", text or ""), flags=re.I))  # noqa: E501
            name = (re.sub(r"[^\w\- ]+", "", base).strip().replace(" ", "_") or "note") + ".txt"
        path = folder / name
        if path.exists():
            return f"{name} already exists in {folder.name}. I never overwrite on create: say 'add to {name}' instead.", None  # noqa: E501
        return self._now("file_create", f"create {name} in {folder.name}", {"path": str(path), "content": content})

    def create_folder(self, text: str) -> tuple[str, dict | None]:
        parent = self.place(text) or (self.home / "Documents")
        base = clean_name(PLACE_WORDS.sub(" ", text or ""))
        name = re.sub(r"[^\w\- ]+", "", base).strip()
        if not name:
            return "What should the folder be called?", None
        path = parent / name
        if path.exists():
            return f"There is already a folder called {name} in {parent.name}.", {"path": str(path)}
        return self._now("folder_create", f"create folder {name} in {parent.name}", {"path": str(path)})

    def copy_file(self, text: str) -> tuple[str, dict | None]:
        parts = re.split(r"\bto\b", text or "", maxsplit=1, flags=re.I)
        src, why = self.resolve(parts[0])
        if src is None or not src.is_file():
            return why or "I can only copy files.", None
        folder = self.place(parts[1]) if len(parts) > 1 else None
        if folder is None:
            return "Copy it where? For example 'to the desktop'.", None
        dest = folder / src.name
        n = 1
        while dest.exists():
            n += 1
            dest = folder / f"{src.stem} ({n}){src.suffix}"
        return self._now("file_copy", f"copy {src.name} to {folder.name}", {"src": str(src), "path": str(dest)})

    # ---- changing what exists (asks first) ----
    def edit_file(self, text: str) -> tuple[str, dict | None, Any]:
        """'add buy milk to shopping.txt' (append) or 'replace the text in notes.txt with ...' (overwrite)."""
        quoted = re.search(r"\"([^\"]+)\"|'([^']+)'", text or "")
        overwrite = bool(re.search(r"\b(replace|overwrite)\b", text or "", re.I))
        content = ""
        if quoted:
            content = next(g for g in quoted.groups() if g)
            target = text.replace(quoted.group(0), " ")
        else:
            m = re.search(r"\b(?:add|append|write|put|type)\b\s+(.+?)\s+\b(?:to|into|in|at the end of)\b\s+(.+)$", text or "", re.I | re.S)  # noqa: E501
            m2 = re.search(r"\b(?:replace|overwrite)\b\s+(?:the\s+)?(?:text|content|contents)?\s*(?:in|of)\s+(.+?)\s+with\s+(.+)$",  # noqa: E501
                           text or "", re.I | re.S)
            if m2:
                target, content = m2.group(1), m2.group(2).strip()
            elif m:
                content, target = m.group(1).strip(), m.group(2)
            else:
                return "Tell me what to add and to which file, for example: add buy milk to shopping.txt.", None, None
        path, why = self.resolve(target)
        if path is None or not path.is_file():
            return why or "I can only edit files.", None, None
        if (why := self.safety.guard.check(path)):
            return f"I won't change {path.name}: {why}.", None, None
        if (why := self.readable(path)):
            return f"I won't change {path.name}: {why}.", None, None
        mode = "overwrite" if overwrite else "append"
        prop = self.safety.propose_task("file_write", f"{'replace the text in' if overwrite else 'add to'} {path.name}",
                                        {"path": str(path), "content": content, "mode": mode},
                                        preview=[f"{mode}: {content[:120]}"])
        return prop.summary(), {"path": str(path)}, prop

    def move_file(self, text: str) -> tuple[str, dict | None, Any]:
        parts = re.split(r"\bto\b|\binto\b", text or "", maxsplit=1, flags=re.I)
        src, why = self.resolve(parts[0])
        if src is None or not src.is_file():
            return why or "I can only move files.", None, None
        folder = self.place(parts[1]) if len(parts) > 1 else None
        if folder is None:
            sub = clean_name(parts[1]) if len(parts) > 1 else ""
            folder = (src.parent / sub) if sub else None
        if folder is None:
            return "Move it where? For example 'to the documents folder'.", None, None
        prop = self.safety.propose_move([(src, folder / src.name)], reason=f"move {src.name} to {folder.name}")
        return prop.summary(), {"path": str(src)}, prop

    def rename_file(self, text: str) -> tuple[str, dict | None, Any]:
        parts = re.split(r"\bto\b|\bas\b", text or "", maxsplit=1, flags=re.I)
        src, why = self.resolve(parts[0])
        if src is None or not src.is_file() or len(parts) < 2:
            return why or "Say it like: rename report.pdf to final report.", None, None
        new = re.sub(r"[^\w\-. ]+", "", parts[1]).strip(" .")
        if not new:
            return "What should the new name be?", None, None
        if "." not in new:
            new += src.suffix
        prop = self.safety.propose_move([(src, src.parent / new)], reason=f"rename {src.name} to {new}")
        return prop.summary(), {"path": str(src)}, prop

    def delete_file(self, text: str) -> tuple[str, dict | None, Any]:
        path, why = self.resolve(text)
        if path is None or not path.is_file():
            return why or "I can only delete files, and I'd show you first.", None, None
        prop = self.safety.propose_trash([path], reason=f"delete {path.name} (Recycle Bin)")
        return prop.summary(), {"path": str(path)}, prop

    # ---- the apply / undo halves ----
    def _apply_create(self, d: dict) -> tuple[bool, str, dict | None]:
        path = Path(d["path"])
        if why := self.safety.guard.check(path.parent):
            return False, f"{path.parent} is protected ({why})", None
        if path.exists():
            return False, f"{path.name} already exists", None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(d.get("content", ""), encoding="utf-8")
        return True, f"Created {path.name} in {path.parent.name}.", {"path": str(path)}

    def _apply_mkdir(self, d: dict) -> tuple[bool, str, dict | None]:
        path = Path(d["path"])
        if why := self.safety.guard.check(path.parent):
            return False, f"{path.parent} is protected ({why})", None
        path.mkdir(parents=True, exist_ok=False)
        return True, f"Created the folder {path.name} in {path.parent.name}.", {"path": str(path)}

    def _apply_copy(self, d: dict) -> tuple[bool, str, dict | None]:
        src, dest = Path(d["src"]), Path(d["path"])
        if why := self.safety.guard.check(dest.parent):
            return False, f"{dest.parent} is protected ({why})", None
        if dest.exists() or not src.is_file():
            return False, "the file moved or the name is taken", None
        shutil.copy2(src, dest)
        return True, f"Copied {src.name} to {dest.parent.name}.", {"path": str(dest)}

    def _apply_write(self, d: dict) -> tuple[bool, str, dict | None]:
        path = Path(d["path"])
        if not path.is_file():
            return False, f"{path.name} is gone", None
        if why := self.safety.guard.check(path):
            return False, f"{path.name} is protected ({why})", None
        self.backups.mkdir(parents=True, exist_ok=True)
        backup = self.backups / f"{time.strftime('%Y%m%d-%H%M%S')}-{path.name}"
        shutil.copy2(path, backup)
        old = path.read_text(encoding="utf-8", errors="replace")
        if d.get("mode") == "overwrite":
            path.write_text(d["content"], encoding="utf-8")
        else:
            sep = "" if old.endswith("\n") or not old else "\n"
            path.write_text(old + sep + d["content"] + "\n", encoding="utf-8")
        return True, f"Updated {path.name}. The old version is kept for undo.", {"path": str(path), "backup": str(backup)}  # noqa: E501

    def _undo_trash_path(self, u: dict) -> str:
        import send2trash

        send2trash.send2trash(u["path"])
        return f"Removed {Path(u['path']).name} (it is in the Recycle Bin)."

    def _undo_mkdir(self, u: dict) -> str:
        Path(u["path"]).rmdir()  # only if still empty: nothing of yours is deleted
        return f"Removed the empty folder {Path(u['path']).name}."

    def _undo_write(self, u: dict) -> str:
        shutil.copy2(u["backup"], u["path"])
        return f"Restored the earlier version of {Path(u['path']).name}."

    # ---- applications ----
    def running_apps(self, _text: str = "") -> tuple[str, dict | None]:
        script = "Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty ProcessName -Unique"
        try:
            out = self.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=15)
            names = sorted({n.strip() for n in out.stdout.splitlines() if n.strip()}, key=str.lower)
        except (OSError, subprocess.SubprocessError):
            return "I couldn't list the open apps right now.", None
        if not names:
            return "No app windows are open.", {"apps": []}
        return f"{len(names)} apps are open: {', '.join(names[:10])}{'...' if len(names) > 10 else ''}.", {"apps": names}  # noqa: E501

    def installed_apps(self, _text: str = "") -> tuple[str, dict | None]:
        try:
            import winreg
        except ImportError:
            return "Listing installed programs works on Windows only.", None
        names: set[str] = set()
        keys = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")]
        for hive, sub in keys:
            try:
                with winreg.OpenKey(hive, sub) as k:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            with winreg.OpenKey(k, winreg.EnumKey(k, i)) as app:
                                name = winreg.QueryValueEx(app, "DisplayName")[0]
                                if name and not re.search(r"update|redistributable|runtime|^kb\d", name, re.I):
                                    names.add(name.strip())
                        except OSError:
                            continue
            except OSError:
                continue
        apps = sorted(names, key=str.lower)
        return f"You have {len(apps)} programs installed. A few: {', '.join(apps[:8])}.", {"apps": apps}

    def close_app(self, text: str) -> tuple[str, dict | None]:
        """Ask an app to close politely (like pressing its X); it still asks to save your work."""
        low = (text or "").lower()
        m = re.search(PROC_RE, low)
        wanted = PROCS[m.group(1)] if m else []
        said = m.group(1) if m else ""
        if not wanted:
            word = clean_name(re.sub(r"\b(close|quit|exit|stop|shut|down|app|application|program|window)\b", " ", low))
            if len(word) < 3:
                return "Which app should I close?", None
            wanted, said = [word + ".exe"], word
        try:
            import psutil

            running = {p.info["name"]: p.info["pid"] for p in psutil.process_iter(["name", "pid"]) if p.info["name"]}
        except Exception:  # psutil missing or access trouble
            running = {}
        targets = [n for n in running if any(n.lower() == w.lower() or (m is None and said in n.lower()) for w in wanted)]  # noqa: E501
        if not targets:
            return f"I don't see {said} running.", None
        closed = []
        for name in sorted(set(targets)):
            if process_denied(name, running[name], self.cfg):
                continue
            self.run(["taskkill", "/IM", name], capture_output=True, text=True, timeout=15)  # no /F: a polite close
            closed.append(name)
        if not closed:
            return f"{said} is a protected system program, so I leave it alone.", None
        return f"Asked {said} to close. If it has unsaved work it will ask you first.", {"closed": closed}
