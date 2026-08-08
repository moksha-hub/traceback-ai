import json
import os
from typing import Any

import httpx

from .database import save_run
from .tools import MetadataTools, ROOT_CAUSE_KINDS, parse_time

def candidate_fields(candidate: dict[str, Any]) -> set[str]:
    keys = ("column", "old_column", "new_column", "field", "old_key", "new_key")
    return {
        str(candidate["details"][key]).lower()
        for key in keys
        if candidate["details"].get(key)
    }


def test_kind_matches(failed: dict[str, Any], candidate: dict[str, Any]) -> bool:
    test_name = failed["details"].get("test")
    return (
        (test_name == "freshness" and candidate["kind"] == "source_delay")
        or (test_name == "unique" and candidate["kind"] == "transformation_change")
        or (
            test_name in {"not_null", "numeric_type", "accepted_values"}
            and candidate["kind"] == "schema_change"
        )
    )


def deterministic_rank(
    incident: dict[str, Any], failed: dict[str, Any], candidates: list[dict[str, Any]],
    upstream_distances: dict[str, int], history: list[dict[str, Any]],
) -> tuple[str | None, float, list[dict[str, Any]]]:
    detected = parse_time(incident["detected_at"])
    failed_column = str(failed["details"].get("column") or "").lower()
    ranked = []
    for candidate in candidates:
        features: list[str] = []
        contradictions: list[str] = []
        fields = candidate_fields(candidate)
        score = 0.0
        if failed_column and failed_column in fields:
            score += 3.0
            features.append("exact_field_match")
        elif failed_column and fields:
            score -= 2.0
            contradictions.append("different_field")
        if test_kind_matches(failed, candidate):
            score += 2.0
            features.append("test_change_type_match")
        distance = upstream_distances[candidate["asset_id"]]
        lineage_points = 2.5 if distance == 0 else {1: 2.0, 2: 1.0, 3: 0.5}.get(distance, 0)
        score += lineage_points
        features.append(f"lineage_distance_{distance}")
        minutes = max(0, (detected - parse_time(candidate["occurred_at"])).total_seconds() / 60)
        time_points = 2.0 if minutes <= 15 else 1.0 if minutes <= 60 else 0.5
        score += time_points
        features.append("recent_change")
        if any(item["kind"] == "test_pass" and parse_time(item["occurred_at"]) < parse_time(candidate["occurred_at"]) for item in history):
            score += 1.5
            features.append("passed_before_change")
        if candidate["details"].get("change") in {"description_updated", "formatting_only"}:
            score -= 2.0
            contradictions.append("non_functional_change")
        ranked.append({
            "evidence_id": candidate["id"], "score": round(score, 2),
            "features": features, "contradictions": contradictions,
            "minutes_before": round(minutes), "lineage_distance": distance,
        })
    ranked.sort(key=lambda item: (-item["score"], item["evidence_id"]))
    for item in ranked:
        competitor = max((other["score"] for other in ranked if other is not item), default=0)
        item["margin"] = round(item["score"] - competitor, 2)
        if item["score"] >= 7 and len(item["features"]) >= 3 and item["margin"] >= 2 and not item["contradictions"]:
            item["evidence_tier"] = "strong"
        elif item["score"] >= 5 and len(item["features"]) >= 2 and item["margin"] >= 1:
            item["evidence_tier"] = "moderate"
        else:
            item["evidence_tier"] = "insufficient"
    if not ranked or ranked[0]["evidence_tier"] == "insufficient":
        return None, ranked[0]["score"] if ranked else 0.0, ranked
    return ranked[0]["evidence_id"], ranked[0]["score"], ranked

def llm_select(
    incident: dict[str, Any], failed: dict[str, Any],
    candidates: list[dict[str, Any]], history: list[dict[str, Any]],
) -> str | None:
    api_key = os.getenv("LLM_API_KEY")
    model = os.getenv("LLM_MODEL")
    if not api_key or not model or not candidates:
        return None
    base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    candidate_view = [
        {key: item[key] for key in ("id", "kind", "asset_name", "occurred_at", "title", "details")}
        for item in candidates
    ]
    prompt = {
        "incident": {key: incident[key] for key in ("title", "symptom", "detected_at")},
        "failed_test": failed,
        "candidate_evidence": candidate_view,
        "test_history": history,
        "task": "Choose only the strongest causal evidence ID, or null if evidence is insufficient.",
    }
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "You rank retrieved data-incident evidence. Never invent IDs. Return JSON with root_cause_evidence_id and a short rationale."},
            {"role": "user", "content": json.dumps(prompt)},
        ],
    }
    try:
        response = httpx.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
            timeout=25.0,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        selected = json.loads(content).get("root_cause_evidence_id")
        allowed = {item["id"] for item in candidates}
        return selected if selected in allowed else None
    except (httpx.HTTPError, KeyError, TypeError, json.JSONDecodeError):
        return None


def public_evidence(item: dict[str, Any]) -> dict[str, Any]:
    return {key: item[key] for key in ("id", "kind", "asset_id", "asset_name", "occurred_at", "title", "details")}


def insufficient_result(
    incident: dict[str, Any], failed: dict[str, Any], candidates: list[dict[str, Any]],
    ranked: list[dict[str, Any]], tools: MetadataTools, engine: str, persist: bool,
) -> dict[str, Any]:
    evidence = [failed, *candidates]
    ambiguous = len(ranked) > 1 and ranked[0]["margin"] < 1
    reason = (
        "The two leading changes have nearly equal evidence, so Traceback refuses to break the tie by recency."
        if ambiguous
        else "No recent upstream change had enough independent evidence to name a cause safely."
    )
    result = {
        "status": "insufficient_evidence",
        "engine": engine,
        "incident": public_incident(incident, failed),
        "root_cause": None,
        "affected_assets": tools.downstream_impact(incident["failed_asset_id"]),
        "lineage_path": [incident["failed_asset_name"]],
        "owner": None,
        "evidence": [public_evidence(item) for item in evidence],
        "candidate_assessments": ranked[:3],
        "reasoning": [reason],
        "tool_trace": tools.trace,
        "validation": {
            "evidence_ids_valid": all(item["id"] in tools.all_evidence_ids() for item in evidence),
            "lineage_valid": True,
            "timestamps_valid": True,
            "blast_radius_valid": True,
            "owner_valid": True,
        },
    }
    result["run_id"] = save_run(incident["id"], engine, result["status"], result) if persist else None
    return result

def public_incident(incident: dict[str, Any], failed: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": incident["id"],
        "title": incident["title"],
        "failed_asset_id": incident["failed_asset_id"],
        "failed_asset_name": incident["failed_asset_name"],
        "failed_test": failed["details"].get("test"),
        "failed_column": failed["details"].get("column"),
        "detected_at": incident["detected_at"],
        "symptom": incident["symptom"],
    }


def build_validated_result(
    incident: dict[str, Any], failed: dict[str, Any], candidate: dict[str, Any],
    candidates: list[dict[str, Any]], ranked: list[dict[str, Any]],
    history: list[dict[str, Any]], tools: MetadataTools, engine: str,
    persist: bool,
) -> dict[str, Any]:
    cause_path_ids = tools.path_between(candidate["asset_id"], incident["failed_asset_id"])
    impact = tools.downstream_impact(incident["failed_asset_id"])
    impact_ids = [item["asset_id"] for item in impact]
    full_path_ids = [*cause_path_ids, *[item for item in impact_ids if item not in cause_path_ids]]
    names = tools.asset_names(set(full_path_ids))
    owner = tools.get_owner(candidate["asset_id"])
    minutes_before = round(
        (parse_time(incident["detected_at"]) - parse_time(candidate["occurred_at"])).total_seconds() / 60
    )
    assessment = next(item for item in ranked if item["evidence_id"] == candidate["id"])
    score = assessment["score"]
    strength = assessment["evidence_tier"]
    supporting = [candidate, failed, *history[:1]]
    evidence_ids = {item["id"] for item in supporting}
    valid_ids = tools.all_evidence_ids()
    validation = {
        "evidence_ids_valid": evidence_ids <= valid_ids,
        "lineage_valid": candidate["asset_id"] == incident["failed_asset_id"] or bool(cause_path_ids),
        "timestamps_valid": parse_time(candidate["occurred_at"]) <= parse_time(incident["detected_at"]),
        "blast_radius_valid": bool(impact),
        "owner_valid": owner.get("id") == candidate["asset_id"],
    }
    status = "validated" if all(validation.values()) else "rejected"
    result = {
        "status": status,
        "engine": engine,
        "incident": public_incident(incident, failed),
        "root_cause": {
            "title": candidate["title"],
            "description": f"{candidate['title']} in {candidate['asset_name']} {minutes_before} minutes before the incident.",
            "asset_id": candidate["asset_id"],
            "asset_name": candidate["asset_name"],
            "event_id": candidate["id"],
            "evidence_strength": strength,
            "ranking_score": score,
            "score_margin": assessment["margin"],
            "score_features": assessment["features"],
            "contradictions": assessment["contradictions"],
        },
        "affected_assets": impact,
        "lineage_path": [names[item] for item in full_path_ids],
        "owner": {"team": owner.get("owner"), "asset": owner.get("name")},
        "evidence": [public_evidence(item) for item in supporting],
        "reasoning": [
            f"{candidate['asset_name']} is on the upstream path to {incident['failed_asset_name']}.",
            f"The change occurred {minutes_before} minutes before the failed test.",
            "The selected cause shares fields or test concepts with the failure evidence.",
        ],
        "tool_trace": tools.trace,
        "validation": validation,
    }
    result["run_id"] = save_run(incident["id"], engine, status, result) if persist else None
    return result

def investigate(incident_id: str, mode: str = "auto", persist: bool = True) -> dict[str, Any]:
    if mode not in {"auto", "deterministic"}:
        raise ValueError("Mode must be auto or deterministic")
    tools = MetadataTools()
    incident = tools.get_incident(incident_id)
    if incident is None:
        raise LookupError("Incident not found")
    failed = tools.get_failed_test(incident)
    upstream = tools.get_lineage(incident["failed_asset_id"], "upstream", 3)
    upstream_distances = {item["asset_id"]: item["distance"] for item in upstream}
    upstream_distances[incident["failed_asset_id"]] = 0
    candidates = tools.get_recent_changes(set(upstream_distances), incident["detected_at"])
    history = tools.get_test_history(failed, incident["detected_at"])
    selected_id, _, ranked = deterministic_rank(
        incident, failed, candidates, upstream_distances, history
    )
    engine = "fixed-workflow-evidence-ranker"
    if mode == "auto" and os.getenv("LLM_API_KEY") and os.getenv("LLM_MODEL"):
        llm_choice = llm_select(incident, failed, candidates, history)
        llm_assessment = next((item for item in ranked if item["evidence_id"] == llm_choice), None)
        if llm_assessment and llm_assessment["evidence_tier"] != "insufficient":
            selected_id = llm_choice
            engine = "fixed-workflow-llm-ranker"
            tools._record("rank_candidates_with_llm", f"Selected {llm_choice}")
        else:
            tools._record("rank_candidates_with_llm", "Model selection was missing or below the evidence threshold; used baseline")
    else:
        tools._record("rank_candidates", f"Selected {selected_id}" if selected_id else "No candidate passed score and margin rules")
    if selected_id is None:
        return insufficient_result(incident, failed, candidates, ranked, tools, engine, persist)
    candidate = next(item for item in candidates if item["id"] == selected_id)
    return build_validated_result(
        incident, failed, candidate, candidates, ranked, history, tools, engine, persist
    )


def benchmark() -> dict[str, Any]:
    incidents = MetadataTools().list_incidents()
    rows = []
    latest_correct = 0
    for summary in incidents:
        probe = MetadataTools()
        incident = probe.get_incident(summary["id"])
        if incident is None:
            continue
        failed = probe.get_failed_test(incident)
        upstream = probe.get_lineage(incident["failed_asset_id"], "upstream", 3)
        allowed = {item["asset_id"] for item in upstream} | {incident["failed_asset_id"]}
        candidates = probe.get_recent_changes(allowed, incident["detected_at"])
        latest_prediction = candidates[0]["id"] if candidates else None
        result = investigate(summary["id"], mode="deterministic", persist=False)
        predicted = result["root_cause"]["event_id"] if result["root_cause"] else None
        expected = incident["expected_root_cause_id"]
        latest_is_correct = latest_prediction == expected
        latest_correct += int(latest_is_correct)
        rows.append({
            "incident_id": incident["id"],
            "title": incident["title"],
            "expected": expected,
            "latest_prediction": latest_prediction,
            "predicted": predicted,
            "correct": predicted == expected,
            "status": result["status"],
        })
    correct = sum(row["correct"] for row in rows)
    total = len(rows)
    return {
        "name": "seeded incident benchmark",
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 3) if total else 0,
        "approaches": [
            {"name": "Most recent change", "correct": latest_correct, "accuracy": round(latest_correct / total, 3) if total else 0},
            {"name": "Evidence ranking", "correct": correct, "accuracy": round(correct / total, 3) if total else 0},
        ],
        "rows": rows,
        "note": "Results are measured on six transparent seeded incidents; they are not production claims.",
    }
