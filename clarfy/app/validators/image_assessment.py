"""图片判断结果协议校验；不执行模型调用或订单写入。"""
from .common import fail

DAMAGE = {"not_visible", "ordinary_damage_possible", "abnormal_damage_possible", "uncertain"}
SYNTHETIC = {"no_obvious_indicators", "possible_synthetic_or_edited", "uncertain"}
LIST_FIELDS = {"observations", "damage_reasons", "synthetic_reasons", "limitations", "recommended_evidence"}


def validate_assessment(value):
    if not isinstance(value, dict) or set(value) != LIST_FIELDS | {"damage_assessment", "synthetic_assessment"}:
        fail("INVALID_IMAGE_ANALYSIS", "模型图片评估字段不完整")
    if (not isinstance(value["damage_assessment"], str) or not isinstance(value["synthetic_assessment"], str)
            or value["damage_assessment"] not in DAMAGE or value["synthetic_assessment"] not in SYNTHETIC):
        fail("INVALID_IMAGE_ANALYSIS", "模型图片评估分类无效")
    for key in LIST_FIELDS:
        items = value[key]
        if not isinstance(items, list) or len(items) > 10 or not all(isinstance(i, str) and 0 < len(i) <= 800 for i in items):
            fail("INVALID_IMAGE_ANALYSIS", f"图片评估 {key} 格式无效")
    if not value["limitations"]:
        fail("INVALID_IMAGE_ANALYSIS", "图片评估必须说明不确定性")
    if value["damage_assessment"] == "abnormal_damage_possible" and not value["damage_reasons"]:
        fail("INVALID_IMAGE_ANALYSIS", "异常损伤判断缺少可见依据")
    if value["synthetic_assessment"] == "possible_synthetic_or_edited" and not value["synthetic_reasons"]:
        fail("INVALID_IMAGE_ANALYSIS", "合成迹象判断缺少可见依据")

