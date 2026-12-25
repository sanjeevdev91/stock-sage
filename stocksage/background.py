"""Small shared thread pool for ad-hoc background work (enrichment, analyses)."""

from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor

log = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="bg")


def submit(fn, *args, **kwargs) -> Future:
    def run():
        try:
            return fn(*args, **kwargs)
        except Exception:
            log.exception("Background task %s failed", getattr(fn, "__name__", fn))
    return _pool.submit(run)
