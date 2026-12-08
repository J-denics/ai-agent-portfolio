"""Bounded recovery; never change an explicitly requested fiscal period."""
from copy import deepcopy
import time
from network_budget import budget, timeout

CATEGORIES = {
    'auth': {'010','011','012','901','not_configured','settings_changed'},
    'transient': {'network','provider_error','market_unavailable','800','900'},
    'missing': {'013','014','empty','not_found','no_data'},
    'target': {'company_not_found','invalid_arguments','unknown_tool'},
    'integrity': {'mismatched_report','ambiguous_period','superseded_filing','evidence_mismatch'},
    'limit': {'020','021','budget_exceeded'},
}

def category(code):
    return next((k for k,v in CATEGORIES.items() if code in v),'unavailable')

class Recovery:
    def __init__(self, service, max_calls=6, seconds=75, clock=time.monotonic):
        self.service,self.max_calls,self.seconds,self.clock=service,max_calls,seconds,clock
        self.started=clock()
        self.calls=0
        self.audit=[]

    def run(self, call, context, event):
        request=deepcopy(call)
        attempt=0
        action='initial'
        retained=None
        while True:
            left=self.seconds-(self.clock()-self.started)
            if self.calls>=self.max_calls or left<=0:
                result=deepcopy(retained) if retained else {'name':call['name'],'facts':{},'sources':[]}
                result['errors']=result.get('errors',[])+[{'code':'budget_exceeded','message':'자료 조회 한도에 도달했습니다.'}]
                self.audit.append({'name':request['name'],'arguments':deepcopy(request['arguments']),
                    'attempt':attempt,'action':'stop_budget','categories':['limit'],'error_codes':['budget_exceeded']})
                return request,result
            self.calls+=1; attempt+=1
            with budget(left):
                try:
                    timeout(1)
                    result=self.service.run(request['name'],request['arguments'])
                except Exception:
                    result={'name':request['name'],'facts':{},'sources':[],
                            'errors':[{'code':'provider_error','message':'자료 조회를 완료하지 못했습니다.'}]}
            errors=result.get('errors',[])
            if retained and errors and len(result.get('facts',{}))<len(retained.get('facts',{})):
                current_errors=deepcopy(errors)
                result=deepcopy(retained)
                result['errors']=result.get('errors',[])+current_errors
                errors=result['errors']
            kinds={category(e.get('code')) for e in errors}
            self.audit.append({'name':request['name'],'arguments':deepcopy(request['arguments']),
                'attempt':attempt,'action':action,'categories':sorted(kinds),
                'error_codes':[e.get('code') for e in errors]})
            if errors and kinds<={'transient'} and attempt<2:
                retained=deepcopy(result)
                event('progress',message='일시적인 조회 오류가 있어 같은 조건으로 한 번 더 확인하고 있습니다…')
                action='retry_same_scope'; continue
            # Only an automatically chosen year can move back, with provenance.
            if (errors and kinds<={'missing'} and attempt<2
                    and request['name']=='company_financials'
                    and not result.get('facts')
                    and context.get('fiscal_period_source',{}).get('kind')=='default'
                    and request['arguments']['year']>2015):
                request['arguments']['year']-=1
                action='previous_available_year'
                event('progress',message='기본 사업연도 자료가 없어 직전 연도를 별도 근거로 확인하고 있습니다…')
                continue
            # A report with no matching passage can be searched once more for a
            # broader section. An absent report or auth failure is not retried.
            if (errors and attempt<2 and request['name']=='filing_search' and kinds<={'missing','unavailable'}
                    and any(d.get('receipt_no') and not d.get('passages') for d in result.get('documents',[]))):
                request['arguments']['question']='사업의 내용 주요 위험 요인'
                action='broader_passage_search'
                event('progress',message='같은 공시의 사업·위험 항목으로 검색 범위를 넓혀 확인하고 있습니다…')
                continue
            return request,result
