"""Loopback HTTP tests for reviewed selectors and financial comparisons.

All answer records use a temporary SQLite database. Every external network
boundary is blocked unless a test supplies a local in-memory mock response.
"""
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.parse
import uuid
from datetime import datetime
from http.server import ThreadingHTTPServer

import server
from feedback import FeedbackStore


QUESTION = '삼성전자 2025년 매출 알려줘'
COMPARISON_QUESTION = '삼성전자와 SK하이닉스 2023~2025년 매출 비교해줘'
OLD_CORRECTION = '오래된 수정 문장: 매출은 999,999,999원이어야 합니다.'
PUBLIC_URL = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260316000123'


def company_fixture(revenue=1234567, profit=76543):
    metrics = {}
    for key, label, amount in [('revenue', '매출액', revenue), ('operating_profit', '영업이익', profit)]:
        metrics[key] = {'label': label, 'current': amount, 'previous': None, 'currency': 'KRW',
                        'period_label': '2025사업연도 연간', 'source_url': PUBLIC_URL}
    return {'symbol': '005930', 'company_name': '삼성전자', 'corp_code': '00126380',
            'source': '금융감독원 OpenDART', 'fetched_at': '2026-10-28T09:00:00+09:00',
            'disclosures': {'status': 'ok', 'period_start': '2026-07-30',
                            'period_end': '2026-10-28', 'items': []},
            'financials': {'status': 'ok', 'year': 2025, 'report_code': '11011',
                           'report_label': '사업보고서', 'basis': 'CFS', 'basis_label': '연결재무제표',
                           'currency': 'KRW', 'period_label': '2025사업연도 연간',
                           'source_url': PUBLIC_URL, 'selection': 'explicit', 'notes': [], 'metrics': metrics}}


def comparison_fixture():
    companies = []
    for symbol, name, multiplier in [('005930', '삼성전자', 100), ('000660', 'SK하이닉스', 50)]:
        periods = []
        for year in (2023, 2024, 2025):
            revenue = (year - 2020) * multiplier
            periods.append({'year': year, 'status': 'ok', 'basis': 'CFS', 'report_code': '11011',
                            'currency': 'KRW', 'period_label': f'{year}사업연도 연간',
                            'source_url': f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={year}0316000123',
                            'metrics': {'revenue': {'current': revenue, 'currency': 'KRW'},
                                        'operating_profit': {'current': revenue // 10, 'currency': 'KRW'}},
                            'ratios': {'operating_margin_pct': 10}, 'growth': {}, 'notes': []})
        companies.append({'symbol': symbol, 'company_name': name, 'fiscal_end_month': 12, 'periods': periods})
    return {'years': [2023, 2024, 2025], 'report_code': '11011', 'report_label': '사업보고서',
            'basis': 'CFS', 'basis_label': '연결재무제표', 'companies': companies, 'notes': [],
            'fetched_at': '2026-10-28T09:00:00+09:00'}


class ServerLearningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.worker = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.worker.start()
        cls.origin = f'http://127.0.0.1:{cls.http.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.worker.join(timeout=5)

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='stock-ai-learning-http-')
        self.addCleanup(directory.cleanup)
        self.store = FeedbackStore(Path(directory.name) / 'feedback.sqlite3')
        self.replace(server, 'FEEDBACK', self.store)
        self.replace(server, 'local_models', return_value=['qwen2.5:7b'])
        self.replace(server, 'ollama_json', return_value={'capabilities': ['completion']})
        self.replace(server.dart, '_override', None)
        environment = patch.dict(os.environ, {'DART_API_KEY': ''})
        environment.start()
        self.addCleanup(environment.stop)
        self.model_chat = self.replace(server.urllib.request, 'urlopen',
                                       side_effect=AssertionError('External HTTP is blocked in tests'))
        self.dart_network = self.replace(server.dart, '_request_bytes',
                                         side_effect=AssertionError('OpenDART HTTP is blocked in tests'))
        self.prices = self.replace(server, 'get_market',
                                   side_effect=AssertionError('Price lookup must not run for financial questions'))
        self.company = self.replace(server.dart, 'get_company_data',
                                    side_effect=AssertionError('Unexpected single-company fetch'))
        server.dart._invalidate()
        self.addCleanup(server.dart._invalidate)

    def replace(self, owner, name, *args, **kwargs):
        replacement = patch.object(owner, name, *args, **kwargs)
        result = replacement.start()
        self.addCleanup(replacement.stop)
        return result

    def request(self, method, path, payload=None, token=True, origin=None, host=None):
        if path == '/api/chat' and isinstance(payload,dict):
            payload = {**payload, 'protocol':'facts-v1'}
        headers = {}
        if token is True:
            headers['X-Session-Token'] = server.TOKEN
        elif isinstance(token, str):
            headers['X-Session-Token'] = token
        if origin is not None:
            headers['Origin'] = origin
        if host is not None:
            headers['Host'] = host
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        connection = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode('utf-8')
        finally:
            connection.close()

    def json_request(self, *args, **kwargs):
        status, headers, raw = self.request(*args, **kwargs)
        return status, headers, json.loads(raw)

    def model_selects(self, ids):
        selection = {'mode': 'analysis', 'fact_ids': ids}
        stream = (json.dumps({'message': {'content': json.dumps(selection)}}) + '\n' +
                  json.dumps({'done': True, 'done_reason': 'stop'}) + '\n').encode('utf-8')
        self.model_chat.side_effect = lambda *args, **kwargs: io.BytesIO(stream)

    def current_company(self, revenue=1234567, profit=76543):
        self.company.side_effect = None
        self.company.return_value = company_fixture(revenue, profit)

    def chat(self, question=QUESTION, **options):
        status, headers, raw = self.request('POST', '/api/chat',
            {'question': question, 'model': 'qwen2.5:7b', **options})
        self.assertEqual(status, 200, raw)
        self.assertIn('application/x-ndjson', headers['Content-Type'])
        events = [json.loads(line) for line in raw.splitlines()]
        self.assertFalse(any(event['type'] == 'error' for event in events), events)
        self.assertEqual(events[-1]['type'], 'done', events)
        answer = ''.join(event['text'] for event in events if event['type'] == 'token')
        return answer, events[-1], events

    def correction(self, request_context=None):
        old_company = company_fixture(revenue=888888888, profit=777777777)
        facts, sources = server.build_research_catalog([], [old_company])
        snapshot = {'question': QUESTION, 'answer': '과거 답변 888,888,888원', 'model': 'qwen2.5:7b',
                    'symbols': ['005930'], 'selection': {'mode': 'analysis', 'fact_ids': ['005930:financial_revenue']},
                    'fact_catalog': facts, 'sources': sources, 'company_evidence': [old_company],
                    'price_evidence': [], 'request_context': request_context or {}}
        answer_id = self.store.remember_answer(snapshot)
        status, _, record = self.json_request('POST', '/api/feedback',
            {'answer_id': answer_id, 'corrected_answer': OLD_CORRECTION, 'reason': '매출 근거 선택', 'category': 'missing'})
        self.assertEqual(status, 200, record)
        return record

    def review(self, record, status='approved'):
        code, _, result = self.json_request('POST', '/api/feedback/review',
            {'record_id': record['id'], 'status': status,
             'preferred_fact_ids': ['005930:financial_revenue'], 'mode': 'analysis'}, origin=self.origin)
        self.assertEqual(code, 200, result)
        return result

    def test_unreviewed_correction_does_not_override_model_selection(self):
        self.correction()
        self.current_company()
        self.model_selects(['005930:financial_operating_profit'])
        answer, done, _ = self.chat()
        self.model_chat.assert_called_once()
        self.assertEqual(done['selected_fact_ids'], ['005930:financial_operating_profit'])
        self.assertEqual(done['applied_corrections'], [])
        self.assertIsNone(done['correction_mode'])
        self.assertIn('76,543원', answer)
        self.assertNotIn(OLD_CORRECTION, answer)

    def test_approved_selection_uses_current_amounts_without_ollama_and_is_snapshotted(self):
        record = self.review(self.correction())
        for current_amount in (1234567, 2345678):
            with self.subTest(current_amount=current_amount):
                self.current_company(revenue=current_amount)
                answer, done, _ = self.chat()
                self.assertIn(f'{current_amount:,}원', answer)
                self.assertNotIn('888,888,888', answer)
                self.assertNotIn('999,999,999', answer)
                self.assertNotIn('오래된 수정 문장', answer)
                self.assertEqual(done['selected_fact_ids'], ['005930:financial_revenue'])
                self.assertEqual(done['correction_mode'], 'approved_selection')
                self.assertIsNone(done['model'])
                self.assertEqual([entry['id'] for entry in done['applied_corrections']], [record['id']])
                self.assertEqual(set(done['applied_corrections'][0]), {'id', 'question', 'reviewed_at'})
                snapshot = self.store.get_answer(done['answer_id'])
                self.assertEqual(snapshot['answer'], answer)
                self.assertEqual(snapshot['applied_corrections'], done['applied_corrections'])
                self.assertEqual(snapshot['correction_mode'], 'approved_selection')
                self.assertEqual(snapshot['selection']['fact_ids'], done['selected_fact_ids'])
                self.assertEqual(snapshot['company_evidence'][0]['financials']['metrics']['revenue']['current'], current_amount)
        self.model_chat.assert_not_called()
        self.prices.assert_not_called()
        self.dart_network.assert_not_called()

    def test_revocation_rejection_and_edit_each_restore_model_selection(self):
        record = self.correction()
        self.current_company()
        self.model_selects(['005930:financial_operating_profit'])
        for transition in ('unreviewed', 'rejected', 'edit'):
            with self.subTest(transition=transition):
                self.review(record)
                if transition == 'edit':
                    status, _, changed = self.json_request('POST', '/api/feedback', {
                        'answer_id': record['answer_id'], 'corrected_answer': '검토 이후 수정된 내용',
                        'reason': '변경', 'category': 'factual'})
                    self.assertEqual(status, 200)
                    self.assertEqual(changed['review_status'], 'unreviewed')
                else:
                    self.review(record, transition)
                self.model_chat.reset_mock()
                _, done, _ = self.chat()
                self.model_chat.assert_called_once()
                self.assertEqual(done['applied_corrections'], [])
                self.assertEqual(done['selected_fact_ids'], ['005930:financial_operating_profit'])
                self.assertIsNone(done['correction_mode'])

    def test_explicit_request_options_prevent_reusing_an_incompatible_approval(self):
        self.review(self.correction(request_context={'report_year': '2025', 'report_code': '11011'}))
        self.current_company()
        self.model_selects(['005930:financial_operating_profit'])
        _, matching, _ = self.chat(report_year=2025, report_code='11011')
        self.assertEqual(matching['correction_mode'], 'approved_selection')
        self.model_chat.assert_not_called()
        snapshot = self.store.get_answer(matching['answer_id'])
        self.assertEqual(snapshot['request_context'], {'report_year': '2025', 'report_code': '11011'})
        _, incompatible, _ = self.chat(report_year=2024, report_code='11011')
        self.assertEqual(incompatible['applied_corrections'], [])
        self.model_chat.assert_called_once()
        _, implicit, _ = self.chat()
        self.assertEqual(implicit['applied_corrections'], [])
        self.assertEqual(self.model_chat.call_count, 2)

    def test_alphanumeric_company_code_reaches_model_without_feedback_matching_error(self):
        company = company_fixture()
        company['symbol'] = '0009K0'
        company['company_name'] = '테스트 회사'
        self.company.side_effect = None
        self.company.return_value = company
        self.model_selects(['0009K0:financial_revenue'])
        answer, done, _ = self.chat('0009K0 2025년 매출 알려줘')
        self.assertIn('1,234,567원', answer)
        self.assertEqual(done['applied_corrections'], [])
        self.model_chat.assert_called_once()
        self.company.assert_called_once_with('0009K0', 2025, '11011')

    def test_review_endpoint_rejects_bad_session_origin_host_and_record_or_selection(self):
        record = self.correction()
        payload = {'record_id': record['id'], 'status': 'approved',
                   'preferred_fact_ids': ['005930:financial_revenue'], 'mode': 'analysis'}
        for options in ({'token': False}, {'token': 'wrong'}, {'origin': 'https://foreign.example'}, {'host': 'foreign.example'}):
            with self.subTest(options=options):
                status, _, _ = self.json_request('POST', '/api/feedback/review', payload, **options)
                self.assertEqual(status, 403)
        for changed, expected in [({'record_id': 'bad'}, 400), ({'record_id': str(uuid.uuid4())}, 404),
                                  ({'status': 'automatic'}, 400), ({'preferred_fact_ids': ['unknown']}, 400),
                                  ({'mode': 'concept'}, 400), ({'preferred_fact_ids': []}, 400)]:
            with self.subTest(changed=changed):
                status, _, _ = self.json_request('POST', '/api/feedback/review', {**payload, **changed})
                self.assertEqual(status, expected)
        self.assertEqual(self.store.approved_count(), 0)
        self.assertEqual(self.store.list_feedback()['items'][0]['review_status'], 'unreviewed')
        approved = self.review(record)
        status, _, filtered = self.json_request('GET', '/api/feedback?review_status=approved')
        self.assertEqual(status, 200)
        self.assertEqual(filtered['items'], [approved])
        status, _, app_status = self.json_request('GET', '/api/status')
        self.assertEqual(app_status['feedback_approved_count'], 1)

    def test_financials_endpoint_authentication_and_forwarding(self):
        path = '/api/financials?symbols=005930,000660&start_year=2023&end_year=2025&report_code=11012&basis=OFS'
        with patch.object(server.financials, 'get_comparison', return_value=comparison_fixture()) as compare:
            for options in ({'token': False}, {'token': 'wrong'}, {'origin': 'https://foreign.example'}, {'host': 'foreign.example'}):
                with self.subTest(options=options):
                    status, _, _ = self.json_request('GET', path, **options)
                    self.assertEqual(status, 403)
            compare.assert_not_called()
            status, headers, payload = self.json_request('GET', path, origin=self.origin)
            self.assertEqual(status, 200)
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(payload, comparison_fixture())
            compare.assert_called_once_with(['005930', '000660'], start_year=2023, end_year=2025,
                                            report_code='11012', basis='OFS')

    def test_financials_invalid_parameters_are_rejected_before_report_requests(self):
        future = datetime.now(server.KST).year + 1
        base = {'symbols': '005930', 'start_year': '2023', 'end_year': '2025', 'report_code': '11011', 'basis': 'CFS'}
        invalid = [{'symbols': ''}, {'symbols': '005930,000660,035420,005380'},
                   {'symbols': '005930,005930'}, {'symbols': 'KOSPI'}, {'symbols': 'invalid'},
                   {'start_year': '2014'}, {'start_year': '2025', 'end_year': '2024'},
                   {'start_year': '2020', 'end_year': '2025'}, {'end_year': str(future)},
                   {'start_year': '2023.5'}, {'end_year': ''}, {'report_code': 'invalid'}, {'basis': 'AUTO'}]
        with patch.object(server.dart, 'get_financial_report', side_effect=AssertionError('Validation must precede lookup')) as report:
            for changed in invalid:
                with self.subTest(changed=changed):
                    path = '/api/financials?' + urllib.parse.urlencode({**base, **changed})
                    status, _, payload = self.json_request('GET', path)
                    self.assertEqual(status, 400, payload)
                    self.assertIn('error', payload)
            report.assert_not_called()
        self.dart_network.assert_not_called()

    def test_comparison_chat_uses_comparison_service_without_price_or_single_report_fetch(self):
        comparison = comparison_fixture()
        ids = ['005930:history_revenue', '000660:history_revenue', 'comparison:revenue']
        self.model_selects(ids)
        with patch.object(server.financials, 'get_comparison', return_value=comparison) as compare:
            answer, done, events = self.chat(COMPARISON_QUESTION)
        compare.assert_called_once()
        self.assertEqual(set(compare.call_args.args[0]), {'005930', '000660'})
        self.assertEqual(compare.call_args.kwargs, {'start_year': 2023, 'end_year': 2025,
                                                   'report_code': '11011', 'basis': 'CFS'})
        self.company.assert_not_called()
        self.prices.assert_not_called()
        self.dart_network.assert_not_called()
        self.model_chat.assert_called_once()
        self.assertEqual(done['selected_fact_ids'], ids)
        self.assertIn('삼성전자', answer)
        self.assertIn('SK하이닉스', answer)
        self.assertIn('500원', answer)
        self.assertIn('250원', answer)
        evidence = next(event for event in events if event['type'] == 'evidence')
        self.assertEqual(evidence['comparison_data'], comparison)
        self.assertEqual(evidence['company_items'], [])
        self.assertEqual(evidence['items'], [])
        snapshot = self.store.get_answer(done['answer_id'])
        self.assertEqual(snapshot['comparison_evidence'], comparison)
        self.assertTrue(snapshot['sources'])

    def test_comparison_chat_rejects_more_than_three_companies_before_fetch(self):
        with patch.object(server.financials, 'get_comparison') as compare:
            status, _, result = self.json_request('POST', '/api/chat', {
                'question': '005930 000660 035420 005380 매출 비교해줘', 'model': 'qwen2.5:7b'})
        self.assertEqual(status, 400)
        self.assertIn('3개', result['error'])
        compare.assert_not_called()
        self.company.assert_not_called()
        self.prices.assert_not_called()
        self.model_chat.assert_not_called()

    def test_missing_credentials_comparison_is_informative_without_fabricated_amounts(self):
        answer, done, events = self.chat(COMPARISON_QUESTION)
        self.assertEqual(done['response_kind'], 'connection_notice')
        self.assertEqual(done['applied_corrections'], [])
        self.assertIsNone(done['model'])
        self.assertIn('인증키', answer)
        self.assertNotRegex(answer, r'\d[\d,]*(?:\.\d+)?원')
        self.assertNotIn('0.00%', answer)
        self.model_chat.assert_not_called()
        self.dart_network.assert_not_called()
        self.company.assert_not_called()
        self.prices.assert_not_called()
        evidence = next(event for event in events if event['type'] == 'evidence')
        self.assertEqual(len(evidence['comparison_data']['companies']), 2)
        for company in evidence['comparison_data']['companies']:
            for period in company['periods']:
                self.assertEqual(period['status'], 'unavailable')
                self.assertEqual(period['metrics'], {})
                self.assertIn('인증키', period['message'])
        snapshot = self.store.get_answer(done['answer_id'])
        for key, fact in snapshot['fact_catalog'].items():
            if key.endswith('history_revenue'):
                self.assertIn('자료 없음', fact)
                self.assertNotRegex(fact, r'\d[\d,]*(?:\.\d+)?원')


if __name__ == '__main__':
    unittest.main()
