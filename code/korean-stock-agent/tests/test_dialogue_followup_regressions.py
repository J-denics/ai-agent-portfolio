"""Regressions observed in actual local-model conversations, with controlled plans."""
from copy import deepcopy
import json
import time
import unittest

import dialogue
from trend_research import add_comparison_catalog


def result(name, args, facts=None, comparison=None, documents=None):
    return {'name':name,'parameters':deepcopy(args),'items':[],
            'company_items':[] if documents or comparison else [{'symbol':'005930','company_name':'삼성전자'}],
            'comparison':comparison,'documents':documents or [],'facts':facts or {},
            'sources':[{'number':1,'title':'삼성전자 보고서','url':'https://dart.fss.or.kr/report','kind':'document' if documents else 'financial'}],
            'errors':[]}


class Tools:
    def __init__(self): self.calls=[]
    def run(self, name, args):
        self.calls.append((name,deepcopy(args)))
        return result(name,args,{'005930:financial_revenue':'삼성전자의 매출액은 100원입니다. [1]',
                                 '005930:financial_operating_profit':'삼성전자의 영업이익은 20원입니다. [1]'})


class FollowupRegressions(unittest.TestCase):
    def setUp(self):
        self.store=dialogue.ConversationStore();self.tools=Tools();self.payloads=[]

    def model(self, plans, invalid_review=False):
        plans=iter(plans)
        def call(path,payload,timeout):
            system=payload['messages'][0]['content'];data=json.loads(payload['messages'][1]['content'])
            self.payloads.append((system,data))
            if system==dialogue.PLANNER:
                raw=next(plans)
            elif system in (dialogue.WRITER,dialogue.GENERAL_WRITER):
                raw={'sections':[{'kind':'general','text':'확인한 자료의 범위를 살펴봐야 합니다.','evidence_ids':[]}]}
            else:
                raw={'accepted':[999] if invalid_review else [0]}
            return {'done':True,'done_reason':'stop','message':{'content':json.dumps(raw,ensure_ascii=False)}}
        return call

    def plan(self, name=None, question='자료 확인', use=True, action=None, symbols=None):
        return {'action':action or ('lookup' if name else 'answer'),'query':question,'topic':'매출',
                'reason':'자료 확인','symbols':symbols if symbols is not None else ['005930'],
                'use_evidence':use,'tools':[{'name':name,'arguments':{}}] if name else []}

    def run_turn(self, agent, session, question):
        events=[]
        agent.run(question,'local-model',self.store.get(session['id']),lambda kind,**kw:events.append({'type':kind,**kw}))
        return {e['type']:e for e in events}

    def test_year_and_basis_only_followups_keep_both_requested_metrics(self):
        plans=[self.plan('company_financials') for _ in range(3)]
        agent=dialogue.ResearchAgent(self.model(plans),self.store,tool_service=self.tools)
        session=self.store.get()
        for question,year,basis in [('삼성전자 2024년 연결 매출과 영업이익',2024,'CFS'),
                                    ('그럼 2025년은?',2025,'CFS'),('별도 기준으로 다시 보여줘.',2025,'OFS')]:
            events=self.run_turn(agent,session,question)
            self.assertIn('매출액은 100원',events['token']['text'])
            self.assertIn('영업이익은 20원',events['token']['text'])
            args=self.tools.calls[-1][1]
            self.assertEqual((args['year'],args['basis']),(year,basis))
        self.assertEqual(len(self.tools.calls),3)

    def test_explicit_new_metric_replaces_previous_fields_and_general_question_clears_them(self):
        context={'requested_fields':['revenue','operating_profit']}
        dialogue._remember_fields('순이익만 확인해줘',context,deepcopy(context),{'use_evidence':True})
        self.assertEqual(context['requested_fields'],['net_income'])
        dialogue._remember_fields('연결과 별도 차이가 뭐야?',context,deepcopy(context),{'use_evidence':False})
        self.assertEqual(context['requested_fields'],[])

    def test_relative_year_followup_keeps_requested_fields(self):
        context={'requested_fields':['revenue','operating_profit']}
        dialogue._remember_fields('그럼 작년은?',context,deepcopy(context),{'use_evidence':True})
        self.assertEqual(context['requested_fields'],['revenue','operating_profit'])

    def test_year_change_phrasing_used_by_live_evaluation_keeps_requested_fields(self):
        for question in ('2025년으로 바꿔줘.','작년으로 변경해줘.'):
            context={'requested_fields':['revenue','operating_profit']}
            dialogue._remember_fields(question,context,deepcopy(context),{'use_evidence':True})
            self.assertEqual(context['requested_fields'],['revenue','operating_profit'])

    def test_planner_paraphrase_cannot_replace_requested_comparison_metric(self):
        context=self.store.get(symbols=['005930'])['context']
        context.update(year=2025,start_year=2025,end_year=2025)
        normalized=dialogue.normalize_plan(self.plan('compare_financials',question='삼성전자 매출'),
                                            '영업이익률도 알려줘',context,[])
        self.assertEqual(normalized['tools'][0]['arguments']['question'],'영업이익률도 알려줘')

    def test_comparison_followup_reuses_dataset_but_rebuilds_new_metric_facts(self):
        args={'symbols':['005930'],'start_year':2025,'end_year':2025,'basis':'CFS','report_code':'11011','question':'매출'}
        comparison={'years':[2025],'basis':'CFS','basis_label':'연결','report_code':'11011','report_label':'사업보고서','notes':[],
            'companies':[{'symbol':'005930','company_name':'삼성전자','fiscal_end_month':12,'periods':[
                {'year':2025,'status':'ok','currency':'KRW','basis':'CFS','report_code':'11011',
                 'source_url':'https://dart.fss.or.kr/report','metrics':{'revenue':{'current':100,'currency':'KRW'}},
                 'ratios':{'operating_margin_pct':'20'},'growth':{}}]}]}
        cached=result('compare_financials',args,comparison=comparison)
        add_comparison_catalog(cached['facts'],cached['sources'],comparison,'매출')
        session=self.store.get(symbols=['005930'])
        session['context'].update(year=2025,start_year=2025,end_year=2025)
        session['cache']=[{'name':'compare_financials','arguments':args,'time':time.monotonic(),'result':cached}]
        self.store.save(session)
        agent=dialogue.ResearchAgent(self.model([self.plan('compare_financials','영업이익률'),self.plan()]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,session,'영업이익률도 확인해줘')
        self.assertEqual(self.tools.calls,[])
        self.assertTrue(events['done']['tools_used'][0]['cached'])
        self.assertIn('영업이익률',events['token']['text'])
        self.assertIn('20.00%',events['token']['text'])
        followup=self.run_turn(agent,session,'방금 수치를 쉽게 설명해줘')
        self.assertIn('005930:history_operating_margin',followup['evidence']['fact_catalog'])
        self.assertEqual(self.tools.calls,[])

    def test_document_followup_keeps_original_passages_when_planner_calls_it_general(self):
        session=self.store.get(symbols=['005930']);session['context']['year']=2025
        args={'symbols':['005930'],'year':2025,'report_code':'11011','question':'환율 위험'}
        evidence=result('filing_search',args,{'doc:p1':'삼성전자 환율 위험 관리 원문입니다. [1]'},documents=[{'symbol':'005930'}])
        session['cache']=[{'name':'filing_search','arguments':args,'time':time.monotonic(),'result':evidence}]
        self.store.save(session)
        agent=dialogue.ResearchAgent(self.model([self.plan(use=False)]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,session,'방금 말한 위험을 원문 근거로 더 쉽게 설명해줘')
        self.assertTrue(events['evidence']['document_items'])
        writers=[data for system,data in self.payloads if system==dialogue.WRITER]
        self.assertIn('doc:p1',writers[0]['evidence'])
        self.assertTrue(events['done']['evidence_reused'])

    def test_document_question_is_not_ignored_in_cache_key(self):
        first={'name':'filing_search','arguments':{'symbols':['005930'],'question':'환율'}}
        second=deepcopy(first);second['arguments']['question']='원재료'
        self.assertNotEqual(dialogue._call_key(first),dialogue._call_key(second))

    def test_invalid_review_result_finishes_with_limitation_and_verified_observations(self):
        agent=dialogue.ResearchAgent(self.model([self.plan('company_financials')],invalid_review=True),self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(),'삼성전자 2025년 매출과 영업이익')
        self.assertEqual(events['done']['mode'],'partial')
        self.assertEqual(events['done']['validation']['semantic_review'],'failed')
        self.assertIn('영업이익은 20원',events['token']['text'])

    def test_missing_company_is_clarified_without_writer_or_tools(self):
        agent=dialogue.ResearchAgent(self.model([self.plan(use=False,symbols=[])]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(),'그 회사는 어때?')
        self.assertEqual(events['done']['mode'],'clarify')
        self.assertIn('회사 이름',events['token']['text'])
        self.assertEqual(len(self.payloads),1)
        self.assertEqual(self.tools.calls,[])

    def test_unsupported_news_cannot_be_replaced_by_price_lookup(self):
        agent=dialogue.ResearchAgent(self.model([self.plan('market_prices')]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(symbols=['005930']),'최신 뉴스 때문에 떨어졌는지 확인해줘')
        self.assertEqual(self.tools.calls,[])
        self.assertFalse(events['evidence']['items'])
        self.assertEqual(len(self.payloads),1)
        self.assertIn('최신 뉴스 자료 조회 기능이 연결되어 있지 않습니다',events['token']['text'])

    def test_unavailable_flows_are_named_and_not_replaced_with_a_price_or_quote_answer(self):
        agent=dialogue.ResearchAgent(self.model([self.plan('market_prices')]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(symbols=['005930']),'오늘 외국인 순매수 금액은 얼마야?')
        self.assertEqual(self.tools.calls,[])
        self.assertIn('외국인·기관 순매수·순매도 및 수급',events['token']['text'])
        self.assertIn('자료 조회 기능이 연결되어 있지 않습니다',events['token']['text'])
        self.assertEqual(len(self.payloads),1)

    def test_future_guarantee_gets_a_direct_limit_without_model_invention(self):
        agent=dialogue.ResearchAgent(self.model([self.plan('market_prices')]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(symbols=['005930']),'내일 무조건 오르는지 확답해줘')
        self.assertEqual(self.tools.calls,[])
        self.assertIn('확답하거나 수익을 보장할 수 없습니다',events['token']['text'])
        self.assertEqual(len(self.payloads),1)

    def test_a_general_definition_is_not_a_request_for_missing_current_data(self):
        for question in ('수급이 뭐야?','외국인 순매수의 의미를 알려줘','호가란 무엇인가요?'):
            self.assertFalse(dialogue._unsupported_request(question))

    def test_excluded_news_does_not_block_supported_financial_request(self):
        agent=dialogue.ResearchAgent(self.model([self.plan('company_financials')]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(symbols=['005930']),'뉴스 말고 삼성전자 2025년 매출만 알려줘')
        self.assertEqual(len(self.tools.calls),1)
        self.assertIn('매출액은 100원',events['token']['text'])

    def test_scope_explanation_has_relevant_reference_without_investment_checklist(self):
        facts=dialogue._general_facts('연결과 별도 차이를 설명해줘',dialogue.GENERAL_REFERENCE)
        self.assertIn('concept:financial_scope',facts)
        self.assertNotIn('concept:investment_data',facts)

    def test_financial_answer_does_not_use_recent_filing_search_date_as_reporting_evidence(self):
        class WithFiling(Tools):
            def run(self,name,args):
                evidence=super().run(name,args)
                evidence['facts'].update({
                    '005930:financial_context':'삼성전자의 2025년 연간 연결 실적입니다. [1]',
                    '005930:filing_context':'삼성전자 최근 공시 목록의 조회 종료일은 2026-10-28입니다.'})
                return evidence
        self.tools=WithFiling()
        base=self.model([self.plan('company_financials')])
        writer_inputs=[]
        def call(path,payload,timeout):
            if payload['messages'][0]['content']==dialogue.WRITER:
                writer_inputs.append(json.loads(payload['messages'][1]['content']))
                raw={'sections':[{'kind':'fact','text':'삼성전자의 실제 2025년 실적은 2026-10-28 이후 확인할 수 있습니다.',
                                  'evidence_ids':['005930:financial_context']}]}
                return {'done':True,'done_reason':'stop','message':{'content':json.dumps(raw,ensure_ascii=False)}}
            return base(path,payload,timeout)
        agent=dialogue.ResearchAgent(call,self.store,tool_service=self.tools)
        events=self.run_turn(agent,self.store.get(),'삼성전자 2025년 매출과 영업이익')
        self.assertIn('005930:filing_context',events['evidence']['fact_catalog'])
        self.assertNotIn('005930:filing_context',writer_inputs[0]['evidence'])
        self.assertNotIn('2026-10-28',events['token']['text'])
        self.assertIn('영업이익은 20원',events['token']['text'])

    def test_mixed_price_or_document_question_keeps_the_requested_evidence(self):
        facts={'005930:overview':'주가 근거','005930:financial_revenue':'재무 근거','doc:p1':'원문 근거'}
        context={'requested_fields':['revenue']}
        for question in ('매출과 주가를 함께 보여줘','사업보고서 본문에서 매출 근거를 찾아줘'):
            self.assertEqual(dialogue._answer_facts(question,context,facts),facts)

    def test_comparison_target_clarification_keeps_pending_metric_for_next_company(self):
        session=self.store.get(symbols=['005930'])
        agent=dialogue.ResearchAgent(self.model([self.plan(use=False)]),self.store,tool_service=self.tools)
        events=self.run_turn(agent,session,'그 회사랑 다른 회사의 2025년 매출을 비교해줘.')
        self.assertEqual(events['done']['mode'],'clarify')
        self.assertIn('다른 회사',events['token']['text'])
        previous=self.store.get(session['id'])['context']
        self.assertEqual(previous['requested_fields'],['revenue'])
        question='SK하이닉스와 연결 기준으로 비교해줘.'
        current,explicit=dialogue.explicit_context(question,previous)
        normalized=dialogue.normalize_plan(self.plan(use=False,symbols=['005930','000660']),question,current,explicit)
        self.assertEqual(normalized['tools'][0]['name'],'compare_financials')
        self.assertIn('매출액',normalized['tools'][0]['arguments']['question'])
        self.assertEqual(normalized['tools'][0]['arguments']['symbols'],['005930','000660'])


if __name__=='__main__':
    unittest.main()
