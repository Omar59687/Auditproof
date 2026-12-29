"""Thin OpenAI-compatible client for local Ollama (or any swappable LLM endpoint)."""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from openai import APITimeoutError, InternalServerError, OpenAI, RateLimitError

from auditproof.config import Settings

_RETRY_DELAYS = (2, 4, 8, 16)


def _retry_after_delay(exc: RateLimitError, base_delay: float) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers or not hasattr(headers, "items"):
        return base_delay
    raw = next(
        (value for key, value in headers.items() if str(key).lower() == "retry-after"),
        None,
    )
    if raw is None:
        return base_delay
    try:
        parsed = float(raw)
    except (TypeError, ValueError):
        return base_delay
    if not math.isfinite(parsed) or parsed <= 0:
        return base_delay
    return max(base_delay, min(parsed + 1.0, 65.0))


class LLMClient:
    """Minimal wrapper over the OpenAI SDK pointed at local Ollama by default."""

    def __init__(
        self,
        settings: Settings,
        client: OpenAI | None = None,
        embed_client: OpenAI | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._client = client or OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=settings.llm_timeout_seconds,
        )
        if embed_client is not None:
            self._embed_client = embed_client
        elif settings.embed_base_url:
            self._embed_client = OpenAI(
                base_url=settings.embed_base_url,
                api_key=settings.embed_api_key or "ollama",
                timeout=settings.llm_timeout_seconds,
            )
        else:
            self._embed_client = self._client
        self._sleep_fn = sleep_fn
        self._last_complete_at: float | None = None

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        think: bool | None = None,
        json_mode: bool = False,
    ) -> str:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        target_model = model or self.settings.llm_model
        is_ollama = "11434" in self.settings.llm_base_url or "ollama" in self.settings.llm_base_url.lower()
        is_gemini = "generativelanguage.googleapis.com" in self.settings.llm_base_url.lower()
        is_gemini3 = is_gemini and target_model.lower().startswith("gemini-3")
        is_gpt_oss = "gpt-oss" in target_model.lower()

        effective_max_tokens = (
            self.settings.llm_max_tokens if max_tokens is None else max_tokens
        )
        effective_temperature = temperature
        cfg_effort = (self.settings.llm_reasoning_effort or "").strip().lower() or None

        if is_gemini3 or is_gpt_oss:
            # Gemini 3 and gpt-oss count thinking tokens inside max_tokens, so 1536 truncates JSON.
            effective_max_tokens = max(effective_max_tokens, 4096)

        kwargs: dict[str, object] = {
            "model": target_model,
            "messages": messages,
            "temperature": effective_temperature,
            "max_tokens": effective_max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        # Ollama's OpenAI-compatible /v1/chat/completions honors reasoning_effort
        # ("none" / "low" / "medium" / "high") and keeps reasoning separate from content.
        extra_body: dict[str, object] = {}
        if think is False:
            kwargs["reasoning_effort"] = "low" if is_gpt_oss else "none"
        elif think is True:
            kwargs["reasoning_effort"] = (
                cfg_effort if cfg_effort in {"low", "medium", "high"} else "low"
            )
            effective_max_tokens = max(effective_max_tokens, 4096)
            if self.settings.llm_temperature is not None:
                effective_temperature = self.settings.llm_temperature
        else:
            if cfg_effort == "none":
                kwargs["reasoning_effort"] = "low" if is_gpt_oss else "none"
            elif cfg_effort in {"low", "medium", "high"}:
                kwargs["reasoning_effort"] = cfg_effort
                effective_max_tokens = max(effective_max_tokens, 4096)
                if self.settings.llm_temperature is not None:
                    effective_temperature = self.settings.llm_temperature
            elif is_gemini3 or is_gpt_oss:
                kwargs["reasoning_effort"] = "low"
            elif is_ollama and target_model.lower().startswith("qwen3") and temperature == 0.0:
                # Qwen3 thinking mode burns tokens / loops under greedy decoding on Ollama.
                kwargs["reasoning_effort"] = "none"

        kwargs["temperature"] = effective_temperature
        kwargs["max_tokens"] = effective_max_tokens
        if is_ollama:
            extra_body["options"] = {"num_ctx": self.settings.llm_num_ctx}
        if extra_body:
            kwargs["extra_body"] = extra_body

        if self.settings.llm_min_interval_seconds > 0 and self._last_complete_at is not None:
            remaining = self.settings.llm_min_interval_seconds - (time.monotonic() - self._last_complete_at)
            if remaining > 0:
                self._sleep_fn(remaining)

        self._last_complete_at = time.monotonic()
        for attempt in range(len(_RETRY_DELAYS) + 1):
            try:
                response = self._client.chat.completions.create(**kwargs)  # type: ignore[arg-type]
                break
            except (RateLimitError, InternalServerError, APITimeoutError) as exc:
                if attempt >= len(_RETRY_DELAYS):
                    raise
                delay = float(_RETRY_DELAYS[attempt])
                if isinstance(exc, RateLimitError):
                    delay = _retry_after_delay(exc, delay)
                self._sleep_fn(delay)

        content = response.choices[0].message.content
        if content is None:
            raise ValueError("LLM returned empty content.")
        return content.strip()

    def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        if not texts:
            return []
        response = self._embed_client.embeddings.create(
            model=model or self.settings.embed_model,
            input=texts,
        )
        return [item.embedding for item in response.data]

    def list_models(self) -> list[str]:
        response = self._client.models.list()
        return [m.id for m in response.data]
