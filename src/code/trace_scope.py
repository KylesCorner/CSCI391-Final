"""Context-local trace correlation, inherited by asyncio.run and reset on exit."""
from contextvars import ContextVar
from contextlib import contextmanager

_fields = ContextVar('encore_trace_fields', default=None)


def trace_fields():
    return dict(_fields.get() or {})


@contextmanager
def trace_scope(**fields):
    token = _fields.set({**trace_fields(), **fields})
    try:
        yield
    finally:
        _fields.reset(token)
