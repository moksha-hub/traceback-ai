# Traceback AI

**Evidence-first data incident investigation.** Traceback starts from a failed data test, inspects lineage, recent changes, test history, and ownership, then returns a root-cause hypothesis whose factual fields must pass deterministic validation.

## Why this exists

Monitoring says *what* failed. Traceback demonstrates a narrow workflow for investigating *why*, what is downstream, and who owns the likely source. It is not a catalog clone or open-ended chatbot.

## System design

![Traceback AI system design blueprint](docs/architecture.svg)

Read the two dashed zones first. The model is confined to the red zone and may only re-order candidates that were already retrieved and already pass the evidence rules. Every factual field on screen — the lineage path, the blast radius, the owner, the citations — comes out of the green zone, which is ordinary deterministic code.

![Traceback AI scoring, tiers and tie handling](docs/internals.svg)

SQLite keeps the demo zero-setup. The data-access boundary is isolated in `tools.py`, so a production implementation could swap the fixture for a catalog or metadata service without touching the ranking or validation logic.

### Request path, end to end

`POST /api/incidents/{id}/investigate` runs a fixed six-step sequence:

1. `get_failed_test()` — the starting symptom: which asset, which column, which test, when.
2. `get_lineage(upstream, max_depth=3)` — BFS with a visited set, bounding the suspect list.
3. `get_recent_changes(window=2h)` — only `schema_change`, `source_delay`, `transformation_change`. Test results are evidence, never candidate causes.
4. `get_test_history()` — prior runs of the *same* test on the *same* column, to establish whether it was passing before.
5. Ranking — the deterministic evidence ranker, or optionally an LLM constrained to the retrieved candidate IDs.
6. `get_owner()` — read from the asset that changed.

Then `build_validated_result()` computes the cause-to-failure path, the downstream blast radius, and the five validation checks. If any check fails the status is `rejected` and no cause is displayed.

### Where each module sits

| Module | Responsibility | Trust |
|---|---|---|
| `database.py` | Schema, seeded incidents, hidden ground truth | deterministic |
| `tools.py` | The five bounded metadata tools, BFS, path search | deterministic |
| `investigator.py` | Scoring, tiers, margin, LLM adapter, validation | mixed — ranking may be probabilistic |
| `main.py` | HTTP surface, 503 on metadata store failure | deterministic |

### Why a fixed workflow rather than an agent loop

An autonomous tool-selecting loop is the fashionable choice, and it would be dishonest to claim this is one. The sequence is fixed on purpose: the tool budget is knowable in advance, the model cannot reach an arbitrary tool, and the entire investigation path can be explained in a single sentence during review. The trade-off is real — a fixed workflow can only find what its steps were written to look for. That is the correct trade at this scope, and the honest way to describe it.

## Core safety boundary

- AI may rank retrieved root-cause candidates.
- Code performs lineage traversal, blast-radius calculation, timestamp checks, owner lookup, and evidence-ID validation.
- The UI renders structured validated fields, not unrestricted model prose.
- If evidence is insufficient, the system refuses to name a cause.

## Included scenarios

The seed data contains six explainable retail incidents: an upstream column rename, a delayed payment source, a changed join key, a column type change, one case with no related change, and one deliberately ambiguous tie. Unrelated newer changes act as distractors.

## Run locally on Windows

Requirements: Python 3.10+, Node.js 20+, and npm.

### Backend

```cmd
py -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --reload
```

Open `http://localhost:8000/docs` for the generated API documentation. SQLite creates and seeds `backend/traceback.db` during startup.

### Frontend

In another terminal:

```cmd
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

### Optional LLM-assisted ranking

The application runs without an API key using a transparent evidence-ranking baseline. To let an OpenAI-compatible model choose among already-retrieved evidence candidates, set:

```cmd
set LLM_API_KEY=your-key
set LLM_MODEL=your-compatible-model
set LLM_BASE_URL=https://api.openai.com/v1
```

Do not commit keys. The model can select only IDs returned by the metadata tools; deterministic validation still owns the final trust checks.

## How the decision is made

The MVP deliberately uses a fixed, inspectable sequence rather than claiming an autonomous agent: read the failed test, traverse three upstream levels, load two hours of candidate changes, load matching test history, rank candidates, and fetch the selected asset owner. The optional LLM may choose among retrieved IDs but cannot bypass the evidence-tier rules.

The graph is a synthetic fixture in `backend/app/database.py`. `assets` are nodes and `lineage_edges` are directed edges; breadth-first search uses a visited set and depth limit. No production connector is claimed.

Evidence tiers use explicit rules documented in `DESIGN.md`. A high score is still insufficient when the top two candidates differ by less than one point, so recency never silently breaks a close tie.

## API

- `GET /api/incidents` — list seeded incidents without hidden answers.
- `GET /api/incidents/{id}` — return known failure facts.
- `POST /api/incidents/{id}/investigate` — investigate with `{"mode":"auto"}` or `{"mode":"deterministic"}`.
- `GET /api/benchmark` — compare the latest-change heuristic with evidence ranking.
- `GET /health` — basic service health.

## Current measured fixture result

On the six included incidents, the naïve latest-change heuristic selects 3/6 expected outcomes while deterministic evidence ranking selects 6/6, including two correct abstentions. This is a transparent demonstration fixture, **not** a production accuracy claim. Add larger, independently labelled scenarios before making any general performance claim.

## Validation

```cmd
py -m compileall backend\app
py -c "import sys; sys.path.insert(0,'backend'); from app.database import initialize; from app.investigator import benchmark; initialize(); print(benchmark())"
cd frontend
npm run build
```

## Demo path

1. Select **Revenue dashboard dropped 37%**.
2. Run the investigation.
3. Inspect the selected `customer_id` rename and its evidence records.
4. Follow the lineage through orders, recognized revenue, and the dashboard.
5. Select **Customer email validity declined** to demonstrate missing-evidence abstention.
6. Select **Payment status values became invalid** to demonstrate tie-based abstention.
7. Show the benchmark where newer unrelated metadata defeats the latest-change heuristic.

## Design decisions, and what I rejected

**Abstention is a first-class result, not a failure.** On a data incident a confidently wrong root cause sends an engineer down the wrong path and costs more than saying "not enough evidence." Two of the six benchmark incidents expect an abstention, and abstaining correctly counts as correct.

**A tie is resolved by refusing, never by recency.** Candidates are loaded newest-first, so a stable sort on score alone would have handed every tie to the newest change — silently, with nobody noticing. `INC_48` exists to catch exactly that: two changes to the same column two minutes apart, both scoring 9.5, margin 0.0. The system returns `insufficient_evidence` and shows both.

**Evidence tiers, not confidence.** A tier requires a score floor, a minimum number of *independent* supporting features, no contradiction, and a margin over the runner-up. "STRONG" therefore means well-separated evidence. It is deliberately not called a confidence or a probability, because it is neither.

**Penalties, not just rewards.** Without the description-only and different-field penalties, an unrelated recent edit beats an older relevant one. The penalties are what make content outrank recency — which is the entire benchmark result.

**The model may re-order, never fabricate.** An LLM pick is discarded if the ID is unknown or if it fails the tier rules. So the model can be wrong without the output being wrong.

**Rejected:** an autonomous agent loop (unjustifiable at 7 assets, and it would obscure the reasoning boundary); Neo4j (BFS over 9 edges is enough); a vector store; multi-agent debate; and an alert prefilter or credential gateway — those solve production scale this project does not have.

## Limitations

- Metadata and ground truth are synthetic and intentionally small.
- The evidence score uses explicit field match, event/test compatibility, lineage distance, recency, prior passing tests, and contradiction penalties. Its tiers are deterministic heuristics, not calibrated probabilities.
- LLM mode depends on provider JSON-mode compatibility and falls back safely if the provider fails.
- There is no authentication, tenant isolation, catalog connector, migration system, or production deployment configuration.
- Investigation results support triage; they must not trigger autonomous remediation.
