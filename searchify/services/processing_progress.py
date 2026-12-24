"""Metadata-only, best-effort observation of real processing stages.

Observers do not receive source text, generated summaries or vectors. Context
scoping keeps simultaneous callers separate without changing processing APIs.
A display failure must never change a file's claim, persistence or outcome.
"""

from contextlib import contextmanager
from contextvars import ContextVar

_observer = ContextVar("searchify_processing_observer", default=None)


@contextmanager
def observe(callback):
    token = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(token)


def notify(stage, event="started"):
    callback = _observer.get()
    if callback:
        try:
            callback({"stage": stage, "event": event})
        except Exception:  # noqa: BLE001,S110 - UI cannot affect persistence.
            pass
