"""Thin OpenAI-compatible client for local Ollama (or any swappable LLM endpoint)."""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

from auditproof.config import Settings

logger = logging.getLogger(__name__)

_RETRY_DELAYS = (2, 4, 8, 16)
_LOCAL_RETRY_DELAYS = (1.0,)


def _enter_stream_within_wall(stream_cm: Any, wall_timeout: float) -> Any:
    """Enter an httpx.stream context manager with a hard wall-clock ceiling on headers."""
    result: dict[str, Any] = {}
    timed_out = threading.Event()
    done = threading.Event()

    def _runner() -> None:
        try:
            resp = stream_cm.__enter__()
            if timed_out.is_set():
                try:
                    stream_cm.__exit__(None, None, None)
                except Exception:
                    pass
                return
            result["response"] = resp
        except BaseException as exc:  # noqa: BLE001
            result["error"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=_runner, daemon=True)
    worker.start()
    if not done.wait(timeout=wall_timeout):
        timed_out.set()
        raise httpx.ReadTimeout("LLM stream exceeded total wall timeout")
    if "error" in result:
        raise result["error"]
    return result["response"]


def _ollama_stream_lines(response: httpx.Response, deadline: float) -> Iterator[bytes]:
    pending = bytearray()
    # Check arrivals before splitting lines so an unfinished NDJSON frame cannot hang.
    for block in response.iter_bytes():
        if time.monotonic() >= deadline:
            raise httpx.ReadTimeout("LLM stream exceeded total wall timeout")
        first, *remaining = block.split(b"\n")
        pending.extend(first)
        if remaining:
            yield bytes(pending)
            yield from remaining[:-1]
            pending = bytearray(remaining[-1])
    if time.monotonic() >= deadline:
        raise httpx.ReadTimeout("LLM stream exceeded total wall timeout")
    if pending:
        yield bytes(pending)


def _log_ollama_timings(model: str, chunk: dict[str, Any]) -> None:
    prompt_count = chunk.get("prompt_eval_count")
    prompt_duration = chunk.get("prompt_eval_duration")
    eval_count = chunk.get("eval_count")
    eval_duration = chunk.get("eval_duration")
    load_duration = chunk.get("load_duration")
    prompt_rate = (
        prompt_count * 1e9 / prompt_duration
        if prompt_count is not None and prompt_duration
        else None
    )
    eval_rate = (
        eval_count * 1e9 / eval_duration
        if eval_count is not None and eval_duration
        else None
    )
    slow = (
        (prompt_rate is not None and prompt_rate < 300)
        or (eval_rate is not None and eval_rate < 15)
    )
    log = logger.warning if slow else logger.debug
    log(
        "Ollama %s timings: prompt_eval_tok_s=%s eval_tok_s=%s load_duration_ns=%s",
        model,
        prompt_rate,
        eval_rate,
        load_duration,
        extra={
            "prompt_eval_count": prompt_count,
            "prompt_eval_duration_ns": prompt_duration,
            "prompt_eval_tok_s": prompt_rate,
            "eval_count": eval_count,
            "eval_duration_ns": eval_duration,
            "eval_tok_s": eval_rate,
            "load_duration_ns": load_duration,
        },
    )


def _is_local_endpoint(url: str) -> bool:
    lower = url.lower()
    return (
        "11434" in lower
        or "ollama" in lower
        or "localhost" in lower
        or "127.0.0.1" in lower
    )


def complete_with_options(
    complete: Callable[..., str],
    prompt: str,
    *,
    system_prompt: str,
    model: str | None = None,
    json_mode: bool = False,
    think: bool | None = None,
) -> str:
    """Pass available options to legacy clients without retrying internal TypeErrors."""
    options: dict[str, object] = {}
    if model:
        options["model"] = model
    if json_mode:
        options["json_mode"] = True
    if think is not None:
        options["think"] = think

    while True:
        try:
            return complete(prompt, system_prompt=system_prompt, temperature=0.0, **options)
        except TypeError as exc:
            if exc.__traceback__ is not None and exc.__traceback__.tb_next is not None:
                raise
            unsupported = re.search(r"got an unexpected keyword argument '(\w+)'$", str(exc))
            if unsupported is None or unsupported[1] not in options:
                raise
            del options[unsupported[1]]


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
        self._custom_client = client is not None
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
        if is_ollama and not self._custom_client:
            return self._complete_ollama_native(
                messages=messages,
                target_model=target_model,
                temperature=effective_temperature,
                max_tokens=effective_max_tokens,
                json_mode=json_mode,
                reasoning_effort=kwargs.get("reasoning_effort"),
            )

        is_local = _is_local_endpoint(self.settings.llm_base_url)
        retry_errors: tuple[type[Exception], ...] = (
            (RateLimitError, InternalServerError, APITimeoutError, APIConnectionError)
            if is_local
            else (RateLimitError, InternalServerError, APITimeoutError)
        )
        attempt = 0
        while True:
            try:
                response = self._client.chat.completions.create(**kwargs)  # type: ignore[arg-type]
                break
            except retry_errors as exc:
                if isinstance(exc, RateLimitError):
                    if attempt >= len(_RETRY_DELAYS):
                        raise
                    delay = _retry_after_delay(exc, float(_RETRY_DELAYS[attempt]))
                elif is_local:
                    if isinstance(exc, APITimeoutError) or attempt >= len(_LOCAL_RETRY_DELAYS):
                        raise
                    delay = float(_LOCAL_RETRY_DELAYS[attempt])
                else:
                    if attempt >= len(_RETRY_DELAYS):
                        raise
                    delay = float(_RETRY_DELAYS[attempt])
                self._sleep_fn(delay)
                attempt += 1

        content = response.choices[0].message.content
        if content is None:
            raise ValueError("LLM returned empty content.")
        return content.strip()

    def _ollama_chat_url(self) -> str:
        base = self.settings.llm_base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        if base.startswith("http://localhost:"):
            base = base.replace("http://localhost:", "http://127.0.0.1:", 1)
        elif base == "http://localhost":
            base = "http://127.0.0.1"
        return f"{base}/api/chat"

    def _complete_ollama_native(
        self,
        *,
        messages: list[dict[str, str]],
        target_model: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
        reasoning_effort: object,
    ) -> str:
        """Call Ollama's native /api/chat so options.num_ctx and think are honored.

        Ollama's OpenAI-compatible /v1/chat/completions endpoint silently ignores
        `extra_body.options.num_ctx` and defaults to a 4096-token context window,
        truncating the top of multi-table financial prompts.
        """
        payload: dict[str, object] = {
            "model": target_model,
            "messages": messages,
            "stream": True,
            "options": {
                "num_ctx": self.settings.llm_num_ctx,
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }
        if json_mode:
            payload["format"] = "json"
        if isinstance(reasoning_effort, str):
            payload["think"] = reasoning_effort != "none"

        url = self._ollama_chat_url()
        read_timeout = self.settings.llm_timeout_seconds
        timeout = httpx.Timeout(connect=10.0, write=30.0, read=read_timeout, pool=10.0)
        wall_timeout = max(read_timeout * 2.5, 300.0)
        attempt = 0
        while True:
            try:
                deadline = time.monotonic() + wall_timeout
                stream_cm = httpx.stream("POST", url, json=payload, timeout=timeout)
                response = _enter_stream_within_wall(stream_cm, wall_timeout)
                try:
                    response.raise_for_status()
                    parts: list[str] = []
                    for line in _ollama_stream_lines(response, deadline):
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        if chunk.get("error"):
                            raise ValueError(f"Ollama stream error: {chunk['error']}")
                        message = chunk.get("message") or {}
                        if message.get("content") is not None:
                            parts.append(str(message["content"]))
                        if chunk.get("done"):
                            _log_ollama_timings(target_model, chunk)
                            if not parts:
                                raise ValueError("LLM returned empty content.")
                            return "".join(parts).strip()
                    raise ValueError("Ollama stream ended before the done message.")
                finally:
                    stream_cm.__exit__(None, None, None)
            except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as exc:
                if isinstance(exc, httpx.TimeoutException):
                    raise
                if isinstance(exc, httpx.HTTPStatusError):
                    status = exc.response.status_code
                    if status == 429:
                        if attempt >= len(_RETRY_DELAYS):
                            raise
                        self._sleep_fn(float(_RETRY_DELAYS[attempt]))
                        attempt += 1
                        continue
                    if status not in {500, 502, 503, 504}:
                        raise
                if attempt >= len(_LOCAL_RETRY_DELAYS):
                    raise
                self._sleep_fn(float(_LOCAL_RETRY_DELAYS[attempt]))
                attempt += 1

    def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        if not texts:
            return []
        response = self._embed_client.embeddings.create(
            model=model or self.settings.embed_model,
            input=texts,
        )
        return [item.embedding for item in response.data]

    def list_models(self, *, timeout: float | None = None) -> list[str]:
        if timeout is None:
            response = self._client.models.list()
            return [m.id for m in response.data]
        base_url = str(getattr(self._client, "base_url", "") or "")
        if base_url.startswith(("http://localhost:", "http://localhost/")):
            client = self._client.with_options(
                timeout=timeout,
                max_retries=0,
                base_url=base_url.replace("http://localhost", "http://127.0.0.1", 1),
            )
        else:
            client = self._client.with_options(timeout=timeout, max_retries=0)
        response = client.models.list()
        return [m.id for m in response.data]
