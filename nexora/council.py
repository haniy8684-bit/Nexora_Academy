"""Release assurance bound to an existing software task, revision and SHA-256.

All mutations run within Engine.perform's authenticated transaction and emergency stop.
"""
import json

from .council_roles import MANDATORY, SEATS, STAGES
from .policy import canonical, note, require
from .storage import one


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nssec_cases'").fetchone() is not None


def register(db, task):
    if not installed(db):
        db.execute("CREATE TABLE nssec_cases(task TEXT PRIMARY KEY REFERENCES tasks(id))")
        db.execute("""CREATE TABLE nssec_plans(task TEXT, revision INTEGER, planner TEXT NOT NULL REFERENCES actors(id),
                   rationale TEXT NOT NULL, roster TEXT NOT NULL, PRIMARY KEY(task,revision),
                   FOREIGN KEY(task,revision) REFERENCES versions(task,revision))""")
        db.execute("""CREATE TABLE nssec_findings(task TEXT, revision INTEGER, role TEXT, actor TEXT NOT NULL
                   REFERENCES actors(id), verdict TEXT NOT NULL, evidence TEXT NOT NULL,
                   PRIMARY KEY(task,revision,role), UNIQUE(task,revision,actor),
                   FOREIGN KEY(task,revision) REFERENCES nssec_plans(task,revision))""")
    db.execute("INSERT INTO nssec_cases VALUES(?)", (task,))


def governed(db, task):
    return installed(db) and db.execute("SELECT 1 FROM nssec_cases WHERE task=?", (task,)).fetchone() is not None


def adopt(engine, actor, task, reason):
    t = engine.task(task)
    note(reason)
    require(t["kind"] == "software" and t["state"] != "approved"
            and not governed(engine.db, task), "Only an open legacy software case can be adopted")
    register(engine.db, task)


def plan(engine, actor, task, revision, sha, roster, rationale):
    engine._current(task, revision, sha)
    db = engine.db
    require(governed(db, task), "Not a council case")
    require(isinstance(roster, dict) and MANDATORY <= roster.keys() <= SEATS.keys()
            and "nssec_deputy" not in roster, "Missing or unsupported council seats")
    for role, member in roster.items():
        require(isinstance(member, str) and bool(member), "A roster entry requires an actor ID")
        one(db, "SELECT 1 FROM actors WHERE id=? AND role=? AND active=1", (member, role))
    db.execute("INSERT INTO nssec_plans VALUES(?,?,?,?,?)",
               (task, revision, actor["id"], note(rationale), canonical(roster)))


def _plan(db, task, revision):
    require(governed(db, task), "Not a council case")
    return one(db, "SELECT * FROM nssec_plans WHERE task=? AND revision=?", (task, revision))


def _completed(db, task, revision):
    return {row[0] for row in db.execute("""SELECT f.role FROM nssec_findings f JOIN actors a ON a.id=f.actor
            WHERE f.task=? AND f.revision=? AND f.verdict='pass' AND a.active=1""", (task, revision))}


def attest(engine, actor, task, revision, sha, verdict, evidence):
    engine._current(task, revision, sha)
    db = engine.db
    roster = json.loads(_plan(db, task, revision)["roster"])
    role = actor["role"]
    require(roster.get(role) == actor["id"], "Not assigned to this revision")
    require(verdict in ("pass", "reject"), "Explicit pass or reject required")
    stage = STAGES.index(SEATS[role].stage)
    if verdict == "pass":
        completed = _completed(db, task, revision)
        prior = {key for key in roster if STAGES.index(SEATS[key].stage) < stage}
        require(prior <= completed, "Earlier council evidence incomplete or revoked")
    db.execute("INSERT INTO nssec_findings VALUES(?,?,?,?,?,?)",
               (task, revision, role, actor["id"], verdict, note(evidence)))
    if verdict == "reject":
        engine._correction(task)


def check_release(db, task, revision):
    if governed(db, task):
        plan_row = _plan(db, task, revision)
        one(db, "SELECT 1 FROM actors WHERE id=? AND active=1", (plan_row["planner"],))
        require(json.loads(plan_row["roster"]).keys() <= _completed(db, task, revision),
                "Council recommendations incomplete or revoked")


def may_read(db, actor, task, revision):
    if not governed(db, task):
        return False
    if actor["role"] in {"nssec_chair", "nssec_deputy"}:
        return True
    row = db.execute("SELECT roster FROM nssec_plans WHERE task=? AND revision=?", (task, revision)).fetchone()
    return row is not None and json.loads(row[0]).get(actor["role"]) == actor["id"]


def dossier(db, actor, task, revision):
    """An assigned reviewer can work independently before seeing the peer's recommendation."""
    if not governed(db, task):
        return None
    row = db.execute("SELECT * FROM nssec_plans WHERE task=? AND revision=?", (task, revision)).fetchone()
    if row is None:
        return {"revision": revision, "plan": None}
    query = "SELECT role,actor,verdict,evidence FROM nssec_findings WHERE task=? AND revision=?"
    parameters = [task, revision]
    if actor["role"] in ("nssec_review_a", "nssec_review_b"):
        query += """ AND (role NOT IN ('nssec_review_a','nssec_review_b') OR EXISTS
                    (SELECT 1 FROM nssec_findings WHERE task=? AND revision=? AND actor=?))"""
        parameters.extend((task, revision, actor["id"]))
    results = [dict(r) for r in db.execute(query + " ORDER BY role", parameters)]
    return {"revision": revision, "planner": row["planner"], "rationale": row["rationale"],
            "roster": json.loads(row["roster"]), "findings": results}
