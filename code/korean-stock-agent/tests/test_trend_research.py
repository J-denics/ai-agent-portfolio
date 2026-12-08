from copy import deepcopy
from datetime import datetime
import unittest

from market import KST
from research import request_scope
from trend_research import (add_comparison_catalog, comparison_parameters,
                            required_history_facts, requested_fields, wants_comparison)
from analyst import render_selection


def comparison_fixture():
    companies = []
    for symbol, name, revenue in [('005930','삼성전자',9007199254740993),('000660','SK하이닉스',4000)]:
        companies.append({'symbol':symbol,'company_name':name,'fiscal_end_month':12,
            'periods':[{'year':year,'status':'ok','basis':'CFS','report_code':'11011','currency':'KRW',
                'source_url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={year}0310000001',
                'metrics':{'revenue':{'current':revenue+year,'current_text':str(revenue+year),'currency':'KRW'},
                           'operating_profit':{'current':year-2024,'currency':'KRW'}},
                'ratios':{'operating_margin_pct':10.0},'growth':{'revenue_yoy_pct':None if year==2023 else 20.0}}
                for year in [2023,2024,2025]]})
    return {'years':[2023,2024,2025],'report_code':'11011','report_label':'사업보고서',
            'basis':'CFS','basis_label':'연결재무제표','companies':companies,'notes':[]}


class TrendResearchTests(unittest.TestCase):
    def test_default_and_explicit_periods(self):
        now = datetime.now(KST).year
        self.assertEqual(comparison_parameters()['start_year'],now-3)
        self.assertEqual(comparison_parameters()['end_year'],now-1)
        self.assertEqual(comparison_parameters('2023년부터 2025년까지 매출 추이'),
            {'start_year':2023,'end_year':2025,'report_code':'11011','basis':'CFS'})
        self.assertEqual(comparison_parameters('2025년까지 최근 3년 반기 별도 매출'),
            {'start_year':2023,'end_year':2025,'report_code':'11012','basis':'OFS'})
        self.assertEqual(comparison_parameters('2025년 매출 성장률')['start_year'],2024)
        self.assertEqual(comparison_parameters('매출 5년 추이')['start_year'],now-5)
        relative = comparison_parameters('삼성전자 올해와 작년 매출 비교')
        self.assertEqual((relative['start_year'],relative['end_year']),(now-1,now))
        explicit = comparison_parameters('삼성전자 2025년 별도 매출')
        self.assertEqual((explicit['start_year'],explicit['end_year'],explicit['basis']),(2025,2025,'OFS'))

    def test_invalid_or_unsupported_ranges_rejected(self):
        for kwargs in ({'question':'최근 6년 매출'}, {'start_year':2025}, {'start_year':True,'end_year':2025},
                       {'start_year':2025,'end_year':2023}, {'basis':'AUTO'},
                       {'question':'2020~2025 실적'}, {'question':'2025년 하반기 매출'}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                comparison_parameters(**kwargs)

    def test_financial_comparison_is_distinct_from_price_comparison(self):
        self.assertTrue(wants_comparison('삼성전자 최근 3년 매출',request_scope('매출'),['005930']))
        self.assertTrue(wants_comparison('삼성전자와 SK하이닉스 매출',request_scope('매출'),['005930','000660']))
        self.assertFalse(wants_comparison('삼성전자와 SK하이닉스 주가',request_scope('주가'),['005930','000660']))
        self.assertFalse(wants_comparison('삼성전자 최근 매출',request_scope('매출'),['005930']))
        self.assertTrue(wants_comparison('삼성전자 2025년 별도 매출',request_scope('매출'),['005930']))

    def test_all_years_exact_amounts_sources_and_comparison(self):
        facts, sources = {}, []
        mandatory = add_comparison_catalog(facts,sources,comparison_fixture(),'매출과 영업이익률 비교')
        self.assertIn('2023년 9,007,199,254,743,016원',facts['005930:history_revenue'])
        self.assertIn('2025년',facts['005930:history_revenue'])
        self.assertIn('10.00%',facts['005930:history_operating_margin'])
        self.assertIn('삼성전자',facts['comparison:revenue'])
        self.assertTrue(all(s['kind']=='financial' for s in sources))
        self.assertEqual(mandatory,['005930:history_context','000660:history_context','comparison:context'])

    def test_last_year_only_model_selection_still_includes_requested_series(self):
        data = comparison_fixture()
        facts,sources = {},[]
        question = '2023~2025년 매출과 영업이익률 비교'
        self.assertEqual(requested_fields(question),['revenue','operating_margin'])
        mandatory = add_comparison_catalog(facts,sources,data,question)
        mandatory += required_history_facts(data,facts,question)
        answer = render_selection({'mode':'analysis','fact_ids':['comparison:revenue']},[],facts,question,mandatory,True)
        self.assertIn('2023년',answer)
        self.assertIn('2024년',answer)
        self.assertIn('삼성전자 매출액 추이',answer)
        self.assertIn('SK하이닉스 영업이익률 추이',answer)
        self.assertNotIn('005930:history_operating_profit',facts)

    def test_missing_data_and_different_fiscal_month_never_ranked(self):
        data = comparison_fixture()
        data['companies'][1]['periods'][-1]['status']='unavailable'
        data['companies'][1]['periods'][-1]['message']='조회 실패'
        facts,sources = {},[]
        add_comparison_catalog(facts,sources,data,'매출 비교')
        self.assertIn('2025년 자료 없음',facts['000660:history_revenue'])
        self.assertIn('조회 실패',facts['000660:history_context'])
        self.assertIn('순위는 산출하지 않았습니다',facts['comparison:revenue'])
        data = comparison_fixture()
        data['companies'][1]['fiscal_end_month']=3
        facts,sources = {},[]
        add_comparison_catalog(facts,sources,data,'매출 비교')
        self.assertIn('순위는 산출하지 않았습니다',facts['comparison:revenue'])

    def test_different_currency_never_ranked(self):
        data = comparison_fixture()
        data['companies'][1]['periods'][-1]['metrics']['revenue']['currency']='USD'
        facts,sources = {},[]
        add_comparison_catalog(facts,sources,data,'매출 비교')
        self.assertIn('순위는 산출하지 않았습니다',facts['comparison:revenue'])

    def test_missing_ratio_remains_an_answerable_fact(self):
        data = comparison_fixture()
        for company in data['companies']:
            for period in company['periods']:
                period['ratios']['operating_margin_pct'] = None
        facts,sources = {},[]
        add_comparison_catalog(facts,sources,data,'영업이익률 비교')
        self.assertIn('산출 불가',facts['005930:history_operating_margin'])
        self.assertIn('이 항목을 산출할 자료가 없습니다',facts['005930:history_operating_margin'])

    def test_approved_facts_are_not_silently_truncated_by_short_request(self):
        facts,sources = {},[]
        mandatory = add_comparison_catalog(facts,sources,comparison_fixture(),'매출과 영업이익률 비교')
        selected = ['005930:history_revenue','000660:history_revenue','005930:history_operating_margin','000660:history_operating_margin']
        answer = render_selection({'mode':'analysis','fact_ids':selected},[],facts,'1문장',mandatory,True)
        self.assertIn('SK하이닉스 영업이익률 추이',answer)
        self.assertIn('연결재무제표',answer)


if __name__=='__main__': unittest.main()
