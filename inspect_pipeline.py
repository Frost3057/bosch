"""Export a readable walkthrough from existing Day 1 Parquet outputs."""
import argparse
import json
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from eval.score import load_labels, score
from store.evidence import get_lines, get_raw_lines, get_raw_records


DEFAULT_RESULTS = Path("data/processed")
STAGES = (
    ("events", "02-parsed-events.txt", "Extracted fields and template IDs for each log record."),
    ("templates", "03-templates.txt", "Drain message patterns, ordered as stored."),
    ("instances", "04-vm-sessions.txt", "Session features used by Isolation Forest."),
    ("windows", "05-service-windows.txt", "Per-minute counts and latency percentiles."),
    ("anomalies", "06-anomalies.txt", "Alerts with detector scores, severity and evidence line numbers."),
    ("incidents", "08-incidents.txt", "Correlated incidents with root-cause service and evidence lines."),
    ("predictions", "09-predictions.txt", "15-minute failure risk predictions from rolling 30-minute windows."),
    ("advisories", "10-advisories.txt", "Evidence-grounded incident summaries and playbook recommendations."),
)


def snapshot(path, limit):
    with pq.ParquetFile(path) as parquet:
        batch = next(parquet.iter_batches(batch_size=limit), None)
        return batch.to_pandas() if batch is not None else pd.DataFrame(), parquet.metadata.num_rows


def write_table(path, table):
    body = table.to_string(index=False, max_colwidth=None) if len(table) else "No rows."
    path.write_text(body + "\n", encoding="utf-8")


def export(results, out, limit, raw_dir, raw_log, anomaly_id):
    events_path = results / "events.parquet"
    if not events_path.is_file():
        raise ValueError(f"Missing {events_path}. Run the parser or graph first.")

    anomalies_path = results / "anomalies.parquet"
    anomalies = pd.read_parquet(anomalies_path) if anomalies_path.is_file() else None
    if anomaly_id:
        if anomalies is None or not anomalies.anomaly_id.eq(anomaly_id).any():
            raise ValueError(f"Anomaly ID not found in {anomalies_path}: {anomaly_id}")
        selected = anomalies[anomalies.anomaly_id.eq(anomaly_id)]
    else:
        selected = anomalies.head(limit) if anomalies is not None else None
    evidence_ids = set()
    if selected is not None:
        evidence_ids = {int(line) for lines in selected.evidence_line_nos for line in lines}
    evidence = get_lines(str(events_path), sorted(evidence_ids))
    events, _ = snapshot(events_path, limit)
    line_nos = sorted(set(events.get("line_no", [])) | evidence_ids)
    if raw_log is not None:
        raw = get_raw_records([raw_log], line_nos)
    elif raw_dir is not None:
        raw = get_raw_lines(str(raw_dir), line_nos)
    else:
        raw = {}

    out.mkdir(parents=True, exist_ok=True)
    index = [
        "LogPulse Day 1 walkthrough",
        f"Results: {results.resolve()}",
        f"Preview limit: {limit} rows per stage. Evidence includes every cited record for the shown alerts.",
        "Match raw records to parsed events using line_no and events to templates using template_id.",
        "The tables are separate previews. Use the evidence file to trace a specific alert.",
        "",
    ]
    raw_sample = [f"Line {line}: {raw.get(line, '[raw record unavailable]')}" for line in events.get("line_no", [])]
    (out / "01-raw-records.txt").write_text("\n\n".join(raw_sample) + "\n", encoding="utf-8")
    index.append("01-raw-records.txt — Original records for the parsed event preview.")
    for name, filename, description in STAGES:
        path = results / f"{name}.parquet"
        if path.is_file():
            sample, total = (selected, len(anomalies)) if name == "anomalies" else snapshot(path, limit)
            write_table(out / filename, sample)
            index.append(f"{filename} — {description} Showing {len(sample)} of {total} rows.")
        else:
            (out / filename).write_text(f"{path.name} is unavailable in this run.\n", encoding="utf-8")
            index.append(f"{filename} — Stage unavailable in this run.")

    with (out / "07-alert-evidence.txt").open("w", encoding="utf-8") as report:
        if selected is None or selected.empty:
            report.write("No alerts available.\n")
        else:
            for alert in selected.itertuples():
                report.write(f"{alert.anomaly_id} | {alert.detector} | {alert.source} | {alert.ts} | score {alert.score:.3f}\n")
                if not evidence.empty:
                    rows = evidence[evidence.line_no.isin(alert.evidence_line_nos)]
                    report.write(rows.to_string(index=False) + "\n")
                for line in alert.evidence_line_nos:
                    report.write(f"Line {line}: {raw.get(line, '[raw record unavailable]')}\n")
                report.write("\n")
    index.append("07-alert-evidence.txt — Alert IDs, parsed evidence rows, and original log lines.")

    labels = raw_dir / "anomaly_labels.txt" if raw_dir else None
    if anomalies is not None and labels is not None and labels.is_file():
        instances_path = results / "instances.parquet"
        instances = pd.read_parquet(instances_path) if instances_path.is_file() else None
        scorecard = score(anomalies, load_labels(str(labels)), instances)
    else:
        scorecard = {"status": "Scorecard unavailable. This export needs alerts and the matching labels file."}
    (out / "08-scorecard.json").write_text(json.dumps(scorecard, indent=2) + "\n", encoding="utf-8")
    index.append("08-scorecard.json — Evaluation over all alerts when labels are available.")
    if not raw:
        index.append("Raw records are unavailable. Supply the original input with --raw-dir or --raw-log.")
    (out / "00-start-here.txt").write_text("\n".join(index) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS, help="Directory with the Parquet outputs")
    parser.add_argument("--out", type=Path, default=Path("data/day1-walkthrough"), help="Walkthrough output directory")
    parser.add_argument("--rows", type=int, default=20, help="Maximum preview rows per stage (default: 20)")
    parser.add_argument("--anomaly-id", help="Trace this alert instead of the first alerts")
    raw = parser.add_mutually_exclusive_group()
    raw.add_argument("--raw-dir", type=Path, help="Original OpenStack dataset directory")
    raw.add_argument("--raw-log", type=Path, help="Original file passed to parse_log.py")
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows must be at least 1")
    if args.raw_log is not None and not args.raw_log.is_file():
        parser.error(f"log file does not exist: {args.raw_log}")
    raw_dir = args.raw_dir
    if args.raw_log is None and raw_dir is None and args.results == DEFAULT_RESULTS:
        raw_dir = Path("data/raw")
    try:
        export(args.results, args.out, args.rows, raw_dir, args.raw_log, args.anomaly_id)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Export failed: {exc}\n")
    print(f"Open {args.out / '00-start-here.txt'}")


if __name__ == "__main__":
    main()
