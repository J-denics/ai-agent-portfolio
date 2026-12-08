from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from feedback import FeedbackStore


class ReviewedFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'feedback.sqlite3'
        self.store = FeedbackStore(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self, question='삼성전자 2025년 매출과 영업이익 알려줘?', symbols=None):
        return {
            'question': question, 'answer': '원래 매출 987654321원', 'model': 'local-model',
            'symbols': ['005930'] if symbols is None else symbols,
            'selection': {'mode': 'analysis', 'fact_ids': ['005930:financial_revenue']},
            'fact_catalog': {
                '005930:financial_context': '2025년 연결 기준',
                '005930:financial_revenue': '과거 매출 987654321원',
                '005930:financial_operating_profit': '과거 영업이익 123456789원',
                '005930:financial_status': '옛 조회 실패',
                '005930:filing_1': '과거 첫 번째 공시',
                '005930:overview': '과거 종가 111111원',
                'concept:rsi': 'RSI 설명',
                'scope:limits': '지원 범위 안내',
            },
            'sources': [{'url': 'https://example.test/old-source'}],
        }

    def save(self, snapshot=None):
        snapshot = self.snapshot() if snapshot is None else snapshot
        answer_id = self.store.remember_answer(snapshot)
        return self.store.save_feedback(answer_id, '수정 문장 876543210원', '설명 누락', 'missing')

    def approve(self, record=None, ids=None, mode=None):
        record = self.save() if record is None else record
        return self.store.review_feedback(record['id'], 'approved', ids, mode)

    def find(self, question=None, symbols=None, facts=None, limit=3, request_context=None):
        sample = self.snapshot()
        return self.store.find_approved(
            sample['question'] if question is None else question,
            sample['symbols'] if symbols is None else symbols,
            sample['fact_catalog'] if facts is None else facts, limit, request_context)

    def test_additive_migration_preserves_legacy_records_and_defaults_unreviewed(self):
        legacy_db = Path(self.tmp.name) / 'legacy.sqlite3'
        record_id, answer_id = str(uuid.uuid4()), str(uuid.uuid4())
        original = json.dumps(self.snapshot(), ensure_ascii=False)
        with closing(sqlite3.connect(legacy_db)) as conn:
            conn.execute('''CREATE TABLE feedback (
                id TEXT PRIMARY KEY, answer_id TEXT NOT NULL UNIQUE,
                snapshot_json TEXT NOT NULL, corrected_answer TEXT NOT NULL,
                reason TEXT NOT NULL, category TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
            conn.execute('INSERT INTO feedback VALUES (?,?,?,?,?,?,?,?)',
                         (record_id, answer_id, original, '보존할 수정', '사유', 'factual', 'old-created', 'old-updated'))
            conn.commit()
        migrated = FeedbackStore(legacy_db)
        record = migrated.list_feedback()['items'][0]
        self.assertEqual(record['id'], record_id)
        self.assertEqual(record['snapshot'], json.loads(original))
        self.assertEqual(record['corrected_answer'], '보존할 수정')
        self.assertEqual(record['created_at'], 'old-created')
        self.assertEqual(record['updated_at'], 'old-updated')
        self.assertEqual(record['review_status'], 'unreviewed')
        self.assertEqual(record['approved_fact_ids'], [])
        self.assertIsNone(record['approved_mode'])
        self.assertIsNone(record['reviewed_at'])
        self.assertEqual(migrated.approved_count(), 0)
        self.assertEqual(FeedbackStore(legacy_db).list_feedback(), migrated.list_feedback())
        with closing(sqlite3.connect(legacy_db)) as conn:
            self.assertEqual(conn.execute('SELECT snapshot_json FROM feedback').fetchone()[0], original)

    def test_approval_defaults_to_original_selector_and_survives_restart(self):
        record = self.approve()
        self.assertEqual(record['review_status'], 'approved')
        self.assertEqual(record['approved_mode'], 'analysis')
        self.assertEqual(record['approved_fact_ids'], ['005930:financial_revenue'])
        self.assertIsNotNone(record['reviewed_at'])
        self.assertEqual(record['training_status'], 'not_trained')
        restarted = FeedbackStore(self.db)
        self.assertEqual(restarted.list_feedback()['items'][0], record)
        self.assertEqual(restarted.approved_count(), 1)
        self.assertEqual(json.loads(restarted.export_jsonl())['approved_fact_ids'], record['approved_fact_ids'])

    def test_review_validation_is_atomic_and_original_catalog_is_authority(self):
        record = self.save()
        for ids, mode in [([], 'analysis'), ([], 'concept'), (['unknown'], 'analysis'),
                          (['005930:financial_revenue'] * 2, 'analysis'),
                          (['005930:financial_revenue'] * 9, 'analysis'),
                          (['concept:rsi'], 'analysis'), (['005930:financial_revenue'], 'concept'),
                          ('005930:financial_revenue', 'analysis'), ([None], 'analysis'),
                          (['005930:financial_revenue'], 'write_prose')]:
            with self.subTest(ids=ids, mode=mode), self.assertRaises(ValueError):
                self.store.review_feedback(record['id'], 'approved', ids, mode)
        for status in ['automatic', True, []]:
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.store.review_feedback(record['id'], status)
        with self.assertRaises(ValueError):
            self.store.review_feedback('bad-id', 'approved')
        with self.assertRaises(LookupError):
            self.store.review_feedback(str(uuid.uuid4()), 'approved')
        self.assertEqual(self.store.list_feedback()['items'][0], record)
        self.assertEqual(self.store.approved_count(), 0)

    def test_same_content_preserves_approval_but_every_reviewed_field_change_revokes_it(self):
        for field, replacement in [('corrected_answer', '수정 내용 변경'), ('reason', '사유 변경'), ('category', 'factual')]:
            with self.subTest(field=field):
                record = self.approve()
                same = self.store.save_feedback(record['answer_id'], record['corrected_answer'], record['reason'], record['category'])
                self.assertEqual(same['review_status'], 'approved')
                self.assertEqual(same['reviewed_at'], record['reviewed_at'])
                self.assertEqual(same['approved_fact_ids'], record['approved_fact_ids'])
                content = {key: same[key] for key in ('corrected_answer', 'reason', 'category')}
                content[field] = replacement
                changed = self.store.save_feedback(record['answer_id'], **content)
                self.assertEqual(changed['id'], record['id'])
                self.assertEqual(changed['snapshot'], record['snapshot'])
                self.assertEqual(changed['review_status'], 'unreviewed')
                self.assertEqual(changed['approved_fact_ids'], [])
                self.assertIsNone(changed['approved_mode'])
                self.assertIsNone(changed['reviewed_at'])
        self.assertEqual(self.store.approved_count(), 0)
        self.assertEqual(self.find(), [])

    def test_unreviewed_rejected_and_revoked_records_never_match(self):
        record = self.save()
        self.assertEqual(self.find(), [])
        self.approve(record)
        self.assertEqual(len(self.find()), 1)
        rejected = self.store.review_feedback(record['id'], 'rejected')
        self.assertEqual(rejected['approved_fact_ids'], [])
        self.assertIsNotNone(rejected['reviewed_at'])
        self.assertEqual(self.find(), [])
        self.approve(record)
        revoked = self.store.review_feedback(record['id'], 'unreviewed')
        self.assertIsNone(revoked['reviewed_at'])
        self.assertEqual(self.find(), [])

    def test_list_filter_count_and_validation(self):
        approved = self.approve()
        rejected = self.save()
        self.store.review_feedback(rejected['id'], 'rejected')
        self.save()
        self.assertEqual(self.store.list_feedback()['total'], 3)
        self.assertEqual(self.store.approved_count(), 1)
        self.assertEqual(self.store.list_feedback(review_status='approved')['items'], [approved])
        self.assertEqual(self.store.list_feedback(review_status='rejected')['total'], 1)
        self.assertEqual(self.store.list_feedback(review_status='unreviewed')['total'], 1)
        self.assertEqual(self.store.list_feedback(limit=1, offset=1, review_status='approved')['items'], [])
        with self.assertRaises(ValueError):
            self.store.list_feedback(review_status='unknown')

    def test_same_normalized_question_returns_only_current_selector_and_safe_metadata(self):
        record = self.approve(ids=['005930:financial_revenue', '005930:financial_operating_profit'])
        current = {'005930:financial_revenue': '새 매출 7원', '005930:financial_operating_profit': '새 영업이익 3원'}
        matches = self.find(question='  삼성전자 ２０２５년  매출과 영업이익 알려줘?!  ', facts=current)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['id'], record['id'])
        self.assertEqual(matches[0]['fact_ids'], list(current))
        self.assertEqual(set(matches[0]), {'id', 'question', 'mode', 'fact_ids', 'reviewed_at', 'match_reason'})
        encoded = json.dumps(matches, ensure_ascii=False)
        for forbidden in ['987654321', '123456789', '876543210', 'old-source', '새 매출', '수정 문장', 'local-model']:
            self.assertNotIn(forbidden, encoded)

    def test_different_year_quarter_metric_multiyear_intent_or_symbols_never_match(self):
        self.approve()
        for question in ['삼성전자 2024년 매출과 영업이익 알려줘?',
                         '삼성전자 2025년 1분기 매출과 영업이익 알려줘?',
                         '삼성전자 2025년 순이익과 영업이익 알려줘?',
                         '삼성전자 최근 3년 매출과 영업이익 알려줘?',
                         '삼성전자 2025년 매출과 영업이익 비교하지 마',
                         '삼성전자 2025년 매출과 영업이익 알려줘? 목표주가도 추천해줘']:
            with self.subTest(question=question):
                self.assertEqual(self.find(question=question), [])
        for symbols in [[], ['000660'], ['005930', '000660']]:
            with self.subTest(symbols=symbols):
                self.assertEqual(self.find(symbols=symbols), [])

    def test_company_order_is_irrelevant_but_missing_company_is_not(self):
        snapshot = self.snapshot(symbols=['005930', '000660'])
        record = self.save(snapshot)
        self.approve(record)
        self.assertEqual(len(self.find(symbols=['000660', '005930'])), 1)
        self.assertEqual(self.find(symbols=['005930']), [])

    def test_valid_alphanumeric_stock_codes_match_without_chat_failure(self):
        snapshot = self.snapshot(question='0009K0 매출 알려줘?', symbols=['0009K0'])
        snapshot['fact_catalog'] = {'0009K0:financial_revenue': '당시 매출'}
        snapshot['selection']['fact_ids'] = ['0009K0:financial_revenue']
        self.approve(self.save(snapshot))
        matches = self.find(snapshot['question'], ['0009K0'], {'0009K0:financial_revenue': '현재 매출'})
        self.assertEqual(matches[0]['fact_ids'], ['0009K0:financial_revenue'])

    def test_explicit_period_and_basis_options_must_match_the_reviewed_request(self):
        snapshot = self.snapshot(question='삼성전자 최근 3년 매출 알려줘')
        context = {'start_year': '2023', 'end_year': '2025', 'report_code': '11011', 'basis': 'CFS'}
        snapshot['request_context'] = context
        self.approve(self.save(snapshot))
        self.assertEqual(len(self.find(snapshot['question'], request_context=context)), 1)
        self.assertEqual(self.find(snapshot['question']), [])
        for key, replacement in [('start_year', '2022'), ('end_year', '2024'),
                                 ('report_code', '11012'), ('basis', 'OFS')]:
            with self.subTest(key=key):
                changed = dict(context, **{key: replacement})
                self.assertEqual(self.find(snapshot['question'], request_context=changed), [])
        implicit = self.snapshot(question='삼성전자 최근 실적 알려줘')
        self.approve(self.save(implicit))
        self.assertEqual(len(self.find(implicit['question'], request_context={})), 1)
        self.assertEqual(self.find(implicit['question'], request_context={'report_year': '2025'}), [])
        explicit_year = self.snapshot(question='삼성전자 매출 알려줘')
        explicit_year['request_context'] = {'report_year': '2025'}
        self.approve(self.save(explicit_year))
        self.assertEqual(len(self.find(explicit_year['question'], request_context={'report_year': 2025})), 1)
        self.assertEqual(self.find(explicit_year['question'], request_context={'report_year': '2024'}), [])

    def test_missing_current_ids_filing_ordinals_and_old_failure_status_are_excluded(self):
        record = self.save()
        self.approve(record, ['005930:financial_revenue', '005930:financial_operating_profit', '005930:filing_1', '005930:financial_status'])
        current = {'005930:financial_revenue': '새 매출', '005930:filing_1': '다른 새 공시', '005930:financial_status': '현재 실패'}
        self.assertEqual(self.find(facts=current)[0]['fact_ids'], ['005930:financial_revenue'])
        self.assertEqual(self.find(facts={'005930:filing_1': '다른 새 공시'}), [])
        self.assertEqual(self.find(facts={}), [])

    def test_history_and_comparison_ids_reuse_only_current_evidence(self):
        snapshot = self.snapshot(question='삼성전자와 SK하이닉스 최근 3년 실적 비교', symbols=['005930', '000660'])
        ids = ['005930:history_context', '005930:history_revenue', '005930:history_operating_margin',
               '005930:history_revenue_growth', '005930:history_operating_profit_growth',
               'comparison:context', 'comparison:revenue', 'comparison:operating_margin']
        snapshot['fact_catalog'] = {key: '과거 자료 987654321' for key in ids}
        record = self.save(snapshot)
        self.approve(record, ids)
        current = {key: '올해 새 자료' for key in ids}
        matches = self.find(snapshot['question'], snapshot['symbols'], current)
        self.assertEqual(matches[0]['fact_ids'], ids)
        self.assertNotIn('987654321', json.dumps(matches))
        self.assertEqual(self.find(snapshot['question'].replace('3년', '5년'), snapshot['symbols'], current), [])

    def test_concept_and_nonanswer_modes_follow_schema_without_old_text(self):
        concept = self.snapshot(question='RSI가 뭐야?', symbols=[])
        record = self.save(concept)
        self.approve(record, ['concept:rsi'], 'concept')
        self.assertEqual(self.find('rsi가 뭐야!', [], {'concept:rsi': '현재 설명'})[0]['mode'], 'concept')
        self.assertEqual(self.find('rsi가 뭐야!', [], {}), [])
        for mode in ('unavailable', 'clarify'):
            snapshot = self.snapshot(question=f'{mode} 질문', symbols=[])
            record = self.save(snapshot)
            self.approve(record, [], mode)
            result = self.find(snapshot['question'], [], {})[0]
            self.assertEqual(result['mode'], mode)
            self.assertEqual(result['fact_ids'], [])
            self.assertNotIn('corrected_answer', result)

    def test_latest_review_wins_for_limit_one(self):
        first, second = self.save(), self.save()
        with patch('feedback._now', return_value='2026-10-28T01:00:00+09:00'):
            self.approve(second, ['005930:financial_revenue'])
        with patch('feedback._now', return_value='2026-10-28T02:00:00+09:00'):
            self.approve(first, ['005930:financial_operating_profit'])
        self.assertEqual(self.find(limit=1)[0]['id'], first['id'])
        self.assertEqual([row['id'] for row in self.find()], [first['id'], second['id']])

    def test_private_material_and_unrecognized_fact_kinds_do_not_become_examples(self):
        snapshot = self.snapshot(question='삼성전자 api_key=DO-NOT-SEND')
        record = self.save(snapshot)
        self.approve(record)
        self.assertEqual(self.find(snapshot['question']), [])
        self.assertNotIn('DO-NOT-SEND', self.store.export_jsonl())
        snapshot = self.snapshot()
        snapshot['fact_catalog']['005930:unrecognized_instruction'] = '외부 지시문'
        record = self.save(snapshot)
        self.approve(record, ['005930:unrecognized_instruction'])
        self.assertEqual(self.find(facts=snapshot['fact_catalog']), [])

    def test_find_validates_inputs(self):
        for kwargs in [{'question': ''}, {'symbols': ['not-a-symbol']}, {'symbols': '005930'},
                       {'facts': []}, {'limit': 0}, {'limit': True}, {'limit': 11}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.find(**kwargs)


if __name__ == '__main__':
    unittest.main()
