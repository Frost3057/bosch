# LogPulse - Evaluation scorecard (E)

Re-run: `python graph.py --input data/raw --out data/processed && python -m eval.scorecard`

## 1. Headline (instance level, labels = 4 failed VMs in `openstack_abnormal.log`)
| Detector | Caught (of 4) | False alarms in abnormal | Precision | Healthy normal2 VMs flagged | Alert time vs VM ready |
|---|---|---|---|---|---|
| iforest *(agent)* | 4 | 15 | 0.21 | 86 of 1,315 (6.5%) | 23s after |
| ref_phase_timing *(reference)* | 4 | 1 | 0.8 | 0 of 1,315 (0.0%) | 20s **before** |
| ref_error_lines *(reference)* | 0 | 0 | - | 0 of 1,315 (0.0%) | - |

'Alert time vs VM ready' compares the alert timestamp with the moment the VM logged 'spawned successfully'. The agent's instance alerts are stamped at the session's last event (after the VM is deleted), so they are retrospective.

Window-level alerts (not attributed to VMs): normal2: zscore 4

Original `eval.score` output (unchanged): recall 1.00, precision 0.21, normal2 instance alerts 86, normal2 window alerts 4.

## 2. Why the agent raises false alarms
101 healthy VMs were flagged by instance detectors. Breakdown:
- **89** - logged 24 or 26 lines instead of the usual 25 (one routine line more/less)
- **6** - same line count as normal - other template mix
- **3** - session cut off at the start/end of the file
- **3** - logged a clearly different number of lines
- The template whose count differs most often in these VMs: `[instance: <UUID>] During sync_power_state the instance has a pending task <*> Skip.` (differs in 91 of them). It is a routine message; one extra or missing copy is not a failure.
- The Isolation Forest sees ~40 template counts plus one total-duration number, so small count noise outweighs timing. The 4 real failures differ in *time*, not in counts - see `fig2_iforest_scores.png`: they get some of the lowest scores among flagged VMs.

## 3. Parser checks (Agent 1)
- **Error tags:** 2,088 lines are tagged `error`, but only **12** are logged at ERROR/CRITICAL. 99% come from the keyword rule (`exception|fail|...`) matching INFO lines, mainly:
  - `HTTP exception thrown: No instances found for any event` - 2,064 lines
  - `couldn't obtain the vcpu count from domain id: <UUID>, exception: Requested operation is n` - 12 lines
  - Real errors per file: {'normal1': 3, 'normal2': 9} vs tagged: {'abnormal': 197, 'normal1': 561, 'normal2': 1330}. The abnormal file has 0 real errors. Window error counts and `n_errors` inherit this noise.
- **Merged events:** Drain puts different events under one template (the state is only in `params`):
  - `[instance: <UUID>] VM <*> (Lifecycle Event)` covers Started, Stopped, Paused, Resumed
  - `[instance: <UUID>] Instance <*> successfully.` covers spawned, destroyed
- **Template accuracy vs Loghub's labelled sample:** 36 templates vs 43 true, grouping accuracy **37.2%**. Reference: masking UUIDs/IPs/numbers/URLs without Drain reaches 100% on the same sample.

## 4. Reference detectors (same events.parquet)
- `ref_phase_timing`: per-VM lifecycle step durations, limits from normal1 only (boot limit 18.36s; normal boot median 13.07s, slowest 15.3s). Fires while the step is still running, and on steps that start but never finish.
- `ref_error_lines`: VMs with a real ERROR/CRITICAL line. Catches 0 here because the failures are silent.

## 5. Recommendations
1. **Parser (A):** tag `error` from the log level only, or limit keywords to WARNING+ lines; keep lifecycle states as separate templates (or add a `state` column from `params`).
2. **Anomaly (B):** add per-step durations (boot, network) to the instance features, or combine the Isolation Forest with step timing; stamp instance alerts when the evidence appears, not at the session's last event.
3. **Everyone:** re-run `python -m eval.scorecard` after each change - the numbers above update automatically.

## 6. Limits of this evaluation
- Only 4 labelled failures exist; recall on 4 cases is fragile. One unlabelled abnormal VM boots almost as slowly as the failures and is counted as a false alarm.
- Reference limits are set on normal1 and tested on normal2/abnormal; nothing is tuned on the test files.

Charts: `fig1_detectors.png`, `fig2_iforest_scores.png`, `fig3_boot_step.png`
