"""Explicit price-field constraints, applied after semantic intent planning.

This does not classify arbitrary questions. It bounds recognized price-only
requests and preserves indicator selection across an inherited market request.
"""
import re

FIELD_TERMS = {
    'rsi': r'(?<![a-z])rsi(?![a-z])|상대\s*강도',
    'returns': r'수익률|등락률',
    'volume': r'거래량',
    'trend': r'이동\s*평균|(?<![a-z])sma(?![a-z])|추세|흐름',
    'volatility': r'변동성',
    'drawdown': r'낙폭|(?<![a-z])mdd(?![a-z])',
    'overview': r'종가|현재가|전일\s*대비',
}
FIELD_FACTS = {
    'rsi': ('rsi',), 'returns': ('returns',), 'volume': ('volume',),
    'trend': ('trend_summary', 'trend_context'), 'volatility': ('volatility',),
    'drawdown': ('drawdown',), 'overview': ('overview',),
}
FIELD_LABELS = {'rsi':'RSI', 'returns':'수익률', 'volume':'거래량 비교',
                'trend':'가격 추세', 'volatility':'변동성', 'drawdown':'최대 낙폭', 'overview':'종가'}
BROAD_TERMS = re.compile(
    r'실적|재무|매출|이익|공시|뉴스|금리|환율|수급|외국인|기관|순매수|'
    r'가치평가|현금흐름|호가|실시간|장중|원인|왜|이유|때문|전망|예측|사업|업황|(?<![a-z])(?:per|pbr)(?![a-z])', re.I)


def constrain(raw, question, previous):
    """Return requested fields and whether extra data needs must be removed."""
    if raw['domain'] != 'market' or raw['goal'] in ('definition','method','capability'):
        return [], False
    fields = [key for key, pattern in FIELD_TERMS.items() if re.search(pattern, question, re.I)]
    broad = bool(BROAD_TERMS.search(question))
    inherited = raw['followup'] and previous.get('intent', {}).get('domain') == 'market'
    if not fields and inherited and not broad:
        fields = list(previous.get('requested_market_fields', []))
    explicit_price = any(re.search(pattern, question, re.I) for pattern in FIELD_TERMS.values()) or bool(re.search(r'주가|가격|일봉', question))
    price_only = (raw['goal'] in ('observe','values','compare','explain') and not broad
                  and (explicit_price or inherited and previous.get('price_only_scope', False)))
    return fields, bool(price_only)


def missing_fields(context, facts):
    missing = []
    for symbol in context['symbols']:
        for field in context.get('requested_market_fields', []):
            if not any(symbol+':'+suffix in facts for suffix in FIELD_FACTS[field]):
                missing.append({'kind':'prices','reason':'missing','symbol':symbol,'field':field,
                    'message':f'{symbol}의 요청 지표 {FIELD_LABELS[field]} 값을 확보하지 못했습니다.'})
    return missing
