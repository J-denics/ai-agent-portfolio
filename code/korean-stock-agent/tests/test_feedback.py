import concurrent.futures
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from feedback import FeedbackStore, REDACTED


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'data' / 'feedback.sqlite3'
        self.store = FeedbackStore(self.db, max_answers=3)

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self, question='삼성전자 거래량은?'):
        return {'question': question, 'answer': '거래량은 79주입니다.', 'model': 'qwen2.5:7b',
                'symbols': ['005930'], 'selected_fact_ids': ['005930:volume'],
                'facts': {'005930:volume': '거래량은 79주입니다.'},
                'sources': [{'url': 'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261028000001'}]}

    def remember(self):
        return self.store.remember_answer(self.snapshot())

    def test_normal_chat_is_memory_only_and_copied(self):
        source = self.snapshot()
        answer_id = self.store.remember_answer(source)
        source['answer'] = 'caller mutation'
        returned = self.store.get_answer(answer_id)
        returned['answer'] = 'second mutation'
        self.assertEqual(self.store.get_answer(answer_id)['answer'], '거래량은 79주입니다.')
        self.assertEqual(self.store.list_feedback(), {'items': [], 'total': 0})
        self.assertEqual(FeedbackStore(self.db).list_feedback()['total'], 0)
        with self.assertRaises(LookupError):
            FeedbackStore(self.db).get_answer(answer_id)

    def test_explicit_correction_persists_after_restart(self):
        answer_id = self.remember()
        record = self.store.save_feedback(answer_id, '거래량 해석을 추가해 주세요.', '설명이 부족함', 'missing')
        restarted = FeedbackStore(self.db)
        listed = restarted.list_feedback()
        self.assertEqual(listed['total'], 1)
        self.assertEqual(listed['items'][0], record)
        self.assertEqual(restarted.get_answer(answer_id)['question'], '삼성전자 거래량은?')
        self.assertEqual(record['review_status'], 'unreviewed')
        self.assertEqual(record['training_status'], 'not_trained')

    def test_resave_updates_without_replacing_original_snapshot(self):
        answer_id = self.remember()
        first = self.store.save_feedback(answer_id, '첫 수정')
        restarted = FeedbackStore(self.db)
        second = restarted.save_feedback(answer_id, '두 번째 수정', '내용 보완', 'factual')
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(first['created_at'], second['created_at'])
        self.assertEqual(first['snapshot'], second['snapshot'])
        self.assertEqual(second['corrected_answer'], '두 번째 수정')
        self.assertEqual(restarted.list_feedback()['total'], 1)

    def test_bounded_memory_drops_only_unsaved_answers(self):
        answer_id = self.remember()
        for index in range(3):
            self.store.remember_answer(self.snapshot(str(index)))
        with self.assertRaises(LookupError):
            self.store.save_feedback(answer_id, '수정')
        saved_id = self.remember()
        self.store.save_feedback(saved_id, '보존')
        for index in range(3):
            self.store.remember_answer(self.snapshot(str(index)))
        self.assertEqual(self.store.get_answer(saved_id)['answer'], '거래량은 79주입니다.')

    def test_rejects_invalid_ids_content_lengths_and_categories(self):
        answer_id = self.remember()
        invalid = [('', '', 'other'), ('x' * 12001, '', 'other'), ('수정', 'x' * 2001, 'other'),
                   ('수정', '', 'approved'), (None, '', 'other')]
        for corrected, reason, category in invalid:
            with self.subTest(category=category, corrected_type=type(corrected).__name__):
                with self.assertRaises(ValueError):
                    self.store.save_feedback(answer_id, corrected, reason, category)
        with self.assertRaises(ValueError):
            self.store.save_feedback('not-an-answer-id', '수정')
        with self.assertRaises(LookupError):
            self.store.save_feedback(str(uuid.uuid4()), '수정')
        self.assertEqual(self.store.list_feedback()['total'], 0)

    def test_secret_fields_urls_and_inline_values_are_not_exported(self):
        snapshot = self.snapshot()
        snapshot['api_key'] = 'KEY-MUST-NOT-PERSIST'
        snapshot['nested'] = [{'crtfc_key': 'DART-SECRET', 'Authorization': 'BEARER-SECRET'}]
        snapshot['sources'].append({'url': 'https://user:password@opendart.fss.or.kr/api/list.json?crtfc_key=QUERY-SECRET&corp_code=00126380'})
        answer_id = self.store.remember_answer(snapshot)
        self.store.save_feedback(answer_id, '확인용 api_key=INLINE-SECRET', 'access_token=REASON-SECRET')
        exported = self.store.export_jsonl()
        for secret in ['KEY-MUST-NOT-PERSIST', 'DART-SECRET', 'BEARER-SECRET', 'QUERY-SECRET', 'INLINE-SECRET', 'REASON-SECRET', 'user:password@']:
            self.assertNotIn(secret, exported)
        record = json.loads(exported)
        self.assertEqual(record['snapshot']['api_key'], REDACTED)
        self.assertIn('corp_code=00126380', record['snapshot']['sources'][1]['url'])
        with closing(sqlite3.connect(self.db)) as conn:
            disk = '\n'.join(str(v) for v in conn.execute('SELECT snapshot_json,corrected_answer,reason FROM feedback').fetchone())
        self.assertNotIn('QUERY-SECRET', disk)
        self.assertNotIn('INLINE-SECRET', disk)

    def test_export_jsonl_is_round_trippable_and_keeps_unicode(self):
        for index in range(2):
            self.store.save_feedback(self.store.remember_answer(self.snapshot(f'질문 {index}')), f'수정 답변 {index}')
        exported = self.store.export_jsonl()
        rows = [json.loads(line) for line in exported.splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertIn('수정 답변', exported)
        self.assertEqual({row['snapshot']['question'] for row in rows}, {'질문 0', '질문 1'})
        self.assertEqual(self.store.list_feedback(limit=1, offset=1)['total'], 2)
        self.assertEqual(len(self.store.list_feedback(limit=1, offset=1)['items']), 1)

    def test_concurrent_resaves_are_one_record(self):
        answer_id = self.remember()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda i: self.store.save_feedback(answer_id, f'수정 {i}'), range(8)))
        self.assertEqual(len({result['id'] for result in results}), 1)
        self.assertEqual(len({result['created_at'] for result in results}), 1)
        self.assertEqual(self.store.list_feedback()['total'], 1)


if __name__ == '__main__':
    unittest.main()
