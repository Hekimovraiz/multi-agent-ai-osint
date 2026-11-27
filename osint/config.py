"""Konfiqurasiyanın yüklənməsi (settings.yaml, providers.yaml, room_templates.yaml, .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"


def load_env() -> None:
    """.env faylını oxuyur (öz sadə parserimiz; əlavə paket tələb etmir)."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    # Öz parserimiz: "KEY=   # şərh" sətrini boş dəyər kimi oxuyur (python-dotenv bunu səhv oxuyur)
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if value.startswith("#"):
            value = ""
        elif not value.startswith(("'", '"')) and " #" in value:
            value = value.split(" #", 1)[0]
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def load_yaml(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass
class Budget:
    """Bir araşdırma üçün limitlər: sistemin sonsuz işləməsinin qarşısını alır."""

    max_llm_calls: int = 300
    max_tool_calls: int = 400
    max_tasks: int = 60
    max_depth: int = 2
    max_minutes: float = 30.0
    worker_steps: int = 6


@dataclass
class Settings:
    mode: str = "standard"
    max_workers: int = 8
    report_language: str = "az"
    budget: Budget = field(default_factory=Budget)
    saturation_window: int = 3
    verify_max_facts: int = 25
    llm_cache_ttl_hours: float = 24.0
    tool_cache_ttl_hours: float = 12.0
    observation_max_chars: int = 5000
    db_path: str = str(DATA_DIR / "osint.db")
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, mode: str | None = None) -> "Settings":
        data = load_yaml("settings.yaml")
        mode = mode or data.get("default_mode", "standard")
        modes = data.get("modes", {})
        mode_cfg = modes.get(mode, {})
        budget = Budget(**{k: v for k, v in mode_cfg.get("budget", {}).items() if k in Budget.__dataclass_fields__})
        s = cls(
            mode=mode,
            max_workers=int(mode_cfg.get("max_workers", data.get("max_workers", 8))),
            report_language=data.get("report_language", "az"),
            budget=budget,
            saturation_window=int(data.get("saturation_window", 3)),
            verify_max_facts=int(mode_cfg.get("verify_max_facts", data.get("verify_max_facts", 25))),
            llm_cache_ttl_hours=float(data.get("llm_cache_ttl_hours", 24)),
            tool_cache_ttl_hours=float(data.get("tool_cache_ttl_hours", 12)),
            observation_max_chars=int(data.get("observation_max_chars", 5000)),
            raw=data,
        )
        if data.get("db_path"):
            s.db_path = str((ROOT / data["db_path"]).resolve())
        return s
