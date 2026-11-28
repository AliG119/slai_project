from .common import owned_order, valid_order_data, require_fields, fail
from .image_assessment import validate_assessment

def before(args, ctx):
    order = owned_order(args, ctx)
    valid_order_data(order)
    ids = args["evidence_ids"]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 4 or not all(isinstance(i,str) for i in ids) or len(set(ids)) != len(ids):
        fail("INVALID_EVIDENCE_IDS", "每次需要 1 至 4 张不重复的凭证图片")
    if ctx.evidence_store is None:
        fail("IMAGE_REVIEW_UNAVAILABLE", "图片分析未配置")
    records = ctx.evidence_store.for_order(ctx.user_id, order["order_id"])
    current = [r["evidence_id"] for r in records]
    if set(ids) != set(current):
        fail("EVIDENCE_MISMATCH", "必须评估该订单当前全部关联图片")
    if not ctx.visual_model_evaluated or set(ctx.presented_evidence.get(order["order_id"], [])) != set(ids):
        fail("IMAGES_NOT_PRESENTED", "本次模型调用未收到这些原图，不能提交图片判断")
    hashes = {r["evidence_id"]: r["sha256"] for r in records}
    if ctx.presented_image_hashes.get(order["order_id"]) != hashes:
        fail("IMAGE_CHANGED", "图片在模型查看后发生变化，请重新读取并判断")
    ctx.validated["image_hashes"] = hashes
    validate_assessment(args["assessment"])

def after(result, args, ctx):
    require_fields(result, ("order_id", "assessment", "requires_human", "model_evaluated", "evidence_ids"))
    if not result["ok"]:
        return
    data = result["data"]
    validate_assessment(data["assessment"])
    if (data["requires_human"] is not True or data["model_evaluated"] is not True
            or data["assessment"] != args["assessment"]
            or data.get("image_hashes") != ctx.validated["image_hashes"]
            or data["order_id"] != ctx.validated["order"]["order_id"] or data["evidence_ids"] != args["evidence_ids"]):
        fail("INVALID_IMAGE_ANALYSIS", "图片结果不符合审核边界")
