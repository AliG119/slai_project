"""题目场景：从买家问题到工单写入与轨迹的离线回归。"""
import pytest
from app.llm.workflow import CareAgent
from app.llm.memory import SessionStore
from app.llm import MockLLM
from app.trace import read_trace


@pytest.mark.parametrize('oid,user,status,amount', [
    ('TB2026102200101','U1001','auto_approved',499),
    ('TB2026102201701','U1001','pending_human',0),
    ('TB2026102201702','U1003','pending_human',0),
    ('TB2026101401703','U1001','pending_human',0),
    ('TB2026102201704','U1001',None,0),
    ('TB2026101401901','U1001',None,0),
])
def test_scenario_state_and_trace(settings,oid,user,status,amount):
    agent=CareAgent(settings,llm=MockLLM(settings),sessions=SessionStore(None))
    order=agent.orders.get(oid)
    assert 'demo_scenario' not in agent.orders.public_order(order)
    session=agent.sessions.get_or_create(None,user)
    result=agent.run(session,'订单 '+oid+'：'+order['demo_scenario']['question'])
    if oid=='TB2026101401703':
        result=agent.run(session,'订单 '+oid+'：确认帮我申请质量问题换货。')
    assert not result.model_error
    assert any(run.name=='check_after_sale_eligibility' for run in result.tool_runs)
    ticket=agent.orders.get(oid).get('after_sale')
    if status is None:
        assert ticket is None
        assert any(run.name=='create_after_sale_ticket' and not run.ok for run in result.tool_runs)
    else:
        assert ticket['status']==status
        assert ticket['approved_amount']==amount
        assert ticket['policy_ids']
        again=agent.run(session,'订单 '+oid+'：'+('确认帮我申请质量问题换货。' if oid=='TB2026101401703' else order['demo_scenario']['question']))
        assert agent.orders.get(oid)['after_sale']['ticket_id']==ticket['ticket_id']
    calls=[e for e in read_trace(settings.trace_dir,result.trace_id) if e['event']=='tool_call']
    assert any(e['name']=='create_after_sale_ticket' for e in calls)


def test_scenario_catalog_access_and_pending_coupon():
    from fastapi.testclient import TestClient
    from app.ui.api import app
    client=TestClient(app)
    data=client.get('/api/demo/orders?user_id=U1001').json()
    assert data['demo_now'].startswith('2026-10-24')
    cases={o['order_id']:o['scenario'] for o in data['orders'] if o['scenario']}
    assert 'TB2026102201702' not in cases
    assert cases['TB2026102201705']['pending'] is True
    risk=client.get('/api/demo/orders?user_id=U1003').json()
    assert any(o['order_id']=='TB2026102201702' and o['scenario'] for o in risk['orders'])


def test_visual_fixtures_are_evidence_not_expected_answers(settings):
    from app.evidence import EvidenceStore
    from app.store import OrderStore
    store=OrderStore.from_data_dir(settings.data_dir)
    evidence=EvidenceStore(settings.data_dir/'orders')
    hashes=[]
    for oid in ['TB2026102201801','TB2026102201802','TB2026102201803']:
        order=store.get(oid)
        assert store.user(order['user_id'])['risk_level']=='normal'
        records=evidence.for_order('U1001',oid)
        assert len(records)==1 and records[0]['evidence_id']=='evidence-01.png'
        hashes.append(records[0]['sha256'])
        public=store.public_order(order)
        assert 'demo_scenario' not in public
        assert public['items'][0]['title']=='云朵有线耳机'
    assert len(set(hashes))==3
