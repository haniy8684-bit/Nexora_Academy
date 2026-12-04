# Phase 04 educational engine

## Local operation

Use the existing authenticated CLI from the project root. With an authorized local runtime and a credential in the private channel, run `python -m nexora --runtime PATH act OPERATION arguments.json`. All write operations use the existing role dispatcher, emergency stop, SQLite transaction, state fingerprint and append-only event chain. Synthetic tests initialize disposable accounts in a temporary directory. No service, model download or network call is required by these engines.

## Data model and command contracts

| Operation and caller | Input and persistent effect |
|---|---|
| curriculum · founder | A catalog object creates an immutable education brief. One record identifies one objective by country (JO for Jordan), system, starting academic year, edition, grade 1–12, semester, subject, unit, lesson and language. Publisher, rights statement, source locator, inclusive page interval and page-tagged excerpts define the permitted content. Official source references require HTTPS. The founder must verify attribution, rights and official status offline. A synthetic source is explicitly labeled. |
| assign / start · executive / assigned teacher | Reuse the governed brief, task ownership, resource scheduling and stop rules. |
| lesson_plan · assigned teacher | Five arrays of zero-based excerpt references select explanation, worked steps, supported practice, independent work and extension. The deterministic mock adds a language-specific grade-band prompt. Implementations of LessonProvider may supply draft suggestions. The trusted compiler reconstructs the submitted plan locally. |
| preview_lesson / submit · assigned teacher | Both take task and body (a JSON string). The body contains selections, questions and scenes. Preview compiles a film specification, lesson plan and answer bank. Submit validates all indices and stores the original immutable version, SHA and author. |
| screen / review · auditor / domain expert | Education requires scientific, pedagogical, linguistic and cinematic gates. Screen measures structure against authorized material. Experts supply actual evidence against the existing checklists. |
| specialist_review · scoped expert | Takes task, revision, sha, domain, verdict and evidence. Mathematical review requires a scientific expert. Curriculum compliance and child safety require separate pedagogical experts. Unique constraints separate the three supplementary signers. A rejection returns the task for correction and a critical defect invokes emergency stop. |
| decide · founder | Requires all current revision gates to pass with active signers. The founder records the decision and reason. No publishing operation is included. |
| quiz / attempt · teacher or assessment / assessment only | Quiz exposes the approved question prompts, alternatives, difficulty and objective. Attempt accepts an integer synthetic profile slot (1–1000) , an attempt_number (1–1000000) and one zero-based choice per question. Matching retries count once. Conflicting retries are denied. Feedback includes correctness and a referenced explanation. |
| recommend · teacher or assessment | Takes profile and brief. Reports cumulative correct/total by objective, direct prerequisite gaps first, and the target objective. Mastery requires observed answers and at least 80% correct. This threshold is an engineering rule pending academic validation. |

`briefs.curriculum` stores the canonical catalog JSON. Prerequisite IDs point to existing immutable briefs in the same system, so a new record cannot create a cycle. Superseding a brief preserves its predecessor and increments its lineage revision. The application stores independent findings in `education_findings`, keyed by task/revision/domain, and scores in `education_attempts`, referencing immutable task versions. Both are created transactionally and covered by the state fingerprint. Prior databases remain readable before the first education action. Use Phase 04 to read a runtime after new tables enter its audit history.

Each question has prompt and rationale excerpt indices, distinct choice indices, a correct choice position and difficulty 1–3. Each scene specifies duration (1–180 seconds), narration and visual excerpt indices, animation type and an aligned quiz checkpoint. Compilation produces contiguous start/end times, captions, audio descriptions and a reduced-motion requirement. Rendering, verified textbook ingestion, live agents and real learner identifiers are outside this release. The fixture in tests/test_education.py shows the complete callable schema, including an Arabic catalog and a synthetic founder decision.

## Verification

Run the full pytest suite with deployment/coverage.ini, then deployment/measure_coverage.py separately for the CPython decision inventory. Build the deterministic allowlisted archive with python deployment/build_package.py. Keep its checksum independently. Use a fresh extraction directory for verification. The existing release archives and their manifests remain historical artifacts.

## Minimal Arabic fixture for the CLI

The following three JSON objects are example contents for local argument files. They describe original synthetic material for a Jordan-targeted fixture. Official adoption, academic validation and reuse of third-party textbook material require separate evidence.

For `act curriculum catalog.json`:

```json
{"catalog":{"country":"JO","system":"synthetic","year":2026,"edition":"fixture-1","grade":3,"semester":1,"subject":"رياضيات","unit":"أشكال","lesson":"المثلث","objective":"تمييز المثلث بعدّ أضلاعه","language":"ar","publisher":"Nexora synthetic fixture","source_kind":"synthetic","source":"Original two-page test fixture","rights":"Original synthetic text for this engineering example","page_start":1,"page_end":2,"excerpts":[{"page":1,"text":"للمثلث ثلاثة أضلاع."},{"page":1,"text":"تتبّع أضلاع الشكل المغلق وعدّها: واحد، اثنان، ثلاثة."},{"page":1,"text":"أيّ شكل له ثلاثة أضلاع؟"},{"page":2,"text":"مثلث"},{"page":2,"text":"مربع"},{"page":2,"text":"ارسم شكلاً مغلقاً من ثلاثة أضلاع واشرح اختيارك."}],"prerequisites":[],"supersedes":null}}
```

After assignment and start, `act lesson_plan plan.json` takes an object with the returned task ID in task and the selections object shown below in selections. The submitted version body is the JSON encoding of the entire object below. For `act preview_lesson` or `act submit`, encode it as a **string** in the outer object with keys `task` and `body`.

```json
{"selections":{"explanation":[0],"example_steps":[1,0],"supported":[1],"independent":[2],"extension":[5]},"questions":[{"prompt":2,"choices":[3,4],"answer":0,"rationale":0,"difficulty":1}],"scenes":[{"seconds":15,"narration":0,"visual":1,"animation":"geometric-transform","checkpoint":0}]}
```

An assessment actor can use this final argument file with `act attempt` after the specific lesson version has received all reviews and founder approval:

```json
{"task":"<approved task id>","profile":1,"attempt_number":1,"answers":[0]}
```

Trusted local Python integrations may pass a LessonProvider implementation as the lesson_provider keyword to Engine. Its select method proposes excerpt indices. The compiler reloads the authorized catalog before resolving them. The bundled MockTeacher returns the supplied selections verbatim. Installing a third-party Python provider would grant it local process privileges and requires separate code review.

Catalog JSON and submitted bodies inherit the existing 4,000-character nonblank text limit. Model larger curricula as multiple objective briefs. Native Windows and live Colab require separate acceptance runs. CPython 3.14 is the verified decision-instrumentation environment.

## Reproducing Phase 04.1 verification

Use an isolated CPython 3.13 or 3.14 environment. From the extracted root run the following commands on Linux, replacing python3.13 with python3.14 for the second run. Keep the environment outside the extraction.

```sh
python3.13 -m venv ../qa-313
. ../qa-313/bin/activate
python -m pip install -r deployment/requirements-qa.txt
python -m pip check
export COVERAGE_RCFILE="$PWD/deployment/coverage.ini"
export COVERAGE_FILE="$PWD/.coverage"
python -m coverage run -m pytest -q
python -m coverage report --precision=2 --show-missing
python deployment/measure_coverage.py
ruff check nexora tests deployment
mypy nexora
bandit -qr nexora
pip-audit --local --strict
```

Hypothesis is required for test collection even when unittest is the runner. Application imports use the standard library. The QA file pins the direct verification tools; transitive packages are resolved for the interpreter and platform. Coverage.py tracks subprocesses. The separate decision inventory depends on CPython bytecode, so compare observed with expected on the same interpreter. The test for provider signatures uses the native annotation API of each supported interpreter and checks both resolved types and the displayed name.
