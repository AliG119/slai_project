import base64
import copy
import io
import json
from PIL import Image
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.evidence import EvidenceStore
from app.llm.workflow import CareAgent
from app.ui.evidence_api import build_evidence_router
from app.validators.common import ValidationFailure
from app.tools.registry import ToolContext

def png():
    output=io.BytesIO()
    Image.new("RGB",(20,20),"white").save(output,format="PNG")
    return base64.b64encode(output.getvalue()).decode()

def test_upload_and_access_control(tmp_path):
    directory=tmp_path/"orders"
    (directory/"O1").mkdir(parents=True)
    (directory/"O1"/"order.json").write_text(json.dumps({"order_id":"O1","user_id":"U1001"}))
    store=EvidenceStore(directory)
    record=store.add(png(),"U1001","O1")
    assert store.get(record['evidence_id'],"U1001","O1")[1].exists()
    for eid,user,order in [(record['evidence_id'],"U1002","O1"),(record['evidence_id'],"U1001","O2"),("../secret","U1001","O1")]:
        with pytest.raises(ValidationFailure): store.get(eid,user,order)

@pytest.mark.parametrize("payload", ["%%%",base64.b64encode(b'not an image').decode(),
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRHsAAAAASUVORK5CYII="])
def test_fake_image_rejected(tmp_path,payload):
    (tmp_path/"O1").mkdir()
    (tmp_path/"O1"/"order.json").write_text(json.dumps({"order_id":"O1","user_id":"U1001"}))
    with pytest.raises(ValidationFailure): EvidenceStore(tmp_path).add(payload,"U1001","O1")

OID = "TB2026102200101"

def assessment():
    return {"observations":["测试可见划痕"], "damage_assessment":"abnormal_damage_possible",
            "damage_reasons":["划痕形态有疑点"], "synthetic_assessment":"possible_synthetic_or_edited",
            "synthetic_reasons":["边缘不连续"], "limitations":["不能据此确定原因或真实性"],
            "recommended_evidence":["原始照片及多角度视频"]}

def image_context(agent, eid, presented=True):
    from app.config import business_now
    return ToolContext(now=business_now(),orders=agent.orders,policies=agent.policies,
                       user_id="U1001",write_authorized=True,evidence_store=agent.evidence,
                       presented_evidence={OID:[eid]} if presented else {},
                       presented_image_hashes={OID:{eid:agent.evidence.get(eid,"U1001",OID)[0]["sha256"]}} if presented else {},
                       visual_model_evaluated=presented)

def test_order_query_returns_its_images_and_api_has_no_separate_analysis(settings):
    agent=CareAgent(settings)
    app=FastAPI();app.include_router(build_evidence_router(agent));client=TestClient(app)
    body={"user_id":"U1001","order_id":OID,"image_base64":png()}
    upload=client.post("/api/evidence/upload",json=body)
    assert upload.status_code==200
    eid=upload.json()["data"]["evidence_id"]
    query=agent.registry.execute("query_order",{"order_id":OID},image_context(agent,eid))
    assert query["ok"] and query["data"]["images"][0]["evidence_id"]==eid
    assert "filename" not in query["data"]["images"][0]
    assert client.get(f"/api/evidence/order/{OID}",params={"user_id":"U1001"}).json()["data"]["images"]==query["data"]["images"]
    assert client.get(f"/api/evidence/order/{OID}/{eid}",params={"user_id":"U1001"}).status_code==200
    assert client.get(f"/api/evidence/order/{OID}/{eid}",params={"user_id":"U1002"}).status_code==422
    assert client.post("/api/evidence/analyze",json=body).status_code==404

def test_suspected_damage_is_review_not_rejection(settings):
    agent=CareAgent(settings)
    eid=agent.evidence.add(png(),"U1001",OID)["evidence_id"]
    ctx=image_context(agent,eid)
    result=agent.registry.execute("assess_damage_images",{"order_id":OID,"evidence_ids":[eid],"assessment":assessment()},ctx)
    assert result["ok"] and len(result["data"]["risk_flags"])==2
    decision=agent.registry.execute("check_after_sale_eligibility",{"order_id":OID,"request_type":"退货退款","reason":"七天无理由"},ctx)
    assert decision["data"]["eligible"] is True and decision["data"]["requires_human"] is True
    ticket=agent.registry.execute("create_after_sale_ticket",{"order_id":OID,"request_type":"退货退款","reason":"七天无理由"},ctx)
    assert ticket["data"]["status"]=="pending_human"

@pytest.mark.parametrize("presented,bad,error",[(False,False,"IMAGES_NOT_PRESENTED"),(True,True,"INVALID_IMAGE_ANALYSIS")])
def test_no_unseen_or_invalid_image_assessment(settings,presented,bad,error):
    agent=CareAgent(settings)
    eid=agent.evidence.add(png(),"U1001",OID)["evidence_id"]
    before=copy.deepcopy(agent.orders.get(OID))
    value=assessment()
    if bad: value["damage_assessment"]=["not-a-classification"]
    result=agent.registry.execute("assess_damage_images",{"order_id":OID,"evidence_ids":[eid],"assessment":value},image_context(agent,eid,presented))
    assert result["error"]==error
    assert agent.orders.get(OID)==before

def test_new_images_invalidate_old_assessment_and_block_writes(settings):
    agent=CareAgent(settings)
    eid=agent.evidence.add(png(),"U1001",OID)["evidence_id"]
    ctx=image_context(agent,eid)
    args={"order_id":OID,"request_type":"退货退款","reason":"七天无理由"}
    assert agent.registry.execute("create_after_sale_ticket",args,ctx)["error"]=="IMAGE_REVIEW_REQUIRED"
    agent.registry.execute("assess_damage_images",{"order_id":OID,"evidence_ids":[eid],"assessment":assessment()},ctx)
    agent.evidence.add(png(),"U1001",OID)
    assert agent.registry.execute("create_after_sale_ticket",args,ctx)["error"]=="IMAGE_REVIEW_REQUIRED"
    assert not agent.orders.get(OID).get("after_sale")

def test_order_images_reach_same_llm_with_order_and_user_request(settings):
    import json
    from dataclasses import replace
    from app.llm.types import ChatResult, Usage
    class ScriptedLLM:
        name="codex-exec"
        def __init__(self): self.calls=[]
        def chat(self,messages,tools=None,on_token=None,images=None,**kwargs):
            self.calls.append((copy.deepcopy(messages),images))
            step=len(self.calls)
            if step==1:
                name,args="query_order",{"order_id":OID}
                assert not images
            elif step==2:
                assert images and len(images)==1 and images[0].is_file()
                serialized=json.dumps(messages,ensure_ascii=False)
                assert "收到时有划痕" in serialized and "paid_amount" in serialized and "本次订单原图附件清单" in serialized
                name,args="assess_damage_images",{"order_id":OID,"evidence_ids":[eid],"assessment":assessment()}
            elif step==3:
                name,args="check_after_sale_eligibility",{"order_id":OID,"request_type":"退货退款","reason":"质量问题"}
            else:
                msg={"role":"assistant","content":"图片存在损伤及编辑疑点，不能确定原因和真实性，需要人工核实。"}
                return ChatResult(message=msg,usage=Usage(),model=self.name,latency_ms=0)
            msg={"role":"assistant","content":"","tool_calls":[{"id":f"call{step}","type":"function","function":{"name":name,"arguments":json.dumps(args,ensure_ascii=False)}}]}
            return ChatResult(message=msg,usage=Usage(),model=self.name,latency_ms=0)
    llm=ScriptedLLM();agent=CareAgent(replace(settings,offline=False),llm=llm)
    eid=agent.evidence.add(png(),"U1001",OID)["evidence_id"]
    # Another customer's photo must never enter this user's model context.
    agent.evidence.add(png(),"U1002","PDD2026102200404")
    result=agent.run(agent.sessions.get_or_create(None,"U1001"),f"订单 {OID} 收到时有划痕，如何处理？")
    assert result.model_error is None
    assert [r.name for r in result.tool_runs][:3]==["query_order","assess_damage_images","check_after_sale_eligibility"]
    assert all(r.ok for r in result.tool_runs)
    assert len(llm.calls)==4
    assert agent.orders.get(OID)["image_assessment"]["model_evaluated"] is True

def test_offline_with_order_images_does_not_claim_visual_assessment(settings):
    agent=CareAgent(settings);agent.evidence.add(png(),"U1001",OID)
    result=agent.run(agent.sessions.get_or_create(None,"U1001"),f"订单 {OID} 能退吗？")
    assert result.handoff and "未调用视觉模型" in result.answer
    assert not agent.orders.get(OID).get("image_assessment")
    assert all(r.name!="create_after_sale_ticket" for r in result.tool_runs)


def test_plain_image_file_next_to_order_is_discovered_and_replacement_invalidates(settings):
    agent=CareAgent(settings)
    directory=settings.data_dir/"orders"/OID/"images"
    directory.mkdir(exist_ok=True)
    path=directory/"damage.png"
    path.write_bytes(base64.b64decode(png()))
    ctx=image_context(agent,"damage.png")
    query=agent.registry.execute("query_order",{"order_id":OID},ctx)
    assert query["data"]["images"][0]["evidence_id"]=="damage.png"
    result=agent.registry.execute("assess_damage_images",{"order_id":OID,"evidence_ids":["damage.png"],"assessment":assessment()},ctx)
    assert result["ok"]
    Image.new("RGB",(20,20),"red").save(path)
    args={"order_id":OID,"request_type":"退货退款","reason":"七天无理由"}
    assert agent.registry.execute("create_after_sale_ticket",args,ctx)["error"]=="IMAGE_REVIEW_REQUIRED"
    assert agent.registry.execute("assess_damage_images",{"order_id":OID,"evidence_ids":["damage.png"],"assessment":assessment()},ctx)["error"]=="IMAGE_CHANGED"
