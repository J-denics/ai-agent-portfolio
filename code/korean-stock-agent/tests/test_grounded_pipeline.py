"""Stage 2/3/4: faults, scope integrity, semantic false positives, coverage."""
from copy import deepcopy
from datetime import datetime
import json
import math
import unittest
from unittest.mock import Mock, patch
from agent_tools import ToolService
from dialogue import ConversationStore, ResearchAgent, validate_sections
from evidence_contract import audit_result, cards_for
from recovery import Recovery
from answer_contract import validate, coverage, prepare, missing_financial_fields, section
from network_budget import budget, timeout
from tests.test_agent_tools import price, company

def ctx():
    c=ConversationStore().get()['context']
    c.update(symbols=['KOSPI'],analysis_horizon='2027년 1분기',requested_fields=[],
             intent={'goal':'outlook','domain':'market','needs':['prices'],'data_requirements':[]})
    return c

def error(code): return {'name':'company_financials','facts':{},'sources':[], 'errors':[{'code':code,'message':'자료 조회 오류'}]}

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.call={'name':'company_financials','arguments':{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'}}

    def test_transient_error_retries_same_scope_once(self):
        service=Mock(); service.run.side_effect=[error('network'),{'facts':{},'sources':[],'errors':[]}]
        recovery=Recovery(service)
        request,result=recovery.run(self.call,{},lambda *a,**k:None)
        self.assertFalse(result['errors'])
        self.assertEqual(service.run.call_count,2)
        self.assertEqual(service.run.call_args_list[0],service.run.call_args_list[1])

    def test_auth_integrity_target_and_rate_limit_never_retry(self):
        for code in ('010','not_configured','020','company_not_found','evidence_mismatch','superseded_filing'):
            service=Mock(); service.run.return_value=error(code)
            Recovery(service).run(self.call,{},lambda *a,**k:None)
            self.assertEqual(service.run.call_count,1,code)

    def test_explicit_year_never_falls_back(self):
        service=Mock();service.run.return_value=error('no_data')
        call,result=Recovery(service).run(self.call,{'fiscal_period_source':{'kind':'user'}},lambda *a,**k:None)
        self.assertEqual(call['arguments']['year'],2025)
        self.assertEqual(service.run.call_count,1)

    def test_default_year_fallback_is_bounded_and_audited(self):
        service=Mock();service.run.side_effect=[error('no_data'),error('no_data')]
        r=Recovery(service)
        call,result=r.run(self.call,{'fiscal_period_source':{'kind':'default'}},lambda *a,**k:None)
        self.assertEqual(call['arguments']['year'],2024)
        self.assertEqual(service.run.call_count,2)
        self.assertEqual(r.audit[-1]['action'],'previous_available_year')

    def test_budget_stops_new_calls(self):
        service=Mock();service.run.return_value=error('network')
        r=Recovery(service,max_calls=1)
        _,result=r.run(self.call,{},lambda *a,**k:None)
        self.assertEqual(service.run.call_count,1)
        self.assertIn('budget_exceeded',[e['code'] for e in result['errors']])

    def test_partial_evidence_survives_failed_retry_and_budget_exhaustion(self):
        partial=error('network'); partial['facts']={'005930:revenue':'확보한 값'}
        for maximum in (1,2):
            service=Mock(); service.run.side_effect=[partial,error('network')]
            _,result=Recovery(service,max_calls=maximum).run(self.call,{},lambda *a,**k:None)
            self.assertEqual(result['facts'],partial['facts'])

    def test_partial_company_data_does_not_move_every_company_to_another_year(self):
        partial=error('no_data'); partial['facts']={'005930:revenue':'확보한 값'}
        service=Mock(); service.run.return_value=partial
        call,_=Recovery(service).run(self.call,{'fiscal_period_source':{'kind':'default'}},lambda *a,**k:None)
        self.assertEqual(call,self.call); self.assertEqual(service.run.call_count,1)

    def test_report_without_passages_gets_one_broader_search_same_period(self):
        result=error('no_data'); result['documents']=[{'receipt_no':'20260101000001','passages':[]}]
        service=Mock(); service.run.side_effect=[result,{'facts':{'doc:1':'본문'},'errors':[]}]
        call={'name':'filing_search','arguments':{'symbols':['005930'],'year':2025,'report_code':'11011','question':'위험'}}
        actual,_=Recovery(service).run(call,{},lambda *a,**k:None)
        self.assertEqual(actual['arguments']['year'],2025)
        self.assertEqual(actual['arguments']['question'],'사업의 내용 주요 위험 요인')

    def test_elapsed_budget_and_context_timeout(self):
        clock=Mock(side_effect=[0,76])
        service=Mock()
        _,r=Recovery(service,clock=clock).run(self.call,{},lambda *a,**k:None)
        service.run.assert_not_called()
        with budget(-1):
            with self.assertRaises(TimeoutError): timeout(15)
        self.assertEqual(timeout(15),15)

class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.call={'name':'market_prices','arguments':{'symbols':['KOSPI']}}
        with patch('agent_tools.market.get_market',return_value=price('KOSPI')):
            self.data=ToolService().run(**{'name':self.call['name'],'arguments':self.call['arguments']})

    def test_valid_price_has_explicit_time_unit_and_revision_contract(self):
        result=audit_result(self.data,self.call)
        self.assertFalse(result['errors'])
        self.assertEqual(result['evidence_records'][0]['unit'],'포인트')
        self.assertEqual(result['evidence_records'][0]['observed_at'],'2026-10-27')
        self.assertEqual(result['evidence_records'][0]['revision'],'provider_daily_snapshot')

    def test_wrong_issuer_future_bar_nan_and_unit_are_quarantined(self):
        for key,value in [('symbol','005930'),('as_of','2099-01-01'),('unit','USD')]:
            d=deepcopy(self.data);d['items'][0][key]=value
            result=audit_result(d,self.call)
            self.assertFalse(result['facts'])
            self.assertEqual(result['errors'][0]['code'],'evidence_mismatch')
        d=deepcopy(self.data); d['items'][0]['metrics']['rsi14']=math.nan
        self.assertFalse(audit_result(d,self.call)['facts'])

    def test_wrong_financial_basis_period_currency_and_precision_are_quarantined(self):
        call={'name':'company_financials','arguments':{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'}}
        with patch('agent_tools.dart.get_company_data',return_value=company()):
            original=ToolService().run(call['name'],call['arguments'])
        self.assertFalse(audit_result(original,call)['errors'])
        for key,value in [('basis','OFS'),('year',2024),('report_code','11012')]:
            d=deepcopy(original);d['company_items'][0]['financials'][key]=value
            self.assertFalse(audit_result(d,call)['facts'])
        for key,value in [('currency',''),('current',float(9007199254740993)),('period_label','2024사업연도 연간')]:
            d=deepcopy(original);d['company_items'][0]['financials']['metrics']['revenue'][key]=value
            self.assertFalse(audit_result(d,call)['facts'])

class ClaimTests(unittest.TestCase):
    def check_text(self,text,ids,facts,kind='interpretation'):
        return validate_sections({'sections':[{'kind':kind,'text':text,'evidence_ids':ids}]},facts,ctx())

    def test_horizon_is_context_not_a_numeric_forecast(self):
        facts={'context:horizon':'사용자가 정한 전망 범위는 2027년 1분기입니다.'}
        good,issues=self.check_text('2027년 1분기는 사용자가 정한 전망 범위이며 실제 관측값이 아닙니다.',['context:horizon'],facts,'limitation')
        self.assertTrue(good,issues)
        good,issues=validate({'sections':[{'role':'explanation','text':'2027년 1분기 매출은 증가했습니다.','evidence_ids':['context:horizon']}]},facts,ctx(),['explanation'])
        self.assertFalse(good)

    def test_volume_negation_is_allowed_and_long_trend_is_rejected(self):
        facts={'concept:volume':'거래량은 매수세·매도세의 우위를 뜻하지 않습니다.','KOSPI:trend':'코스피는 20일 이동평균 아래입니다. [1]'}
        good,issues=self.check_text('거래량만으로 매수세·매도세의 우위를 판단하기는 어렵습니다.',['concept:volume'],facts,'general')
        self.assertTrue(good,issues)
        good,issues=self.check_text('코스피는 장기 하락 추세입니다.',['KOSPI:trend'],facts)
        self.assertFalse(good)
        for text in ('장기 추세는 여전히 하락 중입니다.','장기적인 회복을 보여주는 신호입니다.'):
            good,issues=self.check_text(text,['KOSPI:trend'],facts)
            self.assertFalse(good,issues)

    def test_below_average_magnitude_is_valid_but_reversed_sign_is_not(self):
        facts={'KOSPI:trend':'코스피 종가는 20일 이동평균 대비 -2.21%(아래)입니다. [1]'}
        good,issues=self.check_text('코스피 종가는 20일 이동평균보다 2.21% 낮습니다.',['KOSPI:trend'],facts)
        self.assertTrue(good,issues)
        good,issues=self.check_text('코스피 종가는 20일 이동평균보다 +2.21% 높습니다.',['KOSPI:trend'],facts)
        self.assertFalse(good)

    def test_role_label_alone_does_not_satisfy_a_scenario(self):
        good,issues=validate({'sections':[{'role':'upside','text':'경제 상황이 중요합니다.','evidence_ids':['concept:capabilities']}]},
                             {'concept:capabilities':'일반 개념입니다.'},ctx(),['upside'])
        self.assertFalse(good)
        self.assertEqual(coverage(good,['upside']),['upside'])

class PipelineTests(unittest.TestCase):
    def run_agent(self, *, good_price=True, goal='outlook'):
        store=ConversationStore(); session=store.get(); context=ctx()
        context['intent']['goal']=goal
        plan={'action':'lookup','query':'코스피 전망','reason':'전망','tools':[{'name':'market_prices','arguments':{'symbols':['KOSPI']}}]}
        planner=Mock(); planner.resolve.return_value=(plan,context)
        model=Mock(side_effect=[{'done':True,'message':{'content':json.dumps({'goal':goal,'domain':'market','needs':['prices']})}},
                               {'done':True,'message':{'content':'{"sections":[]}'}},
                               {'done':True,'message':{'content':'{"sections":[]}'}}])
        service=ToolService()
        events=[]
        with patch('agent_tools.market.get_market',return_value=price('KOSPI') if good_price else price('005930')):
            ResearchAgent(model,store,tool_service=service,intent_planner=planner).run('코스피 전망','local',session,lambda t,**d:events.append({'type':t,**d}))
        return events,model

    def test_missing_scenarios_are_repaired_then_filled_with_disclosed_computed_conditions(self):
        events,model=self.run_agent()
        done=events[-1]; answer=next(e['text'] for e in events if e['type']=='token')
        self.assertEqual(model.call_count,3)
        self.assertTrue(done['validation']['coverage']['complete'])
        self.assertEqual(done['validation']['fallback_roles'],['upside','downside'])
        self.assertIn('상승 조건:',answer); self.assertIn('하락 조건:',answer)
        self.assertIn('2027년 1분기',answer)
        self.assertNotIn('일부 설명은 제외',answer)

    def test_no_data_cannot_be_reported_as_complete(self):
        events,model=self.run_agent(good_price=False)
        self.assertFalse(events[-1]['validation']['coverage']['complete'])
        self.assertEqual(events[-1]['mode'],'partial')
        answer=next(e['text'] for e in events if e['type']=='token')
        self.assertIn('판단',answer)

    def test_omitted_causal_need_does_not_leave_price_only_followup_empty(self):
        events,_=self.run_agent(goal='explain')
        done=events[-1]; answer=next(e['text'] for e in events if e['type']=='token')
        self.assertEqual(done['mode'],'partial')
        self.assertFalse(done['validation']['data_complete'])
        self.assertIn('누가 순매수했는지',answer)
        self.assertIn('같은 기간',answer)
        self.assertNotIn('설명을 충분히 설명하지 못',answer)

class FulfillmentTests(unittest.TestCase):
    def test_semantic_definition_can_select_accounting_reference_without_question_template(self):
        from dialogue import accounting_reference_keys
        plan={'action':'answer','tools':[],'use_evidence':False}
        self.assertIn('concept:financial_period',accounting_reference_keys('분기 실적을 보려면 별도 재무제표로 바꿔야 해?',plan,True))
        self.assertFalse(accounting_reference_keys('RSI가 뭔지 알려 줘',plan,True))

    def test_financial_based_outlook_still_requires_current_prices(self):
        from tests.test_intent import raw
        from intent import build_plan
        p,c=build_plan(raw(domain='financial',targets=['005930'],needs=['financials']),
                       '삼성전자 실적으로 보는 주가 전망',ConversationStore().get()['context'])
        self.assertEqual(c['intent']['domain'],'market')
        self.assertEqual([x['name'] for x in p['tools']],['market_prices','company_financials'])

    def test_document_cannot_attach_uncited_business_unit_names(self):
        facts={'doc:1':'환율 위험에 대해 통화선도 상품으로 헷지합니다. [1]'}
        good,issues=validate({'sections':[{'role':'explanation','text':'Alpha 사업부는 통화선도 상품으로 헷지합니다.','evidence_ids':['doc:1']}]},facts,ctx(),['explanation'])
        self.assertFalse(good); self.assertIn('명칭',issues[0])
        good,issues=validate({'sections':[{'role':'explanation','text':'유럽 법인은 통화선도 상품으로 헷지합니다.','evidence_ids':['doc:1']}]},facts,ctx(),['explanation'])
        self.assertFalse(good); self.assertIn('대상 범위',issues[0])

    def test_one_company_scenario_does_not_complete_two_company_question(self):
        context=ctx();context['symbols']=['005930','000660']
        sections=[section('upside','조건',['005930:scenario_upside'])]
        self.assertEqual(coverage(sections,['upside'],context),['upside'])

    def test_missing_requested_account_is_not_hidden_by_available_revenue(self):
        c=ctx();c.update(symbols=['005930'],start_year=2025,end_year=2025,requested_fields=['revenue','operating_profit'])
        c['intent'].update(goal='values',domain='financial',needs=['financials'])
        data=company(); del data['financials']['metrics']['operating_profit']
        bundle={'company_items':[data],'comparison_data':None}
        missing=missing_financial_fields(c,bundle)
        self.assertEqual([m['field'] for m in missing],['operating_profit'])

    def test_question_fit_changes_purpose_without_losing_company_or_fiscal_period(self):
        from tests.test_intent import raw
        from intent import build_plan
        from request_contract import align
        session=ConversationStore().get()
        _,prior=build_plan(raw(targets=['005930'],fiscal_period='2025년',horizon='2027년',needs=['prices','financials']),
                           '삼성전자 2025년 실적으로 2027년 전망',session['context'])
        session['context']=prior
        question='그 판단에 뭘 더 확인해야 하지?'
        p,c=build_plan(raw(target_mode='keep',targets=[],followup=True,needs=['prices','financials']),question,prior)
        agent=Mock();agent.model_call.return_value={'done':True,'message':{'content':json.dumps({'goal':'method','domain':'general','needs':[]})}}
        p,c,report=align(agent,question,'local',session,p,c,None)
        self.assertEqual((c['symbols'],c['year']),(['005930'],2025))
        self.assertEqual(c['intent']['goal'],'method');self.assertEqual(p['tools'],[])
        self.assertTrue(report['changed'])

class RevisionAndDeadlineTests(unittest.TestCase):
    def revision_result(self, latest_url):
        from filing_revision import VerifiedTools
        import dart
        source='https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310000001'
        data=company(); data['corp_code']='00126380'
        for m in data['financials']['metrics'].values(): m['source_url']=source
        with patch('agent_tools.dart.get_company_data',return_value=data):
            result=ToolService().run('company_financials',{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'})
        service=Mock(); service.run.return_value=result
        latest={'receipt_no':'20260310000001','source_url':latest_url,'filing_date':'2026-03-10','title':'사업보고서 (2025.12)'}
        with patch('dart._credentials',return_value=('synthetic',0)),patch('filing_documents._lookup_filing',return_value=latest):
            return VerifiedTools(service).run('company_financials',{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'})

    def test_latest_receipt_matches_all_account_sources(self):
        r=self.revision_result('https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310000001')
        self.assertEqual(r['company_items'][0]['financials']['revision_check']['status'],'matches_latest_filing')
        self.assertFalse(r['errors'])

    def test_newer_receipt_is_flagged_without_relabelling_old_amounts(self):
        r=self.revision_result('https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260401000001')
        self.assertEqual(r['company_items'][0]['financials']['revision_check']['status'],'different_latest_filing')
        self.assertEqual(r['errors'][-1]['code'],'revision_unverified')
        self.assertTrue(r['facts'])

    def test_parallel_dart_workers_inherit_network_deadline(self):
        import dart
        observed=[]
        def result(*args):
            observed.append(timeout(15))
            return {'status':'empty','metrics':{},'items':[]}
        with patch('dart._credentials',return_value=('synthetic',0)),patch('dart._generation',0),patch('dart._company_cache',{}),\
             patch('dart._corporations',return_value={'005930':{'corp_code':'00126380','company_name':'삼성전자'}}),\
             patch('dart._get_disclosures',side_effect=result),patch('dart._get_financials',side_effect=result):
            with budget(1): dart.get_company_data('005930',2025,'11011')
        self.assertEqual(len(observed),2)
        self.assertTrue(all(0<n<=1 for n in observed))

if __name__=='__main__': unittest.main()
