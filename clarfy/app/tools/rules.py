"""售后查询和建单执行；调用前提在 app.validators，业务规则在 app.domain。"""
from __future__ import annotations
from typing import Any
from .ids import next_id
from .registry import Tool, ToolContext
from ..domain.after_sale import (
    REQUEST_TYPES, OPEN_AFTER_SALE_STATUSES, canonical_request_type,
    canonical_reason, evaluate_eligibility,
)

def _check_handler(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    result = ctx.validated["eligibility"]
    return {
        "ok": True,
        "data": result,
        "policy_ids": result["policy_ids"],
        "authorized_max_refund": result["max_refund"],
    }


def _sla_for(request_type: str, auto: bool) -> tuple[str, int]:
    if not auto:
        return "30 分钟内完成审核", 30
    mapping = {
        "退货退款": ("预计 1-3 个工作日原路退回", 2880),
        "仅退款": ("预计 2 小时内到账", 120),
        "换货": ("48 小时内完成换货审核", 2880),
        "维修": ("2 小时内联系您预约维修", 120),
        "价保": ("差价预计 1-3 个工作日原路退回", 2880),
        "物流": ("补偿券预计 24 小时内到账", 1440),
        "发票": ("电子发票 24 小时内开具", 1440),
        "投诉": ("5 分钟内人工响应", 5),
    }
    return mapping.get(request_type, ("预计 1-3 个工作日处理完成", 2880))


def _create_handler(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    order = ctx.validated["order"]
    rt = args["request_type"]
    reason = canonical_reason(args["reason"])
    note = args.get("note", "")

    existing = order.get("after_sale")
    if (
        existing
        and existing.get("status") in OPEN_AFTER_SALE_STATUSES
        and existing.get("type") == rt
    ):
        return {
            "ok": True,
            "data": {
                **existing,
                "order_id": order["order_id"],
                "user_id": order["user_id"],
                "duplicated": True,
                "message": "该订单已有处理中的同类售后单，本次未重复创建",
            },
            "policy_ids": ["P-REF-003"],
        }

    result = ctx.validated["eligibility"]

    requires_human = result["requires_human"]
    status = "pending_human" if requires_human else "auto_approved"
    approved = 0.0 if requires_human else result["max_refund"]
    sla, sla_minutes = _sla_for(rt, not requires_human)
    ticket_id = next_id("AS", ctx.now)

    ticket = {
        "ticket_id": ticket_id,
        "order_id": order["order_id"],
        "user_id": order.get("user_id"),
        "type": rt,
        "request_type": rt,
        "reason": reason,
        "status": status,
        "status_label": "待人工审核" if requires_human else "已自动受理",
        "approved_amount": approved,
        "max_refund": result["max_refund"],
        "requires_human": requires_human,
        "created_at": ctx.now.isoformat(),
        "sla": sla,
        "sla_minutes": sla_minutes,
        "note": note,
        "policy_ids": result["policy_ids"],
        "duplicated": False,
    }
    order["after_sale"] = ticket
    order.setdefault("audit", []).append(
        {
            "at": ctx.now.isoformat(),
            "action": "create_after_sale_ticket",
            "ticket_id": ticket_id,
            "status": status,
        }
    )
    return {"ok": True, "data": ticket, "policy_ids": result["policy_ids"]}


CHECK_ELIGIBILITY = Tool(
    name="check_after_sale_eligibility",
    description=(
        "判定订单是否满足某类售后条件，并返回规则判定明细、最多可退金额、是否需要人工审批、"
        "所需凭证和政策编号。涉及退货、退款、换货、维修、价保、发票、物流补偿时，必须先调用本工具，"
        "回复中的金额只能引用本工具返回的 max_refund。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "description": "订单号，例如 TB2026102200101"},
            "request_type": {
                "type": "string",
                "enum": REQUEST_TYPES,
                "description": "售后类型",
            },
            "reason": {
                "type": "string",
                "description": "消费者的具体原因，例如：质量问题、七天无理由、未收到货、降价",
            },
        },
        "required": ["order_id", "request_type", "reason"],
    },
    handler=_check_handler,
)


CREATE_TICKET = Tool(
    name="create_after_sale_ticket",
    description=(
        "创建售后工单。仅当消费者明确要求提交/申请/办理时调用。写操作会重新校验规则，"
        "不满足条件会返回 NOT_ELIGIBLE；金额超过 500 元或风控命中时自动转为待人工审核。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "description": "订单号"},
            "request_type": {"type": "string", "enum": REQUEST_TYPES, "description": "售后类型"},
            "reason": {"type": "string", "description": "消费者的原因"},
            "note": {"type": "string", "description": "需要记录给人工客服的补充说明，可为空"},
        },
        "required": ["order_id", "request_type", "reason"],
    },
    handler=_create_handler,
)
