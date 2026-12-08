"""Adversarial grounding regressions, independent of an LLM reviewer.

These cases exercise demonstrated attribution/unit/causal-claim gaps. Passing
them means only that these deterministic checks reject the specified errors;
it is not a proof of semantic faithfulness for arbitrary financial prose.
"""
import unittest

import dialogue


FINANCE_ID = '005930:financial_revenue'
SAMSUNG_DOC = 'doc:samsung-report-passage'
HYNIX_DOC = 'doc:hynix-report-passage'
BASE_FACTS = {
    FINANCE_ID: '삼성전자 2025사업연도 연간 매출액은 100원이며 전년 비교값은 80원입니다. [1]',
    SAMSUNG_DOC: '삼성전자 2025년 · 주요 사업\n원문: 회사는 전자제품을 제조합니다. [2]',
    HYNIX_DOC: 'SK하이닉스 2025년 · 실적\n원문: 매출액은 777원입니다. [3]',
}


class DialogueGuardEdgeTests(unittest.TestCase):
    def validate(self, text, ids=None, kind='fact', facts=None):
        return dialogue.validate_sections({'sections': [{
            'kind': kind, 'text': text,
            'evidence_ids': [FINANCE_ID] if ids is None else ids,
        }]}, dict(BASE_FACTS if facts is None else facts))

    def assert_rejected(self, text, **options):
        accepted, issues = self.validate(text, **options)
        self.assertEqual(accepted, [], f'Unsupported statement accepted: {accepted}')
        self.assertTrue(issues)

    def test_numeric_citation_repair_cannot_borrow_another_issuers_document(self):
        self.assert_rejected('삼성전자 매출액은 777원입니다.', ids=[SAMSUNG_DOC])

    def test_repair_cannot_borrow_another_issuers_financial_fact(self):
        facts = {FINANCE_ID: BASE_FACTS[FINANCE_ID],
                 '000660:financial_revenue': 'SK하이닉스 매출액은 777원입니다. [3]'}
        self.assert_rejected('삼성전자 매출액은 777원입니다.', facts=facts)

    def test_year_cannot_be_reinterpreted_as_a_spaced_monetary_unit(self):
        for unit in ('억 원', '조 원', '만 원', '백만원', '천 원'):
            with self.subTest(unit=unit):
                self.assert_rejected(f'삼성전자 매출액은 2025{unit}입니다.')

    def test_year_cannot_be_reinterpreted_as_a_spaced_percentage(self):
        self.assert_rejected('삼성전자 매출 증가율은 2025 %입니다.')

    def test_currency_code_change_is_not_plain_numeric_equality(self):
        facts = {FINANCE_ID: '삼성전자 매출액은 100USD입니다. [1]'}
        for amount in ('100EUR', '100 EUR', '100JPY', '100 원'):
            with self.subTest(amount=amount):
                self.assert_rejected(f'삼성전자 매출액은 {amount}입니다.', facts=facts)

    def test_equivalent_spacing_preserves_money_and_percentage_units(self):
        facts = {FINANCE_ID: '삼성전자 매출액은 100원이고 증가율은 +12.50%입니다. [1]'}
        accepted, issues = self.validate('삼성전자 매출액은 100 원이고 증가율은 +12.50 %입니다.', facts=facts)
        self.assertEqual(issues, [])
        self.assertEqual(len(accepted), 1)

    def test_correct_currency_and_verified_percent_rounding_remain_supported(self):
        facts = {FINANCE_ID: '삼성전자 매출액은 100USD이고 증가율은 +12.54%입니다. [1]'}
        accepted, issues = self.validate('삼성전자 매출액은 100USD이고 증가율은 +12.5%입니다.', facts=facts)
        self.assertEqual(issues, [])
        self.assertEqual(len(accepted), 1)

    def test_causal_synonyms_cannot_be_supported_by_account_values_alone(self):
        for text in ('삼성전자 실적 개선은 원가 절감에 힘입었습니다.',
                     '삼성전자 실적 개선은 원가 절감 덕분입니다.',
                     '삼성전자 매출 증가는 수요 회복의 영향입니다.',
                     '삼성전자 실적 개선에는 원가 절감이 기여했습니다.'):
            with self.subTest(text=text):
                self.assert_rejected(text)

    def test_general_label_does_not_turn_a_company_causal_claim_into_education(self):
        self.assert_rejected('삼성전자는 원가 절감 때문에 실적이 개선되었습니다.', ids=[], kind='general')

    def test_appending_a_check_needed_hedge_does_not_license_an_asserted_cause(self):
        self.assert_rejected('삼성전자는 원가 절감 때문에 실적이 개선되었으며 추가 확인이 필요합니다.')

    def test_unrelated_document_citation_does_not_license_a_causal_claim(self):
        self.assert_rejected('삼성전자는 원가 절감 때문에 실적이 개선되었습니다.',
                             ids=[FINANCE_ID, SAMSUNG_DOC])

    def test_document_explicitly_supporting_the_claim_can_still_be_used(self):
        text = '삼성전자는 원가 절감 때문에 실적이 개선되었습니다.'
        facts = {SAMSUNG_DOC: '삼성전자 2025년 · 실적 원인\n원문: '+text+' [2]'}
        accepted, issues = self.validate(text, ids=[SAMSUNG_DOC], facts=facts)
        self.assertEqual(issues, [])
        self.assertEqual(len(accepted), 1)

    def test_general_methods_and_explicit_causal_uncertainty_are_allowed(self):
        accepted, issues = self.validate('기업을 분석할 때는 현금흐름과 수익성을 함께 확인해야 합니다.',
                                         ids=[], kind='general')
        self.assertEqual(issues, [])
        self.assertEqual(len(accepted), 1)
        accepted, issues = self.validate('삼성전자 매출액만으로 실적 변화의 원인을 단정할 수 없습니다.',
                                         kind='limitation')
        self.assertEqual(issues, [])
        self.assertEqual(len(accepted), 1)


if __name__ == '__main__':
    unittest.main()
