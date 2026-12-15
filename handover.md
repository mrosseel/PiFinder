# Handover: UI fuzzer and fuzzy testing bugs

Status on 2026-12-15. Remove this file before PR #207 merges.

## Open PRs (all on mrosseel/PiFinder)

| PR | Branch | Base | State |
|---|---|---|---|
| #205 | `ci/devshell-darwin` | `nixos` | Builds the macOS dev shell in CI on merges to `main` and `nixos`. Ready. |
| #206 | `fix/lazy-function-spawn` | `nixos` | `lazy_function` pickles, so macOS (spawn) starts. Ready. |
| #207 | `test/ui-fuzzer` | `nixos` | The UI fuzzer. The top commit is this handover file: drop it before merge. |
| #208 | `fix/fuzzy-testing-bugs` | `test/ui-fuzzer` | Fixes for the bugs that the fuzzer found. Ready after review. |

jj changes: `rolruytr` = fuzzer, `voxwtosk` = bug fixes (child of `rolruytr`),
`yywzztnr` = this handover (child of `rolruytr`). `xvrsuuoz` = parked WIP for
the "No image" hint (see below).

## The fuzzer (`python/tools/ui_fuzz`)

Run from `python/`: `python -m tools.ui_fuzz --minutes 10`.
Tests: `pytest -m unit tests/test_ui_fuzz.py`, `pytest -m integration tests/test_ui_fuzz.py`.

- Harness: the real headless UI with stubs for hardware, network and OS.
- Feedback: new code lines (`sys.monitoring`) and new UI states.
- Seeds: a walk of the menu tree. It opens every text menu item, every
  marking menu option (LNG_SQUARE, then LEFT, RIGHT or DOWN) and, on entry
  screens, valid values from `ENTRY_PHRASES`. A screen is new by its own
  name and start state (cold or warm). Each screen then gets one sweep of
  all keys (`SCREEN_SWEEP`).
- `RunResult.end_state` and `RunResult.menu_targets` come from before the
  escape check. The escape check presses LEFT to the top menu, so reading
  the screen after `run()` gives the wrong screen.
- Findings are shrunk and written as `.pfs` key scripts.

The monkey scripts are removed (`scripts/generate_script.py`,
`new_random_*.pfs`, `scripts/readme.md`).

## Goal now: beat `tests/test_ui_modules.py` (brickbots) and delete it

Coverage of `PiFinder/ui` lines (`measure.py` and `compare.py`, see below):

| Run | Fuzzer lines | Lines only brickbots covers |
|---|---|---|
| First fuzzer, 5 min | 5,776 | 796 |
| + marking menus and screen sweep | 6,129 | 498 |
| + entry phrases, name-based walk, end_state fix | 6,351 | 320 |

brickbots covers 5,237 lines in 200 s.

The last change made the walk much better: 219 screens in 47 s (it was 600
screens in 163 s, cut off by `SEED_LIMIT`). The walk now reaches the date
entry, the telemetry list, the SQM calibration and daytime align.

The 320 missed lines now: `sqm_calibration.py` 89, `align_daytime.py` 63,
`locationentry.py` 40, `location_list.py` 32, `software.py` 23, `base.py`
16, `dateentry.py` 15, `object_list.py` 15, `object_details.py` 11,
`log.py` 6, and a few in other files.

The fuzzer integration tests failed once (1 of 3) while the 5-minute
measurement ran at the same time, and passed (3 of 3) alone. The failure
message was not seen. Probably a step timeout under load: check this.

The 498 missed lines, at the measurement before:
- `dateentry.py` 135: not reached then. It is reached now.
- `sqm_calibration.py` 89: capture and progress code. It probably needs
  SQUARE several times and camera frames.
- `align_daytime.py` 67: `key_square` never ran because the screen sweeps
  never ran (the walk used all the time). Probably fixed now.
- `locationentry.py` 45, `location_list.py` 32: `key_right` after full
  values, and the action menu.
- `telemetry_list.py` 39: not reached then. It is reached now.
- `software.py` 23: `_draw_loading`. The fuzzer stubs the network
  differently from brickbots.

Next steps:
1. Measure again. Find the lines that are still missing.
2. Add what is needed: more phrases, or key weights per screen that learn
   which keys found new lines.
3. When the fuzzer covers all brickbots lines: move the targeted tests of
   `test_ui_modules.py` (target tracking, sibling scroll, nearby window,
   serialise) to their own file, then delete the sweep tests. The
   `test_all_ui_modules_covered` check must move to the fuzzer side.
4. Note: `test_ui_modules.py` comes from upstream brickbots, so deleting it
   adds merge conflicts with upstream.

Measurement scripts, in `handover/` (drop with this file):
`measure.py` runs one scenario under a line collector for `/PiFinder/ui/`
and writes a JSON list of (file, line). `compare.py` prints the lines only
in one set, per file. Run from `python/` with `PYTHONPATH=.`:
`python ../handover/measure.py brickbots out.json` or `python ../handover/measure.py fuzz out.json 300`.
The "monkey" mode needs a removed script; get it from `nixos@origin` with
`jj file show -r nixos@origin scripts/new_random_10k.pfs > ../handover/new_random_10k.pfs`.

## PR #208: fuzzy testing bugs

- Align: SQUARE starts align mode only when stars are plotted.
  `plot_no_solve()` clears `visible_stars` and ends align mode.
- Menu stack: `_cut_stack()` is used by LNG_LEFT and
  `jump_to_label("recent")`. It calls `inactive()` and stops the slide
  animation.
- Object list: the first digit reads the `sequence` column, not 8,500
  objects.
- The heartbeat is removed. The reader asks `manager._process.is_alive()`.
  ADR 0042 is updated.
- `KNOWN_FINDINGS` is empty. The two crash key lists are regression cases.

## Parked

- `xvrsuuoz`: the "No image" hint points to Data packs, but the Mac has no
  pack list. The user wants one check: show the images if they are there,
  else offer the pack. Not tested, not finished.
- Dev shell packs support: a dev pack list, paths under
  `~/PiFinder_data/dev-packs`, the pack service as a subprocess without
  root.
- `hang solver.py:54` finding: fixed in the fuzzer by importing all UI
  modules and the solver at harness start.
