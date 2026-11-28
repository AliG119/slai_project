"""DeepSeek Flash vision adapter. The API key is read only from the process environment."""
import base64
import json
import mimetypes
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .types import ChatResult, Usage


class DeepSeekFlashLLM:
    name = "deepseek-flash"
    direct_decision = True

    def __init__(self, settings):
        self.settings = settings

    def chat(self, messages, tools=None, temperature=None, response_format=None,
             on_token=None, model=None, images: list[Path] | None = None):
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key:
            raise RuntimeError("未设置 DEEPSEEK_API_KEY")
        if tools:
            raise ValueError("单次判断模式不支持模型工具调用")
        converted = [{"role": m["role"], "content": m["content"]} for m in messages]
        if images:
            blocks = [{"type": "text", "text": str(converted[-1]["content"])}]
            for image in images:
                image = Path(image)
                mime = mimetypes.guess_type(image.name)[0] or "image/jpeg"
                encoded = base64.b64encode(image.read_bytes()).decode("ascii")
                blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
            converted.append({"role": "user", "content": blocks})
        payload = {
            "model": model or self.name,
            "messages": converted,
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "max_tokens": 900,
            "stream": False,
        }
        request = Request("https://api.deepseek.com/chat/completions",
                          data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                          method="POST")
        start = time.perf_counter()
        try:
            with urlopen(request, timeout=min(self.settings.timeout, 60)) as response:
                result = json.load(response)
        except HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", "replace")
            raise RuntimeError(f"DeepSeek HTTP {exc.code}: {detail}") from None
        except URLError as exc:
            raise RuntimeError(f"DeepSeek 网络错误: {exc.reason}") from None
        choice = result["choices"][0]
        content = choice["message"].get("content") or ""
        if not content.strip():
            raise RuntimeError("DeepSeek 返回空内容")
        usage = result.get("usage") or {}
        return ChatResult(message={"role": "assistant", "content": content},
                          usage=Usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)),
                          model=result.get("model", self.name),
                          latency_ms=round((time.perf_counter() - start) * 1000, 1),
                          finish_reason=choice.get("finish_reason") or "stop")
