import json
import secrets
import tempfile
import unittest

from nexora import curriculum
from nexora.engine import Engine
from nexora.policy import Denied


def fixture():
    return {
        "country": "JO",
        "system": "synthetic",
        "year": 2026,
        "edition": "fixture-1",
        "grade": 3,
        "semester": 1,
        "subject": "رياضيات",
        "unit": "fixture",
        "lesson": "تجربة",
        "objective": "تمييز شكل",
        "language": "ar",
        "publisher": "fixture",
        "rights": "synthetic fixture",
        "source": "fixture booklet",
        "source_kind": "synthetic",
        "page_start": 1,
        "page_end": 2,
        "excerpts": [{"text": "مثلث", "page": 1}, {"text": "مربع", "page": 2}],
        "prerequisites": [],
        "supersedes": None,
    }


class EducationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.owner = secrets.token_urlsafe(32)
        Engine.initialize(
            folder.name,
            "fixture",
            self.owner,
            secrets.token_urlsafe(32),
            authorized=True,
        )
        self.engine = Engine(folder.name)
        self.addCleanup(self.engine.close)
        self.act = self.engine.perform
        self.catalog = fixture()
        self.brief = self.register()

    def register(self, **changes):
        return self.act(self.owner, "curriculum", catalog=self.catalog | changes)[
            "brief"
        ]

    def agent(self, role, name=None):
        token = secrets.token_urlsafe(32)
        key = self.act(
            self.owner,
            "enroll",
            role=role,
            principal=name or role,
            subjects=["رياضيات"],
            qualification="synthetic",
            agent_credential=token,
        )["id"]
        return token, key

    def test_curriculum(self):
        newer = self.register(prerequisites=[self.brief], supersedes=self.brief)
        self.assertEqual(curriculum.get(self.engine.db, newer)["revision"], 2)
        for changes in (
            {"grade": True},
            {"grade": 13},
            {"page_end": 0},
            {"country": "Jordan"},
            {"edition": ""},
            {"prerequisites": ["missing"]},
            {"source_kind": "guess"},
            {"country": "EG", "prerequisites": [self.brief]},
            {"supersedes": self.brief, "grade": 1},
        ):
            with self.assertRaises(Denied):
                self.register(**changes)
        with self.assertRaises(Denied):
            self.act(self.agent("teacher")[0], "curriculum", catalog=self.catalog)

    def assignment(self):
        token, key = self.agent("teacher")
        task = self.act(
            self.agent("executive")[0], "assign", brief=self.brief, owner=key
        )["task"]
        self.act(token, "start", task=task)
        return token, task

    def selections(self):
        return {
            "explanation": [0],
            "example_steps": [0, 1],
            "supported": [0],
            "independent": [1],
            "extension": [1],
        }

    def test_teacher(self):
        token, task = self.assignment()
        draft = self.act(token, "lesson_plan", task=task, selections=self.selections())
        self.assertEqual(draft["activities"]["example_steps"], self.catalog["excerpts"])
        self.assertEqual(draft["prompt"], "انظر وسمِّ")
        with self.assertRaises(Denied):
            self.act(
                token,
                "lesson_plan",
                task=task,
                selections=self.selections() | {"supported": [-1]},
            )

    def body(self):
        return json.dumps(
            {
                "selections": self.selections(),
                "questions": self.questions(),
                "scenes": self.scenes(),
            }
        )

    def test_supervision(self):
        token, task = self.assignment()
        v = self.act(token, "submit", task=task, body=self.body())
        args = dict(
            task=task,
            **v,
            domain="mathematical",
            verdict="reject",
            evidence="synthetic mismatch",
        )
        with self.assertRaises(Denied):
            self.act(token, "specialist_review", **args)
        with self.assertRaises(Denied):
            self.act(
                self.owner, "decide", task=task, **v, approve=True, reason="fixture"
            )
        self.act(self.agent("expert_scientific")[0], "specialist_review", **args)
        self.assertEqual(self.engine.task(task)["state"], "correction")

    def questions(self):
        return [
            {
                "prompt": 0,
                "choices": [0, 1],
                "answer": 0,
                "rationale": 1,
                "difficulty": 1,
            }
        ]

    def test_questions(self):
        from nexora import assessment

        bank = assessment.bank(self.catalog, self.questions())
        self.assertEqual(assessment.score(bank, [0])["correct"], 1)
        self.assertEqual(assessment.score(bank, [1])["correct"], 0)
        for answers in ([True], [], [2]):
            with self.assertRaises(Denied):
                assessment.score(bank, answers)
        with self.assertRaises(Denied):
            assessment.bank(self.catalog, [self.questions()[0] | {"choices": [0, 0]}])

    def test_adaptive(self):
        token, task = self.assignment()
        next_brief = self.register(prerequisites=[self.brief])
        result = self.act(token, "recommend", brief=next_brief, profile=1)
        self.assertEqual(result["practice_next"], [self.brief, next_brief])
        with self.assertRaises(Denied):
            self.act(token, "recommend", brief=next_brief, profile="student-name")
        with self.assertRaises(Denied):
            self.act(token, "quiz", task=task)

    def scenes(self):
        return [
            {
                "seconds": 12,
                "narration": 0,
                "visual": 1,
                "animation": "number-line",
                "checkpoint": 0,
            }
        ]

    def test_storyboard(self):
        from nexora.cinema import storyboard

        film = storyboard(self.catalog, self.scenes() * 2, 1)
        self.assertEqual(film["duration_seconds"], 24)
        self.assertEqual(film["scenes"][1]["start"], 12)
        with self.assertRaises(Denied):
            storyboard(self.catalog, self.scenes(), 0)

    def test_quality_and_delivery(self):
        from nexora.policy import CHECKS, GATES
        from nexora.supervision import SPECIALTIES

        token, task = self.assignment()
        for bad in (
            "{}",
            "{",
            self.body().replace('"narration": 0', '"narration": 15'),
        ):
            with self.assertRaises(Denied):
                self.act(token, "submit", task=task, body=bad)
        preview = self.act(token, "preview_lesson", task=task, body=self.body())
        self.assertEqual(preview["source_kind"], "synthetic")
        v = self.act(token, "submit", task=task, body=self.body())
        args = dict(task=task, **v)
        for domain in GATES["education"]:
            self.act(self.agent("audit_" + domain)[0], "screen", **args, domain=domain)
            self.act(
                self.agent("expert_" + domain)[0],
                "review",
                **args,
                domain=domain,
                verdict="pass",
                checks=dict.fromkeys(CHECKS[domain], "synthetic expert evidence"),
            )
        for domain, role in SPECIALTIES.items():
            specialist = self.agent(role, domain)[0]
            self.act(
                specialist,
                "specialist_review",
                **args,
                domain=domain,
                verdict="pass",
                evidence="fixture",
            )
        self.act(
            self.owner,
            "decide",
            **args,
            approve=True,
            reason="synthetic test authorization only",
        )
        self.assertEqual(
            len(self.engine.inspect(self.owner, task)["specialist_findings"]), 3
        )
        quiz = self.act(token, "quiz", task=task)
        self.assertNotIn("answer", quiz["questions"][0])
        assessor = self.agent("assessment")[0]
        attempt = {"task": task, "profile": 1, "attempt_number": 1, "answers": [0]}
        score = self.act(assessor, "attempt", **attempt)
        self.assertEqual(self.act(assessor, "attempt", **attempt), score)
        with self.assertRaises(Denied):
            self.act(assessor, "attempt", **(attempt | {"answers": [1]}))
        self.assertEqual(
            self.engine.db.execute(
                "SELECT COUNT(*) FROM education_attempts"
            ).fetchone()[0],
            1,
        )
        self.assertEqual(score["correct"], 1)
        self.assertEqual(
            self.act(token, "recommend", brief=self.brief, profile=1)["practice_next"],
            [],
        )

    def test_catalog_boundaries(self):
        for changes in (
            {"country": 1},
            {"prerequisites": {}},
            {"excerpts": ["unsupported"]},
            {"source_kind": "official", "source": "http://example.invalid/book"},
        ):
            with self.assertRaises(Denied):
                self.register(**changes)
        newest = self.register(
            source_kind="official",
            source="https://example.invalid/fixture",
            grade=12,
            language="en",
        )
        from nexora import teacher

        plan = teacher.plan(curriculum.get(self.engine.db, newest), self.selections())
        self.assertEqual(plan["prompt"], "Analyze and justify")

    def test_role_boundaries(self):
        token, task = self.assignment()
        outsider = self.agent("teacher", "fixture-other")[0]
        self.assertNotIn("specialist_findings", self.engine.inspect(self.owner, task))
        for op, args in (
            ("preview_lesson", {"body": self.body()}),
            ("lesson_plan", {"selections": self.selections()}),
        ):
            with self.assertRaises(Denied):
                self.act(outsider, op, task=task, **args)
        v = self.act(token, "submit", task=task, body=self.body())
        args = dict(
            task=task,
            **v,
            domain="mathematical",
            verdict="critical",
            evidence="synthetic finding",
        )
        for subject, first in (("out of scope", 1), ("رياضيات", 6)):
            key = secrets.token_urlsafe(32)
            self.act(
                self.owner,
                "enroll",
                role="expert_scientific",
                principal=subject,
                qualification="fixture",
                subjects=[subject],
                first_grade=first,
                agent_credential=key,
            )
            with self.assertRaises(Denied):
                self.act(key, "specialist_review", **args)
        self.act(self.agent("expert_scientific")[0], "specialist_review", **args)
        self.assertEqual(
            self.engine.db.execute("SELECT stopped FROM control").fetchone()[0], 1
        )

    def test_legacy_task_boundaries(self):
        token, key = self.agent("teacher")
        brief = self.act(
            self.owner,
            "authorize_brief",
            subject="رياضيات",
            grade=3,
            track="fixture",
            curriculum="fixture",
            goal="fixture",
            kind="lesson",
        )["brief"]
        task = self.act(self.agent("executive")[0], "assign", brief=brief, owner=key)[
            "task"
        ]
        self.act(token, "start", task=task)
        v = self.act(token, "submit", task=task, body="fixture")
        with self.assertRaises(Denied):
            self.act(token, "quiz", task=task)
        with self.assertRaises(Denied):
            self.act(
                self.agent("expert_scientific")[0],
                "specialist_review",
                task=task,
                **v,
                domain="mathematical",
                verdict="pass",
                evidence="fixture",
            )

    def test_provider_contract(self):
        import inspect
        import sys

        from nexora.teacher import LessonProvider, MockTeacher

        for provider in (LessonProvider, MockTeacher):
            if sys.version_info >= (3, 14):
                from annotationlib import Format, get_annotations

                catalog_name = get_annotations(provider.select, format=Format.STRING)["catalog"]
            else:
                annotation = inspect.get_annotations(provider.select, eval_str=True)["catalog"]
                catalog_name = inspect.formatannotation(annotation)
            self.assertEqual(catalog_name, "dict")
            signature = inspect.signature(provider.select)
            self.assertEqual(
                list(signature.parameters), ["self", "catalog", "selections"]
            )
            self.assertIs(signature.return_annotation, dict)
            self.assertEqual(
                inspect.get_annotations(provider.select, eval_str=True)["catalog"], dict
            )

    def test_external_provider_boundary(self):
        class FixtureProvider:
            def select(self, catalog, selections):
                catalog["excerpts"].append(
                    {"text": "outside authorized scope", "page": 99}
                )
                return selections | {"explanation": [2]}

        token, task = self.assignment()
        with self.assertRaises(Denied):
            from contextlib import closing

            with closing(
                Engine(self.engine.root, lesson_provider=FixtureProvider())
            ) as other:
                other.perform(
                    token, "lesson_plan", task=task, selections=self.selections()
                )

    def test_tamper_and_restore(self):
        from contextlib import closing

        from nexora.backup import restore, snapshot
        from nexora.storage import verify

        token, task = self.assignment()
        v = self.act(token, "submit", task=task, body=self.body())
        specialist = self.agent("expert_scientific")[0]
        self.act(
            specialist,
            "specialist_review",
            task=task,
            **v,
            domain="mathematical",
            verdict="pass",
            evidence="trace",
        )
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        from pathlib import Path

        backup = snapshot(self.engine, self.owner, Path(scratch.name) / "backup")
        target = Path(scratch.name) / "restored"
        restore(target, backup["folder"], backup["sha256"], self.owner)
        with closing(Engine(target)) as other:
            self.assertEqual(
                other.inspect(self.owner, task)["specialist_findings"][0]["evidence"],
                "trace",
            )
        self.engine.db.execute("UPDATE education_findings SET evidence='altered'")
        with self.assertRaisesRegex(Denied, "Altered"):
            verify(self.engine.db)

    def test_documented_cli_fixture(self):
        import os
        import re
        import subprocess
        import sys
        from pathlib import Path

        document = (
            Path(__file__).resolve().parents[1] / "docs/PHASE_04_ENGINE.md"
        ).read_text(encoding="utf-8")
        catalog, payload, _ = [
            json.loads(body)
            for body in re.findall(r"```json\n(.*?)\n```", document, re.DOTALL)
        ]
        args = self.engine.root / "fixture-input.json"

        def cli(token, op, inputs):
            args.write_text(json.dumps(inputs, ensure_ascii=False), encoding="utf-8")
            return subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "nexora",
                    "--runtime",
                    str(self.engine.root),
                    "act",
                    op,
                    str(args),
                ],
                capture_output=True,
                check=False,
                env={**os.environ, "NEXORA_TOKEN": token},
            )

        result = cli(self.owner, "curriculum", catalog)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.brief = json.loads(result.stdout)["brief"]
        teacher, task = self.assignment()
        preview = cli(
            teacher, "preview_lesson", {"task": task, "body": json.dumps(payload)}
        )
        self.assertEqual(preview.returncode, 0, preview.stderr)
        lesson = json.loads(preview.stdout)
        self.assertEqual(
            lesson["questions"][0]["prompt"]["text"], "أيّ شكل له ثلاثة أضلاع؟"
        )
        self.assertEqual(lesson["film"]["duration_seconds"], 15)
        self.assertNotEqual(cli(teacher, "curriculum", catalog).returncode, 0)

    def test_correction_requires_fresh_findings(self):
        token, task = self.assignment()
        v1 = self.act(token, "submit", task=task, body=self.body())
        specialist = self.agent("expert_scientific")[0]
        self.act(
            specialist,
            "specialist_review",
            task=task,
            **v1,
            domain="mathematical",
            verdict="reject",
            evidence="fixture: ambiguous answer",
        )
        self.act(token, "start", task=task)
        fixed = json.loads(self.body())
        fixed["questions"][0]["rationale"] = 0
        v2 = self.act(token, "submit", task=task, body=json.dumps(fixed))
        self.assertEqual(v2["revision"], 2)
        with self.assertRaises(Denied):
            self.act(
                specialist,
                "specialist_review",
                task=task,
                **v1,
                domain="mathematical",
                verdict="pass",
                evidence="stale",
            )
        with self.assertRaises(Denied):
            self.act(
                self.owner, "decide", task=task, **v2, approve=True, reason="fixture"
            )
        self.assertEqual(len(self.engine.inspect(self.owner, task)["versions"]), 2)
