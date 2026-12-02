"""Offline screening of declared synthetic evidence. Expert judgment is a separate gate."""
import json

from .policy import CHECKS


def screen(domain, body, brief):
    """Evaluate observable structure and declared fixture measurements only."""
    try:
        packet = json.loads(body)
    except ValueError:
        packet = None
    data = packet.get("screening", {}) if isinstance(packet, dict) else {}
    if not isinstance(data, dict):
        data = {}

    def texts(key):
        values = data.get(key)
        return isinstance(values, list) and bool(values) and all(
            isinstance(value, str) and value.strip() for value in values)

    def present(key):
        return isinstance(data.get(key), str) and bool(data[key].strip())

    def counted_zero(key):
        return type(data.get(key)) is int and data[key] == 0

    if domain == "scientific":
        passed = [texts("source_refs"), present("solution_trace")]
    elif domain == "pedagogical":
        passed = [data.get("grade") == brief["grade"] and type(data.get("grade")) is int,
                  data.get("goal") == brief["goal"] and present("assessment_item")]
    elif domain == "linguistic":
        passed = [present("language_sample"), texts("glossary")]
    elif domain == "cinematic":
        passed = [texts("asset_rights"), present("timeline_check")]
    elif domain == "technical":
        passed = [texts("success_cases") and texts("failure_cases"), present("accessibility_check"),
                  type(data.get("measured_peak_mib")) is int and data["measured_peak_mib"] > 0]
    elif domain == "security":
        passed = [texts("permission_checks"), data.get("synthetic_only") is True,
                  counted_zero("external_transfers")]
    else:
        raise ValueError("Unknown screening domain")
    checks = {name: "فحص بنية الدليل المقدم: " + ("مستوفى" if ok else "ناقص أو غير مطابق")
              for name, ok in zip(CHECKS[domain], passed, strict=True)}
    return ("pass" if all(passed) else "reject"), checks
