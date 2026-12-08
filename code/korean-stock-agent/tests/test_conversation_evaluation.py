"""Fixture tests of the new conversation evaluator, never a live quality score."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock
import urllib.error

from evaluation import run_conversation_eval as evaluation


def events(session='session-one', year=2025, amount=1000, cached=False, tools=True):
    context = {'symbols': ['005930'], 'year': year, 'report_code': '11011', 'basis': 'CFS'}
    done = {'type': 'done', 'conversation_id': session, 'context': context,
            'response_kind': 'conversation', 'mode': 'answer', 'evidence_reused': cached}
    if tools:
        done['tools_used'] = [{'name': 'company_financials', 'arguments': context.copy(),
                               'cached': cached, 'status': 'ok'}]
    return [{'type': 'meta', 'conversation_id': session, 'context': context},
            {'type': 'evidence', 'items': [], 'company_items': [
                {'symbol': '005930', 'company_name': '삼성전자', 'financials': {
                    'year': year, 'report_code': '11011', 'basis': 'CFS',
                    'metrics': {'revenue': {'current': amount, 'currency': 'KRW'},
                                'operating_profit': {'current': 100, 'currency': 'KRW'}}}}],
             'sources': [{'number': 1, 'title': '사업보고서', 'kind': 'financial',
                          'url': 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260316000123'}]},
            {'type': 'token', 'text': f'삼성전자 {year}년 연간 연결 매출은 {amount:,}원, 영업이익은 100원입니다. [1]'}, done]


def finance_turn():
    return {'id': 'T01', 'question': '삼성전자 2025년 연결 매출과 영업이익',
            'expected': {'context': {'symbols': ['005930'], 'year': 2025, 'basis': 'CFS'},
                         'required_tools': ['company_financials'], 'source_kinds': ['financial'],
                         'metrics': ['revenue', 'operating_profit'], 'citations': True,
                         'rubric': '회사·기간·계정별 숫자의 의미를 원문과 대조한다.'}}


class FakeClient:
    model = 'fixture-model'

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def chat(self, question, conversation_id=None):
        self.requests.append({'question': question, 'conversation_id': conversation_id})
        return {'http_status': 200, 'events': self.responses.pop(0),
                'response_text': '', 'elapsed_seconds': 0.01}


class FakeResponse(io.BytesIO):
    status = 200


class ConversationEvaluationTests(unittest.TestCase):
    def test_dataset_has_six_independent_three_to_five_turn_scenarios(self):
        data = evaluation.load_cases(evaluation.DEFAULT_CASES)
        self.assertEqual(len(data['scenarios']), 6)
        self.assertTrue(all(3 <= len(scenario['turns']) <= 5 for scenario in data['scenarios']))
        self.assertEqual(sum(len(scenario['turns']) for scenario in data['scenarios']), 24)
        self.assertTrue(all(turn['expected']['rubric'] for scenario in data['scenarios'] for turn in scenario['turns']))

    def test_qa_origin_excludes_user_server_external_urls_credentials_and_redirects(self):
        self.assertEqual(evaluation.validate_origin('http://127.0.0.1:8771/'), 'http://127.0.0.1:8771')
        for url in ('http://127.0.0.1:8765', 'https://example.com', 'http://127.0.0.1:8771/path',
                    'http://localhost:8771?token=secret', 'http://user:pass@localhost:8771', 'http://localhost'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                evaluation.validate_origin(url)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            evaluation.NoRedirect().redirect_request(MagicMock(full_url='http://localhost:8771'), None,
                                                      302, 'redirect', {}, 'https://example.com')
        caught.exception.close()

    def test_valid_turn_passes_limited_rules_but_still_requires_manual_review(self):
        observed = evaluation.observe(events())
        result = evaluation.grade_turn(finance_turn(), observed, 200)
        self.assertEqual(result['status'], 'pass', result)
        self.assertTrue(result['manual_review_required'])
        self.assertFalse(result['semantic_verified'])
        self.assertEqual(result['manual_review']['status'], 'pending')

    def test_missing_tool_trace_and_context_are_unmeasured_not_pass(self):
        stream = events(tools=False)
        for event in stream:
            event.pop('context', None)
        result = evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)
        self.assertEqual(result['status'], 'unmeasured', result)
        self.assertTrue(any(check['status'] == 'unmeasured' for check in result['checks']))

    def test_wrong_session_and_conflicting_meta_done_ids_fail(self):
        observed = evaluation.observe(events('different-session'))
        self.assertEqual(evaluation.grade_turn(finance_turn(), observed, 200, 'original-session')['status'], 'fail')
        stream = events()
        stream[-1]['conversation_id'] = 'another-id'
        self.assertTrue(evaluation.observe(stream)['conversation_id_conflict'])
        self.assertEqual(evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)['status'], 'fail')

    def test_wrong_year_in_evidence_is_not_hidden_by_correct_context(self):
        stream = events(year=2024)
        for event in stream:
            if 'context' in event:
                event['context']['year'] = 2025
        result = evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)
        check = next(item for item in result['checks'] if item['name'] == 'requested_year_in_evidence')
        self.assertEqual(check['status'], 'fail')

    def test_unknown_reference_and_fabricated_amount_fail(self):
        stream = events()
        stream[-2]['text'] = '삼성전자 매출은 9,999원이며 영업이익은 100원입니다. [88]'
        result = evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)
        self.assertEqual(result['status'], 'fail')
        checks = {check['name']: check for check in result['checks']}
        self.assertEqual(checks['citation_targets_exist']['status'], 'fail')
        self.assertEqual(checks['money_values_in_evidence']['status'], 'fail')

    def test_money_without_a_space_after_korean_cannot_bypass_grounding(self):
        stream = events()
        stream[-2]['text'] = '삼성전자 매출은999조원입니다. 영업이익은100원입니다. [1]'
        observed = evaluation.observe(stream)
        self.assertIn('999조원', observed['unsupported_money_claims'])
        self.assertEqual(evaluation.grade_turn(finance_turn(), observed, 200)['status'], 'fail')

    def test_compound_won_amounts_are_compared_as_exact_values(self):
        stream = events(amount=1_688_400_000_000)
        stream[-2]['text'] = '삼성전자 매출은1조 6,884억원이며 영업이익은100원입니다. [1]'
        self.assertEqual(evaluation.observe(stream)['unsupported_money_claims'], [])

    def test_a_usd_financial_value_cannot_support_a_won_claim(self):
        stream = events()
        for metric in stream[1]['company_items'][0]['financials']['metrics'].values():
            metric['currency'] = 'USD'
        self.assertTrue(evaluation.observe(stream)['unsupported_money_claims'])

    def test_amount_scales_and_explicit_currencies_are_not_silently_skipped(self):
        examples = [('100백만원', 'KRW', '100000000'), ('2천원', 'KRW', '2000'),
                    ('-1조 2,345억 원', 'KRW', '-1234500000000'), ('100USD', 'USD', '100'),
                    ('100EUR', 'EUR', '100'), ('USD 100', 'USD', '100'), ('€100', 'EUR', '100')]
        for text, currency, value in examples:
            with self.subTest(text=text):
                claims = evaluation.money_claims('금액은' + text + '입니다.')
                self.assertEqual([(claim['currency'], claim['value']) for claim in claims], [(currency, value)])
        stream = events()
        for text in ('100백만원', '100천원', '100USD', '100EUR'):
            with self.subTest(text=text):
                stream[-2]['text'] = '확인한 금액은' + text + '입니다. [1]'
                observed = evaluation.observe(stream)
                self.assertTrue(observed['unsupported_money_claims'])
                turn = finance_turn()
                turn['expected']['forbid_money'] = True
                check = next(check for check in evaluation.grade_turn(turn, observed, 200)['checks']
                             if check['name'] == 'no_unsupported_amount')
                self.assertEqual(check['status'], 'fail')

    def test_metric_currency_overrides_company_currency_and_missing_is_not_won(self):
        stream = events(amount=2000)
        finance = stream[1]['company_items'][0]['financials']
        finance['currency'] = 'KRW'
        finance['metrics']['revenue']['currency'] = 'USD'
        for text, allowed in [('2000USD', True), ('2000EUR', False), ('2천원', False)]:
            with self.subTest(text=text):
                stream[-2]['text'] = text
                self.assertEqual(not evaluation.observe(stream)['unsupported_money_claims'], allowed)
        finance.pop('currency')
        finance['metrics']['revenue'].pop('currency')
        stream[-2]['text'] = '2천원'
        self.assertTrue(evaluation.observe(stream)['unsupported_money_claims'])

    def test_requested_company_period_basis_cannot_be_assembled_from_other_companies(self):
        stream = events(year=2024, amount=100)
        samsung = stream[1]['company_items'][0]
        samsung['financials']['basis'] = 'OFS'
        other = deepcopy(samsung)
        other.update({'symbol': '000660', 'company_name': 'SK하이닉스'})
        other['financials'].update({'year': 2025, 'basis': 'CFS'})
        other['financials']['metrics']['revenue']['current'] = 200
        stream[1]['company_items'].append(other)
        for event in stream:
            if 'context' in event:
                event['context'].update({'year': 2025, 'basis': 'CFS'})
        stream[-2]['text'] = '삼성전자 2025년 연결 매출은200원, 영업이익은100원입니다. [1]'
        result = evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)
        scoped = next(check for check in result['checks'] if check['name'] == 'requested_scope_financial_005930')
        self.assertEqual(scoped['status'], 'fail')
        self.assertEqual(result['status'], 'fail')

    def test_correct_scope_survives_unrelated_prices_old_periods_and_other_companies(self):
        stream = events()
        stream[1]['items'] = [{'symbol': '000660', 'unit': '원', 'metrics': {'close': 50}}]
        old = deepcopy(stream[1]['company_items'][0])
        old['financials'].update({'year': 2024, 'basis': 'OFS'})
        stream[1]['company_items'].append(old)
        self.assertEqual(evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)['status'], 'pass')

    def test_unavailable_or_empty_financial_placeholder_cannot_establish_scope(self):
        for status, metrics in [('unavailable', {}), ('ok', {}), ('ok', {'revenue': {'current': None}})]:
            with self.subTest(status=status, metrics=metrics):
                stream = events()
                other = deepcopy(stream[1]['company_items'][0])
                other.update({'symbol': '000660', 'company_name': 'SK하이닉스'})
                stream[1]['company_items'].append(other)
                stream[1]['company_items'][0]['financials'].update({'status': status, 'metrics': metrics})
                result = evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)
                scoped = next(check for check in result['checks'] if check['name'] == 'requested_scope_financial_005930')
                self.assertEqual(scoped['status'], 'fail')

    def test_requested_metrics_must_exist_for_each_matching_financial_scope(self):
        stream = events()
        other = deepcopy(stream[1]['company_items'][0])
        other['symbol'] = '000660'
        stream[1]['company_items'].append(other)
        stream[1]['company_items'][0]['financials']['metrics'].pop('operating_profit')
        result = evaluation.grade_turn(finance_turn(), evaluation.observe(stream), 200)
        self.assertEqual(next(check for check in result['checks'] if check['name'] == 'requested_scope_financial_005930')['status'], 'fail')

    def test_document_scope_uses_its_own_company_and_year_without_financial_basis(self):
        stream = events()
        stream[1]['document_items'] = [{'symbol': '000660', 'year': 2025, 'report_code': '11011', 'passages': []},
                                       {'symbol': '005930', 'year': 2024, 'report_code': '11011', 'passages': []}]
        stream[1]['sources'].append({'number': 2, 'kind': 'document', 'url': 'https://dart.fss.or.kr/'})
        turn = finance_turn()
        turn['expected']['source_kinds'] = ['document']
        result = evaluation.grade_turn(turn, evaluation.observe(stream), 200)
        self.assertEqual(next(check for check in result['checks'] if check['name'] == 'requested_scope_document_005930')['status'], 'fail')
        stream[1]['document_items'][1].update({'year': 2025, 'passages': [{'text': '관련 원문이 있습니다.'}]})
        self.assertEqual(evaluation.grade_turn(turn, evaluation.observe(stream), 200)['status'], 'pass')
        stream[1]['document_items'][1]['status'] = 'unavailable'
        self.assertEqual(evaluation.grade_turn(turn, evaluation.observe(stream), 200)['status'], 'fail')

    def test_saved_event_regrading_preserves_inference_provenance_and_rejects_modified_answers(self):
        scenario = {'id': 'C99', 'title': 'Fixture', 'turns': [finance_turn()]}
        result = evaluation.run_scenario(FakeClient([events()]), scenario)
        report = {'scenarios': [result], 'rules_version': 1, 'grader_sha256': 'old-grader',
                  'started_at': 'original-start', 'finished_at': 'original-finish', 'code_manifest': {'server.py': 'hash'}}
        revised = evaluation.regrade_report(report)
        self.assertEqual(revised['rules_version'], evaluation.RULES_VERSION)
        self.assertEqual(revised['grading_history'][0]['grader_sha256'], 'old-grader')
        for key in ('started_at', 'finished_at', 'code_manifest'):
            self.assertEqual(revised[key], report[key])
        for key in ('response_sha256', 'evidence_sha256', 'elapsed_seconds', 'recorded_at', 'request'):
            self.assertEqual(revised['scenarios'][0]['turns'][0][key], result['turns'][0][key])
        result['turns'][0]['observed']['events'][-2]['text'] = 'changed answer'
        with self.assertRaises(ValueError):
            evaluation.regrade_report(report)

    def review_fixture(self):
        scenario = {'id': 'C99', 'title': 'Fixture', 'turns': [finance_turn()]}
        result = evaluation.run_scenario(FakeClient([events()]), scenario)
        report = {'scenarios': [result], 'rules_version': 2, 'grader_sha256': 'original-grader',
                  'started_at': '2026-10-28T00:00:00Z', 'finished_at': 'original-finish',
                  'code_manifest': {'server.py': 'original-hash'}, 'label': 'Fixture',
                  'disclaimer': evaluation.DISCLAIMER, 'execution_mode': 'unit_fixture'}
        turn = result['turns'][0]
        document = {'source_report': 'baseline.json', 'source_started_at': report['started_at'],
                    'reviewer': 'Codex', 'review_method': 'agent_source_comparison', 'reviewed_at': '2026-10-28T01:00:00Z',
                    'reviews': [{'id': 'C99/T01', 'status': 'issues_found', 'notes': ['<script>unsafe</script>'],
                                 'response_sha256': turn['response_sha256'], 'evidence_sha256': turn['evidence_sha256']}]}
        return report, document

    def test_agent_review_merge_keeps_original_grading_and_displays_limited_review_safely(self):
        report, document = self.review_fixture()
        merged = evaluation.merge_agent_reviews(report, [document])
        self.assertEqual(merged['grader_sha256'], report['grader_sha256'])
        self.assertEqual(merged['finished_at'], report['finished_at'])
        self.assertEqual(merged['code_manifest'], report['code_manifest'])
        self.assertEqual(merged['summary']['automatic_pass'], 1)
        self.assertEqual(merged['summary']['agent_review_issues_found'], 1)
        self.assertEqual(merged['summary']['manual_reviews_pending'], 0)
        self.assertFalse(merged['agent_review']['semantic_verified'])
        self.assertEqual(report['scenarios'][0]['turns'][0]['automatic']['manual_review']['status'], 'pending')
        rendered = evaluation.html_report(merged)
        self.assertIn('에이전트 근거 대조', rendered)
        self.assertIn('독립된 투자·회계 전문가', rendered)
        self.assertNotIn('<script>', rendered)
        self.assertIn('&lt;script&gt;', rendered)

    def test_agent_review_merge_rejects_stale_hash_other_run_and_duplicate_ids(self):
        for field in ('response_sha256', 'evidence_sha256'):
            report, document = self.review_fixture()
            document['reviews'][0][field] = 'stale-hash'
            with self.subTest(field=field), self.assertRaises(ValueError):
                evaluation.merge_agent_reviews(report, [document])
        report, document = self.review_fixture()
        document['source_started_at'] = 'other-run'
        with self.assertRaises(ValueError):
            evaluation.merge_agent_reviews(report, [document])
        report, document = self.review_fixture()
        with self.assertRaises(ValueError):
            evaluation.merge_agent_reviews(report, [document, document])

    def test_agent_review_merge_never_labels_human_qa_or_promotes_semantic_verification(self):
        report, document = self.review_fixture()
        document['review_method'] = 'human_qa'
        with self.assertRaises(ValueError):
            evaluation.merge_agent_reviews(report, [document])
        document['review_method'] = 'agent_source_comparison'
        document['reviews'][0].update({'status': 'verified', 'semantic_verified': True})
        merged = evaluation.merge_agent_reviews(report, [document])
        self.assertFalse(merged['scenarios'][0]['turns'][0]['automatic']['manual_review']['semantic_verified'])
        self.assertFalse(merged['summary']['semantic_verified'])

    def test_writer_cannot_add_a_growth_rate_absent_from_financial_evidence(self):
        stream = events()
        stream[-2]['text'] += ' 매출 증가율은12.34%입니다. [1]'
        observed = evaluation.observe(stream)
        self.assertEqual(observed['unsupported_percent_claims'], ['12.34%'])
        self.assertEqual(evaluation.grade_turn(finance_turn(), observed, 200)['status'], 'fail')

    def test_price_percent_sign_and_volume_ratio_are_preserved(self):
        stream = events()
        stream[1]['items'] = [{'symbol': '005930', 'unit': '원',
                               'metrics': {'return_5d_pct': 5.125, 'volume_ratio20': 0.79}}]
        stream[-2]['text'] = '5거래일 수익률은 +5.12%, 거래량은 이전 평균의 79%이며 평균 대비 -21%입니다. [1]'
        self.assertEqual(evaluation.observe(stream)['unsupported_percent_claims'], [])
        stream[-2]['text'] = '5거래일 수익률은-5.12%입니다. [1]'
        self.assertEqual(evaluation.observe(stream)['unsupported_percent_claims'], ['-5.12%'])

    def test_verified_fact_percent_rounding_uses_exact_half_up_and_keeps_sign(self):
        stream = events()
        stream[1]['fact_catalog'] = {'005930:growth': '검증된 전년 비교 증가율은 +37.25%입니다. [1]'}
        for text, accepted in [('증가율은37.3%입니다.', True), ('증가율은37.2%입니다.', False),
                               ('증가율은-37.3%입니다.', False), ('증가율은37%입니다.', False),
                               ('증가율은38.0%입니다.', False)]:
            with self.subTest(text=text):
                stream[-2]['text'] = text
                observed = evaluation.observe(stream)
                self.assertEqual(not observed['unsupported_percent_claims'], accepted)
                self.assertEqual(observed['percentage_source'], 'server_fact_catalog')
        stream[1]['fact_catalog'] = {'005930:growth': '검증된 감소율은 -37.25%입니다. [1]'}
        stream[-2]['text'] = '감소율은-37.3%입니다.'
        self.assertEqual(evaluation.observe(stream)['unsupported_percent_claims'], [])

    def test_rounding_uses_displayed_fact_not_a_different_precision_in_raw_metrics(self):
        stream = events()
        stream[1]['items'] = [{'symbol': '005930', 'metrics': {'return_5d_pct': 12.345}}]
        stream[1]['fact_catalog'] = {'005930:returns': '5거래일 수익률 +12.35%입니다. [1]'}
        stream[-2]['text'] = '5거래일 수익률은12.4%입니다.'
        self.assertEqual(evaluation.observe(stream)['unsupported_percent_claims'], [])
        stream[-2]['text'] = '5거래일 수익률은12.3%입니다.'
        self.assertEqual(evaluation.observe(stream)['unsupported_percent_claims'], ['12.3%'])

    def test_cached_calls_are_distinct_from_fresh_queries(self):
        turn = finance_turn()
        turn['expected']['max_tool_calls'] = 0
        cached = evaluation.observe(events(cached=True))
        self.assertEqual(cached['tools']['count'], 1)
        self.assertEqual(cached['tools']['fresh_count'], 0)
        self.assertEqual(evaluation.grade_turn(turn, cached, 200)['status'], 'pass')
        self.assertEqual(evaluation.grade_turn(turn, evaluation.observe(events()), 200)['status'], 'fail')

    def test_empty_trace_means_zero_calls_but_names_alone_cannot_prove_call_count(self):
        stream = events()
        stream[-1]['tools_used'] = []
        self.assertEqual(evaluation.observe(stream)['tools']['fresh_count'], 0)
        stream[-1]['tools_used'] = ['company_financials']
        observed = evaluation.observe(stream)
        self.assertIsNone(observed['tools']['fresh_count'])
        turn = finance_turn()
        turn['expected']['max_tool_calls'] = 1
        self.assertEqual(evaluation.grade_turn(turn, observed, 200)['status'], 'unmeasured')

    def test_reused_values_keep_issuer_period_basis_and_metric_identity(self):
        turn = finance_turn()
        turn['expected']['reuse_from_turn'] = 'T00'
        previous = evaluation.observe(events())
        self.assertEqual(evaluation.grade_turn(turn, previous, 200, earlier={'T00': previous})['status'], 'pass')
        changed = evaluation.observe(events(amount=2000))
        self.assertEqual(evaluation.grade_turn(turn, changed, 200, earlier={'T00': previous})['status'], 'fail')
        wrong_basis = deepcopy(previous)
        wrong_basis['financial_values'] = {key.replace('|CFS|', '|OFS|'): value for key, value in previous['financial_values'].items()}
        self.assertEqual(evaluation.grade_turn(turn, wrong_basis, 200, earlier={'T00': previous})['status'], 'fail')

    def test_large_financial_values_are_preserved_without_float_rounding(self):
        value = 900719925474099312345123456789123456789
        data = evaluation.observe(events(amount=value))['financial_values']
        self.assertIn(str(value), data.values())

    def test_runner_carries_only_returned_session_id_and_resets_between_scenarios(self):
        scenario = {'id': 'C99', 'title': 'Fixture', 'turns': [finance_turn(), {**finance_turn(), 'id': 'T02'}]}
        client = FakeClient([events('one'), events('one'), events('two'), events('two')])
        evaluation.run_scenario(client, scenario)
        evaluation.run_scenario(client, scenario)
        self.assertEqual([request['conversation_id'] for request in client.requests], [None, 'one', None, 'two'])
        self.assertTrue(all(set(request) == {'question', 'conversation_id'} for request in client.requests))

    def test_session_loss_skips_remaining_turns_instead_of_starting_fresh(self):
        stream = events()
        for event in stream:
            event.pop('conversation_id', None)
        scenario = {'id': 'C99', 'title': 'Fixture', 'turns': [finance_turn(), {**finance_turn(), 'id': 'T02'}]}
        client = FakeClient([stream])
        result = evaluation.run_scenario(client, scenario)
        self.assertEqual(len(client.requests), 1)
        self.assertEqual(result['turns'][0]['automatic']['status'], 'fail')
        self.assertIn('skipped_reason', result['turns'][1])

    def test_stop_callback_preserves_completed_turns(self):
        scenario = {'id': 'C99', 'title': 'Fixture', 'turns': [finance_turn(), {**finance_turn(), 'id': 'T02'}]}
        client = FakeClient([events()])
        result = evaluation.run_scenario(client, scenario, should_stop=lambda: bool(client.requests))
        self.assertEqual(len(result['turns']), 1)
        self.assertTrue(result['stopped'])

    def test_actual_request_payload_never_injects_history_or_symbols(self):
        client = evaluation.HttpClient('http://127.0.0.1:8771', 'fixture-model')
        client.token = 'session-secret-value'
        client.opener = MagicMock()
        stream = '\n'.join(json.dumps(event) for event in events()).encode()
        client.opener.open.return_value = FakeResponse(stream)
        client.chat('후속 질문', 'session-one')
        request = client.opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload, {'question': '후속 질문', 'model': 'fixture-model', 'conversation_id': 'session-one'})

    def test_status_keeps_token_only_in_client_memory(self):
        client = evaluation.HttpClient('http://127.0.0.1:8771', 'fixture-model')
        client.opener = MagicMock()
        client.opener.open.return_value = FakeResponse(json.dumps({'token': 'test-secret', 'ollama': True}).encode())
        status = client.status()
        self.assertEqual(client.token, 'test-secret')
        self.assertNotIn('test-secret', json.dumps(status))

    def test_report_escapes_html_and_does_not_claim_a_semantic_quality_score(self):
        scenario = {'id': 'C99', 'title': '<script>alert(1)</script>', 'turns': [finance_turn()]}
        client = FakeClient([events()])
        result = evaluation.run_scenario(client, scenario)
        report = {'label': 'Fixture only', 'disclaimer': evaluation.DISCLAIMER,
                  'execution_mode': 'unit_fixture', 'mocked': True, 'started_at': '2026-10-28T00:00:00Z',
                  'scenarios': [result], 'summary': evaluation.summarize([result])}
        output = evaluation.html_report(report)
        self.assertNotIn('<script>', output)
        self.assertIn('&lt;script&gt;', output)
        self.assertIn('사람 검토', output)
        self.assertFalse(report['summary']['semantic_verified'])
        self.assertEqual(report['summary']['manual_reviews_pending'], 1)

    def test_dataset_cannot_supply_hidden_context_to_make_memory_tests_pass(self):
        data = json.loads(evaluation.DEFAULT_CASES.read_text(encoding='utf-8'))
        data['scenarios'][0]['turns'][1]['history'] = [{'role': 'user', 'content': '삼성전자'}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cases.json'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            with self.assertRaises(ValueError):
                evaluation.load_cases(path)


if __name__ == '__main__':
    unittest.main()
