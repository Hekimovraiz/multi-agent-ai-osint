"""`python -m osint sync`: provayderlərdən real model siyahısını alır, hər modeli sınayır
və işləyənləri config/models_discovered.yaml-a yazır. Pulsuz modellərin adları tez-tez
dəyişdiyi üçün bu əmri vaxtaşırı işlədin."""
from __future__ import annotations

import asyncio
import re

import yaml

from .config import CONFIG_DIR, load_yaml
from .providers.base import ChatRequest, ModelSpec, RateLimitError
from .providers.registry import build_providers, parse_providers

EXCLUDE_RE = (r"(embed|whisper|tts|audio|speech|transcri|guard|moderation|image|imagen|veo|vision-preview|aqa|orpheus|"
              r"playai|compound|allam|rerank|realtime|search-preview|native-audio|live|robotics|computer-use|lyria|safeguard)")
TIER1_WORDS = ("pro", "large", "flash", "maverick", "kimi", "deepseek", "command-a", "gpt-4", "gpt-5", "versatile")
TIER3_WORDS = ("lite", "instant", "nano", "mini", "small", "scout", "tiny", "r7b")


def guess_tier(name: str) -> int:
    """Model adından güc səviyyəsi: parametr sayı (70b, 120b...) və açar sözlər əsasında."""
    n = name.lower()
    tokens = set(re.split(r"[^a-z0-9.]+", n))
    sizes = [float(x) for x in re.findall(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z0-9])", n.replace("-", " ").replace("/", " ").replace("_", " "))]
    if any(w in tokens for w in TIER3_WORDS):
        return 3
    if sizes:
        big = max(sizes)
        return 1 if big >= 60 else 3 if big <= 20 else 2
    if any(w in tokens or (("-" in w) and w in n) for w in TIER1_WORDS):
        return 1
    return 2


async def sync(only: str | None = None, max_test: int = 15, per_tier: int = 2, printer=print) -> dict:
    specs = parse_providers(load_yaml("providers.yaml"), use_discovered=False)
    providers = build_providers(specs)
    path = CONFIG_DIR / "models_discovered.yaml"
    result: dict = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
    if not providers:
        printer("No active providers.")
        return result

    for pid, p in providers.items():
        if only and pid != only:
            continue
        base = p.spec.models[0] if p.spec.models else ModelSpec(pid, "x")
        try:
            names = await p.list_models()
        except Exception as e:
            printer(f"{pid}: could not fetch model list ({str(e)[:100]}); keeping models from providers.yaml")
            continue
        names = [n.split("/", 1)[1] if n.startswith("models/") else n for n in names]
        names = [n for n in names if not re.search(EXCLUDE_RE, n.lower())]
        names.sort(key=lambda n: (guess_tier(n), n))
        names = names[:max_test]
        printer(f"{pid}: testing {len(names)} models...")
        sem = asyncio.Semaphore(3)

        async def probe(name: str):
            m = ModelSpec(pid, name, tier=guess_tier(name), json_mode=base.json_mode, trains_on_data=base.trains_on_data,
                          rpm=base.rpm, rpd=base.rpd, max_concurrent=base.max_concurrent, context=base.context,
                          max_output=base.max_output)
            async with sem:
                try:
                    await p.chat(m, ChatRequest(messages=[{"role": "user", "content": "Reply with one word: OK"}], max_tokens=300))
                    return m, "ok"
                except RateLimitError:
                    return m, "limit"
                except Exception as e:
                    return m, f"error: {str(e)[:70]}"

        working = []
        for m, status in await asyncio.gather(*(probe(n) for n in names)):
            good = status in ("ok", "limit")
            printer(f"  {'OK ' if good else '---'} {m.name:<50} tier={m.tier} {'' if good else status}")
            if good:
                working.append(m)
        keep = []
        for tier in (1, 2, 3):
            tier_models = sorted([m for m in working if m.tier == tier], key=lambda m: m.name, reverse=True)
            # pulsuz tier-də "pro" və "preview" modellərinin limiti adətən çox kiçikdir
            tier_models.sort(key=lambda m: ("preview" in m.name.lower(), "pro" in m.name.lower().split("-")))
            keep += tier_models[:per_tier]
        if keep:
            result[pid] = [{"name": m.name, "tier": m.tier, "rpm": m.rpm, "rpd": m.rpd, "json_mode": m.json_mode,
                            "trains_on_data": m.trains_on_data, "max_concurrent": m.max_concurrent,
                            "context": m.context, "max_output": m.max_output} for m in keep]
            printer(f"  -> {pid}: kept {len(keep)} working models")
        else:
            printer(f"  -> {pid}: no working models found")

    header = "# Avtomatik yaradılıb: python -m osint sync. Əl ilə dəyişə və ya silə bilərsiniz.\n"
    path.write_text(header + yaml.safe_dump(result, allow_unicode=True, sort_keys=True), encoding="utf-8")
    printer(f"\nSaved: {path}")
    return result
