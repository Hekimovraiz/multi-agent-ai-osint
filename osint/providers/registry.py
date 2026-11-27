"""Adapter reyestri və providers.yaml-ın oxunması.

Yeni adapter növü əlavə etmək:

    from osint.providers.registry import register_adapter
    from osint.providers.base import Provider

    @register_adapter("my_api")
    class MyProvider(Provider):
        async def chat(self, model, req): ...

Sonra providers.yaml-da `adapter: my_api` yazmaq kifayətdir.
"""
from __future__ import annotations

import importlib
from typing import Any, Callable

from .base import ModelSpec, Provider, ProviderSpec

ADAPTERS: dict[str, type[Provider]] = {}
_BUILTIN_MODULES = ("osint.providers.openai_compat", "osint.providers.fake")


def register_adapter(name: str) -> Callable[[type[Provider]], type[Provider]]:
    def deco(cls: type[Provider]) -> type[Provider]:
        ADAPTERS[name] = cls
        return cls

    return deco


def _ensure_builtins() -> None:
    for mod in _BUILTIN_MODULES:
        importlib.import_module(mod)


def load_discovered() -> dict[str, list[dict]]:
    """`python -m osint sync` ilə tapılmış işlək modellər (config/models_discovered.yaml)."""
    from ..config import load_yaml

    return load_yaml("models_discovered.yaml") or {}


def parse_providers(data: dict[str, Any], use_discovered: bool = True) -> list[ProviderSpec]:
    defaults = data.get("model_defaults", {}) or {}
    discovered = load_discovered() if use_discovered else {}
    specs: list[ProviderSpec] = []
    for pid, pcfg in (data.get("providers") or {}).items():
        pcfg = dict(pcfg or {})
        models_cfg = pcfg.pop("models", []) or []
        if discovered.get(pid):
            models_cfg = discovered[pid]
        pdefaults = {**defaults, **(pcfg.pop("model_defaults", {}) or {})}
        known = set(ProviderSpec.__dataclass_fields__) - {"id", "models", "extra"}
        spec = ProviderSpec(
            id=pid,
            adapter=pcfg.get("adapter", "openai_compat"),
            **{k: v for k, v in pcfg.items() if k in known and k != "adapter"},
            extra={k: v for k, v in pcfg.items() if k not in known and k != "adapter"},
        )
        for m in models_cfg:
            if isinstance(m, str):
                m = {"name": m}
            merged = {**pdefaults, **m}
            fields = set(ModelSpec.__dataclass_fields__) - {"provider"}
            spec.models.append(ModelSpec(provider=pid, **{k: v for k, v in merged.items() if k in fields}))
        specs.append(spec)
    return specs


def build_providers(specs: list[ProviderSpec], only_with_keys: bool = True) -> dict[str, Provider]:
    _ensure_builtins()
    out: dict[str, Provider] = {}
    for spec in specs:
        if not spec.enabled:
            continue
        if only_with_keys and not spec.has_credentials:
            continue
        cls = ADAPTERS.get(spec.adapter)
        if cls is None:
            raise ValueError(f"'{spec.id}' üçün naməlum adapter: {spec.adapter}. Mövcud: {sorted(ADAPTERS)}")
        out[spec.id] = cls(spec)
    return out
