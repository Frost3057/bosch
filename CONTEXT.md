# LogPulse – Team Context

> One shared context file for the whole team. Put it at the repo root as `CONTEXT.md`.
> Give it to any AI coding assistant (Claude, Copilot, Cursor) before asking it to write code for this project.
> If you change a decision, update this file in the same PR.

---

## 1. The problem (Bosch hackathon brief)

**LogPulse – Predictive Incident Intelligence.** Build an AI-agent system that analyses historical application and infrastructure logs to:

1. Understand logs
2. Detect anomalies
3. Correlate events
4. Predict failures
5. Recommend actions

**Expected deliverables:** a working prototype (web or Docker), a multi-agent implementation (at least 3–5 agents), a dashboard or UI showing events, predictions and risks, prediction results with explanations (why and what next), and a presentation of at most 5 minutes.

**Out of scope:** building a full monitoring platform (Dynatrace, Grafana integration), live integration with production systems, complex infrastructure (Kubernetes, multi-cluster), anything that affects other teams or shared infrastructure.

**Stretch goals (optional):** root cause analysis with an evidence graph, time-to-failure forecasting, natural-language queries, an interactive service-health dashboard, LLM/agent frameworks (LangGraph, CrewAI).

### How we win

Most teams will build detection and call it prediction. We do three things differently:

- **Real early warning with lead time:** "given the last 30 minutes, will a failure happen in the next 15?", and we report how many minutes early we caught each failure.
- **Evidence for every claim:** every anomaly, risk score and recommendation links to the exact log lines behind it.
- **One honest scorecard:** precision, recall, false alarms and lead time, measured against the dataset labels. We include the failures we missed.

---

## 2. Scope by day

| Day | Dataset | Agents built | Goal |
| --- | --- | --- | --- |
| **Day 1 (now)** | OpenStack only | 1. Parser, 2. Anomaly | Raw logs in → anomalies with evidence out, scored against labels |
| Day 2 (later) | HDFS + BGL + OpenStack | 3. Correlation, 4. Predictor, 5. Advisor (LLM) | Correlate, predict, recommend, end-to-end demo |

**Rule for Day 1 code:** keep it dataset-agnostic where it's cheap (formats in a dictionary keyed by dataset), so HDFS and BGL plug in on Day 2 without rewrites.

---

## 3. Team and ownership

| Person | Role | Owns (folder) | Day 1 agent |
| --- | --- | --- | --- |
| A | Data lead | `agents/parser/` | Parser |
| B | ML lead | `agents/anomaly/` | Anomaly |
| C | Agent lead + integrator | `schemas.py`, `graph.py`, `state.py`, `store/`, repo setup | Wires the graph |
| D | Product lead | `app/`, `Dockerfile`, `docker-compose.yml`, slides | Dashboard |
| E | Evaluation lead | `eval/`, labels | Scorecard |

Write the real names next to the letters:

- A =
- B =
- C =
- D =
- E =

---

## 4. Architecture

```
Raw logs ──► [1 Parser] ──► [2 Anomaly] ──► [3 Correlation] ──► [4 Predictor] ──► [5 Advisor (LLM)] ──► Dashboard
                 │               │                 │                                     ▲
                 └───────────────┴─────────────────┴──► Data + evidence store ───────────┘
                                                        (Parquet + DuckDB)       Playbook ─┘
Day 1 = agents 1 and 2 only.
```

- Agents 1–4 are deterministic code and ML: repeatable and measurable.
- Only agent 5 calls an LLM, and it answers only from stored evidence. The LLM never reads raw logs.
- LangGraph runs the agents in order with a shared state.

### Tech stack

| Layer | Tool |
| --- | --- |
| Language | Python 3.11 (everyone on the same version) |
| Parsing | Drain3 |
| Storage and queries | pandas, Parquet, DuckDB |
| Anomaly detection | Rolling median + MAD, scikit-learn Isolation Forest |
| Prediction (Day 2) | LightGBM, time-based split |
| Orchestration | LangGraph |
| LLM (Day 2) | Whichever API the organisers allow |
| Dashboard | Streamlit + Plotly |
| Packaging | Docker Compose |

---

## 5. OpenStack dataset (Day 1)

The public Loghub release has these files. Check them against the copy the organisers give us.

| File | Holds | We use it to |
| --- | --- | --- |
| `openstack_normal1.log` | Normal operation | Learn the baseline, train detectors |
| `openstack_normal2.log` | Normal operation | Measure false alarms (held out) |
| `openstack_abnormal.log` | Period with injected failures | Test: did we catch them? |
| `anomaly_labels.txt` | IDs of the VM instances that failed | Ground truth, **per instance** |

**Line format:** `<Logrecord> <Date> <Time> <Pid> <Level> <Component> [<ADDR>] <Content>`

Example (shortened):

```
nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO nova.osapi_compute.wsgi.server [req-... ...] 10.11.10.1 "GET /v2/.../servers/detail HTTP/1.1" status: 200 len: 1893 time: 0.2477829
```

**Values to extract from the message:**

| Field | Regex |
| --- | --- |
| `instance_id` | `\[instance: ([0-9a-f-]{36})\]` |
| `request_id` | `req-[0-9a-f-]{36}` |
| `http_status` | `status: (\d{3})` |
| `resp_time` (seconds) | `time: ([\d.]+)` |
| `http_method`, `http_path` | from the quoted request; mask IDs in the path |

**Service** = start of the log file name: `nova-api`, `nova-compute`, `nova-scheduler`.

**Labels are per VM instance, not per line.** The main Day 1 score is per instance.

**Data handling:** raw logs and full Parquet files are **never committed**. They go in the shared drive folder: `<add link here>`. Put them locally under `data/raw/`.

---

## 6. Agent specs (Day 1)

### Agent 1 – Parser (owner: A)

**Input:** raw OpenStack log files. **Output:** `events.parquet`, `templates.parquet`, `instances.parquet`.

1. Split the header with a regex built from the format string (one named group per field). Lines that don't match (stack traces) are appended to the previous line's content.
2. Parse the timestamp; set `service` from the log file name.
3. Extract the fields in section 5.
4. Mine templates with Drain3. **Mask before mining**: UUIDs, request IDs, IPs, hex, numbers. Use `sim_th = 0.7`, `depth = 4`, selected after reviewing a 10k-record normal1 sample: this separates several lifecycle messages that merged at 0.4. Fit the baseline only on normal1; match held-out records against the frozen baseline and mine unmatched records independently per source.
5. Templates can change while Drain merges clusters, so store only `template_id` per line during the pass. Write the final template text per ID after the full pass.
6. Tag templates: `error` / `warning` / `info` from level + keywords (`exception`, `fail`, `timeout`, `refused`, `fatal`). Also mark VM lifecycle events (create, claim, spawn, delete).
7. Join labels (`is_failed_instance`) and the `source` column (`normal1`, `normal2`, `abnormal`).
8. Build the per-instance session table for the Anomaly agent.

Header regex builder:

```python
import re

FORMATS = {
    "OpenStack": "<Logrecord> <Date> <Time> <Pid> <Level> <Component> [<ADDR>] <Content>",
    "HDFS": "<Date> <Time> <Pid> <Level> <Component>: <Content>",              # Day 2
    "BGL": "<Label> <Timestamp> <Date> <Node> <Time> <NodeRepeat> <Type> <Component> <Level> <Content>",  # Day 2
}

def header_regex(fmt):
    rx = ""
    for part in re.split(r"(<[^<>]+>)", fmt):
        if part.startswith("<"):
            rx += f"(?P<{part[1:-1]}>.*?)"
        else:
            rx += re.sub(r" +", r"\\s+", re.escape(part))
    return re.compile("^" + rx + "$")
```

Drain3 masking config (`agents/parser/drain3.ini`):

```ini
[MASKING]
masking = [
  {"regex_pattern": "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "mask_with": "UUID"},
  {"regex_pattern": "req-[0-9a-f-]{36}", "mask_with": "REQ"},
  {"regex_pattern": "\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}(:\\d+)?", "mask_with": "IP"},
  {"regex_pattern": "0x[0-9a-fA-F]+", "mask_with": "HEX"},
  {"regex_pattern": "(?<![A-Za-z])-?\\d+(\\.\\d+)?", "mask_with": "NUM"}
]

[DRAIN]
sim_th = 0.7
depth = 4
```

**Done when:** all three files parse; a hand check of 50 random lines shows correct templates and fields.

### Agent 2 – Anomaly (owner: B)

**Input:** `events.parquet`, `templates.parquet`, `instances.parquet`. **Output:** `windows.parquet`, `anomalies.parquet`.

Two views of the parsed data:

- **Time windows (1 minute × service):** event count, error count, 4xx and 5xx counts, p50 and p95 response time, count of templates seen for the first time.
- **Instance sessions (one row per VM):** count of each template, lifecycle duration (first to last event), whether the usual lifecycle events are present.

| Detector | Reads | Catches |
| --- | --- | --- |
| Robust z-score per service: (x − rolling median) / (1.4826 × MAD), previous 60 windows | counts, errors, 5xx | Error spikes, volume drops |
| Latency detector | p95 response time | Slowdowns |
| New / rare template | `first_seen`, template counts | Messages not seen in normal data |
| Isolation Forest (trained on `normal1` instances) | instance session vectors (log1p scaled) | VMs behaving unlike normal VMs |

```python
import numpy as np

def robust_z(s, n=60):
    past = s.shift(1).rolling(n, min_periods=10)
    med = past.median()
    mad = past.apply(lambda x: np.median(np.abs(x - np.median(x))), raw=True)
    return (s - med) / (1.4826 * mad + 1)
```

**Normal spike vs real anomaly:**

- Require 2 consecutive windows above the threshold (start at z > 4; E tunes it).
- Weight error-tagged templates higher than info templates.
- Suppress repeat alerts for the same service within 5 minutes.

**Evidence:** Every anomaly stores the detector, score, up to three evidence templates, and up to five sample `line_no`s. Include at least three distinct records when available. Sparse windows and sessions can have fewer.

**Train / tune / test split:** train and tune on `normal1`, measure false alarms on `normal2`, test on `abnormal`. Never tune on `abnormal`.

**Done when:** at least 3 detector types work, and every anomaly links to its log lines.

---

## 7. Data contract (`schemas.py`)

Everyone codes against these columns. A change needs a PR that all five see.

**`events.parquet`** – one row per log line

| Column | Type | Notes |
| --- | --- | --- |
| `line_no` | int64 | Unique across all files; used for evidence lookup |
| `source` | str | `normal1` / `normal2` / `abnormal` |
| `log_file` | str | Original log record field |
| `ts` | timestamp | |
| `service` | str | `nova-api` / `nova-compute` / `nova-scheduler` |
| `pid` | int | |
| `level` | str | INFO / WARNING / ERROR … |
| `component` | str | |
| `request_id` | str, nullable | |
| `instance_id` | str, nullable | |
| `template_id` | int | |
| `params` | list[str] | Variable parts of the message |
| `tag` | str | `error` / `warning` / `info` |
| `lifecycle` | str, nullable | `create` / `claim` / `spawn` / `delete` |
| `http_method` | str, nullable | |
| `http_path` | str, nullable | IDs masked |
| `http_status` | int, nullable | |
| `resp_time` | float, nullable | Seconds |
| `is_failed_instance` | bool | From labels; false when there is no instance |

**`templates.parquet`**: `template_id`, `template`, `tag`, `lifecycle`, `count`, `first_seen`

**`instances.parquet`**: `instance_id`, `source`, `first_ts`, `last_ts`, `duration_s`, `n_events`, `n_errors`, `has_create`, `has_spawn`, `has_delete`, `template_counts` (map template_id → count), `is_failed_instance`

**`windows.parquet`**: `win`, `service`, `source`, `n_events`, `n_errors`, `n_4xx`, `n_5xx`, `p50_resp`, `p95_resp`, `n_new_templates`

**`anomalies.parquet`**

| Column | Type | Notes |
| --- | --- | --- |
| `anomaly_id` | str | |
| `scope` | str | `window` or `instance` |
| `detector` | str | `zscore` / `latency` / `new_template` / `iforest` |
| `source` | str | |
| `ts` | timestamp | Window start, or the instance's last recorded event for retrospective scoring |
| `service` | str, nullable | |
| `instance_id` | str, nullable | |
| `score` | float | |
| `severity` | str | `high` / `medium` / `low` |
| `top_templates` | list[int] | |
| `evidence_line_nos` | list[int] | Up to 5 distinct lines, at least 3 when available |

---

## 8. Repo setup

```
logpulse/
  CONTEXT.md          this file
  README.md           how to run
  schemas.py          C (everyone reviews changes)
  state.py, graph.py  C
  store/              C   evidence lookup helpers
  agents/parser/      A
  agents/anomaly/     B
  app/                D   Streamlit dashboard
  eval/               E   labels, scoring
  notebooks/          everyone; prefix files with your letter (a_explore.ipynb)
  tests/fixtures/     small committed samples (< 5 MB)
  data/               gitignored: raw/, processed/
  Dockerfile, docker-compose.yml   D
  requirements.txt
  .env.example        API keys go in .env (gitignored)
  .github/CODEOWNERS  C
```

**`.gitignore` must include:** `data/`, `*.parquet` (except `tests/fixtures/`), `*.log`, `.env`, `__pycache__/`, `.ipynb_checkpoints/`

**`.github/CODEOWNERS`:**

```
/agents/parser/   @A-github-handle
/agents/anomaly/  @B-github-handle
/schemas.py /graph.py /state.py /store/  @C-github-handle
/app/ /Dockerfile /docker-compose.yml    @D-github-handle
/eval/            @E-github-handle
```

**Run commands:**

```bash
pip install -r requirements.txt
python graph.py --input data/raw --out data/processed     # runs Parser → Anomaly
python -m eval.score --anomalies data/processed/anomalies.parquet
streamlit run app/dashboard.py
docker compose up                                         # everything
```

**GitHub settings:**

- `main` protected: PRs only, 1 approval, no force push.
- Project board: Todo → In progress → Review → Done.
- Labels: `A-parser`, `B-anomaly`, `C-graph`, `D-dashboard`, `E-eval`.
- Milestones: `M1`, `M2`, `Day 1 checkpoint`.

---

## 9. Git workflow

```bash
git checkout main && git pull
git checkout -b a/parser-fields          # <your letter>/<short task name>
# work, commit small and often
git add -p
git commit -m "parser: extract status and response time"
git pull --rebase origin main            # pick up others' work before pushing
git push -u origin a/parser-fields
gh pr create --fill                      # add "Closes #<issue>" in the description
```

- One branch per issue; merge within 1–2 hours.
- Review PRs within 15 minutes.
- Commit prefix = area: `parser:`, `anomaly:`, `graph:`, `app:`, `eval:`, `docs:`.
- Never commit secrets, raw logs or large Parquet files.
- Code against `schemas.py` and the fixtures, not against someone's unfinished branch.

---

## 10. Hand-offs (Day 1)

| By hour | Hand-off | From → To |
| --- | --- | --- |
| 1 | `schemas.py` agreed in a 10-minute huddle | C → all |
| 1 | Fake `tests/fixtures/sample_anomalies.parquet` | C → D, E |
| 2 | `tests/fixtures/sample_events.parquet` (10k real parsed lines) | A → B, D, E |
| 3 | Graph runs end to end with stub agents | C → A, B |
| 6 | Full `events.parquet` | A → all |
| 6 | First real `anomalies.parquet` | B → C, D, E |
| 7 | First scores + hand-check results | E → B |
| 9 | `main` frozen, tagged `day1` | C → D (slides) |

---

## 11. Day 1 personal checklists

### A – Parser
- [ ] 0–1: load the 3 files; record line counts and time range in README
- [ ] 0–1: header regex; join non-matching lines onto the previous line
- [ ] 1–2: extract instance_id, request_id, http_status, resp_time, method, path
- [ ] by 2: push `sample_events.parquet` (10k lines)
- [ ] 2–3: Drain3 with masking; tune `sim_th`
- [ ] 4–6: full parse; template tagging; `templates.parquet`
- [ ] 4–6: hand-check 50 random lines
- [ ] 6–8: `instances.parquet` for B
- [ ] 9–10: fix gaps E reports

### B – Anomaly
- [ ] 0–1: notebook exploration: lines per service, levels, status codes, response times
- [ ] 1–3: window features in DuckDB on the sample
- [ ] 4–6: robust z-score detector
- [ ] 4–6: latency + new/rare template detectors
- [ ] 6–8: Isolation Forest on instances (train on `normal1`)
- [ ] 6–8: evidence on every anomaly
- [ ] 9–10: tune thresholds with E's scores

### C – Graph, store, integration
- [ ] 0–1: repo, branch protection, `.gitignore`, `requirements.txt`, CODEOWNERS
- [ ] 0–1: Project board + one issue per checklist item
- [ ] 1: schema huddle; merge `schemas.py`; generate fake anomalies fixture
- [ ] 1–3: LangGraph with two stub nodes; `python graph.py` runs on fixtures
- [ ] 1–3: evidence helper: get raw lines by `line_no`
- [ ] 4–6: swap stubs for real agents
- [ ] 6–8: findings report (optional LLM summary)
- [ ] 9–10: clean end-to-end run; tag `day1`

### D – Dashboard + slides
- [ ] 0–1: Streamlit + Docker skeleton on fixtures
- [ ] 1–3: overview: volume, errors, status codes, response time over time
- [ ] 4–6: template explorer: top, new, rare
- [ ] 6–8: anomaly timeline with click-to-evidence
- [ ] 8–9: switch to real output files
- [ ] 9–10: 3 checkpoint slides

### E – Evaluation
- [ ] 0–1: read labels; count failed instances; find their lines
- [ ] 1–3: per-instance label table; scoring script on the fake anomalies
- [ ] 4–6: precision + recall on `abnormal`; false alarms on `normal2`
- [ ] 6–8: hand-check the top 20 anomalies; send findings to B
- [ ] 9–10: final scorecard

### Milestones
- **Hour 3–4, M1:** all files parsed, templates reviewed, key events and metrics listed
- **Hour 8–9, M2:** anomalies with evidence, scored against labels
- **Hour 10–11:** Day 1 checkpoint

---

## 12. Day 1 checkpoint

Judges ask: *"Show us how you explored the logs, what key patterns you found, and what early signals indicate risk."*

1. **How we explored the logs:** files, services, time range, template count, what normal looks like.
2. **Patterns we found:** top templates, error and status-code trends, response-time behaviour.
3. **Early signals that indicate risk:** anomalies caught on failed instances, log lines as evidence, per-instance scorecard.

**Day 1 done means:**
- [ ] All three files parse into `events.parquet` with service, instance, status and response time
- [ ] Parser and Anomaly agents run as one LangGraph graph from one command
- [ ] At least 3 detector types working
- [ ] Every anomaly links to its source log lines
- [ ] Per-instance precision + recall on `abnormal`, false alarms on `normal2`
- [ ] Dashboard runs from `docker compose up`

---

## 13. Day 2 preview (not started)

- Add HDFS and BGL: new entries in `FORMATS`; HDFS labels are per block ID (`anomaly_label.csv`), BGL labels are the first field of each line (`-` = normal).
- Agent 3 Correlation: group anomalies into incidents; earliest abnormal service = likely root cause.
- Agent 4 Predictor: LightGBM, features from the last 30 min, label = failure in the next 15 min; High / Medium / Low risk with top features.
- Agent 5 Advisor (LLM): explains with cited log lines, recommends from a playbook, refuses when there is no evidence.
- Demo: replay a known failure live; risk rises before the failure; Advisor explains; final scorecard slide.

---

## 14. Rules for AI coding assistants

If you are an AI assistant helping on this repo:

- Follow the column names in section 7 exactly. Don't rename or add columns without being asked.
- Only edit files in the folder of the person you are helping (section 3).
- Never tune or train on `openstack_abnormal.log`; it's the test set.
- Never send raw logs to an LLM; work from parsed templates and evidence.
- Keep dependencies to the tech stack in section 4 unless asked.
- Prefer small, readable functions; this is a hackathon, not production.
