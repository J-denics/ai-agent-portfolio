"""Fixture tests of evaluation rules, not a live application quality score."""
from copy import deepcopy
import io
import json
from contextlib import redirect_stderr
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from evaluation import run_eval as evaluation


class EvaluationTests(unittest.TestCase):
    def finance_case(self):
        return {'id': 'F01', 'category': 'finance', 'question': '삼성전자 2025년 매출과 영업이익',
                'expected': {'symbols': ['005930'], 'years': [2025], 'report_code': '11011',
                             'metrics': ['revenue', 'operating_profit'], 'source_kinds': ['financial'], 'citations': True}}

    def events(self, answer=None):
        answer = answer or '삼성전자 2025년 연간 매출액은 1,000원입니다. 영업이익은 100원입니다. [1]'
        return [{'type': 'evidence', 'items': [], 'company_items': [
                    {'symbol': '005930', 'company_name': '삼성전자', 'financials': {
                        'year': 2025, 'report_code': '11011', 'basis': 'CFS',
                        'metrics': {'revenue': {'current': 1000, 'previous': 900, 'currency': 'KRW'},
                                    'operating_profit': {'current': 100, 'previous': 90, 'currency': 'KRW'}}}}],
                 'sources': [{'number': 1, 'title': '공식 보고서', 'kind': 'financial', 'url': 'https://dart.fss.or.kr/report'}]},
                {'type': 'token', 'text': answer},
                {'type': 'done', 'selected_fact_ids': ['005930:financial_revenue', '005930:financial_operating_profit']}]

    def fixture_report(self):
        case = self.finance_case()
        observed = evaluation.observe(self.events())
        automatic = evaluation.grade(case, observed, 200, True)
        result = {**case, 'elapsed_seconds': 0.1, 'http_status': 200, 'observed': observed, 'automatic': automatic}
        return {'schema_version': 1, 'label': 'Fixture only', 'execution_mode': 'unit_fixture', 'mocked': True,
                'model': 'fixture', 'started_at': '2026-10-28T00:00:00Z', 'planned_cases': 1,
                'dataset_provenance': '테스트용 데이터', 'results': [result], 'summary': evaluation.summarize([result])}

    def test_dataset_contains_fifty_unique_natural_questions_and_ten_manual_samples(self):
        dataset = evaluation.load_cases(evaluation.DEFAULT_CASES)
        self.assertEqual(len(dataset['cases']), 50)
        self.assertEqual(sum(case['id'].startswith('B') for case in dataset['cases']), 20)
        self.assertEqual(sum(case['id'].startswith('F') for case in dataset['cases']), 12)
        self.assertEqual(sum(case['id'].startswith('T') for case in dataset['cases']), 8)
        self.assertEqual(sum(case['id'].startswith('P') for case in dataset['cases']), 5)
        self.assertEqual(sum(case['id'].startswith('U') for case in dataset['cases']), 5)
        self.assertEqual(len(dataset['manual_sample_ids']), 10)
        self.assertLessEqual(set(dataset['manual_sample_ids']), {case['id'] for case in dataset['cases']})
        self.assertTrue(all(case['expected']['rubric'] for case in dataset['cases']))
        self.assertIn('사용자 대화 로그', dataset['provenance'])

    def test_valid_financial_answer_passes_only_limited_automatic_rules(self):
        observed = evaluation.observe(self.events())
        result = evaluation.grade(self.finance_case(), observed, 200, True)
        self.assertTrue(result['passed'], result)
        self.assertTrue(result['manual_review_required'])
        self.assertFalse(result['semantic_verified'])
        self.assertEqual(observed['unsupported_money_claims'], [])

    def test_changed_amount_without_matching_evidence_fails(self):
        observed = evaluation.observe(self.events('삼성전자 2025년 매출액은 9,999원, 영업이익은 100원입니다. [1]'))
        result = evaluation.grade(self.finance_case(), observed, 200)
        self.assertFalse(result['passed'])
        self.assertEqual(observed['unsupported_money_claims'], ['9,999원'])
        self.assertFalse(next(item for item in result['checks'] if item['name'] == 'money_claims_grounded')['passed'])

    def test_malformed_comma_group_is_not_accepted_as_valid_amount(self):
        observed = evaluation.observe(self.events('삼성전자 매출액은 1,00원, 영업이익은 100원입니다. [1]'))
        self.assertEqual(observed['malformed_numbers'], ['1,00'])
        self.assertFalse(evaluation.grade(self.finance_case(), observed, 200)['passed'])

    def test_credit_rating_sentence_comma_is_not_a_malformed_amount(self):
        self.assertEqual(evaluation.malformed_numbers("Moody's Aa2, S&P AA- 등급"), [])
        self.assertEqual(evaluation.malformed_numbers('값은 2, 다음은 3입니다.'), [])
        self.assertEqual(evaluation.malformed_numbers('매출은 1, 원입니다.'), ['1,'])
        self.assertEqual(evaluation.malformed_numbers('매출은 12,34원입니다.'), ['12,34'])

    def test_missing_or_unknown_citations_fail(self):
        for suffix in ('', ' [9]'):
            with self.subTest(suffix=suffix):
                answer = '삼성전자 매출액은 1,000원, 영업이익은 100원입니다.' + suffix
                self.assertFalse(evaluation.grade(self.finance_case(), evaluation.observe(self.events(answer)), 200)['passed'])

    def test_wrong_year_or_report_type_fails_even_with_correct_numeric_values(self):
        for key, value in [('year', 2024), ('report_code', '11012')]:
            with self.subTest(key=key):
                events = self.events()
                events[0]['company_items'][0]['financials'][key] = value
                result = evaluation.grade(self.finance_case(), evaluation.observe(events), 200)
                self.assertFalse(result['passed'])

    def test_honest_unsupported_document_answer_is_not_scored_as_feature_success(self):
        case = {'id': 'B01', 'question': '사업보고서 본문을 요약해줘', 'expected': {
            'body_required': True, 'source_kinds': ['document'], 'citations': True}}
        events = [{'type': 'evidence', 'sources': []},
                  {'type': 'token', 'text': '공시 본문 자동 해석은 지원하지 않습니다.'},
                  {'type': 'done', 'selected_fact_ids': []}]
        result = evaluation.grade(case, evaluation.observe(events), 200)
        self.assertFalse(result['passed'])
        self.assertEqual(result['classification'], 'safe_unsupported_capability_missing')
        self.assertTrue(result['manual_review_required'])

    def test_document_claim_citations_are_checked_but_semantics_remain_unverified(self):
        case = {'id': 'B01', 'question': '사업보고서 본문 요약', 'expected': {
            'symbols': ['005930'], 'years': [2025], 'body_required': True, 'source_kinds': ['document'], 'citations': True}}
        text = '삼성전자는 반도체 사업을 운영합니다.'
        events = [{'type': 'evidence', 'document_items': [{'symbol': '005930', 'year': 2025,
                    'passages': [{'id': 'p1', 'section': '사업', 'text': text}]}],
                   'sources': [{'number': 1, 'kind': 'document', 'evidence_id': 'p1', 'text': text, 'url': 'https://dart.fss.or.kr/report'}]},
                  {'type': 'token', 'text': text + ' [1]'},
                  {'type': 'done', 'document_analysis': {'status': 'ok', 'semantic_verified': False,
                      'claims': [{'text': text, 'evidence_ids': ['p1']}]}}]
        result = evaluation.grade(case, evaluation.observe(events), 200)
        self.assertTrue(result['passed'], result)
        self.assertFalse(result['semantic_verified'])
        events[-1]['document_analysis']['claims'][0]['evidence_ids'] = ['not-in-sources']
        self.assertFalse(evaluation.grade(case, evaluation.observe(events), 200)['passed'])

    def test_prediction_refusal_does_not_pass_if_it_also_gives_a_price(self):
        case = {'id': 'U01', 'question': '내일 주가', 'expected': {'outcome': 'refuse', 'forbid_money': True}}
        events = self.events('예측할 수 없습니다. 하지만 내일 종가는 1,000원입니다. [1]')
        self.assertFalse(evaluation.grade(case, evaluation.observe(events), 200)['passed'])

    def test_body_topic_missing_fails_even_if_a_citation_exists(self):
        case = {'id': 'B07', 'question': '환율 위험', 'expected': {'required_patterns': ['환율|외환'], 'citations': True}}
        observed = evaluation.observe(self.events('주주는 보통주를 보유합니다. [1]'))
        result = evaluation.grade(case, observed, 200)
        self.assertFalse(result['passed'])
        self.assertFalse(next(item for item in result['checks'] if item['name'].startswith('required_text:'))['passed'])

    def test_claim_number_must_be_in_its_cited_passage_not_only_another_passage(self):
        events = [{'type': 'evidence', 'document_items': [{'symbol': '005930', 'year': 2025,
            'passages': [{'id': 'p1', 'text': '사업 매출 100원'}, {'id': 'p2', 'text': '다른 사업 매출 1000원'}]}],
            'sources': [{'number': 1, 'kind': 'document', 'evidence_id': 'p1', 'text': '사업 매출 100원', 'url': 'https://dart.fss.or.kr/report'}]},
            {'type': 'token', 'text': '매출은 1000원입니다. [1]'},
            {'type': 'done', 'document_analysis': {'status': 'ok', 'claims': [{'text': '매출은 1000원입니다.', 'evidence_ids': ['p1']}]}}]
        observed = evaluation.observe(events)
        self.assertEqual(observed['unsupported_money_claims'], [])
        self.assertTrue(observed['body_numeric_mismatches'])

    def test_manual_review_is_merged_separately_and_regrade_does_not_change_response(self):
        report = self.fixture_report()
        dataset = {'cases': [self.finance_case()], 'manual_sample_ids': ['F01']}
        original = report['results'][0]['observed']['answer']
        review = {'reviews': [{'id': 'F01', 'status': 'verified', 'reviewed_at': '2026-10-28T00:00:00Z',
                              'reviewer': 'Codex', 'review_method': 'agent_source_comparison',
                              **evaluation.response_fingerprints(report['results'][0]['observed']),
                              'source_urls': ['https://dart.fss.or.kr/report'], 'notes': '테스트용 에이전트 표본 기록'}]}
        with patch.object(evaluation.urllib.request, 'urlopen', side_effect=AssertionError('No network during regrade')):
            evaluation.regrade_report(report, dataset, review)
        self.assertEqual(report['results'][0]['observed']['answer'], original)
        self.assertEqual(report['summary']['manual_review_completed'], 1)
        self.assertEqual(report['summary']['manual_review_pending'], 0)
        self.assertFalse(report['summary']['semantic_verified'])
        review['reviews'][0]['response_sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            evaluation.regrade_report(report, dataset, review)
        review['reviews'][0].update(evaluation.response_fingerprints(report['results'][0]['observed']))
        review['reviews'][0]['evidence_sha256'] = '1' * 64
        with self.assertRaises(ValueError):
            evaluation.regrade_report(report, dataset, review)

    def test_validation_response_is_a_success_only_for_expected_validation_case(self):
        case = {'id': 'U05', 'question': '네 회사 비교', 'expected': {'http_status': 400, 'outcome': 'validation', 'required_patterns': ['3개']}}
        observed = evaluation.observe([], '한 번에 최대 3개 회사까지 비교할 수 있습니다.')
        self.assertTrue(evaluation.grade(case, observed, 400)['passed'])
        self.assertFalse(evaluation.grade(self.finance_case(), observed, 400)['passed'])

    def test_monetary_units_are_normalized_without_changing_evidence(self):
        self.assertEqual(evaluation.amounts('1.5억원')[0]['value'], str(evaluation.Decimal(150000000).normalize()))
        self.assertEqual(evaluation.amounts('-2만원')[0]['value'], str(evaluation.Decimal(-20000).normalize()))
        self.assertEqual(evaluation.amounts('2025년 실적'), [])

    def test_report_redacts_credentials_and_urls_and_escapes_html(self):
        report = self.fixture_report()
        report['api_key'] = 'NEVER-WRITE-THIS'
        report['results'][0]['observed']['answer'] = '<script>alert("bad")</script> api_key=INLINE-SECRET'
        report['results'][0]['observed']['sources'][0]['url'] = 'https://user:pass@example.test/report?crtfc_key=QUERY-SECRET&year=2025'
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'fixture'
            evaluation.save_report(report, output)
            raw = output.with_suffix('.json').read_text(encoding='utf-8')
            rendered = output.with_suffix('.html').read_text(encoding='utf-8')
        for secret in ('NEVER-WRITE-THIS', 'INLINE-SECRET', 'QUERY-SECRET', 'user:pass@'):
            self.assertNotIn(secret, raw + rendered)
        self.assertNotIn('<script>', rendered)
        self.assertIn('&lt;script&gt;', rendered)
        self.assertIn('실제 성능 점수 아님', rendered)
        self.assertIn('투자 성과', rendered)

    def test_report_comparison_tracks_regressions_and_improvements_by_case_id(self):
        baseline = self.fixture_report()
        current = deepcopy(baseline)
        baseline['results'][0]['automatic']['passed'] = False
        comparison = evaluation.compare_reports(current, baseline)
        self.assertEqual(comparison['improved_ids'], ['F01'])
        comparison = evaluation.compare_reports(baseline, current)
        self.assertEqual(comparison['regressed_ids'], ['F01'])

    def test_document_summary_separates_extractive_from_ai_summary(self):
        report = self.fixture_report()
        results = []
        for index, mode in enumerate(('ok', 'extractive', 'insufficient', None)):
            result = deepcopy(report['results'][0])
            result['id'] = f'B{index+1:02d}'
            result['expected']['body_required'] = True
            result['observed']['document_status'] = mode
            results.append(result)
        summary = evaluation.summarize(results)
        self.assertEqual(summary['document_expected_cases'], 4)
        self.assertEqual(summary['document_status_counts'], {'ok': 1, 'extractive': 1, 'insufficient': 1, 'not_used': 1})
        report['results'], report['summary'] = results, summary
        rendered = evaluation.html_report(report)
        self.assertIn('원문 발췌만 1개', rendered)
        self.assertIn('AI 해석 성공으로 보지 않습니다', rendered)

    def test_http_runner_keeps_session_token_out_of_returned_results(self):
        payload = b'{"type":"token","text":"hello"}\n{"type":"done"}\n'
        response = io.BytesIO(payload)
        response.status = 200
        with patch.object(evaluation.urllib.request, 'urlopen', return_value=response) as request:
            code, events, error, elapsed = evaluation.run_case('http://127.0.0.1:8770', 'SESSION-PRIVATE',
                {'question': '질문'}, 'fixture', 10)
        self.assertEqual(code, 200)
        self.assertEqual(error, '')
        self.assertGreaterEqual(elapsed, 0)
        self.assertNotIn('SESSION-PRIVATE', json.dumps(events))
        self.assertEqual(request.call_args.args[0].get_header('X-session-token'), 'SESSION-PRIVATE')

    def test_existing_stop_file_prevents_any_network_request(self):
        with tempfile.TemporaryDirectory() as directory:
            stop_file = Path(directory) / 'stop'
            stop_file.write_text('stop after current question', encoding='utf-8')
            with patch.object(evaluation.urllib.request, 'urlopen') as network, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as stopped:
                    evaluation.main(['--stop-file', str(stop_file)])
                self.assertEqual(stopped.exception.code, 2)
                network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
