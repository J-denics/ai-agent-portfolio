"""Semantic boundary tests; mock intents test invariants, not model ability."""
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock
from dialogue import ConversationStore
from intent import build_plan, SemanticPlanner, validate_options


def raw(**updates):
    value = dict(goal='outlook',domain='market',target_mode='replace',targets=['KOSPI'],
                 followup=False,fiscal_period='',horizon='',report_code='',basis='',
                 metrics=[],needs=['prices'],topic='시장 전망')
    value.update(updates)
    return value


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.context = ConversationStore().get()['context']

    def test_outlook_requires_prices_even_if_model_omits_need(self):
        p,c=build_plan(raw(needs=['flows']), '코스피는 앞으로 어때?', self.context)
        self.assertEqual([t['name'] for t in p['tools']],['market_prices'])
        self.assertEqual(c['intent']['data_requirements'][1]['status'],'not_connected')

    def test_future_horizon_never_becomes_fiscal_year(self):
        p,c=build_plan(raw(targets=['005930'],fiscal_period='2025년',horizon='2027년',needs=['prices','financials']),
                       '삼성전자 2025년 실적으로 2027년 주가를 봐 줘',self.context)
        self.assertEqual(c['year'],2025)
        self.assertEqual(c['analysis_horizon'],'2027년')
        self.assertEqual(p['tools'][1]['arguments']['year'],2025)
        _,d=build_plan(raw(target_mode='keep',targets=[],followup=True,horizon='2028년',needs=['prices','financials']),
                       '2028년까지는?',c)
        self.assertEqual(d['year'],2025)
        self.assertEqual(d['analysis_horizon'],'2028년')

    def test_year_and_basis_followup_inherit_metrics(self):
        self.context.update(symbols=['005930'],year=2025,start_year=2025,end_year=2025,
                            requested_fields=['revenue','operating_profit'],intent={'domain':'financial'})
        p,c=build_plan(raw(goal='values',domain='financial',target_mode='keep',targets=[],followup=True,
                           fiscal_period='2024년',basis='OFS',needs=['financials']),
                       '2024년 별도로 바꿔줘',self.context)
        self.assertEqual(c['requested_fields'],['revenue','operating_profit'])
        self.assertEqual((c['year'],c['basis']),(2024,'OFS'))
        self.assertEqual(p['tools'][0]['arguments']['symbols'],['005930'])

    def test_explicit_company_wins_over_model_old_target(self):
        self.context['symbols']=['005930']
        p,c=build_plan(raw(target_mode='keep',targets=['005930'],followup=True),'하이닉스는?',self.context)
        self.assertEqual(c['symbols'],['000660'])

    def test_unknown_new_company_does_not_reuse_old_company(self):
        self.context['symbols']=['005930']
        p,c=build_plan(raw(targets=['가상회사']),'가상회사는?',self.context)
        self.assertEqual(p['action'],'clarify')
        self.assertEqual(p['tools'],[])
        self.assertEqual(c['symbols'],[])

    def test_hallucinated_company_code_is_not_allowed(self):
        p,c=build_plan(raw(targets=['005930']),'전망 알려줘',self.context)
        self.assertEqual(p['action'],'clarify')

    def test_comparison_needs_counterpart(self):
        p,c=build_plan(raw(goal='compare',domain='financial',targets=['005930'],target_mode='combine',needs=['financials']),
                       '삼성전자를 다른 회사와 비교해 줘',self.context)
        self.assertEqual(p['clarification'],'comparison')

    def test_general_method_does_not_need_target_or_tools(self):
        p,c=build_plan(raw(goal='method',domain='general',targets=[],target_mode='keep',needs=['prices']),
                       '매수하려면 어떤 자료를 봐야 해?',self.context)
        self.assertEqual((p['action'],p['tools']),('answer',[]))

    def test_period_quotes_cannot_be_invented(self):
        with self.assertRaises(ValueError):
            build_plan(raw(horizon='2030년'),'코스피는?',self.context)

    def test_model_cannot_change_report_period_without_user_constraint(self):
        self.context.update(symbols=['005930'],year=2025,start_year=2025,end_year=2025)
        p,c=build_plan(raw(domain='financial',goal='values',targets=['005930'],fiscal_period='2024년',
                           report_code='11012',basis='OFS',needs=['financials']), '2024년 매출로 변경',self.context)
        self.assertEqual(c['report_code'],'11011')
        self.assertEqual(c['basis'],'CFS')
        self.assertEqual(c['intent']['report_code'],'11011')
        self.assertEqual(p['tools'][0]['arguments']['report_code'],'11011')

    def test_quarter_change_does_not_reset_financial_year(self):
        self.context.update(symbols=['005930'],year=2024,start_year=2024,end_year=2024)
        p,c=build_plan(raw(domain='financial',goal='values',targets=['005930'],fiscal_period='1분기',
                           report_code='11013',needs=['financials']), '1분기로 변경',self.context)
        self.assertEqual((c['start_year'],c['end_year'],c['report_code']),(2024,2024,'11013'))

    def test_forecast_quarter_does_not_change_fiscal_report(self):
        self.context.update(symbols=['005930'],year=2025,start_year=2025,end_year=2025)
        p,c=build_plan(raw(targets=['005930'],followup=True,horizon='2027년 1분기',
                           needs=['prices','financials']), '그럼 2027년 1분기는?',self.context)
        self.assertEqual(c['analysis_horizon'],'2027년 1분기')
        self.assertEqual((c['year'],c['report_code']),(2025,'11011'))

    def test_future_forecast_duplicate_is_not_a_fiscal_lookup(self):
        self.context.update(symbols=['005930'],year=2025,start_year=2025,end_year=2025)
        p,c=build_plan(raw(targets=['005930'],followup=True,fiscal_period='2027년 1분기',
                           horizon='2027년 1분기',report_code='11013',needs=['prices','financials']),
                       '그럼 2027년 1분기는?',self.context)
        self.assertEqual((c['year'],c['report_code']),(2025,'11011'))
        self.assertEqual(c['analysis_horizon'],'2027년 1분기')
        self.assertEqual(p['tools'][1]['arguments']['year'],2025)

    def test_distinct_future_periods_are_not_silently_merged(self):
        with self.assertRaises(ValueError):
            build_plan(raw(fiscal_period='2027년',horizon='2028년'), '2027년 실적으로 2028년은?',self.context)

    def test_exact_horizon_echo_is_inheritance(self):
        self.context.update(symbols=['KOSPI'],analysis_horizon='석 달')
        p,c=build_plan(raw(targets=['KOSDAQ'],followup=True,horizon='석 달'),'코스닥은?',self.context)
        self.assertEqual((c['analysis_horizon'],c['horizon_source']),('석 달','inherited'))

    def test_same_quote_cannot_fill_both_axes(self):
        with self.assertRaises(ValueError):
            build_plan(raw(horizon='2025년',fiscal_period='2025년'),'2025년',self.context)

    def test_index_never_calls_company_financials(self):
        p,c=build_plan(raw(needs=['financials']),'코스피는?',self.context)
        self.assertEqual([t['name'] for t in p['tools']],['market_prices'])
        self.assertIn({'kind':'financials','status':'not_connected','tool':None},c['intent']['data_requirements'])

    def test_new_topic_drops_old_horizon(self):
        self.context['analysis_horizon']='앞으로 석 달'
        _,c=build_plan(raw(),'코스피는?',self.context)
        self.assertEqual(c['analysis_horizon'],'')

    def test_ui_constraints_validated_without_question_dates(self):
        self.assertEqual(validate_options({'report_year':2025})['year'],2025)
        with self.assertRaises(ValueError): validate_options({'basis':'other'})
        with self.assertRaises(ValueError): validate_options({'start_year':2025})

    def test_bounded_repair_and_no_legacy_fallback(self):
        call=Mock(return_value={'done':True,'message':{'content':'{}'}})
        with self.assertRaises(ValueError):
            SemanticPlanner(call).resolve('코스피는?','local',ConversationStore().get())
        self.assertEqual(call.call_count,2)

    def test_previous_assistant_prose_not_in_intent_prompt(self):
        session=ConversationStore().get(history=[{'role':'assistant','content':'허위 이익 999조'}])
        call=Mock(return_value={'done':True,'message':{'content':json.dumps(raw())}})
        SemanticPlanner(call).resolve('코스피는?','local',session)
        self.assertNotIn('허위 이익',json.dumps(call.call_args.args[1],ensure_ascii=False))


if __name__=='__main__': unittest.main()
