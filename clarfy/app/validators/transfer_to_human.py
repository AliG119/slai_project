from .common import require_user, owned_order, text, require_fields, fail

def before(args, ctx):
    require_user(ctx)
    text(args, "reason", 200)
    text(args, "summary", 300)
    if args.get("order_id", "").strip():
        owned_order(args, ctx)

def after(result, args, ctx):
    require_fields(result, ("ticket_id", "priority", "queue", "sla_minutes"))
    if result["ok"] and (result["data"]["priority"] not in {"P0", "P1", "P2"}
                         or result["data"]["sla_minutes"] <= 0):
        fail("INVALID_TOOL_RESULT", "转人工返回了无效优先级或等待时间")
