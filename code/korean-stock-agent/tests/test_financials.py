"""Comparable-period financial calculations, using only mocked reports."""
from copy import deepcopy
from datetime import datetime
import json
import math
import unittest
from unittest.mock import call, patch

import dart
import financials


PUBLIC_URL = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260316000123'
LABELS = {'revenue':'매출액', 'operating_profit':'영업이익', 'net_income':'당기순이익',
          'assets':'자산총계', 'liabilities':'부채총계', 'equity':'자본총계'}


def report(symbol='005930', year=2024, report_code='11011', basis='CFS',
           amounts=None, currency='KRW', month=12, status='ok'):
    values = {'revenue':1000, 'operating_profit':200, 'net_income':100,
              'assets':900, 'liabilities':300, 'equity':600}
    if amounts is not None:
        values.update(amounts)
    metrics = {key:{'label':LABELS[key], 'current':amount, 'current_text':str(amount),
                    'previous':999999, 'previous_text':'999999', 'currency':currency,
                    'period_label':f'{year}사업연도 연간', 'comparison_label':'전년 사업연도 연간',
                    'source_url':PUBLIC_URL}
               for key, amount in values.items() if amount is not None}
    return {'symbol':symbol, 'company_name':{'005930':'삼성전자', '000660':'SK하이닉스'}.get(symbol,symbol),
            'corp_code':'00126380', 'fiscal_end_month':month,
            'fetched_at':'2026-10-28T09:00:00+09:00', 'year':year, 'status':status,
            'message':'조회됨' if status=='ok' else '해당 보고서 없음',
            'report_code':report_code, 'report_label':dart.REPORTS[report_code],
            'basis':basis, 'basis_label':'연결재무제표' if basis=='CFS' else '별도재무제표',
            'currency':currency, 'period_label':f'{year}사업연도 연간',
            'metrics':metrics if status=='ok' else {}, 'source_url':PUBLIC_URL,
            'notes':[]}


class FinancialComparisonTests(unittest.TestCase):
    def test_default_is_last_three_completed_years_annual_consolidated(self):
        now_year = datetime.now(dart.KST).year
        with patch.object(dart, 'get_financial_report', side_effect=report) as fetch:
            result = financials.get_comparison(['005930'])
        years = [now_year-3, now_year-2, now_year-1]
        self.assertEqual(result['years'], years)
        self.assertEqual(result['report_code'], '11011')
        self.assertEqual(result['basis'], 'CFS')
        self.assertEqual(fetch.call_args_list, [call('005930', y, '11011', 'CFS') for y in years])
        self.assertEqual([period['year'] for period in result['companies'][0]['periods']], years)

    def test_invalid_ranges_symbols_and_basis_are_rejected_before_fetch(self):
        future = datetime.now(dart.KST).year+1
        invalid = [([],2023,2025), (['005930']*2,2023,2025),
                   (['005930','000660','035420','005380'],2023,2025),
                   (['KOSPI'],2023,2025), (['invalid'],2023,2025),
                   ('005930',2023,2025), (['005930'],2014,2016),
                   (['005930'],2025,2024), (['005930'],2020,2025),
                   (['005930'],2025,future), (['005930'],True,2025),
                   (['005930'],2023.5,2025), (['005930'],2023,None),
                   (['005930'],None,2025)]
        with patch.object(dart, 'get_financial_report') as fetch:
            for args in invalid:
                with self.subTest(args=args), self.assertRaises(ValueError):
                    financials.get_comparison(*args)
            for extras in ({'report_code':'invalid'}, {'report_code':[]},
                           {'basis':'AUTO'}, {'basis':{}}, {'basis':None}):
                with self.subTest(extras=extras), self.assertRaises(ValueError):
                    financials.get_comparison(['005930'],2023,2025,**extras)
        fetch.assert_not_called()

    def test_explicit_report_and_separate_basis_are_forwarded_unchanged(self):
        with patch.object(dart, 'get_financial_report', side_effect=report) as fetch:
            result = financials.get_comparison(['005930','000660'],2023,2024,'11012','OFS')
        self.assertEqual(result['report_label'], '반기보고서')
        self.assertEqual(result['basis'], 'OFS')
        self.assertEqual(result['basis_label'], '별도재무제표')
        self.assertEqual(fetch.call_args_list, [call(s,y,'11012','OFS')
                         for s in ('005930','000660') for y in (2023,2024)])
        for company in result['companies']:
            self.assertTrue(all(p['basis']=='OFS' and p['report_code']=='11012'
                                for p in company['periods']))

    def test_ratios_and_growth_use_current_values_from_consecutive_reports(self):
        first = report(year=2023, amounts={'revenue':1000,'operating_profit':200})
        second = report(year=2024, amounts={'revenue':1200,'operating_profit':-10,
                                           'net_income':-60,'liabilities':300,'equity':100})
        with patch.object(dart, 'get_financial_report', side_effect=[first,second]):
            result = financials.get_comparison(['005930'],2023,2024)
        first_period, second_period = result['companies'][0]['periods']
        self.assertIsNone(first_period['growth']['revenue_yoy_pct'])
        self.assertIsNone(first_period['growth']['operating_profit_yoy_pct'])
        self.assertTrue(first_period['notes'])
        self.assertEqual(second_period['ratios']['operating_margin_pct'], -0.83)
        self.assertEqual(second_period['ratios']['net_margin_pct'], -5.0)
        self.assertEqual(second_period['ratios']['debt_ratio_pct'], 300.0)
        self.assertEqual(second_period['growth']['revenue_yoy_pct'], 20.0)
        self.assertEqual(second_period['growth']['operating_profit_yoy_pct'], -105.0)

    def test_large_integer_amounts_and_source_are_preserved_without_mutating_input(self):
        huge = 100000000000000000000000000001
        source = report(amounts={'revenue':huge, 'operating_profit':huge//3,
                                 'net_income':0,'liabilities':2,'equity':3})
        before = deepcopy(source)
        with patch.object(dart, 'get_financial_report', return_value=source):
            result = financials.get_comparison(['005930'],2024,2024)
        period = result['companies'][0]['periods'][0]
        self.assertEqual(period['metrics']['revenue']['current'], huge)
        self.assertEqual(period['metrics']['revenue']['current_text'], str(huge))
        self.assertEqual(period['metrics']['revenue']['source_url'], PUBLIC_URL)
        self.assertEqual(period['ratios']['operating_margin_pct'], 33.33)
        self.assertEqual(period['ratios']['net_margin_pct'], 0.0)
        self.assertEqual(period['ratios']['debt_ratio_pct'], 66.67)
        self.assertEqual(source, before)
        json.dumps(result, allow_nan=False)

    def test_zero_negative_and_missing_denominators_do_not_become_percentages(self):
        for denominator in (0,-1,None):
            source = report(amounts={'revenue':denominator, 'equity':denominator})
            with self.subTest(denominator=denominator), \
                    patch.object(dart, 'get_financial_report', return_value=source):
                period = financials.get_comparison(['005930'],2024,2024)['companies'][0]['periods'][0]
            self.assertTrue(all(value is None for value in period['ratios'].values()))
            self.assertTrue(period['notes'])

    def test_missing_income_accounts_leave_only_supported_ratios(self):
        source = report(amounts={'operating_profit':None,'net_income':None})
        with patch.object(dart, 'get_financial_report', return_value=source):
            period = financials.get_comparison(['005930'],2024,2024)['companies'][0]['periods'][0]
        self.assertIsNone(period['ratios']['operating_margin_pct'])
        self.assertIsNone(period['ratios']['net_margin_pct'])
        self.assertEqual(period['ratios']['debt_ratio_pct'], 50.0)
        self.assertTrue(period['notes'])

    def test_ratios_require_matching_known_currencies(self):
        source = report()
        source['metrics']['operating_profit']['currency'] = 'USD'
        source['metrics']['net_income']['currency'] = '통화 미확인'
        source['metrics']['equity']['currency'] = 'USD'
        with patch.object(dart, 'get_financial_report', return_value=source):
            period = financials.get_comparison(['005930'],2024,2024)['companies'][0]['periods'][0]
        self.assertTrue(all(value is None for value in period['ratios'].values()))
        self.assertTrue(period['notes'])

    def test_growth_rejects_zero_negative_previous_and_currency_change(self):
        for prior_value in (0,-100):
            prior = report(year=2023, amounts={'revenue':prior_value,'operating_profit':prior_value})
            current = report(year=2024)
            with self.subTest(prior=prior_value), \
                    patch.object(dart,'get_financial_report',side_effect=[prior,current]):
                period = financials.get_comparison(['005930'],2023,2024)['companies'][0]['periods'][1]
            self.assertTrue(all(value is None for value in period['growth'].values()))
            self.assertTrue(period['notes'])
        with patch.object(dart,'get_financial_report',side_effect=[report(year=2023,currency='USD'),report(year=2024)]):
            period = financials.get_comparison(['005930'],2023,2024)['companies'][0]['periods'][1]
        self.assertTrue(all(value is None for value in period['growth'].values()))

    def test_no_data_gap_is_visible_and_growth_does_not_skip_missing_year(self):
        records = [report(year=2022), report(year=2023,status='empty'),
                   report(year=2024,amounts={'revenue':1400})]
        with patch.object(dart,'get_financial_report',side_effect=records) as fetch:
            result = financials.get_comparison(['005930'],2022,2024)
        periods = result['companies'][0]['periods']
        self.assertEqual([period['year'] for period in periods], [2022,2023,2024])
        self.assertEqual(periods[1]['status'], 'empty')
        self.assertEqual(periods[1]['metrics'], {})
        self.assertIsNone(periods[2]['growth']['revenue_yoy_pct'])
        self.assertEqual(fetch.call_count, 3)
        self.assertTrue(periods[2]['notes'])

    def test_mismatched_returned_year_report_or_basis_cannot_be_used(self):
        for changes in ({'year':2023},{'report_code':'11012'},{'basis':'OFS'}):
            source = report()
            source.update(changes)
            with self.subTest(changes=changes), \
                    patch.object(dart,'get_financial_report',return_value=source):
                period = financials.get_comparison(['005930'],2024,2024)['companies'][0]['periods'][0]
            self.assertEqual(period['status'], 'unavailable')
            self.assertEqual(period['metrics'], {})
            self.assertEqual(period['year'], 2024)
            self.assertEqual(period['report_code'], '11011')
            self.assertEqual(period['basis'], 'CFS')
            self.assertTrue(all(value is None for value in period['ratios'].values()))

    def test_quota_and_key_errors_stop_remaining_calls_but_keep_requested_years(self):
        for code in ('010','011','012','020','901','not_configured','settings_changed'):
            with self.subTest(code=code), patch.object(dart,'get_financial_report',
                    side_effect=dart.DartError('조회할 수 없습니다.', code)) as fetch:
                result = financials.get_comparison(['005930','000660'],2023,2025)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(len(result['companies']), 2)
            for company in result['companies']:
                self.assertEqual([p['year'] for p in company['periods']], [2023,2024,2025])
                self.assertTrue(all(p['status']=='unavailable' for p in company['periods']))
                self.assertTrue(all(p['message'] for p in company['periods']))

    def test_missing_company_does_not_block_other_company(self):
        def fetch(symbol, year, report_code, basis):
            if symbol=='005930':
                raise dart.DartError('법인 없음', 'company_not_found')
            return report(symbol,year,report_code,basis)
        with patch.object(dart,'get_financial_report',side_effect=fetch) as fetch_mock:
            result = financials.get_comparison(['005930','000660'],2023,2025)
        self.assertEqual(fetch_mock.call_count, 4)
        self.assertTrue(all(p['status']=='unavailable' for p in result['companies'][0]['periods']))
        self.assertTrue(all(p['status']=='ok' for p in result['companies'][1]['periods']))

    def test_unknown_or_different_fiscal_month_warns_about_company_comparison(self):
        for second_month in (None,3):
            def fetch(symbol, year, report_code, basis):
                return report(symbol,year,report_code,basis,month=12 if symbol=='005930' else second_month)
            with self.subTest(month=second_month), patch.object(dart,'get_financial_report',side_effect=fetch):
                result = financials.get_comparison(['005930','000660'],2024,2024)
            notes = ' '.join(result['notes'])
            self.assertIn('결산월', notes)
            self.assertIn('비교', notes)
            self.assertEqual(result['companies'][1]['fiscal_end_month'], second_month)

    def test_all_numeric_derived_outputs_are_finite_or_none(self):
        source = report(amounts={'revenue':1,'operating_profit':10**400,
                                 'net_income':10**400,'liabilities':10**400,'equity':1})
        with patch.object(dart,'get_financial_report',return_value=source):
            result = financials.get_comparison(['005930'],2024,2024)
        period = result['companies'][0]['periods'][0]
        for value in list(period['ratios'].values())+list(period['growth'].values()):
            self.assertTrue(value is None or math.isfinite(value))
        json.dumps(result, allow_nan=False)


if __name__=='__main__':
    unittest.main()
