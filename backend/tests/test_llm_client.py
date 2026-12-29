"""Tests for AuditProof configuration and OpenAI-compatible Ollama client."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from openai import APITimeoutError, InternalServerError, RateLimitError

from auditproof.config import REPO_ROOT, Settings
from auditproof.llm_client import LLMClient


def test_settings_defaults_stay_inside_project_root() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_base_url == "http://localhost:11434/v1"
    assert settings.llm_model == "qwen3:8b"
    assert settings.embed_model == "nomic-embed-text"
    assert settings.data_dir == REPO_ROOT / "data"
    assert settings.db_path == REPO_ROOT / "data" / "auditproof.db"
    assert settings.llm_num_ctx == 8192
    assert settings.llm_reasoning_effort is None
    assert settings.llm_temperature is None
    assert settings.llm_max_tokens == 1536
    assert settings.stage2_think is False


def test_complete_uses_deterministic_temperature_zero_by_default() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="  OK  "))]
    )

    client = LLMClient(Settings(_env_file=None), client=fake_openai)
    out = client.complete("Ping", system_prompt="Be concise.")

    assert out == "OK"
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["model"] == "qwen3:8b"
    assert call_kwargs["temperature"] == 0.0
    assert call_kwargs["max_tokens"] == 1536
    assert call_kwargs["reasoning_effort"] == "none"
    assert call_kwargs["extra_body"] == {"options": {"num_ctx": 8192}}
    assert "response_format" not in call_kwargs


def test_complete_sets_json_object_response_format_when_json_mode_enabled() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
    )

    client = LLMClient(Settings(_env_file=None), client=fake_openai)
    out = client.complete("Ping", json_mode=True)

    assert out == '{"ok": true}'
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["response_format"] == {"type": "json_object"}
    assert call_kwargs["messages"] == [{"role": "user", "content": "Ping"}]


def test_complete_allows_custom_max_tokens() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )

    client = LLMClient(Settings(_env_file=None), client=fake_openai)
    assert client.complete("Ping", max_tokens=256) == "OK"

    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["max_tokens"] == 256


def test_complete_does_not_send_ollama_options_to_non_ollama_endpoint() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )

    settings = Settings(
        _env_file=None,
        llm_base_url="https://api.openai.com/v1",
        llm_model="gpt-4o-mini",
        llm_num_ctx=32768,
    )
    client = LLMClient(settings, client=fake_openai)
    assert client.complete("Ping") == "OK"

    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert "extra_body" not in call_kwargs


def test_complete_uses_configured_llm_num_ctx_for_ollama() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )

    settings = Settings(_env_file=None, llm_model="llama3.1:8b", llm_num_ctx=8192)
    client = LLMClient(settings, client=fake_openai)
    assert client.complete("Ping") == "OK"

    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["extra_body"] == {"options": {"num_ctx": 8192}}


def test_embed_returns_empty_list_without_calling_api_for_empty_input() -> None:
    fake_openai = MagicMock()
    client = LLMClient(Settings(_env_file=None), client=fake_openai)

    assert client.embed([]) == []
    fake_openai.embeddings.create.assert_not_called()


def test_embed_base_url_routes_embeddings_to_separate_client(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_chat_client = MagicMock()
    fake_chat_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )
    fake_embed_client = MagicMock()
    fake_embed_client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(embedding=[0.1, 0.2, 0.3])]
    )

    created_clients: list[dict[str, object]] = []

    def fake_openai_ctor(**kwargs: object) -> MagicMock:
        created_clients.append(kwargs)
        return fake_embed_client

    monkeypatch.setattr("auditproof.llm_client.OpenAI", fake_openai_ctor)

    settings = Settings(
        _env_file=None,
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        llm_api_key="gemini-key",
        llm_model="gemini-3-flash-preview",
        embed_base_url="http://localhost:11434/v1",
        embed_api_key=None,
        llm_timeout_seconds=60.0,
    )
    client = LLMClient(settings, client=fake_chat_client)

    assert client.complete("Ping") == "OK"
    assert client.embed(["Revenue was $10."]) == [[0.1, 0.2, 0.3]]

    assert created_clients == [
        {
            "base_url": "http://localhost:11434/v1",
            "api_key": "ollama",
            "timeout": 60.0,
        }
    ]
    fake_chat_client.chat.completions.create.assert_called_once()
    fake_chat_client.embeddings.create.assert_not_called()
    fake_embed_client.embeddings.create.assert_called_once_with(
        model="nomic-embed-text",
        input=["Revenue was $10."],
    )


def test_complete_gemini3_bumps_max_tokens_and_sets_reasoning_effort() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
    )

    settings = Settings(
        _env_file=None,
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        llm_api_key="gemini-key",
        llm_model="gemini-3-flash-preview",
    )
    client = LLMClient(settings, client=fake_openai)

    assert client.complete("Ping", max_tokens=1536, json_mode=True) == '{"ok": true}'
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["max_tokens"] == 4096
    assert call_kwargs["reasoning_effort"] == "low"
    assert "extra_body" not in call_kwargs

    client.complete("Ping", max_tokens=2048, think=False)
    call_kwargs_no_think = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs_no_think["max_tokens"] == 4096
    assert call_kwargs_no_think["reasoning_effort"] == "none"
    assert "extra_body" not in call_kwargs_no_think


def test_complete_retries_transient_errors_with_backoff_and_succeeds() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
    rate_limit = RateLimitError("429", response=httpx.Response(429, request=req), body=None)
    server_error = InternalServerError("503", response=httpx.Response(503, request=req), body=None)
    timeout_error = APITimeoutError(request=req)

    fake_openai = MagicMock()
    fake_openai.chat.completions.create.side_effect = [
        rate_limit,
        server_error,
        timeout_error,
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Recovered"))]),
    ]

    sleeps: list[float] = []
    settings = Settings(
        _env_file=None,
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        llm_model="gemini-3-flash-preview",
    )
    client = LLMClient(settings, client=fake_openai, sleep_fn=sleeps.append)

    assert client.complete("Ping") == "Recovered"
    assert sleeps == [2, 4, 8]
    assert fake_openai.chat.completions.create.call_count == 4


def test_complete_gpt_oss_maps_none_to_low_and_bumps_max_tokens() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
    )

    settings_default = Settings(
        _env_file=None,
        llm_base_url="https://api.groq.com/openai/v1",
        llm_api_key="groq-key",
        llm_model="openai/gpt-oss-120b",
    )
    client_default = LLMClient(settings_default, client=fake_openai)
    assert client_default.complete("Ping", max_tokens=1536, think=False) == '{"ok": true}'
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["reasoning_effort"] == "low"
    assert call_kwargs["max_tokens"] >= 4096

    assert client_default.complete("Ping", max_tokens=1536) == '{"ok": true}'
    call_kwargs_unset = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs_unset["reasoning_effort"] == "low"
    assert call_kwargs_unset["max_tokens"] >= 4096

    settings_none = Settings(
        _env_file=None,
        llm_base_url="https://api.groq.com/openai/v1",
        llm_api_key="groq-key",
        llm_model="openai/gpt-oss-120b",
        llm_reasoning_effort="none",
    )
    client_none = LLMClient(settings_none, client=fake_openai)
    assert client_none.complete("Ping", max_tokens=1536) == '{"ok": true}'
    call_kwargs_none = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs_none["reasoning_effort"] == "low"
    assert call_kwargs_none["max_tokens"] >= 4096

    settings_medium = Settings(
        _env_file=None,
        llm_base_url="https://api.groq.com/openai/v1",
        llm_api_key="groq-key",
        llm_model="openai/gpt-oss-120b",
        llm_reasoning_effort="medium",
    )
    client_medium = LLMClient(settings_medium, client=fake_openai)
    assert client_medium.complete("Ping", max_tokens=1536) == '{"ok": true}'
    call_kwargs_medium = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs_medium["reasoning_effort"] == "medium"
    assert call_kwargs_medium["max_tokens"] >= 4096


def test_complete_honors_retry_after_header_on_rate_limit() -> None:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    rate_limit_18 = RateLimitError(
        "429",
        response=httpx.Response(429, headers={"Retry-After": "18"}, request=req),
        body=None,
    )
    rate_limit_cap = RateLimitError(
        "429",
        response=httpx.Response(429, headers={"retry-after": "120"}, request=req),
        body=None,
    )
    rate_limit_invalid = RateLimitError(
        "429",
        response=httpx.Response(429, headers={"Retry-After": "not-a-number"}, request=req),
        body=None,
    )

    fake_openai = MagicMock()
    fake_openai.chat.completions.create.side_effect = [
        rate_limit_18,
        rate_limit_cap,
        rate_limit_invalid,
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Recovered"))]),
    ]

    sleeps: list[float] = []
    settings = Settings(
        _env_file=None,
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="openai/gpt-oss-120b",
    )
    client = LLMClient(settings, client=fake_openai, sleep_fn=sleeps.append)

    assert client.complete("Ping") == "Recovered"
    assert sleeps == [19.0, 65.0, 8.0]
    assert fake_openai.chat.completions.create.call_count == 4


def test_complete_raises_after_exhausting_retries() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
    rate_limit = RateLimitError("429", response=httpx.Response(429, request=req), body=None)

    fake_openai = MagicMock()
    fake_openai.chat.completions.create.side_effect = [rate_limit] * 5

    sleeps: list[float] = []
    client = LLMClient(Settings(_env_file=None), client=fake_openai, sleep_fn=sleeps.append)

    with pytest.raises(RateLimitError):
        client.complete("Ping")
    assert sleeps == [2, 4, 8, 16]
    assert fake_openai.chat.completions.create.call_count == 5


def test_complete_paces_calls_with_llm_min_interval_seconds() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )

    sleeps: list[float] = []
    settings = Settings(_env_file=None, llm_min_interval_seconds=2.0)
    client = LLMClient(settings, client=fake_openai, sleep_fn=sleeps.append)

    assert client.complete("First") == "OK"
    assert sleeps == []

    assert client.complete("Second") == "OK"
    assert len(sleeps) == 1
    assert 0.0 < sleeps[0] <= 2.0


def test_complete_ollama_qwen3_enables_reasoning_from_settings() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
    )

    settings = Settings(
        _env_file=None,
        llm_model="qwen3:8b",
        llm_reasoning_effort="low",
        llm_temperature=0.2,
    )
    client = LLMClient(settings, client=fake_openai)

    assert client.complete("Ping", json_mode=True) == '{"ok": true}'
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["reasoning_effort"] == "low"
    assert call_kwargs["max_tokens"] == 4096
    assert call_kwargs["temperature"] == 0.2
    assert call_kwargs["extra_body"] == {"options": {"num_ctx": 8192}}


def test_complete_think_false_overrides_configured_reasoning_effort() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )

    settings = Settings(
        _env_file=None,
        llm_model="qwen3:8b",
        llm_reasoning_effort="low",
        llm_temperature=0.2,
    )
    client = LLMClient(settings, client=fake_openai)

    assert client.complete("Ping", temperature=0.0, think=False) == "OK"
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["reasoning_effort"] == "none"
    assert call_kwargs["temperature"] == 0.0
    assert call_kwargs["max_tokens"] == 1536


def test_complete_reasoning_effort_none_forces_none_on_any_model() -> None:
    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
    )

    settings = Settings(
        _env_file=None,
        llm_base_url="https://api.openai.com/v1",
        llm_model="gpt-4o-mini",
        llm_reasoning_effort="none",
    )
    client = LLMClient(settings, client=fake_openai)

    assert client.complete("Ping") == "OK"
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["reasoning_effort"] == "none"
    assert call_kwargs["max_tokens"] == 1536
    assert "extra_body" not in call_kwargs


def test_verify_stage2_entailment_passes_think_false_by_default() -> None:
    from auditproof.verifier.deterministic import Citation, EvidenceChunk
    from auditproof.verifier.entailment import verify_stage2_entailment

    fake_openai = MagicMock()
    fake_openai.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='{"supported": true, "reason": "Supported by evidence."}'
                )
            )
        ]
    )

    settings = Settings(
        _env_file=None,
        llm_model="qwen3:8b",
        llm_reasoning_effort="low",
        llm_temperature=0.2,
    )
    client = LLMClient(settings, client=fake_openai)
    evidence = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="doc1",
            page=1,
            source_type="text",
            confidence="EXTRACTED",
            content="No material ongoing litigation is pending.",
        )
    ]
    citations = [
        Citation(
            citation_id="cit_1",
            doc_id="doc1",
            filename="doc1.pdf",
            company="Acme",
            fiscal_year=2024,
            page=1,
            section="Item 3",
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            quote="No material ongoing litigation is pending.",
            bbox=[0.0, 0.0, 100.0, 20.0],
        )
    ]

    result = verify_stage2_entailment(
        answer="There are no material ongoing legal battles.",
        citations=citations,
        evidence=evidence,
        llm_client=client,
        question="Are there any material ongoing legal battles?",
    )
    assert result.passed is True
    call_kwargs = fake_openai.chat.completions.create.call_args.kwargs
    assert call_kwargs["reasoning_effort"] == "none"
    assert call_kwargs["temperature"] == 0.0
    assert call_kwargs["max_tokens"] == 1536
    assert call_kwargs["response_format"] == {"type": "json_object"}


@pytest.mark.integration
def test_live_ollama_completion_and_embedding() -> None:
    settings = Settings(_env_file=None)
    client = LLMClient(settings)

    models = client.list_models()
    assert any(m.startswith("qwen3:8b") for m in models), f"qwen3:8b not found in {models}"
    assert any(m.startswith("nomic-embed-text") for m in models), (
        f"nomic-embed-text not found in {models}"
    )

    reply = client.complete("Reply with the single word: READY")
    assert "READY" in reply.upper()

    vectors = client.embed(["Total net sales in FY2023 were $383,285 million."])
    assert len(vectors) == 1
    assert len(vectors[0]) > 100
    assert all(isinstance(v, float) for v in vectors[0])
