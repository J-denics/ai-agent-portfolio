"""OpenDART fixtures: all I/O is mocked; no API key or network is needed."""
import io
import json
import os
import unittest
import urllib.error
import zipfile
from datetime import datetime
from unittest.mock import Mock, patch

import dart


KEY = 'a' * 40  # Deliberately synthetic; requests using this value must be mocked.
RECEIPT = '20260814000123'
CORP = '00126380'


def account(account_id='ifrs-full_Revenue', account_nm='매출액', sj_div='IS', **changes):
    row = {'bsns_year':'2026', 'reprt_code':'11012', 'fs_div':'CFS',
           'rcept_no':RECEIPT, 'account_id':account_id, 'account_nm':account_nm,
           'sj_div':sj_div, 'currency':'KRW', 'thstrm_amount':'60',
           'thstrm_add_amount':'110', 'frmtrm_amount':'180',
           'frmtrm_q_amount':'45', 'frmtrm_add_amount':'90'}
    row.update(changes)
    return row


def corp_zip(xml, filename='CORPCODE.xml'):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(filename, xml)
    return stream.getvalue()


class DartTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {}, clear=False)
        self.environment.start()
        os.environ.pop('DART_API_KEY', None)
        with dart._lock:
            dart._override = None
            dart._invalidate()

    def tearDown(self):
        with dart._lock:
            dart._override = None
            dart._invalidate()
        self.environment.stop()

    def test_amounts_keep_exact_integer_zero_and_absence(self):
        samples = {'123,456,789,012,345,678':123456789012345678,
                   '(1,234)':-1234, '−5':-5, '+1':1, '0':0, '5.00':5,
                   '':None, '-':None, '—':None, 'N/A':None, '2.5':None,
                   '1e10':None, 'not money':None}
        for raw, expected in samples.items():
            with self.subTest(raw=raw):
                self.assertEqual(dart.parse_amount(raw), expected)
        self.assertIsNone(dart.parse_amount(None))
        self.assertIsNone(dart.parse_amount(True))

    def test_half_year_uses_cumulative_both_years(self):
        result = dart.normalize_financials([account(thstrm_add_amount='123,456,789,012,345,678',
                                                   frmtrm_add_amount='0')], 2026, '11012', 'CFS')
        revenue = result['metrics']['revenue']
        self.assertEqual(revenue['current'], 123456789012345678)
        self.assertEqual(revenue['current_text'], '123456789012345678')
        self.assertEqual(revenue['previous'], 0)
        self.assertEqual(revenue['comparison_label'], '전년 동기 누적')
        self.assertIn('반기 누적', revenue['period_label'])
        self.assertEqual(revenue['source_url'], 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + RECEIPT)

    def test_missing_half_year_cumulative_never_uses_quarter_or_annual(self):
        result = dart.normalize_financials([account(thstrm_add_amount='')], 2026, '11012', 'CFS')
        self.assertNotIn('revenue', result['metrics'])
        result = dart.normalize_financials([account(frmtrm_add_amount='')], 2026, '11012', 'CFS')
        self.assertIsNone(result['metrics']['revenue']['previous'])

    def test_first_quarter_can_use_same_duration_three_month_fields(self):
        result = dart.normalize_financials([account(reprt_code='11013', thstrm_add_amount='',
                                                   frmtrm_add_amount='')], 2026, '11013', 'CFS')
        self.assertEqual(result['metrics']['revenue']['current'], 60)
        self.assertEqual(result['metrics']['revenue']['previous'], 45)
        result = dart.normalize_financials([account(reprt_code='11013', thstrm_add_amount='',
                            frmtrm_add_amount='', frmtrm_q_amount='')], 2026, '11013', 'CFS')
        self.assertIsNone(result['metrics']['revenue']['previous'])

    def test_annual_and_balance_sheet_have_different_comparison_labels(self):
        rows = [account(reprt_code='11011', thstrm_amount='(50)', frmtrm_amount='100'),
                account('ifrs-full_Assets', '자산총계', 'BS', reprt_code='11011',
                        thstrm_amount='300', frmtrm_amount='250')]
        metrics = dart.normalize_financials(rows, 2026, '11011', 'CFS')['metrics']
        self.assertEqual(metrics['revenue']['current'], -50)
        self.assertEqual(metrics['revenue']['previous'], 100)
        self.assertEqual(metrics['revenue']['comparison_label'], '전년 사업연도 연간')
        self.assertEqual(metrics['assets']['current'], 300)
        self.assertEqual(metrics['assets']['comparison_label'], '전기 사업연도 말')

    def test_finance_revenue_and_attributable_income_are_not_invented(self):
        rows = [account('dart_OperatingRevenue', '영업수익'),
                account('ifrs-full_ProfitLossAttributableToOwnersOfParent', '지배기업 소유주지분 순이익'),
                account('ifrs-full_ProfitLoss', '당기순이익', thstrm_add_amount='(1,000)')]
        metrics = dart.normalize_financials(rows, 2026, '11012', 'CFS')['metrics']
        self.assertNotIn('revenue', metrics)
        self.assertEqual(metrics['net_income']['current'], -1000)

    def test_standard_ids_outrank_name_fallback_without_mixing_basis(self):
        rows = [account('custom', '매출액', thstrm_add_amount='999'), account(),
                account(fs_div='OFS', thstrm_add_amount='888'),
                account(bsns_year='2025', thstrm_add_amount='777')]
        metrics = dart.normalize_financials(rows, 2026, '11012', 'CFS')['metrics']
        self.assertEqual(metrics['revenue']['current'], 110)

    def test_conflicting_equal_priority_accounts_are_omitted(self):
        result = dart.normalize_financials([account(), account(thstrm_add_amount='999')], 2026, '11012', 'CFS')
        self.assertEqual(result['metrics'], {})
        self.assertTrue(any('계정 값이 달라' in note for note in result['notes']))

    def test_missing_currency_is_not_assumed_won(self):
        result = dart.normalize_financials([account(currency='')], 2026, '11012', 'CFS')
        self.assertEqual(result['metrics']['revenue']['currency'], '통화 미확인')

    def test_separate_statement_fallback_is_explicit_and_same_period(self):
        with patch.object(dart, '_api_json', side_effect=[dart._NoData('none', '013'),
                {'status':'000', 'list':[account(fs_div='OFS')]}]) as api:
            result = dart._get_financials(CORP, KEY, 2026, '11012')
        self.assertEqual(result['basis'], 'OFS')
        self.assertEqual(result['selection'], 'explicit')
        self.assertTrue(any('별도재무제표' in note for note in result['notes']))
        self.assertEqual([call.args[1]['fs_div'] for call in api.call_args_list], ['CFS','OFS'])
        self.assertEqual({call.args[1]['reprt_code'] for call in api.call_args_list}, {'11012'})

    def test_explicit_no_data_does_not_fall_back_to_other_reports(self):
        with patch.object(dart, '_api_json', side_effect=dart._NoData('none', '013')) as api:
            result = dart._get_financials(CORP, KEY, 2025, '11011')
        self.assertEqual(api.call_count, 2)
        self.assertEqual(result['status'], 'empty')
        self.assertEqual(result['year'], 2025)
        self.assertEqual(result['report_code'], '11011')

    def test_rate_error_does_not_trigger_silent_fallback(self):
        with patch.object(dart, '_api_json', side_effect=dart.DartError('요청 한도', '020')) as api:
            with self.assertRaises(dart.DartError) as error:
                dart._get_financials(CORP, KEY, 2026, '11012')
        self.assertEqual(error.exception.code, '020')
        self.assertEqual(api.call_count, 1)

    def test_latest_available_is_labeled_with_real_period(self):
        def response(path, params, key):
            if params['bsns_year']=='2026' and params['reprt_code']=='11012' and params['fs_div']=='CFS':
                return {'status':'000', 'list':[account()]}
            raise dart._NoData('none', '013')
        with patch.object(dart, '_now', return_value=datetime(2026, 10, 28, tzinfo=dart.KST)), \
                patch.object(dart, '_api_json', side_effect=response) as api:
            result = dart._get_financials(CORP, KEY, None, None)
        self.assertEqual(result['year'], 2026)
        self.assertEqual(result['report_code'], '11012')
        self.assertEqual(result['selection'], 'latest_available_checked')
        self.assertIn('반기 누적', result['period_label'])
        self.assertEqual(api.call_count, 5)

    def test_input_validation_happens_before_network(self):
        with patch.object(dart, '_request_bytes') as request:
            for args in [('KOSPI',), ('bad',), ('005930', 2014), ('005930', True),
                         ('005930', 2026, []), ('005930', 2026, 'bogus')]:
                with self.subTest(args=args), self.assertRaises(dart.DartError):
                    dart.get_company_data(*args)
            request.assert_not_called()

    def test_corporation_zip_reads_correct_member_without_extracting(self):
        xml = '<result><list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name>' \
              '<stock_code>005930</stock_code><modify_date>20260101</modify_date></list>' \
              '<list><corp_code>00123456</corp_code><corp_name>비상장</corp_name>' \
              '<stock_code> </stock_code></list></result>'
        result = dart._parse_corporations(corp_zip(xml))
        self.assertEqual(list(result), ['005930'])
        self.assertEqual(result['005930']['company_name'], '삼성전자')
        with self.assertRaises(dart.DartError):
            dart._parse_corporations(corp_zip(xml, '../CORPCODE.xml'))
        with self.assertRaises(dart.DartError):
            dart._parse_corporations(corp_zip('<!DOCTYPE result [<!ENTITY x "danger">]><result/>'))

    def test_xml_key_error_is_sanitized_and_distinguished(self):
        with self.assertRaises(dart.DartError) as error:
            dart._parse_corporations(('<result><status>010</status><message>' + KEY + '</message></result>').encode())
        self.assertEqual(error.exception.code, '010')
        self.assertNotIn(KEY, str(error.exception))
        with self.assertRaises(dart._NoData):
            dart._check_status({'status':'013', 'message':KEY})
        with self.assertRaises(dart.DartError) as error:
            dart._check_status({'status':'020', 'message':KEY})
        self.assertNotIsInstance(error.exception, dart._NoData)

    def test_key_status_and_disconnect_never_expose_key(self):
        os.environ['DART_API_KEY'] = KEY
        self.assertTrue(dart.status()['configured'])
        self.assertEqual(dart.status()['key_source'], 'environment')
        self.assertNotIn(KEY, json.dumps(dart.status()))
        self.assertFalse(dart.clear_api_key()['configured'])
        self.assertEqual(os.environ['DART_API_KEY'], KEY)
        with self.assertRaises(dart.DartError):
            dart._credentials()

    def test_set_key_validates_before_replacing_and_invalidates_caches(self):
        os.environ['DART_API_KEY'] = KEY
        old_generation = dart._generation
        dart._company_cache['test'] = (1, {})
        with patch.object(dart, '_api_json', return_value={'status':'000'}) as api:
            result = dart.set_api_key('b' * 40)
        self.assertEqual(api.call_args.args[0], 'company.json')
        self.assertEqual(result['key_source'], 'session')
        self.assertNotIn('b' * 40, json.dumps(result))
        self.assertGreater(dart._generation, old_generation)
        self.assertEqual(dart._company_cache, {})
        with patch.object(dart, '_api_json', side_effect=dart.DartError('invalid', '010')):
            with self.assertRaises(dart.DartError):
                dart.set_api_key('c' * 40)
        self.assertEqual(dart._credentials()[0], 'b' * 40)
        with patch.object(dart, '_api_json') as api:
            with self.assertRaises(dart.DartError):
                dart.set_api_key('bad-format')
            api.assert_not_called()

    def test_network_error_never_leaks_request_url(self):
        opener = Mock()
        opener.open.side_effect = urllib.error.URLError('https://example.test/?crtfc_key=' + KEY)
        with patch.object(dart.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaises(dart.DartError) as error:
                dart._request_bytes('list.json', {}, KEY)
        self.assertNotIn(KEY, str(error.exception))
        self.assertIsNone(error.exception.__cause__)
        self.assertTrue(error.exception.__suppress_context__)
        self.assertEqual(error.exception.code, 'network')

    def test_disclosures_only_use_valid_public_links_and_matching_company(self):
        payload = {'status':'000', 'total_count':2, 'list':[
            {'corp_code':CORP, 'report_nm':'반기보고서 (2026.06)', 'rcept_no':RECEIPT, 'rcept_dt':'20260814'},
            {'corp_code':'99999999', 'report_nm':'다른 회사', 'rcept_no':RECEIPT, 'rcept_dt':'20260814'},
            {'corp_code':CORP, 'report_nm':'나쁜 링크', 'rcept_no':'javascript:bad', 'rcept_dt':'20260814'}]}
        with patch.object(dart, '_api_json', return_value=payload):
            result = dart._get_disclosures(CORP, KEY)
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['date'], '2026-08-14')
        self.assertTrue(result['items'][0]['url'].startswith('https://dart.fss.or.kr/'))

    def test_sections_fail_independently_and_failures_are_not_cached(self):
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart, '_corporations', return_value={'005930':{'corp_code':CORP, 'company_name':'삼성전자'}}), \
                patch.object(dart, '_get_disclosures', return_value={'status':'ok', 'items':[]}), \
                patch.object(dart, '_get_financials', side_effect=dart.DartError('요청 한도', '020')):
            result = dart.get_company_data('005930')
        self.assertEqual(result['disclosures']['status'], 'ok')
        self.assertEqual(result['financials']['status'], 'unavailable')
        self.assertEqual(dart._company_cache, {})
        self.assertNotIn(KEY, json.dumps(result))

    def test_cached_results_are_isolated_and_cleared_by_disconnect(self):
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart, '_corporations', return_value={'005930':{'corp_code':CORP, 'company_name':'삼성전자'}}), \
                patch.object(dart, '_get_disclosures', return_value={'status':'ok', 'items':[]}) as disclosures, \
                patch.object(dart, '_get_financials', return_value={'status':'ok', 'metrics':{}}):
            first = dart.get_company_data('005930')
            first['disclosures']['items'].append({'title':'changed'})
            second = dart.get_company_data('005930')
            self.assertEqual(second['disclosures']['items'], [])
            self.assertEqual(disclosures.call_count, 1)
        dart.clear_api_key()
        self.assertEqual(dart._company_cache, {})

    def test_exact_report_reuses_profile_and_cache_without_disclosure_requests(self):
        os.environ['DART_API_KEY'] = KEY
        def response(path, params, key):
            if path == 'company.json':
                return {'status':'000', 'acc_mt':'12'}
            self.assertEqual(path, 'fnlttSinglAcntAll.json')
            return {'status':'000', 'list':[account(bsns_year=params['bsns_year'],
                reprt_code=params['reprt_code'], fs_div=params['fs_div'])]}
        with patch.object(dart, '_corporations', return_value={'005930':{'corp_code':CORP, 'company_name':'삼성전자'}}), \
                patch.object(dart, '_api_json', side_effect=response) as api:
            first = dart.get_financial_report('005930', 2025)
            first['metrics']['revenue']['current'] = 999
            cached = dart.get_financial_report('005930', 2025)
            second = dart.get_financial_report('005930', 2024)
        self.assertEqual(cached['metrics']['revenue']['current'], 60)
        self.assertEqual(cached['fiscal_end_month'], 12)
        self.assertEqual(second['year'], 2024)
        self.assertEqual(api.call_count, 3)  # One metadata request + two exact reports.
        self.assertEqual([call.args[0] for call in api.call_args_list].count('company.json'), 1)
        self.assertTrue(dart._profile_cache)
        self.assertTrue(dart._report_cache)
        dart.clear_api_key()
        self.assertFalse(dart._profile_cache)
        self.assertFalse(dart._report_cache)

    def test_exact_report_no_data_never_switches_basis_or_period(self):
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart, '_corporations', return_value={'005930':{'corp_code':CORP, 'company_name':'삼성전자'}}), \
                patch.object(dart, '_company_profile', return_value={'fiscal_end_month':12, 'message':None}), \
                patch.object(dart, '_api_json', side_effect=dart._NoData('none', '013')) as api:
            report = dart.get_financial_report('005930', 2025, '11012', 'OFS')
        self.assertEqual(report['status'], 'empty')
        self.assertEqual(report['basis'], 'OFS')
        self.assertEqual(report['year'], 2025)
        self.assertIsNone(report['currency'])
        api.assert_called_once_with('fnlttSinglAcntAll.json',
            {'corp_code':CORP, 'bsns_year':'2025', 'reprt_code':'11012', 'fs_div':'OFS'}, KEY)

    def test_exact_report_profile_error_has_no_guessed_fiscal_month(self):
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart, '_corporations', return_value={'005930':{'corp_code':CORP, 'company_name':'삼성전자'}}), \
                patch.object(dart, '_api_json', side_effect=[dart.DartError('연결 실패', 'network'),
                    {'status':'000','list':[account(bsns_year='2025', reprt_code='11011')]}]):
            report = dart.get_financial_report('005930', 2025)
        self.assertEqual(report['status'], 'ok')
        self.assertIsNone(report['fiscal_end_month'])
        self.assertTrue(any('결산월을 확인하지 못했습니다' in note for note in report['notes']))

    def test_profile_key_or_quota_error_stops_before_financial_request(self):
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart, '_corporations', return_value={'005930':{'corp_code':CORP, 'company_name':'삼성전자'}}), \
                patch.object(dart, '_api_json', side_effect=dart.DartError('요청 제한', '020')) as api:
            with self.assertRaises(dart.DartError) as error:
                dart.get_financial_report('005930', 2025)
        self.assertEqual(error.exception.code, '020')
        api.assert_called_once_with('company.json', {'corp_code':CORP}, KEY)

    def test_profile_invalid_month_and_exact_report_validation(self):
        with patch.object(dart, '_api_json', return_value={'status':'000', 'acc_mt':'13'}):
            profile = dart._company_profile(CORP, KEY, dart._generation)
        self.assertIsNone(profile['fiscal_end_month'])
        with patch.object(dart, '_request_bytes') as network:
            for args in [('KOSPI',2025), ('005930',None), ('005930',2025,None),
                         ('005930',2025,'11011','AUTO'), ('005930',2014), ('005930',True)]:
                with self.subTest(args=args), self.assertRaises(dart.DartError):
                    dart.get_financial_report(*args)
            network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
