"""Line coverage for the fuzzer, through ``sys.monitoring`` (Python 3.12+).

Each line reports once and then disables itself, so a line that ran before
costs nothing. That is the signal the fuzzer needs: a run is interesting
when it reaches a line that no run reached before.
"""

import sys
from types import CodeType
from typing import Any

# Tool ids that other tools do not normally claim. COVERAGE_ID is first, but
# coverage.py may hold it.
_CANDIDATE_TOOL_IDS = (1, 3, 4, 5)


class LineCoverage:
    """Collects the code lines under ``path_fragment`` that ran for the first time."""

    def __init__(self, path_fragment: str) -> None:
        self._path_fragment = path_fragment
        self._tool_id: int | None = None
        self._new: list[tuple[str, int]] = []
        self.total = 0

    def start(self) -> None:
        mon = sys.monitoring
        for tool_id in _CANDIDATE_TOOL_IDS:
            if mon.get_tool(tool_id) is None:
                mon.use_tool_id(tool_id, "pifinder-ui-fuzz")
                self._tool_id = tool_id
                break
        else:
            raise RuntimeError("no free sys.monitoring tool id")
        mon.register_callback(self._tool_id, mon.events.LINE, self._on_line)
        mon.set_events(self._tool_id, mon.events.LINE)

    def stop(self) -> None:
        if self._tool_id is None:
            return
        mon = sys.monitoring
        mon.set_events(self._tool_id, mon.events.NO_EVENTS)
        mon.register_callback(self._tool_id, mon.events.LINE, None)
        mon.free_tool_id(self._tool_id)
        self._tool_id = None

    def _on_line(self, code: CodeType, line: int) -> Any:
        if self._path_fragment in code.co_filename:
            self._new.append((code.co_filename, line))
        return sys.monitoring.DISABLE

    def take_new(self) -> int:
        """Returns how many lines ran for the first time since the last call."""
        count = len(self._new)
        self.total += count
        self._new.clear()
        return count

    def __enter__(self) -> "LineCoverage":
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()
