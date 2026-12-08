"""Semantic intent -> validated context -> allowlisted research plan.

The local model describes the request; it cannot emit tool arguments or URLs.
Fiscal periods and forecast horizons have separate storage and provenance.
"""
from copy import deepcopy
from datetime import datetime
import re

from market import ALIASES, SYMBOLS, KST, valid_symbol
from research import report_parameters
from trend_research import HISTORY_FIELDS, comparison_parameters
from market_request import constrain

GOALS = ['observe', 'outlook', 'values', 'compare', 'explain', 'definition', 'method', 'capability']
DOMAINS = ['market', 'financial', 'filing', 'general']
NEEDS = ['prices', 'financials', 'filing_text', 'news', 'flows', 'macro', 'valuation', 'live_quotes', 'cash_flow']

def enum(values):
    return {'type':'string', 'enum':values}

PROPERTIES = {
    'goal':enum(GOALS), 'domain':enum(DOMAINS),
    'target_mode':enum(['keep','replace','combine','recent_pair','clarify']),
    'targets':{'type':'array','items':{'type':'string'},'maxItems':3},
    'followup':{'type':'boolean'},
    'fiscal_period':{'type':'string'}, 'horizon':{'type':'string'},
    'report_code':enum(['','11011','11012','11013','11014']), 'basis':enum(['','CFS','OFS']),
    'metrics':{'type':'array','items':enum(list(HISTORY_FIELDS))},
    'needs':{'type':'array','items':enum(NEEDS)},
    'topic':{'type':'string'},
}
INTENT_SCHEMA = {'type':'object','properties':PROPERTIES,'required':list(PROPERTIES),'additionalProperties':False}
INTENT_PROMPT = '''한국 주식 리서치의 질문 의도를 구조화한다. 답변이나 조회 도구를 생성하지 않는다.
question이 최우선, context와 user_history는 생략된 대상·목적·기간을 해석하는 데만 쓴다.
goal: observe 현재 상황, outlook 향후 방향·가능성·조건, values 수치, compare 비교,
explain 앞선 자료 설명, definition 개념 정의, method 분석 방법·필요 자료, capability 앱 기능.
전망이라는 단어가 없어도 앞으로 좋아질지·어떻게 볼지·방향을 묻는 질문은 outlook이다.
domain: market 주가·지수, financial 재무 수치, filing 공시 원문, general 일반 교육.
일반 개념·방법을 물으면 회사가 없어도 definition/method로 답할 수 있다.
targets: 명시된 대상의 종목코드. 제공된 known_targets와 이름이 연결되지 않으면 원래 이름을 적는다.
target_mode: replace 새 명시 대상, combine 기존 대상에 비교 대상 추가, keep 생략된 기존 대상 유지,
recent_pair 앞서 언급한 두 대상, clarify 대상 식별 불가. 모르는 새 회사는 이전 회사로 대체하지 않는다.
followup: 이전 요청의 일부를 바꾸거나 그 자료를 이어 설명하면 true. 회사만 바꾼 질문도 true.
후속 질문에서 생략된 goal/domain/needs는 context.intent를 따른다. 기간만 바꾸면 기존 목적을 유지한다.
fiscal_period: 재무 보고기간을 지정한 question의 원문 부분만 그대로 발췌. 없으면 빈 문자열.
horizon: 향후 전망 시점을 지정한 question의 원문 부분만 그대로 발췌. 없으면 빈 문자열.
두 시간축을 섞지 않는다. '2025년 실적을 바탕으로 2027년 주가'라면 fiscal_period=2025년, horizon=2027년.
전망 대화의 '2028년까지는?'은 horizon이고, 재무 대화의 '2024년으로'는 fiscal_period다.
report_code: 현재 질문에서 명시한 연간11011/반기11012/1분기11013/3분기11014, 없으면 빈 문자열.
basis: 현재 질문에서 명시한 연결CFS/별도OFS, 없으면 빈 문자열. 회계 개념 설명에서는 설정을 바꾸지 않는다.
metrics: 현재 질문에서 요구한 재무 항목만. 생략되면 빈 배열. 매출=revenue, 영업이익=operating_profit,
영업이익률=operating_margin. 기존 요청 항목은 서버가 followup일 때 상속한다.
needs: 답에 필요한 자료 종류. 시장 현재·전망은 prices 필요. 실적 기반 전망은 prices+financials.
재무 수치는 financials, 공시 본문은 filing_text. 뉴스news/투자자 순매수flows/금리·환율macro/
가치평가valuation/실시간 호가live_quotes/현금흐름cash_flow는 필요하면 적되 조회되었다고 가정하지 않는다.
방법·정의 질문은 조회 없이 설명 가능하므로 needs=[]. topic은 질문 목적을 한 문장으로 적는다.
명시되지 않은 전망 기간은 비워 두고, 반드시 필요한 대상만 되묻는다. JSON만 짧게 반환한다.'''


def validate_options(options=None):
    """Validate UI constraints without interpreting the question's dates."""
    options = options or {}
    result = {}
    year, report = report_parameters('', options.get('report_year'), options.get('report_code'))
    if year is not None:
        result.update(year=year, start_year=year, end_year=year)
    if options.get('start_year') not in (None, '') or options.get('end_year') not in (None, ''):
        result.update(comparison_parameters('',options.get('start_year'),options.get('end_year'),
                                             options.get('report_code'),options.get('basis')))
        result['year'] = result['end_year']
    if options.get('report_code'):
        result['report_code'] = report
    if options.get('basis'):
        if options['basis'] not in ('CFS','OFS'):
            raise ValueError('연결 또는 별도 재무제표 기준을 선택해 주세요.')
        result['basis'] = options['basis']
    return result


def validate_raw(raw, question):
    if not isinstance(raw,dict) or set(raw) != set(PROPERTIES):
        raise ValueError('의도 JSON 필드가 누락되었거나 추가되었습니다.')
    for key,spec in PROPERTIES.items():
        value = raw[key]
        expected = {'string':str,'array':list,'boolean':bool}[spec['type']]
        if not isinstance(value,expected) or ('enum' in spec and value not in spec['enum']):
            raise ValueError('의도 필드 형식 오류: '+key)
        if isinstance(value,list):
            if len(value)>spec.get('maxItems',len(NEEDS)+len(HISTORY_FIELDS)) or any(
                    not isinstance(v,str) or ('enum' in spec['items'] and v not in spec['items']['enum']) for v in value):
                raise ValueError('의도 배열 형식 오류: '+key)
    for key in ('fiscal_period','horizon'):
        if len(raw[key])>100 or raw[key] and raw[key] not in question:
            raise ValueError(key+'는 현재 질문의 원문 부분을 그대로 발췌해야 합니다.')
    if raw['fiscal_period'] and raw['fiscal_period']==raw['horizon']:
        raise ValueError('같은 기간을 사업연도와 전망 기간에 동시에 배정할 수 없습니다.')
    if raw['domain']=='financial' and raw['goal']!='outlook' and raw['horizon']:
        raise ValueError('재무 수치·비교의 기간 변경은 fiscal_period입니다. horizon은 향후 주가·시장 전망에만 사용하세요.')
    if raw['horizon'] and re.search(re.escape(raw['horizon'])+r'\s*[1-4]\s*분기',question):
        raise ValueError('전망 기간 바로 뒤에 분기가 있습니다. horizon에 그 분기까지 원문 그대로 포함하세요.')
    if raw['goal'] not in ('definition','method','capability'):
        dates = re.findall(r'(?<!\d)20\d{2}(?!\d)|재작년|작년|지난해|올해|내년|내후년',question)
        if any(date not in raw['fiscal_period']+raw['horizon'] for date in dates):
            raise ValueError('현재 질문의 기간 '+', '.join(dates)+'를 fiscal_period 또는 horizon에 원문 그대로 배정하세요.')


def mentioned_symbols(question):
    text = question.casefold().replace(' ','')
    result = []
    names = {**{v.casefold():k for k,v in SYMBOLS.items()}, **ALIASES}
    for name,code in sorted(names.items(),key=lambda i:-len(i[0])):
        if name in text:
            result.append(code)
            text = text.replace(name,'')
    result += re.findall(r'(?<![\w])\d{4}[0-9A-HJ-NP-TV-Z][0-9KLMN](?![0-9A-Z])',question.upper())
    result = list(dict.fromkeys(result))
    def position(code):
        candidates=[question.casefold().find(n) for n,c in names.items() if c==code and n in question.casefold()]
        if code.casefold() in question.casefold(): candidates.append(question.casefold().find(code.casefold()))
        return min(candidates) if candidates else len(question)
    return sorted(result,key=position)


def build_plan(raw, question, previous, options=None):
    raw=deepcopy(raw)
    # outlook is this app's market-direction contract. Financial evidence can
    # support it, but may not silently replace the price/current-state part.
    if raw.get('goal')=='outlook': raw['domain']='market'
    # A future fiscal year cannot be an observed filing period. In a forecast
    # intent it belongs to the horizon; historical fiscal context is retained.
    # Conflicting distinct horizons remain ambiguous and are not guessed.
    fiscal_years=re.findall(r'(?<!\d)(20\d{2})(?!\d)',str(raw.get('fiscal_period','')))
    if raw.get('goal')=='outlook' and fiscal_years and all(int(y)>datetime.now(KST).year for y in fiscal_years):
        if raw.get('horizon') and raw['horizon']!=raw['fiscal_period']:
            raise ValueError('서로 다른 미래 기간이 있습니다. 전망 기간과 과거 재무 기간을 구분하세요.')
        raw['horizon']=raw['fiscal_period']
        raw['fiscal_period']=''
    # An exact echo of the server's previous horizon is inheritance, not a
    # newly extracted period. Other invented quotations remain invalid.
    if (raw.get('followup') and raw.get('horizon') and raw['horizon'] not in question
            and raw['horizon']==previous.get('analysis_horizon')):
        raw['horizon']=''
    validate_raw(raw,question)
    context = deepcopy(previous)
    context.setdefault('symbols',[])
    recent = list(dict.fromkeys(context.get('recent_symbols',[])+context['symbols']))
    explicit = mentioned_symbols(question)
    names = {**{name.casefold():code for code,name in SYMBOLS.items()}, **ALIASES}
    targets = [names.get(t.casefold(),t.upper()) for t in raw['targets']]
    # Allow model resolution of market aliases, but never invented company codes.
    allowed = set(explicit+recent+['KOSPI','KOSDAQ'])
    unresolved = any(not valid_symbol(t) or t not in allowed for t in targets)
    if explicit and all(valid_symbol(t) for t in targets):
        targets = explicit
        unresolved = False
    mode = raw['target_mode']
    if mode=='combine':
        selected = list(dict.fromkeys(context['symbols']+targets))
    elif mode=='recent_pair':
        selected = recent[-2:]
    elif mode=='keep' and not explicit:
        selected = targets or context['symbols']
    else:
        selected = targets
    if len(selected)>3:
        raise ValueError('한 번에 최대 3개 대상까지 지정해 주세요.')
    context['symbols'] = [] if unresolved else selected
    context['recent_symbols'] = list(dict.fromkeys(recent+context['symbols']))[-6:]
    old = previous.get('intent',{})
    # Periods are parsed only from the semantic parser's exact fiscal quotation.
    period = raw['fiscal_period']
    if period and re.search(r'20\d{2}|재작년|지지난해|작년|지난해|올해|전년|금년|\d+\s*(?:개)?년',period):
        params = comparison_parameters(period, report_code=context.get('report_code'),
                                       basis=context.get('basis'))
        context.update(params, year=params['end_year'])
        context['fiscal_period_source'] = {'kind':'user','text':period}
    # Literal accounting constraints are not an intent classifier. They take
    # precedence over stale model copies after the request is interpreted.
    if raw['goal'] not in ('definition','method','capability'):
        if '별도' in question and '연결' not in question: context['basis']='OFS'
        if '연결' in question and '별도' not in question: context['basis']='CFS'
        report_question=question.replace(raw['horizon'],'') if raw['horizon'] else question
        report_terms = re.findall(r'[1-4]\s*분기|첫\s*분기|삼\s*분기|반기|상반기|연간|사업보고서|연말',report_question)
        if report_terms:
            _,report=report_parameters(' '.join(report_terms))
            context['report_code']=report or context.get('report_code','11011')
    overrides = validate_options(options)
    context.update(overrides)
    if overrides:
        context['fiscal_period_source'] = {'kind':'ui','text':'명시한 재무 조회 설정'}
    horizon = raw['horizon'] or (previous.get('analysis_horizon','') if raw['followup'] else '')
    context['analysis_horizon'] = horizon
    context['horizon_source'] = 'user' if raw['horizon'] else 'inherited' if horizon else 'unspecified'
    fields = raw['metrics'] or (previous.get('requested_fields',[]) if raw['followup'] and raw['domain'] in ('financial','filing',old.get('domain')) else [])
    context['requested_fields'] = list(dict.fromkeys(fields))
    market_fields, price_only = constrain(raw,question,previous)
    context.update(requested_market_fields=market_fields,price_only_scope=price_only)
    needs = list(dict.fromkeys(raw['needs']))
    conceptual = raw['goal'] in ('definition','method','capability')
    if conceptual:
        needs = []
    elif price_only:
        needs = ['prices']
    elif raw['domain']=='market' and 'prices' not in needs:
        needs.insert(0,'prices')
    elif raw['domain']=='financial' and 'financials' not in needs:
        needs.insert(0,'financials')
    elif raw['domain']=='filing' and 'filing_text' not in needs:
        needs.insert(0,'filing_text')
    needs.sort(key=NEEDS.index)
    requirements = ['question_answered','source_and_period']
    if raw['goal']=='outlook':
        requirements += ['current_situation','upside_conditions','downside_conditions','relevant_data_limits']
    intent = {**deepcopy(raw),'targets':context['symbols'],'needs':needs,
              'metrics':context['requested_fields'],'horizon':horizon,'answer_requirements':requirements,
              'report_code':context.get('report_code'),'basis':context.get('basis'),'topic':question}
    context.update(intent=intent,topic=question)
    missing = ('target' if unresolved or mode=='clarify' or not conceptual and not context['symbols']
               else 'comparison' if raw['goal']=='compare' and len(context['symbols'])<2 and mode=='combine' else '')
    if missing:
        return {'action':'clarify','clarification':missing,'query':question,'reason':'필수 분석 대상 확인',
                'topic':raw['topic'],'symbols':context['symbols'],'use_evidence':False,'tools':[]},context
    calls, requirements_data = [],[]
    companies = [s for s in context['symbols'] if s not in ('KOSPI','KOSDAQ')]
    year = context.get('year') or datetime.now(KST).year-1
    arguments = {'symbols':companies,'year':year,'report_code':context.get('report_code','11011'),
                 'basis':context.get('basis','CFS')}
    query = question + ('\n요청 재무 항목: '+' · '.join(HISTORY_FIELDS[f][0] for f in fields) if fields else '')
    for need in needs:
        call = None
        if need=='prices':
            call = {'name':'market_prices','arguments':{'symbols':context['symbols']}}
        elif need=='financials' and companies:
            start,end = context.get('start_year') or year,context.get('end_year') or year
            if len(companies)>1 or start!=end or any(f in fields for f in HISTORY_FIELDS if HISTORY_FIELDS[f][1]!='metrics'):
                call = {'name':'compare_financials','arguments':{**arguments,'start_year':start,'end_year':end,'question':query}}
                call['arguments'].pop('year')
            else:
                call = {'name':'company_financials','arguments':arguments.copy()}
        elif need=='filing_text' and companies:
            call = {'name':'filing_search','arguments':{**arguments,'symbols':companies[:2],'question':query}}
            call['arguments'].pop('basis')
        requirements_data.append({'kind':need,'status':'planned' if call else 'not_connected',
                                  'tool':call['name'] if call else None})
        if call:
            calls.append(call)
    if any(c['name']!='market_prices' for c in calls) and context.get('year') is None:
        context.update(year=year,start_year=year,end_year=year,
                       fiscal_period_source={'kind':'default','text':'직전 사업연도'})
    intent['data_requirements'] = requirements_data
    return {'action':'lookup' if calls else 'answer','query':question,'topic':question,
            'symbols':context['symbols'],'reason':question,'tools':calls,'use_evidence':bool(calls)},context


class SemanticPlanner:
    def __init__(self, model_call):
        self.model_call = model_call

    def resolve(self, question, model, session, options=None):
        from dialogue import _call_json
        validate_options(options)
        context=session['context']
        previous={key:context.get(key) for key in ('symbols','recent_symbols','year','start_year','end_year','report_code','basis','requested_fields','requested_market_fields','price_only_scope','analysis_horizon')}
        previous['intent']={key:context.get('intent',{}).get(key) for key in ('goal','domain','needs')}
        explicit=mentioned_symbols(question)
        candidates=list(dict.fromkeys(explicit+context.get('recent_symbols',[])+context.get('symbols',[])))
        data = {'examples':[
                    {'question':'주식을 고르려면 무엇을 살펴봐야 하죠?','goal':'method','domain':'general','needs':[]},
                    {'question':'현대차의 사업이 더 나아질 가능성이 있을까?','goal':'outlook','domain':'market','needs':['prices','financials']},
                    {'previous':'2025년 매출 조회','question':'2023년으로 변경해 줘','goal':'values','domain':'financial','fiscal_period':'2023년','horizon':''},
                    {'previous':'지수의 향후 두 달 전망','question':'다른 지수도 같은 기간으로 봐 줘','goal':'outlook','domain':'market','fiscal_period':'','horizon':'','followup':True}],
                'today_kst':datetime.now(KST).date().isoformat(),'context':previous,
                'known_targets':{code:SYMBOLS.get(code,code) for code in candidates},
                'recognized_in_current_question':explicit,
                'user_history':[m['content'][:300] for m in session['history'][-4:] if m['role']=='user'],
                'question':question}
        for attempt in range(2):
            try:
                raw = _call_json(self.model_call,model,INTENT_PROMPT,data,INTENT_SCHEMA,1100)
                return build_plan(raw,question,session['context'],options)
            except ValueError as exc:
                data['repair'] = {'error':str(exc)[:200],'current_question':question,
                                  'instruction':'이전 대화가 아니라 현재 질문을 해석하세요. 기간은 번역하거나 숫자로 바꾸지 말고 질문 원문에서 복사하세요.'}
        raise ValueError('질문의 대상·목적·기간을 구분하지 못했습니다. 분석할 대상과 확인할 내용을 나누어 적어 주세요.')
