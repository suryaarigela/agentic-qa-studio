"""Run-scoped runtime context injected into every LangGraph node (not checkpointed)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langchain_core.language_models import BaseChatModel

from app.config import Settings
from app.core.events import Tracer
from app.core.harness import RunControl
from app.mcp.gateway import ToolGateway, ToolPolicy
from app.rag.service import RagService


@dataclass
class RunContext:
    run_id: str
    settings: Settings
    tracer: Tracer
    control: RunControl
    gateway: ToolGateway
    policy: ToolPolicy
    llm: BaseChatModel
    request_node: str
    rag: RagService | None = None
    # Execution memory: raw observations kept out of LLM context, used by the harness.
    memory: dict[str, Any] = field(default_factory=dict)
