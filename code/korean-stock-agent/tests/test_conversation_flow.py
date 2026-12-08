"""Intent and conversation regressions; no real model or provider is contacted.

The HTTP checks deliberately make the model select too few price facts. They
exercise the user-visible answer contract rather than trusting model compliance.
"""
from copy import deepcopy
import http.client
from http.server import ThreadingHTTPServer
import io
import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import server
from analyst import build_catalog, render_selection, required_price_facts
from conversation import is_data_guidance
from market import compute_metrics, SYMBOLS


MODEL = 'qwen2.5:7b'
FIRST_QUESTION = '삼성전자최근추세와주의할점'
FOLLOW_UP = '매수 매도 판단하기 위해 어떤 데이터 추가필요?'
HISTORY = [
    {'role': 'user', 'content': FIRST_QUESTION},
    {'role': 'assistant', 'content': '삼성전자의 확정 일봉 추세와 변동성, 최대 낙폭을 확인했습니다.'},
]


def price_fixture(symbol='005930', short=False):
    rows = ([{'close': 100 + day, 'volume': 100 + day} for day in range(8)] if short
            else [{'close': 120, 'volume': 100} for _ in range(69)] + [{'close': 100, 'volume': 79}])
    return {'symbol': symbol, 'name': SYMBOLS.get(symbol, symbol),
            'as_of': '2026-10-27', 'stale_days': 1, 'unit': '원',
            'source_url': 'https://finance.naver.com/item/main.naver?code=' + symbol,
            'metrics': compute_metrics(rows)}


def company_fixture():
    url = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260316000123'
    return {'symbol': '005930', 'company_name': '삼성전자', 'source': '금융감독원 OpenDART',
            'disclosures': {'status': 'empty', 'items': [], 'message': '조회된 공시 없음'},
            'financials': {'status': 'ok', 'year': 2025, 'report_code': '11011',
                           'report_label': '사업보고서', 'basis': 'CFS', 'basis_label': '연결재무제표',
                           'currency': 'KRW', 'period_label': '2025사업연도 연간',
                           'source_url': url, 'metrics': {
                               'revenue': {'label': '매출액', 'current': 123456789,
                                           'previous': None, 'currency': 'KRW',
                                           'period_label': '2025사업연도 연간', 'source_url': url}},
                           'notes': []}}


class ConversationIntentTests(unittest.TestCase):
    def test_explicit_data_preparation_questions_are_guidance(self):
        for question in (FOLLOW_UP,
                         '매수·매도 판단 전에 어떤 데이터를 더 봐야 해?',
                         '투자 판단을 하려면 어떤 재무자료와 공시가 추가로 필요해?'):
            with self.subTest(question=question):
                self.assertTrue(is_data_guidance(question, HISTORY))

    def test_elliptical_follow_up_needs_market_context(self):
        self.assertTrue(is_data_guidance('그럼 뭘 더 봐야 해?', HISTORY))
        self.assertFalse(is_data_guidance('그럼 뭘 더 봐야 해?', []))
        unrelated = [{'role': 'user', 'content': '오늘 저녁 메뉴 추천해줘'},
                     {'role': 'assistant', 'content': '비빔밥과 국을 추천합니다.'}]
        self.assertFalse(is_data_guidance('그럼 뭘 더 봐야 해?', unrelated))

    def test_actual_data_documents_news_and_future_requests_are_not_guidance(self):
        for question in ('삼성전자 현재 RSI 알려줘', '그럼 삼성전자 거래량을 실제로 조회해줘',
                         '삼성전자 2025년 매출을 조회해줘',
                         '삼성전자 2025년 사업보고서 본문에서 위험요인을 찾아줘',
                         '삼성전자 주가가 내린 뉴스 원인이 뭐야?',
                         '삼성전자 내일 오를지 확실히 알려줘'):
            with self.subTest(question=question):
                self.assertFalse(is_data_guidance(question, HISTORY))

    def test_rsi_definition_does_not_become_a_generic_buy_sell_checklist(self):
        self.assertFalse(is_data_guidance('RSI가 무엇인지 설명해줘', HISTORY))

    def test_explicit_report_evidence_request_is_not_intercepted_by_guidance(self):
        question = '삼성전자 2025년 사업보고서 원문에서 어떤 위험 자료를 확인해야 하는지 근거와 함께 찾아줘'
        self.assertFalse(is_data_guidance(question, HISTORY))

    def test_short_price_history_never_requires_nonexistent_indicators(self):
        data = price_fixture(short=True)
        facts = build_catalog([data])
        required = required_price_facts([data], facts, FIRST_QUESTION)
        self.assertTrue(all(key in facts for key in required))
        answer = render_selection({'mode': 'analysis', 'fact_ids': ['005930:overview']},
                                  [data], facts, FIRST_QUESTION)
        self.assertIn('2026-10-27', answer)
        self.assertNotIn('RSI(14)는 0', answer)
        self.assertNotIn('20일 이동평균 0', answer)
        self.assertNotIn('60일 이동평균 0', answer)


class ConversationFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.worker = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.worker.join(timeout=5)

    def setUp(self):
        self.feedback = MagicMock()
        self.feedback.find_approved.return_value = []
        self.feedback.remember_answer.return_value = '11111111-1111-4111-8111-111111111111'
        self.replace(server, 'FEEDBACK', self.feedback)
        self.models = self.replace(server, 'local_models', return_value=[MODEL])
        self.ollama = self.replace(server, 'ollama_json', return_value={'capabilities': ['completion']})
        self.network = self.replace(server.urllib.request, 'urlopen',
                                    side_effect=AssertionError('External HTTP is blocked'))
        self.prices = self.replace(server, 'get_market', side_effect=lambda symbol: price_fixture(symbol))
        self.company = self.replace(server.dart, 'get_company_data',
                                    side_effect=AssertionError('Unexpected company lookup'))
        self.comparison = self.replace(server.financials, 'get_comparison',
                                       side_effect=AssertionError('Unexpected comparison lookup'))
        self.documents = self.replace(server.filing_documents, 'research_document',
                                      side_effect=AssertionError('Unexpected document lookup'))
        self.dart_network = self.replace(server.dart, '_request_bytes',
                                         side_effect=AssertionError('OpenDART HTTP is blocked'))
        self.model_selects('analysis', ['005930:overview', '005930:trend'])

    def replace(self, owner, name, *args, **kwargs):
        replacement = patch.object(owner, name, *args, **kwargs)
        result = replacement.start()
        self.addCleanup(replacement.stop)
        return result

    def model_selects(self, mode, ids):
        selection = {'mode': mode, 'fact_ids': ids}
        stream = (json.dumps({'message': {'content': json.dumps(selection)}}) + '\n' +
                  json.dumps({'done': True, 'done_reason': 'stop'}) + '\n').encode('utf-8')
        self.network.side_effect = lambda *args, **kwargs: io.BytesIO(stream)

    def chat(self, question, token=True, **options):
        body = json.dumps({'question': question, 'model': MODEL, 'protocol':'facts-v1', **options}, ensure_ascii=False).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['X-Session-Token'] = server.TOKEN
        connection = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        try:
            connection.request('POST', '/api/chat', body=body, headers=headers)
            response = connection.getresponse()
            status, raw = response.status, response.read().decode('utf-8')
        finally:
            connection.close()
        if not token:
            return status, json.loads(raw)
        self.assertEqual(status, 200, raw)
        events = [json.loads(line) for line in raw.splitlines()]
        self.assertFalse(any(event['type'] == 'error' for event in events), events)
        self.assertEqual(events[-1]['type'], 'done', events)
        answer = ''.join(event['text'] for event in events if event['type'] == 'token')
        return answer, events[-1], events

    def assert_trend_and_risk_coverage(self, answer):
        for phrase in ('기간별 수익률', '20일 이동평균', '60일 이동평균',
                       '거래량', '변동성', '낙폭'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, answer)
        self.assertIn('2026-10-27', answer)
        self.assertIn('[1]', answer)
        self.assertIn('미래', answer)

    def assert_no_data_or_model_work(self):
        for operation in (self.models, self.ollama, self.network, self.prices,
                          self.company, self.comparison, self.documents, self.dart_network):
            operation.assert_not_called()
        self.feedback.find_approved.assert_not_called()
        self.feedback.remember_answer.assert_not_called()

    def assert_guidance(self, answer, done, events):
        self.assertEqual(done['response_kind'], 'guidance')
        self.assertIsNone(done['model'])
        self.assertIsNone(done['answer_id'])
        evidence = next(event for event in events if event['type'] == 'evidence')
        self.assertEqual(evidence['items'], [])
        self.assertEqual(evidence.get('company_items', []), [])
        self.assertFalse(evidence.get('comparison_data'))
        self.assertTrue(evidence['sources'])
        self.assertTrue(all(source['url'].startswith('https://') for source in evidence['sources']))
        self.assertNotIn('확정 일봉 종가는', answer)
        for pattern in ('기간|시간', '거래량|유동성', '재무|실적', '공시|이벤트', '손실|위험'):
            self.assertRegex(answer, pattern)

    def test_original_trend_and_caution_request_survives_narrow_model_selection(self):
        answer, done, _ = self.chat(FIRST_QUESTION)
        self.assert_trend_and_risk_coverage(answer)
        self.assertNotEqual(done['response_kind'], 'guidance')
        self.prices.assert_called_once_with('005930')

    def test_one_sentence_request_cannot_remove_requested_risk_evidence(self):
        answer, _, _ = self.chat('삼성전자 최근 추세와 주의할 점을 1문장으로 알려줘')
        self.assert_trend_and_risk_coverage(answer)

    def test_reviewed_narrow_selection_cannot_remove_explicit_trend_or_risk(self):
        self.feedback.find_approved.return_value = [
            {'id': 'approved-test', 'question': FIRST_QUESTION, 'reviewed_at': '2026-10-28T09:00:00+09:00',
             'mode': 'analysis', 'fact_ids': ['005930:overview']}]
        answer, done, _ = self.chat(FIRST_QUESTION)
        self.assert_trend_and_risk_coverage(answer)
        self.assertEqual(done['correction_mode'], 'approved_selection')
        self.network.assert_not_called()

    def test_educational_follow_up_works_without_price_dart_or_ollama(self):
        self.models.side_effect = RuntimeError('Ollama is offline')
        self.prices.side_effect = RuntimeError('Price provider is offline')
        answer, done, events = self.chat(FOLLOW_UP, symbols=['005930'], history=deepcopy(HISTORY))
        self.assert_guidance(answer, done, events)
        self.assert_no_data_or_model_work()

    def test_finance_and_filing_words_in_data_preparation_do_not_trigger_dart(self):
        answer, done, events = self.chat('삼성전자 투자 판단을 하려면 어떤 재무자료와 공시가 추가로 필요해?',
                                        symbols=['005930'], history=deepcopy(HISTORY))
        self.assert_guidance(answer, done, events)
        self.assert_no_data_or_model_work()

    def test_elliptical_follow_up_uses_the_existing_market_conversation(self):
        answer, done, events = self.chat('그럼 뭘 더 봐야 해?', symbols=['005930'], history=deepcopy(HISTORY))
        self.assert_guidance(answer, done, events)
        self.assert_no_data_or_model_work()

    def test_actual_volume_follow_up_retains_the_previous_company(self):
        self.model_selects('analysis', ['005930:volume'])
        answer, done, _ = self.chat('그럼 실제 거래량을 조회해줘', symbols=['005930'], history=deepcopy(HISTORY))
        self.assertNotEqual(done['response_kind'], 'guidance')
        self.prices.assert_called_once_with('005930')
        self.assertIn('79주', answer)

    def test_explicit_new_company_wins_over_previous_company(self):
        self.model_selects('analysis', ['000660:rsi'])
        answer, done, _ = self.chat('그럼 SK하이닉스의 현재 RSI를 알려줘',
                                    symbols=['005930'], history=deepcopy(HISTORY))
        self.assertNotEqual(done['response_kind'], 'guidance')
        self.prices.assert_called_once_with('000660')
        self.assertIn('SK하이닉스', answer)
        self.assertNotIn('삼성전자', answer)

    def test_actual_revenue_follow_up_keeps_financial_lookup(self):
        self.company.side_effect = None
        self.company.return_value = company_fixture()
        self.model_selects('analysis', ['005930:financial_revenue'])
        answer, done, _ = self.chat('그럼 삼성전자 2025년 매출을 실제로 조회해줘',
                                    symbols=['005930'], history=deepcopy(HISTORY))
        self.assertNotEqual(done['response_kind'], 'guidance')
        self.company.assert_called_once_with('005930', 2025, '11011')
        self.prices.assert_not_called()
        self.assertIn('123,456,789원', answer)

    def test_rsi_definition_keeps_the_requested_concept(self):
        self.model_selects('concept', ['concept:rsi'])
        answer, done, _ = self.chat('RSI가 무엇인지 설명해줘', symbols=['005930'], history=deepcopy(HISTORY))
        self.assertNotEqual(done['response_kind'], 'guidance')
        self.assertIn('0~100', answer)
        self.assertIn('Wilder', answer)

    def test_news_cause_and_future_certainty_keep_the_data_limit_response(self):
        for question in ('삼성전자 주가가 내린 뉴스 원인이 뭐야?',
                         '삼성전자 내일 오를지 확실히 알려줘'):
            with self.subTest(question=question):
                self.model_selects('unavailable', [])
                answer, done, _ = self.chat(question, symbols=['005930'], history=deepcopy(HISTORY))
                self.assertNotEqual(done['response_kind'], 'guidance')
                self.assertIn('미래', answer)
                self.assertIn('뉴스', answer)

    def test_guidance_still_requires_the_session_token(self):
        status, payload = self.chat(FOLLOW_UP, token=False, symbols=['005930'], history=deepcopy(HISTORY))
        self.assertEqual(status, 403, payload)
        self.assert_no_data_or_model_work()


if __name__ == '__main__':
    unittest.main()
