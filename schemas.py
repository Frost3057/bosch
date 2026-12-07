"""LogPulse data contract (CONTEXT.md section 7).

Everyone codes against these columns. A change needs a PR that all five see.
"""
import pandas as pd
import pyarrow as pa

EVENTS = pa.schema([
    ("line_no", pa.int64()),
    ("source", pa.string()),            # normal1 / normal2 / abnormal
    ("log_file", pa.string()),
    ("ts", pa.timestamp("ms")),
    ("service", pa.string()),           # nova-api / nova-compute / nova-scheduler
    ("pid", pa.int64()),
    ("level", pa.string()),
    ("component", pa.string()),
    ("request_id", pa.string()),        # nullable
    ("instance_id", pa.string()),       # nullable
    ("template_id", pa.int64()),
    ("params", pa.list_(pa.string())),
    ("tag", pa.string()),               # error / warning / info
    ("lifecycle", pa.string()),         # nullable: create / claim / spawn / delete
    ("http_method", pa.string()),
    ("http_path", pa.string()),         # IDs masked
    ("http_status", pa.int64()),        # nullable
    ("resp_time", pa.float64()),        # seconds, nullable
    ("is_failed_instance", pa.bool_()),
])

TEMPLATES = pa.schema([
    ("template_id", pa.int64()),
    ("template", pa.string()),
    ("tag", pa.string()),
    ("lifecycle", pa.string()),
    ("count", pa.int64()),
    ("first_seen", pa.timestamp("ms")),
])

INSTANCES = pa.schema([
    ("instance_id", pa.string()),
    ("source", pa.string()),
    ("first_ts", pa.timestamp("ms")),
    ("last_ts", pa.timestamp("ms")),
    ("duration_s", pa.float64()),
    ("n_events", pa.int64()),
    ("n_errors", pa.int64()),
    ("has_create", pa.bool_()),
    ("has_spawn", pa.bool_()),
    ("has_delete", pa.bool_()),
    ("template_counts", pa.map_(pa.int64(), pa.int64())),
    ("is_failed_instance", pa.bool_()),
])

WINDOWS = pa.schema([
    ("win", pa.timestamp("ms")),
    ("service", pa.string()),
    ("source", pa.string()),
    ("n_events", pa.int64()),
    ("n_errors", pa.int64()),
    ("n_4xx", pa.int64()),
    ("n_5xx", pa.int64()),
    ("p50_resp", pa.float64()),
    ("p95_resp", pa.float64()),
    ("n_new_templates", pa.int64()),
])

ANOMALIES = pa.schema([
    ("anomaly_id", pa.string()),
    ("scope", pa.string()),             # window / instance
    ("detector", pa.string()),          # zscore / latency / new_template / iforest
    ("source", pa.string()),
    ("ts", pa.timestamp("ms")),
    ("service", pa.string()),           # nullable
    ("instance_id", pa.string()),       # nullable
    ("score", pa.float64()),
    ("severity", pa.string()),          # high / medium / low
    ("top_templates", pa.list_(pa.int64())),
    ("evidence_line_nos", pa.list_(pa.int64())),
])

INCIDENTS = pa.schema([
    ("incident_id", pa.string()),
    ("source", pa.string()),
    ("start_ts", pa.timestamp("ms")),
    ("end_ts", pa.timestamp("ms")),
    ("root_cause_service", pa.string()),  # nullable
    ("affected_services", pa.list_(pa.string())),
    ("instance_ids", pa.list_(pa.string())),
    ("anomaly_ids", pa.list_(pa.string())),
    ("severity", pa.string()),            # high / medium / low
    ("max_score", pa.float64()),
    ("evidence_line_nos", pa.list_(pa.int64())),
])

PREDICTIONS = pa.schema([
    ("prediction_id", pa.string()),
    ("source", pa.string()),
    ("ts", pa.timestamp("ms")),
    ("service", pa.string()),
    ("risk_level", pa.string()),          # high / medium / low
    ("risk_score", pa.float64()),         # 0.0 to 1.0
    ("horizon_min", pa.int64()),          # lookahead window (e.g. 15)
    ("top_features", pa.list_(pa.string())),
    ("evidence_line_nos", pa.list_(pa.int64())),
])

ADVISORIES = pa.schema([
    ("incident_id", pa.string()),
    ("source", pa.string()),
    ("severity", pa.string()),
    ("root_cause_service", pa.string()),  # nullable
    ("summary", pa.string()),
    ("recommended_actions", pa.list_(pa.string())),
    ("cited_line_nos", pa.list_(pa.int64())),
    ("grounded", pa.bool_()),
])

SCHEMAS = {
    "events": EVENTS,
    "templates": TEMPLATES,
    "instances": INSTANCES,
    "windows": WINDOWS,
    "anomalies": ANOMALIES,
    "incidents": INCIDENTS,
    "predictions": PREDICTIONS,
    "advisories": ADVISORIES,
}


def empty_frame(name: str) -> pd.DataFrame:
    """An empty DataFrame with the right columns, for stubs and tests."""
    return SCHEMAS[name].empty_table().to_pandas()


def check_columns(df: pd.DataFrame, name: str) -> None:
    """Raise if df's columns don't match the contract exactly (order ignored)."""
    expected = set(SCHEMAS[name].names)
    got = set(df.columns)
    if expected != got:
        raise ValueError(
            f"{name}: missing {sorted(expected - got)}, unexpected {sorted(got - expected)}"
        )


def write(df: pd.DataFrame, name: str, path) -> None:
    """Validate and write a table as Parquet using the contract schema."""
    check_columns(df, name)
    schema = SCHEMAS[name]
    table = pa.Table.from_pandas(df[schema.names], schema=schema, preserve_index=False)
    import pyarrow.parquet as pq
    pq.write_table(table, path)
