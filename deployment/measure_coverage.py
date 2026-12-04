"""Measure observable CPython line coverage for nexora/*.py, including test subprocesses."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import trace
from pathlib import Path

from critical_branches import expected

ROOT = Path(__file__).resolve().parents[1]
# Loaded before test imports, including in CLI and notebook fixture interpreters.
PROBE = """
import atexit, hashlib, json, os, sys
from functools import lru_cache
from pathlib import Path
from critical_branches import monitor

folder = Path(os.environ["NSSEC_COVERAGE_DIR"])
sources = json.loads((folder / "sources.json").read_text(encoding="utf-8"))
hits = {}

@lru_cache(None)
def source(filename):
    p = Path(filename)
    if p.parent.name == "nexora" and p.name in sources and p.is_file():
        if hashlib.sha256(p.read_bytes()).hexdigest() == sources[p.name]:
            return p.name

def line(code, number):
    name = source(code.co_filename)
    if name:
        hits.setdefault(name, set()).add(number)
    return sys.monitoring.DISABLE

tool = sys.monitoring.COVERAGE_ID
sys.monitoring.use_tool_id(tool, "NSSEC release coverage")
sys.monitoring.register_callback(tool, sys.monitoring.events.LINE, line)
observed = monitor(tool, source)

@atexit.register
def save():
    sys.monitoring.set_events(tool, 0)
    output = folder / ("hits-" + str(os.getpid()) + ".json")
    with output.open("x", encoding="utf-8") as f:
        json.dump({"lines": {k: sorted(v) for k,v in hits.items()}, "branches": sorted(observed)}, f)

sys.monitoring.set_events(tool, sys.monitoring.events.LINE | sys.monitoring.events.PY_START)
"""


def main():
    files = sorted((ROOT / "nexora").glob("*.py"))
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        (work / "sources.json").write_text(json.dumps(hashes), encoding="utf-8")
        (work / "sitecustomize.py").write_text(PROBE, encoding="utf-8")
        (work / "critical_branches.py").write_bytes(Path(__file__).with_name("critical_branches.py").read_bytes())
        env = {**os.environ, "PYTHONPATH": str(work), "NSSEC_COVERAGE_DIR": str(work),
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONWARNINGS": "error", "PYTHONWARNDEFAULTENCODING": "1"}
        subprocess.run([sys.executable, "-B", "-X", "dev", "-W", "error", "-m", "unittest",
                        "discover", "-s", "tests", "-v"], cwd=ROOT, env=env, check=True)
        hits = {p.name: set() for p in files}
        observed = set()
        inventory = expected(files)
        processes = list(work.glob("hits-*.json"))
        if not processes:
            raise RuntimeError("No coverage observations")
        for p in processes:
            result = json.loads(p.read_text(encoding="utf-8"))
            observed.update(result["branches"])
            for name, lines in result["lines"].items():
                hits[name].update(lines)
        report = {}
        for p in files:
            executable = {n for n in trace._find_executable_linenos(str(p)) if isinstance(n, int) and n > 0}
            report[p.name] = [len(executable & hits[p.name]), len(executable)]
        protocols = {key for key in inventory if key.startswith("with-exit/")}
        decisions = inventory - protocols
        if observed - inventory:
            raise RuntimeError("Unexpected branch observations")
        return {"processes": len(processes), "covered": sum(v[0] for v in report.values()),
                "executable": sum(v[1] for v in report.values()), "modules": report,
                "critical_observed": len(observed & decisions), "critical_total": len(decisions),
                "missing_branches": sorted(decisions - observed),
                "with_exit_observed": len(protocols & observed), "with_exit_total": len(protocols),
                "missing_with_exit": sorted(protocols - observed)}


if __name__ == "__main__":
    result = main()
    print(json.dumps(result, sort_keys=True))
    if result["covered"] * 100 < result["executable"] * 95 or not result["critical_total"] or result["missing_branches"]:
        sys.exit(1)
