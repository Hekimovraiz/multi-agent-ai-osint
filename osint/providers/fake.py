"""Test və demo üçün saxta provayder (internet və API açarı tələb etmir).

`script` funksiyası verilirsə, cavabları o yaradır; əks halda sadə
qaydalarla rol üzrə JSON cavablar qaytarır. Real API-yə qoşulmadan
bütün sistemin (koordinasiya, fallback, KB, hesabat) işləməsini yoxlamaq üçündür.
"""
from __future__ import annotations

import asyncio
import json
from typing import Callable

from .base import ChatRequest, ChatResponse, ModelSpec, Provider, ProviderError, RateLimitError
from .registry import register_adapter

ScriptFn = Callable[[ModelSpec, ChatRequest], str]


@register_adapter("fake")
class FakeProvider(Provider):
    script: ScriptFn | None = None
    fail_plan: dict[str, list[str]] = {}

    async def chat(self, model: ModelSpec, req: ChatRequest) -> ChatResponse:
        await asyncio.sleep(0.01)
        plan = self.fail_plan.get(model.id) or self.spec.extra.get("fail_plan", {}).get(model.name)
        if plan:
            action = plan.pop(0)
            if action == "429":
                raise RateLimitError(f"{model.id}: fake 429", 429, retry_after=0.05)
            if action == "500":
                raise ProviderError(f"{model.id}: fake 500", 500)
        fn = type(self).script
        text = fn(model, req) if fn else default_script(model, req)
        return ChatResponse(text=text, model_id=model.id, latency=0.01)


def default_script(model: ModelSpec, req: ChatRequest) -> str:
    system = req.messages[0]["content"] if req.messages else ""
    if "ROLE: GATE" in system:
        return json.dumps({"target_kind": "general", "allowed": True, "reason": "demo"})
    if "ROLE: COORDINATOR_PLAN" in system:
        return json.dumps({
            "topic_type": "general",
            "rooms": [
                {"room": "overview", "objective": "Mövzunun ümumi icmalını tap"},
                {"room": "news", "objective": "Son xəbərləri tap"},
            ],
        })
    if "ROLE: COORDINATOR_TRIAGE" in system:
        return json.dumps({"accept": []})
    if "ROLE: WORKER" in system:
        return json.dumps({"thought": "demo", "action": "finish", "args": {"facts": [], "leads": [], "summary": "demo"}})
    if "ROLE: VERIFIER" in system:
        return json.dumps({"verdict": "supported", "note": "demo"})
    if "ROLE: ANALYST" in system:
        return "## Xülasə\n\nDemo hesabat."
    return "{}"
