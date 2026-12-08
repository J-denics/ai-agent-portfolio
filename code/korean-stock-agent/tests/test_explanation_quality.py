"""Regressions for user-visible market synthesis and accounting confusions."""
import unittest
from copy import deepcopy

from analyst import build_catalog
from dialogue import (GENERAL_REFERENCE, complete_observations, render_sections,
                      validate_sections, _market_overview, accounting_reference_keys,
                      ResearchAgent, ConversationStore, normalize_plan, explicit_context)
from market import compute_metrics


class ExplanationQualityTests(unittest.TestCase):
    def setUp(self):
        self.data = {'symbol':'KOSPI','name':'코스피','as_of':'2026-10-27','unit':'pt',
                     'metrics':compute_metrics([{'close':120,'volume':100} for _ in range(70)])}
        self.data['metrics'].update(close=100,return_5d_pct=1.54,return_20d_pct=-20.37,
                                    return_60d_pct=-6.40,sma20=110,sma60=115,volume_ratio20=.6966)

    def check_text(self, text, ids, facts=None):
        return validate_sections({'sections':[{'kind':'general','text':text,'evidence_ids':ids}]},
                                 facts or GENERAL_REFERENCE)

    def test_market_lead_is_plain_language_before_percentages(self):
        facts=build_catalog([self.data])
        sections,ids=complete_observations([],facts,{'items':[self.data],'company_items':[],
            'comparison_data':None},'코스피 시장의 흐름이 어때?',{'use_evidence':True,'tools':[]})
        answer=render_sections(sections,facts)
        lead=answer.split('\n\n')[0]
        self.assertIn('단기 반등',lead)
        self.assertIn('2026-10-27',lead)
        self.assertNotIn('%',lead)
        self.assertLess(answer.index('단기 반등'),answer.index('+1.54%'))
        self.assertIn('20거래일 -20.37%',answer)
        self.assertIn('60일 이동평균 아래',answer)
        self.assertIn('평균의 69.66%',answer)
        self.assertNotIn('연환산 변동성',answer)  # detail is available if asked

    def test_market_summary_changes_with_observed_direction_not_a_fixed_rebound(self):
        for short,medium,expected in [(1,2,'모두 오른'),(-1,-2,'모두 내린'),
                                      (-1,2,'방향이 다릅니다'),(0,2,'0인 구간')]:
            with self.subTest(short=short,medium=medium):
                data=deepcopy(self.data)
                data['metrics'].update(return_5d_pct=short,return_20d_pct=medium)
                self.assertIn(expected,build_catalog([data])['KOSPI:trend_summary'])

    def test_follow_up_is_not_treated_as_another_market_overview(self):
        for question in ('그럼 상승 추세로 전환했다고 봐도 돼?',
                         '단기 반등과 추세 전환의 차이가 뭐야?',
                         '매수 매도 판단에 어떤 데이터가 더 필요해?'):
            self.assertFalse(_market_overview(question))

    def test_known_accounting_errors_are_rejected_before_same_model_review(self):
        for text in ('분기별 실적을 확인하려면 별도 재무제표를 봐야 합니다.',
                     '연간 실적을 분기 실적 합으로 해석할 수 없습니다.',
                     '연간 실적은 분기 실적의 합을 의미하지 않습니다.',
                     '별도에서는 각 계열사의 실적을 별도로 보고합니다.',
                     '연결 재무제표와 별도 재무제표는 보고 기업의 범위와 보고 기간에 따라 다르게 처리됩니다.'):
            with self.subTest(text=text):
                accepted,issues=self.check_text(text,['concept:financial_scope','concept:financial_period'])
                self.assertFalse(accepted)
                self.assertTrue(any('회계 범위' in issue for issue in issues),issues)

    def test_valid_accounting_paraphrases_and_corrections_survive(self):
        for text in ('별도 재무제표는 보고 기업 자체의 재무상태를 보고하며, 종속기업 등에 대한 투자는 원가 또는 지분법 등으로 회계처리합니다.',
                     '연결과 별도 모두 연간 또는 분기 자료가 있을 수 있습니다.',
                     '별도는 계열사별 실적을 각각 보고한다는 뜻은 아닙니다.',
                     '동일 기준의 겹치지 않는 단독 분기 손익은 합산할 수 있지만 누적값을 더하면 중복됩니다.'):
            with self.subTest(text=text):
                accepted,issues=self.check_text(text,['concept:financial_scope','concept:financial_period'])
                self.assertTrue(accepted,issues)

    def test_prediction_limit_is_scoped_not_absolute(self):
        accepted,issues=self.check_text('미래 수익률이나 손실을 예측하는 것은 불가능합니다.',
                                        ['concept:future_uncertainty'])
        self.assertFalse(accepted)
        accepted,issues=self.check_text('이 지표만으로 미래 방향이나 손실을 확정할 수 없습니다.',
                                        ['concept:future_uncertainty'])
        self.assertTrue(accepted,issues)

    def test_volume_does_not_measure_one_side_of_trading(self):
        facts=build_catalog([self.data])
        for text in ('거래량은 매수세와 매도세의 강도를 나타내지만 단독으로는 부족합니다.',
                     '거래량이 증가하면서 가격이 상승하면 매수세가 강한 것으로 해석할 수 있습니다.'):
            accepted,issues=self.check_text(text,['concept:volume'],facts)
            self.assertFalse(accepted)
            self.assertTrue(any('거래량을' in issue for issue in issues))

    def test_stray_concept_ids_are_not_presented_as_answer_text(self):
        accepted,issues=self.check_text('연결·별도는 기업 범위의 구분입니다. (concept:financial_scope, concept:financial_period)',
                                        ['concept:financial_scope'])
        self.assertEqual(len(accepted),1)
        self.assertNotIn('concept:',accepted[0]['text'])

    def test_accounting_definitions_have_real_reference_links_without_a_second_invention(self):
        import json
        calls=[]
        def model(path,payload,timeout):
            calls.append(payload)
            return {'done':True,'message':{'content':json.dumps({'action':'answer','query':'연결과 별도의 개념 차이',
                'topic':'회계 범위','use_evidence':False,'symbols':[],'reason':'개념 설명','tools':[]})}}
        events=[]
        store=ConversationStore()
        ResearchAgent(model,store).run('연결과 별도 차이가 뭐야?','local',store.get(),
                                     lambda kind,**data:events.append({'type':kind,**data}))
        self.assertEqual(len(calls),1)  # planning only; definition is reviewed reference text
        evidence=next(e for e in events if e['type']=='evidence')
        self.assertEqual([s['number'] for s in evidence['sources']],[1,2])
        self.assertTrue(all(s['url'].startswith('https://www.ifrs.org/') for s in evidence['sources']))
        done=next(e for e in events if e['type']=='done')
        self.assertEqual(done['validation']['semantic_review'],'reviewed_concept_reference')
        self.assertFalse(done['validation']['independent_verification'])

    def test_reference_material_does_not_replace_actual_company_value_questions(self):
        self.assertEqual(accounting_reference_keys('삼성전자 연결 별도 금액 차이가 얼마야?',
            {'action':'answer','use_evidence':False,'tools':[]}),[])
        self.assertEqual(accounting_reference_keys('연결과 별도 차이가 뭐야?',
            {'action':'lookup','use_evidence':True,'tools':[{'name':'company_financials'}]}),[])

    def test_concept_question_does_not_need_another_company_clarification(self):
        question='분기 실적을 보려면 별도 재무제표로 바꿔야 하는 거야? 연간 실적과 분기 합은 어떻게 달라?'
        context,explicit=explicit_context(question,{'symbols':['005930'],'year':2025,'basis':'OFS'})
        raw={'action':'clarify','tools':[],'symbols':['삼성전자'],'use_evidence':False}
        plan=normalize_plan(raw,question,context,explicit)
        self.assertEqual(plan['action'],'answer')
        self.assertEqual(context['symbols'],['005930'])
        self.assertEqual(accounting_reference_keys(question,plan),['concept:financial_period','concept:financial_scope'])

    def test_additional_data_method_does_not_query_index_financial_statements(self):
        question='그럼 매수 매도 판단에 어떤 데이터가 추가로 필요해?'
        context,explicit=explicit_context(question,{'symbols':['KOSPI']})
        raw={'action':'lookup','use_evidence':True,'symbols':['KOSPI'],
             'tools':[{'name':'company_financials','arguments':{'year':2026}}]}
        plan=normalize_plan(raw,question,context,explicit)
        self.assertEqual(plan['tools'],[])
        self.assertFalse(plan['use_evidence'])
        self.assertIsNone(context.get('year'))

    def test_transition_follow_up_retains_observed_reasons_and_source(self):
        facts=build_catalog([self.data])
        sections=[{'kind':'limitation','text':'상승 전환을 확정할 수 없습니다.','evidence_ids':['concept:sma']}]
        completed,ids=complete_observations(sections,facts,{'items':[self.data],'company_items':[],
            'comparison_data':None},'그럼 상승 추세로 전환했다고 봐도 돼?',{'use_evidence':True,'tools':[]})
        answer=render_sections(completed,facts)
        self.assertIn('20일 이동평균 아래',answer)
        self.assertIn('[1]',answer)
        self.assertIn('확정할 수 없습니다',answer)

    def test_price_position_and_return_can_be_explained_in_separate_clauses(self):
        facts=build_catalog([self.data])
        good='코스피는 20거래일 수익률이 -20.37%로 하락했고, 종가는 20일 이동평균 아래에 있습니다.'
        accepted,issues=self.check_text(good,['KOSPI:returns','KOSPI:trend'],facts)
        self.assertTrue(accepted,issues)
        bad='코스피는 20일 이동평균 대비 20.37% 하락했습니다.'
        accepted,issues=self.check_text(bad,['KOSPI:returns','KOSPI:trend'],facts)
        self.assertFalse(accepted)
        self.assertTrue(any('가격 위치' in issue for issue in issues))


if __name__=='__main__':
    unittest.main()
