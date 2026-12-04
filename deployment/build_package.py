"""Build a reproducible, allowlisted upload archive. No workspace traversal or credentials."""
import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "nexora/ai_providers.py", "tests/test_phase05_ai.py", "deployment/audit_offline.py",
    "nexora/curriculum.py",
    "nexora/teacher.py",
    "nexora/supervision.py",
    "nexora/assessment.py",
    "nexora/adaptive.py",
    "nexora/cinema.py",
    "nexora/education_quality.py",
    "tests/test_education.py",
    "deployment/requirements-qa.txt",
    "docs/PHASE_04_ENGINE.md", "docs/PHASE_05_CHECKPOINT.md",
    "AGENTS.md", "README.md", "docs/PHASE_03_AR.md", "docs/SECURITY_RECOVERY_AR.md",
    "docs/governance/ORGANIZATION.md", "docs/governance/AUTHORITY_MATRIX.md",
    "docs/governance/ROLES_AND_RESPONSIBILITIES.md", "docs/governance/ORGANIZATION_AR.html",
    "docs/governance/ORGANIZATION_V2_AR.html",
    "nexora/__init__.py", "nexora/__main__.py", "nexora/policy.py", "nexora/engine.py",
    "nexora/storage.py", "nexora/runtime.py", "nexora/quality.py", "nexora/dashboard.py",
    "nexora/dashboard_ar.html", "nexora/backup.py", "tests/test_core.py", "tests/test_delivery.py",
    "nexora/security.py", "nexora/cloud.py", "tests/test_security.py",
    "nexora/council.py", "nexora/council_roles.py", "tests/test_council.py", "docs/governance/NSSEC_AR.md",
    "nexora/council_dashboard.py", "nexora/council_dashboard_ar.html",
    "docs/NSSEC_ARCHITECTURE_AR.html", "docs/NSSEC_AUTHORITY_MATRIX_AR.html",
    "colab/Nexora_Bootstrap.ipynb", "deployment/build_package.py", "deployment/measure_coverage.py",
    "deployment/critical_branches.py", "tests/test_hardening.py", "deployment/coverage.ini",
)


def build(output):
    members = {}
    for name in FILES:
        p = ROOT / name
        if p.is_symlink() or not p.resolve().is_relative_to(ROOT):
            raise ValueError("Unexpected source location")
        members[name] = p.read_bytes()
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in members.items()}
    members["MANIFEST.json"] = json.dumps(hashes, sort_keys=True, indent=2).encode()
    with tempfile.TemporaryFile() as stream:
        with ZipFile(stream, "w") as archive:
            for name, data in members.items():
                item = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                item.compress_type = ZIP_DEFLATED
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                archive.writestr(item, data)
        with ZipFile(stream) as archive:
            if archive.testzip() or any(archive.read(k) != v for k, v in members.items()):
                raise ValueError("Archive verification failed")
        stream.seek(0)
        data = stream.read()
    with Path(output).open("xb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "deployment/Nexora_Engine_Phase05.zip")
    print(build(parser.parse_args().output))
