"""Educational follow-ups that do not require a fresh price or model call."""
import re
import unicodedata

from market import SYMBOLS


def is_data_guidance(question, history=()):
    q = unicodedata.normalize('NFKC', question).casefold()
    # An actual data request or a demand for a trade decision stays on its own
    # path. Merely mentioning 매수/매도 does not make an educational question one.
    if re.search(r'조회해|가져와|계산해|얼마|지금\s*(?:사도|팔아도)|매수\s*추천|매도\s*추천|확답|목표\s*주가', q):
        return False
    if re.search(r'(?:본문|원문|보고서).{0,80}(?:에서|읽어|읽고|찾아|발췌|인용|근거)', q):
        return False
    need = bool(re.search(r'필요|보완|확인해야|알아야|봐야|보면|추가(?:해야|하면|할)|더\s*(?:볼|확인)', q))
    asking = bool(re.search(r'어떤|무슨|무엇|어느|뭘|뭐|추가|더', q))
    data = bool(re.search(r'데이터|자료|정보|지표', q))
    investing = bool(re.search(r'매수|매도|투자|판단|분석|주식|종목|시장|주가|추세|흐름|재무|공시', q))
    previous = [m.get('content', '') for m in history[-4:]
                if isinstance(m, dict) and m.get('role') == 'user']
    context = any(re.search(r'주가|추세|흐름|매수|매도|투자|RSI|이동평균|재무|공시', t, re.I) for t in previous)
    return need and asking and ((data and (investing or context)) or (context and bool(re.search(r'뭘|무엇|뭐', q))))


def build_data_guidance(symbols, dart_connected=False):
    names = [SYMBOLS.get(symbol, symbol) for symbol in symbols]
    subject = ', '.join(names) + '에 대해 ' if names else ''
    paragraphs = [subject + '매수·매도 판단을 검토하려면 가격 지표 외에 아래 자료와 투자 조건을 함께 확인해야 합니다. 다음은 추가로 확인할 항목의 안내입니다.',
        '1. 투자 조건: 투자기간, 현재 보유 여부와 비중, 감당할 수 있는 손실 범위를 먼저 정합니다. 같은 종목도 단기 거래와 장기 보유에서 확인할 자료가 달라집니다.',
        '2. 실적과 재무: 여러 해의 매출·영업이익률·부채, 영업현금흐름과 투자 지출을 함께 확인합니다. 누적 실적과 분기 단독 실적, 연결과 별도 기준을 구분해야 합니다. OpenDART는 공시와 재무정보를 제공합니다. [1]',
        '3. 가치평가: PER·PBR·배당수익률 등을 과거 수준과 동종 기업에 비교합니다. 지표가 낮다는 이유만으로 저평가나 매수 기회라고 단정할 수는 없습니다. 관련 투자지표는 KRX에서 확인할 수 있습니다. [2]',
        '4. 공시와 사업 변화: 실적 발표, 사업보고서의 위험요인, 계약·증자·차입 등의 공시와 산업 여건을 확인합니다. 공시 시점과 현재 상황을 구분하고, 최신 뉴스는 별도로 확인해야 합니다. [1]',
        '5. 수급과 유동성: 거래량·거래대금, 기관·외국인 거래 동향, 주문 전 호가와 거래비용을 확인합니다. 순매수나 거래량 증가만으로 이후 상승을 확정할 수는 없습니다. 투자자별 거래실적은 KRX에서 확인할 수 있습니다. [2]',
        '현재 앱: 확정 일봉·수익률·이동평균·RSI·거래량·변동성을 확인할 수 있고, OpenDART 연결 시 공시·주요 재무계정·여러 해의 추이와 본문 근거를 조회할 수 있습니다. '
        + ('OpenDART 키가 설정되어 있으며, 실제 자료는 각 조회의 성공 여부를 확인해야 합니다.' if dart_connected else '현재 OpenDART 키는 설정되어 있지 않아 공시·재무자료를 보려면 연결 설정이 필요합니다.'),
        '추가 연결이 필요한 항목: 실시간 호가, 기관·외국인 수급, 최신 뉴스, PER·PBR과 현금흐름의 자동 계산·조회입니다. 이 안내에서 해당 자료를 새로 조회하거나 매수·매도 결론을 내린 것은 아닙니다.']
    sources = [
        {'number':1,'title':'OpenDART 공시·재무정보 제공 범위','url':'https://opendart.fss.or.kr/intro/main.do','kind':'reference','as_of':'자료 안내'},
        {'number':2,'title':'KRX 투자지표·투자자별 거래실적','url':'https://data.krx.co.kr/contents/MDC/MAIN/main.jspx','kind':'reference','as_of':'자료 안내'},
    ]
    return '\n\n'.join(paragraphs), sources
