"""Public filing fixtures only: credentials and network calls are mocked."""
from copy import deepcopy
from datetime import datetime
import io
import json
import os
import unittest
from unittest.mock import patch
import zipfile

import dart
import filing_documents as documents


KEY = 'a' * 40
SYMBOL, CORP, RECEIPT = '005930', '00126380', '20260310002820'
COMPANY = {'corp_code':CORP, 'company_name':'삼성전자'}
XML = '''<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><DOCUMENT-NAME>사업보고서</DOCUMENT-NAME>
<SECTION-1><TITLE>II. 사업의 내용</TITLE>
<SECTION-2><TITLE>1. 사업의 개요</TITLE><P>당사는 메모리 반도체와 스마트폰을 생산하며 다양한 제품을 국내외 고객에게 공급하고 있습니다.</P></SECTION-2>
<SECTION-2><TITLE>5. 위험관리 및 파생거래</TITLE><P>해외 거래에서 발생하는 환율 변동 위험을 관리하기 위해 통화별 자산과 부채를 점검하고 있습니다.</P>
<P>원재료 가격 상승과 공급망 불안정에 따른 위험이 있으며 대체 공급처 확보를 추진하고 있습니다.</P>
<TABLE><TR><TH>위험 구분</TH><TH>대응 방법</TH></TR><TR><TD>환율 위험</TD><TD>통화별 자산과 부채 점검</TD></TR></TABLE>
</SECTION-2></SECTION-1><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<P>연결재무제표는 회계기준에 따라 작성되었으며 자세한 사항은 주석에 설명되어 있습니다.</P></SECTION-1></DOCUMENT>'''


def archive(items=None):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for name, text in (items or {RECEIPT+'.xml':XML}).items():
            zip_file.writestr(name, text.encode('utf-8') if isinstance(text,str) else text)
    return stream.getvalue()


def filing(title='사업보고서 (2025.12)', receipt=RECEIPT, date='20260310', **extras):
    return {'corp_code':CORP, 'report_nm':title, 'rcept_no':receipt, 'rcept_dt':date, 'rm':'', **extras}


class FilingDocumentTests(unittest.TestCase):
    def setUp(self):
        for replacement in (patch.dict(os.environ, {'DART_API_KEY':''}), patch.object(dart,'_override',None),
                patch.object(dart,'_now',return_value=datetime(2026,10,28,tzinfo=dart.KST))):
            replacement.start()
            self.addCleanup(replacement.stop)
        dart._invalidate()
        self.addCleanup(dart._invalidate)

    def test_dart_titles_paragraphs_and_table_structure_keep_provenance(self):
        passages = documents.parse_document_zip(archive(), SYMBOL, RECEIPT)
        risk = next(p for p in passages if p['text'].startswith('해외 거래'))
        self.assertEqual(risk['title_path'], ['II. 사업의 내용','5. 위험관리 및 파생거래'])
        self.assertEqual(risk['section'], 'II. 사업의 내용 > 5. 위험관리 및 파생거래')
        self.assertEqual(risk['receipt_no'], RECEIPT)
        self.assertEqual(risk['source_url'], 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+RECEIPT)
        self.assertTrue(risk['id'].startswith(SYMBOL+'-'+RECEIPT+'-p'))
        table = next(p for p in passages if p['kind']=='table')
        self.assertIn('위험 구분 | 대응 방법\n환율 위험 | 통화별 자산과 부채 점검', table['text'])
        last = passages[-1]
        self.assertEqual(last['title_path'], ['III. 재무에 관한 사항'])
        self.assertEqual(len({p['id'] for p in passages}), len(passages))

    def test_html_active_content_and_external_attributes_never_leave_parser(self):
        html = '<!DOCTYPE html><html><head><title>hidden title</title></head><body><h1>위험관리</h1>' \
            '<p>사업에는 환율 위험이 있으며 <b>통화 위험을 관리합니다.</b><script>steal_secret()</script></p>' \
            '<style>hidden styles</style><iframe>hidden iframe</iframe><p>공급망 위험에 대비한 대체 거래처를 확보하고 있습니다.</p></body></html>'
        passages = documents.parse_document_zip(archive({'body.html':html}), SYMBOL, RECEIPT)
        text = json.dumps(passages,ensure_ascii=False)
        for hidden in ('steal_secret','hidden title','hidden styles','hidden iframe','<b>'):
            self.assertNotIn(hidden,text)
        self.assertEqual(passages[0]['title_path'],['위험관리'])

    def test_long_passages_and_tables_are_bounded_without_numeric_recalculation(self):
        text = '위험은 시장 상황에 따라 달라지며 관련 사항을 지속적으로 점검합니다. ' * 100
        rows = ''.join(f'<TR><TD>환율 위험 {n}</TD><TD>{n*1000:,}</TD></TR>' for n in range(100))
        xml = '<DOCUMENT><SECTION-1><TITLE>위험</TITLE><P>'+text+'</P><TABLE><TR><TH>항목</TH><TH>금액</TH></TR>'+rows+'</TABLE></SECTION-1></DOCUMENT>'
        passages = documents.parse_document_zip(archive({RECEIPT+'.xml':xml}),SYMBOL,RECEIPT)
        self.assertGreater(len(passages),4)
        self.assertTrue(all(len(p['text'])<=1200 for p in passages))
        self.assertTrue(all('항목 | 금액' in p['text'] for p in passages if p['kind']=='table'))
        selected = documents.select_passages(passages,'위험 설명',limit=8)
        self.assertLessEqual(len(selected),8)
        self.assertLessEqual(sum(len(p['text']) for p in selected),9600)
        self.assertLessEqual(sum(p['kind']=='table' for p in selected),2)

    def test_main_receipt_document_excludes_other_attachments(self):
        passages = documents.parse_document_zip(archive({RECEIPT+'.xml':XML,
            'audit.xml':'<P>첨부된 다른 회사의 감사보고서 문단이며 선택되어서는 안 됩니다.</P>'}),SYMBOL,RECEIPT)
        self.assertNotIn('다른 회사',json.dumps(passages,ensure_ascii=False))
        with self.assertRaises(dart.DartError) as error:
            documents.parse_document_zip(archive({'one.xml':'<P>본문 하나</P>','two.xml':'<P>본문 둘</P>'}),SYMBOL,RECEIPT)
        self.assertEqual(error.exception.code,'ambiguous_document')

    def test_unsafe_zip_paths_entities_and_archive_bounds_are_rejected(self):
        for name in ('../escape.xml','C:/escape.xml','/escape.xml'):
            with self.subTest(name=name),self.assertRaises(dart.DartError):
                documents.parse_document_zip(archive({name:XML}),SYMBOL,RECEIPT)
        evil = '<!DOCTYPE DOCUMENT SYSTEM "https://evil.example/entity"><DOCUMENT><P>text</P></DOCUMENT>'
        with self.assertRaises(dart.DartError) as error:
            documents.parse_document_zip(archive({RECEIPT+'.xml':evil}),SYMBOL,RECEIPT)
        self.assertEqual(error.exception.code,'unsafe_document')
        with patch.object(documents,'MAX_FILES',1),self.assertRaises(dart.DartError):
            documents.parse_document_zip(archive({'one.xml':XML,'two.xml':XML}),SYMBOL,RECEIPT)
        with patch.object(documents,'MAX_MEMBER_BYTES',100),self.assertRaises(dart.DartError):
            documents.parse_document_zip(archive(),SYMBOL,RECEIPT)

    def test_document_api_xml_error_is_sanitized(self):
        payload = ('<result><status>010</status><message>'+KEY+'</message></result>').encode()
        with self.assertRaises(dart.DartError) as error:
            documents.parse_document_zip(payload,SYMBOL,RECEIPT)
        self.assertEqual(error.exception.code,'010')
        self.assertNotIn(KEY,str(error.exception))

    def test_search_synonyms_and_unrelated_question(self):
        passages = documents.parse_document_zip(archive(),SYMBOL,RECEIPT)
        selected = documents.select_passages(passages,'삼성전자 공시 본문 리스크 알려줘','삼성전자',SYMBOL)
        self.assertTrue(selected)
        self.assertTrue(any('위험' in p['text'] for p in selected))
        self.assertEqual(documents.select_passages(passages,'삼성전자 사업보고서에서 오늘날씨 알려줘','삼성전자',SYMBOL),[])
        self.assertTrue(documents.select_passages(passages,'삼성전자 사업보고서 요약해줘','삼성전자',SYMBOL))

    def test_correction_cover_is_not_mistaken_for_current_business_text(self):
        passages = [{'id':'a','section':'정정신고','title_path':['정정신고'],'text':'위험 항목의 정정 전 내용과 정정 후 내용이 함께 기재되어 있습니다.','kind':'paragraph'},
            {'id':'b','section':'사업의 내용','title_path':['사업의 내용'],'text':'위험 관리를 위해 신규 거래처와 공급 계약을 조정하고 있습니다.','kind':'paragraph'}]
        result = documents.select_passages(passages,'위험 요인')
        self.assertEqual([p['id'] for p in result],['b'])

    def test_business_and_risk_search_excludes_other_company_governance_and_address_tables(self):
        passages = documents.parse_document_zip(archive(),SYMBOL,RECEIPT)
        extras = [
            {'section':'VII. 주주에 관한 사항','title_path':['VII. 주주에 관한 사항'],
             'text':'최대주주인 다른 회사의 사업현황입니다. '+('건설 사업과 패션 사업 및 자동차 사업을 영위합니다. '*20),'kind':'paragraph'},
            {'section':'VI. 이사회에 관한 사항','title_path':['VI. 이사회에 관한 사항'],
             'text':'이사회 | 사업 현황\n'+('사업 회의 | 사업 검토\n'*30),'kind':'table'},
            {'section':'II. 사업의 내용 > 원재료 및 설비','title_path':['II. 사업의 내용','원재료 및 설비'],
             'text':'지역 | 사업장 | 소재지\n'+('사업장 | 서울시 사업장 주소\n'*30),'kind':'table'}]
        for index,p in enumerate(extras):
            p['id']='unwanted'+str(index)
        result = documents.select_passages(passages+extras,'주요 사업과 리스크를 분석해줘')
        self.assertFalse(any(p['id'].startswith('unwanted') for p in result))
        self.assertTrue(any('사업의 개요' in p['section'] for p in result[:4]))
        self.assertTrue(any('위험관리' in p['section'] for p in result[:4]))
        shareholders = documents.select_passages(passages+extras,'최대주주의 사업현황 알려줘')
        self.assertTrue(any(p['id']=='unwanted0' for p in shareholders))

    def test_current_business_seed_outranks_short_statutory_purpose_fragments(self):
        passages = [
            {'id':'purpose1','section':'I. 회사의 개요 > 1. 회사의 개요','title_path':['I. 회사의 개요','1. 회사의 개요'],
             'text':'-. 전자상거래 및 인터넷 관련사업-. 전기 각호와 관련되는 사업 및 투자','kind':'paragraph'},
            {'id':'purpose2','section':'I. 회사의 개요 > 1. 회사의 개요','title_path':['I. 회사의 개요','1. 회사의 개요'],
             'text':'-. 평생교육 및 평생교육시설 운영업사업부문별 보다 자세한 사항은 사업의 내용을 참고하시기 바랍니다.','kind':'paragraph'},
            {'id':'purpose3','section':'I. 회사의 개요 > 5. 정관에 관한 사항','title_path':['I. 회사의 개요','5. 정관에 관한 사항'],
             'text':'정관상 사업목적 현황입니다. 사업 목적에는 실제 영위하지 않는 사업과 미래에 검토할 사업도 포함되므로 현재 생산 및 판매 중인 제품의 현황을 뜻하지 않습니다.','kind':'paragraph'},
            {'id':'current','section':'II. 사업의 내용 > 1. 사업의 개요','title_path':['II. 사업의 내용','1. 사업의 개요'],
             'text':'당사의 주력 제품은 메모리 반도체이며 국내외 생산시설에서 주요 제품을 생산하고 판매하고 있습니다. 고객 수요에 맞춰 메모리 제품과 관련 부품을 제조하는 사업을 영위합니다.','kind':'paragraph'},
            {'id':'risk','section':'II. 사업의 내용 > 5. 위험관리','title_path':['II. 사업의 내용','5. 위험관리'],
             'text':'외화 표시 자산과 부채의 환율 변동 위험을 관리하며 시장 위험과 유동성 위험을 정기적으로 점검합니다.','kind':'paragraph'}]
        for question in ('주요 사업과 리스크를 분석해줘','주요 사업을 알려줘'):
            with self.subTest(question=question):
                result = documents.select_passages(passages,question)
                self.assertEqual(result[0]['id'],'current')
                self.assertFalse(any(p['id'].startswith('purpose') for p in result))
        self.assertEqual(documents.select_passages(passages,'주요 사업과 리스크를 분석해줘')[1]['id'],'risk')
        result = documents.select_passages(passages,'정관의 목적사업과 인터넷 사업')
        self.assertTrue(any(p['id']=='purpose1' for p in result))

    def test_segment_difference_uses_activity_definitions_before_financial_shares(self):
        def p(identifier,text,section='I. 회사의 개요 > 1. 회사의 개요'):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        passages=[p('money','AA 부문의 매출비중은 60%이고 BB 부문의 매출비중은 40%입니다. 부문별 영업이익과 매출비중은 전년 대비 달라졌습니다.','II. 사업의 내용 > 7. 기타 참고사항'),
                  p('aa','AA 부문은 가전제품과 휴대전화를 생산하고 판매하는 사업으로 구성되어 있습니다. 소비자 수요에 대응하는 다양한 제품과 서비스를 제공하고 있습니다.'),
                  p('bb','BB 부문은 메모리 반도체와 컴퓨팅 부품을 제조하고 판매하는 사업으로 구성되어 있습니다. 고객사의 생산 요구에 맞추어 제품을 공급하고 있습니다.')]
        result=documents.select_passages(passages,'AA와 BB 부문의 차이를 설명해줘')
        self.assertEqual({p['id'] for p in result[:2]},{'aa','bb'})
        self.assertNotIn('money',[p['id'] for p in result])
        single=documents.select_passages(passages,'BB 사업부 설명을 찾아줘')
        self.assertEqual(single[0]['id'],'bb')
        self.assertNotIn('aa',[p['id'] for p in single])

    def test_named_business_topic_keeps_detailed_section_over_generic_overview(self):
        passages=[
            {'id':'general','section':'II. 사업의 내용 > 1. 사업의 개요','title_path':['II. 사업의 내용','1. 사업의 개요'],
             'text':'당사는 광고와 커머스 사업 및 금융 서비스를 영위하고 있습니다. 다양한 사업을 운영하며 서비스 부문과 제품 구성을 확장하고 사업 경쟁력을 강화하고 있습니다.','kind':'paragraph'},
            {'id':'commerce','section':'II. 사업의 내용 > 7. 기타 참고사항','title_path':['II. 사업의 내용','7. 기타 참고사항'],
             'text':'당사의 커머스 사업은 온라인 상품 판매를 연결하는 플랫폼 서비스입니다. 커머스 판매자는 상품을 등록하며 커머스 고객은 검색 서비스를 통해 상품을 비교하고 구매합니다.','kind':'paragraph'},
            {'id':'other','section':'II. 사업의 내용 > 1. 사업의 개요','title_path':['II. 사업의 내용','1. 사업의 개요'],
             'text':'당사는 광고 제품과 서비스를 생산하고 판매하는 사업을 운영하고 있습니다. 주요 광고 사업부문은 새로운 제품을 공급하고 판매 사업의 경쟁력을 높이고 있습니다.','kind':'paragraph'}]
        result=documents.select_passages(passages,'커머스 사업 설명을 찾아 요약해줘')
        self.assertEqual(result[0]['id'],'commerce')
        self.assertNotIn('other',[p['id'] for p in result])

    def test_specific_risk_does_not_fall_back_to_unrelated_generic_risk(self):
        def p(identifier,text):
            return {'id':identifier,'text':text,'section':'II. 사업의 내용 > 5. 위험관리',
                    'title_path':['II. 사업의 내용','5. 위험관리'],'kind':'paragraph'}
        generic=p('generic','회사는 환율 변동 위험과 신용 위험을 관리하며 다양한 재무 위험을 정기적으로 점검하고 있습니다.')
        supply=p('supply','원재료 공급망 중단과 납품 차질 위험에 대비하여 대체 공급처를 확보하고 관련 위험을 점검합니다.')
        result=documents.select_passages([generic,supply],'공급망 관련 위험을 찾아줘')
        self.assertEqual([p['id'] for p in result],['supply'])
        self.assertEqual(documents.select_passages([generic],'공급망 관련 위험을 찾아줘'),[])
        self.assertTrue(documents.select_passages([generic],'위험 요인'))

    def test_short_valid_definition_and_risk_stay_available(self):
        passages=[{'id':'product','text':'당사의 주력 제품은 메모리 반도체이며 제품을 국내외 고객에게 판매합니다.',
                   'section':'II. 사업의 내용 > 1. 사업의 개요','title_path':['II. 사업의 내용','1. 사업의 개요'],'kind':'paragraph'},
                  {'id':'risk','text':'환율 변동에 따른 위험을 관리하고 유동성 위험을 정기적으로 점검합니다.',
                   'section':'II. 사업의 내용 > 5. 위험관리','title_path':['II. 사업의 내용','5. 위험관리'],'kind':'paragraph'}]
        self.assertEqual(documents.select_passages(passages,'주요 제품과 사업을 설명해줘')[0]['id'],'product')
        self.assertEqual(documents.select_passages(passages,'환율 위험 요인')[0]['id'],'risk')

    def test_evidence_instructions_do_not_become_business_subjects(self):
        def p(identifier,text,section):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        passages=[p('business','당사는 측정 장비 제품을 생산하고 판매하며 검사 소프트웨어 서비스를 운영하는 사업을 영위하고 있습니다.',
                    'II. 사업의 내용 > 1. 사업의 개요'),
                  p('provision','과거 손실 경험을 근거로 대손충당금을 설정하며 공통 사업 자산의 배부 기준으로 매출처를 이용합니다.',
                    'III. 재무에 관한 사항 > 8. 기타 재무에 관한 사항')]
        for instruction in ('근거로','바탕으로','토대로','기준으로','기반으로','기초로'):
            with self.subTest(instruction=instruction):
                result=documents.select_passages(passages,f'사업보고서 본문을 {instruction} 주요 사업을 설명하고 출처를 알려줘')
                self.assertEqual(result[0]['id'],'business')
                self.assertNotIn('provision',[x['id'] for x in result])

    def test_operating_result_question_requires_metrics_in_body(self):
        section='IV. 이사의 경영진단 및 분석의견 > 3. 재무상태 및 영업실적'
        def p(identifier,text,where=section):
            return {'id':identifier,'text':text,'section':where,'title_path':where.split(' > '),'kind':'paragraph'}
        asset=p('asset','자산 증가의 주요 원인은 금융상품 증가와 시설투자이며 자본 증가의 원인은 기타포괄손익 변동입니다.')
        profit=p('profit','제품 수요 증가에 따른 판매량 확대의 영향으로 매출과 영업이익은 전년 대비 증가하였습니다.')
        owner=p('owner','주요 주주의 지분 변동 원인은 상속이며 현재 소유 주식수와 지분율은 전년 대비 증가하였습니다.',
                'I. 회사의 개요 > 2. 회사의 연혁')
        receivable=p('receivable','단기차입금은 매출채권할인 규모에 따라 변동하며 매출채권 증가로 당기 부채가 증가했습니다.')
        result=documents.select_passages([asset,owner,receivable,profit],'회사가 설명한 영업실적 변동 원인을 알려줘')
        self.assertEqual([x['id'] for x in result],['profit'])
        self.assertEqual(documents.select_passages([asset,owner,receivable],'영업실적 변동 원인'),[])

    def test_revenue_change_prefers_actual_management_explanation(self):
        def p(identifier,text,section):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        actual=p('actual','주요 제품 판매가격 상승의 영향으로 당기 매출액은 전년 대비 증가하였으며 판매량 또한 늘었습니다.',
                 'IV. 이사의 경영진단 및 분석의견 > 3. 재무상태 및 영업실적')
        fx=p('fx','당사는 해외 매출의 상당 부분이 외화로 발생하기 때문에 매출의 환율 변동 위험에 노출됩니다.',
             'II. 사업의 내용 > 5. 위험관리 및 파생거래')
        warning=p('warning','미래 매출 변화는 예상과 다를 수 있으며 여러 불확실성에 따라 매출 증가나 감소가 발생할 수 있습니다.',
                  'IV. 이사의 경영진단 및 분석의견 > 1. 예측정보에 대한 주의사항')
        result=documents.select_passages([fx,warning,actual],'매출 변동 이유를 설명해줘')
        self.assertEqual(result[0]['id'],'actual')
        self.assertNotIn('warning',[x['id'] for x in result])

    def test_cost_and_results_keep_both_requested_subjects(self):
        section='IV. 이사의 경영진단 및 분석의견 > 3. 재무상태 및 영업실적'
        def p(identifier,text):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        cost=p('cost','영업비용은 신규 채용에 따른 인건비 증가와 정보 시스템 투자 영향으로 전년 대비 증가하였습니다.')
        performance=p('performance','당기 매출은 신규 고객 확대의 영향으로 증가했으며 영업이익 역시 전년 대비 증가하였습니다.')
        asset=p('asset','당기 자산 증가는 금융상품 증가의 영향이며 자본 또한 전년 대비 크게 증가하였습니다.')
        result=documents.select_passages([asset,performance,cost],'영업비용과 실적 변화에 관한 설명을 찾아줘')
        self.assertEqual({x['id'] for x in result[:2]},{'cost','performance'})
        self.assertNotIn('asset',[x['id'] for x in result])

    def test_profitability_cause_does_not_use_dividend_policy(self):
        def p(identifier,text,section):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        policy=p('policy','수익성 중심의 성장과 잉여현금흐름 증가를 달성한 이후 적정 시기에 주주환원정책을 검토할 계획입니다.',
                 'III. 재무에 관한 사항 > 6. 배당에 관한 사항')
        actual=p('actual','판매량 감소에 따른 고정비 부담의 영향으로 영업손실이 증가하였으며 수익성이 악화되었습니다.',
                 'IV. 이사의 경영진단 및 분석의견 > 3. 재무상태 및 영업실적')
        self.assertEqual([x['id'] for x in documents.select_passages([policy,actual],'수익성 변동 원인')],['actual'])
        self.assertEqual(documents.select_passages([policy],'수익성 변동 원인'),[])

    def test_instruction_stop_words_do_not_remove_specific_risk(self):
        section='II. 사업의 내용 > 5. 위험관리'
        def p(identifier,text):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        supply=p('supply','중국 공급망에서 발생할 수 있는 납품 차질 위험에 대비하여 공급처를 다변화하고 있습니다.')
        fx=p('fx','해외 매출의 외화 수입과 지출을 일치시키며 환율 변동 위험을 정기적으로 점검하고 있습니다.')
        result=documents.select_passages([fx,supply],'본문을 근거로 중국 공급망 위험을 설명하고 출처를 알려줘')
        self.assertEqual([x['id'] for x in result],['supply'])

    def test_price_modifier_does_not_replace_explicit_raw_material_risk(self):
        section='II. 사업의 내용 > 5. 위험관리'
        def p(identifier,text):
            return {'id':identifier,'text':text,'section':section,'title_path':section.split(' > '),'kind':'paragraph'}
        equity=p('equity','회사는 지분증권 가격 변동 위험에 노출되어 있으며 주식 가격 하락에 따른 손실 위험을 관리합니다.')
        material=p('material','원재료 가격 상승 위험과 원재료 조달 비용의 변동 위험에 대비하여 구매 계약을 다변화합니다.')
        supply=p('supply','공급사슬 중단으로 납품 차질과 조달 가격 상승 위험이 발생할 수 있어 공급처를 다변화합니다.')
        self.assertEqual([x['id'] for x in documents.select_passages([equity,material],'원재료 가격 위험을 알려줘')],['material'])
        self.assertEqual(documents.select_passages([equity],'원재료 가격 위험을 알려줘'),[])
        self.assertEqual([x['id'] for x in documents.select_passages([equity,supply],'공급망 가격 위험을 알려줘')],['supply'])

    def test_lookup_matches_company_period_and_latest_correction(self):
        rows = [filing('사업보고서 (2025.12)','20260310000001'),
                filing('[기재정정]사업보고서 (2025.12)','20261001000001','20261001'),
                filing('사업보고서 (2024.12)','20261002000001','20261002'),
                filing('사업보고서 (2025.12)','20261003000001','20261003',corp_code='99999999')]
        with patch.object(dart,'_company_profile',return_value={'fiscal_end_month':12,'message':None}), \
                patch.object(dart,'_api_json',return_value={'list':rows,'total_page':1}) as api:
            result = documents._lookup_filing(SYMBOL,COMPANY,2025,'11011',KEY,dart._generation)
        self.assertEqual(result['receipt_no'],'20261001000001')
        self.assertEqual(result['period_label'],'2025.12 보고서명 기준')
        params = api.call_args.args[1]
        self.assertEqual(params['pblntf_detail_ty'],'A001')
        self.assertEqual(params['last_reprt_at'],'Y')
        self.assertEqual(params['end_de'],'20261028')

    def test_quarter_lookup_requires_exact_month_and_paginates(self):
        with patch.object(dart,'_company_profile',return_value={'fiscal_end_month':12,'message':None}), \
                patch.object(dart,'_api_json',side_effect=[{'list':[filing('분기보고서 (2025.09)')],'total_page':2},
                    {'list':[filing('분기보고서 (2025.03)')],'total_page':2}]) as api:
            result = documents._lookup_filing(SYMBOL,COMPANY,2025,'11013',KEY,dart._generation)
        self.assertEqual(result['month'],3)
        self.assertEqual(api.call_count,2)
        self.assertEqual(api.call_args.args[1]['pblntf_detail_ty'],'A003')

    def test_withdrawn_latest_filing_is_not_replaced_by_older_original(self):
        rows = [filing(),filing('[기재정정]사업보고서 (2025.12)','20261001000001','20261001',rm='철')]
        with patch.object(dart,'_company_profile',return_value={'fiscal_end_month':12,'message':None}), \
                patch.object(dart,'_api_json',return_value={'list':rows,'total_page':1}):
            with self.assertRaises(dart.DartError) as error:
                documents._lookup_filing(SYMBOL,COMPANY,2025,'11011',KEY,dart._generation)
        self.assertEqual(error.exception.code,'superseded_filing')

    def test_unknown_or_nondecember_quarter_calendar_is_not_guessed(self):
        for month in (None,3):
            with self.subTest(month=month), \
                    patch.object(dart,'_company_profile',return_value={'fiscal_end_month':month,'message':None}), \
                    patch.object(dart,'_api_json') as api:
                with self.assertRaises(dart.DartError) as error:
                    documents._lookup_filing(SYMBOL,COMPANY,2025,'11012',KEY,dart._generation)
                self.assertEqual(error.exception.code,'ambiguous_period')
                api.assert_not_called()

    def test_unknown_annual_calendar_with_two_report_months_is_ambiguous(self):
        with patch.object(dart,'_company_profile',return_value={'fiscal_end_month':None,'message':'결산월 없음'}), \
                patch.object(dart,'_api_json',return_value={'list':[filing('사업보고서 (2025.03)'),filing('사업보고서 (2025.12)')],'total_page':1}):
            with self.assertRaises(dart.DartError) as error:
                documents._lookup_filing(SYMBOL,COMPANY,2025,'11011',KEY,dart._generation)
        self.assertEqual(error.exception.code,'ambiguous_period')

    def test_research_uses_default_completed_annual_and_caches_full_document(self):
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart,'_corporations',return_value={SYMBOL:COMPANY}), \
                patch.object(dart,'_company_profile',return_value={'fiscal_end_month':12,'message':None}), \
                patch.object(dart,'_api_json',return_value={'list':[filing()],'total_page':1}) as api, \
                patch.object(dart,'_request_bytes',return_value=archive()) as download:
            result = documents.research_document(SYMBOL,report_code=None,question='위험 요인')
            result['passages'][0]['text'] = 'tampered'
            other = documents.research_document(SYMBOL,question='주요 제품')
            unrelated = documents.research_document(SYMBOL,question='오늘날씨')
        self.assertEqual(result['year'],2025)
        self.assertEqual(result['report_code'],'11011')
        self.assertEqual(result['status'],'ok')
        self.assertEqual(other['status'],'ok')
        self.assertNotIn('tampered',json.dumps(other,ensure_ascii=False))
        self.assertEqual(unrelated['status'],'empty')
        self.assertEqual(unrelated['passages'],[])
        self.assertEqual(api.call_count,1)
        self.assertEqual(download.call_count,1)
        self.assertNotIn(KEY,json.dumps(other,ensure_ascii=False))
        self.assertTrue(dart._document_cache)
        self.assertTrue(dart._filing_cache)
        dart.clear_api_key()
        self.assertFalse(dart._document_cache)
        self.assertFalse(dart._filing_cache)

    def test_missing_key_no_data_and_invalid_input_are_distinct(self):
        with patch.object(dart,'_request_bytes') as network:
            result = documents.research_document(SYMBOL,question='위험')
            self.assertEqual(result['status'],'unavailable')
            self.assertEqual(result['error_code'],'not_configured')
            for kwargs in ({'symbol':'KOSPI'}, {'symbol':SYMBOL,'year':2027},
                           {'symbol':SYMBOL,'year':True}, {'symbol':SYMBOL,'report_code':'bogus'}):
                with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                    documents.research_document(**kwargs)
            network.assert_not_called()
        os.environ['DART_API_KEY'] = KEY
        with patch.object(dart,'_corporations',return_value={SYMBOL:COMPANY}), \
                patch.object(documents,'_lookup_filing',return_value=None):
            result = documents.research_document(SYMBOL,2024,question='위험')
        self.assertEqual(result['status'],'empty')
        self.assertEqual(result['year'],2024)
        self.assertIsNone(result['receipt_no'])

    def test_key_change_during_download_discards_old_generation_result(self):
        os.environ['DART_API_KEY'] = KEY
        selected = {'receipt_no':RECEIPT,'title':'사업보고서 (2025.12)','filing_date':'2026-03-10',
                    'source_url':dart._source_url(RECEIPT),'period_label':'2025.12 보고서명 기준','notes':[]}
        def download(*args):
            dart.clear_api_key()
            return archive()
        with patch.object(dart,'_corporations',return_value={SYMBOL:COMPANY}), \
                patch.object(documents,'_lookup_filing',return_value=selected), \
                patch.object(dart,'_request_bytes',side_effect=download):
            result = documents.research_document(SYMBOL,question='위험')
        self.assertEqual(result['status'],'unavailable')
        self.assertEqual(result['error_code'],'settings_changed')
        self.assertEqual(result['passages'],[])
        self.assertFalse(dart._document_cache)


if __name__ == '__main__':
    unittest.main()
