"""Version two role catalogue and immutable release policies."""
import hashlib
import json


class Denied(ValueError):
    """The requested operation did not pass a policy or integrity check."""


def require(condition, message):
    if not condition:
        raise Denied(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def note(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 4000, "Missing or oversized text")
    return value.strip()


PRODUCTION = {
    "executive": "التنسيق التنفيذي", "academic": "الإدارة الأكاديمية",
    "curriculum": "تطوير المناهج", "research": "البحث وقياس الأثر",
    "teacher": "معلم المادة", "supervisor": "مشرف المادة",
    "assessment": "شؤون الطلاب والتقويم", "film": "الإنتاج السينمائي",
    "narration": "السرد والصوت", "animation": "التحريك والمؤثرات",
    "editing": "المونتاج", "engineering": "هندسة البرمجيات",
    "interactive": "التعلم التفاعلي", "resources": "المالية والموارد",
}
# Each required check needs a separate evidence statement in both reviews.
CHECKS = {
    "scientific": ("source_trace", "independent_solution"),
    "pedagogical": ("age_fit", "objective_assessed"),
    "linguistic": ("meaning", "terminology"),
    "cinematic": ("rights", "audiovisual_alignment"),
    "technical": ("success_and_failure", "accessibility", "resource_measurement"),
    "security": ("permissions", "synthetic_data", "external_access_blocked"),
}
DOMAINS = dict(zip(CHECKS, ("العلمي", "التربوي", "اللغوي", "السينمائي", "التقني", "الأمني"), strict=True))
ROLES = {**PRODUCTION, **{"audit_" + k: "التدقيق " + v for k, v in DOMAINS.items()}}
CORE = ("scientific", "pedagogical", "linguistic")
MEDIA = CORE + ("cinematic",)
GATES = {"lesson": CORE, "assessment": CORE, "media": MEDIA,
         "interactive": CORE + ("technical", "security"),
         "interactive_media": tuple(CHECKS), "software": ("technical", "security")}
ELIGIBLE = {
    "lesson": {"academic", "curriculum", "teacher", "supervisor", "research"},
    "assessment": {"assessment", "teacher"}, "media": {"film", "narration", "animation", "editing"},
    "interactive": {"interactive", "engineering"}, "interactive_media": {"interactive", "film", "engineering"},
    "software": {"engineering"},
}

GATES["education"] = MEDIA
ELIGIBLE["education"] = {"teacher"}
