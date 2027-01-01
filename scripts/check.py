"""Every check of the Python core in one command: ruff, mypy and the tests.

    python scripts/check.py            everything
    python scripts/check.py --tests    only the tests

The tests are split by class and run in parallel, so a full run takes about a minute.
"""

import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


PORTION = 4  # tests in one process


def portions():
    """The tests of each class in portions, so that a long class does not hold up the run."""
    classes = {}

    def walk(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                walk(item)
            else:
                classes.setdefault(item.id().rpartition(".")[0], []).append(item.id())

    walk(unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT)))
    jobs = {}
    for name, tests in sorted(classes.items(), key=lambda pair: -len(pair[1])):
        for start in range(0, len(tests), PORTION):
            jobs["%s #%d" % (name, start // PORTION + 1)] = tests[start : start + PORTION]
    return jobs


def tool(name):
    """A program from PATH or a module of the same Python."""
    found = shutil.which(name)
    return [found] if found else [sys.executable, "-m", name]


def run(command):
    result = subprocess.run(command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return result.returncode, result.stdout.decode("utf-8", errors="replace")


def main():
    started = time.monotonic()
    # Without a console Windows picks an old code page, which has no letters for some of the output.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(ROOT))
    jobs = {}
    workers = int(os.environ.get("VIBE_TEST_JOBS") or max(2, (os.cpu_count() or 2)))
    with ThreadPoolExecutor(workers) as pool:
        if "--tests" not in sys.argv:
            jobs["ruff"] = pool.submit(run, tool("ruff") + ["check", "."])
            jobs["mypy"] = pool.submit(run, tool("mypy"))
        for name, tests in portions().items():
            jobs[name] = pool.submit(run, [sys.executable, "-m", "unittest", *tests])
        results = {name: job.result() for name, job in jobs.items()}
    total = skipped = 0
    failed = []
    for name, (code, output) in results.items():
        match = re.search(r"^Ran (\d+) tests? in", output, re.MULTILINE)
        if match:
            total += int(match.group(1))
            skip = re.search(r"skipped=(\d+)", output)
            skipped += int(skip.group(1)) if skip else 0
        if code != 0:
            failed.append(name)
            print("── %s\n%s" % (name, output))
    print("tests: %d, skipped: %d, failed portions: %d, %.0f s" % (total, skipped, len(failed), time.monotonic() - started))
    if "ruff" in results:
        states = ["%s: %s" % (name, "FAILED" if results[name][0] else "ok") for name in ("ruff", "mypy")]
        print(", ".join(states))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
