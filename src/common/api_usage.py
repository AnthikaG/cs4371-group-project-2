"""Count outbound API attempts within one assistant request."""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar


_active_counts = ContextVar("safestay_api_counts", default=None)


@contextmanager
def count_api_calls():
    counts = Counter()
    token = _active_counts.set(counts)
    try:
        yield counts
    finally:
        _active_counts.reset(token)


def record_api_call(provider):
    counts = _active_counts.get()
    if counts is not None:
        counts[provider] += 1
