"""
pytest.py — Minimal pytest shim for running tests without installing pytest.

Provides only what the QuantumTrade test suite actually uses:
  - pytest.raises(ExcType, match=...)
  - pytest.fail(message)
  - pytest.fixture (decorator, no-op)
  - pytest.LogCaptureFixture (type annotation only)

This file lives at the project root so Python finds it when tests do
`import pytest`. The real pytest would be preferred if installed.
"""

import contextlib
import re
import sys
import unittest


# ─── Core test utilities ──────────────────────────────────────────────────────

class RaisesContext:
    """Context manager implementing pytest.raises(ExcType, match=...)."""

    def __init__(self, expected_exception, match=None):
        self.expected_exception = expected_exception
        self.match = match
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            raise AssertionError(
                f"Expected {self.expected_exception.__name__} to be raised, but nothing was."
            )
        if not issubclass(exc_type, self.expected_exception):
            # Let unexpected exceptions propagate
            return False
        self.value = exc_val
        if self.match is not None:
            msg = str(exc_val)
            if not re.search(self.match, msg):
                raise AssertionError(
                    f"Exception message {msg!r} does not match pattern {self.match!r}"
                )
        return True  # suppress the expected exception


def raises(expected_exception, match=None):
    """Drop-in for pytest.raises(ExcType, match='...')."""
    return RaisesContext(expected_exception, match=match)


def fail(msg=""):
    """Drop-in for pytest.fail(msg)."""
    raise AssertionError(msg)


# ─── Fixture decorator (no-op — tests using fixtures won't receive args) ─────

def fixture(func=None, *, scope="function", autouse=False, params=None, name=None):
    """No-op @pytest.fixture decorator."""
    if func is None:
        # Called with arguments: @pytest.fixture(scope=...)
        def decorator(f):
            return f
        return decorator
    return func


# ─── Type stubs for annotations ──────────────────────────────────────────────

class LogCaptureFixture:
    """Stub for pytest.LogCaptureFixture type annotation."""
    records = []
    text = ""


# ─── Mark (for completeness — not used in this suite) ────────────────────────

class _MarkDecorator:
    def __getattr__(self, name):
        def decorator(*args, **kwargs):
            def wrapper(func):
                return func
            return wrapper
        return decorator

mark = _MarkDecorator()


# ─── Minimal test runner (used by run_tests.py) ────────────────────────────────

def _run_tests(test_dirs=None, pattern="test_*.py", verbosity=1):
    """Run all discovered tests using unittest."""
    import os

    if test_dirs is None:
        test_dirs = ["tests"]

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    for test_dir in test_dirs:
        if os.path.isdir(test_dir):
            discovered = loader.discover(test_dir, pattern=pattern)
            suite.addTests(discovered)

    runner = unittest.TextTestRunner(verbosity=verbosity, stream=sys.stdout)
    result = runner.run(suite)
    return result
