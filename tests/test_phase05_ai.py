import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from nexora.ai_providers import (
    AIProvider,
    AIProviderRouter,
    ControlledMockProvider,
    QuotaManager,
    Selection,
)
from nexora.engine import Engine
from nexora.policy import CHECKS, GATES, Denied
from nexora.storage import verify
from nexora.supervision import SPECIALTIES
from nexora.teacher import MathematicsTeacher, MockTeacher


def catalog():
    return {
        "country": "JO",
        "system": "synthetic",
        "year": 2026,
        "edition": "phase05",
        "grade": 3,
        "semester": 1,
        "subject": "رياضيات",
        "unit": "أشكال",
        "lesson": "المثلث",
        "objective": "تمييز المثلث",
        "language": "ar",
        "publisher": "Nexora synthetic",
        "rights": "Synthetic text",
        "source": "Original synthetic fixture",
        "source_kind": "synthetic",
        "page_start": 1,
        "page_end": 1,
        "excerpts": [
            {"text": "للمثلث ثلاثة أضلاع", "page": 1},
            {"text": "المربع له أربعة أضلاع", "page": 1},
            {"text": "أيّ الشكلين له ثلاثة أضلاع؟", "page": 1},
            {"text": "مثلث", "page": 1},
            {"text": "مربع", "page": 1},
            {"text": "تتبّع أضلاع المثلث وعدّها واحداً واحداً.", "page": 1},
            {"text": "ارسم مثلثاً مختلفاً، ثم تحقّق من عدد أضلاعه.", "page": 1},
        ],
        "prerequisites": [],
        "supersedes": None,
    }


def lesson():
    return {
        "selections": {
            "explanation": [0],
            "example_steps": [5, 0],
            "supported": [5],
            "independent": [2],
            "extension": [6],
        },
        "questions": [
            {
                "prompt": 2,
                "choices": [3, 4],
                "answer": 0,
                "rationale": 0,
                "difficulty": 1,
            }
        ],
        "scenes": [
            {
                "seconds": 10,
                "narration": 0,
                "visual": 0,
                "animation": "geometric-transform",
                "checkpoint": 0,
            }
        ],
    }


class UnavailableProvider:
    name = "offline-provider"

    def availability(self):
        return {"available": False, "kind": "controlled_mock", "real_ai": False}

    def generate(self, catalog, selections):
        raise AssertionError("Unavailable provider must not generate")


class FailingProvider:
    name = "failing-provider"

    def availability(self):
        return {"available": True, "kind": "mock", "real_ai": False, "cost_per_call": 0}

    def generate(self, catalog, selections):
        raise RuntimeError("synthetic failure")


class SimulatedExternalProvider:
    name = "external-test-provider"

    def availability(self):
        return {
            "available": True,
            "kind": "real_ai",
            "real_ai": True,
            "cost_per_call": 0,
        }

    def generate(self, catalog, selections):
        return selections


class Phase05AIProviderTest(unittest.TestCase):
    def test_controlled_mock_is_never_reported_as_real_ai(self):
        router = AIProviderRouter((ControlledMockProvider(),), quota_limit=2)
        result = router.select(catalog(), {"explanation": [0]})
        self.assertEqual(result, {"explanation": [0]})
        status = router.status()
        self.assertFalse(status["real_ai_authorized"])
        self.assertFalse(status["external_expenditure_enabled"])
        self.assertFalse(status["last"]["real_ai"])
        self.assertFalse(status["last"]["fallback"])

    def test_unavailable_and_failing_providers_fall_back_safely(self):
        for provider in (UnavailableProvider(), FailingProvider()):
            router = AIProviderRouter((provider,), quota_limit=2)
            result = router.select(catalog(), {"explanation": [0]})
            self.assertEqual(result, {"explanation": [0]})
            self.assertTrue(router.status()["last"]["fallback"])
            self.assertFalse(router.status()["last"]["real_ai"])

    def test_quota_exhaustion_and_invalid_provider_output(self):
        router = AIProviderRouter((ControlledMockProvider(),), quota_limit=1)
        router.select(catalog(), {"explanation": [0]})
        result = router.select(catalog(), {"explanation": [0]})
        self.assertEqual(result, {"explanation": [0]})
        self.assertTrue(router.status()["last"]["fallback"])

        class InvalidProvider:
            name = "invalid"

            def availability(self):
                return {"available": True, "kind": "mock", "real_ai": False}

            def generate(self, catalog, selections):
                return ["not", "a", "mapping"]

        router = AIProviderRouter((InvalidProvider(),))
        self.assertEqual(router.select(catalog(), {}), {})
        self.assertTrue(router.status()["last"]["fallback"])

    def test_external_adapters_stay_disabled_even_when_claimed_authorized_or_free(self):
        unauthorized = AIProviderRouter((SimulatedExternalProvider(),))
        unauthorized.select(catalog(), {})
        self.assertTrue(unauthorized.status()["last"]["fallback"])

        with self.assertRaisesRegex(Denied, "disabled"):
            AIProviderRouter((SimulatedExternalProvider(),), real_ai_authorized=True)

        class PaidProvider(SimulatedExternalProvider):
            name = "paid-provider"

            def availability(self):
                return {
                    "available": True,
                    "kind": "real_ai",
                    "real_ai": True,
                    "cost_per_call": 1,
                }

        with self.assertRaises(Denied):
            AIProviderRouter((PaidProvider(),), real_ai_authorized=True)
        paid = AIProviderRouter((PaidProvider(),))
        paid.select(catalog(), {})
        self.assertTrue(paid.status()["last"]["fallback"])
        self.assertFalse(paid.status()["external_expenditure_enabled"])

    def test_blocked_adapters_are_never_polled_or_invoked(self):
        class Blocked(SimulatedExternalProvider):
            def availability(self):
                self.fail_if_called()

            generate = availability

            def fail_if_called(self):
                raise AssertionError("Blocked adapter executed")

        router = AIProviderRouter((Blocked(),))
        self.assertEqual(router.status()["providers"], [])
        self.assertIsNone(router.status()["last"])
        self.assertTrue(router.propose(catalog(), {}).provenance["fallback"])
        with self.assertRaises(Denied):
            MathematicsTeacher(router=Blocked())

    def test_bundled_provider_failure_and_invalid_result_fall_back_locally(self):
        provider = ControlledMockProvider()
        router = AIProviderRouter((provider,))
        for options in ({"return_value": []}, {"side_effect": RuntimeError("fixture")}):
            with patch.object(provider, "generate", **options) as called:
                result = router.propose(catalog(), {"explanation": [0]})
                called.assert_called_once()
                self.assertEqual(result.indices, {"explanation": [0]})
                self.assertTrue(result.provenance["fallback"])
                self.assertFalse(result.provenance["real_ai"])
        for bad_catalog, bad_selections in ((None, {}), ({}, [])):
            with self.assertRaises(Denied):
                router.propose(bad_catalog, bad_selections)
            with self.assertRaises(Denied):
                provider.generate(bad_catalog, bad_selections)

    @given(st.integers(min_value=0, max_value=5), st.lists(st.integers(), max_size=8))
    def test_provenance_matches_each_selection(self, budget, indices):
        router = AIProviderRouter((ControlledMockProvider(),), quota_limit=budget)
        proposals = [
            router.propose(catalog(), {"explanation": indices})
            for _ in range(budget + 2)
        ]
        for index, result in enumerate(proposals):
            self.assertEqual(result.indices, {"explanation": indices})
            self.assertIs(result.provenance["fallback"], index >= budget)
            self.assertFalse(result.provenance["real_ai"])
        self.assertEqual(router.quota.used("controlled-mock"), budget)

    def test_provider_contract_annotations(self):
        import inspect
        from typing import get_args

        self.assertEqual(
            get_args(inspect.get_annotations(AIProviderRouter)["_local"]), (AIProvider,)
        )
        if sys.version_info >= (3, 14):
            from annotationlib import Format, get_annotations

            self.assertEqual(
                get_annotations(AIProviderRouter, format=Format.STRING)["_local"],
                "list[AIProvider]",
            )
        for method, result in (
            (AIProvider.generate, dict),
            (ControlledMockProvider.generate, dict),
            (AIProviderRouter.propose, Selection),
            (AIProviderRouter.select, dict),
            (AIProviderRouter.status, dict),
            (MockTeacher.propose, Selection),
            (MockTeacher.status, dict),
            (MathematicsTeacher.propose, Selection),
        ):
            self.assertIs(
                inspect.get_annotations(method, eval_str=True)["return"], result
            )
            if sys.version_info >= (3, 14):
                from annotationlib import Format, get_annotations

                self.assertEqual(
                    get_annotations(method, format=Format.STRING)["return"],
                    result.__name__,
                )

    def test_unexpected_provider_error_is_not_silently_reported_as_success(self):
        provider = ControlledMockProvider()
        router = AIProviderRouter((provider,))
        with (
            patch.object(provider, "generate", side_effect=TypeError("fixture")),
            self.assertRaises(TypeError),
        ):
            router.propose(catalog(), {})
        self.assertIsNone(router.status()["last"])

    def test_concurrent_local_quota_and_receipts(self):
        router = AIProviderRouter((ControlledMockProvider(),), quota_limit=3)

        def select(index):
            proposal = router.propose(catalog(), {"index": index})
            self.assertEqual(router.status()["last"], proposal.provenance)
            return proposal

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(select, range(16)))
        self.assertEqual([r.indices["index"] for r in results], list(range(16)))
        self.assertEqual(sum(not r.provenance["fallback"] for r in results), 3)
        self.assertEqual(router.quota.used("controlled-mock"), 3)
        self.assertIsNone(router.status()["last"])

    def test_jordan_mathematics_boundary(self):
        teacher = MathematicsTeacher(AIProviderRouter((ControlledMockProvider(),)))
        self.assertEqual(
            teacher.select(catalog(), {"explanation": [0]}),
            {"explanation": [0]},
        )
        for changed in (
            None,
            catalog() | {"subject": 12},
            catalog() | {"country": "EG"},
            catalog() | {"subject": "علوم"},
            catalog() | {"grade": 13},
            catalog() | {"grade": True},
        ):
            with self.assertRaises(Denied):
                teacher.select(changed, {})
        self.assertFalse(teacher.status()["last"]["real_ai"])
        self.assertEqual(MockTeacher().select(catalog(), {}), {})

    def test_quota_rejects_invalid_values(self):
        for name in (None, ""):
            with self.assertRaises(Denied):
                QuotaManager().reserve(name)
        for value in (-1, 1001, True, 1.5):
            with self.assertRaises(Denied):
                QuotaManager(value)


class Phase05GovernanceIntegrationTest(unittest.TestCase):
    def setUp(self):
        for name in ("socket.getaddrinfo", "socket.socket.connect"):
            self.enterContext(
                patch(name, side_effect=AssertionError("Unexpected network access"))
            )
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.owner = secrets.token_urlsafe(32)
        Engine.initialize(
            folder.name,
            "fixture-founder",
            self.owner,
            secrets.token_urlsafe(32),
            authorized=True,
        )
        self.engine = Engine(
            folder.name,
            lesson_provider=MathematicsTeacher(),
        )
        self.addCleanup(self.engine.close)

    def enroll(self, role, principal, **scope):
        token = secrets.token_urlsafe(32)
        fields = {"subjects": ["رياضيات"], "qualification": "synthetic"} | scope
        actor = self.engine.perform(
            self.owner,
            "enroll",
            role=role,
            principal=principal,
            agent_credential=token,
            **fields,
        )
        return token, actor["id"]

    def test_ai_status_is_authenticated_and_exposes_no_credentials(self):
        status = self.engine.perform(self.owner, "ai_status")
        self.assertFalse(status["external_expenditure_enabled"])
        self.assertFalse(status["real_ai_authorized"])
        self.assertEqual(self.engine.ai_status(self.owner), status)
        self.assertIsNone(status["last"])
        serialized = repr(status)
        self.assertNotIn(self.owner, serialized)
        with self.assertRaises(Denied):
            self.engine.perform("wrong-token", "ai_status")

    def test_status_obeys_stop_and_role_and_does_not_trust_adapter_metadata(self):
        class LocalAdapter:
            def select(self, catalog, selections):
                return selections

            def status(self):
                raise AssertionError("Untrusted status callback")

        self.engine.lesson_provider = LocalAdapter()
        status = self.engine.ai_status(self.owner)
        self.assertEqual(status["providers"][0]["kind"], "unverified")
        token = secrets.token_urlsafe(32)
        self.engine.perform(
            self.owner,
            "enroll",
            role="resources",
            principal="local",
            agent_credential=token,
        )
        with self.assertRaises(Denied):
            self.engine.ai_status(token)
        self.engine.perform(self.owner, "stop", reason="fixture")
        with self.assertRaises(Denied):
            self.engine.ai_status(self.owner)
        verify(self.engine.db)

    def assignment(self):
        brief = self.engine.perform(self.owner, "curriculum", catalog=catalog())[
            "brief"
        ]
        teacher_token, teacher_id = self.enroll("teacher", "phase05-math-teacher")
        executive, _ = self.enroll("executive", "phase05-executive")
        task = self.engine.perform(executive, "assign", brief=brief, owner=teacher_id)[
            "task"
        ]
        self.engine.perform(teacher_token, "start", task=task)
        return brief, teacher_token, teacher_id, executive, task

    def test_cli_default_mock_submits_reviewable_version(self):
        _, token, _, _, task = self.assignment()
        path = self.engine.root / "arguments.json"

        def cli(operation, args):
            path.write_text(json.dumps(args), encoding="utf-8")
            return subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "nexora",
                    "--runtime",
                    str(self.engine.root),
                    "act",
                    operation,
                    str(path),
                ],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "NEXORA_TOKEN": token},
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        status = cli("ai_status", {})
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertFalse(json.loads(status.stdout)["real_ai_authorized"])
        result = cli("submit_teacher_draft", {"task": task, **lesson()})
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertFalse(receipt["ai_output"]["real_ai"])
        dossier = self.engine.inspect(self.owner, task)
        self.assertEqual(dossier["versions"][0]["sha"], receipt["sha"])
        self.assertEqual(dossier["task"]["state"], "review")
        self.assertNotEqual(cli("quiz", {"task": task}).returncode, 0)

    def test_teacher_cannot_use_ai_output_to_self_approve(self):
        _, teacher_token, _, executive_token, task = self.assignment()
        body = lesson()
        draft = self.engine.perform(
            teacher_token, "lesson_plan", task=task, selections=body["selections"]
        )
        self.assertFalse(draft["ai_output"]["real_ai"])
        another_token = self.enroll("teacher", "other-author")[0]
        with self.assertRaises(Denied):
            self.engine.perform(
                another_token, "submit", task=task, body=json.dumps(body)
            )
        version = self.engine.perform(
            teacher_token,
            "submit",
            task=task,
            body=json.dumps(body),
        )
        with self.assertRaises(Denied):
            self.engine.perform(
                teacher_token,
                "decide",
                task=task,
                **version,
                approve=True,
                reason="teacher cannot approve",
            )
        self.assertEqual(self.engine.task(task)["state"], "review")
        perform = self.engine.perform
        perform(
            self.owner, "decide", task=task, **version, approve=False, reason="fixture"
        )
        perform(
            executive_token, "recover", task=task, reason="revision needs correction"
        )
        self.assertEqual(self.engine.task(task)["state"], "correction")
        verify(self.engine.db)

    def test_assisted_submission_through_independent_reviews_and_assessment(self):
        brief, teacher_token, _, _, second = self.assignment()
        body = lesson()
        perform = self.engine.perform
        with self.assertRaises(Denied):
            perform(
                teacher_token,
                "submit_teacher_draft",
                task=second,
                **(body | {"questions": []}),
            )
        for bad in (float("nan"), {1, 2}):
            with self.assertRaises(Denied):
                perform(
                    teacher_token,
                    "submit_teacher_draft",
                    task=second,
                    **(body | {"questions": bad}),
                )
            last = self.engine.db.execute(
                "SELECT action FROM events ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(last[0], "denied")
        self.assertEqual(self.engine.task(second)["revision"], 0)
        submitted = perform(teacher_token, "submit_teacher_draft", task=second, **body)
        self.assertEqual(submitted["ai_output"]["kind"], "controlled_mock")
        self.assertFalse(submitted["ai_output"]["real_ai"])
        evidence = self.engine.inspect(self.owner, second)
        self.assertEqual(json.loads(evidence["versions"][0]["body"]), body)
        self.assertEqual(evidence["history"][-1]["sha"], submitted["sha"])
        self.assertEqual(evidence["history"][-1]["ai_output"], submitted["ai_output"])
        with self.assertRaises(Denied):
            perform(teacher_token, "quiz", task=second)
        with self.assertRaises(Denied):
            perform(teacher_token, "submit_teacher_draft", task=second, **body)
        self.assertEqual(self.engine.task(second)["revision"], 1)
        args = {"task": second, "revision": 1, "sha": submitted["sha"]}
        for domain in GATES["education"]:
            audit = self.enroll("audit_" + domain, "screen-" + domain)[0]
            perform(audit, "screen", **args, domain=domain)
            expert = self.enroll("expert_" + domain, "expert-" + domain)[0]
            perform(
                expert,
                "review",
                **args,
                domain=domain,
                verdict="pass",
                checks=dict.fromkeys(CHECKS[domain], "synthetic evidence"),
            )
        with self.assertRaises(Denied):
            perform(self.owner, "decide", **args, approve=True, reason="incomplete")
        for domain, role in SPECIALTIES.items():
            specialist = self.enroll(role, domain)[0]
            perform(
                specialist,
                "specialist_review",
                **args,
                domain=domain,
                verdict="pass",
                evidence="fixture",
            )
        perform(
            self.owner, "decide", **args, approve=True, reason="synthetic acceptance"
        )
        self.assertNotIn(
            "answer", perform(teacher_token, "quiz", task=second)["questions"][0]
        )
        assessor = self.enroll("assessment", "assessor")[0]
        attempt = {"task": second, "profile": 2, "attempt_number": 1, "answers": [0]}
        self.assertEqual(perform(assessor, "attempt", **attempt)["correct"], 1)
        self.assertEqual(
            perform(teacher_token, "recommend", brief=brief, profile=2)[
                "practice_next"
            ],
            [],
        )
        records = self.engine.db.execute(
            "SELECT action,detail FROM events WHERE action IN ('attempt','recommend')"
        )
        for _, record in records:
            self.assertTrue(
                {"answers", "profile", "feedback", "objectives"}.isdisjoint(
                    json.loads(record)
                )
            )
        self.assertEqual(
            perform(assessor, "quiz", task=second),
            perform(teacher_token, "quiz", task=second),
        )
        self.assertEqual(
            perform(assessor, "recommend", brief=brief, profile=2)["practice_next"], []
        )
        outside, _ = self.enroll("teacher", "other-subject", subjects=["علوم"])
        with self.assertRaises(Denied):
            perform(outside, "quiz", task=second)
        with self.assertRaises(Denied):
            perform(outside, "recommend", brief=brief, profile=2)
        outsider = self.enroll("expert_scientific", "outside-science", first_grade=5)[0]
        with self.assertRaises(Denied):
            self.engine.inspect(outsider, second)
        self.engine.inspect(teacher_token, second)
        self.engine.inspect(specialist, second)
        with self.assertRaises(Denied):
            perform(teacher_token, "submit", task=second, body=json.dumps(body))
        verify(self.engine.db)

    def test_assignment_and_recovery_enforce_grade_and_subject(self):
        brief, _, teacher_id, executive_token, _ = self.assignment()
        perform = self.engine.perform
        for key, options in (
            ("subject", {"subjects": ["علوم"]}),
            ("grade", {"first_grade": 5}),
        ):
            _, wrong = self.enroll("teacher", key, **options)
            with self.assertRaises(Denied):
                perform(executive_token, "assign", brief=brief, owner=wrong)
            queued = perform(executive_token, "assign", brief=brief, owner=teacher_id)[
                "task"
            ]
            with self.assertRaises(Denied):
                perform(
                    executive_token,
                    "recover",
                    task=queued,
                    reason="fixture",
                    replacement=wrong,
                )
            perform(
                executive_token,
                "recover",
                task=queued,
                reason="fixture",
                replacement=teacher_id,
            )
        for estimate in (True, -1, 2**31 + 1):
            with self.assertRaises(Denied):
                perform(
                    executive_token,
                    "assign",
                    brief=brief,
                    owner=teacher_id,
                    estimated_mib=estimate,
                )
        _, general = self.enroll("teacher", "legacy-all-subjects", subjects=[])
        perform(executive_token, "assign", brief=brief, owner=general)
        verify(self.engine.db)

    def test_legacy_adapter_cannot_relabel_or_expand_curriculum(self):
        _, token, _, _, task = self.assignment()
        calls = []

        class LocalSelector:
            def select(self, catalog, selections):
                calls.append(set(selections))
                catalog["excerpts"][1]["text"] = "unauthorized alteration"
                selections["explanation"] = [1]
                return selections

            def status(self):
                raise AssertionError("Status is outside the legacy contract")

        self.engine.lesson_provider = LocalSelector()
        body = lesson()
        invalid = body["selections"] | {"student": "synthetic unauthorized field"}
        with self.assertRaises(Denied):
            self.engine.perform(token, "lesson_plan", task=task, selections=invalid)
        self.assertFalse(calls)
        draft = self.engine.perform(
            token, "lesson_plan", task=task, selections=body["selections"]
        )
        self.assertEqual(draft["activities"]["explanation"], [catalog()["excerpts"][1]])
        self.assertEqual(body["selections"]["explanation"], [0])
        self.assertEqual(draft["ai_output"]["kind"], "unverified")
        self.assertFalse(draft["ai_output"]["real_ai"])
        submitted = self.engine.perform(
            token, "submit_teacher_draft", task=task, **body
        )
        self.assertEqual(submitted["ai_output"], draft["ai_output"])
        stored = self.engine.inspect(self.owner, task)["versions"][0]
        self.assertEqual(json.loads(stored["body"])["selections"]["explanation"], [1])


if __name__ == "__main__":
    unittest.main()
