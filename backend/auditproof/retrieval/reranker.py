"""Local ONNX cross-encoder reranker backed by FlashRank.

All downloaded model artifacts are strictly confined to the caller-supplied
`cache_dir` (e.g. `<repo>/data/models/flashrank/`).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

_CHART_VLM_PENALTY = 0.75
_MAX_PASSAGE_CHARS = 1500


def _build_flashrank_ranker(flashrank_mod: Any, model_name: str, cache_dir: Path) -> Any:
    """Instantiate FlashRank's Ranker, bridging tokenizers>=1.0 API changes when needed."""
    ranker_cls = flashrank_mod.Ranker
    try:
        import tokenizers
    except ImportError:
        return ranker_cls(model_name=model_name, cache_dir=str(cache_dir))

    if hasattr(tokenizers.Tokenizer, "enable_truncation") or not hasattr(
        ranker_cls, "_get_tokenizer"
    ):
        return ranker_cls(model_name=model_name, cache_dir=str(cache_dir))

    # flashrank 0.2.x calls enable_truncation/enable_padding removed in tokenizers 1.0.x.
    class _CompatRanker(ranker_cls):
        def _get_tokenizer(self, max_length: int = 512) -> Any:
            with open(self.model_dir / "config.json", encoding="utf-8") as f:
                config = json.load(f)
            with open(self.model_dir / "tokenizer_config.json", encoding="utf-8") as f:
                tokenizer_config = json.load(f)
            with open(self.model_dir / "special_tokens_map.json", encoding="utf-8") as f:
                tokens_map = json.load(f)

            tok = tokenizers.Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
            tok.truncation = tokenizers.Truncation(
                max_length=min(int(tokenizer_config["model_max_length"]), max_length)
            )
            tok.padding = tokenizers.Padding(
                pad_id=int(config["pad_token_id"]),
                pad_token=str(tokenizer_config["pad_token"]),
            )
            for token in tokens_map.values():
                if isinstance(token, str):
                    tok.add_special_tokens([token])
                elif isinstance(token, dict):
                    tok.add_special_tokens([tokenizers.AddedToken(**token)])
            return tok.compile()

    return _CompatRanker(model_name=model_name, cache_dir=str(cache_dir))


def _passage_label(chunk: dict[str, Any]) -> str:
    """Return a company label prefix for FlashRank, skipping generic workspace names."""
    label = str(chunk.get("display_name") or chunk.get("company") or "").strip()
    if not label or label.lower() == "default workspace":
        return ""
    return f"{label}\n"


def make_flashrank_reranker(
    cache_dir: Path,
    model_name: str = "ms-marco-MiniLM-L-12-v2",
) -> Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Create a lazy-initialized FlashRank cross-encoder reranking callable."""
    resolved_cache_dir = Path(cache_dir)
    ranker: Any | None = None

    def _rerank(question: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal ranker
        if not candidates or not question.strip():
            return list(candidates)

        try:
            import flashrank

            if ranker is None:
                resolved_cache_dir.mkdir(parents=True, exist_ok=True)
                ranker = _build_flashrank_ranker(flashrank, model_name, resolved_cache_dir)

            passages = [
                {
                    "id": str(c["chunk_id"]),
                    "text": (
                        _passage_label(c)
                        + f"{c.get('section') or ''}\n{c.get('content') or ''}"
                    )[:_MAX_PASSAGE_CHARS],
                }
                for c in candidates
            ]
            ranked = ranker.rerank(
                flashrank.RerankRequest(query=question, passages=passages)
            )
            scores_by_id = {str(item["id"]): float(item["score"]) for item in ranked}
        except Exception as exc:
            logger.warning(
                "FlashRank reranker (%s) failed; falling back to original candidate order: %s",
                model_name,
                exc,
            )
            return list(candidates)

        scored: list[tuple[float, int, dict[str, Any]]] = []
        for idx, cand in enumerate(candidates):
            entry = dict(cand)
            score = scores_by_id.get(str(cand["chunk_id"]), 0.0)
            entry["rerank_score"] = score
            effective_score = (
                score * _CHART_VLM_PENALTY
                if entry.get("source_type") == "chart_vlm"
                else score
            )
            scored.append((effective_score, idx, entry))

        scored.sort(key=lambda item: (-item[0], item[1]))
        return [entry for _eff, _idx, entry in scored]

    return _rerank
