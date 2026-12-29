"""Application configuration for AuditProof.

All project data paths stay strictly inside the repository root's `data/` directory.
"""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen3:8b"
    embed_base_url: str | None = None
    embed_api_key: str | None = None
    embed_model: str = "nomic-embed-text"
    vision_model: str = "qwen2.5vl:7b"
    llm_num_ctx: int = 8192
    llm_timeout_seconds: float = 120.0
    llm_min_interval_seconds: float = 0.0
    llm_reasoning_effort: str | None = None
    llm_temperature: float | None = None
    llm_max_tokens: int = 1536
    stage2_think: bool = False
    enable_ocr: bool = True
    enable_vision: bool = True
    enable_reranker: bool = True
    reranker_model: str = "ms-marco-MiniLM-L-12-v2"

    data_dir: Path = REPO_ROOT / "data"

    @property
    def raw_pdfs_dir(self) -> Path:
        return self.data_dir / "raw_pdfs"

    @property
    def parsed_dir(self) -> Path:
        return self.data_dir / "parsed"

    @property
    def vectors_dir(self) -> Path:
        return self.data_dir / "vectors"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "auditproof.db"

    def ensure_data_dirs(self) -> None:
        self.raw_pdfs_dir.mkdir(parents=True, exist_ok=True)
        self.parsed_dir.mkdir(parents=True, exist_ok=True)
        self.vectors_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    return Settings()
