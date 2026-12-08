"""Production research pipeline: retrieve, audit, explain, check coverage."""
from copy import deepcopy
from datetime import datetime
import re
import time
from market import KST
from recovery import Recovery, category
from evidence_contract import audit_result, cards_for
from filing_revision import VerifiedTools
from market_request import FIELD_FACTS, missing_fields
from answer_contract import prepare, section, coverage, schema, validate, render, missing_financial_fields, WRITER, REVIEWER

NEED_LABELS={'prices':'확정 일봉','financials':'재무 실적','filing_text':'공시 본문','news':'최신 뉴스',
             'flows':'외국인·기관 순매수','macro':'금리·환율','valuation':'PER·PBR 등 가치평가','live_quotes':'실시간 호가','cash_flow':'현금흐름'}
NEED_PURPOSE={'flows':'누가 순매수했는지와 반등 시점의 관계', 'macro':'금리·환율 변화에 따른 시장 여건',
              'news':'특정 사건과 가격 변동 시점의 관계','valuation':'실적 대비 가격 수준',
              'live_quotes':'장중 거래 가격과 주문 상황','cash_flow':'이익의 현금 유입과 자금 부담',
              'financials':'지수 구성기업의 이익 흐름','filing_text':'대상과 관련된 공시 내용'}
ERROR_GUIDANCE={'auth':'DART 연결 설정에서 인증키와 이용 상태를 확인해야 합니다.',
 'transient':'연결이 복구된 뒤 같은 대상·기간으로 다시 확인해야 합니다.',
 'missing':'요청한 기간·항목의 공시 자료가 없어 해당 값과 변화 원인을 판단할 수 없습니다.',
 'target':'종목코드와 해당 회사의 공시 지원 여부를 확인해야 합니다.',
 'integrity':'대상·기간·단위 또는 정정 관계를 확인하지 못해 그 자료는 분석에서 제외했습니다.',
 'limit':'조회 한도에 도달해 추가 자료 확인을 멈췄습니다.',
 'unavailable':'해당 자료를 확보하지 못해 그 부분의 판단은 보류합니다.'}

def scoped_facts(facts, context):
    intent=context['intent']; domain=intent['domain']; goal=intent['goal']
    wanted={}; used=0
    fields=context.get('requested_fields') or ['revenue','operating_profit']
    market_fields=context.get('requested_market_fields',[])
    requested_facts={suffix for field in market_fields for suffix in FIELD_FACTS[field]}
    for key,value in facts.items():
        # Keep the small model focused; do not send every account definition
        # and price indicator to every request.
        if key.startswith('concept:'):
            allow=(domain=='general' or goal in ('definition','method','capability') or
                   domain=='market' and (key in ('concept:sma','concept:return','concept:volume','concept:future_uncertainty') or key.removeprefix('concept:') in market_fields) or
                   domain=='financial' and key in ('concept:financial_scope','concept:financial_period'))
        else:
            financial=(key.endswith((':financial_context',':history_context',':financial_summary')) or key=='comparison:plain_summary' or any(key.endswith('_'+f) or key=='comparison:'+f for f in fields))
            allow=(key.startswith(('scope:','context:')) or domain=='filing' and key.startswith('doc:') or
                   domain in ('market','financial') and not key.startswith('doc:') and (financial or
                   key.rsplit(':',1)[-1] in requested_facts or key.rsplit(':',1)[-1] in ('trend_summary','trend_context','volume_context','scenario_upside','scenario_downside','risk_summary')))
        if allow and used+len(value[:1600])<=15000:
            wanted[key]=value[:1600]; used+=len(value[:1600])
    return wanted

def run(agent, question, model, session, event, options=None):
    from dialogue import (_matches,_call_key,_comparison_view,merge_evidence,_call_json,
                          ACCOUNTING_REFERENCE,ACCOUNTING_SOURCES,accounting_reference_keys)
    event('progress',message='질문의 목적·대상·기간을 확인하고 조사 계획을 세우고 있습니다…')
    plan,context=agent.intent_planner.resolve(question,model,session,options)
    from request_contract import align
    plan,context,fit_check=align(agent,question,model,session,plan,context,options)
    event('meta',conversation_id=session['id'],context=context)
    recovery=Recovery(VerifiedTools(agent.tools))
    entries=[]; trace=[]; integrity=[]; records=[]
    for call in plan['tools']:
        event('progress',message='필요한 자료를 조회하고 대상·기간·단위를 확인하고 있습니다…')
        cached=next((e for e in session['cache'] if _matches(e,context) and _call_key(e)==_call_key(call)),None)
        actual=call
        if cached:
            entry=_comparison_view(cached,call) if call['name']=='compare_financials' else deepcopy(cached)
        else:
            actual,result=recovery.run(call,context,event)
            entry={**actual,'time':time.monotonic(),'result':result}
        entry['result']=audit_result(entry['result'],actual)
        integrity.extend(entry['result'].get('integrity_checks',[]))
        records.extend(entry['result'].get('evidence_records',[]))
        entries.append(entry)
        if not entry['result'].get('errors'):
            session['cache']=[e for e in session['cache'] if _call_key(e)!=_call_key(actual)]+[entry]
        else:
            session['cache']=[e for e in session['cache'] if _call_key(e)!=_call_key(actual)]
        trace.append({**actual,'cached':bool(cached),'status':'partial' if entry['result'].get('errors') else 'ok'})
        if actual['arguments'].get('year')!=call['arguments'].get('year'):
            original=call['arguments']['year']; actual_year=actual['arguments']['year']
            context.update(year=actual_year,start_year=actual_year,end_year=actual_year,
                           fiscal_period_source={'kind':'fallback','requested_year':original,'actual_year':actual_year})
    bundle=merge_evidence(entries); facts=bundle.pop('facts')
    # Definitions retain their official reference links.
    reference_keys=list(dict.fromkeys(fit_check.get('reference_keys',[])+accounting_reference_keys(
        question,plan,definition_intent=context['intent']['goal']=='definition')))
    for key in reference_keys:
        labels=[]
        for title,slug in ACCOUNTING_SOURCES[key]:
            n=len(bundle['sources'])+1
            bundle['sources'].append({'number':n,'title':title,'kind':'reference','as_of':'회계 개념 참고',
                                     'url':'https://www.ifrs.org/issued-standards/list-of-standards/'+slug+'/'})
            labels.append(f'[{n}]')
        facts[key]=ACCOUNTING_REFERENCE[key]+' '+' '.join(labels)
    missing=[{'kind':r['kind'],'reason':'not_connected','message':NEED_LABELS.get(r['kind'],r['kind'])+' 조회 기능이 연결되어 있지 않습니다. '+NEED_PURPOSE.get(r['kind'],'해당 자료에 따른 판단')+'에 대한 확인이 필요합니다.'}
             for r in context['intent'].get('data_requirements',[]) if r['status']=='not_connected']
    for item in missing:
        if item['kind']=='financials':
            item['message']='지수 구성기업의 실적을 합산하는 조회 기능은 아직 없습니다. 지수 전망에 이익 흐름을 반영하려면 주요 구성기업의 실적과 지수 내 비중을 함께 확인해야 합니다.'
    for error in bundle['errors']:
        missing.append({'kind':error.get('section','data'),'reason':category(error.get('code')),
                        'message':error.get('message','자료 조회 실패')+' '+ERROR_GUIDANCE[category(error.get('code'))]})
    missing.extend(missing_financial_fields(context,bundle))
    missing.extend(missing_fields(context,facts))
    limits=[m['message'] for m in missing]
    if context['intent']['domain']=='market' and bundle['items']:
        if not context.get('price_only_scope'):
            limits.append('이 조건은 확인된 가격 자료를 기준으로 한 점검 기준입니다. 투자자별 수급·금리·환율·최신 뉴스는 이번 조회에서 확인하지 않아 변동 원인과 방향의 지속 여부까지 판단한 것은 아닙니다.')
        for item in bundle['items']:
            if item.get('stale_days',0)>7:
                limits.append(item.get('name',item['symbol'])+'의 일봉 기준일은 '+item['as_of']+'로 오래되어 현재 상황 판단에 제한이 있습니다.')
    if context.get('fiscal_period_source',{}).get('kind')=='fallback':
        source=context['fiscal_period_source']
        limits.append(f"기본 {source['requested_year']}년 자료가 없어 {source['actual_year']}년 자료로 범위를 바꿨습니다. 최신 실적을 대신 확인한 것은 아닙니다.")
    if any(d.get('passages') for d in bundle['document_items']):
        limits.append('공시 전체가 아니라 질문에 관련된 문단을 확인했습니다. 본문의 위험 노출, 관리 수단, 실제 발생 결과는 구분해야 합니다.')
    if not limits and (bundle['company_items'] or bundle['comparison_data']):
        limits.append('재무 수치는 조회한 공시의 기간·기준에 해당합니다. 접수번호 대조는 과거 정정 이력 전체의 회계 영향이나 주가 변동 원인까지 검증한 것은 아닙니다.')
    if limits: facts['scope:availability']=' '.join(dict.fromkeys(limits))
    fixed,fallbacks,required=prepare(question,context,bundle,facts)
    if context['intent']['goal']=='explain' and context['intent']['domain']=='market' and bundle['items'] and 'explanation' not in fallbacks:
        facts['scope:price_explanation']=(
            '확인한 일봉은 가격이 움직인 모습을 보여줍니다. 이 자료만으로 누가 순매수했는지나 변동 원인을 특정할 수는 없습니다. '
            '외국인·기관 순매수, 실적·공시와 주요 사건, 금리·환율의 실제 자료를 같은 기간의 가격 움직임과 대조해야 합니다. '
            '이 자료들은 이번 가격 조회만으로 확인한 정보가 아닙니다.')
        fallbacks['explanation']=[section('explanation',facts['scope:price_explanation'],['scope:price_explanation'],'availability')]
    if context['intent']['goal']=='explain' and missing:
        relevant=[m for m in missing if m['kind'] in NEED_PURPOSE]
        if relevant:
            names='·'.join(dict.fromkeys(NEED_LABELS[m['kind']] for m in relevant))
            facts['scope:missing_explanation']=(names+' 자료를 확보하지 못해 질문에서 말한 변동 이유를 현재 근거로 뒷받침할 수 없습니다. '
                '같은 기간의 해당 자료와 가격이 움직인 시점을 대조해야 하며, 함께 움직였다는 사실만으로 원인이 확정되는 것은 아닙니다.')
            # A known missing prerequisite answers the causal question with
            # an explicit limit. Do not let a price summary replace that answer.
            fixed.append(section('explanation',facts['scope:missing_explanation'],['scope:missing_explanation'],'availability'))
    if limits: fixed.append(section('limits',facts['scope:availability'],['scope:availability']))
    if context['intent']['goal']=='outlook':
        required=['current','upside','downside','limits']
        if 'financials' in context['intent']['needs'] and any(p.isdigit() for p in context['symbols']): required.append('financial_basis')
    cards=cards_for(bundle,facts,context)
    request_context={k:str(context.get(v)) for k,v in [('report_year','year'),('start_year','start_year'),
                       ('end_year','end_year'),('report_code','report_code'),('basis','basis')] if context.get(v) is not None}
    applied=agent.feedback.find_approved(question,context['symbols'],facts,limit=1,request_context=request_context) if agent.feedback else []
    preferred=[k for a in applied for k in a['fact_ids'] if k in facts]
    event('evidence',**bundle,fact_catalog=facts,evidence_contracts=cards,evidence_records=records,integrity_checks=integrity,symbols=context['symbols'])
    sections=[]; issues=[]; attempts=[]; fallback_roles=[]
    if plan['action']=='clarify':
        sections=[section('clarification','비교할 다른 회사 이름이나 종목코드를 알려 주세요.' if plan.get('clarification')=='comparison'
                          else '분석할 시장이나 회사 이름·종목코드를 알려 주세요.',[])]
        required=[]; fixed=[]
    elif reference_keys:
        sections=[section('explanation',facts[k],[k],'reviewed_reference') for k in reference_keys]
        required=['explanation']; fixed=[]
    else:
        remaining=coverage(fixed,required,context)
        prompt=scoped_facts(facts,context)
        writer_data={'question':question,'intent':context['intent'],'fixed_observations':[s['text'] for s in fixed if s['role']!='limits'],
                     'evidence':prompt,'missing_data':missing,'preferred_evidence':[k for k in preferred if k in prompt],
                     'history':[m['content'][:350] for m in session['history'][-4:] if m['role']=='user']}
        # One targeted repair, with coverage recomputed after grounding review.
        for attempt in range(2 if remaining else 0):
            writable=[role for role in remaining if role in ('upside','downside','explanation')]
            if not writable: break
            event('progress',message='핵심 설명과 상승·하락 조건을 근거에 대조하고 있습니다…' if attempt==0
                  else '빠진 설명을 근거 범위 안에서 한 번 더 작성하고 있습니다…')
            writer_data['required_roles']=writable
            writer_data['repair']={'issues':issues[-6:],'missing_roles':remaining} if attempt else None
            try:
                raw=_call_json(agent.model_call,model,WRITER,writer_data,schema(prompt,writable),1700)
                candidates,issues=validate(raw,prompt,context,writable)
                if candidates:
                    review={'question':question,'sections':[{'index':i,**s,'evidence':[cards.get(k,{'text':facts[k]}) for k in s['evidence_ids']]}
                            for i,s in enumerate(candidates)]}
                    checked=_call_json(agent.model_call,model,REVIEWER,review,{'type':'object','properties':{
                        'accepted':{'type':'array','items':{'type':'integer'}},'reasons':{'type':'array','items':{'type':'string'}}},
                        'required':['accepted','reasons'],'additionalProperties':False},850)
                    indices=checked.get('accepted',[])
                    if not isinstance(indices,list) or any(type(i) is not int or not 0<=i<len(candidates) for i in indices):
                        raise ValueError('검토 형식 오류')
                    if not isinstance(checked.get('reasons'),list) or any(not isinstance(x,str) for x in checked['reasons']):
                        raise ValueError('검토 이유 형식 오류')
                    sections.extend(s for i,s in enumerate(candidates) if i in indices)
                    issues+=checked.get('reasons',[]) if len(indices)!=len(candidates) else []
            except ValueError:
                issues=['로컬 모델 설명 또는 근거 대조를 완료하지 못했습니다.']
            remaining=coverage(fixed+sections,required,context)
            attempts.append({'attempt':attempt+1,'missing_roles':remaining,'issues':issues[:12]})
            if not remaining: break
        for role in coverage(fixed+sections,required,context):
            if role in fallbacks:
                sections=[s for s in sections if s['role']!=role]
                sections.extend(fallbacks[role]); fallback_roles.append(role)
                if any('scope:price_explanation' in s['evidence_ids'] for s in fallbacks[role]):
                    missing.append({'kind':'causal_evidence','reason':'not_retrieved',
                        'message':'가격 외 변동 원인 근거를 확인하지 못해 자료 범위를 설명하는 답변으로 제한했습니다.'})
        # Observation fallback is explicit and never marked as an explanation.
        if not fixed and not sections:
            docs=[k for k in prompt if k.startswith('doc:')][:2]
            sections.extend(section('excerpt',prompt[k],[k],'source_excerpt') for k in docs)
    missing_roles=coverage(fixed+sections,required,context)
    if missing_roles:
        text=('확보한 자료로 '+', '.join({'current':'현재 상황','upside':'상승 조건','downside':'하락 조건',
              'financial_basis':'요청한 재무 실적','explanation':'질문에 대한 설명','limits':'분석 범위'}.get(r,r) for r in missing_roles)+
              '을 충분히 설명하지 못했습니다. 현재 근거에 맞는 설명을 완성하지 못해 이 부분의 판단은 보류합니다.')
        sections.append(section('limits',text,[],'incomplete_notice'))
    # Put the current situation first, then actual conditional explanations,
    # and only then the relevant data limitations.
    ordered=[s for s in fixed if s['role']!='limits']+sections+[s for s in fixed if s['role']=='limits']
    order={'current':0,'financial_basis':1,'answer':1,'upside':2,'downside':3,'explanation':4,'limits':5}
    if context['intent']['goal'] in ('explain','compare'): order['explanation']=-1
    ordered.sort(key=lambda s:order.get(s['role'],4))
    answer=render(ordered,facts,context)
    selected=list(dict.fromkeys(k for s in ordered for k in s['evidence_ids']))
    applied_meta=[{k:a[k] for k in ('id','question','reviewed_at')} for a in applied]
    verification={'numeric_and_citation_checked':True,'semantic_review':'same_model_checked' if attempts else 'computed_or_reference',
                  'independent_verification':False,'coverage':{'required':required,'missing':missing_roles,'complete':not missing_roles},
                  'data_complete':not missing,
                  'requested_market_fields':context.get('requested_market_fields',[]),
                  'fallback_roles':fallback_roles,'attempts':attempts,'data_limits':missing,'issues':issues,
                  'integrity_checks':integrity,'recovery':recovery.audit,'question_plan_check':fit_check,'origins':[s['origin'] for s in ordered]}
    snapshot={'question':question,'answer':answer,'model':model,'symbols':context['symbols'],
        'selection':{'mode':'analysis','fact_ids':selected},'fact_catalog':facts,'sources':bundle['sources'],
        'price_evidence':bundle['items'],'company_evidence':bundle['company_items'],'comparison_evidence':bundle['comparison_data'],
        'document_evidence':bundle['document_items'],'request_context':request_context,'applied_corrections':applied_meta,
        'response_kind':'conversation','conversation_context':context,'grounded_sections':ordered,
        'validation':verification,'created_at':datetime.now(KST).isoformat(timespec='seconds')}
    if bundle['document_items']:
        snapshot['document_analysis']={'status':'conversation','semantic_verified':False}
    answer_id=agent.feedback.remember_answer(snapshot) if agent.feedback else None
    session['context']=context
    session['history'] += [{'role':'user','content':question},{'role':'assistant','content':answer}]
    agent.store.save(session)
    event('token',text=answer)
    event('done',model=model,answer_id=answer_id,conversation_id=session['id'],context=context,
          response_kind='conversation',mode='clarify' if plan['action']=='clarify' else 'partial' if missing_roles or missing else 'answer',
          tools_used=trace,evidence_reused=bool(trace) and all(t['cached'] for t in trace),selected_fact_ids=selected,
          applied_corrections=applied_meta,correction_mode='reviewed_evidence' if applied else None,validation=verification)
