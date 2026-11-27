"""OpenAI-uyğun API adapteri.

Groq, Gemini (OpenAI endpoint), Mistral, OpenRouter, Cerebras, GitHub Models,
SambaNova, NVIDIA NIM, Hugging Face Router, Cohere (compatibility API),
Ollama və bir çox başqası eyni formatı dəstəklədiyi üçün bir adapter
onlarla provayderi əhatə edir. Yeni provayder üçün çox vaxt yalnız
providers.yaml-a bir blok əlavə etmək kifayətdir.
"""
from __future__ import annotations

import time

from .. import net
from .base import (
    AuthError,
    BadRequestError,
    ChatRequest,
    ChatResponse,
    ModelNotFoundError,
    ModelSpec,
    Provider,
    ProviderError,
    RateLimitError,
)
from .registry import register_adapter


def _retry_after(headers: dict[str, str]) -> float | None:
    for key in ("retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset"):
        val = headers.get(key)
        if not val:
            continue
        try:
            return float(val.rstrip("s"))
        except ValueError:
            continue
    return None


def raise_for_status(status: int, body: str, headers: dict[str, str], model_id: str) -> None:
    snippet = body[:300].replace("\n", " ")
    if status == 429:
        raise RateLimitError(f"{model_id}: limit doldu (429) {snippet}", status, _retry_after(headers))
    if status in (401, 403):
        raise AuthError(f"{model_id}: icazə xətası ({status}) {snippet}", status)
    if status == 404:
        raise ModelNotFoundError(f"{model_id}: model/endpoint tapılmadı (404) {snippet}", status)
    if status == 400 or status == 422:
        low = body.lower()
        if "rate" in low and "limit" in low:
            raise RateLimitError(f"{model_id}: limit ({status}) {snippet}", status)
        if "model" in low and ("not found" in low or "does not exist" in low or "decommission" in low):
            raise ModelNotFoundError(f"{model_id}: model yoxdur ({status}) {snippet}", status)
        raise BadRequestError(f"{model_id}: səhv sorğu ({status}) {snippet}", status)
    if status == 413:
        raise BadRequestError(f"{model_id}: sorğu çox böyükdür (413)", status)
    raise ProviderError(f"{model_id}: server xətası ({status}) {snippet}", status, _retry_after(headers))


@register_adapter("openai_compat")
class OpenAICompatProvider(Provider):
    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.spec.api_key:
            h["Authorization"] = f"Bearer {self.spec.api_key}"
        h.update(self.spec.headers or {})
        return h

    async def chat(self, model: ModelSpec, req: ChatRequest) -> ChatResponse:
        url = self.spec.base_url.rstrip("/") + "/chat/completions"
        payload: dict = {
            "model": model.name,
            "messages": req.messages,
            "temperature": req.temperature,
            "max_tokens": min(req.max_tokens, model.max_output),
        }
        if req.json and model.json_mode:
            payload["response_format"] = {"type": "json_object"}
        t0 = time.monotonic()
        try:
            resp = await net.post(url, headers=self._headers(), json_body=payload, timeout=self.spec.timeout)
        except net.NetworkError as e:
            raise ProviderError(f"{model.id}: şəbəkə xətası: {e}") from e
        latency = time.monotonic() - t0
        if not resp.ok:
            raise_for_status(resp.status, resp.text, resp.headers, model.id)
        try:
            data = resp.json()
            choice = data["choices"][0]
            text = choice.get("message", {}).get("content") or ""
            if isinstance(text, list):  # bəzi provayderlər content-i hissələrlə qaytarır
                text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
        except Exception as e:
            raise ProviderError(f"{model.id}: cavab formatı anlaşılmadı: {resp.text[:200]}") from e
        if not text.strip():
            raise ProviderError(f"{model.id}: boş cavab")
        usage = data.get("usage") or {}
        return ChatResponse(
            text=text,
            model_id=model.id,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            latency=latency,
            raw=None,
        )

    async def list_models(self) -> list[str]:
        url = self.spec.base_url.rstrip("/") + "/models"
        resp = await net.get(url, headers=self._headers(), timeout=30)
        if not resp.ok:
            raise_for_status(resp.status, resp.text, resp.headers, self.spec.id)
        data = resp.json()
        items = data.get("data", data if isinstance(data, list) else [])
        return sorted(str(m.get("id", m)) if isinstance(m, dict) else str(m) for m in items)
