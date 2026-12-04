"""Local, synthetic examples exercising the normal authenticated NSSEC entry points."""
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from nexora.backup import restore, snapshot
from nexora.council_dashboard import council_dashboard
from nexora.council_roles import MANDATORY, PROPOSED, SEATS, STAGES, charter
from nexora.engine import ACTIONS, Engine
from nexora.policy import CHECKS, Denied, canonical
from nexora.storage import event, transaction, verify


class CouncilTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.founder = secrets.token_urlsafe()
        Engine.initialize(self.root/"live", "fixture-founder", self.founder, secrets.token_urlsafe(), authorized=True)
        self.engine = Engine(self.root/"live")
        self.addCleanup(self.engine.close)
        self.ids, self.tokens = {}, {}
        for role in ["executive", "engineering", "nssec_deputy", *sorted(MANDATORY),
                     "nssec_python", "audit_technical", "audit_security", "expert_technical", "expert_security"]:
            self.enroll(role, role)
        brief = self.engine.perform(self.founder, "authorize_brief", subject="software", grade=1, track="test",
                                    goal="test", curriculum="fixture", kind="software")["brief"]
        self.task = self.act("executive", "assign", brief=brief, owner=self.ids["engineering"])["task"]
        self.roster = {role: self.ids[role] for role in MANDATORY | {"nssec_python"}}
        self.submit()

    def enroll(self, role, name):
        token = secrets.token_urlsafe()
        self.ids[name] = self.engine.perform(self.founder, "enroll", role=role, principal=name,
                                             qualification="Synthetic fixture only", agent_credential=token)["id"]
        self.tokens[name] = token

    def act(self, who, operation, **inputs):
        return self.engine.perform(self.tokens[who], operation, **inputs)

    def submit(self):
        self.act("engineering", "start", task=self.task)
        body = canonical({"screening": {"success_cases": ["fixture"], "failure_cases": ["fixture"],
                         "accessibility_check": "fixture", "measured_peak_mib": 1,
                         "permission_checks": ["fixture"], "synthetic_only": True, "external_transfers": 0}})
        self.version = self.act("engineering", "submit", task=self.task, body=body)

    def plan(self, roster=None):
        self.act("nssec_deputy", "council_scope", task=self.task, **self.version,
                 roster=self.roster if roster is None else roster, rationale="fixture scope")

    def attest(self, role, verdict="pass"):
        self.act(role, "council_attest", task=self.task, **self.version, verdict=verdict, evidence="fixture record")

    def human_gates(self):
        for domain in ("technical", "security"):
            self.act("audit_"+domain, "screen", task=self.task, **self.version, domain=domain)
            self.act("expert_"+domain, "review", task=self.task, **self.version, domain=domain, verdict="pass",
                     checks={k: "synthetic expert evidence" for k in CHECKS[domain]})

    def release(self):
        self.engine.perform(self.founder, "decide", task=self.task, **self.version, approve=True, reason="fixture")

    def stage(self, stage):
        for role in self.roster:
            if SEATS[role].stage == stage:
                self.attest(role)

    def test_charter_has_resolvable_hierarchy_and_limits(self):
        self.assertEqual(len(charter()), 25)
        for key, spec in charter().items():
            self.assertTrue(spec["evidence"] and spec["restriction"] and spec["permissions"])
            seen = set()
            while key != "founder":
                self.assertNotIn(key, seen)
                seen.add(key)
                key = SEATS[key].reports_to

    def test_founder_requires_both_sets_of_gates(self):
        self.plan()
        self.human_gates()
        with self.assertRaises(Denied):
            self.release()
        for stage in STAGES:
            self.stage(stage)
        self.release()
        self.assertEqual(self.engine.task(self.task)["state"], "approved")

    def test_council_alone_cannot_approve_or_publish(self):
        self.plan()
        for stage in STAGES:
            self.stage(stage)
        with self.assertRaises(Denied):
            self.release()
        with self.assertRaises(Denied):
            self.act("nssec_chair", "decide", task=self.task, **self.version, approve=True, reason="fixture")
        with self.assertRaises(Denied):
            self.act("nssec_release", "publish", task=self.task)

    def test_wrong_member_and_incomplete_or_duplicate_plan(self):
        with self.assertRaises(Denied):
            self.plan({**self.roster, "nssec_review_b": {"id": self.ids["nssec_review_b"]}})
        with self.assertRaises(Denied):
            self.plan({k: v for k,v in self.roster.items() if k != "nssec_review_b"})
        with self.assertRaises(Denied):
            self.plan({**self.roster, "nssec_review_b": self.ids["nssec_review_a"]})
        self.plan()
        with self.assertRaises(Denied):
            self.plan()
        self.enroll("nssec_python", "other")
        with self.assertRaises(Denied):
            self.attest("other")
        with self.assertRaises(Denied):
            self.engine.inspect(self.tokens["other"], self.task)
        with self.assertRaises(Denied):
            self.attest("engineering")

    def test_order_blind_review_and_correction(self):
        self.plan()
        with self.assertRaises(Denied):
            self.attest("nssec_release")
        self.stage("engineering")
        self.stage("testing")
        self.attest("nssec_review_a")
        report = self.engine.inspect(self.tokens["nssec_review_b"], self.task)["council"]
        self.assertFalse(any(row["role"] == "nssec_review_a" for row in report["findings"]))
        self.attest("nssec_review_b", "reject")
        old = self.version.copy()
        self.submit()
        with self.assertRaises(Denied):
            self.act("nssec_review_a", "council_attest", task=self.task, **old, verdict="pass", evidence="old")
        with self.assertRaises(Denied):
            self.attest("nssec_review_b")
        self.assertEqual(self.version["revision"], old["revision"]+1)
        past = self.engine.inspect(self.founder, self.task)["previous_council"]
        self.assertTrue(any(f["verdict"] == "reject" for f in past[0]["findings"]))

    def test_every_scoped_specialty_must_sign_in_its_own_stage(self):
        for role in SEATS:
            if role not in self.ids:
                self.enroll(role, role)
                self.roster[role] = self.ids[role]
        self.assertEqual({k for k,v in charter().items() if v["proposed_title"]}, PROPOSED)
        self.plan()
        self.human_gates()
        for stage in STAGES:
            self.stage(stage)
        self.release()
        self.assertEqual(len(self.engine.inspect(self.founder, self.task)["council"]["findings"]), 24)

    def test_revocation_and_emergency_stop(self):
        self.plan()
        self.stage("engineering")
        self.engine.perform(self.founder, "revoke", target=self.ids["nssec_architect"])
        with self.assertRaises(Denied):
            self.attest("nssec_unit")
        self.engine.perform(self.founder, "stop", reason="synthetic")
        with self.assertRaises(Denied):
            self.attest("nssec_unit", "reject")

    def test_snapshot_and_integrity(self):
        self.plan()
        self.stage("engineering")
        info = snapshot(self.engine, self.founder, self.root/"backups")
        restore(self.root/"next", info["folder"], info["sha256"], self.founder)
        with closing(Engine(self.root/"next")) as restored:
            record = restored.inspect(self.founder, self.task)["council"]
            self.assertEqual(len(record["findings"]), 2)
            verify(restored.db)
        self.engine.db.execute("UPDATE nssec_findings SET evidence='changed'")
        with self.assertRaises(Denied):
            verify(self.engine.db)

    def test_permissions_match_dispatch_for_all_25_seats(self):
        for role, seat in SEATS.items():
            with self.subTest(role=role):
                allowed = {action for action, authorized in ACTIONS.items() if role in authorized}
                self.assertEqual(allowed, set(seat.permissions) - {"inspect", "council-dashboard"})
                self.assertFalse(allowed & {"decide", "restart", "enroll", "review", "submit", "publish"})

    def test_release_blocks_duplicate_and_revoked_signatures(self):
        self.plan()
        self.human_gates()
        for stage in STAGES:
            self.stage(stage)
        with self.assertRaises(Denied):
            self.attest("nssec_review_a")
        self.engine.perform(self.founder, "revoke", target=self.ids["nssec_review_b"])
        with self.assertRaises(Denied):
            self.release()
        self.assertEqual(self.engine.task(self.task)["state"], "review")

    def test_dashboard_scope_escape_and_blinding(self):
        self.plan()
        self.stage("engineering")
        self.stage("testing")
        evidence = "<strong>private-review-fixture</strong>"
        self.act("nssec_review_a", "council_attest", task=self.task, **self.version, verdict="pass", evidence=evidence)
        def render(who):
            return council_dashboard(self.engine, self.tokens[who])
        self.assertNotIn("private-review-fixture", render("nssec_review_b"))
        self.assertIn("محجوب", render("nssec_review_b"))
        self.enroll("nssec_python", "other")
        self.assertNotIn(self.task, render("other"))
        with self.assertRaises(Denied):
            render("engineering")
        self.attest("nssec_review_b")
        view = render("nssec_review_b")
        self.assertIn("&lt;strong&gt;private-review-fixture", view)
        self.assertNotIn(evidence, view)
        self.assertNotIn("محجوب", view)
        self.assertIn("مراجعة الخبير · البوابة الأمنية: معلّق", view)
        self.human_gates()
        self.assertIn("مراجعة الخبير · البوابة الأمنية: مكتمل", render("nssec_chair"))

    def test_dashboard_cli_requires_auth_and_refuses_overwrite(self):
        output = self.root / "council.html"
        cmd = [sys.executable, "-B", "-m", "nexora", "--runtime", str(self.root/"live"),
               "council-dashboard", str(output)]
        def invoke(token):
            return subprocess.run(cmd, env={**os.environ, "NEXORA_TOKEN": token}, capture_output=True, check=False,
                                  cwd=Path(__file__).resolve().parents[1]).returncode
        self.assertNotEqual(invoke("invalid"), 0)
        self.assertFalse(output.exists())
        self.assertEqual(invoke(self.founder), 0)
        page = output.read_text(encoding="utf-8")
        self.assertIn(self.task, page)
        self.assertIn("لم تُسجّل خطة", page)
        self.assertNotEqual(invoke(self.founder), 0)
        self.assertEqual(output.read_text(encoding="utf-8"), page)

    def test_changed_digest_and_withdrawn_planner_cannot_authorize_release(self):
        wrong = {**self.version, "sha": "0" * 64}
        with self.assertRaises(Denied):
            self.act("nssec_deputy", "council_scope", task=self.task, **wrong, roster=self.roster, rationale="fixture")
        self.plan()
        self.human_gates()
        for stage in STAGES:
            self.stage(stage)
        self.engine.perform(self.founder, "revoke", target=self.ids["nssec_deputy"])
        with self.assertRaises(Denied):
            self.release()

    def test_scope_rejects_malformed_inputs_and_stale_or_closed_versions(self):
        for roster in ([], {**self.roster, "unknown": "fixture"},
                       {**self.roster, "nssec_deputy": self.ids["nssec_deputy"]}):
            with self.subTest(roster_type=type(roster)), self.assertRaises(Denied):
                self.plan(roster)
        for revision in (True, 1.0, 2):
            with self.subTest(revision=revision), self.assertRaises(Denied):
                self.act("nssec_deputy", "council_scope", task=self.task, sha=self.version["sha"],
                         revision=revision, roster=self.roster, rationale="fixture")
        self.assertIsNone(self.engine.inspect(self.founder, self.task)["council"]["plan"])
        self.plan()
        with self.assertRaises(Denied):
            self.attest("nssec_architect", "undecided")
        self.attest("nssec_architect", "reject")
        with self.assertRaises(Denied):
            self.attest("nssec_python", "pass")
        self.assertEqual(self.engine.task(self.task)["state"], "correction")

    def test_assigned_visibility_with_two_cases_withdrawal_and_emergency(self):
        brief = self.engine.task(self.task)["brief"]
        second = self.act("executive", "assign", brief=brief, owner=self.ids["engineering"])["task"]
        self.plan()
        self.assertNotIn(second, council_dashboard(self.engine, self.tokens["nssec_python"]))
        self.assertIn(second, self.engine.inspect(self.tokens["nssec_chair"], second)["task"]["id"])
        self.assertIn("محجوب", council_dashboard(self.engine, self.tokens["nssec_review_a"]))
        self.attest("nssec_architect", "reject")
        self.engine.perform(self.founder, "revoke", target=self.ids["nssec_python"])
        self.engine.perform(self.founder, "revoke", target=self.ids["nssec_deputy"])
        self.engine.perform(self.founder, "stop", reason="fixture")
        page = council_dashboard(self.engine, self.founder)
        for label in ("أعيد للتصحيح", "الهوية مسحوبة", "سُحب تفويض", "الإيقاف الطارئ مفعّل"):
            self.assertIn(label, page)

    def test_legacy_case_adoption_requires_founder_open_software_and_is_audited(self):
        # V0.2 stored software tasks in tasks with no corresponding council row.
        # Seed two historical records in the disposable fixture, then use public actions.
        db = self.engine.db
        brief = self.engine.task(self.task)["brief"]
        with transaction(db):
            for case, state in (("legacy-open", "queued"), ("legacy-closed", "approved")):
                db.execute("INSERT INTO tasks(id,brief,owner,state,estimated_mib) VALUES(?,?,?,?,0)",
                           (case, brief, self.ids["engineering"], state))
            event(db, "fixture", "load_historical_test_records")
        with self.assertRaises(Denied):
            self.engine.inspect(self.tokens["nssec_chair"], "legacy-open")
        for case in ("legacy-closed", self.task):
            with self.assertRaises(Denied):
                self.engine.perform(self.founder, "council_adopt", task=case, reason="fixture")
        with self.assertRaises(Denied):
            self.act("nssec_chair", "council_adopt", task="legacy-open", reason="fixture")
        self.engine.perform(self.founder, "council_adopt", task="legacy-open", reason="fixture")
        case = self.engine.inspect(self.tokens["nssec_chair"], "legacy-open")
        self.assertEqual(case["task"]["state"], "queued")
        self.assertEqual(case["history"][-1]["actor"], "founder")
        self.assertEqual(case["history"][-1]["action"], "council_adopt")
        verify(db)

    def test_withdrawn_security_expert_blocks_fully_signed_release(self):
        self.plan()
        self.human_gates()
        for stage in STAGES:
            self.stage(stage)
        self.engine.perform(self.founder, "revoke", target=self.ids["expert_security"])
        with self.assertRaises(Denied):
            self.release()
        self.assertEqual(self.engine.task(self.task)["state"], "review")
        self.assertIn("مراجعة الخبير · البوابة الأمنية: معلّق", council_dashboard(self.engine, self.founder))
