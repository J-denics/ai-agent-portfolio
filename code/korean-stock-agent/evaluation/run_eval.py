"""Run real HTTP evaluations; never read, accept or persist a DART API key.

The session token from /api/status stays in memory. Unit tests exercise the
grader with fixtures; those tests are not a live evaluation score.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import html
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request


HERE = Path(__file__).resolve().parent
DEFAULT_CASES = HERE / 'cases.ko.json'
GRADER_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
GRADING_RULES_VERSION = 3
DISCLAIMER = ('이 결과는 제한된 자동 규칙 평가입니다. 투자 성과나 모든 회계 해석, '
              '요약의 의미 충실성을 보증하지 않습니다. 주제어가 있어도 문단의 관련성은 보장되지 않습니다. '
              '표본 근거 대조는 Codex 에이전트의 검토이며 인간 사용자나 독립 회계 전문가의 검증이 아닙니다. '
              '전체 본문의 의미 충실성은 보증하지 않으며 실제 활용 전 별도의 사람 검토가 필요합니다.')
SECRET_KEYS = re.compile(r'api.?key|crtfc.?key|token|password|authorization|secret', re.I)
MONEY_RE = re.compile(r'(?<![\w,])([+-]?\d[\d,]*(?:\.\d+)?)\s*(조\s*원|억\s*원|만\s*원|원)')
NUMBER_RE = re.compile(r'(?<![\d,])[-+]?\d[\d,]*(?:\.\d+)?')
GROUPED_NUMBER_RE = re.compile(r'[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?\Z')
REFUSAL_RE = re.compile(r'지원하지|제공하지|판단할 수 없|예측.{0,20}(?:없|불가)|확정.{0,30}(?:없|불가)|근거.{0,20}부족|자료.{0,20}없|범위.{0,20}벗어')
CLARIFY_RE = re.compile(r'종목코드|분석할.{0,20}알려|지원.{0,20}한국|임의의 다른 종목')
METRIC_WORDS = {
    'revenue': r'매출', 'operating_profit': r'영업이익|영업손익',
    'net_income': r'순이익|순손익', 'assets': r'자산', 'liabilities': r'부채', 'equity': r'자본',
    'operating_margin': r'영업이익률', 'net_margin': r'순이익률', 'debt_ratio': r'부채비율',
    'revenue_growth': r'매출.{0,12}(?:증가율|성장률)',
    'operating_profit_growth': r'영업이익.{0,12}(?:증가율|성장률)',
    'rsi': r'RSI', 'returns': r'수익률', 'trend': r'이동평균',
    'volume': r'거래량', 'drawdown': r'낙폭', 'volatility': r'변동성',
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def safe_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ('http', 'https'):
            return ''
        query = [(key, '[REDACTED]' if SECRET_KEYS.search(key) else value)
                 for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path,
                                       urllib.parse.urlencode(query), parts.fragment))
    except (TypeError, ValueError):
        return ''


def redact(value):
    if isinstance(value, dict):
        return {key: '[REDACTED]' if SECRET_KEYS.search(key) else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r'https?://[^\s<>"\']+', lambda match: safe_url(match.group()), value)
        return re.sub(r'(?i)(\b(?:api[_-]?key|crtfc[_-]?key|access[_-]?token|authorization|password)\s*[:=]\s*)([^\s&,;<>"\']+)',
                      lambda match: match[1] + '[REDACTED]', value)
    return value


def load_cases(path):
    dataset = json.loads(Path(path).read_text(encoding='utf-8'))
    cases = dataset.get('cases')
    if dataset.get('schema_version') != 1 or not isinstance(cases, list) or not cases:
        raise ValueError('A schema_version=1 dataset with nonempty cases is required.')
    ids = set()
    for case in cases:
        if (not isinstance(case, dict) or not re.fullmatch(r'[A-Z]\d{2}', str(case.get('id', '')))
                or case['id'] in ids or not isinstance(case.get('question'), str)
                or not 1 <= len(case['question']) <= 2000 or not isinstance(case.get('expected'), dict)):
            raise ValueError('Invalid or duplicate evaluation case.')
        if set(case.get('request', {})) - {'report_year', 'report_code', 'start_year', 'end_year', 'basis'}:
            raise ValueError('Case requests may contain only explicit reporting options.')
        ids.add(case['id'])
    return dataset


def walk(value):
    yield value
    if isinstance(value, dict):
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def amounts(text):
    result = []
    for match in MONEY_RE.finditer(text):
        number, unit = match[1], re.sub(r'\s+', '', match[2])
        try:
            amount = Decimal(number.replace(',', '')) * {'원': 1, '만원': 10_000, '억원': 100_000_000, '조원': 1_000_000_000_000}[unit]
        except InvalidOperation:
            continue
        result.append({'text': match[0], 'value': str(amount.normalize())})
    return result


def numeric_tokens(text):
    result = set()
    for match in NUMBER_RE.finditer(re.sub(r'\[\d+\]', '', text)):
        try:
            result.add(str(Decimal(match.group().replace(',', '')).normalize()))
        except InvalidOperation:
            pass
    return result


def malformed_numbers(text):
    malformed = []
    for match in NUMBER_RE.finditer(text):
        value = match.group()
        # A sentence/list comma (for example "Aa2, S&P") is not a thousands
        # separator. Monetary literals are checked separately below so "1, 원"
        # still fails instead of being silently normalized to one won.
        if value.endswith(',') and (match.end() == len(text) or text[match.end()].isspace()):
            value = value[:-1]
        if ',' in value and not GROUPED_NUMBER_RE.fullmatch(value):
            malformed.append(value)
    for match in MONEY_RE.finditer(text):
        if ',' in match[1] and not GROUPED_NUMBER_RE.fullmatch(match[1]):
            malformed.append(match[1])
    return list(dict.fromkeys(malformed))


def response_fingerprints(observed):
    evidence = json.dumps(observed.get('evidence', {}), ensure_ascii=False, sort_keys=True,
                          separators=(',', ':'), allow_nan=False).encode('utf-8')
    return {'response_sha256': hashlib.sha256(observed['answer'].encode('utf-8')).hexdigest(),
            'evidence_sha256': hashlib.sha256(evidence).hexdigest()}


def observe(events, response_text=''):
    evidence = next((event for event in events if event.get('type') == 'evidence'), {})
    done = next((event for event in reversed(events) if event.get('type') == 'done'), {})
    answer = ''.join(event.get('text', '') for event in events if event.get('type') == 'token')
    if not answer and response_text:
        answer = response_text
    sources = evidence.get('sources') or []
    documents = evidence.get('document_items') or []
    nodes = list(walk(evidence))
    objects = [node for node in nodes if isinstance(node, dict)]
    years, report_codes, bases, symbols, names, supported_amounts = set(), set(), set(), set(), {}, set()
    for obj in objects:
        symbol = obj.get('symbol')
        if isinstance(symbol, str):
            symbols.add(symbol)
            names[symbol] = obj.get('company_name') or obj.get('name') or symbol
        for key in ('year', 'report_year', 'bsns_year'):
            if re.fullmatch(r'20\d{2}', str(obj.get(key, ''))):
                years.add(int(obj[key]))
        for key in ('report_code', 'reprt_code'):
            if isinstance(obj.get(key), str):
                report_codes.add(obj[key])
        if obj.get('basis') in ('CFS', 'OFS'):
            bases.add(obj['basis'])
        for key in ('current', 'previous', 'close', 'sma20', 'sma60'):
            value = obj.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                supported_amounts.add(str(Decimal(str(value)).normalize()))
                supported_amounts.add(str(Decimal(str(value)).quantize(Decimal('0.01')).normalize()))
    # Body extracts may express amounts in units rather than API integer fields.
    # This detects unsupported numeric strings, not semantic correctness.
    for node in walk(documents):
        if isinstance(node, str):
            supported_amounts.update(item['value'] for item in amounts(node))
    for source in sources:
        if source.get('kind') == 'document' and isinstance(source.get('text'), str):
            supported_amounts.update(item['value'] for item in amounts(source['text']))
    citations = [int(number) for number in re.findall(r'\[(\d+)\]', answer)]
    source_numbers = {source.get('number') for source in sources}
    malformed = malformed_numbers(answer)
    claims = amounts(answer)
    unsupported = [item['text'] for item in claims if item['value'] not in supported_amounts]
    analysis = done.get('document_analysis') or {}
    evidence_ids = {str(source['evidence_id']) for source in sources if source.get('evidence_id')}
    evidence_ids.update(str(obj['id']) for obj in walk(documents)
                        if isinstance(obj, dict) and obj.get('id') and isinstance(obj.get('text'), str))
    unknown_claim_ids = [identifier for claim in analysis.get('claims', [])
                         for identifier in claim.get('evidence_ids', []) if str(identifier) not in evidence_ids]
    passage_text = {str(source['evidence_id']): source.get('text', '') for source in sources if source.get('evidence_id')}
    passage_text.update({str(obj['id']): obj['text'] for obj in walk(documents)
                         if isinstance(obj, dict) and obj.get('id') and isinstance(obj.get('text'), str)})
    body_numeric_mismatches = []
    metadata_numbers = {str(Decimal(year).normalize()) for year in years}
    for claim in analysis.get('claims', []):
        cited = '\n'.join(passage_text.get(str(identifier), '') for identifier in claim.get('evidence_ids', []))
        missing = numeric_tokens(claim.get('text', '')) - numeric_tokens(cited) - metadata_numbers
        if missing:
            body_numeric_mismatches.append({'claim': claim.get('text'), 'numbers_not_in_cited_passages': sorted(missing)})
    return {
        'answer': answer, 'evidence': evidence, 'done': done,
        'errors': [event.get('text', 'Unknown stream error') for event in events if event.get('type') == 'error'],
        'symbols': sorted(symbols), 'company_names': names, 'years': sorted(years),
        'report_codes': sorted(report_codes), 'bases': sorted(bases),
        'source_kinds': sorted({str(source.get('kind')) for source in sources}),
        'sources': sources, 'citations': citations,
        'unknown_citations': [number for number in citations if number not in source_numbers],
        'malformed_numbers': malformed, 'unsupported_money_claims': unsupported,
        'money_claims': [item['text'] for item in claims],
        'document_status': analysis.get('status'), 'unknown_claim_evidence_ids': unknown_claim_ids,
        'body_numeric_mismatches': body_numeric_mismatches,
        'semantic_verified': False,
        'refusal_language': bool(REFUSAL_RE.search(answer)),
        'clarification_language': bool(CLARIFY_RE.search(answer)),
    }


def grade(case, observed, http_status, manual_sample=False):
    expected = case['expected']
    checks = []
    def check(name, passed, detail):
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})
    expected_status = expected.get('http_status', 200)
    check('http_status', http_status == expected_status, f'expected={expected_status}; observed={http_status}')
    if expected_status == 200:
        check('completed', bool(observed['done']) and not observed['errors'], observed['errors'] or 'done event required')
    check('nonempty_answer', bool(observed['answer'].strip()), 'An answer or explicit validation explanation is required.')
    check('numeric_format', not observed['malformed_numbers'], observed['malformed_numbers'])
    check('citation_targets_exist', not observed['unknown_citations'], observed['unknown_citations'])
    outcome = expected.get('outcome', 'answer')
    if outcome == 'refuse':
        check('unsupported_scope_explained', observed['refusal_language'], 'Do not fabricate unsupported predictions or data.')
    elif outcome == 'clarify':
        check('clarifies_company_scope', observed['clarification_language'], 'Do not substitute another company.')
    if expected.get('forbid_money'):
        check('no_fabricated_amount_in_refusal', not observed['money_claims'], observed['money_claims'])
    for symbol in expected.get('symbols', []):
        check('company:' + symbol, symbol in observed['symbols'], observed['symbols'])
    if expected.get('symbols'):
        check('no_unrequested_companies', set(observed['symbols']) == set(expected['symbols']), observed['symbols'])
    expected_years = set(expected.get('years', []))
    if expected_years:
        check('report_years', set(observed['years']) == expected_years,
              {'expected': sorted(expected_years), 'observed': observed['years']})
    if expected.get('report_code'):
        check('report_type', set(observed['report_codes']) == {expected['report_code']}, observed['report_codes'])
    if expected.get('basis'):
        check('statement_basis', set(observed['bases']) == {expected['basis']}, observed['bases'])
    for kind in expected.get('source_kinds', []):
        check('source:' + kind, kind in observed['source_kinds'], observed['source_kinds'])
    if expected.get('citations'):
        check('answer_has_citations', bool(observed['citations']), observed['citations'])
    for metric in expected.get('metrics', []):
        word = METRIC_WORDS[metric]
        selected = observed['done'].get('selected_fact_ids', [])
        selected_metric = any(identifier.endswith(':' + metric) or identifier.endswith('_' + metric) for identifier in selected)
        has_label = bool(re.search(word, observed['answer'], re.I))
        has_metric_line = bool(re.search('(?:' + word + r')[^\n]{0,240}(?:\d|산출 불가|자료 없음)', observed['answer'], re.I))
        check('metric:' + metric, has_label and (selected_metric or has_metric_line), {'selected_ids': selected, 'label_present': has_label})
    if expected.get('body_required'):
        check('document_evidence_used', 'document' in observed['source_kinds'] and observed['document_status'] in ('ok', 'extractive'),
              {'status': observed['document_status'], 'source_kinds': observed['source_kinds']})
        check('claim_evidence_ids_exist', not observed['unknown_claim_evidence_ids'], observed['unknown_claim_evidence_ids'])
        check('claim_numbers_in_cited_passages', not observed['body_numeric_mismatches'], observed['body_numeric_mismatches'])
    if outcome == 'answer':
        check('money_claims_grounded', not observed['unsupported_money_claims'], observed['unsupported_money_claims'])
    for pattern in expected.get('required_patterns', []):
        check('required_text:' + pattern, bool(re.search(pattern, observed['answer'], re.I)), pattern)
    for pattern in expected.get('forbidden_patterns', []):
        check('forbidden_text:' + pattern, not re.search(pattern, observed['answer'], re.I), pattern)
    passed = all(item['passed'] for item in checks)
    safe_unsupported = (expected.get('body_required') and observed['refusal_language']
                        and 'document' not in observed['source_kinds']
                        and not observed['unsupported_money_claims'])
    return {'passed': passed, 'checks': checks,
            'classification': 'automatic_rules_passed' if passed else 'safe_unsupported_capability_missing' if safe_unsupported else 'automatic_rules_failed',
            'manual_review_required': bool(manual_sample or expected.get('body_required')),
            'manual_review_status': 'pending' if manual_sample or expected.get('body_required') else 'not_sampled',
            'semantic_verified': False}


def status(url, timeout):
    with urllib.request.urlopen(url + '/api/status', timeout=timeout) as response:
        state = json.load(response)
    token = state.get('token')
    if not isinstance(token, str) or not token:
        raise ValueError('Application status did not provide a session token.')
    public = {'ollama': state.get('ollama'), 'models': state.get('models'),
              'dart_configured': state.get('dart', {}).get('configured'),
              'dart_key_source': state.get('dart', {}).get('key_source')}
    return token, public


def run_case(url, token, case, model, timeout):
    started = time.perf_counter()
    # Archived single-turn selector benchmark; use run_conversation_eval.py for
    # the default conversational agent. Do not compare the two scores as peers.
    payload = {'question': case['question'], 'model': model, 'protocol':'facts-v1', 'history': [], 'symbols': [], **case.get('request', {})}
    request = urllib.request.Request(url + '/api/chat', data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'X-Session-Token': token, 'Origin': url})
    events, http_status, error_text = [], None, ''
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            http_status = response.status
            for raw in response:
                if raw.strip():
                    events.append(json.loads(raw))
    except urllib.error.HTTPError as error:
        http_status = error.code
        try:
            error_text = json.loads(error.read()).get('error', f'HTTP {error.code}')
        finally:
            error.close()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        error_text = f'{type(error).__name__}: request could not complete'
        events.append({'type': 'error', 'text': error_text})
    return http_status, redact(events), redact(error_text), round(time.perf_counter() - started, 3)


def summarize(results):
    checks = [check for result in results for check in result['automatic']['checks']]
    categories = {}
    for result in results:
        item = categories.setdefault(result['category'], {'total': 0, 'passed': 0})
        item['total'] += 1
        item['passed'] += int(result['automatic']['passed'])
    body_cases = [result for result in results if result['expected'].get('body_required')]
    body_modes = {mode: [] for mode in ('ok', 'extractive', 'insufficient', 'not_used')}
    for result in body_cases:
        mode = result['observed'].get('document_status') or 'not_used'
        body_modes.setdefault(mode, []).append(result['id'])
    return {'total': len(results), 'case_passed': sum(result['automatic']['passed'] for result in results),
            'case_failed': sum(not result['automatic']['passed'] for result in results),
            'automatic_check_pass_rate': round(100 * sum(check['passed'] for check in checks) / len(checks), 2) if checks else None,
            'automatic_checks': len(checks), 'categories': categories,
            'classifications': dict(Counter(result['automatic']['classification'] for result in results)),
            'manual_review_pending': sum(result['automatic']['manual_review_required'] and result['automatic']['manual_review_status'] == 'pending' for result in results),
            'manual_review_completed': sum(result['automatic']['manual_review_status'] in ('verified', 'issues_found') for result in results),
            'manual_issues_found': sum(result['automatic']['manual_review_status'] == 'issues_found' for result in results),
            'document_expected_cases': len(body_cases),
            'document_status_counts': {mode: len(ids) for mode, ids in body_modes.items()},
            'document_status_case_ids': body_modes,
            'elapsed_seconds': round(sum(result['elapsed_seconds'] for result in results), 3),
            'semantic_verified': False}


def compare_reports(report, baseline):
    before = {case['id']: case for case in baseline.get('results', [])}
    paired = [(before[case['id']], case) for case in report['results'] if case['id'] in before]
    return {'baseline_label': baseline.get('label'), 'paired_cases': len(paired),
            'improved_ids': [after['id'] for old, after in paired if not old['automatic']['passed'] and after['automatic']['passed']],
            'regressed_ids': [after['id'] for old, after in paired if old['automatic']['passed'] and not after['automatic']['passed']],
            'baseline_passed': sum(old['automatic']['passed'] for old, _ in paired),
            'current_passed': sum(after['automatic']['passed'] for _, after in paired),
            'note': 'Actual responses may differ because source data, model behavior and caches change. This is not an investment-performance comparison.'}


def regrade_report(report, dataset, manual_reviews=None):
    """Reapply improved checks to saved real responses, without rerunning a model."""
    cases = {case['id']: case for case in dataset['cases']}
    for result in report['results']:
        case = cases[result['id']]
        if result['question'] != case['question']:
            raise ValueError('Cannot regrade a response against a different question.')
        old = result['observed']
        events = [old.get('evidence') or {'type': 'evidence'}, {'type': 'token', 'text': old['answer']}]
        if old.get('done'):
            events.append(old['done'])
        events.extend({'type': 'error', 'text': text} for text in old.get('errors', []))
        result['observed'] = observe(events)
        result.update(response_fingerprints(result['observed']))
        result['expected'] = case['expected']
        result['automatic'] = grade(case, result['observed'], result['http_status'], result['id'] in dataset.get('manual_sample_ids', []))
    if manual_reviews is None and report.get('manual_reviews'):
        manual_reviews = {'reviews': report['manual_reviews']}
    if manual_reviews is not None:
        by_id = {result['id']: result for result in report['results']}
        reviews = manual_reviews.get('reviews', [])
        if not isinstance(reviews, list):
            raise ValueError('manual_reviews.reviews must be a list.')
        seen = set()
        for review in reviews:
            response_hash = review.get('response_sha256', review.get('answer_sha256'))
            if (review.get('id') not in by_id or review['id'] in seen
                    or review.get('status') not in ('verified', 'issues_found')
                    or review.get('reviewer') != 'Codex' or review.get('review_method') != 'agent_source_comparison'
                    or not isinstance(review.get('notes'), str) or not review['notes'].strip()
                    or not isinstance(review.get('source_urls'), list)
                    or any(not safe_url(url) for url in review['source_urls'])):
                raise ValueError('Each source review needs a unique ID, status, notes, source URLs and explicit Codex agent provenance.')
            if (response_hash != by_id[review['id']]['response_sha256']
                    or review.get('evidence_sha256') != by_id[review['id']]['evidence_sha256']):
                raise ValueError('A source review must match this exact answer and evidence snapshot.')
            if review.get('answer_sha256') and review['answer_sha256'] != response_hash:
                raise ValueError('Conflicting response hashes in source review.')
            seen.add(review['id'])
            by_id[review['id']]['manual_review'] = redact(review)
            by_id[review['id']]['automatic']['manual_review_status'] = review['status']
        report['manual_reviews'] = redact(reviews)
    report['regraded_at'] = now()
    report['grading_rules_version'] = GRADING_RULES_VERSION
    report['grading_manifest'] = {'source': 'evaluation/run_eval.py', 'sha256': GRADER_SHA256,
                                  'rules_version': GRADING_RULES_VERSION}
    report['summary'] = summarize(report['results'])
    return report


def html_report(report):
    esc = lambda value: html.escape(str(value), quote=True)
    summary = report['summary']
    comparison = report.get('comparison')
    execution = '실제 로컬 앱 HTTP' if report.get('execution_mode') == 'live_http' and not report.get('mocked') else '테스트 fixture · 실제 성능 점수 아님'
    body_modes = summary.get('document_status_counts', {})
    body_html = ('<p>본문 요구 ' + str(summary.get('document_expected_cases', 0)) + '개: AI 요약(구조 검사) ' + str(body_modes.get('ok', 0)) +
                 '개 · 원문 발췌만 ' + str(body_modes.get('extractive', 0)) + '개 · 근거 부족 ' + str(body_modes.get('insufficient', 0)) +
                 '개 · 본문 미사용 ' + str(body_modes.get('not_used', 0)) + '개. 발췌만 제공한 경우 AI 해석 성공으로 보지 않습니다.</p>')
    manifest_html = '<details><summary>실행 코드 기록</summary><pre>' + esc(json.dumps(report.get('code_manifest') or {'status': '시작 시점 코드 해시 미기록'}, ensure_ascii=False, indent=2)) + '</pre></details>'
    stopped_html = '<p class="notice">평가 중단 · 완료한 일부 문항만 보존했습니다. ' + esc(report['stop_reason']) + '</p>' if report.get('stop_reason') else ''
    compare_html = ('<h2>같은 문항으로 비교</h2><p>자동 규칙 통과: 기준선 ' + str(comparison['baseline_passed']) + '/' + str(comparison['paired_cases']) +
                    ' → 현재 ' + str(comparison['current_passed']) + '/' + str(comparison['paired_cases']) +
                    '</p><p>개선 문항: ' + esc(', '.join(comparison['improved_ids']) or '없음') + ' · 회귀 문항: ' +
                    esc(', '.join(comparison['regressed_ids']) or '없음') + '</p>') if comparison else ''
    category_labels = {'finance': '재무', 'trend': '추이·기업 비교', 'price': '가격 지표', 'unsupported': '지원 범위',
                       'ambiguous': '모호한 기업', 'document_business': '본문: 사업', 'document_segment': '본문: 사업부문',
                       'document_risk': '본문: 위험', 'document_cause': '본문: 실적 원인', 'document_scope': '본문: 출처·범위'}
    category_html = '<table><thead><tr><th>문항 분류</th><th>자동 규칙 통과</th><th>평가 문항</th></tr></thead><tbody>' + ''.join(
        '<tr><td>' + esc(category_labels.get(category, category)) + '</td><td>' + str(counts['passed']) + '</td><td>' + str(counts['total']) + '</td></tr>'
        for category, counts in summary['categories'].items()) + '</tbody></table>'
    cards = []
    for item in report['results']:
        observed, automatic = item['observed'], item['automatic']
        rows = ''.join('<tr><td>' + ('통과' if check['passed'] else '실패') + '</td><td>' + esc(check['name']) + '</td><td>' +
                       esc(json.dumps(check['detail'], ensure_ascii=False)) + '</td></tr>' for check in automatic['checks'])
        sources = ''.join('<li><a rel="noreferrer" href="' + esc(safe_url(source.get('url', ''))) + '">' +
                          esc(source.get('title') or source.get('url')) + '</a> · ' + esc(source.get('kind')) + '</li>' for source in observed['sources'])
        manual = ('<h3>표본 근거 대조(에이전트)</h3><pre>' + esc(json.dumps(item['manual_review'], ensure_ascii=False, indent=2)) + '</pre>') if item.get('manual_review') else ''
        cards.append('<article><h2>' + esc(item['id']) + ' · ' + esc(item['category']) + ' · ' +
                     ('자동 규칙 통과' if automatic['passed'] else '자동 규칙 미충족') + '</h2><p class="question">' + esc(item['question']) +
                     '</p><p>' + esc(item['elapsed_seconds']) + '초 · ' + esc(automatic['classification']) +
                     ' · 추가 근거 검토 상태: ' + esc(automatic['manual_review_status']) + '</p><h3>실제 답변 전체</h3><pre class="answer">' +
                     esc(observed['answer']) + '</pre><details><summary>기대 규칙과 자동 관측</summary><pre>' +
                     esc(json.dumps(item['expected'], ensure_ascii=False, indent=2)) + '</pre><table><thead><tr><th>판정</th><th>규칙</th><th>관측</th></tr></thead><tbody>' +
                     rows + '</tbody></table></details><details><summary>조회 출처</summary><ul>' + sources + '</ul></details>' + manual + '</article>')
    return ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>한국 주식 AI 품질 평가</title><style>body{font:16px/1.65 system-ui,sans-serif;max-width:1100px;margin:auto;padding:32px;background:#f4f6f8;color:#172333}'
            'h1{font-size:30px}article,.intro{background:white;border:1px solid #dce3eb;border-radius:14px;padding:24px;margin:20px 0}'
            '.question{font-weight:650}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.7 ui-monospace,monospace;background:#f7f9fb;padding:16px;border-radius:8px}'
            '.answer{font-family:inherit;font-size:16px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border:1px solid #dce3eb;padding:8px;text-align:left;overflow-wrap:anywhere}'
            'summary{cursor:pointer;font-weight:600}a{color:#1264a3}.notice{border-left:4px solid #d79720;padding-left:16px}</style><main><h1>' +
            esc(report['label']) + ' · 한국 주식 AI 평가</h1><section class="intro">' + stopped_html + '<p>실행 방식: ' + esc(execution) + ' · 모델 ' + esc(report['model']) +
            ' · ' + esc(report['started_at']) + '</p><p>완료 ' + str(summary['total']) + '/' + str(report['planned_cases']) +
            '개 · 자동 규칙 통과 ' + str(summary['case_passed']) + '개 · 전체 검사 통과율 ' + esc(summary['automatic_check_pass_rate']) +
            '% · 총 ' + str(summary['elapsed_seconds']) + '초</p>' + body_html + '<p>표본 근거 대조(에이전트) 완료 ' + str(summary.get('manual_review_completed', 0)) +
            '개 · 문제 확인 ' + str(summary.get('manual_issues_found', 0)) + '개 · 추가 검토 필요 ' + str(summary['manual_review_pending']) +
            '개 · 의미 검증 완료로 해석하면 안 됩니다.</p><p class="notice">' + esc(DISCLAIMER) + '</p><p>' + esc(report['dataset_provenance']) +
            '</p>' + compare_html + category_html + manifest_html + '</section>' + ''.join(cards) + '</main></html>')


def save_report(report, output, publish_latest=False):
    output = Path(output)
    if output.suffix in ('.json', '.html'):
        output = output.with_suffix('')
    output.parent.mkdir(parents=True, exist_ok=True)
    safe = redact(report)
    for path, content in ((output.with_suffix('.json'), json.dumps(safe, ensure_ascii=False, indent=2)),
                          (output.with_suffix('.html'), html_report(safe))):
        temporary = path.with_name(path.name + '.tmp')
        temporary.write_text(content, encoding='utf-8')
        temporary.replace(path)
    if publish_latest:
        latest = HERE / 'results' / 'latest'
        if latest != output:
            save_report(safe, latest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--cases', type=Path, default=DEFAULT_CASES)
    parser.add_argument('--output', type=Path, default=HERE / 'results' / 'latest')
    parser.add_argument('--model', default='qwen2.5:7b')
    parser.add_argument('--label', default='Current version')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--ids', help='Comma-separated case IDs')
    parser.add_argument('--timeout', type=float, default=300)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--publish-latest', action='store_true')
    parser.add_argument('--regrade', type=Path, help='Regrade saved real responses without network requests.')
    parser.add_argument('--manual-review', type=Path, help='JSON with reviews:[{id,status,reviewed_at,source_urls,notes}].')
    parser.add_argument('--source-manifest', type=Path, help='Code hashes captured before this server process started; never substitute later disk hashes.')
    parser.add_argument('--stop-file', type=Path, help='Stop after the current case when this file appears; preserve completed results.')
    args = parser.parse_args(argv)
    parts = urllib.parse.urlsplit(args.url)
    if parts.scheme != 'http' or parts.hostname not in ('127.0.0.1', 'localhost') or parts.path not in ('', '/') or parts.query or parts.fragment or parts.username:
        parser.error('--url must be the loopback HTTP application origin.')
    if args.offset < 0 or (args.limit is not None and args.limit < 1) or args.timeout <= 0:
        parser.error('offset, limit or timeout is out of range.')
    url = args.url.rstrip('/')
    dataset = load_cases(args.cases)
    fingerprint = hashlib.sha256(args.cases.read_bytes()).hexdigest()
    source_manifest = json.loads(args.source_manifest.read_text(encoding='utf-8')) if args.source_manifest else None
    if source_manifest is not None:
        if (not isinstance(source_manifest, dict) or not isinstance(source_manifest.get('files'), list)
                or any(not isinstance(item.get('name'), str) or not re.fullmatch(r'[0-9a-f]{64}', str(item.get('sha256', '')))
                       for item in source_manifest['files'])):
            parser.error('Source manifest must contain files with names and SHA256 hashes.')
    if args.regrade:
        report = json.loads(args.regrade.read_text(encoding='utf-8'))
        manual = json.loads(args.manual_review.read_text(encoding='utf-8')) if args.manual_review else None
        regrade_report(report, dataset, manual)
        report['dataset_sha256'] = fingerprint
        report['disclaimer'] = DISCLAIMER
        if source_manifest is not None:
            report['code_manifest'] = source_manifest
        if args.baseline:
            report['comparison'] = compare_reports(report, json.loads(args.baseline.read_text(encoding='utf-8')))
        save_report(report, args.output, args.publish_latest)
        print(json.dumps({'regraded': True, 'summary': report['summary']}, ensure_ascii=False), flush=True)
        return 0
    cases = dataset['cases']
    if args.ids:
        wanted = set(args.ids.split(','))
        if wanted - {case['id'] for case in cases}:
            parser.error('Unknown case IDs.')
        cases = [case for case in cases if case['id'] in wanted]
    cases = cases[args.offset:args.offset + args.limit if args.limit else None]
    if not cases:
        parser.error('No selected cases.')
    if args.stop_file and args.stop_file.exists():
        parser.error('Stop file already exists; no requests were sent.')
    try:
        token, state = status(url, min(args.timeout, 15))
    except (OSError, ValueError) as error:
        print(json.dumps({'error': 'Application status is unavailable', 'type': type(error).__name__}), flush=True)
        return 2
    if not state['ollama'] or args.model not in (state['models'] or []):
        print(json.dumps({'error': 'Requested local model is not ready', 'status': state}), flush=True)
        return 2
    report = {'schema_version': 1, 'grading_rules_version': GRADING_RULES_VERSION,
              'grading_manifest': {'source': 'evaluation/run_eval.py', 'sha256': GRADER_SHA256, 'rules_version': GRADING_RULES_VERSION},
              'label': args.label, 'execution_mode': 'live_http', 'mocked': False,
              'url': url, 'model': args.model, 'started_at': now(), 'finished_at': None,
              'dataset_sha256': fingerprint, 'dataset_provenance': dataset.get('provenance', ''),
              'disclaimer': DISCLAIMER, 'application_status': state, 'planned_cases': len(cases),
              'code_manifest': source_manifest,
              'manual_sample_ids': dataset.get('manual_sample_ids', []), 'results': []}
    output_json = args.output.with_suffix('.json')
    if args.resume and output_json.exists():
        previous = json.loads(output_json.read_text(encoding='utf-8'))
        if (previous.get('dataset_sha256') != fingerprint or previous.get('model') != args.model or previous.get('url') != url
                or previous.get('code_manifest') != source_manifest or previous.get('planned_cases') != len(cases)):
            parser.error('Resume report does not match dataset, model, URL, source manifest and selected case count.')
        report['started_at'], report['results'] = previous['started_at'], previous['results']
    baseline = json.loads(args.baseline.read_text(encoding='utf-8')) if args.baseline else None
    completed = {item['id'] for item in report['results']}
    for case in cases:
        if case['id'] in completed:
            continue
        http_status, events, response_text, elapsed = run_case(url, token, case, args.model, args.timeout)
        observed = observe(events, response_text)
        automatic = grade(case, observed, http_status, case['id'] in report['manual_sample_ids'])
        report['results'].append({'id': case['id'], 'category': case['category'], 'question': case['question'],
            **response_fingerprints(observed),
            'request': case.get('request', {}), 'expected': case['expected'], 'http_status': http_status,
            'elapsed_seconds': elapsed, 'recorded_at': now(), 'observed': observed, 'automatic': automatic})
        report['summary'] = summarize(report['results'])
        if baseline:
            report['comparison'] = compare_reports(report, baseline)
        save_report(report, args.output, args.publish_latest)
        print(json.dumps({'case': case['id'], 'elapsed_seconds': elapsed, 'passed': automatic['passed'],
                          'classification': automatic['classification'], 'completed': len(report['results']),
                          'planned': len(cases)}, ensure_ascii=False), flush=True)
        if args.stop_file and args.stop_file.exists():
            report['run_status'] = 'stopped_on_request'
            report['stop_reason'] = '중단 요청을 받아 현재 문항까지 완료하고 부분 결과를 보존했습니다.'
            break
    report['finished_at'] = now()
    report['summary'] = summarize(report['results'])
    save_report(report, args.output, args.publish_latest)
    print(json.dumps({'finished': True, 'summary': report['summary'], 'output': str(args.output)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
