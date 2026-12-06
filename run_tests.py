"""
run_tests.py — Run the full test suite without pytest installed.

Discovers and runs pytest-style test classes (class TestFoo: / def test_bar:)
that don't inherit from unittest.TestCase.

Usage:
    python run_tests.py                    # run all tests
    python run_tests.py -v                 # verbose (show each test name)
    python run_tests.py tests/core/wallet  # run specific directory
    python run_tests.py -k wallet          # filter by keyword
    python run_tests.py --failfast         # stop on first failure
"""

import argparse
import glob
import importlib.util
import inspect
import os
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# Ensure project root is on path
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))


# ─── Result tracking ──────────────────────────────────────────────────────────

@dataclass
class TestResult:
    name: str
    passed: bool
    error: str = ""
    duration_ms: float = 0.0


@dataclass
class RunSummary:
    results: list[TestResult] = field(default_factory=list)

    @property
    def passed(self):   return [r for r in self.results if r.passed]
    @property
    def failed(self):   return [r for r in self.results if not r.passed]
    @property
    def total(self):    return len(self.results)
    @property
    def ok(self):       return len(self.failed) == 0


# ─── Discovery ────────────────────────────────────────────────────────────────

def discover_test_files(paths: list[str]) -> list[Path]:
    """Find all test_*.py files under the given paths."""
    files = []
    for path in paths:
        p = Path(path)
        if p.is_file() and p.name.startswith("test_"):
            files.append(p)
        elif p.is_dir():
            files.extend(sorted(p.rglob("test_*.py")))
    return [f for f in files if "__pycache__" not in str(f)]


def load_module(filepath: Path):
    """Load a Python file as a module."""
    # Convert path to module name (relative to ROOT)
    try:
        rel = filepath.relative_to(ROOT)
    except ValueError:
        rel = filepath

    module_name = str(rel).replace(os.sep, ".").removesuffix(".py")

    spec = importlib.util.spec_from_file_location(module_name, filepath)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def collect_tests(module, keyword: str | None = None) -> list[tuple[str, Callable]]:
    """
    Collect all test functions from a module.
    Handles both:
      - Top-level def test_foo(): ...
      - class TestFoo: / def test_bar(self): ...
    """
    tests = []
    module_name = module.__name__

    for name, obj in inspect.getmembers(module):
        if name.startswith("Test") and inspect.isclass(obj):
            # pytest-style test class
            instance = obj()
            for method_name, method in inspect.getmembers(instance, predicate=inspect.ismethod):
                if method_name.startswith("test_"):
                    full_name = f"{module_name}::{name}::{method_name}"
                    if keyword is None or keyword.lower() in full_name.lower():
                        tests.append((full_name, method))

        elif name.startswith("test_") and callable(obj):
            # Top-level test function
            full_name = f"{module_name}::{name}"
            if keyword is None or keyword.lower() in full_name.lower():
                tests.append((full_name, obj))

    return tests


# ─── Runner ───────────────────────────────────────────────────────────────────

def run_test(name: str, func: Callable) -> TestResult:
    """Run a single test function and return its result."""
    start = time.monotonic()
    try:
        func()
        duration = (time.monotonic() - start) * 1000
        return TestResult(name=name, passed=True, duration_ms=duration)
    except AssertionError as e:
        duration = (time.monotonic() - start) * 1000
        return TestResult(name=name, passed=False, error=str(e), duration_ms=duration)
    except Exception as e:
        duration = (time.monotonic() - start) * 1000
        tb = traceback.format_exc()
        return TestResult(name=name, passed=False,
                          error=f"{type(e).__name__}: {e}\n{tb}", duration_ms=duration)


def run_all(
    paths: list[str],
    keyword: str | None = None,
    verbose: bool = False,
    failfast: bool = False,
) -> RunSummary:
    summary = RunSummary()

    test_files = discover_test_files(paths)

    if not test_files:
        print(f"No test files found in: {paths}")
        return summary

    for filepath in test_files:
        try:
            module = load_module(filepath)
        except ModuleNotFoundError as e:
            rel = filepath.relative_to(ROOT) if filepath.is_relative_to(ROOT) else filepath
            if e.name == "click":
                print(f"\n  ⚠️  SKIPPED {rel}: Optional dependency '{e.name}' is not installed.")
                continue
            print(f"\n  ⚠️  IMPORT ERROR in {rel}: {e}")
            result = TestResult(
                name=str(rel),
                passed=False,
                error=f"ImportError: {e}\n{traceback.format_exc()}",
            )
            summary.results.append(result)
            if failfast:
                return summary
            continue
        except Exception as e:
            rel = filepath.relative_to(ROOT) if filepath.is_relative_to(ROOT) else filepath
            print(f"\n  ⚠️  IMPORT ERROR in {rel}: {e}")
            result = TestResult(
                name=str(rel),
                passed=False,
                error=f"ImportError: {e}\n{traceback.format_exc()}",
            )
            summary.results.append(result)
            if failfast:
                return summary
            continue

        # Collect tests
        tests = collect_tests(module, keyword=keyword)

        if not tests and verbose:
            rel = filepath.relative_to(ROOT) if filepath.is_relative_to(ROOT) else filepath
            print(f"  (no tests in {rel})")
            continue

        # Run each test
        for name, func in tests:
            result = run_test(name, func)
            summary.results.append(result)

            if verbose:
                icon = "✅" if result.passed else "❌"
                duration = f"({result.duration_ms:.1f}ms)"
                # Show just the last two parts of the name for readability
                short = "::".join(name.split("::")[-2:])
                print(f"  {icon} {short} {duration}")
                if not result.passed and result.error:
                    for line in result.error.strip().splitlines()[:5]:
                        print(f"     {line}")
            else:
                # Compact mode: . for pass, F for fail
                print("." if result.passed else "F", end="", flush=True)

            if failfast and not result.passed:
                if not verbose:
                    print()
                return summary

    if not verbose:
        print()  # newline after dots

    return summary


# ─── Output ───────────────────────────────────────────────────────────────────

def print_summary(summary: RunSummary, elapsed: float) -> None:
    sep = "─" * 60

    print(f"\n{sep}")

    if summary.failed:
        print(f"\n  FAILURES ({len(summary.failed)}):\n")
        for result in summary.failed:
            # Shorten the name for display
            parts = result.name.split("::")
            short_name = "::".join(parts[-2:]) if len(parts) >= 2 else result.name
            print(f"  ❌ {short_name}")
            if result.error:
                for line in result.error.strip().splitlines()[:8]:
                    print(f"     {line}")
            print()

    n_pass = len(summary.passed)
    n_fail = len(summary.failed)
    total  = summary.total

    if summary.ok:
        verdict = f"✅  {n_pass} tests passed"
    else:
        verdict = f"❌  {n_fail} failed, {n_pass} passed"

    print(f"\n  {verdict}  ({total} total, {elapsed:.2f}s)")
    print(f"{sep}\n")


# ─── Entry point ──────────────────────────────────────────────────────────────

def main():
    # Windows consoles/pipes may use cp1252 — make output encoding-safe so
    # emoji status characters never crash the runner (UnicodeEncodeError).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="QuantumTrade test runner")
    parser.add_argument("paths", nargs="*", default=["tests"],
                        help="Test paths (files or directories)")
    parser.add_argument("-v", "--verbose",  action="store_true")
    parser.add_argument("-k", "--keyword",  type=str, default=None,
                        help="Only run tests whose name contains KEYWORD")
    parser.add_argument("--failfast",       action="store_true",
                        help="Stop on first failure")
    parser.add_argument("--fast",           action="store_true",
                        help="Fast run (skip slow integration tests)")
    parser.add_argument("--offline",        action="store_true",
                        help="Block non-loopback DNS and TCP access before importing tests")
    args = parser.parse_args()

    if args.offline:
        from tests.support.offline_network_guard import install_offline_network_guard
        install_offline_network_guard()
        print("  Offline network guard: non-loopback DNS/TCP blocked")

    print(f"\n{'=' * 60}")
    print(f"  QuantumTrade Test Suite")
    print(f"{'=' * 60}")

    start = time.monotonic()
    summary = run_all(
        paths=args.paths,
        keyword=args.keyword,
        verbose=args.verbose,
        failfast=args.failfast,
    )
    elapsed = time.monotonic() - start

    print_summary(summary, elapsed)
    sys.exit(0 if summary.ok else 1)


if __name__ == "__main__":
    main()
