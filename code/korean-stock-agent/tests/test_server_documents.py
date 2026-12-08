"""Loopback integration of cited disclosure answers; external HTTP is blocked."""
from copy import deepcopy
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import call, patch
from http.server import ThreadingHTTPServer

import server
from feedback import FeedbackStore


QUESTION = '삼성전자 2025년 사업보고서에서 주요 사업과 위험요인을 근거와 함께 설명해 줘'


def document_fixture(symbol='005930', year=2025, report_code='11011', question=''):
    names = {'005930': '삼성전자', '000660': 'SK하이닉스', '0009K0': '테스트기업'}
    receipt = '20260310002820' if symbol == '005930' else '20260310002821'
    url = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + receipt
    quote = '당사는 해외 매출의 비중이 높아 환율 변동에 따른 위험에 노출되어 있습니다.'
    return {'status': 'ok', 'symbol': symbol, 'company_name': names.get(symbol, symbol),
            'year': year, 'report_code': report_code, 'report_label': server.dart.REPORTS[report_code],
            'period_label': f'{year}.12 보고서명 기준', 'receipt_no': receipt,
            'title': f'사업보고서 ({year}.12)', 'filing_date': '2026-03-10',
            'source_url': url, 'fetched_at': '2026-10-28T09:00:00+09:00',
            'message': '관련 문단을 조회했습니다.', 'notes': ['검색한 발췌만 확인합니다.'],
            'passages': [{'id': f'{symbol}-{receipt}-p00001', 'section': 'II. 사업의 내용 > 위험관리',
                          'title_path': ['II. 사업의 내용', '위험관리'], 'text': quote,
                          'kind': 'paragraph', 'source_url': url, 'receipt_no': receipt}]}


def claim_fixture(document):
    passage = document['passages'][0]
    return {'text': document['company_name'] + '는 해외 매출 비중이 높아 환율 변동 위험에 노출되어 있습니다.',
            'evidence_ids': [passage['id']],
            'quotes': [{'evidence_id': passage['id'], 'text': passage['text']}]}


class ServerDocumentTests(unittest.TestCase):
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
        directory = tempfile.TemporaryDirectory(prefix='stock-ai-document-http-')
        self.addCleanup(directory.cleanup)
        self.store = FeedbackStore(Path(directory.name) / 'feedback.sqlite3')
        self.replace(server, 'FEEDBACK', self.store)
        self.replace(server, 'local_models', return_value=['qwen2.5:7b'])
        self.model_result = {'claims': [claim_fixture(document_fixture())], 'insufficient': False}
        self.model_content = None
        self.model_failure = None
        self.verifier_result = None
        self.verifier_content = None
        self.verifier_failure = None
        self.model = self.replace(server, 'ollama_json', side_effect=self.ollama_response)
        self.replace(server.dart, '_override', None)
        environment = patch.dict(os.environ, {'DART_API_KEY': ''})
        environment.start()
        self.addCleanup(environment.stop)
        self.network = self.replace(server.urllib.request, 'urlopen',
                                    side_effect=AssertionError('External HTTP is blocked'))
        self.dart_network = self.replace(server.dart, '_request_bytes',
                                         side_effect=AssertionError('OpenDART HTTP is blocked'))
        self.prices = self.replace(server, 'get_market', side_effect=AssertionError('Unexpected price request'))
        self.company = self.replace(server.dart, 'get_company_data', side_effect=AssertionError('Unexpected financial request'))
        self.comparison = self.replace(server.financials, 'get_comparison', side_effect=AssertionError('Unexpected comparison request'))
        self.real_research_document = server.filing_documents.research_document
        self.documents = self.replace(server.filing_documents, 'research_document', side_effect=document_fixture)
        server.dart._invalidate()
        self.addCleanup(server.dart._invalidate)

    def replace(self, owner, name, *args, **kwargs):
        replacement = patch.object(owner, name, *args, **kwargs)
        result = replacement.start()
        self.addCleanup(replacement.stop)
        return result

    def ollama_response(self, path, payload=None, timeout=4):
        if path == '/api/show':
            return {'capabilities': ['completion']}
        if path != '/api/chat':
            raise AssertionError('Unexpected model endpoint ' + path)
        if 'supported_indices' in payload.get('format', {}).get('properties', {}):
            if self.verifier_failure:
                raise self.verifier_failure
            if self.verifier_content is not None:
                content = self.verifier_content
            else:
                items = json.loads(payload['messages'][1]['content'])
                verdict = self.verifier_result if self.verifier_result is not None else {
                    'supported_indices': [item['index'] for item in items]}
                content = json.dumps(verdict)
            return {'done': True, 'done_reason': 'stop', 'message': {'content': content}}
        if self.model_failure:
            raise self.model_failure
        content = self.model_content if self.model_content is not None else json.dumps(self.model_result, ensure_ascii=False)
        return {'done': True, 'done_reason': 'stop', 'message': {'content': content}}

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
        status, headers, text = self.request(*args, **kwargs)
        return status, headers, json.loads(text)

    def chat(self, question=QUESTION, **options):
        status, headers, raw = self.request('POST', '/api/chat',
            {'question': question, 'model': 'qwen2.5:7b', **options}, origin=self.origin)
        self.assertEqual(status, 200, raw)
        self.assertIn('application/x-ndjson', headers['Content-Type'])
        events = [json.loads(line) for line in raw.splitlines()]
        self.assertFalse(any(event['type'] == 'error' for event in events), events)
        self.assertEqual(events[-1]['type'], 'done', events)
        return ''.join(event['text'] for event in events if event['type'] == 'token'), events[-1], events

    def assert_no_other_sources(self):
        self.prices.assert_not_called()
        self.company.assert_not_called()
        self.comparison.assert_not_called()
        self.network.assert_not_called()
        self.dart_network.assert_not_called()

    def model_chat_calls(self):
        return [entry for entry in self.model.call_args_list if entry.args[0] == '/api/chat']

    def test_body_route_preserves_quotes_sources_and_server_owned_snapshot(self):
        answer, done, events = self.chat()
        doc = document_fixture()
        passage = doc['passages'][0]
        self.documents.assert_called_once_with('005930', question=QUESTION, year=2025, report_code='11011')
        self.assert_no_other_sources()
        self.assertEqual(len(self.model_chat_calls()), 2)
        payload = self.model_chat_calls()[0].args[1]
        self.assertFalse(payload['stream'])
        context = json.loads(payload['messages'][1]['content'])
        self.assertEqual(context['passages'][0]['id'], passage['id'])
        self.assertEqual(context['passages'][0]['text'], passage['text'])
        verifier = self.model_chat_calls()[1].args[1]
        self.assertIn('supported_indices', verifier['format']['properties'])
        verified_items = json.loads(verifier['messages'][1]['content'])
        self.assertEqual(verified_items[0]['claim'], self.model_result['claims'][0]['text'])
        self.assertEqual(verified_items[0]['quotes'][0]['text'], passage['text'])
        self.assertNotEqual(payload['messages'][0]['content'], verifier['messages'][0]['content'])
        self.assertIn(passage['text'], answer)
        self.assertIn('[1]', answer)
        self.assertEqual(done['response_kind'], 'document_analysis')
        self.assertEqual(done['document_analysis']['status'], 'ok')
        self.assertFalse(done['document_analysis']['semantic_verified'])
        self.assertEqual(done['document_analysis']['semantic_check'], 'model_checked')
        evidence = next(event for event in events if event['type'] == 'evidence')
        self.assertEqual(evidence['items'], [])
        self.assertEqual(evidence['company_items'], [])
        self.assertIsNone(evidence['comparison_data'])
        self.assertEqual(evidence['document_items'], [doc])
        source = evidence['sources'][0]
        self.assertEqual((source['number'], source['evidence_id'], source['url'], source['section'], source['text']),
                         (1, passage['id'], doc['source_url'], passage['section'], passage['text']))
        self.assertEqual(source['kind'], 'document')
        snapshot = self.store.get_answer(done['answer_id'])
        self.assertEqual(snapshot['answer'], answer)
        self.assertEqual(snapshot['document_evidence'], [doc])
        self.assertEqual(snapshot['document_analysis'], done['document_analysis'])
        self.assertEqual(snapshot['fact_catalog'], {'doc:' + passage['id']: passage['text']})

    def test_two_companies_keep_their_own_source_associations(self):
        docs = [document_fixture(), document_fixture('000660')]
        self.model_result = {'claims': [claim_fixture(doc) for doc in docs], 'insufficient': False}
        question = '삼성전자와 SK하이닉스 2025년 사업보고서 위험요인을 비교해 줘'
        answer, done, events = self.chat(question)
        self.documents.assert_has_calls([call(symbol, question=question, year=2025, report_code='11011')
                                         for symbol in ('005930', '000660')], any_order=True)
        evidence = next(event for event in events if event['type'] == 'evidence')
        self.assertEqual(len(evidence['document_items']), 2)
        self.assertEqual(len(evidence['sources']), 2)
        for doc in docs:
            passage = doc['passages'][0]
            source = next(s for s in evidence['sources'] if s['evidence_id'] == passage['id'])
            self.assertEqual(source['url'], doc['source_url'])
            index = next(i for i, item in enumerate(evidence['document_items'], 1) if item['symbol'] == doc['symbol'])
            self.assertEqual(source['number'], index)
            self.assertIn(doc['company_name'], source['title'])
            self.assertIn(passage['id'], done['document_analysis']['selected_evidence_ids'])
            self.assertIn(f'[{index}]', answer)
        self.assert_no_other_sources()

    def test_explicit_report_period_and_alphanumeric_company_are_forwarded(self):
        question = '0009K0 공시 본문에서 사업구조 설명해 줘'
        doc = document_fixture('0009K0', 2024, '11012')
        self.model_result = {'claims': [claim_fixture(doc)], 'insufficient': False}
        _, done, _ = self.chat(question, report_year=2024, report_code='11012')
        self.documents.assert_called_once_with('0009K0', question=question, year=2024, report_code='11012')
        self.assertEqual(self.store.get_answer(done['answer_id'])['request_context'],
                         {'report_year': '2024', 'report_code': '11012'})
        self.assert_no_other_sources()

    def test_one_year_and_two_company_limits_reject_before_lookup(self):
        for question in ('삼성전자 2023~2025년 공시 본문 위험요인 비교',
                         '삼성전자 최근 3년 사업보고서 주요 사업 비교',
                         '005930 000660 035420 2025년 사업보고서 주요 사업 비교'):
            with self.subTest(question=question):
                status, _, result = self.json_request('POST', '/api/chat',
                    {'question': question, 'model': 'qwen2.5:7b'})
                self.assertEqual(status, 400, result)
        self.documents.assert_not_called()
        self.model.assert_not_called()
        self.assert_no_other_sources()

    def test_missing_key_returns_insufficient_without_model_generation_or_http(self):
        self.documents.side_effect = self.real_research_document
        answer, done, events = self.chat()
        self.assertEqual(done['document_analysis']['status'], 'insufficient')
        self.assertEqual(done['document_analysis']['claims'], [])
        self.assertEqual(done['selected_fact_ids'], [])
        self.assertIsNone(done['model'])
        self.assertIn('인증키', answer)
        self.assertEqual(self.model_chat_calls(), [])
        evidence = next(event for event in events if event['type'] == 'evidence')
        self.assertEqual(evidence['document_items'][0]['status'], 'unavailable')
        self.assertEqual(evidence['sources'], [])
        self.assert_no_other_sources()

    def test_malformed_or_failed_model_uses_exact_excerpts(self):
        for malformed, failure in (('not JSON', None), (None, TimeoutError('local model timeout'))):
            with self.subTest(malformed=malformed, failure=failure):
                self.model_content, self.model_failure = malformed, failure
                answer, done, _ = self.chat()
                self.assertEqual(done['document_analysis']['status'], 'extractive')
                self.assertIn(document_fixture()['passages'][0]['text'], answer)
                self.assertIn('원문 발췌', answer)
                self.assertIsNone(done['model'])
        self.assert_no_other_sources()

    def test_invented_citation_or_quote_is_rejected_not_silently_answered(self):
        base = claim_fixture(document_fixture())
        for change in ({'evidence_ids': ['invented']},
                       {'quotes': [{'evidence_id': base['evidence_ids'][0],
                                    'text': '원문에는 없는 허위 인용문으로 근거를 만들어 낸 것입니다.'}]},
                       {'text': '삼성전자의 해외 매출액은 999999억원입니다.'}):
            with self.subTest(change=change):
                self.model_result = {'claims': [{**deepcopy(base), **change}], 'insufficient': False}
                answer, done, _ = self.chat()
                self.assertEqual(done['document_analysis']['claims'], [])
                self.assertEqual(done['document_analysis']['status'], 'extractive')
                self.assertGreater(done['document_analysis']['rejected_claim_count'], 0)
                self.assertNotIn('999999', answer)
                self.assertNotIn('허위 인용문', answer)
        self.assert_no_other_sources()

    def test_verifier_rejection_replaces_interpretation_with_exact_excerpts(self):
        self.verifier_result = {'supported_indices': []}
        answer, done, _ = self.chat()
        analysis = done['document_analysis']
        self.assertEqual(len(self.model_chat_calls()), 2)
        self.assertEqual(analysis['status'], 'extractive')
        self.assertEqual(analysis['semantic_check'], 'model_checked')
        self.assertFalse(analysis['semantic_verified'])
        self.assertEqual(analysis['claims'], [])
        self.assertEqual(analysis['rejected_claim_count'], 1)
        self.assertIn(document_fixture()['passages'][0]['text'], answer)
        self.assertNotIn(self.model_result['claims'][0]['text'], answer)
        self.assert_no_other_sources()

    def test_malformed_or_timed_out_verifier_never_releases_unchecked_interpretation(self):
        for content, failure in (('not JSON', None), ('{"supported_indices":[99]}', None),
                                 ('{"supported_indices":[true]}', None),
                                 (None, TimeoutError('local verifier timeout'))):
            with self.subTest(content=content, failure=failure):
                self.verifier_content, self.verifier_failure = content, failure
                self.model.reset_mock()
                answer, done, _ = self.chat()
                self.assertEqual(len(self.model_chat_calls()), 2)
                self.assertEqual(done['document_analysis']['status'], 'extractive')
                self.assertEqual(done['document_analysis']['semantic_check'], 'unavailable')
                self.assertFalse(done['document_analysis']['semantic_verified'])
                self.assertEqual(done['document_analysis']['claims'], [])
                self.assertIsNone(done['model'])
                self.assertIn(document_fixture()['passages'][0]['text'], answer)
                self.assertNotIn(self.model_result['claims'][0]['text'], answer)
        self.assert_no_other_sources()

    def test_verifier_accepts_only_supported_subset_and_keeps_source_association(self):
        docs = [document_fixture(), document_fixture('000660')]
        self.model_result = {'claims': [claim_fixture(doc) for doc in docs], 'insufficient': False}
        self.verifier_result = {'supported_indices': [1]}
        answer, done, events = self.chat('삼성전자와 SK하이닉스 2025년 사업보고서 위험요인을 비교해 줘')
        analysis = done['document_analysis']
        self.assertEqual(analysis['status'], 'ok')
        self.assertFalse(analysis['semantic_verified'])
        self.assertEqual(analysis['semantic_check'], 'model_checked')
        self.assertEqual(analysis['rejected_claim_count'], 1)
        self.assertEqual([claim['text'] for claim in analysis['claims']], [self.model_result['claims'][1]['text']])
        self.assertNotIn(self.model_result['claims'][0]['text'], answer)
        source = next(source for event in events if event['type'] == 'evidence'
                      for source in event['sources'] if source['evidence_id'] == docs[1]['passages'][0]['id'])
        self.assertIn(f"[{source['number']}]", answer)
        self.assertEqual(analysis['selected_evidence_ids'], [docs[1]['passages'][0]['id']])
        self.assert_no_other_sources()

    def test_missing_second_company_is_visible_without_cross_company_claim(self):
        missing = {'status': 'empty', 'symbol': '000660', 'company_name': 'SK하이닉스',
                   'message': '선택한 사업연도의 보고서가 없습니다.', 'passages': []}
        self.documents.side_effect = lambda symbol, **options: document_fixture(symbol, **options) if symbol == '005930' else deepcopy(missing)
        answer, done, _ = self.chat('삼성전자와 SK하이닉스 2025년 주요 사업을 공시 본문에서 비교해 줘')
        self.assertIn('SK하이닉스: 선택한 사업연도의 보고서가 없습니다.', answer)
        self.assertTrue(all(not identifier.startswith('000660') for identifier in done['document_analysis']['selected_evidence_ids']))
        self.assert_no_other_sources()

    def test_document_feedback_saves_and_exports_but_rejects_approval(self):
        answer, done, _ = self.chat()
        status, _, record = self.json_request('POST', '/api/feedback', {
            'answer_id': done['answer_id'], 'corrected_answer': '위험 가능성과 실제 발생을 구분해 주세요.',
            'reason': '원문은 가능성을 말합니다.', 'category': 'factual',
            'snapshot': {'answer': 'client forged answer'}})
        self.assertEqual(status, 200, record)
        self.assertEqual(record['snapshot']['answer'], answer)
        self.assertEqual(record['snapshot']['document_analysis'], done['document_analysis'])
        self.assertEqual(record['snapshot']['document_evidence'], [document_fixture()])
        status, _, rejected = self.json_request('POST', '/api/feedback/review', {
            'record_id': record['id'], 'status': 'approved',
            'preferred_fact_ids': done['selected_fact_ids'], 'mode': 'analysis'})
        self.assertEqual(status, 400, rejected)
        self.assertIn('자동 재사용', rejected['error'])
        self.assertEqual(self.store.approved_count(), 0)
        status, _, raw = self.request('GET', '/api/feedback/export')
        self.assertEqual(status, 200)
        exported = json.loads(raw.strip())
        self.assertEqual(exported['snapshot']['document_analysis'], done['document_analysis'])
        self.assertEqual(exported['snapshot']['document_evidence'], [document_fixture()])
        self.assert_no_other_sources()

    def test_document_chat_rejects_missing_token_foreign_origin_and_host(self):
        for options in ({'token': False}, {'token': 'wrong'}, {'origin': 'https://foreign.example'}, {'host': 'foreign.example'}):
            with self.subTest(options=options):
                status, _, _ = self.json_request('POST', '/api/chat',
                    {'question': QUESTION, 'model': 'qwen2.5:7b'}, **options)
                self.assertEqual(status, 403)
        self.documents.assert_not_called()
        self.model.assert_not_called()
        self.assert_no_other_sources()

    def test_index_question_does_not_substitute_a_company_report(self):
        answer, done, _ = self.chat('코스피 2025년 공시 본문의 주요 사업을 설명해 줘')
        self.assertEqual(done['response_kind'], 'clarify')
        self.assertEqual(done['document_analysis']['status'], 'insufficient')
        self.assertIsNone(done['answer_id'])
        self.assertIn('개별 회사', answer)
        self.documents.assert_not_called()
        self.assertEqual(self.model_chat_calls(), [])
        self.assert_no_other_sources()


if __name__ == '__main__':
    unittest.main()
