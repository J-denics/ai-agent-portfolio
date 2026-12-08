"""Compare financial receipt provenance with DART's latest-report selector.

This verifies receipt identity, not every historical amendment's accounting
effect. A newer filing is never silently mixed with the earlier API snapshot.
"""
from datetime import datetime
import dart
import filing_documents
from evidence_contract import audit_result

class VerifiedTools:
    def __init__(self, service): self.service=service

    def run(self,name,arguments):
        result=audit_result(self.service.run(name,arguments),{'name':name,'arguments':arguments})
        reports=[]
        for company in result.get('company_items',[]):
            reports.append((company,company.get('financials',{})))
        for company in (result.get('comparison') or {}).get('companies',[]):
            reports.extend((company,f) for f in company.get('periods',[]))
        for company,f in reports:
            if f.get('status')!='ok': continue
            revision={'status':'unverified','checked_at':datetime.now(dart.KST).isoformat(timespec='seconds')}
            f['revision_check']=revision
            try:
                key,generation=dart._credentials()
                corporation=company if company.get('corp_code') else f
                if not corporation.get('corp_code'):
                    corporation=dart._corporations(key,generation).get(company['symbol'],{})
                if not corporation.get('corp_code'): raise ValueError('Missing issuer identity')
                latest=filing_documents._lookup_filing(company['symbol'],corporation,f['year'],f['report_code'],key,generation)
                urls={m.get('source_url') for m in f.get('metrics',{}).values() if m.get('current') is not None}
                if not latest or None in urls or not urls: raise ValueError('Missing receipt')
                revision.update(latest_receipt=latest['receipt_no'],latest_url=latest['source_url'],
                                latest_filing_date=latest['filing_date'],latest_title=latest['title'])
                if urls=={latest['source_url']}:
                    revision['status']='matches_latest_filing'
                else:
                    revision['status']='different_latest_filing'
                    # Keep the earlier snapshot explicitly pinned. Never label
                    # its amounts as amended values without fetching them.
                    result.setdefault('errors',[]).append({'code':'revision_unverified','section':'revision',
                        'symbol':company['symbol'],'year':f['year'],
                        'message':f"{company.get('company_name',company['symbol'])} {f['year']}년 재무 수치의 접수번호가 최신 공시와 다릅니다. 표시한 과거 공시 금액에 이후 정정 내용이 반영됐는지 확인하지 못했습니다."})
            except Exception:
                result.setdefault('errors',[]).append({'code':'revision_unverified','section':'revision',
                    'symbol':company['symbol'],'year':f.get('year'),
                    'message':f"{company.get('company_name',company['symbol'])} 재무 수치의 최신 공시 접수번호 대조를 완료하지 못했습니다."})
        return result
