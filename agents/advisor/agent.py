"""Advisor agent: generate evidence-cited summaries and playbook recommendations."""
from pathlib import Path
import pandas as pd

import schemas
from store.evidence import get_lines

_PLAYBOOK = {
    "5xx": "Inspect upstream API/WSGI worker health, recent 5xx endpoints, and database or RPC connectivity.",
    "latency": "Check downstream service timeouts, slow DB queries, and thread/worker pool saturation.",
    "lifecycle": "Audit VM lifecycle state transitions (create/claim/spawn/delete) and hypervisor resource locks.",
    "error": "Triage error/exception stack traces in the cited log lines and verify dependent service health.",
    "nova-compute": "Verify nova-compute hypervisor connectivity, libvirt/KVM daemon status, and host disk/RAM headroom.",
    "nova-scheduler": "Inspect nova-scheduler filter/weigher logs for placement failures or host capacity exhaustion.",
    "nova-api": "Check nova-api WSGI workers, Keystone auth latency, and request queue backlog.",
}


def _match_playbook(evidence_df: pd.DataFrame, root_service: str | None) -> tuple[list[str], list[str]]:
    """Return (signals_found, recommended_actions) derived strictly from stored evidence."""
    signals: list[str] = []
    actions: list[str] = []

    def add_action(key: str) -> None:
        action = _PLAYBOOK.get(key)
        if action and action not in actions:
            actions.append(action)

    if (evidence_df["http_status"].fillna(0) >= 500).any():
        signals.append("HTTP 5xx responses")
        add_action("5xx")
    if (evidence_df["resp_time"].fillna(0.0) >= 1.0).any():
        signals.append("elevated response latency")
        add_action("latency")
    if evidence_df["lifecycle"].notna().any() and evidence_df["tag"].eq("error").any():
        signals.append("VM lifecycle error")
        add_action("lifecycle")
    if evidence_df["tag"].isin(["error", "warning"]).any():
        signals.append("error/warning log events")
        add_action("error")

    if root_service and root_service in _PLAYBOOK:
        add_action(root_service)

    if not actions:
        signals.append("anomalous template or volume shift")
        add_action("error")

    return signals, actions


def advise(
    incidents: pd.DataFrame,
    events_path: str,
    templates: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Produce grounded advisories for each incident using only stored evidence."""
    if incidents.empty:
        return schemas.empty_frame("advisories")

    tmpl_map = (
        templates.set_index("template_id")["template"].to_dict()
        if templates is not None and not templates.empty
        else {}
    )

    rows: list[dict] = []
    for inc in incidents.to_dict("records"):
        line_nos = [int(x) for x in (inc.get("evidence_line_nos") or [])]
        ev_df = get_lines(events_path, line_nos) if line_nos else pd.DataFrame()
        root_svc = inc.get("root_cause_service")
        root_svc = str(root_svc) if pd.notna(root_svc) and root_svc else None

        if ev_df.empty:
            rows.append({
                "incident_id": str(inc["incident_id"]),
                "source": str(inc["source"]),
                "severity": str(inc["severity"]),
                "root_cause_service": root_svc,
                "summary": "Insufficient stored evidence to diagnose this incident.",
                "recommended_actions": ["Collect additional parsed log evidence before taking action."],
                "cited_line_nos": [],
                "grounded": False,
            })
            continue

        cited = ev_df["line_no"].astype(int).tolist()
        signals, actions = _match_playbook(ev_df, root_svc)
        top_tids = ev_df["template_id"].dropna().astype(int).unique().tolist()[:2]
        sample_templates = [tmpl_map[t] for t in top_tids if t in tmpl_map]
        svc_label = root_svc or "unknown service"
        tmpl_note = f" Top pattern: '{sample_templates[0]}'." if sample_templates else ""
        summary = (
            f"{str(inc['severity']).upper()} incident in {inc['source']} "
            f"likely originating in {svc_label} ({', '.join(signals)}). "
            f"Cited lines: {cited[:5]}.{tmpl_note}"
        )

        rows.append({
            "incident_id": str(inc["incident_id"]),
            "source": str(inc["source"]),
            "severity": str(inc["severity"]),
            "root_cause_service": root_svc,
            "summary": summary,
            "recommended_actions": actions,
            "cited_line_nos": cited,
            "grounded": True,
        })

    return pd.DataFrame(rows, columns=schemas.ADVISORIES.names)


def run(state: dict) -> dict:
    """LangGraph node: generate evidence-grounded advisories for correlated incidents."""
    incidents = pd.read_parquet(state["incidents_path"])
    templates_path = state.get("templates_path")
    templates = pd.read_parquet(templates_path) if templates_path and Path(templates_path).exists() else None
    advisories = advise(incidents, state["events_path"], templates)
    out = Path(state["out_dir"])
    path = out / "advisories.parquet"
    schemas.write(advisories, "advisories", path)
    return {
        "advisories_path": str(path),
        "log": state.get("log", []) + [f"advisor: {len(advisories)} advisories ({int(advisories['grounded'].sum()) if len(advisories) else 0} grounded)"],
    }
