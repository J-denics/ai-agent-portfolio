"""Allowlisted conversational tools, with all external data access mocked."""
import json
import unittest
from unittest.mock import call, patch

import agent_tools
import dart
import market


URL = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310000001'


def price(symbol='005930'):
    rows = [{'close':100+i, 'volume':1000+i} for i in range(70)]
    return {'symbol':symbol, 'name':market.SYMBOLS[symbol], 'as_of':'2026-10-27',
            'unit':'포인트' if symbol in {'KOSPI','KOSDAQ'} else '원',
            'source_url':'https://finance.naver.com/item/main.naver?code='+symbol,
            'metrics':market.compute_metrics(rows), 'stale_days':1}


def report(symbol='005930', year=2025, report_code='11011', basis='CFS', amount=9007199254740993, status='ok'):
    metrics = {name:{'label':label, 'current':value, 'current_text':str(value), 'previous':100,
                      'currency':'KRW', 'period_label':f'{year}사업연도 연간',
                      'comparison_label':'전년 사업연도 연간', 'source_url':URL}
               for name,label,value in [('revenue','매출액',amount),('operating_profit','영업이익',200),
                                         ('net_income','당기순이익',100),('assets','자산총계',1000),
                                         ('liabilities','부채총계',400),('equity','자본총계',600)]}
    return {'symbol':symbol, 'company_name':market.SYMBOLS[symbol], 'corp_code':'00126380',
            'fiscal_end_month':12, 'year':year, 'report_code':report_code, 'report_label':dart.REPORTS[report_code],
            'basis':basis, 'basis_label':'연결재무제표' if basis=='CFS' else '별도재무제표',
            'status':status, 'metrics':metrics if status=='ok' else {}, 'currency':'KRW',
            'period_label':f'{year}사업연도 연간', 'source_url':URL if status=='ok' else None,
            'notes':[], 'message':'자료 없음' if status=='empty' else '조회됨'}


def company(symbol='005930', year=2025, report_code='11011', basis='CFS', amount=9007199254740993):
    return {'symbol':symbol, 'company_name':market.SYMBOLS[symbol],
            'financials':report(symbol,year,report_code,basis,amount),
            'disclosures':{'status':'ok','period_start':'2026-07-30','period_end':'2026-10-28',
                           'items':[{'title':'사업보고서 (2025.12)','date':'2026-03-10','url':URL,'receipt':'20260310000001'}]}}


def document(symbol='005930', year=2025, report_code='11011', question='사업', status='ok'):
    identifier=symbol+'-20260310000001-p00001'
    return {'symbol':symbol,'company_name':market.SYMBOLS[symbol], 'year':year,'report_code':report_code,
            'report_label':dart.REPORTS[report_code], 'title':'사업보고서 (2025.12)', 'status':status,
            'source_url':URL, 'filing_date':'2026-03-10','receipt_no':'20260310000001',
            'passages':[{'id':identifier,'text':'당사는 반도체 제품을 생산하고 판매합니다.',
                         'section':'II. 사업의 내용 > 1. 사업의 개요','title_path':['II. 사업의 내용','1. 사업의 개요'],
                         'source_url':URL,'kind':'paragraph'}] if status=='ok' else [],
            'notes':[], 'message':'관련 자료 없음' if status=='empty' else '조회됨'}


class AgentToolTests(unittest.TestCase):
    def setUp(self):
        self.service=agent_tools.ToolService()
        self.clock=patch.object(agent_tools,'_now_year',return_value=2026)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def test_schemas_are_fresh_strict_allowlist(self):
        schemas=agent_tools.tool_schemas()
        self.assertEqual({s['function']['name'] for s in schemas},
                         {'market_prices','company_financials','compare_financials','filing_search'})
        for schema in schemas:
            self.assertEqual(schema['type'],'function')
            self.assertFalse(schema['function']['parameters']['additionalProperties'])
        schemas[0]['function']['parameters']['properties']['symbols']['maxItems']=100
        self.assertEqual(agent_tools.tool_schemas()[0]['function']['parameters']['properties']['symbols']['maxItems'],3)

    def test_invalid_inputs_never_call_connectors_or_echo_untrusted_fields(self):
        invalid=[('unknown',{'url':'https://invalid.test/private'}),
                 ('market_prices',{'symbols':['005930'],'api_key':'sensitive-internal-value'}),
                 ('market_prices',{'symbols':['005930','005930']}),
                 ('market_prices',{'symbols':['005930','000660','035420','005380']}),
                 ('market_prices',{'symbols':['../../secret']}),
                 ('company_financials',{'symbols':['KOSPI']}),
                 ('company_financials',{'symbols':['005930'],'year':True}),
                 ('company_financials',{'symbols':['005930'],'year':'2025'}),
                 ('company_financials',{'symbols':['005930'],'year':2027}),
                 ('company_financials',{'symbols':['005930'],'basis':'AUTO'}),
                 ('company_financials',{'symbols':['005930'],'report_code':None}),
                 ('compare_financials',{'symbols':['005930'],'start_year':2023}),
                 ('compare_financials',{'symbols':['005930'],'start_year':2020,'end_year':2025}),
                 ('compare_financials',{'symbols':['005930'],'start_year':2025,'end_year':2024}),
                 ('filing_search',{'symbols':['005930']}),
                 ('filing_search',{'symbols':['005930'],'question':'x'*1501}),
                 ('filing_search',{'symbols':['005930','000660','035420'],'question':'사업'}),
                 ('filing_search',{'symbols':['005930'],'question':'사업','path':'private'})]
        with patch.object(market,'get_market') as p, patch.object(dart,'get_company_data') as c, \
                patch.object(agent_tools.financials,'get_comparison') as h, \
                patch.object(agent_tools.filing_documents,'research_document') as d:
            for name,args in invalid:
                with self.subTest(name=name,args=args):
                    result=self.service.run(name,args)
                    self.assertTrue(result['errors'])
                    self.assertEqual(result['parameters'],{})
                    self.assertNotIn('sensitive-internal-value',json.dumps(result))
            for mocked in (p,c,h,d):mocked.assert_not_called()

    def test_market_facts_cite_local_sources_and_partial_failures_are_sanitized(self):
        with patch.object(market,'get_market',side_effect=price):
            result=self.service.run('market_prices',{'symbols':['005930','000660']})
        self.assertEqual([s['number'] for s in result['sources']],[1,2])
        self.assertTrue(result['facts']['005930:overview'].endswith('[1]'))
        self.assertTrue(result['facts']['000660:overview'].endswith('[2]'))
        with patch.object(market,'get_market',side_effect=[RuntimeError('private-token'),price('000660')]):
            result=self.service.run('market_prices',{'symbols':['005930','000660']})
        self.assertEqual([p['symbol'] for p in result['items']],['000660'])
        self.assertEqual(result['errors'][0]['symbol'],'005930')
        self.assertNotIn('private-token',json.dumps(result))
        self.assertTrue(result['facts']['000660:overview'].endswith('[1]'))

    def test_company_financials_include_recent_filings_and_exact_amounts(self):
        with patch.object(dart,'get_company_data',side_effect=company) as fetch, \
                patch.object(dart,'get_financial_report') as exact:
            result=self.service.run('company_financials',{'symbols':['005930']})
        fetch.assert_called_once_with('005930',2025,'11011')
        exact.assert_not_called()
        self.assertEqual(result['parameters'],{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'})
        self.assertFalse(result['errors'])
        self.assertIn('9,007,199,254,740,993원',result['facts']['005930:financial_revenue'])
        self.assertIn('전년 사업연도 연간',result['facts']['005930:financial_revenue'])
        self.assertIn('2026-07-30~2026-10-28',result['facts']['005930:filing_context'])
        self.assertIn('본문을 분석한 결과는 아닙니다',result['facts']['005930:filing_context'])
        self.assertEqual([s['number'] for s in result['sources']],[1,2])

    def test_explicit_basis_replaces_legacy_financial_fallback(self):
        original=company(basis='CFS',amount=1234567)
        with patch.object(dart,'get_company_data',return_value=original), \
                patch.object(dart,'get_financial_report',return_value=report(basis='OFS',amount=4321)) as exact:
            result=self.service.run('company_financials',{'symbols':['005930'],'basis':'OFS'})
        exact.assert_called_once_with('005930',2025,'11011','OFS')
        self.assertEqual(result['company_items'][0]['financials']['basis'],'OFS')
        self.assertIn('4,321원',result['facts']['005930:financial_revenue'])
        self.assertNotIn('1,234,567',json.dumps(result['facts']))
        self.assertEqual(original['financials']['basis'],'CFS')

    def test_report_growth_uses_exact_income_amounts_and_keeps_citation(self):
        data=company()
        metrics=data['financials']['metrics']
        metrics['revenue'].update(current=333605938000000,previous=300870903000000)
        metrics['operating_profit'].update(current=43601051000000,previous=32725961000000)
        metrics['net_income'].update(current=75,previous=100)
        with patch.object(dart,'get_company_data',return_value=data):
            result=self.service.run('company_financials',{'symbols':['005930']})
        for key,percentage in [('revenue','+10.88%'),('operating_profit','+33.23%'),('net_income','-25.00%')]:
            fact=result['facts']['005930:financial_'+key]
            self.assertIn('증가율은 '+percentage,fact)
            self.assertIn('같은 보고서의 전년 사업연도 연간 비교 금액',fact)
            self.assertTrue(fact.endswith('[2]'))
            derived=result['company_items'][0]['financials']['metrics'][key]
            self.assertEqual(derived['growth_text'],percentage)
            self.assertEqual(derived['growth_pct'],percentage.removeprefix('+').removesuffix('%'))
            self.assertIsInstance(derived['growth_pct'],str)
        for key in ('assets','liabilities','equity'):
            self.assertNotIn('증가율',result['facts']['005930:financial_'+key])
            self.assertNotIn('growth_pct',result['company_items'][0]['financials']['metrics'][key])
        self.assertNotIn('growth_pct',data['financials']['metrics']['revenue'])

    def test_report_growth_accepts_only_matching_interim_cumulative_duration(self):
        data=company(report_code='11012')
        finance=data['financials'];finance['period_label']='2025사업연도 반기 누적'
        finance['metrics']['revenue'].update(current=150,previous=100,period_label='2025사업연도 반기 누적',
                                             comparison_label='전년 동기 누적')
        with patch.object(dart,'get_company_data',return_value=data):
            result=self.service.run('company_financials',{'symbols':['005930'],'report_code':'11012'})
        fact=result['facts']['005930:financial_revenue']
        self.assertIn('전년 동기 누적 비교 금액 기준 증가율은 +50.00%',fact)
        self.assertNotIn('증가율',result['facts']['005930:financial_operating_profit'])

    def test_report_growth_skips_ambiguous_comparison_currency_basis_and_invalid_amounts(self):
        changes=[{'previous':None},{'previous':0},{'previous':-100},{'previous':True},
                 {'previous':100.0},{'current':150.0},{'comparison_label':'전기 사업연도 말'},
                 {'comparison_label':'전년 단독 분기'},{'period_label':'2025사업연도 반기 누적'},
                 {'currency':'통화 미확인'},{'currency':'USD'},
                 {'previous_currency':'USD'},{'current_currency':'USD'},
                 {'previous_basis':'OFS'},{'previous_report_code':'11012'}]
        for change in changes:
            data=company(amount=150)
            data['financials']['metrics']['revenue'].update(change)
            # Invalid non-integer amounts are rejected earlier by the catalog;
            # call the growth boundary directly to check it never invents a rate.
            facts={'005930:financial_revenue':'검증된 재무 금액. [1]'}
            with self.subTest(change=change):
                agent_tools._add_report_growth(facts,[data])
                self.assertEqual(facts['005930:financial_revenue'],'검증된 재무 금액. [1]')
                self.assertNotIn('growth_pct',data['financials']['metrics']['revenue'])
                self.assertNotIn('growth_text',data['financials']['metrics']['revenue'])

    def test_report_growth_keeps_large_integer_precision_and_zero_current(self):
        data=company(amount=9907919180215092)
        data['financials']['metrics']['revenue']['previous']=9007199254740993
        data['financials']['metrics']['operating_profit'].update(current=0,previous=100)
        with patch.object(dart,'get_company_data',return_value=data):
            result=self.service.run('company_financials',{'symbols':['005930']})
        self.assertIn('증가율은 +10.00%',result['facts']['005930:financial_revenue'])
        self.assertIn('증가율은 -100.00%',result['facts']['005930:financial_operating_profit'])

    def test_report_growth_needs_identified_period_and_public_citation(self):
        for wrong_period in (None,'2025년 4분기 단독'):
            data=company(amount=150);data['financials']['period_label']=wrong_period
            facts={'005930:financial_revenue':'재무 금액. [1]'}
            agent_tools._add_report_growth(facts,[data])
            self.assertNotIn('증가율',facts['005930:financial_revenue'])
        data=company(amount=150)
        facts={'005930:financial_revenue':'출처가 없는 재무 금액.'}
        agent_tools._add_report_growth(facts,[data])
        self.assertNotIn('증가율',facts['005930:financial_revenue'])

    def test_report_growth_text_does_not_lose_digits_in_large_finite_ratio(self):
        data=company(amount=90071992547409930)
        data['financials']['metrics']['revenue']['previous']=1
        facts={'005930:financial_revenue':'검증된 원화 금액. [1]'}
        agent_tools._add_report_growth(facts,[data])
        self.assertIn('증가율은 +9007199254740992900.00%',facts['005930:financial_revenue'])
        self.assertEqual(data['financials']['metrics']['revenue']['growth_pct'],'9007199254740992900.00')
        self.assertEqual(data['financials']['metrics']['revenue']['growth_text'],'+9007199254740992900.00%')

    def test_missing_cfs_is_not_silently_replaced_by_ofs(self):
        with patch.object(dart,'get_company_data',return_value=company(basis='OFS')), \
                patch.object(dart,'get_financial_report',return_value=report(basis='CFS',status='empty')):
            result=self.service.run('company_financials',{'symbols':['005930'],'basis':'CFS'})
        self.assertEqual(result['company_items'][0]['financials']['status'],'empty')
        self.assertNotIn('005930:financial_revenue',result['facts'])
        self.assertIn('005930:filing_1',result['facts'])
        self.assertEqual(result['errors'][0]['code'],'no_data')

    def test_authentication_failure_stops_remaining_companies_without_secret_echo(self):
        with patch.object(dart,'get_company_data',side_effect=dart.DartError('private-key-do-not-echo','010')) as fetch:
            result=self.service.run('company_financials',{'symbols':['005930','000660']})
        fetch.assert_called_once()
        self.assertEqual([e['code'] for e in result['errors']],['010','010'])
        self.assertNotIn('private-key-do-not-echo',json.dumps(result))

    def test_exact_basis_failure_keeps_received_disclosures_without_wrong_basis(self):
        with patch.object(dart,'get_company_data',return_value=company(basis='OFS')) as listings, \
                patch.object(dart,'get_financial_report',side_effect=dart.DartError('private-provider-detail','020')) as exact:
            result=self.service.run('company_financials',{'symbols':['005930','000660'],'basis':'CFS'})
        listings.assert_called_once()
        exact.assert_called_once()
        self.assertIn('005930:filing_1',result['facts'])
        self.assertNotIn('005930:financial_revenue',result['facts'])
        self.assertEqual(result['company_items'][0]['financials']['basis'],'CFS')
        self.assertEqual(result['company_items'][0]['financials']['status'],'unavailable')
        self.assertEqual([e['code'] for e in result['errors']],['020','020'])
        self.assertNotIn('private-provider-detail',json.dumps(result))

    def test_response_scope_mismatch_is_rejected(self):
        with patch.object(dart,'get_company_data',return_value=company(year=2024)):
            result=self.service.run('company_financials',{'symbols':['005930'],'year':2025})
        self.assertEqual(result['errors'][0]['code'],'mismatched_report')
        self.assertEqual(result['company_items'],[])

    def test_comparison_reuses_exact_financial_calculations_and_all_catalog_fields(self):
        def fetch(symbol,year,report_code,basis):
            return report(symbol,year,report_code,basis,amount={2023:1000,2024:1100,2025:1210}[year])
        with patch.object(dart,'get_financial_report',side_effect=fetch) as api:
            result=self.service.run('compare_financials',{'symbols':['005930']})
        self.assertEqual(result['comparison']['years'],[2023,2024,2025])
        self.assertEqual(api.call_count,3)
        self.assertEqual(result['comparison']['companies'][0]['periods'][2]['growth']['revenue_yoy_pct'],10.0)
        self.assertIn('005930:history_equity',result['facts'])
        self.assertIn('005930:history_operating_profit_growth',result['facts'])
        self.assertIn('2023년',result['facts']['005930:history_revenue'])
        self.assertFalse(result['errors'])

    def test_missing_comparison_period_remains_explicit(self):
        def fetch(symbol,year,report_code,basis):
            return report(symbol,year,report_code,basis,status='empty' if year==2024 else 'ok')
        with patch.object(dart,'get_financial_report',side_effect=fetch):
            result=self.service.run('compare_financials',{'symbols':['005930'],'start_year':2024,'end_year':2025,'question':'매출 증가율'})
        self.assertEqual(result['errors'][0]['year'],2024)
        self.assertIn('2024년 자료 없음',result['facts']['005930:history_revenue'])
        self.assertIsNone(result['comparison']['companies'][0]['periods'][1]['growth']['revenue_yoy_pct'])

    def test_filing_facts_keep_original_text_passage_id_and_local_citation(self):
        with patch.object(agent_tools.filing_documents,'research_document',side_effect=document) as fetch:
            result=self.service.run('filing_search',{'symbols':['005930','000660'],'question':'반도체 사업'})
        self.assertEqual(fetch.call_args_list,[call('005930',2025,'11011','반도체 사업'),call('000660',2025,'11011','반도체 사업')])
        self.assertEqual([s['number'] for s in result['sources']],[1,2])
        for index,doc in enumerate(result['documents'],1):
            p=doc['passages'][0]
            fact=result['facts']['doc:'+p['id']]
            self.assertIn(p['text'],fact)
            self.assertTrue(fact.endswith(f'[{index}]'))
            self.assertEqual(result['sources'][index-1]['evidence_id'],p['id'])
        self.assertFalse(result['errors'])

    def test_filing_empty_and_missing_key_are_not_substituted(self):
        with patch.object(agent_tools.filing_documents,'research_document',return_value=document(status='empty')):
            result=self.service.run('filing_search',{'symbols':['005930'],'question':'알 수 없는 주제'})
        self.assertEqual(result['errors'][0]['code'],'no_data')
        self.assertEqual(result['sources'],[])
        missing=document(status='unavailable');missing['error_code']='not_configured'
        with patch.object(agent_tools.filing_documents,'research_document',return_value=missing) as fetch:
            result=self.service.run('filing_search',{'symbols':['005930','000660'],'question':'사업'})
        fetch.assert_called_once()
        self.assertEqual([e['code'] for e in result['errors']],['not_configured','not_configured'])


if __name__=='__main__':
    unittest.main()
