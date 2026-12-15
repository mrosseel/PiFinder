"""Tests for the UI fuzzer (tools/ui_fuzz) and a short fuzz campaign.

The unit tests drive the fuzzer with a fake target, so they are fast and
exact. The integration test runs a seeded campaign against the real headless
UI and fails on any finding that is not in KNOWN_FINDINGS.

Run from python/ (catalog paths are relative to it):
    pytest -m unit tests/test_ui_fuzz.py
    pytest -m integration tests/test_ui_fuzz.py
"""

import logging
import time

import pytest

from PiFinder.ui import menu_structure
from tools.ui_fuzz.coverage import LineCoverage
from tools.ui_fuzz.fuzzer import (
    ENTRY_PHRASES,
    SCREEN_PHRASES,
    Fuzzer,
    TestCase,
    write_findings,
)
from tools.ui_fuzz.harness import KEYS, Failure, RunResult, UIHarness, _CameraQueue

# Findings that the campaign may report until their bug is fixed. Each one
# needs a reason. Remove the entry with the fix, so the campaign guards it.
KNOWN_FINDINGS: dict[str, str] = {}

# The shrunk key lists of fixed findings. Each must run without a failure,
# so a fixed bug stays fixed. (keys, warm start, what the bug was)
REGRESSION_CASES = [
    (
        ["UP", "UP", "RIGHT", "DOWN", "RIGHT", "PLUS", "SQUARE", "LEFT"],
        False,
        "Align with no solve: an arrow key in align mode indexed "
        "visible_stars while it was None.",
    ),
    (
        ["DOWN", "DOWN", "RIGHT", "RIGHT", "DOWN", "DOWN", "DOWN", "RIGHT"]
        + ["DOWN", "RIGHT", "POWER_BTN", "LNG_LEFT"],
        False,
        "Menu animation on: LNG_LEFT during a slide-in cut the stack to one "
        "screen while update() still read stack[-2].",
    ),
    (
        ["DOWN"] * 3
        + ["RIGHT", "DOWN", "DOWN", "RIGHT", "DOWN", "RIGHT", "DOWN", "RIGHT"]
        + ["DOWN", "RIGHT", "RIGHT"],
        False,
        "Load Location with no saved location: DOWN set the item index to "
        "-1, and RIGHT twice indexed the empty list.",
    ),
    (
        ["DOWN"] * 3
        + ["RIGHT", "DOWN", "DOWN", "RIGHT", "DOWN", "DOWN", "RIGHT"]
        + ["2", "3", "4", "5", "6", "RIGHT", "MINUS", "RIGHT", "RIGHT", "RIGHT"],
        True,
        "Set Time/Date: RIGHT on the last date box sent a year of three "
        "digits to the date parser.",
    ),
    (
        ["DOWN", "RIGHT", "LNG_SQUARE", "LEFT", "SQUARE", "SQUARE"]
        + ["UP"] * 22
        + ["SQUARE", "UP", "UP"],
        True,
        "SQM calibration: one update() waited 30 s for the plate solve of a "
        "sky frame.",
    ),
]

CAMPAIGN_SEED = 1
CAMPAIGN_SECONDS = 90


class FakeTarget:
    """Fails with an exception when the keys hold UP, UP, RIGHT in order
    (other keys may come between). Each distinct key pressed is a "state".
    A menu of two items gives the seeds."""

    def __init__(self):
        self.runs = 0

    def run(self, keys, warm, force_escape_check=False):
        self.runs += 1
        result = RunResult(states={("root",)})
        wanted = ["UP", "UP", "RIGHT"]
        for step, key in enumerate(keys):
            result.states.add(("root", key))
            if wanted and key == wanted[0]:
                wanted.pop(0)
                if not wanted:
                    result.failure = Failure(
                        kind="exception",
                        signature="exception Fake",
                        message="fake",
                        step=step,
                    )
                    return result
        # A menu of two items; the screen is named by the last key.
        result.end_state = ("root", keys[-1] if keys else "root")
        result.menu_targets = [["RIGHT"], ["DOWN", "RIGHT"]]
        return result


@pytest.mark.unit
def test_minimize_finds_the_shortest_failing_keys():
    target = FakeTarget()
    fuzzer = Fuzzer(target, log=lambda text: None)
    keys = ["DOWN", "UP", "LEFT", "5", "UP", "SQUARE", "RIGHT", "PLUS"]
    failure = target.run(keys, warm=True).failure
    small, small_failure = fuzzer.minimize(TestCase(keys, warm=True), failure)
    assert small.keys == ["UP", "UP", "RIGHT"]
    # The fake fails in both start states, so the minimizer drops "warm".
    assert small.warm is False
    assert small_failure.signature == "exception Fake"


@pytest.mark.unit
def test_mutations_use_known_keys_and_stay_bounded():
    fuzzer = Fuzzer(FakeTarget(), seed=3, log=lambda text: None)
    fuzzer.corpus = []
    case = TestCase(["UP"] * 10)
    for _ in range(500):
        case = fuzzer.mutate(case)
        assert set(case.keys) <= set(KEYS)
        assert len(case.keys) <= 300


@pytest.mark.unit
def test_fuzz_records_a_finding_once_with_its_shortest_case():
    fuzzer = Fuzzer(FakeTarget(), seed=0, log=lambda text: None)
    fuzzer.fuzz(max_executions=400)
    assert list(fuzzer.findings) == ["exception Fake"]
    assert fuzzer.findings["exception Fake"].case.keys == ["UP", "UP", "RIGHT"]
    # The seeds come from the fake menu.
    assert any(entry.case.keys == ["DOWN", "RIGHT"] for entry in fuzzer.corpus)


@pytest.mark.unit
def test_write_findings_makes_a_replayable_key_script(tmp_path):
    fuzzer = Fuzzer(FakeTarget(), seed=0, log=lambda text: None)
    fuzzer.fuzz(max_executions=200)
    (path,) = write_findings(fuzzer.findings, tmp_path)
    lines = path.read_text().splitlines()
    assert lines[0].startswith("# UI fuzzer finding: exception")
    assert [line for line in lines if not line.startswith("#")] == [
        "UP",
        "UP",
        "RIGHT",
    ]


@pytest.mark.unit
def test_line_coverage_reports_each_line_once():
    # A probe with its own file name, so the lines of this test do not count.
    namespace: dict = {}
    exec(
        compile("def probe(x):\n    return x + 1\n", "<fuzz-probe>", "exec"), namespace
    )
    probe = namespace["probe"]

    with LineCoverage("<fuzz-probe>") as coverage:
        coverage.take_new()
        probe(1)
        first = coverage.take_new()
        probe(2)
        second = coverage.take_new()
    assert first == 1
    assert second == 0


@pytest.fixture(scope="module")
def harness():
    with UIHarness() as ui:
        yield ui


def _has_module_state(node):
    if isinstance(node, dict):
        return "state" in node or any(_has_module_state(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_module_state(item) for item in node)
    return False


@pytest.mark.integration
def test_harness_leaves_no_module_in_the_menu_tree():
    with UIHarness() as ui:
        # The chart is a stateful item: the menu tree keeps its module.
        ui.run(["UP", "RIGHT"], warm=True)
        assert _has_module_state(menu_structure.pifinder_menu)
    assert not _has_module_state(menu_structure.pifinder_menu)


class FakeCameraState:
    """The two shared state calls that the camera stub makes."""

    def __init__(self):
        self.metadata = None
        self.raw = None

    def set_last_image_metadata(self, metadata):
        self.metadata = metadata

    def set_cam_raw(self, raw):
        self.raw = raw


@pytest.mark.unit
def test_camera_stub_gives_a_new_frame_for_each_capture():
    state = FakeCameraState()
    camera = _CameraQueue(state, raw_frames=False)
    camera.put("capture")
    first_end = state.metadata["exposure_end"]
    camera.put("capture")
    assert state.metadata["exposure_end"] > first_end
    assert state.raw is None
    assert camera.qsize() == 2


@pytest.mark.unit
def test_camera_stub_applies_an_exposure_one_frame_late():
    state = FakeCameraState()
    camera = _CameraQueue(state, raw_frames=True)
    camera.put("set_exp_transient:1000")
    camera.put("capture")
    assert state.metadata["exposure_time"] == 400000
    camera.put("capture")
    assert state.metadata["exposure_time"] == 1000
    assert state.metadata["actual_exposure_us"] == 1000
    assert state.raw.dtype == "uint16"


ENTER_COORDS = ["DOWN"] * 3 + [
    "RIGHT",
    "DOWN",
    "DOWN",
    "RIGHT",
    "DOWN",
    "RIGHT",
    "RIGHT",
]
SQM_CALIBRATION = ["DOWN", "RIGHT", "LNG_SQUARE", "LEFT"]


@pytest.mark.integration
def test_entry_phrases_replace_the_values_of_a_warm_start(harness):
    """The MINUS counts of the phrases fit the values that a warm start fills
    in: the three phrases, one after the other, set a new location."""
    keys = ENTER_COORDS + ENTRY_PHRASES[7] + ENTRY_PHRASES[8] + ENTRY_PHRASES[9]
    harness.reset(warm=True)
    for key in keys:
        harness.press(key)
    fixes = list(harness.menu_manager.command_queues["gps"].queue)
    assert [fix[1]["altitude"] for fix in fixes] == [100]
    assert fixes[0][1]["lat"] == pytest.approx(45.3, abs=0.01)


@pytest.mark.integration
@pytest.mark.parametrize("warm, last_step", [(True, "RESULTS"), (False, "ERROR")])
def test_sqm_calibration_phrase_completes_the_wizard(harness, warm, last_step):
    """With raw frames (warm) the calibration gives a result. Without (cold)
    it stops with an error, as with the debug camera."""
    phrase = SCREEN_PHRASES["UISQMCalibration"][0]
    result = harness.run(SQM_CALIBRATION + phrase[:-1], warm=warm)
    assert result.failure is None
    assert result.end_state[-1] == f"UISQMCalibration:sqm_calibration/{last_step}"


@pytest.mark.integration
def test_harness_walks_into_a_menu_and_back(harness):
    result = harness.run(["RIGHT"], warm=False)
    assert result.failure is None
    assert len(result.states) == 2
    # The escape check brought the UI back to the top menu.
    assert len(harness.menu_manager.stack) == 1


@pytest.mark.integration
def test_harness_reports_an_exception_with_its_step(harness, monkeypatch):
    def broken(self):
        raise RuntimeError("boom")

    top = type(harness.menu_manager.stack[0])
    monkeypatch.setattr(top, "key_plus", broken)
    result = harness.run(["DOWN", "PLUS", "UP"], warm=False)
    assert result.failure is not None
    assert result.failure.kind == "exception"
    assert result.failure.step == 1
    assert "RuntimeError" in result.failure.signature


@pytest.mark.integration
@pytest.mark.parametrize(
    "keys,warm,bug", REGRESSION_CASES, ids=[c[2][:30] for c in REGRESSION_CASES]
)
def test_fixed_findings_stay_fixed(harness, keys, warm, bug):
    result = harness.run(keys, warm=warm, force_escape_check=True)
    assert result.failure is None, f"{bug}\n{result.failure.detail}"


@pytest.mark.integration
def test_fuzz_campaign_finds_no_new_failures(tmp_path):
    """A short seeded campaign against the real UI.

    It fails on a finding that is not in KNOWN_FINDINGS. The finding is
    written as a .pfs key script; the failure message names it.
    """
    # The fuzzer collects errors itself; printing every UI warning would
    # only slow the campaign.
    logging.disable(logging.WARNING)
    try:
        with UIHarness() as ui, LineCoverage("/PiFinder/") as coverage:
            fuzzer = Fuzzer(
                ui, seed=CAMPAIGN_SEED, new_lines=coverage.take_new, log=print
            )
            started = time.monotonic()
            stats = fuzzer.fuzz(seconds=CAMPAIGN_SECONDS)
            print(stats.summary(), f"in {time.monotonic() - started:.0f}s")
    finally:
        logging.disable(logging.NOTSET)

    new = {
        signature: finding
        for signature, finding in fuzzer.findings.items()
        if signature not in KNOWN_FINDINGS
    }
    paths = write_findings(new, tmp_path)
    assert not new, "new UI fuzzer findings:\n" + "\n".join(
        f"{finding.signature}: {finding.failure.message} -> {path}"
        for finding, path in zip(new.values(), paths)
    )
    # The menu walk alone reaches dozens of screens; far fewer means the
    # harness or the walk broke.
    assert stats.states >= 50
