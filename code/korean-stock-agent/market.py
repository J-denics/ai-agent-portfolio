"""Daily Korean market evidence. Python standard library only."""
from __future__ import annotations

import math
import re
import statistics
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from network_budget import timeout as request_timeout
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
SYMBOLS = {
    'KOSPI': '코스피', 'KOSDAQ': '코스닥',
    '005930': '삼성전자', '005935': '삼성전자우', '000660': 'SK하이닉스',
    '373220': 'LG에너지솔루션', '207940': '삼성바이오로직스', '005380': '현대차',
    '000270': '기아', '068270': '셀트리온', '035420': 'NAVER', '035720': '카카오',
    '005490': 'POSCO홀딩스', '051910': 'LG화학', '006400': '삼성SDI',
    '105560': 'KB금융', '055550': '신한지주', '028260': '삼성물산',
    '012450': '한화에어로스페이스', '042700': '한미반도체', '086520': '에코프로',
    '247540': '에코프로비엠', '329180': 'HD현대중공업', '009540': 'HD한국조선해양',
    '196170': '알테오젠', '000100': '유한양행', '012330': '현대모비스',
}
ALIASES = {'네이버': '035420', '하이닉스': '000660', '현대자동차': '005380',
           '포스코홀딩스': '005490', 'kospi': 'KOSPI', 'kosdaq': 'KOSDAQ'}
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


class MarketError(Exception):
    pass


def valid_symbol(symbol):
    return isinstance(symbol, str) and (symbol in ('KOSPI', 'KOSDAQ') or
        re.fullmatch(r'\d{4}[0-9A-HJ-NP-TV-Z][0-9KLMN]', symbol) is not None)


def resolve_symbols(question, previous=None, limit=3):
    """Explicit symbols win; follow-ups retain the last selected evidence."""
    text = question.casefold().replace(' ', '')
    matches = []
    names = {name.casefold(): code for code, name in SYMBOLS.items()}
    names.update(ALIASES)
    for name, code in sorted(names.items(), key=lambda item: -len(item[0])):
        if name in text:
            matches.append(code)
            text = text.replace(name, '')
    matches += re.findall(r'(?<![\w])\d{4}[0-9A-HJ-NP-TV-Z][0-9KLMN](?![0-9A-Z])', question.upper())
    market_question = re.sub(r'시장\s*(?:점유율|점유|규모|경쟁|환경)', '', question)
    if not matches and any(word in market_question for word in ['시장', '국장', '국내 증시', '한국 증시']):
        matches = ['KOSPI', 'KOSDAQ']
    if not matches:
        matches = [s for s in (previous or []) if valid_symbol(s)]
    unique = list(dict.fromkeys(matches))
    return unique if limit is None else unique[:limit]


def rsi_wilder(closes, period=14):
    if len(closes) <= period:
        return None
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(d, 0) for d in changes[:period]) / period
    loss = sum(max(-d, 0) for d in changes[:period]) / period
    for delta in changes[period:]:
        gain = (gain * (period - 1) + max(delta, 0)) / period
        loss = (loss * (period - 1) + max(-delta, 0)) / period
    if gain == loss == 0:
        return 50.0
    return 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)


def compute_metrics(rows):
    if len(rows) < 2:
        raise MarketError('확정 일봉이 2개 미만이라 분석할 수 없습니다.')
    closes = [row['close'] for row in rows]
    if any(not math.isfinite(c) or c <= 0 for c in closes):
        raise MarketError('가격 데이터에 유효하지 않은 값이 있습니다.')
    def ret(n):
        return (closes[-1] / closes[-n - 1] - 1) * 100 if len(closes) > n else None
    def sma(n):
        return statistics.mean(closes[-n:]) if len(closes) >= n else None
    returns = [b / a - 1 for a, b in zip(closes, closes[1:])][-20:]
    drawdown = 0.0
    # A short history has a shorter, explicitly labelled drawdown window.
    peak = closes[-min(252, len(closes))]
    for close in closes[-252:]:
        peak = max(peak, close)
        drawdown = min(drawdown, (close / peak - 1) * 100)
    previous_vol = [r['volume'] for r in rows[-21:-1]]
    baseline = statistics.mean(previous_vol) if len(previous_vol) == 20 else 0
    values = {
        'close': closes[-1], 'change': closes[-1] - closes[-2], 'change_pct': ret(1),
        'return_5d_pct': ret(5), 'return_20d_pct': ret(20), 'return_60d_pct': ret(60),
        'sma20': sma(20), 'sma60': sma(60), 'rsi14': rsi_wilder(closes),
        'volume': rows[-1]['volume'],
        'volume_ratio20': rows[-1]['volume'] / baseline if baseline > 0 else None,
        'volatility20_annual_pct': statistics.stdev(returns) * math.sqrt(252) * 100 if len(returns) == 20 else None,
        'max_drawdown_pct': drawdown, 'drawdown_window': min(252, len(closes)),
        'observations': len(rows),
    }
    return {key: round(value, 4) if isinstance(value, float) else value for key, value in values.items()}


def parse_chart(payload, today=None):
    today = today or datetime.now(KST).date()
    # Naver declares EUC-KR; ElementTree requires the byte payload decoded first.
    text = payload.decode('euc-kr') if isinstance(payload, bytes) else payload
    root = ET.fromstring(text)
    chart = root.find('chartdata')
    if chart is None:
        raise MarketError('데이터 제공처의 응답 형식이 바뀌었습니다.')
    rows = {}
    for item in chart.findall('item'):
        parts = item.get('data', '').split('|')
        if len(parts) != 6:
            continue
        day = datetime.strptime(parts[0], '%Y%m%d').date()
        # Current-day candles may be unfinished or delayed: exclude them consistently.
        if day >= today:
            continue
        values = [float(value) for value in parts[1:]]
        if any(not math.isfinite(v) or v < 0 for v in values) or values[3] <= 0:
            raise MarketError('데이터 제공처에서 유효하지 않은 가격을 반환했습니다.')
        rows[day] = dict(zip(['open', 'high', 'low', 'close', 'volume'], values)) | {'date': day.isoformat()}
    if len(rows) < 2:
        raise MarketError('조회 가능한 확정 일봉이 부족합니다. 종목코드를 확인해 주세요.')
    return chart.get('name', ''), [rows[day] for day in sorted(rows)]


def get_market(symbol, refresh=False):
    if not valid_symbol(symbol):
        raise MarketError('한국 종목코드(예: 005930), KOSPI 또는 KOSDAQ를 입력해 주세요.')
    with _lock:
        hit = _cache.get(symbol)
        if hit and not refresh and time.monotonic() - hit[0] < 300:
            return hit[1]
    url = 'https://fchart.stock.naver.com/sise.nhn?timeframe=day&count=320&requestType=0&symbol=' + symbol
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (KoreanStockResearch/1.0)'})
    try:
        with urllib.request.urlopen(req, timeout=request_timeout(15)) as response:
            name, rows = parse_chart(response.read(2_000_000))
    except MarketError:
        raise
    except Exception as exc:
        raise MarketError('주가를 가져오지 못했습니다. 인터넷 연결 또는 데이터 제공처 상태를 확인해 주세요.') from exc
    now = datetime.now(KST)
    data_day = datetime.strptime(rows[-1]['date'], '%Y-%m-%d').date()
    stale_days = (now.date() - data_day).days
    data = {
        'symbol': symbol, 'name': name or SYMBOLS.get(symbol, symbol),
        'unit': 'pt' if symbol in ('KOSPI', 'KOSDAQ') else '원',
        'as_of': rows[-1]['date'], 'fetched_at': now.isoformat(timespec='seconds'),
        'stale_days': stale_days, 'metrics': compute_metrics(rows), 'chart': rows[-120:],
        'source': '네이버 금융 일봉 (비공식 조회)',
        'source_url': ('https://finance.naver.com/sise/sise_index.naver?code=' + symbol
                       if symbol in ('KOSPI', 'KOSDAQ') else 'https://finance.naver.com/item/main.naver?code=' + symbol),
        'notes': ['당일 일봉 제외 · 실시간 시세 아님 · 수정주가 처리 여부는 제공처 기준',
                  '뉴스·공시·재무·수급 자료 미포함'] +
                 (['최근 데이터가 7일 넘게 지났습니다. 휴장·거래정지·공급 지연을 확인하세요.'] if stale_days > 7 else []),
    }
    with _lock:
        _cache[symbol] = (time.monotonic(), data)
    return data


def evidence_for_model(data):
    result = {key: value for key, value in data.items() if key != 'chart'}
    m = data['metrics']
    facts = [f"{data['as_of']} 확정 일봉 종가: {m['close']:,.2f}{data['unit']}",
             f"전 거래일 대비 등락률: {m['change_pct']:+.2f}%"]
    for period in [5, 20, 60]:
        value = m[f'return_{period}d_pct']
        if value is not None:
            facts.append(f'최근 {period}거래일 수익률: {value:+.2f}%')
    if m['rsi14'] is not None:
        facts.append(f"RSI(14): {m['rsi14']:.2f} (0~100의 지표, 수익률이나 수급이 아님)")
    if data['unit'] == '원':
        facts.append(f"마지막 일봉 거래량: {m['volume']:,.0f}주 (금액 아님)")
    if m['volume_ratio20'] is not None:
        ratio = m['volume_ratio20']
        facts.append(f'거래량은 이전 20거래일 평균의 {ratio*100:.2f}%이며, 평균 대비 증감률은 {(ratio-1)*100:+.2f}%이다. 매수/매도 한쪽의 수급을 뜻하지 않는다.')
    for period in [20, 60]:
        average = m[f'sma{period}']
        if average:
            facts.append(f'{period}일 이동평균 {average:,.2f}{data["unit"]}; 종가의 평균 대비 괴리율 {(m["close"]/average-1)*100:+.2f}%')
    result['verified_facts_ko'] = facts
    return result
