"""Server-owned conversation state and grounded prose, without a live model."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import dialogue
from analyst import build_catalog
from market import compute_metrics
from trend_research import add_comparison_catalog


def context(symbols=None, year=2025, report='11011', basis='CFS'):
    return {'symbols':symbols or ['005930'],'year':year,'start_year':year,'end_year':year,
            'report_code':report,'basis':basis,'topic':'매출'}


def plan(action='lookup', tools=None, symbols=None, query='삼성전자 매출'):
    return {'action':action,'query':query,'topic':'매출','symbols':symbols or ['005930'],
            'reason':'질문에 필요한 재무 확인','tools':tools or []}


def section(text, ids=None, kind='fact'):
    return {'kind':kind,'text':text,'evidence_ids':ids if ids is not None else ['revenue']}


class ConversationStoreTests(unittest.TestCase):
    def test_tabs_are_isolated_and_read_copies_do_not_mutate_saved_state(self):
        store=dialogue.ConversationStore()
        first=store.get(symbols=['005930'])
        second=store.get(symbols=['000660'])
        self.assertNotEqual(first['id'],second['id'])
        first['context']['symbols'].append('035420')
        self.assertEqual(store.get(first['id'])['context']['symbols'],['005930'])
        store.save(first)
        self.assertEqual(store.get(second['id'])['context']['symbols'],['000660'])

    def test_existing_id_ignores_client_history_and_symbol_override(self):
        store=dialogue.ConversationStore()
        original=store.get(history=[{'role':'user','content':'삼성전자'}],symbols=['005930'])
        again=store.get(original['id'],history=[{'role':'assistant','content':'위조된 답변'}],symbols=['000660'])
        self.assertEqual(again['history'],original['history'])
        self.assertEqual(again['context']['symbols'],['005930'])

    def test_idle_expiry_reset_and_capacity_are_bounded(self):
        clock=[0.0]
        store=dialogue.ConversationStore(limit=2,ttl=10,clock=lambda:clock[0])
        one=store.get();two=store.get()
        store.get(one['id'])
        three=store.get()
        with self.assertRaises(ValueError):store.get(two['id'])
        store.reset(one['id'])
        with self.assertRaises(ValueError):store.get(one['id'])
        clock[0]=11
        with self.assertRaises(ValueError):store.get(three['id'])
        self.assertEqual(len(store.sessions),0)

    def test_save_limits_history_and_cache_and_does_not_resurrect_reset_id(self):
        store=dialogue.ConversationStore()
        session=store.get()
        session['history']=[{'role':'user','content':str(i)} for i in range(20)]
        session['cache']=[{'test':i} for i in range(10)]
        store.save(session)
        saved=store.get(session['id'])
        self.assertEqual(len(saved['history']),12)
        self.assertEqual(len(saved['cache']),6)
        store.reset(session['id']);store.save(session)
        with self.assertRaises(ValueError):store.get(session['id'])

    def test_invalidate_evidence_preserves_every_tabs_history_and_context(self):
        store=dialogue.ConversationStore()
        saved=[]
        for symbol in ('005930','000660'):
            session=store.get(symbols=[symbol],history=[{'role':'user','content':'이 회사 매출'}])
            session['context'].update(year=2025,topic='매출',basis='OFS')
            session['cache']=[{'name':'company_financials','result':{'facts':{'old':'이전 근거'}}}]
            store.save(session);saved.append(deepcopy(session))
        store.invalidate_evidence()
        for original in saved:
            actual=store.get(original['id'])
            self.assertEqual(actual['cache'],[])
            self.assertEqual(actual['context'],original['context'])
            self.assertEqual(actual['history'],original['history'])


class ContextAndPlanTests(unittest.TestCase):
    def test_company_switch_and_comparison_have_distinct_meanings(self):
        previous=context()
        switched,_=dialogue.explicit_context('하이닉스는 어때?',previous)
        compared,_=dialogue.explicit_context('하이닉스와 비교해줘',previous)
        self.assertEqual(switched['symbols'],['000660'])
        self.assertEqual(compared['symbols'],['005930','000660'])
        self.assertEqual(previous['symbols'],['005930'])

    def test_two_company_followup_restores_recent_companies_after_switch(self):
        first=context()
        switched,_=dialogue.explicit_context('하이닉스는 어때?',first)
        self.assertEqual(switched['symbols'],['000660'])
        restored,explicit=dialogue.explicit_context('그 두 회사를 비교해줘',switched)
        self.assertEqual(restored['symbols'],['005930','000660'])
        self.assertEqual(explicit,[])
        raw=plan(symbols=['005930','000660'],tools=[{'name':'compare_financials','arguments':{}}])
        normalized=dialogue.normalize_plan(raw,'그 두 회사를 비교해줘',restored,explicit)
        self.assertEqual(normalized['tools'][0]['arguments']['symbols'],['005930','000660'])
        self.assertEqual(normalized['action'],'lookup')

    def test_comparison_does_not_silently_drop_a_fourth_company(self):
        with self.assertRaises(ValueError):
            dialogue.explicit_context('현대차와 비교해줘',context(['005930','000660','035420']))

    def test_year_only_retains_quarter_and_explicit_basis_and_report_override(self):
        changed,_=dialogue.explicit_context('2024년은?',context(report='11012',basis='OFS'))
        self.assertEqual((changed['year'],changed['report_code'],changed['basis']),(2024,'11012','OFS'))
        changed,_=dialogue.explicit_context('2023년 연결 연간으로',changed)
        self.assertEqual((changed['year'],changed['report_code'],changed['basis']),(2023,'11011','CFS'))

    def test_explicit_range_and_ui_constraints_are_validated(self):
        changed,_=dialogue.explicit_context('삼성전자 2023~2025년 매출',context())
        self.assertEqual((changed['start_year'],changed['end_year']),(2023,2025))
        changed,_=dialogue.explicit_context('이전과 비교',context(),{'report_year':2024,'report_code':'11014','basis':'OFS'})
        self.assertEqual((changed['year'],changed['report_code'],changed['basis']),(2024,'11014','OFS'))
        with self.assertRaises(ValueError):dialogue.explicit_context('매출 추이',context(),{'end_year':2024})

    def test_plan_cannot_replace_explicit_company_year_report_or_basis(self):
        current=context(year=2024,report='11012',basis='OFS')
        raw=plan(tools=[{'name':'company_financials','arguments':{'symbols':['000660'],'year':2025,'report_code':'11011','basis':'CFS'}}])
        result=dialogue.normalize_plan(raw,'삼성전자 2024년 별도 반기 매출',current,['005930'])
        args=result['tools'][0]['arguments']
        self.assertEqual(args,{'symbols':['005930'],'year':2024,'report_code':'11012','basis':'OFS'})

    def test_plan_allowlist_budget_unknown_company_and_duplicate_calls(self):
        for tools in ([{'name':'execute_sql','arguments':{}}],
                      [{'name':'market_prices','arguments':{}}]*4):
            with self.subTest(tools=tools),self.assertRaises(ValueError):
                dialogue.normalize_plan(plan(tools=tools),'질문',context(),['005930'])
        result=dialogue.normalize_plan(plan(symbols=['035420']),'질문',context(),[])
        self.assertEqual(result['action'],'clarify')
        self.assertEqual(result['tools'],[])
        raw=plan(tools=[{'name':'market_prices','arguments':{}}]*2)
        self.assertEqual(len(dialogue.normalize_plan(raw,'주가',context(),[])['tools']),1)

    def test_plan_rejects_invalid_year_range_and_document_company_count(self):
        with self.assertRaises(ValueError):
            dialogue.normalize_plan(plan(tools=[{'name':'company_financials','arguments':{'year':True}}]),
                                    '매출',context(year=None),[])
        with self.assertRaises(ValueError):
            dialogue.normalize_plan(plan(symbols=['005930','000660','035420'],tools=[{'name':'filing_search','arguments':{}}]),
                                    '공시',context(['005930','000660','035420']),['005930','000660','035420'])

    def test_cached_evidence_must_match_company_period_basis_and_expiry(self):
        entry={'name':'company_financials','time':100,'arguments':{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'}}
        with patch.object(dialogue.time,'monotonic',return_value=101):
            self.assertTrue(dialogue._matches(entry,context()))
            self.assertFalse(dialogue._matches(entry,context(['000660'])))
            self.assertFalse(dialogue._matches(entry,context(year=2024)))
            self.assertFalse(dialogue._matches(entry,context(basis='OFS')))
        with patch.object(dialogue.time,'monotonic',return_value=3701):
            self.assertFalse(dialogue._matches(entry,context()))

    def test_failed_or_partial_results_are_never_reused_from_cache(self):
        entry={'name':'company_financials','time':100,
               'arguments':{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'},
               'result':{'facts':{'005930:financial_revenue':'이전 일부 자료'},
                         'errors':[{'code':'not_configured','message':'연결 미설정'}]}}
        with patch.object(dialogue.time,'monotonic',return_value=101):
            self.assertFalse(dialogue._matches(entry,context()))
            entry['name']='market_prices'
            self.assertFalse(dialogue._matches(entry,context()))
            entry['result']['errors']=[]
            self.assertTrue(dialogue._matches(entry,context()))


class EvidenceAndWritingTests(unittest.TestCase):
    def test_merge_renumbers_local_sources_and_preserves_each_fact_link(self):
        price={'sources':[{'number':1,'url':'https://a.test/price','title':'가격'}],
               'facts':{'price':'삼성전자 종가 100원입니다. [1]'},'items':[{'symbol':'005930'}]}
        filing={'sources':[{'number':1,'url':'https://a.test/filing','title':'공시','evidence_id':'p1'}],
                'facts':{'doc:p1':'삼성전자 사업 원문입니다. [1]'},'documents':[{'symbol':'005930'}]}
        result=dialogue.merge_evidence([{'result':price},{'result':filing},{'result':filing}])
        self.assertEqual([s['number'] for s in result['sources']],[1,2])
        self.assertTrue(result['facts']['price'].endswith('[1]'))
        self.assertTrue(result['facts']['doc:p1'].endswith('[2]'))
        self.assertEqual(len(result['document_items']),1)
        self.assertEqual(filing['sources'][0]['number'],1)

    def test_natural_paraphrases_are_accepted_without_copying_catalog_sentences(self):
        facts={'revenue':'삼성전자의 매출액은 100원이며 전년 대비 5% 증가했습니다. [1]'}
        candidate=section('삼성전자는 매출 100원을 기록했고, 지난해보다 5% 늘었습니다.')
        accepted,issues=dialogue.validate_sections({'sections':[candidate]},facts)
        self.assertEqual(accepted,[candidate])
        self.assertEqual(issues,[])

    def test_document_body_footnotes_are_not_rewritten_as_app_citations(self):
        first={'sources':[{'number':1,'url':'https://a.test/price','title':'가격'}],'facts':{}}
        document={'sources':[{'number':1,'url':'https://a.test/report','title':'본문','evidence_id':'p'}],
                  'facts':{'doc:p':'원문: 위험 분류 [1]의 상세 사항을 확인합니다. [1]'}}
        result=dialogue.merge_evidence([{'result':first},{'result':document}])
        self.assertEqual(result['facts']['doc:p'],'원문: 위험 분류 [1]의 상세 사항을 확인합니다. [2]')

    def test_document_body_brackets_do_not_create_nonexistent_source_numbers(self):
        rendered=dialogue.render_sections([section('분류 상세 사항을 확인합니다.',['doc:p'])],
                                         {'doc:p':'원문: 위험 분류 [99]를 확인합니다. [2]'})
        self.assertTrue(rendered.endswith('[2]'))
        self.assertNotIn('[99]',rendered)

    def test_fabricated_numbers_sign_units_and_unknown_citations_are_rejected(self):
        facts={'revenue':'삼성전자 매출 100원, 증감률 -5%입니다. [1]'}
        invalid=[section('삼성전자 매출은 999원입니다.'),section('삼성전자 증감률은 5%입니다.'),
                 section('삼성전자 매출은 100억원입니다.'),section('삼성전자 매출은 100원입니다.',ids=['missing']),
                 section('확인 주소 https://invalid.test'),
                 section('삼성전자 매출은 100원입니다.',ids=[])]
        for candidate in invalid:
            with self.subTest(candidate=candidate):
                accepted,issues=dialogue.validate_sections({'sections':[candidate]},facts)
                self.assertEqual(accepted,[])
                self.assertTrue(issues)

    def test_model_written_citation_cannot_override_server_evidence_ids(self):
        facts={'revenue':'삼성전자 매출은 100원입니다. [1]'}
        accepted,_=dialogue.validate_sections({'sections':[section('삼성전자 매출은 100원입니다. [99]')]},facts)
        if accepted:
            rendered=dialogue.render_sections(accepted,facts)
            self.assertNotIn('[99]',rendered)
            self.assertTrue(rendered.endswith('[1]'))

    def test_numbers_attached_to_korean_words_cannot_bypass_grounding(self):
        accepted,issues=dialogue.validate_sections({'sections':[section('삼성전자 매출은999원입니다.')]},
                                                  {'revenue':'삼성전자 매출은 100원입니다. [1]'})
        self.assertEqual(accepted,[])
        self.assertTrue(issues)

    def test_company_alias_cannot_borrow_another_company_evidence(self):
        facts={'revenue':'삼성전자 매출은 100원입니다. [1]'}
        for name in ('SK하이닉스','하이닉스','네이버','현대자동차'):
            with self.subTest(name=name):
                accepted,issues=dialogue.validate_sections({'sections':[section(f'{name}의 매출은 100원입니다.')]},facts)
                self.assertEqual(accepted,[])
                self.assertTrue(issues)

    def test_general_explanation_and_interpretation_are_distinguished_in_render(self):
        facts={'revenue':'삼성전자 매출은 100원입니다. [2]'}
        general=section('투자 기간과 손실 감내 범위를 먼저 정하는 것이 좋습니다.',ids=[],kind='general')
        interpretation=section('매출 규모와 수익성의 관계를 함께 확인할 필요가 있습니다.',kind='interpretation')
        accepted,issues=dialogue.validate_sections({'sections':[general,interpretation]},facts)
        self.assertFalse(issues)
        rendered=dialogue.render_sections(accepted,facts)
        self.assertIn('해석: 매출 규모',rendered)
        self.assertTrue(rendered.endswith('[2]'))

    def test_numeric_evidence_cannot_support_company_causal_claims(self):
        facts={'005930:financial_revenue':'삼성전자의 매출은 100원이며 증가율은 +37.25%입니다. [1]'}
        for text in ('삼성전자 매출 증가는 반도체 경기 회복 때문입니다.',
                     '삼성전자의 비용 효율 개선이 실적 증가 원인입니다.',
                     '삼성전자의 효율적 운영이 성장의 원인입니다.'):
            with self.subTest(text=text):
                accepted,issues=dialogue.validate_sections({'sections':[section(text,['005930:financial_revenue'])]},facts)
                self.assertEqual(accepted,[])
                self.assertTrue(issues)

    def test_invalid_causal_aside_does_not_discard_supported_observation(self):
        facts={'005930:financial_revenue':'삼성전자의 매출은 100원입니다. [1]'}
        raw={'sections':[section('삼성전자 매출은 100원입니다. 반도체 경기 회복 때문에 실적이 늘었습니다.',
                                 ['005930:financial_revenue'])]}
        accepted,issues=dialogue.validate_sections(raw,facts)
        self.assertEqual([s['text'] for s in accepted],['삼성전자 매출은 100원입니다.'])
        self.assertTrue(issues)

    def test_document_causal_evidence_is_forwarded_for_semantic_review(self):
        facts={'doc:p':'삼성전자 원문: 반도체 시황 회복에 따른 제품 판가 상승이 매출 증가의 원인입니다. [1]'}
        raw={'sections':[section('삼성전자는 반도체 시황 회복으로 매출이 증가했다고 설명했습니다.',['doc:p'])]}
        accepted,issues=dialogue.validate_sections(raw,facts)
        self.assertEqual(len(accepted),1)
        self.assertEqual(accepted[0]['evidence_ids'],['doc:p'])
        self.assertEqual(issues,[])
        # This is the deterministic gate only; a returned candidate still needs
        # the separate reviewer to assess the complete causal interpretation.

    def test_numeric_evidence_allows_explicit_uncertainty_about_cause(self):
        facts={'005930:financial_revenue':'삼성전자의 매출은 100원입니다. [1]'}
        candidate=section('이 수치만으로 삼성전자 실적 증가의 원인을 단정하기 어렵습니다.',
                          ['005930:financial_revenue'],'interpretation')
        accepted,issues=dialogue.validate_sections({'sections':[candidate]},facts)
        self.assertEqual(accepted,[candidate])
        self.assertEqual(issues,[])

    def test_iso_and_korean_dates_are_equivalent_without_allowing_other_dates(self):
        for source_date,answer_date in [('2026-10-27','2026년 10월 27일'),('2026년 10월 27일','2026-10-27')]:
            with self.subTest(source_date=source_date):
                facts={'price':f'삼성전자의 {source_date} 확정 일봉 종가는 100원입니다. [1]'}
                accepted,issues=dialogue.validate_sections({'sections':[section(f'삼성전자 종가는 {answer_date} 기준 100원입니다.',['price'])]},facts)
                self.assertEqual(len(accepted),1)
                self.assertFalse(issues)
                rejected,_=dialogue.validate_sections({'sections':[section('삼성전자 종가는 2026년 10월 28일 기준 100원입니다.',['price'])]},facts)
                self.assertEqual(rejected,[])

    def test_verified_percentage_allows_only_correct_decimal_rounding(self):
        facts={'growth':'삼성전자 매출 증가율은 +37.25%입니다. [1]'}
        accepted,issues=dialogue.validate_sections({'sections':[section('삼성전자 매출 증가율은 37.3%입니다.',['growth'])]},facts)
        self.assertEqual(len(accepted),1)
        self.assertFalse(issues)
        for percentage in ('37.2%','-37.3%','38.0%'):
            with self.subTest(percentage=percentage):
                rejected,issues=dialogue.validate_sections({'sections':[section(f'삼성전자 매출 증가율은 {percentage}입니다.',['growth'])]},facts)
                self.assertEqual(rejected,[])
                self.assertTrue(issues)

    def test_money_unit_conversion_is_not_allowed_by_percentage_rounding(self):
        facts={'revenue':'삼성전자 매출은 100000000원입니다. [1]'}
        rejected,issues=dialogue.validate_sections({'sections':[section('삼성전자 매출은 1억원입니다.')]},facts)
        self.assertEqual(rejected,[])
        self.assertTrue(issues)

    def test_incomplete_english_tail_is_removed_without_losing_complete_korean_fact(self):
        facts={'revenue':'삼성전자 매출은 100원입니다. [1]'}
        accepted,issues=dialogue.validate_sections(
            {'sections':[section('삼성전자 매출은 100원입니다. OpenDART.')]},facts)
        self.assertEqual([s['text'] for s in accepted],['삼성전자 매출은 100원입니다.'])
        self.assertTrue(any('완결되지 않은' in issue for issue in issues))
        rejected,issues=dialogue.validate_sections({'sections':[section('OpenDART.')]},facts)
        self.assertEqual(rejected,[])
        self.assertTrue(issues)

    def test_renderer_joins_adjacent_same_kind_and_source_without_duplicate_text(self):
        facts={'revenue':'삼성전자 매출은 100원입니다. [1]',
               'profit':'삼성전자 영업이익은 20원입니다. [1]'}
        first=section('삼성전자 매출은 100원입니다.')
        second=section('삼성전자 영업이익은 20원입니다.',['profit'])
        rendered=dialogue.render_sections([first,second,deepcopy(first)],facts)
        self.assertEqual(rendered,'삼성전자 매출은 100원입니다. 삼성전자 영업이익은 20원입니다. [1]')

    def test_renderer_keeps_kind_and_source_boundaries_and_long_paragraphs(self):
        facts={'revenue':'삼성전자 매출은 100원입니다. [1]',
               'other':'SK하이닉스 매출은 200원입니다. [2]'}
        sections=[section('삼성전자 매출은 100원입니다.'),
                  section('매출 외에 수익성을 함께 확인할 필요가 있습니다.',kind='interpretation'),
                  section('SK하이닉스 매출은 200원입니다.',['other'])]
        rendered=dialogue.render_sections(sections,facts)
        self.assertEqual(len(rendered.split('\n\n')),3)
        self.assertIn('\n\n해석: ',rendered)
        self.assertTrue(rendered.endswith('[2]'))
        long=section('확인한 자료의 범위를 설명합니다. '*20)
        self.assertEqual(len(dialogue.render_sections([long,deepcopy(long)],facts).split('\n\n')),2)


class ObservationCompletionTests(unittest.TestCase):
    def setUp(self):
        # Same deterministic price fixture as test_analyst: one fall after a
        # flat period, with 79% of the preceding 20-day average volume.
        rows=[{'close':120,'volume':100} for _ in range(69)]+[{'close':100,'volume':79}]
        self.price={'symbol':'005930','name':'삼성전자','as_of':'2026-10-27',
                    'stale_days':1,'unit':'원','metrics':compute_metrics(rows)}
        self.facts=build_catalog([self.price])
        self.bundle={'items':[self.price],'company_items':[],'comparison_data':None}
        self.lookup={'use_evidence':True,'tools':[{'name':'market_prices'}]}

    def test_price_questions_add_only_requested_stages_of_observations(self):
        cases=[('삼성전자 주가를 알려줘',{'overview'}),
               ('삼성전자 주가 추세를 알려줘',{'trend_summary','trend_context','volume_context'}),
               ('삼성전자 주가의 위험을 알려줘',{'risk_summary'}),
               ('삼성전자 주가 추세와 위험을 알려줘',{'trend_summary','trend_context','volume_context','risk_summary'})]
        for question,expected in cases:
            with self.subTest(question=question):
                completed,ids=dialogue.complete_observations([],self.facts,self.bundle,question,self.lookup)
                self.assertEqual({key.split(':')[1] for key in ids if key.startswith('005930:')},expected)
                answer=dialogue.render_sections(completed,self.facts)
                if 'overview' in expected:
                    self.assertIn('2026-10-27',answer)
                    self.assertIn('100.00원',answer)
                if 'trend_summary' in expected:
                    self.assertIn('2026-10-27',answer.split('\n\n')[0])
                    self.assertIn('모두 내린 모습',answer.split('\n\n')[0])
                    self.assertNotIn('%',answer.split('\n\n')[0])
                    for period in ('5거래일 -16.67%','20거래일 -16.67%','60거래일 -16.67%'):
                        self.assertIn(period,answer)
                    self.assertIn('20일 이동평균 아래',answer)
                    self.assertIn('60일 이동평균 아래',answer)
                    self.assertIn('평균의 79.00%',answer)
                if 'risk_summary' in expected:
                    self.assertIn('연환산 변동성',answer)
                    self.assertIn('최근 70개 일봉의 최대 낙폭 -16.67%',answer)
                    self.assertIn('미래 손실의 상한은 아닙니다',answer)

    def test_completion_replaces_overlapping_generated_facts_but_keeps_explanations(self):
        keys=('overview','returns','trend_summary','trend','volume','volatility','drawdown')
        generated=[section('생성된 중복 관측 '+key+'입니다.',['005930:'+key]) for key in keys]
        explanation=section('기간별 움직임을 구분해서 읽을 필요가 있습니다.',
                            ['005930:returns'],'interpretation')
        general=section('투자 기간을 먼저 정하는 것이 좋습니다.',[],'general')
        rsi=section('별도 RSI 관측입니다.',['005930:rsi'])
        original=deepcopy(generated+[explanation,general,rsi])
        completed,ids=dialogue.complete_observations(generated+[explanation,general,rsi],
            self.facts,self.bundle,'삼성전자 주가 추세와 위험을 알려줘',self.lookup)
        self.assertEqual(completed[-2:],[explanation,general])
        self.assertNotIn(rsi,completed)  # unrequested detail remains in the data panel
        self.assertEqual(generated+[explanation,general,rsi],original)
        self.assertEqual(len(ids),len(set(ids)))
        self.assertFalse(any('생성된 중복 관측' in s['text'] for s in completed))
        self.assertEqual(sum(s['evidence_ids']==['005930:trend_context'] and s['kind']=='fact'
                             for s in completed),1)

    def test_general_answer_does_not_repeat_cached_price_observations(self):
        explanation=section('투자 기간과 필요한 자료를 먼저 정하는 것이 좋습니다.',[],'general')
        completed,ids=dialogue.complete_observations([explanation],self.facts,self.bundle,
            '주가 추세를 본 다음 투자 판단에 필요한 자료는?',{'use_evidence':False,'tools':[]})
        self.assertEqual(completed,[explanation])
        self.assertEqual(ids,[])
        answer=dialogue.render_sections(completed,self.facts)
        self.assertNotIn('100.00원',answer)
        self.assertNotIn('[1]',answer)

    def test_missing_observations_do_not_create_values_or_drop_existing_limitations(self):
        unavailable=section('조회 자료가 없어 확인하지 못했습니다.',[],'limitation')
        completed,ids=dialogue.complete_observations([unavailable],{},self.bundle,
            '삼성전자 주가 추세와 위험을 알려줘',self.lookup)
        self.assertEqual(completed,[unavailable])
        self.assertEqual(ids,[])

    def test_two_company_comparison_contains_actual_revenue_and_profit_for_each_year(self):
        question='삼성전자와 SK하이닉스의 2024~2025년 매출과 영업이익을 비교해줘'
        companies=[]
        for symbol,name,amounts in [('005930','삼성전자',[(1000,100),(1100,150)]),
                                    ('000660','SK하이닉스',[(2000,300),(1900,250)])]:
            companies.append({'symbol':symbol,'company_name':name,'fiscal_end_month':12,
                'periods':[{'year':year,'status':'ok','basis':'CFS','report_code':'11011','currency':'KRW',
                    'source_url':f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={year}{symbol}',
                    'metrics':{'revenue':{'current':revenue,'currency':'KRW'},
                               'operating_profit':{'current':profit,'currency':'KRW'}},
                    'ratios':{},'growth':{}}
                    for year,(revenue,profit) in zip((2024,2025),amounts)]})
        comparison={'years':[2024,2025],'report_code':'11011','report_label':'사업보고서',
                    'basis':'CFS','basis_label':'연결재무제표','companies':companies,'notes':[]}
        facts,sources={},[]
        add_comparison_catalog(facts,sources,comparison,question)
        bundle={'items':[],'company_items':[],'comparison_data':comparison}
        only_ranking=[section('SK하이닉스의 매출 규모가 더 큽니다.',['comparison:revenue'])]
        completed,ids=dialogue.complete_observations(only_ranking,facts,bundle,question,
            {'use_evidence':True,'tools':[{'name':'compare_financials'}]})
        self.assertEqual(set(ids),{symbol+':history_'+field for symbol in ('005930','000660')
                                  for field in ('revenue','operating_profit')})
        observations={s['evidence_ids'][0]:s['text'] for s in completed}
        for key,fragments in {
            '005930:history_revenue':('삼성전자','2024년 1,000원','2025년 1,100원'),
            '005930:history_operating_profit':('삼성전자','2024년 100원','2025년 150원'),
            '000660:history_revenue':('SK하이닉스','2024년 2,000원','2025년 1,900원'),
            '000660:history_operating_profit':('SK하이닉스','2024년 300원','2025년 250원'),
        }.items():
            for fragment in fragments:
                self.assertIn(fragment,observations[key])
        self.assertEqual(completed[-1],only_ranking[0])
        self.assertIn('[3] [4]',dialogue.render_sections(completed,facts))


class FakeTools:
    def __init__(self):self.calls=[]

    def run(self,name,args):
        self.calls.append((name,deepcopy(args)))
        symbol=args['symbols'][0]
        company={'005930':'삼성전자','000660':'SK하이닉스'}[symbol]
        return {'name':name,'parameters':deepcopy(args),'items':[],
                'company_items':[{'symbol':symbol,'company_name':company}],'comparison':None,'documents':[],
                'facts':{symbol+':financial_revenue':f'{company}의 매출은 100원입니다. [1]'},
                'sources':[{'number':1,'title':company+' 재무','url':'https://a.test/'+symbol,'kind':'financial'}],
                'errors':[]}


class FakeFeedback:
    """Only the approved lookup/snapshot interface; no migration or approval API."""
    def __init__(self,responses):
        self.responses=deepcopy(responses)
        self.lookups=[]
        self.snapshots=[]

    def find_approved(self,question,symbols,facts,limit,request_context):
        self.lookups.append({'question':question,'symbols':list(symbols),'facts':deepcopy(facts),
                             'limit':limit,'request_context':deepcopy(request_context)})
        return self.responses.pop(0)

    def remember_answer(self,snapshot):
        self.snapshots.append(deepcopy(snapshot))
        return 'saved-feedback-answer-'+str(len(self.snapshots))


class ApprovedFeedbackAgentTests(unittest.TestCase):
    @staticmethod
    def approved_record():
        return {'id':42,'question':'삼성전자 매출 수치를 설명해줘',
                'reviewed_at':'2026-10-28T12:00:00+09:00',
                'fact_ids':['005930:financial_revenue','005930:old_missing'],
                'corrected_answer':'오래된 수정 문장: 매출 987654321원',
                'original_answer':'이전 오답: 매출 123456789원',
                'fact_catalog':{'005930:financial_revenue':'과거 매출은 999999999원입니다.'}}

    def exercise(self,feedback,questions):
        store=dialogue.ConversationStore();tools=FakeTools();session=store.get()
        prompts=[];events_by_turn=[]
        def fake_json(model_call,model,system,data,schema,limit):
            prompts.append({'system':system,'data':deepcopy(data),'model':model})
            if system==dialogue.PLANNER:
                return plan(symbols=data['context']['symbols'],query=data['question'],
                            tools=[{'name':'company_financials','arguments':{}}])
            if system==dialogue.WRITER:
                symbol=data['context']['symbols'][0]
                name={'005930':'삼성전자','000660':'SK하이닉스'}[symbol]
                return {'sections':[section(name+'의 매출은 100원입니다.',[symbol+':financial_revenue'])]}
            if system==dialogue.REVIEWER:
                return {'accepted':[0]}
            self.fail('Unexpected model stage')
        def no_live_model(*args,**kwargs):
            self.fail('The test must not call a model endpoint')
        agent=dialogue.ResearchAgent(no_live_model,store,feedback,tools)
        with patch.object(dialogue,'_call_json',side_effect=fake_json):
            for question in questions:
                events=[]
                agent.run(question,'mock-local',store.get(session['id']),
                          lambda kind,**data:events.append({'type':kind,**data}))
                events_by_turn.append(events)
        return prompts,events_by_turn,tools

    def test_approved_feedback_prefers_current_facts_without_passing_old_answers(self):
        record=self.approved_record();original=deepcopy(record)
        feedback=FakeFeedback([[record]])
        question='삼성전자 2024년 별도 반기 매출을 알려줘'
        prompts,turns,tools=self.exercise(feedback,[question])
        writer=next(p['data'] for p in prompts if p['system']==dialogue.WRITER)
        self.assertEqual(writer['preferred_evidence'],['005930:financial_revenue'])
        self.assertEqual(writer['evidence']['005930:financial_revenue'],'삼성전자의 매출은 100원입니다.')
        encoded=json.dumps(prompts,ensure_ascii=False)
        for old in ('오래된 수정 문장','이전 오답','987654321','123456789','999999999'):
            self.assertNotIn(old,encoded)
        lookup=feedback.lookups[0]
        self.assertEqual(lookup['question'],question)
        self.assertEqual(lookup['symbols'],['005930'])
        self.assertEqual(lookup['limit'],1)
        expected_context={'report_year':'2024','start_year':'2024','end_year':'2024',
                          'report_code':'11012','basis':'OFS'}
        self.assertEqual(lookup['request_context'],expected_context)
        self.assertEqual(lookup['facts']['005930:financial_revenue'],writer['evidence']['005930:financial_revenue']+' [1]')
        done=next(e for e in turns[0] if e['type']=='done')
        metadata={key:record[key] for key in ('id','question','reviewed_at')}
        self.assertEqual(done['applied_corrections'],[metadata])
        self.assertEqual(done['correction_mode'],'reviewed_evidence')
        self.assertEqual(done['answer_id'],'saved-feedback-answer-1')
        snapshot=feedback.snapshots[0]
        self.assertEqual(snapshot['applied_corrections'],[metadata])
        self.assertEqual(snapshot['request_context'],expected_context)
        self.assertEqual(snapshot['fact_catalog']['005930:financial_revenue'],writer['evidence']['005930:financial_revenue']+' [1]')
        self.assertEqual(snapshot['selection']['fact_ids'],['005930:financial_revenue'])
        self.assertNotIn('987654321',json.dumps(snapshot))
        self.assertEqual(record,original)
        self.assertEqual(len(tools.calls),1)

    def test_no_approval_keeps_metadata_empty_but_still_saves_answer(self):
        feedback=FakeFeedback([[]])
        prompts,turns,_=self.exercise(feedback,['삼성전자 2025년 매출'])
        writer=next(p['data'] for p in prompts if p['system']==dialogue.WRITER)
        self.assertEqual(writer['preferred_evidence'],[])
        done=next(e for e in turns[0] if e['type']=='done')
        self.assertEqual(done['applied_corrections'],[])
        self.assertIsNone(done['correction_mode'])
        self.assertEqual(done['answer_id'],'saved-feedback-answer-1')
        self.assertEqual(feedback.snapshots[0]['applied_corrections'],[])
        self.assertIn('100원',feedback.snapshots[0]['answer'])

    def test_old_scope_approval_is_not_carried_into_changed_company_period_or_basis(self):
        # The approval store returns no match for the new scope. The agent must
        # honor that outcome, not migrate or reuse the previous turn's record.
        feedback=FakeFeedback([[self.approved_record()],[]])
        prompts,turns,tools=self.exercise(feedback,[
            '삼성전자 2025년 연결 연간 매출', '하이닉스 2024년 별도 반기 매출'])
        self.assertEqual(feedback.lookups[0]['symbols'],['005930'])
        second=feedback.lookups[1]
        self.assertEqual(second['symbols'],['000660'])
        self.assertEqual(second['request_context'],{'report_year':'2024','start_year':'2024','end_year':'2024',
                                                    'report_code':'11012','basis':'OFS'})
        self.assertNotIn('005930:financial_revenue',second['facts'])
        writers=[p['data'] for p in prompts if p['system']==dialogue.WRITER]
        self.assertEqual(writers[0]['preferred_evidence'],['005930:financial_revenue'])
        self.assertEqual(writers[1]['preferred_evidence'],[])
        second_done=next(e for e in turns[1] if e['type']=='done')
        self.assertEqual(second_done['applied_corrections'],[])
        self.assertIsNone(second_done['correction_mode'])
        self.assertEqual(second_done['answer_id'],'saved-feedback-answer-2')
        self.assertEqual(feedback.snapshots[1]['applied_corrections'],[])
        self.assertEqual([args['symbols'] for _,args in tools.calls],[['005930'],['000660']])


class ResearchAgentTests(unittest.TestCase):
    def test_three_turns_keep_context_reuse_evidence_switch_company_and_current_model(self):
        store=dialogue.ConversationStore();tools=FakeTools();payloads=[]
        def model_call(path,payload,timeout):
            payloads.append(deepcopy(payload))
            self.assertEqual(path,'/api/chat')
            data=json.loads(payload['messages'][1]['content'])
            stage=payload['messages'][0]['content']
            if stage==dialogue.PLANNER:
                symbol=data['context']['symbols'][0]
                reuse='해석' in data['question']
                value=plan(action='answer' if reuse else 'lookup',symbols=[symbol],query=data['question'],
                           tools=[] if reuse else [{'name':'company_financials','arguments':{}}])
            elif stage==dialogue.WRITER:
                symbol=data['context']['symbols'][0]
                if '해석' in data['question']:
                    text='매출 규모는 수익성과 사업 변화를 함께 확인해야 의미를 판단할 수 있습니다.'
                    value={'sections':[section(text,[symbol+':financial_revenue'],'interpretation')]}
                else:
                    company={'005930':'삼성전자','000660':'SK하이닉스'}[symbol]
                    value={'sections':[section(company+'의 매출은 100원입니다.',[symbol+':financial_revenue'])]}
            elif stage==dialogue.REVIEWER:value={'accepted':[0]}
            else:self.fail('Unexpected model stage')
            return {'done':True,'done_reason':'stop','message':{'content':json.dumps(value,ensure_ascii=False)}}
        agent=dialogue.ResearchAgent(model_call,store,tool_service=tools)
        session=store.get();all_events=[]
        questions=['삼성전자 2025년 매출을 알려줘','이 자료를 해석해줘','하이닉스는 어때?']
        for index,question in enumerate(questions):
            events=[]
            agent.run(question,'local-model-'+str(index),store.get(session['id']),
                      lambda kind,**data:events.append({'type':kind,**data}))
            all_events.append(events)
        self.assertEqual(len(tools.calls),2)
        self.assertEqual([c[1]['symbols'] for c in tools.calls],[['005930'],['000660']])
        dones=[next(e for e in events if e['type']=='done') for events in all_events]
        self.assertFalse(dones[0]['evidence_reused'])
        self.assertTrue(dones[1]['evidence_reused'])
        self.assertEqual(dones[1]['tools_used'],[])
        self.assertFalse(dones[2]['evidence_reused'])
        self.assertEqual(dones[2]['context']['symbols'],['000660'])
        self.assertEqual({d['conversation_id'] for d in dones},{session['id']})
        self.assertEqual([p['model'] for p in payloads],['local-model-0']*3+['local-model-1']*3+['local-model-2']*3)
        self.assertEqual(len(store.get(session['id'])['history']),6)
        last_planner=json.loads(payloads[6]['messages'][1]['content'])
        self.assertEqual(len(last_planner['history']),4)
        self.assertEqual(dones[0]['validation']['semantic_review'],'same_model_checked')
        self.assertFalse(dones[0]['validation']['independent_verification'])

    def test_incomplete_model_result_is_rejected_before_tools(self):
        tools=FakeTools();store=dialogue.ConversationStore()
        agent=dialogue.ResearchAgent(lambda *a,**k:{'done':False,'message':{'content':'{}'}},store,tool_service=tools)
        with self.assertRaises(ValueError):agent.run('삼성전자 매출','local',store.get(),lambda *a,**k:None)
        self.assertEqual(tools.calls,[])

    def test_failed_cached_lookup_is_fetched_again_after_connection_recovers(self):
        store=dialogue.ConversationStore();session=store.get(symbols=['005930'])
        session['context']=context()
        session['cache']=[{'name':'company_financials','time':100,
                           'arguments':{'symbols':['005930'],'year':2025,'report_code':'11011','basis':'CFS'},
                           'result':{'facts':{},'errors':[{'code':'not_configured'}]}}]
        store.save(session);tools=FakeTools();events=[]
        responses=[plan(tools=[{'name':'company_financials','arguments':{}}]),
                   {'sections':[section('삼성전자의 매출은 100원입니다.',['005930:financial_revenue'])]},
                   {'accepted':[0]}]
        with patch.object(dialogue.time,'monotonic',return_value=101), \
                patch.object(dialogue,'_call_json',side_effect=responses):
            dialogue.ResearchAgent(lambda *a,**k:None,store,tool_service=tools).run(
                '삼성전자 매출을 다시 확인해줘','local',store.get(session['id']),
                lambda kind,**data:events.append({'type':kind,**data}))
        self.assertEqual(len(tools.calls),1)
        done=next(e for e in events if e['type']=='done')
        self.assertFalse(done['tools_used'][0]['cached'])
        self.assertFalse(done['evidence_reused'])
        self.assertEqual(done['tools_used'][0]['status'],'ok')


if __name__=='__main__':
    unittest.main()
