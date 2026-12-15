"""Command line for the UI fuzzer. Run from python/:

    python -m tools.ui_fuzz --minutes 10
    python -m tools.ui_fuzz --runs 5000 --seed 7 --corpus /tmp/ui_corpus.jsonl

Findings go to --out as .pfs key scripts. Replay one in the real app:

    cp <finding>.pfs scripts/
    python -m PiFinder.main -fh --camera debug --keyboard local -x \\
        --script <finding name without .pfs>
"""

import argparse
import logging
import sys
from pathlib import Path

from tools.ui_fuzz.coverage import LineCoverage
from tools.ui_fuzz.fuzzer import Fuzzer, write_findings
from tools.ui_fuzz.harness import UIHarness


def main() -> int:
    parser = argparse.ArgumentParser(description="Coverage-guided PiFinder UI fuzzer")
    parser.add_argument("--minutes", type=float, help="stop after this many minutes")
    parser.add_argument("--runs", type=int, help="stop after this many runs")
    parser.add_argument("--seed", type=int, default=0, help="random seed")
    parser.add_argument(
        "--corpus", type=Path, help="load the corpus from, and save it to, this file"
    )
    parser.add_argument(
        "--out", type=Path, default=Path("fuzz_findings"), help="folder for findings"
    )
    parser.add_argument(
        "--step-timeout", type=float, default=10.0, help="seconds per key before a hang"
    )
    parser.add_argument(
        "--slow-ms",
        type=float,
        help="report a key that takes longer than this many milliseconds",
    )
    parser.add_argument(
        "--no-escape-check",
        action="store_true",
        help="do not check that LEFT returns to the top menu",
    )
    args = parser.parse_args()
    if args.minutes is None and args.runs is None:
        args.minutes = 5.0

    # The UI logs much at INFO and WARNING; the fuzzer only needs errors,
    # and it collects them itself, so no handler prints them.
    logging.disable(logging.WARNING)
    logging.getLogger().setLevel(logging.ERROR)

    with (
        UIHarness(
            step_timeout=args.step_timeout,
            check_escape=not args.no_escape_check,
            slow_step=None if args.slow_ms is None else args.slow_ms / 1000,
        ) as harness,
        LineCoverage("/PiFinder/") as coverage,
    ):
        fuzzer = Fuzzer(harness, seed=args.seed, new_lines=coverage.take_new)
        if args.corpus is not None and args.corpus.exists():
            print(f"loaded {fuzzer.load_corpus(args.corpus)} corpus cases")
        try:
            stats = fuzzer.fuzz(
                seconds=None if args.minutes is None else args.minutes * 60,
                max_executions=args.runs,
            )
        except KeyboardInterrupt:
            print("stopped")
            stats = fuzzer.stats
        print(stats.summary())
        if args.corpus is not None:
            fuzzer.save_corpus(args.corpus)
            print(f"saved {len(fuzzer.corpus)} corpus cases to {args.corpus}")
        for path in write_findings(fuzzer.findings, args.out):
            print(f"finding: {path}")
    return 1 if fuzzer.findings else 0


if __name__ == "__main__":
    sys.exit(main())
