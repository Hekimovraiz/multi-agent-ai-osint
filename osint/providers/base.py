"""Provayder adapterlərinin ümumi interfeysi.

Hər AI şirkəti üçün bir adapter yazılır. Adapter yalnız bir işi görür:
standart ChatRequest-i həmin şirkətin API formatına çevirir və cavabı
standart ChatResponse-a qaytarır. Sistemin qalan hissəsi provayderlər
arasındakı fərqləri görmür.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ModelSpec:
    """providers.yaml-dakı bir modelin təsviri ("xadimənin kartoçkası")."""

    provider: str
    name: str
    tier: int = 2                 # 1 = güclü, 2 = orta, 3 = yüngül/sürətli
    rpm: int = 20                 # dəqiqədə sorğu limiti
    rpd: int = 1000               # gündə sorğu limiti
    context: int = 32000          # kontekst uzunluğu (token)
    max_output: int = 2048
    json_mode: bool = False       # response_format=json_object dəstəkləyirmi
    trains_on_data: bool = True   # pulsuz tier göndərilən datanı öyrənmə üçün istifadə edə bilər
    max_concurrent: int = 2
    temperature: float = 0.2
    languages: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)  # boşdursa bütün rollar

    @property
    def id(self) -> str:
        return f"{self.provider}/{self.name}"


@dataclass
class ProviderSpec:
    id: str
    adapter: str
    base_url: str = ""
    api_key_env: str = ""
    enabled: bool = True
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 60.0
    models: list[ModelSpec] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def api_key(self) -> str:
        if not self.api_key_env:
            return ""
        value = os.environ.get(self.api_key_env, "").strip()
        return "" if value.startswith("#") else value

    @property
    def has_credentials(self) -> bool:
        return (not self.api_key_env) or bool(self.api_key)


@dataclass
class ChatRequest:
    messages: list[dict[str, str]]
    temperature: float = 0.2
    max_tokens: int = 2048
    json: bool = False


@dataclass
class ChatResponse:
    text: str
    model_id: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency: float = 0.0
    raw: dict[str, Any] | None = None


class ProviderError(Exception):
    """Ümumi xəta (5xx, timeout) — qısa fasilədən sonra yenidən cəhd edilə bilər."""

    retryable = True

    def __init__(self, message: str, status: int = 0, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class RateLimitError(ProviderError):
    """429 — limit dolub, model müəyyən müddət soyumalıdır."""


class AuthError(ProviderError):
    """401/403 — açar səhvdir və ya icazə yoxdur. Bu run üçün model söndürülür."""

    retryable = False


class ModelNotFoundError(ProviderError):
    """404 / model adı səhvdir — bu run üçün model söndürülür."""

    retryable = False


class BadRequestError(ProviderError):
    """400 — sorğu bu model üçün uyğun deyil (məs. json_mode dəstəklənmir)."""

    retryable = False


class Provider(ABC):
    def __init__(self, spec: ProviderSpec):
        self.spec = spec

    @abstractmethod
    async def chat(self, model: ModelSpec, req: ChatRequest) -> ChatResponse:
        ...

    async def list_models(self) -> list[str]:
        return [m.name for m in self.spec.models]
