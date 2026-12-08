"""Shared deadline for the synchronous, allowlisted retrieval phase."""
from contextvars import ContextVar
from contextlib import contextmanager
import time

_deadline = ContextVar('research_deadline', default=None)

@contextmanager
def budget(seconds):
    deadline = time.monotonic()+seconds
    existing = _deadline.get()
    token = _deadline.set(min(existing,deadline) if existing else deadline)
    try:
        yield
    finally:
        _deadline.reset(token)

def timeout(default):
    deadline=_deadline.get()
    if deadline is None: return default
    left=deadline-time.monotonic()
    if left<=0: raise TimeoutError('자료 조회 시간 한도에 도달했습니다.')
    return min(default,left)
