"""Structural gates over compiled content. Academic judgments belong to reviewers."""

import json

from . import assessment, cinema, curriculum, teacher
from .policy import CHECKS, note, require


def compile_lesson(db, brief, body):
    payload = json.loads(note(body))
    curriculum.fields(payload, "selections questions scenes")
    catalog = curriculum.get(db, brief)
    plan = teacher.plan(catalog, payload["selections"])
    questions = assessment.bank(catalog, payload["questions"])
    film = cinema.storyboard(catalog, payload["scenes"], len(questions))
    return {
        "plan": plan,
        "questions": questions,
        "film": film,
        "source": catalog["source"],
        "rights": catalog["rights"],
        "source_kind": catalog["source_kind"],
    }


def screen(db, brief, body, domain):
    lesson = compile_lesson(db, brief, body)
    plan = lesson["plan"]
    film = lesson["film"]
    evidence = {
        "scientific": (lesson["source"], plan["activities"]["example_steps"]),
        "pedagogical": (plan["grade"], len(lesson["questions"])),
        "linguistic": (film["language"], plan["prompt"]),
        "cinematic": (lesson["rights"], film["duration_seconds"]),
    }
    return "pass", {
        key: "Structural evidence: " + json.dumps(value, ensure_ascii=False)
        for key, value in zip(CHECKS[domain], evidence[domain], strict=True)
    }


def preview(engine, actor, task, body):
    t = engine.task(task)
    require(
        t["owner"] == actor["id"] and t["state"] == "running",
        "Active assigned teacher required",
    )
    curriculum.check_scope(engine.db, actor["id"], t["brief"])
    return compile_lesson(engine.db, t["brief"], body)
