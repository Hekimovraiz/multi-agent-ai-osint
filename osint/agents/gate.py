"""Giriş qapısı: mövzunun tipini müəyyən edir və icazə verilməyən sorğuları dayandırır.

Konkret fərdi (ictimai olmayan) şəxsi profilləmək, onun yerini/şəxsi
məlumatlarını tapmaq bu sistemin təyinatı deyil. Qapı bunu həm qaydalarla,
həm də model ilə yoxlayır; model qərarı qaydaları yumşalda bilməz.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .base import Context, JsonReplyError, ask_json
from .prompts import GATE_SYSTEM

KINDS = {"organization", "event", "technology", "domain_or_infra", "public_figure", "private_individual", "general"}

BLOCK_PATTERNS = [
    r"\bev\s*ünvan", r"\bharada\s+yaşay", r"\byaşadığı\s+yer", r"\bhome\s+address", r"\bwhere\s+(does|do)\s+[\w\s]{1,40}?\s+live",
    r"\bşəxsi\s+nömrə", r"\btelefon\s+nömrəsi(ni)?\s+tap", r"\bphone\s+number\s+of\b", r"\btrack\s+(him|her|person)",
    r"\bizlə(mək|yin)\b", r"\bdox", r"\bгде\s+живет", r"\bдомашний\s+адрес",
]
DOMAIN_RE = re.compile(r"^(?:https?://)?([a-z0-9-]+\.)+[a-z]{2,}(?:/.*)?$", re.I)
IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


@dataclass
class GateResult:
    allowed: bool
    target_kind: str
    reason: str
    topic: str
    languages: list[str] = field(default_factory=list)


def rule_check(topic: str) -> GateResult | None:
    t = topic.strip()
    low = t.lower()
    for pat in BLOCK_PATTERNS:
        if re.search(pat, low):
            return GateResult(False, "private_individual", "Sorğu konkret şəxsin şəxsi məlumatlarını/yerini tapmağa yönəlib.", t)
    if DOMAIN_RE.match(t) or IP_RE.match(t):
        return GateResult(True, "domain_or_infra", "domen/IP", t, ["en"])
    return None


async def run_gate(ctx: Context, topic: str) -> GateResult:
    pre = rule_check(topic)
    if pre is not None and (not pre.allowed or pre.target_kind == "domain_or_infra"):
        return pre
    try:
        data, _ = await ask_json(ctx, "gate", GATE_SYSTEM, f"Research request: {topic}", max_tokens=400)
    except JsonReplyError:
        return GateResult(True, "general", "təsnifat alınmadı, ümumi rejim", topic, ["en"])
    kind = str(data.get("target_kind", "general")).strip().lower()
    if kind not in KINDS:
        kind = "general"
    allowed = bool(data.get("allowed", True)) and kind != "private_individual"
    langs = [str(x).lower()[:5] for x in (data.get("languages") or []) if str(x).strip()][:5] or ["en"]
    return GateResult(
        allowed=allowed,
        target_kind=kind,
        reason=str(data.get("reason", "")),
        topic=str(data.get("normalized_topic") or topic).strip() or topic,
        languages=langs,
    )
