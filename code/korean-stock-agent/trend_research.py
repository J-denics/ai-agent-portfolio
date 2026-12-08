"""Question routing and source-bound sentences for multi-year financial data."""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

from market import KST
from research import public_amount, report_parameters

HISTORY_FIELDS = {
    'revenue': ('매출액', 'metrics', 'revenue'),
    'operating_profit': ('영업이익', 'metrics', 'operating_profit'),
    'net_income': ('당기순이익', 'metrics', 'net_income'),
    'assets': ('자산총계', 'metrics', 'assets'),
    'liabilities': ('부채총계', 'metrics', 'liabilities'),
    'equity': ('자본총계', 'metrics', 'equity'),
    'operating_margin': ('영업이익률', 'ratios', 'operating_margin_pct'),
    'net_margin': ('순이익률', 'ratios', 'net_margin_pct'),
    'debt_ratio': ('부채비율', 'ratios', 'debt_ratio_pct'),
    'revenue_growth': ('매출 전년 대비 증가율', 'growth', 'revenue_yoy_pct'),
    'operating_profit_growth': ('영업이익 전년 대비 증가율', 'growth', 'operating_profit_yoy_pct'),
}


def wants_comparison(question, scope, symbols):
    return scope['finance'] and (len(symbols) > 1 or bool(re.search(
        r'추이|추세|성장률|증가율|이익률|부채비율|여러\s*해|다년|비교|별도|연결|(?:최근|지난)\s*\d+\s*년|\d+\s*개년|20\d{2}\s*년?\s*(?:~|∼|～|-|부터)', unicodedata.normalize('NFKC',question))))


def comparison_parameters(question='', start_year=None, end_year=None, report_code=None, basis=None):
    question = unicodedata.normalize('NFKC',question)
    now_year = datetime.now(KST).year
    if (start_year in (None, '')) != (end_year in (None, '')):
        raise ValueError('시작 연도와 종료 연도를 함께 입력해 주세요.')
    _, parsed_report = report_parameters(question, report_code=report_code)
    report_code = parsed_report or '11011'
    if start_year not in (None, ''):
        if any(isinstance(y, bool) or not re.fullmatch(r'20\d{2}', str(y)) for y in (start_year, end_year)):
            raise ValueError('시작·종료 연도는 네 자리로 입력해 주세요.')
        start_year, end_year = int(start_year), int(end_year)
    else:
        years = [int(y) for y in re.findall(r'(?<!\d)(20\d{2})(?!\d)', question)]
        relative_words = re.findall(r'재작년|지지난해|작년|지난해|전년|올해|금년', question)
        offsets = {'재작년':2,'지지난해':2,'작년':1,'지난해':1,'전년':1,'올해':0,'금년':0}
        relative_years = [now_year-offsets[word] for word in relative_words]
        if len(set(relative_years)) > 1:
            years += relative_years
        span = re.search(r'(?:최근|지난)\s*(\d+)\s*년|(?<!\d)(\d{1,2})\s*(?:개)?년(?:간)?', question)
        count = int(next(group for group in span.groups() if group is not None)) if span else 3
        if not 1 <= count <= 5:
            raise ValueError('재무 추이는 한 번에 1~5개 연도까지 조회할 수 있습니다.')
        if len(set(years)) > 1:
            start_year, end_year = min(years), max(years)
        else:
            relative, _ = report_parameters(question)
            end_year = years[0] if years else relative if relative is not None else now_year - 1
            start_year = end_year - count + 1 if span or (not years and relative is None) else end_year
        if start_year == end_year and any(word in question for word in ('성장률','증가율')):
            start_year -= 1
    if not 2015 <= start_year <= end_year <= now_year or end_year - start_year > 4:
        raise ValueError('2015년부터 올해까지, 시작 연도부터 최대 5개 연도를 선택해 주세요.')
    basis = basis or ('OFS' if '별도' in question else 'CFS')
    if basis not in ('CFS', 'OFS'):
        raise ValueError('연결 또는 별도 재무제표 기준을 선택해 주세요.')
    return {'start_year':start_year,'end_year':end_year,'report_code':report_code,'basis':basis}


def requested_fields(question):
    selected = []
    amounts_question = question.replace('영업이익률','').replace('순이익률','').replace('부채비율','')
    for word, field in [('매출','revenue'),('영업이익','operating_profit'),('순이익','net_income'),
                        ('자산','assets'),('부채','liabilities'),('자본','equity'),
                        ('영업이익률','operating_margin'),('순이익률','net_margin'),('부채비율','debt_ratio')]:
        search = question if field in ('operating_margin','net_margin','debt_ratio') else amounts_question
        if word in search:
            selected.append(field)
    if '성장률' in question or '증가율' in question:
        if '영업이익' in question:
            selected.append('operating_profit_growth')
        if '매출' in question or not selected:
            selected.append('revenue_growth')
    return list(dict.fromkeys(selected or ['revenue','operating_profit','operating_margin']))


def required_history_facts(comparison, facts, question):
    # The selector may favor end-year rankings. A multi-year request still must
    # show every requested company's series, even if the model omits those IDs.
    return [company['symbol']+':history_'+field
        for company in comparison['companies'] for field in requested_fields(question)
        if company['symbol']+':history_'+field in facts]


def percent_text(value):
    if value is None:
        return '산출 불가'
    number = Decimal(str(value))
    if not number.is_finite():
        return '산출 불가'
    return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}%"


def add_comparison_catalog(facts, sources, comparison, question):
    """Append facts; all amounts are from individual filings, never LLM text."""
    mandatory = []
    fields = requested_fields(question)
    years = comparison['years']
    citations = {}
    for company in comparison['companies']:
        for period in company['periods']:
            url = period.get('source_url')
            if not url:
                continue
            existing = next((s for s in sources if s['url'] == url and s['kind'] == 'financial'), None)
            if existing is None:
                existing = {'number':len(sources)+1,'title':f"{company['company_name']} {period['year']}년 {comparison['report_label']}",
                    'url':url,'kind':'financial','as_of':period.get('period_label') or str(period['year'])}
                sources.append(existing)
            citations[(company['symbol'],period['year'])] = f" [{existing['number']}]"
    for company in comparison['companies']:
        prefix, name = company['symbol'], company['company_name']
        failed = [p for p in company['periods'] if p.get('status') != 'ok']
        context = (f"{name}의 {years[0]}~{years[-1]}사업연도 {comparison['report_label']}·{comparison['basis_label']} 기준입니다. "
                   '손익은 누적 금액, 자산·부채·자본은 각 보고 시점의 금액입니다.')
        if failed:
            context += ' 조회되지 않은 기간: ' + '; '.join(f"{p['year']}년 ({p.get('message') or '자료 없음'})" for p in failed) + '.'
        facts[prefix+':history_context'] = context
        mandatory.append(prefix+':history_context')
        for field in fields:
            label, section, key = HISTORY_FIELDS[field]
            parts, available = [], False
            for period in company['periods']:
                raw = period.get(section, {}).get(key)
                if period.get('status') != 'ok' or raw is None:
                    value = '자료 없음' if section == 'metrics' else '산출 불가'
                elif section == 'metrics':
                    value = public_amount(raw.get('current'),raw.get('currency') or period.get('currency'))
                    available = available or raw.get('current') is not None
                else:
                    value = percent_text(raw)
                    available = True
                parts.append(f"{period['year']}년 {value}" + citations.get((prefix,period['year']),''))
            if parts:
                text = f"{name} {label} 추이: " + '; '.join(parts) + '.'
                if section == 'growth':
                    text += ' 증가율은 조회한 연속 두 연도의 같은 기준·통화 수치로 계산하며, 전년 값이 0 이하이거나 자료가 없으면 산출하지 않습니다.'
                elif field == 'debt_ratio':
                    text += ' 부채총계 ÷ 자본총계 × 100이며 자본이 0 이하이면 산출하지 않습니다.'
                elif section == 'ratios':
                    text += ' 이익 ÷ 매출액 × 100이며 매출이 0 이하이면 산출하지 않습니다.'
                if not available:
                    reasons = list(dict.fromkeys(note for period in company['periods']
                        for note in period.get('notes',[]) if str(note).startswith(label.split(' 전년')[0])))
                    text += ' 조회 범위에서 이 항목을 산출할 자료가 없습니다.'
                    if reasons:
                        text += ' ' + ' '.join(reasons[:2])
                facts[prefix+':history_'+field] = text
    companies = comparison['companies']
    if len(companies) > 1:
        key = 'comparison:context'
        facts[key] = ('기업 비교는 같은 사업연도·보고서·연결/별도·통화와 현재 기업개황의 결산월이 일치하는 항목에 한합니다. '
                      '과거 결산월 변경과 회계정책·사업구성 차이는 원문에서 확인해야 합니다.')
        mandatory.append(key)
        month_values = [c.get('fiscal_end_month') for c in companies]
        months_match = bool(all(month_values) and len(set(month_values)) == 1)
        latest = [next((p for p in c['periods'] if p['year'] == years[-1]), {}) for c in companies]
        for field in ('revenue','operating_profit','operating_margin'):
            if field not in fields:
                continue
            label, section, metric_key = HISTORY_FIELDS[field]
            entries = []
            for company, period in zip(companies,latest):
                raw = period.get(section,{}).get(metric_key)
                value = raw.get('current') if isinstance(raw,dict) else raw
                currency = raw.get('currency') if isinstance(raw,dict) else period.get('currency')
                if (period.get('status') != 'ok' or value is None or not currency or currency in ('항목별 통화','통화 미확인')
                    or period.get('basis') != comparison['basis'] or period.get('report_code') != comparison['report_code']):
                    break
                entries.append((company,value,currency))
            if months_match and len(entries) == len(companies) and len({e[2] for e in entries}) == 1:
                ordered = sorted(entries,key=lambda item: Decimal(str(item[1])),reverse=True)
                parts = []
                for company,value,currency in ordered:
                    amount = percent_text(value) if section == 'ratios' else public_amount(value,currency)
                    parts.append(company['company_name']+' '+amount+citations.get((company['symbol'],years[-1]),''))
                facts['comparison:'+field] = f"{years[-1]}사업연도 {comparison['report_label']}의 {label}을 수치 내림차순으로 비교하면 " + ', '.join(parts) + '입니다. 이 순서는 투자 매력도 순위가 아닙니다.'
            else:
                facts['comparison:'+field] = f"{years[-1]}년 {label}의 기업 간 순위는 산출하지 않았습니다. 누락 자료, 기준·통화 또는 결산월을 확인해 주세요."
    return mandatory
