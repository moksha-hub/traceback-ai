# Design notes

## Product boundary

Traceback investigates one seeded incident at a time. It does not ingest arbitrary warehouses, execute SQL, repair pipelines, or claim production accuracy.

## Data model

- `assets`: tables, models, and dashboards plus ownership.
- `lineage_edges`: directed upstream-to-downstream dependencies.
- `evidence`: tests, schema changes, source delays, and transformation changes.
- `incidents`: the initial failure and hidden benchmark ground truth.
- `investigation_runs`: immutable result snapshots.

## Graph construction

`database.py` defines a reproducible synthetic fixture. Assets are graph nodes; each `lineage_edges` row points from an upstream asset to a downstream asset. `MetadataTools` loads those edges into an adjacency list and uses breadth-first search with a visited set. Upstream investigation stops after three levels, downstream impact after four, and path search after five. This MVP does not claim to parse SQL or connect to a live catalog.

## Investigation flow

The orchestration is intentionally fixed and inspectable—not an autonomous tool-selection loop:

1. Read the initial failed test.
2. Traverse up to three lineage levels upstream.
3. Retrieve only schema, source-delay, and transformation changes from the previous two hours.
4. Retrieve prior runs of the same test and column.
5. Apply the evidence rules below; an optional LLM may select only a candidate that already passes those rules.
6. Deterministically compute downstream impact and ownership.
7. Reject conclusions with invalid IDs, impossible timestamps, or unrelated assets.

The fixed sequence keeps the MVP easy to explain and prevents the model from reaching arbitrary tools.

## Evidence score

The score is an explainable ordering heuristic, not a probability:

| Signal | Points |
|---|---:|
| Failed column exactly matches a changed field | +3.0 |
| Test family matches the event type | +2.0 |
| Same asset / 1 / 2 / 3 levels upstream | +2.5 / +2.0 / +1.0 / +0.5 |
| Change occurred within 15 / 60 / 120 minutes | +2.0 / +1.0 / +0.5 |
| Same test passed before the candidate change | +1.5 |
| Candidate changes a different named field | -2.0 |
| Description-only or formatting-only change | -2.0 |

Evidence tiers also require separation from alternatives:

- **STRONG:** score at least 7, at least three supporting features, no contradiction, and a lead of at least 2 points.
- **MODERATE:** score at least 5, at least two supporting features, and a lead of at least 1 point.
- **INSUFFICIENT:** anything below those rules. A top-two margin below 1 is treated as ambiguity, even when both scores are high.

The deterministic tie-breaker is therefore abstention, not recency. The API returns the top assessments so the reason is inspectable.

## Why hybrid instead of fully autonomous

Language models help rank ambiguous evidence, but they should not invent graph relationships or permissions. Deterministic operations own facts and constraints; the model is limited to choosing among retrieved evidence IDs.

## Runtime validation

A selected cause is accepted only when its evidence ID exists, its asset is the failed asset or upstream, its timestamp precedes the incident, the downstream impact is computed from stored edges, and ownership is read from metadata. The model's free-form rationale is not rendered as fact.

## Benchmark boundary

Expected root-cause IDs are stored with fixtures but never returned by incident APIs or included in the investigator prompt. The six-case suite checks four known causes, one missing-evidence abstention, and one ambiguity abstention. The benchmark compares predictions only after each investigation completes. It is a demo-scale behavioural check—not evidence of generalization—and production claims would require independently labelled historical incidents.

## Failure behavior

- Missing, weak, or tied evidence produces `insufficient_evidence`.
- The LLM request has a 25-second timeout; provider, JSON, or unknown-ID failures fall back to deterministic ranking.
- SQLite is local and synchronous in this MVP. A required metadata query failure returns HTTP 503 and produces no root cause rather than guessing.
- Invalid IDs, impossible timestamps, or unrelated assets produce `rejected`.
- The dashboard displays the failure state instead of an unverified cause.

There are no retries or distributed timeouts because there are no remote metadata tools in this fixture. A connector-based version would need per-tool deadlines, retries, and partial-result rules.

## Deliberate trade-offs

- **SQLite over PostgreSQL/Neo4j:** zero setup is more valuable for this bounded demo; BFS is sufficient for seven assets.
- **Plain functions over an agent framework:** the reasoning boundary and tool budget remain visible.
- **Structured results over generated reports:** deterministic validation remains practical.
- **Seeded scenarios over fake production integration:** ground truth is inspectable and reproducible.

## Production evolution

A real system would consume catalog and orchestration events, enforce tenant- and policy-aware retrieval, run investigations asynchronously, version prompts/models, calibrate abstention thresholds, and evaluate on independently labelled historical incidents.
