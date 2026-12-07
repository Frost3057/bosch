# LogPulse – Predictive Incident Intelligence

Multi-agent system that parses logs, detects anomalies, and (Day 2) correlates, predicts and recommends.
Read [CONTEXT.md](CONTEXT.md) first: it holds the plan, ownership and data contract.

## Setup

Python 3.11.

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Put the raw OpenStack files under `data/raw/` (never commit them):
`openstack_normal1.log`, `openstack_normal2.log`, `openstack_abnormal.log`, `anomaly_labels.txt`.

## Run

```bash
python -m tests.make_fixtures                             # fake anomalies fixture for D and E
python graph.py --input data/raw --out data/processed     # Parser -> Anomaly
python -m eval.score --anomalies data/processed/anomalies.parquet
streamlit run app/dashboard.py
docker compose up                                         # everything
```

To export readable previews of each stage from an existing run, use
`python inspect_pipeline.py`. Open `data/day1-walkthrough/00-start-here.txt`
for the file index. Add `--anomaly-id a0000001` to trace one alert through
its parsed fields and raw evidence.

To try a custom input, copy or edit `examples/custom-openstack.txt` or
pass the path to your own OpenStack log:

```bash
.venv/bin/python parse_log.py examples/custom-openstack.txt --walkthrough
```

This writes parser outputs and a walkthrough under `data/custom-parsed/`.
Use `--out data/my-run` to give each input its own output directory.

## Day 1 behavior and limits

The parser emits events, final Drain templates and per-source VM sessions. Drain is trained on normal1 and frozen before matching held-out logs; unmatched templates are mined separately by source. The similarity threshold of 0.7 was chosen by inspecting a 10,000-record normal1 sample, where it preserved more distinct lifecycle messages than 0.4. Line numbers count physical lines across normal1, normal2 and abnormal in that order; a multiline record points to its first line. The dashboard can show the original record when the same raw files are available under `data/raw/`.

The detectors use previous windows within each source for rolling scores, identify templates absent from normal1, and fit an Isolation Forest only on normal1 sessions. Window alerts are suppressed for five minutes per service and source. The instance scorecard counts only instance-scoped alerts; it does not infer VM attribution from service-wide alerts. Instance scores use the complete session. The timeline places them at the session’s last recorded event and the scorecard measures retrospective detection. A missing labels file is an error, not a zero-recall score. The Isolation Forest requires at least two normal1 sessions. Thresholds are starting values and require validation on normal data.

The raw dataset is not included in the repository. You can download the OpenStack archive linked from [Loghub](https://github.com/logpai/loghub) and extract its four files to `data/raw/`. Results depend on the dataset and should be checked with the scorecard; a low false-alarm rate alone does not establish detection of failures. Docker Compose runs the pipeline first and requires all four input files before starting the dashboard. The dashboard can also run separately using the synthetic anomaly fixture.

# bosch
