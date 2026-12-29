"""TDD tests for live RapidOCR and Vision VLM callbacks and 4-lane PDF wiring."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import pymupdf
import pytest

from auditproof.api import create_app
from auditproof.config import Settings
from auditproof.ingest.ocr_vision import make_rapidocr_fn, make_vision_vlm_fn
from auditproof.ingest.pdf_parser import parse_pdf
from auditproof.storage import AuditStore


class _StubLLM:
    def __init__(self) -> None:
        self.model = "qwen3:8b"

    def complete(self, prompt: str, **kwargs: Any) -> str:
        return '{"abstain": true, "reason": "stub"}'

    def embed(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        return [[0.0, 0.0, 1.0] for _ in texts]


class _FakeVisionCompletions:
    def __init__(self, reply: str = "Bar chart showing revenue growth (visual estimate).", error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._reply = reply
        self._error = error

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._reply))]
        )


class _FakeOpenAIClient:
    def __init__(self, reply: str = "Bar chart showing revenue growth (visual estimate).", error: Exception | None = None) -> None:
        self.completions = _FakeVisionCompletions(reply=reply, error=error)
        self.chat = SimpleNamespace(completions=self.completions)


def _render_text_png(text_lines: list[str], *, width: int = 612, height: int = 300) -> bytes:
    """Render clean dark text on a white page and export as PNG bytes."""
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    y = 70
    for line in text_lines:
        page.insert_text((48, y), line, fontsize=18, color=(0, 0, 0))
        y += 38
    png_bytes = page.get_pixmap(dpi=150).tobytes("png")
    doc.close()
    return png_bytes


def _make_scanned_pdf(pdf_path: Path | None = None) -> bytes:
    """Create a 1-page image-only PDF with zero digital text layer."""
    png_bytes = _render_text_png(
        [
            "SCANNED AUDIT MEMORANDUM 2024",
            "Total Cash Reserves: $42,500 million",
            "Independent Verification Passed",
        ]
    )
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(pymupdf.Rect(36, 36, 576, 300), stream=png_bytes)
    assert page.get_text("text").strip() == ""
    pdf_bytes = doc.tobytes()
    if pdf_path is not None:
        pdf_path.write_bytes(pdf_bytes)
    doc.close()
    return pdf_bytes


def _make_solid_png(width: int, height: int, color: tuple[int, int, int] = (20, 80, 160)) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pix.clear_with(0)
    pix.set_rect(pix.irect, color)
    return pix.tobytes("png")


def _make_pdf_with_tiny_and_chart_images(pdf_path: Path) -> None:
    """Create a PDF page containing one tiny logo (<100x100 pt) and one large chart (>=100x100 pt)."""
    tiny_png = _make_solid_png(48, 48, (200, 30, 30))
    chart_png = _make_solid_png(300, 200, (30, 100, 200))

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text(
        (72, 60),
        "Quarterly Operating Margin Overview and Revenue Breakdown for FY2024.",
        fontsize=11,
    )
    # Tiny logo: 40x40 pt (< 100)
    page.insert_image(pymupdf.Rect(72, 90, 112, 130), stream=tiny_png)
    # Large chart: 320x200 pt (>= 100)
    page.insert_image(pymupdf.Rect(72, 180, 392, 380), stream=chart_png)
    doc.save(pdf_path)
    doc.close()


def test_rapidocr_extracts_real_scanned_pdf_and_tags_ocr(tmp_path: Path) -> None:
    pdf_path = tmp_path / "scanned_audit.pdf"
    _make_scanned_pdf(pdf_path)

    ocr_fn = make_rapidocr_fn()
    assert ocr_fn(1, b"") == ""

    parsed = parse_pdf(
        pdf_path,
        doc_id="scanned_audit",
        company="Acme Corp",
        fiscal_year=2024,
        ocr_fn=ocr_fn,
    )

    assert parsed.stats.ocr_pages == 1
    ocr_chunks = [c for c in parsed.chunks if c.source_type == "ocr"]
    assert len(ocr_chunks) == 1
    assert ocr_chunks[0].confidence == "EXTRACTED"
    assert ocr_chunks[0].page == 1
    lowered = ocr_chunks[0].content.lower()
    assert "42,500" in lowered or "42500" in lowered
    assert "cash" in lowered or "reserves" in lowered


def test_vision_vlm_request_structure_and_graceful_fallback() -> None:
    settings = Settings(_env_file=None, vision_model="test-vision-model:7b")
    png_bytes = _make_solid_png(120, 80)

    # Empty image bytes short-circuits without calling the client
    empty_client = _FakeOpenAIClient()
    assert make_vision_vlm_fn(settings, client=empty_client)(1, b"", "figure_1") == ""
    assert empty_client.completions.calls == []

    # Valid image sends base64 PNG data URL with temperature=0.0 and settings.vision_model
    fake_client = _FakeOpenAIClient(
        reply="Revenue bar chart rising from ~100 to ~150 (visual estimate)."
    )
    vlm_fn = make_vision_vlm_fn(settings, client=fake_client)
    result = vlm_fn(2, png_bytes, "figure_1")
    assert result == "Revenue bar chart rising from ~100 to ~150 (visual estimate)."

    assert len(fake_client.completions.calls) == 1
    call = fake_client.completions.calls[0]
    assert call["model"] == "test-vision-model:7b"
    assert call["temperature"] == 0.0
    user_content = call["messages"][-1]["content"]
    image_parts = [p for p in user_content if p.get("type") == "image_url"]
    assert len(image_parts) == 1
    expected_prefix = "data:image/png;base64,"
    url = image_parts[0]["image_url"]["url"]
    assert url.startswith(expected_prefix)
    assert base64.b64decode(url[len(expected_prefix) :]) == png_bytes

    # Connection / model-not-found error falls back gracefully to ""
    failing_client = _FakeOpenAIClient(error=RuntimeError("model not found"))
    failing_vlm_fn = make_vision_vlm_fn(settings, client=failing_client)
    assert failing_vlm_fn(2, png_bytes, "figure_1") == ""


class NotFoundError(Exception):
    pass


class _StatusError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class _SequentialCompletions:
    def __init__(self, outcomes: list[Exception | str]) -> None:
        self.calls: list[dict[str, Any]] = []
        self._outcomes = list(outcomes)

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes[len(self.calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=outcome))]
        )


@pytest.mark.parametrize(
    "error",
    [
        _StatusError("endpoint rejected request", status_code=404),
        NotFoundError("resource missing"),
        RuntimeError("model 'qwen2.5vl:7b' not found"),
        ConnectionError("Connection refused by host"),
    ],
)
def test_vision_vlm_circuit_breaker_short_circuits_on_unavailable_model(
    error: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = Settings(_env_file=None, vision_model="qwen2.5vl:7b")
    png_bytes = _make_solid_png(120, 80)
    failing_client = _FakeOpenAIClient(error=error)
    vlm_fn = make_vision_vlm_fn(settings, client=failing_client)

    with caplog.at_level("WARNING", logger="auditproof.ingest.ocr_vision"):
        assert vlm_fn(1, png_bytes, "figure_1") == ""
        assert vlm_fn(2, png_bytes, "figure_2") == ""
        assert vlm_fn(3, png_bytes, "figure_3") == ""

    assert len(failing_client.completions.calls) == 1
    assert len(caplog.records) == 1
    assert "disabling chart VLM for remaining images" in caplog.records[0].getMessage()


def test_vision_vlm_transient_error_does_not_trip_circuit_breaker() -> None:
    settings = Settings(_env_file=None, vision_model="qwen2.5vl:7b")
    png_bytes = _make_solid_png(120, 80)
    completions = _SequentialCompletions(
        [
            ValueError("corrupt crop"),
            "Line chart showing steady growth (visual estimate).",
        ]
    )
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    vlm_fn = make_vision_vlm_fn(settings, client=client)

    assert vlm_fn(1, png_bytes, "figure_1") == ""
    assert vlm_fn(2, png_bytes, "figure_2") == "Line chart showing steady growth (visual estimate)."
    assert len(completions.calls) == 2


def test_pdf_parser_skips_tiny_images_and_crops_charts(tmp_path: Path) -> None:
    pdf_path = tmp_path / "charts.pdf"
    _make_pdf_with_tiny_and_chart_images(pdf_path)

    seen_labels: list[str] = []

    def _fake_vlm(page_num: int, img_bytes: bytes, label: str) -> str:
        seen_labels.append(label)
        assert page_num == 1
        assert img_bytes.startswith(b"\x89PNG")
        return "Bar chart showing upward trend (visual estimate)."

    parsed = parse_pdf(
        pdf_path,
        doc_id="charts_doc",
        company="Acme Corp",
        fiscal_year=2024,
        chart_vlm_fn=_fake_vlm,
    )

    # Only the >=100x100 chart should invoke the VLM callback, not the 40x40 logo
    assert len(seen_labels) == 1
    assert parsed.stats.chart_vlm_crops == 1
    chart_chunks = [c for c in parsed.chunks if c.source_type == "chart_vlm"]
    assert len(chart_chunks) == 1
    assert chart_chunks[0].confidence == "INFERRED"
    assert "visual estimate" in chart_chunks[0].content


def test_ingest_endpoint_runs_ocr_on_scanned_pdf_and_indexes_text(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path, enable_ocr=True, enable_vision=False)
    app = create_app(settings=settings, llm_client=_StubLLM())
    client = TestClient(app)

    pdf_bytes = _make_scanned_pdf()
    resp = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("Scanned_Memo_2024.pdf", pdf_bytes, "application/pdf")},
        data={"company": "Acme Corp", "fiscal_year": "2024", "doc_type": "audit_report"},
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["stats"]["ocr_pages"] == 1

    store = AuditStore(settings.db_path)
    hits = store.search_bm25("Cash Reserves", doc_ids=[body["doc_id"]])
    assert len(hits) >= 1
    assert hits[0]["source_type"] == "ocr"
    assert hits[0]["confidence"] == "EXTRACTED"
