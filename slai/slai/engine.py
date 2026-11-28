"""Deterministic, auditable after-sales decisions. No network or state mutations.

All amounts are Decimal values in yuan. The caller, never a language model,
decides when to persist a decision and only APPROVED can change paid totals.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from typing import Any


CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MONEY_PATTERN = re.compile(r"^\d{1,12}(?:\.\d{1,2})?$")


def _money(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError(f"{field} 必须是最多两位小数的非负金额字符串")
    raw = str(value)
    if not MONEY_PATTERN.fullmatch(raw):
        raise ValueError(f"{field} 必须是最多两位小数的非负金额字符串")
    return Decimal(raw).quantize(CENT, rounding=ROUND_HALF_UP)


def _fmt(value: Decimal) -> str:
    return format(value.quantize(CENT, rounding=ROUND_HALF_UP), ".2f")


def _integer(value: Any, field: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{field} 必须是大于等于 {minimum} 的整数")
    return value


def _date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{field} 必须使用 YYYY-MM-DD 日期格式")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} 不是有效日期") from exc


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空文本")
    return value


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} 必须是 true 或 false")
    return value


def _required(obj: dict, field: str, context: str) -> Any:
    if field not in obj:
        raise ValueError(f"{context} 缺少字段 {field}")
    return obj[field]


def _object(value: Any, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象")
    return value


def _validate(order: dict, buyer: dict, request: dict, policy: dict, prior: dict) -> dict:
    for value, label in ((order, "order"), (buyer, "buyer"), (request, "request"),
                         (policy, "policy"), (prior, "prior")):
        _object(value, label)
    if "risk_approved" in prior:
        _boolean(prior["risk_approved"], "risk_approved")
    for obj, label, fields in (
        (order, "order", ("id", "buyer_id", "delivered_at", "items", "coupon")),
        (buyer, "buyer", ("id", "orders_90d", "returns_90d", "refund_only_90d")),
        (request, "request", ("order_id", "sku", "quantity", "reason", "request_type",
                              "evidence", "return_received", "as_of")),
        (policy, "policy", ("version", "thresholds", "rules")),
        (prior, "prior", ("refunded_quantities", "refunded_amount")),
    ):
        for field in fields:
            _required(obj, field, label)
    for obj, field in ((order, "id"), (order, "buyer_id"), (buyer, "id"),
                       (request, "order_id"), (request, "sku")):
        _text(obj[field], field)
    if order["buyer_id"] != buyer["id"]:
        raise ValueError("订单与买家记录不匹配")
    if order["id"] != request["order_id"]:
        raise ValueError("申请单号与读取的订单不匹配")
    delivered = _date(order["delivered_at"], "delivered_at")
    as_of = _date(request["as_of"], "as_of")
    quantity = _integer(request["quantity"], "quantity", 1)
    if request["reason"] not in ("no_reason", "quality", "missing"):
        raise ValueError("reason 只能是 no_reason、quality 或 missing")
    if request["request_type"] not in ("return_refund", "refund_only"):
        raise ValueError("request_type 只能是 return_refund 或 refund_only")
    _boolean(request["evidence"], "evidence")
    _boolean(request["return_received"], "return_received")
    if "message" in request and not isinstance(request["message"], str):
        raise ValueError("message 必须是文本")
    requested = None
    if request.get("requested_amount") is not None:
        requested = _money(request["requested_amount"], "requested_amount")
    if not isinstance(order["items"], list) or not order["items"]:
        raise ValueError("订单 items 必须是非空列表")
    items = {}
    gross = ZERO
    for index, item in enumerate(order["items"]):
        _object(item, f"items[{index}]")
        for field in ("sku", "name", "category", "unit_price", "quantity", "opened", "warranty_days"):
            _required(item, field, f"items[{index}]")
        sku = _text(item["sku"], "sku")
        _text(item["name"], "name")
        if sku in items:
            raise ValueError(f"订单存在重复 sku: {sku}")
        if item["category"] not in ("food", "electronics"):
            raise ValueError("商品 category 只能是 food 或 electronics")
        unit_price = _money(item["unit_price"], "unit_price")
        item_quantity = _integer(item["quantity"], "items.quantity", 1)
        _boolean(item["opened"], "opened")
        _integer(item["warranty_days"], "warranty_days")
        items[sku] = {**item, "unit_price_decimal": unit_price}
        gross += unit_price * item_quantity
    if request["sku"] not in items:
        raise ValueError(f"订单中不存在 sku: {request['sku']}")
    item = items[request["sku"]]
    if quantity > item["quantity"]:
        raise ValueError("申请数量超过订单商品数量")

    threshold = discount = ZERO
    coupon = order["coupon"]
    if coupon is not None:
        _object(coupon, "coupon")
        threshold = _money(_required(coupon, "threshold", "coupon"), "coupon.threshold")
        discount = _money(_required(coupon, "discount", "coupon"), "coupon.discount")
        if threshold <= ZERO or discount > threshold or gross < threshold:
            raise ValueError("优惠券需满足原单门槛，且减免不能超过门槛")

    quantities = _object(prior["refunded_quantities"], "refunded_quantities")
    returned_gross = ZERO
    for sku, returned_quantity in quantities.items():
        _integer(returned_quantity, f"refunded_quantities.{sku}")
        if sku not in items or returned_quantity > items[sku]["quantity"]:
            raise ValueError("历史退款商品或数量与订单不一致")
        returned_gross += items[sku]["unit_price_decimal"] * returned_quantity
    refunded = _money(prior["refunded_amount"], "refunded_amount")
    paid = gross - discount
    if refunded > paid:
        raise ValueError("历史退款金额超过原单实付金额")

    thresholds = _object(policy["thresholds"], "thresholds")
    for field in ("return_days", "small_refund_limit", "min_orders_for_rate",
                  "high_return_rate", "refund_only_count"):
        _required(thresholds, field, "policy.thresholds")
    _integer(thresholds["return_days"], "return_days", 1)
    _money(thresholds["small_refund_limit"], "small_refund_limit")
    _integer(thresholds["min_orders_for_rate"], "min_orders_for_rate", 1)
    _integer(thresholds["refund_only_count"], "refund_only_count", 1)
    try:
        rate = Decimal(str(thresholds["high_return_rate"]))
        if not rate.is_finite() or not ZERO <= rate <= 1:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise ValueError("high_return_rate 必须是 0 到 1 之间的比例") from None
    for field in ("orders_90d", "returns_90d", "refund_only_90d"):
        _integer(buyer[field], field)
    if buyer["returns_90d"] > buyer["orders_90d"] or buyer["refund_only_90d"] > buyer["orders_90d"]:
        raise ValueError("买家退货或仅退款次数不能超过订单次数")
    if not isinstance(policy["rules"], list):
        raise ValueError("policy.rules 必须是规则列表")
    rule_ids = set()
    for rule in policy["rules"]:
        _object(rule, "rule")
        for field in ("id", "title", "text"):
            _text(_required(rule, field, "rule"), f"rule.{field}")
        if rule["id"] in rule_ids:
            raise ValueError("policy.rules 存在重复规则编号")
        rule_ids.add(rule["id"])
    expected = {f"R{i:02d}" for i in range(1, 11)}
    if not expected.issubset(rule_ids):
        raise ValueError("policy.rules 必须包含 R01 至 R10 规则")
    return {"delivered": delivered, "as_of": as_of, "quantity": quantity,
            "requested": requested, "item": item, "items": items, "gross": gross,
            "threshold": threshold, "discount": discount, "returned_gross": returned_gross,
            "refunded": refunded, "paid": paid, "thresholds": thresholds, "rate": rate}


def evaluate(order: dict, buyer: dict, request: dict, policy: dict,
             prior: dict | None = None) -> dict:
    """Evaluate one request using the supplied immutable business snapshot.

    ``prior`` describes executed refunds only. WAITING_RETURN and human-review
    decisions must never be added to its quantities or amounts.
    """
    if prior is None:
        prior = {"refunded_quantities": {}, "refunded_amount": "0.00"}
    values = _validate(order, buyer, request, policy, prior)
    item = values["item"]
    thresholds = values["thresholds"]
    days = (values["as_of"] - values["delivered"]).days
    request_gross = item["unit_price_decimal"] * values["quantity"]
    remaining_before = values["gross"] - values["returned_gross"]
    remaining = max(ZERO, remaining_before - request_gross)
    coupon_before = values["discount"] if remaining_before >= values["threshold"] else ZERO
    coupon_retained = values["discount"] if remaining >= values["threshold"] else ZERO
    recovery = coupon_before - coupon_retained
    remaining_net = remaining - coupon_retained
    cumulative = max(ZERO, values["paid"] - remaining_net)
    refund = max(ZERO, min(values["paid"] - values["refunded"], cumulative - values["refunded"]))
    calculation = {
        "currency": "CNY", "order_gross": _fmt(values["gross"]),
        "original_discount": _fmt(values["discount"]), "order_paid": _fmt(values["paid"]),
        "refunded_before": _fmt(values["refunded"]), "request_gross": _fmt(request_gross),
        "remaining_gross": _fmt(remaining), "remaining_discount": _fmt(coupon_retained),
        "coupon_recovery": _fmt(recovery), "cumulative_refund_limit": _fmt(cumulative),
        "refund_amount": _fmt(refund),
        "explanation": (
            f"原单实付 {_fmt(values['paid'])} 元；本次商品原价 {_fmt(request_gross)} 元；"
            f"保留商品原价 {_fmt(remaining)} 元，保留优惠 {_fmt(coupon_retained)} 元；"
            f"累计可退上限 {_fmt(cumulative)} 元，已退 {_fmt(values['refunded'])} 元，"
            f"本次核算 {_fmt(refund)} 元。运费不计入本演示商品退款。"
        ),
    }
    base_rules = ["R04", "R08", "R10"]
    risk_flags: list[str] = []
    rate = Decimal(buyer["returns_90d"]) / Decimal(max(1, buyer["orders_90d"]))
    if buyer["orders_90d"] >= thresholds["min_orders_for_rate"] and rate >= values["rate"]:
        risk_flags.append(f"近90天退货率 {_fmt(rate * 100)}%，需人工核验")
    if buyer["refund_only_90d"] >= thresholds["refund_only_count"]:
        risk_flags.append(f"近90天仅退款申请 {buyer['refund_only_90d']} 次，需人工核验")

    def result(decision: str, reason: str, next_action: str, *rules: str) -> dict:
        return {
            "decision": decision, "reason": reason, "next_action": next_action,
            "rule_ids": list(dict.fromkeys([*rules, *base_rules])),
            "calculation": calculation, "risk_flags": list(risk_flags),
            "days_since_delivery": days, "policy_version": policy["version"],
        }

    if days < 0:
        risk_flags.append("申请日期早于签收日期")
        return result("MANUAL_REVIEW", "申请日期早于签收日期，订单时间线存在冲突。",
                      "暂停自动打款，核对签收记录与申请日期。", "R09")
    available = item["quantity"] - prior["refunded_quantities"].get(item["sku"], 0)
    if values["quantity"] > available:
        return result("REJECTED", "申请数量超过该商品尚未退款的数量，已阻止重复退款。",
                      "核对已执行退款记录；如有异议请联系店长。", "R08")
    expected_before = max(ZERO, values["paid"] - (remaining_before - coupon_before))
    if values["refunded"] != expected_before:
        risk_flags.append("历史退款数量与金额不一致")
        return result("MANUAL_REVIEW", "历史退款金额与商品数量不能按当前优惠规则核对一致。",
                      "暂停自动打款，人工核对历史退款与当时规则。", "R08")
    if risk_flags and not prior.get("risk_approved", False):
        return result("MANUAL_REVIEW", "买家历史触发复核阈值；这仅代表需要核验，不等于认定违规。",
                      "暂停自动打款，转店长核验订单、凭证与历史售后记录。", "R06")
    if request["reason"] == "no_reason":
        if days > thresholds["return_days"]:
            return result("REJECTED", f"签收已 {days} 天，超过本演示规则的无理由退货期限。",
                          "如确有质量问题，可改为质量售后并提供凭证。", "R01")
        if item["category"] == "food" and item["opened"]:
            return result("REJECTED", "食品已拆封，不符合本店演示规则的无理由退货条件。",
                          "如有质量或缺件问题，请选择相应原因并提供凭证。", "R02")
        if item["category"] == "electronics" and item["opened"]:
            return result("MANUAL_REVIEW", "数码商品已拆封，需要人工确认是否影响再次销售。",
                          "请客服核验商品完整性与退货条件，未经复核不自动退款。", "R02")
        if request["request_type"] == "refund_only":
            return result("MANUAL_REVIEW", "无理由售后需退回商品，仅退款申请不满足自动处理条件。",
                          "与买家确认改为退货退款，或由店长核验特殊情况。", "R05")
    else:
        if request["reason"] == "quality" and days > thresholds["return_days"]:
            if item["category"] == "electronics" and item["warranty_days"] > 0 and days <= item["warranty_days"]:
                if not request["evidence"]:
                    return result("NEED_EVIDENCE", "已超无理由期限但仍在数码商品质保期内，需补充故障凭证。",
                                  "请提供故障描述、照片或视频，补证后进入质保换新流程。", "R03", "R07")
                return result("WARRANTY_REPLACEMENT", "质量问题在质保期内，切换为质保换新处理，不执行退款。",
                              "创建换新核验任务，确认故障和回收安排后补发；本次不打款。", "R07")
            return result("MANUAL_REVIEW", "质量问题已超无理由期限，当前规则无法自动确认退款或质保资格。",
                          "转店长核验质量责任、凭证及可用售后方案。", "R07")
        if not request["evidence"]:
            return result("NEED_EVIDENCE", "质量或缺件售后需要凭证，当前申请尚未提供。",
                          "请补充损坏、故障或缺件照片/视频及说明，再提交判断。", "R03")
    if cumulative < values["refunded"]:
        return result("MANUAL_REVIEW", "本次退货触发优惠回收，既有退款使本次无法直接结算。",
                      "人工确认优惠差额及退款方案；本次不自动打款。", "R04")
    if refund <= ZERO:
        if request_gross > ZERO and recovery > ZERO:
            return result("MANUAL_REVIEW", "优惠回收抵扣了本次可退金额，需人工确认结算方案。",
                          "请店长核对优惠门槛与退款差额；本次不自动打款。", "R04")
        return result("REJECTED", "本单没有剩余可退商品款。", "核对原单实付与已执行退款记录。", "R08")
    requested = values["requested"]
    if requested is not None and requested != refund:
        return result("MANUAL_REVIEW", f"申请金额 {_fmt(requested)} 元与确定性核算金额 {_fmt(refund)} 元不一致。",
                      "人工确认差异，或按核算金额重新提交，禁止由模型修改金额。", "R04")
    if request["request_type"] == "refund_only":
        small_limit = _money(thresholds["small_refund_limit"], "small_refund_limit")
        if refund > small_limit:
            return result("MANUAL_REVIEW", f"仅退款金额超过本店演示规则的小额自动处理上限 {_fmt(small_limit)} 元。",
                          "暂停自动打款，由店长核验证据与退货可行性。", "R05")
        return result("APPROVED", "质量/缺件凭证已提供，符合小额仅退款自动处理条件。",
                      f"在模拟订单系统执行商品退款 {_fmt(refund)} 元并记录依据。", "R03", "R05")
    eligibility_rule = "R01" if request["reason"] == "no_reason" else "R03"
    if not request["return_received"]:
        return result("WAITING_RETURN", "退货条件已通过，尚未确认退件验收；当前金额仅为预览。",
                      "通知买家退回商品，待客服确认退件验收后再次提交；当前不打款。", eligibility_rule, "R05")
    return result("APPROVED", "售后条件与退件验收已核验，退款金额计算完成。",
                  f"在模拟订单系统执行商品退款 {_fmt(refund)} 元并记录依据。", eligibility_rule, "R05")
