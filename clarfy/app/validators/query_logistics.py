from ..config import parse_dt
from .common import owned_order, valid_order_data, require_fields, fail

def before(args, ctx):
    order = owned_order(args, ctx)
    valid_order_data(order)
    try:
        for event in order.get("logistics_events") or []:
            if not parse_dt(event["time"]):
                raise ValueError()
    except (KeyError, TypeError, ValueError):
        fail("INVALID_LOGISTICS_DATA", "物流轨迹时间缺失或格式错误")

def after(result, args, ctx):
    require_fields(result, ("order_id", "status", "events"))
    if result["ok"] and result["data"]["order_id"] != ctx.validated["order"]["order_id"]:
        fail("INVALID_TOOL_RESULT", "返回物流与订单不符")
