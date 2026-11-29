"""Self-tests for the factory layer (policy gate, blueprints, backlog WIP, prompt lock, metrics). Run:
   python -m unittest discover -s .aidlc/selftest"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import bench, blueprints, metrics, quality  # noqa: E402
from core.config import Config  # noqa: E402
from core.factory import Backlog  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = Config(root=self.tmp, run="selftest-run")
        self.addCleanup(shutil.rmtree, self.cfg.aidlc / "runs" / "selftest-run", True)
        self.addCleanup(shutil.rmtree, self.tmp, True)


class TestPolicies(Base):
    def test_missing_files_and_secret_detected_without_echo(self):
        (self.tmp / "app.py").write_text('API_KEY = "abcdefghijklmnop1234"\n# TODO later\n')
        v = quality.run_policies(self.cfg)
        rules = {(x["rule"], x["severity"]) for x in v}
        self.assertIn(("hardcoded-secret", "block"), rules)
        self.assertIn(("required-file", "block"), rules)
        self.assertIn(("placeholder-code", "warn"), rules)
        self.assertNotIn("abcdefghijklmnop1234", json.dumps(v))   # secrets are never echoed back

    def test_clean_project_passes(self):
        for n, t in {"README.md": "# x", ".gitignore": ".env\n", ".env.example": "# none\n", "main.py": "print('hi')\n"}.items():
            (self.tmp / n).write_text(t)
        self.assertEqual([x for x in quality.run_policies(self.cfg) if x["severity"] == "block"], [])

    def test_denied_license_and_forbidden_file(self):
        for n in ("README.md", ".gitignore", ".env.example"):
            (self.tmp / n).write_text(".env\n" if n == ".gitignore" else "x")
        (self.tmp / "package.json").write_text('{"license": "GPL-3.0"}')
        (self.tmp / "server.pem").write_text("x")
        rules = {x["rule"] for x in quality.run_policies(self.cfg)}
        self.assertTrue({"denied-license", "forbidden-file"} <= rules)


class TestBlueprints(Base):
    def test_apply_scaffolds_and_never_overwrites(self):
        (self.tmp / "README.md").write_text("MINE")
        out = blueprints.apply(self.cfg, "python-fastapi-api")
        self.assertEqual((self.tmp / "README.md").read_text(), "MINE")
        self.assertTrue((self.tmp / "app" / "main.py").exists() and (self.tmp / "Dockerfile").exists())
        self.assertTrue((self.tmp / ".github" / "workflows" / "ci.yml").exists())
        self.assertIn("selftest-run", (self.tmp / "app" / "config.py").read_text())   # {{name}} substituted
        self.assertEqual(out["commands"]["test"], "pytest -q")
        self.assertNotIn("README.md", out["scaffolded"])

    def test_scaffold_passes_policy_gate(self):
        blueprints.apply(self.cfg, "python-lib")
        self.assertEqual([x for x in quality.run_policies(self.cfg) if x["severity"] == "block"], [])


class TestBacklog(Base):
    def test_wip_and_order(self):
        bl = Backlog(self.cfg)
        bl.path = self.tmp / "backlog.json"
        bl.ideas = self.tmp / "ideas"
        bl.ideas.mkdir()
        f = self.tmp / "idea.md"
        f.write_text("idea")
        a, b = bl.add(str(f), 1000), bl.add(str(f))
        self.assertEqual(bl.next_queued()["id"], a["id"])
        self.assertEqual(a["budget_tokens"], 1000)
        bl.update(a["id"], status="escalated")
        self.assertEqual(len(bl.open_items()), 1)          # WIP 1/1 -> the CLI refuses to start the next idea
        self.assertEqual(bl.next_queued()["id"], b["id"])


class TestPromptsAndMetrics(Base):
    def test_prompt_change_detected(self):
        cfg = self.cfg
        if not (cfg.aidlc / "prompts.lock.json").exists():
            bench.lock(cfg)
        self.assertIn("prompts unchanged", bench.status(cfg))
        p = cfg.aidlc / "skills" / "zz-selftest.md"
        p.write_text("temp")
        self.assertIn("added:   skills/zz-selftest.md", bench.status(cfg))
        p.unlink()
        self.assertIn("prompts unchanged", bench.status(cfg))   # lock is untouched by the test

    def test_metrics_summary_handles_empty(self):
        self.assertIsInstance(metrics.summary(self.cfg), str)


if __name__ == "__main__":
    unittest.main()
