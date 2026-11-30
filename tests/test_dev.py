"""Phase 7: developer mode - projects, git checkpoints, tests, error explanations, docs, model manager."""
# covers: F1, F2, F3, F4, P1

import subprocess
import sys
from pathlib import Path

import pytest

from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.dev import docs, explain, models
from veda.dev.actions import DevActions
from veda.dev.git import GitError, Repo, run_git
from veda.dev.projects import ProjectStore, detect, open_in_vscode, stack_text
from veda.dev.runner import RunResult, allowed, failing_tests, run_command, summarize_tests

# ---- helpers -----------------------------------------------------------------------------------


def sh(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def init_repo(path: Path, files: dict[str, str] | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    sh(path, "init", "-q", "-b", "main")
    sh(path, "config", "user.name", "Tester")
    sh(path, "config", "user.email", "t@example.com")
    sh(path, "config", "commit.gpgsign", "false")
    for name, text in (files or {"a.txt": "one\n"}).items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text, encoding="utf-8")
    sh(path, "add", "-A")
    sh(path, "commit", "-q", "-m", "first")
    return path


@pytest.fixture
def repo_dir(tmp_path):
    return init_repo(tmp_path / "myproj", {"a.txt": "one\n", "b.txt": "two\n", "src/app.py": "print(1)\n"})


class FakeRunner:
    def __init__(self, result=None):
        self.result, self.calls = result or RunResult(0, "== 5 passed in 0.5s ==", 1.0), []

    def __call__(self, cmd, cwd, timeout=600):
        self.calls.append((cmd, Path(cwd), timeout))
        return self.result


# ---- projects --------------------------------------------------------------------------------------


def test_detect_python_node_java_rust(tmp_path):
    py = tmp_path / "py"
    py.mkdir()
    (py / "requirements.txt").write_text("fastapi==0.1\npytest\nlangchain-core\nnumpy\n")
    (py / "tests").mkdir()
    (py / "pkg").mkdir()
    (py / "pkg" / "__main__.py").write_text("")
    info = detect(py)
    assert info["languages"] == ["Python"] and {"FastAPI", "pytest", "NumPy", "LangChain"} <= set(info["libs"])
    assert info["test_cmd"][-3:] == ["-m", "pytest", "-q"] and info["run_hint"] == "python -m pkg"
    assert stack_text(info).startswith("Python, ")

    node = tmp_path / "node"
    node.mkdir()
    (node / "package.json").write_text('{"description": "A UI", "scripts": {"test": "vitest", "dev": "vite"}, '
                                       '"dependencies": {"react": "^19"}, "devDependencies": {"vite": "^6"}}')
    info = detect(node)
    assert info["test_cmd"] == ["npm", "test"] and info["description"] == "A UI" and "React" in info["libs"]
    assert info["run_hint"] == "npm run dev"

    mvn = tmp_path / "mvn"
    mvn.mkdir()
    (mvn / "pom.xml").write_text("<project><parent>spring-boot-starter-parent</parent></project>")
    assert detect(mvn)["test_cmd"] == ["mvn", "-q", "test"] and "Spring Boot" in detect(mvn)["libs"]

    rust = tmp_path / "rs"
    rust.mkdir()
    (rust / "Cargo.toml").write_text("[package]")
    assert detect(rust)["test_cmd"] == ["cargo", "test"]
    go = tmp_path / "go"
    go.mkdir()
    (go / "go.mod").write_text("module x")
    assert detect(go)["test_cmd"] == ["go", "test", "./..."]
    empty = tmp_path / "empty"
    empty.mkdir()
    assert detect(empty)["test_cmd"] is None and stack_text(detect(empty)) == "unknown stack"


def test_project_store(tmp_path):
    store = ProjectStore(tmp_path / "veda.db")
    assert store.all() == [] and store.active() is None
    a = tmp_path / "alpha-app"
    b = tmp_path / "beta"
    a.mkdir()
    b.mkdir()
    (a / "package.json").write_text("{}")
    pa = store.add(a)
    store.add(b)
    store.add(a)  # adding twice updates, never duplicates
    assert [p["name"] for p in store.all()] == ["alpha-app", "beta"] and "Node" in pa["stack"]
    assert store.get("work on the alpha-app project")["name"] == "alpha-app" and store.get("zzz") is None
    store.set_active(pa)
    assert store.active()["name"] == "alpha-app"
    store.add_note(pa, "uses SQLite")
    store.add_note(pa, "deploy on Fridays")
    assert [n.split(": ", 1)[1] for n in store.notes(pa)] == ["uses SQLite", "deploy on Fridays"]
    assert store.remove("alpha-app") and store.active() is None and not store.remove("alpha-app")
    with pytest.raises(ValueError, match="not a folder"):
        store.add(tmp_path / "missing")
    with pytest.raises(ValueError, match="whole drive"):
        store.add(Path(tmp_path.anchor))


def test_open_in_vscode(tmp_path):
    calls = []
    assert open_in_vscode(tmp_path, which=lambda n: None) is False
    assert open_in_vscode(tmp_path, which=lambda n: "C:/code.cmd", popen=lambda *a, **k: calls.append(a)) is True
    assert calls[0][0] == ["C:/code.cmd", str(tmp_path)]


# ---- git ---------------------------------------------------------------------------------------------


def test_status_and_basic_state(repo_dir):
    repo = Repo(repo_dir)
    assert repo.is_repo() and repo.branch() == "main" and repo.head()
    assert repo.status()["changes"] == []
    (repo_dir / "a.txt").write_text("changed\n")
    (repo_dir / "new.txt").write_text("x")
    (repo_dir / "b.txt").unlink()
    st = repo.status()
    assert sorted(st["changes"]) == [("?", "new.txt"), ("D", "b.txt"), ("M", "a.txt")] and st["upstream"] is None
    fresh = Repo(init_repo(repo_dir.parent / "fresh"))
    assert fresh.log_since("1 year ago")[0].endswith("first")


def test_repo_without_commits_and_non_repo(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    sh(empty, "init", "-q", "-b", "main")
    r = Repo(empty)
    assert r.is_repo() and r.head() is None and r.branch() in ("main", "(no commits yet)")
    (empty / "f.txt").write_text("x")
    cp = r.checkpoint("first ever")  # works before the first commit
    assert cp["commit"] and r.checkpoints()[0]["label"] == "first ever"
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))  # do not look for a repo above the test folder
    assert Repo(plain).is_repo() is False
    with pytest.raises(GitError):
        Repo(plain).status()


def test_checkpoint_does_not_touch_branch_index_or_files(repo_dir):
    repo = Repo(repo_dir)
    (repo_dir / "a.txt").write_text("edited\n")
    (repo_dir / "untracked.txt").write_text("u")
    sh(repo_dir, "add", "a.txt")  # staged change
    before = (sh(repo_dir, "status", "--porcelain"), sh(repo_dir, "rev-parse", "HEAD"), sh(repo_dir, "branch"),
              sh(repo_dir, "stash", "list"))
    cp = repo.checkpoint("before refactor")
    after = (sh(repo_dir, "status", "--porcelain"), sh(repo_dir, "rev-parse", "HEAD"), sh(repo_dir, "branch"),
             sh(repo_dir, "stash", "list"))
    assert before == after  # nothing the user can see changed
    assert (repo_dir / "a.txt").read_text() == "edited\n" and (repo_dir / "untracked.txt").exists()
    listed = repo.checkpoints()
    assert listed[0]["label"] == "before refactor" and listed[0]["commit"] == cp["commit"]
    assert "untracked.txt" in sh(repo_dir, "ls-tree", "-r", "--name-only", cp["commit"])  # untracked files included
    assert "edited" in sh(repo_dir, "show", f"{cp['commit']}:a.txt")


def test_differences_and_restore(repo_dir):
    repo = Repo(repo_dir)
    (repo_dir / "a.txt").write_text("good version\n")
    cp = repo.checkpoint("good state")
    (repo_dir / "a.txt").write_text("broken\n")
    (repo_dir / "b.txt").unlink()
    (repo_dir / "later.txt").write_text("created after")
    diff = dict((p, c) for c, p in repo.differences(cp["commit"]))
    assert diff == {"a.txt": "M", "b.txt": "D", "later.txt": "A"}
    repo.restore(cp["commit"], ["a.txt", "b.txt"])
    assert (repo_dir / "a.txt").read_text() == "good version\n" and (repo_dir / "b.txt").exists()
    assert (repo_dir / "later.txt").exists()  # files created since are left alone
    assert sh(repo_dir, "diff", "--cached", "--name-only") == ""  # and the staging area was not touched


def test_commit_skips_secrets_and_undo(repo_dir):
    repo = Repo(repo_dir)
    (repo_dir / "a.txt").write_text("v2\n")
    (repo_dir / ".env").write_text("TOKEN=abc")
    (repo_dir / "passwords.txt").write_text("x")
    sh(repo_dir, "add", ".env")  # a secret that was already staged must still stay out
    head = repo.head()
    res = repo.commit("update a")
    assert res["files"] == 1 and sorted(res["skipped"]) == [".env", "passwords.txt"]
    assert sh(repo_dir, "show", "--name-only", "--pretty=", "HEAD").split() == ["a.txt"]
    assert sh(repo_dir, "log", "-1", "--pretty=%s").strip() == "update a"
    repo.undo_commit(res["hash"])
    assert repo.head() == head and "a.txt" in sh(repo_dir, "diff", "--cached", "--name-only")
    with pytest.raises(GitError, match="moved on"):
        repo.undo_commit("deadbeef")
    repo.git("reset", "-q")
    only_secrets = init_repo(repo_dir.parent / "p2")
    (only_secrets / "id_rsa").write_text("k")
    with pytest.raises(GitError, match="nothing to commit"):
        Repo(only_secrets).commit("x")


def test_push_and_ahead_behind(repo_dir, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    sh(repo_dir, "remote", "add", "origin", str(remote))
    sh(repo_dir, "push", "-q", "-u", "origin", "main")
    repo = Repo(repo_dir)
    assert repo.status()["upstream"] == "origin/main" and repo.status()["ahead"] == 0
    (repo_dir / "a.txt").write_text("v2\n")
    repo.commit("v2")
    assert repo.status()["ahead"] == 1
    repo.push()
    assert repo.status()["ahead"] == 0
    assert subprocess.run(["git", "-C", str(remote), "log", "-1", "--pretty=%s"], capture_output=True,
                          text=True).stdout.strip() == "v2"


def test_run_git_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    with pytest.raises(GitError, match="not a git repository"):
        run_git(tmp_path, ["status"])
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(GitError, match="not installed"):
        run_git(tmp_path, ["status"])


# ---- running tests -----------------------------------------------------------------------------------


def test_allowed_programs_only():
    assert allowed(["python", "-m", "pytest"]) and allowed(["npm", "test"])
    assert allowed(["C:/x/.venv/Scripts/python.exe", "-m", "x"]) and allowed(["python", "-c", "a; b"])  # no shell
    assert not allowed(["powershell", "-c", "x"]) and not allowed([]) and not allowed(["cmd", "/c", "dir"])
    assert not allowed(["curl", "http://x"]) and not allowed(["C:/Windows/System32/cmd.exe"])


def test_run_command_results(tmp_path):
    ok = run_command([sys.executable, "-c", "print('hello')"], tmp_path, 30)
    assert ok.ok and "hello" in ok.output and ok.code == 0
    bad = run_command([sys.executable, "-c", "import sys; print('x'); sys.exit(3)"], tmp_path, 30)
    assert not bad.ok and bad.code == 3
    slow = run_command([sys.executable, "-c", "import time; time.sleep(5)"], tmp_path, 0.5)
    assert slow.timed_out and not slow.ok
    assert "not on the list" in run_command(["powershell", "-c", "x"], tmp_path).missing
    with pytest.MonkeyPatch.context() as mp:  # CI runners have cargo installed; a laptop may not
        mp.setattr("shutil.which", lambda name: None)
        assert "was not found" in run_command(["cargo"], tmp_path, 5).missing


@pytest.mark.parametrize("output,code,expected", [
    ("== 5 failed, 120 passed in 3.25s ==", 1, "5 failed, 120 passed in 3.2 s"),
    ("======= 526 passed in 143.40s (0:02:23) =======", 0, "526 passed in 143.4 s"),
    ("526 passed in 143.40s (0:02:23)", 0, "526 passed in 143.4 s"),  # pytest -q has no "=====" borders
    ("1 failed, 4 passed, 2 warnings in 1.5s", 1, "1 failed, 4 passed, 2 warnings in 1.5 s"),
    ("no tests ran in 0.01s", 5, "no tests ran in 0.0 s"),
    (" Tests  2 failed | 17 passed (19)\n", 1, "2 failed, 17 passed"),
    (" Tests  19 passed (19)\n", 0, "19 passed"),
    ("Tests:       1 failed, 4 passed, 5 total", 1, "1 failed, 4 passed of 5"),
    ("Tests run: 12, Failures: 1, Errors: 0, Skipped: 0", 1, "12 run, 1 failed, 0 errors"),
    ("test result: ok. 8 passed; 0 failed; 0 ignored", 0, "8 passed, 0 failed"),
    ("ok  \tpkg/a\t0.1s\nFAIL\tpkg/b\t0.2s", 1, "1 packages ok, 1 failed"),
    ("nothing recognizable", 0, "passed"), ("nothing recognizable", 2, "exit code 2")])
def test_summarize_tests(output, code, expected):
    assert summarize_tests(output, code) == expected


def test_failing_tests_names():
    out = "FAILED tests/test_a.py::test_x - assert 1 == 2\nFAILED tests/test_b.py::test_y\n"
    assert failing_tests(out) == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"] and failing_tests("ok") == []


# ---- explaining errors ----------------------------------------------------------------------------------


@pytest.mark.parametrize("text,needle", [
    ("ModuleNotFoundError: No module named 'cv2'", "pip install opencv-python"),
    ("ModuleNotFoundError: No module named 'yaml.nodes'", "pip install pyyaml"),
    ("ImportError: cannot import name 'foo' from 'bar'", "'bar' has no 'foo'"),
    ('  File "x.py", line 3\n    print(\n         ^\nSyntaxError: \'(\' was never closed', "line 3"),
    ("IndentationError: unexpected indent", "tabs and spaces"),
    ("FileNotFoundError: [Errno 2] No such file or directory: 'data.csv'", "'data.csv' doesn't exist"),
    ("PermissionError: [Errno 13] Permission denied: 'C:\\\\x.txt'", "won't let this program use"),
    ("KeyError: 'name'", "no key 'name'"),
    ("AttributeError: 'NoneType' object has no attribute 'get'", "NoneType"),
    ("TypeError: f() takes 1 positional argument but 2 were given", "argument types"),
    ("ZeroDivisionError: division by zero", "ZeroDivisionError"),
    ("UnicodeEncodeError: 'charmap' codec can't encode", "PYTHONIOENCODING"),
    ("OSError: [WinError 10048] Only one usage of each socket address: port 8765", "port 8765"),
    ("Error: Cannot find module 'express'", "npm install"),
    ("npm ERR! code ERESOLVE", "ERESOLVE"),
    ("'foo' is not recognized as an internal or external command", "PATH"),
    ("CONFLICT (content): Merge conflict in a.py", "merge conflict"),
    ("fatal: not a git repository (or any of the parent directories): .git", "git init"),
    ("Permission denied (publickey).", "couldn't log in"),
    ("FAILED tests/test_a.py::test_x - assert 1 == 2", "1 test(s) failed"),
])
def test_error_hints(text, needle):
    found = explain.hints(text)
    assert found and needle in explain.format_hints(found), explain.format_hints(found)


def test_error_helpers():
    log = "noise\n" * 40 + "Traceback (most recent call last):\n  File x\nValueError: bad"
    assert explain.last_error_block(log).startswith("Traceback") and "noise" not in explain.last_error_block(log)
    assert explain.last_error_block("a\nb\nc") == "a\nb\nc"
    assert explain.hints("all good here") == [] and explain.format_hints([]) == ""
    assert explain.format_hints([("a", "b")] * 5).count("Fix:") == 3


def test_ask_model(cfg):
    seen = {}

    def post(url, body):
        seen["url"], seen["body"] = url, body
        return {"message": {"content": "  The file is missing. Create it.  "}}

    assert explain.ask_model(cfg, "Error: x", post) == "The file is missing. Create it."
    assert seen["url"].endswith("/api/chat") and seen["body"]["model"] == cfg["ollama"]["brain_model"]
    assert explain.ask_model(cfg, "x", lambda u, b: (_ for _ in ()).throw(OSError("down"))) is None
    assert explain.ask_model(cfg, "x", lambda u, b: {}) is None


# ---- docs ---------------------------------------------------------------------------------------------


def test_standup_text():
    assert "Nothing to report" in docs.standup([("a", "main", [], 0)])
    text = docs.standup([("VEDA", "main", [f"abc{i} commit {i}" for i in range(8)], 2), ("quiet", "main", [], 0),
                         ("dirty", "dev", [], 1)], 24)
    assert text.startswith("Standup, last 24 hours:") and "VEDA (main): 8 commits, 2 uncommitted files" in text
    assert "... and 2 more" in text and "quiet" not in text and "dirty (dev): 0 commits, 1 uncommitted file" in text


def test_readme_draft_and_unique_name(tmp_path):
    proj = tmp_path / "my-cool_app"
    (proj / "tests").mkdir(parents=True)
    (proj / "node_modules").mkdir()
    (proj / "requirements.txt").write_text("fastapi\npytest\n")
    (proj / "LICENSE").write_text("MIT")
    text = docs.readme_draft(proj)
    assert text.startswith("# My Cool App") and "FastAPI" in text and "pip install -r requirements.txt" in text
    assert "- `tests/` - tests" in text and "node_modules" not in text and "## License" in text
    assert "## Tests" in text and "pytest -q" in text
    (proj / "README.draft.md").write_text("x")
    assert docs.unique_name(proj, "README.draft.md").name == "README.draft (2).md"


# ---- model manager ---------------------------------------------------------------------------------------


def fake_http(calls=None):
    def http(url, body=None, timeout=30):
        (calls if calls is not None else []).append((url, body))
        if url.endswith("/api/tags"):
            return {"models": [{"name": "qwen2.5:7b", "size": 4_700_000_000}, {"name": "qwen2.5:3b", "size": 1_900_000_000},
                               {"name": "nomic-embed-text:latest", "size": 270_000_000}]}
        if url.endswith("/api/generate"):
            fast = "3b" in body["model"]
            return {"eval_count": 48, "eval_duration": int(48 / (12 if fast else 4) * 1e9), "load_duration": 2_000_000_000}
        if url.endswith("/api/pull"):
            return {"status": "success"}
        raise AssertionError(url)

    return http


def test_models_list_benchmark_and_lookup(cfg):
    rows = models.list_models(cfg, fake_http())
    assert [r["name"] for r in rows] == ["nomic-embed-text:latest", "qwen2.5:3b", "qwen2.5:7b"]
    assert {r["name"]: r["role"] for r in rows} == {"nomic-embed-text:latest": "file search", "qwen2.5:3b": "router",
                                                    "qwen2.5:7b": "brain"}
    assert models.has_model(rows, "QWEN2.5:3b")["name"] == "qwen2.5:3b" and models.has_model(rows, "nomic-embed-text")
    assert models.has_model(rows, "llama3") is None
    bench = models.benchmark(cfg, ["qwen2.5:7b", "qwen2.5:3b"], fake_http())
    assert bench[0]["tokens_per_sec"] == 4.0 and bench[1]["tokens_per_sec"] == 12.0 and bench[0]["load_sec"] == 2.0
    broken = models.benchmark(cfg, ["x"], lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert broken[0]["error"] == "down"
    assert models.pull(cfg, "llama3.2:3b", fake_http()) == "success" and models.free_gb(Path.home()) > 0
    assert models.free_gb(Path("Z:/not/there/at/all")) == 0.0


def test_set_brain_model_edits_yaml_and_keeps_a_backup(cfg, tmp_path):
    file = tmp_path / "veda.yaml"
    file.write_text("ollama:\n  host: x\n  brain_model: qwen2.5:7b   # the big one\n  router_model: qwen2.5:3b\n",
                    encoding="utf-8")
    cfg["config_file"] = file
    assert models.set_brain_model(cfg, "qwen2.5:3b") == "qwen2.5:7b"
    text = file.read_text(encoding="utf-8")
    assert "brain_model: qwen2.5:3b   # the big one" in text and "router_model: qwen2.5:3b" in text
    assert "qwen2.5:7b" in file.with_suffix(".yaml.bak").read_text(encoding="utf-8")
    assert cfg["ollama"]["brain_model"] == "qwen2.5:3b"
    cfg["config_file"] = None
    assert models.set_brain_model(cfg, "x:1") == "qwen2.5:3b" and cfg["ollama"]["brain_model"] == "x:1"


# ---- DevActions: the conversations ---------------------------------------------------------------------------


@pytest.fixture
def dev(cfg, safety, repo_dir):
    d = DevActions(cfg, safety, post=lambda url, body: {"message": {"content": "Model says: install it."}},
                   http=fake_http())
    d.projects.add(repo_dir)
    d.projects.set_active(d.projects.get("myproj"))
    d.opts = cfg["dev"] = {**cfg["dev"], "test_cmd": {"myproj": ["python", "-m", "pytest", "-q"]}}
    d.run = FakeRunner()
    return d


def approve(safety, prop, twice=False):
    out = safety.apply(prop.id, second_confirm=twice)
    if prop.needs_second_confirm and not twice:
        assert out.needs_second_confirm and not out.ok
        out = safety.apply(prop.id, second_confirm=True)
    return out


def test_project_conversations(dev, repo_dir, tmp_path):
    assert dev.projects_list()[0].splitlines()[1].startswith(" * myproj")
    other = init_repo(tmp_path / "second")
    text, proj, _ = dev.project_add(f"add project {other}")
    assert text.startswith("Added second (") and "git repository" in text and "active" not in text
    assert "Which folder" in dev.project_add("add project")[0] and "can't add" in dev.project_add("add project Z:\\nope")[0]
    assert dev.project_switch("switch to project second")[0].startswith("Active project: second")
    assert "don't know that project" in dev.project_switch("switch to project zzz")[0]
    assert dev.projects_list()[0].count("*") >= 1 and "Active: second" in dev.projects_list()[0]
    assert dev.project_remember("remember that second project uses SQLite")[0] == "Remembered for second: uses SQLite"
    assert "What should I remember" in dev.project_remember("remember that second project")[0]
    info = dev.project_info("")[0]
    assert info.startswith("second:") and "uses SQLite" in info and "Git: branch main" in info


def test_no_project_yet(cfg, safety):
    d = DevActions(cfg, safety)
    assert "No projects yet" in d.projects_list()[0]
    for call in (d.status, d.checkpoint, d.restore, d.commit, d.push, d.tests, d.readme, d.project_info):
        assert "don't know which project" in call("")[0]
    assert "Which project" in d.project_remember("remember x")[0]


def test_status_checkpoint_restore_undo_flow(dev, safety, repo_dir):
    assert "clean, nothing to commit" in dev.status("")[0]
    assert "no checkpoints yet" in dev.restore("")[0]
    (repo_dir / "a.txt").write_text("good\n")
    text, cp, _ = dev.checkpoint("make a checkpoint called before the refactor")
    assert text.startswith("Checkpoint saved for myproj: before the refactor.") and cp["commit"]
    assert "Nothing to restore" in dev.restore("")[0]
    (repo_dir / "a.txt").write_text("broken\n")
    (repo_dir / "src" / "app.py").unlink()
    (repo_dir / "extra.txt").write_text("new")
    status = dev.status("")[0]
    assert "3 changed files" in status and " M  a.txt" in status and " D  src/app.py" in status
    assert " ?  extra.txt" in status
    text, _, prop = dev.restore("restore the checkpoint")
    assert prop.status == "proposed" and "put 2 file(s) of myproj back to checkpoint 'before the refactor'" in text
    assert "files created since then are left alone" in text and "undo that" in text
    assert (repo_dir / "a.txt").read_text() == "broken\n"  # still just a dry run
    out = approve(safety, prop)
    assert out.ok and out.message.startswith("Restored 2 files from the checkpoint.")
    assert (repo_dir / "a.txt").read_text() == "good\n" and (repo_dir / "src" / "app.py").exists()
    assert (repo_dir / "extra.txt").exists()
    undone = safety.undo()
    assert undone.ok and undone.message == ("Put back 1 files as they were before. "
                                            "(1 file the restore had re-created stay in place)")
    assert (repo_dir / "a.txt").read_text() == "broken\n"
    assert (repo_dir / "src" / "app.py").exists()  # undoing the restore cannot delete what the restore re-created


def test_commit_flow_with_undo_and_secret_protection(dev, safety, repo_dir):
    assert "Nothing to commit" in dev.commit("")[0]
    (repo_dir / "a.txt").write_text("v2\n")
    (repo_dir / ".env").write_text("TOKEN=1")
    text, _, prop = dev.commit('commit with message "tweak a"')
    assert 'commit 1 file(s) in myproj (main) with the message: "tweak a"' in text
    assert "NOT included (look like secrets): .env" in text and "undo that" in text
    out = approve(safety, prop)
    assert out.ok and 'Committed 1 files: "tweak a"' in out.message and "secret-looking" in out.message
    assert sh(repo_dir, "log", "-1", "--pretty=%s").strip() == "tweak a"
    assert safety.undo().message == "Undid the commit. Your changes are still there, staged."
    assert sh(repo_dir, "log", "-1", "--pretty=%s").strip() == "first"
    sh(repo_dir, "reset", "-q")
    (repo_dir / ".env").unlink()
    text, _, prop = dev.commit("commit")
    assert 'with the message: "Update a.txt"' in text
    (repo_dir / ".env").write_text("T=1")
    (repo_dir / "a.txt").write_text("first\n")
    sh(repo_dir, "checkout", "a.txt")
    assert "Only secret-looking files changed" in dev.commit("commit")[0]


def test_push_needs_two_confirmations(dev, safety, repo_dir, tmp_path):
    assert "no remote branch" in dev.push("")[0]
    remote = tmp_path / "r.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    sh(repo_dir, "remote", "add", "origin", str(remote))
    sh(repo_dir, "push", "-q", "-u", "origin", "main")
    assert "Nothing to push" in dev.push("")[0]
    (repo_dir / "a.txt").write_text("v2\n")
    sh(repo_dir, "commit", "-qam", "v2")
    (repo_dir / "b.txt").write_text("uncommitted")
    text, _, prop = dev.push("push my changes")
    assert "push 1 commit(s) of myproj from main to origin/main" in text and "sends your code off this PC" in text
    assert "you'll be asked twice" in text and "Uncommitted changes are not part of the push" in text
    first = safety.apply(prop.id)
    assert first.needs_second_confirm and not first.ok  # one yes is not enough
    out = safety.apply(prop.id, second_confirm=True)
    assert out.ok and out.message.startswith("Pushed.")
    assert subprocess.run(["git", "-C", str(remote), "log", "-1", "--pretty=%s"], capture_output=True,
                          text=True).stdout.strip() == "v2"


def test_push_failure_is_reported(dev, safety, repo_dir, tmp_path):
    remote = tmp_path / "r2.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    sh(repo_dir, "remote", "add", "origin", str(remote))
    sh(repo_dir, "push", "-q", "-u", "origin", "main")
    (repo_dir / "a.txt").write_text("v2\n")
    sh(repo_dir, "commit", "-qam", "v2")
    _, _, prop = dev.push("")
    remote.rename(tmp_path / "gone.git")
    out = safety.apply(prop.id, second_confirm=True)
    assert not out.ok and out.message.startswith("That didn't work: git said:")


def test_running_tests_and_explaining_the_failure(dev):
    text, data, _ = dev.tests("run the tests")
    assert text == "Tests pass in myproj: 5 passed in 0.5 s (1 s)." and dev.run.calls[0][1].name == "myproj"
    assert dev.last_failure is None
    dev.run.result = RunResult(1, "FAILED tests/test_a.py::test_x - KeyError: 'name'\n== 1 failed, 4 passed in 1.0s ==", 2.0)
    text, data, _ = dev.tests("")
    assert text.startswith("Tests failed in myproj: 1 failed, 4 passed in 1.0 s.") and "tests/test_a.py::test_x" in text
    assert data["failing"] == ["tests/test_a.py::test_x"]
    explained = dev.explain("explain this error")[0]
    assert "no key 'name'" in explained and "1 test(s) failed" in explained
    dev.run.result = RunResult(None, "", 600.0, timed_out=True)
    assert "still running after 600 s" in dev.tests("")[0]
    dev.run.result = RunResult(None, "", 0.0, missing="npm was not found on this PC")
    assert dev.tests("")[0] == "I couldn't run the tests: npm was not found on this PC."


def test_test_command_comes_from_config_or_detection(dev, cfg, repo_dir):  # noqa: ARG001
    dev.tests("")
    assert dev.run.calls[-1][0] == ["python", "-m", "pytest", "-q"]  # from veda.yaml
    dev.opts = {"test_cmd": {}}
    assert "don't know how to test" in dev.tests("")[0]  # a bare repo: nothing to detect
    (repo_dir / "requirements.txt").write_text("pytest\n")
    dev.tests("")
    assert dev.run.calls[-1][0][-3:] == ["-m", "pytest", "-q"]  # found from the project files


def test_explain_sources_and_fallbacks(dev):
    assert "don't have an error" in dev.explain("explain this error")[0]
    dev.get_clipboard = lambda: "hello world"
    assert "don't have an error" in dev.explain("explain this error")[0]
    dev.get_clipboard = lambda: "ModuleNotFoundError: No module named 'requests'"
    assert "pip install requests" in dev.explain("explain this error")[0]
    pasted = "explain this error: Traceback (most recent call last):\n  File x\nKeyError: 'id'  and more text"
    assert "no key 'id'" in dev.explain(pasted)[0]
    dev.get_clipboard = lambda: "Error: something strange and unknown happened in the flux capacitor"
    assert dev.explain("explain this error")[0] == "Model says: install it."  # nothing recognized: ask the model
    dev.post = lambda u, b: (_ for _ in ()).throw(OSError("down"))
    text = dev.explain("explain this error")[0]
    assert text.startswith("I don't recognize this one. The key line is: Error: something strange")
    dev.get_clipboard = lambda: "KeyError: 'x'"
    dev.post = lambda u, b: {"message": {"content": "A deeper look."}}
    assert "A deeper look." in dev.explain("explain this error in more detail")[0]


def test_standup_and_readme(dev, repo_dir):
    assert "Standup, last 24 hours:" in dev.standup("what did I do yesterday")[0] and "first" in dev.standup("")[0]
    assert "last 168 hours" in dev.standup("standup for the week")[0]
    (repo_dir / "requirements.txt").write_text("fastapi\n")
    text, data, _ = dev.readme("generate a readme")
    draft = Path(data["path"])
    assert draft.name == "README.draft.md" and draft.read_text().startswith("# Myproj") and "README.draft.md" in text
    assert dev.readme("")[1]["path"].endswith("README.draft (2).md")  # never overwrites
    assert not (repo_dir / "README.md").exists()


def test_model_conversations(dev, cfg, tmp_path, safety):
    text = dev.models_list()[0]
    assert text.startswith("3 local models") and "qwen2.5:7b" in text and "<- brain" in text and "<- file search" in text
    bench = dev.models_benchmark("benchmark my models")[0]
    assert "qwen2.5:3b" in bench and bench.index("qwen2.5:3b") < bench.index("qwen2.5:7b")  # fastest first
    assert "nomic" not in bench
    assert "qwen2.5:7b" in dev.models_benchmark("benchmark qwen2.5:7b")[0]
    assert "isn't installed" in dev.models_switch("switch to model llama3")[0]
    assert "already the brain" in dev.models_switch("switch to model qwen2.5:7b")[0]
    assert "Which model" in dev.models_switch("switch to model")[0]
    file = tmp_path / "veda.yaml"
    file.write_text("ollama:\n  brain_model: qwen2.5:7b\n", encoding="utf-8")
    cfg["config_file"] = file
    changed = []
    dev.on_model_change = lambda: changed.append(1)
    text, _, prop = dev.models_switch("switch to model qwen2.5:3b")
    assert text.startswith("Dry run: use qwen2.5:3b as VEDA's brain model (now qwen2.5:7b).")
    assert cfg["ollama"]["brain_model"] == "qwen2.5:7b" and "qwen2.5:7b" in file.read_text()
    out = approve(safety, prop)
    assert out.ok and "now qwen2.5:3b" in out.message and cfg["ollama"]["brain_model"] == "qwen2.5:3b" and changed
    assert safety.undo().message == "The brain model is qwen2.5:7b again." and "qwen2.5:7b" in file.read_text()
    assert len(changed) == 2


def test_model_pull_runs_in_the_background_and_checks_disk(dev, safety, monkeypatch):
    told = []
    dev.notify = told.append
    monkeypatch.setattr(models, "free_gb", lambda p: 3.0)
    assert "Only 3 GB free" in dev.models_pull("pull model llama3.2:3b")[0]
    monkeypatch.setattr(models, "free_gb", lambda p: 50.0)
    assert "Which model" in dev.models_pull("pull model")[0]
    text, _, prop = dev.models_pull("pull model llama3.2:3b")
    assert "download the model llama3.2:3b" in text and "50 GB free" in text
    out = safety.apply(prop.id)
    assert out.ok and out.message == "Downloading llama3.2:3b in the background. I'll tell you when it's done."
    import time
    for _ in range(100):
        if told:
            break
        time.sleep(0.02)
    assert told and "finished downloading" in told[0]
    dev.http = lambda *a, **k: (_ for _ in ()).throw(OSError("no network"))
    text, _, prop = dev.models_pull("pull model other:1b")
    safety.apply(prop.id)
    for _ in range(100):
        if len(told) > 1:
            break
        time.sleep(0.02)
    assert "failed: no network" in told[1]


def test_models_when_ollama_is_down(dev):
    dev.http = lambda *a, **k: (_ for _ in ()).throw(OSError("refused"))
    assert "couldn't reach Ollama" in dev.models_list()[0] and "couldn't reach Ollama" in dev.models_switch("use model x")[0]
    assert "couldn't benchmark" in dev.models_benchmark("")[0]


def test_coding_assistant_bridge(dev, cfg, safety, repo_dir):
    assert "bridge is off" in dev.assist("ask claude to add dark mode")[0]
    script = repo_dir.parent / "fake_assistant.py"
    script.write_text("import sys, pathlib\npathlib.Path('a.txt').write_text('changed by assistant')\n"
                      "pathlib.Path('made.txt').write_text('x')\nprint('done: ' + sys.argv[1])\n")
    cfg["dev"]["assistant"] = {"enabled": True, "command": [sys.executable, str(script)], "timeout_min": 1}
    dev.opts = cfg["dev"]
    assert "What should the coding assistant do" in dev.assist("ask claude to fix")[0]
    text, _, prop = dev.assist("ask claude to rename the helper function in app.py")
    assert 'ask the coding assistant to change myproj: "rename the helper function in app.py"' in text
    assert "request text is sent to that tool" in text and "asked twice" in text
    out = approve(safety, prop)
    assert out.ok and "changed 2 file(s)" in out.message and "done: rename the helper function in app.py" in out.message
    assert (repo_dir / "a.txt").read_text() == "changed by assistant"
    undone = safety.undo()
    assert undone.ok and (repo_dir / "a.txt").read_text() == "one\n"  # the checkpoint put it back
    cfg["dev"]["assistant"]["command"] = ["definitely-not-installed-tool"]
    _, _, prop = dev.assist("ask claude to rename the helper function in app.py")
    out = approve(safety, prop)
    assert not out.ok and "was not found on this PC" in out.message


def test_unknown_task_and_handler_errors(safety):
    prop = safety.propose_task("nope", "x", {})
    assert prop.status == "empty" and prop.summary() == "Can't do that: unknown action 'nope'."
    safety.register_task("boom", lambda d: 1 / 0)
    prop = safety.propose_task("boom", "explode", {})
    out = safety.apply(prop.id)
    assert not out.ok and "ZeroDivisionError" in out.message
    safety.register_task("fine", lambda d: (True, "Did it.", None))
    out = safety.apply(safety.propose_task("fine", "do the thing", {}).id)
    assert out.ok and out.message == "Did it."  # no undo offered when there is none
    assert "undo" not in out.message.lower().replace("can't undo", "")


# ---- router, registry, assistant ----------------------------------------------------------------------------------


@pytest.mark.parametrize("text,name", [
    ("list my projects", "dev_projects"), ("add project D:\\AIEngineer\\VEDA", "dev_add_project"),
    ("switch to project veda", "dev_switch_project"), ("open the veda project in vs code", "dev_switch_project"),
    ("remember that the veda project uses sqlite", "dev_remember"),
    ("what do you know about the veda project", "dev_project_info"),
    ("git status", "dev_status"), ("what changed", "dev_status"), ("make a checkpoint", "dev_checkpoint"),
    ("save a checkpoint before the refactor", "dev_checkpoint"), ("restore the checkpoint", "dev_restore"),
    ("go back to the last checkpoint", "dev_restore"), ("commit my changes", "dev_commit"),
    ("commit with message fix voice bug", "dev_commit"), ("git commit", "dev_commit"), ("push my changes", "dev_push"),
    ("git push", "dev_push"), ("run the tests", "dev_tests"), ("test my project", "dev_tests"),
    ("are my tests passing", "dev_tests"), ("explain this error", "dev_explain"),
    ("why did the tests fail", "dev_explain"), ("standup", "dev_standup"), ("what did I do yesterday", "dev_standup"),
    ("generate a readme", "dev_readme"), ("list my models", "models_list"), ("what models do I have", "models_list"),
    ("benchmark my models", "models_benchmark"), ("switch to model qwen2.5:3b", "models_switch"),
    ("use qwen2.5:3b as the brain", "models_switch"), ("pull model llama3.2:3b", "models_pull"),
    ("ask claude to add a dark mode toggle", "dev_assist"),
    # not hijacked
    ("undo that", "undo"), ("what's eating my disk", "disk_usage"), ("find the invoice", "search_files"),
    ("remember that I parked on level 2", "add_note"), ("list my reminders", "list_reminders"),
    ("what did I spend", "expense_summary"), ("show my notes", "find_notes"), ("what's my status", "system_health"),
    ("push-ups tonight", None),
])
def test_router_dev_phrases(text, name):
    intent = route(text)
    assert (intent.name if intent else None) == name


def test_dev_tools_are_hidden_from_the_language_model(cfg, safety):
    from veda.agent.graph import _as_langchain_tools

    reg = Registry(cfg, safety, junk_env={})
    names = {t["name"] for t in reg.describe()}
    assert {"dev_status", "dev_tests", "dev_commit", "models_list", "dev_assist"} <= names
    llm_names = {t.name for t in _as_langchain_tools(reg)}
    assert "search_files" in llm_names and "dev_status" not in llm_names and "models_pull" not in llm_names
    assert reg.tools["dev_commit"].kind == "propose" and reg.tools["dev_status"].kind == "read"


def test_assistant_end_to_end_dev_mode(cfg, safety, repo_dir):
    class NoLlm:
        graph = "built"
        _graph = "built"

        def run(self, text, history=None):
            raise AssertionError("no LLM needed")

    llm = NoLlm()
    reg = Registry(cfg, safety, junk_env={})
    a, s = Assistant(cfg, safety, reg, llm=llm), Session()
    say = lambda t: a.handle(t, s).text  # noqa: E731
    assert say(f"add project {repo_dir}").startswith("Added myproj")
    assert "clean, nothing to commit" in say("git status")
    (repo_dir / "a.txt").write_text("changed\n")
    assert say("make a checkpoint").startswith("Checkpoint saved for myproj")
    (repo_dir / "a.txt").write_text("worse\n")
    assert say("restore the checkpoint").startswith("Dry run: put 1 file(s) of myproj back to checkpoint")
    assert say("yes, do it").startswith("Restored 1 files from the checkpoint.")
    assert (repo_dir / "a.txt").read_text() == "changed\n"
    assert say("undo that") == "Put back 1 files as they were before." and (repo_dir / "a.txt").read_text() == "worse\n"
    assert say('commit with message "save work"').startswith("Dry run: commit 1 file(s) in myproj (main)")
    assert say("yes, do it").startswith('Committed 1 files: "save work"')
    assert say("what did I do yesterday").startswith("Standup, last 24 hours:")
    reg.on_model_change()
    assert llm._graph is None  # a model switch makes the assistant rebuild its language-model graph
