"""CLI adapters package."""

from backend.orchestrator.adapters.base import (
    AdapterResult,
    BaseCLIAdapter,
    PreflightResult,
    build_sanitized_env,
    compress_stdout,
    detect_rate_limit,
)
from backend.orchestrator.adapters.claude_cli import ClaudeCLIAdapter
from backend.orchestrator.adapters.codex_cli import CodexCLIAdapter
from backend.orchestrator.adapters.gemini_cli import GeminiCLIAdapter
from backend.orchestrator.adapters.mock_cli import MockCLIAdapter

__all__ = [
    "AdapterResult",
    "BaseCLIAdapter",
    "PreflightResult",
    "ClaudeCLIAdapter",
    "CodexCLIAdapter",
    "GeminiCLIAdapter",
    "MockCLIAdapter",
    "build_sanitized_env",
    "compress_stdout",
    "detect_rate_limit",
]
