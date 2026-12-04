"""Local teacher planning interface. The mock selects only authorized extracts."""

from copy import deepcopy
from typing import Protocol

from . import curriculum
from .ai_providers import AIProviderRouter, ControlledMockProvider, Selection
from .curriculum import fields, integer, sequence
from .policy import Denied, canonical, require


class LessonProvider(Protocol):
    def select(self, catalog: dict, selections: dict) -> dict: ...


class MockTeacher:
    def __init__(self, router=None):
        require(
            router is None or type(router) is AIProviderRouter,
            "Bundled offline router required",
        )
        self.router = (
            router
            if router is not None
            else AIProviderRouter((ControlledMockProvider(),))
        )

    def propose(self, catalog: dict, selections: dict) -> Selection:
        return self.router.propose(catalog, selections)

    def select(self, catalog: dict, selections: dict) -> dict:
        return self.propose(catalog, selections).indices

    def status(self) -> dict:
        return self.router.status()


class MathematicsTeacher(MockTeacher):
    """Local simulation for an authorized Jordanian grade 1–12 math objective."""

    def propose(self, catalog: dict, selections: dict) -> Selection:
        require(
            isinstance(catalog, dict) and catalog.get("country") == "JO",
            "Mathematics agent is limited to Jordan",
        )
        require(
            isinstance(catalog.get("subject"), str)
            and catalog["subject"].strip().casefold()
            in {"رياضيات", "الرياضيات", "mathematics", "math"},
            "Mathematics curriculum required",
        )
        integer(catalog.get("grade"), 1, 12)
        return super().propose(catalog, selections)


def legacy_label():
    return {
        "provider": "local-adapter",
        "kind": "unverified",
        "real_ai": False,
        "fallback": False,
    }


def status(engine, actor):
    provider = engine.lesson_provider
    if type(provider) in (MockTeacher, MathematicsTeacher):
        return provider.status()
    return {
        "real_ai_authorized": False,
        "external_expenditure_enabled": False,
        "providers": [legacy_label()],
        "last": None,
    }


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
    t = engine.task(task)
    require(
        t["owner"] == actor["id"] and t["state"] == "running",
        "Active assigned teacher required",
    )
    catalog = curriculum.get(engine.db, t["brief"])
    curriculum.check_scope(engine.db, actor["id"], t["brief"])
    # Keep the authorized catalog separate from the copy handed to the adapter.
    plan(catalog, selections)
    args = deepcopy(catalog), deepcopy(selections)
    provider = engine.lesson_provider
    if type(provider) in (MockTeacher, MathematicsTeacher):
        selected = provider.propose(*args)
    else:
        selected = Selection(provider.select(*args), legacy_label())
    return {
        **plan(catalog, selected.indices),
        "selections": selected.indices,
        "provider": type(provider).__name__,
        "ai_output": selected.provenance,
        "source": catalog["source"],
        "source_kind": catalog["source_kind"],
        "rights": catalog["rights"],
    }


def submit_draft(engine, actor, task, selections, questions, scenes):
    proposal = draft(engine, actor, task, selections)
    try:
        body = canonical(
            {
                "selections": proposal["selections"],
                "questions": questions,
                "scenes": scenes,
            }
        )
    except ValueError as error:
        raise Denied("Lesson must contain valid JSON values") from error
    version = engine._submit(actor, task, body)
    return {**version, "ai_output": proposal["ai_output"]}
