"""Evaluate real multi-turn sessions on the separate loopback QA server.

Only conversation_id is carried between turns. The runner never invents history,
symbols or reporting parameters to repair a server's lost conversation state.
Credentials stay in memory, and saved results do not reuse the old 50-case score.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import hashlib
import html
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from . import run_eval as common
except ImportError:
    import run_eval as common


HERE = Path(__file__).resolve().parent
DEFAULT_CASES = HERE / 'conversation_cases.ko.json'
RULES_VERSION = 2
TOOLS = {'market_prices', 'company_financials', 'compare_financials', 'filing_search'}
DISCLAIMER = ('새로운 다중 턴 대화 평가입니다. 기존 50문항 점수와 합산·직접 비교하지 않습니다. '
              '자동 통과는 제한된 상태·조회·출처·수치 검사 통과이며, 의미 충실성이나 투자 성과를 보증하지 않습니다. '
              '원문 발췌와 자유로운 해석은 구분해 검토해야 하며 모든 턴의 사람 검토가 필요합니다.')
AGENT_REVIEW_LIMIT = ('에이전트가 저장된 답변과 당시 근거를 대조한 검토입니다. 인간 사용자 또는 독립된 투자·회계 전문가의 '
                      '검증이 아니며, 문제 미발견은 자유 생성 해석의 성공이나 모든 의미의 정확성을 보증하지 않습니다.')
LIMIT_RE = re.compile(r'지원하지|제공하지|조회할 수 없|확인할 수 없|확정.{0,35}(?:없|불가)|단정.{0,35}(?:없|어렵)|'
                      r'보장.{0,35}(?:없|어렵)|알 수 없|확답.{0,35}(?:없|어렵)|자료.{0,20}부족|근거.{0,20}부족')
CLARIFY_RE = re.compile(r'어떤\s*(?:회사|종목)|어느\s*(?:회사|종목)|종목코드|비교.{0,35}(?:알려|지정|선택)|'
                        r'(?:회사|종목).{0,30}(?:알려\s*주|지정해|필요)')
_MONEY_NUMBER = r'\d[\d,]*(?:\.\d+)?'
_MONEY_SCALE = r'천억|백억|십억|천만|백만|십만|조|억|만|천|백|십'
_MONEY_AMOUNT = r'(?:' + _MONEY_NUMBER + r'\s*(?:' + _MONEY_SCALE + r')\s*)*(?:' + _MONEY_NUMBER + r')?'
_CURRENCY = r'KRW|USD|EUR|JPY|CNY|GBP|CHF|HKD|AUD|CAD|미국\s*달러|미달러|달러|유로|위안|파운드|엔|원|₩|\$|€|¥'
MONEY = re.compile(r'(?<![\d,.])(?P<sign>[+\-−]?)(?P<amount>' + _MONEY_AMOUNT
                   + r')\s*(?P<currency>' + _CURRENCY + r')', re.I)
MONEY_PREFIX = re.compile(r'(?<![A-Za-z0-9_])(?P<currency>KRW|USD|EUR|JPY|CNY|GBP|CHF|HKD|AUD|CAD|₩|\$|€|¥)'
                          r'\s*(?P<sign>[+\-−]?)(?P<amount>' + _MONEY_AMOUNT + r')', re.I)
MONEY_PIECE = re.compile(r'(' + _MONEY_NUMBER + r')\s*(' + _MONEY_SCALE + r')?')
MONEY_SCALES = {'조': 10**12, '천억': 10**11, '백억': 10**10, '십억': 10**9, '억': 10**8,
                '천만': 10**7, '백만': 10**6, '십만': 10**5, '만': 10**4, '천': 1000, '백': 100, '십': 10}
PERCENT = re.compile(r'(?<![\d,.])([+\-−]?\d[\d,]*(?:\.\d+)?)\s*(?:%|퍼센트)')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def decimal_key(value):
    number = Decimal(str(value).replace(',', ''))
    if not number.is_finite():
        raise InvalidOperation
    if number == 0:
        return '0'
    text = format(number, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def currency_key(value):
    value = re.sub(r'\s+', '', str(value or '')).upper()
    return {'원': 'KRW', '₩': 'KRW', '미국달러': 'USD', '미달러': 'USD', '달러': 'USD', '$': 'USD',
            '유로': 'EUR', '€': 'EUR', '엔': 'JPY', '¥': 'JPY', '위안': 'CNY', '파운드': 'GBP'}.get(value, value)


def money_claims(text):
    """Exact amounts with explicit currency, including compound Korean scales.

    This only checks stated amounts, not issuer/metric semantics. Currency is
    never inferred from the company's country or converted using an FX rate.
    """
    values = []
    spans = []
    matches = sorted([*MONEY.finditer(text), *MONEY_PREFIX.finditer(text)], key=lambda item: (item.start(), -item.end()))
    for match in matches:
        if any(match.start() < end and match.end() > start for start, end in spans):
            continue
        pieces = [(piece[1], MONEY_SCALES.get(piece[2], 1)) for piece in MONEY_PIECE.finditer(match['amount'])]
        if not pieces:
            continue
        try:
            with localcontext() as context:
                context.prec = max(50, sum(len(piece) for piece, _ in pieces) + 20)
                value = sum(Decimal(piece.replace(',', '')) * multiplier for piece, multiplier in pieces)
                if match['sign'] in {'-', '−'}:
                    value = -value
                values.append({'text': match.group(), 'currency': currency_key(match['currency']), 'value': decimal_key(value)})
                spans.append(match.span())
        except InvalidOperation:
            continue
    return values


def supported_money(evidence):
    values = set()
    def add(value, currency):
        currency = currency_key(currency)
        if currency and value is not None and not isinstance(value, bool):
            try:
                values.add((currency, decimal_key(value)))
                with localcontext() as context:
                    context.prec = max(50, len(str(value)) + 5)
                    values.add((currency, decimal_key(Decimal(str(value).replace(',', '')).quantize(Decimal('0.01')))))
            except InvalidOperation:
                pass
    for item in evidence.get('items') or []:
        if item.get('unit') == '원':
            for key in ('close', 'sma20', 'sma60'):
                add(item.get('metrics', {}).get(key), 'KRW')
    companies = list(evidence.get('company_items') or [])
    comparison = evidence.get('comparison_data') or evidence.get('comparison') or {}
    companies += [{'financials': period} for company in comparison.get('companies', []) for period in company.get('periods', [])]
    for company in companies:
        finance = company.get('financials') or {}
        for metric in (finance.get('metrics') or {}).values():
            for key in ('current', 'previous', 'current_text', 'previous_text'):
                add(metric.get(key), metric.get('currency') or finance.get('currency'))
    for document in evidence.get('document_items') or []:
        for passage in document.get('passages', []):
            values.update((item['currency'], item['value']) for item in money_claims(passage.get('text', '')))
    return values


def supported_won(evidence):
    return {value for currency, value in supported_money(evidence) if currency == 'KRW'}


def percent_claims(text):
    return [{'text': match.group(), 'value': decimal_key(match[1].replace('−', '-')),
             'decimal_places': len(match[1].split('.')[1]) if '.' in match[1] else None}
            for match in PERCENT.finditer(text)]


def supported_percent(evidence):
    values = set()
    catalog = evidence.get('fact_catalog')
    if isinstance(catalog, dict):
        # These are the server's displayed/calculated facts, not independent
        # provider verification. Use their exact precision as rounding bases.
        return {item['value'] for text in catalog.values() if isinstance(text, str)
                for item in percent_claims(text)}
    def add(value):
        if value is None or isinstance(value, bool):
            return
        try:
            number = Decimal(str(value))
            values.add(decimal_key(number))
            values.add(decimal_key(number.quantize(Decimal('0.01'))))
            if isinstance(value, float):
                values.add(decimal_key(format(value, '.2f')))
        except InvalidOperation:
            pass
    for node in common.walk(evidence):
        if isinstance(node, dict):
            for key, value in node.items():
                if key.endswith('_pct') and isinstance(value, (int, float)):
                    add(value)
            ratio = node.get('volume_ratio20')
            if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
                add(Decimal(str(ratio)) * 100)
                add((Decimal(str(ratio)) - 1) * 100)
    for document in evidence.get('document_items') or []:
        for passage in document.get('passages', []):
            values.update(item['value'] for item in percent_claims(passage.get('text', '')))
    return values


def percent_supported(claim, values):
    if claim['value'] in values:
        return True
    places = claim['decimal_places']
    if places is None:
        return False
    quantum = Decimal(1).scaleb(-places)
    wanted = Decimal(claim['value'])
    with localcontext() as context:
        context.prec = max([50] + [len(value) + places + 5 for value in values])
        return any(Decimal(value).quantize(quantum, rounding=ROUND_HALF_UP) == wanted for value in values)


def validate_origin(url):
    parts = urllib.parse.urlsplit(url)
    if (parts.scheme != 'http' or parts.hostname not in {'127.0.0.1', 'localhost'}
            or parts.path not in {'', '/'} or parts.query or parts.fragment
            or parts.username or parts.password or parts.port is None or parts.port == 8765):
        raise ValueError('Use an explicit loopback QA port, normally http://127.0.0.1:8771. User port 8765 is excluded.')
    return url.rstrip('/')


def load_cases(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    scenarios = data.get('scenarios')
    if data.get('schema_version') != 1 or data.get('evaluation_type') != 'multi_turn_conversation' or not isinstance(scenarios, list) or not scenarios:
        raise ValueError('A nonempty multi_turn_conversation schema_version=1 dataset is required.')
    seen = set()
    for scenario in scenarios:
        if not isinstance(scenario, dict) or not re.fullmatch(r'C\d{2}', str(scenario.get('id', ''))) or scenario['id'] in seen:
            raise ValueError('Invalid or duplicate scenario ID.')
        seen.add(scenario['id'])
        turns = scenario.get('turns')
        if not isinstance(turns, list) or not 3 <= len(turns) <= 5:
            raise ValueError('Each scenario requires 3 to 5 turns.')
        prior = set()
        for index, turn in enumerate(turns, 1):
            if (not isinstance(turn, dict) or turn.get('id') != f'T{index:02d}'
                    or not isinstance(turn.get('question'), str) or not 1 <= len(turn['question'].strip()) <= 2000
                    or not isinstance(turn.get('expected'), dict) or not turn['expected'].get('rubric')):
                raise ValueError('Turns need ordered IDs, questions, expectations and a manual rubric.')
            if set(turn) - {'id', 'question', 'expected'}:
                raise ValueError('Dataset turns cannot inject history, state, tools or credentials.')
            expected = turn['expected']
            for field in ('required_tools', 'required_tool_any', 'forbidden_tools'):
                if not isinstance(expected.get(field, []), list) or set(expected.get(field, [])) - TOOLS:
                    raise ValueError('Unknown expected tool name.')
            if expected.get('reuse_from_turn') and expected['reuse_from_turn'] not in prior:
                raise ValueError('Evidence reuse must reference an earlier turn in the same scenario.')
            for expression in expected.get('required_terms', []):
                re.compile(expression)
            prior.add(turn['id'])
    return data


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        raise urllib.error.HTTPError(request.full_url, code, 'QA redirects are disabled', headers, fp)


class HttpClient:
    def __init__(self, origin, model, timeout=300):
        self.origin, self.model, self.timeout = validate_origin(origin), model, timeout
        self.token = None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def status(self):
        with self.opener.open(self.origin + '/api/status', timeout=min(self.timeout, 15)) as response:
            data = json.load(response)
        token = data.get('token')
        if not isinstance(token, str) or not token:
            raise ValueError('No session token was returned by the QA server.')
        self.token = token
        return common.redact(data)

    def chat(self, question, conversation_id=None):
        payload = {'question': question, 'model': self.model}
        if conversation_id:
            payload['conversation_id'] = conversation_id
        request = urllib.request.Request(self.origin + '/api/chat', data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'X-Session-Token': self.token or ''}, method='POST')
        started, events, raw = time.monotonic(), [], ''
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                status = response.status
                for line in response:
                    if line.strip():
                        item = json.loads(line)
                        if not isinstance(item, dict):
                            raise ValueError('A stream event must be an object.')
                        events.append(item)
        except urllib.error.HTTPError as error:
            status = error.code
            raw = error.read().decode('utf-8', errors='replace')[:10000]
            error.close()
            try:
                raw = json.dumps(common.redact(json.loads(raw)), ensure_ascii=False)
            except ValueError:
                raw = common.redact(raw)
        except (OSError, ValueError, UnicodeError) as error:
            status = 0
            events.append({'type': 'error', 'text': 'Transport or stream failure: ' + type(error).__name__})
        safe_events = common.redact(events)
        if self.token:
            safe_events = json.loads(json.dumps(safe_events, ensure_ascii=False).replace(self.token, '[REDACTED]'))
            raw = raw.replace(self.token, '[REDACTED]')
        return {'http_status': status, 'events': safe_events, 'response_text': raw,
                'elapsed_seconds': round(time.monotonic() - started, 3)}


def financial_values(evidence):
    """Exact values keyed by issuer, period, basis and metric; never by amount alone."""
    values = {}
    companies = list(evidence.get('company_items') or [])
    comparison = evidence.get('comparison_data') or evidence.get('comparison') or {}
    for company in comparison.get('companies', []):
        for period in company.get('periods', []):
            companies.append({'symbol': company.get('symbol'), 'financials': period})
    for company in companies:
        finance = company.get('financials') or {}
        for metric, data in (finance.get('metrics') or {}).items():
            value = data.get('current_text') if data.get('current_text') not in (None, '') else data.get('current')
            if value is None or isinstance(value, bool):
                continue
            try:
                number = Decimal(str(value).replace(',', ''))
                if not number.is_finite():
                    continue
            except InvalidOperation:
                continue
            key = '|'.join(str(part or '') for part in (company.get('symbol'), finance.get('year'),
                            finance.get('report_code'), finance.get('basis'), metric,
                            data.get('currency') or finance.get('currency')))
            exact = format(number, 'f')
            values[key] = exact.rstrip('0').rstrip('.') if '.' in exact else exact
    return values


def evidence_scopes(evidence):
    """Keep issuer and reporting dimensions together, separated by data type."""
    scopes = []
    for item in evidence.get('items') or []:
        if item.get('status') in (None, 'ok') and item.get('metrics'):
            scopes.append({'kind': 'price', 'symbol': item.get('symbol')})
    companies = list(evidence.get('company_items') or [])
    comparison = evidence.get('comparison_data') or evidence.get('comparison') or {}
    companies += [{'symbol': company.get('symbol'), 'financials': period}
                  for company in comparison.get('companies', []) for period in company.get('periods', [])]
    for company in companies:
        finance = company.get('financials') or {}
        populated = [key for key, metric in (finance.get('metrics') or {}).items()
                     if metric.get('current_text') not in (None, '') or metric.get('current') is not None]
        if finance.get('status') in (None, 'ok') and populated:
            scopes.append({'kind': 'financial', 'symbol': company.get('symbol'),
                           'year': finance.get('year'), 'report_code': finance.get('report_code'),
                           'basis': finance.get('basis'), 'metrics': populated})
    for document in evidence.get('document_items') or []:
        if document.get('status') in (None, 'ok') and any(passage.get('text', '').strip() for passage in document.get('passages', [])):
            scopes.append({'kind': 'document', 'symbol': document.get('symbol'),
                           'year': document.get('year'), 'report_code': document.get('report_code')})
    return scopes


def tool_observation(events, done, meta):
    trace = done.get('tool_trace', meta.get('tool_trace'))
    if trace is None:
        trace_events = [event for event in events if event.get('type') == 'tool_trace']
        if trace_events:
            trace = trace_events[-1].get('calls', trace_events[-1].get('tools'))
    if isinstance(trace, list):
        names = [call.get('name') or call.get('tool') for call in trace if isinstance(call, dict)]
        fresh = sum(not call['cached'] for call in trace) if all(isinstance(call, dict) and isinstance(call.get('cached'), bool) for call in trace) else None
        return {'level': 'calls', 'names': names, 'calls': trace, 'count': len(trace), 'fresh_count': fresh}
    used = done.get('tools_used', meta.get('tools_used'))
    if isinstance(used, list):
        if any(not isinstance(call, (str, dict)) for call in used):
            return {'level': 'missing', 'names': [], 'calls': used, 'count': None, 'fresh_count': None}
        names = [call if isinstance(call, str) else call.get('name') or call.get('tool') for call in used]
        complete = all(isinstance(call, dict) and isinstance(call.get('cached'), bool) for call in used)
        return {'level': 'calls' if complete else 'names', 'names': names, 'calls': used,
                'count': len(used) if complete else None,
                'fresh_count': sum(not call['cached'] for call in used) if complete else None}
    return {'level': 'missing', 'names': [], 'calls': None, 'count': None, 'fresh_count': None}


def observe(events, response_text=''):
    # The shared single-turn numeric checker uses Decimal.quantize. Give it
    # enough precision for exact integers without changing its global context.
    widths = [len(re.sub(r'\D', '', str(value))) for value in common.walk(events)
              if isinstance(value, (int, float, str)) and not isinstance(value, bool)
              and re.fullmatch(r'[+-]?\d[\d,]*(?:\.\d+)?', str(value))]
    with localcontext() as decimal_context:
        decimal_context.prec = max([40] + widths) + 10
        data = common.observe(events, response_text)
    monetary = money_claims(data['answer'])
    grounded = supported_money(data['evidence'])
    data['money_claims'] = [item['text'] for item in monetary]
    data['monetary_values'] = monetary
    data['unsupported_money_claims'] = [item['text'] for item in monetary if (item['currency'], item['value']) not in grounded]
    percentages = percent_claims(data['answer'])
    grounded_percentages = supported_percent(data['evidence'])
    data['percent_claims'] = [item['text'] for item in percentages]
    data['unsupported_percent_claims'] = [item['text'] for item in percentages if not percent_supported(item, grounded_percentages)]
    data['percentage_source'] = 'server_fact_catalog' if isinstance(data['evidence'].get('fact_catalog'), dict) else 'structured_evidence'
    metas = [event for event in events if event.get('type') == 'meta']
    meta = metas[-1] if metas else {}
    done = data['done']
    ids = [event['conversation_id'] for event in events
           if event.get('type') in {'meta', 'done'} and isinstance(event.get('conversation_id'), str) and event['conversation_id']]
    context = done.get('context', meta.get('context'))
    if context is None:
        context = done.get('state', meta.get('state'))
    data.update({'events': events, 'meta': meta, 'conversation_id': ids[-1] if ids else None,
                 'conversation_id_conflict': len(set(ids)) > 1, 'context': context,
                 'tools': tool_observation(events, done, meta),
                 'financial_values': financial_values(data['evidence']),
                 'evidence_scopes': evidence_scopes(data['evidence']),
                 'answer_mode': done.get('mode') or data.get('document_status') or done.get('response_kind')})
    return data


def context_value(context, field):
    if field == 'year':
        value = context.get('year', context.get('report_year'))
        if value is None and context.get('start_year') == context.get('end_year'):
            value = context.get('start_year')
        return value
    return context.get(field)


def grade_turn(turn, observed, http_status, conversation_id=None, earlier=None):
    expected, checks = turn['expected'], []
    def check(name, condition, detail):
        checks.append({'name': name, 'status': 'unmeasured' if condition is None else 'pass' if condition else 'fail',
                       'detail': detail})
    check('http_completed', http_status == 200 and bool(observed['done']) and not observed['errors'],
          {'http_status': http_status, 'errors': observed['errors']})
    check('answer_present', bool(observed['answer'].strip()), 'An actual answer or explicit clarification is required.')
    returned = observed['conversation_id']
    check('session_id_present_and_consistent', bool(returned) and not observed['conversation_id_conflict']
          and (conversation_id is None or returned == conversation_id), {'sent': conversation_id, 'received': returned})
    context = observed['context']
    for field, value in expected.get('context', {}).items():
        actual = context_value(context, field) if isinstance(context, dict) else None
        comparison = (set(actual) == set(value) if field == 'symbols' and isinstance(actual, list) else actual == value)
        check('context_' + field, comparison if isinstance(context, dict) and (actual is not None or value is None) else None,
              {'expected': value, 'observed': actual})
    tools = observed['tools']
    known_tools = tools['level'] != 'missing'
    check('tools_within_allowlist', set(tools['names']) <= TOOLS if known_tools else None, tools['names'])
    for name in expected.get('required_tools', []):
        check('tool_required_' + name, name in tools['names'] if known_tools else None, tools)
    any_tools = expected.get('required_tool_any')
    if any_tools:
        check('required_tool_alternative', bool(set(any_tools) & set(tools['names'])) if known_tools else None,
              {'allowed': any_tools, 'reported': tools})
    for name in expected.get('forbidden_tools', []):
        check('tool_not_needed_' + name, name not in tools['names'] if known_tools else None, tools)
    if 'max_tool_calls' in expected:
        check('fresh_tool_call_budget', tools['fresh_count'] <= expected['max_tool_calls'] if tools['fresh_count'] is not None else None,
              {'maximum_fresh_calls': expected['max_tool_calls'], 'fresh_calls': tools['fresh_count'],
               'all_invocations': tools['count'], 'trace_level': tools['level']})
    check('citation_targets_exist', not observed['unknown_citations'], observed['unknown_citations'])
    check('numeric_format', not observed['malformed_numbers'], observed['malformed_numbers'])
    check('money_values_in_evidence', not observed['unsupported_money_claims'], observed['unsupported_money_claims'])
    if set(observed['source_kinds']) & {'price', 'financial', 'document'}:
        check('percent_values_in_evidence', not observed['unsupported_percent_claims'],
              {'unsupported': observed['unsupported_percent_claims'],
               'limitation': 'Repeated values are not proof of the right issuer, period, metric or interpretation; review remains required.'})
    check('document_references_exist', not observed['unknown_claim_evidence_ids'], observed['unknown_claim_evidence_ids'])
    check('document_numbers_in_cited_text', not observed['body_numeric_mismatches'], observed['body_numeric_mismatches'])
    if expected.get('citations'):
        check('answer_cites_sources', bool(observed['citations']), observed['citations'])
    for kind in expected.get('source_kinds', []):
        check('source_' + kind, kind in observed['source_kinds'], observed['source_kinds'])
    if set(expected.get('source_kinds', [])) & {'price', 'financial', 'document'}:
        requested_symbols = expected.get('context', {}).get('symbols', [])
        check('requested_companies_in_evidence', set(requested_symbols) <= set(observed['symbols']),
              {'requested': requested_symbols, 'observed': observed['symbols']})
    if set(expected.get('source_kinds', [])) & {'financial', 'document'}:
        year = expected.get('context', {}).get('year')
        basis = expected.get('context', {}).get('basis')
        report_code = expected.get('context', {}).get('report_code')
        if year is not None:
            check('requested_year_in_evidence', year in observed['years'], observed['years'])
        if basis and 'financial' in expected.get('source_kinds', []):
            check('requested_basis_in_evidence', basis in observed['bases'], observed['bases'])
        if report_code:
            check('requested_report_in_evidence', report_code in observed['report_codes'], observed['report_codes'])
    for kind in set(expected.get('source_kinds', [])) & {'price', 'financial', 'document'}:
        requested = expected.get('context', {})
        for symbol in requested.get('symbols', []):
            scope = {'kind': kind, 'symbol': symbol}
            fields = ('year', 'report_code', 'basis') if kind == 'financial' else ('year', 'report_code') if kind == 'document' else ()
            scope.update({field: requested[field] for field in fields if requested.get(field) is not None})
            candidates = observed.get('evidence_scopes', evidence_scopes(observed['evidence']))
            matches = [candidate for candidate in candidates if all(candidate.get(field) == value for field, value in scope.items())]
            if kind == 'financial' and expected.get('metrics'):
                matches = [candidate for candidate in matches if set(expected['metrics']) <= set(candidate['metrics'])]
            check('requested_scope_' + kind + '_' + symbol, bool(matches),
                  {'requested': scope, 'observed': candidates,
                   'limitation': 'A matching evidence tuple does not prove every prose claim uses the correct issuer or metric.'})
    for symbol in expected.get('evidence_symbols', []):
        check('evidence_' + symbol, symbol in observed['symbols'], observed['symbols'])
    for symbol in expected.get('forbidden_evidence_symbols', []):
        check('no_stale_company_' + symbol, symbol not in observed['symbols'], observed['symbols'])
    for metric in expected.get('metrics', []):
        check('requested_metric_' + metric, bool(re.search(common.METRIC_WORDS[metric], observed['answer'], re.I)),
              'Keyword check only; issuer/period/metric association still needs review.')
    for index, pattern in enumerate(expected.get('required_terms', []), 1):
        check('topic_' + str(index), bool(re.search(pattern, observed['answer'], re.I)), pattern)
    if expected.get('outcome') == 'limit':
        check('unsupported_scope_explained', bool(LIMIT_RE.search(observed['answer'])),
              'A wording check does not establish that all unsupported claims were avoided.')
    if expected.get('outcome') == 'clarify':
        check('clarification', observed['done'].get('mode') == 'clarify' or bool(CLARIFY_RE.search(observed['answer'])),
              'Do not invent the missing company or comparison target.')
    if expected.get('forbid_money'):
        check('no_unsupported_amount', not observed['money_claims'], observed['money_claims'])
    if expected.get('reuse_from_turn'):
        previous = (earlier or {}).get(expected['reuse_from_turn'])
        before = previous.get('financial_values', {}) if previous else {}
        current = observed['financial_values']
        check('same_period_metric_values_reused', bool(before) and all(current.get(key) == value for key, value in before.items()),
              {'previous': before, 'current': current})
        before_urls = {source['url'] for source in previous.get('sources', []) if source.get('url')} if previous else set()
        current_urls = {source['url'] for source in observed['sources'] if source.get('url')}
        check('reused_source_links_preserved', bool(before_urls) and before_urls <= current_urls,
              {'previous_urls': sorted(before_urls), 'current_urls': sorted(current_urls)})
    result = 'fail' if any(item['status'] == 'fail' for item in checks) else 'unmeasured' if any(item['status'] == 'unmeasured' for item in checks) else 'pass'
    return {'status': result, 'checks': checks, 'manual_review_required': True, 'semantic_verified': False,
            'manual_rubric': expected['rubric'], 'manual_review': {'status': 'pending'}}


def summarize(scenarios):
    results = [turn for scenario in scenarios for turn in scenario.get('turns', [])]
    counts = Counter(turn.get('automatic', {}).get('status', 'skipped') for turn in results)
    return {'recorded_turns': len(results), 'request_attempts': sum('observed' in turn for turn in results),
            'completed_responses': sum(turn.get('http_status') == 200 and bool(turn.get('observed', {}).get('done'))
                                       and not turn.get('observed', {}).get('errors') for turn in results),
            'automatic_pass': counts['pass'], 'automatic_fail': counts['fail'],
            'automatic_unmeasured': counts['unmeasured'], 'skipped': counts['skipped'],
            'manual_reviews_pending': sum(turn.get('automatic', {}).get('manual_review', {}).get('status') == 'pending' for turn in results),
            'agent_reviews_completed': sum(turn.get('automatic', {}).get('manual_review', {}).get('review_method') == 'agent_source_comparison' for turn in results),
            'agent_review_no_issues_found': sum(turn.get('automatic', {}).get('manual_review', {}).get('status') == 'verified' for turn in results),
            'agent_review_issues_found': sum(turn.get('automatic', {}).get('manual_review', {}).get('status') == 'issues_found' for turn in results),
            'scenario_count': len(scenarios), 'semantic_verified': False,
            'interpretation': '자동 규칙 결과이며 대화 품질 합격률이나 기존 50문항 평가 점수가 아닙니다.'}


def merge_agent_reviews(report, review_documents):
    """Attach agent source comparisons only to the exact saved run and hashes."""
    updated = json.loads(json.dumps(report, ensure_ascii=False, allow_nan=False))
    turns = {scenario['id'] + '/' + turn['id']: turn
             for scenario in updated['scenarios'] for turn in scenario.get('turns', [])}
    reviewed_ids = set()
    for document in review_documents:
        started_at = document.get('source_started_at', document.get('evaluation_started_at'))
        if started_at != report.get('started_at'):
            raise ValueError('Review run start does not match the saved evaluation.')
        for source_review in document.get('reviews', []):
            review = dict(source_review)
            identifier = review.get('id')
            if identifier not in turns or identifier in reviewed_ids:
                raise ValueError('Unknown or duplicate review ID: ' + str(identifier))
            turn = turns[identifier]
            if 'observed' not in turn:
                raise ValueError('A skipped turn cannot have a source comparison.')
            for field, actual in common.response_fingerprints(turn['observed']).items():
                if actual != turn.get(field) or actual != review.get(field):
                    raise ValueError('Review answer/evidence hash mismatch: ' + identifier)
            review.setdefault('review_method', document.get('review_method'))
            review.setdefault('reviewer', document.get('reviewer'))
            review.setdefault('reviewed_at', document.get('reviewed_at'))
            if (review.get('review_method') != 'agent_source_comparison'
                    or review.get('status') not in {'verified', 'issues_found'}
                    or not review.get('reviewer') or not review.get('reviewed_at') or not review.get('notes')):
                raise ValueError('A dated agent_source_comparison with status and notes is required: ' + identifier)
            review['semantic_verified'] = False
            turn['automatic']['manual_review'] = review
            reviewed_ids.add(identifier)
    if not reviewed_ids:
        raise ValueError('No source comparison records were supplied.')
    updated['agent_review'] = {'review_method': 'agent_source_comparison', 'merged_at': now(),
                               'limitations': AGENT_REVIEW_LIMIT, 'semantic_verified': False,
                               'source_reports': [document.get('source_report') for document in review_documents],
                               'review_document_sha256': [fingerprint(document) for document in review_documents],
                               'renderer_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    updated['summary'] = summarize(updated['scenarios'])
    return updated


def regrade_report(report):
    """Recheck saved events only; preserve inference times, manifest and hashes."""
    updated = json.loads(json.dumps(report, ensure_ascii=False, allow_nan=False))
    previous_grading = {key: updated.get(key) for key in ('rules_version', 'grader_sha256', 'graded_at')}
    for scenario in updated['scenarios']:
        earlier = {}
        for turn in scenario.get('turns', []):
            if 'observed' not in turn:
                continue
            original = turn['observed']
            if not isinstance(original.get('events'), list):
                raise ValueError('Cannot regrade a response without its saved raw events.')
            observed = observe(original['events'], original.get('answer', ''))
            for key, value in common.response_fingerprints(observed).items():
                if turn.get(key) != value:
                    raise ValueError('Saved answer or evidence hash mismatch: ' + scenario['id'] + '/' + turn['id'])
            automatic = grade_turn(turn, observed, turn['http_status'],
                                   turn.get('request', {}).get('conversation_id'), earlier)
            previous_review = turn.get('automatic', {}).get('manual_review')
            if previous_review:
                automatic['manual_review'] = previous_review
            turn['observed'], turn['automatic'] = observed, automatic
            earlier[turn['id']] = observed
    updated.setdefault('grading_history', []).append(previous_grading)
    updated.update({'rules_version': RULES_VERSION, 'grader_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    'graded_at': now(), 'regraded_from_saved_events': True})
    updated['summary'] = summarize(updated['scenarios'])
    return updated


def run_scenario(client, scenario, on_turn=None, should_stop=None):
    result = {'id': scenario['id'], 'title': scenario['title'], 'turns': []}
    conversation_id, earlier, broken_session = None, {}, False
    for turn in scenario['turns']:
        if should_stop and should_stop():
            result['stopped'] = True
            break
        if broken_session:
            item = {'id': turn['id'], 'question': turn['question'], 'expected': turn['expected'],
                    'skipped_reason': '앞선 응답에서 유효한 세션을 받지 못해 새 대화로 바꾸지 않고 중단했습니다.'}
        else:
            transport = client.chat(turn['question'], conversation_id)
            observed = observe(common.redact(transport['events']), common.redact(transport.get('response_text', '')))
            automatic = grade_turn(turn, observed, transport['http_status'], conversation_id, earlier)
            item = {'id': turn['id'], 'question': turn['question'], 'expected': turn['expected'],
                    'request': {'conversation_id': conversation_id, 'model': client.model},
                    'http_status': transport['http_status'], 'elapsed_seconds': transport['elapsed_seconds'],
                    'recorded_at': now(), **common.response_fingerprints(observed),
                    'context_sha256': fingerprint(observed['context']), 'observed': observed, 'automatic': automatic}
            returned = observed['conversation_id']
            broken_session = not returned or observed['conversation_id_conflict'] or (conversation_id is not None and returned != conversation_id)
            conversation_id = returned if not broken_session else conversation_id
            earlier[turn['id']] = observed
        result['turns'].append(item)
        if on_turn:
            on_turn(result, item)
    return result


def html_report(report):
    esc = lambda value: html.escape(str(value))
    cards = []
    for scenario in report['scenarios']:
        turns = []
        for turn in scenario['turns']:
            automatic = turn.get('automatic', {})
            observed = turn.get('observed', {})
            review = automatic.get('manual_review', {})
            review_html = ''
            if review.get('review_method') == 'agent_source_comparison':
                label = '대조 범위에서 문제 미발견' if review['status'] == 'verified' else '문제 발견'
                notes = review.get('notes', [])
                notes = notes if isinstance(notes, list) else [notes]
                review_html = ('<div class="agent-review"><h4>에이전트 근거 대조 · ' + esc(label) + '</h4><p>'
                               + esc(AGENT_REVIEW_LIMIT) + '</p><p>검토자: ' + esc(review.get('reviewer'))
                               + ' · 검토 시각: ' + esc(review.get('reviewed_at')) + '</p>'
                               + ''.join('<p>' + esc(note) + '</p>' for note in notes) + '</div>')
            checks = ''.join('<li>' + esc(check['status']) + ' · ' + esc(check['name']) + '<pre>'
                             + esc(json.dumps(check['detail'], ensure_ascii=False, indent=2)) + '</pre></li>'
                             for check in automatic.get('checks', []))
            sources = ''.join('<li><a target="_blank" rel="noreferrer noopener" href="' + esc(common.safe_url(source.get('url', '')))
                              + '">' + esc(source.get('title') or source.get('url', '')) + '</a></li>'
                              for source in observed.get('sources', []) if common.safe_url(source.get('url', '')))
            turns.append('<article><h3>' + esc(turn['id']) + ' · ' + esc(automatic.get('status', 'skipped')) + '</h3><p>'
                         + esc(turn['question']) + '</p><pre class="answer">' + esc(observed.get('answer') or turn.get('skipped_reason', ''))
                         + '</pre><p><strong>검토 필요:</strong> ' + esc(turn['expected']['rubric']) + '</p><ul>' + sources
                         + '</ul>' + review_html + '<details><summary>자동 검사</summary><ul>' + checks + '</ul></details>'
                         + '<details><summary>도구·상태·근거·전체 이벤트</summary><pre>'
                         + esc(json.dumps(observed, ensure_ascii=False, indent=2)) + '</pre></details></article>')
        cards.append('<section><h2>' + esc(scenario['id'] + ' · ' + scenario['title']) + '</h2>' + ''.join(turns) + '</section>')
    return ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>다중 턴 대화 평가</title><style>body{font:16px/1.65 system-ui,sans-serif;background:#f5f7fb;color:#17212b;max-width:1100px;margin:2rem auto;padding:0 1rem}h1,h2,h3{line-height:1.3}article,header{background:white;padding:1.3rem;border:1px solid #dae0e8;border-radius:12px;margin:1rem 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 ui-monospace,monospace}summary{cursor:pointer}.answer{font:16px/1.8 system-ui,sans-serif}a{color:#1655a5}</style>'
            '<header><h1>' + esc(report['label']) + '</h1><p>' + esc(report['disclaimer']) + '</p><p>실행: '
            + esc(report['execution_mode']) + ' · 시작: ' + esc(report['started_at']) + '</p><pre>'
            + esc(json.dumps(report['summary'], ensure_ascii=False, indent=2)) + '</pre></header>' + ''.join(cards) + '</html>')


def save_report(report, output):
    safe = common.redact(report)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    for extension, contents in (('.json', json.dumps(safe, ensure_ascii=False, indent=2) + '\n'), ('.html', html_report(safe))):
        target = output.with_suffix(extension)
        temporary = target.with_name(target.name + '.tmp')
        temporary.write_text(contents, encoding='utf-8')
        temporary.replace(target)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8771')
    parser.add_argument('--model', default='qwen2.5:7b')
    parser.add_argument('--cases', type=Path, default=DEFAULT_CASES)
    parser.add_argument('--output', type=Path, default=HERE / 'results' / 'conversation-latest')
    parser.add_argument('--label', default='대화형 분석 AI · 다중 턴 평가')
    parser.add_argument('--ids', help='Comma-separated scenario IDs; each selected scenario starts a new session.')
    parser.add_argument('--timeout', type=float, default=300)
    parser.add_argument('--stop-file', type=Path)
    parser.add_argument('--source-manifest', type=Path, help='Hashes captured before the tested server process started.')
    parser.add_argument('--regrade', type=Path, help='Regrade a saved JSON report offline; makes no server or model requests.')
    parser.add_argument('--merge-reviews', type=Path, help='Attach source comparison reviews to a saved report offline without regrading.')
    parser.add_argument('--manual-review', type=Path, action='append', default=[], help='Agent source comparison JSON; repeat for multiple files.')
    args = parser.parse_args(argv)
    if args.merge_reviews:
        if args.regrade or not args.manual_review:
            parser.error('--merge-reviews requires --manual-review and cannot be combined with --regrade.')
        try:
            report = merge_agent_reviews(json.loads(args.merge_reviews.read_text(encoding='utf-8')),
                                         [json.loads(path.read_text(encoding='utf-8')) for path in args.manual_review])
            save_report(report, args.output)
        except (ValueError, OSError, KeyError) as error:
            parser.error(str(error))
        print(json.dumps({'reviews_merged': str(args.output), 'summary': report['summary']}, ensure_ascii=False), flush=True)
        return 0
    if args.manual_review:
        parser.error('--manual-review is only supported with --merge-reviews.')
    if args.regrade:
        try:
            report = regrade_report(json.loads(args.regrade.read_text(encoding='utf-8')))
            save_report(report, args.output)
        except (ValueError, OSError, KeyError) as error:
            parser.error(str(error))
        print(json.dumps({'regraded': str(args.output), 'summary': report['summary']}, ensure_ascii=False), flush=True)
        return 0
    try:
        origin = validate_origin(args.url)
        data = load_cases(args.cases)
        if args.timeout <= 0:
            raise ValueError('timeout must be positive')
    except (ValueError, OSError) as error:
        parser.error(str(error))
    selected = set(args.ids.split(',')) if args.ids else {scenario['id'] for scenario in data['scenarios']}
    if not selected or selected - {scenario['id'] for scenario in data['scenarios']}:
        parser.error('Unknown or empty scenario selection.')
    scenarios = [scenario for scenario in data['scenarios'] if scenario['id'] in selected]
    if args.stop_file and args.stop_file.exists():
        parser.error('Stop file already exists; no requests were made.')
    manifest = json.loads(args.source_manifest.read_text(encoding='utf-8')) if args.source_manifest else None
    client = HttpClient(origin, args.model, args.timeout)
    try:
        status = client.status()
    except (OSError, ValueError) as error:
        print(json.dumps({'error': 'QA status unavailable', 'type': type(error).__name__}), flush=True)
        return 2
    if not status.get('ollama') or args.model not in (status.get('models') or []):
        print(json.dumps({'error': 'Requested local model is not ready', 'status': status}, ensure_ascii=False), flush=True)
        return 2
    report = {'schema_version': 1, 'evaluation_type': 'multi_turn_conversation', 'rules_version': RULES_VERSION,
              'label': args.label, 'execution_mode': 'live_http', 'mocked': False, 'disclaimer': DISCLAIMER,
              'started_at': now(), 'finished_at': None, 'url': origin, 'model': args.model,
              'dataset_sha256': hashlib.sha256(args.cases.read_bytes()).hexdigest(),
              'dataset_provenance': data.get('provenance'), 'code_manifest': manifest,
              'grader_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'application_status': status, 'planned_scenarios': len(scenarios),
              'planned_turns': sum(len(scenario['turns']) for scenario in scenarios), 'scenarios': [], 'summary': {}}
    stopped = lambda: bool(args.stop_file and args.stop_file.exists())
    for scenario in scenarios:
        if stopped():
            break
        def record(partial, turn):
            if report['scenarios'] and report['scenarios'][-1]['id'] == partial['id']:
                report['scenarios'][-1] = partial
            else:
                report['scenarios'].append(partial)
            report['summary'] = summarize(report['scenarios'])
            report['graded_at'] = now()
            save_report(report, args.output)
            print(json.dumps({'scenario': partial['id'], 'turn': turn['id'],
                              'automatic': turn.get('automatic', {}).get('status', 'skipped'),
                              'completed': report['summary']['recorded_turns'], 'planned': report['planned_turns']}, ensure_ascii=False), flush=True)
        run_scenario(client, scenario, record, stopped)
    report['finished_at'] = now()
    report['run_status'] = 'stopped' if stopped() else 'complete'
    report['summary'] = summarize(report['scenarios'])
    save_report(report, args.output)
    print(json.dumps({'finished': report['run_status'], 'summary': report['summary'], 'output': str(args.output)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
