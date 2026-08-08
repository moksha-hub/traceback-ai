import json
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from .database import connect

ROOT_CAUSE_KINDS = {"schema_change", "source_delay", "transformation_change"}


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class MetadataTools:
    """Deterministic, bounded access to incident metadata."""

    def __init__(self) -> None:
        self.trace: list[dict[str, Any]] = []

    def _record(self, tool: str, result: str) -> None:
        self.trace.append({"step": len(self.trace) + 1, "tool": tool, "result": result})

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        with connect() as db:
            row = db.execute(
                """SELECT i.*, a.name AS failed_asset_name
                   FROM incidents i JOIN assets a ON a.id = i.failed_asset_id
                   WHERE i.id = ?""",
                (incident_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_evidence(self, evidence_id: str) -> dict[str, Any] | None:
        with connect() as db:
            row = db.execute(
                """SELECT e.*, a.name AS asset_name FROM evidence e
                   JOIN assets a ON a.id = e.asset_id WHERE e.id = ?""",
                (evidence_id,),
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["details"] = json.loads(item.pop("details_json"))
        return item

    def list_incidents(self) -> list[dict[str, Any]]:
        with connect() as db:
            rows = db.execute(
                """SELECT i.id, i.title, i.detected_at, i.symptom,
                          a.name AS failed_asset_name,
                          json_extract(e.details_json, '$.test') AS failed_test
                   FROM incidents i
                   JOIN assets a ON a.id = i.failed_asset_id
                   JOIN evidence e ON e.id = i.initial_evidence_id
                   ORDER BY i.detected_at"""
            ).fetchall()
        return [dict(row) for row in rows]

    def get_failed_test(self, incident: dict[str, Any]) -> dict[str, Any]:
        item = self.get_evidence(incident["initial_evidence_id"])
        if item is None:
            raise ValueError("Incident references missing initial evidence")
        self._record("get_failed_test", f"Found {item['id']}: {item['title']}")
        return item

    def _edges(self) -> list[tuple[str, str]]:
        with connect() as db:
            rows = db.execute(
                "SELECT upstream_id, downstream_id FROM lineage_edges"
            ).fetchall()
        return [(row["upstream_id"], row["downstream_id"]) for row in rows]

    def _walk(self, start: str, direction: str, max_depth: int = 3) -> list[dict[str, Any]]:
        adjacency: dict[str, list[str]] = {}
        for upstream, downstream in self._edges():
            source, target = (upstream, downstream) if direction == "downstream" else (downstream, upstream)
            adjacency.setdefault(source, []).append(target)
        found: list[dict[str, Any]] = []
        queue = deque([(start, 0)])
        visited = {start}
        while queue:
            current, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for neighbor in adjacency.get(current, []):
                if neighbor in visited:
                    continue
                visited.add(neighbor)
                found.append({"asset_id": neighbor, "distance": depth + 1})
                queue.append((neighbor, depth + 1))
        return found

    def get_lineage(self, asset_id: str, direction: str, max_depth: int = 3) -> list[dict[str, Any]]:
        if direction not in {"upstream", "downstream"}:
            raise ValueError("Direction must be upstream or downstream")
        items = self._walk(asset_id, direction, max_depth)
        names = self.asset_names({item["asset_id"] for item in items})
        for item in items:
            item["name"] = names[item["asset_id"]]
        self._record("get_lineage", f"Found {len(items)} {direction} asset(s)")
        return items

    def asset_names(self, asset_ids: set[str]) -> dict[str, str]:
        if not asset_ids:
            return {}
        placeholders = ",".join("?" for _ in asset_ids)
        with connect() as db:
            rows = db.execute(
                f"SELECT id, name FROM assets WHERE id IN ({placeholders})",
                tuple(asset_ids),
            ).fetchall()
        return {row["id"]: row["name"] for row in rows}

    def get_recent_changes(
        self, asset_ids: set[str], detected_at: str, minutes: int = 120
    ) -> list[dict[str, Any]]:
        if not asset_ids:
            return []
        end = parse_time(detected_at)
        start = end - timedelta(minutes=minutes)
        placeholders = ",".join("?" for _ in asset_ids)
        kinds = tuple(ROOT_CAUSE_KINDS)
        kind_placeholders = ",".join("?" for _ in kinds)
        query = f"""SELECT e.*, a.name AS asset_name FROM evidence e
                    JOIN assets a ON a.id = e.asset_id
                    WHERE e.asset_id IN ({placeholders})
                      AND e.kind IN ({kind_placeholders})
                      AND e.occurred_at BETWEEN ? AND ?
                    ORDER BY e.occurred_at DESC"""
        params = (*asset_ids, *kinds, start.isoformat(), end.isoformat())
        with connect() as db:
            rows = db.execute(query, params).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json"))
            items.append(item)
        self._record("get_recent_changes", f"Found {len(items)} candidate change(s)")
        return items

    def get_test_history(self, failed: dict[str, Any], detected_at: str) -> list[dict[str, Any]]:
        column = failed["details"].get("column")
        test_name = failed["details"].get("test")
        with connect() as db:
            rows = db.execute(
                """SELECT e.*, a.name AS asset_name FROM evidence e
                   JOIN assets a ON a.id = e.asset_id
                   WHERE e.asset_id = ? AND e.kind IN ('test_pass', 'test_failure')
                     AND e.occurred_at <= ? AND e.id != ?
                   ORDER BY e.occurred_at DESC LIMIT 5""",
                (failed["asset_id"], detected_at, failed["id"]),
            ).fetchall()
        history = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json"))
            if column and item["details"].get("column") not in {None, column}:
                continue
            if test_name and item["details"].get("test") != test_name:
                continue
            history.append(item)
        self._record("get_test_history", f"Found {len(history)} comparable prior test(s)")
        return history

    def get_owner(self, asset_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute(
                "SELECT id, name, owner FROM assets WHERE id = ?", (asset_id,)
            ).fetchone()
        owner = dict(row) if row else {"id": asset_id, "name": asset_id, "owner": None}
        self._record("get_owner", owner.get("owner") or "Owner is unknown")
        return owner

    def downstream_impact(self, failed_asset_id: str) -> list[dict[str, Any]]:
        items = [{"asset_id": failed_asset_id, "distance": 0}]
        items.extend(self._walk(failed_asset_id, "downstream", 4))
        names = self.asset_names({item["asset_id"] for item in items})
        for item in items:
            item["name"] = names[item["asset_id"]]
        return items

    def path_between(self, start: str, target: str, max_depth: int = 5) -> list[str]:
        adjacency: dict[str, list[str]] = {}
        for upstream, downstream in self._edges():
            adjacency.setdefault(upstream, []).append(downstream)
        queue = deque([(start, [start])])
        visited = {start}
        while queue:
            current, path = queue.popleft()
            if current == target:
                return path
            if len(path) > max_depth:
                continue
            for neighbor in adjacency.get(current, []):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, [*path, neighbor]))
        return []

    def all_evidence_ids(self) -> set[str]:
        with connect() as db:
            rows = db.execute("SELECT id FROM evidence").fetchall()
        return {row["id"] for row in rows}
