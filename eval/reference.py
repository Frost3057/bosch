"""Reference detectors (owner: E) - simple, explainable baselines to compare the Anomaly agent against.

They read the SAME events.parquet the agents produce (schemas.EVENTS), so every detector is scored
on identical data:

  ref_error_lines   alert a VM if it has a real ERROR/CRITICAL *level* line (not the keyword tag)
  ref_phase_timing  alert a VM the moment one lifecycle step (claim, prepare, boot, network, teardown)
                    runs longer than its normal limit, or starts and never finishes (timeout).
                    Limits come from normal1 only: max(1.2 x slowest normal1 VM, slowest + 2 s).

Both return the anomalies schema (scope='instance'), so eval.score / eval.scorecard treat them like any agent output.
"""
import numpy as np
import pandas as pd

# lifecycle markers: (text that must be in the template, word that must be in the template OR the params)
MARKERS = {
    "claim_start": ("Attempting claim", None), "claim_ok": ("Claim successful", None),
    "create_image": ("Creating image", None), "vm_started": ("Lifecycle Event", "Started"),
    "spawned": ("successfully", "spawned"), "terminate": ("Terminating instance", None),
    "destroyed": ("successfully", "destroyed"),
}
STEPS = [("claim", "claim_start", "claim_ok"), ("prepare", "claim_ok", "create_image"),
         ("boot", "create_image", "vm_started"), ("network", "vm_started", "spawned"),
         ("teardown", "terminate", "destroyed")]


def lifecycle_times(events: pd.DataFrame, templates: pd.DataFrame) -> pd.DataFrame:
    """One row per (source, instance_id): first timestamp of each lifecycle marker + step durations."""
    text = templates.set_index("template_id")["template"]
    ev = events.dropna(subset=["instance_id"]).copy()
    ev["template"] = ev["template_id"].map(text).fillna("")
    params = ev["params"].map(lambda p: " ".join(map(str, p)) if p is not None else "")
    out = ev.groupby(["source", "instance_id"]).agg(first_ts=("ts", "min"), last_ts=("ts", "max"),
                                                    first_line=("line_no", "min")).copy()
    for name, (anchor, word) in MARKERS.items():
        hit = ev["template"].str.contains(anchor, regex=False)
        if word:
            hit &= ev["template"].str.contains(word, regex=False) | params.str.contains(word, regex=False)
        g = ev[hit].groupby(["source", "instance_id"])
        out[f"t_{name}"] = g["ts"].min()
        out[f"line_{name}"] = g["line_no"].min()
    for step, a, b in STEPS:
        out[f"{step}_s"] = (out[f"t_{b}"] - out[f"t_{a}"]).dt.total_seconds()
    return out.reset_index()


def learn_limits(life: pd.DataFrame) -> dict:
    n1 = life[life.source == "normal1"]
    lim = {}
    for step, *_ in STEPS:
        x = n1[f"{step}_s"].dropna()
        lim[step] = {"median": round(float(x.median()), 2), "max": round(float(x.max()), 2),
                     "limit": round(float(max(x.max() * 1.2, x.max() + 2.0)), 2)}
    return lim


def _row(i, detector, source, ts, instance_id, score, lines):
    return dict(anomaly_id=f"r{i:07d}", scope="instance", detector=detector, source=source, ts=ts, service="nova-compute",
                instance_id=instance_id, score=float(score), severity="high" if score >= 2 else "medium",
                top_templates=[], evidence_line_nos=[int(x) for x in lines if pd.notna(x)])


def ref_phase_timing(life: pd.DataFrame, lim: dict, end_of_source: pd.Series) -> pd.DataFrame:
    rows = []
    for r in life[life.source != "normal1"].itertuples():
        cands = []
        for step, a, b in STEPS:
            start = getattr(r, f"t_{a}")
            if pd.isna(start):
                continue
            L = lim[step]["limit"]; deadline = start + pd.Timedelta(seconds=L)
            dur = getattr(r, f"{step}_s")
            if pd.notna(dur) and dur > L:
                cands.append((deadline, dur / lim[step]["median"], [getattr(r, f"line_{a}"), getattr(r, f"line_{b}")], step))
            elif pd.isna(dur) and end_of_source[r.source] > deadline:          # started, never finished
                cands.append((deadline, 3.0, [getattr(r, f"line_{a}")], step + "_timeout"))
        if cands:
            ts, score, lines, step = min(cands, key=lambda c: c[0])
            rows.append(_row(len(rows) + 1, f"ref_phase_timing:{step}", r.source, ts, r.instance_id, score, lines))
    return pd.DataFrame(rows)


def ref_error_lines(events: pd.DataFrame) -> pd.DataFrame:
    e = events[events.level.isin(["ERROR", "CRITICAL"]) & events.instance_id.notna() & (events.source != "normal1")]
    rows = []
    for (source, vm), g in e.groupby(["source", "instance_id"]):
        rows.append(_row(len(rows) + 1, "ref_error_lines", source, g.ts.min(), vm, 1.0, g.line_no.head(5)))
    return pd.DataFrame(rows)
