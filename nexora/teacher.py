"""Local teacher planning interface. The mock selects only authorized extracts."""

from typing import Protocol

from .curriculum import fields, integer, sequence
from .policy import require


class LessonProvider(Protocol):
    def select(self, catalog: dict, selections: dict) -> dict: ...


class MockTeacher:
    def select(self, catalog: dict, selections: dict) -> dict:
        return selections


def plan(catalog, selections):
    fields(selections, "explanation example_steps supported independent extension")
    activities = {}
    for name, ids in selections.items():
        items = sequence(ids, 1, 8)
        activities[name] = [
            catalog["excerpts"][integer(i, 0, len(catalog["excerpts"]) - 1)]
            for i in items
        ]
    prompts = {
        "ar": ("انظر وسمِّ", "قارن واشرح", "حلّل وعلّل"),
        "en": ("Look and name", "Compare and explain", "Analyze and justify"),
    }
    band = (catalog["grade"] - 1) // 4
    return {
        "format": "source-indexed-plan",
        "prompt": prompts[catalog["language"]][band],
        "objective": catalog["objective"],
        "grade": catalog["grade"],
        "activities": activities,
    }


def draft(engine, actor, task, selections):
    from .curriculum import get

    t = engine.task(task)
    require(
        t["owner"] == actor["id"] and t["state"] == "running",
        "Active assigned teacher required",
    )
    catalog = get(engine.db, t["brief"])
    selected = engine.lesson_provider.select(catalog.copy(), selections)
    return {
        **plan(get(engine.db, t["brief"]), selected),
        "provider": type(engine.lesson_provider).__name__,
    }
