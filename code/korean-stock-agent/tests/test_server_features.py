"""HTTP integration for company evidence and correction records.

The HTTP server binds only loopback. External APIs and Ollama are mocked;
each test stores corrections in its own temporary SQLite database.
"""
import http.client
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import server
from feedback import FeedbackStore


SYNTHETIC_KEY = 'a' * 40
PUBLIC_URL = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260814000123'


def company_fixture():
    return {
        'symbol':'005930', 'company_name':'삼성전자', 'corp_code':'00126380',
        'fetched_at':'2026-10-28T09:00:00+09:00', 'source':'금융감독원 OpenDART',
        'disclosures':{'status':'ok', 'period_start':'2026-07-30', 'period_end':'2026-10-28',
            'items':[{'title':'반기보고서 (2026.06)', 'date':'2026-08-14',
                      'receipt':'20260814000123', 'url':PUBLIC_URL}]},
        'financials':{'status':'ok', 'year':2026, 'report_code':'11012',
            'report_label':'반기보고서', 'basis':'CFS', 'basis_label':'연결재무제표',
            'currency':'KRW', 'period_label':'2026사업연도 반기 누적',
            'source_url':PUBLIC_URL, 'selection':'latest_available_checked', 'notes':[],
            'metrics':{'revenue':{'label':'매출액', 'current':42000000000000,
                'current_text':'42000000000000', 'previous':40000000000000,
                'previous_text':'40000000000000', 'currency':'KRW',
                'period_label':'2026사업연도 반기 누적', 'comparison_label':'전년 동기 누적',
                'source_url':PUBLIC_URL}}}}


class ServerFeatureTests(unittest.TestCase):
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
        self.directory = tempfile.TemporaryDirectory(prefix='stock-ai-server-tests-')
        self.addCleanup(self.directory.cleanup)
        self.store = FeedbackStore(Path(self.directory.name) / 'feedback.sqlite3')
        for replacement in (
            patch.object(server, 'FEEDBACK', self.store),
            patch.object(server, 'local_models', return_value=['qwen2.5:7b']),
            patch.object(server, 'ollama_json', return_value={'capabilities':['completion']}),
            patch.object(server.dart, '_override', None),
            patch.dict(os.environ, {'DART_API_KEY':''}),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        server.dart._invalidate()
        self.addCleanup(server.dart._invalidate)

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

    def remember(self):
        snapshot = {'question':'삼성전자 반기 매출은?', 'answer':'서버가 확정한 원래 답변',
                    'model':'qwen2.5:7b', 'symbols':['005930'],
                    'selection':{'mode':'analysis', 'fact_ids':['005930:financial_revenue']},
                    'sources':[{'url':PUBLIC_URL, 'title':'반기보고서'}],
                    'company_evidence':[company_fixture()], 'price_evidence':[],
                    'fact_catalog':{'005930:financial_revenue':'검증된 매출 근거'}}
        return self.store.remember_answer(snapshot), snapshot

    def test_dart_key_set_clear_status_and_invalid_input(self):
        status, _, payload = self.json_request('GET', '/api/status')
        self.assertEqual(status, 200)
        self.assertFalse(payload['dart']['configured'])
        self.assertIn('opendart.fss.or.kr', payload['dart']['issuance_url'])
        # A synthetic key is validated only against this mock, never OpenDART.
        with patch.object(server.dart, '_api_json', return_value={'status':'000'}) as api:
            status, _, payload = self.json_request('POST', '/api/dart-key', {'api_key':SYNTHETIC_KEY})
            self.assertEqual(status, 200)
            self.assertTrue(payload['configured'])
            self.assertEqual(payload['key_source'], 'session')
            api.assert_called_once()
        self.assertNotIn(SYNTHETIC_KEY, json.dumps(payload))
        status, _, payload = self.json_request('GET', '/api/status')
        self.assertTrue(payload['dart']['configured'])
        self.assertNotIn(SYNTHETIC_KEY, json.dumps(payload))
        with patch.object(server.dart, '_api_json') as api:
            status, _, payload = self.json_request('POST', '/api/dart-key', {'api_key':'invalid'})
            self.assertEqual(status, 400)
            api.assert_not_called()
        self.assertTrue(server.dart.status()['configured'])
        status, _, payload = self.json_request('POST', '/api/dart-key', {'clear':True})
        self.assertEqual(status, 200)
        self.assertFalse(payload['configured'])

    def test_dart_key_changes_require_session_token_and_same_origin(self):
        for options in ({'token':False}, {'token':'wrong'}, {'origin':'https://foreign.example'}):
            with self.subTest(options=options), patch.object(server.dart, 'set_api_key') as setter:
                status, _, _ = self.json_request('POST', '/api/dart-key',
                                                {'api_key':SYNTHETIC_KEY}, **options)
                self.assertEqual(status, 403)
                setter.assert_not_called()

    def test_company_without_key_reports_unavailable_and_makes_no_api_call(self):
        with patch.object(server.dart, '_request_bytes') as api:
            status, _, payload = self.json_request('GET', '/api/company?symbol=005930')
        self.assertEqual(status, 200)
        self.assertEqual(payload['symbol'], '005930')
        self.assertEqual(payload['financials']['status'], 'unavailable')
        self.assertEqual(payload['disclosures']['status'], 'unavailable')
        self.assertEqual(payload['financials']['metrics'], {})
        self.assertIn('인증키', payload['financials']['message'])
        api.assert_not_called()

    def test_feedback_list_and_export_require_token_origin_and_valid_host(self):
        for path in ('/api/feedback', '/api/feedback/export'):
            for options in ({'token':False}, {'token':'wrong'},
                            {'origin':'https://foreign.example'}, {'host':'foreign.example'}):
                with self.subTest(path=path, options=options):
                    status, _, _ = self.request('GET', path, **options)
                    self.assertEqual(status, 403)
            status, _, _ = self.request('GET', path, origin=self.origin)
            self.assertEqual(status, 200)

    def test_correction_uses_server_snapshot_and_lists_exports_saved_record(self):
        answer_id, snapshot = self.remember()
        malicious_snapshot = {'question':'바꾼 질문', 'answer':'클라이언트가 위조한 답변',
                              'sources':[{'url':'https://foreign.example/fake'}]}
        status, _, saved = self.json_request('POST', '/api/feedback', {
            'answer_id':answer_id, 'corrected_answer':'누적 금액으로 읽어야 합니다.',
            'reason':'분기 단독과 혼동', 'category':'factual', 'snapshot':malicious_snapshot,
            'question':'바꾼 질문', 'answer':'바꾼 답변', 'api_key':SYNTHETIC_KEY})
        self.assertEqual(status, 200)
        self.assertEqual(saved['snapshot'], snapshot)
        self.assertEqual(saved['answer_id'], answer_id)
        self.assertEqual(saved['review_status'], 'unreviewed')
        self.assertEqual(saved['training_status'], 'not_trained')
        status, headers, listing = self.json_request('GET', '/api/feedback')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(listing['total'], 1)
        self.assertEqual(listing['items'][0]['id'], saved['id'])
        self.assertEqual(listing['items'][0]['snapshot'], snapshot)
        status, headers, exported = self.request('GET', '/api/feedback/export')
        self.assertEqual(status, 200)
        self.assertIn('application/x-ndjson', headers['Content-Type'])
        self.assertIn('attachment;', headers['Content-Disposition'])
        self.assertEqual([json.loads(line) for line in exported.splitlines()], [saved])
        self.assertNotIn(SYNTHETIC_KEY, exported)
        self.assertNotIn('foreign.example', exported)
        status, _, app_status = self.json_request('GET', '/api/status')
        self.assertEqual(app_status['feedback_count'], 1)

    def test_feedback_mutation_rejects_bad_session_and_unknown_answer(self):
        answer_id, _ = self.remember()
        payload = {'answer_id':answer_id, 'corrected_answer':'수정 답변'}
        for options in ({'token':False}, {'origin':'https://foreign.example'}):
            with self.subTest(options=options):
                status, _, _ = self.json_request('POST', '/api/feedback', payload, **options)
                self.assertEqual(status, 403)
        self.assertEqual(self.store.list_feedback()['total'], 0)
        status, _, _ = self.json_request('POST', '/api/feedback',
            {'answer_id':str(uuid.uuid4()), 'corrected_answer':'존재하지 않는 답변 수정'})
        self.assertEqual(status, 404)
        status, _, _ = self.json_request('POST', '/api/feedback',
            {'answer_id':answer_id, 'corrected_answer':''})
        self.assertEqual(status, 400)

    def test_company_only_chat_uses_dart_and_ollama_selection_without_prices(self):
        evidence = company_fixture()
        selection = {'mode':'analysis', 'fact_ids':['005930:financial_revenue', '005930:filing_1']}
        stream = (json.dumps({'message':{'content':json.dumps(selection)}}) + '\n' +
                  json.dumps({'done':True, 'done_reason':'stop'}) + '\n').encode('utf-8')
        with patch.object(server, 'get_market', side_effect=AssertionError('Price API must not run')) as prices, \
                patch.object(server.dart, 'get_company_data', return_value=evidence) as company, \
                patch.object(server.urllib.request, 'urlopen', return_value=io.BytesIO(stream)) as ollama:
            status, headers, raw = self.request('POST', '/api/chat',
                {'question':'삼성전자 매출과 최근 공시 알려줘', 'model':'qwen2.5:7b'})
        self.assertEqual(status, 200)
        self.assertIn('application/x-ndjson', headers['Content-Type'])
        events = [json.loads(line) for line in raw.splitlines()]
        self.assertFalse(any(event['type']=='error' for event in events), events)
        self.assertEqual(events[-1]['type'], 'done')
        done = events[-1]
        uuid.UUID(done['answer_id'])
        self.assertEqual(done['response_kind'], 'analysis')
        self.assertEqual(done['selected_fact_ids'], selection['fact_ids'])
        prices.assert_not_called()
        company.assert_called_once_with('005930', None, None)
        ollama.assert_called_once()
        request = ollama.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:11434/api/chat')
        model_payload = json.loads(request.data)
        self.assertIn('005930:financial_revenue', model_payload['messages'][-1]['content'])
        answer = ''.join(event['text'] for event in events if event['type']=='token')
        self.assertIn('42,000,000,000,000원', answer)
        self.assertIn('전년 동기 누적', answer)
        self.assertIn('반기보고서 (2026.06)', answer)
        stored = self.store.get_answer(done['answer_id'])
        self.assertEqual(stored['answer'], answer)
        self.assertEqual(stored['company_evidence'], [evidence])
        self.assertEqual(stored['price_evidence'], [])
        self.assertTrue(stored['sources'])
        # Creating an answer ID does not persist an ordinary conversation.
        self.assertEqual(self.store.list_feedback()['total'], 0)


if __name__ == '__main__':
    unittest.main()
