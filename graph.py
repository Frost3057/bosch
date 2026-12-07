"""Runs the LogPulse agents in order: Parser -> Anomaly -> Correlation -> Predictor -> Advisor.

    python graph.py --input data/raw --out data/processed
"""
import argparse
from pathlib import Path

import pandas as pd
from langgraph.graph import END, StateGraph

from agents.advisor.agent import run as advisor_node
from agents.anomaly.agent import run as anomaly_node
from agents.correlation.agent import run as correlation_node
from agents.parser.agent import run as parser_node
from agents.predictor.agent import run as predictor_node
from state import PipelineState


def build_graph():
    g = StateGraph(PipelineState)
    g.add_node("parser", parser_node)
    g.add_node("anomaly", anomaly_node)
    g.add_node("correlation", correlation_node)
    g.add_node("predictor", predictor_node)
    g.add_node("advisor", advisor_node)
    g.set_entry_point("parser")
    g.add_edge("parser", "anomaly")
    g.add_edge("anomaly", "correlation")
    g.add_edge("correlation", "predictor")
    g.add_edge("predictor", "advisor")
    g.add_edge("advisor", END)
    return g.compile()


def print_summary(final: dict, limit: int = 10) -> None:
    """Print readable tables of incidents, predictions, and advisories from pipeline outputs."""
    sections = [
        ("CORRELATED INCIDENTS", "incidents_path", ["incident_id", "source", "severity", "root_cause_service", "max_score", "evidence_line_nos"]),
        ("FAILURE RISK PREDICTIONS (15m horizon)", "predictions_path", ["prediction_id", "source", "ts", "service", "risk_level", "risk_score", "top_features"]),
        ("ADVISOR RECOMMENDATIONS", "advisories_path", ["incident_id", "severity", "grounded", "summary", "recommended_actions"]),
    ]
    for title, key, cols in sections:
        path = final.get(key)
        print(f"\n=== {title} ===")
        if not path or not Path(path).exists():
            print("No output file.")
            continue
        df = pd.read_parquet(path)
        if df.empty:
            print("No rows.")
        else:
            print(df[cols].head(limit).to_string(index=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/raw")
    ap.add_argument("--out", default="data/processed")
    ap.add_argument("--dataset", default="OpenStack")
    ap.add_argument("--print", dest="print_results", action="store_true",
                    help="Print incidents, predictions, and advisor recommendations to stdout.")
    ap.add_argument("--limit", type=int, default=10, help="Max rows per section when --print is used.")
    args = ap.parse_args()

    Path(args.out).mkdir(parents=True, exist_ok=True)
    final = build_graph().invoke(
        {"dataset": args.dataset, "input_dir": args.input, "out_dir": args.out, "log": []}
    )
    for line in final.get("log", []):
        print(line)
    if args.print_results:
        print_summary(final, limit=args.limit)


if __name__ == "__main__":
    main()
