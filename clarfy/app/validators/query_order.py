from .common import owned_order, valid_order_data, require_fields, fail

def before(args, ctx):
    valid_order_data(owned_order(args, ctx))

def after(result, args, ctx):
    require_fields(result, ("order_id", "paid_amount", "status", "items", "images"))
    if result["ok"] and result["data"]["order_id"] != ctx.validated["order"]["order_id"]:
        fail("INVALID_TOOL_RESULT", "返回订单与请求不符")
    if result["ok"]:
        expected = ctx.evidence_store.for_order(ctx.user_id, ctx.validated["order"]["order_id"]) if ctx.evidence_store else []
        if result["data"]["images"] != expected:
            fail("INVALID_TOOL_RESULT", "订单图片与已关联凭证不一致")
