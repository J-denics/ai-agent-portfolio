import unittest
from datetime import date
from market import MarketError, compute_metrics, evidence_for_model, parse_chart, resolve_symbols, rsi_wilder, valid_symbol


def rows(closes):
    return [{'close': c, 'volume': 100} for c in closes]


class MetricsTests(unittest.TestCase):
    def test_short_history_avoids_fabricated_indicators(self):
        m = compute_metrics(rows([100, 110]))
        self.assertAlmostEqual(m['change_pct'], 10)
        self.assertIsNone(m['sma20'])
        self.assertIsNone(m['return_20d_pct'])
        self.assertIsNone(m['rsi14'])
        self.assertIsNone(m['volume_ratio20'])
        self.assertEqual(m['drawdown_window'], 2)

    def test_rsi_limits_and_flat_market(self):
        self.assertEqual(rsi_wilder(list(range(1, 31))), 100)
        self.assertEqual(rsi_wilder(list(range(30, 0, -1))), 0)
        self.assertEqual(rsi_wilder([100] * 30), 50)

    def test_wilder_reference(self):
        prices = [44.34,44.09,44.15,43.61,44.33,44.83,45.10,45.42,45.84,46.08,45.89,46.03,45.61,46.28,46.28]
        self.assertAlmostEqual(rsi_wilder(prices), 70.464, places=2)

    def test_sma_returns_volume_and_drawdown(self):
        data = rows(list(range(1, 22)))
        data[-1]['volume'] = 200
        m = compute_metrics(data)
        self.assertEqual(m['return_20d_pct'], 2000)
        self.assertEqual(m['sma20'], 11.5)
        self.assertEqual(m['volume_ratio20'], 2)
        self.assertEqual(compute_metrics(rows([100, 120, 90, 108]))['max_drawdown_pct'], -25)

    def test_zero_volume_and_invalid_prices(self):
        data = rows([100] * 30)
        for row in data: row['volume'] = 0
        self.assertIsNone(compute_metrics(data)['volume_ratio20'])
        for prices in [[100,0], [100,float('nan')], [100,float('inf')]]:
            with self.assertRaises(MarketError): compute_metrics(rows(prices))

    def test_parse_excludes_current_and_future_day(self):
        xml = '''<?xml version="1.0" encoding="EUC-KR"?><protocol><chartdata name="삼성전자">
        <item data="20260102|100|110|90|100|50"/>
        <item data="20260103|100|110|90|110|60"/>
        <item data="20260104|100|110|90|105|70"/>
        <item data="20260105|100|110|90|102|70"/>
        </chartdata></protocol>'''
        name, data = parse_chart(xml.encode('euc-kr'), date(2026,1,4))
        self.assertEqual(name,'삼성전자')
        self.assertEqual([r['date'] for r in data], ['2026-01-02','2026-01-03'])

    def test_symbol_resolution_prefers_explicit_question(self):
        self.assertEqual(resolve_symbols('삼성전자우 추세'), ['005935'])
        self.assertEqual(set(resolve_symbols('삼성전자와 SK하이닉스 비교')), {'005930','000660'})
        self.assertEqual(resolve_symbols('코스닥은?', ['005930']), ['KOSDAQ'])
        self.assertEqual(resolve_symbols('거래량은?', ['005930']), ['005930'])
        self.assertEqual(resolve_symbols('035720 분석'), ['035720'])
        self.assertEqual(resolve_symbols('한국 시장은?'), ['KOSPI','KOSDAQ'])
        self.assertFalse(valid_symbol('../005930'))
        self.assertTrue(valid_symbol('005930'))

    def test_model_evidence_distinguishes_ratio_from_change(self):
        data = rows([100] * 70)
        data[-1]['volume'] = 79
        evidence = evidence_for_model({'as_of':'2026-01-02','unit':'원','metrics':compute_metrics(data),'chart':data})
        text = ' '.join(evidence['verified_facts_ko'])
        self.assertIn('79주 (금액 아님)', text)
        self.assertIn('평균의 79.00%', text)
        self.assertIn('증감률은 -21.00%', text)
        self.assertNotIn('chart', evidence)


if __name__ == '__main__': unittest.main()
