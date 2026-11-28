"""在启动 CarePilot 前验证真实 Codex exec；绝不回退到 Mock。"""
from __future__ import annotations
import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from .codex_exec import CodexExecLLM, find_codex
from ..config import load_settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    settings = replace(load_settings(), offline=False)
    report = {"time": datetime.now().astimezone().isoformat(), "passed": False, "provider": "codex-exec"}
    report["executable"] = find_codex(settings.codex_executable)
    print("Codex CLI：" + (report["executable"] or "未找到"))
    try:
        result = CodexExecLLM(settings).chat([
            {"role": "system", "content": "连接自检，只回复 CAREPILOT_OK，不调用任何工具。"},
            {"role": "user", "content": "请确认连接。"},
        ])
        reply = result.message.get("content", "").strip()
        if reply != "CAREPILOT_OK":
            raise RuntimeError("已收到模型响应，但自检回复不符合协议：" + reply[:200])
        report.update(passed=True, reply=reply, model=result.model)
        print("真实 Codex exec 调用成功。")
    except Exception as exc:
        report["error"] = str(exc)
        print("真实 Codex exec 自检失败：" + str(exc))
        print("未使用离线 Mock，尚未确认真实模型可用。")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("检查报告：" + str(args.report.resolve()))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
