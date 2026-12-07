"""Generate the fake tests/fixtures/sample_anomalies.parquet (C -> D, E, hour 1).

    python -m tests.make_fixtures
"""
import uuid
from pathlib import Path

import numpy as np
import pandas as pd

import schemas

OUT = Path(__file__).parent / "fixtures"


def fake_anomalies(n: int = 40, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2017-05-16 00:00:00")
    rows = []
    for i in range(n):
        scope = rng.choice(["window", "instance"])
        rows.append({
            "anomaly_id": f"a{i:04d}",
            "scope": scope,
            "detector": rng.choice(["zscore", "latency", "new_template"]) if scope == "window" else "iforest",
            "source": rng.choice(["normal2", "abnormal"], p=[0.3, 0.7]),
            "ts": start + pd.Timedelta(minutes=int(rng.integers(0, 600))),
            "service": rng.choice(["nova-api", "nova-compute", "nova-scheduler"]) if scope == "window" else None,
            "instance_id": str(uuid.UUID(int=int(rng.integers(0, 2**63)))) if scope == "instance" else None,
            "score": float(rng.uniform(3, 12)),
            "severity": rng.choice(["high", "medium", "low"]),
            "top_templates": [int(x) for x in rng.choice(50, 3, replace=False)],
            "evidence_line_nos": sorted(int(x) for x in rng.choice(10_000, 4, replace=False)),
        })
    return pd.DataFrame(rows)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "sample_anomalies.parquet"
    schemas.write(fake_anomalies(), "anomalies", path)
    print(f"wrote {path}")
