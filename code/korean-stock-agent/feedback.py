"""Explicit corrections and reviewed evidence-selection preferences.

Ordinary chat answers stay in a bounded in-memory cache. Only a user-requested
correction persists the server-owned answer snapshot to SQLite. Approval permits
conservative reuse of fact IDs, never old answer prose or financial amounts.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import threading
import unicodedata
import urllib.parse
import uuid

from market import valid_symbol


DEFAULT_DB_PATH = Path(__file__).resolve().parent / 'data' / 'feedback.sqlite3'
CATEGORIES = frozenset({'factual', 'missing', 'irrelevant', 'other'})
REVIEW_STATUSES = frozenset({'unreviewed', 'approved', 'rejected'})
MODES = frozenset({'analysis', 'concept', 'unavailable', 'clarify'})
# These IDs denote a stable kind of evidence. Filing ordinals and lookup status
# IDs deliberately are absent: filing_1 is a different document on the next run.
_REUSABLE_SUFFIXES = frozenset({
    'overview', 'returns', 'trend', 'rsi', 'volume', 'volatility', 'drawdown',
    'financial_context', 'financial_revenue', 'financial_operating_profit',
    'financial_net_income', 'financial_assets', 'financial_liabilities',
    'financial_equity', 'financial_notes',
    'history_context', 'history_revenue', 'history_operating_profit',
    'history_net_income', 'history_assets', 'history_liabilities',
    'history_equity', 'history_operating_margin', 'history_net_margin',
    'history_debt_ratio', 'history_revenue_growth', 'history_operating_profit_growth',
})
_REUSABLE_CONCEPTS = frozenset({'rsi', 'sma', 'volume', 'volatility', 'drawdown', 'return'})
_REUSABLE_COMPARISONS = frozenset({'context', 'revenue', 'operating_profit', 'operating_margin'})
KST = timezone(timedelta(hours=9))
REDACTED = '[REDACTED]'
_URL_RE = re.compile(r'https?://[^\s<>\"\']+', re.IGNORECASE)
_INLINE_SECRET_RE = re.compile(
    r'(?i)(\b(?:api[_-]?key|crtfc[_-]?key|access[_-]?token|refresh[_-]?token|'
    r'authorization|password|client[_-]?secret)\s*[:=]\s*)([^\s&,;<>\"\']+)'
)


def _secret_name(name):
    normalized = re.sub(r'[^a-z0-9]', '', str(name).casefold())
    return (normalized in {'key', 'auth', 'authorization', 'cookie', 'setcookie', 'credential', 'credentials'}
            or any(word in normalized for word in ('apikey', 'crtfckey', 'token', 'password', 'secret')))


def _redact_url(match):
    value = match.group(0)
    try:
        parsed = urllib.parse.urlsplit(value)
        # Embedded username/password must never be included in an export.
        netloc = parsed.netloc.rsplit('@', 1)[-1]
        query = [(key, REDACTED if _secret_name(key) else val)
                 for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)]
        return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path,
                                       urllib.parse.urlencode(query), parsed.fragment))
    except ValueError:
        return '[REDACTED URL]'


def _redact(value):
    if isinstance(value, dict):
        return {key: REDACTED if _secret_name(key) else _redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        value = _URL_RE.sub(_redact_url, value)
        return _INLINE_SECRET_RE.sub(lambda match: match.group(1) + REDACTED, value)
    return value


def _now():
    return datetime.now(KST).isoformat(timespec='microseconds')


def _validate_answer_id(answer_id):
    if not isinstance(answer_id, str):
        raise ValueError('답변 ID를 확인해 주세요.')
    try:
        uuid.UUID(answer_id)
    except (ValueError, AttributeError):
        raise ValueError('답변 ID를 확인해 주세요.') from None


def _normalized_question(question):
    """Keep numbers, periods and intent intact; do not fuzzy-match finances.

    A different year, quarter, metric or comparison scope needs another review.
    Only presentation differences (Unicode width, case, whitespace and terminal
    question punctuation) are ignored. This favors missed matches over wrong
    financial answers.
    """
    if not isinstance(question, str):
        return ''
    normalized = unicodedata.normalize('NFKC', question).casefold()
    return re.sub(r'\s+', ' ', normalized).strip().rstrip('?!。').strip()


def _symbol_scope(symbols):
    if not isinstance(symbols, list) or any(not valid_symbol(symbol) for symbol in symbols):
        return None
    return frozenset(symbols)


def _request_options(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        return None
    allowed = {'report_year', 'report_code', 'start_year', 'end_year', 'basis'}
    if any(key not in allowed or isinstance(item, bool) or not isinstance(item, (str, int, type(None)))
           for key, item in value.items()):
        return None
    return {key: str(item) for key, item in value.items() if item not in (None, '')}


def _reusable_fact_id(fact_id, symbols):
    if fact_id == 'scope:limits':
        return True
    prefix, separator, suffix = fact_id.partition(':')
    if not separator:
        return False
    if prefix == 'concept':
        return suffix in _REUSABLE_CONCEPTS
    if prefix == 'comparison':
        return len(symbols) >= 2 and suffix in _REUSABLE_COMPARISONS
    return prefix in symbols and suffix in _REUSABLE_SUFFIXES


class FeedbackStore:
    """One SQLite connection per operation; bounded, thread-safe answer memory."""

    def __init__(self, db_path=DEFAULT_DB_PATH, max_answers=200):
        if isinstance(max_answers, bool) or not isinstance(max_answers, int) or not 1 <= max_answers <= 2000:
            raise ValueError('max_answers must be between 1 and 2000')
        self.db_path = Path(db_path)
        self.max_answers = max_answers
        self._answers = OrderedDict()
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''CREATE TABLE IF NOT EXISTS feedback (
                id TEXT PRIMARY KEY,
                answer_id TEXT NOT NULL UNIQUE,
                snapshot_json TEXT NOT NULL,
                corrected_answer TEXT NOT NULL,
                reason TEXT NOT NULL,
                category TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )''')
            # Additive migration preserves every original snapshot and record ID.
            # Existing corrections always start unreviewed, never auto-approved.
            columns = {row['name'] for row in conn.execute('PRAGMA table_info(feedback)')}
            for name, declaration in (
                    ('review_status', "TEXT NOT NULL DEFAULT 'unreviewed'"),
                    ('reviewed_at', 'TEXT'),
                    ('approved_fact_ids', "TEXT NOT NULL DEFAULT '[]'"),
                    ('approved_mode', 'TEXT')):
                if name not in columns:
                    conn.execute(f'ALTER TABLE feedback ADD COLUMN {name} {declaration}')
            conn.execute('CREATE INDEX IF NOT EXISTS feedback_updated ON feedback(updated_at DESC)')
            conn.execute('CREATE INDEX IF NOT EXISTS feedback_reviewed ON feedback(review_status, reviewed_at DESC)')

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def remember_answer(self, snapshot):
        """Return a new answer ID, without persisting this chat to disk."""
        if not isinstance(snapshot, dict):
            raise ValueError('답변 원본은 객체여야 합니다.')
        if any(not isinstance(snapshot.get(field), str) or not snapshot[field].strip()
               for field in ('question', 'answer')):
            raise ValueError('질문과 원래 답변이 필요합니다.')
        try:
            # Round-tripping rejects unsupported objects, cycles and non-finite
            # numbers while severing references to mutable caller-owned data.
            raw = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
            if len(raw.encode('utf-8')) > 2_000_000:
                raise ValueError('답변 원본이 너무 큽니다.')
            cleaned = _redact(json.loads(raw))
            serialized = json.dumps(cleaned, ensure_ascii=False, allow_nan=False)
        except (TypeError, OverflowError, RecursionError):
            raise ValueError('답변 원본을 저장 가능한 형식으로 확인해 주세요.') from None
        answer_id = str(uuid.uuid4())
        with self._lock:
            self._answers[answer_id] = serialized
            while len(self._answers) > self.max_answers:
                self._answers.popitem(last=False)
        return answer_id

    def get_answer(self, answer_id):
        """Return a copy; saved corrections remain available after a restart."""
        _validate_answer_id(answer_id)
        with self._lock:
            serialized = self._answers.get(answer_id)
        if serialized is None:
            with self._connect() as conn:
                row = conn.execute('SELECT snapshot_json FROM feedback WHERE answer_id=?', (answer_id,)).fetchone()
            if row is not None:
                serialized = row['snapshot_json']
        if serialized is None:
            raise LookupError('답변 원본을 찾을 수 없습니다. 같은 질문을 다시 분석한 뒤 수정해 주세요.')
        return _redact(json.loads(serialized))

    @staticmethod
    def _record(row):
        return _redact({
            'schema_version': 2,
            'id': row['id'],
            'answer_id': row['answer_id'],
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
            'saved_at': row['updated_at'],
            'category': row['category'],
            'corrected_answer': row['corrected_answer'],
            'reason': row['reason'],
            'review_status': row['review_status'],
            'reviewed_at': row['reviewed_at'],
            'approved_fact_ids': json.loads(row['approved_fact_ids']),
            'approved_mode': row['approved_mode'],
            'training_status': 'not_trained',
            'snapshot': json.loads(row['snapshot_json']),
        })

    def save_feedback(self, answer_id, corrected_answer, reason='', category='other'):
        """Create/update one correction per server-owned answer snapshot.

        Snapshot and original creation time never change when a correction is
        edited. Saving a correction is not permission to train a model on it.
        """
        _validate_answer_id(answer_id)
        if not isinstance(corrected_answer, str) or not corrected_answer.strip() or len(corrected_answer) > 12_000:
            raise ValueError('수정 답변은 1~12,000자로 입력해 주세요.')
        if not isinstance(reason, str) or len(reason) > 2_000:
            raise ValueError('수정 이유는 2,000자 이하로 입력해 주세요.')
        if not isinstance(category, str) or category not in CATEGORIES:
            raise ValueError('수정 유형을 확인해 주세요.')
        corrected_answer = _redact(corrected_answer.strip())
        reason = _redact(reason.strip())
        timestamp = _now()
        with self._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            existing = conn.execute('SELECT * FROM feedback WHERE answer_id=?', (answer_id,)).fetchone()
            if existing is None:
                with self._lock:
                    snapshot_json = self._answers.get(answer_id)
                if snapshot_json is None:
                    raise LookupError('답변 원본을 찾을 수 없습니다. 같은 질문을 다시 분석한 뒤 수정해 주세요.')
                conn.execute('''INSERT INTO feedback
                    (id, answer_id, snapshot_json, corrected_answer, reason, category, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                    (str(uuid.uuid4()), answer_id, snapshot_json, corrected_answer, reason, category, timestamp, timestamp))
            else:
                changed = (existing['corrected_answer'], existing['reason'], existing['category']) != (
                    corrected_answer, reason, category)
                if changed:
                    # A review applies to exactly the content that was reviewed.
                    conn.execute('''UPDATE feedback SET corrected_answer=?, reason=?, category=?, updated_at=?,
                        review_status='unreviewed', reviewed_at=NULL, approved_fact_ids='[]', approved_mode=NULL
                        WHERE answer_id=?''', (corrected_answer, reason, category, timestamp, answer_id))
                else:
                    conn.execute('UPDATE feedback SET updated_at=? WHERE answer_id=?', (timestamp, answer_id))
            row = conn.execute('SELECT * FROM feedback WHERE answer_id=?', (answer_id,)).fetchone()
        return self._record(row)

    def list_feedback(self, limit=50, offset=0, review_status=None):
        if (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100
                or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0):
            raise ValueError('기록 조회 범위를 확인해 주세요.')
        if review_status is not None and (not isinstance(review_status, str) or review_status not in REVIEW_STATUSES):
            raise ValueError('검토 상태를 확인해 주세요.')
        where = ' WHERE review_status=?' if review_status is not None else ''
        params = (review_status,) if review_status is not None else ()
        with self._connect() as conn:
            rows = conn.execute('SELECT * FROM feedback' + where + ' ORDER BY updated_at DESC, id LIMIT ? OFFSET ?',
                                params + (limit, offset)).fetchall()
            total = conn.execute('SELECT COUNT(*) FROM feedback' + where, params).fetchone()[0]
        return {'items': [self._record(row) for row in rows], 'total': total}

    def approved_count(self):
        with self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM feedback WHERE review_status='approved'").fetchone()[0]

    @staticmethod
    def _validate_review_selection(snapshot, fact_ids, mode):
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError('승인할 답변 유형을 확인해 주세요.')
        catalog = snapshot.get('fact_catalog', {})
        if not isinstance(catalog, dict):
            raise ValueError('원래 답변의 근거 목록을 확인할 수 없습니다.')
        if (not isinstance(fact_ids, list) or len(fact_ids) > 8
                or any(not isinstance(key, str) or key not in catalog for key in fact_ids)):
            raise ValueError('원래 답변의 근거 목록에서 최대 8개를 선택해 주세요.')
        if len(set(fact_ids)) != len(fact_ids):
            raise ValueError('같은 근거를 중복 선택할 수 없습니다.')
        if mode in {'analysis', 'concept'} and not fact_ids:
            raise ValueError('분석·개념 답변은 근거를 하나 이상 선택해 주세요.')
        if mode == 'concept' and any(not key.startswith('concept:') for key in fact_ids):
            raise ValueError('개념 답변에는 개념 설명 근거만 선택해 주세요.')
        if mode == 'analysis' and any(key.startswith('concept:') for key in fact_ids):
            raise ValueError('분석 답변에는 개념 설명 이외의 근거를 선택해 주세요.')

    def review_feedback(self, record_id, status, preferred_fact_ids=None, mode=None):
        """Approve only reviewed selectors, or immediately revoke their use.

        The prose correction stays a review aid. It never becomes a generated
        response or a system instruction. A caller must explicitly request
        approval; neither saving nor exporting a correction approves it.
        """
        try:
            _validate_answer_id(record_id)
        except ValueError:
            raise ValueError('수정 기록 ID를 확인해 주세요.') from None
        if not isinstance(status, str) or status not in REVIEW_STATUSES:
            raise ValueError('검토 상태를 확인해 주세요.')
        timestamp = _now()
        with self._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM feedback WHERE id=?', (record_id,)).fetchone()
            if row is None:
                raise LookupError('수정 기록을 찾을 수 없습니다.')
            if status == 'approved':
                snapshot = _redact(json.loads(row['snapshot_json']))
                if 'document_analysis' in snapshot:
                    raise ValueError('공시 본문 해석의 수정은 저장·내보내기로 검토할 수 있습니다. 본문 문단은 다른 답변에 자동 재사용하지 않습니다.')
                original_selection = snapshot.get('selection', {})
                if not isinstance(original_selection, dict):
                    original_selection = {}
                if mode is None:
                    mode = original_selection.get('mode')
                if preferred_fact_ids is None:
                    preferred_fact_ids = original_selection.get('fact_ids', snapshot.get('selected_fact_ids', []))
                self._validate_review_selection(snapshot, preferred_fact_ids, mode)
                fact_ids = list(preferred_fact_ids)
            else:
                fact_ids, mode = [], None
            conn.execute('''UPDATE feedback SET review_status=?, reviewed_at=?,
                approved_fact_ids=?, approved_mode=?, updated_at=? WHERE id=?''',
                (status, timestamp if status != 'unreviewed' else None,
                 json.dumps(fact_ids, ensure_ascii=False), mode, timestamp, record_id))
            result = conn.execute('SELECT * FROM feedback WHERE id=?', (record_id,)).fetchone()
        return self._record(result)

    def find_approved(self, question, symbols, facts, limit=3, request_context=None):
        """Return minimal selectors for the same question and company scope.

        Fact text is always supplied by the *current* request. Reusing a reviewed
        ID such as financial_revenue selects today's fetched revenue fact; it
        does not reuse an old amount. No fuzzy matching, arbitrary ID remapping,
        filing-position reuse, old sources, prose corrections or instructions
        cross this boundary. The caller should apply the newest match (limit=1)
        when it needs one deterministic selection.
        """
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise ValueError('매칭할 질문을 확인해 주세요.')
        requested_scope = _symbol_scope(symbols)
        if requested_scope is None:
            raise ValueError('매칭할 종목 목록을 확인해 주세요.')
        if not isinstance(facts, dict) or any(not isinstance(key, str) for key in facts):
            raise ValueError('현재 근거 목록을 확인해 주세요.')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10:
            raise ValueError('매칭 기록 수는 1~10개로 입력해 주세요.')
        requested_options = _request_options(request_context)
        if requested_options is None:
            raise ValueError('명시적으로 지정한 조회 조건을 확인해 주세요.')
        normalized = _normalized_question(question)
        # Redacted private material must not cause two different questions to
        # collapse into the same match, nor be sent back to a model as an example.
        if not normalized or _redact(question) != question or REDACTED.casefold() in normalized:
            return []
        matches = []
        with self._connect() as conn:
            rows = conn.execute("""SELECT id, snapshot_json, approved_fact_ids, approved_mode, reviewed_at
                FROM feedback WHERE review_status='approved' ORDER BY reviewed_at DESC, id""")
            for row in rows:
                try:
                    snapshot = _redact(json.loads(row['snapshot_json']))
                    old_question = snapshot.get('question')
                    if (_symbol_scope(snapshot.get('symbols')) != requested_scope
                            or _request_options(snapshot.get('request_context')) != requested_options
                            or _normalized_question(old_question) != normalized):
                        continue
                    approved = json.loads(row['approved_fact_ids'])
                    mode = row['approved_mode']
                    self._validate_review_selection(snapshot, approved, mode)
                except (ValueError, TypeError, AttributeError):
                    # Malformed legacy or externally edited records are not
                    # trusted instructions, even if their status says approved.
                    continue
                current_ids = [key for key in approved if key in facts and _reusable_fact_id(key, requested_scope)]
                if mode in {'analysis', 'concept'} and not current_ids:
                    continue
                matches.append({
                    'id': row['id'], 'question': old_question, 'mode': mode,
                    'fact_ids': current_ids, 'reviewed_at': row['reviewed_at'],
                    'match_reason': '동일 질문·동일 종목 범위의 승인 기록이며 현재 조회된 근거만 적용합니다.',
                })
                if len(matches) >= limit:
                    break
        return matches

    def export_jsonl(self):
        """Export correction records, not an automatically approved training set."""
        with self._connect() as conn:
            rows = conn.execute('SELECT * FROM feedback ORDER BY created_at, id').fetchall()
        # Redact again at the export boundary as defense in depth for old records.
        return ''.join(json.dumps(_redact(self._record(row)), ensure_ascii=False, allow_nan=False) + '\n'
                       for row in rows)
