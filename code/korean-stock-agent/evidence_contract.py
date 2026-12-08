"""Evidence integrity and typed provenance, before prose generation."""
from copy import deepcopy
from datetime import datetime
import math
import re
from urllib.parse import urlparse
from market import KST

def finite(value):
    return type(value) in (int,float) and math.isfinite(value)

def audit_result(result, call):
    result=deepcopy(result)
    args=call['arguments']; expected=set(args['symbols'])
    checks=[]; invalid=[]; records=[]
    def check(ok, name):
        checks.append({'check':name,'passed':bool(ok)})
        if not ok: invalid.append(name)
    def finance(f, symbol, year):
        if f.get('status')!='ok': return
        revision=f.get('revision_check',{'status':'provider_snapshot_not_independently_verified'})
        records.append({'kind':'financial','symbol':symbol,'fiscal_year':f.get('year'),'report_code':f.get('report_code'),
                        'basis':f.get('basis'),'unit':f.get('currency'),'period':f.get('period_label'),
                        'observed_at':None,'retrieved_at':f.get('fetched_at'),
                        'source_url':f.get('source_url'),'revision':revision['status'],'revision_check':revision})
        check(symbol in expected and f.get('year')==year,'financial_identity_and_year')
        check(f.get('report_code')==args.get('report_code','11011') and f.get('basis')==args.get('basis','CFS'),'financial_report_and_basis')
        for key,m in f.get('metrics',{}).items():
            if m.get('current') is None: continue
            check(type(m['current']) is int,'exact_integer_amount:'+key)
            check(bool(re.fullmatch(r'[A-Z]{3}',str(m.get('currency','')))),'currency:'+key)
            check(str(year) in str(m.get('period_label','')),'metric_period:'+key)
        checks.append({'check':'filing_revision','status':revision['status'],
                       'receipt_url':f.get('source_url')})
    for item in result.get('items',[]):
        records.append({'kind':'price','symbol':item.get('symbol'),'observed_at':item.get('as_of'),
                        'retrieved_at':item.get('fetched_at'),'unit':item.get('unit'),
                        'fiscal_year':None,'report_code':None,'basis':None,
                        'source_url':item.get('source_url'),'revision':'provider_daily_snapshot'})
        check(item.get('symbol') in expected,'price_identity')
        try: valid_date=datetime.fromisoformat(item['as_of']).date()<datetime.now(KST).date()
        except (ValueError,KeyError,TypeError): valid_date=False
        check(valid_date,'closed_daily_bar_date')
        check(item.get('unit') in ('원','pt','포인트'),'price_unit')
        check(finite(item.get('metrics',{}).get('close')) and item['metrics']['close']>0,'positive_close')
        check(all(v is None or finite(v) for v in item.get('metrics',{}).values()),'finite_metrics')
        checks.append({'check':'price_freshness','stale_days':item.get('stale_days'),
                       'status':'stale' if item.get('stale_days',0)>7 else 'recent'})
    for company in result.get('company_items',[]):
        f={**company.get('financials',{}),'fetched_at':company.get('fetched_at')}
        finance(f,company.get('symbol'),args.get('year'))
    comparison=result.get('comparison')
    if comparison:
        years=list(range(args['start_year'],args['end_year']+1))
        check(comparison.get('years')==years,'comparison_year_range')
        check(comparison.get('basis')==args['basis'] and comparison.get('report_code')==args['report_code'],'comparison_scope')
        for company in comparison.get('companies',[]):
            check(company.get('symbol') in expected,'comparison_company')
            for period in company.get('periods',[]):
                check(period.get('year') in years,'comparison_period_year')
                finance(period,company.get('symbol'),period.get('year'))
    for doc in result.get('documents',[]):
        records.append({'kind':'document','symbol':doc.get('symbol'),'observed_at':doc.get('filing_date'),
                        'retrieved_at':doc.get('fetched_at'),'fiscal_year':doc.get('year'),'report_code':doc.get('report_code'),
                        'basis':None,'unit':None,'source_url':doc.get('source_url'),
                        'revision':'checked_by_filing_selector' if doc.get('status')=='ok' else 'unresolved',
                        'receipt':doc.get('receipt_no')})
        check(doc.get('symbol') in expected and doc.get('year')==args.get('year')
              and doc.get('report_code')==args.get('report_code'),'document_identity_and_period')
        if doc.get('status')=='ok':
            check(bool(doc.get('receipt_no') and doc.get('filing_date') and doc.get('source_url')),'document_receipt')
            checks.append({'check':'document_revision','status':'checked_by_filing_selector',
                           'receipt':doc.get('receipt_no')})
    for source in result.get('sources',[]):
        parsed=urlparse(source.get('url',''))
        check(parsed.scheme=='https' and parsed.hostname in ('finance.naver.com','dart.fss.or.kr','www.ifrs.org'),'source_origin')
    if invalid:
        # Quarantine the tool result as a unit: do not keep source IDs attached
        # to a different issuer/period after dropping one table.
        result={'name':call['name'],'facts':{},'sources':[],
                'errors':[{'code':'evidence_mismatch','message':'자료의 대상·기간·단위 검증을 통과하지 못했습니다.'}]}
    result['integrity_checks']=checks
    result['evidence_records']=records if not invalid else []
    return result


def cards_for(bundle, facts, context):
    sources={s['number']:s for s in bundle['sources']}
    cards={}
    for key,text in facts.items():
        ids=[int(n) for n in re.findall(r'\[(\d+)\]',text)]
        linked=[sources[n] for n in ids if n in sources]
        prefix=key.split(':')[0]
        symbols=[prefix] if prefix in context['symbols'] else context['symbols'] if linked else []
        kind=('concept' if key.startswith('concept:') else 'document' if key.startswith('doc:')
              else 'conditional_interpretation' if ':scenario_' in key
              else 'limitation' if key.startswith('scope:') or key.endswith('_status')
              else 'calculation' if any(s in key for s in ('trend','returns','margin','growth','volume','rsi','drawdown','volatility','comparison:','financial_summary'))
              else 'observation')
        cards[key]={'id':key,'kind':kind,'text':text,'symbols':symbols,'source_ids':list(dict.fromkeys(ids)),
                    'as_of':[s.get('as_of') for s in linked if s.get('as_of')],
                    'requested_fiscal_range':[context.get('start_year'),context.get('end_year')] if any(w in key for w in ('financial','history','comparison','doc:')) else None,
                    'report_code':context.get('report_code') if any(w in key for w in ('financial','history','comparison','doc:')) else None,
                    'basis':context.get('basis') if any(w in key for w in ('financial','history','comparison')) else None}
    if context.get('analysis_horizon'):
        text='사용자가 지정한 전망 기간은 '+context['analysis_horizon']+'입니다. 관측값이나 실적 수치가 아니라 질문의 시간 범위입니다.'
        facts['context:horizon']=text
        cards['context:horizon']={'id':'context:horizon','kind':'user_time_scope','text':text,'symbols':context['symbols'],'source_ids':[]}
    return cards
