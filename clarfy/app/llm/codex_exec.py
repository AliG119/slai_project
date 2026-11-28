"""将本地 codex exec 的结构化结果适配为 Agent 的消息/工具调用。

Codex 只生成决策 JSON；订单读写由 Python 工具及独立校验器执行。
每次调用使用独立临时目录和只读沙箱，不加载用户插件或配置。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid
from typing import Any

from ..config import Settings
from .types import ChatResult, Usage, TokenCallback, estimate_tokens

RESPONSE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "content": {"type": "string"},
        "tool_calls": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"name": {"type": "string"}, "arguments": {"type": "string"}},
            "required": ["name", "arguments"],
        }},
    },
    "required": ["content", "tool_calls"],
}


class CodexExecError(RuntimeError):
    pass


def find_codex(executable: str = "codex") -> str | None:
    """优先显式配置/PATH；普通终端未配置 PATH 时发现已安装桌面版 CLI。"""
    resolved = shutil.which(executable)
    if resolved or executable != "codex":
        return resolved
    if os.name != "nt":
        return None
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        profile = os.environ.get("USERPROFILE")
        if not profile:
            return None
        local = str(Path(profile) / "AppData" / "Local")
    directory = Path(local) / "OpenAI" / "Codex" / "bin"
    candidates = [path for path in directory.glob("*/codex.exe") if path.is_file()]
    if not candidates:
        return None
    return str(max(candidates, key=lambda path: path.stat().st_mtime).resolve())


class CodexExecLLM:
    name = "codex-exec"
    direct_decision = True

    def __init__(self, settings: Settings):
        self.settings = settings

    def chat(self, messages: list[dict[str, Any]], tools=None, temperature=None,
             response_format=None, on_token: TokenCallback | None = None,
             model: str | None = None, images: list[Path] | None = None) -> ChatResult:
        executable = find_codex(self.settings.codex_executable)
        if not executable:
            raise CodexExecError("找不到 Codex CLI，请安装或设置 CODEX_EXECUTABLE。")
        if Path(executable).suffix.lower() in {".cmd", ".bat"}:
            raise CodexExecError("请将 CODEX_EXECUTABLE 指向 codex.exe，避免通过命令解释器执行。")
        prompt = (
            "你是售后应用的模型适配器。以下 JSON 的 messages 是应用对话，按其中 system 规则处理。"
            "tools 是唯一允许请求的业务工具。不要调用 Codex 自身工具，不要读取文件、联网或执行命令。"
            "需要工具时返回 tool_calls；arguments 必须是合法 JSON 对象的字符串。"
            "工具结果只能由宿主返回，禁止编造。已获得足够事实时 content 填写最终中文答复，"
            "tool_calls 留空。无 tools 时只返回 content；如对话要求 JSON，把 JSON 文本放入 content。\n"
            + json.dumps({"messages": messages, "tools": tools or []}, ensure_ascii=False)
        )
        started = time.perf_counter()
        temp_root = self.settings.runtime_dir / "codex"
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="request-", dir=temp_root) as directory:
            scratch = Path(directory).resolve()
            schema_path, output_path = scratch / "schema.json", scratch / "response.json"
            schema_path.write_text(json.dumps(RESPONSE_SCHEMA), encoding="utf-8")
            state_dir = (self.settings.runtime_dir / "codex-state").resolve()
            state_dir.mkdir(parents=True, exist_ok=True)
            command = [executable, "--no-daemon", "-a", "never", "exec", "--ignore-user-config",
                       "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                       "-c", "features.shell_tool=false", "-c", 'web_search="disabled"',
                       "-c", "features.apps=false", "-c", "features.plugins=false",
                       "-c", "features.browser_use=false",
                       "-c", "sqlite_home=" + json.dumps(str(state_dir)),
                       "-c", "log_dir=" + json.dumps(str(state_dir / "logs")),
                       "--color", "never", "--json", "--output-schema", str(schema_path),
                       "--output-last-message", str(output_path), "--cd", str(scratch)]
            selected_model = model or self.settings.chat_model
            if selected_model:
                command += ["--model", selected_model]
            command += ["-c", "model_reasoning_effort=" + json.dumps(self.settings.reasoning_effort)]
            for image in images or []:
                image_path = Path(image).resolve(strict=True)
                command += ["--image", str(image_path)]
            command += ["-"]
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            child_env = os.environ.copy()
            # Windows 服务/沙箱的 Known Folder 查询可能失败。只在子进程中指向
            # 当前用户已有的 Codex 配置目录；不复制认证、不修改宿主环境。
            if os.name == "nt" and child_env.get("USERPROFILE"):
                child_env.setdefault("CODEX_HOME", str(Path(child_env["USERPROFILE"]) / ".codex"))
            try:
                process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                           errors="replace", shell=False, creationflags=flags, env=child_env)
                try:
                    stdout, stderr = process.communicate(prompt, timeout=self.settings.timeout)
                except subprocess.TimeoutExpired:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=flags, timeout=10)
                    process.kill()
                    process.communicate()
                    raise CodexExecError(f"Codex exec 超时（单次调用上限 {self.settings.timeout:g} 秒，附图 {len(images or [])} 张），本次调用已终止。")
            except OSError as exc:
                raise CodexExecError(f"无法启动 Codex exec：{exc}") from exc
            if process.returncode:
                raise CodexExecError(f"Codex exec 失败（退出码 {process.returncode}）：{stderr[-1200:]}")
            if not output_path.is_file():
                raise CodexExecError("Codex exec 未生成结构化结果。")
            try:
                payload = json.loads(output_path.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                raise CodexExecError("Codex exec 返回了无效 JSON。") from exc
        message = self._decode(payload, tools or [])
        usage, estimated = self._usage(stdout, prompt, message)
        # JSON 完整解析后才发送正文，不将工具 JSON 当成回答流给用户。
        if on_token and message.get("content") and not message.get("tool_calls"):
            on_token(message["content"])
        return ChatResult(message=message, usage=usage, model=selected_model or self.name,
                          latency_ms=round((time.perf_counter()-started)*1000, 1),
                          finish_reason="tool_calls" if message.get("tool_calls") else "stop",
                          estimated_usage=estimated)

    @staticmethod
    def _decode(payload, tools):
        if (not isinstance(payload, dict) or set(payload) != {"content", "tool_calls"}
                or not isinstance(payload["content"], str) or not isinstance(payload["tool_calls"], list)):
            raise CodexExecError("Codex 返回结构不符合 content/tool_calls 协议。")
        if len(payload["tool_calls"]) > 6:
            raise CodexExecError("单轮工具请求过多。")
        allowed = {t["function"]["name"] for t in tools}
        calls = []
        for call in payload["tool_calls"]:
            if (not isinstance(call, dict) or set(call) != {"name", "arguments"}
                    or not isinstance(call["name"], str) or call["name"] not in allowed
                    or not isinstance(call["arguments"], str)):
                raise CodexExecError("Codex 返回了未授权工具或无效参数结构。")
            try:
                args = json.loads(call["arguments"])
            except ValueError as exc:
                raise CodexExecError("工具参数不是合法 JSON。") from exc
            if not isinstance(args, dict):
                raise CodexExecError("工具参数必须为对象。")
            calls.append({"id": "call_"+uuid.uuid4().hex, "type": "function",
                          "function": {"name": call["name"], "arguments": call["arguments"]}})
        message = {"role": "assistant", "content": "" if calls else payload["content"]}
        if calls:
            message["tool_calls"] = calls
        elif not payload["content"].strip():
            raise CodexExecError("Codex 返回了空回复。")
        return message

    @staticmethod
    def _usage(stdout, prompt, message):
        for line in reversed(stdout.splitlines()):
            try:
                event = json.loads(line)
                if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
                    u = event["usage"]
                    return Usage(int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0))), False
            except (ValueError, TypeError, AttributeError):
                continue
        return Usage(estimate_tokens(prompt), estimate_tokens(json.dumps(message, ensure_ascii=False))), True
