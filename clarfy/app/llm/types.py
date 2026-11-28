from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable
from ..config import PRICING

TokenCallback = Callable[[str], None]


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if "一" <= ch <= "鿿")
    other = len(text) - cjk
    return max(1, int(cjk * 0.65 + other * 0.28))


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def cost(self, model: str) -> float:
        if model == "mock" or model.startswith("codex"):
            return 0.0
        prompt_price, completion_price = PRICING.get(model, (0.0, 0.0))
        return round(
            self.prompt_tokens / 1_000_000 * prompt_price
            + self.completion_tokens / 1_000_000 * completion_price,
            6,
        )

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
        )


@dataclass
class ChatResult:
    message: dict[str, Any]
    usage: Usage
    model: str
    latency_ms: float
    finish_reason: str = "stop"
    estimated_usage: bool = False


