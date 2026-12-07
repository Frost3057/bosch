"""Full evaluation report (owner: E).

Scores the Anomaly agent's anomalies.parquet against the labels, explains its false alarms, checks the
Parser's output quality, and compares everything with two simple reference detectors on the same data.

    python graph.py --input data/raw --out data/processed          # run the agents first
    python -m eval.scorecard                                       # then evaluate
    # optional parser accuracy check against Loghub's labelled sample:
    python -m eval.scorecard --sample data/loghub/OpenStack_2k.log --truth data/loghub/OpenStack_2k.log_structured.csv

Writes eval/results/SCORECARD.md, scorecard.json and charts (small files, safe to commit).
"""
import argparse, json
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from eval.score import load_labels, score
from eval import reference as R
from eval import parser_check as P

BLUE, ORANGE, GRAY, RED, INK, INK2 = "#257de0", "#f47230", "#9c9c9c", "#ec4647", "#191919", "#666666"
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.color": "#f0f0f0", "axes.edgecolor": "#e3e3e3", "xtick.color": INK2, "ytick.color": INK2,
                     "axes.labelcolor": INK2, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlecolor": INK,
                     "axes.titlepad": 12, "savefig.dpi": 180, "savefig.bbox": "tight", "figure.facecolor": "white"})


def instance_scores(alerts, failed, life, n_vms):
    """Per-detector instance scorecard + timing of the alert relative to the VM finishing its start-up."""
    spawned = life.set_index(["source", "instance_id"])["t_spawned"]
    rows = []
    for det, a in alerts[alerts.scope == "instance"].groupby("detector"):
        ab = set(a.loc[a.source == "abnormal", "instance_id"]); n2 = set(a.loc[a.source == "normal2", "instance_id"])
        tp = ab & failed
        lead = []
        for vm in tp:
            t_alert = a.loc[(a.source == "abnormal") & (a.instance_id == vm), "ts"].min()
            t_done = spawned.get(("abnormal", vm))
            if pd.notna(t_done): lead.append((t_done - t_alert).total_seconds())
        rows.append({"detector": det, "caught_of_4": len(tp), "false_alarms_abnormal": len(ab - failed),
                     "precision": round(len(tp) / len(ab), 2) if ab else None,
                     "flagged_normal2_vms": len(n2), "normal2_alert_rate": round(len(n2) / n_vms["normal2"], 3),
                     "alert_vs_vm_ready_s": round(float(np.mean(lead)), 1) if lead else None})
    return pd.DataFrame(rows)


def merge_reference_rows(df):
    """Collapse ref_phase_timing:<step> rows into one detector for the summary."""
    d = df.copy(); d["detector"] = d["detector"].str.replace(r":.*$", "", regex=True); return d


def fp_diagnosis(alerts, failed, instances):
    a = alerts[(alerts.scope == "instance") & ~alerts.instance_id.isin(failed)]
    fp = a[["source", "instance_id", "detector"]].merge(instances, on=["source", "instance_id"])
    n1 = instances[instances.source == "normal1"]
    typical = int(n1.n_events.mode()[0])
    reason = np.where(fp.n_events < 10, "session cut off at the start/end of the file",
             np.where((fp.n_events - typical).abs() == 1, f"logged {typical - 1} or {typical + 1} lines instead of the usual {typical} (one routine line more/less)",
             np.where(fp.n_events != typical, "logged a clearly different number of lines", "same line count as normal - other template mix")))
    fp = fp.assign(reason=reason)
    # which template's count differs most often from the normal1 median?
    med = {}
    for tc in n1.template_counts:
        for k, v in dict(tc).items(): med.setdefault(k, []).append(v)
    med = {k: float(np.median(v + [0] * (len(n1) - len(v)))) for k, v in med.items()}
    diff = pd.Series([k for tc in fp.template_counts for k, v in dict(tc).items() if v != med.get(k, 0)]).value_counts()
    return fp, typical, diff


def charts(out, table, iforest, life, lim, failed):
    # 1. caught vs false alarms
    t = table.set_index("detector")
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(12, 0.6 * len(t) + 1.8), sharey=True)
    cols = [GRAY if d.startswith("ref") else BLUE for d in t.index]
    a1.barh(t.index, t.caught_of_4, color=cols, height=0.55); a2.barh(t.index, t.flagged_normal2_vms + t.false_alarms_abnormal, color=cols, height=0.55)
    for y, v in enumerate(t.caught_of_4): a1.text(v + 0.05, y, f"{v}/4", va="center", fontweight="bold", color=INK)
    for y, v in enumerate(t.flagged_normal2_vms + t.false_alarms_abnormal): a2.text(v + 1, y, f"{v}", va="center", fontweight="bold", color=INK)
    a1.set_xlim(0, 4.8); a1.set_title("Failed VMs caught (of 4)"); a2.set_title("Healthy VMs flagged (abnormal + normal2)")
    for ax in (a1, a2): ax.grid(axis="y", visible=False)
    fig.suptitle("Agent (blue) vs reference detectors (grey), same events.parquet", x=0.01, ha="left", fontsize=13, fontweight="bold", color=INK, y=1.04)
    fig.savefig(out / "fig1_detectors.png"); plt.close(fig)
    # 2. iforest scores: failed vs healthy flagged
    if len(iforest):
        fig, ax = plt.subplots(figsize=(10, 2.8)); rng = np.random.default_rng(0)
        for i, (lab, d, c) in enumerate([("healthy VMs flagged", iforest[~iforest.instance_id.isin(failed)], GRAY),
                                          ("labelled failures", iforest[iforest.instance_id.isin(failed)], RED)]):
            ax.scatter(d.score, i + rng.uniform(-.15, .15, len(d)), s=30 if c == RED else 14, color=c, alpha=.9 if c == RED else .5, lw=0)
        ax.set_yticks([0, 1]); ax.set_yticklabels(["healthy VMs flagged", "labelled failures"]); ax.set_xscale("symlog")
        ax.set_xlabel("Isolation Forest anomaly score (higher = more unusual)"); ax.grid(axis="y", visible=False); ax.set_ylim(-.6, 1.6)
        ax.set_title("The 4 real failures get some of the LOWEST Isolation Forest scores")
        fig.savefig(out / "fig2_iforest_scores.png"); plt.close(fig)
    # 3. boot step: why timing works
    fig, ax = plt.subplots(figsize=(10, 3)); rng = np.random.default_rng(1)
    for i, src in enumerate(["normal1", "normal2", "abnormal"][::-1]):
        d = life[life.source == src]; f = d.instance_id.isin(failed)
        ax.scatter(d.loc[~f, "boot_s"], i + rng.uniform(-.25, .25, (~f).sum()), s=8, color=BLUE, alpha=.35, lw=0)
        ax.scatter(d.loc[f, "boot_s"], i + rng.uniform(-.1, .1, f.sum()), s=40, color=RED, edgecolor="white", lw=1, zorder=3)
    ax.axvline(lim["boot"]["limit"], color=INK, ls=(0, (4, 3)), lw=1); ax.text(lim["boot"]["limit"], 2.45, f" limit {lim['boot']['limit']}s (from normal1)", fontsize=8)
    ax.set_yticks(range(3)); ax.set_yticklabels(["abnormal", "normal2", "normal1"]); ax.set_xlabel("boot step: 'Creating image' -> 'VM Started' (seconds)")
    ax.grid(axis="y", visible=False); ax.set_ylim(-.6, 2.7)
    ax.set_title("The failures are slow at one lifecycle step - red = labelled failures")
    fig.savefig(out / "fig3_boot_step.png"); plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--processed", default="data/processed"); ap.add_argument("--labels", default="data/raw/anomaly_labels.txt")
    ap.add_argument("--sample"); ap.add_argument("--truth"); ap.add_argument("--out", default="eval/results")
    a = ap.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True); p = Path(a.processed)
    events, templates = pd.read_parquet(p / "events.parquet"), pd.read_parquet(p / "templates.parquet")
    instances, alerts = pd.read_parquet(p / "instances.parquet"), pd.read_parquet(p / "anomalies.parquet")
    failed = load_labels(a.labels)
    n_vms = instances.groupby("source").instance_id.nunique().to_dict()

    base = score(alerts, failed, instances)                                  # the team's original scorecard, unchanged
    life = R.lifecycle_times(events, templates); lim = R.learn_limits(life)
    end = events.groupby("source").ts.max()
    ref = pd.concat([R.ref_error_lines(events), R.ref_phase_timing(life, lim, end)], ignore_index=True)
    table = pd.concat([instance_scores(alerts, failed, life, n_vms),
                       instance_scores(merge_reference_rows(ref), failed, life, n_vms) if len(ref) else None], ignore_index=True)
    missing = [{"detector": d, "caught_of_4": 0, "false_alarms_abnormal": 0, "precision": np.nan, "flagged_normal2_vms": 0,
                "normal2_alert_rate": 0.0, "alert_vs_vm_ready_s": np.nan} for d in ["ref_error_lines", "ref_phase_timing"] if d not in set(table.detector)]
    if missing: table = pd.concat([table, pd.DataFrame(missing)], ignore_index=True)
    win = alerts[alerts.scope == "window"].groupby(["source", "detector"]).size().unstack(fill_value=0)
    fp, typical, diff = fp_diagnosis(alerts, failed, instances)
    tag = P.tag_sanity(events, templates); merged = P.merged_states(events, templates)
    acc = P.grouping_accuracy(a.sample, a.truth) if a.sample and a.truth else None
    iforest = alerts[(alerts.scope == "instance") & (alerts.detector == "iforest") & (alerts.source == "abnormal")]
    charts(out, table, iforest, life, lim, failed)

    # ---------------- report
    reasons = fp.reason.value_counts()
    top_diff = diff.head(1)
    tpl_text = templates.set_index("template_id")["template"]
    agent_rows = table[~table.detector.str.startswith("ref")]
    md = ["# LogPulse - Evaluation scorecard (E)\n",
          "Re-run: `python graph.py --input data/raw --out data/processed && python -m eval.scorecard`\n",
          "## 1. Headline (instance level, labels = 4 failed VMs in `openstack_abnormal.log`)",
          "| Detector | Caught (of 4) | False alarms in abnormal | Precision | Healthy normal2 VMs flagged | Alert time vs VM ready |",
          "|---|---|---|---|---|---|"]
    for r in table.itertuples():
        when = "-" if r.alert_vs_vm_ready_s is None or pd.isna(r.alert_vs_vm_ready_s) else (
            f"{r.alert_vs_vm_ready_s:.0f}s **before**" if r.alert_vs_vm_ready_s > 0 else f"{-r.alert_vs_vm_ready_s:.0f}s after")
        md.append(f"| {r.detector}{' *(reference)*' if r.detector.startswith('ref') else ' *(agent)*'} | {r.caught_of_4} | "
                  f"{r.false_alarms_abnormal} | {'-' if r.precision is None or pd.isna(r.precision) else r.precision} | "
                  f"{r.flagged_normal2_vms} of {n_vms['normal2']:,} ({r.normal2_alert_rate:.1%}) | {when} |")
    md += ["\n'Alert time vs VM ready' compares the alert timestamp with the moment the VM logged 'spawned successfully'. "
           "The agent's instance alerts are stamped at the session's last event (after the VM is deleted), so they are retrospective.",
           "\nWindow-level alerts (not attributed to VMs): " + (", ".join(f"{s}: " + ", ".join(f"{d} {int(n)}" for d, n in r.items() if n) for s, r in win.iterrows()) if len(win) else "none"),
           f"\nOriginal `eval.score` output (unchanged): recall {base['recall']:.2f}, precision {base['precision']:.2f}, "
           f"normal2 instance alerts {base['normal2_instance_alerts']}, normal2 window alerts {base['normal2_window_alerts']}.",
           "\n## 2. Why the agent raises false alarms",
           f"{len(fp)} healthy VMs were flagged by instance detectors. Breakdown:"]
    md += [f"- **{v}** - {k}" for k, v in reasons.items()]
    if len(top_diff):
        tid = int(top_diff.index[0])
        md.append(f"- The template whose count differs most often in these VMs: `{tpl_text.get(tid, tid)}` "
                  f"(differs in {int(top_diff.iloc[0])} of them). It is a routine message; one extra or missing copy is not a failure.")
    md += ["- The Isolation Forest sees ~40 template counts plus one total-duration number, so small count noise outweighs timing. "
           "The 4 real failures differ in *time*, not in counts - see `fig2_iforest_scores.png`: they get some of the lowest scores among flagged VMs.",
           "\n## 3. Parser checks (Agent 1)",
           f"- **Error tags:** {tag['tagged_error']:,} lines are tagged `error`, but only **{tag['really_error_level']}** are logged at ERROR/CRITICAL. "
           f"{tag['share_not_really_errors']:.0%} come from the keyword rule (`exception|fail|...`) matching INFO lines, mainly:"]
    md += [f"  - `{r['template'][:90]}` - {r['lines']:,} lines" for r in tag["top_mis_tagged_templates"]]
    md += [f"  - Real errors per file: {tag['per_source_real_errors']} vs tagged: {tag['per_source_tagged_error']}. "
           "The abnormal file has 0 real errors. Window error counts and `n_errors` inherit this noise."]
    if merged:
        md.append("- **Merged events:** Drain puts different events under one template (the state is only in `params`):")
        md += [f"  - `{m['template']}` covers {', '.join(m['different_events_merged'])}" for m in merged]
    if acc and "grouping_accuracy" in acc:
        md.append(f"- **Template accuracy vs Loghub's labelled sample:** {acc['our_templates']} templates vs {acc['true_templates']} true, "
                  f"grouping accuracy **{acc['grouping_accuracy']:.1%}**. Reference: masking UUIDs/IPs/numbers/URLs without Drain reaches 100% on the same sample.")
    md += ["\n## 4. Reference detectors (same events.parquet)",
           f"- `ref_phase_timing`: per-VM lifecycle step durations, limits from normal1 only "
           f"(boot limit {lim['boot']['limit']}s; normal boot median {lim['boot']['median']}s, slowest {lim['boot']['max']}s). "
           "Fires while the step is still running, and on steps that start but never finish.",
           "- `ref_error_lines`: VMs with a real ERROR/CRITICAL line. Catches 0 here because the failures are silent.",
           "\n## 5. Recommendations",
           "1. **Parser (A):** tag `error` from the log level only, or limit keywords to WARNING+ lines; keep lifecycle states as separate templates "
           "(or add a `state` column from `params`).",
           "2. **Anomaly (B):** add per-step durations (boot, network) to the instance features, or combine the Isolation Forest with step timing; "
           "stamp instance alerts when the evidence appears, not at the session's last event.",
           "3. **Everyone:** re-run `python -m eval.scorecard` after each change - the numbers above update automatically.",
           "\n## 6. Limits of this evaluation",
           "- Only 4 labelled failures exist; recall on 4 cases is fragile. One unlabelled abnormal VM boots almost as slowly as the failures and is counted as a false alarm.",
           "- Reference limits are set on normal1 and tested on normal2/abnormal; nothing is tuned on the test files.",
           "\nCharts: `fig1_detectors.png`, `fig2_iforest_scores.png`, `fig3_boot_step.png`"]
    (out / "SCORECARD.md").write_text("\n".join(md) + "\n")
    json.dump({"table": table.to_dict("records"), "original_score": {k: v for k, v in base.items() if k != "missed"},
               "fp_reasons": reasons.to_dict(), "parser": {"tag_sanity": tag, "merged": merged, "grouping": acc},
               "reference_limits": lim}, open(out / "scorecard.json", "w"), indent=2, default=str)
    print(table.to_string(index=False)); print(f"\nwrote {out}/SCORECARD.md, scorecard.json, 3 charts")


if __name__ == "__main__":
    main()
