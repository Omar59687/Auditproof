"""Multi-year hybrid retrieval, query routing, and TOC navigation for AuditProof."""

from auditproof.retrieval.hybrid import (
    HybridRetriever,
    LocalVectorIndex,
    reciprocal_rank_fusion,
    score_toc_nodes,
)
from auditproof.retrieval.router import (
    QueryRoute,
    classify_query,
    extract_footnote_references,
    preferred_source_types,
)

__all__ = [
    "HybridRetriever",
    "LocalVectorIndex",
    "QueryRoute",
    "classify_query",
    "extract_footnote_references",
    "preferred_source_types",
    "reciprocal_rank_fusion",
    "score_toc_nodes",
]
