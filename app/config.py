"""Runtime settings, read from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass

try:  # optional: load .env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class Settings:
    # Memory backend: "hindsight" (Cloud or self-hosted) or "local" (offline, for tests/simulation)
    memory_backend: str = os.getenv("MEMORY_BACKEND", "hindsight" if os.getenv("HINDSIGHT_API_KEY") or os.getenv("HINDSIGHT_BASE_URL") else "local")
    hindsight_base_url: str = os.getenv("HINDSIGHT_BASE_URL", "https://api.hindsight.ai")
    hindsight_api_key: str | None = os.getenv("HINDSIGHT_API_KEY") or None
    bank_id: str = os.getenv("HINDSIGHT_BANK_ID", "dispatch-hyderabad")

    # LLM (any OpenAI-compatible endpoint; Groq by default)
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    llm_api_key: str | None = os.getenv("LLM_API_KEY") or os.getenv("GROQ_API_KEY") or None
    llm_model: str = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
    llm_fallback_model: str = os.getenv("LLM_FALLBACK_MODEL", "qwen/qwen3-32b")

    # Local backend persistence
    local_store_path: str = os.getenv("LOCAL_STORE_PATH", "data/local_memory.json")


settings = Settings()
