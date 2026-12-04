"""Immutable, founder-scoped curriculum objectives backed by existing briefs."""

import json
import re

from .policy import canonical, note, require
from .storage import one


def fields(data, keys):
    require(
        isinstance(data, dict) and set(data) == set(keys.split()),
        "Unexpected or missing fields",
    )


def integer(value, low, high):
    require(
        type(value) is int and low <= value <= high, "Integer outside allowed range"
    )
    return value


def sequence(value, low, high):
    require(isinstance(value, list) and low <= len(value) <= high, "Invalid list size")
    return value


def get(db, brief):
    note(brief)
    row = one(
        db, "SELECT curriculum FROM briefs WHERE id=? AND kind='education'", (brief,)
    )
    return json.loads(row[0])


def authorize(engine, actor, catalog):
    fields(
        catalog,
        "country system year edition grade semester subject unit lesson objective language "
        "publisher rights source source_kind page_start page_end excerpts prerequisites supersedes",
    )
    for key in (
        "system",
        "edition",
        "subject",
        "unit",
        "lesson",
        "objective",
        "publisher",
        "rights",
        "source",
    ):
        note(catalog[key])
    require(
        isinstance(catalog["country"], str)
        and re.fullmatch("[A-Z]{2}", catalog["country"]),
        "Use a country code such as JO",
    )
    require(catalog["language"] in ("ar", "en"), "Unsupported language")
    require(catalog["source_kind"] in ("synthetic", "official"), "Unknown provenance")
    if catalog["source_kind"] == "official":
        require(
            re.fullmatch(
                r"https://[A-Za-z0-9.-]+/[A-Za-z0-9_./%~-]*", catalog["source"]
            ),
            "Official references require HTTPS without embedded credentials or query parameters",
        )
    integer(catalog["year"], 1900, 2200)
    grade = integer(catalog["grade"], 1, 12)
    integer(catalog["semester"], 1, 4)
    start = integer(catalog["page_start"], 1, 100000)
    end = integer(catalog["page_end"], start, 100000)
    for entry in sequence(catalog["excerpts"], 1, 64):
        fields(entry, "text page")
        note(entry["text"])
        integer(entry["page"], start, end)
    for parent in sequence(catalog["prerequisites"], 0, 32):
        previous = get(engine.db, parent)
        require(
            previous["country"] == catalog["country"]
            and previous["system"] == catalog["system"],
            "Prerequisite outside system",
        )
    revision = 1
    if catalog["supersedes"] is not None:
        previous = get(engine.db, catalog["supersedes"])
        for key in ("country", "system", "subject", "grade"):
            require(previous[key] == catalog[key], "Revision scope mismatch")
        revision = previous["revision"] + 1
    record = dict(catalog, revision=revision)
    return engine._create_brief(
        actor,
        catalog["subject"],
        grade,
        catalog["system"],
        canonical(record),
        catalog["objective"],
        "education",
    )


def check_scope(db, actor_id, brief):
    """Empty subject scope retains the historical all-subject assignment."""
    from .engine import identity

    scope = one(db, """SELECT a.subjects,a.first_grade,a.last_grade,b.subject,b.grade
                       FROM actors a JOIN briefs b ON b.id=? WHERE a.id=?""", (brief, actor_id))
    subjects = json.loads(scope["subjects"])
    require(scope["first_grade"] <= scope["grade"] <= scope["last_grade"]
            and (not subjects or identity(scope["subject"]) in subjects),
            "Outside curriculum scope")
