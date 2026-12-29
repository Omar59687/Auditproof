"""Live OCR (RapidOCR) and Vision (OpenAI-compatible VLM) callbacks for PDF ingestion."""

from __future__ import annotations

import base64
import logging
from typing import Any

from auditproof.config import Settings
from auditproof.ingest.pdf_parser import ChartVlmFn, OcrFn

logger = logging.getLogger(__name__)


def make_rapidocr_fn() -> OcrFn:
    """Return a lazy-initialized RapidOCR callback matching ``OcrFn``."""
    engine: Any | None = None

    def _ocr_page(page_num: int, png_bytes: bytes) -> str:
        nonlocal engine
        if not png_bytes:
            return ""
        if engine is None:
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR()
        result, _elapse = engine(png_bytes)
        if not result:
            return ""
        lines = [
            str(item[1]).strip()
            for item in result
            if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]).strip()
        ]
        return "\n".join(lines)

    return _ocr_page


def _is_unavailable_vision_error(exc: Exception) -> bool:
    """Return True when the vision model or endpoint is unavailable for the rest of the run."""
    if getattr(exc, "status_code", None) in {401, 403, 404}:
        return True
    if type(exc).__name__ in {
        "NotFoundError",
        "APIConnectionError",
        "AuthenticationError",
        "PermissionDeniedError",
    }:
        return True
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "connection refused",
            "not found",
            "model",
            "connecterror",
            "failed to establish",
        )
    )


def make_vision_vlm_fn(settings: Settings, client: Any | None = None) -> ChartVlmFn:
    """Return a lazy-initialized Vision VLM callback matching ``ChartVlmFn``."""
    active_client: Any | None = client
    circuit_open = False

    def _describe_chart(page_num: int, png_bytes: bytes, label: str) -> str:
        nonlocal active_client, circuit_open
        if not png_bytes or circuit_open:
            return ""
        try:
            if active_client is None:
                from openai import OpenAI

                active_client = OpenAI(
                    base_url=settings.llm_base_url,
                    api_key=settings.llm_api_key,
                    timeout=settings.llm_timeout_seconds,
                )
            b64 = base64.b64encode(png_bytes).decode("ascii")
            prompt = (
                f"Describe this chart or figure ({label}, page {page_num}) concisely and factually: "
                "include the title, axes/labels, overall trend, and approximate values. "
                "Explicitly note that any read values are visual estimates."
            )
            response = active_client.chat.completions.create(
                model=settings.vision_model,
                temperature=0.0,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64}"},
                            },
                        ],
                    }
                ],
            )
            content = response.choices[0].message.content
            return str(content).strip() if content else ""
        except Exception as exc:
            if _is_unavailable_vision_error(exc):
                circuit_open = True
                logger.warning(
                    "Vision model '%s' unavailable (%s); disabling chart VLM for remaining images.",
                    settings.vision_model,
                    exc,
                )
                return ""
            logger.warning(
                "Vision VLM call failed for %s on page %d (%s); returning empty description.",
                label,
                page_num,
                exc,
            )
            return ""

    return _describe_chart
