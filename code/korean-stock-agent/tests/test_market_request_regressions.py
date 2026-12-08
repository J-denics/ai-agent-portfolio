"""Regressions found by real model calls: indicator omission and scope drift."""
import json
import unittest
from unittest.mock import Mock, patch

from analyst import build_catalog
from answer_contract import prepare, render, validate
from dialogue import ConversationStore, ResearchAgent
from grounded_pipeline import scoped_facts
from intent import build_plan
from request_contract import align
from tests.test_agent_tools import price
from tests.test_intent import raw


class MarketRequestRegressions(unittest.TestCase):
    def setUp(self):
        self.previous = ConversationStore().get()['context']

    def plan(self, question, previous=None, **updates):
        fields = dict(goal='values', domain='market', targets=['005930'], needs=['prices'])
        fields.update(updates)
        return build_plan(raw(**fields), question, previous or self.previous)

    def test_price_question_does_not_trigger_unrequested_financial_tools(self):
        p, c = self.plan('삼성전자 현재 RSI 값과 기준일만 알려줘.',
                         needs=['prices','financials','macro','valuation','live_quotes'])
        self.assertEqual([t['name'] for t in p['tools']], ['market_prices'])
        self.assertEqual(c['intent']['needs'], ['prices'])
        self.assertEqual(c.get('requested_market_fields'), ['rsi'])

    def test_second_model_fit_cannot_reexpand_price_only_scope(self):
        question = '삼성전자 최근 주가 흐름과 RSI를 알려줘.'
        p, c = self.plan(question)
        agent = Mock()
        agent.model_call.return_value = {'done':True,'message':{'content':json.dumps(
            {'goal':'observe','domain':'market','needs':['prices','financials','macro']})}}
        p, c, _ = align(agent,question,'local',{'context':self.previous,'history':[]},p,c,None)
        self.assertEqual(c['intent']['needs'], ['prices'])
        self.assertEqual([t['name'] for t in p['tools']], ['market_prices'])

    def test_company_followup_keeps_requested_indicators_without_extra_tools(self):
        _, c = self.plan('삼성전자 5거래일 수익률과 RSI를 알려줘.')
        p, d = self.plan('그럼 SK하이닉스는?', c, targets=['000660'], followup=True,
                         needs=['prices','financials','filing_text'])
        self.assertEqual(d['symbols'], ['000660'])
        self.assertEqual(set(d.get('requested_market_fields',[])), {'returns','rsi'})
        self.assertEqual([t['name'] for t in p['tools']], ['market_prices'])

    def test_explicit_new_indicator_replaces_old_ones(self):
        _, c = self.plan('삼성전자 RSI 값 알려줘.')
        _, d = self.plan('그 거래량은 평균과 비교하면 어떤 의미야?', c,
                         target_mode='keep', targets=[], followup=True, goal='explain')
        self.assertEqual(d.get('requested_market_fields'), ['volume'])

    def test_financial_request_clears_market_indicator_state(self):
        _, c = self.plan('삼성전자 RSI 값 알려줘.')
        p, d = self.plan('삼성전자 매출액도 알려줘.', c, domain='financial',
                         followup=True, metrics=['revenue'], needs=['financials'])
        self.assertEqual(d.get('requested_market_fields'), [])
        self.assertEqual(p['tools'][0]['name'], 'company_financials')

    def test_explicit_broader_evidence_is_preserved(self):
        cases = [
            ('삼성전자 실적을 근거로 주가 전망을 알려줘.', 'outlook', ['prices','financials']),
            ('삼성전자 주가가 오른 이유를 뉴스로 설명해줘.', 'explain', ['prices','news']),
            ('삼성전자 RSI와 금리를 함께 비교해줘.', 'compare', ['prices','macro']),
        ]
        for question, goal, needs in cases:
            with self.subTest(question=question):
                _, c = self.plan(question, goal=goal, needs=needs)
                self.assertEqual(c['intent']['needs'], needs)

    def bundle(self):
        data = price('005930')
        data['metrics'].update(rsi14=46.0195, volume_ratio20=1.3999)
        return {'items':[data], 'company_items':[], 'comparison_data':None}, build_catalog([data])

    def test_rsi_only_answer_contains_rsi_and_date_without_generic_trend(self):
        question = '삼성전자 현재 RSI 값과 기준일만 알려줘.'
        _, c = self.plan(question)
        bundle, facts = self.bundle()
        fixed, _, _ = prepare(question,c,bundle,facts)
        answer = render(fixed,facts,c)
        self.assertIn('RSI(14)', answer)
        self.assertIn('46.02', answer)
        self.assertIn(bundle['items'][0]['as_of'], answer)
        self.assertNotIn('기간별 수익률', answer)

    def test_scoped_evidence_keeps_both_volume_ratio_and_excess(self):
        _, c = self.plan('삼성전자 거래량은 평균 대비 얼마나 많아?', goal='explain')
        _, facts = self.bundle()
        selected = scoped_facts(facts,c)
        self.assertIn('005930:volume', selected)
        good, issues = validate({'sections':[{'role':'explanation',
            'text':'삼성전자 거래량은 이전 평균보다 39.99% 많았습니다.',
            'evidence_ids':['005930:volume']}]},selected,c,['explanation'])
        self.assertTrue(good, issues)
        rejected, _ = validate({'sections':[{'role':'explanation',
            'text':'삼성전자 거래량은 이전 평균보다 87.65% 많았습니다.',
            'evidence_ids':['005930:volume']}]},selected,c,['explanation'])
        self.assertFalse(rejected)

    def test_missing_rsi_is_reported_without_inventing_a_value(self):
        question = '삼성전자 RSI만 알려줘.'
        p,c = self.plan(question)
        store = ConversationStore(); session = store.get()
        planner = Mock(); planner.resolve.return_value = p,c
        model = Mock(return_value={'done':True,'message':{'content':json.dumps(
            {'goal':'values','domain':'market','needs':['prices']})}})
        data = price('005930'); data['metrics']['rsi14'] = None
        events=[]
        with patch('agent_tools.market.get_market',return_value=data):
            ResearchAgent(model,store,intent_planner=planner).run(question,'local',session,
                lambda kind,**values:events.append({'type':kind,**values}))
        done=events[-1]
        self.assertEqual(done['mode'],'partial')
        self.assertFalse(done['validation']['data_complete'])
        self.assertTrue(any(x.get('field')=='rsi' for x in done['validation']['data_limits']))


if __name__ == '__main__':
    unittest.main()
