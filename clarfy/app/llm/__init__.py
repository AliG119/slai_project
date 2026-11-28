from .types import ChatResult, Usage
from .mock import MockLLM
from .codex_exec import CodexExecLLM
from .deepseek import DeepSeekFlashLLM
import os

def build_llm(settings):
    if settings.offline:
        return MockLLM(settings)
    if os.environ.get("DEEPSEEK_API_KEY", "").strip():
        return DeepSeekFlashLLM(settings)
    return CodexExecLLM(settings)

__all__ = ["ChatResult", "Usage", "MockLLM", "CodexExecLLM", "DeepSeekFlashLLM", "build_llm"]
