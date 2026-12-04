"""Phase 03.2 critical decision inventory and CPython branch instrumentation.

The denominator is derived from the compiled source, including nested comprehensions
and loop exits, even for functions never entered by a test.
"""
import dis
import sys
from types import CodeType

SCOPE = {
    "ai_providers.py": "*",
    "curriculum.py": "*",
    "teacher.py": "*",
    "supervision.py": "*",
    "assessment.py": "*",
    "adaptive.py": "*",
    "cinema.py": "*",
    "education_quality.py": "*",

    "council.py": "*",
    "council_dashboard.py": "*",
    "engine.py": {"Engine._assign", "Engine._recover", "Engine._submit", "Engine.perform", "Engine._authenticate", "Engine._current", "Engine._review",
                  "Engine._screen", "Engine._record_review", "Engine._decide", "Engine._stop",
                  "Engine._clear_stop", "Engine._restart", "Engine.inspect"},
    "security.py": {"owner", "change", "session"},
    "storage.py": {"verify", "one"},
    "policy.py": {"require"},
}


def designated(name, code):
    scope = SCOPE.get(name, ())
    return code.co_name != "<module>" and (scope == "*" or code.co_qualname.split(".<locals>.")[0] in scope)


def branches(code):
    instructions = list(dis.get_instructions(code))
    for i, ins in enumerate(instructions):
        if ("JUMP" in ins.opname and "IF" in ins.opname) or ins.opname == "FOR_ITER":
            # WITH_EXCEPT_START asks whether __exit__ swallowed a raised exception.
            # Track these interpreter protocols separately from source decisions.
            protocol = any(item.opname == "WITH_EXCEPT_START" for item in instructions[max(0, i - 2):i])
            yield ins, instructions[i + 1].offset, protocol


def key(name, code, ins):
    return f"{name}:{code.co_qualname}:{ins.positions.lineno}:{ins.offset}"


def expected(files):
    outcomes = set()
    def visit(name, code):
        if designated(name, code):
            for ins, _, protocol in branches(code):
                for direction in ("target", "next"):
                    outcomes.add(("with-exit/" if protocol else "") + key(name, code, ins) + ":" + direction)
        for child in code.co_consts:
            if isinstance(child, CodeType):
                visit(name, child)
    for path in files:
        visit(path.name, compile(path.read_bytes(), str(path), "exec", dont_inherit=True))
    return outcomes


def monitor(tool, source):
    events = sys.monitoring.events
    branch_events = ((events.BRANCH_LEFT, events.BRANCH_RIGHT)
                     if hasattr(events, "BRANCH_LEFT") else (events.BRANCH,))
    sites = {}
    observed = set()

    def start(code, offset):
        name = source(code.co_filename)
        if name and designated(name, code):
            sites[code] = {ins.offset: (ins, following, ("with-exit/" if protocol else "") + key(name, code, ins))
                           for ins, following, protocol in branches(code)}
            sys.monitoring.set_local_events(tool, code, sum(branch_events))
        return sys.monitoring.DISABLE

    def record(code, offset, destination):
        site = sites[code].get(offset)
        if site is not None:
            ins, following, identifier = site
            # CPython reports a completed FOR_ITER past END_FOR cleanup.
            taken = destination != following if ins.opname == "FOR_ITER" else destination == ins.argval
            observed.add(identifier + (":target" if taken else ":next"))

    for event in branch_events:
        sys.monitoring.register_callback(tool, event, record)
    sys.monitoring.register_callback(tool, events.PY_START, start)
    return observed
