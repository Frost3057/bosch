"""Runs the LogPulse agents in order: Parser -> Anomaly (Day 1).

    python graph.py --input data/raw --out data/processed
"""
import argparse
from pathlib import Path

from langgraph.graph import END, StateGraph

from agents.anomaly.agent import run as anomaly_node
from agents.parser.agent import run as parser_node
from state import PipelineState


def build_graph():
    g = StateGraph(PipelineState)
    g.add_node("parser", parser_node)
    g.add_node("anomaly", anomaly_node)
    g.set_entry_point("parser")
    g.add_edge("parser", "anomaly")
    g.add_edge("anomaly", END)
    return g.compile()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/raw")
    ap.add_argument("--out", default="data/processed")
    ap.add_argument("--dataset", default="OpenStack")
    args = ap.parse_args()

    Path(args.out).mkdir(parents=True, exist_ok=True)
    final = build_graph().invoke(
        {"dataset": args.dataset, "input_dir": args.input, "out_dir": args.out, "log": []}
    )
    for line in final.get("log", []):
        print(line)


if __name__ == "__main__":
    main()
