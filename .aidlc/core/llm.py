"""LLM provider layer. Swap providers by editing get_provider(). MockProvider powers --dry-run."""
import json
import os
import re
import time
from dataclasses import dataclass


@dataclass
class LLMResult:
    text: str
    tokens_in: int
    tokens_out: int


class AnthropicProvider:
    def __init__(self, cfg):
        try:
            import anthropic
        except ImportError:
            raise SystemExit("Install the SDK first:  pip install anthropic pyyaml   (and set ANTHROPIC_API_KEY)")
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("Set ANTHROPIC_API_KEY, or try  --dry-run  to see the flow without an API key.")
        self.client = anthropic.Anthropic()
        self.models = cfg.h("models", default={})
        self.max_out = cfg.h("budget", "max_output_tokens", default=8000)

    def complete(self, system, prompt, tier="default", max_tokens=None, role=None):
        last = None
        for attempt in range(3):
            try:
                resp = self.client.messages.create(
                    model=self.models.get(tier, self.models.get("default")),
                    max_tokens=max_tokens or self.max_out,
                    # system block is cached: same agent prompt + skills are reused across calls (token saving)
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    messages=[{"role": "user", "content": prompt}],
                )
                text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
                return LLMResult(text, resp.usage.input_tokens, resp.usage.output_tokens)
            except Exception as e:  # bounded retry, never an endless loop
                last = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"LLM call failed after 3 attempts: {last}")


# ---------------------------------------------------------------- mock (dry run)
class MockProvider:
    """Deterministic fake agents so the whole pipeline (including one self-heal) can be demoed offline."""

    SPEC = """# Spec: Tiny Calculator
## Goal
A tiny Python calculator library with add and multiply.
## Personas
- P1 - Developer: imports the library and calls add/mul
## Stack
Python 3, standard library only.
## Constraints
No external dependencies.
## Feature: F1 - Add
- Personas: P1
- Acceptance: add(2, 3) returns 5
## Feature: F2 - Multiply
- Personas: P1
- Acceptance: mul(3, 4) returns 12
## Out of scope
UI, deployment.
"""

    def complete(self, system, prompt, tier="default", max_tokens=None, role=None):
        text = getattr(self, f"_{role}", lambda p: "")(prompt)
        return LLMResult(text, len(system + prompt) // 4, len(text) // 4)

    def _clarifier(self, p):
        if "### phase\nrevise" in p:
            return self.SPEC
        if "### answers" in p:
            return json.dumps({"spec": self.SPEC, "project": {"language": "python", "skills": ["python"], "blueprint": "none", "commands": {
                "test": "python -m unittest discover -s tests -t .",
                "check": "python -m compileall -q -x '(\\.aidlc|venv|node_modules|\\.git)' ."}}})
        return json.dumps({"questions": ["Preferred deploy target (or 'manual')?"]})

    def _planner(self, p):
        return json.dumps({
            "features": [{"id": "F1", "name": "Add", "acceptance": ["add(2,3)==5"]},
                         {"id": "F2", "name": "Multiply", "acceptance": ["mul(3,4)==12"]}],
            "tasks": [{"id": "T1", "feature": "F1", "lane": "backend", "personas": ["P1"], "title": "Implement add", "description": "add(a,b)", "deps": [], "files": ["add.py"]},
                      {"id": "T2", "feature": "F2", "lane": "backend", "personas": ["P1"], "title": "Implement mul", "description": "mul(a,b)", "deps": [], "files": ["mul.py"]}]})

    def _builder(self, p):
        if "### violations" in p:   # policy-gate repair: provide the standard hygiene files
            return ('<file path="README.md">\n# Tiny Calculator\nadd and mul.\n</file>\n'
                    '<file path=".gitignore">\n.env\n__pycache__/\n</file>\n<file path=".env.example">\n# no variables needed\n</file>')
        if "### mode\nself_correct" in p:
            return "<summary>nothing to change</summary>"
        tid = re.search(r"^id: (T\d+)", p, re.M)
        tid = tid.group(1) if tid else "T1"
        if tid == "T1":
            return '<file path="add.py">\ndef add(a, b):\n    return a + b\n</file>'
        # deliberate bug so the demo shows the self-heal loop working
        return '<file path="mul.py">\ndef mul(a, b):\n    return a + b\n</file>'

    def _tester(self, p):
        if "### mode\nfill_gaps" in p:
            return ""
        if "### mode\njourney" in p:
            return ('<file path="tests/test_journey_p1.py">\n# covers: P1, F1, F2\nimport unittest\nfrom add import add\nfrom mul import mul\n\n'
                    'class T(unittest.TestCase):\n    def test_flow(self):\n        self.assertEqual(mul(add(1, 2), 4), 12)\n</file>')
        f = re.search(r"feature: (F\d+)", p)
        init = '<file path="tests/__init__.py">\n</file>\n'
        if f and f.group(1) == "F1":
            return init + ('<file path="tests/test_add.py">\n# covers: F1, P1\nimport unittest\nfrom add import add\n\nclass T(unittest.TestCase):\n'
                           '    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n</file>')
        return init + ('<file path="tests/test_mul.py">\n# covers: F2, P1\nimport unittest\nfrom mul import mul\n\nclass T(unittest.TestCase):\n'
                       '    def test_mul(self):\n        self.assertEqual(mul(3, 4), 12)\n</file>')

    def _healer(self, p):
        if "mul" in p:
            return ('<summary>mul used + instead of *; fixed operator</summary>\n'
                    '<file path="mul.py">\ndef mul(a, b):\n    return a * b\n</file>')
        return ""

    def _reviewer(self, p):
        return "[]"

    def _auditor(self, p):
        return json.dumps({"complete": True, "missing": []})

    def _deployer(self, p):
        return '<file path="DEPLOY.md">\n# Deploy\nNo deploy command configured: publish manually (e.g. PyPI or a container).\n</file>'

    def _reflector(self, p):
        return json.dumps([{"text": "When a test fails on an arithmetic result, check the operator in the implementation first.", "tags": ["testing", "python"]}])


def get_provider(cfg, dry_run=False):
    return MockProvider() if dry_run else AnthropicProvider(cfg)


def extract_json(text):
    """Pulls the first JSON object/array out of an LLM reply (handles ``` fences and chatter)."""
    t = re.sub(r"```(?:json)?", "", text)
    dec = json.JSONDecoder()
    for i, ch in enumerate(t):
        if ch in "{[":
            try:
                return dec.raw_decode(t[i:])[0]
            except ValueError:
                continue
    raise ValueError("no JSON found")
