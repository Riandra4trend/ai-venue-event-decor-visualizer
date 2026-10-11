"""Gemini integration (ARCHITECTURE §2.11). See :mod:`app.ai.gemini.client`."""

from app.ai.gemini.client import GeminiClient, LLMUnavailable, SafeImage, ToolSpec, get_gemini, reset_gemini

__all__ = ["GeminiClient", "LLMUnavailable", "SafeImage", "ToolSpec", "get_gemini", "reset_gemini"]
