"""Thin wrapper: build context -> call model -> account tokens -> log."""
from .llm import extract_json


class Runner:
    def __init__(self, cfg, state, harness, provider, ctx):
        self.cfg, self.state, self.harness, self.provider, self.ctx = cfg, state, harness, provider, ctx

    def call(self, role, task=None, feature=None, extra=None, tier=None, max_tokens=None):
        tid = (task or {}).get("id") or (feature or {}).get("id")
        self.harness.check_budget(tid)
        tier = tier or self.cfg.h("role_tier", role, default="default")
        res = self.provider.complete(system=self.ctx.system_for(role), prompt=self.ctx.build(role, task, feature, extra),
                                     tier=tier, max_tokens=max_tokens, role=role)
        self.state.add_tokens(res.tokens_in, res.tokens_out, tid)
        self.state.log("agent_call", role=role, ref=tid, tier=tier, tokens_in=res.tokens_in, tokens_out=res.tokens_out)
        return res.text

    def call_json(self, role, **kw):
        text = self.call(role, **kw)
        try:
            return extract_json(text)
        except ValueError:  # one cheap repair attempt, then give up (no loops)
            extra = dict(kw.get("extra") or {})
            extra["format_error"] = "Your previous reply was not valid JSON. Reply with JSON only."
            kw["extra"] = extra
            return extract_json(self.call(role, **kw))
