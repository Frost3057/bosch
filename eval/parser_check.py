"""Parser quality checks (owner: E). Measures the Parser agent's output instead of assuming it is right.

  1. Template grouping accuracy against Loghub's researcher-labelled 2,000-line OpenStack sample
     (a line counts as correct only if its template group contains exactly the same lines as the true group).
  2. Tag sanity: how many lines tagged 'error' are actually logged at ERROR/CRITICAL level.
  3. Merged events: one template that covers several different lifecycle states.

    python -m eval.parser_check --sample path/to/OpenStack_2k.log --truth path/to/OpenStack_2k.log_structured.csv
"""
import argparse, shutil, tempfile
from pathlib import Path
import pandas as pd


def grouping_accuracy(sample_log: str, truth_csv: str) -> dict:
    from agents.parser.agent import parse
    gt = pd.read_csv(truth_csv)
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        shutil.copy(sample_log, d / "openstack_normal1.log")
        for name in ("openstack_normal2.log", "openstack_abnormal.log", "anomaly_labels.txt"):
            (d / name).write_text("")
        events, _, _ = parse(d)
    ours = events.sort_values("line_no")["template_id"].to_numpy()
    if len(ours) != len(gt):
        return {"error": f"parsed {len(ours)} records but the truth file has {len(gt)} lines"}
    ok, split, merged = 0, [], []
    for tid, idx in pd.Series(range(len(gt))).groupby(ours).groups.items():
        true_ids = gt.loc[idx, "EventId"].unique()
        if len(true_ids) == 1 and (gt.EventId == true_ids[0]).sum() == len(idx):
            ok += len(idx)
        elif len(true_ids) > 1:
            merged.append({"our_template": int(tid), "lines": len(idx),
                           "true_templates_merged": [t[:70] for t in gt.loc[idx, "EventTemplate"].unique()[:4]]})
    return {"lines": len(gt), "true_templates": int(gt.EventId.nunique()), "our_templates": int(len(set(ours))),
            "grouping_accuracy": round(ok / len(gt), 3), "merged_examples": merged[:6]}


def tag_sanity(events: pd.DataFrame, templates: pd.DataFrame) -> dict:
    tagged = events[events.tag == "error"]
    real = tagged.level.isin(["ERROR", "CRITICAL"])
    by_tpl = (tagged[~real].groupby("template_id").size().sort_values(ascending=False).head(3)
              .rename("lines").reset_index().merge(templates[["template_id", "template"]], on="template_id"))
    return {"tagged_error": int(len(tagged)), "really_error_level": int(real.sum()),
            "info_or_warning_tagged_error": int((~real).sum()),
            "share_not_really_errors": round(float((~real).mean()), 3) if len(tagged) else 0.0,
            "per_source_tagged_error": tagged.groupby("source").size().to_dict(),
            "per_source_real_errors": tagged[real].groupby("source").size().to_dict(),
            "top_mis_tagged_templates": by_tpl.to_dict("records")}


def merged_states(events: pd.DataFrame, templates: pd.DataFrame) -> list:
    out = []
    text = templates.set_index("template_id")["template"]
    for tid, word_list in [(t, ["Started", "Stopped", "Paused", "Resumed", "spawned", "destroyed"]) for t in text.index]:
        if "<*>" not in text[tid]:
            continue
        p = events.loc[events.template_id == tid, "params"].map(lambda x: " ".join(map(str, x)) if x is not None else "")
        states = [w for w in word_list if p.str.contains(w, regex=False).any()]
        if len(states) > 1:
            out.append({"template_id": int(tid), "template": text[tid][:80], "different_events_merged": states})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--processed", default="data/processed")
    ap.add_argument("--sample"); ap.add_argument("--truth")
    a = ap.parse_args()
    ev = pd.read_parquet(Path(a.processed) / "events.parquet"); tpl = pd.read_parquet(Path(a.processed) / "templates.parquet")
    print("tag sanity:", tag_sanity(ev, tpl))
    print("merged states:", merged_states(ev, tpl))
    if a.sample and a.truth:
        print("grouping accuracy:", grouping_accuracy(a.sample, a.truth))


if __name__ == "__main__":
    main()
