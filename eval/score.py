"""Scorecard (owner: E): per-instance precision/recall on abnormal, false alarms on normal2.

    python -m eval.score --anomalies data/processed/anomalies.parquet --labels data/raw/anomaly_labels.txt
"""
import argparse
import re
from pathlib import Path

import pandas as pd

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def load_labels(path: str) -> set[str]:
    """IDs of failed VM instances (one UUID per line; other text ignored)."""
    return set(UUID.findall(Path(path).read_text()))


def score(anomalies: pd.DataFrame, failed: set[str], instances: pd.DataFrame | None = None) -> dict:
    inst = anomalies[anomalies["scope"] == "instance"]
    flagged = set(inst.loc[inst["source"] == "abnormal", "instance_id"].dropna())
    tp = len(flagged & failed)
    result = {
        "flagged_abnormal": len(flagged),
        "failed_instances": len(failed),
        "true_positives": tp,
        "precision": tp / len(flagged) if flagged else 0.0,
        "recall": tp / len(failed) if failed else 0.0,
        "false_alarms_normal2": int((anomalies["source"] == "normal2").sum()),
        "missed": sorted(failed - flagged),
        "normal2_instance_alerts": int(inst.loc[inst["source"] == "normal2", "instance_id"].nunique()),
        "normal2_window_alerts": int(((anomalies["source"] == "normal2") & (anomalies["scope"] == "window")).sum()),
    }
    if instances is not None:
        normal2 = instances.loc[instances.source.eq("normal2"), "instance_id"].nunique()
        observed = set(instances.loc[instances.source.eq("abnormal"), "instance_id"].dropna())
        result["normal2_instances"] = normal2
        result["normal2_instance_alert_rate"] = result["normal2_instance_alerts"] / normal2 if normal2 else None
        result["labeled_instances_without_session"] = sorted(failed - observed)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--anomalies", default="data/processed/anomalies.parquet")
    ap.add_argument("--labels", default="data/raw/anomaly_labels.txt")
    ap.add_argument("--instances", help="Session parquet (defaults to instances.parquet beside anomalies)")
    args = ap.parse_args()
    failed = load_labels(args.labels)
    instances_path = Path(args.instances) if args.instances else Path(args.anomalies).with_name("instances.parquet")
    instances = pd.read_parquet(instances_path) if instances_path.exists() else None
    for k, v in score(pd.read_parquet(args.anomalies), failed, instances).items():
        print(f"{k:>22}: {v}")


if __name__ == "__main__":
    main()
