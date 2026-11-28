from .types import ChatResult, Usage
from .mock import MockLLM
from .codex_exec import CodexExecLLM

def build_llm(settings):
    return MockLLM(settings) if settings.offline else CodexExecLLM(settings)

__all__ = ["ChatResult", "Usage", "MockLLM", "CodexExecLLM", "build_llm"]
