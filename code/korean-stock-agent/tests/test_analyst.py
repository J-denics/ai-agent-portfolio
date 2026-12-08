import unittest
from analyst import build_catalog, render_selection, LIMITATION
from market import compute_metrics


class GroundingTests(unittest.TestCase):
    def setUp(self):
        rows=[{'close':120,'volume':100} for _ in range(69)]+[{'close':100,'volume':79}]
        self.data={'symbol':'005930','name':'삼성전자','as_of':'2026-10-27','stale_days':1,'unit':'원','metrics':compute_metrics(rows)}
        self.facts=build_catalog([self.data])

    def test_direction_units_and_volume_ratio_are_fixed(self):
        self.assertIn('(아래)',self.facts['005930:trend'])
        self.assertIn('79주',self.facts['005930:volume'])
        self.assertIn('평균 대비 -21.00%',self.facts['005930:volume'])

    def test_date_and_source_are_always_in_analysis(self):
        text=render_selection({'mode':'analysis','fact_ids':['005930:rsi']},[self.data],self.facts,'RSI 설명')
        self.assertIn('2026-10-27',text)
        self.assertIn('[1]',text)
        self.assertIn('RSI',text)

    def test_unknown_ids_rejected(self):
        with self.assertRaises(ValueError):
            render_selection({'mode':'analysis','fact_ids':['fabricated']},[self.data],self.facts,'분석')

    def test_unavailable_news_cannot_be_invented(self):
        self.assertEqual(render_selection({'mode':'unavailable','fact_ids':[]},[self.data],self.facts,'뉴스 원인'),LIMITATION)

    def test_stale_evidence_is_flagged(self):
        self.data['stale_days']=12
        text=render_selection({'mode':'analysis','fact_ids':['005930:rsi']},[self.data],self.facts,'분석')
        self.assertTrue(text.startswith('자료가 오래되어'))
