import copy
import json
from pathlib import Path
import tempfile
import unittest

from feedback import FeedbackStore
from market import resolve_symbols
from filing_analysis import (collect_evidence, document_parameters, make_payload,
                             render_document_answer, supported_claims, validate_claims,
                             verifier_payload, wants_document)


def document_fixture(symbol='005930', company='삼성전자'):
    receipt = '20260310002820'
    url = 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=' + receipt
    return {'status':'ok','symbol':symbol,'company_name':company,'year':2025,
            'report_code':'11011','report_label':'사업보고서','title':'사업보고서 (2025.12)',
            'receipt_no':receipt,'filing_date':'2026-03-10','source_url':url,
            'passages':[{'id':symbol+':'+receipt+':p1','section':'II. 사업의 내용 > 위험관리',
                         'text':'당사는 해외 매출의 비중이 높아 환율 변동에 따른 위험에 노출되어 있습니다. 매출액은 1,000억원입니다.',
                         'source_url':url,'kind':'paragraph'}]}


def claim_fixture(doc):
    return {'text':doc['company_name']+'는 해외 매출 비중이 높아 환율 변동 위험에 노출되어 있습니다.',
            'evidence_ids':[doc['passages'][0]['id']],
            'quotes':[{'evidence_id':doc['passages'][0]['id'],
                       'text':'당사는 해외 매출의 비중이 높아 환율 변동에 따른 위험에 노출되어 있습니다.'}]}


class FilingAnalysisTests(unittest.TestCase):
    def test_market_share_followup_keeps_company_context(self):
        self.assertEqual(resolve_symbols('이 회사의 시장 점유율은 어때?', ['005930']),['005930'])
        self.assertEqual(resolve_symbols('오늘 시장 상황은 어때?', ['005930']),['KOSPI','KOSDAQ'])

    def test_routes_body_questions_without_hijacking_numeric_finance(self):
        for question in ('삼성전자 사업보고서에서 주요 사업 설명해줘','삼성전자 매출 증가 이유가 뭐야?',
                         'SK하이닉스 위험요인 분석','현대차 공시 본문 요약해줘'):
            self.assertTrue(wants_document(question),question)
        for question in ('삼성전자 2025년 사업보고서 매출과 영업이익 근거 알려줘',
                         '삼성전자 최근 3년 매출 비교','왜 삼성전자 주가가 올랐어?', '최근 공시 보여줘'):
            self.assertFalse(wants_document(question),question)

    def test_document_periods_are_explicit_and_one_year_only(self):
        self.assertEqual(document_parameters('2025년 3분기 보고서 주요 사업'),{'year':2025,'report_code':'11014'})
        self.assertEqual(document_parameters('최근 사업보고서 본문'),{'year':None,'report_code':'11011'})
        for q in ('2023~2025년 보고서 본문','최근 3년 사업보고서 읽어줘',
                  '최근 10년 주요 사업 변화','작년과 올해 사업보고서 내용',
                  '2025년 1분기와 3분기 위험요인 비교'):
            with self.assertRaises(ValueError):
                document_parameters(q)

    def test_references_quotes_and_numbers_must_be_grounded(self):
        doc = document_fixture()
        passages,_ = collect_evidence([doc])
        claim = claim_fixture(doc)
        accepted,rejected = validate_claims({'claims':[claim]},passages)
        self.assertEqual(len(accepted),1)
        self.assertEqual(rejected,0)
        variants = []
        for change in ({'evidence_ids':['invented']}, {'text':'삼성전자의 매출액은9000억원입니다.'},
                       {'text':'삼성전자는 HBM 제품 매출 비중이 높아 환율 위험에 노출됩니다.'},
                       {'text':'삼성전자 목표주가는 1,000원입니다.'},
                       {'quotes':[{'evidence_id':claim['evidence_ids'][0],'text':'원문에는 없는 내용을 인용한 것으로 꾸며낸 문장입니다.'}]},
                       {'text':'현대차는 해외 매출 비중이 높아 환율 변동 위험에 노출되어 있습니다.'}):
            variant = copy.deepcopy(claim)
            variant.update(change)
            variants.append(variant)
        for variant in variants:
            accepted,rejected = validate_claims({'claims':[variant]},passages)
            self.assertEqual((accepted,rejected),([],1),variant)

    def test_claim_cannot_borrow_unquoted_number_or_unquoted_reference(self):
        doc = document_fixture()
        passages,_ = collect_evidence([doc])
        claim = claim_fixture(doc)
        claim['text'] = '삼성전자의 매출액은 1,000억원입니다.'
        # Number exists elsewhere in the passage but not the evidence quote.
        self.assertEqual(validate_claims({'claims':[claim]},passages),([],1))
        claim['quotes'][0]['text'] = doc['passages'][0]['text']
        self.assertEqual(len(validate_claims({'claims':[claim]},passages)[0]),1)
        claim['text'] = '삼성전자의 매출액은 1,000조원입니다.'
        self.assertEqual(validate_claims({'claims':[claim]},passages),([],1))
        claim['text'] = '삼성전자의 매출액은 −1,000억원입니다.'
        self.assertEqual(validate_claims({'claims':[claim]},passages),([],1))

    def test_normalized_match_keeps_original_quote_glyphs(self):
        doc = document_fixture()
        source = '당사는 반도체 제품을 생산ㆍ판매하며 해외 고객에 대한 영업을 수행하고 있습니다.'
        doc['passages'][0]['text'] = source
        claim = claim_fixture(doc)
        claim['text'] = '삼성전자는 반도체 제품을 생산하고 판매합니다.'
        claim['quotes'][0]['text'] = source
        passages,_ = collect_evidence([doc])
        claims,rejected = validate_claims({'claims':[claim]},passages)
        self.assertEqual(rejected,0)
        self.assertEqual(claims[0]['quotes'][0]['text'],source)

    def test_invalid_generation_falls_back_to_exact_source_and_partial_data_is_visible(self):
        doc = document_fixture()
        missing = {'status':'empty','symbol':'000660','company_name':'SK하이닉스','message':'해당 보고서가 없습니다.','passages':[]}
        answer,sources,meta = render_document_answer([doc,missing],{'claims':[{'text':'환각'}]})
        self.assertEqual(meta['status'],'extractive')
        self.assertIn(doc['passages'][0]['text'],answer)
        self.assertIn('해당 보고서가 없습니다.',answer)
        self.assertNotIn('환각',answer)
        self.assertEqual(sources[0]['evidence_id'],doc['passages'][0]['id'])

    def test_no_source_does_not_generate_an_analysis(self):
        answer,sources,meta = render_document_answer([{'status':'unavailable','symbol':'005930','message':'인증키를 연결해 주세요.'}])
        self.assertEqual(meta['status'],'insufficient')
        self.assertEqual(sources,[])
        self.assertIn('분석을 만들지 않았습니다',answer)

    def test_interpretation_always_exposes_real_quote_and_semantic_limit(self):
        doc = document_fixture()
        result = {'claims':[claim_fixture(doc)],'insufficient':False}
        answer,sources,meta = render_document_answer([doc],result)
        self.assertEqual(meta['status'],'ok')
        self.assertFalse(meta['semantic_verified'])
        self.assertIn('AI 해석',answer)
        self.assertIn('[1]',answer)
        self.assertIn(result['claims'][0]['quotes'][0]['text'],answer)

    def test_same_passage_keeps_distinct_quotes_for_each_claim(self):
        doc = document_fixture()
        first = claim_fixture(doc)
        second_text = '원재료 매입 가격의 변동 위험은 스왑계약으로 관리하고 있습니다.'
        doc['passages'][0]['text'] = first['quotes'][0]['text'] + ' ' + second_text
        second = {'text': second_text, 'evidence_ids': first['evidence_ids'],
                  'quotes': [{'evidence_id': first['evidence_ids'][0], 'text': second_text}]}
        answer,_,meta = render_document_answer([doc], {'claims':[first,second]})
        self.assertEqual(len(meta['claims']), 2)
        self.assertIn('“'+first['quotes'][0]['text']+'”', answer)
        self.assertIn('“'+second_text+'”', answer)

    def test_payload_bounds_sources_without_system_instructions_from_documents(self):
        docs = [document_fixture(),document_fixture('000660','SK하이닉스')]
        for doc in docs:
            p = doc['passages'][0]
            doc['passages'] = [dict(p,id=p['id']+str(i),text=p['text']*30) for i in range(8)]
        payload = make_payload('주요 사업',docs,'local',['thinking'])
        context = json.loads(payload['messages'][1]['content'])
        self.assertEqual(len(context['passages']),8)
        self.assertLessEqual(sum(len(p['text']) for p in context['passages']),8800)
        self.assertFalse(payload['think'])
        self.assertEqual(payload['messages'][0]['role'],'system')

    def test_separate_support_check_uses_only_cited_quotes_and_known_indices(self):
        doc = document_fixture()
        passages,_ = collect_evidence([doc])
        claims,_ = validate_claims({'claims':[claim_fixture(doc)]},passages)
        payload = verifier_payload(claims,'local')
        data = json.loads(payload['messages'][1]['content'])
        self.assertEqual(data[0]['quotes'][0]['company'],'삼성전자')
        self.assertNotIn('매출액은 1,000',data[0]['quotes'][0]['text'])
        self.assertEqual(supported_claims(claims,{'supported_indices':[]}),[])
        self.assertEqual(supported_claims(claims,{'supported_indices':[0]}),claims)
        for indices in ([1],[True],[0,0],['0']):
            with self.assertRaises(ValueError):
                supported_claims(claims,{'supported_indices':indices})

    def test_document_correction_is_saved_but_cannot_be_approved_for_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FeedbackStore(Path(directory)/'feedback.sqlite3')
            doc = document_fixture()
            fact_id = 'doc:'+doc['passages'][0]['id']
            answer_id = store.remember_answer({'question':'주요 사업','answer':'본문 설명',
                'symbols':['005930'],'document_analysis':{'status':'ok'},
                'selection':{'mode':'analysis','fact_ids':[fact_id]},'fact_catalog':{fact_id:'원문'}})
            record = store.save_feedback(answer_id,'원문을 다시 읽어야 합니다.')
            with self.assertRaisesRegex(ValueError,'자동 재사용'):
                store.review_feedback(record['id'],'approved',[fact_id],'analysis')
            self.assertEqual(store.list_feedback()['total'],1)


if __name__ == '__main__':
    unittest.main()
