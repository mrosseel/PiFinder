"""Collect the PiFinder/ui lines one scenario runs: brickbots, fuzz, monkey."""
import json, logging, sys, time
from tools.ui_fuzz.coverage import LineCoverage

mode, out = sys.argv[1], sys.argv[2]
lines = set()

class Collect(LineCoverage):
    def _on_line(self, code, line):
        if "/PiFinder/ui/" in code.co_filename:
            lines.add((code.co_filename.split("/PiFinder/", 1)[1], line))
        return sys.monitoring.DISABLE

cov = Collect("/PiFinder/ui/")
cov.start()
t = time.monotonic()
if mode == "brickbots":
    import pytest
    pytest.main(["-q", "-m", "integration", "-p", "no:cacheprovider", "tests/test_ui_modules.py"])
else:
    logging.disable(logging.WARNING)
    from tools.ui_fuzz.harness import UIHarness
    from tools.ui_fuzz.fuzzer import Fuzzer
    with UIHarness() as h:
        if mode == "fuzz":
            f = Fuzzer(h, seed=1, log=lambda s: print(s, flush=True) if s.startswith("menu seeds") else None)
            f.fuzz(seconds=float(sys.argv[3]))
            print("fuzz", f.stats.summary(), list(f.findings))
        else:  # monkey: one long session, as the app plays the script
            keys = [k.strip() for k in open("../handover/new_random_10k.pfs") if k.strip() and not k.startswith("#")]
            i, failures = 0, []
            while i < len(keys):
                r = h.run(keys[i:], warm=False)
                if r.failure is None:
                    break
                failures.append(r.failure.signature)
                i += max(r.failure.step, 0) + 1
            print("monkey keys", len(keys), "failures", sorted(set(failures)))
cov.stop()
json.dump(sorted(lines), open(out, "w"))
print(mode, "lines", len(lines), "seconds", round(time.monotonic() - t))
