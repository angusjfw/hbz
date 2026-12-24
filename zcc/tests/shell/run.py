#!/usr/bin/env python3
"""Runs the shell tests side by side: each has its own tmux server and home.

    run.py [-j JOBS] [FILTER ...]     FILTER matches part of a test's name
"""

import argparse
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def each(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from each(t)
        else:
            yield t


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-j", "--jobs", type=int, default=6)
    ap.add_argument("filters", nargs="*")
    args = ap.parse_args()
    tests = [t for t in each(unittest.defaultTestLoader.discover(str(HERE)))
             if not args.filters or any(f in t.id() for f in args.filters)]

    def run(test):
        result = unittest.TestResult()
        test.run(result)
        return test, result

    start = time.time()
    bad = skipped = 0
    with ThreadPoolExecutor(args.jobs) as pool:
        for test, result in pool.map(run, tests):
            skipped += len(result.skipped)
            for kind, problems in (("FAIL", result.failures), ("ERROR", result.errors)):
                for t, trace in problems:
                    bad += 1
                    print(f"{kind} {t.id()}\n{trace}")
            for _, reason in result.skipped[:1]:
                print(f"SKIP {test.id()}: {reason}")
    print(f"{len(tests)} tests, {bad} failed, {skipped} skipped, {time.time() - start:.1f}s")
    sys.exit(bool(bad) or not tests)


main()
