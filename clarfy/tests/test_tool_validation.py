import copy
from dataclasses import replace
import pytest
from app.tools.registry import ToolContext, build_registry
from app.validators.common import explicit_write_request

def context(store, policies, now, user="U1001", confirmed=False):
    return ToolContext(now=now, orders=store, policies=policies,
                       user_id=user, write_authorized=confirmed)

@pytest.mark.parametrize("tool,args,error", [
    ("query_order", {"order_id": 123}, "BAD_ARGS"),
    ("query_order", {"order_id": ""}, "EMPTY_ARGUMENT"),
    ("query_order", {"order_id": "../orders.json"}, "INVALID_ORDER_ID"),
    ("query_logistics", {"order_id": "UNKNOWN"}, "ORDER_NOT_FOUND"),
    ("query_order", {"order_id": "PDD2026102200404"}, "ORDER_NOT_FOUND"),
    ("query_logistics", {"order_id": "PDD2026102200404"}, "ORDER_NOT_FOUND"),
    ("check_after_sale_eligibility", {"order_id": "TB2026102200101", "request_type": "任意退款", "reason":"质量问题"}, "INVALID_ENUM"),
    ("create_after_sale_ticket", {"order_id":"TB2026102200101", "request_type":"退货退款", "reason":"七天无理由"}, "CONFIRMATION_REQUIRED"),
    ("transfer_to_human", {"order_id":"", "reason":"", "summary":"需要人工"}, "EMPTY_ARGUMENT"),
    ("transfer_to_human", {"order_id":"PDD2026102200404", "reason":"投诉", "summary":"需要人工"}, "ORDER_NOT_FOUND"),
    ("assess_damage_images", {"order_id":"TB2026102200101", "evidence_ids":[], "assessment":{}}, "INVALID_EVIDENCE_IDS"),
])
def test_invalid_calls_do_not_execute(store, policies, now, tool, args, error):
    registry=build_registry()
    def forbidden(*a):
        pytest.fail("校验失败后不应进入工具 handler")
    registry._tools[tool] = replace(registry._tools[tool], handler=forbidden)
    before=copy.deepcopy(store.get("TB2026102200101"))
    result=registry.execute(tool,args,context(store,policies,now))
    assert result["ok"] is False and result["error"] == error
    assert store.get("TB2026102200101") == before

def test_missing_user(store,policies,now):
    result=build_registry().execute("query_order",{"order_id":"TB2026102200101"},context(store,policies,now,user=""))
    assert result["error"] == "USER_REQUIRED"

def test_malformed_json_and_shape(store,policies,now):
    for args in ('{"', '[]', 'null', '5'):
        result=build_registry().execute("query_order",args,context(store,policies,now))
        assert result["error"] == "BAD_ARGS"

def test_image_evidence_requires_human_not_automatic_approval(store,policies,now):
    result=build_registry().execute("create_after_sale_ticket", {
        "order_id":"TB2026101900707", "request_type":"仅退款", "reason":"质量问题"},
        context(store,policies,now,user="U1002",confirmed=True))
    assert result["ok"] is True
    assert result["data"]["status"] == "pending_human"
    assert result["data"]["approved_amount"] == 0

def test_invalid_write_result_rolls_back(store,policies,now):
    registry=build_registry()
    original=registry._tools["create_after_sale_ticket"]
    def broken(args,ctx):
        result=original.handler(args,ctx)
        result["data"]["approved_amount"]=99999
        return result
    registry._tools[original.name]=replace(original,handler=broken)
    before=copy.deepcopy(store.get("TB2026102200101"))
    result=registry.execute(original.name,{"order_id":"TB2026102200101", "request_type":"退货退款", "reason":"七天无理由"},context(store,policies,now,confirmed=True))
    assert result["error"] == "INVALID_TOOL_RESULT"
    assert store.get("TB2026102200101") == before

@pytest.mark.parametrize("message,expected", [
    ("帮我提交退货",True),("我要退款",True),("能申请退款吗？",False),
    ("不要帮我提交退货",False),("先别提交",False),
])
def test_explicit_confirmation(message,expected):
    assert explicit_write_request(message) is expected

def test_all_registered_tools_have_validator():
    from app.validators import VALIDATORS
    registry=build_registry()
    assert set(registry._tools)==set(VALIDATORS)
    assert all(callable(v.before) and callable(v.after) for v in VALIDATORS.values())

def test_seeded_legacy_ticket_is_idempotent(store, policies, now):
    result=build_registry().execute("create_after_sale_ticket",{
        "order_id":"TB2026102101515", "request_type":"退货退款", "reason":"质量问题"},
        context(store,policies,now,user="U1003",confirmed=True))
    assert result["ok"] is True
    assert result["data"]["duplicated"] is True
    assert result["data"]["order_id"]=="TB2026102101515"
    assert result["data"]["ticket_id"]=="AS202610230007"
