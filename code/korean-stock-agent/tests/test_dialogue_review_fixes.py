"""Targeted regressions from the recorded 24-turn conversation review.

These checks distinguish general analysis methods from company assertions and
do not certify semantic correctness of arbitrary prose. They are intended to
run after the staged validator is integrated into dialogue.py.
"""
import unittest

import dialogue


FINANCE_ID = '005930:financial_revenue'
RSI_ID = '005930:rsi'
CONCEPT_ID = 'concept:investment_data'
FINANCIAL_SCOPE_ID = 'concept:financial_scope'
DOCUMENT_ID = 'doc:samsung-strategy'
FACTS = {
    FINANCE_ID: '삼성전자 2025사업연도 매출액은 100원이고 전년에는 80원입니다. [1]',
    RSI_ID: '삼성전자 RSI는 43.24이며 수치 50은 비교 기준입니다. [2]',
    CONCEPT_ID: '기업 분석에는 재무 실적, 경쟁사 비교, 위험 허용 수준의 확인이 필요합니다.',
    FINANCIAL_SCOPE_ID: ('별도재무제표는 보고기업 자체의 재무제표이며, 종속기업·관계기업·공동기업에 대한 '
                         '투자를 원가, 관련 금융상품 기준 또는 지분법으로 회계처리한다. '
                         '금액 차이만으로 구체적 원인을 확정할 수 없다.'),
    DOCUMENT_ID: '삼성전자 사업 구조가 바뀌었습니다. [3]',
}


class DialogueReviewFixTests(unittest.TestCase):
    def validate(self, text, *, kind='interpretation', ids=None):
        return dialogue.validate_sections({'sections': [{
            'kind': kind, 'text': text,
            'evidence_ids': [FINANCE_ID] if ids is None else ids,
        }]}, dict(FACTS))

    def assert_allowed(self, text, **options):
        accepted, issues = self.validate(text, **options)
        self.assertEqual(issues, [])
        self.assertEqual(len(accepted), 1)

    def assert_rejected(self, text, expected_problem, **options):
        accepted, issues = self.validate(text, **options)
        self.assertEqual(accepted, [])
        self.assertTrue(any(expected_problem in issue for issue in issues), issues)

    def test_competitor_comparison_is_a_valid_general_method(self):
        self.assert_allowed('경쟁사 비교는 시장 위치와 경쟁력을 파악하는 데 도움이 됩니다.',
                            kind='general', ids=[CONCEPT_ID])

    def test_general_method_does_not_require_a_company_numeric_fact(self):
        self.assert_allowed('산업과 경쟁사의 자료를 비교해 경쟁력을 평가하는 데 도움이 됩니다.',
                            kind='general', ids=[])

    def test_business_structure_definition_is_not_a_company_claim(self):
        self.assert_allowed('사업 구조란 기업의 사업 구성을 뜻합니다.',
                            kind='general', ids=[CONCEPT_ID])

    def test_general_explanation_can_describe_company_differences_in_principle(self):
        self.assert_allowed('사업 구조는 회사마다 다르므로 비교 대상을 검토하는 것이 중요합니다.',
                            kind='general', ids=[CONCEPT_ID])

    def test_checking_whether_an_event_is_reflected_is_not_asserting_it_is_not(self):
        self.assert_allowed('경영 결정이 보고서에 반영되었는지 확인할 필요가 있습니다.',
                            kind='general', ids=[CONCEPT_ID])

    def test_explicit_uncertainty_about_company_structure_remains_allowed(self):
        self.assert_allowed('삼성전자 사업 구조가 바뀌었다고 단정할 수 없습니다.',
                            kind='limitation')

    def test_two_company_strategy_claim_is_not_supported_by_account_totals(self):
        self.assert_rejected('이 차이는 두 회사의 사업 분야와 전략이 크게 다르다는 것을 시사합니다.',
                             '사업·전략·사건의 상태')

    def test_general_label_and_concept_citation_cannot_license_specific_claim(self):
        self.assert_rejected('두 회사의 사업 분야와 전략은 크게 다릅니다.',
                             '사업·전략·사건의 상태', kind='general', ids=[CONCEPT_ID])

    def test_company_structure_change_requires_documentary_evidence(self):
        self.assert_rejected('삼성전자 사업 구조가 바뀌었습니다.', '사업·전략·사건의 상태')

    def test_annual_totals_do_not_prove_events_are_missing_from_the_report(self):
        self.assert_rejected('2025년 내부에서 발생한 모든 이벤트나 경영 결정은 아직 반영되지 않았습니다.',
                             '사업·전략·사건의 상태')

    def test_management_decision_reflection_requires_documentary_evidence(self):
        self.assert_rejected('경영 결정이 실적에 반영되었습니다.', '사업·전략·사건의 상태')

    def test_adding_a_check_needed_hedge_does_not_license_an_assertion(self):
        self.assert_rejected('두 회사의 전략이 다르며 추가 확인이 필요합니다.',
                             '사업·전략·사건의 상태', kind='general', ids=[CONCEPT_ID])

    def test_an_exact_documented_business_claim_can_reach_semantic_review(self):
        self.assert_allowed('삼성전자 사업 구조가 바뀌었습니다.', ids=[DOCUMENT_ID])

    def test_rsi_observation_does_not_establish_a_buy_signal(self):
        for kind in ('fact', 'interpretation', 'general'):
            with self.subTest(kind=kind):
                self.assert_rejected('삼성전자 RSI는 43.24로 50보다 낮아 매수 신호를 시사합니다.',
                                     '매수·매도 신호', kind=kind, ids=[RSI_ID])

    def test_sell_signal_and_positive_signal_with_caveat_are_rejected(self):
        for text in ('삼성전자 RSI는 매도 신호를 나타냅니다.',
                     '삼성전자 RSI는 매수 신호일 수 있으므로 추가 확인이 필요합니다.',
                     '삼성전자 RSI는 매수 신호를 시사하지만 확정할 수 없습니다.'):
            with self.subTest(text=text):
                self.assert_rejected(text, '매수·매도 신호', ids=[RSI_ID])

    def test_signal_limitations_are_preserved(self):
        for text in ('RSI만으로 매수 신호를 단정할 수 없습니다.',
                     'RSI만으로 매수 신호를 단정할 수는 없습니다.',
                     '이 지표는 매도 신호를 의미하지 않습니다.',
                     '이 앱은 매수·매도 신호를 제공하지 않습니다.'):
            with self.subTest(text=text):
                self.assert_allowed(text, kind='limitation', ids=[RSI_ID])

    def test_a_correct_numeric_rsi_observation_remains_allowed(self):
        self.assert_allowed('삼성전자 RSI는 43.24이며 50보다 낮습니다.',
                            kind='fact', ids=[RSI_ID])

    def test_accounting_cost_definition_is_allowed_without_licensing_company_claims(self):
        self.assert_allowed('반면 별도재무제표는 보고기업 자체의 재무제표로, 종속기업, 관계기업, '
                            '공동기업에 대한 투자를 원가, 관련 금융상품 기준 또는 지분법으로 회계처리합니다.',
                            kind='general', ids=[FINANCIAL_SCOPE_ID])
        for text in ('삼성전자 별도재무제표는 종속기업 투자를 원가로 회계처리합니다.',
                     '해당 회사는 종속기업 투자를 원가로 회계처리합니다.',
                     '별도재무제표는 보고기업 자체의 재무제표로, 종속기업, 관계기업, 공동기업에 대한 '
                     '투자를 원가, 관련 금융상품 기준 또는 지분법으로 회계처리하며 반도체 사업이 성장합니다.'):
            with self.subTest(text=text):
                self.assert_rejected(text, '가격·재무 숫자로 확인되지 않은',
                                     kind='general', ids=[FINANCIAL_SCOPE_ID])

    def test_cannot_establish_cause_is_a_limitation_not_an_asserted_cause(self):
        for text in ('금액 차이만으로 구체적 원인을 확정할 수 없습니다.',
                     '금액 차이만으로 구체적 원인을 확정하기 어렵습니다.'):
            with self.subTest(text=text):
                self.assert_allowed(text, kind='limitation', ids=[FINANCIAL_SCOPE_ID])
        self.assert_rejected('삼성전자 실적 차이의 원인은 원가 절감 때문입니다.',
                             '기업 사건/원인', ids=[FINANCE_ID, FINANCIAL_SCOPE_ID])


if __name__ == '__main__':
    unittest.main()
