# eval/ - Evaluation (owner: E)

Answers one question for the whole team: **does the pipeline actually work, and how do we know?**

| File | What it does |
|---|---|
| `score.py` | Original scorecard (recall, precision, normal2 false alarms). Unchanged. |
| `scorecard.py` | Full evaluation: per-detector results, alert timing, **why false alarms happen**, parser checks, comparison with reference detectors. Writes `results/`. |
| `reference.py` | Two simple reference detectors built on the same `events.parquet`: real ERROR lines, and lifecycle step timing (limits from normal1 only). They show what "good" looks like on this data. |
| `parser_check.py` | Measures the Parser agent: error-tag accuracy, merged lifecycle events, template grouping accuracy vs Loghub's labelled 2k sample. |
| `results/` | Latest report (`SCORECARD.md`), numbers (`scorecard.json`) and charts. Small files, committed so everyone sees them on GitHub. |

## Run

```bash
python graph.py --input data/raw --out data/processed      # agents first
python -m eval.scorecard                                   # evaluation
# optional parser accuracy check (needs Loghub's OpenStack_2k files under data/loghub/):
python -m eval.scorecard --sample data/loghub/OpenStack_2k.log --truth data/loghub/OpenStack_2k.log_structured.csv
```

## Rules the evaluation follows
- Labels are per VM (4 failed VMs in `openstack_abnormal.log`); normal2 is never used for tuning.
- Reference limits come from normal1 only.
- Every number in `SCORECARD.md` is recomputed on each run - re-run after any parser or detector change.
