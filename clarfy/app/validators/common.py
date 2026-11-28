"""纯校验函数：失败以明确错误码返回；校验器不执行写操作。"""
from __future__ import annotations
import math
import re
from ..config import parse_dt


class ValidationFailure(Exception):
    def __init__(self, code, message, data=None, policy_ids=None):
        super().__init__(message)
        self.code, self.message = code, message
        self.data, self.policy_ids = data or {}, policy_ids or []

    def result(self):
        return {"ok": False, "error": self.code, "message": self.message,
                "data": self.data, "policy_ids": self.policy_ids, "stage": "validation"}


def fail(code, message, **kwargs):
    raise ValidationFailure(code, message, **kwargs)


def validate_arguments(args, schema):
    if not isinstance(args, dict):
        fail("BAD_ARGS", "工具参数必须为 JSON 对象")
    missing = [key for key in schema.get("required", []) if key not in args]
    if missing:
        fail("MISSING_ARGS", "缺少必填参数：" + "、".join(missing))
    properties = schema.get("properties", {})
    if set(args) - set(properties):
        fail("UNKNOWN_ARGS", "存在未声明的工具参数")
    for key, value in args.items():
        spec = properties[key]
        expected = spec.get("type")
        if expected == "string" and not isinstance(value, str):
            fail("BAD_ARGS", f"{key} 必须为字符串")
        if expected == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
            fail("BAD_ARGS", f"{key} 必须为整数")
        if isinstance(value, str) and len(value) > 2000:
            fail("BAD_ARGS", f"{key} 内容过长")
        if "enum" in spec and value not in spec["enum"]:
            fail("INVALID_ENUM", f"{key} 不在允许范围内")


def require_user(ctx):
    if not ctx.user_id or ctx.user_id not in ctx.orders.user_ids():
        fail("USER_REQUIRED", "缺少有效的当前用户身份")


def text(args, key, max_length=500, allow_empty=False):
    value = args.get(key, "").strip()
    if not allow_empty and not value:
        fail("EMPTY_ARGUMENT", f"{key} 不能为空")
    if len(value) > max_length:
        fail("BAD_ARGS", f"{key} 超过 {max_length} 字限制")
    return value


def owned_order(args, ctx):
    require_user(ctx)
    order_id = text(args, "order_id", 80)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", order_id):
        fail("INVALID_ORDER_ID", "订单号格式不正确")
    order = ctx.orders.get(order_id)
    # 不泄露其他用户订单是否存在。
    if not order or order.get("user_id") != ctx.user_id:
        fail("ORDER_NOT_FOUND", "未找到当前用户可访问的订单", data={"order_id": order_id})
    ctx.validated["order"] = order
    return order


def valid_order_data(order):
    if order.get("status") not in {"待发货", "运输中", "已签收", "已取消"}:
        fail("INVALID_ORDER_DATA", "订单状态无效")
    amount = order.get("paid_amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount < 0:
        fail("INVALID_ORDER_DATA", "订单实付金额无效")
    if not isinstance(order.get("items"), list) or not order["items"] or not all(isinstance(i,dict) for i in order["items"]):
        fail("INVALID_ORDER_DATA", "订单缺少有效商品明细")
    for key in ("created_at", "paid_at", "shipped_at", "delivered_at"):
        if order.get(key):
            try:
                parse_dt(order[key])
            except (ValueError, TypeError):
                fail("INVALID_ORDER_DATA", f"订单 {key} 时间格式错误")


def explicit_write_request(message):
    # 不把「能申请吗」当作提交授权；否定或疑问时要求明确确认。
    if re.search(r"不要|别提交|不提交|取消申请|先别|能否|是否|可以.*吗|能.*吗|[？?]", message):
        return False
    return bool(re.search(r"(?:帮我|请|确认|立即|现在|直接|我要)(?:.{0,10})(?:提交|办理|申请|退款|退货|换货|开票)", message))


def valid_result(result):
    if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
        fail("INVALID_TOOL_RESULT", "工具返回结构无效")
    if result["ok"] and not isinstance(result.get("data"), dict):
        fail("INVALID_TOOL_RESULT", "成功结果缺少 data 对象")
    if not result["ok"] and not result.get("error"):
        fail("INVALID_TOOL_RESULT", "失败结果缺少错误码")


def require_fields(result, fields):
    valid_result(result)
    if result["ok"] and any(key not in result["data"] for key in fields):
        fail("INVALID_TOOL_RESULT", "工具成功结果缺少必要字段")
