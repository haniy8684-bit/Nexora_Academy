"""Offline simulations keyed only by a small synthetic profile number."""

from . import assessment, curriculum
from .curriculum import integer
from .policy import canonical, digest, require
from .storage import one


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS education_attempts(
      profile INTEGER, task TEXT, revision INTEGER, correct INTEGER, total INTEGER,
      attempt_number INTEGER, answer_hash TEXT NOT NULL, PRIMARY KEY(profile, task, revision, attempt_number),
      FOREIGN KEY(task,revision) REFERENCES versions(task,revision))""")


def attempt(engine, actor, task, profile, attempt_number, answers):
    integer(attempt_number, 1, 1000000)
    integer(profile, 1, 1000)
    t, questions = assessment.approved(engine, task)
    result = assessment.score(questions, answers)
    install(engine.db)
    key = profile, task, t["revision"], attempt_number
    answer_hash = digest(canonical(answers))
    previous = engine.db.execute(
        "SELECT answer_hash FROM education_attempts WHERE profile=? AND task=? AND revision=? AND attempt_number=?",
        key,
    ).fetchone()
    if previous is None:
        engine.db.execute(
            "INSERT INTO education_attempts VALUES(?,?,?,?,?,?,?)",
            (
                profile,
                task,
                t["revision"],
                result["correct"],
                result["total"],
                attempt_number,
                answer_hash,
            ),
        )
    else:
        require(previous[0] == answer_hash, "Conflicting attempt replay")
    return result


def recommend(engine, actor, brief, profile):
    integer(profile, 1, 1000)
    catalog = curriculum.get(engine.db, brief)
    install(engine.db)
    mastery = {}
    for objective in [*catalog["prerequisites"], brief]:
        if actor["role"] == "teacher":
            curriculum.check_scope(engine.db, actor["id"], objective)
        row = one(
            engine.db,
            """SELECT coalesce(sum(correct),0),coalesce(sum(total),0)
                  FROM education_attempts a JOIN tasks t ON t.id=a.task WHERE t.brief=? AND profile=?""",
            (objective, profile),
        )
        mastery[objective] = {
            "correct": row[0],
            "total": row[1],
            "mastered": row[1] > 0 and row[0] * 5 >= row[1] * 4,
        }
    gaps = [key for key, stats in mastery.items() if not stats["mastered"]]
    return {"synthetic_profile": profile, "objectives": mastery, "practice_next": gaps}
