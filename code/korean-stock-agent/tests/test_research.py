import unittest
from datetime import datetime

from analyst import render_selection
from market import KST
from research import (apply_filing_scope, build_research_catalog, report_parameters,
                      request_scope, research_mandatory_facts, unavailable_company)


def company_fixture():
    return {'symbol':'005930','company_name':'삼성전자',
        'disclosures':{'status':'ok','period_start':'2026-07-30','period_end':'2026-10-28',
            'items':[{'title':'반기보고서','date':'2026-08-14','url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260814000001'}]},
        'financials':{'status':'ok','year':2025,'report_code':'11011','report_label':'사업보고서','basis_label':'연결재무제표',
            'currency':'KRW','period_label':'2025사업연도 연간','selection':'explicit',
            'source_url':'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310000001',
            'metrics':{'operating_profit':{'label':'영업이익','current':-9007199254740993,
                'previous':100,'currency':'KRW','period_label':'2025사업연도 연간',
                'comparison_label':'전년 사업연도 연간'}},'notes':[]}}


class ResearchTests(unittest.TestCase):
    def test_periods_do_not_substitute_unfinished_current_year(self):
        self.assertEqual(report_parameters('최근 사업보고서 매출'),(None,'11011'))
        self.assertEqual(report_parameters('작년 사업보고서 매출'),(datetime.now(KST).year-1,'11011'))
        self.assertEqual(report_parameters('재작년 실적'),(datetime.now(KST).year-2,'11011'))
        self.assertEqual(report_parameters('2025년 2분기 실적'),(2025,'11012'))
        self.assertEqual(report_parameters('2025년 3분기 실적'),(2025,'11014'))
        self.assertEqual(report_parameters('2025년 4분기 실적'),(2025,'11011'))
        self.assertEqual(report_parameters('최신 실적'),(None,None))

    def test_unsupported_or_invalid_period_is_not_misrepresented(self):
        for kwargs in ({'question':'2025년 하반기 매출'}, {'year':2099}, {'year':True},
                       {'year':2014}, {'report_code':'wrong'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                report_parameters(**kwargs)

    def test_stock_code_prefix_is_not_a_business_year(self):
        self.assertEqual(report_parameters('207940 매출 알려줘'),(None,None))
        original = company_fixture()
        self.assertIs(apply_filing_scope(original,'207940 공시 알려줘'),original)
        with self.assertRaises(ValueError):
            report_parameters(report_code=[])
        self.assertEqual(report_parameters('삼성전자 ２０２５년 매출'),(2025,'11011'))

    def test_historical_filings_not_silently_replaced_with_recent_list(self):
        original = company_fixture()
        actual = apply_filing_scope(original,'2025년 공시와 재무 알려줘')
        self.assertEqual(actual['disclosures']['status'],'unavailable')
        self.assertEqual(actual['financials'],original['financials'])
        self.assertEqual(original['disclosures']['status'],'ok')
        self.assertIs(apply_filing_scope(original,'2025년 실적과 최근 공시'),original)

    def test_exact_signed_amount_currency_and_source_map(self):
        facts,sources = build_research_catalog([], [company_fixture()])
        sentence = facts['005930:financial_operating_profit']
        self.assertIn('-9,007,199,254,740,993원',sentence)
        self.assertIn('전년 사업연도 연간',sentence)
        self.assertIn('[2]',sentence)
        self.assertEqual(sources[1]['kind'],'financial')
        self.assertIn('20260310000001',sources[1]['url'])
        self.assertIn('연결재무제표',facts['005930:financial_context'])
        self.assertIn('사업연도 전체의 연간 금액',facts['005930:financial_context'])
        self.assertNotIn('분기',facts['005930:financial_context'])

    def test_one_sentence_does_not_drop_reporting_or_filing_scope(self):
        company = company_fixture()
        scope = request_scope('삼성전자 공시와 재무 1문장')
        facts,_ = build_research_catalog([], [company])
        mandatory = research_mandatory_facts([company],scope)
        answer = render_selection({'mode':'analysis','fact_ids':[]},[],facts,'1문장',mandatory)
        self.assertIn('2025년 사업보고서',answer)
        self.assertIn('2026-07-30',answer)
        self.assertIn('본문을 분석한 결과는 아닙니다',answer)

    def test_missing_key_creates_no_financial_values(self):
        company = unavailable_company('005930','인증키를 연결해 주세요.')
        facts,sources = build_research_catalog([], [company])
        mandatory = research_mandatory_facts([company],request_scope('공시와 실적'))
        self.assertEqual(sources,[])
        self.assertNotIn('005930:financial_revenue',facts)
        answer = render_selection({'mode':'analysis','fact_ids':mandatory},[],facts,'공시와 실적',mandatory)
        self.assertIn('인증키',answer)


if __name__ == '__main__':
    unittest.main()
