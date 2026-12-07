"""Predictor agent: 15-minute failure risk forecasting from rolling 30-minute window features."""
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

import schemas

_FEATURE_COLS = [
    "n_events",
    "n_errors",
    "n_4xx",
    "n_5xx",
    "p95_resp",
    "n_new_templates",
    "error_rate",
    "roll_errors_30m",
    "roll_5xx_30m",
    "roll_new_30m",
    "roll_p95_max_30m",
]


def _build_features(windows: pd.DataFrame) -> pd.DataFrame:
    """Compute rolling 30-minute window features per (source, service)."""
    if windows.empty:
        return pd.DataFrame(columns=["source", "service", "win"] + _FEATURE_COLS)

    frames: list[pd.DataFrame] = []
    for (source, service), grp in windows.groupby(["source", "service"], sort=True):
        g = grp.sort_values("win").copy()
        g["p95_resp"] = g["p95_resp"].fillna(0.0)
        g["error_rate"] = g["n_errors"] / g["n_events"].clip(lower=1)
        g = g.set_index("win")
        g["roll_errors_30m"] = g["n_errors"].rolling("30min", min_periods=1).sum()
        g["roll_5xx_30m"] = g["n_5xx"].rolling("30min", min_periods=1).sum()
        g["roll_new_30m"] = g["n_new_templates"].rolling("30min", min_periods=1).sum()
        g["roll_p95_max_30m"] = g["p95_resp"].rolling("30min", min_periods=1).max()
        g["source"] = source
        g["service"] = service
        frames.append(g.reset_index())

    return pd.concat(frames, ignore_index=True)


def _future_failure_targets(feat_df: pd.DataFrame, events: pd.DataFrame, horizon_min: int) -> np.ndarray:
    """Label each window 1 if a failed-instance event occurs in (win, win + horizon_min]."""
    if events.empty or "is_failed_instance" not in events.columns:
        return np.zeros(len(feat_df), dtype=int)

    failed_ev = events[events["is_failed_instance"].fillna(False)]
    if failed_ev.empty:
        return np.zeros(len(feat_df), dtype=int)

    horizon = pd.Timedelta(minutes=horizon_min)
    by_key = {
        (src, svc): grp["ts"].sort_values().to_numpy()
        for (src, svc), grp in failed_ev.groupby(["source", "service"])
    }
    targets = np.zeros(len(feat_df), dtype=int)
    for idx, row in enumerate(feat_df.itertuples()):
        arr = by_key.get((row.source, row.service))
        if arr is None or len(arr) == 0:
            continue
        start = np.datetime64(row.win)
        end = np.datetime64(row.win + horizon)
        pos = np.searchsorted(arr, start, side="right")
        if pos < len(arr) and arr[pos] <= end:
            targets[idx] = 1
    return targets


def _risk_level(score: float) -> str:
    if score >= 0.7:
        return "high"
    if score >= 0.4:
        return "medium"
    return "low"


def _evidence_for_window(events: pd.DataFrame, source: str, service: str, ts: pd.Timestamp, limit: int = 5) -> list[int]:
    if events.empty:
        return []
    sub = events[
        (events["source"] == source)
        & (events["service"] == service)
        & (events["ts"] >= ts - pd.Timedelta(minutes=30))
        & (events["ts"] <= ts)
    ]
    if sub.empty:
        return []
    priority = sub["tag"].map({"error": 3, "warning": 2, "info": 1}).fillna(1)
    ranked = sub.assign(_p=priority).sort_values(["_p", "line_no"], ascending=[False, True])
    return ranked["line_no"].head(limit).astype(int).tolist()


def predict(
    windows: pd.DataFrame,
    events: pd.DataFrame,
    horizon_min: int = 15,
    min_score: float = 0.4,
) -> pd.DataFrame:
    """Score each window for near-term failure risk using only normal1 for fitting."""
    if windows.empty:
        return schemas.empty_frame("predictions")

    feat_df = _build_features(windows)
    x = feat_df[_FEATURE_COLS].fillna(0.0).to_numpy(dtype=float)
    train_mask = feat_df["source"].eq("normal1").to_numpy()
    if not train_mask.any():
        train_mask = np.ones(len(feat_df), dtype=bool)

    scaler = StandardScaler()
    x_train = scaler.fit_transform(x[train_mask])
    x_all = scaler.transform(x)

    y_train = _future_failure_targets(feat_df[train_mask], events, horizon_min)
    if len(np.unique(y_train)) >= 2:
        clf = LogisticRegression(random_state=0, class_weight="balanced", max_iter=500)
        clf.fit(x_train, y_train)
        probs = clf.predict_proba(x_all)[:, 1]
        weights = np.abs(clf.coef_[0])
        contribs = np.abs(x_all) * weights
    else:
        # Calibrated baseline deviation when normal1 has no labeled failures.
        pos_z = np.maximum(x_all, 0.0)
        # Weight error/5xx/latency/new_template signals higher than raw volume.
        weights = np.array([0.3, 1.2, 0.6, 1.4, 1.0, 1.2, 1.3, 1.1, 1.2, 1.0, 0.9])
        raw = (pos_z * weights).sum(axis=1) / weights.sum()
        # Sigmoid centered at z=1.5 so normal baseline stays < 0.4 and spikes >= 0.4..0.99
        probs = 1.0 / (1.0 + np.exp(-(raw - 1.5) * 1.5))
        contribs = pos_z * weights

    rows: list[dict] = []
    for idx, row in enumerate(feat_df.itertuples()):
        if row.source == "normal1":
            continue
        score = float(probs[idx])
        if score < min_score:
            continue
        ev_lines = _evidence_for_window(events, row.source, row.service, row.win)
        if not ev_lines:
            continue
        top_idx = np.argsort(contribs[idx])[::-1][:3]
        top_features = [_FEATURE_COLS[i] for i in top_idx if contribs[idx][i] > 0] or [_FEATURE_COLS[int(top_idx[0])]]
        rows.append({
            "prediction_id": f"pred{len(rows) + 1:05d}",
            "source": row.source,
            "ts": row.win,
            "service": row.service,
            "risk_level": _risk_level(score),
            "risk_score": round(score, 4),
            "horizon_min": int(horizon_min),
            "top_features": top_features,
            "evidence_line_nos": ev_lines,
        })

    return pd.DataFrame(rows, columns=schemas.PREDICTIONS.names)


def run(state: dict) -> dict:
    """LangGraph node: predict failure risk from windows and events."""
    windows = pd.read_parquet(state["windows_path"])
    events = pd.read_parquet(state["events_path"])
    predictions = predict(windows, events)
    out = Path(state["out_dir"])
    path = out / "predictions.parquet"
    schemas.write(predictions, "predictions", path)
    return {
        "predictions_path": str(path),
        "log": state.get("log", []) + [f"predictor: {len(predictions)} elevated-risk windows"],
    }
