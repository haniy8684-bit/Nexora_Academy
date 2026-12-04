"""Revision-bound supplementary specialist findings for structured lessons."""

import json

from .policy import canonical, note, require
from .storage import one

SPECIALTIES = {
    "mathematical": "expert_scientific",
    "curriculum": "expert_pedagogical",
    "child_safety": "expert_pedagogical",
}


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS education_findings(
        task TEXT, revision INTEGER, domain TEXT, actor TEXT REFERENCES actors(id), verdict TEXT, evidence TEXT,
        PRIMARY KEY(task,revision,domain), UNIQUE(task,revision,actor),
        FOREIGN KEY(task,revision) REFERENCES versions(task,revision))""")


def attest(engine, actor, task, revision, sha, domain, verdict, evidence):
    from .engine import identity

    t = engine._current(task, revision, sha)
    require(
        t["kind"] == "education" and SPECIALTIES.get(domain) == actor["role"],
        "Wrong specialty",
    )
    require(actor["id"] != t["owner"], "Independent specialist required")
    require(verdict in ("pass", "reject", "critical"), "Invalid verdict")
    scope = one(
        engine.db,
        "SELECT subjects,first_grade,last_grade FROM actors WHERE id=?",
        (actor["id"],),
    )
    brief = one(engine.db, "SELECT subject,grade FROM briefs WHERE id=?", (t["brief"],))
    require(
        identity(brief["subject"]) in json.loads(scope["subjects"])
        and scope["first_grade"] <= brief["grade"] <= scope["last_grade"],
        "Outside specialist scope",
    )
    install(engine.db)
    engine.db.execute(
        "INSERT INTO education_findings VALUES(?,?,?,?,?,?)",
        (task, revision, domain, actor["id"], verdict, note(evidence)),
    )
    if verdict != "pass":
        engine._correction(task)
    if verdict == "critical":
        engine._stop(actor, canonical({"domain": domain, "task": task}))


def check(db, task, revision):
    install(db)
    count = one(
        db,
        """SELECT count(*) FROM education_findings f JOIN actors a ON a.id=f.actor
                    WHERE f.task=? AND f.revision=? AND a.active=1 AND f.verdict='pass'""",
        (task, revision),
    )[0]
    require(count == len(SPECIALTIES), "Supplementary expert reviews incomplete")


def history(db, t):
    if (
        t["kind"] != "education"
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='education_findings' AND type='table'"
        ).fetchone()
    ):
        return {}
    return {
        "specialist_findings": [
            dict(row)
            for row in db.execute(
                "SELECT * FROM education_findings WHERE task=? ORDER BY revision,domain",
                (t["id"],),
            )
        ]
    }
