"""Join price and official company evidence without model-written numbers."""
from __future__ import annotations

from datetime import datetime
from copy import deepcopy
import re
import unicodedata

from analyst import build_catalog
from market import KST, SYMBOLS, valid_symbol

REPORT_CODES = {'11013', '11012', '11014', '11011'}
FINANCE_WORDS = ('재무', '실적', '매출', '영업이익', '순이익', '자산', '부채', '자본', '성장률', '증가율', '사업보고서', '반기보고서', '분기보고서')
FILING_WORDS = ('공시', '보고서', '정정', '접수')


def request_scope(question):
    finance = any(word in question for word in FINANCE_WORDS)
    filings = '공시' in question or (not finance and any(word in question for word in FILING_WORDS))
    return {'finance': finance, 'filings': filings, 'company': finance or filings}


def report_parameters(question='', year=None, report_code=None):
    question = unicodedata.normalize('NFKC', question)
    if re.search(r'하반기|하\s*반기', question):
        raise ValueError('하반기 단독 실적은 아직 계산하지 않습니다. 연간 또는 반기 누적 실적으로 질문해 주세요.')
    if year not in (None, ''):
        if isinstance(year, bool) or not re.fullmatch(r'20\d{2}', str(year)):
            raise ValueError('사업연도는 2015년 이후의 네 자리 연도로 입력해 주세요.')
        year = int(year)
    else:
        match = re.search(r'(?<!\d)(20\d{2})(?!\d)\s*년?', question)
        year = int(match[1]) if match else None
        if year is None:
            current_year = datetime.now(KST).year
            if any(word in question for word in ('재작년', '지지난해')):
                year = current_year - 2
            elif any(word in question for word in ('작년', '지난해', '전년')):
                year = current_year - 1
            elif any(word in question for word in ('올해', '금년')):
                year = current_year
    if year is not None and not 2015 <= year <= datetime.now(KST).year:
        raise ValueError('조회할 수 있는 사업연도를 입력해 주세요. 미래 연도는 조회하지 않습니다.')
    if report_code in (None, ''):
        if re.search(r'(?:1\s*분기|첫\s*분기)', question):
            report_code = '11013'
        elif re.search(r'(?:3\s*분기|삼\s*분기)', question):
            report_code = '11014'
        elif any(word in question for word in ('반기', '상반기')) or re.search(r'2\s*분기', question):
            report_code = '11012'
        elif any(word in question for word in ('사업보고서', '연간', '연말')) or re.search(r'4\s*분기', question):
            report_code = '11011'
        elif year is not None:
            report_code = '11011'
        else:
            report_code = None
    if report_code is not None and (not isinstance(report_code,str) or report_code not in REPORT_CODES):
        raise ValueError('보고서 종류를 확인해 주세요.')
    # Without an explicit year, allow the connector to find the latest available
    # requested report; an unfinished current year's annual filing may not exist.
    return year, report_code


def apply_filing_scope(company, question):
    """Do not pass the fixed recent-90-day list off as a historical search."""
    if not request_scope(question)['filings'] or re.search(r'(?:최근|최신)\s*공시', question):
        return company
    if re.search(r'(?<!\d)20\d{2}(?!\d)|작년|지난해|전년|올해|금년|재작년|지지난해|\d+\s*(?:월|일|분기|년간)|상반기|하반기', question):
        result = deepcopy(company)
        result['disclosures'] = {'status':'unavailable','items':[],
            'message':'공시 목록은 최근 90일만 조회합니다. 지정한 과거 기간의 공시 목록은 아직 지원하지 않습니다. 재무자료는 선택한 사업연도·보고서로 조회합니다.'}
        return result
    return company


def unavailable_company(symbol, message):
    return {'symbol':symbol, 'company_name':SYMBOLS.get(symbol,symbol), 'corp_code':None,
            'source':'금융감독원 OpenDART', 'fetched_at':datetime.now(KST).isoformat(timespec='seconds'),
            'disclosures':{'status':'unavailable','items':[],'message':message},
            'financials':{'status':'unavailable','metrics':{},'message':message}}


def is_company_symbol(symbol):
    return valid_symbol(symbol) and symbol not in ('KOSPI','KOSDAQ')


def public_amount(value, currency):
    if value is None:
        return '미제공'
    if isinstance(value,bool) or not isinstance(value,int):
        raise ValueError('Financial amounts must be exact integers')
    unit = '원' if currency == 'KRW' else currency or '통화 미확인'
    return f'{value:,}{unit}'


def build_research_catalog(price_items, company_items):
    facts = build_catalog(price_items)
    sources = []
    def source(title, url, kind, as_of):
        for item in sources:
            if item['url']==url and item['kind']==kind:
                return item['number']
        number = len(sources)+1
        sources.append({'number':number,'title':title,'url':url,'kind':kind,'as_of':as_of})
        return number
    for data in price_items:
        source(data['name']+' 일봉', data['source_url'], 'price', data['as_of'])
    for company in company_items:
        prefix, name = company['symbol'], company['company_name']
        filings, finance = company.get('disclosures',{}), company.get('financials',{})
        if filings.get('status')=='ok':
            items = filings.get('items', [])
            facts[prefix+':filing_context'] = (f"{name}의 {filings.get('period_start','')}~{filings.get('period_end','')} 접수 공시 중 최근 {len(items)}건의 목록을 조회했습니다. "
                '아래 내용은 공시 제목·접수일이며 본문을 분석한 결과는 아닙니다.')
            for index,item in enumerate(items[:6],1):
                citation = source(name+' · '+item['title'],item['url'],'disclosure',item['date'])
                facts[f'{prefix}:filing_{index}'] = f"{name}: {item['date']} 접수 공시 「{item['title']}」입니다. [{citation}]"
        else:
            facts[prefix+':filing_status'] = f"{name} 공시 목록: {filings.get('message') or '조회된 자료가 없습니다.'}"
        if finance.get('status')=='ok':
            basis = finance.get('basis_label') or finance.get('basis') or '기준 미확인'
            period = finance.get('period_label') or '보고서 표기 기준'
            title = f"{name} {finance['year']}년 {finance['report_label']}"
            url = finance.get('source_url')
            number = source(title,url,'financial',period) if url else None
            cite = f' [{number}]' if number else ''
            period_note = {'11011':'손익은 해당 사업연도 전체의 연간 금액입니다.',
                '11013':'손익은 1분기 누적 금액으로 1분기 실적에 해당합니다.',
                '11012':'손익은 연초부터 반기 말까지의 누적 금액이며 2분기 단독 실적이 아닙니다.',
                '11014':'손익은 연초부터 3분기 말까지의 누적 금액이며 3분기 단독 실적이 아닙니다.'}.get(
                    finance.get('report_code'),'손익은 보고서에 표시된 기간의 누적 금액입니다.')
            context = f"{name}의 {finance['year']}년 {finance['report_label']} {basis} 기준입니다. {period_note} 자산·부채·자본은 보고 시점 기준입니다."
            if finance.get('selection')=='latest_available_checked':
                context += ' 최근 보고서 후보 중 API에서 조회 가능한 자료를 사용했습니다.'
            facts[prefix+':financial_context'] = context+cite
            for key, metric in finance.get('metrics',{}).items():
                value = metric.get('current')
                if value is None:
                    continue
                currency = metric.get('currency') or finance.get('currency')
                text = f"{name}의 {metric.get('period_label') or period} {metric['label']}은 {public_amount(value,currency)}입니다."
                if metric.get('previous') is not None:
                    text += f" 비교 수치({metric.get('comparison_label') or '보고서 전기 표기'})는 {public_amount(metric['previous'],currency)}입니다."
                metric_url = metric.get('source_url') or url
                metric_number = source(title,metric_url,'financial',period) if metric_url else None
                facts[f'{prefix}:financial_{key}'] = text + (f' [{metric_number}]' if metric_number else '')
            notes = finance.get('notes',[])
            if notes:
                facts[prefix+':financial_notes'] = name+' 재무자료 유의사항: '+' '.join(notes)
        else:
            facts[prefix+':financial_status'] = f"{name} 재무자료: {finance.get('message') or '조회된 자료가 없습니다.'}"
    facts['scope:limits'] = ('이 앱은 확정 일봉과, OpenDART 연결 시 공시 목록·원문 링크 및 주요 재무계정을 제공합니다. '
        '공시 본문은 회사·사업연도·주제를 지정하면 관련 문단을 검색해 근거와 함께 해석합니다. '
        '뉴스·기관/외국인 수급은 제공하지 않으며, 가격 변동의 원인이나 미래 가격을 확정하지 않습니다.')
    return facts, sources


def research_mandatory_facts(company_items, scope):
    keys = []
    for company in company_items:
        symbol = company['symbol']
        if scope.get('finance'):
            keys.append(symbol+(':financial_context' if company.get('financials',{}).get('status')=='ok' else ':financial_status'))
        if scope.get('filings'):
            keys.append(symbol+(':filing_context' if company.get('disclosures',{}).get('status')=='ok' else ':filing_status'))
    return keys
