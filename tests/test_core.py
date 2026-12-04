import json
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import patch

from nexora.backup import restore, snapshot
from nexora.council_dashboard import council_dashboard
from nexora.dashboard import dashboard
from nexora.engine import Engine
from nexora.policy import CHECKS, GATES, ROLES, Denied
from nexora.runtime import local_root, resources
from nexora.storage import verify


def specimen(grade=4):
    return json.dumps({"screening": {
        "source_refs": ["fixture reference"], "solution_trace": "fixture steps", "grade": grade,
        "goal": "fixture", "assessment_item": "fixture item", "language_sample": "fixture text",
        "glossary": ["fixture term"], "asset_rights": ["fixture license"], "timeline_check": "fixture timing",
        "success_cases": ["fixture success"], "failure_cases": ["fixture failure"],
        "accessibility_check": "fixture keyboard test", "measured_peak_mib": 1,
        "permission_checks": ["fixture deny"], "synthetic_only": True, "external_transfers": 0}})


class CoreTest(unittest.TestCase):
    """All identities, qualifications, findings and artifacts here are synthetic fixtures."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.root = self.base / "runtime space" / "الأكاديمية"
        self.founder = secrets.token_urlsafe(32)
        Engine.initialize(self.root, "fixture-founder", self.founder, secrets.token_urlsafe(32), authorized=True)
        self.e = Engine(self.root)
        self.addCleanup(self.e.close)
        self.ceo = self.enroll("executive")["token"]
        self.teacher = self.enroll("teacher")
        self.brief = self.e.perform(self.founder, "authorize_brief", subject="بيانات اصطناعية",
                                    grade=4, track="عام", curriculum="fixture-1", goal="fixture", kind="lesson")["brief"]
        self.task = self.assign()

    def enroll(self, role, principal=None):
        token = secrets.token_urlsafe(32)
        result = self.e.perform(self.founder, "enroll", principal=principal or "fixture-" + role,
                                agent_credential=token, role=role, qualification="TEST FIXTURE ONLY",
                                subjects=["fixture", "بيانات اصطناعية"])
        return {**result, "token": token}

    def assign(self, **kw):
        return self.e.perform(self.ceo, "assign", brief=self.brief, owner=self.teacher["id"], **kw)["task"]

    def submit(self, task=None, body=None):
        task = task or self.task
        self.e.perform(self.teacher["token"], "start", task=task)
        version = self.e.perform(self.teacher["token"], "submit", task=task, body=body or specimen())
        return dict(task=task, **version)

    def review(self, who, v, domain, verdict="pass"):
        if verdict == "pass" and self.e.authenticate(who)["role"].startswith("audit_"):
            return self.e.perform(who, "screen", **v, domain=domain)
        evidence = {key: "TEST FIXTURE ONLY / " + key for key in CHECKS[domain]}
        return self.e.perform(who, "review", **v, domain=domain, verdict=verdict, checks=evidence)

    def test_role_catalog_and_academic_bounds(self):
        self.assertEqual(len(ROLES), 20)
        self.assertEqual(sum(k.startswith("audit_") for k in ROLES), 6)
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "authorize_brief", subject="X", grade=0, track="A",
                           curriculum="1", goal="X", kind="lesson")
        with self.assertRaises(Denied):
            self.e.perform(self.ceo, "assign", brief=self.brief, owner=self.enroll("audit_scientific")["id"])

    def test_unauthorized_commands_and_revocation(self):
        for token, operation in [(self.teacher["token"], "stop"), (self.ceo, "restart"),
                                 ("wrong", "enroll"), (self.founder, "publish")]:
            with self.assertRaises(Denied):
                self.e.perform(token, operation)
        self.e.perform(self.founder, "revoke", target=self.teacher["id"])
        with self.assertRaises(Denied):
            self.e.perform(self.teacher["token"], "start", task=self.task)
        self.assertEqual(self.e.db.execute("SELECT count(*) FROM events WHERE action='denied'").fetchone()[0], 5)

    def test_identity_conflict_and_self_review(self):
        with self.assertRaises(Denied):
            self.enroll("expert_scientific", " FIXTURE-TEACHER ")
        with self.assertRaises(Denied):
            self.enroll("founder", "other")
        with self.assertRaises(Denied):
            self.review(self.teacher["token"], self.submit(), "scientific")

    def test_missing_human_review_and_wrong_specialty(self):
        v = self.submit()
        audit = self.enroll("audit_scientific")["token"]
        for domain in GATES["lesson"]:
            self.review(audit if domain == "scientific" else self.enroll("audit_"+domain)["token"], v, domain)
        with self.assertRaises(Denied):
            self.review(audit, v, "linguistic")
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "decide", **v, approve=True, reason="fixture")

    def test_human_expert_subject_and_grade_scope(self):
        v = self.submit()
        self.review(self.enroll("audit_scientific")["token"], v, "scientific")
        for subject, first in [("other", 1), ("بيانات اصطناعية", 9)]:
            token = secrets.token_urlsafe(32)
            self.e.perform(self.founder, "enroll", principal=subject, role="expert_scientific",
                           agent_credential=token, qualification="fixture only", subjects=[subject], first_grade=first)
            with self.assertRaises(Denied):
                self.review(token, v, "scientific")

    def test_dependency_cycles_and_atomic_assignment(self):
        b = self.assign(prerequisites=[self.task])
        c = self.assign(prerequisites=[b])
        for target in (self.task, c):
            with self.assertRaises(Denied):
                self.e.perform(self.ceo, "depend", task=self.task, prerequisite=target)
        with self.assertRaises(Denied):
            self.assign(prerequisites=["missing"])
        self.assertEqual(self.e.db.execute("SELECT count(*) FROM tasks").fetchone()[0], 3)
        with self.assertRaises(Denied):
            self.e.perform(self.teacher["token"], "start", task=c)

    def test_invalid_transition_and_recovery_across_reopen(self):
        with self.assertRaises(Denied):
            self.e.perform(self.teacher["token"], "submit", task=self.task, body="fixture")
        self.e.perform(self.ceo, "dispatch_next")
        self.e.perform(self.teacher["token"], "fail", task=self.task, reason="fixture interruption")
        with closing(Engine(self.root)) as reopened:
            self.assertEqual(reopened.task(self.task)["state"], "failed")
            reopened.perform(self.ceo, "recover", task=self.task, reason="checked local fixture")
            self.assertEqual(reopened.perform(self.ceo, "dispatch_next")["task"], self.task)

    def test_stop_survives_session_and_requires_independent_clearance(self):
        expert = self.enroll("expert_security")["token"]
        self.e.perform(self.ceo, "dispatch_next")
        self.e.perform(self.founder, "stop", reason="fixture")
        with closing(Engine(self.root)) as other:
            self.assertEqual(other.task(self.task)["state"], "failed")
            for token, action in [(self.ceo, "dispatch_next"), (self.founder, "restart")]:
                with self.assertRaises(Denied):
                    other.perform(token, action, reason="fixture")
        self.e.perform(expert, "clear_stop", evidence="fixture check")
        self.e.perform(self.founder, "restart", reason="fixture")
        self.e.perform(self.founder, "stop", reason="second incident")
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "restart", reason="stale clearance")

    def test_correction_is_new_version_and_invalidates_reviews(self):
        v = self.submit()
        aud = self.enroll("audit_scientific")["token"]
        self.review(aud, v, "scientific", "reject")
        self.assertEqual(self.e.task(self.task)["state"], "correction")
        v2 = self.submit(body="revised synthetic specimen")
        self.assertNotEqual(v["sha"], v2["sha"])
        with self.assertRaises(Denied):
            self.review(aud, v, "scientific")
        expert = self.enroll("expert_scientific")["token"]
        with self.assertRaises(Denied):
            self.review(expert, v2, "scientific")
        history = self.e.inspect(self.teacher["token"], self.task)
        self.assertEqual(len(history["versions"]), 2)
        self.assertEqual(history["reviews"][0]["verdict"], "reject")

    def test_critical_finding_stops_pipeline(self):
        self.review(self.enroll("audit_scientific")["token"], self.submit(), "scientific", "critical")
        self.assertEqual(self.e.db.execute("SELECT stopped FROM control").fetchone()[0], 1)

    def test_all_six_domains_and_founder_release(self):
        media = self.enroll("interactive")
        brief = self.e.perform(self.founder, "authorize_brief", subject="fixture", grade=12, track="fixture",
                               curriculum="fixture", goal="fixture", kind="interactive_media")["brief"]
        task = self.e.perform(self.ceo, "assign", brief=brief, owner=media["id"])["task"]
        child = self.assign(prerequisites=[task])
        self.e.perform(media["token"], "start", task=task)
        v = dict(task=task, **self.e.perform(media["token"], "submit", task=task, body=specimen(12)))
        for d in CHECKS:
            self.review(self.enroll("audit_"+d)["token"], v, d)
            self.review(self.enroll("expert_"+d)["token"], v, d)
        with self.assertRaises(Denied):
            self.e.perform(self.ceo, "decide", **v, approve=True, reason="fixture")
        self.e.perform(self.founder, "decide", **v, approve=True, reason="SYNTHETIC TEST ONLY")
        self.assertIn(child, [r[0] for r in self.e.ready()])
        self.assertEqual(self.e.task(task)["state"], "approved")

    def test_founder_rejection_and_incomplete_checks(self):
        v = self.submit()
        with self.assertRaises(Denied):
            self.e.perform(self.enroll("audit_scientific")["token"], "review", **v,
                           domain="scientific", verdict="pass", checks={})
        self.e.perform(self.founder, "decide", **v, approve=False, reason="fixture finding")
        self.assertEqual(self.e.task(self.task)["state"], "correction")

    def test_log_tampering_fails_closed(self):
        self.e.db.execute("UPDATE events SET detail='{}' WHERE seq=2")
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "stop", reason="fixture")
        with self.assertRaises(Denied):
            snapshot(self.e, self.founder, self.base / "snapshots")

    def test_log_truncation(self):
        self.e.db.execute("DELETE FROM events WHERE seq=(SELECT MAX(seq) FROM events)")
        with self.assertRaises(Denied):
            verify(self.e.db)

    def test_version_and_state_tampering(self):
        self.submit()
        self.e.db.execute("UPDATE versions SET body='different'")
        with self.assertRaises(Denied):
            verify(self.e.db)

    def test_forged_task_state(self):
        self.e.db.execute("UPDATE tasks SET state='approved'")
        with self.assertRaises(Denied):
            verify(self.e.db)

    def test_portable_paths_and_no_live_cloud_database(self):
        self.assertEqual(local_root(self.root), self.root.resolve())
        for parser in (PureWindowsPath, PurePosixPath):
            self.assertEqual(parser("portable folder", "core.sqlite3").name, "core.sqlite3")
        with self.assertRaises(Denied):
            local_root("//server/share/runtime")
        for dest in (self.root, self.root.parent, self.root / "backups"):
            with self.assertRaises(Denied):
                local_root(self.root, dest)
        self.assertGreater(resources(self.root)["free_disk_bytes"], 0)

    def test_consistent_backup_restore_and_no_overwrite(self):
        v = self.submit()
        stash = self.base / "drive simulation"
        info = snapshot(self.e, self.founder, stash)
        new = self.base / "fresh runtime"
        restore(new, info["folder"], info["sha256"], self.founder)
        with closing(Engine(new)) as copy:
            self.assertEqual(copy.inspect(self.founder, self.task)["versions"][0]["sha"], v["sha"])
            self.assertEqual(copy.db.execute("SELECT stopped FROM control").fetchone()[0], 1)
            verify(copy.db)
        with self.assertRaises(Denied):
            restore(new, info["folder"], info["sha256"], self.founder)

    def test_corrupted_incomplete_or_unauthorized_backup(self):
        dest = self.base / "backup"
        with self.assertRaises(Denied):
            snapshot(self.e, self.ceo, dest)
        info = snapshot(self.e, self.founder, dest)
        folder, new = Path(info["folder"]), self.base / "new-runtime"
        for pin, token in [("invalid", self.founder), (info["sha256"], self.ceo)]:
            with self.assertRaises(Denied):
                restore(new, folder, pin, token)
        with (folder / "snapshot.sqlite3").open("ab") as f:
            f.write(b"damaged")
        with self.assertRaises(Denied):
            restore(new, folder, info["sha256"], self.founder)
        with self.assertRaises(FileNotFoundError):
            restore(new, dest / "unfinished", info["sha256"], self.founder)
        self.assertFalse((new / "core.sqlite3").exists())

    def test_two_schedulers_cannot_claim_same_capacity(self):
        self.assign()
        def claim(_):
            with closing(Engine(self.root)) as engine:
                try:
                    return engine.perform(self.ceo, "dispatch_next")["task"]
                except Denied:
                    return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_dashboard_escaped_and_inspection_restricted(self):
        self.e.perform(self.founder, "authorize_brief", subject="<b>X</b>", grade=3, track="a",
                       curriculum="fixture", goal="fixture", kind="lesson")
        page = dashboard(self.e, self.founder)
        self.assertIn('dir="rtl"', page)
        self.assertIn("&lt;b&gt;X&lt;/b&gt;", page)
        self.assertNotIn(self.teacher["token"], page)
        with self.assertRaises(Denied):
            self.e.inspect(self.enroll("teacher", "other-teacher")["token"], self.task)
        with self.assertRaises(Denied):
            dashboard(self.e, self.teacher["token"])

    def test_heavy_work_headroom(self):
        heavy = self.assign(estimated_mib=2**30)
        with self.assertRaises(Denied):
            self.e.perform(self.teacher["token"], "start", task=heavy)
        with self.assertRaises(Denied):
            self.e.perform(self.ceo, "dispatch_next", estimated_mib=2**40)
        self.assertEqual(self.e.task(self.task)["state"], "queued")

    def test_invalid_command_types_leave_only_a_denial(self):
        for operation in ([], {}, None):
            with self.assertRaises(Denied):
                self.e.perform(self.founder, operation)
        for credential in (None, "", 123):
            with self.assertRaises(Denied):
                self.e.perform(credential, "stop", reason="fixture")
        self.assertEqual(self.e.db.execute("SELECT stopped FROM control").fetchone()[0], 0)
        events = self.e.db.execute("SELECT detail FROM events WHERE action='denied' ORDER BY seq").fetchall()
        self.assertEqual([json.loads(row[0])["operation"] for row in events], ["unknown"] * 3 + ["stop"] * 3)
        verify(self.e.db)

    def test_invalid_expert_checklists_and_adoption_of_academic_task(self):
        v = self.submit()
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "council_adopt", task=self.task, reason="fixture")
        audit = self.enroll("audit_scientific")["token"]
        for verdict, checks in (("unknown", {}), ("reject", []), ("critical", {})):
            with self.assertRaises(Denied):
                self.e.perform(audit, "review", **v, domain="scientific", verdict=verdict, checks=checks)
        self.assertEqual(self.e.task(self.task)["state"], "review")
        self.assertEqual(self.e.db.execute("SELECT count(*) FROM reviews").fetchone()[0], 0)

    def test_receipt_write_failure_rolls_back_and_secrets_stay_out_of_audit(self):
        with (
            patch.object(self.e, "authenticate", side_effect=OSError("synthetic disk failure")),
            self.assertRaises(OSError),
        ):
            self.e.perform(self.founder, "stop", reason="fixture")
        self.assertEqual(self.e.db.execute("SELECT stopped FROM control").fetchone()[0], 0)
        # Exercise the dispatcher's redaction contract for a handler returning a credential.
        sentinel = secrets.token_urlsafe()
        with patch.object(self.e, "_dispatch_next", return_value={"token": sentinel, "task": self.task}):
            self.e.perform(self.ceo, "dispatch_next")
        detail = self.e.db.execute("SELECT detail FROM events ORDER BY seq DESC LIMIT 1").fetchone()[0]
        self.assertNotIn(sentinel, detail)
        self.assertEqual(json.loads(detail)["task"], self.task)
        verify(self.e.db)

    def test_missing_audit_sequence_detected_before_action(self):
        self.e.db.execute("DELETE FROM events WHERE seq=2")
        with self.assertRaisesRegex(Denied, "Broken audit chain"):
            self.e.perform(self.founder, "stop", reason="fixture")
        self.assertEqual(self.e.db.execute("SELECT stopped FROM control").fetchone()[0], 0)

    def test_empty_council_dashboard_is_read_only_before_first_software_case(self):
        head = verify(self.e.db)
        page = council_dashboard(self.e, self.founder)
        self.assertIn("لا توجد قضايا متاحة", page)
        self.assertNotIn(self.task, page)
        self.assertIsNone(self.e.db.execute("SELECT 1 FROM sqlite_master WHERE name='nssec_cases'").fetchone())
        self.assertEqual(verify(self.e.db), head)

    def test_revoked_clearance_cannot_restart_current_epoch(self):
        expert = self.enroll("expert_security")
        with self.assertRaises(Denied):
            self.e.perform(expert["token"], "clear_stop", evidence="fixture")
        self.e.perform(self.founder, "stop", reason="fixture")
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "clear_stop", evidence="self-clearance")
        self.e.perform(expert["token"], "clear_stop", evidence="fixture")
        self.e.perform(self.founder, "revoke", target=expert["id"])
        with self.assertRaises(Denied):
            self.e.perform(self.founder, "restart", reason="revoked clearance")
        self.assertEqual(self.e.db.execute("SELECT stopped FROM control").fetchone()[0], 1)
        verify(self.e.db)
