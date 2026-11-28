"""工具注册与统一执行入口。

工具结果是唯一的「事实来源」：金额、政策编号、工单状态都只能来自这里，
模型输出会由护栏层与此处返回的事实做交叉校验。
"""
from __future__ import annotations

import json
import copy
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from ..rag import PolicyStore
from ..store import OrderStore
from ..validators import VALIDATORS
from ..validators.common import ValidationFailure, validate_arguments


@dataclass
class ToolContext:
    now: datetime
    orders: OrderStore
    policies: PolicyStore
    session_id: str = ""
    turn: int = 0
    meta: dict[str, Any] = field(default_factory=dict)
    user_id: str = ""
    write_authorized: bool = False
    validated: dict[str, Any] = field(default_factory=dict)
    evidence_store: Any = None
    presented_evidence: dict[str, list[str]] = field(default_factory=dict)
    presented_image_hashes: dict[str, dict[str, str]] = field(default_factory=dict)
    visual_model_evaluated: bool = False


ToolHandler = Callable[[dict[str, Any], ToolContext], dict[str, Any]]


def state_view(order):
    """用于演示和审计的实际业务状态，不包含测试预期或用户风控标签。"""
    if order is None:
        return None
    image = order.get("image_assessment") or {}
    return copy.deepcopy({
        "order_id": order["order_id"], "order_status": order["status"],
        "after_sale": order.get("after_sale"),
        "image_reviewed": bool(image.get("model_evaluated")),
        "image_risk_flags": image.get("risk_flags", []),
    })


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name not in VALIDATORS:
            raise ValueError(f"工具 {tool.name} 缺少独立校验器")
        self._tools[tool.name] = tool

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    def execute(self, name: str, raw_args: str | dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        started = time.perf_counter()
        tool = self._tools.get(name)
        if tool is None:
            return {
                "ok": False,
                "error": "UNKNOWN_TOOL",
                "message": f"不存在名为 {name} 的工具",
                "latency_ms": 0.0,
            }

        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError as exc:
                return {
                    "ok": False,
                    "error": "BAD_ARGS",
                    "message": f"参数 JSON 解析失败：{exc}",
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                }
        else:
            args = raw_args

        with ctx.orders.lock:
            ctx.validated = {}
            order, snapshot = None, None
            audit_order = None
            if name in {"create_after_sale_ticket", "assess_damage_images"} and isinstance(args, dict) and isinstance(args.get("order_id"), str):
                candidate = ctx.orders.get(args["order_id"])
                if candidate and candidate.get("user_id") == ctx.user_id:
                    audit_order = candidate
            before_state = state_view(audit_order)
            try:
                validate_arguments(args, tool.parameters)
                validator = VALIDATORS[name]
                validator.before(args, ctx)
                order = ctx.validated.get("order")
                if name in {"create_after_sale_ticket", "assess_damage_images"} and order is not None:
                    snapshot = copy.deepcopy(order)
                result = tool.handler(args, ctx)
                validator.after(result, args, ctx)
                if not result["ok"] and snapshot is not None:
                    order.clear()
                    order.update(snapshot)
            except ValidationFailure as exc:
                if snapshot is not None:
                    order.clear()
                    order.update(snapshot)
                result = exc.result()
            except Exception as exc:
                if snapshot is not None:
                    order.clear()
                    order.update(snapshot)
                result = {"ok": False, "error": "TOOL_ERROR",
                          "message": f"工具执行失败：{type(exc).__name__}: {exc}"}
            finally:
                ctx.validated = {}
            if audit_order is not None:
                result["state_change"] = {"before": before_state, "after": state_view(audit_order)}
        result.setdefault("tool", name)
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return result


def build_registry() -> ToolRegistry:
    from . import handoff, orders, rules, images

    registry = ToolRegistry()
    registry.register(orders.QUERY_ORDER)
    registry.register(orders.QUERY_LOGISTICS)
    registry.register(rules.CHECK_ELIGIBILITY)
    registry.register(rules.CREATE_TICKET)
    registry.register(handoff.TRANSFER_TO_HUMAN)
    registry.register(images.ASSESS_IMAGES)
    return registry
