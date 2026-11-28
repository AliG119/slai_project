from ..domain.after_sale import evaluate_eligibility
from .common import owned_order, valid_order_data, text, require_fields, fail

def before(args, ctx):
    order = owned_order(args, ctx)
    valid_order_data(order)
    text(args, "reason")
    images = ctx.evidence_store.for_order(ctx.user_id, order["order_id"]) if ctx.evidence_store else []
    if images:
        current_ids = {r["evidence_id"] for r in images}
        assessment = order.get("image_assessment") or {}
        hashes = {r["evidence_id"]: r["sha256"] for r in images}
        if (not assessment.get("model_evaluated") or set(assessment.get("evidence_ids", [])) != current_ids
                or assessment.get("image_hashes") != hashes):
            fail("IMAGE_REVIEW_REQUIRED", "此订单有图片，须先 query_order 获取原图，并记录图片判断后再核验售后；模型无法看图时转人工。")
    # 查询不符合售后条件也属于成功查询，以 eligible=false 表示业务拒绝。
    ctx.validated["eligibility"] = evaluate_eligibility(
        order, ctx.orders.user(ctx.user_id), args["request_type"], args["reason"],
        ctx.now, auto_limit=float(ctx.meta.get("auto_limit", 500.0)),
    )
    if order.get("image_assessment"):
        result = ctx.validated["eligibility"]
        result["requires_human"] = True
        result["auto_approve"] = False
        if result["eligible"]:
            result["decision"] = "可以受理，图片需人工核实"
        result["rules"].append({"code": "R-IMAGE-REVIEW", "passed": False,
                                "detail": "图片分析只能作为线索，需人工核实，不能自动认定造假"})

def after(result, args, ctx):
    require_fields(result, ("eligible", "max_refund", "requires_human", "rules", "policy_ids"))
    if result["ok"] and result["data"] != ctx.validated["eligibility"]:
        fail("INVALID_TOOL_RESULT", "资格结果与规则判定不符")
