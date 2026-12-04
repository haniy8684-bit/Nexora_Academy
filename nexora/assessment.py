"""Objective-local question bank with source-indexed prompts, choices and rationales."""

import json

from .curriculum import check_scope, fields, integer, sequence
from .policy import require
from .storage import one


def bank(catalog, questions):
    excerpts = catalog["excerpts"]
    result = []
    for q in sequence(questions, 1, 16):
        fields(q, "prompt choices answer rationale difficulty")
        choices = [
            excerpts[integer(i, 0, len(excerpts) - 1)]
            for i in sequence(q["choices"], 2, 6)
        ]
        require(len({c["text"] for c in choices}) == len(choices), "Duplicate choices")
        result.append(
            {
                "prompt": excerpts[integer(q["prompt"], 0, len(excerpts) - 1)],
                "choices": choices,
                "answer": integer(q["answer"], 0, len(choices) - 1),
                "explanation": excerpts[integer(q["rationale"], 0, len(excerpts) - 1)],
                "difficulty": integer(q["difficulty"], 1, 3),
                "objective": catalog["objective"],
            }
        )
    return result


def approved(engine, task):
    from .curriculum import get

    t = engine.task(task)
    require(
        t["kind"] == "education" and t["state"] == "approved",
        "Approved lesson required",
    )
    version = one(
        engine.db,
        "SELECT body FROM versions WHERE task=? AND revision=?",
        (task, t["revision"]),
    )
    return t, bank(get(engine.db, t["brief"]), json.loads(version[0])["questions"])


def quiz(engine, actor, task):
    t, questions = approved(engine, task)
    if actor["role"] == "teacher":
        check_scope(engine.db, actor["id"], t["brief"])
    return {
        "questions": [
            {k: q[k] for k in ("prompt", "choices", "difficulty", "objective")}
            for q in questions
        ]
    }


def score(questions, answers):
    sequence(answers, len(questions), len(questions))
    correct = 0
    feedback = []
    for q, choice in zip(questions, answers, strict=True):
        matched = integer(choice, 0, len(q["choices"]) - 1) == q["answer"]
        correct += matched
        feedback.append({"correct": matched, "explanation": q["explanation"]})
    return {"correct": correct, "total": len(questions), "feedback": feedback}
