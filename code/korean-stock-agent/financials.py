"""Deterministic financial trends: exact statements, explicit missing years.

OpenDART amount/period definitions:
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS003&apiId=2019020
Current company fiscal-end month (not a historical calendar):
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019002
"""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, DecimalException, localcontext
import math
import re

import dart
from market import KST, SYMBOLS, valid_symbol


_TERMINAL_ERRORS = {'010','011','012','020','901','not_configured','settings_changed'}
_RATIOS = {
    'operating_margin_pct':('영업이익률', 'operating_profit', 'revenue'),
    'net_margin_pct':('순이익률', 'net_income', 'revenue'),
    'debt_ratio_pct':('부채비율', 'liabilities', 'equity'),
}
_GROWTH = {'revenue_yoy_pct':('매출액 증가율','revenue'),
           'operating_profit_yoy_pct':('영업이익 증가율','operating_profit')}


def _now():
    return datetime.now(KST)


def _parameters(symbols, start_year, end_year, report_code, basis):
    if not isinstance(symbols, (list, tuple)) or not 1 <= len(symbols) <= 3:
        raise ValueError('재무 비교에는 회사 1~3개를 선택해 주세요.')
    if any(not valid_symbol(symbol) or symbol in {'KOSPI','KOSDAQ'} for symbol in symbols):
        raise ValueError('재무 비교에는 지수가 아닌 개별 회사의 종목코드를 입력해 주세요.')
    if len(set(symbols)) != len(symbols):
        raise ValueError('같은 회사는 한 번만 선택해 주세요.')
    if not isinstance(report_code, str) or report_code not in dart.REPORTS:
        raise ValueError('보고서 종류를 확인해 주세요.')
    if not isinstance(basis, str) or basis not in {'CFS','OFS'}:
        raise ValueError('재무제표 기준은 연결(CFS) 또는 별도(OFS)로 선택해 주세요.')
    now_year = _now().year
    if start_year is None and end_year is None:
        start_year, end_year = now_year - 3, now_year - 1
    elif start_year is None or end_year is None:
        raise ValueError('시작 사업연도와 끝 사업연도를 함께 입력해 주세요.')
    for year in (start_year, end_year):
        if isinstance(year, bool) or not re.fullmatch(r'\d{4}', str(year)) or not 2015 <= int(year) <= now_year:
            raise ValueError('사업연도는 2015년부터 올해까지 입력해 주세요.')
    start_year, end_year = int(start_year), int(end_year)
    if start_year > end_year or end_year - start_year >= 5:
        raise ValueError('시작 연도부터 끝 연도까지 오름차순으로 최대 5개 사업연도를 선택해 주세요.')
    return list(range(start_year, end_year + 1))


def _unavailable(year, report_code, basis, message):
    return {'year':year, 'status':'unavailable', 'message':message,
            'basis':basis, 'basis_label':'연결재무제표' if basis=='CFS' else '별도재무제표',
            'report_code':report_code, 'report_label':dart.REPORTS[report_code],
            'currency':None, 'period_label':f'{year}사업연도 {dart.REPORTS[report_code]}',
            'metrics':{}, 'source_url':None, 'notes':[]}


def _known_currency(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Z]{3}', value) is not None


def _metric(period, name):
    if not period or period.get('status') != 'ok':
        return None, None
    metric = period.get('metrics', {}).get(name, {})
    value = metric.get('current')
    if isinstance(value, bool) or not isinstance(value, int):
        return None, None
    return value, metric.get('currency') or period.get('currency')


def _percentage(numerator, denominator):
    """Convert only the final rounded percentage to a finite JSON number."""
    try:
        with localcontext() as context:
            context.prec = max(40, len(str(abs(numerator))) + len(str(abs(denominator))) + 12)
            value = (Decimal(numerator) / Decimal(denominator) * Decimal(100)).quantize(Decimal('0.01'))
            number = float(value)
            return number if math.isfinite(number) else None
    except (DecimalException, ValueError, OverflowError):
        return None


def _derive(period, previous):
    notes = period.setdefault('notes', [])
    ratios, growth = {}, {}
    for key, (label, numerator_name, denominator_name) in _RATIOS.items():
        numerator, numerator_currency = _metric(period, numerator_name)
        denominator, denominator_currency = _metric(period, denominator_name)
        value, reason = None, None
        if numerator is None or denominator is None:
            reason = '계산에 필요한 당기 금액이 없습니다.'
        elif not _known_currency(numerator_currency) or numerator_currency != denominator_currency:
            reason = '두 계정의 통화가 같다고 확인할 수 없습니다.'
        elif denominator <= 0:
            reason = '분모가 0 또는 음수여서 계산하지 않았습니다.'
        else:
            value = _percentage(numerator, denominator)
            if value is None:
                reason = '계산값이 표시 가능한 범위를 벗어났습니다.'
        ratios[key] = value
        if reason:
            notes.append(f'{label}: {reason}')
    for key, (label, metric_name) in _GROWTH.items():
        current, currency = _metric(period, metric_name)
        prior, prior_currency = _metric(previous, metric_name)
        value, reason = None, None
        if not previous or previous.get('year') != period['year'] - 1:
            reason = '조회 범위에 바로 전 사업연도 보고서가 없습니다.'
        elif previous.get('basis') != period.get('basis') or previous.get('report_code') != period.get('report_code'):
            reason = '전년 보고서와 재무제표 기준 또는 보고서 종류가 다릅니다.'
        elif current is None or prior is None:
            reason = '조회된 연속 두 사업연도의 당기 금액이 필요합니다.'
        elif not _known_currency(currency) or currency != prior_currency:
            reason = '전년과 통화가 같다고 확인할 수 없습니다.'
        elif prior <= 0:
            reason = '전년 기준 금액이 0 또는 음수여서 증가율을 계산하지 않았습니다.'
        else:
            value = _percentage(current - prior, prior)
            if value is None:
                reason = '계산값이 표시 가능한 범위를 벗어났습니다.'
        growth[key] = value
        if reason:
            notes.append(f'{label}: {reason}')
    period['ratios'], period['growth'] = ratios, growth


def get_comparison(symbols, start_year=None, end_year=None, report_code='11011', basis='CFS'):
    """Return 1–3 companies × at most 5 exact periods, without basis fallback."""
    years = _parameters(symbols, start_year, end_year, report_code, basis)
    companies, notes = [], [
        '연도·보고서 종류·연결/별도 기준을 고정해 조회하며 없는 보고서는 다른 기준으로 대체하지 않습니다.',
        '손익은 해당 사업연도 누적 금액입니다. 증가율은 조회된 바로 전 사업연도의 당기 금액과 비교하며 보고서의 전기 열을 대신 사용하지 않습니다.',
        '영업이익률=영업이익/매출액×100, 순이익률=당기순이익/매출액×100, 부채비율=부채총계/자본총계×100입니다. 분모가 양수이고 통화가 같은 경우에만 계산합니다.',
        '결산월은 현재 기업개황 정보입니다. 과거 결산월 변경과 실제 결산기간 길이는 확인하지 않았으므로 정밀 비교 전 원문을 확인해 주세요.',
    ]
    terminal_message = None
    for symbol in symbols:
        company = {'symbol':symbol, 'company_name':SYMBOLS.get(symbol, symbol),
                   'fiscal_end_month':None, 'periods':[]}
        months, company_error = set(), None
        for year in years:
            if terminal_message or company_error:
                period = _unavailable(year, report_code, basis, terminal_message or company_error)
            else:
                try:
                    report = dart.get_financial_report(symbol, year, report_code, basis)
                    if (not isinstance(report, dict) or report.get('year') != year
                            or report.get('report_code') != report_code or report.get('basis') != basis
                            or report.get('symbol', symbol) != symbol or not isinstance(report.get('metrics',{}), dict)):
                        raise dart.DartError('응답의 회사·사업연도·보고서·재무제표 기준이 요청과 일치하지 않습니다.', 'mismatched_report')
                    period = deepcopy(report)
                    if isinstance(report.get('company_name'), str) and report['company_name']:
                        company['company_name'] = report['company_name']
                    month = report.get('fiscal_end_month')
                    if isinstance(month, int) and not isinstance(month, bool) and 1 <= month <= 12:
                        months.add(month)
                    else:
                        months.add(None)
                except dart.DartError as error:
                    period = _unavailable(year, report_code, basis, str(error))
                    if error.code in _TERMINAL_ERRORS:
                        terminal_message = str(error)
                    elif error.code == 'company_not_found':
                        company_error = str(error)
            previous = company['periods'][-1] if company['periods'] else None
            _derive(period, previous)
            company['periods'].append(period)
        if len(months) == 1 and None not in months:
            company['fiscal_end_month'] = next(iter(months))
        companies.append(company)
    if terminal_message:
        notes.append('인증 또는 요청 한도 문제로 남은 API 조회를 중단했습니다. ' + terminal_message)
    if len(companies) > 1:
        months = {company['fiscal_end_month'] for company in companies}
        if None in months:
            notes.append('일부 회사의 결산월을 확인하지 못해 회사 간 금액을 같은 결산기간의 실적으로 직접 비교할 수 없습니다.')
        elif len(months) != 1:
            notes.append('회사들의 결산월이 달라 같은 사업연도 표기라도 실제 기간이 다릅니다. 회사 간 금액을 같은 결산기간의 실적으로 직접 비교할 수 없습니다.')
        for index, year in enumerate(years):
            periods = [company['periods'][index] for company in companies]
            currencies = {period.get('currency') for period in periods if period.get('status') == 'ok'}
            if any(period.get('status') != 'ok' for period in periods):
                notes.append(f'{year}사업연도: 일부 회사의 보고서가 없어 같은 연도 전체 회사 비교가 불가능합니다.')
            if any(not _known_currency(currency) for currency in currencies) or len(currencies) > 1:
                notes.append(f'{year}사업연도: 회사 간 통화가 같다고 확인할 수 없어 금액을 직접 비교할 수 없습니다. 환율 변환은 하지 않았습니다.')
    return {'years':years, 'report_code':report_code, 'report_label':dart.REPORTS[report_code],
            'basis':basis, 'basis_label':'연결재무제표' if basis=='CFS' else '별도재무제표',
            'companies':companies, 'notes':notes, 'fetched_at':_now().isoformat(timespec='seconds')}
