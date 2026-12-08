"""An LLM selects relevant evidence; numbers and comparisons remain deterministic."""
import re

CONCEPTS = {
    'concept:rsi': 'RSI는 일정 기간의 평균 상승폭과 평균 하락폭을 비교하는 0~100 범위의 지표이며, 이 앱은 14일 Wilder 평활 방식으로 계산합니다. RSI만으로 미래 가격이나 실제 매수·매도 수급을 확정할 수 없습니다.',
    'concept:sma': '이동평균은 최근 N거래일 종가의 단순 평균입니다. 종가가 평균 위인지 아래인지로 가격 위치를 비교할 수 있지만, 그 자체로 다음 가격 방향이 결정되지는 않습니다.',
    'concept:volume': '주식 거래량의 단위는 주입니다. 거래량 배수는 마지막 거래량을 그날을 제외한 이전 20거래일 평균으로 나눈 값이며, 매수세나 매도세 한쪽의 크기를 뜻하지 않습니다.',
    'concept:volatility': '이 앱의 변동성은 최근 20개 일간 수익률의 표본 표준편차에 √252를 곱한 연환산 값입니다. 과거 가격의 흔들림을 나타내며 예상 수익률이나 미래 손실의 상한이 아닙니다.',
    'concept:drawdown': '최대 낙폭은 조회 구간의 고점에서 그 뒤 저점까지 종가가 가장 크게 하락한 비율입니다. 이 앱은 최근 최대 252개 일봉을 사용합니다. 현재의 고점 대비 하락률이나 개인의 실제 손실, 앞으로의 최대 손실을 뜻하지 않습니다.',
    'concept:return': 'N거래일 수익률은 마지막 종가를 N거래일 전 종가로 나눈 뒤 1을 빼서 계산합니다. 5일 수익률과 20일 수익률의 부호가 다르면 서로 다른 기간의 움직임을 구분해서 읽어야 합니다.',
}
LIMITATION = '뉴스·외국인/기관 수급은 지원하지 않습니다. 공시 본문은 회사와 사업연도·주제를 지정하면 검색된 문단을 근거로 읽을 수 있습니다. 가격 변동의 사건별 원인, 적정주가, 앞으로의 가격을 이 자료만으로 판단할 수 없습니다.'


def build_catalog(evidence):
    facts = dict(CONCEPTS)
    for index, data in enumerate(evidence, 1):
        prefix, m, name = data['symbol'], data['metrics'], data['name']
        cite = f' [{index}]'
        def add(key, text):
            facts[f'{prefix}:{key}'] = text + cite
        add('overview', f"{name}({prefix})의 {data['as_of']} 확정 일봉 종가는 {m['close']:,.2f}{data['unit']}이며, 전 거래일 대비 {m['change_pct']:+.2f}%입니다.")
        returns = [f"{days}거래일 {m[f'return_{days}d_pct']:+.2f}%" for days in [5,20,60] if m[f'return_{days}d_pct'] is not None]
        if returns:
            add('returns', name + '의 기간별 수익률은 ' + ', '.join(returns) + '입니다.')
        positions = []
        for days in [20,60]:
            sma = m[f'sma{days}']
            if sma:
                delta = (m['close']/sma-1)*100
                relation = '위' if delta > 0 else '아래' if delta < 0 else '동일한 수준'
                positions.append(f"{days}일 이동평균 {sma:,.2f}{data['unit']} 대비 {delta:+.2f}%({relation})")
        if positions:
            add('trend', name+' 종가의 위치는 '+', '.join(positions)+'입니다.')
        short, medium = m.get('return_5d_pct'), m.get('return_20d_pct')
        if short is not None and medium is not None:
            if short > 0 and medium < 0:
                movement = '최근 하락 구간에서 단기 반등한 모습입니다. 최근 5거래일은 올랐지만 20거래일 기준으로는 아직 하락한 상태입니다.'
            elif short < 0 and medium > 0:
                movement = '20거래일 기준 상승 구간에서 최근 5거래일은 하락한 모습입니다. 최근 움직임과 더 긴 구간의 방향이 다릅니다.'
            elif short > 0 and medium > 0:
                movement = '최근 5거래일과 20거래일 모두 오른 모습입니다. 두 기간의 가격 방향은 일치합니다.'
            elif short < 0 and medium < 0:
                movement = '최근 5거래일과 20거래일 모두 내린 모습입니다. 두 기간에서 약세가 이어졌습니다.'
            else:
                movement = '최근 5거래일과 20거래일 수익률 중 0인 구간이 있어 기간별 움직임을 나누어 확인해야 합니다.'
            add('trend_summary', f"{data['as_of']} 종가 기준으로 {name}는 "+movement)
        if returns:
            locations = []
            for days in (20, 60):
                average = m.get(f'sma{days}')
                if average:
                    where = '위' if m['close'] > average else '아래' if m['close'] < average else '같은 수준'
                    locations.append(f'{days}일 이동평균 {where}')
            support = '기간별 수익률은 '+', '.join(returns)+'입니다.'
            if locations:
                support += ' 종가는 '+', '.join(locations)+'에 있습니다.'
            add('trend_context', name+'의 '+support)
        if m['rsi14'] is not None:
            rsi = m['rsi14']
            relative = '높습니다' if rsi > 50 else '낮습니다' if rsi < 50 else '같습니다'
            add('rsi', f"{name}의 RSI(14)는 {rsi:.2f}로 기준값 50보다 {relative}; 이 값만으로 매수·매도를 판단할 수는 없습니다.")
        if m['volume_ratio20'] is not None:
            ratio = m['volume_ratio20']
            absolute = f"{m['volume']:,.0f}주이며, " if data['unit'] == '원' else ''
            add('volume', f"{name}의 마지막 일봉 거래량은 {absolute}이전 20거래일 평균의 {ratio*100:.2f}% 수준(평균 대비 {(ratio-1)*100:+.2f}%)입니다.")
            relation = '평균보다 적었습니다' if ratio < 1 else '평균보다 많았습니다' if ratio > 1 else '평균과 같았습니다'
            add('volume_context', f"{name}의 마지막 거래일 거래량은 이전 20거래일 평균의 {ratio*100:.2f}%로 {relation}. 거래량만으로 매수세·매도세의 우위를 알 수는 없습니다.")
        if m['volatility20_annual_pct'] is not None:
            add('volatility', f"{name}의 최근 20거래일 수익률로 계산한 연환산 변동성은 {m['volatility20_annual_pct']:.2f}%이며, 미래 수익률 예측값은 아닙니다.")
        add('drawdown', f"{name}의 최근 {m['drawdown_window']}개 일봉에서 종가 기준 최대 낙폭은 {m['max_drawdown_pct']:.2f}%입니다.")
        risks = []
        if m.get('volatility20_annual_pct') is not None:
            risks.append(f"최근 20거래일의 연환산 변동성 {m['volatility20_annual_pct']:.2f}%")
        if m.get('max_drawdown_pct') is not None:
            risks.append(f"최근 {m['drawdown_window']}개 일봉의 최대 낙폭 {m['max_drawdown_pct']:.2f}%")
        if risks:
            add('risk_summary', name+'의 주의할 지표는 '+', '.join(risks)+'입니다. 변동성은 과거 수익률의 흔들림을 연간 척도로 나타낸 값입니다. 최대 낙폭은 해당 구간 고점에서 그 뒤 저점까지의 최대 하락률로, 현재 낙폭이나 개인의 실제 손실이 아닙니다. 두 값 모두 미래 손실의 상한은 아닙니다.')
    facts['scope:limits'] = LIMITATION
    return facts


def required_price_facts(evidence, facts, question):
    """Explicit trend/risk requests must not collapse to the latest close."""
    trend = bool(re.search(r'추세|흐름|동향', question))
    caution = bool(re.search(r'주의|위험|리스크', question))
    if not trend and not caution:
        return []
    requested = []
    for data in evidence:
        kinds = (['trend_summary', 'returns', 'trend', 'volume'] if trend else [])
        if caution:
            kinds += ['risk_summary']
        requested.extend(data['symbol']+':'+kind for kind in kinds
                         if data['symbol']+':'+kind in facts)
    if caution and evidence:
        requested.append('scope:limits')
    return requested


def selection_schema(facts):
    return {'type':'object', 'properties':{
        'mode':{'type':'string','enum':['analysis','concept','unavailable','clarify']},
        'fact_ids':{'type':'array','items':{'type':'string','enum':list(facts)},'maxItems':8},
    },'required':['mode','fact_ids'],'additionalProperties':False}


def render_selection(selection, evidence, facts, question, mandatory_facts=None, preserve_selection=False):
    if not isinstance(selection, dict) or selection.get('mode') not in {'analysis','concept','unavailable','clarify'}:
        raise ValueError('Invalid model selection')
    selected = selection.get('fact_ids')
    if not isinstance(selected,list) or len(selected)>8 or any(not isinstance(key,str) or key not in facts for key in selected):
        raise ValueError('Unknown fact selected')
    mode = selection['mode']
    if mode == 'clarify':
        return '분석할 종목의 종목코드(예: 005930)나 코스피·코스닥을 알려 주세요. 현재 자료에 없는 회사나 산업을 임의의 다른 종목으로 대신 분석하지 않습니다.'
    if mode == 'unavailable':
        return facts.get('scope:limits', LIMITATION)
    chosen = list(dict.fromkeys(selected))
    if mode == 'analysis':
        if not evidence and not mandatory_facts:
            return '분석할 한국 종목코드 또는 코스피·코스닥을 알려 주세요.'
        mandatory = list(mandatory_facts) if mandatory_facts is not None else [data['symbol']+':overview' for data in evidence]
        mandatory = list(dict.fromkeys(mandatory + required_price_facts(evidence, facts, question)))
        chosen = mandatory + [key for key in chosen if key not in mandatory and not key.startswith('concept:')]
    else:
        chosen = [key for key in chosen if key.startswith('concept:')]
    if not chosen:
        raise ValueError('No relevant evidence selected')
    count = re.search(r'(\d{1,2})\s*문장',question)
    minimum = len(mandatory) if mode == 'analysis' else 1
    limit = max(minimum, min(int(count[1]),8) if count else 6)
    if preserve_selection:
        limit = max(limit,len(chosen))
    text = '\n\n'.join(facts[key] for key in chosen[:limit])
    stale = [f"{d['name']}: 마지막 자료 {d['as_of']} ({d['stale_days']}일 전)" for d in evidence if d['stale_days']>7]
    if stale and mode=='analysis':
        text = '자료가 오래되어 현재 상황과 다를 수 있습니다. '+', '.join(stale)+'\n\n'+text
    if mode=='analysis' and len({d['as_of'] for d in evidence})>1:
        text = '종목별 기준일이 달라 동일 시점 비교가 아닙니다.\n\n'+text
    return text
