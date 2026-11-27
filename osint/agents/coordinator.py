"""Koordinator ("ev sahibi"): evin planını çəkir və yeni izləri süzgəcdən keçirir."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import load_yaml
from .base import Context, JsonReplyError, ask_json, fill
from .prompts import COORDINATOR_PLAN_SYSTEM, COORDINATOR_TRIAGE_SYSTEM


@dataclass
class Lead:
    room: str
    objective: str
    depth: int
    parent_id: int | None


def _clean_room(name: str) -> str:
    name = re.sub(r"[^\w]+", "_", (name or "general").strip().lower()).strip("_")
    return name[:40] or "general"


def template_rooms(kind: str, topic: str) -> list[dict]:
    templates = load_yaml("room_templates.yaml")
    rooms = templates.get(kind) or templates.get("general") or [{"room": "overview", "objective": "{topic}: ümumi icmal"}]
    return [{"room": r["room"], "objective": r["objective"].replace("{topic}", topic)} for r in rooms]


async def plan_rooms(ctx: Context, max_rooms: int) -> list[dict]:
    """Mövzunu paralel işlənə bilən otaqlara bölür. Model işləməsə, şablonu birbaşa istifadə edir."""
    base = template_rooms(ctx.target_kind, ctx.topic)
    min_rooms = min(3, max_rooms)
    template_text = "\n".join(f"- {r['room']}: {r['objective']}" for r in base)
    user = (
        f"MAIN TOPIC: {ctx.topic}\nTOPIC TYPE: {ctx.target_kind}\n"
        f"RELEVANT SOURCE LANGUAGES: {', '.join(ctx.languages) or 'en'}\n\n"
        f"Typical rooms for this type:\n{template_text}"
    )
    system = fill(COORDINATOR_PLAN_SYSTEM, min_rooms=min_rooms, max_rooms=max_rooms)
    try:
        data, resp = await ask_json(ctx, "coordinator", system, user, max_tokens=1500)
        rooms = []
        for r in data.get("rooms", []) if isinstance(data, dict) else []:
            obj = str(r.get("objective", "")).strip()
            if len(obj) > 8:
                rooms.append({"room": _clean_room(r.get("room", "")), "objective": obj})
        if len(rooms) >= min_rooms:
            ctx.log("coordinator", "plan", {"model": resp.model_id, "rooms": len(rooms)})
            return rooms[:max_rooms]
    except JsonReplyError as e:
        ctx.log("coordinator", "plan_fallback", str(e))
    ctx.log("coordinator", "plan_template", {"rooms": len(base)})
    return base[:max_rooms]


async def triage_leads(ctx: Context, leads: list[Lead], existing_objectives: list[str]) -> list[Lead]:
    """Agentlərin təklif etdiyi yeni izlərdən mövzuya aid olanları seçir."""
    if not leads:
        return []
    listing = "\n".join(f"{i}. [{l.room}] {l.objective}" for i, l in enumerate(leads, 1))
    existing = "\n".join(f"- {o}" for o in existing_objectives[-40:])
    user = f"MAIN TOPIC: {ctx.topic}\n\nEXISTING TASKS:\n{existing}\n\nPROPOSED LEADS:\n{listing}"
    try:
        data, _ = await ask_json(ctx, "coordinator", COORDINATOR_TRIAGE_SYSTEM, user, max_tokens=300)
        ids = data.get("accept", []) if isinstance(data, dict) else data
        picked = []
        for i in ids or []:
            try:
                idx = int(i) - 1
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(leads):
                picked.append(leads[idx])
        return picked
    except JsonReplyError:
        # Model işləmirsə: mövzu sözlərini ehtiva edən izləri qəbul et
        words = {w for w in re.findall(r"\w{4,}", ctx.topic.lower())}
        return [l for l in leads if words & set(re.findall(r"\w{4,}", l.objective.lower()))][:3]
