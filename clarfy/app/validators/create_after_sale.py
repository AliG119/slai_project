from ..domain.after_sale import OPEN_AFTER_SALE_STATUSES
from .check_after_sale import before as check_before
from .common import fail, text, require_fields

def before(args, ctx):
    check_before(args, ctx)  # 每次写入前重新核验，不使用历史模型结论。
    if not ctx.write_authorized:
        fail("CONFIRMATION_REQUIRED", "当前仅为咨询，请明确确认提交售后申请")
    text(args, "note", 300, allow_empty=True)
    order = ctx.validated["order"]
    existing = order.get("after_sale")
    if existing and existing.get("status") in OPEN_AFTER_SALE_STATUSES:
        if existing.get("type") == args["request_type"]:
            ctx.validated["existing_ticket"] = existing
            return  # 幂等重复成功，不覆盖原工单。
        fail("ACTIVE_TICKET_CONFLICT", "已有其他类型售后正在处理，请先处理现有工单")
    decision = ctx.validated["eligibility"]
    if not decision["eligible"]:
        fail("NOT_ELIGIBLE", "当前规则不允许创建售后单", data=decision,
             policy_ids=decision["policy_ids"])
    # 尚无完整的人工验真闭环：要求凭证的申请必须先由人工核实。
    if decision["evidence_required"]:
        decision["requires_human"] = True
        decision["auto_approve"] = False
        decision["decision"] = "可以登记，需人工核实凭证"

def after(result, args, ctx):
    require_fields(result, ("ticket_id", "status", "order_id", "approved_amount"))
    if not result["ok"]:
        return
    ticket = result["data"]
    if ticket["order_id"] != ctx.validated["order"]["order_id"]:
        fail("INVALID_TOOL_RESULT", "售后工单订单不匹配")
    if ticket.get("duplicated"):
        if ticket["ticket_id"] != ctx.validated["existing_ticket"]["ticket_id"]:
            fail("INVALID_TOOL_RESULT", "重复请求返回了新工单")
        return
    decision = ctx.validated["eligibility"]
    expected_status = "pending_human" if decision["requires_human"] else "auto_approved"
    expected_amount = 0.0 if decision["requires_human"] else decision["max_refund"]
    if ticket["status"] != expected_status or ticket["approved_amount"] != expected_amount:
        fail("INVALID_TOOL_RESULT", "写入结果违反审批状态或金额限制")
