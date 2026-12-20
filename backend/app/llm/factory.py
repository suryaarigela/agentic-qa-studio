"""Configurable chat and embedding model factory (Ollama or any OpenAI-compatible endpoint)."""
from __future__ import annotations

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from app.config import Settings


def create_chat_model(s: Settings) -> BaseChatModel:
    if s.llm_provider == "openai":
        from langchain_openai import ChatOpenAI
        if not s.openai_api_key:
            raise RuntimeError("QA_OPENAI_API_KEY is required when QA_LLM_PROVIDER=openai")
        return ChatOpenAI(model=s.llm_model, api_key=s.openai_api_key, base_url=s.openai_base_url or None,
                          temperature=s.llm_temperature, timeout=s.llm_timeout_s, max_retries=1,
                          max_tokens=s.llm_max_output_tokens)
    from langchain_ollama import ChatOllama
    return ChatOllama(model=s.llm_model, base_url=s.ollama_base_url, temperature=s.llm_temperature,
                      num_ctx=s.ollama_num_ctx, num_predict=s.llm_max_output_tokens, keep_alive="30m")


def estimate_cost(s: Settings, input_tokens: int, output_tokens: int) -> float:
    if s.llm_provider == "ollama":
        return 0.0
    price = s.prices.get(s.llm_model)
    if not price:
        return 0.0
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


def create_embeddings(s: Settings) -> Embeddings:
    """Embedding model for RAG; follows the chat provider (local Ollama by default)."""
    if s.llm_provider == "openai":
        from langchain_openai import OpenAIEmbeddings
        if not s.openai_api_key:
            raise RuntimeError("QA_OPENAI_API_KEY is required when QA_LLM_PROVIDER=openai")
        return OpenAIEmbeddings(model=s.embedding_model, api_key=s.openai_api_key,
                                base_url=s.openai_base_url or None, timeout=s.llm_timeout_s, max_retries=1)
    from langchain_ollama import OllamaEmbeddings
    return OllamaEmbeddings(model=s.embedding_model, base_url=s.ollama_base_url, keep_alive=1800)


def embedding_prefixes(s: Settings) -> tuple[str, str]:
    """Task prefixes some embedding models are trained with: (document, query)."""
    if "nomic-embed" in s.embedding_model:
        return "search_document: ", "search_query: "
    return "", ""
