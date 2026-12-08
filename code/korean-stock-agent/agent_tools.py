"""Bounded, read-only evidence tools for the local conversational agent.

Only named application connectors can run. Arguments never become URLs, file
paths, SQL, shell commands, or credentials. This layer has no dialogue state;
the caller owns the turn budget, evidence reuse, and cross-call source numbers.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from decimal import Decimal, localcontext
import re

import dart
import filing_analysis
import filing_documents
import financials
import market
import research
import trend_research


_NAMES = {'market_prices', 'company_financials', 'compare_financials', 'filing_search'}
_TERMINAL = {'010', '011', '012', '020', '901', 'not_configured', 'settings_changed'}
_REPORTS = ['11011', '11013', '11012', '11014']
_ALL_FIELDS = '매출 영업이익 순이익 자산 부채 자본 영업이익률 순이익률 부채비율 매출 증가율 영업이익 증가율'
_SYMBOL_PATTERN = r'^(?:KOSPI|KOSDAQ|[0-9]{4}[0-9A-HJ-NP-TV-Z][0-9KLMN])$'
_COMPANY_PATTERN = r'^[0-9]{4}[0-9A-HJ-NP-TV-Z][0-9KLMN]$'
_ERROR_MESSAGES = {
    'network': '자료 제공처에 연결하지 못했습니다.',
    'budget_exceeded': '이번 자료 조회의 시간 한도에 도달했습니다.',
    '010': 'OpenDART 인증키가 유효하지 않습니다.',
    '011': 'OpenDART 인증키 사용이 중지되었습니다.',
    '012': 'OpenDART 인증키의 IP 접근 설정을 확인해 주세요.',
    '013': '요청한 자료가 없습니다.',
    '014': '요청한 공시 파일이 없습니다.',
    '020': 'OpenDART 요청 한도를 초과했습니다.',
    '021': 'OpenDART 회사 수 제한을 초과했습니다.',
    '100': 'OpenDART 조회 조건을 처리할 수 없습니다.',
    '101': 'OpenDART에서 요청을 허용하지 않았습니다.',
    '800': 'OpenDART가 시스템 점검 중입니다.',
    '900': 'OpenDART 자료를 처리하지 못했습니다.',
    '901': 'OpenDART 인증키 이용기간이 만료되었습니다.',
    'not_configured': 'OpenDART API 연결이 설정되지 않았습니다.',
    'settings_changed': '자료 조회 중 OpenDART 연결 설정이 변경되었습니다.',
    'company_not_found': '해당 종목코드의 DART 회사를 찾지 못했습니다. 보통주 코드를 확인해 주세요.',
    'mismatched_report': '자료의 회사·연도·보고서·재무제표 기준이 요청과 일치하지 않습니다.',
    'ambiguous_period': '보고서의 회계기간을 확정할 수 없습니다.',
    'superseded_filing': '철회 또는 정정 관계로 사용할 공시 원문을 확정할 수 없습니다.',
}


def _now_year():
    return datetime.now(market.KST).year


def tool_schemas():
    """Return fresh Ollama/OpenAI-style function descriptions, never secrets."""
    year = {'type': 'integer', 'minimum': 2015, 'maximum': _now_year()}
    report = {'type': 'string', 'enum': _REPORTS,
              'description': '11011 연간, 11013 1분기 누적, 11012 반기 누적, 11014 3분기 누적. 기본 연간.'}
    basis = {'type': 'string', 'enum': ['CFS', 'OFS'],
             'description': 'CFS 연결(기본), OFS 별도. 다른 기준으로 자동 교체하지 않는다.'}
    question = {'type': 'string', 'minLength': 1, 'maxLength': 1500}

    def schema(name, description, properties, required):
        return {'type': 'function', 'function': {'name': name, 'description': description,
                'parameters': {'type': 'object', 'properties': properties,
                               'required': required, 'additionalProperties': False}}}

    def symbols(maximum, companies=False):
        return {'type': 'array', 'minItems': 1, 'maxItems': maximum, 'uniqueItems': True,
                'items': {'type': 'string', 'pattern': _COMPANY_PATTERN if companies else _SYMBOL_PATTERN},
                'description': '종목코드 배열. 회사명 대신 정확한 종목코드를 사용한다.'}

    return deepcopy([
        schema('market_prices', '국내 지수·주식의 최신 확정 일봉과 가격 지표. 실시간 가격·뉴스·수급은 제공하지 않는다.',
               {'symbols': symbols(3)}, ['symbols']),
        schema('company_financials', '회사 1~3개의 고정 연도·보고서 재무계정과 최근 90일 공시 제목 목록. 연도 생략은 최근 완료 사업연도. 공시 목록의 기간은 재무 사업연도와 별개이다.',
               {'symbols': symbols(3, True), 'year': year, 'report_code': report, 'basis': basis}, ['symbols']),
        schema('compare_financials', '회사 1~3개, 최대 5개 연도의 동일 보고서·연결/별도 재무 추이와 검증된 비율. 연도 범위 생략은 최근 완료 3개 사업연도. 시작·종료 연도는 함께 지정한다.',
               {'symbols': symbols(3, True), 'start_year': year, 'end_year': year,
                'report_code': report, 'basis': basis, 'question': question}, ['symbols']),
        schema('filing_search', '회사 1~2개의 특정 정기보고서에서 질문과 관련된 원문 문단을 찾는다. 연도 생략은 최근 완료 사업연도. 전체 보고서를 모두 읽었다는 뜻이 아니며 관련 문단이 없을 수 있다.',
               {'symbols': symbols(2, True), 'year': year, 'report_code': report, 'question': question},
               ['symbols', 'question']),
    ])


def _result(name):
    return {'name': name if isinstance(name, str) and name in _NAMES else 'unknown',
            'items': [], 'company_items': [], 'comparison': None, 'documents': [],
            'facts': {}, 'sources': [], 'errors': [], 'parameters': {}}


def _error(code, message=None, **context):
    # Exception/provider text may contain request details. Only our messages and
    # allowlisted error codes leave this boundary.
    safe_code = code if code in _ERROR_MESSAGES else 'provider_error'
    return {'code': safe_code, 'message': message or _ERROR_MESSAGES.get(code, '자료 조회를 완료하지 못했습니다.'), **context}


def _year(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 2015 <= value <= _now_year():
        raise ValueError('사업연도는 2015년부터 올해까지의 정수로 입력해 주세요.')
    return value


def _parameters(name, arguments):
    if not isinstance(arguments, dict):
        raise ValueError('도구 인자는 JSON 객체여야 합니다.')
    allowed = {
        'market_prices': {'symbols'},
        'company_financials': {'symbols', 'year', 'report_code', 'basis'},
        'compare_financials': {'symbols', 'start_year', 'end_year', 'report_code', 'basis', 'question'},
        'filing_search': {'symbols', 'year', 'report_code', 'question'},
    }[name]
    if any(not isinstance(key, str) or key not in allowed for key in arguments):
        raise ValueError('지원하지 않는 도구 인자가 포함되었습니다.')
    symbols = arguments.get('symbols')
    maximum = 2 if name == 'filing_search' else 3
    if not isinstance(symbols, list) or not 1 <= len(symbols) <= maximum:
        raise ValueError(f'종목코드는 한 번에 1~{maximum}개를 배열로 입력해 주세요.')
    if any(not market.valid_symbol(symbol) for symbol in symbols):
        raise ValueError('정확한 국내 종목코드 또는 KOSPI·KOSDAQ를 입력해 주세요.')
    if name != 'market_prices' and any(symbol in {'KOSPI', 'KOSDAQ'} for symbol in symbols):
        raise ValueError('공시·재무 조회에는 지수가 아닌 개별 회사 종목코드가 필요합니다.')
    if len(set(symbols)) != len(symbols):
        raise ValueError('같은 종목은 한 번만 입력해 주세요.')
    params = {'symbols': list(symbols)}
    if name == 'market_prices':
        return params
    report = arguments.get('report_code', '11011')
    if not isinstance(report, str) or report not in _REPORTS:
        raise ValueError('지원하는 정기보고서 코드를 입력해 주세요.')
    params['report_code'] = report
    if name != 'filing_search':
        basis = arguments.get('basis', 'CFS')
        if not isinstance(basis, str) or basis not in {'CFS', 'OFS'}:
            raise ValueError('재무제표 기준은 CFS(연결) 또는 OFS(별도)로 입력해 주세요.')
        params['basis'] = basis
    if name == 'compare_financials':
        has_start, has_end = 'start_year' in arguments, 'end_year' in arguments
        if has_start != has_end:
            raise ValueError('시작 사업연도와 종료 사업연도를 함께 입력해 주세요.')
        start = _year(arguments['start_year']) if has_start else _now_year()-3
        end = _year(arguments['end_year']) if has_end else _now_year()-1
        if start > end or end-start >= 5:
            raise ValueError('시작 연도부터 종료 연도까지 오름차순으로 최대 5개 사업연도를 선택해 주세요.')
        params.update(start_year=start, end_year=end)
    else:
        params['year'] = _year(arguments['year']) if 'year' in arguments else _now_year()-1
    if name == 'filing_search' or 'question' in arguments:
        question = arguments.get('question')
        if not isinstance(question, str) or not question.strip() or len(question) > 1500:
            raise ValueError('본문 검색 또는 비교 항목 질문은 1~1500자로 입력해 주세요.')
        params['question'] = question.strip()
    return params


def _section_error(data, symbol, **context):
    status = data.get('status')
    if status == 'ok':
        return None
    code = 'no_data' if status == 'empty' else 'provider_error'
    message = '선택한 조건에 맞는 자료가 없습니다.' if status == 'empty' else '이 자료를 조회하지 못했습니다.'
    return {'code': code, 'message': message, 'symbol': symbol, **context}


def _add_report_growth(facts, companies):
    """Append ratios from one normalized filing's same-duration prior-year row.

    This is deliberately separate from the multi-year comparison tool, whose
    growth uses two explicitly fetched reports. Here both amounts are in one
    financial statement's common basis/currency, including its restated prior
    year if reported. Missing duration/currency metadata never implies equality.
    """
    period_names = {'11011':'연간','11013':'1분기 누적','11012':'반기 누적','11014':'3분기 누적'}
    for company in companies:
        finance = company.get('financials', {})
        year, code = finance.get('year'), finance.get('report_code')
        if (finance.get('status') != 'ok' or finance.get('basis') not in {'CFS','OFS'}
                or type(year) is not int or code not in period_names):
            continue
        expected_period = f'{year}사업연도 {period_names[code]}'
        expected_comparison = '전년 사업연도 연간' if code=='11011' else '전년 동기 누적'
        if finance.get('period_label') != expected_period:
            continue
        for key in ('revenue','operating_profit','net_income'):
            metric = finance.get('metrics', {}).get(key, {})
            fact_id = company['symbol']+':financial_'+key
            current, previous = metric.get('current'), metric.get('previous')
            currency = metric.get('currency')
            if (fact_id not in facts or type(current) is not int or type(previous) is not int or previous <= 0
                    or metric.get('period_label') != expected_period
                    or metric.get('comparison_label') != expected_comparison
                    or not financials._known_currency(currency)):
                continue
            # The current connector has one currency/basis for both values.
            # Respect separate metadata too if a future provider adds it.
            if (metric.get('current_currency', currency) != currency
                    or metric.get('previous_currency', currency) != currency
                    or (financials._known_currency(finance.get('currency')) and finance['currency'] != currency)
                    or metric.get('previous_basis', finance['basis']) != finance['basis']
                    or metric.get('previous_report_code', code) != code):
                continue
            citation = re.search(r'(\s+\[\d+\])$', facts[fact_id])
            if not citation:
                continue
            growth = financials._percentage(current-previous, previous)
            if growth is None:
                continue
            # Reuse the shared finite-range calculation, but format from Decimal
            # so very large ratios do not lose integer digits through a float.
            with localcontext() as decimal_context:
                decimal_context.prec = max(40,len(str(abs(current-previous)))+len(str(previous))+12)
                exact_growth = (Decimal(current-previous)/Decimal(previous)*100).quantize(Decimal('0.01'))
                growth_text = f'{exact_growth:+.2f}'
            metric['growth_pct'] = f'{exact_growth:.2f}'
            metric['growth_text'] = growth_text+'%'
            explanation = (f' 같은 보고서의 {expected_comparison} 비교 금액 기준 증가율은 {growth_text}%입니다. '
                           '현재 공시의 전년 비교값을 사용한 계산입니다.')
            facts[fact_id] = facts[fact_id][:citation.start()]+explanation+citation.group(1)


class ToolService:
    """No-argument service dispatching only bounded, read-only connectors."""

    def run(self, name, arguments):
        output = _result(name)
        if not isinstance(name, str) or name not in _NAMES:
            output['errors'] = [{'code': 'unknown_tool', 'message': '지원하지 않는 도구입니다.'}]
            return output
        try:
            params = _parameters(name, arguments)
        except ValueError as error:
            output['errors'] = [{'code': 'invalid_arguments', 'message': str(error)}]
            return output
        output['parameters'] = params
        try:
            getattr(self, '_'+name)(output, params)
        except dart.DartError as error:
            output['errors'].append(_error(error.code))
        except Exception:
            # No traceback, URL, provider exception text, or credential echoes.
            output['errors'].append(_error('provider_error'))
        return output

    def _market_prices(self, output, params):
        for symbol in params['symbols']:
            try:
                data = market.get_market(symbol)
                if data.get('symbol') != symbol:
                    raise dart.DartError('', 'mismatched_report')
                output['items'].append(data)
            except Exception:
                output['errors'].append({'code': 'market_unavailable', 'message': '확정 일봉 자료를 조회하지 못했습니다.', 'symbol': symbol})
        output['facts'], output['sources'] = research.build_research_catalog(output['items'], [])

    def _company_financials(self, output, params):
        terminal = None
        for symbol in params['symbols']:
            if terminal:
                output['errors'].append(_error(terminal, symbol=symbol, year=params['year']))
                continue
            try:
                company = deepcopy(dart.get_company_data(symbol, params['year'], params['report_code']))
                if company.get('symbol') != symbol:
                    raise dart.DartError('', 'mismatched_report')
                finance = company.get('financials', {})
                financial_error = None
                if finance.get('status') == 'ok':
                    if finance.get('year') != params['year'] or finance.get('report_code') != params['report_code']:
                        raise dart.DartError('', 'mismatched_report')
                    if finance.get('basis') != params['basis']:
                        # get_company_data retains its older CFS/OFS fallback.
                        # Keep its recent disclosures, but replace finances with
                        # the exact requested basis before building any facts.
                        try:
                            finance = dart.get_financial_report(symbol, params['year'], params['report_code'], params['basis'])
                            if (finance.get('symbol', symbol) != symbol or finance.get('year') != params['year']
                                    or finance.get('report_code') != params['report_code'] or finance.get('basis') != params['basis']):
                                raise dart.DartError('', 'mismatched_report')
                        except Exception as error:
                            code = error.code if isinstance(error, dart.DartError) else 'provider_error'
                            financial_error = _error(code, symbol=symbol, year=params['year'], section='financials')
                            if code in _TERMINAL:
                                terminal = code
                            finance = {'status':'unavailable', 'year':params['year'], 'report_code':params['report_code'],
                                       'basis':params['basis'], 'metrics':{}, 'message':financial_error['message']}
                        company['financials'] = finance
                output['company_items'].append(company)
                for section in ('financials', 'disclosures'):
                    error = (financial_error if section=='financials' and financial_error else
                             _section_error(company.get(section, {}), symbol, section=section, year=params['year']))
                    if error:
                        output['errors'].append(error)
            except dart.DartError as error:
                output['errors'].append(_error(error.code, symbol=symbol, year=params['year']))
                if error.code in _TERMINAL:
                    terminal = error.code
            except Exception:
                output['errors'].append(_error('provider_error', symbol=symbol, year=params['year']))
        output['facts'], output['sources'] = research.build_research_catalog([], output['company_items'])
        _add_report_growth(output['facts'], output['company_items'])

    def _compare_financials(self, output, params):
        comparison = financials.get_comparison(params['symbols'], params['start_year'], params['end_year'],
                                               params['report_code'], params['basis'])
        expected_years = list(range(params['start_year'], params['end_year']+1))
        if (comparison.get('years') != expected_years or comparison.get('report_code') != params['report_code']
                or comparison.get('basis') != params['basis']
                or [company.get('symbol') for company in comparison.get('companies', [])] != params['symbols']):
            raise dart.DartError('', 'mismatched_report')
        output['comparison'] = comparison
        trend_research.add_comparison_catalog(output['facts'], output['sources'], comparison,
                                              params.get('question') or _ALL_FIELDS)
        output['facts']['scope:comparison'] = ' '.join(comparison.get('notes', []))
        for company in comparison['companies']:
            for period in company['periods']:
                error = _section_error(period, company['symbol'], year=period['year'])
                if error:
                    output['errors'].append(error)

    def _filing_search(self, output, params):
        terminal = None
        for symbol in params['symbols']:
            if terminal:
                output['errors'].append(_error(terminal, symbol=symbol, year=params['year']))
                continue
            try:
                document = filing_documents.research_document(symbol, params['year'], params['report_code'], params['question'])
                if (document.get('symbol') != symbol or document.get('year') != params['year']
                        or document.get('report_code') != params['report_code']):
                    raise dart.DartError('', 'mismatched_report')
                output['documents'].append(document)
                error = _section_error(document, symbol, year=params['year'])
                if error:
                    output['errors'].append(error)
                    if document.get('error_code') in _TERMINAL:
                        terminal = document['error_code']
                        error.update(_error(terminal))
                    output['facts'][symbol+':document_status'] = f"{market.SYMBOLS.get(symbol, symbol)}: {error['message']}"
            except dart.DartError as error:
                output['errors'].append(_error(error.code, symbol=symbol, year=params['year']))
                if error.code in _TERMINAL:
                    terminal = error.code
            except Exception:
                output['errors'].append(_error('provider_error', symbol=symbol, year=params['year']))
        passages, output['sources'] = filing_analysis.collect_evidence(output['documents'])
        for identifier, passage in passages.items():
            output['facts']['doc:'+identifier] = (f"{passage['company_name']} {passage['year']}년 · {passage['section']}\n"
                                                  f"원문: {passage['text']} [{passage['number']}]")
        output['facts']['scope:documents'] = ('정기보고서에서 질문과 관련된 일부 문단을 검색한 결과입니다. '
                                             '본문의 과거 회고·보고기간 실적·향후 계획과 회사·사업부 범위를 구분해야 합니다.')
