"""Lightweight tracing.

A tiny dependency-free console tracer so agent collaboration is always observable
(Reliability/Safety + presentation value). The `span()` context manager mirrors the
OpenTelemetry span shape (name + attributes + duration), so it can be swapped for the
OTel SDK without touching call sites. Enable console output with LEARN_AGENT_TRACE=1.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager

_TRACE_ON = os.getenv("LEARN_AGENT_TRACE", "1") not in ("0", "false", "False", "")
_depth = 0


@contextmanager
def span(name: str, **attrs):
    """Record a unit of agent work. Prints an indented, timed span when tracing is on."""
    global _depth
    indent = "  " * _depth
    if _TRACE_ON:
        attr_str = " ".join(f"{k}={v}" for k, v in attrs.items())
        print(f"{indent}→ [span] {name} {attr_str}".rstrip())
    _depth += 1
    start = time.perf_counter()
    try:
        yield
    finally:
        _depth -= 1
        if _TRACE_ON:
            ms = (time.perf_counter() - start) * 1000
            print(f"{indent}← [span] {name} ({ms:.0f} ms)")
