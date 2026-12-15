"""The fuzz loop: seeds from the menu tree, mutation, feedback, shrinking.

A test case is a list of key names and a start state (cold: no GPS and no
solve; warm: a GPS fix and a fresh camera solve). The fuzzer keeps a test
case in its corpus when it reaches a code line or a UI state that no case
reached before, and makes new cases by mutating corpus cases.
"""

import hashlib
import json
import random
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol

from tools.ui_fuzz.harness import DIGITS, KEYS, Failure, RunResult

# How often each key is drawn. Navigation keys come most often; the digits
# share a small weight, as in the old random key scripts.
KEY_WEIGHTS = {
    "LEFT": 12,
    "UP": 15,
    "DOWN": 15,
    "RIGHT": 15,
    "SQUARE": 8,
    "PLUS": 6,
    "MINUS": 6,
    **{digit: 1.5 for digit in DIGITS},
    "LNG_LEFT": 2,
    "LNG_UP": 1,
    "LNG_DOWN": 1,
    "LNG_RIGHT": 3,
    "LNG_SQUARE": 4,
    "POWER_BTN": 1,
}
assert set(KEY_WEIGHTS) == set(KEYS)

MAX_CASE_KEYS = 300
# How deep the menu walk that makes the seeds goes.
SEED_MENU_DEPTH = 6
SEED_LIMIT = 600
# Opens each option of a screen's marking menu (UP is help).
MARKING_MENU_PATHS = [
    ["LNG_SQUARE", direction] for direction in ("LEFT", "RIGHT", "DOWN")
]
# Valid values for the entry screens, which move to the next box when one
# is full: a dictionary of key phrases, as AFL uses for its inputs. The walk
# types each phrase on each entry screen; a mutation inserts them anywhere.
ENTRY_PHRASES = [
    ["1", "2", "3", "4", "5", "6", "RIGHT"],  # time 12:34:56, 2-digit boxes
    ["2", "0", "2", "5", "0", "6", "1", "5", "RIGHT"],  # date 2025-06-15
    ["4", "5", "3", "0", "1", "5", "RIGHT"],  # latitude 45 30 15
    ["0", "0", "4", "3", "0", "1", "5", "RIGHT"],  # longitude 004 30 15
    ["0", "0", "1", "0", "0", "RIGHT"],  # altitude 100 m
]
# A warm start fills the date and location boxes (2024-01-01, 34.05,
# -118.24, 100 m), and a full box takes no digit. So: accept the values as
# they are, or delete all boxes first (MINUS in an empty box goes one box
# back) and then type.
ENTRY_PHRASES += [
    ["RIGHT", "RIGHT", "RIGHT"],
    ["MINUS"] * 11 + ENTRY_PHRASES[1],  # date: 4 + 2 + 2 digits
    ["MINUS"] * 6 + ENTRY_PHRASES[2],  # latitude: 2 + 2 digits
    ["MINUS"] * 7 + ENTRY_PHRASES[3],  # longitude: 3 + 2 digits
    ["MINUS"] * 3 + ENTRY_PHRASES[4],  # altitude: 3 digits
]
# Key lists for one screen class. The SQM calibration takes one frame for
# each key press: SQUARE twice starts it, 22 presses take the 10 bias and
# 10 dark frames, "0" skips the sky frames, SQUARE closes the result.
SCREEN_PHRASES = {
    "UISQMCalibration": [
        ["SQUARE", "SQUARE", *["UP"] * 22, "0", "UP", "UP", "SQUARE"],
    ],
}
PHRASES = ENTRY_PHRASES + [p for group in SCREEN_PHRASES.values() for p in group]
# Pressed on each screen the walk finds, as tests/test_ui_modules.py does:
# every digit, then the other keys, SQUARE once per display mode, LEFT last.
SCREEN_SWEEP = [
    *DIGITS,
    "PLUS",
    "MINUS",
    "UP",
    "DOWN",
    "SQUARE",
    "SQUARE",
    "SQUARE",
    "RIGHT",
    "LEFT",
]
# A second order for the screens that "0" closes (daytime align, SQM
# calibration): SQUARE starts the screen's action, "0" comes last.
SQUARE_FIRST_SWEEP = [
    "SQUARE",
    *DIGITS[1:],
    "PLUS",
    "MINUS",
    "UP",
    "DOWN",
    "RIGHT",
    "SQUARE",
    "SQUARE",
    "0",
]


@dataclass
class TestCase:
    __test__ = False  # not a pytest test class

    keys: list[str]
    warm: bool = False

    def key(self) -> tuple[bool, tuple[str, ...]]:
        return (self.warm, tuple(self.keys))


@dataclass
class Finding:
    failure: Failure
    case: TestCase  # the shortest case found that fails this way
    original_length: int

    @property
    def signature(self) -> str:
        return self.failure.signature


@dataclass
class FuzzStats:
    executions: int = 0
    corpus: int = 0
    lines: int = 0
    states: int = 0
    findings: int = 0
    seconds: float = 0.0
    history: list[tuple[float, int, int]] = field(default_factory=list)

    def summary(self) -> str:
        rate = self.executions / self.seconds if self.seconds else 0.0
        return (
            f"{self.executions} runs in {self.seconds:.0f}s ({rate:.0f}/s), "
            f"corpus {self.corpus}, lines {self.lines}, UI states {self.states}, "
            f"findings {self.findings}"
        )


class Target(Protocol):
    """What the fuzzer runs cases on. UIHarness is the real one."""

    def run(
        self, keys: list[str], warm: bool, force_escape_check: bool = False
    ) -> RunResult: ...


@dataclass
class _Entry:
    case: TestCase
    found: int  # new lines and states this case found when it was added
    picked: int = 0


class Fuzzer:
    """Coverage-guided fuzzing of a Target.

    ``new_lines`` returns how many code lines ran for the first time since
    its last call (LineCoverage.take_new). Without it, only UI states guide
    the search.
    """

    def __init__(
        self,
        target: Target,
        seed: int = 0,
        new_lines: Optional[Callable[[], int]] = None,
        log: Callable[[str], None] = lambda text: print(text, flush=True),
    ) -> None:
        self.target = target
        self.rng = random.Random(seed)
        self.new_lines = new_lines or (lambda: 0)
        self.log = log
        self.corpus: list[_Entry] = []
        self.seen_cases: set[tuple[bool, tuple[str, ...]]] = set()
        self.states: set[tuple[str, ...]] = set()
        self.findings: dict[str, Finding] = {}
        self.last_result = RunResult()
        self.stats = FuzzStats()
        self._keys = list(KEY_WEIGHTS)
        self._weights = list(KEY_WEIGHTS.values())

    # ------------------------------------------------------------ execution

    def execute(self, case: TestCase) -> int:
        """Runs a case. Adds it to the corpus when it finds something new and
        records a failure. Returns how much new it found."""
        self.stats.executions += 1
        self.seen_cases.add(case.key())
        result = self.target.run(case.keys, case.warm)
        self.last_result = result
        new_states = result.states - self.states
        self.states |= new_states
        new_lines = self.new_lines()
        self.stats.lines += new_lines
        found = new_lines + len(new_states)
        if result.failure is not None:
            self._record(case, result.failure)
            # Keep only the keys before the failure: the rest did not run.
            if result.failure.step >= 0:
                case = TestCase(case.keys[: result.failure.step], case.warm)
        if found:
            self.corpus.append(_Entry(case, found))
        return found

    def _record(self, case: TestCase, failure: Failure) -> None:
        if failure.signature in self.findings:
            known = self.findings[failure.signature]
            if len(case.keys) >= len(known.case.keys):
                return
        self.log(f"new failure: {failure.signature}: {failure.message}")
        small, small_failure = self.minimize(case, failure)
        self.findings[failure.signature] = Finding(
            small_failure, small, original_length=len(case.keys)
        )
        self.log(f"  shrunk {len(case.keys)} -> {len(small.keys)} keys")

    def _fails_same(self, case: TestCase, signature: str) -> Optional[Failure]:
        self.stats.executions += 1
        failure = self.target.run(
            case.keys, case.warm, force_escape_check=signature.startswith("stuck")
        ).failure
        if failure is not None and failure.signature == signature:
            return failure
        return None

    def minimize(
        self, case: TestCase, failure: Failure, budget: int = 400
    ) -> tuple[TestCase, Failure]:
        """Shrinks a failing case to fewer keys that fail the same way.

        Delta debugging: remove chunks, from half the case down to single
        keys, and keep each removal that still fails with the same
        signature. Then try the cold start state instead of warm.
        """
        signature = failure.signature
        keys = list(case.keys)
        if failure.step >= 0:
            keys = keys[: failure.step + 1]
        best = failure
        chunk = max(1, len(keys) // 2)
        while chunk >= 1 and budget > 0:
            start = 0
            removed = False
            while start < len(keys) and budget > 0:
                trial = keys[:start] + keys[start + chunk :]
                budget -= 1
                trial_failure = self._fails_same(TestCase(trial, case.warm), signature)
                if trial_failure is not None:
                    keys = trial
                    best = trial_failure
                    removed = True
                else:
                    start += chunk
            if not removed:
                chunk //= 2
        warm = case.warm
        if warm and budget > 0:
            cold_failure = self._fails_same(TestCase(keys, False), signature)
            if cold_failure is not None:
                warm, best = False, cold_failure
        return TestCase(keys, warm), best

    # ---------------------------------------------------------------- seeds

    def seed_from_menus(self, deadline: float = float("inf")) -> None:
        """Walks the menu tree and adds a case for each screen it opens.

        From each text menu, the walk opens every item (cursor moves, then
        RIGHT), on every screen it opens each marking menu option, and on an
        entry screen it types each ENTRY_PHRASES value, and on a screen with
        SCREEN_PHRASES it presses those. A case that opens a
        screen the walk has not reached before is a seed, and the walk goes
        on from it. A screen is new by its own name, not by the screens
        below it (the shutdown menu opens from every screen), and an open
        marking menu or help page is not a screen. Then
        each seed screen gets the keys of SCREEN_SWEEP and SQUARE_FIRST_SWEEP. The walk stops at
        ``deadline`` (time.monotonic()).
        """
        frontier = [TestCase([], warm) for warm in (False, True)]
        for case in frontier:
            self.execute(case)
        screens: list[TestCase] = []
        # (warm, screen name): a screen can act differently in each state.
        seen_screens: set[tuple[bool, str]] = set()
        for _depth in range(SEED_MENU_DEPTH):
            next_frontier = []
            for case in frontier:
                if time.monotonic() >= deadline or len(screens) >= SEED_LIMIT:
                    break
                result = self.target.run(case.keys, case.warm)
                if not result.end_state:
                    continue
                paths = result.menu_targets + MARKING_MENU_PATHS
                screen_class = result.end_state[-1].split(":")[0].split("/")[0]
                if screen_class.endswith("Entry"):
                    paths += ENTRY_PHRASES
                paths += SCREEN_PHRASES.get(screen_class, [])
                for path in paths:
                    if time.monotonic() >= deadline:
                        break
                    child = TestCase(case.keys + path, case.warm)
                    if child.key() in self.seen_cases:
                        continue
                    self.execute(child)
                    if not self.last_result.end_state:
                        continue
                    top = self.last_result.end_state[-1]
                    if (child.warm, top) not in seen_screens and top[0] != "<":
                        seen_screens.add((child.warm, top))
                        next_frontier.append(child)
                        screens.append(child)
            frontier = next_frontier
            if not frontier:
                break
        for case in screens:
            if time.monotonic() >= deadline:
                break
            self.execute(TestCase(case.keys + SCREEN_SWEEP, case.warm))
            self.execute(TestCase(case.keys + SQUARE_FIRST_SWEEP, case.warm))
        self.log(f"menu seeds: {len(screens)} screens, corpus {len(self.corpus)}")

    # ------------------------------------------------------------- mutation

    def _random_keys(self, count: int) -> list[str]:
        return self.rng.choices(self._keys, self._weights, k=count)

    def _pick(self) -> _Entry:
        """Picks a corpus case. Short cases and cases that found much come
        more often; a case that was picked often comes less often."""
        weights = [
            (1.0 + entry.found)
            / (1.0 + len(entry.case.keys) / 40)
            / (1 + entry.picked / 8)
            for entry in self.corpus
        ]
        entry = self.rng.choices(self.corpus, weights)[0]
        entry.picked += 1
        return entry

    def mutate(self, case: TestCase) -> TestCase:
        keys = list(case.keys)
        warm = case.warm
        rng = self.rng
        for _ in range(rng.choice((1, 1, 2, 3))):
            op = rng.randrange(9)
            if op == 0 or not keys:  # append keys
                keys += self._random_keys(rng.randint(1, 12))
            elif op == 1:  # insert keys
                at = rng.randrange(len(keys) + 1)
                keys[at:at] = self._random_keys(rng.randint(1, 6))
            elif op == 2:  # delete a chunk
                at = rng.randrange(len(keys))
                del keys[at : at + rng.randint(1, 8)]
            elif op == 3:  # replace a key
                keys[rng.randrange(len(keys))] = self._random_keys(1)[0]
            elif op == 4:  # repeat a chunk
                at = rng.randrange(len(keys))
                chunk = keys[at : at + rng.randint(1, 6)]
                keys[at:at] = chunk * rng.randint(1, 4)
            elif op == 5 and len(self.corpus) > 1:  # splice with another case
                other = rng.choice(self.corpus).case.keys
                keys = (
                    keys[: rng.randrange(len(keys) + 1)]
                    + other[rng.randrange(len(other) + 1) :]
                )
            elif op == 6:  # insert a phrase
                at = rng.randrange(len(keys) + 1)
                keys[at:at] = rng.choice(PHRASES)
            elif op == 7:  # press every key once, as the module sweep does
                keys += self.rng.sample(self._keys, len(self._keys))
            else:  # change the start state
                warm = not warm
        return TestCase(keys[:MAX_CASE_KEYS], warm)

    # ----------------------------------------------------------------- loop

    def fuzz(
        self,
        seconds: Optional[float] = None,
        max_executions: Optional[int] = None,
        report_every: float = 30.0,
    ) -> FuzzStats:
        """Runs the fuzz loop until the time or the run count is used up."""
        start = time.monotonic()
        if not self.corpus:
            self.seed_from_menus(
                deadline=start + seconds if seconds is not None else float("inf")
            )
        last_report = start
        while True:
            now = time.monotonic()
            if seconds is not None and now - start >= seconds:
                break
            if max_executions is not None and self.stats.executions >= max_executions:
                break
            case = self.mutate(self._pick().case)
            if case.key() in self.seen_cases:
                continue
            self.execute(case)
            if now - last_report >= report_every:
                last_report = now
                self._update_stats(start)
                self.log(self.stats.summary())
        self._update_stats(start)
        return self.stats

    def _update_stats(self, start: float) -> None:
        self.stats.seconds = time.monotonic() - start
        self.stats.corpus = len(self.corpus)
        self.stats.states = len(self.states)
        self.stats.findings = len(self.findings)
        self.stats.history.append(
            (self.stats.seconds, self.stats.lines, self.stats.states)
        )

    # ---------------------------------------------------------- persistence

    def save_corpus(self, path: Path) -> None:
        path.write_text(
            "\n".join(json.dumps(asdict(entry.case)) for entry in self.corpus) + "\n"
        )

    def load_corpus(self, path: Path) -> int:
        """Runs the saved cases again, so coverage and states are known."""
        loaded = 0
        for line in path.read_text().splitlines():
            if line.strip():
                self.execute(TestCase(**json.loads(line)))
                loaded += 1
        return loaded


def write_findings(findings: dict[str, Finding], out_dir: Path) -> list[Path]:
    """Writes each finding as a .pfs key script with its details as comments."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for finding in findings.values():
        failure = finding.failure
        digest = hashlib.sha1(failure.signature.encode()).hexdigest()[:10]
        path = out_dir / f"fuzz_{failure.kind}_{digest}.pfs"
        header = [
            f"# UI fuzzer finding: {failure.kind}",
            f"# signature: {failure.signature}",
            f"# message: {failure.message}",
            f"# start state: {'warm (GPS fix and camera solve)' if finding.case.warm else 'cold'}",
            f"# shrunk from {finding.original_length} to {len(finding.case.keys)} keys",
        ]
        if failure.kind == "stuck":
            header.append(
                "# After the keys below, LEFT does not bring you back to the top menu."
            )
        if failure.detail:
            header.append("#")
            header += [f"# {line}" for line in failure.detail.rstrip().splitlines()]
        path.write_text("\n".join(header + finding.case.keys) + "\n")
        written.append(path)
    return written
