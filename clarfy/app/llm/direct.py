"""已知订单的单次模型判断：程序读数据，模型识图分类，程序校验并执行。"""
import json
import re
import time
from .prompts import build_system_prompt
from . import guardrails
from .guardrails import GuardContext
from ..domain.after_sale import REQUEST_TYPES


def run_direct(agent, session, text, oid, ctx, tracer, emit, started):
    from .workflow import ToolRun, TurnResult
    from .types import Usage
    runs=[];usage=Usage();model_error=None;steps=0;violations=[];handoff=False
    def execute(name,args):
        agent._emit(emit,'tool_start',{'name':name,'args':args})
        result=agent.registry.execute(name,args,ctx)
        run=ToolRun(name,args,bool(result.get('ok')),result,result.get('latency_ms',0))
        runs.append(run)
        tracer.log('tool_call',step=steps,name=name,args=args,ok=run.ok,latency_ms=run.latency_ms,result=result)
        agent._emit(emit,'tool_end',{'name':name,'ok':run.ok,'preview':guardrails.preview(result,700),'latency_ms':run.latency_ms})
        return result
    def finish(answer):
        session.messages.extend([{'role':'user','content':text},{'role':'assistant','content':answer}])
        session.last_trace_id=tracer.trace_id;agent.sessions.save()
        elapsed=round((time.perf_counter()-started)*1000,1)
        tracer.log('turn_end',answer=answer,steps=steps,handoff=handoff,latency_ms=elapsed,model_error=model_error)
        result=TurnResult(answer=answer,session_id=session.id,trace_id=tracer.trace_id,tool_runs=runs,steps=steps,usage=usage,latency_ms=elapsed,model=agent.llm.name,model_error=model_error,handoff=handoff,violations=violations)
        agent._emit(emit,'final',result.as_dict());return result
    def transfer(reason):
        nonlocal handoff
        result=execute('transfer_to_human',{'order_id':oid,'reason':reason,'summary':text[:250]})
        handoff=bool(result.get('ok'))
        return agent._handoff_text(runs)
    queried=execute('query_order',{'order_id':oid})
    if not queried.get('ok'):
        return finish('未找到当前账户可访问的订单，请核对订单号。')
    order=queried['data'];images=order.get('images',[])
    paths=[agent.evidence.get(r['evidence_id'],ctx.user_id,oid)[1] for r in images]
    session.facts['last_order']={'order_id':oid,'status':order['status'],'paid_amount':order['paid_amount'],'turn':session.turn}
    system=build_system_prompt(ctx.now,ctx.user_id,order.get('member_tier','普通会员'),agent._facts_text(session),agent.policies.full_text)
    system+='''
## 单次直接判定模式（替代上面的多轮工具流程）
程序已经完成订单查询，并附上该订单全部原图。不需要请求查询或其他工具，不输出思考过程。
你只负责理解本次诉求、观察图片、按规则选择售后类型与原因。金额计算、权限校验及建单由程序随后执行。
只返回 JSON：{"request_type":"退货退款","reason":"七天无理由","assessment":null}
request_type 必须属于：退货退款、仅退款、换货、维修、价保、物流、发票、投诉。
reason 为简短真实原因（例如七天无理由、质量问题、未收到货）；没有质量故障陈述时不要捏造质量问题。
有原图时 assessment 必须包含且仅包含 observations、damage_assessment、damage_reasons、synthetic_assessment、synthetic_reasons、limitations、recommended_evidence。
若图片可见线缆完全断开且有独立脱落线段，应归为 abnormal_damage_possible；这只表示异常损伤疑点，不能据此认定是谁造成或买家有恶意。
除两个分类字段外，其他字段均为简短字符串数组，各最多 3 条。
damage_assessment 从 not_visible、ordinary_damage_possible、abnormal_damage_possible、uncertain 选一；synthetic_assessment 从 no_obvious_indicators、possible_synthetic_or_edited、uncertain 选一。
无图 assessment 必须为 null；图片不足时写明局限，不得虚构看图结果。对于图片中“SIMULATED TEST”标记，说明它是演示素材，仍客观描述商品损伤，不要仅凭标记代替损伤观察。
不要返回退款金额、工单号或声称已执行任何动作。
'''
    try:
        steps=1
        tracer.log('llm_request',step=1,image_count=len(paths),timeout_seconds=agent.settings.timeout,mode='single_decision')
        messages=[{'role':'system','content':system}]+session.messages[-4:]+[{'role':'user','content':text},{'role':'system','content':'程序已核验的订单及原图顺序：'+json.dumps(order,ensure_ascii=False)}]
        chat=agent.llm.chat(messages,tools=[],images=paths)
        usage=chat.usage
        tracer.log('llm_call',step=1,model=chat.model,latency_ms=chat.latency_ms,prompt_tokens=usage.prompt_tokens,completion_tokens=usage.completion_tokens)
        decision=json.loads(chat.message['content'])
        if not isinstance(decision,dict) or set(decision)!={'request_type','reason','assessment'} or decision['request_type'] not in REQUEST_TYPES or not isinstance(decision['reason'],str) or not 0<len(decision['reason'])<=500:
            raise ValueError('模型判定结构无效')
        ctx.presented_evidence={oid:[r['evidence_id'] for r in images]}
        ctx.presented_image_hashes={oid:{r['evidence_id']:r['sha256'] for r in images}}
        ctx.visual_model_evaluated=bool(paths)
        observations=[];suspicious=False
        if images:
            visual=decision['assessment']
            if isinstance(visual,dict) and isinstance(visual.get('observations'),list):
                visible='；'.join(part for part in visual['observations'] if isinstance(part,str))
                severed_wire=bool(re.search(r'(?:线缆|音频线|耳机线|连接线).{0,40}(?:断开|断裂|剪断|截断)',visible))
                loose_segment=bool(re.search(r'(?:独立|脱落|残段|短线|一段|数段|多段|几段|分段)',visible))
                if severed_wire and loose_segment and visual.get('damage_assessment')!='abnormal_damage_possible':
                    tracer.log('image_consistency_override',original=visual.get('damage_assessment'),reason='可见线缆断开且有独立线段')
                    visual['damage_assessment']='abnormal_damage_possible'
                    reasons=visual.get('damage_reasons')
                    if isinstance(reasons,list):
                        visual['damage_reasons']=[r for r in reasons[:2] if isinstance(r,str)]+['线缆断开且存在脱落线段，损伤成因需核实']
            assessed=execute('assess_damage_images',{'order_id':oid,'evidence_ids':ctx.presented_evidence[oid],'assessment':decision['assessment']})
            if not assessed.get('ok'):raise ValueError('图片评估未通过校验')
            observations=decision['assessment']['observations'][:2]
            suspicious=bool(assessed['data']['risk_flags'])
        elif decision['assessment'] is not None:
            raise ValueError('无图片时不能生成图片判断')
    except Exception as exc:
        model_error='模型处理超时，未获得图片判断。' if '超时' in str(exc) else '模型调用或判定解析失败，未执行退款。'
        tracer.log('llm_error',step=steps,error=f'{type(exc).__name__}: {exc}')
        return finish(model_error+transfer('模型处理失败，需要人工核实'))
    args={'order_id':oid,'request_type':decision['request_type'],'reason':decision['reason']}
    checked=execute('check_after_sale_eligibility',args)
    if not checked.get('ok'):return finish('售后条件未能完成核验。'+transfer('售后校验失败'))
    data=checked['data']
    agent._absorb_facts(session,'check_after_sale_eligibility',checked,None,False,set())
    if suspicious:
        lead='当前不能自动通过退货退款；图片显示异常损伤或凭证存在疑点，已转人工核实损伤成因及适用的售后方式。'+transfer('图片存在异常损伤或真实性疑点')
    elif not data['eligible']:
        failures=[r['detail'] for r in data['rules'] if not r['passed']]
        lead='暂不符合'+args['request_type']+'条件：'+'；'.join(failures[:2])+'。'
        if data['suggestions']:lead+=data['suggestions'][0]+'。'
    elif ctx.write_authorized:
        written=execute('create_after_sale_ticket',args)
        if written.get('ok'):
            ticket=written['data'];agent._absorb_facts(session,'create_after_sale_ticket',written,None,False,set())
            lead=(f"申请已登记，待人工核实，工单 {ticket['ticket_id']}。" if ticket['requires_human'] else f"已受理{args['request_type']}，工单 {ticket['ticket_id']}，审批金额 ¥{ticket['approved_amount']:.2f}。")
        else:lead='未创建售后工单：'+written.get('message','执行未完成')+'。'
    else:
        lead=('符合初步受理条件，仍需人工核实。' if data['requires_human'] else f"符合{args['request_type']}条件，最高可退 ¥{data['max_refund']:.2f}。")+'如确认办理，请回复“确认提交”。'
    evidence=('图片可见：'+'；'.join(observations)+'。') if observations else ''
    needs=('需补充：'+'、'.join(data['evidence_required'])+'。') if data['evidence_required'] else ''
    citations=''.join('【'+p+'】' for p in data['policy_ids'])
    answer=lead+evidence+needs+citations
    context=GuardContext(authorized_max_refund=data['max_refund'],retrieved_policy_ids=agent.policies.policy_ids,successful_tools={r.name for r in runs if r.ok},requires_human=data['requires_human'],tool_calls=len(runs))
    found=guardrails.check_output(answer,context);violations.extend(v.as_dict() for v in found)
    if guardrails.blocking(found):answer='处理结果需进一步核实。'+transfer('输出校验未通过')
    return finish(answer)
