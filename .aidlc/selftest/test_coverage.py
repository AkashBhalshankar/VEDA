"""Self-test for the persona/coverage guarantees. Run:  python -m unittest discover -s .aidlc/selftest"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import coverage as C  # noqa: E402

SPEC = """# Spec: Shop
## Personas
- P1 - Customer: buys things
- P2 - Admin: manages catalogue
## Feature: F1 - Catalogue
- Personas: P1, P2
## Screen: S1 - Product list (persona P1, feature F1)
- list
## Screen: S2 - Catalogue admin (persona P2, feature F1)
- edit
"""


def good_plan(model):
    plan = {"features": [{"id": "F1"}], "tasks": [
        {"id": "T1", "feature": "F1", "lane": "ux", "personas": ["P1"], "screens": ["S1"], "deps": []},
        {"id": "T2", "feature": "F1", "lane": "frontend", "personas": ["P1"], "screens": ["S1"], "deps": ["T1"]},
        {"id": "T3", "feature": "F1", "lane": "backend", "deps": []},
        {"id": "T4", "feature": "F1", "lane": "frontend", "personas": ["P2"], "screens": ["S2"], "deps": ["T5"]},
        {"id": "T5", "feature": "F1", "lane": "ux", "personas": ["P2"], "screens": ["S2"], "deps": []}]}
    C.normalize_plan(model, plan)
    return plan


class T(unittest.TestCase):
    def setUp(self):
        self.m = C.parse_spec(SPEC)

    def test_parse_and_lint(self):
        self.assertEqual(set(self.m["personas"]), {"P1", "P2"})
        self.assertEqual(self.m["screens"]["S1"]["personas"], ["P1"])
        self.assertEqual(self.m["screens"]["S2"]["features"], ["F1"])
        self.assertEqual(C.lint_spec(self.m), [])

    def test_lint_catches_unserved_persona(self):
        bad = C.parse_spec(SPEC.replace("- Personas: P1, P2", "- Personas: P1"))
        self.assertTrue(any("P2" in e for e in C.lint_spec(bad)))

    def test_good_plan_has_no_gaps(self):
        self.assertEqual(C.plan_gaps(self.m, good_plan(self.m)), [])

    def test_missing_persona_screen_work_is_caught(self):
        plan = good_plan(self.m)
        plan["tasks"] = [t for t in plan["tasks"] if t["id"] not in ("T4", "T5")]
        self.assertTrue(any("S2" in e for e in C.plan_gaps(self.m, plan)))

    def test_lint_requires_a_screen_per_persona(self):
        bad = C.parse_spec(SPEC.split("## Screen: S2")[0])
        self.assertTrue(any("persona P2 has no screen" in e for e in C.lint_spec(bad)))

    def test_screen_needs_ux_and_frontend_dependency(self):
        plan = good_plan(self.m)
        plan["tasks"][1]["deps"] = []
        self.assertTrue(any("must depend on the ux task" in e for e in C.plan_gaps(self.m, plan)))
        plan = good_plan(self.m)
        plan["tasks"] = [t for t in plan["tasks"] if t["id"] != "T1"]
        self.assertTrue(any("no 'ux' lane task" in e for e in C.plan_gaps(self.m, plan)))

    def test_dropped_feature_is_caught(self):
        plan = good_plan(self.m)
        plan["features"] = []
        self.assertTrue(any("drops spec feature F1" in e for e in C.plan_gaps(self.m, plan)))

    def test_matrix_requires_build_and_pair_marker(self):
        plan = good_plan(self.m)
        tasks = [{**t, "status": "done"} for t in plan["tasks"]]
        rows = C.matrix(self.m, tasks, [{"F1", "P1"}, {"S1"}])
        self.assertEqual({(r.get("persona"), r["tested"]) for r in rows if r["kind"] != "screen"}, {("P1", True), ("P2", False)})
        self.assertEqual(len(C.gaps(rows)), 2)   # F1 x P2 untested + screen S2 untested


if __name__ == "__main__":
    unittest.main()
