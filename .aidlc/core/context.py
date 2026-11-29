"""Context engineering: every agent gets only the slice of context it needs, within a hard cap."""
import json
import re

from .tools import read_files, repo_map


ROLE_SKILLS = {"builder": ["coding"], "tester": ["testing"], "healer": ["config-debugging", "testing"], "deployer": ["deploy"]}


class ContextBuilder:
    def __init__(self, cfg, state, learner, harness):
        self.cfg, self.state, self.learner, self.harness = cfg, state, learner, harness

    # ---- system prompt = agent prompt + relevant skills (stable -> cacheable) ----
    def system_for(self, role):
        parts = [(self.cfg.aidlc / "agents" / f"{role}.md").read_text(encoding="utf-8")]
        names = list(self.cfg.project.get("skills", [])) + ROLE_SKILLS.get(role, [])
        if role in ("planner", "reviewer", "auditor", "clarifier", "reflector"):
            names = [n for n in names if n in ROLE_SKILLS.get(role, [])]
        for n in dict.fromkeys(names):
            p = self.cfg.aidlc / "skills" / f"{n}.md"
            if p.exists():
                parts.append(f"# Skill: {n}\n" + p.read_text(encoding="utf-8"))
        return "\n\n".join(parts)

    # ---- spec slicing ----
    def spec_slice(self, feature_id=None, screen_ids=()):
        if not self.cfg.spec_path.exists():
            return "(no spec yet)"
        spec = self.cfg.spec_path.read_text(encoding="utf-8")
        if not feature_id:
            return spec
        chunks = re.split(r"(?m)^(?=## )", spec)
        def wanted(c):
            head = c.splitlines()[0] if c.strip() else ""
            if c.startswith("## Feature"):
                return bool(re.match(rf"## Feature:?\s*{re.escape(feature_id)}\b", c))
            if c.startswith("## Screen"):
                return bool(re.search(rf"\b{re.escape(feature_id)}\b", head)) or any(sid in head for sid in screen_ids)
            return True  # global sections (Goal, Personas, Stack, ...)
        keep = [c for c in chunks if wanted(c)]
        return "".join(keep)

    def build(self, role, task=None, feature=None, extra=None):
        cap = self.cfg.h("context", "max_chars", role, default=self.cfg.h("context", "max_chars", "default", default=24000))
        fmax = self.cfg.h("context", "file_max_chars", default=6000)
        fid = (task or {}).get("feature") or (feature or {}).get("id")
        sections = []
        if role in ("planner", "clarifier", "auditor", "reviewer"):
            sections.append(("spec", self.spec_slice(None)))
        else:
            sections.append(("spec", self.spec_slice(fid, (task or {}).get("screens") or ())))
        if task:
            sections.append(("task", "\n".join(f"{k}: {task.get(k)}" for k in ("id", "feature", "lane", "personas", "screens", "title", "description", "files", "reads", "acceptance") if task.get(k) is not None)))
        if feature:
            sections.append(("feature", f"feature: {feature['id']}\nname: {feature.get('name')}\nacceptance: {feature.get('acceptance')}"))
        if role in ("planner", "builder", "tester", "healer", "reviewer", "auditor", "deployer"):
            sections.append(("repo_map", repo_map(self.cfg.root, self.cfg.h("context", "repo_map_max_entries", default=120))))
        sc = self.cfg.project.get("scaffolded") or []
        if sc and role in ("planner", "builder", "tester", "deployer"):
            sections.append(("scaffold", f"Provided by blueprint '{self.cfg.project.get('blueprint')}' - already exists, EXTEND it, do not recreate:\n"
                             + "\n".join(f"- {x}" for x in sc[:40]) + f"\nNotes: {self.cfg.project.get('blueprint_notes', '')}"))
        lane = (task or {}).get("lane")
        if lane and (self.cfg.aidlc / "skills" / f"lane-{lane}.md").exists():
            sections.append(("lane_guide", (self.cfg.aidlc / "skills" / f"lane-{lane}.md").read_text(encoding="utf-8")))
        rel = ((task or {}).get("files") or (self.state.feature_files(fid) if fid else [])) + list((task or {}).get("reads") or [])
        if rel and role in ("builder", "tester", "healer"):
            sections.append(("files", read_files(self.harness, rel, fmax)))
        hints = self.state.data.get("hints", [])[-3:]
        if hints and role in ("builder", "healer", "planner"):
            sections.append(("user_hints", "\n".join(f"- {h}" for h in hints)))
        seed = " ".join(str(v) for _, v in sections) + " " + " ".join(str(v) for v in (extra or {}).values())[:1500]
        lessons = self.learner.relevant(seed, self.cfg.h("context", "lessons_top_k", default=5))
        if lessons:
            sections.append(("lessons_learned", "\n".join(f"- {l}" for l in lessons)))
        for k, v in (extra or {}).items():
            sections.append((k, v if isinstance(v, str) else json.dumps(v)))
        out, used = [], 0
        for name, body in sections:
            if not body:
                continue
            block = f"### {name}\n{body}\n"
            if used + len(block) > cap:
                block = block[: max(0, cap - used)] + "\n...[context cap reached]\n"
            out.append(block)
            used += len(block)
            if used >= cap:
                break
        return "\n".join(out)
