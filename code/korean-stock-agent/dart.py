"""Read-only OpenDART connector. Credentials and caches stay in process memory.

Official API contracts:
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019001
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019018
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019002
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019003
https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS003&apiId=2019020
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from market import KST, valid_symbol

ISSUANCE_URL = 'https://opendart.fss.or.kr/uss/umt/EgovMberInsertView.do'
REPORTS = {'11013': '1분기보고서', '11012': '반기보고서', '11014': '3분기보고서', '11011': '사업보고서'}
REPORT_ORDER = ('11011', '11014', '11012', '11013')
_KEY_PATTERN = re.compile(r'[0-9a-fA-F]{40}')
_override = None  # None: environment; empty string: explicitly disconnected.
_generation = 0
_lock = threading.RLock()
_corp_lock = threading.Lock()
_corp_cache = None
_company_cache = {}
_report_cache = {}
_profile_cache = {}
_document_cache = {}
_filing_cache = {}
_API = 'https://opendart.fss.or.kr/api/'
_MAX_ZIP = 16 * 1024 * 1024
_MAX_XML = 80 * 1024 * 1024


class DartError(Exception):
    """Only sanitized, user-facing messages belong in this exception."""
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class _NoData(DartError):
    pass


def _now():
    return datetime.now(KST)


def _credentials():
    with _lock:
        key = _override if _override is not None else os.environ.get('DART_API_KEY', '').strip()
        if not key or not _KEY_PATTERN.fullmatch(key):
            raise DartError('OpenDART 인증키를 먼저 연결해 주세요.', 'not_configured')
        return key, _generation


def status():
    """Never include even a partial credential in status responses."""
    with _lock:
        key = _override if _override is not None else os.environ.get('DART_API_KEY', '').strip()
        configured = bool(isinstance(key, str) and _KEY_PATTERN.fullmatch(key))
        source = ('session' if _override is not None else 'environment') if configured else None
    return {'configured': configured, 'key_source': source, 'issuance_url': ISSUANCE_URL}


def _invalidate():
    global _generation, _corp_cache
    _generation += 1
    _corp_cache = None
    _company_cache.clear()
    _report_cache.clear()
    _profile_cache.clear()
    _document_cache.clear()
    _filing_cache.clear()


def set_api_key(key):
    """Validate against the official API before atomically replacing the key."""
    global _override
    if not isinstance(key, str) or not _KEY_PATTERN.fullmatch(key.strip()):
        raise DartError('OpenDART 인증키는 영문 16진수와 숫자로 된 40자리입니다.', 'invalid_key_format')
    key = key.strip()
    # This corporation code is the official guide's Samsung Electronics example.
    _api_json('company.json', {'corp_code': '00126380'}, key)
    with _lock:
        _override = key
        _invalidate()
    return status()


def clear_api_key():
    """Disconnect in this process, including an environment-provided credential."""
    global _override
    with _lock:
        _override = ''
        _invalidate()
    return status()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Keep the authentication query string confined to the documented host.
        raise DartError('OpenDART가 예상하지 못한 주소 이동을 요청했습니다.', 'redirect')


def _request_bytes(path, params, key):
    from network_budget import timeout as request_timeout
    if path not in {'company.json', 'corpCode.xml', 'list.json', 'fnlttSinglAcntAll.json', 'document.xml'}:
        raise DartError('지원하지 않는 공시 조회입니다.', 'invalid_endpoint')
    query = urllib.parse.urlencode(dict(params, crtfc_key=key))
    request = urllib.request.Request(_API + path + '?' + query,
        headers={'User-Agent': 'JangmagamLocalResearch/1.0', 'Accept': 'application/json,application/xml,application/zip'})
    limit = 32 * 1024 * 1024 if path == 'document.xml' else _MAX_ZIP if path == 'corpCode.xml' else 5 * 1024 * 1024
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=request_timeout(30 if path=='document.xml' else 15)) as response:
            payload = response.read(limit + 1)
        if len(payload) > limit:
            raise DartError('OpenDART 응답이 허용 크기를 초과했습니다.', 'too_large')
        return payload
    except DartError:
        raise
    except Exception:
        # urllib exceptions contain the full URL, including crtfc_key. Never chain them.
        raise DartError('OpenDART 연결에 실패했습니다. 인터넷 연결과 서비스 상태를 확인해 주세요.', 'network') from None


def _check_status(payload):
    code = str(payload.get('status', ''))
    if code == '000':
        return
    if code == '013':
        raise _NoData('조회된 자료가 없습니다.', code)
    messages = {
        '010': '등록되지 않은 OpenDART 인증키입니다.',
        '011': '사용이 중지된 OpenDART 인증키입니다.',
        '012': '현재 IP에서 OpenDART에 접근할 수 없습니다. 인증키의 IP 설정을 확인해 주세요.',
        '014': '요청한 공시 파일이 없습니다.',
        '020': 'OpenDART 요청 한도를 초과했습니다. 이후 다시 조회해 주세요.',
        '021': 'OpenDART 조회 회사 수 제한을 초과했습니다.',
        '100': 'OpenDART 조회 조건이 올바르지 않습니다.',
        '101': 'OpenDART에서 요청을 허용하지 않았습니다.',
        '800': 'OpenDART가 시스템 점검 중입니다.',
        '900': 'OpenDART에서 처리 오류가 발생했습니다.',
        '901': 'OpenDART 인증키의 이용기간이 만료되었습니다. 인증키 관리 페이지를 확인해 주세요.',
    }
    # Provider text is untrusted and might echo request details; only mapped messages leave here.
    raise DartError(messages.get(code, 'OpenDART에서 정상적이지 않은 응답을 받았습니다.'), code)


def _api_json(path, params, key):
    raw = _request_bytes(path, params, key)
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError()
    except (ValueError, UnicodeError):
        raise DartError('OpenDART 응답 형식을 확인할 수 없습니다.', 'invalid_response') from None
    _check_status(payload)
    return payload


def _parse_corporations(payload):
    if not payload.startswith(b'PK'):
        try:
            if b'<!DOCTYPE' in payload.upper() or b'<!ENTITY' in payload.upper():
                raise ValueError()
            root = ET.fromstring(payload)
            _check_status({'status': root.findtext('status', '')})
        except DartError:
            raise
        except Exception:
            pass
        raise DartError('OpenDART 법인 목록 파일을 읽을 수 없습니다.', 'invalid_corporations')
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            files = [item for item in archive.infolist() if item.filename.upper() == 'CORPCODE.XML']
            if len(files) != 1 or files[0].file_size > _MAX_XML:
                raise ValueError()
            with archive.open(files[0]) as document:
                xml = document.read(_MAX_XML + 1)
        if len(xml) > _MAX_XML or b'<!DOCTYPE' in xml.upper() or b'<!ENTITY' in xml.upper():
            raise ValueError()
        root = ET.fromstring(xml)
        result = {}
        for company in root.findall('list'):
            stock = company.findtext('stock_code', '').strip().upper()
            corp = company.findtext('corp_code', '').strip()
            name = company.findtext('corp_name', '').strip()
            modified = company.findtext('modify_date', '').strip()
            if not valid_symbol(stock) or stock in ('KOSPI', 'KOSDAQ') or not re.fullmatch(r'\d{8}', corp) or not name:
                continue
            candidate = {'corp_code': corp, 'company_name': name, 'modified': modified}
            if stock not in result or modified > result[stock]['modified']:
                result[stock] = candidate
        if not result:
            raise ValueError()
        return result
    except DartError:
        raise
    except Exception:
        raise DartError('OpenDART 법인 목록 파일을 읽을 수 없습니다.', 'invalid_corporations') from None


def _corporations(key, generation):
    global _corp_cache
    with _corp_lock:
        with _lock:
            cached = _corp_cache
            if cached and cached[0] == generation and time.monotonic() - cached[1] < 86400:
                return cached[2]
        companies = _parse_corporations(_request_bytes('corpCode.xml', {}, key))
        with _lock:
            if generation == _generation:
                _corp_cache = (generation, time.monotonic(), companies)
        return companies


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{8}', value):
        return None
    try:
        return datetime.strptime(value, '%Y%m%d').date().isoformat()
    except ValueError:
        return None


def _source_url(receipt):
    return 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + receipt if isinstance(receipt, str) and re.fullmatch(r'\d{14}', receipt) else None


def _get_disclosures(corp_code, key):
    end = _now().date()
    start = end - timedelta(days=90)
    base = {'status':'ok', 'items':[], 'message':'최근 90일 접수 공시 중 최신 10건입니다. 공시 제목과 원문 링크를 제공하며 본문을 요약하지 않습니다.',
            'period_start':start.isoformat(), 'period_end':end.isoformat(), 'total_count':0}
    try:
        payload = _api_json('list.json', {'corp_code':corp_code, 'bgn_de':start.strftime('%Y%m%d'),
            'end_de':end.strftime('%Y%m%d'), 'last_reprt_at':'Y', 'sort':'date', 'sort_mth':'desc', 'page_no':'1', 'page_count':'10'}, key)
    except _NoData:
        return dict(base, status='empty', message='최근 90일에 조회된 공시가 없습니다.')
    rows = payload.get('list', [])
    if not isinstance(rows, list):
        raise DartError('OpenDART 공시 목록 형식이 올바르지 않습니다.', 'invalid_response')
    for row in rows[:10]:
        if not isinstance(row, dict):
            continue
        if row.get('corp_code') and row['corp_code'] != corp_code:
            continue
        receipt, day = row.get('rcept_no'), _date(row.get('rcept_dt'))
        link = _source_url(receipt)
        title = row.get('report_nm')
        if link and day and isinstance(title, str) and title.strip():
            base['items'].append({'title':title[:500], 'date':day, 'receipt':receipt, 'url':link})
    try:
        base['total_count'] = int(payload.get('total_count', len(base['items'])))
    except (TypeError, ValueError):
        base['total_count'] = len(base['items'])
    if not base['items']:
        return dict(base, status='empty', message='표시할 수 있는 공시 항목이 없습니다.')
    return base


def parse_amount(value):
    """Keep Korean won integers exact; absence must never become zero."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(',', '').replace(' ', '').replace('−', '-')
    if text in {'', '-', '—', 'N/A', 'null'}:
        return None
    if text.startswith('(') and text.endswith(')'):
        text = '-' + text[1:-1]
    if not re.fullmatch(r'[+-]?\d+(?:\.0+)?', text):
        return None
    try:
        number = Decimal(text)
        return int(number) if number.is_finite() else None
    except (ValueError, InvalidOperation):
        return None


_ACCOUNTS = {
    'revenue': ('매출액', {'ifrs-full_Revenue','ifrs_Revenue'}, {'매출액','매출','수익(매출액)'}, {'IS','CIS'}),
    'operating_profit': ('영업이익', {'dart_OperatingIncomeLoss','ifrs-full_ProfitLossFromOperatingActivities'}, {'영업이익','영업이익(손실)','영업손익'}, {'IS','CIS'}),
    'net_income': ('당기순이익', {'ifrs-full_ProfitLoss','ifrs_ProfitLoss'}, {'당기순이익','당기순이익(손실)','당기순손익','분기순이익','분기순이익(손실)'}, {'IS','CIS'}),
    'assets': ('자산총계', {'ifrs-full_Assets','ifrs_Assets'}, {'자산총계'}, {'BS'}),
    'liabilities': ('부채총계', {'ifrs-full_Liabilities','ifrs_Liabilities'}, {'부채총계'}, {'BS'}),
    'equity': ('자본총계', {'ifrs-full_Equity','ifrs_Equity'}, {'자본총계'}, {'BS'}),
}


def _amounts(row, report_code, income):
    if not income or report_code == '11011':
        return parse_amount(row.get('thstrm_amount')), parse_amount(row.get('frmtrm_amount'))
    current = parse_amount(row.get('thstrm_add_amount'))
    previous = parse_amount(row.get('frmtrm_add_amount'))
    if report_code == '11013':
        # For first quarter only, the reported three-month amount equals cumulative.
        if current is None:
            current = parse_amount(row.get('thstrm_amount'))
        if previous is None:
            previous = parse_amount(row.get('frmtrm_q_amount'))
    return current, previous


def normalize_financials(rows, year, report_code, basis):
    """Use one filing/basis, exact account matches, and comparable durations."""
    if not isinstance(rows, list):
        raise DartError('OpenDART 재무자료 형식이 올바르지 않습니다.', 'invalid_response')
    period = {'11013':'1분기 누적', '11012':'반기 누적', '11014':'3분기 누적', '11011':'연간'}[report_code]
    metrics, notes = {}, []
    for metric, (label, ids, names, statements) in _ACCOUNTS.items():
        candidates = []
        for row in rows:
            if not isinstance(row, dict) or row.get('sj_div') not in statements:
                continue
            if row.get('bsns_year') and str(row['bsns_year']) != str(year):
                continue
            if row.get('reprt_code') and row['reprt_code'] != report_code:
                continue
            if row.get('fs_div') and row['fs_div'] != basis:
                continue
            account_id = str(row.get('account_id', ''))
            account_name = re.sub(r'\s+', '', str(row.get('account_nm', '')))
            if account_id not in ids and account_name not in names:
                continue
            # Standard account IDs outrank exact Korean-name fallbacks; IS before CIS.
            priority = (0 if account_id in ids else 1, 0 if row['sj_div'] in {'BS','IS'} else 1)
            candidates.append((priority, row))
        if not candidates:
            continue
        priority = min(rank for rank, _ in candidates)
        best = [row for rank, row in candidates if rank == priority]
        income = statements != {'BS'}
        values = [(row, *_amounts(row, report_code, income)) for row in best]
        unique = {(current, previous, str(row.get('currency') or '통화 미확인')) for row,current,previous in values}
        if len(unique) != 1:
            notes.append(label + ': 같은 우선순위의 계정 값이 달라 표시하지 않았습니다.')
            continue
        row, current, previous = values[0]
        if current is None:
            notes.append(label + ': 해당 기간의 금액이 없어 표시하지 않았습니다.')
            continue
        currency = str(row.get('currency') or '통화 미확인')[:12]
        metrics[metric] = {
            'label':label, 'current':current, 'previous':previous, 'currency':currency,
            'current_text':str(current), 'previous_text':str(previous) if previous is not None else None,
            'period_label':f'{year}사업연도 {period}' if income else f'{year}사업연도 {REPORTS[report_code]} 기말',
            'comparison_label': ('전년 사업연도 연간' if report_code=='11011' else '전년 동기 누적') if income else '전기 사업연도 말',
            'source_url':_source_url(row.get('rcept_no')), 'account_name':str(row.get('account_nm', label))[:100],
        }
    links = [m['source_url'] for m in metrics.values() if m['source_url']]
    currencies = {m['currency'] for m in metrics.values()}
    return {
        'status':'ok' if metrics else 'empty', 'year':year, 'report_code':report_code,
        'report_label':REPORTS[report_code], 'basis':basis, 'basis_label':'연결재무제표' if basis=='CFS' else '별도재무제표',
        'currency':next(iter(currencies)) if len(currencies)==1 else '항목별 통화',
        'period_label':f'{year}사업연도 {period}', 'metrics':metrics,
        'source_url':links[0] if links else None,
        'message':'조회된 재무제표에서 주요 계정을 추출했습니다.' if metrics else '이 보고서에서 지원하는 주요 계정을 확인하지 못했습니다.',
        'notes':notes + ['손익은 해당 사업연도 누적 금액이며 분기 단독 실적이 아닙니다.',
                         '재무상태표 비교값은 전기 사업연도 말입니다.',
                         '일부 업종·기업의 비표준 계정은 표시되지 않을 수 있습니다.'],
    }


def _periods(year, report_code):
    now_year = _now().year
    if year is not None:
        if isinstance(year, bool) or not re.fullmatch(r'\d{4}', str(year)) or not 2015 <= int(year) <= now_year:
            raise DartError('사업연도는 2015년부터 올해까지 입력해 주세요.', 'invalid_year')
        years = [int(year)]
    else:
        years = [now_year, now_year-1]
    if report_code is not None and (not isinstance(report_code, str) or report_code not in REPORTS):
        raise DartError('올바른 보고서 종류를 선택해 주세요.', 'invalid_report')
    reports = [report_code] if report_code is not None else REPORT_ORDER
    return [(y, r) for y in years for r in reports]


def _get_financials(corp_code, key, year, report_code):
    periods = _periods(year, report_code)
    selection = 'explicit' if year is not None else 'latest_available_checked'
    for candidate_year, candidate_code in periods:
        for basis in ('CFS','OFS'):
            try:
                payload = _api_json('fnlttSinglAcntAll.json', {'corp_code':corp_code,
                    'bsns_year':str(candidate_year), 'reprt_code':candidate_code, 'fs_div':basis}, key)
            except _NoData:
                continue
            rows = payload.get('list', [])
            if not rows:
                continue
            result = normalize_financials(rows, candidate_year, candidate_code, basis)
            result['selection'] = selection
            if basis == 'OFS':
                result['notes'].insert(0, '해당 보고서의 연결재무제표가 조회되지 않아 별도재무제표를 표시합니다. 연결과 별도 수치는 섞지 않았습니다.')
            if selection == 'latest_available_checked':
                result['notes'].insert(0, '최근 2개 사업연도에서 조회 가능한 보고서를 순서대로 확인한 결과입니다. 현재 분기 실적이나 정정공시까지 모두 반영됐다는 보장은 아닙니다.')
            return result
    return {'status':'empty', 'year':int(year) if year is not None else None, 'report_code':report_code,
            'report_label':REPORTS.get(report_code), 'basis':None, 'basis_label':None, 'currency':None,
            'period_label':None, 'metrics':{}, 'source_url':None, 'selection':selection, 'notes':[],
            'message':'선택한 보고서의 재무자료가 없습니다.' if selection=='explicit' else '최근 2개 사업연도에서 조회 가능한 재무자료가 없습니다.'}


def get_company_data(symbol, year=None, report_code=None):
    """Fetch official public evidence. Missing credentials are never substituted."""
    if not valid_symbol(symbol) or symbol in {'KOSPI','KOSDAQ'}:
        raise DartError('공시·재무자료는 개별 회사의 종목코드로 조회해 주세요.', 'invalid_symbol')
    _periods(year, report_code)  # Validate before any network request.
    key, generation = _credentials()
    cache_key = (generation, symbol, str(year), report_code)
    with _lock:
        cached = _company_cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < 1800:
            return deepcopy(cached[1])
    company = _corporations(key, generation).get(symbol)
    if not company:
        raise DartError('이 종목코드에 연결된 DART 법인을 찾지 못했습니다. ETF·우선주는 회사의 보통주 종목코드로 확인해 주세요.', 'company_not_found')
    corp_code = company['corp_code']
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {'disclosures':pool.submit(copy_context().run, _get_disclosures, corp_code, key),
                'financials':pool.submit(copy_context().run, _get_financials, corp_code, key, year, report_code)}
        sections = {}
        for section, job in jobs.items():
            try:
                sections[section] = job.result()
            except DartError as error:
                sections[section] = {'status':'unavailable', 'message':str(error), 'items':[], 'metrics':{}}
    result = {'symbol':symbol, 'company_name':company['company_name'], 'corp_code':corp_code,
              'fetched_at':_now().isoformat(timespec='seconds'), 'source':'금융감독원 OpenDART', **sections}
    with _lock:
        if generation != _generation:
            raise DartError('OpenDART 연결 설정이 변경되었습니다. 다시 조회해 주세요.', 'settings_changed')
        if all(sections[s]['status'] != 'unavailable' for s in sections):
            if len(_company_cache) >= 128:
                _company_cache.pop(next(iter(_company_cache)))
            _company_cache[cache_key] = (time.monotonic(), deepcopy(result))
    return result


def _company_profile(corp_code, key, generation):
    """Current company metadata only; acc_mt is not historical period evidence."""
    cache_key = (generation, corp_code)
    with _lock:
        cached = _profile_cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < cached[1]:
            return deepcopy(cached[2])
    try:
        payload = _api_json('company.json', {'corp_code':corp_code}, key)
        month = str(payload.get('acc_mt', '')).strip()
        month = int(month) if re.fullmatch(r'\d{1,2}', month) and 1 <= int(month) <= 12 else None
        result = {'fiscal_end_month':month, 'message':None if month else '기업개황에서 결산월을 확인하지 못했습니다.'}
        ttl = 86400
    except DartError as error:
        if error.code in {'010','011','012','020','901','not_configured','settings_changed'}:
            raise
        result = {'fiscal_end_month':None, 'message':'기업개황의 결산월을 확인하지 못했습니다. ' + str(error)}
        ttl = 300
    with _lock:
        if generation == _generation:
            if len(_profile_cache) >= 256:
                _profile_cache.pop(next(iter(_profile_cache)))
            _profile_cache[cache_key] = (time.monotonic(), ttl, deepcopy(result))
    return result


def get_financial_report(symbol, year, report_code='11011', basis='CFS'):
    """One exact report and accounting basis, with no alternate-period fallback.

    Unlike get_company_data this does not fetch a disclosure list, so a trend
    request reuses the corporation/profile caches and queries only each report.
    """
    if not valid_symbol(symbol) or symbol in {'KOSPI','KOSDAQ'}:
        raise DartError('재무 비교에는 개별 회사의 종목코드를 입력해 주세요.', 'invalid_symbol')
    if year is None or report_code is None:
        raise DartError('사업연도와 보고서 종류를 지정해 주세요.', 'invalid_period')
    _periods(year, report_code)
    year = int(year)
    if not isinstance(basis, str) or basis not in {'CFS','OFS'}:
        raise DartError('재무제표 기준은 연결(CFS) 또는 별도(OFS)로 선택해 주세요.', 'invalid_basis')
    key, generation = _credentials()
    cache_key = (generation, symbol, year, report_code, basis)
    with _lock:
        cached = _report_cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < 1800:
            return deepcopy(cached[1])
    company = _corporations(key, generation).get(symbol)
    if not company:
        raise DartError('이 종목코드에 연결된 DART 법인을 찾지 못했습니다. 회사의 보통주 종목코드를 확인해 주세요.', 'company_not_found')
    corp_code = company['corp_code']
    profile = _company_profile(corp_code, key, generation)
    try:
        payload = _api_json('fnlttSinglAcntAll.json', {'corp_code':corp_code,
            'bsns_year':str(year), 'reprt_code':report_code, 'fs_div':basis}, key)
        result = normalize_financials(payload.get('list', []), year, report_code, basis)
    except _NoData:
        result = normalize_financials([], year, report_code, basis)
        result['message'] = '선택한 사업연도·보고서·재무제표 기준의 자료가 없습니다. 다른 기준으로 대체하지 않았습니다.'
    if not result['metrics']:
        result['currency'] = None
    result.update({'symbol':symbol, 'company_name':company['company_name'], 'corp_code':corp_code,
                   'fiscal_end_month':profile['fiscal_end_month'], 'selection':'explicit',
                   'fetched_at':_now().isoformat(timespec='seconds'), 'source':'금융감독원 OpenDART'})
    if profile['message']:
        result['notes'].append(profile['message'])
    result['notes'].append('결산월은 현재 기업개황 기준이며 과거 결산월 변경이나 실제 결산기간 길이를 확인한 값은 아닙니다.')
    with _lock:
        if generation != _generation:
            raise DartError('OpenDART 연결 설정이 변경되었습니다. 다시 조회해 주세요.', 'settings_changed')
        if len(_report_cache) >= 512:
            _report_cache.pop(next(iter(_report_cache)))
        _report_cache[cache_key] = (time.monotonic(), deepcopy(result))
    return result
