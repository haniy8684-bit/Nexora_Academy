"""Authenticated, transaction-scoped offline orchestrator for synthetic work."""
import json
import os
import sqlite3
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path

from . import (
    adaptive,
    assessment,
    council,
    curriculum,
    education_quality,
    security,
    supervision,
    teacher,
)
from .council_roles import SEATS
from .policy import (
    CHECKS,
    ELIGIBLE,
    GATES,
    ROLES,
    Denied,
    canonical,
    digest,
    note,
    require,
)
from .quality import screen
from .runtime import local_root, resources
from .storage import SCHEMA, connect, event, one, receipt, transaction, verify


def identity(value):
    return unicodedata.normalize("NFKC", note(value)).strip().casefold()


def new_id():
    return uuid.uuid4().hex


class Engine:
    _preview_lesson = education_quality.preview
    _quiz = assessment.quiz
    _attempt = adaptive.attempt
    _recommend = adaptive.recommend
    _specialist_review = supervision.attest
    _ai_status = teacher.status
    _submit_teacher_draft = teacher.submit_draft
    _lesson_plan = teacher.draft
    _curriculum = curriculum.authorize
    _council_adopt = council.adopt
    _council_scope = council.plan
    _council_attest = council.attest

    def __init__(self, root=None, *, lesson_provider=None):
        self.lesson_provider = lesson_provider if lesson_provider is not None else teacher.MockTeacher()
        self.root = local_root(root)
        self.path = self.root / "core.sqlite3"
        require(self.path.is_file(), "Initialize or restore the local database first")
        self.db = connect(self.path)
        if self.db.execute("PRAGMA user_version").fetchone()[0] != 2:
            self.db.close()
            raise Denied("Use authenticated migration into a fresh V0.2 runtime")

    def close(self):
        self.db.close()

    def ai_status(self, token):
        return self.perform(token, "ai_status")

    @classmethod
    def initialize(cls, root, principal, founder_token, recovery, *, authorized=False):
        base = local_root(root)
        base.mkdir(parents=True, exist_ok=True)
        with receipt(base, "initialize"):
            cls._create(base, principal, founder_token, recovery, authorized)

    @staticmethod
    def _create(base, principal, founder_token, recovery, authorized):
        require(authorized is True, "Explicit initialization approval required")
        principal = identity(principal)
        hashed = security.fingerprint(founder_token)
        security.fingerprint(recovery)
        require(founder_token != recovery, "Independent credentials required")
        path = base / "core.sqlite3"
        require(not path.exists(), "Runtime already initialized")
        with tempfile.TemporaryDirectory(dir=base) as staging:
            staged = Path(staging) / "new.sqlite3"
            db = connect(staged)
            try:
                db.executescript(SCHEMA)
                with transaction(db):
                    db.execute("INSERT INTO actors(id,principal,role,credential,qualification) VALUES(?,?,?,?,?)",
                               ("founder", principal, "founder", hashed, "authorized initialization"))
                    security.install(db, founder_token, recovery)
                    event(db, "founder", "initialize", schema=2)
            finally:
                db.close()
            os.link(staged, path)

    def authenticate(self, token):
        with receipt(self.root, "authenticate"):
            return self._authenticate(token)

    def _authenticate(self, token):
        if isinstance(token, security.Session):
            row = self.db.execute("""SELECT a.id,a.role FROM sessions s JOIN security k ON s.generation=k.generation
                   JOIN actors a ON a.id='founder' WHERE a.active=1 AND s.digest=? AND s.expires>?""",
                                  (digest(token._bearer), int(time.time()))).fetchone()
            require(row is not None, "Session expired or invalidated. Authenticate again.")
            return row
        require(isinstance(token, str) and token, "Credential required")
        return one(self.db, "SELECT id,role FROM actors WHERE credential=? AND active=1", (digest(token),))

    def perform(self, token, action, **inputs):
        """Only explicit actions enter dispatch. Callers supply no trusted actor claims."""
        with transaction(self.db):
            verify(self.db)
            self.db.execute("SAVEPOINT command")
            caller = "unverified"
            operation = action if isinstance(action, str) and action in ACTIONS else None
            try:
                actor = self.authenticate(token)
                caller = actor["id"]
                require(operation is not None and actor["role"] in ACTIONS[operation], "Permission denied")
                if one(self.db, "SELECT stopped FROM control")[0]:
                    require(action in {"enroll", "revoke", "clear_stop", "restart"}, "Emergency stop is active")
                result = getattr(self, "_" + action)(actor, **inputs)
                if action in EDUCATION_EVENT_FIELDS:
                    allowed = EDUCATION_EVENT_FIELDS[action]
                    detail = {k: v for k, v in (inputs | result).items() if k in allowed}
                else:
                    detail = {k: v for k, v in inputs.items() if k not in {"body", "agent_credential"}}
                    if "body" in inputs:
                        detail["sha"] = digest(inputs["body"])
                    if isinstance(result, dict):
                        detail.update({k: v for k, v in result.items() if k != "token"})
                event(self.db, caller, action, **detail)
                return result
            except (Denied, json.JSONDecodeError, RecursionError, sqlite3.IntegrityError, TypeError) as error:
                self.db.execute("ROLLBACK TO command")
                event(self.db, caller, "denied", operation=operation or "unknown")
                failure = Denied(str(error))
        raise failure

    def _enroll(self, actor, principal, role, qualification="", subjects=(), first_grade=1, last_grade=12,
                agent_credential=None):
        principal = identity(principal)
        require(role in ROLES or role in EXPERTS or role in SEATS, "Unknown or reserved role")
        require(not self.db.execute("SELECT 1 FROM actors WHERE principal=?", (principal,)).fetchone(),
                "Principal already bound to an immutable role")
        if role in EXPERTS or role in SEATS:
            note(qualification)  # founder attests they independently checked this person's competence
        require(type(first_grade) is int and type(last_grade) is int and 1 <= first_grade <= last_grade <= 12,
                "Invalid grade range")
        require(isinstance(subjects, (tuple, list)) and len(subjects) <= 100, "Invalid subject scope")
        subjects = [identity(subject) for subject in subjects]
        if role in {"expert_scientific", "expert_pedagogical"}:
            require(subjects, "Founder must bind this expert to named subjects")
        key = new_id()
        credential = security.unused(self.db, agent_credential)
        self.db.execute("""INSERT INTO actors(id,principal,role,credential,qualification,subjects,
                        first_grade,last_grade) VALUES(?,?,?,?,?,?,?,?)""",
                        (key, principal, role, credential, qualification, canonical(subjects),
                         first_grade, last_grade))
        return {"id": key}

    def _revoke(self, actor, target):
        require(target != "founder", "Founder cannot be revoked")
        cur = self.db.execute("UPDATE actors SET active=0 WHERE id=? AND active=1", (target,))
        require(cur.rowcount == 1, "No active identity")
        self.db.execute("UPDATE tasks SET state='failed' WHERE owner=? AND state='running'", (target,))

    def _authorize_brief(self, actor, subject, grade, track, curriculum, goal, kind):
        require(kind != "education", "Use curriculum authorization")
        return self._create_brief(actor, subject, grade, track, curriculum, goal, kind)

    def _create_brief(self, actor, subject, grade, track, curriculum, goal, kind):
        require(type(grade) is int and 1 <= grade <= 12 and kind in GATES, "Invalid grade or output type")
        key = new_id()
        self.db.execute("INSERT INTO briefs VALUES(?,?,?,?,?,?,?)",
                        (key, note(subject), grade, note(track), note(curriculum), note(goal), kind))
        return {"brief": key}

    def task(self, key):
        note(key)
        return one(self.db, "SELECT t.*,b.kind FROM tasks t JOIN briefs b ON t.brief=b.id WHERE t.id=?", (key,))

    def _assign(self, actor, brief, owner, prerequisites=(), estimated_mib=0):
        require(type(estimated_mib) is int and 0 <= estimated_mib <= 2**31, "Invalid memory estimate")
        kind = one(self.db, "SELECT kind FROM briefs WHERE id=?", (brief,))[0]
        role = one(self.db, "SELECT role FROM actors WHERE id=? AND active=1", (owner,))[0]
        require(role in ELIGIBLE[kind], "Owner not eligible for authorized output")
        if kind == "education":
            curriculum.check_scope(self.db, owner, brief)
        key = new_id()
        self.db.execute("INSERT INTO tasks(id,brief,owner,state,estimated_mib) VALUES(?,?,?,'queued',?)",
                        (key, brief, owner, estimated_mib))
        if kind == "software":
            council.register(self.db, key)
        for prerequisite in prerequisites:
            self._depend(actor, key, prerequisite)
        return {"task": key}

    def _depend(self, actor, task, prerequisite):
        require(self.task(task)["state"] == "queued", "Only queued plans can change")
        self.task(prerequisite)
        cycle = self.db.execute("""
            WITH RECURSIVE upstream(id) AS
            (VALUES(?) UNION SELECT prerequisite FROM deps JOIN upstream ON deps.task=upstream.id)
            SELECT 1 FROM upstream WHERE id=?""", (prerequisite, task)).fetchone()
        require(not cycle, "Circular dependency")
        self.db.execute("INSERT OR IGNORE INTO deps VALUES(?,?)", (task, prerequisite))

    def ready(self):
        free = resources(self.root)["available_ram_bytes"] or 0
        usable_mib = max(0, free // 1024**2 - 1024)
        return self.db.execute("""
            SELECT t.id FROM tasks t JOIN actors a ON a.id=t.owner WHERE a.active=1
            AND t.estimated_mib <= ?
            AND (SELECT stopped FROM control)=0 AND t.state IN ('queued','correction')
            AND NOT EXISTS(SELECT 1 FROM deps d JOIN tasks p ON p.id=d.prerequisite
                           WHERE d.task=t.id AND p.state!='approved')
            AND NOT EXISTS(SELECT 1 FROM tasks WHERE state='running') ORDER BY t.rowid""", (usable_mib,))

    def _start(self, actor, task):
        t = self.task(task)
        require(t["owner"] == actor["id"], "Wrong producer")
        require(any(r[0] == task for r in self.ready()), "Task blocked, busy or not ready")
        self.db.execute("UPDATE tasks SET state='running' WHERE id=?", (task,))

    def _dispatch_next(self, actor, estimated_mib=0):
        require(type(estimated_mib) is int and estimated_mib >= 0, "Invalid memory reservation")
        if estimated_mib:
            free = resources(self.root)["available_ram_bytes"]
            require(free is not None and free >= (estimated_mib + 1024) * 1024**2,
                    "Insufficient local headroom for requested work")
        selected = self.ready().fetchone()
        require(selected is not None, "No ready task")
        task = selected[0]
        self.db.execute("UPDATE tasks SET state='running' WHERE id=?", (task,))
        return {"task": task, "owner": self.task(task)["owner"]}

    def inspect(self, token, task):
        """Return the exact artifact and outstanding review evidence to assigned participants."""
        self.db.execute("BEGIN")
        try:
            actor = self.authenticate(token)
            verify(self.db)
            t = self.task(task)
            allowed = {"founder", "executive"} | {
                prefix + d for prefix in ("audit_", "expert_") for d in GATES[t["kind"]]}
            require(actor["role"] in allowed or actor["id"] == t["owner"] or
                    council.may_read(self.db, actor, task, t["revision"]), "Not a task participant")
            if t["kind"] == "education" and (actor["role"] == "teacher" or actor["role"] in EXPERTS):
                curriculum.check_scope(self.db, actor["id"], t["brief"])
            def records(sql):
                return [dict(row) for row in self.db.execute(sql, (task,))]
            history = []
            for row in self.db.execute("SELECT seq,at,actor,action,detail FROM events ORDER BY seq"):
                detail = json.loads(row["detail"])
                if detail.get("task") == task:
                    origin = ({"revision": detail["revision"], "sha": detail["sha"], "ai_output": detail["ai_output"]}
                              if row["action"] == "submit_teacher_draft" else {})
                    history.append({**origin, "seq": row["seq"], "at": row["at"], "actor": row["actor"],
                                    "action": row["action"], "reason": detail.get("reason", "")})
            earlier = []
            if (actor["role"] == "founder" or actor["id"] == t["owner"]) and council.governed(self.db, task):
                for row in self.db.execute("SELECT revision FROM nssec_plans WHERE task=? AND revision<? ORDER BY revision",
                                           (task, t["revision"])):
                    earlier.append(council.dossier(self.db, actor, task, row["revision"]))
            return {**supervision.history(self.db, t), "task": dict(t), "brief": dict(one(self.db, "SELECT * FROM briefs WHERE id=?", (t["brief"],))),
                    "council": council.dossier(self.db, actor, task, t["revision"]),
                    "previous_council": earlier,
                    "history": history,
                    "versions": records("SELECT * FROM versions WHERE task=? ORDER BY revision"),
                    "reviews": records("SELECT * FROM reviews WHERE task=? ORDER BY revision,domain,stage"),
                    "required_checks": {d: CHECKS[d] for d in GATES[t["kind"]]}}
        finally:
            self.db.rollback()

    def _fail(self, actor, task, reason):
        t = self.task(task)
        require(t["owner"] == actor["id"] and t["state"] == "running", "Invalid failure transition")
        note(reason)
        self.db.execute("UPDATE tasks SET state='failed' WHERE id=?", (task,))

    def _recover(self, actor, task, reason, replacement=None):
        t = self.task(task)
        require(t["state"] in {"failed", "queued", "correction", "running"}, "Cannot recover this state")
        note(reason)
        owner = replacement or t["owner"]
        role = one(self.db, "SELECT role FROM actors WHERE id=? AND active=1", (owner,))[0]
        require(role in ELIGIBLE[t["kind"]], "Replacement not eligible")
        if t["kind"] == "education":
            curriculum.check_scope(self.db, owner, t["brief"])
        self.db.execute("UPDATE tasks SET owner=?, state=? WHERE id=?",
                        (owner, "correction" if t["revision"] else "queued", task))

    def _submit(self, actor, task, body):
        t = self.task(task)
        require(t["owner"] == actor["id"] and t["state"] == "running", "Invalid submission")
        note(body)
        if t["kind"] == "education":
            curriculum.check_scope(self.db, actor["id"], t["brief"])
            education_quality.compile_lesson(self.db, t["brief"], body)
        rev, sha = t["revision"] + 1, digest(body)
        self.db.execute("INSERT INTO versions VALUES(?,?,?,?,?)", (task, rev, body, sha, actor["id"]))
        self.db.execute("UPDATE tasks SET state='review',revision=? WHERE id=?", (rev, task))
        return {"revision": rev, "sha": sha}

    def _current(self, task, revision, sha):
        t = self.task(task)
        require(type(revision) is int and t["state"] == "review" and revision == t["revision"],
                "Stale or closed revision")
        stored = one(self.db, "SELECT sha FROM versions WHERE task=? AND revision=?", (task, revision))
        require(sha == stored[0], "Artifact digest mismatch")
        return t

    def _review(self, actor, task, revision, sha, domain, verdict, checks):
        require(actor["role"].startswith("expert_") or verdict != "pass",
                "Simulated pass requires deterministic screening")
        return self._record_review(actor, task, revision, sha, domain, verdict, checks)

    def _screen(self, actor, task, revision, sha, domain):
        t = self._current(task, revision, sha)
        require(actor["role"] == "audit_" + domain and domain in GATES[t["kind"]], "Wrong audit assignment")
        brief = one(self.db, "SELECT * FROM briefs WHERE id=?", (t["brief"],))
        body = one(self.db, "SELECT body FROM versions WHERE task=? AND revision=?", (task, revision))[0]
        if t["kind"] == "education":
            verdict, checks = education_quality.screen(self.db, t["brief"], body, domain)
        else:
            verdict, checks = screen(domain, body, brief)
        return self._record_review(actor, task, revision, sha, domain, verdict, checks)

    def _record_review(self, actor, task, revision, sha, domain, verdict, checks):
        t = self._current(task, revision, sha)
        require(domain in GATES[t["kind"]], "Domain not applicable")
        role = actor["role"]
        require(role in {"audit_" + domain, "expert_" + domain}, "Wrong review specialty")
        require(actor["id"] != t["owner"], "Self-review denied")
        stage = "expert" if role.startswith("expert_") else "simulation"
        require(verdict in {"pass", "reject", "critical"} and isinstance(checks, dict)
                and set(checks) == set(CHECKS[domain]), "Incomplete checklist")
        for value in checks.values():
            note(value)
        if stage == "expert":
            scope = one(self.db, "SELECT subjects,first_grade,last_grade FROM actors WHERE id=?", (actor["id"],))
            brief = one(self.db, "SELECT subject,grade FROM briefs WHERE id=?", (t["brief"],))
            subjects = json.loads(scope["subjects"])
            require(scope["first_grade"] <= brief["grade"] <= scope["last_grade"]
                    and (not subjects or identity(brief["subject"]) in subjects), "Outside expert scope")
            one(self.db, """SELECT 1 FROM reviews WHERE task=? AND revision=? AND domain=?
                        AND stage='simulation' AND verdict='pass'""", (task, revision, domain))
        self.db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?)",
                        (task, revision, domain, stage, actor["id"], verdict, canonical(checks)))
        if verdict != "pass":
            self._correction(task)
        if verdict == "critical":
            self._stop(actor, "Critical finding: " + domain)
        return {"stage": stage, "verdict": verdict}

    def _correction(self, task):
        self.db.execute("UPDATE tasks SET state='correction' WHERE id=?", (task,))

    def _decide(self, actor, task, revision, sha, approve, reason):
        note(reason)
        require(type(approve) is bool, "Explicit boolean decision required")
        t = self._current(task, revision, sha)
        if not approve:
            self._correction(task)
            return
        if t["kind"] == "education":
            supervision.check(self.db, task, revision)
        council.check_release(self.db, task, revision)
        for domain in GATES[t["kind"]]:
            for stage in ("simulation", "expert"):
                one(self.db, """SELECT 1 FROM reviews r JOIN actors a ON a.id=r.actor
                      WHERE task=? AND revision=? AND domain=? AND stage=? AND verdict='pass' AND a.active=1""",
                    (task, revision, domain, stage))
        self.db.execute("UPDATE tasks SET state='approved' WHERE id=?", (task,))

    def _stop(self, actor, reason):
        note(reason)
        require(not one(self.db, "SELECT stopped FROM control")[0], "Already stopped")
        self.db.execute("UPDATE control SET stopped=1,epoch=epoch+1")
        self.db.execute("UPDATE tasks SET state='failed' WHERE state='running'")

    def _clear_stop(self, actor, evidence):
        c = one(self.db, "SELECT stopped,epoch FROM control")
        require(c["stopped"], "System is active")
        self.db.execute("INSERT OR REPLACE INTO clearances VALUES(?,?,?)",
                        (c["epoch"], actor["id"], note(evidence)))

    def _restart(self, actor, reason):
        note(reason)
        c = one(self.db, "SELECT stopped,epoch FROM control")
        require(c["stopped"], "System is active")
        one(self.db, """SELECT 1 FROM clearances c JOIN actors a ON c.expert=a.id
                    WHERE c.epoch=? AND a.active=1""", (c["epoch"],))
        self.db.execute("UPDATE control SET stopped=0")


EXPERTS = {"expert_" + d for d in CHECKS}
FOUNDER = {"founder"}
MANAGEMENT = {"executive"}
WORKERS = set().union(*ELIGIBLE.values())
AUDITORS = {"audit_" + d for d in CHECKS}
EDUCATION_EVENT_FIELDS = {
    "ai_status": set(), "lesson_plan": {"task", "ai_output"},
    "submit_teacher_draft": {"task", "revision", "sha", "ai_output"},
    "preview_lesson": {"task"}, "quiz": {"task"},
    "attempt": {"task", "attempt_number", "correct", "total"}, "recommend": {"brief"},
}
ACTIONS = {
    "ai_status": {"founder", "executive", "academic", "teacher"},
    "council_adopt": FOUNDER,
    "council_scope": {"nssec_deputy"},
    "council_attest": set(SEATS) - {"nssec_deputy"},
    "preview_lesson": {"teacher"},
    "quiz": {"teacher", "assessment"}, "attempt": {"assessment"}, "recommend": {"assessment", "teacher"},
    "specialist_review": set(supervision.SPECIALTIES.values()),
    "submit_teacher_draft": {"teacher"},
    "lesson_plan": {"teacher"},
    "curriculum": FOUNDER,
    "enroll": FOUNDER, "revoke": FOUNDER, "authorize_brief": FOUNDER, "assign": MANAGEMENT,
    "depend": MANAGEMENT, "recover": MANAGEMENT, "dispatch_next": MANAGEMENT,
    "start": WORKERS, "submit": WORKERS, "fail": WORKERS,
    "screen": AUDITORS, "review": AUDITORS | EXPERTS, "decide": FOUNDER, "stop": FOUNDER | AUDITORS | EXPERTS,
    "clear_stop": {"expert_technical", "expert_security"}, "restart": FOUNDER,
}
