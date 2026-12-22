"""Application settings (env / .env driven) and YAML config loading."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QA_", env_file=BACKEND_DIR / ".env", extra="ignore")

    # LLM
    llm_provider: Literal["ollama", "openai"] = "ollama"
    llm_model: str = "qwen2.5:3b"
    ollama_base_url: str = "http://localhost:11434"
    ollama_num_ctx: int = 12288
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    llm_timeout_s: float = 150.0
    llm_temperature: float = 0.0
    llm_max_output_tokens: int = 700  # bounds latency/cost and runaway generations
    planner_max_output_tokens: int = 1600  # test plans (with requirement citations) are the longest output

    # Security
    allowed_domains: str = "localhost,127.0.0.1"
    browser_allowed_origins: str = "http://localhost:8090;http://127.0.0.1:8090;http://localhost:8091;http://127.0.0.1:8091"
    cors_origins: str = "http://localhost:4300,http://127.0.0.1:4300"
    # Dashboard login: off when no password is set (local development). Sessions are HttpOnly cookies.
    auth_password: SecretStr | None = None
    session_hours: float = 12.0
    # API rate limits per client IP (requests per minute); failed logins are limited separately.
    rate_limit_runs: int = 6
    rate_limit_uploads: int = 20
    rate_limit_logins: int = 5
    default_url: str = "http://127.0.0.1:8090/"   # prefilled in the dashboard's URL field
    browser: str = "chrome"                        # Playwright MCP --browser (Docker image uses chromium)

    # GitHub (Phase 2): the GitHub MCP server only starts when both are set.
    github_token: SecretStr | None = None   # fine-grained PAT: Issues read/write + Contents read on one repo
    github_repo: str | None = None          # "owner/name" the agents may read and file issues in

    # Human-in-the-loop
    require_defect_review: bool = True      # pause for human triage/approval when defects are found
    approval_timeout_s: int = 1800          # no decision within this time = nothing is published
    resume_on_startup: bool = True          # continue unfinished runs from their last checkpoint
    max_resumes: int = 2                    # per run; stops a crash loop from resuming forever

    # RAG (Phase 3): requirements documents -> chunks -> embeddings -> sqlite-vec
    embedding_model: str = "nomic-embed-text"   # Ollama model, or an OpenAI embedding model when provider=openai
    rag_chunk_chars: int = 700                  # max chunk size (requirement items are kept whole)
    rag_chunk_overlap: int = 100
    rag_top_k: int = 4                          # hits per query
    rag_max_queries: int = 4                    # retrieval queries per planning step
    rag_max_hits: int = 8                       # distinct chunks given to the planner
    rag_context_chars: int = 3500               # token budget for retrieved text in the planner prompt
    rag_auto_link_score: float = 0.75           # min similarity to auto-link an uncited scenario to a requirement
    rag_min_score: float = 0.5                  # cosine similarity floor (0..1)
    rag_max_upload_mb: float = 5.0
    rag_max_documents: int = 50

    # Budgets / harness
    max_scenarios: int = 3
    max_llm_calls: int = 60
    max_tool_calls: int = 80
    max_run_seconds: int = 1200
    max_supervisor_steps: int = 12
    tool_output_chars: int = 6000  # per tool result fed back to the LLM
    context_chars: int = 24000     # message-history budget per agent loop

    # Observability: OTLP/HTTP endpoint (e.g. http://localhost:4318); unset = no OpenTelemetry export.
    otel_endpoint: str | None = None
    otel_service_name: str = "agentic-qa-studio"

    # Storage
    data_dir: Path = BACKEND_DIR / "data"
    config_dir: Path = BACKEND_DIR / "config"

    # Price table (USD per 1M tokens) for cost estimation; local models cost 0.
    prices: dict[str, tuple[float, float]] = Field(default_factory=lambda: {
        "gpt-4.1": (2.0, 8.0),
        "gpt-4.1-mini": (0.4, 1.6),
        "gpt-4.1-nano": (0.1, 0.4),
        "gpt-4o-mini": (0.15, 0.6),
        "gpt-4o": (2.5, 10.0),
    })

    @property
    def allowed_domain_list(self) -> list[str]:
        return [d.strip().lower() for d in self.allowed_domains.split(",") if d.strip()]

    @property
    def github_owner_repo(self) -> tuple[str, str] | None:
        if self.github_repo and "/" in self.github_repo:
            owner, name = self.github_repo.strip().split("/", 1)
            return owner, name
        return None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "agentic_qa.db"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def checkpoint_db_path(self) -> Path:
        return self.data_dir / "checkpoints.db"

    @property
    def rag_db_path(self) -> Path:
        return self.data_dir / "rag.db"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.artifacts_dir.mkdir(parents=True, exist_ok=True)
    # Values referenced from YAML via ${VAR}
    os.environ.setdefault("QA_DATA_DIR", str(s.data_dir))
    os.environ.setdefault("QA_BROWSER_ALLOWED_ORIGINS", s.browser_allowed_origins)
    os.environ.setdefault("QA_BROWSER", s.browser)
    return s


_VAR = re.compile(r"\$\{([A-Z0-9_]+)\}")


def config_vars() -> dict[str, str]:
    """Values available to ${VAR} in YAML: the process env plus settings-derived values.

    Secrets (e.g. the GitHub token) are resolved here instead of being exported to os.environ,
    so only the one MCP server whose config references them receives them.
    """
    s = get_settings()
    extra = {"QA_DATA_DIR": str(s.data_dir), "QA_ARTIFACTS_DIR": str(s.artifacts_dir),
             "QA_BROWSER_ALLOWED_ORIGINS": s.browser_allowed_origins, "QA_BROWSER": s.browser,
             "QA_GITHUB_REPO": s.github_repo or "",
             "QA_GITHUB_TOKEN": s.github_token.get_secret_value() if s.github_token else ""}
    return {**extra, **{k: v for k, v in os.environ.items() if v}}


def _expand(value: Any, env: dict[str, str] | None = None) -> Any:
    env = env if env is not None else config_vars()
    if isinstance(value, str):
        return _VAR.sub(lambda m: env.get(m.group(1), ""), value)
    if isinstance(value, list):
        return [_expand(v, env) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, env) for k, v in value.items()}
    return value


def load_yaml(name: str) -> dict[str, Any]:
    path = get_settings().config_dir / name
    with path.open() as f:
        return _expand(yaml.safe_load(f) or {})
