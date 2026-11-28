from .registry import Tool
from ..validators.image_assessment import DAMAGE, SYNTHETIC, LIST_FIELDS

def _assess(args, ctx):
    assessment = args["assessment"]
    flags = []
    if assessment["damage_assessment"] == "abnormal_damage_possible":
        flags.append("possible_abnormal_damage")
    if assessment["synthetic_assessment"] == "possible_synthetic_or_edited":
        flags.append("possible_synthetic_or_edited")
    data = {"order_id": ctx.validated["order"]["order_id"],
            "evidence_ids": args["evidence_ids"], "assessment": assessment,
            "image_hashes": ctx.validated["image_hashes"],
            "risk_flags": flags, "requires_human": True, "model_evaluated": True,
            "notice": "图片判断只提供疑点和依据，不能单独证明人为破坏或 AI 生成，不自动拒绝退款。"}
    ctx.validated["order"]["image_assessment"] = data
    return {"ok": True, "data": data, "policy_ids": []}

ASSESS_IMAGES = Tool(
    name="assess_damage_images",
    description="记录本次售后上下文中已看到的订单原图判断，不另调模型。必须先 query_order 并收到原图附件，结合订单和诉求提交可见事实、损伤/合成迹象、依据、局限及补证建议；之后继续资格核验。",
    parameters={"type": "object", "properties": {
        "order_id": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
        "assessment": {"type": "object", "additionalProperties": False, "properties": {
            "damage_assessment": {"type": "string", "enum": sorted(DAMAGE)},
            "synthetic_assessment": {"type": "string", "enum": sorted(SYNTHETIC)},
            **{key: {"type": "array", "items": {"type": "string"}, "maxItems": 10} for key in sorted(LIST_FIELDS)},
        }, "required": sorted(LIST_FIELDS | {"damage_assessment", "synthetic_assessment"})},
    }, "required": ["order_id", "evidence_ids", "assessment"]},
    handler=_assess,
)
