"""Correlation agent: group related anomalies into incidents with root-cause attribution."""
from pathlib import Path
import pandas as pd

import schemas

_SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}


def _pick_root_cause(members: list[dict]) -> str | None:
    """Return the service of the earliest anomaly (tie-broken by highest score)."""
    with_service = [m for m in members if pd.notna(m.get("service")) and m.get("service")]
    if not with_service:
        return None
    earliest = min(with_service, key=lambda m: (m["ts"], -float(m["score"])))
    return str(earliest["service"])


def _dedup_lines(members: list[dict], limit: int = 15) -> list[int]:
    seen: set[int] = set()
    out: list[int] = []
    for m in members:
        for ln in m.get("evidence_line_nos") or []:
            val = int(ln)
            if val not in seen:
                seen.add(val)
                out.append(val)
                if len(out) >= limit:
                    return out
    return out


def correlate(anomalies: pd.DataFrame, window_minutes: int = 10) -> pd.DataFrame:
    """Group anomalies per source into incidents within a time window or shared instance."""
    if anomalies.empty:
        return schemas.empty_frame("incidents")

    df = anomalies.sort_values(["source", "ts", "score"], ascending=[True, True, False]).copy()
    gap = pd.Timedelta(minutes=window_minutes)
    incidents: list[dict] = []

    for source, group in df.groupby("source", sort=True):
        clusters: list[dict] = []
        for row in group.to_dict("records"):
            inst = row.get("instance_id")
            inst = str(inst) if pd.notna(inst) and inst else None
            ts = row["ts"]

            target = None
            for cluster in reversed(clusters):
                same_instance = inst is not None and inst in cluster["instances"]
                within_window = ts - cluster["end_ts"] <= gap
                if same_instance or within_window:
                    target = cluster
                    break

            if target is None:
                target = {
                    "source": source,
                    "start_ts": ts,
                    "end_ts": ts,
                    "instances": set(),
                    "members": [],
                }
                clusters.append(target)

            target["start_ts"] = min(target["start_ts"], ts)
            target["end_ts"] = max(target["end_ts"], ts)
            if inst is not None:
                target["instances"].add(inst)
            target["members"].append(row)

        for cluster in clusters:
            members = cluster["members"]
            services = sorted({str(m["service"]) for m in members if pd.notna(m.get("service")) and m.get("service")})
            max_sev = max(
                (str(m.get("severity") or "low") for m in members),
                key=lambda s: _SEVERITY_RANK.get(s, 0),
            )
            incidents.append({
                "incident_id": f"inc{len(incidents) + 1:05d}",
                "source": source,
                "start_ts": cluster["start_ts"],
                "end_ts": cluster["end_ts"],
                "root_cause_service": _pick_root_cause(members),
                "affected_services": services,
                "instance_ids": sorted(cluster["instances"]),
                "anomaly_ids": [str(m["anomaly_id"]) for m in members],
                "severity": max_sev,
                "max_score": float(max(float(m["score"]) for m in members)),
                "evidence_line_nos": _dedup_lines(members),
            })

    return pd.DataFrame(incidents, columns=schemas.INCIDENTS.names)


def run(state: dict) -> dict:
    """LangGraph node: correlate anomalies into incidents.parquet."""
    anomalies = pd.read_parquet(state["anomalies_path"])
    incidents = correlate(anomalies)
    out = Path(state["out_dir"])
    path = out / "incidents.parquet"
    schemas.write(incidents, "incidents", path)
    return {
        "incidents_path": str(path),
        "log": state.get("log", []) + [f"correlation: {len(incidents)} incidents"],
    }
