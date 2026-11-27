"""Agentlərin ümumi konteksti və köməkçi funksiyaları."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import Settings
from ..kb.store import KnowledgeBase
from ..providers.base import ChatResponse
from ..providers.router import ModelRouter
from ..textutil import extract_json
from ..tools.base import ToolBox


def fill(template: str, **kw: Any) -> str:
    """str.format əvəzinə: promptlardakı JSON mötərizələrinə toxunmur."""
    for k, v in kw.items():
        template = template.replace("{" + k + "}", str(v))
    return template


@dataclass
class Context:
    kb: KnowledgeBase
    router: ModelRouter
    tools: ToolBox
    settings: Settings
    run_id: int
    topic: str
    target_kind: str = "general"
    languages: list[str] = field(default_factory=list)
    sensitive: bool = False
    on_event: Callable[[str, str, Any], None] | None = None

    def log(self, actor: str, kind: str, detail: Any = "") -> None:
        self.kb.log(self.run_id, actor, kind, detail)
        if self.on_event:
            self.on_event(actor, kind, detail)


class JsonReplyError(Exception):
    pass


async def ask_json(
    ctx: Context,
    role: str,
    system: str,
    user: str,
    *,
    max_tokens: int = 1500,
    history: list[dict[str, str]] | None = None,
    avoid_providers: set[str] | None = None,
    use_cache: bool = True,
) -> tuple[Any, ChatResponse]:
    """Modeldən JSON cavab alır. Cavab JSON deyilsə, bir dəfə düzəliş istəyir, sonra başqa provayderə keçir."""
    messages = [{"role": "system", "content": system}] + (history or []) + [{"role": "user", "content": user}]
    avoid = set(avoid_providers or set())
    last_text = ""
    for attempt in range(3):
        resp = await ctx.router.complete(
            role, messages, json=True, sensitive=ctx.sensitive, max_tokens=max_tokens,
            avoid_providers=avoid, use_cache=use_cache and attempt == 0,
        )
        last_text = resp.text
        try:
            return extract_json(resp.text), resp
        except ValueError:
            provider = resp.model_id.split("/")[0]
            ctx.log(role, "bad_json", {"model": resp.model_id, "text": resp.text[:200]})
            if attempt == 0:
                messages = messages + [
                    {"role": "assistant", "content": resp.text[:3000]},
                    {"role": "user", "content": "Your reply was not valid JSON. Reply again with ONLY the JSON object, nothing else."},
                ]
            else:
                avoid.add(provider)
    raise JsonReplyError(f"{role}: model JSON qaytarmadı: {last_text[:200]}")
